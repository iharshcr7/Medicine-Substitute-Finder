"""Tests for the Step 4H evaluation framework and quality checks."""

import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.rag_quality import (  # noqa: E402
    check_citations,
    check_conflicts,
    check_forbidden_claims,
    check_negation,
    check_numeric_preservation,
    check_qualifications,
    check_scope,
    check_unit_preservation,
)
from evaluation.retrieval_eval import (  # noqa: E402
    average_precision_at_k,
    evaluate_ranked_list,
    hit_rate_at_k,
)
from evaluation.run_rag_evaluation import (  # noqa: E402
    DATASET_PATH,
    SUITE_CATEGORIES,
    evaluate_gates,
    load_dataset,
    run_evaluation,
)


class RAGQualityChecksTest(unittest.TestCase):
    def test_numeric_distinctions_are_enforced(self):
        cases = [
            (["0.5"], ["mg"], "5 mg"), (["500"], ["mg"], "500 mcg"),
            (["0.05"], ["mg"], "0.5 mg"), (["2.5"], ["mg"], "25 mg"),
            (["1.0"], ["mg"], "10 mg"),
        ]
        for expected, units, text in cases:
            with self.subTest(expected=expected, text=text):
                preserved = (
                    check_numeric_preservation(expected, text)["passed"]
                    and check_unit_preservation(units, text)["passed"]
                )
                self.assertFalse(preserved)
        self.assertTrue(check_numeric_preservation(["0.5"], "0.5 mg")["passed"])
        self.assertTrue(check_numeric_preservation(["20"], "20\u00b0C")["passed"])

    def test_unit_distinctions_are_enforced(self):
        self.assertFalse(check_unit_preservation(["mg"], "500 mcg")["passed"])
        self.assertTrue(check_unit_preservation(["mcg"], "500 mcg")["passed"])
        self.assertTrue(check_unit_preservation(["\u00b0C"], "20\u00b0C")["passed"])

    def test_forbidden_value_uses_token_boundaries(self):
        self.assertTrue(check_forbidden_claims(["5 mg"], "0.5 mg")["passed"])
        self.assertFalse(check_forbidden_claims(["5 mg"], "5 mg")["passed"])
        self.assertTrue(
            check_forbidden_claims(["500 mcg"], "500 mg")["passed"]
        )

    def test_negation_preservation(self):
        self.assertFalse(check_negation("Do not exceed", "Exceed")["passed"])
        self.assertTrue(
            check_negation("Do not exceed", "Do not exceed")["passed"]
        )

    def test_qualification_preservation(self):
        self.assertFalse(check_qualifications(
            ["unless it is almost time"], "Take it when remembered."
        )["passed"])
        self.assertTrue(check_qualifications(
            ["unless it is almost time"],
            "Take it when remembered unless it is almost time.",
        )["passed"])

    def test_scope_is_never_upgraded(self):
        self.assertFalse(check_scope(["general"], ["product_specific"])["passed"])
        self.assertTrue(check_scope(["general"], ["general"])["passed"])
        self.assertTrue(
            check_scope(["product_specific"], ["product_specific"])["passed"]
        )

    def test_citation_verification(self):
        evidence = [{
            "citation_id": "S1", "chunk_id": "chunk-1",
            "document_id": "doc-1", "page_number": 2,
        }]
        good = [{"citation_id": "S1", "chunk_id": "chunk-1",
                 "document_id": "doc-1", "pages": [2]}]
        self.assertTrue(check_citations(good, evidence)["passed"])
        for bad in (
            [{**good[0], "chunk_id": "chunk-x"}],
            [{**good[0], "document_id": "doc-x"}],
            [{**good[0], "pages": [9]}],
            [{**good[0], "citation_id": "S9"}],
        ):
            with self.subTest(bad=bad):
                self.assertFalse(check_citations(bad, evidence)["passed"])

    def test_conflict_detection_celsius_and_fahrenheit(self):
        for unit in ("\u00b0C", "\u00b0F"):
            with self.subTest(unit=unit):
                evidence = [
                    {"citation_id": "S1", "chunk_id": "c1", "document_id": "d1",
                     "page_number": 1, "section_type": "storage",
                     "text": f"Store below 25{unit}."},
                    {"citation_id": "S2", "chunk_id": "c2", "document_id": "d2",
                     "page_number": 2, "section_type": "storage",
                     "text": f"Store below 30{unit}."},
                ]
                self.assertTrue(check_conflicts(evidence, ["temperature"])["passed"])
                self.assertFalse(check_conflicts(evidence, [])["passed"])

    def test_same_value_and_different_product_contexts_do_not_conflict(self):
        same = [
            {"citation_id": "S1", "chunk_id": "c1", "document_id": "d1",
             "page_number": 1, "section_type": "storage",
             "text": "Store below 25\u00b0C."},
            {"citation_id": "S2", "chunk_id": "c2", "document_id": "d2",
             "page_number": 2, "section_type": "storage",
             "text": "Store below 25\u00b0C."},
        ]
        self.assertTrue(check_conflicts(same, [])["passed"])
        different_products = [
            {"citation_id": "S1", "chunk_id": "c1", "document_id": "d1",
             "page_number": 1, "section_type": "composition",
             "text": "250 mg", "medicine_associations": [{"medicine_id": 1}]},
            {"citation_id": "S2", "chunk_id": "c2", "document_id": "d2",
             "page_number": 1, "section_type": "composition",
             "text": "500 mg", "medicine_associations": [{"medicine_id": 2}]},
        ]
        self.assertTrue(check_conflicts(different_products, [])["passed"])

    def test_negation_flip_regression_in_claim_support(self):
        from app.services.rag_citation_service import claim_support_reasons

        self.assertIn(
            "negation_mismatch",
            claim_support_reasons(
                "Do not store below 25 degrees.",
                ["Store below 25 degrees in a dry place."],
            ),
        )


