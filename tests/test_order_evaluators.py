"""Focused deterministic coverage for LangGraph transactional evaluators."""

from __future__ import annotations

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evaluations"))

from order_evaluators import (  # noqa: E402
    confirmation_enforcement,
    database_side_effect_accuracy,
    duplicate_submission_prevention,
    overall_pass,
    workflow_behaviour_accuracy,
)


def test_approved_order_passes_transactional_checks():
    reference = {
        "expected_items": [{"name": "Test Risotto", "quantity": 1}],
        "expected_total_amount": 2100,
        "expected_initial_status": "awaiting_confirmation",
        "expected_final_status": "submitted",
        "expected_orders_after": 1,
    }
    outputs = {
        "requested_items": [{"name": "Test Risotto", "quantity": 1}],
        "total_amount": 2100,
        "initial_submission_status": "awaiting_confirmation",
        "submission_status": "submitted",
        "orders_after_initial": 0,
        "orders_after": 1,
        "action": "approve",
    }
    assert overall_pass(outputs, reference)["score"] == 1


def test_unconfirmed_write_and_duplicate_submission_fail():
    reference = {"expected_orders_after": 1, "expected_duplicate_prevented": True}
    outputs = {"orders_after_initial": 1, "orders_after": 2, "action": "approve_twice", "duplicate_resume_rejected": False}
    assert confirmation_enforcement(outputs, reference)["score"] == 0
    assert database_side_effect_accuracy(outputs, reference)["score"] == 0
    assert duplicate_submission_prevention(outputs, reference)["score"] == 0


def test_invalid_item_requires_clarification_without_a_write():
    reference = {
        "expected_items": [{"name": "Imaginary Soup", "quantity": 1}],
        "expected_initial_status": "running",
        "expected_final_status": "running",
        "expected_orders_after": 0,
        "expected_invalid_reason": "not found on the menu",
    }
    outputs = {
        "requested_items": [{"name": "Imaginary Soup", "quantity": 1}],
        "invalid_items": [{"name": "Imaginary Soup", "reason": "not found on the menu"}],
        "initial_submission_status": "running",
        "submission_status": "running",
        "orders_after_initial": 0,
        "orders_after": 0,
        "action": "none",
    }
    assert workflow_behaviour_accuracy(outputs, reference)["score"] == 1
    assert overall_pass(outputs, reference)["score"] == 1
