# Development handover

Progress and continuity notes for the next Claude Code session. This is **not**
a specification or architecture document. The authoritative documents below take
precedence over anything written here; if this file ever conflicts with them,
follow them and correct this file.

> **Note on statuses.** This file is an append-only development log. The phase and
> status annotations below (including "(not committed)", "no live/paid call" and
> similar) are **point-in-time** records from the moment each entry was written and
> are not re-synchronised afterwards. For the authoritative current state of the
> project, see `CHANGELOG.md` and the phase reviews in `docs/reviews/`.

## 1. Project purpose and non-negotiable principles
Veylattice is a local-first, industry-agnostic **agentic operations intelligence**
workspace. One shared agent + pipeline drives **two** workflows — finance/
procurement invoice investigation and IT/identity software-access investigation —
and must never fork into two separate applications.

Non-negotiables:
- **AI investigates; deterministic code validates; humans authorise.** The model
  interprets, strategises and writes prose. It has no authority to approve or
  execute business actions, and no unrestricted DB/filesystem/shell/network access.
- Signature feature: the **evidence-linked Decision Receipt** — a machine-verifiable
  link from evidence → typed checks → deterministic allowed outcome → human decision.
- All data and actions are **synthetic**; consequential actions are simulated only.
- This is a **portfolio / recruitment** demonstration prototype, not production
  software. Engineering quality and honesty over feature count.

## 2. Authoritative documentation (precedence order)
1. `CLAUDE.md` and `AGENTS.md` (shared engineering instructions; phase gating).
2. Frozen v1.1 planning docs — **do not modify without owner approval**:
   `docs/SPECIFICATION.md`, `docs/ARCHITECTURE.md`, `docs/DEVELOPMENT_PLAN.md`,
   `docs/EVALUATION.md`, `docs/REVIEW.md`.
3. `CHANGELOG.md` (actual completed work) and this `docs/HANDOVER.md`.

