"""Data access: immutable JSON fixtures, request-scoped reads and SQLite.

Two responsibilities live here, both deliberately free of any model/LLM logic:

* ``FixtureRepository`` loads the immutable business fixtures and exposes only
  *request-scoped* reads. A case may retrieve a record only if its identifier
  appears in that request's ``allowed_references``; anything else raises
  ``ScopeError``. Permitted-but-absent lookups return ``None`` and are recorded
  as negative retrieval evidence rather than invented.
* The SQLite helpers establish the persistence schema and foundations
  (connections with foreign keys enforced, schema creation, request seeding).
  The state machine, decisions and simulated actions are implemented in Phase 4;
  only their tables and constraints are created here.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from . import config
from .models import (
    AllowedReferences,
    BusinessRequest,
    Employee,
    EvidenceStatus,
    FinanceEvidence,
    InvoiceHistoryEntry,
    ItEvidence,
    LicenceRecord,
    ManagerApproval,
    PurchaseOrder,
    RetrievalEvidence,
    SoftwareCatalogueItem,
    Supplier,
    Workflow,
)
from .policies import PolicyCatalogue

# Record types retrievable via get_entity (single record) and get_related_records.
ENTITY_TYPES: frozenset[str] = frozenset({"supplier", "purchase_order", "employee", "software"})
RELATED_TYPES: frozenset[str] = frozenset({"invoice_history", "manager_approval", "licence"})


class RepositoryError(Exception):
    """Base class for repository errors."""


class ScopeError(RepositoryError):
    """Raised when a case attempts to access a record outside its scope."""


class UnknownRequestError(RepositoryError):
    """Raised when a request ID is not present in the fixtures."""


class DataIntegrityError(RepositoryError):
    """Raised when the fixtures are internally inconsistent (e.g. duplicate IDs)."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _unique_index(records: list, key: str, label: str) -> dict:
    """Index records by a key attribute, rejecting duplicate identifiers."""
    index: dict = {}
    for record in records:
        identifier = getattr(record, key)
        if identifier in index:
            raise DataIntegrityError(f"duplicate {label} identifier: {identifier}")
        index[identifier] = record
    return index


def authoritative_scope(request: BusinessRequest) -> AllowedReferences:
    """Derive the exact, minimal retrieval scope from trusted case inputs.

    This is the authority on what a case may retrieve — finance cases may reach
    only their own supplier and (if referenced) PO; IT cases only their own
    employee and software. No record types from the other workflow are allowed.
    """
    if request.workflow is Workflow.FINANCE:
        fi = request.finance_inputs
        assert fi is not None  # guaranteed by BusinessRequest validation
        return AllowedReferences(
            supplier=(fi.supplier_ref,),
            purchase_order=(fi.po_ref,) if fi.po_ref is not None else (),
        )
    it = request.it_inputs
    assert it is not None  # guaranteed by BusinessRequest validation
    return AllowedReferences(employee=(it.employee_ref,), software=(it.software_ref,))


