from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from dineflow.api import create_app
from dineflow.errors import ValidationError
from dineflow.graph_service import IntentDecision, OrderItemExtraction, RestaurantGraphAssistant
from dineflow.menu_service import change_item_availability, update_menu_item


class FakeRunnable:
    def __init__(self, value: Any):
        self.value = value

    def invoke(self, _messages: Any) -> Any:
        return self.value


class FakeModel:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items

    def with_structured_output(self, schema: type) -> FakeRunnable:
        if schema is IntentDecision:
            return FakeRunnable({"intent": "order_request"})
        if schema is OrderItemExtraction:
            return FakeRunnable({"items": self.items})
        raise AssertionError(schema)


def make_graph(database_path, items: list[dict[str, Any]]) -> RestaurantGraphAssistant:
    model = FakeModel(items)
    return RestaurantGraphAssistant(database_path, model_factory=lambda **_: model, checkpointer=InMemorySaver())


def start_draft(graph: RestaurantGraphAssistant, thread_id: str) -> dict[str, Any]:
    return graph.invoke(
        "Order items",
        thread_id=thread_id,
        ordering_channel="phone",
    )


def test_workflow_interrupts_before_writing_and_approved_resume_submits(database_path, connection, menu_item):
    graph = make_graph(database_path, [{"name": "Test Risotto", "quantity": 2}])
    paused = start_draft(graph, "approve-thread")
    assert paused["submission_status"] == "awaiting_confirmation"
    assert paused["interrupt"]["total_amount"] == 4200
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0

    completed = graph.resume("approve-thread", "approve")
    assert completed["submission_status"] == "submitted"
    assert completed["order_id"] > 0
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1


def test_cancellation_invalid_resume_and_repeated_confirmation_are_safe(database_path, connection, menu_item):
    graph = make_graph(database_path, [{"name": "Test Risotto", "quantity": 1}])
    start_draft(graph, "cancel-thread")
    with pytest.raises(Exception, match="already exists"):
        start_draft(graph, "cancel-thread")
    with pytest.raises(Exception, match="Approval decision"):
        graph.resume("cancel-thread", "maybe")
    cancelled = graph.resume("cancel-thread", "reject")
    assert cancelled["submission_status"] == "cancelled"
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    with pytest.raises(Exception, match="already complete"):
        graph.resume("cancel-thread", "reject")


def test_threads_are_isolated_and_unknown_thread_is_rejected(database_path, menu_item):
    graph = make_graph(database_path, [{"name": "Test Risotto", "quantity": 1}])
    start_draft(graph, "first")
    second = start_draft(graph, "second")
    graph.resume("first", "reject")
    assert graph.get_state("second")["interrupt"]["type"] == "order_confirmation"
    assert second["submission_status"] == "awaiting_confirmation"
    with pytest.raises(Exception, match="Unknown workflow"):
        graph.get_state("missing")


def test_menu_changes_before_confirmation_do_not_submit_original_draft(database_path, connection, menu_item):
    graph = make_graph(database_path, [{"name": "Test Risotto", "quantity": 1}])
    start_draft(graph, "availability")
    change_item_availability(connection, menu_item["id"], False)
    failed = graph.resume("availability", "approve")
    assert failed["submission_status"] == "failed"
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0

    change_item_availability(connection, menu_item["id"], True)
    start_draft(graph, "price")
    update_menu_item(connection, menu_item["id"], price=2500)
    refreshed = graph.resume("price", "approve")
    assert refreshed["submission_status"] == "awaiting_confirmation"
    assert refreshed["total_amount"] == 2500
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_submission_failure_is_reported_without_creating_an_order(database_path, connection, menu_item, monkeypatch):
    graph = make_graph(database_path, [{"name": "Test Risotto", "quantity": 1}])
    start_draft(graph, "failure")

    def fail_create_order(*_args: Any, **_kwargs: Any) -> dict:
        raise ValidationError("forced submission failure")

    monkeypatch.setattr("dineflow.graph_service.create_order", fail_create_order)
    failed = graph.resume("failure", "approve")
    assert failed["submission_status"] == "failed"
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_confirmation_api_and_state_endpoint(database_path, menu_item):
    graph = make_graph(database_path, [{"name": "Test Risotto", "quantity": 1}])
    client = TestClient(create_app(database_path, graph_assistant=graph))
    started = client.post("/graph/chat", json={
        "message": "Order one risotto", "history": [], "thread_id": "api-confirm", "ordering_channel": "phone",
    })
    assert started.status_code == 200
    assert started.json()["interrupt"]["type"] == "order_confirmation"
    assert client.get("/graph/state/api-confirm").status_code == 200
    finished = client.post("/graph/resume", json={"thread_id": "api-confirm", "decision": "approve"})
    assert finished.status_code == 200
    assert finished.json()["submission_status"] == "submitted"
    assert client.post("/graph/resume", json={"thread_id": "api-confirm", "decision": "approve"}).status_code == 409
    assert client.post("/graph/resume", json={"thread_id": "api-confirm", "decision": "invalid"}).status_code == 422
    assert client.get("/graph/state/unknown").status_code == 404
