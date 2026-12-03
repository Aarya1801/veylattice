"""Phase 5 independent-review corrections — targeted regression tests.

One focused test group per finding (H1, H2, M1, M2, M3, M4, M5, L1). All offline:
no live model, no paid call, fake credentials and a fake transport only.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from veylattice import config
from veylattice.agent import Investigator, ToolCallTrace
from veylattice.models import RequestState
from veylattice.repository import FixtureRepository, connect, initialise_schema, open_database
from veylattice.sampling import SampleInvestigator
from veylattice.service import UNKNOWN_MODE, InvestigationService

REPO_ROOT = Path(__file__).resolve().parent.parent
FINANCE_CASE = "FIN-001"
IT_CASE = "IT-001"


@pytest.fixture
def repo() -> FixtureRepository:
    return FixtureRepository()


def _service(
    repo: FixtureRepository, *, mode: str = "sample", db_path=None
) -> InvestigationService:
    conn = open_database(":memory:") if db_path is None else _reopen(db_path)
    return InvestigationService(conn, repo, SampleInvestigator(repo), mode=mode)


def _reopen(db_path):
    conn = open_database(str(db_path))
    conn.close()
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# --------------------------------------------------------------------------- #
# H1 — single authoritative credential resolver (documented precedence)
# --------------------------------------------------------------------------- #


def _write_env(tmp_path: Path, key: str | None) -> Path:
    target = tmp_path / ".env"
    target.write_text("" if key is None else f"ANTHROPIC_API_KEY={key}\n", encoding="utf-8")
    return target


def test_h1_resolver_environment_only(tmp_path: Path) -> None:
    env_file = _write_env(tmp_path, None)  # .env present but empty
    env = {"ANTHROPIC_API_KEY": "env-key"}
    assert config.resolve_api_key(env, env_file_path=env_file) == "env-key"
    assert config.api_key_available(env, env_file_path=env_file)


def test_h1_resolver_env_file_only(tmp_path: Path) -> None:
    env_file = _write_env(tmp_path, "file-key")
    assert config.resolve_api_key({}, env_file_path=env_file) == "file-key"
    assert config.api_key_available({}, env_file_path=env_file)


def test_h1_resolver_both_environment_wins(tmp_path: Path) -> None:
    # Documented precedence: the process environment overrides the .env file.
    env_file = _write_env(tmp_path, "file-key")
    env = {"ANTHROPIC_API_KEY": "env-key"}
    assert config.resolve_api_key(env, env_file_path=env_file) == "env-key"


def test_h1_resolver_neither(tmp_path: Path) -> None:
    env_file = _write_env(tmp_path, None)
    assert config.resolve_api_key({}, env_file_path=env_file) is None
    assert not config.api_key_available({}, env_file_path=env_file)


def test_h1_selection_uses_same_resolved_key_for_availability_and_transport(repo) -> None:
    # The availability decision and the transport's key come from the ONE resolver,
    # proven here with a fake resolver + a fake transport (no real credentials).
    from veylattice import ui

    built: dict[str, str] = {}

    def fake_transport(key, *, model):
        built["key"] = key
        built["model"] = model
        return object()  # a stand-in transport; Investigator stores it unused here

    inv, enabled, reason = ui._select_investigator(
        "live",
        repo,
        model="claude-haiku-5-5",
        resolve_key=lambda: "fake-key",
        build_transport=fake_transport,
    )
    assert enabled and reason == ""
    assert isinstance(inv, Investigator)
    assert built == {"key": "fake-key", "model": "claude-haiku-5-5"}


def test_h1_selection_disabled_when_resolver_finds_no_key(repo) -> None:
    from veylattice import ui

    inv, enabled, reason = ui._select_investigator(
        "live", repo, model="m", resolve_key=lambda: None, build_transport=_fail_transport
    )
    assert not enabled
    assert "ANTHROPIC_API_KEY" in reason
    assert isinstance(inv, ui._DisabledInvestigator)


def _fail_transport(*args, **kwargs):  # pragma: no cover - must never be called
    raise AssertionError("transport must not be built when no key is resolved")


# --------------------------------------------------------------------------- #
# H2 — immutable run provenance, rendered by the run's own mode
# --------------------------------------------------------------------------- #


def test_h2_run_records_its_mode(repo) -> None:
    svc = _service(repo, mode="sample")
    result = svc.start_investigation(FINANCE_CASE)
    assert svc.run_provenance(result.run_id) == "sample"


def test_h2_provenance_survives_cross_mode_reopen(tmp_path: Path, repo) -> None:
    db_path = tmp_path / "prov.db"
    svc = _service(repo, mode="sample", db_path=db_path)
    result = svc.start_investigation(FINANCE_CASE)
    run_id = result.run_id
    svc.connection.close()

    # Reopen the SAME database with a different app mode.
    reopened = InvestigationService(
        _reopen(db_path), repo, SampleInvestigator(repo), mode="live", seed=False
    )
    # The run keeps the mode it was started in, not the app's current mode.
    assert reopened.run_provenance(run_id) == "sample"
    reopened.connection.close()


def test_h2_legacy_run_without_mode_is_unknown(repo) -> None:
    from veylattice import audit

    svc = _service(repo, mode="sample")
    # Simulate a legacy started event that predates provenance (no "mode" key).
    from veylattice.repository import insert_investigation, transaction

    with transaction(svc.connection):
        insert_investigation(
            svc.connection,
            run_id="legacy-run",
            request_id=IT_CASE,
            status="running",
            started_at="2026-01-01T00:00:00+00:00",
        )
        audit.record_event(
            svc.connection,
            request_id=IT_CASE,
            run_id="legacy-run",
            event_type=audit.EVENT_INVESTIGATION_STARTED,
            detail={"run_id": "legacy-run"},  # no mode — legacy
        )
    assert svc.run_provenance("legacy-run") == UNKNOWN_MODE
    assert svc.run_provenance("no-such-run") == UNKNOWN_MODE


# --------------------------------------------------------------------------- #
# M1 — re-verify the persisted receipt before showing "Verified"
# --------------------------------------------------------------------------- #


def test_m1_genuine_receipt_verifies_for_display(repo) -> None:
    svc = _service(repo, mode="sample")
    svc.start_investigation(FINANCE_CASE)
    assert svc.verify_current_receipt(FINANCE_CASE) is True


def test_m1_tampered_receipt_is_not_shown_verified_and_cannot_be_approved(repo) -> None:
    from veylattice.approvals import ReceiptVerificationError
    from veylattice.repository import current_run, transaction

    svc = _service(repo, mode="sample")
    svc.start_investigation(FINANCE_CASE)
    run = current_run(svc.connection, FINANCE_CASE)
    tampered = run["receipt_json"].replace("Synthetic sample", "TAMPERED", 1)
    assert tampered != run["receipt_json"]
    with transaction(svc.connection):
        svc.connection.execute(
            "UPDATE investigations SET receipt_json = ? WHERE run_id = ?",
            (tampered, run["run_id"]),
        )

    # Display: the tampered receipt must NOT be reported verified.
    assert svc.verify_current_receipt(FINANCE_CASE) is False
    # Safeguard: approval still refuses it (unchanged approval re-verification).
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW
    with pytest.raises(ReceiptVerificationError):
        svc.approve(FINANCE_CASE)


# --------------------------------------------------------------------------- #
# M2 — bounded, allowlisted execution DTO + run-level audit filtering
# --------------------------------------------------------------------------- #


def test_m2_safe_tool_event_allowlist_and_bounding() -> None:
    from dataclasses import fields

    from veylattice.ui import SafeToolEvent

    trace = ToolCallTrace(
        index=1,
        tool="get_entity",
        ok=True,
        duration_ms=12.345,
        error_code=None,
        detail="found=True",
        args="record_type=supplier",
    )
    event = SafeToolEvent.from_trace(trace)
    # The DTO is the allowlist: exactly these observable fields, nothing else.
    assert {f.name for f in fields(SafeToolEvent)} == {
        "index",
        "tool",
        "ok",
        "duration_ms",
        "error_code",
        "arguments",
        "result",
    }
    assert event.arguments == "record_type=supplier"
    assert event.result == "found=True"
    assert event.duration_ms == 12.3  # rounded
    assert event.error_code == ""  # None normalised


def test_m2_safe_tool_event_sanitises_unrecognised_tool_name() -> None:
    # An unknown tool's name is attacker-controlled and must never be displayed
    # verbatim; a real tool name is shown as-is.
    from veylattice.ui import SafeToolEvent

    hostile = ToolCallTrace(
        index=1,
        tool="exfiltrate`[x](http://evil)`",
        ok=False,
        duration_ms=1.0,
        error_code="unknown_tool",
        detail="unknown tool (denied)",
        args=None,
    )
    event = SafeToolEvent.from_trace(hostile)
    assert event.tool == "(unrecognised tool)"
    assert "evil" not in event.tool and "`" not in event.tool

    known = ToolCallTrace(index=2, tool="get_policy", ok=True, duration_ms=1.0)
    assert SafeToolEvent.from_trace(known).tool == "get_policy"


def test_m2_safe_tool_event_bounds_long_summaries() -> None:
    from veylattice.ui import SafeToolEvent

    trace = ToolCallTrace(
        index=1,
        tool="get_entity",
        ok=True,
        duration_ms=1.0,
        error_code=None,
        detail="y" * 500,
        args="z" * 500,
    )
    event = SafeToolEvent.from_trace(trace)
    assert len(event.result) <= 160 and event.result.endswith("…")
    assert len(event.arguments) <= 160 and event.arguments.endswith("…")


def test_m2_trace_summaries_use_only_approved_result_content() -> None:
    # Summaries are built ONLY from a successfully dispatched result's approved
    # content — never from raw model arguments — so raw identifiers, free text and
    # raw error messages can never appear (M2 corrective review).
    from veylattice.agent import _trace_args, _trace_detail
    from veylattice.tools import (
        GET_ENTITY,
        GET_POLICY,
        GET_RELATED_RECORDS,
        INVALID_ARGUMENTS,
        SCOPE_DENIED,
        SUBMIT_RECOMMENDATION,
        UNKNOWN_TOOL,
        VALIDATE_REQUEST,
        ToolResult,
        _error,
    )

    # get_entity OK: the approved record_type is shown; the raw record_id NEVER is.
    ok_entity = ToolResult(
        GET_ENTITY,
        True,
        {
            "record_type": "supplier",
            "record_id": "SENSITIVE-SECRET-ID",
            "found": True,
            "record": {"name": "SECRET NAME"},
        },
    )
    assert _trace_args(ok_entity) == "record_type=supplier"
    assert "SENSITIVE" not in (_trace_args(ok_entity) or "")
    assert _trace_detail(ok_entity) == "found=True"

    # An arbitrary (non-approved) record_type is not echoed at all.
    assert _trace_args(ToolResult(GET_ENTITY, True, {"record_type": "`evil`"})) is None

    rel = ToolResult(GET_RELATED_RECORDS, True, {"record_type": "invoice_history", "count": 2})
    assert _trace_args(rel) == "record_type=invoice_history"
    assert _trace_detail(rel) == "count=2"

    # No-argument tools summarise their arguments to nothing.
    policy = ToolResult(GET_POLICY, True, {"policy_version": "pol-v1"})
    assert _trace_args(policy) is None
    assert _trace_detail(policy) == "policy_version=pol-v1"
    assert _trace_args(ToolResult(VALIDATE_REQUEST, True, {"allowed_outcome": "x"})) is None

    # submit OK: canonical, policy-derived enums only (no severity/summary/draft).
    sub = ToolResult(
        SUBMIT_RECOMMENDATION,
        True,
        {
            "accepted": True,
            "request_id": "FIN-001",
            "allowed_outcome": "mark_ready_for_processing",
            "proposed_action": "mark_ready_for_processing",
            "coverage": {},
        },
    )
    assert _trace_args(sub) == (
        "outcome=mark_ready_for_processing, proposed_action=mark_ready_for_processing"
    )

    # Errors: a fixed description; the raw message (which echoes model input) is
    # NEVER shown; a rejected call has no argument summary.
    unknown = _error("exfiltrate`secret`", UNKNOWN_TOOL, "tool 'exfiltrate`secret`' is unavailable")
    assert _trace_detail(unknown) == "unknown tool (denied)"
    assert _trace_args(unknown) is None
    assert "secret" not in _trace_detail(unknown)

    scope = _error(GET_ENTITY, SCOPE_DENIED, "record_id 'SENSITIVE-SECRET-ID' is not scoped")
    assert _trace_detail(scope) == "out-of-scope record (denied)"
    assert "SENSITIVE" not in _trace_detail(scope)

    invalid = _error(SUBMIT_RECOMMENDATION, INVALID_ARGUMENTS, "findings: should be a valid tuple")
    assert _trace_detail(invalid) == "invalid arguments (rejected)"
    assert _trace_args(invalid) is None


def test_m2_trace_summaries_are_total_and_exception_safe() -> None:
    # Extraction must never raise, whatever the content shapes — this is the
    # ``findings: 7`` TypeError class of regression at the helper level.
    from veylattice.agent import _trace_args, _trace_detail
    from veylattice.tools import (
        GET_ENTITY,
        GET_RELATED_RECORDS,
        SUBMIT_RECOMMENDATION,
        ToolResult,
    )

    weird = [
        ToolResult(GET_ENTITY, True, {}),  # missing keys
        ToolResult(GET_RELATED_RECORDS, True, {"count": None}),  # wrong type
        ToolResult(GET_RELATED_RECORDS, True, {"count": "7"}),  # str, not int
        ToolResult(SUBMIT_RECOMMENDATION, True, {"allowed_outcome": {"x": 1}}),  # object
        ToolResult("mystery-tool", True, {}),  # unknown OK tool
        ToolResult(GET_ENTITY, False, {}),  # error with no code
    ]
    for r in weird:
        _trace_args(r)  # must not raise
        _trace_detail(r)  # must not raise
    # count must be a genuine int to be shown; a string is dropped, not echoed.
    assert _trace_detail(ToolResult(GET_RELATED_RECORDS, True, {"count": "7"})) is None
    # An error with no mapped code falls back to a generic, safe label.
    assert _trace_detail(ToolResult(GET_ENTITY, False, {})) == "tool error"


def test_m2_audit_trail_run_filtering(repo) -> None:
    svc = _service(repo, mode="sample")
    result = svc.start_investigation(FINANCE_CASE)
    run_events = svc.audit_trail(run_id=result.run_id)
    assert run_events and all(e.run_id == result.run_id for e in run_events)
    assert svc.audit_trail(request_id=FINANCE_CASE, run_id="no-such-run") == ()


# --------------------------------------------------------------------------- #
# M3 — sample orchestration moved to backend; narrow service read accessors
# --------------------------------------------------------------------------- #


def test_m3_sample_investigator_lives_in_backend_not_ui() -> None:
    from veylattice import sampling, ui

    assert ui.SampleInvestigator is sampling.SampleInvestigator
    assert sampling.SampleInvestigator.__module__ == "veylattice.sampling"


def test_m3_service_read_accessors(repo) -> None:
    svc = _service(repo, mode="sample")
    ids = [r.request_id for r in svc.list_requests()]
    assert FINANCE_CASE in ids and IT_CASE in ids
    assert svc.get_request(FINANCE_CASE).request_id == FINANCE_CASE
    evidence = svc.case_evidence(FINANCE_CASE)
    assert evidence is not None and hasattr(evidence, "supplier")
    # Never raises into the UI on a bad id.
    assert svc.case_evidence("NOPE-999") is None


# --------------------------------------------------------------------------- #
# M4 — untrusted content rendered inert (no active links/images/HTML/formatting)
# --------------------------------------------------------------------------- #


# Hostile identifiers: backticks, Markdown links, remote images and raw HTML.
_HOSTILE = {
    "supplier_id": "s`[x](javascript:alert(1))",
    "supplier_name": "<img src=x onerror=alert(1)>",
    "po_id": "![img](http://evil/x.png)",
    "po_supplier_id": "[click](http://evil)",
    "employee_id": "</span><script>alert(1)</script>",
    "employee_name": "**bold** `code`",
    "role": "[r](http://evil)",
    "manager_id": "mgr`[x](y)`",
    "software_id": "sw<svg/onload=alert(1)>",
    "software_name": "![i](http://evil/i.png)",
    "role_eligible": "admin`[x](y)`",
}


class _StRecorder:
    """Captures every string handed to a Markdown/caption/badge/write sink."""

    def __init__(self) -> None:
        self.bodies: list[str] = []

    def _record(self, body: object = "", *a, **k) -> None:
        if isinstance(body, str):
            self.bodies.append(body)

    markdown = _record
    caption = _record
    write = _record

    def badge(self, label: object = "", *a, **k) -> None:
        if isinstance(label, str):
            self.bodies.append(label)

    def text(self, *a, **k) -> None:  # literal sink (safe); not Markdown
        pass

    def dataframe(self, *a, **k) -> None:  # renders values literally (safe)
        pass

    def metric(self, *a, **k) -> None:
        pass

    def columns(self, spec, **k):
        n = spec if isinstance(spec, int) else len(spec)
        return [_NullCtx() for _ in range(n)]


class _NullCtx:
    def __enter__(self):
        return self

    def __exit__(self, *a) -> bool:
        return False


def _assert_no_injection(bodies: list[str]) -> None:
    blob = "\n".join(bodies)
    # Strip our own trusted identifier wrapper; after that, NOTHING attacker-derived
    # may introduce a raw HTML angle bracket — any attacker '<'/'>' is entity-escaped.
    stripped = blob.replace('<span class="vl-id">', "").replace("</span>", "")
    assert "<" not in stripped and ">" not in stripped  # no raw attacker HTML tag
    assert "](" not in blob  # no Markdown link/image can form
    assert "`" not in blob  # no code-span backtick survives
    # Proof the hostile values were actually rendered (inert/escaped), not dropped.
    assert "&#91;" in blob or "&lt;" in blob


def test_m4_finance_records_render_hostile_identifiers_inert(monkeypatch) -> None:
    from veylattice import ui
    from veylattice.models import FinanceEvidence, PurchaseOrder, Supplier

    evidence = FinanceEvidence(
        supplier=Supplier(
            supplier_id=_HOSTILE["supplier_id"],
            name=_HOSTILE["supplier_name"],
            status="active",
        ),
        purchase_order=PurchaseOrder(
            purchase_order_id=_HOSTILE["po_id"],
            supplier_id=_HOSTILE["po_supplier_id"],
            amount_minor=420000,
            currency="AUD",
        ),
        invoice_history=(),
        retrieval=(),
    )
    rec = _StRecorder()
    monkeypatch.setattr(ui, "st", rec)
    ui._render_finance_records(evidence)
    _assert_no_injection(rec.bodies)


def test_m4_it_records_render_hostile_identifiers_inert(monkeypatch) -> None:
    from veylattice import ui
    from veylattice.models import Employee, ItEvidence, SoftwareCatalogueItem

    evidence = ItEvidence(
        employee=Employee(
            employee_id=_HOSTILE["employee_id"],
            name=_HOSTILE["employee_name"],
            status="active",
            role=_HOSTILE["role"],
            manager_id=_HOSTILE["manager_id"],
        ),
        software=SoftwareCatalogueItem(
            software_id=_HOSTILE["software_id"],
            name=_HOSTILE["software_name"],
            approved=True,
            eligible_roles=(_HOSTILE["role_eligible"],),
        ),
        approvals=(),
        licence=None,
        retrieval=(),
    )
    rec = _StRecorder()
    monkeypatch.setattr(ui, "st", rec)
    ui._render_it_records(evidence)
    _assert_no_injection(rec.bodies)


def test_m4_safe_inline_and_safe_id_neutralise_and_preserve() -> None:
    from veylattice.ui import _safe_id, _safe_inline

    for hostile in (
        "[x](javascript:alert(1))",
        "![i](http://evil)",
        "<img src=x onerror=1>",
        "a`b`c",
        "**x** _y_ ~z~",
    ):
        out = _safe_inline(hostile)
        assert "](" not in out and "`" not in out
        assert "<" not in out and ">" not in out

    # Clean identifiers render readably — no backslash artefacts; hyphen/dot kept.
    assert _safe_id("SUP-014") == '<span class="vl-id">SUP-014</span>'
    assert _safe_inline("INV-1042 4,850.00 AUD") == "INV-1042 4,850.00 AUD"

    # A hostile identifier is wrapped, with dangerous characters entity-encoded.
    hid = _safe_id("a`[x](y)")
    assert hid.startswith('<span class="vl-id">') and hid.endswith("</span>")
    assert "`" not in hid and "](" not in hid
    assert "&#96;" in hid and "&#91;" in hid


# --------------------------------------------------------------------------- #
# M5 — dark default theme (owner-approved deviation), native light retained
# --------------------------------------------------------------------------- #


def test_m5_theme_defaults_to_dark_with_light_retained() -> None:
    cfg = tomllib.loads((REPO_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert cfg["theme"]["base"] == "dark"
    # Native user-selectable light theme is still defined.
    assert "light" in cfg["theme"]
    assert cfg["theme"]["light"]["backgroundColor"] == "#FAFAF9"


# --------------------------------------------------------------------------- #
# L1 — pinned-Streamlit CSS compatibility risk is documented
# --------------------------------------------------------------------------- #


def test_l1_compatibility_risk_is_documented_in_ui() -> None:
    source = (REPO_ROOT / "veylattice" / "ui.py").read_text(encoding="utf-8")
    assert "COMPATIBILITY RISK (L1)" in source


# --------------------------------------------------------------------------- #
# Regression guard: flag-off / schema unchanged
# --------------------------------------------------------------------------- #


def test_schema_version_unchanged_no_migration() -> None:
    # H2 is recorded in the append-only audit detail, so no schema change was made.
    from veylattice.repository import SCHEMA_VERSION

    assert SCHEMA_VERSION == 1
    conn = connect(":memory:")
    initialise_schema(conn)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == 1
