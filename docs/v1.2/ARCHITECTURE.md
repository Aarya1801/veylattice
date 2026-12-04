# Veylattice — v1.2 extension architecture (PROPOSED)

**Status: PROPOSED.** Additive to frozen `docs/ARCHITECTURE.md`; does not replace it.
Final symbol names and signatures are frozen at checkpoint 5.5A after a last code read.
All seams below were verified against the accepted baseline — now the pushed Phase 5
corrections commit **`f9d9b65`** (357 tests green; supersedes the earlier `d266539`/330).
Remote CI is owner-verified only (HANDOVER §11.10).

## 1. Design principles

- **Additive, narrow seams.** v1.2 adds new packages and interposes at a small number of
  existing points; it does not refactor accepted modules or fork the agent/approval logic.
- **Local authority, model-facing projection.** Canonical records, snapshot digests and
  receipt recomputation stay inside the app and are never replaced by a model-facing value.
- **Disabled by default.** The feature flag gates **discovery only** (the Discovery surface,
  scanner, findings/scan store, discovery DB and generated-case path); with it off the app is
  v1.1. The flag does **not** gate the privacy projection + outbound gate — in live mode those
  are **always required** at transport construction, with **no** env switch or optional
  fallback that could restore the unfiltered live path (§4.9, finding 2).
- **Reuse the policy engine unchanged.** Generated cases are evaluated by the exact v1.1
  `policies` engine and `PolicyCatalogue`, so no new outcome or tolerance can leak in.

## 2. Target data flow

```mermaid
flowchart TD
  G[Seeded synthetic dataset + pinned version] --> S[Deterministic local scanner]
  S --> F[Versioned findings/scan store - discovery DB]
  F --> U[Discovery view]
  U --> B[Finding to request bridge - idempotent create_case]
  B --> R[Existing InvestigationService - generated snapshot]
  R --> T[Existing ToolSession + authoritative GeneratedCaseRepository]
  T --> PR[Per-tool typed projections + alias map]
  PR --> OG[Last outbound gate]
  OG --> L[Approved external model - live mode only]
  L --> R
  T --> V[policies.verify_receipt - canonical, unchanged]
  R --> V
  V --> H[Existing human review]
  H --> A[Existing simulated action + append-only audit]
```

Alias maps, canonical identifiers and verification evidence never leave the app. The
outbound gate validates the **complete** serialised payload before every provider call.
Sample and offline paths make no network request. Replay reads only sanitised, approved,
versioned traces.

## 3. New and changed components

### 3.1 New packages (no existing-file change)

- `veylattice/discovery/` — `generator.py` (seeded dataset), `detectors.py`
  (deterministic only; all statistical detectors deferred until after 5.5F),
  `findings.py` (finding model + fingerprint),
  `scan_store.py` (discovery DB access), `bridge.py` (finding→request create_case),
  `generated_repository.py` (`GeneratedCaseRepository`), `service.py`
  (`DiscoveryService` façade). Final layout frozen at 5.5A.
- `veylattice/privacy/` — `projections.py` (typed per-tool/entity projections),
  `aliasing.py` (run/case-scoped alias map), `outbound_gate.py` (payload validator),
  `trace.py` (versioned privacy-safe trace envelope).

### 3.2 Narrow, reviewed changes to existing files (owner-approved contracts only)

| File | Change | Guarantee preserved |
|---|---|---|
| `veylattice/config.py` | Add `discovery_enabled` flag (env `VEYLATTICE_DISCOVERY_ENABLED`, default `False`) and a discovery-DB path setting. | No behavioural change when off. |
| `veylattice/service.py` | Add the idempotent `create_case(...)` entrypoint (on the bound authoritative repo) + the case-service router (§4.6); projection/gate pass-through to the `Investigator`. State machine, finalisation, approval and audit code unchanged. | Lifecycle, CAS finalisation, approval atomicity. |
| `veylattice/agent.py` | Build the first live message from a typed DTO (`MessageProjector`); enforce the `OutboundGate` **inside `AnthropicTransport.create_message` at the final SDK body** (`thinking` incl.), required at live-transport construction. Budgets, dynamic tool choice, failure semantics unchanged. | Budgets, explicit failure, no silent fallback. |
| `veylattice/tools.py` | Outbound projection hook on `ToolResult.content` **and** the run-scoped inbound alias translator before Pydantic dispatch (§4.3). Canonical dispatch/validation unchanged. | Scope, strict validation, citation gate. |
| `veylattice/ui.py` | Add a single **Discovery** view + nav entry behind the flag; no change to Requests/Receipt/Audit/Evaluation. | Existing views, themes, navigation. |

