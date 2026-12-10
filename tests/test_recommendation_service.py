from __future__ import annotations

from dataclasses import replace

import pytest

from dineflow.db import get_connection
from dineflow.menu_service import add_menu_item, change_item_availability
from dineflow.recommendation_service import RecommendationRequest, recommend
from dineflow.seed import seed_menu


@pytest.fixture
def seeded_path(database_path):
    seed_menu(database_path)
    return database_path


def run(path, request):
    with get_connection(path) as connection:
        return recommend(connection, request)


def demo(**changes):
    return RecommendationRequest(demonstration_mode=True, **changes)


def test_available_items_and_canonical_fields(seeded_path):
    result = run(seeded_path, demo(limit=3))
    assert result.status == "ok"
    assert len(result.results) == 3
    item = result.results[0]
    assert item.menu_item_id and item.name and item.description
    assert item.price_minor > 0 and item.is_available is True
    assert item.metadata["provenance"] == "synthetic_demo"
    assert isinstance(item.score_breakdown, dict)


def test_unavailable_and_budget_boundaries_are_hard_constraints(seeded_path):
    with get_connection(seeded_path) as connection:
        change_item_availability(connection, 1, False)
    unavailable = run(seeded_path, demo(preference_text="scallops"))
    assert all(item.menu_item_id != 1 for item in unavailable.results)
    exact = run(seeded_path, demo(budget_minor=800, categories=("Desserts",), limit=10))
    assert all(item.price_minor <= 800 for item in exact.results)
    assert any(item.name == "Lemon Tart" for item in exact.results)


def test_dietary_filter_and_unknown_metadata(seeded_path):
    vegetarian = run(seeded_path, demo(dietary_requirements=("vegetarian",), limit=20))
    assert vegetarian.results
    assert all("vegetarian" in item.metadata["dietary"]["values"] for item in vegetarian.results)
    unknown = run(seeded_path, demo(dietary_requirements=("vegan",), limit=20))
    assert all(item.metadata["dietary"]["status"] != "unknown" for item in unknown.results)


def test_allergen_safety_requires_verified_metadata(seeded_path):
    strict = run(seeded_path, RecommendationRequest(allergen_exclusions=("dairy",)))
    assert strict.status == "no_match"
    assert "verified allergen" in strict.message
    demonstration = run(seeded_path, demo(allergen_exclusions=("dairy",), limit=20))
    assert all("dairy" not in item.metadata["allergens"]["values"] for item in demonstration.results)
    assert "not allergy-safe" in demonstration.message


def test_ingredient_exclusions_and_preferences(seeded_path):
    result = run(seeded_path, demo(ingredient_exclusions=("mushrooms",), ingredient_preferences=("lemon",), limit=20))
    assert all("mushrooms" not in item.metadata["ingredients"] for item in result.results)
    assert result.results[0].name == "Lemon Tart"


def test_taste_texture_spice_and_lexical_matching_are_deterministic(seeded_path):
    request = demo(preference_text="earthy mushroom", taste_preferences=("earthy",), texture_preferences=("creamy",), preferred_spice="mild", limit=3)
    first = run(seeded_path, request)
    second = run(seeded_path, request)
    assert [item.menu_item_id for item in first.results] == [item.menu_item_id for item in second.results]
    assert first.results[0].name in {"Wild Mushroom Risotto", "Truffle Mushroom Tart"}
    assert first.results[0].score_breakdown["lexical"] > 0
    assert "earthy" in first.results[0].matched_preferences


def test_pairing_reference_filters_to_explicit_relationships(seeded_path):
    with get_connection(seeded_path) as connection:
        scallops_id = connection.execute("SELECT id FROM menu_items WHERE name='Seared Scallops'").fetchone()[0]
    result = run(seeded_path, demo(pairing_reference=scallops_id, limit=20))
    assert result.results
    assert all(item.name == "Pan-Roasted Sea Bass" for item in result.results)


def test_multi_course_meal_enforces_total_budget(seeded_path):
    meal = run(seeded_path, demo(requested_courses=("Starters", "Main Courses", "Desserts"), budget_minor=5000, limit=5))
    assert meal.status == "ok"
    assert [item.category for item in meal.meal] == ["Starters", "Main Courses", "Desserts"]
    assert meal.meal_total_minor is not None and meal.meal_total_minor <= 5000
    too_low = run(seeded_path, demo(requested_courses=("Starters", "Main Courses", "Desserts"), budget_minor=1000))
    assert too_low.status == "no_match"


def test_no_match_does_not_relax_constraints_or_mutate_database(seeded_path):
    with get_connection(seeded_path) as connection:
        before = connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        result = recommend(connection, demo(categories=("Main Courses",), budget_minor=1, limit=5))
        after = connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    assert result.status == "no_match"
    assert before == after == 0


def test_legacy_item_without_metadata_is_unknown_and_not_used_for_sensitive_requests(seeded_path):
    with get_connection(seeded_path) as connection:
        legacy = add_menu_item(connection, name="Legacy Dish", description="A legacy dish", category="Starters", price=500)
        broad = recommend(connection, demo(preference_text="legacy", limit=20))
        sensitive = recommend(connection, demo(dietary_requirements=("vegetarian",), limit=20))
    assert all(item.menu_item_id != legacy["id"] for item in sensitive.results)
    assert broad.status == "ok" or broad.status == "no_match"
