# LangChain Restaurant Assistant

This milestone adds a deliberately small, local-only LangChain assistant. It can answer menu questions, but it cannot create orders or modify any restaurant record. The deterministic SQLite service remains the source of truth.

## Execution flow

```text
Customer message + up to 10 prior turns
                |
POST /chat or Streamlit Customer Assistant
                |
RestaurantAssistant.ask()
                |
LangChain create_agent + ChatOllama
                |
Read-only menu tool(s) -> existing menu service -> SQLite
                |
Tool result -> model response + debug tool trace
```

## ChatOllama

`RestaurantAssistant` configures the local model through environment variables. `OLLAMA_MODEL` defaults to `llama3.2:3b`; `OLLAMA_BASE_URL` defaults to Ollama's local endpoint. Temperature zero makes outputs less variable for learning and testing.

```python
model = ChatOllama(
    model=self.model_name,
    base_url=self.base_url,
    temperature=0,
)
```

No paid API key or cloud provider is required. The model must already be installed locally with Ollama.

## System prompt and agent creation

The system prompt defines the boundary: it requires a tool call before a factual menu answer, permits only menu help, and rejects unsupported topics such as order creation. It also tells the model not to make allergen claims.

```python
self.agent = create_agent(
    model=model,
    tools=build_menu_tools(database_path),
    system_prompt=SYSTEM_PROMPT,
)
```

`create_agent` is LangChain's supported agent API. LangGraph is installed as LangChain's internal execution dependency, but this project defines no custom LangGraph workflow.

## Tool decorators and typed arguments

Tools are created in `assistant_tools.py`. The `@tool` decorator turns a typed Python function into a LangChain tool. Type annotations become the tool argument schema the model sees.

```python
@tool
def query_menu(
    category: Category | None = None,
    max_price: str | None = None,
    sort_by: SortBy = "name",
    limit: int | None = None,
) -> str:
    """Filter canonical menu data before sorting and limiting it."""
```

String prices are converted with `Decimal` to integer minor units. Values with more than two decimal places are rejected instead of rounded. `query_menu` has constrained category, availability, and sorting fields; it filters before sorting or applying its bounded limit. It defaults to available items, but can explicitly query unavailable or all items for a customer question. `max_price_inclusive=false` represents strict “under” boundaries.

The LangChain agent has one read-only retrieval tool: `query_menu`. It supports an optional text query, category, minimum/maximum price, availability, price/name sort, and limit. This avoids asking the local model to select between overlapping search, category, and budget tools.

Tools return canonical menu JSON containing price strings, `price_display`, and integer `price_minor` values. They do not receive a write-capable database connection and no order tools are registered.

## Invocation, selection, and execution

The assistant converts the bounded UI/API history into LangChain message objects, appends the newest customer message, and invokes the agent with a recursion limit.

```python
result = self.agent.invoke(
    {"messages": messages},
    config={"recursion_limit": 12},
)
```

For a dessert under a budget, the model can select `query_menu` with `{"category": "Desserts", "max_price": "9", "max_price_inclusive": false}`. LangChain executes that tool, adds a `ToolMessage` with its canonical result, then lets the model compose the final customer-facing answer. The service walks the returned messages to expose tool names, arguments, and results for the API and Streamlit debug panel.

## Conversation history

`POST /chat` accepts only `user` and `assistant` turns and limits history to ten messages. The Streamlit page stores the same kind of turn in `st.session_state`. Tool messages are not accepted from clients; they are generated only by LangChain during the current invocation.

## Failure handling

- Invalid request bodies receive FastAPI validation errors.
- Local model connection failures, malformed tool interactions, and other model errors become a clear HTTP 503 response.
- An excessive tool loop becomes a friendly recursion-limit error.
- Empty tool results are passed to the model, whose prompt requires it to state that the requested information is unavailable.

## Local-model limitations

`llama3.2:3b` is small enough for local learning, but it may be slower and less reliable at following tool instructions than larger models. Tool use was smoke-tested locally in this milestone, but it should not be treated as a guarantee that every prompt will lead to the ideal tool selection. The app mitigates that limitation by exposing the tool trace, constraining tools to canonical read-only data, and keeping all writes outside the agent.

## Testing the local model

The normal test suite uses a fake agent so it is fast and independent of Ollama. The opt-in `ollama` test verifies a real model call and asserts that it produced a canonical menu-tool result:

```powershell
$env:PYTHONPATH = "src"
$env:DINEFLOW_RUN_OLLAMA_SMOKE = "1"
pytest -m ollama
```

Run `ollama list` first and ensure the configured `OLLAMA_MODEL` is installed. This test intentionally remains separate from the default suite because it depends on a local service and model behavior.
