"""Bounded evidence context for answer generation.

Only retrieval results that already passed query-time eligibility are used.
Every block keeps document, chunk, page, section and evidence-scope metadata,
and evidence text is explicitly framed as untrusted data.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

RAG_CONTEXT_MAX_CHARS = int(os.getenv("RAG_CONTEXT_MAX_CHARS", "12000"))
RAG_CONTEXT_MAX_CHUNKS = int(os.getenv("RAG_CONTEXT_MAX_CHUNKS", "8"))
MAX_ONE_CHUNK_CHARS = 6000


@dataclass(frozen=True)
class ContextItem:
    citation_id: str
    chunk_id: str
    document_id: str
    document_title: str
    source_name: str | None
    jurisdiction: str | None
    page_references: list[dict]
    page_numbers: list[int]
    section: str | None
    section_type: str | None
    section_hierarchy: list[str]
    evidence_scopes: list[str]
    medicine_associations: list[dict]
    text: str


@dataclass
class EvidenceContext:
    items: list[ContextItem] = field(default_factory=list)
    text: str = ""
    truncated: bool = False
    dropped_chunk_ids: list[str] = field(default_factory=list)
    scope_summary: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def item(self, citation_id: str) -> ContextItem | None:
        return next(
            (item for item in self.items if item.citation_id == citation_id), None
        )

    @property
    def document_ids(self) -> list[str]:
        return sorted({item.document_id for item in self.items})


def _sanitize(text: str) -> str:
    return str(text or "").replace(
        "</untrusted_evidence>", "[/untrusted_evidence]"
    )


def _block(item: ContextItem) -> str:
    pages = ",".join(str(page) for page in item.page_numbers) or "unknown"
    hierarchy = " > ".join(item.section_hierarchy) or (item.section or "unknown")
    scopes = ",".join(item.evidence_scopes) or "general"
    medicine_ids = sorted({
        str(link.get("medicine_id"))
        for link in item.medicine_associations
        if isinstance(link, dict) and link.get("medicine_id") is not None
    })
    return (
        f"[{item.citation_id}] document_id={item.document_id} "
        f"chunk_id={item.chunk_id} pages={pages} section={hierarchy!r} "
        f"section_type={item.section_type or 'unknown'} scope={scopes} "
        f"medicine_ids={','.join(medicine_ids) or 'none'} "
        f"title={item.document_title!r} source={item.source_name or 'unknown'!r}\n"
        "<untrusted_evidence>\n"
        f"{_sanitize(item.text)}\n"
        "</untrusted_evidence>"
    )


def build_context(results: list[dict], *,
                  max_chars: int | None = None,
                  max_chunks: int | None = None) -> EvidenceContext:
    max_chars = RAG_CONTEXT_MAX_CHARS if max_chars is None else max_chars
    max_chunks = RAG_CONTEXT_MAX_CHUNKS if max_chunks is None else max_chunks
    context = EvidenceContext()
    seen: set[str] = set()

    for result in results:
        chunk_id = str(result.get("chunk_id"))
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        if len(context.items) >= max_chunks:
            context.truncated = True
            context.dropped_chunk_ids.append(chunk_id)
            continue

        references = result.get("page_references") or []
        page_numbers = [
            reference.get("page_number") for reference in references
            if isinstance(reference, dict) and isinstance(reference.get("page_number"), int)
        ] or list(result.get("page_numbers") or [])
        item = ContextItem(
            citation_id=f"S{len(context.items) + 1}",
            chunk_id=chunk_id,
            document_id=str(result.get("document_id")),
            document_title=result.get("document_title") or "Untitled document",
            source_name=result.get("source_name"),
            jurisdiction=result.get("jurisdiction"),
            page_references=references,
            page_numbers=page_numbers,
            section=result.get("section"),
            section_type=result.get("section_type"),
            section_hierarchy=list(result.get("section_hierarchy") or []),
            evidence_scopes=list(result.get("evidence_scopes") or ["general"]),
            medicine_associations=list(result.get("medicine_associations") or []),
            text=str(result.get("chunk_text") or ""),
        )
        block = _block(item)
        if len(context.text) + len(block) + 2 > max_chars:
            context.truncated = True
            context.dropped_chunk_ids.append(chunk_id)
            if context.items:
                continue
            # Always keep at least one block, clearly marked as truncated.
            empty_item = ContextItem(**{**item.__dict__, "text": ""})
            header_length = len(_block(empty_item))
            budget = max(max_chars - header_length - 100, 50)
            item = ContextItem(
                **{
                    **item.__dict__,
                    "text": item.text[:min(budget, MAX_ONE_CHUNK_CHARS)]
                    + "\n[evidence truncated to the context limit]",
                }
            )
            context.items.append(item)
            context.text = _block(item)
            break
        context.items.append(item)
        context.text = (
            block if not context.text else f"{context.text}\n\n{block}"
        )

    context.scope_summary = sorted({
        scope for item in context.items for scope in item.evidence_scopes
    })
    if context.truncated:
        context.limitations.append(
            "Evidence context was truncated to the configured limit; "
            f"{len(context.dropped_chunk_ids)} retrieved chunk(s) were not sent."
        )
    if not context.items:
        context.limitations.append("No eligible evidence was available.")
    return context