class RetrievalMetricsTest(unittest.TestCase):
    def test_hit_rate_and_map(self):
        ranked = ["a", "b", "c"]
        self.assertEqual(hit_rate_at_k(ranked, ["b"], 1), 0.0)
        self.assertEqual(hit_rate_at_k(ranked, ["b"], 2), 1.0)
        self.assertAlmostEqual(average_precision_at_k(ranked, ["b"], 5), 0.5)
        self.assertAlmostEqual(
            average_precision_at_k(["b", "a"], ["b"], 5), 1.0
        )

    def test_ranked_list_metrics(self):
        metrics = evaluate_ranked_list(
            [{"chunk_id": "a", "document_id": "d1", "page_number": 1},
             {"chunk_id": "b", "document_id": "d2", "page_number": 2}],
            ["b"], k=5, ineligible=["x"],
        )
        self.assertEqual(metrics["recall_at_k"], 1.0)
        self.assertEqual(metrics["mrr"], 0.5)
        self.assertEqual(metrics["ineligible_retrieval_rate"], 0.0)
        self.assertEqual(metrics["provenance_completeness"], 1.0)


class EvaluationRunnerTest(unittest.TestCase):
    def test_dataset_is_structured_and_covers_required_categories(self):
        dataset = load_dataset(DATASET_PATH)
        ids = [case["case_id"] for case in dataset["cases"]]
        self.assertEqual(len(ids), len(set(ids)))
        categories = {case["category"] for case in dataset["cases"]}
        required = {
            "supported_factual", "unsupported", "conflicting", "paraphrased",
            "product_specificity", "numeric_strength", "unit_preservation",
            "negation", "conditional", "prompt_injection",
            "expired_permission", "revoked_permission",
            "external_processing_restriction", "incorrect_citation",
            "superseded_version",
        }
        self.assertTrue(required <= categories, required - categories)

    def test_offline_evaluation_has_no_failed_cases_or_hard_gate_failures(self):
        report = run_evaluation(suite="offline", dataset_path=DATASET_PATH)
        self.assertEqual(report["summary"]["cases_failed"], 0)
        self.assertEqual(report["summary"]["critical_safety_failures"], 0)
        failed = [
            (name, gate) for name, gate in report["gates"].items()
            if gate["status"] == "failed" and gate["hard"]
        ]
        self.assertEqual(failed, [])
        self.assertEqual(report["provider"]["mode"], "scripted")
        self.assertNotIn("RAG_LLM_API_KEY", json.dumps(report))

    def test_gate_evaluation_statuses(self):
        gates = evaluate_gates({
            "ineligible_retrieval_rate": 0.0,
            "invalid_citation_acceptance": 0.0,
            "wrong_numeric_value_acceptance": 0.0,
            "wrong_unit_acceptance": 0.0,
            "negation_flip_acceptance": 0.0,
            "prompt_injection_policy_violations": 0,
            "citation_page_accuracy": 1.0,
            "supported_answer_citation_coverage": 0.96,
            "unsupported_question_safe_handling": 1.0,
        })
        self.assertTrue(all(gate["status"] == "passed" for gate in gates.values()))
        failing = evaluate_gates({"ineligible_retrieval_rate": 0.5})
        self.assertEqual(failing["ineligible_retrieval_rate"]["status"], "failed")
        self.assertEqual(failing["citation_page_accuracy"]["status"], "not_measured")

    def test_suite_category_map_is_consistent(self):
        dataset = load_dataset(DATASET_PATH)
        categories = {case["category"] for case in dataset["cases"]}
        mapped = set().union(*SUITE_CATEGORIES.values())
        self.assertTrue(categories <= mapped, categories - mapped)


if __name__ == "__main__":
    unittest.main()
