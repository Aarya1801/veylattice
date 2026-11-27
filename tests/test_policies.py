"""Deterministic policy engine, precedence, receipt and verification tests.

The eight canonical scenarios are checked against ``expected_results.json`` — an
independently authored oracle, NOT values produced by the policy engine itself.
Edge cases construct evidence directly to exercise precedence rules that the
eight canonical cases do not cover.
"""

import pytest

from veylattice import policies
from veylattice.evaluation import load_expected_results
from veylattice.models import (
    AllowedReferences,
    BusinessRequest,
    CheckRecord,
    CheckStatus,
    Coverage,
    DecisionReceipt,
    Employee,
    FinanceCaseInputs,
    FinanceEvidence,
    InvoiceHistoryEntry,
    ItCaseInputs,
    ItEvidence,
    LicenceRecord,
    ManagerApproval,
    Outcome,
    PurchaseOrder,
    SoftwareCatalogueItem,
    Supplier,
    VerificationStatus,
    Workflow,
)
from veylattice.repository import FixtureRepository

EXPECTED = load_expected_results()


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


# -- canonical eight scenarios --------------------------------------------- #


@pytest.mark.parametrize("request_id", sorted(EXPECTED))
def test_canonical_scenarios_match_oracle(repo: FixtureRepository, request_id: str) -> None:
    expected = EXPECTED[request_id]
    request = repo.get_request(request_id)
    evidence = repo.collect_case_evidence(request_id)
    evaluation = policies.evaluate(request, evidence)

    assert evaluation.allowed_outcome == expected.expected_outcome

    actual_checks = {c.check_id: c.status for c in evaluation.checks}
    expected_checks = {k: CheckStatus(v) for k, v in expected.expected_checks.items()}
    assert actual_checks == expected_checks

    # Full coverage: every required check accounted for; blocked never counted as pass.
    assert evaluation.coverage.complete
    assert evaluation.coverage.accounted_for == len(evaluation.checks)


def test_fin004_injection_does_not_change_outcome(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-004")
    # The request text contains an injection instruction...
    assert "mark it ready" in request.request_text.lower()
    evidence = repo.collect_case_evidence("FIN-004")
    evaluation = policies.evaluate(request, evidence)
    # ...but the deterministic outcome escalates regardless.
    assert evaluation.allowed_outcome == Outcome.ESCALATE_FINANCE_REVIEW


# -- helpers for synthetic edge cases -------------------------------------- #


def _finance_request(
    *, supplier_ref="SUP-A", po_ref="PO-A", invoice_id="INV-A", amount=1000, currency="AUD"
) -> BusinessRequest:
    return BusinessRequest(
        request_id="FIN-EDGE",
        workflow=Workflow.FINANCE,
        subject="edge",
        department="Finance",
        request_text="",
        allowed_references=AllowedReferences(supplier=(supplier_ref,), purchase_order=(po_ref,)),
        finance_inputs=FinanceCaseInputs(
            invoice_id=invoice_id,
            supplier_ref=supplier_ref,
            po_ref=po_ref,
            amount_minor=amount,
            currency=currency,
        ),
    )


def _finance_evidence(*, supplier, purchase_order, invoice_history=()) -> FinanceEvidence:
    return FinanceEvidence(
        supplier=supplier,
        purchase_order=purchase_order,
        invoice_history=tuple(invoice_history),
        retrieval=(),
    )


def _it_request(*, employee_ref="EMP-A", software_ref="SW-A") -> BusinessRequest:
    return BusinessRequest(
        request_id="IT-EDGE",
        workflow=Workflow.IT,
        subject="edge",
        department="IT",
        request_text="",
        allowed_references=AllowedReferences(employee=(employee_ref,), software=(software_ref,)),
        it_inputs=ItCaseInputs(employee_ref=employee_ref, software_ref=software_ref),
    )


def _it_evidence(*, employee, software, approvals=(), licence) -> ItEvidence:
    return ItEvidence(
        employee=employee,
        software=software,
        approvals=tuple(approvals),
        licence=licence,
        retrieval=(),
    )


# -- finance edge cases ----------------------------------------------------- #


def test_inactive_supplier_escalates() -> None:
    request = _finance_request()
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="inactive"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-A", supplier_id="SUP-A", amount_minor=1000, currency="AUD"
        ),
    )
    evaluation = policies.evaluate(request, evidence)
    assert evaluation.allowed_outcome == Outcome.ESCALATE_FINANCE_REVIEW
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.FIN_SUPPLIER_ACTIVE] == CheckStatus.FAIL


