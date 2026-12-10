# Intelligent Table Reservations Implementation Plan

## Guardrails

- Preserve all existing staged frontend/documentation work; do not rewrite or unstage it.
- Keep the application as one Python codebase with SQLite. No new service, queue,
  container, vector database, or dependency is planned.
- Put reservation rules in one deterministic service. FastAPI, Streamlit, Next.js, and
  graphs call it; they do not reimplement allocation or conflict logic.
- LangChain and LangFlow remain menu-only throughout this feature.
- Execute the narrow tests at each milestone, then the full Python and frontend suites
  before handoff. Baseline is Python `76 passed, 3 skipped`; frontend `2 passed`.

## Milestone 1 — Reservation data foundation (complete)

**Outcome:** An idempotent SQLite schema owns restaurant inventory and reservations.

Modify:

- `src/dineflow/db.py` — add `restaurant_tables`, `reservations`, indexes, and an
  insert-if-missing seed for T1–T8.
- `tests/test_services.py` or new `tests/test_reservation_service.py` — schema/seed
  coverage using temporary databases.

Checks:

- Existing tables remain unchanged.
- Reinitialization produces exactly eight inventory rows without overwriting table state.
- Foreign keys and check constraints are active.

## Milestone 2 — Deterministic reservation service (complete)

**Outcome:** Reservation creation, allocation, lookup, modification, cancellation, and
status transitions work without FastAPI or an LLM.

Create:

- `src/dineflow/reservation_service.py`
- `tests/test_reservation_service.py`

The service will use `zoneinfo`, injected clock values in tests, explicit constants for
hours/duration/status transitions, `BEGIN IMMEDIATE` transactions, `secrets` references,
and structured domain errors already compatible with `dineflow.errors` (extend that
module only if a distinguishable conflict error improves API mapping).

Focused tests:

- valid range/interval/end-time validation and party sizes;
- smallest-suitable allocation and stable ties;
- active overlap, adjacent slots, inactive tables, and no available table;
- reference uniqueness and idempotency-key replay/mismatch;
- all lifecycle/cancellation rules;
- failed modification rollback and successful reallocation;
- two independent SQLite connections competing for the final slot.

## Milestone 3 — FastAPI contracts and privacy boundary (complete)

**Outcome:** Guest-safe and local-admin endpoints expose only deterministic operations.

Modify:

- `src/dineflow/api.py` — strict Pydantic models, dependency calls, guest/admin routes,
  consistent error translation, and 200/201 idempotency behavior.
- `tests/test_api.py` — retain existing order tests and add only generic wiring checks if
  reservation tests live separately.

Create:

- `tests/test_reservation_api.py`

Tests verify no public listing, contact omission, identical unknown/contact-mismatch
responses, required confirmation, invalid payload rejection, availability response,
modification rollback, cancellation, and admin transition handling.

## Milestone 4 — Streamlit-compatible reservation UI (complete)

**Outcome:** Existing Streamlit app can demonstrate guest booking and staff management
through the service layer.

Modify:

- `src/dineflow/streamlit_app.py` — add reservation navigation, guest lookup/booking
  form, review/confirmation, and staff lifecycle controls.

Create or modify focused UI-independent service/API tests only; Streamlit behavior is
kept thin and manually smoke-tested because deterministic logic was covered earlier.

## Milestone 5 — Next.js guest reservation journey (complete)

**Outcome:** A responsive customer route safely completes lookup, booking, modification,
and cancellation.

Create:

- `frontend/app/reservations/page.tsx`
- `frontend/components/reservation-form.tsx`
- `frontend/components/reservation-lookup.tsx`
- `frontend/lib/reservations.test.ts` (Vitest with pure helpers/state derivations)

Modify:

- `frontend/lib/types.ts` — guest-safe reservation and availability types.
- `frontend/lib/api.ts` — typed reservation API methods.
- `frontend/app/layout.tsx` — reservation navigation link.
- `frontend/app/globals.css` — only reusable responsive reservation layout/state styles.

Checks:

- loading, no-slot, unavailable-after-confirmation, error, and success/reference states;
- explicit confirmation is required client-side but server remains authoritative;
- controls have labels and keyboard/focus behavior; contact data is never put in URLs;
- frontend build and Vitest suite pass.

## Milestone 6 — Next.js internal reservation dashboard (complete)

**Outcome:** Staff can view records and apply only permitted lifecycle changes.

Modify:

