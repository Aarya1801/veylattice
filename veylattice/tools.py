"""The five native tool contracts and scoped, validated dispatch.

This module implements the first bounded portion of the Phase 3 agent surface
(see docs/ARCHITECTURE.md "Tool contracts"): the exact five native Claude tools,
strict typed argument validation, request-scoped dispatch, and the
current-investigation **retrieval ledger**. It deliberately contains:

* **no model/orchestration loop** — the agent loop, provider adapter, budgets and
  retries live in ``veylattice.agent`` (a later Phase 3 portion);
* **no state mutation, persistence, receipt assembly or approval** — those belong
  to the service/approval layers (Phase 4);
* **no shell/network/filesystem/SQL/approval tool** and no model-settable trusted
  values — the trusted request context is supplied by the application, never the
  model.

Design invariants enforced here:

* Exactly five allowlisted tools; any other name is denied with a typed error.
* Every tool's arguments are validated by a strict Pydantic model
  (``extra="forbid"``, bounded lengths/counts); malformed arguments return a
  typed error, never a raw stack trace.
* Scope is enforced by the repository against the request's *trusted case
  inputs*, so the model cannot widen access by passing foreign identifiers.
* The retrieval ledger records only what the agent actually retrieved —
  distinguishing a found record, a performed-but-empty lookup (negative
  evidence), an unreferenced lookup, and a required lookup never attempted
  (``EvidenceStatus.NOT_REQUESTED``). Evidence for policy evaluation is built from
  this ledger, **never** from ``FixtureRepository.collect_case_evidence``.
* ``expected_results.json`` (the evaluation oracle) is never read here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import config, policies
from .models import (
    BusinessRequest,
    CheckStatus,
    EvidenceStatus,
    FinanceEvidence,
    ItEvidence,
    Outcome,
    RetrievalEvidence,
    Workflow,
    outcomes_for,
)
from .privacy.aliasing import AliasKind, AliasMap, AliasScopeError
from .repository import FixtureRepository, ScopeError

# --------------------------------------------------------------------------- #
# Tool allowlist
# --------------------------------------------------------------------------- #

GET_ENTITY = "get_entity"
GET_RELATED_RECORDS = "get_related_records"
GET_POLICY = "get_policy"
VALIDATE_REQUEST = "validate_request"
SUBMIT_RECOMMENDATION = "submit_recommendation"

TOOL_NAMES: frozenset[str] = frozenset(
    {GET_ENTITY, GET_RELATED_RECORDS, GET_POLICY, VALIDATE_REQUEST, SUBMIT_RECOMMENDATION}
)

# Record types reachable per workflow (schema-level guidance; scope is still
# enforced by the repository regardless of what the model sends).
_ENTITY_TYPES_BY_WORKFLOW: dict[Workflow, tuple[str, ...]] = {
    Workflow.FINANCE: ("supplier", "purchase_order"),
    Workflow.IT: ("employee", "software"),
}
_RELATED_TYPES_BY_WORKFLOW: dict[Workflow, tuple[str, ...]] = {
    Workflow.FINANCE: ("invoice_history",),
    Workflow.IT: ("manager_approval", "licence"),
}

# Alias namespace for a ``get_entity.record_id``, keyed by the model-facing
# ``record_type``. Only these four types are retrievable by id; a ``record_type``
# outside this map is left untranslated so normal scope/validation rejects it.
_GET_ENTITY_ALIAS_KIND: dict[str, AliasKind] = {
    "supplier": AliasKind.SUPPLIER,
    "purchase_order": AliasKind.PURCHASE_ORDER,
    "employee": AliasKind.EMPLOYEE,
    "software": AliasKind.SOFTWARE,
}

# Typed error codes returned to the model (never a raw exception/stack trace).
UNKNOWN_TOOL = "unknown_tool"
INVALID_ARGUMENTS = "invalid_arguments"
SCOPE_DENIED = "scope_denied"
INCOMPLETE_INVESTIGATION = "incomplete_investigation"
POLICY_NOT_RETRIEVED = "policy_not_retrieved"
VALIDATION_NOT_CURRENT = "validation_not_current"
REQUEST_MISMATCH = "request_mismatch"
OUTCOME_MISMATCH = "outcome_mismatch"
UNSUPPORTED_ACTION = "unsupported_action"
INVALID_POLICY_REFERENCE = "invalid_policy_reference"
INVALID_FINDING = "invalid_finding"
MISSING_FINDING = "missing_finding"

# Payload bounds (documented caps; "Limit tool payloads, text length and fields").
_MAX_ID = 64
_MAX_POLICY_REF = 120
_MAX_SEVERITY = 32
_MAX_SUMMARY = 2000
_MAX_DRAFT = 4000
_MAX_NOTE = 500
_MAX_FINDINGS = 24
_MAX_REFS = 24

ShortId = Annotated[str, Field(min_length=1, max_length=_MAX_ID, strict=True)]
PolicyRef = Annotated[str, Field(min_length=1, max_length=_MAX_POLICY_REF, strict=True)]


# --------------------------------------------------------------------------- #
# Typed tool arguments (strict validation)
# --------------------------------------------------------------------------- #


class _Args(BaseModel):
    """Base for strict tool-argument models."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class GetEntityArgs(_Args):
    record_type: ShortId
    record_id: ShortId


