"""Tests for the invoice amount-discrepancy detector (Phase 5.5B vertical slice).

Covers the exact-equality semantics (no invented tolerance), the missing-PO
exclusion, benign near-misses, the supported-vs-lead determination proven by the
unchanged v1.1 policy engine (finding 8), fingerprint stability, and precision
against the independent truth manifest.
"""

from veylattice.discovery import detectors, generator
from veylattice.discovery.generator import (
    GeneratedDataset,
    SourceInvoice,
)
from veylattice.models import InvoiceHistoryEntry, PurchaseOrder, Supplier

TS = "2026-12-01T00:00:00+00:00"
SEED = 20261204


def _dataset(
    *,
    suppliers,
    purchase_orders,
    invoices,
    invoice_history=(),
    dataset_version="test+0000000000000000",
) -> GeneratedDataset:
    """Build a minimal pinned dataset directly for targeted detector tests."""
    return GeneratedDataset(
        version="test",
        generator_version="1",
        seed=1,
        reference_date="2026-12-01",
        content_hash="0" * 64,
        dataset_version=dataset_version,
        suppliers=tuple(suppliers),
        purchase_orders=tuple(purchase_orders),
        invoices=tuple(invoices),
        invoice_history=tuple(invoice_history),
    )


def _supplier(sid="DSCSUP-00001", status="active") -> Supplier:
    return Supplier(supplier_id=sid, name=f"Synthetic Supplier {sid}", status=status)


def _po(
    pid="DSCPO-00001", supplier_id="DSCSUP-00001", amount=100_000, currency="AUD"
) -> PurchaseOrder:
    return PurchaseOrder(
        purchase_order_id=pid, supplier_id=supplier_id, amount_minor=amount, currency=currency
    )


def _invoice(
    iid="DSCINV-00001",
    supplier_id="DSCSUP-00001",
    po_ref="DSCPO-00001",
    amount=100_000,
    currency="AUD",
) -> SourceInvoice:
    return SourceInvoice(
        invoice_id=iid,
        supplier_id=supplier_id,
        po_ref=po_ref,
        amount_minor=amount,
        currency=currency,
    )


# -- core semantics ------------------------------------------------------- #


def test_exact_match_is_not_flagged() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000)],
        invoices=[_invoice(amount=100_000)],
    )
    assert detectors.scan(ds, detected_at=TS) == ()


def test_amount_inequality_is_flagged_as_supported() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000)],
        invoices=[_invoice(amount=120_000)],
    )
    findings = detectors.scan(ds, detected_at=TS)
    assert len(findings) == 1
    f = findings[0]
    assert f.category == "amount_discrepancy"
    assert f.supported is True
    assert f.observed_values["invoice_amount_minor"] == 120_000
    assert f.observed_values["purchase_order_amount_minor"] == 100_000
    assert f.observed_values["difference_minor"] == 20_000
    assert set(f.evidence_refs) == {"DSCINV-00001", "DSCPO-00001"}


def test_one_minor_unit_difference_is_flagged_no_tolerance() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000)],
        invoices=[_invoice(amount=100_001)],
    )
    findings = detectors.scan(ds, detected_at=TS)
    assert len(findings) == 1
    assert findings[0].observed_values["difference_minor"] == 1


def test_missing_po_is_not_an_amount_discrepancy() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000)],
        invoices=[_invoice(iid="DSCINV-00002", po_ref="DSCPO-ABSENT", amount=999_999)],
    )
    assert detectors.scan(ds, detected_at=TS) == ()


# -- supported vs lead (finding 8 — proven by the v1.1 policy engine) ------ #


def test_inactive_supplier_mismatch_is_lead_not_supported() -> None:
    ds = _dataset(
        suppliers=[_supplier(status="inactive")],
        purchase_orders=[_po(amount=100_000)],
        invoices=[_invoice(amount=120_000)],
    )
    findings = detectors.scan(ds, detected_at=TS)
    assert len(findings) == 1
    assert findings[0].supported is False  # escalate_finance_review takes precedence


def test_currency_mismatch_is_lead_not_supported() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000, currency="AUD")],
        invoices=[_invoice(amount=120_000, currency="USD")],
    )
    findings = detectors.scan(ds, detected_at=TS)
    assert len(findings) == 1
    assert findings[0].supported is False


