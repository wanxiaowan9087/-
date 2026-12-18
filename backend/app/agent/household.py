"""Explicit household facts and bounded shopping constraints for ZENMOP."""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import groupby

from .contracts import CatalogProduct, MemoryContext

_COUNT = r"(?:[一二两三四五六七八九十]{1,3}|[1-9]\d?)只"
_PET = rf"(?:{_COUNT})?(?:猫咪|小猫|猫|小狗|狗狗|狗|兔子|仓鼠|鹦鹉)"
_ANIMALS = rf"{_PET}(?:[和、及]{_PET})*"
_SMALL = r"(?:我家(?:不大|很小|比较小|是小户型)|我的房子很小|小户型)"
_PET_STATEMENT = re.compile(
    rf"^(?:(?:{_SMALL})[，,。；;])?(?:(?:我家里?|我们家|我|家里)(?:现在|目前)?"
    rf"(?:有养|饲养|养|有)|养)(?:了|着)?(?P<pets>{_ANIMALS})(?=[，,。！!；;]|$)"
)
_PET_QUERY = re.compile(
    r"(?:你还记得|你记得|你知道|还记得|之前说过|我之前说过)?(?:我家里?|我们家|家里|我)"
    r"(?:之前|现在|到底)?(?:有没(?:有)?|有)?(?:养过|养着|养了|养的|养|有)?"
    rf"(?:的)?(?:是)?(?:什么动物|什么宠物|啥宠物|什么|几只猫|几只狗|几只宠物|{_ANIMALS}|宠物|动物)"
    r"(?:吗|呢|啊|来着)?[？?。]*$"
)
_AMOUNT = (
    r"(?:\d{1,2}[,，]\d{3}|[一二两三四五六七八九1-9]千(?:[一二三四五六七八九]百?)?"
    r"|\d{3,5})(?!\d|万|千|百|[.]\d)"
)
_UPPER = (
    r"不(?:要|能|得)?超(?:过)?|别超过|不高于|最多(?:可?[花出])?|至多|"
    r"上限(?:为|是)?|最高(?:为|是)?|控制在|低于|少于"
)
_BUDGET = re.compile(
    rf"预算(?:大概|大约|是|在|为|换成|改成|改为|降到|增加到|提高到|{_UPPER})?(?:￥|¥)?"
    rf"(?P<amount>{_AMOUNT})"
)
_BUDGET_PHRASE = re.compile(_BUDGET.pattern + r"(?:元|块钱?)?(?:左右|以内|以下|封顶)?")
_BUDGET_CHANGE = re.compile(
    rf"(?:那|如果|要是)?(?P<replacement>{_BUDGET_PHRASE.pattern})(?:呢[？?]?|[？?])"
)
_HARD_PRICE = re.compile(
    rf"(?P<upper>{_UPPER})"
    rf"[:：]?(?:人民币)?[￥¥]?(?P<amount>{_AMOUNT})(?!平|㎡|毫|厘|米|瓦|帕|转|次|个)"
    rf"|(?<![\d.])(?P<within>{_AMOUNT})(?:元|块钱?)?(?:以内|以下|封顶)"
)


_PET_PREFIX = re.compile(
    r"^(?:请记住|记住|你记一下|更正一下|纠正一下)[，,：:]*"
    r"(?=我家|我们家|我(?:现在|目前)?(?:养|有|饲养|没养|没有养|不养)|家里)"
)


def pet_assertion_body(text: str) -> str:
    """Drop only a leading memory instruction, never a trailing shopping request."""
    return _PET_PREFIX.sub("", re.sub(r"\s+", "", text), count=1)


def pet_statement(text: str) -> str | None:
    """Only a self-assertion can become a fact. Never store the trailing request."""
    compact = pet_assertion_body(text)
    if re.search(r"假如|比如|如果|假设|可能|打算|计划|别记|不要记|不确定|也许", compact):
        return None
    if re.fullmatch(
        r"(?:我家|我|我们家|家里)(?:现在|已经)?(?:没养|没有养|不养)宠物了?[。!！]?", compact
    ):
        return "我家现在不养宠物"
    if re.search(r"别人|朋友家|邻居|同学家|举例|想养|准备养|考虑养", compact):
        return None
    # A home description and its shopping constraints can appear in either order.
    compact = re.sub(r"^(我家(?:不大|很小|比较小))，预算[^，]{1,10}，(?=养)", r"\1，", compact)
    match = _PET_STATEMENT.match(compact)
    if not match:
        return None
    rest = compact[match.end() :].lstrip("，,；;。！!")
    if re.match(r"(?:是)?(?:我)?(?:记错|说错|弄错)|(?:我)?没记错吧", rest):
        return None
    if rest.startswith(("对吗", "是吗", "是不是", "对不对", "真的吗", "？", "?", "没养", "不是")):
        return None
    return "我家养了" + match["pets"]


