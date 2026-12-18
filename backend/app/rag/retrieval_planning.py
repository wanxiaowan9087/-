from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from enum import StrEnum

from .lexical import tokenize
from .models import SearchHit

_COLLECTION_MARKERS = (
    "全部",
    "所有",
    "完整",
    "全系",
    "产品目录",
    "产品清单",
    "型号列表",
    "有哪些产品",
    "有多少款",
    "一共几款",
)

_MODEL_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("S8-ECHO", ("s8-echo", "s8 echo", "s8 回声")),
    ("X9-COMB", ("x9-comb", "x9 comb", "x9 梳影")),
    ("M6-SPOT", ("m6-spot", "m6 spot", "m6 方糖")),
    ("X9-EDGE", ("x9-edge", "x9 edge", "曜石 edge", "曜石edge", "曜石边角版")),
    ("S8-LUNA", ("s8-luna", "s8 luna", "皓月")),
    ("S8-AIR", ("s8-air", "s8 air", "轻羽")),
    ("X9-OBSIDIAN", ("x9-obsidian", "x9 obsidian", "曜石")),
    ("M6-TERRA", ("m6-terra", "m6 terra", "霞陶")),
    ("M6-MINI", ("m6-mini", "m6 mini", "小径")),
)


class RetrievalCategory(StrEnum):
    UNKNOWN = "unknown"
    PRODUCT = "product"
    SELECTION = "selection"
    TROUBLESHOOTING = "troubleshooting"
    SAFETY = "safety"
    MAINTENANCE = "maintenance"
    TECHNICAL = "technical"
    FAQ = "faq"


_QUERY_ROUTES: tuple[tuple[tuple[str, ...], frozenset[RetrievalCategory]], ...] = (
    (
        (
            "故障",
            "报错",
            "错误码",
            "漏水",
            "不出水",
            "不转",
            "异响",
            "无法回充",
            "找不到充电座",
            "开不了机",
            "没反应",
        ),
        frozenset(
            {
                RetrievalCategory.TROUBLESHOOTING,
                RetrievalCategory.SAFETY,
                RetrievalCategory.MAINTENANCE,
                RetrievalCategory.FAQ,
            }
        ),
    ),
    (
        ("保养", "维护", "清理", "清洗", "日常", "滤网", "主刷", "边刷", "拖布", "耗材"),
        frozenset(
            {
                RetrievalCategory.MAINTENANCE,
                RetrievalCategory.SAFETY,
                RetrievalCategory.FAQ,
            }
        ),
    ),
    (
        ("安全", "冒烟", "焦味", "异味", "发热", "鼓包", "停用", "禁止", "儿童", "宠物"),
        frozenset(
            {
                RetrievalCategory.SAFETY,
                RetrievalCategory.TROUBLESHOOTING,
                RetrievalCategory.FAQ,
            }
        ),
    ),
    (
        ("选购", "推荐", "买哪", "怎么选", "适合", "面积", "地毯", "预算", "品牌", "对比"),
        frozenset(
            {
                RetrievalCategory.PRODUCT,
                RetrievalCategory.SELECTION,
                RetrievalCategory.FAQ,
            }
        ),
    ),
    (
        ("原理", "怎么知道", "在哪儿", "定位", "什么是", "术语", "lds", "slam", "tof", "为什么"),
        frozenset({RetrievalCategory.TECHNICAL, RetrievalCategory.FAQ}),
    ),
)

FEATURE_CONFIRMATION_PATTERN = (
    r"(?:已确认|确认了|明确列出).{0,30}(?:功能|能力)|"
    r"(?:功能|能力).{0,10}(?:已确认|确认过|明确列出)"
)

_QUERY_SECTION_MARKERS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("适合", "场景", "家庭", "定位", "擅长", "面积", "地毯", "宠物"),
        ("型号定位", "配置原则", "推荐决策"),
    ),
    (("功能", "特点", "配置", "具备", "能力"), ("组件与功能", "型号定位", "功能")),
    (
        ("电池", "充电", "电量", "续航", "长期不用", "充电异常", "回充", "耗电"),
        ("电池与充电", "电池、基站", "充电"),
    ),
    (
        ("保养", "维护", "清理", "清洗", "日常", "耗材"),
        ("维护建议", "通用维护节奏", "常见问题", "保养"),
    ),
    (
        ("安全", "风险", "注意", "发热", "漏水", "停用", "禁止"),
        ("安全使用", "安全", "必须立即停用", "常见问题"),
    ),
    (
        (
            "故障", "报错", "异常", "无法", "怎么办", "怎么处理", "缠绕", "渗水", "湿哒哒",
            "没反应", "失灵", "漏扫", "不转", "异响", "充不上",
        ),
        ("常见问题", "故障", "排除"),
    ),
    (
        ("首次", "第一次", "建图", "设置", "安装", "初始化"),
        ("首次", "推荐使用方式", "设置", "安装前检查", "建图流程", "安装与建图"),
    ),
    (
        ("排查", "停用", "停止", "工单", "诊断"),
        ("通用决策路径", "标准排查表", "关闭工单条件", "必须立即停用"),
    ),
)


