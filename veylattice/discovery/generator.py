"""Reproducible seeded synthetic dataset for proactive discovery (offline only).

The generator produces a ~10,000-record synthetic finance dataset and, *separately*,
an independent truth manifest of the anomalies and benign near-misses it planted.
It is fully deterministic: the same ``(seed, version, reference_date)`` always yields
byte-identical dataset JSON and the same content hash. No network, API key, model or
real-world data is involved; every supplier name, id and amount is fictitious.

Isolation (ARCHITECTURE §4.7). The :class:`GeneratedDataset` returned here is the
only object a detector ever scans. The :class:`TruthManifest` of ground-truth labels
is returned as a *separate* value and must never be fed into a scan, tool, prompt or
UI — exactly as ``data/expected_results.json`` is isolated from the agent runtime.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from .. import config
from ..models import (
    CurrencyCode,
    InvoiceHistoryEntry,
    NonNegInt,
    PurchaseOrder,
    StrictStr,
    Supplier,
)

# Generator contract version — part of the hashed dataset identity, so changing the
# generation scheme deliberately produces a new ``dataset_version``.
GENERATOR_VERSION = "1"

# Documented per-entity record counts (sum = 10,000 source records).
N_SUPPLIERS = 400
N_PURCHASE_ORDERS = 3_000
N_INVOICES = 5_000
N_INVOICE_HISTORY = 1_600
TOTAL_RECORDS = N_SUPPLIERS + N_PURCHASE_ORDERS + N_INVOICES + N_INVOICE_HISTORY

# Planted anomaly / near-miss cohort sizes (deterministic, carved from the first
# invoices). The remaining invoices are benign exact matches (not flagged).
N_SUPPORTED = 40  # amount mismatch is the DECISIVE failure -> request_clarification
N_LEAD_INACTIVE = 10  # amount mismatch + inactive supplier -> escalate (lead)
N_LEAD_CURRENCY = 10  # amount mismatch + currency mismatch -> escalate (lead)
N_LEAD_DUPLICATE = 10  # amount mismatch + duplicate paid invoice -> escalate (lead)
N_LEAD_PO_MISMATCH = 10  # amount mismatch + PO belongs to another supplier (lead)
N_MISSING_PO = 15  # references a PO absent from the dataset (NOT an amount finding)
N_BENIGN_CURRENCY_ONLY = 15  # amount EQUAL but currency differs (must NOT be flagged)

CURRENCY = "AUD"
_ALT_CURRENCIES = ("USD", "EUR", "NZD", "GBP")


# --------------------------------------------------------------------------- #
# Dataset records and containers
# --------------------------------------------------------------------------- #


class SourceInvoice(BaseModel):
    """An invoice to be scanned against its linked purchase order.

    This is a v1.2 discovery source record (not a v1.1 fixture type). ``po_ref`` is
    the purchase-order identifier the invoice quotes; it may reference a PO that is
    absent from the dataset (the missing-PO escalation branch, not a discrepancy).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    invoice_id: StrictStr
    supplier_id: StrictStr
    po_ref: StrictStr
    amount_minor: NonNegInt
    currency: CurrencyCode


@dataclass(frozen=True)
class GeneratedDataset:
    """The immutable, version-pinned synthetic dataset (the sole scan input)."""

    version: str
    generator_version: str
    seed: int
    reference_date: str
    content_hash: str
    dataset_version: str
    suppliers: tuple[Supplier, ...]
    purchase_orders: tuple[PurchaseOrder, ...]
    invoices: tuple[SourceInvoice, ...]
    invoice_history: tuple[InvoiceHistoryEntry, ...]

    @property
    def record_counts(self) -> dict[str, int]:
        return {
            "suppliers": len(self.suppliers),
            "purchase_orders": len(self.purchase_orders),
            "invoices": len(self.invoices),
            "invoice_history": len(self.invoice_history),
            "total": (
                len(self.suppliers)
                + len(self.purchase_orders)
                + len(self.invoices)
                + len(self.invoice_history)
            ),
        }

    def to_json_bytes(self) -> bytes:
        """Canonical JSON bytes of the scan-visible dataset (never labels)."""
        return _canonical_json(_dataset_document(self))


