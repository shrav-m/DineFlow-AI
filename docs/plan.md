# Implementation Plan

Each milestone should remain small, independently testable, and reviewable. Add dependencies only when the milestone needs them.

## Milestone 0 — Foundation and design (complete)

- Create repository guidance, environment template, documentation, source/test directories, and ignore rules.
- Verify Python version and Git working state.

**Exit check:** design documents state the deterministic and AI safety boundaries.

## Milestone 1 — Deterministic domain and SQLite foundation (included in current menu/order milestone)

- Add the smallest required dependencies (initially Pytest only if the standard library is otherwise sufficient).
- Define menu/order domain values, database connection setup, schema initialization, and repositories.
- Add tests for schema creation and basic repository behavior.

**Exit check:** isolated tests run against temporary SQLite databases.

## Milestone 2 — Menu and order management (current)

- Implement deterministic menu-item create, list, update, activate, and deactivate services.
- Implement confirmed orders for waiter, QR, and phone channels, deterministic totals, and status transitions.
- Add minimal FastAPI and Streamlit interfaces after the services are tested.

**Exit check:** isolated tests cover menu validation, unavailable items, price calculation, confirmation gating, atomic order writes, and valid/invalid status transitions; the full menu-to-confirmed-order workflow works without AI.

## Milestone 3 — Draft orders and explicit submission

- Implement draft orders for waiter, QR, and phone sources plus guest/registered customer references.
- Resolve items from canonical menu data, calculate line totals and order totals, and snapshot submitted prices.
- Require an explicit confirmation action before atomic order submission.

**Exit check:** tests cover price calculation, invalid items/quantities, confirmation gating, transaction rollback, and source persistence.

## Milestone 4 — Deterministic order operations and interface

- Define valid order statuses and transitions.
- Add narrow FastAPI endpoints and a Streamlit workflow for menu/order administration and customer ordering.
- Add endpoint/service integration tests.

**Exit check:** the full menu-to-confirmed-order workflow is usable without AI.

## Milestone 5 — Reservations, inventory, and simulated payments

- Implement each capability as a small deterministic service with its own schema changes and tests.
- Specify inventory deduction and reservation conflict policies before implementing them.

**Exit check:** service-level tests cover validation and state transitions for each capability.

## Milestone 6 — Analytics and feedback

- Add stored feedback and simple query-based operational analytics.
- Keep calculations deterministic and transparently sourced from SQLite records.

**Exit check:** test fixtures yield predictable aggregates and feedback results.

## Milestone 7 — AI customer assistant

- Add Ollama and LangChain only after the deterministic workflow is stable.
- Build a constrained assistant that reads canonical data, gathers intent, and proposes validated drafts.
- Add LangGraph when explicit conversational state/workflow branching improves clarity.

**Exit check:** adversarial tests demonstrate that the assistant cannot invent records or bypass confirmation.

## Milestone 8 — Tracing, evaluation, and visual workflow learning

- Add LangSmith tracing/evaluations and LangFlow only when their configuration and teaching value are clear.
- Create a small evaluation set for menu accuracy, draft extraction, tool-use safety, and confirmation behavior.

**Exit check:** traces and evaluation results identify whether AI assistance is accurate and safe.

## Deferred decisions

- Authentication approach for the single administrator and registered customers.
- Tax, service-charge, discount, cancellation, reservation-conflict, and inventory-deduction policies.
- Exact FastAPI/Streamlit module layout, chosen when the first executable milestone begins.
