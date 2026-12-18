"""An optional LangChain callback; never records prompt or response content."""

from __future__ import annotations

from contextlib import suppress
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from backend.app.core.model_usage import ModelUsageScope, model_name


class ModelUsageCallback(BaseCallbackHandler):
    def __init__(self, scope: ModelUsageScope, configured_name: str) -> None:
        self._scope = scope
        self._configured_name = configured_name

    def on_chat_model_start(
        self, serialized: dict[str, Any], messages: list[Any], *, run_id: UUID, **kwargs: Any
    ) -> None:
        with suppress(Exception):
            params = kwargs.get("invocation_params") or {}
            name = (
                model_name(params.get("model_name"))
                or model_name(params.get("model"))
                or self._configured_name
            )
            self._scope.start(name, "answer", run_id)

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        with suppress(Exception):
            generation = next((g for group in response.generations for g in group), None)
            self._scope.finish(run_id, getattr(generation, "message", None), response.llm_output)
