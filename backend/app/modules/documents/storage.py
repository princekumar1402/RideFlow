"""
RideFlow — Pluggable Private KYC Document Storage & Scanner Hook (Milestone 16)

Provides:
- `DocumentStorageProvider` protocol (for local dev/test and future S3).
- `LocalPrivateDocumentStorage` storing files outside public/webroot paths.
- `DocumentScanner` protocol + `NoOpDocumentScanner` integration hook.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Protocol
import uuid

from app.core.config import settings

_BACKEND_ROOT = Path(__file__).resolve().parents[3]


class DocumentStorageError(Exception):
    """Raised on storage read/write/path-containment failures."""


class DocumentStorageProvider(Protocol):
    provider_name: str

    def put_object(self, key: str, data: bytes, content_type: str) -> None: ...

    def open_stream(self, key: str, *, chunk_size: int = 65536) -> Iterator[bytes]: ...

    def delete_object(self, key: str) -> None: ...


class DocumentScanner(Protocol):
    """Optional malware scanning hook (deferred implementation)."""

    async def scan(self, data: bytes, content_type: str) -> None: ...


class NoOpDocumentScanner:
    """Default no-op scanner preserving the integration boundary for future AV."""

    async def scan(self, data: bytes, content_type: str) -> None:
        return None


def build_storage_key(
    *,
    owner_type: str,
    owner_id: uuid.UUID,
    category: str,
    extension: str,
) -> str:
    """Generate a collision-free, non-guessable storage key."""
    return f"kyc/{owner_type}/{owner_id}/{category}/{uuid.uuid4().hex}.{extension}"


class LocalPrivateDocumentStorage:
    """Private local filesystem storage outside any publicly served directory."""

    provider_name = "local"

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, key: str) -> Path:
        if not key or key.startswith("/") or "\\" in key or ".." in key.split("/"):
            raise DocumentStorageError("Invalid storage key.")
        candidate = (self.base_dir / key).resolve()
        if not candidate.is_relative_to(self.base_dir) or candidate == self.base_dir:
            raise DocumentStorageError("Storage path escapes private root.")
        return candidate

    def put_object(self, key: str, data: bytes, content_type: str) -> None:
        target = self._resolve_safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp_path.write_bytes(data)
            tmp_path.replace(target)
        except OSError as exc:
            tmp_path.unlink(missing_ok=True)
            raise DocumentStorageError("Failed to persist document object.") from exc

    def open_stream(self, key: str, *, chunk_size: int = 65536) -> Iterator[bytes]:
        target = self._resolve_safe_path(key)
        if not target.is_file():
            raise DocumentStorageError("Stored document object not found.")

        def _iter() -> Iterator[bytes]:
            with target.open("rb") as handle:
                while True:
                    chunk = handle.read(chunk_size)
                    if not chunk:
                        break
                    yield chunk

        return _iter()

    def delete_object(self, key: str) -> None:
        try:
            target = self._resolve_safe_path(key)
            target.unlink(missing_ok=True)
        except (DocumentStorageError, OSError):
            pass


def get_document_storage() -> DocumentStorageProvider:
    """Resolve the configured private storage backend (local in M16)."""
    configured = Path(settings.KYC_LOCAL_STORAGE_DIR)
    base_dir = configured if configured.is_absolute() else (_BACKEND_ROOT / configured)
    return LocalPrivateDocumentStorage(base_dir)
