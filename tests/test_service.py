"""Phase 4 tests: request lifecycle, state machine, retry, restart recovery,
persistence and schema compatibility.

These tests never call a live model. Investigations are driven by lightweight
investigator doubles that return genuine :class:`InvestigationResult` objects —
the *success* double builds a real, authoritative Decision Receipt through the
unchanged policy/receipt machinery (``policies.build_receipt`` over the real
snapshot), so persistence and re-verification exercise the production path.
"""

from __future__ import annotations

import sqlite3

import pytest

from veylattice import approvals, audit, policies
from veylattice.agent import FailureReason, InvestigationFailure, InvestigationResult
from veylattice.models import RequestState, VerificationStatus, Workflow
from veylattice.repository import (
    INVESTIGATION_ABANDONED,
    INVESTIGATION_FAILED,
    INVESTIGATION_RUNNING,
    INVESTIGATION_SUCCEEDED,
    FixtureRepository,
    IncompatibleDatabaseError,
    connect,
    current_run,
    get_investigation,
    insert_investigation,
    open_database,
    set_request_state,
)
from veylattice.service import (
    InvalidStateTransition,
    InvestigationInProgressError,
    InvestigationService,
    ServiceError,
)

FINANCE_CASE = "FIN-001"
IT_CASE = "IT-001"


# --------------------------------------------------------------------------- #
# Investigator doubles
# --------------------------------------------------------------------------- #


class SuccessInvestigator:
    """Returns a genuine, authoritative receipt for a request (no live model)."""

    def __init__(self, repo: FixtureRepository, *, model: str = "test-model") -> None:
        self._repo = repo
        self._model = model
        self.calls: list[tuple[str, str]] = []

    def investigate(self, request_id: str, *, run_id: str) -> InvestigationResult:
        self.calls.append((request_id, run_id))
        request = self._repo.get_request(request_id)
        # Build the receipt from ledger-replayed evidence — exactly as the real
        # agent does from its observed retrieval ledger — so the persisted receipt
        # matches what approval reconstructs canonically from the snapshot.
        evidence = approvals.canonical_evidence(self._repo, request)
        evaluation = policies.evaluate(request, evidence, self._repo.catalogue)
        outcome = evaluation.allowed_outcome
        receipt = policies.build_receipt(
            request,
            evidence,
            self._repo,
            run_id=run_id,
            proposed_action=outcome,
            summary="Summary for review.",
            communication_draft="Draft for human review.",
        )
        assert receipt.verification_status is VerificationStatus.VERIFIED
        return InvestigationResult(
            request_id=request_id,
            run_id=run_id,
            workflow=request.workflow,
            succeeded=True,
            model=self._model,
            receipt=receipt,
            recommendation={"outcome": outcome.value, "proposed_action": outcome.value},
            failure=None,
            trace=(),
            model_attempts=1,
            tool_invocations=5,
            usage={"input_tokens": 100, "output_tokens": 20},
            estimated_cost_usd=0.0001,
            estimated_input_tokens_peak=120,
            elapsed_s=0.01,
        )


class FailInvestigator:
    """Returns an honest failure result."""

    def __init__(
        self,
        *,
        reason: FailureReason = FailureReason.NO_RECOMMENDATION,
        message: str = "no recommendation",
    ) -> None:
        self._reason = reason
        self._message = message
        self.calls: list[tuple[str, str]] = []

    def investigate(self, request_id: str, *, run_id: str) -> InvestigationResult:
        self.calls.append((request_id, run_id))
        request_workflow = Workflow.FINANCE if request_id.startswith("FIN") else Workflow.IT
        return InvestigationResult(
            request_id=request_id,
            run_id=run_id,
            workflow=request_workflow,
            succeeded=False,
            model="test-model",
            receipt=None,
            recommendation=None,
            failure=InvestigationFailure(reason=self._reason, message=self._message),
            trace=(),
            model_attempts=1,
            tool_invocations=1,
            usage={},
            estimated_cost_usd=None,
            estimated_input_tokens_peak=10,
            elapsed_s=0.01,
        )


class ScriptedInvestigator:
    """Plays success/fail doubles in sequence to drive retry scenarios."""

    def __init__(self, steps: list) -> None:
        self._steps = list(steps)
        self._i = 0

    def investigate(self, request_id: str, *, run_id: str) -> InvestigationResult:
        step = self._steps[self._i]
        self._i += 1
        return step.investigate(request_id, run_id=run_id)


