# Veylattice
Agentic operations intelligence — investigate autonomously, act responsibly.

**Status:** planning scaffold only. No implemented application, live model runs, review or measured results yet.

See [specification](docs/SPECIFICATION.md), [architecture](docs/ARCHITECTURE.md), [development plan](docs/DEVELOPMENT_PLAN.md), [evaluation plan](docs/EVALUATION.md) and [review](docs/REVIEW.md). All data and actions will be synthetic. Local-first Python/Streamlit application with an evidence-linked Decision Receipt, deterministic policy verification and human-approved simulated actions.

## Getting started (development)
Requires Python 3.13 and [uv](https://docs.astral.sh/uv/). Install dependencies and run the quality gates:

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The application UI, dataset, agent and evaluation are implemented in later phases (see the [development plan](docs/DEVELOPMENT_PLAN.md)); Phase 1 establishes the project, package skeleton and tooling only. Copy `.env.example` to `.env` when runtime configuration is needed — never paste API secrets into chat or commit them. Keep the application API key separate from Claude Code's own authentication.
