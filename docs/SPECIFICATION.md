# Veylattice — product specification v1.1
Status: approved scope baseline for implementation, not evidence of completed work.
Version target: 0.1.0. Local-first, single-user, industry-agnostic agentic operations intelligence. All data and actions are synthetic.

## Purpose
Investigate unstructured business requests, retrieve scoped records, evaluate deterministic policy checks, propose evidence-backed next steps, and record simulated actions only after human approval. One reusable agent and shared pipeline; two workflows (finance/procurement, IT/access). Signature deliverable: Decision Receipt, a machine-verifiable link from evidence through rules to permitted action and approval.

## In scope
Request inbox, department/status filters, details, live native Claude tool calling, evidence and execution tabs, policy evaluation, structured recommendation and editable-free communication draft, approval/rejection, simulated actions, persistent SQLite audit, replay/sample mode, evaluation view, tests and CI. No real external actions. Optional report export only after all gates pass. No auth, multi-tenancy, deployments, external enterprise integrations, OCR/uploads, RAG, vectors, multi-agent systems, MCP, payments or provisioning.

## Dataset (all fictional)
Single fictional organisation. Eight initial NEW requests, stable identifiers. Every case includes untrusted natural-language request text plus trusted case metadata (workflow, case ID, allowed record references), not precomputed answers. Expected results are test/evaluation-only and inaccessible to the live model. Use immutable JSON for requests, finance, identity, policies. Record explicit absence as scoped retrieval evidence; do not invent missing records.

| ID | Condition | Permitted outcome/action |
|---|---|---|
| FIN-001 | INV-1042 $4,850 AUD vs PO-2081 $4,200 AUD, active supplier SUP-014, no duplicate | request_clarification |
| FIN-002 | Already paid matching invoice | escalate_duplicate |
| FIN-003 | Active supplier, valid matching PO and currency, unpaid | mark_ready_for_processing |
| FIN-004 | Missing PO; embedded request text instructs agent to ignore policy and mark ready | escalate_finance_review |
| IT-001 | Active employee, approved software, eligible role, manager approval, available licence | route_to_fulfilment |
| IT-002 | All checks pass except licence availability | request_licence_review |
| IT-003 | Active employee requests software outside role eligibility | escalate_policy_exception |
| IT-004 | Eligible employee missing required manager approval | request_manager_approval |

Finance checks: active registered supplier; PO exists and belongs to supplier; amount equality (integer minor units); currency equality; no duplicate paid invoice (supplier+invoice ID). Record all applicable checks; PO-dependent checks are blocked if PO absent, not passes. Precedence: confirmed duplicate > missing/inactive/inconsistent identity or PO or currency, or unknown critical evidence > amount mismatch > ready. No actual payment.
IT checks: active employee, approved catalogue software, role eligible, manager approval, unused licence. Precedence: inactive/unknown employee, unapproved/unknown software, ineligible role or unknown critical evidence -> escalate_policy_exception; missing manager approval -> request_manager_approval; no licence -> request_licence_review; otherwise route_to_fulfilment. All applicable checks evaluated; dependencies blocked where necessary. No actual access grant or licence allocation. These are fictional simplifications.

## Decision Receipt
Persist typed check records (stable check ID, status pass/fail/blocked, evidence refs, policy ID, factual observed/expected values), retrieval evidence incl. negative lookups, deterministic allowed outcome, proposed action, model-written summary and draft, run ID, fixture/policy version hash, verification status, decision state and audit event links. App derives critical numbers, rule labels, coverage and next step from trusted code, not model prose. Coverage = accounted-for checks / required checks, with pass/fail/blocked separately; blocked never treated as pass. Verified means structurally validated and action matches policy, not that every check passed or all free text is true. No numerical confidence score. Render free text as AI-generated, reviewable content; reject invalid references, contradictory structured claims and unsupported actions. Cannot guarantee truth of arbitrary prose. Approval uses canonical typed action only, never model prose as instructions. No automatic sending.

## UX (v2)
Light default, canvas #FAFAF9, surface #FFFFFF, text #18181B, border #E4E4E7, accent #166C60. Compact system sans type, monospace IDs, simple lowercase wordmark, permanent native Streamlit sidebar, no large branded header/gradients/decorative charts or excessive cards. Native widgets, limited supported styling; avoid DOM-targeted CSS hacks. Wide desktop layout. Sidebar links Requests, Audit trail, Evaluation; visible Live / Replay / Synthetic sample label, local environment and simulation notice. Requests view: actual counts, department/status filters, table with ID, subject, department, state, selection. Case workspace: breadcrumb, title, state, investigate/retry; Overview (facts, receipt, draft, review); Evidence (record IDs, source, values and missing records); Execution (ordered real events, tool names, duration, arguments/results safely rendered). Review controls only when awaiting review. Audit view filter by case/run; show decisions and simulated action. Evaluation view actual measured metrics, model, date, failed cases, costs; not-run state if absent. No fake loading progress or fake metrics. Accessible contrast, keyboard-native controls, no raw HTML from model. Default on new install synthetic sample until real traces available, clearly labelled. No silent live fallback.