No change to `models.py`, `policies.py`, `repository.py` *domain* logic, `approvals.py`,
`audit.py`, the five tool contracts, the fixtures, the oracle or any frozen v1.1 document.

## 4. Resolved worksheet decisions (concrete)

### 4.1 Generated-case namespace and versioned snapshots
- Generated ids use a reserved namespace distinct from fixtures, e.g. `DSC-FIN-00001` /
  `DSC-IT-00001` (`DSC-` prefix). Collision with `FIN-00x`/`IT-00x` is rejected on load.
- `GeneratedCaseRepository` implements the existing `policies.Snapshot` protocol
  (`.catalogue`, `.fixture_version`, and the scoped reads `.get_request`/`.get_entity`/
  `.get_related_records`) over the pinned synthetic dataset. `.fixture_version` is the
  content hash of the exact generated-dataset bytes (via `config.content_hash`), so a
  generated receipt verifies **only** against that dataset version. `.catalogue` is the
  **unchanged v1.1 `PolicyCatalogue`** — identical policy semantics.
- The dataset is immutable and version-pinned; a new generation run produces a new
  `dataset_version`, never a silent mutation of an existing one.

### 4.2 Local authoritative evidence vs model-facing projections
- The `GeneratedCaseRepository` is the single authoritative snapshot for generated cases
  (exactly as `FixtureRepository` is for fixtures). `policies.build_receipt` /
  `verify_receipt` / `_bind_inputs_to_snapshot` operate on it **unchanged**.
- Projections are a separate, outbound-only transform. A projection is **never** read back
  as evidence, never stored in the receipt, and never compared byte-for-byte to canonical
  data.

### 4.3 Alias resolution and receipt verification
- The model sees opaque run/case-scoped aliases (`supplier_ref`, `invoice_ref`,
  `ev_*`). `aliasing.py` holds alias→canonical locally (salted, per run/case; not a plain
  hash of a predictable id; never returned to the model).
- **Run-scoped inbound translator (finding 3).** Outbound projection alone is insufficient:
  the dispatcher requires canonical ids, checks the canonical `request_id`, and requires exact
  canonical evidence-reference equality, and the model echoes its tool arguments on later
  turns. A run-scoped **inbound translator runs before Pydantic dispatch** and converts
  aliases to canonical values for exactly: `get_entity.record_id`,
  `submit_recommendation.request_id`, and **every** `findings[*].evidence_refs`. Translation
  happens **before** the observed-ledger and citation validation, so those still compare
  canonical values; the provider transcript stays **alias-only**. An unknown alias or an
  alias-kind mismatch returns a fixed `scope_denied` error.
- **The receipt contract is not amended.** Aliases live only in the projection layer;
  the stored receipt and canonical evidence use canonical ids. If a future need forces a
  projection reference into the receipt, that is a separate v1.2 amendment requiring its
  own stop-and-approve (not in the vertical slice).

**Invariants (owner decision 4) — projections/aliasing must never weaken:**
1. `policies.verify_receipt` / `build_receipt` / `_bind_inputs_to_snapshot` run on
   **canonical** records from the snapshot, unchanged, whether or not a projection was
   applied. A test asserts receipt verification is identical with and without the
   projection layer active (projection is outbound-only).
2. Snapshot integrity (content-hash binding, `.fixture_version`, exact-citation validation)
   is untouched; a projection never becomes an input to a hash or a citation check.
3. The approval-time re-verification (`approvals.canonical_evidence` replay +
   `verify_persisted_receipt`) continues to use canonical evidence; aliases are resolved to
   canonical **before** any authoritative read.
4. A projection value is never read back, stored as evidence, or compared byte-for-byte to
   canonical data.

### 4.4 Safe dynamic case creation — deterministic identity (owner decision 2)
Verified against the schema: `requests.request_id` is the `TEXT PRIMARY KEY`, and
`investigations`/`audit_events`/`decisions`/`simulated_actions` all FK to
`requests(request_id)`. The design uses this directly.

