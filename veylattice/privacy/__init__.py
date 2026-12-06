"""Veylattice v1.2 outbound privacy boundary (always-on in live mode).

This package implements the positive-allowlist privacy boundary required before any
live investigation sends data to the external model (docs/v1.2/PRIVACY.md,
docs/v1.2/ARCHITECTURE.md §4.2–§4.3, §5, §7.4–§7.5). It is **always-on** for live
paths and is *not* behind the ``discovery_enabled`` feature flag.

Modules (checkpoint 5.5C):

* :mod:`veylattice.privacy.aliasing` — run/case-scoped, in-memory, random ≥128-bit
  typed aliases, with a both-direction ``alias ↔ canonical`` map that is never
  persisted and never emitted to the model.
* :mod:`veylattice.privacy.projections` — typed, positive-allowlist projections that
  construct the model-facing facts directly from typed records and tool results,
  deny unknown record types / unexpected fields / missing rules, and fail closed.
* :mod:`veylattice.privacy.receipt` — keeps alias tokens out of the stored receipt.
* :mod:`veylattice.privacy.outbound_gate` — the last-outbound gate enforced inside
  ``AnthropicTransport.create_message`` on the final SDK request body.
* :mod:`veylattice.privacy.trace` — the versioned privacy-safe trace envelope
  (private capture vs separate, non-exact export). No replay loader here (Phase 6C).

The inbound alias translator lives in ``tools.ToolSession``; the live wiring
(projected first turn, projected tool results, gate engagement, trace capture) lives
in ``agent.Investigator`` and is active only when the transport carries a gate.

No model call, API key or network access is involved anywhere in this package.
"""

from __future__ import annotations
