"""Opt-in Langfuse public ingestion API; bounded, best-effort, no chat content."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx

from backend.app.application.run_telemetry import RunMetrics

logger = logging.getLogger(__name__)


def ingestion_batch(metrics: RunMetrics, model: str) -> dict[str, Any]:
    ended_at = datetime.now(UTC)
    trace_id = metrics.run_id.hex
    timestamp = ended_at.isoformat()
    batch: list[dict[str, Any]] = []

    def add(kind: str, body: dict[str, Any]) -> None:
        batch.append({"id": str(uuid4()), "type": kind, "timestamp": timestamp, "body": body})

    add(
        "trace-create",
        {
            "id": trace_id,
            "name": "zenmop.run",
            "timestamp": metrics.started_at.isoformat(),
            "sessionId": str(metrics.session_id),
            "metadata": {"outcome": metrics.outcome, "event_count": metrics.event_count},
        },
    )
    generation: dict[str, Any] = {
        "id": uuid4().hex[:16],
        "traceId": trace_id,
        "name": "agent.execution",
        "startTime": metrics.started_at.isoformat(),
        "endTime": timestamp,
        "model": model,
        "level": "ERROR" if metrics.outcome in {"failed", "interrupted"} else "DEFAULT",
    }
    if metrics.usage is not None:
        generation["usageDetails"] = {
            key: metrics.usage[source]
            for key, source in (
                ("input", "input_tokens"),
                ("output", "output_tokens"),
                ("total", "total_tokens"),
            )
            if source in metrics.usage
        }
    add("generation-create", generation)
    for tool in metrics.tools:
        tool_started = tool["ended_at"] - timedelta(milliseconds=tool["duration_ms"])
        add(
            "span-create",
            {
                "id": uuid4().hex[:16],
                "traceId": trace_id,
                "name": "agent.tool",
                "startTime": tool_started.isoformat(),
                "endTime": tool["ended_at"].isoformat(),
                "metadata": {"outcome": tool["outcome"], "duration_ms": tool["duration_ms"]},
            },
        )
    return {"batch": batch}


class LangfuseRunTelemetry:
    def __init__(
        self,
        *,
        base_url: str,
        public_key: str,
        secret_key: str,
        model: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            auth=(public_key, secret_key),
            timeout=2.0,
            transport=transport,
            trust_env=False,
        )
        self._model = model
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._worker: asyncio.Task[None] | None = None
        self._closed = False

    def submit(self, metrics: RunMetrics) -> None:
        if self._closed:
            return
        try:
            self._queue.put_nowait(ingestion_batch(metrics, self._model))
        except asyncio.QueueFull:
            logger.warning("telemetry queue full; dropped run metrics")
            return
        if self._worker is None:
            self._worker = asyncio.create_task(self._export(), name="langfuse-export")

    async def _export(self) -> None:
        while True:
            payload = await self._queue.get()
            try:
                response = await self._client.post("api/public/ingestion", json=payload)
                response.raise_for_status()
                # Langfuse may return 207 with per-event errors.
                if response.status_code == 207 and response.json().get("errors"):
                    logger.warning("telemetry ingestion rejected events")
            except Exception:
                # Never log response bodies, URLs, auth, input or exception text.
                logger.warning("telemetry export failed; run metrics dropped")
            finally:
                self._queue.task_done()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await asyncio.wait_for(self._queue.join(), timeout=3.0)
        except TimeoutError:
            logger.warning("telemetry shutdown deadline exceeded")
        finally:
            if self._worker is not None:
                self._worker.cancel()
                await asyncio.gather(self._worker, return_exceptions=True)
            await self._client.aclose()