- **Deterministic request identity (FROZEN).** `request_id = "DSC-" + {FIN|IT} + "-" +`
  a **domain-separated SHA-256 digest of canonical JSON** containing `{fingerprint_schema_version,
  domain, dataset_sha256, finding_fingerprint}`, **truncated to at least 128 bits**. There is
  **no secret pepper** — recovery must stay deterministic across processes/crashes. The same
  finding in the same dataset version **always** yields the same id, so identity needs no prior
  lookup; the digest is non-reversible and not a guessable identity leak. Collisions are
  detected by **full binding comparison**, never assumed absent.
- **Idempotent creation (finding 7 — conflict is NOT automatically success).** Persistence uses
  `INSERT OR IGNORE`, so a PK conflict alone must **not** be treated as the intended case.
  `create_case` inserts the immutable `requests` row in state `NEW` under the deterministic id;
  on conflict it **reads the existing row and requires exact equality** of the immutable
  `workflow`, `subject`, `department`, the generated-case binding and the snapshot version.
  Exact match → idempotent success (existing id). **Any mismatch is a collision / integrity
  error** (fail closed), never silently accepted. No `start_investigation`,
  `is_legal_transition`, one-at-a-time guard, finalisation or approval is bypassed.
- A supported finding maps to exactly **one** case per relevant evidence (dataset) version.
  Changed underlying evidence produces a **new** dataset version → a **new** deterministic
  id → a new case, never a silent mutation of a reviewed case. Terminal
  (`RESOLVED`/`REJECTED`) cases are never reopened.

### 4.5 Finding deduplication and concurrency
- **Finding fingerprint (FROZEN).** `fingerprint = SHA-256` over **canonical JSON** containing
  `{fingerprint_schema_version, dataset_version, detector_id, detector_version, domain,
  category, stable_source_key, sorted canonical evidence identities}`. Including
  `dataset_version` is mandatory (finding 8): because re-scans **upsert** by fingerprint, a new
  dataset version produces a **new** fingerprint and a **new** finding identity, so it can
  never overwrite a historical finding. An optional separate **logical signal key** carries
  cross-version lineage where wanted. Re-scans record a new `scan_id` and never duplicate
  findings or re-create existing requests.
- **Concurrency.** Two concurrent scans or two create clicks compute the **same**
  deterministic `request_id`; one `INSERT` wins and the other hits the PK conflict, which is
  resolved by the **binding-equality check** of §4.4 (match → existing id; mismatch → integrity
  error). Exactly one request exists. Concurrent create-then-investigate is
  further bounded by the existing one-at-a-time investigation guard and CAS finalisation,
  which are unchanged.

### 4.6 Database isolation + cross-DB consistency (owner decision 2)
- **Separate discovery database, no v1.1 migration.** `SCHEMA_VERSION` stays `1`; the
  `requests/investigations/decisions/simulated_actions/audit_events` tables and their DDL
  are unchanged. Generated cases add only **rows** (namespaced ids) to those tables, so
  `verify_schema`, `_database_is_empty` and `open_database`'s foreign-DB rejection are all
  untouched and still pass. Discovery-only state lives in a **separate** file
  (`.runtime/veylattice_discovery.db`) with its own versioned schema and its own fail-safe
  open/verify/reject-foreign path (mirroring the v1.1 safety, implemented separately). Its
  tables (FROZEN): versioned **`datasets`** (immutable dataset registry), **`scans`**,
  immutable **`findings`**, scan/finding **membership**, and the unique **generated-case
  bindings** (`finding_id ↔ request_id ↔ dataset_version`). **There is no `discovery_alias_map`
  table** — aliases are in-memory per run (finding 9; PRIVACY §3).
- **Write ordering (requests-first).** There is **no** cross-DB transaction. Because the
  v1.1 FKs require the `requests` row to exist before any investigation/decision/audit, the
  create protocol writes the **authoritative v1.1 `requests` row first** (single-DB atomic
  commit), then records the **generated-case binding** (`finding_id, dataset_version,
  request_id, snapshot_version`) in the discovery DB. **Correction (finding 6): the binding is
  required authority, not convenience.** A generated main-DB `requests` row stores no
  dataset/snapshot identity of its own and its deterministic id is non-reversible, so **without
  the binding the case cannot be routed or re-verified**. Canonical evidence remains
  authoritative for *policy*; the binding + immutable `datasets` registry are authoritative for
  *routing*.
