# Phase 3 — Independent review record

Factual record of the independent review of the Phase 3 agent (tool surface 3A,
offline orchestration 3B, API-integration readiness 3C) and the corrections
applied in response. This is history, not a specification.

## Scope
- **Reviewed baseline commit:** `019057a8ac8f22f6aef7cd622a492ebd9ab1cfbe`
- **Reviewed target commit:** `4c6537af370ef68cd7a1152348866952cf58c194`
- **Commits in range:** `e918825` (3A), `1e4e08c` (3B), `4c6537a` (3C)
- **Independent reviewer:** OpenAI Codex
- **Methodology reference:** `docs/REVIEW.md`

## Original review result
Codex independently executed the full quality gates and confirmed **212 passing
tests**, all **eight** canonical scenarios, and real Anthropic 2.14.0 request
serialisation (offline, via a local mock transport). No network, live-provider,
credential or paid call was made.

Acceptance recommendation: **FAIL — CORRECTIONS REQUIRED** — no P0, four P1, three
P2 and one P3 finding. The owner reviewed and authorised corrections within Phase 3
only, with the frozen specifications, fixtures, oracle, dependencies and
architecture unchanged. All corrections landed on top of `4c6537a` (the original
Phase 3 commits and their history are preserved).

## Findings, root causes and corrections

### P1-1 — Mandatory policy and validation tool activity not enforced
- **Root cause:** the completeness gate tracked only entity/related retrievals;
  `get_policy` and `validate_request` were not required, and
  `submit_recommendation` recomputed the outcome internally, so a model that
  retrieved the records and guessed the correct outcome was accepted (verified
  receipt) without ever retrieving the policy or running deterministic validation.
- **Correction (`veylattice/tools.py`, `veylattice/agent.py`):** `ToolSession` now
  tracks a successful `get_policy` (`policy_retrieved`) and binds a successful
  `validate_request` to the current retrieval-ledger *revision*. `RetrievalLedger`
  carries a monotonic `revision` bumped on every recorded retrieval, so later
  retrieval activity makes a prior validation stale (`validation_is_current`).
  `submit_recommendation` now rejects a submission with `policy_not_retrieved` or
  `validation_not_current` until the policy has been retrieved and validation is
  current. The agent finaliser additionally re-checks both before building the
  receipt (`VERIFICATION_FAILED` otherwise).
- **Regressions:** `test_tools.py::test_submit_without_policy_retrieval_denied`,
  `test_submit_without_validation_denied`, `test_submit_with_stale_validation_denied`
  (and re-validation restoring acceptance); `test_agent.py::`
  `test_investigation_without_policy_retrieval_fails`,
  `test_investigation_without_validation_fails`.

### P1-2 — "One transient retry" reset on every model turn
- **Root cause:** `transient_used` was local to `_invoke_model`, so each
  conversational turn received a fresh retry allowance; multiple transient retries
  were permitted across turns, bounded only by the ten-attempt limit.
- **Correction (`veylattice/agent.py`):** the transient-retry count moved to
  `_RunState.transient_retries_used` and is consumed investigation-wide; a second
  transient failure anywhere in the investigation terminates with `provider_error`.
- **Regression:** `test_transient_retry_is_not_renewed_each_turn` (transient
  failures on two separate turns → explicit failure). Existing single-retry and
  same-turn-double-failure tests still pass.

### P1-3 — Overall deadline not enforced after a provider call returns
- **Root cause:** remaining time was checked only *before* each call (and passed as
  its timeout); it was not rechecked after the call returned, between tool
  dispatches, or before/after receipt construction, so a late provider return could
  still produce a verified success past the deadline.
- **Correction (`veylattice/agent.py`):** a shared `_enforce_deadline` is applied
  after each provider return (usage already accounted), before each tool dispatch,
  before finalisation, and before/after receipt construction; an expired
  investigation returns `deadline_exceeded` with no receipt.
- **Regression:** `test_late_provider_return_does_not_succeed` (clock advanced past
  the deadline exactly as the recommendation returns → `deadline_exceeded`, no
  receipt). The existing mid-investigation deadline test still passes.

### P1-4 — A response exceeding the remaining tool budget could still succeed
- **Root cause:** `_loop` checked `accepted_args` before `budget_hit`, so an
  accepted submission at the last slot took precedence over budget overflow; and
  ordinary calls appearing after an accepted submission were still dispatched when
  budget remained.