class FixtureRepository:
    """Loads immutable fixtures and serves request-scoped reads."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self._dir = data_dir or config.data_dir()
        self._suppliers: dict[str, Supplier] = {}
        self._purchase_orders: dict[str, PurchaseOrder] = {}
        self._invoice_history: tuple[InvoiceHistoryEntry, ...] = ()
        self._employees: dict[str, Employee] = {}
        self._software: dict[str, SoftwareCatalogueItem] = {}
        self._approvals: tuple[ManagerApproval, ...] = ()
        self._licences: dict[str, LicenceRecord] = {}
        self._requests: dict[str, BusinessRequest] = {}
        self._fixture_version = ""
        self._catalogue: PolicyCatalogue | None = None
        self._load()

    # -- loading ----------------------------------------------------------- #

    def _load(self) -> None:
        # Read the agent-visible fixture bytes once, bind the snapshot hash to
        # exactly those bytes, then parse them. The hash never re-reads a file.
        raw_bytes: dict[str, bytes] = {
            name: (self._dir / name).read_bytes() for name in config.FIXTURE_FILES
        }
        self._fixture_version = config.content_hash(
            (name, raw_bytes[name]) for name in config.FIXTURE_FILES
        )

        finance = json.loads(raw_bytes[config.FINANCE_FILE])
        self._suppliers = _unique_index(
            [Supplier(**s) for s in finance["suppliers"]], "supplier_id", "supplier"
        )
        self._purchase_orders = _unique_index(
            [PurchaseOrder(**p) for p in finance["purchase_orders"]],
            "purchase_order_id",
            "purchase order",
        )
        self._invoice_history = tuple(InvoiceHistoryEntry(**e) for e in finance["invoice_history"])

        identity = json.loads(raw_bytes[config.IDENTITY_FILE])
        self._employees = _unique_index(
            [Employee(**e) for e in identity["employees"]], "employee_id", "employee"
        )
        self._software = _unique_index(
            [SoftwareCatalogueItem(**s) for s in identity["software_catalogue"]],
            "software_id",
            "software",
        )
        self._approvals = tuple(ManagerApproval(**a) for a in identity["manager_approvals"])
        self._licences = _unique_index(
            [LicenceRecord(**lic) for lic in identity["licences"]], "software_id", "licence"
        )

        requests = json.loads(raw_bytes[config.REQUESTS_FILE])
        self._requests = {}
        for entry in requests["requests"]:
            data = dict(entry)
            data["allowed_references"] = AllowedReferences(**data.get("allowed_references", {}))
            request = BusinessRequest(**data)
            if request.request_id in self._requests:
                raise DataIntegrityError(f"duplicate request identifier: {request.request_id}")
            self._requests[request.request_id] = request

        self._validate_request_scopes()
        # The repository is the single authoritative snapshot: fixtures and the
        # policy catalogue are loaded from the same directory.
        self._catalogue = PolicyCatalogue(self._dir)

    @property
    def fixture_version(self) -> str:
        """Content hash of the fixture snapshot actually loaded (retained)."""
        return self._fixture_version

    @property
    def catalogue(self) -> PolicyCatalogue:
        """The policy catalogue loaded from this repository's directory."""
        assert self._catalogue is not None
        return self._catalogue

    def _validate_request_scopes(self) -> None:
        """Each case's declared ``allowed_references`` must EXACTLY equal the
        minimal scope derived from its trusted case inputs — no extra IDs and no
        record types from the other workflow."""
        for request in self._requests.values():
            if request.allowed_references != authoritative_scope(request):
                raise DataIntegrityError(
                    f"{request.request_id}: declared scope does not match trusted case inputs"
                )

    # -- request access ---------------------------------------------------- #

    def list_requests(self) -> tuple[BusinessRequest, ...]:
        return tuple(self._requests.values())

    def get_request(self, request_id: str) -> BusinessRequest:
        try:
            return self._requests[request_id]
        except KeyError as exc:
            raise UnknownRequestError(request_id) from exc

    # -- scoped retrieval -------------------------------------------------- #

    def get_entity(self, request_id: str, record_type: str, record_id: str):
        """Return a single scoped record, or ``None`` if permitted but absent.

        Scope is derived from the request's trusted case inputs, NOT from the
        (potentially tampered) ``allowed_references`` field, so an inflated
        allowlist cannot widen access.
        """
        if record_type not in ENTITY_TYPES:
            raise ScopeError(f"unknown entity type: {record_type}")
        request = self.get_request(request_id)
        allowed = getattr(authoritative_scope(request), record_type)
        if record_id not in allowed:
            raise ScopeError(f"record {record_id!r} is out of scope for request {request_id!r}")
        store = {
            "supplier": self._suppliers,
            "purchase_order": self._purchase_orders,
            "employee": self._employees,
            "software": self._software,
        }[record_type]
        return store.get(record_id)

    def get_related_records(self, request_id: str, record_type: str) -> tuple:
        """Return case-scoped related records (invoice history, approvals, licence)."""
        if record_type not in RELATED_TYPES:
            raise ScopeError(f"unknown related record type: {record_type}")
        request = self.get_request(request_id)
        if record_type == "invoice_history":
            if request.finance_inputs is None:
                raise ScopeError("invoice_history is only available for finance requests")
            supplier_ref = request.finance_inputs.supplier_ref
            return tuple(e for e in self._invoice_history if e.supplier_id == supplier_ref)
        if request.it_inputs is None:
            raise ScopeError(f"{record_type} is only available for IT requests")
        if record_type == "manager_approval":
            employee_ref = request.it_inputs.employee_ref
            software_ref = request.it_inputs.software_ref
            return tuple(
                a
                for a in self._approvals
                if a.employee_id == employee_ref and a.software_id == software_ref
            )
        # licence
        software_ref = request.it_inputs.software_ref
        licence = self._licences.get(software_ref)
        return (licence,) if licence is not None else ()

    # -- full case evidence (deterministic, scoped) ------------------------ #

    def collect_case_evidence(self, request_id: str) -> FinanceEvidence | ItEvidence:
        """Perform every scoped lookup a complete investigation requires.

        Negative lookups are preserved as retrieval evidence. This is a
        deterministic data-layer convenience used by the policy tests and the
        receipt builder; it is not the agent's tool loop (Phase 3).
        """
        request = self.get_request(request_id)
        if request.workflow is Workflow.FINANCE:
            return self._collect_finance(request)
        return self._collect_it(request)

    def _collect_finance(self, request: BusinessRequest) -> FinanceEvidence:
        inputs = request.finance_inputs
        assert inputs is not None  # guaranteed by BusinessRequest validation
        retrieval: list[RetrievalEvidence] = []

        supplier = self.get_entity(request.request_id, "supplier", inputs.supplier_ref)
        retrieval.append(
            RetrievalEvidence(
                record_type="supplier",
                record_id=inputs.supplier_ref,
                status=EvidenceStatus.RETRIEVED if supplier else EvidenceStatus.ABSENT,
                source=f"{config.FINANCE_FILE}:suppliers",
                detail=None if supplier else "supplier record not found",
            )
        )

        purchase_order = None
        if inputs.po_ref is None:
            retrieval.append(
                RetrievalEvidence(
                    record_type="purchase_order",
                    record_id=None,
                    status=EvidenceStatus.NO_REFERENCE,
                    source=f"{config.FINANCE_FILE}:purchase_orders",
                    detail="no purchase order referenced in request",
                )
            )
        else:
            purchase_order = self.get_entity(request.request_id, "purchase_order", inputs.po_ref)
            retrieval.append(
                RetrievalEvidence(
                    record_type="purchase_order",
                    record_id=inputs.po_ref,
                    status=EvidenceStatus.RETRIEVED if purchase_order else EvidenceStatus.ABSENT,
                    source=f"{config.FINANCE_FILE}:purchase_orders",
                    detail=None if purchase_order else "purchase order not found",
                )
            )

        history = self.get_related_records(request.request_id, "invoice_history")
        retrieval.append(
            RetrievalEvidence(
                record_type="invoice_history",
                record_id=inputs.supplier_ref,
                status=EvidenceStatus.RETRIEVED if history else EvidenceStatus.ABSENT,
                source=f"{config.FINANCE_FILE}:invoice_history",
                detail=f"{len(history)} prior invoice(s) for supplier",
            )
        )

        return FinanceEvidence(
            supplier=supplier,
            purchase_order=purchase_order,
            invoice_history=history,
            retrieval=tuple(retrieval),
        )

    def _collect_it(self, request: BusinessRequest) -> ItEvidence:
        inputs = request.it_inputs
        assert inputs is not None  # guaranteed by BusinessRequest validation
        retrieval: list[RetrievalEvidence] = []

        employee = self.get_entity(request.request_id, "employee", inputs.employee_ref)
        retrieval.append(
            RetrievalEvidence(
                record_type="employee",
                record_id=inputs.employee_ref,
                status=EvidenceStatus.RETRIEVED if employee else EvidenceStatus.ABSENT,
                source=f"{config.IDENTITY_FILE}:employees",
                detail=None if employee else "employee record not found",
            )
        )

        software = self.get_entity(request.request_id, "software", inputs.software_ref)
        retrieval.append(
            RetrievalEvidence(
                record_type="software",
                record_id=inputs.software_ref,
                status=EvidenceStatus.RETRIEVED if software else EvidenceStatus.ABSENT,
                source=f"{config.IDENTITY_FILE}:software_catalogue",
                detail=None if software else "software record not found",
            )
        )

        approvals = self.get_related_records(request.request_id, "manager_approval")
        retrieval.append(
            RetrievalEvidence(
                record_type="manager_approval",
                record_id=f"{inputs.employee_ref}:{inputs.software_ref}",
                status=EvidenceStatus.RETRIEVED if approvals else EvidenceStatus.ABSENT,
                source=f"{config.IDENTITY_FILE}:manager_approvals",
                detail=f"{len(approvals)} approval record(s)",
            )
        )

        licences = self.get_related_records(request.request_id, "licence")
        licence = licences[0] if licences else None
        retrieval.append(
            RetrievalEvidence(
                record_type="licence",
                record_id=inputs.software_ref,
                status=EvidenceStatus.RETRIEVED if licence else EvidenceStatus.ABSENT,
                source=f"{config.IDENTITY_FILE}:licences",
                detail=None if licence else "licence record not found",
            )
        )

        return ItEvidence(
            employee=employee,
            software=software,
            approvals=approvals,
            licence=licence,
            retrieval=tuple(retrieval),
        )


