"""Phase 5 UI tests (offline, no live model).

These drive the real Streamlit app through ``AppTest`` in ``sample`` mode (and
check the ``replay``/``live`` mode guards) over temporary databases. They cover
app load, the Requests inbox and filters, the case workspace and Decision Receipt
tabs, the investigate / approve / reject / failed-run retry flows, mode labelling,
duplicate-submission prevention, and the Audit and Evaluation views.

No test makes a paid API call: ``sample`` mode uses the deterministic
``SampleInvestigator`` and the ``live``-mode guard is exercised with no API key
configured (the investigate control is disabled and no model/transport is built).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from veylattice.agent import FailureReason, InvestigationFailure, InvestigationResult
from veylattice.models import RequestState, Workflow
from veylattice.repository import FixtureRepository, open_database
from veylattice.service import InvestigationService

APP = str(Path(__file__).resolve().parent.parent / "app.py")
DEFAULT_TIMEOUT = 60


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


class _FailInvestigator:
    """Drives a request to FAILED without any model (for the retry UI path)."""

    def investigate(self, request_id: str, *, run_id: str) -> InvestigationResult:
        workflow = Workflow.FINANCE if request_id.startswith("FIN") else Workflow.IT
        return InvestigationResult(
            request_id=request_id,
            run_id=run_id,
            workflow=workflow,
            succeeded=False,
            model="test",
            receipt=None,
            recommendation=None,
            failure=InvestigationFailure(
                reason=FailureReason.NO_RECOMMENDATION, message="no recommendation"
            ),
            trace=(),
            model_attempts=1,
            tool_invocations=1,
            usage={},
            estimated_cost_usd=None,
            estimated_input_tokens_peak=10,
            elapsed_s=0.0,
        )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    # A unique on-disk database per test keeps the cached service isolated.
    return tmp_path / "veylattice-ui.db"


def _make_app(monkeypatch, db_path: Path, *, mode: str = "sample", api_key: bool = False):
    monkeypatch.setenv("VEYLATTICE_MODE", mode)
    monkeypatch.setenv("VEYLATTICE_DB_PATH", str(db_path))
    # Isolate the .env source so the credential resolver (H1) never picks up the
    # developer's real .env during tests; "no key" then truly means no key.
    monkeypatch.setenv("VEYLATTICE_ENV_FILE", str(db_path.parent / "absent.env"))
    if api_key:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "unit-test-not-a-real-key")
    else:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return AppTest.from_file(APP, default_timeout=DEFAULT_TIMEOUT)


def _markdown_text(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown)


def _all_text(at: AppTest) -> str:
    attrs = ("title", "subheader", "caption", "markdown", "info", "success", "warning", "error")
    parts: list[str] = []
    for attr in attrs:
        for el in getattr(at, attr):
            parts.append(str(el.value))
    return "\n".join(parts)


def _open_case(at: AppTest, request_id: str) -> AppTest:
    at.session_state["selected_request"] = request_id
    return at.run()


def _investigate(at: AppTest) -> AppTest:
    buttons = [b for b in at.button if b.label in ("Investigate", "Retry investigation")]
    assert buttons, "expected an investigate/retry button"
    return buttons[0].click().run()


def _navigate(at: AppTest, label: str) -> AppTest:
    buttons = [button for button in at.sidebar.button if button.label == label]
    assert buttons, f"expected {label!r} navigation button"
    return buttons[0].click().run()


# --------------------------------------------------------------------------- #
# App load & navigation
# --------------------------------------------------------------------------- #


def test_app_loads_sample_mode(monkeypatch, db_path: Path) -> None:
    at = _make_app(monkeypatch, db_path).run()
    assert not at.exception
    assert "Requests" in [t.value for t in at.title]
    # Compact sidebar navigation with the three documented views.
    labels = [button.label for button in at.sidebar.button]
    assert labels[:3] == ["Requests", "Audit trail", "Evaluation"]
    # Synthetic sample mode is clearly surfaced.
    assert "Synthetic sample" in _all_text(at)


def test_requests_table_lists_all_cases(monkeypatch, db_path: Path) -> None:
    at = _make_app(monkeypatch, db_path).run()
    assert not at.exception
    text = _markdown_text(at)
    # The custom investigation queue contains all eight canonical fixtures.
    assert all(request_id in text for request_id in ("FIN-001", "FIN-004", "IT-001", "IT-004"))
    assert "8 of 8 requests" in text
    # Designed KPI cards show actual counts rather than fabricated metrics.
    assert "Total requests" in text
    assert "New requests" in text
    assert len([button for button in at.button if button.label == "Open"]) == 8


def test_navigate_to_audit_and_evaluation(monkeypatch, db_path: Path) -> None:
    at = _make_app(monkeypatch, db_path).run()
    at = _navigate(at, "Audit trail")
    assert not at.exception
    assert "Audit trail" in [t.value for t in at.title]

    at = _navigate(at, "Evaluation")
    assert not at.exception
    assert "Evaluation" in [t.value for t in at.title]
    # Honest not-run state; no fabricated metrics.
    assert "Evaluation not run" in _all_text(at)


# --------------------------------------------------------------------------- #
# Case workspace + Decision Receipt
# --------------------------------------------------------------------------- #


def test_case_workspace_shows_request(monkeypatch, db_path: Path) -> None:
    at = _open_case(_make_app(monkeypatch, db_path).run(), "FIN-001")
    assert not at.exception
    assert "INV-1042" in _markdown_text(at)
    # A NEW case offers the Investigate control.
    assert any(b.label == "Investigate" for b in at.button)


def test_investigate_builds_receipt_with_three_tabs(monkeypatch, db_path: Path) -> None:
    at = _investigate(_open_case(_make_app(monkeypatch, db_path).run(), "FIN-001"))
    assert not at.exception
    tab_labels = [t.label for t in at.tabs]
    assert tab_labels == ["Overview", "Evidence", "Execution"]
    text = _all_text(at)
    # Deterministic allowed outcome for FIN-001 is request_clarification.
    assert "Request clarification" in text
    # Coverage + verification are surfaced.
    assert "Verified" in text
    assert "coverage" in text.lower()
    # Evidence tab shows the retrieval ledger and scoped records.
    assert "Retrieval ledger" in text
    # Execution tab honestly notes no live activity in sample mode.
    assert "no live tool activity" in text.lower()


def test_sample_receipt_labels_illustrative_content(monkeypatch, db_path: Path) -> None:
    at = _investigate(_open_case(_make_app(monkeypatch, db_path).run(), "IT-001"))
    assert not at.exception
    md = _markdown_text(at)
    assert "Synthetic sample" in md  # badge present on the receipt
    assert "illustrative" in _all_text(at).lower()


# --------------------------------------------------------------------------- #
# Decision flows
# --------------------------------------------------------------------------- #


def test_approve_flow_resolves(monkeypatch, db_path: Path) -> None:
    at = _investigate(_open_case(_make_app(monkeypatch, db_path).run(), "FIN-003"))
    approve = [b for b in at.button if b.label == "Approve recommendation"]
    assert approve, "approve control should be available while awaiting review"
    at = approve[0].click().run()
    assert not at.exception
    text = _all_text(at)
    assert "Resolved" in text
    assert "simulated" in text.lower()
    # No investigate/approve controls remain on a terminal state.
    assert not any(
        b.label in ("Investigate", "Approve recommendation", "Reject") for b in at.button
    )


def test_reject_flow_records_no_action(monkeypatch, db_path: Path) -> None:
    at = _investigate(_open_case(_make_app(monkeypatch, db_path).run(), "IT-002"))
    reject = [b for b in at.button if b.label == "Reject"]
    assert reject
    at = reject[0].click().run()
    assert not at.exception
    text = _all_text(at)
    assert "Rejected" in text
    assert "no action" in text.lower()


def test_awaiting_review_prevents_reinvestigation(monkeypatch, db_path: Path) -> None:
    """After a successful investigation the case is AWAITING_REVIEW, so the
    investigate control is gone — a Streamlit rerun cannot re-trigger a run."""
    at = _investigate(_open_case(_make_app(monkeypatch, db_path).run(), "FIN-001"))
    assert not at.exception
    assert not any(b.label in ("Investigate", "Retry investigation") for b in at.button)
    # Review controls are present instead.
    assert any(b.label == "Approve recommendation" for b in at.button)


# --------------------------------------------------------------------------- #
# Failed-run retry
# --------------------------------------------------------------------------- #


def test_failed_run_shows_retry_and_recovers(monkeypatch, db_path: Path) -> None:
    # Pre-populate a FAILED run through the real service (no model).
    repo = FixtureRepository()
    conn = open_database(db_path)
    svc = InvestigationService(conn, repo, _FailInvestigator())
    svc.start_investigation("FIN-004")
    assert svc.request_state("FIN-004") is RequestState.FAILED
    conn.close()

    at = _open_case(_make_app(monkeypatch, db_path).run(), "FIN-004")
    assert not at.exception
    assert any(b.label == "Retry investigation" for b in at.button)
    assert "failed" in _all_text(at).lower()

    # Retry (sample mode) succeeds and transitions to awaiting review.
    at = _investigate(at)
    assert not at.exception
    assert any(b.label == "Approve recommendation" for b in at.button)


# --------------------------------------------------------------------------- #
# Mode guards (no paid calls)
# --------------------------------------------------------------------------- #


def test_replay_mode_disables_investigation(monkeypatch, db_path: Path) -> None:
    at = _open_case(_make_app(monkeypatch, db_path, mode="replay").run(), "FIN-001")
    assert not at.exception
    assert "Replay" in _all_text(at)
    invest = [b for b in at.button if b.label == "Investigate"]
    assert invest and invest[0].disabled
    assert "nothing to replay" in _all_text(at).lower()


def test_live_mode_without_key_disables_investigation(monkeypatch, db_path: Path) -> None:
    # No ANTHROPIC_API_KEY -> live investigation is disabled; no transport/model
    # is constructed and no paid call can occur.
    at = _open_case(_make_app(monkeypatch, db_path, mode="live", api_key=False).run(), "IT-001")
    assert not at.exception
    text = _all_text(at)
    assert "Live mode" in text
    invest = [b for b in at.button if b.label == "Investigate"]
    assert invest and invest[0].disabled
    assert "ANTHROPIC_API_KEY" in text


# --------------------------------------------------------------------------- #
# Audit view
# --------------------------------------------------------------------------- #


def test_audit_view_lists_events_after_decision(monkeypatch, db_path: Path) -> None:
    at = _investigate(_open_case(_make_app(monkeypatch, db_path).run(), "FIN-003"))
    [b for b in at.button if b.label == "Approve recommendation"][0].click().run()
    at = _navigate(at, "Audit trail")
    assert not at.exception
    text = _markdown_text(at)
    # started + succeeded + approved + action_simulated are rendered in the activity feed.
    assert "Investigation started" in text
    assert "Investigation succeeded" in text
    assert "Decision approved" in text
    assert "Action simulated" in text


# --------------------------------------------------------------------------- #
# Navigation: leaving a case workspace (both mechanisms, every state)
# --------------------------------------------------------------------------- #

_CASE = "FIN-003"


def _case_in_state(monkeypatch, db_path: Path, state: RequestState) -> AppTest:
    """Return an app with ``_CASE`` open in its case workspace in ``state``."""
    if state is RequestState.FAILED:
        # Drive the case to FAILED through the real service (no model), then open it.
        repo = FixtureRepository()
        conn = open_database(db_path)
        svc = InvestigationService(conn, repo, _FailInvestigator())
        svc.start_investigation(_CASE)
        assert svc.request_state(_CASE) is RequestState.FAILED
        conn.close()
        return _open_case(_make_app(monkeypatch, db_path).run(), _CASE)

    at = _open_case(_make_app(monkeypatch, db_path).run(), _CASE)
    if state is RequestState.NEW:
        return at
    at = _investigate(at)  # -> AWAITING_REVIEW (sample mode)
    if state is RequestState.AWAITING_REVIEW:
        return at
    if state is RequestState.RESOLVED:
        return [b for b in at.button if b.label == "Approve recommendation"][0].click().run()
    if state is RequestState.REJECTED:
        return [b for b in at.button if b.label == "Reject"][0].click().run()
    raise AssertionError(f"unsupported state {state}")


def _assert_on_queue(at: AppTest) -> None:
    assert not at.exception
    assert not at.session_state.get("selected_request")
    assert "Requests" in [t.value for t in at.title]
    assert "of 8 requests" in _markdown_text(at)


_NAV_STATES = [
    RequestState.NEW,
    RequestState.AWAITING_REVIEW,
    RequestState.RESOLVED,
    RequestState.REJECTED,
    RequestState.FAILED,
]


@pytest.mark.parametrize("state", _NAV_STATES)
def test_sidebar_requests_button_returns_to_queue(monkeypatch, db_path: Path, state) -> None:
    """The sidebar Requests button must ALWAYS exit a ticket to the main queue."""
    at = _case_in_state(monkeypatch, db_path, state)
    assert at.session_state.get("selected_request") == _CASE
    at = _navigate(at, "Requests")
    _assert_on_queue(at)


@pytest.mark.parametrize("state", _NAV_STATES)
def test_back_button_returns_to_queue(monkeypatch, db_path: Path, state) -> None:
    """The in-workspace back control returns to the queue from every state."""
    at = _case_in_state(monkeypatch, db_path, state)
    back = [b for b in at.button if b.key == "back_requests"]
    assert back, "expected the breadcrumb back control"
    at = back[0].click().run()
    _assert_on_queue(at)


def test_sidebar_requests_from_other_view_shows_queue_not_stale_case(
    monkeypatch, db_path: Path
) -> None:
    """Open a case, leave to Audit, then press Requests: the queue is shown, not
    the previously selected case."""
    at = _open_case(_make_app(monkeypatch, db_path).run(), _CASE)
    at = _navigate(at, "Audit trail")
    assert not at.session_state.get("selected_request")
    at = _navigate(at, "Requests")
    _assert_on_queue(at)


def test_layout_reserves_space_for_fixed_header() -> None:
    """Regression guard for the clipped breadcrumb/back control: the layout CSS
    must neutralise and clear Streamlit's fixed header."""
    from veylattice import ui

    assert '[data-testid="stHeader"]' in ui._LAYOUT_CSS
    assert ".block-container" in ui._LAYOUT_CSS
