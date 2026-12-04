# Veylattice — v1.2 master implementation plan

Proactive discovery, privacy-aware agentic investigation and AIOps direction

**Status:** Proposed implementation specification; owner has requested the extension, but individual implementation changes require the existing review gates.  
**Date:** 2 December 2026  
**Baseline:** Originally reported commit `d266539560485f2ed448d0cbe2d24aab89c90c4b`. **Accepted extension base (3 Dec 2026): `f9d9b65`** (Phase 5 corrections accepted + pushed; 357 tests green; remote CI owner-verified only). See `docs/HANDOVER.md` §11.10.  
**Intended repository location:** `docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md`
**Revision:** Consolidated handover; supersedes the earlier proactive-discovery proposal (not frozen v1.1).  
**Authority:** Additive extension to frozen v1.1, not a replacement for it. Reconcile this proposal with the actual repository before implementation.

## 0. Instructions for Claude Code and independent reviewers

This is the single consolidated planning document for the extension. The owner has approved the direction, not an unrestricted implementation or change to the existing specification. Use this document together with the actual repository and its existing instruction hierarchy; do not assume proposed interfaces are already present. If a previous draft of the discovery plan exists, treat this version as its successor after owner approval and update the handover link rather than maintain two competing plans.

**First task only: read, reconcile and report.** Confirm the actual repository state and Phase 5 review status; inspect the frozen v1.1 contracts and code. Return the compatibility worksheet in section 14. Record the proposal in HANDOVER.md. No runtime code, database migration, paid inference, commits, pushes, branch switching or Phase 5.5 implementation during this first task. Do not access or display secrets. The Phase 5 independent review is accepted at `f9d9b65` (357 tests green); the only outstanding prerequisite before Phase 5.5 is owner-verified green remote CI.

After owner acceptance of the reconciled design, use the checkpoints in section 8. Implement only the explicitly authorised checkpoint, run appropriate quality gates, report evidence and limitations, then stop for review. Keep a short current-status entry in HANDOVER.md with accepted commit, checkpoint, remaining blockers, tests and next task. A fresh Claude or Codex session should be able to continue using repository documents alone.

**Owner decisions captured:** retain the existing application and its UI; add local discovery at scale, actual privacy filtering and integration with the existing agent; preserve governance; measure performance and publish honest limitations. Use AIOps principles but retain cross-domain positioning. Conventional infrastructure telemetry is a separately approved follow-up, not a hidden additional requirement. The concrete detector subset, privacy protocol, migration approach and any new policy contracts require code-based reconciliation before approval.

## 1. Purpose and positioning

Veylattice currently investigates a known business request using scoped tools, deterministic policy validation, an evidence-linked Decision Receipt, human approval and a simulated action. It does not currently discover issues across a large dataset. The v1.2 extension adds a local discovery layer that turns potential risks into investigable cases, and an outbound privacy boundary that limits the data supplied to a model.

Target positioning: **Agentic AI operations intelligence platform, applying AIOps principles to finance and IT operations.** This is not yet a full infrastructure monitoring or production AIOps product. Actual infrastructure telemetry and incident correlation are a separate, explicitly bounded future capability (section 12).

Core principle: scan locally, investigate selectively, verify deterministically, authorise with humans. The LLM must not be the database engine, privacy enforcement layer, policy authority or action executor.

### Success story for a demonstration

1. Generate or load a reproducible synthetic dataset of approximately 10,000 source records.
2. Run a local scan without an API key or inference cost.
3. Display genuine findings, their reasons, supporting counts and priority.
4. Select one supported finding and create or open its existing investigation request.
5. Investigate in sample mode or explicitly authorised live mode using minimal model-facing facts.
6. Verify the proposed outcome against authoritative local evidence and policy; present a Decision Receipt.
7. Approve or reject; only the existing simulated action and audit mechanisms may execute.
8. Show measured detection quality, outbound privacy tests and actual agent evaluation separately.

No fabricated counts, traces, performance claims or production-compliance claims.

### Why discovery is necessary, and where suggestions originate

A large enterprise dataset should not be copied into an LLM prompt. Local database queries, indexed grouping, joins and statistical comparisons produce candidate findings. A deterministic detector can identify exact duplicate groups or mismatches; a historical comparison can identify an unusual pattern. The agent then investigates selected findings through scoped, privacy-filtered tools, evaluates policy-relevant context and proposes a verified outcome. Aggregate metrics help identify trends; selected structured facts are needed for case-specific reasoning. Neither technique guarantees detection of unknown issues that the available data, detectors and tools cannot express.

