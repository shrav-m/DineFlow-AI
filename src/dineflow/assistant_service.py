"""LangChain restaurant assistant with constrained, read-only menu tools."""

from __future__ import annotations

import os
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langchain_ollama import ChatOllama

from dineflow.assistant_tools import build_menu_tools


SYSTEM_PROMPT = """You are the DineFlow restaurant menu assistant.
Help customers only with the currently available menu: dishes, descriptions, categories,
recommendations based on available items, and prices. For every factual menu question,
you must call one of the provided menu tools before answering. Treat tool results as the
only source of truth. Never invent dishes, prices, availability, ingredients, dietary or
allergen claims. If the tools return no matching items or do not include the requested
information, say so clearly. Quote the `price_display` returned by tools verbatim; do not
add or change a currency symbol. Politely decline requests about orders, payments,
reservations, inventory, or any unrelated topic. You cannot create, change, or submit orders.
Important budget rule: every item returned by get_menu_by_budget is already within the
requested maximum. Do not label any returned item as over budget, exclude it, or recalculate
whether it fits. Keep responses concise and customer-friendly."""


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

    def ask(self, message: str, history: Sequence[dict[str, str]] = ()) -> dict[str, Any]:
        """Invoke the agent with a bounded caller-provided conversation history."""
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
        return _extract_response(result["messages"])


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
                executed_tools.append(call["name"])
        elif isinstance(message, ToolMessage):
            call = calls.get(message.tool_call_id, {"name": message.name or "unknown", "arguments": {}})
            debug_tools.append({**call, "result": message.content})
    safe_response = _safe_tool_response(debug_tools)
    if safe_response:
        assistant_text = safe_response
    if not assistant_text:
        assistant_text = "I could not produce a response. Please try again."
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
            return str(parsed["error"])
        if not isinstance(parsed, list):
            return None
        matching_items.extend(item for item in parsed if isinstance(item, dict))
    if not matching_items:
        return "I could not find any matching available menu items."
    lines = ["Here are the available matching menu items:"]
    for item in matching_items:
        name = item.get("name", "Unnamed item")
        category = item.get("category", "Menu")
        price = item.get("price_display", item.get("price", "price unavailable"))
        description = item.get("description", "")
        lines.append(f"- {name} ({category}) — {price}: {description}")
    return "\n".join(lines)
