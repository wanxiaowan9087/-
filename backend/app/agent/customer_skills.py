"""Versioned customer support skills. No model calls or user text in system rules."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..rag.models import SearchHit
from ..rag.retrieval_planning import (
    FEATURE_CONFIRMATION_PATTERN,
    _requested_models,
    is_collection_query,
)
from .contracts import ModelDraft


@dataclass(frozen=True)
class SupportSkill:
    key: str
    topic: str
    trigger: str
    sections: tuple[str, ...]
    guidance: str


_SKILLS = (
    SupportSkill(
        "confirmed_features",
        "已确认功能",
        FEATURE_CONFIRMATION_PATTERN,
        ("型号定位", "已确认功能"),
        "核对所问型号的已确认功能清单。逐项说明能确认的功能，"
        "未列出的只说暂时无法确认，不要推断缺失或用其他型号代答。",
    ),
    SupportSkill(
        "fit",
        "场景适配",
        r"适合|合适|养[猫狗宠]|宠物|小户型|大户型|能用吗",
        ("型号定位", "适用场景", "推荐场景"),
        "结合已知的房间、地面或清洁需求说明适用条件。不要按性别推断能力、偏好或购买力。",
    ),
    SupportSkill(
        "choice",
        "选购比较",
        r"哪[款个台]|推荐|怎么选|对比|区别|比较|差别|更好",
        ("型号定位", "组件与功能", "推荐场景"),
        "按用户最重视的条件给出选择和取舍。不同机型的参数要分开，不要列出整个目录。",
    ),
    SupportSkill(
        "price",
        "预算与价格",
        r"预算|多少钱|价格|售价|价位|便宜|\d+\s*元",
        ("型号定位", "建议价", "参考价"),
        "区分建议价和实际售价。超预算时明确说出，不承诺活动价。",
    ),
    SupportSkill(
        "care",
        "清洗保养",
        r"清洗|水洗|清理|保养|维护|耗材|换滤网|(?:刷子|主刷|边刷|滚刷).{0,8}(?:缠|绕|头发|毛发)",
        ("维护建议", "保养", "耗材"),
        "按部件和频次说明可执行步骤。擦拭、清理与水洗要分清，不擅自推断可以冲洗。",
    ),
    SupportSkill(
        "power",
        "电池续航",
        r"电池|续航|耗电|充电|回充|电量",
        ("电池与充电", "电池参数", "回充"),
        "未给时长或容量时明确说明，别用其他型号或覆盖面积换算。",
    ),
    SupportSkill(
        "fault",
        "故障排查",
        r"故障|报错|异常|无法|失灵|漏扫|不转|异响|怎么办|充不上",
        ("常见问题", "故障", "安全使用"),
        "先说明最值得核对的一步，再说明结果对应的下一步和停止排查条件。不得推断故障已解决。",
    ),
)


@dataclass(frozen=True)
class SupportPlan:
    skills: tuple[SupportSkill, ...]
    frustrated: bool
    gender_question: bool

    @property
    def summary(self) -> str:
        keys = ",".join(skill.key for skill in self.skills) or "general"
        return f"skill=customer-care/v1 topics={keys} empathy={self.frustrated}"

    @property
    def system_rules(self) -> str:
        rules = [
            "直接回答用户眼前的问题。用自然的中文短句，把结论放在理由前面。"
            "承接已确认的型号和条件，不重复追问。不要复制说明书整节、表格源码或内部错误码。",
            "只使用当前可核实的资料。工具失败时说明暂时查不到的部分，不能声称查询或操作成功。"
            "如确实缺少影响结论的信息，最后只问一个最有帮助的问题。",
        ]
        if self.frustrated:
            rules.append("先用一句话回应具体困扰，避免套话、指责或承诺赔偿，随后给出下一步。")
        if len(self.skills) > 1:
            rules.append(
                "分别回应以下需求，相关内容可以合并，不要遗漏后一个问题。"
                "能确认的先答，缺依据的单独说明。" + "、".join(skill.topic for skill in self.skills)
            )
        rules.extend(skill.guidance for skill in self.skills)
        return "\n".join(rules)

    def evidence_groups(self, query: str) -> tuple[tuple[str, ...], ...]:
        # Keep the existing model comparison and collection budgets intact.
        if len(self.skills) < 2 or len(_requested_models(query)) != 1 or is_collection_query(query):
            return ()
        return tuple(skill.sections for skill in self.skills)

    def scene_answer(self, hit: SearchHit) -> str | None:
        """Render only a verbatim, validated scene row on a single suitability follow-up."""
        if len(self.skills) != 1 or self.skills[0].key != "fit":
            return None
        row = re.search(r"\|\s*适[合用]场景\s*\|\s*([^|\n]{2,160})\s*\|", hit.chunk.content)
        model = str(hit.chunk.metadata.get("model", ""))
        if not row or not model:
            return None
        lead = "选扫地机器人主要看家里的清洁需求，性别不影响选择。" if self.gender_question else ""
        return (
            f"{lead}{model} 适合这些场景：{row.group(1).strip().rstrip('。')}。"
            "\n\n你最希望它帮你解决哪种清洁问题？"
        )


def pet_fit_followup(query: str) -> bool:
    # This is an ordinary suitability question, not a safety or repair claim.
    return bool(re.fullmatch(
        r"(?:(?:那|请问)\s*)?(?:(?:这|那)[种台款]|它|该(?:机型|型号|产品))?"
        r"\s*(?:适合|合适)\s*养[猫狗宠](?:物)?(?:的)?(?:家庭|家里|用户)?(?:的)?[吗么呢]?[?？。]?",
        query.strip(),
    ))


def pet_fit_evidence(model: str, hits: tuple[SearchHit, ...]) -> SearchHit | None:
    for hit in hits:
        chunk = hit.chunk
        head = str(chunk.metadata.get("heading", ""))
        label = str(chunk.metadata.get("model", "")).upper()
        scope = _requested_models(f"{chunk.title} {head} {chunk.location.section or ''}")
        if label not in ("", "通用", "UNKNOWN", "ALL") and label != model:
            continue
        if label != model and scope != (model,):
            continue
        text = chunk.content
        if model == "X9-OBSIDIAN" and re.search(
            r"(?:适[合用]场景|推荐场景)[^\n]{0,140}(?:养宠|宠物)", text
        ):
            return hit
        if model == "M6-SPOT" and "使用说明" in chunk.title and all(
            phrase in text
            for phrase in ("少量干碎屑", "在场", "地毯中的毛发", "不是", "整屋自动清扫", "不包括")
        ):
            return hit
        if model == "X9-COMB" and all(
            phrase in text for phrase in ("分段胶刷", "宠物毛发", "干扫", "硬质地面")
        ):
            return hit
    return None


def pet_fit_answer(model: str, alternative: bool) -> str:
    if model == "M6-SPOT":
        lead = (
            "如果主要是清理猫毛，我不建议把方糖（M6-SPOT）当主力。"
            "它适合人在场时点扫餐桌下或玄关的少量干碎屑，不是全屋自动清扫，"
            "说明书也把地毯里的毛发排除在参考场景外。"
        )
        comparison = (
            "如果主要是硬地上的猫毛，可以优先看看梳影（X9-COMB）。"
            "它更方便清理刷轴两端的积毛，但仍可能缠绕。"
        )
    elif model == "X9-OBSIDIAN":
        lead = "曜石（X9-OBSIDIAN）可以考虑。项目资料把宠物家庭列为适用场景。"
        comparison = (
            "如果你最头疼的是猫毛缠刷，硬地日常干扫也可以看看梳影（X9-COMB）。"
            "它的分段胶刷更方便清理轴端积毛，但不等于不会缠。"
        )
    else:
        lead = (
            "如果家里主要是硬地，想日常干扫猫毛，梳影（X9-COMB）可以考虑。"
            "它的分段胶刷更方便清理轴端积毛，但不等于不会缠。"
        )
        comparison = "如果还想兼顾全屋日常清洁，也可以对比曜石（X9-OBSIDIAN），它的项目资料也列了宠物家庭。"
    return lead + ("\n\n" + comparison if alternative else "") + (
        "\n\n你家主要是硬地，还是有不少地毯？"
    )


def exact_model_overview(model: str, hits: tuple[SearchHit, ...]) -> ModelDraft | None:
    """Summarize only a labeled feature row in the exact model's manual."""
    feature_rows: dict[tuple[str, ...], SearchHit] = {}
    for hit in hits:
        chunk = hit.chunk
        heading = str(chunk.metadata.get("heading", ""))
        declared = str(chunk.metadata.get("model", "")).upper()
        identity = _requested_models(f"{chunk.title} {heading} {chunk.location.section or ''}")
        if declared not in ("", "通用", "ALL", "UNKNOWN", model):
            continue
        if identity != (model,) and not (declared == model and "使用说明" in heading):
            continue
        if "使用说明" not in f"{chunk.title} {heading}":
            continue
        for row in re.findall(r"\|\s*已确认功能\s*\|\s*([^|\n]{2,160})\s*\|", chunk.content):
            values = tuple(
                text for part in re.split(r"[、，,；;]", row)
                if (text := part.strip().rstrip("。"))
                and not re.search(r"\d|毫米级|零缠绕|百分百|保证|售价|价格|保修|证书", text)
            )
            if values:
                feature_rows.setdefault(values, hit)
    if len(feature_rows) != 1:
        return None
    features, source = next(iter(feature_rows.items()))
    content = (
        f"{model} 的项目使用说明列出了{'、'.join(features[:4])}。"
        "\n\n你想先了解它适不适合你家，还是想和另一款比一下？"
    )
    return ModelDraft(content=content, cited_chunk_ids=(source.chunk.chunk_id,),
                      model_name="deterministic-model-overview")


