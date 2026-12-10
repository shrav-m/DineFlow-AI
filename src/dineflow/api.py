"""Small FastAPI adapter for deterministic DineFlow services."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Generator
from pathlib import Path

from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

from dineflow.assistant_service import AssistantError, RestaurantAssistant
from dineflow.db import get_connection, initialize_database
from dineflow.errors import ConfirmationRequiredError, NotFoundError, ValidationError
from dineflow.graph_service import GraphAssistantError, RestaurantGraphAssistant
from dineflow.langflow_service import LangFlowError, LangFlowService
from dineflow.menu_query import Availability, Category, MenuQueryError, SortBy, query_menu_items
from dineflow.menu_service import add_menu_item, get_all_menu_items, get_menu_item, update_menu_item
from dineflow.order_service import create_order, get_all_orders, get_order, update_order_status
from dineflow.reservation_service import (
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


class MenuQueryResponse(StrictModel):
    id: int
    name: str
    description: str
    category: str
    is_available: bool
    price: str
    price_display: str
    price_minor: int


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


class ReservationAvailabilitySlot(StrictModel):
    start_at: str
    end_at: str
    table_name: str
    table_capacity: int


class ReservationAvailabilityResponse(StrictModel):
    slots: list[ReservationAvailabilitySlot]


class ReservationConfigurationResponse(StrictModel):
    time_zone: str


class ReservationCreate(StrictModel):
    guest_name: str = Field(min_length=1, max_length=200)
    guest_contact: str = Field(min_length=3, max_length=254)
    start_at: str
    party_size: int = Field(ge=1, le=8)
    confirmation_key: str = Field(min_length=1, max_length=200)
    confirmed: bool = False


class GuestReservationLookup(StrictModel):
    reference: str = Field(min_length=1, max_length=200)
    guest_contact: str = Field(min_length=3, max_length=254)


class GuestReservationModify(StrictModel):
    guest_contact: str = Field(min_length=3, max_length=254)
    start_at: str | None = None
    party_size: int | None = Field(default=None, ge=1, le=8)


class GuestReservationCancel(StrictModel):
    guest_contact: str = Field(min_length=3, max_length=254)


class GuestReservationResponse(StrictModel):
    reference: str
    guest_name: str
    party_size: int
    start_at: str
    end_at: str
    status: str
    table_name: str
    table_capacity: int


class AdminReservationResponse(GuestReservationResponse):
    guest_contact: str
    created_at: str
    updated_at: str


class AdminReservationStatusUpdate(StrictModel):
    status: str


class RestaurantTableResponse(StrictModel):
    id: int
    name: str
    capacity: int
    is_active: bool


class ChatHistoryMessage(StrictModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(StrictModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatHistoryMessage] = Field(default_factory=list, max_length=10)


class GraphChatRequest(ChatRequest):
    thread_id: str = Field(min_length=1, max_length=100)
    ordering_channel: Literal["waiter", "qr", "phone"] | None = None
    table_number: str | None = Field(default=None, max_length=50)


class GraphResumeRequest(StrictModel):
    thread_id: str = Field(min_length=1, max_length=100)
    decision: Literal["approve", "reject"]
    confirmation_key: str | None = Field(default=None, min_length=1, max_length=200)


class ToolDebugResult(StrictModel):
    name: str
    arguments: dict[str, Any]
    result: Any


class ChatResponse(StrictModel):
    response: str
    executed_tools: list[str]
    tool_results: list[ToolDebugResult]

class LangFlowResponse(StrictModel):
    response: str
    latency_ms: float
    raw: Any
    metadata: Any = None
    langflow_run_id: str | None = None


class GraphChatResponse(StrictModel):
    thread_id: str
    response: str
    intent: Literal["menu_question", "order_request", "reservation_request", "unsupported"]
    execution_path: list[str]
    requested_items: list[dict[str, Any]] = Field(default_factory=list)
    validated_items: list[dict[str, Any]] = Field(default_factory=list)
    invalid_items: list[dict[str, str]] = Field(default_factory=list)
    total_amount: int | None = None
    order_draft: dict[str, Any] | None = None
    workflow_status: str | None = None
    submission_status: str | None = None
    approval_decision: Literal["approve", "reject"] | None = None
    order_id: int | None = None
    interrupt: dict[str, Any] | None = None
    errors: list[str] = Field(default_factory=list)
    reservation_operation: str | None = None
    reservation_request: dict[str, Any] | None = None
    reservation_slots: list[dict[str, Any]] = Field(default_factory=list)
    reservation_draft: dict[str, Any] | None = None
    reservation_result: dict[str, Any] | None = None


class GraphHistoryResponse(StrictModel):
    thread_id: str
    checkpoints: list[dict[str, Any]]


def create_app(
    database_path: str | Path | None = None,
    assistant: Any | None = None,
    graph_assistant: Any | None = None,
) -> FastAPI:
    path = Path(database_path or os.getenv("DINEFLOW_DATABASE_PATH", "data/dineflow.sqlite3"))
    initialize_database(path)
    app = FastAPI(title="DineFlow AI", version="0.1.0")
    assistant_instance = assistant
    graph_assistant_instance = graph_assistant
    langflow_instance: LangFlowService | None = None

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

    def translate_reservation_error(error: Exception) -> HTTPException:
        """Map safe deterministic reservation errors without exposing SQLite details."""
        if isinstance(error, NotFoundError):
            return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation was not found.")
        detail = str(error)
        if any(marker in detail for marker in (
            "No suitable table", "Confirmation key has already", "Cannot change",
            "Only future confirmed", "Reservations can only be cancelled",
        )):
            return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)

    def guest_reservation_response(reservation: dict[str, Any]) -> dict[str, Any]:
        """Select the public-safe fields; never serialize contact/key/internal IDs."""
        return {
            field: reservation[field]
            for field in GuestReservationResponse.model_fields
        }

    def admin_reservation_response(reservation: dict[str, Any]) -> dict[str, Any]:
        """Select the internal staff contract without leaking service-only fields."""
        return {
            field: reservation[field]
            for field in AdminReservationResponse.model_fields
        }

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/menu", response_model=list[MenuResponse])
    def list_menu(db: sqlite3.Connection = Depends(connection)) -> list[dict]:
        return get_all_menu_items(db)

    @app.get("/menu/query", response_model=list[MenuQueryResponse])
    def query_menu(
        query: str | None = None,
        category: Category | None = None,
        min_price: str | None = None,
        max_price: str | None = None,
        max_price_inclusive: bool = True,
        availability: Availability = "available",
        sort_by: SortBy = "name",
        limit: int | None = None,
        db: sqlite3.Connection = Depends(connection),
    ) -> list[dict]:
        """Expose the canonical deterministic menu-query contract for read-only clients."""
        try:
            return query_menu_items(
                get_all_menu_items(db), query=query, category=category, min_price=min_price,
                max_price=max_price, max_price_inclusive=max_price_inclusive,
                availability=availability, sort_by=sort_by, limit=limit,
            )
        except MenuQueryError as error:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error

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

    @app.get(
        "/reservations/configuration",
        response_model=ReservationConfigurationResponse,
        tags=["reservations"],
        summary="Read restaurant-local reservation display settings",
    )
    def reservation_configuration() -> dict[str, str]:
        return {"time_zone": restaurant_timezone().key}

    @app.get(
        "/reservations/availability",
        response_model=ReservationAvailabilityResponse,
        tags=["reservations"],
    )
    def reservation_availability(
        reservation_date: str = Query(alias="date", description="Restaurant-local date in YYYY-MM-DD form."),
        party_size: int = Query(ge=1, le=8),
        db: sqlite3.Connection = Depends(connection),
    ) -> dict[str, Any]:
        try:
            return {"slots": find_available_slots(db, reservation_date, party_size)}
        except ValidationError as error:
            raise translate_reservation_error(error) from error

    @app.post(
        "/reservations",
        response_model=GuestReservationResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["reservations"],
    )
    def create_guest_reservation(
        payload: ReservationCreate, response: Response, db: sqlite3.Connection = Depends(connection)
    ) -> dict[str, Any]:
        if not payload.confirmed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit confirmation is required before submitting a reservation.",
            )
        try:
            reservation = create_reservation(db, **payload.model_dump(exclude={"confirmed"}))
            if reservation.pop("_idempotent_replay", False):
                response.status_code = status.HTTP_200_OK
            return guest_reservation_response(reservation)
        except ValidationError as error:
            raise translate_reservation_error(error) from error

    @app.post(
        "/reservations/lookup",
        response_model=GuestReservationResponse,
        tags=["reservations"],
    )
    def lookup_guest_reservation_endpoint(
        payload: GuestReservationLookup, db: sqlite3.Connection = Depends(connection)
    ) -> dict[str, Any]:
        try:
            return guest_reservation_response(lookup_guest_reservation(db, **payload.model_dump()))
        except (NotFoundError, ValidationError) as error:
            raise translate_reservation_error(error) from error

    @app.patch(
        "/reservations/lookup/{reference}",
        response_model=GuestReservationResponse,
        tags=["reservations"],
    )
    def modify_guest_reservation_endpoint(
        reference: str, payload: GuestReservationModify, db: sqlite3.Connection = Depends(connection)
    ) -> dict[str, Any]:
        try:
            return guest_reservation_response(modify_guest_reservation(
                db, reference, payload.guest_contact, start_at=payload.start_at, party_size=payload.party_size,
            ))
        except (NotFoundError, ValidationError) as error:
            raise translate_reservation_error(error) from error

    @app.post(
        "/reservations/lookup/{reference}/cancel",
        response_model=GuestReservationResponse,
        tags=["reservations"],
    )
    def cancel_guest_reservation_endpoint(
        reference: str, payload: GuestReservationCancel, db: sqlite3.Connection = Depends(connection)
    ) -> dict[str, Any]:
        try:
            return guest_reservation_response(cancel_guest_reservation(db, reference, payload.guest_contact))
        except (NotFoundError, ValidationError) as error:
            raise translate_reservation_error(error) from error

    @app.get(
        "/admin/reservations",
        response_model=list[AdminReservationResponse],
        tags=["reservations-admin"],
        summary="List reservations (local development admin only)",
    )
    def list_reservations_admin(
        reservation_date: str | None = Query(default=None, alias="date"),
        reservation_status: str | None = Query(default=None, alias="status"),
        db: sqlite3.Connection = Depends(connection),
    ) -> list[dict[str, Any]]:
        try:
            return [
                admin_reservation_response(reservation)
                for reservation in list_admin_reservations(
                    db, reservation_date=reservation_date, status=reservation_status,
                )
            ]
        except ValidationError as error:
            raise translate_reservation_error(error) from error

    @app.get(
        "/admin/restaurant-tables",
        response_model=list[RestaurantTableResponse],
        tags=["reservations-admin"],
        summary="List restaurant tables (local development admin only)",
    )
    def list_restaurant_tables_admin(
        db: sqlite3.Connection = Depends(connection),
    ) -> list[dict[str, Any]]:
        return list_restaurant_tables(db)

    @app.patch(
        "/admin/reservations/{reference}/status",
        response_model=AdminReservationResponse,
        tags=["reservations-admin"],
        summary="Update reservation status (local development admin only)",
    )
    def update_reservation_status_admin(
        reference: str, payload: AdminReservationStatusUpdate,
        db: sqlite3.Connection = Depends(connection),
    ) -> dict[str, Any]:
        try:
            return admin_reservation_response(update_reservation_status(db, reference, payload.status))
        except (NotFoundError, ValidationError) as error:
            raise translate_reservation_error(error) from error

    @app.post("/chat", response_model=ChatResponse)
    def chat(payload: ChatRequest) -> dict:
        nonlocal assistant_instance
        if assistant_instance is None:
            assistant_instance = RestaurantAssistant(path)
        try:
            result = assistant_instance.ask(
                payload.message,
                [turn.model_dump() for turn in payload.history],
            )
            # Request duration is trace-only metadata; the strict public response
            # schema deliberately exposes just the established chat contract.
            result.pop("request_duration_ms", None)
            return result
        except AssistantError as error:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error

    @app.post("/langflow/chat", response_model=LangFlowResponse)
    def langflow_chat(payload: ChatRequest) -> dict[str, Any]:
        nonlocal langflow_instance
        langflow_instance = langflow_instance or LangFlowService()
        try:
            return langflow_instance.chat(payload.message, session_id=os.urandom(12).hex())
        except LangFlowError as error:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)) from error

    def graph_response(thread_id: str, state: dict[str, Any]) -> dict[str, Any]:
        public = {field: state[field] for field in GraphChatResponse.model_fields if field in state}
        if isinstance(public.get("reservation_request"), dict):
            public["reservation_request"] = {
                key: value for key, value in public["reservation_request"].items()
                if key != "guest_contact"
            }
        public["thread_id"] = thread_id
        return public

    def graph_error(error: GraphAssistantError) -> HTTPException:
        detail = str(error)
        status_code = status.HTTP_404_NOT_FOUND if detail.startswith("Unknown workflow") else status.HTTP_409_CONFLICT
        return HTTPException(status_code=status_code, detail=detail)

    @app.post("/graph/chat", response_model=GraphChatResponse)
    def graph_chat(payload: GraphChatRequest) -> dict[str, Any]:
        nonlocal graph_assistant_instance
        if graph_assistant_instance is None:
            graph_assistant_instance = RestaurantGraphAssistant(path)
        try:
            state = graph_assistant_instance.invoke(
                payload.message,
                [turn.model_dump() for turn in payload.history],
                thread_id=payload.thread_id,
                ordering_channel=payload.ordering_channel,
                table_number=payload.table_number,
            )
            return graph_response(payload.thread_id, state)
        except GraphAssistantError as error:
            raise graph_error(error) from error

    @app.post("/graph/resume", response_model=GraphChatResponse)
    def graph_resume(payload: GraphResumeRequest) -> dict[str, Any]:
        if graph_assistant_instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown workflow thread.")
        try:
            return graph_response(payload.thread_id, graph_assistant_instance.resume(
                payload.thread_id, payload.decision, confirmation_key=payload.confirmation_key,
            ))
        except GraphAssistantError as error:
            raise graph_error(error) from error

    @app.get("/graph/state/{thread_id}", response_model=GraphChatResponse)
    def graph_state(thread_id: str) -> dict[str, Any]:
        if graph_assistant_instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown workflow thread.")
        try:
            return graph_response(thread_id, graph_assistant_instance.get_state(thread_id))
        except GraphAssistantError as error:
            raise graph_error(error) from error

    @app.get("/graph/history/{thread_id}", response_model=GraphHistoryResponse)
    def graph_history(thread_id: str) -> dict[str, Any]:
        if graph_assistant_instance is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown workflow thread.")
        try:
            return {"thread_id": thread_id, "checkpoints": graph_assistant_instance.get_history(thread_id)}
        except GraphAssistantError as error:
            raise graph_error(error) from error

    return app


app = create_app()
