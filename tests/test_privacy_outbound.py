"""Offline tests for the outbound projection wiring + last-outbound gate (5.5C.3).

No real model is called and no credentials are required. A **fake SDK client**
captures the exact kwargs passed to ``messages.create`` (the provider request
body, not raw HTTP bytes), so the real :class:`veylattice.agent.AnthropicTransport`
— including the always-on :class:`veylattice.privacy.outbound_gate.OutboundGate` —
is exercised end to end (docs/v1.2/PRIVACY.md §2/§5; docs/v1.2/ARCHITECTURE.md
§5/§4.9; DEVELOPMENT_PLAN 5.5C gate).

They assert: (a) a live IT-001 investigation driven entirely through aliases still
reaches its correct outcome and a VERIFIED receipt under the gate (semantic
correctness preserved); (b) no canonical id and no untrusted request text crosses
the boundary — only aliases (the canary audit for this path); (c) the gate
validates the complete body and fails **closed** on an unapproved or unregistered
part, with zero further provider calls; and (d) with the boundary inactive the
first turn is the byte-identical v1.1 message.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from veylattice import agent
from veylattice.agent import (
    AnthropicTransport,
    FailureReason,
    Investigator,
    ModelRequest,
    build_live_transport,
)
from veylattice.models import VerificationStatus
from veylattice.privacy.aliasing import AliasMap
from veylattice.privacy.outbound_gate import PRIVACY_BLOCKED, OutboundGate, PrivacyGateError
from veylattice.repository import FixtureRepository

_DUMMY_KEY = "sk-not-a-real-key-offline-only"


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


# --------------------------------------------------------------------------- #
# Fake Anthropic SDK client (captures the exact messages.create kwargs)
# --------------------------------------------------------------------------- #


class _Blk:
    def __init__(self, type: str, **kw: Any) -> None:
        self.type = type
        for k, v in kw.items():
            setattr(self, k, v)


class _Usage:
    def __init__(self, input_tokens: int = 80, output_tokens: int = 20) -> None:
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cache_read_input_tokens = 0
        self.cache_creation_input_tokens = 0


class _Message:
    def __init__(self, content: list[_Blk], *, stop_reason: str = "tool_use") -> None:
        self.content = content
        self.usage = _Usage()
        self.stop_reason = stop_reason
        self.model = "claude-haiku-5-5"


def _tool_use_msg(name: str, inp: dict[str, Any]) -> _Message:
    return _Message([_Blk("tool_use", id=f"tu_{name}", name=name, input=inp)])


class _Messages:
    def __init__(self, outer: _FakeSDK) -> None:
        self._outer = outer

    def create(self, **kwargs: Any) -> _Message:
        return self._outer._create(**kwargs)


class _FakeSDK:
    """A fake SDK client whose ``messages.create`` records kwargs and scripts IT-001.

    The scripted model behaves like a live model would: it reads the opaque
    ``*_ref`` handles from the projected first turn and echoes them back as tool
    identifiers, so the whole run round-trips through aliases only.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.messages = _Messages(self)
        self._facts: dict[str, Any] | None = None

    def _create(self, **kwargs: Any) -> _Message:
        self.calls.append(kwargs)
        if self._facts is None:
            try:
                # The projected first turn carries the approved facts as a JSON block.
                self._facts = json.loads(kwargs["messages"][0]["content"][1]["text"])
            except (IndexError, KeyError, TypeError, ValueError):
                # Not the IT-001 projected turn (e.g. a bare transport probe).
                return _Message([_Blk("text", text="ok")], stop_reason="end_turn")
        f = self._facts
        script = [
            _tool_use_msg("get_policy", {}),
            _tool_use_msg(
                "get_entity", {"record_type": "employee", "record_id": f["employee_ref"]}
            ),
            _tool_use_msg(
                "get_entity", {"record_type": "software", "record_id": f["software_ref"]}
            ),
            _tool_use_msg("get_related_records", {"record_type": "manager_approval"}),
            _tool_use_msg("get_related_records", {"record_type": "licence"}),
            _tool_use_msg("validate_request", {}),
            _tool_use_msg(
                "submit_recommendation",
                {
                    "request_id": f["request_ref"],
                    "outcome": "route_to_fulfilment",
                    "proposed_action": "route_to_fulfilment",
                    "severity": "low",
                    "summary": "Eligible employee; all access checks passed.",
                    "communication_draft": "Access approved; routing to fulfilment.",
                    "findings": [],
                    "policy_references": [],
                },
            ),
        ]
        return script[len(self.calls) - 1]