@dataclass(frozen=True)
class ManifestLabel:
    """One ground-truth label for a planted record (keyed by invoice id)."""

    label: str
    expected_flagged: bool
    expected_supported: bool
    note: str


@dataclass(frozen=True)
class TruthManifest:
    """Independent ground truth — isolated from every scan input (ARCHITECTURE §4.7)."""

    dataset_version: str
    generator_version: str
    detector_target: str
    labels: dict[str, ManifestLabel]

    def expected_flagged_keys(self) -> frozenset[str]:
        return frozenset(k for k, v in self.labels.items() if v.expected_flagged)

    def expected_supported_keys(self) -> frozenset[str]:
        return frozenset(k for k, v in self.labels.items() if v.expected_supported)

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for value in self.labels.values():
            counts[value.label] = counts.get(value.label, 0) + 1
        return dict(sorted(counts.items()))


@dataclass(frozen=True)
class GenerationResult:
    """The paired output of :func:`generate`: the dataset and its isolated manifest."""

    dataset: GeneratedDataset
    manifest: TruthManifest


# --------------------------------------------------------------------------- #
# Canonicalisation + hashing
# --------------------------------------------------------------------------- #


def _canonical_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _dataset_records_document(
    *,
    version: str,
    seed: int,
    reference_date: str,
    suppliers: tuple[Supplier, ...],
    purchase_orders: tuple[PurchaseOrder, ...],
    invoices: tuple[SourceInvoice, ...],
    invoice_history: tuple[InvoiceHistoryEntry, ...],
) -> dict[str, Any]:
    """The payload hashed to derive the content hash (excludes the derived id)."""
    return {
        "generator_version": GENERATOR_VERSION,
        "version": version,
        "seed": seed,
        "reference_date": reference_date,
        "suppliers": [s.model_dump(mode="json") for s in suppliers],
        "purchase_orders": [p.model_dump(mode="json") for p in purchase_orders],
        "invoices": [i.model_dump(mode="json") for i in invoices],
        "invoice_history": [h.model_dump(mode="json") for h in invoice_history],
    }


def _dataset_document(dataset: GeneratedDataset) -> dict[str, Any]:
    """The on-disk document: the hashed records plus the derived version identity."""
    doc = _dataset_records_document(
        version=dataset.version,
        seed=dataset.seed,
        reference_date=dataset.reference_date,
        suppliers=dataset.suppliers,
        purchase_orders=dataset.purchase_orders,
        invoices=dataset.invoices,
        invoice_history=dataset.invoice_history,
    )
    doc["content_hash"] = dataset.content_hash
    doc["dataset_version"] = dataset.dataset_version
    doc["record_counts"] = dataset.record_counts
    return doc


def recompute_identity(dataset: GeneratedDataset) -> tuple[str, str]:
    """Recompute ``(content_hash, dataset_version)`` from a dataset's actual records.

    This never trusts the dataset object's claimed ``content_hash``/
    ``dataset_version``: it re-derives them from the exact records the object carries
    (the same canonicalisation :func:`generate` uses), so a caller cannot register a
    modified dataset under an unchanged claimed identity (review finding 2).
    """
    records_doc = _dataset_records_document(
        version=dataset.version,
        seed=dataset.seed,
        reference_date=dataset.reference_date,
        suppliers=dataset.suppliers,
        purchase_orders=dataset.purchase_orders,
        invoices=dataset.invoices,
        invoice_history=dataset.invoice_history,
    )
    content_hash = hashlib.sha256(_canonical_json(records_doc)).hexdigest()
    dataset_version = f"{dataset.version}+{content_hash[:16]}"
    return content_hash, dataset_version


def manifest_document(manifest: TruthManifest) -> dict[str, Any]:
    """Serialisable manifest document (kept in a separate file from the dataset)."""
    return {
        "dataset_version": manifest.dataset_version,
        "generator_version": manifest.generator_version,
        "detector_target": manifest.detector_target,
        "summary": manifest.summary(),
        "labels": {
            key: {
                "label": value.label,
                "expected_flagged": value.expected_flagged,
                "expected_supported": value.expected_supported,
                "note": value.note,
            }
            for key, value in sorted(manifest.labels.items())
        },
    }


