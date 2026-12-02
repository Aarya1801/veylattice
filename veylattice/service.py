"""Orchestration service: owns the request lifecycle and state transitions.

The UI (Phase 5) talks only to this service; it never touches the database,
the agent, or the policy engine directly. The service:

* seeds the request rows from the immutable fixtures (idempotently);
* recovers abandoned runs on startup (any investigation left ``running`` is
  marked abandoned and its request returned to ``FAILED``);
* enforces the legal request state machine and the one-investigation-at-a-time
  rule;
* runs one bounded investigation via the injected :class:`Investigator`,
  persisting success (``AWAITING_REVIEW`` + the Decision Receipt) or failure
  (``FAILED``) atomically; and
* delegates human approval/rejection to :mod:`veylattice.approvals`.

The legal transitions (docs/ARCHITECTURE.md "Persistence and authority"):

    NEW            -> INVESTIGATING
    INVESTIGATING  -> AWAITING_REVIEW | FAILED
    AWAITING_REVIEW-> RESOLVED | REJECTED
    FAILED         -> INVESTIGATING          (retry, with a new run)
    RESOLVED/REJECTED are terminal (no reopen).
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from . import approvals, audit
from .agent import InvestigationResult
from .models import DecisionReceipt, RequestState
from .repository import (
    INVESTIGATION_ABANDONED,
    INVESTIGATION_FAILED,
    INVESTIGATION_RUNNING,
    INVESTIGATION_SUCCEEDED,
    FixtureRepository,
    current_run,
    finish_investigation,
    get_request_row,
    insert_investigation,
    running_investigations,
    seed_requests,
    set_request_state,
    transaction,
    verify_schema,
)

# The legal request state machine. A transition not listed here is rejected.
LEGAL_TRANSITIONS: dict[RequestState, frozenset[RequestState]] = {
    RequestState.NEW: frozenset({RequestState.INVESTIGATING}),
    RequestState.INVESTIGATING: frozenset({RequestState.AWAITING_REVIEW, RequestState.FAILED}),
    RequestState.AWAITING_REVIEW: frozenset({RequestState.RESOLVED, RequestState.REJECTED}),
    RequestState.FAILED: frozenset({RequestState.INVESTIGATING}),
    RequestState.RESOLVED: frozenset(),
    RequestState.REJECTED: frozenset(),
}


def is_legal_transition(src: RequestState, dst: RequestState) -> bool:
    return dst in LEGAL_TRANSITIONS.get(src, frozenset())


class ServiceError(Exception):
    """Base class for orchestration errors."""


class InvalidStateTransition(ServiceError):
    """An operation was requested from a state that does not permit it."""


class InvestigationInProgressError(ServiceError):
    """A new investigation was requested while one is already running."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class RecoveryReport:
    abandoned_runs: tuple[str, ...]


