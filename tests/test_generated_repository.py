"""Tests for the generated-case authoritative snapshot (Phase 5.5D).

``GeneratedCaseRepository`` must behave like ``FixtureRepository`` for the unchanged
v1.1 receipt machinery: request-scoped reads, the unchanged policy catalogue, and a
``fixture_version`` bound to the exact generated-dataset bytes, so a generated receipt
verifies only against its own dataset version. Offline only.
"""

from __future__ import annotations

import dataclasses

import pytest

from veylattice import config, policies
from veylattice.approvals import canonical_evidence
from veylattice.discovery import bridge, detectors, generator
from veylattice.discovery.generated_repository import (
    DatasetSnapshot,
    GeneratedCaseError,
    GeneratedCaseRepository,
)
from veylattice.models import (
    AllowedReferences,
    Outcome,
    RequestState,
    VerificationStatus,
)
from veylattice.repository import FixtureRepository, ScopeError, UnknownRequestError

TS = "2026-12-01T00:00:00+00:00"


@pytest.fixture(scope="module")
def generated():
    result = generator.generate()
    snapshot = DatasetSnapshot(result.dataset)
    findings = detectors.scan(result.dataset, detected_at=TS)
    supported = [f for f in findings if f.supported]
    return result, snapshot, supported


@pytest.fixture(scope="module")
def case(generated):
    _, snapshot, supported = generated
    return bridge.bridge_finding(snapshot, supported[0])


def _receipt(repo: GeneratedCaseRepository, request_id: str):
    request = repo.get_request(request_id)
    evidence = canonical_evidence(repo, request)
    outcome = policies.evaluate(request, evidence, repo.catalogue).allowed_outcome
    return policies.build_receipt(
        request, evidence, repo, run_id="RUN-G", proposed_action=outcome, summary="s"
    )


# -- dataset snapshot ----------------------------------------------------- #


def test_snapshot_version_is_the_content_hash_of_the_dataset_bytes(generated) -> None:
    result, snapshot, _ = generated
    expected = config.content_hash(
        [(config.SYNTHETIC_DATASET_FILE, result.dataset.to_json_bytes())]
    )
    assert snapshot.snapshot_version == expected
    assert snapshot.dataset_version == result.dataset.dataset_version
    assert snapshot.content_hash == result.dataset.content_hash


def test_snapshot_rejects_a_dataset_whose_claimed_identity_does_not_recompute(generated) -> None:
    result, _, _ = generated
    tampered = dataclasses.replace(result.dataset, invoices=result.dataset.invoices[:-1])
    with pytest.raises(GeneratedCaseError, match="does not match its own records"):
        DatasetSnapshot(tampered)


def test_snapshot_rejects_out_of_namespace_record_ids(generated) -> None:
    result, _, _ = generated
    suppliers = list(result.dataset.suppliers)
    suppliers[0] = suppliers[0].model_copy(update={"supplier_id": "SUP-014"})
    forged = dataclasses.replace(result.dataset, suppliers=tuple(suppliers))
    content_hash, version = generator.recompute_identity(forged)
    forged = dataclasses.replace(forged, content_hash=content_hash, dataset_version=version)
    with pytest.raises(GeneratedCaseError, match="outside the generated namespace"):
        DatasetSnapshot(forged)


def test_different_dataset_versions_have_different_snapshot_versions(generated) -> None:
    _, snapshot, _ = generated
    other = DatasetSnapshot(generator.generate(version="2026.12-slice-b").dataset)
    assert other.snapshot_version != snapshot.snapshot_version
    assert other.dataset_version != snapshot.dataset_version


# -- the Snapshot protocol + scoped reads ---------------------------------- #


def test_catalogue_is_the_unchanged_v1_1_policy_catalogue(case) -> None:
    assert case.repository.catalogue.content_hash == FixtureRepository().catalogue.content_hash


def test_holds_exactly_one_new_request(case) -> None:
    repo = case.repository
    assert repo.list_requests() == (case.request,)
    assert repo.get_request(case.request_id).state is RequestState.NEW
    with pytest.raises(UnknownRequestError):
        repo.get_request("FIN-001")


