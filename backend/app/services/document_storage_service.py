"""Immutable, content-addressed storage for uploaded medicine documents.

Files are stored as raw/<first two hash characters>/<sha256>.pdf. The original
filename is metadata only and never becomes part of the filesystem path.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.utils.file_hash import sha256_bytes, sha256_file

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STORAGE_ROOT = PROJECT_ROOT / "data" / "rag_documents" / "raw"
DEFAULT_MAX_FILE_BYTES = 25 * 1024 * 1024
PDF_SIGNATURE = b"%PDF-"


class DocumentStorageError(ValueError):
    """Base error for rejected or unsafe documents."""


class InvalidPdfError(DocumentStorageError):
    """The uploaded bytes are not a PDF."""


class DocumentTooLargeError(DocumentStorageError):
    """The uploaded file exceeds the configured maximum size."""


class UnsafeDocumentError(DocumentStorageError):
    """Stored content does not match its hash identity."""


@dataclass(frozen=True)
class StoredDocument:
    document_hash: str
    path: Path
    file_size_bytes: int
    created: bool


class DocumentStorageService:
    def __init__(self, root: Path | None = None, max_file_bytes: int | None = None):
        configured_root = root or os.getenv("RAG_DOCUMENT_ROOT") or DEFAULT_STORAGE_ROOT
        self.root = Path(configured_root)
        configured_max = max_file_bytes or os.getenv("RAG_MAX_DOCUMENT_BYTES") \
            or DEFAULT_MAX_FILE_BYTES
        self.max_file_bytes = int(configured_max)
        if self.max_file_bytes < 1:
            raise ValueError("max_file_bytes must be positive")

    def store_pdf(self, content: bytes, original_filename: str | None) -> StoredDocument:
        """Store PDF bytes once per SHA-256; never overwrite existing content."""
        if not content:
            raise InvalidPdfError("Uploaded file is empty")
        if len(content) > self.max_file_bytes:
            raise DocumentTooLargeError(
                f"Document is {len(content)} bytes; the maximum is {self.max_file_bytes}"
            )
        if PDF_SIGNATURE not in content[:1024]:
            raise InvalidPdfError("File signature is not PDF (%PDF-)")

        digest = sha256_bytes(content)
        path = self.root / digest[:2] / f"{digest}.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)

        if path.exists():
            if sha256_file(path) != digest:
                raise UnsafeDocumentError(
                    "An existing document does not match its content hash"
                )
            return StoredDocument(digest, path, len(content), created=False)

        try:
            with path.open("xb") as handle:  # exclusive create: no overwrite
                handle.write(content)
        except FileExistsError:
            pass  # another writer won the race; verify below
        except Exception:
            path.unlink(missing_ok=True)
            raise

        if sha256_file(path) != digest:
            raise UnsafeDocumentError(
                "Stored document does not match its content hash"
            )
        return StoredDocument(digest, path, len(content), created=True)

    @staticmethod
    def safe_original_filename(filename: str | None) -> str:
        """Basename only, no directory components or NUL bytes."""
        name = Path(str(filename or "")).name.replace("\x00", "").strip()
        return name[:500] or "document.pdf"
