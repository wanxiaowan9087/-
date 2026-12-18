from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from backend.app.agent.contracts import (
    ConversationMessage,
    LongTermFact,
    MemoryContext,
    MemoryType,
)
from backend.app.agent.customer_skills import plan_support
from backend.app.agent.household import (
    asks_pets,
    is_pet_fact,
    pet_assertion_body,
    pet_statement,
)
from backend.app.agent.profile import device_label, has_color_preference
from backend.app.domain.records import MessageRecord
from backend.app.rag.retrieval_planning import _requested_models
from backend.app.repositories.ports import PlatformRepository, PlatformTransaction


class _HasMessageFields(Protocol):
    role: str
    content: str


class _HasMemoryFields(Protocol):
    id: UUID
    content: str
    status: str


class PlatformMemoryRuntime:
    """Builds persistent summary, short-term window, and sourced user memories."""

    def __init__(
        self,
        repository: PlatformRepository,
        *,
        window_messages: int = 8,
        summary_batch_messages: int = 200,
        summary_max_chars: int = 2400,
        max_fact_chars: int = 280,
        max_total_fact_chars: int = 2400,
    ) -> None:
        if window_messages < 1:
            raise ValueError("window_messages must be positive")
        if summary_batch_messages < 1:
            raise ValueError("summary_batch_messages must be positive")
        if summary_max_chars < 200:
            raise ValueError("summary_max_chars must be at least 200")
        self._repository = repository
        self._window_messages = window_messages
        self._summary_batch_messages = summary_batch_messages
        self._summary_max_chars = summary_max_chars
        self._max_fact_chars = max_fact_chars
        self._max_total_fact_chars = max_total_fact_chars

    async def build_context(self, session_id: str, subject_id: str) -> MemoryContext:
        session_uuid = UUID(session_id)
        async with self._repository.transaction() as tx:
            session = await tx.get_session(subject_id, session_uuid)
            if session is None:
                return MemoryContext()
            recent_messages = await tx.list_recent_messages(
                subject_id, session_uuid, limit=self._window_messages + 1
            )
            visible_recent = [message for message in recent_messages if message.content]
            window_records = visible_recent[-self._window_messages :]
            summary = session.memory_summary
            if window_records:
                first_window = window_records[0]
                after = (
                    (session.summary_through_created_at, session.summary_through_message_id)
                    if session.summary_through_created_at is not None
                    and session.summary_through_message_id is not None
                    else None
                )
                pending = await tx.list_messages(
                    subject_id,
                    session_uuid,
                    limit=self._summary_batch_messages + self._window_messages,
                    after=after,
                )
                eligible = _messages_before(pending, first_window)[: self._summary_batch_messages]
                if eligible:
                    summary = _append_summary(summary, eligible, max_chars=self._summary_max_chars)
                    last = eligible[-1]
                    assert last.created_at is not None
                    await tx.update_session_memory_summary(
                        subject_id,
                        session_uuid,
                        summary=summary,
                        through_created_at=last.created_at,
                        through_message_id=last.id,
                        now=datetime.now(UTC),
                    )
            memories = await tx.list_memories(
                subject_id,
                status="active",
                memory_type=None,
                limit=12,
                after=None,
            )
            # Self-heal explicit facts from messages written before the
            # extractor supported all Chinese self-introduction forms.  This
            # is deliberately limited to the bounded recent window and the
            # same sensitive-content filters used by ``extract_best_effort``;
            # arbitrary conversation text is never promoted to memory.
            await _backfill_explicit_memories(tx, subject_id, window_records, memories)
            if (
                window_records and window_records[-1].role == "user"
                and asks_pets(window_records[-1].content)
                and not any(is_pet_fact(m.content) for m in memories)
            ):
                await _recover_pet_history(tx, subject_id)
            memories = await tx.list_memories(
                subject_id,
                status="active",
                memory_type=None,
                limit=12,
                after=None,
            )

        window = tuple(
            ConversationMessage(
                message_id=str(message.id),
                role=message.role,
                content=message.content,
                created_at=message.created_at or datetime.now(UTC),
            )
            for message in window_records
        )
        raw_facts = tuple(
            LongTermFact(
                memory_id=str(memory.id),
                memory_type=MemoryType(memory.memory_type),
                content=memory.content,
                confidence=memory.confidence,
                source_message_id=str(memory.source_message_id),
                version=memory.version,
                active=memory.status == "active",
            )
            for memory in memories
            if memory.status == "active" and _is_valid_persisted_memory(memory.content)
        )
        # Present durable facts in a stable, useful order: concrete device/user
        # facts first, then communication preferences, while preserving the
        # repository's recency ordering within each category.
        facts = tuple(
            sorted(
                raw_facts,
                key=lambda item: (item.memory_type is not MemoryType.USER_FACT,),
            )
        )
        bounded_facts: list[LongTermFact] = []
        fact_chars = 0
        has_name_fact = False
        for fact in facts:
            # A name is single-valued in the answer context. Keep the newest
            # active assertion; older names remain auditable in the database.
            if fact.content.startswith("我的名字是"):
                if has_name_fact:
                    continue
                has_name_fact = True
            content = " ".join(fact.content.split())[: self._max_fact_chars]
            if fact_chars + len(content) > self._max_total_fact_chars:
                break
            bounded_facts.append(
                LongTermFact(
                    memory_id=fact.memory_id,
                    memory_type=fact.memory_type,
                    content=content,
                    confidence=fact.confidence,
                    source_message_id=fact.source_message_id,
                    version=fact.version,
                    active=fact.active,
                )
            )
            fact_chars += len(content)
        return MemoryContext(
            window=window,
            summary=(summary or "")[: self._summary_max_chars] or None,
            facts=tuple(bounded_facts),
        )

    async def get_context(self, subject_id: str, session_id: str) -> MemoryContext:
        """User-context tool adapter; keeps repository access behind this port."""
        return await self.build_context(session_id, subject_id)

    async def extract_best_effort(self, subject_id: str, source: ConversationMessage) -> str | None:
        extracted = _explicit_memory(source.content)
        if extracted is not None:
            await self._store_assertion(subject_id, source, *extracted)
        return None

    async def _store_assertion(
        self,
        subject_id: str,
        source: ConversationMessage,
        memory_type: MemoryType,
        candidate: str,
    ) -> bool:
        slot = _memory_slot(candidate)
        async with self._repository.transaction() as tx:
            # A retry has a new execution time, but the old message is not new consent.
            message = await tx.get_message(subject_id, UUID(source.message_id))
            if (
                message is None or message.role != "user" or source.role != "user"
                or message.content != source.content or message.created_at is None
            ):
                return False
            existing = await tx.list_memories(
                subject_id,
                status="active",
                memory_type=memory_type.value,
                limit=100,
                after=None,
            )
            canonical = _canonical_memory(candidate)
            if any(_canonical_memory(memory.content) == canonical for memory in existing):
                return True
            if await _blocked_replays(tx, subject_id, [(message, candidate)]):
                return False
            # A new assertion supersedes only the same single-valued fact.
            # Different preferences (for example colour and noise) coexist.
            if slot is not None:
                for memory in existing:
                    if _memory_slot(memory.content) == slot:
                        await tx.update_memory(
                            subject_id, memory.id, expected_version=memory.version,
                            content=None, deactivate=True, now=datetime.now(UTC),
                        )
            await tx.create_memory(
                subject_id,
                memory_type=memory_type.value,
                content=candidate,
                confidence=0.9,
                source_message_id=UUID(source.message_id),
                now=datetime.now(UTC),
            )
        return True

    async def remember_statement(self, subject_id: str, source: ConversationMessage) -> str | None:
        """Confirm an unambiguous personal assertion without sending it to product RAG."""
        extracted = _explicit_memory(source.content)
        if extracted is None:
            return None
        memory_type, candidate = extracted
        if is_pet_fact(candidate):
            # Persist the assertion independently of whether the shopping turn succeeds.
            stored = await self._store_assertion(subject_id, source, memory_type, candidate)
            if _has_followup_question(source.content) or re.search(
                r"[，,；;]|推荐|哪款|预算|怎么|如何|帮我", pet_assertion_body(source.content)
            ):
                return None
            if not stored:
                return _REPLAY_SKIPPED
            return "记住了，" + candidate.replace("我家", "你家", 1) + "。"
        if _has_followup_question(source.content) or (
            device_label(candidate) and plan_support(source.content).skills
        ):
            return None
        if memory_type is MemoryType.USER_FACT and candidate.startswith("我的问题是"):
            return None
        if not await self._store_assertion(subject_id, source, memory_type, candidate):
            return _REPLAY_SKIPPED
        if candidate.startswith("我的名字是"):
            return f"记住了，你的称呼是{candidate.removeprefix('我的名字是')}。"
        return f"记住了，{candidate.rstrip('。.!！')}。以后相关问题我会以你刚提供的信息为准。"


