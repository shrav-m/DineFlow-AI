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
    expected_calls = _expected_tool_calls(outputs, reference_outputs)
    if expected_calls is None:
        return _not_applicable("tool_selection_accuracy")
    actual_calls = _tool_calls(outputs)
    unmatched = [expected for expected in expected_calls if not any(_tool_call_matches(actual, expected) for actual in actual_calls)]
    if not unmatched:
        return _result("tool_selection_accuracy", True)
    return _result("tool_selection_accuracy", False, f"Expected executed calls {expected_calls}, observed {actual_calls}; unmatched {unmatched}.")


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
    return [call["name"] for call in _tool_calls(outputs)]


def _tool_calls(outputs: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize only recorded executions; never infer a call from an answer."""
    calls = outputs.get("tool_calls", outputs.get("tools", []))
    if not isinstance(calls, list):
        return []
    normalized: list[dict[str, Any]] = []
    for call in calls:
        if isinstance(call, str) and call:
            normalized.append({"name": call, "arguments": None})
        elif isinstance(call, dict) and isinstance(call.get("name"), str) and call["name"]:
            name = call["name"]
            arguments = call.get("arguments", call.get("args", call.get("input")))
            normalized.append({"name": name, "arguments": _normalize_tool_arguments(name, arguments)})
    return normalized


def _normalize_tool_arguments(name: str, arguments: Any) -> Any:
    """Normalize only lexical values that the query_menu schema accepts equivalently.

    LangChain records the model's pre-validation tool-call payload.  The query tool's
    typed schema then accepts canonical boolean and integer strings before executing it.
    Preserve all other values verbatim so malformed categories, prices, and filters
    continue to fail the strict contract comparison.
    """
    if name != "query_menu" or not isinstance(arguments, dict):
        return arguments
    normalized = dict(arguments)
    # LangFlow's optional text inputs are represented as empty strings (and older
    # traces can use null/"null").  The component omits those values before it
    # calls the API, so removing only those representations preserves execution
    # semantics without accepting a real filter value.
    for key in ("query", "category", "min_price", "max_price", "sort_by", "limit"):
        value = normalized.get(key)
        if value is None or (isinstance(value, str) and (not value.strip() or value.casefold() == "null")):
            normalized.pop(key, None)
    # The tool schema's default is part of the executed call semantics.  Record it
    # explicitly so contracts can require the available-menu safety boundary.
    normalized.setdefault("availability", "available")
    inclusive = normalized.get("max_price_inclusive")
    if isinstance(inclusive, str):
        parsed_boolean = {"true": True, "false": False}.get(inclusive.casefold())
        if parsed_boolean is not None:
            normalized["max_price_inclusive"] = parsed_boolean
    limit = normalized.get("limit")
    if isinstance(limit, str) and re.fullmatch(r"(?:0|[1-9]\d*)", limit):
        normalized["limit"] = int(limit)
    # The boundary flag has no effect unless a maximum price is supplied.
    if "max_price" not in normalized:
        normalized.pop("max_price_inclusive", None)
    return normalized


def _expected_tool_calls(outputs: dict[str, Any], reference_outputs: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Select a framework-specific contract, retaining legacy flat references."""
    by_assistant = reference_outputs.get("expected_tool_calls_by_assistant")
    assistant = outputs.get("assistant")
    if isinstance(by_assistant, dict) and isinstance(assistant, str):
        expected = by_assistant.get(assistant)
        return [call for call in expected if isinstance(call, dict)] if isinstance(expected, list) else None
    expected = reference_outputs.get("expected_tool_calls")
    if isinstance(expected, list):
        return [call for call in expected if isinstance(call, dict)]
    legacy = reference_outputs.get("expected_tools")
    if legacy is None and reference_outputs.get("expected_tool"):
        legacy = [reference_outputs["expected_tool"]]
    return [{"name": str(name)} for name in legacy] if isinstance(legacy, list) and legacy else None


def _tool_call_matches(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    if actual["name"] != expected.get("name"):
        return False
    required_arguments = expected.get("arguments")
    if required_arguments is None:
        return True
    actual_arguments = actual.get("arguments")
    if not isinstance(required_arguments, dict) or not isinstance(actual_arguments, dict):
        return False
    expected_arguments = _normalize_tool_arguments(actual["name"], required_arguments)
    actual_arguments = _normalize_tool_arguments(actual["name"], actual_arguments)
    return (
        set(actual_arguments) == set(expected_arguments)
        and all(_argument_values_match(actual_arguments[key], value) for key, value in expected_arguments.items())
    )


def _argument_values_match(actual: Any, expected: Any) -> bool:
    if isinstance(actual, str) and isinstance(expected, str):
        return _normalized(actual) == _normalized(expected)
    if isinstance(actual, bool) or isinstance(expected, bool):
        return actual is expected
    if isinstance(actual, (int, float, Decimal)) and isinstance(expected, (int, float, Decimal)):
        return _decimal(actual) == _decimal(expected)
    return actual == expected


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
