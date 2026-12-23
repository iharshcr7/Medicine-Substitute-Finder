"""Section-aware, cross-page chunk generation for approved RAG documents.

Chunking reads the extracted text stored in `rag_document_pages`, normalizes a
derived copy (the original extraction is never modified) and slices it along
document structure. Medical content is never summarized or rewritten: chunk
text is an exact slice of the normalized page text with edge whitespace
trimmed.

Sections are detected conservatively from recognizable headings. Unknown
headings stay `unknown` or inherit the previous section; no label is invented.
Every chunk records page references, hashes and the versions of the inputs it
was produced from.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import case, func, select, text, update
from sqlalchemy.orm import Session, selectinload

from app.models.medicine import Medicine
from app.models.rag_document import RagDocument
from app.models.rag_document_chunk import RagDocumentChunk
from app.models.rag_document_medicine_link import RagDocumentMedicineLink
from app.services.auth_service import Actor
from app.services.pdf_extraction_service import EXTRACTION_VERSION
from app.services.ocr_text_service import (
    effective_page_text,
    page_has_usable_text,
)
from app.services.rag_eligibility_service import document_eligibility
from app.services.rag_medicine_linking_service import approved_links_with_medicine
from app.services.rag_normalization_service import (
    NORMALIZATION_VERSION,
    is_table_like,
    normalize_and_store,
)
from app.services.rag_review_service import record_audit
from app.utils.text_hash import chunk_content_hash

CHUNKING_ALGORITHM_VERSION = "2.0.0"
DEFAULT_TARGET_TOKENS = 600
DEFAULT_OVERLAP_TOKENS = 75
MIN_TARGET_TOKENS = 100
MAX_TARGET_TOKENS = 2000
MAX_OVERLAP_TOKENS = 500

# Recognizable headings only. Values are structural labels, not medical claims.
SECTION_ALIASES = {
    # composition / description
    "composition": "composition",
    "qualitative and quantitative composition": "composition",
    "each tablet contains": "composition",
    "each capsule contains": "composition",
    "description": "general_information",
    "clinical pharmacology": "general_information",
    "pharmacology": "general_information",
    "pharmacological properties": "pharmacological_properties",
    "pharmacodynamics": "pharmacological_properties",
    "pharmacokinetics": "pharmacological_properties",
    # uses
    "indications": "indications",
    "indication": "indications",
    "therapeutic indications": "indications",
    "uses": "uses",
    "use": "uses",
    # dosage
    "dosage and administration": "dosage_and_administration",
    "dosage": "dosage_and_administration",
    "dose": "dosage_and_administration",
    "administration": "dosage_and_administration",
    "how to take": "dosage_and_administration",
    # safety
    "contraindications": "contraindications",
    "contraindication": "contraindications",
    "warnings": "warnings",
    "warning": "warnings",
    "boxed warning": "warnings",
    "warnings and precautions": "warnings",
    "special warnings and precautions for use": "warnings",
    "precautions": "precautions",
    "precaution": "precautions",
    "side effects": "side_effects",
    "side effect": "side_effects",
    "adverse reactions": "adverse_reactions",
    "adverse reaction": "adverse_reactions",
    "adverse effects": "adverse_reactions",
    "undesirable effects": "adverse_reactions",
    "drug interactions": "drug_interactions",
    "drug interaction": "drug_interactions",
    "interactions": "drug_interactions",
    "pregnancy": "pregnancy_and_lactation",
    "pregnancy and lactation": "pregnancy_and_lactation",
    "use in pregnancy": "pregnancy_and_lactation",
    "lactation": "pregnancy_and_lactation",
    "nursing mothers": "pregnancy_and_lactation",
    "fertility, pregnancy and lactation": "pregnancy_and_lactation",
    "overdose": "overdose",
    "overdosage": "overdose",
    # operations
    "storage": "storage",
    "storage and handling": "storage",
    "shelf life": "storage",
    "handling and storage": "storage",
    "manufacturer": "manufacturer_information",
    "manufactured by": "manufacturer_information",
    "marketed by": "manufacturer_information",
    "manufacturer information": "manufacturer_information",
    "patient information": "patient_information",
    "patient counseling information": "patient_information",
    "package leaflet": "patient_information",
    "references": "references",
}

_WORD_RE = re.compile(r"\S+")
_SENTENCE_END_RE = re.compile(r"[.!?][\"')\]]?$")
_NUMBERING_RE = re.compile(r"^\s*(?:section\s+)?\d+(?:\.\d+)*[.)\s:-]*", re.IGNORECASE)
_HEADING_NUMBER_RE = re.compile(r"^\s*(?:section\s+)?(\d+(?:\.\d+)*)[.)\s:-]*", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
MAX_HEADING_LENGTH = 120


class ChunkingError(ValueError):
    """Document is not approved/usable or chunk configuration is invalid."""


@dataclass
class _Line:
    page_id: UUID
    page_number: int
    text: str


@dataclass
class _Section:
    heading: str | None
    section_type: str
    hierarchy: list[str] = field(default_factory=list)
    lines: list[_Line] = field(default_factory=list)


@dataclass
class _ChunkDraft:
    page_id: UUID
    page_number: int
    section: str | None
    section_type: str
    section_hierarchy: list[str]
    text: str
    token_count: int
    char_count: int
    content_hash: str
    page_references: list[dict]


def normalize_heading(line: str) -> str:
    text = _NUMBERING_RE.sub("", str(line or "").strip().lower())
    return " ".join(_NON_ALNUM_RE.sub(" ", text).split())


def detect_heading(line: str) -> tuple[str, str] | None:
    """Return (original heading, section type) only for recognizable headings."""
    text = " ".join(str(line or "").split())
    if not text or len(text) > MAX_HEADING_LENGTH:
        return None
    section_type = SECTION_ALIASES.get(normalize_heading(text))
    if section_type is None:
        return None
    return text, section_type


def heading_number(line: str) -> str | None:
    match = _HEADING_NUMBER_RE.match(str(line or ""))
    return match.group(1) if match else None


def _update_hierarchy(
    stack: list[tuple[int, str]], heading: str, number: str | None
) -> list[str]:
    if number:
        level = number.count(".") + 1
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, heading))
    else:
        stack[:] = [(1, heading)]
    return [value for _, value in stack]


def split_page_into_sections(
    page_text: str, carried: tuple[str | None, str]
) -> tuple[list[tuple[str | None, str, str]], tuple[str | None, str]]:
    """Split one page into (heading, section_type, block) preserving text."""
    heading, section_type = carried
    blocks: list[tuple[str | None, str, str]] = []
    lines: list[str] = []

    def flush():
        block = "\n".join(lines).strip()
        if block:
            blocks.append((heading, section_type, block))

    for line in (page_text or "").splitlines():
        detected = detect_heading(line)
        if detected:
            flush()
            heading, section_type = detected
            lines = [line]
        else:
            lines.append(line)
    flush()
    return blocks, (heading, section_type)


def _iter_sections(pages: list) -> list[_Section]:
    """Group normalized lines into sections that may span page boundaries."""
    sections: list[_Section] = []
    current = _Section(heading=None, section_type="unknown")
    stack: list[tuple[int, str]] = []

    for page in pages:
        page_text = page.normalized_text
        if page_text is None:
            page_text = effective_page_text(page)
        for line in page_text.split("\n"):
            detected = detect_heading(line)
            if detected:
                if current.lines:
                    sections.append(current)
                heading, section_type = detected
                hierarchy = _update_hierarchy(stack, heading, heading_number(line))
                current = _Section(
                    heading=heading, section_type=section_type, hierarchy=hierarchy,
                )
            current.lines.append(_Line(page.id, page.page_number, line))

    if current.lines:
        sections.append(current)
    return sections


def _gap(text: str, words: list[re.Match], index: int) -> str:
    if index <= 0 or index >= len(words):
        return ""
    return text[words[index - 1].end():words[index].start()]


def _line_around(text: str, position: int) -> str:
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    return text[start:end if end != -1 else len(text)]


def _boundary_score(text: str, words: list[re.Match], index: int) -> int:
    """Prefer paragraph, then sentence, then line/table-row boundaries."""
    gap = _gap(text, words, index)
    if "\n\n" in gap:
        return 3
    score = 0
    if _SENTENCE_END_RE.search(words[index - 1].group(0)):
        score = 2
    elif "\n" in gap:
        score = 1
    if is_table_like(_line_around(text, words[index - 1].start())):
        score = max(score, 2)
    return score


def split_spans(text: str, target_tokens: int, overlap_tokens: int) -> list[tuple[int, int]]:
    """Character spans for one section's chunks, preferring structure boundaries.

    Spans are exact word-boundary ranges of the original text; no content is
    rewritten. Overlap reuses whole sentences only.
    """
    words = list(_WORD_RE.finditer(text))
    if not words:
        return []
    if len(words) <= target_tokens:
        return [(words[0].start(), words[-1].end())]

    spans: list[tuple[int, int]] = []
    start = 0
    while start < len(words):
        end = min(start + target_tokens, len(words))
        if end < len(words):
            best_index, best_score = None, 0
            for index in range(end, start + max(1, target_tokens // 2), -1):
                score = _boundary_score(text, words, index)
                if score > best_score:
                    best_index, best_score = index, score
            if best_index:
                end = best_index
        spans.append((words[start].start(), words[end - 1].end()))
        if end >= len(words):
            break

        next_start = end
        if overlap_tokens:
            for index in range(max(start + 1, end - overlap_tokens), end):
                if _boundary_score(text, words, index) >= 2:
                    next_start = index
                    break
        start = next_start
    return spans


def split_block(text: str, target_tokens: int, overlap_tokens: int) -> list[str]:
    """Split one section into chunks, preferring structure boundaries."""
    return [
        text[start:end].strip()
        for start, end in split_spans(text, target_tokens, overlap_tokens)
    ]


def _document(session: Session, document_id: UUID) -> RagDocument:
    document = session.scalar(
        select(RagDocument)
        .options(selectinload(RagDocument.pages))
        .where(RagDocument.id == document_id)
    )
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    return document


def _require_text(value, field: str) -> str:
    text_value = str(value or "").strip()
    if not text_value:
        raise ChunkingError(f"{field} is required")
    return text_value


def _validate_config(target_tokens: int, overlap_tokens: int) -> None:
    if not MIN_TARGET_TOKENS <= target_tokens <= MAX_TARGET_TOKENS:
        raise ChunkingError(
            f"target_tokens must be between {MIN_TARGET_TOKENS} and {MAX_TARGET_TOKENS}"
        )
    if not 0 <= overlap_tokens <= min(MAX_OVERLAP_TOKENS, target_tokens - 1):
        raise ChunkingError(
            f"overlap_tokens must be between 0 and "
            f"{min(MAX_OVERLAP_TOKENS, target_tokens - 1)}"
        )


def _usable_pages(document: RagDocument) -> tuple[list, list]:
    pages = sorted(document.pages, key=lambda page: page.page_number)
    usable = [page for page in pages if page_has_usable_text(page)]
    return pages, usable


# --------------------------------------------------------------------- metadata


def _decimal_text(value) -> str | None:
    return None if value is None else str(value)


def medicine_metadata_for_links(links: list[RagDocumentMedicineLink]) -> dict:
    """Verified medicine evidence for chunks. Approved links only."""
    scope_for = {
        "product_level": "product_specific",
        "composition_group": "composition_group",
        "ingredient_level": "ingredient_level",
    }
    scopes: set[str] = set()
    items: list[dict] = []
    for link in links:
        if link.link_status != "approved":
            continue
        medicine: Medicine = link.medicine
        scopes.add(scope_for.get(link.link_type, "general"))
        items.append({
            "link_id": str(link.id),
            "link_type": link.link_type,
            "medicine_id": medicine.id,
            "brand_name": medicine.brand_name,
            "manufacturer": (
                medicine.manufacturer.company_name if medicine.manufacturer else None
            ),
            "dosage_form": (
                medicine.dosage_form.name if medicine.dosage_form else None
            ),
            "release_type": medicine.release_type,
            "ingredients": [
                {
                    "name": ingredient.name,
                    "strength_value": _decimal_text(ingredient.strength_value),
                    "strength_unit": ingredient.strength_unit,
                    "denominator_value": _decimal_text(ingredient.denominator_value),
                    "denominator_unit": ingredient.denominator_unit,
                }
                for ingredient in medicine.ingredients
            ],
        })
    return {
        "evidence_scopes": sorted(scopes) or ["general"],
        "links": items,
    }


def generation_fingerprint(
    document: RagDocument, pages: list, links: list[RagDocumentMedicineLink]
) -> str:
    """Deterministic hash of every input that must invalidate chunks."""
    payload = {
        "document_hash": document.document_hash,
        "revision_date": (
            document.revision_date.isoformat() if document.revision_date else None
        ),
        "pages": [
            {
                "id": str(page.id),
                "page_number": page.page_number,
                "text_hash": hashlib.sha256(
                    effective_page_text(page).encode("utf-8")
                ).hexdigest(),
                "extraction_status": page.extraction_status,
                "ocr_required": bool(page.ocr_required),
                "ocr_status": page.ocr_status,
                "ocr_review_status": page.ocr_review_status,
                "ocr_version": int(page.ocr_version or 0),
            }
            for page in sorted(pages, key=lambda page: page.page_number)
        ],
        "approved_links": [
            {
                "id": str(link.id),
                "medicine_id": link.medicine_id,
                "link_type": link.link_type,
                "updated_at": link.updated_at.isoformat() if link.updated_at else None,
            }
            for link in links
        ],
        "normalization_version": NORMALIZATION_VERSION,
        "chunking_algorithm_version": CHUNKING_ALGORITHM_VERSION,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------- generation


def _lock_key(document_id: UUID) -> int:
    digest = hashlib.sha256(document_id.bytes).digest()
    value = int.from_bytes(digest[:8], "big", signed=False)
    return value - 2**64 if value >= 2**63 else value


def _draft_chunks(
    section: _Section, target_tokens: int, overlap_tokens: int
) -> list[_ChunkDraft]:
    full_text = "\n".join(line.text for line in section.lines)
    if not full_text.strip():
        return []

    spans: list[tuple[int, int, _Line]] = []
    offset = 0
    for line in section.lines:
        start = offset
        spans.append((start, start + len(line.text), line))
        offset += len(line.text) + 1

    drafts: list[_ChunkDraft] = []
    for start, end in split_spans(full_text, target_tokens, overlap_tokens):
        piece = full_text[start:end].strip()
        if not piece:
            continue
        references: list[dict] = []
        seen: set[str] = set()
        for line_start, line_end, line in spans:
            if line_end > start and line_start < end and str(line.page_id) not in seen:
                seen.add(str(line.page_id))
                references.append({
                    "page_id": str(line.page_id),
                    "page_number": line.page_number,
                })
        if not references:
            continue
        drafts.append(_ChunkDraft(
            page_id=UUID(references[0]["page_id"]),
            page_number=references[0]["page_number"],
            section=section.heading,
            section_type=section.section_type,
            section_hierarchy=list(section.hierarchy),
            text=piece,
            token_count=len(piece.split()),
            char_count=len(piece),
            content_hash=chunk_content_hash(piece),
            page_references=references,
        ))
    return drafts


def _record_failure(session: Session, document_id: UUID, *, actor: Actor,
                    reason: str, version: int | None, error: str) -> None:
    """Failure audit survives the rolled-back generation transaction."""
    document = session.get(RagDocument, document_id)
    if document is None:
        return
    try:
        record_audit(
            session, document,
            actor=actor, review_action="chunk_generation_failed",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason,
            metadata={
                "chunk_version": version,
                "error": error[:300],
            },
        )
        session.commit()
    except Exception:  # audit must never mask the original failure
        session.rollback()


def generate_chunks(
    session: Session,
    document_id: UUID,
    *,
    actor: Actor,
    reason: str,
    target_tokens: int = DEFAULT_TARGET_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
) -> dict:
    """Generate a new chunk version for an eligible document.

    Previous chunks stay in the table with `is_active = false`; they are never
    overwritten. Activation happens in one transaction, so a failure leaves the
    previous version active.
    """
    _require_text(actor.identifier, "reviewer_identifier")
    reason_text = _require_text(reason, "reason")
    _validate_config(target_tokens, overlap_tokens)

    document = _document(session, document_id)
    links = approved_links_with_medicine(session, document.id)
    evaluation = document_eligibility(document, links)
    if not evaluation["eligible"]:
        raise ChunkingError(
            "Document is not eligible for chunk generation: "
            + ", ".join(evaluation["reasons"])
        )

    pages, usable = _usable_pages(document)
    if not usable:
        raise ChunkingError("No usable extracted pages to chunk")

    version: int | None = None
    try:
        # Serialize concurrent generations for the same document.
        session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_key(document.id)}
        )
        normalization = normalize_and_store(
            session, document, pages, actor=actor, reason=reason_text,
        )
        links = approved_links_with_medicine(session, document.id)
        metadata = medicine_metadata_for_links(links)
        fingerprint = generation_fingerprint(document, pages, links)

        previous_version = session.scalar(
            select(func.max(RagDocumentChunk.chunk_version)).where(
                RagDocumentChunk.document_id == document.id
            )
        ) or 0
        version = previous_version + 1
        superseded_at = datetime.now(timezone.utc)
        deactivated = session.execute(
            update(RagDocumentChunk)
            .where(RagDocumentChunk.document_id == document.id,
                   RagDocumentChunk.is_active.is_(True))
            .values(is_active=False, superseded_at=superseded_at)
        ).rowcount

        sections = _iter_sections(usable)
        drafts: list[_ChunkDraft] = []
        for section in sections:
            drafts.extend(_draft_chunks(section, target_tokens, overlap_tokens))
        if not drafts:
            raise ChunkingError("No chunks could be generated from usable pages")

        record_audit(
            session, document,
            actor=actor, review_action="chunk_generation_started",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason_text,
            metadata={
                "chunk_version": version,
                "previous_version": previous_version or None,
                "target_tokens": target_tokens,
                "overlap_tokens": overlap_tokens,
                "normalization_version": normalization.normalization_version,
                "chunking_algorithm_version": CHUNKING_ALGORITHM_VERSION,
            },
        )

        for index, draft in enumerate(drafts):
            session.add(RagDocumentChunk(
                document_id=document.id,
                page_id=draft.page_id,
                chunk_index=index,
                chunk_version=version,
                is_active=True,
                chunk_text=draft.text,
                token_count=draft.token_count,
                char_count=draft.char_count,
                section=draft.section,
                section_type=draft.section_type,
                section_hierarchy=draft.section_hierarchy,
                content_hash=draft.content_hash,
                page_number=draft.page_number,
                page_references=draft.page_references,
                source_pdf_hash=document.document_hash,
                extraction_version=EXTRACTION_VERSION,
                normalization_version=normalization.normalization_version,
                chunking_algorithm_version=CHUNKING_ALGORITHM_VERSION,
                generation_fingerprint=fingerprint,
                medicine_metadata=metadata,
            ))

        record_audit(
            session, document,
            actor=actor, review_action="chunk_generation_completed",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason_text,
            metadata={
                "chunk_version": version,
                "chunks_created": len(drafts),
                "chunks_deactivated": deactivated,
                "pages_used": len(usable),
                "pages_excluded": len(pages) - len(usable),
                "generation_fingerprint": fingerprint,
                "evidence_scopes": metadata["evidence_scopes"],
                "medicine_links": len(metadata["links"]),
            },
        )
        if deactivated:
            record_audit(
                session, document,
                actor=actor, review_action="chunk_version_superseded",
                previous_status=document.verification_status,
                new_status=document.verification_status,
                review_reason=reason_text,
                metadata={
                    "superseded_version": previous_version or None,
                    "new_version": version,
                    "chunks_superseded": deactivated,
                },
            )
        session.commit()
    except Exception as exc:
        session.rollback()
        _record_failure(
            session, document_id, actor=actor, reason=reason_text,
            version=version, error=f"{type(exc).__name__}: {exc}",
        )
        raise

    return {
        "document_id": str(document.id),
        "chunk_version": version,
        "chunks_created": len(drafts),
        "chunks_rejected": 0,
        "chunks_deactivated": deactivated,
        "pages_used": len(usable),
        "pages_excluded": len(pages) - len(usable),
        "normalization_version": normalization.normalization_version,
        "chunking_algorithm_version": CHUNKING_ALGORITHM_VERSION,
        "generation_fingerprint": fingerprint,
        "evidence_scopes": metadata["evidence_scopes"],
    }


# ---------------------------------------------------------------------- queries


def list_chunks(
    session: Session,
    document_id: UUID,
    *,
    page: int = 1,
    page_size: int = 50,
    active_only: bool = False,
    chunk_version: int | None = None,
) -> tuple[RagDocument, list[RagDocumentChunk], int]:
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    conditions = [RagDocumentChunk.document_id == document.id]
    if active_only:
        conditions.append(RagDocumentChunk.is_active.is_(True))
    if chunk_version is not None:
        conditions.append(RagDocumentChunk.chunk_version == chunk_version)
    total = session.scalar(
        select(func.count()).select_from(RagDocumentChunk).where(*conditions)
    ) or 0
    rows = list(session.scalars(
        select(RagDocumentChunk)
        .where(*conditions)
        .order_by(RagDocumentChunk.chunk_version.desc(),
                  RagDocumentChunk.chunk_index)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ))
    return document, rows, total


def get_chunk(
    session: Session, document_id: UUID, chunk_id: UUID
) -> tuple[RagDocument, RagDocumentChunk]:
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    chunk = session.scalar(
        select(RagDocumentChunk).where(
            RagDocumentChunk.id == chunk_id,
            RagDocumentChunk.document_id == document.id,
        )
    )
    if chunk is None:
        raise LookupError(f"Chunk {chunk_id} not found for this document")
    return document, chunk


def chunk_versions(session: Session, document_id: UUID) -> tuple[RagDocument, list[dict]]:
    """Per-version aggregates in one query (no N+1 over chunks)."""
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    active = func.sum(case((RagDocumentChunk.is_active.is_(True), 1), else_=0))
    rows = session.execute(
        select(
            RagDocumentChunk.chunk_version,
            func.count(),
            active,
            func.min(RagDocumentChunk.created_at),
            func.max(RagDocumentChunk.superseded_at),
            func.min(RagDocumentChunk.generation_fingerprint),
            func.min(RagDocumentChunk.chunking_algorithm_version),
            func.min(RagDocumentChunk.normalization_version),
        )
        .where(RagDocumentChunk.document_id == document.id)
        .group_by(RagDocumentChunk.chunk_version)
        .order_by(RagDocumentChunk.chunk_version.desc())
    ).all()
    current = max(
        (row[0] for row in rows if (row[2] or 0) > 0), default=None
    )
    items = [{
        "chunk_version": row[0],
        "total_chunks": row[1],
        "active_chunks": int(row[2] or 0),
        "created_at": row[3],
        "superseded_at": row[4],
        "generation_fingerprint": row[5],
        "chunking_algorithm_version": row[6],
        "normalization_version": row[7],
        "is_current": row[0] == current,
    } for row in rows]
    return document, items
