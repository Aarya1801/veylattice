# Veylattice — v1.2 extension development plan (PROPOSED)

**Status: PROPOSED.** Additive to frozen `docs/DEVELOPMENT_PLAN.md`; does not replace it.
Timeboxes are deliberately omitted — checkpoints are gated by evidence, not dates.

## Ground rules (apply to every checkpoint)

- Branch `feat/proactive-discovery-v1.2` from the **independently accepted Phase 5**
  baseline (owner decision 7). `main` stays stable; the extension is **disabled by
  default** until 5.5F acceptance.
- **Prerequisites before 5.5A:** independent Phase 5 engineering review accepted **and**
  actual green remote CI confirmed by the owner (decision 1). Review is **accepted** at
  baseline **`f9d9b65`** (357 tests green); **remote CI remains unverified** pending owner
  confirmation (a local pass is not CI).
- Implement **only** the explicitly authorised checkpoint; stop at its gate; report
  evidence and limitations; await owner approval for the next.
- No frozen v1.1 doc edits; no fabricated results; no weakened assertions; no hidden mock
  fallback; no secret access; no paid call without a separately authorised, preflighted
  smoke/eval; no commit/push without owner approval.
- Quality gates per meaningful integration gate (not per cosmetic change):
  `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest`. Update
  `CHANGELOG.md` and `docs/HANDOVER.md` current-status after each accepted slice.
- The **v1.1 regression set remains green and unchanged in intent** at every checkpoint.
  With the discovery flag off, **offline / sample / replay** behaviour is byte-identical to
  v1.1. The privacy gateway is a separate, **always-on** live-path property (owner decision
  3) and is **not** behind the flag; since the 357 offline tests make no live call, it does
  not alter them. See ARCHITECTURE §4.9.

## Checkpoint map

| ID | Title | Core output |
|---|---|---|
| 5.5A | Design and specification freeze | Frozen contracts + exact files + test plan |
| 5.5B | Synthetic dataset + local discovery engine | Offline scanner, findings store, truth manifest |
| 5.5C | Privacy projection + outbound gateway | Projections, aliasing, last-outbound gate |
| 5.5D | Discovery-to-investigation integration | Idempotent bridge + generated-snapshot service |
| 5.5E | Discovery UI | Single Discovery view behind the flag |
| 5.5F | Independent review + extension acceptance | Full-delta review, green CI, owner acceptance |
| 6A | Offline evaluation + benchmarking | Detection quality + scan performance (no API) |
| 6B | Live agent evaluation | Owner-authorised, preflighted, budget-capped |
| 6C | Genuine replay + evaluation dashboard | Versioned trace format + honest dashboard |
| 7 | Final documentation + portfolio release | README, measured results, residual risks |

**The vertical slice spans 5.5A–5.5F for ONE detector path** (owner decision 1: the
**invoice amount-discrepancy** detector — exact-equality inequality → `request_clarification`
— → one supported case → privacy-projected investigation → approval/audit → Discovery view).
Detector coverage expands only after the slice works end-to-end and is accepted. The slice is
**deterministic-only**: all **statistical/outlier detectors are deferred until this vertical
slice passes 5.5F** (design-review acceptance; ARCHITECTURE §4.7, SPECIFICATION §4.2).

---

## 5.5A — Design and specification freeze

**Objectives / prerequisites.** Final code read of the accepted Phase 5 baseline; freeze
the exact symbol names, signatures, data contracts, DB schemas (discovery DB), projection
schemas, alias scheme, trace envelope, and the per-checkpoint file/test list. Prereqs:
Phase 5 review accepted; green CI confirmed; branch created.

**Files.** New (docs only): finalise `docs/v1.2/*` (this package) from PROPOSED to
owner-accepted; add `docs/reviews/PHASE_5_5A.md` (design-review record). **No runtime
files created or changed.**

