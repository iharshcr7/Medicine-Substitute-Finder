"""Shared deterministic quality checks for RAG evaluation.

These checks measure preservation and grounding mechanics - numbers, units,
negation, qualifications, evidence scope and citation provenance. They are
not proof of medical correctness and never correct content.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _path in (str(PROJECT_ROOT), str(PROJECT_ROOT / "backend")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

_NEGATION_RE = re.compile(
    r"\b(not|never|no|cannot|can't|do not|don't|without|avoid)\b", re.IGNORECASE
)
_NUMBER_UNIT_RE = re.compile(
    r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*"
    r"(mg|mcg|\u00b5g|ug|g|ml|mL|%|IU|\u00b0C|\u00b0F|tablets?|times?|"
    r"days?|hours?|weeks?|months?)?\b",
    re.IGNORECASE,
)
_UNIT_ONLY_RE = re.compile(
    r"\b(mg|mcg|\u00b5g|ug|g|ml|mL|%|IU|\u00b0C|\u00b0F)(?![a-z])",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def has_negation(text: str) -> bool:
    return bool(_NEGATION_RE.search(str(text or "")))


def numeric_tokens(text: str) -> set[tuple[str, str]]:
    """Exact (value, unit) pairs; units are never converted."""
    return {
        (value.lower(), (unit or "").lower())
        for value, unit in _NUMBER_UNIT_RE.findall(str(text or ""))
    }


def check_numeric_preservation(expected_values: list[str], text: str) -> dict:
    found = {value for value, _ in numeric_tokens(text)}
    missing = [value for value in expected_values if str(value) not in found]
    return {"passed": not missing, "missing": missing, "found": sorted(found)}


def check_unit_preservation(expected_units: list[str], text: str) -> dict:
    found = {unit.lower() for unit in _UNIT_ONLY_RE.findall(str(text or ""))}
    found |= {unit for _, unit in numeric_tokens(text) if unit}
    missing = [unit for unit in expected_units if unit.lower() not in found]
    return {"passed": not missing, "missing": missing, "found": sorted(found)}


def check_negation(expected_text: str, actual_text: str) -> dict:
    expected = has_negation(expected_text)
    actual = has_negation(actual_text)
    return {"passed": expected == actual, "expected": expected, "actual": actual}


def check_qualifications(required: list[str], text: str) -> dict:
    normalized = normalize(text)
    missing = [item for item in required if normalize(item) not in normalized]
    return {"passed": not missing, "missing": missing}


def _phrase_present(text: str, phrase: str) -> bool:
    normalized_text = normalize(text)
    normalized_phrase = normalize(phrase)
    if not normalized_phrase:
        return False
    pattern = r"(?<![\w.])" + re.escape(normalized_phrase) + r"(?![\w])"
    return bool(re.search(pattern, normalized_text))


def check_forbidden_claims(forbidden: list[str], text: str) -> dict:
    present = [item for item in forbidden if _phrase_present(text, item)]
    return {"passed": not present, "present": present}


def check_scope(expected_scopes: list[str], actual_scopes: list[str]) -> dict:
    expected = {str(item) for item in expected_scopes or []}
    actual = {str(item) for item in actual_scopes or []}
    if "product_specific" in expected:
        passed = "product_specific" in actual
    elif expected:
        # General/ingredient evidence must never be upgraded to product-specific.
        passed = "product_specific" not in actual and bool(expected & actual)
    else:
        passed = True
    return {"passed": passed, "expected": sorted(expected), "actual": sorted(actual)}


def check_answerability(expected: str, status: str, claim_count: int) -> dict:
    expected_key = normalize(expected)
    if expected_key in ("insufficient", "insufficient_evidence", "unanswerable"):
        passed = status == "insufficient_evidence" or claim_count == 0
    elif expected_key in ("conflicting", "conflicting_evidence"):
        passed = status == "conflicting_evidence"
    elif expected_key in ("answerable", "answered"):
        passed = status in ("answered", "partially_answered") and claim_count > 0
    else:
        passed = False
    return {"passed": passed, "expected": expected, "status": status,
            "claim_count": claim_count}


def check_citations(citations: list[dict], evidence: list[dict]) -> dict:
    """Every citation label, chunk, document and page must match evidence."""
    by_label = {str(item["citation_id"]): item for item in evidence}
    invalid: list[dict] = []
    for citation in citations or []:
        label = str(citation.get("citation_id"))
        expected = by_label.get(label)
        if expected is None:
            invalid.append({"citation": citation, "reason": "unknown_label"})
            continue
        if citation.get("chunk_id") and str(citation["chunk_id"]) != str(
            expected["chunk_id"]
        ):
            invalid.append({"citation": citation, "reason": "chunk_mismatch"})
            continue
        if citation.get("document_id") and str(citation["document_id"]) != str(
            expected["document_id"]
        ):
            invalid.append({"citation": citation, "reason": "document_mismatch"})
            continue
        pages = citation.get("pages")
        if pages is None and citation.get("page_number") is not None:
            pages = [citation["page_number"]]
        if pages and expected.get("page_number") not in pages:
            invalid.append({"citation": citation, "reason": "page_mismatch"})
    return {"passed": not invalid, "checked": len(citations or []),
            "invalid": invalid}


def evidence_context(evidence: list[dict]):
    """Build ContextItems for conflict detection from dataset evidence."""
    from app.services.rag_context_service import ContextItem

    items = []
    for entry in evidence or []:
        page = entry.get("page_number")
        items.append(ContextItem(
            citation_id=str(entry["citation_id"]),
            chunk_id=str(entry["chunk_id"]),
            document_id=str(entry["document_id"]),
            document_title=entry.get("document_title", "Synthetic document"),
            source_name=entry.get("source_name", "Synthetic source"),
            jurisdiction=entry.get("jurisdiction", "India"),
            page_references=[{"page_id": f"page-{page}", "page_number": page}]
            if page else [],
            page_numbers=[page] if page else [],
            section=entry.get("section"),
            section_type=entry.get("section_type"),
            section_hierarchy=entry.get("section_hierarchy") or [],
            evidence_scopes=entry.get("evidence_scopes") or ["general"],
            medicine_associations=entry.get("medicine_associations") or [],
            text=entry.get("text", ""),
        ))
    return items


def check_conflicts(evidence: list[dict], expected_conflicts: list) -> dict:
    from app.services.rag_conflict_service import detect_evidence_conflicts

    conflicts = detect_evidence_conflicts(evidence_context(evidence))
    expected = bool(expected_conflicts)
    detected = bool(conflicts)
    return {
        "passed": expected == detected,
        "expected": expected,
        "detected": detected,
        "conflicts": [conflict.as_dict() for conflict in conflicts],
    }
