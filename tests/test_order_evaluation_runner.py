"""Regression coverage for isolated LangGraph order-evaluation execution."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evaluations"))

from dineflow.graph_service import (  # noqa: E402
    IntentDecision,
    OrderItemExtraction,
    RestaurantGraphAssistant,
    _trace_graph_output,
)
from run_order_evaluation import _run_order_case_in_directory  # noqa: E402


class _Runnable:
    def __init__(self, value: Any) -> None:
        self.value = value

    def invoke(self, _messages: Any) -> Any:
        return self.value


class _Model:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items

    def with_structured_output(self, schema: type) -> _Runnable:
        if schema is IntentDecision:
            return _Runnable({"intent": "order_request"})
        if schema is OrderItemExtraction:
            return _Runnable({"items": self.items})
        raise AssertionError(schema)


def _factory(items: list[dict[str, Any]]):
    def build(database_path, *, checkpoint_path):
        return RestaurantGraphAssistant(
            database_path,
            checkpoint_path=checkpoint_path,
            model_factory=lambda **_kwargs: _Model(items),
        )
    return build


def test_temporary_evaluation_databases_close_after_submission_and_repeated_resume(tmp_path):
    result = _run_order_case_in_directory(
        {"message": "Order one Test Risotto.", "action": "approve_twice"},
        tmp_path,
        assistant_factory=_factory([{"name": "Test Risotto", "quantity": 1}]),
    )
    assert result["submission_status"] == "submitted"
    assert result["orders_after"] == 1
    assert result["duplicate_resume_rejected"] is True
    # This catches leaked SQLite handles on Windows as well as other platforms.
    (tmp_path / "restaurant.sqlite3").unlink()
    (tmp_path / "checkpoints.sqlite3").unlink()


def test_missing_interrupt_skips_resume_and_preserves_a_failed_case(tmp_path):
    result = _run_order_case_in_directory(
        {"message": "Order Test Risotto.", "action": "approve"},
        tmp_path,
        assistant_factory=_factory([]),
    )
    assert result["orders_after"] == 0
    assert "resume was skipped" in result["execution_error"]
    (tmp_path / "restaurant.sqlite3").unlink()
    (tmp_path / "checkpoints.sqlite3").unlink()


def test_graph_trace_output_is_safe_for_failed_or_missing_output():
    assert _trace_graph_output(None) == {"success": False}
    assert _trace_graph_output({"workflow_status": "completed"})["success"] is True