class GetRelatedRecordsArgs(_Args):
    record_type: ShortId


class GetPolicyArgs(_Args):
    """``get_policy`` takes no arguments."""


class ValidateRequestArgs(_Args):
    """``validate_request`` takes no arguments."""


class Finding(_Args):
    """A single structured finding citing a stable check ID and evidence IDs."""

    check_id: ShortId
    evidence_refs: Annotated[tuple[ShortId, ...], Field(max_length=_MAX_REFS)] = ()
    note: Annotated[str, Field(max_length=_MAX_NOTE)] | None = None


class SubmitRecommendationArgs(_Args):
    request_id: ShortId
    outcome: Outcome
    severity: Annotated[str, Field(min_length=1, max_length=_MAX_SEVERITY)]
    summary: Annotated[str, Field(min_length=1, max_length=_MAX_SUMMARY)]
    findings: Annotated[tuple[Finding, ...], Field(max_length=_MAX_FINDINGS)] = ()
    policy_references: Annotated[tuple[PolicyRef, ...], Field(max_length=_MAX_REFS)] = ()
    proposed_action: Outcome
    communication_draft: Annotated[str, Field(min_length=1, max_length=_MAX_DRAFT)]


_ARG_MODELS: dict[str, type[_Args]] = {
    GET_ENTITY: GetEntityArgs,
    GET_RELATED_RECORDS: GetRelatedRecordsArgs,
    GET_POLICY: GetPolicyArgs,
    VALIDATE_REQUEST: ValidateRequestArgs,
    SUBMIT_RECOMMENDATION: SubmitRecommendationArgs,
}


# --------------------------------------------------------------------------- #
# Dispatch result
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ToolResult:
    """Outcome of one dispatched tool call.

    ``content`` is a JSON-serialisable dict. ``ok`` is ``False`` for any
    model-facing error (the agent loop, later, maps this to a provider
    ``tool_result`` with ``is_error=True``). On an error, ``content`` carries a
    typed ``error`` code and a safe ``message`` — never a stack trace.
    """

    tool: str
    ok: bool
    content: dict[str, Any]

    @property
    def is_error(self) -> bool:
        return not self.ok


def _error(tool: str, code: str, message: str, **extra: Any) -> ToolResult:
    return ToolResult(tool=tool, ok=False, content={"error": code, "message": message, **extra})


def _format_validation(exc: ValidationError) -> str:
    """Summarise a validation error without echoing input values or a stack trace."""
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "(root)"
        parts.append(f"{loc}: {err['msg']}")
    return "; ".join(parts)


# --------------------------------------------------------------------------- #
# Current-investigation retrieval ledger
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Category:
    """A required retrieval category for a request, derived from trusted inputs."""

    key: str  # stable ledger key
    record_type: str  # model-facing record_type
    kind: str  # "entity" | "related" | "no_reference"
    record_id: str | None  # expected scoped identifier (None only for no_reference)
    source: str  # provenance label


