"""Hybrid retrieval, metadata filtering, provenance and query-time eligibility."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, make_pdf  # noqa: E402

from app.services.embedding_provider import reset_provider_cache  # noqa: E402

if BACKEND_AVAILABLE:
    from datetime import date, timedelta

    from sqlalchemy import select

    from app.models import (
        AdminAuditEvent, Ingredient, RagChunkEmbedding, RagDocument,
        RagDocumentChunk,
    )
    from app.services import rag_retrieval_service  # noqa: E402

GENERAL_TEXT = (
    "Indications\nParacetamol is used for pain and fever.\n"
    "Warnings\nDo not exceed 4000 mg per day."
)
LINKED_TEXT = (
    "Indications\nAmoxicillin is used for bacterial infection.\n"
    "Storage\nStore below 25 degrees in a dry place."
)


if BACKEND_AVAILABLE:

    class RetrievalTest(RagApiTestCase):
        def setUp(self):
            super().setUp()
            env = patch.dict(os.environ, {
                "EMBEDDING_ENABLED": "true",
                "EMBEDDING_PROVIDER": "hashing",
                "EMBEDDING_DIMENSION": "384",
                "EMBEDDING_MODEL_VERSION": "1.0",
            })
            env.start()
            self.addCleanup(env.stop)
            reset_provider_cache()
            self.addCleanup(reset_provider_cache)

        # --------------------------------------------------------- helpers

        def chunk(self, document_id):
            response = self.post(
                f"/api/v1/rag/documents/{document_id}/chunks/generate",
                {"reason": "Chunks for retrieval", "target_tokens": 300,
                 "overlap_tokens": 30},
            )
            self.assertEqual(response.status_code, 200, response.text)

        def embed(self, document_id):
            response = self.post(
                f"/api/v1/rag/documents/{document_id}/embeddings/generate",
                {"reason": "Embeddings for retrieval"},
            )
            self.assertEqual(response.status_code, 200, response.text)

        def prepare_corpus(self):
            general = self.approved_document(content=make_pdf([{"text": GENERAL_TEXT}]))
            self.chunk(general["id"])
            self.embed(general["id"])

            linked = self.approved_document(content=make_pdf([{"text": LINKED_TEXT}]))
            medicine_id, link_id = self.seed_medicine_link(linked["id"])
            self.chunk(linked["id"])
            self.embed(linked["id"])
            with self.Session() as session:
                ingredient_id = session.scalar(select(Ingredient.id))
            return {
                "general": general, "linked": linked,
                "medicine_id": medicine_id, "link_id": link_id,
                "ingredient_id": ingredient_id,
            }

        def retrieve(self, query, **payload):
            return self.post("/api/v1/rag/retrieve", {"query": query, **payload})

        def retrieve_ok(self, query, **payload) -> dict:
            response = self.retrieve(query, **payload)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        # ----------------------------------------------------------- modes

        def test_keyword_only_retrieval(self):
            self.prepare_corpus()
            body = self.retrieve_ok("pain fever", vector_candidates=0)
            self.assertTrue(body["results"])
            self.assertTrue(all(
                item["retrieval_method"] == "keyword" for item in body["results"]
            ))
            self.assertEqual(body["counts"]["vector_candidates"], 0)

        def test_vector_only_retrieval(self):
            self.prepare_corpus()
            body = self.retrieve_ok("pain fever", keyword_candidates=0)
            self.assertTrue(body["results"])
            self.assertTrue(all(
                item["retrieval_method"] == "vector" for item in body["results"]
            ))
            self.assertIsNotNone(body["results"][0]["vector_similarity"])

        def test_hybrid_retrieval_fuses_both_lists(self):
            self.prepare_corpus()
            body = self.retrieve_ok("pain fever")
            methods = {item["retrieval_method"] for item in body["results"]}
            self.assertIn("hybrid", methods)
            for item in body["results"]:
                self.assertIsNotNone(item["hybrid_score"])

        def test_duplicate_chunks_are_removed(self):
            self.prepare_corpus()
            body = self.retrieve_ok("pain fever")
            ids = [item["chunk_id"] for item in body["results"]]
            self.assertEqual(len(ids), len(set(ids)))
            counts = body["counts"]
            self.assertEqual(
                counts["merged_candidates"],
                counts["keyword_candidates"] + counts["vector_candidates"]
                - counts["duplicates_removed"],
            )

        def test_ranking_places_matching_chunk_first(self):
            self.prepare_corpus()
            body = self.retrieve_ok("4000 mg warnings")
            self.assertTrue(body["results"])
            self.assertIn("4000", body["results"][0]["chunk_text"])
            scores = [item["hybrid_score"] for item in body["results"]]
            self.assertEqual(scores, sorted(scores, reverse=True))

        def test_top_k_is_respected(self):
            self.prepare_corpus()
            body = self.retrieve_ok("paracetamol", top_k=1)
            self.assertEqual(len(body["results"]), 1)

        # -------------------------------------------------------- filters

        def test_medicine_id_filter(self):
            corpus = self.prepare_corpus()
            body = self.retrieve_ok(
                "used for", medicine_id=corpus["medicine_id"],
            )
            self.assertTrue(body["results"])
            self.assertTrue(all(
                item["document_id"] == corpus["linked"]["id"]
                for item in body["results"]
            ))
            self.assertTrue(all(
                item["evidence_scopes"] == ["product_specific"]
                for item in body["results"]
            ))

        def test_ingredient_id_filter(self):
            corpus = self.prepare_corpus()
            body = self.retrieve_ok(
                "used for", ingredient_id=corpus["ingredient_id"],
            )
            self.assertTrue(body["results"])
            self.assertTrue(all(
                item["document_id"] == corpus["linked"]["id"]
                for item in body["results"]
            ))

        def test_document_and_evidence_scope_filters(self):
            corpus = self.prepare_corpus()
            by_document = self.retrieve_ok(
                "used for", document_id=corpus["general"]["id"],
            )
            self.assertTrue(all(
                item["document_id"] == corpus["general"]["id"]
                for item in by_document["results"]
            ))
            general = self.retrieve_ok("used for", evidence_scope="general")
            self.assertTrue(general["results"])
            self.assertTrue(all(
                item["evidence_scopes"] == ["general"] for item in general["results"]
            ))

        def test_unknown_ingredient_filter_is_404(self):
            self.prepare_corpus()
            response = self.retrieve("used for", ingredient_id=999_999_999)
            self.assertEqual(response.status_code, 404)

        # ----------------------------------------------------- provenance

        def test_page_provenance_is_exact(self):
            self.prepare_corpus()
            body = self.retrieve_ok("pain fever")
            self.assertTrue(body["results"])
            with self.Session() as session:
                chunks = {
                    chunk.id: chunk
                    for chunk in session.scalars(select(RagDocumentChunk))
                }
            for item in body["results"]:
                chunk = chunks[UUID(item["chunk_id"])]
                self.assertTrue(item["page_references"])
                self.assertEqual(
                    [reference["page_number"]
                     for reference in item["page_references"]],
                    [reference["page_number"]
                     for reference in chunk.page_references],
                )
                self.assertTrue(item["document_title"])
                self.assertTrue(item["source_name"])

        def test_missing_page_metadata_excludes_document(self):
            corpus = self.prepare_corpus()
            with self.Session() as session:
                chunks = session.scalars(
                    select(RagDocumentChunk).where(
                        RagDocumentChunk.document_id
                        == UUID(corpus["general"]["id"])
                    )
                ).all()
                for chunk in chunks:
                    chunk.page_references = []
                session.commit()
            body = self.retrieve_ok("paracetamol pain")
            self.assertTrue(all(
                item["document_id"] != corpus["general"]["id"]
                for item in body["results"]
            ))
            self.assertGreater(body["counts"]["filtered_ineligible"], 0)

        # ------------------------------------- eligibility recheck at query

        def _mutate_document(self, document_id, **values):
            with self.Session() as session:
                document = session.get(RagDocument, UUID(document_id))
                for key, value in values.items():
                    setattr(document, key, value)
                session.commit()

        def test_revoked_licence_excludes_existing_vectors(self):
            corpus = self.prepare_corpus()
            self._mutate_document(corpus["general"]["id"], licence_status="revoked")
            body = self.retrieve_ok("paracetamol pain")
            self.assertTrue(all(
                item["document_id"] != corpus["general"]["id"]
                for item in body["results"]
            ))
            with self.Session() as session:
                self.assertTrue(session.scalars(
                    select(RagChunkEmbedding).where(
                        RagChunkEmbedding.document_id
                        == UUID(corpus["general"]["id"]),
                        RagChunkEmbedding.is_active.is_(True),
                    )
                ).all())

        def test_expired_licence_excludes_existing_vectors(self):
            corpus = self.prepare_corpus()
            self._mutate_document(
                corpus["general"]["id"],
                licence_expires_at=date.today() - timedelta(days=1),
            )
            body = self.retrieve_ok("paracetamol pain")
            self.assertTrue(all(
                item["document_id"] != corpus["general"]["id"]
                for item in body["results"]
            ))

        def test_revoked_document_excludes_existing_vectors(self):
            corpus = self.prepare_corpus()
            self._mutate_document(
                corpus["general"]["id"], verification_status="revoked",
            )
            body = self.retrieve_ok("paracetamol pain")
            self.assertTrue(all(
                item["document_id"] != corpus["general"]["id"]
                for item in body["results"]
            ))

        # ------------------------------------------------------- security

        def test_retrieval_requires_authentication(self):
            self.logout_client()
            self.assertEqual(self.retrieve("pain").status_code, 401)

        def test_read_only_user_can_retrieve(self):
            self.prepare_corpus()
            self.authenticate_as("read_only")
            self.assertEqual(self.retrieve("pain fever").status_code, 200)

        def test_invalid_requests(self):
            self.prepare_corpus()
            self.assertEqual(self.retrieve("").status_code, 422)
            self.assertEqual(
                self.retrieve("pain", top_k=0).status_code, 422
            )
            self.assertEqual(
                self.retrieve("pain", keyword_candidates=0,
                              vector_candidates=0).status_code, 400
            )

        def test_retrieval_audit_uses_jwt_actor_and_hashes_query(self):
            self.prepare_corpus()
            self.retrieve_ok("sensitive medical question")
            with self.Session() as session:
                event = session.scalar(
                    select(AdminAuditEvent).where(
                        AdminAuditEvent.action == "rag_retrieval_performed"
                    )
                )
            self.assertIsNotNone(event)
            self.assertEqual(event.actor_email, "admin@example.test")
            self.assertEqual(event.actor_role, "admin")
            self.assertIn("query_hash", event.event_metadata)
            self.assertNotIn(
                "sensitive medical question",
                str(event.event_metadata),
            )

        def test_vector_unavailable_degrades_with_warning(self):
            self.prepare_corpus()
            with patch.dict(os.environ, {"EMBEDDING_PROVIDER": "unknown"}):
                body = self.retrieve_ok("pain fever")
            self.assertTrue(body["results"])
            self.assertTrue(any(
                warning.startswith("vector_retrieval_unavailable")
                for warning in body["warnings"]
            ))
            self.assertTrue(all(
                item["retrieval_method"] == "keyword" for item in body["results"]
            ))

        def test_similarity_threshold_is_reported_not_silent(self):
            self.prepare_corpus()
            with patch.object(rag_retrieval_service, "RETRIEVAL_MIN_SIMILARITY", 1.1):
                body = self.retrieve_ok("pain fever", keyword_candidates=0)
            self.assertEqual(body["results"], [])
            self.assertGreater(body["counts"]["filtered_below_threshold"], 0)


if __name__ == "__main__":
    unittest.main()
