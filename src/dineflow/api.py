"""Small FastAPI adapter for deterministic DineFlow services."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Generator
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

from dineflow.db import get_connection, initialize_database
from dineflow.errors import ConfirmationRequiredError, NotFoundError, ValidationError
from dineflow.menu_service import add_menu_item, get_all_menu_items, get_menu_item, update_menu_item
from dineflow.order_service import create_order, get_all_orders, get_order, update_order_status


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MenuCreate(StrictModel):
    name: str
    description: str = ""
    category: str
    price: int = Field(ge=0, description="Price in minor currency units.")
    is_available: bool = True


class MenuUpdate(StrictModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None
    price: int | None = Field(default=None, ge=0)
    is_available: bool | None = None


class MenuResponse(StrictModel):
    id: int
    name: str
    description: str
    category: str
    price: int
    is_available: bool


class OrderLineCreate(StrictModel):
    menu_item_id: int
    quantity: int


class OrderCreate(StrictModel):
    table_number: str | None = None
    channel: str
    items: list[OrderLineCreate]
    confirmed: bool = False


class OrderItemResponse(StrictModel):
    menu_item_id: int
    menu_item_name: str
    quantity: int
    unit_price: int
    line_total: int


class OrderResponse(StrictModel):
    id: int
    table_number: str | None
    channel: str
    status: str
    total_amount: int
    created_at: str
    items: list[OrderItemResponse]


class OrderStatusUpdate(StrictModel):
    status: str


def create_app(database_path: str | Path | None = None) -> FastAPI:
    path = Path(database_path or os.getenv("DINEFLOW_DATABASE_PATH", "data/dineflow.sqlite3"))
    initialize_database(path)
    app = FastAPI(title="DineFlow AI", version="0.1.0")

    def connection() -> Generator[sqlite3.Connection, None, None]:
        db = get_connection(path)
        try:
            yield db
        finally:
            db.close()

    def translate_error(error: Exception) -> HTTPException:
        if isinstance(error, NotFoundError):
            return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))
        if isinstance(error, ConfirmationRequiredError):
            return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/menu", response_model=list[MenuResponse])
    def list_menu(db: sqlite3.Connection = Depends(connection)) -> list[dict]:
        return get_all_menu_items(db)

    @app.get("/menu/{item_id}", response_model=MenuResponse)
    def read_menu_item(item_id: int, db: sqlite3.Connection = Depends(connection)) -> dict:
        try:
            return get_menu_item(db, item_id)
        except (NotFoundError, ValidationError) as error:
            raise translate_error(error) from error

    @app.post("/menu", response_model=MenuResponse, status_code=status.HTTP_201_CREATED)
    def create_menu_item(payload: MenuCreate, db: sqlite3.Connection = Depends(connection)) -> dict:
        try:
            return add_menu_item(db, **payload.model_dump())
        except ValidationError as error:
            raise translate_error(error) from error

    @app.patch("/menu/{item_id}", response_model=MenuResponse)
    def patch_menu_item(item_id: int, payload: MenuUpdate, db: sqlite3.Connection = Depends(connection)) -> dict:
        try:
            return update_menu_item(db, item_id, **payload.model_dump(exclude_unset=True))
        except (NotFoundError, ValidationError) as error:
            raise translate_error(error) from error

    @app.post("/orders", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
    def submit_order(payload: OrderCreate, db: sqlite3.Connection = Depends(connection)) -> dict:
        try:
            return create_order(
                db,
                channel=payload.channel,
                table_number=payload.table_number,
                items=[item.model_dump() for item in payload.items],
                confirmed=payload.confirmed,
            )
        except (NotFoundError, ValidationError) as error:
            raise translate_error(error) from error

    @app.get("/orders", response_model=list[OrderResponse])
    def list_orders(db: sqlite3.Connection = Depends(connection)) -> list[dict]:
        return get_all_orders(db)

    @app.get("/orders/{order_id}", response_model=OrderResponse)
    def read_order(order_id: int, db: sqlite3.Connection = Depends(connection)) -> dict:
        try:
            return get_order(db, order_id)
        except NotFoundError as error:
            raise translate_error(error) from error

    @app.patch("/orders/{order_id}/status", response_model=OrderResponse)
    def patch_order_status(
        order_id: int, payload: OrderStatusUpdate, db: sqlite3.Connection = Depends(connection)
    ) -> dict:
        try:
            return update_order_status(db, order_id, payload.status)
        except (NotFoundError, ValidationError) as error:
            raise translate_error(error) from error

    return app


app = create_app()
