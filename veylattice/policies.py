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
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from . import config
from .models import (
    BusinessRequest,
    CheckRecord,
    CheckStatus,
    Coverage,
    DecisionReceipt,
    EvidenceStatus,
    FinanceEvidence,
    ItEvidence,
    Outcome,
    PolicyEvaluation,
    RetrievalEvidence,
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


class EvidenceIntegrityError(Exception):
    """Raised when retrieved evidence does not belong to the request under review.

    This guards against evaluating a case against records for a *different*
    entity (e.g. a supplier/PO/employee that does not match the case inputs).
    PO ownership and role eligibility remain ordinary *business* checks — a
    genuinely retrieved PO belonging to the wrong supplier is a valid exception
    handled by policy precedence, not an identity error.
    """


def _validate_finance_evidence(request: BusinessRequest, evidence: FinanceEvidence) -> None:
    inputs = request.finance_inputs
    assert inputs is not None
    if evidence.supplier is not None and evidence.supplier.supplier_id != inputs.supplier_ref:
        raise EvidenceIntegrityError(
            f"supplier {evidence.supplier.supplier_id} does not match case supplier "
            f"{inputs.supplier_ref}"
        )
    if evidence.purchase_order is not None:
        if inputs.po_ref is None:
            raise EvidenceIntegrityError("purchase order supplied but request referenced none")
        if evidence.purchase_order.purchase_order_id != inputs.po_ref:
            raise EvidenceIntegrityError(
                f"purchase order {evidence.purchase_order.purchase_order_id} does not match "
                f"case PO {inputs.po_ref}"
            )
    for entry in evidence.invoice_history:
        if entry.supplier_id != inputs.supplier_ref:
            raise EvidenceIntegrityError(
                f"invoice history entry {entry.invoice_id} belongs to supplier "
                f"{entry.supplier_id}, not {inputs.supplier_ref}"
            )


def _validate_it_evidence(request: BusinessRequest, evidence: ItEvidence) -> None:
    inputs = request.it_inputs
    assert inputs is not None
    if evidence.employee is not None and evidence.employee.employee_id != inputs.employee_ref:
        raise EvidenceIntegrityError(
            f"employee {evidence.employee.employee_id} does not match case employee "
            f"{inputs.employee_ref}"
        )
    if evidence.software is not None and evidence.software.software_id != inputs.software_ref:
        raise EvidenceIntegrityError(
            f"software {evidence.software.software_id} does not match case software "
            f"{inputs.software_ref}"
        )
    if evidence.licence is not None and evidence.licence.software_id != inputs.software_ref:
        raise EvidenceIntegrityError(
            f"licence for {evidence.licence.software_id} does not match case software "
            f"{inputs.software_ref}"
        )
    for approval in evidence.approvals:
        if (
            approval.employee_id != inputs.employee_ref
            or approval.software_id != inputs.software_ref
        ):
            raise EvidenceIntegrityError("approval does not match the case employee and software")


def _index_retrieval(evidence, allowed_types: set[str]) -> dict[str, RetrievalEvidence]:
    by_type: dict[str, RetrievalEvidence] = {}
    for entry in evidence.retrieval:
        if entry.record_type not in allowed_types:
            raise EvidenceIntegrityError(
                f"invalid retrieval record_type {entry.record_type!r} for this workflow"
            )
        if entry.record_type in by_type:
            raise EvidenceIntegrityError(f"duplicate retrieval entry for {entry.record_type}")
        by_type[entry.record_type] = entry
    missing = allowed_types - set(by_type)
    if missing:
        raise EvidenceIntegrityError(f"incomplete retrieval: missing {sorted(missing)} entr(y/ies)")
    return by_type


def _check_entity_entry(entry, typed_record, record_id_attr: str, expected_id: str) -> None:
    """Validate a single-record retrieval entry against the typed record."""
    if entry.record_id != expected_id:
        raise EvidenceIntegrityError(
            f"{entry.record_type}: id {entry.record_id!r} out of scope, expected {expected_id!r}"
        )
    if entry.status is EvidenceStatus.RETRIEVED:
        if typed_record is None or getattr(typed_record, record_id_attr) != expected_id:
            raise EvidenceIntegrityError(
                f"{entry.record_type}: RETRIEVED but typed record is absent or mismatched"
            )
    elif entry.status is EvidenceStatus.ABSENT:
        if typed_record is not None:
            raise EvidenceIntegrityError(
                f"{entry.record_type}: ABSENT but a typed record is present"
            )
    else:  # NO_REFERENCE / NOT_REQUESTED
        raise EvidenceIntegrityError(
            f"{entry.record_type}: invalid status {entry.status} for a referenced lookup"
        )


def _check_collection_entry(entry, collection, expected_id: str) -> None:
    if entry.record_id != expected_id:
        raise EvidenceIntegrityError(
            f"retrieval {entry.record_type} scoped to {entry.record_id!r}, expected {expected_id!r}"
        )
    if entry.status is EvidenceStatus.RETRIEVED:
        if len(collection) == 0:
            raise EvidenceIntegrityError(
                f"{entry.record_type}: RETRIEVED but the collection is empty"
            )
    elif entry.status is EvidenceStatus.ABSENT:
        if len(collection) != 0:
            raise EvidenceIntegrityError(
                f"{entry.record_type}: ABSENT but the collection is non-empty"
            )
    else:  # NO_REFERENCE / NOT_REQUESTED
        raise EvidenceIntegrityError(
            f"{entry.record_type}: invalid status {entry.status} for a collection lookup"
        )


def _validate_finance_retrieval(request: BusinessRequest, evidence: FinanceEvidence) -> None:
    inputs = request.finance_inputs
    assert inputs is not None
    by_type = _index_retrieval(evidence, {"supplier", "purchase_order", "invoice_history"})

    _check_entity_entry(by_type["supplier"], evidence.supplier, "supplier_id", inputs.supplier_ref)

    po_entry = by_type["purchase_order"]
    if inputs.po_ref is None:
        if (
            po_entry.status is not EvidenceStatus.NO_REFERENCE
            or po_entry.record_id is not None
            or evidence.purchase_order is not None
        ):
            raise EvidenceIntegrityError(
                "purchase_order retrieval inconsistent with an unreferenced PO"
            )
    else:
        _check_entity_entry(po_entry, evidence.purchase_order, "purchase_order_id", inputs.po_ref)

    _check_collection_entry(
        by_type["invoice_history"], evidence.invoice_history, inputs.supplier_ref
    )


def _validate_it_retrieval(request: BusinessRequest, evidence: ItEvidence) -> None:
    inputs = request.it_inputs
    assert inputs is not None
    by_type = _index_retrieval(evidence, {"employee", "software", "manager_approval", "licence"})

    _check_entity_entry(by_type["employee"], evidence.employee, "employee_id", inputs.employee_ref)
    _check_entity_entry(by_type["software"], evidence.software, "software_id", inputs.software_ref)
    _check_collection_entry(
        by_type["manager_approval"],
        evidence.approvals,
        f"{inputs.employee_ref}:{inputs.software_ref}",
    )
    _check_entity_entry(by_type["licence"], evidence.licence, "software_id", inputs.software_ref)


def validate_retrieval_ledger(
    request: BusinessRequest, evidence: FinanceEvidence | ItEvidence
) -> None:
    """Validate retrieval entries semantically against the trusted typed evidence.

    Guards against a receipt whose retrieval ledger contradicts the actual typed
    records (e.g. claiming a present record is ABSENT, or a different record was
    RETRIEVED). Legitimate negative evidence (FIN-004 missing PO, IT-004 missing
    approval) is preserved; incomplete retrieval is distinguished from absence.
    Raises ``EvidenceIntegrityError`` on any inconsistency.
    """
    if isinstance(evidence, FinanceEvidence):
        _validate_finance_retrieval(request, evidence)
    else:
        _validate_it_retrieval(request, evidence)


# --------------------------------------------------------------------------- #
# Policy catalogue (labels, references, version metadata)
# --------------------------------------------------------------------------- #


class PolicyCatalogue:
    """Loads policy definition metadata from ``policies.json``."""

    def __init__(self, data_dir: Path | None = None) -> None:
        directory = data_dir or config.data_dir()
        # Hash the exact bytes we parse, and retain the hash, so the content
        # identifier is bound to this loaded snapshot (not a re-read of the file).
        raw_bytes = (directory / config.POLICIES_FILE).read_bytes()
        self._content_hash = config.content_hash([(config.POLICIES_FILE, raw_bytes)])
        raw = json.loads(raw_bytes)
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

    @property
    def content_hash(self) -> str:
        """Content hash of the policy definitions this catalogue was built from."""
        return self._content_hash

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


class Snapshot(Protocol):
    """One authoritative source of the data + policy used to build/verify a receipt.

    A single object owns the policy catalogue and the fixture content hash, so the
    policy actually evaluated and the version identifiers stamped always describe
    the same loaded snapshot. ``FixtureRepository`` satisfies this structurally.

    The scoped-read methods (``get_request``, ``get_entity``,
    ``get_related_records``) let the receipt API bind the supplied request and
    typed evidence back to this authoritative snapshot (see
    ``_bind_inputs_to_snapshot``), so a receipt cannot be stamped with one
    snapshot's version hashes while carrying another snapshot's (or a modified)
    data. These reads establish *domain* data consistency only; they never
    replace or populate the agent's observed retrieval ledger.
    """

    @property
    def catalogue(self) -> PolicyCatalogue: ...

    @property
    def fixture_version(self) -> str: ...

    def get_request(self, request_id: str) -> BusinessRequest: ...

    def get_entity(self, request_id: str, record_type: str, record_id: str): ...

    def get_related_records(self, request_id: str, record_type: str) -> tuple: ...


# --------------------------------------------------------------------------- #
# Snapshot binding: tie the supplied request + typed evidence to the snapshot
# --------------------------------------------------------------------------- #


def _bind_request_to_snapshot(request: BusinessRequest, snapshot: Snapshot) -> BusinessRequest:
    """Return the authoritative request for ``request`` from the snapshot.

    The supplied request's *trusted* content (workflow, case inputs, scope) must
    equal the authoritative record the snapshot holds under the same ID. This
    rejects a stale, foreign or modified request being evaluated under a snapshot
    whose version hashes describe different data. Untrusted/presentational fields
    (``request_text``, ``subject``, ``department``, lifecycle ``state``) are not
    part of the deterministic evaluation or scope and are deliberately not bound.
    Comparison is by value, so equal-but-distinct Python objects are accepted.
    """
    try:
        authoritative = snapshot.get_request(request.request_id)
    except Exception as exc:  # unknown request / failed snapshot lookup
        raise EvidenceIntegrityError(
            f"request {request.request_id!r} is not part of the authoritative snapshot"
        ) from exc
    if (
        request.workflow != authoritative.workflow
        or request.finance_inputs != authoritative.finance_inputs
        or request.it_inputs != authoritative.it_inputs
        or request.allowed_references != authoritative.allowed_references
    ):
        raise EvidenceIntegrityError(
            f"supplied request {request.request_id!r} does not match the authoritative "
            "snapshot (stale or modified trusted case inputs)"
        )
    return authoritative


def _authoritative_records(authoritative: BusinessRequest, snapshot: Snapshot) -> tuple:
    """Gather the snapshot's scoped records for a request, failing safely."""
    rid = authoritative.request_id
    try:
        if authoritative.workflow is Workflow.FINANCE:
            inputs = authoritative.finance_inputs
            assert inputs is not None
            supplier = snapshot.get_entity(rid, "supplier", inputs.supplier_ref)
            po = (
                snapshot.get_entity(rid, "purchase_order", inputs.po_ref)
                if inputs.po_ref is not None
                else None
            )
            history = snapshot.get_related_records(rid, "invoice_history")
            return ("finance", supplier, po, history)
        inputs = authoritative.it_inputs
        assert inputs is not None
        employee = snapshot.get_entity(rid, "employee", inputs.employee_ref)
        software = snapshot.get_entity(rid, "software", inputs.software_ref)
        approvals = snapshot.get_related_records(rid, "manager_approval")
        licences = snapshot.get_related_records(rid, "licence")
        licence = licences[0] if licences else None
        return ("it", employee, software, approvals, licence)
    except EvidenceIntegrityError:
        raise
    except Exception as exc:  # scoped-read failure: cannot establish authority
        raise EvidenceIntegrityError(
            f"could not establish authoritative records for {rid!r} from the snapshot"
        ) from exc


def _bind_inputs_to_snapshot(
    request: BusinessRequest,
    evidence: FinanceEvidence | ItEvidence,
    snapshot: Snapshot,
) -> None:
    """Bind the supplied request and typed evidence to the authoritative snapshot.

    This is the single shared guard for both receipt entry points. It rejects
    stale, foreign, modified or inconsistent request/evidence objects before any
    receipt is built or verified, by requiring the supplied typed business records
    and related collections to equal (by value) the snapshot's scoped records.
    Collections are compared order-independently. Record IDs, supplied version
    hashes, object identity and the resulting policy outcome are deliberately NOT
    used as the test — only the authoritative record content is.

    The agent's observed retrieval ledger (``evidence.retrieval``) is validated
    separately by ``validate_retrieval_ledger`` and is never replaced or populated
    from the snapshot here; actual tool-call provenance remains Phase 3 scope.
    """
    authoritative = _bind_request_to_snapshot(request, snapshot)
    records = _authoritative_records(authoritative, snapshot)

    if isinstance(evidence, FinanceEvidence):
        if records[0] != "finance":
            raise EvidenceIntegrityError("finance evidence supplied for a non-finance request")
        _, supplier, po, history = records
        if evidence.supplier != supplier:
            raise EvidenceIntegrityError(
                f"{authoritative.request_id}: supplier evidence does not match the snapshot"
            )
        if evidence.purchase_order != po:
            raise EvidenceIntegrityError(
                f"{authoritative.request_id}: purchase-order evidence does not match the snapshot"
            )
        if Counter(evidence.invoice_history) != Counter(history):
            raise EvidenceIntegrityError(
                f"{authoritative.request_id}: invoice history does not match the snapshot"
            )
    elif isinstance(evidence, ItEvidence):
        if records[0] != "it":
            raise EvidenceIntegrityError("IT evidence supplied for a non-IT request")
        _, employee, software, approvals, licence = records
        if evidence.employee != employee:
            raise EvidenceIntegrityError(
                f"{authoritative.request_id}: employee evidence does not match the snapshot"
            )
        if evidence.software != software:
            raise EvidenceIntegrityError(
                f"{authoritative.request_id}: software evidence does not match the snapshot"
            )
        if Counter(evidence.approvals) != Counter(approvals):
            raise EvidenceIntegrityError(
                f"{authoritative.request_id}: manager approvals do not match the snapshot"
            )
        if evidence.licence != licence:
            raise EvidenceIntegrityError(
                f"{authoritative.request_id}: licence evidence does not match the snapshot"
            )
    else:  # pragma: no cover - defensive; evaluate() also type-checks
        raise EvidenceIntegrityError("unknown evidence type")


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
    _validate_finance_evidence(request, evidence)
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
    _validate_it_evidence(request, evidence)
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

    # Manager approval.
    # Integrity: an approval must be for THIS employee and software and come from
    # the employee's authorised manager (approved_by == employee.manager_id).
    # - employee/software unknown      -> BLOCKED (unknown critical evidence)
    # - manager of record unknown      -> BLOCKED (unknown critical evidence)
    # - known manager, no valid approval -> FAIL
    if employee is None or software is None:
        findings.append(
            _Finding(
                IT_MANAGER_APPROVAL, CheckStatus.BLOCKED, observed="employee or software unknown"
            )
        )
    elif employee.manager_id is None:
        # Unknown critical evidence: cannot verify authorisation at all.
        findings.append(
            _Finding(
                IT_MANAGER_APPROVAL,
                CheckStatus.BLOCKED,
                observed="employee has no manager of record; cannot verify authorisation",
                expected="approval from an authorised manager",
                evidence_refs=(inputs.employee_ref, inputs.software_ref),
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
                and a.approved_by == employee.manager_id
            ),
            None,
        )
        expected_text = f"approval from manager {employee.manager_id}"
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
            observed = (
                "approval not from the employee's authorised manager"
                if any(a.status == "approved" for a in approvals)
                else "no approved manager approval found"
            )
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


def verify_receipt(
    receipt: DecisionReceipt,
    request: BusinessRequest,
    evidence: FinanceEvidence | ItEvidence,
    snapshot: Snapshot,
) -> VerificationStatus:
    """Authoritatively verify a receipt by recomputing from trusted context.

    The receipt's own check statuses, coverage, allowed outcome and version
    identifiers are NOT trusted. The canonical evaluation is recomputed from the
    trusted ``request`` + ``evidence`` using the ``snapshot``'s policy catalogue,
    and the receipt must match it exactly: the mandatory check set and statuses,
    coverage, allowed outcome, policy metadata, and the snapshot's content hashes.
    The retrieval ledger must be consistent with the typed evidence, the receipt's
    evidence must equal that ledger, and the proposed action must equal the
    recomputed allowed outcome.

    Version identifiers are compared against the SAME snapshot that supplied the
    policy evaluation, so a receipt stamped from an unrelated directory or a stale
    path-based hash cannot verify. The supplied ``request`` and typed ``evidence``
    are additionally bound to that snapshot (``_bind_inputs_to_snapshot``): their
    trusted case inputs and typed business records must equal the snapshot's own
    scoped records, so stale or modified data cannot be verified under another
    snapshot's version hashes even when it would produce the same outcome.
    "Verified" does not mean every check passed — a correct escalation verifies.

    This is deterministic *domain* verification only. It does NOT establish that a
    genuine agent run produced the evidence or that mandatory tools were actually
    invoked; that is a Phase 3 responsibility (see docs/HANDOVER.md).
    """
    catalogue = snapshot.catalogue

    # Reject mismatched request / receipt / evidence objects.
    if receipt.request_id != request.request_id or receipt.workflow != request.workflow:
        return VerificationStatus.REJECTED

    # Recompute the authoritative evaluation and validate the retrieval ledger;
    # bad, mismatched or contradictory evidence rejects. The supplied request and
    # typed evidence are first bound to the snapshot, so a receipt cannot be
    # verified with one snapshot's version hashes while carrying stale/modified
    # data from another (invalid snapshot combinations fail safely here).
    try:
        _bind_inputs_to_snapshot(request, evidence, snapshot)
        authoritative = evaluate(request, evidence, catalogue)
        validate_retrieval_ledger(request, evidence)
    except (EvidenceIntegrityError, TypeError):
        return VerificationStatus.REJECTED

    # The mandatory check set, statuses, coverage and outcome must match exactly.
    # (CheckRecord/Coverage equality compares every field, so this rejects
    # missing, extra, duplicate, invented, wrong-workflow and tampered checks.)
    if receipt.checks != authoritative.checks:
        return VerificationStatus.REJECTED
    if receipt.coverage != authoritative.coverage:
        return VerificationStatus.REJECTED
    if receipt.allowed_outcome != authoritative.allowed_outcome:
        return VerificationStatus.REJECTED

    # Policy identity, semantic version, and the snapshot's content hashes.
    if (
        receipt.policy_id != authoritative.policy_id
        or receipt.policy_version != authoritative.policy_version
        or receipt.policy_content_hash != catalogue.content_hash
        or receipt.fixture_version != snapshot.fixture_version
    ):
        return VerificationStatus.REJECTED

    # Evidence references must match the actual retrieval evidence.
    if receipt.evidence != evidence.retrieval:
        return VerificationStatus.REJECTED

    # Proposed action (model-supplied) must be a permitted, matching action.
    if receipt.proposed_action is None:
        return VerificationStatus.NEEDS_RECOMMENDATION
    if receipt.proposed_action not in outcomes_for(receipt.workflow):
        return VerificationStatus.REJECTED
    if receipt.proposed_action != authoritative.allowed_outcome:
        return VerificationStatus.REJECTED
    return VerificationStatus.VERIFIED


def build_receipt(
    request: BusinessRequest,
    evidence: FinanceEvidence | ItEvidence,
    snapshot: Snapshot,
    *,
    run_id: str | None = None,
    proposed_action: Outcome | None = None,
    summary: str | None = None,
    communication_draft: str | None = None,
) -> DecisionReceipt:
    """Assemble a Decision Receipt authoritatively from a single trusted snapshot.

    The policy evaluation, the policy content hash and the fixture hash all come
    from the one ``snapshot``, so the policy actually evaluated and the version
    identifiers stamped always describe the same loaded data. The retrieval ledger
    is validated before construction.
    """
    catalogue = snapshot.catalogue
    # Bind the request and typed evidence to this snapshot before building, so the
    # stamped version hashes always describe the data actually evaluated. Stale,
    # foreign or modified inputs raise EvidenceIntegrityError (never a receipt).
    _bind_inputs_to_snapshot(request, evidence, snapshot)
    evaluation = evaluate(request, evidence, catalogue)
    validate_retrieval_ledger(request, evidence)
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
        policy_content_hash=catalogue.content_hash,
        fixture_version=snapshot.fixture_version,
    )
    status = verify_receipt(receipt, request, evidence, snapshot)
    return receipt.model_copy(update={"verification_status": status})
