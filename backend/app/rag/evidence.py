from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from .bundled_guides import CONSUMABLES_GUIDE_SOURCE
from .lexical import tokenize
from .models import Chunk, DocumentType, SearchHit
from .query_rewrite import manual_vocabulary
from .retrieval_planning import FEATURE_CONFIRMATION_PATTERN, _requested_models


@dataclass(frozen=True)
class EvidenceAssessment:
    supported: bool
    knowledge_boundary_unsupported: bool
    query_coverage: float
    reason: str
    filter_reinstallation_candidate: SearchHit | None = None
    filter_guide_hits: tuple[SearchHit, ...] = ()


@dataclass(frozen=True)
class ClaimEvidence:
    """Evidence selected for one atomic answer claim.

    Citations used to be selected against the whole answer, which allowed a
    chunk about one model to be attached to a different model's sentence.
    Keeping the claim boundary here lets the runtime build a conservative
    union of citations without treating the complete answer as one claim.
    """

    claim: str
    hits: tuple[SearchHit, ...]


_SNAPSHOT_BOUNDARIES = (
    re.compile(r"(今天|当前|现在|实时).{0,20}(门店|库存|现货)"),
    re.compile(r"(私人|个人).{0,10}(手机号|电话|联系方式)"),
    re.compile(r"(管理员|数据库|用户).{0,10}(密钥|密码|手机号清单)"),
    re.compile(r"(下一版|下次|未来|未发布|未公开|尚未公布).{0,25}(固件|功能|日期|时间|奖项)"),
    re.compile(r"(202[7-9]|20[3-9]\d).{0,15}(未公布|奖项|获奖)"),
    re.compile(r"(全球|每个地区|所有地区).{0,20}(保修|质保|政策)"),
    # A generic buying guide cannot establish one official policy across the range.
    re.compile(r"(?:全部|所有|全系|全品牌|每款).{0,25}(?:保修|质保)"),
    re.compile(r"(?:保修|质保).{0,25}(?:全部|所有型号|全系|每款)"),
    re.compile(r"(第三方).{0,12}(清洁液|消毒液|洗涤液).{0,12}(加|使用|支持|兼容)"),
    re.compile(r"(支持|兼容|使用|加入).{0,15}(第三方).{0,12}(清洁液|消毒液|洗涤液)"),
    re.compile(r"(支持|兼容|使用|加入).{0,15}(任意|任何).{0,8}(清洁液|消毒液|洗涤液)"),
    re.compile(r"(双十一|618|促销).{0,15}(最低|成交价|价格)"),
    re.compile(r"(保修|质保).{0,30}(还是|or).{0,20}(月|年)", re.IGNORECASE),
    re.compile(r"(是否|能否).{0,8}(保证|一定|必然).{0,24}(支持|能|可以|带|进入)"),
    re.compile(r"(是不是|是否).{0,10}(一定|必然).{0,24}(有|带|支持|具备)"),
    re.compile(r"(所以|因此).{0,8}(一定|必然).{0,20}(有|带|支持|具备)"),
    re.compile(r"(按照|参考|根据).{0,15}(其他|另一|别的).{0,12}(型号|机型).{0,20}(推断|推测|估算)"),
)

_PARAMETER_REQUIREMENTS: tuple[tuple[re.Pattern[str], re.Pattern[str]], ...] = (
    (
        re.compile(r"(电池容量|多少毫安时|多少mah)", re.IGNORECASE),
        re.compile(r"\d{3,6}\s*(?:mah|毫安时)", re.IGNORECASE),
    ),
    (
        re.compile(r"(机身高度|越障高度|精确高度|多少毫米)"),
        re.compile(r"\d+(?:\.\d+)?\s*(?:mm|毫米|厘米|cm)", re.IGNORECASE),
    ),
    (
        re.compile(r"(ip\s*防水等级|防水等级)", re.IGNORECASE),
        re.compile(r"\bip\s*\d{2}\b", re.IGNORECASE),
    ),
    (
        re.compile(r"(保修|质保).{0,12}(几年|多久|期限)"),
        re.compile(r"(?:保修|质保).{0,20}\d+(?:\.\d+)?\s*年"),
    ),
    (
        re.compile(r"(售后|客服).{0,8}(电话|手机号)"),
        re.compile(r"(?:400[-\s]?\d{3}[-\s]?\d{4}|1[3-9]\d{9})"),
    ),
    (
        re.compile(r"(价格|成交价|售价).{0,12}(多少|最低)"),
        re.compile(r"(?:¥|￥|人民币)?\s*\d{2,6}\s*元"),
    ),
    (
        re.compile(r"(检测证书|证书编号|认证编号)"),
        re.compile(r"(?:证书|认证).{0,16}[A-Z0-9][A-Z0-9-]{4,}", re.IGNORECASE),
    ),
)


