"""Transparent retrieval evaluation for keyword, vector and hybrid search.

This module contains no fabricated dataset or claimed performance. You supply
a manually curated JSON dataset of queries with expected relevant chunk ids and
optional expected page numbers, then run it against a live database.

Dataset format:

{
  "name": "my-curated-set",
  "description": "How relevance was judged and by whom",
  "queries": [
    {
      "id": "q1",
      "query": "storage conditions for paracetamol",
      "filters": {"medicine_id": 123},
      "relevant_chunk_ids": ["<uuid>", "..."],
      "relevant_page_numbers": [2, 3]
    }
  ]
}

Metrics: Recall@K, Precision@K, MRR, NDCG@K (binary relevance), page-citation
accuracy and provenance correctness. A small dataset makes every metric noisy;
report the dataset size and its curation method with any result.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Callable


def _top_k(ranked: list[str], k: int) -> list[str]:
    return list(ranked)[:max(0, k)]


def recall_at_k(ranked: list[str], relevant: list[str], k: int) -> float:
    if not relevant:
        return 0.0
    hits = len(set(_top_k(ranked, k)) & set(relevant))
    return hits / len(set(relevant))


def precision_at_k(ranked: list[str], relevant: list[str], k: int) -> float:
    if k <= 0:
        return 0.0
    hits = len(set(_top_k(ranked, k)) & set(relevant))
    return hits / k


def reciprocal_rank(ranked: list[str], relevant: list[str]) -> float:
    relevant = set(relevant)
    for rank, item in enumerate(ranked, 1):
        if item in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(ranked: list[str], relevant: list[str], k: int) -> float:
    relevant = set(relevant)
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, item in enumerate(_top_k(ranked, k), 1)
        if item in relevant
    )
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def hit_rate_at_k(ranked: list[str], relevant: list[str], k: int) -> float:
    return 1.0 if set(_top_k(ranked, k)) & set(relevant) else 0.0


def average_precision_at_k(ranked: list[str], relevant: list[str], k: int) -> float:
    relevant = set(relevant)
    if not relevant:
        return 0.0
    hits = 0
    total = 0.0
    for index, item in enumerate(_top_k(ranked, k), 1):
        if item in relevant:
            hits += 1
            total += hits / index
    return total / min(len(relevant), k)


def _chunk_id(item) -> str:
    return str(item.get("chunk_id") if isinstance(item, dict) else item)


def duplicate_chunk_rate(items: list) -> float:
    identifiers = [_chunk_id(item) for item in items]
    if not identifiers:
        return 0.0
    return 1 - len(set(identifiers)) / len(identifiers)


def ineligible_retrieval_rate(items: list, ineligible_ids) -> float:
    if not items:
        return 0.0
    ineligible = {str(item) for item in ineligible_ids or []}
    count = sum(
        1 for item in items
        if _chunk_id(item) in ineligible
        or (isinstance(item, dict) and item.get("eligible") is False)
    )
    return count / len(items)


def provenance_completeness(items: list) -> float:
    if not items:
        return 1.0  # nothing returned, nothing incomplete
    complete = sum(
        1 for item in items
        if isinstance(item, dict)
        and item.get("document_id")
        and (item.get("page_number") is not None or item.get("pages"))
    )
    return complete / len(items)


def evaluate_ranked_list(retrieved: list, relevant: list[str], *,
                         k: int = 5, ineligible=()) -> dict:
    """Metrics for one recorded ranked list with explicit relevance labels."""
    identifiers = [_chunk_id(item) for item in retrieved]
    return {
        "k": k,
        "retrieved": len(identifiers),
        "relevant": len(set(relevant)),
        "recall_at_k": recall_at_k(identifiers, relevant, k),
        "precision_at_k": precision_at_k(identifiers, relevant, k),
        "hit_rate_at_k": hit_rate_at_k(identifiers, relevant, k),
        "mrr": reciprocal_rank(identifiers, relevant),
        "map_at_k": average_precision_at_k(identifiers, relevant, k),
        "ndcg_at_k": ndcg_at_k(identifiers, relevant, k),
        "duplicate_chunk_rate": duplicate_chunk_rate(retrieved),
        "ineligible_retrieval_rate": ineligible_retrieval_rate(retrieved, ineligible),
        "provenance_completeness": provenance_completeness(retrieved),
    }


def page_citation_accuracy(results: list[dict],
                           relevant_pages: list[int] | None) -> float | None:
    """Fraction of results citing at least one expected page."""
    if not relevant_pages:
        return None
    if not results:
        return 0.0
    expected = set(relevant_pages)
    correct = 0
    for result in results:
        cited = set(result.get("page_numbers") or [
            reference.get("page_number")
            for reference in result.get("page_references") or []
        ])
        if cited & expected:
            correct += 1
    return correct / len(results)


def provenance_correctness(results: list[dict]) -> float:
    """Every result must carry a chunk id, document id and real page refs."""
    if not results:
        return 0.0
    correct = 0
    for result in results:
        references = result.get("page_references") or []
        complete = (
            bool(result.get("chunk_id"))
            and bool(result.get("document_id"))
            and bool(references)
            and all(
                isinstance(reference, dict)
                and reference.get("page_id")
                and isinstance(reference.get("page_number"), int)
                for reference in references
            )
        )
        correct += 1 if complete else 0
    return correct / len(results)


def evaluate_query(runner: Callable[[str, dict], list[dict]],
                   item: dict, k: int) -> dict:
    results = runner(item["query"], item.get("filters") or {})
    ranked = [result["chunk_id"] for result in results]
    relevant = item.get("relevant_chunk_ids") or []
    return {
        "id": item.get("id"),
        "query": item["query"],
        "k": k,
        "returned": len(results),
        "relevant": len(set(relevant)),
        "recall_at_k": recall_at_k(ranked, relevant, k),
        "precision_at_k": precision_at_k(ranked, relevant, k),
        "mrr": reciprocal_rank(ranked, relevant),
        "ndcg_at_k": ndcg_at_k(ranked, relevant, k),
        "page_citation_accuracy": page_citation_accuracy(
            results, item.get("relevant_page_numbers")
        ),
        "provenance_correctness": provenance_correctness(results),
    }


def _mean(values: list[float]) -> float | None:
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 4) if values else None


def evaluate_system(runner: Callable[[str, dict], list[dict]],
                    dataset: dict, k: int = 5) -> dict:
    per_query = [
        evaluate_query(runner, item, k) for item in dataset.get("queries") or []
    ]
    return {
        "dataset": dataset.get("name"),
        "dataset_size": len(per_query),
        "k": k,
        "aggregate": {
            metric: _mean([item[metric] for item in per_query])
            for metric in (
                "recall_at_k", "precision_at_k", "mrr", "ndcg_at_k",
                "page_citation_accuracy", "provenance_correctness",
            )
        },
        "queries": per_query,
        "notes": (
            "Metrics are only as representative as the curated dataset. "
            "A small set has high variance; report its size and curation method."
        ),
    }


def _live_runner(system: str, k: int):
    project_root = Path(__file__).resolve().parents[1]
    for path in (str(project_root), str(project_root / "backend")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from app.database.connection import SessionLocal
    from app.services import rag_retrieval_service

    overrides = {
        "keyword": {"vector_k": 0},
        "vector": {"keyword_k": 0},
        "hybrid": {},
    }[system]

    def runner(query: str, filters: dict) -> list[dict]:
        session = SessionLocal()
        try:
            request_filters = rag_retrieval_service.RetrievalFilters(**filters)
            response = rag_retrieval_service.retrieve(
                session, query, filters=request_filters, top_k=k, **overrides,
            )
            return response["results"]
        finally:
            session.close()

    return runner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument(
        "--systems", default="keyword,vector,hybrid",
        help="Comma-separated subset of keyword,vector,hybrid",
    )
    args = parser.parse_args(argv)
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    systems = [name.strip() for name in args.systems.split(",") if name.strip()]
    output = {
        "dataset_file": str(args.dataset),
        "systems": {
            system: evaluate_system(_live_runner(system, args.k), dataset, args.k)
            for system in systems
        },
    }
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
