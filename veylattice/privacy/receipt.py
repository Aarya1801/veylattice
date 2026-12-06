"""Receipt-correctness guard: keep projection alias tokens out of the stored receipt.

Canonical local evidence, policy checks and snapshot digests stay authoritative; a
model-facing projection alias is **never** read back as evidence and **never**
enters the stored receipt (docs/v1.2/PRIVACY.md §4; docs/v1.2/ARCHITECTURE.md §4.3
invariant 4; §7.9 / finding 10).

The model's free-text ``summary`` and ``communication_draft`` could echo an alias
token it was shown. Those two prose fields are the only model-written values that
persist into the Decision Receipt, so before a receipt is built they are checked
here: if any **known** run alias appears, the investigation fails closed rather than
persisting a projection reference. This is a receipt-integrity guard, not a redactor
— it never rewrites the prose, it rejects it.

This slice (5.5C.2) provides the detector and its wiring at finalisation. It does
not change the receipt schema; putting a projection reference *into* the receipt
would be a separate, owner-approved v1.2 receipt amendment.
"""

from __future__ import annotations

from .aliasing import AliasMap


def known_alias_tokens_in(alias_map: AliasMap, *texts: str | None) -> frozenset[str]:
    """Return the run's alias tokens that appear anywhere in ``texts``.

    A token matches as a substring, so an alias embedded inside otherwise free prose
    is still caught. ``None`` and non-string entries are ignored. An empty result
    means the prose is clean; a non-empty result must fail the investigation closed.
    """
    known = alias_map.known_aliases()
    if not known:
        return frozenset()
    found = {
        token
        for text in texts
        if isinstance(text, str) and text
        for token in known
        if token in text
    }
    return frozenset(found)