- **Recovery from a partial cross-DB write.** The two failure windows are both safe:
  - *Crash after the request row commits, before the link is written:* the request exists;
    no link. On the next scan or on **startup reconciliation**, the deterministic id
    recomputed from the finding equals the existing row (idempotent `INSERT` is a no-op),
    and the missing link is (re)written. **No duplicate request; no lost case.**
  - *Crash during the request insert:* a single-DB SQLite transaction is atomic — the row
    either committed or did not; a partial row is impossible. Re-running creates it.
  - The reverse orphan (a binding without its request row) **cannot** occur under normal
    requests-first ordering, **but cross-DB corruption can still produce one** (finding 6), so
    it is not assumed impossible — reconciliation must **detect it and fail closed** (surface
    the orphan; never fabricate or silently drop the case), alongside the missing-binding case.
- **Durable binding + reconciliation.** The generated-case binding is the durable
  `finding_id ↔ request_id ↔ dataset_version` map; a reconciliation pass (startup **and**
  per-scan) recomputes deterministic ids, repairs a **recoverable partial write** idempotently,
  and **fails closed** on both a **missing binding** (main-DB row that no binding can route or
  re-verify) and a **link-without-request** orphan.
- **Recoverable partial write vs corrupt binding (accepted contract).** Reconciliation must
  distinguish two failure classes and treat them differently:
  - *Recoverable partial write* — the authoritative `requests` row committed but the derived
    link is **missing or incomplete**, and the deterministic id recomputed from the finding
    **matches** the existing row and its `dataset_version`/fingerprint/snapshot binding. This
    is repaired **idempotently** (upsert the link); no duplicate request, no lost case.
  - *Corrupt binding* — a link (or request row) whose recomputed deterministic id,
    `dataset_version`, finding fingerprint or snapshot binding is **inconsistent** with the
    authoritative row (e.g. a link pointing at a request bound to a different snapshot, or a
    fingerprint that no longer recomputes). This is **never auto-repaired**: it **fails
    closed**, is surfaced as an integrity error, and requires a **fresh investigation or
    explicit supersession** — reconciliation must never silently rebind, reuse or "fix" it.
  Reconciliation therefore verifies binding consistency **before** upserting; a mismatch is a
  corrupt binding, not a partial write.
- **Case-service router (finding 5).** `InvestigationService` and the UI context are each
  bound to one `FixtureRepository`, and the main `requests` row carries no snapshot kind or
  dataset version, so generated cases cannot otherwise be routed or re-verified after restart.
  A thin **case-service router** keyed by the durable generated-case binding reconstructs the
  correct **immutable `GeneratedCaseRepository`** from `request_id → dataset_version →
  finding_id` **before** investigate, display, approve or reject. Arbitrary snapshots are
  **never** passed into `create_case`; the repository is the service's already-bound
  authoritative one.
- **Rollback (finding 6).** Flag-off leaves **both** databases untouched. Once a case has been
  created, the discovery DB is **never dropped** (dropping it would orphan unverifiable
  generated main-DB rows). Rollback is flag-off + the Git checkpoint + DB backups, not deletion
  of either database's state.

### 4.7 Detector feasibility and independent ground truth
- Honestly expressible against the v1.1 schema/policy: duplicate-invoice (fingerprint
  supplier+invoice id vs paid history → `escalate_duplicate`), amount≠PO (exact inequality
  → `request_clarification`), missing-PO (→ `escalate_finance_review`), licence-seat
  shortage (→ `request_licence_review`). Any **statistical** detector (unusual supplier
  spend, robust median/MAD, minimum sample, seasonal caveat) is **deferred until the first
  deterministic vertical slice passes 5.5F** — not built in the slice, and a **lead only**
  even when later added (no policy outcome maps to it).
- **Independent truth manifest:** the generator plants labelled anomalies + benign
  near-misses with stable keys, stored **outside** scan inputs, tool outputs, prompts and
  UI evidence — exactly as `expected_results.json` is isolated. Evaluation matches findings
  to labels by key; the manifest never enters detector input or model context.