_GUIDE_TOPICS = (
    (r"术语|什么意思|含义|缩写|定义", ("术语",)),
    (r"原理|怎么知道|如何识别|怎么定位", ("工作原理", "技术解析")),
    (r"牌子|品牌", ("品牌",)),
    (r"更换|换新|滤芯|耗材", ("耗材", "更换")),
    (r"首次|新机|第一次|建图|画地图", ("安装", "建图")),
    (r"排查|排故|故障|无法|不工作|不转", ("故障", "诊断")),
    (r"长期不用|好久不用|保养|维护|缠绕|头发", ("维护", "保养")),
    (r"发烫|焦味|冒烟|异味|安全|过热", ("安全",)),
    (r"怎么选|选购|选择|买哪|购买|挑选", ("选购", "对照表")),
)


def guide_topics(query: str) -> tuple[str, ...]:
    return tuple(
        term for pattern, topics in _GUIDE_TOPICS if re.search(pattern, query) for term in topics
    )


def manual_search_hint(query: str) -> str | None:
    """A short lexical-only query to recover sections buried under shared terminology."""
    models = _requested_models(query)
    if len(models) != 1 or is_collection_query(query):
        return None
    sections = [
        group[0] for markers, group in _QUERY_SECTION_MARKERS
        if any(marker in query for marker in markers)
    ]
    if not sections:
        return None
    return " ".join((models[0], *sections[:3]))


def _query_categories(query: str) -> frozenset[RetrievalCategory]:
    compact = re.sub(r"\s+", "", query).casefold()
    categories: set[RetrievalCategory] = set()
    for markers, routed in _QUERY_ROUTES:
        if any(marker in compact for marker in markers):
            categories.update(routed)
    if any(
        marker in compact
        for marker in (
            "s8",
            "x9",
            "m6",
            "皓月",
            "轻羽",
            "曜石",
            "霞陶",
            "小径",
            "型号",
            "产品",
        )
    ):
        categories.add(RetrievalCategory.PRODUCT)
    return frozenset(categories)


def _document_category(hit: SearchHit) -> RetrievalCategory:
    identity = " ".join(
        (
            hit.chunk.title,
            hit.chunk.source,
            str(hit.chunk.metadata.get("heading", "")),
            str(hit.chunk.metadata.get("document_category", "")),
        )
    ).casefold()
    if "100问" in identity:
        return RetrievalCategory.FAQ
    if any(marker in identity for marker in ("故障", "排除", "决策树")):
        return RetrievalCategory.TROUBLESHOOTING
    if "安全" in identity:
        return RetrievalCategory.SAFETY
    if any(marker in identity for marker in ("维护", "保养", "耗材", "更换指南")):
        return RetrievalCategory.MAINTENANCE
    if any(marker in identity for marker in ("工作原理", "技术解析", "核心术语")):
        return RetrievalCategory.TECHNICAL
    if any(
        marker in identity
        for marker in (
            "选购",
            "主流品牌",
            "家庭场景",
            "功能与组件",
        )
    ):
        return RetrievalCategory.SELECTION
    model = str(hit.chunk.metadata.get("model", "")).strip().casefold()
    if model and model not in {"通用", "通用型号", "unknown", "all"}:
        return RetrievalCategory.PRODUCT
    if any(
        marker in identity
        for marker in (
            "s8-luna",
            "s8-air",
            "x9-obsidian",
            "x9-edge",
            "m6-terra",
            "m6-mini",
            "皓月",
            "轻羽",
            "曜石",
            "霞陶",
            "小径",
            "型号目录",
        )
    ):
        return RetrievalCategory.PRODUCT
    return RetrievalCategory.UNKNOWN