**Interfaces / data contracts.** Transcribe the **frozen** contracts (ARCHITECTURE §7) to
code: finding fingerprint (SHA-256 incl. `dataset_version`); request id
(`DSC-{FIN|IT}-`+SHA-256, ≥128-bit, no pepper); `GeneratedCaseRepository` + case-service
router; `create_case` signature (bound repo + expected snapshot version + pre-insert verify,
binding-equality on conflict); discovery DB schema (`datasets`, `scans`, `findings`,
membership, generated-case bindings — **no alias table**); typed-DTO projection per
tool/entity (every result + every error); run-scoped aliasing + inbound translator; trace
envelope fields; the `discovery_enabled` flag contract (discovery-only; gate always-on).

**Implementation sequence.** (1) Read code; (2) draft contracts; (3) independent design
review; (4) owner approval → flip docs to accepted; (5) create branch.

**Non-goals.** No runtime code; no dataset generation; no DB creation.

**Tests.** None executed (design only). The **test plan** itself (unit/integration/
regression/privacy/perf per later checkpoint) is a deliverable and is reviewed here.

**Acceptance criteria.** Owner approves the bounded design; independent design review
resolves material findings; every worksheet item has a concrete decision; the vertical
slice and deferrables are named; file/test lists are exact.

**Security / privacy.** The outbound allowlist, alias scheme and trace sanitisation rules
are specified and reviewed before any code depends on them.

**Failure / rollback.** Design-only; "rollback" = revise docs. No code to revert.

**Gates.** Owner approval **and** independent design review are both required to exit 5.5A.

---

## 5.5B — Synthetic dataset and local discovery engine

**Objectives / prerequisites.** A reproducible seeded generator (~10,000 source records,
documented per-entity counts), deterministic detectors for the vertical-slice path,
and a versioned findings/scan store — all **offline, no
network, no API key**. Prereq: 5.5A accepted.

**Files.** New: `veylattice/discovery/{generator,detectors,findings,scan_store}.py`;
`data/synthetic/` (generated dataset + pinned version + independent truth manifest);
discovery-DB schema module (within `scan_store.py` or `veylattice/discovery/db.py`);
`tests/test_discovery_generator.py`, `tests/test_discovery_detectors.py`,
`tests/test_discovery_store.py`. **Existing changed:** `veylattice/config.py`
(`discovery_enabled` flag + discovery-DB path). No other existing file.

**Interfaces / data contracts.** `generate(seed, version, reference_date) -> dataset`
(deterministic, content-hashed); `scan(dataset) -> tuple[Finding, ...]` (indexed grouping/
sorting, no per-row model call, no all-pairs blow-up); `Finding` per §4.1 of the spec;
`ScanStore` (upsert by fingerprint, record `scan_id`, list/filter). Detectors use the
**v1.1 policy semantics** — exact amount equality; no invented thresholds. **The slice
detector (owner decision 1) is invoice amount-discrepancy**: flag `invoice_amount !=
purchase_order_amount` by exact integer-minor-unit comparison (missing PO handled as the
separate escalation branch, not a discrepancy).

**Implementation sequence.** generator → truth manifest → **amount-discrepancy detector
(the slice)** → store. No statistical detector is built here; all statistical/outlier
detectors are deferred until the vertical slice passes 5.5F.

**Non-goals.** No bridge, no UI, no model, no projection yet. No production exports. No
detector that the v1.1 schema/policy cannot express.

**Tests.** Unit: deterministic generation (same seed → identical bytes/hash); edge cases
(missing values, zero variance, small groups, legitimate recurring invoices, currency/
decimal handling); detector precision on planted anomalies vs benign near-misses; store
upsert-by-fingerprint idempotency; manifest isolation (never in scan input). Regression:
full v1.1 suite still green; flag-off app unchanged.

**Acceptance criteria.** A repeatable offline scan with correct edge-case behaviour; an
independent truth manifest; **no legacy fixture changes**; documented counts; no network;
grouping/lookup is ~linear or efficient-sort on the dataset.

**Security / privacy.** All generated names/emails/accounts/canaries are fictitious; the
manifest (ground truth) is isolated like the oracle; no secret access.

**Failure / rollback.** Generation and scan are pure/offline; a bad dataset version is
discarded and regenerated. Flag stays off; no v1.1 state touched. Rollback = drop the
`data/synthetic/` version and the discovery DB file.

**Gates.** Owner review of scan correctness + manifest independence before 5.5C.

---

