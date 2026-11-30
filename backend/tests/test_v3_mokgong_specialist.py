from __future__ import annotations

import asyncio
import threading
from datetime import date
from uuid import uuid4

import pytest
from pydantic import SecretStr
from v3_kb import repo_kb

from app.agent.v3 import orchestrator, trade_agent, turn
from app.agent.v3.answer import Part, Task
from app.agent.v3.schemas import Button, Section, Sentence, TurnContext
from app.agent.v3.specialists import registered
from app.agent.v3.specialists.mokgong import agent
from app.agent.v3.specialists.mokgong.engine import subordinate
from app.agent.v3.specialists.mokgong.engine.schemas import Claim
from app.agent.v3.specialists.mokgong.engine.subordinate import (
    WoodAssignedRequest,
    WoodSourceCitation,
    WoodSubordinateOutput,
)
from app.agent.v3.turn import run_turn
from app.config import settings

QUESTION = "목공 자재를 고를 때 무엇을 확인해야 하나요?"


def _context(*, mode: str = "llm") -> TurnContext:
    return TurnContext(user_id=uuid4(), today=date(2026, 11, 30), mode=mode)


def _task(*, mode: str = "llm", policy: list[str] | None = None) -> Task:
    return Task(
        text="몰딩 바꾸고 순서가 어떻게 돼요?",
        route="trade",
        trades=["mokgong"],
        policy=policy or [],
        ctx=_context(mode=mode),
        asked="몰딩 바꾸고 도배도 새로 하려는데 순서가 어떻게 돼요?",
    )


def test_real_orchestrator_trade_agent_reaches_registered_wood_run_assigned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """실제 orchestrator와 trade_agent가 등록된 목공 agent로 전달한다."""
    task = Task(
        text=QUESTION,
        route="trade",
        trades=["mokgong"],
        policy=[],
        ctx=_context(),
    )
    kb = repo_kb()
    reached: list[WoodAssignedRequest] = []
    monkeypatch.setattr(settings, "llm_live", True)

    async def run_assigned_spy(request: WoodAssignedRequest) -> Part:
        reached.append(request)
        section = Section(
            title="[목공]",
            source="llm",
            route="trade",
            trade="mokgong",
            sentences=[Sentence(text="검토된 목공 답변입니다.")],
        )
        return Part(route="trade", trade="mokgong", sections=[section])

    monkeypatch.setattr(agent, "_run_assigned", run_assigned_spy)

    assert orchestrator.AGENTS["trade"] is trade_agent.run
    assert registered()["mokgong"].run is agent.run
    part, names, failed = orchestrator.run(task, kb, tasks=[task])

    assert len(reached) == 1
    assert reached[0].assigned_trade == "mokgong"
    assert reached[0].root_question == QUESTION
    assert reached[0].assigned_question == QUESTION
    assert part.sections[0].sentences[0].text == "검토된 목공 답변입니다."
    assert names == ["trade:mokgong"]
    assert failed == 0


def test_run_turn_offloads_real_registered_adapter_and_preserves_reviewed_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """실제 등록 경로를 작업 스레드에서 실행하고 검토된 답을 다시 쓰지 않는다."""
    question = "목공 걸레받이 자재를 고를 때 무엇을 확인해야 하나요?"
    kb = repo_kb()
    main_thread = threading.get_ident()
    runtime_threads: list[int] = []
    engine_threads: list[int] = []
    prepared_requests: list[WoodAssignedRequest] = []
    rewrite_calls: list[object] = []
    prepared = object()
    runtime_kb = object()
    runtime_model = object()
    runtime_search = object()
    runtime_options = object()
    runtime = agent._Runtime(
        kb=runtime_kb,
        model=runtime_model,
        search=runtime_search,
        options=runtime_options,
    )

    def build_runtime_stub():
        runtime_threads.append(threading.get_ident())
        return runtime

    claim_text = "목공 자재는 사용 위치와 바탕 상태에 맞춰 골라야 합니다."
    evidence_id = "claim:mokgong.prep.base-condition@1:answer:0"
    notice = "제품별 성능과 현장 조건은 제조사 자료와 실측으로 확인하세요."
    output = WoodSubordinateOutput(
        status="partial",
        answer=f"{claim_text} [근거 1]\n\n{notice}",
        claims=[
            Claim(
                subquestion_id="q1",
                text=claim_text,
                evidence_ids=[evidence_id],
                applicability="목공 자재 선택 전 확인",
                status="answered",
            )
        ],
        sources=[
            WoodSourceCitation(
                id=evidence_id,
                stable_rid="card:mokgong.prep.base-condition@1:answer:0",
                title="목공 바탕 상태 확인",
                edition="2026",
                section="시공 전 확인",
                source_type="reviewed_claim",
                authority="검토 카드",
                applicability="목공 자재 선택 전 확인",
            )
        ],
        clarification="",
        state_proposal=None,
        notices=[notice],
    )

    monkeypatch.setattr(settings, "llm_live", True)
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("offline-test-placeholder"))
    monkeypatch.setattr(settings, "jev_enabled", False)

    async def prepare_stub(request, *, model, options):
        assert model is runtime_model
        assert options is runtime_options
        engine_threads.append(threading.get_ident())
        prepared_requests.append(request)
        return prepared

    async def consult_stub(received_prepared, *, kb, model, search, options):
        assert received_prepared is prepared
        assert kb is runtime_kb
        assert model is runtime_model
        assert search is runtime_search
        assert options is runtime_options
        engine_threads.append(threading.get_ident())
        return output

    async def unexpected_rewrite(*args, **kwargs):
        rewrite_calls.append((args, kwargs))
        raise AssertionError("검토가 끝난 목공 답변은 다시 쓰면 안 됩니다")

    monkeypatch.setattr(agent, "_build_runtime", build_runtime_stub)
    monkeypatch.setattr(subordinate, "prepare_assigned_wood", prepare_stub)
    monkeypatch.setattr(subordinate, "consult_assigned_wood", consult_stub)
    monkeypatch.setattr(turn.llm_mode, "rewrite", unexpected_rewrite)

    assert orchestrator.AGENTS["trade"] is trade_agent.run
    assert registered()["mokgong"].run is agent.run

    result = asyncio.run(
        run_turn(
            question,
            _context(),
            kb=kb,
            button=Button(route="trade", trade="mokgong"),
        )
    )

    assert len(prepared_requests) == 1
    assert prepared_requests[0].assigned_trade == "mokgong"
    assert prepared_requests[0].assigned_question == question
    assert len(runtime_threads) == 1
    assert runtime_threads[0] != main_thread
    assert engine_threads and all(thread_id == runtime_threads[0] for thread_id in engine_threads)
    assert rewrite_calls == []
    assert len(result.answer.sections) == 1
    section = result.answer.sections[0]
    assert section.source == "llm"
    assert section.trade == "mokgong"
    assert [sentence.text for sentence in section.sentences] == [
        f"{claim_text} [근거 1]",
        notice,
    ]
    assert section.sentences[0].cites == [evidence_id]
    assert section.sentences[1].cites == []
    assert section.sources[0]["ref"] == evidence_id
    assert section.sources[0]["applicability"] == "목공 자재 선택 전 확인"
    assert result.answer.trace.chunks == [evidence_id]
    assert result.answer.vendor == []


