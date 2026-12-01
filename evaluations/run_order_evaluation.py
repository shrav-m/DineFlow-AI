"""Run isolated LangGraph order-workflow experiments against local Ollama."""

from __future__ import annotations

import argparse
import sys
import tempfile
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langsmith import Client

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from dineflow.db import get_connection, initialize_database
from dineflow.errors import NotFoundError
from dineflow.graph_service import GraphAssistantError, RestaurantGraphAssistant
from dineflow.menu_service import add_menu_item, get_all_menu_items, update_menu_item
from dineflow.order_service import get_all_orders
try:  # Support both ``python evaluations/...`` and module imports in smoke tests.
    from .order_evaluators import (
        confirmation_enforcement,
        database_side_effect_accuracy,
        duplicate_submission_prevention,
        item_extraction_accuracy,
        overall_pass,
        quantity_accuracy,
        total_amount_accuracy,
        workflow_behaviour_accuracy,
    )
except ImportError:  # pragma: no cover - direct script execution path
    from order_evaluators import (
        confirmation_enforcement,
        database_side_effect_accuracy,
        duplicate_submission_prevention,
        item_extraction_accuracy,
        overall_pass,
        quantity_accuracy,
        total_amount_accuracy,
        workflow_behaviour_accuracy,
    )


DATASET_NAME = "DineFlow-Order-Evaluation"


def run_order_case(inputs: dict[str, Any]) -> dict[str, Any]:
    """Run one case against new restaurant and checkpoint databases only."""
    with tempfile.TemporaryDirectory(prefix="dineflow-order-eval-") as directory:
        return _run_order_case_in_directory(inputs, Path(directory))


def _run_order_case_in_directory(
    inputs: dict[str, Any], root: Path, *, assistant_factory: Any = RestaurantGraphAssistant
) -> dict[str, Any]:
    """Execute one case in a caller-owned directory; useful for cleanup regression tests."""
    database_path = root / "restaurant.sqlite3"
    checkpoint_path = root / "checkpoints.sqlite3"
    graph: RestaurantGraphAssistant | None = None
    action = inputs.get("action", "none")
    orders_before = 0
    orders_after_initial = 0
    initial: dict[str, Any] = {}
    state: dict[str, Any] = {}
    duplicate_resume_rejected = False
    execution_error: str | None = None
    thread_id = uuid.uuid4().hex
    try:
        _seed_menu(database_path)
        graph = assistant_factory(database_path, checkpoint_path=checkpoint_path)
        orders_before = _order_count(database_path)
        try:
            initial = graph.invoke(inputs["message"], thread_id=thread_id, ordering_channel="phone")
        except Exception as error:
            execution_error = f"Initial graph execution failed: {error}"
            return _case_result(initial, state, action, orders_before, orders_after_initial, database_path, False, execution_error)
        orders_after_initial = _order_count(database_path)
        _apply_menu_change(database_path, inputs.get("menu_change"))
        state = initial
        if action in {"approve", "approve_twice", "reject"}:
            if _has_confirmation_interrupt(initial):
                try:
                    state = graph.resume(thread_id, "reject" if action == "reject" else "approve")
                except Exception as error:
                    execution_error = f"Confirmation resume failed: {error}"
                if action == "approve_twice" and execution_error is None:
                    try:
                        graph.resume(thread_id, "approve")
                    except GraphAssistantError as error:
                        duplicate_resume_rejected = True
                        execution_error = f"Expected repeated confirmation rejection: {error}"
                    except Exception as error:
                        execution_error = f"Repeated confirmation failed unexpectedly: {error}"
            else:
                execution_error = "Expected confirmation interrupt was not generated; resume was skipped."
        return _case_result(initial, state, action, orders_before, orders_after_initial, database_path, duplicate_resume_rejected, execution_error)
    finally:
        if graph is not None:
            graph.close()


def _has_confirmation_interrupt(state: dict[str, Any]) -> bool:
    interrupt = state.get("interrupt")
    return isinstance(interrupt, dict) and interrupt.get("type") == "order_confirmation"


def _case_result(
    initial: dict[str, Any], state: dict[str, Any], action: str, orders_before: int,
    orders_after_initial: int, database_path: Path, duplicate_resume_rejected: bool,
    execution_error: str | None,
) -> dict[str, Any]:
    current = state or initial
    return {
        "requested_items": current.get("requested_items", initial.get("requested_items", [])),
        "invalid_items": current.get("invalid_items", initial.get("invalid_items", [])),
        "total_amount": current.get("total_amount"),
        "initial_submission_status": initial.get("submission_status"),
        "submission_status": current.get("submission_status"),
        "action": action,
        "orders_before": orders_before,
        "orders_after_initial": orders_after_initial,
        "orders_after": _order_count(database_path),
        "duplicate_resume_rejected": duplicate_resume_rejected,
        "execution_error": execution_error,
    }


def _seed_menu(database_path: Path) -> None:
    initialize_database(database_path)
    with closing(get_connection(database_path)) as connection:
        add_menu_item(connection, name="Test Risotto", description="Evaluation main", category="Main Courses", price=2100)
        add_menu_item(connection, name="Lemon Tart", description="Evaluation dessert", category="Desserts", price=800)


def _apply_menu_change(database_path: Path, change: Any) -> None:
    if not isinstance(change, dict):
        return
    with closing(get_connection(database_path)) as connection:
        item = next((item for item in get_all_menu_items(connection) if item["name"] == change.get("name")), None)
        if item is None:
            raise NotFoundError(f"Evaluation menu item {change.get('name')} was not found.")
        if change.get("kind") == "price":
            update_menu_item(connection, item["id"], price=change.get("value"))
        elif change.get("kind") == "availability":
            update_menu_item(connection, item["id"], is_available=change.get("value"))
        else:
            raise ValueError("Unsupported evaluation menu change.")


def _order_count(database_path: Path) -> int:
    with closing(get_connection(database_path)) as connection:
        return len(get_all_orders(connection))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Run the live sequential Ollama/LangSmith experiment.")
    args = parser.parse_args()
    if not args.run:
        parser.print_help()
        return
    load_dotenv(PROJECT_ROOT / ".env")
    Client().evaluate(
        run_order_case,
        data=DATASET_NAME,
        evaluators=[
            item_extraction_accuracy,
            quantity_accuracy,
            total_amount_accuracy,
            workflow_behaviour_accuracy,
            confirmation_enforcement,
            database_side_effect_accuracy,
            duplicate_submission_prevention,
            overall_pass,
        ],
        experiment_prefix="DineFlow-LangGraph-Order",
        max_concurrency=1,
    )
    print("Order evaluation completed sequentially using temporary databases.")


if __name__ == "__main__":
    main()