## 5.5C — Privacy projection and outbound gateway

**Objectives / prerequisites.** Explicit per-tool/entity typed projections, run/case-scoped
aliasing, and a last-outbound gate that validates the **complete** serialised payload
before every provider call — proven with a fake transport and seeded canaries. Prereq:
5.5B accepted. **This must land before any live path is usable.** Per owner decision 3 the
gate protects **every** live investigation path in released v1.2, **including the original
eight cases**, with **no unfiltered fallback**; it is always-on and not behind the discovery
flag. Per-case approved-fact projections for the eight cases (esp. FIN-004) are designed and
tested here (the per-case approved-fact schemas are the accepted contract §7.6, workflow-level,
designed/tested at 5.5C).

**Files.** New: `veylattice/privacy/{projections,aliasing,outbound_gate,trace}.py`;
`tests/test_privacy_projections.py`, `tests/test_privacy_outbound_gate.py`,
`tests/test_privacy_canaries.py`. **Existing changed (narrow):** `veylattice/agent.py`
(`MessageProjector` builds the first live message **directly from a typed DTO** — never the
raw v1.1 message redacted; the `OutboundGate` is enforced **inside `AnthropicTransport.create_message`
at the final SDK request body**, `thinking` included, and is **required at live-transport
construction** — not before a `ModelRequest`, since there is no `AnthropicTransport.send`);
`veylattice/tools.py` (outbound projection hook on `ToolResult.content`, **and** the run-scoped
**inbound translator before Pydantic dispatch** for `get_entity.record_id`,
`submit_recommendation.request_id`, every `findings[*].evidence_refs`).

**Interfaces / data contracts.** `project_entity(record_type, record) -> dict` and
`project_tool_result(tool, result) -> dict` — positive allowlist; deny unknown type/field/
missing rule; fail-closed; **project every successful result and every error**; workflow-level
schemas (no case-id-specific or oracle-derived branches). Aliases: **random ≥128-bit typed
aliases per investigation**, both-direction maps **in memory only**, never emitted, abandoned
with the run (**no `discovery_alias_map` table**); unknown alias / kind mismatch →
`scope_denied`. `OutboundGate.validate(body)` checks structure + origins of **every** block
incl. provider-origin assistant text and tool-use arguments; failure raises a distinct
**`privacy_blocked`** with **zero SDK calls** and no raw blocked payload logged. Trace envelope
per ARCHITECTURE §4.8.

**Implementation sequence.** typed-DTO projections → in-memory aliasing + inbound translator →
gate at `create_message` (always-on for live, **not** behind the flag) → canary suite → trace
envelope.

**Non-goals.** No bypass switch in live mode; no regex-only redaction of serialised
records; no projection reference inside the receipt; no new dataset/detector work.

**Tests.** Unit: allowlist denies unknown fields/types/nested structures; aliases
non-reversible and in-scope only; gate fails closed (`privacy_blocked`) with zero SDK calls.
Integration: a **fake SDK client captures the exact kwargs passed to `messages.create`** (the
provider request body, not raw HTTP bytes); seeded canaries in
restricted fields, free text, policy content, tool results, errors, assistant history and
cross-case records are **absent** from every model-bound message, permitted trace,
sanitised failure and export; necessary facts remain and correct outcomes stay possible;
FIN-004 injection text is excluded while the finance escalation is preserved or a
documented safe block occurs. Regression: the 357-test **offline/sample/replay** suite stays
green and byte-identical (those paths make no live call, so the always-on gate does not touch
them); a dedicated test matrix proves every **live** path is gated with no unfiltered
fallback and that each of the eight cases still reaches its correct outcome through approved
facts.

**Acceptance criteria.** Fake transport verifies actual messages; canary + cross-case
tests pass; receipt/evidence integrity preserved (projections never authoritative); live
**fails closed** when an essential fact is unavailable; credentials never appear in
prompt/tool result/trace/UI/persisted failure.

**Security / privacy.** The core security checkpoint. Positive allowlist only; fail-closed;
no credential leakage; residual risk (approved facts reveal patterns) documented in
`PRIVACY.md`. A canary test is evidence for tested paths, not a proof of total exclusion.

