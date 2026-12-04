"""6번 잔여 보완의 도배 전문 계약과 팀 문맥 입구를 검증한다.

제거된 공통 RequestRouting/Jev 전용 견적 타깃·확률·순서 쌍 계약 및 이전
chat.previous 전송 검사는 백업 02b75dd의 원본에 보존되어 있다.
"""

import pytest
from test_v3_request_routing import routing as _routing

routing = _routing


@pytest.mark.parametrize("continues", [False, True])
@pytest.mark.parametrize("source", ["customer", "assistant"])
def test_previous_trade_requires_customer_and_continuation(monkeypatch, source, continues):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "불을 켜거나 꺼 봐도 같은 자리가 보여요. 사진은 어떻게 찍죠?"
    target = "벽지 이음매가 보여요"
    context = (
        f"이전 고객 질문: {target if source == 'customer' else '어디인지 모르겠어요'}"
        f"\n이전 상담 답변: {target if source == 'assistant' else '위치를 확인해 주세요'}"
    )

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": None,
                "continues_previous": continues,
                "trade_mentions": [{"trade": "dobae", "role": "requested", "quote": target}],
                "intent": {"scope": "construction", "quote": question},
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question, context=context))
    assert conditions.requested_trades == (
        {"dobae"} if source == "customer" and continues else set()
    )


def test_current_trade_exclusion_overrides_previous_request(monkeypatch):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "이번에는 도배는 하지 않고 조명만 교체하려고요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": None,
                "continues_previous": True,
                "trade_mentions": [
                    {"trade": "dobae", "role": "context", "quote": "도배는 하지 않고"},
                    {"trade": "dobae", "role": "requested", "quote": "벽지를 바꾸려고요"},
                    {"trade": "electric", "role": "requested", "quote": "조명만 교체"},
                ],
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(
        interpret_question(
            question, context="이전 고객 질문: 벽지를 바꾸려고요\n이전 상담 답변: 확인해 주세요"
        )
    )
    assert conditions.requested_trades == {"electric"}
    assert conditions.contextual_trades == {"dobae"}


@pytest.mark.parametrize("field", ["one_wall", "ceiling_excluded"])
@pytest.mark.parametrize("scope_trade", [None, "paint", "dobae"])
def test_scope_fact_requires_own_trade(monkeypatch, field, scope_trade):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = (
        "벽 한 면만 도배하고 천장은 빼 주세요."
        if scope_trade == "dobae"
        else "주방 벽 대부분은 도배하고 후드 바로 옆만 칠하려고 해요."
    )

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [
                    {"field": field, "value": True, "quote": question, "scope_trade": scope_trade}
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question))
    if field == "one_wall":
        assert conditions.one_wall is (True if scope_trade == "dobae" else None)
    else:
        assert conditions.ceiling_excluded is (scope_trade == "dobae")


@pytest.mark.parametrize(
    "state", ["included", "bundled", "separate", "optional", "after_visit", "excluded"]
)
def test_vendor_request_uses_saved_line_state_without_quantity(state):
    from app.agent.v3.house import STATE_NOTE, _vendor
    from app.agent.v3.schemas import StandardLineFact

    line = StandardLineFact(key="waste", name="폐기물 처리", state=state)
    first, _ = _vendor("폐기물 비용도 포함인가요?", line, dobae_details=True)
    assert STATE_NOTE[state] in first
    assert "들었어요" not in first
    assert "업체" in first


def test_cited_conclusion_keeps_sentence_reference_without_api_change():
    from test_v3_agent_turn import CTX

    from app.agent.v3 import house
    from app.agent.v3.answer import Task
    from app.agent.v3.schemas import AgentAnswer, Section, Sentence

    sentence = Sentence(text="벽지의 바탕 상태를 확인해 주세요.", cites=["K736"])
    original = AgentAnswer(sections=[Section(sentences=[sentence], source="card", route="trade")])
    result = house.shape(
        original,
        Task(
            text="벽지 바탕을 확인해 주세요",
            route="trade",
            trades=["dobae"],
            policy=[],
            ctx=CTX.model_copy(update={"mode": "llm"}),
        ),
        vendor_request=("바탕 상태를 확인해 주세요.",),
    )
    assert result.plain().count(sentence.text) == 1
    assert any(
        s.text == sentence.text and s.cites == ["K736"]
        for sec in result.sections
        for s in sec.sentences
    )