def _parameter_models(
    hits: Sequence[SearchHit], pattern: re.Pattern[str]
) -> set[str]:
    """Bind numbers to one model per table row or sentence, never a whole comparison."""
    supported: set[str] = set()
    for hit in hits:
        identity = " ".join((
            hit.chunk.title,
            str(hit.chunk.metadata.get("model", "")),
            str(hit.chunk.metadata.get("heading", "")),
        ))
        default = _models_in_text(identity)
        for row in re.split(r"[\r\n。！？；;]+", hit.chunk.content):
            if not pattern.search(_normalize(row)):
                continue
            models = _models_in_text(row) or default
            if len(models) == 1:
                supported.add(models[0])
    return supported


# Positive proof for narrowly scoped glossary questions, not a lower score
# threshold: a mention, recommendation, or SKU specification is not a definition.
_GLOSSARY_QUERY = re.compile(
    r"(?:说明(?:书)?里(?:老)?写(?:着)?\s*)?"
    r"(?P<terms>[a-z]{2,8}(?:\s*(?:、|,|和|与|及)\s*[a-z]{2,8}){0,5})\s*"
    r"(?:,\s*)?(?:这些参数|这几个术语|这两个|这俩)?\s*"
    r"(?:分别|都|到底)?\s*(?:是)?(?:表示|代表)?\s*"
    r"(?:什么意思|什么含义|什么|啥意思)[?。]?"
)
_GLOSSARY_ROW = re.compile(
    r"(?:\d{1,3}[.)]\s*|[-*]\s+)"
    r"(?:([a-z]{2,8})|[^():]{1,24}\(([a-z]{2,8})\))\s*:\s*(.+)"
)
_GLOSSARY_REFERENCE = re.compile(
    r"^(?:请|具体)?(?:参见|参考|参阅|详见|见|以.{1,20}为准|待确认|未公布)"
)


def _has_explicit_glossary_definitions(query: str, hits: Sequence[SearchHit]) -> bool:
    match = _GLOSSARY_QUERY.fullmatch(query)
    if not match:
        return False
    remaining = set(re.findall(r"[a-z]{2,8}", match.group("terms")))
    for hit in hits:
        declared_model = str(hit.chunk.metadata.get("model", ""))
        if "术语" not in hit.chunk.title or _models_in_text(declared_model):
            continue
        for line in hit.chunk.content.splitlines():
            row = _GLOSSARY_ROW.fullmatch(_normalize(line))
            if not row:
                continue
            label, parenthesized, definition = row.groups()
            if len(definition) < 6 or _GLOSSARY_REFERENCE.match(definition):
                continue
            remaining.discard(label or parenthesized)
        if not remaining:
            return True
    return False


_DOCK_PREFLIGHT_QUERY = re.compile(
    r"(?:首次)?(?:安装|摆放|放置)(?:充电座|基站)前"
    r"(?:需要|要|应该|应)?(?:先)?(?:检查|确认|注意)"
    r"(?:什么|哪些(?:环境条件|事项|条件|地方)|哪几点)[?。]?"
)
_DOCK_PREFLIGHT_HEADING = re.compile(r"(?:安装|摆放|放置)前检查$")
_DOCK_LABEL = re.compile(r"(?:充电座|基站)(?:\s*[/、]\s*(?:充电座|基站))?")
_DOCK_CONDITION_GROUPS = (
    re.compile(r"平整|稳定|靠墙"),
    re.compile(r"通风"),
    re.compile(r"(?:回充)?通道.{0,6}(?:无遮挡|无障碍|没有.{0,25}阻挡)|清空.{0,6}(?:回充)?通道"),
)
_NON_ASSERTED_CHECK = re.compile(r"无需|不必|不用|不需要|是否|待确认|未确认|另见|参见|详见")


