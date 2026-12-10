"""Deterministic, read-only menu recommendation service.

This milestone intentionally uses lexical matching only. No model, embedding, or write
operation is involved; SQLite remains the source of truth for every returned field.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from itertools import product
from typing import Any

from dineflow.recommendation_metadata import get_menu_metadata


TOKEN_RE = re.compile(r"[\w']+", re.UNICODE)
WEIGHTS = {"lexical": 0.30, "taste": 0.20, "texture": 0.15, "ingredient": 0.15, "spice": 0.10, "price": 0.10}


@dataclass(frozen=True)
class RecommendationRequest:
    preference_text: str = ""
    dietary_requirements: tuple[str, ...] = ()
    allergen_exclusions: tuple[str, ...] = ()
    ingredient_exclusions: tuple[str, ...] = ()
    ingredient_preferences: tuple[str, ...] = ()
    budget_minor: int | None = None
    categories: tuple[str, ...] = ()
    requested_courses: tuple[str, ...] = ()
    taste_preferences: tuple[str, ...] = ()
    texture_preferences: tuple[str, ...] = ()
    preferred_spice: str | None = None
    pairing_reference: int | None = None
    limit: int = 5
    demonstration_mode: bool = False


@dataclass(frozen=True)
class RecommendationResult:
    menu_item_id: int
    name: str
    description: str
    price_minor: int
    category: str
    is_available: bool
    metadata: dict[str, Any]
    matched_preferences: tuple[str, ...]
    score: float
    score_breakdown: dict[str, float]

    @property
    def price(self) -> str:
        return f"{self.price_minor / 100:.2f}"


@dataclass(frozen=True)
class RecommendationResponse:
    status: str
    results: tuple[RecommendationResult, ...] = ()
    meal: tuple[RecommendationResult, ...] = ()
    meal_total_minor: int | None = None
    message: str = ""
    constraints: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _Candidate:
    item: dict[str, Any]
    metadata: dict[str, Any]


def recommend(connection: sqlite3.Connection, request: RecommendationRequest) -> RecommendationResponse:
    """Return deterministic recommendations or an honest no-match response."""
    _validate_request(request)
    candidates, unavailable_reason = _eligible_candidates(connection, request)
    ranked = sorted((_rank(candidate, request) for candidate in candidates), key=_sort_key)
    if request.requested_courses:
        meal = _build_meal(ranked, request)
        if meal:
            return RecommendationResponse(
                status="ok", results=tuple(ranked[:request.limit]), meal=tuple(meal),
                meal_total_minor=sum(item.price_minor for item in meal),
                message="Recommendations satisfy the requested course and budget constraints.",
                constraints=_constraint_summary(request),
            )
        return RecommendationResponse(status="no_match", message="No complete meal satisfies all requested course and budget constraints.", constraints=_constraint_summary(request))
    selected = tuple(ranked[:request.limit])
    if selected:
        warning = " Synthetic demonstration metadata is not allergy-safe or restaurant-verified." if request.demonstration_mode else ""
        return RecommendationResponse(status="ok", results=selected, message=f"Recommendations satisfy the hard constraints.{warning}", constraints=_constraint_summary(request))
    return RecommendationResponse(status="no_match", message=unavailable_reason or "No menu items satisfy all requested hard constraints.", constraints=_constraint_summary(request))


def _validate_request(request: RecommendationRequest) -> None:
    if request.budget_minor is not None and (isinstance(request.budget_minor, bool) or request.budget_minor < 0):
        raise ValueError("budget_minor must be a non-negative integer.")
    if not 1 <= request.limit <= 50:
        raise ValueError("limit must be between 1 and 50.")
    if request.preferred_spice is not None and request.preferred_spice.casefold() not in {"unknown", "mild", "medium", "hot"}:
        raise ValueError("preferred_spice must be unknown, mild, medium, or hot.")


def _eligible_candidates(connection: sqlite3.Connection, request: RecommendationRequest) -> tuple[list[_Candidate], str | None]:
    rows = connection.execute("SELECT * FROM menu_items ORDER BY id").fetchall()
    candidates: list[_Candidate] = []
    unknown_sensitive = False
    for row in rows:
        item = dict(row)
        if not item["is_available"]:
            continue
        if request.budget_minor is not None and item["price"] > request.budget_minor:
            continue
        if request.categories and item["category"] not in request.categories:
            continue
        try:
            metadata = get_menu_metadata(connection, item["id"])
        except Exception:
            metadata = _unknown_metadata(item["id"])
        status = metadata["metadata_status"]
        if request.allergen_exclusions and status != "verified":
            unknown_sensitive = True
        if status == "synthetic" and not request.demonstration_mode:
            # Synthetic records are not presented as real recommendations by default.
            continue
        if request.dietary_requirements:
            values = set(_values(metadata["dietary"]))
            if metadata["dietary"]["status"] == "unknown" or not set(_norms(request.dietary_requirements)).issubset(values):
                unknown_sensitive = True
                continue
        if request.allergen_exclusions:
            allergens = metadata["allergens"]
            # Real allergy restrictions require restaurant-verified declarations. Synthetic
            # metadata is usable only in explicitly labeled demos and always carries a warning.
            if allergens["status"] == "unknown" or (status != "verified" and not request.demonstration_mode):
                unknown_sensitive = True
                continue
            if set(_norms(request.allergen_exclusions)) & set(_norms(_values(allergens))):
                continue
        ingredients = set(_norms(metadata.get("ingredients", [])))
        if set(_norms(request.ingredient_exclusions)) & ingredients:
            continue
        if request.pairing_reference is not None and not _has_pairing(connection, item["id"], request.pairing_reference):
            continue
        candidates.append(_Candidate(item, metadata))
    reason = "No candidates have adequate verified allergen metadata for this restriction." if unknown_sensitive and request.allergen_exclusions else None
    return candidates, reason


def _unknown_metadata(menu_item_id: int) -> dict[str, Any]:
    return {"menu_item_id": menu_item_id, "ingredients": [], "dietary": {"status": "unknown", "values": []}, "allergens": {"status": "unknown", "values": []}, "taste_tags": [], "texture_tags": [], "spice_level": "unknown", "metadata_status": "unknown", "provenance": "unknown"}


def _rank(candidate: _Candidate, request: RecommendationRequest) -> RecommendationResult:
    item, metadata = candidate.item, candidate.metadata
    text = " ".join([item["name"], item["description"], *_values(metadata.get("dietary", {})), *metadata.get("ingredients", []), *metadata.get("taste_tags", []), *metadata.get("texture_tags", [])])
    requested_tokens = _tokens(request.preference_text)
    lexical = _match(requested_tokens, _tokens(text)) if requested_tokens else 0.0
    taste = _match(_norms(request.taste_preferences), _norms(metadata.get("taste_tags", [])))
    texture = _match(_norms(request.texture_preferences), _norms(metadata.get("texture_tags", [])))
    ingredient = _match(_norms(request.ingredient_preferences), _norms(metadata.get("ingredients", [])))
    spice = 1.0 if request.preferred_spice and metadata.get("spice_level") == request.preferred_spice.casefold() else 0.0
    price = 1.0 if request.budget_minor is not None and item["price"] <= request.budget_minor else 0.0
    active = {"lexical": lexical, "taste": taste, "texture": texture, "ingredient": ingredient, "spice": spice, "price": price}
    requested_signals = {
        "lexical": bool(request.preference_text),
        "taste": bool(request.taste_preferences),
        "texture": bool(request.texture_preferences),
        "ingredient": bool(request.ingredient_preferences),
        "spice": bool(request.preferred_spice),
        "price": request.budget_minor is not None,
    }
    applicable = {name: value for name, value in active.items() if requested_signals[name]}
    if not applicable:
        applicable = {"lexical": 0.0}
    denominator = sum(WEIGHTS[name] for name in applicable)
    breakdown = {name: round(value, 4) for name, value in active.items() if name in applicable}
    score = round(sum(WEIGHTS[name] * value for name, value in applicable.items()) / denominator, 6)
    matched = tuple(sorted({tag for tag in (*metadata.get("taste_tags", []), *metadata.get("texture_tags", []), *metadata.get("ingredients", [])) if _norms([tag])[0] in set(_norms((*request.taste_preferences, *request.texture_preferences, *request.ingredient_preferences))) or _norms([tag])[0] in set(requested_tokens)}))
    return RecommendationResult(item["id"], item["name"], item["description"], item["price"], item["category"], bool(item["is_available"]), metadata, matched, score, breakdown)


def _sort_key(result: RecommendationResult) -> tuple[Any, ...]:
    return (-result.score, result.price_minor, result.name.casefold(), result.menu_item_id)


def _build_meal(ranked: list[RecommendationResult], request: RecommendationRequest) -> list[RecommendationResult]:
    by_course = {course: [item for item in ranked if item.category == course][:3] for course in request.requested_courses}
    if any(not values for values in by_course.values()):
        return []
    options = product(*(by_course[course] for course in request.requested_courses))
    valid = [combo for combo in options if len({item.menu_item_id for item in combo}) == len(combo) and (request.budget_minor is None or sum(item.price_minor for item in combo) <= request.budget_minor)]
    return list(min(valid, key=lambda combo: (-sum(item.score for item in combo), sum(item.price_minor for item in combo), tuple(item.menu_item_id for item in combo)))) if valid else []


def _has_pairing(connection: sqlite3.Connection, item_id: int, reference: int) -> bool:
    return connection.execute("SELECT 1 FROM menu_item_pairings WHERE (menu_item_id = ? AND paired_menu_item_id = ?) OR (menu_item_id = ? AND paired_menu_item_id = ?)", (item_id, reference, reference, item_id)).fetchone() is not None


def _values(value: Any) -> list[str]:
    return value.get("values", []) if isinstance(value, dict) else []


def _norms(values: Any) -> list[str]:
    return [" ".join(_tokens(str(value))) for value in values]


def _tokens(value: str) -> list[str]:
    return [token.casefold() for token in TOKEN_RE.findall(value)]


def _match(requested: list[str], available: list[str]) -> float:
    if not requested:
        return 0.0
    available_text = " ".join(available)
    exact = sum(1 for value in requested if value and value in available_text)
    return exact / len(requested)


def _constraint_summary(request: RecommendationRequest) -> dict[str, Any]:
    return {"budget_minor": request.budget_minor, "categories": request.categories, "dietary_requirements": request.dietary_requirements, "allergen_exclusions": request.allergen_exclusions, "demonstration_mode": request.demonstration_mode}