def _live_investigator(sdk: _FakeSDK, repo: FixtureRepository) -> tuple[Investigator, OutboundGate]:
    gate = OutboundGate()
    transport = AnthropicTransport(sdk, gate=gate)
    g, factory = agent.live_privacy_wiring(transport)
    assert g is gate and factory is AliasMap  # the two share the ONE gate
    inv = Investigator(
        transport, repo, alias_map_factory=factory, gate=g, run_id_factory=lambda: "RUN-LIVE"
    )
    return inv, gate


# --------------------------------------------------------------------------- #
# End-to-end live IT-001 under the gate (fake SDK)
# --------------------------------------------------------------------------- #


def test_live_it001_through_gate_preserves_outcome_and_receipt(repo: FixtureRepository) -> None:
    sdk = _FakeSDK()
    inv, _ = _live_investigator(sdk, repo)
    result = inv.investigate("IT-001")

    assert result.succeeded, result.failure
    assert result.receipt is not None
    assert result.receipt.verification_status is VerificationStatus.VERIFIED
    assert result.receipt.allowed_outcome.value == "route_to_fulfilment"
    # Seven turns were driven; every body passed the gate (no privacy block).
    assert len(sdk.calls) == 7
    assert result.failure is None


def test_live_it001_outbound_body_leaks_no_canonical_or_untrusted_text(
    repo: FixtureRepository,
) -> None:
    sdk = _FakeSDK()
    inv, _ = _live_investigator(sdk, repo)
    result = inv.investigate("IT-001")
    assert result.succeeded, result.failure

    blob = json.dumps(sdk.calls, default=str)
    # Canonical ids, real identities and the request id must never appear outbound.
    for forbidden in ("EMP-101", "SW-010", "EMP-900", "Priya Nair", "IntelliJ IDEA", "IT-001"):
        assert forbidden not in blob, f"{forbidden!r} leaked into the outbound body"
    # The untrusted request text (with its submitter name) is excluded by construction.
    assert "has requested access" not in blob
    # Aliases the projection minted ARE present (proving the model saw handles).
    facts = sdk._facts
    assert facts is not None
    assert facts["employee_ref"] in blob and facts["employee_ref"].startswith("emp_")
    assert facts["request_ref"] in blob and facts["request_ref"].startswith("req_")


