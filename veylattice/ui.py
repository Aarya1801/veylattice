# ruff: noqa: E501 -- embedded, escaped CSS/SVG/HTML presentation strings
"""Streamlit interface for Veylattice (Phase 5).

A compact, enterprise-operations UI over the accepted backend. The interface
talks **only** to :class:`~veylattice.service.InvestigationService`; it never
touches the database, the agent loop or the policy engine directly, and it never
reads credentials or the evaluation oracle.

Three views (native sidebar navigation):

* **Requests** — inbox with department/status filters and a case workspace whose
  centrepiece is the Decision Receipt (Overview / Evidence / Execution), plus the
  investigate, approve, reject and failed-run retry controls.
* **Audit trail** — the append-only event history, filterable by case/run.
* **Evaluation** — the live-evaluation metrics (Phase 6); renders an honest
  "not run yet" state until a real evaluation exists.

Run modes are surfaced prominently and never conflated:

* ``sample`` (default) — a synthetic sample. The Decision Receipt's *structured*
  content (checks, evidence, outcome, coverage) is the real deterministic policy
  result for the fixture; the model-written summary/draft are illustrative and no
  live model is ever called. Clearly labelled throughout.
* ``replay`` — previously captured, sanitised observable traces. None are bundled
  yet, so investigation is disabled with an explicit empty state.
* ``live`` — owner-triggered paid inference through the accepted agent loop. A
  paid call happens only on an explicit, confirmed button press, and Streamlit
  reruns can never trigger or duplicate one.

Theming is native (see ``.streamlit/config.toml``): switching light/dark from the
app menu never resets an investigation, loses persisted state or calls the API.
"""

from __future__ import annotations

import html
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import streamlit as st

from . import audit, config
from .agent import (
    InvestigationResult,
    Investigator,
    build_live_transport,
    live_privacy_wiring,
)
from .approvals import (
    ACTION_DESCRIPTIONS,
    ApprovalError,
    ReceiptVerificationError,
)
from .models import (
    CheckStatus,
    DecisionReceipt,
    FinanceEvidence,
    ItEvidence,
    Outcome,
    RequestState,
)
from .repository import FixtureRepository, open_database
from .sampling import SampleInvestigator
from .service import UNKNOWN_MODE, InvestigationService, ServiceError
from .tools import TOOL_NAMES

# --------------------------------------------------------------------------- #
# Display vocabulary
# --------------------------------------------------------------------------- #

APP_NAME = "veylattice"
APP_TAGLINE = "agentic operations intelligence"

OUTCOME_LABELS: dict[Outcome, str] = {
    Outcome.MARK_READY_FOR_PROCESSING: "Mark ready for processing",
    Outcome.REQUEST_CLARIFICATION: "Request clarification",
    Outcome.ESCALATE_DUPLICATE: "Escalate — suspected duplicate",
    Outcome.ESCALATE_FINANCE_REVIEW: "Escalate — finance review",
    Outcome.ROUTE_TO_FULFILMENT: "Route to fulfilment",
    Outcome.REQUEST_LICENCE_REVIEW: "Request licence review",
    Outcome.REQUEST_MANAGER_APPROVAL: "Request manager approval",
    Outcome.ESCALATE_POLICY_EXCEPTION: "Escalate — policy exception",
}

REQUEST_STATE_LABELS: dict[RequestState, str] = {
    RequestState.NEW: "New",
    RequestState.INVESTIGATING: "Investigating",
    RequestState.AWAITING_REVIEW: "Awaiting review",
    RequestState.RESOLVED: "Resolved",
    RequestState.REJECTED: "Rejected",
    RequestState.FAILED: "Failed",
}

# Badge colour per state (Streamlit badge palette: blue/green/orange/red/violet/gray/primary).
REQUEST_STATE_COLOR: dict[RequestState, str] = {
    RequestState.NEW: "gray",
    RequestState.INVESTIGATING: "blue",
    RequestState.AWAITING_REVIEW: "orange",
    RequestState.RESOLVED: "green",
    RequestState.REJECTED: "red",
    RequestState.FAILED: "red",
}

CHECK_STATUS_COLOR: dict[CheckStatus, str] = {
    CheckStatus.PASS: "green",
    CheckStatus.FAIL: "red",
    CheckStatus.BLOCKED: "orange",
}

CHECK_STATUS_LABEL: dict[CheckStatus, str] = {
    CheckStatus.PASS: "Pass",
    CheckStatus.FAIL: "Fail",
    CheckStatus.BLOCKED: "Blocked",
}

MODE_LABELS = {
    "sample": "Synthetic sample",
    "replay": "Replay",
    "live": "Live",
}
MODE_COLOR = {
    "sample": "gray",
    "replay": "blue",
    "live": "green",
}

