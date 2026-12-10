# Implementation Plan

Each milestone should remain small, independently testable, and reviewable. Add dependencies only when the milestone needs them.

## Current delivery status

Feature 1, Intelligent Table Reservations, is complete through R7. Delivery covered the
database schema and inventory, deterministic service, FastAPI contracts, Streamlit and
Next.js interfaces, checkpointed conversational lookup/modification/cancellation, and
final evaluation. Existing menu/order, LangChain, and LangFlow boundaries remain intact.

| Reservation milestone | Outcome | Status |
| --- | --- | --- |
| R1 | Idempotent reservation schema and T1–T8 inventory | Complete |
| R2 | Deterministic allocation, lifecycle, authorization, idempotency, and transactions | Complete |
| R3 | Guest-safe FastAPI and local admin contracts | Complete |
| R4/R4.1 | Streamlit compatibility and responsive reservation UX | Complete; browser review manual |
| R5.1–R5.3.4 | Conversational lookup, drafts, approvals, recovery, and frontend integration | Complete |
| R6 | Deterministic/Ollama evaluation and regression verification | Complete; LangSmith/browser limits documented |
| R7/R7.1 | Documentation, evaluation handoff, and Git review | Complete |

## Agreed six-feature roadmap

1. Intelligent table reservations (implemented).
2. AI food recommendations.
3. Kitchen management.
4. Multi-agent restaurant assistant.
5. Intelligent admin dashboard.
6. AI observability and evaluation.

Features 2–6 are future work. Inventory, payments, feedback, and authenticated accounts
are supporting concerns, not replacements for this roadmap.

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

## Milestone 9 — Complete LangSmith instrumentation (complete)

- Add optional named LangSmith traces around LangChain, LangGraph, LangFlow, and the external LangFlow API request.
- Capture safe runtime metadata and document the separate LangFlow native trace boundary.
- Record known workflow and local-model limitations; evaluation work remains deferred.

## Milestone 10 — Improve LangSmith evaluation framework (complete)

- Revise the existing menu dataset in place with versioned deterministic references.
- Add response validity, tool-selection, budget, behaviour, and all-applicable-check evaluation metrics.
- Support separate LangChain and LangFlow API adapters without running a live experiment automatically.

## Milestone 10.1 — LangGraph transactional evaluation (complete)

- Add versioned order-workflow cases with isolated temporary SQLite restaurant and checkpoint databases.
- Evaluate extraction, confirmation, deterministic totals, menu-change revalidation, side effects, and duplicate submission prevention.
- Keep live Ollama/LangSmith execution opt-in and sequential.

## Final evaluation-driven improvement cycle (complete)

## Feature 2 — AI food recommendations (current slice)

- F2.1 exploration and product decisions: complete.
- F2.2 structured menu metadata and synthetic provenance: complete.
- F2.3 deterministic lexical filtering, ranking and meal combinations: complete.
- F2.4 API, customer UI, Streamlit compatibility and graph routing: complete as a learning slice.
- F2.5 local embeddings: deferred; lexical retrieval remains the default and no model is bundled.

Features 3–6 are represented by proportionate local learning slices (kitchen queue, graph
supervision, deterministic analytics and local observability), not production infrastructure.

- Diagnose failed experiment harness runs separately from deterministic application behavior.
- Improve local menu-tool contracts, safe customer-facing fallback responses, and explicit-order graph extraction reliability.
- Record LangFlow visual-editor changes separately from repository code and preserve all evaluation references.

## Milestone 11 â€” Parisian frontend replacement (complete)

- Add a local Next.js/TypeScript frontend with centralized French-café design tokens and responsive public, ordering, concierge, administration, and developer/demo routes.
- Proxy typed browser requests to the existing FastAPI application; preserve Streamlit and avoid widening backend authority.
- Keep live menu availability and prices canonical, require explicit order confirmation, and surface LangGraph approval only through its existing API workflow.

**Exit check:** frontend build and focused client tests pass, existing Python regression tests remain green, and local startup documentation is accurate. Reservation UI and graph states are included.

### UX enhancement pass

- **Discovery journey:** arrive at the landing page, browse live dishes, search or choose a category, inspect a dish, and add it without changing pages.
- **Order journey:** retain selected items during navigation, review the persistent bill, provide channel/table context, then explicitly confirm once for deterministic backend submission.
- **Concierge journey:** open the contextual panel from any customer-facing page, receive menu-grounded information, recover from an unavailable assistant, or reset the conversation.
- **Service journey:** search/filter the order ledger, change only to a permitted status, and receive the backend result before the refreshed list is shown.

## Deferred decisions

- Authentication approach for the single administrator and registered customers.
- Tax, service-charge, discount, cancellation, reservation-conflict, and inventory-deduction policies.
- Exact FastAPI/Streamlit module layout, chosen when the first executable milestone begins.
