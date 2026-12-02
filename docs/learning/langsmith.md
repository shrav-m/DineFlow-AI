# LangSmith tracing in DineFlow

## Enable it

Tracing is optional. Install dependencies with `pip install -r requirements.txt`, then set:

```text
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=...
LANGSMITH_PROJECT=dineflow-ai
```

When `LANGSMITH_TRACING` is false or absent, the same assistants run without sending LangSmith traces. DineFlow does not load `.env` itself; use the supplied start script or load values into the process environment.

## Trace hierarchy

`DineFlow-LangChain` is the root trace for the read-only LangChain menu assistant. LangChain's automatic tracing can add child model and tool runs below it.

`DineFlow-LangGraph` is the root trace for a graph invocation, and `DineFlow-LangGraph Resume` records a confirmation resume. Native LangGraph/LangChain child runs can appear beneath these roots when automatic tracing is enabled.

`DineFlow-LangFlow` is the root trace for the local LangFlow adapter. Its `DineFlow-LangFlow API Request` child is a custom `@traceable` tool span around the HTTP request.

The external HTTP span is only a client-side observation. LangFlow keeps its native internal tracing enabled, but DineFlow does not implement trace-context propagation, so an external request trace and an internal LangFlow trace must not be treated as linked.

## Recorded details and safety

The root traces use `dineflow`, `assistant`, and framework tags. They record the framework, generated session ID (LangChain) or thread ID (LangGraph/LangFlow), model name where it is known, and automatic LangSmith duration/status. Successful outputs also include a measured request duration. LangChain tool names are recorded when tool calls occur; LangGraph records its execution path and workflow status; LangFlow records a response `run_id` only when the server provides one.

The custom LangFlow request input deliberately includes only the URL, flow ID, and session ID. It does not trace the API key or authentication headers. Passwords are not supplied to assistant trace functions. As with any observability system, menu/chat content may be traced when enabled, so use suitable project access controls and do not send secrets in chat messages.

## Current limitations

- Local-model structured extraction is inconsistent.
- Some graph prompts inject unnecessary conversation context.
- Historical workflow state can remain `running` after a successful submission.
- Historical checkpoints can retain draft status after confirmation.
- Crash-window idempotency for submission remains deferred.

## Deterministic evaluation

The `DineFlow-Menu-Evaluation` dataset is revised in place by `evaluations/create_dataset.py`. Revision `2026-12-02-tool-contract-v5` is stored on each LangSmith example as `dataset_revision`; the script updates matching questions and adds only missing ones, so it does not duplicate examples or alter prior experiments. Each factual-menu reference records the same `query_menu` semantic contract for LangChain and LangFlow. Tool selection verifies a recorded execution and required arguments, normalizing only canonical boolean/integer strings and the documented `query_menu` availability default; incorrect availability, categories, price boundaries, sorting, and limits fail.

Run a live experiment only after the local services and LangSmith credentials are configured:

```powershell
python evaluations/create_dataset.py
python evaluations/run_evaluation.py --assistant langchain
python evaluations/run_evaluation.py --assistant langflow
```

Each request starts with empty history. The runner normalizes both API responses to an answer, tool calls, measured latency, available token metadata, and raw response. For LangFlow, tool names are extracted from nested `content_blocks` `tool_use` entries and de-duplicated by call ID (or name/arguments when no ID exists). Token metadata remains `None` when the endpoint does not expose it; the runner never converts unavailable usage to zero.

The deterministic evaluators check response validity, required items, item-price associations, tool use and selection, budget constraints, explicit behavioural cases, and an all-applicable-checks `overall_pass`. Keyword and name matching cannot prove factual grounding, recommendation quality, tone, or semantic equivalence. Review those cases manually; no LLM judge is used.

## LangGraph transactional evaluation

`DineFlow-Order-Evaluation` revision `2026-12-01-order-v1` contains ten structured order cases: single and multi-item extraction, nonexistent items, invalid and missing quantities, approval, rejection, repeated confirmation, and menu price/availability changes before confirmation. Run it explicitly with:

