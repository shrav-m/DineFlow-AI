"""Idempotent sample menu and recommendation metadata seeding command."""

from __future__ import annotations

import os
from pathlib import Path

from dineflow.db import get_connection, initialize_database
from dineflow.recommendation_metadata import seed_demo_metadata


SAMPLE_MENU = [
    ("Seared Scallops", "Cauliflower purée, brown butter, capers", "Starters", 1450),
    ("Truffle Mushroom Tart", "Wild mushrooms, goat cheese, herb salad", "Starters", 1250),
    ("Beetroot Carpaccio", "Whipped feta, pistachio, citrus", "Starters", 1050),
    ("Lobster Bisque", "Brandy cream and chive oil", "Starters", 1350),
    ("Herb-Crusted Lamb", "Potato fondant, seasonal greens, jus", "Main Courses", 2850),
    ("Pan-Roasted Sea Bass", "Fennel, saffron potatoes, shellfish sauce", "Main Courses", 2650),
    ("Wild Mushroom Risotto", "Aged parmesan and truffle", "Main Courses", 2100),
    ("Filet Mignon", "Pommes purée, asparagus, red wine reduction", "Main Courses", 3250),
    ("Duck Confit", "Beluga lentils, cherry glaze, baby carrots", "Main Courses", 2550),
    ("Dark Chocolate Fondant", "Vanilla bean ice cream", "Desserts", 950),
    ("Vanilla Crème Brûlée", "Seasonal berry compote", "Desserts", 850),
    ("Lemon Tart", "Italian meringue and raspberry coulis", "Desserts", 800),
    ("Sparkling Water", "750 ml bottle", "Beverages", 450),
    ("Sommelier's Red Selection", "Glass of featured red wine", "Beverages", 1100),
    ("Single-Origin Espresso", "Freshly pulled double espresso", "Beverages", 350),
]

_SYNTHETIC = {"metadata_status": "synthetic", "provenance": "synthetic_demo"}


