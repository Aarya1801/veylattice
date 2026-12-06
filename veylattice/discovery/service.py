"""``DiscoveryService``: the finding -> investigation façade (ARCHITECTURE §4.4–§4.6).

Owns the cross-database protocol between the untouched v1.1 runtime database (the
authoritative ``requests`` row and everything that hangs off it) and the separate
discovery database (the durable generated-case binding, which is routing authority).

* **Requests-first, binding-second.** There is no cross-DB transaction.
  :meth:`create_case` first inserts the immutable ``NEW`` request through the
  existing :meth:`InvestigationService.create_case` (single-DB atomic,
  ``INSERT OR IGNORE`` + immutable-field equality), then records the binding
  (equality-on-conflict, never overwrite).
* **Routing.** :meth:`service_for` is the :class:`~veylattice.service.CaseRouter`
  resolver: it re-verifies the binding against the recomputed identity, rebuilds the
  immutable :class:`GeneratedCaseRepository` and returns an ``InvestigationService``
  bound to it, so the unchanged lifecycle, receipt verification, approval and audit
  run on the correct snapshot. Anything inconsistent fails closed.
* **Reconciliation** (startup and after every scan) repairs only a *recoverable
  partial write* and surfaces — never repairs — every other inconsistency
  (ARCHITECTURE §4.6). The classes are exact (:class:`ReconciliationClass`):

  - ``recoverable_partial_write`` — the only repairable state, produced by a crash
    between the two writes of :meth:`DiscoveryService.create_case`. **All** must hold:
    the generated ``requests`` row exists; no binding exists for it; a stored,
    supported finding of a **loaded** dataset recomputes to exactly that request id;
    that finding re-proves as a case; it is not bound to any other request; and the
    row's immutable ``workflow``/``subject``/``department`` equal the derived
    definition. The binding is then the only missing piece, so writing it is
    idempotent and changes no case state.
  - ``orphan_request`` (invalid) — a generated row no stored supported finding
    recomputes to: nothing can route or re-verify it.
  - ``inconsistent_request`` (invalid) — an unbound row whose id does recompute from a
    finding, but the finding no longer proves a case, is bound elsewhere, or the row's
    immutable fields differ. It looks like a partial write but is not one.
  - ``orphan_binding`` (invalid) — a binding whose request row is missing.
  - ``corrupt_binding`` (invalid) — a binding inconsistent with its recomputed
    identity, its finding, its snapshot or its request row.
  - ``unverifiable`` — the binding's (or matching finding's) dataset is not loaded.

  Invalid states require fresh investigation or explicit supersession; they are never
  rebound, re-created, deleted or "fixed".

No model call, network access or paid path exists here. Offline (sample / replay /
scripted) investigators come from the injected ``investigator_factory``. **Live mode is
composed here, never by the caller:** ``mode="live"`` refuses a caller-supplied factory
and requires a ``live_transport``, from which every generated case's investigator is
built exactly like the other live entrypoints (UI live mode, ``run_live_smoke``):
``agent.live_privacy_wiring`` shares the transport's own outbound gate + per-run alias
map, and ``require_gate=True`` makes a gateless transport fail closed with
``privacy_blocked`` and zero provider calls (PRIVACY §5; ARCHITECTURE §4.9). No
parallel privacy mechanism exists here.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from ..agent import Investigator, ModelTransport, live_privacy_wiring
from ..policies import PolicyCatalogue, default_catalogue
from ..repository import get_request_row, verify_schema
from ..service import UNKNOWN_MODE, CaseCreation, InvestigationService
from . import detectors
from .bridge import (
    BridgedCase,
    BridgeError,
    bridge_finding,
    derive_request_id,
)
from .generated_repository import (
    GENERATED_REQUEST_PREFIX,
    DatasetSnapshot,
    GeneratedCaseRepository,
)
from .generator import GeneratedDataset
from .scan_store import CaseBinding, DatasetConflictError, ScanStore


class DiscoveryServiceError(Exception):
    """Base error for the discovery service (every subclass fails closed)."""


class UnknownFindingError(DiscoveryServiceError):
    """The finding is not in the discovery store."""


class DatasetUnavailableError(DiscoveryServiceError):
    """The finding's/binding's dataset version is not loaded, so it cannot be verified."""


class CorruptBindingError(DiscoveryServiceError):
    """A binding is inconsistent with its recomputed identity or the main-DB row.

    Never auto-repaired: requires fresh investigation or explicit supersession.
    """


class UnroutableCaseError(DiscoveryServiceError):
    """A request id has no valid binding (or its request row is missing)."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


