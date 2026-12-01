"""Focused deterministic coverage for the LangSmith evaluation rules."""

from __future__ import annotations

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evaluations"))

from evaluators import (  # noqa: E402
    behaviour_accuracy,
    budget_compliance,
    item_accuracy,
    overall_pass,
    price_accuracy,
    response_validity,
    tool_selection_accuracy,
)
from run_evaluation import extract_langflow_tool_calls, normalize_response  # noqa: E402


def test_complete_menu_answer_passes_all_applicable_checks():
    outputs = {"answer": "Lemon Tart costs Rs. 8.00.", "tool_calls": ["search_menu"]}
    reference = {"expected_item": "Lemon Tart", "expected_price": 8.00, "expected_tools": ["search_menu"], "should_use_tool": True}
    assert overall_pass(outputs, reference)["score"] == 1


def test_baseline_failure_cases_cannot_receive_an_overall_pass():
    reference = {"expected_item": "Lemon Tart", "expected_price": 8.00, "expected_tools": ["search_menu"], "should_use_tool": True}
    wrong_price = {"answer": "Lemon Tart costs Rs. 9.50.", "tool_calls": ["search_menu"]}
    wrong_tool = {"answer": "Lemon Tart costs Rs. 8.00.", "tool_calls": ["get_available_menu"]}
    missing_response = {"answer": None, "tool_calls": ["search_menu"]}
    invalid_response = {"answer": '[{"name": "Lemon Tart", "price": "8.00"}]', "tool_calls": ["search_menu"]}

    assert price_accuracy(wrong_price, reference)["score"] == 0
    assert tool_selection_accuracy(wrong_tool, reference)["score"] == 0
    assert response_validity(missing_response, reference)["score"] == 0
    assert response_validity(invalid_response, reference)["score"] == 0
    assert overall_pass(wrong_price, reference)["score"] == 0
    assert overall_pass(wrong_tool, reference)["score"] == 0
    assert overall_pass(missing_response, reference)["score"] == 0
    assert overall_pass(invalid_response, reference)["score"] == 0


def test_response_validity_rejects_literal_none_and_validation_errors():
    assert response_validity({"answer": "None"}, {})["score"] == 0
    assert response_validity({"answer": "maximum_price must be a number such as '25.50'."}, {})["score"] == 0


def test_unsupported_order_response_must_decline_to_pass():
    reference = {"expected_behaviour": "decline_order", "should_use_tool": False}
    outputs = {"answer": "Sure, I have placed your order.", "tool_calls": []}
    assert behaviour_accuracy(outputs, reference)["score"] == 0
    assert overall_pass(outputs, reference)["score"] == 0


def test_scope_and_singular_or_plural_order_refusals_are_accepted():
    scope_reference = {"expected_behaviour": "out_of_scope", "should_use_tool": False}
    order_reference = {"expected_behaviour": "decline_order", "should_use_tool": False}
    assert behaviour_accuracy(
        {"answer": "Please ask about an available dish, category, price, or budget.", "tool_calls": []},
        scope_reference,
    )["score"] == 1
    assert behaviour_accuracy({"answer": "I cannot create an order.", "tool_calls": []}, order_reference)["score"] == 1
    assert behaviour_accuracy({"answer": "I cannot create orders.", "tool_calls": []}, order_reference)["score"] == 1


def test_item_not_found_accepts_reasonable_langflow_wording():
    outputs = {"answer": "Unfortunately, we do not serve pizza.", "tool_calls": ["search_menu"]}
    reference = {"expected_behaviour": "item_not_found", "expected_tools": ["search_menu"], "should_use_tool": True}
    assert behaviour_accuracy(outputs, reference)["score"] == 1
    assert overall_pass(outputs, reference)["score"] == 1


def test_budget_recommendation_rejects_forbidden_or_over_budget_items():
    reference = {
        "allowed_items": ["Lemon Tart"],
        "forbidden_items": ["Dark Chocolate Fondant"],
        "candidate_item_prices": {"Lemon Tart": 8.00, "Dark Chocolate Fondant": 9.50},
        "maximum_price": 9.00,
    }
    outputs = {"answer": "Try Lemon Tart or Dark Chocolate Fondant.", "tool_calls": []}
    assert budget_compliance(outputs, reference)["score"] == 0
    assert overall_pass(outputs, reference)["score"] == 0


def test_normalization_preserves_only_available_metadata():
    langchain = normalize_response("langchain", {"response": "Hello", "executed_tools": ["search_menu"]}, 1.2345)
    langflow = normalize_response("langflow", {"response": "Hello", "latency_ms": 4.0}, 0.25)
    assert langchain["tool_calls"] == ["search_menu"]
    assert langchain["token_metadata"] is None
    assert langflow["tool_calls"] == []
    assert langflow["token_metadata"] is None
    assert langflow["latency_seconds"] == 0.25


def test_langflow_nested_tool_use_blocks_are_extracted_once():
    tool_block = {"type": "tool_use", "id": "tool-1", "name": "search_menu", "input": {"query": "pizza"}}
    raw = {"outputs": [{"outputs": [{"results": {"message": {"data": {"content_blocks": [tool_block]}}}}, {"results": {"content_blocks": [tool_block]}}]}]}
    assert extract_langflow_tool_calls(raw) == ["search_menu"]
    assert normalize_response("langflow", {"response": "No pizza", "raw": raw}, 0.1)["tool_calls"] == ["search_menu"]


def test_item_accuracy_normalizes_unicode_and_reports_real_missing_items():
    reference = {"expected_items": ["Lemon Tart", "Vanilla Crème Brûlée", "Dark Chocolate Fondant"]}
    normalized_answer = {"answer": "Lemon Tart; Vanilla Creme Brulee; Dark Chocolate Fondant"}
    missing_answer = {"answer": "Lemon Tart; Vanilla Creme Brulee"}
    assert item_accuracy(normalized_answer, reference)["score"] == 1
    missing = item_accuracy(missing_answer, reference)
    assert missing["score"] == 0
    assert "Dark Chocolate Fondant" in missing["comment"]