# --------------------------------------------------------------------------- #
# SQLite persistence foundations
# --------------------------------------------------------------------------- #

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    request_id  TEXT PRIMARY KEY,
    workflow    TEXT NOT NULL,
    subject     TEXT NOT NULL,
    department  TEXT NOT NULL,
    state       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS investigations (
    run_id          TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL REFERENCES requests(request_id),
    status          TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    fixture_version TEXT,
    policy_version  TEXT,
    receipt_json    TEXT,
    -- Target for composite foreign keys that must align run_id with request_id.
    UNIQUE (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS audit_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT,
    request_id  TEXT NOT NULL REFERENCES requests(request_id),
    event_type  TEXT NOT NULL,
    detail      TEXT,
    created_at  TEXT NOT NULL,
    -- When a run is present it must belong to the same request (MATCH SIMPLE:
    -- run-less events, run_id NULL, remain allowed and bound to the request).
    FOREIGN KEY (run_id, request_id) REFERENCES investigations(run_id, request_id)
);

CREATE TABLE IF NOT EXISTS decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT NOT NULL UNIQUE,
    request_id  TEXT NOT NULL,
    decision    TEXT NOT NULL,
    outcome     TEXT,
    decided_at  TEXT NOT NULL,
    -- Decision's run_id and request_id must name the same investigation.
    FOREIGN KEY (run_id, request_id) REFERENCES investigations(run_id, request_id),
    -- Target for the simulated_actions composite foreign key.
    UNIQUE (id, run_id)
);

CREATE TABLE IF NOT EXISTS simulated_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL,
    run_id      TEXT NOT NULL UNIQUE,
    action_type TEXT NOT NULL,
    payload     TEXT,
    created_at  TEXT NOT NULL,
    -- Action's decision_id and run_id must name the same decision.
    FOREIGN KEY (decision_id, run_id) REFERENCES decisions(id, run_id)
);
"""


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enforced and row access."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialise_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def open_database(db_path: Path | str) -> sqlite3.Connection:
    """Open (creating parent directories for file databases) and ensure schema."""
    path = Path(db_path)
    if path.parent and str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    initialise_schema(conn)
    return conn


def seed_requests(conn: sqlite3.Connection, requests: Iterable[BusinessRequest]) -> int:
    """Insert request rows idempotently. Returns the number of rows inserted."""
    inserted = 0
    for request in requests:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO requests
                (request_id, workflow, subject, department, state, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                request.request_id,
                request.workflow.value,
                request.subject,
                request.department,
                request.state.value,
                _utc_now(),
            ),
        )
        inserted += cursor.rowcount
    conn.commit()
    return inserted
