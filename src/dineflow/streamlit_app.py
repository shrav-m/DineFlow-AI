"""Functional Streamlit interface using the same deterministic services as the API."""

from __future__ import annotations

import os
import uuid

import streamlit as st

from dineflow.assistant_service import AssistantError, RestaurantAssistant
from dineflow.db import get_connection, initialize_database
from dineflow.errors import NotFoundError, ValidationError
from dineflow.graph_service import GraphAssistantError, RestaurantGraphAssistant
from dineflow.langflow_service import LangFlowError, LangFlowService
from dineflow.menu_service import add_menu_item, get_all_menu_items, get_available_menu_items, update_menu_item
from dineflow.order_service import (
    STATUS_TRANSITIONS,
    create_order,
    get_all_orders,
    update_order_status,
    validate_selected_menu_items,
)


DATABASE_PATH = os.getenv("DINEFLOW_DATABASE_PATH", "data/dineflow.sqlite3")
initialize_database(DATABASE_PATH)


def format_money(amount: int) -> str:
    return f"Rs. {amount / 100:,.2f}"


def menu_page() -> None:
    st.header("Menu")
    with get_connection(DATABASE_PATH) as db:
        for item in get_available_menu_items(db):
            st.subheader(f"{item['name']} - {format_money(item['price'])}")
            st.caption(item["category"])
            st.write(item["description"])


def order_page() -> None:
    st.header("Create Order")
    with get_connection(DATABASE_PATH) as db:
        menu = get_available_menu_items(db)
    if not menu:
        st.info("No menu items are currently available.")
        return
    channel = st.selectbox("Ordering channel", ["waiter", "qr", "phone"])
    table_number = "" if channel == "phone" else st.text_input("Table number")
    selected: list[dict] = []
    for item in menu:
        quantity = st.number_input(
            f"{item['name']} ({format_money(item['price'])})",
            min_value=0,
            step=1,
            key=f"quantity-{item['id']}",
        )
        if quantity:
            selected.append({"menu_item_id": item["id"], "quantity": int(quantity)})
    with get_connection(DATABASE_PATH) as db:
        try:
            preview = validate_selected_menu_items(db, selected) if selected else []
        except ValidationError as error:
            st.error(str(error))
            preview = []
    st.metric("Order total", format_money(sum(line["line_total"] for line in preview)))
    confirmed = st.checkbox("I confirm this order and its total")
    if st.button("Submit order", type="primary"):
        try:
            with get_connection(DATABASE_PATH) as db:
                order = create_order(
                    db, channel=channel, table_number=table_number or None,
                    items=selected, confirmed=confirmed,
                )
            st.success(f"Order #{order['id']} submitted.")
        except ValidationError as error:
            st.error(str(error))


def assistant_page() -> None:
    st.header("Customer Assistant")
    st.caption("Ask about currently available dishes, categories, descriptions, or prices.")
    if "chat_history" not in st.session_state:
        st.session_state.chat_history = []
    if "chat_debug" not in st.session_state:
        st.session_state.chat_debug = []
    if st.button("Clear conversation"):
        st.session_state.chat_history = []
        st.session_state.chat_debug = []
        st.rerun()
    for turn in st.session_state.chat_history:
        with st.chat_message(turn["role"]):
            st.write(turn["content"])
    if prompt := st.chat_input("For example: What starters are available?"):
        st.session_state.chat_history.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.write(prompt)
        try:
            with st.spinner("Checking the menu..."):
                answer = RestaurantAssistant(DATABASE_PATH).ask(prompt, st.session_state.chat_history[:-1][-10:])
        except AssistantError as error:
            answer = {"response": str(error), "executed_tools": [], "tool_results": []}
        st.session_state.chat_history.append({"role": "assistant", "content": answer["response"]})
        st.session_state.chat_debug.append(answer)
        with st.chat_message("assistant"):
            st.write(answer["response"])
    with st.expander("Developer/debug panel"):
        st.caption("Tool calls and canonical results from the most recent assistant turn.")
        if st.session_state.chat_debug:
            latest = st.session_state.chat_debug[-1]
            st.write("Executed tools:", latest["executed_tools"] or "None")
            st.json(latest["tool_results"])
        else:
            st.info("Ask a question to inspect tool activity.")


