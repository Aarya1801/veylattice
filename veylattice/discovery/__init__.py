"""Veylattice v1.2 proactive-discovery extension (local, offline, deterministic).

This package is additive to the frozen v1.1 core and is only ever constructed when
the ``discovery_enabled`` feature flag is on (ARCHITECTURE §4.9). Checkpoint 5.5B
delivers the first three pieces of the vertical slice:

* :mod:`veylattice.discovery.generator` — a reproducible seeded synthetic dataset
  plus an isolated, independent truth manifest.
* :mod:`veylattice.discovery.detectors` — the deterministic invoice
  amount-discrepancy detector (the owner-chosen vertical-slice path), reusing the
  exact v1.1 policy semantics with no invented thresholds.
* :mod:`veylattice.discovery.findings` — the ``Finding`` contract and its frozen
  SHA-256 fingerprint.
* :mod:`veylattice.discovery.scan_store` — the separate, versioned discovery
  database with its own fail-safe open/verify/reject-foreign path.

Checkpoint 5.5D connects supported findings to the existing investigation workflow:

* :mod:`veylattice.discovery.generated_repository` — the immutable, single-case
  authoritative snapshot (``GeneratedCaseRepository``) over a verified dataset.
* :mod:`veylattice.discovery.bridge` — the frozen deterministic request id, the
  canonical case derivation and the supported-vs-lead proof (no writes).
* :mod:`veylattice.discovery.service` — ``DiscoveryService``: requests-first /
  binding-second creation, the case-router resolver and reconciliation.

No model call, API key or network access is involved anywhere in this package.
"""

from __future__ import annotations