# The visual system deliberately consumes Streamlit's native theme variables.
# This keeps the configured light/dark themes authoritative while allowing the
# static presentation layer to feel like a cohesive operations workspace. All
# dynamic values inserted into presentation HTML pass through ``_escape`` (static
# HTML) or ``_escape_md`` (values rendered through Markdown).
#
# COMPATIBILITY RISK (L1): a few selectors below target Streamlit's internal DOM
# — ``[data-testid="stHeader"]``/``stSidebar``, ``[data-baseweb="tab"]`` (BaseWeb)
# and the generated ``st-key-*`` container classes. These are not a public API and
# can change between Streamlit releases, so the presentation is pinned to a
# verified Streamlit version (see pyproject/uv.lock; verified on 1.67). Functional
# behaviour never depends on them — only cosmetics do — so a Streamlit upgrade can
# at worst degrade styling, never correctness. Re-verify these selectors (and the
# ``light-dark()`` / ``color-mix()`` CSS used for theming) when bumping Streamlit.
_LAYOUT_CSS = """
<style>
[data-testid="stApp"] {
  --vl-canvas: light-dark(#FAFAF9, #212121);
  --vl-panel: light-dark(#FFFFFF, #292929);
  --vl-elevated: light-dark(#F4F4F5, #333333);
  --vl-border: light-dark(#E4E4E7, #404040);
  --vl-text: light-dark(#18181B, #E8E8E8);
  --vl-muted: light-dark(#55555E, #B4B4B4);
  --vl-accent: light-dark(#166C60, #5BBBA5);
  --vl-success: light-dark(#166C60, #5BBBA5);
  --vl-warning: light-dark(#A16207, #E1B76A);
  --vl-danger: light-dark(#B91C1C, #F08080);
  --vl-blue: light-dark(#2563EB, #8EC5FF);
  --vl-faint: color-mix(in srgb, var(--vl-text) 8%, transparent);
  --vl-accent-soft: color-mix(in srgb, var(--vl-accent) 14%, transparent);
}

/* Streamlit's fixed header overlays the top of the canvas; reserve space so the
   breadcrumb / back control on the case workspace is never clipped behind it. */
[data-testid="stHeader"] { background: transparent; }
.block-container {
  padding: 4rem 2.25rem 3.5rem;
  max-width: 1560px;
}

h1, h2, h3 { font-weight: 650; letter-spacing: -0.025em; }
h1 { font-size: clamp(2rem, 2.4vw, 2.25rem); line-height: 1.15; margin-bottom: .15rem; }
h2 { font-size: 1.3rem; }
p, label, [data-testid="stCaptionContainer"] { letter-spacing: -0.005em; }
[data-testid="stMarkdownContainer"] p { font-size: .97rem; line-height: 1.55; }
[data-testid="stCaptionContainer"] p { font-size: .82rem; line-height: 1.45; }

[data-testid="stSidebar"] { min-width: 252px; max-width: 252px; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding: 1.15rem .85rem; }
[data-testid="stSidebar"] hr { margin: 1.1rem 0; }
[data-testid="stSidebar"] .stButton > button {
  justify-content: flex-start;
  min-height: 2.5rem;
  border-radius: .55rem;
  font-size: .9rem;
  font-weight: 580;
  border-color: transparent;
}
[data-testid="stSidebar"] .stButton > button[kind="primary"] {
  background: var(--vl-accent-soft);
  color: var(--vl-accent);
  border-left: 3px solid var(--vl-accent);
}
[data-testid="stSidebar"] .stButton > button[kind="tertiary"]:hover {
  background: var(--vl-faint);
}

.vl-brand { display: flex; align-items: center; gap: .78rem; padding: .1rem .2rem .5rem; }
.vl-brand-mark { position: relative; width: 36px; height: 32px; flex: 0 0 36px; }
.vl-brand-mark span {
  position: absolute; left: 6px; width: 24px; height: 13px;
  transform: rotate(30deg) skewX(-30deg) scaleY(.86);
  border-radius: 2px; background: var(--vl-accent);
}
.vl-brand-mark span:nth-child(1) { top: 1px; opacity: 1; }
.vl-brand-mark span:nth-child(2) { top: 10px; opacity: .72; }
.vl-brand-mark span:nth-child(3) { top: 19px; opacity: .42; }
.vl-wordmark { color: var(--vl-text); font-size: 1.3rem; font-weight: 720; letter-spacing: -.035em; line-height: 1; }
.vl-tagline { color: var(--vl-muted); font-size: .78rem; line-height: 1.3; margin-top: .3rem; }

.vl-sidebar-label {
  color: var(--vl-muted); font-size: .72rem; font-weight: 700;
  letter-spacing: .08em; text-transform: uppercase; margin: .2rem .2rem .45rem;
}
.vl-sidebar-meta { display: grid; gap: .45rem; padding: 0 .2rem; }
.vl-sidebar-row { display: flex; align-items: center; gap: .55rem; color: var(--vl-muted); font-size: .85rem; }
.vl-sidebar-dot { width: 7px; height: 7px; border-radius: 99px; background: var(--vl-success); }
.vl-simulation-note {
  color: var(--vl-muted); font-size: .8rem; line-height: 1.55;
  border-top: 1px solid var(--vl-border); margin-top: 1rem; padding: 1rem .2rem 0;
}

.vl-eyebrow {
  color: var(--vl-accent); font-size: .76rem; font-weight: 720;
  letter-spacing: .1em; text-transform: uppercase; margin-bottom: .35rem;
}
.vl-page-subtitle { color: var(--vl-muted); font-size: 1rem; line-height: 1.5; margin: -.05rem 0 1.15rem; }
.vl-section-title { color: var(--vl-text); font-size: 1.2rem; font-weight: 650; letter-spacing: -.02em; }
.vl-section-copy { color: var(--vl-muted); font-size: .9rem; line-height: 1.45; margin-top: .2rem; }

.vl-mode-note {
  display: flex; align-items: center; gap: .7rem; min-height: 2.65rem;
  border: 1px solid var(--vl-border); border-radius: .62rem;
  background: var(--vl-panel); padding: .62rem .85rem; margin: .15rem 0 1.15rem;
  color: var(--vl-muted); font-size: .88rem; line-height: 1.45;
}
.vl-mode-note strong { color: var(--vl-text); font-weight: 630; }
.vl-mode-symbol {
  display: inline-grid; place-items: center; width: 26px; height: 26px; flex: 0 0 26px;
  border-radius: 7px; color: var(--vl-accent); background: var(--vl-accent-soft);
  font-size: .8rem; font-weight: 750;
}
.vl-flash {
  display: flex; align-items: center; gap: .55rem; border: 1px solid var(--vl-border);
  border-radius: .58rem; background: var(--vl-panel); padding: .55rem .75rem;
  color: var(--vl-muted); font-size: .88rem; margin: .2rem 0 .7rem;
}
.vl-flash::before { content: ''; width: 7px; height: 7px; border-radius: 99px; background: currentColor; }
.vl-flash.success { color: var(--vl-success); }
.vl-flash.error { color: var(--vl-danger); }
.vl-flash.warning { color: var(--vl-warning); }
.vl-flash.info { color: var(--vl-blue); }

.vl-kpi-grid {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: .85rem; margin: .2rem 0 1.15rem;
}
.vl-kpi-card {
  min-height: 96px; display: flex; align-items: center; gap: .85rem;
  border: 1px solid var(--vl-border); border-radius: .75rem;
  background: var(--vl-panel); padding: .9rem 1rem;
}
.vl-kpi-icon {
  width: 38px; height: 38px; display: grid; place-items: center; flex: 0 0 38px;
  border-radius: .65rem; color: var(--vl-accent); background: var(--vl-accent-soft);
}
.vl-kpi-icon svg, .vl-inline-icon svg { width: 20px; height: 20px; }
.vl-kpi-card.warning .vl-kpi-icon { color: var(--vl-warning); background: color-mix(in srgb, var(--vl-warning) 14%, transparent); }
.vl-kpi-card.success .vl-kpi-icon { color: var(--vl-success); background: color-mix(in srgb, var(--vl-success) 14%, transparent); }
.vl-kpi-card.info .vl-kpi-icon { color: var(--vl-blue); background: color-mix(in srgb, var(--vl-blue) 14%, transparent); }
.vl-kpi-label { color: var(--vl-muted); font-size: .85rem; line-height: 1.3; }
.vl-kpi-value { color: var(--vl-text); font-size: 1.85rem; font-weight: 680; line-height: 1.1; margin-top: .15rem; }

.vl-panel {
  border: 1px solid var(--vl-border); border-radius: .8rem;
  background: var(--vl-panel); padding: 1.05rem 1.15rem;
}
.vl-panel-head { display: flex; align-items: end; justify-content: space-between; gap: 1rem; margin-bottom: .9rem; }
.vl-count { color: var(--vl-muted); font-size: .85rem; white-space: nowrap; }

[class*="st-key-queue_row_"] {
  border: 0 !important; border-top: 1px solid var(--vl-border) !important;
  border-radius: 0 !important; padding: .42rem .3rem !important;
  background: transparent !important;
}
[class*="st-key-queue_row_"]:hover { background: var(--vl-faint) !important; }
[class*="st-key-queue_row_"] [data-testid="stMarkdownContainer"] p { margin: 0; }
[class*="st-key-queue_row_"] .stButton > button { min-height: 2rem; padding: .25rem .55rem; }
.vl-queue-header {
  display: grid; grid-template-columns: 2.3fr 6fr 2fr 1.7fr 1.65fr .8fr;
  gap: .65rem; padding: .58rem .75rem; border-radius: .55rem;
  background: var(--vl-elevated); color: var(--vl-muted);
  font-size: .74rem; font-weight: 720; letter-spacing: .055em; text-transform: uppercase;
}
.vl-id { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: var(--vl-text); font-size: .9rem; font-weight: 650; }
.vl-subject { color: var(--vl-text); font-size: .92rem; font-weight: 540; line-height: 1.4; }
.vl-cell { color: var(--vl-muted); font-size: .88rem; }

.vl-chip {
  display: inline-flex; align-items: center; gap: .32rem; width: max-content;
  border-radius: 999px; padding: .2rem .55rem; font-size: .78rem; font-weight: 640;
  border: 1px solid var(--vl-border); background: var(--vl-elevated); color: var(--vl-text);
}
.vl-chip.finance { color: var(--vl-accent); background: var(--vl-accent-soft); border-color: transparent; }
.vl-chip.it { color: var(--vl-blue); background: color-mix(in srgb, var(--vl-blue) 14%, transparent); border-color: transparent; }
.vl-chip.success { color: var(--vl-success); background: color-mix(in srgb, var(--vl-success) 13%, transparent); border-color: transparent; }
.vl-chip.warning { color: var(--vl-warning); background: color-mix(in srgb, var(--vl-warning) 13%, transparent); border-color: transparent; }
.vl-chip.danger { color: var(--vl-danger); background: color-mix(in srgb, var(--vl-danger) 12%, transparent); border-color: transparent; }
.vl-chip.info { color: var(--vl-blue); background: color-mix(in srgb, var(--vl-blue) 12%, transparent); border-color: transparent; }
.vl-chip-dot { width: 6px; height: 6px; border-radius: 99px; background: currentColor; }

.vl-case-card {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 1.2rem; align-items: center;
  border: 1px solid var(--vl-border); border-radius: .8rem; background: var(--vl-panel);
  padding: .95rem 1.05rem; margin: .2rem 0 .85rem;
}
.vl-case-main { display: flex; align-items: center; gap: .85rem; min-width: 0; }
.vl-case-icon { width: 44px; height: 44px; display: grid; place-items: center; flex: 0 0 44px; border-radius: .68rem; color: var(--vl-accent); background: var(--vl-accent-soft); }
.vl-case-id { color: var(--vl-text); font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .84rem; font-weight: 670; }
.vl-case-subject { color: var(--vl-text); font-size: 1.18rem; font-weight: 650; letter-spacing: -.02em; line-height: 1.3; margin-top: .14rem; }
.vl-case-meta { color: var(--vl-muted); font-size: .82rem; margin-top: .28rem; }

.vl-recommendation {
  border: 1px solid color-mix(in srgb, var(--vl-accent) 28%, var(--vl-border));
  border-radius: .82rem; background: color-mix(in srgb, var(--vl-accent) 9%, var(--vl-panel));
  padding: 1rem 1.1rem; margin: .65rem 0 .85rem;
}
.vl-recommendation-label { color: var(--vl-accent); font-size: .76rem; font-weight: 750; letter-spacing: .09em; text-transform: uppercase; }
.vl-recommendation-title { color: var(--vl-text); font-size: 1.45rem; font-weight: 690; letter-spacing: -.025em; line-height: 1.25; margin-top: .2rem; }
.vl-recommendation-code { color: var(--vl-muted); font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .78rem; margin-top: .28rem; }
.vl-recommendation-copy { color: var(--vl-muted); font-size: .92rem; line-height: 1.55; margin-top: .45rem; }
.vl-recommendation-meta { display: flex; flex-wrap: wrap; gap: .45rem; justify-content: flex-end; }
.st-key-receipt_recommendation {
  border: 1px solid color-mix(in srgb, var(--vl-accent) 28%, var(--vl-border));
  border-radius: .82rem; background: color-mix(in srgb, var(--vl-accent) 9%, var(--vl-panel));
  padding: .95rem 1.05rem; margin: .65rem 0 .85rem;
}
.st-key-receipt_recommendation .vl-recommendation { border: 0; background: transparent; padding: 0; margin: 0; }
.st-key-receipt_recommendation [data-testid="stHorizontalBlock"] { align-items: center; }

[data-testid="stTabs"] [data-baseweb="tab-list"] { gap: 1.45rem; border-bottom: 1px solid var(--vl-border); }
[data-testid="stTabs"] [data-baseweb="tab"] { padding-left: .1rem; padding-right: .1rem; font-size: .95rem; font-weight: 590; }
[data-testid="stTabs"] [data-baseweb="tab-panel"] { padding-top: 1rem; }

.vl-check-table, .vl-ledger-table { width: 100%; border-collapse: collapse; font-size: .88rem; line-height: 1.45; }
.vl-check-table th, .vl-ledger-table th {
  color: var(--vl-muted); background: var(--vl-elevated); text-align: left;
  font-size: .72rem; letter-spacing: .05em; text-transform: uppercase; padding: .6rem .68rem;
}
.vl-check-table th:first-child, .vl-ledger-table th:first-child { border-radius: .5rem 0 0 .5rem; }
.vl-check-table th:last-child, .vl-ledger-table th:last-child { border-radius: 0 .5rem .5rem 0; }
.vl-check-table td, .vl-ledger-table td { color: var(--vl-muted); border-bottom: 1px solid var(--vl-border); padding: .66rem .68rem; vertical-align: top; }
.vl-check-table td:first-child, .vl-ledger-table td:first-child { color: var(--vl-text); font-weight: 570; }
.vl-status { display: inline-flex; align-items: center; gap: .35rem; font-weight: 650; }
.vl-status::before { content: ''; width: 7px; height: 7px; border-radius: 99px; background: currentColor; }
.vl-status.pass { color: var(--vl-success); }
.vl-status.fail { color: var(--vl-danger); }
.vl-status.blocked { color: var(--vl-warning); }

.vl-coverage-grid, .vl-placeholder-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .58rem; }
.vl-key-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .58rem; }
.vl-mini-stat { border: 1px solid var(--vl-border); border-radius: .62rem; background: var(--vl-elevated); padding: .72rem .78rem; }
.vl-mini-label { color: var(--vl-muted); font-size: .76rem; line-height: 1.3; }
.vl-mini-value { color: var(--vl-text); font-size: 1.18rem; font-weight: 670; margin-top: .18rem; }

.vl-empty { display: grid; place-items: center; text-align: center; min-height: 230px; border: 1px dashed var(--vl-border); border-radius: .85rem; background: var(--vl-panel); padding: 2rem; }
.vl-empty-icon { width: 46px; height: 46px; display: grid; place-items: center; color: var(--vl-accent); background: var(--vl-accent-soft); border-radius: .75rem; margin: 0 auto .8rem; }
.vl-empty-title { color: var(--vl-text); font-size: 1.1rem; font-weight: 650; }
.vl-empty-copy { color: var(--vl-muted); font-size: .9rem; max-width: 540px; line-height: 1.55; margin-top: .4rem; }

.vl-audit-event { display: grid; grid-template-columns: 40px minmax(0, 1fr) auto; gap: .8rem; align-items: start; padding: .8rem .2rem; border-bottom: 1px solid var(--vl-border); }
.vl-audit-icon { width: 34px; height: 34px; display: grid; place-items: center; color: var(--vl-accent); background: var(--vl-accent-soft); border-radius: .55rem; font-size: .82rem; font-weight: 700; }
.vl-audit-title { color: var(--vl-text); font-size: .95rem; font-weight: 620; }
.vl-audit-detail { color: var(--vl-muted); font-size: .82rem; line-height: 1.5; margin-top: .24rem; }
.vl-audit-time { color: var(--vl-muted); font-size: .76rem; white-space: nowrap; }

.st-key-vl_approve_action .stButton > button { min-height: 2.65rem; font-weight: 680; }
.st-key-vl_reject_action .stButton > button { min-height: 2.65rem; font-weight: 650; border-color: color-mix(in srgb, var(--vl-danger) 48%, var(--vl-border)); color: var(--vl-danger); }

@media (max-width: 1050px) {
  .vl-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .vl-queue-header { display: none; }
  .vl-coverage-grid, .vl-placeholder-grid, .vl-key-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 760px) {
  .block-container { padding-left: 1rem; padding-right: 1rem; }
  .vl-kpi-grid { grid-template-columns: 1fr; }
  .vl-case-card { grid-template-columns: 1fr; }
}
</style>
"""


