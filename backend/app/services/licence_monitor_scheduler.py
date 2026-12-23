"""Licence-monitor scheduling with PostgreSQL advisory locking.

No external scheduler is introduced. A daemon thread runs in each Uvicorn
worker, but a PostgreSQL **session advisory lock** on a dedicated connection
guarantees only one execution across all workers. The lock is released
explicitly or automatically when its connection closes (worker crash), and a
local threading lock still guards the manual endpoint within one process.

Configuration:
    RAG_LICENCE_MONITOR_INTERVAL_SECONDS  (0 or unset = disabled, e.g. 86400)
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.services.auth_service import Actor, record_admin_event
from app.services.rag_licence_monitor_service import run_licence_monitor

logger = logging.getLogger(__name__)

# Arbitrary but stable application-wide key for pg_advisory_lock.
MONITOR_ADVISORY_LOCK_KEY = 728190345
_monitor_lock = threading.Lock()
_scheduler: "LicenceMonitorScheduler | None" = None


def try_acquire_monitor_lock() -> bool:
    return _monitor_lock.acquire(blocking=False)


def release_monitor_lock() -> None:
    if _monitor_lock.locked():
        _monitor_lock.release()


@contextmanager
def advisory_monitor_lock(connectable: Engine | Connection) -> Iterator[bool]:
    """Try a PostgreSQL session advisory lock on a dedicated connection.

    Yields True when acquired. The lock lives on that connection only, so it
    survives commits made by other sessions and is released by PostgreSQL if
    the connection dies.
    """
    engine = connectable.engine if isinstance(connectable, Connection) else connectable
    connection = engine.connect()
    acquired = False
    try:
        acquired = bool(connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"),
            {"key": MONITOR_ADVISORY_LOCK_KEY},
        ).scalar())
        yield acquired
    finally:
        try:
            if acquired:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": MONITOR_ADVISORY_LOCK_KEY},
                )
        except Exception:
            # Closing the connection releases the lock even if unlock fails.
            logger.exception("Advisory lock release failed; closing the connection")
        finally:
            connection.close()


class LicenceMonitorScheduler:
    def __init__(self, session_factory: sessionmaker, interval_seconds: int):
        self._session_factory = session_factory
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._interval <= 0 or self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="licence-monitor", daemon=True
        )
        self._thread.start()
        logger.info("Licence monitor scheduled every %s seconds", self._interval)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def run_once(self, trigger: str = "scheduled",
                 actor: Actor | None = None) -> dict | None:
        """Run at most one monitoring execution across all workers."""
        actor = actor or Actor(None, "system:licence-monitor", "system")
        with self._session_factory() as session:
            with advisory_monitor_lock(session.get_bind()) as acquired:
                if not acquired:
                    record_admin_event(
                        session, action="licence_monitor_skipped",
                        actor_user_id=actor.user_id, actor_email=actor.identifier,
                        actor_role=actor.role,
                        reason="another worker holds the advisory lock",
                    )
                    session.commit()
                    logger.warning(
                        "Licence monitor skipped: another worker holds the lock"
                    )
                    return None
                record_admin_event(
                    session, action="licence_monitor_lock_acquired",
                    actor_user_id=actor.user_id, actor_email=actor.identifier,
                    actor_role=actor.role, reason=f"trigger={trigger}",
                )
                session.commit()
                return run_licence_monitor(session, actor=actor, trigger=trigger)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.run_once("scheduled")
            except Exception:
                logger.exception("Scheduled licence monitor failed")


def configure_scheduler(session_factory: sessionmaker,
                        interval_seconds: int) -> LicenceMonitorScheduler:
    global _scheduler
    _scheduler = LicenceMonitorScheduler(session_factory, interval_seconds)
    return _scheduler


def get_scheduler() -> "LicenceMonitorScheduler | None":
    return _scheduler
