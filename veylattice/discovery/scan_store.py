"""The versioned discovery database and the ``ScanStore`` access layer.

Discovery-only state lives in a **separate** SQLite file (default
``.runtime/veylattice_discovery.db``) with its own schema version and its own
fail-safe open/verify/reject-foreign path, mirroring — but entirely independent of —
the untouched v1.1 ``repository.open_database``. The v1.1 runtime database is never
opened, migrated or touched here (ARCHITECTURE §4.6).

Frozen tables (ARCHITECTURE §7.3): an immutable ``datasets`` registry, a ``scans``
event log, an immutable ``findings`` table (upserted by fingerprint), a
``scan_findings`` membership table and (5.5D) the unique, immutable
``generated_case_bindings`` (``finding_id <-> request_id <-> dataset_version`` plus the
snapshot version). There is deliberately **no alias table** (aliases are in-memory per
run, PRIVACY §3). Findings are immutable: a re-scan records a new ``scan_id`` and new
membership rows but never rewrites an existing finding, because a changed dataset
version yields a new fingerprint and therefore a new finding identity (finding 8).

Schema version 2 (5.5D) adds the binding table. A version-1 (5.5B) discovery database
is **rejected unmodified** rather than migrated: it cannot hold a generated case
(bindings did not exist), so its scan state is fully re-derivable from the pinned
dataset.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import generator
from .findings import Finding, compute_fingerprint, derive_finding_id
from .generator import GeneratedDataset

DISCOVERY_SCHEMA_VERSION = 2

DISCOVERY_SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    dataset_version   TEXT PRIMARY KEY,
    version_label     TEXT NOT NULL,
    generator_version TEXT NOT NULL,
    content_hash      TEXT NOT NULL,
    seed              INTEGER NOT NULL,
    reference_date    TEXT NOT NULL,
    record_counts     TEXT NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scans (
    scan_id          TEXT PRIMARY KEY,
    dataset_version  TEXT NOT NULL REFERENCES datasets(dataset_version),
    detector_id      TEXT NOT NULL,
    detector_version TEXT NOT NULL,
    started_at       TEXT NOT NULL,
    finding_count    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS findings (
    finding_id      TEXT PRIMARY KEY,
    fingerprint     TEXT NOT NULL UNIQUE,
    dataset_version TEXT NOT NULL REFERENCES datasets(dataset_version),
    detector_id     TEXT NOT NULL,
    detector_version TEXT NOT NULL,
    domain          TEXT NOT NULL,
    category        TEXT NOT NULL,
    stable_source_key TEXT NOT NULL,
    supported       INTEGER NOT NULL,
    first_scan_id   TEXT NOT NULL REFERENCES scans(scan_id),
    payload_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_findings (
    scan_id    TEXT NOT NULL REFERENCES scans(scan_id),
    finding_id TEXT NOT NULL REFERENCES findings(finding_id),
    PRIMARY KEY (scan_id, finding_id)
);

CREATE TABLE IF NOT EXISTS generated_case_bindings (
    request_id       TEXT PRIMARY KEY,
    finding_id       TEXT NOT NULL UNIQUE REFERENCES findings(finding_id),
    fingerprint      TEXT NOT NULL,
    dataset_version  TEXT NOT NULL REFERENCES datasets(dataset_version),
    snapshot_version TEXT NOT NULL,
    workflow         TEXT NOT NULL,
    created_at       TEXT NOT NULL
);
"""

_OUR_TABLES: frozenset[str] = frozenset(
    {"datasets", "scans", "findings", "scan_findings", "generated_case_bindings"}
)


class DiscoveryStoreError(Exception):
    """Base error for the discovery store."""


class IncompatibleDiscoveryDatabaseError(DiscoveryStoreError):
    """Raised when an existing file is not a compatible discovery database.

    As in the v1.1 ``open_database``, a foreign or structurally incompatible
    database is **rejected before any write** and is never migrated, reset or
    deleted, so its bytes are preserved exactly.
    """