def _messages_before(messages: list[MessageRecord], boundary: MessageRecord) -> list[MessageRecord]:
    if boundary.created_at is None:
        return []
    return [
        message
        for message in messages
        if message.content
        and message.created_at is not None
        and (message.created_at, message.id.int) < (boundary.created_at, boundary.id.int)
    ]


_NO_DURABLE_MEMORY = re.compile(
    r"(?:不要|不用|不必|无需|不想|不希望|别|请勿|禁止)(?:你|系统)?"
    r"(?:再|长期|永久)?(?:记住|记下|记录|保存|存入|存储|留存|写入|记入|记到|存到|记忆)"
    r"|(?:只|仅)(?:在|限于?|用于?)?(?:本次|这次|当前|这轮|本轮)(?:聊天|对话|会话)"
)


def _explicit_memory(content: str) -> tuple[MemoryType, str] | None:
    normalized = " ".join(content.split())
    if not normalized or len(normalized) > 500:
        return None
    # Apply before every extraction path (including preference matching and history recovery).
    if _NO_DURABLE_MEMORY.search("".join(normalized.split())):
        return None
    lowered = normalized.casefold()
    sensitive_markers = (
        "\u5bc6\u7801",
        "\u8eab\u4efd\u8bc1",
        "\u94f6\u884c\u5361",
        "\u4f4f\u5740",
        "\u7535\u8bdd",
        "\u90ae\u7bb1",
        "password",
        "bank card",
        "address",
        "phone",
        "email",
    )
    if any(marker in lowered for marker in sensitive_markers):
        return None
    if re.search(r"(?:不确定|可能|也许|大概|好像|假如|如果|假设)", normalized):
        return None
    if pets := pet_statement(normalized):
        return MemoryType.USER_FACT, pets
    later_assertion = re.search(
        r"[，,；;](?:现在|目前|如今)(?:我)?(?:更)?(?:喜欢|偏好)", normalized
    )
    if later_assertion:
        normalized = normalized[later_assertion.start() + 1 :]
    for _ in range(3):
        shortened = re.sub(
            r"^(?:请记住|记住|你记一下|(?:现在|目前|如今)(?=我)|以后|从现在起|其实|"
            r"更正一下|纠正一下)[，,：:\s]*",
            "", normalized,
        )
        if shortened == normalized:
            break
        normalized = shortened
    normalized = re.sub(r"^我(?:现在|目前|如今|以后|其实)?更喜欢", "我喜欢", normalized)
    normalized = re.sub(r"^我(?:现在|目前|如今|以后|其实|改为|改成)", "我", normalized)
    normalized = re.sub(r"^(?:现在|目前|如今)(?:我)?(?:更)?(喜欢|偏好)", r"我\1", normalized)
    lowered = normalized.casefold()
    # Negation is not a replacement value; do not erase a known preference
    # until the user supplies a positive, unambiguous new one.
    if re.search(r"(?:我不喜欢|我不偏好|我不是|不要记|别记)", normalized):
        return None
    preference_markers = (
        "\u6211\u504f\u597d",
        "\u6211\u559c\u6b22",
        "\u8bf7\u7528",
        "\u8bf7\u4e0d\u8981",
        "i prefer",
        "please use",
        "please do not",
    )
    if lowered.startswith(preference_markers) and not _has_followup_question(normalized):
        return MemoryType.PREFERENCE, normalized
    # Names are useful for the profile/identity intent, but only accept a
    # short explicit self-introduction.  Broad ``我是...`` extraction would
    # incorrectly store role descriptions (for example “我是小智”) or device
    # statements as personal data.
    name_match = re.match(
        r"^(?:我改名(?:了)?[\s，,。]*(?:现在|目前|如今)?(?:我)?(?:叫做|叫|为|成)|"
        r"我叫做|我叫|我的名字是|我名叫|我是|请叫我|请称呼我)\s*"
        r"([\u3400-\u4dbf\u4e00-\u9fffA-Za-z][\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9_·-]{0,19})"
        # Allow a natural follow-up clause, e.g. “我是小晚，你是谁”，but
        # stop the name at punctuation so the whole question is not stored.
        r"(?:\s*(?:[，,。.!！?？;；]|$).*)?$",
        normalized,
    )
    if name_match:
        candidate = name_match.group(1).strip("·-_")
        if normalized.startswith("我是") and (
            candidate.endswith("用户") or _requested_models(candidate)
        ):
            return None
        after_candidate = normalized[name_match.end(1):].lstrip()
        # Questions such as “我是小明吗” and “我是小明？” are not self-
        # introductions. The old extractor stored “小明吗” as a name.
        if candidate.endswith(("吗", "么", "呢")) or after_candidate.startswith(("?", "？")):
            return None
        if re.match(r"^[，,]\s*(?:是吗|对吗|真的吗|是不是)", after_candidate):
            return None
        excluded = {
            "小智",
            "客服",
            "助手",
            "模型",
            "机器人",
            "用户",
            "一个",
            "学生",
            "谁",
            "什么",
            "哪位",
            "谁呀",
            "谁是",
            "起床",
            "做",
            "帮忙",
            "一下",
        }
        excluded_terms = (
            "智能",
            "客服",
            "助手",
            "模型",
            "机器人",
            "什么",
            "谁",
            "哪位",
            "哪个",
            "啥",
            "怎么",
            "是不是",
            "好不好",
            "能不能",
            "对不对",
        )
        if (
            candidate
            and candidate not in excluded
            and not any(term in candidate for term in excluded_terms)
        ):
            return MemoryType.USER_FACT, f"我的名字是{candidate}"
    # A device assertion may precede a support question. Persist only the
    # exact device label, never the request or a question asking for confirmation.
    parts = re.split(r"[，,；;。]", normalized, maxsplit=1)
    if device_label(parts[0]) and (
        len(parts) == 1 or not parts[1].strip()
        or plan_support(parts[1]).skills
        or re.match(r"^(?:请问|请教|想问)?(?:怎么|咋|如何|怎样|多久|能否|可以)", parts[1].strip())
    ):
        return MemoryType.USER_FACT, parts[0].strip()
    # A prefix such as "我使用" is not evidence of ownership of a particular
    # device. In particular, fault reports must not replace an explicit model.
    if normalized.startswith("我的问题是") and not _has_followup_question(normalized):
        return MemoryType.USER_FACT, normalized
    return None