- **Correction (`veylattice/agent.py`):** `budget_hit` now takes precedence over
  acceptance (a response overflowing the remaining budget fails with
  `tool_invocations_exhausted`, no receipt); and once a submission is accepted,
  every subsequent block (submission or ordinary call) is rejected without
  dispatch.
- **Regressions:** `test_accepted_submission_with_budget_overflow_fails`,
  `test_conflicting_submission_after_accept_is_not_dispatched`,
  `test_ordinary_call_after_accept_is_not_dispatched`.

### P2-1 — Findings could cite unrelated case evidence
- **Root cause:** finding evidence references were validated against one global set
  (every check's evidence plus every ledger record id), so a finding could cite any
  identifier from the case — e.g. a failed `FIN_AMOUNT_MATCH` citing only the
  supplier id.
- **Correction (`veylattice/tools.py`):** each finding's evidence references are
  now validated against its *cited check's* canonical evidence references, with an
  explicit rule that a check whose canonical evidence set is empty (e.g. a blocked
  dependency) admits no evidence citation.
- **Regressions:** `test_finding_citing_unrelated_case_evidence_denied`,
  `test_finding_for_empty_evidence_check_rejects_any_citation`.

### P2-2 — Installed-SDK timeout/retryable exceptions misclassified
- **Root cause:** classification used a hard-coded name set plus `status >= 500`,
  so `RequestTimeoutError` (408), `ConflictError` (409) and the explicit
  `RetryableError` base were classified permanent; because SDK auto-retries are
  disabled, the application's permitted retry was suppressed for these.
- **Correction (`veylattice/agent.py`):** `_classify_sdk_error` now uses the
  installed SDK taxonomy — `isinstance` against `APIConnectionError` (covers
  `APITimeoutError`), the explicit `RetryableError`, and `InternalServerError`
  (covers `OverloadedError`/`ServiceUnavailableError`/`GatewayTimeoutError`), plus
  HTTP 408/409/429 and 5xx — as transient; everything else (auth, 400, 404,
  non-SDK) is permanent. The single investigation-wide retry limit is preserved.
- **Regression:** `test_provider_error_classification` extended to cover
  `RequestTimeoutError`, `ConflictError`, `RetryableError`, `OverloadedError`,
  `ServiceUnavailableError` (transient) and `NotFoundError` (permanent), using the
  real SDK exception classes.

### P2-3 — Malformed native tool-use identifiers accepted
- **Root cause:** response normalisation copied tool-use ids/names without
  structural validation; duplicate, empty or oversized ids, non-mapping inputs,
  unsupported block types and negative usage could pass through to dispatch (six
  tool calls all sharing one id produced a verified receipt).
- **Correction (`veylattice/agent.py`):** a shared `_validate_response` enforces
  non-negative integer usage and unique, non-empty, bounded tool-use ids and
  bounded names over mapping inputs; it runs at the SDK adapter boundary (also
  rejecting unsupported block types and non-mapping raw inputs) and at the
  orchestration boundary. A malformed payload fails the run explicitly with
  `malformed_response` (distinct from `provider_error`).
- **Regressions:** `test_duplicate_tool_use_ids_rejected_at_orchestration`,
  `test_negative_usage_rejected_at_orchestration`,
  `test_duplicate_tool_use_ids_rejected_at_sdk_adapter`,
  `test_unsupported_block_rejected_at_sdk_adapter`,
  `test_non_mapping_tool_input_rejected_at_sdk_adapter`,
  `test_malformed_response_through_adapter_fails_run`.

### P3-1 — Tautological evidence-provenance assertion
- **Root cause:** the provenance test asserted `receipt.evidence == receipt.evidence`,
  which cannot fail and established nothing.
- **Correction (`tests/test_agent.py`):** the parametrised success test now
  independently reconstructs the expected `{record_type -> status}` map from the
  actual `tool_result` payloads the model received and asserts the receipt's
  evidence matches it. (The FIN-004 `ABSENT` purchase-order provenance test is
  retained.)

## Verification after corrections (local)
- `uv lock --check` — pass (55 packages); `uv sync --locked` — pass (54 checked).
- `uv run ruff check .` — pass; `uv run ruff format --check .` — pass (31 files).
- `uv run pytest -q` — **236 passed** (212 prior + 24 new/extended regressions).
- `git diff --check` — clean.
- All eight canonical outcomes still match the unchanged oracle, end-to-end through
  the agent loop. No live/paid API call was made; no credentials were read.

## Status
Corrections complete and gated locally. **Independent re-verification remains
pending**, and no live provider claim is made. After re-verification, a live smoke
test still requires explicit owner authorisation (see `docs/HANDOVER.md`).