def test_duplicate_paid_invoice_is_lead_not_supported() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000)],
        invoices=[_invoice(iid="DSCINV-00009", amount=120_000)],
        invoice_history=[
            InvoiceHistoryEntry(
                invoice_id="DSCINV-00009",
                supplier_id="DSCSUP-00001",
                amount_minor=120_000,
                currency="AUD",
                status="paid",
            )
        ],
    )
    findings = detectors.scan(ds, detected_at=TS)
    assert len(findings) == 1
    assert findings[0].supported is False  # escalate_duplicate takes precedence


def test_po_belongs_to_other_supplier_is_lead_not_supported() -> None:
    ds = _dataset(
        suppliers=[_supplier("DSCSUP-00001"), _supplier("DSCSUP-00002")],
        purchase_orders=[_po(pid="DSCPO-00001", supplier_id="DSCSUP-00002", amount=100_000)],
        invoices=[_invoice(supplier_id="DSCSUP-00001", po_ref="DSCPO-00001", amount=120_000)],
    )
    findings = detectors.scan(ds, detected_at=TS)
    assert len(findings) == 1
    assert findings[0].supported is False  # PO ownership failure takes precedence


# -- benign near-misses --------------------------------------------------- #


def test_currency_only_difference_with_equal_amount_is_not_flagged() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000, currency="AUD")],
        invoices=[_invoice(amount=100_000, currency="USD")],
    )
    assert detectors.scan(ds, detected_at=TS) == ()


def test_recurring_matching_invoices_are_not_flagged() -> None:
    ds = _dataset(
        suppliers=[_supplier()],
        purchase_orders=[_po(amount=100_000)],
        invoices=[
            _invoice(iid="DSCINV-00001", amount=100_000),
            _invoice(iid="DSCINV-00002", amount=100_000),
            _invoice(iid="DSCINV-00003", amount=100_000),
        ],
    )
    assert detectors.scan(ds, detected_at=TS) == ()


# -- fingerprint / determinism -------------------------------------------- #


def test_findings_are_sorted_and_fingerprints_stable() -> None:
    ds = generator.generate(seed=SEED).dataset
    a = detectors.scan(ds, detected_at=TS)
    b = detectors.scan(ds, detected_at="2027-01-01T00:00:00+00:00")
    # Order is stable by source key; identity (fingerprint/finding_id) is stable and
    # independent of the detected_at timestamp.
    assert [f.stable_source_key for f in a] == sorted(f.stable_source_key for f in a)
    assert [f.fingerprint for f in a] == [f.fingerprint for f in b]
    assert [f.finding_id for f in a] == [f.finding_id for f in b]


def test_fingerprint_changes_with_dataset_version() -> None:
    a = detectors.scan(
        _dataset(
            suppliers=[_supplier()],
            purchase_orders=[_po(amount=100_000)],
            invoices=[_invoice(amount=120_000)],
            dataset_version="v1+aaaaaaaaaaaaaaaa",
        ),
        detected_at=TS,
    )
    b = detectors.scan(
        _dataset(
            suppliers=[_supplier()],
            purchase_orders=[_po(amount=100_000)],
            invoices=[_invoice(amount=120_000)],
            dataset_version="v2+bbbbbbbbbbbbbbbb",
        ),
        detected_at=TS,
    )
    assert a[0].fingerprint != b[0].fingerprint


# -- precision against the independent manifest --------------------------- #


def test_precision_against_truth_manifest() -> None:
    result = generator.generate(seed=SEED)
    findings = detectors.scan(result.dataset, detected_at=TS)
    flagged = {f.stable_source_key for f in findings}
    supported = {f.stable_source_key for f in findings if f.supported}

    manifest = result.manifest
    # Every planted amount-mismatch is flagged; nothing benign or missing-PO is.
    assert flagged == set(manifest.expected_flagged_keys())
    # The supported set is exactly the decisively-request_clarification cohort.
    assert supported == set(manifest.expected_supported_keys())

    benign_or_missing = {
        key for key, value in manifest.labels.items() if not value.expected_flagged
    }
    assert benign_or_missing.isdisjoint(flagged)