def is_pet_fact(text: str) -> bool:
    return text == "我家现在不养宠物" or bool(re.fullmatch("我家养了" + _ANIMALS, text))


def asks_pets(text: str) -> bool:
    compact = re.sub(r"[\s，,]", "", text)
    return (
        bool(_PET_QUERY.fullmatch(compact))
        and any(word in compact for word in ("动物", "宠物", "养", "猫", "狗"))
        and pet_statement(compact) is None
    )


def shopping_budget(text: str) -> int | None:
    match = _BUDGET.search(re.sub(r"\s+", "", text))
    if not match:
        return None
    return _amount_value(match["amount"])


def _amount_value(amount: str) -> int:
    amount = amount.replace(",", "").replace("，", "")
    if amount.isdigit():
        return int(amount)
    digits = "零一二三四五六七八九"
    thousands, hundreds = amount.replace("两", "二").split("千")
    n = int(thousands) if thousands.isdigit() else digits.index(thousands)
    return n * 1000 + (digits.index(hundreds[0]) * 100 if hundreds else 0)


def shopping_budget_max(text: str) -> int | None:
    """Only explicit upper bounds are mandatory; an approximate target is not a cap."""
    compact = re.sub(r"\s+", "", text)
    limits: list[int] = []
    for match in _HARD_PRICE.finditer(compact):
        before = re.split(r"[,，。；;！？?]", compact[:match.start()])[-1]
        after = compact[match.end():]
        # A trade-in allowance, spec, or quoted example isn't the buyer's price limit.
        if re.search(r"抵扣|补贴|优惠|换新|折价|返现|举例|比如|例如|见过|朋友的?", before):
            continue
        if not (
            re.search(r"预算|价钱|价格|总价|到手价|花费|售价|单价|块钱", before)
            or re.search(r"[￥¥元块花出]", match[0])
            or after.startswith(("块", "元"))
            or (match["within"] and not before)
            or re.match(r"的?(?:扫地机|扫拖机|机器人|机型)", after)
        ):
            continue
        amount = _amount_value(match["amount"] or match["within"])
        limits.append(amount - int(match["upper"] in {"低于", "少于"}))
    return min(limits, default=None)


_BUDGET_QUERY = re.compile(
    r"(?:你还?记得)?(?:我的?)?(?:刚才|之前|刚刚)?(?:说的)?预算(?P<cap>上限)?"
    r"(?:是|有)?多少(?:钱|元)?[呢吗？?。]*"
)


def _stated_budget(text: str) -> tuple[int, bool] | None:
    if re.search("假设|如果|朋友|例如", text):
        return None
    if (cap := shopping_budget_max(text)) is not None:
        return cap, True
    target = shopping_budget(text)
    return (target, False) if target else None


def household_answer(text: str, context: MemoryContext) -> str | None:
    if asks_pets(text):
        fact = next((f.content for f in context.facts if f.active and is_pet_fact(f.content)), None)
        if not fact:
            return "我还没有记下你家养了什么宠物。你愿意告诉我吗？"
        return "你之前说过，" + fact.replace("我家", "你家", 1) + "。"
    if recall := _BUDGET_QUERY.fullmatch(re.sub(r"\s+", "", text)):
        # The store breaks timestamp ties by random UUID. It cannot tell which
        # of two different limits recorded at the same instant came last.
        for _, turns in groupby(reversed(context.window), key=lambda msg: msg.created_at):
            values = {
                value for msg in turns
                if msg.role == "user" and (value := _stated_budget(msg.content)) is not None
            }
            if not values:
                continue
            if len(values) > 1:
                return "这次聊天里有不同的预算说法。请确认一下，按哪个金额选，是否有上限？"
            amount, hard = values.pop()
            if hard:
                return f"这次聊天里，你说预算不超过 {amount} 元。"
            suffix = "，还没明确上限" if recall["cap"] else ""
            return f"这次聊天里，你提到的预算是 {amount} 元左右{suffix}。"
        return "这次聊天里我还没看到明确的预算。你打算花多少钱？"
    return None


