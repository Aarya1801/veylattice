"""Offline unit tests for the run-scoped, in-memory typed alias map (5.5C.1).

No model is called and no credentials are required. These tests pin the frozen
alias contract (docs/v1.2/PRIVACY.md §3; docs/v1.2/ARCHITECTURE.md §4.3, §7.4):
random ≥128-bit typed tokens, a both-direction in-memory map, stability within a
run, fresh tokens across runs, and ``scope_denied`` on an unknown alias or a kind
mismatch.
"""

import re

import pytest

from veylattice.privacy.aliasing import (
    ALIAS_TOKEN_BITS,
    SCOPE_DENIED,
    AliasKind,
    AliasMap,
    AliasScopeError,
)

_HEX_BODY = re.compile(r"^[a-z]+_[0-9a-f]+$")


def test_alias_token_has_at_least_128_bits_of_hex() -> None:
    aliases = AliasMap()
    token = aliases.alias(AliasKind.SUPPLIER, "SUP-001")
    prefix, _, body = token.partition("_")
    assert prefix == "sup"
    assert _HEX_BODY.match(token)
    assert len(body) * 4 >= ALIAS_TOKEN_BITS  # 4 bits per hex char


def test_alias_is_stable_within_a_run() -> None:
    aliases = AliasMap()
    first = aliases.alias(AliasKind.INVOICE, "INV-1130")
    again = aliases.alias(AliasKind.INVOICE, "INV-1130")
    assert first == again
    assert len(aliases) == 1


def test_same_canonical_under_different_kinds_gets_distinct_aliases() -> None:
    aliases = AliasMap()
    as_supplier = aliases.alias(AliasKind.SUPPLIER, "SUP-045")
    as_evidence = aliases.alias(AliasKind.EVIDENCE, "SUP-045")
    assert as_supplier != as_evidence
    assert aliases.to_canonical(AliasKind.SUPPLIER, as_supplier) == "SUP-045"
    assert aliases.to_canonical(AliasKind.EVIDENCE, as_evidence) == "SUP-045"


def test_aliases_differ_across_runs() -> None:
    # Per-investigation randomness: a new map mints fresh tokens for the same id.
    run_a = AliasMap()
    run_b = AliasMap()
    assert run_a.alias(AliasKind.SUPPLIER, "SUP-001") != run_b.alias(AliasKind.SUPPLIER, "SUP-001")


def test_to_canonical_round_trips() -> None:
    aliases = AliasMap()
    token = aliases.alias(AliasKind.PURCHASE_ORDER, "PO-2140")
    assert aliases.to_canonical(AliasKind.PURCHASE_ORDER, token) == "PO-2140"


def test_unknown_alias_is_scope_denied() -> None:
    aliases = AliasMap()
    with pytest.raises(AliasScopeError) as exc:
        aliases.to_canonical(AliasKind.SUPPLIER, "sup_deadbeef")
    assert exc.value.code == SCOPE_DENIED


def test_kind_mismatch_is_scope_denied() -> None:
    aliases = AliasMap()
    token = aliases.alias(AliasKind.SUPPLIER, "SUP-001")
    with pytest.raises(AliasScopeError):
        aliases.to_canonical(AliasKind.INVOICE, token)


def test_canonical_must_be_non_empty_string() -> None:
    aliases = AliasMap()
    with pytest.raises(ValueError):
        aliases.alias(AliasKind.SUPPLIER, "")


def test_known_aliases_exposes_minted_tokens_only() -> None:
    aliases = AliasMap()
    t1 = aliases.alias(AliasKind.SUPPLIER, "SUP-001")
    t2 = aliases.alias(AliasKind.INVOICE, "INV-001")
    assert aliases.known_aliases() == frozenset({t1, t2})
    assert t1 in aliases
    assert "sup_notminted" not in aliases


def test_weak_token_factory_is_rejected() -> None:
    # A factory that fails the ≥128-bit floor must be refused, not silently used.
    aliases = AliasMap(token_factory=lambda: "abcd")
    with pytest.raises(ValueError):
        aliases.alias(AliasKind.SUPPLIER, "SUP-001")


def test_injected_factory_enables_deterministic_assertions() -> None:
    # A unique-per-call factory (padded to the floor) lets a test fix the tokens.
    counter = iter(range(100))
    aliases = AliasMap(token_factory=lambda: f"{next(counter):032x}")
    token = aliases.alias(AliasKind.REQUEST, "FIN-004")
    assert token == "req_" + "0" * 32
