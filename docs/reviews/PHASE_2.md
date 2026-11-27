# Phase 2 — Independent review record

Factual record of the independent review of the Phase 2 domain and data layer
and the corrections applied in response. This is history, not a specification.

## Scope
- **Reviewed baseline commit:** `d1ce126ec68efa8ecdaa06a00f64076fdede4fd2`
- **Reviewed target commit:** `2225a675e173976ba8dd90cc84ade19716cbf41c`
- **Independent reviewer:** OpenAI Codex
- **Methodology reference:** `docs/REVIEW.md`

## Original review result
Codex independently executed the full quality gates, confirmed **70 passing
tests** and reproduced all **eight** expected deterministic business outcomes.

Acceptance recommendation: **FAIL — CORRECTIONS REQUIRED** (six P1 defects and
one P2 defect). The owner and ChatGPT reviewed and accepted all seven findings
and authorised corrections within Phase 2 only.

## Findings, root causes and corrections
All corrections landed on top of `2225a67` (separate commit; the original Phase 2
commit and its history are preserved).

### P1 #1 — Decision Receipt verification was not authoritative
- **Root cause:** `verify_receipt` trusted receipt-supplied check statuses,
  coverage and `allowed_outcome`; it only checked internal structural consistency
  and `proposed_action == allowed_outcome`. A receipt with an invented check
  (reproduction A) or with real checks but a tampered `allowed_outcome`
  (reproduction B, e.g. `FIN_SUPPLIER_ACTIVE=fail` yet `mark_ready_for_processing`)
  verified.
- **Correction:** `verify_receipt(receipt, request, evidence, *, catalogue, data_dir)`
  now **recomputes** the canonical evaluation from trusted context and requires the
  receipt to match exactly — mandatory check set + statuses, coverage, allowed
  outcome, policy id/version/content-hash, fixture hash and evidence references —
  and rejects mismatched request/evidence objects and unsupported/contradictory
  proposed actions. `build_receipt` recomputes the evaluation itself.
- **Tests:** `test_invented_check_receipt_is_rejected`,
  `test_real_checks_with_wrong_allowed_outcome_is_rejected`,
  `test_verification_rejects_mismatched_request`,
  `test_receipt_verified_for_correct_escalation`, updated receipt tests.

### P1 #2 — Verified Decision Receipt was mutable
- **Root cause:** `DecisionReceipt` was not frozen; attributes could be reassigned
  and `model_copy(update=...)` produced inconsistent copies while keeping a
  `verified` status.
- **Correction:** `DecisionReceipt` is now `frozen=True`, and the stored
  `verification_status` is explicitly documented as untrusted — authority rests
  with the re-derived `verify_receipt(...)`.
- **Tests:** `test_verified_receipt_is_frozen`,
  `test_model_copy_tampering_fails_reverification` (parametrised over checks,
  coverage, allowed/proposed action, evidence, policy metadata and hashes).

### P1 #3 — Evidence identities not validated against the request
- **Root cause:** `policies.evaluate` trusted evidence records without checking
  they belonged to the case; unrelated supplier/PO/employee/software/licence
  records could yield favourable outcomes.
- **Correction:** added `EvidenceIntegrityError`; `_validate_finance_evidence` /
  `_validate_it_evidence` run before evaluation and reject records whose IDs do
  not match the trusted case inputs (supplier/PO id, invoice-history supplier,
  employee/software/licence id, approval employee+software). A genuinely retrieved
  PO owned by the wrong supplier remains a **business** exception (escalate), not
  an identity error.
- **Tests:** `test_finance_rejects_mismatched_supplier_evidence`,
  `test_finance_rejects_mismatched_po_evidence`,
  `test_finance_rejects_foreign_invoice_history`,
  `test_wrong_po_owner_is_a_business_exception_not_identity_error`,
  `test_it_rejects_mismatched_identity_evidence`,
  `test_approval_for_other_employee_is_rejected_as_inconsistent`.

### P1 #4 — Missing manager identity misclassified
- **Root cause:** a missing `employee.manager_id` produced a FAILED manager check
  and `request_manager_approval`, inconsistent with unknown-critical-evidence handling.
- **Correction:** unknown manager of record now yields a **BLOCKED** manager check
  and `escalate_policy_exception`; known manager with no valid approval remains
  FAIL → `request_manager_approval`.
