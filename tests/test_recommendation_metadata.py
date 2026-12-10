from __future__ import annotations

import sqlite3

import pytest

from dineflow.db import get_connection, initialize_database
from dineflow.errors import NotFoundError, ValidationError
from dineflow.menu_service import update_menu_item
from dineflow.order_service import create_order
from dineflow.recommendation_metadata import get_menu_metadata, save_menu_metadata, save_pairing
from dineflow.seed import DEMO_RECOMMENDATION_METADATA, seed_menu


def test_fresh_seed_covers_all_fifteen_items_and_pairings(database_path):
    seed_menu(database_path)
    with get_connection(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0] == 15
        assert connection.execute("SELECT COUNT(*) FROM menu_item_metadata").fetchone()[0] == 15
        assert connection.execute("SELECT COUNT(*) FROM menu_item_pairings").fetchone()[0] == 15
        row = get_menu_metadata(connection, 1)
        assert row["metadata_status"] == "synthetic"
        assert row["provenance"] == "synthetic_demo"


def test_existing_menu_and_order_database_is_upgraded_without_data_loss(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE menu_items (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '', category TEXT NOT NULL, price INTEGER NOT NULL,
                is_available INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE orders (id INTEGER PRIMARY KEY, table_number TEXT, channel TEXT NOT NULL,
                status TEXT NOT NULL, total_amount INTEGER NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE order_items (id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL,
                menu_item_id INTEGER NOT NULL, quantity INTEGER NOT NULL, unit_price INTEGER NOT NULL);
            INSERT INTO menu_items VALUES (41, 'Legacy Soup', 'A preserved row', 'Starters', 600, 1);
            INSERT INTO orders VALUES (7, '4', 'qr', 'pending', 600, '2026-01-01');
        """)
    initialize_database(path)
    with get_connection(path) as connection:
        assert connection.execute("SELECT name, price FROM menu_items WHERE id = 41").fetchone()[:2] == ("Legacy Soup", 600)
        assert connection.execute("SELECT COUNT(*) FROM orders WHERE id = 7").fetchone()[0] == 1
        assert {row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {"menu_item_metadata", "menu_item_pairings"}


def test_metadata_seed_is_idempotent_and_preserves_menu_values(database_path):
    seed_menu(database_path)
    with get_connection(database_path) as connection:
        before = connection.execute("SELECT id, name, price, is_available FROM menu_items WHERE name = 'Lemon Tart'").fetchone()
        create_order(connection, channel="phone", table_number=None, confirmed=True,
                     items=[{"menu_item_id": before["id"], "quantity": 1}])
        update_menu_item(connection, before["id"], price=999, is_available=False)
    seed_menu(database_path)
    with get_connection(database_path) as connection:
        after = connection.execute("SELECT id, name, price, is_available FROM menu_items WHERE name = 'Lemon Tart'").fetchone()
        assert tuple(after) == (before["id"], "Lemon Tart", 999, 0)
        assert connection.execute("SELECT COUNT(*) FROM menu_item_metadata").fetchone()[0] == 15
        assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1


def test_unknown_dietary_and_allergen_values_are_explicit(connection, menu_item):
    saved = save_menu_metadata(connection, menu_item["id"], {
        "ingredients": [], "dietary": {"status": "unknown", "values": []},
        "allergens": {"status": "unknown", "values": []}, "taste_tags": [],
        "texture_tags": [], "spice_level": "unknown", "metadata_status": "unknown",
        "provenance": "unknown",
    })
    assert saved["dietary"] == {"status": "unknown", "values": []}
    assert saved["allergens"] == {"status": "unknown", "values": []}


@pytest.mark.parametrize("change", [
    {"metadata_status": "invalid"},
    {"metadata_status": "synthetic", "provenance": "unknown"},
    {"metadata_status": "unknown", "provenance": "unknown", "spice_level": "fiery"},
    {"metadata_status": "unknown", "provenance": "unknown", "dietary": {"status": "unknown", "values": ["vegan"]}},
])
def test_metadata_validation_rejects_invalid_contract(connection, menu_item, change):
    payload = {
        "ingredients": [], "dietary": {"status": "unknown", "values": []},
        "allergens": {"status": "unknown", "values": []}, "taste_tags": [],
        "texture_tags": [], "spice_level": "unknown", "metadata_status": "unknown",
        "provenance": "unknown", **change,
    }
    with pytest.raises(ValidationError):
        save_menu_metadata(connection, menu_item["id"], payload)


def test_pairings_require_existing_distinct_canonical_ids(connection, menu_item):
    with pytest.raises(NotFoundError):
        save_pairing(connection, menu_item["id"], 999)
    with pytest.raises(ValidationError):
        save_pairing(connection, menu_item["id"], menu_item["id"])


def test_unicode_descriptions_are_stored_correctly(database_path):
    seed_menu(database_path)
    with get_connection(database_path) as connection:
        descriptions = {
            row["name"]: row["description"]
            for row in connection.execute("SELECT name, description FROM menu_items")
        }
    assert descriptions["Seared Scallops"] == "Cauliflower purée, brown butter, capers"
    assert descriptions["Vanilla Crème Brûlée"] == "Seasonal berry compote"

