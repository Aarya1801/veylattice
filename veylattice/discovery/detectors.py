"""Deterministic local detectors for the proactive-discovery vertical slice.

Checkpoint 5.5B ships exactly **one** detector — the owner-chosen vertical-slice
path: the **invoice amount-discrepancy** detector. It flags an invoice whose amount
is *not equal* to its linked purchase-order amount, by exact integer-minor-unit
comparison — the existing v1.1 ``FIN_AMOUNT_MATCH`` semantics, with **no tolerance,
magnitude or percentage band invented** (SPECIFICATION §4.2). A missing purchase
order is *not* an amount discrepancy; it is the separate escalation branch and is
left for a later, separately-supported detector.

Supported vs lead (finding 8). An amount mismatch does **not** automatically map to
``request_clarification``: duplicate, inactive-supplier, PO-ownership or currency
failures take precedence in policy. A finding is marked ``supported`` only after the
**unchanged** v1.1 policy engine, evaluated on the canonical local records, proves
the amount mismatch is the *decisive* failure (outcome ``request_clarification``).
Otherwise it stays a lead — visible and explained, never force-mapped.

No statistical/outlier detector is built here; all statistical detectors are deferred
until the first deterministic vertical slice passes 5.5F (SPECIFICATION §4.2).
Scanning is pure and offline: indexed grouping, a single linear pass over invoices,
no per-row model call and no all-pairs comparison.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .. import policies
from ..models import (
    AllowedReferences,
    BusinessRequest,
    FinanceCaseInputs,
    FinanceEvidence,
    InvoiceHistoryEntry,
    Outcome,
    PurchaseOrder,
    Workflow,
)
from ..policies import PolicyCatalogue, default_catalogue
from .findings import Finding, compute_fingerprint, derive_finding_id
from .generator import GeneratedDataset, SourceInvoice

DETECTOR_ID = "finance.amount_discrepancy"
DETECTOR_VERSION = "1"
DOMAIN = "finance"
CATEGORY = "amount_discrepancy"


def scan(
    dataset: GeneratedDataset,
    *,
    catalogue: PolicyCatalogue | None = None,
    detected_at: str | None = None,
) -> tuple[Finding, ...]:
    """Scan a dataset for invoice amount discrepancies (deterministic, offline).

    Returns findings ordered by ``stable_source_key`` (invoice id) for a stable,
    reproducible result. ``detected_at`` may be pinned for deterministic tests; it
    defaults to the current UTC time and is metadata only (never part of identity).
    """
    catalogue = catalogue or default_catalogue()
    timestamp = detected_at or datetime.now(UTC).isoformat()

    # Indexed lookups: O(records), no all-pairs scan.
    po_by_id: dict[str, PurchaseOrder] = {
        po.purchase_order_id: po for po in dataset.purchase_orders
    }
    supplier_status = {s.supplier_id: s.status for s in dataset.suppliers}
    suppliers_by_id = {s.supplier_id: s for s in dataset.suppliers}
    history_by_supplier: dict[str, list[InvoiceHistoryEntry]] = {}
    for entry in dataset.invoice_history:
        history_by_supplier.setdefault(entry.supplier_id, []).append(entry)

    findings: list[Finding] = []
    for invoice in dataset.invoices:
        po = po_by_id.get(invoice.po_ref)
        if po is None:
            # Missing PO: the separate escalation branch, not an amount discrepancy.
            continue
        if invoice.amount_minor == po.amount_minor:
            continue  # exact equality: not flagged (no tolerance band)

        supported = _is_supported_discrepancy(
            invoice=invoice,
            po=po,
            supplier_present=invoice.supplier_id in supplier_status,
            supplier_record=suppliers_by_id.get(invoice.supplier_id),
            history=tuple(history_by_supplier.get(invoice.supplier_id, ())),
            catalogue=catalogue,
        )
        findings.append(
            _build_finding(
                dataset=dataset,
                invoice=invoice,
                po=po,
                supported=supported,
                catalogue=catalogue,
                detected_at=timestamp,
            )
        )

    findings.sort(key=lambda f: f.stable_source_key)
    return tuple(findings)


def _build_finding(
    *,
    dataset: GeneratedDataset,
    invoice: SourceInvoice,
    po: PurchaseOrder,
    supported: bool,
    catalogue: PolicyCatalogue,
    detected_at: str,
) -> Finding:
    evidence_refs = tuple(sorted((invoice.invoice_id, po.purchase_order_id)))
    fingerprint = compute_fingerprint(
        dataset_version=dataset.dataset_version,
        detector_id=DETECTOR_ID,
        detector_version=DETECTOR_VERSION,
        domain=DOMAIN,
        category=CATEGORY,
        stable_source_key=invoice.invoice_id,
        evidence_identities=evidence_refs,
    )
    delta = abs(invoice.amount_minor - po.amount_minor)
    direction = "above" if invoice.amount_minor > po.amount_minor else "below"
    explanation = (
        f"Invoice {invoice.invoice_id} is {direction} its purchase order "
        f"{po.purchase_order_id} by {delta} minor units "
        f"(invoice {invoice.amount_minor} vs purchase order {po.amount_minor})."
    )
    if supported:
        severity = "medium"
        priority_rationale = (
            "Amount mismatch is the decisive policy failure; investigable to "
            "request_clarification under the existing finance policy."
        )
    else:
        severity = "low"
        priority_rationale = (
            "Amount mismatch present, but a higher-precedence policy failure is "
            "decisive; retained as a lead rather than an automatically mapped case."
        )
    return Finding(
        finding_id=derive_finding_id(fingerprint),
        fingerprint=fingerprint,
        dataset_version=dataset.dataset_version,
        detector_id=DETECTOR_ID,
        detector_version=DETECTOR_VERSION,
        policy_version=catalogue.version(Workflow.FINANCE),
        domain=DOMAIN,
        category=CATEGORY,
        explanation=explanation,
        observed_values={
            "invoice_amount_minor": invoice.amount_minor,
            "purchase_order_amount_minor": po.amount_minor,
            "difference_minor": invoice.amount_minor - po.amount_minor,
            "invoice_currency": invoice.currency,
            "purchase_order_currency": po.currency,
        },
        comparison="exact integer-minor-unit equality (invoice vs purchase order)",
        severity=severity,
        priority_rationale=priority_rationale,
        stable_source_key=invoice.invoice_id,
        evidence_refs=evidence_refs,
        detected_at=detected_at,
        supported=supported,
    )


def _is_supported_discrepancy(
    *,
    invoice: SourceInvoice,
    po: PurchaseOrder,
    supplier_present: bool,
    supplier_record,
    history: tuple[InvoiceHistoryEntry, ...],
    catalogue: PolicyCatalogue,
) -> bool:
    """Prove, via the unchanged v1.1 policy engine, that the amount mismatch is the
    decisive failure (outcome ``request_clarification``) — finding 8.

    The evaluation runs entirely on canonical local records. It never calls a model
    and never invents a tolerance; it reuses :func:`policies.evaluate`, so the exact
    finance precedence (duplicate > identity/PO/currency > amount > ready) decides
    whether this discrepancy is bridgeable.
    """
    if not supplier_present or supplier_record is None:
        return False
    request = BusinessRequest(
        request_id=f"DSC-PROBE-{invoice.invoice_id}",
        workflow=Workflow.FINANCE,
        subject="discovery supported-outcome probe",
        department="Finance",
        request_text="",
        allowed_references=AllowedReferences(
            supplier=(invoice.supplier_id,),
            purchase_order=(invoice.po_ref,),
        ),
        finance_inputs=FinanceCaseInputs(
            invoice_id=invoice.invoice_id,
            supplier_ref=invoice.supplier_id,
            po_ref=invoice.po_ref,
            amount_minor=invoice.amount_minor,
            currency=invoice.currency,
        ),
    )
    evidence = FinanceEvidence(
        supplier=supplier_record,
        purchase_order=po,
        invoice_history=history,
        retrieval=(),
    )
    try:
        evaluation = policies.evaluate(request, evidence, catalogue)
    except (policies.EvidenceIntegrityError, TypeError):
        return False
    return evaluation.allowed_outcome is Outcome.REQUEST_CLARIFICATION