### 4.8 Replay compatibility and trace sanitisation (owner decision 4)
- A **versioned, privacy-safe trace envelope** (`trace.py`, FROZEN fields): version
  identifiers (`schema_version`/`projection_version`/`dataset_version`/`policy_version`),
  `model`, `mode`, the **ordered approved request/response blocks** (post-projection), `usage`,
  `capture_time`, and a **fidelity label**. **Excluded:** headers, credentials, **canonical
  ids**, the alias map, raw internal records, the **truth manifest**, and chain-of-thought.
- **Exported traces are kept separate from private local captures**; a redacted trace is
  **labelled non-exact**. Model text is untrusted and reviewed before any display/publish.
- Replay reads only these envelopes and makes **no** live call; sample/replay keep their
  v1.1 no-network guarantee. No claim of exact replay, no fabricated activity to fill a trace.

### 4.9 Feature flag, always-on privacy gate, and legacy compatibility (owner decision 3)
Two **separate** concerns — do not conflate them:

- **Discovery feature flag.** `config.discovery_enabled` (default `False`) gates only the
  *discovery feature surface*: the Discovery nav/view, the scanner, the findings/scan store,
  the discovery DB and the generated-case service path. When off, none of that is
  constructed.
- **Privacy gateway is NOT behind the flag.** In released v1.2 the outbound privacy
  projection + last-outbound gate protect **every live investigation path, including the
  original eight cases**, with **no unfiltered fallback** — gate failure fails closed (zero
  provider calls). There is no flag, env var or mode that disables it in live mode.

**Reconciliation with flag-off byte-identity and the frozen v1.1 baseline:**
- The flag-off byte-identity guarantee is scoped precisely to the **offline / sample /
  replay** paths: with `discovery_enabled=False`, those behave byte-identically to v1.1 and
  the full **357-test offline suite stays green and unchanged in intent**. The 357 tests
  make **no live call**, so the always-on gate does not alter any of them.
- The always-on gate **does** change the **live outbound payload** of the original eight
  cases versus the historical v1.1 live design (which sent full scoped records). This is an
  accepted, **versioned v1.2 security change**. The guiding requirement (owner decision) is
  that the gate **preserve the semantic correctness** of existing investigations — the
  deterministic outcome and receipt verification — even though the payload intentionally
  changes. This is *not* a "no baseline exists" argument: a single successful v1.1 live smoke
  was performed in Phase 3 (IT-001, run `ca97fd242eff409491defafaed63d966`,
  `route_to_fulfilment`, receipt **verified**, 5/5 checks, est. USD 0.001763), so v1.2 must
  **re-prove** that outcome under the gate, not assume it. Acceptance rests on: (a) the
  frozen v1.1 *documents* unchanged; (b) the offline/sample/replay suite byte-identical (it
  makes no live call); and (c) each live case — the eight fixtures **and** the historical
  IT-001 — still reaching its correct outcome and a verified receipt through approved facts,
  proven by re-measurement under the gate (per-case approved-fact schemas are the accepted
  contract §7.6, designed/tested at 5.5C, esp. FIN-004). The historical IT-001 smoke is **not**
  itself evidence that v1.2 works.

## 5. Outbound seam (corrected — finding 4)

**There is no `AnthropicTransport.send`.** The final SDK request body is assembled in
`AnthropicTransport.create_message` (`veylattice/agent.py`), which adds `thinking` and other
kwargs **immediately before** `messages.create`. A fake transport that only observes a
`ModelRequest` does **not** inspect that final body, so the gate must **not** sit there.

- **Gate location.** The gate is enforced **inside the live transport at the final SDK
  request-body boundary** (the exact kwargs passed to `messages.create`, `thinking` included),
  and is **required at live-transport construction** (no live transport can be built without
  it — ties to the flag/always-on rule, §4.9).
- **Honest description.** What the gate validates is the **provider request body**, not raw
  HTTP bytes. Tests use a **fake SDK client** that captures the exact kwargs passed to
  `messages.create`.
- **Gate rejection** raises a distinct, safe **`privacy_blocked`** failure and results in
  **zero SDK calls** for the blocked payload (no raw blocked payload logged).

Model-facing tool output originates as `ToolResult.content` from `ToolSession.dispatch`; the
projection is applied there and at the first user turn built in `Investigator.investigate`.
Budgets and dynamic `tool_choice=auto` are unchanged.