- `frontend/app/admin/page.tsx` — add a filtered reservations section using admin API
  routes and existing ledger styling.
- `frontend/lib/api.ts`, `frontend/lib/types.ts`, and `frontend/app/globals.css` only as
  required by the dashboard contract.

Checks:

- date/status filters, loading/error/empty states, responsive stacked records, and
  lifecycle controls that reflect backend-permitted transitions.

## Milestone 7 — Isolated LangGraph reservation workflow (complete)

**Outcome:** A teaching-focused conversational reservation draft has a human approval
gate and cannot write through the model.

Create:

- `src/dineflow/reservation_graph_service.py`
- `tests/test_reservation_graph.py`

Modify:

- `src/dineflow/api.py` — dedicated `/reservation-graph/chat`, `/resume`, `/state`, and
  optional history endpoints with separate request/response models.
- `src/dineflow/streamlit_app.py` — optional developer/demo page for the isolated graph.
- `frontend/app/developer/page.tsx` only if the existing developer console is explicitly
  extended rather than keeping the graph Streamlit-only.

Use structured LLM output only for proposed fields. Service validation selects the table,
constructs the draft, and receives the post-interrupt approval. The graph uses separate
checkpoint thread IDs/namespace and a per-draft idempotency key. It never exposes a SQL
tool or gives an LLM a write-capable tool.

Tests use fake structured models and temporary restaurant/checkpoint databases for:

- missing-field clarification;
- no write before interrupt;
- approval/rejection and repeated resume;
- availability changing between draft and approval;
- independent threads and persisted checkpoint recovery;
- model proposal validation failures and no direct write path.

## Milestone 8 — Documentation, evaluation, and regression handoff (complete through R7)

**Outcome:** The feature is understandable, regression-safe, and ready for review.

Modify:

- `docs/spec.md` — incorporate implemented reservation data model/boundaries.
- `docs/plan.md` — mark delivered reservation milestones and sequencing.
- `README.md` — accurate setup, time-zone setting, routes/UI entry points, and tests.
- `evaluations/create_order_dataset.py` is unchanged; create reservation-specific
  evaluation files only if graph behavior is implemented and deterministic cases justify
  them, e.g. `evaluations/create_reservation_dataset.py`,
  `evaluations/reservation_evaluators.py`, and `evaluations/run_reservation_evaluation.py`.

Final checks:

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pytest
npm --prefix frontend test
npm --prefix frontend run build
```

Run Ollama tests only when explicitly enabled, as today. LangSmith trace upload failures
must not be treated as failed local deterministic tests; document them if they recur.

## Exact implementation file inventory

| Action | Files |
| --- | --- |
| Create | `src/dineflow/reservation_service.py`, `tests/test_reservation_service.py`, `tests/test_reservation_api.py`, `frontend/app/reservations/page.tsx`, `frontend/components/reservation-form.tsx`, `frontend/components/reservation-lookup.tsx`, `frontend/lib/reservations.test.ts` |
| Modify | `src/dineflow/db.py`, `src/dineflow/api.py`, `src/dineflow/streamlit_app.py`, `frontend/lib/api.ts`, `frontend/lib/types.ts`, `frontend/app/layout.tsx`, `frontend/app/admin/page.tsx`, `frontend/app/globals.css`, `docs/spec.md`, `docs/plan.md`, `README.md` |
| Later graph create | `src/dineflow/reservation_graph_service.py`, `tests/test_reservation_graph.py` |
| Optional, only once graph evaluation is useful | reservation-specific files under `evaluations/` |

### R5 implementation note

R5 keeps the reservation workflow as a compiled branch in the existing
`RestaurantGraphAssistant`, so it shares the established checkpoint/thread lifecycle
without a second checkpoint database. It supports lookup, creation, modification, and
cancellation drafts and operation-specific approval interrupts. Deterministic service
transactions remain the only write path.

## Review gates and risks

1. Approve the contact normalization and configured default time zone before Milestone 2.
2. Confirm that local internal admin endpoints are acceptable until authentication is
   deliberately introduced.
3. SQLite writer serialization is appropriate for this one-restaurant learning project;
   the service must convert lock contention into a retryable conflict, not hide it.
4. Availability results cannot reserve/hold tables. UI and graph must explain that the
   confirm step revalidates.
5. Existing order `table_number` remains independent from `restaurant_tables`; no order
   migration or inferred linkage is part of this feature.