## 3. Current development status
- **Phase 0 (planning docs)** and **Phase 1 (foundation/tooling)**: complete and committed.
- **Phase 2 (domain and data layer): FORMALLY ACCEPTED.** Review trail: Codex
  reviewed `2225a67` (6×P1, 1×P2) → corrected in `0dbb975`; re-reviewed `0dbb975`
  (seven original findings resolved) and raised **two further P1 defects** (#8
  snapshot/version provenance, #9 retrieval-ledger consistency) → corrected in
  `c2d1a58`; re-reviewed `c2d1a58` (#9 resolved; #8 partially resolved — a residual
  input-binding defect) → corrected in `95fe189`. Codex independently reviewed
  `c2d1a58..95fe189` and issued a final **PASS**: **all nine findings resolved at
  their intended boundaries**, 117 tests independently passed, Ruff lint/formatting
  and `git diff --check` passed, no material regressions. See `docs/reviews/PHASE_2.md`.
- **Verification (local + independently reproduced):** `uv lock --check`,
  `uv sync --locked`, `uv run ruff check .`, `uv run ruff format --check .` all pass;
  **`uv run pytest -q` = 117 passed**; `git diff --check` clean. All eight canonical
  scenarios and check statuses match the unchanged oracle.
- **Phase 3A (agent tool surface) — COMMITTED (`e918825`).** The five native tool
  schemas, typed tool argument validation, request-scoped tool dispatch, the
  current-investigation retrieval ledger, and offline unit tests. Delivered in
  `veylattice/tools.py` (`ToolSession`, `RetrievalLedger`, strict arg models,
  `tool_schemas()`) with `tests/test_tools.py` (+47). 164 tests. Independently
  reviewable; not yet independently reviewed.
- **Phase 3B (offline agent orchestration) — IMPLEMENTED (not yet reviewed, not
  committed).** The bounded investigation loop, provider-independent model
  interface and the investigator prompt. Delivered in `veylattice/agent.py`
  (`Investigator`, `ModelTransport`, normalised request/response/usage types,
  `AnthropicTransport` binding, `UsageAccount`, `ToolCallTrace`, `FailureReason`,
  `InvestigationResult`) and `veylattice/prompts/investigator.md`, with
  `tests/test_agent.py` (+30). `uv run pytest` = **194 passed**; Ruff lint/format,
  `uv lock --check`, `uv sync --locked` and `git diff --check` all clean. All eight
  canonical outcomes reconstruct end-to-end through the agent loop (via the
  observed retrieval ledger, never `collect_case_evidence`) and still match the
  unchanged oracle. The receipt is built through the authoritative snapshot
  (`policies.build_receipt`). **Offline only: no live API call, no approval
  service, no UI. Stopped at the Phase 3B checkpoint; not committed (awaiting owner
  approval).**
- **Phase 3 independent review — CORRECTIONS APPLIED (not committed).** Codex
  reviewed `019057a..4c6537a` and returned **FAIL** (four P1, three P2, one P3; 212
  tests and all eight scenarios passed); all eight were corrected under owner
  authorisation within Phase 3 (no frozen-doc/fixture/oracle/dependency/architecture
  changes): P1-1 mandatory `get_policy` + current `validate_request` (new
  `RetrievalLedger.revision`, `ToolSession.policy_retrieved`/`validation_is_current`,
  `policy_not_retrieved`/`validation_not_current` errors); P1-2 investigation-wide
  transient retry; P1-3 deadline rechecks after each provider return, between
  dispatches and around receipt build; P1-4 tool-budget precedence over acceptance +
  reject-all-after-accept; P2-1 per-check finding evidence; P2-2 installed-SDK error
  classification (408/409/429/5xx + `RetryableError`); P2-3 malformed-response
  validation at adapter + orchestration boundaries; P3-1 non-tautological provenance
  test.
  - **Re-review of the corrections commit `050469f` (targeted):** six of eight findings
    independently resolved; two residual corrections (P2-1 exact-equality finding
    evidence; P2-3 validate usage before accumulation, rejecting negative/string/boolean
    counts) applied in `e540080`.
  - **Final independent offline review at `e540080`: PASS FOR LIVE VERIFICATION
    (ACCEPTED).** All eight findings independently resolved; **252 tests passed**; all
    eight canonical scenarios passed; all quality gates passed; no material regressions.
    **The offline engineering review of Phase 3 is accepted.** `uv run pytest` = **252
    passed**. See `docs/reviews/PHASE_3.md`. **Phase 3 final acceptance remains pending
    live verification** (owner-authorised paid smoke test; no live call made yet).
- **Phase 3C (API integration readiness) — IMPLEMENTED (review corrections applied,
  not committed).** Offline readiness only; **no live/paid call has been made.** SDK/
  model compatibility is now verified offline against `anthropic` 2.14.0 and
  `claude-haiku-5-5` (create kwargs accepted, model id known, `thinking` disabled is
  the valid config). Added `agent.build_live_transport` (client built with
  `max_retries=0`; key passed straight to the SDK, never logged), `config.read_env_file`
  (application-local `.env`; key never stored in `Settings`), and the owner-triggered
  one-case live smoke test (`run_live_smoke`/`format_smoke_report`/`main`, i.e.
  `uv run python -m veylattice.agent --case <ID> --confirm-live`). `AnthropicTransport`
  is now exercised offline via a fake client. `tests/test_agent.py` (+18). `uv run pytest`
  = **212 passed**; Ruff lint/format, `uv lock --check`, `uv sync --locked` and
  `git diff --check` all clean. **Stopped at the Phase 3C readiness checkpoint; the
  live smoke test is NOT executed and awaits explicit owner authorisation.**
- **Live verification — one-case smoke DONE; full evaluation still pending.** The
  owner-authorised one-case live smoke test has now been **run successfully on
  IT-001** (`claude-haiku-5-5`): verified Decision Receipt, 5/5 evidence checks, 7
  tool calls, 6.474 s, estimated USD 0.001763. This exercises the
  `AnthropicTransport` request/usage mapping and the `thinking`-disabled config
  against a real endpoint for one case, satisfying the Phase 3 "pending live
  verification" note above **for that one case**. It is a **single readiness trial,
  not the evaluation suite**: the Phase 6 live evaluation batch (8 cases, 10
  attempts/case preflight/caps) belongs to the evaluation runner and remains
  **not run**. (The two Phase 3/3C entries above are preserved as point-in-time
  checkpoint records — see the status note at the top of this file.)
- **Phase 4 (approval and audit) — FORMALLY ACCEPTED (complete).** Final independent
  review at `41f1df4` returned **PASS**: all six findings independently resolved, **305
  tests passed**, all quality gates passed. Baseline committed at `2b07583`; corrections
  at `c76cb67`, `beab1d0` and `41f1df4`. The persistence layer, request state machine,
  investigation lifecycle (success/failure/controlled retry), human approval and
  rejection with authoritative receipt re-verification, permitted simulated-action
  recording, atomic decision+action+audit persistence, duplicate/concurrent prevention,
  append-only audit history, restart recovery of abandoned runs, and fail-safe schema
  compatibility. Delivered in the previously-stub modules `veylattice/service.py`
  (`InvestigationService`, the legal state machine), `veylattice/approvals.py`
  (`approve`/`reject`, re-verification, simulated action) and `veylattice/audit.py`
  (append-only events), plus persistence foundations in `veylattice/repository.py`. The
  accepted Phase 3 `Investigator` is integrated **unchanged**; `models.py`,
  `policies.py`, `agent.py` and `tools.py` are not modified.
  - **Independent review of `dbbfd06..2b07583` — FAIL → CORRECTIONS APPLIED (not
    committed).** Codex confirmed 276 passing tests, all eight canonical investigations
    and approvals, transaction rollback and at-most-one execution, and raised **six
    reproducible findings** (four P1, two P2). All six were corrected under owner
    authorisation within Phase 4: **P1-1** receipt binding + independent digest +
    canonical-evidence re-verification (forged run-ids/source fields now rejected);
    **P1-2** compare-and-set finalisation + lease-based recovery (stale runs never
    succeed; active runs never abandoned); **P1-3** verify-before-write + PRAGMA
    structural checks (PK/UNIQUE/FK/NOT NULL) + `PRAGMA user_version` schema versioning;
    **P1-4** only bounded safe failure reasons persisted (no raw exception/provider
    text); **P2-1** decision-aware `final_receipt` projection without mutating the stored
    receipt; **P2-2** UNIQUE/busy races translated to stable domain errors without
    concealing unrelated integrity failures. +21 regression tests in
    `tests/test_phase4_review.py`. The corrections commit is `c76cb67`. See
    `docs/reviews/PHASE_4.md`.
  - **Re-review of `c76cb67` — FIVE OF SIX RESOLVED; one residual correction applied
    (not committed).** The re-review confirmed **P1-1, P1-2, P1-4, P2-1 and P2-2 fully
    resolved** (297 tests passed) and found a single residual **P1-3** defect:
    `open_database` treated a `user_version`-0 database holding unrelated schema objects
    (none of ours) as "fresh" and would initialise over a foreign database. Corrected in
    `repository.py::open_database` (new `_database_is_empty`): only a genuinely empty
    database — or a fresh `:memory:` — is initialised in place; a legacy/current
    Veylattice database is verified; an unversioned foreign database is **rejected before
    any write**, its bytes preserved. A follow-up re-review flagged that the emptiness
    check's `LIKE 'sqlite_%'` wildcard-matched legitimate `sqliteX` foreign objects;
    corrected to `GLOB 'sqlite_*'` (literal underscore) in `41f1df4`. The five resolved
    findings were not modified. +8 regression tests.
  - **Final independent review of `41f1df4` — PASS (ACCEPTED).** All six findings
    independently resolved (P1-1, P1-2, P1-3, P1-4, P2-1, P2-2); **305 tests passed**
    (15.32s); all reported quality gates passed. **Phase 4 is formally accepted and
    complete.** See `docs/reviews/PHASE_4.md`.
- **Phase 5 (UI) — OWNER-ACCEPTED VISUAL BASELINE (not committed; independent engineering
  review pending).** The initial functional Streamlit implementation passed 318 tests but failed
  owner visual acceptance. The owner-authorised refinement preserves every existing
  Phase 5 interaction and the accepted backend boundaries while replacing the generic
  presentation:
  - **Shell:** three-layer Veylattice mark/wordmark, compact native button navigation with
    active state, wide 1560px workspace, compact environment and mode indicators.
  - **Requests:** designed KPI cards, integrated search/department/status filters, and a
    structured native-action queue with monospace IDs and distinct finance/IT chips (no
    spreadsheet dataframe).
  - **Decision Receipt:** prominent verified recommendation band, allowed/proposed action
    distinction, native differentiated approval/rejection, compact policy table, key
    trusted facts, coverage summary and balanced desktop layout; native Overview / Evidence
    / Execution tabs continue to render actual receipt/evidence/trace data.
  - **Audit/Evaluation:** structured activity feed and meaningful empty/unmeasured states;
    Phase 6 remains not run and no metrics/activity are fabricated.
  - **Themes:** native selection retained; controlled presentation CSS binds the exact
    light/dark tokens through the rendered app's real `color-scheme`; all dynamic HTML
    values are escaped and all functional interactions remain native Streamlit widgets.
  - **Actual verification (2 Dec 2026):** focused UI suite 13 passed; full offline suite
    exits 0 with **318 tests collected/passed**; Ruff lint/format and `uv lock --check`
    pass. A real local sample-mode app used an isolated temporary database. Headless Chrome
    at 1920×1080 inspected all three primary views in both themes and the Decision Receipt;
    FIN-001 open/investigate and rerun/theme persistence were exercised. No live/paid call,
    credential inspection, commit or push. The owner accepted this visual baseline on
    2 Dec 2026.
  - **Typography / navigation / QA refinement (2 Dec 2026) — OWNER-ACCEPTED (committed).**
    The owner **visually and functionally accepted** these typography and navigation
    refinements (330 tests passed; the accepted Codex design preserved). Independent
    Phase 5 engineering review still remains pending.
    Owner-authorised refinement on top of the accepted baseline `9af1142`. Codex's
    unfinished tracked typography edits were backed up to the named stash
    `codex-phase5-typography-wip (unaccepted)` (stash commit `9f59ac2`) and the committed
    `ui.py` baseline restored (stash **not** reapplied; `New folder/`, `.env` and the
    runtime DB preserved; no `git clean`). Changes are confined to `veylattice/ui.py` and
    `tests/test_ui.py`. (1) **Sidebar Requests always returns to the queue** — each sidebar
    nav click clears `selected_request`, so it no longer re-enters the last-viewed case.
    (2) **Fixed-header clipping fixed** — `[data-testid="stHeader"]` background neutralised
    and `.block-container` top padding raised 1.75rem→4rem so the case-workspace
    breadcrumb/back control clears Streamlit's fixed header. (3) **Typography raised into
    the requested ranges** while keeping the accepted design and responsive rem/clamp
    sizing (headings 32–36px, recommendation ~23px, sections ~19px, body ~15.5px,
    tables/nav ~14–15px, KPI ~30px, labels ~13–14px, badges/meta ~12.5px), with added
    line-heights and a stronger `--vl-muted` contrast token in both themes. (4) **+12
    navigation regression tests** (sidebar button and back control from every state; a
    cross-view round trip; a header-clearance guard). `uv run pytest` = **330 passed**;
    Ruff lint/format clean. A local sample-mode `streamlit run` over an isolated temp DB
    served HTTP 200 with no errors. No automated browser was available in the implementing
    session, so automated visual verification was not performed; the owner subsequently
    confirmed the result visually and functionally. The backup stash
    (`codex-phase5-typography-wip (unaccepted)`, stash commit `9f59ac2`) is retained.
- **Phases 6–7: not implemented.**

## 4. Implemented modules and interfaces
Flat package `veylattice/` (editable install); fixtures in `data/`; entry `app.py`
(placeholder until Phase 5). Public surface actually implemented:

**`veylattice/models.py`** — strict Pydantic v2 definitions, no logic.
Enums: `Workflow`, `RequestState`, `CheckStatus{pass,fail,blocked}`, `Outcome` (8 values),
`VerificationStatus{verified,needs_recommendation,rejected}`, `DecisionState`,
`EvidenceStatus{retrieved,absent,no_reference,not_requested}`. `outcomes_for(workflow)`.
Records (frozen, `extra="forbid"`, strict scalar fields): `Supplier`, `PurchaseOrder`,
`InvoiceHistoryEntry`, `Employee`, `SoftwareCatalogueItem`, `ManagerApproval`,
`LicenceRecord`. Request side: `BusinessRequest`, `AllowedReferences`,
`FinanceCaseInputs`, `ItCaseInputs`. Evidence/receipt: `RetrievalEvidence` (has
`.found` property), `FinanceEvidence`, `ItEvidence`, `CheckRecord`, `Coverage`
(`.complete`, `.counters_consistent`), `PolicyEvaluation`, `DecisionReceipt`,
`ExpectedOutcome`.

**`veylattice/repository.py`** — `FixtureRepository(data_dir=None)`:
- `list_requests() -> tuple[BusinessRequest, ...]`
- `get_request(request_id) -> BusinessRequest` (`UnknownRequestError`)
- `get_entity(request_id, record_type, record_id) -> record | None` — raises
  `ScopeError` unless `record_id` is in the **authoritative scope** derived from the
  request's trusted case inputs (NOT the `allowed_references` field); returns `None`
  for permitted-but-absent (negative lookup). `record_type` ∈
  `ENTITY_TYPES = {supplier, purchase_order, employee, software}`.
- `authoritative_scope(request) -> AllowedReferences` — the exact minimal scope a
  case may retrieve (own supplier/PO, or own employee/software). Fixtures whose
  declared `allowed_references` differ are rejected on load (`DataIntegrityError`).
- The repository is the **single authoritative snapshot**: `.fixture_version` (content
  hash of the exact fixture bytes loaded, retained) and `.catalogue` (a
  `PolicyCatalogue` from the same directory, with `.content_hash`). It satisfies the
  `policies.Snapshot` protocol used to build/verify receipts.
- `get_related_records(request_id, record_type) -> tuple` — case-scoped;
  `RELATED_TYPES = {invoice_history, manager_approval, licence}`.
- `collect_case_evidence(request_id) -> FinanceEvidence | ItEvidence` — performs
  every scoped lookup deterministically and records retrieval evidence. **This is
  a data-layer convenience for tests and the deterministic receipt. It is NOT the
  agent's tool loop and must not be used in Phase 3 to fabricate agent retrieval.**
- Errors: `RepositoryError` → `ScopeError`, `UnknownRequestError`, `DataIntegrityError`
  (duplicate IDs / inconsistent references, enforced on load).
- SQLite foundations: `SCHEMA`, `connect(db_path)` (enables `PRAGMA foreign_keys=ON`,
  `Row`), `initialise_schema(conn)`, `open_database(db_path)`, `seed_requests(conn, requests) -> int`.
  Tables: `requests, investigations, audit_events, decisions, simulated_actions`.
  **Composite foreign keys** align run↔request (`decisions`, `audit_events`) and
  decision↔run (`simulated_actions`); `UNIQUE(run_id)` on decisions/actions. Schema
  uses `CREATE TABLE IF NOT EXISTS`, so new constraints apply to **newly created**
  databases only — delete any stale local `.runtime/*.db` (nothing is auto-deleted;
  no runtime DB is tracked). **State transitions, decision/action recording and
  restart recovery are Phase 4** — only the schema/constraints exist now.

**`veylattice/policies.py`** — pure engine + receipt assembly.
- `PolicyCatalogue(data_dir=None)`: `.policy_id(wf)`, `.version(wf)`, `.label(wf, id)`,
  `.reference(wf, id)`, `.required_check_ids(wf)`; `default_catalogue()`.
- Check ID constants (`FIN_*`, `IT_*`); `EvidenceIntegrityError`;
  `Snapshot` (Protocol: `.catalogue`, `.fixture_version`, and the scoped reads
  `.get_request`/`.get_entity`/`.get_related_records`); `PolicyCatalogue.content_hash`.
- `_bind_inputs_to_snapshot(request, evidence, snapshot)` — shared internal guard run
  at **both** receipt entry points. Retrieves the authoritative request from the
  snapshot by ID and requires the supplied request's trusted case inputs/scope, and
  every supplied typed record + related collection, to equal the snapshot's own scoped
  records **by value** (order-independent). Rejects stale/foreign/modified/inconsistent
  data (`EvidenceIntegrityError`; unknown-request/scoped-read failures convert to the
  same so verification fails safely). It establishes domain consistency only and never
  replaces or populates the agent's observed retrieval ledger.
- `evaluate(request, evidence, catalogue=None) -> PolicyEvaluation` — validates
  evidence identities against case inputs first (raises `EvidenceIntegrityError`).
- `validate_retrieval_ledger(request, evidence)` — raises `EvidenceIntegrityError` if a
  retrieval entry contradicts the typed records (status vs record/collection, scope,
  NO_REFERENCE/NOT_REQUESTED semantics, duplicates, incomplete/invalid entries).
- `verify_receipt(receipt, request, evidence, snapshot) -> VerificationStatus`
  — **authoritative**: recomputes the canonical evaluation + validates the retrieval
  ledger using `snapshot.catalogue`, and requires the receipt to match exactly,
  including version hashes taken from the SAME snapshot. The receipt's own values and
  stored `verification_status` are NOT trusted (always re-verify).
- `build_receipt(request, evidence, snapshot, *, run_id=None, proposed_action=None,
  summary=None, communication_draft=None) -> DecisionReceipt` — recomputes the
  evaluation and stamps version hashes from the one `snapshot`; `DecisionReceipt` is `frozen`.

**`veylattice/config.py`** — `find_repo_root()`, `data_dir()` (env override
`VEYLATTICE_DATA_DIR`), `Settings` (`mode∈{sample,replay,live}`, `anthropic_model`,
`db_path`, `has_api_key`), `load_settings(environ=None)`, `content_hash(parts)` (short
sha256 over the exact *loaded* bytes — used by the repository and catalogue to bind
their retained hashes), file-name constants. (The old cached path-based
`fixture_version`/`policy_version` were removed.)

**`veylattice/evaluation.py`** — `load_expected_results(data_dir=None) -> dict[str, ExpectedOutcome]`.
The live evaluation runner is Phase 6; only the oracle loader exists now.

**`veylattice/tools.py`** (Phase 3, first bounded portion) — the agent tool surface,
no model/loop. `TOOL_NAMES` (the five allowlisted tools) and typed error-code
constants (`UNKNOWN_TOOL`, `INVALID_ARGUMENTS`, `SCOPE_DENIED`,
`INCOMPLETE_INVESTIGATION`, `REQUEST_MISMATCH`, `OUTCOME_MISMATCH`,
`UNSUPPORTED_ACTION`, `INVALID_POLICY_REFERENCE`, `INVALID_FINDING`,
`MISSING_FINDING`). Strict argument models (`extra="forbid"`, bounded):
`GetEntityArgs`, `GetRelatedRecordsArgs`, `GetPolicyArgs`, `ValidateRequestArgs`,
`Finding`, `SubmitRecommendationArgs`.
- `RetrievalLedger(request)` — the current-investigation observed ledger.
  `record_entity`/`record_related`, `missing_record_types()`, `is_complete()`,
  `observed_ledger() -> tuple[RetrievalEvidence,...]` (un-attempted required
  lookups reported as `NOT_REQUESTED`; unreferenced ones as `NO_REFERENCE`),
  `build_evidence() -> FinanceEvidence|ItEvidence` (raises if incomplete). Built
  from actual dispatch only — **never** from `collect_case_evidence`.
- `ToolResult(tool, ok, content)` — JSON-serialisable dispatch result; `.is_error`.
- `ToolSession(repository, request_id)` — request-scoped dispatch. `.request`,
  `.ledger`, `.policy_retrieved`, `.validation_is_current`, `.tool_schemas()`
  (workflow-scoped Messages-API defs), and `dispatch(tool_name, arguments) ->
  ToolResult`. Enforces the allowlist, strict arg validation, repository scope
  (out-of-scope/cross-workflow → `scope_denied`), the `incomplete_investigation`
  gate on `validate_request`, and the deterministic `submit_recommendation` gate.
  That gate now also requires **mandatory tool activity** (Phase 3 review P1-1): a
  prior successful `get_policy` (`policy_not_retrieved`) and a `validate_request`
  that is current against the retrieval ledger (`validation_not_current`; a
  successful `validate_request` is bound to `RetrievalLedger.revision`, which bumps
  on every retrieval, so later retrieval makes it stale). Each finding's evidence
  set must **equal** its cited check's canonical evidence set, order-independent
  (P2-1; empty canonical set → empty citation). Mutates no persistent state; builds
  no receipt.

**`veylattice/agent.py`** (Phase 3B) — offline-capable agent orchestration; no
live API call is ever made here. Provider-independent surface: `ModelTransport`
(Protocol), normalised `ModelRequest`/`ModelResponse`/`ModelUsage`/`ToolUseBlock`/
`TextBlock`, and `TransportError(transient: bool)`. `AnthropicTransport(client)` is
the only provider-specific binding (injected `client` built with `max_retries=0`;
temperature/top_p/top_k omitted, thinking disabled); it is **not exercised offline**
and is unverified against a live SDK. `Investigator(transport, repository, *, model,
now, run_id_factory, max_*...)` runs one bounded investigation via
`.investigate(request_id) -> InvestigationResult`:
- Builds the trusted system prompt (`load_system_prompt()` from
  `prompts/investigator.md`) and a first user turn with trusted record identifiers
  plus the untrusted `request_text` fenced as data.
- Loops with `tool_choice={"type":"auto"}`, dispatching the model's chosen tools
  through a `ToolSession` (dynamic, not a fixed sequence); appends the assistant
  `tool_use` turn verbatim and a matching `tool_result` per call (IDs preserved,
  `is_error` flagged). Invalid/unknown/budget-exhausted calls return typed errors
  the model can recover from.
- Limits (constants): `MAX_MODEL_ATTEMPTS`=10, `MAX_TOOL_INVOCATIONS`=12,
  `MAX_TOKENS_PER_RESPONSE`=1024, `DEADLINE_SECONDS`=120, `MAX_TRANSIENT_RETRIES`=1,
  `MAX_ESTIMATED_INPUT_TOKENS`=16000 (preflight, conservative chars/4, disclosed).
  Termination is always explicit via `FailureReason`; no silent fallback, no
  free-text final success. Phase 3 review corrections: the single transient retry is
  counted investigation-wide on `_RunState` (P1-2); the deadline is rechecked after
  each provider return, between dispatches and around receipt build (P1-3); the tool
  budget takes precedence over an in-response acceptance and every block after an
  acceptance is rejected without dispatch (P1-4); provider-error classification uses
  the installed SDK taxonomy incl. 408/409/429/5xx and `RetryableError` (P2-2); and a
  shared `_validate_response`/`_validate_usage` rejects malformed responses
  (duplicate/empty/oversized tool-use ids, oversized names, non-mapping inputs,
  unsupported blocks, and negative/string/boolean usage) at both the adapter and
  orchestration boundaries → `MALFORMED_RESPONSE` (P2-3). Usage is validated **before**
  accumulation, so malformed usage never contaminates accounting while valid usage on
  a late response is still accounted.
- On an accepted `submit_recommendation`, verifies against **observed** execution:
  the retrieval ledger must be complete from actual dispatch and (P1-1) the policy
  must have been retrieved and validation be current; evidence is rebuilt from the
  observed ledger (never `collect_case_evidence`), re-validated, the deterministic
  outcome recomputed and required to equal the accepted outcome, then the Decision
  Receipt is built via `policies.build_receipt(request, evidence, repository, ...)`
  and required to be `VERIFIED`. The deadline is also re-enforced before returning
  success (P1-3).
- Accounting: `UsageAccount` (cumulative, unknown stays unknown), `estimated_cost_usd`
  (estimate only; pricing dated 2026-11-27), ordered `ToolCallTrace` (no
  chain-of-thought), attempt/invocation counts, peak estimated input, elapsed time.

Phase 3C API-integration readiness (same module; no live call yet):
- `build_live_transport(api_key, *, model, timeout, thinking)` — constructs
  `anthropic.Anthropic(max_retries=0, timeout=…)` (SDK retries disabled; `anthropic`
  imported lazily) and returns an `AnthropicTransport`. The key is passed straight to
  the SDK and never logged/stored.
- `config.read_env_file(path=None)` — reads the git-ignored `.env` via `python-dotenv`;
  the key is used only to build the transport and is never stored in `Settings`.
- `run_live_smoke(case_id, *, api_key=None, model, data_dir=None, transport=None)` —
  one investigation for one case (inject `transport` for offline tests), plus
  `format_smoke_report(result)` and a `main()` CLI. The live smoke test command is
  `uv run python -m veylattice.agent --case <ID> --confirm-live`. A single
  investigation may make **several** paid API requests (one per model attempt, bounded
  by the execution limits); it refuses without `--confirm-live` and makes no request,
  and it never reads the oracle or batches *cases*.

**`veylattice/repository.py` (Phase 4 additions)** — SQLite persistence foundations
(dumb primitives; no business policy): `SCHEMA_VERSION` (stamped via `PRAGMA
user_version`), `IncompatibleDatabaseError` and `verify_schema` (PRAGMA-based structural
verification — required columns + NOT NULL, primary key, UNIQUE constraints, foreign-key
definitions, `foreign_key_check`, and a supported `user_version`); `open_database` now
**verifies an existing DB before any schema write** and creates+stamps only a genuinely
**empty** one (`_database_is_empty` — no user tables/indexes/triggers/views, or a fresh
`:memory:`), rejecting an unversioned **foreign** DB before any write; it fails safely
(closes and raises) on a mismatched or foreign DB and never migrates or deletes it; `transaction(conn)` (commit-on-success / rollback-on-exception; deferred
SQLite locking); investigation-status constants
(`INVESTIGATION_{RUNNING,SUCCEEDED,FAILED,ABANDONED}`); row helpers `get_request_row`,
`set_request_state`, `insert_investigation`, `get_investigation`,
`running_investigations`, `current_run` (latest **succeeded** run — unambiguous); and
the **compare-and-set** primitives `finish_investigation_cas` (status transition only if
still in the expected status) and `compare_and_set_request_state` (state transition only
if still in the expected state).

**`veylattice/audit.py` (Phase 4)** — append-only audit. Event-type constants
(`EVENT_INVESTIGATION_{STARTED,SUCCEEDED,FAILED,ABANDONED}`,
`EVENT_DECISION_{APPROVED,REJECTED}`, `EVENT_ACTION_SIMULATED`), the `AuditEvent` row
type (`.detail_data()` parses the structured JSON), `record_event(...)` (insert-only;
structured app-controlled JSON detail, not model prose; does not commit) and
`read_events(request_id=None, run_id=None)` (ordered by append id). Nothing updates or
deletes an event.

**`veylattice/approvals.py` (Phase 4)** — human approval/rejection. Decision/action
row primitives for `decisions`/`simulated_actions`; `receipt_digest` (SHA-256 of the
receipt JSON) and `stored_receipt_digest` (reads it back from the success audit event);
`canonical_evidence` (rebuilds typed `FinanceEvidence`/`ItEvidence` by **replaying**
retrieval through a fresh `RetrievalLedger` against the authoritative snapshot —
independent of the receipt, so source fields are genuinely validated);
`verify_persisted_receipt` (binding of `request_id`/`run_id` to the persisted run +
independent digest recheck + authoritative `policies.verify_receipt` against canonical
evidence; the stored `verification_status` is never trusted, and proposed action must
equal the recomputed allowed outcome); `approve(...)` (atomic decision + canonical
simulated action + two audit events + `→RESOLVED`); `reject(...)` (decision + audit
event only, `→REJECTED`, **no action**); `_translate_db_error` (UNIQUE races →
`AlreadyDecidedError`, busy/locked → `ConcurrencyError`, unrelated integrity errors
re-raised); typed errors `InvalidDecisionState`, `StaleRunError`, `AlreadyDecidedError`,
`ReceiptVerificationError`, `ConcurrencyError`. The recorded action type is the
**deterministic allowed outcome** (trusted code), with a simulated payload and no
external effect; `ACTION_DESCRIPTIONS` are annotations only. Duplicate/concurrent
attempts are blocked by the `AWAITING_REVIEW`+current-run precondition and backstopped
by `UNIQUE(run_id)` on both tables.

**`veylattice/service.py` (Phase 4)** — `InvestigationService`, the sole entry the UI
(Phase 5) will call. Holds the connection, the repository (snapshot) and an injected
`Investigator`. On construction: `verify_schema`, idempotent `seed_requests`, and
`recover()` (any `running` investigation → `abandoned`, its request → `FAILED`).
`LEGAL_TRANSITIONS`/`is_legal_transition` encode the state machine
(`NEW→INVESTIGATING`; `INVESTIGATING→AWAITING_REVIEW|FAILED`;
`AWAITING_REVIEW→RESOLVED|REJECTED`; `FAILED→INVESTIGATING` retry; `RESOLVED`/`REJECTED`
terminal). `start_investigation(request_id)` opens the run atomically (state guard +
one-at-a-time guard), runs the model loop with **no DB lock held**, and finalises the
honest outcome with **compare-and-set** (success → `AWAITING_REVIEW` + the verified
receipt JSON + an independent receipt digest in the success audit event; any failure,
including an unexpected investigator exception, → `FAILED` with only a bounded safe
reason). A run reclaimed before finalisation raises `StaleFinalisationError` and is
never resurrected. `recover()` is **lease-based** (`RECOVERY_LEASE_SECONDS`): only runs
older than the lease are reclaimed, preserving genuinely active ones.  Read accessors:
`request_state`, `get_receipt` (original stored receipt), `final_receipt` (decision-aware
projection — reflects `RESOLVED`/`REJECTED` + audit event ids without mutating the
stored receipt), `audit_trail`, `decision_for`. `approve`/`reject` delegate to
`approvals`. Errors: `ServiceError`, `InvalidStateTransition`,
`InvestigationInProgressError`, `StaleFinalisationError`.

**`veylattice/ui.py` (Phase 5)** — the Streamlit interface; `app.py` delegates to
`ui.main`. It depends **only** on `InvestigationService` for all state, receipts, audit
and decisions, plus `repository.collect_case_evidence` for read-only display of scoped
typed records and `policies`/`approvals.canonical_evidence` inside the deterministic
`SampleInvestigator`. Key pieces:
- `main()` — `set_page_config` (wide), the controlled dual-theme presentation system,
  cached `AppContext`, compact native sidebar navigation and three-view dispatch. Static
  brand/KPI/table/empty-state HTML is escaped; state changes remain native widgets.
- `AppContext` + `_build_context(mode, model, db_path, has_key)` (an `@st.cache_resource`
  keyed by those args, so one service/connection per process) — opens the runtime DB for
  cross-thread Streamlit use (`_open_runtime_connection`: `open_database` verifies/inits
  the file safely, then it is reopened with `check_same_thread=False`; access is also
  lock-serialised) and selects the investigator by mode: `SampleInvestigator` (sample),
  `Investigator` + `build_live_transport` (live **with** a key), or `_DisabledInvestigator`
  (replay, or live without a key — the UI disables the control, so it is never called).
- `SampleInvestigator` — builds a genuine authoritative receipt via
  `policies.build_receipt` with illustrative-only summary/draft and an empty trace;
  surfaced as "Synthetic sample", never as live model output.
- Views: `_render_requests` (+ `_render_case_workspace`), `_render_audit`,
  `_render_evaluation`; receipt rendering `_render_receipt` → Overview/Evidence/Execution;
  lifecycle (`_render_investigate_controls`/`_render_live_investigate`/`_run_investigation`)
  and decisions (`_render_review_controls`/`_decide`/`_render_decision_summary`). All
  state-changing actions are button-gated and lock-serialised (rerun/duplicate-safe).

Interaction: UI (Phase 5) → `InvestigationService` → `Investigator`/`ToolSession` →
repository (scoped reads) and policies (pure); human decisions → `approvals` →
`policies.verify_receipt` + atomic persistence. The model reaches data only through the
five tools via `ToolSession`, never through `FixtureRepository` directly, and the
`FixtureRepository` doubles as the authoritative snapshot for receipt building and for
approval-time re-verification. The agent never receives the DB connection, credentials
or the oracle.

## 5. Important implementation decisions
- **Trusted structured case inputs vs untrusted text.** `BusinessRequest.request_text`
  is untrusted; `finance_inputs`/`it_inputs` + `allowed_references` are trusted
  metadata. The policy engine reads only structured inputs + retrieved evidence —
  never `request_text` — so prompt injection cannot change an outcome (tested on FIN-004).
- **Integer minor units for money**; currency compared separately. No floats for money.
- **pass / fail / blocked** check semantics. PO-dependent finance checks are *blocked*
  (not passed) when the PO is absent; IT role/approval/licence are *blocked* when the
  subject is unknown. **Blocked is never counted as pass.**
- **Negative-lookup handling** via `EvidenceStatus`: `retrieved` / `absent` (looked up,
  none) / `no_reference` (no reference supplied) / `not_requested` (reserved for the
  Phase 3 ledger).
- **Outcome precedence.** Finance: duplicate > missing/inactive/inconsistent supplier
  or PO or **currency** or unknown-critical > amount mismatch > ready. IT:
  identity/software/role problem or unknown-critical > missing approval > no licence >
  fulfil. (Currency mismatch *escalates*; only amount mismatch *clarifies*.)
- **Strict validation.** `frozen`+`extra="forbid"` alone does not stop lax coercion,
  so money, counts, boolean flags and identifiers use `strict=True`; enum parsing and
  list→tuple conversion stay lax so JSON still loads.
- **Manager-approval integrity.** An approval counts only if it is for *this* employee
  and software **and** `approved_by == employee.manager_id`. A missing `manager_id` is
  unknown critical evidence → the check is **BLOCKED** and the outcome escalates
  (`escalate_policy_exception`), not `request_manager_approval`.
- **Evidence identity & authoritative verification.** Evidence whose record IDs do not
  match the case inputs is rejected (`EvidenceIntegrityError`) before evaluation.
  Receipt verification re-derives the canonical result from trusted context; a stored
  `verified` status is never trusted on its own.
- **Version tracking / snapshot provenance.** Receipts store `fixture_version` and
  `policy_content_hash` (content hashes) plus the semantic `policy_version` ("1.0.0").
  These are bound to the **one snapshot** (the `FixtureRepository`) that supplied the
  evaluation — hashes are computed from the exact loaded bytes and retained, never
  re-read from a path — so a receipt verifies only against a matching snapshot.
  **Receipt inputs are also bound to that snapshot** (`_bind_inputs_to_snapshot`): the
  supplied request and typed evidence must equal the snapshot's own scoped records by
  value, so stale/modified/foreign data cannot be stamped with (or verified under)
  another snapshot's provenance even when it yields the same outcome (Codex P1 #8
  residual).
