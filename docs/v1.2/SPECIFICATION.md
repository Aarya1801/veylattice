# Veylattice — v1.2 extension specification (PROPOSED)

**Status: PROPOSED.** Not accepted. This document is additive to the frozen v1.1
specification and does not replace or amend any accepted v1.1 contract. It becomes
effective only after explicit owner approval **and** independent design review, and
after the two mandatory prerequisites below are satisfied. Until then no v1.2 runtime
code is written.

**Relationship to v1.1.** The frozen documents `docs/SPECIFICATION.md`,
`docs/ARCHITECTURE.md`, `docs/DEVELOPMENT_PLAN.md`, `docs/EVALUATION.md` and
`docs/REVIEW.md` remain authoritative and unchanged. Where this document and a frozen
v1.1 document appear to conflict, **v1.1 wins** and this document must be corrected.
The consolidated direction is `docs/VEYLATTICE_V1_2_IMPLEMENTATION_PLAN.md`; the
reconciliation and completed compatibility worksheet are in `docs/HANDOVER.md` §11.

**Mandatory prerequisites (owner decision 1).** No extension development may begin until:
1. The **independent Phase 5 engineering review** is completed and accepted — **done**:
   accepted baseline commit **`f9d9b65`**, **357 tests** green, Ruff/format clean.
2. **Actual green remote CI** on that baseline is confirmed by the owner — **still
   unverified**; a local pass is not CI.

## 1. Purpose and positioning

v1.1 investigates a *known* business request end-to-end: scoped retrieval, deterministic
policy validation, an evidence-linked Decision Receipt, human approval, and a simulated
action. It does **not** discover issues across a dataset, and in live mode it sends the
full scoped records to the external model.

v1.2 adds two capabilities, both additive:

1. **Proactive local discovery.** A deterministic, offline local scanner examines a large
   *synthetic* dataset, groups and compares records, and raises **findings** — candidate
   risks with reasons, observed values and a supporting count. No model call, no API key
   and no inference cost are involved in scanning.
2. **Outbound privacy boundary.** When a discovered (or existing) case is investigated in
   live mode, an explicit positive-allowlist projection replaces raw records in every
   model-facing message, so the external model receives the minimum structured facts
   needed to investigate — never supplier identities, bank/tax identifiers, employee PII
   or raw policy/free text.

Positioning: *agentic AI operations intelligence applying AIOps principles to finance and
IT operations*. This is **not** an infrastructure-monitoring or production-AIOps product.
Conventional infrastructure telemetry (metrics/incidents/deployments) is a **separately
approved future extension** (plan §12), explicitly out of v1.2 scope.

Core principle (unchanged intent, extended surface): **scan locally, investigate
selectively, verify deterministically, authorise with humans.** The LLM is never the
database engine, the privacy-enforcement layer, the policy authority or the action
executor.

## 2. Preserved v1.1 guarantees (non-negotiable)

Every v1.1 guarantee is preserved. v1.2 must demonstrate, by test, that with the discovery
feature **disabled by default** the **offline / sample / replay** behaviour is byte-for-byte
as v1.1 (the 357 offline tests remain green and unchanged in intent). The one deliberate,
versioned change is the **live outbound payload**: the privacy gateway (§5, PRIVACY.md) is
**always on** for every live investigation path in released v1.2 — including the original
eight cases — and is **not** behind the discovery flag. The 357 offline tests make no live
call, so they are unchanged. The gateway intentionally changes the live payload, but must
**preserve the semantic correctness** of existing investigations (deterministic outcome +
verified receipt). One successful v1.1 live investigation exists (IT-001 Phase 3 smoke,
`route_to_fulfilment`, receipt verified); v1.2 must re-prove that outcome under the gateway,
not assume it. See ARCHITECTURE §4.9 for the full reconciliation.