class RaisingInvestigator:
    def investigate(self, request_id: str, *, run_id: str) -> InvestigationResult:
        raise RuntimeError("boom")


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


def make_service(repo: FixtureRepository, investigator, *, db=":memory:", **kwargs):
    conn = open_database(db)
    return InvestigationService(conn, repo, investigator, **kwargs)


def _event_types(events) -> list[str]:
    return [e.event_type for e in events]


# --------------------------------------------------------------------------- #
# Successful lifecycle
# --------------------------------------------------------------------------- #


def test_success_transitions_new_to_awaiting_review(repo: FixtureRepository) -> None:
    svc = make_service(repo, SuccessInvestigator(repo))
    assert svc.request_state(FINANCE_CASE) is RequestState.NEW

    result = svc.start_investigation(FINANCE_CASE)

    assert result.succeeded
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW
    run = current_run(svc.connection, FINANCE_CASE)
    assert run["status"] == INVESTIGATION_SUCCEEDED
    assert run["receipt_json"] is not None
    assert run["fixture_version"] == repo.fixture_version
    receipt = svc.get_receipt(FINANCE_CASE)
    assert receipt is not None
    assert receipt.verification_status is VerificationStatus.VERIFIED
    types = _event_types(svc.audit_trail(request_id=FINANCE_CASE))
    assert types == [
        audit.EVENT_INVESTIGATION_STARTED,
        audit.EVENT_INVESTIGATION_SUCCEEDED,
    ]


def test_failure_transitions_to_failed(repo: FixtureRepository) -> None:
    svc = make_service(repo, FailInvestigator())
    result = svc.start_investigation(IT_CASE)

    assert not result.succeeded
    assert svc.request_state(IT_CASE) is RequestState.FAILED
    run = get_investigation(svc.connection, result.run_id)
    assert run["status"] == INVESTIGATION_FAILED
    assert run["receipt_json"] is None
    assert svc.get_receipt(IT_CASE) is None
    types = _event_types(svc.audit_trail(request_id=IT_CASE))
    assert types == [
        audit.EVENT_INVESTIGATION_STARTED,
        audit.EVENT_INVESTIGATION_FAILED,
    ]


# --------------------------------------------------------------------------- #
# Retry (FAILED -> INVESTIGATING with a new run)
# --------------------------------------------------------------------------- #


