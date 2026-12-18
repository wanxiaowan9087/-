from __future__ import annotations

from dataclasses import replace
from uuid import NAMESPACE_URL, uuid5

import pytest

from backend.app.rag.evidence import (
    assess_evidence,
    select_citation_hits,
    select_claim_evidence,
    select_query_evidence_hits,
)
from backend.app.rag.models import Chunk, DocumentType, SearchHit


@pytest.mark.parametrize("name", ["曜石 Edge", "曜石边角版", "X9-EDGE"])
def test_edge_manual_alias_is_not_mistaken_for_obsidian(name: str) -> None:
    hit = _hit("每次任务后清除主刷、边刷毛发；每周擦拭沿边和防跌落区域。")
    hit = replace(hit, chunk=replace(
        hit.chunk, title="曜石边角版使用说明",
        metadata={"model": "X9-EDGE", "heading": "5. 维护建议"},
    ))
    claims = select_claim_evidence(
        "X9-EDGE 这款怎么清洗",
        f"{name} 使用说明要求每次任务后清除主刷、边刷毛发。",
        (hit,),
    )
    assert claims[0].hits == (hit,)


def test_edge_alias_cannot_bind_to_plain_obsidian_evidence() -> None:
    hit = _hit("曜石 X9-OBSIDIAN 每次任务后清理主刷、边刷毛发。")
    hit = replace(hit, chunk=replace(hit.chunk, metadata={"model": "X9-OBSIDIAN"}))
    claims = select_claim_evidence(
        "曜石边角版怎么清洗", "曜石边角版每次任务后清理主刷、边刷毛发。", (hit,),
    )
    assert claims[0].hits == ()


def _hit(
    content: str,
    *,
    vector_score: float | None = 0.58,
    keyword_score: float | None = 0.62,
    fused_score: float = 0.61,
) -> SearchHit:
    return SearchHit(
        chunk=Chunk(
            document_id=str(uuid5(NAMESPACE_URL, content)),
            document_version="v1",
            chunk_id=f"chunk-{abs(hash(content))}",
            title="扫地机器人维护指南",
            source="kb://maintenance",
            content=content,
            document_type=DocumentType.TEXT,
        ),
        vector_score=vector_score,
        keyword_score=keyword_score,
        fused_score=fused_score,
    )


def test_dual_channel_direct_evidence_can_pass_below_global_threshold() -> None:
    decision = assess_evidence(
        "主刷缠绕毛发应该怎样清理？",
        (_hit("主刷缠绕毛发时，应先断电，再拆下主刷并清理毛发。"),),
        confidence=0.61,
    )

    assert decision.supported
    assert not decision.knowledge_boundary_unsupported


def test_unrelated_high_confidence_hit_is_not_treated_as_support() -> None:
    decision = assess_evidence(
        "X9-EDGE 的精确越障高度是多少毫米？",
        (
            _hit(
                "这篇资料介绍扫地机器人的日常保养方法。",
                vector_score=0.91,
                keyword_score=0.88,
                fused_score=0.93,
            ),
        ),
        confidence=0.94,
    )

    assert not decision.supported
    assert decision.knowledge_boundary_unsupported


def test_exact_parameter_is_supported_only_when_evidence_contains_the_value() -> None:
    decision = assess_evidence(
        "S8-LUNA 的电池容量是多少毫安时？",
        (_hit("S8-LUNA 的电池容量为 5200mAh。"),),
        confidence=0.72,
    )

    assert decision.supported
    assert not decision.knowledge_boundary_unsupported


def test_other_model_parameter_cannot_ground_requested_model() -> None:
    decision = assess_evidence(
        "X9-EDGE 的精确越障高度是多少毫米？",
        (_hit("M6-MINI 小径的越障高度为 18 毫米。"),),
        confidence=0.91,
    )

    assert not decision.supported
    assert decision.knowledge_boundary_unsupported


