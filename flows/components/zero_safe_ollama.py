"""LangFlow Ollama component that preserves explicit zero-valued settings."""
from __future__ import annotations

from lfx_ollama.components.ollama.ollama import ChatOllamaComponent


class ZeroSafeOllama(ChatOllamaComponent):
    display_name = "DineFlow Ollama"
    description = "Ollama model component preserving configured zero values."
    name = "ZeroSafeOllama"

    def build_model(self):
        model = super().build_model()
        # The upstream component uses `value or None`; restore the user's
        # explicit zero after construction so the actual request includes it.
        model.temperature = self.temperature
        model.num_ctx = self.num_ctx
        return model