def test_scoped_entity_reads(case, generated) -> None:
    _, snapshot, supported = generated
    repo = case.repository
    fi = case.request.finance_inputs
    assert repo.get_entity(case.request_id, "supplier", fi.supplier_ref) == snapshot.supplier(
        fi.supplier_ref
    )
    assert repo.get_entity(case.request_id, "purchase_order", fi.po_ref) == snapshot.purchase_order(
        fi.po_ref
    )
    # Another generated case's records are out of scope.
    other = bridge.bridge_finding(snapshot, supported[1]).request.finance_inputs
    assert other.po_ref != fi.po_ref
    with pytest.raises(ScopeError):
        repo.get_entity(case.request_id, "purchase_order", other.po_ref)
    with pytest.raises(ScopeError):
        repo.get_entity(case.request_id, "employee", "EMP-001")
    with pytest.raises(ScopeError):
        repo.get_entity(case.request_id, "ledger", "X")


def test_scoped_related_reads(case, generated) -> None:
    _, snapshot, _ = generated
    repo = case.repository
    supplier = case.request.finance_inputs.supplier_ref
    history = repo.get_related_records(case.request_id, "invoice_history")
    assert history == snapshot.history_for(supplier)
    assert all(entry.supplier_id == supplier for entry in history)
    for record_type in ("manager_approval", "licence"):
        with pytest.raises(ScopeError):
            repo.get_related_records(case.request_id, record_type)


def test_rejects_requests_outside_the_namespace_or_scope(case, generated) -> None:
    _, snapshot, _ = generated
    with pytest.raises(GeneratedCaseError, match="namespace"):
        GeneratedCaseRepository(snapshot, case.request.model_copy(update={"request_id": "FIN-9"}))
    inflated = case.request.model_copy(
        update={
            "allowed_references": AllowedReferences(
                supplier=(case.request.finance_inputs.supplier_ref, "DSCSUP-00001"),
                purchase_order=(case.request.finance_inputs.po_ref,),
            )
        }
    )
    with pytest.raises(GeneratedCaseError, match="scope"):
        GeneratedCaseRepository(snapshot, inflated)
    with pytest.raises(GeneratedCaseError, match="NEW"):
        GeneratedCaseRepository(
            snapshot, case.request.model_copy(update={"state": RequestState.RESOLVED})
        )


def test_collect_case_evidence_equals_canonical_replay(case) -> None:
    repo = case.repository
    assert repo.collect_case_evidence(case.request_id) == canonical_evidence(repo, case.request)


# -- receipt authority ---------------------------------------------------- #


def test_receipt_verifies_against_its_own_generated_snapshot(case) -> None:
    receipt = _receipt(case.repository, case.request_id)
    assert receipt.verification_status is VerificationStatus.VERIFIED
    assert receipt.allowed_outcome is Outcome.REQUEST_CLARIFICATION
    assert receipt.fixture_version == case.repository.fixture_version


def test_receipt_does_not_verify_against_another_dataset_version(case) -> None:
    receipt = _receipt(case.repository, case.request_id)
    # Same records, new dataset version: the snapshot version differs, so it rejects.
    other_snapshot = DatasetSnapshot(generator.generate(version="2026.12-slice-b").dataset)
    other_repo = GeneratedCaseRepository(other_snapshot, case.request)
    evidence = canonical_evidence(other_repo, case.request)
    assert (
        policies.verify_receipt(receipt, case.request, evidence, other_repo)
        is VerificationStatus.REJECTED
    )


def test_receipt_does_not_verify_against_the_fixture_repository(case) -> None:
    receipt = _receipt(case.repository, case.request_id)
    evidence = canonical_evidence(case.repository, case.request)
    status = policies.verify_receipt(receipt, case.request, evidence, FixtureRepository())
    assert status is VerificationStatus.REJECTED


# -- evidence provenance labels (5.5D correction) -------------------------- #

_SYNTHETIC = f"{config.SYNTHETIC_DATA_SUBDIR}/{config.SYNTHETIC_DATASET_FILE}"


def test_generated_evidence_is_labelled_with_the_synthetic_dataset(case) -> None:
    evidence = canonical_evidence(case.repository, case.request)
    assert [e.source for e in evidence.retrieval] == [
        f"{_SYNTHETIC}:suppliers",
        f"{_SYNTHETIC}:purchase_orders",
        f"{_SYNTHETIC}:invoice_history",
    ]
    receipt = _receipt(case.repository, case.request_id)
    assert all(e.source.startswith(f"{_SYNTHETIC}:") for e in receipt.evidence)
    assert not any("finance.json" in e.source for e in receipt.evidence)
    assert case.repository.collect_case_evidence(case.request_id) == evidence