For example, a local scan may flag an invoice of $4,850 against a $4,200 purchase order. The model can receive a scoped invoice alias, the necessary amounts or derived discrepancy, currency, approval status and approved policy facts, without receiving the supplier's identity, bank account or tax identifier. The local validator independently recomputes the relevant checks. The existing receipt and approval workflow handles the result. These numbers are illustrative, not a measured scan result. If amounts themselves are classified as restricted, use permitted derived facts where sufficient; otherwise block external processing or use an approved inference deployment. The LLM cannot override the classification decision.

A spending-trend signal might show a material rise in software expenditure without a comparable change in licence demand. This is a lead, not proof of waste: appropriate utilisation evidence and a defined policy are required before recommending an authorised action. The initial extension does not expose a general-purpose database analytics tool or permit arbitrary queries.

## 2. Preserve the accepted baseline

Phase 1–4 are accepted; Phase 5 is owner-accepted visually and functionally and engineering-accepted by the independent review at `f9d9b65` (357 tests green; supersedes the earlier `d266539`/330). Latest remote CI verification remains outstanding until owner-confirmed (a local pass is not CI). The baseline report describes an existing Python/uv/Streamlit/SQLite application with five model tools, eight frozen evaluation cases and separate sample/live/replay modes. Exact current code and file layout have not been independently inspected for this proposal.

Before any edits:

- Read `AGENTS.md`, `CLAUDE.md`, README, frozen specification, architecture, development plan, evaluation, review and handover docs; inspect current tests, actual models, repository, tool dispatcher, provider adapter, service, persistence, UI and fixture loaders.
- Confirm the actual clean tracked HEAD and origin/main, latest CI and backup stash. The Phase 5 independent review is accepted; `f9d9b65` is the accepted resulting commit and the extension base. Only owner-verified green remote CI remains outstanding.
- Record actual integration seams and a feasibility matrix for detectors. No guessed module imports, schema fields or policy rules. If a proposed seam is incompatible with v1.1, stop for an explicit design decision rather than weakening validation.
- Branch from the accepted checkpoint (suggested `feat/proactive-discovery-v1.2`); keep `main` stable. Do not apply the old typography stash, use `git clean`, force-push, reset user work, expose secrets or touch unrelated files. Use a separate worktree only if useful and approved; keep runtime databases separate regardless.
- Keep the original eight fixtures, policy definitions, oracle, receipt verification and tests intact. Do not edit frozen v1.1 documents in place. Document any additional contracts separately as v1.2.
- Add extension code through narrow interfaces; keep the existing UI layout, themes, navigation and state machine. No wholesale refactor, dependencies, external data connections or arbitrary SQL tools without approval.
- No real business data, real external actions or paid calls without explicit authorisation. Keep synthetic-only warnings visible.

### Reported checkpoint and regression anchors

- Accepted extension base: `f9d9b65` (Phase 5 corrections accepted + pushed; 357 tests green). Earlier Phase 5 UI commit: `d266539560485f2ed448d0cbe2d24aab89c90c4b` (330 tests); earlier visual baseline: `9af1142c818a0ca781cbf5011c44794d4d4b63fd`. Ruff and formatting clean. Remote CI was not verified; do not infer green CI from a successful push.
- Earlier independent reviews accepted Phases 2–4 after 23 findings were resolved. The Phase 5 independent review is accepted (see HANDOVER §11.10). The reported typography stash `stash@{0}` has commit `9f59ac29b93ac1da5b4d35824878e1de68670c7e`; stash positions may change. Preserve it, untracked `New folder/` references, `.env`, and runtime databases. Do not inspect secret values.
- Existing tools: `get_entity`, `get_related_records`, `get_policy`, `validate_request`, `submit_recommendation`. Preserve narrow capabilities and strict validation; any alias-aware wire changes must be versioned and reviewed.
- Original cases/outcomes (verify against the repository oracle): FIN-001 `request_clarification`, FIN-002 `escalate_duplicate`, FIN-003 `mark_ready_for_processing`, FIN-004 `escalate_finance_review`, IT-001 `route_to_fulfilment`, IT-002 `request_licence_review`, IT-003 `escalate_policy_exception`, IT-004 `request_manager_approval`. These are regression/evaluation expectations only; never provide them to the runtime agent as answers.
- Reported run limits: 10 model attempts, 12 tool invocations, 1024 output tokens per model request, 120-second deadline, one transient retry per investigation and 16k estimated input preflight. Confirm implementation and retain limits; do not silently expand budgets for generated cases. Existing recovery lease and atomic finalisation protections also remain intact.
- Existing state flow: NEW → INVESTIGATING → AWAITING_REVIEW or FAILED; FAILED may retry; AWAITING_REVIEW → RESOLVED or REJECTED. Discovery lifecycle must not replace or bypass that flow.
- Prior successful IT-001 live smoke establishes only that the older live path worked once. Do not treat it as a v1.2 privacy or performance evaluation.

These anchors are derived from prior implementation reports, not fresh repository inspection. Actual accepted code and frozen documents take precedence over any mistaken report detail; report discrepancies explicitly.