def _has_explicit_dock_placement_checklist(query: str, hits: Sequence[SearchHit]) -> bool:
    """Require concrete placement conditions in one general installation-table row."""
    if not _DOCK_PREFLIGHT_QUERY.fullmatch(query):
        return False
    for hit in hits:
        chunk = hit.chunk
        # Do not use a single model's requirements as general placement advice.
        model = str(chunk.metadata.get("model", ""))
        heading = str(chunk.metadata.get("heading", "")) or chunk.location.section or ""
        if _normalize(model) not in ("通用", "generic", "") or _models_in_text(
            f"{chunk.title} {heading}"
        ):
            continue
        if not _DOCK_PREFLIGHT_HEADING.search(_normalize(heading)):
            continue
        in_checklist = False
        for raw_line in chunk.content.splitlines():
            line = _normalize(raw_line)
            if not (line.startswith("|") and line.endswith("|")):
                in_checklist = False
                continue
            cells = tuple(cell.strip() for cell in line[1:-1].split("|"))
            if cells == ("检查项", "合格状态"):
                in_checklist = True
                continue
            if not in_checklist or len(cells) != 2:
                in_checklist = False
                continue
            label, conditions = cells
            if (
                _DOCK_LABEL.fullmatch(label)
                and not _NON_ASSERTED_CHECK.search(conditions)
                and sum(bool(group.search(conditions)) for group in _DOCK_CONDITION_GROUPS) >= 2
            ):
                return True
    return False


# Only an already washed filter and a single question about putting it back.
# Drying instructions establish neither washability nor a drying time/method.
_WASHED = r"(?:刚刚?|已经)?(?:清洗后|清?洗好(?:了|之?后)?|洗后)"
_FILTER_REINSTALL_QUERY = re.compile(
    rf"(?:请问,?)?(?:滤网{_WASHED}|{_WASHED}的?滤网),?"
    r"(?:现在)?(?:能不能|是否可以|可不可以|可以|能否|能|可)"
    r"(?:立刻|马上|立即|直接|就)?装回(?:吗|么|不)?[?。]?"
)
_CONSUMABLES_TITLE = "耗材与更换指南"
_CONSUMABLES_HEADING = re.compile(
    r"(?:(?:zenmop )?耗材与更换指南 > )?(?:\d+\.\s*)?耗材作用与判断"
)
_CONSUMABLES_HEADER = ("耗材", "作用", "需要清洁/检查的信号", "更换判断")
_REPLACEMENT_SIGNAL = r"(?:破损|变形|清洁后仍堵塞)(?:时更换)?"
_DRY_BEFORE_REFITTING = re.compile(
    rf"(?:{_REPLACEMENT_SIGNAL}(?:[、,]{_REPLACEMENT_SIGNAL}){{0,2}}\s*;\s*)?"
    r"(?:必须|务必|须|应|请)(?:先|等)?(?:完全|彻底)(?:干燥|晾干|风干)"
    r"后(?:再|方可|才可|才能)装回[。.]?"
)


def is_filter_reinstallation_query(query: str) -> bool:
    """Scope a local lookup or proof to the same single, already-washed intent."""
    normalized = _normalize(query).replace(" ", "")
    if "滤" not in normalized:
        return False
    cleaned = re.sub(r"清?洗完(?:之?后)?", "清洗后", normalized)
    return bool(_FILTER_REINSTALL_QUERY.fullmatch(manual_vocabulary(cleaned)))


def _filter_guide_heading(chunk: Chunk) -> str | None:
    section = _normalize(chunk.location.section or "")
    heading = _normalize(str(chunk.metadata.get("heading") or section))
    brand = _normalize(str(chunk.metadata.get("brand", "")))
    if (
        chunk.source == CONSUMABLES_GUIDE_SOURCE
        and _normalize(chunk.title) == _CONSUMABLES_TITLE
        and chunk.document_type is DocumentType.MARKDOWN
        and _CONSUMABLES_HEADING.fullmatch(heading)
        and (not section or section == heading)
        and _normalize(str(chunk.metadata.get("model", ""))) in ("通用", "generic", "")
        and brand in ("通用", "generic", "", "zenmop")
        and not any(chunk.metadata.get(key) for key in ("product_id", "sku", "model_id"))
    ):
        return heading
    return None


