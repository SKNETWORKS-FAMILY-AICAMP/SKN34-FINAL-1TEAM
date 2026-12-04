"""팀 문맥 입구에서 공종·견적·일정의 담당 연결을 확인한다.

삭제된 RequestRouting/Jev 계약(확률·근거 문구·quote_target)은 백업 02b75dd의
이 파일에 보존되어 있다. 새 Reading 계약은 해당 필드를 제공하지 않는다.
"""

import asyncio
import json

import pytest
from test_v3_agent_turn import CTX, FACTS
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import context, llm_mode, orchestrator
from app.agent.v3.turn import run_turn


@pytest.fixture
def routing(monkeypatch):
    def run(
        question,
        *,
        asks,
        kind="new",
        standalone=None,
        history=(),
        request=None,
        extra=None,
        roles=None,
    ):
        dispatched, interpretations = [], []
        real_trade = orchestrator.AGENTS["trade"]

        def trade(task, kb):
            dispatched.append(task)
            return real_trade(task, kb)

        async def structured(role, schema, messages):
            if schema is context.Reading:
                return context.Reading(
                    kind=kind,
                    social="none",
                    danger=[],
                    standalone=standalone or question,
                    asks=[
                        context.Ask(text=text, route=route, trades=trades)
                        for text, route, trades in asks
                    ],
                    brief=[],
                )
            if schema.__name__ != "QuestionOutput":
                raise llm.LLMError("시험: 외부 호출 없음")
            data = json.loads(messages[-1][1])
            interpretations.append(data)
            return schema.model_validate(
                {
                    "facts": [],
                    "request": {"card_indices": [], **request} if request else None,
                    "trade_mentions": [
                        {"trade": code, "role": value, "quote": question}
                        for code, value in (roles or {}).items()
                    ],
                    **(extra or {}),
                }
            )

        async def rewrite(*args, **kwargs):
            return None, []

        monkeypatch.setitem(orchestrator.AGENTS, "trade", trade)
        monkeypatch.setattr(llm.settings, "agent_context", True)
        monkeypatch.setattr(llm, "structured", structured)
        monkeypatch.setattr(llm_mode, "rewrite", rewrite)
        result = asyncio.run(
            run_turn(
                question,
                CTX.model_copy(update={"mode": "llm", "view": "vendors"}),
                kb=repo_kb(),
                facts=FACTS,
                history=list(history),
            )
        )
        return result, dispatched, interpretations

    return run


@pytest.mark.parametrize(
    "question,trade",
    [
        ("타일 위에 벽지를 붙일 수 있나요?", "dobae"),
        ("매입등과 벽지 중 조명만 새로 바꿀 거예요.", "electric"),
        ("벽지는 남겨 두고 타일 줄눈을 확인하고 싶어요.", "tile"),
        ("붙박이장을 유지한 채 벽지만 새로 바를 거예요.", "dobae"),
        ("중고 가구 옆 벽지만 새로 도배하려고 해요.", "dobae"),
        ("주방 벽지를 그대로 두고 싱크대를 바꿔요.", "kitchen"),
    ],
)
def test_confirmed_context_routes_only_requested_trade(routing, question, trade):
    result, dispatched, interpretations = routing(
        question,
        asks=[(question, "trade", [trade])],
        request={"question": question, "quote": question},
    )
    assert result.source == "context"
    assert result.answer.trace.trades == [trade]
    assert [t.trades for t in dispatched] == [[trade]]
    assert len(interpretations) == (1 if trade == "dobae" else 0)
    if interpretations:
        assert interpretations[0]["질문"] == question


@pytest.mark.parametrize(
    "question",
    [
        "쓰고 남은 벽지를 미개봉이라고 중고로 판매하는 글을 써 주세요.",
        "벽지에 관한 판매 글을 작성해 주세요. 공사를 할 건 아니에요.",
    ],
)
def test_sale_request_does_not_dispatch_construction_handler(routing, question):
    result, dispatched, interpretations = routing(question, asks=[(question, "out_of_scope", [])])
    assert result.answer.trace.route == "out_of_scope"
    assert not dispatched and not interpretations


def test_context_split_keeps_three_handler_limit(routing):
    question = "벽지 도배와 창호 교체와 목공과 바닥 시공을 함께 진행해요."
    result, dispatched, _ = routing(
        question,
        asks=[(question, "trade", ["dobae", "window", "mokgong", "floor"])],
        request={"question": question, "quote": question},
    )
    assert len(dispatched) == 3
    assert len({t.trades[0] for t in dispatched}) == 3
    assert len(result.answer.trace.parts) == 3


def test_context_split_does_not_reclassify_confirmed_dobae(routing):
    question = "벽지와 몰딩을 새로 하고 작업 경계를 확인해 주세요."
    result, dispatched, interpretations = routing(
        question,
        asks=[(question, "trade", ["dobae", "mokgong"])],
        roles={"dobae": "requested", "mokgong": "context"},
        request={"question": question, "quote": question},
    )
    assert {tuple(t.trades) for t in dispatched} == {("dobae",), ("mokgong",)}
    assert len(interpretations) == 1
    assert set(result.answer.trace.parts) == {"trade:dobae", "trade:mokgong"}


def test_common_context_preserves_quote_and_schedule_handlers(routing):
    question = "표준견적서 합계 그리고 공사 일정을 설명해 주세요."
    result, dispatched, interpretations = routing(
        question,
        asks=[
            ("표준견적서 합계", "quote_explanation", []),
            ("공사 일정", "schedule", []),
        ],
    )
    assert result.answer.trace.route == "multi"
    assert set(result.answer.trace.parts) == {"quote_explanation:-", "schedule:-"}
    assert not dispatched and not interpretations


def test_trade_and_project_schedule_both_survive_context_split(routing):
    question = "벽지 이음매를 확인하는 방법과 이 집 공사 일정을 설명해 주세요."
    result, dispatched, interpretations = routing(
        question,
        asks=[
            ("벽지 이음매를 확인하는 방법", "trade", ["dobae"]),
            ("이 집 공사 일정", "schedule", []),
        ],
        request={"question": "벽지 이음매 확인", "quote": "벽지 이음매"},
    )
    assert set(result.answer.trace.parts) == {"trade:dobae", "schedule:-"}
    assert [t.trades for t in dispatched] == [["dobae"]]
    assert len(interpretations) == 1