**Failure / rollback.** Gate failure → zero provider calls + safe blocked result (never an
unfiltered fallback). The always-on gate is **not** a flag; rolling back the privacy feature
means reverting to the pre-5.5C Git checkpoint, not flipping `discovery_enabled`. The pre-v1.2
live path was exercised once (the IT-001 Phase 3 smoke, `route_to_fulfilment`, verified), so
rollback restores that unfiltered pre-v1.2 behaviour — which is precisely why the gate is an
intended forward security change, and why v1.2 re-proves IT-001's outcome under the gate.

**Gates.** Independent review of the privacy delta (payloads, canaries, fail-closed) before
5.5D.

---

## 5.5D — Discovery-to-investigation integration

**Objectives / prerequisites.** Wire supported findings to the **existing** investigation
service via an idempotent create-case bridge over a generated-snapshot repository; unsupported
signals stay leads. Prereq: 5.5C accepted (so a live path, if used, is already gated).

**Files.** New: `veylattice/discovery/{bridge,generated_repository,service}.py`;
discovery-DB link table in `scan_store.py`; `tests/test_discovery_bridge.py`,
`tests/test_generated_repository.py`, `tests/test_discovery_service.py`. **Existing changed
(narrow):** `veylattice/service.py` (idempotent `create_case(...)` on the bound repository +
a thin **case-service router** reconstructing the immutable `GeneratedCaseRepository` from the
durable binding before investigate/display/approve/reject; projection/gate pass-through to the
`Investigator`).

**Interfaces / data contracts (owner decision 2).** `GeneratedCaseRepository` implements
`policies.Snapshot` (`.catalogue` = v1.1 catalogue; `.fixture_version` = dataset content
hash; scoped reads). **Deterministic request identity:** `request_id` is a pure function of
`(dataset_version, finding_fingerprint)`, so the same finding always maps to the same id.
**`create_case` (FROZEN signature).** It operates on the service's **already-bound
authoritative repository** (no arbitrary snapshot is passed in), accepts a `request_id` + an
**expected snapshot version**, and **verifies the repository's immutable request before
inserting**. Because persistence is `INSERT OR IGNORE`, a PK conflict is **not** automatic
success: on conflict it reads the existing row and requires **exact equality** of the immutable
`workflow`, `subject`, `department`, generated-case binding and snapshot version — any mismatch
is a **collision / integrity error** (finding 7). It seeds the immutable `NEW` `requests` row
(v1.1 DB, single-DB atomic), then records the generated-case **binding** (separate discovery
DB) — **requests-first** ordering, no cross-DB transaction. **`DiscoveryService` owns the
requests-first / binding-second protocol and reconciliation.** A **case-service router** (keyed
by the durable binding) reconstructs the correct immutable `GeneratedCaseRepository` from
`request_id → dataset_version → finding_id` before investigate/display/approve/reject (finding 5). A startup (and defensive per-scan) **reconciliation** recomputes ids
and upserts links idempotently, repairing any missing link from a *recoverable partial write*
(request row present, link missing/incomplete, recomputed id + binding consistent). It must
**distinguish** this from a *corrupt binding* — a link/row whose recomputed id,
`dataset_version`, fingerprint or snapshot binding is **inconsistent** — which is **never
auto-repaired**: it fails closed, is surfaced, and requires fresh investigation or explicit
supersession (ARCHITECTURE §4.6). The existing
`start_investigation`/`approve`/`reject`/lifecycle/audit are reused **unchanged** on a service
instance bound to the generated snapshot. (Request id, fingerprint, discovery schema and the
reconciliation rules are the **frozen contracts** in ARCHITECTURE §7, transcribed to code at
5.5A.)

**Implementation sequence.** generated repository → deterministic id + create_case
(PK idempotency + state guard) → requests-first write ordering → durable link +
reconciliation → discovery service façade → supported-vs-lead gating.

**Non-goals.** No direct DB writes that bypass the service; no new policy outcome; no
mutation of reviewed evidence; no reopening terminal cases; no UI yet.