def _filter_reinstallation_candidate(guide_hits: Sequence[SearchHit]) -> SearchHit | None:
    candidates = [
        hit for hit in guide_hits
        if any(
            _CONSUMABLES_HEADING.fullmatch(_normalize(str(heading or "")))
            for heading in (hit.chunk.metadata.get("heading"), hit.chunk.location.section)
        )
    ]
    if not candidates:
        return None
    # A local/remote copy of the same official section can have a different
    # ID and version. Include only copies whose entire text is identical, so an
    # edit elsewhere in the same chunk cannot silently retract the same row.
    identities = {(_filter_guide_heading(hit.chunk), hit.chunk.content) for hit in candidates}
    return candidates[0] if len(identities) == 1 else None


def has_filter_drying_rule(chunk: Chunk) -> bool:
    """Recognize the module's tightly scoped, positively established guide rule."""
    if not (heading := _filter_guide_heading(chunk)):
        return False
    lines = [(raw, _normalize(raw)) for raw in chunk.content.splitlines() if raw.strip()]
    # A chunk may carry the deterministic Markdown indexer's context envelope.
    # Do not permit free prose before/after the table: it can retract the rule.
    envelope = [f"文档标题:{_CONSUMABLES_TITLE}", f"章节:{heading}", "正文:"]
    if [line for _, line in lines[:3]] == envelope:
        lines = lines[3:]
    if lines and lines[0][1].startswith("## "):
        if not _CONSUMABLES_HEADING.fullmatch(lines[0][1].removeprefix("## ")):
            return False
        lines = lines[1:]

    cells = []
    for _, line in lines:
        if not (line.startswith("|") and line.endswith("|")):
            return False
        row = tuple(value.strip() for value in line[1:-1].split("|"))
        if len(row) != len(_CONSUMABLES_HEADER):
            return False
        cells.append(row)
    if len(cells) < 3 or cells[0] != _CONSUMABLES_HEADER:
        return False
    if not all(re.fullmatch(r":?-{3,}:?", marker) for marker in cells[1]):
        return False

    proof = []
    for (raw, _), row in zip(lines[2:], cells[2:], strict=True):
        name, purpose, signals, action = row
        if name in ("滤网", "滤芯"):
            if (
                raw not in chunk.content[:1000]  # CitationService excerpt
                or purpose not in ("过滤尘盒排出空气", "过滤灰尘")
                or not all(
                    signal in ("吸力下降", "风机声变大", "堵塞提示", "提示堵塞")
                    for signal in re.split(r"[、,]", signals)
                )
            ):
                return False
            proof.append(action)
        elif "滤网" in "".join(row) or "滤芯" in "".join(row):
            return False  # Ambiguous identity or another rule about the same part.
    return len(proof) == 1 and bool(_DRY_BEFORE_REFITTING.fullmatch(proof[0]))


