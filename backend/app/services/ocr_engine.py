"""Replaceable local OCR engine adapters.

Only local engines are supported: pharmaceutical PDFs are never sent to a
third-party OCR API. Tesseract is the primary engine because it is the
lightest CPU-friendly, offline, Windows-compatible option. A different engine
can be added behind the same small interface and selected with OCR_ENGINE.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_LANGUAGE = "eng"
DEFAULT_PSM = "3"
_WINDOWS_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)


class OcrError(RuntimeError):
    """Base OCR failure."""


class OcrUnavailableError(OcrError):
    """Engine binary or Python wrapper is not installed."""


class OcrEngineError(OcrError):
    """The engine ran but failed."""


class OcrTimeoutError(OcrEngineError):
    """The engine exceeded the configured processing timeout."""


@dataclass(frozen=True)
class OcrEngineResult:
    text: str
    confidence: float | None
    engine: str
    engine_version: str | None
    language: str
    word_count: int


@lru_cache(maxsize=1)
def _pytesseract_module():
    try:
        import pytesseract
    except Exception:  # missing optional dependency
        return None
    return pytesseract


def tesseract_binary() -> str | None:
    """Configured binary first, then PATH, then the standard Windows paths."""
    configured = os.getenv("TESSERACT_CMD")
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in _WINDOWS_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _assemble_text(data: dict) -> tuple[str, float | None, int]:
    """Rebuild reading order from Tesseract's block/paragraph/line data."""
    paragraphs: dict[tuple[int, int], list[tuple[int, str]]] = {}
    confidences: list[float] = []
    word_count = 0
    for index, raw in enumerate(data.get("text") or []):
        word = str(raw or "").strip()
        if not word:
            continue
        word_count += 1
        key = (int(data["block_num"][index]), int(data["par_num"][index]))
        paragraphs.setdefault(key, []).append(
            (int(data["line_num"][index]), word)
        )
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError, KeyError):
            continue
        if confidence >= 0:
            confidences.append(confidence)

    blocks: list[str] = []
    for key in sorted(paragraphs):
        lines: dict[int, list[str]] = {}
        for line_number, word in paragraphs[key]:
            lines.setdefault(line_number, []).append(word)
        blocks.append("\n".join(" ".join(words) for _, words in sorted(lines.items())))
    text = "\n\n".join(block for block in blocks if block)
    confidence = (
        round(sum(confidences) / len(confidences), 2) if confidences else None
    )
    return text, confidence, word_count


class TesseractOcrEngine:
    name = "tesseract"

    def __init__(self, binary: str | None = None, language: str | None = None,
                 psm: str | None = None):
        self.binary = binary if binary is not None else tesseract_binary()
        self.language = language or os.getenv("OCR_LANGUAGE", DEFAULT_LANGUAGE)
        self.psm = str(psm or os.getenv("OCR_PSM", DEFAULT_PSM))

    @property
    def available(self) -> bool:
        return bool(self.binary) and _pytesseract_module() is not None

    @property
    def version(self) -> str | None:
        if not self.binary:
            return None
        try:
            result = subprocess.run(
                [self.binary, "--version"], capture_output=True, text=True,
                timeout=15, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        first = (result.stdout or result.stderr or "").strip().splitlines()
        return first[0].strip() if first else None

    def extract(self, image, *, language: str | None = None,
                timeout: int | None = None) -> OcrEngineResult:
        pytesseract = _pytesseract_module()
        if not self.binary or pytesseract is None:
            raise OcrUnavailableError(
                "Tesseract OCR is not installed. Install the Tesseract binary "
                "and the pytesseract Python package, or set TESSERACT_CMD."
            )
        language = language or self.language
        pytesseract.pytesseract.tesseract_cmd = self.binary
        try:
            data = pytesseract.image_to_data(
                image,
                lang=language,
                config=f"--psm {self.psm}",
                output_type=pytesseract.Output.DICT,
                timeout=timeout,
            )
        except RuntimeError as exc:  # pytesseract wraps timeouts in RuntimeError
            message = str(exc).lower()
            if "timeout" in message or "timed out" in message:
                raise OcrTimeoutError(
                    f"OCR exceeded the {timeout}s timeout"
                ) from exc
            raise OcrEngineError(f"Tesseract failed: {exc}") from exc
        except Exception as exc:
            raise OcrEngineError(
                f"Tesseract failed: {type(exc).__name__}"
            ) from exc

        text, confidence, word_count = _assemble_text(data)
        return OcrEngineResult(
            text=text,
            confidence=confidence,
            engine=self.name,
            engine_version=self.version,
            language=language,
            word_count=word_count,
        )


def get_ocr_engine(name: str | None = None):
    """Environment-driven engine factory. Unknown engines fail gracefully."""
    selected = (name or os.getenv("OCR_ENGINE", "tesseract")).strip().lower()
    if selected == "tesseract":
        return TesseractOcrEngine()
    raise OcrUnavailableError(
        f"Unsupported OCR_ENGINE {selected!r}; supported engines: tesseract"
    )
