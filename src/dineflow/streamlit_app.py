"""Functional Streamlit interface using the same deterministic services as the API."""

from __future__ import annotations

import os

import streamlit as st

from dineflow.db import get_connection, initialize_database
from dineflow.errors import NotFoundError, ValidationError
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
    return f"₹{amount / 100:,.2f}"


def menu_page() -> None:
    st.header("Menu")
    with get_connection(DATABASE_PATH) as db:
        for item in get_available_menu_items(db):
            st.subheader(f"{item['name']} — {format_money(item['price'])}")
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
            f"{item['name']} ({format_money(item['price'])})", min_value=0, step=1, key=f"quantity-{item['id']}"
        )
        if quantity:
            selected.append({"menu_item_id": item["id"], "quantity": int(quantity)})
    with get_connection(DATABASE_PATH) as db:
        try:
            preview = validate_selected_menu_items(db, selected) if selected else []
        except ValidationError as error:
            st.error(str(error))
            preview = []
    total = sum(line["line_total"] for line in preview)
    st.metric("Order total", format_money(total))
    confirmed = st.checkbox("I confirm this order and its total")
    if st.button("Submit order", type="primary"):
        try:
            with get_connection(DATABASE_PATH) as db:
                order = create_order(db, channel=channel, table_number=table_number or None,
                                     items=selected, confirmed=confirmed)
            st.success(f"Order #{order['id']} submitted.")
        except ValidationError as error:
            st.error(str(error))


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
        st.write(f"Order #{order['id']} · {order['channel']} · {order['status']} · {format_money(order['total_amount'])}")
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
    st.set_page_config(page_title="DineFlow AI", page_icon="🍽️")
    page = st.sidebar.radio("Navigate", ["Menu", "Create Order", "Admin Dashboard"])
    if page == "Menu":
        menu_page()
    elif page == "Create Order":
        order_page()
    else:
        admin_page()


if __name__ == "__main__":
    main()
