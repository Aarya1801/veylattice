"""Deterministic policy engine, precedence, receipt and verification tests.

The eight canonical scenarios are checked against ``expected_results.json`` — an
independently authored oracle, NOT values produced by the policy engine itself.
Edge cases construct evidence directly to exercise precedence rules that the
eight canonical cases do not cover.
"""

import json
import shutil

import pytest
from pydantic import ValidationError

from veylattice import config, policies
from veylattice.evaluation import load_expected_results
from veylattice.models import (
    AllowedReferences,
    BusinessRequest,
    CheckRecord,
    CheckStatus,
    Coverage,
    DecisionReceipt,
    Employee,
    EvidenceStatus,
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
    return Employee(employee_id="EMP-A", name="X", status="active", role=role, manager_id="EMP-MGR")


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


def test_approval_for_other_employee_is_rejected_as_inconsistent() -> None:
    # An approval naming a different employee is inconsistent critical evidence
    # (Codex P1 #3): it is rejected before evaluation, never silently ignored.
    request = _it_request()
    evidence = _it_evidence(
        employee=_managed_employee("EMP-MGR"),
        software=_approved_software(),
        approvals=[
            ManagerApproval(
                employee_id="EMP-OTHER",
                software_id="SW-A",
                approved_by="EMP-MGR",
                status="approved",
            )
        ],
        licence=_licence(),
    )
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.evaluate(request, evidence)


def test_missing_manager_identity_blocks_and_escalates() -> None:
    # SPEC CORRECTION (Codex P1 #4): a missing manager of record is UNKNOWN
    # critical evidence, not a failed approval. Previously this asserted FAIL ->
    # request_manager_approval; the correct behaviour is BLOCKED ->
    # escalate_policy_exception (consistent with other unknown-critical-evidence
    # handling in the IT precedence).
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
    assert status[policies.IT_MANAGER_APPROVAL] == CheckStatus.BLOCKED
    assert evaluation.allowed_outcome == Outcome.ESCALATE_POLICY_EXCEPTION


# -- evidence identity integrity (Codex P1 #3) ----------------------------- #


def test_finance_rejects_mismatched_supplier_evidence() -> None:
    request = _finance_request(supplier_ref="SUP-A")
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-WRONG", name="X", status="active"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-A", supplier_id="SUP-A", amount_minor=1000, currency="AUD"
        ),
    )
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.evaluate(request, evidence)


def test_finance_rejects_mismatched_po_evidence() -> None:
    request = _finance_request(po_ref="PO-A")
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="active"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-WRONG", supplier_id="SUP-A", amount_minor=1000, currency="AUD"
        ),
    )
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.evaluate(request, evidence)


def test_finance_rejects_foreign_invoice_history() -> None:
    request = _finance_request(supplier_ref="SUP-A")
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="active"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-A", supplier_id="SUP-A", amount_minor=1000, currency="AUD"
        ),
        invoice_history=[
            InvoiceHistoryEntry(
                invoice_id="INV-X",
                supplier_id="SUP-OTHER",
                amount_minor=1,
                currency="AUD",
                status="paid",
            )
        ],
    )
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.evaluate(request, evidence)


def test_wrong_po_owner_is_a_business_exception_not_identity_error() -> None:
    # A genuinely retrieved PO whose OWNER differs is a valid business exception
    # (escalate), not an identity error — its purchase_order_id still matches.
    request = _finance_request(supplier_ref="SUP-A", po_ref="PO-A")
    evidence = _finance_evidence(
        supplier=Supplier(supplier_id="SUP-A", name="X", status="active"),
        purchase_order=PurchaseOrder(
            purchase_order_id="PO-A", supplier_id="SUP-OTHER", amount_minor=1000, currency="AUD"
        ),
    )
    evaluation = policies.evaluate(request, evidence)
    assert evaluation.allowed_outcome == Outcome.ESCALATE_FINANCE_REVIEW


