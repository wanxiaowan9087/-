from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from time import monotonic
from typing import Any

from ..core.circuit_breaker import CircuitBreaker
from .evidence import assess_evidence
from .lexical import lexical_query, tokenize
from .models import RetrievalResult, ScoredChunk, SearchHit
from .ports import (
    EmbeddingPort,
    KeywordSearchPort,
    RerankerPort,
    RetrieverPort,
    VectorStorePort,
)
from .query_rewrite import QueryRewriterPort, manual_vocabulary
from .retrieval_planning import (
    _QUERY_SECTION_MARKERS,
    _hit_model,
    _requested_models,
    cohere_reranked_hits,
    ensure_explicit_model_coverage,
    ensure_section_coverage,
    guide_topics,
    is_collection_query,
    manual_search_hint,
    route_candidates,
)

logger = logging.getLogger(__name__)


def should_use_cloud_rerank(query: str, hits: Sequence[SearchHit]) -> bool:
    """Select expensive reranking only when local ranking is less reliable.

    The policy is deliberately deterministic and inspectable.  A normal,
    high-confidence single-model request stays local; comparisons, catalog
    lists, and genuinely weak candidates receive the stronger cloud ordering
    signal.  Mixed candidates alone are not enough to pay the network cost:
    the local model-aware selector already removes that noise downstream.
    The final model-coverage repair still runs afterwards.
    """

    if is_collection_query(query) or len(_requested_models(query)) > 1:
        return True
    if not hits:
        return False
    top_score = max(hit.score for hit in hits)
    if top_score < 0.45:
        return True
    return False


class RetrievalUnavailable(RuntimeError):
    pass


class IdentityReranker:
    async def rerank(
        self, query: str, hits: Sequence[SearchHit], limit: int
    ) -> Sequence[SearchHit]:
        return tuple(hits[:limit])


class LexicalReranker:
    """Replaceable deterministic reranker used by fixed evaluations.

    The identity signal gives explicit model/title/section matches a small
    boost. This is important for manuals whose operational language is nearly
    identical across models, and costs no extra embedding or LLM call.
    """

    async def rerank(
        self, query: str, hits: Sequence[SearchHit], limit: int
    ) -> Sequence[SearchHit]:
        query_terms = set(tokenize(query))
        manual_terms = set(tokenize(manual_vocabulary(lexical_query(query))))
        models = _requested_models(query)
        requested = models[0] if len(models) == 1 and not is_collection_query(query) else None
        guides = guide_topics(query) if not models else ()
        groups = [sections for markers, sections in _QUERY_SECTION_MARKERS
                  if any(marker in query for marker in markers)]
        reranked: list[SearchHit] = []
        for hit in hits:
            document_terms = set(tokenize(hit.chunk.content))
            overlap = len(query_terms & document_terms) / len(query_terms) if query_terms else 0.0
            identity = " ".join(
                (
                    hit.chunk.title,
                    str(hit.chunk.metadata.get("model", "")),
                    str(hit.chunk.metadata.get("heading", "")),
                    hit.chunk.location.section or "",
                )
            )
            identity_terms = set(tokenize(identity))
            identity_overlap = (
                len(query_terms & identity_terms) / len(query_terms) if query_terms else 0.0
            )
            # A normalized candidate can otherwise be discarded again when
            # multi-query fusion reranks everything against only the raw wording.
            if manual_terms and manual_terms != query_terms:
                overlap = max(overlap, len(manual_terms & document_terms) / len(manual_terms))
                identity_overlap = max(
                    identity_overlap, len(manual_terms & identity_terms) / len(manual_terms)
                )
            # V3 ablation over the complete 24-document corpus showed that
            # generic body overlap was drowning out exact model/section
            # identity. This zero-token mix improved Recall@5, MRR and nDCG
            # together while retaining the fused signal.
            score = min(
                1.0,
                0.50 * overlap + 0.20 * hit.fused_score + 0.30 * identity_overlap,
            )
            # Chinese nicknames and SKU codes are interchangeable identifiers.
            # Only rank a matching section higher when both are resolved.
            if requested and _hit_model(hit) == requested:
                heading = str(hit.chunk.metadata.get("heading", ""))
                section_match = any(section in heading for group in groups for section in group)
                score = min(1.0, score + (0.16 if section_match else 0.04))
            elif overlap and any(topic in hit.chunk.title for topic in guides):
                score = min(1.0, score + 0.10)
            reranked.append(replace(hit, rerank_score=score))
        reranked.sort(key=lambda item: (-item.score, item.chunk.chunk_id))
        return tuple(reranked[:limit])