class InvestigationService:
    """Owns the lifecycle of requests, investigations and human decisions."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        repository: FixtureRepository,
        investigator,
        *,
        now: Callable[[], str] = _utc_now,
        run_id_factory: Callable[[], str] = lambda: uuid.uuid4().hex,
        seed: bool = True,
        recover: bool = True,
    ) -> None:
        self._conn = conn
        self._repo = repository
        self._investigator = investigator
        self._now = now
        self._run_id_factory = run_id_factory
        # Fail safely on an incompatible database before any writes.
        verify_schema(conn)
        if seed:
            seed_requests(conn, repository.list_requests())
        if recover:
            self.recover()

    # -- read accessors ---------------------------------------------------- #

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    @property
    def repository(self) -> FixtureRepository:
        return self._repo

    def request_state(self, request_id: str) -> RequestState:
        row = get_request_row(self._conn, request_id)
        if row is None:
            raise ServiceError(f"request {request_id!r} is not persisted")
        return RequestState(row["state"])

    def get_receipt(self, request_id: str) -> DecisionReceipt | None:
        """The receipt of the current completed run, if any (parsed, not trusted
        as verified — approval always re-verifies)."""
        run = current_run(self._conn, request_id)
        if run is None or run["receipt_json"] is None:
            return None
        return DecisionReceipt.model_validate_json(run["receipt_json"])

    def audit_trail(
        self, *, request_id: str | None = None, run_id: str | None = None
    ) -> tuple[audit.AuditEvent, ...]:
        return audit.read_events(self._conn, request_id=request_id, run_id=run_id)

    def decision_for(self, request_id: str):
        run = current_run(self._conn, request_id)
        if run is None:
            return None
        return approvals.decision_for_run(self._conn, run["run_id"])

    # -- restart recovery -------------------------------------------------- #

    def recover(self) -> RecoveryReport:
        """Mark any investigation left ``running`` (e.g. after a crash) as
        abandoned and return its request to ``FAILED`` so it can be retried."""
        abandoned: list[str] = []
        with transaction(self._conn):
            for run in running_investigations(self._conn):
                run_id = run["run_id"]
                request_id = run["request_id"]
                finish_investigation(
                    self._conn,
                    run_id=run_id,
                    status=INVESTIGATION_ABANDONED,
                    finished_at=self._now(),
                )
                row = get_request_row(self._conn, request_id)
                if row is not None and RequestState(row["state"]) is RequestState.INVESTIGATING:
                    set_request_state(self._conn, request_id, RequestState.FAILED.value)
                audit.record_event(
                    self._conn,
                    request_id=request_id,
                    run_id=run_id,
                    event_type=audit.EVENT_INVESTIGATION_ABANDONED,
                    detail={"reason": "run was still in progress at startup"},
                )
                abandoned.append(run_id)
        return RecoveryReport(abandoned_runs=tuple(abandoned))

    # -- investigation lifecycle ------------------------------------------- #

    def start_investigation(self, request_id: str) -> InvestigationResult:
        """Run one bounded investigation for a ``NEW`` or ``FAILED`` request.

        ``FAILED -> INVESTIGATING`` is the controlled retry path (a *new* run is
        always created). Enforces one investigation at a time across the app.
        Persists the honest outcome: success moves the request to
        ``AWAITING_REVIEW`` and stores the verified receipt; any failure moves it
        to ``FAILED`` and records the typed reason. The outcome is never
        fabricated — a failed investigation is persisted as a failure.
        """
        run_id = self._run_id_factory()

        # Phase 1: open the run atomically (state guard + one-at-a-time guard).
        with transaction(self._conn):
            row = get_request_row(self._conn, request_id)
            if row is None:
                raise ServiceError(f"request {request_id!r} is not persisted")
            state = RequestState(row["state"])
            if not is_legal_transition(state, RequestState.INVESTIGATING):
                raise InvalidStateTransition(
                    f"cannot investigate {request_id} from state {state.value}"
                )
            if running_investigations(self._conn):
                raise InvestigationInProgressError("another investigation is already in progress")
            insert_investigation(
                self._conn,
                run_id=run_id,
                request_id=request_id,
                status=INVESTIGATION_RUNNING,
                started_at=self._now(),
            )
            set_request_state(self._conn, request_id, RequestState.INVESTIGATING.value)
            audit.record_event(
                self._conn,
                request_id=request_id,
                run_id=run_id,
                event_type=audit.EVENT_INVESTIGATION_STARTED,
                detail={"run_id": run_id},
            )

        # Phase 2: run the model loop with NO database lock held. The Investigator
        # always returns a typed result; an unexpected exception is still recorded
        # as a failure so the run never remains stuck "running".
        try:
            result = self._investigator.investigate(request_id, run_id=run_id)
        except Exception as exc:
            with transaction(self._conn):
                self._persist_failure(request_id, run_id, "unexpected_error", str(exc))
            raise

        # Phase 3: persist the outcome atomically.
        with transaction(self._conn):
            if result.succeeded and result.receipt is not None:
                self._persist_success(request_id, run_id, result)
            else:
                reason = result.failure.reason.value if result.failure else "unknown"
                message = result.failure.message if result.failure else "no result"
                self._persist_failure(request_id, run_id, reason, message)
        return result

    def _persist_success(self, request_id: str, run_id: str, result: InvestigationResult) -> None:
        receipt = result.receipt
        assert receipt is not None
        finish_investigation(
            self._conn,
            run_id=run_id,
            status=INVESTIGATION_SUCCEEDED,
            finished_at=self._now(),
            fixture_version=receipt.fixture_version,
            policy_version=receipt.policy_version,
            receipt_json=receipt.model_dump_json(),
        )
        set_request_state(self._conn, request_id, RequestState.AWAITING_REVIEW.value)
        audit.record_event(
            self._conn,
            request_id=request_id,
            run_id=run_id,
            event_type=audit.EVENT_INVESTIGATION_SUCCEEDED,
            detail={
                "outcome": receipt.allowed_outcome.value,
                "model": result.model,
                "elapsed_s": result.elapsed_s,
            },
        )

    def _persist_failure(self, request_id: str, run_id: str, reason: str, message: str) -> None:
        finish_investigation(
            self._conn,
            run_id=run_id,
            status=INVESTIGATION_FAILED,
            finished_at=self._now(),
        )
        row = get_request_row(self._conn, request_id)
        if row is not None and RequestState(row["state"]) is RequestState.INVESTIGATING:
            set_request_state(self._conn, request_id, RequestState.FAILED.value)
        audit.record_event(
            self._conn,
            request_id=request_id,
            run_id=run_id,
            event_type=audit.EVENT_INVESTIGATION_FAILED,
            detail={"reason": reason, "message": message},
        )

    # -- human decisions (delegated) --------------------------------------- #

    def approve(
        self, request_id: str, *, run_id: str | None = None, actor: str = "reviewer"
    ) -> approvals.ApprovalResult:
        return approvals.approve(
            self._conn,
            self._repo,
            request_id,
            now=self._now,
            run_id=run_id,
            actor=actor,
        )

    def reject(
        self,
        request_id: str,
        *,
        run_id: str | None = None,
        reason: str = "",
        actor: str = "reviewer",
    ) -> approvals.RejectionResult:
        return approvals.reject(
            self._conn,
            self._repo,
            request_id,
            now=self._now,
            run_id=run_id,
            reason=reason,
            actor=actor,
        )
