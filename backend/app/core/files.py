"""Upload validation and download header helpers.

Uploads are checked three ways before anything is stored:
1. the extension is on the allowlist,
2. the size is within ``MAX_UPLOAD_SIZE_MB`` (enforced while streaming),
3. the leading bytes match the claimed type (so a renamed .exe is rejected).
The stored content type comes from the validated extension, never the client.
"""

from __future__ import annotations

import codecs
from pathlib import Path
from urllib.parse import quote

from fastapi import UploadFile

from app.core.errors import IntelVaultError

TEXT_EXTENSIONS: dict[str, str] = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".py": "text/x-python",
    ".log": "text/plain",
}
PDF_EXTENSIONS: dict[str, str] = {".pdf": "application/pdf"}
IMAGE_EXTENSIONS: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
SUPPORTED_EXTENSIONS: dict[str, str] = {**TEXT_EXTENSIONS, **PDF_EXTENSIONS, **IMAGE_EXTENSIONS}

_READ_CHUNK_BYTES = 64 * 1024
_TEXT_SNIFF_BYTES = 8 * 1024


class FileTooLargeError(IntelVaultError):
    def __init__(self, max_mb: int) -> None:
        super().__init__(f"File exceeds the {max_mb} MB upload limit", status_code=413)


class UnsupportedFileError(IntelVaultError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=415)


def file_extension(filename: str) -> str:
    return Path(filename).suffix.lower()


async def read_upload_limited(file: UploadFile, max_bytes: int) -> bytes:
    """Read an upload into memory, aborting as soon as it exceeds ``max_bytes``."""
    buf = bytearray()
    while True:
        chunk = await file.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise FileTooLargeError(max_bytes // (1024 * 1024))
    return bytes(buf)


def _looks_like_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    try:
        # final=False tolerates a multi-byte character cut at the sniff boundary.
        decoder.decode(head, final=False)
    except UnicodeDecodeError:
        return False
    return True


def _signature_matches(ext: str, head: bytes) -> bool:
    if ext in PDF_EXTENSIONS:
        # The PDF spec allows junk before the header within the first 1 KB.
        return b"%PDF-" in head[:1024]
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {".jpg", ".jpeg"}:
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in TEXT_EXTENSIONS:
        return _looks_like_text(head[:_TEXT_SNIFF_BYTES])
    return False


def validate_document_bytes(filename: str, data: bytes) -> str:
    """Validate an uploaded document and return its canonical content type."""
    ext = file_extension(filename)
    if ext not in SUPPORTED_EXTENSIONS:
        allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise UnsupportedFileError(f"Unsupported file type '{ext or 'none'}'. Allowed: {allowed}")
    if not data:
        raise IntelVaultError("Uploaded file is empty", status_code=400)
    if not _signature_matches(ext, data[:_TEXT_SNIFF_BYTES]):
        raise UnsupportedFileError(f"File content does not match its '{ext}' extension")
    return SUPPORTED_EXTENSIONS[ext]


def content_disposition(filename: str, disposition: str = "attachment") -> str:
    """Build a Content-Disposition header that is safe for any filename.

    HTTP headers must be latin-1; non-ASCII names go in the RFC 5987
    ``filename*`` parameter with an ASCII fallback for old clients.
    """
    ascii_fallback = (
        filename.encode("ascii", "ignore").decode("ascii").replace('"', "").replace("\\", "")
    )
    ascii_fallback = "".join(ch for ch in ascii_fallback if 32 <= ord(ch) < 127).strip() or "download"
    return f"{disposition}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"