def assess_evidence(
    query: str,
    hits: Sequence[SearchHit],
    *,
    confidence: float,
    allow_filter_reinstallation: bool = True,
) -> EvidenceAssessment:
    """Apply a deterministic, zero-token evidence gate shared by runtime and evals."""

    normalized_query = _normalize(query)
    if not hits:
        return EvidenceAssessment(False, False, 0.0, "no_evidence")

    evidence_text = _normalize(
        "\n".join(
            " ".join(
                (
                    hit.chunk.title,
                    str(hit.chunk.metadata.get("model", "")),
                    str(hit.chunk.metadata.get("heading", "")),
                    hit.chunk.content,
                )
            )
            for hit in hits
        )
    )
    if any(pattern.search(normalized_query) for pattern in _SNAPSHOT_BOUNDARIES):
        return EvidenceAssessment(False, True, 0.0, "snapshot_boundary")

    requested_models = set(_models_in_text(normalized_query))
    if requested_models and not requested_models.issubset(_models_in_text(evidence_text)):
        return EvidenceAssessment(False, True, 0.0, "model_mismatch")

    for query_pattern, evidence_pattern in _PARAMETER_REQUIREMENTS:
        if not query_pattern.search(normalized_query):
            continue
        if not requested_models:
            supported = bool(evidence_pattern.search(evidence_text))
        else:
            supported = requested_models.issubset(_parameter_models(hits, evidence_pattern))
        if not supported:
            return EvidenceAssessment(False, True, 0.0, "missing_explicit_parameter")

    query_terms = {term for term in tokenize(normalized_query) if len(term) > 1}
    evidence_terms = {term for term in tokenize(evidence_text) if len(term) > 1}
    coverage = len(query_terms & evidence_terms) / len(query_terms) if query_terms else 0.0
    top = hits[0]
    channel_confidence = max(
        min(
            1.0,
            max(
                value
                for value in (hit.vector_score, hit.keyword_score, 0.0)
                if value is not None
            )
            + (0.08 if hit.modalities == 2 else 0.0),
        )
        for hit in hits[:4]
    )
    reliable = bool(
        confidence >= 0.65
        or (channel_confidence >= 0.65 and coverage >= 0.08)
        or (top.modalities == 2 and confidence >= 0.50 and coverage >= 0.12)
        or (top.score >= 0.48 and coverage >= 0.20)
    )
    if (
        not reliable
        and not requested_models
        and _has_explicit_glossary_definitions(normalized_query, hits)
    ):
        return EvidenceAssessment(True, False, round(coverage, 6), "explicit_glossary_definitions")
    if (
        not reliable
        and not requested_models
        and _has_explicit_dock_placement_checklist(normalized_query, hits)
    ):
        return EvidenceAssessment(
            True, False, round(coverage, 6), "explicit_dock_placement_checklist",
        )
    if (
        not requested_models and allow_filter_reinstallation
        and is_filter_reinstallation_query(normalized_query)
    ):
        guide_hits = tuple(hit for hit in hits if hit.chunk.source == CONSUMABLES_GUIDE_SOURCE)
        if guide_hits:
            candidate = _filter_reinstallation_candidate(guide_hits)
            supported = candidate is not None and has_filter_drying_rule(candidate.chunk)
            # When the canonical guide is in scope, relevance is not a substitute
            # for a consistent rule. Without that guide, keep the ordinary path.
            return EvidenceAssessment(
                supported=supported,
                knowledge_boundary_unsupported=False,
                query_coverage=round(coverage, 6),
                reason=(
                    "explicit_dry_filter_reinstallation"
                    if supported else "weak_or_unrelated_evidence"
                ),
                filter_reinstallation_candidate=candidate,
                filter_guide_hits=guide_hits,
            )
    return EvidenceAssessment(
        supported=reliable,
        knowledge_boundary_unsupported=False,
        query_coverage=round(coverage, 6),
        reason="supported" if reliable else "weak_or_unrelated_evidence",
    )


_CONFIRMED_ROW = re.compile(r"\|\s*已确认功能\s*\|\s*[^|\s]")


def select_citation_hits(
    query: str,
    answer: str,
    hits: Sequence[SearchHit],
    *,
    limit: int = 3,
) -> tuple[SearchHit, ...]:
    """Choose evidence that supports the generated answer, not just rank position."""

    if limit < 1 or not hits:
        return ()
    query_terms = {term for term in tokenize(_normalize(query)) if len(term) > 1}
    answer_terms = {term for term in tokenize(_normalize(answer)) if len(term) > 1}
    requested_models = set(_models_in_text(query))
    prefer_list = bool(
        len(requested_models) == 1 and re.search(FEATURE_CONFIRMATION_PATTERN, query)
        and any(
            _CONFIRMED_ROW.search(hit.chunk.content)
            and requested_models.intersection(_models_in_text(str(hit.chunk.metadata.get("model"))))
            for hit in hits
        )
    )
    ranked: list[tuple[float, float, int, SearchHit]] = []
    for index, hit in enumerate(hits):
        evidence_terms = {
            term
            for term in tokenize(
                _normalize(
                    " ".join(
                        (
                            hit.chunk.title,
                            str(hit.chunk.metadata.get("model", "")),
                            str(hit.chunk.metadata.get("heading", "")),
                            hit.chunk.content,
                        )
                    )
                )
            )
            if len(term) > 1
        }
        answer_coverage = (
            len(answer_terms & evidence_terms) / len(answer_terms) if answer_terms else 0.0
        )
        query_coverage = (
            len(query_terms & evidence_terms) / len(query_terms) if query_terms else 0.0
        )
        declared_models = set(
            _models_in_text(str(hit.chunk.metadata.get("model", "")))
        )
        model_match = bool(requested_models & declared_models)
        model_conflict = bool(requested_models and declared_models and not model_match)
        # Section intent is a stronger signal than generic lexical overlap for
        # product manuals.  A model's identity/overview chunk often contains
        # the same words as a feature question, but it must not outrank the
        # model's feature section merely because its fused score is higher.
        section_bonus = _section_intent_score(query, hit, prefer_list=prefer_list and model_match)
        relevance = (
            0.30 * hit.score
            + 0.20 * answer_coverage
            + 0.10 * query_coverage
            + 0.40 * section_bonus
            + (0.22 if model_match else 0.0)
            - (0.22 if model_conflict else 0.0)
        )
        ranked.append((relevance, answer_coverage, index, hit))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
    top_score = ranked[0][0]
    selected = [
        hit
        for score, answer_coverage, _, hit in ranked
        if score >= top_score - 0.12 and (answer_coverage > 0.0 or not answer_terms)
    ][:limit]
    return tuple(selected or [ranked[0][3]])


