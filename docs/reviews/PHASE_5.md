# Phase 5 — Independent review record

Factual record of the independent Codex review of the Phase 5 UI and the bounded
corrections applied in response. This is history, not a specification.

## Review

- **Baseline reviewed:** `41f1df4..d266539` (the accepted Phase 5 visual baseline).
- **Verification at review:** 330 offline tests passed; browser verification passed in both
  themes.
- **Verdict: FAIL** — eight findings: **2 high, 5 medium, 1 low**.
- **Scope of corrections (owner-authorised):** preserve the accepted visual design and every
  backend guarantee; targeted regression tests per finding; no Phase 5.5 / Phase 6 work; no
  new dependencies; no real credentials or paid calls; any persistence change must preserve
  existing databases with explicit compatibility tests; do not weaken receipt verification or
  approval.

## Findings and dispositions

### H1 — Credential resolution (HIGH) — RESOLVED
*Defect:* the live-availability check read the API key from the **process environment only**
(`Settings.has_api_key`), while transport construction read it from the **`.env` file only**
(`read_env_file`). The two sources could disagree: a key in the environment but not `.env`
showed live as available yet failed to build a transport, and a key in `.env` but not the
environment disabled live despite a usable key.
*Correction:* one authoritative resolver `config.resolve_api_key()` /
`config.api_key_available()` with **documented precedence — process environment over
`.env`** — used by **both** the availability check (`_get_context`) and transport
construction (`_select_investigator`). The raw key is never logged, echoed, stored in
`Settings`, or used as a cache key. A `VEYLATTICE_ENV_FILE` override (mirroring the existing
`VEYLATTICE_DATA_DIR`/`DB_PATH` overrides) lets tests isolate the `.env` source.
*Tests:* environment-only, `.env`-only, both (environment wins), neither — with fake
credentials; and `_select_investigator` live/no-key selection with a **fake transport**,
proving availability and the transport key come from the one resolver.
*Files:* `veylattice/config.py`, `veylattice/ui.py`, `tests/test_phase5_review.py`,
`tests/test_ui.py` (hermetic `.env` isolation).

### H2 — Run provenance (HIGH) — RESOLVED
*Defect:* persisted receipts and the execution tab were rendered by the **app's current
mode** (`ctx.mode`), so a receipt produced in `sample` mode could later be presented as
`live` (or vice-versa) after a mode switch or DB reopen.
*Correction:* the run's mode is persisted **immutably** at start in the append-only
`investigation_started` audit event detail (`{"run_id", "mode"}`) — **no schema change**, so
existing databases are untouched (`SCHEMA_VERSION` stays 1). A new read accessor
`InvestigationService.run_provenance(run_id)` returns the run's own mode; a run started
before provenance was recorded (legacy) returns **`unknown`** and is never relabelled. The
recommendation mode chip and the execution tab now render by run provenance, not app mode;
legacy/`unknown` runs are shown honestly from the audit summary.
*Tests:* a run records its mode; provenance **survives a cross-mode database reopen**
(sample run still reads `sample` under a `live` app); a legacy started-event without a mode
reads `unknown`.
*Files:* `veylattice/service.py`, `veylattice/ui.py`, `tests/test_phase5_review.py`.

### M1 — Receipt verification before "Verified" (MEDIUM) — RESOLVED
*Defect:* the receipt header displayed the **stored** `verification_status` as "Verified"
without re-checking it against the authoritative evidence, so a tampered or stale persisted
receipt could be shown as verified.
*Correction:* `InvestigationService.verify_current_receipt(request_id)` re-verifies the
current run's persisted receipt **now**, reusing the exact approval-time mechanism
(`approvals.verify_persisted_receipt` + the independent `stored_receipt_digest`): binding,
tamper-evident digest recheck, and domain re-verification against canonically reconstructed
evidence. The UI shows "Verified" only when this passes, otherwise "Unverified" with a note.
This is read-only and **does not replace or weaken** the approval-time re-verification.
*Tests:* a genuine receipt verifies; a **tampered persisted receipt** is not shown verified
**and** is still refused by `approve()` (`ReceiptVerificationError`).
*Files:* `veylattice/service.py`, `veylattice/ui.py`, `tests/test_phase5_review.py`.

### M2 — Safe and exception-safe execution traces (MEDIUM) — RESOLVED (second corrective round)
*Owner-authorised narrow interface extension.* The frozen specification
(`docs/SPECIFICATION.md`, UX v2) requires the Execution tab to render *"ordered real events,
tool names, duration, **arguments/results safely rendered**"*. Two earlier passes were
rejected: the first surfaced no arguments; the second built summaries from the **raw**
model-supplied arguments, which (a) disclosed sensitive text through raw record identifiers
and raw error messages, and (b) raised a `TypeError` building the summary when a malformed
`submit_recommendation` had `findings: 7` (a scalar, so `len(7)` threw and escaped). This is
the corrected disposition.

