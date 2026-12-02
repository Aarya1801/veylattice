"""Append-only audit event recording and retrieval (Phase 4).

Every state change — an investigation starting, succeeding, failing or being
recovered as abandoned, and every human decision and simulated action — appends
one immutable row to ``audit_events`` through the application. The table is
written only by inserts here; nothing updates or deletes a prior event. This is
a *local* audit trail recorded by app code, not a tamper-proof ledger (see
docs/ARCHITECTURE.md "Persistence and authority").

These helpers execute SQL against a supplied connection but never commit; the
caller composes them inside a single :func:`~veylattice.repository.transaction`
so a decision and its audit events persist atomically or not at all.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

# Audit event type vocabulary (the ``audit_events.event_type`` column).
EVENT_INVESTIGATION_STARTED = "investigation_started"
EVENT_INVESTIGATION_SUCCEEDED = "investigation_succeeded"
EVENT_INVESTIGATION_FAILED = "investigation_failed"
EVENT_INVESTIGATION_ABANDONED = "investigation_abandoned"
EVENT_DECISION_APPROVED = "decision_approved"
EVENT_DECISION_REJECTED = "decision_rejected"
EVENT_ACTION_SIMULATED = "action_simulated"


@dataclass(frozen=True)
class AuditEvent:
    """One immutable audit trail entry, read back in insertion order."""

    id: int
    run_id: str | None
    request_id: str
    event_type: str
    detail: str | None
    created_at: str

    def detail_data(self) -> dict | None:
        """The structured ``detail`` payload, or ``None`` when absent/non-JSON."""
        if self.detail is None:
            return None
        try:
            parsed = json.loads(self.detail)
        except (json.JSONDecodeError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def record_event(
    conn: sqlite3.Connection,
    *,
    request_id: str,
    event_type: str,
    run_id: str | None = None,
    detail: Mapping[str, object] | None = None,
    created_at: str | None = None,
) -> int:
    """Append one audit event and return its new autoincrement id.

    ``detail`` is stored as a compact JSON object (never free model prose passed
    as instructions — only structured facts the app controls). Does not commit.
    """
    payload = None if detail is None else json.dumps(dict(detail), default=str)
    cursor = conn.execute(
        """
        INSERT INTO audit_events (run_id, request_id, event_type, detail, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (run_id, request_id, event_type, payload, created_at or _utc_now()),
    )
    new_id = cursor.lastrowid
    assert new_id is not None  # AUTOINCREMENT always yields an id on insert
    return new_id


def read_events(
    conn: sqlite3.Connection,
    *,
    request_id: str | None = None,
    run_id: str | None = None,
) -> tuple[AuditEvent, ...]:
    """Return audit events (optionally filtered by case and/or run) in order.

    Ordering is by the autoincrement ``id`` — i.e. the order events were
    appended — so the trail reads as a stable chronological history.
    """
    clauses: list[str] = []
    params: list[object] = []
    if request_id is not None:
        clauses.append("request_id = ?")
        params.append(request_id)
    if run_id is not None:
        clauses.append("run_id = ?")
        params.append(run_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(f"SELECT * FROM audit_events{where} ORDER BY id ASC", params).fetchall()
    return tuple(
        AuditEvent(
            id=row["id"],
            run_id=row["run_id"],
            request_id=row["request_id"],
            event_type=row["event_type"],
            detail=row["detail"],
            created_at=row["created_at"],
        )
        for row in rows
    )
