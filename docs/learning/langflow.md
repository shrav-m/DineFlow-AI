# LangFlow integration

The exported [`flows/DineFlow-AI.json`](../../flows/DineFlow-AI.json) contains a Chat Input, Agent, and Chat Output. DineFlow invokes the separately running flow with `POST /api/v1/run/{flow_id}` using `input_value`, `input_type="chat"`, `output_type="chat"`, a generated session ID, and an `x-api-key` header when configured.

`LangFlowService` treats the response as untrusted: it extracts text from the returned output tree and reports malformed, timeout, authentication, and connection failures without logging the key. The FastAPI adapter is `POST /langflow/chat`; it does not replace the LangChain or LangGraph assistants.

Configure `DINEFLOW_LANGFLOW_URL`, `DINEFLOW_LANGFLOW_FLOW_ID`, and `LANGFLOW_API_KEY`. LangFlow is intentionally run outside this project virtual environment.
