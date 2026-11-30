from __future__ import annotations

import sqlite3

import pytest

from dineflow.db import get_connection, initialize_database
from dineflow.errors import ConfirmationRequiredError, ValidationError
from dineflow.menu_service import (
    add_menu_item,
    change_item_availability,
    get_all_menu_items,
    get_available_menu_items,
    update_menu_item,
)
from dineflow.order_service import create_order, get_order, update_order_status
from dineflow.seed import seed_menu


def test_database_initialization_creates_all_tables(database_path):
    with get_connection(database_path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"menu_items", "orders", "order_items"} <= tables
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_seed_menu_is_idempotent_and_has_fifteen_items(database_path):
    seed_menu(database_path)
    seed_menu(database_path)
    with get_connection(database_path) as db:
        assert len(get_all_menu_items(db)) == 15


def test_menu_retrieval_creation_update_and_availability(connection):
    item = add_menu_item(connection, name="Pear Tart", description="Poached pear", category="Desserts", price=900)
    assert get_all_menu_items(connection) == [item]
    updated = update_menu_item(connection, item["id"], price=950, description="Roasted pear")
    assert updated["price"] == 950
    assert updated["description"] == "Roasted pear"
    change_item_availability(connection, item["id"], False)
    assert get_available_menu_items(connection) == []


def test_valid_order_uses_database_price_and_snapshots_it(connection, menu_item):
    order = create_order(connection, channel="waiter", table_number="12", confirmed=True,
                         items=[{"menu_item_id": menu_item["id"], "quantity": 2}])
    assert order["total_amount"] == 4200
    assert order["items"][0]["unit_price"] == 2100
    update_menu_item(connection, menu_item["id"], price=2500)
    assert get_order(connection, order["id"])["items"][0]["unit_price"] == 2100


def test_invalid_items_unavailable_items_and_quantities_are_rejected(connection, menu_item):
    with pytest.raises(ValidationError, match="does not exist"):
        create_order(connection, channel="phone", table_number=None, confirmed=True,
                     items=[{"menu_item_id": 999, "quantity": 1}])
    change_item_availability(connection, menu_item["id"], False)
    with pytest.raises(ValidationError, match="unavailable"):
        create_order(connection, channel="phone", table_number=None, confirmed=True,
                     items=[{"menu_item_id": menu_item["id"], "quantity": 1}])
    with pytest.raises(ValidationError, match="positive"):
        create_order(connection, channel="phone", table_number=None, confirmed=True,
                     items=[{"menu_item_id": menu_item["id"], "quantity": 0}])


def test_order_requires_explicit_confirmation(connection, menu_item):
    with pytest.raises(ConfirmationRequiredError):
        create_order(connection, channel="qr", table_number="7", confirmed=False,
                     items=[{"menu_item_id": menu_item["id"], "quantity": 1}])
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_order_creation_is_atomic_on_item_insert_failure(connection, menu_item):
    second = add_menu_item(connection, name="Test Tea", description="Tea", category="Beverages", price=300)
    connection.execute(
        f"""CREATE TRIGGER reject_second_item BEFORE INSERT ON order_items
        WHEN NEW.menu_item_id = {second['id']}
        BEGIN SELECT RAISE(ABORT, 'forced test failure'); END;"""
    )
    with pytest.raises(ValidationError, match="could not be saved"):
        create_order(connection, channel="phone", table_number=None, confirmed=True,
                     items=[{"menu_item_id": menu_item["id"], "quantity": 1},
                            {"menu_item_id": second["id"], "quantity": 1}])
    assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_valid_and_invalid_status_transitions(connection, menu_item):
    order = create_order(connection, channel="phone", table_number=None, confirmed=True,
                         items=[{"menu_item_id": menu_item["id"], "quantity": 1}])
    assert update_order_status(connection, order["id"], "accepted")["status"] == "accepted"
    with pytest.raises(ValidationError, match="Cannot change"):
        update_order_status(connection, order["id"], "completed")
    assert update_order_status(connection, order["id"], "preparing")["status"] == "preparing"
