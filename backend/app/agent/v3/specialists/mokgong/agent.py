"""목공 R27 하위 상담을 기존 공종 Specialist 경계에 연결하는 후보."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.agent.v3.answer import KB, Part, Task
from app.agent.v3.schemas import Section, Sentence

logger = logging.getLogger(__name__)

_APPROVED_CACHE_SHA256 = "8956f38ceaae4a65343a39173c878f095c38cac2ae704d689246127dbbc3c2a5"
_APPROVED_INDEX_FINGERPRINT = "76e5f780577654c6e3a53e2f4c47cf1cee7b1874b7e269770852906c4336a0f5"
_EXPECTED_EMBEDDING_MODEL = "text-embedding-3-small"
_EXPECTED_CACHE_COVERAGE = {"total": 2182, "available": 2182}
_APPROVED_ASSET_HASHES = {
    "index_source": "917ddd51f30e76333bf91a3271156d3b61a3c6679d9a85e8397e668882c70311",
    "source_policy_py": "850e9fc1ac444241e81365f5def406e18fb827cbe4426fded1c5a551b8441350",
    "verified_rag_csv": "1dccbae7b95b3066de4c7fa37408dc4d0a6d9c4dd514806474c785601bc15024",
    "source_policy": "d9ab1d96cb112764288b362a25e31f3cc69bf5af86e61e3c75f0da0ba113b17a",
    "source_metadata": "0618c195eff7cf5905ec427f515ce93f6d5498216eab1aacd8c16ce35777bf05",
}


@dataclass(frozen=True)
class _ApprovedKnowledge:
    kb: object
    cache: object


@dataclass(frozen=True)
class _Runtime:
    kb: object
    model: object
    search: object
    options: object


def _asset_hashes(root: Path) -> dict[str, str]:
    backend = root / "backend"
    paths = {
        "index_source": backend / "app/agent/v3/specialists/mokgong/engine/index.py",
        "source_policy_py": backend / "app/agent/v3/specialists/mokgong/source_policy.py",
        "verified_rag_csv": backend
        / "app/agent/v3/specialists/mokgong/engine/data/16_mokgong_verified_rag.csv",
        "source_policy": backend / "app/agent/v3/specialists/mokgong/source_policy.json",
        "source_metadata": backend
        / "app/agent/v3/specialists/mokgong/engine/data/r27_source_metadata.json",
    }
    return {
        name: hashlib.sha256(path.read_bytes()).hexdigest().lower() for name, path in paths.items()
    }


@lru_cache(maxsize=2)
def _approved_knowledge(embedding_model: str) -> _ApprovedKnowledge:
    """승인된 로컬 색인과 임베딩만 읽는다. 공급자 호출은 하지 않는다."""
    from app.agent.v3.specialists.mokgong.engine.index import ROOT
    from app.agent.v3.specialists.mokgong.engine.r22_knowledge import build_index
    from app.agent.v3.specialists.mokgong.engine.retrieval import EmbeddingCache

    if embedding_model != _EXPECTED_EMBEDDING_MODEL:
        raise RuntimeError("approved_mokgong_embedding_model_changed")
    if _asset_hashes(ROOT) != _APPROVED_ASSET_HASHES:
        raise RuntimeError("approved_mokgong_source_assets_changed")

    cache_path = ROOT / "evaluation/v3/trades/mokgong/v2_dev/embeddings_001.json"
    if not cache_path.is_file():
        raise RuntimeError("approved_mokgong_embedding_cache_missing")
    cache_sha = hashlib.sha256(cache_path.read_bytes()).hexdigest().lower()
    if cache_sha != _APPROVED_CACHE_SHA256:
        raise RuntimeError("approved_mokgong_embedding_cache_changed")

    kb = build_index()
    if kb.fingerprint != _APPROVED_INDEX_FINGERPRINT:
        raise RuntimeError("approved_mokgong_index_fingerprint_changed")
    cache = EmbeddingCache.load(cache_path, model=embedding_model, dimensions=1536)
    if cache.coverage(kb.base) != _EXPECTED_CACHE_COVERAGE:
        raise RuntimeError("approved_mokgong_embedding_cache_coverage_incomplete")
    return _ApprovedKnowledge(kb=kb, cache=cache)


def _build_runtime() -> _Runtime:
    """기존 app.agent.llm 경계와 QA10에서 검증한 색인/검색 조립을 재사용한다."""
    from app.agent.v3.specialists.mokgong.engine.providers import (
        ApiBudget,
        ProjectEmbedder,
        ProjectModel,
        require_live,
    )
    from app.agent.v3.specialists.mokgong.engine.r24_retrieval import R24Search
    from app.agent.v3.specialists.mokgong.engine.retrieval import LocalSearch
    from app.agent.v3.specialists.mokgong.engine.schemas import ConsultOptions
    from app.config import settings

    require_live()
    approved = _approved_knowledge(settings.openai_embedding_model)
    budget = ApiBudget(max_generation_calls=5, max_embedding_calls=2)
    model = ProjectModel(budget)
    embedder = ProjectEmbedder(budget)
    search = R24Search(LocalSearch(cache=approved.cache, embedder=embedder.embed_texts))
    options = ConsultOptions(
        strategy="R27",
        max_model_calls=5,
        max_search_calls=2,
        evidence_limit=12,
        verification_mode="default",
    )
    return _Runtime(kb=approved.kb, model=model, search=search, options=options)


def _span_offsets(root_question: str, assigned_question: str) -> list[tuple[int, int, str]]:
    """배정 문장의 토큰을 원문에서 순서대로 찾아 연속 구간별 원문 offset을 만든다."""
    root_tokens = list(re.finditer(r"\S+", root_question))
    assigned_tokens = list(re.finditer(r"\S+", assigned_question))
    if not root_tokens or not assigned_tokens:
        raise ValueError("assigned_wood_request_spans_required")

    spans: list[list[int]] = []
    cursor = 0
    previous_index = -2
    for token in assigned_tokens:
        wanted = token.group(0)
        found = next(
            (i for i in range(cursor, len(root_tokens)) if root_tokens[i].group(0) == wanted),
            None,
        )
        if found is None:
            raise ValueError("assigned_wood_segment_not_found_in_root_question")
        source_token = root_tokens[found]
        if found == previous_index + 1:
            spans[-1][1] = source_token.end()
        else:
            spans.append([source_token.start(), source_token.end()])
        previous_index = found
        cursor = found + 1

    return [(start, end, root_question[start:end]) for start, end in spans]


def _request_for_task(task: Task):
    from app.agent.v3.specialists.mokgong.engine.schemas import ConsultationState
    from app.agent.v3.specialists.mokgong.engine.subordinate import (
        WoodAssignedRequest,
        WoodContext,
        WoodRequestSpan,
    )

    if task.slot and task.value:
        # 슬롯 답변은 기존 Task.search_text 규칙대로 원 질문과 답을 함께 보낸다.
        root_question = task.search_text
        assigned_question = task.search_text
    else:
        root_question = task.asked or task.text
        assigned_question = task.search_text

    spans = _span_offsets(root_question, assigned_question)
    raw_context = getattr(task, "wood_context", None)
    if raw_context is None:
        raw_context = getattr(task.ctx, "wood_context", None)
    if raw_context is None:
        context = WoodContext()
    elif isinstance(raw_context, WoodContext):
        context = raw_context.model_copy(deep=True)
    else:
        context = WoodContext.model_validate(raw_context)

    raw_state = getattr(task, "wood_state", None)
    if raw_state is None:
        raw_state = getattr(task.ctx, "wood_state", None)
    if raw_state is None:
        state = ConsultationState()
    elif isinstance(raw_state, ConsultationState):
        state = raw_state.model_copy(deep=True)
    else:
        state = ConsultationState.model_validate(raw_state)

    return WoodAssignedRequest(
        assigned_trade="mokgong",
        root_question=root_question,
        request_spans=[
            WoodRequestSpan(start_offset=start, end_offset=end, quote=quote)
            for start, end, quote in spans
        ],
        context=context,
        state=state,
    )


def _public_part(output) -> Part:
    """하위 상담의 공개 문장·근거 번호·출처·안내를 Part에 그대로 옮긴다."""
    part = Part(route="trade", trade="mokgong")
    paragraphs = [line for line in output.answer.split("\n\n") if line.strip()]
    if output.status == "failed":
        part.unknown = paragraphs or ["설명을 만들지 못했어요"]
        return part

    source_numbers = {source.id: index + 1 for index, source in enumerate(output.sources)}
    claim_lines: list[str] = []
    claim_sentences: list[Sentence] = []
    used_ids: list[str] = []
    for claim in output.claims:
        evidence_ids = list(dict.fromkeys(claim.evidence_ids))
        if not evidence_ids or any(
            evidence_id not in source_numbers for evidence_id in evidence_ids
        ):
            raise ValueError("wood_public_claim_citation_mapping_invalid")
        refs = ", ".join(str(source_numbers[evidence_id]) for evidence_id in evidence_ids)
        line = f"{claim.text} [근거 {refs}]"
        if line not in claim_lines:
            claim_lines.append(line)
            claim_sentences.append(Sentence(text=line, cites=evidence_ids))
        used_ids.extend(evidence_ids)

    if paragraphs[: len(claim_lines)] != claim_lines:
        raise ValueError("wood_public_answer_claim_order_mismatch")
    notice_lines = paragraphs[len(claim_lines) :]
    sentences = [*claim_sentences, *(Sentence(text=line) for line in notice_lines)]
    if not sentences:
        part.unknown = ["설명을 만들지 못했어요"]
        return part

    source_rows = [
        {
            "ref": source.id,
            "title": source.title,
            "kind": source.source_type,
            "publisher": source.authority,
            "stable_rid": source.stable_rid,
            "edition": source.edition,
            "section": source.section,
            "authority": source.authority,
            "applicability": source.applicability,
        }
        for source in output.sources
    ]
    part.sections.append(
        Section(
            title="[목공]",
            sentences=sentences,
            source="llm",
            route="trade",
            trade="mokgong",
            sources=source_rows,
        )
    )
    part.used_chunks.extend(dict.fromkeys(used_ids))
    return part


async def _run_assigned(request) -> Part:
    from app.agent.v3.specialists.mokgong.engine.subordinate import (
        consult_assigned_wood,
        prepare_assigned_wood,
    )

    runtime = _build_runtime()
    prepared = await prepare_assigned_wood(
        request,
        model=runtime.model,
        options=runtime.options,
    )
    output = await consult_assigned_wood(
        prepared,
        kb=runtime.kb,
        model=runtime.model,
        search=runtime.search,
        options=runtime.options,
    )
    return _public_part(output)


def run(task: Task, kb: KB, run_common: Callable[[Task, KB], Part]) -> Part:
    """현재 Specialist.run 동기 계약. live 호출은 이벤트 루프 밖 작업 스레드에서 실행한다."""
    if not task.trades or task.trades[0] != "mokgong":
        return run_common(task, kb)
    if task.ctx.mode != "llm" or {"price", "period"}.intersection(task.policy):
        return run_common(task, kb)

    from app.config import settings

    if not settings.llm_live:
        return run_common(task, kb)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "mokgong R27 live run must be called outside the event loop; "
            "offload the synchronous trade call with asyncio.to_thread"
        )

    try:
        request = _request_for_task(task)
    except Exception as exc:  # noqa: BLE001
        if "assigned_question_not_wood_scope" in str(exc):
            return run_common(task, kb)
        logger.warning("목공 요청 구간 구성 실패: %s", type(exc).__name__)
        return Part(route="trade", trade="mokgong", unknown=["설명을 만들지 못했어요"])

    try:
        return asyncio.run(_run_assigned(request))
    except Exception as exc:  # noqa: BLE001
        logger.warning("목공 하위 상담 실패: %s", type(exc).__name__)
        return Part(route="trade", trade="mokgong", unknown=["설명을 만들지 못했어요"])
