"""Text normalization for catalogue search.

Matching only: responses always return the original medicine names.
"""

import re
import unicodedata

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_LIKE_SPECIAL_RE = re.compile(r"([\\%_])")


def normalize_text(value: str) -> str:
    """Lowercase, unify punctuation to spaces and collapse repeated spaces."""
    text = unicodedata.normalize("NFKC", str(value or "")).lower()
    return " ".join(_NON_ALNUM_RE.sub(" ", text).split())


def query_tokens(value: str) -> list[str]:
    return normalize_text(value).split()


def escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards so user input matches literally."""
    return _LIKE_SPECIAL_RE.sub(r"\\\1", value)


def like_contains(value: str) -> str:
    return f"%{escape_like(normalize_text(value))}%"


def like_prefix(value: str) -> str:
    return f"{escape_like(normalize_text(value))}%"
