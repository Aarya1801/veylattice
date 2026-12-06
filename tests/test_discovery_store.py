"""Tests for the discovery database and ScanStore (Phase 5.5B).

Covers the separate fail-safe open/verify/reject-foreign path, dataset immutability,
upsert-by-fingerprint idempotency, scan membership, filtered reads, and the
``discovery_enabled`` flag default (off) — the v1.1 regression guarantee.
"""

import dataclasses
import sqlite3

import pytest

from veylattice import config
from veylattice.discovery import detectors, generator
from veylattice.discovery.scan_store import (
    DISCOVERY_SCHEMA_VERSION,
    BindingConflictError,
    CaseBinding,
    DatasetConflictError,
    FindingIntegrityError,
    IncompatibleDiscoveryDatabaseError,
    ScanStore,
    open_discovery_database,
)

SEED = 20261204
TS = "2026-12-01T00:00:00+00:00"
DID = detectors.DETECTOR_ID
DV = detectors.DETECTOR_VERSION


@pytest.fixture
def scanned():
    result = generator.generate(seed=SEED)
    findings = detectors.scan(result.dataset, detected_at=TS)
    return result.dataset, findings


# -- schema / open path --------------------------------------------------- #


def test_open_creates_and_verifies_schema(tmp_path) -> None:
    path = tmp_path / "discovery.db"
    conn = open_discovery_database(path)
    # Schema version 2 since 5.5D (adds generated_case_bindings).
    assert conn.execute("PRAGMA user_version").fetchone()[0] == DISCOVERY_SCHEMA_VERSION == 2
    conn.close()
    # Reopening an existing valid database verifies and succeeds.
    conn2 = open_discovery_database(path)
    conn2.close()


def test_open_rejects_foreign_database(tmp_path) -> None:
    path = tmp_path / "foreign.db"
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    with pytest.raises(IncompatibleDiscoveryDatabaseError):
        open_discovery_database(path)
    # The foreign database is not modified: its table still exists.
    check = sqlite3.connect(str(path))
    names = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    check.close()
    assert "unrelated" in names
    assert "findings" not in names


def test_does_not_touch_v1_1_runtime_database(tmp_path) -> None:
    """Opening the discovery DB must never open or create the v1.1 runtime DB."""
    discovery = tmp_path / "discovery.db"
    runtime = tmp_path / "veylattice.db"
    ScanStore.open(discovery).close()
    assert not runtime.exists()


# -- dataset registry ----------------------------------------------------- #


def test_register_dataset_is_idempotent(scanned) -> None:
    dataset, _ = scanned
    store = ScanStore.open(":memory:")
    store.register_dataset(dataset)
    store.register_dataset(dataset)  # no-op, no error
    rows = store.connection.execute("SELECT COUNT(*) FROM datasets").fetchone()
    assert rows[0] == 1


def test_register_dataset_conflict_on_changed_hash(scanned) -> None:
    dataset, _ = scanned
    store = ScanStore.open(":memory:")
    store.register_dataset(dataset)
    tampered = generator.GeneratedDataset(
        version=dataset.version,
        generator_version=dataset.generator_version,
        seed=dataset.seed,
        reference_date=dataset.reference_date,
        content_hash="f" * 64,  # different hash, same version id
        dataset_version=dataset.dataset_version,
        suppliers=dataset.suppliers,
        purchase_orders=dataset.purchase_orders,
        invoices=dataset.invoices,
        invoice_history=dataset.invoice_history,
    )
    with pytest.raises(DatasetConflictError):
        store.register_dataset(tampered)


# -- scan + finding persistence ------------------------------------------- #


