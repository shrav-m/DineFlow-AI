# Intelligent Table Reservations Specification

## Purpose and scope

This feature adds guest table reservations for DineFlow's one local restaurant. It is a
small, deterministic capability intended to demonstrate an AI-native workflow without
making an LLM authoritative. The service assigns one suitable table, persists a
confirmed reservation, and prevents overlapping confirmed seating commitments.

This feature does not add accounts, deposits, payments, table combining, waitlists,
notifications, recurring bookings, or external calendar integration. Guest registration
is not required. LangChain and LangFlow remain menu-only; they continue to decline
reservation actions.

## Functional requirements

1. Maintain restaurant tables in SQLite and seed the initial inventory during database
   initialization without duplicating existing rows:

   | Table | Seats |
   | --- | ---: |
   | T1, T2, T3 | 2 |
   | T4, T5, T6 | 4 |
   | T7 | 6 |
   | T8 | 8 |

2. A guest can view available start slots for a requested date and party size, create a
   draft locally, review its assigned table and time, and explicitly confirm it.
3. A confirmed booking requires guest name, contact information, date/time, and a party
   size from 1 through 8. The service generates the reservation reference; clients
   cannot provide it.
4. The service assigns the smallest-capacity available table that fits the party. For an
   equal capacity, choose the stable ascending table name. Tables cannot be combined.
5. Administrators can list reservations, inspect guest contact details, and transition
   statuses through permitted lifecycle transitions.
6. A guest can look up one reservation, modify it, or cancel it only by presenting its
   reservation reference and its original contact value. Public routes never list all
   reservations and never disclose another guest's contact data.
7. A successful repeated confirmation of the same guest draft must return the original
   reservation rather than create a second reservation.
8. A failed modification leaves the original reservation unchanged.
9. Streamlit remains a supported interface and uses the same service layer as FastAPI.

## Business rules

- Restaurant time zone is configured by `DINEFLOW_RESTAURANT_TIME_ZONE`, defaulting to
  `Asia/Kolkata`. It must be an IANA zone accepted by Python `zoneinfo`.
- Opening hours are 11:00 inclusive to 22:00 inclusive in restaurant local time.
- A reservation lasts exactly 90 minutes. Valid starts are at 30-minute intervals from
  11:00 through 20:30; the calculated end must be no later than 22:00.
- A booking date/time must be in the future and no more than 30 calendar days ahead in
  restaurant local time. The exact handling of a same-day time equal to `now` is
  invalid; starts must be strictly later than the service's injected/current clock.
- Party size is an integer from 1 through 8. A party larger than the largest table is
  rejected rather than split.
- Only `confirmed` and `seated` reservations occupy a table. `completed`, `cancelled`,
  and `no_show` do not. A pending/draft state is deliberately not persisted.
- Two commitments overlap when `existing.start_at < proposed.end_at` and
  `existing.end_at > proposed.start_at`; adjacent reservations are permitted.
- Cancellation is allowed only while status is `confirmed` and the reservation start is
  still in the future. There is no guest modification/cancellation once the start time
  has arrived.
- No deposit or payment is collected.

## Lifecycle

`draft` is UI or graph state only and is never a database status.

| From | Permitted next statuses |
| --- | --- |
| `confirmed` | `seated`, `cancelled`, `no_show` |
| `seated` | `completed` |
| `completed` | none |
| `cancelled` | none |
| `no_show` | none |

The service rejects all other changes. `confirmed -> cancelled` additionally applies the
before-start rule. Only administrator/staff operations may mark `seated`, `completed`, or
`no_show`.

## Data model

All timestamps are stored as ISO 8601 UTC text, with an offset, and are converted to the
configured restaurant time zone for validation and display.

```sql
CREATE TABLE restaurant_tables (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE reservations (
    id INTEGER PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE,
    table_id INTEGER NOT NULL REFERENCES restaurant_tables(id),
    guest_name TEXT NOT NULL,
    guest_contact TEXT NOT NULL,
    party_size INTEGER NOT NULL CHECK (party_size BETWEEN 1 AND 8),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'confirmed', 'seated', 'completed', 'cancelled', 'no_show'
    )),
    confirmation_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX reservations_table_time_idx
    ON reservations (table_id, start_at, end_at, status);
CREATE INDEX reservations_reference_idx ON reservations (reference);
```

`reference` is generated with `secrets.token_urlsafe` (or equivalent) and is a
non-predictable, URL-safe public identifier. `confirmation_key` is a non-predictable
idempotency key generated by the browser/graph draft and is never reused for a different
payload. It is stored as supplied after bounded format validation. This simple local
project stores `guest_contact` as supplied; it does not claim production-grade secret
storage or authentication.