_ICONS = {
    "layers": """<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-9 5 9 5 9-5-9-5Z"/><path d="m3 12 9 5 9-5"/><path d="m3 16 9 5 9-5"/></svg>""",
    "clock": """<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>""",
    "check": """<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="m8 12 2.7 2.7L16.5 9"/></svg>""",
    "inbox": """<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4h16l2 10v5H2v-5L4 4Z"/><path d="M2 14h5l2 3h6l2-3h5"/></svg>""",
    "document": """<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 2h9l4 4v16H6V2Z"/><path d="M14 2v5h5M9 12h6M9 16h6"/></svg>""",
    "empty": """<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5h16v14H4z"/><path d="m4 9 8 5 8-5"/></svg>""",
}


def _escape(value: Any) -> str:
    """Escape a presentation value before inserting it into static HTML."""
    return html.escape(str(value), quote=True)


# Markdown-significant inline characters encoded as numeric HTML entities. Unlike
# backslash-escaping, an entity cannot form a link/image/code-span/emphasis in a
# Markdown-parsed zone (the parser sees literal ``&#91;`` not ``[``), yet renders
# as the plain character (entity-decoded) in BOTH a Markdown and a raw-HTML-block
# zone — with no visible backslash. So it is safe wherever an untrusted value is
# placed into any ``st.markdown``/``st.caption`` body, inline or inside our HTML.
_MD_INLINE_ENTITIES = {
    "[": "&#91;",
    "]": "&#93;",
    "(": "&#40;",
    ")": "&#41;",
    "`": "&#96;",
    "!": "&#33;",
    "*": "&#42;",
    "_": "&#95;",
    "~": "&#126;",
    "|": "&#124;",
}


def _safe_inline(value: Any) -> str:
    """Neutralise an untrusted value for ANY Markdown/HTML presentation sink (M4).

    HTML-escapes ``< > & " '`` (so no raw HTML tag) *and* entity-encodes every
    Markdown-significant inline character (so no link, image, code span or
    emphasis can form), while still rendering as the literal characters with no
    backslash artefact in either a Markdown or a raw-HTML context.
    """
    escaped = html.escape(str(value), quote=True)
    return "".join(_MD_INLINE_ENTITIES.get(ch, ch) for ch in escaped)


def _safe_id(value: Any) -> str:
    """An untrusted identifier as an inert, monospaced literal (M4).

    Never interpolated into a Markdown backtick code span (a backtick in the
    value could break out); rendered as a neutralised ``.vl-id`` span instead, so
    hostile identifiers cannot inject links, images, formatting or HTML.
    """
    return f'<span class="vl-id">{_safe_inline(value)}</span>'


# Allowlisted, bounded presentation of one observed tool invocation (M2). The
# frozen spec requires the Execution tab to render "tool names, duration,
# arguments/results safely rendered"; this DTO is that safe boundary. It copies
# ONLY the named, non-sensitive observable fields produced by the agent's own
# allowlisted trace summaries (``_trace_args`` / ``_trace_detail`` in agent.py):
# structured identifiers, enums and counts. Raw provider payloads, credentials,
# arbitrary record fields and the model's free-text summary/draft are never
# included, and every string is length-bounded. This is also the presentation
# boundary the future v1.2 privacy/replay trace contract aligns with.
_EXECUTION_DETAIL_MAX = 160


def _bounded(value: Any) -> str:
    text = str(value or "")
    if len(text) > _EXECUTION_DETAIL_MAX:
        text = text[: _EXECUTION_DETAIL_MAX - 1] + "…"
    return text


# The model can invoke an unrecognised tool, in which case the trace's tool name
# is attacker-controlled; only a real tool name is ever displayed, never that raw
# string. The agent-side summaries guarantee args/result/error_code carry no
# attacker-controlled text, so this is the only field needing name sanitisation.
_UNRECOGNISED_TOOL = "(unrecognised tool)"


@dataclass(frozen=True)
class SafeToolEvent:
    index: int
    tool: str
    ok: bool
    duration_ms: float
    error_code: str
    arguments: str
    result: str

    @classmethod
    def from_trace(cls, trace: Any) -> SafeToolEvent:
        name = str(trace.tool)
        return cls(
            index=int(trace.index),
            tool=name if name in TOOL_NAMES else _UNRECOGNISED_TOOL,
            ok=bool(trace.ok),
            duration_ms=round(float(trace.duration_ms), 1),
            error_code=_bounded(trace.error_code),
            arguments=_bounded(getattr(trace, "args", None)),
            result=_bounded(trace.detail),
        )


def _icon(name: str) -> str:
    return _ICONS[name]


def _chip(label: str, tone: str = "") -> str:
    # ``tone`` is always a trusted internal token; ``label`` may be an untrusted
    # record value (e.g. a department), so it is fully neutralised (M4).
    return (
        f'<span class="vl-chip {_escape(tone)}">'
        f'<span class="vl-chip-dot"></span>{_safe_inline(label)}</span>'
    )


# --------------------------------------------------------------------------- #
# Investigator selection (sample orchestration lives in veylattice.sampling)
# --------------------------------------------------------------------------- #


