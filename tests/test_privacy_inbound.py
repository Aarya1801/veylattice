"""Offline unit tests for inbound alias translation + receipt alias rejection (5.5C.2).

No model is called and no credentials are required. Two mechanisms are exercised
(docs/v1.2/PRIVACY.md §3–§4; docs/v1.2/ARCHITECTURE.md §4.3, §7.4 / finding 10):

* the run-scoped **inbound translator** inside ``ToolSession.dispatch`` that resolves
  aliases to canonical ids before Pydantic validation, for ``get_entity.record_id``,
  ``submit_recommendation.request_id`` and every ``findings[*].evidence_refs``; and
* the **receipt guard** that fails an investigation closed when the model's persisted
  ``summary``/``communication_draft`` echo a known alias token.

The translator is gated on a bound ``AliasMap``: with none, dispatch is unchanged
(the existing v1.1 behaviour and suite are untouched). The alias maps here are
pre-populated to stand in for the (later) outbound projection that mints them.
"""

from __future__ import annotations

import json

import pytest

from veylattice import tools
from veylattice.agent import (
    FailureReason,
    Investigator,
    ModelResponse,
    ModelUsage,
    ToolUseBlock,
)
from veylattice.models import VerificationStatus
from veylattice.privacy.aliasing import AliasKind, AliasMap
from veylattice.privacy.receipt import known_alias_tokens_in
from veylattice.repository import FixtureRepository
from veylattice.tools import ToolSession


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


# --------------------------------------------------------------------------- #
# Inbound translation at dispatch — ToolSession level
# --------------------------------------------------------------------------- #


def _finance_aliases(repo: FixtureRepository, request_id: str) -> tuple[AliasMap, dict[str, str]]:
    """A map pre-seeded as the outbound projection would, plus the aliases by role."""
    fi = repo.get_request(request_id).finance_inputs
    assert fi is not None
    amap = AliasMap()
    refs = {
        "supplier": amap.alias(AliasKind.SUPPLIER, fi.supplier_ref),
        "request": amap.alias(AliasKind.REQUEST, request_id),
    }
    if fi.po_ref is not None:
        refs["purchase_order"] = amap.alias(AliasKind.PURCHASE_ORDER, fi.po_ref)
    return amap, refs


def _get_supplier(session: ToolSession, record_id: str) -> tools.ToolResult:
    return session.dispatch("get_entity", {"record_type": "supplier", "record_id": record_id})


def test_get_entity_resolves_aliased_record_id(repo: FixtureRepository) -> None:
    amap, refs = _finance_aliases(repo, "FIN-001")
    session = ToolSession(repo, "FIN-001", alias_map=amap)
    result = _get_supplier(session, refs["supplier"])
    assert result.ok
    # Translation runs before dispatch, so the handler and the ledger (an
    # authoritative read) both see the canonical id, not the alias.
    fi = session.request.finance_inputs
    assert result.content["record_id"] == fi.supplier_ref
    ledger_ids = {
        e.record_id for e in session.ledger.observed_ledger() if e.record_type == "supplier"
    }
    assert fi.supplier_ref in ledger_ids


def test_unknown_alias_is_scope_denied(repo: FixtureRepository) -> None:
    amap, _ = _finance_aliases(repo, "FIN-001")
    session = ToolSession(repo, "FIN-001", alias_map=amap)
    result = session.dispatch(
        "get_entity", {"record_type": "supplier", "record_id": "sup_" + "0" * 32}
    )
    assert result.is_error
    assert result.content["error"] == tools.SCOPE_DENIED


def test_wrong_kind_alias_is_scope_denied(repo: FixtureRepository) -> None:
    amap, refs = _finance_aliases(repo, "FIN-001")
    session = ToolSession(repo, "FIN-001", alias_map=amap)
    # A REQUEST alias presented where a supplier id is expected must be denied.
    result = session.dispatch(
        "get_entity", {"record_type": "supplier", "record_id": refs["request"]}
    )
    assert result.is_error
    assert result.content["error"] == tools.SCOPE_DENIED


def test_raw_canonical_id_rejected_when_boundary_active(repo: FixtureRepository) -> None:
    # With the boundary active the transcript is alias-only; a canonical id is denied.
    amap, _ = _finance_aliases(repo, "FIN-001")
    session = ToolSession(repo, "FIN-001", alias_map=amap)
    fi = session.request.finance_inputs
    result = _get_supplier(session, fi.supplier_ref)
    assert result.is_error and result.content["error"] == tools.SCOPE_DENIED


def test_malformed_arguments_still_invalid_arguments(repo: FixtureRepository) -> None:
    # Translation must not mask ordinary strict-validation errors.
    amap, _ = _finance_aliases(repo, "FIN-001")
    session = ToolSession(repo, "FIN-001", alias_map=amap)
    result = session.dispatch("get_entity", {"record_type": "supplier"})  # missing record_id
    assert result.is_error and result.content["error"] == tools.INVALID_ARGUMENTS


def test_no_alias_map_leaves_dispatch_unchanged(repo: FixtureRepository) -> None:
    # The v1.1 path: raw canonical ids work and nothing is translated.
    session = ToolSession(repo, "FIN-001")  # no alias_map
    fi = session.request.finance_inputs
    result = _get_supplier(session, fi.supplier_ref)
    assert result.ok and result.content["found"] is True


