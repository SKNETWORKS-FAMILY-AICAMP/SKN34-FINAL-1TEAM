"""바닥 상담 시작점.

- 기본 모드(LLM 꺼짐): run_common(규칙 기반 기본 응답)에 실측 때 볼 것을 더해요.
- LLM 모드: turn이 규칙 기반 기본 응답을 만든 뒤 run_llm을 불러 판단 루프(agent_loop)를 돌려요.
  실패하면 None을 돌려주고, turn은 기본 응답을 폴백으로 그대로 써요.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.v3.agent_loop import Result
    from app.agent.v3.answer import KB, Part, Task
    from app.agent.v3.specialists import TradeRunner

SURVEY = "집 상태는 직접 봐야 정확히 알 수 있어요. 실측 때 업체가 {items} 확인해요."


# 깐 뒤 기다리는 날수('며칠 뒤에 가구 놓아요')는 공사 기간이 아니라 자료가 답해요
WAIT = re.compile(
    r"보일러|난방|건조|말려|말리|마르|마를|굳|양생|환기|냄새"
    r"|(?:며칠|얼마|몇\s*일|언제)[^.?!]{0,8}(?:뒤|후|지나|있다|부터)[^.?!]{0,16}(?:밟|걸어|가구|입주|물걸레|왁스|청소)"
)
WORK_DAYS = re.compile(
    r"공사\s*(?:기간|일정)|시공\s*기간|(?:공사|시공|까는|깔)[^.?!]{0,10}(?:며칠|얼마나|몇\s*일)\s*걸"
)


def own_period(task: Task) -> Task:
    """공사 기간을 묻는 말이 아니면 기간 표시를 떼요(기간 고지가 붙고 자료의 기간이 빠지지 않게)."""
    text = task.search_text
    if "period" not in task.policy or not WAIT.search(text) or WORK_DAYS.search(text):
        return task
    return replace(task, policy=[p for p in task.policy if p != "period"])


def run(task: Task, kb: KB, run_common: TradeRunner) -> Part:
    task = own_period(task)
    return with_price(task, with_survey(run_common(task, kb)))


def with_price(task: Task, part: Part) -> Part:
    """금액 질문이면 '도배 · 목공만 계산' 글을 강마루 · 장판 계산 값으로 바꿔요."""
    from app.agent.v3 import templates
    from app.agent.v3.specialists.floor import price
    from app.agent.v3.trades import BY_CODE

    if not price.asked_price(task):
        return part
    return price.apply(task, part, templates.PRICE_KNOWLEDGE.format(ko=BY_CODE["floor"].ko))


def with_survey(part: Part) -> Part:
    """'우리 집 상태' 고지(MY_HOUSE)를 실측 때 업체가 보는 것(spec.survey)까지 말하는 글로 바꿔요."""
    from app.agent.v3 import templates
    from app.agent.v3.trades import BY_CODE

    items = templates.josa(", ".join(BY_CODE["floor"].survey), "을", "를")
    for sec in part.sections:
        for i, x in enumerate(sec.sentences if sec.source == "template" else []):
            if x.text == templates.MY_HOUSE:
                sec.sentences[i] = x.model_copy(update={"text": SURVEY.format(items=items)})
                return part
    return part


async def loop(task: Task, kb: KB, free: Part) -> Result:
    from app.agent.v3 import agent_desk, agent_loop
    from app.agent.v3.specialists.floor import desk

    return await agent_loop.run(task, kb, free, agent_desk.toolbox(desk.FLOOR))


async def run_llm(task: Task, kb: KB, free: Part) -> Part | None:
    from app.agent.v3 import trade_agent
    from app.agent.v3.specialists import registered
    from app.agent.v3.specialists.floor import desk, price

    task = own_period(task)
    tile = registered().get("tile")
    if desk.tile_only(task) and tile is not None and tile.run_llm is not None:
        task = replace(task, trades=["tile", *(t for t in task.trades if t != "tile")])
        return await tile.run_llm(task, kb, trade_agent.run(task, kb))
    if price.asked_price(task) or "period" in task.policy:
        from app.agent.v3 import gate, orchestrator
        from app.agent.v3.policy import policy_of

        # 계산 질문은 고정하고, 기존 분배기가 나눈 별도 기술 물음만 루프에 맡긴다.
        technical = []
        pieces = gate.parts_of(task.text)
        if len(pieces) > 1:
            for text in pieces:
                sub = replace(task, text=text, asked="", policy=policy_of(text))
                if price.asked_price(sub) or "period" in sub.policy:
                    continue
                base = trade_agent.run(sub, kb)
                technical.append((await loop(sub, kb, base)).part or base)
        fixed = [s for s in free.sections if s.source in ("template", "calc")]
        if technical:
            return orchestrator.merge(
                [replace(free, sections=fixed), *technical], kb, asked=task.text
            )
        return free
    return (await loop(task, kb, free)).part


def without(part: Part, text: str) -> Part:
    """그 문장을 뺀 사본. 첫 줄 금액은 답 뒤 고지로 되풀이하지 않게 루프에 넘기지 않아요(원래 몫은 그대로)."""
    if not text:
        return part
    secs = [
        s.model_copy(update={"sentences": [x for x in s.sentences if x.text != text]})
        for s in part.sections
    ]
    return replace(part, sections=secs)
