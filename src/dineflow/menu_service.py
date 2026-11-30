"""Deterministic menu application services."""

from __future__ import annotations

import sqlite3

from dineflow.errors import NotFoundError, ValidationError


def _item(row: sqlite3.Row) -> dict:
    return {**dict(row), "is_available": bool(row["is_available"])}


def _validate_menu_values(name: str, category: str, price: int) -> None:
    if not name.strip():
        raise ValidationError("Menu item name is required.")
    if not category.strip():
        raise ValidationError("Menu item category is required.")
    if not isinstance(price, int) or isinstance(price, bool) or price < 0:
        raise ValidationError("Price must be a non-negative integer in minor units.")


def get_all_menu_items(connection: sqlite3.Connection) -> list[dict]:
    rows = connection.execute("SELECT * FROM menu_items ORDER BY category, name").fetchall()
    return [_item(row) for row in rows]


def get_available_menu_items(connection: sqlite3.Connection) -> list[dict]:
    rows = connection.execute(
        "SELECT * FROM menu_items WHERE is_available = 1 ORDER BY category, name"
    ).fetchall()
    return [_item(row) for row in rows]


def get_menu_item(connection: sqlite3.Connection, item_id: int) -> dict:
    row = connection.execute("SELECT * FROM menu_items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Menu item {item_id} was not found.")
    return _item(row)


def add_menu_item(
    connection: sqlite3.Connection,
    *,
    name: str,
    description: str,
    category: str,
    price: int,
    is_available: bool = True,
) -> dict:
    _validate_menu_values(name, category, price)
    try:
        with connection:
            cursor = connection.execute(
                """INSERT INTO menu_items (name, description, category, price, is_available)
                VALUES (?, ?, ?, ?, ?)""",
                (name.strip(), description.strip(), category.strip(), price, int(is_available)),
            )
    except sqlite3.IntegrityError as error:
        raise ValidationError("A menu item with this name already exists.") from error
    return get_menu_item(connection, cursor.lastrowid)


def update_menu_item(connection: sqlite3.Connection, item_id: int, **changes: object) -> dict:
    existing = get_menu_item(connection, item_id)
    allowed = {"name", "description", "category", "price", "is_available"}
    unknown = set(changes) - allowed
    if unknown:
        raise ValidationError(f"Unknown menu fields: {', '.join(sorted(unknown))}.")
    if not changes:
        return existing
    if any(value is None for value in changes.values()):
        raise ValidationError("Menu fields cannot be null.")
    values = {field: changes.get(field, existing[field]) for field in allowed}
    _validate_menu_values(str(values["name"]), str(values["category"]), values["price"])  # type: ignore[arg-type]
    if not isinstance(values["is_available"], bool):
        raise ValidationError("Availability must be true or false.")
    try:
        with connection:
            connection.execute(
                """UPDATE menu_items SET name = ?, description = ?, category = ?, price = ?,
                is_available = ? WHERE id = ?""",
                (str(values["name"]).strip(), str(values["description"]).strip(),
                 str(values["category"]).strip(), values["price"], int(values["is_available"]), item_id),
            )
    except sqlite3.IntegrityError as error:
        raise ValidationError("A menu item with this name already exists.") from error
    return get_menu_item(connection, item_id)


def change_item_availability(connection: sqlite3.Connection, item_id: int, is_available: bool) -> dict:
    return update_menu_item(connection, item_id, is_available=is_available)