LIVE_MODE = "live"


def _gated_live_factory(
    transport: ModelTransport, model: str | None
) -> Callable[[GeneratedCaseRepository], Investigator]:
    """The one live composition for generated cases (reuses the existing enforcement)."""

    def factory(repository: GeneratedCaseRepository) -> Investigator:
        gate, alias_map_factory = live_privacy_wiring(transport)
        kwargs = {} if model is None else {"model": model}
        return Investigator(
            transport,
            repository,
            alias_map_factory=alias_map_factory,
            gate=gate,
            require_gate=True,  # gateless transport -> PRIVACY_BLOCKED, zero calls
            **kwargs,
        )

    return factory


@dataclass(frozen=True)
class DiscoveryCase:
    """Result of :meth:`DiscoveryService.create_case`."""

    request_id: str
    finding_id: str
    request_created: bool  # False: the identical request row already existed
    binding_created: bool  # False: the identical binding already existed


class ReconciliationClass(StrEnum):
    """The exact reconciliation classes (see the module docstring for definitions)."""

    VERIFIED = "verified"
    RECOVERABLE_PARTIAL_WRITE = "recoverable_partial_write"  # the only repaired class
    ORPHAN_REQUEST = "orphan_request"
    INCONSISTENT_REQUEST = "inconsistent_request"
    ORPHAN_BINDING = "orphan_binding"
    CORRUPT_BINDING = "corrupt_binding"
    UNVERIFIABLE = "unverifiable"


@dataclass(frozen=True)
class ReconciliationIssue:
    request_id: str
    kind: ReconciliationClass
    reason: str


@dataclass(frozen=True)
class ReconciliationReport:
    """Outcome of one reconciliation pass. Only ``repaired`` changed any state.

    ``repaired`` lists recoverable partial writes whose missing binding was written;
    every other non-``verified`` list is a surfaced, unrepaired, fail-closed state.
    """

    verified: tuple[str, ...] = ()
    repaired: tuple[str, ...] = ()  # recoverable partial writes (binding written)
    orphan_requests: tuple[ReconciliationIssue, ...] = ()  # no finding recomputes to row
    inconsistent_requests: tuple[ReconciliationIssue, ...] = ()  # looks partial; is not
    orphan_bindings: tuple[ReconciliationIssue, ...] = ()  # binding without request row
    corrupt_bindings: tuple[ReconciliationIssue, ...] = ()
    unverifiable: tuple[ReconciliationIssue, ...] = ()  # dataset version not loaded

    @property
    def issues(self) -> tuple[ReconciliationIssue, ...]:
        return (
            self.orphan_requests
            + self.inconsistent_requests
            + self.orphan_bindings
            + self.corrupt_bindings
            + self.unverifiable
        )

    @property
    def consistent(self) -> bool:
        return not self.issues


@dataclass(frozen=True)
class ScanResult:
    scan_id: str
    dataset_version: str
    finding_count: int
    reconciliation: ReconciliationReport = field(default_factory=ReconciliationReport)


