# LangGraph Workflow Orchestration

Milestone 4 adds an explicit workflow without replacing the smaller LangChain menu assistant. This makes every order-draft decision visible while preserving the SQLite services as the source of truth.

## State

`RestaurantState` in `src/dineflow/graph_service.py` is a `TypedDict`. It carries the customer message, bounded conversation, structured intent and requested items, canonical validated items, invalid items, total, draft, response, errors, and execution path. The path and errors use `operator.add` reducers, so every node appends its actual work instead of overwriting earlier steps.

```python
class RestaurantState(TypedDict, total=False):
    user_message: str
    intent: Intent
    requested_items: list[dict[str, Any]]
    validated_items: list[dict[str, Any]]
    total_amount: int
    order_draft: dict[str, Any]
    execution_path: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]
```

## Graph structure

This is the compiled workflow represented in Mermaid notation. The Streamlit LangGraph Assistant displays `graph.get_graph().draw_mermaid()` from the running graph rather than a hardcoded path.

```mermaid
flowchart TD
    START --> classify_intent
    classify_intent -->|menu_question| answer_menu_question --> END
    classify_intent -->|order_request| extract_order_items --> validate_order_items
    classify_intent -->|unsupported| handle_unsupported_request --> END
    validate_order_items -->|valid| calculate_total --> generate_order_draft --> END
    validate_order_items -->|clarify| request_clarification --> END
```

`StateGraph(RestaurantState)` registers each named node, `add_edge` describes fixed transitions, and `add_conditional_edges` routes using `route_intent` and `route_validation`.

```python
workflow.add_edge(START, "classify_intent")
workflow.add_conditional_edges("classify_intent", self.route_intent, {
    "menu_question": "answer_menu_question",
    "order_request": "extract_order_items",
    "unsupported": "handle_unsupported_request",
})
return workflow.compile()
```

## Node responsibilities

- `classify_intent`: structured LLM result: `menu_question`, `order_request`, or `unsupported`.
- `answer_menu_question`: calls the existing read-only `RestaurantAssistant` node.
- `extract_order_items`: structured LLM extraction of requested names and quantities only.
- `validate_order_items`: exact, deterministic canonical-name, quantity, and availability validation.
- `calculate_total`: uses the existing deterministic order-total service.
- `request_clarification`: explains missing, unknown, unavailable, or invalid requested items.
- `generate_order_draft`: returns an unpersisted draft marked `confirmation_required`.
- `handle_unsupported_request`: states the workflow boundary.

Malformed structured results are caught and become a safe unsupported/clarification state rather than an exception or guessed order.

## Worked draft example

For an extractor result of `[{"name": "Wild Mushroom Risotto", "quantity": 2}]`, state moves as follows:

| Node | Relevant update |
| --- | --- |
| `classify_intent` | `intent="order_request"` |
| `extract_order_items` | `requested_items=[...]` |
| `validate_order_items` | canonical id, `unit_price`, and `line_total` added to `validated_items` |
| `calculate_total` | `total_amount=4200` for a stored price of 2100 |
| `generate_order_draft` | `status="draft"`, `confirmation_required=true`; no SQLite order is created |

The path is `classify_intent → extract_order_items → validate_order_items → calculate_total → generate_order_draft`.

## Invocation and inspection

```python
assistant = RestaurantGraphAssistant(database_path)
state = assistant.invoke("Order 2 Wild Mushroom Risotto", history=[])
print(state["execution_path"])
print(state.get("order_draft"))
```

The API returns the relevant state at `POST /graph/chat`; the Streamlit page shows the latest execution path, draft, and expandable state. This milestone uses synchronous invocation. LangGraph also supports streaming graph updates, but this learning workflow does not need streaming yet.

An opt-in real Ollama smoke test verifies that the actual model executes the graph's intent node:

```powershell
$env:DINEFLOW_RUN_OLLAMA_SMOKE = "1"
pytest -m ollama
```

## LangChain agent versus LangGraph workflow

The existing `/chat` assistant is an agent: it lets the model select among four safe menu tools and returns a tool trace. The `/graph/chat` workflow uses model output only where language understanding is useful, then routes through named, deterministic steps. It reuses the agent for menu answers but makes order-draft validation, totals, and branching independently inspectable and testable.

## Reservation routing and read-only availability

R5.1 adds one parent route and a separate compiled reservation subgraph. It deliberately
shares the parent thread checkpoint rather than adding a second checkpoint database.

