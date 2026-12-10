"""Focused deterministic tests for the reservation service."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from dineflow.db import get_connection
from dineflow.errors import NotFoundError, ValidationError
from dineflow.reservation_service import (
    cancel_guest_reservation,
    create_reservation,
    find_available_slots,
    lookup_guest_reservation,
    modify_guest_reservation,
    update_reservation_status,
)


ZONE = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 1, 10, 0, tzinfo=ZONE)


def booking_time(day_offset: int = 1, hour: int = 11, minute: int = 0) -> datetime:
    return datetime(2026, 12, 1, hour, minute, tzinfo=ZONE) + timedelta(days=day_offset)


def create(
    connection: sqlite3.Connection, *, key: str = "key-1", party_size: int = 2,
    start_at: datetime | None = None, guest_name: str = "Ada Guest",
    guest_contact: str = "Ada@Example.Test",
) -> dict:
    return create_reservation(
        connection,
        guest_name=guest_name,
        guest_contact=guest_contact,
        start_at=start_at or booking_time(),
        party_size=party_size,
        confirmation_key=key,
        now=NOW,
    )


def deactivate_all_except(connection: sqlite3.Connection, table_name: str) -> None:
    connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = ? THEN 1 ELSE 0 END", (table_name,))
    connection.commit()


def test_creates_a_confirmed_reservation_with_normalized_utc_time_and_smallest_table(connection):
    reservation = create(connection)

    assert reservation["status"] == "confirmed"
    assert reservation["table_name"] == "T1"
    assert reservation["table_capacity"] == 2
    assert reservation["guest_contact"] == "ada@example.test"
    assert reservation["start_at"] == "2026-12-02T11:00:00+05:30"
    assert reservation["end_at"] == "2026-12-02T12:30:00+05:30"
    stored = connection.execute("SELECT start_at, end_at FROM reservations").fetchone()
    assert tuple(stored) == ("2026-12-02T05:30:00Z", "2026-12-02T07:00:00Z")
    assert len(reservation["reference"]) >= 20


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"guest_name": "   "}, "Guest name"),
        ({"guest_contact": "x"}, "Guest contact"),
        ({"party_size": True}, "Party size"),
        ({"start_at": "not-a-time"}, "ISO 8601"),
        ({"start_at": "2026-12-02T11:00:00"}, "UTC offset"),
        ({"start_at": booking_time(hour=10)}, "11:00"),
        ({"start_at": booking_time(hour=20, minute=45)}, "30-minute"),
        ({"start_at": booking_time(hour=21)}, "finish by"),
        ({"start_at": booking_time(day_offset=31)}, "30 days"),
        ({"start_at": datetime(2026, 12, 1, 9, 30, tzinfo=ZONE)}, "future"),
    ],
)
def test_creation_rejects_invalid_booking_information(connection, changes, message):
    with pytest.raises(ValidationError, match=message):
        create(connection, **changes)
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0


@pytest.mark.parametrize("party_size", [0, 9, 1.5, "2"])
def test_creation_rejects_party_sizes_outside_the_allowed_integer_range(connection, party_size):
    with pytest.raises(ValidationError, match="Party size"):
        create(connection, party_size=party_size)  # type: ignore[arg-type]


def test_availability_uses_active_database_inventory_and_excludes_past_today_slots(connection):
    connection.execute("UPDATE restaurant_tables SET is_active = 0 WHERE name = 'T1'")
    connection.commit()
    slots = find_available_slots(connection, "2026-12-02", 2, now=NOW)
    today_slots = find_available_slots(connection, "2026-12-01", 2, now=NOW)

    assert len(slots) == 20
    assert slots[0]["table_name"] == "T2"
    assert slots[0]["start_at"] == "2026-12-02T11:00:00+05:30"
    assert len(today_slots) == 20
    assert all(slot["start_at"].endswith("+05:30") for slot in today_slots)
    assert today_slots[0]["start_at"] == "2026-12-01T11:00:00+05:30"


def test_smallest_suitable_and_deterministic_tie_breaking_are_used(connection):
    assert create(connection, party_size=3)["table_name"] == "T4"
    assert create(connection, key="key-2", party_size=3, start_at=booking_time(hour=13)) ["table_name"] == "T4"
    assert create(connection, key="key-3", party_size=5, start_at=booking_time(hour=15))["table_name"] == "T7"
    assert create(connection, key="key-4", party_size=7, start_at=booking_time(hour=17))["table_name"] == "T8"


def test_overlaps_are_rejected_but_adjacent_reservations_are_allowed(connection):
    deactivate_all_except(connection, "T1")
    first = create(connection)
    with pytest.raises(ValidationError, match="No suitable table"):
        create(connection, key="same-time")
    with pytest.raises(ValidationError, match="No suitable table"):
        create(connection, key="overlap", start_at=booking_time(hour=11, minute=30))
    adjacent = create(connection, key="adjacent", start_at=booking_time(hour=12, minute=30))

    assert first["table_name"] == adjacent["table_name"] == "T1"


def test_fully_booked_slots_return_no_availability(connection):
    deactivate_all_except(connection, "T1")
    create(connection)
    slots = find_available_slots(connection, "2026-12-02", 2, now=NOW)
    starts = {slot["start_at"] for slot in slots}

    assert "2026-12-02T11:00:00+05:30" not in starts
    assert "2026-12-02T11:30:00+05:30" not in starts
    assert "2026-12-02T12:30:00+05:30" in starts


def test_cancellation_no_show_and_completed_reservations_release_availability(connection):
    deactivate_all_except(connection, "T1")
    cancelled = create(connection, key="cancelled")
    cancel_guest_reservation(connection, cancelled["reference"], "Ada@Example.Test", now=NOW)
    assert create(connection, key="after-cancel")["table_name"] == "T1"

    no_show = create(connection, key="no-show", start_at=booking_time(hour=13))
    update_reservation_status(connection, no_show["reference"], "no_show", now=NOW)
    assert create(connection, key="after-no-show", start_at=booking_time(hour=13))["table_name"] == "T1"

    completed = create(connection, key="completed", start_at=booking_time(hour=15))
    update_reservation_status(connection, completed["reference"], "seated", now=NOW)
    with pytest.raises(ValidationError, match="No suitable table"):
        create(connection, key="while-seated", start_at=booking_time(hour=15))
    update_reservation_status(connection, completed["reference"], "completed", now=NOW)
    assert create(connection, key="after-completed", start_at=booking_time(hour=15))["table_name"] == "T1"


def test_guest_lookup_authorizes_with_documented_contact_normalization(connection):
    reservation = create(connection)
    found = lookup_guest_reservation(connection, reservation["reference"], "  ADA@example.TEST  ")

    assert found["reference"] == reservation["reference"]
    with pytest.raises(NotFoundError, match="not found"):
        lookup_guest_reservation(connection, reservation["reference"], "+91 99999 99999")


def test_successful_modification_revalidates_and_can_reassign_table(connection):
    reservation = create(connection, party_size=2)
    modified = modify_guest_reservation(
        connection, reservation["reference"], "ada@example.test",
        start_at=booking_time(hour=14), party_size=4, now=NOW,
    )

    assert modified["table_name"] == "T4"
    assert modified["party_size"] == 4
    assert modified["start_at"] == "2026-12-02T14:00:00+05:30"


def test_failed_modification_rolls_back_the_original_reservation(connection):
    deactivate_all_except(connection, "T1")
    original = create(connection)
    create(connection, key="blocker", start_at=booking_time(hour=14))

    with pytest.raises(ValidationError, match="No suitable table"):
        modify_guest_reservation(
            connection, original["reference"], "ada@example.test", start_at=booking_time(hour=14), now=NOW,
        )

    unchanged = lookup_guest_reservation(connection, original["reference"], "ada@example.test")
    assert unchanged["start_at"] == original["start_at"]
    assert unchanged["table_name"] == "T1"


def test_modification_rejects_a_stale_snapshot_without_changing_the_original(connection):
    reservation = create(connection)
    snapshot = {"status": "confirmed", "start_at": "2026-12-02T11:00:00Z", "party_size": 2}
    with pytest.raises(ValidationError, match="changed since"):
        modify_guest_reservation(connection, reservation["reference"], "ada@example.test", party_size=3, expected_snapshot=snapshot, now=NOW)
    assert lookup_guest_reservation(connection, reservation["reference"], "ada@example.test")["party_size"] == 2


def test_cancellation_rejects_a_stale_snapshot_without_changing_the_original(connection):
    reservation = create(connection)
    snapshot = {"id": reservation["id"], "status": "seated", "party_size": 2}
    with pytest.raises(ValidationError, match="changed since"):
        cancel_guest_reservation(connection, reservation["reference"], "ada@example.test", expected_snapshot=snapshot, now=NOW)
    assert lookup_guest_reservation(connection, reservation["reference"], "ada@example.test")["status"] == "confirmed"


def test_unauthorized_modification_and_cancellation_do_not_change_reservation(connection):
    reservation = create(connection)
    with pytest.raises(NotFoundError):
        modify_guest_reservation(connection, reservation["reference"], "other@example.test", party_size=3, now=NOW)
    with pytest.raises(NotFoundError):
        cancel_guest_reservation(connection, reservation["reference"], "other@example.test", now=NOW)
    assert lookup_guest_reservation(connection, reservation["reference"], "ada@example.test")["status"] == "confirmed"


def test_lifecycle_transitions_and_cancellation_boundary_are_enforced(connection):
    reservation = create(connection)
    seated = update_reservation_status(connection, reservation["reference"], "seated", now=NOW)
    assert seated["status"] == "seated"
    assert update_reservation_status(connection, reservation["reference"], "completed", now=NOW)["status"] == "completed"
    with pytest.raises(ValidationError, match="Cannot change"):
        update_reservation_status(connection, reservation["reference"], "cancelled", now=NOW)

    cancellable = create(connection, key="cancel-at-start", start_at=booking_time(hour=12))
    with pytest.raises(ValidationError, match="before they start"):
        cancel_guest_reservation(
            connection, cancellable["reference"], "ada@example.test", now=booking_time(hour=12),
        )


def test_confirmation_key_replay_is_idempotent_but_conflicting_reuse_is_rejected(connection):
    first = create(connection, key="replay-key")
    replay = create(connection, key="replay-key", guest_contact="ada@example.test")

    assert replay["reference"] == first["reference"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    with pytest.raises(ValidationError, match="already been used"):
        create(connection, key="replay-key", party_size=3)
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1


def test_create_rolls_back_when_database_insert_fails(connection):
    connection.execute(
        """CREATE TRIGGER reject_reservation BEFORE INSERT ON reservations
           BEGIN SELECT RAISE(ABORT, 'forced test failure'); END;"""
    )
    with pytest.raises(ValidationError, match="could not be saved"):
        create(connection)
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0


def test_configured_timezone_is_used_for_validation_and_response(connection):
    new_york = ZoneInfo("America/New_York")
    now = datetime(2026, 6, 1, 9, 0, tzinfo=new_york)
    start = datetime(2026, 6, 2, 11, 0, tzinfo=new_york)
    reservation = create_reservation(
        connection, guest_name="Zone Guest", guest_contact="zone@example.test", start_at=start,
        party_size=2, confirmation_key="zone-key", now=now, time_zone=new_york,
    )

    assert reservation["start_at"] == "2026-06-02T11:00:00-04:00"
    assert connection.execute("SELECT start_at FROM reservations").fetchone()[0] == "2026-06-02T15:00:00Z"


def test_concurrent_requests_for_one_remaining_table_create_at_most_one_reservation(database_path):
    with get_connection(database_path) as setup:
        deactivate_all_except(setup, "T1")

    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    outcome_lock = threading.Lock()

    def attempt(key: str) -> None:
        connection = get_connection(database_path)
        try:
            barrier.wait()
            create(connection, key=key)
            result = "created"
        except ValidationError:
            result = "unavailable"
        finally:
            connection.close()
        with outcome_lock:
            outcomes.append(result)

    first = threading.Thread(target=attempt, args=("concurrent-1",))
    second = threading.Thread(target=attempt, args=("concurrent-2",))
    first.start()
    second.start()
    first.join()
    second.join()

    with get_connection(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    assert sorted(outcomes) == ["created", "unavailable"]
