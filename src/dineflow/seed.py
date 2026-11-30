"""Idempotent sample menu seeding command."""

from __future__ import annotations

import os
from pathlib import Path

from dineflow.db import get_connection, initialize_database


SAMPLE_MENU = [
    ("Seared Scallops", "Cauliflower purée, brown butter, capers", "Starters", 1450),
    ("Truffle Mushroom Tart", "Wild mushrooms, goat cheese, herb salad", "Starters", 1250),
    ("Beetroot Carpaccio", "Whipped feta, pistachio, citrus", "Starters", 1050),
    ("Lobster Bisque", "Brandy cream and chive oil", "Starters", 1350),
    ("Herb-Crusted Lamb", "Potato fondant, seasonal greens, jus", "Main Courses", 2850),
    ("Pan-Roasted Sea Bass", "Fennel, saffron potatoes, shellfish sauce", "Main Courses", 2650),
    ("Wild Mushroom Risotto", "Aged parmesan and truffle", "Main Courses", 2100),
    ("Filet Mignon", "Pommes purée, asparagus, red wine reduction", "Main Courses", 3250),
    ("Duck Confit", "Beluga lentils, cherry glaze, baby carrots", "Main Courses", 2550),
    ("Dark Chocolate Fondant", "Vanilla bean ice cream", "Desserts", 950),
    ("Vanilla Crème Brûlée", "Seasonal berry compote", "Desserts", 850),
    ("Lemon Tart", "Italian meringue and raspberry coulis", "Desserts", 800),
    ("Sparkling Water", "750 ml bottle", "Beverages", 450),
    ("Sommelier's Red Selection", "Glass of featured red wine", "Beverages", 1100),
    ("Single-Origin Espresso", "Freshly pulled double espresso", "Beverages", 350),
]


def seed_menu(database_path: str | Path) -> None:
    initialize_database(database_path)
    with get_connection(database_path) as connection:
        connection.executemany(
            """INSERT INTO menu_items (name, description, category, price, is_available)
            VALUES (?, ?, ?, ?, 1) ON CONFLICT(name) DO NOTHING""", SAMPLE_MENU,
        )


if __name__ == "__main__":
    seed_menu(os.getenv("DINEFLOW_DATABASE_PATH", "data/dineflow.sqlite3"))
