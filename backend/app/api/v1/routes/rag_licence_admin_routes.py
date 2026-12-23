"""Admin APIs for licence-expiry monitoring.

Read endpoints require an authenticated account; running the monitor requires
the admin role. No caller-supplied actor identity is accepted.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.dependencies import admin_access, read_access
from app.database.connection import get_db
from app.models.user import User
from app.schemas.rag_review_schema import (
    LicenceMonitorListResponse,
    LicenceMonitorSummaryOut,
)
from app.services.auth_service import actor_for, record_admin_event
from app.services.licence_monitor_scheduler import (
    advisory_monitor_lock,
    release_monitor_lock,
    try_acquire_monitor_lock,
)
from app.services.rag_licence_monitor_service import (
    expiring_licences,
    expired_licences,
    last_monitor_run,
    run_licence_monitor,
)

router = APIRouter(prefix="/api/v1/rag/admin/licences", tags=["rag-licences"])


@router.get("/expiring", response_model=LicenceMonitorListResponse)
def get_expiring_licences(db: Session = Depends(get_db),
                          user: User = Depends(read_access)) -> LicenceMonitorListResponse:
    return LicenceMonitorListResponse(
        items=expiring_licences(db), last_run=last_monitor_run(db)
    )


@router.get("/expired", response_model=LicenceMonitorListResponse)
def get_expired_licences(db: Session = Depends(get_db),
                         user: User = Depends(read_access)) -> LicenceMonitorListResponse:
    return LicenceMonitorListResponse(
        items=expired_licences(db), last_run=last_monitor_run(db)
    )


@router.post("/run-monitor", response_model=LicenceMonitorSummaryOut)
def run_monitor(db: Session = Depends(get_db),
                user: User = Depends(admin_access)) -> LicenceMonitorSummaryOut:
    if not try_acquire_monitor_lock():
        record_admin_event(db, action="licence_monitor_skipped", actor=user,
                           reason="in-process monitor lock is held")
        db.commit()
        raise HTTPException(status_code=409, detail="Licence monitoring is already running")
    try:
        with advisory_monitor_lock(db.get_bind()) as acquired:
            if not acquired:
                record_admin_event(db, action="licence_monitor_skipped", actor=user,
                                   reason="advisory lock held by another worker")
                db.commit()
                raise HTTPException(
                    status_code=409,
                    detail="Licence monitoring is already running in another worker",
                )
            record_admin_event(db, action="licence_monitor_lock_acquired", actor=user,
                               reason="manual trigger")
            db.commit()
            summary = run_licence_monitor(db, actor=actor_for(user), trigger="manual")
    finally:
        release_monitor_lock()
    return LicenceMonitorSummaryOut(**summary)