def route_candidates(query: str, hits: Sequence[SearchHit]) -> tuple[SearchHit, ...]:
    """Soft-route domain evidence without deleting recall candidates."""

    categories = _query_categories(query)
    compact = re.sub(r"\s+", "", query).casefold()
    requested_models = _requested_models(query)
    matching_section_groups = [
        sections
        for markers, sections in _QUERY_SECTION_MARKERS
        if any(marker in compact for marker in markers)
    ]
    preferred_sections = tuple(
        section for sections in matching_section_groups for section in sections
    )
    if not categories and not requested_models and not matching_section_groups:
        return tuple(hits)
    routed: list[SearchHit] = []
    for hit in hits:
        category = _document_category(hit)
        identity = " ".join(
            (
                str(hit.chunk.metadata.get("heading", "")),
                hit.chunk.location.section or "",
            )
        ).casefold()
        model = _hit_model(hit)
        section_match = bool(
            preferred_sections
            and any(section.casefold() in identity for section in preferred_sections)
        )
        model_match = bool(requested_models and model in requested_models)
        boost = 0.08 if category in categories else 0.0
        if section_match:
            boost += 0.25
        adjusted_score = min(1.0, hit.fused_score + boost)
        if model_match and section_match:
            # This is a coverage guarantee, not a relevance claim: a clearly
            # named model's intent section must survive the bounded cutoff.
            adjusted_score = max(adjusted_score, 0.90)
        routed.append(
            replace(hit, fused_score=adjusted_score)
        )
    routed.sort(key=lambda item: (-item.fused_score, item.chunk.chunk_id))
    return tuple(routed)


def cohere_reranked_hits(query: str, hits: Sequence[SearchHit]) -> tuple[SearchHit, ...]:
    """Apply a deterministic, post-provider tie-break for intent and section cohesion.

    The cloud reranker remains the primary signal. This local correction keeps
    a requested model/section together without another model call or a larger
    retrieval budget.
    """

    if len(hits) < 2:
        return tuple(hits)
    compact = re.sub(r"\s+", "", query).casefold()
    requested_model = None if is_collection_query(query) else _requested_model(query)
    matching_section_groups = [
        sections
        for markers, sections in _QUERY_SECTION_MARKERS
        if any(marker in compact for marker in markers)
    ]
    preferred_sections = tuple(
        section for sections in matching_section_groups for section in sections
    )
    primary_sections = matching_section_groups[0] if matching_section_groups else ()
    query_terms = set(tokenize(query))

    def score(item: tuple[int, SearchHit]) -> tuple[float, int]:
        index, hit = item
        identity = " ".join(
            (
                hit.chunk.title,
                str(hit.chunk.metadata.get("model", "")),
                str(hit.chunk.metadata.get("heading", "")),
                hit.chunk.location.section or "",
            )
        ).casefold()
        evidence_terms = set(tokenize(identity + " " + hit.chunk.content))
        coverage = (
            len(query_terms & evidence_terms) / len(query_terms) if query_terms else 0.0
        )
        heading = str(hit.chunk.metadata.get("heading", ""))
        section_match = bool(
            preferred_sections
            and any(marker.casefold() in heading.casefold() for marker in preferred_sections)
        )
        primary_section_match = bool(
            primary_sections
            and any(marker.casefold() in heading.casefold() for marker in primary_sections)
        )
        model_match = requested_model is not None and _hit_model(hit) == requested_model
        other_model = requested_model is not None and _hit_model(hit) not in {
            None,
            requested_model,
        }
        adjusted = (
            0.78 * hit.score
            + 0.12 * coverage
            + (0.16 if primary_section_match else (0.04 if section_match else 0.0))
            + (0.12 if model_match else 0.0)
            - (0.12 if other_model else 0.0)
        )
        return adjusted, -index

    return tuple(hit for _, hit in sorted(enumerate(hits), key=score, reverse=True))


def is_collection_query(query: str) -> bool:
    compact = re.sub(r"\s+", "", query).casefold()
    return any(marker in compact for marker in _COLLECTION_MARKERS)