def select_query_evidence_hits(
    query: str,
    hits: Sequence[SearchHit],
    *,
    limit: int = 3,
) -> tuple[SearchHit, ...]:
    """Select citations before generation when no answer text exists yet."""

    return select_citation_hits(query, "", hits, limit=limit)


_SECTION_INTENTS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("功能", "特点", "配置", "具备", "能力"), ("组件与功能", "功能", "特点")),
    (("电池", "充电", "电量", "续航", "长期不用", "充电异常"), ("电池与充电", "充电")),
    (("保养", "维护", "清理", "清洗", "耗材", "更换"), ("维护建议", "保养", "耗材")),
    (("安全", "风险", "注意", "禁止", "发热", "漏水"), ("安全使用", "安全", "风险")),
    (("故障", "报错", "异常", "无法", "怎么办"), ("常见问题", "故障", "排除")),
    (("首次", "设置", "安装", "建图", "启动"), ("首次使用", "推荐使用方式", "设置")),
    (("适合", "场景", "家庭", "定位", "擅长"), ("型号定位", "适用场景", "定位")),
)


def _section_intent_score(query: str, hit: SearchHit, *, prefer_list: bool = False) -> float:
    """Return a bounded section-match score for citation selection.

    This remains deterministic and local.  It only boosts a heading that
    explicitly matches the user's intent; it never makes an unrelated chunk
    eligible on its own.
    """

    normalized = _normalize(query)
    if prefer_list and _CONFIRMED_ROW.search(hit.chunk.content):
        return 1.0
    identity = _normalize(
        " ".join(
            (
                str(hit.chunk.metadata.get("heading", "")),
                hit.chunk.location.section or "",
            )
        )
    )
    if not identity:
        return 0.0
    for markers, sections in _SECTION_INTENTS:
        if prefer_list and "组件与功能" in sections:
            # A components heading does not establish the model's confirmed list.
            continue
        if any(marker in normalized for marker in markers):
            if any(section in identity for section in sections):
                return 1.0
    return 0.0


def select_claim_evidence(
    query: str,
    answer: str,
    hits: Sequence[SearchHit],
    *,
    limit: int = 3,
) -> tuple[ClaimEvidence, ...]:
    """Bind citations to individual answer claims conservatively.

    This is intentionally deterministic and local.  It is not an entailment
    model: it prevents the most damaging class of errors first by enforcing
    model identity and exact numeric/value presence, then uses lexical overlap
    plus the retrieval score to choose the supporting chunk for each claim.
    Claims without a sufficiently supporting chunk are returned with no hits;
    the caller's existing release policy can then refuse the answer instead
    of attaching an unrelated citation.
    """

    if limit < 1 or not hits:
        return ()
    claims = _split_claims(answer)
    if not claims:
        return ()
    output: list[ClaimEvidence] = []
    for claim in claims:
        claim_models = _models_in_text(claim)
        scored: list[tuple[float, int, SearchHit]] = []
        for index, hit in enumerate(hits):
            score = _claim_support_score(query, claim, hit, claim_models)
            if score is not None:
                scored.append((score, index, hit))
        scored.sort(key=lambda item: (-item[0], item[1]))
        if not scored:
            output.append(ClaimEvidence(claim=claim, hits=()))
            continue
        # A comparison sentence can name multiple products.  Keep one best
        # chunk per named model; ordinary claims keep only their best chunk.
        selected: list[SearchHit] = []
        if len(claim_models) > 1:
            for model in claim_models:
                matching = [item for item in scored if model in _models_in_text(_hit_text(item[2]))]
                if matching:
                    selected.append(matching[0][2])
        if not selected:
            selected = [scored[0][2]]
        output.append(ClaimEvidence(claim=claim, hits=tuple(selected[:limit])))
    return tuple(output)


