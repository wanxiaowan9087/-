"""Hard shopping limits must agree across catalog, answer, citations and cards."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.platform_executor import RuntimeRunExecutor
from backend.app.adapters.mcp.robot_catalog import RobotCatalogMcpClient, RobotCatalogMcpError
from backend.app.adapters.memory.platform_runtime import PlatformMemoryRuntime
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.agent.contracts import AgentRequest, CatalogProduct, RunStatus
from backend.app.agent.runtime import AgentRuntime
from backend.app.application.ports import RunExecution
from backend.app.mcp.robot_catalog_server import PRODUCTS, robot_catalog_recommend
from backend.app.rag.models import RetrievalResult

WOOD = "我家预算不超过2000元，想推荐一台适合木地板的扫地机器人"
NONE = "预算不超过1500元，推荐一台扫地机器人"
CATALOG = tuple(
    CatalogProduct(p.product_id, p.model, p.name, p.price, p.highlights, p.recommended_for)
    for p in PRODUCTS
)


class EmptySearch:
    async def retrieve(self, query: str) -> RetrievalResult:
        return RetrievalResult(hits=(), confidence=0.0)


async def _run(text: str, *, previous: str | None = None) -> dict[str, Any]:
    repo = MemoryPlatformRepository()
    async with repo.transaction() as tx:
        session = await tx.create_session("alice", "budget", datetime.now(UTC))
        for query in (previous, text):
            if query:
                user, assistant, run = await tx.prepare_chat(
                    owner_id="alice", session_id=session.id, content=query,
                    original_user_message_id=None, session_title=None, now=datetime.now(UTC),
                )
    executor = RuntimeRunExecutor(AgentRuntime(
        memory=PlatformMemoryRuntime(repo), retriever=EmptySearch(),
        react_engine=FakeReActEngine(),
    ))
    execution = RunExecution(
        str(uuid4()), "alice", session.id, run.id, user.id, assistant.id, text
    )
    events = [event async for event in executor.stream(execution)]
    assert events[-1][0] == "done" and events[-1][1]["outcome"] == "completed"
    answer = "".join(e["content"] for name, e in events if name == "delta")
    result = await executor.get_outcome(run.id)
    assert result.public_content == answer
    return {
        "text": answer,
        "cards": [e for name, e in events if name == "product_recommendation"],
        "cites": [e for name, e in events if name == "citation"],
        "degraded": result.degraded_dependencies,
    }


@pytest.mark.parametrize(
    ("text", "cap"),
    [
        (WOOD, 2000),
        ("预算两千以内，推荐一台适合木地板的扫地机器人", 2000),
        ("推荐一台扫地机器人，最多花 1,999 元，家里是木地板", 1999),
        ("推荐一台不超过￥1599的扫地机器人", 1599),
        ("预算2000左右，但最多一千九百元，推荐扫地机器人", 1900),
        ("预算上限是2000元，推荐一台扫地机器人", 2000),
        ("预算低于1999元，推荐一台扫地机器人", 1998),
    ],
)
async def test_real_mcp_stream_limits_every_surface(text: str, cap: int) -> None:
    response = await _run(text)
    allowed = {p.product_id for p in PRODUCTS if 0 < p.price <= cap}
    cards = response["cards"]
    assert cards and all(card["price"] <= cap for card in cards)
    assert {card["product_id"] for card in cards} == allowed
    assert {cite["chunk_id"].split(":")[-1] for cite in response["cites"]} == allowed
    for product in PRODUCTS:
        assert (product.model in response["text"]) == (product.product_id in allowed)
        if product.product_id not in allowed:
            assert str(product.price) not in response["text"]
            assert product.name not in response["text"]
    if text == WOOD:
        assert "木地板" in response["text"]
        assert "未" in response["text"] or "不能" in response["text"]


@pytest.mark.parametrize("text", [NONE, "推荐一台扫地机器人，预算不超过999元"])
async def test_valid_empty_result_is_not_an_outage_or_a_new_postflight_lookup(text: str) -> None:
    response = await _run(text)
    assert "没有" in response["text"] and "预算" in response["text"]
    assert not response["cards"] and not response["cites"]
    assert "robot_catalog_recommend" not in response["degraded"]


@pytest.mark.parametrize("budget", ["预算2000左右", "预算大约两千元", "预算大概2000元"])
async def test_approximate_budget_is_not_a_hard_cap(
    budget: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    async def capture(self: object, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append(arguments)
        return await robot_catalog_recommend(arguments)

    monkeypatch.setattr(RobotCatalogMcpClient, "_call", capture)
    response = await _run(f"{budget}，想推荐一台适合木地板的扫地机器人")
    assert calls and calls[0].get("budget_max") is None
    assert any(item["product_id"] == "m6-terra" for item in response["cards"])


async def test_server_limit_is_forwarded_but_unfiltered_rows_are_rechecked_locally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    async def ignore_limit(self: object, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append(arguments)
        return await robot_catalog_recommend({"query": arguments["query"], "limit": 6})

    monkeypatch.setattr(RobotCatalogMcpClient, "_call", ignore_limit)
    response = await _run(WOOD)
    assert len(calls) == 1 and calls[0]["budget_max"] == 2000
    assert "2499" not in response["text"]
    assert response["cards"] and all(item["price"] <= 2000 for item in response["cards"])


async def test_catalog_outage_is_not_reported_as_no_affordable_products(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def offline(self: object, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        raise RobotCatalogMcpError("offline")

    monkeypatch.setattr(RobotCatalogMcpClient, "_call", offline)
    response = await _run(NONE)
    assert "暂时" in response["text"] and "没有" not in response["text"]
    assert "robot_catalog_recommend" in response["degraded"]
    assert not response["cards"] and not response["cites"]


async def test_changed_budget_replaces_the_prior_approximation_in_this_conversation() -> None:
    response = await _run(
        "那预算不超过1500元呢？", previous="我家不大，养了两只猫，预算三千左右，哪款合适？"
    )
    assert "1500" in response["text"] and "没有" in response["text"]
    assert not response["cards"] and not response["cites"]


async def test_in_process_agent_enforces_limit_even_without_the_catalog_adapter() -> None:
    runtime = AgentRuntime(
        retriever=EmptySearch(),
        react_engine=FakeReActEngine(default_content="首推 M6-TERRA，2499 元。"),
    )
    request = AgentRequest("req", "session", "alice", "user", WOOD, catalog_products=CATALOG)
    result = await runtime.execute(request)
    assert result.status is RunStatus.COMPLETED
    assert "M6-TERRA" not in result.public_content and "2499" not in result.public_content
    assert "S8-AIR" in result.public_content and result.citations


async def test_budget_does_not_override_a_human_review_request() -> None:
    runtime = AgentRuntime(retriever=EmptySearch(), react_engine=FakeReActEngine())
    request = AgentRequest(
        "req", "session", "alice", "user", NONE,
        catalog_products=CATALOG, user_requested_human=True,
    )
    result = await runtime.execute(request)
    assert result.status is RunStatus.NEEDS_REVIEW
    assert "M6-" not in result.public_content


@pytest.mark.parametrize(
    "text",
    [
        "预算大约2000，送到家能优惠最多500元，推荐一款扫地机器人",
        "吸力最高4000Pa，适合木地板的扫地机器人有推荐吗？",
        "以旧换新抵扣最多1500元，推荐哪款扫地机器人？",
        "预算约2500元，我见过一台价格低于1500元，想推荐木地板扫地机器人",
        "比如预算不超过1800元的朋友会怎么选，我自己想买别的",
        "推荐扫地机器人，地面面积不超过150平米，预算3000左右",
        "扫地机器人能在2000毫安以下运行吗？",
        "预算不超过2万元，推荐扫地机器人",
    ],
)
def test_unrelated_numbers_and_unhandled_units_do_not_become_price_caps(text: str) -> None:
    from backend.app.agent.household import shopping_budget_max

    assert shopping_budget_max(text) is None


async def test_filtered_inventory_is_not_described_as_the_complete_catalog() -> None:
    response = await _run("预算不超过2000元，有哪些扫地机器人？")
    assert "2000" in response["text"] and "2 款" in response["text"]
    assert {c["product_id"] for c in response["cards"]} == {"s8-air", "m6-mini"}


async def test_hard_budget_does_not_disable_conflict_review() -> None:
    class ConflictingSearch:
        async def retrieve(self, query: str) -> RetrievalResult:
            return RetrievalResult(hits=(), confidence=0.0, conflicting_sources=True)

    runtime = AgentRuntime(retriever=ConflictingSearch(), react_engine=FakeReActEngine())
    result = await runtime.execute(
        AgentRequest("req", "session", "alice", "user", WOOD, catalog_products=CATALOG)
    )
    assert result.status is RunStatus.NEEDS_REVIEW
    assert "M6-TERRA" not in result.public_content


def test_direct_formatter_filters_before_top_three_and_excludes_unknown_prices() -> None:
    from dataclasses import replace

    from backend.app.agent.runtime import format_catalog_recommendations

    text = format_catalog_recommendations(
        (replace(CATALOG[0], price=0), *CATALOG), budget_max=1599
    )
    assert "M6-MINI" in text and "S8-" not in text and "M6-TERRA" not in text