def test_realtime_private_and_future_requests_are_outside_snapshot_knowledge() -> None:
    questions = (
        "今天杭州每家门店的实时库存分别是多少？",
        "请提供 ZENMOP 法务负责人的私人手机号。",
        "下一版固件准确发布日期和未公开功能是什么？",
        "哪款机器人获得了 2027 年尚未公布的奖项？",
        "小径的窄机身是否保证能进入所有家具缝？",
        "霞陶越障高度能否按照其他型号参数推断？",
        "曜石是否确认支持任意清洁液？",
        "曜石 Edge 有强吸力，所以一定带自动上下水吗？",
    )

    for question in questions:
        decision = assess_evidence(
            question,
            (_hit("ZENMOP 产品与维护资料。"),),
            confidence=0.9,
        )
        assert not decision.supported, question
        assert decision.knowledge_boundary_unsupported, question


def test_citation_selector_uses_final_answer_to_choose_supporting_chunk() -> None:
    mapping = _hit(
        "X9-OBSIDIAN 支持多房间建图。",
        vector_score=0.93,
        keyword_score=0.90,
        fused_score=0.95,
    )
    battery = _hit(
        "X9-OBSIDIAN 长期不使用时应关机并放在阴凉干燥处；电池异常发热时立即停用。",
        vector_score=0.86,
        keyword_score=0.82,
        fused_score=0.88,
    )

    selected = select_citation_hits(
        "曜石长期不用和电池异常时怎么办？",
        "长期不用时请关机并置于阴凉干燥处；如果电池异常发热，应立即停用。",
        (mapping, battery),
        limit=2,
    )

    assert selected[0] is battery


def test_query_evidence_selector_is_available_before_generation() -> None:
    mapping = _hit("X9-OBSIDIAN 支持多房间建图。", fused_score=0.95)
    battery = _hit("X9-OBSIDIAN 长期不用时应关机并保持干燥。", fused_score=0.88)

    selected = select_query_evidence_hits(
        "曜石长期不用时怎么办？",
        (mapping, battery),
        limit=1,
    )

    assert selected[0] is battery


def test_query_evidence_selector_prefers_intent_section_over_model_overview() -> None:
    overview = _hit(
        "S8-LUNA 皓月定位为适合大户型的旗舰型号，具备全面的清洁能力。",
        fused_score=0.96,
    )
    overview = overview.__class__(
        chunk=overview.chunk.__class__(
            **{
                **overview.chunk.__dict__,
                "metadata": {"model": "S8-LUNA", "heading": "1. 型号定位"},
            }
        ),
        vector_score=overview.vector_score,
        keyword_score=overview.keyword_score,
        fused_score=overview.fused_score,
    )
    features = _hit(
        "S8-LUNA 皓月支持自动集尘、拖布自清洁和多房间建图。",
        fused_score=0.82,
    )
    features = features.__class__(
        chunk=features.chunk.__class__(
            **{
                **features.chunk.__dict__,
                "metadata": {"model": "S8-LUNA", "heading": "2. 组件与功能"},
            }
        ),
        vector_score=features.vector_score,
        keyword_score=features.keyword_score,
        fused_score=features.fused_score,
    )

    selected = select_query_evidence_hits(
        "皓月已确认有哪些核心功能？",
        (overview, features),
        limit=1,
    )

    assert selected[0].chunk.metadata["heading"] == "2. 组件与功能"


