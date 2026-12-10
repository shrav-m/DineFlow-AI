"""Focused FastAPI coverage for deterministic reservation endpoints."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from dineflow.api import create_app
from dineflow.db import get_connection


ZONE = ZoneInfo("Asia/Kolkata")


def _start(days: int = 1, hour: int = 11, minute: int = 0) -> str:
    day = datetime.now(ZONE).date() + timedelta(days=days)
    return datetime.combine(day, time(hour, minute), tzinfo=ZONE).isoformat()


def _payload(key: str = "reservation-key", **changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "guest_name": "Ada Guest",
        "guest_contact": "Ada@Example.Test",
        "start_at": _start(),
        "party_size": 2,
        "confirmation_key": key,
        "confirmed": True,
    }
    payload.update(changes)
    return payload


def _client(database_path) -> TestClient:
    return TestClient(create_app(database_path))


def _create(client: TestClient, key: str = "reservation-key", **changes: object) -> dict:
    response = client.post("/reservations", json=_payload(key, **changes))
    assert response.status_code == 201, response.text
    return response.json()


def test_availability_response_and_openapi_contract(database_path):
    client = _client(database_path)
    response = client.get("/reservations/availability", params={"date": _start()[:10], "party_size": 2})
    schema = client.get("/openapi.json").json()

    assert response.status_code == 200
    assert response.json()["slots"]
    assert {"start_at", "end_at", "table_name", "table_capacity"} == set(response.json()["slots"][0])
    assert "/reservations" in schema["paths"]
    assert "/admin/reservations" in schema["paths"]
    assert schema["paths"]["/reservations"]["post"]["tags"] == ["reservations"]


def test_configuration_exposes_the_backend_restaurant_timezone(database_path, monkeypatch):
    monkeypatch.setenv("DINEFLOW_RESTAURANT_TIME_ZONE", "America/New_York")

    response = _client(database_path).get("/reservations/configuration")

    assert response.status_code == 200
    assert response.json() == {"time_zone": "America/New_York"}


def test_creation_is_explicit_idempotent_and_guest_safe(database_path):
    client = _client(database_path)
    first = _create(client)
    replay = client.post("/reservations", json=_payload())
    missing_confirmation = client.post("/reservations", json=_payload("unconfirmed", confirmed=False))

    assert replay.status_code == 200
    assert replay.json()["reference"] == first["reference"]
    assert missing_confirmation.status_code == 400
    assert missing_confirmation.json() == {"detail": "Explicit confirmation is required before submitting a reservation."}
    assert {"guest_contact", "confirmation_key", "id", "table_id", "_idempotent_replay"}.isdisjoint(first)
    assert first["guest_name"] == "Ada Guest"


def test_invalid_payloads_and_unavailable_slots_have_consistent_safe_errors(database_path):
    client = _client(database_path)
    invalid = client.post("/reservations", json=_payload("bad-time", start_at="not-a-time"))

    with get_connection(database_path) as connection:
        connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = 'T1' THEN 1 ELSE 0 END")
        connection.commit()
    _create(client, "first")
    unavailable = client.post("/reservations", json=_payload("second"))

    assert invalid.status_code == 400
    assert invalid.json() == {"detail": "Reservation time must be a valid ISO 8601 timestamp."}
    assert unavailable.status_code == 409
    assert unavailable.json() == {"detail": "No suitable table is available for that time."}
    assert client.post("/reservations", json={"guest_name": "Ada"}).status_code == 422


def test_conflicting_confirmation_key_reuse_is_a_conflict(database_path):
    client = _client(database_path)
    _create(client, "same-key")
    response = client.post("/reservations", json=_payload("same-key", party_size=3))

    assert response.status_code == 409
    assert response.json() == {"detail": "Confirmation key has already been used for a different reservation."}


def test_guest_lookup_authorization_and_privacy_are_preserved(database_path):
    client = _client(database_path)
    reservation = _create(client)
    authorized = client.post("/reservations/lookup", json={
        "reference": reservation["reference"], "guest_contact": "  ada@example.test ",
    })
    wrong_contact = client.post("/reservations/lookup", json={
        "reference": reservation["reference"], "guest_contact": "other@example.test",
    })
    unknown = client.post("/reservations/lookup", json={
        "reference": "unknown-reference", "guest_contact": "other@example.test",
    })

    assert authorized.status_code == 200
    assert authorized.json()["reference"] == reservation["reference"]
    assert "guest_contact" not in authorized.json()
    assert wrong_contact.status_code == unknown.status_code == 404
    assert wrong_contact.json() == unknown.json() == {"detail": "Reservation was not found."}


def test_guest_modification_succeeds_and_failed_modification_preserves_original(database_path):
    client = _client(database_path)
    reservation = _create(client)
    modified = client.patch(f"/reservations/lookup/{reservation['reference']}", json={
        "guest_contact": "ada@example.test", "party_size": 4,
    })

    assert modified.status_code == 200
    assert modified.json()["table_name"] == "T4"

    with get_connection(database_path) as connection:
        connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = 'T1' THEN 1 ELSE 0 END")
        connection.commit()
    original = _create(client, "original", start_at=_start(hour=14))
    _create(client, "blocker", start_at=_start(hour=17))
    failed = client.patch(f"/reservations/lookup/{original['reference']}", json={
        "guest_contact": "ada@example.test", "start_at": _start(hour=17),
    })
    lookup = client.post("/reservations/lookup", json={
        "reference": original["reference"], "guest_contact": "ada@example.test",
    })

    assert failed.status_code == 409
    assert lookup.json()["start_at"] == original["start_at"]
    assert client.patch(f"/reservations/lookup/{original['reference']}", json={
        "guest_contact": "other@example.test", "party_size": 2,
    }).status_code == 404


def test_guest_cancellation_authorization_and_start_boundary(database_path):
    client = _client(database_path)
    reservation = _create(client)
    unauthorized = client.post(f"/reservations/lookup/{reservation['reference']}/cancel", json={
        "guest_contact": "other@example.test",
    })
    cancelled = client.post(f"/reservations/lookup/{reservation['reference']}/cancel", json={
        "guest_contact": "ada@example.test",
    })
    duplicate = client.post(f"/reservations/lookup/{reservation['reference']}/cancel", json={
        "guest_contact": "ada@example.test",
    })

    assert unauthorized.status_code == 404
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert duplicate.status_code == 409

    started = _create(client, "already-started")
    with get_connection(database_path) as connection:
        connection.execute(
            "UPDATE reservations SET start_at = '2000-01-01T00:00:00Z' WHERE reference = ?",
            (started["reference"],),
        )
        connection.commit()
    after_start = client.post(f"/reservations/lookup/{started['reference']}/cancel", json={
        "guest_contact": "ada@example.test",
    })
    assert after_start.status_code == 409


def test_complete_guest_api_journey_replays_then_releases_cancelled_availability(database_path):
    client = _client(database_path)
    available = client.get("/reservations/availability", params={"date": _start()[:10], "party_size": 2})
    assert available.status_code == 200
    slots = available.json()["slots"]
    requested = slots[0]
    replacement = next(slot for slot in reversed(slots) if slot["start_at"] != requested["start_at"])
    payload = _payload("journey-key", start_at=requested["start_at"])

    created = client.post("/reservations", json=payload)
    replay = client.post("/reservations", json=payload)
    assert created.status_code == 201
    assert replay.status_code == 200
    assert replay.json()["reference"] == created.json()["reference"]

    reference = created.json()["reference"]
    retrieved = client.post("/reservations/lookup", json={"reference": reference, "guest_contact": "ada@example.test"})
    changed = client.patch(f"/reservations/lookup/{reference}", json={
        "guest_contact": "ada@example.test", "start_at": replacement["start_at"], "party_size": 2,
    })
    cancelled = client.post(f"/reservations/lookup/{reference}/cancel", json={"guest_contact": "ada@example.test"})
    after_cancel = client.get("/reservations/availability", params={
        "date": replacement["start_at"][:10], "party_size": 2,
    })

    assert retrieved.status_code == 200
    assert changed.status_code == 200
    assert changed.json()["start_at"] == replacement["start_at"]
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert replacement["start_at"] in {slot["start_at"] for slot in after_cancel.json()["slots"]}


def test_admin_listing_filters_inventory_and_lifecycle_updates(database_path):
    client = _client(database_path)
    first = _create(client, "first", start_at=_start(hour=11))
    second = _create(client, "second", start_at=_start(hour=14))
    seated = client.patch(f"/admin/reservations/{first['reference']}/status", json={"status": "seated"})
    invalid = client.patch(f"/admin/reservations/{first['reference']}/status", json={"status": "cancelled"})
    all_reservations = client.get("/admin/reservations")
    by_date = client.get("/admin/reservations", params={"date": _start()[:10]})
    by_status = client.get("/admin/reservations", params={"status": "seated"})
    tables = client.get("/admin/restaurant-tables")

    assert seated.status_code == 200
    assert seated.json()["guest_contact"] == "ada@example.test"
    assert invalid.status_code == 409
    assert len(all_reservations.json()) == 2
    assert len(by_date.json()) == 2
    assert [reservation["reference"] for reservation in by_status.json()] == [first["reference"]]
    assert tables.status_code == 200
    assert len(tables.json()) == 8
    assert tables.json()[0] == {"id": 1, "name": "T1", "capacity": 2, "is_active": True}
    assert second["reference"] in {reservation["reference"] for reservation in all_reservations.json()}


def test_existing_menu_and_order_endpoints_remain_available(database_path):
    client = _client(database_path)
    item = client.post("/menu", json={
        "name": "Reservation API Soup", "description": "Unrelated menu test",
        "category": "Starters", "price": 600,
    })
    order = client.post("/orders", json={
        "channel": "phone", "table_number": None, "confirmed": True,
        "items": [{"menu_item_id": item.json()["id"], "quantity": 1}],
    })

    assert item.status_code == 201
    assert order.status_code == 201
