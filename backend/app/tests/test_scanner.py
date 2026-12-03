from sqlalchemy import select

from app import database as db
from app.models.models import Attachment, Email
from app.services.email_scanner import ScanManager, build_gmail_query, list_scan_emails, scan_summary
from app.tests.fakes import PDF, ZIP, FakeGmail, make_message


def test_query_is_always_inbox_scoped_and_cannot_be_widened():
    assert build_gmail_query() == "in:inbox has:attachment"
    assert build_gmail_query("Invoice", "subject") == "in:inbox has:attachment subject:(Invoice)"
    assert build_gmail_query("a@b.com", "sender") == "in:inbox has:attachment from:(a@b.com)"
    q = build_gmail_query("x) OR in:sent (y")
    assert q.startswith("in:inbox has:attachment (") and q.count("(") == 1 and q.count(")") == 1


def test_pagination_scans_everything_and_counts_are_exact():
    msgs = []
    for i in range(23):
        files = [("a.pdf", PDF + bytes([i]), "application/pdf")]
        if i % 2:
            files.append(("b.docx", ZIP, "application/zip"))
        msgs.append(make_message(f"m{i}", files=files))
    msgs.append(make_message("noatt"))                                         # no attachments
    msgs.append(make_message("trash", files=[("x.pdf", PDF, "application/pdf")], labels=("SENT",)))  # not inbox
    fake = FakeGmail(msgs)
    sm = ScanManager(lambda: fake, page_size=5, workers=3, chunk=7)
    sid = sm.start("")
    sm.wait()
    assert len(fake.queries) == 5 and [q[1] for q in fake.queries][0] is None  # followed every page token
    summ = scan_summary(sid)
    assert summ["status"] == "completed" and summ["total"] == 25 and summ["scanned"] == 25
    assert summ["emails_with_attachments"] == 23          # inbox-only, with attachments
    assert summ["attachments_found"] == 23 + 11
    assert summ["by_extension"] == {"pdf": 23, "docx": 11}
    assert summ["by_category"]["Documents"] == 34


def test_search_term_is_sent_to_gmail_and_results_filtered_by_type():
    fake = FakeGmail([make_message("m1", subject="Assignment 1", files=[("a.pdf", PDF, "application/pdf"),
                                                                       ("p.png", b"\x89PNG", "image/png")])])
    sm = ScanManager(lambda: fake)
    sid = sm.start("Assignment", "subject")
    sm.wait()
    assert fake.queries[0][0] == "in:inbox has:attachment subject:(Assignment)"
    res = list_scan_emails(sid, ["pdf"])
    assert res["total_emails"] == 1 and [a["filename"] for a in res["items"][0]["attachments"]] == ["a.pdf"]


def test_unreadable_message_is_counted_not_dropped():
    fake = FakeGmail([make_message("m1", files=[("a.pdf", PDF, "application/pdf")]),
                      make_message("m2", files=[("b.pdf", PDF, "application/pdf")])])
    orig = fake.get_message
    fake.get_message = lambda mid: (_ for _ in ()).throw(RuntimeError("boom")) if mid == "m2" else orig(mid)
    sm = ScanManager(lambda: fake)
    sid = sm.start("")
    sm.wait()
    s = scan_summary(sid)
    assert s["scanned"] == 2 and s["errors"] == 1 and s["emails_with_attachments"] == 1
