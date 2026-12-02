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

import hashlib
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
from .tools import RetrievalLedger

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


class ConcurrencyError(ApprovalError):
    """The database was busy/locked by a concurrent writer; the decision was
    rolled back and should be retried. A stable domain error, not a raw SQLite
    ``OperationalError``."""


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


def receipt_digest(receipt_json: str) -> str:
    """A canonical digest of a receipt's exact persisted JSON bytes.

    Used as *tamper evidence* (persisted independently of the receipt, in the
    success audit event). It is NOT a security boundary — an attacker able to
    rewrite the whole database could rewrite both the receipt and its recorded
    digest. It catches partial corruption of ``receipt_json`` and forces the
    authoritative domain re-verification to be the real gate.
    """
    return hashlib.sha256(receipt_json.encode("utf-8")).hexdigest()


def canonical_evidence(repository: FixtureRepository, request) -> FinanceEvidence | ItEvidence:
    """Reconstruct the one legitimate evidence set for a *complete* investigation.

    Every scoped retrieval is replayed against the authoritative snapshot through
    a fresh :class:`~veylattice.tools.RetrievalLedger`, reproducing the agent's
    observed ledger exactly — status, record id, ``source`` and ``detail`` and the
    canonical order. This is independent of the receipt's own stored evidence, so
    :func:`policies.verify_receipt` performs a genuine comparison (rejecting a
    receipt whose evidence or **source fields** were forged) rather than a
    tautological self-comparison. Any fixture/policy drift is additionally caught
    by ``verify_receipt``'s content-hash and snapshot-binding checks.
    """
    ledger = RetrievalLedger(request)
    rid = request.request_id
    if request.workflow is Workflow.FINANCE:
        fi = request.finance_inputs
        assert fi is not None
        ledger.record_entity(
            "supplier", fi.supplier_ref, repository.get_entity(rid, "supplier", fi.supplier_ref)
        )
        if fi.po_ref is not None:
            ledger.record_entity(
                "purchase_order",
                fi.po_ref,
                repository.get_entity(rid, "purchase_order", fi.po_ref),
            )
        ledger.record_related(
            "invoice_history", repository.get_related_records(rid, "invoice_history")
        )
    else:
        it = request.it_inputs
        assert it is not None
        ledger.record_entity(
            "employee", it.employee_ref, repository.get_entity(rid, "employee", it.employee_ref)
        )
        ledger.record_entity(
            "software", it.software_ref, repository.get_entity(rid, "software", it.software_ref)
        )
        ledger.record_related(
            "manager_approval", repository.get_related_records(rid, "manager_approval")
        )
        ledger.record_related("licence", repository.get_related_records(rid, "licence"))
    return ledger.build_evidence()


def stored_receipt_digest(conn: sqlite3.Connection, run_id: str) -> str | None:
    """The canonical digest recorded, independently of the receipt, in the run's
    success audit event (``None`` if absent/unparseable)."""
    row = conn.execute(
        "SELECT detail FROM audit_events WHERE run_id = ? AND event_type = ? "
        "ORDER BY id DESC LIMIT 1",
        (run_id, audit.EVENT_INVESTIGATION_SUCCEEDED),
    ).fetchone()
    if row is None or row["detail"] is None:
        return None
    try:
        data = json.loads(row["detail"])
    except (json.JSONDecodeError, TypeError):
        return None
    digest = data.get("receipt_digest") if isinstance(data, dict) else None
    return digest if isinstance(digest, str) else None


def verify_persisted_receipt(
    repository: FixtureRepository,
    request,
    receipt: DecisionReceipt,
    *,
    expected_run_id: str,
    receipt_json: str,
    stored_digest: str | None,
) -> Outcome:
    """Authoritatively re-verify a persisted receipt before approval; return the
    canonical action.

    Three independent checks, all of which must pass:

    1. **Binding** — the receipt's ``request_id`` and ``run_id`` must match the
       actual persisted investigation under review (rejects forged run IDs).
    2. **Digest recheck** — the receipt's JSON must still hash to the digest
       persisted independently at investigation success (tamper evidence).
    3. **Domain verification** — ``policies.verify_receipt`` must return
       ``VERIFIED`` against evidence reconstructed canonically from the snapshot
       (rejecting forged evidence/source fields), and the proposed action must
       equal the recomputed allowed outcome.
    """
    if receipt.request_id != request.request_id:
        raise ReceiptVerificationError(
            f"receipt request_id {receipt.request_id!r} does not match {request.request_id!r}"
        )
    if receipt.run_id != expected_run_id:
        raise ReceiptVerificationError(
            f"receipt run_id {receipt.run_id!r} does not match persisted run {expected_run_id!r}"
        )
    if stored_digest is None:
        raise ReceiptVerificationError("no persisted receipt digest to re-check")
    if receipt_digest(receipt_json) != stored_digest:
        raise ReceiptVerificationError("persisted receipt digest mismatch (receipt was altered)")

    evidence = canonical_evidence(repository, request)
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


# Expected UNIQUE-race constraints: a second decision or action for a run that
# already has one. These translate to :class:`AlreadyDecidedError`; any other
# integrity error is unrelated and must not be concealed.
_UNIQUE_RACE_CONSTRAINTS = ("decisions.run_id", "simulated_actions.run_id")


def _translate_db_error(exc: sqlite3.Error) -> Exception:
    """Map an expected uniqueness race or a busy/locked database to a stable
    domain error (after the transaction has already rolled back). Unrelated
    integrity failures are returned unchanged so they are never concealed."""
    message = str(exc)
    if isinstance(exc, sqlite3.IntegrityError):
        if any(constraint in message for constraint in _UNIQUE_RACE_CONSTRAINTS):
            return AlreadyDecidedError(
                "a decision already exists for this run (concurrent decision)"
            )
        return exc  # unrelated integrity failure — do not conceal
    if isinstance(exc, sqlite3.OperationalError) and ("locked" in message or "busy" in message):
        return ConcurrencyError("database was busy; the decision was rolled back — retry")
    return exc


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
    try:
        with transaction(conn):
            run, receipt = _load_pending(conn, request_id, run_id)
            run_key = run["run_id"]

            # Authoritative re-verification immediately before approval: binding,
            # independent digest recheck, and domain verification against evidence
            # reconstructed canonically from the snapshot.
            outcome = verify_persisted_receipt(
                repository,
                request,
                receipt,
                expected_run_id=run_key,
                receipt_json=run["receipt_json"],
                stored_digest=stored_receipt_digest(conn, run_key),
            )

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

            # Permitted simulated action only — the canonical outcome, recorded,
            # with no external effect of any kind.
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
    except sqlite3.Error as exc:  # rolled back by transaction(); translate races
        raise _translate_db_error(exc) from exc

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
    try:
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
    except sqlite3.Error as exc:  # rolled back by transaction(); translate races
        raise _translate_db_error(exc) from exc

    return RejectionResult(
        request_id=request_id,
        run_id=run_key,
        decision=DECISION_REJECTED,
        reason=reason,
        decision_id=decision_id,
        audit_event_ids=(rejected_event,),
    )