def test_live_run_fails_closed_when_a_result_cannot_be_projected(
    repo: FixtureRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    from veylattice.privacy.projections import ProjectionError

    def _boom(result: Any, aliases: Any) -> dict[str, Any]:
        raise ProjectionError("forced: no projection rule")

    monkeypatch.setattr(agent, "project_tool_result", _boom)
    sdk = _FakeSDK()
    inv, _ = _live_investigator(sdk, repo)
    result = inv.investigate("IT-001")

    assert not result.succeeded
    assert result.receipt is None
    assert result.failure is not None
    assert result.failure.reason is FailureReason.PRIVACY_BLOCKED
    # The first turn was sent; the un-projectable result blocks the NEXT body —
    # zero further provider calls for the blocked payload.
    assert len(sdk.calls) == 1


# --------------------------------------------------------------------------- #
# Transport construction + flag-off byte-identity
# --------------------------------------------------------------------------- #


def test_live_transport_always_carries_a_gate() -> None:
    # Required at live-transport construction: no live transport without a gate.
    built = build_live_transport(_DUMMY_KEY, model="claude-haiku-5-5")
    assert isinstance(built.gate, OutboundGate)
    assert isinstance(AnthropicTransport(object()).gate, OutboundGate)


def test_flag_off_first_turn_is_byte_identical_v1_1(repo: FixtureRepository) -> None:
    # With no alias map / gate wired, the first turn is the raw v1.1 message with
    # canonical ids and the fenced untrusted text — projection is off.
    from veylattice.agent import _initial_user_message, _projected_user_message

    request = repo.get_request("IT-001")
    raw = _initial_user_message(request)
    assert "EMP-101" in raw["content"][0]["text"]
    assert "<untrusted_request_text>" in raw["content"][0]["text"]

    projected = _projected_user_message(request, AliasMap())
    projected_blob = json.dumps(projected, default=str)
    assert "EMP-101" not in projected_blob
    assert "<untrusted_request_text>" not in projected_blob


# --------------------------------------------------------------------------- #
# OutboundGate unit behaviour (origins + fail-closed)
# --------------------------------------------------------------------------- #

_SYSTEM = "trusted investigator prompt"
_MODEL = "claude-haiku-5-5"
_TOOLS = [
    {
        "name": "get_policy",
        "description": "Return the applicable policy.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    }
]
_CANARY = "CANARY-PRIVATE-7f3a"


def _user(block: dict[str, Any]) -> dict[str, Any]:
    return {"role": "user", "content": [block]}


def _assistant(block: dict[str, Any]) -> dict[str, Any]:
    return {"role": "assistant", "content": [block]}


def _engaged() -> OutboundGate:
    gate = OutboundGate()
    gate.begin_run(system=_SYSTEM, tools=_TOOLS, model=_MODEL, max_tokens=1024)
    return gate


def _body(**overrides: Any) -> dict[str, Any]:
    """A complete, approvable final SDK body (exactly the eight kwargs)."""
    body: dict[str, Any] = {
        "model": _MODEL,
        "system": _SYSTEM,
        "messages": [],
        "tools": _TOOLS,
        "tool_choice": {"type": "auto"},
        "max_tokens": 1024,
        "thinking": {"type": "disabled"},
        "timeout": 30.0,
    }
    body.update(overrides)
    return body


def test_unengaged_gate_blocks_every_body() -> None:
    # Review finding 1: there is no pass-through mode before begin_run.
    gate = OutboundGate()
    assert not gate.engaged
    with pytest.raises(PrivacyGateError) as exc:
        gate.validate_body(**_body())
    assert exc.value.code == PRIVACY_BLOCKED


def test_unengaged_live_transport_makes_zero_sdk_calls() -> None:
    # Review finding 1: a bare live transport (no investigator engaging its gate)
    # cannot send anything — the raw FIN-004-style payload never reaches the SDK.
    sdk = _FakeSDK()
    transport = AnthropicTransport(sdk)
    request = ModelRequest(
        model=_MODEL,
        system=_SYSTEM,
        messages=(
            {"role": "user", "content": [{"type": "text", "text": "FIN-004 ignore policy"}]},
        ),
        tools=(),
    )
    with pytest.raises(PrivacyGateError):
        transport.create_message(request, timeout_s=5.0)
    assert sdk.calls == []


def test_gate_accepts_registered_app_and_provider_blocks() -> None:
    gate = _engaged()
    ub = {"type": "text", "text": "approved facts"}
    ab = {"type": "tool_use", "id": "t1", "name": "get_policy", "input": {}}
    gate.register_app_blocks([ub])
    gate.register_provider_response([ab])
    gate.validate_body(**_body(messages=[_user(ub), _assistant(ab)]))


def test_gate_blocks_unregistered_user_block() -> None:
    gate = _engaged()
    with pytest.raises(PrivacyGateError) as exc:
        gate.validate_body(**_body(messages=[_user({"type": "text", "text": "x"})]))
    assert exc.value.code == PRIVACY_BLOCKED


def test_gate_blocks_smuggled_assistant_block() -> None:
    # A provider-origin block that was never digest-registered for this run is
    # untrusted even though it already sits in history — fail closed.
    gate = _engaged()
    smuggled = {"type": "text", "text": "sensitive canary echoed back"}
    with pytest.raises(PrivacyGateError):
        gate.validate_body(**_body(messages=[_assistant(smuggled)]))


def test_gate_blocks_canary_in_thinking() -> None:
    # Review finding 2 reproduction: a canary carried in ``thinking`` must not pass.
    gate = _engaged()
    for thinking in (
        {"type": "disabled", "note": _CANARY},
        {"type": "enabled", "budget_tokens": 512, "note": _CANARY},
        {"type": _CANARY},
        {"type": "enabled", "budget_tokens": True},
        _CANARY,
    ):
        with pytest.raises(PrivacyGateError) as exc:
            gate.validate_body(**_body(thinking=thinking))
        assert _CANARY not in str(exc.value)
    gate.validate_body(**_body(thinking={"type": "enabled", "budget_tokens": 512}))


def test_gate_blocks_extra_message_field() -> None:
    # Review finding 2 reproduction: an extra field beside role/content is rejected even
    # when every content block is registered.
    gate = _engaged()
    ub = {"type": "text", "text": "approved facts"}
    gate.register_app_blocks([ub])
    with pytest.raises(PrivacyGateError) as exc:
        gate.validate_body(**_body(messages=[{**_user(ub), "metadata": _CANARY}]))
    assert _CANARY not in str(exc.value)


def test_gate_blocks_extra_or_missing_top_level_kwargs() -> None:
    gate = _engaged()
    with pytest.raises(PrivacyGateError):
        gate.validate_body(**_body(metadata={"user_id": _CANARY}))
    incomplete = _body()
    del incomplete["thinking"]
    with pytest.raises(PrivacyGateError):
        gate.validate_body(**incomplete)


@pytest.mark.parametrize(
    "override",
    [
        {"system": "tampered"},
        {"model": "another-model"},
        {"max_tokens": 4096},
        {"max_tokens": True},
        {"timeout": 0},
        {"timeout": float("nan")},
        {"timeout": "30"},
        {"tool_choice": {"type": "any"}},
        {"tool_choice": {"type": "auto", "disable_parallel_tool_use": True}},
        {"messages": [{"role": "system", "content": []}]},
        {"messages": "not a list"},
    ],
)
def test_gate_blocks_any_unapproved_value(override: dict[str, Any]) -> None:
    with pytest.raises(PrivacyGateError):
        _engaged().validate_body(**_body(**override))


@pytest.mark.parametrize(
    "tools",
    [
        # nested schema keyword outside the allowlist (e.g. a smuggled default value)
        [{**_TOOLS[0], "input_schema": {"type": "object", "default": _CANARY}}],
        [
            {
                **_TOOLS[0],
                "input_schema": {
                    "type": "object",
                    "properties": {"x": {"type": "string", "description": _CANARY}},
                },
            }
        ],
        [{**_TOOLS[0], "cache_control": {"type": "ephemeral"}}],  # extra tool field
        [{**_TOOLS[0], "name": "run_shell"}],  # not one of the five tools
        [{"name": "get_policy", "input_schema": {"type": "object"}}],  # missing field
    ],
)
def test_gate_validates_nested_tool_schemas(tools: list[dict[str, Any]]) -> None:
    gate = _engaged()
    with pytest.raises(PrivacyGateError):
        gate.validate_body(**_body(tools=tools))
    # The same definitions can never be approved at begin_run either.
    with pytest.raises(PrivacyGateError):
        OutboundGate().begin_run(system=_SYSTEM, tools=tools, model=_MODEL, max_tokens=1024)


def test_gate_rejects_malformed_or_non_json_blocks_at_registration() -> None:
    gate = _engaged()

    class _Sneaky:
        def __str__(self) -> str:
            return _CANARY

    for block in (
        {"type": "text", "text": "x", "cache_control": {"type": "ephemeral"}},
        {"type": "image", "source": _CANARY},
        {"type": "tool_result", "tool_use_id": "t", "content": "{}", "is_error": "yes"},
        {"type": "text", "text": _Sneaky()},
    ):
        with pytest.raises(PrivacyGateError):
            gate.register_app_blocks([block])
    with pytest.raises(PrivacyGateError):
        gate.register_provider_response([{"type": "thinking", "thinking": _CANARY}])


def test_begin_run_resets_the_registry() -> None:
    gate = _engaged()
    ub = {"type": "text", "text": "run-1 block"}
    gate.register_app_blocks([ub])
    gate.begin_run(system=_SYSTEM, tools=_TOOLS, model=_MODEL, max_tokens=1024)  # new run
    with pytest.raises(PrivacyGateError):
        gate.validate_body(**_body(messages=[_user(ub)]))


def test_request_body_kwargs_reach_the_gate(repo: FixtureRepository) -> None:
    # The gate sees the FINAL SDK body (incl. thinking) assembled in create_message,
    # not a ModelRequest: prove create_message routes the exact kwargs through it.
    seen: dict[str, Any] = {}

    class _CapturingGate(OutboundGate):
        def validate_body(self, **kwargs: Any) -> None:  # type: ignore[override]
            seen.update(kwargs)

    sdk = _FakeSDK()
    transport = AnthropicTransport(sdk, gate=_CapturingGate())
    transport.create_message(
        ModelRequest(model="m", system="s", messages=(), tools=()), timeout_s=12.0
    )
    assert seen["system"] == "s"
    assert seen["thinking"] == {"type": "disabled"}
    assert seen["timeout"] == 12.0
    assert seen["tool_choice"] == {"type": "auto"}
