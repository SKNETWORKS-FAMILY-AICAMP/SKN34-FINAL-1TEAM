"""팀 문맥 입구와 도배 B안 연결만 외부 호출 없이 확인한다."""

import asyncio
import json
import uuid
from datetime import date

from app.agent import llm
from app.agent.schemas import Turn
from app.agent.v3 import context, turn
from app.agent.v3.schemas import GateResult, TurnContext
from app.agent.v3.specialists.dobae import generation, question
from app.agent.v3.specialists.dobae.test_conditional_b import (
    QUESTION,
    interpretation,
)
from app.agent.v3.specialists.dobae.test_conditional_b import (
    generation as generated,
)
from app.agent.v3.specialists.dobae.test_followup import knowledge
from app.config import settings


def test_context_route_keeps_b_generation_and_one_embedding(monkeypatch):
    calls, embeddings = [], []
    monkeypatch.setattr(settings, "agent_context", True)

    async def read(text, history, **kwargs):
        return context.Read(
            text=text, gate=GateResult(route="trade", trades=["dobae"], source="context")
        )

    async def structured(role, schema, messages, **kwargs):
        calls.append(schema)
        if schema is question.QuestionOutput:
            return schema.model_validate(interpretation())
        assert schema is generation.AnswerOutput
        return schema.model_validate(generated())

    async def vectors(text):
        embeddings.append(text)
        return ("care",)

    monkeypatch.setattr(context, "read", read)
    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(
        turn.run_turn(
            QUESTION,
            TurnContext(user_id=uuid.uuid4(), today=date(2026, 12, 4), mode="llm"),
            kb=knowledge(),
            load_vectors=vectors,
        )
    )
    assert calls == [question.QuestionOutput, generation.AnswerOutput]
    assert len(embeddings) == 1
    assert result.source == "context" and result.answer.trace.trades == ["dobae"]
    assert "부드러운 천" in result.answer.plain()


def test_dobae_receives_original_customer_words_and_saved_pair(monkeypatch):
    from dataclasses import replace

    from app.agent.v3.specialists import registered

    original = "그 벽지는 어떻게 닦나요?"
    history = [
        Turn(role="user", text="코팅 벽지예요"),
        Turn(role="assistant", text="확인되지 않은 추정"),
    ]
    seen = []

    async def read(text, past, **kwargs):
        assert past == history
        return context.Read(
            text="코팅 벽지를 닦는 방법이 궁금해요",
            gate=GateResult(route="trade", trades=["dobae"], source="context"),
        )

    async def interpret(text, *, context=""):
        seen.append((text, json.loads(context)))
        return question.Conditions(lookup_text=text)

    monkeypatch.setattr(settings, "agent_context", True)
    monkeypatch.setattr(context, "read", read)
    registry = registered()
    monkeypatch.setattr(
        turn,
        "registered",
        lambda: {**registry, "dobae": replace(registry["dobae"], interpret_question=interpret)},
    )
    asyncio.run(
        turn.run_turn(
            original,
            TurnContext(user_id=uuid.uuid4(), today=date(2026, 12, 4), mode="llm"),
            kb=knowledge(),
            history=history,
        )
    )
    assert seen[0][0] == original
    assert "이전 고객 질문: 코팅 벽지예요" in seen[0][1]["previous"]
    assert "이전 상담 답변: 확인되지 않은 추정" in seen[0][1]["previous"]


def test_team_safety_returns_before_dobae_or_embedding(monkeypatch):
    async def read(text, history, **kwargs):
        return context.Read(
            text=text,
            gate=GateResult(route="trade", trades=["dobae"], source="context"),
            danger=("gas",),
        )

    async def forbidden(*args, **kwargs):
        raise AssertionError("위험 안내에는 도배/임베딩 호출 금지")

    monkeypatch.setattr(settings, "agent_context", True)
    monkeypatch.setattr(context, "read", read)
    monkeypatch.setattr(llm, "structured", forbidden)
    result = asyncio.run(
        turn.run_turn(
            "벽지 작업 중 가스 냄새가 나요",
            TurnContext(user_id=uuid.uuid4(), today=date(2026, 12, 4), mode="llm"),
            kb=knowledge(),
            load_vectors=forbidden,
        )
    )
    assert "가스" in result.answer.plain()
    assert not result.answer.calc and not result.answer.ask