def household_selection(query: str) -> bool:
    return bool(
        re.search(r"哪一?款|推荐|怎么选|帮我选|买哪台|选哪台", query)
        and re.search(r"小户型|我家|房子|地板|地毯|养.{0,4}[猫狗]|宠物", query)
        and not re.search(r"猫粮|狗粮|宠物粮|猫砂|手机|空调|吸尘器|洗衣机|电影|洗地机", query)
    )


def is_budget_change(text: str) -> bool:
    return bool(_BUDGET_CHANGE.fullmatch(re.sub(r"\s+", "", text)))


def resume_selection(query: str, context: MemoryContext) -> str:
    """Carry forward only a recent user's shopping request, never assistant output."""
    change = _BUDGET_CHANGE.fullmatch(re.sub(r"\s+", "", query))
    if not change:
        return query
    for msg in reversed(context.window):
        if (
            msg.role != "user"
            or is_budget_change(msg.content)
            or _BUDGET_QUERY.fullmatch(re.sub(r"\s+", "", msg.content))
            or asks_pets(msg.content)
        ):
            continue
        if household_selection(msg.content) and shopping_budget(msg.content):
            # Preserve the whole limit including 以内/以下, and remove the old qualifier.
            return _BUDGET_PHRASE.sub(
                change["replacement"], re.sub(r"\s+", "", msg.content), count=1,
            )
        break
    return query


def household_pick(query: str, products: Sequence[CatalogProduct]) -> str | None:
    """Short budget-and-home requests can be answered directly from verified catalog rows."""
    budget = shopping_budget_max(query) or shopping_budget(query)
    compact = re.sub(r"\s+", "", query)
    if not budget or not household_selection(compact) or not re.search(_SMALL, compact):
        return None
    # Do not silently drop an additional requirement or answer an unrelated request.
    if len(_BUDGET.findall(compact)) != 1:
        return None
    remainder = re.sub(_SMALL, "", compact)
    remainder = _BUDGET_PHRASE.sub("", remainder)
    remainder = re.sub(rf"(?:养了?|有){_ANIMALS}", "", remainder)
    remainder = re.sub(
        r"扫地机器人|扫拖机器人|扫地机|机器人|哪一?款|推荐|怎么选|买哪台|选哪台|"
        r"适合我|比较|合适|适合|左右|以内|以下|元|块钱|请问|帮我|好|呢|吗|[，,。！!？?；;]",
        "",
        remainder,
    )
    if remainder:
        return None
    options = [p for p in products if p.product_id and 0 < p.price <= budget]
    if not options:
        if re.search(r"左右|大概|大约|预算约", compact) and shopping_budget_max(query) is None:
            return None  # A soft target alone is not grounds to rule out the whole catalog.
        return f"当前目录里没有参考价在 {budget} 元以内的机型。你愿意调整预算吗？"
    small = [p for p in options if "小户型" in p.recommended_for]
    if not small:
        return None
    pick = min(small, key=lambda p: p.price)
    facts = "、".join(pick.highlights)
    qualifier = "不超过" if shopping_budget_max(query) is not None else "约"
    lines = [
        f"按你家空间不大、预算{qualifier} {budget} 元的条件，"
        f"我会先看 {pick.model}，参考价 {pick.price} 元。"
    ]
    lines.append(f"目录把它列为小户型机型，主要特点是{facts}。")
    if re.search(r"猫|狗|宠物", compact):
        pets = pet_statement(compact)
        lead = pets.replace("我家", "你家", 1) if pets else "有宠物的家庭"
        lines.append(f"{lead}，毛发清理也很重要。这款的目录没有注明防缠绕能力。")
        alternative = next((p for p in options if p != pick and "自动集尘" in p.highlights), None)
        if alternative:
            lines.append(
                f"如果更想少倒尘盒，可以比较 {alternative.model}，参考价 {alternative.price} 元，"
                "支持自动集尘。自动集尘和刷头防缠绕是两项不同的功能。"
            )
            lines.append("你更在意机器少占地方，还是少倒尘盒？")
    return "\n\n".join(lines)
