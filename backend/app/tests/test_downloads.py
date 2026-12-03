import time
from pathlib import Path

import pytest
from sqlalchemy import select

from app import database as db
from app.errors import AppError, AuthError
from app.models.models import DownloadHistory as DH
from app.services import history_service as history
from app.services.download_manager import DownloadManager
from app.services.email_scanner import ScanManager
from app.tests.fakes import PDF, ZIP, FakeGmail, http_error, make_message


def setup(msgs, tmp_path, **kw):
    fake = FakeGmail(msgs)
    sm = ScanManager(lambda: fake)
    scan_id = sm.start("")
    sm.wait()
    mgr = DownloadManager(lambda: fake)
    opts = dict(extensions=["pdf", "docx"], include_inline=False, dest_dir=str(tmp_path / "out"), concurrency=1)
    opts.update(kw)
    sid = mgr.create_session(scan_id, **opts)
    return fake, mgr, sid


def rows(**filters):
    return history.list_history(filters)["items"]


def wait_for(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_downloads_only_selected_types_into_sender_folders(tmp_path):
    fake, mgr, sid = setup([
        make_message("1", sender="Alice <alice@example.com>", files=[("a.pdf", PDF, "application/pdf"),
                                                                    ("pic.png", b"\x89PNG", "image/png")]),
        make_message("2", sender="Bob <bob@yahoo.com>", files=[("c.DOCX", ZIP, "application/zip")]),
    ], tmp_path)
    mgr.start(sid)
    mgr.wait_idle()
    out = tmp_path / "out"
    assert (out / "alice@example.com" / "a.pdf").read_bytes() == PDF
    assert (out / "bob@yahoo.com" / "c.DOCX").exists()
    assert not list(out.rglob("*.png"))
    assert len(fake.attachment_calls) == 2                      # PNG never fetched
    assert all(r["status"] == "Successfully Downloaded" for r in rows())
    assert mgr.snapshot()["status"] == "completed"
    assert not list(out.rglob("*.part"))


def test_duplicates_across_senders_skipped_but_same_name_different_content_kept(tmp_path):
    fake, mgr, sid = setup([
        make_message("1", sender="a@x.com", files=[("report.pdf", PDF + b"A", "application/pdf")]),
        make_message("2", sender="b@x.com", files=[("copy.pdf", PDF + b"A", "application/pdf")]),   # same bytes
        make_message("3", sender="a@x.com", files=[("report.pdf", PDF + b"B", "application/pdf")]), # same name, new bytes
    ], tmp_path)
    mgr.start(sid)
    mgr.wait_idle()
    out = tmp_path / "out"
    assert sorted(p.name for p in (out / "a@x.com").iterdir()) == ["report (1).pdf", "report.pdf"]
    assert not (out / "b@x.com").exists()
    dup = [r for r in rows() if r["is_duplicate"]]
    assert len(dup) == 1 and dup[0]["status"] == "Skipped Duplicate"
    assert dup[0]["duplicate_of"].endswith("report.pdf")


def test_duplicates_detected_across_sessions(tmp_path):
    msgs = [make_message("1", files=[("a.pdf", PDF, "application/pdf")])]
    fake, mgr, sid = setup(msgs, tmp_path)
    mgr.start(sid)
    mgr.wait_idle()
    sid2 = mgr.create_session(1, extensions=["pdf"], include_inline=False, dest_dir=str(tmp_path / "out"))
    mgr.start(sid2)
    mgr.wait_idle()
    assert [r["status"] for r in rows(session_id=sid2)] == ["Skipped Duplicate"]


def test_failure_is_recorded_never_marked_success_and_can_be_retried(tmp_path):
    fake, mgr, sid = setup([make_message("1", files=[("a.pdf", PDF, "application/pdf")]),
                            make_message("2", files=[("b.pdf", PDF + b"2", "application/pdf")])], tmp_path)
    fake.fail_attachment["att-2-1"] = http_error(403, "forbidden")
    fake.messages["2"]["payload"]["parts"][1]["body"]["attachmentId"] = "att-2-1"
    mgr.start(sid)
    mgr.wait_idle()
    failed = rows(status="Failed")
    assert len(failed) == 1 and "denied" in failed[0]["error"].lower()
    assert not (tmp_path / "out" / "alice@example.com" / "b.pdf").exists()
    assert history.error_report()[0]["failed_filename"] == "b.pdf"
    del fake.fail_attachment["att-2-1"]
    history.queue_retry(session_id=sid)
    mgr.start(sid)
    mgr.wait_idle()
    r = rows(session_id=sid)
    assert all(x["status"] == "Successfully Downloaded" for x in r)
    assert any(x["retry_status"] == "Retried - succeeded" for x in r)


def test_stale_attachment_id_is_refreshed_from_the_message(tmp_path):
    fake, mgr, sid = setup([make_message("1", files=[("a.pdf", PDF, "application/pdf")])], tmp_path)
    with db.session_scope() as s:
        from app.models.models import Attachment
        s.scalar(select(Attachment)).attachment_id = "stale-id"
    fake.fail_attachment["stale-id"] = http_error(404)
    mgr.start(sid)
    mgr.wait_idle()
    assert rows()[0]["status"] == "Successfully Downloaded"


def test_fake_exe_renamed_to_pdf_is_rejected(tmp_path):
    fake, mgr, sid = setup([make_message("1", files=[("invoice.pdf", b"MZ\x90\x00 evil", "application/pdf")])], tmp_path)
    mgr.start(sid)
    mgr.wait_idle()
    r = rows()[0]
    assert r["status"] == "Failed" and "does not look like" in r["error"]
    assert not list((tmp_path / "out").rglob("*.pdf"))


def test_pause_and_resume_do_not_redownload(tmp_path):
    msgs = [make_message(str(i), files=[(f"f{i}.pdf", PDF + bytes([i]), "application/pdf")]) for i in range(5)]
    fake, mgr, sid = setup(msgs, tmp_path)
    fake.on_attachment = lambda m, a: mgr.pause() if len(fake.attachment_calls) == 2 else None
    mgr.start(sid)
    assert wait_for(lambda: mgr.snapshot()["status"] == "paused" and mgr.snapshot()["downloaded"] == 2)
    time.sleep(0.5)
    snap = mgr.snapshot()
    assert snap["downloaded"] == 2 and snap["remaining"] == 3 and len(fake.attachment_calls) == 2
    mgr.resume()
    mgr.wait_idle()
    snap = mgr.snapshot()
    assert snap["status"] == "completed" and snap["downloaded"] == 5 and len(fake.attachment_calls) == 5


def test_resume_after_restart_continues_remaining_files(tmp_path):
    msgs = [make_message(str(i), files=[(f"f{i}.pdf", PDF + bytes([i]), "application/pdf")]) for i in range(3)]
    fake, mgr, sid = setup(msgs, tmp_path)
    mgr.start(sid)
    mgr.wait_idle()
    with db.session_scope() as s:   # simulate crash: session "running", one file never finished
        s.scalars(select(DH)).first().status = "Pending"
        from app.models.models import DownloadSession
        s.get(DownloadSession, sid).status = "running"
    fresh = DownloadManager(lambda: fake)
    fresh.recover_sessions(True)
    assert fresh.snapshot()["status"] == "paused"
    before = len(fake.attachment_calls)
    fresh.resume()
    fresh.wait_idle()
    assert fresh.snapshot()["status"] == "completed" and len(fake.attachment_calls) == before + 1


def test_cancel_keeps_finished_files(tmp_path):
    msgs = [make_message(str(i), files=[(f"f{i}.pdf", PDF + bytes([i]), "application/pdf")]) for i in range(5)]
    fake, mgr, sid = setup(msgs, tmp_path)
    fake.on_attachment = lambda m, a: mgr.cancel() if len(fake.attachment_calls) == 2 else None
    mgr.start(sid)
    mgr.wait_idle()
    assert mgr.snapshot()["status"] == "cancelled"
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 2


def test_auth_problem_keeps_files_pending_instead_of_failing_them(tmp_path):
    fake, mgr, sid = setup([make_message("1", files=[("a.pdf", PDF, "application/pdf")])], tmp_path)
    def broken():
        raise AuthError("Gmail access was revoked. Please reconnect.")
    mgr._gmail_provider = broken
    mgr.start(sid)
    assert wait_for(lambda: mgr.snapshot()["status"] == "paused" and not mgr.snapshot()["pausing"])
    snap = mgr.snapshot()
    assert snap["failed"] == 0 and snap["remaining"] == 1 and "reconnect" in snap["error"]
    mgr.cancel()          # worker stays alive, waiting for the user to reconnect + resume
    mgr.wait_idle()


def test_start_without_matching_types_is_a_clear_error(tmp_path):
    fake = FakeGmail([make_message("1", files=[("a.pdf", PDF, "application/pdf")])])
    sm = ScanManager(lambda: fake); scan_id = sm.start(""); sm.wait()
    with pytest.raises(AppError):
        DownloadManager(lambda: fake).create_session(scan_id, extensions=["zip"], include_inline=False,
                                                     dest_dir=str(tmp_path))


def test_history_filters_and_csv_export_with_injection_guard(tmp_path):
    fake, mgr, sid = setup([
        make_message("1", sender="a@x.com", subject="=HYPERLINK(evil)", files=[("a.pdf", PDF, "application/pdf")]),
        make_message("2", sender="b@x.com", subject="Notes", files=[("b.docx", ZIP, "application/zip")])], tmp_path)
    mgr.start(sid)
    mgr.wait_idle()
    assert len(rows(sender="a@x.com")) == 1 and len(rows(ext="docx")) == 1 and len(rows(q="notes")) == 1
    csv_text = history.export_csv({})
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("id,session_id,timestamp") and len(lines) == 3
    assert "'=HYPERLINK(evil)" in csv_text
    assert history.list_sessions()[0]["downloaded"] == 2           # persisted in SQLite
