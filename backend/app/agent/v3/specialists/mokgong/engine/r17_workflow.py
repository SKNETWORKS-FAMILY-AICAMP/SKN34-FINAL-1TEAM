"""R17 opt-in: 근거 원문 선택 후 독립 의미 검토, 추가 생성 없음.

근거 선정·의미 검토의 계약을 바꿔도 기존 결정적 인용/조건/안전/수치
검증과 대화 상태 전이는 유지한다. 오류를 합성 답변으로 대체하지 않는다.
"""

from __future__ import annotations

import time

from . import r15_cost, understanding, validation
from .r16_requirements import build_r16_plan
from .r16_workflow import _coverage, _finalize
from .schemas import ConsultOutput, GenerationDraft, Trace
from .state_transitions import apply_transition
from .stateful_requirements import (
    R14Analysis,
    analysis_messages,
    build_stateful_plan,
    prepare_request,
)
from .workflow import _empty, _Run


async def consult_r17(request, *, kb, model, search, options):
    from . import r17_generation, r17_retrieval, r17_review

    start = time.perf_counter()
    trace = Trace(strategy="R17", path="r17_selected_evidence")
    # 보수적인 기본 3호출 상한. 호출자가 더 낮게 지정하면 그대로 준수.
    bounded = options.model_copy(update={"max_model_calls": min(3, options.max_model_calls)})
    run = _Run(bounded, trace, model, search, kb, "hybrid")
    scoped = prepare_request(request)
    base = understanding.deterministic_plan(scoped)
    skip = r15_cost.simple_analysis_free(request, scoped, base)
    analysis = None
    if skip:
        trace.warnings.append("r17_simple_analysis_skipped")
    elif run.model_left >= 3:
        analysis = await run.call(R14Analysis, analysis_messages(request, scoped, base))
    if analysis is None and not skip:
        trace.requirement_analysis_fallback = True
        trace.warnings.append("requirement_analysis_unavailable")
    stateful_plan = build_stateful_plan(request, scoped, base, analysis)
    plan = build_r16_plan(request, stateful_plan)
    trace.requirement_analysis_rejected_count = plan.analysis_rejected_count
    if plan.analysis_fallback and not skip:
        trace.requirement_analysis_fallback = True
        trace.warnings.append("requirement_analysis_fallback")
    state, state_issues = apply_transition(
        request,
        scoped,
        plan,
        analysis.directives if analysis is not None else [],
    )
    trace.validation_issues.extend(state_issues)
    if not plan.subquestions:
        trace.path = "state_only"
        trace.elapsed_ms = (time.perf_counter() - start) * 1000
        state.pending_question = ""
        state.unresolved = []
        state.relevant_evidence_ids = []
        changed = any(r.turn == state.revision for r in state.request_records)
        answer = "요청 변경 내용을 확인했어요. 이어서 확인할 사항을 말씀해 주세요."
        if not changed or state_issues or trace.api_failed:
            answer = "요청 변경의 적용 범위를 다시 확인해 주세요."
        return ConsultOutput(
            answer=answer, claims=[], clarification="", sources=[], next_state=state, trace=trace
        )

    # API 오류 직후 추가 유료 호출을 만들지 않는다.
    matches = [] if trace.api_failed else await r17_retrieval.retrieve(run, plan)
    draft, report, accepted = None, None, _empty(plan)
    if matches and run.model_left >= 2 and not trace.api_failed:
        raw = await run.call(
            GenerationDraft,
            r17_generation.answer_messages(request, plan, state, matches),
        )
        draft = r17_generation.resolve_draft(raw, matches, plan) if raw is not None else None
        if draft is None:
            trace.warnings.append("r17_invalid_evidence_selection")
        elif r15_cost.has_reviewable_claim(draft):
            checked = await run.call(
                r17_review.R17Review,
                r17_review.verification_messages(
                    request,
                    plan,
                    state,
                    matches,
                    draft,
                    safety_notices=validation.safety_notices(plan.risk_flags),
                ),
            )
            report = r17_review.to_guarded_report(plan, matches, draft, checked)
            if report is None:
                trace.warnings.append("r17_review_structure_invalid")
        else:
            trace.warnings.append("r17_no_reviewable_claim")
        if draft is not None:
            accepted = validation.validate(
                draft,
                plan,
                matches,
                state,
                request.question,
                report=report,
                require_review=True,
            )
            trace.validation_issues.extend(accepted.issues)
    elif not matches:
        trace.warnings.append("r17_no_eligible_evidence_skip_generation")
    elif run.model_left < 2:
        trace.warnings.append("r17_generation_review_budget_limited")
    rows = _coverage(plan, matches, accepted, report, draft)
    return _finalize(run, start, plan, state, matches, draft, report, accepted, rows)
