from __future__ import annotations

import sqlite3

import pytest

from dineflow.db import get_connection, initialize_database
from dineflow.menu_service import add_menu_item


@pytest.fixture
def database_path(tmp_path):
    path = tmp_path / "dineflow.sqlite3"
    initialize_database(path)
    return path


@pytest.fixture
def connection(database_path):
    db = get_connection(database_path)
    yield db
    db.close()


@pytest.fixture
def menu_item(connection):
    return add_menu_item(
        connection,
        name="Test Risotto",
        description="A deterministic test dish",
        category="Main Courses",
        price=2100,
    )
