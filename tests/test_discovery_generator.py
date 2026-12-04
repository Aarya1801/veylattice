"""Tests for the seeded synthetic discovery dataset generator (Phase 5.5B).

Deterministic generation, documented per-entity counts, and — critically — the
isolation of the independent truth manifest from every scan-visible byte.
"""

import json

import pytest

from veylattice import config
from veylattice.discovery import detectors, generator
from veylattice.discovery.generator import (
    N_INVOICE_HISTORY,
    N_INVOICES,
    N_PURCHASE_ORDERS,
    N_SUPPLIERS,
    TOTAL_RECORDS,
)

PINNED_DATE = "2026-12-01"
SEED = 20261204


def test_generation_is_byte_identical_for_same_arguments() -> None:
    a = generator.generate(seed=SEED, version="t", reference_date=PINNED_DATE)
    b = generator.generate(seed=SEED, version="t", reference_date=PINNED_DATE)
    assert a.dataset.to_json_bytes() == b.dataset.to_json_bytes()
    assert a.dataset.content_hash == b.dataset.content_hash
    assert a.dataset.dataset_version == b.dataset.dataset_version


def test_different_seed_changes_content_hash_and_version() -> None:
    a = generator.generate(seed=SEED, version="t", reference_date=PINNED_DATE)
    b = generator.generate(seed=SEED + 1, version="t", reference_date=PINNED_DATE)
    assert a.dataset.content_hash != b.dataset.content_hash
    assert a.dataset.dataset_version != b.dataset.dataset_version


def test_dataset_version_binds_to_content_hash() -> None:
    result = generator.generate(seed=SEED, version="pinned", reference_date=PINNED_DATE)
    ds = result.dataset
    assert ds.dataset_version == f"pinned+{ds.content_hash[:16]}"


def test_documented_record_counts() -> None:
    ds = generator.generate(seed=SEED).dataset
    counts = ds.record_counts
    assert counts["suppliers"] == N_SUPPLIERS == 400
    assert counts["purchase_orders"] == N_PURCHASE_ORDERS == 3_000
    assert counts["invoices"] == N_INVOICES == 5_000
    assert counts["invoice_history"] == N_INVOICE_HISTORY == 1_600
    assert counts["total"] == TOTAL_RECORDS == 10_000


def test_invalid_reference_date_rejected() -> None:
    with pytest.raises(ValueError):
        generator.generate(seed=SEED, reference_date="not-a-date")


def test_generated_identifiers_and_names_are_fictitious() -> None:
    ds = generator.generate(seed=SEED).dataset
    assert all(s.supplier_id.startswith("DSCSUP-") for s in ds.suppliers)
    assert all(s.name.startswith("Synthetic Supplier ") for s in ds.suppliers)
    assert all(i.invoice_id.startswith("DSCINV-") for i in ds.invoices)
    assert all(p.purchase_order_id.startswith("DSCPO-") for p in ds.purchase_orders)


def test_records_are_sorted_for_stable_serialisation() -> None:
    ds = generator.generate(seed=SEED).dataset
    invoice_ids = [i.invoice_id for i in ds.invoices]
    assert invoice_ids == sorted(invoice_ids)


def test_manifest_is_isolated_from_scan_input() -> None:
    """The ground-truth manifest must never appear inside the scan-visible bytes."""
    result = generator.generate(seed=SEED)
    dataset_bytes = result.dataset.to_json_bytes()
    document = json.loads(dataset_bytes)

    # No manifest/label structures leak into the dataset document.
    assert "labels" not in document
    assert "manifest" not in document

    # No label string nor the planted invoice ids-with-labels marker appears.
    text = dataset_bytes.decode("utf-8")
    for label_value in result.manifest.labels.values():
        assert label_value.label not in text
    assert "expected_flagged" not in text
    assert "expected_supported" not in text


def test_manifest_labels_cover_every_planted_cohort() -> None:
    result = generator.generate(seed=SEED)
    summary = result.manifest.summary()
    assert summary["amount_discrepancy_supported"] == 40
    assert summary["amount_discrepancy_lead_inactive_supplier"] == 10
    assert summary["amount_discrepancy_lead_currency"] == 10
    assert summary["amount_discrepancy_lead_duplicate"] == 10
    assert summary["amount_discrepancy_lead_po_supplier_mismatch"] == 10
    assert summary["missing_po"] == 15
    assert summary["benign_currency_only"] == 15


def test_write_to_dir_round_trips(tmp_path) -> None:
    result = generator.generate(seed=SEED)
    paths = generator.write_to_dir(result, tmp_path)
    dataset_file = paths["dataset"]
    manifest_file = paths["manifest"]

    assert dataset_file.name == config.SYNTHETIC_DATASET_FILE
    assert manifest_file.name == config.SYNTHETIC_MANIFEST_FILE

    # Dataset bytes are exactly the pinned canonical bytes.
    assert dataset_file.read_bytes() == result.dataset.to_json_bytes()

    # Manifest is a separate file; the dataset file carries no labels.
    dataset_doc = json.loads(dataset_file.read_text(encoding="utf-8"))
    manifest_doc = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert "labels" not in dataset_doc
    assert manifest_doc["labels"]
    assert manifest_doc["dataset_version"] == result.dataset.dataset_version


def test_synthetic_dir_override(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("VEYLATTICE_SYNTHETIC_DIR", str(tmp_path))
    assert config.synthetic_data_dir() == tmp_path.resolve()


def test_reg_finding4_inactive_supplier_cohort_not_confounded() -> None:
    """Finding 4: the inactive-supplier lead cohort must not be confounded by a
    PO-ownership, currency or duplicate failure — the supplier's inactive status is
    the only additional policy failure beyond the amount mismatch."""
    result = generator.generate(seed=SEED)
    ds = result.dataset
    po_by_id = {p.purchase_order_id: p for p in ds.purchase_orders}
    sup_by_id = {s.supplier_id: s for s in ds.suppliers}
    inv_by_id = {i.invoice_id: i for i in ds.invoices}
    paid = {(h.invoice_id, h.supplier_id) for h in ds.invoice_history if h.status == "paid"}

    cohort = [
        key
        for key, value in result.manifest.labels.items()
        if value.label == "amount_discrepancy_lead_inactive_supplier"
    ]
    assert len(cohort) == 10
    for inv_id in cohort:
        invoice = inv_by_id[inv_id]
        po = po_by_id[invoice.po_ref]
        assert sup_by_id[invoice.supplier_id].status == "inactive"
        assert po.supplier_id == invoice.supplier_id  # PO genuinely belongs to the supplier
        assert po.currency == invoice.currency  # no currency confound
        assert invoice.amount_minor != po.amount_minor  # the intended amount mismatch
        assert (inv_id, invoice.supplier_id) not in paid  # no duplicate-paid confound

    # And the detector still classifies them as leads (supported=False).
    scanned = detectors.scan(ds, detected_at=f"{PINNED_DATE}T00:00:00+00:00")
    findings = {f.stable_source_key: f for f in scanned}
    for inv_id in cohort:
        assert findings[inv_id].supported is False
