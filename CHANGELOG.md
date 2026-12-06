# Changelog
## Unreleased
### Phase 5.5D review fixes — independent review FAIL → three findings resolved → re-review PASS (2026-12-06, ACCEPTED)
The independent review of 5.5D returned **FAIL** with three findings, each reproduced by an
offline adversarial probe. Only those three were fixed (offline only, no paid call). The
independent re-review then returned **PASS** and the owner **accepted** checkpoint 5.5D on
2026-12-06.

1. **HIGH — generated live investigations could bypass the privacy gate.** `DiscoveryService`
   accepted `mode="live"` with an arbitrary investigator factory, so an ungated transport
   received the canonical request id and a `DSCINV-*` id. Live mode is now **composed inside the
   discovery service, never by the caller**: `mode="live"` refuses a caller-supplied factory and
   requires `live_transport`; every generated case's investigator is built with the existing
   enforcement — `agent.live_privacy_wiring` (the transport's own gate + per-run alias map) and
   `Investigator(require_gate=True)` — exactly as UI live mode and `run_live_smoke`. A gateless
   transport fails closed with `privacy_blocked` and zero provider calls. No parallel privacy
   mechanism was added. `live_transport`/`live_model` are rejected outside live mode, and a
   non-live service still requires an explicit factory.
2. **MEDIUM — orphan-binding classification depended on dataset availability.** `reconcile()`
   now checks that the binding's request row exists **before** any dataset/snapshot
   verification, so a binding without a request row is always `orphan_binding` (confirmed
   cross-DB corruption), never hidden as `unverifiable`.
3. **MEDIUM — generated namespace validation omitted invoice history.** `DatasetSnapshot` now
   requires every invoice-history `invoice_id`/`supplier_id` to be in the generated `DSC`
   namespace, each history entry to reference a supplier present in the dataset, and each
   `(invoice_id, supplier_id)` history pair to be unique. The reference fields of the other
   records (purchase-order and invoice `supplier_id`, invoice `po_ref`) are namespace-checked
   too, so no legacy fixture id (e.g. `INV-1042`, `SUP-014`, `PO-2081`) can enter a generated
   case. The pinned dataset satisfies every constraint (unchanged).

**Tests (net +11; full suite 632 passed, Ruff lint/format and `git diff --check` clean).** `tests/test_discovery_service.py`: `test_reg_finding1_*` (live mode refuses
a caller factory; a gateless live transport → `privacy_blocked`, zero calls, request `FAILED`
with only the safe reason persisted; strict live/non-live arguments) and
`test_reg_finding2_*` (missing request row + unloaded dataset → `orphan_binding`, not
`unverifiable`); `tests/test_generated_repository.py`: `test_reg_finding3_*` (history
`INV-1042` / `SUP-014` / unknown supplier / duplicate pair rejected; legacy ids in PO/invoice
reference fields rejected; pinned dataset accepted). Each was confirmed to fail with its fix
reverted. **Changed existing tests (intended):** the gated alias-only live test now uses the
new `mode="live", live_transport=…` composition; the earlier gateless test (which itself
supplied a factory) is superseded by `test_reg_finding1_gateless_*`; and in
`test_partial_write_whose_finding_is_bound_elsewhere_is_inconsistent` the forged binding, which
has no request row, is now expected under `orphan_bindings` (was `corrupt_bindings`) — the
direct consequence of finding 2; its subject (the unbound row → `inconsistent_request`) is
unchanged.

### Phase 5.5D — discovery-to-investigation integration (2026-12-06, ACCEPTED after independent review FAIL → fixes → PASS)
Supported discovery findings now become canonical investigations through the **existing**
service, behind the frozen v1.2 contracts (ARCHITECTURE §4.4–§4.6, §7.1/§7.3/§7.8). Offline
only: no Discovery UI, no replay, no paid call, no commit/push. The discovery flag still
defaults off and nothing in the app constructs the discovery service yet (UI wiring is 5.5E).

- **`veylattice/discovery/generated_repository.py`** — `DatasetSnapshot` (recomputes dataset
  identity, rejects duplicate/out-of-namespace ids, `snapshot_version` = `config.content_hash`
  of the exact dataset bytes) and `GeneratedCaseRepository`, an immutable single-case
  `policies.Snapshot` with the unchanged v1.1 catalogue and fixture-identical scoped reads.
- **`veylattice/discovery/bridge.py`** — the frozen deterministic id `DSC-{FIN|IT}-` + 128-bit
  domain-separated SHA-256 of canonical `{fingerprint_schema_version, domain, dataset_sha256,
  finding_fingerprint}` (no pepper); canonical case derivation (stored finding prose never
  copied); a finding bridges only if its identity recomputes, it is the slice detector's, it is
  flagged supported **and** the unchanged policy engine proves `request_clarification` on the
  generated snapshot. Leads (and a tampered "supported" flag) are refused.
- **`veylattice/discovery/scan_store.py`** — discovery schema **v2**: immutable
  `generated_case_bindings` (request_id PK, finding_id UNIQUE, fingerprint, dataset_version,
  snapshot_version, workflow); `record_binding` is equality-on-conflict, never overwrite. A v1
  (5.5B) discovery DB is **rejected unmodified**, not migrated (it cannot hold a case).
- **`veylattice/discovery/service.py`** — `DiscoveryService`: requests-first / binding-second
  `create_case`; `service_for` (router resolver) re-verifies the binding on every call;
  startup + per-scan `reconcile()` repairs only a recoverable partial write and surfaces
  corrupt bindings, link-without-request and request-without-binding orphans, and bindings
  for unloaded datasets — never repaired, rebound or fabricated.
- **`veylattice/service.py`** (narrow) — `InvestigationService.create_case(request_id, *,
  expected_snapshot_version)` on the bound repository (pre-insert verification, `INSERT OR
  IGNORE` + immutable-field equality; PK conflict alone is never success; existing rows never
  modified, so terminal cases are never reopened) and a thin fail-closed `CaseRouter` (no
  fallback to the fixture service). Lifecycle, CAS finalisation, approval and audit unchanged.

**Tests (+62; full suite 614 passed, Ruff lint/format clean, `git diff --check` clean).**
`tests/test_generated_repository.py` (13), `tests/test_discovery_bridge.py` (14),
`tests/test_discovery_service.py` (32: full investigate→verify→approve→audit and reject on a
generated case; idempotent/concurrent/cross-restart identity; concurrent scan+create; crash
after the request commit repaired at startup, by re-scan or by retry; corrupt bindings
(4 variants) and both orphan classes surfaced, not repaired; PK collision; terminal case not
reopened; changed dataset version → new case; v1.1 schema/fixtures unaffected; abandoned-run
recovery; global one-at-a-time guard; gated live path via a fake SDK is alias-only and a
gateless transport fails closed with zero calls). `tests/test_discovery_store.py` +3 binding
tests. **Changed existing assertions (intended contract change):** the store's schema-version
literal `1 → 2` and the structural look-alike test now stamps the current version (so it still
exercises structural verification rather than the version check).

**Owner review corrections (2026-12-06).** The owner **accepted** discovery schema v2 with
non-destructive v1 rejection, and the request-id hash key **`fingerprint_schema_version`**
(ARCHITECTURE §4.4's full name; §7.1 abbreviates it `schema_version`; the frozen spec text is
not edited, the resolution is recorded in `bridge.py` and HANDOVER §11.12). Two corrections:

1. **Generated evidence provenance labels.** The tool ledger (`tools._retrieval_plan`, the one
   source both the agent's observed ledger and the canonical replay in
   `approvals.canonical_evidence` use) now labels evidence for a request in the reserved
   generated namespace (`config.GENERATED_REQUEST_PREFIX = "DSC-"`) as
   `synthetic/dataset.json:{suppliers,purchase_orders,invoice_history}`. Every other request
   keeps the exact legacy `finance.json:*` / `identity.json:*` labels, so v1.1 receipts are
   byte-identical. Receipt verification is unchanged: it still compares the receipt's evidence
   with the canonical replay, which now yields the synthetic labels for generated cases.
   `approvals.py` and `repository.py` are not changed. Source labels are not model-facing
   (projections never carry them), so the privacy boundary is unaffected.
2. **Recoverable partial write vs invalid orphans.** Reconciliation now classifies every state
   explicitly (`ReconciliationClass`, `ReconciliationIssue.kind`). A *recoverable partial write*
   — the only repaired class — needs **all** of: generated row present, no binding, a stored
   supported finding of a loaded dataset recomputing to exactly that id, the finding still
   proving a case, the finding unbound elsewhere, and the row's immutable fields equal to the
   derived definition. Otherwise the row is an invalid `orphan_request` (no finding recomputes
   to it) or a new `inconsistent_request` (it looks like a partial write but fails a later
   condition — previously misreported as an orphan); a row whose finding's dataset is not
   loaded is `unverifiable`, not orphaned. Bindings are `corrupt_binding` / `orphan_binding` /
   `unverifiable`. None of these is ever repaired.

**Correction tests (+7; final full suite 621 passed, Ruff lint/format and `git diff --check` clean).** `tests/test_generated_repository.py` +3 (generated labels exact;
legacy labels exact for FIN-001/IT-001 and equal to the v1.1 repository's for all eight
fixtures; a generated receipt carrying legacy labels is rejected while the genuine one
verifies); `tests/test_discovery_service.py` +4 (partial write is the only repaired class and
repair is idempotent; finding no longer proving a case → inconsistent; finding bound elsewhere
→ inconsistent + corrupt binding; partial write from an unloaded dataset → unverifiable, then
repaired once loaded) and the lifecycle test asserts persisted synthetic labels re-verify at
approval. **Changed existing assertions (intended):** the mismatched-unbound-row test now
expects `inconsistent_requests` (was `orphan_requests`); the orphan-row test also asserts its
`kind` and the clarified routing error.

### Phase 5.5C review fixes — independent review FAIL, four findings resolved (2026-12-06, ACCEPTED on re-review)
The independent (Codex) review of the uncommitted 5.5C work returned **FAIL** with four
findings, each reproduced by offline adversarial probes. All four are fixed below; nothing
else was changed. Offline only (fake SDK clients); no paid call, commit or push. This
**supersedes** two statements in the 5.5C.3 entry: the gate is no longer inert before
`begin_run`, and the Phase-3 transport tests now engage it (see below).

1. **HIGH — live entrypoints could bypass the boundary.** An unengaged gate now **blocks every
   body** (no pass-through). An `Investigator` over a transport that carries a gate always
   adopts that gate (plus a per-run `AliasMap`), and a different gate is a `ValueError`. The
   live entrypoints (UI live mode, `run_live_smoke`) pass `require_gate=True`: a gateless
   transport fails closed with `PRIVACY_BLOCKED` and **zero** model calls. A first turn the
   gate or projection cannot approve also fails closed before any call.
2. **HIGH — the gate did not validate the complete body.** `OutboundGate.validate_body` now
   requires **exactly** the eight `messages.create` kwargs and validates every one: approved
   `model`/`system`/`max_tokens` (recorded at `begin_run`), finite positive `timeout`,
   `tool_choice` exactly `{"type": "auto"}`, `thinking` only `{"type": "disabled"}` or
   `{"type": "enabled", "budget_tokens": <int>}`, tool definitions with exact keys, one of the
   five tool names and **nested** input schemas restricted to an allowlisted keyword set, and
   messages with exactly `role`/`content` whose blocks have exact per-type key sets (checked
   at registration and on every call). Digests use strict JSON (no `default=str`, no NaN).
3. **HIGH — trace exports could carry prohibited material.** `trace.py` now rebuilds every
   capture and export **field by field** from explicit allowlists (exact top-level fields,
   exact per-type block schemas, JSON-object `tool_result` contents) and rejects — rather
   than drops — unknown fields. Prohibited keys (incl. `truth_manifest`, oracle keys,
   chain-of-thought keys) are checked everywhere, including inside `tool_use` inputs and
   decoded `tool_result` contents. `export_trace_envelope` now **requires**
   `forbidden_values`, strictly re-validates the private capture, and re-runs every leak
   check on the export, plus a canonical-**id-shape** check (fixture + generated namespaces)
   that catches cross-case ids while not matching approved ids such as `POL-FIN-1`.
4. **MEDIUM — successful-result schema drift did not fail closed.** `project_tool_result` now
   requires the exact top-level field set of every successful tool result, and exact fields
   for nested policy checks, validation checks and coverage; any extra or missing field
   raises `ProjectionError`.

**Tests.** Regression tests reproduce each finding: `tests/test_privacy_live_matrix.py`
(gateless `run_live_smoke("FIN-004")` and UI live mode fail closed with zero calls; an
`Investigator` adopts the transport's gate; mismatched gate rejected; smoke report via a gated
run), `tests/test_privacy_outbound.py` (unengaged gate/transport blocks with zero SDK calls;
canaries in `thinking`, extra message fields, extra/missing kwargs, unapproved values, nested
schema keywords and non-JSON values all blocked), `tests/test_privacy_trace.py` (exports
reject unknown top-level fields, `truth_manifest`, chain-of-thought, cross-case ids; run ids
still checked; no false positive on policy ids; exact block schemas; built not copied),
`tests/test_privacy_projections.py` (extra/missing fields in every successful result and in
nested checks/coverage). **Changed existing tests (intended contract change):** in
`tests/test_agent.py` the nine Phase-3 transport-mechanics calls now engage the gate for the
exact request they send (`_engaged_create`), and
`test_run_live_smoke_offline_with_injected_transport` — which exercised the very bypass in
finding 1 — is replaced by `test_run_live_smoke_fails_closed_with_a_gateless_transport`; its
report-format assertions moved to a gated run in the matrix suite.

### Phase 5.5C.4 — privacy-safe trace envelope + live-path privacy matrix (2026-12-06, ACCEPTED with 5.5C)
Completes the remaining frozen 5.5C requirements (ARCHITECTURE §4.8, §4.9, §7.7, §7.10;
PRIVACY §7–§8; v1.2 DEVELOPMENT_PLAN 5.5C "Tests"). Offline only: fake SDK client, no model
call, API key or network. **Not included:** replay loading/rendering (Phase 6C), trace
persistence or export to disk, and 5.5D. No DB migration; no commit/push.

- **Trace envelope (new `veylattice/privacy/trace.py`).** `build_trace_envelope` produces a
  `private_local`, `exact`-fidelity envelope with the frozen fields (`schema_version`,
  `projection_version`, `dataset_version`, `policy_version`, `model`, `mode`, `capture_time`,
  `fidelity`, ordered approved `messages`, `usage`) plus a `visibility` label. Live mode only;
  only `text`/`tool_use`/`tool_result` blocks under `user`/`assistant`; chain-of-thought blocks,
  header/credential/alias-map keys, `sk-ant-` credential shapes and the run's canonical ids
  **fail closed** (`TraceSanitisationError`, message never echoes content).
  `export_trace_envelope` derives a **separate** export (private capture untouched) with model
  prose withheld, labelled `redacted_non_exact`.
- **Capture wiring (narrow change to `veylattice/agent.py`).** `InvestigationResult` gains an
  optional, defaulted `privacy_trace` (in memory only; not persisted). A gated live run
  re-validates its transcript against the run's own gate, then builds the envelope with the
  alias map's canonical values + request id as forbidden values. No trace for inactive
  boundaries (offline/sample/replay), for `PRIVACY_BLOCKED` runs, or when sanitisation fails.
  New injectable UTC `wall_clock`. `AliasMap.canonical_values()` added for local leak checks.
- **Tests (+57).** `tests/test_privacy_trace.py` (envelope fields, copy semantics, structural/
  key/credential/canonical rejection, live-only, usage, version ids, export separation and
  labelling). `tests/test_privacy_live_matrix.py`: a generic fake-SDK model that sees only gated
  content drives **all eight original cases** to their oracle outcome with VERIFIED receipts
  (FIN-004 escalation preserved, injection lines absent); per-case canaries (canonical ids,
  names, approver/manager ids, subject, request text, raw tool-error text) absent from every
  body and trace; exact private trace per case; UI live mode gated with `discovery_enabled` on
  and off; `run_live_smoke` gated; gate block → `privacy_blocked`, zero SDK calls for the blocked
  body, no retry, no trace, no payload in the message; offline double keeps the v1.1 first turn;
  sample/replay build no transport and no trace.

### Phase 5.5C.3 — outbound projection wiring + last-outbound gate (2026-12-06, ACCEPTED with 5.5C)
Third slice of the v1.2 outbound privacy boundary, completing the always-on live path: the
typed projection is now **wired** into the live message flow and the **last-outbound gate** is
enforced inside the live transport (PRIVACY §2/§5; ARCHITECTURE §5, §4.9 / finding 4/5). No
model call, API key or network — a **fake SDK client** captures the exact `messages.create`
kwargs (the provider request body, not raw HTTP bytes). Activation is keyed to the live
transport's gate, so **offline/sample/replay are byte-identical to v1.1** (no gate, no alias
map → raw v1.1 first turn, no validation). No DB migration; no commit/push. **Deliberately out
of this slice:** the versioned trace envelope (`trace.py`) and the flag-off/always-on test
matrix beyond the live path exercised here (later 5.5C / 5.5F).

