"""Explicit LangGraph workflow for safe menu help and order drafts."""

from __future__ import annotations

import operator
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import HumanMessage
from langchain_ollama import ChatOllama
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import get_current_run_tree, traceable
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from dineflow.assistant_service import AssistantError, RestaurantAssistant
from dineflow.db import get_connection
from dineflow.menu_service import get_all_menu_items
from dineflow.recommendation_service import RecommendationRequest, recommend
from dineflow.order_service import CHANNELS, calculate_order_total, create_order, validate_selected_menu_items
from dineflow.reservation_service import (
    cancel_guest_reservation,
    create_reservation,
    find_available_slots,
    lookup_guest_reservation,
    modify_guest_reservation,
    normalize_guest_contact,
    normalize_guest_name,
    restaurant_timezone,
)


Intent = Literal["menu_question", "order_request", "reservation_request", "recommendation_request", "unsupported"]
ReservationOperation = Literal["availability", "create", "retrieve", "modify", "cancel", "unknown"]


class RestaurantState(TypedDict, total=False):
    """State passed between the small, inspectable LangGraph nodes."""

    user_message: str
    conversation_messages: Annotated[list[dict[str, str]], operator.add]
    intent: Intent
    requested_items: list[dict[str, Any]]
    validated_items: list[dict[str, Any]]
    invalid_items: list[dict[str, str]]
    total_amount: int
    order_draft: dict[str, Any]
    ordering_channel: str
    table_number: str | None
    approval_decision: Literal["approve", "reject"] | None
    submission_status: str
    workflow_status: str
    order_id: int
    last_resolved_items: list[dict[str, Any]]
    response: str
    execution_path: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]
    reservation_operation: ReservationOperation
    reservation_request: dict[str, Any]
    reservation_slots: list[dict[str, Any]]
    reservation_draft: dict[str, Any]
    reservation_booking_payload: dict[str, Any]
    reservation_confirmation_key: str
    reservation_result: dict[str, Any]
    recommendation_results: list[dict[str, Any]]
    reservation_approval_decision: Literal["approve", "reject"] | None
    reservation_lookup_authorization: dict[str, str]
    reservation_modification_authorization: dict[str, str]
    reservation_modification_payload: dict[str, Any]
    reservation_modification_confirmation_key: str
    reservation_modification_approval_decision: Literal["approve", "reject"] | None
    reservation_cancellation_authorization: dict[str, str]
    reservation_cancellation_payload: dict[str, Any]
    reservation_cancellation_confirmation_key: str
    reservation_cancellation_approval_decision: Literal["approve", "reject"] | None


class ReservationWorkflowState(TypedDict, total=False):
    """Read-only reservation subgraph state, persisted by its parent graph."""

    user_message: str
    conversation_messages: list[dict[str, str]]
    reservation_operation: ReservationOperation
    reservation_request: dict[str, Any]
    reservation_slots: list[dict[str, Any]]
    response: str
    errors: Annotated[list[str], operator.add]
    execution_path: Annotated[list[str], operator.add]
    reservation_draft: dict[str, Any]
    reservation_booking_payload: dict[str, Any]
    reservation_confirmation_key: str
    submission_status: str
    reservation_lookup_authorization: dict[str, str]
    reservation_result: dict[str, Any]
    reservation_modification_authorization: dict[str, str]
    reservation_modification_payload: dict[str, Any]
    reservation_modification_confirmation_key: str
    reservation_cancellation_authorization: dict[str, str]
    reservation_cancellation_payload: dict[str, Any]
    reservation_cancellation_confirmation_key: str


class IntentDecision(BaseModel):
    intent: Intent


class RequestedItem(BaseModel):
    name: str = Field(min_length=1)
    quantity: int


class OrderItemExtraction(BaseModel):
    items: list[RequestedItem]


class ReservationOperationDecision(BaseModel):
    operation: ReservationOperation


class ReservationDetailsExtraction(BaseModel):
    date: str | None = None
    time_preference: str | None = None
    party_size: int | None = None


class GraphAssistantError(RuntimeError):
    """Raised when an unexpected graph execution error escapes a node."""


def _trace_graph_output(output: Any) -> dict[str, Any]:
    """Keep LangSmith serialization safe when a graph call fails before output."""
    if not isinstance(output, dict):
        return {"success": False}
    return {
        "success": True,
        "request_duration_ms": output.get("request_duration_ms"),
        "workflow_status": output.get("workflow_status"),
        "execution_path": output.get("execution_path", []),
    }


