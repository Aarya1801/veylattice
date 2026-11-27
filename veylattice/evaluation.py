"""Evaluation support: the independently authored expected-outcome oracle.

The live evaluation runner is implemented in Phase 6. This module provides only
the loader for ``expected_results.json`` — the oracle used by the automated
tests and (later) the evaluation harness to score runs.

Crucially, this loader is intentionally *not* part of ``FixtureRepository`` and
is never reachable from a request-scoped read or a tool. The expected results
must stay isolated from the agent runtime (see docs/EVALUATION.md).
"""

from __future__ import annotations

import json
from pathlib import Path

from . import config
from .models import ExpectedOutcome


class DuplicateOracleEntryError(Exception):
    """Raised when the expected-results oracle contains duplicate request IDs."""


def load_expected_results(data_dir: Path | None = None) -> dict[str, ExpectedOutcome]:
    """Load the evaluation-only expected outcomes, keyed by request ID."""
    directory = data_dir or config.data_dir()
    raw = json.loads((directory / config.EXPECTED_RESULTS_FILE).read_text(encoding="utf-8"))
    results: dict[str, ExpectedOutcome] = {}
    for entry in raw["expected"]:
        expected = ExpectedOutcome(**entry)
        if expected.request_id in results:
            raise DuplicateOracleEntryError(f"duplicate oracle entry: {expected.request_id}")
        results[expected.request_id] = expected
    return results
