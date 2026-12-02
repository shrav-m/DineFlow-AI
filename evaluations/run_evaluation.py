"""Run a named LangSmith experiment against one locally running DineFlow assistant."""

from __future__ import annotations

import argparse
import json
import time
from typing import Any

import httpx
from langsmith import Client

from evaluators import behaviour_accuracy, budget_compliance, item_accuracy, overall_pass, price_accuracy, response_validity, tool_selection_accuracy, tool_usage_accuracy

from pathlib import Path
from dotenv import load_dotenv

load_dotenv(
    dotenv_path=Path(__file__).resolve().parents[1] / ".env",
    override=True
)

DATASET_NAME = "DineFlow-Menu-Evaluation"
ENDPOINTS = {"langchain": "http://127.0.0.1:8000/chat", "langflow": "http://127.0.0.1:8000/langflow/chat"}


def normalize_response(assistant: str, result: dict[str, Any], latency_seconds: float) -> dict[str, Any]:
    """Normalize documented API responses without inventing unavailable data."""
    answer = result.get("response") if isinstance(result.get("response"), str) else None
    tool_calls = _langchain_tool_calls(result) if assistant == "langchain" else extract_langflow_tool_calls(result.get("raw"))
    if not isinstance(tool_calls, list):
        tool_calls = []
    return {
        "answer": answer,
        "assistant": assistant,
        "tool_calls": tool_calls,
        "latency_seconds": round(latency_seconds, 3),
        "token_metadata": _find_token_metadata(result),
        "raw_response": result,
    }


def _langchain_tool_calls(result: dict[str, Any]) -> list[dict[str, Any] | str]:
    """Prefer the endpoint's executed debug records, which retain call arguments."""
    records = result.get("tool_results")
    if isinstance(records, list):
        calls = [
            {"name": record["name"], "arguments": record.get("arguments")}
            for record in records
            if isinstance(record, dict) and isinstance(record.get("name"), str)
        ]
        if calls:
            return calls
    executed = result.get("executed_tools", [])
    return executed if isinstance(executed, list) else []


def extract_langflow_tool_calls(raw: Any) -> list[dict[str, Any]]:
    """Read LangFlow ``tool_use`` blocks and de-duplicate mirrored event data."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            if str(value.get("type", "")).casefold() in {"tool_use", "tool_call"}:
                name = value.get("name") or value.get("tool_name")
                if isinstance(name, str) and name:
                    arguments = value.get("tool_input", value.get("input", value.get("args", value.get("arguments"))))
                    call_id = value.get("id") or value.get("tool_call_id")
                    signature = str(call_id) if call_id else f"{name}:{json.dumps(arguments, sort_keys=True, default=str)}"
                    if signature not in seen:
                        seen.add(signature)
                        found.append({"name": name, "arguments": arguments})
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(raw)
    return found


def target_function(inputs: dict[str, Any], *, assistant: str) -> dict[str, Any]:
    """Use empty history for each example, creating an independent conversation."""
    started = time.perf_counter()
    response = httpx.post(ENDPOINTS[assistant], json={"message": inputs["question"], "history": []}, timeout=180)
    response.raise_for_status()
    return normalize_response(assistant, response.json(), time.perf_counter() - started)


def _find_token_metadata(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        for key in ("usage_metadata", "token_usage", "usage"):
            metadata = value.get(key)
            if isinstance(metadata, dict):
                return metadata
        for child in value.values():
            found = _find_token_metadata(child)
            if found is not None:
                return found
    if isinstance(value, list):
        for child in value:
            found = _find_token_metadata(child)
            if found is not None:
                return found
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assistant", choices=sorted(ENDPOINTS), required=True)
    args = parser.parse_args()
    Client().evaluate(
        lambda inputs: target_function(inputs, assistant=args.assistant),
        data=DATASET_NAME,
        evaluators=[response_validity, item_accuracy, price_accuracy, tool_usage_accuracy, tool_selection_accuracy, budget_compliance, behaviour_accuracy, overall_pass],
        experiment_prefix=f"DineFlow-{args.assistant.title()}",
        max_concurrency=1,
    )
    print(f"Evaluation completed for {args.assistant}; each example used empty history.")


if __name__ == "__main__":
    main()