*Corrections:*
(a) **Run-level audit filtering** in the Audit view (a Run selectbox); the backend
`audit_trail(request_id=, run_id=)` already supported it.
(b) **Summaries built only from a successfully dispatched result's approved content.** The
agent's `_trace_args`/`_trace_detail` now take the `ToolResult` and read **only** its
validated, app-approved content — never the raw model arguments. A **rejected or failed call
has no argument summary**; its result is a **fixed description** mapped from the typed error
code (`_ERROR_DESCRIPTIONS`), so a raw error message that echoes model input is never shown.
On success: `get_entity`/`get_related_records` show only `record_type` **and only if it is one
of the app's known record types** (`_SAFE_RECORD_TYPES`) — the **raw identifier is omitted**;
`submit_recommendation` shows only the canonical, policy-derived `outcome`/`proposed_action`
enums (never `severity`/`summary`/`communication_draft`); `get_policy`/`validate_request` have
no argument summary. Both helpers are **total and exception-safe** (wrapped; any shape returns
a safe value, never raises) — this removes the `findings: 7` crash class entirely, because the
raw arguments are never touched and `findings` is only ever a count on the validated path.
(c) **Tool-name sanitisation at the presentation boundary.** An unrecognised tool's name is
model-controlled, so `SafeToolEvent` displays it only if it is a real tool name
(`TOOL_NAMES`), otherwise `"(unrecognised tool)"`. The DTO copies only the named observable
fields and re-bounds every string (≤160).
(d) **No persistence or trace-contract change.** Per the frozen persistence contract
(`docs/ARCHITECTURE.md`) the stored tables (`requests`, `investigations`, `audit_events`,
`decisions`, `simulated_actions`) hold **no per-tool trace**; `ToolCallTrace` is in-session
only and never serialised. A fresh in-session run shows the safe summaries; a
**reopened/historical run has no retained per-tool detail and is honestly labelled "unavailable
(not retained)" — never reconstructed or fabricated**. Sample mode keeps a genuinely empty
trace. `invalid_arguments` responses and the model's retry mechanism are preserved unchanged
(the agent still returns the typed error to the model, which can retry). This remains the
boundary the future v1.2 privacy/replay trace contract will align with — **no v1.2 is
implemented**.

