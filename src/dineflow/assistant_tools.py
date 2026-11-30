"""Read-only LangChain tools backed by the canonical menu service."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Annotated

from langchain_core.tools import tool

from dineflow.db import get_connection
from dineflow.menu_service import get_available_menu_items


def _menu_payload(items: list[dict]) -> str:
    """Serialize canonical menu values for the model and debug interface."""
    return json.dumps(
        [
            {
                "id": item["id"],
                "name": item["name"],
                "description": item["description"],
                "category": item["category"],
                "price": f"{item['price'] / 100:.2f}",
                "price_display": f"Rs. {item['price'] / 100:.2f}",
                "price_minor": item["price"],
            }
            for item in items
        ]
    )


def _display_price_to_minor(value: str) -> int:
    """Convert a customer-facing decimal price to integer minor units exactly."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError) as error:
        raise ValueError("maximum_price must be a number such as '25.50'.") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError("maximum_price must be a non-negative number.")
    minor = (amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    if Decimal(minor) != amount * 100:
        raise ValueError("maximum_price can have at most two decimal places.")
    return int(minor)


def build_menu_tools(database_path: str | Path):
    """Build tools whose data always comes from the supplied SQLite database."""

    def available_items() -> list[dict]:
        with get_connection(database_path) as connection:
            return get_available_menu_items(connection)

    @tool
    def get_available_menu() -> str:
        """Get every currently available menu item with canonical descriptions, categories, and prices."""
        return _menu_payload(available_items())

    @tool
    def search_menu(
        query: Annotated[str, "Case-insensitive word or phrase to find in item names or descriptions."],
    ) -> str:
        """Search currently available menu items by name or description keyword."""
        normalized = query.strip().casefold()
        if not normalized:
            return _menu_payload([])
        matches = [
            item for item in available_items()
            if normalized in item["name"].casefold() or normalized in item["description"].casefold()
        ]
        return _menu_payload(matches)

    @tool
    def get_menu_by_category(
        category: Annotated[str, "Menu category, such as 'Starters', 'Main Courses', 'Desserts', or 'Beverages'."],
    ) -> str:
        """Get currently available menu items in one category."""
        normalized = category.strip().casefold()
        return _menu_payload([item for item in available_items() if item["category"].casefold() == normalized])

    @tool
    def get_menu_by_budget(
        maximum_price: Annotated[str, "Maximum displayed price in major currency units, for example '25.50'."],
    ) -> str:
        """Get currently available dishes at or below a maximum displayed price."""
        try:
            maximum_minor = _display_price_to_minor(maximum_price)
        except ValueError as error:
            return json.dumps({"error": str(error)})
        return _menu_payload([item for item in available_items() if item["price"] <= maximum_minor])

    return [get_available_menu, search_menu, get_menu_by_category, get_menu_by_budget]
