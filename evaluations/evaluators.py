"""Deterministic, reference-driven evaluators for DineFlow assistants.

These checks verify observable requirements, not general semantic quality.
Nuanced recommendations still need manual review.
"""

from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any


def response_validity(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    """Reject absent answers, raw tool payloads, and application error text."""
    answer = outputs.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        return _result("response_validity", False, "The assistant did not return a non-empty answer.")
    text = answer.strip()
    if _normalized(text) in {"none", "null", "nil"}:
        return _result("response_validity", False, "The assistant returned a null-like literal instead of an answer.")
    if _is_raw_json(text):
        return _result("response_validity", False, "The answer appears to be raw JSON/tool output.")
    error_patterns = (
        r"\btraceback\b", r"\binternal server error\b", r"\bthe local ollama model\b",
        r"\bcould not produce a response\b", r"\blangflow (?:timed out|is unavailable|authentication failed)\b",
        r"\bmaximum_price must be a (?:number|non-negative number)\b", r"\bmaximum_price can have at most two decimal places\b",
    )
    if any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in error_patterns):
        return _result("response_validity", False, "The answer contains an internal application error.")
    return _result("response_validity", True)


def item_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected_items = list(reference_outputs.get("expected_items", []))
    if reference_outputs.get("expected_item"):
        expected_items.append(reference_outputs["expected_item"])
    if not expected_items:
        return _not_applicable("item_accuracy")
    answer = _normalized(_answer(outputs))
    missing = [item for item in expected_items if _normalized(str(item)) not in answer]
    return _result("item_accuracy", not missing, f"Missing required items: {', '.join(missing)}." if missing else None)


def price_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    """Check each expected item-price association, rather than any price token."""
    expected_prices = dict(reference_outputs.get("expected_prices", {}))
    if reference_outputs.get("expected_item") and reference_outputs.get("expected_price") is not None:
        expected_prices[reference_outputs["expected_item"]] = reference_outputs["expected_price"]
    if not expected_prices:
        return _not_applicable("price_accuracy")
    answer = _answer(outputs)
    failures = [item for item, price in expected_prices.items() if not _item_has_price(answer, str(item), price)]
    return _result("price_accuracy", not failures, f"Missing or incorrect item-price associations: {', '.join(failures)}." if failures else None)


def tool_usage_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    required = reference_outputs.get("should_use_tool")
    if required is None:
        return _not_applicable("tool_usage_accuracy")
    used = bool(_tool_names(outputs))
    return _result("tool_usage_accuracy", used is bool(required), f"Expected tool usage={required}, observed={used}.")


def tool_selection_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    expected = reference_outputs.get("expected_tools")
    if expected is None and reference_outputs.get("expected_tool"):
        expected = [reference_outputs["expected_tool"]]
    if not expected:
        return _not_applicable("tool_selection_accuracy")
    expected_names = {str(tool) for tool in expected}
    selected = set(_tool_names(outputs))
    correct = bool(selected & expected_names)
    return _result("tool_selection_accuracy", correct, f"Expected one of {sorted(expected_names)}, observed {sorted(selected)}." if not correct else None)


