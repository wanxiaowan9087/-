from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from backend.app.adapters.llm.fake import FakeReActEngine
from backend.app.adapters.memory.platform_runtime import PlatformMemoryRuntime, _explicit_memory
from backend.app.adapters.memory.repository import MemoryPlatformRepository
from backend.app.agent.contracts import AgentRequest, CatalogProduct
from backend.app.agent.household import asks_pets, household_pick, shopping_budget
from backend.app.agent.runtime import AgentRuntime
from backend.app.mcp.robot_catalog_server import PRODUCTS

QUESTION = "我家不大，养了两只猫，预算三千左右，哪款合适？"
CATALOG = tuple(
    CatalogProduct(p.product_id, p.model, p.name, p.price, p.highlights, p.recommended_for)
    for p in PRODUCTS
)


class NoSearch:
    async def retrieve(self, query):
        pytest.fail("unexpected product RAG")


def runtime(repo):
    return AgentRuntime(
        react_engine=FakeReActEngine(), retriever=NoSearch(), memory=PlatformMemoryRuntime(repo)
    )


async def ask(repo, text, owner="first", session=None, *, historical=False, at=None):
    now = at or datetime.now(UTC)
    async with repo.transaction() as tx:
        if session is None:
            session = await tx.create_session(owner, "test", now)
        user, _, _ = await tx.prepare_chat(
            owner_id=owner,
            session_id=session.id,
            content=text,
            original_user_message_id=None,
            session_title=None,
            now=now,
        )
    if historical:
        return session, None
    result = await runtime(repo).execute(
        AgentRequest(
            str(uuid4()),
            str(session.id),
            owner,
            str(user.id),
            text,
            catalog_products=CATALOG if "预算" in text else (),
        )
    )
    return session, result


@pytest.mark.parametrize(
    "text",
    [
        "我家有养什么动物吗",
        "我家有几只猫？",
        "还记得我养了什么宠物吗？",
        "我家有猫吗",
        "我家养了两只猫吗？",
        "你知道我家有什么动物吗",
    ],
)
def test_questions_never_become_facts(text):
    assert _explicit_memory(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "朋友家养了两只猫，选哪台",
        "假如我家养了两只猫，哪款好？",
        "我打算养一只狗",
        "我家养了两只猫，别记住",
        "我家有两只猫，联系方式是电话",
        "我家有猫砂盆",
        "如果我家有两只猫",
        "我家养了两只猫，是吗？",
    ],
)
def test_third_party_and_uncertain_statements_not_stored(text):
    assert _explicit_memory(text) is None


@pytest.mark.parametrize(
    "text", ["我家有养什么动物吗", "我家有几只猫？", "你知道我家养了什么宠物吗？"]
)
def test_personal_pet_intent(text):
    assert asks_pets(text)
    assert not asks_pets("我家有猫，哪款扫地机器人好？")


@pytest.mark.parametrize(
    ("text", "price"), [("预算三千左右", 3000), ("预算两千五", 2500), ("预算3500元", 3500)]
)
def test_budget(text, price):
    assert shopping_budget(text) == price


async def test_buy_then_recall_across_sessions_with_owner_isolation():
    repo = MemoryPlatformRepository()
    session, result = await ask(repo, QUESTION)
    assert "S8-AIR" in result.public_content and "S8-LUNA" in result.public_content
    assert "X9-" not in result.public_content and len(result.citations) == 2
    assert "两只猫" in result.public_content
    assert [m.content for m in repo.memories.values()] == ["我家养了两只猫"]
    _, budget = await ask(repo, "我刚才说的预算是多少？", session=session)
    assert "3000" in budget.public_content
    _, other = await ask(repo, "我家有养什么动物吗", owner="second")
    assert "两只猫" not in other.public_content
    _, answer = await ask(repo, "我家有养什么动物吗")
    assert "两只猫" in answer.public_content and not answer.citations
    _, fresh = await ask(repo, "我的预算是多少？")
    assert "3000" not in fresh.public_content


async def test_old_session_recovery_does_not_revive_deleted_memory():
    repo = MemoryPlatformRepository()
    await ask(repo, QUESTION, historical=True)
    _, result = await ask(repo, "我家有养什么动物吗")
    assert "两只猫" in result.public_content
    memory = next(iter(repo.memories.values()))
    async with repo.transaction() as tx:
        await tx.delete_memory(
            "first", memory.id, expected_version=memory.version, now=datetime.now(UTC)
        )
    _, result = await ask(repo, "我家有养什么动物吗")
    assert "两只猫" not in result.public_content
    assert len(repo.memories) == 1


async def test_budget_recall_distinguishes_the_new_limit_from_a_soft_target():
    repo = MemoryPlatformRepository()
    earlier = datetime.now(UTC) - timedelta(minutes=1)
    session, _ = await ask(repo, QUESTION, historical=True, at=earlier)
    await ask(
        repo, "那预算不超过1500元呢？", session=session, historical=True,
        at=earlier + timedelta(seconds=1),
    )
    _, reply = await ask(repo, "你还记得我的预算上限是多少吗？", session=session)
    assert "1500" in reply.public_content
    assert "不超过" in reply.public_content
    assert "左右" not in reply.public_content and "3000" not in reply.public_content
    _, other = await ask(repo, "你还记得我的预算上限是多少吗？")
    assert "1500" not in other.public_content


