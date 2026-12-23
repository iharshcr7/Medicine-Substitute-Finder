"""Small shared validation helpers."""

import re

_HTTP_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


def is_http_url(value) -> bool:
    """True for an explicit http(s) URL; a domain name alone is not enough."""
    return bool(_HTTP_URL_RE.match(str(value or "").strip()))
