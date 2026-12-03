"""Deterministic sample investigator (no live model).

Produces a genuine, authoritative Decision Receipt for a fixture case **without**
any model call, so the full review/approve/audit workflow can be demonstrated
offline and honestly. This is backend orchestration — it lives here, not in the
UI (M3): the interface only renders what this returns.

The structured receipt (checks, evidence, coverage, allowed outcome, version
hashes) is the real deterministic policy result, built through the unchanged
``policies.build_receipt`` over the authoritative snapshot and independently
verifiable. Only the free-text ``summary``/``communication_draft`` are
illustrative placeholders — never presented as live model output — and the
execution trace is genuinely empty (there was no tool loop).
"""

from __future__ import annotations

from .agent import InvestigationResult
from .approvals import canonical_evidence
from .policies import build_receipt, evaluate
from .repository import FixtureRepository


class SampleInvestigator:
    """Builds a deterministic, authoritative receipt for a fixture case."""

    def __init__(self, repository: FixtureRepository) -> None:
        self._repo = repository

    def investigate(self, request_id: str, *, run_id: str) -> InvestigationResult:
        request = self._repo.get_request(request_id)
        evidence = canonical_evidence(self._repo, request)
        evaluation = evaluate(request, evidence, self._repo.catalogue)
        outcome = evaluation.allowed_outcome
        receipt = build_receipt(
            request,
            evidence,
            self._repo,
            run_id=run_id,
            proposed_action=outcome,
            summary=(
                "Synthetic sample — illustrative summary. The structured policy "
                "result below (checks, evidence, outcome and coverage) is the real "
                "deterministic evaluation for this fixture; this narrative is a "
                "placeholder and was not written by a live model."
            ),
            communication_draft=(
                "Synthetic sample draft. In a live run the agent would draft a "
                "message here for human review; it is never sent automatically."
            ),
        )
        return InvestigationResult(
            request_id=request_id,
            run_id=run_id,
            workflow=request.workflow,
            succeeded=True,
            model="synthetic-sample (no model call)",
            receipt=receipt,
            recommendation={
                "outcome": outcome.value,
                "proposed_action": outcome.value,
            },
            failure=None,
            trace=(),
            model_attempts=0,
            tool_invocations=0,
            usage={},
            estimated_cost_usd=None,
            estimated_input_tokens_peak=0,
            elapsed_s=0.0,
        )
