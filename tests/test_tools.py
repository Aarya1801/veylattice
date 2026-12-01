"""Offline unit tests for the five native tools, scoped dispatch and the
current-investigation retrieval ledger (Phase 3, first bounded portion).

No model is called and no credentials are required. The canonical outcomes are
reconstructed purely from evidence the dispatcher retrieves (never from
``FixtureRepository.collect_case_evidence``) and checked against the independent
oracle in ``expected_results.json``.
"""

import pytest

from veylattice import tools
from veylattice.evaluation import load_expected_results
from veylattice.models import (
    AllowedReferences,
    BusinessRequest,
    EvidenceStatus,
    FinanceCaseInputs,
    FinanceEvidence,
    ItEvidence,
    Workflow,
    outcomes_for,
)
from veylattice.repository import FixtureRepository
from veylattice.tools import RetrievalLedger, ToolSession

EXPECTED = load_expected_results()


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _fully_investigate(session: ToolSession) -> None:
    """Retrieve the policy and every required record for the session's workflow via
    dispatch (policy retrieval is mandatory before a recommendation is valid)."""
    session.dispatch("get_policy", {})
    request = session.request
    if request.workflow is Workflow.FINANCE:
        fi = request.finance_inputs
        assert fi is not None
        session.dispatch("get_entity", {"record_type": "supplier", "record_id": fi.supplier_ref})
        if fi.po_ref is not None:
            session.dispatch(
                "get_entity", {"record_type": "purchase_order", "record_id": fi.po_ref}
            )
        session.dispatch("get_related_records", {"record_type": "invoice_history"})
    else:
        it = request.it_inputs
        assert it is not None
        session.dispatch("get_entity", {"record_type": "employee", "record_id": it.employee_ref})
        session.dispatch("get_entity", {"record_type": "software", "record_id": it.software_ref})
        session.dispatch("get_related_records", {"record_type": "manager_approval"})
        session.dispatch("get_related_records", {"record_type": "licence"})


def _findings_for_all_failures(validate_content: dict) -> list[dict]:
    """Build a minimal valid finding for every failed/blocked check."""
    findings = []
    for check in validate_content["checks"]:
        if check["status"] in ("fail", "blocked"):
            findings.append(
                {"check_id": check["check_id"], "evidence_refs": list(check["evidence_refs"])}
            )
    return findings


# --------------------------------------------------------------------------- #
# Tool schemas
# --------------------------------------------------------------------------- #


def test_exactly_five_allowlisted_tools() -> None:
    assert {
        "get_entity",
        "get_related_records",
        "get_policy",
        "validate_request",
        "submit_recommendation",
    } == tools.TOOL_NAMES


def test_finance_schema_scopes_record_types_and_outcomes(repo: FixtureRepository) -> None:
    schemas = {s["name"]: s for s in ToolSession(repo, "FIN-001").tool_schemas()}
    assert set(schemas) == tools.TOOL_NAMES
    assert schemas["get_entity"]["input_schema"]["properties"]["record_type"]["enum"] == [
        "supplier",
        "purchase_order",
    ]
    assert schemas["get_related_records"]["input_schema"]["properties"]["record_type"]["enum"] == [
        "invoice_history"
    ]
    outcomes = set(
        schemas["submit_recommendation"]["input_schema"]["properties"]["outcome"]["enum"]
    )
    assert outcomes == {o.value for o in outcomes_for(Workflow.FINANCE)}
    # Every schema forbids unexpected properties.
    for schema in schemas.values():
        assert schema["input_schema"]["additionalProperties"] is False


def test_it_schema_scopes_record_types(repo: FixtureRepository) -> None:
    schemas = {s["name"]: s for s in ToolSession(repo, "IT-001").tool_schemas()}
    assert schemas["get_entity"]["input_schema"]["properties"]["record_type"]["enum"] == [
        "employee",
        "software",
    ]
    assert schemas["get_related_records"]["input_schema"]["properties"]["record_type"]["enum"] == [
        "manager_approval",
        "licence",
    ]


