from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

from .models import Chunk, ScoredChunk
from .query_rewrite import manual_vocabulary

_WORD = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+", re.IGNORECASE)
_BRUSH_TANGLE = re.compile(
    r"(?P<brush>主刷|滚刷|边刷|(?<!牙)刷子)(?:上面?|里面?)?"
    r"(?:缠绕|缠|绕|卷)(?:住|满|着)?了?(?:好?[一两几](?:圈|堆|团|层|撮|根)|很多|好多)?"
    r"(?:头发|长发|毛发|猫毛|狗毛|宠物毛)了?"
    r"(?:[，, ]*(?:咋弄|咋办|怎么弄|怎么办|怎么处理|怎么清理|如何处理|如何清理))?"
)


def lexical_query(query: str) -> str:
    """Use maintenance vocabulary only for keyword matching, never for generation."""

    def tangle_terms(match: re.Match[str]) -> str:
        # An unspecified brush can match either section without picking one for the user.
        brush = match["brush"]
        component = "主刷 边刷" if brush == "刷子" else brush
        return f"清理{component} 毛发缠绕"

    return _BRUSH_TANGLE.sub(tangle_terms, query)


def tokenize(text: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for match in _WORD.finditer(text.lower()):
        value = match.group(0)
        if value and "\u4e00" <= value[0] <= "\u9fff":
            if len(value) == 1:
                tokens.append(value)
            else:
                tokens.extend(value[index : index + 2] for index in range(len(value) - 1))
        else:
            tokens.append(value)
    return tuple(tokens)


class BM25KeywordIndex:
    """Deterministic in-process BM25 adapter for tests and small deployments."""

    def __init__(
        self,
        chunks: Sequence[Chunk] = (),
        *,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self._k1 = k1
        self._b = b
        self._chunks: dict[str, Chunk] = {
            chunk.chunk_id: chunk for chunk in chunks
        }

        self._counts = {
            key: Counter(tokenize(chunk.content)) for key, chunk in self._chunks.items()
        }
        self._lengths = {key: counts.total() for key, counts in self._counts.items()}

    async def replace_document(
        self,
        document_id: str,
        document_version: str,
        chunks: Sequence[Chunk],
    ) -> None:
        stale = [
            chunk_id
            for chunk_id, chunk in self._chunks.items()
            if chunk.document_id == document_id
        ]
        for chunk_id in stale:
            del self._chunks[chunk_id]
            del self._counts[chunk_id]
            del self._lengths[chunk_id]
        for chunk in chunks:
            self._chunks[chunk.chunk_id] = chunk
            counts = Counter(tokenize(chunk.content))
            self._counts[chunk.chunk_id] = counts
            self._lengths[chunk.chunk_id] = counts.total()

    async def search(self, query: str, limit: int) -> Sequence[ScoredChunk]:
        # Apply only the existing manual vocabulary for this keyword lookup.
        # Vector search, original question, and release evidence rules stay unchanged.
        lookup = manual_vocabulary(lexical_query(query))
        query_terms = tuple(dict.fromkeys(tokenize(lookup)))
        if not query_terms or not self._chunks or limit <= 0:
            return ()
        documents = tuple(self._chunks.values())
        average_length = sum(self._lengths.values()) / len(documents)
        document_frequency = {
            term: sum(term in counts for counts in self._counts.values())
            for term in query_terms
        }
        ranked: list[ScoredChunk] = []
        for chunk in documents:
            counts = self._counts[chunk.chunk_id]
            raw_score = 0.0
            matched = 0
            for term in query_terms:
                frequency = counts[term]
                if not frequency:
                    continue
                matched += 1
                frequency_docs = document_frequency[term]
                inverse_frequency = math.log(
                    1
                    + (len(documents) - frequency_docs + 0.5)
                    / (frequency_docs + 0.5)
                )
                denominator = frequency + self._k1 * (
                    1
                    - self._b
                    + self._b * self._lengths[chunk.chunk_id] / max(1.0, average_length)
                )
                raw_score += (
                    inverse_frequency
                    * frequency
                    * (self._k1 + 1)
                    / denominator
                )
            if not matched:
                continue
            coverage = matched / len(query_terms)
            saturation = raw_score / (raw_score + 4.0)
            score = min(1.0, 0.72 * coverage + 0.28 * saturation)
            ranked.append(ScoredChunk(chunk=chunk, score=score))
        ranked.sort(key=lambda item: (-item.score, item.chunk.chunk_id))
        return tuple(ranked[:limit])

    async def delete_document(self, document_id: str) -> None:
        await self.replace_document(document_id, "", ())