class _DisabledInvestigator:
    """Placeholder used when investigation is not available in the current mode
    (replay with no captured traces, or live without a configured key). The UI
    disables the investigate control in these modes, so this is never invoked; if
    it ever were, it fails loudly rather than fabricating a run."""

    def investigate(self, request_id: str, *, run_id: str) -> InvestigationResult:
        raise RuntimeError("investigation is not available in the current run mode")


# --------------------------------------------------------------------------- #
# Service construction (cached across reruns)
# --------------------------------------------------------------------------- #


@dataclass
class AppContext:
    service: InvestigationService
    repository: FixtureRepository
    mode: str
    model: str
    investigation_enabled: bool
    investigation_disabled_reason: str
    live: bool
    lock: threading.Lock


def _open_runtime_connection(db_path: Path | str):
    """Open the runtime database for Streamlit use.

    Streamlit runs each rerun on a worker thread, so the long-lived connection
    must allow cross-thread access (``check_same_thread=False``); all service
    access is additionally serialised behind a lock. The safe open/verify policy
    is delegated to the accepted ``open_database`` by first letting it
    verify/initialise the file, then reopening it for shared use. An empty or
    legacy database is verified exactly as the backend requires; a foreign or
    incompatible database is rejected there before any write.
    """
    # ``open_database`` performs the authoritative verify-before-write / safe-init
    # policy. For an in-memory database the same connection must be kept.
    if str(db_path) == ":memory:":
        return open_database(":memory:")
    verified = open_database(db_path)
    verified.close()  # it is now a verified, stamped Veylattice database on disk
    import sqlite3

    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


_LIVE_KEY_MISSING_REASON = (
    "Live mode requires ANTHROPIC_API_KEY in the environment or the application .env."
)
_REPLAY_EMPTY_REASON = (
    "Replay mode shows previously captured traces. No sanitised traces are "
    "bundled yet, so there is nothing to replay."
)


def _select_investigator(
    mode: str,
    repository: FixtureRepository,
    *,
    model: str,
    resolve_key=config.resolve_api_key,
    build_transport=build_live_transport,
) -> tuple[Any, bool, str]:
    """Pick the investigator for ``mode`` and report (investigator, enabled, reason).

    Live availability and the live transport's key are both taken from the **one**
    ``resolve_key`` resolver (H1), so the availability check and transport
    construction can never disagree. ``resolve_key``/``build_transport`` are
    injectable for offline tests with fake credentials and a fake transport.
    """
    if mode == "sample":
        return SampleInvestigator(repository), True, ""
    if mode == "replay":
        return _DisabledInvestigator(), False, _REPLAY_EMPTY_REASON
    # live
    key = resolve_key()
    if not key:
        return _DisabledInvestigator(), False, _LIVE_KEY_MISSING_REASON
    transport = build_transport(key, model=model)
    # Always-on live privacy boundary: the investigator shares the transport's own
    # last-outbound gate + per-run alias map, so projection/aliasing/gate can never
    # disagree with the transport (PRIVACY §5; ARCHITECTURE §4.9). ``require_gate``
    # makes a gateless transport fail closed (PRIVACY_BLOCKED, zero calls).
    gate, factory = live_privacy_wiring(transport)
    return (
        Investigator(
            transport,
            repository,
            model=model,
            alias_map_factory=factory,
            gate=gate,
            require_gate=True,
        ),
        True,
        "",
    )


@st.cache_resource(show_spinner=False)
def _build_context(mode: str, model: str, db_path_str: str, has_key: bool) -> AppContext:
    # ``has_key`` participates only in the cache key (so the context rebuilds when
    # key availability changes); the raw key is never a cache argument. The actual
    # resolution happens inside ``_select_investigator`` via the one resolver.
    repository = FixtureRepository()
    conn = _open_runtime_connection(db_path_str)
    investigator, enabled, reason = _select_investigator(mode, repository, model=model)
    service = InvestigationService(conn, repository, investigator, mode=mode)
    return AppContext(
        service=service,
        repository=repository,
        mode=mode,
        model=model,
        investigation_enabled=enabled,
        investigation_disabled_reason=reason,
        live=mode == "live",
        lock=threading.Lock(),
    )


def _get_context() -> AppContext:
    settings = config.load_settings()
    # Availability uses the one authoritative resolver (H1), consistent with the
    # value the transport will use inside ``_select_investigator``.
    return _build_context(
        settings.mode,
        settings.anthropic_model,
        str(settings.db_path),
        config.api_key_available(),
    )


# --------------------------------------------------------------------------- #
# Small render helpers
# --------------------------------------------------------------------------- #


def _state_badge(state: RequestState) -> None:
    st.badge(REQUEST_STATE_LABELS[state], color=REQUEST_STATE_COLOR[state])


