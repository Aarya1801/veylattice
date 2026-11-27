# Changelog
## Unreleased
### Phase 1 — Foundation and documentation
- Added `pyproject.toml` defining the project (Python 3.13, hatchling), runtime dependencies (streamlit, anthropic, pydantic, python-dotenv), the `dev` group (pytest, ruff), and Ruff/pytest configuration.
- Generated `uv.lock` via `uv sync`.
- Established the `veylattice/` package skeleton: `__init__.py` (version 0.1.0) and docstring-only module placeholders (config, models, policies, repository, tools, agent, service, approvals, audit, evaluation, ui) plus `prompts/investigator.md`. No application behaviour implemented.
- Added `app.py` placeholder entry point, `.streamlit/config.toml` (v2 theme tokens), `.github/workflows/ci.yml` (ruff lint, ruff format check, pytest), and `data/`, `data/replays/`, `assets/screenshots/` placeholders.
- Added `tests/test_smoke.py` verifying package version and clean module imports.
- Updated README development instructions with the uv-based quality-gate commands.
- Verified: `uv sync` succeeds; `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest` all pass (2 tests).

### Documentation and planning
- Established product specification v1.1, architecture, development gates, evaluation plan and shared coding-agent instructions.
