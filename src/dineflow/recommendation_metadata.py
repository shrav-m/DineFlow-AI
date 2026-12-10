"""Validation and idempotent seeding for recommendation metadata.

This module deliberately stores metadata as JSON documents instead of introducing a
recommendation/ranking abstraction before the metadata contract is proven.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from typing import Any

from dineflow.errors import NotFoundError, ValidationError


METADATA_STATUSES = frozenset({"verified", "synthetic", "unknown"})
PROVENANCES = frozenset({"restaurant_verified", "synthetic_demo", "unknown"})
FIELD_STATUSES = frozenset({"known", "unknown", "synthetic"})
SPICE_LEVELS = frozenset({"unknown", "mild", "medium", "hot"})


def _strings(value: object, field: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValidationError(f"{field} must be a list of non-empty strings.")
    return [item.strip() for item in value]


def _status_values(value: object, field: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or value.get("status") not in FIELD_STATUSES:
        raise ValidationError(f"{field} must include status known, unknown, or synthetic.")
    values = _strings(value.get("values"), f"{field}.values")
    if value["status"] == "unknown" and values:
        raise ValidationError(f"{field}.values must be empty when status is unknown.")
    return {"status": value["status"], "values": values}


def validate_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize one metadata payload without making safety inferences."""
    status = metadata.get("metadata_status")
    provenance = metadata.get("provenance")
    if status not in METADATA_STATUSES:
        raise ValidationError("metadata_status must be verified, synthetic, or unknown.")
    if provenance not in PROVENANCES:
        raise ValidationError("provenance must be restaurant_verified, synthetic_demo, or unknown.")
    if status == "synthetic" and provenance != "synthetic_demo":
        raise ValidationError("Synthetic metadata must use synthetic_demo provenance.")
    if status == "verified" and provenance != "restaurant_verified":
        raise ValidationError("Verified metadata must use restaurant_verified provenance.")
    if status == "unknown" and provenance != "unknown":
        raise ValidationError("Unknown metadata must use unknown provenance.")
    spice = metadata.get("spice_level", "unknown")
    if spice not in SPICE_LEVELS:
        raise ValidationError("spice_level must be unknown, mild, medium, or hot.")
    return {
        "ingredients": _strings(metadata.get("ingredients", []), "ingredients"),
        "dietary": _status_values(metadata.get("dietary", {"status": "unknown", "values": []}), "dietary"),
        "allergens": _status_values(metadata.get("allergens", {"status": "unknown", "values": []}), "allergens"),
        "taste_tags": _strings(metadata.get("taste_tags", []), "taste_tags"),
        "texture_tags": _strings(metadata.get("texture_tags", []), "texture_tags"),
        "spice_level": spice,
        "metadata_status": status,
        "provenance": provenance,
    }


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def save_menu_metadata(connection: sqlite3.Connection, menu_item_id: int, metadata: Mapping[str, Any]) -> dict[str, Any]:
    """Replace one metadata row after validating its canonical menu item reference."""
    if connection.execute("SELECT 1 FROM menu_items WHERE id = ?", (menu_item_id,)).fetchone() is None:
        raise NotFoundError(f"Menu item {menu_item_id} was not found.")
    normalized = validate_metadata(metadata)
    with connection:
        connection.execute(
            """INSERT INTO menu_item_metadata
            (menu_item_id, ingredients_json, dietary_json, allergens_json, taste_tags_json,
             texture_tags_json, spice_level, metadata_status, provenance)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(menu_item_id) DO UPDATE SET
              ingredients_json=excluded.ingredients_json, dietary_json=excluded.dietary_json,
              allergens_json=excluded.allergens_json, taste_tags_json=excluded.taste_tags_json,
              texture_tags_json=excluded.texture_tags_json, spice_level=excluded.spice_level,
              metadata_status=excluded.metadata_status, provenance=excluded.provenance,
              updated_at=CURRENT_TIMESTAMP""",
            (menu_item_id, _encode(normalized["ingredients"]), _encode(normalized["dietary"]),
             _encode(normalized["allergens"]), _encode(normalized["taste_tags"]),
             _encode(normalized["texture_tags"]), normalized["spice_level"],
             normalized["metadata_status"], normalized["provenance"]),
        )
    return get_menu_metadata(connection, menu_item_id)


def get_menu_metadata(connection: sqlite3.Connection, menu_item_id: int) -> dict[str, Any]:
    row = connection.execute("SELECT * FROM menu_item_metadata WHERE menu_item_id = ?", (menu_item_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Recommendation metadata for menu item {menu_item_id} was not found.")
    return {
        "menu_item_id": row["menu_item_id"],
        "ingredients": json.loads(row["ingredients_json"]),
        "dietary": json.loads(row["dietary_json"]),
        "allergens": json.loads(row["allergens_json"]),
        "taste_tags": json.loads(row["taste_tags_json"]),
        "texture_tags": json.loads(row["texture_tags_json"]),
        "spice_level": row["spice_level"],
        "metadata_status": row["metadata_status"],
        "provenance": row["provenance"],
    }


def save_pairing(connection: sqlite3.Connection, menu_item_id: int, paired_menu_item_id: int, *, relation: str = "pairs_with", metadata_status: str = "synthetic", provenance: str = "synthetic_demo") -> None:
    if menu_item_id == paired_menu_item_id:
        raise ValidationError("A menu item cannot pair with itself.")
    if connection.execute("SELECT COUNT(*) FROM menu_items WHERE id IN (?, ?)", (menu_item_id, paired_menu_item_id)).fetchone()[0] != 2:
        raise NotFoundError("Pairing references must point to existing menu items.")
    if not relation.strip():
        raise ValidationError("Pairing relation is required.")
    validate_metadata({"ingredients": [], "dietary": {"status": "unknown", "values": []}, "allergens": {"status": "unknown", "values": []}, "taste_tags": [], "texture_tags": [], "spice_level": "unknown", "metadata_status": metadata_status, "provenance": provenance})
    with connection:
        connection.execute(
            """INSERT INTO menu_item_pairings
            (menu_item_id, paired_menu_item_id, relation, metadata_status, provenance)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(menu_item_id, paired_menu_item_id) DO UPDATE SET
              relation=excluded.relation, metadata_status=excluded.metadata_status,
              provenance=excluded.provenance""",
            (menu_item_id, paired_menu_item_id, relation.strip(), metadata_status, provenance),
        )


def seed_demo_metadata(connection: sqlite3.Connection, records: Iterable[tuple[str, Mapping[str, Any], Iterable[str]]]) -> None:
    """Idempotently seed records by canonical menu name and pairing names."""
    ids = {row["name"]: row["id"] for row in connection.execute("SELECT id, name FROM menu_items")}
    for name, metadata, pair_names in records:
        if name not in ids:
            continue
        save_menu_metadata(connection, ids[name], metadata)
        for paired_name in pair_names:
            if paired_name in ids:
                save_pairing(connection, ids[name], ids[paired_name])
