from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from dineflow.api import create_app
from dineflow.graph_service import IntentDecision, OrderItemExtraction, RestaurantGraphAssistant


class Runnable:
    def __init__(self, value: Any): self.value = value
    def invoke(self, _messages: Any) -> Any: return self.value


class Model:
    def with_structured_output(self, schema: type) -> Runnable:
        if schema is IntentDecision: return Runnable({"intent": "order_request"})
        if schema is OrderItemExtraction: return Runnable({"items": [{"name": "Test Risotto", "quantity": 1}]})
        raise AssertionError(schema)


def make_graph(database_path, checkpoint_path):
    return RestaurantGraphAssistant(database_path, checkpoint_path=checkpoint_path, model_factory=lambda **_: Model())


def test_sqlite_checkpoint_recovers_paused_draft_and_history(database_path, connection, menu_item, tmp_path):
    checkpoint_path = tmp_path / "checkpoints.db"
    first = make_graph(database_path, checkpoint_path)
    paused = first.invoke("one risotto", thread_id="persisted", ordering_channel="phone")
    assert paused["submission_status"] == "awaiting_confirmation"
    assert first.get_history("persisted")
    first.close()

    restored = make_graph(database_path, checkpoint_path)
    assert restored.get_state("persisted")["interrupt"]["type"] == "order_confirmation"
    submitted = restored.resume("persisted", "approve")
    assert submitted["submission_status"] == "submitted"
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
    restored.close()


def test_history_endpoint_uses_checkpoint_data(database_path, menu_item, tmp_path):
    graph = make_graph(database_path, tmp_path / "checkpoints.db")
    client = TestClient(create_app(database_path, graph_assistant=graph))
    client.post("/graph/chat", json={"message": "one", "history": [], "thread_id": "history", "ordering_channel": "phone"})
    response = client.get("/graph/history/history")
    assert response.status_code == 200
    assert response.json()["checkpoints"]
    graph.close()


def test_completed_thread_resolves_unambiguous_contextual_reference(database_path, menu_item, tmp_path):
    graph = make_graph(database_path, tmp_path / "context.db")
    first = graph.invoke("one risotto", thread_id="context", ordering_channel="phone")
    graph.resume("context", "reject")
    follow_up = graph.invoke("three of those", thread_id="context", ordering_channel="phone")
    assert follow_up["requested_items"] == [{"name": "Test Risotto", "quantity": 3}]
    assert follow_up["submission_status"] == "awaiting_confirmation"
    graph.close()
