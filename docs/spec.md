# Minimal System Specification

## Architecture

The application remains a single Python codebase with four logical layers:

```text
Streamlit UI / FastAPI API
            |
Application services (deterministic business rules)
            |
SQLite repositories and transactions
            |
SQLite database

Optional AI workflow (LangChain/LangGraph + Ollama)
            |
Validated, narrow service tools only
```

Streamlit provides the administrative and customer-facing learning UI. FastAPI exposes the same application services for QR, staff, or future clients. Neither interface owns business rules. AI components are optional callers of validated application-service tools, never alternate sources of truth.

The optional `frontend/` Next.js client is a presentation layer alongside Streamlit. It reaches FastAPI through a server-side local proxy configured by `DINEFLOW_API_URL`; it contains no backend credentials, canonical menu data, price calculation authority, or order-state authority. Streamlit remains operational during its rollout.

## Functional requirements

1. Menu management: an administrator can create, list, update, activate, and deactivate menu items with a deterministic price and availability state.
2. Order management: guests and registered customers can create drafts from valid active menu items; waiter, QR, and phone are recorded as order sources.
3. Order confirmation: the system calculates totals from stored menu prices, presents a summary, and submits an order only after explicit confirmation.
4. Order operations: staff can view and move orders through defined statuses; invalid transitions are rejected.
5. Reservations: guests can preview availability, create confirmed bookings, look them up
   with reference/contact authorization, modify them, and cancel them before start. Staff
   can review and transition reservation statuses through local learning-only admin routes.
6. Inventory: the administrator can maintain stock records and review low-stock items. Inventory deduction rules will be specified before implementation.
7. Payments: the system can record deterministic simulated payment outcomes only; no external processor is in scope.
8. Analytics and feedback: the administrator can review basic stored aggregates and customer feedback.
9. Customer assistant: a later AI assistant may answer menu and policy questions, gather order intent, and hand a validated draft to the deterministic order service.

## Database requirements

SQLite is the system of record. Use foreign keys, parameterized SQL, explicit transactions for multi-step writes, ISO 8601 timestamps, and integer minor currency units (or `Decimal` before persistence).

The first menu-and-order implementation intentionally creates only `menu_items`, `orders`, and `order_items`. The remaining entities below are planned for later milestones:

| Entity | Minimum responsibility |
| --- | --- |
| `menu_items` | Name, description, price, active/available state |
| `orders` | Source/channel, optional table number, status, total, creation timestamp |
| `order_items` | Immutable unit-price snapshot, quantity, and order/menu-item references |
| `customers` | Deferred: guest-compatible customer identity and optional contact details |
| `restaurant_tables` | Database-driven table inventory, capacity, and active state |
| `reservations` | Guest details, local start/end, assigned table, status, reference, and idempotency key |
| `inventory_items` | Ingredient/stock name, quantity, unit, reorder threshold |
| `payments` | Order reference, simulated method/status, amount, timestamps |
| `feedback` | Customer/order reference where available, rating, comments, timestamp |

Order price snapshots preserve historical accuracy if menu prices later change. The implemented schema uses integer minor currency units for all prices and totals.

## AI workflow boundaries

- The model receives only the data needed for its current conversational task.
- Tool calls retrieve canonical menu/order data from services; model text is not authoritative data.
- Proposed order lines must be matched against canonical item identifiers and revalidated by the order service.
- The model can create or revise a draft only through validated tools; submission requires a separate explicit confirmation signal from the user.
- The model cannot set prices, override availability, fabricate records, directly execute SQL, or mark payments successful.
- LangSmith tracing is optional and enabled only through its environment configuration. The LangChain, LangGraph, and LangFlow entry points create named traces with framework, session/thread, model (when known), duration, success/failure, and available tool-call metadata. Authentication headers, API keys, and passwords are excluded from custom trace inputs. LangFlow retains its own native tracing; the external API trace is not correlated with an internal LangFlow trace.

## Current assistant implementation