# --------------------------------------------------------------------------- #
# Generation
# --------------------------------------------------------------------------- #


def write_to_dir(result: GenerationResult, directory: Path | str | None = None) -> dict[str, Path]:
    """Write the pinned dataset and its isolated manifest to ``directory``.

    The dataset (scan input) and the truth manifest (ground truth) are written to
    two **separate** files, so the manifest can be withheld from every scan/tool/UI
    path exactly as the oracle is. Returns the two paths. Offline file I/O only.
    """
    target = Path(directory) if directory is not None else config.synthetic_data_dir()
    target.mkdir(parents=True, exist_ok=True)
    dataset_path = target / config.SYNTHETIC_DATASET_FILE
    manifest_path = target / config.SYNTHETIC_MANIFEST_FILE
    dataset_path.write_bytes(result.dataset.to_json_bytes())
    manifest_path.write_bytes(_canonical_json(manifest_document(result.manifest)))
    return {"dataset": dataset_path, "manifest": manifest_path}


def _supplier_id(n: int) -> str:
    return f"DSCSUP-{n:05d}"


def _po_id(n: int) -> str:
    return f"DSCPO-{n:05d}"


def _history_id(n: int) -> str:
    return f"DSCHIST-{n:05d}"


def generate(
    seed: int = 20261204,
    version: str = "2026.12-slice",
    reference_date: str = "2026-12-01",
) -> GenerationResult:
    """Generate the pinned synthetic dataset and its isolated truth manifest.

    Deterministic: the same arguments always yield byte-identical dataset JSON, the
    same ``content_hash`` and the same ``dataset_version``. ``reference_date`` is an
    ISO date string (validated) recorded for provenance; it does not vary record
    values beyond being part of the hashed identity.
    """
    date.fromisoformat(reference_date)  # validate; raises ValueError on a bad date
    rng = random.Random(seed)

    suppliers = _generate_suppliers(rng)
    active_ids = [s.supplier_id for s in suppliers if s.status == "active"]
    inactive_ids = [s.supplier_id for s in suppliers if s.status == "inactive"]
    supplier_status = {s.supplier_id: s.status for s in suppliers}

    # Reserve one PO owned by each inactive supplier used in the inactive-supplier
    # lead cohort, so that cohort's only policy failure is the supplier status
    # itself — never a confounding PO-ownership mismatch (review finding 4).
    inactive_lead_suppliers = inactive_ids[:N_LEAD_INACTIVE]
    purchase_orders, inactive_lead_pos = _generate_purchase_orders(
        rng, active_ids, inactive_lead_suppliers
    )

    invoices, history, labels = _generate_invoices_and_history(
        rng,
        active_ids=active_ids,
        supplier_status=supplier_status,
        purchase_orders=purchase_orders,
        inactive_lead_pos=inactive_lead_pos,
    )

    _assert_inactive_cohort_clean(invoices, purchase_orders, supplier_status, history, labels)

    records_doc = _dataset_records_document(
        version=version,
        seed=seed,
        reference_date=reference_date,
        suppliers=suppliers,
        purchase_orders=purchase_orders,
        invoices=invoices,
        invoice_history=history,
    )
    content_hash = hashlib.sha256(_canonical_json(records_doc)).hexdigest()
    dataset_version = f"{version}+{content_hash[:16]}"

    dataset = GeneratedDataset(
        version=version,
        generator_version=GENERATOR_VERSION,
        seed=seed,
        reference_date=reference_date,
        content_hash=content_hash,
        dataset_version=dataset_version,
        suppliers=suppliers,
        purchase_orders=purchase_orders,
        invoices=invoices,
        invoice_history=history,
    )
    manifest = TruthManifest(
        dataset_version=dataset_version,
        generator_version=GENERATOR_VERSION,
        detector_target="finance.amount_discrepancy",
        labels=labels,
    )
    return GenerationResult(dataset=dataset, manifest=manifest)


