"""Versioned, privacy-safe trace envelope (docs/v1.2/ARCHITECTURE.md §4.8; PRIVACY §7).

A trace records the **approved, post-projection** model-facing conversation of one live
investigation so it can later be reviewed or (Phase 6C, not here) replayed. Frozen fields:

* version identifiers — ``schema_version``, ``projection_version``, ``dataset_version``,
  ``policy_version``;
* ``model``, ``mode``, ``capture_time`` (UTC ISO-8601) and a ``fidelity`` label;
* the **ordered approved request/response blocks** (``messages``) and ``usage``;
* a ``visibility`` label separating private local captures from exports.

**Positive allowlist, rebuilt explicitly.** Neither a capture nor an export is ever a
deep copy of its input: every envelope is constructed field by field, and every content
block is rebuilt from an exact per-type key set (``text``: ``type``/``text``;
``tool_use``: ``type``/``id``/``name``/``input``; ``tool_result``: ``type``/
``tool_use_id``/``content`` [+ ``is_error: true``]) under ``user``/``assistant`` roles
only. Unknown top-level fields, unknown block fields and other block types (including
``thinking``/``redacted_thinking`` chain-of-thought) are **rejected**, not dropped.

**Prohibited content is rejected (fail closed, never echoed):** header/credential/
alias-map/truth-manifest/oracle/chain-of-thought keys anywhere (including inside
``tool_use`` inputs and JSON ``tool_result`` contents), ``sk-ant-`` credential shapes, the
run's canonical ids (``forbidden_values``) and **any** canonical-id-shaped token of the
fixture or generated namespaces — so a cross-case identifier is caught even though it is
not one of this run's own values.

:func:`build_trace_envelope` produces a ``private_local`` capture. :func:`export_trace_envelope`
re-validates that capture strictly, then builds a **separate** ``export`` envelope from the
allowlist with untrusted model prose withheld, labels it ``redacted_non_exact`` and
re-runs every leak check (including the canonical-id checks) on the result.

This module is pure: it neither writes files nor loads/replays traces (replay is 6C).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from .projections import PROJECTION_VERSION

# Frozen envelope schema version; bump on any field/shape change.
TRACE_SCHEMA_VERSION = "1"

FIDELITY_EXACT = "exact"
FIDELITY_REDACTED = "redacted_non_exact"
VISIBILITY_PRIVATE = "private_local"
VISIBILITY_EXPORT = "export"

ENVELOPE_FIELDS = frozenset(
    {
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
)

_MODES = frozenset({"live"})
_ROLES = frozenset({"user", "assistant"})
_MESSAGE_KEYS = frozenset({"role", "content"})
_BLOCK_KEYS: dict[str, frozenset[str]] = {
    "text": frozenset({"type", "text"}),
    "tool_use": frozenset({"type", "id", "name", "input"}),
    "tool_result": frozenset({"type", "tool_use_id", "content"}),
}
_ROLE_BLOCK_TYPES = {
    "user": frozenset({"text", "tool_result"}),
    "assistant": frozenset({"text", "tool_use"}),
}
_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")

# Keys that must never appear anywhere in a trace: headers/credentials, the private alias
# map, the discovery truth manifest / evaluation oracle, and chain-of-thought.
_FORBIDDEN_KEYS = frozenset(
    {
        "authorization",
        "x-api-key",
        "api_key",
        "anthropic_api_key",
        "headers",
        "cookie",
        "alias_map",
        "truth_manifest",
        "manifest",
        "expected_results",
        "expected_outcome",
        "thinking",
        "redacted_thinking",
        "chain_of_thought",
        "reasoning",
        "signature",
    }
)
# Credential-shaped substrings (Anthropic key prefix) that must never be captured.
_CREDENTIAL_MARKERS = ("sk-ant-",)
# Canonical identifier shapes of the fixture (SUP-014, PO-2081, INV-1042, EMP-101,
# SW-010, FIN-001, IT-001) and generated (DSC*-…, FND-…) namespaces. Not preceded by an
# identifier character or '-', so approved policy ids such as ``POL-FIN-1`` and check ids
# such as ``FIN_PO_EXISTS`` do not match, while any case's canonical id does.
CANONICAL_ID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:(?:FIN|IT|SUP|PO|INV|EMP|SW)-\d+|DSC[A-Z]*-[A-Za-z0-9]+|FND-[0-9a-f]+)"
)

_WITHHELD = "[model text withheld from export]"


class TraceSanitisationError(Exception):
    """The trace would carry a disallowed part — fail closed, no envelope produced.

    The message is structural only; it never echoes the offending content.
    """


def _strict_json(value: Any) -> Any:
    """Return a strict-JSON deep copy of ``value`` (no NaN, no non-JSON objects)."""
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise TraceSanitisationError("a trace value is not strict JSON") from exc


def _walk_keys(value: Any) -> Iterable[str]:
    if isinstance(value, Mapping):
        for k, v in value.items():
            yield str(k)
            yield from _walk_keys(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _walk_keys(v)


def _rebuild_block(block: Any, role: str) -> dict[str, Any]:
    """Rebuild one content block from its exact allowlisted key set (fail closed)."""
    if not isinstance(block, Mapping):
        raise TraceSanitisationError("a content block is not an object")
    btype = block.get("type")
    if not isinstance(btype, str) or btype not in _ROLE_BLOCK_TYPES[role]:
        raise TraceSanitisationError("a content block type is not traceable for its role")
    present = frozenset(block)
    is_error = False
    if btype == "tool_result" and "is_error" in present:
        if block["is_error"] is not True:
            raise TraceSanitisationError("a tool_result is_error flag is malformed")
        present = present - {"is_error"}
        is_error = True
    if present != _BLOCK_KEYS[btype]:
        raise TraceSanitisationError("a content block has unexpected or missing fields")

    if btype == "text":
        if not isinstance(block["text"], str):
            raise TraceSanitisationError("a text block is malformed")
        return {"type": "text", "text": block["text"]}
    if btype == "tool_use":
        if not (
            isinstance(block["id"], str)
            and isinstance(block["name"], str)
            and isinstance(block["input"], Mapping)
        ):
            raise TraceSanitisationError("a tool_use block is malformed")
        return {
            "type": "tool_use",
            "id": block["id"],
            "name": block["name"],
            "input": _strict_json(dict(block["input"])),
        }
    content = block["content"]
    if not isinstance(block["tool_use_id"], str) or not isinstance(content, str):
        raise TraceSanitisationError("a tool_result block is malformed")
    try:
        parsed = json.loads(content)
    except ValueError as exc:
        raise TraceSanitisationError("a tool_result content is not a JSON object") from exc
    if not isinstance(parsed, dict):
        raise TraceSanitisationError("a tool_result content is not a JSON object")
    rebuilt: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": block["tool_use_id"],
        "content": content,
    }
    if is_error:
        rebuilt["is_error"] = True
    return rebuilt


def _rebuild_messages(messages: Any) -> list[dict[str, Any]]:
    if not isinstance(messages, (list, tuple)):
        raise TraceSanitisationError("messages must be an ordered list")
    ordered: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, Mapping) or frozenset(message) != _MESSAGE_KEYS:
            raise TraceSanitisationError("a message has unexpected or missing fields")
        role, content = message["role"], message["content"]
        if role not in _ROLES:
            raise TraceSanitisationError("a message has an unexpected role")
        if not isinstance(content, list):
            raise TraceSanitisationError("message content is not a list of blocks")
        ordered.append({"role": role, "content": [_rebuild_block(b, role) for b in content]})
    return ordered


def _rebuild_usage(usage: Any) -> dict[str, int | None]:
    if not isinstance(usage, Mapping):
        raise TraceSanitisationError("usage is not an object")
    if set(usage) - set(_USAGE_KEYS):
        raise TraceSanitisationError("usage carries unexpected fields")
    out: dict[str, int | None] = {}
    for key in _USAGE_KEYS:
        value = usage.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise TraceSanitisationError(f"usage {key!r} is not a non-negative integer")
        out[key] = value
    return out


def _require_str(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise TraceSanitisationError(f"{name} must be a non-empty string")
    return value


def _embedded_keys(envelope: Mapping[str, Any]) -> Iterable[str]:
    """Every key in the envelope, including keys inside JSON tool_result contents."""
    yield from _walk_keys(envelope)
    for message in envelope.get("messages", []):
        for block in message.get("content", []):
            if block.get("type") == "tool_result":
                yield from _walk_keys(json.loads(block["content"]))


def check_envelope_is_safe(envelope: Mapping[str, Any], *, forbidden_values: Iterable[str]) -> None:
    """Re-check an envelope for prohibited keys, credentials and canonical identifiers."""
    for key in _embedded_keys(envelope):
        if key.lower() in _FORBIDDEN_KEYS:
            raise TraceSanitisationError("trace carries a prohibited key")
    try:
        blob = json.dumps(envelope, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise TraceSanitisationError("trace is not strict JSON") from exc
    # Also scan the decoded tool_result contents, so JSON escaping cannot hide a value.
    decoded = [
        block["content"]
        for message in envelope.get("messages", [])
        for block in message.get("content", [])
        if block.get("type") == "tool_result"
    ]
    haystacks = [blob, *decoded]
    if any(marker in h for h in haystacks for marker in _CREDENTIAL_MARKERS):
        raise TraceSanitisationError("trace carries a credential-shaped value")
    if any(value and value in h for h in haystacks for value in forbidden_values):
        raise TraceSanitisationError("trace carries a canonical identifier")
    if any(CANONICAL_ID_PATTERN.search(h) for h in haystacks):
        raise TraceSanitisationError("trace carries a canonical-identifier-shaped value")


def _assemble(
    *,
    dataset_version: str,
    policy_version: str,
    model: str,
    mode: str,
    capture_time: str,
    fidelity: str,
    visibility: str,
    messages: list[dict[str, Any]],
    usage: dict[str, int | None],
) -> dict[str, Any]:
    return {
        "schema_version": TRACE_SCHEMA_VERSION,
        "projection_version": PROJECTION_VERSION,
        "dataset_version": dataset_version,
        "policy_version": policy_version,
        "model": model,
        "mode": mode,
        "capture_time": capture_time,
        "fidelity": fidelity,
        "visibility": visibility,
        "messages": messages,
        "usage": usage,
    }


def build_trace_envelope(
    *,
    messages: Any,
    usage: Mapping[str, Any],
    model: str,
    mode: str,
    dataset_version: str,
    policy_version: str,
    capture_time: str,
    forbidden_values: Iterable[str] = (),
) -> dict[str, Any]:
    """Build a ``private_local``, ``exact``-fidelity envelope from approved blocks.

    ``messages`` must be the post-projection, gate-approved conversation. ``forbidden_values``
    are the run's canonical identifiers; they are used only to check the envelope and are
    never stored in it. Any violation raises :class:`TraceSanitisationError`.
    """
    if mode not in _MODES:
        raise TraceSanitisationError("traces are captured only for live runs")
    envelope = _assemble(
        dataset_version=_require_str("dataset_version", dataset_version),
        policy_version=_require_str("policy_version", policy_version),
        model=_require_str("model", model),
        mode=mode,
        capture_time=_require_str("capture_time", capture_time),
        fidelity=FIDELITY_EXACT,
        visibility=VISIBILITY_PRIVATE,
        messages=_rebuild_messages(messages),
        usage=_rebuild_usage(usage),
    )
    check_envelope_is_safe(envelope, forbidden_values=tuple(forbidden_values))
    return envelope


def _validate_private(private: Any, forbidden_values: tuple[str, ...]) -> dict[str, Any]:
    """Strictly re-validate a private capture and return a clean rebuilt copy."""
    if not isinstance(private, Mapping) or frozenset(private) != ENVELOPE_FIELDS:
        raise TraceSanitisationError("private capture has unexpected or missing fields")
    if (
        private["schema_version"] != TRACE_SCHEMA_VERSION
        or private["projection_version"] != PROJECTION_VERSION
        or private["mode"] not in _MODES
        or private["fidelity"] != FIDELITY_EXACT
        or private["visibility"] != VISIBILITY_PRIVATE
    ):
        raise TraceSanitisationError("only a current private live capture can be exported")
    rebuilt = _assemble(
        dataset_version=_require_str("dataset_version", private["dataset_version"]),
        policy_version=_require_str("policy_version", private["policy_version"]),
        model=_require_str("model", private["model"]),
        mode=private["mode"],
        capture_time=_require_str("capture_time", private["capture_time"]),
        fidelity=FIDELITY_EXACT,
        visibility=VISIBILITY_PRIVATE,
        messages=_rebuild_messages(private["messages"]),
        usage=_rebuild_usage(private["usage"]),
    )
    check_envelope_is_safe(rebuilt, forbidden_values=forbidden_values)
    return rebuilt


def export_trace_envelope(
    private: Mapping[str, Any], *, forbidden_values: Iterable[str]
) -> dict[str, Any]:
    """Derive a separate, allowlist-built export envelope from a private capture.

    The capture is strictly re-validated first (exact top-level fields, exact block
    schemas, prohibited keys, credentials, canonical ids). The export is then built field
    by field — never copied — with untrusted model prose (assistant ``text`` blocks)
    withheld pending human review, labelled ``redacted_non_exact``, and checked again with
    the same ``forbidden_values`` and id-shape checks. The private capture is not modified.
    """
    forbidden = tuple(forbidden_values)
    clean = _validate_private(private, forbidden)
    exported_messages = [
        {
            "role": m["role"],
            "content": [
                {"type": "text", "text": _WITHHELD}
                if m["role"] == "assistant" and b["type"] == "text"
                else b
                for b in m["content"]
            ],
        }
        for m in clean["messages"]
    ]
    exported = _assemble(
        dataset_version=clean["dataset_version"],
        policy_version=clean["policy_version"],
        model=clean["model"],
        mode=clean["mode"],
        capture_time=clean["capture_time"],
        fidelity=FIDELITY_REDACTED,
        visibility=VISIBILITY_EXPORT,
        messages=exported_messages,
        usage=clean["usage"],
    )
    check_envelope_is_safe(exported, forbidden_values=forbidden)
    return exported


__all__ = [
    "CANONICAL_ID_PATTERN",
    "ENVELOPE_FIELDS",
    "FIDELITY_EXACT",
    "FIDELITY_REDACTED",
    "TRACE_SCHEMA_VERSION",
    "VISIBILITY_EXPORT",
    "VISIBILITY_PRIVATE",
    "TraceSanitisationError",
    "build_trace_envelope",
    "check_envelope_is_safe",
    "export_trace_envelope",
]
