"""Bounded recall of explicit profile facts, independent of product recommendations."""

from __future__ import annotations

import re

from ..rag.retrieval_planning import _requested_models, exact_model
from .contracts import MemoryContext, MemoryType

_NAME = re.compile(r"(?:我的)?(?:名字|姓名|昵称|称呼)是(.+)")
_NAME_CHECK = re.compile(
    r"我(?:是|叫)([\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z0-9_·-]{0,19}?)(?:[吗么][？?]?|[？?])"
)
_COLOR_QUERY = re.compile(
    r"(?:你还?(?:记得|知道))?我(?:最|更)?(?:喜欢|偏好)"
    r"(?:的颜色是(?:什么|啥)|(?:的是)?(?:什么|啥|哪一?[种个])颜?色)[吗呢？?。]*"
)
_COLOR = re.compile(r"[白黑绿蓝红黄灰银金粉紫棕米橙青]色")
_DEVICE = re.compile(
    r"(?:我的(?:型号|设备|设备型号|扫地机器人)是|我(?:使用|用)(?:的(?:型号|设备)?是)?"
    r"|my (?:model|device) is |i use )"
    r"\s*(?P<label>[^，,；;。？！?!]{1,40})[。!！]?",
    re.I,
)
_RECALL = re.compile(
    r"(?:你还?(?:记得|知道)|请问)?"
    r"(?:我的(?:设备型号|设备|型号|扫地机器人)|我(?:现在|之前)?(?:使用|用)(?:的(?:型号|设备)?)?)"
    r"是?(?:什么|啥|哪(?:一)?[个款台种])(?:型号|机型|扫地机器人|机器人|设备)?[吗呢？?。]*"
)


def recorded_name(context: MemoryContext) -> str | None:
    for fact in context.facts:
        if not fact.active or fact.memory_type is not MemoryType.USER_FACT:
            continue
        if not (match := _NAME.fullmatch(fact.content)):
            continue
        name = match[1].strip()
        if name and not name.endswith(("吗", "么", "呢", "?", "？")):
            return name
    return None


def confirm_name(question: str, context: MemoryContext) -> str | None:
    check = _NAME_CHECK.fullmatch(re.sub(r"\s+", "", question))
    if (
        not check or _requested_models(question)
        or re.search("什么|谁|哪位|怎么|适合|可以|机器人|设备|养宠|应该|推荐|^不是", check[1])
    ):
        return None
    name = recorded_name(context)
    if not name:
        return "我还没有记下能够确认这个称呼的个人信息。你可以告诉我希望我怎么称呼你。"
    if check[1] == name:
        return f"根据你之前告诉我的信息，你叫{name}。"
    return f"你之前告诉我，你叫{name}。目前不能据此确认“{check[1]}”是你的称呼。"


def has_color_preference(value: str) -> bool:
    """Single-character colours count only as a value, never as part of e.g. 白天."""
    return bool(_COLOR.search(value) or value.strip().rstrip("。！!") in {"白", "黑", "绿", "蓝"})


def answer_color_recall(question: str, context: MemoryContext) -> str | None:
    if not _COLOR_QUERY.fullmatch(re.sub(r"\s+", "", question)):
        return None
    for fact in context.facts:
        if not fact.active or fact.memory_type is not MemoryType.PREFERENCE:
            continue
        match = re.fullmatch(r"我(?:喜欢|偏好)(.+)", fact.content)
        if match and has_color_preference(match[1]):
            value = match[1].strip().rstrip("。！!")
            return f"你之前说过，你喜欢{value}。"
    return "我还没有记下你的颜色偏好。你喜欢什么颜色？"


def device_label(statement: str) -> str | None:
    match = _DEVICE.fullmatch(statement.strip())
    if not match:
        return None
    label = match["label"].strip().removesuffix(".")
    # Retain explicit labels like "Model-A" for personal recall only. A full
    # sentence following "I use" or "我使用" is not a device label.
    if exact_model(label) or re.fullmatch(r"[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+", label):
        return label
    return None


def _device_key(label: str) -> str:
    return exact_model(label) or label.casefold()


def remembered_device(context: MemoryContext) -> str | None:
    devices = {
        _device_key(label): label
        for fact in context.facts
        if fact.active and fact.memory_type is MemoryType.USER_FACT
        and (label := device_label(fact.content))
    }
    return next(iter(devices.values())) if len(devices) == 1 else None


def answer_device_recall(question: str, context: MemoryContext) -> str | None:
    compact = re.sub(r"\s+", "", question)
    verification = re.fullmatch(r"(.+?)(?:[吗么][？?]?|[？?])", compact)
    candidate = device_label(verification[1]) if verification else None
    if not candidate and not _RECALL.fullmatch(compact):
        return None
    recorded = remembered_device(context)
    if not recorded:
        return "我还不能确认你用的是哪一款。可以告诉我机身标签上的完整型号。"
    if candidate and _device_key(candidate) != _device_key(recorded):
        return f"之前记下的型号是 {recorded}。如果你换了设备，可以告诉我新的型号。"
    return f"你之前告诉我，你用的是 {recorded}。"
