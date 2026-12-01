"""LangChain restaurant assistant with constrained, read-only menu tools."""

from __future__ import annotations

import os
import json
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langchain_ollama import ChatOllama
from langsmith import get_current_run_tree, traceable

from dineflow.assistant_tools import build_menu_tools


SYSTEM_PROMPT = """You are the DineFlow restaurant menu assistant.
Help customers only with the currently available menu: dishes, descriptions, categories,
recommendations based on available items, and prices. For every factual menu question,
call query_menu before answering and treat its results as the only source of truth. Never
invent dishes, prices, availability, ingredients, dietary or allergen claims. If it returns
no matches, say so clearly. Quote `price_display` verbatim; do not add or change currency.

Populate query_menu deliberately: use query for an exact dish lookup or text search; use
category for one of its exact categories; combine category and max_price for a budget
recommendation; set max_price_inclusive=false for “under” or “less than”, and true for
“at most” or “or less”. For the cheapest or most expensive matching item, use price_asc or
price_desc with limit=1. Use availability=available unless the customer explicitly asks
about unavailable items. Omit every unused optional argument; never pass the text "none"
or an unsupported enum value. Examples are general patterns: a named dish uses query alone;
the cheapest dessert uses category=Desserts, sort_by=price_asc, limit=1; desserts under a
budget combine category, max_price, and max_price_inclusive=false.

Politely decline requests about orders, payments, reservations, inventory, or unrelated
topics. You cannot create, change, or submit orders. Keep responses concise and customer-friendly."""


class AssistantError(RuntimeError):
    """Raised when the local model cannot provide a usable response."""


class RestaurantAssistant:
    """A thin wrapper around LangChain's supported create_agent API."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        model_name: str | None = None,
        base_url: str | None = None,
        agent_factory: Callable[..., Any] = create_agent,
        model_factory: Callable[..., Any] = ChatOllama,
    ) -> None:
        self.model_name = model_name or os.getenv("OLLAMA_MODEL", "llama3.2:3b")
        self.base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        model = model_factory(model=self.model_name, base_url=self.base_url, temperature=0)
        self.agent = agent_factory(
            model=model,
            tools=build_menu_tools(database_path),
            system_prompt=SYSTEM_PROMPT,
        )

    @traceable(
        name="DineFlow-LangChain",
        run_type="chain",
        tags=["dineflow", "assistant", "langchain"],
        metadata={"assistant_framework": "langchain"},
        process_inputs=lambda inputs: {
            "message": inputs.get("message"),
            "history_turns": len(inputs.get("history", ())),
        },
        process_outputs=lambda output: {
            "success": True,
            "request_duration_ms": output.get("request_duration_ms"),
            "tool_calls": output.get("executed_tools", []),
        },
    )
    def ask(self, message: str, history: Sequence[dict[str, str]] = (), *, session_id: str | None = None) -> dict[str, Any]:
        """Invoke the agent with a bounded caller-provided conversation history."""
        session_id = session_id or os.urandom(12).hex()
        _add_trace_metadata({"session_id": session_id, "model_name": self.model_name})
        started = time.perf_counter()
        simple_response = _simple_response(message)
        if simple_response is not None:
            return {"response": simple_response, "executed_tools": [], "tool_results": [], "request_duration_ms": 0.0}
        messages: list[BaseMessage] = []
        for turn in history:
            content = turn["content"]
            messages.append(HumanMessage(content=content) if turn["role"] == "user" else AIMessage(content=content))
        messages.append(HumanMessage(content=message))
        try:
            result = self.agent.invoke({"messages": messages}, config={"recursion_limit": 12})
        except GraphRecursionError as error:
            raise AssistantError("The assistant reached its tool-use limit. Please try a simpler menu question.") from error
        except Exception as error:
            raise AssistantError(
                f"The local Ollama model '{self.model_name}' is unavailable or returned an invalid response. "
                "Check that Ollama is running and the model is installed."
            ) from error
        response = _extract_response(result["messages"])
        response["request_duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return response


def _add_trace_metadata(metadata: dict[str, Any]) -> None:
    """Add safe runtime details only when a LangSmith run is active."""
    run_tree = get_current_run_tree()
    if run_tree is not None:
        run_tree.add_metadata(metadata)


def _extract_response(messages: Sequence[BaseMessage]) -> dict[str, Any]:
    """Return the final response plus a learner-friendly record of tool activity."""
    calls: dict[str, dict[str, Any]] = {}
    executed_tools: list[str] = []
    debug_tools: list[dict[str, Any]] = []
    assistant_text = ""
    for message in messages:
        if isinstance(message, AIMessage):
            if message.content:
                assistant_text = str(message.content)
            for call in message.tool_calls:
                calls[call["id"]] = {"name": call["name"], "arguments": call["args"]}
        elif isinstance(message, ToolMessage):
            if _is_tool_validation_error(message.content):
                continue
            call = calls.get(message.tool_call_id, {"name": message.name or "unknown", "arguments": {}})
            debug_tools.append({**call, "result": message.content})
            executed_tools.append(call["name"])
    safe_response = _safe_tool_response(debug_tools)
    if safe_response:
        assistant_text = safe_response
    if not assistant_text or _is_raw_json(assistant_text):
        assistant_text = "Please ask about an available dish, category, price, or budget."
    return {"response": assistant_text, "executed_tools": executed_tools, "tool_results": debug_tools}


def _safe_tool_response(debug_tools: Sequence[dict[str, Any]]) -> str | None:
    """Render factual menu answers only from canonical tool data, never model prose."""
    if not debug_tools:
        return None
    matching_items: list[dict[str, Any]] = []
    for tool_result in debug_tools:
        try:
            parsed = json.loads(tool_result["result"])
        except (TypeError, json.JSONDecodeError):
            return None
        if isinstance(parsed, dict) and "error" in parsed:
            return "Please provide valid menu filters, prices, and a result limit."
        if not isinstance(parsed, list):
            return None
        matching_items.extend(item for item in parsed if isinstance(item, dict))
    if not matching_items:
        return "I could not find any matching menu items."
    lines = ["Here are the available matching menu items:"]
    for item in matching_items:
        name = item.get("name", "Unnamed item")
        category = item.get("category", "Menu")
        price = item.get("price_display", item.get("price", "price unavailable"))
        description = item.get("description", "")
        lines.append(f"- {name} ({category}) — {price}: {description}")
    return "\n".join(lines)


def _simple_response(message: str) -> str | None:
    """Handle unambiguous social and unsupported intents without model/tool noise."""
    normalized = " ".join(message.casefold().split()).strip(".!?")
    if normalized in {"hi", "hello", "hey", "good morning", "good afternoon", "good evening"}:
        return "Hello. I can help with available dishes, categories, prices, and budgets."
    if normalized in {"bye", "goodbye", "farewell", "thanks", "thank you"}:
        return "Goodbye. Please come back when you would like to explore the menu."
    if any(word in normalized.split() for word in {"order", "reservation", "payment", "inventory"}):
        return "I can help with the current menu, but I cannot create orders, reservations, payments, or inventory changes."
    return None


def _is_raw_json(value: str) -> bool:
    text = value.strip()
    if not text.startswith(("{", "[")):
        return False
    try:
        json.loads(text)
    except json.JSONDecodeError:
        return False
    return True


def _is_tool_validation_error(value: object) -> bool:
    """Keep framework validation details out of public assistant output/debug data."""
    return isinstance(value, str) and value.startswith("Error invoking tool '")
