"""Deterministic order application services."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from dineflow.errors import ConfirmationRequiredError, NotFoundError, ValidationError


CHANNELS = {"waiter", "qr", "phone"}
STATUSES = {"pending", "accepted", "preparing", "ready", "completed", "cancelled", "rejected"}
STATUS_TRANSITIONS = {
    "pending": {"accepted", "cancelled", "rejected"},
    "accepted": {"preparing", "cancelled"},
    "preparing": {"ready", "cancelled"},
    "ready": {"completed"},
    "completed": set(),
    "cancelled": set(),
    "rejected": set(),
}


def validate_quantity(quantity: int) -> None:
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
        raise ValidationError("Quantity must be a positive integer.")


def _validate_channel_and_table(channel: str, table_number: str | None) -> None:
    if channel not in CHANNELS:
        raise ValidationError("Channel must be waiter, qr, or phone.")
    if channel == "phone" and table_number:
        raise ValidationError("Phone orders cannot have a table number.")
    if channel in {"waiter", "qr"} and not (table_number and table_number.strip()):
        raise ValidationError("Waiter and QR orders require a table number.")


def validate_selected_menu_items(connection: sqlite3.Connection, items: Sequence[dict]) -> list[dict]:
    if not items:
        raise ValidationError("An order must contain at least one item.")
    resolved: list[dict] = []
    for item in items:
        menu_item_id = item.get("menu_item_id")
        quantity = item.get("quantity")
        if not isinstance(menu_item_id, int) or isinstance(menu_item_id, bool):
            raise ValidationError("Each item requires an integer menu_item_id.")
        validate_quantity(quantity)
        menu_item = connection.execute(
            "SELECT id, name, price, is_available FROM menu_items WHERE id = ?", (menu_item_id,)
        ).fetchone()
        if menu_item is None:
            raise ValidationError(f"Menu item {menu_item_id} does not exist.")
        if not menu_item["is_available"]:
            raise ValidationError(f"Menu item {menu_item_id} is unavailable.")
        resolved.append({"menu_item_id": menu_item["id"], "name": menu_item["name"],
                         "quantity": quantity, "unit_price": menu_item["price"],
                         "line_total": menu_item["price"] * quantity})
    return resolved


def calculate_order_total(items: Sequence[dict]) -> int:
    return sum(item["unit_price"] * item["quantity"] for item in items)


def _order_from_row(connection: sqlite3.Connection, row: sqlite3.Row) -> dict:
    item_rows = connection.execute(
        """SELECT oi.menu_item_id, mi.name AS menu_item_name, oi.quantity, oi.unit_price,
                  oi.quantity * oi.unit_price AS line_total
           FROM order_items oi JOIN menu_items mi ON mi.id = oi.menu_item_id
           WHERE oi.order_id = ? ORDER BY oi.id""", (row["id"],)
    ).fetchall()
    return {**dict(row), "items": [dict(item) for item in item_rows]}


def create_order(
    connection: sqlite3.Connection, *, channel: str, table_number: str | None,
    items: Sequence[dict], confirmed: bool,
) -> dict:
    if not confirmed:
        raise ConfirmationRequiredError("Explicit confirmation is required before submitting an order.")
    _validate_channel_and_table(channel, table_number)
    try:
        with connection:
            resolved_items = validate_selected_menu_items(connection, items)
            total_amount = calculate_order_total(resolved_items)
            cursor = connection.execute(
                """INSERT INTO orders (table_number, channel, status, total_amount)
                VALUES (?, ?, 'pending', ?)""",
                (table_number.strip() if table_number else None, channel, total_amount),
            )
            order_id = cursor.lastrowid
            connection.executemany(
                """INSERT INTO order_items (order_id, menu_item_id, quantity, unit_price)
                VALUES (?, ?, ?, ?)""",
                [(order_id, item["menu_item_id"], item["quantity"], item["unit_price"])
                 for item in resolved_items],
            )
    except sqlite3.IntegrityError as error:
        raise ValidationError("Order could not be saved.") from error
    return get_order(connection, order_id)


def get_order(connection: sqlite3.Connection, order_id: int) -> dict:
    row = connection.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Order {order_id} was not found.")
    return _order_from_row(connection, row)


def get_all_orders(connection: sqlite3.Connection) -> list[dict]:
    rows = connection.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    return [_order_from_row(connection, row) for row in rows]


def update_order_status(connection: sqlite3.Connection, order_id: int, status: str) -> dict:
    if status not in STATUSES:
        raise ValidationError("Unknown order status.")
    order = get_order(connection, order_id)
    if status not in STATUS_TRANSITIONS[order["status"]]:
        raise ValidationError(f"Cannot change {order['status']} order to {status}.")
    with connection:
        connection.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
    return get_order(connection, order_id)