def test_full_investigation_with_aliases_round_trips_citations(repo: FixtureRepository) -> None:
    # Drive FIN-001 (request_clarification, has a failing check) entirely through
    # aliases: record ids, request id and evidence refs. Citation validation still
    # compares canonical values, so an accepted recommendation proves the round trip.
    amap, refs = _finance_aliases(repo, "FIN-001")
    session = ToolSession(repo, "FIN-001", alias_map=amap)

    assert session.dispatch("get_policy", {}).ok
    assert session.dispatch(
        "get_entity", {"record_type": "supplier", "record_id": refs["supplier"]}
    ).ok
    assert session.dispatch(
        "get_entity", {"record_type": "purchase_order", "record_id": refs["purchase_order"]}
    ).ok
    assert session.dispatch("get_related_records", {"record_type": "invoice_history"}).ok

    validate = session.dispatch("validate_request", {})
    assert validate.ok
    allowed = validate.content["allowed_outcome"]

    # Build findings as the model would: cite EVIDENCE-kind aliases of the canonical
    # evidence refs the check reported (the outbound projection would have aliased them).
    findings = []
    for check in validate.content["checks"]:
        if check["status"] in ("fail", "blocked"):
            findings.append(
                {
                    "check_id": check["check_id"],
                    "evidence_refs": [
                        amap.alias(AliasKind.EVIDENCE, ref) for ref in check["evidence_refs"]
                    ],
                }
            )

    result = session.dispatch(
        "submit_recommendation",
        {
            "request_id": refs["request"],
            "outcome": allowed,
            "proposed_action": allowed,
            "severity": "medium",
            "summary": "Amount discrepancy requires clarification.",
            "communication_draft": "Please confirm the correct invoice amount.",
            "findings": findings,
            "policy_references": [],
        },
    )
    assert result.ok, result.content
    assert result.content["accepted"] is True
    assert result.content["request_id"] == "FIN-001"  # canonical, resolved from the alias
    assert findings  # the failing check really did require a citation


# --------------------------------------------------------------------------- #
# Receipt alias rejection — helper + end-to-end agent guard
# --------------------------------------------------------------------------- #


def test_known_alias_tokens_in_detects_and_ignores() -> None:
    amap = AliasMap()
    token = amap.alias(AliasKind.SUPPLIER, "SUP-001")
    assert known_alias_tokens_in(amap, f"see {token} for detail") == frozenset({token})
    assert known_alias_tokens_in(amap, "no aliases here", None) == frozenset()
    assert known_alias_tokens_in(AliasMap(), token) == frozenset()  # empty map


def _tool_use(name: str, inp: dict) -> ModelResponse:
    return ModelResponse(
        stop_reason="tool_use",
        content=(ToolUseBlock(id=f"tu_{name}", name=name, input=inp),),
        usage=ModelUsage(input_tokens=100, output_tokens=20),
    )


class _Sequence:
    """A transport that plays a fixed list of scripted responses in order."""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._it = iter(responses)

    def create_message(self, request, *, timeout_s):  # noqa: ANN001 - test double
        return next(self._it)


def _it001_script(refs: dict[str, str], *, summary: str) -> list[ModelResponse]:
    return [
        _tool_use("get_policy", {}),
        _tool_use("get_entity", {"record_type": "employee", "record_id": refs["employee"]}),
        _tool_use("get_entity", {"record_type": "software", "record_id": refs["software"]}),
        _tool_use("get_related_records", {"record_type": "manager_approval"}),
        _tool_use("get_related_records", {"record_type": "licence"}),
        _tool_use("validate_request", {}),
        _tool_use(
            "submit_recommendation",
            {
                "request_id": refs["request"],
                "outcome": "route_to_fulfilment",
                "proposed_action": "route_to_fulfilment",
                "severity": "low",
                "summary": summary,
                "communication_draft": "Access approved; proceeding to fulfilment.",
                "findings": [],
                "policy_references": [],
            },
        ),
    ]


def _it001_aliases(repo: FixtureRepository) -> tuple[AliasMap, dict[str, str]]:
    it = repo.get_request("IT-001").it_inputs
    assert it is not None
    amap = AliasMap()
    refs = {
        "employee": amap.alias(AliasKind.EMPLOYEE, it.employee_ref),
        "software": amap.alias(AliasKind.SOFTWARE, it.software_ref),
        "request": amap.alias(AliasKind.REQUEST, "IT-001"),
    }
    return amap, refs


def test_agent_run_with_aliases_produces_canonical_receipt(repo: FixtureRepository) -> None:
    amap, refs = _it001_aliases(repo)
    transport = _Sequence(_it001_script(refs, summary="Eligible; all checks passed."))
    investigator = Investigator(transport, repo, alias_map_factory=lambda: amap)
    result = investigator.investigate("IT-001", run_id="run-clean")

    assert result.succeeded, result.failure
    assert result.receipt is not None
    assert result.receipt.verification_status is VerificationStatus.VERIFIED
    assert result.receipt.allowed_outcome.value == "route_to_fulfilment"
    # No alias token appears anywhere in the authoritative receipt.
    receipt_blob = json.dumps(result.receipt.model_dump(mode="json"), ensure_ascii=False)
    assert not any(token in receipt_blob for token in amap.known_aliases())


def test_agent_rejects_alias_token_in_summary(repo: FixtureRepository) -> None:
    amap, refs = _it001_aliases(repo)
    poisoned = f"Approved. Internal ref {refs['employee']}."  # echoes an alias token
    transport = _Sequence(_it001_script(refs, summary=poisoned))
    investigator = Investigator(transport, repo, alias_map_factory=lambda: amap)
    result = investigator.investigate("IT-001", run_id="run-poisoned")

    assert not result.succeeded
    assert result.receipt is None
    assert result.failure is not None
    assert result.failure.reason is FailureReason.VERIFICATION_FAILED