`updated_at` is set by the reservation service on each permitted update. The table seed
uses insert-if-missing semantics so application restarts do not overwrite an
administrator's future table changes.

### Transaction and concurrency contract

SQLite has no exclusion constraint for time ranges, so allocation is one write
transaction: `BEGIN IMMEDIATE`, first look up the confirmation key, query active tables
in `capacity, name` order, check each table's blocking overlap, insert the reservation
for the first candidate, then commit. `BEGIN IMMEDIATE` serializes competing writers;
the transaction rechecks availability after obtaining the write lock. A busy/locked
database becomes a bounded, retryable “please try again” API error rather than a
double-booking.

A modification uses the same transaction: authorize and load the existing reservation,
validate the new request, exclude the reservation itself during allocation, find a table,
and update atomically. If no table is available or validation fails, it rolls back and
the original row remains unchanged.

## Deterministic service contract

`reservation_service.py` owns parsing and all rules. It accepts an injected clock and
time zone in tests. Its public operations are intentionally small:

- `find_available_slots(date, party_size, ...)`: returns valid start slots and their
  smallest suitable available table name, without reserving either.
- `create_reservation(..., confirmation_key)`: validates, allocates, and atomically
  creates or idempotently returns one confirmed reservation.
- `lookup_guest_reservation(reference, guest_contact)`: returns a guest-safe view.
- `modify_guest_reservation(reference, guest_contact, ...)`: authorizes, revalidates,
  reallocates, and atomically updates a confirmed future reservation.
- `cancel_guest_reservation(reference, guest_contact)`: authorizes and performs the
  allowed cancellation transition.
- `list_admin_reservations(...)`, `get_admin_reservation(...)`, and
  `update_reservation_status(...)`: staff-facing operations.

The service, not UI/API/LLM code, computes `end_at`, picks a table, checks the
idempotency key, verifies authorization, and applies status transitions.

## API contracts

The existing application has no authentication. “Admin” routes are explicitly internal
development/staff endpoints for this learning project, to be mounted in the existing
admin UI only; a later authentication milestone must protect them before public use.

### Public guest routes

| Method and route | Request / response | Notes |
| --- | --- | --- |
| `GET /reservations/availability?date=YYYY-MM-DD&party_size=1..8` | slot list with local `start_at`, `end_at`, and no guest data | Does not hold a table. Invalid date/party values return 422/400. |
| `POST /reservations` | `guest_name`, `guest_contact`, local ISO `start_at`, `party_size`, `confirmation_key`; guest-safe reservation response | Returns 201 for a new record and 200 for an idempotent replay. A client must send an explicit `confirmed: true` field. |
| `POST /reservations/lookup` | `reference`, `guest_contact`; guest-safe response | Generic not-found/authorization response prevents contact probing. |
| `PATCH /reservations/lookup/{reference}` | `guest_contact`, new `start_at` and/or `party_size` | Only a future confirmed reservation may be modified. |
| `POST /reservations/lookup/{reference}/cancel` | `guest_contact` | Only a future confirmed reservation may be cancelled. |

Guest-safe responses contain reference, assigned table name, party size, local start/end,
status, and guest name. They omit `guest_contact`, internal numeric IDs, and confirmation
keys. Contact values are trimmed; email-like values are case-folded, while non-email
contacts (including phone numbers) are preserved without assuming an Indian format.

### Internal admin routes

| Method and route | Purpose |
| --- | --- |
| `GET /admin/reservations` | Filtered/paginated list including contact data for service staff. |
| `GET /admin/reservations/{reference}` | Full staff view. |
| `PATCH /admin/reservations/{reference}/status` | Apply a permitted staff lifecycle transition. |

The current project has no pagination convention. The first implementation may use a
bounded `date`/`status` filter and return all matching records; pagination is deferred
unless the learning dataset needs it.

All request models use existing strict Pydantic conventions (`extra='forbid'`), bounded
field lengths, and typed party sizes. Responses distinguish validation/unavailable slot
errors (400/409) from unknown/unauthorized guest lookup (a single 404 message) without
leaking contacts or availability of a particular reference.

## User experience requirements

### Next.js guest booking

- Add a customer-facing `/reservations` route using the existing Parisian design tokens,
  responsive shell, buttons, notices, and accessible form controls.
- Collect name, contact, date, party size, and available time slot. Slot availability is
  fetched only after valid date/party inputs; changing either clears the chosen slot.
- Present a review panel with duration, assigned table, guest details, and an explicit
  confirmation control before `POST /reservations`.
- Use a generated per-draft confirmation key that remains stable through a retry but is
  regenerated after success or material draft edits.
