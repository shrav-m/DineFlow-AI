"""Focused SQLite schema and inventory coverage for reservation foundations."""

from __future__ import annotations

import sqlite3

import pytest

from dineflow.db import get_connection, initialize_database


def _reservation_values(**changes: object) -> dict[str, object]:
    values: dict[str, object] = {
        "reference": "reservation-reference",
        "table_id": 1,
        "guest_name": "Ada Guest",
        "guest_contact": "ada@example.test",
        "party_size": 2,
        "start_at": "2026-12-10T11:00:00Z",
        "end_at": "2026-12-10T12:30:00Z",
        "status": "confirmed",
        "confirmation_key": "confirmation-key",
    }
    values.update(changes)
    return values


def _insert_reservation(connection: sqlite3.Connection, **changes: object) -> None:
    values = _reservation_values(**changes)
    connection.execute(
        """INSERT INTO reservations (
            reference, table_id, guest_name, guest_contact, party_size,
            start_at, end_at, status, confirmation_key
        ) VALUES (
            :reference, :table_id, :guest_name, :guest_contact, :party_size,
            :start_at, :end_at, :status, :confirmation_key
        )""",
        values,
    )


def test_fresh_database_has_reservation_schema_and_initial_inventory(database_path):
    with get_connection(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        indexes = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        inventory = connection.execute(
            "SELECT name, capacity, is_active FROM restaurant_tables ORDER BY name"
        ).fetchall()

    assert {"restaurant_tables", "reservations"} <= tables
    assert {"reservations_table_time_idx", "reservations_reference_idx"} <= indexes
    assert [tuple(row) for row in inventory] == [
        ("T1", 2, 1), ("T2", 2, 1), ("T3", 2, 1),
        ("T4", 4, 1), ("T5", 4, 1), ("T6", 4, 1),
        ("T7", 6, 1), ("T8", 8, 1),
    ]
    assert sum(row["capacity"] for row in inventory) == 32


def test_repeated_initialization_does_not_duplicate_or_overwrite_table_inventory(database_path):
    with get_connection(database_path) as connection:
        connection.execute("UPDATE restaurant_tables SET capacity = 3, is_active = 0 WHERE name = 'T1'")
        connection.commit()

    initialize_database(database_path)
    initialize_database(database_path)

    with get_connection(database_path) as connection:
        inventory = connection.execute(
            "SELECT name, capacity, is_active FROM restaurant_tables ORDER BY name"
        ).fetchall()

    assert len(inventory) == 8
    assert tuple(inventory[0]) == ("T1", 3, 0)


def test_legacy_menu_and_order_database_is_upgraded_without_data_loss(tmp_path):
    database_path = tmp_path / "legacy.sqlite3"
    legacy_schema = """
    CREATE TABLE menu_items (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        description TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL,
        price INTEGER NOT NULL CHECK (price >= 0),
        is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1))
    );
    CREATE TABLE orders (
        id INTEGER PRIMARY KEY,
        table_number TEXT NULL,
        channel TEXT NOT NULL CHECK (channel IN ('waiter', 'qr', 'phone')),
        status TEXT NOT NULL CHECK (status IN ('pending', 'accepted', 'preparing', 'ready', 'completed', 'cancelled', 'rejected')),
        total_amount INTEGER NOT NULL CHECK (total_amount >= 0),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE order_items (
        id INTEGER PRIMARY KEY,
        order_id INTEGER NOT NULL,
        menu_item_id INTEGER NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
        FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
        FOREIGN KEY (menu_item_id) REFERENCES menu_items(id)
    );
    """
    with sqlite3.connect(database_path) as connection:
        connection.executescript(legacy_schema)
        connection.execute(
            "INSERT INTO menu_items (name, category, price) VALUES ('Legacy Soup', 'Starters', 600)"
        )
        connection.execute(
            "INSERT INTO orders (table_number, channel, status, total_amount) VALUES ('4', 'qr', 'pending', 600)"
        )
        connection.execute(
            "INSERT INTO order_items (order_id, menu_item_id, quantity, unit_price) VALUES (1, 1, 1, 600)"
        )

    initialize_database(database_path)

    with get_connection(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM order_items").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM restaurant_tables").fetchone()[0] == 8
        assert connection.execute("SELECT name FROM menu_items WHERE id = 1").fetchone()[0] == "Legacy Soup"


@pytest.mark.parametrize(
    ("statement", "parameters"),
    [
        ("INSERT INTO restaurant_tables (name, capacity) VALUES ('Too Small', 0)", ()),
        ("INSERT INTO restaurant_tables (name, capacity) VALUES ('', 2)", ()),
    ],
)
def test_restaurant_table_constraints_reject_invalid_values(database_path, statement, parameters):
    with get_connection(database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement, parameters)


@pytest.mark.parametrize(
    "changes",
    [
        {"party_size": 0},
        {"party_size": 9},
        {"status": "draft"},
        {"guest_name": ""},
        {"guest_contact": ""},
        {"end_at": "2026-12-10T11:00:00Z"},
    ],
)
def test_reservation_constraints_reject_invalid_required_values(database_path, changes):
    with get_connection(database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            _insert_reservation(connection, **changes)


def test_reservation_constraints_enforce_foreign_keys_and_unique_identifiers(database_path):
    with get_connection(database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            _insert_reservation(connection, table_id=999)

        _insert_reservation(connection)

        with pytest.raises(sqlite3.IntegrityError):
            _insert_reservation(connection, confirmation_key="second-key")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_reservation(connection, reference="second-reference")
        with pytest.raises(sqlite3.IntegrityError):
            _insert_reservation(
                connection,
                reference="third-reference",
                confirmation_key="confirmation-key",
            )
