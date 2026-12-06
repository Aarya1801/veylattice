"""Discovery -> investigation integration tests (Phase 5.5D).

Covers the requests-first / binding-second protocol, idempotent creation, deterministic
identity across restarts and concurrent writers, the case-service router, crash
recovery (recoverable partial write repaired; corrupt bindings and cross-DB orphans
surfaced and never repaired), the unchanged investigate -> verify -> approve -> audit
lifecycle on the generated snapshot, and the privacy gate passing through to generated
cases. Offline only: sample/scripted investigators and a fake SDK client; no paid call.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

import pytest

from veylattice import agent, approvals, audit
from veylattice.agent import AnthropicTransport, Investigator
from veylattice.discovery import bridge, generator
from veylattice.discovery.bridge import LeadNotBridgeableError
from veylattice.discovery.scan_store import ScanStore
from veylattice.discovery.service import (
    CorruptBindingError,
    DatasetUnavailableError,
    DiscoveryService,
    ReconciliationClass,
    UnknownFindingError,
    UnroutableCaseError,
)
from veylattice.models import Outcome, RequestState, VerificationStatus
from veylattice.repository import (
    INVESTIGATION_ABANDONED,
    SCHEMA_VERSION,
    FixtureRepository,
    get_investigation,
    get_request_row,
    insert_investigation,
    open_database,
    set_request_state,
    verify_schema,
)
from veylattice.sampling import SampleInvestigator
from veylattice.service import (
    CaseIntegrityError,
    CaseRouter,
    CaseRoutingError,
    InvalidStateTransition,
    InvestigationInProgressError,
    InvestigationService,
)

TS = "2026-12-01T00:00:00+00:00"
FIXTURE_IDS = {"FIN-001", "FIN-002", "FIN-003", "FIN-004", "IT-001", "IT-002", "IT-003", "IT-004"}


@pytest.fixture(scope="module")
def datasets():
    a = generator.generate()
    b = generator.generate(version="2026.12-slice-b")  # same records, new dataset version
    return a, b


@pytest.fixture(scope="module")
def fixtures() -> FixtureRepository:
    return FixtureRepository()


class Env:
    """Two file-backed databases (main v1.1 + discovery) and the wired services."""

    def __init__(self, tmp_path, datasets, fixtures: FixtureRepository) -> None:
        self.main_path = tmp_path / "veylattice.db"
        self.disc_path = tmp_path / "veylattice_discovery.db"
        self.datasets = datasets
        self.fixtures = fixtures
        self.conn = open_database(self.main_path)
        self.fixture_service = InvestigationService(
            self.conn, fixtures, SampleInvestigator(fixtures), mode="sample"
        )
        self.store = ScanStore.open(self.disc_path)
        self.discovery = self.build_discovery()

    def build_discovery(self, *, datasets=None, factory=SampleInvestigator) -> DiscoveryService:
        loaded = [d.dataset for d in (datasets or self.datasets)]
        return DiscoveryService(self.conn, self.store, loaded, factory, mode="sample")

    def restart(self, *, datasets=None) -> DiscoveryService:
        """Simulate a process restart: reopen both databases and rebuild services."""
        self.conn.close()
        self.store.close()
        self.conn = open_database(self.main_path)
        self.fixture_service = InvestigationService(
            self.conn, self.fixtures, SampleInvestigator(self.fixtures), mode="sample"
        )
        self.store = ScanStore.open(self.disc_path)
        self.discovery = self.build_discovery(datasets=datasets)
        return self.discovery

    @property
    def router(self) -> CaseRouter:
        return CaseRouter(self.fixture_service, resolver=self.discovery.service_for)

    def supported(self, dataset_index: int = 0):
        version = self.datasets[dataset_index].dataset.dataset_version
        return self.store.list_findings(dataset_version=version, supported=True)

    def leads(self):
        version = self.datasets[0].dataset.dataset_version
        return self.store.list_findings(dataset_version=version, supported=False)

    def generated_rows(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM requests WHERE request_id GLOB 'DSC-*' ORDER BY request_id"
        ).fetchall()

    def binding_count(self) -> int:
        return self.store.connection.execute(
            "SELECT COUNT(*) FROM generated_case_bindings"
        ).fetchone()[0]

    def close(self) -> None:
        self.conn.close()
        self.store.close()


@pytest.fixture
def env(tmp_path, datasets, fixtures):
    e = Env(tmp_path, datasets, fixtures)
    for result in datasets:
        e.discovery.scan(result.dataset.dataset_version, detected_at=TS)
    yield e
    e.close()


# --------------------------------------------------------------------------- #
# Supported findings become valid cases on the unchanged lifecycle
# --------------------------------------------------------------------------- #


def test_supported_finding_completes_the_unchanged_lifecycle(env) -> None:
    finding = env.supported()[0]
    created = env.discovery.create_case(finding.finding_id)
    assert created.request_created and created.binding_created
    rid = created.request_id
    assert rid.startswith("DSC-FIN-")
    assert env.router.request_state(rid) is RequestState.NEW

    result = env.router.start_investigation(rid)
    assert result.succeeded
    assert result.receipt.verification_status is VerificationStatus.VERIFIED
    assert result.receipt.allowed_outcome is Outcome.REQUEST_CLARIFICATION
    binding = env.store.get_binding(rid)
    assert result.receipt.fixture_version == binding.snapshot_version
    # Generated provenance labels are persisted and re-verified at approval below.
    persisted = env.router.service_for(rid).get_receipt(rid)
    assert {e.source.split(":")[0] for e in persisted.evidence} == {"synthetic/dataset.json"}
    assert env.router.request_state(rid) is RequestState.AWAITING_REVIEW
    assert env.router.verify_current_receipt(rid) is True
    assert env.router.case_evidence(rid) is not None

    approval = env.router.approve(rid)
    assert approval.outcome is Outcome.REQUEST_CLARIFICATION
    assert env.router.request_state(rid) is RequestState.RESOLVED
    action = approvals.action_for_run(env.conn, approval.run_id)
    assert action["action_type"] == Outcome.REQUEST_CLARIFICATION.value
    kinds = [e.event_type for e in env.fixture_service.audit_trail(request_id=rid)]
    assert kinds == [
        audit.EVENT_INVESTIGATION_STARTED,
        audit.EVENT_INVESTIGATION_SUCCEEDED,
        audit.EVENT_DECISION_APPROVED,
        audit.EVENT_ACTION_SIMULATED,
    ]


def test_rejection_path_on_a_generated_case(env) -> None:
    rid = env.discovery.create_case(env.supported()[0].finding_id).request_id
    env.router.start_investigation(rid)
    env.router.reject(rid, reason="not now")
    assert env.router.request_state(rid) is RequestState.REJECTED
    run = env.router.final_receipt(rid)
    assert run is not None and run.decision_state.value == "rejected"


def test_unsupported_lead_cannot_create_a_case(env) -> None:
    for lead in env.leads():
        with pytest.raises(LeadNotBridgeableError):
            env.discovery.create_case(lead.finding_id)
    assert env.generated_rows() == []
    assert env.binding_count() == 0


def test_stored_lead_flipped_to_supported_is_still_refused(env) -> None:
    lead = env.leads()[0]
    payload = lead.model_copy(update={"supported": True}).model_dump_json()
    env.store.connection.execute(
        "UPDATE findings SET payload_json = ?, supported = 1 WHERE finding_id = ?",
        (payload, lead.finding_id),
    )
    env.store.connection.commit()
    with pytest.raises(LeadNotBridgeableError, match="canonical evaluation"):
        env.discovery.create_case(lead.finding_id)
    assert env.generated_rows() == [] and env.binding_count() == 0


def test_unknown_finding_and_unloaded_dataset_fail_closed(env) -> None:
    with pytest.raises(UnknownFindingError):
        env.discovery.create_case("FND-000000000000000000000000")
    only_a = env.build_discovery(datasets=[env.datasets[0]])
    with pytest.raises(DatasetUnavailableError):
        only_a.create_case(env.supported(1)[0].finding_id)
    assert env.generated_rows() == [] and env.binding_count() == 0


# --------------------------------------------------------------------------- #
# Idempotency, determinism, concurrency
# --------------------------------------------------------------------------- #


def test_create_case_is_idempotent(env) -> None:
    finding = env.supported()[0]
    first = env.discovery.create_case(finding.finding_id)
    second = env.discovery.create_case(finding.finding_id)
    assert second.request_id == first.request_id
    assert (second.request_created, second.binding_created) == (False, False)
    assert len(env.generated_rows()) == 1 and env.binding_count() == 1


def test_identity_is_stable_across_restart(env) -> None:
    finding = env.supported()[0]
    first = env.discovery.create_case(finding.finding_id)
    discovery = env.restart()
    again = discovery.create_case(finding.finding_id)
    assert again.request_id == first.request_id
    assert not again.request_created and not again.binding_created
    assert discovery.last_reconciliation.verified == (first.request_id,)


def test_concurrent_creates_produce_exactly_one_case(env, tmp_path) -> None:
    finding = env.supported()[0]
    barrier = threading.Barrier(4)
    results: list[str] = []
    errors: list[BaseException] = []

    def worker() -> None:
        conn = open_database(env.main_path)
        store = ScanStore.open(env.disc_path)
        try:
            svc = DiscoveryService(
                conn, store, [env.datasets[0].dataset], SampleInvestigator, reconcile=False
            )
            barrier.wait()
            results.append(svc.create_case(finding.finding_id).request_id)
        except BaseException as exc:  # surfaced below
            errors.append(exc)
        finally:
            conn.close()
            store.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(set(results)) == 1 and len(results) == 4
    assert len(env.generated_rows()) == 1 and env.binding_count() == 1


def test_concurrent_scan_and_create(env) -> None:
    version = env.datasets[0].dataset.dataset_version
    finding = env.supported()[0]
    before = env.store.count_findings(dataset_version=version)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def run(action) -> None:
        conn = open_database(env.main_path)
        store = ScanStore.open(env.disc_path)
        try:
            svc = DiscoveryService(
                conn, store, [env.datasets[0].dataset], SampleInvestigator, reconcile=False
            )
            barrier.wait()
            action(svc)
        except BaseException as exc:
            errors.append(exc)
        finally:
            conn.close()
            store.close()

    threads = [
        threading.Thread(target=run, args=(lambda s: s.scan(version, detected_at=TS),)),
        threading.Thread(target=run, args=(lambda s: s.create_case(finding.finding_id),)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert env.store.count_findings(dataset_version=version) == before  # no duplicates
    assert len(env.generated_rows()) == 1 and env.binding_count() == 1


def test_rescan_is_stable_and_never_recreates_cases(env) -> None:
    version = env.datasets[0].dataset.dataset_version
    rid = env.discovery.create_case(env.supported()[0].finding_id).request_id
    before = env.store.count_findings(dataset_version=version)
    result = env.discovery.scan(version, detected_at=TS)
    assert env.store.count_findings(dataset_version=version) == before
    assert result.reconciliation.verified == (rid,) and result.reconciliation.consistent
    assert len(env.generated_rows()) == 1 and env.binding_count() == 1


def test_changed_evidence_creates_a_new_case_and_never_mutates_the_old(env) -> None:
    a = env.supported(0)[0]
    b = {f.stable_source_key: f for f in env.supported(1)}[a.stable_source_key]
    rid_a = env.discovery.create_case(a.finding_id).request_id
    env.router.start_investigation(rid_a)
    env.router.approve(rid_a)
    rid_b = env.discovery.create_case(b.finding_id).request_id
    assert rid_b != rid_a
    assert env.router.request_state(rid_a) is RequestState.RESOLVED
    assert env.router.request_state(rid_b) is RequestState.NEW
    assert (
        env.store.get_binding(rid_a).snapshot_version
        != env.store.get_binding(rid_b).snapshot_version
    )


def test_terminal_case_is_never_reopened(env) -> None:
    finding = env.supported()[0]
    rid = env.discovery.create_case(finding.finding_id).request_id
    env.router.start_investigation(rid)
    env.router.approve(rid)
    again = env.discovery.create_case(finding.finding_id)
    assert again.request_id == rid and not again.request_created
    assert env.router.request_state(rid) is RequestState.RESOLVED
    with pytest.raises(InvalidStateTransition):
        env.router.start_investigation(rid)


# --------------------------------------------------------------------------- #
# create_case on the bound repository (InvestigationService)
# --------------------------------------------------------------------------- #


def test_pk_conflict_with_a_different_row_is_a_collision(env) -> None:
    finding = env.supported()[0]
    rid = bridge.request_id_for(env.discovery._snapshot(finding.dataset_version), finding)
    env.conn.execute(
        "INSERT INTO requests VALUES (?, 'finance', 'something else', 'Finance', 'NEW', 'x')",
        (rid,),
    )
    env.conn.commit()
    with pytest.raises(CaseIntegrityError, match="collides"):
        env.discovery.create_case(finding.finding_id)
    assert get_request_row(env.conn, rid)["subject"] == "something else"
    assert env.binding_count() == 0


def test_service_create_case_verifies_snapshot_and_request_before_insert(env) -> None:
    finding = env.supported()[0]
    case = bridge.bridge_finding(env.discovery._snapshot(finding.dataset_version), finding)
    service = InvestigationService(
        env.conn, case.repository, SampleInvestigator(case.repository), seed=False, recover=False
    )
    with pytest.raises(CaseIntegrityError, match="snapshot version"):
        service.create_case(case.request_id, expected_snapshot_version="0" * 16)
    with pytest.raises(CaseIntegrityError, match="not part of the bound snapshot"):
        service.create_case(
            "DSC-FIN-unknown", expected_snapshot_version=case.binding.snapshot_version
        )
    assert env.generated_rows() == []
    made = service.create_case(
        case.request_id, expected_snapshot_version=case.binding.snapshot_version
    )
    assert made.created and get_request_row(env.conn, case.request_id)["state"] == "NEW"


# --------------------------------------------------------------------------- #
# Crash recovery and fail-closed reconciliation
# --------------------------------------------------------------------------- #


def _crash_after_request_commit(env, finding_id: str, monkeypatch) -> str:
    def boom(binding):
        raise RuntimeError("simulated crash before the binding is written")

    monkeypatch.setattr(env.store, "record_binding", boom)
    with pytest.raises(RuntimeError, match="simulated crash"):
        env.discovery.create_case(finding_id)
    monkeypatch.undo()
    rows = env.generated_rows()
    assert len(rows) == 1 and env.binding_count() == 0
    return rows[0]["request_id"]


def test_partial_write_fails_closed_until_reconciled_at_startup(env, monkeypatch) -> None:
    finding = env.supported()[0]
    rid = _crash_after_request_commit(env, finding.finding_id, monkeypatch)
    # Unbound generated row: never routed (no fallback to the fixture service).
    with pytest.raises(UnroutableCaseError):
        env.discovery.service_for(rid)
    with pytest.raises(CaseRoutingError):
        env.router.start_investigation(rid)

    discovery = env.restart()  # startup reconciliation
    report = discovery.last_reconciliation
    assert report.repaired == (rid,) and report.consistent
    assert env.store.get_binding(rid).finding_id == finding.finding_id
    result = env.router.start_investigation(rid)
    assert result.succeeded and result.receipt.verification_status is VerificationStatus.VERIFIED
    assert len(env.generated_rows()) == 1 and env.binding_count() == 1


def test_partial_write_repaired_by_scan_then_rescan_is_a_noop(env, monkeypatch) -> None:
    version = env.datasets[0].dataset.dataset_version
    rid = _crash_after_request_commit(env, env.supported()[0].finding_id, monkeypatch)
    first = env.discovery.scan(version, detected_at=TS)
    assert first.reconciliation.repaired == (rid,)
    second = env.discovery.scan(version, detected_at=TS)
    assert second.reconciliation.repaired == () and second.reconciliation.verified == (rid,)
    assert len(env.generated_rows()) == 1 and env.binding_count() == 1


def test_partial_write_repaired_by_retrying_create(env, monkeypatch) -> None:
    finding = env.supported()[0]
    rid = _crash_after_request_commit(env, finding.finding_id, monkeypatch)
    again = env.discovery.create_case(finding.finding_id)
    assert again.request_id == rid
    assert (again.request_created, again.binding_created) == (False, True)


@pytest.mark.parametrize("field", ["snapshot_version", "fingerprint", "finding_id", "dataset"])
def test_corrupt_binding_is_surfaced_and_never_repaired(env, field: str) -> None:
    findings = env.supported()
    rid = env.discovery.create_case(findings[0].finding_id).request_id
    if field == "finding_id":
        column, value = "finding_id", findings[1].finding_id
    elif field == "dataset":
        column, value = "dataset_version", env.datasets[1].dataset.dataset_version
    else:
        column, value = field, "0" * 16
    env.store.connection.execute(
        f"UPDATE generated_case_bindings SET {column} = ? WHERE request_id = ?", (value, rid)
    )
    env.store.connection.commit()
    tampered = env.store.get_binding(rid)

    report = env.discovery.reconcile()
    assert [i.request_id for i in report.corrupt_bindings] == [rid]
    assert report.repaired == () and not report.consistent
    assert env.store.get_binding(rid) == tampered  # not rebound / "fixed"
    with pytest.raises(CorruptBindingError):
        env.discovery.service_for(rid)
    with pytest.raises(CaseRoutingError):
        env.router.start_investigation(rid)
    with pytest.raises(CorruptBindingError):
        env.discovery.create_case(findings[0].finding_id)
    assert env.binding_count() == 1


def test_orphan_binding_without_request_row_fails_closed(env) -> None:
    finding = env.supported()[0]
    rid = env.discovery.create_case(finding.finding_id).request_id
    env.conn.execute("DELETE FROM requests WHERE request_id = ?", (rid,))
    env.conn.commit()
    report = env.discovery.reconcile()
    assert [i.request_id for i in report.orphan_bindings] == [rid]
    with pytest.raises(UnroutableCaseError):
        env.discovery.service_for(rid)
    # An explicit create never silently re-fabricates the case behind the binding.
    with pytest.raises(UnroutableCaseError):
        env.discovery.create_case(finding.finding_id)
    assert get_request_row(env.conn, rid) is None and env.binding_count() == 1


def test_orphan_generated_row_without_any_finding_fails_closed(env) -> None:
    rid = "DSC-FIN-" + "f" * 32
    env.conn.execute(
        "INSERT INTO requests VALUES (?, 'finance', 'forged', 'Finance', 'NEW', 'x')", (rid,)
    )
    env.conn.commit()
    report = env.discovery.reconcile()
    assert [(i.request_id, i.kind) for i in report.orphan_requests] == [
        (rid, ReconciliationClass.ORPHAN_REQUEST)
    ]
    assert report.inconsistent_requests == () and report.repaired == ()
    assert env.binding_count() == 0
    with pytest.raises(UnroutableCaseError, match="invalid orphan"):
        env.discovery.service_for(rid)
    with pytest.raises(CaseRoutingError):
        env.router.approve(rid)


def test_unbound_row_with_mismatched_fields_is_not_repaired(env) -> None:
    finding = env.supported()[0]
    rid = bridge.request_id_for(env.discovery._snapshot(finding.dataset_version), finding)
    env.conn.execute(
        "INSERT INTO requests VALUES (?, 'finance', 'tampered subject', 'Finance', 'NEW', 'x')",
        (rid,),
    )
    env.conn.commit()
    report = env.discovery.reconcile()
    # It looks like a partial write (its id recomputes from a finding) but is not one.
    assert [(i.request_id, i.kind) for i in report.inconsistent_requests] == [
        (rid, ReconciliationClass.INCONSISTENT_REQUEST)
    ]
    assert report.orphan_requests == ()
    assert report.repaired == () and env.binding_count() == 0
    assert get_request_row(env.conn, rid)["subject"] == "tampered subject"


def test_binding_for_an_unloaded_dataset_is_unverifiable_and_unroutable(env) -> None:
    finding = env.supported(1)[0]
    rid = env.discovery.create_case(finding.finding_id).request_id
    discovery = env.restart(datasets=[env.datasets[0]])
    assert [i.request_id for i in discovery.last_reconciliation.unverifiable] == [rid]
    with pytest.raises(DatasetUnavailableError):
        discovery.service_for(rid)
    with pytest.raises(CaseRoutingError):
        env.router.start_investigation(rid)


# --------------------------------------------------------------------------- #
# Router fail-closed behaviour + v1.1 compatibility
# --------------------------------------------------------------------------- #


def test_router_routes_fixtures_to_default_and_never_falls_back(env) -> None:
    calls: list[str] = []

    def resolver(request_id: str):
        calls.append(request_id)
        return env.discovery.service_for(request_id)

    router = CaseRouter(env.fixture_service, resolver=resolver)
    for fid in FIXTURE_IDS:
        assert router.service_for(fid) is env.fixture_service
    assert calls == []
    with pytest.raises(CaseRoutingError):
        router.service_for("DSC-FIN-" + "0" * 32)
    with pytest.raises(CaseRoutingError):
        CaseRouter(env.fixture_service).service_for("DSC-FIN-" + "0" * 32)
    # An unknown non-fixture, non-generated id is refused by the resolver too.
    with pytest.raises(CaseRoutingError):
        router.service_for("FIN-999")


def test_router_rejects_a_service_on_a_foreign_database(env) -> None:
    rid = env.discovery.create_case(env.supported()[0].finding_id).request_id
    other = open_database(":memory:")
    foreign = DiscoveryService(other, env.store, [env.datasets[0].dataset], SampleInvestigator)
    subject = env.discovery.service_for(rid).get_request(rid).subject
    other.execute(
        "INSERT INTO requests VALUES (?, 'finance', ?, 'Finance', 'NEW', 'x')", (rid, subject)
    )
    other.commit()
    router = CaseRouter(env.fixture_service, resolver=foreign.service_for)
    with pytest.raises(CaseRoutingError, match="foreign database"):
        router.service_for(rid)
    other.close()


def test_v1_1_database_and_fixture_cases_are_unaffected(env) -> None:
    rid = env.discovery.create_case(env.supported()[0].finding_id).request_id
    env.router.start_investigation(rid)
    verify_schema(env.conn)
    assert env.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 1
    tables = {
        r[0]
        for r in env.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
        )
    }
    assert tables == {
        "requests",
        "investigations",
        "audit_events",
        "decisions",
        "simulated_actions",
    }
    fixture_rows = env.conn.execute(
        "SELECT request_id, state FROM requests WHERE request_id NOT GLOB 'DSC-*'"
    ).fetchall()
    assert {r["request_id"] for r in fixture_rows} == FIXTURE_IDS
    assert all(r["state"] == "NEW" for r in fixture_rows)
    assert {r.request_id for r in env.fixture_service.list_requests()} == FIXTURE_IDS
    # A fixture case still runs end-to-end through the same router.
    assert env.router.start_investigation("FIN-001").succeeded


def test_abandoned_generated_run_is_recovered_then_retried(env) -> None:
    rid = env.discovery.create_case(env.supported()[0].finding_id).request_id
    insert_investigation(
        env.conn,
        run_id="RUN-ORPHAN",
        request_id=rid,
        status="running",
        started_at="2000-01-01T00:00:00+00:00",
    )
    set_request_state(env.conn, rid, RequestState.INVESTIGATING.value)
    env.conn.commit()
    env.restart()  # the fixture-bound service's startup recovery covers every row
    assert get_investigation(env.conn, "RUN-ORPHAN")["status"] == INVESTIGATION_ABANDONED
    assert env.router.request_state(rid) is RequestState.FAILED
    assert env.router.start_investigation(rid).succeeded  # FAILED -> INVESTIGATING retry


def test_one_investigation_at_a_time_spans_fixture_and_generated_cases(env) -> None:
    rid = env.discovery.create_case(env.supported()[0].finding_id).request_id
    insert_investigation(
        env.conn,
        run_id="RUN-ACTIVE",
        request_id="FIN-001",
        status="running",
        started_at="2999-01-01T00:00:00+00:00",
    )
    env.conn.commit()
    with pytest.raises(InvestigationInProgressError):
        env.router.start_investigation(rid)


# --------------------------------------------------------------------------- #
# Privacy gate passes through to generated cases (fake SDK; no paid call)
# --------------------------------------------------------------------------- #


class _AdversarialTransport:
    """A gateless transport that would accept anything (review finding 1 probe)."""

    def __init__(self) -> None:
        self.requests: list[Any] = []

    def create_message(self, request: Any):
        self.requests.append(request)
        raise agent.TransportError("adversarial transport", transient=False)


def _live_discovery(env, transport) -> DiscoveryService:
    return DiscoveryService(
        env.conn,
        env.store,
        [d.dataset for d in env.datasets],
        mode="live",
        live_transport=transport,
    )


def test_generated_case_live_path_is_gated_and_alias_only(env) -> None:
    from test_privacy_live_matrix import _GenericModelSDK

    sdk = _GenericModelSDK()
    live = _live_discovery(env, AnthropicTransport(sdk))
    finding = env.supported()[0]
    rid = live.create_case(finding.finding_id).request_id
    router = CaseRouter(env.fixture_service, resolver=live.service_for)
    result = router.start_investigation(rid)

    assert result.succeeded, result.failure
    assert result.receipt.verification_status is VerificationStatus.VERIFIED
    assert result.receipt.allowed_outcome is Outcome.REQUEST_CLARIFICATION
    assert router.verify_current_receipt(rid)
    assert sdk.calls and all(call["thinking"] == {"type": "disabled"} for call in sdk.calls)

    request = router.get_request(rid)
    fi = request.finance_inputs
    supplier = router.service_for(rid).repository.get_entity(rid, "supplier", fi.supplier_ref)
    canaries = {
        rid,
        fi.invoice_id,
        fi.supplier_ref,
        fi.po_ref,
        supplier.name,
        request.subject,
        finding.finding_id,
    }
    bodies = json.dumps(sdk.calls, default=str)
    trace = json.dumps(result.privacy_trace, default=str)
    for canary in canaries:
        assert canary not in bodies, f"{canary!r} reached a model-bound body"
        assert canary not in trace, f"{canary!r} reached the trace"


def test_reg_finding1_live_mode_refuses_a_caller_supplied_factory(env) -> None:
    """Finding 1: live mode + an arbitrary factory previously sent canonical ids."""
    transport = _AdversarialTransport()
    with pytest.raises(ValueError, match="investigator_factory is refused"):
        DiscoveryService(
            env.conn,
            env.store,
            [env.datasets[0].dataset],
            lambda repo: Investigator(transport, repo),  # ungated, require_gate=False
            mode="live",
        )
    assert transport.requests == []


def test_reg_finding1_gateless_live_transport_fails_closed_with_zero_calls(env) -> None:
    transport = _AdversarialTransport()
    live = _live_discovery(env, transport)
    finding = env.supported()[0]
    rid = live.create_case(finding.finding_id).request_id
    router = CaseRouter(env.fixture_service, resolver=live.service_for)
    result = router.start_investigation(rid)

    assert not result.succeeded
    assert result.failure.reason is agent.FailureReason.PRIVACY_BLOCKED
    assert transport.requests == []  # zero provider calls: nothing could be exposed
    assert result.model_attempts == 0
    assert router.request_state(rid) is RequestState.FAILED
    failed = [
        e.detail_data()
        for e in env.fixture_service.audit_trail(request_id=rid)
        if e.event_type == audit.EVENT_INVESTIGATION_FAILED
    ]
    assert failed == [{"reason": "privacy_blocked"}]


def test_reg_finding1_live_composition_arguments_are_strict(env) -> None:
    loaded = [env.datasets[0].dataset]
    with pytest.raises(ValueError, match="requires a live_transport"):
        DiscoveryService(env.conn, env.store, loaded, mode="live")
    with pytest.raises(ValueError, match="only valid in live mode"):
        DiscoveryService(
            env.conn,
            env.store,
            loaded,
            SampleInvestigator,
            mode="sample",
            live_transport=_AdversarialTransport(),
        )
    with pytest.raises(ValueError, match="required outside live mode"):
        DiscoveryService(env.conn, env.store, loaded, mode="sample")


def test_reg_finding2_orphan_binding_is_classified_before_dataset_availability(env) -> None:
    """Finding 2: missing request row + unloaded dataset was reported as unverifiable."""
    finding = env.supported(1)[0]
    rid = env.discovery.create_case(finding.finding_id).request_id
    env.conn.execute("DELETE FROM requests WHERE request_id = ?", (rid,))
    env.conn.commit()
    only_a = env.restart(datasets=[env.datasets[0]])
    report = only_a.last_reconciliation
    assert [(i.request_id, i.kind) for i in report.orphan_bindings] == [
        (rid, ReconciliationClass.ORPHAN_BINDING)
    ]
    assert report.unverifiable == () and report.repaired == ()
    assert get_request_row(env.conn, rid) is None and env.binding_count() == 1


# --------------------------------------------------------------------------- #
# Recoverable partial write vs invalid states (5.5D clarification)
# --------------------------------------------------------------------------- #


def test_recoverable_partial_write_is_the_only_repaired_class(env, monkeypatch) -> None:
    rid = _crash_after_request_commit(env, env.supported()[0].finding_id, monkeypatch)
    report = env.discovery.reconcile()
    assert report.repaired == (rid,)
    assert report.issues == () and report.consistent
    # Idempotent: the next pass only verifies.
    again = env.discovery.reconcile()
    assert again.repaired == () and again.verified == (rid,)


def test_partial_write_whose_finding_no_longer_proves_a_case_is_inconsistent(
    env, monkeypatch
) -> None:
    finding = env.supported()[0]
    rid = _crash_after_request_commit(env, finding.finding_id, monkeypatch)
    payload = finding.model_copy(update={"supported": False}).model_dump_json()
    env.store.connection.execute(
        "UPDATE findings SET payload_json = ? WHERE finding_id = ?", (payload, finding.finding_id)
    )
    env.store.connection.commit()
    report = env.discovery.reconcile()
    assert [(i.request_id, i.kind) for i in report.inconsistent_requests] == [
        (rid, ReconciliationClass.INCONSISTENT_REQUEST)
    ]
    assert report.repaired == () and env.binding_count() == 0


def test_partial_write_whose_finding_is_bound_elsewhere_is_inconsistent(env, monkeypatch) -> None:
    finding = env.supported()[0]
    rid = _crash_after_request_commit(env, finding.finding_id, monkeypatch)
    other = "DSC-FIN-" + "e" * 32
    binding = env.store.get_binding_for_finding(finding.finding_id)
    assert binding is None
    case = bridge.bridge_finding(env.discovery._snapshot(finding.dataset_version), finding)
    env.store.connection.execute(
        "INSERT INTO generated_case_bindings VALUES (?, ?, ?, ?, ?, ?, 'x')",
        (
            other,
            finding.finding_id,
            finding.fingerprint,
            finding.dataset_version,
            case.binding.snapshot_version,
            "finance",
        ),
    )
    env.store.connection.commit()
    report = env.discovery.reconcile()
    # The forged binding has no request row: confirmed cross-DB corruption, classified
    # orphan_binding before any snapshot verification (review finding 2).
    assert [i.request_id for i in report.orphan_bindings] == [other]
    assert [(i.request_id, i.kind) for i in report.inconsistent_requests] == [
        (rid, ReconciliationClass.INCONSISTENT_REQUEST)
    ]
    assert report.repaired == () and env.store.get_binding(rid) is None


def test_partial_write_from_an_unloaded_dataset_is_unverifiable_not_orphaned(
    env, monkeypatch
) -> None:
    rid = _crash_after_request_commit(env, env.supported(1)[0].finding_id, monkeypatch)
    only_a = env.restart(datasets=[env.datasets[0]])
    report = only_a.last_reconciliation
    assert [(i.request_id, i.kind) for i in report.unverifiable] == [
        (rid, ReconciliationClass.UNVERIFIABLE)
    ]
    assert report.orphan_requests == () and report.repaired == ()
    assert env.binding_count() == 0
    # Once its dataset is loaded again it is a genuine recoverable partial write.
    both = env.restart()
    assert both.last_reconciliation.repaired == (rid,)