class DatasetConflictError(DiscoveryStoreError):
    """Raised when a dataset_version is re-registered with a different content hash.

    A dataset version is immutable: the same version must always describe the same
    bytes. A mismatch is an integrity error, never a silent overwrite.
    """


class BindingConflictError(DiscoveryStoreError):
    """Raised when a generated-case binding conflicts with an existing one.

    A binding is immutable. Recording one whose ``request_id`` or ``finding_id``
    already exists with **any** different immutable field is a collision / corrupt
    binding: it is never overwritten, rebound or silently accepted (ARCHITECTURE
    §4.4/§4.6, finding 7).
    """


@dataclass(frozen=True)
class CaseBinding:
    """The durable generated-case binding (routing authority, ARCHITECTURE §4.6).

    ``request_id`` (the main-DB ``requests`` primary key) <-> ``finding_id`` <->
    ``dataset_version``, plus the finding ``fingerprint``, the generated
    ``snapshot_version`` (the receipt's ``fixture_version``) and the ``workflow``.
    """

    request_id: str
    finding_id: str
    fingerprint: str
    dataset_version: str
    snapshot_version: str
    workflow: str


_BINDING_FIELDS: tuple[str, ...] = (
    "request_id",
    "finding_id",
    "fingerprint",
    "dataset_version",
    "snapshot_version",
    "workflow",
)


def _binding_from_row(row: sqlite3.Row) -> CaseBinding:
    return CaseBinding(**{name: row[name] for name in _BINDING_FIELDS})


class FindingIntegrityError(DiscoveryStoreError):
    """Raised when a finding's identity or bindings are inconsistent.

    Covers a fingerprint/finding_id that does not recompute from the finding's own
    fields, a finding whose dataset/detector binding does not equal the scan, a
    duplicate finding in one scan input, and a persistence conflict whose existing
    row disagrees on any immutable field (a collision). The store never silently
    accepts any of these.
    """


# Structural schema contract (review finding 3): required column -> (declared type,
# required NOT NULL), the primary-key column set, required UNIQUE column-sets, and
# required foreign-key (from-cols, parent, to-cols) definitions. Extra columns are
# tolerated; anything required but absent or mismatched is incompatible.
@dataclass(frozen=True)
class _TableSpec:
    columns: dict[str, tuple[str, bool]]
    pk: frozenset[str]
    unique: frozenset[frozenset[str]]
    foreign_keys: frozenset[tuple[tuple[str, ...], str, tuple[str, ...]]]


