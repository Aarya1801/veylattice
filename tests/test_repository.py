"""Tests for request-scoped fixture access and SQLite persistence foundations."""

import json
import shutil
import sqlite3

import pytest

from veylattice import config
from veylattice.models import (
    AllowedReferences,
    EvidenceStatus,
    FinanceEvidence,
    ItEvidence,
    Supplier,
)
from veylattice.repository import (
    DataIntegrityError,
    FixtureRepository,
    ScopeError,
    UnknownRequestError,
    _unique_index,
    authoritative_scope,
    connect,
    initialise_schema,
    open_database,
    seed_requests,
)

TS = "2026-01-01T00:00:00+00:00"

FIXTURE_FILES = (
    config.REQUESTS_FILE,
    config.FINANCE_FILE,
    config.IDENTITY_FILE,
    config.POLICIES_FILE,
    config.EXPECTED_RESULTS_FILE,
)


def _copy_fixtures(dest) -> None:
    src = config.data_dir()
    for name in FIXTURE_FILES:
        shutil.copy(src / name, dest / name)


@pytest.fixture(scope="module")
def repo() -> FixtureRepository:
    return FixtureRepository()


def test_loads_eight_requests(repo: FixtureRepository) -> None:
    ids = {r.request_id for r in repo.list_requests()}
    assert ids == {f"FIN-00{n}" for n in range(1, 5)} | {f"IT-00{n}" for n in range(1, 5)}


def test_unknown_request_raises(repo: FixtureRepository) -> None:
    with pytest.raises(UnknownRequestError):
        repo.get_request("FIN-999")


def test_scoped_entity_access_allows_own_records(repo: FixtureRepository) -> None:
    supplier = repo.get_entity("FIN-001", "supplier", "SUP-014")
    assert supplier is not None and supplier.supplier_id == "SUP-014"


def test_cross_case_access_is_denied(repo: FixtureRepository) -> None:
    # SUP-022 exists but belongs to FIN-002's scope, not FIN-001's.
    with pytest.raises(ScopeError):
        repo.get_entity("FIN-001", "supplier", "SUP-022")


def test_invented_reference_is_denied(repo: FixtureRepository) -> None:
    with pytest.raises(ScopeError):
        repo.get_entity("FIN-001", "supplier", "SUP-999")


def test_permitted_but_absent_record_is_negative_lookup(repo: FixtureRepository) -> None:
    # FIN-004 is scoped to PO-2140, which does not exist in the fixtures.
    assert repo.get_entity("FIN-004", "purchase_order", "PO-2140") is None


def test_finance_evidence_includes_negative_po_lookup(repo: FixtureRepository) -> None:
    evidence = repo.collect_case_evidence("FIN-004")
    assert isinstance(evidence, FinanceEvidence)
    assert evidence.purchase_order is None
    po_evidence = [e for e in evidence.retrieval if e.record_type == "purchase_order"]
    assert po_evidence and po_evidence[0].found is False


def test_finance_evidence_scopes_invoice_history(repo: FixtureRepository) -> None:
    evidence = repo.collect_case_evidence("FIN-002")
    assert isinstance(evidence, FinanceEvidence)
    assert any(h.invoice_id == "INV-1088" and h.status == "paid" for h in evidence.invoice_history)
    # FIN-001's supplier has no prior invoices.
    other = repo.collect_case_evidence("FIN-001")
    assert isinstance(other, FinanceEvidence)
    assert other.invoice_history == ()


def test_it_evidence_missing_approval(repo: FixtureRepository) -> None:
    evidence = repo.collect_case_evidence("IT-004")
    assert isinstance(evidence, ItEvidence)
    assert evidence.approvals == ()
    assert evidence.licence is not None


def test_evidence_statuses_retrieved_and_absent(repo: FixtureRepository) -> None:
    # FIN-001: supplier retrieved. FIN-004: PO reference present but absent.
    fin1 = repo.collect_case_evidence("FIN-001")
    supplier_ev = next(e for e in fin1.retrieval if e.record_type == "supplier")
    assert supplier_ev.status == EvidenceStatus.RETRIEVED

    fin4 = repo.collect_case_evidence("FIN-004")
    po_ev = next(e for e in fin4.retrieval if e.record_type == "purchase_order")
    assert po_ev.status == EvidenceStatus.ABSENT
    assert po_ev.record_id == "PO-2140"


# -- data-integrity safeguards --------------------------------------------- #


def test_unique_index_rejects_duplicate_identifiers() -> None:
    a = Supplier(supplier_id="SUP-1", name="A", status="active")
    b = Supplier(supplier_id="SUP-1", name="B", status="active")
    with pytest.raises(DataIntegrityError):
        _unique_index([a, b], "supplier_id", "supplier")


