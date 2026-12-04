# Veylattice — v1.2 outbound privacy boundary (PROPOSED)

**Status: PROPOSED.** New document; additive to frozen v1.1. No frozen contract is amended.
This specifies the outbound privacy boundary required before any v1.2 (or existing) live
investigation sends data to the external model. It is a **synthetic prototype control**,
not a certification of production compliance.

## 1. Threat model

- The external model is an **untrusted processor**, not a privacy-enforcement point.
  Scoped tools constrain what the model may *ask for*, but not what a tool *returns*.
- Sensitive values can enter the outbound payload through many paths: initial request
  text, system prompt, tool schemas/descriptions, **every** tool result, error messages,
  assistant history including tool-use arguments, retries, and any replay→live transition.
- Even amounts, metrics and stable pseudonyms can be confidential or re-identifiable.
  **Pseudonymisation is not anonymisation.** Approved facts can still reveal business
  patterns (acknowledged residual risk).

## 2. Positive allowlist (deny by default)

Outbound content is built from **typed, explicitly constructed projections** per entity,
tool, and policy fact. Raw records are never serialised and then stripped. Unknown record
types, unexpected fields and missing projection rules are **denied**. Arbitrary text (raw
descriptions, comments, documents, policies) is **not** sent by default; only minimal
structured facts or approved policy summaries cross the boundary. If an essential fact is
unavailable, the investigation returns a **safe blocked** result and the provider is **not**
called with raw data. **There is no bypass switch in live mode.**

**Scope (owner decision 3): every live path, including the original eight cases.** The
projection + gate are an **always-on** property of released v1.2 live mode — **not** behind
the discovery feature flag. They protect discovery-generated cases **and** the original eight
fixture cases identically. There is **no unfiltered fallback**: a privacy-validation failure
fails closed (zero provider calls) for any case. Reconciliation with flag-off byte-identity:
the gate changes only the **live** outbound payload; the 357-test offline/sample/replay suite
makes no live call and is unchanged. The gate must **preserve the semantic correctness** of
existing investigations (deterministic outcome + verified receipt) even though the payload
intentionally changes. One successful v1.1 live investigation exists (IT-001 Phase 3 smoke,
run `ca97fd242eff409491defafaed63d966`, `route_to_fulfilment`, receipt verified); v1.2 must
re-prove that outcome under the gate and must **not** treat the historical smoke as evidence
that v1.2 works. The per-case approved-fact schemas (esp. FIN-004, §6) are the accepted,
workflow-level contract (ARCHITECTURE §7.6), designed and tested at 5.5C.

### 2.1 Field disposition (examples; final schema frozen at 5.5A/5.5C)

| Internal field (synthetic) | Model-facing disposition |
|---|---|
| Supplier name/contact/bank/tax id | Exclude; opaque case-scoped `supplier_ref` only where needed |
| Employee name/email/DOB/salary | Exclude; case-scoped ref + permitted role/eligibility facts |
| Invoice amount / PO amount | Permit **only** when classified necessary in this synthetic demo; else expose derived discrepancy or policy result |
| Approver identity / private notes | Approval status + scoped ref if needed; exclude raw notes |
| Internal policy documents | Approved structured clauses/thresholds + opaque evidence refs; no raw policy text |
| Unknown / unstructured input | Fail closed or a designed local transform; regex redaction alone is insufficient |

## 3. Aliasing

Aliases are **random, typed, ≥128-bit tokens generated per investigation** — not a hash of a
predictable identity. The both-direction `alias ↔ canonical` map lives **in memory only** for
the run; **there is no `discovery_alias_map` table** and the map is never persisted, returned
to the model, or serialised into a trace (finding 9). A **run-scoped inbound translator**
converts aliases back to canonical values **before Pydantic dispatch** for
`get_entity.record_id`, `submit_recommendation.request_id` and every
`findings[*].evidence_refs`, so ledger and citation checks still compare canonical values; an
unknown alias or an alias-kind mismatch is denied (`scope_denied`). Because the map is
in-memory, **a crashed run is recovered as `FAILED`, never resumed** — its aliases are
abandoned with the run. References cannot be reused across cases, guessed to bypass scope, or
confused with another record.

## 4. Preserving receipt correctness

Canonical local evidence, policy checks and snapshot digests remain **authoritative**.
Model-facing projections are provably derived from the exact snapshot but are **never** read
back as evidence. The dispatcher resolves aliases to canonical ids **before** authoritative
reads; recommendation citations are resolved and re-validated locally. The app never
compares a model-sanitised value to raw data as if byte-identical, never weakens citation
requirements, never replaces authoritative hashes, and never accepts unsupported free-text
claims. **Projection references do not enter the stored receipt.** Because model
summaries/drafts could repeat alias tokens, this is enforced concretely (finding 10):
**known alias tokens are rejected from persisted summary/draft fields.** The receipt-regression test
compares **trusted receipt fields** and authoritative verification **with and without** the
projection — **not** full receipt byte equality, since run ids and model prose legitimately
differ. Any future need to put a projection reference into the receipt is a separate v1.2
receipt amendment requiring its own stop-and-approve.

