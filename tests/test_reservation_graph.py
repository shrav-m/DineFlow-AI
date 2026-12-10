"""Read-only LangGraph reservation workflow coverage with deterministic fakes."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from langgraph.checkpoint.memory import InMemorySaver
from fastapi.testclient import TestClient

from dineflow.api import create_app
from dineflow.graph_service import RestaurantGraphAssistant
from dineflow.reservation_service import cancel_guest_reservation, create_reservation, find_available_slots, modify_guest_reservation


NOW = datetime(2026, 12, 1, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


class NoModel:
    """For these phrases deterministic parsing is sufficient; no LLM is consulted."""

    def with_structured_output(self, _schema: type) -> Any:
        raise AssertionError("Structured model should not be needed for this deterministic test")


def make_graph(database_path) -> RestaurantGraphAssistant:
    return RestaurantGraphAssistant(
        database_path,
        model_factory=lambda **_: NoModel(),
        checkpointer=InMemorySaver(),
        now_provider=lambda: NOW,
    )


def make_persistent_graph(database_path, checkpoint_path) -> RestaurantGraphAssistant:
    return RestaurantGraphAssistant(
        database_path,
        model_factory=lambda **_: NoModel(),
        checkpoint_path=checkpoint_path,
        now_provider=lambda: NOW,
    )


def test_availability_request_uses_service_and_never_creates_a_reservation(database_path, connection):
    result = make_graph(database_path).invoke("Check table availability tomorrow at 19:00 for 4 guests")

    assert result["intent"] == "reservation_request"
    assert result["reservation_operation"] == "availability"
    assert result["reservation_request"] == {"date": "2026-12-02", "party_size": 4, "time_preference": "19:00"}
    assert result["reservation_slots"]
    assert "is available" in result["response"]
    assert result["execution_path"][-5:] == [
        "reservation_workflow", "classify_reservation_operation", "extract_reservation_details",
        "validate_reservation_details", "check_reservation_availability",
    ]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0


def test_missing_and_ambiguous_details_prompt_targeted_clarification(database_path):
    graph = make_graph(database_path)
    missing_date = graph.invoke("I want to reserve for 2 guests", thread_id="missing-date")
    missing_party = graph.invoke("I want to reserve tomorrow", thread_id="missing-party")
    ambiguous = graph.invoke("Reserve Friday evening for 2 guests", thread_id="ambiguous")

    assert "reservation date" in missing_date["response"]
    assert "how many guests" in missing_party["response"]
    assert "specific date" in ambiguous["response"]
    assert "specific time" in ambiguous["response"]


def test_invalid_date_and_party_size_are_rejected_before_availability_lookup(database_path):
    result = make_graph(database_path).invoke("Reserve 2026-12-99 for 9 guests")

    assert "specific date" in result["response"]
    assert "between 1 and 8" in result["response"]
    assert result["reservation_slots"] == []


def test_follow_up_retains_collected_fields_in_its_checkpoint_thread(database_path):
    graph = make_graph(database_path)
    first = graph.invoke("Check availability for 3 guests", thread_id="follow-up")
    second = graph.invoke("tomorrow at 18:30", thread_id="follow-up")

    assert "reservation date" in first["response"]
    assert second["reservation_request"] == {"party_size": 3, "date": "2026-12-02", "time_preference": "18:30"}
    assert "is available" in second["response"]
    assert graph.get_state("follow-up")["reservation_request"]["party_size"] == 3


def test_sqlite_checkpoint_recovers_a_read_only_reservation_clarification(database_path, connection, tmp_path):
    checkpoint_path = tmp_path / "reservation-checkpoints.db"
    first = make_persistent_graph(database_path, checkpoint_path)
    first.invoke("Check availability for 3 guests", thread_id="recovered")
    first.close()

    restored = make_persistent_graph(database_path, checkpoint_path)
    result = restored.invoke("tomorrow", thread_id="recovered")
    assert result["reservation_request"] == {"party_size": 3, "date": "2026-12-02"}
    assert result["reservation_slots"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0
    restored.close()

# End of reservation graph tests.

def test_unavailable_time_offers_only_service_returned_alternatives(database_path, connection):
    connection.execute("UPDATE restaurant_tables SET is_active = 0 WHERE name != 'T1'")
    connection.commit()
    # The single two-seat table cannot serve four guests, so no response can invent a time.
    none = make_graph(database_path).invoke("Check availability tomorrow at 19:00 for 4 guests")
    assert none["reservation_slots"] == []
    assert "no available tables" in none["response"]

    connection.execute("UPDATE restaurant_tables SET is_active = 1")
    connection.commit()
    alternatives = make_graph(database_path).invoke("Check availability tomorrow at 10:00 for 2 guests")
    offered = alternatives["response"].split(": ", 1)[1].split(". These", 1)[0].split(", ")
    actual = {slot["start_at"][11:16] for slot in alternatives["reservation_slots"]}
    assert "genuine alternatives" in alternatives["response"]
    assert set(offered) <= actual


def test_fully_booked_date_reports_no_slots_without_a_write(database_path, connection):
    for index, hour in enumerate((11, 12, 14, 15, 17, 18, 20)):
        minute = 30 if hour in {12, 15, 18} else 0
        create_reservation(
            connection,
            guest_name=f"Guest {index}", guest_contact=f"guest{index}@example.test",
            start_at=datetime(2026, 12, 2, hour, minute, tzinfo=ZoneInfo("Asia/Kolkata")),
            party_size=8, confirmation_key=f"fully-booked-{index}", now=NOW,
        )
    count_before = connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0]

    result = make_graph(database_path).invoke("Check availability tomorrow for 8 guests")

    assert result["reservation_slots"] == []
    assert "no available tables" in result["response"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == count_before


def test_threads_are_isolated_and_ordering_switch_clears_reservation_draft(database_path):
    graph = make_graph(database_path)
    graph.invoke("Check availability tomorrow for 2 guests", thread_id="first")
    second = graph.invoke("Check availability tomorrow for 5 guests", thread_id="second")
    switched = graph.invoke("Order one Test Risotto", thread_id="first", ordering_channel="phone")

    assert second["reservation_request"]["party_size"] == 5
    assert graph.get_state("second")["reservation_request"]["party_size"] == 5
    assert switched["intent"] == "order_request"
    assert switched["reservation_request"] == {}


def test_cancellation_request_collects_authorization_without_a_write(database_path, connection):
    result = make_graph(database_path).invoke("Please cancel my reservation")

    assert result["reservation_operation"] == "cancel"
    assert "reservation reference" in result["response"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0


def test_existing_graph_api_exposes_read_only_reservation_state(database_path, connection):
    client = TestClient(create_app(database_path, graph_assistant=make_graph(database_path)))
    response = client.post("/graph/chat", json={
        "message": "Check availability tomorrow for 2 guests", "history": [], "thread_id": "reservation-api",
    })

    assert response.status_code == 200
    assert response.json()["intent"] == "reservation_request"
    assert response.json()["reservation_slots"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0


def test_booking_interrupt_requires_its_key_then_creates_one_reservation(database_path, connection):
    graph = make_graph(database_path)
    pending = graph.invoke(
        "Book tomorrow at 19:00 for 2 guests. My name is Ada Guest, email ada@example.test", thread_id="book",
    )
    key = pending["interrupt"]["confirmation_key"]

    assert pending["submission_status"] == "awaiting_reservation_confirmation"
    assert "guest_contact" not in pending["reservation_draft"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0
    try:
        graph.resume("book", "approve", confirmation_key="wrong")
        assert False, "wrong key must not resume the draft"
    except Exception as error:
        assert "confirmation key" in str(error)
    confirmed = graph.resume("book", "approve", confirmation_key=key)
    assert confirmed["submission_status"] == "reservation_submitted"
    assert confirmed["reservation_result"]["status"] == "confirmed"
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    try:
        graph.resume("book", "approve", confirmation_key=key)
        assert False, "completed reservation cannot be submitted twice"
    except Exception as error:
        assert "already complete" in str(error)


def test_rejection_and_conflict_require_no_or_fresh_reservation_approval(database_path, connection):
    graph = make_graph(database_path)
    rejected = graph.invoke(
        "Book tomorrow at 18:00 for 2 guests. My name is Ada Guest, email ada@example.test", thread_id="reject",
    )
    graph.resume("reject", "reject", confirmation_key=rejected["interrupt"]["confirmation_key"])
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0

    pending = graph.invoke(
        "Book tomorrow at 19:00 for 2 guests. My name is Ada Guest, email ada@example.test", thread_id="conflict",
    )
    connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = 'T1' THEN 1 ELSE 0 END")
    connection.commit()
    create_reservation(connection, guest_name="Other Guest", guest_contact="other@example.test", party_size=2,
                       start_at="2026-12-02T19:00:00+05:30", confirmation_key="other", now=NOW)
    conflict = graph.resume("conflict", "approve", confirmation_key=pending["interrupt"]["confirmation_key"])
    assert conflict["submission_status"] == "needs_reservation_selection"
    assert conflict["reservation_draft"] == {}
    assert conflict["reservation_slots"]


def test_pending_booking_recovers_from_sqlite_checkpoint(database_path, connection, tmp_path):
    path = tmp_path / "pending-booking.db"
    first = make_persistent_graph(database_path, path)
    pending = first.invoke("Book tomorrow at 19:00 for 2 guests. My name is Ada Guest, email ada@example.test", thread_id="restart")
    key = pending["interrupt"]["confirmation_key"]
    first.close()
    restored = make_persistent_graph(database_path, path)
    assert restored.get_state("restart")["interrupt"]["confirmation_key"] == key
    result = restored.resume("restart", "approve", confirmation_key=key)
    assert result["reservation_result"]["reference"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    restored.close()


def test_lookup_collects_authorization_and_returns_guest_safe_details(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="lookup", now=NOW)
    graph = make_graph(database_path)
    missing = graph.invoke("Find my reservation", thread_id="lookup")
    found = graph.invoke(f"Reference {reservation['reference']}, email ada@example.test", thread_id="lookup")

    assert "reservation reference" in missing["response"]
    assert found["reservation_result"]["reference"] == reservation["reference"]
    assert "guest_contact" not in found["reservation_result"]
    assert found["reservation_lookup_authorization"] == {}
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1


def test_lookup_authorization_errors_are_indistinguishable_and_do_not_leak(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="lookup-safe", now=NOW)
    graph = make_graph(database_path)
    wrong = graph.invoke(f"Lookup reservation reference {reservation['reference']} email wrong@example.test", thread_id="wrong")
    unknown = graph.invoke("Lookup reservation reference unknown-ref-123 email wrong@example.test", thread_id="unknown")

    assert wrong["response"] == unknown["response"] == "Reservation was not found."
    assert wrong["reservation_lookup_authorization"] == unknown["reservation_lookup_authorization"] == {}
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1


def test_modification_collects_authorization_and_prepares_a_guest_safe_draft(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="modify-draft", now=NOW)
    graph = make_graph(database_path)
    missing = graph.invoke("I need to modify my reservation", thread_id="modify")
    drafted = graph.invoke(
        f"Reference {reservation['reference']}, email ada@example.test, change it to tomorrow at 18:30 for 4 guests",
        thread_id="modify",
    )

    assert "reservation reference" in missing["response"]
    draft = drafted["reservation_draft"]
    assert draft["status"] == "modification_draft"
    assert draft["original"]["party_size"] == 2
    assert draft["proposed"]["party_size"] == 4
    assert draft["proposed"]["start_at"].startswith("2026-12-02T18:30")
    assert "guest_contact" not in draft
    assert "expected_snapshot" not in draft
    assert drafted["reservation_modification_payload"]["expected_snapshot"]["id"] == reservation["id"]
    assert drafted["reservation_modification_authorization"] == {}
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1


def test_modification_draft_preserves_unspecified_fields_and_excludes_its_own_reservation(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="modify-own", now=NOW)
    graph = make_graph(database_path)
    connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = 'T1' THEN 1 ELSE 0 END")
    connection.commit()
    drafted = graph.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to 2 guests",
        thread_id="modify-own",
    )

    assert drafted["reservation_draft"]["proposed"]["start_at"] == reservation["start_at"]
    assert drafted["reservation_draft"]["proposed"]["party_size"] == 2
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1


def test_modification_rejects_invalid_or_unavailable_changes_without_a_write(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T16:00:00+05:30", confirmation_key="modify-invalid", now=NOW)
    graph = make_graph(database_path)
    invalid = graph.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to 9 guests",
        thread_id="modify-invalid",
    )
    assert "between 1 and 8" in invalid["response"]
    assert invalid["reservation_draft"] == {}

    connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = 'T1' THEN 1 ELSE 0 END")
    connection.commit()
    create_reservation(connection, guest_name="Other", guest_contact="other@example.test", party_size=2,
                       start_at="2026-12-02T18:30:00+05:30", confirmation_key="modify-conflict", now=NOW)
    conflict = graph.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to tomorrow at 18:30",
        thread_id="modify-conflict",
    )
    assert "unavailable" in conflict["response"]
    assert conflict["reservation_draft"] == {}
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 2


def test_modification_authorization_failure_is_guest_safe_and_does_not_write(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="modify-auth", now=NOW)
    graph = make_graph(database_path)
    wrong = graph.invoke(
        f"Modify reservation reference {reservation['reference']} email wrong@example.test to tomorrow at 18:30",
        thread_id="modify-wrong",
    )
    unknown = graph.invoke(
        "Modify reservation reference unknown-ref-123 email wrong@example.test to tomorrow at 18:30",
        thread_id="modify-unknown",
    )

    assert wrong["response"] == unknown["response"] == "Reservation was not found."
    assert wrong["reservation_modification_authorization"] == unknown["reservation_modification_authorization"] == {}
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1


def test_modification_draft_survives_checkpoint_restart_without_a_write(database_path, connection, tmp_path):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="modify-restart", now=NOW)
    checkpoint_path = tmp_path / "modification-checkpoints.db"
    first = make_persistent_graph(database_path, checkpoint_path)
    drafted = first.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to tomorrow at 18:30",
        thread_id="modify-restart",
    )
    first.close()

    restored = make_persistent_graph(database_path, checkpoint_path)
    state = restored.get_state("modify-restart")
    assert state["reservation_draft"] == drafted["reservation_draft"]
    assert state["reservation_modification_payload"]["expected_snapshot"]["id"] == reservation["id"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    restored.close()


def test_modification_approval_interrupt_writes_only_after_the_matching_approval(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="modify-approve", now=NOW)
    graph = make_graph(database_path)
    pending = graph.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to tomorrow at 18:30 for 4 guests",
        thread_id="modify-approve",
    )

    assert pending["interrupt"]["type"] == "reservation_modification_confirmation"
    assert connection.execute("SELECT start_at FROM reservations WHERE reference = ?", (reservation["reference"],)).fetchone()[0] == "2026-12-02T13:30:00Z"
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    updated = graph.resume("modify-approve", "approve", confirmation_key=pending["interrupt"]["confirmation_key"])

    assert updated["submission_status"] == "reservation_modified"
    assert updated["reservation_result"]["party_size"] == 4
    assert updated["reservation_result"]["start_at"].startswith("2026-12-02T18:30")
    assert updated["reservation_draft"] == updated["reservation_modification_payload"] == {}
    assert updated["reservation_modification_confirmation_key"] == ""
    assert updated["reservation_modification_authorization"] == {}
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    try:
        graph.resume("modify-approve", "approve", confirmation_key=pending["interrupt"]["confirmation_key"])
        assert False, "completed modifications cannot be submitted twice"
    except Exception as error:
        assert "already complete" in str(error)


def test_modification_rejection_and_cross_operation_key_preserve_the_original(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="modify-reject", now=NOW)
    graph = make_graph(database_path)
    pending = graph.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to tomorrow at 18:30",
        thread_id="modify-reject",
    )
    booking = graph.invoke(
        "Book tomorrow at 17:00 for 2 guests. My name is Other Guest, email other@example.test", thread_id="booking-key",
    )
    try:
        graph.resume("modify-reject", "approve", confirmation_key=booking["interrupt"]["confirmation_key"])
        assert False, "a booking approval key must not approve a modification"
    except Exception as error:
        assert "modification confirmation key" in str(error)

    rejected = graph.resume("modify-reject", "reject", confirmation_key=pending["interrupt"]["confirmation_key"])
    assert rejected["submission_status"] == "reservation_modification_rejected"
    assert rejected["reservation_draft"] == rejected["reservation_modification_payload"] == {}
    row = connection.execute("SELECT start_at, party_size FROM reservations WHERE reference = ?", (reservation["reference"],)).fetchone()
    assert row["start_at"] == "2026-12-02T13:30:00Z"
    assert row["party_size"] == 2


def test_modification_approval_handles_stale_and_unavailable_drafts_without_writing(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T16:00:00+05:30", confirmation_key="modify-stale", now=NOW)
    graph = make_graph(database_path)
    stale = graph.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to tomorrow at 18:30",
        thread_id="modify-stale",
    )
    assert "interrupt" in stale, stale
    modify_guest_reservation(connection, reservation["reference"], "ada@example.test", party_size=3, now=NOW)
    stale_result = graph.resume("modify-stale", "approve", confirmation_key=stale["interrupt"]["confirmation_key"])
    assert stale_result["submission_status"] == "reservation_modification_outcome_unknown"
    assert "No retry was made" in stale_result["response"]
    assert stale_result["reservation_draft"] == stale_result["reservation_modification_payload"] == {}
    assert connection.execute("SELECT party_size FROM reservations WHERE reference = ?", (reservation["reference"],)).fetchone()[0] == 3

    conflict_reservation = create_reservation(connection, guest_name="Bea Guest", guest_contact="bea@example.test", party_size=2,
                                              start_at="2026-12-02T16:00:00+05:30", confirmation_key="modify-unavailable", now=NOW)
    conflict = graph.invoke(
        f"Modify reservation reference {conflict_reservation['reference']} email bea@example.test to tomorrow at 18:30",
        thread_id="modify-unavailable",
    )
    connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = 'T1' THEN 1 ELSE 0 END")
    connection.commit()
    create_reservation(connection, guest_name="Other", guest_contact="other@example.test", party_size=2,
                       start_at="2026-12-02T18:30:00+05:30", confirmation_key="modify-taken", now=NOW)
    unavailable = graph.resume("modify-unavailable", "approve", confirmation_key=conflict["interrupt"]["confirmation_key"])
    assert unavailable["submission_status"] == "reservation_modification_unavailable"
    assert unavailable["reservation_draft"] == unavailable["reservation_modification_payload"] == {}
    assert connection.execute("SELECT start_at FROM reservations WHERE reference = ?", (conflict_reservation["reference"],)).fetchone()[0] == "2026-12-02T10:30:00Z"


def test_modification_approval_recovers_from_checkpoint_and_never_replays_an_ambiguous_write(database_path, connection, tmp_path):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="modify-recovery", now=NOW)
    checkpoint_path = tmp_path / "modification-approval-checkpoints.db"
    first = make_persistent_graph(database_path, checkpoint_path)
    pending = first.invoke(
        f"Modify reservation reference {reservation['reference']} email ada@example.test to tomorrow at 18:30",
        thread_id="modify-recovery",
    )
    key = pending["interrupt"]["confirmation_key"]
    first.close()
    restored = make_persistent_graph(database_path, checkpoint_path)
    assert restored.get_state("modify-recovery")["interrupt"]["confirmation_key"] == key

    # Simulate a service commit immediately before a process failure prevented graph-state persistence.
    payload = restored.get_state("modify-recovery")["reservation_modification_payload"]
    modify_guest_reservation(connection, payload["reference"], payload["guest_contact"], start_at=payload["start_at"],
                             party_size=payload["party_size"], expected_snapshot=payload["expected_snapshot"], now=NOW)
    recovered = restored.resume("modify-recovery", "approve", confirmation_key=key)

    assert recovered["submission_status"] == "reservation_modification_outcome_unknown"
    assert "No retry was made" in recovered["response"]
    assert connection.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
    assert recovered["reservation_draft"] == recovered["reservation_modification_payload"] == {}
    restored.close()


def test_cancellation_collects_authorization_then_cancels_and_releases_availability(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="cancel-success", now=NOW)
    connection.execute("UPDATE restaurant_tables SET is_active = CASE WHEN name = 'T1' THEN 1 ELSE 0 END")
    connection.commit()
    graph = make_graph(database_path)
    missing = graph.invoke("Please cancel my reservation", thread_id="cancel-success")
    pending = graph.invoke(f"Reference {reservation['reference']}, email ada@example.test", thread_id="cancel-success")

    assert "reservation reference" in missing["response"]
    assert pending["interrupt"]["type"] == "reservation_cancellation_confirmation"
    assert pending["reservation_draft"]["status"] == "cancellation_draft"
    assert "guest_contact" not in pending["reservation_draft"]
    assert not any(slot["start_at"].startswith("2026-12-02T19:00") for slot in find_available_slots(connection, "2026-12-02", 2, now=NOW))
    cancelled = graph.resume("cancel-success", "approve", confirmation_key=pending["interrupt"]["confirmation_key"])

    assert cancelled["submission_status"] == "reservation_cancelled"
    assert cancelled["reservation_result"]["status"] == "cancelled"
    assert cancelled["reservation_draft"] == cancelled["reservation_cancellation_payload"] == {}
    assert cancelled["reservation_cancellation_authorization"] == {}
    assert cancelled["reservation_cancellation_confirmation_key"] == ""
    assert any(slot["start_at"].startswith("2026-12-02T19:00") for slot in find_available_slots(connection, "2026-12-02", 2, now=NOW))
    try:
        graph.resume("cancel-success", "approve", confirmation_key=pending["interrupt"]["confirmation_key"])
        assert False, "completed cancellations cannot be submitted twice"
    except Exception as error:
        assert "already complete" in str(error)


def test_cancellation_is_authorized_eligible_and_rejection_preserves_reservation(database_path, connection):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="cancel-auth", now=NOW)
    graph = make_graph(database_path)
    wrong = graph.invoke(f"Cancel reservation reference {reservation['reference']} email wrong@example.test", thread_id="cancel-wrong")
    unknown = graph.invoke("Cancel reservation reference unknown-ref-123 email wrong@example.test", thread_id="cancel-unknown")
    assert wrong["response"] == unknown["response"] == "Reservation was not found."

    pending = graph.invoke(f"Cancel reservation reference {reservation['reference']} email ada@example.test", thread_id="cancel-reject")
    booking = graph.invoke("Book tomorrow at 17:00 for 2 guests. My name is Other Guest, email other@example.test", thread_id="cancel-booking")
    try:
        graph.resume("cancel-reject", "approve", confirmation_key=booking["interrupt"]["confirmation_key"])
        assert False, "a booking approval key must not approve a cancellation"
    except Exception as error:
        assert "cancellation confirmation key" in str(error)
    rejected = graph.resume("cancel-reject", "reject", confirmation_key=pending["interrupt"]["confirmation_key"])
    assert rejected["submission_status"] == "reservation_cancellation_rejected"
    assert connection.execute("SELECT status FROM reservations WHERE reference = ?", (reservation["reference"],)).fetchone()[0] == "confirmed"

    connection.execute("UPDATE reservations SET status = 'seated' WHERE reference = ?", (reservation["reference"],))
    connection.commit()
    ineligible = graph.invoke(f"Cancel reservation reference {reservation['reference']} email ada@example.test", thread_id="cancel-status")
    assert "Only confirmed" in ineligible["response"]
    assert ineligible["reservation_draft"] == {}

    connection.execute("UPDATE restaurant_tables SET is_active = 1")
    connection.commit()
    late_reservation = create_reservation(connection, guest_name="Late Guest", guest_contact="late@example.test", party_size=2,
                                          start_at="2026-12-02T19:00:00+05:30", confirmation_key="cancel-late", now=NOW)
    late_graph = RestaurantGraphAssistant(
        database_path, model_factory=lambda **_: NoModel(), checkpointer=InMemorySaver(),
        now_provider=lambda: datetime(2026, 12, 2, 20, 0, tzinfo=ZoneInfo("Asia/Kolkata")),
    )
    after_start = late_graph.invoke(f"Cancel reservation reference {late_reservation['reference']} email late@example.test")
    assert "before they start" in after_start["response"]
    assert after_start["reservation_draft"] == {}


def test_cancellation_stale_draft_and_ambiguous_recovery_do_not_repeat_writes(database_path, connection, tmp_path):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="cancel-stale", now=NOW)
    graph = make_graph(database_path)
    stale = graph.invoke(f"Cancel reservation reference {reservation['reference']} email ada@example.test", thread_id="cancel-stale")
    modify_guest_reservation(connection, reservation["reference"], "ada@example.test", party_size=3, now=NOW)
    stale_result = graph.resume("cancel-stale", "approve", confirmation_key=stale["interrupt"]["confirmation_key"])
    assert stale_result["submission_status"] == "reservation_cancellation_outcome_unknown"
    assert "No retry was made" in stale_result["response"]
    assert connection.execute("SELECT status FROM reservations WHERE reference = ?", (reservation["reference"],)).fetchone()[0] == "confirmed"

    recovery_reservation = create_reservation(connection, guest_name="Bea Guest", guest_contact="bea@example.test", party_size=2,
                                              start_at="2026-12-02T18:00:00+05:30", confirmation_key="cancel-recovery", now=NOW)
    checkpoint_path = tmp_path / "cancellation-checkpoints.db"
    first = make_persistent_graph(database_path, checkpoint_path)
    pending = first.invoke(f"Cancel reservation reference {recovery_reservation['reference']} email bea@example.test", thread_id="cancel-recovery")
    key = pending["interrupt"]["confirmation_key"]
    first.close()
    restored = make_persistent_graph(database_path, checkpoint_path)
    payload = restored.get_state("cancel-recovery")["reservation_cancellation_payload"]
    cancel_guest_reservation(connection, payload["reference"], payload["guest_contact"], expected_snapshot=payload["expected_snapshot"], now=NOW)
    recovered = restored.resume("cancel-recovery", "approve", confirmation_key=key)
    assert recovered["submission_status"] == "reservation_cancellation_outcome_unknown"
    assert "No retry was made" in recovered["response"]
    assert recovered["reservation_draft"] == recovered["reservation_cancellation_payload"] == {}
    assert connection.execute("SELECT status FROM reservations WHERE reference = ?", (recovery_reservation["reference"],)).fetchone()[0] == "cancelled"
    restored.close()


def test_cancellation_approval_survives_checkpoint_restart(database_path, connection, tmp_path):
    reservation = create_reservation(connection, guest_name="Ada Guest", guest_contact="ada@example.test", party_size=2,
                                     start_at="2026-12-02T19:00:00+05:30", confirmation_key="cancel-restart", now=NOW)
    checkpoint_path = tmp_path / "cancellation-restart-checkpoints.db"
    first = make_persistent_graph(database_path, checkpoint_path)
    pending = first.invoke(f"Cancel reservation reference {reservation['reference']} email ada@example.test", thread_id="cancel-restart")
    key = pending["interrupt"]["confirmation_key"]
    first.close()

    restored = make_persistent_graph(database_path, checkpoint_path)
    assert restored.get_state("cancel-restart")["interrupt"]["confirmation_key"] == key
    cancelled = restored.resume("cancel-restart", "approve", confirmation_key=key)
    assert cancelled["reservation_result"]["status"] == "cancelled"
    restored.close()
