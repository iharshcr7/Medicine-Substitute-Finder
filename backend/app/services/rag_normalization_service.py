"""Deterministic normalization of extracted pharmaceutical page text.

The original extraction (`rag_document_pages.extracted_text`) is never
modified. The normalized copy is stored separately with its version and
timestamp. Normalization only touches layout: whitespace, line endings and
clearly repeated running headers/footers. Words, numbers, units and medical
terminology are left exactly as extracted - no LLM, no spelling correction,
no summarization.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import ceil

from sqlalchemy.orm import Session

from app.models.rag_document import RagDocument
from app.models.rag_document_page import RagDocumentPage
from app.services.auth_service import Actor
from app.services.ocr_text_service import effective_page_text
from app.services.rag_review_service import record_audit

NORMALIZATION_VERSION = "1.0.0"
MIN_PAGES_FOR_HEADER_DETECTION = 3
HEADER_FOOTER_WINDOW = 2
MAX_HEADER_FOOTER_LENGTH = 120

_NBSP_RE = re.compile("\u00a0")
_HORIZONTAL_SPACE_RE = re.compile(r"[ \t]+")
_TABLE_GAP_RE = re.compile(r"\S {2,}\S")
_SENTENCE_END_RE = re.compile(r"[.!?]$")
MAX_TABLE_ROW_LENGTH = 100


@dataclass(frozen=True)
class NormalizedPage:
    page_id: object
    page_number: int
    original_text: str
    normalized_text: str
    removed_lines: tuple[str, ...] = ()


@dataclass
class NormalizationSummary:
    normalization_version: str = NORMALIZATION_VERSION
    normalized_at: str = ""
    pages_total: int = 0
    pages_changed: int = 0
    removed_header_footer_lines: list[str] = field(default_factory=list)


def is_table_like(line: str) -> bool:
    """Column-aligned rows, tab-separated cells or pipe tables.

    A single wide gap counts only for short rows without sentence punctuation,
    so ordinary prose with accidental double spaces is still normalized.
    """
    line = line or ""
    if "\t" in line or "|" in line:
        return True
    if not _TABLE_GAP_RE.search(line):
        return False
    stripped = line.strip()
    return (
        len(stripped) <= MAX_TABLE_ROW_LENGTH
        and not _SENTENCE_END_RE.search(stripped)
    )


def _clean_line(line: str) -> str:
    return _NBSP_RE.sub(" ", line).rstrip()


def _normalize_line(line: str) -> str:
    if not line.strip():
        return ""
    if is_table_like(line):
        # Column alignment is content for tables: keep internal spacing.
        return line.rstrip()
    return _HORIZONTAL_SPACE_RE.sub(" ", line).strip()


def _nonempty_positions(lines: list[str]) -> list[int]:
    return [index for index, line in enumerate(lines) if line.strip()]


def detect_repeated_header_footer_lines(pages: list) -> set[str]:
    """Lines repeated at the top/bottom of most pages are running headers/footers.

    Conservative on purpose: a line must appear in a boundary position on at
    least three pages and on half of the pages with text. Interior occurrences
    are never removed.
    """
    texts = [str(getattr(page, "extracted_text", "") or "") for page in pages]
    texts = [
        text.replace("\r\n", "\n").replace("\r", "\n") for text in texts if text.strip()
    ]
    if len(texts) < MIN_PAGES_FOR_HEADER_DETECTION:
        return set()

    counts: Counter[str] = Counter()
    for text in texts:
        lines = [_clean_line(line) for line in text.split("\n")]
        positions = _nonempty_positions(lines)
        boundary = positions[:HEADER_FOOTER_WINDOW] + positions[-HEADER_FOOTER_WINDOW:]
        for candidate in {lines[index].strip() for index in boundary}:
            if candidate and len(candidate) <= MAX_HEADER_FOOTER_LENGTH:
                counts[candidate] += 1

    threshold = max(MIN_PAGES_FOR_HEADER_DETECTION, ceil(len(texts) / 2))
    return {line for line, count in counts.items() if count >= threshold}


def normalize_page_text(
    text: str, repeated_lines: set[str] | None = None
) -> tuple[str, list[str]]:
    """Normalize one page; returns (normalized text, removed boundary lines)."""
    repeated_lines = repeated_lines or set()
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    positions = _nonempty_positions(lines)
    boundary = set(positions[:HEADER_FOOTER_WINDOW] + positions[-HEADER_FOOTER_WINDOW:])

    kept: list[str] = []
    removed: list[str] = []
    for index, raw in enumerate(lines):
        line = _clean_line(raw)
        if index in boundary and line.strip() in repeated_lines:
            removed.append(line.strip())
            continue
        kept.append(_normalize_line(line))

    # Collapse blank runs while keeping one blank line between paragraphs.
    output: list[str] = []
    blank = False
    for line in kept:
        if not line:
            if output and not blank:
                output.append("")
            blank = True
            continue
        output.append(line)
        blank = False
    return "\n".join(output).strip("\n"), removed


def normalize_document_pages(pages: list) -> list[NormalizedPage]:
    """Normalize every page of one document consistently."""
    ordered = sorted(pages, key=lambda page: page.page_number)
    repeated = detect_repeated_header_footer_lines(ordered)
    results: list[NormalizedPage] = []
    for page in ordered:
        original = effective_page_text(page)
        normalized, removed = normalize_page_text(original, repeated)
        results.append(NormalizedPage(
            page_id=page.id,
            page_number=page.page_number,
            original_text=original,
            normalized_text=normalized,
            removed_lines=tuple(removed),
        ))
    return results


def normalize_and_store(
    session: Session,
    document: RagDocument,
    pages: list[RagDocumentPage],
    *,
    actor: Actor,
    reason: str,
    audit: bool = True,
) -> NormalizationSummary:
    """Persist normalized copies without touching extracted_text.

    The caller owns the transaction: nothing is committed here.
    """
    results = normalize_document_pages(pages)
    by_id = {page.id: page for page in pages}
    now = datetime.now(timezone.utc)
    summary = NormalizationSummary(
        normalized_at=now.isoformat(), pages_total=len(results),
    )
    for result in results:
        page = by_id[result.page_id]
        metadata = {
            "normalization_version": NORMALIZATION_VERSION,
            "normalized_at": now.isoformat(),
            "removed_header_footer_lines": list(result.removed_lines),
        }
        if (
            page.normalized_text != result.normalized_text
            or page.normalization_version != NORMALIZATION_VERSION
        ):
            page.normalized_text = result.normalized_text
            page.normalization_version = NORMALIZATION_VERSION
            page.normalized_at = now
            page.normalization_metadata = metadata
            summary.pages_changed += 1
        summary.removed_header_footer_lines.extend(result.removed_lines)

    summary.removed_header_footer_lines = sorted(set(
        summary.removed_header_footer_lines
    ))
    if audit and summary.pages_changed:
        record_audit(
            session, document,
            actor=actor,
            review_action="document_normalized",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason,
            metadata={
                "normalization_version": NORMALIZATION_VERSION,
                "pages_normalized": summary.pages_changed,
                "pages_total": summary.pages_total,
                "removed_header_footer_lines":
                    summary.removed_header_footer_lines,
            },
        )
    return summary