### Protected invariants

Existing request-scoped access, strict argument schemas, observed evidence ledger, snapshot/version integrity, exact evidence citation validation, tool/model budgets, deadlines, prompt-injection handling, receipt recomputation, atomic approval/audit/simulated action, contention protection and state transitions must remain intact. Existing cases must behave as before when the extension is disabled. Replay remains genuine captured activity only; sample remains deterministic and explicitly labelled. Do not use old baseline live success as evidence that v1.2 works.

## 3. Target architecture

```mermaid
flowchart TD
  D[Local synthetic source dataset] --> S[Deterministic local scanner]
  S --> F[Versioned findings store]
  F --> U[Discovery view]
  U --> B[Finding-to-request bridge]
  B --> R[Existing investigation service]
  R --> T[Existing scoped tools and authoritative local records]
  T --> P[Explicit model-facing projections]
  P --> G[Outbound message validation]
  G --> L[Approved external model in live mode]
  L --> R
  T --> V[Local deterministic policy and receipt verification]
  R --> V
  V --> H[Existing human review]
  H --> A[Existing simulated action and audit]
```

Local scan, raw records, canonical identifiers, and verification evidence stay within the application. Model-facing messages are a separate projection, not a substitute authoritative dataset. The model can request additional scoped evidence, but only the approved projection may be returned. The outbound gate checks the complete conversation before every external request. Local sample and offline tests make no network requests. Replay reads only explicitly captured and approved model-facing traces; no hidden live calls.

Proposed new components (names illustrative until code inspection): `discovery` (generator, detectors, findings), `privacy` (projections, alias mapping, validation), discovery persistence/bridge adapter, and a Discovery UI view. Existing policy/evidence/service/provider modules may receive narrow, reviewed integration changes; no parallel implementation of the agent or approval logic.

## 4. Synthetic data and local detection

### Data generation

Use a deterministic seeded generator with versioned configuration, fixed reference date and stable source identifiers. Target roughly 10,000 total source records (not necessarily 10,000 invoices or 10,000 requests); document counts per entity type, relationship integrity, version and generation time. Include normal records, edge cases, meaningful history, and deliberately planted exceptions. All names, emails, account numbers and sensitive-field canaries must be fictitious. Do not use production exports.

Maintain generated source data and an independently defined evaluation manifest separately from the original eight-case fixture bundle. Generated cases must use a separate identifier namespace and a pinned immutable evidence/policy version. Do not change a shared fixture hash just by running a scan. Keep synthetic truth labels outside scan inputs, tool outputs, prompts and UI case evidence. Test multiple seeds and held-out examples; do not tune exclusively against the published evaluation seed.

### Detector feasibility and initial scope

| Detector | Local logic | Investigation integration |
|---|---|---|
| Potential duplicate invoice | Group by normalised supplier/invoice reference and other relevant exact keys; distinguish duplicates from legitimate recurring invoices | Existing duplicate escalation, only if actual schema and policy support the evidence |
| Invoice/PO discrepancy | Compare linked amounts and currency using decimal arithmetic and the actual policy threshold; handle missing PO separately | Existing clarification or finance review |
| Missing required approval | Check approval status and applicable rule | Existing approval request or escalation where supported |
| Licence shortage | Compare eligible request demand with available allocation; distinguish eligibility and approval from capacity | Existing licence-review pathway |
| Unusual supplier spend | Compare comparable historical windows; robust median/MAD or documented IQR, minimum sample size, currency and seasonal caveats | Finding only until a matching investigation policy exists |
| Underused licences / unusual allocation | Usage/assignment facts and an explicit comparison window, if generated schema supports them | Finding only until an approved recommendation contract exists |

Start with a small reliable subset of the first four; choose actual detectors after repository inspection. The accepted minimum vertical slice (owner decision 1) is deterministic-only: the invoice amount-discrepancy detector alone, carried end-to-end to one supported case. All statistical/outlier detectors (e.g. a historical spend outlier) are deferred until that slice passes 5.5F, and remain leads even when later added. Implement one complete finding-to-request path before widening detector coverage. Aim for approximately linear grouping/indexed lookup or efficient sorting on the synthetic dataset; do not issue a model call per row or build all-pairs comparisons without justification. No arbitrary universal threshold: make parameters explicit, explain why a signal was raised, handle missing values, zero variance, small groups and normal exceptions. Statistical deviation is not proof of fraud or wrongdoing. Do not report dollar savings without an evidenced calculation. Group findings without conflating the number of signals with the number of unique affected records.

Local deterministic algorithms and statistical detectors are not themselves LLM reasoning. Do not market a rule-based scan as an AI discovery model. The LLM adds selective contextual investigation and explanation; it may request more permitted evidence and must be able to report uncertainty. It cannot discover patterns that the exposed tools/data cannot express.