_SCHEMA_SPEC: dict[str, _TableSpec] = {
    "datasets": _TableSpec(
        columns={
            "dataset_version": ("TEXT", True),
            "version_label": ("TEXT", True),
            "generator_version": ("TEXT", True),
            "content_hash": ("TEXT", True),
            "seed": ("INTEGER", True),
            "reference_date": ("TEXT", True),
            "record_counts": ("TEXT", True),
            "created_at": ("TEXT", True),
        },
        pk=frozenset({"dataset_version"}),
        unique=frozenset(),
        foreign_keys=frozenset(),
    ),
    "scans": _TableSpec(
        columns={
            "scan_id": ("TEXT", True),
            "dataset_version": ("TEXT", True),
            "detector_id": ("TEXT", True),
            "detector_version": ("TEXT", True),
            "started_at": ("TEXT", True),
            "finding_count": ("INTEGER", True),
        },
        pk=frozenset({"scan_id"}),
        unique=frozenset(),
        foreign_keys=frozenset({(("dataset_version",), "datasets", ("dataset_version",))}),
    ),
    "findings": _TableSpec(
        columns={
            "finding_id": ("TEXT", True),
            "fingerprint": ("TEXT", True),
            "dataset_version": ("TEXT", True),
            "detector_id": ("TEXT", True),
            "detector_version": ("TEXT", True),
            "domain": ("TEXT", True),
            "category": ("TEXT", True),
            "stable_source_key": ("TEXT", True),
            "supported": ("INTEGER", True),
            "first_scan_id": ("TEXT", True),
            "payload_json": ("TEXT", True),
            "created_at": ("TEXT", True),
        },
        pk=frozenset({"finding_id"}),
        unique=frozenset({frozenset({"fingerprint"})}),
        foreign_keys=frozenset(
            {
                (("dataset_version",), "datasets", ("dataset_version",)),
                (("first_scan_id",), "scans", ("scan_id",)),
            }
        ),
    ),
    "scan_findings": _TableSpec(
        columns={
            "scan_id": ("TEXT", True),
            "finding_id": ("TEXT", True),
        },
        pk=frozenset({"scan_id", "finding_id"}),
        unique=frozenset(),
        foreign_keys=frozenset(
            {
                (("scan_id",), "scans", ("scan_id",)),
                (("finding_id",), "findings", ("finding_id",)),
            }
        ),
    ),
    "generated_case_bindings": _TableSpec(
        columns={
            "request_id": ("TEXT", True),
            "finding_id": ("TEXT", True),
            "fingerprint": ("TEXT", True),
            "dataset_version": ("TEXT", True),
            "snapshot_version": ("TEXT", True),
            "workflow": ("TEXT", True),
            "created_at": ("TEXT", True),
        },
        pk=frozenset({"request_id"}),
        unique=frozenset({frozenset({"finding_id"})}),
        foreign_keys=frozenset(
            {
                (("finding_id",), "findings", ("finding_id",)),
                (("dataset_version",), "datasets", ("dataset_version",)),
            }
        ),
    ),
}


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def connect(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialise_discovery_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DISCOVERY_SCHEMA)
    conn.execute(f"PRAGMA user_version = {DISCOVERY_SCHEMA_VERSION}")
    conn.commit()


def _has_our_tables(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
        "('datasets','scans','findings','scan_findings','generated_case_bindings')"
    ).fetchall()
    return len(rows) > 0


def _is_empty(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"
    ).fetchone()
    return row[0] == 0


def _actual_unique_sets(conn: sqlite3.Connection, table: str) -> set[frozenset[str]]:
    """Explicit UNIQUE column-sets declared on a table."""
    sets: set[frozenset[str]] = set()
    for index in conn.execute(f"PRAGMA index_list({table})").fetchall():
        if index["unique"] and index["origin"] == "u":
            cols = {
                info["name"]
                for info in conn.execute(f"PRAGMA index_info({index['name']})").fetchall()
            }
            sets.add(frozenset(cols))
    return sets


def _actual_foreign_keys(
    conn: sqlite3.Connection, table: str
) -> set[tuple[tuple[str, ...], str, tuple[str, ...]]]:
    """Foreign-key definitions on a table as (from-columns, parent, to-columns)."""
    grouped: dict[int, list] = {}
    for row in conn.execute(f"PRAGMA foreign_key_list({table})").fetchall():
        grouped.setdefault(row["id"], []).append(row)
    result: set[tuple[tuple[str, ...], str, tuple[str, ...]]] = set()
    for rows in grouped.values():
        rows.sort(key=lambda r: r["seq"])
        from_cols = tuple(r["from"] for r in rows)
        to_cols = tuple(r["to"] for r in rows)
        result.add((from_cols, rows[0]["table"], to_cols))
    return result