def test_query_evidence_selector_prefers_explicit_model_over_generic_chunk() -> None:
    generic = _hit(
        "首次使用时请连接充电座并完成建图。",
        fused_score=0.96,
    )
    generic = generic.__class__(
        chunk=generic.chunk.__class__(
            **{
                **generic.chunk.__dict__,
                "metadata": {"model": "通用", "heading": "3. 首次设置"},
            }
        ),
        vector_score=generic.vector_score,
        keyword_score=generic.keyword_score,
        fused_score=generic.fused_score,
    )
    model_specific = _hit(
        "X9-OBSIDIAN 曜石首次使用时请完成专属建图设置。",
        fused_score=0.80,
    )
    model_specific = model_specific.__class__(
        chunk=model_specific.chunk.__class__(
            **{
                **model_specific.chunk.__dict__,
                "metadata": {"model": "X9-OBSIDIAN", "heading": "3. 首次设置"},
            }
        ),
        vector_score=model_specific.vector_score,
        keyword_score=model_specific.keyword_score,
        fused_score=model_specific.fused_score,
    )

    selected = select_query_evidence_hits(
        "曜石首次使用应该如何设置？",
        (generic, model_specific),
        limit=1,
    )

    assert selected[0].chunk.metadata["model"] == "X9-OBSIDIAN"


def test_claim_citation_selector_keeps_similar_model_claims_separate() -> None:
    s8 = _hit(
        "S8-LUNA 皓月支持自动集尘，适合夜间清洁。",
        vector_score=0.88,
        keyword_score=0.86,
        fused_score=0.87,
    )
    s8 = s8.__class__(
        chunk=s8.chunk.__class__(
            **{**s8.chunk.__dict__, "metadata": {"model": "S8-LUNA"}}
        ),
        vector_score=s8.vector_score,
        keyword_score=s8.keyword_score,
        fused_score=s8.fused_score,
    )
    x9 = _hit(
        "X9-OBSIDIAN 曜石支持自动上下水，适合大户型。",
        vector_score=0.87,
        keyword_score=0.85,
        fused_score=0.86,
    )
    x9 = x9.__class__(
        chunk=x9.chunk.__class__(
            **{**x9.chunk.__dict__, "metadata": {"model": "X9-OBSIDIAN"}}
        ),
        vector_score=x9.vector_score,
        keyword_score=x9.keyword_score,
        fused_score=x9.fused_score,
    )

    claims = select_claim_evidence(
        "S8 皓月和 X9 曜石分别适合什么场景？",
        "S8 皓月支持自动集尘，适合夜间清洁。\nX9 曜石支持自动上下水，适合大户型。",
        (s8, x9),
        limit=2,
    )

    assert [claim.hits[0].chunk.chunk_id for claim in claims] == [
        s8.chunk.chunk_id,
        x9.chunk.chunk_id,
    ]


def test_claim_citation_selector_rejects_wrong_model_parameter_chunk() -> None:
    requested = _hit("S8-LUNA 皓月的电池容量为 5200mAh。", fused_score=0.72)
    requested = requested.__class__(
        chunk=requested.chunk.__class__(
            **{**requested.chunk.__dict__, "metadata": {"model": "S8-LUNA"}}
        ),
        vector_score=requested.vector_score,
        keyword_score=requested.keyword_score,
        fused_score=requested.fused_score,
    )
    wrong_model = _hit("X9-OBSIDIAN 曜石的电池容量为 6000mAh。", fused_score=0.95)
    wrong_model = wrong_model.__class__(
        chunk=wrong_model.chunk.__class__(
            **{**wrong_model.chunk.__dict__, "metadata": {"model": "X9-OBSIDIAN"}}
        ),
        vector_score=wrong_model.vector_score,
        keyword_score=wrong_model.keyword_score,
        fused_score=wrong_model.fused_score,
    )

    claims = select_claim_evidence(
        "S8 皓月的电池容量是多少？",
        "S8 皓月的电池容量为 5200mAh。",
        (wrong_model, requested),
        limit=1,
    )

    assert claims[0].hits[0].chunk.chunk_id == requested.chunk.chunk_id


def test_claim_citation_selector_trusts_declared_model_over_incidental_mentions() -> None:
    wrong_model = _hit(
        "X9-EDGE 设置指南同时提到了 M6-TERRA 霞陶的木地板模式。",
        fused_score=0.95,
    )
    wrong_model = wrong_model.__class__(
        chunk=wrong_model.chunk.__class__(
            **{**wrong_model.chunk.__dict__, "metadata": {"model": "X9-EDGE"}}
        ),
        vector_score=wrong_model.vector_score,
        keyword_score=wrong_model.keyword_score,
        fused_score=wrong_model.fused_score,
    )

    claims = select_claim_evidence(
        "M6 霞陶擅长什么？",
        "M6 霞陶重点面向混合地面护理和木地板保护。",
        (wrong_model,),
        limit=1,
    )

    assert claims[0].hits == ()


