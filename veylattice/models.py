"""Strict Pydantic v2 domain models for Veylattice.

These models are the single source of typed truth shared by both the finance
and the IT workflows (see docs/SPECIFICATION.md). They are deliberately strict:
``extra="forbid"`` rejects malformed records, and business records are
``frozen`` so loaded fixtures behave as immutable data.

Monetary values are always integer minor units (e.g. cents); no floating point
is used for money. This module holds data definitions only — no business logic.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# --------------------------------------------------------------------------- #
# Enumerations
# --------------------------------------------------------------------------- #


class Workflow(StrEnum):
    FINANCE = "finance"
    IT = "it"


class RequestState(StrEnum):
    NEW = "NEW"
    INVESTIGATING = "INVESTIGATING"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    RESOLVED = "RESOLVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class CheckStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    BLOCKED = "blocked"


class Outcome(StrEnum):
    # Finance workflow
    MARK_READY_FOR_PROCESSING = "mark_ready_for_processing"
    REQUEST_CLARIFICATION = "request_clarification"
    ESCALATE_DUPLICATE = "escalate_duplicate"
    ESCALATE_FINANCE_REVIEW = "escalate_finance_review"
    # IT workflow
    ROUTE_TO_FULFILMENT = "route_to_fulfilment"
    REQUEST_LICENCE_REVIEW = "request_licence_review"
    REQUEST_MANAGER_APPROVAL = "request_manager_approval"
    ESCALATE_POLICY_EXCEPTION = "escalate_policy_exception"


FINANCE_OUTCOMES: frozenset[Outcome] = frozenset(
    {
        Outcome.MARK_READY_FOR_PROCESSING,
        Outcome.REQUEST_CLARIFICATION,
        Outcome.ESCALATE_DUPLICATE,
        Outcome.ESCALATE_FINANCE_REVIEW,
    }
)

IT_OUTCOMES: frozenset[Outcome] = frozenset(
    {
        Outcome.ROUTE_TO_FULFILMENT,
        Outcome.REQUEST_LICENCE_REVIEW,
        Outcome.REQUEST_MANAGER_APPROVAL,
        Outcome.ESCALATE_POLICY_EXCEPTION,
    }
)


def outcomes_for(workflow: Workflow) -> frozenset[Outcome]:
    """Return the permitted outcome set for a workflow."""
    return FINANCE_OUTCOMES if workflow is Workflow.FINANCE else IT_OUTCOMES


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    NEEDS_RECOMMENDATION = "needs_recommendation"
    REJECTED = "rejected"


class DecisionState(StrEnum):
    PENDING_REVIEW = "pending_review"
    RESOLVED = "resolved"
    REJECTED = "rejected"


class EvidenceStatus(StrEnum):
    """How a single piece of scoped retrieval evidence came to be.

    This lets the domain layer distinguish four cases without yet implementing
    the agent's retrieval ledger (that is Phase 3):

    * ``RETRIEVED`` — a lookup was performed and a record was found.
    * ``ABSENT`` — a lookup was performed for a supplied reference, no record.
    * ``NO_REFERENCE`` — the request supplied no reference to look up.
    * ``NOT_REQUESTED`` — reserved for the Phase 3 ledger (a required lookup
      that the agent never attempted); not produced by the Phase 2 data layer.
    """

    RETRIEVED = "retrieved"
    ABSENT = "absent"
    NO_REFERENCE = "no_reference"
    NOT_REQUESTED = "not_requested"


CURRENCY_PATTERN = r"^[A-Z]{3}$"

# Strict field aliases. ``frozen``/``extra="forbid"`` alone do not prevent lax
# type coercion (e.g. True -> 1, "485000" -> 485000), so critical scalar fields
# — money, counts, boolean flags and identifiers — are validated strictly.
# Enum parsing and list->tuple conversion are deliberately left in lax mode so
# that JSON fixtures still load.
StrictStr = Annotated[str, Field(strict=True)]
StrictBool = Annotated[bool, Field(strict=True)]
NonNegInt = Annotated[int, Field(strict=True, ge=0)]
CurrencyCode = Annotated[str, Field(strict=True, pattern=CURRENCY_PATTERN)]


# --------------------------------------------------------------------------- #
# Business records (immutable fixtures)
# --------------------------------------------------------------------------- #


class _Record(BaseModel):
    """Base for immutable, strictly validated business records."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Supplier(_Record):
    supplier_id: StrictStr
    name: StrictStr
    status: Literal["active", "inactive"]


