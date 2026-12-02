from __future__ import annotations

from fastapi.testclient import TestClient

from dineflow.api import create_app
from dineflow.menu_service import add_menu_item, change_item_availability


def _client_with_menu(database_path, connection) -> TestClient:
    items = [
        ("Lemon Tart", "Raspberry dessert", "Desserts", 800),
        ("Vanilla Crème Brûlée", "Custard dessert", "Desserts", 900),
        ("Dark Chocolate Fondant", "Chocolate dessert", "Desserts", 950),
        ("Single-Origin Espresso", "Double espresso", "Beverages", 350),
        ("Sparkling Water", "750 ml bottle", "Beverages", 450),
        ("Sommelier Red", "Red wine", "Beverages", 1100),
    ]
    created = [add_menu_item(connection, name=name, description=description, category=category, price=price) for name, description, category, price in items]
    change_item_availability(connection, created[-1]["id"], False)
    return TestClient(create_app(database_path))


def test_query_menu_endpoint_named_category_budget_and_boundaries(database_path, connection):
    client = _client_with_menu(database_path, connection)
    named = client.get("/menu/query", params={"query": "lemon tart"})
    assert named.status_code == 200
    assert named.json() == [{
        "id": named.json()[0]["id"], "name": "Lemon Tart", "description": "Raspberry dessert",
        "category": "Desserts", "is_available": True, "price": "8.00",
        "price_display": "Rs. 8.00", "price_minor": 800,
    }]
    assert [item["name"] for item in client.get("/menu/query", params={"category": "Desserts"}).json()] == [
        "Dark Chocolate Fondant", "Lemon Tart", "Vanilla Crème Brûlée",
    ]
    strict = client.get("/menu/query", params={"category": "Desserts", "max_price": "9", "max_price_inclusive": "false"})
    inclusive = client.get("/menu/query", params={"category": "Desserts", "max_price": "9", "max_price_inclusive": "true"})
    assert [item["name"] for item in strict.json()] == ["Lemon Tart"]
    assert [item["name"] for item in inclusive.json()] == ["Lemon Tart", "Vanilla Crème Brûlée"]


def test_query_menu_endpoint_sorts_limits_availability_and_empty_results(database_path, connection):
    client = _client_with_menu(database_path, connection)
    cheapest = client.get("/menu/query", params={"category": "Beverages", "sort_by": "price_asc", "limit": 1})
    most_expensive = client.get("/menu/query", params={"category": "Beverages", "availability": "any", "sort_by": "price_desc", "limit": 1})
    unavailable = client.get("/menu/query", params={"availability": "unavailable"})
    assert cheapest.json()[0]["name"] == "Single-Origin Espresso"
    assert most_expensive.json()[0]["name"] == "Sommelier Red"
    assert [item["name"] for item in unavailable.json()] == ["Sommelier Red"]
    assert client.get("/menu/query", params={"query": "does not exist"}).json() == []


def test_query_menu_endpoint_rejects_invalid_filters(database_path, connection):
    client = _client_with_menu(database_path, connection)
    assert client.get("/menu/query", params={"max_price": "1.001"}).status_code == 400
    assert client.get("/menu/query", params={"min_price": "10", "max_price": "9"}).status_code == 400
    assert client.get("/menu/query", params={"category": "Pizza"}).status_code == 422
    assert client.get("/menu/query", params={"sort_by": "random"}).status_code == 422
    assert client.get("/menu/query", params={"limit": 0}).status_code == 400
    assert client.get("/menu/query", params={"limit": 51}).status_code == 400


def test_query_menu_endpoint_does_not_invoke_the_chat_assistant(database_path, connection):
    class UnexpectedAssistant:
        def ask(self, *_args, **_kwargs):
            raise AssertionError("The read-only menu query endpoint must not invoke an LLM.")

    add_menu_item(connection, name="No LLM Tart", description="Read-only test", category="Desserts", price=800)
    client = TestClient(create_app(database_path, assistant=UnexpectedAssistant()))
    assert client.get("/menu/query", params={"query": "No LLM Tart"}).status_code == 200
