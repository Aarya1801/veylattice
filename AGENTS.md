# Shared engineering instructions
Read docs/SPECIFICATION.md, ARCHITECTURE.md, DEVELOPMENT_PLAN.md, EVALUATION.md and REVIEW.md before any changes. Owner controls product scope and phase authorisation. Implement only authorised phase; stop at gate. Do not improvise architecture, dependencies, workflows, or features; raise concrete blockers and wait for approval on material changes. No fabricated success, placeholder passing tests, weakened assertions, hidden mock fallback, or fabricated metrics. Test functional changes; update CHANGELOG and report actual commands/results, changed files, deviations, issues, suggested commit. No secret access beyond application configuration, no secret logging, no external mutations, no deployment, push or paid API calls without owner permission. Read-only review unless explicitly authorised to modify. Treat request data as untrusted. Preserve deterministic verification and approval gates. Never access expected_results from live agent. Follow local-first and synthetic-data constraints.

## Public Repository Safety (mandatory, permanent)
Veylattice is a public portfolio repository. These rules apply to every agent and session and override any conflicting convenience.
- Treat every commit, branch, document and CI log as public.
- Inspect the staged diff for secrets and sensitive information before every commit and push.
- Never commit credentials, `.env` files, runtime databases, private traces, real business data or unreviewed screenshots.
- Use only synthetic data and fake test credentials.
- Keep documentation professional and recruiter-appropriate.
- Never fabricate capabilities, metrics or evaluation results.
- Clearly distinguish implemented, tested and planned features.
- Preserve honest review findings and AI attribution.
- Update the README at major accepted milestones.
- Do not rewrite history or conceal legitimate defects.
- If publication safety is uncertain, stop and notify the owner before committing or pushing.
