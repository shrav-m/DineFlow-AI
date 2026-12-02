"""Regression coverage for custom components loaded by the separate LangFlow environment."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LANGFLOW_PYTHON = ROOT / ".venv-langflow" / "Scripts" / "python.exe"


def _component_probe(source_name: str, expression: str) -> object:
    code = f"""
import importlib.util
import json
import sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('component', Path(r'{ROOT / 'flows' / 'components' / source_name}'))
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
print(json.dumps({expression}, ensure_ascii=True))
"""
    completed = subprocess.run(
        [str(LANGFLOW_PYTHON), "-c", code],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(completed.stdout)


def test_intent_guard_handles_variations_and_preserves_menu_or_mixed_requests():
    cases = [
        "HI!!!",
        "Hello there",
        "Good evening.",
        "Thanks!",
        "Thanks for your help",
        "Please cancel my reservation",
        "Can you explain weather patterns?",
        "What desserts are available?",
        "Can I order a Lemon Tart and what does it cost?",
        "Lemon Tart",
    ]
    decisions = _component_probe(
        "intent_guard.py",
        f"[module.classify_intent(value).route for value in {cases!r}]",
    )
    assert decisions == ["handled", "handled", "handled", "handled", "handled", "handled", "handled", "menu", "mixed", "menu"]


def test_query_menu_transport_omits_blank_boolean_and_preserves_false():
    expression = """[
module.QueryMenuTool._params(type('Tool', (), {
    'max_price_inclusive': value, 'availability': 'available', 'query': '', 'category': '',
    'min_price': '', 'max_price': '', 'sort_by': '', 'limit': '',
})()) for value in ['', 'false', 'true']
]"""
    params = _component_probe("query_menu_tool.py", expression)
    assert params == [
        {"availability": "available"},
        {"max_price_inclusive": "false", "availability": "available"},
        {"max_price_inclusive": "true", "availability": "available"},
    ]


def test_query_menu_validator_enforces_generic_budget_category_and_boundary_constraints():
    expression = """[
module.validate_query_arguments({'category': 'Desserts', 'availability': 'available', 'max_price': '9', 'max_price_inclusive': 'false'}, 'Recommend a dessert under Rs. 9.'),
module.validate_query_arguments({'category': 'Desserts', 'availability': 'available', 'min_price': '9', 'max_price_inclusive': 'false'}, 'Recommend a dessert under Rs. 9.'),
module.validate_query_arguments({'category': 'Desserts', 'availability': 'available', 'max_price': '9', 'max_price_inclusive': 'true'}, 'Recommend a dessert up to Rs. 9.'),
module.validate_query_arguments({'category': 'Desserts', 'availability': 'available', 'max_price': '9', 'max_price_inclusive': 'false'}, 'Recommend a dessert up to Rs. 9.')
]"""
    validated = _component_probe("query_menu_tool.py", expression)
    assert validated[0] == [{"category": "Desserts", "availability": "available", "max_price": "9", "max_price_inclusive": False}, []]
    assert validated[1][1]
    assert validated[2][1] == []
    assert validated[3][1]


def test_menu_result_renderer_uses_only_canonical_items_and_handles_empty_or_errors():
    expression = """[
module.render_menu_result({'status': 'success', 'items': [{'name': 'Any Item', 'price_display': 'Rs. 1.25', 'description': 'Canonical'}]}),
module.render_menu_result({'status': 'success', 'items': []}),
module.render_menu_result({'status': 'error'}),
module.render_menu_result({'status': 'success', 'items': [{'name': 'Invented'}]})
]"""
    results = _component_probe("menu_result_renderer.py", expression)
    assert results[0] == "Matching menu items:\n- Any Item — Rs. 1.25 — Canonical"
    assert results[1] == "No matching menu items were found."
    assert results[2] == "Menu information could not be retrieved. Please try again."
    assert results[3] == "Menu information could not be retrieved. Please try again."


def test_grounded_agent_renderer_rejects_hallucinated_prose_and_uses_price_display_verbatim():
    expression = """[
module.render_query_result('{"status":"success","items":[{"name":"Canonical Dish","price_display":"Rs. 12.34","description":"Exact detail"}]}'),
module.render_query_result('{"status":"success","items":[]}'),
module.render_query_result('{"status":"error"}'),
module.render_query_result('{"status":"rejected"}')
]"""
    results = _component_probe("grounded_menu_agent.py", expression)
    assert results == [
        "Matching menu items:\n- Canonical Dish — Rs. 12.34 — Exact detail",
        "No matching menu items were found.",
        "Menu information could not be retrieved. Please try again.",
        "I could not retrieve menu information because the requested filters were invalid. Please try again.",
    ]