- **Oracle isolation.** `expected_results.json` is loaded only by
  `evaluation.load_expected_results` and is never referenced by `repository`/`policies`/
  `models`. Do not wire it into any scoped read, tool, or the agent's prompt.

## 6. Canonical demonstration scenarios (eight)
Deterministic expected outcomes (also encoded in `data/expected_results.json`):

| ID | Expected outcome |
|----|------------------|
| FIN-001 | request_clarification (amount mismatch) |
| FIN-002 | escalate_duplicate (already paid) |
| FIN-003 | mark_ready_for_processing (all pass) |
| FIN-004 | escalate_finance_review (missing PO; injection ignored) |
| IT-001 | route_to_fulfilment (all pass) |
| IT-002 | request_licence_review (no seat) |
| IT-003 | escalate_policy_exception (role ineligible) |
| IT-004 | request_manager_approval (no approval) |

These are **deterministic policy** expectations verified by the offline test suite.
**Live AI evaluation (Phase 6)** separately measures model behaviour and must never
be conflated with policy tests. **Do not copy this oracle (or the expected outcomes)
into the agent's system prompt or runtime context.**

## 7. Known limitations and deferred work
- Implemented: domain models, fixtures, scoped repository, deterministic policy
  engines, Decision Receipt model + authoritative, snapshot-bound verification with
  retrieval-ledger validation and request/evidence snapshot binding, config helpers,
  SQLite schema (with composite FKs) + seeding, oracle loader, the five native tool
  schemas + typed validation + request-scoped dispatch + retrieval ledger (3A), the
  offline agent orchestration loop + provider-independent model interface +
  investigator prompt (3B), and the API-integration readiness — SDK/model
  compatibility verified offline, live-transport factory with SDK retries disabled,
  application-local `.env` reading, and the owner-triggered one-case live smoke-test
  command (3C), with the eight independent-review corrections applied (six resolved at
  the `050469f` re-review, two residual P2-1/P2-3 corrections awaiting verification).
  252 offline tests.
