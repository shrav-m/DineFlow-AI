from __future__ import annotations

from fastapi.testclient import TestClient

from dineflow.api import create_app


def test_health_and_menu_endpoints(database_path):
    client = TestClient(create_app(database_path))
    assert client.get("/health").json() == {"status": "ok"}
    created = client.post("/menu", json={
        "name": "API Tart", "description": "Lemon", "category": "Desserts", "price": 800,
    })
    assert created.status_code == 201
    item = created.json()
    assert client.get("/menu").json()[0]["id"] == item["id"]
    patched = client.patch(f"/menu/{item['id']}", json={"is_available": False})
    assert patched.status_code == 200
    assert patched.json()["is_available"] is False
    assert client.get("/menu/999").status_code == 404


def test_static_menu_query_route_precedes_and_dispatches_separately_from_item_route(database_path):
    app = create_app(database_path)
    client = TestClient(app)
    item = client.post("/menu", json={
        "name": "Route Tart", "description": "Route test", "category": "Desserts", "price": 800,
    }).json()
    menu_paths = [route.path for route in app.routes if route.path in {"/menu/query", "/menu/{item_id}"}]
    assert menu_paths.index("/menu/query") < menu_paths.index("/menu/{item_id}")
    query_response = client.get("/menu/query", params={"query": "Route Tart"})
    item_response = client.get(f"/menu/{item['id']}")
    assert query_response.status_code == 200
    assert query_response.json()[0]["id"] == item["id"]
    assert item_response.status_code == 200
    assert item_response.json()["id"] == item["id"]


def test_order_endpoints_validate_confirmation_and_status(database_path):
    client = TestClient(create_app(database_path))
    item = client.post("/menu", json={
        "name": "API Soup", "description": "Soup", "category": "Starters", "price": 650,
    }).json()
    payload = {"channel": "qr", "table_number": "5", "items": [{"menu_item_id": item["id"], "quantity": 2}]}
    assert client.post("/orders", json=payload).status_code == 400
    payload["confirmed"] = True
    order_response = client.post("/orders", json=payload)
    assert order_response.status_code == 201
    order = order_response.json()
    assert order["total_amount"] == 1300
    assert client.get(f"/orders/{order['id']}").status_code == 200
    assert len(client.get("/orders").json()) == 1
    assert client.patch(f"/orders/{order['id']}/status", json={"status": "accepted"}).status_code == 200
    assert client.patch(f"/orders/{order['id']}/status", json={"status": "completed"}).status_code == 400


def test_api_rejects_invalid_order_input(database_path):
    client = TestClient(create_app(database_path))
    response = client.post("/orders", json={
        "channel": "phone", "table_number": None, "confirmed": True,
        "items": [{"menu_item_id": 999, "quantity": 0}],
    })
    assert response.status_code == 400