```mermaid
flowchart TD
    START --> classify_intent
    classify_intent -->|reservation_request| reservation_workflow --> END
    reservation_workflow --> classify_reservation_operation
    classify_reservation_operation -->|availability| extract_reservation_details
    extract_reservation_details --> validate_reservation_details
    validate_reservation_details -->|complete| check_reservation_availability --> END
    validate_reservation_details -->|missing or ambiguous| clarify_reservation_details --> END
    classify_reservation_operation -->|create/retrieve/modify/cancel| handle_unsupported_reservation_operation --> END
```

The reservation state is intentionally small: operation, date, optional time preference,
party size, service-returned slots, response, errors, and execution path. The structured
model can propose fields only. The graph resolves relative dates in the configured time
zone and obtains slots exclusively through `find_available_slots`; it has no write-capable
tool and creates no reservation record in this milestone.

## Human-in-the-loop confirmation

Milestone 5 compiles the graph with a single process-local `InMemorySaver`. Each conversation supplies a unique `thread_id`, which isolates its checkpoint from other conversations.

```python
self.checkpointer = InMemorySaver()
self.graph = workflow.compile(checkpointer=self.checkpointer)
config = {"configurable": {"thread_id": thread_id}}
```

After a valid draft has ordering context, `confirm_order` pauses. Its interrupt has canonical line items, total, channel, and table number, but performs no write:

```python
decision = interrupt({"type": "order_confirmation", "items": state["validated_items"],
                      "total_amount": state["total_amount"]})
```

The API validates a human `approve` or `reject` decision before resuming the same checkpoint:

```python
self.graph.invoke(Command(resume="approve"), config)
```

Interrupting nodes re-run from their start on resume, so `confirm_order` only reads the decision. The next `submit_order` node revalidates canonical items and price snapshots before its one deterministic write. A changed price returns an updated draft and a fresh interrupt; unavailable items fail without an order.

`GET /graph/state/{thread_id}` exposes `graph.get_state(config)`. A completed thread cannot be resumed again, preventing duplicate creation in this single-process workflow.

```text
generate_order_draft → confirm_order (interrupt)
confirm_order --approve--> submit_order → END
confirm_order --reject--> cancel_order → END
submit_order --price changed--> confirm_order (fresh interrupt)
```

### In-memory limitation

`InMemorySaver` is intentionally process-local. Restarting FastAPI or Streamlit loses unfinished threads, and multiple backend processes do not share checkpoints. Persistent checkpointing is deliberately deferred.

## Persistent SQLite checkpoints and short-term memory

Milestone 6 uses `SqliteSaver` for normal application runs and retains `InMemorySaver` for isolated tests. The checkpoint path defaults to `data/checkpoints.db` and is configurable with `DINEFLOW_CHECKPOINT_DATABASE_PATH`. `RestaurantGraphAssistant.close()` closes its owned SQLite connection.

```python
connection = sqlite3.connect(checkpoint_path, check_same_thread=False)
checkpointer = SqliteSaver(connection)
checkpointer.setup()
graph = workflow.compile(checkpointer=checkpointer)
```

The state now uses an `operator.add` reducer for bounded `conversation_messages`; the current customer message is appended once per graph invocation. Existing checkpoints restore paused drafts with the original `thread_id`, and `get_state_history()` powers `GET /graph/history/{thread_id}`. History is inspection-only: this app does not replay historical submission checkpoints against live data.

SQLite checkpoints provide short-term workflow/conversation memory, not long-term semantic memory. They do not replace deterministic database order records. The order service remains the idempotent source of truth; a completed checkpoint cannot be resumed, and revalidation still protects stale drafts.

Completed threads may begin a new turn with the same thread ID; temporary draft fields are reset while the bounded persisted conversation remains. Pending confirmation threads stay locked. For a narrow educational example, phrases such as "three of those" or "the first one" resolve only from prior canonical validated items; ambiguous references request clarification rather than inventing a dish.

## Reservation workflow concepts (R5)

Reservations extend the graph with a separate operation branch rather than giving an LLM
database access. The model may classify intent and extract proposed fields. Deterministic
services validate dates and times, resolve the restaurant time zone, calculate advisory
availability, allocate tables, authorize guests, and perform writes.

This branch demonstrates structured extraction followed by deterministic validation,
checkpointed multi-turn clarification, thread isolation, read-only authorized lookup,
operation-specific draft-bound interrupts, expected-snapshot stale-draft protection,
idempotent confirmation keys, and public-state projection that removes contacts, keys, and
private snapshots. The graph exposes no SQL or write-capable model tool. LangChain and
LangFlow remain menu-only. See the [reservation evaluation report](../features/reservations/evaluation.md)
for measured deterministic/Ollama results and the unverified browser/LangSmith checks.