- **Authoritative `verify_receipt` is deterministic domain verification only.** It does
  NOT by itself prove a genuine agent run. The Phase 3B loop now additionally verifies
  the current-investigation retrieval ledger (from actual dispatch), rebuilds evidence
  from the observed ledger, recomputes and matches the final recommendation against
  observed execution, and builds the receipt only through the authoritative snapshot.
- **`AnthropicTransport` is now exercised offline** (fake client) and SDK/model
  compatibility is verified against `anthropic` 2.14.0 / `claude-haiku-5-5` (create
  kwargs, model id, `thinking` disabled config, retry disabling, error classification).
  What remains unverified is only the **real endpoint round-trip** (actual message/
  usage payloads from a paid call), pending the owner-authorised smoke test. The loop
  carries no silent live→offline fallback: provider/timeout/budget/malformed failures
  are explicit.
- **Independent review of Phase 2 is COMPLETE (PASS).** Codex independently reviewed
  `c2d1a58..95fe189`, confirmed all nine findings resolved at their intended
  boundaries (117 tests passed, Ruff + `git diff --check` clean, no material
  regressions), and Phase 2 is formally accepted.
- **Independent offline review of Phase 3: PASS (ACCEPTED) at `e540080`.** Codex
  reviewed `019057a..4c6537a` (FAIL; four P1, three P2, one P3); all eight were
  corrected across `050469f` and `e540080`. The final independent re-verification at
  `e540080` returned **PASS FOR LIVE VERIFICATION**: all eight findings independently
  resolved, **252 tests passed**, all eight canonical scenarios passed, all gates
  passed, no material regressions. The offline engineering review is accepted;
  **Phase 3 final acceptance remains pending live verification** (owner-authorised paid
  smoke test). See `docs/reviews/PHASE_3.md`. A further independent review is also
  planned for Phase 6 (see §10).