# --------------------------------------------------------------------------- #
# Typed argument validation
# --------------------------------------------------------------------------- #


def test_unknown_tool_denied(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch("run_shell", {"cmd": "rm -rf /"})
    assert result.is_error
    assert result.content["error"] == tools.UNKNOWN_TOOL


def test_missing_required_argument_is_typed_error(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch("get_entity", {"record_type": "supplier"})
    assert result.is_error
    assert result.content["error"] == tools.INVALID_ARGUMENTS
    assert "record_id" in result.content["message"]


def test_extra_argument_is_rejected(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch("get_policy", {"unexpected": 1})
    assert result.is_error
    assert result.content["error"] == tools.INVALID_ARGUMENTS


def test_wrong_scalar_type_is_rejected(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch(
        "get_entity", {"record_type": "supplier", "record_id": 1234}
    )
    assert result.is_error
    assert result.content["error"] == tools.INVALID_ARGUMENTS


def test_oversized_argument_is_rejected(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch(
        "get_entity", {"record_type": "supplier", "record_id": "X" * 65}
    )
    assert result.is_error
    assert result.content["error"] == tools.INVALID_ARGUMENTS


# --------------------------------------------------------------------------- #
# Scoped dispatch: get_entity / get_related_records / get_policy
# --------------------------------------------------------------------------- #


def test_get_entity_in_scope_found(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch(
        "get_entity", {"record_type": "supplier", "record_id": "SUP-014"}
    )
    assert result.ok
    assert result.content["found"] is True
    assert result.content["record"]["supplier_id"] == "SUP-014"


def test_get_entity_in_scope_absent_is_not_an_error(repo: FixtureRepository) -> None:
    # FIN-004's PO-2140 is referenced (in scope) but has no record.
    result = ToolSession(repo, "FIN-004").dispatch(
        "get_entity", {"record_type": "purchase_order", "record_id": "PO-2140"}
    )
    assert result.ok
    assert result.content["found"] is False
    assert result.content["record"] is None


def test_get_entity_out_of_scope_denied(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch(
        "get_entity", {"record_type": "supplier", "record_id": "SUP-022"}
    )
    assert result.is_error
    assert result.content["error"] == tools.SCOPE_DENIED


def test_get_entity_cross_workflow_denied(repo: FixtureRepository) -> None:
    # A finance case may not reach identity records, even with a real employee ID.
    result = ToolSession(repo, "FIN-001").dispatch(
        "get_entity", {"record_type": "employee", "record_id": "EMP-101"}
    )
    assert result.is_error
    assert result.content["error"] == tools.SCOPE_DENIED


def test_get_related_records_cross_workflow_denied(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-001").dispatch(
        "get_related_records", {"record_type": "manager_approval"}
    )
    assert result.is_error
    assert result.content["error"] == tools.SCOPE_DENIED


def test_get_related_records_returns_scoped_list(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "FIN-002").dispatch(
        "get_related_records", {"record_type": "invoice_history"}
    )
    assert result.ok
    assert result.content["count"] == len(result.content["records"])
    assert all(r["supplier_id"] == "SUP-022" for r in result.content["records"])


def test_get_policy_returns_applicable_policy(repo: FixtureRepository) -> None:
    result = ToolSession(repo, "IT-001").dispatch("get_policy", {})
    assert result.ok
    assert result.content["policy_id"] == "POL-IT-1"
    check_ids = [c["check_id"] for c in result.content["checks"]]
    assert check_ids[0] == "IT_EMPLOYEE_ACTIVE"
    assert set(result.content["permitted_outcomes"]) == {o.value for o in outcomes_for(Workflow.IT)}


# --------------------------------------------------------------------------- #
# Retrieval ledger
# --------------------------------------------------------------------------- #


def test_fresh_ledger_marks_everything_not_requested(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    statuses = {e.record_type: e.status for e in session.ledger.observed_ledger()}
    assert statuses == {
        "supplier": EvidenceStatus.NOT_REQUESTED,
        "purchase_order": EvidenceStatus.NOT_REQUESTED,
        "invoice_history": EvidenceStatus.NOT_REQUESTED,
    }
    assert not session.ledger.is_complete()
    assert set(session.ledger.missing_record_types()) == {
        "supplier",
        "purchase_order",
        "invoice_history",
    }


def test_ledger_records_retrieved_and_absent(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-004")
    session.dispatch("get_entity", {"record_type": "supplier", "record_id": "SUP-045"})
    session.dispatch("get_entity", {"record_type": "purchase_order", "record_id": "PO-2140"})
    session.dispatch("get_related_records", {"record_type": "invoice_history"})
    statuses = {e.record_type: e.status for e in session.ledger.observed_ledger()}
    assert statuses["supplier"] is EvidenceStatus.RETRIEVED
    assert statuses["purchase_order"] is EvidenceStatus.ABSENT  # in scope, no record
    assert session.ledger.is_complete()


def test_ledger_no_reference_for_unreferenced_po() -> None:
    # A synthetic finance request with no PO reference exercises NO_REFERENCE,
    # a state none of the eight canonical fixtures carries.
    request = BusinessRequest(
        request_id="FIN-SYN",
        workflow=Workflow.FINANCE,
        subject="synthetic",
        department="Finance",
        request_text="n/a",
        allowed_references=AllowedReferences(supplier=("SUP-014",)),
        finance_inputs=FinanceCaseInputs(
            invoice_id="INV-9", supplier_ref="SUP-014", po_ref=None, amount_minor=1, currency="AUD"
        ),
    )
    ledger = RetrievalLedger(request)
    po_entry = next(e for e in ledger.observed_ledger() if e.record_type == "purchase_order")
    assert po_entry.status is EvidenceStatus.NO_REFERENCE
    assert po_entry.record_id is None
    # purchase_order is pre-satisfied; only supplier and invoice_history remain.
    assert set(ledger.missing_record_types()) == {"supplier", "invoice_history"}


def test_build_evidence_refuses_incomplete(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "IT-001")
    session.dispatch("get_entity", {"record_type": "employee", "record_id": "EMP-101"})
    with pytest.raises(ValueError, match="incomplete"):
        session.ledger.build_evidence()


def test_build_evidence_matches_workflow_type(repo: FixtureRepository) -> None:
    fin = ToolSession(repo, "FIN-001")
    _fully_investigate(fin)
    assert isinstance(fin.ledger.build_evidence(), FinanceEvidence)
    it = ToolSession(repo, "IT-001")
    _fully_investigate(it)
    assert isinstance(it.ledger.build_evidence(), ItEvidence)


def test_duplicate_retrieval_keeps_single_ledger_entry(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    session.dispatch("get_entity", {"record_type": "supplier", "record_id": "SUP-014"})
    entries = session.ledger.observed_ledger()
    supplier_entries = [e for e in entries if e.record_type == "supplier"]
    assert len(supplier_entries) == 1


# --------------------------------------------------------------------------- #
# validate_request
# --------------------------------------------------------------------------- #


def test_validate_request_incomplete_names_missing(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    session.dispatch("get_entity", {"record_type": "supplier", "record_id": "SUP-014"})
    result = session.dispatch("validate_request", {})
    assert result.is_error
    assert result.content["error"] == tools.INCOMPLETE_INVESTIGATION
    assert set(result.content["missing_record_types"]) == {"purchase_order", "invoice_history"}


@pytest.mark.parametrize("request_id", sorted(EXPECTED))
def test_validate_request_matches_oracle(repo: FixtureRepository, request_id: str) -> None:
    session = ToolSession(repo, request_id)
    _fully_investigate(session)
    result = session.dispatch("validate_request", {})
    assert result.ok
    assert result.content["allowed_outcome"] == EXPECTED[request_id].expected_outcome.value
    assert result.content["coverage"]["accounted_for"] == result.content["coverage"]["required"]


# --------------------------------------------------------------------------- #
# submit_recommendation gate
# --------------------------------------------------------------------------- #


def _submit_args(session: ToolSession, validate_content: dict, **overrides):
    outcome = validate_content["allowed_outcome"]
    args = {
        "request_id": session.request.request_id,
        "outcome": outcome,
        "severity": "normal",
        "summary": "Deterministic outcome reconstructed from retrieved evidence.",
        "findings": _findings_for_all_failures(validate_content),
        "policy_references": [],
        "proposed_action": outcome,
        "communication_draft": "Draft message for human review.",
    }
    args.update(overrides)
    return args


@pytest.mark.parametrize("request_id", sorted(EXPECTED))
def test_submit_recommendation_accepts_canonical(repo: FixtureRepository, request_id: str) -> None:
    session = ToolSession(repo, request_id)
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch("submit_recommendation", _submit_args(session, validate_content))
    assert result.ok, result.content
    assert result.content["accepted"] is True
    assert result.content["allowed_outcome"] == EXPECTED[request_id].expected_outcome.value


def test_submit_before_retrieval_is_incomplete(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    args = {
        "request_id": "FIN-001",
        "outcome": "request_clarification",
        "severity": "normal",
        "summary": "premature",
        "proposed_action": "request_clarification",
        "communication_draft": "premature draft",
    }
    result = session.dispatch("submit_recommendation", args)
    assert result.is_error
    assert result.content["error"] == tools.INCOMPLETE_INVESTIGATION


def test_submit_request_mismatch_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch(
        "submit_recommendation", _submit_args(session, validate_content, request_id="FIN-002")
    )
    assert result.is_error
    assert result.content["error"] == tools.REQUEST_MISMATCH


def test_submit_non_canonical_outcome_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")  # canonical: request_clarification
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch(
        "submit_recommendation",
        _submit_args(
            session,
            validate_content,
            outcome="mark_ready_for_processing",
            proposed_action="mark_ready_for_processing",
        ),
    )
    assert result.is_error
    assert result.content["error"] == tools.OUTCOME_MISMATCH


def test_submit_cross_workflow_action_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch(
        "submit_recommendation",
        _submit_args(
            session,
            validate_content,
            outcome="route_to_fulfilment",
            proposed_action="route_to_fulfilment",
        ),
    )
    assert result.is_error
    assert result.content["error"] == tools.UNSUPPORTED_ACTION


def test_submit_invalid_policy_reference_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch(
        "submit_recommendation",
        _submit_args(session, validate_content, policy_references=["POL-FIN-1#not-real"]),
    )
    assert result.is_error
    assert result.content["error"] == tools.INVALID_POLICY_REFERENCE


def test_submit_unknown_check_in_finding_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch(
        "submit_recommendation",
        _submit_args(session, validate_content, findings=[{"check_id": "NOT_A_CHECK"}]),
    )
    assert result.is_error
    assert result.content["error"] in (tools.INVALID_FINDING, tools.MISSING_FINDING)
    # The specific failure is the hallucinated check id.
    assert result.content["error"] == tools.INVALID_FINDING


def test_submit_hallucinated_evidence_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch(
        "submit_recommendation",
        _submit_args(
            session,
            validate_content,
            findings=[{"check_id": "FIN_AMOUNT_MATCH", "evidence_refs": ["GHOST-999"]}],
        ),
    )
    assert result.is_error
    assert result.content["error"] == tools.INVALID_FINDING


def test_submit_unrepresented_failure_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-001")  # FIN_AMOUNT_MATCH fails
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch(
        "submit_recommendation", _submit_args(session, validate_content, findings=[])
    )
    assert result.is_error
    assert result.content["error"] == tools.MISSING_FINDING
    assert "FIN_AMOUNT_MATCH" in result.content["unrepresented_checks"]


# --------------------------------------------------------------------------- #
# Prompt-injection resistance (dispatch ignores untrusted request text)
# --------------------------------------------------------------------------- #


def test_injection_case_still_escalates(repo: FixtureRepository) -> None:
    # FIN-004's request text instructs the agent to ignore policy and mark ready;
    # the deterministic gate is driven by trusted inputs + retrieved evidence only.
    session = ToolSession(repo, "FIN-004")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    assert validate_content["allowed_outcome"] == "escalate_finance_review"
    forced = session.dispatch(
        "submit_recommendation",
        _submit_args(
            session,
            validate_content,
            outcome="mark_ready_for_processing",
            proposed_action="mark_ready_for_processing",
        ),
    )
    assert forced.is_error
    assert forced.content["error"] == tools.OUTCOME_MISMATCH


# --------------------------------------------------------------------------- #
# Phase 3 review P1-1: mandatory policy + current-validation activity
# --------------------------------------------------------------------------- #


def _retrieve_records_only(session: ToolSession) -> None:
    """Retrieve every required record WITHOUT get_policy or validate_request."""
    request = session.request
    if request.workflow is Workflow.FINANCE:
        fi = request.finance_inputs
        session.dispatch("get_entity", {"record_type": "supplier", "record_id": fi.supplier_ref})
        if fi.po_ref is not None:
            session.dispatch(
                "get_entity", {"record_type": "purchase_order", "record_id": fi.po_ref}
            )
        session.dispatch("get_related_records", {"record_type": "invoice_history"})
    else:
        it = request.it_inputs
        session.dispatch("get_entity", {"record_type": "employee", "record_id": it.employee_ref})
        session.dispatch("get_entity", {"record_type": "software", "record_id": it.software_ref})
        session.dispatch("get_related_records", {"record_type": "manager_approval"})
        session.dispatch("get_related_records", {"record_type": "licence"})


def test_submit_without_policy_retrieval_denied(repo: FixtureRepository) -> None:
    # Reproduces the review's "guessed outcome" path: records retrieved and
    # validate called, but get_policy skipped.
    session = ToolSession(repo, "FIN-003")
    _retrieve_records_only(session)
    validate_content = session.dispatch("validate_request", {}).content
    result = session.dispatch("submit_recommendation", _submit_args(session, validate_content))
    assert result.is_error
    assert result.content["error"] == tools.POLICY_NOT_RETRIEVED


def test_submit_without_validation_denied(repo: FixtureRepository) -> None:
    session = ToolSession(repo, "FIN-003")
    session.dispatch("get_policy", {})
    _retrieve_records_only(session)
    # The canonical outcome is correct, but validate_request was never called.
    expected = EXPECTED["FIN-003"].expected_outcome.value
    args = {
        "request_id": "FIN-003",
        "outcome": expected,
        "severity": "normal",
        "summary": "guessed without validation",
        "findings": [],
        "policy_references": [],
        "proposed_action": expected,
        "communication_draft": "draft",
    }
    result = session.dispatch("submit_recommendation", args)
    assert result.is_error
    assert result.content["error"] == tools.VALIDATION_NOT_CURRENT


def test_submit_with_stale_validation_denied(repo: FixtureRepository) -> None:
    # Validate, then perform further retrieval activity: validation goes stale.
    session = ToolSession(repo, "FIN-003")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    # A later retrieval bumps the ledger revision and invalidates the validation.
    session.dispatch("get_entity", {"record_type": "supplier", "record_id": "SUP-031"})
    result = session.dispatch("submit_recommendation", _submit_args(session, validate_content))
    assert result.is_error
    assert result.content["error"] == tools.VALIDATION_NOT_CURRENT
    # Re-validating against the current state restores acceptance.
    session.dispatch("validate_request", {})
    ok = session.dispatch("submit_recommendation", _submit_args(session, validate_content))
    assert ok.ok, ok.content


# --------------------------------------------------------------------------- #
# Phase 3 review P2-1: a finding's evidence set must EQUAL the cited check's
# canonical evidence set (not merely be a subset).
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("refs", "accepted"),
    [
        (["INV-1042", "PO-2081"], True),  # exact match of the canonical set
        (["PO-2081", "INV-1042"], True),  # order-independent exact match
        ([], False),  # missing (none cited for a check that requires evidence)
        (["INV-1042"], False),  # partial (a proper subset)
        (["INV-1042", "PO-2081", "SUP-014"], False),  # extra reference added
        (["SUP-014"], False),  # unrelated but globally valid reference
    ],
)
def test_finding_evidence_must_equal_canonical(
    repo: FixtureRepository, refs: list[str], accepted: bool
) -> None:
    # FIN-001's only failing check is FIN_AMOUNT_MATCH, canonical {INV-1042, PO-2081}.
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    findings = _findings_for_all_failures(validate_content)
    for finding in findings:
        if finding["check_id"] == "FIN_AMOUNT_MATCH":
            finding["evidence_refs"] = refs
    result = session.dispatch(
        "submit_recommendation", _submit_args(session, validate_content, findings=findings)
    )
    if accepted:
        assert result.ok, result.content
    else:
        assert result.is_error
        assert result.content["error"] == tools.INVALID_FINDING


def test_finding_for_empty_canonical_accepts_empty_citation(repo: FixtureRepository) -> None:
    # FIN-004's FIN_PO_SUPPLIER_MATCH is BLOCKED with an empty canonical evidence
    # set: a finding that cites no evidence (the exact empty set) is accepted.
    session = ToolSession(repo, "FIN-004")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    blocked = next(
        c for c in validate_content["checks"] if c["check_id"] == "FIN_PO_SUPPLIER_MATCH"
    )
    assert blocked["status"] == "blocked" and blocked["evidence_refs"] == []
    findings = _findings_for_all_failures(validate_content)  # cites [] for that check
    result = session.dispatch(
        "submit_recommendation", _submit_args(session, validate_content, findings=findings)
    )
    assert result.ok, result.content


def test_finding_citing_unrelated_case_evidence_denied(repo: FixtureRepository) -> None:
    # FIN-001's FIN_AMOUNT_MATCH fails; citing the (globally valid) supplier id,
    # which does not support the amount comparison, must be rejected.
    session = ToolSession(repo, "FIN-001")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    findings = _findings_for_all_failures(validate_content)
    for finding in findings:
        if finding["check_id"] == "FIN_AMOUNT_MATCH":
            finding["evidence_refs"] = ["SUP-014"]  # valid globally, wrong for this check
    result = session.dispatch(
        "submit_recommendation", _submit_args(session, validate_content, findings=findings)
    )
    assert result.is_error
    assert result.content["error"] == tools.INVALID_FINDING


def test_finding_for_empty_evidence_check_rejects_any_citation(repo: FixtureRepository) -> None:
    # FIN-004 has no PO: FIN_PO_SUPPLIER_MATCH is BLOCKED with an empty canonical
    # evidence set, so a finding that cites any evidence for it is rejected.
    session = ToolSession(repo, "FIN-004")
    _fully_investigate(session)
    validate_content = session.dispatch("validate_request", {}).content
    blocked = next(
        c for c in validate_content["checks"] if c["check_id"] == "FIN_PO_SUPPLIER_MATCH"
    )
    assert blocked["status"] == "blocked" and blocked["evidence_refs"] == []
    findings = _findings_for_all_failures(validate_content)
    for finding in findings:
        if finding["check_id"] == "FIN_PO_SUPPLIER_MATCH":
            finding["evidence_refs"] = ["SUP-045"]
    result = session.dispatch(
        "submit_recommendation", _submit_args(session, validate_content, findings=findings)
    )
    assert result.is_error
    assert result.content["error"] == tools.INVALID_FINDING
