"""Privacy-preserving run metrics; adapters never receive prompts or responses."""

from __future__ import annotations

from dataclasses import InitVar, dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from backend.app.application.ports import RunExecution


@dataclass
class RunMetrics:
    execution: InitVar[RunExecution]
    run_id: UUID = field(init=False)
    session_id: UUID = field(init=False)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    outcome: str = "interrupted"
    event_count: int = 0
    usage: dict[str, int] | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self, execution: RunExecution) -> None:
        self.run_id = execution.run_id
        self.session_id = execution.session_id

    def observe(self, event_type: str, payload: dict[str, Any]) -> None:
        self.event_count += 1
        if event_type == "done":
            self.outcome = str(payload["outcome"])
            usage = payload.get("usage")
            if isinstance(usage, dict):
                self.usage = {
                    key: value
                    for key in ("input_tokens", "output_tokens", "total_tokens")
                    if isinstance(value := usage.get(key), int) and value >= 0
                }
        elif event_type == "error":
            self.outcome = "failed"
        elif event_type == "tool_end":
            # Store only timing and outcome, never tool arguments/result previews.
            # Bound memory independently of the number of events emitted by a model.
            if len(self.tools) < 100:
                self.tools.append(
                    {
                        "ended_at": datetime.now(UTC),
                        "duration_ms": payload["duration_ms"],
                        "outcome": payload["outcome"],
                    }
                )


class RunTelemetryPort(Protocol):
    def submit(self, metrics: RunMetrics) -> None: ...

    async def close(self) -> None: ...
