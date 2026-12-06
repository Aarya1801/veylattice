# Development handover

Progress and continuity notes for the next Claude Code session. This is **not**
a specification or architecture document. The authoritative documents below take
precedence over anything written here; if this file ever conflicts with them,
follow them and correct this file.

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
    passed**. See `docs/reviews/PHASE_3.md`. **Phase 3 live verification was subsequently
    satisfied by a successful owner-authorised single-case live smoke** (see §3a below):
    IT-001, run `ca97fd242eff409491defafaed63d966`, `SUCCEEDED`, `route_to_fulfilment`,
    receipt **verified**, 5/5 checks, 3 model attempts / 7 tool invocations, 6.474 s, est.
    USD 0.001763. This is a **single-case smoke**, distinct from the **outstanding full
    eight-case live evaluation** (Phase 6 / 6B), which has not been run.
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
  `git diff --check` all clean. This was the offline readiness checkpoint; the
  owner-authorised single-case live smoke was **subsequently executed successfully** — see
  §3a (IT-001, run `ca97fd242eff409491defafaed63d966`, `route_to_fulfilment`, verified).
- **Live status:** the one-case smoke **has been run** (§3a), exercising the
  `AnthropicTransport` request/usage mapping and `thinking` disable against the real endpoint
  on `claude-haiku-5-5`. **Still outstanding:** the full **eight-case live evaluation** with
  its batch preflight/caps (8 cases, 10 attempts/case), which belongs to the Phase 6
  evaluation runner.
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
- **Phase 5 (UI) — INDEPENDENT REVIEW COMPLETE; CORRECTIONS APPLIED (not committed; pending
  owner acceptance).** Independent Codex review of `41f1df4..d266539` returned **FAIL** (2
  high, 5 medium, 1 low; 330 tests + browser verification in both themes). All eight findings
  were corrected under owner authorisation (see §3b and `docs/reviews/PHASE_5.md`): **H1**
  one authoritative credential resolver (env-over-`.env` precedence) used for both
  availability and transport; **H2** immutable per-run provenance in the append-only started
  audit event (no schema change), rendered by the run's own mode; **M1** live re-verification
  before showing "Verified" (reusing the approval mechanism; approval unchanged); **M2**
  run-level audit filtering + safe, exception-safe, approved-content-only execution trace
  summaries (2nd corrective round; see §3b); **M3** `SampleInvestigator` moved to
  `veylattice/sampling.py` + narrow service read accessors; **M4** untrusted prose and **all
  identifier/record sinks** rendered inert (`st.text` + `_safe_inline`/`_safe_id`; 2nd
  corrective round); **M5** dark default (owner-approved deviation, below); **L1**
  pinned-Streamlit CSS compatibility risk documented. `uv run pytest` = **357 passed**; Ruff
  lint/format clean; no live/paid call, schema migration, commit or frozen-doc change. **The
  owner-accepted visual baseline
  refinement below is unchanged** and preserves every Phase 5 interaction and backend boundary:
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

### 3a. Live-execution record (factual correction, 2 Dec 2026)
Earlier notes in this file (and in `CHANGELOG.md`) stated that no live/paid API call had been
made. **That is corrected:** a successful **single-case live smoke** was performed during
Phase 3. Recorded facts (owner-supplied):

| Field | Value |
|---|---|
| Case | IT-001 |
| Run ID | `ca97fd242eff409491defafaed63d966` |
| Model | `claude-haiku-5-5` |
| Status | `SUCCEEDED` |
| Model attempts | 3 |
| Tool invocations | 7 |
| Evidence checks | 5/5 passed |
| Receipt | verified |
| Outcome | `route_to_fulfilment` |
| Elapsed | 6.474 s |
| Estimated cost | USD 0.001763 |

**Scope of this fact:** it establishes that the v1.1 live path worked once, end-to-end, with
a verified receipt. It is **not** the full live evaluation. The **outstanding** work is the
Phase 6 / 6B **eight-case live evaluation** (isolated DB, per-run budgets, measured metrics),
which has not been run. Per the master plan §2, the IT-001 smoke must **not** be treated as a
v1.2 privacy/performance evaluation, and (owner, this round) the v1.2 privacy gateway must
**preserve the semantic correctness** of such investigations — the outcome and receipt
verification — even though outbound payloads will intentionally change; v1.2 re-proves IT-001
under the gateway rather than relying on this historical result.

### 3b. Phase 5 independent-review corrections (2 Dec 2026)
Independent Codex review of `41f1df4..d266539` returned **FAIL** (2 high, 5 medium, 1 low).
All eight findings corrected under owner authorisation; full detail in
`docs/reviews/PHASE_5.md`. Summary of dispositions and changed files:

| Finding | Disposition | Key changed files |
|---|---|---|
| H1 credential resolution | RESOLVED — one `config.resolve_api_key` (env > `.env`) for both availability + transport | `config.py`, `ui.py`, tests |
| H2 run provenance | RESOLVED — immutable mode in the append-only started audit event (no schema change); rendered by run mode; legacy → `unknown` | `service.py`, `ui.py`, tests |
| M1 receipt verification | RESOLVED — `verify_current_receipt` re-verifies before "Verified" (reuses approval mechanism; approval unchanged) | `service.py`, `ui.py`, tests |
| M2 safe/exception-safe traces | RESOLVED (2nd corrective round) — run-level audit filter + argument/result summaries built **only from the dispatched result's approved content** (never raw args): raw identifiers omitted, error codes → fixed descriptions (no raw message echo), submit shows canonical enums only; helpers **total/exception-safe** (fixes the `findings: 7` TypeError); unrecognised tool name sanitised at `SafeToolEvent`; reopened runs "unavailable (not retained)"; no persistence change; `invalid_arguments`/retry preserved | `agent.py`, `ui.py`, tests |
| M3 service boundary | RESOLVED — `SampleInvestigator` → `sampling.py`; narrow service read accessors; UI off repository/policies | `sampling.py` (new), `service.py`, `ui.py`, tests |
| M4 untrusted identifiers | RESOLVED (2nd corrective round) — untrusted identifiers no longer in Markdown backtick code spans; one `_safe_inline`/`_safe_id` neutraliser (HTML-escape + **entity-encode** Markdown chars, no backslash artefacts) applied across **all** sinks (record panels, queue, case card, evidence table, recommendation summary, check cells, key details, run/fixture/policy/model ids, audit summary, `_chip`); prose stays literal `st.text`; `_escape_md` removed | `ui.py`, tests |
| M5 theme default | RESOLVED — dark default (**owner-approved deviation from frozen v1.1**, §3c); native light retained | `.streamlit/config.toml` (comment), tests |
| L1 CSS compatibility | DOCUMENTED — pinned-Streamlit selector risk noted; no redesign | `ui.py`, tests |