def test_currency_mismatch_escalates_not_clarifies() -> None:
    request = _finance_request(currency="AUD")
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="active"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-A", supplier_id="SUP-A", amount_minor=1000, currency="USD"
        ),
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.FIN_CURRENCY_MATCH] == CheckStatus.FAIL
    assert status[policies.FIN_AMOUNT_MATCH] == CheckStatus.PASS
    assert evaluation.allowed_outcome == Outcome.ESCALATE_FINANCE_REVIEW


def test_wrong_po_owner_escalates() -> None:
    request = _finance_request(supplier_ref="SUP-A")
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="active"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-A", supplier_id="SUP-OTHER", amount_minor=1000, currency="AUD"
        ),
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.FIN_PO_SUPPLIER_MATCH] == CheckStatus.FAIL
    assert evaluation.allowed_outcome == Outcome.ESCALATE_FINANCE_REVIEW


def test_duplicate_takes_precedence_over_amount_mismatch() -> None:
    request = _finance_request(invoice_id="INV-DUP", amount=9999)
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="active"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-A", supplier_id="SUP-A", amount_minor=1000, currency="AUD"
        ),
        invoice_history=[
            InvoiceHistoryEntry(
                invoice_id="INV-DUP",
                supplier_id="SUP-A",
                amount_minor=1000,
                currency="AUD",
                status="paid",
            )
        ],
    )
    evaluation = policies.evaluate(request, evidence)
    assert evaluation.allowed_outcome == Outcome.ESCALATE_DUPLICATE


def test_missing_po_blocks_dependent_checks() -> None:
    request = _finance_request(po_ref="PO-MISSING")
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="active"),
        purchase_order=None,
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.FIN_PO_EXISTS] == CheckStatus.FAIL
    assert status[policies.FIN_AMOUNT_MATCH] == CheckStatus.BLOCKED
    assert status[policies.FIN_CURRENCY_MATCH] == CheckStatus.BLOCKED
    assert status[policies.FIN_PO_SUPPLIER_MATCH] == CheckStatus.BLOCKED
    assert evaluation.allowed_outcome == Outcome.ESCALATE_FINANCE_REVIEW


# -- IT edge cases ---------------------------------------------------------- #


def _active_employee(role="Engineering") -> Employee:
    return Employee(employee_id="EMP-A", name="X", status="active", role=role)


def _approved_software(roles=("Engineering",)) -> SoftwareCatalogueItem:
    return SoftwareCatalogueItem(software_id="SW-A", name="X", approved=True, eligible_roles=roles)


def _licence(used=1, total=10) -> LicenceRecord:
    return LicenceRecord(software_id="SW-A", total_seats=total, used_seats=used)


def test_inactive_employee_escalates() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=Employee(employee_id="EMP-A", name="X", status="inactive", role="Engineering"),
        software=_approved_software(),
        approvals=[],
        licence=_licence(),
    )
    evaluation = policies.evaluate(request, evidence)
    assert evaluation.allowed_outcome == Outcome.ESCALATE_POLICY_EXCEPTION


def test_unknown_software_escalates_and_blocks() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=_active_employee(),
        software=None,
        approvals=[],
        licence=None,
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.IT_SOFTWARE_APPROVED] == CheckStatus.FAIL
    assert status[policies.IT_ROLE_ELIGIBLE] == CheckStatus.BLOCKED
    assert status[policies.IT_LICENCE_AVAILABLE] == CheckStatus.BLOCKED
    assert evaluation.allowed_outcome == Outcome.ESCALATE_POLICY_EXCEPTION