class RestaurantGraphAssistant:
    """A process-local, checkpointed graph for menu help and confirmed order submission."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        menu_assistant: RestaurantAssistant | None = None,
        model_name: str | None = None,
        base_url: str | None = None,
        model_factory: Callable[..., Any] = ChatOllama,
        checkpointer: Any | None = None,
        checkpoint_path: str | Path | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self.database_path = Path(database_path)
        self.model_name = model_name or os.getenv("OLLAMA_MODEL", "llama3.2:3b")
        self.base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        self.model = model_factory(model=self.model_name, base_url=self.base_url, temperature=0)
        self.now_provider = now_provider or (lambda: datetime.now(restaurant_timezone()))
        self.menu_assistant = menu_assistant or RestaurantAssistant(
            self.database_path, model_name=self.model_name, base_url=self.base_url
        )
        self._checkpoint_connection: sqlite3.Connection | None = None
        if checkpointer is not None:
            self.checkpointer = checkpointer
        else:
            self.checkpoint_path = Path(checkpoint_path or os.getenv(
                "DINEFLOW_CHECKPOINT_DATABASE_PATH", "data/checkpoints.db"
            ))
            self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            self._checkpoint_connection = sqlite3.connect(self.checkpoint_path, check_same_thread=False)
            self.checkpointer = SqliteSaver(self._checkpoint_connection)
            self.checkpointer.setup()
        self.reservation_graph = self._build_reservation_graph()
        self.graph = self._build_graph()

    def _build_graph(self):
        workflow = StateGraph(RestaurantState)
        workflow.add_node("classify_intent", self.classify_intent)
        workflow.add_node("answer_menu_question", self.answer_menu_question)
        workflow.add_node("answer_recommendation", self.answer_recommendation)
        workflow.add_node("reservation_workflow", self.reservation_workflow)
        workflow.add_node("confirm_reservation", self.confirm_reservation)
        workflow.add_node("submit_reservation", self.submit_reservation)
        workflow.add_node("cancel_reservation", self.cancel_reservation)
        workflow.add_node("confirm_reservation_modification", self.confirm_reservation_modification)
        workflow.add_node("submit_reservation_modification", self.submit_reservation_modification)
        workflow.add_node("cancel_reservation_modification", self.cancel_reservation_modification)
        workflow.add_node("confirm_reservation_cancellation", self.confirm_reservation_cancellation)
        workflow.add_node("submit_reservation_cancellation", self.submit_reservation_cancellation)
        workflow.add_node("cancel_reservation_cancellation", self.cancel_reservation_cancellation)
        workflow.add_node("extract_order_items", self.extract_order_items)
        workflow.add_node("validate_order_items", self.validate_order_items)
        workflow.add_node("calculate_total", self.calculate_total)
        workflow.add_node("request_clarification", self.request_clarification)
        workflow.add_node("generate_order_draft", self.generate_order_draft)
        workflow.add_node("confirm_order", self.confirm_order)
        workflow.add_node("submit_order", self.submit_order)
        workflow.add_node("cancel_order", self.cancel_order)
        workflow.add_node("handle_unsupported_request", self.handle_unsupported_request)
        workflow.add_edge(START, "classify_intent")
        workflow.add_conditional_edges(
            "classify_intent",
            self.route_intent,
            {
                "menu_question": "answer_menu_question",
                "order_request": "extract_order_items",
                "reservation_request": "reservation_workflow",
                "recommendation_request": "answer_recommendation",
                "unsupported": "handle_unsupported_request",
            },
        )
        workflow.add_edge("answer_menu_question", END)
        workflow.add_edge("answer_recommendation", END)
        workflow.add_conditional_edges(
            "reservation_workflow", self.route_reservation_workflow,
            {"confirm": "confirm_reservation", "confirm_modification": "confirm_reservation_modification", "confirm_cancellation": "confirm_reservation_cancellation", "end": END},
        )
        workflow.add_conditional_edges(
            "confirm_reservation", self.route_reservation_approval,
            {"submit": "submit_reservation", "cancel": "cancel_reservation"},
        )
        workflow.add_conditional_edges(
            "submit_reservation", self.route_reservation_submission,
            {"confirm": "confirm_reservation", "end": END},
        )
        workflow.add_edge("cancel_reservation", END)
        workflow.add_conditional_edges(
            "confirm_reservation_modification", self.route_reservation_modification_approval,
            {"submit": "submit_reservation_modification", "cancel": "cancel_reservation_modification"},
        )
        workflow.add_edge("submit_reservation_modification", END)
        workflow.add_edge("cancel_reservation_modification", END)
        workflow.add_conditional_edges(
            "confirm_reservation_cancellation", self.route_reservation_cancellation_approval,
            {"submit": "submit_reservation_cancellation", "cancel": "cancel_reservation_cancellation"},
        )
        workflow.add_edge("submit_reservation_cancellation", END)
        workflow.add_edge("cancel_reservation_cancellation", END)
        workflow.add_edge("extract_order_items", "validate_order_items")
        workflow.add_conditional_edges(
            "validate_order_items",
            self.route_validation,
            {"valid": "calculate_total", "clarify": "request_clarification"},
        )
        workflow.add_edge("calculate_total", "generate_order_draft")
        workflow.add_conditional_edges(
            "generate_order_draft",
            self.route_draft,
            {"confirm": "confirm_order", "end": END},
        )
        workflow.add_conditional_edges(
            "confirm_order",
            self.route_approval,
            {"submit": "submit_order", "cancel": "cancel_order"},
        )
        workflow.add_conditional_edges(
            "submit_order",
            self.route_submission,
            {"end": END, "confirm": "confirm_order"},
        )
        workflow.add_edge("cancel_order", END)
        workflow.add_edge("request_clarification", END)
        workflow.add_edge("handle_unsupported_request", END)
        return workflow.compile(checkpointer=self.checkpointer)

    def _build_reservation_graph(self):
        """Compile a small, read-only subgraph; the parent owns checkpoints."""
        workflow = StateGraph(ReservationWorkflowState)
        workflow.add_node("classify_reservation_operation", self.classify_reservation_operation)
        workflow.add_node("extract_reservation_details", self.extract_reservation_details)
        workflow.add_node("validate_reservation_details", self.validate_reservation_details)
        workflow.add_node("check_reservation_availability", self.check_reservation_availability)
        workflow.add_node("clarify_reservation_details", self.clarify_reservation_details)
        workflow.add_node("handle_unsupported_reservation_operation", self.handle_unsupported_reservation_operation)
        workflow.add_node("lookup_reservation", self.lookup_reservation)
        workflow.add_node("prepare_reservation_modification_draft", self.prepare_reservation_modification_draft)
        workflow.add_node("prepare_reservation_cancellation_draft", self.prepare_reservation_cancellation_draft)
        workflow.add_edge(START, "classify_reservation_operation")
        workflow.add_conditional_edges(
            "classify_reservation_operation",
            self.route_reservation_operation,
            {"availability": "extract_reservation_details", "create": "extract_reservation_details", "retrieve": "lookup_reservation", "modify": "prepare_reservation_modification_draft", "cancel": "prepare_reservation_cancellation_draft", "unsupported": "handle_unsupported_reservation_operation"},
        )
        workflow.add_edge("extract_reservation_details", "validate_reservation_details")
        workflow.add_conditional_edges(
            "validate_reservation_details",
            self.route_reservation_validation,
            {"available": "check_reservation_availability", "clarify": "clarify_reservation_details"},
        )
        workflow.add_edge("check_reservation_availability", END)
        workflow.add_edge("clarify_reservation_details", END)
        workflow.add_edge("handle_unsupported_reservation_operation", END)
        workflow.add_edge("lookup_reservation", END)
        workflow.add_edge("prepare_reservation_modification_draft", END)
        workflow.add_edge("prepare_reservation_cancellation_draft", END)
        return workflow.compile()

    @traceable(
        name="DineFlow-LangGraph",
        run_type="chain",
        tags=["dineflow", "assistant", "langgraph"],
        metadata={"assistant_framework": "langgraph"},
        process_inputs=lambda inputs: {
            "message": _redact_sensitive_text(str(inputs.get("message", ""))),
            "history_turns": len(inputs.get("history", ())),
            "thread_id": inputs.get("thread_id"),
        },
        process_outputs=_trace_graph_output,
    )
    def invoke(
        self,
        message: str,
        history: Sequence[dict[str, str]] = (),
        *,
        thread_id: str | None = None,
        ordering_channel: str | None = None,
        table_number: str | None = None,
    ) -> RestaurantState:
        """Start one independent workflow; an awaiting thread must be resumed, not restarted."""
        thread_id = thread_id or os.urandom(12).hex()
        _add_trace_metadata({"thread_id": thread_id, "model_name": self.model_name})
        started = time.perf_counter()
        existing = self._thread_exists(thread_id)
        if existing and self._snapshot(thread_id).next:
            raise GraphAssistantError("This workflow already exists and is awaiting confirmation. Resume it before sending a new message.")
        previous = self._snapshot(thread_id).values if existing else {}
        messages = list(previous.get("conversation_messages", []))[-9:]
        if not messages or messages[-1].get("content") != message:
            messages.append({"role": "user", "content": _redact_sensitive_text(message)})
        try:
            self.graph.invoke({
                "user_message": message,
                "conversation_messages": messages if not existing else [{"role": "user", "content": _redact_sensitive_text(message)}],
                "execution_path": [],
                "errors": [],
                "ordering_channel": ordering_channel or "",
                "table_number": table_number,
                "submission_status": "running",
                "workflow_status": "running",
                "requested_items": [], "validated_items": [], "invalid_items": [],
                "order_draft": None, "total_amount": 0, "order_id": None,
            }, self._config(thread_id))
            state = self.get_state(thread_id)
            state["request_duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return state
        except Exception as error:
            raise GraphAssistantError("The LangGraph assistant could not complete this request.") from error

    @traceable(
        name="DineFlow-LangGraph Resume",
        run_type="chain",
        tags=["dineflow", "assistant", "langgraph", "resume"],
        metadata={"assistant_framework": "langgraph"},
        process_inputs=lambda inputs: {"thread_id": inputs.get("thread_id"), "decision": inputs.get("decision")},
        process_outputs=_trace_graph_output,
    )
    def resume(self, thread_id: str, decision: str, *, confirmation_key: str | None = None) -> RestaurantState:
        """Resume a paused confirmation using LangGraph's Command API."""
        if decision not in {"approve", "reject"}:
            raise GraphAssistantError("Approval decision must be 'approve' or 'reject'.")
        _add_trace_metadata({"thread_id": thread_id, "model_name": self.model_name})
        started = time.perf_counter()
        snapshot = self._snapshot(thread_id)
        if not snapshot.next:
            raise GraphAssistantError("This workflow is already complete and cannot be confirmed again.")
        pending = self._interrupt_payload(snapshot)
        if pending and pending.get("type") == "reservation_confirmation":
            if confirmation_key != pending.get("confirmation_key"):
                raise GraphAssistantError("Reservation confirmation key does not match the pending draft.")
        elif pending and pending.get("type") == "reservation_modification_confirmation":
            if confirmation_key != pending.get("confirmation_key"):
                raise GraphAssistantError("Reservation modification confirmation key does not match the pending draft.")
        elif pending and pending.get("type") == "reservation_cancellation_confirmation":
            if confirmation_key != pending.get("confirmation_key"):
                raise GraphAssistantError("Reservation cancellation confirmation key does not match the pending draft.")
        elif confirmation_key is not None:
            raise GraphAssistantError("This pending workflow is not a reservation confirmation.")
        try:
            self.graph.invoke(Command(resume=decision), self._config(thread_id))
            state = self.get_state(thread_id)
            state["request_duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return state
        except Exception as error:
            raise GraphAssistantError("The LangGraph workflow could not resume this confirmation.") from error

    def get_state(self, thread_id: str) -> RestaurantState:
        """Read an existing thread's persisted in-memory checkpoint state."""
        snapshot = self._snapshot(thread_id)
        state = dict(snapshot.values)
        pending = self._interrupt_payload(snapshot)
        if pending is not None:
            state["interrupt"] = pending
            state["submission_status"] = (
                "awaiting_reservation_confirmation"
                if pending.get("type") == "reservation_confirmation"
                else "awaiting_reservation_modification_confirmation"
                if pending.get("type") == "reservation_modification_confirmation"
                else "awaiting_reservation_cancellation_confirmation"
                if pending.get("type") == "reservation_cancellation_confirmation" else "awaiting_confirmation"
            )
            state["workflow_status"] = "interrupted"
        elif state.get("submission_status") in {"submitted", "cancelled"}:
            state["workflow_status"] = "completed"
        elif state.get("submission_status") == "failed":
            state["workflow_status"] = "failed"
        elif not snapshot.next:
            state["workflow_status"] = "completed"
        else:
            state["workflow_status"] = state.get("submission_status", "completed")
        return state  # type: ignore[return-value]

    def _snapshot(self, thread_id: str):
        if not self._thread_exists(thread_id):
            raise GraphAssistantError("Unknown workflow thread.")
        return self.graph.get_state(self._config(thread_id))

    def _thread_exists(self, thread_id: str) -> bool:
        snapshot = self.graph.get_state(self._config(thread_id))
        return bool(snapshot.values)

    def close(self) -> None:
        """Close the SQLite saver connection owned by this assistant."""
        if self._checkpoint_connection is not None:
            self._checkpoint_connection.close()
            self._checkpoint_connection = None

    def get_history(self, thread_id: str) -> list[dict[str, Any]]:
        """Return checkpoint metadata and a small inspectable state summary, newest first."""
        if not self._thread_exists(thread_id):
            raise GraphAssistantError("Unknown workflow thread.")
        history: list[dict[str, Any]] = []
        for snapshot in self.graph.get_state_history(self._config(thread_id)):
            history.append({
                "checkpoint_id": snapshot.config.get("configurable", {}).get("checkpoint_id"),
                "created_at": snapshot.created_at,
                "next": list(snapshot.next),
                "metadata": dict(snapshot.metadata),
                "state": dict(snapshot.values),
            })
        return history

    @staticmethod
    def _config(thread_id: str) -> dict[str, dict[str, str]]:
        return {"configurable": {"thread_id": thread_id}}

    @staticmethod
    def _interrupt_payload(snapshot: Any) -> dict[str, Any] | None:
        for task in snapshot.tasks:
            for pending in task.interrupts:
                value = pending.value
                return value if isinstance(value, dict) else {"message": str(value)}
        return None

    def mermaid(self) -> str:
        """Return the compiled graph's actual Mermaid diagram for the learning UI."""
        return self.graph.get_graph().draw_mermaid()

    def classify_intent(self, state: RestaurantState) -> dict[str, Any]:
        if re.search(r"\b(?:order|add)\b", state["user_message"], flags=re.IGNORECASE):
            return {"intent": "order_request", "reservation_request": {}, "reservation_slots": [], "execution_path": ["classify_intent"]}
        if re.search(r"\b(?:reservation|reserve|booking|book(?:\s+(?:a\s+)?table)?|availability)\b", state["user_message"], flags=re.IGNORECASE) or state.get("reservation_request") or state.get("reservation_lookup_authorization") or state.get("reservation_modification_authorization") or state.get("reservation_cancellation_authorization"):
            return {"intent": "reservation_request", "execution_path": ["classify_intent"]}
        if re.search(r"\b(?:recommend|suggest|pair(?:ing|ings)?|in the mood|vegetarian|vegan|spicy|light|dessert)\b", state["user_message"], flags=re.IGNORECASE):
            return {"intent": "recommendation_request", "execution_path": ["classify_intent"]}
        try:
            structured = self.model.with_structured_output(IntentDecision)
            decision = self._as_model(IntentDecision, structured.invoke([
                HumanMessage(content=(
                    "Classify this restaurant message as exactly one intent: menu_question for menu, "
                    "dish, category, or price questions; order_request for a request to order dishes; "
                    "reservation_request for table reservation or availability questions; recommendation_request for dish suggestions or dietary preferences; unsupported for everything else. Prior conversation: "
                    + self._history_text(state) + " Message: " + state["user_message"]
                ))
            ]))
            update: dict[str, Any] = {"intent": decision.intent, "execution_path": ["classify_intent"]}
            if decision.intent != "reservation_request":
                update.update({"reservation_request": {}, "reservation_slots": []})
            return update
        except Exception as error:
            return {
                "intent": "unsupported",
                "errors": [f"Could not classify the request: {error}"],
                "execution_path": ["classify_intent"],
            }

    def answer_recommendation(self, state: RestaurantState) -> dict[str, Any]:
        message = state["user_message"]
        budget = None
        match = re.search(r"(?:under|below|up to|at most)\s*(?:₹|rs\.?|inr\s*)?([0-9]+)", message, flags=re.IGNORECASE)
        if match:
            budget = int(match.group(1)) * 100
        dietary = [term for term in ("vegetarian", "vegan", "pescatarian") if re.search(rf"\b{term}\b", message, re.IGNORECASE)]
        allergens = re.findall(r"(?:allergy to|allergic to|without)\s+([a-z]+)", message, flags=re.IGNORECASE)
        with closing(get_connection(self.database_path)) as db:
            result = recommend(db, RecommendationRequest(preference_text=message, dietary_requirements=dietary, allergen_exclusions=allergens, budget_minor=budget, demonstration_mode=not bool(allergens)))
        results = [{"menu_item_id": item.menu_item_id, "name": item.name, "description": item.description, "price_minor": item.price_minor, "category": item.category, "score": item.score, "matched_preferences": list(item.matched_preferences), "metadata": item.metadata} for item in result.results]
        return {"response": result.message, "recommendation_results": results, "execution_path": ["answer_recommendation"]}

    def reservation_workflow(self, state: RestaurantState) -> dict[str, Any]:
        """Run the isolated availability-only subgraph with parent checkpoint state."""
        result = self.reservation_graph.invoke({
            "user_message": state["user_message"],
            "conversation_messages": state.get("conversation_messages", []),
            "reservation_operation": state.get("reservation_operation"),
            "reservation_request": state.get("reservation_request", {}),
            "reservation_slots": [],
            "reservation_draft": state.get("reservation_draft", {}),
            "reservation_booking_payload": state.get("reservation_booking_payload", {}),
            "reservation_confirmation_key": state.get("reservation_confirmation_key", ""),
            "reservation_lookup_authorization": state.get("reservation_lookup_authorization", {}),
            "reservation_modification_authorization": state.get("reservation_modification_authorization", {}),
            "reservation_modification_payload": state.get("reservation_modification_payload", {}),
            "reservation_modification_confirmation_key": state.get("reservation_modification_confirmation_key", ""),
            "reservation_cancellation_authorization": state.get("reservation_cancellation_authorization", {}),
            "reservation_cancellation_payload": state.get("reservation_cancellation_payload", {}),
            "reservation_cancellation_confirmation_key": state.get("reservation_cancellation_confirmation_key", ""),
            "execution_path": [],
            "errors": [],
        })
        output = dict(result)
        output["user_message"] = _redact_sensitive_text(state["user_message"])
        output["execution_path"] = ["reservation_workflow", *output.get("execution_path", [])]
        return output

    def classify_reservation_operation(self, state: ReservationWorkflowState) -> dict[str, Any]:
        message = state["user_message"].casefold()
        keyword_operation: ReservationOperation | None = None
        if any(word in message for word in ("cancel", "cancelled")):
            keyword_operation = "cancel"
        elif any(word in message for word in ("change", "modify", "reschedule")):
            keyword_operation = "modify"
        elif any(word in message for word in ("find my", "lookup", "retrieve")):
            keyword_operation = "retrieve"
        elif any(phrase in message for phrase in ("availability", "available", "what times", "which times", "check a table")):
            keyword_operation = "availability"
        elif any(word in message for word in ("book", "reserve")):
            keyword_operation = "create"
        if keyword_operation is not None:
            return {"reservation_operation": keyword_operation, "execution_path": ["classify_reservation_operation"]}
        if state.get("reservation_operation") == "availability":
            return {"reservation_operation": "availability", "execution_path": ["classify_reservation_operation"]}
        if state.get("reservation_operation") == "create":
            return {"reservation_operation": "create", "execution_path": ["classify_reservation_operation"]}
        if state.get("reservation_operation") == "retrieve":
            return {"reservation_operation": "retrieve", "execution_path": ["classify_reservation_operation"]}
        if state.get("reservation_operation") == "modify":
            return {"reservation_operation": "modify", "execution_path": ["classify_reservation_operation"]}
        if state.get("reservation_operation") == "cancel":
            return {"reservation_operation": "cancel", "execution_path": ["classify_reservation_operation"]}
        try:
            structured = self.model.with_structured_output(ReservationOperationDecision)
            decision = self._as_model(ReservationOperationDecision, structured.invoke([
                HumanMessage(content=(
                    "Classify the reservation request as one operation: availability, create, retrieve, modify, cancel, or unknown. "
                    "Use availability for a prospective request to book or check tables. Message: " + state["user_message"]
                ))
            ]))
            return {"reservation_operation": decision.operation, "execution_path": ["classify_reservation_operation"]}
        except Exception as error:
            return {"reservation_operation": "unknown", "errors": [f"Could not classify reservation operation: {error}"], "execution_path": ["classify_reservation_operation"]}

    def extract_reservation_details(self, state: ReservationWorkflowState) -> dict[str, Any]:
        previous = dict(state.get("reservation_request", {}))
        extracted = self._reservation_details_from_message(state["user_message"])
        try:
            structured = self.model.with_structured_output(ReservationDetailsExtraction)
            proposal = self._as_model(ReservationDetailsExtraction, structured.invoke([
                HumanMessage(content=(
                    "Extract only reservation date, local time preference, and party size. Do not invent values. "
                    "Dates may be ISO YYYY-MM-DD, today, or tomorrow. Time may be omitted. Prior conversation: "
                    + self._history_text(state) + " Message: " + state["user_message"]
                ))
            ])).model_dump()
            extracted.update({key: value for key, value in proposal.items() if value is not None})
        except Exception:
            pass
        previous.update({key: value for key, value in extracted.items() if value is not None})
        return {"reservation_request": previous, "execution_path": ["extract_reservation_details"]}

    def validate_reservation_details(self, state: ReservationWorkflowState) -> dict[str, Any]:
        details = dict(state.get("reservation_request", {}))
        errors: list[str] = []
        now = self.now_provider().astimezone(restaurant_timezone())
        raw_date = details.get("date")
        resolved_date, date_error = self._resolve_reservation_date(raw_date, now.date())
        if date_error:
            errors.append(date_error)
        else:
            details["date"] = resolved_date
        party = details.get("party_size")
        if isinstance(party, bool) or not isinstance(party, int):
            errors.append("Please tell me how many guests (1–8) are in your party.")
        elif not 1 <= party <= 8:
            errors.append("Party size must be between 1 and 8 guests.")
        raw_time = details.get("time_preference")
        normalized_time, time_error = self._normalize_reservation_time(raw_time)
        if time_error:
            errors.append(time_error)
        elif normalized_time is not None:
            details["time_preference"] = normalized_time
        if state.get("reservation_operation") == "create":
            if normalized_time is None and not time_error:
                errors.append("Please choose a specific reservation time, such as 19:00.")
            try:
                details["guest_name"] = normalize_guest_name(details.get("guest_name"))
            except Exception:
                errors.append("Please provide the guest name for this reservation.")
            try:
                details["guest_contact"] = normalize_guest_contact(details.get("guest_contact"))
            except Exception:
                errors.append("Please provide an email address or phone number for this reservation.")
        if errors:
            return {"reservation_request": details, "errors": errors, "execution_path": ["validate_reservation_details"]}
        return {"reservation_request": details, "errors": [], "execution_path": ["validate_reservation_details"]}

    def check_reservation_availability(self, state: ReservationWorkflowState) -> dict[str, Any]:
        details = state["reservation_request"]
        try:
            with closing(get_connection(self.database_path)) as connection:
                slots = find_available_slots(
                    connection, details["date"], details["party_size"],
                    now=self.now_provider(), time_zone=restaurant_timezone(),
                )
        except Exception as error:
            return {"reservation_slots": [], "response": str(error), "errors": [str(error)], "execution_path": ["check_reservation_availability"]}
        requested_time = details.get("time_preference")
        if state.get("reservation_operation") == "create":
            requested = next((slot for slot in slots if slot["start_at"][11:16] == requested_time), None)
            if requested is None:
                alternatives = slots[:3]
                response = (
                    self._reservation_slot_response(details, alternatives, f"cannot be booked at {requested_time}; genuine alternatives")
                    if alternatives else f"There are no available tables for {details['party_size']} guests on {details['date']}. Please try another date."
                )
                return {
                    "reservation_slots": slots, "reservation_draft": {}, "reservation_booking_payload": {},
                    "reservation_confirmation_key": "", "response": response,
                    "errors": [], "submission_status": "needs_reservation_selection",
                    "execution_path": ["check_reservation_availability"],
                }
            payload = {
                "guest_name": details["guest_name"], "guest_contact": details["guest_contact"],
                "start_at": requested["start_at"], "party_size": details["party_size"],
            }
            old_payload = state.get("reservation_booking_payload", {})
            key = state.get("reservation_confirmation_key", "") if all(
                old_payload.get(field) == value for field, value in payload.items()
            ) else secrets.token_urlsafe(18)
            payload["confirmation_key"] = key
            draft = {
                "status": "draft", "guest_name": payload["guest_name"], "party_size": payload["party_size"],
                "start_at": requested["start_at"], "end_at": requested["end_at"],
                "table_name": requested["table_name"], "table_capacity": requested["table_capacity"],
                "confirmation_required": True,
            }
            return {
                "reservation_slots": slots, "reservation_draft": draft, "reservation_booking_payload": payload,
                "reservation_confirmation_key": key, "response": "I prepared a reservation draft. Please review and explicitly approve it; no reservation has been created.",
                "errors": [], "submission_status": "awaiting_reservation_confirmation",
                "execution_path": ["check_reservation_availability"],
            }
        if not slots:
            response = f"There are no available tables for {details['party_size']} guests on {details['date']}. Please try another date."
        elif requested_time:
            requested = next((slot for slot in slots if slot["start_at"][11:16] == requested_time), None)
            if requested:
                response = self._reservation_slot_response(details, [requested], "is available")
            else:
                response = self._reservation_slot_response(details, slots[:3], f"is unavailable at {requested_time}; genuine alternatives")
        else:
            response = self._reservation_slot_response(details, slots[:5], "has these available times")
        return {"reservation_slots": slots, "response": response, "errors": [], "execution_path": ["check_reservation_availability"]}

    def clarify_reservation_details(self, state: ReservationWorkflowState) -> dict[str, Any]:
        return {"response": " ".join(state.get("errors", [])), "execution_path": ["clarify_reservation_details"]}

    def handle_unsupported_reservation_operation(self, state: ReservationWorkflowState) -> dict[str, Any]:
        operation = state.get("reservation_operation", "unknown")
        return {"response": f"I can check table availability and collect a prospective booking request, but {operation} reservations is not available in this conversation yet.", "execution_path": ["handle_unsupported_reservation_operation"]}

    def lookup_reservation(self, state: ReservationWorkflowState) -> dict[str, Any]:
        """Authorize one guest-safe lookup; no listing or write path exists here."""
        authorization = dict(state.get("reservation_lookup_authorization", {}))
        details = self._reservation_details_from_message(state["user_message"])
        if details.get("reference"):
            authorization["reference"] = details["reference"]
        if details.get("guest_contact"):
            authorization["guest_contact"] = details["guest_contact"]
        missing: list[str] = []
        if not authorization.get("reference"):
            missing.append("Please provide your reservation reference.")
        if not authorization.get("guest_contact"):
            missing.append("Please provide the email address or phone number used for the reservation.")
        if missing:
            authorization["pending"] = "1"
            return {"reservation_lookup_authorization": authorization, "response": " ".join(missing), "errors": missing, "execution_path": ["lookup_reservation"]}
        try:
            with closing(get_connection(self.database_path)) as connection:
                reservation = lookup_guest_reservation(connection, authorization["reference"], authorization["guest_contact"], time_zone=restaurant_timezone())
            result = {field: reservation[field] for field in ("reference", "guest_name", "party_size", "start_at", "end_at", "status", "table_name", "table_capacity")}
            return {"reservation_lookup_authorization": {}, "reservation_result": result, "response": f"I found reservation {result['reference']} for {result['start_at'][11:16]}.", "errors": [], "execution_path": ["lookup_reservation"]}
        except Exception:
            return {"reservation_lookup_authorization": {}, "reservation_result": {}, "response": "Reservation was not found.", "errors": [], "execution_path": ["lookup_reservation"]}

    def prepare_reservation_modification_draft(self, state: ReservationWorkflowState) -> dict[str, Any]:
        """Build a guest-safe, unapproved modification draft without writing a reservation."""
        authorization = dict(state.get("reservation_modification_authorization", {}))
        changes = self._reservation_details_from_message(state["user_message"])
        if changes.get("reference"):
            authorization["reference"] = changes["reference"]
        if changes.get("guest_contact"):
            authorization["guest_contact"] = changes["guest_contact"]
        missing: list[str] = []
        if not authorization.get("reference"):
            missing.append("Please provide your reservation reference.")
        if not authorization.get("guest_contact"):
            missing.append("Please provide the email address or phone number used for the reservation.")
        if missing:
            authorization["pending"] = "1"
            return {
                "reservation_modification_authorization": authorization,
                "response": " ".join(missing), "errors": missing,
                "execution_path": ["prepare_reservation_modification_draft"],
            }
        try:
            with closing(get_connection(self.database_path)) as connection:
                original = lookup_guest_reservation(
                    connection, authorization["reference"], authorization["guest_contact"],
                    time_zone=restaurant_timezone(),
                )
                proposed_start, proposed_party = self._proposed_modification(original, changes)
                slots = find_available_slots(
                    connection, proposed_start.date().isoformat(), proposed_party,
                    now=self.now_provider(), time_zone=restaurant_timezone(),
                    exclude_reservation_reference=original["reference"],
                )
                proposed_slot = next((slot for slot in slots if slot["start_at"] == proposed_start.isoformat()), None)
                if proposed_slot is None:
                    return {
                        "reservation_modification_authorization": authorization,
                        "reservation_draft": {}, "reservation_modification_payload": {},
                        "response": "That requested reservation time is unavailable. Please choose another time.",
                        "errors": [], "execution_path": ["prepare_reservation_modification_draft"],
                    }
            original_safe = self._guest_safe_reservation(original)
            proposed = {
                "reference": original["reference"], "guest_name": original["guest_name"],
                "party_size": proposed_party, "start_at": proposed_slot["start_at"],
                "end_at": proposed_slot["end_at"], "status": original["status"],
                "table_name": proposed_slot["table_name"], "table_capacity": proposed_slot["table_capacity"],
            }
            draft = {"status": "modification_draft", "original": original_safe, "proposed": proposed, "confirmation_required": True}
            expected_snapshot = {
                field: original[field] for field in ("id", "status", "party_size", "table_id", "updated_at")
            }
            payload = {
                "reference": original["reference"], "guest_contact": authorization["guest_contact"],
                "start_at": proposed_slot["start_at"], "party_size": proposed_party,
                "expected_snapshot": expected_snapshot,
            }
            old_payload = state.get("reservation_modification_payload", {})
            key = state.get("reservation_modification_confirmation_key", "") if all(
                old_payload.get(field) == value for field, value in payload.items()
            ) else secrets.token_urlsafe(18)
            return {
                "reservation_modification_authorization": {}, "reservation_modification_payload": payload,
                "reservation_modification_confirmation_key": key,
                "reservation_draft": draft,
                "response": "I prepared a reservation modification draft. Please review it; no reservation has been changed.",
                "errors": [], "submission_status": "awaiting_reservation_modification_confirmation",
                "execution_path": ["prepare_reservation_modification_draft"],
            }
        except Exception as error:
            # Authorization failures deliberately share the lookup response. Validation remains actionable.
            if str(error) == "Reservation was not found.":
                return {
                    "reservation_modification_authorization": {}, "reservation_modification_payload": {},
                    "reservation_draft": {}, "response": "Reservation was not found.", "errors": [],
                    "execution_path": ["prepare_reservation_modification_draft"],
                }
            return {
                "reservation_modification_authorization": authorization,
                "reservation_draft": {}, "reservation_modification_payload": {}, "response": str(error),
                "errors": [str(error)], "execution_path": ["prepare_reservation_modification_draft"],
            }

    def _proposed_modification(self, original: dict[str, Any], changes: dict[str, Any]) -> tuple[datetime, int]:
        """Apply only explicit guest changes to an already-authorized reservation."""
        original_start = datetime.fromisoformat(original["start_at"])
        party = changes.get("party_size", original["party_size"])
        if isinstance(party, bool) or not isinstance(party, int) or not 1 <= party <= 8:
            raise ValueError("Party size must be between 1 and 8 guests.")
        raw_date = changes.get("date")
        if raw_date is None:
            target_date = original_start.date()
        else:
            target_date_value, date_error = self._resolve_reservation_date(
                raw_date, self.now_provider().astimezone(restaurant_timezone()).date(),
            )
            if date_error or target_date_value is None:
                raise ValueError(date_error or "Please provide a specific reservation date.")
            target_date = date.fromisoformat(target_date_value)
        raw_time = changes.get("time_preference")
        if raw_time is None:
            target_time = original_start.timetz().replace(tzinfo=None)
        else:
            time_value, time_error = self._normalize_reservation_time(raw_time)
            if time_error or time_value is None:
                raise ValueError(time_error or "Please provide a specific reservation time.")
            target_time = datetime.strptime(time_value, "%H:%M").time()
        return datetime.combine(target_date, target_time, tzinfo=original_start.tzinfo), party

    def prepare_reservation_cancellation_draft(self, state: ReservationWorkflowState) -> dict[str, Any]:
        """Authorize and display a cancellation draft; cancellation remains approval-gated."""
        authorization = dict(state.get("reservation_cancellation_authorization", {}))
        details = self._reservation_details_from_message(state["user_message"])
        if details.get("reference"):
            authorization["reference"] = details["reference"]
        if details.get("guest_contact"):
            authorization["guest_contact"] = details["guest_contact"]
        missing: list[str] = []
        if not authorization.get("reference"):
            missing.append("Please provide your reservation reference.")
        if not authorization.get("guest_contact"):
            missing.append("Please provide the email address or phone number used for the reservation.")
        if missing:
            authorization["pending"] = "1"
            return {
                "reservation_cancellation_authorization": authorization,
                "response": " ".join(missing), "errors": missing,
                "execution_path": ["prepare_reservation_cancellation_draft"],
            }
        try:
            with closing(get_connection(self.database_path)) as connection:
                reservation = lookup_guest_reservation(
                    connection, authorization["reference"], authorization["guest_contact"],
                    time_zone=restaurant_timezone(),
                )
            current = self.now_provider().astimezone(restaurant_timezone())
            if reservation["status"] != "confirmed":
                raise ValueError("Only confirmed reservations can be cancelled.")
            if datetime.fromisoformat(reservation["start_at"]) <= current:
                raise ValueError("Reservations can only be cancelled before they start.")
            safe_reservation = self._guest_safe_reservation(reservation)
            payload = {
                "reference": reservation["reference"], "guest_contact": authorization["guest_contact"],
                "expected_snapshot": {
                    field: reservation[field] for field in ("id", "status", "party_size", "table_id", "updated_at")
                },
            }
            old_payload = state.get("reservation_cancellation_payload", {})
            key = state.get("reservation_cancellation_confirmation_key", "") if all(
                old_payload.get(field) == value for field, value in payload.items()
            ) else secrets.token_urlsafe(18)
            return {
                "reservation_cancellation_authorization": {}, "reservation_cancellation_payload": payload,
                "reservation_cancellation_confirmation_key": key,
                "reservation_draft": {"status": "cancellation_draft", "reservation": safe_reservation, "confirmation_required": True},
                "response": "I prepared a reservation cancellation draft. Please review it; no reservation has been cancelled.",
                "errors": [], "submission_status": "awaiting_reservation_cancellation_confirmation",
                "execution_path": ["prepare_reservation_cancellation_draft"],
            }
        except Exception as error:
            if str(error) == "Reservation was not found.":
                return {
                    "reservation_cancellation_authorization": {}, "reservation_cancellation_payload": {},
                    "reservation_cancellation_confirmation_key": "", "reservation_draft": {},
                    "response": "Reservation was not found.", "errors": [],
                    "execution_path": ["prepare_reservation_cancellation_draft"],
                }
            return self._cleared_cancellation_state(
                "reservation_cancellation_ineligible", str(error), "prepare_reservation_cancellation_draft",
            )

    @staticmethod
    def _guest_safe_reservation(reservation: dict[str, Any]) -> dict[str, Any]:
        return {field: reservation[field] for field in (
            "reference", "guest_name", "party_size", "start_at", "end_at", "status", "table_name", "table_capacity",
        )}

    def answer_menu_question(self, state: RestaurantState) -> dict[str, Any]:
        try:
            answer = self.menu_assistant.ask(state["user_message"], state.get("conversation_messages", []))
            return {"response": answer["response"], "execution_path": ["answer_menu_question"]}
        except AssistantError as error:
            return {"response": str(error), "errors": [str(error)], "execution_path": ["answer_menu_question"]}

    def extract_order_items(self, state: RestaurantState) -> dict[str, Any]:
        contextual = self._resolve_reference(state)
        if contextual is not None:
            if not contextual:
                return {"requested_items": [], "errors": ["Please name the exact dish you mean."], "execution_path": ["extract_order_items"]}
            return {"requested_items": contextual, "errors": [], "execution_path": ["extract_order_items"]}
        available_menu = self._available_menu_items()
        fallback = self._fallback_requested_items(state["user_message"], available_menu)
        if fallback is not None:
            errors = [] if fallback else ["Please name at least one menu item and its quantity."]
            return {"requested_items": fallback, "errors": errors, "execution_path": ["extract_order_items"]}
        try:
            structured = self.model.with_structured_output(OrderItemExtraction)
            extracted = self._as_model(OrderItemExtraction, structured.invoke([
                HumanMessage(content=(
                    "Extract requested restaurant order items and quantities. Do not add or guess items. "
                    "For example, 'Order 2 Wild Mushroom Risotto' means one item with name "
                    "'Wild Mushroom Risotto' and quantity 2. Return an empty items list only when "
                    "no item and quantity are clear. Prior conversation: " + self._history_text(state)
                    + " User message: " + state["user_message"]
                ))
            ]))
            items = [item.model_dump() for item in extracted.items]
            errors = [] if items else ["Please name at least one menu item and its quantity."]
            return {"requested_items": items, "errors": errors, "execution_path": ["extract_order_items"]}
        except (PydanticValidationError, ValueError, TypeError, AttributeError) as error:
            return {
                "requested_items": [],
                "errors": [f"Could not read the requested items: {error}"],
                "execution_path": ["extract_order_items"],
            }

    def validate_order_items(self, state: RestaurantState) -> dict[str, Any]:
        requested = state.get("requested_items", [])
        if not requested:
            return {"invalid_items": [], "execution_path": ["validate_order_items"]}
        with closing(get_connection(self.database_path)) as connection:
            by_name = {item["name"].casefold(): item for item in get_all_menu_items(connection)}
            valid_requests: list[dict[str, int]] = []
            invalid: list[dict[str, str]] = []
            for item in requested:
                name = str(item.get("name", "")).strip()
                quantity = item.get("quantity")
                menu_item = by_name.get(name.casefold())
                if menu_item is None:
                    invalid.append({"name": name or "unnamed item", "reason": "not found on the menu"})
                elif not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                    invalid.append({"name": menu_item["name"], "reason": "quantity must be a positive integer"})
                elif not menu_item["is_available"]:
                    invalid.append({"name": menu_item["name"], "reason": "currently unavailable"})
                else:
                    valid_requests.append({"menu_item_id": menu_item["id"], "quantity": quantity})
            if invalid:
                return {"invalid_items": invalid, "execution_path": ["validate_order_items"]}
            # Delegate canonical availability and price snapshots to the existing order service.
            validated = validate_selected_menu_items(connection, valid_requests)
        return {"validated_items": validated, "invalid_items": [], "execution_path": ["validate_order_items"]}

    def calculate_total(self, state: RestaurantState) -> dict[str, Any]:
        return {
            "total_amount": calculate_order_total(state.get("validated_items", [])),
            "last_resolved_items": state.get("validated_items", []),
            "execution_path": ["calculate_total"],
        }

    def request_clarification(self, state: RestaurantState) -> dict[str, Any]:
        problems = state.get("invalid_items", [])
        if problems:
            details = "; ".join(f"{item['name']}: {item['reason']}" for item in problems)
            response = f"I need a clarification before I can prepare a draft: {details}."
        else:
            response = "Please tell me the exact menu item name and a positive quantity for each item."
        return {"response": response, "execution_path": ["request_clarification"]}

    def generate_order_draft(self, state: RestaurantState) -> dict[str, Any]:
        draft = {
            "status": "draft",
            "items": state.get("validated_items", []),
            "total_amount": state.get("total_amount", 0),
            "confirmation_required": True,
        }
        context_error = self._ordering_context_error(state.get("ordering_channel", ""), state.get("table_number"))
        if context_error:
            return {
                "order_draft": draft,
                "submission_status": "needs_ordering_context",
                "response": context_error,
                "execution_path": ["generate_order_draft"],
            }
        return {
            "order_draft": draft,
            "submission_status": "awaiting_confirmation",
            "response": "I prepared a draft. Please review and explicitly confirm it; it has not been submitted.",
            "execution_path": ["generate_order_draft"],
        }

    def confirm_order(self, state: RestaurantState) -> dict[str, Any]:
        """Pause here; this node deliberately does not perform a database write."""
        decision = interrupt({
            "type": "order_confirmation",
            "items": state.get("validated_items", []),
            "total_amount": state.get("total_amount", 0),
            "channel": state.get("ordering_channel"),
            "table_number": state.get("table_number"),
            "message": "Approve or reject this unsubmitted order draft.",
        })
        if decision not in {"approve", "reject"}:
            # API validation prevents this; retaining the guard keeps direct graph use safe.
            return {
                "approval_decision": "reject",
                "submission_status": "rejected",
                "errors": ["Invalid approval decision."],
                "execution_path": ["confirm_order"],
            }
        return {"approval_decision": decision, "execution_path": ["confirm_order"]}

    def submit_order(self, state: RestaurantState) -> dict[str, Any]:
        """Revalidate the draft immediately before the single deterministic write."""
        try:
            requested = [
                {"menu_item_id": item["menu_item_id"], "quantity": item["quantity"]}
                for item in state.get("validated_items", [])
            ]
            with closing(get_connection(self.database_path)) as connection:
                current_items = validate_selected_menu_items(connection, requested)
                current_total = calculate_order_total(current_items)
                old_items = state.get("validated_items", [])
                if current_items != old_items or current_total != state.get("total_amount"):
                    draft = {
                        "status": "draft",
                        "items": current_items,
                        "total_amount": current_total,
                        "confirmation_required": True,
                    }
                    return {
                        "validated_items": current_items,
                        "total_amount": current_total,
                        "order_draft": draft,
                        "approval_decision": None,
                        "submission_status": "awaiting_confirmation",
                        "response": "The menu changed. Please review and confirm the updated draft.",
                        "execution_path": ["submit_order"],
                    }
                order = create_order(
                    connection,
                    channel=state["ordering_channel"],
                    table_number=state.get("table_number"),
                    items=requested,
                    confirmed=True,
                )
            return {
                "order_id": order["id"],
                "submission_status": "submitted",
                "response": f"Order #{order['id']} has been submitted.",
                "execution_path": ["submit_order"],
            }
        except Exception as error:
            return {
                "submission_status": "failed",
                "response": "The order could not be submitted. Please start a new draft.",
                "errors": [str(error)],
                "execution_path": ["submit_order"],
            }

    def cancel_order(self, _state: RestaurantState) -> dict[str, Any]:
        return {
            "submission_status": "cancelled",
            "response": "The order draft was cancelled; no order was created.",
            "execution_path": ["cancel_order"],
        }

    def confirm_reservation(self, state: RestaurantState) -> dict[str, Any]:
        """Pause with a public-safe draft; the write happens only after resume."""
        draft = state.get("reservation_draft", {})
        key = state.get("reservation_confirmation_key", "")
        if not draft or not key:
            return {"submission_status": "failed", "response": "The reservation draft is no longer available. Please start again.", "execution_path": ["confirm_reservation"]}
        decision = interrupt({
            "type": "reservation_confirmation", "confirmation_key": key,
            "draft": draft, "message": "Approve or reject this unsubmitted reservation draft.",
        })
        if decision not in {"approve", "reject"}:
            return {"reservation_approval_decision": "reject", "submission_status": "rejected", "errors": ["Invalid approval decision."], "execution_path": ["confirm_reservation"]}
        return {"reservation_approval_decision": decision, "execution_path": ["confirm_reservation"]}

    def submit_reservation(self, state: RestaurantState) -> dict[str, Any]:
        """Perform the one deterministic, idempotent reservation write after approval."""
        payload = dict(state.get("reservation_booking_payload", {}))
        key = state.get("reservation_confirmation_key", "")
        if not payload or payload.get("confirmation_key") != key:
            return {"submission_status": "failed", "response": "The reservation draft is no longer available. Please start again.", "execution_path": ["submit_reservation"]}
        try:
            with closing(get_connection(self.database_path)) as connection:
                reservation = create_reservation(
                    connection, **payload, now=self.now_provider(), time_zone=restaurant_timezone(),
                )
            result = {field: reservation[field] for field in ("reference", "guest_name", "party_size", "start_at", "end_at", "status", "table_name", "table_capacity")}
            return {
                "reservation_result": result, "reservation_draft": {}, "reservation_booking_payload": {},
                "reservation_confirmation_key": "", "reservation_approval_decision": None,
                "submission_status": "reservation_submitted", "response": f"Reservation {result['reference']} is confirmed for {result['start_at'][11:16]}.",
                "execution_path": ["submit_reservation"],
            }
        except Exception as error:
            message = str(error)
            if "No suitable table" in message:
                details = state.get("reservation_request", {})
                with closing(get_connection(self.database_path)) as connection:
                    alternatives = find_available_slots(connection, details.get("date"), details.get("party_size"), now=self.now_provider(), time_zone=restaurant_timezone())
                return {
                    "reservation_slots": alternatives, "reservation_draft": {}, "reservation_booking_payload": {},
                    "reservation_confirmation_key": "", "reservation_approval_decision": None,
                    "submission_status": "needs_reservation_selection",
                    "response": self._reservation_slot_response(details, alternatives[:3], "is no longer available; genuine alternatives") if alternatives else "That time is no longer available and there are no alternatives for this date.",
                    "execution_path": ["submit_reservation"],
                }
            return {
                "reservation_approval_decision": None, "submission_status": "awaiting_reservation_confirmation",
                "response": "We could not confirm the reservation. Please approve the same draft again to retry.",
                "errors": ["Reservation submission needs a retry."], "execution_path": ["submit_reservation"],
            }

    def cancel_reservation(self, _state: RestaurantState) -> dict[str, Any]:
        return {
            "reservation_draft": {}, "reservation_booking_payload": {}, "reservation_confirmation_key": "",
            "reservation_approval_decision": None, "submission_status": "reservation_rejected",
            "response": "The reservation draft was rejected; no reservation was created.",
            "execution_path": ["cancel_reservation"],
        }

    def confirm_reservation_modification(self, state: RestaurantState) -> dict[str, Any]:
        """Pause a modification draft; authorization alone is never approval."""
        draft = state.get("reservation_draft", {})
        payload = state.get("reservation_modification_payload", {})
        key = state.get("reservation_modification_confirmation_key", "")
        if draft.get("status") != "modification_draft" or not payload or not key:
            return self._cleared_modification_state(
                "failed", "The reservation modification draft is no longer available. Please start again.",
                "confirm_reservation_modification",
            )
        decision = interrupt({
            "type": "reservation_modification_confirmation", "confirmation_key": key,
            "draft": draft, "message": "Approve or reject this unsubmitted reservation modification draft.",
        })
        if decision not in {"approve", "reject"}:
            return self._cleared_modification_state(
                "reservation_modification_rejected", "The reservation modification draft was rejected; no reservation was changed.",
                "confirm_reservation_modification",
            )
        return {
            "reservation_modification_approval_decision": decision,
            "execution_path": ["confirm_reservation_modification"],
        }

    def submit_reservation_modification(self, state: RestaurantState) -> dict[str, Any]:
        """Apply one approved draft through the deterministic, stale-protected service."""
        payload = dict(state.get("reservation_modification_payload", {}))
        if not payload or not state.get("reservation_modification_confirmation_key"):
            return self._cleared_modification_state(
                "failed", "The reservation modification draft is no longer available. Please start again.",
                "submit_reservation_modification",
            )
        try:
            with closing(get_connection(self.database_path)) as connection:
                reservation = modify_guest_reservation(
                    connection,
                    payload["reference"],
                    payload["guest_contact"],
                    start_at=payload["start_at"], party_size=payload["party_size"],
                    expected_snapshot=payload["expected_snapshot"],
                    now=self.now_provider(), time_zone=restaurant_timezone(),
                )
            result = self._guest_safe_reservation(reservation)
            update = self._cleared_modification_state(
                "reservation_modified",
                f"Reservation {result['reference']} was updated for {result['start_at'][11:16]}.",
                "submit_reservation_modification",
            )
            update["reservation_result"] = result
            return update
        except Exception as error:
            message = str(error)
            if "No suitable table" in message:
                return self._cleared_modification_state(
                    "reservation_modification_unavailable",
                    "That requested reservation time is no longer available. No reservation was changed.",
                    "submit_reservation_modification",
                )
            if "changed since this draft" in message:
                # A prior execution may have persisted before its graph checkpoint completed.
                # Do not replay the write or attribute an indistinguishable external change to this draft.
                return self._cleared_modification_state(
                    "reservation_modification_outcome_unknown",
                    "This modification draft is no longer current. No retry was made; please look up the reservation and prepare a new draft if needed.",
                    "submit_reservation_modification",
                )
            if message == "Reservation was not found.":
                return self._cleared_modification_state(
                    "reservation_modification_failed", "Reservation was not found.", "submit_reservation_modification",
                )
            return self._cleared_modification_state(
                "reservation_modification_outcome_unknown",
                "We could not determine whether this modification was applied. No retry was made; please look up the reservation.",
                "submit_reservation_modification",
            )

    def cancel_reservation_modification(self, _state: RestaurantState) -> dict[str, Any]:
        return self._cleared_modification_state(
            "reservation_modification_rejected", "The reservation modification draft was rejected; no reservation was changed.",
            "cancel_reservation_modification",
        )

    def confirm_reservation_cancellation(self, state: RestaurantState) -> dict[str, Any]:
        draft = state.get("reservation_draft", {})
        payload = state.get("reservation_cancellation_payload", {})
        key = state.get("reservation_cancellation_confirmation_key", "")
        if draft.get("status") != "cancellation_draft" or not payload or not key:
            return self._cleared_cancellation_state(
                "failed", "The reservation cancellation draft is no longer available. Please start again.",
                "confirm_reservation_cancellation",
            )
        decision = interrupt({
            "type": "reservation_cancellation_confirmation", "confirmation_key": key,
            "draft": draft, "message": "Approve or reject this unsubmitted reservation cancellation draft.",
        })
        if decision not in {"approve", "reject"}:
            return self._cleared_cancellation_state(
                "reservation_cancellation_rejected", "The reservation cancellation draft was rejected; no reservation was cancelled.",
                "confirm_reservation_cancellation",
            )
        return {"reservation_cancellation_approval_decision": decision, "execution_path": ["confirm_reservation_cancellation"]}

    def submit_reservation_cancellation(self, state: RestaurantState) -> dict[str, Any]:
        """Apply an approved cancellation once, with service-side snapshot authorization."""
        payload = dict(state.get("reservation_cancellation_payload", {}))
        if not payload or not state.get("reservation_cancellation_confirmation_key"):
            return self._cleared_cancellation_state(
                "failed", "The reservation cancellation draft is no longer available. Please start again.",
                "submit_reservation_cancellation",
            )
        try:
            with closing(get_connection(self.database_path)) as connection:
                reservation = cancel_guest_reservation(
                    connection, payload["reference"], payload["guest_contact"],
                    expected_snapshot=payload["expected_snapshot"], now=self.now_provider(), time_zone=restaurant_timezone(),
                )
            result = self._guest_safe_reservation(reservation)
            update = self._cleared_cancellation_state(
                "reservation_cancelled", f"Reservation {result['reference']} has been cancelled.",
                "submit_reservation_cancellation",
            )
            update["reservation_result"] = result
            return update
        except Exception as error:
            message = str(error)
            if "changed since this draft" in message:
                return self._cleared_cancellation_state(
                    "reservation_cancellation_outcome_unknown",
                    "This cancellation draft is no longer current. No retry was made; please look up the reservation.",
                    "submit_reservation_cancellation",
                )
            if message == "Reservation was not found.":
                return self._cleared_cancellation_state(
                    "reservation_cancellation_failed", "Reservation was not found.", "submit_reservation_cancellation",
                )
            return self._cleared_cancellation_state(
                "reservation_cancellation_outcome_unknown",
                "We could not determine whether this cancellation was applied. No retry was made; please look up the reservation.",
                "submit_reservation_cancellation",
            )

    def cancel_reservation_cancellation(self, _state: RestaurantState) -> dict[str, Any]:
        return self._cleared_cancellation_state(
            "reservation_cancellation_rejected", "The reservation cancellation draft was rejected; no reservation was cancelled.",
            "cancel_reservation_cancellation",
        )

    @staticmethod
    def _cleared_modification_state(status: str, response: str, node: str) -> dict[str, Any]:
        """Remove guest authorization and draft-bound execution material at terminal outcomes."""
        return {
            "reservation_draft": {}, "reservation_modification_payload": {},
            "reservation_modification_authorization": {}, "reservation_modification_confirmation_key": "",
            "reservation_modification_approval_decision": None, "submission_status": status,
            "response": response, "errors": [], "execution_path": [node],
        }

    @staticmethod
    def _cleared_cancellation_state(status: str, response: str, node: str) -> dict[str, Any]:
        return {
            "reservation_draft": {}, "reservation_cancellation_payload": {},
            "reservation_cancellation_authorization": {}, "reservation_cancellation_confirmation_key": "",
            "reservation_cancellation_approval_decision": None, "submission_status": status,
            "response": response, "errors": [], "execution_path": [node],
        }

    def handle_unsupported_request(self, state: RestaurantState) -> dict[str, Any]:
        return {
            "response": "I can answer menu questions or prepare an unsubmitted order draft from exact menu items.",
            "execution_path": ["handle_unsupported_request"],
        }

    @staticmethod
    def _reservation_details_from_message(message: str) -> dict[str, Any]:
        details: dict[str, Any] = {}
        normalized = message.casefold()
        reference_match = re.search(r"\b(?:reference|ref(?:erence)?)\s*(?:is|:)?\s*([A-Za-z0-9_-]{6,200})\b", message, flags=re.IGNORECASE)
        if reference_match:
            details["reference"] = reference_match.group(1)
        date_match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", message)
        if date_match:
            details["date"] = date_match.group(0)
        elif re.search(r"\btomorrow\b", normalized):
            details["date"] = "tomorrow"
        elif re.search(r"\btoday\b", normalized):
            details["date"] = "today"
        elif re.search(r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|next\s+week)\b", normalized):
            details["date"] = "ambiguous"
        party_match = re.search(r"\b(\d+)\s*(?:guests?|people|persons?)\b", normalized)
        if party_match:
            details["party_size"] = int(party_match.group(1))
        time_match = re.search(r"\b(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)|\d{1,2}:\d{2})\b", normalized)
        if time_match:
            details["time_preference"] = time_match.group(1)
        elif any(word in normalized for word in ("morning", "afternoon", "evening", "around ")):
            details["time_preference"] = "ambiguous"
        name_match = re.search(r"\b(?:my name is|name is|i am)\s+([a-z][a-z' -]{1,80}?)(?:\s*(?:,|and|my email|email|contact|phone|$))", message, flags=re.IGNORECASE)
        if name_match:
            details["guest_name"] = name_match.group(1).strip()
        email_match = re.search(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b", message)
        if email_match:
            details["guest_contact"] = email_match.group(0)
        else:
            phone_match = re.search(r"\b(?:phone|contact)\s*(?:is|:)?\s*([+\d][\d -]{2,})", message, flags=re.IGNORECASE)
            if phone_match:
                details["guest_contact"] = phone_match.group(1).strip()
        return details

    @staticmethod
    def _resolve_reservation_date(value: Any, today: date) -> tuple[str | None, str | None]:
        if value is None:
            return None, "Please tell me the reservation date (for example, tomorrow or 2026-12-10)."
        if not isinstance(value, str):
            return None, "Please provide a specific reservation date."
        normalized = value.strip().casefold()
        if normalized == "ambiguous":
            return None, "Please provide a specific date as YYYY-MM-DD, today, or tomorrow."
        if normalized == "today":
            return today.isoformat(), None
        if normalized == "tomorrow":
            return (today.fromordinal(today.toordinal() + 1)).isoformat(), None
        try:
            return date.fromisoformat(normalized).isoformat(), None
        except ValueError:
            return None, "Please provide a specific date as YYYY-MM-DD, today, or tomorrow."

    @staticmethod
    def _normalize_reservation_time(value: Any) -> tuple[str | None, str | None]:
        if value is None:
            return None, None
        if not isinstance(value, str) or value.strip().casefold() == "ambiguous":
            return None, "Please provide a specific time such as 19:00, or omit it to see all available times."
        raw = value.strip().casefold().replace(".", "")
        match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", raw)
        if not match:
            return None, "Please provide a specific time such as 19:00, or omit it to see all available times."
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        meridiem = match.group(3)
        if meridiem == "pm" and hour != 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        if not 0 <= hour <= 23 or minute not in {0, 30}:
            return None, "Reservation times must be specific 30-minute times, such as 19:00."
        return f"{hour:02d}:{minute:02d}", None

    @staticmethod
    def _reservation_slot_response(details: dict[str, Any], slots: list[dict[str, Any]], lead: str) -> str:
        times = ", ".join(slot["start_at"][11:16] for slot in slots)
        return f"For {details['party_size']} guests on {details['date']}, {lead}: {times}. These are advisory only; no reservation has been created."

    @staticmethod
    def route_intent(state: RestaurantState) -> Intent:
        return state.get("intent", "unsupported")

    @staticmethod
    def route_reservation_operation(state: ReservationWorkflowState) -> Literal["availability", "create", "retrieve", "modify", "cancel", "unsupported"]:
        operation = state.get("reservation_operation")
        return operation if operation in {"availability", "create", "retrieve", "modify", "cancel"} else "unsupported"

    @staticmethod
    def route_reservation_validation(state: ReservationWorkflowState) -> Literal["available", "clarify"]:
        return "clarify" if state.get("errors") else "available"

    @staticmethod
    def route_reservation_workflow(state: RestaurantState) -> Literal["confirm", "confirm_modification", "confirm_cancellation", "end"]:
        if state.get("submission_status") == "awaiting_reservation_confirmation":
            return "confirm"
        if state.get("submission_status") == "awaiting_reservation_modification_confirmation":
            return "confirm_modification"
        if state.get("submission_status") == "awaiting_reservation_cancellation_confirmation":
            return "confirm_cancellation"
        return "end"

    @staticmethod
    def route_reservation_approval(state: RestaurantState) -> Literal["submit", "cancel"]:
        return "submit" if state.get("reservation_approval_decision") == "approve" else "cancel"

    @staticmethod
    def route_reservation_modification_approval(state: RestaurantState) -> Literal["submit", "cancel"]:
        return "submit" if state.get("reservation_modification_approval_decision") == "approve" else "cancel"

    @staticmethod
    def route_reservation_cancellation_approval(state: RestaurantState) -> Literal["submit", "cancel"]:
        return "submit" if state.get("reservation_cancellation_approval_decision") == "approve" else "cancel"

    @staticmethod
    def route_reservation_submission(state: RestaurantState) -> Literal["confirm", "end"]:
        return "confirm" if state.get("submission_status") == "awaiting_reservation_confirmation" else "end"

    @staticmethod
    def route_validation(state: RestaurantState) -> Literal["valid", "clarify"]:
        if state.get("invalid_items") or not state.get("validated_items"):
            return "clarify"
        return "valid"

    @staticmethod
    def route_draft(state: RestaurantState) -> Literal["confirm", "end"]:
        return "confirm" if state.get("submission_status") == "awaiting_confirmation" else "end"

    @staticmethod
    def route_approval(state: RestaurantState) -> Literal["submit", "cancel"]:
        return "submit" if state.get("approval_decision") == "approve" else "cancel"

    @staticmethod
    def route_submission(state: RestaurantState) -> Literal["end", "confirm"]:
        return "confirm" if state.get("submission_status") == "awaiting_confirmation" else "end"

    @staticmethod
    def _ordering_context_error(channel: str, table_number: str | None) -> str | None:
        if channel not in CHANNELS:
            return "Choose an ordering channel: waiter, qr, or phone."
        if channel == "phone" and table_number:
            return "Phone orders cannot include a table number."
        if channel in {"waiter", "qr"} and not (table_number and table_number.strip()):
            return "Waiter and QR orders require a table number."
        return None

    @staticmethod
    def _as_model(model_type: type[BaseModel], value: Any) -> BaseModel:
        return value if isinstance(value, model_type) else model_type.model_validate(value)

    @staticmethod
    def _history_text(state: RestaurantState) -> str:
        return " | ".join(turn["content"] for turn in state.get("conversation_messages", [])[-6:])

    def _available_menu_items(self) -> list[dict[str, Any]]:
        with closing(get_connection(self.database_path)) as connection:
            return [item for item in get_all_menu_items(connection) if item["is_available"]]

    @staticmethod
    def _fallback_requested_items(message: str, items: Sequence[dict[str, Any]]) -> list[dict[str, Any]] | None:
        """Parse only explicit quantity + exact menu-name phrases before asking the model."""
        quantities = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
        normalized = message.casefold()
        found: list[dict[str, Any]] = []
        for item in items:
            name = str(item["name"])
            match = re.search(rf"\b(?P<quantity>\d+|{'|'.join(quantities)})\s+(?:of\s+)?(?:the\s+)?{re.escape(name.casefold())}s?\b", normalized)
            if match:
                raw_quantity = match.group("quantity")
                quantity = int(raw_quantity) if raw_quantity.isdigit() else quantities[raw_quantity]
                found.append({"name": name, "quantity": quantity})
        if found:
            return found
        direct = re.fullmatch(r"\s*(?:please\s+)?(?:order|add)\s+(?P<quantity>\d+|zero|one|two|three|four|five)\s+(?P<name>[^.!?]+)[.!?]?\s*", normalized)
        if direct:
            raw_quantity = direct.group("quantity")
            quantity = int(raw_quantity) if raw_quantity.isdigit() else quantities[raw_quantity]
            requested_name = direct.group("name").strip()
            canonical = next(
                (str(item["name"]) for item in items if requested_name in {str(item["name"]).casefold(), f"{str(item['name']).casefold()}s"}),
                None,
            )
            if canonical is not None:
                return [{"name": canonical, "quantity": quantity}]
            if len(requested_name.split()) > 1:
                return [{"name": requested_name.title(), "quantity": quantity}]
            return None
        if any(re.search(rf"\b{re.escape(str(item['name']).casefold())}s?\b", normalized) for item in items):
            return []
        return None

    @staticmethod
    def _resolve_reference(state: RestaurantState) -> list[dict[str, Any]] | None:
        message = state["user_message"].casefold()
        if not any(word in message for word in ("that dish", "those", "first one", "first dish")):
            return None
        items = state.get("last_resolved_items", [])
        if "first" in message and items:
            selected = [items[0]]
        elif len(items) == 1:
            selected = items
        else:
            return []
        quantities = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
        quantity = next((value for word, value in quantities.items() if word in message), None)
        match = re.search(r"\b(\d+)\b", message)
        quantity = int(match.group(1)) if match else quantity
        if not quantity:
            return []
        return [{"name": item["name"], "quantity": quantity} for item in selected]


def invoke_restaurant_graph(
    database_path: str | Path, message: str, history: Sequence[dict[str, str]] = ()
) -> RestaurantState:
    """Small reusable entry point for API/UI callers that do not retain an instance."""
    return RestaurantGraphAssistant(database_path).invoke(message, history)


def _add_trace_metadata(metadata: dict[str, Any]) -> None:
    """Add safe runtime details only when a LangSmith run is active."""
    run_tree = get_current_run_tree()
    if run_tree is not None:
        run_tree.add_metadata(metadata)


def _redact_sensitive_text(value: str) -> str:
    """Keep common contact values out of checkpoints' conversational transcript and traces."""
    value = re.sub(r"\b[^\s@]+@[^\s@]+\.[^\s@]+\b", "[contact redacted]", value)
    return re.sub(r"\b(?:\+?\d[\d -]{6,}\d)\b", "[contact redacted]", value)