def _has_followup_question(content: str) -> bool:
    compact = re.sub(r"\s+", "", content)
    return bool(
        re.search(r"[?？]", compact)
        or re.search(r"怎么|咋办|咋弄|如何|怎样|多久|多少|什么|是否|能否|哪一?[台个款种]", compact)
        or re.search(r"(?:吗|么|是不是|对不对|有没有|什么|哪(?:个|款|种)|谁)(?:[。！!]*)$", compact)
    )


def _memory_slot(content: str) -> str | None:
    """Infer a stable predicate, not a full sentence or the current value."""
    compact = re.sub(r"\s+", "", content).casefold().rstrip("。.!！")
    if is_pet_fact(compact):
        return "household:pets"
    if compact.startswith("我的名字是"):
        return "identity:name"
    if device_label(content) or re.match(
        r"^(?:我的型号是|我的设备是|我使用|我用的是|mymodelis|mydeviceis|iuse)", compact
    ):
        return "device:model"
    preference = re.match(r"^(?:我喜欢|我偏好|iprefer)(.+)$", compact)
    if preference:
        value = preference.group(1)
        if has_color_preference(value):
            return "preference:color"
        for concept, markers in (
            ("noise", ("静音", "安静", "噪音", "声音")),
            ("answer-style", ("简短", "简洁", "详细", "concise", "detailed")),
        ):
            if any(marker in value for marker in markers):
                return f"preference:{concept}"
    return None


