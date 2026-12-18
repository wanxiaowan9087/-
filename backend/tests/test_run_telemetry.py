from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from backend.app.adapters.observability.langfuse import LangfuseRunTelemetry, ingestion_batch
from backend.app.application.ports import RunExecution
from backend.app.application.run_telemetry import RunMetrics
from backend.app.core.config import Settings


def metrics() -> RunMetrics:
    result = RunMetrics(
        RunExecution(
            "request-secret", "private-user", uuid4(), uuid4(), uuid4(), uuid4(), "private prompt"
        )
    )
    result.observe("delta", {"content": "private response"})
    result.observe(
        "tool_end",
        {
            "duration_ms": 25,
            "outcome": "timeout",
            "result_preview": "private tool result",
            "arguments_preview": {"token": "private token"},
        },
    )
    result.observe(
        "done",
        {
            "outcome": "completed",
            "usage": {
                "input_tokens": 3,
                "output_tokens": 5,
                "total_tokens": 8,
            },
        },
    )
    return result


def test_batch_contains_timing_usage_and_no_content_or_identity() -> None:
    sample = metrics()
    assert "private" not in repr(sample)
    batch = ingestion_batch(sample, "configured-model")
    encoded = json.dumps(batch)
    assert "private" not in encoded and "request-secret" not in encoded
    events = batch["batch"]
    assert [event["type"] for event in events] == [
        "trace-create",
        "generation-create",
        "span-create",
    ]
    assert events[1]["body"]["usageDetails"] == {"input": 3, "output": 5, "total": 8}
    assert events[2]["body"]["metadata"] == {"outcome": "timeout", "duration_ms": 25}


def test_missing_usage_is_not_fabricated() -> None:
    result = metrics()
    result.usage = None
    assert "usageDetails" not in ingestion_batch(result, "model")["batch"][1]["body"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "http", "timeout", "partial"])
async def test_export_success_and_failures_do_not_escape_or_log_content(
    failure: str | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    requests = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("private token")
        return httpx.Response(
            503 if failure == "http" else 207,
            json={"errors": ["private prompt"] if failure == "partial" else []},
        )

    adapter = LangfuseRunTelemetry(
        base_url="http://localhost:3000",
        public_key="public",
        secret_key="secret",
        model="model",
        transport=httpx.MockTransport(handler),
    )
    adapter.submit(metrics())
    await asyncio.wait_for(adapter.close(), 4)
    await adapter.close()
    assert len(requests) == 1
    assert requests[0].url.path == "/api/public/ingestion"
    assert requests[0].headers["authorization"].startswith("Basic ")
    assert "private" not in requests[0].content.decode()
    assert "private" not in caplog.text


def test_telemetry_disabled_by_default_and_keys_are_secret() -> None:
    assert Settings(_env_file=None).langfuse_enabled is False
    with pytest.raises(ValidationError, match="requires both"):
        Settings(_env_file=None, langfuse_enabled=True)
    with pytest.raises(ValidationError, match="requires HTTPS"):
        Settings(
            _env_file=None,
            langfuse_enabled=True,
            langfuse_base_url="http://example.com",
            langfuse_public_key="pk",
            langfuse_secret_key="sk",
        )