def verify_discovery_schema(conn: sqlite3.Connection) -> None:
    """Fail safely unless the connected database matches the discovery schema.

    Verifies, without modifying anything (review finding 3): the stamped
    ``user_version``; every required table; every required column with its declared
    type and NOT NULL; the primary key, required UNIQUE constraints and required
    foreign-key definitions; and that there are no outstanding foreign-key
    violations. Extra columns/constraints are tolerated. Any required element missing
    or mismatched raises :class:`IncompatibleDiscoveryDatabaseError`.
    """
    user_version = conn.execute("PRAGMA user_version").fetchone()[0]
    if user_version != DISCOVERY_SCHEMA_VERSION:
        raise IncompatibleDiscoveryDatabaseError(
            f"discovery database schema version {user_version} is not supported "
            f"(expected {DISCOVERY_SCHEMA_VERSION})"
        )

    for table, spec in _SCHEMA_SPEC.items():
        info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        if not info:
            raise IncompatibleDiscoveryDatabaseError(f"required table {table!r} is missing")
        by_name = {row["name"]: row for row in info}
        actual_pk = frozenset(name for name, row in by_name.items() if row["pk"])

        for column, (expected_type, must_not_null) in spec.columns.items():
            if column not in by_name:
                raise IncompatibleDiscoveryDatabaseError(
                    f"table {table!r} is missing column {column!r}"
                )
            actual_type = (by_name[column]["type"] or "").upper()
            if actual_type != expected_type:
                raise IncompatibleDiscoveryDatabaseError(
                    f"table {table!r} column {column!r} type {actual_type!r} != "
                    f"expected {expected_type!r}"
                )
            # A PK column's non-nullness is enforced by the PK itself; SQLite may
            # report notnull=0 for a single-column TEXT PRIMARY KEY, so accept either.
            if must_not_null and not by_name[column]["notnull"] and column not in actual_pk:
                raise IncompatibleDiscoveryDatabaseError(
                    f"table {table!r} column {column!r} must be NOT NULL"
                )

        if actual_pk != spec.pk:
            raise IncompatibleDiscoveryDatabaseError(
                f"table {table!r} primary key {sorted(actual_pk)} != expected {sorted(spec.pk)}"
            )

        missing_unique = spec.unique - _actual_unique_sets(conn, table)
        if missing_unique:
            raise IncompatibleDiscoveryDatabaseError(
                f"table {table!r} is missing required UNIQUE constraint(s): "
                f"{[sorted(u) for u in missing_unique]}"
            )

        missing_fks = spec.foreign_keys - _actual_foreign_keys(conn, table)
        if missing_fks:
            raise IncompatibleDiscoveryDatabaseError(
                f"table {table!r} is missing required foreign key(s): {sorted(missing_fks)}"
            )

    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise IncompatibleDiscoveryDatabaseError(
            f"discovery database has {len(violations)} foreign-key violation(s)"
        )


def open_discovery_database(db_path: Path | str) -> sqlite3.Connection:
    """Open the discovery database, verifying an existing one before writing.

    Only a genuinely empty database (including a fresh ``:memory:``) is initialised
    and stamped. An existing discovery database is verified before any write; a
    foreign database (unrelated schema objects, none of ours) is rejected without a
    write. The v1.1 runtime database is never involved.
    """
    path = Path(db_path)
    if str(path) != ":memory:" and path.parent:
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        if _has_our_tables(conn) or user_version != 0:
            verify_discovery_schema(conn)
        elif _is_empty(conn):
            initialise_discovery_schema(conn)
        else:
            raise IncompatibleDiscoveryDatabaseError(
                "database contains unrelated schema objects and is not a Veylattice "
                "discovery database; refusing to initialise over it"
            )
    except IncompatibleDiscoveryDatabaseError:
        conn.close()
        raise
    return conn


