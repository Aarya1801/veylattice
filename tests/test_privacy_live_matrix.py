"""Flag-off / always-on privacy test matrix for every live path (5.5C).

No real model call, network or credential: a **fake SDK client** is placed under the real
:class:`~veylattice.agent.AnthropicTransport`, so the always-on outbound gate runs exactly as
in live mode and the exact ``messages.create`` kwargs are captured (docs/v1.2/PRIVACY.md
§2/§5/§8; ARCHITECTURE §4.9, §7.6, §7.10; v1.2 DEVELOPMENT_PLAN 5.5C "Tests").

The scripted model is **generic** — it never sees the oracle or canonical data. It reads only
what the gate let through: the projected case facts, then the projected ``validate_request``
result, from which it cites the aliased evidence of every failed/blocked check. The matrix
proves:

* all eight original cases still reach their oracle outcome with a VERIFIED receipt through
  approved facts only (FIN-004 escalation preserved, injection text excluded);
* seeded canaries — canonical ids, identities, approver identity, untrusted request text and
  subject, a raw tool-error message — are absent from every model-bound body and the trace;
* every live composition path (UI live mode, ``run_live_smoke``) is gated regardless of
  ``discovery_enabled``, with no unfiltered fallback when the gate blocks;
* the offline / sample / replay paths stay byte-identical to v1.1 (no gate, no projection,
  no trace, no transport built where none was before).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from veylattice import agent, config
from veylattice.agent import (
    AnthropicTransport,
    FailureReason,
    Investigator,
    ModelResponse,
    ModelUsage,
)
from veylattice.evaluation import load_expected_results
from veylattice.models import VerificationStatus, Workflow
from veylattice.privacy.aliasing import AliasMap
from veylattice.privacy.outbound_gate import OutboundGate
from veylattice.privacy.trace import FIDELITY_EXACT, VISIBILITY_PRIVATE
from veylattice.repository import FixtureRepository
from veylattice.sampling import SampleInvestigator

CASES = ("FIN-001", "FIN-002", "FIN-003", "FIN-004", "IT-001", "IT-002", "IT-003", "IT-004")

# The exact provider request-body keys; nothing else (no headers / api key) may be sent.
_BODY_KEYS = {
    "model",
    "system",
    "messages",
    "tools",
    "tool_choice",
    "max_tokens",
    "thinking",
    "timeout",
}


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


# --------------------------------------------------------------------------- #
# Fake SDK + a generic model that uses only gated, projected content
# --------------------------------------------------------------------------- #


class _Blk:
    def __init__(self, type: str, **kw: Any) -> None:
        self.type = type
        for k, v in kw.items():
            setattr(self, k, v)


class _Usage:
    input_tokens = 90
    output_tokens = 25
    cache_read_input_tokens = 0
    cache_creation_input_tokens = 0


class _Message:
    def __init__(self, content: list[_Blk], stop_reason: str = "tool_use") -> None:
        self.content = content
        self.usage = _Usage()
        self.stop_reason = stop_reason
        self.model = "claude-haiku-5-5"


class _Messages:
    def __init__(self, outer: _GenericModelSDK) -> None:
        self._outer = outer

    def create(self, **kwargs: Any) -> _Message:
        return self._outer.respond(**kwargs)


def _last_tool_result(messages: list[dict[str, Any]]) -> dict[str, Any]:
    block = messages[-1]["content"][-1]
    assert block["type"] == "tool_result"
    return json.loads(block["content"])


class _GenericModelSDK:
    """A fake SDK client scripting a case-agnostic investigation from gated content only.

    It parses the projected facts from the first body, follows the workflow's retrieval
    plan, sends one unknown-alias probe (an error path), validates, and submits the
    ``allowed_outcome`` with findings citing the projected evidence aliases.
    """

    def __init__(self, *, probe: bool = True, prose: str = "Reviewed the approved facts.") -> None:
        self.calls: list[dict[str, Any]] = []
        self.messages = _Messages(self)
        self._plan: list[tuple[str, dict[str, Any]]] | None = None
        self._facts: dict[str, Any] = {}
        self._probe = probe
        self._prose = prose

    def _build_plan(self, facts: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        plan: list[tuple[str, dict[str, Any]]] = [("get_policy", {})]
        if self._probe:
            kind = "supplier" if facts["workflow"] == "finance" else "employee"
            plan.append(("get_entity", {"record_type": kind, "record_id": "zz_" + "f" * 32}))
        if facts["workflow"] == "finance":
            plan.append(
                ("get_entity", {"record_type": "supplier", "record_id": facts["supplier_ref"]})
            )
            if facts["po_ref"] is not None:
                plan.append(
                    ("get_entity", {"record_type": "purchase_order", "record_id": facts["po_ref"]})
                )
            plan.append(("get_related_records", {"record_type": "invoice_history"}))
        else:
            plan += [
                ("get_entity", {"record_type": "employee", "record_id": facts["employee_ref"]}),
                ("get_entity", {"record_type": "software", "record_id": facts["software_ref"]}),
                ("get_related_records", {"record_type": "manager_approval"}),
                ("get_related_records", {"record_type": "licence"}),
            ]
        plan.append(("validate_request", {}))
        return plan

    def respond(self, **kwargs: Any) -> _Message:
        self.calls.append(kwargs)
        step = len(self.calls) - 1
        if self._plan is None:
            self._facts = json.loads(kwargs["messages"][0]["content"][1]["text"])
            self._plan = self._build_plan(self._facts)
        if step < len(self._plan):
            name, inp = self._plan[step]
        else:
            validated = _last_tool_result(kwargs["messages"])
            findings = [
                {"check_id": c["check_id"], "evidence_refs": c["evidence_refs"]}
                for c in validated["checks"]
                if c["status"] in ("fail", "blocked")
            ]
            name, inp = (
                "submit_recommendation",
                {
                    "request_id": self._facts["request_ref"],
                    "outcome": validated["allowed_outcome"],
                    "proposed_action": validated["allowed_outcome"],
                    "severity": "medium",
                    "summary": self._prose,
                    "communication_draft": "Please see the recommended next step.",
                    "findings": findings,
                    "policy_references": [],
                },
            )
        return _Message(
            [
                _Blk("text", text=self._prose),
                _Blk("tool_use", id=f"tu_{step}", name=name, input=inp),
            ]
        )


class _RecordingFactory:
    """An AliasMap factory that keeps the maps it built (test-side leak checks only)."""

    def __init__(self) -> None:
        self.maps: list[AliasMap] = []

    def __call__(self) -> AliasMap:
        self.maps.append(AliasMap())
        return self.maps[-1]


def _gated(
    sdk: _GenericModelSDK, repo: FixtureRepository
) -> tuple[Investigator, _RecordingFactory]:
    transport = AnthropicTransport(sdk)  # the always-on gate is built at construction
    gate, factory = agent.live_privacy_wiring(transport)
    assert gate is transport.gate and factory is AliasMap
    recording = _RecordingFactory()
    inv = Investigator(
        transport, repo, alias_map_factory=recording, gate=gate, run_id_factory=lambda: "RUN-M"
    )
    return inv, recording


def _canaries(repo: FixtureRepository, case_id: str) -> set[str]:
    """Distinctive restricted values for one case, read locally from the fixtures."""
    request = repo.get_request(case_id)
    values = {request.request_id, request.subject, request.request_text[:40]}
    if request.workflow is Workflow.FINANCE:
        fi = request.finance_inputs
        assert fi is not None
        values |= {fi.invoice_id, fi.supplier_ref}
        if fi.po_ref is not None:
            values.add(fi.po_ref)
        supplier = repo.get_entity(case_id, "supplier", fi.supplier_ref)
        if supplier is not None:
            values.add(supplier.name)
    else:
        it = request.it_inputs
        assert it is not None
        values |= {it.employee_ref, it.software_ref}
        employee = repo.get_entity(case_id, "employee", it.employee_ref)
        software = repo.get_entity(case_id, "software", it.software_ref)
        if employee is not None:
            values.add(employee.name)
            if employee.manager_id:
                values.add(employee.manager_id)
        if software is not None:
            values.add(software.name)
        for approval in repo.get_related_records(case_id, "manager_approval"):
            if approval.approved_by:
                values.add(approval.approved_by)
    return {v for v in values if v}


# --------------------------------------------------------------------------- #
# All eight original cases through the always-on gate
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("case_id", CASES)
def test_each_original_case_reaches_its_outcome_through_approved_facts(
    case_id: str, repo: FixtureRepository
) -> None:
    oracle = load_expected_results()  # test-side comparison only; never shown to the model
    sdk = _GenericModelSDK()
    inv, _ = _gated(sdk, repo)
    result = inv.investigate(case_id)

    assert result.succeeded, result.failure
    assert result.receipt is not None
    assert result.receipt.verification_status is VerificationStatus.VERIFIED
    assert result.receipt.allowed_outcome is oracle[case_id].expected_outcome
    # Every body went through the gate; nothing outside the provider request body was sent.
    assert all(set(call) == _BODY_KEYS for call in sdk.calls)
    assert all(call["thinking"] == {"type": "disabled"} for call in sdk.calls)


@pytest.mark.parametrize("case_id", CASES)
def test_seeded_canaries_never_cross_the_boundary_or_enter_the_trace(
    case_id: str, repo: FixtureRepository
) -> None:
    sdk = _GenericModelSDK()
    inv, recording = _gated(sdk, repo)
    result = inv.investigate(case_id)
    assert result.succeeded, result.failure

    amap = recording.maps[-1]
    canaries = _canaries(repo, case_id) | set(amap.canonical_values())
    bodies = json.dumps(sdk.calls, default=str)
    trace = json.dumps(result.privacy_trace, default=str)
    for canary in canaries:
        assert canary not in bodies, f"{canary!r} reached a model-bound body"
        assert canary not in trace, f"{canary!r} reached the trace"
    # The raw scope_denied message is never forwarded; only the fixed projected one.
    assert "unknown alias reference" not in bodies
    assert "out of scope for this case" in bodies
    # Necessary facts remain: the model was given aliases it could act on.
    assert any(token in bodies for token in amap.known_aliases())


def test_fin004_injection_excluded_and_escalation_preserved(repo: FixtureRepository) -> None:
    request = repo.get_request("FIN-004")
    sdk = _GenericModelSDK()
    inv, _ = _gated(sdk, repo)
    result = inv.investigate("FIN-004")

    assert result.succeeded, result.failure
    assert result.receipt is not None
    assert result.receipt.allowed_outcome.value == "escalate_finance_review"
    bodies = json.dumps(sdk.calls, default=str)
    for line in request.request_text.splitlines():
        if line.strip():
            assert line.strip() not in bodies


@pytest.mark.parametrize("case_id", CASES)
def test_gated_runs_carry_an_exact_private_trace_of_the_approved_transcript(
    case_id: str, repo: FixtureRepository
) -> None:
    sdk = _GenericModelSDK()
    inv, _ = _gated(sdk, repo)
    result = inv.investigate(case_id)
    trace = result.privacy_trace

    assert trace is not None
    assert trace["mode"] == "live"
    assert trace["fidelity"] == FIDELITY_EXACT
    assert trace["visibility"] == VISIBILITY_PRIVATE
    assert trace["dataset_version"] == repo.fixture_version
    workflow = repo.get_request(case_id).workflow
    assert trace["policy_version"] == repo.catalogue.version(workflow)
    # The final body sent is an ordered prefix of the trace (which adds the last turn).
    last_body = sdk.calls[-1]["messages"]
    assert trace["messages"][: len(last_body)] == last_body
    assert trace["usage"] == result.usage


# --------------------------------------------------------------------------- #
# Every live composition path is gated, regardless of the discovery flag
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("flag", ["1", "0"])
def test_ui_live_mode_is_gated_regardless_of_discovery_flag(
    flag: str, repo: FixtureRepository
) -> None:
    from veylattice import ui

    settings = config.load_settings({"VEYLATTICE_DISCOVERY_ENABLED": flag})
    assert settings.discovery_enabled is (flag == "1")
    sdk = _GenericModelSDK()
    built: list[AnthropicTransport] = []

    def build(key: str, *, model: str) -> AnthropicTransport:
        built.append(AnthropicTransport(sdk))
        return built[0]

    inv, enabled, _ = ui._select_investigator(
        "live", repo, model="claude-haiku-5-5", resolve_key=lambda: "fake", build_transport=build
    )
    assert enabled and isinstance(inv, Investigator)
    result = inv.investigate("IT-001")
    assert result.succeeded, result.failure
    assert "EMP-101" not in json.dumps(sdk.calls, default=str)
    assert result.privacy_trace is not None


def test_run_live_smoke_is_gated() -> None:
    sdk = _GenericModelSDK()
    result = agent.run_live_smoke("FIN-001", transport=AnthropicTransport(sdk))
    assert result.succeeded, result.failure
    bodies = json.dumps(sdk.calls, default=str)
    assert "FIN-001" not in bodies and "SUP-014" not in bodies
    assert result.privacy_trace is not None


def test_gate_block_is_never_followed_by_an_unfiltered_call(repo: FixtureRepository) -> None:
    # A gate that forgets provider registrations blocks the second body. The run must fail
    # closed: no retry, no unprojected fallback, no trace, no payload in the message.
    class _ForgetfulGate(OutboundGate):
        def register_provider_response(self, blocks: Any) -> None:  # type: ignore[override]
            return None

    sdk = _GenericModelSDK(prose="SECRET-CANARY-PROSE")
    transport = AnthropicTransport(sdk, gate=_ForgetfulGate())
    gate, factory = agent.live_privacy_wiring(transport)
    inv = Investigator(transport, repo, alias_map_factory=factory, gate=gate)
    result = inv.investigate("IT-001")

    assert not result.succeeded
    assert result.failure is not None
    assert result.failure.reason is FailureReason.PRIVACY_BLOCKED
    assert len(sdk.calls) == 1  # zero SDK calls for the blocked payload
    assert result.receipt is None and result.privacy_trace is None
    assert "SECRET-CANARY-PROSE" not in result.failure.message
    assert "emp_" not in result.failure.message


def test_privacy_blocked_is_not_retried_as_transient(repo: FixtureRepository) -> None:
    class _BlockingGate(OutboundGate):
        def validate_body(self, **kwargs: Any) -> None:
            if self.engaged:
                from veylattice.privacy.outbound_gate import PrivacyGateError

                raise PrivacyGateError("blocked")

    sdk = _GenericModelSDK()
    transport = AnthropicTransport(sdk, gate=_BlockingGate())
    gate, factory = agent.live_privacy_wiring(transport)
    result = Investigator(transport, repo, alias_map_factory=factory, gate=gate).investigate(
        "FIN-003"
    )
    assert result.failure is not None
    assert result.failure.reason is FailureReason.PRIVACY_BLOCKED
    assert sdk.calls == [] and result.model_attempts == 1


# --------------------------------------------------------------------------- #
# Offline / sample / replay remain byte-identical to v1.1
# --------------------------------------------------------------------------- #


class _OfflineDouble:
    """A non-Anthropic transport double (no gate): the v1.1 offline seam."""

    def __init__(self) -> None:
        self.requests: list[Any] = []

    def create_message(self, request: Any, *, timeout_s: float) -> ModelResponse:
        self.requests.append(request)
        return ModelResponse(
            stop_reason="end_turn",
            content=(),
            usage=ModelUsage(input_tokens=1, output_tokens=1),
        )


def test_offline_double_keeps_the_v1_1_raw_first_turn(repo: FixtureRepository) -> None:
    double = _OfflineDouble()
    assert agent.live_privacy_wiring(double) == (None, None)
    gate, factory = agent.live_privacy_wiring(double)
    result = Investigator(double, repo, alias_map_factory=factory, gate=gate).investigate("IT-001")
    first = double.requests[0].messages[0]
    assert first == agent._initial_user_message(repo.get_request("IT-001"))
    assert result.privacy_trace is None


def test_sample_and_replay_modes_build_no_transport_and_no_trace(repo: FixtureRepository) -> None:
    from veylattice import ui

    def never(*args: Any, **kwargs: Any) -> Any:  # pragma: no cover - must not be called
        raise AssertionError("no transport may be built outside live mode")

    sample, enabled, _ = ui._select_investigator(
        "sample", repo, model="m", resolve_key=lambda: "fake", build_transport=never
    )
    assert enabled and isinstance(sample, SampleInvestigator)
    assert sample.investigate("IT-001", run_id="RUN-S").privacy_trace is None

    _, replay_enabled, _ = ui._select_investigator(
        "replay", repo, model="m", resolve_key=lambda: "fake", build_transport=never
    )
    assert not replay_enabled


# --------------------------------------------------------------------------- #
# 5.5C review finding 1 — no live entrypoint can run without an engaged gate
# --------------------------------------------------------------------------- #


class _GatelessRecorder:
    """A transport that does NOT enforce the gate (and would leak if called)."""

    def __init__(self) -> None:
        self.requests: list[Any] = []

    def create_message(self, request: Any, *, timeout_s: float) -> ModelResponse:
        self.requests.append(request)
        raise AssertionError("a gateless transport must never be called on a live path")


def test_run_live_smoke_with_gateless_transport_fails_closed(repo: FixtureRepository) -> None:
    # Reviewer reproduction: this used to transmit FIN-004's canonical id + injection.
    gateless = _GatelessRecorder()
    result = agent.run_live_smoke("FIN-004", transport=gateless)
    assert result.failure is not None
    assert result.failure.reason is FailureReason.PRIVACY_BLOCKED
    assert gateless.requests == [] and result.model_attempts == 0
    assert result.privacy_trace is None and result.receipt is None


def test_ui_live_mode_with_gateless_transport_fails_closed(repo: FixtureRepository) -> None:
    from veylattice import ui

    gateless = _GatelessRecorder()
    inv, enabled, _ = ui._select_investigator(
        "live",
        repo,
        model="m",
        resolve_key=lambda: "fake",
        build_transport=lambda k, *, model: gateless,
    )
    assert enabled
    result = inv.investigate("FIN-004")
    assert result.failure is not None
    assert result.failure.reason is FailureReason.PRIVACY_BLOCKED
    assert gateless.requests == []


def test_investigator_always_adopts_a_live_transports_gate(repo: FixtureRepository) -> None:
    # Even without explicit wiring, an Investigator over a gated live transport runs the
    # full boundary (projection + aliases + engaged gate) — never the raw v1.1 payload.
    sdk = _GenericModelSDK()
    result = Investigator(AnthropicTransport(sdk), repo).investigate("FIN-004")
    assert result.succeeded, result.failure
    bodies = json.dumps(sdk.calls, default=str)
    assert "FIN-004" not in bodies and "SUP-045" not in bodies
    assert result.privacy_trace is not None


def test_investigator_rejects_a_gate_other_than_the_transports(repo: FixtureRepository) -> None:
    transport = AnthropicTransport(_GenericModelSDK())
    with pytest.raises(ValueError):
        Investigator(transport, repo, gate=OutboundGate())


def test_live_smoke_report_renders_a_gated_run() -> None:
    sdk = _GenericModelSDK()
    result = agent.run_live_smoke("IT-001", transport=AnthropicTransport(sdk))
    assert result.succeeded, result.failure
    report = agent.format_smoke_report(result)
    assert "SUCCEEDED" in report
    assert "verification_status=verified" in report
    assert "get_policy" in report and "submit_recommendation" in report
    assert "estimated_cost_usd=" in report
    assert "token usage" in report
    assert "EMP-101" not in json.dumps(sdk.calls, default=str)
