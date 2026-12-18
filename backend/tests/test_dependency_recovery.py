import asyncio
from dataclasses import replace

import pytest

from backend.app.core.circuit_breaker import CircuitBreaker, CircuitOpen
from backend.app.rag.lexical import BM25KeywordIndex
from backend.app.rag.models import Chunk, DocumentType, SearchHit
from backend.app.rag.retrieval import HybridRetriever, LexicalReranker, reciprocal_rank_fusion_hits


def passage() -> Chunk:
    return Chunk(
        document_id="00000000-0000-0000-0000-000000000001",
        document_version="v1",
        chunk_id="care",
        title="清理主刷",
        source="kb://sample",
        content="清理主刷上的毛发",
        document_type=DocumentType.TEXT,
    )


def test_only_one_probe_then_recover_and_ignore_stale_completions():
    now = 1.0
    guard = CircuitBreaker("stage", clock=lambda: now, threshold=2, cooldown=10)
    with guard.attempt():
        for _ in range(2):
            with pytest.raises(TimeoutError), guard.attempt():
                raise TimeoutError
    with pytest.raises(CircuitOpen), guard.attempt():
        pytest.fail("late success closed the circuit")
    now += 10
    with guard.attempt():
        with pytest.raises(CircuitOpen), guard.attempt():
            pytest.fail("only one probe may run")
    with guard.attempt():
        pass


def test_probe_cancellation_never_leaves_gate_locked():
    now = 1.0
    guard = CircuitBreaker("stage", clock=lambda: now, threshold=1, cooldown=5)
    with pytest.raises(ConnectionError), guard.attempt():
        raise ConnectionError
    now += 5
    with pytest.raises(asyncio.CancelledError), guard.attempt():
        raise asyncio.CancelledError
    with pytest.raises(ConnectionError), guard.attempt():
        raise ConnectionError
    with pytest.raises(CircuitOpen), guard.attempt():
        pytest.fail("failed probe must start another cooldown")
    now += 5
    with guard.attempt():
        pass


def test_validation_and_cancellation_do_not_open_circuit():
    guard = CircuitBreaker("stage", threshold=1)
    for exception in (ValueError, asyncio.CancelledError):
        with pytest.raises(exception), guard.attempt():
            raise exception
    with guard.attempt():
        pass


@pytest.mark.asyncio
async def test_embedding_timeout_skips_provider_but_not_keyword_search_and_recovers():
    calls = []
    now = 0.0

    class Embeddings:
        async def embed_query(self, query):
            calls.append(query)
            if len(calls) < 3:
                await asyncio.Event().wait()
            return (0.1,)

    class Store:
        async def search(self, vector, limit):
            return ()

    retriever = HybridRetriever(
        Embeddings(),
        Store(),
        BM25KeywordIndex([passage()]),
        LexicalReranker(),
        channel_timeout_seconds=0.02,
    )
    retriever._embedding_guard = CircuitBreaker("query_embedding", clock=lambda: now)
    for _ in range(4):
        result = await retriever.retrieve("清理主刷")
        assert result.hits[0].chunk.chunk_id == "care"
        assert result.degraded_dependencies == ("vector_store",)
    assert len(calls) == 2
    now += 31
    recovered = await retriever.retrieve("清理主刷")
    assert not recovered.degraded_dependencies and len(calls) == 3


def test_fusion_preserves_best_observation_for_each_channel_regardless_of_query_order():
    first = SearchHit(passage(), vector_score=0.64, keyword_score=None, fused_score=0.5)
    second = replace(first, vector_score=0.11, keyword_score=0.55)
    forward = reciprocal_rank_fusion_hits([[first], [second]])
    reverse = reciprocal_rank_fusion_hits([[second], [first]])
    assert forward == reverse
    assert (forward[0].keyword_score, forward[0].vector_score) == (0.55, 0.64)


@pytest.mark.asyncio
async def test_cloud_reranking_transport_failure_uses_local_then_half_open():
    import httpx

    from backend.app.adapters.rerank.dashscope import DashScopeReranker
    from backend.app.rag.retrieval import FallbackReranker

    calls = 0
    now = 0.0

    def reply(request):
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise httpx.ConnectTimeout("offline")
        return httpx.Response(
            200, json={"output": {"results": [{"index": 0, "relevance_score": 0.98}]}}
        )

    hits = (SearchHit(passage(), vector_score=None, keyword_score=0.6, fused_score=0.5),)
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        cloud = DashScopeReranker(client, api_key="test", model="test")
        cloud._guard = CircuitBreaker("rerank", failures=(httpx.TransportError,), clock=lambda: now)
        reranker = FallbackReranker(cloud, LexicalReranker())
        for _ in range(4):
            assert (await reranker.rerank("清理主刷", hits, 1))[0].chunk == passage()
        assert calls == 2
        now += 31
        assert (await reranker.rerank("清理主刷", hits, 1))[0].score == 0.98
        assert calls == 3


@pytest.mark.asyncio
async def test_retrieval_cancellation_is_not_a_degraded_success():
    from backend.app.rag.query_rewrite import DeterministicQueryRewriter
    from backend.app.rag.retrieval import MergedRetriever, MultiQueryRetriever

    class Cancelled:
        async def retrieve(self, query):
            raise asyncio.CancelledError

    for retriever in (
        MergedRetriever(Cancelled(), Cancelled()),
        MultiQueryRetriever(Cancelled(), DeterministicQueryRewriter()),
    ):
        with pytest.raises(asyncio.CancelledError):
            await retriever.retrieve("清理主刷")