**Provider-origin content cannot bypass the gate.** The SDK body accumulates provider-origin
parts across turns — assistant text, model-produced `tool_use` arguments, and any provider
error payload. These are **untrusted** and are **not** exempt from validation because they
already sit in history. On **every** `create_message`, the gate re-validates the complete body
— every provider-origin part included — against the approved structure and origins;
unvalidated provider-origin content triggers `privacy_blocked` (zero SDK calls), never passed
through or silently rewritten. Only exact, **digest-registered** provider response blocks may
be round-tripped to the **same provider/run**, and never as app-origin facts (PRIVACY §5/§10).

## 6. Threats and limits

Request scoping constrains what the model may *ask for*, not what a tool *returns*; the
positive allowlist is what bounds the payload content. Pseudonymisation is not
anonymisation; approved facts can still reveal business patterns (acknowledged residual
risk). This is a synthetic prototype, not a certification of production compliance. See
`docs/v1.2/PRIVACY.md`.

## 7. Contracts frozen by the independent design review (to be transcribed into code at 5.5A)

The independent Codex design review is **complete**; the owner **accepts its ten findings and
proposed contracts** (HANDOVER §11.10), now recorded here. These values are **frozen at the
design level**; 5.5A transcribes them into code after a final read.

1. **Request id** (§4.4): `DSC-{FIN|IT}-` + domain-separated SHA-256 digest of canonical JSON
   `{schema_version, domain, dataset_sha256, finding_fingerprint}`, truncated ≥128 bits. **No
   secret pepper** (deterministic recovery); collisions detected by full binding comparison.
2. **Finding fingerprint** (§4.5): SHA-256 over canonical JSON `{fingerprint_schema_version,
   dataset_version, detector_id, detector_version, domain, category, stable_source_key, sorted
   canonical evidence identities}`; optional separate logical signal key for lineage.
3. **Discovery persistence** (§4.6): versioned `datasets`, `scans`, immutable `findings`,
   scan/finding membership, and unique generated-case bindings; **no alias table**; foreign or
   structurally incompatible DBs rejected before writes; its own fail-safe open path separate
   from the untouched v1.1 `open_database`.
4. **Inbound/outbound aliasing** (§4.3, PRIVACY §3): run-scoped inbound translator for
   `get_entity.record_id`, `submit_recommendation.request_id`, every `findings[*].evidence_refs`
   before Pydantic dispatch; random ≥128-bit typed aliases per investigation, both-direction
   maps **in memory only**, abandoned with the run; unknown alias / kind mismatch → `scope_denied`.
5. **Projection** (§5, SPECIFICATION §5): build the initial live message **directly from a
   typed DTO** — never construct the raw v1.1 message and redact it. Project **every**
   successful result **and every error**. Workflow-level schemas, not case-id-specific or
   oracle-derived branches.
6. **Per-case facts for the original eight live cases** (owner decision 3): workflow-level
   approved-fact schemas preserving each outcome under the gate, especially FIN-004 (injection
   text excluded, finance escalation preserved). Designed/tested at 5.5C.
7. **Trace envelope** (§4.8): version ids, model, mode, ordered approved request/response
   blocks, usage, capture time, fidelity label; no headers/credentials/canonical ids/alias
   map/raw records/truth manifest/chain-of-thought; exported traces separate from private
   captures; redacted = non-exact.
8. **`create_case`**: operates on the service's already-bound authoritative repository, accepts
   a `request_id` + **expected snapshot version**, and verifies the repository's immutable
   request **before** inserting (binding-equality on PK conflict — §4.4). `DiscoveryService`
   owns the requests-first / binding-second protocol and reconciliation.
9. **Receipt regression**: compare **trusted receipt fields** and authoritative verification
   with/without projection — **not** full receipt byte equality (run ids and model prose
   legitimately differ). Reject known alias tokens from persisted summary/draft fields
   (finding 10, PRIVACY §4).
10. **Scope**: defer the statistical lead detector until the single amount-discrepancy path has
    passed 5.5F (§4.7); and a flag-off vs always-on-gate test matrix proving (a) offline/
    sample/replay byte-identity flag-off and (b) every live path gated with no unfiltered
    fallback.

Mirrored in `docs/HANDOVER.md` §11.9–§11.10. Nothing here is implemented until 5.5A.
