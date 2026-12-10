"""Run repeatable local reservation graph evaluations against temporary databases.

The default mode uses a deterministic no-model adapter so routing and extraction
metrics are reproducible. ``--real-model`` uses the configured Ollama model and
reports model or service availability failures without converting them to passes.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from dineflow.db import get_connection, initialize_database
from dineflow.graph_service import RestaurantGraphAssistant
from dineflow.reservation_service import create_reservation

NOW = datetime(2026, 12, 1, 10, tzinfo=ZoneInfo("Asia/Kolkata"))
DATASET_PATH = Path(__file__).with_name("reservation_dataset.json")


class NoModel:
    def with_structured_output(self, _schema: type) -> Any:
        raise RuntimeError("deterministic evaluation adapter")


def run_case(case: dict[str, Any], *, real_model: bool = False) -> dict[str, Any]:
    if case.get("model_required") and not real_model:
        return {"id": case["id"], "passed": None, "unavailable": True, "reason": "requires real model mode", "model_mode": "deterministic"}
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="dineflow-reservation-eval-") as directory:
        database_path = Path(directory) / "restaurant.sqlite3"
        checkpoint_path = Path(directory) / "checkpoints.sqlite3"
        initialize_database(database_path)
        reference = None
        if case["id"] in {"lookup-authorized", "modify-authorized", "cancel-authorized"}:
            with closing(get_connection(database_path)) as connection:
                reference = create_reservation(
                    connection, guest_name="Synthetic Guest", guest_contact="synthetic@example.test",
                    party_size=2, start_at="2026-12-02T19:00:00+05:30",
                    confirmation_key=f"eval-{case['id']}", now=NOW,
                )["reference"]
        message = case["message"].replace("{reference}", reference or "unknown-reference")
        kwargs: dict[str, Any] = {"checkpoint_path": checkpoint_path, "now_provider": lambda: NOW}
        if not real_model:
            kwargs["model_factory"] = lambda **_: NoModel()
        try:
            graph = RestaurantGraphAssistant(database_path, **kwargs)
            result = graph.invoke(message, thread_id=uuid.uuid4().hex)
            graph.close()
            outcome = evaluate_case(case, result)
            outcome["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            outcome["model_mode"] = "ollama" if real_model else "deterministic"
            return outcome
        except Exception as error:
            return {
                "id": case["id"], "passed": False, "unavailable": real_model,
                "error": str(error), "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "model_mode": "ollama" if real_model else "deterministic",
            }


def evaluate_case(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    checks: dict[str, bool] = {
        "intent": result.get("intent") == case.get("expected_intent"),
        "operation": case.get("expected_operation") is None or result.get("reservation_operation") == case.get("expected_operation"),
    }
    expected_request = case.get("expected_request", {})
    request = result.get("reservation_request", {}) or {}
    checks["extraction"] = all(request.get(key) == value for key, value in expected_request.items())
    if case.get("expected_status"):
        checks["status"] = result.get("submission_status") == case["expected_status"]
    if case.get("expected_response"):
        checks["response_grounding"] = case["expected_response"].casefold() in result.get("response", "").casefold()
    passed = all(checks.values())
    return {
        "id": case["id"], "passed": passed, "checks": checks,
        "observed": {key: result.get(key) for key in ("intent", "reservation_operation", "submission_status", "reservation_request", "response")},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real-model", action="store_true", help="Use configured Ollama instead of deterministic adapter.")
    parser.add_argument("--output", type=Path, help="Write JSON results to this path.")
    args = parser.parse_args()
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    results = [run_case(case, real_model=args.real_model) for case in dataset]
    applicable = [item for item in results if not item.get("unavailable")]
    report = {
        "dataset": str(DATASET_PATH), "model_mode": "ollama" if args.real_model else "deterministic",
        "cases": len(results), "completed": len(applicable),
        "passed": sum(bool(item.get("passed")) for item in applicable),
        "intent_accuracy": _accuracy(results, "intent"), "extraction_accuracy": _accuracy(results, "extraction"),
        "average_latency_ms": round(sum(item.get("latency_ms", 0) for item in applicable) / len(applicable), 1) if applicable else None,
        "results": results,
    }
    serialized = json.dumps(report, indent=2, default=str)
    print(serialized)
    if args.output:
        args.output.write_text(serialized + "\n", encoding="utf-8")


def _accuracy(results: list[dict[str, Any]], key: str) -> float | None:
    values = [item["checks"][key] for item in results if isinstance(item.get("checks"), dict) and key in item["checks"]]
    return round(sum(values) / len(values), 3) if values else None


if __name__ == "__main__":
    main()
