"""The authoritative snapshot for discovery-generated cases (ARCHITECTURE §4.1–§4.2).

``GeneratedCaseRepository`` is to a generated case exactly what ``FixtureRepository``
is to a fixture case: the single authoritative ``policies.Snapshot`` the unchanged
v1.1 receipt machinery (``build_receipt`` / ``verify_receipt`` /
``_bind_inputs_to_snapshot``), the tool session and approval re-verification run on.

* ``.catalogue`` is the **unchanged v1.1** ``PolicyCatalogue`` — identical policy
  semantics, so no new outcome or tolerance can leak in.
* ``.fixture_version`` is the content hash (``config.content_hash``) of the exact
  generated-dataset bytes, so a generated receipt verifies **only** against that
  dataset version.
* Reads are request-scoped exactly like the fixture repository: scope is derived from
  the trusted case inputs (``repository.authoritative_scope``), an out-of-scope read
  raises ``ScopeError``, and a permitted-but-absent lookup returns ``None``.

Each repository is immutable and holds exactly **one** generated request, so a case
can never read another case's records. :class:`DatasetSnapshot` is the shared,
verified, read-only index over one pinned dataset version that the per-case
repositories read from.
"""

from __future__ import annotations

from types import MappingProxyType

from .. import config
from ..approvals import canonical_evidence
from ..models import (
    BusinessRequest,
    FinanceEvidence,
    InvoiceHistoryEntry,
    ItEvidence,
    PurchaseOrder,
    RequestState,
    Supplier,
)
from ..policies import PolicyCatalogue, default_catalogue
from ..repository import (
    ENTITY_TYPES,
    RELATED_TYPES,
    ScopeError,
    UnknownRequestError,
    authoritative_scope,
)
from . import generator
from .generator import GeneratedDataset, SourceInvoice

# The reserved namespace for generated request ids (ARCHITECTURE §4.1). Fixture ids
# (``FIN-00x`` / ``IT-00x``) can never fall inside it. Defined once in ``config`` so the
# tool ledger labels generated evidence with the synthetic-dataset provenance.
GENERATED_REQUEST_PREFIX = config.GENERATED_REQUEST_PREFIX
# Every generated source record id lives in the ``DSC*`` namespace (``DSCSUP-``,
# ``DSCPO-``, ``DSCINV-``, ``DSCHIST-``), disjoint from the fixture record ids.
GENERATED_RECORD_PREFIX = "DSC"


class GeneratedCaseError(Exception):
    """A generated dataset or case failed an authority/integrity check (fail closed)."""


def _require_namespace(identifier: str, label: str) -> None:
    if not identifier.startswith(GENERATED_RECORD_PREFIX):
        raise GeneratedCaseError(f"{label} {identifier!r} is outside the generated namespace")


def _index_unique(records, key: str, label: str) -> MappingProxyType:
    index: dict = {}
    for record in records:
        identifier = getattr(record, key)
        _require_namespace(identifier, f"{label} id")
        if identifier in index:
            raise GeneratedCaseError(f"duplicate {label} id {identifier!r} in dataset")
        index[identifier] = record
    return MappingProxyType(index)


class DatasetSnapshot:
    """A verified, immutable, indexed view over one pinned generated dataset.

    Construction **recomputes** the dataset identity from its own records and rejects
    an object whose claimed ``content_hash`` / ``dataset_version`` do not match (it
    never trusts the claim), rejects duplicate or out-of-namespace record ids, and
    binds :attr:`snapshot_version` to the exact dataset bytes.

    Every identifier — record ids **and** the references they carry (purchase-order and
    invoice ``supplier_id``, invoice ``po_ref``, invoice-history ``invoice_id`` and
    ``supplier_id``) — must lie in the generated ``DSC`` namespace, so no legacy
    fixture id (e.g. ``INV-1042``, ``SUP-014``) can enter a generated case. Invoice
    history must also reference a supplier present in the dataset, and an
    ``(invoice_id, supplier_id)`` history pair may occur only once (review finding 3).
    """

    def __init__(self, dataset: GeneratedDataset) -> None:
        content_hash, dataset_version = generator.recompute_identity(dataset)
        if dataset.content_hash != content_hash or dataset.dataset_version != dataset_version:
            raise GeneratedCaseError(
                "dataset claims a content hash/version that does not match its own records"
            )
        self._dataset = dataset
        self._content_hash = content_hash
        self._dataset_version = dataset_version
        self._snapshot_version = config.content_hash(
            [(config.SYNTHETIC_DATASET_FILE, dataset.to_json_bytes())]
        )
        self._suppliers = _index_unique(dataset.suppliers, "supplier_id", "supplier")
        self._purchase_orders = _index_unique(
            dataset.purchase_orders, "purchase_order_id", "purchase order"
        )
        self._invoices = _index_unique(dataset.invoices, "invoice_id", "invoice")
        for po in dataset.purchase_orders:
            _require_namespace(po.supplier_id, "purchase-order supplier reference")
        for invoice in dataset.invoices:
            _require_namespace(invoice.supplier_id, "invoice supplier reference")
            _require_namespace(invoice.po_ref, "invoice purchase-order reference")
        history: dict[str, list[InvoiceHistoryEntry]] = {}
        seen_pairs: set[tuple[str, str]] = set()
        for entry in dataset.invoice_history:
            _require_namespace(entry.invoice_id, "invoice-history invoice id")
            _require_namespace(entry.supplier_id, "invoice-history supplier id")
            if entry.supplier_id not in self._suppliers:
                raise GeneratedCaseError(
                    f"invoice-history entry {entry.invoice_id!r} references supplier "
                    f"{entry.supplier_id!r}, which is not in the dataset"
                )
            pair = (entry.invoice_id, entry.supplier_id)
            if pair in seen_pairs:
                raise GeneratedCaseError(
                    f"duplicate invoice-history entry {entry.invoice_id!r} for supplier "
                    f"{entry.supplier_id!r} in dataset"
                )
            seen_pairs.add(pair)
            history.setdefault(entry.supplier_id, []).append(entry)
        self._history = MappingProxyType({k: tuple(v) for k, v in history.items()})

    @property
    def dataset(self) -> GeneratedDataset:
        return self._dataset

    @property
    def content_hash(self) -> str:
        """The full SHA-256 of the dataset records (``dataset_sha256`` in the request id)."""
        return self._content_hash

    @property
    def dataset_version(self) -> str:
        return self._dataset_version

    @property
    def snapshot_version(self) -> str:
        """The generated receipt ``fixture_version`` for this exact dataset."""
        return self._snapshot_version

    def supplier(self, supplier_id: str) -> Supplier | None:
        return self._suppliers.get(supplier_id)

    def purchase_order(self, purchase_order_id: str) -> PurchaseOrder | None:
        return self._purchase_orders.get(purchase_order_id)

    def invoice(self, invoice_id: str) -> SourceInvoice | None:
        return self._invoices.get(invoice_id)

    def history_for(self, supplier_id: str) -> tuple[InvoiceHistoryEntry, ...]:
        return self._history.get(supplier_id, ())


