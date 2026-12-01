from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from dineflow.api import create_app
from dineflow.assistant_service import AssistantError, RestaurantAssistant, _extract_response
from dineflow.assistant_tools import build_menu_tools
from dineflow.menu_service import add_menu_item, change_item_availability


def _tools_by_name(database_path):
    return {tool.name: tool for tool in build_menu_tools(database_path)}


def test_query_menu_defaults_to_available_canonical_items(database_path, connection, menu_item):
    unavailable = menu_item
    change_item_availability(connection, unavailable["id"], False)
    tools = _tools_by_name(database_path)
    available = json.loads(tools["query_menu"].invoke({}))
    assert available == []


def test_query_menu_combines_filters_sorts_and_formats_prices(database_path, connection, menu_item):
    tools = _tools_by_name(database_path)
    add_menu_item(connection, name="Test Pasta", description="Budget main", category="Main Courses", price=900)
    add_menu_item(connection, name="Test Truffle", description="Premium main", category="Main Courses", price=3000)
    query = tools["query_menu"]
    assert json.loads(query.invoke({"query": "risotto"}))[0]["id"] == menu_item["id"]
    assert json.loads(query.invoke({"query": "missing"})) == []
    results = json.loads(query.invoke({"category": "Main Courses", "max_price": "21.00", "sort_by": "price_asc"}))
    assert [item["name"] for item in results] == ["Test Pasta", "Test Risotto"]
    assert results[1]["price_display"] == "Rs. 21.00"
    assert json.loads(query.invoke({"category": "Main Courses", "max_price": "21.00", "max_price_inclusive": False}))[-1]["name"] == "Test Pasta"
    assert json.loads(query.invoke({"category": "Main Courses", "sort_by": "price_desc", "limit": 1}))[0]["name"] == "Test Truffle"


def test_query_menu_validates_ranges_limits_and_unavailable_items(database_path, connection, menu_item):
    tools = _tools_by_name(database_path)
    query = tools["query_menu"]
    change_item_availability(connection, menu_item["id"], False)
    assert json.loads(query.invoke({"query": "risotto"})) == []
    unavailable = json.loads(query.invoke({"query": "risotto", "availability": "unavailable"}))
    assert unavailable[0]["name"] == "Test Risotto"
    assert "error" in json.loads(query.invoke({"min_price": "21.01", "max_price": "21.00"}))
    assert "error" in json.loads(query.invoke({"max_price": "1.001"}))
    assert "error" in json.loads(query.invoke({"limit": 0}))
    with pytest.raises(Exception):
        query.invoke({"sort_by": "random"})


class FakeAgent:
    def invoke(self, state, config):
        call_id = "call-1"
        return {"messages": [
            *state["messages"],
            AIMessage(content="", tool_calls=[{"name": "query_menu", "args": {"category": "Desserts"}, "id": call_id}]),
            ToolMessage(content='[{"name": "Lemon Tart", "category": "Desserts", "price_display": "Rs. 8.00", "description": "Italian meringue"}]', tool_call_id=call_id, name="query_menu"),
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
    assert result["executed_tools"] == ["query_menu"]
    assert result["tool_results"] == [{
        "name": "query_menu",
        "arguments": {"category": "Desserts"},
        "result": '[{"name": "Lemon Tart", "category": "Desserts", "price_display": "Rs. 8.00", "description": "Italian meringue"}]',
    }]
    assert result["request_duration_ms"] >= 0


def test_assistant_handles_social_and_unsupported_requests_without_tools(database_path):
    assistant = RestaurantAssistant(database_path, model_factory=lambda **_: object(), agent_factory=lambda **_: FakeAgent())
    greeting = assistant.ask("Hello")
    unsupported = assistant.ask("Please create an order")
    assert greeting["executed_tools"] == []
    assert "available dishes" in greeting["response"]
    assert unsupported["executed_tools"] == []
    assert "cannot create orders" in unsupported["response"]


def test_assistant_hides_framework_tool_validation_errors():
    call_id = "invalid-call"
    result = _extract_response([
        AIMessage(content="I cannot help with that.", tool_calls=[{"name": "query_menu", "args": {"sort_by": "none"}, "id": call_id}]),
        ToolMessage(
            content="Error invoking tool 'query_menu' with kwargs {'sort_by': 'none'} with error: invalid enum",
            tool_call_id=call_id,
            name="query_menu",
        ),
    ])
    assert result["response"] == "I cannot help with that."
    assert result["executed_tools"] == []
    assert result["tool_results"] == []


def test_query_menu_accepts_customer_facing_currency_prefixes(database_path, menu_item):
    query = _tools_by_name(database_path)["query_menu"]
    assert json.loads(query.invoke({"max_price": "Rs. 21.00"}))[0]["name"] == "Test Risotto"
    assert json.loads(query.invoke({"max_price": "₹21.00"}))[0]["name"] == "Test Risotto"


class FakeChatAssistant:
    def ask(self, message, history):
        return {"response": f"Menu reply: {message}", "executed_tools": ["search_menu"], "tool_results": [
            {"name": "search_menu", "arguments": {"query": message}, "result": "[]"}
        ], "request_duration_ms": 12.3}


class FailingChatAssistant:
    def ask(self, message, history):
        raise AssistantError("The local Ollama model is unavailable.")


def test_chat_api_validation_and_mocked_response(database_path):
    client = TestClient(create_app(database_path, assistant=FakeChatAssistant()))
    response = client.post("/chat", json={"message": "show desserts", "history": []})
    assert response.status_code == 200
    assert response.json()["executed_tools"] == ["search_menu"]
    assert "request_duration_ms" not in response.json()
    assert client.post("/chat", json={"message": "", "history": []}).status_code == 422
    assert client.post("/chat", json={"message": "hello", "history": [{"role": "tool", "content": "x"}]}).status_code == 422


def test_chat_api_handles_ollama_connection_failure(database_path):
    client = TestClient(create_app(database_path, assistant=FailingChatAssistant()))
    response = client.post("/chat", json={"message": "show menu"})
    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"]