def select_context_hits(
    query: str,
    hits: Sequence[SearchHit],
    *,
    ordinary_limit: int = 4,
    collection_limit: int = 8,
    section_groups: Sequence[tuple[str, ...]] = (),
) -> tuple[SearchHit, ...]:
    """Apply a bounded evidence budget without truncating collection results.

    Product catalog entries share one document ID, so ``product_id`` is the
    evidence group when present. Other sources are capped per document to stop
    one long generic file from filling the whole model context.
    """

    collection = is_collection_query(query)
    limit = collection_limit if collection else ordinary_limit
    requested_models = () if collection else _requested_models(query)
    requested_model = requested_models[0] if len(requested_models) == 1 else None
    candidates = tuple(hits)
    if requested_models:
        matching = tuple(hit for hit in candidates if _hit_model(hit) in requested_models)
        if matching:
            generic = tuple(
                hit for hit in candidates if _hit_model(hit) is None
            )
            # A comparison question may explicitly name several models. Keep
            # every named model in the candidate set; the previous singular
            # filter silently discarded all but the first one.
            candidates = (*matching, *generic)
    if not collection:
        candidates = tuple(
            sorted(
                candidates,
                key=lambda hit: -_context_relevance(query, hit),
            )
        )
    per_group_limit = limit if collection else (3 if requested_model else 2)
    selected: list[SearchHit] = []
    counts: Counter[str] = Counter()

    # A comparison must carry at least one evidence slot for every explicitly
    # named model. Otherwise several strong chunks for the first model can
    # consume the bounded context before the second model is represented.
    if len(requested_models) > 1:
        for model in requested_models:
            if len(selected) >= limit:
                break
            matching_model = tuple(hit for hit in candidates if _hit_model(hit) == model)
            # Directory rows often carry the same SKU as the actual manual.
            # Give each product one primary source before adding catalog cross-links.
            representative = next(
                (hit for hit in matching_model
                 if "使用说明" in str(hit.chunk.metadata.get("heading", ""))
                 and "目录" not in str(hit.chunk.metadata.get("heading", ""))),
                matching_model[0] if matching_model else None,
            )
            if representative is None:
                continue
            selected.append(representative)
            product_id = str(representative.chunk.metadata.get("product_id", "")).strip()
            counts[product_id or representative.chunk.document_id] += 1

    # For compound questions reserve evidence from different sections of the
    # same model before relevance-only filling. Never exceed the existing cap.
    if requested_model and section_groups:
        for sections in section_groups:
            if len(selected) >= limit:
                break
            for hit in candidates:
                if _hit_model(hit) != requested_model:
                    continue
                heading = str(hit.chunk.metadata.get("heading") or hit.chunk.location.section or "")
                if not any(section in heading for section in sections):
                    continue
                group = (
                    str(hit.chunk.metadata.get("product_id", "")).strip() or hit.chunk.document_id
                )
                if hit not in selected and counts[group] < per_group_limit:
                    selected.append(hit)
                    counts[group] += 1
                break
    for hit in candidates:
        if len(selected) >= limit:
            break
        if hit in selected:
            continue
        product_id = str(hit.chunk.metadata.get("product_id", "")).strip()
        group = product_id or hit.chunk.document_id
        if counts[group] >= per_group_limit:
            continue
        selected.append(hit)
        counts[group] += 1
        if len(selected) >= limit:
            break
    # A high-scoring generic guide may otherwise evict the only matching
    # manual after retrieval. Keep the best model hit within the same limit.
    if requested_model and selected and not any(
        _hit_model(hit) == requested_model for hit in selected
    ):
        matching_hit = next(
            (hit for hit in candidates if _hit_model(hit) == requested_model), None
        )
        if matching_hit is not None:
            selected[-1] = matching_hit
    return tuple(selected)


def ensure_section_coverage(
    query: str, ranked: Sequence[SearchHit], candidates: Sequence[SearchHit], limit: int
) -> tuple[SearchHit, ...]:
    """Retain one matching manual section per need across both ranking cuts."""
    model = _requested_model(query)
    groups = [
        sections for markers, sections in _QUERY_SECTION_MARKERS
        if any(marker in query for marker in markers)
    ]
    if len(_requested_models(query)) != 1 or len(groups) < 2 or is_collection_query(query):
        return tuple(ranked)
    pool = (*ranked, *candidates)
    reserved: list[SearchHit] = []
    for sections in groups:
        match = next((
            hit for section in sections for hit in pool
            if _hit_model(hit) == model and section in str(hit.chunk.metadata.get("heading", ""))
        ), None)
        if match and match not in reserved:
            reserved.append(match)
    # Preserve provider order for already represented sections. Replace only
    # trailing duplicates, so coverage repair cannot inflate the top score.
    keep = {hit.chunk.chunk_id for hit in reserved}
    output = list(ranked[:limit])
    for hit in reserved:
        if any(existing.chunk.chunk_id == hit.chunk.chunk_id for existing in output):
            continue
        if len(output) == limit:
            slot = next(
                (i for i in reversed(range(limit)) if output[i].chunk.chunk_id not in keep), None
            )
            if slot is None:
                break
            output.pop(slot)
        output.append(hit)
    return tuple(output)


