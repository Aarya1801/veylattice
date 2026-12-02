# Phase 4 — Independent review record

Factual record of the independent review of the Phase 4 approval, audit and
persistence layer and the corrections applied in response. This is history, not a
specification.

## Scope
- **Reviewed range:** `dbbfd06..2b07583` (the committed Phase 4 layer)
- **Reviewed target commit:** `2b0758342ae976fbac30113e1023849f2b83a0b5`
- **Independent reviewer:** OpenAI Codex
- **Methodology reference:** `docs/REVIEW.md`

## Original review result
Codex independently ran the full quality gates and confirmed **276 passing tests**,
all **eight** canonical investigations and approvals, transaction rollback and the
at-most-one-execution guarantee. No network, live-provider, credential or paid call
was made.

Acceptance recommendation: **FAIL — CORRECTIONS REQUIRED** — no P0, four P1 and two
P2 findings, all reproducible. The owner reviewed and authorised corrections within
Phase 4 only, with the frozen specifications, fixtures, oracle, dependencies and
architecture unchanged, and no UI, evaluation-runner or paid-API work. Corrections
land on top of `2b07583` (the original Phase 4 commit and its history are preserved).

## Findings and corrections

### P1-1 — Persisted receipt integrity
**Defect.** The stored receipt's `request_id`/`run_id` were not bound to the actual
persisted investigation, so a receipt could carry a forged run id; and approval-time
re-verification reconstructed the typed evidence using the receipt's **own** stored
retrieval ledger (`retrieval = receipt.evidence`), making `verify_receipt`'s evidence
comparison a tautological self-comparison. Forged evidence **source** fields were
therefore not detected.

**Correction.**
- *Binding.* At storage the receipt must bind to the persisted run (`receipt.run_id ==
  run_id`, `receipt.request_id == request_id`); a mismatch is recorded as a failed
  investigation (`receipt_integrity`), never as success. At approval the binding is
  re-checked before any decision (`veylattice/approvals.py::verify_persisted_receipt`).
- *Independent canonical digest.* On successful persistence a SHA-256 digest of the
  exact receipt JSON is recorded **independently of the receipt**, in the success
  audit event (`veylattice/service.py::_persist_success`,
  `approvals.receipt_digest`). Approval recomputes it from the stored receipt and
  compares (`approvals.stored_receipt_digest`). This is documented tamper *evidence*,
  not a security boundary — an attacker able to rewrite the whole database could
  rewrite both; the authoritative domain re-verification remains the real gate.
- *Genuine evidence/source validation.* Evidence is now reconstructed **canonically
  from the snapshot** by replaying every scoped retrieval through a fresh
  `RetrievalLedger` (`approvals.canonical_evidence`), independent of the receipt. So
  `policies.verify_receipt` performs a real comparison that rejects a receipt whose
  evidence or `source` fields were forged, and forged run ids are rejected at binding.
- *Existing structures preferred.* The digest rides in the existing success audit
  event; no new table or column was added for it.

**Regression tests** (`tests/test_phase4_review.py`): digest persisted independently
and matched; tampered receipt without digest update rejected; forged run id rejected;
forged evidence source field rejected (previously accepted).

### P1-2 — Recovery and stale finalisation
**Defect.** Finalisation wrote success unconditionally, so a run already abandoned by
recovery could be resurrected to success; and recovery abandoned **every** running
investigation, so it could abandon a genuinely active run in another process.

**Correction.**
- *Compare-and-set finalisation.* Success/failure finalisation is a CAS against the
  expected running status (`repository.finish_investigation_cas`) and the request
  transition is a CAS against `INVESTIGATING`
  (`repository.compare_and_set_request_state`). A stale/abandoned run can never become
  successful; a lost race raises `StaleFinalisationError` and leaves the reclaimed run
  abandoned and the request `FAILED`.
- *Lease-based recovery (minimal ownership).* Recovery reclaims a running run only if
  its lease has expired (older than `RECOVERY_LEASE_SECONDS`, comfortably above the
  120s agent deadline); a younger run is preserved as genuinely active. The abandon is
  itself a CAS, so recovery never clobbers a run that finalised concurrently. This is
  the minimal cross-process ownership mechanism suitable for the single-user local app
  (a server deployment would use durable leases/locks).

