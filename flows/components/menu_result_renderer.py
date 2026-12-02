"""Render only canonical query_menu results, never Agent prose."""
from __future__ import annotations

import json
from typing import Any

from lfx.custom import Component
from lfx.io import MessageInput, Output
from lfx.schema.message import Message


def render_menu_result(payload: Any) -> str:
    if not isinstance(payload, dict) or payload.get("status") != "success":
        return "Menu information could not be retrieved. Please try again."
    items = payload.get("items")
    if not isinstance(items, list):
        return "Menu information could not be retrieved. Please try again."
    if not items:
        return "No matching menu items were found."
    lines = []
    for item in items:
        if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in ("name", "price_display")):
            return "Menu information could not be retrieved. Please try again."
        detail = f" — {item['description']}" if isinstance(item.get("description"), str) and item["description"] else ""
        lines.append(f"- {item['name']} — {item['price_display']}{detail}")
    return "Matching menu items:\n" + "\n".join(lines)


class MenuResultRenderer(Component):
    display_name = "DineFlow Menu Result Renderer"
    description = "Renders only successful canonical query_menu tool results."
    icon = "list-checks"
    name = "MenuResultRenderer"
    inputs = [MessageInput(name="agent_message", display_name="Agent Message", required=True)]
    outputs = [Output(name="rendered_message", display_name="Grounded Response", method="rendered_message")]

    def rendered_message(self) -> Message:
        def find(value: Any) -> Any:
            if isinstance(value, dict):
                if value.get("name") == "query_menu" and isinstance(value.get("output"), dict):
                    return value["output"].get("content")
                for child in reversed(list(value.values())):
                    found = find(child)
                    if found is not None:
                        return found
            elif isinstance(value, list):
                for child in reversed(value):
                    found = find(child)
                    if found is not None:
                        return found
            else:
                if getattr(value, "name", None) == "query_menu":
                    output = getattr(value, "output", None)
                    return getattr(output, "content", None)
            return None
        dumped = self.agent_message.model_dump() if hasattr(self.agent_message, "model_dump") else {}
        content = find(dumped) or find(getattr(self.agent_message, "data", {})) or find(getattr(self.agent_message, "content_blocks", []))
        if content is not None:
            try:
                return Message(text=render_menu_result(json.loads(content)))
            except (TypeError, json.JSONDecodeError):
                pass
        return Message(text="Menu information could not be retrieved. Please try again.")