The current assistant uses LangChain's `create_agent` with a local Ollama `ChatOllama` model. It has four read-only tools: available-menu retrieval, keyword search, category filtering, and maximum-budget filtering. Each tool opens the configured SQLite database and calls the existing available-menu service; the model has no SQL access or write-capable tools. `POST /chat` accepts no more than ten prior user/assistant turns and returns the response plus tool-call debug data.

## Current LangGraph workflow

`POST /graph/chat` uses an explicit LangGraph `StateGraph` without replacing the LangChain assistant. The graph classifies a request as a menu question, order request, reservation request, or unsupported request. Menu questions reuse the read-only LangChain assistant. Order requests use structured LLM extraction only for requested names and quantities, then deterministically match exact names, validate availability and quantities, and calculate totals through the existing order service. The resulting draft is never persisted or submitted and always requires later explicit confirmation.

The graph now keeps process-local `InMemorySaver` checkpoints keyed by a caller-provided thread ID. A draft with valid channel/table context pauses at a LangGraph interrupt and can be resumed only with the API's validated `approve` or `reject` decision. Approval revalidates items, availability, prices, totals, and ordering context before calling the deterministic order service. Changed prices create a fresh paused draft; unavailable items fail without a database write. `POST /graph/resume` and `GET /graph/state/{thread_id}` expose the workflow lifecycle.

Reservation requests enter a dedicated branch in the existing checkpointed graph. Structured
extraction proposes fields only; deterministic reservation services resolve relative dates,
validate opening hours and party size, select tables, authorize guest operations, and own
all writes. Availability is advisory until confirmation. Booking, modification, and
cancellation drafts pause at distinct approval interrupts bound to operation-specific keys;
lookup is read-only and has no interrupt. Resume reauthorizes, checks the expected snapshot,
and performs the service transaction. Private contact, keys, and snapshots are removed from
terminal public state. LangChain and LangFlow remain menu-only.

## Acceptance criteria

- The project can run deterministic menu and order tests without Ollama, LangChain, LangGraph, LangFlow, or LangSmith configured.
- Unknown/inactive items, non-positive quantities, invalid order transitions, and unconfirmed submissions are rejected.
- Submitted orders store immutable line-price snapshots and a total calculated by application code.
- Every multi-record order write is atomic.
- All supported order sources persist the source value.
- AI-assisted flows cannot bypass the deterministic validation or explicit-confirmation gate.
- Each implemented behavior has focused Pytest coverage and corresponding documentation updates.

## Known limitations

## Feature roadmap implementation notes

Feature 2 recommendations use canonical menu rows plus curated synthetic metadata. Hard
constraints (availability, budget, dietary and declared allergens) are deterministic; lexical
matching and transparent score components are ranking signals. The API is `POST /recommendations`.
Synthetic metadata is suitable only for demonstration mode and is never an allergy-safety claim.
The Next.js recommendation page, Streamlit menu/assistant surfaces, and graph recommendation
branch are thin clients of this service. Embeddings are not enabled in the current installation.

Feature 3 currently provides a small kitchen queue over the existing order state machine.
Feature 4 retains the explicit LangGraph supervisor/routing lesson rather than introducing a
separate agent runtime. Feature 5 exposes deterministic order/reservation aggregates. Feature 6
exposes local observability status and keeps LangSmith optional.

- The local model's structured extraction is inconsistent; the R6 Ollama set achieved
  93.3% intent accuracy (14/15) and one menu-intent miss.
- The graph currently injects unnecessary conversational context into some model prompts.
- A successful submitted order can retain a `running` workflow status in historical state.
- Historical checkpoints can retain the order draft status after confirmation.
- Crash-window idempotency for order submission is deferred.
- Deterministic evaluation metrics verify explicit reference requirements only; semantic equivalence, recommendation quality, and tone require manual review.
- Browser acceptance has not been automated and remains manual/unverified.
- LangSmith tracing/evaluation is currently blocked by HTTP 429 trace quota exhaustion and
  HTTP 401 dataset authentication failure.
- Admin authentication, notification delivery, deposits, table combining, and production
  deployment hardening are intentionally out of scope.
