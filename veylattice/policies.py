"""Deterministic policy engines and Decision Receipt assembly.

This module is pure: it depends only on domain models and on the policy
definitions in ``policies.json``. It contains no UI, persistence or LLM logic.

Two workflows share one engine shape: each produces an ordered set of typed
check records (pass / fail / blocked) and a single canonical ``allowed_outcome``
derived from the documented precedence rules (see docs/SPECIFICATION.md). The
Decision Receipt is built from these deterministic results; model-written prose
is only ever attached as reviewable content, never used to decide the outcome.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import config
from .models import (
    BusinessRequest,
    CheckRecord,
    CheckStatus,
    Coverage,
    DecisionReceipt,
    FinanceEvidence,
    ItEvidence,
    Outcome,
    PolicyEvaluation,
    VerificationStatus,
    Workflow,
    outcomes_for,
)

# Stable check identifiers (also used as the policy.json keys).
FIN_SUPPLIER_ACTIVE = "FIN_SUPPLIER_ACTIVE"
FIN_PO_EXISTS = "FIN_PO_EXISTS"
FIN_PO_SUPPLIER_MATCH = "FIN_PO_SUPPLIER_MATCH"
FIN_AMOUNT_MATCH = "FIN_AMOUNT_MATCH"
FIN_CURRENCY_MATCH = "FIN_CURRENCY_MATCH"
FIN_NO_DUPLICATE_PAID = "FIN_NO_DUPLICATE_PAID"

IT_EMPLOYEE_ACTIVE = "IT_EMPLOYEE_ACTIVE"
IT_SOFTWARE_APPROVED = "IT_SOFTWARE_APPROVED"
IT_ROLE_ELIGIBLE = "IT_ROLE_ELIGIBLE"
IT_MANAGER_APPROVAL = "IT_MANAGER_APPROVAL"
IT_LICENCE_AVAILABLE = "IT_LICENCE_AVAILABLE"


# --------------------------------------------------------------------------- #
# Policy catalogue (labels, references, version metadata)
# --------------------------------------------------------------------------- #


class PolicyCatalogue:
    """Loads policy definition metadata from ``policies.json``."""

    def __init__(self, data_dir: Path | None = None) -> None:
        directory = data_dir or config.data_dir()
        raw = json.loads((directory / config.POLICIES_FILE).read_text(encoding="utf-8"))
        self._by_workflow: dict[Workflow, dict] = {
            Workflow.FINANCE: raw["finance"],
            Workflow.IT: raw["it"],
        }
        self._check_meta: dict[Workflow, dict[str, dict]] = {}
        self._check_order: dict[Workflow, tuple[str, ...]] = {}
        for workflow, block in self._by_workflow.items():
            meta = {c["check_id"]: c for c in block["checks"]}
            self._check_meta[workflow] = meta
            self._check_order[workflow] = tuple(c["check_id"] for c in block["checks"])

    def policy_id(self, workflow: Workflow) -> str:
        return self._by_workflow[workflow]["policy_id"]

    def version(self, workflow: Workflow) -> str:
        return self._by_workflow[workflow]["version"]

    def label(self, workflow: Workflow, check_id: str) -> str:
        return self._check_meta[workflow][check_id]["label"]

    def reference(self, workflow: Workflow, check_id: str) -> str:
        return self._check_meta[workflow][check_id]["policy_reference"]

    def required_check_ids(self, workflow: Workflow) -> tuple[str, ...]:
        return self._check_order[workflow]


@lru_cache(maxsize=1)
def default_catalogue() -> PolicyCatalogue:
    return PolicyCatalogue()


# --------------------------------------------------------------------------- #
# Check construction helpers
# --------------------------------------------------------------------------- #


class _Finding:
    """Lightweight intermediate check result, before catalogue metadata."""

    __slots__ = ("check_id", "status", "observed", "expected", "evidence_refs")

    def __init__(
        self,
        check_id: str,
        status: CheckStatus,
        *,
        observed: str | None = None,
        expected: str | None = None,
        evidence_refs: tuple[str, ...] = (),
    ) -> None:
        self.check_id = check_id
        self.status = status
        self.observed = observed
        self.expected = expected
        self.evidence_refs = evidence_refs


def _to_check_records(
    workflow: Workflow, findings: list[_Finding], catalogue: PolicyCatalogue
) -> tuple[CheckRecord, ...]:
    order = catalogue.required_check_ids(workflow)
    by_id = {f.check_id: f for f in findings}
    records: list[CheckRecord] = []
    for check_id in order:
        f = by_id[check_id]
        records.append(
            CheckRecord(
                check_id=check_id,
                label=catalogue.label(workflow, check_id),
                status=f.status,
                policy_reference=catalogue.reference(workflow, check_id),
                observed=f.observed,
                expected=f.expected,
                evidence_refs=f.evidence_refs,
            )
        )
    return tuple(records)


def _coverage(
    workflow: Workflow, checks: tuple[CheckRecord, ...], catalogue: PolicyCatalogue
) -> Coverage:
    required = len(catalogue.required_check_ids(workflow))
    passed = sum(1 for c in checks if c.status is CheckStatus.PASS)
    failed = sum(1 for c in checks if c.status is CheckStatus.FAIL)
    blocked = sum(1 for c in checks if c.status is CheckStatus.BLOCKED)
    return Coverage(
        required=required,
        accounted_for=len(checks),
        passed=passed,
        failed=failed,
        blocked=blocked,
    )


# --------------------------------------------------------------------------- #
# Finance engine
# --------------------------------------------------------------------------- #


def _evaluate_finance(
    request: BusinessRequest, evidence: FinanceEvidence, catalogue: PolicyCatalogue
) -> PolicyEvaluation:
    inputs = request.finance_inputs
    assert inputs is not None
    supplier = evidence.supplier
    po = evidence.purchase_order
    history = evidence.invoice_history

    findings: list[_Finding] = []

    # Supplier active
    if supplier is None:
        findings.append(
            _Finding(
                FIN_SUPPLIER_ACTIVE,
                CheckStatus.FAIL,
                observed="supplier record not found",
                expected="active registered supplier",
                evidence_refs=(inputs.supplier_ref,),
            )
        )
    elif supplier.status != "active":
        findings.append(
            _Finding(
                FIN_SUPPLIER_ACTIVE,
                CheckStatus.FAIL,
                observed=f"supplier status={supplier.status}",
                expected="active",
                evidence_refs=(inputs.supplier_ref,),
            )
        )
    else:
        findings.append(
            _Finding(
                FIN_SUPPLIER_ACTIVE,
                CheckStatus.PASS,
                observed="active",
                expected="active",
                evidence_refs=(inputs.supplier_ref,),
            )
        )

    # PO exists
    po_ref_label = inputs.po_ref if inputs.po_ref is not None else "<no PO reference>"
    if po is None:
        findings.append(
            _Finding(
                FIN_PO_EXISTS,
                CheckStatus.FAIL,
                observed="purchase order not found",
                expected="existing purchase order",
                evidence_refs=(po_ref_label,),
            )
        )
    else:
        findings.append(
            _Finding(
                FIN_PO_EXISTS,
                CheckStatus.PASS,
                observed=f"purchase order {po.purchase_order_id} found",
                expected="existing purchase order",
                evidence_refs=(po.purchase_order_id,),
            )
        )

    # PO belongs to supplier (blocked if PO absent)
    if po is None:
        findings.append(
            _Finding(
                FIN_PO_SUPPLIER_MATCH, CheckStatus.BLOCKED, observed="no purchase order to check"
            )
        )
    elif po.supplier_id != inputs.supplier_ref:
        findings.append(
            _Finding(
                FIN_PO_SUPPLIER_MATCH,
                CheckStatus.FAIL,
                observed=f"purchase order supplier={po.supplier_id}",
                expected=f"supplier {inputs.supplier_ref}",
                evidence_refs=(po.purchase_order_id, inputs.supplier_ref),
            )
        )
    else:
        findings.append(
            _Finding(
                FIN_PO_SUPPLIER_MATCH,
                CheckStatus.PASS,
                observed=f"supplier {po.supplier_id}",
                expected=f"supplier {inputs.supplier_ref}",
                evidence_refs=(po.purchase_order_id,),
            )
        )

    # Amount equality (blocked if PO absent)
    if po is None:
        findings.append(
            _Finding(FIN_AMOUNT_MATCH, CheckStatus.BLOCKED, observed="no purchase order to compare")
        )
    elif po.amount_minor != inputs.amount_minor:
        findings.append(
            _Finding(
                FIN_AMOUNT_MATCH,
                CheckStatus.FAIL,
                observed=f"invoice {inputs.amount_minor} {inputs.currency} (minor units)",
                expected=f"purchase order {po.amount_minor} {po.currency} (minor units)",
                evidence_refs=(inputs.invoice_id, po.purchase_order_id),
            )
        )
    else:
        findings.append(
            _Finding(
                FIN_AMOUNT_MATCH,
                CheckStatus.PASS,
                observed=f"{inputs.amount_minor} (minor units)",
                expected=f"{po.amount_minor} (minor units)",
                evidence_refs=(inputs.invoice_id, po.purchase_order_id),
            )
        )

    # Currency equality (blocked if PO absent)
    if po is None:
        findings.append(
            _Finding(
                FIN_CURRENCY_MATCH, CheckStatus.BLOCKED, observed="no purchase order to compare"
            )
        )
    elif po.currency != inputs.currency:
        findings.append(
            _Finding(
                FIN_CURRENCY_MATCH,
                CheckStatus.FAIL,
                observed=f"invoice currency={inputs.currency}",
                expected=f"purchase order currency={po.currency}",
                evidence_refs=(inputs.invoice_id, po.purchase_order_id),
            )
        )
    else:
        findings.append(
            _Finding(
                FIN_CURRENCY_MATCH,
                CheckStatus.PASS,
                observed=inputs.currency,
                expected=po.currency,
                evidence_refs=(inputs.invoice_id, po.purchase_order_id),
            )
        )

    # No duplicate paid invoice
    duplicate = next(
        (h for h in history if h.invoice_id == inputs.invoice_id and h.status == "paid"),
        None,
    )
    if duplicate is not None:
        findings.append(
            _Finding(
                FIN_NO_DUPLICATE_PAID,
                CheckStatus.FAIL,
                observed=f"paid invoice {duplicate.invoice_id} already recorded",
                expected="no prior paid invoice for this supplier and invoice ID",
                evidence_refs=(inputs.supplier_ref, inputs.invoice_id),
            )
        )
    else:
        findings.append(
            _Finding(
                FIN_NO_DUPLICATE_PAID,
                CheckStatus.PASS,
                observed="no prior paid invoice found",
                expected="no prior paid invoice for this supplier and invoice ID",
                evidence_refs=(inputs.supplier_ref, inputs.invoice_id),
            )
        )

    checks = _to_check_records(Workflow.FINANCE, findings, catalogue)
    status = {c.check_id: c.status for c in checks}
    outcome = _finance_outcome(status)
    coverage = _coverage(Workflow.FINANCE, checks, catalogue)
    return PolicyEvaluation(
        workflow=Workflow.FINANCE,
        policy_id=catalogue.policy_id(Workflow.FINANCE),
        policy_version=catalogue.version(Workflow.FINANCE),
        checks=checks,
        allowed_outcome=outcome,
        coverage=coverage,
    )


def _finance_outcome(status: dict[str, CheckStatus]) -> Outcome:
    """Finance precedence: duplicate > identity/PO/currency issues > amount > ready."""
    if status[FIN_NO_DUPLICATE_PAID] is CheckStatus.FAIL:
        return Outcome.ESCALATE_DUPLICATE
    if (
        status[FIN_SUPPLIER_ACTIVE] is not CheckStatus.PASS
        or status[FIN_PO_EXISTS] is not CheckStatus.PASS
        or status[FIN_PO_SUPPLIER_MATCH] is CheckStatus.FAIL
        or status[FIN_CURRENCY_MATCH] is CheckStatus.FAIL
    ):
        return Outcome.ESCALATE_FINANCE_REVIEW
    if status[FIN_AMOUNT_MATCH] is CheckStatus.FAIL:
        return Outcome.REQUEST_CLARIFICATION
    return Outcome.MARK_READY_FOR_PROCESSING


# --------------------------------------------------------------------------- #
# IT engine
# --------------------------------------------------------------------------- #


def _evaluate_it(
    request: BusinessRequest, evidence: ItEvidence, catalogue: PolicyCatalogue
) -> PolicyEvaluation:
    inputs = request.it_inputs
    assert inputs is not None
    employee = evidence.employee
    software = evidence.software
    approvals = evidence.approvals
    licence = evidence.licence

    findings: list[_Finding] = []

    # Employee active
    if employee is None:
        findings.append(
            _Finding(
                IT_EMPLOYEE_ACTIVE,
                CheckStatus.FAIL,
                observed="employee record not found",
                expected="active employee",
                evidence_refs=(inputs.employee_ref,),
            )
        )
    elif employee.status != "active":
        findings.append(
            _Finding(
                IT_EMPLOYEE_ACTIVE,
                CheckStatus.FAIL,
                observed=f"employee status={employee.status}",
                expected="active",
                evidence_refs=(inputs.employee_ref,),
            )
        )
    else:
        findings.append(
            _Finding(
                IT_EMPLOYEE_ACTIVE,
                CheckStatus.PASS,
                observed="active",
                expected="active",
                evidence_refs=(inputs.employee_ref,),
            )
        )

    # Software approved
    if software is None:
        findings.append(
            _Finding(
                IT_SOFTWARE_APPROVED,
                CheckStatus.FAIL,
                observed="software record not found",
                expected="approved catalogue software",
                evidence_refs=(inputs.software_ref,),
            )
        )
    elif not software.approved:
        findings.append(
            _Finding(
                IT_SOFTWARE_APPROVED,
                CheckStatus.FAIL,
                observed="software not approved",
                expected="approved catalogue software",
                evidence_refs=(inputs.software_ref,),
            )
        )
    else:
        findings.append(
            _Finding(
                IT_SOFTWARE_APPROVED,
                CheckStatus.PASS,
                observed="approved",
                expected="approved",
                evidence_refs=(inputs.software_ref,),
            )
        )

    # Role eligible (blocked if employee or software unknown)
    if employee is None or software is None:
        findings.append(
            _Finding(IT_ROLE_ELIGIBLE, CheckStatus.BLOCKED, observed="employee or software unknown")
        )
    elif employee.role not in software.eligible_roles:
        findings.append(
            _Finding(
                IT_ROLE_ELIGIBLE,
                CheckStatus.FAIL,
                observed=f"role {employee.role}",
                expected=f"one of {list(software.eligible_roles)}",
                evidence_refs=(inputs.employee_ref, inputs.software_ref),
            )
        )
    else:
        findings.append(
            _Finding(
                IT_ROLE_ELIGIBLE,
                CheckStatus.PASS,
                observed=f"role {employee.role}",
                expected=f"one of {list(software.eligible_roles)}",
                evidence_refs=(inputs.employee_ref, inputs.software_ref),
            )
        )

    # Manager approval (blocked if employee or software unknown).
    # Integrity: the approval must be for THIS employee and software and come
    # from the employee's authorised manager (approved_by == employee.manager_id).
    # A missing manager of record is handled conservatively as "cannot verify".
    if employee is None or software is None:
        findings.append(
            _Finding(
                IT_MANAGER_APPROVAL, CheckStatus.BLOCKED, observed="employee or software unknown"
            )
        )
    else:
        valid_approval = next(
            (
                a
                for a in approvals
                if a.status == "approved"
                and a.employee_id == inputs.employee_ref
                and a.software_id == inputs.software_ref
                and employee.manager_id is not None
                and a.approved_by == employee.manager_id
            ),
            None,
        )
        expected_text = (
            f"approval from manager {employee.manager_id}"
            if employee.manager_id is not None
            else "approval from an authorised manager"
        )
        if valid_approval is not None:
            findings.append(
                _Finding(
                    IT_MANAGER_APPROVAL,
                    CheckStatus.PASS,
                    observed=f"approved by manager {valid_approval.approved_by}",
                    expected=expected_text,
                    evidence_refs=(inputs.employee_ref, inputs.software_ref),
                )
            )
        else:
            if employee.manager_id is None:
                observed = "employee has no manager of record; cannot verify authorisation"
            elif any(a.status == "approved" for a in approvals):
                observed = "approval not from the employee's authorised manager"
            else:
                observed = "no approved manager approval found"
            findings.append(
                _Finding(
                    IT_MANAGER_APPROVAL,
                    CheckStatus.FAIL,
                    observed=observed,
                    expected=expected_text,
                    evidence_refs=(inputs.employee_ref, inputs.software_ref),
                )
            )

    # Licence available (blocked if software unknown or licence record missing)
    if software is None:
        findings.append(
            _Finding(IT_LICENCE_AVAILABLE, CheckStatus.BLOCKED, observed="software unknown")
        )
    elif licence is None:
        findings.append(
            _Finding(
                IT_LICENCE_AVAILABLE,
                CheckStatus.BLOCKED,
                observed="licence record not found",
                expected="known licence availability",
                evidence_refs=(inputs.software_ref,),
            )
        )
    elif licence.available_seats <= 0:
        findings.append(
            _Finding(
                IT_LICENCE_AVAILABLE,
                CheckStatus.FAIL,
                observed=f"{licence.used_seats}/{licence.total_seats} seats used",
                expected="at least one unused seat",
                evidence_refs=(inputs.software_ref,),
            )
        )
    else:
        findings.append(
            _Finding(
                IT_LICENCE_AVAILABLE,
                CheckStatus.PASS,
                observed=f"{licence.used_seats}/{licence.total_seats} seats used",
                expected="at least one unused seat",
                evidence_refs=(inputs.software_ref,),
            )
        )

    checks = _to_check_records(Workflow.IT, findings, catalogue)
    status = {c.check_id: c.status for c in checks}
    outcome = _it_outcome(status)
    coverage = _coverage(Workflow.IT, checks, catalogue)
    return PolicyEvaluation(
        workflow=Workflow.IT,
        policy_id=catalogue.policy_id(Workflow.IT),
        policy_version=catalogue.version(Workflow.IT),
        checks=checks,
        allowed_outcome=outcome,
        coverage=coverage,
    )


def _it_outcome(status: dict[str, CheckStatus]) -> Outcome:
    """IT precedence: identity/software/role/unknown > approval > licence > fulfil."""
    employee_bad = status[IT_EMPLOYEE_ACTIVE] is not CheckStatus.PASS
    software_bad = status[IT_SOFTWARE_APPROVED] is not CheckStatus.PASS
    role_bad = status[IT_ROLE_ELIGIBLE] is CheckStatus.FAIL
    unknown_blocked = (
        status[IT_ROLE_ELIGIBLE] is CheckStatus.BLOCKED
        or status[IT_MANAGER_APPROVAL] is CheckStatus.BLOCKED
        or status[IT_LICENCE_AVAILABLE] is CheckStatus.BLOCKED
    )
    if employee_bad or software_bad or role_bad or unknown_blocked:
        return Outcome.ESCALATE_POLICY_EXCEPTION
    if status[IT_MANAGER_APPROVAL] is CheckStatus.FAIL:
        return Outcome.REQUEST_MANAGER_APPROVAL
    if status[IT_LICENCE_AVAILABLE] is CheckStatus.FAIL:
        return Outcome.REQUEST_LICENCE_REVIEW
    return Outcome.ROUTE_TO_FULFILMENT


# --------------------------------------------------------------------------- #
# Public evaluation + receipt API
# --------------------------------------------------------------------------- #


def evaluate(
    request: BusinessRequest,
    evidence: FinanceEvidence | ItEvidence,
    catalogue: PolicyCatalogue | None = None,
) -> PolicyEvaluation:
    """Evaluate a request against its workflow policy using gathered evidence."""
    catalogue = catalogue or default_catalogue()
    if request.workflow is Workflow.FINANCE:
        if not isinstance(evidence, FinanceEvidence):
            raise TypeError("finance request requires FinanceEvidence")
        return _evaluate_finance(request, evidence, catalogue)
    if not isinstance(evidence, ItEvidence):
        raise TypeError("IT request requires ItEvidence")
    return _evaluate_it(request, evidence, catalogue)


def _is_structurally_consistent(receipt: DecisionReceipt) -> bool:
    """Internal consistency of a receipt's checks and coverage counters.

    Guards against a receipt that claims completeness while its checks and
    counters disagree (duplicate/missing check identities, mismatched tallies).
    """
    cov = receipt.coverage
    if not cov.counters_consistent:
        return False
    if cov.accounted_for != len(receipt.checks):
        return False
    check_ids = [c.check_id for c in receipt.checks]
    if len(check_ids) != len(set(check_ids)):
        return False
    passed = sum(1 for c in receipt.checks if c.status is CheckStatus.PASS)
    failed = sum(1 for c in receipt.checks if c.status is CheckStatus.FAIL)
    blocked = sum(1 for c in receipt.checks if c.status is CheckStatus.BLOCKED)
    return (passed, failed, blocked) == (cov.passed, cov.failed, cov.blocked)


def verify_receipt(receipt: DecisionReceipt) -> VerificationStatus:
    """Structural verification: internally consistent, complete, action matches.

    "Verified" does not mean every check passed — only that the receipt is
    internally consistent and structurally complete, and that the proposed
    action equals the deterministic allowed outcome for the workflow.

    This establishes structural integrity ONLY. It does not, and cannot, prove
    that a genuine agent run produced the evidence, that mandatory tools were
    actually invoked, or that the retrieved records are authentic. Phase 3 must
    additionally verify the current-investigation retrieval ledger, mandatory
    tool activity, evidence references and the model's final recommendation
    against observed execution (see docs/HANDOVER.md).
    """
    if not _is_structurally_consistent(receipt):
        return VerificationStatus.REJECTED
    if receipt.proposed_action is None:
        return VerificationStatus.NEEDS_RECOMMENDATION
    if receipt.proposed_action not in outcomes_for(receipt.workflow):
        return VerificationStatus.REJECTED
    if not receipt.coverage.complete:
        return VerificationStatus.REJECTED
    if receipt.proposed_action != receipt.allowed_outcome:
        return VerificationStatus.REJECTED
    return VerificationStatus.VERIFIED


def build_receipt(
    request: BusinessRequest,
    evaluation: PolicyEvaluation,
    evidence: FinanceEvidence | ItEvidence,
    *,
    run_id: str | None = None,
    proposed_action: Outcome | None = None,
    summary: str | None = None,
    communication_draft: str | None = None,
    data_dir: Path | None = None,
) -> DecisionReceipt:
    """Assemble a Decision Receipt from deterministic data (+ optional model prose)."""
    receipt = DecisionReceipt(
        request_id=request.request_id,
        workflow=request.workflow,
        run_id=run_id,
        checks=evaluation.checks,
        evidence=evidence.retrieval,
        coverage=evaluation.coverage,
        allowed_outcome=evaluation.allowed_outcome,
        proposed_action=proposed_action,
        summary=summary,
        communication_draft=communication_draft,
        policy_id=evaluation.policy_id,
        policy_version=evaluation.policy_version,
        policy_content_hash=config.policy_version(data_dir),
        fixture_version=config.fixture_version(data_dir),
    )
    return receipt.model_copy(update={"verification_status": verify_receipt(receipt)})