def _assert_inactive_cohort_clean(
    invoices: tuple[SourceInvoice, ...],
    purchase_orders: tuple[PurchaseOrder, ...],
    supplier_status: dict[str, str],
    history: tuple[InvoiceHistoryEntry, ...],
    labels: dict[str, ManifestLabel],
) -> None:
    """Assert the inactive-supplier cohort has no confounding policy failure.

    The intended-and-only additional failures are the supplier's inactive status and
    the amount mismatch; a PO that belongs to another supplier, a currency mismatch
    or a duplicate-paid invoice would confound the label (review finding 4). Raises
    ``AssertionError`` at generation time if any confound is present.
    """
    po_by_id = {po.purchase_order_id: po for po in purchase_orders}
    paid = {(h.invoice_id, h.supplier_id) for h in history if h.status == "paid"}
    inv_by_id = {i.invoice_id: i for i in invoices}
    for inv_id, label in labels.items():
        if label.label != "amount_discrepancy_lead_inactive_supplier":
            continue
        invoice = inv_by_id[inv_id]
        po = po_by_id.get(invoice.po_ref)
        assert po is not None, f"{inv_id}: inactive-cohort PO absent"
        assert supplier_status.get(invoice.supplier_id) == "inactive", (
            f"{inv_id}: supplier is not inactive"
        )
        assert po.supplier_id == invoice.supplier_id, f"{inv_id}: PO belongs to another supplier"
        assert po.currency == invoice.currency, f"{inv_id}: currency confound"
        assert invoice.amount_minor != po.amount_minor, f"{inv_id}: expected an amount mismatch"
        assert (inv_id, invoice.supplier_id) not in paid, f"{inv_id}: duplicate-paid confound"


def _generate_suppliers(rng: random.Random) -> tuple[Supplier, ...]:
    suppliers: list[Supplier] = []
    for n in range(1, N_SUPPLIERS + 1):
        # ~6% inactive, chosen deterministically from the RNG stream.
        status = "inactive" if rng.random() < 0.06 else "active"
        suppliers.append(
            Supplier(
                supplier_id=_supplier_id(n),
                name=f"Synthetic Supplier {n:05d}",
                status=status,
            )
        )
    # Guarantee enough inactive suppliers exist for planting leads, deterministically.
    inactive_count = sum(1 for s in suppliers if s.status == "inactive")
    needed = N_LEAD_INACTIVE + 5
    if inactive_count < needed:
        patched = list(suppliers)
        for idx in range(needed - inactive_count):
            patched[idx] = patched[idx].model_copy(update={"status": "inactive"})
        suppliers = patched
    return tuple(suppliers)


def _generate_purchase_orders(
    rng: random.Random, active_ids: list[str], inactive_lead_suppliers: list[str]
) -> tuple[tuple[PurchaseOrder, ...], list[PurchaseOrder]]:
    """Generate the purchase-order population.

    The last ``len(inactive_lead_suppliers)`` purchase orders are owned by those
    inactive suppliers and are reserved for the inactive-supplier lead cohort, so
    that cohort has a PO that genuinely belongs to its (inactive) supplier. The
    total PO count is unchanged. Returns the full population and the reserved list.
    """
    n_active = N_PURCHASE_ORDERS - len(inactive_lead_suppliers)
    orders: list[PurchaseOrder] = []
    for n in range(1, n_active + 1):
        supplier_id = active_ids[rng.randrange(len(active_ids))]
        amount_minor = rng.randrange(50_000, 2_000_000)  # 500.00 .. 20,000.00
        orders.append(
            PurchaseOrder(
                purchase_order_id=_po_id(n),
                supplier_id=supplier_id,
                amount_minor=amount_minor,
                currency=CURRENCY,
            )
        )
    reserved: list[PurchaseOrder] = []
    for offset, supplier_id in enumerate(inactive_lead_suppliers):
        po = PurchaseOrder(
            purchase_order_id=_po_id(n_active + offset + 1),
            supplier_id=supplier_id,
            amount_minor=rng.randrange(50_000, 2_000_000),
            currency=CURRENCY,
        )
        orders.append(po)
        reserved.append(po)
    return tuple(orders), reserved


