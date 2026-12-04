# Veylattice — v1.2 extension evaluation plan (PROPOSED)

**Status: PROPOSED.** Additive to frozen `docs/EVALUATION.md`; does not replace it. The
original eight-case oracle, its isolation and the v1.1 evaluation plan are unchanged.
Discovery quality and agent quality are measured and reported **separately**; neither is
conflated with the other, and no result is generalised beyond its synthetic scope.

## 1. Principles

- **Separate measurements.** Discovery detection quality (offline, deterministic) and agent
  investigation quality (live, paid, owner-authorised) are distinct and reported apart.
- **Honest denominators and labels.** Every metric states its denominator; `N/A` when a
  denominator is 0. Sample/live/replay are always labelled. "Not run / unavailable" is
  shown honestly; nothing is fabricated to fill a result.
- **Ground-truth isolation.** The discovery truth manifest and `expected_results.json` are
  never placed in detector input, tool output, prompts or UI case evidence.
- **Thresholds before results.** Acceptance thresholds are set before inspecting held-out
  results; detectors are not tuned solely against the published seed.

## 2. Offline discovery evaluation (6A — no API cost)

Fixed seeded datasets at ~1,000 and ~10,000 source records (optional ~50,000 if affordable
locally). Record hardware/runtime, generator and detector versions, elapsed time, counts
and resource observations; separate **generation** timing from **scan** timing. Avoid any
production-throughput claim from a small local benchmark.

### 2.1 Units and matching

- Define an evaluation **unit per detector** — e.g. duplicate *groups*, not double-counted
  rows; amount-discrepancy *cases*; licence-shortage *groups*.
- Plant labelled anomalies **and** benign near-misses with stable keys in the generator;
  match findings to labels by key.

### 2.2 Metrics (per detector)

- True positives (TP), false positives (FP), false negatives (FN).
- Precision = TP / (TP + FP); Recall = TP / (TP + FN); `N/A` when a denominator is 0.
- Per-detector counts. Statistical detectors are **deferred until the first deterministic
  slice passes 5.5F**, so none is evaluated here until then; when one is later added its
  findings are reviewed with explicit **uncertainty labelling** (synthetic labels do not
  establish real-world accuracy).
- Exact deterministic fixtures must pass their defined cases and near-misses; **all**
  failures are reported honestly.

## 3. Agent evaluation (6B — owner-authorised, paid)

### 3.1 Original eight cases

Retain the eight-case oracle; evaluate it through the **always-on privacy gateway** (owner
decision 3) — the same gate that protects discovery cases. Report outcome correctness
(`n/8`), receipt verification (`n/8`), evidence coverage, failure classifications, retries,
model/tool counts, latency, usage and estimated cost with dated pricing. Assert each case
reaches its correct outcome through **approved facts only** (no raw records leave the app)
and that no case triggers an unfiltered fallback; a case that must be **safely blocked**
under the gate is reported as a genuine, documented limitation, not a failure to hide. A
correct recommendation is **not** proof that every free-text statement is true. The one
historical IT-001 smoke is not a new result.

### 3.2 Selected discovery-generated cases

After the bridge is accepted, add a **small preselected** representative set of **supported**
finance + IT discovery cases. **Do not** send all findings to the model. Preflight the exact
case list, model, limits and maximum authorised spend; obtain owner approval. Keep per-run
budgets (8-case live batch cap, 10 attempts/case) and the privacy gate active. Record actual
calls; capture eligible traces only; record failed/blocked cases without retrying
indefinitely; stop on unexpected spend or any privacy failure.

### 3.3 Privacy evaluation (runs with 6B)

Assert, against the **actual** serialised outbound payloads, that credentials, unrelated
records and unnecessary sensitive fields are **not** transmitted; that necessary facts
remain and correct outcomes stay possible; and that the FIN-004 injection text is excluded
while the finance escalation is preserved (or a documented safe block occurs). Report the
outbound inventory, allowed fields and residual risks. No claim of zero retention, complete
anonymisation or compliance without verification.

## 4. Genuine replay and dashboard (6C)

Replay uses only sanitised, versioned trace envelopes captured from real runs (no live
call); fidelity is labelled accurately. The Evaluation dashboard presents discovery and
agent results **separately**, with sample/live/replay labels, actual denominators and honest
"not run" states. No fabricated model activity; no implicit replay→live transition; no claim
of exact replay where redaction reduced fidelity.

## 5. Regression, failure and privacy gates (continuous)

- The original eight cases and accepted backend tests remain **green**; any regression is
  investigated, never masked by updated expectations.
- Repeat scans; restart/recovery; simultaneous scan + request creation; duplicate source
  records; changed snapshots; unsupported finding categories; terminal cases.
- Corrupt/missing data; decimal and currency mismatches; missing history; legitimate
  exceptions; untrusted strings; error paths.
- Invalid aliases; cross-case references; stale evidence; altered receipt; stale approval;
  budget exhaustion; gate rejection; no-network guarantees.
- Discovery-DB isolation / no v1.1 migration; original-database compatibility; no raw
  fixture/trace secrets in commits or exports.
- Findings/recommendation/approval counts are genuine; **no action occurs without human
  authorisation**.
- **Flag-off byte identity:** with `discovery_enabled=False`, the accepted baseline suite
  (357 tests, commit `f9d9b65`) stays green and **offline/sample/replay** behaviour is
  unchanged. The always-on privacy
  gateway affects only the **live** outbound payload (not behind the flag) and is covered by
  a dedicated live-path test matrix, not the offline suite.

## 6. Reporting discipline

Report `n/8` correct, `n/8` accepted, `n/8` full coverage, `n/8` valid references,
unauthorised actions (target **0**), injection-case outcome, median latency and cost **if
measured**; per-detector precision/recall with denominators; scan timings with hardware
notes. Document reruns individually with reasons; do not cherry-pick. Do not conflate a
policy failure with an investigation failure, or a detector/model/visual demo with
completion. **Status: pending implementation and execution.**
