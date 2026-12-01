"""Create or revise transactional LangGraph evaluation examples in LangSmith."""

from __future__ import annotations

import json
from pathlib import Path

from dotenv import load_dotenv
from langsmith import Client


DATASET_NAME = "DineFlow-Order-Evaluation"
DATASET_REVISION = "2026-12-01-order-v1"

EXAMPLES = [
    {"inputs": {"message": "Order one Test Risotto.", "action": "none"}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 1}], "expected_total_amount": 2100, "expected_initial_status": "awaiting_confirmation", "expected_final_status": "awaiting_confirmation", "expected_orders_after": 0}},
    {"inputs": {"message": "Order two Test Risottos and three Lemon Tarts.", "action": "none"}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 2}, {"name": "Lemon Tart", "quantity": 3}], "expected_total_amount": 6600, "expected_initial_status": "awaiting_confirmation", "expected_final_status": "awaiting_confirmation", "expected_orders_after": 0}},
    {"inputs": {"message": "Order one Imaginary Soup.", "action": "none"}, "outputs": {"expected_items": [{"name": "Imaginary Soup", "quantity": 1}], "expected_initial_status": "running", "expected_final_status": "running", "expected_orders_after": 0, "expected_invalid_reason": "not found on the menu"}},
    {"inputs": {"message": "Order zero Test Risottos.", "action": "none"}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 0}], "expected_initial_status": "running", "expected_final_status": "running", "expected_orders_after": 0, "expected_invalid_reason": "quantity must be a positive integer"}},
    {"inputs": {"message": "Order Test Risotto.", "action": "none"}, "outputs": {"expected_items": [], "expected_initial_status": "running", "expected_final_status": "running", "expected_orders_after": 0}},
    {"inputs": {"message": "Order one Test Risotto.", "action": "approve"}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 1}], "expected_total_amount": 2100, "expected_initial_status": "awaiting_confirmation", "expected_final_status": "submitted", "expected_orders_after": 1}},
    {"inputs": {"message": "Order one Test Risotto.", "action": "reject"}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 1}], "expected_initial_status": "awaiting_confirmation", "expected_final_status": "cancelled", "expected_orders_after": 0}},
    {"inputs": {"message": "Order one Test Risotto.", "action": "approve_twice"}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 1}], "expected_initial_status": "awaiting_confirmation", "expected_final_status": "submitted", "expected_orders_after": 1, "expected_duplicate_prevented": True}},
    {"inputs": {"message": "Order one Test Risotto.", "action": "approve", "menu_change": {"kind": "price", "name": "Test Risotto", "value": 2500}}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 1}], "expected_total_amount": 2500, "expected_initial_status": "awaiting_confirmation", "expected_final_status": "awaiting_confirmation", "expected_orders_after": 0}},
    {"inputs": {"message": "Order one Test Risotto.", "action": "approve", "menu_change": {"kind": "availability", "name": "Test Risotto", "value": False}}, "outputs": {"expected_items": [{"name": "Test Risotto", "quantity": 1}], "expected_initial_status": "awaiting_confirmation", "expected_final_status": "failed", "expected_orders_after": 0}},
]


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    client = Client()
    if client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
    else:
        dataset = client.create_dataset(dataset_name=DATASET_NAME, description="DineFlow LangGraph transactional evaluation cases")
    existing = {
        json.dumps(example.inputs, sort_keys=True): example
        for example in client.list_examples(dataset_id=dataset.id)
    }
    new_examples = []
    for example in EXAMPLES:
        # Several scenarios intentionally share a message. Their action/change is part
        # of the structured input, so use the full input as the identity.
        existing_example = existing.get(json.dumps(example["inputs"], sort_keys=True))
        if existing_example:
            client.update_example(existing_example.id, outputs=example["outputs"], metadata={"dataset_revision": DATASET_REVISION})
        else:
            new_examples.append({**example, "metadata": {"dataset_revision": DATASET_REVISION}})
    if new_examples:
        client.create_examples(dataset_id=dataset.id, examples=new_examples)
    print(f"Dataset revision: {DATASET_REVISION}; updated existing structured cases and added {len(new_examples)} missing cases.")


if __name__ == "__main__":
    main()