- **Outbound projection wired (narrow change to `veylattice/agent.py`).** In live mode the first
  turn is built **directly from the typed `project_case` DTO** (`_projected_user_message`) —
  never the raw v1.1 message redacted — so canonical ids become run-scoped aliases and the
  untrusted `request_text`/`subject`/`department` are excluded by construction (FIN-004
  injection cannot cross). Every dispatched `ToolResult` is projected via `project_tool_result`
  before it is appended to the transcript; a result with no projection rule **fails closed**
  (`PRIVACY_BLOCKED`, zero further provider calls), never an unprojected leak. The per-run
  `AliasMap` the projection mints is the **same** map the inbound translator (5.5C.2) resolves.
- **Last-outbound gate (new `veylattice/privacy/outbound_gate.py`).** `OutboundGate` validates
  the **complete** final SDK body — system prompt, tool schemas, every `user` block (projected
  first turn + every projected `tool_result`) and every `assistant` block (model text and
  model-produced `tool_use` arguments) — on **every** `messages.create`. App-origin content is
  registered as the projection builds it; provider-origin content is trusted only as **exact,
  digest-registered** response blocks for the same run. Any unapproved/unregistered part fails
  the body **closed** (`PrivacyGateError` → `privacy_blocked`) **before** the SDK is called; the
  raw blocked payload is never logged. The gate is **required at live-transport construction**
  (`AnthropicTransport` always holds one; `build_live_transport` injects it) and validates only
  once the investigator engages it per run (`begin_run`); a bare transport-mechanics unit test
  leaves it inert, so the existing Phase-3 transport tests are unchanged.
- **Shared wiring (narrow change to `veylattice/ui.py`, `veylattice/agent.py`).** New
  `live_privacy_wiring(transport)` returns the transport's **own** gate + the `AliasMap` factory,
  so the investigator and transport can never disagree about whether the boundary is on. Both
  live composition sites (UI live mode and `run_live_smoke`) use it; a transport without a gate
  (a test double) leaves the boundary inert. New `FailureReason.PRIVACY_BLOCKED`.
- **Tests (+13).** `tests/test_privacy_outbound.py`: a full IT-001 live run driven entirely
  through aliases via a fake SDK still reaches `route_to_fulfilment` with a **VERIFIED** receipt
  under the gate (semantic correctness preserved); a canary audit asserting no canonical id
  (`EMP-101`/`SW-010`/`EMP-900`/`IT-001`), real identity (`Priya Nair`/`IntelliJ IDEA`) or
  untrusted request text crosses the boundary while aliases do; fail-closed on an un-projectable
  result (one call sent, next body blocked); gate accepts registered app/provider blocks and
  blocks unregistered user/assistant/system/tools/tool_choice parts and resets per run; the
  final-SDK-body kwargs (incl. `thinking`) reach the gate; and flag-off byte-identity of the
  first turn. `test_agent.py`/`test_privacy_*`/`test_phase5_review.py` re-run green.