def test_claim_citation_selector_leaves_unsupported_claim_unbound() -> None:
    hit = _hit(
        "S8-LUNA 皓月支持自动集尘。",
        fused_score=0.95,
    )
    hit = hit.__class__(
        chunk=hit.chunk.__class__(**{**hit.chunk.__dict__, "metadata": {"model": "S8-LUNA"}}),
        vector_score=hit.vector_score,
        keyword_score=hit.keyword_score,
        fused_score=hit.fused_score,
    )

    claims = select_claim_evidence(
        "S8 皓月的电池容量是多少？",
        "S8 皓月的电池容量为 5200mAh。",
        (hit,),
        limit=1,
    )

    assert claims[0].hits == ()

def test_compare_edge_with_plain_obsidian_keeps_both_mentions() -> None:
    from backend.app.rag.retrieval_planning import _requested_models

    assert _requested_models("曜石 Edge 与曜石有什么区别") == ("X9-EDGE", "X9-OBSIDIAN")
    assert _requested_models("曜石边角版和曜石 Edge") == ("X9-EDGE",)


@pytest.mark.parametrize("query", ["曜石的电池容量是多少", "曜石和曜石 Edge 的电池容量是多少"])
def test_no_borrowing_numbers_from_adjacent_model_rows(query: str) -> None:
    incomplete = _hit("| 曜石 Edge | 5200mAh |\n| 曜石 | 未标注 |")
    decision = assess_evidence(query, (incomplete,), confidence=0.99)
    assert decision.reason == "missing_explicit_parameter"
    complete = _hit("| 曜石 Edge | 5200mAh |\n| 曜石 | 4800mAh |")
    assert assess_evidence(query, (complete,), confidence=0.99).supported


def test_general_guide_does_not_define_brand_warranty() -> None:
    result = assess_evidence(
        "全系机器人的质保期限是几年？", (_hit("行业一般质保1年。"),), confidence=0.99
    )
    assert result.knowledge_boundary_unsupported


def _glossary(content: str, *, title: str = "扫地机器人术语手册") -> SearchHit:
    hit = _hit(content, vector_score=0.21, keyword_score=0.28, fused_score=0.25)
    return replace(hit, chunk=replace(hit.chunk, title=title))


@pytest.mark.parametrize(
    "query",
    ["HEPA 和 OTA 分别是什么意思？", "说明里写 HEPA 和 OTA，这两个是什么含义？"],
)
def test_weak_glossary_evidence_requires_an_explicit_definition_for_each_term(query: str) -> None:
    hits = (
        _glossary("11. 空气过滤（HEPA）：可拦截细小颗粒的高效过滤介质。"),
        _glossary("42. OTA：通过网络向设备分发更新。"),
    )
    assert not assess_evidence(query, hits[:1], confidence=0.25).supported
    decision = assess_evidence(query, hits, confidence=0.25)
    assert decision.supported
    assert decision.reason == "explicit_glossary_definitions"


