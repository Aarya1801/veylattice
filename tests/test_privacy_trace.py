"""Offline unit tests for the versioned privacy-safe trace envelope (5.5C).

No model call, network or credential. Pins the frozen envelope fields (ARCHITECTURE §4.8;
PRIVACY §7), the exclusions (headers, credentials, canonical ids, alias map, raw records,
chain-of-thought) and the private-capture vs export separation with non-exact labelling.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from veylattice.privacy.aliasing import AliasKind, AliasMap
from veylattice.privacy.projections import PROJECTION_VERSION
from veylattice.privacy.trace import (
    FIDELITY_EXACT,
    FIDELITY_REDACTED,
    TRACE_SCHEMA_VERSION,
    VISIBILITY_EXPORT,
    VISIBILITY_PRIVATE,
    TraceSanitisationError,
    build_trace_envelope,
    export_trace_envelope,
)

_USAGE = {
    "input_tokens": 100,
    "output_tokens": 20,
    "cache_read_tokens": 0,
    "cache_creation_tokens": None,
}


_FORBIDDEN = ("IT-001", "EMP-101")


def _messages() -> list[dict[str, Any]]:
    return [
        {"role": "user", "content": [{"type": "text", "text": '{"request_ref": "req_ab"}'}]},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Retrieving the policy."},
                {"type": "tool_use", "id": "t1", "name": "get_policy", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": '{"ok": 1}'}],
        },
    ]


def _build(**overrides: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "messages": _messages(),
        "usage": _USAGE,
        "model": "claude-haiku-5-5",
        "mode": "live",
        "dataset_version": "fixture-hash",
        "policy_version": "1.0.0",
        "capture_time": "2026-12-06T00:00:00+00:00",
        "forbidden_values": _FORBIDDEN,
    }
    kwargs.update(overrides)
    return build_trace_envelope(**kwargs)


def test_envelope_carries_exactly_the_frozen_fields() -> None:
    env = _build()
    assert set(env) == {
        "schema_version",
        "projection_version",
        "dataset_version",
        "policy_version",
        "model",
        "mode",
        "capture_time",
        "fidelity",
        "visibility",
        "messages",
        "usage",
    }
    assert env["schema_version"] == TRACE_SCHEMA_VERSION
    assert env["projection_version"] == PROJECTION_VERSION
    assert env["fidelity"] == FIDELITY_EXACT
    assert env["visibility"] == VISIBILITY_PRIVATE
    assert env["messages"] == _messages()  # ordered approved blocks, unchanged
    assert env["usage"] == _USAGE


def test_envelope_is_a_copy_not_a_view_of_the_transcript() -> None:
    messages = _messages()
    env = _build(messages=messages)
    messages[0]["content"][0]["text"] = "mutated later"
    assert env["messages"][0]["content"][0]["text"] != "mutated later"


@pytest.mark.parametrize(
    "bad_messages",
    [
        # chain-of-thought blocks are never traceable
        [{"role": "assistant", "content": [{"type": "thinking", "thinking": "cot"}]}],
        [{"role": "assistant", "content": [{"type": "redacted_thinking", "data": "x"}]}],
        [{"role": "system", "content": [{"type": "text", "text": "x"}]}],  # role
        [{"role": "user", "content": "flat string"}],  # shape
        [{"role": "user", "content": [], "headers": {}}],  # extra message key
        "not a list",
    ],
)
def test_envelope_rejects_disallowed_structure(bad_messages: Any) -> None:
    with pytest.raises(TraceSanitisationError):
        _build(messages=bad_messages)


def test_envelope_rejects_forbidden_keys_anywhere() -> None:
    nested = _messages()
    nested[1]["content"][1]["input"] = {"api_key": "x"}
    with pytest.raises(TraceSanitisationError):
        _build(messages=nested)
    aliased = _messages()
    aliased[2]["content"][0]["alias_map"] = {}
    with pytest.raises(TraceSanitisationError):
        _build(messages=aliased)


def test_envelope_rejects_credential_shaped_values() -> None:
    leaked = _messages()
    leaked[1]["content"][0]["text"] = "key sk-ant-api03-FAKEFAKE"
    with pytest.raises(TraceSanitisationError) as exc:
        _build(messages=leaked)
    assert "sk-ant" not in str(exc.value)  # the error never echoes the content


def test_envelope_rejects_canonical_identifiers() -> None:
    leaked = _messages()
    leaked[2]["content"][0]["content"] = '{"employee_id": "EMP-101"}'
    with pytest.raises(TraceSanitisationError) as exc:
        _build(messages=leaked)
    assert "EMP-101" not in str(exc.value)


@pytest.mark.parametrize("mode", ["sample", "replay", ""])
def test_only_live_runs_are_captured(mode: str) -> None:
    with pytest.raises(TraceSanitisationError):
        _build(mode=mode)


@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": "100"},
        {"input_tokens": True},
        {**_USAGE, "billing_id": 1},
    ],
)
def test_envelope_rejects_malformed_usage(usage: dict[str, Any]) -> None:
    with pytest.raises(TraceSanitisationError):
        _build(usage=usage)


def test_envelope_requires_version_identifiers() -> None:
    with pytest.raises(TraceSanitisationError):
        _build(dataset_version="")
    with pytest.raises(TraceSanitisationError):
        _build(policy_version="")


def test_export_is_separate_redacted_and_labelled_non_exact() -> None:
    private = _build()
    snapshot = copy.deepcopy(private)
    exported = export_trace_envelope(private, forbidden_values=_FORBIDDEN)

    assert exported is not private
    assert private == snapshot  # the private capture is untouched
    assert exported["visibility"] == VISIBILITY_EXPORT
    assert exported["fidelity"] == FIDELITY_REDACTED
    assistant = exported["messages"][1]["content"]
    assert "Retrieving the policy." not in str(exported)  # model prose withheld
    assert assistant[1] == private["messages"][1]["content"][1]  # tool call kept
    assert exported["messages"][2] == private["messages"][2]  # projected result kept


def test_an_export_cannot_be_re_exported() -> None:
    exported = export_trace_envelope(_build(), forbidden_values=_FORBIDDEN)
    with pytest.raises(TraceSanitisationError):
        export_trace_envelope(exported, forbidden_values=_FORBIDDEN)


def test_alias_map_canonical_values_are_local_only() -> None:
    amap = AliasMap()
    token = amap.alias(AliasKind.EMPLOYEE, "EMP-101")
    assert amap.canonical_values() == frozenset({"EMP-101"})
    assert token not in amap.canonical_values()


# --------------------------------------------------------------------------- #
# 5.5C review finding 3 — allowlist-built, re-validated exports
# --------------------------------------------------------------------------- #


def test_export_rejects_unknown_top_level_private_field() -> None:
    private = _build()
    private["operator_notes"] = "internal only"
    with pytest.raises(TraceSanitisationError):
        export_trace_envelope(private, forbidden_values=_FORBIDDEN)


def test_export_rejects_truth_manifest() -> None:
    for tamper in ("top", "input", "tool_result"):
        private = _build()
        if tamper == "top":
            private["truth_manifest"] = {"planted": ["DSCINV-00001"]}
        elif tamper == "input":
            private["messages"][1]["content"][1]["input"] = {"truth_manifest": {}}
        else:
            private["messages"][2]["content"][0]["content"] = '{"truth_manifest": []}'
        with pytest.raises(TraceSanitisationError):
            export_trace_envelope(private, forbidden_values=_FORBIDDEN)


def test_export_rejects_chain_of_thought() -> None:
    as_block = _build()
    as_block["messages"][1]["content"].append({"type": "thinking", "thinking": "private cot"})
    with pytest.raises(TraceSanitisationError):
        export_trace_envelope(as_block, forbidden_values=_FORBIDDEN)
    as_field = _build()
    as_field["messages"][1]["content"][0]["reasoning"] = "private cot"
    with pytest.raises(TraceSanitisationError):
        export_trace_envelope(as_field, forbidden_values=_FORBIDDEN)


@pytest.mark.parametrize("foreign", ["SUP-031", "FIN-002", "EMP-104", "DSCPO-00042", "DSC-PROBE-1"])
def test_export_rejects_cross_case_canonical_identifier(foreign: str) -> None:
    # Not one of this run's forbidden values, but canonical-id shaped: still rejected,
    # both at capture time and when a tampered capture is exported.
    leaked = _messages()
    leaked[1]["content"][0]["text"] = f"compare with {foreign}"
    with pytest.raises(TraceSanitisationError) as exc:
        _build(messages=leaked)
    assert foreign not in str(exc.value)
    private = _build()
    private["messages"][1]["content"][0]["text"] = f"compare with {foreign}"
    with pytest.raises(TraceSanitisationError):
        export_trace_envelope(private, forbidden_values=_FORBIDDEN)


def test_export_retains_run_canonical_id_checks() -> None:
    private = _build()
    private["messages"][2]["content"][0]["content"] = '{"ref": "run-local-secret-id"}'
    with pytest.raises(TraceSanitisationError):
        export_trace_envelope(private, forbidden_values=("run-local-secret-id",))


def test_approved_policy_identifiers_are_not_false_positives() -> None:
    ok = _messages()
    ok[2]["content"][0]["content"] = json.dumps(
        {"policy_id": "POL-FIN-1", "check_id": "FIN_PO_EXISTS", "ref": "POL-IT-1#role-eligible"}
    )
    export_trace_envelope(_build(messages=ok), forbidden_values=_FORBIDDEN)


@pytest.mark.parametrize(
    "block",
    [
        {"type": "text", "text": "x", "cache_control": {"type": "ephemeral"}},
        {"type": "tool_result", "tool_use_id": "t1", "content": "not json"},
        {"type": "tool_result", "tool_use_id": "t1", "content": "{}", "is_error": False},
        {"type": "tool_use", "id": "t2", "name": "get_policy", "input": {}},  # wrong role
    ],
)
def test_capture_rejects_blocks_outside_the_exact_schemas(block: dict[str, Any]) -> None:
    messages = _messages()
    messages[2]["content"] = [block]
    with pytest.raises(TraceSanitisationError):
        _build(messages=messages)


def test_export_is_built_not_copied() -> None:
    private = _build()
    exported = export_trace_envelope(private, forbidden_values=_FORBIDDEN)
    exported["messages"][1]["content"][1]["input"]["x"] = 1
    assert "x" not in private["messages"][1]["content"][1]["input"]
