"""Phase 4 tests: human approval/rejection, authoritative re-verification,
atomic decision+action+audit persistence, idempotency and rollback.

A genuine end-to-end test drives the real :class:`Investigator` with a scripted
offline transport double (no live model), then approves through the service, so
the full chain — agent → receipt → persistence → re-verification → simulated
action — is exercised. The remaining tests use the fast success double from
``test_service`` and manipulate the persisted state to probe failure paths.
"""

from __future__ import annotations

import json

import pytest
from test_service import FINANCE_CASE, IT_CASE, SuccessInvestigator, make_service

from veylattice import approvals, audit, policies
from veylattice.agent import Investigator, ModelResponse, ModelUsage, ToolUseBlock
from veylattice.approvals import (
    AlreadyDecidedError,
    InvalidDecisionState,
    ReceiptVerificationError,
    StaleRunError,
)
from veylattice.models import Outcome, RequestState, VerificationStatus, Workflow, outcomes_for
from veylattice.repository import FixtureRepository, current_run, open_database, transaction
from veylattice.service import InvestigationService


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


def _awaiting_service(repo: FixtureRepository, request_id: str = FINANCE_CASE):
    svc = make_service(repo, SuccessInvestigator(repo))
    svc.start_investigation(request_id)
    assert svc.request_state(request_id) is RequestState.AWAITING_REVIEW
    return svc


