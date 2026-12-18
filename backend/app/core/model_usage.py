"""Run-scoped, numeric-only observations of logical LLM invocations."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,127}\Z")
_MAX = 2**31 - 1


@dataclass(frozen=True, slots=True)
class ModelUsage:
    id: UUID
    model: str | None
    stage: str
    occurred_at: datetime
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class ModelUsageScope:
    def __init__(self) -> None:
        self.calls: dict[UUID, ModelUsage] = {}

    def start(self, model: object, stage: str, key: UUID | None = None) -> UUID:
        key = key or uuid4()
        self.calls.setdefault(key, ModelUsage(key, model_name(model), stage, datetime.now(UTC)))
        return key

    def finish(self, key: UUID, message: object, provider: object = None) -> None:
        with suppress(Exception):
            call = self.calls[key]
            response = _mapping(_attr(message, "response_metadata"))
            output = _mapping(provider)
            fields = (response, output)
            observed = next(
                (
                    name
                    for field in fields
                    for key_ in ("model_name", "model", "model_id")
                    if (name := model_name(_field(field, key_))) is not None
                ),
                call.model,
            )
            incoming, outgoing, total = model_token_counts(message, provider)
            self.calls[key] = replace(
                call,
                model=observed,
                input_tokens=incoming,
                output_tokens=outgoing,
                total_tokens=total,
            )


current_model_usage: ContextVar[ModelUsageScope | None] = ContextVar(
    "current_model_usage", default=None
)


def _attr(obj: object, name: str) -> Any:
    with suppress(Exception):
        return getattr(obj, name, None)
    return None


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _field(source: Mapping[str, Any], name: str) -> object:
    # Some SDK mapping implementations raise on individual optional fields.
    with suppress(Exception):
        return source.get(name)
    return None


def model_token_counts(
    message: object, provider: object = None
) -> tuple[int | None, int | None, int | None]:
    """Read the same numeric counters for stage logs and the admin dashboard."""
    fields = (_mapping(_attr(message, "response_metadata")), _mapping(provider))
    counts = (
        _mapping(_attr(message, "usage_metadata")),
        *(_mapping(_field(f, "token_usage")) for f in fields),
        *(_mapping(_field(f, "usage")) for f in fields),
    )

    def count(*aliases: str) -> int | None:
        for source in counts:
            for alias in aliases:
                value = _field(source, alias)
                if type(value) is int and 0 <= value <= _MAX:
                    return value
        return None

    incoming = count("input_tokens", "prompt_tokens")
    outgoing = count("output_tokens", "completion_tokens")
    total = count("total_tokens")
    if incoming is not None and outgoing is not None:
        combined = incoming + outgoing
        if total is None or total < combined:
            total = combined if combined <= _MAX else None
    elif total is not None and total < max(incoming or 0, outgoing or 0):
        total = None
    return incoming, outgoing, total


def sum_reported_tokens(values: Iterable[int | None]) -> int | None:
    """Match SQL SUM: a reported zero counts, missing data stays unknown."""
    total: int | None = None
    for value in values:
        if value is not None:
            total = value if total is None else total + value
    return total


def model_name(value: object) -> str | None:
    return value if isinstance(value, str) and _NAME.fullmatch(value) else None


def configured_model_name(model: object) -> str | None:
    return next(
        (
            name
            for field in ("model_name", "model", "model_id")
            if (name := model_name(_attr(model, field))) is not None
        ),
        None,
    )


async def metered_invoke(model: Any, prompt: str, stage: str) -> Any:
    scope = current_model_usage.get()
    key = None
    if scope is not None:
        with suppress(Exception):
            key = scope.start(configured_model_name(model), stage)
    response = await model.ainvoke(prompt)
    if scope is not None and key is not None:
        scope.finish(key, response)
    return response
