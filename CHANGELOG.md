# Changelog
## Unreleased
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