DEMO_RECOMMENDATION_METADATA = [
    ("Seared Scallops", {**_SYNTHETIC, "ingredients": ["scallops", "cauliflower", "butter", "capers"], "dietary": {"status": "synthetic", "values": ["pescatarian"]}, "allergens": {"status": "synthetic", "values": ["molluscs", "dairy"]}, "taste_tags": ["savory", "briny"], "texture_tags": ["tender", "creamy"], "spice_level": "mild"}, ["Pan-Roasted Sea Bass"]),
    ("Truffle Mushroom Tart", {**_SYNTHETIC, "ingredients": ["mushrooms", "goat cheese", "herbs"], "dietary": {"status": "synthetic", "values": ["vegetarian"]}, "allergens": {"status": "synthetic", "values": ["dairy", "gluten"]}, "taste_tags": ["earthy", "umami"], "texture_tags": ["flaky", "creamy"], "spice_level": "mild"}, ["Wild Mushroom Risotto"]),
    ("Beetroot Carpaccio", {**_SYNTHETIC, "ingredients": ["beetroot", "feta", "pistachio", "citrus"], "dietary": {"status": "synthetic", "values": ["vegetarian"]}, "allergens": {"status": "synthetic", "values": ["dairy", "tree_nuts"]}, "taste_tags": ["fresh", "citrusy"], "texture_tags": ["crisp", "creamy"], "spice_level": "mild"}, ["Lemon Tart"]),
    ("Lobster Bisque", {**_SYNTHETIC, "ingredients": ["lobster", "cream", "brandy", "chive"], "dietary": {"status": "synthetic", "values": ["pescatarian"]}, "allergens": {"status": "synthetic", "values": ["crustaceans", "dairy"]}, "taste_tags": ["rich", "savory"], "texture_tags": ["silky"], "spice_level": "mild"}, ["Pan-Roasted Sea Bass"]),
    ("Herb-Crusted Lamb", {**_SYNTHETIC, "ingredients": ["lamb", "potato", "greens", "herbs"], "dietary": {"status": "synthetic", "values": ["omnivore"]}, "allergens": {"status": "unknown", "values": []}, "taste_tags": ["savory", "herbaceous"], "texture_tags": ["tender", "crisp"], "spice_level": "mild"}, ["Sommelier's Red Selection"]),
    ("Pan-Roasted Sea Bass", {**_SYNTHETIC, "ingredients": ["sea bass", "fennel", "saffron", "potato", "shellfish sauce"], "dietary": {"status": "synthetic", "values": ["pescatarian"]}, "allergens": {"status": "synthetic", "values": ["fish", "shellfish"]}, "taste_tags": ["delicate", "savory"], "texture_tags": ["flaky", "tender"], "spice_level": "mild"}, ["Seared Scallops"]),
    ("Wild Mushroom Risotto", {**_SYNTHETIC, "ingredients": ["mushrooms", "parmesan", "truffle", "rice"], "dietary": {"status": "synthetic", "values": ["vegetarian"]}, "allergens": {"status": "synthetic", "values": ["dairy"]}, "taste_tags": ["earthy", "umami"], "texture_tags": ["creamy"], "spice_level": "mild"}, ["Truffle Mushroom Tart"]),
    ("Filet Mignon", {**_SYNTHETIC, "ingredients": ["beef", "potato", "asparagus", "red wine"], "dietary": {"status": "synthetic", "values": ["omnivore"]}, "allergens": {"status": "unknown", "values": []}, "taste_tags": ["savory", "rich"], "texture_tags": ["tender", "creamy"], "spice_level": "mild"}, ["Sommelier's Red Selection"]),
    ("Duck Confit", {**_SYNTHETIC, "ingredients": ["duck", "lentils", "cherry", "carrots"], "dietary": {"status": "synthetic", "values": ["omnivore"]}, "allergens": {"status": "unknown", "values": []}, "taste_tags": ["savory", "fruity"], "texture_tags": ["tender"], "spice_level": "mild"}, ["Sommelier's Red Selection"]),
    ("Dark Chocolate Fondant", {**_SYNTHETIC, "ingredients": ["dark chocolate", "vanilla", "ice cream"], "dietary": {"status": "synthetic", "values": ["vegetarian"]}, "allergens": {"status": "synthetic", "values": ["dairy", "eggs", "gluten"]}, "taste_tags": ["chocolate", "sweet"], "texture_tags": ["molten", "creamy"], "spice_level": "mild"}, ["Single-Origin Espresso"]),
    ("Vanilla Crème Brûlée", {**_SYNTHETIC, "ingredients": ["cream", "vanilla", "eggs", "berries"], "dietary": {"status": "synthetic", "values": ["vegetarian"]}, "allergens": {"status": "synthetic", "values": ["dairy", "eggs"]}, "taste_tags": ["vanilla", "sweet"], "texture_tags": ["creamy", "crisp"], "spice_level": "mild"}, ["Single-Origin Espresso"]),
    ("Lemon Tart", {**_SYNTHETIC, "ingredients": ["lemon", "eggs", "wheat", "raspberry"], "dietary": {"status": "synthetic", "values": ["vegetarian"]}, "allergens": {"status": "synthetic", "values": ["eggs", "gluten"]}, "taste_tags": ["citrusy", "bright", "sweet"], "texture_tags": ["creamy", "flaky"], "spice_level": "mild"}, ["Sparkling Water"]),
    ("Sparkling Water", {**_SYNTHETIC, "ingredients": ["water", "carbonation"], "dietary": {"status": "unknown", "values": []}, "allergens": {"status": "unknown", "values": []}, "taste_tags": ["clean", "refreshing"], "texture_tags": ["effervescent"], "spice_level": "unknown"}, ["Beetroot Carpaccio"]),
    ("Sommelier's Red Selection", {**_SYNTHETIC, "ingredients": ["red wine"], "dietary": {"status": "unknown", "values": []}, "allergens": {"status": "unknown", "values": []}, "taste_tags": ["fruity", "dry"], "texture_tags": ["smooth"], "spice_level": "unknown"}, ["Herb-Crusted Lamb"]),
    ("Single-Origin Espresso", {**_SYNTHETIC, "ingredients": ["coffee"], "dietary": {"status": "synthetic", "values": ["vegan"]}, "allergens": {"status": "unknown", "values": []}, "taste_tags": ["roasted", "intense"], "texture_tags": ["smooth"], "spice_level": "unknown"}, ["Dark Chocolate Fondant"]),
]


def seed_menu(database_path: str | Path) -> None:
    initialize_database(database_path)
    with get_connection(database_path) as connection:
        connection.executemany(
            """INSERT INTO menu_items (name, description, category, price, is_available)
            VALUES (?, ?, ?, ?, 1) ON CONFLICT(name) DO NOTHING""", SAMPLE_MENU,
        )
        seed_demo_metadata(connection, DEMO_RECOMMENDATION_METADATA)


if __name__ == "__main__":
    seed_menu(os.getenv("DINEFLOW_DATABASE_PATH", "data/dineflow.sqlite3"))