def test_request_adapter_preserves_original_root_offsets() -> None:
    request = agent._request_for_task(_task())

    assert request.assigned_trade == "mokgong"
    assert request.root_question == "몰딩 바꾸고 도배도 새로 하려는데 순서가 어떻게 돼요?"
    assert [span.quote for span in request.request_spans] == [
        "몰딩 바꾸고",
        "순서가 어떻게 돼요?",
    ]
    for span in request.request_spans:
        assert request.root_question[span.start_offset : span.end_offset] == span.quote
    assert request.assigned_question == "몰딩 바꾸고\n순서가 어떻게 돼요?"


def test_free_mode_delegates_without_building_paid_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    task = _task(mode="free")
    expected = Part(route="trade", trade="mokgong")
    calls: list[tuple[Task, object]] = []

    def forbidden_runtime():
        raise AssertionError("free mode must not build a paid runtime")

    def common(received_task: Task, received_kb: object) -> Part:
        calls.append((received_task, received_kb))
        return expected

    monkeypatch.setattr(agent, "_build_runtime", forbidden_runtime)

    actual = agent.run(task, None, common)

    assert actual is expected
    assert calls == [(task, None)]


@pytest.mark.parametrize("flag", ["price", "period"])
def test_price_and_period_delegate_to_common_policy(flag: str) -> None:
    task = _task(mode="llm", policy=[flag])
    expected = Part(route="trade", trade="mokgong")
    calls: list[Task] = []

    def common(received_task: Task, _kb: object) -> Part:
        calls.append(received_task)
        return expected

    actual = agent.run(task, None, common)

    assert actual is expected
    assert calls == [task]


def test_public_part_preserves_claim_citation_source_and_notice() -> None:
    claim_text = "몰딩 규격은 현장 치수를 확인한 뒤 정해야 합니다."
    citation_id = "claim:mokgong.prep.base-condition@1:answer:0"
    notice = "습기와 들뜸 여부를 실측 때 확인하세요."
    output = WoodSubordinateOutput(
        status="partial",
        answer=f"{claim_text} [근거 1]\n\n{notice}",
        claims=[
            Claim(
                subquestion_id="q1",
                text=claim_text,
                evidence_ids=[citation_id],
                applicability="현장 치수 확인",
                status="answered",
            )
        ],
        sources=[
            WoodSourceCitation(
                id=citation_id,
                stable_rid="card:mokgong.prep.base-condition@1:answer:0",
                title="목공 바탕 상태 확인",
                edition="2026",
                section="시공 전 확인",
                source_type="reviewed_claim",
                authority="검토 카드",
                applicability="목공 바탕 상태",
            )
        ],
        clarification="",
        state_proposal=None,
        notices=[notice],
    )

    part = agent._public_part(output)

    assert len(part.sections) == 1
    section = part.sections[0]
    assert section.source == "llm"
    assert section.trade == "mokgong"
    assert [sentence.text for sentence in section.sentences] == [
        f"{claim_text} [근거 1]",
        notice,
    ]
    assert section.sentences[0].cites == [citation_id]
    assert section.sources[0]["ref"] == citation_id
    assert section.sources[0]["applicability"] == "목공 바탕 상태"
    assert part.used_chunks == [citation_id]


def test_failed_output_remains_an_abstention_without_publishing_sources() -> None:
    answer_text = (
        "상담 처리 중 오류가 발생해 결과를 확정하지 못했습니다.\n\n추가 확인이 필요합니다."
    )
    output = WoodSubordinateOutput(
        status="failed",
        answer=answer_text,
        claims=[],
        sources=[],
        clarification="",
        state_proposal=None,
        notices=["추가 확인이 필요합니다."],
    )

    part = agent._public_part(output)

    assert part.sections == []
    assert part.unknown == answer_text.split("\n\n")
    assert part.used_chunks == []
