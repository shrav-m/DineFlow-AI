"""Minimal HTTP adapter for the separately running local LangFlow flow."""

from __future__ import annotations

import os
import time
from typing import Any

import httpx
from langsmith import get_current_run_tree, traceable


class LangFlowError(RuntimeError):
    pass


class LangFlowService:
    def __init__(self, *, url: str | None = None, flow_id: str | None = None, api_key: str | None = None) -> None:
        self.url = (url or os.getenv("DINEFLOW_LANGFLOW_URL", "http://127.0.0.1:7860")).rstrip("/")
        self.flow_id = flow_id or os.getenv("DINEFLOW_LANGFLOW_FLOW_ID", "")
        self.api_key = api_key or os.getenv("LANGFLOW_API_KEY", "")

    @traceable(
        name="DineFlow-LangFlow",
        run_type="chain",
        tags=["dineflow", "assistant", "langflow"],
        metadata={"assistant_framework": "langflow"},
        process_inputs=lambda inputs: {"message": inputs.get("message"), "session_id": inputs.get("session_id")},
        process_outputs=lambda output: {
            "success": True,
            "request_duration_ms": output.get("latency_ms"),
            "langflow_run_id": output.get("langflow_run_id"),
        },
    )
    def chat(self, message: str, session_id: str) -> dict[str, Any]:
        if not self.flow_id:
            raise LangFlowError("DINEFLOW_LANGFLOW_FLOW_ID is not configured.")
        payload = {"input_value": message, "input_type": "chat", "output_type": "chat", "session_id": session_id}
        _add_trace_metadata({"session_id": session_id})
        started = time.perf_counter()
        try:
            raw = _request_langflow(self.url, self.flow_id, payload, self.api_key)
        except httpx.TimeoutException as error:
            raise LangFlowError("LangFlow timed out.") from error
        except httpx.HTTPStatusError as error:
            if error.response.status_code in {401, 403}:
                raise LangFlowError("LangFlow authentication failed.") from error
            raise LangFlowError(f"LangFlow returned HTTP {error.response.status_code}.") from error
        except (httpx.HTTPError, ValueError) as error:
            raise LangFlowError("LangFlow is unavailable or returned invalid JSON.") from error
        text = _find_text(raw)
        if not text:
            raise LangFlowError("LangFlow response did not contain assistant text.")
        run_id = _find_run_id(raw)
        _add_trace_metadata({"langflow_run_id": run_id} if run_id else {})
        return {"response": text, "latency_ms": round((time.perf_counter() - started) * 1000, 1), "raw": raw,
                "metadata": raw.get("session_id") if isinstance(raw, dict) else None, "langflow_run_id": run_id}


@traceable(
    name="DineFlow-LangFlow API Request",
    run_type="tool",
    tags=["dineflow", "assistant", "langflow", "external-api"],
    metadata={"assistant_framework": "langflow"},
    # Deliberately omit api_key and request headers from the trace input.
    process_inputs=lambda inputs: {
        "langflow_url": inputs.get("url"),
        "flow_id": inputs.get("flow_id"),
        "session_id": inputs.get("payload", {}).get("session_id"),
    },
    process_outputs=lambda raw: {"success": True, "langflow_run_id": _find_run_id(raw)},
)
def _request_langflow(url: str, flow_id: str, payload: dict[str, str], api_key: str) -> Any:
    headers = {"x-api-key": api_key} if api_key else {}
    response = httpx.post(f"{url}/api/v1/run/{flow_id}", json=payload, headers=headers, timeout=30)
    response.raise_for_status()
    return response.json()


def _find_text(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in ("text", "message", "output"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key]
        for child in value.values():
            found = _find_text(child)
            if found:
                return found
    if isinstance(value, list):
        for child in value:
            found = _find_text(child)
            if found:
                return found
    return None


def _find_run_id(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in ("run_id", "runId"):
            if isinstance(value.get(key), str) and value[key]:
                return value[key]
        for child in value.values():
            found = _find_run_id(child)
            if found:
                return found
    if isinstance(value, list):
        for child in value:
            found = _find_run_id(child)
            if found:
                return found
    return None


def _add_trace_metadata(metadata: dict[str, Any]) -> None:
    """Add safe runtime details only when a LangSmith run is active."""
    run_tree = get_current_run_tree()
    if run_tree is not None and metadata:
        run_tree.add_metadata(metadata)