def _source_files(request: BusinessRequest) -> tuple[str, str]:
    """The ``(finance, identity)`` provenance prefixes for a request's ledger.

    A request in the reserved generated namespace (v1.2 discovery cases, ``DSC-``)
    is served from the pinned synthetic dataset, so its evidence is labelled with
    that file; every other request keeps the exact legacy fixture labels, so v1.1
    receipts are byte-identical. Both the agent's observed ledger and the canonical
    replay in ``approvals.canonical_evidence`` build their entries here, so receipt
    verification compares like with like.
    """
    if request.request_id.startswith(config.GENERATED_REQUEST_PREFIX):
        return config.SYNTHETIC_SOURCE_LABEL, config.SYNTHETIC_SOURCE_LABEL
    return config.FINANCE_FILE, config.IDENTITY_FILE


def _retrieval_plan(request: BusinessRequest) -> tuple[_Category, ...]:
    """The exact ordered set of scoped retrievals a complete investigation needs.

    Mirrors the deterministic scope of ``repository.collect_case_evidence`` but is
    used only to track what the agent *actually* retrieves; nothing here performs
    a lookup.
    """
    finance_file, identity_file = _source_files(request)
    if request.workflow is Workflow.FINANCE:
        fi = request.finance_inputs
        assert fi is not None  # guaranteed by BusinessRequest validation
        if fi.po_ref is None:
            po = _Category(
                "purchase_order",
                "purchase_order",
                "no_reference",
                None,
                f"{finance_file}:purchase_orders",
            )
        else:
            po = _Category(
                "purchase_order",
                "purchase_order",
                "entity",
                fi.po_ref,
                f"{finance_file}:purchase_orders",
            )
        return (
            _Category(
                "supplier",
                "supplier",
                "entity",
                fi.supplier_ref,
                f"{finance_file}:suppliers",
            ),
            po,
            _Category(
                "invoice_history",
                "invoice_history",
                "related",
                fi.supplier_ref,
                f"{finance_file}:invoice_history",
            ),
        )
    it = request.it_inputs
    assert it is not None  # guaranteed by BusinessRequest validation
    return (
        _Category("employee", "employee", "entity", it.employee_ref, f"{identity_file}:employees"),
        _Category(
            "software",
            "software",
            "entity",
            it.software_ref,
            f"{identity_file}:software_catalogue",
        ),
        _Category(
            "manager_approval",
            "manager_approval",
            "related",
            f"{it.employee_ref}:{it.software_ref}",
            f"{identity_file}:manager_approvals",
        ),
        _Category("licence", "licence", "related", it.software_ref, f"{identity_file}:licences"),
    )