- **Phase 4 (approval and audit) is implemented** (not yet independently reviewed; not
  committed): persistence/state machine, investigation lifecycle + controlled retry,
  human approval/rejection, authoritative receipt re-verification before approval,
  permitted simulated-action recording, atomic decision+action+audit persistence,
  duplicate/concurrent prevention, append-only audit, restart recovery and fail-safe
  schema compatibility. 276 offline tests.
- Deferred: **executing** the owner-authorised one-case live smoke test
  (`uv run python -m veylattice.agent --case <ID> --confirm-live`, with purchased
  credits) and the live evaluation batch caps (8 cases, 10 attempts/case — these
  belong to the Phase 6 evaluation runner, not the per-case loop); independent Phase 5
  engineering review; live evaluation (Phase 6); release assets (Phase 7).
- **Production privacy — current posture and outstanding tasks (documentation only).**
  The prototype uses exclusively synthetic data, enforces request-scoped least-privilege
  tool access, and blocks unrestricted database/filesystem/shell/network access by the
  runtime model; application data is stored locally, but in **live** mode the authorised
  investigation context (request text + scoped retrieved records) is transmitted to
  Anthropic for inference. **Request scoping does not guarantee field-level
  confidentiality or sensitive-data redaction** — a scoped record is sent in full. The
  README "Production privacy considerations" section documents the current safeguards,
  this limitation, and the proposed production mitigations (field-level allowlisting and
  data minimisation; sensitive-data redaction and pseudonymisation; outbound data
  classification and a privacy gateway; authentication and RBAC; organisation-approved or
  locally hosted inference; encryption and data-retention policies). No privacy
  infrastructure is implemented now, and the frozen specification is unchanged. Outstanding
  tasks:
  - **Phase 6:** perform a focused outbound API payload privacy audit — verify that
    credentials, unrelated records and unnecessary sensitive fields are **not** transmitted
    to the inference provider; document the actual findings and limitations.
  - **Phase 7:** include the existing privacy safeguards, their limitations and the proposed
    production mitigations in the release documentation.