```powershell
python evaluations/create_order_dataset.py
python evaluations/run_order_evaluation.py --run
```

The runner loads the project `.env`, uses local Ollama through the actual `RestaurantGraphAssistant`, and executes sequentially. Every case creates a temporary restaurant database, temporary checkpoint database, predictable two-item menu, and new thread ID. It inspects the order table before the initial invocation, after the confirmation pause, and after any requested resume; the application database is never opened or changed.

The order evaluators are deterministic: item/quantity extraction, total, workflow status, no-write-before-confirmation, final database count, repeated-confirmation rejection, and `overall_pass`. They do not use an LLM judge.

The existing comparison baseline is `DineFlow-LangChain-5038ad65`: item accuracy 50%, price accuracy 33.3%, tool accuracy 88.9%, and manual behavioural accuracy 30%. The first LangFlow comparison reported 0% tool-selection accuracy despite verified `search_menu` execution; that number is not comparable after the nested `content_blocks` extraction correction, and no replacement live run was performed here.

Known limitations remain: local structured extraction can vary, malformed or ambiguous requests may never reach a confirmation pause, the historical graph-status/draft issues remain unfixed, and experiment-level token usage depends on provider metadata that current local endpoints may not return. This evaluation is not crash-recovery or idempotency infrastructure.

## One evaluation-driven improvement cycle

### Evidence and root causes

The failed `DineFlow-LangGraph-Order-d7e4d67e` experiment did not establish that deterministic totals or writes were wrong: every root run failed while cleaning up a temporary SQLite file on Windows. Approval/rejection cases also attempted a resume after the graph had already completed. The runner now closes every owned restaurant and checkpoint connection, checks the actual interrupt before resuming, and records a missing draft/model failure as an evaluation failure without a write.

For the menu assistants, the baseline showed poor tool selection and unsupported/social responses. The LangChain budget tool previously exposed validation text to customers, while its descriptions did not sharply distinguish named-dish, category, and budget calls. LangFlow's visual `Menu Search Tool` performs substring search only, so it cannot deterministically enforce a numeric budget by itself.

### Changes and acceptance criteria

- LangChain uses clearer tool contracts, accepts common displayed currency prefixes for deterministic budget parsing, returns customer-safe validation guidance, and handles unambiguous greetings, farewells, and unsupported write requests without a tool.
- LangGraph routes explicit `order`/`add` requests reliably, performs a narrow deterministic fallback only for explicit quantity-plus-menu-name phrases against the current available menu, and marks terminal non-submission states as completed workflow runs. Ambiguous phrases continue through the existing structured extractor. Canonical validation, price/availability revalidation, and explicit confirmation are unchanged.
- LangFlow remains a visual flow. In the visual editor, update the Agent Instructions to: answer greetings directly; decline orders, reservations, payments, and unrelated requests; use Menu Search for named dishes/categories; call it with `all` before a budget recommendation; and reproduce returned `₹` prices exactly. For deterministic budget enforcement, update the custom `Menu Search Tool` to accept an optional numeric `maximum_price`, validate it with `Decimal`, filter before emitting results, and return a friendly validation message. Do not let the agent calculate or reformat prices.

Acceptance is that deterministic tests pass, malformed budget input never reaches customers as raw validation text, explicit order phrases can reach the draft/confirmation path from the current menu, and a resume is never attempted without an interrupt.

### Comparison record

| Assistant | Before | After rerun |
| --- | --- | --- |
| LangChain | Overall 30%; price 33%; tool selection/budget/social failures | Not run in this change; rerun placeholder |
| LangFlow | Overall 30%; applicable price 100%; budget/scope failures | Not run; visual-editor changes required |
| LangGraph | Overall 10%; item/quantity 10%; total 0%; confirmation 100%; side effects 80% | Not run; harness and extraction-path fixes ready |

Run all experiments manually after applying any LangFlow visual-editor changes:

```powershell
python evaluations/create_dataset.py
python evaluations/run_evaluation.py --assistant langchain
python evaluations/run_evaluation.py --assistant langflow
python evaluations/create_order_dataset.py
python evaluations/run_order_evaluation.py --run
```
