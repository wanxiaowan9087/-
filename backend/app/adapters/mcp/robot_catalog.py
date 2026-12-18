"""Typed client adapter for the local robot catalog MCP server."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import suppress
from dataclasses import dataclass
from typing import Any


class RobotCatalogMcpError(RuntimeError):
    """A safe, caller-actionable MCP transport or response error."""


@dataclass(frozen=True)
class RecommendedRobot:
    product_id: str
    model: str
    name: str
    price: int
    highlights: tuple[str, ...]
    recommended_for: tuple[str, ...]
    image_key: str
    score: float
    catalog_source: str
    colors: tuple[str, ...] = ()


class RobotCatalogMcpClient:
    """A short-lived stdio MCP client for a local, read-only catalog.

    A process per request keeps chat runs isolated and means a malformed MCP
    response cannot poison another user's conversation.
    """

    async def recommend(
        self, query: str, *, limit: int = 3, budget_max: int | None = None
    ) -> tuple[RecommendedRobot, ...]:
        arguments: dict[str, Any] = {"query": query, "limit": limit}
        # Respect the server schema without rounding a low ceiling up to 1000.
        if budget_max is not None and 1000 <= budget_max <= 10000:
            arguments["budget_max"] = budget_max
        result = await self._call("robot_catalog_recommend", arguments)
        items = result.get("items")
        if not isinstance(items, list):
            raise RobotCatalogMcpError("robot catalog returned no recommendation list")
        recommendations: list[RecommendedRobot] = []
        for item in items:
            if not isinstance(item, dict):
                raise RobotCatalogMcpError("invalid catalog row")
            try:
                recommendations.append(
                    RecommendedRobot(
                        product_id=str(item["product_id"]),
                        model=str(item["model"]),
                        name=str(item["name"]),
                        price=int(item["price"]),
                        highlights=tuple(str(value) for value in item.get("highlights", [])),
                        recommended_for=tuple(
                            str(value) for value in item.get("recommended_for", [])
                        ),
                        image_key=str(item["image_key"]),
                        score=float(item.get("score", 0)),
                        catalog_source=str(item["catalog_source"]),
                        colors=tuple(str(value) for value in item.get("colors", [])),
                    )
                )
            except (KeyError, TypeError, ValueError) as error:
                raise RobotCatalogMcpError("robot catalog returned an invalid product") from error
        return tuple(
            item for item in recommendations if budget_max is None or 0 < item.price <= budget_max
        )

    async def _call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "backend.app.mcp.robot_catalog_server",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert process.stdin is not None and process.stdout is not None
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate((json.dumps(request, ensure_ascii=False) + "\n").encode()),
                timeout=3.0,
            )
        except (asyncio.CancelledError, TimeoutError, OSError) as error:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
            if isinstance(error, asyncio.CancelledError):
                raise
            raise RobotCatalogMcpError("robot catalog MCP interrupted") from error
        if process.returncode not in {0, None}:
            raise RobotCatalogMcpError("robot catalog MCP is unavailable")
        try:
            envelope = json.loads(stdout.decode("utf-8").strip())
            result = envelope["result"]
            if not isinstance(result, dict) or result.get("isError"):
                raise RobotCatalogMcpError("robot catalog MCP rejected the request")
            structured = result["structuredContent"]
        except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RobotCatalogMcpError("robot catalog MCP returned an invalid response") from error
        if not isinstance(structured, dict):
            raise RobotCatalogMcpError("robot catalog MCP returned malformed data")
        return structured


async def recommend_robots(
    query: str, *, limit: int = 3, budget_max: int | None = None
) -> tuple[RecommendedRobot, ...]:
    return await RobotCatalogMcpClient().recommend(query, limit=limit, budget_max=budget_max)
