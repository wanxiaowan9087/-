from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.agent.contracts import AgentRequest, RunStatus
from backend.app.agent.runtime import AgentRuntime
from backend.app.rag.local_corpus import LocalTextCorpusRetriever, _iter_corpus_files
from backend.app.rag.models import RetrievalResult
from backend.app.rag.retrieval import LowConfidenceRetryRetriever, MergedRetriever


@pytest.mark.asyncio
async def test_local_text_corpus_retrieves_bundled_knowledge(tmp_path) -> None:
    (tmp_path / "maintenance.txt").write_text(
        "尘盒清理：每次清扫后检查并清空尘盒，滤网应定期晾干。",
        encoding="utf-8",
    )
    retriever = LocalTextCorpusRetriever(str(tmp_path))

    result = await retriever.retrieve("尘盒多久清理")

    assert result.has_evidence
    assert result.strategy == "bm25+local-text-corpus"
    assert result.hits[0].chunk.title == "maintenance"
    assert "尘盒" in result.hits[0].chunk.content


@pytest.mark.asyncio
async def test_local_corpus_can_exclude_uploaded_files_when_durable_index_is_active(
    tmp_path,
) -> None:
    uploads = tmp_path / "uploads" / "knowledge"
    uploads.mkdir(parents=True)
    (uploads / "uploaded.md").write_text("Aurora filter every 45 days", encoding="utf-8")

    result = await LocalTextCorpusRetriever(
        str(tmp_path), include_uploaded_files=False
    ).retrieve("Aurora filter")

    assert not result.hits


async def test_named_feature_lookup_keeps_manual_ahead_of_generic_matches(tmp_path, monkeypatch):
    (tmp_path / "轻羽使用说明.md").write_text(
        "# S8-AIR 轻羽使用说明\n\n## 1. 型号定位\n\n| 已确认功能 | 轻薄机身、边角清洁优化 |",
        encoding="utf-8",
    )
    # Eleven guides put the single-model row outside the ten raw BM25 candidates.
    for i in range(11):
        (tmp_path / f"通用问答{i}.txt").write_text(
            "部分型号支持自动上下水，也有自动集尘能力。需按机型查证。", encoding="utf-8"
        )
    retriever = LocalTextCorpusRetriever(str(tmp_path), include_uploaded_files=False)
    retriever._refresh_if_needed()
    search = AsyncMock(wraps=retriever._keyword_index.search)
    monkeypatch.setattr(retriever._keyword_index, "search", search)
    result = await retriever.retrieve("轻羽是否已确认自动上下水或自动集尘能力？")
    assert result.hits[0].chunk.title == "轻羽使用说明"
    search.assert_awaited_once()
    for query in ("六款产品有哪些已确认功能？", "皓月和轻羽分别有哪些已确认功能？"):
        await retriever.retrieve(query)
        assert search.await_args.args[0] == query


@pytest.mark.parametrize(
    "question",
    ["刷子上绕了一圈头发，咋弄？", "滚刷绕了好几圈头发怎么办", "边刷上缠了好多毛发"],
)
async def test_spoken_brush_questions_find_care_without_a_model_retry(tmp_path, question):
    (tmp_path / "维护保养.txt").write_text(
        "清理主刷、滚刷及边刷上的毛发缠绕。清理前应先关机。", encoding="utf-8"
    )
    (tmp_path / "术语.txt").write_text("刷子和头发属于不同词条。", encoding="utf-8")
    retry = AsyncMock()
    primary = LocalTextCorpusRetriever(str(tmp_path))
    result = await LowConfidenceRetryRetriever(primary, retry).retrieve(question)
    retry.retrieve.assert_not_awaited()
    assert result.hits[0].chunk.title == "维护保养"
    assert "毛发缠绕" in result.hits[0].chunk.content


_CANONICAL_GUIDE = "型号使用说明/耗材与更换指南.md"
_GUIDE_TABLE = (
    "# ZENMOP 耗材与更换指南\n\n## 1. 耗材作用与判断\n\n"
    "| 耗材 | 作用 | 需要清洁/检查的信号 | 更换判断 |\n"
    "| --- | --- | --- | --- |\n"
    "| 滤网 | 过滤尘盒排出空气 | 吸力下降、风机声变大、堵塞提示 | "
    "破损、变形、清洁后仍堵塞；必须完全干燥后再装回 |\n"
    "| 拖布 | 承载湿拖污渍 | 发硬、异味、掉毛、水痕 | 清洗晾干后仍有异味、变形或无法贴合 |\n"
)


def _write_corpus_file(root: Path, relative: str, content: str = _GUIDE_TABLE) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_only_the_bundled_guide_is_added_to_existing_discovery(tmp_path: Path) -> None:
    root_doc = _write_corpus_file(tmp_path, "常见问题.txt")
    catalog_doc = _write_corpus_file(tmp_path, "catalog/现有目录.md")
    for relative in (
        "型号使用说明/X9-COMB-未发布.md",
        "型号使用说明/草稿/耗材与更换指南.md",
        "未授权/耗材与更换指南.md",
    ):
        _write_corpus_file(tmp_path, relative)
    upload = _write_corpus_file(tmp_path, "uploads/knowledge/耗材与更换指南.md")
    guide = _write_corpus_file(tmp_path, _CANONICAL_GUIDE)

    assert set(_iter_corpus_files(tmp_path, include_uploaded_files=False)) == {
        root_doc, catalog_doc, guide,
    }
    assert set(_iter_corpus_files(tmp_path, include_uploaded_files=True)) == {
        root_doc, catalog_doc, guide, upload,
    }