def test_record_scan_persists_findings_and_membership(scanned) -> None:
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    sid = store.record_scan(
        dataset,
        findings,
        detector_id=detectors.DETECTOR_ID,
        detector_version=detectors.DETECTOR_VERSION,
    )
    assert store.count_findings() == len(findings) == 80
    assert len(store.list_findings(scan_id=sid)) == 80
    assert len(store.list_scans(dataset_version=dataset.dataset_version)) == 1
    # scan_id is stamped onto the persisted finding.
    stored = store.get_finding(findings[0].finding_id)
    assert stored is not None
    assert stored.scan_id == sid
    assert stored.fingerprint == findings[0].fingerprint


def test_upsert_by_fingerprint_is_idempotent(scanned) -> None:
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    sid1 = store.record_scan(
        dataset, findings, detector_id=detectors.DETECTOR_ID, detector_version="1"
    )
    sid2 = store.record_scan(
        dataset, findings, detector_id=detectors.DETECTOR_ID, detector_version="1"
    )
    assert sid1 != sid2
    # Two scans recorded, but the findings table holds one row per fingerprint.
    assert len(store.list_scans()) == 2
    assert store.count_findings() == 80
    # Both scans reference the same findings via membership.
    assert len(store.list_findings(scan_id=sid1)) == 80
    assert len(store.list_findings(scan_id=sid2)) == 80


def test_findings_are_immutable_first_scan_retained(scanned) -> None:
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    sid1 = store.record_scan(
        dataset, findings, detector_id=detectors.DETECTOR_ID, detector_version="1"
    )
    store.record_scan(dataset, findings, detector_id=detectors.DETECTOR_ID, detector_version="1")
    row = store.connection.execute(
        "SELECT first_scan_id FROM findings WHERE finding_id = ?",
        (findings[0].finding_id,),
    ).fetchone()
    assert row["first_scan_id"] == sid1  # the original scan is never overwritten


def test_list_findings_filters(scanned) -> None:
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    store.record_scan(dataset, findings, detector_id=detectors.DETECTOR_ID, detector_version="1")
    supported = store.list_findings(supported=True)
    leads = store.list_findings(supported=False)
    assert len(supported) == 40
    assert len(leads) == 40
    assert all(f.supported for f in supported)
    assert not any(f.supported for f in leads)
    assert len(store.list_findings(category="amount_discrepancy")) == 80
    assert store.list_findings(category="no_such_category") == ()
    assert len(store.list_findings(dataset_version=dataset.dataset_version)) == 80


def test_get_finding_absent_returns_none() -> None:
    store = ScanStore.open(":memory:")
    assert store.get_finding("FND-does-not-exist") is None


# -- config flag (v1.1 regression: discovery off by default) -------------- #


def test_discovery_disabled_by_default() -> None:
    settings = config.load_settings({})
    assert settings.discovery_enabled is False
    assert settings.discovery_db_path.name == "veylattice_discovery.db"


# -- review regression tests (one per reported failure scenario) ---------- #


def test_reg_finding1_non_recomputing_fingerprint_rejected(scanned) -> None:
    """Finding 1: a finding whose fingerprint does not recompute is rejected."""
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    tampered = findings[0].model_copy(update={"fingerprint": "0" * 64})
    with pytest.raises(FindingIntegrityError):
        store.record_scan(dataset, [tampered], detector_id=DID, detector_version=DV)
    assert store.count_findings() == 0  # nothing persisted


def test_reg_finding1_finding_id_not_deriving_from_fingerprint_rejected(scanned) -> None:
    """Finding 1: a finding_id that does not derive from the fingerprint is rejected
    (a silent finding_id collision can no longer link a scan to the wrong row)."""
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    tampered = findings[0].model_copy(update={"finding_id": "FND-000000000000000000000000"})
    with pytest.raises(FindingIntegrityError):
        store.record_scan(dataset, [tampered], detector_id=DID, detector_version=DV)
    assert store.count_findings() == 0