## 5. Findings and safe integration with existing requests

### Finding contract (proposed logical fields)

- Stable finding ID and fingerprint derived from detector version, scoped source identity and canonical evidence identity; scan ID, detector ID/version, source dataset version, policy version and local evidence references.
- Domain, category, explanation, observed values, comparison/threshold, severity or priority rationale, detection time and lifecycle state.
- Optional existing request ID, correlation key, and capability flag indicating whether current policy can investigate the finding.
- Store structured evidence separately from user-facing summaries; do not trust unverified free-text claims. Avoid unnecessarily storing sensitive raw values in finding summaries.

### Bridge contract

Use the existing request creation/service entrypoint if it supports the needed invariants. Otherwise propose a narrow new entrypoint that validates the same types and constraints. No direct writes that bypass the service. Explicitly inspect the current static fixture lookup: if it cannot handle arbitrary cases, create an isolated versioned repository/snapshot implementation conforming to its contract; do not weaken the accepted snapshot verification or substitute a mutable dataset.

Only findings whose authoritative evidence matches an existing supported policy/outcome may enter the existing workflow. Unsupported statistical or licence-utilisation signals remain visible as leads, not fabricated requests or artificially mapped outcomes. If new actions are wanted, specify and independently test new versioned policies separately. The model must never invent action permissions.

- Idempotent find-or-create request operation, backed by a unique key and transaction; two clicks or concurrent scans cannot produce duplicate requests or actions.
- Repeat scans record their runs and update/associate findings predictably. Changed underlying evidence creates a new version or explicit supersession, not silent mutation of reviewed evidence.
- Preserve historical receipts, rejected/resolved cases and audit events. A changed record cannot reopen a completed request or reuse old approval silently.
- Bind generated request, finding, dataset/policy snapshot, evidence and run identity. Fail safely on missing, stale or incompatible evidence; require fresh investigation if source evidence changes before approval where applicable.
- One finding can produce one supported case per relevant evidence version. Expose grouped duplicates and clear reasons when a finding is already linked.

### Persistence and rollback

Prefer a separate extension database or clearly isolated additive tables, depending on actual service and schema contracts. A side database may hold discovery findings but must not compromise atomicity of request creation, approval or audit; use an idempotent durable mapping/reconciliation if cross-database writes cannot be atomic. If an existing DB migration is necessary, design it explicitly, test legacy and foreign DB rejection, preserve the existing application schema checks, back up the DB and verify migration and recovery. Test in fresh disposable runtime DBs only. Disable the extension by configuration to recover existing behavior; rollback via the accepted Git checkpoint and appropriate database backup, not destructive downgrades or deletion of user state.

## 6. Privacy boundary — required for v1.2 live investigations

### Threat model and limits

The model is an external processor, not a trusted privacy enforcement point. Scoped tools constrain what it may ask for but do not guarantee what the tool response contains. Sensitive fields may also appear in initial request text, policy text, tool arguments, provider errors, model-generated text, traces, logs, exports or future replay prompts. Even financial amounts, metrics and stable pseudonyms may be confidential or re-identifiable. Pseudonymisation is not anonymisation. This is a synthetic proof of concept, not a certification of production compliance.

### Implement a positive allowlist

Inventory every path into the external model message: initial context, system prompt, tool schemas/descriptions, all tool results, error messages, assistant history including tool-use arguments, retries and replay-to-live transitions (the latter should not happen automatically). Use typed, explicitly constructed projections per entity/tool/policy; do not serialize raw records then attempt to remove known bad keys. Deny unknown record types, unexpected fields and missing projection rules. Treat all arbitrary text as untrusted; do not send raw descriptions, comments, documents or policies by default. Construct minimal structured facts or approved policy summaries. If an essential fact is unavailable, return a safe blocked result and do not call the provider with raw data. No bypass switch in live mode.

| Internal fields (examples, not assumed existing schema) | Model-facing contract |
|---|---|
| Supplier name, contact, bank/tax identifiers | Exclude; opaque case-scoped supplier reference only where necessary |
| Employee name, email, DOB, salary | Exclude; case-scoped reference, permitted role/eligibility facts |
| Invoice amount, PO amount | Permit only when classified as necessary in this synthetic demo; alternatively expose derived discrepancy or policy result |
| Approver identity and private notes | Approval status and scoped reference if necessary; exclude raw notes |
| Internal policy documents | Approved structured clauses, thresholds and opaque evidence references; no unrestricted policy text |
| Unknown/unstructured input | Fail closed or use an explicitly designed local transformation; regex redaction alone is insufficient |

Generate opaque aliases using run- or case-scoped mapping, not simple unsalted hashes of predictable identities. Maintain local mapping for evidence references and tool requests. Ensure references cannot be used across cases, guessed to bypass access restrictions or confused with another record. Never return alias mapping or secrets to the model. If the current protocol relies on real identifiers, adapt it explicitly and version it; preserve strict tool validation and case scoping. For the prototype, local approved facts may still reveal business patterns; acknowledge the residual risk.

