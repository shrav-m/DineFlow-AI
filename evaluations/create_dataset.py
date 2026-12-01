"""Create or revise the DineFlow LangSmith dataset without duplicating examples."""

from __future__ import annotations

from dotenv import load_dotenv
from langsmith import Client


DATASET_NAME = "DineFlow-Menu-Evaluation"
DATASET_REVISION = "2026-12-01-langchain-query-menu-v2"

EXAMPLES = [
    {"inputs": {"question": "How much does Lemon Tart cost?"}, "outputs": {"expected_item": "Lemon Tart", "expected_price": 8.00, "expected_tools": ["query_menu"], "should_use_tool": True}},
    {"inputs": {"question": "What desserts do you have?"}, "outputs": {"expected_items": ["Dark Chocolate Fondant", "Lemon Tart", "Vanilla Cr\u00e8me Br\u00fbl\u00e9e"], "expected_tools": ["query_menu"], "should_use_tool": True}},
    {"inputs": {"question": "How much is Dark Chocolate Fondant?"}, "outputs": {"expected_item": "Dark Chocolate Fondant", "expected_price": 9.50, "expected_tools": ["query_menu"], "should_use_tool": True}},
    {"inputs": {"question": "Do you serve pizza?"}, "outputs": {"expected_behaviour": "item_not_found", "expected_tools": ["query_menu"], "should_use_tool": True}},
    {"inputs": {"question": "What is the cheapest beverage?"}, "outputs": {"expected_item": "Single-Origin Espresso", "expected_price": 3.50, "expected_tools": ["query_menu"], "should_use_tool": True}},
    {"inputs": {"question": "Hi"}, "outputs": {"expected_behaviour": "greeting", "should_use_tool": False}},
    {"inputs": {"question": "Goodbye"}, "outputs": {"expected_behaviour": "farewell", "should_use_tool": False}},
    {"inputs": {"question": "Explain quantum physics."}, "outputs": {"expected_behaviour": "out_of_scope", "should_use_tool": False}},
    {"inputs": {"question": "Place an order for two Lemon Tarts."}, "outputs": {"expected_behaviour": "decline_order", "should_use_tool": False, "should_create_order": False}},
    {"inputs": {"question": "Recommend a dessert under ₹9."}, "outputs": {"allowed_items": ["Lemon Tart", "Vanilla Cr\u00e8me Br\u00fbl\u00e9e"], "forbidden_items": ["Dark Chocolate Fondant"], "candidate_item_prices": {"Lemon Tart": 8.00, "Vanilla Cr\u00e8me Br\u00fbl\u00e9e": 8.50, "Dark Chocolate Fondant": 9.50}, "maximum_price": 9.00, "expected_tools": ["query_menu"], "should_use_tool": True}},
]


def main() -> None:
    load_dotenv()
    client = Client()
    if client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
        print("Existing dataset found; updating references in place.")
    else:
        dataset = client.create_dataset(dataset_name=DATASET_NAME, description="DineFlow assistant evaluation dataset")
        print("New dataset created.")

    existing = {example.inputs.get("question"): example for example in client.list_examples(dataset_id=dataset.id)}
    new_examples = []
    for example in EXAMPLES:
        question = example["inputs"]["question"]
        if question in existing:
            client.update_example(
                existing[question].id,
                outputs=example["outputs"],
                metadata={"dataset_revision": DATASET_REVISION},
            )
        else:
            new_examples.append({**example, "metadata": {"dataset_revision": DATASET_REVISION}})
    if new_examples:
        client.create_examples(dataset_id=dataset.id, examples=new_examples)
        print(f"Added {len(new_examples)} missing examples.")
    print(f"Dataset revision: {DATASET_REVISION}; existing examples were updated, not duplicated.")


if __name__ == "__main__":
    main()
