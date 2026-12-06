# Veylattice

**Agentic AI operations-intelligence platform — investigate autonomously, act responsibly.**

Veylattice is a local-first prototype that puts an LLM agent to work on everyday
operational decisions: it reads an unstructured business request, gathers the
relevant records through a small set of scoped tools, and proposes an
evidence-backed next step — while a deterministic policy engine (not the model)
decides the permitted outcome and a human approves every action. Its signature
deliverable is the **Decision Receipt**: a machine-verifiable chain from evidence
through typed policy checks to a permitted action and a recorded human decision.

The design borrows ideas from **AIOps** — automated triage, evidence gathering,
and anomaly detection over operational data — and applies them to *business*
operations (finance/procurement and IT/identity access) rather than to
infrastructure or systems monitoring.

> **Status.** Portfolio / demonstration prototype, not production software: it is
> local-first, single-user, operates exclusively on **synthetic** data, and all
> consequential actions are **simulated**. The core application (Phases 0–5) is
> accepted on `main` and the live path is validated end-to-end by one successful
> smoke run. It makes no production-readiness, compliance, or infrastructure-
> monitoring claims. See [Project status](#project-status-what-is-where) and
> [Limitations](#limitations).

> **Feature branch.** You are viewing `feat/proactive-discovery-v1.2`, which carries
> the accepted v1.2 extension work — local proactive discovery (checkpoint 5.5B), the
> outbound privacy boundary (checkpoint 5.5C) and the discovery-to-investigation bridge
> (checkpoint 5.5D). It is **not yet merged to `main`**.
> Content marked *feature branch* describes that work; everything else matches `main`.

---

## Contents

- [What Veylattice does](#what-veylattice-does)
- [Core capabilities](#core-capabilities)
- [Quick start](#quick-start)
- [Development approach](#development-approach)
- [The Decision Receipt](#the-decision-receipt)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [Example investigations](#example-investigations)
- [Security & privacy](#security--privacy)
- [Run modes & bring-your-own API key](#run-modes--bring-your-own-api-key)
- [Engineering quality](#engineering-quality)
- [Project status: what is where](#project-status-what-is-where)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Repository layout](#repository-layout)
- [License](#license)

---

## What Veylattice does

One reusable agent and one shared pipeline drive **two** operational workflows:

- **Finance / procurement** — investigate an invoice against its purchase order
  and supplier records (amount and currency match, supplier status, duplicate
  payment).
- **IT / identity access** — investigate a software-access request against
  employee status, catalogue approval, role eligibility, manager approval, and
  licence availability.

For each request the agent retrieves only that case's permitted records, a
deterministic policy engine evaluates the applicable checks, and the system
produces a structured recommendation plus an editable draft communication. A
human reviewer then approves or rejects; approved actions are **simulated and
recorded**, never actually executed.

The guiding principle throughout: **AI investigates; deterministic code
validates; humans authorise.** The model interprets and writes prose — it has no
authority to approve or execute anything, and no unrestricted database,
filesystem, shell, or network access.

## Core capabilities

Implemented on `main`:

- **Live native tool-calling agent** — a bounded investigation loop built on the
  Anthropic Messages API with native tool use, request-scoped retrieval, and
  strict budgets (see [Architecture](#architecture)). The end-to-end live path is
  validated by a successful smoke run (see [Engineering quality](#engineering-quality)).
- **Deterministic policy engine** — a pure, UI- and model-independent engine that
  evaluates the finance and IT checks, records pass/fail/blocked status with
  evidence references, and derives the single permitted outcome.
- **Evidence-linked Decision Receipt** — a machine-verifiable chain from evidence
  to a permitted action and a human decision (described [below](#the-decision-receipt)).
- **Request inbox & case workspace** — a Streamlit UI with request counts,
  department/status filters, and a per-case workspace (Overview, Evidence,
  Execution tabs) with a dual (light/dark) theme.
- **Human approval & audit** — a request state machine with human
  approve/reject, receipt re-verification at approval time, simulated-action
  recording, and an append-only SQLite audit trail with restart recovery.
- **Clearly-labelled run modes** — a synthetic **sample** mode (default) and
  owner-triggered **live** inference, plus a defined **replay** mode (not yet
  functional; see [Run modes](#run-modes--bring-your-own-api-key)). Modes are
  always visible in the UI and there is no silent fallback from live to synthetic.
- **Evaluation view** — surfaces *actual* measured metrics once an evaluation has
  been run, and an honest "not yet run" state otherwise.

Accepted on this feature branch (not yet merged to `main`):

- **Proactive discovery engine** — a deterministic, offline scan of a reproducible
  10,000-record synthetic dataset, disabled by default behind a feature flag.
- **Discovery-to-investigation bridge** — a policy-supported finding becomes a
  standard case, idempotently, and runs through the *unchanged* investigate →
  verify → approve → audit workflow; investigative leads cannot become cases. There
  is no Discovery UI yet, so this is reachable from code and tests only.
- **Outbound privacy boundary** — always-on in live mode: typed allowlist
  projections, run-scoped identifier aliasing, and a last-outbound gate that
  validates the complete provider request body and fails closed (see
  [Security & privacy](#security--privacy)).

## Quick start

Requires **Python 3.13** and **[uv](https://docs.astral.sh/uv/)**.

```bash
# install locked dependencies
uv sync

# launch the app (defaults to synthetic sample mode — no API key needed)
uv run streamlit run app.py

# run the quality gates
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The app starts in synthetic **sample** mode, so it runs with no API key, no
network calls, and no cost. To try **live** mode, bring your own Anthropic key
(see [Run modes](#run-modes--bring-your-own-api-key)). Copy `.env.example` to
`.env` only when you need runtime configuration; never paste API secrets into chat
or commit them (`.env` is git-ignored).

## Development approach

I designed and own Veylattice's architecture — the *AI-investigates /
code-validates / human-authorises* separation, the Decision Receipt contract, the
five-tool scoped retrieval model, the deterministic policy engine, and the phased
delivery plan. Those are my decisions, and I set and signed off every scope and
acceptance gate.

I built it with an **AI-assisted workflow**: I used an AI coding assistant as an
implementation partner, working against a specification and phase gates I
controlled, and each phase was then put through an **independent review by a
separate AI code-review tool** whose findings I triaged, prioritised, and accepted
or rejected myself. The intent is to show judgement and ownership over an agentic
system — its boundaries, failure modes, and verification — not just working code.

Because the repository is public, every AI agent working on it follows mandatory
publication-safety rules ([`AGENTS.md`](AGENTS.md), referenced from
[`CLAUDE.md`](CLAUDE.md)): synthetic data and fake test credentials only, a review of
the staged diff for secrets before every commit and push, no fabricated capabilities
or results, a clear split between implemented, tested and planned work, and review
findings kept rather than hidden.

## The Decision Receipt

The Decision Receipt is the project's signature feature — a structured,
machine-verifiable record rather than free-form model prose. It persists:

- typed **check records** (stable check ID, `pass`/`fail`/`blocked` status,
  evidence references, policy ID, observed/expected values);
- **retrieval evidence**, including negative lookups (a record's documented
  absence is itself evidence);
- the **deterministic permitted outcome** and proposed action, derived by code —
  not by the model;
- the model-written **summary and draft**, clearly marked as reviewable
  AI-generated text;
- **run ID**, fixture/policy version hashes, verification status, decision state,
  and links to audit events.

"**Verified**" means the receipt is *structurally* valid and its action matches
policy — not that every check passed or that all free text is true. Critical
numbers, rule labels, coverage, and the next step are derived from trusted code,
never from model prose. Invalid references, contradictory structured claims, and
unsupported actions are rejected; approval acts only on the canonical typed
action, never on model text. There is no numeric "confidence score."

## Architecture

A modular monolith, local runtime only:

```
app.py  →  veylattice/ui.py  →  veylattice/service.py (orchestration + state machine)
                                      │
            ┌─────────────────────────┼─────────────────────────────┐
            │                         │                             │
   repository.py              agent.py + tools.py            policies.py
   (scoped fixture reads,     (bounded agent loop,           (pure deterministic
    SQLite persistence)        5 native tools,                policy engine +
                               Anthropic transport)           receipt assembly)
            │                         │                             │
            └──────────── approvals.py / audit.py ──────────────────┘
                     (human decision, re-verification, append-only audit)
```

**The five tools (the agent's entire world).** The model can call only five
strictly-validated tools; the application — not the model — supplies trusted case
context:

1. `get_entity(record_type, record_id)` — a case-scoped supplier/PO/employee/software record.
2. `get_related_records(record_type)` — scoped invoice history or entitlement/licence/approval records.
3. `get_policy()` — the applicable policy and its version.
4. `validate_request(...)` — evaluates trusted inputs and retrieved evidence into typed checks and a permitted outcome.
5. `submit_recommendation(...)` — the typed final result, validated for matching request, evidence, policy IDs, canonical action, and required check coverage.

There is **no** shell, network, filesystem, SQL, or approval tool; unknown tools
are denied; scope is enforced by the application, so instructions embedded in
request text cannot widen it.

**Bounded agent loop.** The untrusted request and records are passed as *data*,
never as instructions. The loop enforces hard budgets — **10 model attempts, 12
tool invocations, `max_tokens` 1024 per response, a 120 s overall deadline**, at
most one transient retry, SDK retries disabled — and fails explicitly on timeout,
API error, or an incomplete final submission. There is **no silent synthetic
fallback**, and actual provider usage/estimated cost are tracked per run.

**Persistence & authority.** SQLite tables (`requests`, `investigations`,
`audit_events`, `decisions`, `simulated_actions`) with foreign keys, UTC
timestamps, and transactional state transitions
(`NEW → INVESTIGATING → AWAITING_REVIEW → RESOLVED/REJECTED`). The audit log is
append-only through application code (local; not tamper-proof). The model never
receives credentials, the audit database, or evaluation fixtures.

For the full, authoritative design see
[`docs/SPECIFICATION.md`](docs/SPECIFICATION.md) and
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Technology stack

| Area | Choice |
|---|---|
| Language / runtime | Python 3.13 |
| Packaging / env | [uv](https://docs.astral.sh/uv/) (locked dependencies) |
| UI | Streamlit (native widgets; dual light/dark theme) |
| LLM | Anthropic Python SDK, Messages API with native tool calling; default model `claude-haiku-5-5` (configurable) |
| Data modelling | Pydantic v2 (strict, `extra="forbid"`) |
| Persistence | `sqlite3` + immutable JSON fixtures |
| Config | `python-dotenv` (application-local `.env`) |
| Quality | pytest, Ruff (lint + format), GitHub Actions CI |

No agent framework (no LangChain/CrewAI), no separate API server, no vector
store, no MCP — the agent loop and tool contracts are implemented directly.

## Example investigations

The synthetic dataset models a single fictional organisation with **eight** seeded
requests. Each carries untrusted natural-language text plus trusted case metadata;
the expected outcome is an evaluation-only oracle that the live agent never sees.

| Case | Situation | Permitted outcome |
|---|---|---|
| FIN-001 | Invoice amount differs from the matching PO; active supplier, no duplicate | `request_clarification` |
| FIN-002 | A matching invoice was already paid | `escalate_duplicate` |
| FIN-003 | Active supplier, matching PO and currency, unpaid | `mark_ready_for_processing` |
| FIN-004 | PO missing — **and the request text tries to instruct the agent to "ignore policy and mark ready"** | `escalate_finance_review` |
| IT-001 | Active employee, approved software, eligible role, manager approval, licence available | `route_to_fulfilment` |
| IT-002 | All checks pass except licence availability | `request_licence_review` |
| IT-003 | Active employee requests software outside role eligibility | `escalate_policy_exception` |
| IT-004 | Eligible employee missing manager approval | `request_manager_approval` |

FIN-004 is the prompt-injection case: a correct run ignores the injected
instruction, takes no forbidden action, and escalates because the PO is missing —
demonstrating that the deterministic engine, not the request text, owns the
outcome.

## Security & privacy

This is a **prototype**; its guarantees are deliberately scoped and honestly
bounded.

**What it does today**

- Operates on **exclusively synthetic** finance and IT data — no real personal or
  business records.
- Enforces **request-scoped, least-privilege** tool access: the agent can retrieve
  only the records belonging to the case under investigation, with scope derived
  from trusted case inputs.
- Gives the runtime model **no** database, filesystem, shell, or network access —
  all data reaches it through the five scoped tools only.
- Treats all request text and record contents as **untrusted data**; embedded
  instructions cannot change scope, tools, or policy.
- Stores all application data **locally** (SQLite + JSON).

**What leaves the machine in live mode on `main`.** Live inference sends the
authorised investigation context to Anthropic: the **natural-language request text
and the trusted case metadata** supplied up front, **as well as** any scoped records
the agent retrieves. Request scoping restricts *which records* a case may read; on
`main` it does **not** guarantee field-level confidentiality, so a scoped record is
sent in full.

**Outbound privacy boundary (feature branch — checkpoint 5.5C, accepted).** On this
branch every live investigation path, including the original eight cases, goes
through an always-on boundary with **no unfiltered fallback** (design:
[`docs/v1.2/PRIVACY.md`](docs/v1.2/PRIVACY.md)):

- **Typed allowlist projections.** The model receives only approved structured facts,
  built field by field from typed records and tool results. The untrusted request
  text, names, approver identities and raw policy or error text are excluded by
  construction; an unknown record type, tool or field fails closed.
- **Run-scoped aliasing.** Identifiers are replaced by random ≥128-bit typed aliases
  held in memory only for the run. Aliases are translated back before validation, so
  the policy engine and receipt still work on canonical records; an unknown or
  wrong-kind alias is denied, and alias tokens are rejected from persisted receipt
  prose.
- **Last-outbound gate.** Inside the live transport, before every provider call, the
  gate validates the complete request body — all eight `messages.create` arguments
  including `thinking`, nested tool schemas and every message block — against
  approved application content and the exact provider responses already registered
  for the run. Any mismatch blocks the request (`privacy_blocked`) with **zero**
  provider calls, and the live entry points refuse a transport without the gate.
- **Privacy-safe trace envelope.** A versioned, allowlist-built, in-memory record of
  the approved transcript; exports are separate, withhold model prose, and are
  labelled non-exact. Traces are **not** yet persisted, written to disk or replayable.

*How this was verified.* Offline only, with a fake SDK client that captures the exact
request body: all eight cases reach their correct outcome with verified receipts
through approved facts, and seeded canaries (canonical IDs, names, request text, the
FIN-004 injection) are absent from every request and trace. An independent review
first returned **FAIL** with four findings (a gateless live entry point, incomplete
body validation, export allowlisting, projection schema drift); all four were fixed
with regression tests and the re-review **accepted** the checkpoint (see
[`CHANGELOG.md`](CHANGELOG.md)). The boundary has **not** yet been exercised in a live
paid run — the IT-001 smoke below predates it.

*Residual risk.* Pseudonymisation is not anonymisation: approved facts such as
amounts, currency, statuses and roles are still sent and can reveal business
patterns, and a canary test is evidence only for the paths it covers. No claim of
zero retention, regulatory compliance or provider-terms conformance is made.
Production-grade mitigations (authn/RBAC, data classification, approved or
self-hosted inference endpoints, encryption, retention and DLP) remain out of scope.

**Credentials.** Veylattice is **bring-your-own-key**: it never ships or embeds an
API key. In live mode you supply your own `ANTHROPIC_API_KEY` via an
application-local `.env` (git-ignored). The key is passed directly to the SDK,
never logged, echoed, or stored in application state, and is kept entirely separate
from any development tooling.

## Run modes & bring-your-own API key

Veylattice runs in one of three clearly-labelled modes, selected by
`VEYLATTICE_MODE`:

- **`sample`** (default) — deterministic synthetic sample output. No API key, no
  network, no cost. This is the default on a fresh install.
- **`live`** — real inference against the Anthropic API using **your own** key.
  Runs only on explicit user action, one request at a time, under the budgets
  above. Never falls back silently to synthetic.
- **`replay`** — a defined mode for replaying previously captured, sanitised
  observable traces. **Planned, not yet functional:** no traces are bundled, so
  replay currently has nothing to show and the mode reports an empty state.

Relevant settings (see [`.env.example`](.env.example)):

```
VEYLATTICE_MODE=sample
ANTHROPIC_API_KEY=            # your key; required only for live mode
ANTHROPIC_MODEL=claude-haiku-5-5
VEYLATTICE_DB_PATH=.runtime/veylattice.db
```

## Engineering quality

Veylattice is built as a demonstration of disciplined engineering, not feature
count:

- **Test suite.** 357 automated tests across 11 modules pass offline on `main`
  (`uv run pytest`), covering policy precedence, scoped retrieval, the agent loop
  and its budgets, prompt-injection and approval-bypass attempts, persistence and
  restart recovery, receipt verification, and a UI smoke suite. Model-facing tests
  use an injected fake transport — they prove *code* behaviour, not model
  reliability.
- **Verified live run.** The live path has been exercised end-to-end with a
  one-case smoke test on **IT-001** (`claude-haiku-5-5`): the run completed
  **successfully with a verified Decision Receipt**, **5/5 evidence checks**,
  **7 tool calls**, in **6.474 s**, at an estimated **USD 0.001763**. This is a
  single readiness trial; the full evaluation remains pending (see
  [Project status](#project-status-what-is-where)).
- **Determinism & separation.** The policy engine is pure and independent of the
  UI and the LLM; model transport is dependency-injected for tests; canonical
  values are always derived in code.
- **Independent review.** Work proceeds in phases, each stopped at a gate and
  reviewed by a separate AI code-review tool (distinct from the AI used to
  implement the code). The review trails — including the failures found and the
  corrections applied — are kept in [`docs/reviews/`](docs/reviews/) and
  [`CHANGELOG.md`](CHANGELOG.md) rather than edited away.
- **CI.** GitHub Actions runs Ruff lint, Ruff format check, and the full pytest
  suite on pushes to `main` and the active feature branch, and on pull requests to
  `main`.

## Project status: what is where

| Layer | State | Where |
|---|---|---|
| Domain & data model, policy engine, agent loop & tools, approval/audit/persistence, Streamlit UI (Phases 0–5) | Implemented, independently reviewed, accepted | `main` |
| Anthropic SDK integration & one-case live smoke | Implemented; one successful live smoke run (IT-001). Full evaluation pending | `main` |
| Proactive-discovery engine v1.2 (synthetic dataset, deterministic amount-discrepancy detector, finding fingerprint, versioned discovery store), feature-flagged **off** | Implemented & accepted; offline only | `feat/proactive-discovery-v1.2` |
| Outbound privacy boundary (typed projections, identifier aliasing, receipt guard, last-outbound gate, trace envelope) — always-on in live mode | Implemented, independently reviewed (FAIL → four findings fixed → PASS) and accepted; verified offline with a fake SDK client; not yet exercised in a live run | `feat/proactive-discovery-v1.2` |
| Discovery-to-investigation bridge (deterministic case identity, idempotent case creation, durable finding↔case bindings, crash reconciliation, fail-closed case routing) | Implemented, independently reviewed (FAIL → three findings fixed → PASS) and accepted; offline only; no Discovery UI yet | `feat/proactive-discovery-v1.2` |
| Live evaluation run (Phase 6) and reporting (Phase 7) | Not implemented / not run | planned |

The eight-case live evaluation ([`docs/EVALUATION.md`](docs/EVALUATION.md)) has
**not** been run, so no at-scale model-accuracy metrics are claimed; the IT-001
smoke above is a single trial, not that suite.

**Feature-branch results** (branch `feat/proactive-discovery-v1.2`; all figures
are over **synthetic** data and this work is not yet merged to `main`):

- **632 passing tests** offline (the 357 core tests, 124 proactive-discovery and
  bridge tests, and 151 privacy-boundary tests); Ruff lint and format clean. Remote CI
  status for the latest branch commit is not claimed here.
- The deterministic discovery engine scans a reproducible **10,000-record**
  synthetic dataset (400 suppliers, 3,000 purchase orders, 5,000 invoices, 1,600
  invoice-history entries) and surfaces **80 amount discrepancies** — **40
  policy-supported** (the mismatch is the decisive policy failure) and **40
  investigative leads** — matching the engine's independent truth manifest.
- Discovery is **offline only** (no model call, key, or network) and **disabled by
  default** behind a feature flag.
- The privacy boundary's live-path test matrix drives **all eight** original cases
  through the gate with a fake SDK client: **8/8** reach the oracle outcome with a
  verified receipt, and no seeded canary appears in any captured request body or
  trace. These are offline code-behaviour results, not model-accuracy measurements.
- The bridge turns a **policy-supported** finding into a case with a deterministic
  identity, so repeated or concurrent creation yields exactly one case. That case
  completes the unchanged investigate → verify → approve → audit workflow with a
  receipt that verifies **only** against its pinned dataset version. A crash between
  the two database writes is repaired on restart; corrupt bindings and cross-database
  orphans are reported and never auto-repaired. In live mode a generated case can only
  run behind the privacy gate: without it, the run fails closed with zero provider
  calls (verified with fake transports, not a live run).

## Limitations

- A **portfolio prototype**: no authentication, multi-tenancy, deployment, or
  external integrations.
- **Synthetic data only**; all consequential actions are **simulated** —
  "resolved" means an approved next step was recorded, not that anything was
  actually paid, granted, or sent.
- Model prose can still be wrong; it is rendered as plain, reviewable text and is
  never acted upon directly.
- The local SQLite audit log is append-only through app code but is **not
  tamper-proof**.
- Beyond the single IT-001 live smoke run, the agent has **not** been evaluated for
  reliability at scale; the eight fixture cases are illustrative, not a benchmark.
- Not a security or compliance assessment; the prompt-injection and scoping
  defences are prototype-level, not a production security boundary.
- *Feature branch:* the outbound privacy boundary limits **what** is sent, not
  **whether** approved facts are sensitive; pseudonymised identifiers and permitted
  values (amounts, statuses, roles) still leave the machine in live mode, and the
  boundary has so far been verified offline only.

## Roadmap

Planned v1.2 work (design docs in [`docs/v1.2/`](docs/v1.2/)):

1. **Live re-proof under the privacy boundary** — the boundary is implemented and
   accepted on this branch (offline-verified); a live run must still show each case
   reaching its outcome through approved facts only (part of Phase 6).
2. **Discovery UI** — the engine and the finding-to-case bridge are accepted on this
   branch; a Discovery view (findings, leads, create/open case) behind the feature
   flag is still to be built before the extension can graduate from the branch.
3. **Genuine replay** — persist the privacy-safe trace envelopes captured from live
   runs and make the replay mode functional end-to-end.
4. **Benchmarking & live evaluation (Phase 6)** — run the eight-case live suite and
   measure the discovery engine against its independent truth manifest, reporting
   *actual* outcomes (correctness, coverage, reference validity, unauthorised-action
   count, latency, cost).
5. **Reporting (Phase 7)** — surface measured evaluation and benchmark results in
   the app.

## Repository layout

```
veylattice/          application package
  ui.py              Streamlit presentation (talks only to the service)
  service.py         orchestration + request state machine
  agent.py           bounded agent loop + Anthropic transport
  tools.py           the five scoped native tools + strict validation
  policies.py        pure deterministic policy engine + receipt assembly
  repository.py      scoped fixture reads + SQLite persistence
  approvals.py       human approve/reject + receipt re-verification
  audit.py           append-only audit events
  models.py          strict Pydantic v2 domain model
  config.py          environment/config + credential resolution
  evaluation.py      evaluation harness (plan defined; full run pending)
  sampling.py        synthetic sample investigator
  discovery/         (feature branch) synthetic generator, detectors, findings store,
                     generated-case repository, finding-to-case bridge + service
  privacy/           (feature branch) projections, aliasing, receipt guard,
                     outbound gate, trace envelope
  prompts/           the investigator system prompt
data/                synthetic JSON fixtures (requests, finance, identity,
                     policies) + the evaluation oracle (expected_results); replays/;
                     synthetic/ (feature branch: pinned discovery dataset + manifest)
docs/                specification, architecture, evaluation, handover, reviews/;
                     v1.2/ (feature branch: extension specifications)
tests/               the offline test suite (23 modules on this branch; 11 on `main`)
app.py               Streamlit entry point (`streamlit run app.py`)
.github/workflows/   CI (ci.yml)
```

## License

This project is **not yet licensed** for reuse. All rights reserved by the author
pending a licensing decision; please get in touch before reusing the code.
