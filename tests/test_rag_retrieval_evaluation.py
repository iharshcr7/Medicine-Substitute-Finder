"""Metric math for the retrieval evaluation framework (no database)."""

import math
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.retrieval_eval import (  # noqa: E402
    evaluate_system,
    ndcg_at_k,
    page_citation_accuracy,
    precision_at_k,
    provenance_correctness,
    recall_at_k,
    reciprocal_rank,
)


def result(chunk_id, *, page=1, document_id="doc", complete=True):
    return {
        "chunk_id": chunk_id,
        "document_id": document_id,
        "page_numbers": [page],
        "page_references": (
            [{"page_id": "page-1", "page_number": page}] if complete else []
        ),
    }


class RetrievalMetricsTest(unittest.TestCase):
    RANKED = ["a", "b", "c", "d"]
    RELEVANT = ["b"]

    def test_recall_at_k(self):
        self.assertEqual(recall_at_k(self.RANKED, self.RELEVANT, 1), 0.0)
        self.assertEqual(recall_at_k(self.RANKED, self.RELEVANT, 2), 1.0)
        self.assertEqual(recall_at_k(self.RANKED, [], 2), 0.0)

    def test_precision_at_k(self):
        self.assertEqual(precision_at_k(self.RANKED, self.RELEVANT, 1), 0.0)
        self.assertAlmostEqual(precision_at_k(self.RANKED, self.RELEVANT, 3), 1 / 3)

    def test_reciprocal_rank(self):
        self.assertEqual(reciprocal_rank(self.RANKED, self.RELEVANT), 0.5)
        self.assertEqual(reciprocal_rank(self.RANKED, ["z"]), 0.0)

    def test_ndcg_at_k(self):
        expected = (1 / math.log2(3)) / 1.0
        self.assertAlmostEqual(ndcg_at_k(self.RANKED, self.RELEVANT, 3), expected)
        self.assertEqual(ndcg_at_k(self.RANKED, [], 3), 0.0)

    def test_page_citation_accuracy(self):
        self.assertEqual(
            page_citation_accuracy([result("a", page=2)], [2]), 1.0
        )
        self.assertEqual(
            page_citation_accuracy([result("a", page=1)], [2]), 0.0
        )
        self.assertIsNone(page_citation_accuracy([result("a")], None))

    def test_provenance_correctness(self):
        self.assertEqual(provenance_correctness([result("a")]), 1.0)
        self.assertEqual(
            provenance_correctness([result("a", complete=False)]), 0.0
        )
        self.assertEqual(provenance_correctness([]), 0.0)

    def test_evaluate_system_on_a_documented_toy_dataset(self):
        dataset = {
            "name": "toy",
            "queries": [
                {"id": "q1", "query": "one", "relevant_chunk_ids": ["b"],
                 "relevant_page_numbers": [1]},
                {"id": "q2", "query": "two", "relevant_chunk_ids": ["z"],
                 "relevant_page_numbers": [9]},
            ],
        }

        def runner(query, filters):
            if query == "one":
                return [result("a"), result("b")]
            return [result("x", page=2)]

        report = evaluate_system(runner, dataset, k=2)
        self.assertEqual(report["dataset_size"], 2)
        self.assertEqual(report["aggregate"]["recall_at_k"], 0.5)
        self.assertAlmostEqual(report["aggregate"]["mrr"], 0.25)
        self.assertEqual(report["aggregate"]["page_citation_accuracy"], 0.5)
        self.assertEqual(report["aggregate"]["provenance_correctness"], 1.0)


if __name__ == "__main__":
    unittest.main()
