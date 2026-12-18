"""Upload validation: the extension and the file's actual content must agree.

Rejects polyglots, macro-enabled Office files, zip bombs and binary data posing as text. Nothing here
parses untrusted content beyond reading zip directory entries and sniffing bytes.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from app.core.config import get_settings


class UploadRejected(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SniffedFile:
    kind: str  # pdf | docx | text | markdown
    mime_type: str
    sha256: bytes
    size: int


EXTENSIONS = {
    ".pdf": ("pdf", "application/pdf"),
    ".docx": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".txt": ("text", "text/plain"),
    ".md": ("markdown", "text/markdown"),
    ".markdown": ("markdown", "text/markdown"),
}
MACRO_EXTENSIONS = {".docm", ".dotm", ".xlsm", ".pptm"}


def safe_filename(name: str) -> str:
    base = PurePosixPath(name.replace("\\", "/")).name
    cleaned = "".join(c for c in base if c.isprintable() and c not in '<>:"|?*').strip(" .")
    return cleaned[:200] or "upload"


def sniff(filename: str, data: bytes) -> SniffedFile:
    s = get_settings()
    if not data:
        raise UploadRejected("empty_file", "The file is empty.")
    if len(data) > s.upload_max_bytes:
        raise UploadRejected("too_large", f"Files can be at most {s.upload_max_bytes // (1024 * 1024)} MB.")
    ext = PurePosixPath(filename.lower()).suffix
    if ext in MACRO_EXTENSIONS:
        raise UploadRejected("unsupported_type", "Macro-enabled documents are not accepted.")
    if ext not in EXTENSIONS:
        raise UploadRejected("unsupported_type", "Supported formats are PDF, DOCX, TXT and Markdown.")
    kind, mime = EXTENSIONS[ext]

    if kind == "pdf":
        # The header must be at the start (allowing a small preamble, as readers do), not hidden inside
        # another format.
        if b"%PDF-" not in data[:1024] or data.startswith(b"PK\x03\x04"):
            raise UploadRejected("type_mismatch", "This file is not a valid PDF.")
    elif kind == "docx":
        _check_docx(data)
    else:
        _check_text(data)
    return SniffedFile(kind=kind, mime_type=mime, sha256=hashlib.sha256(data).digest(), size=len(data))


def _check_docx(data: bytes) -> None:
    s = get_settings()
    if not data.startswith(b"PK\x03\x04"):
        raise UploadRejected("type_mismatch", "This file is not a valid DOCX document.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            names = {e.filename for e in entries}
            total = sum(e.file_size for e in entries)
            content_types = archive.read("[Content_Types].xml") if "[Content_Types].xml" in names else b""
    except (zipfile.BadZipFile, KeyError, RuntimeError, ValueError) as exc:
        raise UploadRejected("type_mismatch", "This file is not a valid DOCX document.") from exc
    if len(entries) > s.docx_max_entries or total > s.docx_max_uncompressed_bytes:
        raise UploadRejected("too_large", "This document expands to more data than we accept.")
    if any(e.compress_size and e.file_size / e.compress_size > 200 for e in entries):
        raise UploadRejected("too_large", "This document is compressed suspiciously and was rejected.")
    if "word/document.xml" not in names or not content_types:
        raise UploadRejected("type_mismatch", "This file is not a valid DOCX document.")
    if any(n.lower().endswith("vbaproject.bin") for n in names) or b"macroEnabled" in content_types:
        raise UploadRejected("unsupported_type", "Macro-enabled documents are not accepted.")


def _check_text(data: bytes) -> None:
    if b"\x00" in data[:8192]:
        raise UploadRejected("type_mismatch", "This file looks binary, not text.")
    if data.startswith((b"%PDF-", b"PK\x03\x04", b"\x7fELF", b"MZ")):
        raise UploadRejected("type_mismatch", "This file's content does not match its extension.")
