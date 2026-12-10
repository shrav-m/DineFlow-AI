"""Deterministic reservation validation, allocation, and lifecycle services.

Guest contacts are trimmed before storage and comparison. Email-like values are compared
case-insensitively; every other contact value (including phone numbers) is preserved
after trimming. The service deliberately does not infer a country or normalize phones.
"""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dineflow.errors import NotFoundError, ValidationError


DEFAULT_TIME_ZONE = "Asia/Kolkata"
OPENING_TIME = time(11, 0)
CLOSING_TIME = time(22, 0)
RESERVATION_DURATION = timedelta(minutes=90)
BOOKING_INTERVAL_MINUTES = 30
MAX_ADVANCE_DAYS = 30
MIN_PARTY_SIZE = 1
MAX_PARTY_SIZE = 8
BLOCKING_STATUSES = {"confirmed", "seated"}
RESERVATION_STATUS_TRANSITIONS = {
    "confirmed": {"seated", "cancelled", "no_show"},
    "seated": {"completed"},
    "completed": set(),
    "cancelled": set(),
    "no_show": set(),
}
RESERVATION_STATUSES = frozenset(RESERVATION_STATUS_TRANSITIONS)
_EMAIL_LIKE = re.compile(r"^[^@\s]+@[^@\s]+$")


def restaurant_timezone(value: str | ZoneInfo | None = None) -> ZoneInfo:
    """Return the configured IANA time zone or raise a domain validation error."""
    if isinstance(value, ZoneInfo):
        return value
    name = value or os.getenv("DINEFLOW_RESTAURANT_TIME_ZONE", DEFAULT_TIME_ZONE)
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as error:
        raise ValidationError("Restaurant time zone must be a valid IANA time zone.") from error


def normalize_guest_name(value: object) -> str:
    if not isinstance(value, str):
        raise ValidationError("Guest name is required.")
    name = " ".join(value.split())
    if not name or len(name) > 200:
        raise ValidationError("Guest name must contain 1 through 200 characters.")
    return name


def normalize_guest_contact(value: object) -> str:
    """Trim contacts; case-fold only email-like values, never assume a phone locale."""
    if not isinstance(value, str):
        raise ValidationError("Guest contact information is required.")
    contact = value.strip()
    if not 3 <= len(contact) <= 254:
        raise ValidationError("Guest contact must contain 3 through 254 characters.")
    return contact.casefold() if _EMAIL_LIKE.fullmatch(contact) else contact


def _validate_confirmation_key(value: object) -> str:
    if not isinstance(value, str) or not (key := value.strip()) or len(key) > 200:
        raise ValidationError("Confirmation key is required and must contain at most 200 characters.")
    return key