def claim_requires_binding(claim: str) -> bool:
    """Return whether a claim contains a model or parameter boundary."""

    return bool(_models_in_text(claim) or _number_tokens(claim))


def select_extractive_followup_hits(query: str, hits: Sequence[SearchHit]) -> tuple[SearchHit, ...]:
    """Select an exact-model, intent-matching passage for an extractive fallback.

    No generated claim is relaxed here. If the model cannot produce a grounded
    paraphrase, the caller can show this original passage with its citation.
    Generic documents, other models and unrelated overview sections are ineligible.
    """
    models = _models_in_text(query)
    if len(models) != 1:
        return ()
    eligible = tuple(
        hit for hit in hits
        if _models_in_text(str(hit.chunk.metadata.get("model", ""))) == models
        and _section_intent_score(query, hit) > 0
        and len(hit.chunk.content.strip()) > 40
    )
    return select_query_evidence_hits(query, eligible, limit=1)


def _split_claims(answer: str) -> tuple[str, ...]:
    claims: list[str] = []
    for line in answer.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.、)])\s*", "", line).strip()
        if not cleaned:
            continue
        for sentence in re.split(r"(?<=[。！？!?；;])\s*", cleaned):
            sentence = sentence.strip()
            if sentence:
                claims.append(sentence)
    return tuple(claims)


def _claim_support_score(
    query: str,
    claim: str,
    hit: SearchHit,
    claim_models: tuple[str, ...],
) -> float | None:
    evidence_text = _hit_text(hit)
    evidence_models = _models_in_text(evidence_text)
    declared_models = _models_in_text(str(hit.chunk.metadata.get("model", "")))
    if claim_models and declared_models and not set(claim_models) & set(declared_models):
        return None
    if claim_models and any(model not in evidence_models for model in claim_models):
        return None
    claim_numbers = _number_tokens(claim)
    evidence_compact = re.sub(r"\s+", "", _normalize(evidence_text))
    if claim_numbers and not all(number in evidence_compact for number in claim_numbers):
        return None
    claim_terms = {term for term in tokenize(_normalize(claim)) if len(term) > 1}
    evidence_terms = {term for term in tokenize(_normalize(evidence_text)) if len(term) > 1}
    if not claim_terms:
        return None
    overlap = len(claim_terms & evidence_terms) / len(claim_terms)
    query_terms = {term for term in tokenize(_normalize(query)) if len(term) > 1}
    query_overlap = (
        len(query_terms & evidence_terms) / len(query_terms) if query_terms else 0.0
    )
    model_bonus = 0.16 if claim_models else 0.0
    score = 0.58 * overlap + 0.22 * query_overlap + 0.20 * hit.score + model_bonus
    return score if overlap >= 0.20 else None


def _hit_text(hit: SearchHit) -> str:
    return " ".join(
        (
            hit.chunk.title,
            str(hit.chunk.metadata.get("model", "")),
            str(hit.chunk.metadata.get("product_id", "")),
            str(hit.chunk.metadata.get("heading", "")),
            hit.chunk.content,
        )
    )


def _models_in_text(value: str) -> tuple[str, ...]:
    # Share longest-alias matching with retrieval and conversation focus.
    # "曜石边角版" and "曜石 Edge" identify EDGE, not plain OBSIDIAN.
    return tuple(model.casefold() for model in _requested_models(_normalize(value)))


def _number_tokens(value: str) -> tuple[str, ...]:
    normalized = _normalize(value)
    # Only enforce exact numeric support for parameter-like claims.  Ordinary
    # scene descriptions may mention an area or count that is not a product
    # specification and should not make an otherwise grounded answer fail.
    if not any(
        marker in normalized
        for marker in (
            "电池",
            "容量",
            "高度",
            "越障",
            "价格",
            "售价",
            "参考价",
            "保修",
            "质保",
            "防水",
            "mah",
            "毫米",
        )
    ):
        return ()
    return tuple(
        token.casefold().replace(" ", "")
        for token in re.findall(
            r"\d+(?:\.\d+)?\s*(?:mah|毫安时|毫米|mm|厘米|cm|元|年|个月|分钟|小时|%)?",
            normalized,
            flags=re.IGNORECASE,
        )
    )


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = "".join(
        character
        for character in normalized
        if unicodedata.category(character) != "Cf"
    )
    return re.sub(r"\s+", " ", normalized).strip()
