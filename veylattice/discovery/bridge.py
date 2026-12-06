"""Finding -> generated case derivation: deterministic identity + supported gating.

Pure and offline: nothing here writes to either database. The discovery service owns
the requests-first / binding-second write protocol (``service.py``).

**Deterministic request identity (FROZEN, ARCHITECTURE §4.4 / §7.1).**
``request_id = "DSC-" + {FIN|IT} + "-" + hex`` where ``hex`` is a domain-separated
SHA-256 over canonical JSON of ``{fingerprint_schema_version, domain, dataset_sha256,
finding_fingerprint}``, truncated to 128 bits. There is no secret pepper, so recovery
is deterministic across processes and crashes; the same finding in the same dataset
version always yields the same id, with no prior lookup.

*Field-name resolution (owner-accepted, 2026-12-06).* ARCHITECTURE §4.4 names the
version field ``fingerprint_schema_version``; §7.1 abbreviates it as ``schema_version``.
The owner accepted ``fingerprint_schema_version`` (§4.4's full name) as the hashed key,
with value ``findings.FINGERPRINT_SCHEMA_VERSION``. Changing either the key or the value
re-identifies every generated case.

**Supported vs lead (SPECIFICATION §4.2, finding 8).** A finding becomes a case only
if (a) it is the vertical-slice detector's finding, (b) its identity recomputes from
its own fields and matches the pinned dataset's canonical records, (c) the stored
``supported`` flag says so **and** (d) the unchanged v1.1 policy engine, evaluated on
the canonical evidence of the generated snapshot, independently proves the decisive
outcome is ``request_clarification``. Anything else stays a lead and is refused.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .. import policies
from ..approvals import canonical_evidence
from ..models import (
    AllowedReferences,
    BusinessRequest,
    FinanceCaseInputs,
    Outcome,
    Workflow,
)
from ..policies import PolicyCatalogue
from . import detectors
from .findings import (
    FINGERPRINT_SCHEMA_VERSION,
    Finding,
    _canonical_json,
    compute_fingerprint,
    derive_finding_id,
)
from .generated_repository import (
    GENERATED_REQUEST_PREFIX,
    DatasetSnapshot,
    GeneratedCaseRepository,
)
from .scan_store import CaseBinding

# Domain-separation tag for the request-id digest: the same canonical payload hashed
# for another purpose can never produce a request id.
REQUEST_ID_DOMAIN_TAG = b"veylattice.discovery.generated_request_id.v1\x00"
# 32 hex chars = 128 bits of the digest (the frozen minimum).
REQUEST_ID_HEX_LEN = 32

_DOMAIN_CODES: dict[str, str] = {"finance": "FIN", "it": "IT"}
_DOMAIN_WORKFLOW: dict[str, Workflow] = {"finance": Workflow.FINANCE, "it": Workflow.IT}

# The single bridgeable path in the vertical slice (owner decision 1).
SLICE_DECISIVE_OUTCOME = Outcome.REQUEST_CLARIFICATION


class BridgeError(Exception):
    """A finding cannot be bridged to a case (fail closed; nothing is written)."""


class LeadNotBridgeableError(BridgeError):
    """The finding is a lead (or its supported status is not canonically proven)."""


class FindingIdentityError(BridgeError):
    """The finding's identity or evidence does not match the pinned dataset."""


def derive_request_id(*, domain: str, dataset_sha256: str, finding_fingerprint: str) -> str:
    """The frozen deterministic generated request id (pure function, no pepper)."""
    code = _DOMAIN_CODES.get(domain)
    if code is None:
        raise BridgeError(f"unknown discovery domain {domain!r}")
    payload = {
        "fingerprint_schema_version": FINGERPRINT_SCHEMA_VERSION,
        "domain": domain,
        "dataset_sha256": dataset_sha256,
        "finding_fingerprint": finding_fingerprint,
    }
    digest = hashlib.sha256(REQUEST_ID_DOMAIN_TAG + _canonical_json(payload)).hexdigest()
    return f"{GENERATED_REQUEST_PREFIX}{code}-{digest[:REQUEST_ID_HEX_LEN]}"


def request_id_for(snapshot: DatasetSnapshot, finding: Finding) -> str:
    return derive_request_id(
        domain=finding.domain,
        dataset_sha256=snapshot.content_hash,
        finding_fingerprint=finding.fingerprint,
    )


@dataclass(frozen=True)
class BridgedCase:
    """A proven-supported finding, its derived request and its authoritative snapshot."""

    finding: Finding
    request: BusinessRequest
    repository: GeneratedCaseRepository
    binding: CaseBinding

    @property
    def request_id(self) -> str:
        return self.request.request_id