### Phase 5.5C.2 — inbound alias translation + receipt alias rejection (2026-12-04, ACCEPTED with 5.5C)
Second slice of the v1.2 outbound privacy boundary, building on 5.5C.1 (PRIVACY §3–§4;
ARCHITECTURE §4.3, §7.4 / finding 10). No model call, API key or network. Both mechanisms are
**gated on an active run-scoped alias map**: with none bound, dispatch and finalisation are
byte-identical to v1.1 (the offline/sample/replay suite and existing behaviour are unchanged).
**Deliberately out of this slice:** the last-outbound gate in the live transport, and wiring
the outbound projection that mints the aliases (later 5.5C). No DB migration; no commit/push.

- **Run-scoped inbound translator (narrow change to `veylattice/tools.py`).** `ToolSession`
  now accepts an optional `alias_map`; when present, `dispatch` resolves aliases to canonical
  ids **before Pydantic validation and every authoritative read**, for exactly
  `get_entity.record_id`, `submit_recommendation.request_id` and every
  `findings[*].evidence_refs`. The observed-ledger and exact-citation checks therefore still
  compare canonical values while the provider transcript stays alias-only. An unknown alias or
  a wrong-kind alias is denied with the existing `scope_denied` error; a malformed shape is left
  untouched so strict argument validation still reports `invalid_arguments`. Existing scope,
  validation, mandatory-tool-activity and retry behaviour are unchanged.
- **Receipt alias guard (narrow change to `veylattice/agent.py`).** `Investigator` accepts an
  optional per-run `alias_map_factory`. At finalisation, before the receipt is built, the
  model's `summary`/`communication_draft` are checked for **known** alias tokens; any match
  fails the investigation closed (`VERIFICATION_FAILED`, no receipt), so a projection reference
  can never enter the stored receipt. The receipt schema is unchanged; canonical evidence,
  checks and snapshot digests remain authoritative. New `veylattice/privacy/receipt.py` holds
  the `known_alias_tokens_in` detector.
- **Tests (+20).** `tests/test_privacy_inbound.py`: alias resolution at dispatch, `scope_denied`
  on unknown / wrong-kind / raw-canonical ids, `invalid_arguments` preserved, the no-alias-map
  path unchanged, a full FIN-001 investigation driven entirely through aliases (record ids,
  request id and evidence refs) that still accepts via canonical citation validation, and an
  end-to-end IT-001 agent run proving the receipt carries no alias token and that an alias
  echoed into the summary fails the run closed. `test_tools.py` + `test_agent.py` re-run green.

### Phase 5.5C.1 — approved-fact projections + in-memory typed aliases (2026-12-04, ACCEPTED with 5.5C)
First slice of the v1.2 outbound privacy boundary (the two independent primitives the rest of
5.5C builds on), transcribing the frozen contracts (PRIVACY §2–§4; ARCHITECTURE §4.2–§4.3, §5,
§7.4–§7.5). **Pure building blocks** — no model call, API key or network; nothing is wired into
`agent.py` or `tools.py` yet. **Deliberately out of this slice:** the inbound alias translator
before Pydantic dispatch, the last-outbound gate in the live transport, and the trace envelope
(later 5.5C). No existing file changed; no v1.1 fixtures/oracle/policy/docs modified; no DB
migration; no commit/push.

- **In-memory typed aliasing.** New `veylattice/privacy/aliasing.py` — `AliasMap` mints
  **random ≥128-bit** (`secrets`) typed tokens per investigation, keeps a both-direction
  `alias ↔ canonical` map **in memory only** (never persisted, never emitted), is stable within
  a run and fresh across runs, and resolves an alias only under its own `AliasKind` (unknown
  alias / kind mismatch → `AliasScopeError`, code `scope_denied`).
- **Positive-allowlist projections.** New `veylattice/privacy/projections.py` —
  `project_case` (initial facts from trusted inputs only; untrusted `request_text`,
  `subject`, `department` excluded by construction), `project_entity` (seven record types;
  names, bank/tax ids, approver identity excluded; ids aliased), and `project_tool_result`
  (every success **and** every error). The policy `observed`/`expected` strings and the raw
  error messages (which embed canonical ids) are **not** forwarded; evidence refs become `ev_`
  aliases. Unknown type/tool/error-code, a drifted record field, or an unexpected error extra
  **fails closed** (`ProjectionError`). `PROJECTION_VERSION = "1"` frozen for the later trace
  envelope.
- **Tests (+27).** `tests/test_privacy_aliasing.py`, `tests/test_privacy_projections.py`:
  token entropy, within-run stability, cross-run freshness, kind-scoped resolution; and —
  against the real fixtures and dispatched tool results — name/identity exclusion, evidence
  aliasing, alias consistency between the case and the retrieved record, fail-closed paths, and
  a **FIN-004 canary** asserting the embedded prompt injection and supplier name never cross the
  boundary while the structured finance facts are preserved.

### Phase 5.5B — synthetic dataset + local discovery engine (2026-12-04, ACCEPTED — independent re-review PASS)
First runtime slice of the v1.2 proactive-discovery extension, transcribing the frozen
contracts (ARCHITECTURE §7, §4.5) to code. **Offline only** — no network, no API key, no
model call anywhere. The discovery feature stays **disabled by default**
(`discovery_enabled=False`); the v1.1 offline/sample/replay suite is unchanged and green. No
v1.1 fixtures, oracle, policy definitions or frozen documents were modified; no DB migration;
no commit/push. Awaiting the owner's 5.5B scan-correctness + manifest-independence gate before
5.5C.

- **Seeded synthetic dataset.** New `veylattice/discovery/generator.py` deterministically
  generates ~10,000 fictitious source records (documented counts: 400 suppliers / 3,000
  purchase orders / 5,000 invoices / 1,600 invoice-history entries). Same
  `(seed, version, reference_date)` → byte-identical JSON, same `content_hash`, same
  `dataset_version` (`<label>+<hash[:16]}>`). The pinned dataset and an **independent truth
  manifest** are written to **separate** files under `data/synthetic/`; the manifest (planted
  anomaly / near-miss labels) is isolated from every scan input exactly as the oracle is.
- **Amount-discrepancy detector (the vertical slice).** New `veylattice/discovery/detectors.py`
  flags an invoice whose amount is **not equal** to its linked purchase order by exact
  integer-minor-unit comparison — the v1.1 `FIN_AMOUNT_MATCH` semantics, **no invented
  tolerance**. A missing PO is excluded (separate escalation branch). A finding is marked
  `supported` only after the **unchanged** v1.1 policy engine proves on canonical records that
  the amount mismatch is the *decisive* failure (outcome `request_clarification`, finding 8);
  otherwise it stays a lead. Scanning is a single indexed linear pass (no all-pairs, no
  per-row model call). No statistical detector is built (deferred to post-5.5F).
- **Finding contract + frozen fingerprint.** New `veylattice/discovery/findings.py` defines the
  immutable `Finding` model and the SHA-256 fingerprint over canonical JSON of
  `{fingerprint_schema_version, dataset_version, detector_id, detector_version, domain,
  category, stable_source_key, sorted evidence identities}` — `dataset_version` included so a
  re-scan can never overwrite a historical finding.
