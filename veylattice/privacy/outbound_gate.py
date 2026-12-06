"""The last-outbound gate: validate the complete SDK request body, fail closed.

This is the final privacy boundary before any data reaches the external model
(docs/v1.2/PRIVACY.md §5; docs/v1.2/ARCHITECTURE.md §5, §4.9). It is enforced
**inside the live transport at the final SDK request-body boundary** — the exact
kwargs passed to ``messages.create`` in
:meth:`veylattice.agent.AnthropicTransport.create_message` (``thinking`` included) —
and is **required at live-transport construction**: an :class:`AnthropicTransport`
always holds a gate, so no live transport can be built without one.

Design (frozen contract):

* **Approved structure and origins.** On every ``create_message`` the gate
  re-validates the *complete* body — the system prompt, the tool schemas, every
  ``user`` content block (the projected first turn and every projected
  ``tool_result``) and every ``assistant`` block (model text and model-produced
  ``tool_use`` arguments). Nothing is trusted merely because it already sits in
  the accumulated history.
* **Positive allowlist by registration.** App-origin content is the typed
  projection built by :mod:`veylattice.privacy.projections`; the projection layer
  registers each approved block here as it is constructed. Provider-origin content
  is **untrusted**: only the *exact, digest-registered* response blocks the
  provider actually returned for **this run** may be round-tripped to the same
  provider. Any block that is neither an approved app block nor a registered
  provider block fails the body closed. This closes the path where a model could
  smuggle sensitive text back out by echoing it into a later turn.
* **Fail closed.** A validation failure raises :class:`PrivacyGateError`
  (``privacy_blocked``) *before* the SDK is called, so the blocked payload yields
  **zero** provider calls. The raised message is structural only — the blocked
  payload itself is never included, logged or echoed.

Strictness. The **complete** kwargs set is validated: exactly the eight approved
keys (no extra field), the approved ``model`` / ``system`` / ``max_tokens``, a bounded
numeric ``timeout``, ``tool_choice`` exactly ``{"type": "auto"}``, ``thinking`` in one
of the approved shapes, tool schemas whose **nested** JSON schemas use only allowlisted
keywords (and match the run's approved set exactly), and messages with exactly
``role``/``content`` whose blocks have exact per-type key sets. Values that are not
strict JSON fail closed.

Lifecycle. The gate is **per run**: the investigator calls :meth:`begin_run`
(resetting the registry and recording the approved model, system prompt, tool schemas
and ``max_tokens``) at the start of each investigation, registers approved app blocks
as it builds them, and the transport registers each provider response as it arrives.
An **unengaged** gate blocks every body: there is no pass-through mode, so a live
transport can never send anything outside a gated run.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from typing import Any

from ..tools import TOOL_NAMES

# The fixed, safe failure code surfaced when the gate blocks a payload.
PRIVACY_BLOCKED = "privacy_blocked"

# The exact provider request-body keys. Anything missing or extra blocks the body.
BODY_KEYS = frozenset(
    {"model", "system", "messages", "tools", "tool_choice", "max_tokens", "thinking", "timeout"}
)

_APPROVED_TOOL_CHOICE = {"type": "auto"}
_USER = "user"
_ASSISTANT = "assistant"
_MESSAGE_KEYS = frozenset({"role", "content"})

# Exact per-type key sets for content blocks, by origin. ``is_error`` is optional on a
# projected tool_result and, when present, must be exactly ``True``.
_USER_BLOCK_KEYS: dict[str, frozenset[str]] = {
    "text": frozenset({"type", "text"}),
    "tool_result": frozenset({"type", "tool_use_id", "content"}),
}
_ASSISTANT_BLOCK_KEYS: dict[str, frozenset[str]] = {
    "text": frozenset({"type", "text"}),
    "tool_use": frozenset({"type", "id", "name", "input"}),
}

# Tool definitions and their nested JSON-schema keywords (positive allowlist).
_TOOL_KEYS = frozenset({"name", "description", "input_schema"})
_SCHEMA_KEYS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "enum",
        "maxLength",
        "maxItems",
        "items",
    }
)
_SCHEMA_TYPES = frozenset({"object", "string", "array"})


class PrivacyGateError(Exception):
    """The outbound body failed privacy validation — fail closed, zero provider calls.

    Carries the fixed ``privacy_blocked`` code. The message is deliberately
    structural (it names *what kind* of part was unapproved, never the part's
    content), so the raw blocked payload is never leaked through the error.
    """

    code = PRIVACY_BLOCKED


def _digest(obj: Any) -> str:
    """A stable content digest over **strict** canonical JSON.

    Sorted keys, no insignificant whitespace, no ``default=`` fallback and no NaN, so a
    value that is not plain JSON (an object with a smuggling ``__str__``, a float NaN)
    fails closed instead of being stringified into the body.
    """
    try:
        encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise PrivacyGateError("a body part is not strict JSON") from exc
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_block(block: Any, allowed: Mapping[str, frozenset[str]], role: str) -> None:
    if not isinstance(block, Mapping):
        raise PrivacyGateError(f"a {role} content block is not an object")
    btype = block.get("type")
    keys = allowed.get(btype) if isinstance(btype, str) else None
    if keys is None:
        raise PrivacyGateError(f"a {role} content block has an unapproved type")
    present = frozenset(block)
    if btype == "tool_result" and "is_error" in present:
        if block["is_error"] is not True:
            raise PrivacyGateError("a tool_result is_error flag is malformed")
        present = present - {"is_error"}
    if present != keys:
        raise PrivacyGateError(f"a {role} {btype} block has unexpected or missing fields")
    if btype == "text" and not isinstance(block["text"], str):
        raise PrivacyGateError(f"a {role} text block is malformed")
    if btype == "tool_result" and not (
        isinstance(block["tool_use_id"], str) and isinstance(block["content"], str)
    ):
        raise PrivacyGateError("a tool_result block is malformed")
    if btype == "tool_use" and not (
        isinstance(block["id"], str)
        and isinstance(block["name"], str)
        and isinstance(block["input"], Mapping)
    ):
        raise PrivacyGateError("a tool_use block is malformed")


def _check_schema(schema: Any) -> None:
    """Validate one nested JSON schema against the keyword allowlist (recursive)."""
    if not isinstance(schema, Mapping):
        raise PrivacyGateError("a tool input schema is not an object")
    if set(schema) - _SCHEMA_KEYS:
        raise PrivacyGateError("a tool input schema uses an unapproved keyword")
    if "type" in schema and schema["type"] not in _SCHEMA_TYPES:
        raise PrivacyGateError("a tool input schema has an unapproved type")
    properties = schema.get("properties", {})
    if not isinstance(properties, Mapping):
        raise PrivacyGateError("tool schema properties are malformed")
    for name, sub in properties.items():
        if not isinstance(name, str):
            raise PrivacyGateError("tool schema property name is malformed")
        _check_schema(sub)
    if "items" in schema:
        _check_schema(schema["items"])
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(r, str) for r in required):
        raise PrivacyGateError("tool schema required list is malformed")
    enum = schema.get("enum", [])
    if not isinstance(enum, list) or not all(isinstance(e, str) for e in enum):
        raise PrivacyGateError("tool schema enum is malformed")
    if "additionalProperties" in schema and schema["additionalProperties"] is not False:
        raise PrivacyGateError("tool schemas must forbid additional properties")
    for bound in ("maxLength", "maxItems"):
        if bound in schema and not (_is_int(schema[bound]) and schema[bound] > 0):
            raise PrivacyGateError("tool schema bound is malformed")


def _check_tools(tools: Any) -> list[Mapping[str, Any]]:
    if not isinstance(tools, (list, tuple)):
        raise PrivacyGateError("tool schemas are not a list")
    for tool in tools:
        if not isinstance(tool, Mapping) or frozenset(tool) != _TOOL_KEYS:
            raise PrivacyGateError("a tool definition has unexpected or missing fields")
        if tool["name"] not in TOOL_NAMES or not isinstance(tool["description"], str):
            raise PrivacyGateError("a tool definition is not one of the approved tools")
        _check_schema(tool["input_schema"])
    return list(tools)


def _check_thinking(thinking: Any) -> None:
    """Approved thinking configurations only: disabled, or enabled with a token budget."""
    if not isinstance(thinking, Mapping):
        raise PrivacyGateError("thinking configuration is malformed")
    if dict(thinking) == {"type": "disabled"}:
        return
    if (
        frozenset(thinking) == {"type", "budget_tokens"}
        and thinking["type"] == "enabled"
        and _is_int(thinking["budget_tokens"])
        and thinking["budget_tokens"] > 0
    ):
        return
    raise PrivacyGateError("thinking configuration is not an approved shape")


class OutboundGate:
    """Validates the final SDK request body of one investigation run, fail-closed.

    One gate instance is shared, for a single run, between the
    :class:`~veylattice.agent.Investigator` (which registers approved app-origin
    content) and its :class:`~veylattice.agent.AnthropicTransport` (which registers
    provider responses and calls :meth:`validate_body` before every provider call).
    """

    def __init__(self) -> None:
        self._engaged = False
        self._model: str | None = None
        self._system: str | None = None
        self._max_tokens: int | None = None
        self._tools_digest: str | None = None
        # Digests of approved app-origin ``user`` blocks and of the exact provider
        # response blocks registered for this run. Reset on every ``begin_run``.
        self._app_blocks: set[str] = set()
        self._provider_blocks: set[str] = set()

    # -- per-run lifecycle ------------------------------------------------- #

    def begin_run(
        self,
        *,
        system: str,
        tools: Iterable[Mapping[str, Any]],
        model: str,
        max_tokens: int,
    ) -> None:
        """Engage the gate for a new run, recording the approved request constants.

        The tool schemas are validated against the nested-schema allowlist here, so an
        unapproved tool definition can never become "approved".
        """
        if not isinstance(system, str) or not isinstance(model, str) or not model:
            raise PrivacyGateError("approved system prompt or model is malformed")
        if not (_is_int(max_tokens) and max_tokens > 0):
            raise PrivacyGateError("approved max_tokens is malformed")
        approved_tools = _check_tools(list(tools))
        self._engaged = True
        self._model = model
        self._system = system
        self._max_tokens = max_tokens
        self._tools_digest = _digest(approved_tools)
        self._app_blocks = set()
        self._provider_blocks = set()

    @property
    def engaged(self) -> bool:
        """Whether a run has been started (``begin_run`` called)."""
        return self._engaged

    def register_app_blocks(self, blocks: Iterable[Mapping[str, Any]]) -> None:
        """Register approved app-origin ``user`` blocks (projected, outbound-only)."""
        for block in blocks:
            _check_block(block, _USER_BLOCK_KEYS, _USER)
            self._app_blocks.add(_digest(block))

    def register_provider_response(self, blocks: Iterable[Mapping[str, Any]]) -> None:
        """Register the exact provider response blocks that may be round-tripped.

        Only these exact, digest-registered blocks (the assistant text and the
        model-produced ``tool_use`` arguments the provider actually returned for
        this run) may reappear in a later body; nothing else is trusted by position.
        """
        for block in blocks:
            _check_block(block, _ASSISTANT_BLOCK_KEYS, _ASSISTANT)
            self._provider_blocks.add(_digest(block))

    # -- validation -------------------------------------------------------- #

    def check_messages(self, messages: Any) -> None:
        """Validate an ordered transcript against this run's registries (fail closed)."""
        if not self._engaged:
            raise PrivacyGateError("outbound gate is not engaged for a run")
        if not isinstance(messages, (list, tuple)):
            raise PrivacyGateError("messages are not a list")
        for message in messages:
            if not isinstance(message, Mapping) or frozenset(message) != _MESSAGE_KEYS:
                raise PrivacyGateError("a message has unexpected or missing fields")
            role, content = message["role"], message["content"]
            if role not in (_USER, _ASSISTANT):
                raise PrivacyGateError("a message has an unexpected role")
            if not isinstance(content, list):
                raise PrivacyGateError(f"{role} message content is not a list of blocks")
            allowed = _USER_BLOCK_KEYS if role == _USER else _ASSISTANT_BLOCK_KEYS
            registry = self._app_blocks if role == _USER else self._provider_blocks
            origin = "app-approved" if role == _USER else "registered provider"
            for block in content:
                _check_block(block, allowed, role)
                if _digest(block) not in registry:
                    raise PrivacyGateError(f"a {role} content block is not {origin} for this run")

    def validate_body(self, **kwargs: Any) -> None:
        """Validate the complete final SDK kwargs; raise :class:`PrivacyGateError` to block.

        Blocks when the gate is not engaged, when any key is missing or extra, and when
        any value departs from the run's approved structure and origins.
        """
        if not self._engaged:
            raise PrivacyGateError("outbound gate is not engaged for a run")
        if frozenset(kwargs) != BODY_KEYS:
            raise PrivacyGateError("request body has unexpected or missing fields")
        if kwargs["model"] != self._model:
            raise PrivacyGateError("model is not the approved model")
        if kwargs["system"] != self._system:
            raise PrivacyGateError("system prompt is not the approved trusted prompt")
        max_tokens = kwargs["max_tokens"]
        if not (_is_int(max_tokens) and max_tokens == self._max_tokens):
            raise PrivacyGateError("max_tokens is not the approved bound")
        timeout = kwargs["timeout"]
        if not (
            isinstance(timeout, (int, float))
            and not isinstance(timeout, bool)
            and math.isfinite(timeout)
            and timeout > 0
        ):
            raise PrivacyGateError("timeout is malformed")
        tool_choice = kwargs["tool_choice"]
        if not isinstance(tool_choice, Mapping) or dict(tool_choice) != _APPROVED_TOOL_CHOICE:
            raise PrivacyGateError("tool_choice is not the approved dynamic selection")
        _check_thinking(kwargs["thinking"])
        if _digest(_check_tools(kwargs["tools"])) != self._tools_digest:
            raise PrivacyGateError("tool schemas do not match the approved set")
        self.check_messages(kwargs["messages"])
