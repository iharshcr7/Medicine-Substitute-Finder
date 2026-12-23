"""Run and persist the deterministic RAG evaluation report.

Reports are file-based JSON. No database table was added, so the unresolved
development Alembic revision is never touched. Evaluation never modifies
document approval, licence or medicine state.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.user import User
from app.services.auth_service import record_admin_event

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REPORT_DIR = PROJECT_ROOT / "data" / "rag_evaluation_reports"
DEFAULT_DATASET = (
    PROJECT_ROOT / "evaluation" / "datasets" / "rag_evaluation_dataset.json"
)


def report_dir() -> Path:
    return Path(os.getenv("RAG_EVALUATION_REPORT_DIR", str(DEFAULT_REPORT_DIR)))


def dataset_path() -> Path:
    return Path(os.getenv("RAG_EVALUATION_DATASET", str(DEFAULT_DATASET)))


def _run_evaluation():
    for path in (str(PROJECT_ROOT), str(PROJECT_ROOT / "backend")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from evaluation.run_rag_evaluation import run_evaluation

    return run_evaluation


def save_report(report: dict) -> Path:
    directory = report_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"rag_evaluation_{stamp}.json"
    payload = json.dumps(report, indent=2)
    path.write_text(payload, encoding="utf-8")
    (directory / "latest.json").write_text(payload, encoding="utf-8")
    return path


def run_offline_evaluation(session: Session, *, actor: User, reason: str) -> dict:
    reason_text = str(reason or "").strip()
    if not reason_text:
        raise ValueError("reason is required")
    report = _run_evaluation()(
        suite="offline", dataset_path=dataset_path(), provider="scripted",
    )
    save_report(report)
    summary = report["summary"]
    record_admin_event(
        session, action="rag_evaluation_run", actor=actor, reason=reason_text,
        metadata={
            "status": summary["status"],
            "cases_total": summary["cases_total"],
            "cases_passed": summary["cases_passed"],
            "cases_failed": summary["cases_failed"],
            "cases_blocked": summary["cases_blocked"],
            "critical_safety_failures": summary["critical_safety_failures"],
            "provider": report["provider"]["mode"],
        },
    )
    session.commit()
    return report


def latest_report() -> dict | None:
    path = report_dir() / "latest.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def list_reports(limit: int = 20) -> list[dict]:
    directory = report_dir()
    if not directory.is_dir():
        return []
    items: list[dict] = []
    for path in sorted(directory.glob("rag_evaluation_*.json"), reverse=True)[:limit]:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        summary = report.get("summary") or {}
        items.append({
            "file": path.name,
            "generated_at": (report.get("application") or {}).get("generated_at"),
            "status": summary.get("status"),
            "cases_total": summary.get("cases_total"),
            "cases_failed": summary.get("cases_failed"),
            "provider": (report.get("provider") or {}).get("mode"),
        })
    return items