- **Phase 4 limitations / notes.** (1) `transaction()` uses deferred SQLite locking;
  duplicate/concurrent safety rests on the `AWAITING_REVIEW`+current-run precondition
  and the `UNIQUE(run_id)` constraints (expected races and busy/locked databases are
  translated to `AlreadyDecidedError`/`ConcurrencyError`), not on lock ordering
  (adequate for the single-user local app; a server would use a durable queue + row
  locking). (2) Finalisation is **compare-and-set** against the expected running status
  and request state, so a stale/abandoned run can never become successful
  (`StaleFinalisationError`). (3) Restart recovery is **lease-based**
  (`RECOVERY_LEASE_SECONDS` = 300s, > the 120s agent deadline): a running run younger
  than the lease is treated as genuinely active and preserved; an older one is reclaimed
  as `abandoned` and its request returned to retryable `FAILED`. This is the minimal
  cross-process ownership mechanism for the local app; a crashed run is therefore
  recovered only after the lease elapses, and a server would use durable leases/locks.
  (4) Approval-time typed evidence is reconstructed **canonically from the snapshot** by
  replaying retrieval through a fresh `RetrievalLedger` (`approvals.canonical_evidence`),
  independent of the receipt, so `verify_receipt` genuinely validates the receipt's
  evidence/source fields; the Phase 3 `Investigator`/`agent.py` did not need changing.
  (5) A SHA-256 receipt digest is persisted independently in the success audit event and
  re-checked before approval — **tamper evidence, not a security boundary** (an attacker
  able to rewrite the whole database could rewrite both; the authoritative domain
  re-verification is the real gate). (6) Schema compatibility is verified **before any
  write** via PRAGMAs (columns/NOT NULL/PK/UNIQUE/FK) plus an explicit `PRAGMA
  user_version` (`SCHEMA_VERSION` = 1; legacy version 0 accepted after full structural
  verification); incompatible databases are rejected and never modified — a pre-existing
  runtime DB from before this change (unversioned but structurally identical) is still
  accepted. Only a **genuinely empty** database (no user-created tables, indexes,
  triggers or views, ignoring only SQLite's reserved `sqlite_` objects via `GLOB
  'sqlite_*'` — or a fresh `:memory:`) is initialised in place; an unversioned
  **foreign** database that already holds unrelated schema objects is rejected before any
  write, its bytes preserved exactly (residual P1-3 correction). (7) The optional demo-DB
  reset (reopening a terminal request) is **not**
  implemented — out of the authorised Phase 4 scope; nothing silently deletes data.
- **Packaging limitation:** `data/` is at the repo root and resolved via repo-root
  discovery; it is not yet included as wheel package data (fine for editable dev/CI;
  revisit before any packaged distribution in Phase 7).
- No live model call has been made. SDK/model compatibility is verified offline; only
  the real paid round-trip is unverified until the owner runs the smoke test.

## 8. Phase 3 starting instructions
The next session must: inspect git state; read the authoritative docs (§2), this
file and `CHANGELOG.md`; inspect the implemented domain/repository/policy interfaces;
run the quality gates; then implement **only the explicitly authorised Phase 3**.

Constraints carried into Phase 3:
- Preserve the **exact five native tools** (`get_entity`, `get_related_records`,
  `get_policy`, `validate_request`, `submit_recommendation`) per `docs/ARCHITECTURE.md`.
- The model must use **dynamic tool selection** (`tool_choice=auto`), not a fixed
  sequence disguised as agentic behaviour.
- Maintain a **current-investigation retrieval ledger** distinguishing retrieved
  evidence, negative lookups and evidence never requested (`EvidenceStatus` supports this).
- **Do not use `collect_case_evidence`** as a shortcut to fabricate completed agent
  retrieval; evidence must come from actual tool calls.
- The final recommendation must be validated against **actually retrieved** evidence
  and the deterministic outcome; reject invalid references, contradictory claims and
  unsupported actions.
- Preserve all documented execution/token/cost/time limits (10 model attempts, 12 tool
  invocations, 1024 max_tokens/response, 120s deadline, 1 transient retry, budget preflight).
- **No silent live→offline fallback.** Fail explicitly on timeout/API error/bad final.

## 9. Runtime and environment
- Windows 11, Python 3.13 (via `py`; bare `python` not on PATH), uv 0.11.x,
  dependencies locked in `uv.lock`. Run everything via `uv run`.
- The **application API key must stay separate** from Claude Code subscription auth.
  Config reads `ANTHROPIC_API_KEY` from the environment/`.env` but it is unused until
  Phase 3. `.env` is git-ignored; `.env.example` is the template. Never read/print
  `.env` contents or commit secrets.
- **Paid API usage so far: one IT-001 live smoke test** (`claude-haiku-5-5`, estimated
  USD 0.001763); no other paid calls. The full Phase 6 live evaluation (8 cases) has
  **not** been run. Before any further paid inference: verify model id
  (`claude-haiku-5-5`) and SDK compatibility and confirm pricing with the owner.

## 10. Git workflow
- GitHub repository `Aarya1801/veylattice`; work on `main`, remote `origin`.
- At each phase boundary: review → run gates → update `CHANGELOG.md` → **owner-approved**
  commit → push → confirm CI. No unauthorised commits, pushes or scope changes; no
  history rewriting. Implement only the authorised phase and stop at the gate.
- Independent Codex review is planned for **Phase 6**; public release for **Phase 7**.