def test_reg_finding1_scan_binding_mismatch_rejected(scanned) -> None:
    """Finding 1: a finding from another dataset/detector cannot be recorded under a
    scan for dataset A and detector `wrong.detector`."""
    dataset_a, _ = scanned
    result_b = generator.generate(seed=SEED + 99)
    findings_b = detectors.scan(result_b.dataset, detected_at=TS)
    store = ScanStore.open(":memory:")
    store.register_dataset(dataset_a)
    with pytest.raises(FindingIntegrityError):
        store.record_scan(
            dataset_a, [findings_b[0]], detector_id="wrong.detector", detector_version=DV
        )
    assert store.count_findings() == 0


def test_reg_finding1_duplicate_inputs_rejected(scanned) -> None:
    """Finding 1: duplicate findings in one scan input are rejected (no inflated
    finding_count with a single membership row)."""
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    with pytest.raises(FindingIntegrityError):
        store.record_scan(dataset, [findings[0], findings[0]], detector_id=DID, detector_version=DV)
    assert store.count_findings() == 0
    assert store.list_scans() == ()


def test_reg_finding1_conflict_on_immutable_field_rejected(scanned) -> None:
    """Finding 1: on a persistence conflict, a disagreeing immutable field is a
    collision error — never silently ignored (no `INSERT OR IGNORE`)."""
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    original = findings[0]
    store.record_scan(dataset, [original], detector_id=DID, detector_version=DV)
    # Same id + fingerprint (both recompute), but the derived `supported` flag flipped.
    flipped = original.model_copy(update={"supported": not original.supported})
    with pytest.raises(FindingIntegrityError):
        store.record_scan(dataset, [flipped], detector_id=DID, detector_version=DV)
    # The original row is intact; only the first scan is recorded.
    stored = store.get_finding(original.finding_id)
    assert stored is not None
    assert stored.supported == original.supported
    assert len(store.list_scans()) == 1


def test_reg_finding2_tampered_records_with_stale_hash_rejected(scanned) -> None:
    """Finding 2: modifying records while keeping the claimed hash/version is rejected
    because the store recomputes the identity from the records."""
    dataset, _ = scanned
    first = dataset.invoices[0]
    altered_invoices = (
        first.model_copy(update={"amount_minor": first.amount_minor + 1}),
        *dataset.invoices[1:],
    )
    tampered = generator.GeneratedDataset(
        version=dataset.version,
        generator_version=dataset.generator_version,
        seed=dataset.seed,
        reference_date=dataset.reference_date,
        content_hash=dataset.content_hash,  # stale claimed hash
        dataset_version=dataset.dataset_version,  # stale claimed version
        suppliers=dataset.suppliers,
        purchase_orders=dataset.purchase_orders,
        invoices=altered_invoices,
        invoice_history=dataset.invoice_history,
    )
    store = ScanStore.open(":memory:")
    with pytest.raises(DatasetConflictError):
        store.register_dataset(tampered)


