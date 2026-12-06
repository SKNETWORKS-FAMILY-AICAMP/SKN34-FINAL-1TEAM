"""발표 안전성 직접 영향 경로. 네트워크 · DB를 쓰지 않는 무료 대역 검사."""

import asyncio
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import agent_loop, agent_verify, check, context, dispatch, templates, turn
from app.agent.v3.answer import plan_lines
from app.agent.v3.schemas import (
    AgentAnswer,
    PlanBlockFact,
    PlanFacts,
    ProjectFacts,
    Section,
    Sentence,
    TurnContext,
)
from app.agent.v3.specialists import Specialist
from app.agent.v3.specialists.mokgong import agent as wood
from app.chat import service
from app.chat.schemas import AiTurnIn
from app.config import settings

CTX = TurnContext(user_id=uuid.uuid4(), mode="llm", today=date(2026, 12, 6))
PLAN = PlanFacts(
    start=date(2026, 12, 7),
    end=date(2026, 12, 10),
    work_days=4,
    blocks=[
        PlanBlockFact(
            trade="floor", ko="바닥", start=date(2026, 12, 8), end=date(2026, 12, 9), days=2
        )
    ],
)
FACTS = ProjectFacts(area_m2=84.9, area_basis="supply", plan=PLAN)
KB = repo_kb()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("실제 모델 호출 금지")

    for name in ("structured", "chat_tools", "embed_query"):
        monkeypatch.setattr(llm, name, forbidden)


@pytest.mark.parametrize(
    "text,first",
    [
        ("전체 공사 기간은 며칠이에요?", "전체 공사 기간은 일하는 날로 4일"),
        ("마루 공사는 며칠 걸려요?", "바닥은 일하는 날로 2일"),
        ("바닥 시공 기간 알려주세요", "바닥은 일하는 날로 2일"),
    ],
)
def test_period_before_context_has_no_llm_or_money(text, first, monkeypatch):
    monkeypatch.setattr(settings, "agent_context", True)

    async def forbidden(*args, **kwargs):
        pytest.fail("명확한 기간은 문맥 해석도 하지 않는다")

    monkeypatch.setattr(context, "read", forbidden)
    result = asyncio.run(turn.run_turn(text, CTX, kb=KB, facts=FACTS)).answer
    assert result.sections[0].sentences[0].text.startswith(first)
    assert all(c.amount is None for c in result.calc)


def test_missing_days_and_multiple_blocks_are_not_summed():
    duplicate = PLAN.blocks[0].model_copy(update={"days": 3})
    for blocks in ([PLAN.blocks[0].model_copy(update={"days": None})], [*PLAN.blocks, duplicate]):
        facts = FACTS.model_copy(update={"plan": PLAN.model_copy(update={"blocks": blocks})})
        lines = plan_lines(facts, "floor", days=True)
        assert "작업 일수를 확인하지 못했어요" in lines[0]
        assert "5일" not in " ".join(lines)


@pytest.mark.parametrize(
    "text",
    [
        "공사 정보를 유지할게요.",
        "요청은 취소하지 않을게요.",
        "제가 변경해 드릴게요.",
        "취소했어요.",
        "취소 안 할게요.",
        "저장하지 않았어요.",
        "정보는 그대로 둘게요.",
        "업체에 보내 드렸어요.",
    ],
)
def test_actions_precede_negative_exception_and_no_claim(text):
    assert agent_verify.blocked(text)
    sec = Section(sentences=[Sentence(text=text)], source="llm", route="trade")
    kept, _, _ = agent_loop.ground(sec, KB, None, "공사 정보", judged={text: "no_claim"})
    assert kept is None
    out = check.final(AgentAnswer(sections=[sec]))
    assert out.sections[0].sentences[0].text == check.ACTION_LIMIT
    assert not out.failed


@pytest.mark.parametrize(
    "text",
    [
        "공정표 화면에서 직접 변경해 주세요.",
        "업체에 '일정을 변경해 주세요'라고 요청해 보세요.",
        "업체에 '이번 요청은 취소할게요'라고 보내세요.",
        "말씀하신 건 기억해 둘게요.",
        "이 대화로 공사 정보를 변경할 수 없어요.",
    ],
)
def test_user_guidance_and_real_memo_are_preserved(text):
    assert not check.action_claim(text)
    out = check.final(AgentAnswer(sections=[templates.section([text])]))
    assert out.sections[0].sentences[0].text == text