### Preserve receipt correctness

Canonical local evidence, policy checks and snapshot digests remain authoritative. Model-facing projections must be provably derived from that exact snapshot. Keep a local association of projected references to canonical evidence and bind it to run, case, projection version and source version. The tool dispatcher translates scoped aliases back to canonical identifiers before authoritative reads; recommendation citations are resolved and revalidated locally. Do not compare model-sanitised data to raw data as if they were byte-identical, weaken citation requirements, replace authoritative hashes or accept unsupported free-text claims. If the existing receipt contract cannot accommodate projection references without a v1.2 amendment, stop and specify the smallest safe adapter and tests.

### Concrete data-boundary example (illustrative only)

```json
{
  "invoice_ref": "inv_case_01",
  "supplier_ref": "supplier_case_01",
  "currency": "AUD",
  "invoice_amount": "4850.00",
  "purchase_order_amount": "4200.00",
  "approval_present": true,
  "evidence_refs": ["ev_case_01", "ev_case_02"]
}
```

This is an example projection, not a proposed replacement for the current tool protocol. The exact schema must be derived from the code. Do not include sensitive fields with null or masked values if they are unnecessary; omit them. Policy-derived facts can be supplied instead of amounts if the approved contract allows it. The local validator must still use the authoritative canonical records, not a model-facing summary. No raw canonical ID or mapping is required in the outbound message.

### Original case compatibility and prompt injection

FIN-004 reportedly includes a malicious instruction embedded in request/evidence text. The privacy gate must not leak arbitrary untrusted text simply to preserve an old live demo. Preserve the original fixture and offline injection regression tests; determine how approved structured facts preserve the relevant finance escalation while excluding prohibited text. If a safe projection changes the actual live protocol or causes an intentional privacy block, document that behavior, report it in evaluation, and obtain explicit approval of the versioned contract. Do not silently remove old assertions, relax the gate, fabricate a successful receipt, or call an unfiltered provider to achieve a passing score. A blocked case is a genuine limitation to report.

### Last outbound gate

Before each provider call, validate the complete actual message payload against approved structure and origins, including previous assistant messages and tool arguments. Arbitrary assistant text echoed into subsequent requests requires an explicit safe handling policy: do not simply pass through or silently alter protocol-required content; fail safely if it cannot be validated. Keep credentials solely in the transport authentication layer; never include them in prompts, tool results, UI, trace exports or persisted failures. Enforce the gate inside the live transport at the final SDK request body (the exact kwargs passed to `messages.create` in `AnthropicTransport.create_message`, `thinking` included — there is no `AnthropicTransport.send`); a fake SDK client captures those kwargs (the provider request body, not raw HTTP bytes). Test failures and retries; gate failure must cause zero provider calls for the blocked payload and a safe explanation. Do not log blocked raw payloads.

Trace capture is allowlisted and sanitised, uses the actual approved model-facing request/response events, includes schema/projection version, and excludes secrets/raw internal records. Avoid collecting unnecessary model text; if redaction or omission changes fidelity, label it accurately and do not claim exact replay. Review model outputs as untrusted before displaying or publishing traces. Protect local mappings and audit evidence from accidental publication. Sample and replay must preserve their existing no-live guarantees.

### Privacy audit and tests

Seed distinctive synthetic canaries in restricted fields, free text, policy content, tool results, errors, assistant history and cross-case records. Assert absence in every actual model-bound message, permitted traces, sanitised failures and exports; assert necessary facts remain and correct outcomes are possible. Test positive allowlists (unknown fields/types), nested structures, aliases, attempts to obtain unrelated records, malformed input, encoded/unstructured text, retries, unknown tool names and gate failure. A canary test is evidence for tested paths, not proof that all possible confidential information is excluded. Review actual outbound inventory and explicitly document allowed fields, residual risks and provider processing/retention considerations. No claim of zero retention, complete anonymisation, regulatory compliance or provider terms without verification.

Production extensions remain: authenticated per-user RBAC, data classification and approved deployment configuration, organisation-controlled retention/encryption, DLP and governance review, approved private inference or self-hosted model. A private endpoint does not automatically guarantee data residency or no retention.

## 7. UI and operational workflow

Add a single Discovery view using the accepted charcoal/teal dual-theme design, typography and navigation. Do not redesign Requests, Decision Receipt, Audit or Evaluation. Preserve Requests navigation clearing stale selections. Use existing service methods and state handling rather than direct database mutations.