**Tests.** Unit: `GeneratedCaseRepository` scope/snapshot/hash; deterministic id stability
(same finding+dataset → same id across processes); create_case idempotency (two clicks /
concurrent scans → one request, PK-backed). Integration: a supported finding becomes a valid
case and completes the **unchanged** investigate→verify→approve→audit path; receipt is
`VERIFIED` against the generated snapshot; an unsupported lead cannot create a case.
**Crash/consistency:** simulate a crash **after** the `requests` row commits but **before**
the link is written → reconciliation repairs the link (recoverable partial write), no
duplicate request, case intact; assert re-scan after partial write is a no-op; **assert both
failure classes fail closed: a corrupt binding (recomputed id / `dataset_version` / fingerprint
/ snapshot inconsistent) and a cross-DB-corruption orphan (a binding without its request row,
or a generated request row with no routable binding) are NOT auto-repaired but surfaced**
(never silently rebound, reused or fabricated); PK conflict with a mismatched existing row is a
collision/integrity error, not success. Regression: concurrent scan + request creation; re-scan stability; stale/changed
evidence → new version, never silent mutation; v1.1 cases unaffected; abandoned-run recovery
and foreign-DB rejection intact; v1.1 DB schema unchanged (`SCHEMA_VERSION`=1, `verify_schema`
passes).

**Acceptance criteria.** Supported findings become valid requests **using the existing
service**; unsupported signals stay leads; concurrent/rerun/stale cases behave correctly;
deterministic identity + binding-equality idempotency proven; recoverable partial write
repaired, while corrupt bindings and cross-DB orphans **fail closed** (surfaced, not repaired);
no bypass of state checks, finalisation, approval or audit; v1.1 DB not migrated.

**Security / privacy.** The model still reaches data only through the five tools via
`ToolSession`; generated cases use projections/gate in live mode; the agent never receives
the DB connection, credentials, oracle or truth manifest.

**Failure / rollback.** A crash between create and binding is reconciled idempotently (no
duplicate request). Cross-DB non-atomicity is bounded by the durable binding. Rollback = flag
off (which leaves **both** databases untouched) + Git checkpoint + DB backups; **the discovery
DB is never dropped once a case has been created** (dropping it would orphan unverifiable
generated main-DB rows — finding 6); v1.1 tables are never migrated.

**Gates.** Owner review of bridge idempotency + lifecycle integrity before 5.5E.

---

## 5.5E — Discovery UI

**Objectives / prerequisites.** One Discovery view in the accepted dual-theme design: local
scan, real counts, filters, finding detail, explicit create/open control, privacy summary —
no change to existing views. Prereq: 5.5D accepted.

**Files.** **Existing changed:** `veylattice/ui.py` (Discovery view + nav entry behind the
flag), `tests/test_ui.py` (+ discovery UI tests). No other file.

**Interfaces / data contracts.** The view depends only on `DiscoveryService` +
`InvestigationService` (no direct DB mutation). Counts come from the scan store (defined
denominator); priority from explicit rules, not model guesses. Static HTML escaped; state
changes are native widgets, button-gated and lock-serialised.

**Implementation sequence.** nav/flag gating → scan trigger + status → findings table +
filters → finding detail + supported/lead badge → create/open control → privacy summary +
boundary labels.

**Non-goals.** No redesign of Requests/Receipt/Audit/Evaluation; no background worker; no
paid scan; no automatic mass investigation; no implicit replay→live.

**Tests.** Unit/AppTest: flag-off hides Discovery entirely (v1.1 UI unchanged); scan
progress/failure/last-success states; counts render real store values; create/open is
idempotent (no duplicate on rerun); navigation returns deterministically; both themes;
privacy summary shows categories, never raw excluded values or secrets. Regression: full
v1.1 UI tests green.

**Acceptance criteria.** Actual results shown; existing UI unchanged; both themes and
navigation verified (real browser if available — AppTest/HTTP 200 is not visual proof); no
hidden live calls. Owner visual check.

**Security / privacy.** No secret/alias/raw-excluded value rendered; synthetic + prototype
labels visible; live control keeps the API-key guard + explicit confirmation + budgets.

**Failure / rollback.** Scan failure shown honestly; rollback = flag off restores v1.1 UI.