def test_semantic_evidence_selection_drops_valid_but_unrelated_citation():
    from dataclasses import replace

    from test_v3_agent_turn import CTX
    from v3_kb import repo_kb

    from app.agent.v3 import trade_agent
    from app.agent.v3.answer import Task
    from app.agent.v3.specialists.dobae.question import (
        Conditions,
        EvidenceSelection,
        SearchCondition,
    )
    from app.knowledge import bm25

    text = "벽지 표면은 물걸레 사용 조건과 긁힘 저항을 확인한다."
    unrelated = "벽지의 오염물질 방출량은 실내 공기질 기준에 따른다."
    ix = bm25.build(
        [
            bm25.Chunk("K1", "good", text, trades=("도배",)),
            bm25.Chunk("K2", "other", unrelated, trades=("도배",)),
        ],
        {"good": bm25.Doc(kind="kcs"), "other": bm25.Doc(kind="kcs")},
    )
    question = "벽지의 생활 오염 관리는 어떻게 비교해요?"
    conditions = Conditions(
        lookup_text="벽지 생활 오염 관리",
        requested_trades=frozenset({"dobae"}),
        evidence_reviewed=True,
        evidence_quotes=(EvidenceSelection(ref="K1", quote=text),),
        search_conditions=(
            SearchCondition(
                kind="check",
                quote=question,
                term="관리 조건",
                site_check="물걸레 사용 조건과 긁힘 저항",
            ),
        ),
    )
    kb = replace(repo_kb(), ix=ix, interpretations={("dobae", question): conditions})
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, kb)
    assert {r for sec in part.sections for sent in sec.sentences for r in sent.cites} == {"K1"}
    assert unrelated not in " ".join(s.text for sec in part.sections for s in sec.sentences)
    invalid = replace(conditions, evidence_quotes=(EvidenceSelection(ref="K1", quote=unrelated),))
    rejected = trade_agent.run(task, replace(kb, interpretations={("dobae", question): invalid}))
    assert not any(s.cites for sec in rejected.sections for s in sec.sentences)
    assert "물걸레 사용 조건과 긁힘 저항" in " ".join(
        s.text for sec in rejected.sections for s in sec.sentences
    )


@pytest.mark.parametrize("continues,expected", [(True, True), (False, None)])
def test_previous_customer_facts_require_same_consultation(monkeypatch, continues, expected):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "어디를 확인하면 되나요?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "mold", "value": True, "quote": "곰팡이가 있어요"}],
                "request": {"question": "벽지 상태 확인", "quote": question, "card_indices": []},
                "continues_previous": continues,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(
        interpret_question(
            question,
            context="이전 고객 질문: 벽지에 곰팡이가 있어요.\n이전 상담 답변: 누수일 수도 있어요.",
        )
    )
    assert result.mold is expected
    assert result.observed_moisture is None


def test_previous_ai_answer_is_not_customer_observation(monkeypatch):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "사진을 어떻게 찍죠?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "mold", "value": True, "quote": "곰팡이가 있어요"}],
                "request": {"question": "벽지 사진 확인", "quote": question, "card_indices": []},
                "continues_previous": True,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(
        interpret_question(
            question, context="이전 고객 질문: 벽지 색이 달라요.\n이전 상담 답변: 곰팡이가 있어요."
        )
    )
    assert result.mold is None


def test_reviewed_evidence_is_consumed_for_other_material_comparison():
    from dataclasses import replace

    from test_v3_agent_turn import CTX
    from v3_kb import repo_kb

    from app.agent.v3 import trade_agent
    from app.agent.v3.answer import Task
    from app.agent.v3.specialists.dobae.question import (
        Conditions,
        EvidenceSelection,
        MaterialComparison,
    )
    from app.knowledge import bm25

    body = "종이벽지와 천연벽지는 표면의 질감과 유지관리 조건이 다르므로 제품별 설명을 확인한다."
    ix = bm25.build(
        [bm25.Chunk("K1", "guide", body, trades=("도배",))], {"guide": bm25.Doc(kind="kcs")}
    )
    question = "종이벽지와 천연벽지의 표면 느낌은 뭐가 달라요?"
    conditions = Conditions(
        lookup_text=question,
        evidence_reviewed=True,
        evidence_quotes=(EvidenceSelection(ref="K1", quote=body),),
        comparison=MaterialComparison(
            materials=["종이벽지", "천연벽지"], criteria=["texture"], quote=question
        ),
    )
    kb = replace(repo_kb(), ix=ix, interpretations={("dobae", question): conditions})
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, kb)
    assert any("K1" in sent.cites for sec in part.sections for sent in sec.sentences)


def test_reviewed_quote_does_not_cut_off_negation_to_fit_display_policy():
    from dataclasses import replace

    from v3_kb import repo_kb

    from app.agent.v3.specialists.dobae.question import Conditions, EvidenceSelection
    from app.agent.v3.specialists.dobae.retrieval import selected_quotes
    from app.knowledge import bm25

    body = (
        "벽지 바탕 상태와 작업 조건을 확인하는 절차가 필요하며 " * 6
        + "이 상태에서 바로 시공하지 않는다."
    )
    ix = bm25.build(
        [bm25.Chunk("K1", "spec", body, trades=("도배",))], {"spec": bm25.Doc(kind="kcs")}
    )
    quotes = selected_quotes(
        replace(repo_kb(), ix=ix),
        Conditions(
            evidence_reviewed=True, evidence_quotes=(EvidenceSelection(ref="K1", quote=body),)
        ),
    )
    assert quotes == []


def test_trade_contract_normalizes_only_registered_names():
    from pydantic import ValidationError

    from app.agent.v3.specialists.dobae.question import TradeMention

    assert TradeMention(trade="목공", role="requested", quote="바탕 공사").trade == "mokgong"
    with pytest.raises(ValidationError):
        TradeMention(trade="furniture", role="requested", quote="새 가구")