def _mode_banner(ctx: AppContext) -> None:
    """Render a compact, unambiguous mode notice without dominating the page."""
    if ctx.mode == "live":
        label = "Live mode"
        detail = (
            f"Uses {ctx.model} and can incur real API cost. "
            "A call starts only after explicit confirmation."
        )
    elif ctx.mode == "replay":
        label = "Replay mode"
        detail = "Previously captured sanitised traces only; no fresh model execution."
    else:
        label = "Synthetic sample"
        detail = (
            "Deterministic fixture results with illustrative narrative; no live model is called."
        )
    st.markdown(
        f"""
        <div class="vl-mode-note">
          <span class="vl-mode-symbol">{_escape(label[0])}</span>
          <span><strong>{_escape(label)}</strong> &nbsp; {_escape(detail)}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _pop_flash() -> None:
    flash = st.session_state.pop("flash", None)
    if not flash:
        return
    level, text = flash
    tone = level if level in {"success", "error", "warning", "info"} else "info"
    st.markdown(
        f'<div class="vl-flash {_escape(tone)}">{_escape(text)}</div>',
        unsafe_allow_html=True,
    )


def _display_evidence(ctx: AppContext, request_id: str) -> FinanceEvidence | ItEvidence | None:
    """Scoped typed evidence for display only, via the narrow service accessor."""
    return ctx.service.case_evidence(request_id)


# --------------------------------------------------------------------------- #
# Sidebar
# --------------------------------------------------------------------------- #


def _render_sidebar(ctx: AppContext) -> str:
    with st.sidebar:
        st.markdown(
            f"""
            <div class="vl-brand">
              <div class="vl-brand-mark" aria-hidden="true"><span></span><span></span><span></span></div>
              <div>
                <div class="vl-wordmark">{_escape(APP_NAME)}</div>
                <div class="vl-tagline">{_escape(APP_TAGLINE)}</div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.divider()

        st.markdown('<div class="vl-sidebar-label">Workspace</div>', unsafe_allow_html=True)
        view = st.session_state.get("nav_view", "Requests")
        nav_items = (
            ("Requests", ":material/inbox:"),
            ("Audit trail", ":material/history:"),
            ("Evaluation", ":material/monitoring:"),
        )
        for label, icon in nav_items:
            if st.button(
                label,
                icon=icon,
                type="primary" if view == label else "tertiary",
                use_container_width=True,
                key=f"nav_{label.lower().replace(' ', '_')}",
            ):
                st.session_state["nav_view"] = label
                # Sidebar navigation always leaves any open case workspace, so
                # pressing "Requests" from inside a ticket returns to the main
                # request queue (not back into the case it was last viewing).
                st.session_state.pop("selected_request", None)
                st.rerun()

        st.divider()
        st.markdown('<div class="vl-sidebar-label">Environment</div>', unsafe_allow_html=True)
        st.markdown(
            f"""
            <div class="vl-sidebar-meta">
              <div class="vl-sidebar-row"><span class="vl-sidebar-dot"></span>Local workspace</div>
              <div class="vl-sidebar-row"><span class="vl-chip {_escape(ctx.mode)}">{_escape(MODE_LABELS[ctx.mode])}</span></div>
            </div>
            <div class="vl-simulation-note">
              All data and actions are synthetic. Approved next steps are simulated and
              never externally executed.<br><br>
              Theme: menu &rarr; Settings &rarr; Appearance.
            </div>
            """,
            unsafe_allow_html=True,
        )
    return view


# --------------------------------------------------------------------------- #
# Requests view
# --------------------------------------------------------------------------- #


def _render_requests(ctx: AppContext) -> None:
    selected = st.session_state.get("selected_request")
    if selected:
        _render_case_workspace(ctx, selected)
        return

    st.markdown('<div class="vl-eyebrow">Operations workspace</div>', unsafe_allow_html=True)
    st.title("Requests")
    st.markdown(
        '<div class="vl-page-subtitle">Investigate, review and resolve business requests.</div>',
        unsafe_allow_html=True,
    )
    _mode_banner(ctx)

    requests = ctx.service.list_requests()
    states = {r.request_id: ctx.service.request_state(r.request_id) for r in requests}

    # Actual counts per state.
    counts: dict[RequestState, int] = {}
    for state in states.values():
        counts[state] = counts.get(state, 0) + 1
    cards = (
        ("layers", "Total requests", len(requests), ""),
        ("clock", "Awaiting review", counts.get(RequestState.AWAITING_REVIEW, 0), "warning"),
        ("check", "Resolved", counts.get(RequestState.RESOLVED, 0), "success"),
        ("inbox", "New requests", counts.get(RequestState.NEW, 0), "info"),
    )
    card_html = "".join(
        (
            f'<div class="vl-kpi-card {_escape(tone)}">'
            f'<div class="vl-kpi-icon">{_icon(icon_name)}</div>'
            f'<div><div class="vl-kpi-label">{_escape(label)}</div>'
            f'<div class="vl-kpi-value">{value}</div></div></div>'
        )
        for icon_name, label, value, tone in cards
    )
    st.markdown(f'<div class="vl-kpi-grid">{card_html}</div>', unsafe_allow_html=True)

    with st.container(border=True, key="investigation_queue"):
        st.markdown(
            """
            <div class="vl-panel-head">
              <div>
                <div class="vl-section-title">Investigation queue</div>
                <div class="vl-section-copy">Select a case to open its investigation workspace.</div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        qcol, fcol, scol = st.columns([2.2, 1, 1])
        query = qcol.text_input(
            "Search",
            placeholder="Search ID or subject",
            key="filter_query",
        )
        departments = sorted({r.department for r in requests})
        dept = fcol.selectbox("Department", ["All", *departments], key="filter_dept")
        status_options = ["All", *[REQUEST_STATE_LABELS[s] for s in RequestState]]
        status = scol.selectbox("Status", status_options, key="filter_status")

        filtered = []
        normalised_query = query.strip().casefold()
        for request in requests:
            state = states[request.request_id]
            if dept != "All" and request.department != dept:
                continue
            if status != "All" and REQUEST_STATE_LABELS[state] != status:
                continue
            haystack = f"{request.request_id} {request.subject}".casefold()
            if normalised_query and normalised_query not in haystack:
                continue
            filtered.append((request, state))

        st.markdown(
            f'<div class="vl-count">{len(filtered)} of {len(requests)} requests</div>',
            unsafe_allow_html=True,
        )

        if not filtered:
            st.markdown(
                f"""
                <div class="vl-empty">
                  <div><div class="vl-empty-icon">{_icon("empty")}</div>
                  <div class="vl-empty-title">No matching requests</div>
                  <div class="vl-empty-copy">Adjust the search or filters to restore the queue.</div></div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            return

        st.markdown(
            """
            <div class="vl-queue-header">
              <span>ID</span><span>Subject</span><span>Department</span>
              <span>Workflow</span><span>State</span><span></span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        for request, state in filtered:
            safe_key = request.request_id.lower().replace("-", "_")
            with st.container(key=f"queue_row_{safe_key}"):
                id_col, subject_col, dept_col, workflow_col, state_col, open_col = st.columns(
                    [2.3, 6, 2, 1.7, 1.65, 1.05], vertical_alignment="center"
                )
                id_col.markdown(
                    f'<span class="vl-id">{_safe_inline(request.request_id)}</span>',
                    unsafe_allow_html=True,
                )
                subject_col.markdown(
                    f'<span class="vl-subject">{_safe_inline(request.subject)}</span>',
                    unsafe_allow_html=True,
                )
                dept_col.markdown(
                    _chip(
                        request.department,
                        "finance" if request.workflow.value == "finance" else "it",
                    ),
                    unsafe_allow_html=True,
                )
                workflow_col.markdown(
                    f'<span class="vl-cell">{_escape(request.workflow.value)}</span>',
                    unsafe_allow_html=True,
                )
                state_tone = {
                    RequestState.AWAITING_REVIEW: "warning",
                    RequestState.RESOLVED: "success",
                    RequestState.REJECTED: "danger",
                    RequestState.FAILED: "danger",
                    RequestState.INVESTIGATING: "info",
                }.get(state, "")
                state_col.markdown(
                    _chip(REQUEST_STATE_LABELS[state], state_tone), unsafe_allow_html=True
                )
                if open_col.button(
                    "Open",
                    icon=":material/chevron_right:",
                    type="tertiary",
                    key=f"open_{request.request_id}",
                ):
                    st.session_state["selected_request"] = request.request_id
                    st.rerun()


# --------------------------------------------------------------------------- #
# Case workspace
# --------------------------------------------------------------------------- #


def _render_case_workspace(ctx: AppContext, request_id: str) -> None:
    try:
        request = ctx.service.get_request(request_id)
    except Exception:
        st.session_state.pop("selected_request", None)
        st.rerun()
        return

    state = ctx.service.request_state(request_id)
    receipt = None
    if state in (RequestState.AWAITING_REVIEW, RequestState.RESOLVED, RequestState.REJECTED):
        receipt = ctx.service.final_receipt(request_id)

    # Compact breadcrumb + back navigation.
    bcol, crumb_col = st.columns([1, 8], vertical_alignment="center")
    if bcol.button(
        "Requests",
        icon=":material/arrow_back:",
        type="tertiary",
        key="back_requests",
    ):
        st.session_state.pop("selected_request", None)
        st.rerun()
    crumb_col.markdown(
        f'<span class="vl-cell">Requests &nbsp;/&nbsp; {_safe_inline(request_id)}</span>',
        unsafe_allow_html=True,
    )

    st.markdown(
        '<div class="vl-eyebrow">Verified operations record</div>'
        if receipt is not None
        else '<div class="vl-eyebrow">Case workspace</div>',
        unsafe_allow_html=True,
    )
    st.title("Decision Receipt" if receipt is not None else "Request investigation")
    st.markdown(
        '<div class="vl-page-subtitle">Evidence-linked policy analysis and human authorisation.</div>'
        if receipt is not None
        else '<div class="vl-page-subtitle">Review the request context and begin a controlled investigation.</div>',
        unsafe_allow_html=True,
    )

    state_tone = {
        RequestState.AWAITING_REVIEW: "warning",
        RequestState.RESOLVED: "success",
        RequestState.REJECTED: "danger",
        RequestState.FAILED: "danger",
        RequestState.INVESTIGATING: "info",
    }.get(state, "")
    workflow_tone = "finance" if request.workflow.value == "finance" else "it"
    st.markdown(
        f"""
        <div class="vl-case-card">
          <div class="vl-case-main">
            <div class="vl-case-icon">{_icon("document")}</div>
            <div>
              <div class="vl-case-id">{_safe_inline(request_id)}</div>
              <div class="vl-case-subject">{_safe_inline(request.subject)}</div>
              <div class="vl-case-meta">{_safe_inline(request.department)} &nbsp;&middot;&nbsp; {_escape(request.workflow.value)} workflow</div>
            </div>
          </div>
          <div>{_chip(REQUEST_STATE_LABELS[state], state_tone)} {_chip(request.department, workflow_tone)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    _pop_flash()

    # The untrusted request text, clearly fenced as data.
    with st.expander("Request text (untrusted submitter input)", expanded=False):
        st.caption(
            "Treated as untrusted data. It never changes the policy outcome or the "
            "tools the agent may use."
        )
        st.code(request.request_text, language=None, wrap_lines=True)

    # Lifecycle controls + receipt per state.
    if state in (RequestState.NEW, RequestState.FAILED):
        _render_investigate_controls(ctx, request_id, state)
    elif state == RequestState.INVESTIGATING:
        st.warning(
            "An investigation is in progress for this request.",
            icon=":material/hourglass_top:",
        )
    else:
        # AWAITING_REVIEW / RESOLVED / REJECTED all have a completed run + receipt.
        if receipt is None:
            st.warning("No Decision Receipt is available for this request yet.")
            return
        result = st.session_state.get("results", {}).get(receipt.run_id)
        _render_receipt(ctx, request_id, state, receipt, result)


def _render_investigate_controls(ctx: AppContext, request_id: str, state: RequestState) -> None:
    if state == RequestState.FAILED:
        st.error(
            "The previous investigation failed. You can retry it (a new run is created).",
            icon=":material/error:",
        )
        last = _last_failure_reason(ctx, request_id)
        if last:
            st.caption(f"Last failure: {_safe_id(last)}", unsafe_allow_html=True)
        label = "Retry investigation"
    else:
        st.write("This request has not been investigated yet.")
        label = "Investigate"

    if not ctx.investigation_enabled:
        st.button(label, disabled=True)
        st.info(ctx.investigation_disabled_reason, icon=":material/info:")
        return

    if ctx.live:
        _render_live_investigate(ctx, request_id)
    elif st.button(label, type="primary", key=f"investigate_{request_id}"):
        _run_investigation(ctx, request_id)


def _render_live_investigate(ctx: AppContext, request_id: str) -> None:
    st.warning(
        "This will make a **real, paid** API call through the accepted agent loop.",
        icon=":material/payments:",
    )
    confirmed = st.checkbox(
        "I authorise one live, paid model investigation for this request.",
        key=f"confirm_live_{request_id}",
    )
    if st.button(
        "Run live investigation",
        type="primary",
        disabled=not confirmed,
        key=f"live_investigate_{request_id}",
    ):
        _run_investigation(ctx, request_id)


def _run_investigation(ctx: AppContext, request_id: str) -> None:
    """Run exactly one investigation. Button-gated and serialised, so a Streamlit
    rerun can neither trigger nor duplicate a (possibly paid) call."""
    with ctx.lock:
        try:
            with st.spinner("Investigating…"):
                result = ctx.service.start_investigation(request_id)
        except ServiceError as exc:
            st.session_state["flash"] = ("error", f"Could not start investigation: {exc}")
            st.rerun()
            return
        except Exception as exc:  # pragma: no cover - defensive; surfaced, not swallowed
            st.session_state["flash"] = ("error", f"Investigation error: {exc}")
            st.rerun()
            return
    st.session_state.setdefault("results", {})[result.run_id] = result
    if result.succeeded:
        st.session_state["flash"] = ("success", "Investigation complete — awaiting review.")
    else:
        reason = result.failure.reason.value if result.failure else "unknown"
        st.session_state["flash"] = ("error", f"Investigation failed: {reason}.")
    st.rerun()


def _last_failure_reason(ctx: AppContext, request_id: str) -> str | None:
    events = ctx.service.audit_trail(request_id=request_id)
    for event in reversed(events):
        if event.event_type == audit.EVENT_INVESTIGATION_FAILED:
            detail = event.detail_data() or {}
            return detail.get("reason")
    return None


# --------------------------------------------------------------------------- #
# Decision Receipt (the central feature)
# --------------------------------------------------------------------------- #


def _render_receipt(
    ctx: AppContext,
    request_id: str,
    state: RequestState,
    receipt: DecisionReceipt,
    result: InvestigationResult | None,
) -> None:
    # Run provenance is the *run's own* recorded mode, not the app's current mode
    # (H2); legacy runs report "unknown" and are never relabelled. Verification is
    # re-checked live against the authoritative evidence before we ever show
    # "Verified" (M1).
    provenance = ctx.service.run_provenance(receipt.run_id) if receipt.run_id else UNKNOWN_MODE
    verified = ctx.service.verify_current_receipt(request_id)

    with st.container(key="receipt_recommendation"):
        rcol, mcol = st.columns([2.35, 1], vertical_alignment="center")
        with rcol:
            # Model-written prose is rendered as inert literal text (M4).
            st.markdown(
                f"""
                <div class="vl-recommendation">
                  <div class="vl-recommendation-label">Recommendation</div>
                  <div class="vl-recommendation-title">{_escape(OUTCOME_LABELS[receipt.allowed_outcome])}</div>
                  <div class="vl-recommendation-code">{_escape(receipt.allowed_outcome.value)}</div>
                  <div class="vl-recommendation-copy">{_safe_inline(receipt.summary or "No narrative summary provided.")}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with mcol:
            proposed = (
                OUTCOME_LABELS[receipt.proposed_action]
                if receipt.proposed_action is not None
                else "No proposed action"
            )
            match_tone = (
                "success" if receipt.proposed_action == receipt.allowed_outcome else "danger"
            )
            verified_chip = (
                _chip("Verified", "success") if verified else _chip("Unverified", "danger")
            )
            prov_label = MODE_LABELS.get(provenance, "Unknown provenance")
            prov_chip = _chip(prov_label, "info" if provenance != "live" else "success")
            st.markdown(
                f"""
                <div class="vl-recommendation-meta">
                  {verified_chip}
                  {prov_chip}
                </div>
                <div class="vl-section-copy" style="text-align:right;margin-top:.65rem">Proposed action</div>
                <div style="text-align:right;margin-top:.3rem">{_chip(proposed, match_tone)}</div>
                """,
                unsafe_allow_html=True,
            )
            if not verified:
                st.caption(
                    "This persisted receipt did not re-verify against the authoritative "
                    "evidence and is not shown as verified."
                )

        if state == RequestState.AWAITING_REVIEW:
            _render_review_controls(ctx, request_id, receipt)
        else:
            _render_decision_summary(ctx, request_id, state, receipt)

    overview, evidence_tab, execution = st.tabs(["Overview", "Evidence", "Execution"])
    with overview:
        _render_receipt_overview(ctx, receipt)
    with evidence_tab:
        _render_receipt_evidence(ctx, request_id, receipt)
    with execution:
        _render_receipt_execution(ctx, request_id, receipt, result, provenance)


def _render_receipt_overview(ctx: AppContext, receipt: DecisionReceipt) -> None:
    left, right = st.columns([1.65, 1], gap="large")
    with left:
        st.markdown(
            f"""
            <div class="vl-panel-head">
              <div><div class="vl-section-title">Policy checks</div>
              <div class="vl-section-copy">{_escape(receipt.policy_id)} &middot; version {_escape(receipt.policy_version)}</div></div>
              <div>{_chip("Blocked is never a pass", "info")}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        rows = []
        for check in receipt.checks:
            status_class = check.status.value
            observed = check.observed or "—"
            expected = check.expected or "—"
            refs = ", ".join(check.evidence_refs) or check.policy_reference
            rows.append(
                "<tr>"
                f"<td>{_escape(check.label)}<div class='vl-mini-label'>{_escape(check.check_id)}</div></td>"
                f"<td><span class='vl-status {_escape(status_class)}'>{_escape(CHECK_STATUS_LABEL[check.status])}</span></td>"
                f"<td>{_safe_inline(observed)}</td><td>{_safe_inline(expected)}</td>"
                f"<td>{_safe_inline(refs)}</td></tr>"
            )
        st.markdown(
            """
            <table class="vl-check-table"><thead><tr>
              <th>Check</th><th>Status</th><th>Observed</th><th>Expected</th><th>Reference</th>
            </tr></thead><tbody>
            """
            + "".join(rows)
            + "</tbody></table>",
            unsafe_allow_html=True,
        )

    with right:
        _render_key_details(ctx, receipt)
        cov = receipt.coverage
        coverage_items = (
            ("Passed", cov.passed),
            ("Failed", cov.failed),
            ("Blocked", cov.blocked),
            ("Accounted", f"{cov.accounted_for} / {cov.required}"),
        )
        coverage_html = "".join(
            f'<div class="vl-mini-stat"><div class="vl-mini-label">{_escape(label)}</div>'
            f'<div class="vl-mini-value">{_escape(value)}</div></div>'
            for label, value in coverage_items
        )
        st.markdown(
            f'<div class="vl-section-title" style="margin:.9rem 0 .5rem">Policy coverage</div>'
            f'<div class="vl-coverage-grid">{coverage_html}</div>',
            unsafe_allow_html=True,
        )
        coverage_message = (
            "Full coverage. Every required check is accounted for."
            if cov.complete
            else "Incomplete coverage. Not all required checks are accounted for."
        )
        st.caption(coverage_message + " Blocked checks are never counted as passes.")

        with st.container(border=True):
            st.markdown("**AI summary** · reviewable content")
            # Model prose is rendered as literal text (never interpreted as
            # Markdown/HTML), so hostile links/images/formatting cannot fire (M4).
            st.text(receipt.summary or "No summary provided.")

        with st.container(border=True):
            st.markdown("**AI draft** · review before any simulated send")
            st.text_area(
                "Communication draft",
                value=receipt.communication_draft or "",
                height=108,
                disabled=True,
                label_visibility="collapsed",
            )
            st.caption("Never sent automatically.")

        with st.expander("Provenance & versions", expanded=False):
            st.caption(f"Run ID: {_safe_id(receipt.run_id or '—')}", unsafe_allow_html=True)
            st.caption(
                f"Fixture version: {_safe_id(receipt.fixture_version)}", unsafe_allow_html=True
            )
            st.caption(
                f"Policy content hash: {_safe_id(receipt.policy_content_hash)} · "
                f"semantic version: {_safe_id(receipt.policy_version)}",
                unsafe_allow_html=True,
            )
            if receipt.audit_event_ids:
                st.caption(
                    "Audit events: " + ", ".join(f"#{eid}" for eid in receipt.audit_event_ids)
                )


def _render_key_details(ctx: AppContext, receipt: DecisionReceipt) -> None:
    """Render trusted, deterministic case facts as a compact desktop summary."""
    request = ctx.service.get_request(receipt.request_id)
    evidence = _display_evidence(ctx, receipt.request_id)
    details: list[tuple[str, str]] = []
    if (
        receipt.workflow.value == "finance"
        and request.finance_inputs is not None
        and hasattr(evidence, "purchase_order")
    ):
        invoice_amount = request.finance_inputs.amount_minor
        po_amount = evidence.purchase_order.amount_minor if evidence.purchase_order else None
        discrepancy = invoice_amount - po_amount if po_amount is not None else None
        currency = request.finance_inputs.currency
        details = [
            ("Invoice amount", f"{invoice_amount / 100:,.2f} {currency}"),
            (
                "Purchase order",
                f"{po_amount / 100:,.2f} {currency}" if po_amount is not None else "Not found",
            ),
            (
                "Discrepancy",
                f"{discrepancy / 100:,.2f} {currency}" if discrepancy is not None else "—",
            ),
        ]
    elif receipt.workflow.value == "it" and hasattr(evidence, "employee"):
        details = [
            ("Employee", evidence.employee.employee_id if evidence.employee else "Not found"),
            ("Software", evidence.software.name if evidence.software else "Not found"),
            (
                "Available seats",
                str(evidence.licence.available_seats)
                if evidence.licence is not None
                else "No record",
            ),
        ]

    if not details:
        return
    detail_html = "".join(
        f'<div class="vl-mini-stat"><div class="vl-mini-label">{_escape(label)}</div>'
        f'<div class="vl-mini-value">{_safe_inline(value)}</div></div>'
        for label, value in details
    )
    st.markdown(
        '<div class="vl-section-title" style="margin-bottom:.5rem">Key details</div>'
        f'<div class="vl-key-grid">{detail_html}</div>',
        unsafe_allow_html=True,
    )


def _render_receipt_evidence(ctx: AppContext, request_id: str, receipt: DecisionReceipt) -> None:
    st.markdown(
        """
        <div class="vl-panel-head">
          <div><div class="vl-section-title">Scoped evidence</div>
          <div class="vl-section-copy">Authoritative records retrieved for this request only.</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    evidence = _display_evidence(ctx, request_id)
    if evidence is None:
        st.warning("Scoped evidence could not be loaded for this request.")
        return

    if receipt.workflow.value == "finance" and hasattr(evidence, "supplier"):
        _render_finance_records(evidence)
    else:
        _render_it_records(evidence)

    st.markdown(
        '<div class="vl-section-title" style="margin:1rem 0 .15rem">Retrieval ledger</div>'
        '<div class="vl-section-copy" style="margin-bottom:.65rem">Every scoped lookup, including negative lookups.</div>',
        unsafe_allow_html=True,
    )
    ledger_rows = []
    for entry in receipt.evidence:
        tone = {
            "retrieved": "pass",
            "absent": "fail",
            "no_reference": "blocked",
            "not_requested": "blocked",
        }.get(entry.status.value, "")
        ledger_rows.append(
            "<tr>"
            f"<td>{_safe_inline(entry.record_type)}</td>"
            f"<td><span class='vl-id'>{_safe_inline(entry.record_id or '—')}</span></td>"
            f"<td><span class='vl-status {_escape(tone)}'>{_escape(entry.status.value)}</span></td>"
            f"<td>{_escape(entry.source)}</td><td>{_safe_inline(entry.detail or '—')}</td></tr>"
        )
    st.markdown(
        """
        <table class="vl-ledger-table"><thead><tr>
          <th>Record type</th><th>Record ID</th><th>Status</th><th>Source</th><th>Detail</th>
        </tr></thead><tbody>
        """
        + "".join(ledger_rows)
        + "</tbody></table>",
        unsafe_allow_html=True,
    )
    st.caption(
        "`retrieved` = found · `absent` = looked up, none found · "
        "`no_reference` = none supplied · `not_requested` = required but not attempted."
    )


def _render_finance_records(evidence: FinanceEvidence) -> None:
    scol, pcol = st.columns(2)
    with scol:
        st.caption("Supplier")
        if evidence.supplier is not None:
            s = evidence.supplier
            st.markdown(
                f"**{_safe_inline(s.name)}** · {_safe_id(s.supplier_id)}",
                unsafe_allow_html=True,
            )
            st.badge(s.status, color="green" if s.status == "active" else "red")
        else:
            st.markdown(":red[Not found]")
    with pcol:
        st.caption("Purchase order")
        if evidence.purchase_order is not None:
            po = evidence.purchase_order
            st.markdown(f"**{_safe_id(po.purchase_order_id)}**", unsafe_allow_html=True)
            st.caption(
                f"Supplier {_safe_id(po.supplier_id)} · "
                f"{po.amount_minor / 100:,.2f} {_safe_inline(po.currency)}",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(":orange[No purchase order]")

    st.write("")
    st.caption("Invoice history (scoped to supplier)")
    if evidence.invoice_history:
        st.dataframe(
            [
                {
                    "Invoice": h.invoice_id,
                    "Supplier": h.supplier_id,
                    "Amount": f"{h.amount_minor / 100:,.2f} {h.currency}",
                    "Status": h.status,
                }
                for h in evidence.invoice_history
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("No prior invoices found for this supplier.")


def _render_it_records(evidence: ItEvidence) -> None:
    ecol, scol = st.columns(2)
    with ecol:
        st.caption("Employee")
        if evidence.employee is not None:
            e = evidence.employee
            st.markdown(
                f"**{_safe_inline(e.name)}** · {_safe_id(e.employee_id)}",
                unsafe_allow_html=True,
            )
            st.badge(e.status, color="green" if e.status == "active" else "red")
            st.caption(
                f"Role: {_safe_inline(e.role)} · Manager: {_safe_id(e.manager_id or '—')}",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(":red[Not found]")
    with scol:
        st.caption("Software")
        if evidence.software is not None:
            sw = evidence.software
            st.markdown(
                f"**{_safe_inline(sw.name)}** · {_safe_id(sw.software_id)}",
                unsafe_allow_html=True,
            )
            st.badge(
                "approved" if sw.approved else "not approved",
                color="green" if sw.approved else "red",
            )
            st.caption(
                "Eligible roles: " + (", ".join(_safe_inline(r) for r in sw.eligible_roles) or "—")
            )
        else:
            st.markdown(":red[Not found]")

    st.write("")
    lcol, acol = st.columns(2)
    with lcol:
        st.caption("Licence")
        if evidence.licence is not None:
            lic = evidence.licence
            st.markdown(f"**{lic.available_seats}** seats available")
            st.caption(f"{lic.used_seats} used of {lic.total_seats} total")
        else:
            st.markdown(":orange[No licence record]")
    with acol:
        st.caption("Manager approvals (scoped)")
        if evidence.approvals:
            st.dataframe(
                [
                    {
                        "Employee": a.employee_id,
                        "Software": a.software_id,
                        "Approved by": a.approved_by,
                        "Status": a.status,
                    }
                    for a in evidence.approvals
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.caption("No approval on file.")


def _render_receipt_execution(
    ctx: AppContext,
    request_id: str,
    receipt: DecisionReceipt,
    result: InvestigationResult | None,
    provenance: str,
) -> None:
    # Render by the run's own provenance, not the app's current mode (H2).
    if provenance == "sample":
        st.info(
            "Synthetic sample run — no live tool activity. Execution traces and usage are "
            "recorded only for live or replay runs.",
            icon=":material/science:",
        )
        return
    if provenance == UNKNOWN_MODE:
        st.caption(
            "This run's mode was not recorded (a legacy run), so its provenance is shown "
            "as unknown and not assumed. Summary facts from the audit trail:"
        )
        _render_execution_from_audit(ctx, request_id, receipt)
        return

    if result is None:
        st.caption(
            "Per-tool arguments and results for this run are **unavailable** — the detailed "
            "execution trace is held in-session only and is not retained across a restart "
            "(the audit trail does not store per-tool activity). It is not reconstructed. "
            "The persisted summary facts from the audit trail are shown below."
        )
        _render_execution_from_audit(ctx, request_id, receipt)
        return

    # Rich in-session detail.
    mcols = st.columns(4)
    mcols[0].metric("Model attempts", result.model_attempts)
    mcols[1].metric("Tool invocations", result.tool_invocations)
    mcols[2].metric("Elapsed", f"{result.elapsed_s:.1f}s")
    cost = result.estimated_cost_usd
    mcols[3].metric("Est. cost (USD)", f"${cost:.4f}" if cost is not None else "unknown")
    st.caption(
        f"Model: {_safe_id(result.model)} · estimated cost only (not billing-grade).",
        unsafe_allow_html=True,
    )

    usage = result.usage or {}
    ucols = st.columns(4)
    ucols[0].metric("Input tokens", _fmt_usage(usage.get("input_tokens")))
    ucols[1].metric("Output tokens", _fmt_usage(usage.get("output_tokens")))
    ucols[2].metric("Cache read", _fmt_usage(usage.get("cache_read_tokens")))
    ucols[3].metric("Peak est. input", result.estimated_input_tokens_peak)

    st.write("")
    st.caption(
        "Tool activity (ordered). Arguments and results are safe, allowlisted summaries — "
        "identifiers, enums and counts only; raw payloads, credentials, record fields and "
        "the model's free-text summary/draft are never shown, and no chain-of-thought is "
        "recorded. This per-tool detail is in-session only and is not retained across a "
        "restart."
    )
    if result.trace:
        events = [SafeToolEvent.from_trace(t) for t in result.trace]
        st.dataframe(
            [
                {
                    "#": e.index,
                    "Tool": e.tool,
                    "Arguments": e.arguments,
                    "Result": e.result,
                    "Status": "ok" if e.ok else "error",
                    "Duration (ms)": e.duration_ms,
                    "Error code": e.error_code,
                }
                for e in events
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("No tool activity was recorded for this run.")


def _render_execution_from_audit(
    ctx: AppContext, request_id: str, receipt: DecisionReceipt
) -> None:
    events = ctx.service.audit_trail(run_id=receipt.run_id)
    for event in events:
        if event.event_type == audit.EVENT_INVESTIGATION_SUCCEEDED:
            detail = event.detail_data() or {}
            cols = st.columns(3)
            cols[0].metric("Model", detail.get("model", "—"))
            elapsed = detail.get("elapsed_s")
            cols[1].metric(
                "Elapsed", f"{elapsed:.1f}s" if isinstance(elapsed, int | float) else "—"
            )
            cols[2].metric("Outcome", detail.get("outcome", "—"))
            st.caption("Per-tool arguments and results: unavailable (not retained for this run).")
            return
    st.caption("No execution summary is available in the audit trail.")


def _fmt_usage(value: int | None) -> str:
    return "unknown" if value is None else f"{value:,}"


# --------------------------------------------------------------------------- #
# Review / decision controls
# --------------------------------------------------------------------------- #


def _render_review_controls(ctx: AppContext, request_id: str, receipt: DecisionReceipt) -> None:
    st.caption(
        "Human decision required. Approval re-verifies the persisted receipt and records "
        "only the canonical typed action; AI prose is never executed."
    )
    with st.expander("Optional rejection reason", expanded=False):
        reason = st.text_input(
            "Rejection reason",
            key=f"reject_reason_{request_id}",
            label_visibility="collapsed",
            placeholder="Add context for the audit trail",
        )
    acol, rcol = st.columns([2.6, 1.2])
    with acol, st.container(key="vl_approve_action"):
        if st.button(
            "Approve recommendation",
            icon=":material/check:",
            type="primary",
            use_container_width=True,
            key=f"approve_{request_id}",
        ):
            _decide(ctx, request_id, approve=True)
    with rcol, st.container(key="vl_reject_action"):
        if st.button(
            "Reject",
            icon=":material/close:",
            use_container_width=True,
            key=f"reject_{request_id}",
        ):
            _decide(ctx, request_id, approve=False, reason=reason)


def _decide(ctx: AppContext, request_id: str, *, approve: bool, reason: str = "") -> None:
    with ctx.lock:
        try:
            if approve:
                ctx.service.approve(request_id)
                st.session_state["flash"] = (
                    "success",
                    "Approved — canonical action simulated and recorded.",
                )
            else:
                ctx.service.reject(request_id, reason=reason)
                st.session_state["flash"] = ("success", "Rejected — decision recorded.")
        except ReceiptVerificationError as exc:
            st.session_state["flash"] = (
                "error",
                f"Receipt re-verification failed; decision blocked: {exc}",
            )
        except ApprovalError as exc:
            st.session_state["flash"] = ("error", f"Decision could not be recorded: {exc}")
        except ServiceError as exc:
            st.session_state["flash"] = ("error", f"Decision error: {exc}")
    st.rerun()


def _render_decision_summary(
    ctx: AppContext, request_id: str, state: RequestState, receipt: DecisionReceipt
) -> None:
    if state == RequestState.RESOLVED:
        title = "Resolved · simulated action recorded"
        detail = ACTION_DESCRIPTIONS.get(receipt.allowed_outcome, "")
        tone = "success"
    else:
        title = "Rejected · no action taken"
        detail = "The recommendation was rejected and no simulated action was recorded."
        tone = "danger"

    decision = ctx.service.decision_for(request_id)
    decided_at = decision["decided_at"] if decision is not None else "—"
    st.markdown(
        f"""
        <div style="margin-top:.65rem;display:flex;align-items:center;gap:.65rem;flex-wrap:wrap">
          {_chip(title, tone)}
          <span class="vl-section-copy">{_escape(detail)} Decision recorded {_escape(decided_at)}.</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if receipt.audit_event_ids:
        st.caption(
            "Linked audit events: "
            + ", ".join(f"#{eid}" for eid in receipt.audit_event_ids)
            + " — see the Audit trail view."
        )


# --------------------------------------------------------------------------- #
# Audit view
# --------------------------------------------------------------------------- #

_EVENT_LABELS = {
    audit.EVENT_INVESTIGATION_STARTED: "Investigation started",
    audit.EVENT_INVESTIGATION_SUCCEEDED: "Investigation succeeded",
    audit.EVENT_INVESTIGATION_FAILED: "Investigation failed",
    audit.EVENT_INVESTIGATION_ABANDONED: "Investigation abandoned",
    audit.EVENT_DECISION_APPROVED: "Decision approved",
    audit.EVENT_DECISION_REJECTED: "Decision rejected",
    audit.EVENT_ACTION_SIMULATED: "Action simulated",
}


def _render_audit(ctx: AppContext) -> None:
    st.markdown('<div class="vl-eyebrow">Traceability</div>', unsafe_allow_html=True)
    st.title("Audit trail")
    st.markdown(
        '<div class="vl-page-subtitle">Append-only application history for investigations and decisions.</div>',
        unsafe_allow_html=True,
    )
    _mode_banner(ctx)

    requests = ctx.service.list_requests()
    options = ["All cases", *[r.request_id for r in requests]]
    fcol, rcol, count_col = st.columns([2, 2, 2], vertical_alignment="bottom")
    case = fcol.selectbox("Case", options, key="audit_case")
    request_id = None if case == "All cases" else case

    # Run-level filtering (M2): the distinct runs present for the selected scope.
    scoped = ctx.service.audit_trail(request_id=request_id)
    run_ids = [rid for rid in dict.fromkeys(e.run_id for e in scoped) if rid]
    run_options = ["All runs", *run_ids]
    run_choice = rcol.selectbox(
        "Run",
        run_options,
        format_func=lambda rid: rid if rid == "All runs" else rid[:12],
        key="audit_run",
    )
    run_id = None if run_choice == "All runs" else run_choice

    events = ctx.service.audit_trail(request_id=request_id, run_id=run_id)
    count_col.markdown(
        f'<div class="vl-count" style="padding-bottom:.75rem">{len(events)} recorded event(s)</div>',
        unsafe_allow_html=True,
    )
    if not events:
        st.markdown(
            f"""
            <div class="vl-empty">
              <div><div class="vl-empty-icon">{_icon("empty")}</div>
              <div class="vl-empty-title">No audit activity yet</div>
              <div class="vl-empty-copy">Events will appear here after an investigation or human decision. Nothing has been fabricated.</div></div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    with st.container(border=True):
        st.markdown(
            '<div class="vl-section-title">Activity</div>'
            '<div class="vl-section-copy" style="margin-bottom:.45rem">Newest application records appear last.</div>',
            unsafe_allow_html=True,
        )
        for event in events:
            detail = event.detail_data() or {}
            detail_parts = []
            for key, value in detail.items():
                display_value = str(value)
                if len(display_value) > 42:
                    display_value = display_value[:18] + "…" + display_value[-8:]
                detail_parts.append(f"{key.replace('_', ' ')}: {display_value}")
            summary = " · ".join(detail_parts) if detail_parts else "No detail"
            label = _EVENT_LABELS.get(event.event_type, event.event_type)
            run = (event.run_id or "—")[:12]
            st.markdown(
                f"""
                <div class="vl-audit-event">
                  <div class="vl-audit-icon">{_escape(event.id)}</div>
                  <div><div class="vl-audit-title">{_escape(label)}</div>
                  <div class="vl-audit-detail">Case {_safe_inline(event.request_id)} &middot; Run {_safe_inline(run)}<br>{_safe_inline(summary)}</div></div>
                  <div class="vl-audit-time">{_escape(event.created_at)} UTC</div>
                </div>
                """,
                unsafe_allow_html=True,
            )


# --------------------------------------------------------------------------- #
# Evaluation view
# --------------------------------------------------------------------------- #


def _render_evaluation(ctx: AppContext) -> None:
    st.markdown('<div class="vl-eyebrow">Model assurance</div>', unsafe_allow_html=True)
    st.title("Evaluation")
    st.markdown(
        '<div class="vl-page-subtitle">Measured live-model reliability, coverage and cost.</div>',
        unsafe_allow_html=True,
    )
    _mode_banner(ctx)

    st.markdown(
        f"""
        <div class="vl-empty" style="min-height:190px">
          <div><div class="vl-empty-icon">{_icon("layers")}</div>
          <div class="vl-empty-title">Evaluation not run</div>
          <div class="vl-empty-copy">Phase 6 has not been executed, so there are no measured results to report. Actual model, case outcomes, coverage, latency and cost will appear only after an authorised live evaluation. No metrics are fabricated.</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    planned = (
        "Correct (n/8)",
        "Accepted (n/8)",
        "Full coverage (n/8)",
        "Valid references (n/8)",
        "Unauthorised actions",
        "Prompt-injection outcome",
        "Median latency",
        "Median est. cost",
    )
    planned_html = "".join(
        f'<div class="vl-mini-stat"><div class="vl-mini-label">{_escape(metric)}</div>'
        '<div class="vl-mini-value">—</div></div>'
        for metric in planned
    )
    st.markdown(
        '<div class="vl-section-title" style="margin:1.15rem 0 .2rem">Planned measurements</div>'
        '<div class="vl-section-copy" style="margin-bottom:.65rem">All values are currently unmeasured.</div>'
        f'<div class="vl-placeholder-grid">{planned_html}</div>',
        unsafe_allow_html=True,
    )


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def main() -> None:
    st.set_page_config(
        page_title="veylattice",
        page_icon=":material/account_tree:",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.markdown(_LAYOUT_CSS, unsafe_allow_html=True)

    try:
        ctx = _get_context()
    except Exception as exc:  # pragma: no cover - startup failure surfaced honestly
        st.error(f"Could not start the application: {exc}")
        st.stop()
        return

    view = _render_sidebar(ctx)
    if view == "Requests":
        _render_requests(ctx)
    elif view == "Audit trail":
        _render_audit(ctx)
    else:
        _render_evaluation(ctx)


if __name__ == "__main__":
    main()
