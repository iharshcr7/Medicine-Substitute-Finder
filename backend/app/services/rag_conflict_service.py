"""Conservative conflicting-evidence detection.

It never chooses an authoritative source and never merges values. A conflict is
only reported when the same section family and the same unit carry different
values from different documents. Values are compared exactly - units are never
converted (4 g and 4000 mg are not treated as equal).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.rag_context_service import ContextItem

_STRENGTH_RE = re.compile(
    r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*"
    r"(mg|mcg|\u00b5g|ug|g|ml|mL|%|IU|\u00b0C|\u00b0F|days?|hours?|weeks?|months?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ConflictValue:
    value: str
    unit: str
    citation_id: str
    chunk_id: str
    document_id: str


@dataclass
class Conflict:
    section_type: str
    unit: str
    medicine_ids: tuple[str, ...] = ()
    values: list[ConflictValue] = field(default_factory=list)

    @property
    def document_ids(self) -> list[str]:
        return sorted({value.document_id for value in self.values})

    def as_dict(self) -> dict:
        return {
            "section_type": self.section_type,
            "unit": self.unit,
            "medicine_ids": list(self.medicine_ids),
            "values": [
                {
                    "value": value.value,
                    "unit": value.unit,
                    "citation_id": value.citation_id,
                    "chunk_id": value.chunk_id,
                    "document_id": value.document_id,
                }
                for value in self.values
            ],
        }


def detect_evidence_conflicts(items: list[ContextItem]) -> list[Conflict]:
    groups: dict[tuple[str, str, tuple[str, ...]], list[ConflictValue]] = {}
    for item in items:
        medicine_ids = tuple(sorted({
            str(link.get("medicine_id"))
            for link in item.medicine_associations
            if isinstance(link, dict) and link.get("medicine_id") is not None
        }))
        for value, unit in _STRENGTH_RE.findall(item.text or ""):
            key = (item.section_type or "unknown", unit.lower(), medicine_ids)
            groups.setdefault(key, []).append(ConflictValue(
                value=value.lower(),
                unit=unit.lower(),
                citation_id=item.citation_id,
                chunk_id=item.chunk_id,
                document_id=item.document_id,
            ))

    conflicts: list[Conflict] = []
    for (section_type, unit, medicine_ids), values in groups.items():
        # Deduplicate identical value/source pairs.
        unique = list({
            (value.value, value.citation_id): value for value in values
        }.values())
        distinct_values = {value.value for value in unique}
        if len(distinct_values) > 1 and len({v.document_id for v in unique}) > 1:
            conflicts.append(Conflict(
                section_type=section_type, unit=unit,
                medicine_ids=medicine_ids, values=unique,
            ))
    return sorted(conflicts, key=lambda item: (item.section_type, item.unit))


def conflict_limitation(conflict: Conflict) -> str:
    described = "; ".join(
        f"{value.value} {value.unit} [{value.citation_id}]"
        for value in conflict.values
    )
    return (
        f"Sources disagree in section {conflict.section_type!r}: {described}. "
        "The available evidence does not establish a single authoritative value."
    )


def unaddressed_conflicts(
    conflicts: list[Conflict], claims: list[dict],
) -> list[Conflict]:
    """Conflicts where the answer does not cite at least one side per document."""
    cited = {
        citation["chunk_id"]
        for claim in claims
        for citation in claim.get("citations", [])
    }
    unaddressed: list[Conflict] = []
    for conflict in conflicts:
        by_document: dict[str, set[str]] = {}
        for value in conflict.values:
            by_document.setdefault(value.document_id, set()).add(value.chunk_id)
        if any(
            not (chunk_ids & cited) for chunk_ids in by_document.values()
        ):
            unaddressed.append(conflict)
    return unaddressed
