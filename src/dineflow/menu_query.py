"""Deterministic canonical menu querying shared by read-only integrations."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal


Category = Literal["Starters", "Main Courses", "Desserts", "Beverages"]
Availability = Literal["available", "unavailable", "any"]
SortBy = Literal["price_asc", "price_desc", "name"]


class MenuQueryError(ValueError):
    """Raised when a deterministic menu-query filter is invalid."""


def query_menu_items(
    items: list[dict], *, query: str | None = None, category: Category | None = None,
    min_price: str | None = None, max_price: str | None = None,
    availability: Availability = "available", sort_by: SortBy = "name",
    limit: int | None = None, max_price_inclusive: bool = True,
) -> list[dict]:
    """Filter canonical menu records before sorting, limiting, and serialization."""
    try:
        minimum_minor = display_price_to_minor(min_price) if min_price is not None else None
        maximum_minor = display_price_to_minor(max_price) if max_price is not None else None
    except ValueError as error:
        raise MenuQueryError(str(error)) from error
    if minimum_minor is not None and maximum_minor is not None and minimum_minor > maximum_minor:
        raise MenuQueryError("min_price cannot be greater than max_price.")
    if limit is not None and (isinstance(limit, bool) or not 1 <= limit <= 50):
        raise MenuQueryError("limit must be a whole number from 1 through 50.")

    normalized_query = query.strip().casefold() if query else ""
    filtered = [
        item for item in items
        if (availability == "any" or item["is_available"] is (availability == "available"))
        and (category is None or item["category"] == category)
        and (not normalized_query or normalized_query in item["name"].casefold() or normalized_query in item["description"].casefold())
        and (minimum_minor is None or item["price"] >= minimum_minor)
        and (maximum_minor is None or item["price"] < maximum_minor or (max_price_inclusive and item["price"] == maximum_minor))
    ]
    if sort_by == "price_asc":
        filtered.sort(key=lambda item: (item["price"], item["name"].casefold()))
    elif sort_by == "price_desc":
        filtered.sort(key=lambda item: (-item["price"], item["name"].casefold()))
    else:
        filtered.sort(key=lambda item: item["name"].casefold())
    if limit is not None:
        filtered = filtered[:limit]
    return [canonical_menu_item(item) for item in filtered]


def display_price_to_minor(value: str) -> int:
    """Convert a customer-facing decimal price to integer minor units exactly."""
    normalized = re.sub(r"^(?:rs\.?|inr)\s*", "", str(value).strip(), flags=re.IGNORECASE)
    normalized = normalized.removeprefix("₹").removeprefix("â‚¹").replace(",", "")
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


def canonical_menu_item(item: dict) -> dict:
    """Render the stable JSON shape used by every menu-query caller."""
    return {
        "id": item["id"], "name": item["name"], "description": item["description"],
        "category": item["category"], "is_available": item["is_available"],
        "price": f"{item['price'] / 100:.2f}", "price_display": f"Rs. {item['price'] / 100:.2f}",
        "price_minor": item["price"],
    }