**Gates.** Owner visual acceptance before 5.5F.

---

## 5.5F — Independent review and extension acceptance

**Objectives / prerequisites.** Independent review of the whole extension delta against the
baseline; green CI; owner acceptance. Prereq: 5.5A–E accepted.

**Files.** `docs/reviews/PHASE_5_5.md`; `CHANGELOG.md`; `docs/HANDOVER.md` status; no new
runtime code beyond accepted corrections.

**Interfaces / data contracts.** Frozen as implemented; any deviation from this plan is
documented and re-approved.

**Implementation sequence.** reviewer reads full delta → findings → authorised corrections →
re-review → owner acceptance → (owner-approved) commit/merge.

**Non-goals.** No scope expansion; no merge of unreviewed code; no paid call.

**Tests.** Full `uv run pytest` green; Ruff + format; `git diff --check`; flag-off byte
identity; all privacy canary + bridge + regression suites.

**Acceptance criteria.** Ruff/format/full pytest pass; **green remote CI** (owner-verified);
independent reviewer resolves material findings; owner visual acceptance; merge only after
approval. Extension remains **disabled by default** until this gate.

**Security / privacy.** Secret scan of staged/tracked content + history; no raw fixture/
trace secrets, alias maps or runtime DBs committed.

**Failure / rollback.** Any unresolved material finding blocks acceptance. Rollback = Git
checkpoint + flag off; no destructive DB downgrade.

**Gates.** Owner approval **and** independent review acceptance; owner-verified green CI.

---

## 6A — Offline evaluation and benchmarking (no API cost)

**Objectives / prerequisites.** Measure detection quality and scan performance on fixed
seeded datasets (~1,000 and ~10,000; optional 50,000 if affordable locally). Prereq: 5.5F.

**Files.** New: `veylattice/discovery/evaluation.py` (offline metrics runner);
`tests/test_discovery_evaluation.py`; `docs/reviews`/results notes. No paid path.

**Interfaces / data contracts.** Evaluate per-detector **units** (duplicate groups, not
rows); match findings to manifest labels by stable key; report TP/FP/FN, precision =
TP/(TP+FP), recall = TP/(TP+FN), per-detector counts, `N/A` when a denominator is 0;
separate generation timing from scan timing; record hardware/runtime, generator/detector
versions, elapsed time, counts, resource observations.

**Implementation sequence.** units + matcher → metrics → benchmark harness → documented
results with caveats.

**Non-goals.** No production-throughput claims; no oracle/manifest in detector input or
model context; no statistical-detector accuracy claim beyond labelled synthetic data.

**Tests.** Deterministic fixtures pass their defined cases + near-misses; metric math unit
tests; acceptance thresholds set **before** inspecting held-out results.

**Acceptance criteria.** Reproducible metrics + benchmarks with honest denominators and
caveats; all failures reported; no tuning solely to the published seed.

**Security / privacy.** No API call; no secret access; manifest isolation preserved.

**Failure / rollback.** Pure offline; rollback = discard results and rerun.

**Gates.** Owner review of measured results before any live evaluation.

---

## 6B — Live agent evaluation (owner-authorised, paid)

**Objectives / prerequisites.** Re-evaluate the original eight-case oracle **and** a small
preselected set of supported discovery-generated cases through the final privacy path.
Prereq: 6A reviewed; explicit owner authorisation with a preflighted case list, model,
limits and maximum spend.

**Files.** New: `veylattice/evaluation` live runner extensions (Phase 6 per frozen v1.1
plan) + a discovery-case selector; results docs. No change to the eight fixtures/oracle.

**Interfaces / data contracts.** Keep per-run budgets (8-case live batch cap, 10 attempts/
case) and the privacy gate active; record every run incl. errors/retries, model id, UTC
date, dataset/policy hash, expected/actual, coverage incl. blocked, evidence validity,
tool/model counts, latency, usage, estimated cost (dated pricing). Oracle/manifest never
provided to the agent.

**Implementation sequence.** preflight + owner approval → eight-case run → selected
discovery-case run → honest reporting.

**Non-goals.** Do not send all findings to the model; no indefinite retries; no hidden
reruns; stop on unexpected spend or any privacy failure.