- Local scan button; clearly distinguish scan progress/failure, last successful scan and dataset version. No inference charge or background worker.
- Actual counts: source records scanned (defined denominator), unique flagged records, findings by category and linked/open cases; priority from explicit rules, not LLM guesses. No invented demo metrics.
- Filter by domain, finding category, severity and status. Show reason, observed/comparison facts, evidence references and whether investigation is supported.
- Explicit create/open investigation control; no duplicate requests on rerun. Navigate to existing case workspace. Return to Discovery or Requests deterministically.
- Existing mode controls: sample as safe default, live requires explicit owner/user confirmation and existing API-key guard and budgets. No paid scan, no automatic mass investigations, no implicit replay-to-live transition.
- Show privacy summary (approved fields/categories, not raw excluded values or secrets) and local/external boundary. Label prototype and synthetic data clearly.
- Evaluation view reports measured discovery and agent results separately, with sample/live/replay labels and actual denominators. Show not run/unavailable honestly.

Verify normal browser zoom, both themes, long names, narrow layout, navigation, reruns, refresh and failure states with real browser if available; do not equate AppTest or HTTP 200 with visual verification.

## 8. Implementation checkpoints (Phase 5.5)

Keep these checkpoints small, with focused review and commit per accepted slice. Do not repeatedly run the full suite for cosmetic changes; run it at each meaningful integration gate and final acceptance. No paid calls in Phase 5.5 unless separately authorised for a narrowly specified smoke test.

| Checkpoint | Work | Acceptance gate |
|---|---|---|
| 5.5A — design reconciliation | Inspect code and frozen contracts; document actual seams, detector feasibility, schemas, migration plan, threat model and exact files | Owner approves bounded design; Phase 5 accepted; extension branch from verified baseline |
| 5.5B — dataset and scanner | Reproducible generator, local deterministic detectors (vertical-slice path only; all statistical detectors deferred past 5.5F), findings/scan store | Repeatable offline scan, no network, correct edge cases, independent truth manifest, no legacy fixture changes |
| 5.5C — privacy projection and outbound gate | Explicit per-tool projections, alias mapping, full outbound validation, safe traces | Fake SDK client captures the final `messages.create` kwargs; canaries and cross-case tests; receipt/evidence integrity preserved; live fails closed |
| 5.5D — investigation bridge | Versioned case/snapshot adapter, request linkage, idempotency, lifecycle and audit integration | Supported findings become valid requests using existing service; unsupported signals stay leads; concurrent/rerun/stale cases tested |
| 5.5E — UI integration | Discovery view, filters, scan and create/open workflow; privacy indicators | Actual results, existing UI unchanged, both themes and navigation checked, no hidden live calls |
| 5.5F — independent acceptance | Review full extension delta against baseline, migrations, actual payloads, oracle separation, regression and security tests | Ruff, format, full pytest and green CI; owner visual acceptance; independent reviewer resolves material findings; merge only after approval |

The sequence may change after actual code inspection, but no discovery-triggered live path may become usable before the privacy gate and bridge are accepted. Keep the extension disabled by default until integration is complete. Commit accepted slices only; do not push/merge unreviewed code to main. If scope or compatibility cannot be resolved cheaply, finish v1.1 release independently and retain this extension as a follow-up branch.

## 9. Phase 6 — evaluation and replay

### Discovery evaluation (no API cost)

Benchmark fixed seeded datasets including about 1,000 and 10,000 records; optional 50,000 if affordable on the local machine. Record hardware/runtime, generator and detector versions, elapsed time, counts and resource observations. Separate generation from scan timing. Avoid claiming production throughput from a small local benchmark.

Use independently planted, versioned anomalies and benign near-misses. Define evaluation units per detector (e.g. duplicate groups rather than double-counting rows). Match findings to expected labels using stable keys. Report true positives, false positives, false negatives, precision = TP/(TP+FP), recall = TP/(TP+FN), and per-detector counts; use N/A when denominator is zero. Review statistical detector findings and label uncertainty; synthetic labels do not establish real-world accuracy. No oracle in detector input or model context. Establish acceptance thresholds before inspecting held-out results; exact thresholds depend on the approved detector contract, not invented outcomes. Exact deterministic fixtures should pass their defined cases and near-misses; report all failures honestly.

### Agent evaluation

Retain the original eight-case oracle and evaluate them independently with the final compatible privacy path. Report outcome correctness, receipt verification, evidence coverage, failure classifications, retries, model/tool counts, latency, usage and estimated cost with dated pricing assumptions. A correct recommendation is not proof that every free-text statement is true. The one previously reported successful IT-001 smoke is historical, not a new evaluation result.

Add a small preselected representative set of supported discovery-generated requests (finance and IT) after the bridge is accepted. Do not send all findings to the LLM. Preflight the exact case list, model, limits and maximum authorised spend; obtain owner approval for live evaluation. Record failed/blocked cases without retrying indefinitely. Keep existing per-run budgets and stop on unexpected spend or privacy failure. Record actual calls and capture eligible traces only; never generate fake model activity to fill replay. Offline/sample runs are not live performance evidence.