@pytest.mark.parametrize(
    "question",
    [
        "자세히 보니까 조명을 켜도 꺼도 같은 위치가 보여요. 사진을 어떻게 남기죠?",
        "불을 끈 상태에서도 같은 자리가 보여요. 시공팀에 보낼 사진은 어떻게 준비하죠?",
        "제가 원하는 건 세제로 닦는 게 아니라, 가구가 벽에 닿았을 때 생기는 자국을 줄이는 거예요.",
    ],
)
def test_slotless_followup_reuses_previous_consultation(routing, question):
    from app.agent.schemas import Turn

    first = "벽지 이음매가 조명 아래서 보여요. 사진으로 뭘 확인하죠?"
    history = [
        Turn(role="user", text=first),
        Turn(role="assistant", text="도배 상태를 살펴봐 주세요."),
    ]
    result, dispatched, interpretations = routing(
        question,
        kind="followup",
        standalone=f"벽지 이음매 확인: {question}",
        history=history,
        asks=[(question, "trade", ["dobae"])],
        request={"question": "벽지 상태와 사진 확인", "quote": question},
        extra={"continues_previous": True},
    )
    assert [t.trades for t in dispatched] == [["dobae"]]
    assert len(interpretations) == 1
    assert "벽지 이음매" in interpretations[0]["문맥"]
    assert interpretations[0]["질문"] == question
    assert result.answer.trace.trades == ["dobae"]


def test_new_topic_does_not_inherit_previous_conditions(routing):
    from app.agent.schemas import Turn

    question = "이전 건 됐고, 매입등을 교체하려고요."
    _, dispatched, interpretations = routing(
        question,
        history=[Turn(role="user", text="벽지에 곰팡이가 있어요.")],
        asks=[(question, "trade", ["electric"])],
    )
    assert [t.trades for t in dispatched] == [["electric"]]
    assert interpretations == []


def test_existing_quote_line_uses_server_value(routing):
    question = "표준견적서에서 기존 벽지 철거는 어떻게 들어 있나요?"
    result, dispatched, _ = routing(question, asks=[(question, "quote_explanation", [])])
    assert result.answer.trace.route == "quote_explanation"
    assert not dispatched
    assert [box.ref for box in result.answer.calc] == ["standard.lines.demolish"]


def test_quote_pointer_uses_resolved_context(routing):
    from app.agent.schemas import Turn

    question = "그 항목은 포함인가요?"
    resolved = "표준견적서에서 기존 벽지 철거는 포함인가요?"
    result, dispatched, _ = routing(
        question,
        kind="followup",
        standalone=resolved,
        history=[Turn(role="user", text="기존 벽지 철거에 대해 설명해 주세요.")],
        asks=[(resolved, "quote_explanation", [])],
    )
    assert not dispatched
    assert [box.ref for box in result.answer.calc] == ["standard.lines.demolish"]


def test_chat_service_reads_owned_history_and_dobae_masks_recent_pair(monkeypatch):
    import asyncio
    import uuid
    from datetime import date
    from types import SimpleNamespace

    from v3_kb import repo_index

    from app.agent.v3 import turn
    from app.agent.v3.schemas import AgentAnswer
    from app.chat import repository, service
    from app.chat.schemas import AiTurnIn
    from app.config import settings
    from app.knowledge import service as knowledge

    owner, cid = uuid.uuid4(), uuid.uuid4()
    owned, captured = [], []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def get_owned(s, uid, chat_id):
        assert uid == owner and chat_id == cid
        owned.append(chat_id)
        return SimpleNamespace(id=cid, rev=2, waiting=None, memo=[], project_id=None)

    async def recent(s, chat_id, limit):
        assert owned == [chat_id] and limit == 2
        return [
            SimpleNamespace(role="user", text="벽지 사진 문의 010-1234-5678"),
            SimpleNamespace(role="assistant", text="이음매를 확인해 주세요."),
        ]

    async def index(s):
        return repo_index(), []

    async def get_json(key):
        return None

    async def set_json(*args):
        pass

    async def run(text, ctx, **kwargs):
        captured.append(turn._previous_pair(kwargs["history"]))
        return SimpleNamespace(answer=AgentAnswer(failed=True))

    monkeypatch.setattr("app.db.SessionLocal", Session)
    monkeypatch.setattr(repository, "get_owned", get_owned)
    monkeypatch.setattr(service, "mode", lambda: "llm")
    monkeypatch.setattr(service, "_get_json", get_json)
    monkeypatch.setattr(service, "_set_json", set_json)
    monkeypatch.setattr(repository, "recent_messages", recent)
    monkeypatch.setattr(knowledge, "index_with_versions", index)
    monkeypatch.setattr(turn, "run_turn", run)
    monkeypatch.setattr(settings, "agent_context", True)
    asyncio.run(
        service._answer(
            SimpleNamespace(id=owner),
            AiTurnIn(client_key="test-history", text="조명을 꺼도 보여요", chat_id=cid),
            date(2026, 12, 3),
        )
    )
    assert len(captured) == 1
    assert "010-1234-5678" not in captured[0]
    assert "벽지 사진" in captured[0]
