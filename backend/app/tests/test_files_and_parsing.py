from pathlib import Path

import pytest

from app.errors import AppError
from app.services.attachment_service import is_eligible, parse_message
from app.utils.files import (content_matches_extension, normalize_extensions, plan_destination, sanitize_component,
                             sanitize_filename, unique_path, validate_destination)
from app.tests.fakes import PDF, ZIP, make_message


def test_parse_message_extracts_sender_subject_and_attachments():
    msg, _ = make_message("m1", sender='"Bob, Jr." <BOB@Example.com>', subject="Invoice 42",
                          files=[("a.PDF", PDF, "application/pdf"), ("logo.png", b"x", "image/png", "inline")])
    p = parse_message(msg)
    assert p.sender_email == "bob@example.com" and p.sender_name == "Bob, Jr." and p.subject == "Invoice 42"
    assert [a.filename for a in p.attachments] == ["a.PDF", "logo.png"]
    assert p.attachments[0].extension == "pdf" and p.attachments[0].size == len(PDF)
    assert [a.is_inline for a in p.attachments] == [False, True]


def test_inline_pdf_from_apple_mail_is_not_treated_as_inline_image():
    msg, _ = make_message("m1", files=[("doc.pdf", PDF, "application/pdf", "inline")])
    assert parse_message(msg).attachments[0].is_inline is False


def test_extension_filter_is_case_insensitive_and_excludes_inline_by_default():
    assert is_eligible("pdf", False, ["PDF", ".docx"], False)
    assert not is_eligible("png", False, ["pdf"], False)
    assert not is_eligible("png", True, ["png"], False)
    assert is_eligible("png", True, ["png"], True)


def test_normalize_extensions_rejects_garbage():
    assert normalize_extensions(["*.PDF", " .Docx", ""]) == ["docx", "pdf"]
    with pytest.raises(AppError):
        normalize_extensions(["../etc"])


@pytest.mark.parametrize("raw,expected", [
    ('a<b>c:d"e|f?g*.pdf', "a_b_c_d_e_f_g_.pdf"),
    ("../../evil.pdf", "evil.pdf"),
    ("C:\\Windows\\x.pdf", "x.pdf"),
    ("CON.txt", "_CON.txt"),
    ("report .pdf", "report.pdf"),
])
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_long_filename_is_truncated_but_keeps_extension():
    out = sanitize_filename("x" * 400 + ".pdf", max_len=100)
    assert len(out) <= 100 and out.endswith(".pdf")


def test_folder_names_sanitised():
    assert sanitize_component("a/b\\c:d") == "a_b_c_d"
    assert sanitize_component("..") == "unknown"
    assert sanitize_component("NUL") == "_NUL"


def test_unique_path_never_overwrites(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"1")
    (tmp_path / "a (1).pdf").write_bytes(b"2")
    assert unique_path(tmp_path, "a.pdf").name == "a (2).pdf"


def test_sender_folder_and_path_traversal(tmp_path):
    d, t = plan_destination(tmp_path, "Alice@Example.com", "../../x.pdf")
    assert d == tmp_path / "alice@example.com" and t.parent == d
    d2, t2 = plan_destination(tmp_path, "../../etc", "x.pdf")
    assert Path(t2).resolve().is_relative_to(tmp_path.resolve())


def test_content_sniffing():
    assert content_matches_extension("pdf", PDF)
    assert not content_matches_extension("pdf", b"MZ\x90 exe")
    assert content_matches_extension("docx", ZIP)
    assert content_matches_extension("txt", b"anything")


def test_validate_destination(tmp_path):
    assert validate_destination(str(tmp_path / "new" / "dir")).exists()
    with pytest.raises(AppError):
        validate_destination("relative/path")
    with pytest.raises(AppError):
        validate_destination("")