def _verify_identity(snapshot: DatasetSnapshot, finding: Finding) -> None:
    """Recompute the finding identity and match it to the pinned canonical records."""
    if (
        finding.detector_id != detectors.DETECTOR_ID
        or finding.detector_version != detectors.DETECTOR_VERSION
        or finding.domain != detectors.DOMAIN
        or finding.category != detectors.CATEGORY
    ):
        raise LeadNotBridgeableError(
            f"finding {finding.finding_id!r} is not from the bridgeable slice detector"
        )
    if finding.fingerprint_schema_version != FINGERPRINT_SCHEMA_VERSION:
        raise FindingIdentityError(f"finding {finding.finding_id!r} has an unknown schema version")
    if finding.dataset_version != snapshot.dataset_version:
        raise FindingIdentityError(
            f"finding {finding.finding_id!r} belongs to dataset {finding.dataset_version!r}, "
            f"not {snapshot.dataset_version!r}"
        )
    expected = compute_fingerprint(
        dataset_version=finding.dataset_version,
        detector_id=finding.detector_id,
        detector_version=finding.detector_version,
        domain=finding.domain,
        category=finding.category,
        stable_source_key=finding.stable_source_key,
        evidence_identities=finding.evidence_refs,
    )
    if finding.fingerprint != expected or finding.finding_id != derive_finding_id(expected):
        raise FindingIdentityError(
            f"finding {finding.finding_id!r} identity does not recompute from its fields"
        )
    invoice = snapshot.invoice(finding.stable_source_key)
    if invoice is None:
        raise FindingIdentityError(
            f"finding {finding.finding_id!r} source invoice is absent from the dataset"
        )
    if snapshot.purchase_order(invoice.po_ref) is None:
        raise FindingIdentityError(
            f"finding {finding.finding_id!r} references no purchase order in the dataset"
        )
    if tuple(finding.evidence_refs) != tuple(sorted((invoice.invoice_id, invoice.po_ref))):
        raise FindingIdentityError(
            f"finding {finding.finding_id!r} evidence does not match its canonical records"
        )


def build_case_request(snapshot: DatasetSnapshot, finding: Finding) -> BusinessRequest:
    """Derive the immutable generated ``NEW`` request from canonical records only.

    Every field is a deterministic function of the pinned dataset and the finding's
    (recomputed) identity — the stored finding prose is never copied in, so a
    tampered ``payload_json`` explanation cannot reach the case.
    """
    invoice = snapshot.invoice(finding.stable_source_key)
    if invoice is None:  # pragma: no cover - _verify_identity guarantees presence
        raise FindingIdentityError("source invoice absent")
    workflow = _DOMAIN_WORKFLOW[finding.domain]
    return BusinessRequest(
        request_id=request_id_for(snapshot, finding),
        workflow=workflow,
        subject=f"Discovery: invoice amount discrepancy ({invoice.invoice_id})",
        department="Finance",
        request_text=(
            f"Generated by the local discovery scanner from finding {finding.finding_id}: "
            f"invoice {invoice.invoice_id} does not equal purchase order {invoice.po_ref} "
            "under exact integer-minor-unit comparison. Synthetic data."
        ),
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


def bridge_finding(
    snapshot: DatasetSnapshot,
    finding: Finding,
    *,
    catalogue: PolicyCatalogue | None = None,
) -> BridgedCase:
    """Prove a finding is a supported slice case and derive its case (no writes).

    Raises :class:`LeadNotBridgeableError` for a lead (stored flag false, or a stored
    ``supported`` flag the canonical evaluation does not prove) and
    :class:`FindingIdentityError` for a finding inconsistent with the pinned dataset.
    """
    _verify_identity(snapshot, finding)
    if not finding.supported:
        raise LeadNotBridgeableError(
            f"finding {finding.finding_id!r} is an investigative lead, not a supported case"
        )
    request = build_case_request(snapshot, finding)
    repository = GeneratedCaseRepository(snapshot, request, catalogue=catalogue)
    try:
        evidence = canonical_evidence(repository, request)
        evaluation = policies.evaluate(request, evidence, repository.catalogue)
    except (policies.EvidenceIntegrityError, TypeError, ValueError) as exc:
        raise LeadNotBridgeableError(
            f"finding {finding.finding_id!r} could not be canonically evaluated"
        ) from exc
    if evaluation.allowed_outcome is not SLICE_DECISIVE_OUTCOME:
        raise LeadNotBridgeableError(
            f"finding {finding.finding_id!r} is marked supported but canonical evaluation "
            f"yields {evaluation.allowed_outcome.value}, not {SLICE_DECISIVE_OUTCOME.value}"
        )
    binding = CaseBinding(
        request_id=request.request_id,
        finding_id=finding.finding_id,
        fingerprint=finding.fingerprint,
        dataset_version=snapshot.dataset_version,
        snapshot_version=snapshot.snapshot_version,
        workflow=request.workflow.value,
    )
    return BridgedCase(finding=finding, request=request, repository=repository, binding=binding)
