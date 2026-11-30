"""부모가 지정한 목공 질문만 실행하는 하위 상담 경계."""

from __future__ import annotations

import re
from hashlib import sha256
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from .. import topics
from . import r27_answers, r27_workflow, validation
from . import state as consultation_state
from .schemas import (
    Claim,
    ConfirmedFact,
    ConsultationState,
    ConsultInput,
    ConsultOptions,
    HistoryMessage,
    KnowledgeIndex,
    ModelPort,
    SearchPort,
    StrictModel,
)
from .stateful_requirements import R14Analysis

_EXPLICIT_WOOD = re.compile(r"목공|목수|내장\s*공")
_NON_WOOD_ONLY_TOPICS = frozenset({"asbestos", "sprinkler"})
_FOLLOWUP = re.compile(r"^\s*(?:그(?:럼|거|것|걸|런|렇게)|그러면|아까|앞서|방금|네[,. ]|아니[,. ])")


def _has_wood_subject(question: str) -> bool:
    detected = set(topics.topics(question))
    wood_topics = detected - topics.CONTEXT_TOPICS - _NON_WOOD_ONLY_TOPICS
    return bool(_EXPLICIT_WOOD.search(question) or wood_topics)


def _has_wood_state(state: ConsultationState) -> bool:
    active = consultation_state.subject_families(state.current_subjects)
    allowed = set(topics.BY_TOPIC) - topics.CONTEXT_TOPICS - _NON_WOOD_ONLY_TOPICS
    return bool(active & allowed)


def _is_wood_scope(question: str, state: ConsultationState, history: list[HistoryMessage]) -> bool:
    detected = set(topics.topics(question))
    if _has_wood_subject(question):
        return True
    # 명시된 다른 공종이 있으면 이전 목공 상태로 끌어오지 않는다.
    if detected:
        return False
    if not _FOLLOWUP.search(question):
        return False
    if _has_wood_state(state):
        return True
    latest_user = next((message for message in reversed(history) if message.role == "user"), None)
    return bool(latest_user and _has_wood_subject(latest_user.text))


class WoodRequestSpan(StrictModel):
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    quote: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def validate_span(self):
        if self.end_offset <= self.start_offset or self.end_offset - self.start_offset != len(
            self.quote
        ):
            raise ValueError("assigned_wood_quote_offset_mismatch")
        return self


class WoodContext(StrictModel):
    """호출자가 읽기 전용으로 전달하는 대화 및 현장 맥락."""

    history: list[HistoryMessage] = Field(default_factory=list)
    readonly_facts: list[ConfirmedFact] = Field(default_factory=list)
    context_conditions: list[str] = Field(default_factory=list)


class WoodAssignedRequest(StrictModel):
    """부모가 목공에 배정한 원문 구간. Offset은 Python 문자열 인덱스다."""

    assigned_trade: Literal["mokgong"]
    root_question: str = Field(min_length=1, max_length=4000)
    request_spans: list[WoodRequestSpan] = Field(default_factory=list)
    # 단일 연속 구간 호출자와의 호환 입력. 여러 구간이면 request_spans를 쓴다.
    assigned_question: str = Field(default="", max_length=4000)
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, gt=0)
    context: WoodContext = Field(default_factory=WoodContext)
    state: ConsultationState = Field(default_factory=ConsultationState)

    @model_validator(mode="after")
    def validate_assignment(self):
        spans = list(self.request_spans)
        if not spans:
            if not self.assigned_question or self.start_offset is None or self.end_offset is None:
                raise ValueError("assigned_wood_request_spans_required")
            spans = [
                WoodRequestSpan(
                    start_offset=self.start_offset,
                    end_offset=self.end_offset,
                    quote=self.assigned_question,
                )
            ]
        previous_end = -1
        for span in spans:
            if (
                span.start_offset < previous_end
                or span.end_offset > len(self.root_question)
                or self.root_question[span.start_offset : span.end_offset] != span.quote
            ):
                raise ValueError("assigned_wood_quote_offset_mismatch")
            previous_end = span.end_offset
        joined = "\n".join(span.quote for span in spans)
        if len(joined) > 4000:
            raise ValueError("assigned_wood_request_spans_too_long")
        if self.assigned_question and self.assigned_question != joined:
            raise ValueError("assigned_wood_quote_join_mismatch")
        self.request_spans = spans
        self.assigned_question = joined
        self.start_offset = spans[0].start_offset
        self.end_offset = spans[-1].end_offset
        if not _is_wood_scope(self.assigned_question, self.state, self.context.history):
            raise ValueError("assigned_question_not_wood_scope")
        return self