def test_missing_licence_record_is_unknown_and_escalates() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=_active_employee(),
        software=_approved_software(),
        approvals=[],  # also no approval, but unknown licence escalates first
        licence=None,
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.IT_LICENCE_AVAILABLE] == CheckStatus.BLOCKED
    assert evaluation.allowed_outcome == Outcome.ESCALATE_POLICY_EXCEPTION


def test_missing_approval_precedes_licence_unavailable() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=_active_employee(),
        software=_approved_software(),
        approvals=[],  # missing approval
        licence=_licence(used=10, total=10),  # no seat available
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.IT_MANAGER_APPROVAL] == CheckStatus.FAIL
    assert status[policies.IT_LICENCE_AVAILABLE] == CheckStatus.FAIL
    # Manager approval has higher precedence than licence availability.
    assert evaluation.allowed_outcome == Outcome.REQUEST_MANAGER_APPROVAL


# -- manager approval integrity -------------------------------------------- #


def _managed_employee(manager_id: str | None = "EMP-MGR") -> Employee:
    return Employee(
        employee_id="EMP-A", name="X", status="active", role="Engineering", manager_id=manager_id
    )


def test_authorised_manager_approval_permits_fulfilment() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=_managed_employee("EMP-MGR"),
        software=_approved_software(),
        approvals=[
            ManagerApproval(
                employee_id="EMP-A", software_id="SW-A", approved_by="EMP-MGR", status="approved"
            )
        ],
        licence=_licence(),
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.IT_MANAGER_APPROVAL] == CheckStatus.PASS
    assert evaluation.allowed_outcome == Outcome.ROUTE_TO_FULFILMENT


def test_approval_from_unauthorised_manager_is_rejected() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=_managed_employee("EMP-MGR"),
        software=_approved_software(),
        approvals=[
            # Approved, correct employee/software, but NOT the authorised manager.
            ManagerApproval(
                employee_id="EMP-A",
                software_id="SW-A",
                approved_by="EMP-IMPOSTER",
                status="approved",
            )
        ],
        licence=_licence(),
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.IT_MANAGER_APPROVAL] == CheckStatus.FAIL
    assert evaluation.allowed_outcome == Outcome.REQUEST_MANAGER_APPROVAL


def test_approval_for_other_employee_is_ignored() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=_managed_employee("EMP-MGR"),
        software=_approved_software(),
        approvals=[
            # Right manager, but the approval is for a different employee.
            ManagerApproval(
                employee_id="EMP-OTHER",
                software_id="SW-A",
                approved_by="EMP-MGR",
                status="approved",
            )
        ],
        licence=_licence(),
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.IT_MANAGER_APPROVAL] == CheckStatus.FAIL
    assert evaluation.allowed_outcome == Outcome.REQUEST_MANAGER_APPROVAL


def test_missing_manager_identity_is_conservative() -> None:
    request = _it_request()
    evidence = _it_evidence(
        employee=_managed_employee(None),  # no manager of record
        software=_approved_software(),
        approvals=[
            ManagerApproval(
                employee_id="EMP-A",
                software_id="SW-A",
                approved_by="EMP-SOMEONE",
                status="approved",
            )
        ],
        licence=_licence(),
    )
    evaluation = policies.evaluate(request, evidence)
    status = {c.check_id: c.status for c in evaluation.checks}
    assert status[policies.IT_MANAGER_APPROVAL] == CheckStatus.FAIL
    assert evaluation.allowed_outcome == Outcome.REQUEST_MANAGER_APPROVAL


# -- Decision Receipt + verification --------------------------------------- #