## 5. Last outbound gate

The gate is enforced **inside the live transport at the final SDK request-body boundary** —
the exact kwargs passed to `messages.create` in `AnthropicTransport.create_message` (`thinking`
included), **not** before a `ModelRequest` (there is no `AnthropicTransport.send`) — and is
**required at live-transport construction** (finding 4). Before **every** `messages.create` it
validates the **complete body** — system prompt, tool schemas, all tool results, and all prior
assistant blocks including tool-use arguments — against the approved structure and origins.
Arbitrary assistant text echoed into a later request must be explicitly handled or the request
**fails safely**.

**Provider-origin content cannot bypass the gate.** The accumulated conversation contains
parts that originate from the provider, not from the app's projections: model-generated
assistant text, model-produced `tool_use` arguments, and any provider **error payload**.
These are **untrusted** and are **never** exempt from validation merely because they are
already present in history. On every call the gate re-validates each provider-origin part
against the positive allowlist / approved structure; a provider-origin part that fails
validation causes the request to **fail closed** (zero provider calls) — it is never passed
through unchecked, trusted-by-position, or silently rewritten. This closes the path where a
model could smuggle sensitive text back out by echoing it into a later turn. Only **exact,
digest-registered** provider response blocks may be round-tripped to the **same provider/run**,
and never treated as app-origin facts (finding 10).
Credentials live solely in the transport authentication layer and never appear in prompts,
tool results, UI, traces or persisted failures. A **fake SDK client** captures the exact kwargs
passed to `messages.create` — the **provider request body, not raw HTTP bytes**. On gate
failure: a distinct, safe **`privacy_blocked`** result, **zero SDK calls** for the blocked
payload, and **no logging of the raw blocked payload**.

## 6. Original-case compatibility and prompt injection

FIN-004 embeds a malicious instruction in request/evidence text. The gate must not leak
arbitrary untrusted text merely to preserve an old live demo. The original fixture and the
offline injection regression tests are preserved. Approved structured facts must preserve
the relevant finance escalation while excluding the prohibited text; if a safe projection
changes the live protocol or causes an intentional privacy block, that behaviour is
documented, reported in evaluation, and approved as a versioned contract. No silently
removed assertion, relaxed gate, fabricated receipt, or unfiltered provider call to achieve
a passing score. **A blocked case is a genuine limitation to report.**

## 7. Trace capture and replay

Traces are allowlisted and sanitised: they carry the version identifiers
(`schema_version`/`projection_version`/`dataset_version`/`policy_version`), `model`, `mode`,
the ordered approved request/response blocks, `usage`, capture time and a **fidelity label**;
they **exclude** headers, credentials, **canonical ids**, the alias map, raw internal records,
the **truth manifest** and chain-of-thought. **Exported traces are kept separate from private
local captures**, and a redacted trace is **labelled non-exact**. Model output is untrusted and
reviewed before any display or publish — no claim of exact replay, no fabricated activity.
Sample and replay keep their v1.1 no-network guarantee.

## 8. Canary audit and tests

Seed distinctive synthetic canaries in restricted fields, free text, policy content, tool
results, errors, assistant history and cross-case records. Assert **absence** in every
actual model-bound message, permitted trace, sanitised failure and export; assert that the
**necessary facts remain** and correct outcomes stay possible. Test the positive allowlist
(unknown fields/types), nested structures, aliases, attempts to obtain unrelated records,
malformed input, encoded/unstructured text, retries, unknown tool names and gate failure.
A canary test is evidence for **tested** paths, not proof that all confidential information
is excluded. The actual outbound inventory, allowed fields, residual risks and provider
processing/retention considerations are documented explicitly. **No claim** of zero
retention, complete anonymisation, regulatory compliance or provider-terms conformance is
made without verification.

## 9. Current posture vs production (documentation)

- **Current (v1.1, unchanged):** synthetic-only data; request-scoped least-privilege tool
  access; no unrestricted DB/filesystem/shell/network for the model; local storage. But in
  live mode the full scoped records are sent to the provider — request scoping **does not**
  guarantee field-level confidentiality. (Already documented in README + HANDOVER §7.)
- **v1.2 adds:** the positive-allowlist projection + aliasing + last-outbound gate +
  sanitised versioned traces + a canary audit — the first actual outbound field-level
  control, applied to **every** live path (discovery-generated and the original eight),
  always on, with no unfiltered fallback.
- **Still production work (out of scope):** authenticated per-user RBAC; data
  classification + approved deployment; organisation-controlled retention/encryption; DLP
  and governance review; approved private/self-hosted inference. A private endpoint does
  not by itself guarantee data residency or no retention.
