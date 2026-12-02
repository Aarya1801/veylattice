"""Phase 4 independent-review regression tests.

One (or more) test per Codex finding, each reproducing the original defect and
asserting the corrected behaviour:

* P1-1 persisted receipt integrity — binding, independent digest, forged source
  fields, forged run IDs.
* P1-2 recovery and stale finalisation — compare-and-set finalisation, lease-based
  recovery of active vs orphaned runs, retry overlap.
* P1-3 schema compatibility — version handling, UNIQUE/foreign-key/column checks,
  verify-before-write.
* P1-4 sensitive failure information — only bounded safe reasons persisted.
* P2-1 final Decision Receipt projection — decision-aware projection without
  mutating the original receipt.
* P2-2 concurrent decision handling — UNIQUE races and busy/locked errors mapped
  to stable domain errors; unrelated integrity errors not concealed.

No live model is used. Investigator doubles are imported from ``test_service``.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from test_service import FINANCE_CASE, IT_CASE, SuccessInvestigator, make_service

from veylattice import approvals, audit
from veylattice.approvals import AlreadyDecidedError, ConcurrencyError, ReceiptVerificationError
from veylattice.models import (
    DecisionReceipt,
    DecisionState,
    RequestState,
    Workflow,
    outcomes_for,
)
from veylattice.repository import (
    INVESTIGATION_ABANDONED,
    INVESTIGATION_SUCCEEDED,
    SCHEMA,
    SCHEMA_VERSION,
    FixtureRepository,
    IncompatibleDatabaseError,
    connect,
    current_run,
    finish_investigation_cas,
    get_investigation,
    open_database,
    transaction,
)
from veylattice.service import InvestigationService, StaleFinalisationError


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


def _awaiting(repo: FixtureRepository, request_id: str = FINANCE_CASE):
    svc = make_service(repo, SuccessInvestigator(repo))
    svc.start_investigation(request_id)
    assert svc.request_state(request_id) is RequestState.AWAITING_REVIEW
    return svc


def _count(conn, table: str, run_id: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE run_id = ?", (run_id,)).fetchone()[0]


# --------------------------------------------------------------------------- #
# Clocks (fixed ISO timestamps for deterministic lease tests)
# --------------------------------------------------------------------------- #

_BASE = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)


def _clock(offset_seconds: float):
    def now() -> str:
        return (_BASE + timedelta(seconds=offset_seconds)).isoformat()

    return now


# --------------------------------------------------------------------------- #
# P1-1 — Persisted receipt integrity
# --------------------------------------------------------------------------- #


def _repersist(svc, request_id, receipt: DecisionReceipt, *, fix_digest: bool) -> None:
    """Overwrite the stored receipt (simulating tampering). When ``fix_digest`` is
    true also rewrite the independently-stored digest to match (simulating an
    attacker who rewrote more of the database), isolating the next guard."""
    run = current_run(svc.connection, request_id)
    receipt_json = receipt.model_dump_json()
    with transaction(svc.connection):
        svc.connection.execute(
            "UPDATE investigations SET receipt_json = ? WHERE run_id = ?",
            (receipt_json, run["run_id"]),
        )
        if fix_digest:
            row = svc.connection.execute(
                "SELECT id, detail FROM audit_events WHERE run_id = ? AND event_type = ? "
                "ORDER BY id DESC LIMIT 1",
                (run["run_id"], audit.EVENT_INVESTIGATION_SUCCEEDED),
            ).fetchone()
            detail = json.loads(row["detail"])
            detail["receipt_digest"] = approvals.receipt_digest(receipt_json)
            svc.connection.execute(
                "UPDATE audit_events SET detail = ? WHERE id = ?", (json.dumps(detail), row["id"])
            )


def test_digest_persisted_independently_and_matches(repo: FixtureRepository) -> None:
    svc = _awaiting(repo)
    run = current_run(svc.connection, FINANCE_CASE)
    events = svc.audit_trail(run_id=run["run_id"])
    succeeded = next(e for e in events if e.event_type == audit.EVENT_INVESTIGATION_SUCCEEDED)
    digest = succeeded.detail_data()["receipt_digest"]
    assert digest == approvals.receipt_digest(run["receipt_json"])
    # A genuine, untampered receipt still approves.
    svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.RESOLVED


def test_tampered_receipt_without_digest_update_rejected(repo: FixtureRepository) -> None:
    svc = _awaiting(repo)
    receipt = svc.get_receipt(FINANCE_CASE)
    # Alter the model-written summary only, but do NOT update the stored digest.
    _repersist(
        svc, FINANCE_CASE, receipt.model_copy(update={"summary": "hacked"}), fix_digest=False
    )
    with pytest.raises(ReceiptVerificationError, match="digest mismatch"):
        svc.approve(FINANCE_CASE)
    assert svc.decision_for(FINANCE_CASE) is None
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


def test_forged_run_id_in_receipt_rejected(repo: FixtureRepository) -> None:
    svc = _awaiting(repo)
    receipt = svc.get_receipt(FINANCE_CASE)
    # Forge the run_id (and fix the digest so the binding check is what fires).
    _repersist(
        svc, FINANCE_CASE, receipt.model_copy(update={"run_id": "forged-run"}), fix_digest=True
    )
    with pytest.raises(ReceiptVerificationError, match="run_id"):
        svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


def test_forged_evidence_source_field_rejected(repo: FixtureRepository) -> None:
    svc = _awaiting(repo)
    receipt = svc.get_receipt(FINANCE_CASE)
    # Forge the source of the first evidence entry; fix the digest so the domain
    # verification (canonical evidence comparison) is what rejects it. Previously
    # this passed because re-verification compared the receipt to itself.
    forged_first = receipt.evidence[0].model_copy(update={"source": "attacker.json:forged"})
    forged = receipt.model_copy(update={"evidence": (forged_first, *receipt.evidence[1:])})
    _repersist(svc, FINANCE_CASE, forged, fix_digest=True)
    with pytest.raises(ReceiptVerificationError, match="did not verify"):
        svc.approve(FINANCE_CASE)
    assert svc.decision_for(FINANCE_CASE) is None
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


# --------------------------------------------------------------------------- #
# P1-2 — Recovery and stale finalisation
# --------------------------------------------------------------------------- #


class HookInvestigator:
    """Runs a hook (an interfering recovery) between the run opening and its
    finalisation, then returns a genuine success result."""

    def __init__(self, repo: FixtureRepository, hook) -> None:
        self._repo = repo
        self._hook = hook

    def investigate(self, request_id: str, *, run_id: str):
        self._hook(run_id)
        return SuccessInvestigator(self._repo).investigate(request_id, run_id=run_id)


def test_recovery_preserves_active_run_within_lease(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "race.db"
    conn_b = open_database(db)
    svc_b = InvestigationService(
        conn_b, repo, SuccessInvestigator(repo), now=_clock(10), recover=False
    )
    reports: list = []

    def hook(_run_id: str) -> None:
        reports.append(svc_b.recover())  # B recovers while A's run is young

    conn_a = open_database(db)
    svc_a = InvestigationService(conn_a, repo, HookInvestigator(repo, hook), now=_clock(0))

    result = svc_a.start_investigation(FINANCE_CASE)
    # The active run was NOT abandoned by the concurrent recovery.
    assert result.succeeded
    assert reports == [] or reports[0].abandoned_runs == ()
    assert svc_a.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW
    assert get_investigation(conn_a, result.run_id)["status"] == INVESTIGATION_SUCCEEDED
    conn_a.close()
    conn_b.close()


def test_stale_run_never_becomes_successful(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "stale.db"
    conn_b = open_database(db)
    # B's clock is far past A's start, so B's recovery treats the run as orphaned.
    svc_b = InvestigationService(
        conn_b, repo, SuccessInvestigator(repo), now=_clock(600), recover=False
    )

    captured: dict = {}

    def hook(run_id: str) -> None:
        captured["run_id"] = run_id
        captured["report"] = svc_b.recover()

    conn_a = open_database(db)
    svc_a = InvestigationService(conn_a, repo, HookInvestigator(repo, hook), now=_clock(0))

    with pytest.raises(StaleFinalisationError):
        svc_a.start_investigation(FINANCE_CASE)

    run_id = captured["run_id"]
    assert captured["report"].abandoned_runs == (run_id,)
    # The abandoned run did NOT become successful, and the request stays FAILED.
    assert get_investigation(conn_a, run_id)["status"] == INVESTIGATION_ABANDONED
    assert svc_a.request_state(FINANCE_CASE) is RequestState.FAILED
    conn_a.close()
    conn_b.close()


def test_retry_overlap_stale_finalisation_cannot_corrupt_new_run(
    repo: FixtureRepository, tmp_path
) -> None:
    db = tmp_path / "overlap.db"
    conn = open_database(db)
    svc = InvestigationService(conn, repo, SuccessInvestigator(repo))

    # Plant an abandoned prior run R1 (as if recovered), request FAILED.
    old_run = "R1-old"
    with transaction(conn):
        conn.execute(
            "INSERT INTO investigations (run_id, request_id, status, started_at) VALUES (?,?,?,?)",
            (old_run, FINANCE_CASE, INVESTIGATION_ABANDONED, _clock(0)()),
        )
        conn.execute(
            "UPDATE requests SET state = ? WHERE request_id = ?",
            (RequestState.FAILED.value, FINANCE_CASE),
        )

    # Retry succeeds on a NEW run R2.
    r2 = svc.start_investigation(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW

    # A stale finalisation of R1 arrives: the compare-and-set refuses it (R1 is not
    # running), so R2 and the request are untouched.
    applied = finish_investigation_cas(
        conn,
        run_id=old_run,
        expected_status="running",
        new_status=INVESTIGATION_SUCCEEDED,
        finished_at=_clock(1)(),
    )
    assert applied is False
    assert get_investigation(conn, old_run)["status"] == INVESTIGATION_ABANDONED
    assert get_investigation(conn, r2.run_id)["status"] == INVESTIGATION_SUCCEEDED
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW
    conn.close()


# --------------------------------------------------------------------------- #
# P1-3 — Schema compatibility
# --------------------------------------------------------------------------- #


def _write_schema(path, schema_sql: str, *, user_version: int) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(schema_sql)
    conn.execute(f"PRAGMA user_version = {user_version}")
    conn.commit()
    conn.close()


def test_fresh_database_is_stamped_and_reaccepted(tmp_path) -> None:
    db = tmp_path / "fresh.db"
    conn = open_database(db)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    conn.close()
    # Reopening the now-existing database verifies and accepts it.
    reopened = open_database(db)
    reopened.close()


def test_unsupported_schema_version_rejected(tmp_path) -> None:
    db = tmp_path / "future.db"
    _write_schema(db, SCHEMA, user_version=999)
    with pytest.raises(IncompatibleDatabaseError, match="schema version"):
        open_database(db)


def test_missing_unique_constraint_rejected(tmp_path) -> None:
    # Correct schema except decisions lacks UNIQUE(run_id) — the idempotency
    # backstop — so it must be rejected.
    broken = SCHEMA.replace(
        "run_id      TEXT NOT NULL UNIQUE,\n    request_id  TEXT NOT NULL,\n    decision",
        "run_id      TEXT NOT NULL,\n    request_id  TEXT NOT NULL,\n    decision",
    )
    assert broken != SCHEMA  # the targeted replacement applied
    db = tmp_path / "nouniq.db"
    _write_schema(db, broken, user_version=SCHEMA_VERSION)
    with pytest.raises(IncompatibleDatabaseError, match="UNIQUE"):
        open_database(db)


def test_missing_foreign_key_rejected(tmp_path) -> None:
    broken = SCHEMA.replace(
        "request_id      TEXT NOT NULL REFERENCES requests(request_id),",
        "request_id      TEXT NOT NULL,",
    )
    assert broken != SCHEMA
    db = tmp_path / "nofk.db"
    _write_schema(db, broken, user_version=SCHEMA_VERSION)
    with pytest.raises(IncompatibleDatabaseError, match="foreign key"):
        open_database(db)


def test_verify_happens_before_any_write(tmp_path) -> None:
    # A legacy database with only a wrong 'requests' table and no other tables.
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE requests (request_id TEXT PRIMARY KEY, note TEXT)")
    conn.execute("INSERT INTO requests VALUES ('OLD-1', 'keep')")
    conn.commit()
    conn.close()

    with pytest.raises(IncompatibleDatabaseError):
        open_database(db)

    # Verification happened BEFORE any schema-writing: the other tables were not
    # created, and the original data is intact.
    check = connect(db)
    try:
        tables = {
            r["name"]
            for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert tables == {"requests"}  # investigations/decisions/... were NOT created
        assert (
            check.execute("SELECT note FROM requests WHERE request_id='OLD-1'").fetchone()[0]
            == "keep"
        )
    finally:
        check.close()


# -- residual P1-3: a version-0 foreign database must not be treated as fresh -- #


def _our_tables_present(path) -> set[str]:
    check = connect(path)
    try:
        return {
            r["name"]
            for r in check.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('requests','investigations','audit_events','decisions','simulated_actions')"
            ).fetchall()
        }
    finally:
        check.close()


def test_foreign_database_with_sentinel_row_rejected_and_preserved(tmp_path) -> None:
    # A user-version-0 database holding an UNRELATED table with a sentinel row and
    # none of our tables must be rejected — not treated as fresh and overwritten.
    db = tmp_path / "foreign.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO customers (id, name) VALUES (1, 'sentinel')")
    conn.commit()
    conn.close()
    before = db.read_bytes()

    with pytest.raises(IncompatibleDatabaseError, match="not a Veylattice"):
        open_database(db)

    # No Veylattice tables were created, and the file is byte-for-byte unchanged.
    assert _our_tables_present(db) == set()
    assert db.read_bytes() == before
    check = connect(db)
    try:
        assert check.execute("SELECT name FROM customers WHERE id=1").fetchone()[0] == "sentinel"
    finally:
        check.close()


def test_foreign_schema_objects_without_our_tables_rejected(tmp_path) -> None:
    # Foreign schema objects (a table, an index, a view) but no Veylattice tables.
    db = tmp_path / "foreign_objects.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        "CREATE TABLE widgets (x INTEGER);"
        "CREATE INDEX idx_widgets ON widgets(x);"
        "CREATE VIEW widgets_view AS SELECT x FROM widgets;"
    )
    conn.commit()
    conn.close()

    with pytest.raises(IncompatibleDatabaseError, match="not a Veylattice"):
        open_database(db)
    assert _our_tables_present(db) == set()


def test_rejected_foreign_database_preserved_byte_for_byte(tmp_path) -> None:
    db = tmp_path / "preserve.db"
    conn = sqlite3.connect(str(db))
    conn.executescript("CREATE TABLE ledger (amount INTEGER); INSERT INTO ledger VALUES (42);")
    conn.commit()
    conn.close()
    digest_before = hashlib.sha256(db.read_bytes()).hexdigest()

    with pytest.raises(IncompatibleDatabaseError):
        open_database(db)

    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest_before


def test_non_reserved_sqlitex_prefixed_objects_are_foreign(tmp_path) -> None:
    # Objects whose names start with 'sqlite' but NOT the reserved literal
    # 'sqlite_' prefix (e.g. 'sqlitex', 'sqlitebackup') are legitimate foreign
    # objects. A LIKE 'sqlite_%' check would wrongly treat them as internal and
    # the database as empty; GLOB 'sqlite_*' matches a literal underscore only.
    db = tmp_path / "sqlitex.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        "CREATE TABLE sqlitex (id INTEGER PRIMARY KEY, v TEXT);"
        "INSERT INTO sqlitex (id, v) VALUES (1, 'sentinel');"
        "CREATE INDEX sqlitexidx ON sqlitex(v);"
        "CREATE VIEW sqlitexview AS SELECT v FROM sqlitex;"
        "CREATE TRIGGER sqlitextrg AFTER INSERT ON sqlitex BEGIN SELECT 1; END;"
    )
    conn.commit()
    conn.close()
    digest_before = hashlib.sha256(db.read_bytes()).hexdigest()

    with pytest.raises(IncompatibleDatabaseError, match="not a Veylattice"):
        open_database(db)

    # Not treated as empty: no Veylattice tables created, file unchanged, data intact.
    assert _our_tables_present(db) == set()
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest_before
    check = connect(db)
    try:
        assert check.execute("SELECT v FROM sqlitex WHERE id=1").fetchone()[0] == "sentinel"
    finally:
        check.close()


def test_reserved_sqlite_underscore_objects_do_not_block_fresh_init(tmp_path) -> None:
    # A database whose only objects are SQLite's own reserved 'sqlite_' names
    # (here sqlite_sequence, created by an AUTOINCREMENT table that is then
    # dropped) is still treated as empty and initialised. This confirms GLOB
    # 'sqlite_*' continues to ignore genuinely reserved objects.
    db = tmp_path / "reserved.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        "CREATE TABLE tmp (id INTEGER PRIMARY KEY AUTOINCREMENT);"  # creates sqlite_sequence
        "DROP TABLE tmp;"
    )
    conn.commit()
    remaining = {r[0] for r in conn.execute("SELECT name FROM sqlite_master").fetchall()}
    conn.close()
    assert "sqlite_sequence" in remaining  # a reserved object is present

    opened = open_database(db)
    try:
        assert opened.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert _our_tables_present(db) == {
            "requests",
            "investigations",
            "audit_events",
            "decisions",
            "simulated_actions",
        }
    finally:
        opened.close()


def test_empty_file_database_is_initialised(tmp_path) -> None:
    # A genuinely empty (zero-byte) database file is initialised in place.
    db = tmp_path / "empty.db"
    db.touch()
    assert db.stat().st_size == 0
    conn = open_database(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert _our_tables_present(db) == set(
            ["requests", "investigations", "audit_events", "decisions", "simulated_actions"]
        )
    finally:
        conn.close()


def test_memory_database_is_initialised_and_verifies() -> None:
    conn = open_database(":memory:")
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        # An already-initialised connection verifies cleanly.
        from veylattice.repository import verify_schema

        verify_schema(conn)
    finally:
        conn.close()


def test_supported_legacy_version_zero_schema_accepted(tmp_path) -> None:
    # A complete, correct Veylattice schema stamped with the legacy user_version 0
    # is accepted after structural verification (and not rejected as foreign).
    db = tmp_path / "legacy_ok.db"
    _write_schema(db, SCHEMA, user_version=0)
    assert _our_tables_present(db)  # our tables are present
    conn = open_database(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0  # not modified
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# P1-4 — Sensitive failure information
# --------------------------------------------------------------------------- #

_SECRET = "sk-ant-SECRET-abc123 at C:/Users/aarya/.env <resp>leak</resp>"


class SecretRaisingInvestigator:
    def investigate(self, request_id: str, *, run_id: str):
        raise RuntimeError(_SECRET)


def test_unexpected_exception_message_is_not_persisted(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "secret.db"
    svc = make_service(repo, SecretRaisingInvestigator(), db=db)
    with pytest.raises(RuntimeError):
        svc.start_investigation(IT_CASE)

    assert svc.request_state(IT_CASE) is RequestState.FAILED
    failed = next(
        e
        for e in svc.audit_trail(request_id=IT_CASE)
        if e.event_type == audit.EVENT_INVESTIGATION_FAILED
    )
    assert failed.detail_data() == {"reason": "unexpected_error"}

    # The secret must not appear ANYWHERE in the persisted database.
    dump = "\n".join(
        str(tuple(row))
        for table in ("investigations", "audit_events")
        for row in svc.connection.execute(f"SELECT * FROM {table}").fetchall()
    )
    assert "sk-ant" not in dump
    assert ".env" not in dump
    assert "leak" not in dump
    svc.connection.close()


def test_failure_reason_from_result_message_not_persisted(repo: FixtureRepository) -> None:
    from test_service import FailInvestigator

    svc = make_service(repo, FailInvestigator(message="provider said: " + _SECRET))
    result = svc.start_investigation(IT_CASE)
    assert not result.succeeded
    failed = next(
        e
        for e in svc.audit_trail(request_id=IT_CASE)
        if e.event_type == audit.EVENT_INVESTIGATION_FAILED
    )
    # Only the bounded typed reason is persisted; the raw message is dropped.
    assert failed.detail_data() == {"reason": result.failure.reason.value}
    assert "message" not in failed.detail_data()
    assert "sk-ant" not in (failed.detail or "")


# --------------------------------------------------------------------------- #
# P2-1 — Final Decision Receipt projection
# --------------------------------------------------------------------------- #


def test_final_receipt_reflects_approval_without_mutating_original(repo: FixtureRepository) -> None:
    svc = _awaiting(repo)
    # Before any decision the projection is pending.
    assert svc.final_receipt(FINANCE_CASE).decision_state is DecisionState.PENDING_REVIEW

    approval = svc.approve(FINANCE_CASE)
    projected = svc.final_receipt(FINANCE_CASE)
    assert projected.decision_state is DecisionState.RESOLVED
    assert set(approval.audit_event_ids).issubset(set(projected.audit_event_ids))
    assert len(projected.audit_event_ids) >= 1

    # The ORIGINAL stored receipt is unchanged (its integrity check still holds).
    original = svc.get_receipt(FINANCE_CASE)
    assert original.decision_state is DecisionState.PENDING_REVIEW
    assert original.audit_event_ids == ()


def test_final_receipt_reflects_rejection(repo: FixtureRepository) -> None:
    svc = _awaiting(repo)
    svc.reject(FINANCE_CASE, reason="no")
    projected = svc.final_receipt(FINANCE_CASE)
    assert projected.decision_state is DecisionState.REJECTED
    assert svc.get_receipt(FINANCE_CASE).decision_state is DecisionState.PENDING_REVIEW


def test_final_receipt_projection_survives_reopen(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "proj.db"
    svc = make_service(repo, SuccessInvestigator(repo), db=db)
    svc.start_investigation(IT_CASE)
    svc.approve(IT_CASE)
    svc.connection.close()

    reopened = make_service(repo, SuccessInvestigator(repo), db=db)
    projected = reopened.final_receipt(IT_CASE)
    assert projected.decision_state is DecisionState.RESOLVED
    assert len(projected.audit_event_ids) >= 1
    reopened.connection.close()


# --------------------------------------------------------------------------- #
# P2-2 — Concurrent decision handling
# --------------------------------------------------------------------------- #


def test_unique_decision_race_translated_to_domain_error(
    repo: FixtureRepository, monkeypatch
) -> None:
    svc = _awaiting(repo)
    run_id = current_run(svc.connection, FINANCE_CASE)["run_id"]
    # A decision committed first by a concurrent writer.
    with transaction(svc.connection):
        approvals._insert_decision(
            svc.connection,
            run_id=run_id,
            request_id=FINANCE_CASE,
            decision="approved",
            outcome=outcomes_for(Workflow.FINANCE).__iter__().__next__().value,
            decided_at="2026-01-01T00:00:00+00:00",
        )
    # Bypass the pre-check so the second approve reaches the INSERT and trips the
    # UNIQUE(run_id) constraint — which must surface as a stable domain error.
    monkeypatch.setattr(approvals, "decision_for_run", lambda *a, **k: None)
    with pytest.raises(AlreadyDecidedError):
        svc.approve(FINANCE_CASE)
    # Exactly one decision, at most one action.
    assert _count(svc.connection, "decisions", run_id) == 1
    assert _count(svc.connection, "simulated_actions", run_id) == 0


def test_busy_database_translated_to_concurrency_error(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "busy.db"
    svc = make_service(repo, SuccessInvestigator(repo), db=db)
    svc.start_investigation(FINANCE_CASE)
    run_id = current_run(svc.connection, FINANCE_CASE)["run_id"]

    blocker = connect(db)
    blocker.isolation_level = None
    blocker.execute("BEGIN IMMEDIATE")  # hold the write lock
    try:
        with pytest.raises(ConcurrencyError):
            svc.approve(FINANCE_CASE)
    finally:
        blocker.rollback()
        blocker.close()

    # Rolled back: no decision, state preserved; a retry now succeeds.
    assert _count(svc.connection, "decisions", run_id) == 0
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW
    svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.RESOLVED
    svc.connection.close()


def test_unrelated_integrity_error_not_concealed(repo: FixtureRepository, monkeypatch) -> None:
    svc = _awaiting(repo)

    def raise_fk(*args, **kwargs):
        raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")

    monkeypatch.setattr(approvals, "_insert_decision", raise_fk)
    # An unrelated integrity failure must NOT be disguised as AlreadyDecidedError.
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        svc.approve(FINANCE_CASE)
    assert svc.request_state(FINANCE_CASE) is RequestState.AWAITING_REVIEW


def test_sequential_approval_then_rejection_race(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "ar.db"
    conn_a = open_database(db)
    svc_a = InvestigationService(conn_a, repo, SuccessInvestigator(repo))
    svc_a.start_investigation(FINANCE_CASE)
    run_id = current_run(conn_a, FINANCE_CASE)["run_id"]

    conn_b = open_database(db)
    svc_b = InvestigationService(conn_b, repo, SuccessInvestigator(repo), recover=False)

    svc_a.approve(FINANCE_CASE)  # A wins
    # B now sees RESOLVED and is refused; no second decision/action is produced.
    with pytest.raises(approvals.InvalidDecisionState):
        svc_b.reject(FINANCE_CASE, reason="late")

    assert _count(conn_a, "decisions", run_id) == 1
    assert _count(conn_a, "simulated_actions", run_id) == 1
    conn_a.close()
    conn_b.close()
