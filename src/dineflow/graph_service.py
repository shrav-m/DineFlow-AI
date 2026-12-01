"""Explicit LangGraph workflow for safe menu help and order drafts."""

from __future__ import annotations

import operator
import os
import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import closing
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
from dineflow.order_service import CHANNELS, calculate_order_total, create_order, validate_selected_menu_items


Intent = Literal["menu_question", "order_request", "unsupported"]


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


class IntentDecision(BaseModel):
    intent: Intent


class RequestedItem(BaseModel):
    name: str = Field(min_length=1)
    quantity: int


class OrderItemExtraction(BaseModel):
    items: list[RequestedItem]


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
    ) -> None:
        self.database_path = Path(database_path)
        self.model_name = model_name or os.getenv("OLLAMA_MODEL", "llama3.2:3b")
        self.base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        self.model = model_factory(model=self.model_name, base_url=self.base_url, temperature=0)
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
        self.graph = self._build_graph()

    def _build_graph(self):
        workflow = StateGraph(RestaurantState)
        workflow.add_node("classify_intent", self.classify_intent)
        workflow.add_node("answer_menu_question", self.answer_menu_question)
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
                "unsupported": "handle_unsupported_request",
            },
        )
        workflow.add_edge("answer_menu_question", END)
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

    @traceable(
        name="DineFlow-LangGraph",
        run_type="chain",
        tags=["dineflow", "assistant", "langgraph"],
        metadata={"assistant_framework": "langgraph"},
        process_inputs=lambda inputs: {
            "message": inputs.get("message"),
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
            messages.append({"role": "user", "content": message})
        try:
            self.graph.invoke({
                "user_message": message,
                "conversation_messages": messages if not existing else [{"role": "user", "content": message}],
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
    def resume(self, thread_id: str, decision: str) -> RestaurantState:
        """Resume a paused confirmation using LangGraph's Command API."""
        if decision not in {"approve", "reject"}:
            raise GraphAssistantError("Approval decision must be 'approve' or 'reject'.")
        _add_trace_metadata({"thread_id": thread_id, "model_name": self.model_name})
        started = time.perf_counter()
        snapshot = self._snapshot(thread_id)
        if not snapshot.next:
            raise GraphAssistantError("This workflow is already complete and cannot be confirmed again.")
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
            state["submission_status"] = "awaiting_confirmation"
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
            return {"intent": "order_request", "execution_path": ["classify_intent"]}
        try:
            structured = self.model.with_structured_output(IntentDecision)
            decision = self._as_model(IntentDecision, structured.invoke([
                HumanMessage(content=(
                    "Classify this restaurant message as exactly one intent: menu_question for menu, "
                    "dish, category, or price questions; order_request for a request to order dishes; "
                    "unsupported for everything else. Prior conversation: "
                    + self._history_text(state) + " Message: " + state["user_message"]
                ))
            ]))
            return {"intent": decision.intent, "execution_path": ["classify_intent"]}
        except (PydanticValidationError, ValueError, TypeError, AttributeError) as error:
            return {
                "intent": "unsupported",
                "errors": [f"Could not classify the request: {error}"],
                "execution_path": ["classify_intent"],
            }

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

    def handle_unsupported_request(self, state: RestaurantState) -> dict[str, Any]:
        return {
            "response": "I can answer menu questions or prepare an unsubmitted order draft from exact menu items.",
            "execution_path": ["handle_unsupported_request"],
        }

    @staticmethod
    def route_intent(state: RestaurantState) -> Intent:
        return state.get("intent", "unsupported")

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
