"""R18 opt-in: request-aligned evidence inventory, precheck and reserve review."""

from __future__ import annotations

import time

from . import r15_cost, r17_review, r18_generation, understanding, validation
from .r16_workflow import _coverage, _finalize
from .schemas import ConsultOutput, GenerationDraft, Trace
from .state_transitions import apply_transition
from .stateful_requirements import R14Analysis, prepare_request
from .workflow import _empty, _Run


async def consult_r18(request, *, kb, model, search, options):
    from . import r18_requirements, r18_retrieval

    start = time.perf_counter()
    trace = Trace(strategy="R18", path="r18_evidence_inventory")
    bounded = options.model_copy(
        update={
            "max_model_calls": min(3, options.max_model_calls),
            "evidence_limit": min(12, options.evidence_limit),
        }
    )
    run = _Run(bounded, trace, model, search, kb, "hybrid")
    scoped = prepare_request(request)
    base = understanding.deterministic_plan(scoped)
    skip = r15_cost.simple_analysis_free(request, scoped, base)
    analysis = None
    if skip:
        trace.warnings.append("r18_simple_analysis_skipped")
    elif run.model_left >= 3:
        analysis = await run.call(
            R14Analysis, r18_requirements.analysis_messages(request, scoped, base)
        )
    if analysis is None and not skip:
        trace.requirement_analysis_fallback = True
        trace.warnings.append("requirement_analysis_unavailable")
    plan = r18_requirements.build_plan(request, scoped, base, analysis)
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
    matches = [] if trace.api_failed else await r18_retrieval.retrieve(run, plan)
    draft, report, accepted = None, None, _empty(plan)
    if matches and run.model_left >= 2 and not trace.api_failed:
        raw = await run.call(
            GenerationDraft, r18_generation.answer_messages(request, plan, state, matches)
        )
        if raw is not None:
            prepared = r18_generation.prepare_draft(raw, plan, matches, state, request)
            trace.validation_issues.extend(prepared.issues)
            trace.warnings.extend(
                [
                    f"r18_model_claims:{prepared.model_count}",
                    f"r18_source_reserve:{prepared.reserve_count}",
                ]
            )
            draft = prepared.draft
            if draft is not None and r15_cost.has_reviewable_claim(draft):
                checked = await run.call(
                    r17_review.R17Review,
                    r18_generation.review_messages(
                        request,
                        plan,
                        state,
                        matches,
                        prepared,
                        safety_notices=validation.safety_notices(plan.risk_flags),
                    ),
                )
                report = r17_review.to_guarded_report(plan, matches, draft, checked)
                if report is None:
                    trace.warnings.append("r18_review_structure_invalid")
            elif draft is not None:
                trace.warnings.append("r18_no_reviewable_claim")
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
        trace.warnings.append("r18_no_eligible_evidence_skip_generation")
    elif run.model_left < 2:
        trace.warnings.append("r18_generation_review_budget_limited")
    rows = _coverage(plan, matches, accepted, report, draft)
    return _finalize(run, start, plan, state, matches, draft, report, accepted, rows)