class DiscoveryService:
    """Bridges supported findings to canonical investigations, idempotently."""

    def __init__(
        self,
        main_conn: sqlite3.Connection,
        store: ScanStore,
        datasets: Sequence[GeneratedDataset],
        investigator_factory: Callable[[GeneratedCaseRepository], object] | None = None,
        *,
        live_transport: ModelTransport | None = None,
        live_model: str | None = None,
        catalogue: PolicyCatalogue | None = None,
        now: Callable[[], str] = _utc_now,
        run_id_factory: Callable[[], str] = lambda: uuid.uuid4().hex,
        mode: str = UNKNOWN_MODE,
        reconcile: bool = True,
    ) -> None:
        if mode == LIVE_MODE:
            # Live is never caller-composed: an arbitrary factory could drive a live
            # transport without projection + gate (review finding 1).
            if investigator_factory is not None:
                raise ValueError(
                    "live mode builds its own privacy-gated investigator; "
                    "a caller-supplied investigator_factory is refused"
                )
            if live_transport is None:
                raise ValueError("live mode requires a live_transport")
            investigator_factory = _gated_live_factory(live_transport, live_model)
        else:
            if live_transport is not None or live_model is not None:
                raise ValueError("live_transport/live_model are only valid in live mode")
            if investigator_factory is None:
                raise ValueError("an investigator_factory is required outside live mode")
        # The main runtime DB must be a verified v1.1 database (never migrated).
        verify_schema(main_conn)
        self._conn = main_conn
        self._store = store
        self._investigator_factory = investigator_factory
        self._catalogue = catalogue or default_catalogue()
        self._now = now
        self._run_id_factory = run_id_factory
        self._mode = mode
        self._snapshots: dict[str, DatasetSnapshot] = {}
        for dataset in datasets:
            snapshot = DatasetSnapshot(dataset)  # recomputes identity; fails closed
            store.register_dataset(dataset)  # immutable registry; conflict fails closed
            registered = store.get_dataset_content_hash(snapshot.dataset_version)
            if registered != snapshot.content_hash:  # pragma: no cover - register checks
                raise DatasetConflictError("registered dataset hash does not match")
            self._snapshots[snapshot.dataset_version] = snapshot
        self.last_reconciliation: ReconciliationReport | None = None
        if reconcile:
            self.last_reconciliation = self.reconcile()

    @property
    def store(self) -> ScanStore:
        return self._store

    @property
    def dataset_versions(self) -> tuple[str, ...]:
        return tuple(sorted(self._snapshots))

    # -- scanning (per-scan reconciliation) -------------------------------- #

    def scan(self, dataset_version: str, *, detected_at: str | None = None) -> ScanResult:
        """Run the deterministic slice detector, persist the scan, then reconcile."""
        snapshot = self._snapshot(dataset_version)
        findings = detectors.scan(
            snapshot.dataset, catalogue=self._catalogue, detected_at=detected_at
        )
        scan_id = self._store.record_scan(
            snapshot.dataset,
            findings,
            detector_id=detectors.DETECTOR_ID,
            detector_version=detectors.DETECTOR_VERSION,
        )
        report = self.reconcile()
        self.last_reconciliation = report
        return ScanResult(
            scan_id=scan_id,
            dataset_version=dataset_version,
            finding_count=len(findings),
            reconciliation=report,
        )

    # -- case creation ----------------------------------------------------- #

    def create_case(self, finding_id: str) -> DiscoveryCase:
        """Create (or idempotently reopen) the one case for a supported finding.

        Fails closed — writing nothing — for an unknown finding, an unloaded dataset,
        a lead, a finding whose identity does not recompute, or an existing binding
        that disagrees. Otherwise: request row first, binding second.
        """
        case = self._bridge(finding_id)
        existing = self._store.get_binding_for_finding(finding_id) or self._store.get_binding(
            case.request_id
        )
        if existing is not None:
            if existing != case.binding:
                raise CorruptBindingError(
                    f"existing binding for finding {finding_id!r} disagrees with its "
                    "recomputed identity; refusing to rebind"
                )
            # A binding whose request row vanished is a cross-DB orphan: never
            # re-create (and so silently reset) the case behind it — fail closed.
            self._verify_main_row(case)
        creation = self._service(case).create_case(
            case.request_id, expected_snapshot_version=case.binding.snapshot_version
        )
        binding_created = self._store.record_binding(case.binding)
        return DiscoveryCase(
            request_id=creation.request_id,
            finding_id=finding_id,
            request_created=creation.created,
            binding_created=binding_created,
        )

    def _bridge(self, finding_id: str) -> BridgedCase:
        finding = self._store.get_finding(finding_id)
        if finding is None or finding.finding_id != finding_id:
            raise UnknownFindingError(f"finding {finding_id!r} is not in the discovery store")
        snapshot = self._snapshot(finding.dataset_version)
        return bridge_finding(snapshot, finding, catalogue=self._catalogue)

    def _snapshot(self, dataset_version: str) -> DatasetSnapshot:
        snapshot = self._snapshots.get(dataset_version)
        if snapshot is None:
            raise DatasetUnavailableError(f"dataset version {dataset_version!r} is not loaded")
        return snapshot

    def _service(self, case: BridgedCase) -> InvestigationService:
        return InvestigationService(
            self._conn,
            case.repository,
            self._investigator_factory(case.repository),
            now=self._now,
            run_id_factory=self._run_id_factory,
            seed=False,
            recover=False,
            mode=self._mode,
        )

    # -- routing (CaseRouter resolver) -------------------------------------- #

    def service_for(self, request_id: str) -> InvestigationService:
        """The service bound to a generated case's authoritative snapshot.

        Re-verified on **every** call (nothing cached): the binding must exist, must
        equal the identity recomputed from its finding and the loaded dataset, and the
        main-DB row must exist with matching immutable fields.
        """
        if not request_id.startswith(GENERATED_REQUEST_PREFIX):
            raise UnroutableCaseError(f"{request_id!r} is not a generated case id")
        binding = self._store.get_binding(request_id)
        if binding is None:
            raise UnroutableCaseError(
                f"generated case {request_id!r} has no binding; reconciliation repairs it "
                "only if it is a recoverable partial write, otherwise it is an invalid orphan"
            )
        case = self._verify_binding(binding)
        self._verify_main_row(case)
        return self._service(case)

    def _verify_binding(self, binding: CaseBinding) -> BridgedCase:
        """Recompute the case from the binding's finding; any mismatch is corrupt."""
        finding = self._store.get_finding(binding.finding_id)
        if finding is None:
            raise CorruptBindingError(f"binding {binding.request_id!r} names an unknown finding")
        if (
            finding.dataset_version != binding.dataset_version
            or finding.fingerprint != binding.fingerprint
        ):
            raise CorruptBindingError(
                f"binding {binding.request_id!r} disagrees with its finding's identity"
            )
        snapshot = self._snapshot(binding.dataset_version)  # DatasetUnavailableError
        try:
            case = bridge_finding(snapshot, finding, catalogue=self._catalogue)
        except BridgeError as exc:
            raise CorruptBindingError(
                f"binding {binding.request_id!r} names a finding that is not a provable case"
            ) from exc
        if case.binding != binding:
            raise CorruptBindingError(
                f"binding {binding.request_id!r} is inconsistent with the recomputed "
                "request id / dataset / fingerprint / snapshot"
            )
        return case

    def _verify_main_row(self, case: BridgedCase) -> None:
        row = get_request_row(self._conn, case.request_id)
        if row is None:
            raise UnroutableCaseError(
                f"binding {case.request_id!r} has no request row (cross-DB orphan)"
            )
        request = case.request
        if (
            row["workflow"] != request.workflow.value
            or row["subject"] != request.subject
            or row["department"] != request.department
        ):
            raise CorruptBindingError(
                f"request row {case.request_id!r} does not match its generated definition"
            )

    # -- reconciliation ---------------------------------------------------- #

    def reconcile(self) -> ReconciliationReport:
        """Classify every binding and every generated request row; repair only a
        recoverable partial write. Never deletes, rebinds or fabricates a case."""
        verified: list[str] = []
        repaired: list[str] = []
        issues: dict[ReconciliationClass, list[ReconciliationIssue]] = {
            kind: [] for kind in ReconciliationClass
        }

        def surface(request_id: str, kind: ReconciliationClass, reason: str) -> None:
            issues[kind].append(ReconciliationIssue(request_id, kind, reason))

        bindings = self._store.list_bindings()
        bound_ids = {b.request_id for b in bindings}
        for binding in bindings:
            # Row existence first (review finding 2): a binding whose request row is
            # missing is confirmed cross-DB corruption whatever datasets are loaded, so
            # it is never hidden behind a temporary "dataset not loaded" condition.
            if get_request_row(self._conn, binding.request_id) is None:
                surface(
                    binding.request_id,
                    ReconciliationClass.ORPHAN_BINDING,
                    f"binding {binding.request_id!r} has no request row (cross-DB orphan)",
                )
                continue
            try:
                case = self._verify_binding(binding)
                self._verify_main_row(case)
            except DatasetUnavailableError as exc:
                surface(binding.request_id, ReconciliationClass.UNVERIFIABLE, str(exc))
            except UnroutableCaseError as exc:
                surface(binding.request_id, ReconciliationClass.ORPHAN_BINDING, str(exc))
            except CorruptBindingError as exc:
                surface(binding.request_id, ReconciliationClass.CORRUPT_BINDING, str(exc))
            else:
                verified.append(binding.request_id)

        unbound = [
            row["request_id"]
            for row in self._conn.execute(
                "SELECT request_id FROM requests WHERE request_id GLOB ? ORDER BY request_id",
                (f"{GENERATED_REQUEST_PREFIX}*",),
            ).fetchall()
            if row["request_id"] not in bound_ids
        ]
        if unbound:
            candidates = self._candidate_findings()
            for request_id in unbound:
                kind, reason = self._classify_unbound(request_id, candidates)
                if kind is ReconciliationClass.RECOVERABLE_PARTIAL_WRITE:
                    repaired.append(request_id)
                else:
                    surface(request_id, kind, reason)

        return ReconciliationReport(
            verified=tuple(verified),
            repaired=tuple(repaired),
            orphan_requests=tuple(issues[ReconciliationClass.ORPHAN_REQUEST]),
            inconsistent_requests=tuple(issues[ReconciliationClass.INCONSISTENT_REQUEST]),
            orphan_bindings=tuple(issues[ReconciliationClass.ORPHAN_BINDING]),
            corrupt_bindings=tuple(issues[ReconciliationClass.CORRUPT_BINDING]),
            unverifiable=tuple(issues[ReconciliationClass.UNVERIFIABLE]),
        )

    def _candidate_findings(self) -> dict[str, str]:
        """request_id -> finding_id for every stored supported finding.

        Ids are recomputed deterministically from each finding's fingerprint and its
        dataset's **registered** content hash (no lookup table is trusted), across all
        registered datasets — so a row from an unloaded dataset is reported as
        unverifiable rather than misreported as an orphan.
        """
        candidates: dict[str, str] = {}
        hashes: dict[str, str | None] = {}
        for finding in self._store.list_findings(supported=True):
            version = finding.dataset_version
            if version not in hashes:
                hashes[version] = self._store.get_dataset_content_hash(version)
            dataset_sha256 = hashes[version]
            if dataset_sha256 is None:  # pragma: no cover - FK guarantees registration
                continue
            try:
                request_id = derive_request_id(
                    domain=finding.domain,
                    dataset_sha256=dataset_sha256,
                    finding_fingerprint=finding.fingerprint,
                )
            except BridgeError:
                continue
            candidates[request_id] = finding.finding_id
        return candidates

    def _classify_unbound(
        self, request_id: str, candidates: dict[str, str]
    ) -> tuple[ReconciliationClass, str]:
        """Classify an unbound generated row; write the binding only for a
        recoverable partial write (every condition in the module docstring)."""
        finding_id = candidates.get(request_id)
        if finding_id is None:
            return (
                ReconciliationClass.ORPHAN_REQUEST,
                "generated request row has no binding and no stored finding recomputes to it",
            )
        try:
            case = self._bridge(finding_id)
        except DatasetUnavailableError as exc:
            return ReconciliationClass.UNVERIFIABLE, str(exc)
        except (DiscoveryServiceError, BridgeError) as exc:
            return (
                ReconciliationClass.INCONSISTENT_REQUEST,
                f"finding {finding_id!r} no longer proves a case: {exc}",
            )
        if case.request_id != request_id:  # pragma: no cover - candidates guarantee it
            return ReconciliationClass.INCONSISTENT_REQUEST, "recomputed request id differs"
        if self._store.get_binding_for_finding(finding_id) is not None:
            return (
                ReconciliationClass.INCONSISTENT_REQUEST,
                f"finding {finding_id!r} is already bound to a different request",
            )
        try:
            self._verify_main_row(case)
        except DiscoveryServiceError as exc:
            return ReconciliationClass.INCONSISTENT_REQUEST, str(exc)
        self._store.record_binding(case.binding)
        return ReconciliationClass.RECOVERABLE_PARTIAL_WRITE, "missing binding written"


__all__ = [
    "CaseCreation",
    "CorruptBindingError",
    "DatasetUnavailableError",
    "DiscoveryCase",
    "DiscoveryService",
    "DiscoveryServiceError",
    "ReconciliationClass",
    "ReconciliationIssue",
    "ReconciliationReport",
    "ScanResult",
    "UnknownFindingError",
    "UnroutableCaseError",
]
