from __future__ import annotations

import re
import stat
from collections.abc import Callable
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from backend.app.rag.bundled_guides import CONSUMABLES_GUIDE_PATH, CONSUMABLES_GUIDE_SOURCE
from backend.app.rag.chunking import DocumentChunker
from backend.app.rag.evidence import has_filter_drying_rule, is_filter_reinstallation_query
from backend.app.rag.lexical import BM25KeywordIndex
from backend.app.rag.models import Chunk, DocumentRecord, DocumentType, RetrievalResult, SearchHit
from backend.app.rag.retrieval import LexicalReranker
from backend.app.rag.retrieval_planning import (
    FEATURE_CONFIRMATION_PATTERN,
    _requested_models,
    is_collection_query,
)


class LocalTextCorpusRetriever:
    """Keyword retriever over bundled text knowledge files.

    This is a production-friendly fallback for small deployments: the app can
    still answer from cited local material when a vector store has not been
    ingested yet.
    """

    def __init__(
        self, root: str, *, result_limit: int = 5, include_uploaded_files: bool = True
    ) -> None:
        self._root = Path(root)
        self._result_limit = result_limit
        self._include_uploaded_files = include_uploaded_files
        self._fingerprint: tuple[tuple[str, int, int], ...] = ()
        self._keyword_index = BM25KeywordIndex(())
        self._filter_reinstallation_index = self._keyword_index
        self._reranker = LexicalReranker()

    async def retrieve(self, query: str) -> RetrievalResult:
        self._refresh_if_needed()
        # An alias and an unconfirmed feature can rank generic guides above
        # the model's own feature list. Keep a single bounded lexical search.
        keywords = query
        if re.search(FEATURE_CONFIRMATION_PATTERN, query) and not is_collection_query(query):
            models = _requested_models(query)
            if len(models) == 1:
                keywords = f"{query} {models[0]} 已确认功能"
        keyword_index = (
            self._filter_reinstallation_index
            if is_filter_reinstallation_query(query) else self._keyword_index
        )
        keyword_hits = await keyword_index.search(keywords, self._result_limit * 2)
        hits = tuple(
            SearchHit(
                chunk=item.chunk,
                vector_score=None,
                keyword_score=item.score,
                fused_score=item.score,
            )
            for item in keyword_hits
        )
        reranked = tuple(await self._reranker.rerank(query, hits, self._result_limit))
        return RetrievalResult(
            hits=reranked,
            confidence=_confidence(reranked),
            strategy="bm25+local-text-corpus",
            # This branch is deliberately lexical. Only the hybrid retriever
            # knows whether the vector channel actually failed.
            degraded_dependencies=(),
        )

    def _refresh_if_needed(self) -> None:
        fingerprint = _fingerprint(self._root, self._include_uploaded_files)
        if fingerprint == self._fingerprint:
            return
        chunks = _load_chunks(self._root, self._include_uploaded_files)
        base = tuple(chunk for chunk in chunks if chunk.source != CONSUMABLES_GUIDE_SOURCE)
        scoped = tuple(chunk for chunk in chunks if has_filter_drying_rule(chunk))
        self._keyword_index = BM25KeywordIndex(base)
        # Scope both recall and IDF effects to this one intent. Merely dropping
        # the new section from the results would still alter old scores/ranks.
        self._filter_reinstallation_index = (
            BM25KeywordIndex((*base, *scoped)) if len(scoped) == 1 else self._keyword_index
        )
        self._fingerprint = fingerprint


def _load_chunks(root: Path, include_uploaded_files: bool = True) -> tuple[Chunk, ...]:
    if not root.exists():
        return ()
    chunker = DocumentChunker()
    chunks: list[Chunk] = []
    for path in _iter_corpus_files(root, include_uploaded_files):
        content = path.read_text(encoding="utf-8", errors="ignore").strip()
        if not content:
            continue
        relative = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        document = DocumentRecord(
            document_id=str(uuid5(NAMESPACE_URL, relative)),
            title=path.stem.strip(".") or path.name,
            source=f"file://data/{relative}",
            document_type=DocumentType.MARKDOWN if suffix == ".md" else DocumentType.TEXT,
            content=content,
        )
        chunks.extend(chunker.split(document))
    return tuple(chunks)


def _is_plain_path(path: Path, is_kind: Callable[[int], bool]) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    # lstat also exposes Windows directory junctions/reparse points.
    is_reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return bool(not is_reparse and is_kind(info.st_mode))


def _iter_corpus_files(root: Path, include_uploaded_files: bool = True) -> tuple[Path, ...]:
    paths: list[Path] = []
    for suffix in ("*.txt", "*.md", "*.markdown"):
        paths.extend(root.glob(suffix))
        paths.extend((root / "catalog").glob(suffix))
        uploads = root / "uploads" / "knowledge"
        if include_uploaded_files and uploads.exists():
            paths.extend(uploads.rglob(suffix))
    selected = {path for path in paths if path.is_file()}
    # This bundled guide is reviewed; do not recurse into model manuals,
    # prototype drafts, or inactive uploads to make it reachable.
    guide = root / CONSUMABLES_GUIDE_PATH
    if (
        _is_plain_path(root, stat.S_ISDIR)
        and _is_plain_path(guide.parent, stat.S_ISDIR)
        and _is_plain_path(guide, stat.S_ISREG)
    ):
        selected.add(guide)
    return tuple(sorted(selected))


def _fingerprint(
    root: Path, include_uploaded_files: bool = True
) -> tuple[tuple[str, int, int], ...]:
    return tuple(
        (
            path.relative_to(root).as_posix(),
            path.stat().st_size,
            path.stat().st_mtime_ns,
        )
        for path in _iter_corpus_files(root, include_uploaded_files)
    )


def _confidence(hits: tuple[SearchHit, ...]) -> float:
    if not hits:
        return 0.0
    top_score = hits[0].score
    support_bonus = 0.06 if len(hits) > 1 and hits[1].score >= 0.45 else 0.0
    return round(min(1.0, top_score + support_bonus), 6)