@pytest.mark.parametrize(
    "evidence_factory",
    [
        lambda: _it_evidence(
            employee=Employee(
                employee_id="EMP-WRONG", name="X", status="active", role="Engineering"
            ),
            software=_approved_software(),
            licence=_licence(),
        ),
        lambda: _it_evidence(
            employee=_active_employee(),
            software=SoftwareCatalogueItem(
                software_id="SW-WRONG", name="X", approved=True, eligible_roles=("Engineering",)
            ),
            licence=_licence(),
        ),
        lambda: _it_evidence(
            employee=_active_employee(),
            software=_approved_software(),
            licence=LicenceRecord(software_id="SW-WRONG", total_seats=10, used_seats=1),
        ),
    ],
)
def test_it_rejects_mismatched_identity_evidence(evidence_factory) -> None:
    request = _it_request()
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.evaluate(request, evidence_factory())


# -- Decision Receipt + authoritative verification (Codex P1 #1, #2) -------- #


def test_receipt_verified_when_action_matches(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    outcome = policies.evaluate(request, evidence, repo.catalogue).allowed_outcome
    receipt = policies.build_receipt(request, evidence, repo, proposed_action=outcome)
    assert receipt.verification_status == VerificationStatus.VERIFIED
    assert policies.verify_receipt(receipt, request, evidence, repo) == VerificationStatus.VERIFIED
    assert receipt.coverage.complete


def test_receipt_verified_for_correct_escalation(repo: FixtureRepository) -> None:
    # "Verified" does not require all checks to pass — a correct escalation with
    # valid negative evidence (FIN-004 missing PO) verifies.
    request = repo.get_request("FIN-004")
    evidence = repo.collect_case_evidence("FIN-004")
    outcome = policies.evaluate(request, evidence, repo.catalogue).allowed_outcome
    receipt = policies.build_receipt(request, evidence, repo, proposed_action=outcome)
    assert outcome == Outcome.ESCALATE_FINANCE_REVIEW
    assert policies.verify_receipt(receipt, request, evidence, repo) == VerificationStatus.VERIFIED


def test_it_missing_approval_negative_evidence_verifies(repo: FixtureRepository) -> None:
    # IT-004's genuinely-missing approval is valid negative evidence.
    request = repo.get_request("IT-004")
    evidence = repo.collect_case_evidence("IT-004")
    outcome = policies.evaluate(request, evidence, repo.catalogue).allowed_outcome
    receipt = policies.build_receipt(request, evidence, repo, proposed_action=outcome)
    assert outcome == Outcome.REQUEST_MANAGER_APPROVAL
    assert policies.verify_receipt(receipt, request, evidence, repo) == VerificationStatus.VERIFIED


def test_receipt_needs_recommendation_without_action(repo: FixtureRepository) -> None:
    request = repo.get_request("IT-001")
    evidence = repo.collect_case_evidence("IT-001")
    receipt = policies.build_receipt(request, evidence, repo)
    assert policies.verify_receipt(receipt, request, evidence, repo) == (
        VerificationStatus.NEEDS_RECOMMENDATION
    )


def test_receipt_rejected_on_action_mismatch(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    tampered = receipt.model_copy(update={"proposed_action": Outcome.ESCALATE_DUPLICATE})
    assert policies.verify_receipt(tampered, request, evidence, repo) == VerificationStatus.REJECTED


def test_verification_rejects_unsupported_outcome(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(request, evidence, repo)
    tampered = receipt.model_copy(update={"proposed_action": Outcome.ROUTE_TO_FULFILMENT})
    assert policies.verify_receipt(tampered, request, evidence, repo) == VerificationStatus.REJECTED


# Codex P1 #1 confirmed reproductions: receipts that previously "verified".


def test_invented_check_receipt_is_rejected(repo: FixtureRepository) -> None:
    # Reproduction A: a single invented check with fabricated policy metadata.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    forged = DecisionReceipt(
        request_id="FIN-003",
        workflow=Workflow.FINANCE,
        checks=(
            CheckRecord(
                check_id="ARBITRARY", label="x", status=CheckStatus.PASS, policy_reference="x"
            ),
        ),
        evidence=(),
        coverage=Coverage(required=1, accounted_for=1, passed=1, failed=0, blocked=0),
        allowed_outcome=Outcome.MARK_READY_FOR_PROCESSING,
        proposed_action=Outcome.MARK_READY_FOR_PROCESSING,
        policy_id="FORGED",
        policy_version="9.9.9",
        policy_content_hash="0000",
        fixture_version="0000",
    )
    assert policies.verify_receipt(forged, request, evidence, repo) == VerificationStatus.REJECTED


def test_real_checks_with_wrong_allowed_outcome_is_rejected(repo: FixtureRepository) -> None:
    # Reproduction B: start from the authoritative FIN-003 receipt, flip one check
    # to fail but keep mark_ready_for_processing. Re-verification must reject.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    flipped = tuple(
        c.model_copy(update={"status": CheckStatus.FAIL})
        if c.check_id == policies.FIN_SUPPLIER_ACTIVE
        else c
        for c in receipt.checks
    )
    tampered = receipt.model_copy(update={"checks": flipped})
    assert policies.verify_receipt(tampered, request, evidence, repo) == VerificationStatus.REJECTED


def test_verification_rejects_mismatched_request(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    other = repo.get_request("FIN-001")
    other_evidence = repo.collect_case_evidence("FIN-001")
    assert (
        policies.verify_receipt(receipt, other, other_evidence, repo) == VerificationStatus.REJECTED
    )


# Codex P1 #2: a verified receipt's canonical content is immutable; tampering via
# model_copy produces a stale status that re-verification rejects.


def test_verified_receipt_is_frozen(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    with pytest.raises(ValidationError):
        receipt.proposed_action = Outcome.ESCALATE_DUPLICATE  # type: ignore[misc]


@pytest.mark.parametrize(
    "tamper",
    [
        {"proposed_action": Outcome.ESCALATE_DUPLICATE},
        {"allowed_outcome": Outcome.ESCALATE_DUPLICATE},
        {"coverage": Coverage(required=6, accounted_for=1, passed=1, failed=0, blocked=0)},
        {"evidence": ()},
        {"policy_id": "FORGED"},
        {"policy_version": "9.9.9"},
        {"policy_content_hash": "0000"},
        {"fixture_version": "0000"},
    ],
)
def test_model_copy_tampering_fails_reverification(repo: FixtureRepository, tamper) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    assert receipt.verification_status == VerificationStatus.VERIFIED
    tampered = receipt.model_copy(update=tamper)
    # The stale stored status must never be trusted; re-verification rejects it.
    assert policies.verify_receipt(tampered, request, evidence, repo) == VerificationStatus.REJECTED


# -- snapshot / version provenance (Codex P1 #8) --------------------------- #


def _fixture_copy(dest) -> None:
    src = config.data_dir()
    for name in (
        config.REQUESTS_FILE,
        config.FINANCE_FILE,
        config.IDENTITY_FILE,
        config.POLICIES_FILE,
        config.EXPECTED_RESULTS_FILE,
    ):
        shutil.copy(src / name, dest / name)


def test_version_identifiers_bound_to_snapshot(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(request, evidence, repo)
    assert receipt.policy_version == "1.0.0"
    # Hashes come from the snapshot that supplied the evaluation, not a path re-read.
    assert receipt.policy_content_hash == repo.catalogue.content_hash
    assert receipt.fixture_version == repo.fixture_version


def test_receipt_rejected_against_changed_policy_snapshot(
    repo: FixtureRepository, tmp_path
) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    # Build an alternate snapshot with a bumped policy version + changed label.
    _fixture_copy(tmp_path)
    policy = json.loads((tmp_path / config.POLICIES_FILE).read_text(encoding="utf-8"))
    policy["finance"]["version"] = "2.0.0"
    policy["finance"]["checks"][0]["label"] = "Changed label"
    (tmp_path / config.POLICIES_FILE).write_text(json.dumps(policy), encoding="utf-8")
    alt = FixtureRepository(tmp_path)
    # The canonical receipt must not verify against the alternate policy snapshot.
    assert policies.verify_receipt(receipt, request, evidence, alt) == VerificationStatus.REJECTED


def test_receipt_rejected_against_changed_fixture_snapshot(
    repo: FixtureRepository, tmp_path
) -> None:
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    _fixture_copy(tmp_path)
    finance = json.loads((tmp_path / config.FINANCE_FILE).read_text(encoding="utf-8"))
    for po in finance["purchase_orders"]:
        if po["purchase_order_id"] == "PO-2102":
            po["amount_minor"] = 999999
    (tmp_path / config.FINANCE_FILE).write_text(json.dumps(finance), encoding="utf-8")
    alt = FixtureRepository(tmp_path)
    assert alt.fixture_version != repo.fixture_version
    assert policies.verify_receipt(receipt, request, evidence, alt) == VerificationStatus.REJECTED


def test_loaded_snapshot_hash_stable_if_source_changes(tmp_path) -> None:
    _fixture_copy(tmp_path)
    repo = FixtureRepository(tmp_path)
    original = repo.fixture_version
    # Change the file on disk AFTER loading.
    finance = json.loads((tmp_path / config.FINANCE_FILE).read_text(encoding="utf-8"))
    finance["purchase_orders"][0]["amount_minor"] = 1
    (tmp_path / config.FINANCE_FILE).write_text(json.dumps(finance), encoding="utf-8")
    # The loaded snapshot keeps its identity; a fresh load reflects the change.
    assert repo.fixture_version == original
    assert FixtureRepository(tmp_path).fixture_version != original


# -- retrieval-ledger consistency (Codex P1 #9) ---------------------------- #


def _tamper_retrieval(evidence, record_type, **updates):
    retrieval = tuple(
        e.model_copy(update=updates) if e.record_type == record_type else e
        for e in evidence.retrieval
    )
    return evidence.model_copy(update={"retrieval": retrieval})


def test_retrieval_claiming_present_record_absent_is_rejected(repo: FixtureRepository) -> None:
    # Reproduction A: typed PO-2102 present, but retrieval claims it is ABSENT.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    bad = _tamper_retrieval(evidence, "purchase_order", status=EvidenceStatus.ABSENT)
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(
            request, bad, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
        )


def test_retrieval_claiming_other_record_retrieved_is_rejected(repo: FixtureRepository) -> None:
    # Reproduction B: retrieval claims PO-2090 (another case's PO) was retrieved.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    bad = _tamper_retrieval(evidence, "purchase_order", record_id="PO-2090")
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(
            request, bad, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
        )


def test_contradictory_retrieval_receipt_fails_verification(repo: FixtureRepository) -> None:
    # A forged receipt carrying a contradictory ledger must not verify.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    good = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    bad = _tamper_retrieval(evidence, "purchase_order", status=EvidenceStatus.ABSENT)
    forged = good.model_copy(update={"evidence": bad.retrieval})
    assert policies.verify_receipt(forged, request, bad, repo) == VerificationStatus.REJECTED


def test_it_retrieval_claiming_present_licence_absent_is_rejected(repo: FixtureRepository) -> None:
    request = repo.get_request("IT-001")
    evidence = repo.collect_case_evidence("IT-001")
    bad = _tamper_retrieval(evidence, "licence", status=EvidenceStatus.ABSENT)
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(request, bad, repo, proposed_action=Outcome.ROUTE_TO_FULFILMENT)


def test_it_retrieval_claiming_empty_approval_retrieved_is_rejected(
    repo: FixtureRepository,
) -> None:
    # IT-004 has no approval; a ledger claiming the approval lookup RETRIEVED lies.
    request = repo.get_request("IT-004")
    evidence = repo.collect_case_evidence("IT-004")
    bad = _tamper_retrieval(evidence, "manager_approval", status=EvidenceStatus.RETRIEVED)
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(request, bad, repo, proposed_action=Outcome.REQUEST_MANAGER_APPROVAL)


# -- snapshot binding of request + typed evidence (Codex P1 #8 residual) ---- #
#
# build_receipt / verify_receipt stamp version hashes from the snapshot, but the
# request and typed evidence must *also* be bound to that snapshot, or stale /
# modified / foreign data can be stamped with (or verified under) another
# snapshot's provenance. These tests cover both entry points; the binding is by
# value (not record ID, supplied hash, object identity or resulting outcome).


def _changed_fixture_snapshot(dest, mutate) -> FixtureRepository:
    """Copy the canonical fixtures into ``dest``, mutate ``finance.json`` via
    ``mutate(finance_dict)``, and load the result as an independent snapshot."""
    _fixture_copy(dest)
    finance = json.loads((dest / config.FINANCE_FILE).read_text(encoding="utf-8"))
    mutate(finance)
    (dest / config.FINANCE_FILE).write_text(json.dumps(finance), encoding="utf-8")
    return FixtureRepository(dest)


def test_matching_snapshot_binding_accepts_equivalent_objects(repo: FixtureRepository) -> None:
    # Valid matching-snapshot construction and verification, including fresh,
    # equal-but-distinct request/evidence objects (binding is by value).
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    assert receipt.verification_status == VerificationStatus.VERIFIED

    evidence2 = repo.collect_case_evidence("FIN-003")
    assert evidence2 is not evidence
    assert policies.verify_receipt(receipt, request, evidence2, repo) == VerificationStatus.VERIFIED


def test_it_matching_snapshot_binding_verifies(repo: FixtureRepository) -> None:
    request = repo.get_request("IT-001")
    evidence = repo.collect_case_evidence("IT-001")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.ROUTE_TO_FULFILMENT
    )
    assert receipt.verification_status == VerificationStatus.VERIFIED
    assert policies.verify_receipt(receipt, request, evidence, repo) == VerificationStatus.VERIFIED


def test_stale_typed_evidence_rejected_on_build(repo: FixtureRepository, tmp_path) -> None:
    # Reproduction 1: snapshot A's evidence (changed PO amount) stamped under the
    # current snapshot (repo) must be refused at construction.
    def bump_po(finance):
        for po in finance["purchase_orders"]:
            if po["purchase_order_id"] == "PO-2102":
                po["amount_minor"] = 123456

    snap_a = _changed_fixture_snapshot(tmp_path, bump_po)
    request_a = snap_a.get_request("FIN-003")  # requests.json unchanged → equal request
    evidence_a = snap_a.collect_case_evidence("FIN-003")  # carries the stale PO amount
    assert evidence_a.purchase_order != repo.collect_case_evidence("FIN-003").purchase_order
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(request_a, evidence_a, repo)


def test_old_receipt_with_replaced_fixture_hash_rejected(repo: FixtureRepository, tmp_path) -> None:
    # Reproduction 3: a receipt built against snapshot A, with its fixture hash
    # swapped for the current snapshot's, must not reverify once the stale A
    # evidence is supplied against the current snapshot.
    def bump_po(finance):
        for po in finance["purchase_orders"]:
            if po["purchase_order_id"] == "PO-2102":
                po["amount_minor"] = 123456

    snap_a = _changed_fixture_snapshot(tmp_path, bump_po)
    request_a = snap_a.get_request("FIN-003")
    evidence_a = snap_a.collect_case_evidence("FIN-003")
    # Snapshot A's PO amount no longer matches the invoice → clarification there.
    receipt_a = policies.build_receipt(
        request_a, evidence_a, snap_a, proposed_action=Outcome.REQUEST_CLARIFICATION
    )
    forged = receipt_a.model_copy(update={"fixture_version": repo.fixture_version})
    assert policies.verify_receipt(forged, request_a, evidence_a, repo) == (
        VerificationStatus.REJECTED
    )


def test_stale_request_rejected_on_both_paths(repo: FixtureRepository) -> None:
    # Reproduction 2: a modified trusted request (changed invoice amount) supplied
    # with current evidence must be refused on build and fail verification.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    stale_inputs = request.finance_inputs.model_copy(
        update={"amount_minor": request.finance_inputs.amount_minor + 500}
    )
    stale_request = request.model_copy(update={"finance_inputs": stale_inputs})

    # Build path: without binding this would silently produce a (different) receipt.
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(stale_request, evidence, repo)

    # Verify path: a genuine receipt must not verify against the stale request.
    good = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    assert policies.verify_receipt(good, stale_request, evidence, repo) == (
        VerificationStatus.REJECTED
    )


def test_binding_rejects_modified_record_retaining_identifier(repo: FixtureRepository) -> None:
    # A typed record whose IDENTIFIER is unchanged but whose content differs must
    # be rejected — binding does not merely compare record IDs.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    stale_po = evidence.purchase_order.model_copy(
        update={"amount_minor": evidence.purchase_order.amount_minor + 1}
    )
    assert stale_po.purchase_order_id == evidence.purchase_order.purchase_order_id
    stale = evidence.model_copy(update={"purchase_order": stale_po})
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(
            request, stale, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
        )


def test_binding_rejects_stale_record_with_same_outcome(repo: FixtureRepository) -> None:
    # Modify a field no check reads (supplier name): the outcome is identical, yet
    # the typed record no longer matches the snapshot. Binding must still reject —
    # it does not compare resulting policy outcomes.
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    baseline = policies.evaluate(request, evidence, repo.catalogue).allowed_outcome
    stale_supplier = evidence.supplier.model_copy(
        update={"name": evidence.supplier.name + " (stale)"}
    )
    stale = evidence.model_copy(update={"supplier": stale_supplier})
    # The stale evidence still evaluates to the same outcome...
    assert policies.evaluate(request, stale, repo.catalogue).allowed_outcome == baseline
    # ...but construction is refused because the record is not the snapshot's.
    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(request, stale, repo, proposed_action=baseline)


def test_it_stale_typed_evidence_rejected_on_both_paths(repo: FixtureRepository) -> None:
    # Equivalent snapshot-binding protection for IT cases, on build and verify.
    request = repo.get_request("IT-001")
    evidence = repo.collect_case_evidence("IT-001")
    stale_employee = evidence.employee.model_copy(
        update={"role": evidence.employee.role + "-stale"}
    )
    assert stale_employee.employee_id == evidence.employee.employee_id
    stale = evidence.model_copy(update={"employee": stale_employee})

    with pytest.raises(policies.EvidenceIntegrityError):
        policies.build_receipt(request, stale, repo, proposed_action=Outcome.ROUTE_TO_FULFILMENT)

    good = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.ROUTE_TO_FULFILMENT
    )
    assert policies.verify_receipt(good, request, stale, repo) == VerificationStatus.REJECTED


def test_verify_fails_safely_for_request_absent_from_snapshot(repo: FixtureRepository) -> None:
    # Invalid snapshot combination: a receipt/request for an ID the snapshot does
    # not contain must REJECT, not raise (fail safely).
    request = repo.get_request("FIN-003")
    evidence = repo.collect_case_evidence("FIN-003")
    receipt = policies.build_receipt(
        request, evidence, repo, proposed_action=Outcome.MARK_READY_FOR_PROCESSING
    )
    unknown_id = "FIN-999"
    foreign_request = request.model_copy(update={"request_id": unknown_id})
    foreign_receipt = receipt.model_copy(update={"request_id": unknown_id})
    assert policies.verify_receipt(foreign_receipt, foreign_request, evidence, repo) == (
        VerificationStatus.REJECTED
    )
