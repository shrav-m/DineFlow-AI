"""LangFlow custom component source for the read-only DineFlow query-menu API."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import requests
from lfx.custom import Component
from lfx.io import BoolInput, DropdownInput, MessageInput, MessageTextInput, Output
from lfx.schema.message import Message


class QueryMenuTool(Component):
    """Transport structured menu filters to DineFlow's deterministic read-only API."""

    display_name = "Query Menu Tool"
    description = "Read-only canonical DineFlow menu queries with validated structured filters."
    icon = "utensils"
    name = "QueryMenuTool"

    inputs = [
        # This is wired from IntentGuard's menu branch.  It is deliberately not
        # tool-mode input: the customer request is flow context, never an LLM
        # supplied query argument.
        MessageInput(name="request_context", display_name="Request Context", required=False, tool_mode=False),
        MessageTextInput(name="query", display_name="Text Query", info="Optional dish-name or description search.", required=False, tool_mode=True),
        DropdownInput(name="category", display_name="Category", options=["", "Starters", "Main Courses", "Desserts", "Beverages"], value="", required=False, tool_mode=True),
        MessageTextInput(name="min_price", display_name="Minimum Price", info="Optional inclusive rupee price, for example 8.50.", required=False, tool_mode=True),
        MessageTextInput(name="max_price", display_name="Maximum Price", info="Optional rupee price, for example 9.", required=False, tool_mode=True),
        BoolInput(name="max_price_inclusive", display_name="Maximum Is Inclusive", info="False means strict under; true means at-or-below when max_price is supplied.", value=False, required=False, tool_mode=True),
        DropdownInput(name="availability", display_name="Availability", info="Use available for customer menu requests. Use unavailable or any only when explicitly requested.", options=["available", "unavailable", "any"], value="available", required=False, tool_mode=True),
        # Tool-mode inputs are text because LangFlow 1.13 serializes omitted
        # integer and enum arguments as JSON null before invoking a tool.
        # The endpoint remains the sole validator for these values.
        MessageTextInput(name="sort_by", display_name="Sort By", info="Optional: name, price_asc, or price_desc.", value="", required=False, tool_mode=True),
        MessageTextInput(name="limit", display_name="Result Limit", info="Optional integer result limit from 1 through 50.", value="", required=False, tool_mode=True),
    ]

    outputs = [Output(name="result", display_name="Canonical Menu Results", method="query_menu")]

    def query_menu(self) -> Message:
        proposed = self._proposed_arguments()
        params, violations = validate_query_arguments(proposed, self._request_text())
        audit: dict[str, Any] = {
            "proposed_arguments": proposed,
            "executed_arguments": params if not violations else None,
            "violations": violations,
        }
        if violations:
            return Message(text=json.dumps({"status": "rejected", "audit": audit}, ensure_ascii=False))
        try:
            response = requests.get("http://127.0.0.1:8000/menu/query", params=params, timeout=10, allow_redirects=False)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as error:
            return Message(text=json.dumps({"status": "error", "audit": audit, "error": str(error)}, ensure_ascii=False))
        if not isinstance(payload, list):
            return Message(text=json.dumps({"status": "error", "audit": audit, "error": "Unexpected menu response."}))
        return Message(text=json.dumps({"status": "success", "audit": audit, "items": payload}, ensure_ascii=False))

    def _request_text(self) -> str:
        context = getattr(self, "request_context", None)
        return context.text if isinstance(context, Message) and isinstance(context.text, str) else ""

    def _proposed_arguments(self) -> dict[str, Any]:
        return {name: getattr(self, name, None) for name in (
            "query", "category", "min_price", "max_price", "max_price_inclusive", "availability", "sort_by", "limit"
        )}

    def _params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        inclusive = self.max_price_inclusive
        if isinstance(inclusive, bool):
            params["max_price_inclusive"] = inclusive
        elif isinstance(inclusive, str) and inclusive.strip() and inclusive.casefold() != "null":
            params["max_price_inclusive"] = inclusive.strip()
        if self.availability in {"available", "unavailable", "any"}:
            params["availability"] = self.availability
        for name in ("query", "category", "min_price", "max_price"):
            value = getattr(self, name, None)
            if isinstance(value, str) and value.strip():
                params[name] = value.strip()
        for name in ("sort_by", "limit"):
            value = getattr(self, name, None)
            if isinstance(value, str) and value.strip() and value.strip().lower() != "null":
                params[name] = value.strip()
        return params


