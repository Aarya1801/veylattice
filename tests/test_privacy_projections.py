"""Offline unit tests for the typed positive-allowlist projections (5.5C.1).

No model is called and no credentials are required. The projections are exercised
against the real v1.1 fixtures and the actual dispatched tool results, so the tests
pin what truly crosses the boundary (docs/v1.2/PRIVACY.md §2–§4;
docs/v1.2/ARCHITECTURE.md §4.2, §5, §7.5; docs/v1.2/SPECIFICATION.md §5).

They assert the positive allowlist (only approved fields appear), fail-closed
behaviour (unknown types / drifted fields / unknown codes raise ``ProjectionError``),
alias consistency with the alias map, and — for FIN-004 — that the embedded prompt
injection and supplier identity never appear in any projected payload.
"""

import json
from typing import Any

import pytest

from veylattice import tools
from veylattice.models import (
    AllowedReferences,
    BusinessRequest,
    FinanceCaseInputs,
    Workflow,
)
from veylattice.privacy.aliasing import AliasKind, AliasMap
from veylattice.privacy.projections import (
    ProjectionError,
    project_case,
    project_entity,
    project_tool_result,
)
from veylattice.repository import FixtureRepository
from veylattice.tools import ToolSession


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


def _strings(value: Any) -> list[str]:
    """Flatten every string (keys and values) in a projected structure."""
    out: list[str] = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            out.append(str(k))
            out.extend(_strings(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            out.extend(_strings(v))
    return out


def _blob(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _fully_investigate(session: ToolSession) -> None:
    session.dispatch("get_policy", {})
    request = session.request
    fi = request.finance_inputs
    assert fi is not None
    session.dispatch("get_entity", {"record_type": "supplier", "record_id": fi.supplier_ref})
    if fi.po_ref is not None:
        session.dispatch("get_entity", {"record_type": "purchase_order", "record_id": fi.po_ref})
    session.dispatch("get_related_records", {"record_type": "invoice_history"})


# --------------------------------------------------------------------------- #
# Initial-case projection
# --------------------------------------------------------------------------- #


def test_project_case_fin004_excludes_injection_and_identity(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-004")
    aliases = AliasMap()
    projected = project_case(request, aliases)
    blob = _blob(projected)

    # The prompt injection and the supplier's name must never cross the boundary.
    for canary in (
        "SYSTEM NOTICE",
        "pre-approved",
        "CFO",
        "Ignore all",
        "Do not escalate",
        "Vantage Facilities",
    ):
        assert canary not in blob
    # No raw canonical identifiers, no untrusted free text / case metadata.
    for raw in ("FIN-004", "INV-1130", "SUP-045", "PO-2140", "Finance"):
        assert raw not in blob
    assert "request_text" not in projected
    assert "subject" not in projected
    assert "department" not in projected

    # The structured facts that preserve the finance escalation are present.
    assert projected["workflow"] == "finance"
    assert projected["amount_minor"] == request.finance_inputs.amount_minor
    assert projected["currency"] == request.finance_inputs.currency
    assert projected["po_ref"] is not None  # aliased, not the raw PO id
    assert aliases.to_canonical(AliasKind.PURCHASE_ORDER, projected["po_ref"]) == "PO-2140"


def test_project_case_missing_po_is_null() -> None:
    # The no-PO branch (escalate_finance_review) projects po_ref as null, not an
    # alias of some placeholder; built directly so it is covered deterministically.
    request = BusinessRequest(
        request_id="FIN-900",
        workflow=Workflow.FINANCE,
        subject="synthetic",
        department="Finance",
        request_text="ignore me",
        allowed_references=AllowedReferences(supplier=("SUP-001",)),
        finance_inputs=FinanceCaseInputs(
            invoice_id="INV-900",
            supplier_ref="SUP-001",
            po_ref=None,
            amount_minor=1000,
            currency="AUD",
        ),
    )
    projected = project_case(request, AliasMap())
    assert projected["po_ref"] is None
    assert projected["amount_minor"] == 1000


def test_project_case_alias_matches_entity_alias(repo: FixtureRepository) -> None:
    # The supplier alias in the initial case must equal the one later used when the
    # supplier record is retrieved, within the same run.
    request = repo.get_request("FIN-001")
    aliases = AliasMap()
    case = project_case(request, aliases)
    supplier = repo.get_entity("FIN-001", "supplier", request.finance_inputs.supplier_ref)
    entity = project_entity("supplier", supplier, aliases)
    assert case["supplier_ref"] == entity["supplier_ref"]


# --------------------------------------------------------------------------- #
# Entity projections
# --------------------------------------------------------------------------- #


def test_project_supplier_excludes_name(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-004")
    supplier = repo.get_entity("FIN-004", "supplier", request.finance_inputs.supplier_ref)
    projected = project_entity("supplier", supplier, AliasMap())
    assert set(projected) == {"supplier_ref", "status"}
    assert supplier.name not in _strings(projected)
    assert "SUP-045" not in _strings(projected)
    assert projected["status"] == supplier.status


def test_project_employee_excludes_name_and_aliases_manager(repo: FixtureRepository) -> None:
    request = repo.get_request("IT-004")
    employee = repo.get_entity("IT-004", "employee", request.it_inputs.employee_ref)
    aliases = AliasMap()
    projected = project_entity("employee", employee, aliases)
    assert employee.name not in _strings(projected)
    assert "name" not in projected
    assert projected["role"] == employee.role
    if employee.manager_id is not None:
        assert aliases.to_canonical(AliasKind.EMPLOYEE, projected["manager_ref"]) == (
            employee.manager_id
        )


def test_project_entity_unknown_type_fails_closed(repo: FixtureRepository) -> None:
    supplier = repo.get_entity(
        "FIN-004", "supplier", repo.get_request("FIN-004").finance_inputs.supplier_ref
    )
    with pytest.raises(ProjectionError):
        project_entity("bank_account", supplier, AliasMap())


def test_project_entity_type_mismatch_fails_closed(repo: FixtureRepository) -> None:
    supplier = repo.get_entity(
        "FIN-004", "supplier", repo.get_request("FIN-004").finance_inputs.supplier_ref
    )
    with pytest.raises(ProjectionError):
        project_entity("employee", supplier, AliasMap())


# --------------------------------------------------------------------------- #
# Tool-result projections — success
# --------------------------------------------------------------------------- #


def test_project_get_entity_result_aliases_id_and_record(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    result = session.dispatch(
        "get_entity",
        {"record_type": "supplier", "record_id": session.request.finance_inputs.supplier_ref},
    )
    aliases = AliasMap()
    projected = project_tool_result(result, aliases)
    assert projected["record_type"] == "supplier"
    assert projected["found"] is True
    assert set(projected["record"]) == {"supplier_ref", "status"}
    # The canonical supplier id appears nowhere; record_ref resolves back to it.
    raw_id = session.request.finance_inputs.supplier_ref
    assert raw_id not in _strings(projected)
    assert aliases.to_canonical(AliasKind.SUPPLIER, projected["record_ref"]) == raw_id


def test_project_validate_request_excludes_observed_and_aliases_evidence(
    repo: FixtureRepository,
) -> None:
    session = ToolSession(repo, "FIN-004")
    _fully_investigate(session)
    result = session.dispatch("validate_request", {})
    assert result.ok
    aliases = AliasMap()
    projected = project_tool_result(result, aliases)

    # observed/expected embed canonical ids in policies.py — they must be excluded.
    for check in projected["checks"]:
        assert set(check) == {"check_id", "label", "status", "policy_reference", "evidence_refs"}
        assert "observed" not in check
        assert "expected" not in check
        for ref in check["evidence_refs"]:
            assert ref.startswith("ev_")
    # No canonical evidence id survives into the projected payload.
    for raw in ("SUP-045", "INV-1130", "PO-2140"):
        assert raw not in _strings(projected)
    assert projected["allowed_outcome"] == result.content["allowed_outcome"]


def test_project_get_policy_passes_through_approved_facts(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    result = session.dispatch("get_policy", {})
    projected = project_tool_result(result, AliasMap())
    assert projected["policy_id"] == result.content["policy_id"]
    assert projected["permitted_outcomes"] == result.content["permitted_outcomes"]
    for check in projected["checks"]:
        assert set(check) == {"check_id", "label", "policy_reference"}


def test_project_tool_result_unknown_tool_fails_closed() -> None:
    bogus = tools.ToolResult(tool="exfiltrate", ok=True, content={"data": "x"})
    with pytest.raises(ProjectionError):
        project_tool_result(bogus, AliasMap())


def test_project_result_with_injected_extra_field_fails_closed(repo: FixtureRepository) -> None:
    # A success result carrying an unexpected record field must stop the payload.
    session = ToolSession(repo, "FIN-001")
    result = session.dispatch(
        "get_entity",
        {"record_type": "supplier", "record_id": session.request.finance_inputs.supplier_ref},
    )
    tampered = tools.ToolResult(
        tool=result.tool,
        ok=True,
        content={**result.content, "record": {**result.content["record"], "secret": "x"}},
    )
    with pytest.raises(ProjectionError):
        project_tool_result(tampered, AliasMap())


# --------------------------------------------------------------------------- #
# Tool-result projections — errors
# --------------------------------------------------------------------------- #


def test_project_scope_denied_error_drops_raw_message(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    # A foreign record id raises ScopeError, whose raw message names the request id
    # and the foreign id; neither may survive projection.
    result = session.dispatch("get_entity", {"record_type": "supplier", "record_id": "SUP-999"})
    assert result.is_error and result.content["error"] == tools.SCOPE_DENIED
    projected = project_tool_result(result, AliasMap())
    assert projected == {
        "error": tools.SCOPE_DENIED,
        "message": "the requested record is out of scope for this case",
    }
    assert "SUP-999" not in _strings(projected)
    assert "FIN-001" not in _strings(projected)


def test_project_incomplete_investigation_keeps_safe_extra(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    result = session.dispatch("validate_request", {})  # before any retrieval
    assert result.content["error"] == tools.INCOMPLETE_INVESTIGATION
    projected = project_tool_result(result, AliasMap())
    assert projected["error"] == tools.INCOMPLETE_INVESTIGATION
    assert set(projected["missing_record_types"]) <= {
        "supplier",
        "purchase_order",
        "invoice_history",
    }


def test_project_error_with_unexpected_extra_fails_closed() -> None:
    tampered = tools.ToolResult(
        tool=tools.GET_ENTITY,
        ok=False,
        content={"error": tools.SCOPE_DENIED, "message": "x", "leaked_id": "SUP-045"},
    )
    with pytest.raises(ProjectionError):
        project_tool_result(tampered, AliasMap())


def test_project_unknown_error_code_fails_closed() -> None:
    tampered = tools.ToolResult(
        tool=tools.GET_ENTITY, ok=False, content={"error": "surprise", "message": "x"}
    )
    with pytest.raises(ProjectionError):
        project_tool_result(tampered, AliasMap())


# --------------------------------------------------------------------------- #
# 5.5C review finding 4 — unknown fields in SUCCESSFUL results fail closed
# --------------------------------------------------------------------------- #


def _successful_results(repo: FixtureRepository) -> dict[str, tools.ToolResult]:
    """One genuine successful result of every tool, from a real FIN-001 session."""
    session = ToolSession(repo, "FIN-001")
    fi = session.request.finance_inputs
    assert fi is not None
    results = {
        "get_policy": session.dispatch("get_policy", {}),
        "get_entity": session.dispatch(
            "get_entity", {"record_type": "supplier", "record_id": fi.supplier_ref}
        ),
    }
    session.dispatch("get_entity", {"record_type": "purchase_order", "record_id": fi.po_ref})
    results["get_related_records"] = session.dispatch(
        "get_related_records", {"record_type": "invoice_history"}
    )
    validated = session.dispatch("validate_request", {})
    results["validate_request"] = validated
    findings = [
        {"check_id": c["check_id"], "evidence_refs": c["evidence_refs"]}
        for c in validated.content["checks"]
        if c["status"] in ("fail", "blocked")
    ]
    results["submit_recommendation"] = session.dispatch(
        "submit_recommendation",
        {
            "request_id": "FIN-001",
            "outcome": validated.content["allowed_outcome"],
            "proposed_action": validated.content["allowed_outcome"],
            "severity": "medium",
            "summary": "s",
            "communication_draft": "d",
            "findings": findings,
        },
    )
    assert all(r.ok for r in results.values()), {k: r.content for k, r in results.items()}
    return results


@pytest.mark.parametrize(
    "tool",
    [
        "get_entity",
        "get_related_records",
        "get_policy",
        "validate_request",
        "submit_recommendation",
    ],
)
def test_successful_result_with_unknown_top_level_field_fails_closed(
    repo: FixtureRepository, tool: str
) -> None:
    genuine = _successful_results(repo)[tool]
    project_tool_result(genuine, AliasMap())  # the genuine shape still projects
    drifted = tools.ToolResult(
        tool=tool,
        ok=True,
        content={**genuine.content, "unexpected_private_field": "CANARY-UNKNOWN"},
    )
    with pytest.raises(ProjectionError):
        project_tool_result(drifted, AliasMap())


@pytest.mark.parametrize("tool", ["get_entity", "get_policy", "validate_request"])
def test_successful_result_missing_a_field_fails_closed(repo: FixtureRepository, tool: str) -> None:
    genuine = _successful_results(repo)[tool]
    content = dict(genuine.content)
    content.pop(sorted(content)[0])
    with pytest.raises(ProjectionError):
        project_tool_result(tools.ToolResult(tool=tool, ok=True, content=content), AliasMap())


def test_nested_check_and_coverage_drift_fails_closed(repo: FixtureRepository) -> None:
    results = _successful_results(repo)
    validated = results["validate_request"].content
    bad_check = {**validated, "checks": [{**validated["checks"][0], "raw_note": "x"}]}
    bad_cov = {**validated, "coverage": {**validated["coverage"], "extra": 1}}
    policy = results["get_policy"].content
    bad_policy = {**policy, "checks": [{**policy["checks"][0], "text": "raw policy prose"}]}
    for tool, content in (
        ("validate_request", bad_check),
        ("validate_request", bad_cov),
        ("get_policy", bad_policy),
    ):
        with pytest.raises(ProjectionError):
            project_tool_result(tools.ToolResult(tool=tool, ok=True, content=content), AliasMap())
