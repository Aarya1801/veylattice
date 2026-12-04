"""The discovery ``Finding`` contract and its frozen SHA-256 fingerprint.

A finding is a candidate risk raised by a deterministic local detector. It carries
app-authored explanation and observed values (never model prose), the local
evidence references that support it, and a ``supported`` flag indicating whether the
*existing* v1.1 policy can investigate it to a supported outcome.

The **fingerprint** is the stable, content-addressed identity of a finding. It is a
SHA-256 digest over canonical JSON of exactly the fields frozen by the independent
design review (ARCHITECTURE §4.5, §7.2):

    {fingerprint_schema_version, dataset_version, detector_id, detector_version,
     domain, category, stable_source_key, evidence_identities (sorted)}

Including ``dataset_version`` is mandatory: because the scan store upserts by
fingerprint, a new dataset version yields a new fingerprint and a new finding
identity, so a re-scan can never overwrite a historical finding (finding 8). The
digest is deterministic across processes (no salt or pepper) so the same finding in
the same dataset version always has the same identity.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..models import StrictBool, StrictStr

# Frozen fingerprint schema version (bumping it deliberately re-identifies every
# finding; it is part of the hashed payload). Transcribed at 5.5A.
FINGERPRINT_SCHEMA_VERSION = "1"


def _canonical_json(payload: Mapping[str, Any]) -> bytes:
    """Serialise a mapping to canonical JSON bytes (stable key order, no spaces).

    This is the single canonicalisation used for every discovery digest so that a
    fingerprint computed in one process matches one computed in another.
    """
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def compute_fingerprint(
    *,
    dataset_version: str,
    detector_id: str,
    detector_version: str,
    domain: str,
    category: str,
    stable_source_key: str,
    evidence_identities: Sequence[str],
) -> str:
    """Return the frozen SHA-256 fingerprint hex for a finding (ARCHITECTURE §4.5).

    ``evidence_identities`` are sorted here, so the caller need not pre-sort and the
    identity is independent of evidence ordering.
    """
    payload = {
        "fingerprint_schema_version": FINGERPRINT_SCHEMA_VERSION,
        "dataset_version": dataset_version,
        "detector_id": detector_id,
        "detector_version": detector_version,
        "domain": domain,
        "category": category,
        "stable_source_key": stable_source_key,
        "evidence_identities": sorted(evidence_identities),
    }
    return hashlib.sha256(_canonical_json(payload)).hexdigest()


# Length of the fingerprint prefix embedded in a finding id. 24 hex chars = 96 bits
# of the digest — the single derivation shared by the detector and the scan store.
FINDING_ID_PREFIX_LEN = 24


def derive_finding_id(fingerprint: str) -> str:
    """Return the stable ``finding_id`` derived from a fingerprint.

    The detector and the scan store both call this, so a finding's id is always a
    pure function of its fingerprint and the two can never disagree.
    """
    return f"FND-{fingerprint[:FINDING_ID_PREFIX_LEN]}"


class Finding(BaseModel):
    """A single deterministic discovery finding (SPECIFICATION §4.1).

    Immutable (``frozen``) and strict (``extra="forbid"``): a finding is a fact
    about one scan of one dataset version, not a mutable record. Sensitive raw
    values are not placed in the user-facing ``explanation``; the structured
    ``observed_values`` carry only the non-identifying comparison figures.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Identity (both stable; ``finding_id`` is derived from the fingerprint).
    finding_id: StrictStr
    fingerprint: StrictStr
    fingerprint_schema_version: StrictStr = FINGERPRINT_SCHEMA_VERSION

    # Provenance / versioning.
    dataset_version: StrictStr
    detector_id: StrictStr
    detector_version: StrictStr
    policy_version: StrictStr | None = None
    # Populated by the scan store when the finding is associated with a scan; the
    # fingerprint deliberately excludes it so re-scans do not change identity.
    scan_id: StrictStr | None = None

    # Classification.
    domain: StrictStr
    category: StrictStr

    # App-authored explanation and the structured observed/comparison figures.
    explanation: StrictStr
    observed_values: dict[str, Any] = Field(default_factory=dict)
    comparison: StrictStr
    severity: StrictStr
    priority_rationale: StrictStr

    # Local evidence references (canonical ids; never model-facing in this form).
    stable_source_key: StrictStr
    evidence_refs: tuple[str, ...] = ()

    detected_at: StrictStr
    lifecycle_state: StrictStr = "open"

    # Whether the existing v1.1 policy, evaluated on canonical local records, makes
    # this finding's category the *decisive* outcome (finding 8). ``supported``
    # findings are bridgeable to the vertical slice; everything else stays a lead.
    supported: StrictBool = False

    # Optional cross-version lineage key and (once bridged, at 5.5D) the request id.
    correlation_key: StrictStr | None = None
    request_id: StrictStr | None = None
