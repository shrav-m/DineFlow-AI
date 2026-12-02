"""Read-only LangChain tools backed by the canonical menu-query service."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from langchain_core.tools import tool

from dineflow.db import get_connection
from dineflow.menu_query import MenuQueryError, query_menu_items
from dineflow.menu_service import get_all_menu_items


Category = Literal["Starters", "Main Courses", "Desserts", "Beverages"]
Availability = Literal["available", "unavailable", "any"]
SortBy = Literal["price_asc", "price_desc", "name"]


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
        """Return canonical menu items after applying all requested filters, sorting, and limiting."""
        try:
            return json.dumps(query_menu_items(
                menu_items(), query=query, category=category, min_price=min_price,
                max_price=max_price, availability=availability, sort_by=sort_by,
                limit=limit, max_price_inclusive=max_price_inclusive,
            ))
        except MenuQueryError as error:
            return _tool_error(str(error))

    return [query_menu]
