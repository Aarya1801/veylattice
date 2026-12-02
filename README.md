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

## Production privacy considerations
Veylattice is a local-first portfolio prototype that operates exclusively on **synthetic** business data. The current safeguards and their limits should be understood before any real-world adaptation.

**What the prototype does today**
- Uses **exclusively synthetic** finance and IT request data; no real personal or business records are involved.
- Enforces **request-scoped, least-privilege** tool access: the model can only retrieve records belonging to the case under investigation.
- Prevents **unrestricted database, filesystem, shell and network access** by the runtime model — all data reaches the model through the five scoped tools only.
- Stores all application data **locally** (SQLite + JSON fixtures). However, in **live** mode the authorised investigation context (the request text and the scoped records the agent retrieves) is **transmitted to Anthropic** for inference.

**Known limitation**
- Request scoping restricts *which records* a case may access; it does **not** guarantee **field-level confidentiality** or **sensitive-data redaction**. A scoped record is sent to the inference provider in full, so any sensitive field it contains would be transmitted.

**Proposed safeguards for a real production deployment** (not implemented here; documentation only)
- **Field-level allowlisting and data minimisation** — send only the specific fields each policy check requires, not whole records.
- **Sensitive-data redaction and pseudonymisation** — mask, tokenise or pseudonymise personal and sensitive fields before any outbound call.
- **Outbound data classification and a privacy gateway** — classify and inspect every outbound payload through a controlled egress point.
- **Authentication and role-based access control** — authenticated users with scoped roles, replacing the single-user local model.
- **Organisation-approved inference providers or locally hosted models** — route inference only to approved endpoints, or run a self-hosted model where data residency requires it.
- **Appropriate encryption and data-retention policies** — encryption in transit and at rest, with defined retention and deletion of investigation context and audit history.

These are future, production-grade mitigations. The prototype does not implement them, and its synthetic-data, local-first and human-approval guarantees are not a substitute for them. A focused outbound-payload privacy audit is planned for the evaluation phase (see `docs/HANDOVER.md`).