*Reproduction (before → after):*
- `findings: 7` end-to-end — **before:** `TypeError` building the trace escaped and aborted the
  investigation; **after:** the malformed submit is a safe typed error (fixed description, no
  echo, no argument summary) and the model's **retry succeeds** (`test_agent.py:
  test_malformed_submit_findings_does_not_crash_trace_and_retry_succeeds`).
- Sensitive identifier / error message — **before:** the raw `record_id` and the raw error
  message (echoing the model's tool name / identifier) appeared in the trace; **after:** no
  attacker-controlled text appears in any summary field; the displayed tool name is sanitised
  (`test_agent.py: test_hostile_tool_and_scope_leak_no_attacker_text_in_trace`).

*Tests:* unit — summaries use only approved result content (raw id omitted, non-approved
`record_type` dropped, errors mapped to fixed descriptions, submit excludes
severity/summary/draft); totality/exception-safety across malformed scalar/null/str/object
content and unmapped error codes; `SafeToolEvent` sanitises an unrecognised tool name and
bounds long summaries; run-scoped `audit_trail` filtering. End-to-end — the two reproductions
above, plus the existing genuine-investigation trace assertions (updated: `get_entity` arg
summary shows `record_type` and **not** the raw id; `submit` shows enums only).
*Files:* `veylattice/agent.py`, `veylattice/ui.py`, `tests/test_phase5_review.py`,
`tests/test_agent.py`.

### M3 — Service boundary (MEDIUM) — RESOLVED
*Defect:* the UI performed sample-investigation orchestration (`SampleInvestigator`, calling
`policies.evaluate`/`build_receipt`/`canonical_evidence`) and read the repository/policy
engine directly.
*Correction:* `SampleInvestigator` moved to a backend module `veylattice/sampling.py`. New
**narrow service read accessors** — `list_requests`, `get_request`, `case_evidence` — let the
UI render without touching the repository or policy engine directly; the UI no longer imports
`policies`/`canonical_evidence`. No broad refactor.
*Tests:* `ui.SampleInvestigator is sampling.SampleInvestigator` (moved, not duplicated); the
read accessors return expected data and `case_evidence` never raises into the UI.
*Files:* `veylattice/sampling.py` (new), `veylattice/service.py`, `veylattice/ui.py`,
`tests/test_phase5_review.py`.

### M4 — Untrusted identifiers in Markdown (MEDIUM) — RESOLVED (second corrective round)
*Defect:* the first M4 pass escaped untrusted *names/roles/prose* but left untrusted
**identifiers** (supplier, purchase-order, employee, manager, software) interpolated directly
into Markdown **backtick code spans** (`` `{id}` ``), which a backtick in the value can break
out of. A codebase-wide sweep also found untrusted values (request subject, department, record
identifiers, check observed/expected/reference values, key-detail values, audit summary)
placed into `st.markdown`/`st.caption` via HTML-only `_escape`, which does not stop Markdown
link/image syntax (Streamlit markdown-parses every body).
*Correction:* a single robust neutraliser `_safe_inline` HTML-escapes `< > & " '` **and**
encodes every Markdown-significant inline character (`` [ ] ( ) ` ! * _ ~ | ``) as a **numeric
HTML entity** — so no link, image, code span, emphasis or raw HTML tag can form in any
Markdown-parsed or raw-HTML zone, while the value still renders as its literal characters with
**no backslash artefacts**. `_safe_id` wraps an identifier in a neutralised, monospaced
`.vl-id` span — **never a backtick code span**. Every untrusted identifier and value sink was
converted (record panels, the requests queue, the case-card header, the evidence retrieval
table, the recommendation summary, the check table's observed/expected/reference cells,
key-detail values, run/fixture/policy/model identifiers, the audit event summary, and `_chip`
labels). The AI summary is still literal `st.text`; the draft is a disabled text area; request
text and dataframes already render literally. The accepted visual design (layout, monospace
identifiers) is preserved. The now-unused backslash-based `_escape_md` was removed.
*Tests (actual rendering path, not the helper alone):* `_render_finance_records` and
`_render_it_records` are driven with **hostile identifiers** (backticks, Markdown links, remote
images, raw HTML) through a recording `st` double, asserting the emitted strings contain no raw
HTML tag (beyond our own `.vl-id` span), no `](` and no backtick — while proving the values are
present in escaped/entity form (not dropped). Plus `_safe_inline`/`_safe_id` unit checks that
clean identifiers (`SUP-014`, amounts) render with no artefacts.
*Files:* `veylattice/ui.py`, `tests/test_phase5_review.py`.

### M5 — Theme default (MEDIUM) — RESOLVED (owner-approved deviation)
*Owner decision:* **dark is the default theme**, with native user-selectable light retained.
`.streamlit/config.toml` already sets `base = "dark"` and defines both `[theme.dark]` and
`[theme.light]`. **Narrow owner-approved deviation from frozen v1.1**, whose
`docs/SPECIFICATION.md` specifies a light default; the frozen document is **not** modified
and the accepted theme design is not reversed — the deviation is recorded here and in
`docs/HANDOVER.md`.
*Tests:* `config.toml` has `base = "dark"` and a `[theme.light]` section (light retained).
*Files:* `.streamlit/config.toml` (comment only), `tests/test_phase5_review.py`.

### L1 — CSS compatibility (LOW) — DOCUMENTED
*Defect:* a few selectors target Streamlit's internal DOM (`data-testid`, BaseWeb
`data-baseweb`, generated `st-key-*` classes) and the `light-dark()`/`color-mix()` CSS, which
are not a public API and can change across Streamlit releases.
*Correction (bounded):* the compatibility risk is **documented** above `_LAYOUT_CSS`,
including that functional behaviour never depends on these selectors (only cosmetics do) and
that they are pinned to a verified Streamlit version (see pyproject/uv.lock; verified on
1.67). No redesign or broad CSS rewrite was performed, per the brief.
*Tests:* the compatibility note is present in `veylattice/ui.py`.
*Files:* `veylattice/ui.py`, `tests/test_phase5_review.py`.

## Verification of the corrections (offline, run once)

- `uv run ruff check .` — clean.
- `uv run ruff format --check .` — clean (46 files).
- `uv run pytest` — **357 passed** (the 330 pre-existing tests preserved + targeted regression
  tests for every finding, including the second-round M2 safe/exception-safe trace corrections
  and the M4 identifier-rendering corrections with adversarial inputs).
- No live/paid API call; no credential inspection; no commit/push; no schema migration; no
  frozen v1.1 document modified.

## Residual limitations

- Visual re-verification in a real browser (both themes) is the owner's acceptance step; the
  offline gates do not prove pixels.
- `verify_current_receipt` and the receipt digest are **tamper evidence**, not a security
  boundary (an attacker who can rewrite the whole database could rewrite both) — the
  authoritative domain re-verification remains the real gate, unchanged.
- The Execution tab now renders safe, allowlisted argument/result **summaries** for in-session
  runs; **reopened/historical runs have no retained per-tool detail** (the frozen persistence
  contract stores none) and are honestly labelled unavailable. Persisting per-tool traces would
  be a material persistence/trace-contract change and is deliberately **not** done here — it
  belongs to the v1.2 privacy/replay trace contract, which is **not** implemented.
