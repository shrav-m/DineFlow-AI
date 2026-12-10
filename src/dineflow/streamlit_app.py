"""Functional Streamlit interface using the same deterministic services as the API."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta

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
from dineflow.reservation_service import (
    RESERVATION_STATUS_TRANSITIONS,
    cancel_guest_reservation,
    create_reservation,
    find_available_slots,
    list_admin_reservations,
    list_restaurant_tables,
    lookup_guest_reservation,
    modify_guest_reservation,
    restaurant_timezone,
    update_reservation_status,
)


DATABASE_PATH = os.getenv("DINEFLOW_DATABASE_PATH", "data/dineflow.sqlite3")
initialize_database(DATABASE_PATH)


def format_money(amount: int) -> str:
    return f"Rs. {amount / 100:,.2f}"


def public_graph_state(state: dict) -> dict:
    """Keep checkpoint-only guest authorization and execution material out of the UI."""
    private = {
        "reservation_booking_payload", "reservation_confirmation_key", "reservation_lookup_authorization",
        "reservation_modification_authorization", "reservation_modification_payload", "reservation_modification_confirmation_key",
        "reservation_cancellation_authorization", "reservation_cancellation_payload", "reservation_cancellation_confirmation_key",
    }
    return {key: value for key, value in state.items() if key not in private}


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


def reservation_page() -> None:
    st.header("Table Reservations")
    zone = restaurant_timezone()
    today = datetime.now(zone).date()
    date_value = st.date_input("Dining date", min_value=today, max_value=today + timedelta(days=30))
    party_size = st.selectbox("Guests", list(range(1, 9)), index=1)
    if st.button("Check available times", type="primary"):
        try:
            with get_connection(DATABASE_PATH) as db:
                st.session_state.reservation_slots = find_available_slots(db, date_value, party_size)
            st.session_state.reservation_party_size = party_size
            st.session_state.reservation_date = str(date_value)
            st.session_state.reservation_confirmation_key = uuid.uuid4().hex
        except ValidationError as error:
            st.error(str(error))
    slots = st.session_state.get("reservation_slots", [])
    if not slots:
        st.info("Choose a date and party size, then check availability.")
        return
    choices = {f"{slot['start_at']} · {slot['table_name']} ({slot['table_capacity']} seats)": slot for slot in slots}
    selected_label = st.selectbox("Available time", list(choices), key="reservation-slot")
    selected = choices[selected_label]
    st.caption("Reservations are held for 90 minutes. No deposit is required.")
    with st.form("reservation-booking"):
        name = st.text_input("Guest name")
        contact = st.text_input("Email or phone")
        confirmed = st.checkbox("I confirm this reservation")
        submitted = st.form_submit_button("Confirm reservation")
    if submitted:
        try:
            if not confirmed:
                raise ValidationError("Explicit confirmation is required before submitting a reservation.")
            with get_connection(DATABASE_PATH) as db:
                reservation = create_reservation(
                    db, guest_name=name, guest_contact=contact, start_at=selected["start_at"],
                    party_size=st.session_state.reservation_party_size,
                    confirmation_key=st.session_state.reservation_confirmation_key,
                )
            st.success(f"Reservation {reservation['reference']} confirmed at {reservation['table_name']}.")
            st.json({key: value for key, value in reservation.items() if key not in {"guest_contact", "confirmation_key"}})
        except ValidationError as error:
            st.error(str(error))


def reservation_management_page() -> None:
    st.header("Manage Reservation")
    with st.form("reservation-lookup"):
        reference = st.text_input("Reservation reference")
        contact = st.text_input("Email or phone")
        looked_up = st.form_submit_button("Find reservation")
    if looked_up:
        try:
            with get_connection(DATABASE_PATH) as db:
                st.session_state.guest_reservation = lookup_guest_reservation(db, reference, contact)
            st.session_state.guest_reservation_contact = contact
        except (NotFoundError, ValidationError):
            st.error("Reservation was not found.")
    reservation = st.session_state.get("guest_reservation")
    if not reservation:
        return
    st.json({key: value for key, value in reservation.items() if key not in {"guest_contact", "confirmation_key"}})
    if reservation["status"] != "confirmed":
        st.info(f"This reservation is {reservation['status']}; guest changes are unavailable.")
        return
    change_date = st.date_input("New dining date", value=datetime.fromisoformat(reservation["start_at"]).date(), key="modify-date")
    change_party = st.selectbox("New guest count", list(range(1, 9)), index=reservation["party_size"] - 1, key="modify-party")
    if st.button("Find alternative times"):
        try:
            with get_connection(DATABASE_PATH) as db:
                st.session_state.modify_slots = find_available_slots(db, change_date, change_party)
        except ValidationError as error:
            st.error(str(error))
    alternatives = st.session_state.get("modify_slots", [])
    if alternatives:
        labels = {slot["start_at"]: slot for slot in alternatives}
        selected = labels[st.selectbox("Alternative time", list(labels), key="modify-slot")]
        if st.button("Confirm new reservation time"):
            try:
                with get_connection(DATABASE_PATH) as db:
                    st.session_state.guest_reservation = modify_guest_reservation(
                        db, reservation["reference"], st.session_state.guest_reservation_contact,
                        start_at=selected["start_at"], party_size=change_party,
                    )
                st.success("Reservation updated.")
            except (NotFoundError, ValidationError) as error:
                st.error(str(error))
    confirm_cancel = st.checkbox("I understand this cancels my reservation", key="cancel-confirm")
    if st.button("Cancel reservation", disabled=not confirm_cancel):
        try:
            with get_connection(DATABASE_PATH) as db:
                st.session_state.guest_reservation = cancel_guest_reservation(
                    db, reservation["reference"], st.session_state.guest_reservation_contact,
                )
            st.success("Reservation cancelled.")
        except (NotFoundError, ValidationError) as error:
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
    reservation_awaiting = {
        "awaiting_reservation_confirmation", "awaiting_reservation_modification_confirmation",
        "awaiting_reservation_cancellation_confirmation",
    }
    awaiting = latest.get("submission_status") in {"awaiting_confirmation", *reservation_awaiting}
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
    if latest.get("submission_status") in {"awaiting_confirmation", *reservation_awaiting}:
        reservation_pending = latest.get("submission_status") in reservation_awaiting
        draft_status = latest.get("reservation_draft", {}).get("status") if reservation_pending else None
        st.warning("Paused: explicit confirmation is required before this draft can be submitted.")
        if reservation_pending:
            st.subheader("Reservation modification draft" if draft_status == "modification_draft" else "Reservation cancellation draft" if draft_status == "cancellation_draft" else "Reservation draft")
            st.json(latest.get("reservation_draft", {}))
        left, right = st.columns(2)
        approve_label = "Approve change" if draft_status == "modification_draft" else "Cancel Reservation" if draft_status == "cancellation_draft" else "Confirm Reservation" if reservation_pending else "Confirm Order"
        reject_label = "Keep reservation" if draft_status in {"modification_draft", "cancellation_draft"} else "Reject Reservation" if reservation_pending else "Cancel Order"
        decision = "approve" if left.button(approve_label, type="primary") else "reject" if right.button(reject_label) else None
        if decision:
            try:
                key = latest.get("interrupt", {}).get("confirmation_key") if reservation_pending else None
                result = graph_assistant.resume(st.session_state.graph_thread_id, decision, confirmation_key=key)
            except GraphAssistantError as error:
                result = {"response": str(error), "execution_path": [], "errors": [str(error)]}
            st.session_state.graph_history.append({"role": "assistant", "content": result["response"]})
            st.session_state.graph_runs.append(result)
            st.rerun()
    elif latest.get("submission_status") == "submitted":
        st.success(f"Submitted order #{latest.get('order_id')}.")
    elif latest.get("submission_status") == "cancelled":
        st.info("The draft was cancelled; no order was created.")
    elif latest.get("submission_status") == "reservation_submitted":
        st.success(f"Reservation {latest.get('reservation_result', {}).get('reference')} is confirmed.")
    elif latest.get("submission_status") == "reservation_rejected":
        st.info("The reservation draft was rejected; no reservation was created.")
    elif latest.get("submission_status") == "reservation_modification_rejected":
        st.info("The reservation change was rejected; the original reservation was preserved.")
    elif latest.get("submission_status") == "reservation_cancellation_rejected":
        st.info("The reservation cancellation was rejected; the original reservation was preserved.")
    elif latest.get("submission_status") == "reservation_modified":
        st.success("The reservation was updated.")
    elif latest.get("submission_status") == "reservation_cancelled":
        st.success("The reservation was cancelled and the table is available again.")
    elif latest.get("reservation_result"):
        result = latest["reservation_result"]
        st.success(f"Reservation {result.get('reference')} is {result.get('status')}.")
        st.json(result)
    elif latest.get("reservation_operation") == "retrieve" and latest.get("reservation_result"):
        st.json(latest["reservation_result"])
    elif latest.get("submission_status", "").startswith("reservation_"):
        message = latest.get("response", "Reservation update complete.")
        (st.error if "outcome_unknown" in latest.get("submission_status", "") else st.info)(message)
    with st.expander("Graph execution and state"):
        if st.session_state.graph_runs:
            latest = st.session_state.graph_runs[-1]
            st.write("Executed nodes:", " → ".join(latest.get("execution_path", [])))
            st.json(public_graph_state(latest))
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
    st.subheader("Reservations (local development only)")
    reservation_date = st.date_input("Reservation ledger date", value=datetime.now(restaurant_timezone()).date(), key="admin-reservation-date")
    reservation_status = st.selectbox(
        "Reservation status", ["all", "confirmed", "seated", "completed", "cancelled", "no_show"], key="admin-reservation-status",
    )
    with get_connection(DATABASE_PATH) as db:
        reservations = list_admin_reservations(
            db, reservation_date=reservation_date,
            status=None if reservation_status == "all" else reservation_status,
        )
        tables = list_restaurant_tables(db)
    if reservations:
        st.caption(f"{len(reservations)} reservations · {sum(item['party_size'] for item in reservations)} guests")
        for reservation in reservations:
            st.write(
                f"{reservation['start_at']} | {reservation['guest_name']} | "
                f"{reservation['party_size']} guests | {reservation['table_name']} | {reservation['status']}"
            )
            valid_targets = sorted(RESERVATION_STATUS_TRANSITIONS[reservation["status"]])
            if valid_targets:
                next_status = st.selectbox("New reservation status", valid_targets, key=f"reservation-status-{reservation['reference']}")
                if st.button("Update reservation", key=f"reservation-update-{reservation['reference']}"):
                    try:
                        with get_connection(DATABASE_PATH) as db:
                            update_reservation_status(db, reservation["reference"], next_status)
                        st.success("Reservation status updated.")
                        st.rerun()
                    except ValidationError as error:
                        st.error(str(error))
    else:
        st.info("No reservations match the selected date and status.")
    st.caption("Table inventory: " + ", ".join(
        f"{table['name']} ({table['capacity']} seats, {'active' if table['is_active'] else 'inactive'})"
        for table in tables
    ))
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
        "Navigate", ["Menu", "Create Order", "Reservations", "Manage Reservation", "Customer Assistant", "LangGraph Assistant", "LangFlow Assistant", "Admin Dashboard"]
    )
    if page == "Menu":
        menu_page()
    elif page == "Create Order":
        order_page()
    elif page == "Reservations":
        reservation_page()
    elif page == "Manage Reservation":
        reservation_management_page()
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