def graph_assistant_page() -> None:
    st.header("LangGraph Assistant")
    st.caption("Compare explicit graph routing with the LangChain assistant, including real confirmation pauses.")
    if "graph_history" not in st.session_state:
        st.session_state.graph_history = []
    if "graph_runs" not in st.session_state:
        st.session_state.graph_runs = []
    if "graph_assistant" not in st.session_state:
        st.session_state.graph_assistant = RestaurantGraphAssistant(DATABASE_PATH)
    if "graph_thread_id" not in st.session_state:
        st.session_state.graph_thread_id = uuid.uuid4().hex
    graph_assistant: RestaurantGraphAssistant = st.session_state.graph_assistant
    st.caption(f"Workflow thread: `{st.session_state.graph_thread_id}`")
    restore_id = st.text_input("Resume existing thread ID", key="graph-restore-id")
    if st.button("Restore Thread") and restore_id:
        try:
            restored = graph_assistant.get_state(restore_id)
            st.session_state.graph_thread_id = restore_id
            st.session_state.graph_history = restored.get("conversation_messages", [])
            st.session_state.graph_runs = [restored]
            st.rerun()
        except GraphAssistantError as error:
            st.error(str(error))
    with st.expander("Graph visualization"):
        st.code(graph_assistant.mermaid(), language="mermaid")
    if st.button("New Conversation"):
        st.session_state.graph_history = []
        st.session_state.graph_runs = []
        st.session_state.graph_thread_id = uuid.uuid4().hex
        st.rerun()
    for turn in st.session_state.graph_history:
        with st.chat_message(turn["role"]):
            st.write(turn["content"])
    channel = st.selectbox("Ordering channel", ["phone", "waiter", "qr"], key="graph-channel")
    table_number = "" if channel == "phone" else st.text_input("Table number", key="graph-table")
    latest = st.session_state.graph_runs[-1] if st.session_state.graph_runs else {}
    awaiting = latest.get("submission_status") == "awaiting_confirmation"
    if prompt := st.chat_input("For example: I would like two Wild Mushroom Risottos", disabled=awaiting):
        st.session_state.graph_history.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.write(prompt)
        try:
            with st.spinner("Running the LangGraph workflow..."):
                result = graph_assistant.invoke(
                    prompt,
                    st.session_state.graph_history[:-1][-10:],
                    thread_id=st.session_state.graph_thread_id,
                    ordering_channel=channel,
                    table_number=table_number or None,
                )
        except GraphAssistantError as error:
            result = {"response": str(error), "execution_path": [], "errors": [str(error)]}
        st.session_state.graph_history.append({"role": "assistant", "content": result["response"]})
        st.session_state.graph_runs.append(result)
        with st.chat_message("assistant"):
            st.write(result["response"])
        if result.get("order_draft"):
            st.subheader("Order draft")
            st.json(result["order_draft"])
    latest = st.session_state.graph_runs[-1] if st.session_state.graph_runs else {}
    if latest.get("submission_status") == "awaiting_confirmation":
        st.warning("Paused: explicit confirmation is required before the order can be submitted.")
        left, right = st.columns(2)
        decision = "approve" if left.button("Confirm Order", type="primary") else "reject" if right.button("Cancel Order") else None
        if decision:
            try:
                result = graph_assistant.resume(st.session_state.graph_thread_id, decision)
            except GraphAssistantError as error:
                result = {"response": str(error), "execution_path": [], "errors": [str(error)]}
            st.session_state.graph_history.append({"role": "assistant", "content": result["response"]})
            st.session_state.graph_runs.append(result)
            st.rerun()
    elif latest.get("submission_status") == "submitted":
        st.success(f"Submitted order #{latest.get('order_id')}.")
    elif latest.get("submission_status") == "cancelled":
        st.info("The draft was cancelled; no order was created.")
    with st.expander("Graph execution and state"):
        if st.session_state.graph_runs:
            latest = st.session_state.graph_runs[-1]
            st.write("Executed nodes:", " → ".join(latest.get("execution_path", [])))
            st.json(latest)
        else:
            st.info("Send a message to inspect the actual graph state.")
    with st.expander("Checkpoint history"):
        try:
            st.json(graph_assistant.get_history(st.session_state.graph_thread_id))
        except GraphAssistantError:
            st.info("This thread has no checkpoint yet.")