def _is_valid_persisted_memory(content: str) -> bool:
    """Reject facts created by older buggy extractors without deleting data."""
    compact = re.sub(r"\s+", "", content).casefold()
    return not (
        compact in {"我的名字是谁", "我的名字是什么", "我的名字是哪位"}
        or re.match(r"^我的名字是(?:什么|谁|哪位|哪个|啥)", compact)
        or re.fullmatch(r"我的名字是.{1,20}[吗么呢?？]", compact)
    )


_REPLAY_SKIPPED = "这条消息没有重新写入长期记忆。如需保存，请重新告诉我。"
_OVERRIDE_LIMIT = 100


def _replay_key(content: str) -> str:
    return _memory_slot(content) or _canonical_memory(content)


async def _blocked_replays(
    tx: PlatformTransaction,
    subject_id: str,
    candidates: Sequence[tuple[MessageRecord, str]],
    *,
    repairs: dict[UUID, UUID] | None = None,
) -> set[UUID]:
    """Check exact sources and earlier untracked repeats, including across sessions."""
    dates = [msg.created_at for msg, _ in candidates if msg.created_at is not None]
    if not dates:
        return {msg.id for msg, _ in candidates}
    changes = await tx.list_memory_overrides(
        subject_id, since=min(dates), limit=_OVERRIDE_LIMIT + 1
    )
    blocked: set[UUID] = set()
    for msg, candidate in candidates:
        repair = repairs.get(msg.id) if repairs else None
        if msg.created_at is None or (
            repair is None and await tx.has_memory_source(subject_id, msg.id)
        ):
            blocked.add(msg.id)
            continue
        key = _replay_key(candidate)
        for index, (change, original) in enumerate(changes):
            # Changes are newest first: saturation only blocks ambiguous history,
            # never a statement made after the relevant removal or correction.
            if change.updated_at < msg.created_at:
                break
            if index == _OVERRIDE_LIMIT:
                blocked.add(msg.id)
                break
            if change.id == repair:
                continue  # The legacy invalid name repaired in this same transaction.
            prior = _explicit_memory(original) if original else None
            if (
                change.source_message_id == msg.id
                or _replay_key(change.content) == key
                or (prior and _replay_key(prior[1]) == key)
            ):
                blocked.add(msg.id)
                break
    return blocked