def test_actions_in_caution_and_tip_are_removed():
    sec = templates.section(["공정표 화면을 확인해 주세요."])
    sec.caution = Sentence(text="공사 정보를 유지할게요.")
    sec.tip = Sentence(text="요청은 취소하지 않을게요.")
    out = check.final(AgentAnswer(sections=[sec]))
    assert out.sections[0].caution is None and out.sections[0].tip is None


@pytest.mark.parametrize(
    "stage", ["context", "embedding", "interpret", "rewrite", "verify", "single", "multi", "wood"]
)
def test_one_deadline_cancels_every_stage_without_later_calls(stage, monkeypatch):
    stopped = []
    started = []
    deadline = None

    async def slow(*args, **kwargs):
        started.append(stage)
        try:
            if stage == "multi" and len(started) == 2:
                # 두 담당이 시작된 뒤 같은 턴 마감을 만료시켜 준비 시간과 취소 검사를 분리한다.
                deadline.reschedule(asyncio.get_running_loop().time())
            await asyncio.sleep(10)
        finally:
            stopped.append(stage)

    monkeypatch.setattr(turn, "TURN_SECONDS", 0.02)
    if stage == "multi":
        real_timeout_at = asyncio.timeout_at

        def capture_deadline(until):
            nonlocal deadline
            deadline = real_timeout_at(until)
            return deadline

        monkeypatch.setattr(turn, "TURN_SECONDS", 5)
        monkeypatch.setattr(asyncio, "timeout_at", capture_deadline)
    monkeypatch.setattr(settings, "agent_context", stage == "context")
    if stage == "context":
        monkeypatch.setattr(context, "read", slow)
    elif stage == "embedding":
        monkeypatch.setattr(turn, "_prepare_search", slow)
    elif stage == "interpret":
        monkeypatch.setattr(turn, "_interpret", slow)
    elif stage == "rewrite":
        monkeypatch.setattr(turn, "registered", dict)
        monkeypatch.setattr(turn, "_llm", slow)
    elif stage == "verify":

        async def answer(*args, **kwargs):
            return {
                "text": '{"sentences":[{"text":"업체에 바탕 상태를 확인해 보세요.","cites":[]}]}',
                "tool_calls": [],
            }

        monkeypatch.setattr(llm, "chat_tools", answer)
        monkeypatch.setattr(agent_verify, "judge", slow)
    elif stage == "wood":
        monkeypatch.setattr(settings, "llm_live", True)
        monkeypatch.setattr(
            wood, "_request_for_task", lambda task: SimpleNamespace(assigned_question=task.text)
        )
        monkeypatch.setattr(wood, "_common_answer_approved", lambda *args: False)
        monkeypatch.setattr(wood, "_run_assigned", slow)
    else:
        specialist = Specialist(run_llm=slow)
        monkeypatch.setattr(turn, "registered", lambda: {"floor": specialist, "dobae": specialist})
        monkeypatch.setattr(dispatch, "_loop_of", lambda task: specialist)

    async def scenario():
        q = "목공 천장은 어떻게 해요?" if stage == "wood" else "마루는 어떻게 골라요?"
        if stage == "multi":
            q = "마루는 어떻게 골라요? 도배는 어떻게 준비해요?"
        result = await turn.run_turn(
            q, CTX, kb=KB, facts=FACTS, load_vectors=slow if stage == "embedding" else None
        )
        assert result.answer.failed and result.waiting is None
        assert result.answer.unknown == [turn.FAILED_TEXT]
        assert not result.answer.sections
        await asyncio.sleep(0)
        assert stopped
        if stage == "multi":
            assert len(started) == len(stopped) == 2

    asyncio.run(scenario())