class ScanStore:
    """Versioned access layer over the discovery database.

    The store owns dataset registration, scan recording and finding persistence. It
    never opens or writes the v1.1 runtime database. Findings are upserted by
    fingerprint and are immutable once written.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @classmethod
    def open(cls, db_path: Path | str) -> ScanStore:
        return cls(open_discovery_database(db_path))

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    def close(self) -> None:
        self._conn.close()

    # -- datasets ---------------------------------------------------------- #

    def register_dataset(self, dataset: GeneratedDataset) -> None:
        """Register a dataset version idempotently against its *recomputed* identity.

        The store never trusts the dataset object's claimed ``content_hash``/
        ``dataset_version`` (review finding 2): it re-derives them from the actual
        records. If the object's claimed identity does not match what its own records
        hash to, registration is rejected. On re-registration it compares **all**
        immutable registry metadata (content hash, version label, generator version,
        seed, reference date, record counts); any difference is a conflict.
        """
        content_hash, dataset_version = generator.recompute_identity(dataset)
        if dataset.content_hash != content_hash or dataset.dataset_version != dataset_version:
            raise DatasetConflictError(
                f"dataset {dataset.dataset_version!r} claims a content hash/version that does "
                "not match its own records"
            )
        record_counts = json.dumps(dataset.record_counts, sort_keys=True)

        existing = self._conn.execute(
            "SELECT * FROM datasets WHERE dataset_version = ?",
            (dataset_version,),
        ).fetchone()
        if existing is not None:
            immutable = {
                "content_hash": content_hash,
                "version_label": dataset.version,
                "generator_version": dataset.generator_version,
                "seed": dataset.seed,
                "reference_date": dataset.reference_date,
                "record_counts": record_counts,
            }
            for column, expected in immutable.items():
                if existing[column] != expected:
                    raise DatasetConflictError(
                        f"dataset_version {dataset_version!r} already registered with a different "
                        f"{column}"
                    )
            return
        self._conn.execute(
            """
            INSERT INTO datasets
                (dataset_version, version_label, generator_version, content_hash,
                 seed, reference_date, record_counts, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                dataset_version,
                dataset.version,
                dataset.generator_version,
                content_hash,
                dataset.seed,
                dataset.reference_date,
                record_counts,
                _utc_now(),
            ),
        )
        self._conn.commit()

    # -- scans + findings -------------------------------------------------- #

    def record_scan(
        self,
        dataset: GeneratedDataset,
        findings: Sequence[Finding],
        *,
        detector_id: str,
        detector_version: str,
        scan_id: str | None = None,
    ) -> str:
        """Record a scan and persist its findings atomically, with full enforcement.

        Before any write (review finding 1): the dataset is registered against its
        recomputed identity; every finding's fingerprint and ``finding_id`` are
        recomputed and must equal what the finding carries; every finding's
        dataset/detector binding must equal this scan's; and duplicate findings in
        one input are rejected. On a persistence conflict the existing row's immutable
        fields are compared explicitly (never ``INSERT OR IGNORE``): an exact match is
        idempotent, any disagreement is a collision/integrity error.
        """
        self.register_dataset(dataset)
        validated = [
            self._validate_finding(
                finding,
                dataset=dataset,
                detector_id=detector_id,
                detector_version=detector_version,
            )
            for finding in findings
        ]
        self._reject_duplicate_inputs(validated)

        sid = scan_id or uuid.uuid4().hex
        now = _utc_now()
        try:
            self._conn.execute(
                """
                INSERT INTO scans
                    (scan_id, dataset_version, detector_id, detector_version,
                     started_at, finding_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (sid, dataset.dataset_version, detector_id, detector_version, now, len(validated)),
            )
            for finding in validated:
                self._persist_finding(finding, scan_id=sid, now=now)
                self._conn.execute(
                    "INSERT INTO scan_findings (scan_id, finding_id) VALUES (?, ?)",
                    (sid, finding.finding_id),
                )
            self._conn.commit()
        except BaseException:
            self._conn.rollback()
            raise
        return sid

    def _validate_finding(
        self,
        finding: Finding,
        *,
        dataset: GeneratedDataset,
        detector_id: str,
        detector_version: str,
    ) -> Finding:
        """Recompute identity and enforce scan bindings for one input finding."""
        expected_fingerprint = compute_fingerprint(
            dataset_version=finding.dataset_version,
            detector_id=finding.detector_id,
            detector_version=finding.detector_version,
            domain=finding.domain,
            category=finding.category,
            stable_source_key=finding.stable_source_key,
            evidence_identities=finding.evidence_refs,
        )
        if finding.fingerprint != expected_fingerprint:
            raise FindingIntegrityError(
                f"finding {finding.finding_id!r} fingerprint does not recompute from its fields"
            )
        if finding.finding_id != derive_finding_id(expected_fingerprint):
            raise FindingIntegrityError(
                f"finding {finding.finding_id!r} id does not derive from its fingerprint"
            )
        if finding.dataset_version != dataset.dataset_version:
            raise FindingIntegrityError(
                f"finding {finding.finding_id!r} dataset_version {finding.dataset_version!r} "
                f"does not match the scan's {dataset.dataset_version!r}"
            )
        if finding.detector_id != detector_id or finding.detector_version != detector_version:
            raise FindingIntegrityError(
                f"finding {finding.finding_id!r} detector binding "
                f"{finding.detector_id}/{finding.detector_version} does not match the scan's "
                f"{detector_id}/{detector_version}"
            )
        return finding

    @staticmethod
    def _reject_duplicate_inputs(findings: Sequence[Finding]) -> None:
        seen_ids: set[str] = set()
        seen_fps: set[str] = set()
        for finding in findings:
            if finding.finding_id in seen_ids or finding.fingerprint in seen_fps:
                raise FindingIntegrityError(
                    f"duplicate finding {finding.finding_id!r} in one scan input"
                )
            seen_ids.add(finding.finding_id)
            seen_fps.add(finding.fingerprint)

    def _persist_finding(self, finding: Finding, *, scan_id: str, now: str) -> None:
        """Insert a finding, or verify exact immutable-field equality on conflict."""
        existing = self._conn.execute(
            "SELECT * FROM findings WHERE finding_id = ? OR fingerprint = ?",
            (finding.finding_id, finding.fingerprint),
        ).fetchone()
        if existing is not None:
            # Both keys must point at the same row, and every immutable field must
            # match exactly; otherwise it is a collision / integrity error.
            mismatches = (
                existing["finding_id"] != finding.finding_id
                or existing["fingerprint"] != finding.fingerprint
                or existing["dataset_version"] != finding.dataset_version
                or existing["detector_id"] != finding.detector_id
                or existing["detector_version"] != finding.detector_version
                or existing["domain"] != finding.domain
                or existing["category"] != finding.category
                or existing["stable_source_key"] != finding.stable_source_key
                or existing["supported"] != int(finding.supported)
            )
            if mismatches:
                raise FindingIntegrityError(
                    f"finding {finding.finding_id!r} conflicts with an existing row on an "
                    "immutable field (collision)"
                )
            return  # idempotent: identical finding already stored; membership is added above
        stamped = finding.model_copy(update={"scan_id": scan_id})
        self._conn.execute(
            """
            INSERT INTO findings
                (finding_id, fingerprint, dataset_version, detector_id,
                 detector_version, domain, category, stable_source_key,
                 supported, first_scan_id, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                finding.finding_id,
                finding.fingerprint,
                finding.dataset_version,
                finding.detector_id,
                finding.detector_version,
                finding.domain,
                finding.category,
                finding.stable_source_key,
                int(finding.supported),
                scan_id,
                stamped.model_dump_json(),
                now,
            ),
        )

    # -- reads ------------------------------------------------------------- #

    def get_finding(self, finding_id: str) -> Finding | None:
        row = self._conn.execute(
            "SELECT payload_json FROM findings WHERE finding_id = ?", (finding_id,)
        ).fetchone()
        if row is None:
            return None
        return Finding.model_validate_json(row["payload_json"])

    def list_findings(
        self,
        *,
        dataset_version: str | None = None,
        category: str | None = None,
        supported: bool | None = None,
        scan_id: str | None = None,
    ) -> tuple[Finding, ...]:
        """List stored findings with optional filters, ordered by finding id."""
        clauses: list[str] = []
        params: list[object] = []
        source = "findings f"
        if scan_id is not None:
            source = "findings f JOIN scan_findings m ON m.finding_id = f.finding_id"
            clauses.append("m.scan_id = ?")
            params.append(scan_id)
        if dataset_version is not None:
            clauses.append("f.dataset_version = ?")
            params.append(dataset_version)
        if category is not None:
            clauses.append("f.category = ?")
            params.append(category)
        if supported is not None:
            clauses.append("f.supported = ?")
            params.append(int(supported))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT f.payload_json FROM {source}{where} ORDER BY f.finding_id",
            params,
        ).fetchall()
        return tuple(Finding.model_validate_json(row["payload_json"]) for row in rows)

    def count_findings(self, *, dataset_version: str | None = None) -> int:
        if dataset_version is None:
            row = self._conn.execute("SELECT COUNT(*) FROM findings").fetchone()
        else:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM findings WHERE dataset_version = ?",
                (dataset_version,),
            ).fetchone()
        return int(row[0])

    def list_scans(self, *, dataset_version: str | None = None) -> tuple[sqlite3.Row, ...]:
        if dataset_version is None:
            rows = self._conn.execute("SELECT * FROM scans ORDER BY started_at, scan_id").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM scans WHERE dataset_version = ? ORDER BY started_at, scan_id",
                (dataset_version,),
            ).fetchall()
        return tuple(rows)

    def get_dataset_content_hash(self, dataset_version: str) -> str | None:
        """The registered content hash for a dataset version (``None`` if unregistered)."""
        row = self._conn.execute(
            "SELECT content_hash FROM datasets WHERE dataset_version = ?", (dataset_version,)
        ).fetchone()
        return None if row is None else row["content_hash"]

    # -- generated-case bindings (5.5D) ------------------------------------ #

    def get_binding(self, request_id: str) -> CaseBinding | None:
        row = self._conn.execute(
            "SELECT * FROM generated_case_bindings WHERE request_id = ?", (request_id,)
        ).fetchone()
        return None if row is None else _binding_from_row(row)

    def get_binding_for_finding(self, finding_id: str) -> CaseBinding | None:
        row = self._conn.execute(
            "SELECT * FROM generated_case_bindings WHERE finding_id = ?", (finding_id,)
        ).fetchone()
        return None if row is None else _binding_from_row(row)

    def list_bindings(self) -> tuple[CaseBinding, ...]:
        rows = self._conn.execute(
            "SELECT * FROM generated_case_bindings ORDER BY request_id"
        ).fetchall()
        return tuple(_binding_from_row(row) for row in rows)

    def record_binding(self, binding: CaseBinding) -> bool:
        """Record an immutable binding; return ``True`` if newly written.

        Never ``INSERT OR IGNORE`` and never an overwrite: an existing row under the
        same ``request_id`` **or** ``finding_id`` must equal ``binding`` on every
        immutable field (idempotent, returns ``False``); any difference raises
        :class:`BindingConflictError`. A concurrent writer that wins the insert race is
        resolved by the same equality check after the PK/UNIQUE conflict.
        """
        existing = self._existing_bindings(binding)
        if existing:
            self._require_equal(existing, binding)
            return False
        try:
            self._conn.execute(
                """
                INSERT INTO generated_case_bindings
                    (request_id, finding_id, fingerprint, dataset_version,
                     snapshot_version, workflow, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    binding.request_id,
                    binding.finding_id,
                    binding.fingerprint,
                    binding.dataset_version,
                    binding.snapshot_version,
                    binding.workflow,
                    _utc_now(),
                ),
            )
            self._conn.commit()
        except sqlite3.IntegrityError:
            self._conn.rollback()
            existing = self._existing_bindings(binding)
            if not existing:
                raise  # an unrelated integrity failure (e.g. FK): never concealed
            self._require_equal(existing, binding)
            return False
        except BaseException:
            self._conn.rollback()
            raise
        return True

    def _existing_bindings(self, binding: CaseBinding) -> list[CaseBinding]:
        rows = self._conn.execute(
            "SELECT * FROM generated_case_bindings WHERE request_id = ? OR finding_id = ?",
            (binding.request_id, binding.finding_id),
        ).fetchall()
        return [_binding_from_row(row) for row in rows]

    @staticmethod
    def _require_equal(existing: list[CaseBinding], binding: CaseBinding) -> None:
        if any(row != binding for row in existing):
            raise BindingConflictError(
                f"binding for request {binding.request_id!r} / finding "
                f"{binding.finding_id!r} conflicts with an existing binding (collision)"
            )