def _discrepant_amount(rng: random.Random, base: int) -> int:
    """A non-equal amount near ``base`` (exact inequality; no tolerance applies)."""
    delta = rng.randrange(100, 50_000)
    if rng.random() < 0.5 and base - delta >= 0:
        return base - delta
    return base + delta


def _generate_invoices_and_history(
    rng: random.Random,
    *,
    active_ids: list[str],
    supplier_status: dict[str, str],
    purchase_orders: tuple[PurchaseOrder, ...],
    inactive_lead_pos: list[PurchaseOrder],
) -> tuple[tuple[SourceInvoice, ...], tuple[InvoiceHistoryEntry, ...], dict[str, ManifestLabel]]:
    invoices: list[SourceInvoice] = []
    history: list[InvoiceHistoryEntry] = []
    labels: dict[str, ManifestLabel] = {}

    # POs whose supplier is active (used for the "clean except amount" cohorts so no
    # higher-precedence failure interferes with the supported determination).
    clean_pos = [po for po in purchase_orders if supplier_status.get(po.supplier_id) == "active"]

    seq = iter(range(1, N_INVOICES + 1))

    def _next_invoice_id() -> str:
        return f"DSCINV-{next(seq):05d}"

    def _pick_clean_po() -> PurchaseOrder:
        return clean_pos[rng.randrange(len(clean_pos))]

    # 1) Supported discrepancies: amount != PO, everything else clean -> decisive
    #    request_clarification.
    for _ in range(N_SUPPORTED):
        po = _pick_clean_po()
        inv_id = _next_invoice_id()
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=po.supplier_id,
                po_ref=po.purchase_order_id,
                amount_minor=_discrepant_amount(rng, po.amount_minor),
                currency=CURRENCY,
            )
        )
        labels[inv_id] = ManifestLabel(
            "amount_discrepancy_supported",
            expected_flagged=True,
            expected_supported=True,
            note="invoice amount != PO amount; amount mismatch is the decisive failure",
        )

    # 2) Lead: amount mismatch but supplier inactive (escalate_finance_review wins).
    #    Each invoice uses a PO that genuinely belongs to its own (inactive)
    #    supplier, so supplier status — not a PO-ownership mismatch — is the only
    #    additional policy failure (review finding 4).
    for po in inactive_lead_pos:
        inv_id = _next_invoice_id()
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=po.supplier_id,
                po_ref=po.purchase_order_id,
                amount_minor=_discrepant_amount(rng, po.amount_minor),
                currency=CURRENCY,
            )
        )
        labels[inv_id] = ManifestLabel(
            "amount_discrepancy_lead_inactive_supplier",
            expected_flagged=True,
            expected_supported=False,
            note="amount mismatch but supplier inactive; escalation takes precedence",
        )

    # 3) Lead: amount mismatch + currency mismatch (escalate_finance_review wins).
    for _ in range(N_LEAD_CURRENCY):
        po = _pick_clean_po()
        inv_id = _next_invoice_id()
        alt = _ALT_CURRENCIES[rng.randrange(len(_ALT_CURRENCIES))]
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=po.supplier_id,
                po_ref=po.purchase_order_id,
                amount_minor=_discrepant_amount(rng, po.amount_minor),
                currency=alt,
            )
        )
        labels[inv_id] = ManifestLabel(
            "amount_discrepancy_lead_currency",
            expected_flagged=True,
            expected_supported=False,
            note="amount mismatch and currency mismatch; escalation takes precedence",
        )

    # 4) Lead: amount mismatch + duplicate paid invoice already in history.
    for _ in range(N_LEAD_DUPLICATE):
        po = _pick_clean_po()
        inv_id = _next_invoice_id()
        amount = _discrepant_amount(rng, po.amount_minor)
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=po.supplier_id,
                po_ref=po.purchase_order_id,
                amount_minor=amount,
                currency=CURRENCY,
            )
        )
        history.append(
            InvoiceHistoryEntry(
                invoice_id=inv_id,
                supplier_id=po.supplier_id,
                amount_minor=amount,
                currency=CURRENCY,
                status="paid",
            )
        )
        labels[inv_id] = ManifestLabel(
            "amount_discrepancy_lead_duplicate",
            expected_flagged=True,
            expected_supported=False,
            note="amount mismatch but invoice already paid; duplicate takes precedence",
        )

    # 5) Lead: amount mismatch + PO belongs to a different supplier.
    for _ in range(N_LEAD_PO_MISMATCH):
        po = _pick_clean_po()
        # pick a supplier that is NOT this PO's owner
        other = po.supplier_id
        attempts = 0
        while other == po.supplier_id and attempts < 10:
            other = active_ids[rng.randrange(len(active_ids))]
            attempts += 1
        inv_id = _next_invoice_id()
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=other,
                po_ref=po.purchase_order_id,
                amount_minor=_discrepant_amount(rng, po.amount_minor),
                currency=CURRENCY,
            )
        )
        labels[inv_id] = ManifestLabel(
            "amount_discrepancy_lead_po_supplier_mismatch",
            expected_flagged=True,
            expected_supported=False,
            note="amount mismatch but PO belongs to another supplier; escalation wins",
        )

    # 6) Missing PO: the quoted PO is absent from the dataset -> NOT an amount
    #    discrepancy (the separate escalation branch).
    for k in range(N_MISSING_PO):
        supplier_id = active_ids[rng.randrange(len(active_ids))]
        inv_id = _next_invoice_id()
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=supplier_id,
                po_ref=f"DSCPO-MISSING-{k:05d}",
                amount_minor=rng.randrange(50_000, 2_000_000),
                currency=CURRENCY,
            )
        )
        labels[inv_id] = ManifestLabel(
            "missing_po",
            expected_flagged=False,
            expected_supported=False,
            note="quoted purchase order absent; separate escalation branch, not a discrepancy",
        )

    # 7) Benign near-miss: amount EQUALS the PO but currency differs -> the
    #    amount-only detector must NOT flag it.
    for _ in range(N_BENIGN_CURRENCY_ONLY):
        po = _pick_clean_po()
        inv_id = _next_invoice_id()
        alt = _ALT_CURRENCIES[rng.randrange(len(_ALT_CURRENCIES))]
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=po.supplier_id,
                po_ref=po.purchase_order_id,
                amount_minor=po.amount_minor,
                currency=alt,
            )
        )
        labels[inv_id] = ManifestLabel(
            "benign_currency_only",
            expected_flagged=False,
            expected_supported=False,
            note="amount equals PO (currency differs); amount detector must not flag",
        )

    # 8) Benign bulk: invoice amount exactly equals its PO amount (the common case,
    #    including legitimate recurring invoices for the same supplier). Not labelled
    #    individually; these are the implicit expected-not-flagged majority.
    while True:
        try:
            inv_id = _next_invoice_id()
        except StopIteration:
            break
        po = _pick_clean_po()
        invoices.append(
            SourceInvoice(
                invoice_id=inv_id,
                supplier_id=po.supplier_id,
                po_ref=po.purchase_order_id,
                amount_minor=po.amount_minor,
                currency=CURRENCY,
            )
        )

    # Benign paid history for random suppliers, with ids disjoint from any invoice id
    # so they never create a spurious duplicate.
    for n in range(1, N_INVOICE_HISTORY - len(history) + 1):
        supplier_id = active_ids[rng.randrange(len(active_ids))]
        history.append(
            InvoiceHistoryEntry(
                invoice_id=_history_id(n),
                supplier_id=supplier_id,
                amount_minor=rng.randrange(50_000, 2_000_000),
                currency=CURRENCY,
                status="paid",
            )
        )

    # Deterministic ordering: sort every collection by its stable id before pinning.
    invoices.sort(key=lambda i: i.invoice_id)
    history.sort(key=lambda h: (h.invoice_id, h.supplier_id))
    return tuple(invoices), tuple(history), labels
