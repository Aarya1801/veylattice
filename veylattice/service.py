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
from .agent import FailureReason, InvestigationResult
from .models import DecisionReceipt, DecisionState, FinanceEvidence, ItEvidence, RequestState
from .repository import (
    INVESTIGATION_ABANDONED,
    INVESTIGATION_FAILED,
    INVESTIGATION_RUNNING,
    INVESTIGATION_SUCCEEDED,
    FixtureRepository,
    RepositoryError,
    authoritative_scope,
    compare_and_set_request_state,
    current_run,
    finish_investigation_cas,
    get_request_row,
    insert_investigation,
    running_investigations,
    seed_requests,
    set_request_state,
    transaction,
    verify_schema,
)

# The documented run provenance recorded per investigation. A run started before
# provenance was persisted (legacy) reports as UNKNOWN_MODE — never guessed.
UNKNOWN_MODE = "unknown"

# Only bounded, safe failure classifications are persisted — never raw exception
# or provider text (which could carry credentials, paths or response content).
SAFE_FAILURE_REASONS: frozenset[str] = frozenset(
    {reason.value for reason in FailureReason}
    | {"unexpected_error", "receipt_integrity", "unknown"}
)

# A running investigation younger than this lease is treated as genuinely active
# and is never reclaimed by recovery; an older one is an orphan from a crashed
# run. The lease comfortably exceeds the agent's 120s deadline so a live run is
# never abandoned. This is the minimal cross-process ownership mechanism suitable
# for a single-user local app (a server would use durable leases/locks).
RECOVERY_LEASE_SECONDS = 300.0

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


class StaleFinalisationError(ServiceError):
    """An investigation's run was recovered/abandoned before it could be
    finalised, so its (otherwise successful) result was discarded rather than
    resurrecting the abandoned run."""


class CaseIntegrityError(ServiceError):
    """``create_case`` refused: snapshot-version mismatch, an invalid immutable
    request, or a primary-key collision with a row whose immutable fields differ.
    A PK conflict is never treated as success on its own (finding 7)."""


class CaseRoutingError(ServiceError):
    """A request could not be routed to its authoritative service (fail closed)."""


