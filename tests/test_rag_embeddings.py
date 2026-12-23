"""Embedding generation, eligibility, versioning and administration tests."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, make_pdf  # noqa: E402

from app.services.embedding_provider import (  # noqa: E402
    EmbeddingError,
    HashingEmbeddingProvider,
    reset_provider_cache,
)

if BACKEND_AVAILABLE:
    from datetime import date, timedelta

    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.models import (
        RagChunkEmbedding, RagDocument, RagDocumentChunk, RagEmbeddingJob,
    )


if BACKEND_AVAILABLE:

    class EmbeddingTest(RagApiTestCase):
        def setUp(self):
            super().setUp()
            env = patch.dict(os.environ, {
                "EMBEDDING_ENABLED": "true",
                "EMBEDDING_PROVIDER": "hashing",
                "EMBEDDING_DIMENSION": "384",
                "EMBEDDING_MODEL_VERSION": "1.0",
                "EMBEDDING_BATCH_SIZE": "2",
            })
            env.start()
            self.addCleanup(env.stop)
            reset_provider_cache()
            self.addCleanup(reset_provider_cache)

        # --------------------------------------------------------- helpers

        def ready_document(self, content=None, metadata=None,
                           target_tokens=300) -> dict:
            if content is None:
                from uuid import uuid4
                content = make_pdf([{
                    "text": f"Indications\nUnique readiness text {uuid4().hex}.",
                }])
            document = self.approved_document(
                metadata=metadata, content=content,
            )
            response = self.post(
                f"/api/v1/rag/documents/{document['id']}/chunks/generate",
                {"reason": "Chunks for embedding", "target_tokens": target_tokens,
                 "overlap_tokens": 30},
            )
            self.assertEqual(response.status_code, 200, response.text)
            return document

        def generate(self, document_id, *, force=False):
            return self.post(
                f"/api/v1/rag/documents/{document_id}/embeddings/generate",
                {"reason": "Embedding generation test", "force": force},
            )

        def generate_ok(self, document_id, *, force=False) -> dict:
            response = self.generate(document_id, force=force)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        def status(self, document_id):
            return self.get(
                f"/api/v1/rag/documents/{document_id}/embeddings/status"
            )

        def validate(self, document_id):
            return self.post(
                f"/api/v1/rag/documents/{document_id}/embeddings/validate",
                {"reason": "Validate embeddings"},
            )

        def active_embeddings(self, document_id):
            with self.Session() as session:
                return session.scalars(
                    select(RagChunkEmbedding).where(
                        RagChunkEmbedding.document_id == UUID(document_id),
                        RagChunkEmbedding.is_active.is_(True),
                    )
                ).all()

        # ------------------------------------------------------- generation

        def test_embedding_dimensions_and_storage(self):
            document = self.ready_document()
            summary = self.generate_ok(document["id"])
            self.assertGreater(summary["chunks_embedded"], 0)
            self.assertEqual(summary["dimension"], 384)
            rows = self.active_embeddings(document["id"])
            self.assertTrue(rows)
            for row in rows:
                self.assertEqual(row.dimension, 384)
                self.assertEqual(len(row.embedding), 384)
                self.assertTrue(any(abs(value) > 0 for value in row.embedding))
                self.assertEqual(row.model_name, "local-hashing-tf")
                self.assertEqual(row.model_version, "1.0")

        def test_generation_is_idempotent(self):
            document = self.ready_document()
            first = self.generate_ok(document["id"])
            second = self.generate_ok(document["id"])
            self.assertEqual(second["chunks_embedded"], 0)
            self.assertEqual(second["chunks_skipped"], first["chunks_embedded"])
            self.assertEqual(
                len(self.active_embeddings(document["id"])), first["chunks_embedded"]
            )

        def test_duplicate_active_embedding_is_rejected(self):
            document = self.ready_document()
            self.generate_ok(document["id"])
            with self.Session() as session:
                existing = session.scalar(
                    select(RagChunkEmbedding).where(
                        RagChunkEmbedding.is_active.is_(True)
                    )
                )
                session.add(RagChunkEmbedding(
                    chunk_id=existing.chunk_id,
                    document_id=existing.document_id,
                    model_name=existing.model_name,
                    model_version=existing.model_version,
                    dimension=existing.dimension,
                    embedding=existing.embedding,
                    input_hash=existing.input_hash,
                    chunk_version=existing.chunk_version,
                    generation_fingerprint=existing.generation_fingerprint,
                    content_hash=existing.content_hash,
                    is_active=True,
                ))
                with self.assertRaises(IntegrityError):
                    session.commit()
                session.rollback()

        def test_model_version_change_creates_separate_active_rows(self):
            document = self.ready_document()
            first = self.generate_ok(document["id"])
            with patch.dict(os.environ, {"EMBEDDING_MODEL_VERSION": "2.0"}):
                reset_provider_cache()
                second = self.generate_ok(document["id"])
            self.assertEqual(second["model_version"], "2.0")
            with self.Session() as session:
                rows = session.scalars(
                    select(RagChunkEmbedding).where(
                        RagChunkEmbedding.document_id == UUID(document["id"]),
                        RagChunkEmbedding.is_active.is_(True),
                    )
                ).all()
            versions = {row.model_version for row in rows}
            self.assertEqual(versions, {"1.0", "2.0"})
            self.assertEqual(len(rows), first["chunks_embedded"] + second["chunks_embedded"])

            with patch.dict(os.environ, {"EMBEDDING_MODEL_VERSION": "2.0"}):
                reset_provider_cache()
                validated = self.validate(document["id"])
            self.assertEqual(validated.status_code, 200, validated.text)
            self.assertGreater(validated.json()["invalidated"], 0)
            with self.Session() as session:
                remaining = session.scalars(
                    select(RagChunkEmbedding).where(
                        RagChunkEmbedding.document_id == UUID(document["id"]),
                        RagChunkEmbedding.is_active.is_(True),
                    )
                ).all()
            self.assertTrue(all(row.model_version == "2.0" for row in remaining))

        def test_chunk_regeneration_supersedes_old_embeddings(self):
            document = self.ready_document()
            self.generate_ok(document["id"])
            self.post(
                f"/api/v1/rag/documents/{document['id']}/chunks/generate",
                {"reason": "Regenerate", "target_tokens": 300,
                 "overlap_tokens": 30},
            )
            validated = self.validate(document["id"]).json()
            self.assertGreater(validated["invalidated"], 0)
            reasons = {
                reason
                for item in validated["details"] for reason in item["reasons"]
            }
            self.assertTrue(
                {"chunk_inactive", "chunk_version_superseded"} & reasons, reasons
            )

        def test_failed_generation_keeps_previous_active_embeddings(self):
            document = self.ready_document()
            first = self.generate_ok(document["id"])
            failing = HashingEmbeddingProvider()

            def fail(texts, batch_size=None):
                raise EmbeddingError("synthetic provider failure")

            failing.encode = fail
            with patch(
                "app.services.rag_embedding_service.get_embedding_provider",
                return_value=failing,
            ):
                response = self.generate(document["id"], force=True)
            self.assertEqual(response.status_code, 400, response.text)
            self.assertEqual(
                len(self.active_embeddings(document["id"])),
                first["chunks_embedded"],
            )
            with self.Session() as session:
                failed_job = session.scalar(
                    select(RagEmbeddingJob).where(
                        RagEmbeddingJob.status == "failed"
                    )
                )
            self.assertIsNotNone(failed_job)

        def test_reprocess_failed_jobs_endpoint(self):
            document = self.ready_document()
            failing = HashingEmbeddingProvider()
            failing.encode = lambda texts, batch_size=None: (_ for _ in ()).throw(
                EmbeddingError("synthetic failure")
            )
            with patch(
                "app.services.rag_embedding_service.get_embedding_provider",
                return_value=failing,
            ):
                self.assertEqual(self.generate(document["id"]).status_code, 400)
            response = self.post(
                "/api/v1/rag/admin/embeddings/reprocess-failed",
                {"reason": "Retry failed embedding job", "limit": 5},
            )
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["documents_attempted"], 1)
            self.assertEqual(body["succeeded"], 1)
            self.assertTrue(self.active_embeddings(document["id"]))

        def test_batching_embeds_every_chunk(self):
            content = make_pdf([{
                "text": "Indications\n" + "Pain and fever sentence. " * 80,
            }])
            document = self.ready_document(content=content, target_tokens=100)
            summary = self.generate_ok(document["id"])
            self.assertGreater(summary["chunks_embedded"], 2)  # batch size is 2

        # ------------------------------------------------------- eligibility

        def test_ineligible_documents_cannot_be_embedded(self):
            cases = {}

            pending = self.upload_document(metadata=self.required_metadata())
            cases["pending"] = pending

            rejected = self.upload_document(metadata=self.required_metadata())
            self.post(f"/api/v1/rag/documents/{rejected['id']}/review/reject",
                      {"reason": "Rejected"})
            cases["rejected"] = rejected

            expired = self.ready_document()
            with self.Session() as session:
                stored = session.get(RagDocument, UUID(expired["id"]))
                stored.licence_expires_at = date.today() - timedelta(days=1)
                session.commit()
            cases["expired_licence"] = expired

            revoked = self.ready_document()
            with self.Session() as session:
                stored = session.get(RagDocument, UUID(revoked["id"]))
                stored.licence_status = "revoked"
                session.commit()
            cases["revoked_licence"] = revoked

            for scope in ("indexing", "retrieval", "intended_use"):
                scoped = self.ready_document()
                with self.Session() as session:
                    stored = session.get(RagDocument, UUID(scoped["id"]))
                    evidence = dict(stored.licence_evidence or {})
                    scopes = dict(evidence.get("permission_scopes") or {})
                    scopes[scope] = False
                    evidence["permission_scopes"] = scopes
                    stored.licence_evidence = evidence
                    session.commit()
                cases[f"missing_{scope}"] = scoped

            invalid_chunk = self.ready_document()
            with self.Session() as session:
                chunk = session.scalar(
                    select(RagDocumentChunk).where(
                        RagDocumentChunk.document_id == UUID(invalid_chunk["id"])
                    )
                )
                chunk.chunk_text += " tampered"
                session.commit()
            cases["invalid_chunk"] = invalid_chunk

            changed = self.ready_document()
            with self.Session() as session:
                from app.models import RagDocumentPage
                page = session.scalar(
                    select(RagDocumentPage).where(
                        RagDocumentPage.document_id == UUID(changed["id"])
                    )
                )
                page.extracted_text += " changed after chunking"
                session.commit()
            cases["changed_fingerprint"] = changed

            for name, document in cases.items():
                with self.subTest(case=name):
                    response = self.generate(document["id"])
                    self.assertEqual(response.status_code, 400, response.text)
                    self.assertIn("not retrieval ready", response.json()["detail"])

        def test_unapproved_ocr_page_blocks_embedding(self):
            content = make_pdf([
                {"text": "Indications\nNative page text is usable."},
                {"image": True},
            ])
            document = self.upload_document(
                metadata=self.required_metadata(), content=content,
            )
            self.verify_licence(document["id"])
            self.verify_source(document["id"])
            self.assertEqual(
                self.approve(document["id"], acknowledge=True).status_code, 200
            )
            self.assertEqual(self.post(
                f"/api/v1/rag/documents/{document['id']}/chunks/generate",
                {"reason": "Chunks", "target_tokens": 300, "overlap_tokens": 30},
            ).status_code, 200)
            response = self.generate(document["id"])
            self.assertEqual(response.status_code, 400)
            self.assertTrue(any(
                "ocr" in reason for reason in response.json()["detail"].split(", ")
            ))

        # ------------------------------------------------------------ status

        def test_status_and_stats(self):
            document = self.ready_document()
            summary = self.generate_ok(document["id"])
            status = self.status(document["id"]).json()
            self.assertTrue(status["retrieval_ready"])
            self.assertEqual(status["embedded_chunks"], summary["chunks_embedded"])
            self.assertEqual(status["pending_embeddings"], 0)
            self.assertEqual(status["model"]["dimension"], 384)
            stats = self.get("/api/v1/rag/admin/embeddings/stats").json()
            self.assertGreaterEqual(stats["eligible_documents"], 1)
            self.assertGreater(stats["active_embeddings"], 0)
            self.assertEqual(stats["model"]["model_name"], "local-hashing-tf")

        def test_empty_text_produces_a_zero_vector(self):
            vectors = HashingEmbeddingProvider(dimension=8).encode(["", "   "])
            self.assertEqual(vectors, [[0.0] * 8, [0.0] * 8])

        # ----------------------------------------------------- authorization

        def test_embedding_role_rules(self):
            document = self.ready_document()
            self.logout_client()
            self.assertEqual(self.generate(document["id"]).status_code, 401)
            self.assertEqual(self.status(document["id"]).status_code, 401)

            self.authenticate_as("read_only")
            self.assertEqual(self.status(document["id"]).status_code, 200)
            self.assertEqual(self.generate(document["id"]).status_code, 403)
            self.assertEqual(self.validate(document["id"]).status_code, 403)

            self.authenticate_as("reviewer")
            self.assertEqual(self.generate(document["id"]).status_code, 403)

            self.authenticate_as("admin")
            self.assertEqual(self.generate(document["id"]).status_code, 200)


@unittest.skipUnless(
    os.getenv("RUN_EMBEDDING_MODEL_TESTS") == "1",
    "Set RUN_EMBEDDING_MODEL_TESTS=1 to run the real embedding model",
)
class RealEmbeddingModelTest(unittest.TestCase):
    """Opt-in integration check; the default suite stays offline and fast."""

    def test_minilm_dimensions_and_semantic_ordering(self):
        from app.services.embedding_provider import (
            SentenceTransformerEmbeddingProvider,
        )

        provider = SentenceTransformerEmbeddingProvider()
        if not provider.is_available():
            self.skipTest("sentence-transformers is not installed")
        vectors = provider.encode([
            "paracetamol storage conditions",
            "store paracetamol below 25 degrees",
            "amoxicillin treats bacterial infection",
        ])
        self.assertEqual(len(vectors[0]), 384)
        import numpy as np

        related = float(np.dot(vectors[0], vectors[1]))
        unrelated = float(np.dot(vectors[0], vectors[2]))
        self.assertGreater(related, unrelated)


if __name__ == "__main__":
    unittest.main()
