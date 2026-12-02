"""Deterministic non-menu intent guard for the DineFlow LangFlow workflow."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from lfx.custom import Component
from lfx.io import MessageInput, Output
from lfx.schema.message import Message


@dataclass(frozen=True)
class GuardDecision:
    """A routing decision and, when handled, its customer-safe response."""

    route: str
    response: str | None = None


def _normalise(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(plain.casefold().split())


def classify_intent(text: str) -> GuardDecision:
    """Route only high-confidence non-menu intents; default safely to the Agent."""
    normalized = _normalise(text)
    words = set(re.findall(r"[a-z]+", normalized))
    if not normalized:
        return GuardDecision("menu")

    menu_signals = {
        "menu", "dish", "dishes", "food", "item", "items", "category", "categories",
        "starter", "starters", "main", "course", "courses", "dessert", "desserts",
        "beverage", "beverages", "drink", "drinks", "price", "prices", "cost", "costs",
        "cheap", "cheapest", "expensive", "budget", "available", "availability", "serve",
        "serving", "recommend", "recommendation", "recommendations", "allergy", "allergies",
        "vegan", "vegetarian", "gluten", "spicy",
    }
    # Price notation and common comparison language are menu signals even without
    # an explicit category, preserving requests such as "under 10".
    has_menu_intent = bool(words & menu_signals) or bool(re.search(r"(?:₹|rs\.?|inr|\$)\s*\d|\b(?:under|below|upto|up\s+to|less than|at most)\s+\d", normalized))
    transaction_signals = {
        "order", "orders", "reservation", "reservations", "reserve", "book", "booking",
        "payment", "payments", "pay", "paid", "cancel", "cancelled", "cancellation", "refund",
    }
    has_transaction_intent = bool(words & transaction_signals)
    if has_menu_intent and has_transaction_intent:
        return GuardDecision("mixed")
    if has_menu_intent:
        return GuardDecision("menu")
    if has_transaction_intent:
        return GuardDecision(
            "handled",
            "I cannot create orders or place orders. I also cannot modify or cancel orders, reservations, or payments. I can help with menu information.",
        )

    if re.fullmatch(
        r"(?:hi|hello|hey|greetings)(?:\s+(?:there|everyone|team))?|good (?:morning|afternoon|evening)|how are you",
        normalized.strip("!.? "),
    ):
        return GuardDecision("handled", "Hello! How can I help you with the menu today?")

    if re.fullmatch(
        r"(?:bye|goodbye|farewell|see you|see ya)(?:\s+(?:later|soon|for now))?|thanks?(?:\s+for\s+(?:your\s+)?help)?|thank you(?:\s+for\s+(?:your\s+)?help)?",
        normalized.strip("!.? "),
    ):
        return GuardDecision("handled", "Goodbye! I'm here whenever you need menu help.")

    unrelated_signals = {
        "weather", "forecast", "politics", "election", "quantum", "physics", "chemistry",
        "mathematics", "algebra", "programming", "python", "javascript", "stocks", "crypto",
        "football", "cricket", "soccer", "news", "history", "geography", "capital",
    }
    if words & unrelated_signals:
        return GuardDecision(
            "handled",
            "I cannot help with questions outside the restaurant menu. I can only help with available dishes, categories, prices, availability, and budget-friendly options.",
        )

    # Unknown messages can be a dish name or a legitimate menu request without
    # generic menu words, so they must remain available to the menu Agent.
    return GuardDecision("menu")


class IntentGuard(Component):
    """Route high-confidence non-menu messages without an LLM or menu tool."""

    display_name = "DineFlow Intent Guard"
    description = "Deterministically handles social, transactional, and unrelated requests before the menu Agent."
    icon = "shield-check"
    name = "IntentGuard"

    inputs = [
        MessageInput(name="input_message", display_name="Input Message", info="Customer message to classify.", required=True),
    ]
    outputs = [
        Output(name="menu_message", display_name="Menu Request", method="menu_message", group_outputs=True),
        Output(name="handled_response", display_name="Handled Response", method="handled_response", group_outputs=True),
    ]

    def _pre_run_setup(self) -> None:
        self._decision: GuardDecision | None = None
        self._excluded_outputs: set[str] = set()

    def _resolve_decision(self) -> GuardDecision:
        if self._decision is None:
            self._decision = classify_intent(self.input_message.text or "")
        return self._decision

    def _select(self, selected_output: str) -> None:
        inactive_output = "handled_response" if selected_output == "menu_message" else "menu_message"
        self.stop(inactive_output)
        if self._vertex is not None:
            self._excluded_outputs.add(inactive_output)
            self._vertex.graph.exclude_branches_conditionally(self._id, sorted(self._excluded_outputs))

    def menu_message(self) -> Message:
        decision = self._resolve_decision()
        selected = "menu_message" if decision.route in {"menu", "mixed"} else "handled_response"
        self._select(selected)
        if self._current_output and self._current_output != selected:
            return Message(text="")
        self.status = f"Intent route: {decision.route}"
        if decision.route == "mixed":
            return Message(
                text=(
                    "[DineFlow routing note: MIXED_TRANSACTION_MENU. Begin by declining the transaction, "
                    "then answer only the factual menu part using query_menu.]\nCustomer message: "
                    f"{self.input_message.text or ''}"
                )
            )
        return self.input_message

    def handled_response(self) -> Message:
        decision = self._resolve_decision()
        selected = "menu_message" if decision.route in {"menu", "mixed"} else "handled_response"
        self._select(selected)
        if self._current_output and self._current_output != selected:
            return Message(text="")
        self.status = f"Intent route: {decision.route}"
        return Message(text=decision.response or "")