@dataclass(frozen=True)
class CaseCreation:
    """Result of :meth:`InvestigationService.create_case`."""

    request_id: str
    created: bool  # False: the identical row already existed (idempotent)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _iso_elapsed(start_iso: str, now_iso: str) -> float | None:
    """Seconds between two ISO-8601 timestamps, or ``None`` if either is
    unparseable (treated by recovery as an orphan)."""
    try:
        start = datetime.fromisoformat(start_iso)
        now = datetime.fromisoformat(now_iso)
    except (ValueError, TypeError):
        return None
    return (now - start).total_seconds()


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
        recovery_lease_seconds: float = RECOVERY_LEASE_SECONDS,
        seed: bool = True,
        recover: bool = True,
        mode: str = UNKNOWN_MODE,
    ) -> None:
        self._conn = conn
        self._repo = repository
        self._investigator = investigator
        self._now = now
        # Immutable run provenance (sample/replay/live) stamped on each run's
        # started audit event, so persisted receipts/execution are later rendered
        # by the run's own mode, not the app's current mode (H2).
        self._mode = mode
        self._run_id_factory = run_id_factory
        self._recovery_lease = recovery_lease_seconds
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
        """The *original* persisted receipt of the current completed run, if any,
        exactly as stored (not trusted as verified — approval always re-verifies).
        Use :meth:`final_receipt` for the decision-aware projection."""
        run = current_run(self._conn, request_id)
        if run is None or run["receipt_json"] is None:
            return None
        return DecisionReceipt.model_validate_json(run["receipt_json"])

    def final_receipt(self, request_id: str) -> DecisionReceipt | None:
        """A decision-aware projection of the current run's receipt.

        Reflects the authoritative persisted decision state (``RESOLVED`` /
        ``REJECTED`` / ``PENDING_REVIEW``) and the associated audit event IDs,
        projected onto a *copy* of the original receipt. The stored receipt (and
        its digest) is never mutated, so its integrity re-verification at approval
        is preserved. Reconstructed purely from the decision and audit records, so
        it survives a database reopening.
        """
        run = current_run(self._conn, request_id)
        if run is None or run["receipt_json"] is None:
            return None
        receipt = DecisionReceipt.model_validate_json(run["receipt_json"])
        decision = approvals.decision_for_run(self._conn, run["run_id"])
        events = audit.read_events(self._conn, run_id=run["run_id"])
        audit_ids = tuple(
            event.id
            for event in events
            if event.event_type
            in (
                audit.EVENT_DECISION_APPROVED,
                audit.EVENT_DECISION_REJECTED,
                audit.EVENT_ACTION_SIMULATED,
            )
        )
        if decision is None:
            decision_state = DecisionState.PENDING_REVIEW
        elif decision["decision"] == approvals.DECISION_APPROVED:
            decision_state = DecisionState.RESOLVED
        else:
            decision_state = DecisionState.REJECTED
        return receipt.model_copy(
            update={"decision_state": decision_state, "audit_event_ids": audit_ids}
        )

    def audit_trail(
        self, *, request_id: str | None = None, run_id: str | None = None
    ) -> tuple[audit.AuditEvent, ...]:
        return audit.read_events(self._conn, request_id=request_id, run_id=run_id)

    def decision_for(self, request_id: str):
        run = current_run(self._conn, request_id)
        if run is None:
            return None
        return approvals.decision_for_run(self._conn, run["run_id"])

    # -- narrow read accessors for the UI (M3) ----------------------------- #
    # The UI renders only through these; it never touches the repository or the
    # policy engine directly, keeping rendering separate from data/policy ops.

    def list_requests(self):
        """The immutable business requests (read-only, for inbox rendering)."""
        return self._repo.list_requests()

    def get_request(self, request_id: str):
        """One business request by id (raises for an unknown id)."""
        return self._repo.get_request(request_id)

    def case_evidence(self, request_id: str) -> FinanceEvidence | ItEvidence | None:
        """Scoped typed evidence for *display only* (immutable, deterministic).

        Returns ``None`` if the scoped evidence cannot be loaded; never raises
        into the UI. Does not touch the agent, the model or any mutable state.
        """
        try:
            return self._repo.collect_case_evidence(request_id)
        except (RepositoryError, ValueError):
            return None

    def run_provenance(self, run_id: str) -> str:
        """The immutable run mode (sample/replay/live) recorded at start.

        Read from the run's ``investigation_started`` audit event. A run started
        before provenance was persisted (legacy) returns :data:`UNKNOWN_MODE` —
        provenance is never invented (H2).
        """
        for event in audit.read_events(self._conn, run_id=run_id):
            if event.event_type == audit.EVENT_INVESTIGATION_STARTED:
                detail = event.detail_data() or {}
                mode = detail.get("mode")
                return mode if isinstance(mode, str) and mode else UNKNOWN_MODE
        return UNKNOWN_MODE

    def verify_current_receipt(self, request_id: str) -> bool:
        """Re-verify the current run's persisted receipt *now*, for display (M1).

        Reuses the exact authoritative mechanism approval uses
        (:func:`approvals.verify_persisted_receipt` + the independent digest):
        binding, tamper-evident digest recheck, and domain re-verification against
        canonically reconstructed evidence. Returns ``True`` only when all pass, so
        the UI never labels a tampered or unverifiable receipt "Verified". This is
        read-only and does not weaken or replace the approval-time re-verification.
        """
        run = current_run(self._conn, request_id)
        if run is None or run["receipt_json"] is None:
            return False
        try:
            request = self._repo.get_request(request_id)
            receipt = DecisionReceipt.model_validate_json(run["receipt_json"])
            approvals.verify_persisted_receipt(
                self._repo,
                request,
                receipt,
                expected_run_id=run["run_id"],
                receipt_json=run["receipt_json"],
                stored_digest=approvals.stored_receipt_digest(self._conn, run["run_id"]),
            )
        except Exception:
            # Any failure (verification, binding, digest, parse) means "not
            # verified" for display purposes; never surfaced as verified.
            return False
        return True

    # -- idempotent case creation (v1.2, 5.5D) ----------------------------- #

    def create_case(self, request_id: str, *, expected_snapshot_version: str) -> CaseCreation:
        """Idempotently insert the bound repository's immutable ``NEW`` request row.

        Operates only on this service's **already-bound** authoritative repository
        (no snapshot is passed in). Before inserting it verifies the repository's
        snapshot version equals ``expected_snapshot_version`` and that the
        repository's request is the immutable ``NEW`` definition with its exact
        authoritative scope. Persistence is ``INSERT OR IGNORE``; on a primary-key
        conflict the existing row is read and must match the immutable
        ``workflow``/``subject``/``department`` exactly — otherwise this is a
        collision (:class:`CaseIntegrityError`), never success. An existing row is
        never modified, so a progressed or terminal case is never reset or reopened.
        No lifecycle, investigation, finalisation or approval rule is bypassed: the
        row starts in ``NEW`` and every later transition goes through the unchanged
        methods below. (The discovery-side binding/snapshot equality is enforced by
        the discovery service, which owns the cross-DB protocol.)
        """
        if self._repo.fixture_version != expected_snapshot_version:
            raise CaseIntegrityError(
                f"bound snapshot version does not equal the expected version for {request_id!r}"
            )
        try:
            request = self._repo.get_request(request_id)
        except RepositoryError as exc:
            raise CaseIntegrityError(
                f"request {request_id!r} is not part of the bound snapshot"
            ) from exc
        if (
            request.request_id != request_id
            or request.state is not RequestState.NEW
            or request.allowed_references != authoritative_scope(request)
        ):
            raise CaseIntegrityError(f"request {request_id!r} is not a valid immutable NEW case")
        created = seed_requests(self._conn, (request,)) == 1
        if not created:
            row = get_request_row(self._conn, request_id)
            if (
                row is None
                or row["workflow"] != request.workflow.value
                or row["subject"] != request.subject
                or row["department"] != request.department
            ):
                raise CaseIntegrityError(
                    f"request id {request_id!r} collides with an existing, different row"
                )
        return CaseCreation(request_id=request_id, created=created)

    # -- restart recovery -------------------------------------------------- #

    def recover(self) -> RecoveryReport:
        """Reclaim orphaned investigations without abandoning genuinely active ones.

        A ``running`` investigation is reclaimed (marked ``abandoned`` and its
        request returned to ``FAILED``) only if its lease has expired — i.e. it is
        older than ``recovery_lease_seconds`` — so a run that is still in progress
        (younger than the lease) is preserved. Both the status change and the
        request-state change are compare-and-set, so recovery never clobbers a run
        that finalised concurrently or a request whose state has since changed.
        """
        now_iso = self._now()
        abandoned: list[str] = []
        with transaction(self._conn):
            for run in running_investigations(self._conn):
                run_id = run["run_id"]
                request_id = run["request_id"]
                elapsed = _iso_elapsed(run["started_at"], now_iso)
                if elapsed is not None and elapsed <= self._recovery_lease:
                    continue  # still within its lease: a genuinely active run
                # Compare-and-set: only abandon if it is STILL running.
                if not finish_investigation_cas(
                    self._conn,
                    run_id=run_id,
                    expected_status=INVESTIGATION_RUNNING,
                    new_status=INVESTIGATION_ABANDONED,
                    finished_at=now_iso,
                ):
                    continue  # finalised under us; leave it
                compare_and_set_request_state(
                    self._conn,
                    request_id,
                    RequestState.INVESTIGATING.value,
                    RequestState.FAILED.value,
                )
                audit.record_event(
                    self._conn,
                    request_id=request_id,
                    run_id=run_id,
                    event_type=audit.EVENT_INVESTIGATION_ABANDONED,
                    detail={"reason": "run lease expired; reclaimed as orphaned"},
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
                detail={"run_id": run_id, "mode": self._mode},
            )

        # Phase 2: run the model loop with NO database lock held. The Investigator
        # always returns a typed result; an unexpected exception is still recorded
        # as a failure (safe reason only) so the run never remains stuck "running".
        try:
            result = self._investigator.investigate(request_id, run_id=run_id)
        except Exception:
            with transaction(self._conn):
                self._persist_failure(request_id, run_id, "unexpected_error")
            raise

        # Phase 3: persist the outcome atomically with compare-and-set finalisation.
        stale = False
        integrity_failed = False
        with transaction(self._conn):
            if result.succeeded and result.receipt is not None:
                receipt = result.receipt
                # P1-1: the receipt must bind to the actual persisted investigation.
                if receipt.run_id != run_id or receipt.request_id != request_id:
                    self._persist_failure(request_id, run_id, "receipt_integrity")
                    integrity_failed = True
                elif not self._persist_success(request_id, run_id, result):
                    stale = True  # the run was reclaimed before finalisation
            else:
                reason = result.failure.reason.value if result.failure else "unknown"
                self._persist_failure(request_id, run_id, reason)

        if integrity_failed:
            raise ServiceError(
                f"receipt for run {run_id} did not bind to the investigation; recorded as failed"
            )
        if stale:
            raise StaleFinalisationError(
                f"run {run_id} was abandoned before finalisation; success discarded"
            )
        return result

    def _persist_success(self, request_id: str, run_id: str, result: InvestigationResult) -> bool:
        """Compare-and-set a running investigation to succeeded. Returns ``False``
        (changing nothing) if the run was no longer running — so a stale/abandoned
        run can never be resurrected to success."""
        receipt = result.receipt
        assert receipt is not None
        receipt_json = receipt.model_dump_json()
        applied = finish_investigation_cas(
            self._conn,
            run_id=run_id,
            expected_status=INVESTIGATION_RUNNING,
            new_status=INVESTIGATION_SUCCEEDED,
            finished_at=self._now(),
            fixture_version=receipt.fixture_version,
            policy_version=receipt.policy_version,
            receipt_json=receipt_json,
        )
        if not applied:
            return False
        # Tie the request transition to this run: only AWAITING_REVIEW from
        # INVESTIGATING. If the request state changed under us, roll back.
        if not compare_and_set_request_state(
            self._conn,
            request_id,
            RequestState.INVESTIGATING.value,
            RequestState.AWAITING_REVIEW.value,
        ):
            raise StaleFinalisationError(
                f"request {request_id} state changed during finalisation of {run_id}"
            )
        # P1-1: persist a canonical receipt digest independently of the receipt
        # itself (in this success audit event), atomically with the receipt.
        audit.record_event(
            self._conn,
            request_id=request_id,
            run_id=run_id,
            event_type=audit.EVENT_INVESTIGATION_SUCCEEDED,
            detail={
                "outcome": receipt.allowed_outcome.value,
                "model": result.model,
                "elapsed_s": result.elapsed_s,
                "receipt_digest": approvals.receipt_digest(receipt_json),
            },
        )
        return True

    def _persist_failure(self, request_id: str, run_id: str, reason: str) -> None:
        """Compare-and-set a running investigation to failed, recording only a
        bounded, safe failure classification (never raw exception/provider text)."""
        safe_reason = reason if reason in SAFE_FAILURE_REASONS else "unknown"
        if not finish_investigation_cas(
            self._conn,
            run_id=run_id,
            expected_status=INVESTIGATION_RUNNING,
            new_status=INVESTIGATION_FAILED,
            finished_at=self._now(),
        ):
            return  # already terminal (e.g. reclaimed by recovery); nothing to do
        compare_and_set_request_state(
            self._conn,
            request_id,
            RequestState.INVESTIGATING.value,
            RequestState.FAILED.value,
        )
        audit.record_event(
            self._conn,
            request_id=request_id,
            run_id=run_id,
            event_type=audit.EVENT_INVESTIGATION_FAILED,
            detail={"reason": safe_reason},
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


class CaseRouter:
    """Thin case-service router (v1.2, ARCHITECTURE §4.6, finding 5).

    A main-DB ``requests`` row carries no snapshot kind or dataset version, so a
    generated case cannot be routed or re-verified by the fixture-bound service.
    The router sends each request to the service bound to its own authoritative
    snapshot **before** investigate / display / approve / reject:

    * a fixture request goes to the ``default`` (fixture-bound) service;
    * any other id goes to ``resolver`` — the discovery service, which reconstructs
      the immutable generated repository from the durable binding.

    It fails closed: an id the resolver cannot route, a resolver error, a resolved
    service on a different main database, or a resolved service whose snapshot does
    not hold the id all raise :class:`CaseRoutingError`. There is never a fallback to
    the fixture service. The services' own lifecycle, approval and audit code is
    reused unchanged.
    """

    def __init__(
        self,
        default: InvestigationService,
        *,
        resolver: Callable[[str], InvestigationService] | None = None,
    ) -> None:
        self._default = default
        self._fixture_ids = frozenset(r.request_id for r in default.list_requests())
        self._resolver = resolver

    @property
    def default(self) -> InvestigationService:
        return self._default

    def service_for(self, request_id: str) -> InvestigationService:
        if request_id in self._fixture_ids:
            return self._default
        if self._resolver is None:
            raise CaseRoutingError(f"no authoritative service can route {request_id!r}")
        try:
            service = self._resolver(request_id)
        except Exception as exc:
            raise CaseRoutingError(f"request {request_id!r} could not be routed") from exc
        if not isinstance(service, InvestigationService):
            raise CaseRoutingError(f"request {request_id!r} resolved to no service")
        if service.connection is not self._default.connection:
            raise CaseRoutingError(f"request {request_id!r} resolved to a foreign database")
        try:
            service.get_request(request_id)
        except RepositoryError as exc:
            raise CaseRoutingError(
                f"request {request_id!r} is not held by its resolved snapshot"
            ) from exc
        return service

    # -- routed operations (each re-resolves; nothing is cached) ------------ #

    def start_investigation(self, request_id: str) -> InvestigationResult:
        return self.service_for(request_id).start_investigation(request_id)

    def approve(self, request_id: str, **kwargs) -> approvals.ApprovalResult:
        return self.service_for(request_id).approve(request_id, **kwargs)

    def reject(self, request_id: str, **kwargs) -> approvals.RejectionResult:
        return self.service_for(request_id).reject(request_id, **kwargs)

    def get_request(self, request_id: str):
        return self.service_for(request_id).get_request(request_id)

    def request_state(self, request_id: str) -> RequestState:
        return self.service_for(request_id).request_state(request_id)

    def final_receipt(self, request_id: str) -> DecisionReceipt | None:
        return self.service_for(request_id).final_receipt(request_id)

    def verify_current_receipt(self, request_id: str) -> bool:
        return self.service_for(request_id).verify_current_receipt(request_id)

    def case_evidence(self, request_id: str) -> FinanceEvidence | ItEvidence | None:
        return self.service_for(request_id).case_evidence(request_id)
