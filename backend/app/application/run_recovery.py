"""Finalize interrupted executions without replaying potentially effectful tools."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from backend.app.domain.records import StreamEventRecord
from backend.app.repositories.ports import PlatformTransaction


async def fail_interrupted_run(
    tx: PlatformTransaction, run_id: UUID, *, request_id: str, now: datetime | None = None
) -> bool:
    now = now or datetime.now(UTC)
    # The conditional update acquires the SQL row lock before reading sequence.
    # A completion/cancellation that won the race must remain authoritative.
    run = await tx.update_run(
        run_id, expected_statuses={"queued", "running"}, status="failed", now=now
    )
    if run is None:
        return False
    events = await tx.list_events(run_id, 0)
    if not any(item.event["event_type"] in {"done", "error"} for item in events):
        sequence = events[-1].sequence + 1 if events else 1
        await tx.add_event(
            StreamEventRecord(
                run_id,
                sequence,
                {
                    "event_type": "error",
                    "sequence": sequence,
                    "request_id": request_id,
                    "session_id": str(run.session_id),
                    "run_id": str(run.id),
                    "timestamp": now.isoformat(),
                    "payload": {
                        "code": "INTERNAL_ERROR",
                        "message": (
                            "Execution interrupted. Retry the original message to start a new run."
                        ),
                        "retryable": True,
                        "retry_after_seconds": None,
                    },
                },
                now,
            )
        )
    return True