def _validate_party_size(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not MIN_PARTY_SIZE <= value <= MAX_PARTY_SIZE:
        raise ValidationError("Party size must be an integer from 1 through 8.")
    return value


def _parse_timestamp(value: datetime | str, zone: ZoneInfo) -> datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValidationError("Reservation time must be a valid ISO 8601 timestamp.") from error
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise ValidationError("Reservation time must be a valid ISO 8601 timestamp.")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValidationError("Reservation time must include a UTC offset.")
    return parsed.astimezone(zone)


def _parse_date(value: date | str) -> date:
    if isinstance(value, datetime):
        raise ValidationError("Reservation date must use YYYY-MM-DD.")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as error:
            raise ValidationError("Reservation date must use YYYY-MM-DD.") from error
    raise ValidationError("Reservation date must use YYYY-MM-DD.")


def _current_time(now: datetime | None, zone: ZoneInfo) -> datetime:
    if now is None:
        return datetime.now(zone)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValidationError("The supplied clock must include a UTC offset.")
    return now.astimezone(zone)


def _validate_start_at(value: datetime | str, *, now: datetime, zone: ZoneInfo) -> tuple[datetime, datetime]:
    start = _parse_timestamp(value, zone)
    if start <= now:
        raise ValidationError("Reservation time must be in the future.")
    if start.date() > now.date() + timedelta(days=MAX_ADVANCE_DAYS):
        raise ValidationError("Reservations can be made no more than 30 days in advance.")
    if start.minute % BOOKING_INTERVAL_MINUTES or start.second or start.microsecond:
        raise ValidationError("Reservation time must use a 30-minute booking interval.")
    if start.time() < OPENING_TIME:
        raise ValidationError("Reservations begin at 11:00 or later.")
    end = (start.astimezone(timezone.utc) + RESERVATION_DURATION).astimezone(zone)
    if end.time() > CLOSING_TIME or end.date() != start.date():
        raise ValidationError("Reservation must finish by 22:00.")
    return start, end


def _to_storage(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _from_storage(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _reservation_from_row(row: sqlite3.Row, zone: ZoneInfo) -> dict[str, Any]:
    result = dict(row)
    result["start_at"] = _from_storage(result["start_at"]).astimezone(zone).isoformat()
    result["end_at"] = _from_storage(result["end_at"]).astimezone(zone).isoformat()
    return result


def list_restaurant_tables(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return database-driven table inventory for internal administration."""
    rows = connection.execute(
        "SELECT id, name, capacity, is_active FROM restaurant_tables ORDER BY name"
    ).fetchall()
    return [dict(row) for row in rows]


def list_admin_reservations(
    connection: sqlite3.Connection, *, reservation_date: date | str | None = None,
    status: str | None = None, time_zone: str | ZoneInfo | None = None,
) -> list[dict[str, Any]]:
    """Return internal reservation records, optionally filtered by local date/status."""
    zone = restaurant_timezone(time_zone)
    if status is not None and status not in RESERVATION_STATUSES:
        raise ValidationError("Unknown reservation status.")
    requested_date = _parse_date(reservation_date) if reservation_date is not None else None
    clauses = ["1 = 1"]
    parameters: list[object] = []
    if status is not None:
        clauses.append("reservation.status = ?")
        parameters.append(status)
    rows = connection.execute(
        f"""SELECT reservation.*, tables.name AS table_name, tables.capacity AS table_capacity
            FROM reservations AS reservation
            JOIN restaurant_tables AS tables ON tables.id = reservation.table_id
            WHERE {' AND '.join(clauses)}
            ORDER BY reservation.start_at, reservation.id""",
        parameters,
    ).fetchall()
    reservations = [_reservation_from_row(row, zone) for row in rows]
    if requested_date is None:
        return reservations
    return [
        reservation for reservation in reservations
        if datetime.fromisoformat(reservation["start_at"]).date() == requested_date
    ]


def _find_available_table(
    connection: sqlite3.Connection, *, party_size: int, start_at: datetime, end_at: datetime,
    exclude_reservation_id: int | None = None,
) -> sqlite3.Row | None:
    return connection.execute(
        """SELECT tables.id, tables.name, tables.capacity
           FROM restaurant_tables AS tables
           WHERE tables.is_active = 1
             AND tables.capacity >= ?
             AND NOT EXISTS (
                 SELECT 1 FROM reservations AS reservation
                 WHERE reservation.table_id = tables.id
                   AND reservation.status IN ('confirmed', 'seated')
                   AND reservation.start_at < ?
                   AND reservation.end_at > ?
                   AND (? IS NULL OR reservation.id != ?)
             )
           ORDER BY tables.capacity ASC, tables.name ASC
           LIMIT 1""",
        (party_size, _to_storage(end_at), _to_storage(start_at), exclude_reservation_id, exclude_reservation_id),
    ).fetchone()


def _get_reservation_row(connection: sqlite3.Connection, reference: str) -> sqlite3.Row | None:
    return connection.execute(
        """SELECT reservation.*, tables.name AS table_name, tables.capacity AS table_capacity
           FROM reservations AS reservation
           JOIN restaurant_tables AS tables ON tables.id = reservation.table_id
           WHERE reservation.reference = ?""",
        (reference,),
    ).fetchone()


def _validate_reference(value: object) -> str:
    if not isinstance(value, str) or not (reference := value.strip()) or len(reference) > 200:
        raise ValidationError("Reservation reference is required.")
    return reference


def _generate_reference() -> str:
    return secrets.token_urlsafe(18)


def find_available_slots(
    connection: sqlite3.Connection, reservation_date: date | str, party_size: object, *,
    now: datetime | None = None, time_zone: str | ZoneInfo | None = None,
    exclude_reservation_reference: str | None = None,
) -> list[dict[str, Any]]:
    """Return unheld valid starts with their current smallest suitable table."""
    zone = restaurant_timezone(time_zone)
    current = _current_time(now, zone)
    day = _parse_date(reservation_date)
    party = _validate_party_size(party_size)
    if day < current.date() or day > current.date() + timedelta(days=MAX_ADVANCE_DAYS):
        raise ValidationError("Reservation date must be within the next 30 days.")
    excluded_id: int | None = None
    if exclude_reservation_reference is not None:
        existing = _get_reservation_row(connection, _validate_reference(exclude_reservation_reference))
        if existing is None:
            raise NotFoundError("Reservation was not found.")
        excluded_id = existing["id"]

    slots: list[dict[str, Any]] = []
    local_start = datetime.combine(day, OPENING_TIME, tzinfo=zone)
    latest_start = datetime.combine(day, CLOSING_TIME, tzinfo=zone) - RESERVATION_DURATION
    while local_start <= latest_start:
        if local_start > current:
            table = _find_available_table(
                connection,
                party_size=party,
                start_at=local_start,
                end_at=(local_start.astimezone(timezone.utc) + RESERVATION_DURATION).astimezone(zone),
                exclude_reservation_id=excluded_id,
            )
            if table is not None:
                end = (local_start.astimezone(timezone.utc) + RESERVATION_DURATION).astimezone(zone)
                slots.append({
                    "start_at": local_start.isoformat(), "end_at": end.isoformat(),
                    "table_name": table["name"], "table_capacity": table["capacity"],
                })
        local_start += timedelta(minutes=BOOKING_INTERVAL_MINUTES)
    return slots


def create_reservation(
    connection: sqlite3.Connection, *, guest_name: object, guest_contact: object,
    start_at: datetime | str, party_size: object, confirmation_key: object,
    now: datetime | None = None, time_zone: str | ZoneInfo | None = None,
) -> dict[str, Any]:
    """Atomically allocate a table and create, or idempotently return, a reservation."""
    zone = restaurant_timezone(time_zone)
    name = normalize_guest_name(guest_name)
    contact = normalize_guest_contact(guest_contact)
    key = _validate_confirmation_key(confirmation_key)
    party = _validate_party_size(party_size)
    parsed_start = _parse_timestamp(start_at, zone)
    canonical_start = _to_storage(parsed_start)

    try:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            """SELECT reservation.*, tables.name AS table_name, tables.capacity AS table_capacity
               FROM reservations AS reservation
               JOIN restaurant_tables AS tables ON tables.id = reservation.table_id
               WHERE reservation.confirmation_key = ?""",
            (key,),
        ).fetchone()
        if existing is not None:
            same_payload = (
                existing["guest_name"] == name and existing["guest_contact"] == contact
                and existing["party_size"] == party and existing["start_at"] == canonical_start
            )
            if not same_payload:
                raise ValidationError("Confirmation key has already been used for a different reservation.")
            connection.commit()
            return {**_reservation_from_row(existing, zone), "_idempotent_replay": True}

        current = _current_time(now, zone)
        local_start, local_end = _validate_start_at(start_at, now=current, zone=zone)
        table = _find_available_table(
            connection, party_size=party, start_at=local_start, end_at=local_end,
        )
        if table is None:
            raise ValidationError("No suitable table is available for that time.")
        reference = _generate_reference()
        connection.execute(
            """INSERT INTO reservations (
                reference, table_id, guest_name, guest_contact, party_size,
                start_at, end_at, status, confirmation_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'confirmed', ?)""",
            (reference, table["id"], name, contact, party, _to_storage(local_start), _to_storage(local_end), key),
        )
        row = _get_reservation_row(connection, reference)
        connection.commit()
        assert row is not None
        return {**_reservation_from_row(row, zone), "_idempotent_replay": False}
    except sqlite3.IntegrityError as error:
        connection.rollback()
        raise ValidationError("Reservation could not be saved.") from error
    except Exception:
        connection.rollback()
        raise


def lookup_guest_reservation(
    connection: sqlite3.Connection, reference: object, guest_contact: object, *,
    time_zone: str | ZoneInfo | None = None,
) -> dict[str, Any]:
    """Return one reservation only when its supplied contact matches."""
    zone = restaurant_timezone(time_zone)
    row = _get_reservation_row(connection, _validate_reference(reference))
    if row is None or row["guest_contact"] != normalize_guest_contact(guest_contact):
        raise NotFoundError("Reservation was not found.")
    return _reservation_from_row(row, zone)


def get_reservation(
    connection: sqlite3.Connection, reference: object, *, time_zone: str | ZoneInfo | None = None,
) -> dict[str, Any]:
    """Return a staff/internal reservation record without guest authorization."""
    zone = restaurant_timezone(time_zone)
    row = _get_reservation_row(connection, _validate_reference(reference))
    if row is None:
        raise NotFoundError("Reservation was not found.")
    return _reservation_from_row(row, zone)


def modify_guest_reservation(
    connection: sqlite3.Connection, reference: object, guest_contact: object, *,
    start_at: datetime | str | None = None, party_size: object | None = None,
    expected_snapshot: dict[str, object] | None = None,
    now: datetime | None = None, time_zone: str | ZoneInfo | None = None,
) -> dict[str, Any]:
    """Atomically revalidate and modify a future confirmed reservation."""
    if start_at is None and party_size is None:
        raise ValidationError("Provide a new reservation time or party size.")
    zone = restaurant_timezone(time_zone)
    contact = normalize_guest_contact(guest_contact)
    checked_reference = _validate_reference(reference)
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = _get_reservation_row(connection, checked_reference)
        if row is None or row["guest_contact"] != contact:
            raise NotFoundError("Reservation was not found.")
        if expected_snapshot is not None and any(
            row[field] != value for field, value in expected_snapshot.items()
            if field in {"id", "status", "start_at", "end_at", "party_size", "table_id", "updated_at"}
        ):
            raise ValidationError("Reservation changed since this draft was prepared. Please review a new draft.")
        current = _current_time(now, zone)
        current_start = _from_storage(row["start_at"]).astimezone(zone)
        if row["status"] != "confirmed" or current_start <= current:
            raise ValidationError("Only future confirmed reservations can be modified.")
        target_party = _validate_party_size(row["party_size"] if party_size is None else party_size)
        target_start_value: datetime | str = current_start if start_at is None else start_at
        target_start, target_end = _validate_start_at(target_start_value, now=current, zone=zone)
        table = _find_available_table(
            connection, party_size=target_party, start_at=target_start, end_at=target_end,
            exclude_reservation_id=row["id"],
        )
        if table is None:
            raise ValidationError("No suitable table is available for that time.")
        connection.execute(
            """UPDATE reservations
               SET table_id = ?, party_size = ?, start_at = ?, end_at = ?, updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (table["id"], target_party, _to_storage(target_start), _to_storage(target_end), row["id"]),
        )
        updated = _get_reservation_row(connection, checked_reference)
        connection.commit()
        assert updated is not None
        return _reservation_from_row(updated, zone)
    except Exception:
        connection.rollback()
        raise


def cancel_guest_reservation(
    connection: sqlite3.Connection, reference: object, guest_contact: object, *,
    expected_snapshot: dict[str, object] | None = None,
    now: datetime | None = None, time_zone: str | ZoneInfo | None = None,
) -> dict[str, Any]:
    """Cancel a future confirmed reservation after contact authorization."""
    return _change_status(
        connection, reference, "cancelled", guest_contact=guest_contact,
        expected_snapshot=expected_snapshot, now=now, time_zone=time_zone,
    )


def update_reservation_status(
    connection: sqlite3.Connection, reference: object, status: object, *,
    now: datetime | None = None, time_zone: str | ZoneInfo | None = None,
) -> dict[str, Any]:
    """Apply one permitted internal staff lifecycle transition."""
    if not isinstance(status, str):
        raise ValidationError("Unknown reservation status.")
    return _change_status(connection, reference, status, now=now, time_zone=time_zone)


def _change_status(
    connection: sqlite3.Connection, reference: object, status: str, *, guest_contact: object | None = None,
    expected_snapshot: dict[str, object] | None = None,
    now: datetime | None, time_zone: str | ZoneInfo | None,
) -> dict[str, Any]:
    zone = restaurant_timezone(time_zone)
    checked_reference = _validate_reference(reference)
    contact = normalize_guest_contact(guest_contact) if guest_contact is not None else None
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = _get_reservation_row(connection, checked_reference)
        if row is None or (contact is not None and row["guest_contact"] != contact):
            raise NotFoundError("Reservation was not found.")
        if expected_snapshot is not None and any(
            row[field] != value for field, value in expected_snapshot.items()
            if field in {"id", "status", "start_at", "end_at", "party_size", "table_id", "updated_at"}
        ):
            raise ValidationError("Reservation changed since this draft was prepared. Please review a new draft.")
        current_status = row["status"]
        if status not in RESERVATION_STATUS_TRANSITIONS.get(current_status, set()):
            raise ValidationError(f"Cannot change {current_status} reservation to {status}.")
        if status == "cancelled":
            current = _current_time(now, zone)
            if _from_storage(row["start_at"]).astimezone(zone) <= current:
                raise ValidationError("Reservations can only be cancelled before they start.")
        connection.execute(
            "UPDATE reservations SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (status, row["id"]),
        )
        updated = _get_reservation_row(connection, checked_reference)
        connection.commit()
        assert updated is not None
        return _reservation_from_row(updated, zone)
    except Exception:
        connection.rollback()
        raise