def test_legacy_fixture_labels_are_unchanged() -> None:
    fixtures = FixtureRepository()
    exact = {
        "FIN-001": [
            "finance.json:suppliers",
            "finance.json:purchase_orders",
            "finance.json:invoice_history",
        ],
        "IT-001": [
            "identity.json:employees",
            "identity.json:software_catalogue",
            "identity.json:manager_approvals",
            "identity.json:licences",
        ],
    }
    for request_id, labels in exact.items():
        request = fixtures.get_request(request_id)
        assert [e.source for e in canonical_evidence(fixtures, request).retrieval] == labels
    for request in fixtures.list_requests():
        # The agent-ledger labels still equal the v1.1 repository's own labels.
        replayed = canonical_evidence(fixtures, request).retrieval
        legacy = fixtures.collect_case_evidence(request.request_id).retrieval
        assert [e.source for e in replayed] == [e.source for e in legacy]
        assert not request.request_id.startswith(config.GENERATED_REQUEST_PREFIX)


def test_generated_receipt_carrying_legacy_labels_does_not_verify(case) -> None:
    receipt = _receipt(case.repository, case.request_id)
    forged_evidence = tuple(
        e.model_copy(update={"source": e.source.replace(_SYNTHETIC, "finance.json")})
        for e in receipt.evidence
    )
    forged = receipt.model_copy(update={"evidence": forged_evidence})
    evidence = canonical_evidence(case.repository, case.request)
    assert (
        policies.verify_receipt(forged, case.request, evidence, case.repository)
        is VerificationStatus.REJECTED
    )
    assert (
        policies.verify_receipt(receipt, case.request, evidence, case.repository)
        is VerificationStatus.VERIFIED
    )


# -- review finding 3: invoice-history namespace / membership / uniqueness -- #


def _rehashed(dataset, **changes):
    """A modified dataset whose claimed identity is correctly recomputed."""
    forged = dataclasses.replace(dataset, **changes)
    content_hash, version = generator.recompute_identity(forged)
    return dataclasses.replace(forged, content_hash=content_hash, dataset_version=version)


def _with_history_entry(dataset, index: int = 0, **update):
    history = list(dataset.invoice_history)
    history[index] = history[index].model_copy(update=update)
    return _rehashed(dataset, invoice_history=tuple(history))


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"invoice_id": "INV-1042"}, "invoice-history invoice id"),
        ({"supplier_id": "SUP-014"}, "invoice-history supplier id"),
        ({"supplier_id": "DSCSUP-99999"}, "not in the dataset"),
    ],
)
def test_reg_finding3_invoice_history_identifiers_are_validated(generated, update, message) -> None:
    result, _, _ = generated
    forged = _with_history_entry(result.dataset, **update)
    with pytest.raises(GeneratedCaseError, match=message):
        DatasetSnapshot(forged)


def test_reg_finding3_duplicate_invoice_history_pair_is_rejected(generated) -> None:
    result, _, _ = generated
    history = result.dataset.invoice_history
    forged = _rehashed(result.dataset, invoice_history=(*history, history[0]))
    with pytest.raises(GeneratedCaseError, match="duplicate invoice-history entry"):
        DatasetSnapshot(forged)


@pytest.mark.parametrize(
    ("collection", "field", "value", "message"),
    [
        ("purchase_orders", "supplier_id", "SUP-014", "purchase-order supplier reference"),
        ("invoices", "supplier_id", "SUP-014", "invoice supplier reference"),
        ("invoices", "po_ref", "PO-2081", "invoice purchase-order reference"),
    ],
)
def test_reg_finding3_reference_fields_stay_in_the_generated_namespace(
    generated, collection, field, value, message
) -> None:
    result, _, _ = generated
    records = list(getattr(result.dataset, collection))
    records[0] = records[0].model_copy(update={field: value})
    forged = _rehashed(result.dataset, **{collection: tuple(records)})
    with pytest.raises(GeneratedCaseError, match=message):
        DatasetSnapshot(forged)


def test_reg_finding3_pinned_dataset_satisfies_every_constraint(generated) -> None:
    result, snapshot, _ = generated
    pinned = generator.generate()
    assert DatasetSnapshot(pinned.dataset).snapshot_version == snapshot.snapshot_version
    assert len(result.dataset.invoice_history) == generator.N_INVOICE_HISTORY
