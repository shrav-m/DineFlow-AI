"""LangFlow Agent that keeps LLM tool selection but renders menu facts deterministically."""
from __future__ import annotations

import json
from typing import Any

from lfx.components.models_and_agents.agent import AgentComponent
from lfx.schema.message import Message


def _find_query_output(value: Any) -> str | None:
    if isinstance(value, dict):
        if value.get("name") == "query_menu":
            output = value.get("output")
            if isinstance(output, dict) and isinstance(output.get("content"), str):
                return output["content"]
        for child in reversed(list(value.values())):
            found = _find_query_output(child)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in reversed(value):
            found = _find_query_output(child)
            if found is not None:
                return found
    else:
        if getattr(value, "name", None) == "query_menu":
            output = getattr(value, "output", None)
            content = getattr(output, "content", None)
            if isinstance(content, str):
                return content
    return None


def render_query_result(content: str | None) -> str:
    try:
        payload = json.loads(content or "")
    except json.JSONDecodeError:
        return "Menu information could not be retrieved. Please try again."
    if not isinstance(payload, dict):
        return "Menu information could not be retrieved. Please try again."
    if payload.get("status") == "rejected":
        return "I could not retrieve menu information because the requested filters were invalid. Please try again."
    if payload.get("status") != "success" or not isinstance(payload.get("items"), list):
        return "Menu information could not be retrieved. Please try again."
    items = payload["items"]
    if not items:
        return "No matching menu items were found."
    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not isinstance(item.get("price_display"), str):
            return "Menu information could not be retrieved. Please try again."
        description = item.get("description")
        suffix = f" — {description}" if isinstance(description, str) and description else ""
        lines.append(f"- {item['name']} — {item['price_display']}{suffix}")
    return "Matching menu items:\n" + "\n".join(lines)


class GroundedMenuAgent(AgentComponent):
    """Use the standard Agent for orchestration, then replace factual prose with tool-grounded text."""

    display_name = "DineFlow Grounded Menu Agent"
    description = "LLM-driven query_menu selection with deterministic menu-result rendering."
    icon = "shield-check"
    name = "GroundedMenuAgent"

    async def message_response(self) -> Message:
        result = await super().message_response()
        dumped = result.model_dump() if hasattr(result, "model_dump") else {}
        content = _find_query_output(dumped) or _find_query_output(getattr(result, "content_blocks", []))
        text = render_query_result(content)
        return Message(text=text, content_blocks=getattr(result, "content_blocks", []))
