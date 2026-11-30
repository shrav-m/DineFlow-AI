# DineFlow AI Agent Guide

## Working principles

- Keep the application small, readable, and suitable for learning.
- Make the smallest coherent change that satisfies the active milestone.
- Preserve existing valid files, Git configuration, and user changes.
- Do not commit, push, change Git credentials, or change remotes without explicit approval.
- Do not introduce Docker, microservices, Kubernetes, or a vector database unless an approved later requirement needs one.

## Python and architecture

- Target Python 3.11 and use simple, typed Python modules.
- Keep UI, API, application services, and SQLite access separate as the project grows.
- Put business rules in deterministic services, not in Streamlit pages, FastAPI route handlers, or prompts.
- Use SQLite transactions for multi-record changes and calculate money with `decimal.Decimal` or integer minor units.
- Add dependencies only when required by the current milestone and record each in `requirements.txt`.

## AI safety boundaries

- Treat LLM output as untrusted input.
- LLMs may explain menu data, collect intent, and propose structured actions; they may not invent menu items, prices, availability, order records, or payments.
- Resolve and validate all menu items, prices, totals, stock changes, and persisted records through deterministic services.
- Display an order summary and require explicit user confirmation before submission.
- Keep write-capable tools narrow, validated, and traceable.

## Testing and documentation

- Add or update focused Pytest tests with each behavior change.
- Test validation, price calculation, order state transitions, and transaction failure paths before UI-only behavior.
- Keep tests independent and use temporary SQLite databases or fixtures.
- Update `docs/spec.md` for material requirement or data-model changes and `docs/plan.md` when milestone sequencing changes.
- Keep README setup instructions accurate.

## Operating instructions

1. Inspect the current tree and `git status` before editing.
2. Read the relevant design documents before starting a milestone.
3. Implement deterministic foundations before agent orchestration.
4. Run the narrowest relevant checks, then the full available test suite before handoff.
5. Report changed files, verification results, assumptions, and unresolved decisions.
