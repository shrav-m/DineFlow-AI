"""SQLite connection and schema helpers."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS menu_items (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    price INTEGER NOT NULL CHECK (price >= 0),
    is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1))
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    table_number TEXT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('waiter', 'qr', 'phone')),
    status TEXT NOT NULL CHECK (status IN (
        'pending', 'accepted', 'preparing', 'ready', 'completed', 'cancelled', 'rejected'
    )),
    total_amount INTEGER NOT NULL CHECK (total_amount >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    menu_item_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
    FOREIGN KEY (menu_item_id) REFERENCES menu_items(id)
);

CREATE TABLE IF NOT EXISTS restaurant_tables (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0),
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE CHECK (length(trim(reference)) > 0),
    table_id INTEGER NOT NULL,
    guest_name TEXT NOT NULL CHECK (length(trim(guest_name)) > 0),
    guest_contact TEXT NOT NULL CHECK (length(trim(guest_contact)) > 0),
    party_size INTEGER NOT NULL CHECK (party_size BETWEEN 1 AND 8),
    start_at TEXT NOT NULL CHECK (length(trim(start_at)) > 0),
    end_at TEXT NOT NULL CHECK (length(trim(end_at)) > 0),
    status TEXT NOT NULL CHECK (status IN (
        'confirmed', 'seated', 'completed', 'cancelled', 'no_show'
    )),
    confirmation_key TEXT NOT NULL UNIQUE CHECK (length(trim(confirmation_key)) > 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (end_at > start_at),
    FOREIGN KEY (table_id) REFERENCES restaurant_tables(id)
);

CREATE TABLE IF NOT EXISTS menu_item_metadata (
    menu_item_id INTEGER PRIMARY KEY,
    ingredients_json TEXT NOT NULL DEFAULT '[]',
    dietary_json TEXT NOT NULL DEFAULT '{"status":"unknown","values":[]}',
    allergens_json TEXT NOT NULL DEFAULT '{"status":"unknown","values":[]}',
    taste_tags_json TEXT NOT NULL DEFAULT '[]',
    texture_tags_json TEXT NOT NULL DEFAULT '[]',
    spice_level TEXT NOT NULL DEFAULT 'unknown' CHECK (spice_level IN ('unknown', 'mild', 'medium', 'hot')),
    metadata_status TEXT NOT NULL DEFAULT 'unknown' CHECK (metadata_status IN ('verified', 'synthetic', 'unknown')),
    provenance TEXT NOT NULL DEFAULT 'unknown' CHECK (provenance IN ('restaurant_verified', 'synthetic_demo', 'unknown')),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (menu_item_id) REFERENCES menu_items(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS menu_item_pairings (
    menu_item_id INTEGER NOT NULL,
    paired_menu_item_id INTEGER NOT NULL,
    relation TEXT NOT NULL CHECK (length(trim(relation)) > 0),
    metadata_status TEXT NOT NULL DEFAULT 'unknown' CHECK (metadata_status IN ('verified', 'synthetic', 'unknown')),
    provenance TEXT NOT NULL DEFAULT 'unknown' CHECK (provenance IN ('restaurant_verified', 'synthetic_demo', 'unknown')),
    PRIMARY KEY (menu_item_id, paired_menu_item_id),
    CHECK (menu_item_id <> paired_menu_item_id),
    FOREIGN KEY (menu_item_id) REFERENCES menu_items(id) ON DELETE CASCADE,
    FOREIGN KEY (paired_menu_item_id) REFERENCES menu_items(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS reservations_table_time_idx
    ON reservations (table_id, start_at, end_at, status);
CREATE INDEX IF NOT EXISTS reservations_reference_idx ON reservations (reference);
"""


INITIAL_RESTAURANT_TABLES = (
    ("T1", 2), ("T2", 2), ("T3", 2),
    ("T4", 4), ("T5", 4), ("T6", 4),
    ("T7", 6), ("T8", 8),
)


def get_connection(database_path: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection with rows as mappings and foreign keys enabled."""
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(database_path: str | Path) -> None:
    """Create the idempotent schema and seed missing restaurant table inventory."""
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(get_connection(database_path)) as connection:
        connection.executescript(SCHEMA)
        with connection:
            connection.executemany(
                """INSERT INTO restaurant_tables (name, capacity)
                VALUES (?, ?) ON CONFLICT(name) DO NOTHING""",
                INITIAL_RESTAURANT_TABLES,
            )