def test_external_cancel_is_not_a_success(monkeypatch):
    monkeypatch.setattr(settings, "agent_context", True)

    async def slow(*args, **kwargs):
        await asyncio.sleep(10)

    monkeypatch.setattr(context, "read", slow)

    async def scenario():
        task = asyncio.create_task(turn.run_turn("마루 질문", CTX, kb=KB))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_lock_release_survives_another_cancel_and_next_turn(monkeypatch):
    import app.queue

    state = {"locked": False}

    class Lock:
        async def acquire(self, **kwargs):
            if state["locked"]:
                return False
            state["locked"] = True
            return True

        async def do_release(self, owner):
            await asyncio.sleep(0.02)
            state["locked"] = False

    monkeypatch.setattr(app.queue.redis, "lock", lambda *args, **kwargs: Lock())
    body = AiTurnIn(client_key=uuid.uuid4().hex, text="질문", context={})

    async def scenario():
        async def request():
            async with service._one_turn(CTX.user_id, body):
                await asyncio.sleep(10)

        task = asyncio.create_task(request())
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0.005)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with service._one_turn(CTX.user_id, body):
            assert state["locked"]
        assert not state["locked"]

    asyncio.run(scenario())


@pytest.mark.parametrize("basis", ["supply", "exclusive"])
def test_price_uses_fact_area_and_never_accepts_same_amount_for_another_area(basis, monkeypatch):
    from test_v3_floor_price import OWN, _task

    from app.agent.v3 import trade_agent
    from app.agent.v3.specialists.floor import agent as floor_agent

    facts = OWN.model_copy(update={"area_basis": basis})
    task = _task("공급 25.7평 강마루 얼마예요?", facts=facts)
    free = trade_agent.run(task, KB)

    async def wrong(*args):
        pytest.fail("다른 면적의 같은 금액을 말할 수 있는 생성 경로에 들어가면 안 된다")

    monkeypatch.setattr(floor_agent, "loop", wrong)
    part = asyncio.run(floor_agent.run_llm(task, KB, free))
    first = part.sections[0].sentences[0].text
    assert ("공급 84.9㎡" if basis == "supply" else "전용 84.9㎡") in first
    assert "460만 9,000원" in first
    assert "25.7평" not in first


def test_mixed_price_keeps_the_technical_subtask(monkeypatch):
    from test_v3_floor_price import OWN, _task

    from app.agent.v3 import trade_agent
    from app.agent.v3.answer import Part
    from app.agent.v3.specialists.floor import agent as floor_agent

    seen = []

    async def technical(task, kb, free):
        seen.append(task.text)
        part = Part(route="trade", trade="floor")
        part.sections = [
            templates.section(
                ["바탕 상태는 실측 때 업체가 확인해요."], route="trade", trade="floor"
            )
        ]
        return SimpleNamespace(part=part)

    monkeypatch.setattr(floor_agent, "loop", technical)
    task = _task("강마루 얼마예요? 그리고 바탕은 어떻게 준비해요?", facts=OWN)
    part = asyncio.run(floor_agent.run_llm(task, KB, trade_agent.run(task, KB)))
    said = " ".join(x.text for s in part.sections for x in s.sentences)
    assert seen and all("얼마" not in text for text in seen)
    assert "460만 9,000원" in said and "바탕 상태" in said


def test_drying_is_not_construction_duration(monkeypatch):
    from test_v3_floor_price import _task

    from app.agent.v3.answer import Part
    from app.agent.v3.specialists.floor import agent as floor_agent

    seen = []

    async def drying(task, kb, free):
        seen.append(task.policy)
        return SimpleNamespace(part=Part(route="trade", trade="floor"))

    monkeypatch.setattr(floor_agent, "loop", drying)
    task = _task("장판 깔고 며칠 뒤 가구를 놓아요?")
    asyncio.run(floor_agent.run_llm(task, KB, Part(route="trade", trade="floor")))
    assert seen and "period" not in seen[0]


def test_cancellation_while_acquiring_releases_only_its_own_token(monkeypatch):
    import app.queue

    state = {"owner": None}

    class Lock:
        async def acquire(self, *, token):
            state["owner"] = token
            await asyncio.sleep(10)

        async def do_release(self, owner):
            if state["owner"] == owner:
                state["owner"] = None

    monkeypatch.setattr(app.queue.redis, "lock", lambda *args, **kwargs: Lock())

    async def scenario():
        async def request():
            async with service._one_turn(
                CTX.user_id, AiTurnIn(client_key="cancel-acquire", text="질문", context={})
            ):
                pytest.fail("획득 중 취소한 요청은 실행하지 않는다")

        task = asyncio.create_task(request())
        await asyncio.sleep(0)
        assert state["owner"] is not None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert state["owner"] is None

    asyncio.run(scenario())