def test_retry_after_failure_creates_new_run(repo: FixtureRepository) -> None:
    svc = make_service(repo, ScriptedInvestigator([FailInvestigator(), SuccessInvestigator(repo)]))
    first = svc.start_investigation(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.FAILED

    second = svc.start_investigation(FINANCE_CASE)  # retry
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW
    assert second.run_id != first.run_id
    # Both runs are persisted; the failed one is not overwritten.
    assert get_investigation(svc.connection, first.run_id)["status"] == INVESTIGATION_FAILED
    assert get_investigation(svc.connection, second.run_id)["status"] == INVESTIGATION_SUCCEEDED
    assert current_run(svc.connection, FINANCE_CASE)["run_id"] == second.run_id


# --------------------------------------------------------------------------- #
# Invalid state transitions
# --------------------------------------------------------------------------- #


def test_cannot_investigate_while_awaiting_review(repo: FixtureRepository) -> None:
    svc = make_service(repo, SuccessInvestigator(repo))
    svc.start_investigation(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW
    with pytest.raises(InvalidStateTransition):
        svc.start_investigation(FINANCE_CASE)
    # State and run are unchanged.
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


def test_cannot_investigate_resolved(repo: FixtureRepository) -> None:
    svc = make_service(repo, SuccessInvestigator(repo))
    svc.start_investigation(FINANCE_CASE)
    svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.RESOLVED
    with pytest.raises(InvalidStateTransition):
        svc.start_investigation(FINANCE_CASE)


def test_start_unknown_request_raises(repo: FixtureRepository) -> None:
    svc = make_service(repo, SuccessInvestigator(repo))
    with pytest.raises(ServiceError):
        svc.start_investigation("NOPE-999")


# --------------------------------------------------------------------------- #
# One investigation at a time
# --------------------------------------------------------------------------- #


def test_one_investigation_at_a_time(repo: FixtureRepository) -> None:
    # Build a service without recovery, then plant a running investigation to
    # represent one already in flight.
    svc = make_service(repo, SuccessInvestigator(repo), recover=False)
    conn = svc.connection
    from veylattice.repository import transaction

    with transaction(conn):
        insert_investigation(
            conn,
            run_id="run-busy",
            request_id=IT_CASE,
            status=INVESTIGATION_RUNNING,
            started_at="2026-01-01T00:00:00+00:00",
        )
        set_request_state(conn, IT_CASE, RequestState.INVESTIGATING.value)

    with pytest.raises(InvestigationInProgressError):
        svc.start_investigation(FINANCE_CASE)
    # The blocked request is untouched.
    assert svc.request_state(FINANCE_CASE) is RequestState.NEW


# --------------------------------------------------------------------------- #
# Restart recovery
# --------------------------------------------------------------------------- #


def test_recovery_marks_running_run_abandoned_and_failed(repo: FixtureRepository) -> None:
    svc = make_service(repo, SuccessInvestigator(repo), recover=False)
    conn = svc.connection
    from veylattice.repository import transaction

    with transaction(conn):
        insert_investigation(
            conn,
            run_id="run-crashed",
            request_id=FINANCE_CASE,
            status=INVESTIGATION_RUNNING,
            started_at="2026-01-01T00:00:00+00:00",
        )
        set_request_state(conn, FINANCE_CASE, RequestState.INVESTIGATING.value)

    report = svc.recover()

    assert report.abandoned_runs == ("run-crashed",)
    assert get_investigation(conn, "run-crashed")["status"] == INVESTIGATION_ABANDONED
    assert svc.request_state(FINANCE_CASE) is RequestState.FAILED
    assert audit.EVENT_INVESTIGATION_ABANDONED in _event_types(
        svc.audit_trail(request_id=FINANCE_CASE)
    )
    # After recovery the request can be retried.
    svc._investigator = SuccessInvestigator(repo)
    result = svc.start_investigation(FINANCE_CASE)
    assert result.succeeded


def test_unexpected_investigator_error_records_failure(repo: FixtureRepository) -> None:
    svc = make_service(repo, RaisingInvestigator())
    with pytest.raises(RuntimeError):
        svc.start_investigation(IT_CASE)
    # The run is not left dangling as "running"; it is recorded as failed.
    assert svc.request_state(IT_CASE) is RequestState.FAILED
    runs = svc.connection.execute(
        "SELECT status FROM investigations WHERE request_id = ?", (IT_CASE,)
    ).fetchall()
    assert [r["status"] for r in runs] == [INVESTIGATION_FAILED]


# --------------------------------------------------------------------------- #
# Persistence across reopening
# --------------------------------------------------------------------------- #


def test_persistence_across_reopen(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "veylattice.db"
    svc = make_service(repo, SuccessInvestigator(repo), db=db)
    svc.start_investigation(IT_CASE)
    approval = svc.approve(IT_CASE)
    svc.connection.close()

    # Reopen a fresh service on the same database file.
    reopened = make_service(repo, SuccessInvestigator(repo), db=db)
    assert reopened.request_state(IT_CASE) is RequestState.RESOLVED
    decision = reopened.decision_for(IT_CASE)
    assert decision["decision"] == "approved"
    action = reopened.connection.execute(
        "SELECT * FROM simulated_actions WHERE run_id = ?", (approval.run_id,)
    ).fetchone()
    assert action is not None
    # Audit history survived and remains ordered.
    types = _event_types(reopened.audit_trail(request_id=IT_CASE))
    assert types == [
        audit.EVENT_INVESTIGATION_STARTED,
        audit.EVENT_INVESTIGATION_SUCCEEDED,
        audit.EVENT_DECISION_APPROVED,
        audit.EVENT_ACTION_SIMULATED,
    ]
    reopened.connection.close()


# --------------------------------------------------------------------------- #
# Schema compatibility — fail safely, never delete data
# --------------------------------------------------------------------------- #


def test_incompatible_database_fails_safely(tmp_path) -> None:
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    # A legacy/foreign "requests" table missing required columns.
    conn.execute("CREATE TABLE requests (request_id TEXT PRIMARY KEY, note TEXT)")
    conn.execute("INSERT INTO requests VALUES ('OLD-1', 'keep me')")
    conn.commit()
    conn.close()

    with pytest.raises(IncompatibleDatabaseError):
        open_database(db)

    # The pre-existing data is untouched (nothing deleted).
    check = connect(db)
    try:
        assert (
            check.execute("SELECT note FROM requests WHERE request_id='OLD-1'").fetchone()[0]
            == "keep me"
        )
    finally:
        check.close()
