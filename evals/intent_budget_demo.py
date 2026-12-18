"""Synthetic pipeline replay. Run python -m evals.intent_budget_demo offline.

Schema v2: simulated_ms describes the fixture, not a performance observation.
Timing fields record wall time in this run (including simulated waits). first_ms
is the first approved nonempty delta; done_ms is the terminal event. Counts are
adapter attempts, never invoices. No synthetic token estimates are invented.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from dataclasses import asdict, dataclass, field
from time import perf_counter
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from backend.app.adapters.llm import platform_executor
from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.llm.intent_retry import PROMPT, IntentRetry
from backend.app.adapters.llm.query_rewriter import LangChainQueryRewriter
from backend.app.agent.runtime import AgentRuntime
from backend.app.application.ports import RunExecution
from backend.app.rag.models import Chunk, DocumentType, RetrievalResult, SearchHit
from backend.app.rag.ports import RetrieverPort
from backend.app.rag.retrieval import LowConfidenceRetryRetriever

BUDGET = 0.65
CASES = ("clear", "weak", "borderline", "slow", "bad", "abstain", "offline")
# "current" is the legacy control with the executor's actual publication setting.
# The joint/legacy route used by a deployment is not inferred from this demo.
VARIANTS = ("current", "joint", "joint_1500")
SEARCH_MS = 40


def _model_delay_ms(case: str) -> int:
    return {"slow": 2000, "borderline": 900}.get(case, 200)


def _elapsed_ms(start: float) -> int:
    return round(1000 * (perf_counter() - start))


QUERY = "刷子上绕了一圈头发，咋弄？"
REWRITE = "主刷毛发缠绕如何清理"
ANSWER = "清理主刷时，先关机，再清除缠绕的毛发。"
HIT = SearchHit(
    Chunk(str(uuid4()), "v1", "brush", "主刷维护指南", "kb://demo", ANSWER, DocumentType.TEXT),
    vector_score=0.87,
    keyword_score=0.85,
    fused_score=0.95,
)
GOOD = RetrievalResult(hits=(HIT,), confidence=0.91)
WEAK = RetrievalResult(hits=(), confidence=0)


@dataclass
class Counts:
    rewrite: int = 0
    searches: int = 0
    model_elapsed_ms: int | None = None
    search_elapsed_ms: list[int] = field(default_factory=list)
    model_outcome: str = "not_called"
    retry_outcome: str = "skipped"
    retry_elapsed_ms: int | None = None


class StubModel:
    def __init__(self, counts: Counts, case: str):
        self.counts = counts
        self.case = case

    async def ainvoke(self, prompt: str) -> SimpleNamespace:
        self.counts.rewrite += 1
        start = perf_counter()
        try:
            await asyncio.sleep(_model_delay_ms(self.case) / 1000)
        except asyncio.CancelledError:
            self.counts.model_outcome = "cancelled"
            raise
        finally:
            self.counts.model_elapsed_ms = _elapsed_ms(start)
        self.counts.model_outcome = "returned"
        joint = prompt.startswith(PROMPT)
        if self.case == "abstain":
            payload: Any = {"topics": []} if joint else []
        else:
            payload = {"topics": ["care"], "query": REWRITE} if joint else [REWRITE]
        return SimpleNamespace(content="invalid" if self.case == "bad" else json.dumps(payload))


class StubSearch:
    def __init__(self, counts: Counts, case: str):
        self.counts = counts
        self.case = case

    async def retrieve(self, query: str) -> RetrievalResult:
        self.counts.searches += 1
        start = perf_counter()
        try:
            await asyncio.sleep(SEARCH_MS / 1000)
        finally:
            self.counts.search_elapsed_ms.append(_elapsed_ms(start))
        if self.case == "offline":
            return RetrievalResult(hits=(), confidence=0, degraded_dependencies=("vector_store",))
        if self.case == "clear" or query.startswith(REWRITE):
            return GOOD
        return WEAK


class LegacyRetry:
    def __init__(self, model: Any, search: StubSearch, budget: float = 1.5):
        self.rewriter = LangChainQueryRewriter(model, timeout_seconds=budget)
        self.search = search

    async def retrieve(self, query: str) -> RetrievalResult:
        plan = await self.rewriter.rewrite(query)
        results = await asyncio.gather(*(self.search.retrieve(q) for q in plan.queries))
        return max(results, key=lambda result: result.confidence)


class MeasuredRetry:
    """Observe the actual retry seam; never infer the result from the case label."""

    def __init__(self, retry: RetrieverPort, counts: Counts) -> None:
        self.retry = retry
        self.counts = counts

    async def retrieve(self, query: str) -> RetrievalResult:
        start = perf_counter()
        try:
            result = await self.retry.retrieve(query)
            self.counts.retry_outcome = "abstained" if result.retry_abstained else "finished"
            return result
        except TimeoutError:
            self.counts.retry_outcome = "timeout"
            raise
        except ValueError:
            self.counts.retry_outcome = "malformed"
            raise
        except Exception:
            self.counts.retry_outcome = "failed"
            raise
        finally:
            self.counts.retry_elapsed_ms = _elapsed_ms(start)


async def replay(case: str, variant: str) -> dict[str, Any]:
    # Retain the old no_delay alias for callers, not as a second identical control.
    if case not in CASES or variant not in (*VARIANTS, "no_delay"):
        raise ValueError("unknown intent replay case or variant")
    counts = Counts()
    model = StubModel(counts, case)
    search = StubSearch(counts, case)
    joint = variant.startswith("joint")
    budget = BUDGET if variant == "joint" else 1.5
    retry: RetrieverPort = (
        IntentRetry(model, search, budget) if joint else LegacyRetry(model, search, budget)
    )
    retriever = LowConfidenceRetryRetriever(search, MeasuredRetry(retry, counts))
    engine = FakeReActEngine(default_content=ANSWER)
    executor = platform_executor.RuntimeRunExecutor(
        AgentRuntime(react_engine=engine, retriever=retriever)
    )
    query = "如何清理主刷毛发？" if case == "clear" else QUERY
    execution = RunExecution(str(uuid4()), "demo", uuid4(), uuid4(), uuid4(), uuid4(), query)
    first = done = None
    body = ""
    # Do not patch the release delay. Report the same value the actual adapter uses.
    reveal_ms = round(1000 * platform_executor._ANSWER_REVEAL_DELAY_SECONDS)
    start = perf_counter()
    async for kind, payload in executor.stream(execution):
        if kind == "delta" and payload["content"]:
            if first is None:
                first = _elapsed_ms(start)
            body += payload["content"]
        elif kind in {"done", "error"}:
            done = _elapsed_ms(start)
    outcome = await executor.get_outcome(execution.run_id)
    if outcome is None or done is None:
        raise RuntimeError("missing replay outcome or terminal event")
    return dict(
        schema_version=2,
        mode="synthetic_offline",
        case=case,
        variant=variant,
        route="joint" if joint else "legacy",
        budget_ms=round(budget * 1000),
        budget_scope="model_and_search" if joint else "model_only",
        publish_delay_ms=reveal_ms,
        simulated_ms={"per_model_call": _model_delay_ms(case), "per_search": SEARCH_MS},
        first_ms=first,
        done_ms=done,
        outcome=outcome.status.value,
        answer=body,
        generated=len(engine.requests),
        result=outcome.retrieval_strategy,
        degraded=outcome.degraded_dependencies,
        supplemental_searches=max(0, counts.searches - 1),
        external_model_calls=0,
        input_tokens=None,
        output_tokens=None,
        **asdict(counts),
    )


async def direct() -> None:
    """Optional: two synthetic calls only, with usage if provided by the SDK."""
    from backend.app.core.config import Settings
    from langchain_community.chat_models import ChatTongyi

    class Meter:
        async def ainvoke(self, prompt: str) -> Any:
            start = perf_counter()
            try:
                msg = await llm.ainvoke(prompt)
                usage = msg.usage_metadata or msg.response_metadata.get("token_usage") or {}
                stats.update(tokens={k: v for k, v in usage.items() if isinstance(v, int)} or None)
                return msg
            except asyncio.CancelledError:
                stats["error"] = "deadline_cancelled"
                raise
            except Exception as exc:
                stats["error"] = type(exc).__name__
                raise
            finally:
                stats["ms"] = round(1000 * (perf_counter() - start))

    llm = ChatTongyi(
        model=Settings().agent_model_name,
        streaming=False,
        max_retries=1,
        model_kwargs={"timeout": 4, "max_tokens": 80},
    )
    for kind in ("legacy", "joint"):
        stats: dict[str, Any] = {"variant": kind, "tokens": None}
        try:
            if kind == "legacy":
                plan = await LangChainQueryRewriter(Meter()).rewrite(QUERY)
                stats["queries"] = list(plan.queries)
            else:
                retry = IntentRetry(Meter(), StubSearch(Counts(), "weak"))
                result = await retry.retrieve(QUERY)
                stats["intent"] = result.intent_topics
        except Exception as exc:
            stats["error"] = type(exc).__name__
        print(json.dumps(stats, ensure_ascii=False), flush=True)


async def gate_replay() -> None:
    """Count retry eligibility in the offline v3 retriever. No LLM or generated answers."""
    from evals import run_rag_eval as rag

    root = rag.ROOT
    rows = []
    original = rag.MultiQueryRetriever.retrieve

    class Primary:
        async def retrieve(self, query: str) -> RetrievalResult:
            return self.result

    class Counter:
        async def retrieve(self, query: str) -> RetrievalResult:
            self.triggered = True
            return WEAK

    async def audited(retriever: Any, query: str) -> RetrievalResult:
        primary = Primary()
        primary.result = await original(retriever, query)
        counter = Counter()
        counter.triggered = False
        await LowConfidenceRetryRetriever(primary, counter, confidence_threshold=0.5).retrieve(
            query
        )
        rows.append(counter.triggered)
        return primary.result

    with patch.object(rag.MultiQueryRetriever, "retrieve", audited):
        await rag.evaluate(
            root / "corpus/zenmop-rag-v3.jsonl",
            root / "datasets/zenmop-rag-v3.jsonl",
            root / "datasets/zenmop-rag-v3.support.json",
            query_normalization=True,
        )
    print(json.dumps({"queries": len(rows), "retry_eligible": sum(rows), "paid_calls": 0}))


async def main() -> None:
    logging.disable(logging.CRITICAL)
    if "--direct" in sys.argv:
        await direct()
        return
    if "--gate" in sys.argv:
        await gate_replay()
        return
    for case in CASES:
        for variant in VARIANTS:
            print(json.dumps(await replay(case, variant), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