- Show loading skeleton/disabled controls, an empty “no slots available” state, an
  unavailable-slot conflict state that returns the guest to availability, success with
  reference and lookup guidance, and clear recoverable error messages.
- Include an accessible lookup/modify/cancel journey, with labelled inputs, keyboard
  operability, visible focus, `aria-live` status notices, and no contact value echoed in
  browser URLs.

### Next.js admin dashboard

- Add a reservations section to the existing service ledger, with date/status filters,
  loading/error/empty states, table and party information, contact details only in the
  internal staff view, and controls limited to permitted next transitions.
- On narrow screens, reservation records stack rather than rely on a wide table.

### Streamlit

- Add guest reservation and staff reservation-management pages/forms using the same
  deterministic service. Preserve the current menu/order pages and avoid copying rules
  into Streamlit.

## Isolated LangGraph reservation workflow (subsequent milestone)

Create a dedicated `ReservationGraphAssistant` rather than widening the existing order
graph. It has its own typed state, endpoints, and checkpoint namespace/database path.
It follows this path:

```text
classify reservation intent
  -> structured field extraction
  -> deterministic validate / availability lookup
  -> clarify missing or invalid fields
  -> reservation draft (no database reservation)
  -> explicit approve/reject interrupt
  -> deterministic create_reservation revalidation and write
```

The model may extract `guest_name`, contact, requested local date/time, and party size.
It cannot select a table, calculate the end time, declare availability, generate a
reference, or write SQL. A service-created draft contains canonical slots/table choice;
approval must include the graph-issued draft confirmation key. On resume,
`create_reservation` rechecks the same availability in its write transaction. An occupied
slot returns a safe conflict and asks for a new selection, with no write. Repeated graph
resume is rejected by completed-checkpoint state; service idempotency also protects the
crash/retry window.

No change is made to `POST /chat`, `/langflow/chat`, LangChain tools, or LangFlow custom
components in this feature. They remain menu-only and have no reservation write tools.

## Edge cases

- Reject malformed/offset-less dates, invalid IANA time zone configuration, past starts,
  starts beyond 30 days, non-30-minute starts, starts/ends outside hours, and DST-invalid
  local times where applicable.
- Return no slots for a valid date/party when all suitable tables are blocked; do not
  offer a larger unavailable table or combine tables.
- Adjacent 90-minute reservations at the same table are valid; any positive overlap is
  not.
- A table made inactive is excluded from new availability/allocation but retained for
  historical reservations.
- The table chosen by an availability preview is advisory only. Confirming revalidates;
  a concurrently claimed slot may return unavailable.
- Contact/reference mismatch and unknown reference return the same guest-facing 404.
- Replayed confirmation with the same key but a different payload returns a conflict,
  never changes the original booking.
- Admin cancellation follows the same before-start policy unless a later policy
  explicitly grants staff an override.

## Measurable acceptance criteria

1. Schema initialization creates and idempotently seeds eight database-driven tables.
2. For every party size 1–8, allocation selects the smallest active capable table, then
   the lexicographically first equal-capacity table.
3. Valid reservation starts are precisely 30-minute intervals from 11:00 to 20:30 and
   every persisted end is exactly 90 minutes later and no later than 22:00 local time.
4. Tests show a reservation cannot be created in the past, after 30 days, outside hours,
   off interval, with party size outside 1–8, or without all required guest fields.
5. Concurrent attempts for the final suitable table/time produce at most one confirmed
   reservation and no overlapping active rows.
6. Repeating the same confirmation key creates one row and returns the same reference;
   a mismatched replay creates no row.
7. Failed modification leaves all original reservation values intact; successful
   modification may reassign to the smallest currently suitable table.
8. Only the listed status transitions succeed; cancellation at or after start fails.
9. Public routes expose neither unrestricted reservation lists nor guest contact data.
10. Guest/admin Next.js and Streamlit flows cover loading, empty, success, error, and
    unavailable states without embedding allocation logic.
11. Graph tests prove no persisted reservation before approval, pre-write revalidation,
    safe rejection/retry behavior, and no direct model database access.
12. Existing order/menu Python regressions and frontend tests remain green.

## Remaining limitations and decisions

- Contact validation intentionally accepts a required trimmed 3–254-character string,
  case-insensitive only for email-like values; phone normalization is deferred to avoid a
  dependency and locale assumption.
- How an unauthenticated guest receives a reference after losing the success screen.
  This scope provides manual reference/contact lookup only; email/SMS delivery is out of
  scope.
- The default configured time zone is `Asia/Kolkata`; deployments may override it with the
  `DINEFLOW_RESTAURANT_TIME_ZONE` IANA setting.
- There is no staff authentication yet. Admin endpoints are acceptable for local learning
  use but must not be exposed publicly until authentication/authorization exists.