class PreparedWoodConsultation(StrictModel):
    model_config = ConfigDict(frozen=True)

    assigned_trade: Literal["mokgong"]
    request: ConsultInput
    analysis: R14Analysis | None
    model_calls: int = Field(ge=0, le=5)
    analysis_failed: bool
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    analysis_sha256: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")
    risk_flags: tuple[str, ...] = ()


def _request_fingerprint(request: ConsultInput) -> str:
    return sha256(request.model_dump_json().encode("utf-8")).hexdigest()


def _analysis_fingerprint(analysis: R14Analysis | None) -> str:
    if analysis is None:
        return ""
    return sha256(analysis.model_dump_json().encode("utf-8")).hexdigest()


class WoodSourceCitation(StrictModel):
    id: str
    stable_rid: str
    title: str
    edition: str = ""
    section: str = ""
    source_type: Literal["original", "reviewed_claim", "background"]
    authority: str = ""
    applicability: str = ""


class WoodSubordinateOutput(StrictModel):
    status: Literal["complete", "partial", "needs_input", "no_evidence", "failed"]
    answer: str
    claims: list[Claim]
    sources: list[WoodSourceCitation]
    clarification: str
    state_proposal: ConsultationState | None
    notices: list[str] = Field(default_factory=list)


def _r27_options(options: ConsultOptions) -> ConsultOptions:
    return options.model_copy(update={"strategy": "R27"})


async def prepare_assigned_wood(
    request: WoodAssignedRequest,
    *,
    model: ModelPort,
    options: ConsultOptions,
) -> PreparedWoodConsultation:
    """검증된 할당 구간을 준비하고 R14 해석과 호출 비용을 보존한다."""
    consultation = ConsultInput(
        question=request.assigned_question,
        history=[message.model_copy(deep=True) for message in request.context.history],
        state=request.state.model_copy(deep=True),
        readonly_facts=[fact.model_copy(deep=True) for fact in request.context.readonly_facts],
        context_conditions=list(request.context.context_conditions),
    )
    prepared = await r27_workflow.prepare_r27_analysis(
        consultation,
        model=model,
        options=_r27_options(options),
    )
    return PreparedWoodConsultation(
        assigned_trade=request.assigned_trade,
        request=consultation,
        analysis=prepared.analysis,
        model_calls=prepared.model_calls,
        analysis_failed=prepared.failed,
        request_sha256=_request_fingerprint(consultation),
        analysis_sha256=_analysis_fingerprint(prepared.analysis),
        risk_flags=tuple(prepared.risk_flags),
    )


_FATAL_WARNINGS = frozenset(
    {
        "r27_initial_final_use_projection_failed",
        "r27_final_use_projection_failed_closed",
        "r27_source_resolution_proof_invalid",
    }
)


def _comparison_coverage_incomplete(row: dict) -> bool:
    """요구사항별 비교 원자에서 비교 미완료 여부를 판단한다."""
    if row.get("status") not in {"partial", "unanswered"}:
        return False
    atoms = row.get("r15_atoms")
    if not isinstance(atoms, list):
        return True
    facets = [atom for atom in atoms if isinstance(atom, dict) and atom.get("kind") == "facet"]
    comparison_facets = [
        atom
        for atom in facets
        if isinstance(atom.get("request_quote"), str)
        and r27_answers._COMPARISON.search(atom["request_quote"])
    ]
    if comparison_facets:
        return any(atom.get("status") != "complete" for atom in comparison_facets)
    # 비교 문구가 없는 구성원 이름 원자만으로는 비교 완료를 확인할 수 없다.
    return True


