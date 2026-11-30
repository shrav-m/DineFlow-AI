from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from dineflow.api import create_app
from dineflow.assistant_service import AssistantError, RestaurantAssistant
from dineflow.assistant_tools import build_menu_tools
from dineflow.menu_service import change_item_availability


def _tools_by_name(database_path):
    return {tool.name: tool for tool in build_menu_tools(database_path)}


def test_menu_tools_return_only_available_canonical_items(database_path, connection, menu_item):
    unavailable = menu_item
    change_item_availability(connection, unavailable["id"], False)
    tools = _tools_by_name(database_path)
    available = json.loads(tools["get_available_menu"].invoke({}))
    assert available == []


def test_search_category_budget_and_empty_results(database_path, connection, menu_item):
    tools = _tools_by_name(database_path)
    assert json.loads(tools["search_menu"].invoke({"query": "risotto"}))[0]["id"] == menu_item["id"]
    assert json.loads(tools["search_menu"].invoke({"query": "missing"})) == []
    assert json.loads(tools["get_menu_by_category"].invoke({"category": "main courses"}))[0]["name"] == "Test Risotto"
    assert json.loads(tools["get_menu_by_budget"].invoke({"maximum_price": "21.00"}))[0]["price_minor"] == 2100
    assert json.loads(tools["get_menu_by_budget"].invoke({"maximum_price": "20.99"})) == []
    assert "error" in json.loads(tools["get_menu_by_budget"].invoke({"maximum_price": "1.001"}))


class FakeAgent:
    def invoke(self, state, config):
        call_id = "call-1"
        return {"messages": [
            *state["messages"],
            AIMessage(content="", tool_calls=[{"name": "get_menu_by_category", "args": {"category": "Desserts"}, "id": call_id}]),
            ToolMessage(content='[{"name": "Lemon Tart", "category": "Desserts", "price_display": "Rs. 8.00", "description": "Italian meringue"}]', tool_call_id=call_id, name="get_menu_by_category"),
            AIMessage(content="Lemon Tart is available for 8.00."),
        ]}


def test_assistant_extracts_mocked_tool_activity(database_path):
    assistant = RestaurantAssistant(
        database_path,
        model_factory=lambda **_: object(),
        agent_factory=lambda **_: FakeAgent(),
    )
    result = assistant.ask("What desserts do you have?")
    assert "Lemon Tart (Desserts) — Rs. 8.00: Italian meringue" in result["response"]
    assert result["executed_tools"] == ["get_menu_by_category"]
    assert result["tool_results"] == [{
        "name": "get_menu_by_category",
        "arguments": {"category": "Desserts"},
        "result": '[{"name": "Lemon Tart", "category": "Desserts", "price_display": "Rs. 8.00", "description": "Italian meringue"}]',
    }]


class FakeChatAssistant:
    def ask(self, message, history):
        return {"response": f"Menu reply: {message}", "executed_tools": ["search_menu"], "tool_results": [
            {"name": "search_menu", "arguments": {"query": message}, "result": "[]"}
        ]}


class FailingChatAssistant:
    def ask(self, message, history):
        raise AssistantError("The local Ollama model is unavailable.")


def test_chat_api_validation_and_mocked_response(database_path):
    client = TestClient(create_app(database_path, assistant=FakeChatAssistant()))
    response = client.post("/chat", json={"message": "show desserts", "history": []})
    assert response.status_code == 200
    assert response.json()["executed_tools"] == ["search_menu"]
    assert client.post("/chat", json={"message": "", "history": []}).status_code == 422
    assert client.post("/chat", json={"message": "hello", "history": [{"role": "tool", "content": "x"}]}).status_code == 422


def test_chat_api_handles_ollama_connection_failure(database_path):
    client = TestClient(create_app(database_path, assistant=FailingChatAssistant()))
    response = client.post("/chat", json={"message": "show menu"})
    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"]
