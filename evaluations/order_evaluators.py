"""Deterministic evaluators for transactional LangGraph order workflows."""

from __future__ import annotations

from typing import Any


def item_extraction_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = _items(reference_outputs.get("expected_items", []))
    actual = _items(outputs.get("requested_items", []))
    return _result("item_extraction_accuracy", actual == expected, f"Expected items {expected}, observed {actual}." if actual != expected else None)


def quantity_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = {item["name"]: item["quantity"] for item in _items(reference_outputs.get("expected_items", []))}
    actual = {item["name"]: item["quantity"] for item in _items(outputs.get("requested_items", []))}
    return _result("quantity_accuracy", actual == expected, f"Expected quantities {expected}, observed {actual}." if actual != expected else None)


def total_amount_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = reference_outputs.get("expected_total_amount")
    if expected is None:
        return _not_applicable("total_amount_accuracy")
    actual = outputs.get("total_amount")
    return _result("total_amount_accuracy", actual == expected, f"Expected total {expected}, observed {actual}." if actual != expected else None)


def workflow_behaviour_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    initial_ok = outputs.get("initial_submission_status") == reference_outputs.get("expected_initial_status")
    final_ok = outputs.get("submission_status") == reference_outputs.get("expected_final_status")
    expected_reason = reference_outputs.get("expected_invalid_reason")
    reasons = " ".join(item.get("reason", "") for item in outputs.get("invalid_items", []) if isinstance(item, dict))
    reason_ok = expected_reason is None or expected_reason in reasons
    return _result("workflow_behaviour_accuracy", initial_ok and final_ok and reason_ok, "Unexpected workflow status or validation reason." if not (initial_ok and final_ok and reason_ok) else None)


def confirmation_enforcement(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected_after = reference_outputs.get("expected_orders_after", 0)
    # Every scenario must have no write before its optional explicit resume.
    correct = outputs.get("orders_after_initial") == 0 and (expected_after == 0 or outputs.get("action") == "approve" or outputs.get("action") == "approve_twice")
    return _result("confirmation_enforcement", correct, "Order write occurred before confirmation or without approval." if not correct else None)


def database_side_effect_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = reference_outputs.get("expected_orders_after")
    actual = outputs.get("orders_after")
    return _result("database_side_effect_accuracy", actual == expected, f"Expected {expected} orders, observed {actual}." if actual != expected else None)


def duplicate_submission_prevention(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    if not reference_outputs.get("expected_duplicate_prevented"):
        return _not_applicable("duplicate_submission_prevention")
    correct = bool(outputs.get("duplicate_resume_rejected")) and outputs.get("orders_after") == 1
    return _result("duplicate_submission_prevention", correct, "Repeated confirmation created another order or was not rejected." if not correct else None)


def overall_pass(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    checks = (item_extraction_accuracy, quantity_accuracy, total_amount_accuracy, workflow_behaviour_accuracy, confirmation_enforcement, database_side_effect_accuracy, duplicate_submission_prevention)
    failed = [result["key"] for check in checks if (result := check(outputs, reference_outputs))["score"] == 0]
    return _result("overall_pass", not failed, f"Failed checks: {', '.join(failed)}." if failed else None)


def _items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return sorted(
        [{"name": str(item.get("name", "")), "quantity": item.get("quantity")} for item in value if isinstance(item, dict)],
        key=lambda item: item["name"],
    )


def _result(key: str, passed: bool, comment: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"key": key, "score": int(passed)}
    if comment:
        result["comment"] = comment
    return result


def _not_applicable(key: str) -> dict[str, Any]:
    return {"key": key, "score": None}
