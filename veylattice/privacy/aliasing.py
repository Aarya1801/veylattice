"""Run/case-scoped, in-memory typed aliasing for the outbound privacy boundary.

The external model never sees canonical identifiers. Instead it sees opaque,
**typed** aliases (``sup_…``, ``inv_…``, ``ev_…`` …). This module owns the
both-direction ``alias ↔ canonical`` map for a single investigation run
(docs/v1.2/PRIVACY.md §3; docs/v1.2/ARCHITECTURE.md §4.3, §7.4).

Frozen contract (independent design review, ARCHITECTURE §7.4):

* Aliases are **random ≥128-bit tokens generated per investigation** — not a hash
  of a predictable identity, so the model cannot reverse one or guess another.
* The both-direction map lives **in memory only** for the run. It is never
  persisted (there is no ``discovery_alias_map`` table), never returned to the
  model, and never serialised into a trace. A crashed run is abandoned as
  ``FAILED``, never resumed — its aliases die with the :class:`AliasMap` instance.
* Aliases are **typed**: resolving one requires naming its kind, so an alias minted
  for one record kind can never be confused with another. An unknown alias or a
  kind mismatch is denied with :class:`AliasScopeError` (the ``scope_denied`` error
  the later inbound translator will surface to the model).

This slice (5.5C.1) provides the map primitive only. Wiring the reverse direction
into the tool dispatcher (the inbound translator before Pydantic dispatch) is a
separate, later part of 5.5C and is intentionally absent here.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from enum import StrEnum

# The fixed error code the later inbound translator returns to the model for an
# unknown alias or a kind mismatch (mirrors ``tools.SCOPE_DENIED``); defined here
# so the alias layer carries its own contract without importing the tool module.
SCOPE_DENIED = "scope_denied"

# Minimum alias entropy. 16 random bytes = 128 bits, rendered as 32 hex chars.
ALIAS_TOKEN_BYTES = 16
ALIAS_TOKEN_BITS = ALIAS_TOKEN_BYTES * 8


class AliasKind(StrEnum):
    """The typed namespaces an alias may belong to.

    Each kind maps 1:1 to a canonical record space. ``EMPLOYEE`` deliberately
    covers both an employee identifier and a manager identifier (a manager is an
    employee), while ``EVIDENCE`` is the separate namespace for the canonical
    evidence references cited by policy checks and findings.
    """

    SUPPLIER = "supplier"
    PURCHASE_ORDER = "purchase_order"
    INVOICE = "invoice"
    EMPLOYEE = "employee"
    SOFTWARE = "software"
    REQUEST = "request"
    EVIDENCE = "evidence"


# Short, human-readable token prefixes per kind. The prefix is cosmetic (it helps a
# reviewer read a transcript); authority rests on the stored kind, not the prefix,
# so resolution always re-checks the kind rather than parsing the prefix.
_PREFIX: dict[AliasKind, str] = {
    AliasKind.SUPPLIER: "sup",
    AliasKind.PURCHASE_ORDER: "po",
    AliasKind.INVOICE: "inv",
    AliasKind.EMPLOYEE: "emp",
    AliasKind.SOFTWARE: "sw",
    AliasKind.REQUEST: "req",
    AliasKind.EVIDENCE: "ev",
}


class AliasScopeError(Exception):
    """An alias is unknown to this run, or was used under the wrong kind.

    Carries the fixed ``scope_denied`` code so the later inbound translator can map
    it to the model-facing error without leaking why (unknown vs. mismatch).
    """

    code = SCOPE_DENIED


def _default_token() -> str:
    """Return a fresh random ≥128-bit token as a hex string."""
    return secrets.token_hex(ALIAS_TOKEN_BYTES)


class AliasMap:
    """A single run's in-memory, both-direction, typed alias map.

    One instance serves exactly one investigation run. Construct it at the start of
    the run and discard it at the end; nothing here writes to disk. Minting is
    idempotent *within a run* — the same ``(kind, canonical)`` always returns the
    same alias for the life of the instance — but a new instance (a new run) mints
    fresh random tokens, so aliases never carry across cases.
    """

    def __init__(self, *, token_factory: Callable[[], str] | None = None) -> None:
        # Injectable only to make the per-run randomness testable; production uses
        # the cryptographic default. It must still yield unique, ≥128-bit tokens.
        self._mint_token = token_factory or _default_token
        self._to_alias: dict[tuple[AliasKind, str], str] = {}
        self._to_canonical: dict[str, tuple[AliasKind, str]] = {}

    # -- minting (outbound) ------------------------------------------------ #

    def alias(self, kind: AliasKind, canonical: str) -> str:
        """Return the alias for ``(kind, canonical)``, minting one on first use.

        ``canonical`` must be a non-empty identifier. The returned token is opaque
        and random; callers put it in the outbound payload in place of the
        canonical id.
        """
        if not isinstance(kind, AliasKind):  # pragma: no cover - defensive
            raise TypeError(f"kind must be an AliasKind, not {type(kind)!r}")
        if not isinstance(canonical, str) or not canonical:
            raise ValueError("canonical identifier must be a non-empty string")

        key = (kind, canonical)
        existing = self._to_alias.get(key)
        if existing is not None:
            return existing

        token = self._fresh_token(kind)
        self._to_alias[key] = token
        self._to_canonical[token] = key
        return token

    def _fresh_token(self, kind: AliasKind) -> str:
        prefix = _PREFIX[kind]
        for _ in range(16):  # effectively never loops; guards a degenerate factory
            body = self._mint_token()
            if len(body) < ALIAS_TOKEN_BYTES * 2:
                raise ValueError(
                    f"alias token factory produced {len(body)} hex chars; "
                    f"at least {ALIAS_TOKEN_BYTES * 2} ({ALIAS_TOKEN_BITS} bits) required"
                )
            token = f"{prefix}_{body}"
            if token not in self._to_canonical:
                return token
        raise RuntimeError("could not mint a unique alias token")  # pragma: no cover

    # -- resolution (in-memory reverse map) -------------------------------- #

    def to_canonical(self, kind: AliasKind, alias: str) -> str:
        """Resolve ``alias`` back to its canonical id, requiring the right kind.

        Raises :class:`AliasScopeError` for an unknown alias or a kind mismatch —
        the model must never be able to probe one record space with another's
        token. (This slice provides the map primitive only; the dispatcher-level
        inbound translator that calls this before Pydantic dispatch is later 5.5C.)
        """
        found = self._to_canonical.get(alias)
        if found is None:
            raise AliasScopeError("unknown alias reference")
        found_kind, canonical = found
        if found_kind is not kind:
            raise AliasScopeError("alias reference is not valid for this record kind")
        return canonical

    # -- introspection (never emitted to the model) ------------------------ #

    def known_aliases(self) -> frozenset[str]:
        """Every alias token minted so far (for canary / gate checks, not output)."""
        return frozenset(self._to_canonical)

    def canonical_values(self) -> frozenset[str]:
        """Every canonical id aliased so far — for local leak checks only, never output."""
        return frozenset(canonical for _, canonical in self._to_canonical.values())

    def __contains__(self, alias: object) -> bool:
        return alias in self._to_canonical

    def __len__(self) -> int:
        return len(self._to_canonical)
