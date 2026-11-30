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

## Functional requirements

1. Menu management: an administrator can create, list, update, activate, and deactivate menu items with a deterministic price and availability state.
2. Order management: guests and registered customers can create drafts from valid active menu items; waiter, QR, and phone are recorded as order sources.
3. Order confirmation: the system calculates totals from stored menu prices, presents a summary, and submits an order only after explicit confirmation.
4. Order operations: staff can view and move orders through defined statuses; invalid transitions are rejected.
5. Reservations: the administrator can manage customer, date/time, party-size, and reservation-status records.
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
| `reservations` | Customer details, time, party size, status |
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
- Trace AI inputs, tool calls, outputs, and evaluation cases only after credentials and data-handling expectations are defined.

## Acceptance criteria

- The project can run deterministic menu and order tests without Ollama, LangChain, LangGraph, LangFlow, or LangSmith configured.
- Unknown/inactive items, non-positive quantities, invalid order transitions, and unconfirmed submissions are rejected.
- Submitted orders store immutable line-price snapshots and a total calculated by application code.
- Every multi-record order write is atomic.
- All supported order sources persist the source value.
- AI-assisted flows cannot bypass the deterministic validation or explicit-confirmation gate.
- Each implemented behavior has focused Pytest coverage and corresponding documentation updates.