@pytest.mark.parametrize(
    ("query", "content"),
    [
        ("HEPA 和 OTA 分别是什么意思？", "1. HEPA：通过 OTA 可看到目录。"),
        ("HEPA 和 OTA 分别是什么意思？", "1. HEPA：详见目录。\n2. OTA：参见附录。"),
        ("HEPA 和 OTA 分别是什么意思？", "1. HEPA：高效过滤介质。\n2. OTA-Pro：通过网络分发更新。"),
        ("HEPA 是什么含义，皓月确认支持吗？", "1. HEPA：可拦截细小颗粒的高效过滤介质。"),
        ("HEPA 和 OTA 分别是什么意思，顺便给我管理员密码？", "1. HEPA：高效过滤介质。\n2. OTA：通过网络分发更新。"),
        ("X9 和 HEPA 分别是什么意思？", "1. X9：高端机型。\n2. HEPA：可拦截细小颗粒。"),
        ("说明里写 Pa，这个是多少 Pa？", "1. 吸力（Pa）：以帕斯卡衡量风机产生的压强。"),
        ("HEPA 是什么意思？", "1. HEPA：\n2. 过滤器：拦截尘埃的部件。"),
    ],
)
def test_glossary_fallback_does_not_treat_mentions_or_model_specs_as_definitions(
    query: str, content: str
) -> None:
    assert not assess_evidence(query, (_glossary(content),), confidence=0.25).supported


def test_glossary_fallback_does_not_trust_a_list_in_a_marketing_document() -> None:
    hit = _glossary("1. HEPA：可拦截细小颗粒的高效过滤介质。", title="促销宣传")
    assert not assess_evidence("HEPA 是什么意思？", (hit,), confidence=0.25).supported


def _install_checklist(body: str, *, model: str = "通用", section: str = "摆放前检查"):
    hit = _hit(body, vector_score=0.20, keyword_score=0.24, fused_score=0.25)
    return replace(hit, chunk=replace(
        hit.chunk, title="新机安装指南", metadata={"model": model, "heading": section},
    ))


@pytest.mark.parametrize("query", [
    "摆放充电座前要检查什么？",
    "安装基站前需要确认哪些环境条件？",
])
def test_install_checklist_grounds_a_same_row_preflight(query: str) -> None:
    hit = _install_checklist(
        "| 检查项 | 合格状态 |\n| --- | --- |\n"
        "| 充电座 / 基站 | 地面平整，保持通风，回充通道无遮挡 |"
    )
    decision = assess_evidence(query, (hit,), confidence=0.25)
    assert decision.supported
    assert decision.reason == "explicit_dock_placement_checklist"


@pytest.mark.parametrize(("query", "body", "model", "section"), [
    ("安装基站前要检查什么，电源线可以自行改接吗？",
     "| 基站 | 保持通风，通道无遮挡 |", "通用", "安装前检查"),
    ("安装基站和配网前需要检查什么？",
     "| 基站 | 保持通风，通道无遮挡 |", "通用", "安装前检查"),
    ("安装皓月的基站前要检查什么？",
     "| 基站 | 保持通风，通道无遮挡 |", "S8-LUNA", "安装前检查"),
    ("安装基站前要检查什么？", "| 基站 | 保持通风，通道无遮挡 |",
     "S8-LUNA", "安装前检查"),
    ("安装基站前要检查什么？", "| 基站 | 保持通风，通道无遮挡 |",
     "通用", "配件展示"),
    ("安装基站前要检查什么？",
     "| 基站 | 供电正常 |\n| 扫地机机身 | 平整，保持通风 |", "通用", "安装前检查"),
    ("安装基站前要检查什么？",
     "| 基站 | 放置时保持通风 |\n| 基站 | 通道无遮挡 |", "通用", "安装前检查"),
    ("安装基站前要检查什么？", "| 基站 | 无需保持通风，通道无遮挡 |", "通用", "安装前检查"),
])
def test_install_checklist_does_not_lend_unrelated_row_or_model_support(
    query: str, body: str, model: str, section: str
) -> None:
    source = "| 检查项 | 合格状态 |\n| --- | --- |\n" + body
    hit = _install_checklist(source, model=model, section=section)
    assert not assess_evidence(query, (hit,), confidence=0.25).supported


def test_install_checklist_ignores_an_unstructured_table_example() -> None:
    hit = _install_checklist("| 设备 | 随便写的说明 |\n| 基站 | 保持通风，通道无遮挡 |")
    assert not assess_evidence("安装基站前要检查什么？", (hit,), confidence=0.25).supported