def langflow_page() -> None:
    st.header("LangFlow Assistant")
    if "langflow_session" not in st.session_state: st.session_state.langflow_session = uuid.uuid4().hex
    if "langflow_history" not in st.session_state: st.session_state.langflow_history = []
    st.caption(f"Session: `{st.session_state.langflow_session}`")
    if st.button("Clear LangFlow conversation"):
        st.session_state.langflow_session, st.session_state.langflow_history = uuid.uuid4().hex, []; st.rerun()
    for turn in st.session_state.langflow_history:
        with st.chat_message(turn["role"]): st.write(turn["content"])
    if prompt := st.chat_input("Ask the LangFlow agent"):
        st.session_state.langflow_history.append({"role": "user", "content": prompt})
        try:
            result = LangFlowService().chat(prompt, st.session_state.langflow_session)
            st.session_state.langflow_history.append({"role": "assistant", "content": result["response"]})
            with st.expander(f"Response metadata ({result['latency_ms']} ms)"): st.json({"raw": result["raw"], "metadata": result["metadata"]})
        except LangFlowError as error: st.error(str(error))


def admin_page() -> None:
    st.header("Admin Dashboard")
    with st.expander("Add menu item"):
        with st.form("add-menu-item"):
            name = st.text_input("Name")
            description = st.text_area("Description")
            category = st.text_input("Category")
            price = st.number_input("Price (minor units)", min_value=0, step=50)
            available = st.checkbox("Available", value=True)
            submitted = st.form_submit_button("Add menu item")
        if submitted:
            try:
                with get_connection(DATABASE_PATH) as db:
                    add_menu_item(db, name=name, description=description, category=category,
                                  price=int(price), is_available=available)
                st.success("Menu item added.")
            except ValidationError as error:
                st.error(str(error))
    with get_connection(DATABASE_PATH) as db:
        menu = get_all_menu_items(db)
    st.subheader("Menu items")
    for item in menu:
        with st.expander(f"#{item['id']} {item['name']}"):
            with st.form(f"menu-{item['id']}"):
                name = st.text_input("Name", item["name"])
                description = st.text_area("Description", item["description"])
                category = st.text_input("Category", item["category"])
                price = st.number_input("Price (minor units)", min_value=0, value=item["price"], step=50)
                available = st.checkbox("Available", value=item["is_available"])
                saved = st.form_submit_button("Save")
            if saved:
                try:
                    with get_connection(DATABASE_PATH) as db:
                        update_menu_item(db, item["id"], name=name, description=description,
                                         category=category, price=int(price), is_available=available)
                    st.success("Menu item updated.")
                except (NotFoundError, ValidationError) as error:
                    st.error(str(error))
    st.subheader("Incoming orders")
    with get_connection(DATABASE_PATH) as db:
        orders = get_all_orders(db)
    for order in orders:
        st.write(f"Order #{order['id']} | {order['channel']} | {order['status']} | {format_money(order['total_amount'])}")
        valid_targets = sorted(STATUS_TRANSITIONS[order["status"]])
        if not valid_targets:
            st.caption("This order has reached a final status.")
            continue
        new_status = st.selectbox("New status", valid_targets, key=f"status-{order['id']}")
        if st.button("Update status", key=f"update-{order['id']}"):
            try:
                with get_connection(DATABASE_PATH) as db:
                    update_order_status(db, order["id"], new_status)
                st.success("Order status updated.")
            except ValidationError as error:
                st.error(str(error))


def main() -> None:
    st.set_page_config(page_title="DineFlow AI", page_icon="restaurant")
    page = st.sidebar.radio(
        "Navigate", ["Menu", "Create Order", "Customer Assistant", "LangGraph Assistant", "LangFlow Assistant", "Admin Dashboard"]
    )
    if page == "Menu":
        menu_page()
    elif page == "Create Order":
        order_page()
    elif page == "Customer Assistant":
        assistant_page()
    elif page == "LangGraph Assistant":
        graph_assistant_page()
    elif page == "LangFlow Assistant":
        langflow_page()
    else:
        admin_page()


if __name__ == "__main__":
    main()