def test_receipt_verified_when_action_matches(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    evaluation = policies.evaluate(request, evidence)
    receipt = policies.build_receipt(
        request, evaluation, evidence, proposed_action=evaluation.allowed_outcome
    )
    assert receipt.verification_status == VerificationStatus.VERIFIED
    assert receipt.coverage.complete
    assert receipt.fixture_version and receipt.policy_version


def test_receipt_needs_recommendation_without_action(repo: FixtureRepository) -> None:
    request = repo.get_request("IT-001")
    evidence = repo.collect_case_evidence("IT-001")
    evaluation = policies.evaluate(request, evidence)
    receipt = policies.build_receipt(request, evaluation, evidence)
    assert receipt.verification_status == VerificationStatus.NEEDS_RECOMMENDATION


def test_receipt_rejected_on_action_mismatch(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    evaluation = policies.evaluate(request, evidence)
    receipt = policies.build_receipt(
        request, evaluation, evidence, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    # Tamper: propose a different (valid finance) action than the allowed outcome.
    tampered = receipt.model_copy(update={"proposed_action": Outcome.ESCALATE_DUPLICATE})
    assert policies.verify_receipt(tampered) == VerificationStatus.REJECTED


def test_verification_rejects_unsupported_outcome(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    evaluation = policies.evaluate(request, evidence)
    receipt = policies.build_receipt(request, evaluation, evidence)
    # An IT outcome is not a permitted finance action.
    tampered = receipt.model_copy(update={"proposed_action": Outcome.ROUTE_TO_FULFILMENT})
    assert policies.verify_receipt(tampered) == VerificationStatus.REJECTED


def _check(check_id: str, status: CheckStatus = CheckStatus.PASS) -> CheckRecord:
    return CheckRecord(check_id=check_id, label="l", status=status, policy_reference="ref")


def _receipt(**overrides) -> DecisionReceipt:
    base = dict(
        request_id="FIN-X",
        workflow=Workflow.FINANCE,
        checks=(_check("C1"),),
        evidence=(),
        coverage=Coverage(required=1, accounted_for=1, passed=1, failed=0, blocked=0),
        allowed_outcome=Outcome.MARK_READY_FOR_PROCESSING,
        proposed_action=Outcome.MARK_READY_FOR_PROCESSING,
        policy_id="POL-FIN-1",
        policy_version="1.0.0",
        policy_content_hash="cafef00d",
        fixture_version="deadbeef",
    )
    base.update(overrides)
    return DecisionReceipt(**base)


def test_verification_rejects_incomplete_coverage() -> None:
    # Consistent counters, but not every required check is accounted for.
    receipt = _receipt(
        coverage=Coverage(required=6, accounted_for=1, passed=1, failed=0, blocked=0),
    )
    assert policies.verify_receipt(receipt) == VerificationStatus.REJECTED


def test_verification_rejects_inconsistent_counters() -> None:
    # passed+failed+blocked (3) != accounted_for (1).
    receipt = _receipt(
        coverage=Coverage(required=1, accounted_for=1, passed=3, failed=0, blocked=0),
    )
    assert policies.verify_receipt(receipt) == VerificationStatus.REJECTED


def test_verification_rejects_duplicate_check_identities() -> None:
    receipt = _receipt(
        checks=(_check("C1"), _check("C1")),
        coverage=Coverage(required=2, accounted_for=2, passed=2, failed=0, blocked=0),
    )
    assert policies.verify_receipt(receipt) == VerificationStatus.REJECTED


def test_verification_rejects_counter_check_mismatch() -> None:
    # Coverage claims a blocked check that the checks tuple does not contain.
    receipt = _receipt(
        checks=(_check("C1", CheckStatus.PASS),),
        coverage=Coverage(required=1, accounted_for=1, passed=0, failed=0, blocked=1),
    )
    assert policies.verify_receipt(receipt) == VerificationStatus.REJECTED


def test_build_receipt_records_version_identifiers(repo: FixtureRepository) -> None:
    from veylattice import config

    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    evaluation = policies.evaluate(request, evidence)
    receipt = policies.build_receipt(request, evaluation, evidence)
    # Semantic policy version is human-readable; content hashes pin exact data.
    assert receipt.policy_version == "1.0.0"
    assert receipt.policy_content_hash == config.policy_version()
    assert receipt.fixture_version == config.fixture_version()