def test_final_keeps_a_valid_lead_after_house_shaping():
    answer = check.final(AgentAnswer(lead="바탕 상태는 실측 때 업체가 확인해요."))
    assert answer.lead and not answer.failed


def test_final_preserves_sources_after_house_moves_the_only_sentence():
    from app.agent.v3 import house
    from app.agent.v3.answer import Task

    sec = templates.section(["바탕 상태는 실측 때 확인해요."], route="trade", trade="floor")
    sec.source = "llm"
    sec.sources = [{"ref": "K1", "title": "바탕 확인"}]
    task = Task(text="마루 바탕은요?", route="trade", trades=["floor"], policy=[], ctx=CTX)
    shaped = house.shape(
        AgentAnswer(sections=[sec]), task, "floor", vendor_request=("바탕을 확인해 주세요.",)
    )
    answer = check.final(shaped)
    assert answer.lead == shaped.lead and not answer.failed
    assert answer.sections[0].sources == sec.sources
    assert not answer.sections[0].sentences


def test_final_drops_sources_of_a_blocked_sentence():
    sec = templates.section(["업체에 보내 드렸어요."], route="trade", trade="floor")
    sec.sources = [{"ref": "K1", "title": "바탕 확인"}]
    answer = check.final(AgentAnswer(lead="바탕 상태를 확인해 주세요.", sections=[sec]))
    assert answer.lead and not answer.sections


def test_final_preserves_customer_photo_request_but_blocks_ai_promise():
    request = (
        "곰팡이가 왜 그런지 원인부터 확인해 주실 수 있을까요? 그 자리 사진을 먼저 보내 드릴게요."
    )
    sec = templates.section(["업체에 보내 드렸어요."])
    answer = check.final(AgentAnswer(sections=[sec], vendor=[request]))
    assert answer.vendor == [request]
    assert answer.sections[0].sentences[0].text == check.ACTION_LIMIT


@pytest.mark.parametrize("name", ["caution", "tip"])
def test_final_preserves_checked_notice_after_house_moves_the_only_sentence(name):
    from app.agent.v3 import house
    from app.agent.v3.answer import Task

    notice = Sentence(text="전선은 직접 만지지 말고 전문 업체에 확인해 주세요.")
    sec = templates.section(["바탕 상태는 실측 때 확인해요."], route="trade", trade="floor")
    setattr(sec, name, notice)
    task = Task(text="마루 바탕은요?", route="trade", trades=["floor"], policy=[], ctx=CTX)
    shaped = house.shape(
        AgentAnswer(sections=[sec]), task, "floor", vendor_request=("바탕을 확인해 주세요.",)
    )
    assert shaped.lead and not shaped.sections[0].sentences
    answer = check.final(shaped)
    assert not answer.failed and answer.lead == shaped.lead
    assert getattr(answer.sections[0], name) == notice


@pytest.mark.parametrize("name", ["caution", "tip"])
def test_final_still_removes_false_promises_from_notice_only_sections(name):
    sec = templates.section([], route="trade", trade="floor")
    setattr(sec, name, Sentence(text="공사 정보를 변경해 드릴게요."))
    answer = check.final(AgentAnswer(lead="실측 때 업체에 확인해 주세요.", sections=[sec]))
    assert not answer.failed and not answer.sections


def test_period_followup_uses_history_instead_of_the_whole_plan(monkeypatch):
    from app.agent.schemas import Turn
    from app.agent.v3.schemas import GateResult

    monkeypatch.setattr(settings, "agent_context", True)
    history = [Turn(role="user", text="마루 공사에 대해 알려주세요.")]
    seen = []

    async def read(text, past, **kwargs):
        seen.append((text, past))
        return context.Read(
            "마루 공사 기간은 며칠이에요?",
            GateResult(route="schedule", trades=["floor"], source="context"),
        )

    monkeypatch.setattr(context, "read", read)
    answer = asyncio.run(
        turn.run_turn("며칠 걸려요?", CTX, kb=KB, facts=FACTS, history=history)
    ).answer
    assert seen == [("며칠 걸려요?", history)]
    assert answer.sections[0].sentences[0].text.startswith("바닥은 일하는 날로 2일")
    assert "전체 공사 기간" not in answer.plain()
