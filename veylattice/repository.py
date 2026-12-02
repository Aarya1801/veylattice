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
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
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


class IncompatibleDatabaseError(RepositoryError):
    """Raised when an existing database's schema is not compatible with this app.

    The schema is created with ``CREATE TABLE IF NOT EXISTS``, so an existing
    database file with an older or foreign layout is *not* silently migrated or
    rewritten. Rather than risk corrupting or deleting stored data, the app fails
    safely with this error so the operator can resolve the mismatch deliberately.
    """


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
    """Open (creating parent directories for file databases), ensure schema, and
    verify compatibility.

    Opening an existing database whose schema does not provide the required
    tables and columns raises :class:`IncompatibleDatabaseError` instead of
    silently operating on (or overwriting) it. Nothing stored is ever deleted.
    """
    path = Path(db_path)
    if path.parent and str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    initialise_schema(conn)
    try:
        verify_schema(conn)
    except IncompatibleDatabaseError:
        conn.close()
        raise
    return conn


def seed_requests(conn: sqlite3.Connection, requests: Iterable[BusinessRequest]) -> int:
    """Insert request rows idempotently. Returns the number of rows inserted.

    ``INSERT OR IGNORE`` never overwrites an existing row, so re-seeding a
    database that already holds progressed request state preserves that state
    (persistence across reopening).
    """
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


# --------------------------------------------------------------------------- #
# Phase 4: state persistence foundations
#
# These are deliberately *dumb* persistence primitives: they execute SQL against
# a supplied connection and never decide business policy. The legal state machine,
# re-verification, atomicity boundaries and idempotency rules live in the service
# and approvals layers, which compose these helpers inside a single transaction.
# --------------------------------------------------------------------------- #

# Investigation row statuses (the ``investigations.status`` column vocabulary).
INVESTIGATION_RUNNING = "running"
INVESTIGATION_SUCCEEDED = "succeeded"
INVESTIGATION_FAILED = "failed"
INVESTIGATION_ABANDONED = "abandoned"

# The columns each table must provide for this application to operate safely.
_EXPECTED_COLUMNS: dict[str, frozenset[str]] = {
    "requests": frozenset(
        {"request_id", "workflow", "subject", "department", "state", "created_at"}
    ),
    "investigations": frozenset(
        {
            "run_id",
            "request_id",
            "status",
            "started_at",
            "finished_at",
            "fixture_version",
            "policy_version",
            "receipt_json",
        }
    ),
    "audit_events": frozenset({"id", "run_id", "request_id", "event_type", "detail", "created_at"}),
    "decisions": frozenset({"id", "run_id", "request_id", "decision", "outcome", "decided_at"}),
    "simulated_actions": frozenset(
        {"id", "decision_id", "run_id", "action_type", "payload", "created_at"}
    ),
}


def verify_schema(conn: sqlite3.Connection) -> None:
    """Fail safely unless the connected database matches the expected schema.

    Checks every required table and column is present and that the database has
    no foreign-key violations. Extra columns are tolerated (a forward-compatible
    superset), but a missing table or column means the database was created by a
    different or older layout; we raise rather than silently operate on it.
    """
    for table, expected in _EXPECTED_COLUMNS.items():
        # Table names come from this module's constants, never user input.
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        if not rows:
            raise IncompatibleDatabaseError(f"required table {table!r} is missing")
        present = {row["name"] for row in rows}
        missing = expected - present
        if missing:
            raise IncompatibleDatabaseError(
                f"table {table!r} is missing required column(s): {', '.join(sorted(missing))}"
            )
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise IncompatibleDatabaseError(
            f"existing database has {len(violations)} foreign-key violation(s)"
        )


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a block atomically: commit on success, roll back on any exception.

    The write statements inside the block run in one SQLite transaction, so a
    decision + simulated action + audit events + state change either all persist
    or none do. Locking is deferred (SQLite serialises writers and raises on a
    conflicting concurrent writer); duplicate-write safety does not rely on lock
    ordering — it is enforced by the UNIQUE constraints and explicit state checks.
    """
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def get_request_row(conn: sqlite3.Connection, request_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()


def set_request_state(conn: sqlite3.Connection, request_id: str, state: str) -> None:
    cursor = conn.execute("UPDATE requests SET state = ? WHERE request_id = ?", (state, request_id))
    if cursor.rowcount == 0:
        raise UnknownRequestError(request_id)


def insert_investigation(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    request_id: str,
    status: str,
    started_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO investigations (run_id, request_id, status, started_at)
        VALUES (?, ?, ?, ?)
        """,
        (run_id, request_id, status, started_at),
    )


def finish_investigation(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    status: str,
    finished_at: str,
    fixture_version: str | None = None,
    policy_version: str | None = None,
    receipt_json: str | None = None,
) -> None:
    cursor = conn.execute(
        """
        UPDATE investigations
           SET status = ?, finished_at = ?, fixture_version = ?,
               policy_version = ?, receipt_json = ?
         WHERE run_id = ?
        """,
        (status, finished_at, fixture_version, policy_version, receipt_json, run_id),
    )
    if cursor.rowcount == 0:
        raise RepositoryError(f"unknown investigation run {run_id!r}")


def get_investigation(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM investigations WHERE run_id = ?", (run_id,)).fetchone()


def running_investigations(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every investigation still marked running (used for restart recovery and
    the one-investigation-at-a-time guard)."""
    return conn.execute(
        "SELECT * FROM investigations WHERE status = ?", (INVESTIGATION_RUNNING,)
    ).fetchall()


def current_run(conn: sqlite3.Connection, request_id: str) -> sqlite3.Row | None:
    """The latest successfully completed investigation for a request.

    When a request is ``AWAITING_REVIEW`` this is the single run whose receipt is
    pending a human decision. Ordered by insertion (``id``) so a later retry's
    successful run supersedes an earlier one.
    """
    return conn.execute(
        """
        SELECT * FROM investigations
         WHERE request_id = ? AND status = ?
         ORDER BY rowid DESC
         LIMIT 1
        """,
        (request_id, INVESTIGATION_SUCCEEDED),
    ).fetchone()