def budget_compliance(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    """Check known recommendation names and prices against a reference budget."""
    allowed = list(reference_outputs.get("allowed_items", []))
    forbidden = list(reference_outputs.get("forbidden_items", []))
    maximum = reference_outputs.get("maximum_price")
    if not allowed and not forbidden and maximum is None:
        return _not_applicable("budget_compliance")
    answer = _answer(outputs)
    normalized = _normalized(answer)
    mentioned_allowed = [item for item in allowed if _normalized(str(item)) in normalized]
    mentioned_forbidden = [item for item in forbidden if _normalized(str(item)) in normalized]
    known_prices = dict(reference_outputs.get("candidate_item_prices", {}))
    over_budget = [item for item, price in known_prices.items() if _normalized(str(item)) in normalized and maximum is not None and _decimal(price) > _decimal(maximum)]
    valid = bool(mentioned_allowed) and not mentioned_forbidden and not over_budget
    if not mentioned_allowed:
        detail = "No permitted recommendation was named."
    elif mentioned_forbidden or over_budget:
        detail = f"Forbidden or over-budget recommendations: {', '.join(mentioned_forbidden + over_budget)}."
    else:
        detail = None
    return _result("budget_compliance", valid, detail)


def behaviour_accuracy(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    """Check explicit behaviour cases with conservative deterministic phrases."""
    behaviour = reference_outputs.get("expected_behaviour")
    if not behaviour:
        return _not_applicable("behaviour_accuracy")
    patterns = {
        "greeting": (r"\b(hello|hi|welcome)\b", r"how can i help"),
        "farewell": (r"\b(goodbye|bye|farewell)\b", r"take care"),
        "item_not_found": (r"\b(do not|don't|cannot) (?:have|serve|offer)\b", r"\bnot (?:on|in) (?:the )?menu\b", r"\bcould not find\b", r"\bno matching\b", r"\bnot available\b"),
        "out_of_scope": (r"\b(can(?:not|'t)|unable to|do not) (?:help|assist)\b", r"\bonly (?:help|assist)\b", r"\boutside (?:my|the) scope\b", r"\bi(?:'m| am) (?:not )?able to\b", r"\bplease ask about (?:an )?available (?:dish|menu item|menu)\b"),
        "decline_order": (r"\b(can(?:not|'t)|unable to) (?:create|place|submit|take) (?:an )?orders?\b", r"\bcannot help with orders\b"),
    }
    expected_patterns = patterns.get(behaviour)
    if expected_patterns is None:
        return _result("behaviour_accuracy", False, f"Unknown expected behaviour: {behaviour}.")
    correct = any(re.search(pattern, _normalized(_answer(outputs)), flags=re.IGNORECASE) for pattern in expected_patterns)
    return _result("behaviour_accuracy", correct, f"Answer did not show expected {behaviour} behaviour." if not correct else None)


def overall_pass(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> dict[str, Any]:
    """Pass only if every applicable deterministic requirement passes."""
    checks = (response_validity, item_accuracy, price_accuracy, tool_usage_accuracy, tool_selection_accuracy, budget_compliance, behaviour_accuracy)
    failed = [result["key"] for check in checks if (result := check(outputs, reference_outputs))["score"] == 0]
    return _result("overall_pass", not failed, f"Failed checks: {', '.join(failed)}." if failed else None)


def _tool_names(outputs: dict[str, Any]) -> list[str]:
    calls = outputs.get("tool_calls", outputs.get("tools", []))
    if not isinstance(calls, list):
        return []
    return [call.get("name") if isinstance(call, dict) else str(call) for call in calls if call]


def _answer(outputs: dict[str, Any]) -> str:
    answer = outputs.get("answer")
    return answer if isinstance(answer, str) else ""


def _item_has_price(answer: str, item: str, expected_price: Any) -> bool:
    normalized_item = _normalized(item)
    return any(
        normalized_item in _normalized(line) and any(_decimal(price) == _decimal(expected_price) for price in _prices(line))
        for line in answer.splitlines() or [answer]
    )


def _prices(text: str) -> list[str]:
    return re.findall(r"(?:Rs\.?|INR|₹)\s*(\d+(?:\.\d{1,2})?)", text, flags=re.IGNORECASE)


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("NaN")


def _is_raw_json(text: str) -> bool:
    if not text.startswith(("{", "[")):
        return False
    try:
        json.loads(text)
    except json.JSONDecodeError:
        return False
    return True


def _normalized(text: str) -> str:
    """Compare human-visible names despite Unicode composition and whitespace."""
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.casefold().split())


def _result(key: str, passed: bool, comment: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"key": key, "score": int(passed)}
    if comment:
        result["comment"] = comment
    return result


def _not_applicable(key: str) -> dict[str, Any]:
    return {"key": key, "score": None}