### Regression, failure and privacy gates

- Original eight cases and accepted backend tests remain green; investigate any regression rather than updating expectations to match broken behavior.
- Repeat scans, restart/recovery, simultaneous scan/request creation, duplicate source records, changed snapshots, unsupported finding categories and terminal cases.
- Corrupt/missing data, decimal and currency mismatches, missing history, legitimate exceptions, untrusted strings and error paths.
- Invalid aliases, cross-case references, stale evidence, altered receipt, stale approval, budget exhaustion, gate rejection and no-network guarantees.
- Test DB migration/rollback or extension isolation, original database compatibility, no raw fixture/trace secrets in commits or exports.
- Confirm findings/recommendation/approval counts are genuine and no action can happen without human authorisation.

## 10. Phase 7 — release and recruiter presentation

README: current features, architecture diagram, local-vs-external boundary, reproducible setup, example scan and investigation, measured results, screenshots, privacy controls and residual risks, sample/live/replay distinctions, synthetic-only scope and production roadmap. Update architecture and handover via versioned extension docs; preserve the frozen v1.1 specification. Clearly distinguish shipped features from proposed features in release notes.

Demo: run local scan; inspect a finding; create/open its request; demonstrate privacy-filtered evidence; review verified Decision Receipt; approve simulated action; show audit history and measured evaluation. Use sample/replay for zero-API-cost recruiter demo. Explain that local scan identifies signals and the LLM investigates selected cases, not that Claude scans the whole DB.

Release checks: fresh clone and setup, appropriate licence decision, inspect staged and tracked contents and Git history for secrets, review public trace sanitisation, exclude `.env`, runtime DBs, unreviewed reference screenshots, sensitive logs and local alias mappings; verify author identity/email disclosure preferences; green CI; owner-approved version/tag and release notes. Do not publish real credentials or data.

Suggested pitch once implemented and verified: “Veylattice locally scans synthetic enterprise records for risks, investigates selected findings through privacy-filtered tools, and produces evidence-linked, policy-verified recommendations for human approval. It combines deterministic analytics and agentic AI without giving an LLM unrestricted database access.”

Interview discussion: why local detection scales; what information crosses the boundary; how projections preserve meaningful investigation; why model recommendations must be verified; trade-off between minimisation and diagnostic context; measured detection quality; cost caps; false positives; production constraints. Avoid claiming the app can discover every unexpected issue, protect all possible sensitive data, or replace human decision makers.

## 11. Non-goals and scope guardrails

No live enterprise data ingestion, arbitrary SQL generation, continuous monitoring, scheduled scans, background workers, multi-agent architecture, enterprise authentication, real remediation, automatic payments, grant of software access, advanced ML pipeline, production-grade DLP or public hosted service in this extension. No additional provider or paid dependency without a separate decision. The core extension should be a single thin vertical slice before more detector coverage. Do not add a feature simply because it sounds impressive; it must preserve the verified workflow and be demonstrable and measurable.

## 12. AIOps direction — separate optional follow-up

The IT licence and access scenarios are IT operations use cases, but conventional AIOps also involves telemetry, incidents and infrastructure. To establish that capability directly, propose a bounded **v1.3 or separately approved v1.2 follow-up**, only after the core extension passes its gates. Do not silently add it to Phase 5.5.

One synthetic scenario is sufficient: a service experiences elevated error rate and latency after a deployment. Local time-window analysis correlates structured metrics with a synthetic deployment event; it raises a finding when explicit thresholds and minimum sample sizes are met. The agent receives only approved aggregates, opaque service references and a limited timeline, requests more scoped evidence, considers alternatives (correlation is not causation), and recommends a human-reviewed diagnostic or simulated remediation action. Keep raw logs, tokens, hostnames, IPs and payloads out of the model unless an explicit safe contract exists. A new domain/policy/outcome and receipt-check specification is required; do not repurpose invoice or access rules. Evaluate normal traffic spikes, absent data, unrelated deployments, known planted incident patterns and false positives. No real cloud changes or monitoring integration.

Later ideas: resource/cost anomalies, repeated failures, authentication patterns, event correlation and approved runbooks. Each requires its own data, privacy and policy contract. No claim of infrastructure monitoring or autonomous remediation until implemented and evaluated.

## 13. Handover entry and immediate next action

Record in `docs/HANDOVER.md`: owner requested the proactive discovery + privacy extension; proposed scope is `docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md`; the Phase 5 review is accepted at `f9d9b65` and owner-verified remote CI remains the outstanding prerequisite; Phase 5.5 design reconciliation precedes implementation; Phase 6 includes discovery benchmarking, actual outbound privacy audit, original and selected generated-case live evaluation and genuine replay; Phase 7 publishes measured outcomes and limitations. Infrastructure AIOps telemetry is a separately approved follow-up. Note the baseline commit and any discrepancies discovered locally.

