"""
RideFlow — KYC Document Content & Filename Validation (Milestone 16)

Validates file size limits, sanitizes display filenames, and inspects magic
bytes rather than trusting client-supplied MIME types or file extensions.
"""

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

from fastapi import UploadFile

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_MIME_TO_EXTENSION: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "application/pdf": "pdf",
}


class DocumentValidationError(Exception):
    """Raised when an uploaded file fails format or content validation."""


class DocumentTooLargeError(Exception):
    """Raised when an uploaded file exceeds the configured byte limit."""


@dataclass(frozen=True)
class ValidatedUploadPayload:
    content: bytes
    content_type: str
    extension: str
    file_size_bytes: int
    sha256_checksum: str
    sanitized_filename: str


def sanitize_display_filename(raw_filename: str | None, *, fallback_ext: str) -> str:
    """Strip path components and unsafe characters for safe metadata display."""
    base = Path(raw_filename or "").name.strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        return f"document.{fallback_ext}"
    if len(cleaned) > 255:
        stem = cleaned[: 255 - len(fallback_ext) - 1]
        return f"{stem}.{fallback_ext}"
    return cleaned


def detect_mime_from_magic_bytes(data: bytes) -> str | None:
    """Identify JPEG, PNG, or PDF solely from leading magic bytes."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return None


async def read_and_validate_upload(
    upload: UploadFile,
    *,
    allowed_mime_types: frozenset[str],
    max_size_bytes: int,
) -> ValidatedUploadPayload:
    """Stream upload bytes with early size abort, magic-byte inspection, and SHA-256."""
    chunks: list[bytes] = []
    total_size = 0
    chunk_size = 64 * 1024

    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_size_bytes:
            raise DocumentTooLargeError(
                f"File exceeds maximum allowed size of {max_size_bytes} bytes."
            )
        chunks.append(chunk)

    if total_size == 0:
        raise DocumentValidationError("Uploaded file is empty.")

    content = b"".join(chunks)
    detected_mime = detect_mime_from_magic_bytes(content)
    if detected_mime is None or detected_mime not in allowed_mime_types:
        raise DocumentValidationError(
            "Unsupported or invalid file content. Allowed formats: JPEG, PNG, PDF."
        )

    extension = _MIME_TO_EXTENSION[detected_mime]
    checksum = hashlib.sha256(content).hexdigest()
    safe_name = sanitize_display_filename(upload.filename, fallback_ext=extension)

    return ValidatedUploadPayload(
        content=content,
        content_type=detected_mime,
        extension=extension,
        file_size_bytes=total_size,
        sha256_checksum=checksum,
        sanitized_filename=safe_name,
    )