Preserved: the exact five tools (`get_entity`, `get_related_records`, `get_policy`,
`validate_request`, `submit_recommendation`); request-scoped least-privilege access;
strict `extra="forbid"` argument schemas; the observed retrieval ledger; snapshot/version
integrity and `_bind_inputs_to_snapshot`; authoritative `policies.verify_receipt`
recomputation; exact evidence-citation validation; the execution budgets (10 model
attempts, 12 tool invocations, 1024 output tokens, 120 s deadline, 1 transient retry,
16k-token preflight); explicit failure (no silent fallback); the request state machine
(`NEW → INVESTIGATING → AWAITING_REVIEW|FAILED`; `FAILED → INVESTIGATING`;
`AWAITING_REVIEW → RESOLVED|REJECTED`); atomic decision + simulated action + audit;
compare-and-set finalisation + lease-based recovery; append-only audit; foreign/legacy
database rejection (`SCHEMA_VERSION = 1`); and oracle isolation
(`expected_results.json` never enters any read, tool or prompt).

The original eight fixtures, their policy definitions, the oracle, receipt verification
and the existing tests are **not modified**. Generated data lives in a separate identifier
namespace and dataset version; existing cases behave identically when discovery is off.

## 3. New user stories

1. *As the operator*, I open the **Discovery** view and run a **local scan** of the
   synthetic dataset. I see real counts (records scanned, unique flagged records, findings
   by category) with no API key and no charge.
2. *As the operator*, I inspect a **finding**: its category, plain-language reason,
   observed vs comparison values, evidence references, priority, and whether the existing
   policy can investigate it (**supported**) or it is a **lead** only.
3. *As the operator*, I click **Create/open investigation** on a supported finding. The
   system idempotently creates (or opens the existing) immutable case and takes me to the
   standard case workspace — the identical v1.1 investigation/approval/audit flow.
4. *As the operator*, I investigate in **sample** mode by default, or in explicitly
   confirmed **live** mode. In live mode the external model receives only the approved
   **projection**; the local validator still uses the authoritative canonical records.
5. *As the operator*, I see a **privacy summary** (which field categories are permitted
   outbound, not the raw excluded values) and a clear local-vs-external boundary.
6. *As the operator*, I read measured **evaluation**: discovery detection quality and agent
   results reported **separately**, with honest denominators and sample/live/replay labels,
   and "not run" shown honestly.

## 4. Findings

### 4.1 Finding contract (logical fields — final types frozen at 5.5A)

- `finding_id` (stable) and `fingerprint` derived from a fingerprint schema version,
  **`dataset_version`** (mandatory — finding 8), detector id/version, domain/category, a stable
  source key and sorted canonical evidence identities (ARCHITECTURE §4.5); `scan_id`,
  `detector_id`, `detector_version`, `dataset_version`, `policy_version`, and local
  `evidence_refs`.
- `domain` (finance/it), `category`, `explanation` (app-authored, not model prose),
  `observed_values`, `comparison`/`threshold`, `severity`/`priority_rationale`,
  `detected_at`, `lifecycle_state`.
- Optional `request_id` (if bridged), `correlation_key`, and `supported` flag —
  whether the **existing** policy can investigate the finding to a **supported outcome**.
- Structured evidence is stored separately from the user-facing summary; unverified
  free text is never trusted. Sensitive raw values are not stored in summaries.

### 4.2 Supported findings vs leads (owner decision 3)

Only findings whose authoritative local evidence maps to an **existing v1.1 policy outcome**
may enter the investigation workflow. The supported outcomes are exactly those in
`data/policies.json`:

| Domain | Existing outcomes (unchanged) |
|---|---|
| Finance | `mark_ready_for_processing`, `request_clarification`, `escalate_duplicate`, `escalate_finance_review` |
| IT | `route_to_fulfilment`, `request_licence_review`, `request_manager_approval`, `escalate_policy_exception` |

**No tolerances are invented.** The finance amount check is **exact equality** of integer
minor units — there is no magnitude/percentage threshold in policy, so a "discrepancy"
detector flags *inequality only*, and the investigation maps it to the existing
equality-based outcome (`request_clarification` for amount mismatch; `escalate_finance_review`
for a missing PO). Signals with **no** matching policy outcome — unusual supplier spend,
underused licences — remain **investigative leads**: visible, explained, never turned into
a fabricated request or an artificially mapped outcome. New outcomes would require new,
independently reviewed versioned policies (out of v1.2 core scope).