class RetrievalLedger:
    """Records the current investigation's *observed* scoped retrievals.

    The ledger distinguishes the four retrieval states the domain models
    (``EvidenceStatus``): a found record (``RETRIEVED``), a performed-but-empty
    lookup (``ABSENT``), a lookup with no reference to resolve (``NO_REFERENCE``),
    and a required lookup the agent never attempted (``NOT_REQUESTED``). Evidence
    for policy evaluation is assembled only from attempted retrievals; an
    incomplete investigation is reported, not silently completed.
    """

    def __init__(self, request: BusinessRequest) -> None:
        self._request = request
        self._plan = _retrieval_plan(request)
        self._by_key = {c.key: c for c in self._plan}
        self._entities: dict[str, Any] = {}  # key -> record | None
        self._related: dict[str, tuple] = {}  # key -> tuple of records
        self._attempted: set[str] = set()
        # Monotonic counter bumped on every recorded retrieval, so a validation
        # taken at one state can be detected as stale after later retrieval.
        self._revision = 0

    @property
    def revision(self) -> int:
        """A token for the current retrieval state (bumps on each recording)."""
        return self._revision

    # -- recording --------------------------------------------------------- #

    def record_entity(self, record_type: str, record_id: str, record: Any) -> None:
        category = self._category_for(record_type, "entity")
        if record_id != category.record_id:
            # Scope enforcement should already guarantee this; defend anyway.
            raise ValueError(f"record_id {record_id!r} is not the scoped {record_type} reference")
        self._entities[category.key] = record
        self._attempted.add(category.key)
        self._revision += 1

    def record_related(self, record_type: str, records: tuple) -> None:
        category = self._category_for(record_type, "related")
        self._related[category.key] = tuple(records)
        self._attempted.add(category.key)
        self._revision += 1

    def _category_for(self, record_type: str, kind: str) -> _Category:
        for category in self._plan:
            if category.record_type == record_type and category.kind == kind:
                return category
        raise ValueError(f"{record_type!r} is not a {kind} retrieval for this request")

    # -- completeness ------------------------------------------------------ #

    def _required_keys(self) -> tuple[str, ...]:
        # ``no_reference`` categories need no tool call; they are pre-satisfied.
        return tuple(c.key for c in self._plan if c.kind != "no_reference")

    def missing_record_types(self) -> tuple[str, ...]:
        return tuple(
            self._by_key[key].record_type
            for key in self._required_keys()
            if key not in self._attempted
        )

    def is_complete(self) -> bool:
        return not self.missing_record_types()

    # -- observed evidence ------------------------------------------------- #

    def observed_ledger(self) -> tuple[RetrievalEvidence, ...]:
        """All retrieval entries observed so far, in canonical order.

        Categories not yet attempted are reported as ``NOT_REQUESTED`` (except a
        ``no_reference`` category, always ``NO_REFERENCE``). Always safe to call;
        used for reporting and tests, not for evaluation.
        """
        return tuple(self._entry_for(category) for category in self._plan)

    def _entry_for(self, category: _Category) -> RetrievalEvidence:
        if category.kind == "no_reference":
            return RetrievalEvidence(
                record_type=category.record_type,
                record_id=None,
                status=EvidenceStatus.NO_REFERENCE,
                source=category.source,
                detail="no reference supplied in the request",
            )
        if category.key not in self._attempted:
            return RetrievalEvidence(
                record_type=category.record_type,
                record_id=category.record_id,
                status=EvidenceStatus.NOT_REQUESTED,
                source=category.source,
                detail="required lookup not yet attempted by the agent",
            )
        if category.kind == "entity":
            record = self._entities[category.key]
            found = record is not None
            return RetrievalEvidence(
                record_type=category.record_type,
                record_id=category.record_id,
                status=EvidenceStatus.RETRIEVED if found else EvidenceStatus.ABSENT,
                source=category.source,
                detail=None if found else f"{category.record_type} record not found",
            )
        records = self._related[category.key]
        found = len(records) > 0
        return RetrievalEvidence(
            record_type=category.record_type,
            record_id=category.record_id,
            status=EvidenceStatus.RETRIEVED if found else EvidenceStatus.ABSENT,
            source=category.source,
            detail=f"{len(records)} record(s)",
        )

    def build_evidence(self) -> FinanceEvidence | ItEvidence:
        """Assemble typed evidence from the attempted retrievals only.

        Raises ``ValueError`` if the investigation is incomplete; callers must
        check :meth:`is_complete` first and surface a typed error to the model.
        """
        if not self.is_complete():
            raise ValueError("investigation is incomplete; cannot build evidence")
        retrieval = self.observed_ledger()
        if self._request.workflow is Workflow.FINANCE:
            po_category = self._by_key["purchase_order"]
            purchase_order = (
                None if po_category.kind == "no_reference" else self._entities["purchase_order"]
            )
            return FinanceEvidence(
                supplier=self._entities["supplier"],
                purchase_order=purchase_order,
                invoice_history=self._related["invoice_history"],
                retrieval=retrieval,
            )
        return ItEvidence(
            employee=self._entities["employee"],
            software=self._entities["software"],
            approvals=self._related["manager_approval"],
            licence=self._related["licence"][0] if self._related["licence"] else None,
            retrieval=retrieval,
        )


# --------------------------------------------------------------------------- #
# Request-scoped dispatch
# --------------------------------------------------------------------------- #


