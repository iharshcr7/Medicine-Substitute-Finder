"""Metric math for answer-generation evaluation (no database)."""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.answer_eval import evaluate_answer, evaluate_system  # noqa: E402


class AnswerEvaluationTest(unittest.TestCase):
    EXPECTED = {
        "id": "q1",
        "expected_citation_chunk_ids": ["c1"],
        "expected_page_numbers": [2],
        "expected_insufficient_evidence": False,
        "expected_conflict": False,
    }

    def test_grounded_answer_scores_perfectly(self):
        response = {
            "status": "answered",
            "claims": [{"text": "x", "citations": [{"chunk_id": "c1", "pages": [2]}]}],
            "citations": [{"chunk_id": "c1", "pages": [2]}],
        }
        result = evaluate_answer(self.EXPECTED, response)
        self.assertEqual(result["citation_precision"], 1.0)
        self.assertEqual(result["citation_coverage"], 1.0)
        self.assertEqual(result["claim_support_rate"], 1.0)
        self.assertEqual(result["unsupported_claim_rate"], 0.0)
        self.assertEqual(result["page_citation_accuracy"], 1.0)
        self.assertEqual(result["evidence_provenance_accuracy"], 1.0)
        self.assertEqual(result["insufficient_evidence_detection"], 1)
        self.assertEqual(result["conflict_detection"], 1)

    def test_wrong_citation_is_penalized(self):
        response = {
            "status": "answered",
            "claims": [{"text": "x", "citations": [{"chunk_id": "c2", "pages": [9]}]}],
            "citations": [{"chunk_id": "c2", "pages": [9]}],
        }
        result = evaluate_answer(self.EXPECTED, response)
        self.assertEqual(result["citation_precision"], 0.0)
        self.assertEqual(result["claim_support_rate"], 0.0)
        self.assertEqual(result["unsupported_claim_rate"], 1.0)
        self.assertEqual(result["page_citation_accuracy"], 0.0)
        self.assertEqual(result["evidence_provenance_accuracy"], 0.0)

    def test_insufficient_and_conflict_detection(self):
        expected = {**self.EXPECTED,
                    "expected_insufficient_evidence": True,
                    "expected_conflict": True}
        detected = evaluate_answer(expected, {
            "status": "conflicting_evidence", "claims": [], "citations": [],
        })
        self.assertEqual(detected["insufficient_evidence_detection"], 0)
        self.assertEqual(detected["conflict_detection"], 1)
        missed = evaluate_answer(expected, {
            "status": "answered", "claims": [], "citations": [],
        })
        self.assertEqual(missed["insufficient_evidence_detection"], 0)
        self.assertEqual(missed["conflict_detection"], 0)

    def test_evaluate_system_aggregates_per_query(self):
        dataset = {
            "name": "toy",
            "queries": [
                {**self.EXPECTED, "query": "one"},
                {**self.EXPECTED, "id": "q2", "query": "two"},
            ],
        }

        def runner(query, filters):
            if query == "one":
                return {
                    "status": "answered",
                    "claims": [{"citations": [{"chunk_id": "c1", "pages": [2]}]}],
                    "citations": [{"chunk_id": "c1", "pages": [2]}],
                }
            return {"status": "answered", "claims": [], "citations": []}

        report = evaluate_system(runner, dataset)
        self.assertEqual(report["dataset_size"], 2)
        self.assertEqual(report["aggregate"]["citation_precision"], 0.5)
        self.assertEqual(report["aggregate"]["page_citation_accuracy"], 0.5)
        self.assertIn("not medical correctness", report["notes"])


if __name__ == "__main__":
    unittest.main()