**Statistical detectors are deferred (design-review acceptance).** All statistical/outlier
detectors (e.g. unusual supplier spend) are **deferred until the first deterministic vertical
slice passes 5.5F**. The slice and its acceptance are **deterministic-only**; a statistical
detector may be added only as a post-5.5F expansion, and even then only ever as a lead.

**First vertical-slice detector (owner decision 1): invoice amount discrepancy.** It flags an
invoice whose amount is **not equal** to its linked purchase-order amount, using the existing
**exact integer-minor-unit equality** semantics — no tolerance, no percentage band. A flagged
case is investigated to the existing `request_clarification` outcome (amount mismatch); a
missing PO remains the separate `escalate_finance_review` branch. Coverage expands to other
detectors only after this slice works end-to-end and is accepted.

**Outcome mapping is proven, not assumed (finding 8).** An amount mismatch does **not**
automatically yield `request_clarification`: duplicate, inactive-supplier, ownership or
currency failures take precedence in policy. An amount-discrepancy finding is marked
**bridgeable to the vertical slice only after canonical local evaluation proves** that the
amount mismatch is the **decisive** failure and the resulting outcome is `request_clarification`.
Otherwise it stays a **finding/lead** (or is routed under a separately supported detector
category) — never force-mapped to the slice outcome.

## 5. Data boundary (what crosses to the external model)

In live mode, the model-facing message is a **typed projection**, not a serialised record.
Illustrative (final schema derived from code at 5.5A/5.5C):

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

Excluded by construction: supplier/employee names, contacts, bank/tax identifiers, DOB,
salary, approver identities and private notes, raw policy text, and any unknown/unstructured
field. Amounts are permitted **only** where classified necessary for this synthetic demo;
otherwise a permitted derived fact (e.g. the discrepancy or the policy result) is used, or
the case is safely blocked. Aliases are run/case-scoped and never reversible by the model.
The local validator always uses canonical records; the projection is never authoritative.
See `docs/v1.2/PRIVACY.md` for the complete threat model, allowlist and tests.

**The gateway protects every live path (owner decision 3).** In released v1.2 the projection
+ last-outbound gate apply to **all** live investigations, including the original eight
cases, with **no unfiltered fallback**: if privacy validation fails, the call fails closed
(zero provider calls) and a safe blocked result is returned. Projections and alias
translation **never** weaken canonical evidence verification, snapshot integrity or Decision
Receipt guarantees (owner decision 4; ARCHITECTURE §4.3 invariants). The approved facts that
preserve each of the eight outcomes under the gate — especially FIN-004 — are the accepted,
workflow-level contract (ARCHITECTURE §7.6), designed and tested at 5.5C.

## 6. In scope

Local deterministic scanner over a seeded synthetic dataset (~10,000 source records);
versioned findings/scan store; a finding→request bridge to the **existing** service;
per-tool/entity outbound projections with run/case-scoped aliasing and a last-outbound
gate; a single Discovery UI view in the accepted dual-theme design; offline discovery
benchmarking; privacy canary auditing; a versioned privacy-safe replay trace format;
separate evaluation of discovery and agent quality; an extension **feature flag**
(default **off**).

## 7. Out of scope (non-goals)

No live enterprise data; no arbitrary SQL or general analytics tool; no continuous or
scheduled scanning; no background worker; no multi-agent architecture; no authentication/
RBAC; no real remediation, payment or access grant; no new paid dependency or provider;
no production-grade DLP; no hosted service; **no infrastructure-telemetry AIOps** (separate
future extension). No new policy outcomes in v1.2 core. The core extension is one **thin
end-to-end vertical slice** before any detector-coverage expansion. No feature is added
merely because it is impressive; it must preserve the verified workflow and be measurable.

## 8. Honesty and anti-fabrication constraints

No fabricated scan counts, traces, savings, performance or compliance claims. Statistical
deviation is never described as proof of fraud. Dollar savings are reported only from an
evidenced calculation. "Verified" keeps its v1.1 meaning (structurally validated + action
matches policy), never "all free text is true". A blocked live case is a genuine,
reportable limitation, not a failure to hide. Synthetic-only and prototype labels remain
visible throughout.
