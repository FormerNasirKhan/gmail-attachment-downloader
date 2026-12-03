"""Filename/folder sanitising, extension catalogue, content sniffing, destination checks."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import unicodedata
from pathlib import Path

from app.errors import AppError

INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *{f"COM{i}" for i in range(1, 10)}, *{f"LPT{i}" for i in range(1, 10)}}
EXT_RE = re.compile(r"^[a-z0-9]{1,10}$")

FILE_TYPES = [
    {"id": "pdf", "label": "PDF", "group": "Documents", "extensions": ["pdf"]},
    {"id": "word", "label": "Word", "group": "Documents", "extensions": ["doc", "docx"]},
    {"id": "excel", "label": "Excel", "group": "Documents", "extensions": ["xls", "xlsx"]},
    {"id": "powerpoint", "label": "PowerPoint", "group": "Documents", "extensions": ["ppt", "pptx"]},
    {"id": "text", "label": "Text", "group": "Documents", "extensions": ["txt"]},
    {"id": "jpg", "label": "JPG/JPEG", "group": "Images", "extensions": ["jpg", "jpeg"]},
    {"id": "png", "label": "PNG", "group": "Images", "extensions": ["png"]},
    {"id": "gif", "label": "GIF", "group": "Images", "extensions": ["gif"]},
    {"id": "webp", "label": "WEBP", "group": "Images", "extensions": ["webp"]},
    {"id": "svg", "label": "SVG", "group": "Images", "extensions": ["svg"]},
    {"id": "zip", "label": "ZIP", "group": "Archives", "extensions": ["zip"]},
    {"id": "rar", "label": "RAR", "group": "Archives", "extensions": ["rar"]},
    {"id": "7z", "label": "7Z", "group": "Archives", "extensions": ["7z"]},
    {"id": "csv", "label": "CSV", "group": "Other", "extensions": ["csv"]},
    {"id": "json", "label": "JSON", "group": "Other", "extensions": ["json"]},
    {"id": "xml", "label": "XML", "group": "Other", "extensions": ["xml"]},
    {"id": "mp3", "label": "MP3", "group": "Other", "extensions": ["mp3"]},
    {"id": "mp4", "label": "MP4", "group": "Other", "extensions": ["mp4"]},
]
_EXT_GROUP = {e: t["group"] for t in FILE_TYPES for e in t["extensions"]}


def category_of(ext: str) -> str:
    return _EXT_GROUP.get(ext, "Other")


def normalize_extensions(values) -> list[str]:
    out = set()
    for v in values or []:
        e = str(v).strip().lower().lstrip("*").lstrip(".")
        if not e:
            continue
        if not EXT_RE.match(e):
            raise AppError(f"Invalid file extension: {v!r}")
        out.add(e)
    return sorted(out)


def get_extension(filename: str) -> str:
    return os.path.splitext(filename or "")[1].lower().lstrip(".")


def sanitize_component(name: str, fallback: str = "unknown", max_len: int = 100) -> str:
    name = unicodedata.normalize("NFC", name or "")
    name = INVALID_CHARS.sub("_", name).strip().strip(". ")
    if not name:
        return fallback
    if name.split(".")[0].upper() in RESERVED:
        name = "_" + name
    return name[:max_len].rstrip(". ") or fallback


def sanitize_filename(filename: str, max_len: int = 150) -> str:
    base = (filename or "").replace("\\", "/").split("/")[-1]  # drop any directory part
    stem, ext = os.path.splitext(base)
    ext = INVALID_CHARS.sub("_", ext)[:16]
    stem = sanitize_component(stem, fallback="attachment", max_len=max(10, max_len - len(ext)))
    return stem + ext


def sender_folder_name(sender_email: str) -> str:
    return sanitize_component((sender_email or "").lower(), fallback="unknown-sender")


def unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem, ext = os.path.splitext(filename)
    i = 1
    while True:
        candidate = directory / f"{stem} ({i}){ext}"
        if not candidate.exists():
            return candidate
        i += 1


def is_within(root: Path, path: Path) -> bool:
    return Path(path).resolve().is_relative_to(Path(root).resolve())


def plan_destination(root: Path, sender_email: str, filename: str, organize: bool = True) -> tuple[Path, Path]:
    """Return (directory, unique target path), guaranteed to stay inside `root`."""
    directory = root / sender_folder_name(sender_email) if organize else root
    if len(str(directory)) > 215:
        raise OSError("Destination path is too long for Windows. Choose a shorter download folder.")
    safe = sanitize_filename(filename, max_len=min(150, 245 - len(str(directory)) - 8))
    target = unique_path(directory, safe)
    if not is_within(root, target):
        raise AppError("Refusing to write outside the download folder.")
    return directory, target


_ZIP = [b"PK\x03\x04", b"PK\x05\x06"]
_OLE = [b"\xd0\xcf\x11\xe0"]
SIGNATURES = {
    "pdf": [b"%PDF"], "png": [b"\x89PNG"], "jpg": [b"\xff\xd8\xff"], "jpeg": [b"\xff\xd8\xff"],
    "gif": [b"GIF87a", b"GIF89a"], "zip": _ZIP, "docx": _ZIP, "xlsx": _ZIP, "pptx": _ZIP,
    "doc": _OLE + _ZIP, "xls": _OLE + _ZIP, "ppt": _OLE + _ZIP,
    "rar": [b"Rar!"], "7z": [b"7z\xbc\xaf\x27\x1c"],
}


def content_matches_extension(ext: str, data: bytes) -> bool:
    """Sniff magic bytes. Unknown extensions are not checked. Not a malware scan."""
    if ext == "webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    sigs = SIGNATURES.get(ext)
    return True if sigs is None else any(data.startswith(s) for s in sigs)


def validate_destination(path_str: str) -> Path:
    if not path_str or not str(path_str).strip():
        raise AppError("Please choose a download folder.")
    p = Path(os.path.expandvars(os.path.expanduser(str(path_str).strip().strip('"'))))
    if not p.is_absolute():
        raise AppError("The download folder must be a full path, for example D:\\GmailDownloads")
    try:
        p.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        raise AppError(f"Permission denied: cannot create the folder {p}")
    except OSError as e:
        raise AppError(f"The folder is unavailable: {e.strerror or e}")
    try:
        with tempfile.NamedTemporaryFile(dir=p, prefix=".write-test-"):
            pass
    except OSError:
        raise AppError("The selected folder is not writable. Choose another folder.")
    return p


def free_space(p: Path) -> int:
    return shutil.disk_usage(p).free
