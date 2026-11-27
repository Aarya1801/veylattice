"""Strict validation and immutability tests for the domain models."""

import pytest
from pydantic import ValidationError

from veylattice.models import (
    IT_OUTCOMES,
    BusinessRequest,
    EvidenceStatus,
    FinanceCaseInputs,
    LicenceRecord,
    Outcome,
    PurchaseOrder,
    RetrievalEvidence,
    SoftwareCatalogueItem,
    Supplier,
    Workflow,
    outcomes_for,
)


def test_record_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        Supplier(supplier_id="SUP-1", name="X", status="active", unexpected="nope")


def test_record_rejects_invalid_status() -> None:
    with pytest.raises(ValidationError):
        Supplier(supplier_id="SUP-1", name="X", status="archived")


def test_record_is_frozen() -> None:
    supplier = Supplier(supplier_id="SUP-1", name="X", status="active")
    with pytest.raises(ValidationError):
        supplier.status = "inactive"  # type: ignore[misc]


def test_purchase_order_rejects_negative_amount() -> None:
    with pytest.raises(ValidationError):
        PurchaseOrder(
            purchase_order_id="PO-1", supplier_id="SUP-1", amount_minor=-1, currency="AUD"
        )


def test_currency_pattern_enforced() -> None:
    with pytest.raises(ValidationError):
        PurchaseOrder(
            purchase_order_id="PO-1", supplier_id="SUP-1", amount_minor=10, currency="aud"
        )


def test_licence_used_cannot_exceed_total() -> None:
    with pytest.raises(ValidationError):
        LicenceRecord(software_id="SW-1", total_seats=2, used_seats=3)


def test_licence_available_seats() -> None:
    licence = LicenceRecord(software_id="SW-1", total_seats=5, used_seats=2)
    assert licence.available_seats == 3


def test_business_request_requires_matching_inputs() -> None:
    # Finance workflow without finance_inputs is invalid.
    with pytest.raises(ValidationError):
        BusinessRequest(
            request_id="FIN-X",
            workflow=Workflow.FINANCE,
            subject="s",
            department="Finance",
            request_text="t",
            allowed_references={},
        )


def test_business_request_rejects_mismatched_inputs() -> None:
    # IT workflow supplied with finance_inputs is invalid.
    with pytest.raises(ValidationError):
        BusinessRequest(
            request_id="IT-X",
            workflow=Workflow.IT,
            subject="s",
            department="IT",
            request_text="t",
            allowed_references={},
            finance_inputs=FinanceCaseInputs(
                invoice_id="INV-1",
                supplier_ref="SUP-1",
                po_ref="PO-1",
                amount_minor=1,
                currency="AUD",
            ),
        )


def test_outcome_sets_are_disjoint_and_cover_workflow() -> None:
    assert outcomes_for(Workflow.IT) == IT_OUTCOMES
    assert Outcome.MARK_READY_FOR_PROCESSING in outcomes_for(Workflow.FINANCE)
    assert Outcome.ROUTE_TO_FULFILMENT not in outcomes_for(Workflow.FINANCE)
    assert outcomes_for(Workflow.FINANCE).isdisjoint(outcomes_for(Workflow.IT))


# -- strict scalar validation (no silent type coercion) -------------------- #


@pytest.mark.parametrize("bad", [True, "485000", 1.5])
def test_amount_rejects_non_int(bad) -> None:
    with pytest.raises(ValidationError):
        PurchaseOrder(
            purchase_order_id="PO-1", supplier_id="SUP-1", amount_minor=bad, currency="AUD"
        )


def test_seat_count_rejects_bool() -> None:
    with pytest.raises(ValidationError):
        LicenceRecord(software_id="SW-1", total_seats=5, used_seats=True)


@pytest.mark.parametrize("bad", [1, "true"])
def test_approved_flag_rejects_non_bool(bad) -> None:
    with pytest.raises(ValidationError):
        SoftwareCatalogueItem(
            software_id="SW-1", name="x", approved=bad, eligible_roles=["Engineering"]
        )


def test_identifier_rejects_non_string() -> None:
    with pytest.raises(ValidationError):
        Supplier(supplier_id=123, name="x", status="active")


def test_valid_json_types_still_load() -> None:
    # Integer money, boolean flag and list->tuple conversion must still work.
    po = PurchaseOrder(
        purchase_order_id="PO-1", supplier_id="SUP-1", amount_minor=485000, currency="AUD"
    )
    assert po.amount_minor == 485000
    sw = SoftwareCatalogueItem(
        software_id="SW-1", name="x", approved=True, eligible_roles=["Engineering"]
    )
    assert sw.eligible_roles == ("Engineering",)


def test_retrieval_evidence_distinguishes_states() -> None:
    absent = RetrievalEvidence(
        record_type="purchase_order", record_id="PO-9", status=EvidenceStatus.ABSENT, source="x"
    )
    no_ref = RetrievalEvidence(
        record_type="purchase_order", record_id=None, status=EvidenceStatus.NO_REFERENCE, source="x"
    )
    found = RetrievalEvidence(
        record_type="supplier", record_id="SUP-1", status=EvidenceStatus.RETRIEVED, source="x"
    )
    not_requested = RetrievalEvidence(
        record_type="supplier", record_id="SUP-2", status=EvidenceStatus.NOT_REQUESTED, source="x"
    )
    assert found.found is True
    assert absent.found is False
    assert no_ref.found is False
    assert no_ref.record_id is None
    # An empty lookup (ABSENT) is distinguishable from one never executed.
    assert absent.status != not_requested.status


@pytest.mark.parametrize(
    "status", [EvidenceStatus.RETRIEVED, EvidenceStatus.ABSENT, EvidenceStatus.NOT_REQUESTED]
)
def test_evidence_requires_record_id(status) -> None:
    with pytest.raises(ValidationError):
        RetrievalEvidence(record_type="supplier", record_id=None, status=status, source="x")


def test_no_reference_evidence_must_not_carry_record_id() -> None:
    with pytest.raises(ValidationError):
        RetrievalEvidence(
            record_type="supplier",
            record_id="SUP-1",
            status=EvidenceStatus.NO_REFERENCE,
            source="x",
        )