def _comparison_insufficiency_notice(
    output, prepared: PreparedWoodConsultation, status: str
) -> str:
    """검증된 요구사항별 coverage에서 공개할 비교 한계를 만든다."""
    if status == "failed":
        return ""
    rows = output.trace.requirement_coverage
    incomplete = any(
        isinstance(row, dict)
        and isinstance(row.get("text"), str)
        and r27_answers._COMPARISON.search(row["text"])
        and _comparison_coverage_incomplete(row)
        for row in rows
    )
    if not incomplete and not rows and status == "no_evidence":
        incomplete = bool(r27_answers._COMPARISON.search(prepared.request.question))
    if not incomplete:
        return ""
    message = (
        "일부 내용은 확인했지만, 전체 비교 결론을 낼 근거는 부족합니다."
        if output.claims
        else "현재 확인된 자료로는 요청하신 비교 결론을 낼 근거가 부족합니다."
    )
    return r27_answers._safe(message)


def _is_clean_review_rejection(
    output, prepared: PreparedWoodConsultation, citations_valid: bool
) -> bool:
    """Allow a normal refusal only when review rejected everything with intact proofs."""
    trace = output.trace
    if (
        trace.review_outcome != "rejected"
        or prepared.analysis_failed
        or trace.api_failed
        or trace.errors
        or not citations_valid
        or output.claims
        or output.sources
        or trace.evidence_ids
        or output.next_state.relevant_evidence_ids
    ):
        return False
    rows = trace.requirement_coverage
    if not rows or any(
        not isinstance(row, dict) or row.get("accepted_claim_indices") or row.get("evidence_ids")
        for row in rows
    ):
        return False
    issues = set(trace.validation_issues)
    if "r27_source_resolution_proof_invalid" in issues:
        return False
    if any(
        issue.startswith("r27_final_use_") and issue != "r27_final_use_independent_report_missing"
        for issue in issues
    ):
        return False
    if "r27_final_claim_without_full_independent_review" in issues:
        return False
    expected_final_use_warnings = {
        "r27_initial_final_use_projection_failed",
        "r27_final_use_projection_failed_closed",
    }
    return not (_FATAL_WARNINGS.intersection(trace.warnings) - expected_final_use_warnings)


def _outcome_status(output, prepared: PreparedWoodConsultation, citations_valid: bool) -> str:
    trace = output.trace
    if prepared.analysis_failed or trace.api_failed or trace.errors or not citations_valid:
        return "failed"
    issues = set(trace.validation_issues)
    if (
        "r27_source_resolution_proof_invalid" in issues
        or "r27_source_resolution_proof_invalid" in trace.warnings
        or trace.r27_generation_outcome == "invalid"
    ):
        return "failed"
    if trace.review_outcome == "invalid":
        return "failed"
    if trace.r27_generation_outcome == "no_evidence":
        clean_review_rejection = _is_clean_review_rejection(output, prepared, citations_valid)
        rows = trace.requirement_coverage
        row_ids = [row.get("requirement_id") for row in rows if isinstance(row, dict)]
        if (
            (trace.review_outcome != "not_run" and not clean_review_rejection)
            or output.claims
            or output.sources
            or trace.evidence_ids
            or output.next_state.relevant_evidence_ids
            or output.clarification
            or output.next_state.pending_question
            or (_FATAL_WARNINGS.intersection(trace.warnings) and not clean_review_rejection)
            or len(row_ids) != len(rows)
            or not row_ids
            or len(row_ids) != len(set(row_ids))
            or set(row_ids) != set(output.next_state.unresolved)
            or any(
                row.get("status") != "unanswered"
                or row.get("evidence_ids")
                or row.get("accepted_claim_indices")
                or not isinstance(row.get("r15_atoms"), list)
                or not any(
                    atom.get("kind") == "facet"
                    for atom in row["r15_atoms"]
                    if isinstance(atom, dict)
                )
                or any(
                    not isinstance(atom, dict)
                    or atom.get("status") != "unanswered"
                    or atom.get("accepted_claim_indices")
                    for atom in row["r15_atoms"]
                )
                for row in rows
            )
        ):
            return "failed"
        return "no_evidence"
    if _is_clean_review_rejection(output, prepared, citations_valid):
        return "needs_input" if output.clarification.strip() else "no_evidence"
    if not output.claims:
        if "r27_no_facet_eligible_evidence_skip_generation" in trace.warnings:
            return "no_evidence"
        if _FATAL_WARNINGS.intersection(trace.warnings):
            return "failed"
        if trace.path == "r27_state_only" or output.clarification:
            return "needs_input"
        return "no_evidence"
    if _FATAL_WARNINGS.intersection(trace.warnings):
        return "failed"
    rows = [row for row in trace.requirement_coverage if isinstance(row, dict)]
    statuses = [row.get("status") for row in rows]
    if (
        not rows
        or any(status != "complete" for status in statuses)
        or output.next_state.unresolved
        or output.clarification
        or any(claim.status in {"needs_input", "no_evidence"} for claim in output.claims)
    ):
        return "partial"
    return "complete"