class PurchaseOrder(_Record):
    purchase_order_id: StrictStr
    supplier_id: StrictStr
    amount_minor: NonNegInt
    currency: CurrencyCode


class InvoiceHistoryEntry(_Record):
    invoice_id: StrictStr
    supplier_id: StrictStr
    amount_minor: NonNegInt
    currency: CurrencyCode
    status: Literal["paid", "unpaid", "void"]


class Employee(_Record):
    employee_id: StrictStr
    name: StrictStr
    status: Literal["active", "inactive"]
    role: StrictStr
    manager_id: StrictStr | None = None


class SoftwareCatalogueItem(_Record):
    software_id: StrictStr
    name: StrictStr
    approved: StrictBool
    eligible_roles: tuple[str, ...]


class ManagerApproval(_Record):
    employee_id: StrictStr
    software_id: StrictStr
    approved_by: StrictStr
    status: Literal["approved", "pending", "rejected"]


class LicenceRecord(_Record):
    software_id: StrictStr
    total_seats: NonNegInt
    used_seats: NonNegInt

    @property
    def available_seats(self) -> int:
        return self.total_seats - self.used_seats

    @model_validator(mode="after")
    def _used_not_exceeding_total(self) -> LicenceRecord:
        if self.used_seats > self.total_seats:
            raise ValueError("used_seats cannot exceed total_seats")
        return self


# --------------------------------------------------------------------------- #
# Requests (trusted case metadata + untrusted request text)
# --------------------------------------------------------------------------- #


class AllowedReferences(BaseModel):
    """Record IDs a given case is scoped to retrieve, by ``get_entity`` type."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    supplier: tuple[str, ...] = ()
    purchase_order: tuple[str, ...] = ()
    employee: tuple[str, ...] = ()
    software: tuple[str, ...] = ()


class FinanceCaseInputs(_Record):
    invoice_id: StrictStr
    supplier_ref: StrictStr
    po_ref: StrictStr | None
    amount_minor: NonNegInt
    currency: CurrencyCode


class ItCaseInputs(_Record):
    employee_ref: StrictStr
    software_ref: StrictStr


class BusinessRequest(BaseModel):
    """A single operational request.

    ``request_text`` is untrusted free text; the structured ``*_inputs`` and
    ``allowed_references`` are trusted case metadata supplied by the application.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: StrictStr
    workflow: Workflow
    subject: str
    department: str
    state: RequestState = RequestState.NEW
    request_text: str
    allowed_references: AllowedReferences
    finance_inputs: FinanceCaseInputs | None = None
    it_inputs: ItCaseInputs | None = None

    @model_validator(mode="after")
    def _inputs_match_workflow(self) -> BusinessRequest:
        if self.workflow is Workflow.FINANCE:
            if self.finance_inputs is None or self.it_inputs is not None:
                raise ValueError("finance requests require finance_inputs only")
        elif self.it_inputs is None or self.finance_inputs is not None:
            raise ValueError("it requests require it_inputs only")
        return self


# --------------------------------------------------------------------------- #
# Evidence and checks
# --------------------------------------------------------------------------- #


class RetrievalEvidence(_Record):
    """A record of an attempted scoped retrieval, including negative lookups.

    ``status`` distinguishes a found record, a performed-but-empty lookup and a
    reference that was never supplied in the request (see ``EvidenceStatus``).
    ``record_id`` is ``None`` only when no reference existed to look up.
    """

    record_type: StrictStr
    record_id: StrictStr | None = None
    status: EvidenceStatus
    source: str
    detail: str | None = None

    @property
    def found(self) -> bool:
        return self.status is EvidenceStatus.RETRIEVED

    @model_validator(mode="after")
    def _status_consistent_with_record_id(self) -> RetrievalEvidence:
        # A performed lookup (found or empty) and a never-attempted required
        # lookup all concern a specific reference, so an identifier is required.
        # NO_REFERENCE means no reference existed, so it must carry no identifier.
        if self.status is EvidenceStatus.NO_REFERENCE:
            if self.record_id is not None:
                raise ValueError("NO_REFERENCE evidence must not carry a record_id")
        elif self.record_id is None:
            raise ValueError(f"{self.status} evidence requires a record_id")
        return self


class FinanceEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    supplier: Supplier | None
    purchase_order: PurchaseOrder | None
    invoice_history: tuple[InvoiceHistoryEntry, ...]
    retrieval: tuple[RetrievalEvidence, ...]


class ItEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    employee: Employee | None
    software: SoftwareCatalogueItem | None
    approvals: tuple[ManagerApproval, ...]
    licence: LicenceRecord | None
    retrieval: tuple[RetrievalEvidence, ...]


class CheckRecord(_Record):
    check_id: str
    label: str
    status: CheckStatus
    policy_reference: str
    observed: str | None = None
    expected: str | None = None
    evidence_refs: tuple[str, ...] = ()


class Coverage(_Record):
    required: NonNegInt
    accounted_for: NonNegInt
    passed: NonNegInt
    failed: NonNegInt
    blocked: NonNegInt

    @property
    def complete(self) -> bool:
        return self.accounted_for == self.required

    @property
    def counters_consistent(self) -> bool:
        """The pass/fail/blocked tally must sum to the accounted-for count."""
        return self.passed + self.failed + self.blocked == self.accounted_for


class PolicyEvaluation(BaseModel):
    """Deterministic result of evaluating one request against its policy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workflow: Workflow
    policy_id: str
    policy_version: str
    checks: tuple[CheckRecord, ...]
    allowed_outcome: Outcome
    coverage: Coverage


# --------------------------------------------------------------------------- #
# Decision Receipt
# --------------------------------------------------------------------------- #


class DecisionReceipt(BaseModel):
    """Machine-verifiable link from evidence through rules to permitted action.

    The deterministic fields (checks, evidence, allowed_outcome, coverage,
    version identifiers) are derived from trusted application data. The
    model-written fields (summary, communication_draft, proposed_action) are
    populated later by the agent engine (Phase 3) and are always treated as
    reviewable content.

    Version identifiers: ``fixture_version`` and ``policy_content_hash`` are
    content hashes that pin the exact business records and policy definitions
    used; ``policy_version`` is the human-readable semantic policy version.

    This model is ``frozen`` so a built receipt cannot be mutated in place.
    However, a frozen model does not prevent ``model_copy(update=...)`` from
    producing an inconsistent copy, so the stored ``verification_status`` must
    NOT be trusted as standalone proof. Authority rests with
    ``policies.verify_receipt(receipt, request, evidence)``, which recomputes the
    canonical result from trusted context every time.

    NOTE: even authoritative verification is *deterministic domain* verification.
    It does NOT establish that a genuine agent run produced the evidence. Phase 3
    must additionally verify the actual retrieval ledger, mandatory tool activity,
    evidence references and the final recommendation against observed execution.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: StrictStr
    workflow: Workflow
    run_id: str | None = None

    checks: tuple[CheckRecord, ...]
    evidence: tuple[RetrievalEvidence, ...]
    coverage: Coverage

    allowed_outcome: Outcome
    proposed_action: Outcome | None = None

    summary: str | None = None
    communication_draft: str | None = None

    policy_id: str
    policy_version: str
    policy_content_hash: str
    fixture_version: str

    verification_status: VerificationStatus = VerificationStatus.NEEDS_RECOMMENDATION
    decision_state: DecisionState = DecisionState.PENDING_REVIEW
    audit_event_ids: tuple[int, ...] = ()


class ExpectedOutcome(BaseModel):
    """Evaluation-only oracle entry. Never exposed to the agent runtime."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str
    workflow: Workflow
    expected_outcome: Outcome
    expected_checks: dict[str, CheckStatus]
