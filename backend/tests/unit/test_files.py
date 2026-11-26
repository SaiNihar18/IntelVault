import io

import pytest
from fastapi import UploadFile

from app.core.errors import IntelVaultError
from app.core.files import (
    FileTooLargeError,
    UnsupportedFileError,
    content_disposition,
    read_upload_limited,
    validate_document_bytes,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n"


@pytest.mark.parametrize(
    ("filename", "data", "content_type"),
    [
        ("report.pdf", PDF, "application/pdf"),
        ("scan.png", PNG, "image/png"),
        ("photo.JPG", JPEG, "image/jpeg"),
        ("photo.jpeg", JPEG, "image/jpeg"),
        ("diagram.webp", WEBP, "image/webp"),
        ("notes.txt", "Plain text, with unicode: café ✓".encode(), "text/plain"),
        ("readme.md", b"# Title\n", "text/markdown"),
        ("data.csv", b"a,b\n1,2\n", "text/csv"),
        ("bom.txt", b"\xef\xbb\xbfhello", "text/plain"),
    ],
)
def test_valid_files_return_canonical_content_type(filename, data, content_type):
    assert validate_document_bytes(filename, data) == content_type


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("malware.exe", b"MZ\x90\x00"),
        ("archive.zip", b"PK\x03\x04"),
        ("no_extension", b"hello"),
    ],
)
def test_unsupported_extensions_are_rejected(filename, data):
    with pytest.raises(UnsupportedFileError):
        validate_document_bytes(filename, data)


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("fake.pdf", b"MZ\x90\x00 this is an exe"),
        ("fake.png", JPEG),
        ("fake.webp", b"RIFF\x00\x00\x00\x00AVI LIST"),
        ("binary.txt", b"text\x00with\x00nulls"),
        ("latin1.txt", "caf\xe9".encode("latin-1") + b" more"),
    ],
)
def test_content_must_match_extension(filename, data):
    with pytest.raises(UnsupportedFileError):
        validate_document_bytes(filename, data)


def test_text_sniff_tolerates_multibyte_char_cut_at_boundary():
    # 8191 ASCII bytes + a 3-byte character straddles the 8 KB sniff window.
    data = b"a" * 8191 + "✓".encode() + b"tail"
    assert validate_document_bytes("long.txt", data) == "text/plain"


def test_empty_file_is_rejected():
    with pytest.raises(IntelVaultError) as exc:
        validate_document_bytes("empty.txt", b"")
    assert exc.value.status_code == 400


async def test_read_upload_limited_enforces_size():
    upload = UploadFile(file=io.BytesIO(b"x" * 2048), filename="big.txt")
    with pytest.raises(FileTooLargeError) as exc:
        await read_upload_limited(upload, max_bytes=1024)
    assert exc.value.status_code == 413


async def test_read_upload_limited_returns_bytes_within_limit():
    upload = UploadFile(file=io.BytesIO(b"x" * 1024), filename="ok.txt")
    assert await read_upload_limited(upload, max_bytes=1024) == b"x" * 1024


def test_content_disposition_handles_unicode_and_quotes():
    header = content_disposition('résumé "final".pdf')
    header.encode("latin-1")  # must be a valid HTTP header value
    assert 'filename="rsum final.pdf"' in header
    assert "filename*=UTF-8''r%C3%A9sum%C3%A9%20%22final%22.pdf" in header


def test_content_disposition_falls_back_for_non_latin_names():
    header = content_disposition("報告.pdf")
    assert 'filename=".pdf"' in header or 'filename="download"' in header
    assert "filename*=UTF-8''%E5%A0%B1%E5%91%8A.pdf" in header
