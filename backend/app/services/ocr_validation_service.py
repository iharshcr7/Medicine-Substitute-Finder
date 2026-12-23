"""Pharmaceutical-content checks for OCR output.

The validator only flags suspicious text for human review. It never corrects,
normalizes or rewrites a value: an OCR mistake in a strength, unit or warning
must be visible to a reviewer, not silently repaired.
"""

from __future__ import annotations

import difflib
import re

_NUMBER_UNIT_RE = re.compile(
    r"(?<![\w.])([0-9OoIlSsBb][0-9OoIlSsBb.,]*)\s*"
    r"(mg|mcg|\u00b5g|ug|g|ml|mL|%|IU|units?)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_NUMERIC_RE = re.compile(r"[OoIlSsBb]")
_LEADING_ZERO_RE = re.compile(r"^0\d")
_TWO_NUMBERS_UNIT_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*(mg|g|ml|mcg|\u00b5g)\b",
    re.IGNORECASE,
)
_DOSAGE_CONTEXT_RE = re.compile(
    r"\b(dose|dosage|take|administer|daily|tablet|capsule|syrup|injection|"
    r"mg|ml|mcg)\b",
    re.IGNORECASE,
)
_HIGH_RISK_SECTION_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*[.)\s:-]*)?"
    r"(contra-?indications?|warnings?|precautions?|adverse reactions?|"
    r"side effects?|drug interactions?|pregnan\w*|lactation|overdos\w*|"
    r"dosage and administration)\s*$",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z-]{3,}")


def _warning(code: str, severity: str, message: str, *, line: int | None = None,
             token: str | None = None, section: str | None = None) -> dict:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "line": line,
        "token": token,
        "section": section,
    }


def _document_names(document) -> list[str]:
    """Ingredient, brand and manufacturer names already known for the document."""
    if document is None:
        return []
    names: list[str] = []
    for item in document.active_ingredients or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and item.get("name"):
            names.append(str(item["name"]))
    names.extend(
        value for value in (document.brand_name, document.manufacturer) if value
    )
    return [name.strip() for name in names if len(name.strip()) >= 5]


def _near_miss(text: str, name: str, section: str | None) -> dict | None:
    """A token close to a known name, but not exactly it - flag, never fix."""
    if name.lower() in text.lower():
        return None
    for word in _WORD_RE.findall(text):
        if word.lower() == name.lower():
            continue
        ratio = difflib.SequenceMatcher(None, word.lower(), name.lower()).ratio()
        if ratio >= 0.85:
            return _warning(
                "ocr_possible_name_error", "warning",
                f"Possible OCR error for known name {name!r}.",
                token=word, section=section,
            )
    return None


def validate_ocr_text(text: str, *, document=None) -> list[dict]:
    """Return structured warnings; the input text is never modified."""
    warnings: list[dict] = []
    section: str | None = None

    for line_number, line in enumerate((text or "").splitlines(), 1):
        if _HIGH_RISK_SECTION_RE.match(line):
            section = " ".join(line.split()).lower()
        dosage_line = bool(_DOSAGE_CONTEXT_RE.search(line))
        high_risk = section is not None

        for match in _NUMBER_UNIT_RE.finditer(line):
            number, unit = match.group(1), match.group(2)
            if not any(character.isdigit() for character in number):
                continue
            token = f"{number} {unit}"
            if _AMBIGUOUS_NUMERIC_RE.search(number):
                warnings.append(_warning(
                    "ocr_ambiguous_numeric_characters",
                    "critical" if (dosage_line or high_risk) else "warning",
                    "Numeric strength contains OCR-confusable letters "
                    "(0/O, 1/I/l, 5/S, 8/B). Verify against the source page.",
                    line=line_number, token=token, section=section,
                ))
            elif _LEADING_ZERO_RE.match(number.replace(",", "")):
                warnings.append(_warning(
                    "ocr_possible_missing_decimal", "warning",
                    "Leading-zero strength may be a lost decimal point.",
                    line=line_number, token=token, section=section,
                ))
            elif "," in number and "." not in number:
                warnings.append(_warning(
                    "ocr_decimal_separator_ambiguous", "warning",
                    "Comma in a strength may be a decimal separator or a "
                    "thousands separator.",
                    line=line_number, token=token, section=section,
                ))

            if unit.lower() in ("mcg", "\u00b5g", "ug") and re.search(
                r"\d\s*mg\b", line, re.IGNORECASE
            ):
                warnings.append(_warning(
                    "ocr_mg_mcg_ambiguity", "warning",
                    "Both mg and mcg appear on one line; confirm the unit.",
                    line=line_number, token=token, section=section,
                ))

        for match in _TWO_NUMBERS_UNIT_RE.finditer(line):
            window = line[max(0, match.start() - 12):match.end() + 12]
            if "/" not in window:
                warnings.append(_warning(
                    "ocr_possible_missing_slash", "warning",
                    "Two numbers before a unit without a slash may be a lost "
                    "combination separator (for example 125/31.25 mg).",
                    line=line_number,
                    token=match.group(0), section=section,
                ))

        if dosage_line and re.search(r"\d\s*[.,]\s*\d?\s*(mg|ml|mcg)", line,
                                     re.IGNORECASE):
            if re.search(r"\d\s*\.\s?(?:mg|ml|mcg)", line, re.IGNORECASE):
                warnings.append(_warning(
                    "ocr_orphan_decimal_point", "critical",
                    "Decimal point is not followed by a digit in a dosage line.",
                    line=line_number, section=section,
                ))

        for name in _document_names(document):
            near = _near_miss(line, name, section)
            if near:
                near["line"] = line_number
                warnings.append(near)

    unique: list[dict] = []
    seen: set[tuple] = set()
    for item in warnings:
        key = (item["code"], item["token"], item["line"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def has_critical_warning(warnings: list[dict]) -> bool:
    return any(item.get("severity") == "critical" for item in warnings)
