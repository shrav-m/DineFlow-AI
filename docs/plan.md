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

## Milestone 2 — Menu and order management (complete)

- Implement deterministic menu-item create, list, update, activate, and deactivate services.
- Implement confirmed orders for waiter, QR, and phone channels, deterministic totals, and status transitions.
- Add minimal FastAPI and Streamlit interfaces after the services are tested.

**Exit check:** isolated tests cover menu validation, unavailable items, price calculation, confirmation gating, atomic order writes, and valid/invalid status transitions; the full menu-to-confirmed-order workflow works without AI.

## Milestone 3 — LangChain restaurant assistant (complete)

- Add a ChatOllama-backed LangChain assistant with read-only canonical menu tools.
- Expose a bounded chat API and a Streamlit debug panel showing tool activity.
- Test tool behavior deterministically and separately smoke-test the installed local model.

**Exit check:** the assistant can use local tools to answer menu questions without creating or changing records.

## Milestone 4 — LangGraph workflow orchestration (complete)

- Add an explicit LangGraph workflow alongside the LangChain menu assistant.
- Route menu questions to the existing assistant and order requests through deterministic draft validation.
- Expose graph state, execution paths, and an unsubmitted draft through FastAPI and Streamlit.

**Exit check:** menu answers and order drafts follow visible graph paths without creating database orders.

## Milestone 5 — LangGraph human-in-the-loop (complete)

- Add process-local LangGraph checkpoints, thread isolation, interrupt/resume confirmation, and deterministic submission.
- Revalidate drafts after approval so changed prices or availability cannot submit stale orders.

**Exit check:** only explicitly approved, revalidated drafts create orders.

## Milestone 6 — Persistent checkpoints and conversational memory (complete)

- Add stored feedback and simple query-based operational analytics.
- Keep calculations deterministic and transparently sourced from SQLite records.

**Exit check:** test fixtures yield predictable aggregates and feedback results.

## Milestone 7 — AI-assisted order drafts

- Extend the read-only assistant only after the deterministic workflow is stable.
- Build a constrained assistant that gathers intent and proposes validated drafts through narrow deterministic tools.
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