def test_duplicate_fixture_identifier_rejected_on_load(tmp_path) -> None:
    _copy_fixtures(tmp_path)
    finance = json.loads((tmp_path / config.FINANCE_FILE).read_text(encoding="utf-8"))
    finance["suppliers"].append(dict(finance["suppliers"][0]))  # duplicate supplier ID
    (tmp_path / config.FINANCE_FILE).write_text(json.dumps(finance), encoding="utf-8")
    with pytest.raises(DataIntegrityError):
        FixtureRepository(tmp_path)


def test_reference_consistency_enforced_on_load(tmp_path) -> None:
    _copy_fixtures(tmp_path)
    requests = json.loads((tmp_path / config.REQUESTS_FILE).read_text(encoding="utf-8"))
    for r in requests["requests"]:
        if r["request_id"] == "FIN-001":
            # Keep po_ref but strip it from the allowed scope -> inconsistent.
            r["allowed_references"]["purchase_order"] = []
    (tmp_path / config.REQUESTS_FILE).write_text(json.dumps(requests), encoding="utf-8")
    with pytest.raises(DataIntegrityError):
        FixtureRepository(tmp_path)


def test_no_reference_evidence_when_po_absent_from_request(tmp_path) -> None:
    _copy_fixtures(tmp_path)
    requests = json.loads((tmp_path / config.REQUESTS_FILE).read_text(encoding="utf-8"))
    for r in requests["requests"]:
        if r["request_id"] == "FIN-003":
            r["finance_inputs"]["po_ref"] = None
            r["allowed_references"]["purchase_order"] = []
    (tmp_path / config.REQUESTS_FILE).write_text(json.dumps(requests), encoding="utf-8")
    repo = FixtureRepository(tmp_path)
    evidence = repo.collect_case_evidence("FIN-003")
    po_ev = next(e for e in evidence.retrieval if e.record_type == "purchase_order")
    assert po_ev.status == EvidenceStatus.NO_REFERENCE
    assert po_ev.record_id is None
    assert po_ev.found is False


def test_duplicate_oracle_entry_rejected(tmp_path) -> None:
    # Codex P2/low-priority integrity: duplicate expected-results entries.
    from veylattice.evaluation import DuplicateOracleEntryError, load_expected_results

    _copy_fixtures(tmp_path)
    oracle = json.loads((tmp_path / config.EXPECTED_RESULTS_FILE).read_text(encoding="utf-8"))
    oracle["expected"].append(dict(oracle["expected"][0]))  # duplicate request_id
    (tmp_path / config.EXPECTED_RESULTS_FILE).write_text(json.dumps(oracle), encoding="utf-8")
    with pytest.raises(DuplicateOracleEntryError):
        load_expected_results(tmp_path)


# -- authoritative request scope (Codex P1 #5) ----------------------------- #


def test_authoritative_scope_matches_case_inputs(repo: FixtureRepository) -> None:
    assert authoritative_scope(repo.get_request("FIN-001")) == AllowedReferences(
        supplier=("SUP-014",), purchase_order=("PO-2081",)
    )
    assert authoritative_scope(repo.get_request("IT-001")) == AllowedReferences(
        employee=("EMP-101",), software=("SW-010",)
    )


def test_cross_workflow_record_type_denied(repo: FixtureRepository) -> None:
    # A finance case cannot reach IT record types, and vice versa.
    with pytest.raises(ScopeError):
        repo.get_entity("FIN-001", "employee", "EMP-101")
    with pytest.raises(ScopeError):
        repo.get_entity("IT-001", "supplier", "SUP-014")


def test_inflated_allowlist_rejected_on_load(tmp_path) -> None:
    # Adding another case's valid supplier ID to FIN-001's allowlist must be
    # rejected: the declared scope no longer matches the trusted case inputs.
    _copy_fixtures(tmp_path)
    requests = json.loads((tmp_path / config.REQUESTS_FILE).read_text(encoding="utf-8"))
    for r in requests["requests"]:
        if r["request_id"] == "FIN-001":
            r["allowed_references"]["supplier"] = ["SUP-014", "SUP-022"]
    (tmp_path / config.REQUESTS_FILE).write_text(json.dumps(requests), encoding="utf-8")
    with pytest.raises(DataIntegrityError):
        FixtureRepository(tmp_path)


def test_cross_workflow_allowlist_rejected_on_load(tmp_path) -> None:
    _copy_fixtures(tmp_path)
    requests = json.loads((tmp_path / config.REQUESTS_FILE).read_text(encoding="utf-8"))
    for r in requests["requests"]:
        if r["request_id"] == "FIN-001":
            r["allowed_references"]["employee"] = ["EMP-101"]  # wrong workflow type
    (tmp_path / config.REQUESTS_FILE).write_text(json.dumps(requests), encoding="utf-8")
    with pytest.raises(DataIntegrityError):
        FixtureRepository(tmp_path)


# -- persistence foundations ------------------------------------------------ #