- **Versioned discovery store.** New `veylattice/discovery/scan_store.py` holds the **separate**
  discovery database (`.runtime/veylattice_discovery.db`) with its own schema version and
  fail-safe open/verify/**reject-foreign** path, independent of the untouched v1.1
  `open_database`. Tables: immutable `datasets` registry, `scans`, immutable `findings`
  (upsert-by-fingerprint), `scan_findings` membership. No alias table, no generated-case
  binding table yet (5.5C/5.5D). `ScanStore` provides dataset registration (idempotent;
  content-hash conflict rejected), scan recording, and filtered reads.
- **Config.** `veylattice/config.py` adds the `discovery_enabled` flag
  (env `VEYLATTICE_DISCOVERY_ENABLED`, default `False`), a discovery-DB path setting, and a
  `synthetic_data_dir()` helper. No behavioural change when the flag is off.
- **Tests (+36).** `tests/test_discovery_generator.py`, `tests/test_discovery_detectors.py`,
  `tests/test_discovery_store.py`: deterministic generation, documented counts, manifest
  isolation, exact-equality detection, missing-PO exclusion, benign near-misses, supported-vs-
  lead precedence, fingerprint stability, foreign-DB rejection, upsert idempotency, and the
  flag-off default.

  **Independent 5.5B review corrections (2026-12-04, four accepted findings; +8 regression
  tests).** (1) `ScanStore.record_scan` now recomputes each finding's fingerprint and
  `finding_id`, requires the finding's dataset/detector binding to equal the scan, rejects
  duplicate inputs, and compares every immutable field explicitly on conflict (no
  `INSERT OR IGNORE`). (2) `register_dataset` recomputes the content hash and derived
  `dataset_version` from the records (via `generator.recompute_identity`) instead of trusting a
  claimed hash, and compares all immutable registry metadata on re-registration. (3)
  `verify_discovery_schema` now checks exact columns, declared types, nullability, primary keys,
  UNIQUE constraints and foreign-key definitions — a look-alike DB with only the right table
  names is rejected. (4) The inactive-supplier truth cohort now uses a purchase order genuinely
  owned by its (inactive) supplier, so supplier status is the sole additional policy failure; a
  generation-time assertion enforces this, and the pinned `data/synthetic/` artifacts were
  regenerated (`dataset_version` changed). Full suite: **401 passed** (357 v1.1 + 44 discovery);
  Ruff + format clean.

### Phase 5 — independent-review corrections (2026-12-03)
Independent Codex review of the Phase 5 UI (`41f1df4..d266539`) returned **FAIL** (2 high, 5
medium, 1 low). All eight findings were corrected under owner authorisation. The accepted
visual baseline, backend state machine, receipt/approval guarantees and synthetic/live/replay
distinctions are unchanged; **no schema migration** (existing databases open unchanged); no
new dependency; no live/paid API call; no credential inspection; no commit/push; no frozen
v1.1 document modified. Full record: `docs/reviews/PHASE_5.md`; summary in
`docs/HANDOVER.md` §3b–§3c.

- **H1 — credential resolution.** One authoritative resolver `config.resolve_api_key()` /
  `config.api_key_available()` with documented precedence (process environment over `.env`)
  now drives **both** live-availability and transport construction, so they can no longer
  disagree. Added a `VEYLATTICE_ENV_FILE` override so tests isolate the `.env` source. The raw
  key is never logged, echoed or stored.
- **H2 — run provenance.** Each run's mode is persisted immutably in the append-only
  `investigation_started` audit event (`{"run_id","mode"}`) — no schema change. New
  `InvestigationService.run_provenance(run_id)`; the receipt mode chip and execution tab now
  render by the run's own mode, not the app's current mode. Legacy runs without a recorded
  mode read `unknown` and are never relabelled.
- **M1 — receipt verification.** New `InvestigationService.verify_current_receipt()`
  re-verifies the persisted receipt against authoritative evidence (reusing
  `approvals.verify_persisted_receipt` + the independent digest) before the UI shows
  "Verified"; otherwise it shows "Unverified". Display-only — approval-time re-verification is
  unchanged and still refuses tampered receipts.
- **M2 — safe and exception-safe execution traces.** Added run-level filtering to the Audit
  view. The Execution tab renders **safe argument and result summaries built only from a
  successfully dispatched `ToolResult`'s approved content** — never from raw model arguments.
  Raw record identifiers are omitted; typed error codes map to **fixed descriptions**
  (`_ERROR_DESCRIPTIONS`) so a raw error message can never echo model input; a rejected call
  has no argument summary; `submit_recommendation` shows only the canonical policy-derived
  `outcome`/`proposed_action` enums (never `severity`/`summary`/`communication_draft`);
  `get_entity`/`get_related_records` show only a known `record_type`. `_trace_args`/
  `_trace_detail` are **total and exception-safe** — this removes the `TypeError` that a
  malformed `submit_recommendation` with `findings: 7` used to raise while building the trace.
  An unrecognised (model-controlled) tool name is sanitised to `(unrecognised tool)` at the
  `SafeToolEvent` boundary. `invalid_arguments` responses and the model retry path are
  unchanged. **No persistence/trace-contract change**; reopened/historical runs are honestly
  labelled *"unavailable (not retained)"*; sample mode keeps an empty trace. *(Second
  corrective round, 2026-12-03, after an independent review reproduced sensitive-text
  disclosure and the `findings: 7` crash.)*
- **M3 — service boundary.** `SampleInvestigator` moved to a new backend module
  `veylattice/sampling.py`; added narrow service read accessors (`list_requests`,
  `get_request`, `case_evidence`) so the UI no longer orchestrates investigations or imports
  `policies`/`canonical_evidence` directly.
- **M4 — untrusted identifiers in Markdown.** Untrusted identifiers (supplier, purchase-order,
  employee, manager, software) are no longer interpolated into Markdown backtick code spans
  (which a backtick could break out of). A codebase-wide sweep found other untrusted values
  (request subject, department, record identifiers, check observed/expected/reference cells,
  key-detail values, audit summary) placed into Markdown sinks via HTML-only escaping. All now
  pass through one neutraliser `_safe_inline` (HTML-escape `< > & " '` **and** numeric-entity-
  encode every Markdown-significant inline character), with `_safe_id` wrapping identifiers in a
  neutralised monospaced `.vl-id` span — inert in both Markdown and raw-HTML zones with no
  backslash artefacts, preserving the accepted design. Model prose stays literal `st.text`; the
  draft stays a disabled text area. The backslash-based `_escape_md` was removed. *(Second
  corrective round, 2026-12-03.)*
- **M5 — theme default.** Dark is the default theme (owner-approved deviation from frozen
  v1.1), with the native user-selectable light theme retained. Recorded as a narrow deviation
  in `docs/reviews/PHASE_5.md` and `docs/HANDOVER.md` §3c; the frozen specification is not
  modified.
- **L1 — CSS compatibility.** Documented the pinned-Streamlit internal-selector risk above
  `_LAYOUT_CSS` (functional behaviour never depends on those selectors). No redesign.
- **Tests.** Targeted regression tests per finding (`tests/test_phase5_review.py`), plus
  `tests/test_agent.py` with M2 adversarial reproductions (the `findings: 7` crash+retry and a
  hostile-tool/out-of-scope no-leak case) and M4 actual-rendering-path tests driving the record
  panels with hostile identifiers (backticks, Markdown links, remote images, HTML); the 330
  pre-existing tests are preserved. `uv run pytest` = **357 passed**; Ruff lint and format
  clean. Changed: `veylattice/{agent,config,service,ui}.py`, new `veylattice/sampling.py`,
  `tests/{test_phase5_review,test_agent,test_ui}.py`, `.streamlit/config.toml` (comment),
  `docs/reviews/PHASE_5.md`, `docs/HANDOVER.md`.

### Correction (2026-12-02) — live-execution record
Documentation-only correction. Earlier entries below (Phase 3 and Phase 3C) stated that no
live/paid API call had been made; those statements were accurate at the time each entry was
written but are now **superseded by fact**. A successful owner-authorised **single-case live
smoke** was performed during Phase 3: case **IT-001**, run
`ca97fd242eff409491defafaed63d966`, model `claude-haiku-5-5`, status `SUCCEEDED`,
`route_to_fulfilment`, receipt **verified**, 5/5 checks, 3 model attempts / 7 tool
invocations, 6.474 s, est. **USD 0.001763**. This is a **single-case smoke** and is distinct
from the **outstanding full eight-case live evaluation** (Phase 6), which has not been run.
Historical entries below are left intact (not rewritten); see `docs/HANDOVER.md` §3a for the
authoritative current record.

### Phase 5 — Typography, navigation and QA refinement + privacy documentation (owner-accepted)
A focused, owner-authorised refinement on top of the **accepted visual baseline**
(`9af1142`). Codex's unfinished tracked typography changes were first backed up to a
named Git stash (`codex-phase5-typography-wip (unaccepted)`, stash commit
`9f59ac2`) and the committed `veylattice/ui.py` baseline was restored (the stash was
**not** reapplied). The accepted design, backend service boundary, state machine,
paid-call guards and synthetic/live/replay distinctions are unchanged; no backend,
dependency, fixture, oracle or frozen planning document changed; no live/paid API call
was made. Source changes are confined to `veylattice/ui.py` and `tests/test_ui.py`;
`README.md` and `docs/HANDOVER.md` additionally document production privacy
considerations (see below).

- **Navigation — sidebar.** The sidebar **Requests** button now always returns to the
  main request queue: each sidebar navigation click clears the open-case selection
  (`selected_request`), so pressing Requests from inside a ticket no longer re-enters the
  case it was last viewing. Audit trail and Evaluation already ignore that selection; the
  fix makes all three deterministic.
- **Navigation — fixed-header clipping.** The breadcrumb and back control on the case
  workspace were being clipped behind Streamlit's fixed header. The layout now neutralises
  the header background and reserves top space in `.block-container` (padding-top raised
  from 1.75rem to 4rem) so the breadcrumb/back control always clears the header.
- **Typography.** Preserving the accepted design (no redesign, still responsive
  rem/clamp sizing — not fixed-pixel), type sizes were raised into the requested ranges:
  page headings 32–36px (`clamp(2rem, 2.4vw, 2.25rem)`), recommendation titles ~23px,
  section headings ~19px, body ~15.5px, tables/navigation ~14–15px, KPI values ~30px,
  KPI/mini labels ~13–14px, badges/metadata ~12.5px, audit numbering ~13px. Line-heights
  were added to body, subtitle, table, recommendation, audit and KPI text for readability,
  and the secondary (`--vl-muted`) text token was strengthened for contrast in both
  themes (light `#71717A`→`#55555E`, dark `#A3A3A3`→`#B4B4B4`). A minor flex fix stops the
  mode-note symbol from squishing.
- **Tests.** Added navigation regression tests: the sidebar Requests button and the
  in-workspace back control each return to the queue from every request state (new,
  awaiting review, resolved, rejected, failed); a cross-view round trip (case → Audit →
  Requests) shows the queue, not a stale case; and a guard that the layout reserves space
  for the fixed header. Existing interaction/lifecycle/mode-guard assertions are unchanged
  and not weakened.
- **Production privacy considerations (documentation only).** Added a "Production privacy
  considerations" section to `README.md` and outstanding tasks to `docs/HANDOVER.md`,
  recording the current posture (exclusively synthetic data; request-scoped least-privilege
  tool access; no unrestricted DB/filesystem/shell/network access by the runtime model;
  local storage, but authorised investigation context is transmitted to Anthropic in live
  mode), the key limitation (request scoping does not guarantee field-level confidentiality
  or sensitive-data redaction), and proposed production mitigations (field-level
  allowlisting/data minimisation; redaction/pseudonymisation; outbound data classification
  and a privacy gateway; authentication and RBAC; organisation-approved or locally hosted
  inference; encryption and retention policies). A focused outbound-payload privacy audit
  is recorded for Phase 6 and release-documentation coverage for Phase 7. No privacy
  infrastructure was implemented and the frozen specification is unchanged.
- **Actual verification (2 Dec 2026).** `uv run ruff check .` and `uv run ruff format
  --check .` pass; the full `uv run pytest` exits 0 with **330 passed** (18.19s), of which
  `tests/test_ui.py` is **25 passed**. A real local `streamlit run` in sample mode over an
  isolated temporary database started cleanly and served HTTP 200 with no server-side
  errors. No automated browser was available in the implementing session, so automated
  visual verification was not performed; the owner subsequently **visually and functionally
  accepted** the typography and navigation refinements. No live/paid API call or credential
  access. The backup stash (`codex-phase5-typography-wip (unaccepted)`) is retained;
  independent Phase 5 engineering review remains pending.

### Phase 5 — User interface + visual refinement (OWNER-ACCEPTED BASELINE)
The complete Streamlit interface over the accepted Phase 1–4 backend, followed by the
owner-authorised visual refinement after the first implementation failed visual
acceptance. The UI retains the existing service boundary, state machine, paid-call
guards and all synthetic/live/replay distinctions. No backend service, dependency,
fixture, oracle or frozen planning document changed; no live/paid API call was made.

- **Application shell.** Replaced radio-button navigation with compact native sidebar
  buttons, a clear active state, a three-layer Veylattice brand mark/wordmark, and compact
  local-environment and run-mode indicators. The wide workspace now uses up to 1560px
  instead of the previous 1180px cap.
- **Requests.** Replaced the metric strip and spreadsheet dataframe with designed KPI
  cards and a structured investigation queue. Search, department and status filters are
  integrated; IDs use monospace; finance and IT cases have distinct restrained chips;
  every case keeps a native, rerun-safe Open action.
- **Decision Receipt.** Reworked the signature feature into a prominent verified
  recommendation band with allowed/proposed-action comparison and strongly differentiated
  native Approve recommendation / Reject controls. The Overview uses a compact policy
  table, trusted key details, four-up coverage summary, reviewable AI summary/draft and
  provenance; Evidence uses a compact escaped ledger; Execution retains actual trace and
  usage reporting. Overview / Evidence / Execution remain native Streamlit tabs.
- **Audit and Evaluation.** Replaced spreadsheet/alert defaults with a structured audit
  activity feed, meaningful empty states and unmeasured planned-metric cards. Evaluation
  remains honestly **not run**; no activity or metric is fabricated.
- **Themes and presentation safety.** Native light/dark selection is preserved. Escaped
  presentation-only HTML and controlled CSS use CSS `light-dark()` against Streamlit's
  real `color-scheme`, applying the specified canvas/panel/elevated/border/text/accent
  tokens in both themes. All state-changing interactions remain native Streamlit widgets.
- **Rerun safety.** Browser inspection exposed and corrected a Streamlit hot-reload edge
  case where cached evidence objects could outlive their imported class identity. Evidence
  presentation now discriminates by the trusted receipt workflow/field shape, so a code
  rerun cannot misroute finance evidence into the IT renderer.
- **Tests.** The existing 13 offline `AppTest` interaction tests were updated for the new
  presentation structure without weakening lifecycle, rerun, approval/rejection, retry,
  mode-guard, receipt or audit assertions.
- **Actual verification (2 Dec 2026).** `uv run ruff check .` and `uv run ruff format
  --check .` pass; the full `uv run pytest -q` exits 0 with **318 tests collected/passed**;
  focused `tests/test_ui.py` is **13 passed**; `uv lock --check` passes; no dependencies
  changed. A real local `streamlit run` used an isolated temporary sample database.
  Headless Chrome at 1920×1080 inspected Requests, Audit trail and Evaluation in both
  themes plus the Decision Receipt; FIN-001 was opened and investigated in sample mode,
  rerun persistence was observed, and light/dark switching did not trigger another run.
  The owner accepted this visual baseline on 2 Dec 2026. Typography refinement and the
  independent Phase 5 engineering review remain pending. Not committed or pushed yet.

### Phase 4 — Independent review ACCEPTED (PASS)
The final independent review at `41f1df4` returned **PASS**: **all six findings
independently resolved** (four P1, two P2, including both residual P1-3 corrections),
**305 tests passed** (15.32s), and all reported quality gates passed. **The Phase 4
approval, audit and persistence layer is formally accepted and complete.** No source
changes in this entry (documentation only: `docs/reviews/PHASE_4.md`,
`docs/HANDOVER.md`, this changelog). The documented prototype limitations stand (local
SQLite audit is not tamper-proof; lease-based recovery; the receipt digest is tamper
evidence, not a security boundary). **Phase 5 (UI) is ready to begin on owner
authorisation.** No live/paid API call has been made.

### Phase 4 — Residual review correction (Codex re-review of c76cb67)
The independent re-review of `c76cb67` confirmed **five of six findings fully resolved**
(P1-1, P1-2, P1-4, P2-1, P2-2) with 297 tests passing, and required **one residual
correction** (now applied, awaiting independent verification). Scope limited to the
single defect; the five resolved findings were not modified; no new dependencies, no
frozen-doc/fixture/oracle changes, no live/paid call.
- **P1-3 residual (`veylattice/repository.py`):** `open_database` previously treated a
  `user_version`-0 database with none of our tables as "fresh" and would initialise over
  it — so a **foreign** database holding unrelated schema objects could be written to.
  It now initialises in place only a **genuinely empty** database (new
  `_database_is_empty`: no user-created tables, indexes, triggers or views, ignoring only
  SQLite's reserved `sqlite_`-prefixed objects), still initialises a fresh `:memory:`
  database, verifies a legacy/current Veylattice database, and otherwise **rejects an
  unversioned foreign database before any write**, preserving its bytes exactly. A
  follow-up re-review flagged that the emptiness check's `LIKE 'sqlite_%'` wildcard-
  matched legitimate `sqliteX`/`sqlitebackup` foreign objects (treating such a database
  as empty); it now uses `GLOB 'sqlite_*'` (literal underscore), so only genuinely
  reserved `sqlite_` objects are ignored.
- **Tests (+8):** `tests/test_phase4_review.py` — a foreign database with a sentinel row
  rejected and preserved; foreign non-table schema objects (index/view) without our
  tables rejected; byte-for-byte preservation of a rejected database; non-reserved
  `sqliteX`-prefixed tables/indexes/views/triggers treated as foreign (rejected and
  byte-for-byte preserved) while reserved `sqlite_` objects (e.g. `sqlite_sequence`)
  still permit fresh initialisation; and fresh empty-file, `:memory:`, and
  supported-legacy (`user_version` 0) controls.
- Verification: `uv run ruff check .` and `uv run ruff format --check .` pass; `uv run
  pytest` = **305 passed** (297 prior + 8); `uv lock --check` unchanged; `git diff
  --check` clean. **Stopped at the Phase 4 review gate; not committed.**

### Phase 4 — Independent review corrections (Codex)
Corrections for six findings (four P1, two P2) from the independent Codex review of
`dbbfd06..2b07583` (see `docs/reviews/PHASE_4.md`). Codex confirmed 276 passing tests,
all eight canonical investigations and approvals, transaction rollback and the
at-most-one-execution guarantee, but found reproducible defects. All six were corrected
under owner authorisation within Phase 4 only; no new dependencies, no frozen-doc/
fixture/oracle changes, no UI or evaluation-runner work, no live/paid call, no
credentials read. Independent verification remains pending.
- **P1-1 — persisted receipt integrity (`approvals.py`, `service.py`):** the receipt is
  now bound to the actual persisted investigation (`run_id`/`request_id`) at storage and
  approval (forged run ids rejected); a canonical SHA-256 receipt digest is persisted
  independently in the success audit event and re-checked before approval (tamper
  evidence, not a security boundary); and approval re-verification reconstructs evidence
  **canonically from the snapshot** (`canonical_evidence`, a `RetrievalLedger` replay)
  instead of from the receipt's own ledger, so `verify_receipt` genuinely rejects forged
  evidence/**source** fields rather than comparing the receipt to itself.
- **P1-2 — recovery and stale finalisation (`service.py`, `repository.py`):**
  finalisation is now compare-and-set against the expected running status and request
  state (`finish_investigation_cas`, `compare_and_set_request_state`), so a stale/
  abandoned run can never become successful (`StaleFinalisationError` on a lost race);
  recovery reclaims a running run only once its lease (`RECOVERY_LEASE_SECONDS`, > the
  120s deadline) has expired, preserving genuinely active runs — a minimal cross-process
  ownership mechanism for the local app.
- **P1-3 — schema compatibility (`repository.py`):** an existing database is verified
  **before** any schema write; `verify_schema` checks columns, NOT NULL, the primary
  key, UNIQUE constraints and foreign keys via PRAGMAs and validates an explicit
  `PRAGMA user_version` (`SCHEMA_VERSION`); incompatible or unknown-version databases are
  rejected and never modified, reset or deleted.
- **P1-4 — sensitive failure information (`service.py`):** only a bounded, whitelisted
  failure classification is persisted (`SAFE_FAILURE_REASONS`); raw exception/provider
  messages (which could carry credentials, paths or response content) are never written
  to investigation or audit records.
- **P2-1 — final Decision Receipt projection (`service.py`):** `final_receipt` projects
  the authoritative persisted decision state and audit event ids onto a copy of the
  receipt without mutating the stored receipt, preserving its integrity re-verification.
- **P2-2 — concurrent decision handling (`approvals.py`):** expected `UNIQUE(run_id)`
  races translate to `AlreadyDecidedError` and busy/locked databases to
  `ConcurrencyError` (after rollback); unrelated integrity errors are not concealed.
- **Tests (+21):** `tests/test_phase4_review.py`, one or more reproducing each finding
  and asserting the fix (forged source/run-id/digest, lease recovery vs active runs,
  stale finalisation, retry overlap, schema version/unique/foreign-key/verify-before-
  write, secret-bearing failures, decision projection, UNIQUE/busy/unrelated-error
  translation and an approval/rejection race).
- Verification: `uv run ruff check .` and `uv run ruff format --check .` pass; `uv run
  pytest` = **297 passed** (276 prior + 21); `uv lock --check` unchanged; `git diff
  --check` clean. **Stopped at the Phase 4 review gate; not committed.**

### Phase 4 — Approval and audit (IMPLEMENTED; awaiting review gate)
The persistence, state machine, human-decision and audit layer. Implements only the
authorised Phase 4 requirements; no UI (Phase 5), no evaluation runner (Phase 6), no
new dependencies, no external actions and no live/paid API call. The existing SQLite
schema and the accepted Phase 3 `Investigator` are integrated unchanged — `models.py`,
`policies.py`, `agent.py` and `tools.py` are **not modified**. Frozen planning docs,
fixtures and the oracle are unchanged; no credentials were read.

- **Persistence foundations (`veylattice/repository.py`, +~200).** Fail-safe schema
  compatibility check (`verify_schema`, `IncompatibleDatabaseError`; wired into
  `open_database`, which now closes and raises on a mismatched pre-existing database
  rather than operating on or deleting it); a `transaction()` context manager
  (commit-on-success / rollback-on-exception) for atomic multi-row writes; and *dumb*
  row primitives for the `requests`/`investigations` tables
  (`get_request_row`, `set_request_state`, `insert_investigation`,
  `finish_investigation`, `get_investigation`, `running_investigations`,
  `current_run`) plus the investigation-status vocabulary constants. These primitives
  carry no business policy.
- **Append-only audit (`veylattice/audit.py`).** `record_event`/`read_events` over the
  `audit_events` table (insert-only; read ordered by append id and filterable by
  case/run), the `AuditEvent` row type, and the event-type vocabulary. Structured
  detail is stored as compact JSON controlled by the app — never model prose used as
  instructions.
- **Approval / rejection (`veylattice/approvals.py`).** `approve`/`reject` services
  with: authoritative re-verification of the **persisted** receipt before every
  approval (`verify_persisted_receipt` → `policies.verify_receipt`, with typed
  evidence rebuilt from the authoritative snapshot + the receipt's own retrieval
  ledger via `reconstruct_evidence`; the stored `verification_status` is never
  trusted); recording of the **canonical** simulated action only (the deterministic
  allowed outcome from trusted code, with a simulated payload and no external effect);
  atomic decision + action + audit + state change in one transaction; and duplicate/
  concurrent prevention (an `AWAITING_REVIEW` + current-run precondition, plus the
  `UNIQUE(run_id)` constraints on `decisions` and `simulated_actions` as the hard DB
  backstop). Rejection records a decision and an audit event only — never an action.
- **Orchestration + state machine (`veylattice/service.py`).** `InvestigationService`
  (the sole entry the UI will call) seeds requests idempotently, recovers abandoned
  runs on startup (any `running` investigation → `abandoned`, its request → `FAILED`),
  enforces the legal request state machine (`NEW→INVESTIGATING`,
  `INVESTIGATING→AWAITING_REVIEW|FAILED`, `AWAITING_REVIEW→RESOLVED|REJECTED`,
  `FAILED→INVESTIGATING` retry; `RESOLVED`/`REJECTED` terminal) and the
  one-investigation-at-a-time rule, runs one bounded investigation via the injected
  `Investigator` with **no DB lock held during the model loop**, and persists the
  honest outcome atomically (success → `AWAITING_REVIEW` + verified receipt; any
  failure, including an unexpected investigator exception, → `FAILED` with the typed
  reason, so a run is never left dangling as `running`).
- **Tests (+24).** `tests/test_service.py` (11): success/failure transitions, retry
  with a new run, invalid-state rejection, one-at-a-time guard, restart recovery,
  unexpected-error recording, persistence across reopening, and incompatible-database
  fail-safe (data preserved). `tests/test_approvals.py` (13): approve records
  decision+action+audit and resolves; reject records a decision+event only; state/
  stale-run/duplicate/pre-existing-decision guards; the `UNIQUE(run_id)` DB backstop;
  tampered-outcome and tampered-fixture-hash receipts refused; transaction rollback
  leaves no partial decision; all eight cases approve with the canonical action; and a
  **genuine end-to-end** run of the real `Investigator` (offline scripted transport) →
  approve → simulated action.
- Verification: `uv lock --check`, `uv run ruff check .`, `uv run ruff format --check .`
  pass; `uv run pytest` = **276 passed** (252 prior + 24); `git diff --check` clean
  (only benign LF→CRLF notices on Windows). No live/paid API call; no secret access or
  logging; no external mutations. **Stopped at the Phase 4 review gate; not committed
  (awaiting owner approval).**

### Phase 3 — Independent offline review ACCEPTED (PASS)
The independent reviewer re-verified the corrections at `e540080` and returned
**PASS FOR LIVE VERIFICATION**: all eight findings independently resolved (four P1,
three P2, one P3), **252 tests passed** (5.28s), all eight canonical scenarios passed,
all quality gates passed, and no material regressions. The **offline engineering
review of Phase 3 is accepted.** No source changes in this entry (documentation only;
`docs/reviews/PHASE_3.md`, `docs/HANDOVER.md`, this changelog). **Phase 3 final
acceptance remains pending live verification** — an owner-authorised paid
synthetic-case smoke test; no live/paid API call has been made.

### Phase 3 — Residual review corrections (Codex re-review of 050469f)
A targeted independent re-review of `050469f` confirmed **six of eight findings
resolved** (all four P1, plus P2-2 and P3-1), 236 tests passing and all eight
canonical scenarios correct, and required **two residual corrections** (now applied,
awaiting independent verification). No dependencies/workflows/features added; frozen
planning docs, fixtures and the oracle unchanged; no live/paid call; the six resolved
findings were not modified.
- **P2-1 residual (`veylattice/tools.py`):** a finding's evidence-reference set must
  now **equal** its cited check's canonical evidence set (was: be a subset), so
  missing, partial, extra and unrelated citations are all rejected; the empty-set
  rule (an empty canonical set admits only an empty citation) is preserved.
- **P2-3 residual (`veylattice/agent.py`):** reported usage is validated by a shared
  `_validate_usage` **before** it is accumulated (previously validated only after
  accumulation at the boundary), and the check now rejects negative, string **and
  boolean** token counts (`bool` is an `int` subclass and was previously accepted).
  Malformed usage yields `malformed_response` with no dispatch, no uncaught exception
  and no contaminated accounting; valid usage on a late response is still accounted
  and deadline enforcement is unchanged.
- **Tests:** +16 across `tests/test_tools.py` (exact-equality finding evidence —
  exact/order-independent/missing/partial/extra/unrelated, and empty-canonical accept)
  and `tests/test_agent.py` (malformed usage — negative/string/boolean/float — at the
  orchestration and SDK-adapter boundaries, no-dispatch and uncontaminated accounting,
  and valid-usage-on-late-response accounting).
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`,
  `uv run ruff format --check .` pass; `uv run pytest` = **252 passed** (236 prior +
  16); `git diff --check` clean; all eight canonical outcomes still match the
  unchanged oracle. Independent verification of these two residual corrections remains
  pending.

### Phase 3 — Independent review corrections (Codex)
Corrections for eight findings (four P1, three P2, one P3) from the independent
Codex review of `019057a..4c6537a` (see `docs/reviews/PHASE_3.md`). Codex confirmed
212 passing tests, all eight canonical scenarios and offline SDK request
serialisation, but found reproducible defects allowing verified success without
mandatory policy activity and allowing several execution limits to be exceeded. No
dependencies/workflows/features added; frozen planning docs, fixtures and the oracle
unchanged; no live/paid call; no credentials read.
- **P1-1 — mandatory policy + validation activity (`tools.py`, `agent.py`):**
  `ToolSession` tracks a successful `get_policy` and binds a successful
  `validate_request` to the current retrieval-ledger revision (new
  `RetrievalLedger.revision`). `submit_recommendation` rejects a submission with
  `policy_not_retrieved` or `validation_not_current` until the policy is retrieved
  and validation is current (invalidated by later retrieval); the agent finaliser
  re-checks both before building the receipt.
- **P1-2 — investigation-wide transient retry (`agent.py`):** the single transient
  retry is counted on `_RunState` and consumed across the whole investigation, not
  renewed per model turn.
- **P1-3 — deadline enforcement (`agent.py`):** the overall deadline is rechecked
  after each provider return, between tool dispatches, and before/after receipt
  construction; an expired investigation returns `deadline_exceeded` with no receipt.
- **P1-4 — tool budget + terminal submission (`agent.py`):** a response overflowing
  the remaining tool budget fails (`tool_invocations_exhausted`, no receipt) with
  precedence over an in-response acceptance; after an accepted submission every
  subsequent block is rejected without dispatch.
- **P2-1 — finding-specific evidence (`tools.py`):** each finding's evidence
  references are validated against its cited check's canonical evidence set (with an
  explicit empty-set rule), not a global set.
- **P2-2 — SDK error classification (`agent.py`):** `_classify_sdk_error` uses the
  installed SDK taxonomy (`APIConnectionError`/`RetryableError`/`InternalServerError`
  isinstance, plus HTTP 408/409/429/5xx) so timeouts, conflicts and retryable errors
  are transient; the single investigation-wide retry is preserved.
- **P2-3 — malformed responses (`agent.py`):** a shared `_validate_response` rejects
  non-negative/non-integer usage and missing/empty/oversized/duplicate tool-use ids,
  oversized names, non-mapping inputs and unsupported block types, at both the SDK
  adapter and orchestration boundaries, failing with `malformed_response` before
  dispatch.
- **P3-1 — provenance test (`tests/test_agent.py`):** the tautological
  self-comparison is replaced by an independent reconstruction of the expected
  retrieval statuses from the actual tool_result payloads.
- **Tests:** +24 across `tests/test_tools.py` and `tests/test_agent.py` (each finding
  reproduced and its corrected behaviour confirmed); `tests/test_tools.py`'s
  `_fully_investigate` helper now retrieves the policy (mandatory before a
  recommendation).
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`,
  `uv run ruff format --check .` pass; `uv run pytest` = **236 passed** (212 prior +
  24); `git diff --check` clean. All eight canonical outcomes still match the
  unchanged oracle. Independent re-verification remains pending.

### Phase 3C — API integration readiness (offline; no live call made)
Readiness only: the provider binding is now verified against the installed SDK and
`claude-haiku-5-5` and covered by offline adapter tests, plus a minimal
owner-triggered live smoke-test command. **No live/paid API call is made here**;
no new dependencies; no unrelated refactoring. Frozen planning docs, fixtures and
the evaluation oracle are unchanged, and all Phase 2 / 3A / 3B integrity guarantees
are preserved.
- **SDK/model compatibility verified (offline):** against `anthropic` 2.14.0 —
  `messages.create` accepts every kwarg the adapter sends
  (`model/system/messages/tools/tool_choice/max_tokens/thinking/timeout`);
  `claude-haiku-5-5` is a known model id; `thinking={"type":"disabled"}` is the
  valid `ThinkingConfigDisabledParam` (Haiku 5.5 has no separate effort create-param,
  so disabled thinking is the compatible setting); temperature/top_p/top_k are
  omitted; thinking/reasoning blocks are dropped on normalisation.
- **`build_live_transport(api_key, *, model, timeout, thinking)` (`veylattice/agent.py`):**
  constructs `anthropic.Anthropic(max_retries=0, timeout=…)` so **SDK automatic
  retries are disabled** (the loop's single transient retry is the only retry); the
  key is passed straight to the SDK and never logged or stored; `anthropic` is
  imported lazily. The `AnthropicTransport` pragmas were removed — it is now
  exercised offline via a fake client.
- **Application-local `.env` credentials (`veylattice/config.read_env_file`):** reads
  `.env` (git-ignored) with `python-dotenv` into a dict used only to pass the key to
  the SDK; the raw key is never stored in `Settings` (only `has_api_key`), echoed or
  committed.
- **Owner-triggered live smoke test (`run_live_smoke` + `format_smoke_report` +
  `main`):** `uv run python -m veylattice.agent --case <ID> --confirm-live` runs one
  investigation for one explicitly selected synthetic case and prints the actual tool
  activity, receipt verification, token usage and estimated cost. A single
  investigation may make **several** paid API requests — one per model attempt —
  bounded by the existing execution limits (up to 10 model attempts). Without
  `--confirm-live` it refuses and makes no request; without a key it errors. It never
  reads the oracle and never batches/loops *cases* (batch caps remain the Phase 6
  evaluation runner's job).
- **Offline SDK adapter tests (`tests/test_agent.py`, +18):** installed-SDK kwarg/
  model compatibility; native tool calls and tool-result messages forwarded verbatim;
  response normalisation (thinking dropped) and usage accounting incl. cache tokens;
  thinking disabled + overridable; `build_live_transport` disabling SDK retries;
  per-call timeout pass-through; provider-error classification over the real SDK
  exception classes (rate-limit/5xx/timeout/connection → transient; auth/400 →
  permanent; unknown → permanent); no silent fallback on a provider error (explicit
  failure, no receipt); application-local `.env` credentials never persisted; and the
  smoke-test CLI guard + offline wiring via an injected transport.
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`,
  `uv run ruff format --check .` pass; `uv run pytest` = **212 passed** (194 prior +
  18 new); `git diff --check` clean. No live/paid API call was made.

### Phase 3B — Offline-capable agent orchestration
Second authorised portion of Phase 3: the bounded investigation loop that drives
a Claude model through the five native tools and, on success, builds an
authoritative Decision Receipt. **Offline only** — no live API integration,
approval service, UI or subsequent phases; no paid calls; no new dependencies.
Frozen planning docs, canonical fixtures and the evaluation oracle
(`expected_results.json`, never read by the agent) are unchanged, and all Phase 2
/ Phase 3A integrity guarantees are preserved.
- **Provider-independent model interface (`veylattice/agent.py`):** a
  `ModelTransport` protocol plus normalised, SDK-agnostic `ModelRequest` /
  `ModelResponse` / `ModelUsage` / `ToolUseBlock` / `TextBlock` types. The loop
  depends only on this seam; the single provider-specific binding
  (`AnthropicTransport`) is dependency-injected and **never exercised offline**
  (its live/SDK compatibility stays unverified until an owner-authorised smoke
  test). SDK-side retries are the caller's responsibility (`max_retries=0`);
  temperature/top_p/top_k are omitted and extended thinking is disabled;
  thinking/reasoning blocks are never surfaced or stored.
- **Bounded orchestration loop (`Investigator`):** `tool_choice={"type":"auto"}`
  with genuinely dynamic dispatch of whatever tools the model selects (no
  disguised fixed sequence). Correct conversation handling — the assistant
  `tool_use` turn is appended verbatim (IDs preserved) and every call is answered
  by a corresponding `tool_result` block (`is_error` flagged), including invalid
  and budget-exhausted calls. Untrusted `request_text` is fenced as data in the
  first user turn, never merged into the trusted system prompt.
- **Investigator system prompt (`veylattice/prompts/investigator.md`):** trusted
  instructions describing the five tools and the retrieve → `validate_request` →
  `submit_recommendation` procedure. It states that request/record text is
  untrusted, that the deterministic engine (not the model) decides the outcome,
  and that absence is evidence. It contains no oracle, no expected outcomes and no
  request identifiers (asserted by tests).
- **Documented execution limits and explicit failures:** `MAX_MODEL_ATTEMPTS`=10
  (incl. retries), `MAX_TOOL_INVOCATIONS`=12 (incl. invalid), max_tokens=1024/response,
  `DEADLINE_SECONDS`=120 (per-call timeout bounded by remaining time), one
  transient retry, and a 16k conservative (chars/4, disclosed) input preflight per
  call. Termination is always explicit via a typed `FailureReason`
  (`budget_preflight_exceeded`, `model_attempts_exhausted`,
  `tool_invocations_exhausted`, `deadline_exceeded`, `provider_error`,
  `malformed_response`, `no_recommendation`, `verification_failed`) — there is **no
  silent synthetic/offline fallback** and **no free-text final success**.
- **Execution traces and usage accounting:** an ordered `ToolCallTrace` of
  observed tool calls (name, ok, duration, typed error code, safe detail — no
  chain-of-thought), cumulative `UsageAccount` across attempts (unknown usage stays
  unknown), an *estimated* (not billing-grade) cost from pricing dated 2026-11-27,
  the peak estimated input, model-attempt/tool-invocation counts and elapsed time.
- **Final verification against observed execution + receipt:** on an accepted
  recommendation the loop re-confirms the retrieval ledger is complete from
  *actual dispatch*, rebuilds typed evidence from the observed ledger (never
  `collect_case_evidence`), re-validates it, recomputes the deterministic outcome
  and requires the accepted outcome to equal it, then builds the Decision Receipt
  through the existing authoritative snapshot interfaces (`policies.build_receipt`
  with the `FixtureRepository` snapshot) and requires `VERIFIED`.
- **Tests (`tests/test_agent.py`, +30):** scripted/reactive model doubles over the
  transport seam. All eight canonical investigations succeed and reconstruct the
  oracle outcome via the agent path; trace/usage/cost accounting; evidence
  provenance from the observed ledger (FIN-004 `ABSENT` PO); dynamic `tool_choice`
  and trusted/untrusted separation; prompt-injection resistance (FIN-004 resisted
  then correctly escalated, and insisted → fails with no receipt); malformed
  response, free-text final, unknown tool and invalid-argument recovery, premature
  (incomplete) submission, unsupported/cross-workflow outcome; model-attempt,
  tool-invocation, deadline and input-budget limits; permanent and
  transient-then-retried and transient-twice provider errors; and unknown-usage
  propagation. Static assertions confirm the agent never imports the oracle or
  calls `collect_case_evidence`.
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`,
  `uv run ruff format --check .` pass; `uv run pytest` = **194 passed** (164 prior
  + 30 new); `git diff --check` clean. All eight canonical outcomes still match the
  unchanged oracle, now also end-to-end through the agent loop.

### Phase 3 — Native tool schemas, scoped dispatch and retrieval ledger (first bounded portion)
First authorised portion of Phase 3. Implements the agent's *tool surface* only;
the model/orchestration loop, provider adapter, live API integration, UI and
approval service are **not** implemented here (later Phase 3/4 portions). No
dependencies added; frozen planning docs, canonical fixtures and the evaluation
oracle (`expected_results.json`, never read by this module) unchanged. Existing
Phase 2 verification was not weakened.
- **Five native tool schemas (`veylattice/tools.py`):** exactly `get_entity`,
  `get_related_records`, `get_policy`, `validate_request`, `submit_recommendation`,
  exposed as Messages-API tool definitions via `ToolSession.tool_schemas()`,
  workflow-scoped (record-type and outcome enums narrowed to the case's workflow;
  every schema sets `additionalProperties: false`).
- **Typed tool argument validation:** strict Pydantic models (`extra="forbid"`,
  bounded string lengths and collection sizes) for every tool; malformed, missing,
  extra or oversized arguments return a typed `invalid_arguments` error with a
  sanitised message (no input echo, no stack trace).
- **Request-scoped dispatch foundations:** `ToolSession(repository, request_id)`
  holds the trusted request context (supplied by the application, never the model)
  and routes allowlisted calls to scoped repository reads and the deterministic
  policy engine. Unknown tools are denied; out-of-scope and cross-workflow
  identifiers are denied via the repository's authoritative scope (`scope_denied`);
  no shell/network/filesystem/SQL/approval tool exists; no persistent state is
  mutated and no receipt is assembled here.
- **Current-investigation retrieval ledger:** `RetrievalLedger` records only what
  the agent actually retrieved, distinguishing `RETRIEVED` / `ABSENT` (negative
  lookup) / `NO_REFERENCE` / `NOT_REQUESTED` (a required lookup never attempted —
  the previously reserved `EvidenceStatus` value is now produced). Evidence for
  evaluation is assembled from the ledger alone; `collect_case_evidence` is **not**
  used. `validate_request` returns a typed `incomplete_investigation` error naming
  the missing record categories until every required retrieval has been attempted.
- **Deterministic recommendation gate (`submit_recommendation`):** rejects a
  mismatched request, an incomplete investigation, a non-canonical or
  cross-workflow outcome/action, unknown policy references, findings citing unknown
  checks or hallucinated evidence, and any unrepresented failed/blocked check. The
  allowed outcome is recomputed from the observed evidence; the model cannot
  override trusted values. On success it returns an acceptance payload only (no
  receipt build, no state change).
- **Tests (`tests/test_tools.py`, +47):** schema shape/scoping; argument validation
  (unknown tool, missing/extra/wrong-type/oversized args); scoped dispatch
  (in-scope found/absent, out-of-scope and cross-workflow denial, scoped related
  lists, policy retrieval); ledger states incl. a synthetic `NO_REFERENCE` case and
  `NOT_REQUESTED` reporting, completeness, incomplete-build refusal and duplicate
  idempotency; `validate_request` reconstructing all eight canonical outcomes from
  the agent path against the independent oracle; the full `submit_recommendation`
  gate; and FIN-004 prompt-injection resistance (untrusted text cannot force
  `mark_ready_for_processing`).
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`,
  `uv run ruff format --check .` pass; `uv run pytest` = **164 passed** (117 prior +
  47 new); `git diff --check` clean. All eight canonical scenarios still match the
  unchanged oracle, now also via the agent retrieval-ledger path.

### Phase 2 — Residual snapshot-binding correction (Codex P1 #8)
Correction for the residual snapshot-binding defect from Codex's independent
re-review of commit `c2d1a58`, which confirmed 108 passing tests, all eight
canonical scenarios, the original seven findings resolved and **finding #9 fully
resolved**, but found **finding #8 only partially resolved**. See
`docs/reviews/PHASE_2.md`. No dependencies/workflows/features added; frozen
planning docs, canonical fixtures and oracle unchanged. Snapshot hashing was not
redesigned and no existing verification was weakened.
- **Receipt inputs bound to the snapshot (P1 #8 residual):** `build_receipt` and
  `verify_receipt` previously accepted the `request` and typed `evidence` objects
  independently of the `snapshot` supplying the version hashes, so stale, modified
  or foreign data could be stamped with (or verified under) another snapshot's
  provenance. A shared guard `policies._bind_inputs_to_snapshot` now runs at both
  entry points: it retrieves the authoritative request from the snapshot by ID and
  requires the supplied request's trusted case inputs/scope, and every supplied
  typed business record and related collection, to equal the snapshot's own scoped
  records **by value** (order-independent; via the existing `get_entity`/
  `get_related_records` reads). Mismatches raise `EvidenceIntegrityError`
  (`build_receipt` refuses; `verify_receipt` → `REJECTED`); unknown-request and
  scoped-read failures convert to the same rejection (invalid snapshot combinations
  fail safely). The test is content equality, not record IDs, hashes, object
  identity or the resulting outcome. Existing retrieval-ledger checks are preserved;
  the agent's observed ledger is never replaced or populated from the snapshot
  (tool-call provenance stays Phase 3).
- `policies.Snapshot` protocol extended with the already-present
  `get_request`/`get_entity`/`get_related_records` reads; `build_receipt`/
  `verify_receipt` public signatures unchanged.
- Added nine regression tests (stale typed evidence, stale request, replaced
  fixture hash, modified record retaining its identifier, stale data with an
  identical outcome, matching-snapshot construction/verification, the IT
  equivalent, and safe failure for a request absent from the snapshot), covering
  both construction and verification paths. Each reproduction was confirmed
  load-bearing with the guard neutralised.
- Updated `docs/reviews/PHASE_2.md` and `docs/HANDOVER.md`.
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`,
  `uv run ruff format --check .` pass; `uv run pytest -q` = **117 passed**;
  `git diff --check` clean; all eight canonical scenarios and check statuses still
  match the unchanged oracle.
- **Independent review (Codex) — PASS.** Codex independently reviewed
  `c2d1a58..95fe189`: all **nine** findings resolved at their intended boundaries,
  **117 tests independently passed** (0.61s), Ruff lint/formatting and
  `git diff --check` passed, no material regressions. **Phase 2 is formally
  accepted; Phase 3 is ready for owner authorisation.** See `docs/reviews/PHASE_2.md`.

### Phase 2 — Follow-up review corrections (Codex)
Corrections for two further P1 findings from Codex's re-review of commit `0dbb975`
(which confirmed the original seven findings resolved). See `docs/reviews/PHASE_2.md`.
No dependencies/workflows/features added; frozen planning docs, fixtures and oracle unchanged.
- **Snapshot/version provenance (P1 #8):** version identifiers are now bound to the actual loaded snapshot. `PolicyCatalogue.content_hash` and `FixtureRepository.fixture_version` are computed from the exact loaded bytes and retained; the repository owns its catalogue from the same directory (one authoritative snapshot). `build_receipt`/`verify_receipt` take a single `snapshot` (exposing `.catalogue` and `.fixture_version`) instead of `catalogue`/`data_dir`; the cached path-based `config.fixture_version`/`config.policy_version` are removed in favour of `config.content_hash`.
- **Retrieval-ledger consistency (P1 #9):** `policies.validate_retrieval_ledger` validates each `RetrievalEvidence` entry against the trusted request and typed records (identity/scope, status vs the actual record/collection, NO_REFERENCE/NOT_REQUESTED semantics, invalid/duplicate/incomplete entries); runs in both build and verify. Valid negative evidence (FIN-004, IT-004) preserved.
- Updated `docs/reviews/PHASE_2.md` and `docs/HANDOVER.md`.
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`, `uv run ruff format --check .` pass; `uv run pytest -q` = 108 passed; all eight canonical scenarios still match the unchanged oracle.

### Phase 2 — Independent review corrections (Codex)
Corrections for six P1 and one P2 finding from the independent Codex review of
commit `2225a67` (see `docs/reviews/PHASE_2.md`). No dependencies, workflows or
features added; frozen planning documents unchanged.
- **Authoritative receipt verification:** `verify_receipt(receipt, request, evidence, …)` now recomputes the canonical evaluation from trusted context and requires an exact match (check set/statuses, coverage, allowed outcome, policy metadata, version hashes, evidence refs) instead of trusting receipt-supplied values; `build_receipt(request, evidence, …)` recomputes the evaluation itself (its `evaluation` parameter is removed).
- **Immutable receipts:** `DecisionReceipt` is `frozen`; stored `verification_status` is documented as untrusted (authority is re-derivation via `verify_receipt`).
- **Evidence identity integrity:** `policies.EvidenceIntegrityError`; evaluation now rejects evidence whose record identities do not match the trusted case inputs (PO ownership/role remain business checks).
- **Manager identity classification:** unknown `manager_id` now BLOCKS the manager-approval check and escalates (`escalate_policy_exception`) rather than failing to `request_manager_approval`.
- **Authoritative request scope:** `authoritative_scope(request)` derives the exact minimal scope from case inputs; `get_entity` enforces it, and inflated/cross-workflow allowlists are rejected on load.
- **Relational integrity:** composite foreign keys align `decisions`/`audit_events` run↔request and `simulated_actions` decision↔run (five-table design preserved).
- **Evidence-state consistency:** `RetrievalEvidence` validates `status`↔`record_id` combinations; `load_expected_results` rejects duplicate oracle entries.
- Added `docs/reviews/PHASE_2.md`; updated `docs/HANDOVER.md`.
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`, `uv run ruff format --check .` pass; `uv run pytest -q` = 99 passed; all eight canonical scenarios still match the unchanged oracle.

### Phase 2 — Domain and data layer
- Added strict Pydantic v2 domain models (`veylattice/models.py`): workflow/state/check/outcome enums, immutable (`frozen`, `extra="forbid"`) business records, request models with trusted case inputs vs untrusted text, evidence bundles, typed check records, coverage, policy evaluation and the Decision Receipt. Money is integer minor units throughout.
- Added synthetic fixtures (`data/`): eight NEW requests (`requests.json`), finance records (`finance.json`), identity records (`identity.json`), fictional policies with stable check IDs (`policies.json`), and the independently authored evaluation-only oracle (`expected_results.json`).
- Added request-scoped repository (`veylattice/repository.py`): immutable fixture loading, `get_entity`/`get_related_records` scoped access (cross-case and invented references denied via `ScopeError`), negative-lookup evidence, full case-evidence collection, and SQLite schema + persistence foundations (connections with foreign keys enforced, schema creation, request seeding).
- Added deterministic policy engines (`veylattice/policies.py`): finance and IT checks with pass/fail/blocked semantics, documented outcome precedence, policy catalogue metadata, Decision Receipt assembly and structural verification (`verify_receipt`).
- Added config/path/version helpers (`veylattice/config.py`) and the isolated expected-results loader (`veylattice/evaluation.py`).
- Added tests (`tests/test_models.py`, `test_repository.py`, `test_policies.py`): all eight scenarios vs the independent oracle, precedence and edge cases (inactive supplier, currency mismatch, wrong PO owner, duplicate precedence, blocked dependencies, inactive employee, unknown software, missing licence, approval-before-licence), scoped-access denial, prompt-injection non-interference, receipt verification states, and SQLite constraint/restart integrity.

#### Phase 2 finalisation (targeted integrity review)
- Strict scalar validation: money, licence counts, boolean flags and identifiers now use `strict=True` so wrong types (e.g. `True`/`"485000"`) can no longer be silently coerced into business values; enum parsing and list→tuple conversion remain lax for JSON loading.
- Manager-approval integrity: an approval counts only if it matches the requesting employee and software **and** comes from the employee's authorised manager (`approved_by == employee.manager_id`); missing manager identity is treated conservatively as unverifiable.
- Evidence integrity: `RetrievalEvidence` now carries an `EvidenceStatus` (retrieved / absent / no_reference / not_requested) so the domain distinguishes a found record, an empty lookup, a missing reference, and (reserved for Phase 3) a lookup never attempted. Fixture loading now rejects duplicate identifiers and references outside a case's own scope (`DataIntegrityError`).
- Decision Receipt verification hardened: `verify_receipt` now rejects internally inconsistent receipts (mismatched coverage counters, duplicate/missing check identities) and documents that structural verification does not establish genuine agent execution or evidence provenance (deferred to Phase 3).
- Version tracking: receipts now record `policy_content_hash` alongside the semantic `policy_version` and `fixture_version`; the config `mode` is constrained to `sample`/`replay`/`live`.
- Added `docs/HANDOVER.md` (persistent development handover for the next session).
- Verification: `uv lock --check`, `uv sync --locked`, `uv run ruff check .`, `uv run ruff format --check .` all pass; `uv run pytest -q` = 70 passed; all eight canonical scenarios still match the independent oracle. No dependencies added; frozen planning documents unchanged.

### Phase 1 — Foundation and documentation
- Added `pyproject.toml` defining the project (Python 3.13, hatchling), runtime dependencies (streamlit, anthropic, pydantic, python-dotenv), the `dev` group (pytest, ruff), and Ruff/pytest configuration.
- Generated `uv.lock` via `uv sync`.
- Established the `veylattice/` package skeleton: `__init__.py` (version 0.1.0) and docstring-only module placeholders (config, models, policies, repository, tools, agent, service, approvals, audit, evaluation, ui) plus `prompts/investigator.md`. No application behaviour implemented.
- Added `app.py` placeholder entry point, `.streamlit/config.toml` (v2 theme tokens), `.github/workflows/ci.yml` (ruff lint, ruff format check, pytest), and `data/`, `data/replays/`, `assets/screenshots/` placeholders.
- Added `tests/test_smoke.py` verifying package version and clean module imports.
- Updated README development instructions with the uv-based quality-gate commands.
- Verified: `uv sync` succeeds; `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest` all pass (2 tests).

### Documentation and planning
- Established product specification v1.1, architecture, development gates, evaluation plan and shared coding-agent instructions.
