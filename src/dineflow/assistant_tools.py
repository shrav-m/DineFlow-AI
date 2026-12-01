"""Read-only LangChain tools backed by the canonical menu service."""

from __future__ import annotations

import json
import re
from contextlib import closing
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Annotated, Literal

from langchain_core.tools import tool

from dineflow.db import get_connection
from dineflow.menu_service import get_all_menu_items


Category = Literal["Starters", "Main Courses", "Desserts", "Beverages"]
Availability = Literal["available", "unavailable", "any"]
SortBy = Literal["price_asc", "price_desc", "name"]


def _menu_payload(items: list[dict]) -> str:
    """Serialize canonical menu values for the model and debug interface."""
    return json.dumps(
        [
            {
                "id": item["id"],
                "name": item["name"],
                "description": item["description"],
                "category": item["category"],
                "is_available": item["is_available"],
                "price": f"{item['price'] / 100:.2f}",
                "price_display": f"Rs. {item['price'] / 100:.2f}",
                "price_minor": item["price"],
            }
            for item in items
        ]
    )


def _display_price_to_minor(value: str) -> int:
    """Convert a customer-facing decimal price to integer minor units exactly."""
    normalized = re.sub(r"^(?:rs\.?|inr)\s*", "", str(value).strip(), flags=re.IGNORECASE)
    normalized = normalized.removeprefix("₹").replace(",", "")
    try:
        amount = Decimal(normalized)
    except (InvalidOperation, ValueError) as error:
        raise ValueError("price must be a number such as '25.50'.") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError("price must be a non-negative number.")
    minor = (amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    if Decimal(minor) != amount * 100:
        raise ValueError("price can have at most two decimal places.")
    return int(minor)


def _tool_error(message: str) -> str:
    """Return a safe structured error which the response renderer can hide."""
    return json.dumps({"error": message})


def build_menu_tools(database_path: str | Path):
    """Build the single deterministic menu-query tool used by LangChain."""

    def menu_items() -> list[dict]:
        with closing(get_connection(database_path)) as connection:
            return get_all_menu_items(connection)

    @tool
    def query_menu(
        query: Annotated[str | None, "Optional exact dish name or short text contained in its name or description."] = None,
        category: Annotated[Category | None, "Optional exact category: Starters, Main Courses, Desserts, or Beverages."] = None,
        min_price: Annotated[str | None, "Optional inclusive minimum rupee price, for example 8.50 or Rs. 8.50."] = None,
        max_price: Annotated[str | None, "Optional maximum rupee price, for example 9 or ₹9."] = None,
        availability: Annotated[Availability, "available (default), unavailable, or any."] = "available",
        sort_by: Annotated[SortBy, "price_asc for cheapest first, price_desc for most expensive first, or name."] = "name",
        limit: Annotated[int | None, "Optional positive result limit from 1 through 50."] = None,
        max_price_inclusive: Annotated[bool, "True for 'at or below'; false for strict 'under' or 'less than'."] = True,
    ) -> str:
        """Return canonical menu items after applying all requested filters, then sorting and limiting.

        Use this tool for every factual menu question. Combine category with max_price for
        budget recommendations. For cheapest or most expensive, set sort_by and limit=1.
        A false max_price_inclusive excludes an item priced exactly at max_price.
        """
        try:
            minimum_minor = _display_price_to_minor(min_price) if min_price is not None else None
            maximum_minor = _display_price_to_minor(max_price) if max_price is not None else None
        except ValueError as error:
            return _tool_error(str(error))
        if minimum_minor is not None and maximum_minor is not None and minimum_minor > maximum_minor:
            return _tool_error("min_price cannot be greater than max_price.")
        if limit is not None and (isinstance(limit, bool) or not 1 <= limit <= 50):
            return _tool_error("limit must be a whole number from 1 through 50.")

        normalized_query = query.strip().casefold() if query else ""
        filtered = [
            item
            for item in menu_items()
            if (availability == "any" or item["is_available"] is (availability == "available"))
            and (category is None or item["category"] == category)
            and (
                not normalized_query
                or normalized_query in item["name"].casefold()
                or normalized_query in item["description"].casefold()
            )
            and (minimum_minor is None or item["price"] >= minimum_minor)
            and (
                maximum_minor is None
                or item["price"] < maximum_minor
                or (max_price_inclusive and item["price"] == maximum_minor)
            )
        ]
        if sort_by == "price_asc":
            filtered.sort(key=lambda item: (item["price"], item["name"].casefold()))
        elif sort_by == "price_desc":
            filtered.sort(key=lambda item: (-item["price"], item["name"].casefold()))
        else:
            filtered.sort(key=lambda item: item["name"].casefold())
        return _menu_payload(filtered[:limit] if limit is not None else filtered)

    return [query_menu]
