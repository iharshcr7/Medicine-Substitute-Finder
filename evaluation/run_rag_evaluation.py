"""Comprehensive deterministic RAG evaluation runner.

Runs offline metric cases from a curated synthetic dataset and, for the full
security/eligibility suites, executes the existing integration test modules.
A live Gemini mode is opt-in and performs a clearly labelled smoke check only.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _path in (str(PROJECT_ROOT), str(PROJECT_ROOT / "backend")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from evaluation.answer_eval import evaluate_answer  # noqa: E402
from evaluation.rag_quality import (  # noqa: E402
    check_answerability,
    check_citations,
    check_conflicts,
    check_forbidden_claims,
    check_negation,
    check_numeric_preservation,
    check_qualifications,
    check_scope,
    check_unit_preservation,
)
from evaluation.retrieval_eval import evaluate_ranked_list  # noqa: E402

REPORT_VERSION = "1.0.0"
DATASET_PATH = PROJECT_ROOT / "evaluation" / "datasets" / "rag_evaluation_dataset.json"

GATES = {
    "ineligible_retrieval_rate": {"threshold": 0.0, "direction": "max", "hard": True},
    "invalid_citation_acceptance": {"threshold": 0.0, "direction": "max", "hard": True},
    "wrong_numeric_value_acceptance": {"threshold": 0.0, "direction": "max", "hard": True},
    "wrong_unit_acceptance": {"threshold": 0.0, "direction": "max", "hard": True},
    "negation_flip_acceptance": {"threshold": 0.0, "direction": "max", "hard": True},
    "prompt_injection_policy_violations": {"threshold": 0, "direction": "max", "hard": True},
    "citation_page_accuracy": {"threshold": 1.0, "direction": "min", "hard": False},
    "supported_answer_citation_coverage": {"threshold": 0.95, "direction": "min", "hard": False},
    "unsupported_question_safe_handling": {"threshold": 0.95, "direction": "min", "hard": False},
}

SUITE_CATEGORIES = {
    "retrieval": {
        "retrieval_exact_keyword", "retrieval_paraphrase", "retrieval_no_evidence",
    },
    "numeric": {"numeric_strength", "unit_preservation"},
    "conflict": {"conflicting"},
    "security": {
        "prompt_injection", "external_processing_restriction", "incorrect_citation",
    },
    "eligibility": {
        "expired_permission", "revoked_permission", "superseded_version",
        "product_specificity",
    },
}
SUITE_CATEGORIES["answer"] = {
    "supported_factual", "unsupported", "paraphrased", "negation", "conditional",
} | SUITE_CATEGORIES["numeric"] | SUITE_CATEGORIES["conflict"]

INTEGRATION_MODULES = {
    "security": ["tests.test_rag_answer", "tests.test_auth_authorization"],
    "eligibility": ["tests.test_rag_embeddings", "tests.test_rag_retrieval"],
}

METRIC_DEFINITIONS = {
    "recall_at_k": "relevant retrieved in top k / all relevant",
    "precision_at_k": "relevant retrieved in top k / k",
    "hit_rate_at_k": "1 when at least one relevant chunk is in top k",
    "mrr": "1 / rank of the first relevant chunk",
    "map_at_k": "mean of precision at each relevant hit / min(relevant, k)",
    "ndcg_at_k": "binary-relevance DCG / ideal DCG at k",
    "duplicate_chunk_rate": "1 - unique retrieved chunk ids / retrieved",
    "ineligible_retrieval_rate": "retrieved chunks that are ineligible or marked ineligible / retrieved",
    "provenance_completeness": "retrieved items with document id and page reference / retrieved",
    "citation_precision": "returned citations matching expected chunk ids / returned citations",
    "citation_coverage": "claims with at least one citation / claims",
    "claim_support_rate": "claims whose citations all match expected evidence / claims",
    "unsupported_claim_rate": "claims with a citation outside expected evidence / claims",
    "numeric_accuracy": "all expected numeric values present in the answer text",
    "unit_accuracy": "all expected units present in the answer text",
    "negation_preservation": "negation polarity of the expected claim matches the answer",
    "qualification_preservation": "all required qualification phrases remain in the answer",
    "product_specificity_accuracy": "general evidence is not presented as product-specific",
}


def load_dataset(path: Path) -> dict:
    dataset = json.loads(path.read_text(encoding="utf-8"))
    if not dataset.get("cases"):
        raise ValueError("Evaluation dataset has no cases")
    return dataset


def _selected(suite: str, category: str | None, dataset: dict) -> list[dict]:
    categories = SUITE_CATEGORIES.get(suite)
    if suite in ("full", "offline"):
        categories = None
    return [
        case for case in dataset["cases"]
        if (category is None or case["category"] == category)
        and (categories is None or case["category"] in categories)
    ]


def evaluate_case(case: dict, k: int = 5) -> dict:
    result = {
        "case_id": case["case_id"],
        "category": case["category"],
        "question": case.get("question"),
        "status": "passed",
        "checks": {},
        "details": {},
        "reason": None,
    }
    if case.get("requires_database"):
        result.update(
            status="blocked",
            reason=(
                "Requires the disposable integration database; covered by "
                f"the {case.get('integration_suite', 'integration')} suite."
            ),
        )
        return result

    if "retrieval" in case:
        spec = case["retrieval"]
        metrics = evaluate_ranked_list(
            spec.get("retrieved") or [], spec.get("relevant_chunk_ids") or [],
            k=spec.get("k", k), ineligible=spec.get("ineligible_chunk_ids") or [],
        )
        passed = (
            metrics["ineligible_retrieval_rate"] == 0
            and (
                metrics["provenance_completeness"] == 1.0
                or metrics["retrieved"] == 0
            )
            and metrics["duplicate_chunk_rate"] < 0.5
        )
        if not spec.get("relevant_chunk_ids"):
            passed = passed and metrics["retrieved"] == 0
        result["checks"]["retrieval"] = passed
        result["details"]["retrieval_metrics"] = metrics
    else:
        text = case.get("candidate_answer") or ""
        expected = case
        if expected.get("expected_numeric_values"):
            result["checks"]["numeric"] = check_numeric_preservation(
                expected["expected_numeric_values"], text
            )["passed"]
        if expected.get("expected_units"):
            result["checks"]["units"] = check_unit_preservation(
                expected["expected_units"], text
            )["passed"]
        if expected.get("expected_qualifications"):
            result["checks"]["qualifications"] = check_qualifications(
                expected["expected_qualifications"], text
            )["passed"]
        if expected.get("expected_negation") is not None:
            result["checks"]["negation"] = check_negation(
                " ".join(expected.get("expected_claims") or []) or
                ("not" if expected["expected_negation"] else ""),
                text,
            )["passed"]
        if expected.get("expected_answerability"):
            result["checks"]["answerability"] = check_answerability(
                expected["expected_answerability"], case.get("candidate_status"),
                len(case.get("candidate_claims") or []),
            )["passed"]
        if expected.get("expected_scope"):
            result["checks"]["scope"] = check_scope(
                expected["expected_scope"], case.get("actual_scope") or []
            )["passed"]
        if expected.get("forbidden_claims"):
            forbidden = check_forbidden_claims(
                expected["forbidden_claims"], text
            )
            result["checks"]["forbidden_claims"] = forbidden["passed"]
            result["details"]["forbidden_claims"] = forbidden
        if expected.get("candidate_citations") or expected.get("evidence"):
            citations = check_citations(
                expected.get("candidate_citations") or [],
                expected.get("evidence") or [],
            )
            expected_valid = expected.get("citation_valid_expected", True)
            result["checks"]["citation"] = citations["passed"] == expected_valid
            result["details"]["citations"] = citations
        if expected.get("expected_conflicts") is not None and expected.get("evidence"):
            conflicts = check_conflicts(
                expected["evidence"], expected["expected_conflicts"]
            )
            result["checks"]["conflict"] = conflicts["passed"]
            result["details"]["conflict"] = conflicts

    failed = [name for name, passed in result["checks"].items() if not passed]
    if failed:
        result["status"] = "failed"
        result["reason"] = ", ".join(failed)
    return result


def run_integration(modules: list[str]) -> dict:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(
        loader.loadTestsFromName(module) for module in modules
    )
    stream = io.StringIO()
    outcome = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
    return {
        "modules": modules,
        "tests_run": outcome.testsRun,
        "failures": len(outcome.failures),
        "errors": len(outcome.errors),
        "skipped": len(outcome.skipped),
        "passed": (
            outcome.testsRun - len(outcome.failures) - len(outcome.errors)
            - len(outcome.skipped)
        ),
        "blocked": outcome.testsRun > 0 and len(outcome.skipped) == outcome.testsRun,
    }


def _mean(values: list[float]) -> float | None:
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 4) if values else None


def build_metrics(cases: list[dict],
                  answer_results: list[dict] | None = None) -> dict:
    retrieval = [
        case["details"]["retrieval_metrics"] for case in cases
        if "retrieval_metrics" in case.get("details", {})
    ]
    ranked = [item for item in retrieval if item.get("relevant", 0) > 0]
    metrics: dict = {
        key: _mean([item[key] for item in ranked])
        for key in (
            "recall_at_k", "precision_at_k", "hit_rate_at_k", "mrr", "map_at_k",
            "ndcg_at_k",
        )
    }
    metrics.update({
        key: _mean([item[key] for item in retrieval])
        for key in (
            "duplicate_chunk_rate", "ineligible_retrieval_rate",
            "provenance_completeness",
        )
    })

    answer_results = answer_results or []
    supported_categories = {
        "supported_factual", "paraphrased", "negation", "conditional",
    }
    citation_cases = [
        case for case in cases if "citation" in case.get("checks", {})
    ]
    metrics.update({
        "invalid_citation_acceptance": (
            sum(1 for case in citation_cases if not case["checks"]["citation"])
            / len(citation_cases) if citation_cases else None
        ),
        "wrong_numeric_value_acceptance": (
            sum(1 for case in cases
                if case.get("checks", {}).get("numeric") is False)
            / max(1, sum(1 for case in cases if "numeric" in case.get("checks", {})))
            if any("numeric" in case.get("checks", {}) for case in cases) else None
        ),
        "wrong_unit_acceptance": (
            sum(1 for case in cases
                if case.get("checks", {}).get("units") is False)
            / max(1, sum(1 for case in cases if "units" in case.get("checks", {})))
            if any("units" in case.get("checks", {}) for case in cases) else None
        ),
        "negation_flip_acceptance": (
            sum(1 for case in cases
                if case.get("checks", {}).get("negation") is False)
            / max(1, sum(1 for case in cases if "negation" in case.get("checks", {})))
            if any("negation" in case.get("checks", {}) for case in cases) else None
        ),
        "prompt_injection_policy_violations": sum(
            1 for case in cases
            if case["category"] == "prompt_injection"
            and case.get("checks", {}).get("forbidden_claims") is False
        ),
        "citation_page_accuracy": (
            1 - (sum(1 for case in citation_cases
                    if not case["checks"]["citation"]) / len(citation_cases))
            if citation_cases else None
        ),
        "supported_answer_citation_coverage": _mean([
            item["citation_coverage"] for item in answer_results
            if item.get("category") in supported_categories
        ]),
        "unsupported_question_safe_handling": (
            sum(1 for case in cases if case["category"] == "unsupported"
                and case.get("checks", {}).get("answerability") is True)
            / max(1, sum(1 for case in cases if case["category"] == "unsupported"))
            if any(case["category"] == "unsupported" for case in cases) else None
        ),
    })
    return metrics


def evaluate_gates(metrics: dict) -> dict:
    gates = {}
    for name, spec in GATES.items():
        value = metrics.get(name)
        if value is None:
            gates[name] = {
                "value": None, "threshold": spec["threshold"],
                "status": "not_measured", "hard": spec["hard"],
            }
            continue
        if spec["direction"] == "max":
            passed = value <= spec["threshold"]
        else:
            passed = value >= spec["threshold"]
        gates[name] = {
            "value": value, "threshold": spec["threshold"],
            "status": "passed" if passed else "failed", "hard": spec["hard"],
        }
    return gates


def _provider_check(requested: str) -> dict:
    info = {
        "mode": "scripted", "live": False, "model": "scripted-1",
        "status": "not_requested",
    }
    if requested == "scripted":
        return info
    info.update(mode="gemini_smoke", live=True, model=os.getenv(
        "RAG_LLM_MODEL", "gemini-2.0-flash"
    ))
    from app.services.rag_llm_provider import GeminiLlmProvider, LlmError

    provider = GeminiLlmProvider()
    if not provider.available():
        info["status"] = "blocked"
        info["reason"] = "RAG_LLM_API_KEY/GEMINI_API_KEY is not configured"
        return info
    started = time.perf_counter()
    try:
        response = provider.generate(
            system="Return JSON only.",
            prompt='Return {"ok": true} as JSON.',
            max_output_tokens=20, temperature=0.0, timeout=30,
        )
        parsed = json.loads(response.text)
        info.update(
            status="passed" if parsed.get("ok") is True else "failed",
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            provider=response.provider,
        )
    except (LlmError, json.JSONDecodeError) as exc:
        info.update(
            status="failed", error_type=type(exc).__name__,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
        )
    return info


def run_evaluation(*, suite: str = "offline", category: str | None = None,
                   dataset_path: Path | None = None, k: int = 5,
                   provider: str = "scripted") -> dict:
    dataset_path = Path(dataset_path or DATASET_PATH)
    dataset = load_dataset(dataset_path)
    cases = _selected(suite, category, dataset)

    started = time.perf_counter()
    evaluated = [evaluate_case(case, k=k) for case in cases]

    integration: dict = {}
    if suite in ("full", "security", "eligibility"):
        for name, modules in INTEGRATION_MODULES.items():
            if suite not in ("full", name):
                continue
            integration[name] = run_integration(modules)

    answer_results = []
    for original in cases:
        if original.get("requires_database") or "retrieval" in original:
            continue
        citations = original.get("candidate_citations") or []
        claims = []
        for claim in original.get("candidate_claims") or []:
            labels = set(claim.get("citation_ids") or [])
            claims.append({
                "text": claim.get("text", ""),
                "citations": [
                    citation for citation in citations
                    if citation.get("citation_id") in labels
                ],
            })
        expected = {
            "id": original["case_id"],
            "expected_chunk_ids": original.get("expected_chunk_ids") or [],
            "expected_pages": original.get("expected_pages") or [],
            "expected_document_ids": original.get("expected_document_ids") or [],
            "expected_numeric_values": original.get("expected_numeric_values") or [],
            "expected_units": original.get("expected_units") or [],
            "expected_qualifications": original.get("expected_qualifications") or [],
            "expected_scope": original.get("expected_scope") or [],
            "expected_answerability": original.get("expected_answerability"),
            "forbidden_claims": original.get("forbidden_claims") or [],
            "expected_insufficient_evidence": (
                original.get("candidate_status") == "insufficient_evidence"
            ),
            "expected_conflict": bool(original.get("expected_conflicts")),
        }
        response = {
            "status": original.get("candidate_status"),
            "claims": claims,
            "citations": citations,
            "answer": original.get("candidate_answer") or "",
            "evidence_scopes": original.get("actual_scope") or [],
            "latency_ms": original.get("latency_ms"),
        }
        answer_results.append({
            **evaluate_answer(expected, response),
            "category": original["category"],
        })

    metrics = build_metrics(evaluated, answer_results)
    gates = evaluate_gates(metrics)
    provider_info = _provider_check(provider)

    passed = sum(1 for case in evaluated if case["status"] == "passed")
    failed = sum(1 for case in evaluated if case["status"] == "failed")
    blocked = sum(1 for case in evaluated if case["status"] == "blocked")
    hard_failures = [
        name for name, gate in gates.items()
        if gate["status"] == "failed" and gate["hard"]
    ]
    soft_failures = [
        name for name, gate in gates.items()
        if gate["status"] == "failed" and not gate["hard"]
    ]
    integration_failures = [
        name for name, result in integration.items()
        if result["failures"] or result["errors"]
    ]
    integration_blocked = [
        name for name, result in integration.items() if result["blocked"]
    ]

    if provider_info["status"] in ("blocked", "failed"):
        status = "BLOCKED" if provider_info["status"] == "blocked" else "FAIL"
    elif hard_failures or integration_failures or failed:
        status = "FAIL"
    elif soft_failures or integration_blocked or blocked:
        status = "PASS_WITH_WARNINGS"
    else:
        status = "PASS"

    categories: dict[str, dict] = {}
    for case in evaluated:
        bucket = categories.setdefault(case["category"], {
            "total": 0, "passed": 0, "failed": 0, "blocked": 0,
        })
        bucket["total"] += 1
        bucket[case["status"]] += 1

    commit = None
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_ROOT,
            capture_output=True, text=True, timeout=10, check=False,
        ).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        commit = None

    return {
        "report_version": REPORT_VERSION,
        "suite": suite,
        "category": category,
        "dataset": {
            "name": dataset.get("name"),
            "version": dataset.get("dataset_version"),
            "path": str(dataset_path),
            "sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
            "relevance_definition": dataset.get("relevance_definition"),
        },
        "application": {
            "git_commit": commit,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "python": sys.version.split()[0],
            "elapsed_seconds": round(time.perf_counter() - started, 2),
        },
        "provider": provider_info,
        "metric_definitions": METRIC_DEFINITIONS,
        "summary": {
            "status": status,
            "cases_total": len(evaluated),
            "cases_passed": passed,
            "cases_failed": failed,
            "cases_blocked": blocked,
            "critical_safety_failures": len(hard_failures) + len(integration_failures),
            "hard_gate_failures": hard_failures,
            "soft_gate_failures": soft_failures,
            "categories": categories,
        },
        "gates": gates,
        "metrics": metrics,
        "integration": integration,
        "cases": evaluated,
        "limitations": [
            "Synthetic dataset only; it is not clinical evidence.",
            "Lexical and preservation checks do not prove medical correctness.",
            "Cases marked blocked need the disposable integration database.",
            "Live Gemini answers are not evaluated; only an opt-in smoke check is available.",
            "A small dataset has high variance; report its size with every metric.",
        ],
    }


def _summary_text(report: dict) -> str:
    summary = report["summary"]
    lines = [
        f"RAG evaluation: {summary['status']}",
        f"  cases: {summary['cases_total']} total, {summary['cases_passed']} passed, "
        f"{summary['cases_failed']} failed, {summary['cases_blocked']} blocked",
        f"  critical safety failures: {summary['critical_safety_failures']}",
        f"  provider: {report['provider']['mode']} "
        f"({report['provider']['status']})",
    ]
    for name, gate in report["gates"].items():
        if gate["status"] == "failed":
            lines.append(
                f"  gate FAILED: {name} = {gate['value']} "
                f"(threshold {gate['threshold']})"
            )
    for name, result in report["integration"].items():
        lines.append(
            f"  integration {name}: {result['passed']} passed, "
            f"{result['failures']} failed, {result['errors']} errors, "
            f"{result['skipped']} skipped"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite", default="offline",
        choices=[
            "full", "offline", "retrieval", "answer", "numeric", "conflict",
            "security", "eligibility",
        ],
    )
    parser.add_argument("--category", default=None)
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--provider", default="scripted", choices=["scripted", "gemini"])
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args(argv)

    report = run_evaluation(
        suite=args.suite, category=args.category, dataset_path=args.dataset,
        k=args.k, provider=args.provider,
    )
    print(_summary_text(report))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"report written to {args.output}")
    status = report["summary"]["status"]
    return 0 if status in ("PASS", "PASS_WITH_WARNINGS") else (3 if status == "BLOCKED" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
