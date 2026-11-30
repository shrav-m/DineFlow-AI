"""Minimal HTTP adapter for the separately running local LangFlow flow."""

from __future__ import annotations

import os
import time
from typing import Any

import httpx


class LangFlowError(RuntimeError):
    pass


class LangFlowService:
    def __init__(self, *, url: str | None = None, flow_id: str | None = None, api_key: str | None = None) -> None:
        self.url = (url or os.getenv("DINEFLOW_LANGFLOW_URL", "http://127.0.0.1:7860")).rstrip("/")
        self.flow_id = flow_id or os.getenv("DINEFLOW_LANGFLOW_FLOW_ID", "")
        self.api_key = api_key or os.getenv("LANGFLOW_API_KEY", "")

    def chat(self, message: str, session_id: str) -> dict[str, Any]:
        if not self.flow_id:
            raise LangFlowError("DINEFLOW_LANGFLOW_FLOW_ID is not configured.")
        headers = {"x-api-key": self.api_key} if self.api_key else {}
        payload = {"input_value": message, "input_type": "chat", "output_type": "chat", "session_id": session_id}
        started = time.perf_counter()
        try:
            response = httpx.post(f"{self.url}/api/v1/run/{self.flow_id}", json=payload, headers=headers, timeout=30)
            response.raise_for_status()
            raw = response.json()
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
        return {"response": text, "latency_ms": round((time.perf_counter() - started) * 1000, 1), "raw": raw,
                "metadata": raw.get("session_id") if isinstance(raw, dict) else None}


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