def _count(conn, table: str, run_id: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE run_id = ?", (run_id,)).fetchone()[0]


# --------------------------------------------------------------------------- #
# Approve
# --------------------------------------------------------------------------- #


def test_approve_records_decision_action_audit_and_resolves(repo: FixtureRepository) -> None:
    svc = _awaiting_service(repo)
    receipt = svc.get_receipt(FINANCE_CASE)

    result = svc.approve(FINANCE_CASE, actor="alice")

    assert svc.request_state(FINANCE_CASE) is RequestState.RESOLVED
    decision = svc.decision_for(FINANCE_CASE)
    assert decision["decision"] == "approved"
    assert decision["outcome"] == receipt.allowed_outcome.value

    # Exactly one simulated action, carrying the canonical outcome (not prose).
    action = svc.connection.execute(
        "SELECT * FROM simulated_actions WHERE run_id = ?", (result.run_id,)
    ).fetchone()
    assert action["action_type"] == receipt.allowed_outcome.value
    payload = json.loads(action["payload"])
    assert payload["simulated"] is True
    assert payload["outcome"] == receipt.allowed_outcome.value
    assert _count(svc.connection, "simulated_actions", result.run_id) == 1

    types = [e.event_type for e in svc.audit_trail(request_id=FINANCE_CASE)]
    assert types == [
        audit.EVENT_INVESTIGATION_STARTED,
        audit.EVENT_INVESTIGATION_SUCCEEDED,
        audit.EVENT_DECISION_APPROVED,
        audit.EVENT_ACTION_SIMULATED,
    ]


def test_reject_records_decision_and_event_but_no_action(repo: FixtureRepository) -> None:
    svc = _awaiting_service(repo)
    run_id = current_run(svc.connection, FINANCE_CASE)["run_id"]

    svc.reject(FINANCE_CASE, reason="not convinced", actor="bob")

    assert svc.request_state(FINANCE_CASE) is RequestState.REJECTED
    decision = svc.decision_for(FINANCE_CASE)
    assert decision["decision"] == "rejected"
    assert decision["outcome"] is None
    assert _count(svc.connection, "simulated_actions", run_id) == 0
    types = [e.event_type for e in svc.audit_trail(request_id=FINANCE_CASE)]
    assert audit.EVENT_DECISION_REJECTED in types
    assert audit.EVENT_ACTION_SIMULATED not in types


# --------------------------------------------------------------------------- #
# State / run guards
# --------------------------------------------------------------------------- #


def test_approve_requires_awaiting_review(repo: FixtureRepository) -> None:
    svc = make_service(repo, SuccessInvestigator(repo))
    # NEW request cannot be approved.
    with pytest.raises(InvalidDecisionState):
        svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.NEW


def test_reject_then_cannot_approve(repo: FixtureRepository) -> None:
    svc = _awaiting_service(repo)
    svc.reject(FINANCE_CASE, reason="no")
    with pytest.raises(InvalidDecisionState):
        svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.REJECTED


def test_stale_run_rejected(repo: FixtureRepository) -> None:
    svc = _awaiting_service(repo)
    with pytest.raises(StaleRunError):
        svc.approve(FINANCE_CASE, run_id="some-other-run")
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


# --------------------------------------------------------------------------- #
# Duplicate / concurrent prevention
# --------------------------------------------------------------------------- #


def test_duplicate_approve_refused_no_second_action(repo: FixtureRepository) -> None:
    svc = _awaiting_service(repo)
    first = svc.approve(FINANCE_CASE)
    with pytest.raises(InvalidDecisionState):
        svc.approve(FINANCE_CASE)
    # Still exactly one decision and one action.
    assert _count(svc.connection, "decisions", first.run_id) == 1
    assert _count(svc.connection, "simulated_actions", first.run_id) == 1


def test_preexisting_decision_blocks_approve(repo: FixtureRepository) -> None:
    """Simulates a decision that committed first (concurrent approval): the second
    attempt sees the existing decision and refuses, producing no action."""
    svc = _awaiting_service(repo)
    run_id = current_run(svc.connection, FINANCE_CASE)["run_id"]
    with transaction(svc.connection):
        approvals._insert_decision(
            svc.connection,
            run_id=run_id,
            request_id=FINANCE_CASE,
            decision="approved",
            outcome=Outcome.REQUEST_CLARIFICATION.value,
            decided_at="2026-01-01T00:00:00+00:00",
        )
    with pytest.raises(AlreadyDecidedError):
        svc.approve(FINANCE_CASE)
    assert _count(svc.connection, "simulated_actions", run_id) == 0
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


def test_unique_decision_per_run_is_the_db_backstop(repo: FixtureRepository) -> None:
    import sqlite3

    svc = _awaiting_service(repo)
    result = svc.approve(FINANCE_CASE)
    # A second decision row for the same run is rejected at the database level.
    with pytest.raises(sqlite3.IntegrityError), transaction(svc.connection):
        approvals._insert_decision(
            svc.connection,
            run_id=result.run_id,
            request_id=FINANCE_CASE,
            decision="rejected",
            outcome=None,
            decided_at="2026-01-02T00:00:00+00:00",
        )


# --------------------------------------------------------------------------- #
# Authoritative re-verification before approval
# --------------------------------------------------------------------------- #


def _tamper_receipt(svc: InvestigationService, request_id: str, **updates) -> None:
    run = current_run(svc.connection, request_id)
    receipt = policies.DecisionReceipt.model_validate_json(run["receipt_json"])
    tampered = receipt.model_copy(update=updates)
    with transaction(svc.connection):
        svc.connection.execute(
            "UPDATE investigations SET receipt_json = ? WHERE run_id = ?",
            (tampered.model_dump_json(), run["run_id"]),
        )


def test_tampered_outcome_receipt_refused(repo: FixtureRepository) -> None:
    svc = _awaiting_service(repo)
    receipt = svc.get_receipt(FINANCE_CASE)
    other = next(o for o in outcomes_for(Workflow.FINANCE) if o != receipt.allowed_outcome)
    _tamper_receipt(svc, FINANCE_CASE, allowed_outcome=other, proposed_action=other)

    run_id = current_run(svc.connection, FINANCE_CASE)["run_id"]
    with pytest.raises(ReceiptVerificationError):
        svc.approve(FINANCE_CASE)
    # No decision, no action, state preserved.
    assert svc.decision_for(FINANCE_CASE) is None
    assert _count(svc.connection, "simulated_actions", run_id) == 0
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


def test_tampered_fixture_hash_receipt_refused(repo: FixtureRepository) -> None:
    svc = _awaiting_service(repo)
    _tamper_receipt(svc, FINANCE_CASE, fixture_version="deadbeefdeadbeef")
    with pytest.raises(ReceiptVerificationError):
        svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


# --------------------------------------------------------------------------- #
# Transaction rollback / relational consistency
# --------------------------------------------------------------------------- #


def test_rollback_leaves_no_partial_decision(repo: FixtureRepository, monkeypatch) -> None:
    svc = _awaiting_service(repo)
    run_id = current_run(svc.connection, FINANCE_CASE)["run_id"]

    def boom(*args, **kwargs):
        raise RuntimeError("audit failure mid-transaction")

    # Fail AFTER the decision row is inserted but during audit recording.
    monkeypatch.setattr(audit, "record_event", boom)
    with pytest.raises(RuntimeError):
        svc.approve(FINANCE_CASE)

    # Everything rolled back: no decision, no action, state unchanged.
    assert _count(svc.connection, "decisions", run_id) == 0
    assert _count(svc.connection, "simulated_actions", run_id) == 0
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW

    # And after the transient failure clears, approval still works cleanly.
    monkeypatch.undo()
    svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.RESOLVED
    assert _count(svc.connection, "decisions", run_id) == 1


def test_all_eight_cases_approve_with_canonical_action(repo: FixtureRepository) -> None:
    for request_id in sorted(r.request_id for r in repo.list_requests()):
        svc = make_service(repo, SuccessInvestigator(repo))
        svc.start_investigation(request_id)
        receipt = svc.get_receipt(request_id)
        result = svc.approve(request_id)
        assert result.outcome is receipt.allowed_outcome
        action = svc.connection.execute(
            "SELECT action_type FROM simulated_actions WHERE run_id = ?", (result.run_id,)
        ).fetchone()
        assert action["action_type"] == receipt.allowed_outcome.value
        svc.connection.close()


# --------------------------------------------------------------------------- #
# Genuine end-to-end: real Investigator (offline transport) -> approve
# --------------------------------------------------------------------------- #


def _tool_use(name: str, inp: dict) -> ModelResponse:
    return ModelResponse(
        stop_reason="tool_use",
        content=(ToolUseBlock(id=f"tu_{name}_{id(inp)}", name=name, input=inp),),
        usage=ModelUsage(input_tokens=100, output_tokens=20),
    )


class _Reactive:
    """Minimal reactive model double that drives a genuine IT investigation."""

    def __init__(self, request) -> None:
        self._req = request

    def _done(self, messages) -> set:
        id_name: dict[str, tuple[str, dict]] = {}
        for m in messages:
            if m["role"] == "assistant":
                for b in m["content"]:
                    if b.get("type") == "tool_use":
                        id_name[b["id"]] = (b["name"], b.get("input", {}))
        sigs = set()
        for m in messages:
            if m["role"] != "user":
                continue
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result" and not b.get("is_error"):
                    info = id_name.get(b["tool_use_id"])
                    if not info:
                        continue
                    name, inp = info
                    sigs.add((name, inp.get("record_type")) if "record_type" in inp else (name,))
        return sigs

    def _validate_payload(self, messages):
        id_name: dict[str, str] = {}
        for m in messages:
            if m["role"] == "assistant":
                for b in m["content"]:
                    if b.get("type") == "tool_use":
                        id_name[b["id"]] = b["name"]
        payload = None
        for m in messages:
            if m["role"] != "user":
                continue
            for b in m["content"]:
                if (
                    isinstance(b, dict)
                    and b.get("type") == "tool_result"
                    and id_name.get(b["tool_use_id"]) == "validate_request"
                ):
                    data = json.loads(b["content"])
                    if "allowed_outcome" in data:
                        payload = data
        return payload

    def __call__(self, model_request) -> ModelResponse:
        sigs = self._done(model_request.messages)
        it = self._req.it_inputs
        if ("get_policy",) not in sigs:
            return _tool_use("get_policy", {})
        if ("get_entity", "employee") not in sigs:
            return _tool_use(
                "get_entity", {"record_type": "employee", "record_id": it.employee_ref}
            )
        if ("get_entity", "software") not in sigs:
            return _tool_use(
                "get_entity", {"record_type": "software", "record_id": it.software_ref}
            )
        if ("get_related_records", "manager_approval") not in sigs:
            return _tool_use("get_related_records", {"record_type": "manager_approval"})
        if ("get_related_records", "licence") not in sigs:
            return _tool_use("get_related_records", {"record_type": "licence"})
        payload = self._validate_payload(model_request.messages)
        if payload is None:
            return _tool_use("validate_request", {})
        outcome = payload["allowed_outcome"]
        findings = [
            {"check_id": c["check_id"], "evidence_refs": list(c["evidence_refs"])}
            for c in payload["checks"]
            if c["status"] in ("fail", "blocked")
        ]
        return _tool_use(
            "submit_recommendation",
            {
                "request_id": self._req.request_id,
                "outcome": outcome,
                "severity": "normal",
                "summary": "Outcome determined by policy from the retrieved evidence.",
                "findings": findings,
                "policy_references": [],
                "proposed_action": outcome,
                "communication_draft": "Draft message prepared for human review.",
            },
        )


class _CallableTransport:
    def __init__(self, responder) -> None:
        self._responder = responder

    def create_message(self, request, *, timeout_s):
        return self._responder(request)


def test_end_to_end_real_investigator_then_approve(repo: FixtureRepository) -> None:
    request = repo.get_request(IT_CASE)
    transport = _CallableTransport(_Reactive(request))
    investigator = Investigator(transport, repo)

    conn = open_database(":memory:")
    svc = InvestigationService(conn, repo, investigator)

    result = svc.start_investigation(IT_CASE)
    assert result.succeeded, result.failure
    assert result.receipt.verification_status is VerificationStatus.VERIFIED
    assert svc.request_state(IT_CASE) is RequestState.AWAITING_REVIEW

    approval = svc.approve(IT_CASE)
    assert svc.request_state(IT_CASE) is RequestState.RESOLVED
    assert approval.outcome is Outcome.ROUTE_TO_FULFILMENT
    action = conn.execute(
        "SELECT action_type FROM simulated_actions WHERE run_id = ?", (approval.run_id,)
    ).fetchone()
    assert action["action_type"] == Outcome.ROUTE_TO_FULFILMENT.value
    conn.close()