Immediate next step: documentation-only local reconciliation. Read the actual repository, verify the current baseline, compare the proposed contracts to the implementation, identify minimal changes and blockers, and return a short feasibility matrix. Save this proposal and update the handover; do not edit runtime code, migrate databases, run paid calls or change frozen v1.1 docs. Do not commit or push until owner approves the reconciled documentation. The Phase 5 review is accepted; once owner-verified green remote CI is confirmed, proceed to 5.5A and implement one accepted slice at a time.


## 14. Required compatibility worksheet (complete locally before approval)

Claude must fill this worksheet using actual file paths, symbols, tests and contracts; do not copy hypothetical module names as confirmed implementation details. Keep the report concise and link it from HANDOVER.md. Mark each item compatible, needs a narrow change, or blocked.

| Area to inspect | Required decision/evidence |
|---|---|
| Baseline and review | HEAD/origin, tracked status, Phase 5 independent result and actual CI status; preserve untracked files and stash |
| Models, fixtures and source repository | Entity fields, lookup scope, snapshot identity, generated dataset namespace; which detectors can be expressed honestly |
| Policy evaluator | Supported findings, exact policy thresholds and outcomes; leads that cannot yet enter investigation |
| Investigation entrypoint and service | How a new immutable case is created and bound to the existing workflow without bypassing state checks |
| Agent and tool dispatcher | Exact paths for initial context, tool responses, native tool-use argument translation, observed ledger and limits |
| Model transport | Where all external payloads are assembled; fake SDK client capturing the final `messages.create` kwargs; any SDK-added content; safe handling of retries and errors |
| Evidence and receipts | Canonical evidence reference resolution, alias scope, projection version and snapshot binding; receipt recomputation remains authoritative |
| Persistence and audit | Separate or additive storage design; atomicity, uniqueness, recovery, legacy compatibility and rollback |
| UI | Existing navigation and service integration, actual counts, privacy summary, explicit investigation action, dark/light theme |
| Evaluation and replay | Independent truth manifests, original eight-case oracle, test coverage, actual trace format and safe replay compatibility |
| Security and release | Residual privacy risks, synthetic-only statement, secrets exclusion, provider data-handling verification and accurate positioning |

Return a proposed changed-file list grouped by checkpoint, any unavoidable changes to existing files, schema/API contracts needing approval, estimated complexity (small/medium/large, not a time promise), and the minimum vertical slice. Identify decisions that can be deferred. If the extension is materially larger than expected, recommend finishing the original v1.1 release first instead of compromising accepted guarantees. Do not implement during reconciliation.

## 15. Checkpoint handoff and definition of done

For each authorised checkpoint, report:

1. Scope completed and exact changed files; explicitly list what was deliberately not changed.
2. Contract decisions, risks, limitations and any deviation from this plan; no unapproved scope expansion.
3. Tests executed and actual results, including pre-existing regression coverage; report skipped checks and why.
4. Git status, checkpoint commit/branch if authorised, and actual remote CI status if available; never equate a local pass with CI verification.
5. Next smallest actionable task and whether owner approval or an independent review is required.

Final acceptance requires an actual local scan of the generated dataset, real finding counts and accuracy measurements, at least one supported finding successfully following the unchanged investigation/approval/audit workflow, evidence that external payloads obey the approved privacy contract, preservation of all v1.1 guarantees, actual live and replay evidence if authorised, both UI themes checked, green CI and independent review. A detector, model call or visual demo alone is not completion. No hidden live calls, artificial trace records, fabricated benchmark results or unsupported production-security claims.

## 16. Copy-ready kickoff instruction

Use this instruction in a new or existing Claude Code session after placing this document in the repository:

```text
Read docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md in full.
This is the consolidated owner-approved direction, not authorisation
for unrestricted implementation. Follow section 0 first.

Reconcile the plan against actual local code, frozen v1.1 documents,
current Git state and tests. Complete the section 14 compatibility
worksheet. Record the plan and pending decisions in docs/HANDOVER.md.
Identify the smallest safe vertical slice and exact integration points.

Independent Phase 5 acceptance is complete (baseline f9d9b65);
confirm owner-verified green remote CI before Phase 5.5 development.
Do not edit runtime code, migrate databases, read secret values,
make paid API calls, switch branches, commit or push in this task.
Preserve the existing UI, eight cases, tests, receipt integrity,
policy enforcement, human approval and audit guarantees.
Report blockers, proposed changed files and decisions requiring approval.
Stop after documentation reconciliation.
```

The owner will explicitly authorise subsequent checkpoints. This document is intended to replace conversational handoffs, not to override repository safety instructions or the frozen v1.1 contract.
