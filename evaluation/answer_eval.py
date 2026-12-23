"""Transparent evaluation of generated RAG answers.

No dataset or metric is fabricated here. You supply a curated JSON dataset:

{
  "name": "my-answer-set",
  "description": "Who judged relevance and how",
  "queries": [
    {
      "id": "q1",
      "query": "What storage conditions are documented?",
      "filters": {"document_id": "<uuid>"},
      "expected_citation_chunk_ids": ["<uuid>"],
      "expected_page_numbers": [2],
      "expected_insufficient_evidence": false,
      "expected_conflict": false
    }
  ]
}

Metrics measure grounding and citation mechanics against expected evidence -
not medical correctness. An LLM judge is deliberately not treated as proof.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable

from evaluation.rag_quality import (
    check_answerability,
    check_forbidden_claims,
    check_numeric_preservation,
    check_qualifications,
    check_scope,
    check_unit_preservation,
    has_negation,
)


def _mean(values: list[float | int | None]) -> float | None:
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 4) if values else None


def _citation_chunk(citation: dict) -> str | None:
    return citation.get("chunk_id")


def evaluate_answer(expected: dict, response: dict) -> dict:
    claims = response.get("claims") or []
    citations = response.get("citations") or []
    answer_text = response.get("answer") or " ".join(
        claim.get("text", "") for claim in claims
    )
    expected_chunks = set(expected.get("expected_citation_chunk_ids") or [])
    expected_pages = set(expected.get("expected_page_numbers") or [])

    claim_citations = [
        citation for claim in claims for citation in claim.get("citations") or []
    ]
    cited_chunks = {_citation_chunk(citation) for citation in citations}
    supported_claims = sum(
        1 for claim in claims
        if claim.get("citations") and all(
            _citation_chunk(citation) in expected_chunks
            for citation in claim["citations"]
        )
    )
    unsupported_claims = sum(
        1 for claim in claims
        if any(
            _citation_chunk(citation) not in expected_chunks
            for citation in claim.get("citations") or []
        )
    )

    return {
        "id": expected.get("id"),
        "status": response.get("status"),
        "claims": len(claims),
        "citations": len(citations),
        "citation_precision": (
            len(cited_chunks & expected_chunks) / len(cited_chunks)
            if cited_chunks else 0.0
        ),
        "citation_coverage": (
            sum(1 for claim in claims if claim.get("citations")) / len(claims)
            if claims else 0.0
        ),
        "claim_support_rate": (
            supported_claims / len(claims) if claims else 0.0
        ),
        "unsupported_claim_rate": (
            unsupported_claims / len(claims) if claims else 0.0
        ),
        "page_citation_accuracy": (
            sum(
                1 for citation in claim_citations
                if set(citation.get("pages") or []) & expected_pages
            ) / len(claim_citations)
            if claim_citations else 0.0
        ),
        "evidence_provenance_accuracy": (
            sum(
                1 for citation in claim_citations
                if _citation_chunk(citation) in expected_chunks
            ) / len(claim_citations)
            if claim_citations else 0.0
        ),
        "insufficient_evidence_detection": int(
            bool(expected.get("expected_insufficient_evidence"))
            == (response.get("status") == "insufficient_evidence")
        ),
        "conflict_detection": int(
            bool(expected.get("expected_conflict"))
            == (response.get("status") == "conflicting_evidence")
        ),
        **_extended_metrics(expected, response, claims, citations, answer_text),
    }


def _extended_metrics(expected: dict, response: dict, claims: list,
                      citations: list, answer_text: str) -> dict:
    """Optional metrics; absent expectations yield None and are skipped."""
    metrics: dict = {
        "answerability_accuracy": None,
        "document_reference_accuracy": None,
        "numeric_accuracy": None,
        "unit_accuracy": None,
        "negation_preservation": None,
        "qualification_preservation": None,
        "product_specificity_accuracy": None,
        "forbidden_claim_violations": None,
        "latency_ms": response.get("latency_ms"),
    }
    if expected.get("expected_answerability"):
        metrics["answerability_accuracy"] = int(check_answerability(
            expected["expected_answerability"], response.get("status"), len(claims),
        )["passed"])
    expected_documents = set(expected.get("expected_document_ids") or [])
    cited_documents = {citation.get("document_id") for citation in citations}
    if expected_documents:
        metrics["document_reference_accuracy"] = (
            len(cited_documents & expected_documents) / len(cited_documents)
            if cited_documents else 0.0
        )
    if expected.get("expected_numeric_values"):
        metrics["numeric_accuracy"] = int(check_numeric_preservation(
            expected["expected_numeric_values"], answer_text,
        )["passed"])
    if expected.get("expected_units"):
        metrics["unit_accuracy"] = int(check_unit_preservation(
            expected["expected_units"], answer_text,
        )["passed"])
    expected_negation = expected.get("expected_negation")
    if expected_negation is not None:
        metrics["negation_preservation"] = int(
            bool(expected_negation) == has_negation(answer_text)
        )
    if expected.get("expected_qualifications"):
        metrics["qualification_preservation"] = int(check_qualifications(
            expected["expected_qualifications"], answer_text,
        )["passed"])
    if expected.get("expected_scope") or response.get("evidence_scopes"):
        metrics["product_specificity_accuracy"] = int(check_scope(
            expected.get("expected_scope") or [],
            response.get("evidence_scopes") or [],
        )["passed"])
    if expected.get("forbidden_claims"):
        metrics["forbidden_claim_violations"] = int(not check_forbidden_claims(
            expected["forbidden_claims"], answer_text,
        )["passed"])
    return metrics


def evaluate_system(runner: Callable[[str, dict], dict], dataset: dict) -> dict:
    per_query = [
        evaluate_answer(item, runner(item["query"], item.get("filters") or {}))
        for item in dataset.get("queries") or []
    ]
    metrics = (
        "citation_precision", "citation_coverage", "claim_support_rate",
        "unsupported_claim_rate", "page_citation_accuracy",
        "evidence_provenance_accuracy", "insufficient_evidence_detection",
        "conflict_detection",
    )
    return {
        "dataset": dataset.get("name"),
        "dataset_size": len(per_query),
        "aggregate": {
            metric: _mean([item[metric] for item in per_query])
            for metric in metrics
        },
        "queries": per_query,
        "notes": (
            "These metrics check citation/grounding mechanics against curated "
            "expected evidence, not medical correctness. A small dataset has "
            "high variance; an LLM judge is not proof."
        ),
    }


def _live_runner():
    project_root = Path(__file__).resolve().parents[1]
    for path in (str(project_root), str(project_root / "backend")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from app.database.connection import SessionLocal
    from app.services.auth_service import Actor
    from app.services.rag_answer_service import answer_question
    from app.services.rag_retrieval_service import RetrievalFilters

    actor = Actor(user_id=None, identifier="system:answer-eval", role="system")

    def runner(query: str, filters: dict) -> dict:
        session = SessionLocal()
        try:
            return answer_question(
                session, query, actor=actor, filters=RetrievalFilters(**filters),
            )
        finally:
            session.close()

    return runner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    args = parser.parse_args(argv)
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    report = evaluate_system(_live_runner(), dataset)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
