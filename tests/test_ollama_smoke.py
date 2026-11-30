"""Opt-in integration coverage for the locally installed Ollama model."""

from __future__ import annotations

import os

import pytest

from dineflow.assistant_service import RestaurantAssistant


@pytest.mark.ollama
def test_local_ollama_can_call_a_menu_tool(database_path, connection, menu_item):
    """Keep real-model verification separate from deterministic mocked tests."""
    if os.getenv("DINEFLOW_RUN_OLLAMA_SMOKE") != "1":
        pytest.skip("Set DINEFLOW_RUN_OLLAMA_SMOKE=1 to run the local Ollama smoke test.")

    result = RestaurantAssistant(database_path).ask("What menu item is called Test Risotto?")

    assert result["executed_tools"]
    assert result["tool_results"]
    assert "Test Risotto" in result["tool_results"][0]["result"]
