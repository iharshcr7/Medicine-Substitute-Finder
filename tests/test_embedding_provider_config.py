"""Embedding provider configuration tests (Step 4H.3B).

Covers provider-name resolution (the hyphenated identifier must fail safely),
process singleton caching, safe initialization failures, and — when the real
package is installed — one actual CPU model encode. No secrets are involved:
configuration dictionaries must never contain credential-like keys.
"""

import importlib.util
import math
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.embedding_provider import (  # noqa: E402
    EmbeddingUnavailableError,
    HashingEmbeddingProvider,
    SentenceTransformerEmbeddingProvider,
    embedding_configuration,
    get_embedding_provider,
    reset_provider_cache,
    resolve_provider_name,
)

HAS_ST_PACKAGE = importlib.util.find_spec("sentence_transformers") is not None
SYNTHETIC = "Synthetic test document describing fictional storage conditions."


class EmbeddingProviderConfigTest(unittest.TestCase):
    def setUp(self):
        reset_provider_cache()
        self.addCleanup(reset_provider_cache)

    def test_correct_identifier_resolves(self):
        with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "sentence_transformers"}):
            self.assertEqual(
                resolve_provider_name(), "sentence_transformers")
            provider = get_embedding_provider()
        self.assertIsInstance(provider, SentenceTransformerEmbeddingProvider)
        self.assertEqual(provider.provider_name, "sentence_transformers")
        self.assertEqual(provider.model_name,
                         "sentence-transformers/all-MiniLM-L6-v2")
        self.assertEqual(provider.model_version, "1.0")
        self.assertEqual(provider.dimension, 384)
        self.assertEqual(provider.device, "cpu")

    def test_hyphenated_identifier_fails_safely(self):
        # Regression for the Step 4H.3/.env mismatch: the hyphenated name is
        # NOT an alias and must fail closed with a clear, secret-free error.
        with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "sentence-transformers"}):
            with self.assertRaises(EmbeddingUnavailableError) as ctx:
                get_embedding_provider()
        message = str(ctx.exception)
        self.assertIn("sentence-transformers", message)
        self.assertIn("sentence_transformers", message)  # supported list

    def test_unknown_identifier_fails_safely(self):
        with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "unknown-provider"}):
            with self.assertRaises(EmbeddingUnavailableError):
                get_embedding_provider()

    def test_missing_configuration_uses_auto(self):
        with patch.dict(os.environ):
            os.environ.pop("EMBEDDING_PROVIDER", None)
            resolved = resolve_provider_name()
        self.assertEqual(
            resolved,
            "sentence_transformers" if HAS_ST_PACKAGE else "hashing")

    def test_provider_is_process_singleton(self):
        with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "hashing"}):
            first = get_embedding_provider()
            second = get_embedding_provider()
        self.assertIs(first, second)

    def test_configuration_dict_has_no_secret_keys(self):
        with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "hashing"}):
            config = embedding_configuration()
        self.assertEqual(set(config), {
            "enabled", "provider", "model_name", "model_version",
            "dimension", "batch_size", "device", "available",
        })

    def test_model_load_failure_is_controlled(self):
        provider = SentenceTransformerEmbeddingProvider()
        if not HAS_ST_PACKAGE:
            self.skipTest("sentence_transformers not installed")
        with patch("sentence_transformers.SentenceTransformer",
                   side_effect=RuntimeError("boom")):
            with self.assertRaises(EmbeddingUnavailableError):
                provider.encode([SYNTHETIC])
        self.assertIsNone(provider._model)  # no partially cached model

    def test_hashing_fallback_dimension_and_norm(self):
        provider = HashingEmbeddingProvider(dimension=384)
        vector = provider.encode([SYNTHETIC])[0]
        self.assertEqual(len(vector), 384)
        self.assertTrue(all(math.isfinite(v) for v in vector))
        self.assertAlmostEqual(
            math.sqrt(sum(v * v for v in vector)), 1.0, places=6)


class WarmUpTest(unittest.TestCase):
    def setUp(self):
        reset_provider_cache()
        self.addCleanup(reset_provider_cache)

    def test_warmup_disabled_is_noop(self):
        from app.services.embedding_provider import warm_up_embedding_provider
        with patch.dict(os.environ, {"EMBEDDING_ENABLED": "false"}), \
                patch("app.services.embedding_provider.get_embedding_provider") as getter:
            result = warm_up_embedding_provider()
        self.assertEqual(result, {"warmed": False, "reason": "disabled"})
        getter.assert_not_called()

    def test_warmup_hashing_needs_no_load(self):
        from app.services.embedding_provider import warm_up_embedding_provider
        with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "hashing",
                                     "EMBEDDING_ENABLED": "true"}):
            result = warm_up_embedding_provider()
        self.assertFalse(result["warmed"])
        self.assertIn("hashing", result["reason"])

    def test_warmup_sentence_transformers_encodes_once(self):
        from app.services.embedding_provider import warm_up_embedding_provider

        class FakeProvider:
            provider_name = "sentence_transformers"
            model_name = "fake-model"
            dimension = 384
            device = "cpu"
            calls = 0

            def encode(self, texts):
                FakeProvider.calls += 1
                return [[0.0] * 384 for _ in texts]

        with patch("app.services.embedding_provider.get_embedding_provider",
                   return_value=FakeProvider()):
            result = warm_up_embedding_provider()
        self.assertTrue(result["warmed"])
        self.assertEqual(result["model_name"], "fake-model")
        self.assertEqual(FakeProvider.calls, 1)

    @unittest.skipUnless(HAS_ST_PACKAGE, "sentence_transformers not installed")
    def test_concurrent_first_load_constructs_model_once(self):
        import threading
        import time as _time

        constructions = {"count": 0}

        class FakeModel:
            def __init__(self, *args, **kwargs):
                constructions["count"] += 1
                _time.sleep(0.3)

            def encode(self, texts, **kwargs):
                return [[0.0, 0.0, 0.0] for _ in texts]

        provider = SentenceTransformerEmbeddingProvider()
        barrier = threading.Barrier(2)
        errors = []

        def run():
            try:
                barrier.wait(timeout=10)
                provider.encode(["concurrent warmup probe"])
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [threading.Thread(target=run) for _ in range(2)]
        with patch("sentence_transformers.SentenceTransformer", FakeModel):
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertEqual(constructions["count"], 1)


@unittest.skipUnless(HAS_ST_PACKAGE, "sentence_transformers not installed")
class RealModelIntegrationTest(unittest.TestCase):
    """One real CPU encode when the package (and cached model) is available."""

    def setUp(self):
        reset_provider_cache()
        self.addCleanup(reset_provider_cache)

    def test_real_model_embedding_properties(self):
        with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "sentence_transformers"}):
            provider = get_embedding_provider()
            self.assertTrue(provider.is_available())
            vector = provider.encode([SYNTHETIC])[0]
        self.assertEqual(provider.model_name,
                         "sentence-transformers/all-MiniLM-L6-v2")
        self.assertEqual(len(vector), 384)
        self.assertTrue(all(math.isfinite(v) for v in vector))
        self.assertAlmostEqual(
            math.sqrt(sum(v * v for v in vector)), 1.0, places=5)


if __name__ == "__main__":
    unittest.main()