def _public_output(output, prepared: PreparedWoodConsultation) -> WoodSubordinateOutput:
    source_by_id = {source.id: source for source in output.sources}
    referenced_ids = list(
        dict.fromkeys(evidence_id for claim in output.claims for evidence_id in claim.evidence_ids)
    )
    citations_valid = all(
        claim.text
        and claim.evidence_ids
        and all(evidence_id in source_by_id for evidence_id in claim.evidence_ids)
        for claim in output.claims
    ) and len(source_by_id) == len(output.sources)
    status = _outcome_status(output, prepared, citations_valid)
    publish_claims = citations_valid and status != "failed"
    claims = [claim.model_copy(deep=True) for claim in output.claims] if publish_claims else []
    public_sources = (
        [
            WoodSourceCitation(
                id=source.id,
                stable_rid=source.stable_rid,
                title=source.title,
                edition=source.edition,
                section=source.section,
                source_type=source.source_type,
                authority=source.authority,
                applicability=source.applicability,
            )
            for source in output.sources
            if source.id in referenced_ids
        ]
        if publish_claims
        else []
    )
    source_numbers = {source.id: index + 1 for index, source in enumerate(public_sources)}
    claim_lines = []
    for claim in claims:
        evidence_ids = list(dict.fromkeys(claim.evidence_ids))
        refs = ", ".join(str(source_numbers[evidence_id]) for evidence_id in evidence_ids)
        line = f"{claim.text} [근거 {refs}]"
        if line not in claim_lines:
            claim_lines.append(line)
    notices = validation.safety_notices(list(prepared.risk_flags))
    comparison_notice = _comparison_insufficiency_notice(output, prepared, status)
    if comparison_notice:
        notices.append(comparison_notice)
    clarification = "" if status == "failed" else r27_answers._safe(output.clarification)
    if clarification:
        notices.append("추가로 확인할 사항: " + clarification)
    lines = [*claim_lines, *notices]
    if not claim_lines:
        if status == "failed":
            lines.insert(0, "상담 처리 중 오류가 발생해 결과를 확정하지 못했습니다.")
        elif status == "needs_input" and not clarification:
            lines.insert(0, "추가 확인이 필요합니다.")
        elif status == "no_evidence" and not comparison_notice:
            lines.insert(0, "승인된 근거가 없어 답변을 확정하지 못했습니다.")
    state_proposal = None if status == "failed" else output.next_state.model_copy(deep=True)
    return WoodSubordinateOutput(
        status=status,
        answer="\n\n".join(lines),
        claims=claims,
        sources=public_sources,
        clarification=clarification,
        state_proposal=state_proposal,
        notices=notices,
    )


async def consult_assigned_wood(
    prepared: PreparedWoodConsultation,
    *,
    kb: KnowledgeIndex,
    model: ModelPort,
    search: SearchPort,
    options: ConsultOptions,
) -> WoodSubordinateOutput:
    """같은 R14 해석을 R27에 넘겨 검색·생성·독립 검토·FinalUse를 실행한다."""
    if prepared.assigned_trade != "mokgong":
        raise ValueError("assigned_trade_mismatch")
    if (
        _request_fingerprint(prepared.request) != prepared.request_sha256
        or _analysis_fingerprint(prepared.analysis) != prepared.analysis_sha256
    ):
        raise ValueError("prepared_wood_consultation_mutated_after_analysis")
    if not _is_wood_scope(
        prepared.request.question,
        prepared.request.state,
        prepared.request.history,
    ):
        raise ValueError("assigned_question_not_wood_scope")
    output = await r27_workflow.consult_r27(
        prepared.request.model_copy(deep=True),
        kb=kb,
        model=model,
        search=search,
        options=_r27_options(options),
        precomputed_analysis=prepared.analysis,
        precomputed_analysis_ready=True,
        precomputed_model_calls=prepared.model_calls,
        precomputed_analysis_failed=prepared.analysis_failed,
    )
    return _public_output(output, prepared)