async def test_simultaneous_conflicting_budgets_ask_instead_of_guessing_from_uuid_order():
    repo = MemoryPlatformRepository()
    tied = datetime.now(UTC) - timedelta(minutes=1)
    session, _ = await ask(repo, QUESTION, historical=True, at=tied)
    await ask(repo, "那预算不超过1500元呢？", session=session, historical=True, at=tied)
    _, reply = await ask(repo, "我的预算是多少？", session=session)
    assert "确认" in reply.public_content
    assert "1500" not in reply.public_content and "3000" not in reply.public_content


async def test_pet_corrections():
    repo = MemoryPlatformRepository()
    await ask(repo, "我家养了两只猫")
    await ask(repo, "我家现在养了三只猫和一只狗")
    _, answer = await ask(repo, "我家养了什么宠物？")
    assert "三只猫和一只狗" in answer.public_content and "两只猫" not in answer.public_content
    await ask(repo, "我家现在不养宠物了")
    _, answer = await ask(repo, "我家有养什么动物吗")
    assert "不养宠物" in answer.public_content and "三只猫" not in answer.public_content


def test_do_not_ignore_other_constraints_or_mix_topics():
    assert household_pick(QUESTION + "充电异常怎么办", CATALOG) is None
    assert household_pick(QUESTION + "只想买绿色", CATALOG) is None
    assert household_pick("我家不大，养了两只猫，预算三千，哪款猫粮合适？", CATALOG) is None
    assert "2999" not in household_pick(QUESTION.replace("三千", "两千"), CATALOG)


async def test_budget_change_respects_new_limit_and_stays_in_session():
    repo = MemoryPlatformRepository()
    session, _ = await ask(repo, QUESTION)
    await ask(repo, "我刚才说的预算是多少？", session=session)
    _, result = await ask(repo, "那预算降到两千呢？", session=session)
    assert "S8-AIR" in result.public_content and "S8-LUNA" not in result.public_content
    assert len(result.citations) == 1


@pytest.mark.parametrize(
    "question", ["那预算改成1500元以内呢？", "预算1500元以下呢？", "预算最多1500元？"]
)
async def test_suffix_or_prefix_budget_limit_resumes_home_selection(question):
    repo = MemoryPlatformRepository()
    # Successive turns may share a clock tick on Windows. The tied-budget
    # case has a separate test and deliberately requires clarification.
    earlier = datetime.now(UTC) - timedelta(minutes=1)
    session, _ = await ask(repo, QUESTION, at=earlier)
    _, result = await ask(repo, question, session=session, at=earlier + timedelta(seconds=1))
    assert "没有参考价在 1500 元以内" in result.public_content
    assert "S8-AIR" not in result.public_content and not result.citations
    _, recall = await ask(repo, "我的预算上限是多少？", session=session)
    assert "不超过 1500 元" in recall.public_content


def test_brush_tangle_gets_care_guidance():
    from backend.app.agent.customer_skills import plan_support

    assert "care" in [skill.key for skill in plan_support("刷子上绕了一圈头发，咋弄？").skills]


@pytest.mark.parametrize(
    "text",
    [
        "我家养了两只猫，不要保存。",
        "我家有两只猫，请别保存这条信息。",
        "我家养了两只猫，请不要存入长期记忆。",
        "我家有两只猫，请勿记录。",
        "我家养了两只猫，这条不用记住。",
        "请不要保存我家养了两只猫这件事。",
        "我家有两只猫，不希望你记住这条。",
        "我家有两只猫，只在这次聊天里用。",
        "我家有两只猫，是我记错了吗？",
        "更正一下，我家养了两只猫，对吗？",
        "请记住，如果我家养了两只猫，哪款好？",
        "请记住，邻居家养了两只猫。",
        "我喜欢绿色，但请不要保存。",
    ],
)
def test_memory_opt_out_or_unconfirmed_fact_is_not_stored(text):
    assert _explicit_memory(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("请记住，我家养了两只猫。", "我家养了两只猫"),
        ("更正一下，我家现在养了三只猫。", "我家养了三只猫"),
        ("纠正一下：我家已经不养宠物了。", "我家现在不养宠物"),
        ("记住，我家有两只猫，预算三千，推荐哪款？", "我家养了两只猫"),
        ("我家养了两只猫，不要推荐带香味的产品。", "我家养了两只猫"),
    ],
)
def test_explicit_pet_corrections_keep_only_the_fact(text, expected):
    assert _explicit_memory(text)[1] == expected


async def test_opt_out_is_not_restored_from_history():
    repo = MemoryPlatformRepository()
    await ask(repo, "我家有两只猫，请别保存这条信息。", historical=True)
    _, answer = await ask(repo, "我家有几只猫？")
    assert "两只猫" not in answer.public_content
    assert not repo.memories


async def test_prefixed_correction_replaces_only_the_owners_current_fact():
    repo = MemoryPlatformRepository()
    await ask(repo, "我家养了两只猫")
    await ask(repo, "我家养了一只狗", owner="second")
    _, corrected = await ask(repo, "更正一下，我家现在养了三只猫。")
    assert "三只猫" in corrected.public_content
    _, mine = await ask(repo, "我家有几只猫？")
    _, theirs = await ask(repo, "我家养了什么宠物？", owner="second")
    assert "三只猫" in mine.public_content and "两只猫" not in mine.public_content
    assert "一只狗" in theirs.public_content and "三只猫" not in theirs.public_content
    assert sum(m.status == "active" for m in repo.memories.values()) == 2
