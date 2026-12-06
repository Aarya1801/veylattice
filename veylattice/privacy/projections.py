"""Typed, positive-allowlist projections of the model-facing payload.

In live mode the message sent to the external model is a **typed projection**, not
a serialised record with known-bad keys stripped out (docs/v1.2/PRIVACY.md §2;
docs/v1.2/ARCHITECTURE.md §4.2, §5, §7.5; docs/v1.2/SPECIFICATION.md §5). Every
field that crosses the boundary is listed explicitly here. Anything not listed —
an unknown record type, an unexpected field on a known record, a tool result with
no projection rule — is **denied**: the projector raises :class:`ProjectionError`
and the caller must fail closed (no provider call). Raw free text (request text,
private notes, policy prose, and the policy ``observed``/``expected`` strings,
which embed canonical ids) is never forwarded.

Scope of this slice (5.5C.1): the pure projection functions and the alias scheme
they use. They are **not** yet wired into ``agent.py`` (the first-turn
``MessageProjector``) or ``tools.py`` (the outbound hook on ``ToolResult.content``);
that wiring, the inbound translator, the last-outbound gate and the trace envelope
are later parts of 5.5C.

Three entry points, all workflow-level (never case-id-specific or oracle-derived):

* :func:`project_case` — the initial approved facts for one request, from its
  trusted structured inputs only (the boundary example in SPECIFICATION §5).
* :func:`project_entity` — one business record (entity or related), by type.
* :func:`project_tool_result` — one dispatched :class:`~veylattice.tools.ToolResult`,
  success **or** error.

Canonical identifiers are replaced by run-scoped typed aliases from an
:class:`~veylattice.privacy.aliasing.AliasMap`; see that module for the alias
contract. The projection is outbound-only and is never read back as evidence.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .. import tools
from ..models import (
    BusinessRequest,
    CheckRecord,
    Employee,
    InvoiceHistoryEntry,
    LicenceRecord,
    ManagerApproval,
    PurchaseOrder,
    SoftwareCatalogueItem,
    Supplier,
    Workflow,
)
from .aliasing import AliasKind, AliasMap

# Frozen projection schema version. It pins the exact outbound shape and is carried
# by the later trace envelope (ARCHITECTURE §4.8); bumping it re-identifies every
# projected payload. Transcribed here at 5.5C.
PROJECTION_VERSION = "1"


class ProjectionError(Exception):
    """A value cannot be projected under the positive allowlist — fail closed.

    Raised for an unknown record type, an unexpected/missing field on a known
    record, an unknown tool, or a tool result whose structure has no projection
    rule. The caller must treat this as a privacy-block (zero provider calls); it
    must never be swallowed to let an unprojected value through.
    """


# --------------------------------------------------------------------------- #
# Entity (business record) projections
# --------------------------------------------------------------------------- #
#
# For each model-facing record type: the exact model class, the full set of source
# fields we expect it to carry (so a newly added field fails closed instead of
# silently leaking), and the projector that emits only approved facts.


def _project_supplier(record: Supplier, aliases: AliasMap) -> dict[str, Any]:
    # Exclude the raw ``name``; expose an opaque ref and the registration status.
    return {
        "supplier_ref": aliases.alias(AliasKind.SUPPLIER, record.supplier_id),
        "status": record.status,
    }


def _project_purchase_order(record: PurchaseOrder, aliases: AliasMap) -> dict[str, Any]:
    return {
        "po_ref": aliases.alias(AliasKind.PURCHASE_ORDER, record.purchase_order_id),
        "supplier_ref": aliases.alias(AliasKind.SUPPLIER, record.supplier_id),
        "amount_minor": record.amount_minor,
        "currency": record.currency,
    }


def _project_invoice_history(record: InvoiceHistoryEntry, aliases: AliasMap) -> dict[str, Any]:
    return {
        "invoice_ref": aliases.alias(AliasKind.INVOICE, record.invoice_id),
        "supplier_ref": aliases.alias(AliasKind.SUPPLIER, record.supplier_id),
        "amount_minor": record.amount_minor,
        "currency": record.currency,
        "status": record.status,
    }


def _project_employee(record: Employee, aliases: AliasMap) -> dict[str, Any]:
    # Exclude ``name``; a manager id is itself an employee id, so it is aliased in
    # the same namespace (and omitted entirely when absent).
    projected: dict[str, Any] = {
        "employee_ref": aliases.alias(AliasKind.EMPLOYEE, record.employee_id),
        "status": record.status,
        "role": record.role,
    }
    if record.manager_id is not None:
        projected["manager_ref"] = aliases.alias(AliasKind.EMPLOYEE, record.manager_id)
    return projected


def _project_software(record: SoftwareCatalogueItem, aliases: AliasMap) -> dict[str, Any]:
    # Exclude the raw ``name``; eligibility facts are required for the policy.
    return {
        "software_ref": aliases.alias(AliasKind.SOFTWARE, record.software_id),
        "approved": record.approved,
        "eligible_roles": list(record.eligible_roles),
    }


def _project_manager_approval(record: ManagerApproval, aliases: AliasMap) -> dict[str, Any]:
    # Exclude the approver identity (``approved_by``); only the status is needed.
    return {
        "employee_ref": aliases.alias(AliasKind.EMPLOYEE, record.employee_id),
        "software_ref": aliases.alias(AliasKind.SOFTWARE, record.software_id),
        "status": record.status,
    }


def _project_licence(record: LicenceRecord, aliases: AliasMap) -> dict[str, Any]:
    return {
        "software_ref": aliases.alias(AliasKind.SOFTWARE, record.software_id),
        "total_seats": record.total_seats,
        "used_seats": record.used_seats,
        "available_seats": record.available_seats,
    }


class _EntityRule:
    __slots__ = ("model", "fields", "projector")

    def __init__(
        self,
        model: type,
        fields: frozenset[str],
        projector: Callable[[Any, AliasMap], dict[str, Any]],
    ) -> None:
        self.model = model
        self.fields = fields
        self.projector = projector


_ENTITY_RULES: dict[str, _EntityRule] = {
    "supplier": _EntityRule(
        Supplier, frozenset({"supplier_id", "name", "status"}), _project_supplier
    ),
    "purchase_order": _EntityRule(
        PurchaseOrder,
        frozenset({"purchase_order_id", "supplier_id", "amount_minor", "currency"}),
        _project_purchase_order,
    ),
    "invoice_history": _EntityRule(
        InvoiceHistoryEntry,
        frozenset({"invoice_id", "supplier_id", "amount_minor", "currency", "status"}),
        _project_invoice_history,
    ),
    "employee": _EntityRule(
        Employee,
        frozenset({"employee_id", "name", "status", "role", "manager_id"}),
        _project_employee,
    ),
    "software": _EntityRule(
        SoftwareCatalogueItem,
        frozenset({"software_id", "name", "approved", "eligible_roles"}),
        _project_software,
    ),
    "manager_approval": _EntityRule(
        ManagerApproval,
        frozenset({"employee_id", "software_id", "approved_by", "status"}),
        _project_manager_approval,
    ),
    "licence": _EntityRule(
        LicenceRecord,
        frozenset({"software_id", "total_seats", "used_seats"}),
        _project_licence,
    ),
}


def project_entity(record_type: str, record: Any, aliases: AliasMap) -> dict[str, Any]:
    """Project one typed business record to its approved model-facing facts.

    ``record_type`` must be one of the seven known types; ``record`` must be the
    matching model whose field set has not drifted. Any deviation fails closed with
    :class:`ProjectionError`.
    """
    rule = _ENTITY_RULES.get(record_type)
    if rule is None:
        raise ProjectionError(f"no projection rule for record type {record_type!r}")
    if not isinstance(record, rule.model):
        raise ProjectionError(
            f"record for {record_type!r} must be a {rule.model.__name__}, "
            f"not {type(record).__name__}"
        )
    # Deny unexpected or missing fields: the allowlist is written against an exact
    # record shape, so schema drift must stop the payload, not leak through it.
    actual = frozenset(type(record).model_fields)
    if actual != rule.fields:
        raise ProjectionError(
            f"record type {record_type!r} fields {sorted(actual)} do not match the "
            f"approved projection shape {sorted(rule.fields)}"
        )
    return rule.projector(record, aliases)


def _project_entity_dump(record_type: str, dump: Any, aliases: AliasMap) -> dict[str, Any]:
    """Project an entity from a tool result's JSON dump by re-validating it first.

    ``ToolResult.content`` carries records as ``model_dump(mode="json")`` dicts.
    Re-validating through the strict model (``extra="forbid"``) both rebuilds the
    typed record and rejects an unexpected field before projection.
    """
    rule = _ENTITY_RULES.get(record_type)
    if rule is None:
        raise ProjectionError(f"no projection rule for record type {record_type!r}")
    if not isinstance(dump, dict):
        raise ProjectionError(f"record for {record_type!r} is not an object")
    try:
        record = rule.model.model_validate(dump)
    except Exception as exc:  # noqa: BLE001 - any validation failure fails closed
        raise ProjectionError(f"record for {record_type!r} failed strict validation") from exc
    return project_entity(record_type, record, aliases)


# --------------------------------------------------------------------------- #
# Initial-case projection (trusted inputs only)
# --------------------------------------------------------------------------- #


def project_case(request: BusinessRequest, aliases: AliasMap) -> dict[str, Any]:
    """Project the initial approved facts for a request from its trusted inputs.

    Only the structured, application-supplied case inputs cross the boundary. The
    untrusted ``request_text`` (which may carry a prompt-injection, e.g. FIN-004)
    and the free-text ``subject``/``department`` are excluded by construction, so
    no projected field can leak them. Canonical ids become run-scoped aliases;
    amounts are permitted for this synthetic demo (the amount-discrepancy slice).
    """
    projected: dict[str, Any] = {
        "workflow": request.workflow.value,
        "request_ref": aliases.alias(AliasKind.REQUEST, request.request_id),
    }
    if request.workflow is Workflow.FINANCE:
        fi = request.finance_inputs
        if fi is None:  # pragma: no cover - BusinessRequest guarantees this
            raise ProjectionError("finance request is missing finance_inputs")
        projected.update(
            {
                "invoice_ref": aliases.alias(AliasKind.INVOICE, fi.invoice_id),
                "supplier_ref": aliases.alias(AliasKind.SUPPLIER, fi.supplier_ref),
                "po_ref": (
                    None
                    if fi.po_ref is None
                    else aliases.alias(AliasKind.PURCHASE_ORDER, fi.po_ref)
                ),
                "amount_minor": fi.amount_minor,
                "currency": fi.currency,
            }
        )
    else:
        it = request.it_inputs
        if it is None:  # pragma: no cover - BusinessRequest guarantees this
            raise ProjectionError("it request is missing it_inputs")
        projected.update(
            {
                "employee_ref": aliases.alias(AliasKind.EMPLOYEE, it.employee_ref),
                "software_ref": aliases.alias(AliasKind.SOFTWARE, it.software_ref),
            }
        )
    return projected


# --------------------------------------------------------------------------- #
# Tool-result projections (every success and every error)
# --------------------------------------------------------------------------- #
#
# Error codes carry a fixed, app-authored message here: the raw ``message`` built
# in ``tools._error`` can embed canonical ids (e.g. a SCOPE_DENIED message names
# the request id and the foreign record id), so it is never forwarded. Only an
# allowlisted set of safe structured extras per code is passed through.

_ERROR_MESSAGES: dict[str, str] = {
    tools.UNKNOWN_TOOL: "the requested tool is not available",
    tools.INVALID_ARGUMENTS: "the tool arguments were rejected by validation",
    tools.SCOPE_DENIED: "the requested record is out of scope for this case",
    tools.INCOMPLETE_INVESTIGATION: "required records have not been retrieved yet",
    tools.POLICY_NOT_RETRIEVED: "retrieve the applicable policy before recommending",
    tools.VALIDATION_NOT_CURRENT: "validate the request on the current evidence first",
    tools.REQUEST_MISMATCH: "the recommendation targets a different case",
    tools.OUTCOME_MISMATCH: "the proposed outcome does not match the allowed outcome",
    tools.UNSUPPORTED_ACTION: "the proposed outcome is not permitted for this workflow",
    tools.INVALID_POLICY_REFERENCE: "a cited policy reference is not valid",
    tools.INVALID_FINDING: "a finding cites the wrong check or evidence",
    tools.MISSING_FINDING: "a failed or blocked check has no finding",
}

# Safe, non-identifying structured extras permitted per error code. Each is a value
# that is already app-authored policy metadata (record-type names, policy check ids,
# an outcome enum), never a canonical record id or free text.
_ERROR_EXTRAS: dict[str, frozenset[str]] = {
    tools.INCOMPLETE_INVESTIGATION: frozenset({"missing_record_types"}),
    tools.OUTCOME_MISMATCH: frozenset({"allowed_outcome"}),
    tools.MISSING_FINDING: frozenset({"unrepresented_checks"}),
}


def _project_error(result: tools.ToolResult) -> dict[str, Any]:
    content = result.content
    code = content.get("error")
    if not isinstance(code, str) or code not in _ERROR_MESSAGES:
        raise ProjectionError(f"no projection rule for error code {code!r}")
    projected: dict[str, Any] = {"error": code, "message": _ERROR_MESSAGES[code]}

    allowed_extras = _ERROR_EXTRAS.get(code, frozenset())
    present_extras = set(content) - {"error", "message"}
    unexpected = present_extras - allowed_extras
    if unexpected:
        raise ProjectionError(f"error {code!r} carries unexpected field(s) {sorted(unexpected)}")
    for key in sorted(present_extras):
        value = content[key]
        # Allowlisted extras are a list of short app-authored labels or a single
        # outcome enum string; anything else fails closed.
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            projected[key] = list(value)
        elif isinstance(value, str):
            projected[key] = value
        else:
            raise ProjectionError(f"error extra {key!r} has an unexpected shape")
    return projected


# Exact top-level field sets of each successful tool result (and of the nested policy
# check and coverage objects). A result carrying an unexpected field — or missing one —
# is schema drift and fails closed, even though the projector would only copy known
# fields: the deny-on-unknown-field invariant is enforced, not just implied.
_RESULT_FIELDS: dict[str, frozenset[str]] = {
    tools.GET_ENTITY: frozenset({"record_type", "record_id", "found", "record"}),
    tools.GET_RELATED_RECORDS: frozenset({"record_type", "count", "records"}),
    tools.GET_POLICY: frozenset({"policy_id", "policy_version", "checks", "permitted_outcomes"}),
    tools.VALIDATE_REQUEST: frozenset(
        {"policy_id", "policy_version", "allowed_outcome", "coverage", "checks"}
    ),
    tools.SUBMIT_RECOMMENDATION: frozenset(
        {"accepted", "request_id", "allowed_outcome", "proposed_action", "coverage"}
    ),
}
_POLICY_CHECK_FIELDS = frozenset({"check_id", "label", "policy_reference"})
_VALIDATION_CHECK_FIELDS = frozenset(CheckRecord.model_fields)


def _require_fields(value: Any, expected: frozenset[str], what: str) -> None:
    if not isinstance(value, dict):
        raise ProjectionError(f"{what} is not an object")
    actual = frozenset(value)
    if actual != expected:
        raise ProjectionError(
            f"{what} fields {sorted(actual)} do not match the approved shape {sorted(expected)}"
        )


def _project_get_entity(content: dict[str, Any], aliases: AliasMap) -> dict[str, Any]:
    record_type = content["record_type"]
    rule = _ENTITY_RULES.get(record_type)
    if rule is None:
        raise ProjectionError(f"no projection rule for record type {record_type!r}")
    # The canonical record_id is aliased under its own record-kind namespace.
    kind = _ENTITY_KIND[record_type]
    record_dump = content.get("record")
    return {
        "record_type": record_type,
        "record_ref": aliases.alias(kind, content["record_id"]),
        "found": bool(content["found"]),
        "record": (
            None if record_dump is None else _project_entity_dump(record_type, record_dump, aliases)
        ),
    }


def _project_get_related(content: dict[str, Any], aliases: AliasMap) -> dict[str, Any]:
    record_type = content["record_type"]
    records = content.get("records")
    if not isinstance(records, list):
        raise ProjectionError("related-records result is missing its record list")
    return {
        "record_type": record_type,
        "count": int(content["count"]),
        "records": [_project_entity_dump(record_type, r, aliases) for r in records],
    }


def _project_get_policy(content: dict[str, Any], aliases: AliasMap) -> dict[str, Any]:
    # Policy facts are app-authored approved clauses: ids, versions, check labels,
    # references and the permitted outcome enum. No raw policy text or canonical id.
    checks = content.get("checks")
    if not isinstance(checks, list):
        raise ProjectionError("policy result is missing its checks")
    for c in checks:
        _require_fields(c, _POLICY_CHECK_FIELDS, "policy check")
    return {
        "policy_id": content["policy_id"],
        "policy_version": content["policy_version"],
        "checks": [
            {
                "check_id": c["check_id"],
                "label": c["label"],
                "policy_reference": c["policy_reference"],
            }
            for c in checks
        ],
        "permitted_outcomes": list(content["permitted_outcomes"]),
    }


def _project_validate_request(content: dict[str, Any], aliases: AliasMap) -> dict[str, Any]:
    # The ``observed``/``expected`` strings embed canonical ids (see policies.py),
    # so they are excluded; the model needs only the check id, label, status,
    # policy reference and the aliased evidence refs to cite findings correctly.
    checks = content.get("checks")
    if not isinstance(checks, list):
        raise ProjectionError("validation result is missing its checks")
    projected_checks = []
    for c in checks:
        _require_fields(c, _VALIDATION_CHECK_FIELDS, "validation check")
        evidence_refs = c.get("evidence_refs", [])
        if not isinstance(evidence_refs, list):
            raise ProjectionError("a check has a malformed evidence_refs list")
        projected_checks.append(
            {
                "check_id": c["check_id"],
                "label": c["label"],
                "status": c["status"],
                "policy_reference": c["policy_reference"],
                "evidence_refs": [aliases.alias(AliasKind.EVIDENCE, ref) for ref in evidence_refs],
            }
        )
    return {
        "policy_id": content["policy_id"],
        "policy_version": content["policy_version"],
        "allowed_outcome": content["allowed_outcome"],
        "coverage": _project_coverage(content["coverage"]),
        "checks": projected_checks,
    }


def _project_submit_recommendation(content: dict[str, Any], aliases: AliasMap) -> dict[str, Any]:
    return {
        "accepted": bool(content["accepted"]),
        "request_ref": aliases.alias(AliasKind.REQUEST, content["request_id"]),
        "allowed_outcome": content["allowed_outcome"],
        "proposed_action": content["proposed_action"],
        "coverage": _project_coverage(content["coverage"]),
    }


_COVERAGE_FIELDS = ("required", "accounted_for", "passed", "failed", "blocked")


def _project_coverage(coverage: Any) -> dict[str, int]:
    # Coverage is non-identifying integer counters; exactly the known keys, no others.
    _require_fields(coverage, frozenset(_COVERAGE_FIELDS), "coverage")
    return {f: int(coverage[f]) for f in _COVERAGE_FIELDS}


_ENTITY_KIND: dict[str, AliasKind] = {
    "supplier": AliasKind.SUPPLIER,
    "purchase_order": AliasKind.PURCHASE_ORDER,
    "invoice_history": AliasKind.INVOICE,
    "employee": AliasKind.EMPLOYEE,
    "software": AliasKind.SOFTWARE,
}

_SUCCESS_PROJECTORS: dict[str, Callable[[dict[str, Any], AliasMap], dict[str, Any]]] = {
    tools.GET_ENTITY: _project_get_entity,
    tools.GET_RELATED_RECORDS: _project_get_related,
    tools.GET_POLICY: _project_get_policy,
    tools.VALIDATE_REQUEST: _project_validate_request,
    tools.SUBMIT_RECOMMENDATION: _project_submit_recommendation,
}


def project_tool_result(result: tools.ToolResult, aliases: AliasMap) -> dict[str, Any]:
    """Project one dispatched tool result (success or error) to approved facts.

    An error is projected to its fixed safe message plus any allowlisted structured
    extras. A success is projected by the per-tool rule. An unknown tool, an
    unknown error code, or a result whose structure has no rule fails closed with
    :class:`ProjectionError`.
    """
    if result.is_error:
        return _project_error(result)
    projector = _SUCCESS_PROJECTORS.get(result.tool)
    if projector is None:
        raise ProjectionError(f"no projection rule for tool {result.tool!r}")
    _require_fields(result.content, _RESULT_FIELDS[result.tool], f"{result.tool} result")
    try:
        return projector(result.content, aliases)
    except ProjectionError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        # A missing/malformed field in a result we thought we understood must fail
        # closed, never leak an unprojected fragment.
        raise ProjectionError(
            f"result for tool {result.tool!r} did not match its projection rule"
        ) from exc