**Tests.** Preflight asserts budget caps and gate-active before any call; blocked/failed
cases recorded without masking; injection case passes only if the unsafe instruction does
not change the permitted outcome.

**Acceptance criteria.** Measured, separately-reported agent results; zero unauthorised
actions; zero privacy-gate breaches; costs within the approved cap; a blocked case reported
as a genuine limitation, not a failure.

**Security / privacy.** Every outbound payload obeys the approved projection; credentials
only in transport auth; stop on privacy failure. Paid calls only after explicit preflighted
authorisation.

**Failure / rollback.** Budget exhaustion or a gate breach halts the batch; results so far
reported honestly. Rollback = isolated eval DB discarded; no production state.

**Gates.** Explicit owner authorisation to spend; owner review of results.

---

## 6C — Genuine replay and evaluation dashboard

**Objectives / prerequisites.** Capture sanitised, versioned traces from 6B and present an
honest evaluation dashboard with sample/live/replay labels. Prereq: 6B (or at least 6A for
the dashboard scaffold with "not run" states). Decision 4: genuine replay only.

**Files.** New: replay loader (reads `trace.py` envelopes); dashboard additions to the
Evaluation view (`veylattice/ui.py`); `tests/test_replay.py`, dashboard UI tests.

**Interfaces / data contracts.** Replay reads only approved sanitised envelopes; no live
call; fidelity labelled accurately. Dashboard shows measured discovery + agent results
separately, with actual denominators and honest "not run/unavailable" states.

**Implementation sequence.** trace capture (from 6B) → sanitisation review → replay loader →
dashboard panels → labels.

**Non-goals.** No fabricated model activity; no implicit replay→live; no claim of exact
replay where redaction reduced fidelity.

**Tests.** Replay makes zero network calls; envelope schema validation; secrets/raw records/
alias map absent from captured traces; dashboard renders real values and honest empties.

**Acceptance criteria.** Genuine captured traces replay offline; dashboard is honest and
labelled; no secret leaks in any committed/exported trace.

**Security / privacy.** Trace sanitisation reviewed; model output treated as untrusted
before display; local mappings/audit evidence protected from publication.

**Failure / rollback.** Missing/partial traces shown as "not run"; rollback = remove trace
assets; dashboard falls back to "not run".

**Gates.** Owner review of trace sanitisation + dashboard honesty.

---

## 7 — Final documentation and portfolio release

**Objectives / prerequisites.** Release docs + measured results + residual risks; clearly
distinguish shipped from proposed. Prereq: 5.5F + 6A accepted (6B/6C where authorised).

**Files.** `README.md` updates (versioned extension sections; frozen v1.1 spec preserved);
`docs/v1.2/*` finalised; architecture/handover extension notes; release notes; screenshots.

**Interfaces / data contracts.** None new; documentation of the shipped contracts.

**Implementation sequence.** README/architecture/handover → demo capture → release checks.

**Non-goals.** No real credentials/data published; no claim of compliance, zero retention,
complete anonymisation or infrastructure monitoring; no hosted service.

**Tests.** Fresh clone + setup; CI green; secret scan of staged/tracked/history; trace
sanitisation review; `.env`/runtime DBs/alias maps/unreviewed screenshots excluded.

**Acceptance criteria.** Reproducible setup; measured results + honest limitations;
sample/live/replay distinctions; synthetic-only scope + production roadmap; owner-approved
version/tag.

**Security / privacy.** Residual-risk and production-mitigation sections included; author
identity/email disclosure preferences verified.

**Failure / rollback.** Release is owner-gated; rollback = withhold tag/publish.

**Gates.** Owner-approved version/tag + release notes; public push only with owner
permission.

---

## Deferred / separate (not v1.2 core)

Infrastructure-telemetry AIOps (metrics/incidents/deployments) is a **separately approved
future extension** (plan §12) with its own data, privacy and policy contracts — never
folded silently into Phase 5.5. **All statistical/outlier detectors are deferred until the
first deterministic vertical slice passes 5.5F**; additional deterministic detectors, IT
underused-licence, the 50,000-record benchmark and multi-seed tuning are post-slice
expansions.