def manual_reply(
    query: str, plan: SupportPlan, hits: tuple[SearchHit, ...], limit: int
) -> ModelDraft | None:
    """Exact table rows for a single SKU when the remote provider is unavailable.

    A matched model alone is never enough. Require a relevant labeled row for
    every detected topic, with a citation to each contributing section.
    """
    models = _requested_models(query)
    if len(models) != 1 or is_collection_query(query):
        return None
    if re.search(
        r"保修|质保|维修|拆|故障|异常|报错|漏电|冒烟|进水|异味|发热|危险|安全吗|能否|能不能|保证",
        query,
    ):
        return None
    model = models[0]
    rows: dict[str, tuple[str, SearchHit]] = {}
    for hit in hits:
        heading = str(hit.chunk.metadata.get("heading", ""))
        if str(hit.chunk.metadata.get("model", "")).upper() != model or "使用说明" not in heading:
            continue
        for key, value in re.findall(
            r"\|\s*([^|\n]{1,18})\s*\|\s*([^|\n]{1,160})\s*\|", hit.chunk.content
        ):
            key, value = key.strip(), value.strip().rstrip("。")
            if not re.fullmatch(
                "适合场景|项目内建议价格|已确认功能|电池参数|每次.{0,8}后|每周|每月", key
            ):
                continue
            if key in rows and rows[key][0] != value:
                return None
            if value and not re.fullmatch(r"[-: ]+", value):
                rows[key] = (value, hit)

    sources: list[str] = []
    lines: list[str] = []

    def field(name: str) -> str:
        if name not in rows:
            return ""
        value, hit = rows[name]
        if hit.chunk.chunk_id not in sources:
            sources.append(hit.chunk.chunk_id)
        return value

    topics = [item.key for item in plan.skills]
    if not topics and re.search("介绍|功能|特点", query):
        topics = ["overview"]
    for topic in topics:
        if topic == "overview" and (features := field("已确认功能")):
            lines.append(f"{model} 的主要功能有{features}。")
            if scenes := field("适合场景"):
                lines.append(f"比较适合这些场景：{scenes}。")
        elif topic == "confirmed_features" and (features := field("已确认功能")):
            lines.append(
                f"{model} 的说明书已确认{features}。"
                "清单里没有列出的功能，暂时无法确认是否支持。"
            )
        elif topic == "fit" and (scenes := field("适合场景")):
            if plan.gender_question:
                lines.append("选扫地机器人主要看家里的清洁需求，性别不影响选择。")
            if re.search("养[猫狗宠]|宠物", query) and re.search("养宠|宠物", scenes):
                lines.append(f"{model} 适合养宠家庭。")
            else:
                lines.append(f"{model} 的适用场景包括{scenes}。")
        elif topic == "price" and (price := field("项目内建议价格")):
            lines.append(f"{model} 的建议零售价是 {price}，实际价格以官方活动为准。")
        elif topic == "care":
            if season := re.search(r"([春夏秋冬])[天季]", query):
                lines.append(
                    f"目前查到的资料里没有单列{season.group(1)}季保养要求。"
                )
            frequencies = [key for key in rows if re.fullmatch(r"每次.{0,8}后|每周|每月", key)]
            if not frequencies:
                return None
            lines.append(
                f"{model} 的日常清理可以按这个顺序做：\n"
                + "\n".join(f"- {key}，{field(key)}。" for key in frequencies[:3])
            )
            if "水洗" in query or "冲洗" in query:
                lines.append("这段维护说明不足以确认你提到的部件能否直接水洗。")
        elif (
            topic == "power"
            and re.search("续航|容量|电池参数", query)
            and (power := field("电池参数"))
        ):
            lead = (
                "这份说明没有给出具体的续航时长。"
                if "续航" in query and not re.search(r"\d+\s*(?:小时|分钟)", power)
                else ""
            )
            lines.append(f"{lead}{power}。")
        else:
            return None
    if not lines or len(sources) > limit:
        return None
    if plan.gender_question and topics == ["fit"]:
        lines.append("你最希望它帮你解决哪种清洁问题？")
    if plan.frustrated:
        lines.insert(0, "反复尝试确实挺费心的，我们先核对一下这款机器的说明。")
    return ModelDraft(
        content="\n\n".join(lines), cited_chunk_ids=tuple(sources), model_name="manual-extract-v1"
    )


def plan_support(query: str, hints: tuple[str, ...] = ()) -> SupportPlan:
    matches = [(m.start(), skill) for skill in _SKILLS if (m := re.search(skill.trigger, query))]
    matches.sort(key=lambda item: item[0])
    # Original explicit topics take priority. Only trusted, static guidance
    # can be appended; the rewrite itself never enters the system prompt.
    available = {skill.key: skill for skill in _SKILLS}
    for _, matched in matches:
        available.pop(matched.key, None)
    for key in hints:
        if key in available:
            matches.append((len(query), available.pop(key)))
    return SupportPlan(
        skills=tuple(skill for _, skill in matches),
        frustrated=bool(
            re.search("烦死|太烦|又坏|一直不行|气死|很失望|太差|试过了|好几次|还不行", query)
        ),
        gender_question=bool(re.search("女生|男生|女性|男性|女孩|男孩", query)),
    )