- **Tests:** `test_missing_manager_identity_blocks_and_escalates` (replaces the
  prior assertion — a deliberate specification correction, not a weakened test).

### P1 #5 — Overly permissive request scope
- **Root cause:** `get_entity` trusted the `allowed_references` field, so an
  inflated allowlist widened access.
- **Correction:** `authoritative_scope(request)` derives the exact minimal scope
  from trusted case inputs; `get_entity` enforces that, and fixtures whose declared
  scope does not match (extra IDs or cross-workflow types) are rejected on load.
- **Tests:** `test_authoritative_scope_matches_case_inputs`,
  `test_cross_workflow_record_type_denied`, `test_inflated_allowlist_rejected_on_load`,
  `test_cross_workflow_allowlist_rejected_on_load` (plus existing cross-case tests).

### P1 #6 — SQLite relationship integrity
- **Root cause:** separate single-column FKs allowed a decision/audit/action to be
  paired with a run or decision belonging to a different request/run.
- **Correction:** composite foreign keys enforce alignment — `investigations`
  exposes `UNIQUE(run_id, request_id)`; `decisions` and `audit_events` reference
  `(run_id, request_id)`; `decisions` exposes `UNIQUE(id, run_id)` and
  `simulated_actions` references `(decision_id, run_id)`. The five-table design and
  existing uniqueness/FK constraints are preserved. Run-less audit events (NULL
  `run_id`) remain allowed under MATCH SIMPLE.
- **Tests:** `test_decision_run_must_match_its_request`,
  `test_audit_event_run_must_match_its_request`,
  `test_simulated_action_decision_run_must_align`,
  `test_valid_relationship_chain_is_accepted`.

### P2 #7 — Contradictory retrieval evidence states
- **Root cause:** `RetrievalEvidence` allowed inconsistent `status`/`record_id`
  combinations.
- **Correction:** a model validator requires an identifier for RETRIEVED / ABSENT /
  NOT_REQUESTED and forbids one for NO_REFERENCE, keeping an empty lookup (ABSENT)
  distinct from a never-executed one (NOT_REQUESTED).
- **Tests:** `test_evidence_requires_record_id`,
  `test_no_reference_evidence_must_not_carry_record_id`, extended
  `test_retrieval_evidence_distinguishes_states`.

### Lower-priority observations (Finding 8)
- **Duplicate evaluation-oracle entries:** fixed — `load_expected_results` raises
  `DuplicateOracleEntryError` (`test_duplicate_oracle_entry_rejected`).
- **Policy catalogue JSON validation:** recorded for Phase 3 (when the agent uses
  the catalogue); not changed now to avoid unrelated refactoring.
- **README still describes the Phase 1 scaffold:** deferred to Phase 7 (release).

## Post-correction verification (local)
Commands actually executed after the corrections:
- `uv lock --check` ✓ · `uv sync --locked` ✓ · `uv run ruff check .` ✓ ·
  `uv run ruff format --check .` ✓ · `uv run pytest -q` → **99 passed** ·
  `git diff --check` ✓.
- All eight canonical scenarios still match the independently authored oracle
  (unchanged `data/expected_results.json`).

## Schema compatibility note
The schema uses `CREATE TABLE IF NOT EXISTS`, so the new composite constraints
apply only to newly created databases. No runtime database is tracked or released
(`.runtime/` is git-ignored and only created by the app/tests), so there is no data
to migrate. Any stale local `.runtime/*.db` from the previous schema should be
deleted so the hardened constraints take effect; nothing is deleted automatically.

## Remaining limitations
- Verification here is deterministic **domain** verification. Retrieval-ledger
  provenance, mandatory tool activity and recommendation-vs-execution checks remain
  **Phase 3** responsibilities.
- Agent engine, approval/state machine, UI, live evaluation and release assets
  remain unimplemented (Phases 3–7).

## Follow-up review (corrective commit `0dbb975`)
Codex independently re-reviewed corrective commit
`0dbb975e471473ec7d96300f25b54ebd4c8763e3`. It confirmed **all seven original
findings resolved at their intended boundaries**, independently ran the suite
(**99 passing tests**), and reproduced all eight canonical outcomes and individual
check statuses against the unchanged oracle.

Codex reproduced **two further P1 defects**; the owner accepted both and authorised
correcting only these two.