_CATEGORIES = {"starters": "Starters", "main courses": "Main Courses", "desserts": "Desserts", "beverages": "Beverages"}
_STRICT_MAX = re.compile(r"\b(?:under|below|less\s+than)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d{1,2})?)", re.I)
_INCLUSIVE_MAX = re.compile(r"\b(?:at\s+most|up\s+to|no\s+more\s+than)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d{1,2})?)", re.I)
_MINIMUM = re.compile(r"\b(?:over|above|at\s+least)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d{1,2})?)", re.I)


def extract_budget_constraints(request: str) -> dict[str, Any]:
    """Extract only explicit, generic menu constraints from a customer request."""
    normalized = " ".join(request.casefold().split())
    result: dict[str, Any] = {"availability": "available"}
    for phrase, category in _CATEGORIES.items():
        if re.search(rf"\b{re.escape(phrase.rstrip('s'))}s?\b", normalized):
            result["category"] = category
            break
    if match := _STRICT_MAX.search(normalized):
        result.update(max_price=match.group(1), max_price_inclusive=False)
    elif match := _INCLUSIVE_MAX.search(normalized):
        result.update(max_price=match.group(1), max_price_inclusive=True)
    elif match := _MINIMUM.search(normalized):
        result["min_price"] = match.group(1)
    if re.search(r"\bcheapest\b", normalized): result.update(sort_by="price_asc", limit=1)
    if re.search(r"\b(?:most expensive|priciest)\b", normalized): result.update(sort_by="price_desc", limit=1)
    if re.search(r"\bunavailable\b", normalized): result["availability"] = "unavailable"
    elif re.search(r"\b(?:all|any)\b.*\b(?:items?|dishes?|menu)\b", normalized): result["availability"] = "any"
    return result


def validate_query_arguments(proposed: dict[str, Any], request: str) -> tuple[dict[str, Any], list[str]]:
    """Permit transport equivalents, but reject semantic changes before the API call."""
    normalized: dict[str, Any] = {}
    for key, value in proposed.items():
        if value is None or (isinstance(value, str) and (not value.strip() or value.casefold() == "null")):
            continue
        normalized[key] = value.strip() if isinstance(value, str) else value
    normalized.setdefault("availability", "available")
    if isinstance(normalized.get("max_price_inclusive"), str):
        value = normalized["max_price_inclusive"].casefold()
        if value in {"true", "false"}: normalized["max_price_inclusive"] = value == "true"
    if isinstance(normalized.get("limit"), str) and normalized["limit"].isdigit(): normalized["limit"] = int(normalized["limit"])
    expected = extract_budget_constraints(request)
    violations: list[str] = []
    for key in ("category", "availability", "min_price", "max_price", "max_price_inclusive", "sort_by", "limit"):
        if key in expected and normalized.get(key) != expected[key]:
            violations.append(f"{key} must be {expected[key]!r} for this request")
    for key in ("min_price", "max_price"):
        if key in normalized:
            try:
                if Decimal(str(normalized[key])) < 0: raise InvalidOperation
            except (InvalidOperation, ValueError):
                violations.append(f"{key} must be a non-negative decimal")
    if "min_price" in normalized and "max_price" in normalized:
        try:
            if Decimal(str(normalized["min_price"])) > Decimal(str(normalized["max_price"])): violations.append("min_price cannot exceed max_price")
        except InvalidOperation: pass
    # The Boolean transport field defaults to false.  It has no meaning without
    # a maximum price, so omit that default rather than treating it as a filter.
    if "max_price" not in normalized:
        normalized.pop("max_price_inclusive", None)
    if normalized.get("sort_by") not in {None, "name", "price_asc", "price_desc"}: violations.append("sort_by is invalid")
    if "limit" in normalized and (not isinstance(normalized["limit"], int) or not 1 <= normalized["limit"] <= 50): violations.append("limit must be an integer from 1 through 50")
    if normalized.get("availability") not in {"available", "unavailable", "any"}: violations.append("availability is invalid")
    return normalized, violations
