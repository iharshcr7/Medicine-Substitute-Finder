"""Stable hashing of medical text without changing the stored content."""

import hashlib
import re
import unicodedata

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_chunk_content(text: str) -> str:
    """Identity normalization only: Unicode NFKC and collapsed whitespace."""
    normalized = unicodedata.normalize("NFKC", text or "")
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def chunk_content_hash(text: str) -> str:
    return hashlib.sha256(
        normalize_chunk_content(text).encode("utf-8")
    ).hexdigest()