def test_schema_and_seed_roundtrip(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "state.db"
    conn = open_database(db)
    try:
        inserted = seed_requests(conn, repo.list_requests())
        assert inserted == 8
        # Idempotent re-seed inserts nothing new.
        assert seed_requests(conn, repo.list_requests()) == 0
        count = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
        assert count == 8
    finally:
        conn.close()


def test_persistence_survives_reopen(repo: FixtureRepository, tmp_path) -> None:
    db = tmp_path / "state.db"
    conn = open_database(db)
    seed_requests(conn, repo.list_requests())
    conn.close()

    reopened = open_database(db)
    try:
        count = reopened.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
        assert count == 8
    finally:
        reopened.close()


def test_foreign_key_enforced() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    initialise_schema(conn)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO investigations (run_id, request_id, status, started_at)
                VALUES ('run-1', 'MISSING', 'INVESTIGATING', '2026-01-01T00:00:00+00:00')
                """
            )
    finally:
        conn.close()


def test_unique_decision_per_run() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    initialise_schema(conn)
    try:
        conn.execute(
            """
            INSERT INTO requests (request_id, workflow, subject, department, state, created_at)
            VALUES ('FIN-001', 'finance', 's', 'Finance', 'NEW', '2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO investigations (run_id, request_id, status, started_at)
            VALUES ('run-1', 'FIN-001', 'AWAITING_REVIEW', '2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            "INSERT INTO decisions (run_id, request_id, decision, outcome, decided_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "run-1",
                "FIN-001",
                "approved",
                "mark_ready_for_processing",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO decisions (run_id, request_id, decision, outcome, decided_at)
                VALUES ('run-1', 'FIN-001', 'rejected', NULL, '2026-01-01T00:00:01+00:00')
                """
            )
    finally:
        conn.close()


# -- relational alignment (Codex P1 #6) ------------------------------------ #


def _conn_with_runs() -> sqlite3.Connection:
    """In-memory DB seeded with two requests and two runs of FIN-001."""
    conn = connect(":memory:")
    initialise_schema(conn)
    conn.executemany(
        "INSERT INTO requests (request_id, workflow, subject, department, state, created_at) "
        "VALUES (?, 'finance', 's', 'Finance', 'NEW', ?)",
        [("FIN-001", TS), ("FIN-002", TS)],
    )
    conn.executemany(
        "INSERT INTO investigations (run_id, request_id, status, started_at) VALUES (?, ?, 'X', ?)",
        [("run-1", "FIN-001", TS), ("run-2", "FIN-001", TS)],
    )
    conn.commit()
    return conn


def test_decision_run_must_match_its_request() -> None:
    conn = _conn_with_runs()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            # run-1 belongs to FIN-001, not FIN-002.
            conn.execute(
                "INSERT INTO decisions (run_id, request_id, decision, outcome, decided_at) "
                "VALUES ('run-1', 'FIN-002', 'approved', NULL, ?)",
                (TS,),
            )
    finally:
        conn.close()


def test_audit_event_run_must_match_its_request() -> None:
    conn = _conn_with_runs()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO audit_events (run_id, request_id, event_type, created_at) "
                "VALUES ('run-1', 'FIN-002', 'note', ?)",
                (TS,),
            )
    finally:
        conn.close()


def test_simulated_action_decision_run_must_align() -> None:
    conn = _conn_with_runs()
    try:
        cur = conn.execute(
            "INSERT INTO decisions (run_id, request_id, decision, outcome, decided_at) "
            "VALUES ('run-1', 'FIN-001', 'approved', NULL, ?)",
            (TS,),
        )
        decision_id = cur.lastrowid
        with pytest.raises(sqlite3.IntegrityError):
            # Decision id belongs to run-1, but the action claims run-2.
            conn.execute(
                "INSERT INTO simulated_actions (decision_id, run_id, action_type, created_at) "
                "VALUES (?, 'run-2', 'simulate', ?)",
                (decision_id, TS),
            )
    finally:
        conn.close()


def test_valid_relationship_chain_is_accepted() -> None:
    conn = _conn_with_runs()
    try:
        cur = conn.execute(
            "INSERT INTO decisions (run_id, request_id, decision, outcome, decided_at) "
            "VALUES ('run-1', 'FIN-001', 'approved', 'mark_ready_for_processing', ?)",
            (TS,),
        )
        decision_id = cur.lastrowid
        conn.execute(
            "INSERT INTO simulated_actions (decision_id, run_id, action_type, created_at) "
            "VALUES (?, 'run-1', 'simulate', ?)",
            (decision_id, TS),
        )
        conn.execute(
            "INSERT INTO audit_events (run_id, request_id, event_type, created_at) "
            "VALUES ('run-1', 'FIN-001', 'decided', ?)",
            (TS,),
        )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM simulated_actions").fetchone()[0] == 1
    finally:
        conn.close()