**Guarantees preserved:** the 330 pre-existing tests still pass unchanged in intent; targeted
regression tests added per finding (`tests/test_phase5_review.py`, plus an extended
`tests/test_agent.py` with M2 adversarial reproductions); `uv run pytest` = **357 passed**;
Ruff lint/format clean. **No schema migration** (H2 uses the append-only audit detail;
`SCHEMA_VERSION` stays 1 and existing DBs open unchanged — a dedicated test asserts this) and
**no per-tool-trace persistence change** (M2 renders in-session genuine activity; reopened runs
are labelled unavailable). Receipt verification and approval were **not** weakened (M1 is
display-only; approval still re-verifies independently). No live/paid call, no credential
inspection, no commit/push, no frozen v1.1 document modified. **Pending owner acceptance** (and
the owner's own browser re-check in both themes).

**M2 & M4 second corrective round (2026-12-03).** A follow-up independent review reproduced two
residual defects and passed the other six findings.
- **M2** — the prior pass built trace summaries from the **raw** model arguments, which leaked
  sensitive text (raw record identifiers, raw error messages) and raised a `TypeError` on a
  malformed `submit_recommendation` with `findings: 7` (`len(7)`). Fixed: `_trace_args`/
  `_trace_detail` now read **only** a successfully dispatched `ToolResult`'s approved content —
  raw identifiers omitted, error codes mapped to fixed descriptions (no raw message), submit
  shows canonical enums only; both helpers are total/exception-safe; the unrecognised tool name
  is sanitised at `SafeToolEvent`. `invalid_arguments` + model retry preserved. No persistence
  change.
- **M4** — the prior pass still interpolated untrusted **identifiers** into Markdown backtick
  code spans (and used HTML-only `_escape` on other untrusted values). Fixed with one
  `_safe_inline`/`_safe_id` neutraliser (HTML-escape + numeric-entity-encode Markdown chars; no
  backslash artefacts) applied across **all** rendering sinks after a codebase-wide sweep; the
  backslash-based `_escape_md` was removed.
Both reproduced before→after in regression tests; see `docs/reviews/PHASE_5.md` (M2, M4).

### 3c. Owner-approved deviation from frozen v1.1 — dark default theme
The frozen `docs/SPECIFICATION.md` specifies a **light default** ("Light default, canvas
#FAFAF9…"). The owner has **explicitly approved dark as the default theme** for the released
Phase 5 UI, with the native user-selectable **light** theme retained (`.streamlit/config.toml`
defines both `[theme.dark]` and `[theme.light]`; `base = "dark"`). This is a **narrow,
recorded deviation**: the frozen specification is **not** modified, and the accepted theme
design is not reversed. Recorded here and in `docs/reviews/PHASE_5.md` (M5) per owner
instruction.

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

Phase 3C API-integration readiness (same module; the single-case live smoke has since been
run successfully — see §3a):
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
  **Phase 3 live verification was then satisfied by a successful owner-authorised single-case
  live smoke** (IT-001, `route_to_fulfilment`, verified — §3a). See `docs/reviews/PHASE_3.md`.
  The full eight-case live evaluation remains outstanding (Phase 6). A further independent
  review is also planned for Phase 6 (see §10).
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
- **One live model call has been made:** the successful single-case IT-001 smoke (§3a),
  which exercised the real paid round-trip on `claude-haiku-5-5`. SDK/model compatibility is
  therefore verified both offline and by that one live run. The full eight-case live
  evaluation (Phase 6) is still outstanding.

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
- **One paid API call has been made:** the owner-authorised single-case IT-001 live smoke
  (§3a, est. USD 0.001763). No other paid inference has occurred; the full eight-case live
  evaluation is still pending owner authorisation. Before any further paid inference: confirm
  the exact case list, model id (`claude-haiku-5-5`), budget caps and pricing with the owner.

## 10. Git workflow
- Private GitHub repo `Aarya1801/veylattice`; work on `main`, remote `origin`.
- At each phase boundary: review → run gates → update `CHANGELOG.md` → **owner-approved**
  commit → push → confirm CI. No unauthorised commits, pushes or scope changes; no
  history rewriting. Implement only the authorised phase and stop at the gate.
- Independent Codex review is planned for **Phase 6**; public release for **Phase 7**.

## 11. v1.2 extension — proposal recorded, reconciliation complete (documentation only)
On 2 Dec 2026 the owner requested the **proactive-discovery + outbound-privacy**
extension. The consolidated proposal is `docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md`
(moved from the repo root into `docs/` on 2 Dec 2026 per owner decision 6; it was
untracked, so a plain file move). It is an **additive extension to frozen v1.1, not a
replacement**, and carries its own review gates (Phase 5.5A–F, 6A–C, 7). **No v1.2 runtime
code, migration, commit, push, branch switch or paid call has been made.** Frozen v1.1 docs
are unchanged. The direction is approved; individual changes still require the existing
gates.

**Status:** Section 0 first task (reconcile + worksheet) accepted by the owner. A v1.2
specification package under `docs/v1.2/` has been **independently reviewed** (Codex design
review); the owner **accepts its ten architectural findings and proposed contracts**, now
resolved in the docs (§11.10). **As of 4 Dec 2026 the owner has confirmed green CI on
`f9d9b65` and accepted and frozen the reconciled specifications: checkpoint 5.5A is ACCEPTED
and the `docs/v1.2/*` package and master plan are ACCEPTED/FROZEN (§11.11).** The frozen
contracts (ARCHITECTURE §7) are transcribed to runtime code checkpoint by checkpoint.
**Checkpoint 5.5B (synthetic dataset + local discovery engine) is ACCEPTED on branch
`feat/proactive-discovery-v1.2`.** The independent re-review returned **PASS** after all four
findings from the first review (finding identity/scan-binding enforcement, dataset-hash
recomputation, structural DB verification, and the inactive-supplier truth cohort) were
resolved; the owner accepts the scan-correctness + manifest-independence gate (offline only;
discovery disabled by default; 401 tests green, Ruff + format clean). New:
`veylattice/discovery/{__init__,generator,detectors,findings,scan_store}.py`, the **pinned**
`data/synthetic/{dataset,manifest}.json` artifacts, and three `tests/test_discovery_*.py`
suites; `veylattice/config.py` gained the default-off `discovery_enabled` flag + discovery-DB
path. No v1.1 fixtures/oracle/policy/docs changed; no DB migration.

**Checkpoint 5.5C (outbound privacy boundary) is ACCEPTED on `feat/proactive-discovery-v1.2`
(6 Dec 2026).** The independent review first returned FAIL (four findings); after the fixes the
independent re-review returned **PASS** and the owner accepted the checkpoint. Final local gates:
Ruff + format clean, **552 passed** (357 core + 44 discovery + 151 privacy). Verified offline
with a fake SDK client only — no paid call; a live re-proof under the gate is Phase 6 work.
Delivered in owner-authorised sub-slices:
- **5.5C.1 — approved-fact projections + in-memory typed aliases.** New
  `veylattice/privacy/{__init__,aliasing,projections}.py` (positive-allowlist projections;
  random ≥128-bit run-scoped typed `AliasMap`); `tests/test_privacy_{aliasing,projections}.py`
  (**27 passed**). Pure primitives, not yet wired into `agent.py`/`tools.py`.
- **5.5C.2 — inbound alias translator + receipt alias guard.** `tools.py` `ToolSession(alias_map)`
  resolves `get_entity.record_id`/`submit_recommendation.request_id`/`findings[*].evidence_refs`
  before dispatch (unknown/wrong-kind → `scope_denied`); `agent.py` `Investigator(alias_map_factory)`
  rejects known alias tokens in persisted `summary`/`communication_draft` (→ VERIFICATION_FAILED);
  new `veylattice/privacy/receipt.py`; `tests/test_privacy_inbound.py`. Both gated on an active
  alias map → byte-identical to v1.1 when none bound. Focused run **174 passed** (new +
  `test_tools`/`test_agent` regression); Ruff + format clean. Full suite not yet re-run.
- **5.5C.3 — outbound projection wiring + last-outbound gate.** New
  `veylattice/privacy/outbound_gate.py` (`OutboundGate` + `PrivacyGateError`/`privacy_blocked`).
  `agent.py`: live first turn built from `project_case` (`_projected_user_message`); every
  dispatched `ToolResult` projected via `project_tool_result` before it enters the transcript
  (un-projectable → fail closed); gate enforced inside `AnthropicTransport.create_message` at the
  final SDK body (`thinking` incl.), required at transport construction; provider responses
  digest-registered; new `FailureReason.PRIVACY_BLOCKED`; `live_privacy_wiring(transport)` shares
  the transport's own gate + `AliasMap` factory with the investigator. `ui.py` live branch +
  `run_live_smoke` use it. `tests/test_privacy_outbound.py` (**13 passed**): fake-SDK IT-001 run
  reaches `route_to_fulfilment` + VERIFIED receipt under the gate, canary-absence of canonical
  ids/identities/request text, fail-closed paths, gate origin checks. Gated on the live
  transport's gate → offline/sample/replay byte-identical to v1.1. Ruff + format clean.
- **5.5C.4 — trace envelope + live-path privacy matrix.** New `veylattice/privacy/trace.py`
  (frozen §4.8 fields; private capture vs separate `redacted_non_exact` export; fail-closed
  sanitisation). `agent.py`: defaulted in-memory `InvestigationResult.privacy_trace` for gated
  live runs only (none for offline/sample/replay or `privacy_blocked`); `AliasMap.canonical_values()`.
  `tests/test_privacy_trace.py` + `tests/test_privacy_live_matrix.py`: all eight cases reach the
  oracle outcome with VERIFIED receipts through gated approved facts, canaries absent from bodies
  and traces, every live composition path gated regardless of `discovery_enabled`, no unfiltered
  fallback, offline/sample/replay unchanged. No replay loader, no trace persistence/export to disk.
- **Independent 5.5C review: FAIL (4 findings) → fixed, pending re-review.** Findings: (1) HIGH
  live entrypoints could run without an engaged gate (`run_live_smoke` with a gateless transport
  sent FIN-004's canonical id + injection; an unengaged gate passed everything); (2) HIGH the gate
  ignored most kwargs (`thinking`, extra message fields); (3) HIGH trace exports deep-copied
  arbitrary fields and dropped the canonical-id checks; (4) MEDIUM successful-result projections
  did not reject unknown fields. Fixes: unengaged gate blocks everything; `Investigator` always
  adopts a live transport's gate; live entrypoints `require_gate=True`; strict validation of all
  eight kwargs incl. nested tool schemas; allowlist-rebuilt, re-validated trace captures/exports
  with required `forbidden_values` + canonical-id-shape check; exact-field projections. Each
  finding has a reproducing regression test; nine Phase-3 transport tests now engage the gate and
  the gateless `run_live_smoke` test was replaced by a fail-closed test (see CHANGELOG).
- **Re-review: PASS — 5.5C accepted.** All four findings confirmed resolved. README updated
  (feature-branch status, accepted privacy capabilities, 552 tests); `AGENTS.md` gained the
  mandatory Public Repository Safety section (referenced from `CLAUDE.md`).
- **Next (at the time):** 5.5D investigation bridge — since authorised and implemented (§11.12).

**Checkpoint 5.5D (discovery-to-investigation integration) is ACCEPTED (6 Dec 2026): the
independent review returned FAIL (3 findings), all three were fixed, and the re-review
returned PASS (§11.12).** 5.5E–5.5F remain
unimplemented. See §11.6–§11.8 for the owner decisions, document index and
roadmap; §11.9 for the design-review decisions; **§11.10 for the design-review acceptance and
the updated baseline; §11.11 for CI confirmation, the 5.5A freeze and the extension branch.**

### 11.1 Baseline verification (local, 2 Dec 2026)
- `HEAD` = `origin/main` = `d266539560485f2ed448d0cbe2d24aab89c90c4b` (matches the plan's
  baseline). Tracked tree clean; only untracked items are `New folder/` and the plan
  file. Stash `stash@{0}` = `9f59ac29b93ac1da5b4d35824878e1de68670c7e`
  (`codex-phase5-typography-wip (unaccepted)`) preserved; `.env` and runtime DB untouched
  (not inspected).
- Offline gates re-run and **independently confirmed**: `uv run ruff check .` clean,
  `uv run ruff format --check .` clean (38 files), **`uv run pytest` = 330 passed**
  (26.65s). This matches the reported anchor.
- **Remote CI: UNVERIFIED** from this environment (`gh` not installed; no unauthenticated
  GitHub call made). Do not infer green CI from the successful push. **Decision needed.**
- **Phase 5 independent engineering review: OUTSTANDING.** `docs/reviews/` contains only
  `PHASE_2.md`, `PHASE_3.md`, `PHASE_4.md`. Per plan Section 0 this review **must be
  completed before any Phase 5.5 extension work** — a hard gate.

### 11.2 Compatibility worksheet (plan Section 14) — code-verified
Each row marked **OK** (compatible) / **NARROW** (needs a small reviewed change) /
**BLOCK** (blocker / explicit decision required).

| Area | Finding (actual code) | Mark |
|---|---|---|
| Baseline & review | HEAD=origin/main=`d266539`, clean tree, stash/untracked/.env preserved, 330 tests + Ruff/format clean locally. Phase 5 independent review missing; remote CI unverified here. | **BLOCK** (Phase 5 review; CI) |
| Models, fixtures & source repo | `FixtureRepository.get_request` serves only the 8 immutable fixture IDs; `authoritative_scope` derives minimal scope; `.fixture_version`/`.catalogue.content_hash` bind the single authoritative `policies.Snapshot`. A 10k generated dataset needs a **separate id namespace + a new isolated versioned repo** implementing the `Snapshot` protocol — the static lookup cannot serve arbitrary cases. Honestly expressible detectors: duplicate (supplier+invoice fingerprint), amount≠PO, missing approval, licence-seat shortage. | **NARROW** |
| Policy evaluator | Exactly 4 finance + 4 IT outcomes, each tied to deterministic checks (`data/policies.json`). Finance amount check is **exact equality (integer minor units), not a tolerance threshold** — the plan's "actual policy threshold" for a discrepancy detector **does not exist**; a discrepancy maps to existing `request_clarification` (amount mismatch) / `escalate_finance_review` (missing PO). Duplicate→`escalate_duplicate`; licence shortage→`request_licence_review`. **Unusual-spend and underused-licence signals have no matching outcome → leads only.** | **BLOCK** (confirm no invented threshold) |
| Investigation entrypoint & service | **No request-creation entrypoint exists.** Requests enter only via `repository.seed_requests` from fixtures; `service.start_investigation` requires a pre-seeded row and enforces the state machine + one-at-a-time guard + receipt verification. The finding→request bridge needs a **new narrow idempotent create-case entrypoint** on `InvestigationService` that binds an immutable generated case to its snapshot without bypassing those guards. Largest single integration item. | **NARROW** (new seam; approve contract) |
| Agent & tool dispatcher | First user turn + trusted identifiers built in `Investigator.investigate`; model-facing tool results originate as `ToolResult.content` from `ToolSession.dispatch`; observed `RetrievalLedger`; limits are constants (10/12/1024/120s/1 retry/16k). Projections interpose at tool-result content + first user turn without changing budgets or dynamic tool selection. | **OK** |
| Model transport | Single outbound assembly point `AnthropicTransport.send` → `messages.create(system=, tools=, messages=)`; `ModelRequest` carries system/tools/messages; transport is already injectable (offline fake). The **last-outbound gate** can wrap the transport and validate the complete serialized payload; a fake transport can capture real bytes. | **OK** |
| Evidence & receipts | `policies.build_receipt`/`verify_receipt` are authoritative and snapshot-bound (`_bind_inputs_to_snapshot`, retained content hashes). Opaque aliases must map **locally only**; the dispatcher resolves aliases→canonical before authoritative reads; recomputation stays on canonical records. If projection references must appear **inside** the receipt, that is a **v1.2 receipt amendment → stop and approve** (recommend avoiding). | **NARROW** (keep receipt authority; approve any amendment) |
| Persistence & audit | Fixed 5-table schema with composite FKs + `UNIQUE(run_id)`; `open_database` rejects foreign/unversioned DBs (`SCHEMA_VERSION`=1, `verify_schema`). Prefer a **separate extension DB / additive tables** for scans+findings; cross-DB writes must not break approval atomicity → idempotent durable mapping. Any migration needs explicit design + legacy/foreign-rejection tests + backup. | **NARROW** (additive, isolated) |
| UI | `ui.main` depends only on `InvestigationService`; three-view dispatch; dual-theme tokens; escaped static HTML. A single **Discovery view** can be added on existing patterns without touching Requests/Receipt/Audit/Evaluation. | **OK** |
| Evaluation & replay | Oracle isolated (`evaluation.load_expected_results` only; never wired into reads/prompt); 8-case oracle intact. Discovery eval needs an **independent truth manifest** separate from the fixture bundle. **Replay is NOT implemented**: `data/replays/` is empty, `ToolCallTrace` is in-memory only, replay mode falls to `_DisabledInvestigator` — no on-disk trace format/loader exists yet (a gap, not a regression). | **NARROW** (new manifest; design replay format only if in scope) |
| Security & release | Synthetic-only; request-scoping **does not** guarantee field-level confidentiality (already documented in README "Production privacy considerations" + §7). `.env` gitignored, key never logged/stored. Provider data-handling unverified. The v1.2 positive allowlist + outbound gate is the core new safeguard; residual risk (local approved facts can still reveal patterns) must be stated. | **OK** (posture); gate is the new work |

### 11.3 Proposed changed files by checkpoint (new unless marked *existing*)
- **5.5A (design reconciliation):** docs only — this section; optional move of the plan to
  `docs/`. No code.
- **5.5B (dataset + scanner):** new `veylattice/discovery/{generator,detectors,findings}.py`;
  new `data/synthetic/` (seeded dataset + independent manifest, separate namespace); new
  `tests/test_discovery.py`. No existing-file change.
- **5.5C (privacy projection + outbound gate):** new
  `veylattice/privacy/{projections,aliasing,outbound_gate}.py`; new `tests/test_privacy.py`.
  *Existing:* `veylattice/agent.py` (wrap transport with the gate; interpose projection on
  tool-result content + first user turn), `veylattice/tools.py` (projection hook) — narrow,
  versioned, reviewed.
- **5.5D (investigation bridge):** new `veylattice/discovery/bridge.py` + an isolated
  versioned snapshot repo for generated cases; new discovery/scan persistence (separate DB
  or additive tables). *Existing:* `veylattice/service.py` (new idempotent create-case
  entrypoint), `veylattice/repository.py` (additive storage).
- **5.5E (UI):** *existing:* `veylattice/ui.py` (new Discovery view + nav entry),
  `tests/test_ui.py`.
- **5.5F (independent acceptance):** docs, `CHANGELOG.md`, `docs/reviews/PHASE_5_5.md`.

**Unavoidable existing-file changes needing approval:** `agent.py`, `tools.py`,
`service.py`, `repository.py`, `ui.py` — all narrow. **Contracts needing approval:**
(a) discovery scan/finding schema; (b) new create-case service entrypoint; (c) per-tool/
entity outbound projection contract; (d) any receipt-reference amendment (avoid if
possible).

### 11.4 Complexity, minimum vertical slice, deferrable
- **Complexity:** large overall (touches 5 existing modules + several new packages + a
  privacy gate + a second persistence store); medium per checkpoint.
- **Minimum vertical slice (chosen — owner decision, §11.9):** the finance **invoice
  amount-discrepancy** detector (exact-equality inequality → `request_clarification`) over a
  seeded synthetic dataset → one finding → one privacy-projected investigation through the
  **existing** service/approval/audit path → Discovery view with real counts. One statistical
  spend-outlier detector stays a *lead*.
- **Deferrable:** additional statistical detectors; IT underused-licence; AIOps telemetry
  (v1.3, Section 12); 50k benchmark; multi-seed tuning; on-disk replay format unless
  required.

### 11.5 Blockers / decisions required before Phase 5.5B
1. **Finish the Phase 5 independent engineering review** (hard Section 0 gate). — Review
   **done**; corrections applied and pending owner acceptance (§3b, `docs/reviews/PHASE_5.md`).
2. **Approve the new create-case service entrypoint** (no request-creation seam exists today).
3. **Confirm detector↔outcome mapping uses existing equality-based outcomes**, not an
   invented numeric tolerance (finance policy has no magnitude threshold).
4. **Decide replay scope** — design an on-disk trace format only if v1.2 replay is wanted;
   otherwise keep sample/live only.
5. **Resolve remote CI verification** (unverifiable from this environment).
6. **Decide whether to move the plan** to `docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md`.

**Recommendation:** the extension is materially larger than one phase. Per plan Section 14,
either finish the v1.1 release first (Phase 5 review → Phase 6/7), or proceed on an isolated
`feat/proactive-discovery-v1.2` branch with the extension **disabled by default** and
committed slice-by-slice — without compromising any accepted v1.1 guarantee. Awaiting owner
decision; no implementation until the reconciled design is approved.

### 11.6 Owner decisions (recorded 2 Dec 2026)
1. **Independent Phase 5 acceptance AND actual green remote CI are mandatory** before any
   extension development.
2. Approve designing a **narrow, idempotent `create_case` service entrypoint**; preserve
   all existing lifecycle, snapshot, receipt, approval and audit guarantees.
3. Use **actual existing policy semantics, including exact amount equality**. Do not invent
   tolerances or unsupported outcomes. Unsupported discoveries stay **investigative leads**.
4. Retain **genuine replay** in Phase 6, including selected generated cases. Define a
   **versioned, privacy-safe trace format**. Do not fabricate model activity.
5. Owner verifies remote CI manually. **No credential access; no permission bypass.**
6. Move the master plan into `docs/` if not already there — **done** (now
   `docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md`).
7. Develop v1.2 on **`feat/proactive-discovery-v1.2`** from the independently accepted
   Phase 5 baseline. Keep `main` stable and the extension **disabled by default** until
   acceptance.

### 11.7 v1.2 document index and roadmap
PROPOSED v1.2 specification package (documentation only; additive to frozen v1.1; marked
PROPOSED until owner approval **and** independent design review):
- `docs/v1.2/SPECIFICATION.md` — extension product scope, user stories, finding contract,
  supported-vs-lead rule, data boundary, in/out of scope, honesty constraints.
- `docs/v1.2/ARCHITECTURE.md` — seams, new/changed components, and the **resolved worksheet
  decisions** (namespace + versioned snapshots; local authority vs projections; alias
  resolution + receipt; safe dynamic case creation; dedup + concurrency; DB isolation with
  **no v1.1 migration**; detector feasibility + ground truth; replay + sanitisation;
  feature flag + legacy compat).
- `docs/v1.2/DEVELOPMENT_PLAN.md` — checkpoints **5.5A–F, 6A–C, 7**, each with objectives/
  prerequisites, exact new/existing files, interfaces/contracts, implementation sequence,
  non-goals, tests (unit/integration/regression), measurable acceptance criteria, security/
  privacy requirements, failure/rollback, and owner/independent-review gates.
- `docs/v1.2/PRIVACY.md` — threat model, positive allowlist, aliasing, receipt correctness,
  last-outbound gate, injection/FIN-004 compatibility, trace sanitisation, canary audit,
  current-vs-production posture.
- `docs/v1.2/EVALUATION.md` — offline discovery metrics (6A), live agent + privacy eval
  (6B), genuine replay + dashboard (6C), continuous regression/privacy gates, reporting
  discipline.

Checkpoint roadmap (gated, no dates): 5.5A design freeze → 5.5B dataset+scanner →
5.5C privacy projection+gate → 5.5D bridge → 5.5E Discovery UI → 5.5F independent review +
acceptance → 6A offline benchmarking → 6B live eval (authorised/paid) → 6C genuine replay +
dashboard → 7 release. **Vertical slice = one detector path across 5.5A–F**; coverage
expands only after it works. Infrastructure-telemetry AIOps stays a **separate future
extension** (plan §12).

### 11.8 Remaining decisions and next authorised task
*(Several items below were resolved by owner decisions in §11.9 — slice detector, DB
isolation and gate scope. The two hard prerequisites and the package approval remain.)*

**Remaining decisions for the owner (before 5.5A implementation):**
- Approve the PROPOSED `docs/v1.2/*` package (flip from PROPOSED to accepted), **and**
  commission the **independent design review** of it.
- Confirm the **vertical-slice detector**: finance **duplicate-invoice** (→ `escalate_duplicate`)
  or **amount-discrepancy** (→ `request_clarification`). (Recommendation: start with whichever
  is simplest to ground-truth; both map to existing outcomes.)
- Confirm the **DB-isolation choice**: separate discovery DB (recommended; no v1.1 migration)
  vs additive tables in the v1.1 DB (would touch `verify_schema`/`SCHEMA_VERSION`).
- Confirm whether the outbound gate should **also** wrap the existing v1.1 live mode (a
  versioned change, separately reviewed) or apply only to the flagged discovery path.
- Satisfy the two hard prerequisites: **independent Phase 5 engineering review accepted** —
  the review is now **done and its corrections applied** (§3b, `docs/reviews/PHASE_5.md`),
  pending owner acceptance — and **owner-verified green remote CI** (still outstanding).

**Next authorised task (when the owner approves):** 5.5A — design and specification freeze
(a final code read → freeze contracts/schemas/file lists → independent design review →
owner acceptance → create `feat/proactive-discovery-v1.2`). Still **no runtime code,
migration, branch switch, secret access, paid call, commit or push** until 5.5A is
authorised and its own gates are met.

### 11.9 Owner decisions round 2 (2 Dec 2026) — package provisionally accepted for independent review
The PROPOSED `docs/v1.2/*` package is **provisionally accepted for independent Codex design
review** (still **PROPOSED / not frozen**). These decisions are now recorded and the v1.2
docs updated accordingly; several §11.8 "remaining decisions" are hereby resolved:
1. **First vertical-slice detector = invoice amount discrepancy** (exact integer-minor-unit
   inequality → existing `request_clarification`; missing PO stays the separate
   `escalate_finance_review` branch). No tolerances; exact equality preserved. *(Resolves the
   §11.8 slice-detector choice.)*
2. **Separate discovery database** (no v1.1 migration; `SCHEMA_VERSION` stays 1), with
   explicit consistency + crash-recovery guarantees now specified in ARCHITECTURE §4.4–§4.6:
   **deterministic request identity** (pure function of `dataset_version`+`finding_fingerprint`),
   **PK-backed idempotent creation** (`requests.request_id` PRIMARY KEY, verified),
   **requests-first write ordering** (no cross-DB transaction), **concurrency** resolved by the
   shared deterministic id + PK conflict, and **partial-write recovery** via idempotent
   startup/per-scan reconciliation (a link-without-request orphan is impossible).
   *(Resolves the §11.8 DB-isolation choice.)*
3. **Privacy gateway protects every live path in released v1.2, including the original eight
   cases; no unfiltered fallback.** It is **always-on** and **not** behind the discovery flag.
   Flag-off byte-identity is re-scoped to offline/sample/replay (the 330 tests make no live
   call). The gateway intentionally changes the **live** payload but must **preserve the
   semantic correctness** (deterministic outcome + verified receipt) of existing
   investigations — including the historical IT-001 live smoke (§3a) — which v1.2 re-proves
   under the gateway rather than assuming. Reconciliation in ARCHITECTURE §4.9; SPECIFICATION
   §2/§5; PRIVACY §2/§9. *(Resolves the §11.8 gate-scope question.)*
4. **Projections/alias translation must never weaken** canonical evidence verification,
   snapshot integrity or Decision Receipt guarantees — explicit invariants + a
   with/without-projection receipt-equality test in ARCHITECTURE §4.3.
5. **Genuine replay stays a Phase 6 (6C) deliverable** — unchanged.
6. **Complete checkpoint roadmap preserved** (5.5A–F, 6A–C, 7); infrastructure-specific AIOps
   remains a **separately approved future extension** (plan §12).

**Contracts now frozen by the design review (transcribed to code at 5.5A).** The reviewer
returned values; they are recorded in ARCHITECTURE §7 and summarised in §11.10. No longer
open: (1) request id (`DSC-{FIN|IT}-` + SHA-256 of canonical JSON, ≥128-bit, no pepper);
(2) finding fingerprint (SHA-256 incl. `dataset_version`); (3) discovery persistence
(`datasets`/`scans`/`findings`/membership/bindings, **no alias table**); (4) aliasing
(in-memory ≥128-bit per run + inbound translator); (5) projection (typed DTO, every result +
every error, workflow-level); (6) per-case facts for the eight cases (FIN-004); (7) trace
envelope; (8) `create_case` (bound repo + expected snapshot version + pre-insert verify);
(9) receipt regression (trusted-field equality, not byte equality; alias tokens rejected from
summary/draft); (10) scope (statistical detector deferred past 5.5F) + flag-off/always-on test
matrix.

**Review-prep status.** Package reviewed; specs remain PROPOSED (not frozen until 5.5A).
Prerequisite progress: the **Phase 5 independent engineering review is complete, accepted,
committed and pushed** (§3b; FAIL → 8 findings resolved; **accepted commit `f9d9b65`; 357
tests green**); **owner-verified green remote CI** is still outstanding. CI must be settled
before 5.5A implementation. No v1.2 runtime code, migration, branch switch, secret access,
paid call, or v1.2 commit/push has been made.

### 11.10 Independent v1.2 design review — findings and contracts accepted (3 Dec 2026)
The independent **Codex design review** of the `docs/v1.2/*` package is **complete**; the
owner **accepts its ten architectural findings and proposed contracts** in full. The findings
map to the ten open contracts in ARCHITECTURE §7 / §11.9. Acceptance is recorded and the v1.2
docs updated to resolve them (documentation only). Four resolutions are specified concretely:

1. **Updated extension baseline.** The accepted base is the pushed Phase 5-corrections commit
   **`f9d9b65`** (357 tests green, Ruff/format clean), superseding the earlier reported
   `d266539`/330. **Remote CI remains unverified** and is confirmed only by the owner
   (SPECIFICATION §2 prerequisite 2; DEVELOPMENT_PLAN ground rules). A local pass is not CI.
2. **Provider-origin content cannot bypass the privacy gate.** Every provider-origin message
   part — model-generated text, model-produced `tool_use` arguments, and provider error
   payloads — is **untrusted** and must itself pass the positive-allowlist / structural
   validation on **every** outbound call. Nothing is trusted merely because it already sits in
   conversation history; unvalidated provider-origin content **fails closed** (zero provider
   calls). PRIVACY §5; ARCHITECTURE §5/§4.9.
3. **Recoverable partial write vs corrupt binding.** A *recoverable partial write* (the
   authoritative `requests` row committed but the derived discovery link is missing/incomplete)
   is repaired idempotently by reconciliation. A *corrupt binding* (a link whose recomputed
   deterministic id, `dataset_version`, finding fingerprint or snapshot binding is
   **inconsistent** with the authoritative row) is **not** auto-repaired: it fails closed, is
   surfaced, and requires fresh investigation or explicit supersession — never silent reuse.
   ARCHITECTURE §4.6; DEVELOPMENT_PLAN 5.5D.
4. **Statistical detectors deferred.** All statistical/outlier detectors (e.g. unusual supplier
   spend) are **deferred until the first deterministic vertical slice passes 5.5F**. The slice
   stays deterministic-only (invoice amount-discrepancy). SPECIFICATION §4.2; ARCHITECTURE §4.7;
   DEVELOPMENT_PLAN slice/deferred.

**Update (3 Dec 2026) — full review received; all ten contract decisions applied.** The
reviewer's complete ten findings and the proposed contract **values** were supplied and are now
transcribed into the v1.2 docs (ARCHITECTURE §4.3–§4.6/§5/§7, SPECIFICATION §4.1–§4.2, PRIVACY
§3–§5/§7, DEVELOPMENT_PLAN 5.5C/5.5D). Beyond the four above, the additional decisions applied
are: run-scoped **inbound alias translation** before Pydantic dispatch (finding 3); the gate
sits at the **final SDK body in `AnthropicTransport.create_message`** — there is no `.send` —
tested with a **fake SDK client** and raising **`privacy_blocked`** with zero SDK calls
(finding 4); a **case-service router** reconstructing the immutable `GeneratedCaseRepository`
from the durable binding (finding 5); the **binding/dataset registry are routing authority**
and the **discovery DB is never dropped once a case exists**, with reconciliation failing closed
on missing bindings and orphans (finding 6); **PK conflict requires binding equality**, not
automatic success (finding 7); **`dataset_version` in the fingerprint** and amount-discrepancy
findings bridged **only after canonical evaluation proves** the outcome (finding 8); the
**`discovery_alias_map` table is removed** (in-memory aliases; crashed run → `FAILED`)
(finding 9); and the **receipt/transcript rules** (digest-registered round-trip only; alias
tokens rejected from summary/draft; trusted-field receipt comparison; exported vs private
traces) (finding 10). Contract values frozen in ARCHITECTURE §7; **no value invented** beyond
the review. The regression anchor is the **accepted baseline suite (357 at `f9d9b65`)**, not a
hard-coded literal (finding 1).

**Status update (4 Dec 2026).** Owner-verified green remote CI tied to `f9d9b65` is now
**confirmed** — the one gate that remained in §11.10 is satisfied. See §11.11, which records
5.5A acceptance, the specification freeze and the extension branch. No v1.2 runtime code,
migration, secret access or paid call has been made; the only commit/push is the approved
planning documentation on the extension branch.

### 11.11 Owner CI confirmation + 5.5A acceptance — specifications frozen (4 Dec 2026)
**Remote CI confirmed green on `f9d9b65` by the owner** — the last outstanding prerequisite in
§11.10 is now satisfied. With the three documentation blockers from the independent re-review
resolved (master-plan reconciliation to the `f9d9b65`/357 baseline and the corrected outbound
seam — gate at the final `messages.create` kwargs in `AnthropicTransport.create_message`,
verified with a fake SDK client, no `.send`; **all** statistical detectors deferred until the
deterministic vertical slice passes 5.5F; known alias tokens **rejected** from persisted
summary/draft fields as the single frozen contract, with the "narrow to structured evidence"
alternative removed), the owner **accepts and freezes the reconciled v1.2 specifications**.

- **Checkpoint 5.5A (design and specification freeze): ACCEPTED.** All §11.10 gates are met —
  owner approval, independent design-review acceptance, the Section 14 worksheet complete, the
  vertical slice and deferrables named, exact file/test lists, and owner-verified green CI.
  5.5A is documentation-only; **no runtime code, test or migration was written.**
- **Specifications frozen.** `docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md` and `docs/v1.2/*`
  move from **PROPOSED to ACCEPTED/FROZEN**. The contracts in ARCHITECTURE §7 are the frozen
  5.5A contracts, transcribed to code only during later checkpoints.
- **Branch.** The extension branch **`feat/proactive-discovery-v1.2`** is created from
  **`f9d9b65`**; `main` stays stable. Only the approved planning documentation
  (`docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md`, `docs/v1.2/*`, this handover) is committed and
  pushed on that branch. Unrelated local changes — the CHANGELOG/PHASE_3 live-smoke record
  corrections and `New folder/` — are **preserved uncommitted**.

**Next authorised task:** 5.5B — synthetic dataset + local discovery engine (the deterministic
vertical-slice detector only), on the extension branch, behind `discovery_enabled=False`,
fully offline with no paid call — and only when the owner explicitly authorises it.

### 11.12 Checkpoint 5.5D — discovery-to-investigation integration (6 Dec 2026, ACCEPTED)
**Status: ACCEPTED — independent review FAIL → three findings fixed → re-review PASS; owner
accepted 6 Dec 2026.** Offline
only; no Discovery UI, replay, paid call, commit or push. The discovery flag still defaults off
and nothing in the app constructs the discovery service (UI wiring is 5.5E).

- **New:** `veylattice/discovery/generated_repository.py` (`DatasetSnapshot`,
  `GeneratedCaseRepository` — immutable single-case `policies.Snapshot`, unchanged v1.1
  catalogue, `fixture_version` = content hash of the exact dataset bytes);
  `veylattice/discovery/bridge.py` (frozen deterministic id, canonical case derivation,
  supported-vs-lead proof via the unchanged policy engine; no writes);
  `veylattice/discovery/service.py` (`DiscoveryService`: requests-first / binding-second
  `create_case`, `service_for` router resolver re-verifying every call, startup + per-scan
  `reconcile()`); tests `test_generated_repository.py`, `test_discovery_bridge.py`,
  `test_discovery_service.py`.
- **Changed (narrow):** `veylattice/service.py` (`InvestigationService.create_case` on the bound
  repository + fail-closed `CaseRouter`; lifecycle/finalisation/approval/audit untouched);
  `veylattice/discovery/scan_store.py` (schema v2 + `generated_case_bindings`);
  `veylattice/tools.py` (provenance labels, below); `veylattice/config.py` (two constants);
  `tests/test_discovery_store.py`.

**Owner decisions recorded (6 Dec 2026).**
1. **Discovery schema v2 accepted, with non-destructive v1 rejection.** A v1 (5.5B) discovery
   database is rejected before any write and its bytes preserved; it is never migrated (it
   cannot hold a generated case, so its scan state is re-derivable).
2. **Request-id hash key = `fingerprint_schema_version` accepted.** ARCHITECTURE §4.4 uses this
   full name; §7.1 abbreviates it `schema_version`. The implementation hashes
   `{fingerprint_schema_version, domain, dataset_sha256, finding_fingerprint}` with value
   `findings.FINGERPRINT_SCHEMA_VERSION`. The frozen v1.2 spec text is **not** edited; this
   entry (and the `bridge.py` docstring) is the recorded resolution.

**Corrections applied after review.**
- **Evidence provenance.** Generated-case evidence is labelled
  `synthetic/dataset.json:{suppliers,purchase_orders,invoice_history}`; fixture cases keep the
  exact legacy `finance.json:*` / `identity.json:*` labels. The label is chosen in the single
  ledger plan (`tools._retrieval_plan`) from the reserved `DSC-` namespace, which both the
  agent's observed ledger and `approvals.canonical_evidence` use, so receipt verification still
  compares against the canonical replay (a generated receipt with legacy labels is rejected).
  `approvals.py`/`repository.py` unchanged; labels are not model-facing.
- **Recoverable partial write vs invalid orphans** (`ReconciliationClass`). Only a
  *recoverable partial write* is repaired: generated row present, no binding, a stored
  supported finding of a loaded dataset recomputes to exactly that id, the finding still proves
  a case, it is unbound elsewhere, and the row's immutable fields match. Everything else is
  surfaced and never repaired: `orphan_request` (no finding recomputes to the row),
  `inconsistent_request` (looks like a partial write but fails a later condition),
  `orphan_binding` (binding without request row), `corrupt_binding`, and `unverifiable`
  (dataset not loaded). Invalid states need fresh investigation or explicit supersession.

**Verification (final local gates, 6 Dec 2026).** `uv run ruff check .` clean, `uv run ruff format --check .` clean, `uv run pytest` **621 passed** (552 accepted 5.5C baseline + 69 new), `git diff --check` clean.
**Independent 5.5D review: FAIL (3 findings) → fixed → re-review PASS → accepted.**
1. **HIGH** — `DiscoveryService(mode="live")` accepted an arbitrary investigator factory, so an
   ungated transport received canonical ids. Fix: live mode is composed **inside** the discovery
   service from a required `live_transport` via the existing `agent.live_privacy_wiring` +
   `Investigator(require_gate=True)` (the same composition as UI live mode and
   `run_live_smoke`); a caller factory is refused in live mode; a gateless transport fails
   closed with `privacy_blocked` and zero calls. No new privacy mechanism.
2. **MEDIUM** — a binding with no request row and an unloaded dataset was classified
   `unverifiable`. Fix: `reconcile()` checks request-row existence first, so it is always
   `orphan_binding`.
3. **MEDIUM** — invoice history escaped namespace validation (`INV-1042` accepted). Fix:
   `DatasetSnapshot` validates history ids (`DSC` namespace), supplier membership and
   `(invoice_id, supplier_id)` uniqueness, and namespace-checks the PO/invoice reference fields.
Each finding has a regression test that fails with its fix reverted (see CHANGELOG). Final
local gates after the fixes: Ruff lint + format clean, `uv run pytest` **632 passed**,
`git diff --check` clean.

**Next:** 5.5E Discovery UI — not started; only when the owner authorises it.
