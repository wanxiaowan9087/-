from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from backend.app.rag.local_corpus import LocalTextCorpusRetriever
from evals.run_rag_eval import THRESHOLDS, evaluate


@pytest.mark.asyncio
async def test_keyword_lookup_uses_manual_alias_without_a_second_search(tmp_path, monkeypatch):
    (tmp_path / "maintain.md").write_text(
        "# 日常维护\n\n滤网需要晾干后装回。清洁滚刷前关机。",
        encoding="utf-8",
    )
    retriever = LocalTextCorpusRetriever(str(tmp_path), include_uploaded_files=False)
    retriever._refresh_if_needed()
    search = AsyncMock(wraps=retriever._keyword_index.search)
    monkeypatch.setattr(retriever._keyword_index, "search", search)

    result = await retriever.retrieve("滤芯")
    assert result.hits[0].chunk.title == "maintain"
    assert "滤网需要晾干后装回" in result.hits[0].chunk.content
    search.assert_awaited_once()


@pytest.mark.asyncio
async def test_ablation_keeps_the_final_ranker_and_gates():
    with pytest.raises(ValueError, match="requires a final multi-query reranker"):
        await evaluate(ablate_first_reranker=True)
    default = await evaluate(query_normalization=True)
    comparison = await evaluate(query_normalization=True, ablate_first_reranker=True)
    assert default["first_reranker"] == "lexical"
    assert comparison["first_reranker"] == "fused-cutoff"
    assert default["dataset_cases"] == comparison["dataset_cases"] == 25
    assert set(default["gates"]) == set(comparison["gates"]) == set(THRESHOLDS)
    assert [case["case_id"] for case in default["cases"]] == [
        case["case_id"] for case in comparison["cases"]
    ]