@dataclass(frozen=True)
class RerankObservation:
    success: bool
    duration_ms: float
    error_type: str | None = None


class FallbackReranker:
    """Use a local reranker when the optional cloud boundary is unavailable."""

    def __init__(
        self,
        primary: RerankerPort | None,
        fallback: RerankerPort,
        *,
        observe: Callable[[RerankObservation], None] | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._observe = observe

    async def rerank(
        self,
        query: str,
        hits: Sequence[SearchHit],
        limit: int,
    ) -> Sequence[SearchHit]:
        if self._primary is None:
            return await self._fallback.rerank(query, hits, limit)
        started = monotonic()
        try:
            ranked = await self._primary.rerank(query, hits, limit)
        except Exception as error:
            duration_ms = round((monotonic() - started) * 1000, 3)
            self._record(
                RerankObservation(
                    success=False,
                    duration_ms=duration_ms,
                    error_type=type(error).__name__,
                )
            )
            logger.warning(
                "cloud reranker degraded; using local fallback",
                extra={
                    "component": "reranker",
                    "provider": "dashscope",
                    "error_type": type(error).__name__,
                    "duration_ms": round(duration_ms),
                },
            )
            return await self._fallback.rerank(query, hits, limit)
        duration_ms = round((monotonic() - started) * 1000, 3)
        self._record(RerankObservation(success=True, duration_ms=duration_ms))
        logger.info(
            "cloud reranker completed",
            extra={
                "component": "reranker",
                "provider": "dashscope",
                "duration_ms": round(duration_ms),
                "candidate_count": len(hits),
                "result_count": len(ranked),
            },
        )
        return ranked

    def _record(self, observation: RerankObservation) -> None:
        if self._observe is None:
            return
        try:
            self._observe(observation)
        except Exception as error:
            logger.warning(
                "reranker observation callback failed",
                extra={
                    "component": "reranker",
                    "error_type": type(error).__name__,
                },
            )


class AdaptiveReranker:
    """Use local ranking by default and cloud ranking for hard queries."""

    def __init__(
        self,
        primary: RerankerPort | None,
        fallback: RerankerPort,
        *,
        observe: Callable[[RerankObservation], None] | None = None,
    ) -> None:
        self._cloud_enabled = primary is not None
        self._cloud = FallbackReranker(primary, fallback, observe=observe)
        self._local = fallback

    async def rerank(
        self,
        query: str,
        hits: Sequence[SearchHit],
        limit: int,
    ) -> Sequence[SearchHit]:
        if self._cloud_enabled and should_use_cloud_rerank(query, hits):
            logger.info(
                "adaptive reranker selected cloud provider",
                extra={"component": "reranker", "route": "cloud"},
            )
            return await self._cloud.rerank(query, hits, limit)
        logger.info(
            "adaptive reranker selected local provider",
            extra={"component": "reranker", "route": "local"},
        )
        return await self._local.rerank(query, hits, limit)


class HybridRetriever:
    def __init__(
        self,
        embeddings: EmbeddingPort,
        vector_store: VectorStorePort,
        keyword_search: KeywordSearchPort,
        reranker: RerankerPort,
        *,
        candidate_limit: int = 10,
        result_limit: int = 5,
        rrf_k: int = 60,
        channel_timeout_seconds: float = 3.0,
    ) -> None:
        if candidate_limit < result_limit or result_limit < 1:
            raise ValueError("candidate_limit must cover result_limit")
        if rrf_k < 1:
            raise ValueError("rrf_k must be positive")
        if channel_timeout_seconds <= 0:
            raise ValueError("channel timeout must be positive")
        self._channel_timeout = channel_timeout_seconds
        self._embedding_guard = CircuitBreaker("query_embedding")
        self._search_guard = CircuitBreaker("vector_search")
        self._embeddings = embeddings
        self._vector_store = vector_store
        self._keyword_search = keyword_search
        self._reranker = reranker
        self._candidate_limit = candidate_limit
        self._result_limit = result_limit
        self._rrf_k = rrf_k

    async def retrieve(self, query: str) -> RetrievalResult:
        search_limit = self._candidate_limit + (4 if len(_requested_models(query)) > 1 else 0)
        vector_result, keyword_result = await asyncio.gather(
            self._vector_search(query),
            asyncio.wait_for(self._keyword_candidates(query, search_limit), self._channel_timeout),
            return_exceptions=True,
        )
        for name, outcome in (("vector_store", vector_result), ("keyword_index", keyword_result)):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, Exception):
                logger.warning("retrieval branch unavailable", extra={
                    "component": name, "error_type": type(outcome).__name__,
                    "timeout_seconds": self._channel_timeout,
                })
        degraded: list[str] = []
        if isinstance(vector_result, BaseException):
            degraded.append("vector_store")
            vectors: Sequence[ScoredChunk] = ()
        else:
            vectors = vector_result
        if isinstance(keyword_result, BaseException):
            degraded.append("keyword_index")
            keywords: Sequence[ScoredChunk] = ()
        else:
            keywords = keyword_result
        if not vectors and not keywords and len(degraded) == 2:
            raise RetrievalUnavailable("all retrieval dependencies failed")

        fused = reciprocal_rank_fusion(vectors, keywords, rrf_k=self._rrf_k)
        routed = route_candidates(query, fused)
        final_limit = max(self._result_limit, 8 if is_collection_query(query) else 4)
        try:
            reranked = tuple(await self._reranker.rerank(query, routed, final_limit))
        except Exception:
            logger.warning(
                "reranker degraded; using fused order",
                exc_info=True,
                extra={"component": "reranker"},
            )
            degraded.append("reranker")
            reranked = tuple(routed[:final_limit])
        reranked = ensure_explicit_model_coverage(query, reranked, routed)
        confidence = _evidence_confidence(reranked)
        return RetrievalResult(
            hits=reranked,
            confidence=confidence,
            degraded_dependencies=tuple(degraded),
            conflicting_sources=_has_conflicts(reranked),
        )

    async def _keyword_candidates(self, query: str, limit: int) -> Sequence[ScoredChunk]:
        original = await self._keyword_search.search(query, limit)
        hint = manual_search_hint(query)
        if not hint or not original or hint == query:
            return original
        # Keep raw lexical scores for the original question. A heading lookup
        # may rescue a missed chapter, but cannot manufacture high confidence.
        original_ids = {hit.chunk.chunk_id for hit in original}
        try:
            async with asyncio.timeout(min(0.25, self._channel_timeout / 4)):
                hinted = await self._keyword_search.search(hint, min(limit, 6))
        except Exception as exc:
            logger.warning("section lookup skipped", extra={
                "component": "keyword_hint", "error_type": type(exc).__name__,
            })
            return original
        model = _requested_models(query)[0]
        extra = [
            replace(item, score=min(item.score, original[-1].score))
            for item in hinted
            if item.chunk.chunk_id not in original_ids and item.chunk.metadata.get("model") == model
        ][:min(3, limit // 3)]
        return (*original[:limit - len(extra)], *extra)

    async def _vector_search(self, query: str) -> Sequence[ScoredChunk]:
        deadline = asyncio.get_running_loop().time() + self._channel_timeout
        guard = self._embedding_guard
        try:
            with guard.attempt():
                async with asyncio.timeout_at(deadline):
                    query_vector = await self._embeddings.embed_query(query)
            search_limit = self._candidate_limit + (4 if len(_requested_models(query)) > 1 else 0)
            guard = self._search_guard
            with guard.attempt():
                async with asyncio.timeout_at(deadline):
                    return await self._vector_store.search(query_vector, search_limit)
        except Exception as exc:
            logger.warning(
                "vector retrieval stage failed",
                extra={"component": guard.component, "error_type": type(exc).__name__},
            )
            raise

    async def rerank_candidates(
        self, query: str, hits: Sequence[SearchHit], limit: int
    ) -> tuple[SearchHit, ...]:
        """Expose final reranking without leaking the concrete reranker adapter."""
        return tuple(await self._reranker.rerank(query, hits, limit))


class MergedRetriever:
    """Merge a primary retriever with a dynamic local corpus retriever.

    Uploaded text/markdown files are intentionally available immediately through
    lexical retrieval even before they have been embedded into the durable vector
    store. This keeps the upload workflow useful in local demos and internships.
    """

    def __init__(
        self,
        primary: RetrieverPort,
        secondary: RetrieverPort,
        *,
        result_limit: int = 5,
    ) -> None:
        self._primary = primary
        self._secondary = secondary
        self._result_limit = result_limit

    async def retrieve(self, query: str) -> RetrievalResult:
        started = monotonic()
        primary_task = asyncio.create_task(self._primary.retrieve(query))
        secondary_task = asyncio.create_task(self._secondary.retrieve(query))
        primary, secondary = await asyncio.gather(
            primary_task, secondary_task, return_exceptions=True
        )
        results: list[RetrievalResult] = []
        degraded: list[str] = []
        for name, item in (("primary_retriever", primary), ("local_corpus", secondary)):
            if isinstance(item, asyncio.CancelledError):
                raise item
            if isinstance(item, BaseException):
                degraded.append(name)
            else:
                results.append(item)
                degraded.extend(item.degraded_dependencies)
        if not results:
            raise RetrievalUnavailable("all merged retrieval dependencies failed")
        merged = _merge_hits([hit for result in results for hit in result.hits])
        logger.info(
            "merged retrieval completed",
            extra={
                "component": "retrieval",
                "stage": "merged",
                "duration_ms": round((monotonic() - started) * 1000),
                "result_count": len(merged[: self._result_limit]),
            },
        )
        bounded_hits = ensure_explicit_model_coverage(
            query,
            merged,
            merged,
            limit=self._result_limit,
        )
        bounded_hits = ensure_section_coverage(query, bounded_hits, merged, self._result_limit)
        return RetrievalResult(
            hits=bounded_hits,
            confidence=max(
                max(result.confidence for result in results),
                _evidence_confidence(bounded_hits),
            ),
            strategy="+".join(dict.fromkeys(result.strategy for result in results)),
            degraded_dependencies=tuple(dict.fromkeys(degraded)),
            conflicting_sources=any(result.conflicting_sources for result in results)
            or _has_conflicts(bounded_hits),
        )


class MultiQueryRetriever:
    """Runs rewritten queries through a retriever, then fuses candidates before reranking."""

    def __init__(
        self,
        retriever: HybridRetriever,
        query_rewriter: QueryRewriterPort,
        *,
        result_limit: int = 5,
        candidate_limit: int = 20,
        rrf_k: int = 60,
        final_reranker: RerankerPort | None = None,
    ) -> None:
        if candidate_limit < result_limit or result_limit < 1:
            raise ValueError("candidate_limit must cover result_limit")
        self._retriever = retriever
        self._query_rewriter = query_rewriter
        self._result_limit = result_limit
        self._candidate_limit = candidate_limit
        self._rrf_k = rrf_k
        self._final_reranker = final_reranker

    async def retrieve(self, query: str) -> RetrievalResult:
        started = monotonic()
        plan = await self._query_rewriter.rewrite(query)
        rewrite_finished = monotonic()
        branch_results = await asyncio.gather(
            *(self._retriever.retrieve(item) for item in plan.queries),
            return_exceptions=True,
        )
        for outcome in branch_results:
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
        successes = [item for item in branch_results if isinstance(item, RetrievalResult)]
        if not successes:
            raise RetrievalUnavailable("all multi-query retrieval branches failed")
        retrieval_finished = monotonic()
        hits = reciprocal_rank_fusion_hits([item.hits for item in successes], rrf_k=self._rrf_k)
        routed = route_candidates(plan.original, hits)
        candidates = routed[: self._candidate_limit]
        final_limit = min(
            self._candidate_limit,
            max(
                self._result_limit,
                8 if is_collection_query(plan.original) else self._result_limit,
            ),
        )
        try:
            if self._final_reranker is None:
                reranked = tuple(
                    await self._retriever.rerank_candidates(
                        plan.original, candidates, final_limit
                    )
                )
            else:
                reranked = tuple(
                    await self._final_reranker.rerank(
                        plan.original, candidates, final_limit
                    )
                )
            reranker_degraded: tuple[str, ...] = ()
        except Exception:
            logger.warning("multi-query reranker degraded", exc_info=True)
            reranked = candidates[:final_limit]
            reranker_degraded = ("reranker",)
        reranked = cohere_reranked_hits(plan.original, reranked)
        reranked = ensure_explicit_model_coverage(plan.original, reranked, routed)
        reranked = ensure_section_coverage(plan.original, reranked, routed, final_limit)
        logger.info(
            "multi-query retrieval timings",
            extra={
                "component": "retrieval",
                "stage": "multi_query",
                "query_rewrite_ms": round((rewrite_finished - started) * 1000),
                "candidate_retrieval_ms": round((retrieval_finished - rewrite_finished) * 1000),
                "rerank_ms": round((monotonic() - retrieval_finished) * 1000),
                "branch_count": len(plan.queries),
                "result_count": len(reranked),
            },
        )
        return RetrievalResult(
            hits=reranked,
            confidence=_evidence_confidence(reranked),
            strategy=f"{plan.strategy}+multi-query+vector+bm25+rrf+rerank",
            degraded_dependencies=tuple(
                dict.fromkeys(
                    dependency for item in successes for dependency in item.degraded_dependencies
                )
            )
            + reranker_degraded,
            conflicting_sources=any(item.conflicting_sources for item in successes)
            or _has_conflicts(reranked),
        )


class LowConfidenceRetryRetriever:
    """Retry weak retrieval once with an LLM-expanded query plan."""

    def __init__(
        self,
        primary: RetrieverPort,
        retry: RetrieverPort,
        *,
        confidence_threshold: float = 0.5,
    ) -> None:
        if not 0.0 <= confidence_threshold <= 1.0:
            raise ValueError("confidence threshold must be normalized")
        self._primary = primary
        self._retry = retry
        self._confidence_threshold = confidence_threshold

    async def retrieve(self, query: str) -> RetrievalResult:
        primary = await self._primary.retrieve(query)
        primary_assessment = assess_evidence(
            query,
            primary.hits[:4],
            confidence=primary.confidence,
        )
        if primary.conflicting_sources or "vector_store" in primary.degraded_dependencies:
            # Do not repeat an unavailable provider through a second query plan.
            return primary
        if primary_assessment.knowledge_boundary_unsupported:
            return primary
        if (
            primary.confidence >= self._confidence_threshold
            and primary_assessment.supported
            and _query_evidence_coverage(query, primary.hits[:4]) >= 0.08
        ):
            return primary
        started = monotonic()
        try:
            retried = await self._retry.retrieve(query)
        except Exception as error:
            logger.warning(
                "low-confidence query rewrite degraded; retaining original retrieval",
                extra={
                    "component": "query-rewrite",
                    "error_type": type(error).__name__,
                    "duration_ms": round((monotonic() - started) * 1000),
                },
            )
            return replace(
                primary,
                degraded_dependencies=tuple(
                    dict.fromkeys((*primary.degraded_dependencies, "query_rewrite"))
                ),
            )
        if retried.retry_abstained:
            # No search happened. Even an empty primary must retain its provenance.
            return primary
        logger.info(
            "low-confidence query rewrite retry completed",
            extra={
                "component": "query-rewrite",
                "duration_ms": round((monotonic() - started) * 1000),
                "original_confidence": primary.confidence,
                "retry_confidence": retried.confidence,
            },
        )
        retry_assessment = assess_evidence(
            query,
            retried.hits[:4],
            confidence=retried.confidence,
        )
        if retried.intent_topics:
            # Assess against the user text, never the model rewrite. Do not trade
            # a usable first result for a more confident but less relevant one.
            old = _query_evidence_coverage(query, primary.hits[:4])
            new = _query_evidence_coverage(query, retried.hits[:4])
            if (
                not retry_assessment.supported or retried.conflicting_sources
                or "vector_store" in retried.degraded_dependencies
                or (primary_assessment.supported and new <= old)
            ):
                return primary
            return retried
        if (
            retry_assessment.supported
            and _query_evidence_coverage(query, retried.hits[:4])
            > _query_evidence_coverage(query, primary.hits[:4])
        ):
            return retried
        return retried if retried.confidence >= primary.confidence else primary


def _query_evidence_coverage(query: str, hits: Sequence[SearchHit]) -> float:
    query_terms = {term for term in tokenize(lexical_query(query)) if len(term) > 1}
    if not query_terms or not hits:
        return 0.0
    evidence_terms = {
        term
        for hit in hits
        for term in tokenize(
            " ".join(
                (
                    hit.chunk.title,
                    str(hit.chunk.metadata.get("model", "")),
                    str(hit.chunk.metadata.get("heading", "")),
                    hit.chunk.content,
                )
            )
        )
        if len(term) > 1
    }
    return len(query_terms & evidence_terms) / len(query_terms)


def _merge_hits(hits: Sequence[SearchHit]) -> tuple[SearchHit, ...]:
    merged: dict[str, SearchHit] = {}
    for hit in hits:
        key = f"{hit.chunk.document_id}:{hit.chunk.chunk_id}"
        existing = merged.get(key)
        if existing is None or hit.score > existing.score:
            merged[key] = hit
    ordered = list(merged.values())
    ordered.sort(key=lambda item: (-item.score, item.chunk.chunk_id))
    return tuple(ordered)


def reciprocal_rank_fusion(
    vector_hits: Sequence[ScoredChunk],
    keyword_hits: Sequence[ScoredChunk],
    *,
    rrf_k: int = 60,
    vector_weight: float = 1.0,
    keyword_weight: float = 1.0,
) -> tuple[SearchHit, ...]:
    combined: dict[str, dict[str, Any]] = {}
    for rank, scored in enumerate(vector_hits, 1):
        state = combined.setdefault(
            scored.chunk.chunk_id,
            {
                "chunk": scored.chunk,
                "vector_score": None,
                "keyword_score": None,
                "rrf": 0.0,
            },
        )
        state["vector_score"] = scored.score
        state["rrf"] += vector_weight / (rrf_k + rank)
    for rank, scored in enumerate(keyword_hits, 1):
        state = combined.setdefault(
            scored.chunk.chunk_id,
            {
                "chunk": scored.chunk,
                "vector_score": None,
                "keyword_score": None,
                "rrf": 0.0,
            },
        )
        state["keyword_score"] = scored.score
        state["rrf"] += keyword_weight / (rrf_k + rank)
    maximum = (vector_weight + keyword_weight) / (rrf_k + 1)
    hits = [
        SearchHit(
            chunk=state["chunk"],
            vector_score=state["vector_score"],
            keyword_score=state["keyword_score"],
            fused_score=min(1.0, state["rrf"] / maximum),
        )
        for state in combined.values()
    ]
    hits.sort(key=lambda item: (-item.fused_score, item.chunk.chunk_id))
    return tuple(hits)


def _best_score(first: float | None, second: float | None) -> float | None:
    if first is None or second is None:
        return first if first is not None else second
    return max(first, second)


def reciprocal_rank_fusion_hits(
    ranked_lists: Sequence[Sequence[SearchHit]], *, rrf_k: int = 60
) -> tuple[SearchHit, ...]:
    merged: dict[str, tuple[SearchHit, float]] = {}
    for hits in ranked_lists:
        for rank, hit in enumerate(hits, 1):
            key = f"{hit.chunk.document_id}:{hit.chunk.chunk_id}"
            existing = merged.get(key)
            score = (existing[1] if existing else 0.0) + 1 / (rrf_k + rank)
            if existing:
                previous = existing[0]
                # Preserve each channel's best observation across rewrites.
                # Last-write-wins made confidence depend on rewrite order.
                hit = replace(
                    hit,
                    vector_score=_best_score(previous.vector_score, hit.vector_score),
                    keyword_score=_best_score(previous.keyword_score, hit.keyword_score),
                )
            merged[key] = (hit, score)
    maximum = len(ranked_lists) / (rrf_k + 1)
    output = [
        replace(hit, fused_score=min(1.0, score / maximum), rerank_score=None)
        for hit, score in merged.values()
    ]
    output.sort(key=lambda item: (-item.fused_score, item.chunk.chunk_id))
    return tuple(output)


def _evidence_confidence(hits: Sequence[SearchHit]) -> float:
    if not hits:
        return 0.0
    top = hits[0]
    raw = max(value for value in (top.vector_score, top.keyword_score, 0.0) if value is not None)
    dual_bonus = 0.08 if top.modalities == 2 else 0.0
    agreement_bonus = 0.04 if len(hits) > 1 and hits[1].score >= 0.55 else 0.0
    rank_calibration = top.score + (0.12 if top.modalities == 2 else 0.03)
    return round(
        min(1.0, max(raw + dual_bonus + agreement_bonus, rank_calibration)),
        6,
    )


def _has_conflicts(hits: Sequence[SearchHit]) -> bool:
    claims: dict[str, set[str]] = {}
    for hit in hits[:5]:
        if hit.score < 0.58:
            continue
        claim_id = hit.chunk.metadata.get("claim_id")
        claim_value = hit.chunk.metadata.get("claim_value")
        if claim_id is None or claim_value is None:
            continue
        claims.setdefault(str(claim_id), set()).add(str(claim_value))
    return any(len(values) > 1 for values in claims.values())
