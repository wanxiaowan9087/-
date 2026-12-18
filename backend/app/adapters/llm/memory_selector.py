"""Bounded, evidence-only fallback for personal memory questions.

The model chooses a stored fact; it never writes the public answer. A failed or
uncertain selection returns control to the normal knowledge route.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from backend.app.agent.contracts import MemoryContext
from backend.app.agent.customer_skills import plan_support
from backend.app.agent.profile import confirm_name
from backend.app.core.model_usage import metered_invoke
from backend.app.rag.retrieval_planning import _requested_models


class GroundedMemorySelector:
    def __init__(self, model: Any, *, timeout_seconds: float = 1.8) -> None:
        self._model = model
        self._timeout_seconds = timeout_seconds

    async def __call__(self, question: str, context: MemoryContext) -> str | None:
        # Broad personal-reference gate avoids a second model call for normal
        # product questions. This is not a fixed list of memory intents.
        if not re.search(r"我|咱|本人|你记得", question) or not re.search(
            r"吗|么|呢|谁|什么|哪个|哪位|多少|是否|是不是|记得|知道|？|\?", question
        ):
            return None
        # A personal pronoun in a product question does not make it a profile
        # lookup. Explicit recall has already been handled by the memory route.
        if (
            plan_support(question).skills or _requested_models(question)
            or re.search(r"购买|买哪|选哪|扫地机|扫拖机|我的设备", question)
        ):
            return None
        if confirmation := confirm_name(question, context):
            return confirmation
        facts = tuple(fact for fact in context.facts if fact.active)[:8]
        if not facts:
            return None
        entries = [{"index": index, "fact": fact.content[:180]} for index, fact in enumerate(facts)]
        prompt = (
            "你是证据选择器，不要回答问题。判断问题是否在询问当前用户自己的已记录事实。"
            "只在某条事实直接支持回答时选择其 index；产品选购、一般知识或无法确认时返回 -1。"
            "只输出 JSON：{\"index\":整数}，不要猜测。\n"
            f"问题：{question[:240]}\n已记录事实：{json.dumps(entries, ensure_ascii=False)}"
        )
        try:
            response = await asyncio.wait_for(
                metered_invoke(self._model, prompt, "memory"), timeout=self._timeout_seconds
            )
            raw = getattr(response, "content", response)
            text = raw if isinstance(raw, str) else str(raw)
            first, last = text.find("{"), text.rfind("}")
            parsed = json.loads(text[first : last + 1]) if first >= 0 else None
            index = parsed.get("index") if isinstance(parsed, dict) else None
            if type(index) is not int or not 0 <= index < len(facts):
                return None
        except Exception:
            # Provider errors and malformed structured output are not a reason
            # to fail the chat; the existing grounded knowledge path still runs.
            return None

        fact = facts[index].content.strip()
        name = re.fullmatch(r"(?:我的)?(?:名字|姓名|昵称|称呼)是(.+)", fact)
        if name:
            if not re.search(r"名字|姓名|昵称|称呼|叫|谁|身份|我是", question):
                return None
            remembered_name = name.group(1).strip()
            return f"你之前告诉我，你叫{remembered_name}。"
        return f"你之前告诉我：{fact}。"
