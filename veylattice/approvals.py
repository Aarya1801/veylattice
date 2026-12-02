"""Human approval and rejection with atomic, idempotent decision recording.

The signature responsibilities of this module (docs/ARCHITECTURE.md
"Persistence and authority"):

* **Authoritative re-verification before approval.** The persisted Decision
  Receipt is re-verified from the trusted snapshot *every time* immediately
  before an approval. The stored ``verification_status`` is never trusted on its
  own; :func:`veylattice.policies.verify_receipt` recomputes the canonical
  evaluation, re-validates the retrieval ledger and compares the fixture/policy
  content hashes. A receipt that does not verify cannot be approved.
* **Permitted simulated action only.** The recorded action is the deterministic
  allowed outcome derived by trusted code — never model prose. "Execution" is a
  simulation: a row is written to ``simulated_actions``; nothing external happens.
* **Atomic decision + action + audit.** On approval the decision row, the
  simulated action row, the audit events and the request state change persist in
  one transaction, or none do.
* **Duplicate / concurrent prevention.** Only an ``AWAITING_REVIEW`` request with
  the current run may be decided; ``UNIQUE(run_id)`` on both ``decisions`` and
  ``simulated_actions`` is the hard backstop so retried or interleaved clicks can
  never produce a second decision or a second action.

A rejection records a decision and an audit event only — no simulated action.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from . import audit, policies
from .models import (
    DecisionReceipt,
    FinanceEvidence,
    ItEvidence,
    Outcome,
    RequestState,
    VerificationStatus,
    Workflow,
)
from .repository import (
    FixtureRepository,
    UnknownRequestError,
    current_run,
    get_request_row,
    set_request_state,
    transaction,
)

# Decision vocabulary (the ``decisions.decision`` column).
DECISION_APPROVED = "approved"
DECISION_REJECTED = "rejected"

# Human-readable descriptions of each permitted simulated action. The action
# *type* is always the canonical deterministic outcome; these strings only
# annotate the recorded simulation and carry no authority.
ACTION_DESCRIPTIONS: dict[Outcome, str] = {
    Outcome.MARK_READY_FOR_PROCESSING: "Simulated: invoice marked ready for processing.",
    Outcome.REQUEST_CLARIFICATION: "Simulated: clarification requested from the submitter.",
    Outcome.ESCALATE_DUPLICATE: "Simulated: escalated as a suspected duplicate payment.",
    Outcome.ESCALATE_FINANCE_REVIEW: "Simulated: escalated for manual finance review.",
    Outcome.ROUTE_TO_FULFILMENT: "Simulated: access request routed to fulfilment.",
    Outcome.REQUEST_LICENCE_REVIEW: "Simulated: licence availability review requested.",
    Outcome.REQUEST_MANAGER_APPROVAL: "Simulated: manager approval requested.",
    Outcome.ESCALATE_POLICY_EXCEPTION: "Simulated: escalated as a policy exception.",
}


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #


class ApprovalError(Exception):
    """Base class for approval/rejection failures."""


class InvalidDecisionState(ApprovalError):
    """The request is not awaiting review, so it cannot be approved or rejected."""


class StaleRunError(ApprovalError):
    """A decision was attempted against a run that is not the current one."""


class AlreadyDecidedError(ApprovalError):
    """A decision already exists for this run (duplicate/concurrent attempt)."""


class ReceiptVerificationError(ApprovalError):
    """The persisted receipt failed authoritative re-verification before approval."""


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ApprovalResult:
    request_id: str
    run_id: str
    decision: str
    outcome: Outcome
    decision_id: int
    action_id: int
    audit_event_ids: tuple[int, ...]


@dataclass(frozen=True)
class RejectionResult:
    request_id: str
    run_id: str
    decision: str
    reason: str
    decision_id: int
    audit_event_ids: tuple[int, ...]


# --------------------------------------------------------------------------- #
# Decision / action persistence primitives (own the two tables)
# --------------------------------------------------------------------------- #


def _insert_decision(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    request_id: str,
    decision: str,
    outcome: str | None,
    decided_at: str,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO decisions (run_id, request_id, decision, outcome, decided_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (run_id, request_id, decision, outcome, decided_at),
    )
    new_id = cursor.lastrowid
    assert new_id is not None
    return new_id


def _insert_simulated_action(
    conn: sqlite3.Connection,
    *,
    decision_id: int,
    run_id: str,
    action_type: str,
    payload: str,
    created_at: str,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO simulated_actions (decision_id, run_id, action_type, payload, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (decision_id, run_id, action_type, payload, created_at),
    )
    new_id = cursor.lastrowid
    assert new_id is not None
    return new_id


def decision_for_run(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM decisions WHERE run_id = ?", (run_id,)).fetchone()


def action_for_run(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM simulated_actions WHERE run_id = ?", (run_id,)).fetchone()


# --------------------------------------------------------------------------- #
# Receipt reconstruction + re-verification
# --------------------------------------------------------------------------- #


def reconstruct_evidence(
    repository: FixtureRepository,
    request,
    receipt: DecisionReceipt,
) -> FinanceEvidence | ItEvidence:
    """Rebuild the typed evidence that backs a persisted receipt.

    The receipt stores the observed retrieval ledger (``receipt.evidence``) but
    not the raw typed records. The typed records are recovered from the
    authoritative snapshot via the same scoped reads the agent used, and paired
    with the receipt's own ledger. :func:`policies.verify_receipt` then binds
    these records back to the snapshot and re-validates the ledger, so stale or
    tampered data (or a fixture/policy change) is caught during re-verification.
    """
    retrieval = receipt.evidence
    if request.workflow is Workflow.FINANCE:
        inputs = request.finance_inputs
        assert inputs is not None
        supplier = repository.get_entity(request.request_id, "supplier", inputs.supplier_ref)
        purchase_order = None
        if inputs.po_ref is not None:
            purchase_order = repository.get_entity(
                request.request_id, "purchase_order", inputs.po_ref
            )
        invoice_history = repository.get_related_records(request.request_id, "invoice_history")
        return FinanceEvidence(
            supplier=supplier,
            purchase_order=purchase_order,
            invoice_history=invoice_history,
            retrieval=retrieval,
        )
    inputs = request.it_inputs
    assert inputs is not None
    employee = repository.get_entity(request.request_id, "employee", inputs.employee_ref)
    software = repository.get_entity(request.request_id, "software", inputs.software_ref)
    approvals = repository.get_related_records(request.request_id, "manager_approval")
    licences = repository.get_related_records(request.request_id, "licence")
    licence = licences[0] if licences else None
    return ItEvidence(
        employee=employee,
        software=software,
        approvals=approvals,
        licence=licence,
        retrieval=retrieval,
    )


def verify_persisted_receipt(
    repository: FixtureRepository,
    request,
    receipt: DecisionReceipt,
) -> Outcome:
    """Authoritatively re-verify a persisted receipt; return the canonical action.

    Raises :class:`ReceiptVerificationError` unless the receipt verifies as
    ``VERIFIED`` against the current snapshot and its proposed action matches the
    recomputed allowed outcome.
    """
    evidence = reconstruct_evidence(repository, request, receipt)
    status = policies.verify_receipt(receipt, request, evidence, repository)
    if status is not VerificationStatus.VERIFIED:
        raise ReceiptVerificationError(
            f"receipt for {request.request_id} did not verify ({status.value})"
        )
    if receipt.proposed_action is None or receipt.proposed_action != receipt.allowed_outcome:
        raise ReceiptVerificationError(
            f"receipt for {request.request_id} has an inconsistent proposed action"
        )
    return receipt.allowed_outcome


def _load_pending(
    conn: sqlite3.Connection,
    request_id: str,
    run_id: str | None,
) -> tuple[sqlite3.Row, DecisionReceipt]:
    """Validate the request is awaiting review on the expected current run, and
    return (investigation row, parsed receipt). Must be called inside a
    transaction so the checks and the subsequent writes are atomic."""
    row = get_request_row(conn, request_id)
    if row is None:
        raise UnknownRequestError(request_id)
    state = RequestState(row["state"])
    if state is not RequestState.AWAITING_REVIEW:
        raise InvalidDecisionState(
            f"request {request_id} is {state.value}, not {RequestState.AWAITING_REVIEW.value}"
        )
    run = current_run(conn, request_id)
    if run is None:  # pragma: no cover - AWAITING_REVIEW implies a successful run
        raise InvalidDecisionState(f"request {request_id} has no completed investigation")
    if run_id is not None and run_id != run["run_id"]:
        raise StaleRunError(
            f"run {run_id!r} is not the current run for {request_id} ({run['run_id']!r})"
        )
    if decision_for_run(conn, run["run_id"]) is not None:
        raise AlreadyDecidedError(f"run {run['run_id']!r} already has a decision")
    receipt = DecisionReceipt.model_validate_json(run["receipt_json"])
    return run, receipt


# --------------------------------------------------------------------------- #
# Approve / reject
# --------------------------------------------------------------------------- #


def approve(
    conn: sqlite3.Connection,
    repository: FixtureRepository,
    request_id: str,
    *,
    now,
    run_id: str | None = None,
    actor: str = "reviewer",
) -> ApprovalResult:
    """Approve the pending receipt and record the canonical simulated action.

    Atomically: re-verifies the persisted receipt, records the decision, records
    the permitted simulated action, appends the audit events, and moves the
    request to ``RESOLVED``. Raises without any persisted change on an invalid
    state, a stale run, an existing decision, or a receipt that fails to verify.
    """
    request = repository.get_request(request_id)
    with transaction(conn):
        run, receipt = _load_pending(conn, request_id, run_id)
        run_key = run["run_id"]

        # Authoritative re-verification immediately before approval.
        outcome = verify_persisted_receipt(repository, request, receipt)

        decided_at = now()
        decision_id = _insert_decision(
            conn,
            run_id=run_key,
            request_id=request_id,
            decision=DECISION_APPROVED,
            outcome=outcome.value,
            decided_at=decided_at,
        )
        approved_event = audit.record_event(
            conn,
            request_id=request_id,
            run_id=run_key,
            event_type=audit.EVENT_DECISION_APPROVED,
            detail={"actor": actor, "outcome": outcome.value},
            created_at=decided_at,
        )

        # Permitted simulated action only — the canonical outcome, recorded, with
        # no external effect of any kind.
        payload = {
            "request_id": request_id,
            "run_id": run_key,
            "outcome": outcome.value,
            "description": ACTION_DESCRIPTIONS[outcome],
            "simulated": True,
        }
        action_id = _insert_simulated_action(
            conn,
            decision_id=decision_id,
            run_id=run_key,
            action_type=outcome.value,
            payload=json.dumps(payload, default=str, sort_keys=True),
            created_at=decided_at,
        )
        action_event = audit.record_event(
            conn,
            request_id=request_id,
            run_id=run_key,
            event_type=audit.EVENT_ACTION_SIMULATED,
            detail={"action_type": outcome.value, "action_id": action_id},
            created_at=decided_at,
        )

        set_request_state(conn, request_id, RequestState.RESOLVED.value)

    return ApprovalResult(
        request_id=request_id,
        run_id=run_key,
        decision=DECISION_APPROVED,
        outcome=outcome,
        decision_id=decision_id,
        action_id=action_id,
        audit_event_ids=(approved_event, action_event),
    )


def reject(
    conn: sqlite3.Connection,
    repository: FixtureRepository,
    request_id: str,
    *,
    now,
    reason: str = "",
    run_id: str | None = None,
    actor: str = "reviewer",
) -> RejectionResult:
    """Reject the pending recommendation: record the decision and an audit event
    only. No simulated action is ever produced by a rejection."""
    repository.get_request(request_id)
    with transaction(conn):
        run, receipt = _load_pending(conn, request_id, run_id)
        run_key = run["run_id"]
        proposed = receipt.proposed_action.value if receipt.proposed_action else None

        decided_at = now()
        decision_id = _insert_decision(
            conn,
            run_id=run_key,
            request_id=request_id,
            decision=DECISION_REJECTED,
            outcome=None,
            decided_at=decided_at,
        )
        rejected_event = audit.record_event(
            conn,
            request_id=request_id,
            run_id=run_key,
            event_type=audit.EVENT_DECISION_REJECTED,
            detail={"actor": actor, "reason": reason, "proposed_outcome": proposed},
            created_at=decided_at,
        )
        set_request_state(conn, request_id, RequestState.REJECTED.value)

    return RejectionResult(
        request_id=request_id,
        run_id=run_key,
        decision=DECISION_REJECTED,
        reason=reason,
        decision_id=decision_id,
        audit_event_ids=(rejected_event,),
    )