def ensure_explicit_model_coverage(
    query: str,
    reranked_hits: Sequence[SearchHit],
    candidate_hits: Sequence[SearchHit],
    *,
    limit: int | None = None,
) -> tuple[SearchHit, ...]:
    """Restore one candidate for each explicitly named model after truncation.

    When a downstream merge has its own result budget, ``limit`` keeps the
    coverage repair bounded by evicting the lowest-relevance duplicate model
    before evicting the only representative of an explicitly named model.
    """

    requested_models = _requested_models(query)
    if not requested_models:
        return tuple(reranked_hits[:limit] if limit is not None else reranked_hits)
    output = list(reranked_hits[:limit] if limit is not None else reranked_hits)
    present = {_hit_model(hit) for hit in output}
    for model in requested_models:
        if model in present:
            continue
        representative = next(
            (
                hit
                for hit in sorted(
                    candidate_hits,
                    key=lambda item: -_context_relevance(query, item),
                )
                if _hit_model(hit) == model
            ),
            None,
        )
        if representative is not None:
            if limit is not None and len(output) >= limit:
                requested_counts = Counter(_hit_model(hit) for hit in output)
                removable = [
                    (index, hit)
                    for index, hit in enumerate(output)
                    if _hit_model(hit) not in requested_models
                    or requested_counts[_hit_model(hit)] > 1
                ]
                if removable:
                    remove_index, _ = min(
                        removable,
                        key=lambda item: _context_relevance(query, item[1]),
                    )
                    output.pop(remove_index)
            output.append(representative)
            present.add(model)
    return tuple(output)


def _requested_model(query: str) -> str | None:
    models = _requested_models(query)
    return models[0] if models else None


# Consume the longest alias at each position, not across the whole question.
# In “曜石 Edge 和曜石”, the second “曜石” is a separate, valid model.
_ALIAS_TO_MODEL = {
    re.sub(r"[\s_-]+", "", alias).casefold(): model
    for model, aliases in _MODEL_ALIASES
    for alias in aliases
}
_MODEL_PATTERN = re.compile(
    "|".join(re.escape(key) for key in sorted(_ALIAS_TO_MODEL, key=len, reverse=True))
)


def exact_model(label: str) -> str | None:
    """Resolve one complete catalog alias without matching part of a different SKU."""
    return _ALIAS_TO_MODEL.get(re.sub(r"[\s_-]+", "", label).casefold())


def _requested_models(query: str) -> tuple[str, ...]:
    compact = re.sub(r"[\s_-]+", "", query).casefold()
    aliases = sorted(_MODEL_PATTERN.findall(compact), key=len, reverse=True)
    return tuple(dict.fromkeys(_ALIAS_TO_MODEL[alias] for alias in aliases))


def _hit_model(hit: SearchHit) -> str | None:
    declared = str(hit.chunk.metadata.get("model", "")).strip().upper()
    if declared and declared not in {"通用", "通用型号", "UNKNOWN", "ALL"}:
        return declared
    identity = " ".join(
        (
            hit.chunk.title,
            str(hit.chunk.metadata.get("heading", "")),
            hit.chunk.location.section or "",
        )
    ).casefold()
    models = _requested_models(identity)
    return models[0] if len(models) == 1 else None


def _context_relevance(query: str, hit: SearchHit) -> float:
    query_terms = set(tokenize(query))
    if not query_terms:
        return hit.score
    heading = " ".join(
        (
            hit.chunk.title,
            str(hit.chunk.metadata.get("heading", "")),
            hit.chunk.location.section or "",
        )
    )
    heading_terms = set(tokenize(heading))
    evidence_terms = heading_terms | set(tokenize(hit.chunk.content))
    evidence_coverage = len(query_terms & evidence_terms) / len(query_terms)
    heading_coverage = len(query_terms & heading_terms) / len(query_terms)
    compact = re.sub(r"\s+", "", query).casefold()
    matching_section_groups = [
        sections
        for markers, sections in _QUERY_SECTION_MARKERS
        if any(marker in compact for marker in markers)
    ]
    preferred_sections = tuple(
        section for sections in matching_section_groups for section in sections
    )
    primary_sections = matching_section_groups[0] if matching_section_groups else ()
    section_match = bool(
        preferred_sections
        and any(marker.casefold() in heading.casefold() for marker in preferred_sections)
    )
    primary_section_match = bool(
        primary_sections
        and any(marker.casefold() in heading.casefold() for marker in primary_sections)
    )
    return (
        0.62 * hit.score
        + 0.18 * evidence_coverage
        + 0.08 * heading_coverage
        # A matching manual section must beat a high-scoring generic model
        # chunk; otherwise the bounded context can discard the only usable
        # evidence before citation selection sees it.
        + (0.75 if primary_section_match else (0.10 if section_match else 0.0))
    )