def test_reg_finding3_structurally_incompatible_db_rejected(tmp_path) -> None:
    """Finding 3: a database with our table *names* but the wrong structure is
    rejected (columns/types/keys/FKs are verified, not just names)."""
    path = tmp_path / "lookalike.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE datasets (id INTEGER PRIMARY KEY);
        CREATE TABLE scans (id INTEGER PRIMARY KEY);
        CREATE TABLE findings (id INTEGER PRIMARY KEY);
        CREATE TABLE scan_findings (id INTEGER PRIMARY KEY);
        CREATE TABLE generated_case_bindings (id INTEGER PRIMARY KEY);
        """
    )
    conn.execute(f"PRAGMA user_version = {DISCOVERY_SCHEMA_VERSION}")
    conn.commit()
    conn.close()
    with pytest.raises(IncompatibleDiscoveryDatabaseError):
        open_discovery_database(path)


def test_discovery_flag_parsing() -> None:
    assert config.load_settings({"VEYLATTICE_DISCOVERY_ENABLED": "true"}).discovery_enabled is True
    assert config.load_settings({"VEYLATTICE_DISCOVERY_ENABLED": "1"}).discovery_enabled is True
    assert config.load_settings({"VEYLATTICE_DISCOVERY_ENABLED": "on"}).discovery_enabled is True
    assert config.load_settings({"VEYLATTICE_DISCOVERY_ENABLED": "no"}).discovery_enabled is False
    assert config.load_settings({"VEYLATTICE_DISCOVERY_ENABLED": ""}).discovery_enabled is False
    assert (
        config.load_settings({"VEYLATTICE_DISCOVERY_ENABLED": "maybe"}).discovery_enabled is False
    )


# -- 5.5D: schema v2 + generated-case bindings ----------------------------- #


_V1_SCHEMA = """
CREATE TABLE datasets (
    dataset_version TEXT PRIMARY KEY, version_label TEXT NOT NULL,
    generator_version TEXT NOT NULL, content_hash TEXT NOT NULL, seed INTEGER NOT NULL,
    reference_date TEXT NOT NULL, record_counts TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE scans (
    scan_id TEXT PRIMARY KEY,
    dataset_version TEXT NOT NULL REFERENCES datasets(dataset_version),
    detector_id TEXT NOT NULL, detector_version TEXT NOT NULL, started_at TEXT NOT NULL,
    finding_count INTEGER NOT NULL
);
CREATE TABLE findings (
    finding_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE,
    dataset_version TEXT NOT NULL REFERENCES datasets(dataset_version),
    detector_id TEXT NOT NULL, detector_version TEXT NOT NULL, domain TEXT NOT NULL,
    category TEXT NOT NULL, stable_source_key TEXT NOT NULL, supported INTEGER NOT NULL,
    first_scan_id TEXT NOT NULL REFERENCES scans(scan_id), payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE scan_findings (
    scan_id TEXT NOT NULL REFERENCES scans(scan_id),
    finding_id TEXT NOT NULL REFERENCES findings(finding_id),
    PRIMARY KEY (scan_id, finding_id)
);
"""


def test_version_1_discovery_database_is_rejected_unmodified(tmp_path) -> None:
    """A 5.5B (v1) discovery DB is rejected before any write, never migrated."""
    path = tmp_path / "v1.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(_V1_SCHEMA)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    before = path.read_bytes()
    with pytest.raises(IncompatibleDiscoveryDatabaseError, match="schema version 1"):
        open_discovery_database(path)
    assert path.read_bytes() == before


def _binding(finding, **overrides) -> CaseBinding:
    values = {
        "request_id": "DSC-FIN-" + "a" * 32,
        "finding_id": finding.finding_id,
        "fingerprint": finding.fingerprint,
        "dataset_version": finding.dataset_version,
        "snapshot_version": "b" * 16,
        "workflow": "finance",
    }
    values.update(overrides)
    return CaseBinding(**values)


def test_record_binding_is_idempotent_and_never_overwrites(scanned) -> None:
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    store.record_scan(dataset, findings, detector_id=DID, detector_version=DV)
    binding = _binding(findings[0])
    assert store.record_binding(binding) is True
    assert store.record_binding(binding) is False  # identical: idempotent
    for changed in (
        {"snapshot_version": "c" * 16},
        {"fingerprint": "0" * 64},
        {"request_id": "DSC-FIN-" + "c" * 32},  # same finding, other request
        {"finding_id": findings[1].finding_id},  # same request, other finding
    ):
        with pytest.raises(BindingConflictError):
            store.record_binding(dataclasses.replace(binding, **changed))
    assert store.list_bindings() == (binding,)
    assert store.get_binding(binding.request_id) == binding
    assert store.get_binding_for_finding(binding.finding_id) == binding


def test_binding_requires_a_stored_finding(scanned) -> None:
    dataset, findings = scanned
    store = ScanStore.open(":memory:")
    store.register_dataset(dataset)
    with pytest.raises(sqlite3.IntegrityError):
        store.record_binding(_binding(findings[0]))  # FK: finding not persisted
    assert store.list_bindings() == ()