class GeneratedCaseRepository:
    """The immutable, single-case authoritative snapshot for one generated request.

    Implements the ``policies.Snapshot`` protocol plus the read surface the existing
    ``InvestigationService`` / ``ToolSession`` / approvals use, so the v1.1 lifecycle,
    tools and re-verification run on it **unchanged**.
    """

    def __init__(
        self,
        snapshot: DatasetSnapshot,
        request: BusinessRequest,
        *,
        catalogue: PolicyCatalogue | None = None,
    ) -> None:
        if not request.request_id.startswith(GENERATED_REQUEST_PREFIX):
            raise GeneratedCaseError(
                f"request id {request.request_id!r} is outside the generated namespace"
            )
        if request.state is not RequestState.NEW:
            raise GeneratedCaseError("a generated request must be defined in state NEW")
        if request.allowed_references != authoritative_scope(request):
            raise GeneratedCaseError(
                f"{request.request_id}: declared scope does not match trusted case inputs"
            )
        self._snapshot = snapshot
        self._request = request
        self._catalogue = catalogue or default_catalogue()

    # -- Snapshot protocol ------------------------------------------------- #

    @property
    def catalogue(self) -> PolicyCatalogue:
        return self._catalogue

    @property
    def fixture_version(self) -> str:
        return self._snapshot.snapshot_version

    @property
    def dataset_snapshot(self) -> DatasetSnapshot:
        return self._snapshot

    @property
    def dataset_version(self) -> str:
        return self._snapshot.dataset_version

    def list_requests(self) -> tuple[BusinessRequest, ...]:
        return (self._request,)

    def get_request(self, request_id: str) -> BusinessRequest:
        if request_id != self._request.request_id:
            raise UnknownRequestError(request_id)
        return self._request

    def get_entity(self, request_id: str, record_type: str, record_id: str):
        """A single scoped record, or ``None`` if permitted but absent."""
        if record_type not in ENTITY_TYPES:
            raise ScopeError(f"unknown entity type: {record_type}")
        request = self.get_request(request_id)
        allowed = getattr(authoritative_scope(request), record_type)
        if record_id not in allowed:
            raise ScopeError(f"record {record_id!r} is out of scope for request {request_id!r}")
        if record_type == "supplier":
            return self._snapshot.supplier(record_id)
        if record_type == "purchase_order":
            return self._snapshot.purchase_order(record_id)
        # employee / software: the generated finance dataset holds no identity
        # records; scope above already denies them for a finance request.
        return None

    def get_related_records(self, request_id: str, record_type: str) -> tuple:
        if record_type not in RELATED_TYPES:
            raise ScopeError(f"unknown related record type: {record_type}")
        request = self.get_request(request_id)
        if record_type == "invoice_history":
            if request.finance_inputs is None:
                raise ScopeError("invoice_history is only available for finance requests")
            return self._snapshot.history_for(request.finance_inputs.supplier_ref)
        raise ScopeError(f"{record_type} is not available for generated finance requests")

    def collect_case_evidence(self, request_id: str) -> FinanceEvidence | ItEvidence:
        """Every scoped lookup a complete investigation requires (display only).

        Reconstructed through the same canonical ledger replay approval uses, so the
        displayed evidence is exactly what re-verification compares against.
        """
        return canonical_evidence(self, self.get_request(request_id))