### P1 #8 — Snapshot/version integrity
- **Root cause:** receipt version identifiers were stamped/compared by re-hashing
  files at a path via `config.fixture_version`/`config.policy_version` (cached with
  `lru_cache`), independent of the catalogue and repository that actually supplied
  the evaluation. This allowed: (1) an alternate directory's hash on a default-policy
  evaluation; (2) an alternate catalogue's evaluation with the canonical hash; and
  (3) a stale cached hash surviving a changed fixture.
- **Correction:** version identifiers are now bound to the loaded snapshot.
  `PolicyCatalogue` computes and retains `content_hash` from the exact bytes it
  parsed; `FixtureRepository` computes and retains `fixture_version` from the exact
  fixture bytes it loaded and owns its `PolicyCatalogue` from the same directory
  (the single authoritative snapshot). `build_receipt`/`verify_receipt` now take one
  `snapshot` and read both hashes and the catalogue from it — no path re-reads, no
  cache. The cached path-based hashers were removed.
- **Tests:** `test_version_identifiers_bound_to_snapshot`,
  `test_receipt_rejected_against_changed_policy_snapshot`,
  `test_receipt_rejected_against_changed_fixture_snapshot`,
  `test_loaded_snapshot_hash_stable_if_source_changes`, and the matching-snapshot
  verification tests.

### P1 #9 — Contradictory retrieval evidence
- **Root cause:** the retrieval ledger (`RetrievalEvidence` entries) was never
  validated against the typed records in the same bundle, so an entry could claim a
  present PO was ABSENT, or that a different record was RETRIEVED, while evaluation
  used the (correct) typed record and the receipt still verified.
- **Correction:** `validate_retrieval_ledger(request, evidence)` validates every
  retrieval entry against the trusted request and typed evidence — record identity &
  scope, status vs the actual typed record/collection, NO_REFERENCE only for a truly
  missing reference, rejection of NOT_REQUESTED as success/absence, invalid record
  types, duplicates and incomplete retrieval. It runs in both `build_receipt` and
  `verify_receipt`. Valid negative evidence (FIN-004 missing PO, IT-004 missing
  approval) is preserved.
- **Tests:** `test_retrieval_claiming_present_record_absent_is_rejected` (repro A),
  `test_retrieval_claiming_other_record_retrieved_is_rejected` (repro B),
  `test_contradictory_retrieval_receipt_fails_verification`,
  `test_it_retrieval_claiming_present_licence_absent_is_rejected`,
  `test_it_retrieval_claiming_empty_approval_retrieved_is_rejected`,
  `test_receipt_verified_for_correct_escalation`,
  `test_it_missing_approval_negative_evidence_verifies`.

### Public interface changes (this cycle)
- `build_receipt(request, evidence, snapshot, *, run_id=None, proposed_action=None, …)`
  and `verify_receipt(receipt, request, evidence, snapshot)` now take one `snapshot`
  (any object exposing `catalogue` and `fixture_version`; `FixtureRepository`
  satisfies it) instead of `catalogue`/`data_dir`.
- New: `PolicyCatalogue.content_hash`, `FixtureRepository.fixture_version` /
  `.catalogue`, `policies.Snapshot` (Protocol), `policies.validate_retrieval_ledger`,
  `config.content_hash` (replacing the removed cached `fixture_version`/`policy_version`).

### Snapshot ownership and provenance contract
`FixtureRepository` is the single authoritative snapshot: it loads fixtures and the
policy catalogue from one directory and retains content hashes bound to the exact
loaded bytes. A receipt's provenance (`policy_content_hash`, `fixture_version`,
policy id/version and evaluated checks) always describes that one snapshot, and a
receipt verifies only against a snapshot whose content matches. Actual observed
tool-execution provenance remains a Phase 3 obligation.

### Post-correction verification (local)
`uv lock --check`, `uv sync --locked`, `uv run ruff check .`,
`uv run ruff format --check .` pass; `uv run pytest -q` → **108 passed**; all eight
canonical scenarios and their individual check statuses still match the unchanged
oracle. No dependencies added; frozen planning documents, canonical fixtures and the
oracle unchanged.

## Follow-up independent verification
**PENDING.** Codex has confirmed the original seven findings (at `0dbb975`) but has
**not** yet re-reviewed the P1 #8 / #9 corrections. This record must not claim those
two corrections are independently verified until a follow-up review occurs.