**Regression tests:** recovery preserves an active run within its lease (interfering
recovery via a hook during the model phase, separate connection); a stale run never
becomes successful (`StaleFinalisationError`, run abandoned, request FAILED); retry
overlap — a stale finalisation of the old run cannot corrupt the new run.

### P1-3 — Schema compatibility
**Defect.** `open_database` ran `CREATE TABLE IF NOT EXISTS` (a schema write) before
verifying an existing database, and verification only checked column presence — not
primary keys, UNIQUE constraints, nullability, foreign keys or a schema version.

**Correction** (`veylattice/repository.py`).
- *Verify before writing.* An existing database (any application table present, or a
  non-zero `user_version`) is verified **before** any schema-writing operation; only a
  genuinely fresh database is created and stamped.
- *Explicit version handling.* `SCHEMA_VERSION` is stamped via `PRAGMA user_version`;
  verification accepts only supported versions (`{0 legacy, 1}`) and rejects unknown
  (e.g. future) versions.
- *Structural PRAGMA verification.* `verify_schema` checks required columns and NOT
  NULL (`table_info`), the primary-key column set, required UNIQUE constraints
  (`index_list`/`index_info`) and required foreign-key definitions
  (`foreign_key_list`), plus `foreign_key_check`. An incompatible database is rejected
  and **never** modified, reset, repaired or deleted.
