"""Replaceable local embedding providers.

Only local computation is supported by default. The configured provider is
cached for the process so a model is never loaded per request. Document text
is never sent to an external service.
"""

from __future__ import annotations

import hashlib
import importlib.util
import math
import os
import re
import threading
from collections import Counter

import numpy as np

DEFAULT_PROVIDER = "auto"
DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_MODEL_VERSION = "1.0"
DEFAULT_DIMENSION = 384
DEFAULT_BATCH_SIZE = 16
DEFAULT_DEVICE = "cpu"
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingError(RuntimeError):
    """Base embedding failure."""


class EmbeddingUnavailableError(EmbeddingError):
    """Provider package or model is not available."""


class EmbeddingDisabledError(EmbeddingError):
    """Embeddings are disabled by configuration."""


def embedding_enabled() -> bool:
    return os.getenv("EMBEDDING_ENABLED", "true").strip().lower() in (
        "1", "true", "yes", "on",
    )


def configured_dimension() -> int:
    return int(os.getenv("EMBEDDING_DIMENSION", str(DEFAULT_DIMENSION)))


def configured_batch_size() -> int:
    return max(1, int(os.getenv("EMBEDDING_BATCH_SIZE", str(DEFAULT_BATCH_SIZE))))


def _l2_normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm else vector


class HashingEmbeddingProvider:
    """Deterministic local lexical vectors - the no-model fallback.

    This is a real vector representation (hashed bag of words), not a semantic
    model. It exists so retrieval, versioning and tests work offline; the
    sentence-transformer provider is preferred whenever it is installed.
    """

    provider_name = "hashing"
    model_name = "local-hashing-tf"
    model_version = "1.0"

    def __init__(self, dimension: int | None = None):
        self.dimension = dimension or configured_dimension()
        self.model_version = os.getenv("EMBEDDING_MODEL_VERSION", self.model_version)
        if self.dimension < 1:
            raise EmbeddingError("EMBEDDING_DIMENSION must be positive")

    def is_available(self) -> bool:
        return True

    def encode(self, texts: list[str],
               batch_size: int | None = None) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vector = np.zeros(self.dimension, dtype=np.float64)
            counts = Counter(_TOKEN_RE.findall((text or "").lower()))
            for token, count in counts.items():
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                index = int.from_bytes(digest[:4], "big") % self.dimension
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                vector[index] += sign * (1.0 + math.log(count))
            vectors.append([float(value) for value in _l2_normalize(vector)])
        return vectors


class SentenceTransformerEmbeddingProvider:
    """Lazy sentence-transformers provider (CPU by default)."""

    provider_name = "sentence_transformers"

    def __init__(self, model_name: str | None = None,
                 model_version: str | None = None,
                 dimension: int | None = None,
                 device: str | None = None):
        self.model_name = model_name or os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL)
        self.model_version = (
            model_version or os.getenv("EMBEDDING_MODEL_VERSION", DEFAULT_MODEL_VERSION)
        )
        self.dimension = dimension or configured_dimension()
        self.device = device or os.getenv("EMBEDDING_DEVICE", DEFAULT_DEVICE)
        self._model = None
        self._load_lock = threading.Lock()

    def is_available(self) -> bool:
        return importlib.util.find_spec("sentence_transformers") is not None

    def _load(self):
        # Double-checked locking: concurrent first requests must not load the
        # model twice. The lock is uncontended after the first successful load.
        if self._model is None:
            with self._load_lock:
                if self._model is None:
                    if not self.is_available():
                        raise EmbeddingUnavailableError(
                            "sentence-transformers is not installed; install it or set "
                            "EMBEDDING_PROVIDER=hashing"
                        )
                    try:
                        from sentence_transformers import SentenceTransformer
                        self._model = SentenceTransformer(
                            self.model_name, device=self.device)
                    except Exception as exc:
                        raise EmbeddingUnavailableError(
                            f"Embedding model {self.model_name!r} could not be loaded: "
                            f"{type(exc).__name__}"
                        ) from exc
        return self._model

    def encode(self, texts: list[str],
               batch_size: int | None = None) -> list[list[float]]:
        model = self._load()
        try:
            vectors = model.encode(
                texts,
                batch_size=batch_size or configured_batch_size(),
                normalize_embeddings=True,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
        except Exception as exc:
            raise EmbeddingError(
                f"Embedding generation failed: {type(exc).__name__}"
            ) from exc
        return [
            _l2_normalize(np.asarray(vector, dtype=np.float64)).tolist()
            for vector in vectors
        ]


_provider_cache: dict[tuple, object] = {}


def resolve_provider_name(name: str | None = None) -> str:
    selected = (name or os.getenv("EMBEDDING_PROVIDER", DEFAULT_PROVIDER)).strip().lower()
    if selected == "auto":
        return (
            "sentence_transformers"
            if importlib.util.find_spec("sentence_transformers") is not None
            else "hashing"
        )
    return selected


def get_embedding_provider(name: str | None = None):
    """Process-cached provider. Unknown providers fail with a clear error."""
    selected = resolve_provider_name(name)
    key = (
        selected,
        os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL),
        os.getenv("EMBEDDING_MODEL_VERSION", DEFAULT_MODEL_VERSION),
        configured_dimension(),
        os.getenv("EMBEDDING_DEVICE", DEFAULT_DEVICE),
    )
    if key not in _provider_cache:
        if selected == "hashing":
            _provider_cache[key] = HashingEmbeddingProvider()
        elif selected == "sentence_transformers":
            _provider_cache[key] = SentenceTransformerEmbeddingProvider()
        else:
            raise EmbeddingUnavailableError(
                f"Unsupported EMBEDDING_PROVIDER {selected!r}; supported: "
                "hashing, sentence_transformers"
            )
    return _provider_cache[key]


def warm_up_embedding_provider() -> dict:
    """Load the configured model once so first requests are warm.

    No-op (hashed providers need no load; disabled embeddings stay disabled).
    Failures raise EmbeddingUnavailableError for the caller to log — startup
    must not silently claim readiness it does not have.
    """
    if not embedding_enabled():
        return {"warmed": False, "reason": "disabled"}
    provider = get_embedding_provider()
    if isinstance(provider, HashingEmbeddingProvider):
        return {"warmed": False, "reason": "hashing provider needs no load"}
    provider.encode(["embedding warmup"])
    return {
        "warmed": True,
        "provider": provider.provider_name,
        "model_name": provider.model_name,
        "dimension": provider.dimension,
        "device": getattr(provider, "device", None),
    }


def reset_provider_cache() -> None:
    """Tests and configuration reloads only."""
    _provider_cache.clear()


def embedding_configuration(provider=None) -> dict:
    """Identity used by APIs, storage and validation."""
    provider = provider or get_embedding_provider()
    return {
        "enabled": embedding_enabled(),
        "provider": provider.provider_name,
        "model_name": provider.model_name,
        "model_version": provider.model_version,
        "dimension": provider.dimension,
        "batch_size": configured_batch_size(),
        "device": os.getenv("EMBEDDING_DEVICE", DEFAULT_DEVICE),
        "available": provider.is_available(),
    }