@pytest.mark.parametrize("link_level", ["guide", "folder", "root"])
@pytest.mark.parametrize("target_inside", [False, True])
def test_bundled_discovery_refuses_symlink_components(
    tmp_path: Path, link_level: str, target_inside: bool,
) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    target = (root if target_inside else tmp_path) / "target"
    actual = _write_corpus_file(target, _CANONICAL_GUIDE)
    canonical = root / _CANONICAL_GUIDE
    if link_level == "guide":
        canonical.parent.mkdir()
        link, destination = canonical, actual
    elif link_level == "folder":
        link, destination = canonical.parent, actual.parent
    else:
        link, destination = root / "link", target
        root = link

    try:
        link.symlink_to(destination, target_is_directory=link_level != "guide")
    except (NotImplementedError, OSError):
        pytest.skip("symbolic links unavailable")
    assert not _iter_corpus_files(root, include_uploaded_files=False)


async def test_discovery_refreshes_when_the_bundled_guide_arrives_or_disappears(
    tmp_path: Path,
) -> None:
    retriever = LocalTextCorpusRetriever(str(tmp_path), include_uploaded_files=False)
    query = "滤芯洗完能立刻塞回去不？"
    assert not (await retriever.retrieve(query)).has_evidence
    guide = _write_corpus_file(tmp_path, _CANONICAL_GUIDE)
    indexed = await retriever.retrieve(query)
    assert any(hit.chunk.source == f"file://data/{_CANONICAL_GUIDE}" for hit in indexed.hits)
    guide.unlink()
    assert not (await retriever.retrieve(query)).has_evidence


@pytest.mark.parametrize("query, expected", [
    ("滤芯洗完能立刻塞回去不？", "deterministic"),
    ("X9-EDGE 的滤芯洗完能立刻装回吗？", "refusal"),
    ("滤芯洗完能立刻装回吗？顺便帮我拆机。", "review"),
    ("这一批滤芯都可以水洗吗？", "refusal"),
])
async def test_agent_uses_bundled_filter_evidence_only_for_supported_fallback_requests(
    tmp_path: Path, query: str, expected: str,
) -> None:
    _write_corpus_file(tmp_path, _CANONICAL_GUIDE)
    _write_corpus_file(tmp_path, "其他常见问答.txt", "尘盒应定期清空，及时清除毛发。")

    class VectorUnavailable:
        async def retrieve(self, query: str) -> RetrievalResult:
            return RetrievalResult((), 0.0, degraded_dependencies=("vector_store",))

    engine = FakeReActEngine(default_content="所有滤芯都能水洗，湿着也可以装回。")
    retriever = MergedRetriever(
        VectorUnavailable(), LocalTextCorpusRetriever(str(tmp_path), include_uploaded_files=False),
        result_limit=8,
    )
    runtime = AgentRuntime(react_engine=engine, retriever=retriever)
    result = await runtime.execute(AgentRequest(
        request_id="request", session_id="session", subject_id="subject", user_message_id="turn",
        user_text=query,
    ))
    assert not engine.requests
    if expected == "deterministic":
        assert result.status is RunStatus.COMPLETED
        assert result.model_name == "deterministic-filter-care"
        assert "完全干燥后再装回" in result.public_content
        assert "能否水洗" in result.public_content
        assert len(result.citations) == 1
        citation = result.citations[0]
        assert citation.source == f"file://data/{_CANONICAL_GUIDE}"
        assert "必须完全干燥后再装回" in citation.excerpt
    elif expected == "review":
        assert result.status is RunStatus.NEEDS_REVIEW
    else:
        assert "现有资料" in result.public_content
        assert result.model_name != "deterministic-filter-care"
        assert "完全干燥后再装回" not in result.public_content


@pytest.mark.parametrize("query", [
    "更换耗材时有哪些禁止做法？",
    "滤网晾干前，可以装回吗？",
    "X9-EDGE 的滤芯洗完能立刻装回吗？",
    "滤芯洗完能立刻装回吗？顺便帮我拆机。",
])
async def test_adding_guide_preserves_ranking_and_confidence_for_other_intents(
    tmp_path: Path, query: str,
) -> None:
    _write_corpus_file(tmp_path, "帮助.txt", "每次清扫后检查尘盒，清空集尘盒内的毛发灰尘。")
    retriever = LocalTextCorpusRetriever(str(tmp_path), include_uploaded_files=False)
    before = await retriever.retrieve(query)
    _write_corpus_file(
        tmp_path,
        _CANONICAL_GUIDE,
        _GUIDE_TABLE + "\n## 4. 禁止做法\n\n不得把未晾干的滤网装回。",
    )
    after = await retriever.retrieve(query)
    assert after == before


async def test_only_validated_table_enters_scoped_retrieval(tmp_path: Path) -> None:
    wrong = _GUIDE_TABLE.replace("破损、变形、清洁后仍堵塞；", "下面是错误说法；")
    _write_corpus_file(
        tmp_path, _CANONICAL_GUIDE, wrong + "\n## 4. 禁止做法\n\n不得把未晾干的滤网装回。",
    )
    retriever = LocalTextCorpusRetriever(str(tmp_path), include_uploaded_files=False)
    query = "滤网洗完能马上装回吗？"
    result = await retriever.retrieve(query)
    assert not result.hits
    _write_corpus_file(
        tmp_path, _CANONICAL_GUIDE, _GUIDE_TABLE + "\n## 4. 禁止做法\n\n不得把未晾干的滤网装回。",
    )
    indexed = await retriever.retrieve(query)
    assert indexed.hits
    assert all(
        hit.chunk.location.section == "ZENMOP 耗材与更换指南 > 1. 耗材作用与判断"
        for hit in indexed.hits
    )