async def _recover_pet_history(tx: PlatformTransaction, subject_id: str) -> None:
    """Recover pre-upgrade statements only on explicit recall, from this owner's recent chats."""
    previous = await tx.list_memories(
        subject_id, status=None, memory_type=MemoryType.USER_FACT.value, limit=100, after=None
    )
    if len(previous) >= 100 or any(is_pet_fact(m.content) for m in previous):
        return  # Includes deactivated facts. Do not revive a removed memory.
    candidates: list[MessageRecord] = []
    for session in await tx.list_sessions(subject_id, limit=3, after=None):
        candidates.extend(await tx.list_recent_messages(subject_id, session.id, limit=24))
    candidates.sort(key=lambda m: m.created_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    for message in candidates:
        if message.role != "user" or not message.content:
            continue
        extracted = _explicit_memory(message.content)
        if extracted and is_pet_fact(extracted[1]):
            if await _blocked_replays(tx, subject_id, [(message, extracted[1])]):
                return
            await tx.create_memory(
                subject_id, memory_type=MemoryType.USER_FACT.value, content=extracted[1],
                confidence=0.9, source_message_id=message.id, now=datetime.now(UTC),
            )
            return


async def _backfill_explicit_memories(
    tx: PlatformTransaction,
    subject_id: str,
    messages: Sequence[MessageRecord],
    existing: Sequence[_HasMemoryFields],
) -> None:
    """Persist only explicit, safe facts found in the recent message window."""
    # ``existing`` is intentionally typed structurally to support both SQL and
    # in-memory repository records without leaking adapter details here.
    repairs: dict[UUID, UUID] = {}
    valid_existing: list[_HasMemoryFields] = []
    for memory in existing:
        if memory.status != "active":
            continue
        invalid = not _is_valid_persisted_memory(memory.content)
        if (
            memory.content.startswith("我的名字是")
            and getattr(memory, "corrected_from_version", None) is None
        ):
            source_id = getattr(memory, "source_message_id", None)
            source = await tx.get_message(subject_id, source_id) if source_id is not None else None
            if source is not None:
                extracted = _explicit_memory(source.content) if source.role == "user" else None
                invalid = invalid or extracted is None or extracted[1] != memory.content
                if invalid and extracted and extracted[1].startswith("我的名字是"):
                    repairs[source.id] = memory.id
        if invalid:
            memory_id = getattr(memory, "id", None)
            version = getattr(memory, "version", None)
            if memory_id is not None and version is not None:
                await tx.update_memory(
                    subject_id,
                    memory_id,
                    expected_version=version,
                    content=None,
                    deactivate=True,
                    now=datetime.now(UTC),
                )
        else:
            valid_existing.append(memory)
    known = {_canonical_memory(memory.content) for memory in valid_existing}
    occupied_slots = {
        slot for memory in valid_existing
        if (slot := _memory_slot(memory.content)) is not None
    }
    now = datetime.now(UTC)
    pending: list[tuple[MessageRecord, MemoryType, str]] = []
    for message in reversed(messages):
        if message.role != "user" or message.created_at is None:
            continue
        extracted = _explicit_memory(message.content)
        if extracted is None:
            continue
        memory_type, candidate = extracted
        if is_pet_fact(candidate):
            # Current facts are saved at turn completion. Historical pet facts
            # require an explicit request and an inactive-memory check.
            continue
        canonical = _canonical_memory(candidate)
        slot = _memory_slot(candidate)
        if canonical in known or (slot is not None and slot in occupied_slots):
            continue
        pending.append((message, memory_type, candidate))
        known.add(canonical)
        if slot is not None:
            occupied_slots.add(slot)
    blocked = await _blocked_replays(
        tx, subject_id, [(msg, value) for msg, _, value in pending], repairs=repairs
    )
    for message, memory_type, candidate in pending:
        if message.id not in blocked:
            await tx.create_memory(
                subject_id,
                memory_type=memory_type.value,
                content=candidate,
                confidence=0.9,
                source_message_id=message.id,
                now=now,
            )


def _canonical_memory(content: str) -> str:
    return " ".join(content.casefold().split())


def _append_summary(
    previous: str | None,
    messages: Sequence[_HasMessageFields],
    *,
    max_chars: int,
) -> str:
    lines = [previous.strip()] if previous and previous.strip() else []
    for message in messages:
        role = "\u7528\u6237" if message.role == "user" else "\u52a9\u624b"
        content = " ".join(message.content.split())
        lines.append(f"{role}: {content[:360]}")
    merged = "\n".join(lines)
    if len(merged) <= max_chars:
        return merged
    marker = "[\u65e9\u671f\u5bf9\u8bdd\u5df2\u538b\u7f29]\n"
    return marker + merged[-(max_chars - len(marker)) :]
