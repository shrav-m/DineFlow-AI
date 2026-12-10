from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from dineflow.api import create_app
from dineflow.graph_service import (
    IntentDecision,
    OrderItemExtraction,
    RestaurantGraphAssistant,
)
from dineflow.menu_service import change_item_availability


class FakeRunnable:
    def __init__(self, value: Any):
        self.value = value

    def invoke(self, _messages: Any) -> Any:
        return self.value


class FakeStructuredModel:
    def __init__(self, intent: str, items: list[dict[str, Any]] | None = None) -> None:
        self.intent = intent
        self.items = items if items is not None else []

    def with_structured_output(self, schema: type) -> FakeRunnable:
        if schema is IntentDecision:
            return FakeRunnable({"intent": self.intent})
        if schema is OrderItemExtraction:
            return FakeRunnable({"items": self.items})
        raise AssertionError(f"Unexpected schema: {schema}")


class FakeMenuAssistant:
    def ask(self, message: str, history: list[dict[str, str]]) -> dict[str, Any]:
        return {"response": f"Canonical menu answer: {message}", "tool_results": [], "executed_tools": []}


def make_graph(database_path, intent: str, items: list[dict[str, Any]] | None = None) -> RestaurantGraphAssistant:
    model = FakeStructuredModel(intent, items)
    return RestaurantGraphAssistant(
        database_path,
        model_factory=lambda **_: model,
        menu_assistant=FakeMenuAssistant(),
        checkpointer=InMemorySaver(),
    )


def test_menu_question_routes_to_existing_langchain_assistant(database_path):
    result = make_graph(database_path, "menu_question").invoke("What desserts are available?")
    assert result["intent"] == "menu_question"
    assert result["execution_path"] == ["classify_intent", "answer_menu_question"]
    assert result["response"].startswith("Canonical menu answer")
    assert result["request_duration_ms"] >= 0


def test_valid_order_draft_uses_canonical_prices_and_creates_no_order(database_path, connection, menu_item):
    result = make_graph(database_path, "order_request", [{"name": "Test Risotto", "quantity": 2}]).invoke(
        "I want two Test Risottos"
    )
    assert result["execution_path"] == [
        "classify_intent", "extract_order_items", "validate_order_items", "calculate_total", "generate_order_draft"
    ]
    assert result["total_amount"] == 4200
    assert result["order_draft"]["confirmation_required"] is True
    assert result["order_draft"]["items"][0]["unit_price"] == 2100
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_explicit_order_fallback_extracts_available_items_without_model_extraction(database_path, menu_item):
    graph = make_graph(database_path, "order_request", [])
    result = graph.invoke("Order two Test Risottos", thread_id="fallback", ordering_channel="phone")
    assert result["requested_items"] == [{"name": "Test Risotto", "quantity": 2}]
    assert result["total_amount"] == 4200
    assert result["submission_status"] == "awaiting_confirmation"


def test_terminal_clarification_state_is_completed(database_path):
    result = make_graph(database_path, "order_request", []).invoke("Order Test Risotto", thread_id="missing", ordering_channel="phone")
    assert result["submission_status"] == "running"
    assert result["workflow_status"] == "completed"


def test_unknown_unavailable_and_invalid_quantity_request_clarification(database_path, connection, menu_item):
    unknown = make_graph(database_path, "order_request", [{"name": "Imaginary Soup", "quantity": 1}]).invoke("one soup")
    assert unknown["invalid_items"] == [{"name": "Imaginary Soup", "reason": "not found on the menu"}]
    assert unknown["execution_path"][-1] == "request_clarification"

    change_item_availability(connection, menu_item["id"], False)
    unavailable = make_graph(database_path, "order_request", [{"name": "Test Risotto", "quantity": 1}]).invoke("one risotto")
    assert unavailable["invalid_items"][0]["reason"] == "currently unavailable"

    change_item_availability(connection, menu_item["id"], True)
    invalid_quantity = make_graph(database_path, "order_request", [{"name": "Test Risotto", "quantity": 0}]).invoke("no risotto")
    assert invalid_quantity["invalid_items"][0]["reason"] == "quantity must be a positive integer"


def test_ambiguous_and_unsupported_requests_have_explicit_paths(database_path):
    ambiguous = make_graph(database_path, "order_request", []).invoke("I would like something")
    assert ambiguous["execution_path"] == [
        "classify_intent", "extract_order_items", "validate_order_items", "request_clarification"
    ]
    assert "exact menu item" in ambiguous["response"]

    reservation = make_graph(database_path, "unsupported").invoke("Book a table for Friday")
    assert reservation["intent"] == "reservation_request"
    assert reservation["execution_path"][-1] == "clarify_reservation_details"


def test_malformed_structured_intent_falls_back_to_unsupported(database_path):
    result = make_graph(database_path, "not-an-intent").invoke("Hello")
    assert result["intent"] == "unsupported"
    assert result["errors"]
    assert result["execution_path"] == ["classify_intent", "handle_unsupported_request"]


class FakeGraphAssistant:
    def invoke(self, message: str, history: list[dict[str, str]], **_kwargs: Any) -> dict[str, Any]:
        return {
            "user_message": message,
            "conversation_messages": history,
            "response": f"Draft for: {message}",
            "intent": "order_request",
            "execution_path": ["classify_intent", "generate_order_draft"],
            "requested_items": [],
            "validated_items": [],
            "invalid_items": [],
            "total_amount": 0,
            "order_draft": {"status": "draft", "items": [], "total_amount": 0, "confirmation_required": True},
            "errors": [],
        }


def test_graph_chat_api_returns_graph_state(database_path):
    client = TestClient(create_app(database_path, graph_assistant=FakeGraphAssistant()))
    response = client.post("/graph/chat", json={"message": "one risotto", "history": [], "thread_id": "api-test"})
    assert response.status_code == 200
    assert response.json()["intent"] == "order_request"
    assert response.json()["order_draft"]["status"] == "draft"
    assert response.json()["thread_id"] == "api-test"
    assert "user_message" not in response.json()


def test_compiled_graph_mermaid_contains_the_actual_nodes(database_path):
    diagram = make_graph(database_path, "unsupported").mermaid()
    assert "classify_intent" in diagram
    assert "generate_order_draft" in diagram