- *Residual (re-review): genuinely-empty detection.* The first correction treated a
  `user_version`-0 database with no Veylattice tables as "fresh" and initialised over
  it — so a **foreign** database carrying unrelated schema objects could be written to.
  `open_database` now initialises in place only a genuinely **empty** database
  (`_database_is_empty`: no user-created tables, indexes, triggers or views, ignoring
  only SQLite's reserved `sqlite_` objects), still initialises a fresh `:memory:`
  database, verifies a legacy/current Veylattice database, and otherwise **rejects an
  unversioned foreign database before any write** so its bytes are preserved exactly.
- *Residual follow-up (second re-review): reserved-name matching.* The emptiness check
  first used `name NOT LIKE 'sqlite_%'`, where `_` is a LIKE wildcard, so legitimate
  foreign objects named `sqliteX`/`sqlitebackup` were wrongly excluded (the database
  looked empty). It now uses `name NOT GLOB 'sqlite_*'`, matching a **literal**
  underscore, so only SQLite's genuinely reserved `sqlite_`-prefixed objects are
  ignored and such foreign objects are correctly detected and rejected.

**Regression tests:** fresh database stamped and re-accepted; unsupported version
rejected; missing UNIQUE(run_id) rejected; missing foreign key rejected; verification
happens before any write; a foreign database with a sentinel row rejected and preserved;
foreign non-table schema objects without our tables rejected; byte-for-byte preservation
of a rejected database; non-reserved `sqliteX`-prefixed tables/indexes/views/triggers
treated as foreign (rejected, byte-for-byte preserved) while reserved `sqlite_` objects
(e.g. `sqlite_sequence`) still permit fresh initialisation; and the fresh/empty-file/
`:memory:`/supported-legacy controls.

### P1-4 — Sensitive failure information
**Defect.** Failure persistence wrote the raw failure/exception message into the audit
event detail (`{"reason", "message"}`, and `str(exc)` on the unexpected-error path),
which could contain credentials, file paths or arbitrary provider/response content.

**Correction** (`veylattice/service.py`). Only a bounded, safe classification is
persisted: `_persist_failure` writes `{"reason": <bounded>}` where the reason is
whitelisted against `SAFE_FAILURE_REASONS` (the typed `FailureReason` values plus
`unexpected_error`, `receipt_integrity`, `unknown`); the raw message is dropped
entirely. Investigation records carry no message column.

**Regression tests:** an unexpected exception whose message embeds a synthetic API
key, a sensitive path and response content leaves **no** trace of any of them in the
persisted database (investigations and audit events); a result-level failure message
is likewise not persisted (only the bounded reason).

### P2-1 — Final Decision Receipt projection
**Defect.** The read accessor returned the stored receipt with its original
`decision_state=PENDING_REVIEW` and empty `audit_event_ids`, never reflecting the
actual persisted approval/rejection.

**Correction** (`veylattice/service.py::final_receipt`). A projection reflects the
authoritative persisted decision state (`RESOLVED`/`REJECTED`/`PENDING_REVIEW`) and the
associated audit event ids, built from the decision and audit records onto a **copy**
of the receipt. The stored receipt (and its digest) is never mutated, so its integrity
re-verification at approval is preserved; `get_receipt` still returns the untouched
original.

**Regression tests:** projection reflects approval (and the original is unchanged);
reflects rejection; survives a database reopening.

### P2-2 — Concurrent decision handling
**Defect.** A genuine uniqueness race (two writers both passing the pre-check) or a
busy/locked database surfaced as a raw `sqlite3.IntegrityError`/`OperationalError`
rather than a stable domain error.

**Correction** (`veylattice/approvals.py`). `approve`/`reject` translate, **after**
the transaction has rolled back, an expected `UNIQUE(run_id)` violation on
`decisions`/`simulated_actions` into `AlreadyDecidedError` and a busy/locked database
into `ConcurrencyError`; any **unrelated** integrity error is returned unchanged and
not concealed (`_translate_db_error`).

**Regression tests:** a UNIQUE(run_id) race (pre-check bypassed) surfaces as
`AlreadyDecidedError` with exactly one decision and no action; a busy/locked database
surfaces as `ConcurrencyError` with nothing persisted and a clean retry afterwards; an
unrelated FOREIGN KEY integrity error is **not** disguised; a sequential
approval→rejection race yields exactly one decision and one action.

## Re-review (corrections commit `c76cb67`)
The independent re-review ran the full quality gates (**297 tests passed**) and found
**five of the six findings fully resolved** (P1-1, P1-2, P1-4, P2-1, P2-2). A single
**residual P1-3** defect remained: `open_database`'s fresh-database detection treated a
`user_version`-0 database containing unrelated schema objects (but none of ours) as
fresh and would initialise over it. The residual correction (genuinely-empty detection,
described in the P1-3 entry above) was applied under owner authorisation, touching only
`repository.py::open_database` plus a new `_database_is_empty` helper — the five
resolved findings were not modified. **This residual correction awaits independent
verification.** A second re-review additionally flagged that the emptiness check's
`LIKE 'sqlite_%'` wildcard-matched legitimate `sqliteX`-prefixed foreign objects; this
was corrected to `GLOB 'sqlite_*'` (literal underscore), also awaiting verification.

## Verification of the corrections (local)
- `uv run ruff check .` — passed; `uv run ruff format --check .` — passed.
- `uv run pytest` — **305 passed** (276 Phase 4 baseline + 21 review regressions + 8
  residual-P1-3 regressions).
- `uv lock --check` — unchanged; `git diff --check` — clean (benign Windows LF→CRLF
  notices only).
- All eight canonical investigations and approvals preserved; transaction rollback and
  at-most-one-execution preserved; no new dependencies, no frozen-spec/fixture/oracle
  change, no live/paid call, no credentials read.

## Final independent review (`41f1df4`) — PASS (ACCEPTED)
The final independent review at `41f1df4` returned **PASS**: **all six findings
independently resolved** (P1-1, P1-2, P1-3 incl. both residual corrections, P1-4, P2-1,
P2-2), **305 tests passed** (15.32s), and all reported quality gates passed. **The
Phase 4 approval, audit and persistence layer is formally accepted.**

## Status
- **All six findings (P1-1, P1-2, P1-3, P1-4, P2-1, P2-2): independently resolved.**
- **Phase 4: ACCEPTED (complete)** at `41f1df4`.
- The documented prototype limitations stand (local-first SQLite audit is not
  tamper-proof; lease-based recovery; the digest is tamper evidence not a security
  boundary; deterministic rather than live-thread concurrency tests). See
  `docs/HANDOVER.md` §7.
