"""Opt-in smoke coverage for real Ollama use inside the LangGraph workflow."""

from __future__ import annotations

import os

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from dineflow.graph_service import RestaurantGraphAssistant
from dineflow.seed import seed_menu


@pytest.mark.ollama
def test_local_ollama_runs_langgraph_intent_node(database_path):
    if os.getenv("DINEFLOW_RUN_OLLAMA_SMOKE") != "1":
        pytest.skip("Set DINEFLOW_RUN_OLLAMA_SMOKE=1 to run the local Ollama smoke test.")

    result = RestaurantGraphAssistant(database_path, checkpointer=InMemorySaver()).invoke("What is the capital of France?")

    assert result["execution_path"][0] == "classify_intent"
    assert result["intent"] in {"menu_question", "order_request", "unsupported"}


@pytest.mark.ollama
def test_local_ollama_extracts_multiple_seeded_items_for_a_paused_draft(database_path):
    if os.getenv("DINEFLOW_RUN_OLLAMA_SMOKE") != "1":
        pytest.skip("Set DINEFLOW_RUN_OLLAMA_SMOKE=1 to run the local Ollama smoke test.")
    seed_menu(database_path)

    result = RestaurantGraphAssistant(database_path, checkpointer=InMemorySaver()).invoke(
        "Order 2 Wild Mushroom Risotto and 3 Lemon Tart",
        thread_id="ollama-multiple-items",
        ordering_channel="phone",
    )

    assert result["submission_status"] == "awaiting_confirmation"
    assert result["total_amount"] == 6600
    assert len(result["validated_items"]) == 2