class ToolSession:
    """Request-scoped, validated dispatch of the five native tools.

    One session serves one investigation of one request. The trusted request
    context is loaded from the repository by ID (supplied by the application,
    never the model) and held immutably. The session owns the retrieval ledger,
    performs no model calls and mutates no persistent state.
    """

    def __init__(
        self,
        repository: FixtureRepository,
        request_id: str,
        *,
        alias_map: AliasMap | None = None,
    ) -> None:
        self._repo = repository
        self._request = repository.get_request(request_id)
        # Run-scoped inbound alias translation. When an ``AliasMap`` is supplied (the
        # live privacy boundary is active), incoming aliases are resolved to
        # canonical ids BEFORE Pydantic validation and every authoritative read, so
        # the ledger and citation checks still compare canonical values while the
        # provider transcript stays alias-only (PRIVACY §3; ARCHITECTURE §4.3). When
        # it is ``None`` (offline / sample / existing v1.1 paths), dispatch is
        # byte-identical to before — no translation happens.
        self._alias_map = alias_map
        self._ledger = RetrievalLedger(self._request)
        # Mandatory tool-activity tracking (ARCHITECTURE.md "Tool contracts"):
        # a recommendation is valid only after the policy has been retrieved and
        # the deterministic validation has succeeded against the CURRENT ledger
        # state. ``_validation_revision`` records the ledger revision at the last
        # successful ``validate_request``; later retrieval makes it stale.
        self._policy_retrieved = False
        self._validation_revision: int | None = None

    @property
    def request(self) -> BusinessRequest:
        return self._request

    @property
    def alias_map(self) -> AliasMap | None:
        """The run-scoped alias map, or ``None`` when the boundary is inactive."""
        return self._alias_map

    @property
    def ledger(self) -> RetrievalLedger:
        return self._ledger

    @property
    def policy_retrieved(self) -> bool:
        """Whether ``get_policy`` has been successfully called at least once."""
        return self._policy_retrieved

    @property
    def validation_is_current(self) -> bool:
        """Whether ``validate_request`` succeeded against the current ledger state."""
        return (
            self._validation_revision is not None
            and self._validation_revision == self._ledger.revision
        )

    # -- tool schemas ------------------------------------------------------ #

    def tool_schemas(self) -> list[dict[str, Any]]:
        """The five native tool definitions for the Messages API, scoped to this
        request's workflow (record-type and outcome enums are narrowed)."""
        workflow = self._request.workflow
        entity_types = list(_ENTITY_TYPES_BY_WORKFLOW[workflow])
        related_types = list(_RELATED_TYPES_BY_WORKFLOW[workflow])
        outcomes = sorted(o.value for o in outcomes_for(workflow))
        return [
            {
                "name": GET_ENTITY,
                "description": (
                    "Retrieve one record scoped to this case by type and identifier. "
                    "Only the case's own referenced records are accessible; any other "
                    "identifier is denied. Returns the record or an explicit 'not found'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "record_type": {"type": "string", "enum": entity_types},
                        "record_id": {"type": "string", "maxLength": _MAX_ID},
                    },
                    "required": ["record_type", "record_id"],
                    "additionalProperties": False,
                },
            },
            {
                "name": GET_RELATED_RECORDS,
                "description": (
                    "Retrieve the case-scoped related records of a type (for finance: "
                    "prior invoice history for the supplier; for IT: manager approvals "
                    "or licence availability). Returns a list that may be empty."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "record_type": {"type": "string", "enum": related_types},
                    },
                    "required": ["record_type"],
                    "additionalProperties": False,
                },
            },
            {
                "name": GET_POLICY,
                "description": (
                    "Return the applicable policy for this case: policy ID, version, "
                    "the ordered required checks with their references, and the permitted "
                    "outcomes. The policy is authoritative; do not infer rules from it."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
            {
                "name": VALIDATE_REQUEST,
                "description": (
                    "Evaluate the trusted case inputs against the evidence retrieved so "
                    "far and return the deterministic typed checks (pass/fail/blocked), "
                    "coverage and the single allowed outcome. If required records have "
                    "not been retrieved, returns a typed error naming the missing "
                    "categories. The outcome is decided by policy code, not by you."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
            {
                "name": SUBMIT_RECOMMENDATION,
                "description": (
                    "Submit the final recommendation. The proposed action must equal the "
                    "deterministic allowed outcome, every failed or blocked check must be "
                    "represented by a finding, and all cited policy references and "
                    "evidence IDs must be valid. Trusted values cannot be overridden."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "request_id": {"type": "string", "maxLength": _MAX_ID},
                        "outcome": {"type": "string", "enum": outcomes},
                        "severity": {"type": "string", "maxLength": _MAX_SEVERITY},
                        "summary": {"type": "string", "maxLength": _MAX_SUMMARY},
                        "findings": {
                            "type": "array",
                            "maxItems": _MAX_FINDINGS,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "check_id": {"type": "string", "maxLength": _MAX_ID},
                                    "evidence_refs": {
                                        "type": "array",
                                        "maxItems": _MAX_REFS,
                                        "items": {"type": "string", "maxLength": _MAX_ID},
                                    },
                                    "note": {"type": "string", "maxLength": _MAX_NOTE},
                                },
                                "required": ["check_id"],
                                "additionalProperties": False,
                            },
                        },
                        "policy_references": {
                            "type": "array",
                            "maxItems": _MAX_REFS,
                            "items": {"type": "string", "maxLength": _MAX_POLICY_REF},
                        },
                        "proposed_action": {"type": "string", "enum": outcomes},
                        "communication_draft": {"type": "string", "maxLength": _MAX_DRAFT},
                    },
                    "required": [
                        "request_id",
                        "outcome",
                        "severity",
                        "summary",
                        "proposed_action",
                        "communication_draft",
                    ],
                    "additionalProperties": False,
                },
            },
        ]

    # -- dispatch ---------------------------------------------------------- #

    def dispatch(self, tool_name: str, arguments: Mapping[str, Any]) -> ToolResult:
        """Validate and route one tool call, returning a typed result or error."""
        if tool_name not in TOOL_NAMES:
            return _error(tool_name, UNKNOWN_TOOL, f"tool {tool_name!r} is not available")

        # Run-scoped inbound alias translation, BEFORE Pydantic validation and any
        # authoritative read. A no-op when no alias map is bound; otherwise an
        # unknown alias or a kind mismatch is denied with a fixed ``scope_denied``.
        if self._alias_map is not None:
            try:
                arguments = self._translate_inbound(tool_name, arguments)
            except AliasScopeError as exc:
                return _error(tool_name, SCOPE_DENIED, str(exc))

        arg_model = _ARG_MODELS[tool_name]
        try:
            args = arg_model.model_validate(dict(arguments))
        except ValidationError as exc:
            return _error(tool_name, INVALID_ARGUMENTS, _format_validation(exc))

        if isinstance(args, GetEntityArgs):
            return self._get_entity(args)
        if isinstance(args, GetRelatedRecordsArgs):
            return self._get_related_records(args)
        if isinstance(args, GetPolicyArgs):
            return self._get_policy()
        if isinstance(args, ValidateRequestArgs):
            return self._validate_request()
        assert isinstance(args, SubmitRecommendationArgs)
        return self._submit_recommendation(args)

    # -- inbound alias translation ----------------------------------------- #

    def _translate_inbound(self, tool_name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Resolve the aliases a live model may send back to canonical ids.

        Exactly three argument locations are translated (PRIVACY §3; ARCHITECTURE
        §4.3): ``get_entity.record_id``, ``submit_recommendation.request_id`` and
        every ``submit_recommendation.findings[*].evidence_refs``. A malformed shape
        is left untouched so the strict argument model still reports
        ``invalid_arguments``; an alias that is unknown or of the wrong kind raises
        :class:`AliasScopeError`, which dispatch maps to ``scope_denied``.
        """
        alias_map = self._alias_map
        assert alias_map is not None  # dispatch only calls this when a map is bound
        translated = dict(arguments)

        if tool_name == GET_ENTITY:
            record_type = translated.get("record_type")
            record_id = translated.get("record_id")
            kind = _GET_ENTITY_ALIAS_KIND.get(record_type) if isinstance(record_type, str) else None
            if kind is not None and isinstance(record_id, str):
                translated["record_id"] = alias_map.to_canonical(kind, record_id)
            return translated

        if tool_name == SUBMIT_RECOMMENDATION:
            request_id = translated.get("request_id")
            if isinstance(request_id, str):
                translated["request_id"] = alias_map.to_canonical(AliasKind.REQUEST, request_id)
            findings = translated.get("findings")
            if isinstance(findings, (list, tuple)):
                translated["findings"] = [self._translate_finding(f) for f in findings]
            return translated

        return translated

    def _translate_finding(self, finding: Any) -> Any:
        alias_map = self._alias_map
        assert alias_map is not None
        if not isinstance(finding, Mapping):
            return finding
        new = dict(finding)
        refs = new.get("evidence_refs")
        if isinstance(refs, (list, tuple)):
            new["evidence_refs"] = [
                alias_map.to_canonical(AliasKind.EVIDENCE, ref) if isinstance(ref, str) else ref
                for ref in refs
            ]
        return new

    # -- handlers ---------------------------------------------------------- #

    def _get_entity(self, args: GetEntityArgs) -> ToolResult:
        rid = self._request.request_id
        try:
            record = self._repo.get_entity(rid, args.record_type, args.record_id)
        except ScopeError as exc:
            return _error(GET_ENTITY, SCOPE_DENIED, str(exc))
        self._ledger.record_entity(args.record_type, args.record_id, record)
        return ToolResult(
            tool=GET_ENTITY,
            ok=True,
            content={
                "record_type": args.record_type,
                "record_id": args.record_id,
                "found": record is not None,
                "record": record.model_dump(mode="json") if record is not None else None,
            },
        )

    def _get_related_records(self, args: GetRelatedRecordsArgs) -> ToolResult:
        rid = self._request.request_id
        try:
            records = self._repo.get_related_records(rid, args.record_type)
        except ScopeError as exc:
            return _error(GET_RELATED_RECORDS, SCOPE_DENIED, str(exc))
        self._ledger.record_related(args.record_type, records)
        return ToolResult(
            tool=GET_RELATED_RECORDS,
            ok=True,
            content={
                "record_type": args.record_type,
                "count": len(records),
                "records": [r.model_dump(mode="json") for r in records],
            },
        )

    def _get_policy(self) -> ToolResult:
        workflow = self._request.workflow
        catalogue = self._repo.catalogue
        self._policy_retrieved = True
        checks = [
            {
                "check_id": check_id,
                "label": catalogue.label(workflow, check_id),
                "policy_reference": catalogue.reference(workflow, check_id),
            }
            for check_id in catalogue.required_check_ids(workflow)
        ]
        return ToolResult(
            tool=GET_POLICY,
            ok=True,
            content={
                "policy_id": catalogue.policy_id(workflow),
                "policy_version": catalogue.version(workflow),
                "checks": checks,
                "permitted_outcomes": sorted(o.value for o in outcomes_for(workflow)),
            },
        )

    def _validate_request(self) -> ToolResult:
        missing = self._ledger.missing_record_types()
        if missing:
            return _error(
                VALIDATE_REQUEST,
                INCOMPLETE_INVESTIGATION,
                "required records have not been retrieved",
                missing_record_types=list(missing),
            )
        evidence = self._ledger.build_evidence()
        # Defensive: the ledger is built from scoped reads, so these never fail in
        # practice, but a contradiction must surface as a typed error, not a crash.
        try:
            policies.validate_retrieval_ledger(self._request, evidence)
            evaluation = policies.evaluate(self._request, evidence, self._repo.catalogue)
        except (policies.EvidenceIntegrityError, TypeError) as exc:
            return _error(VALIDATE_REQUEST, INVALID_ARGUMENTS, str(exc))
        # Bind this successful validation to the current ledger state; later
        # retrieval activity bumps the ledger revision and makes it stale.
        self._validation_revision = self._ledger.revision
        return ToolResult(
            tool=VALIDATE_REQUEST,
            ok=True,
            content={
                "policy_id": evaluation.policy_id,
                "policy_version": evaluation.policy_version,
                "allowed_outcome": evaluation.allowed_outcome.value,
                "coverage": evaluation.coverage.model_dump(mode="json"),
                "checks": [c.model_dump(mode="json") for c in evaluation.checks],
            },
        )

    def _submit_recommendation(self, args: SubmitRecommendationArgs) -> ToolResult:
        # 1. The model cannot target another case.
        if args.request_id != self._request.request_id:
            return _error(
                SUBMIT_RECOMMENDATION,
                REQUEST_MISMATCH,
                f"request_id {args.request_id!r} does not match the case under investigation",
            )

        # 2. The investigation must be complete before a recommendation is valid.
        missing = self._ledger.missing_record_types()
        if missing:
            return _error(
                SUBMIT_RECOMMENDATION,
                INCOMPLETE_INVESTIGATION,
                "cannot recommend before retrieving all required records",
                missing_record_types=list(missing),
            )

        # 2a. Mandatory tool activity: the policy must have been retrieved and the
        #     deterministic validation must have succeeded against the CURRENT
        #     ledger state. This blocks a guessed outcome that skips get_policy or
        #     validate_request, and a validation made stale by later retrieval.
        if not self._policy_retrieved:
            return _error(
                SUBMIT_RECOMMENDATION,
                POLICY_NOT_RETRIEVED,
                "retrieve the applicable policy with get_policy before recommending",
            )
        if not self.validation_is_current:
            return _error(
                SUBMIT_RECOMMENDATION,
                VALIDATION_NOT_CURRENT,
                "call validate_request on the current evidence before recommending",
            )

        # 3. Recompute the canonical outcome from the observed evidence.
        evidence = self._ledger.build_evidence()
        try:
            policies.validate_retrieval_ledger(self._request, evidence)
            evaluation = policies.evaluate(self._request, evidence, self._repo.catalogue)
        except (policies.EvidenceIntegrityError, TypeError) as exc:
            return _error(SUBMIT_RECOMMENDATION, INVALID_ARGUMENTS, str(exc))

        workflow = self._request.workflow
        permitted = outcomes_for(workflow)
        canonical = evaluation.allowed_outcome

        # 4. Outcome and proposed action must be permitted and canonical.
        if args.proposed_action not in permitted or args.outcome not in permitted:
            return _error(
                SUBMIT_RECOMMENDATION,
                UNSUPPORTED_ACTION,
                f"outcome/action must be one of {sorted(o.value for o in permitted)}",
            )
        if args.proposed_action != canonical or args.outcome != canonical:
            return _error(
                SUBMIT_RECOMMENDATION,
                OUTCOME_MISMATCH,
                "proposed outcome/action does not match the deterministic allowed outcome",
                allowed_outcome=canonical.value,
            )

        # 5. Cited policy references must all be real references for this policy.
        valid_refs = {c.policy_reference for c in evaluation.checks}
        bad_refs = [ref for ref in args.policy_references if ref not in valid_refs]
        if bad_refs:
            return _error(
                SUBMIT_RECOMMENDATION,
                INVALID_POLICY_REFERENCE,
                f"unknown policy reference(s): {bad_refs}",
            )

        # 6. Findings must cite real checks and their evidence set must EQUAL the
        #    cited check's canonical evidence set (not merely be a subset) — so a
        #    missing, partial, extra or unrelated citation is rejected, and every
        #    failed or blocked check must be represented. A check whose canonical
        #    evidence set is empty (e.g. a blocked dependency) admits no evidence
        #    references at all.
        canonical_evidence: dict[str, frozenset[str]] = {
            c.check_id: frozenset(c.evidence_refs) for c in evaluation.checks
        }

        for finding in args.findings:
            if finding.check_id not in canonical_evidence:
                return _error(
                    SUBMIT_RECOMMENDATION,
                    INVALID_FINDING,
                    f"finding cites unknown check_id {finding.check_id!r}",
                )
            required = canonical_evidence[finding.check_id]
            cited = frozenset(finding.evidence_refs)
            if cited != required:
                return _error(
                    SUBMIT_RECOMMENDATION,
                    INVALID_FINDING,
                    f"finding for {finding.check_id!r} must cite exactly this check's "
                    f"evidence {sorted(required)}, not {sorted(cited)}",
                )

        cited = {f.check_id for f in args.findings}
        unrepresented = sorted(
            c.check_id
            for c in evaluation.checks
            if c.status in (CheckStatus.FAIL, CheckStatus.BLOCKED) and c.check_id not in cited
        )
        if unrepresented:
            return _error(
                SUBMIT_RECOMMENDATION,
                MISSING_FINDING,
                "every failed or blocked check must be represented by a finding",
                unrepresented_checks=unrepresented,
            )

        # Accepted. No receipt is built and no state is mutated here (that is the
        # service/approval layer, Phase 4); this is the deterministic gate only.
        return ToolResult(
            tool=SUBMIT_RECOMMENDATION,
            ok=True,
            content={
                "accepted": True,
                "request_id": self._request.request_id,
                "allowed_outcome": canonical.value,
                "proposed_action": args.proposed_action.value,
                "coverage": evaluation.coverage.model_dump(mode="json"),
            },
        )
