"""R25 opt-in: scope-bound evidence contributions and independent review."""

from __future__ import annotations

import time

from . import (
    r15_cost,
    r17_review,
    r21_validation,
    r25_generation,
    r25_review,
    understanding,
    validation,
)
from .r16_workflow import _coverage, _finalize
from .schemas import ConsultOutput, Trace
from .state_transitions import _COMMIT, _UNCERTAIN, _grounded_clause, _is_question, apply_transition
from .stateful_requirements import R14Analysis, prepare_request
from .workflow import _empty, _Run


def _current_user_context(request, state):
    """Attribute current, grounded user statements without asserting site facts."""
    quotes = []
    for fact in state.confirmed_facts:
        if fact.source == "user" and fact.turn == state.revision:
            clause = _grounded_clause(request.question, fact.quote)
            if clause and not _is_question(clause) and not _UNCERTAIN.search(clause):
                quotes.append(clause)
    for rec in state.request_records:
        if rec.status == "active" and rec.turn == state.revision:
            clause = _grounded_clause(request.question, rec.quote)
            if (
                clause
                and _COMMIT.search(clause)
                and not _is_question(clause)
                and not _UNCERTAIN.search(clause)
            ):
                quotes.append(clause)
    # Preserve whole original clauses, including negations and restrictions.
    # This is attributed context, never a technical conclusion or evidence.
    unique = list(dict.fromkeys(quotes))
    if not unique:
        return ""
    return (
        "말씀하신 이번 상담 전제: "
        + " / ".join(f"“{q}”" for q in unique[:3])
        + " (사용자 진술이며 현장 확인이나 시공 승인은 아닙니다.)"
    )


async def consult_r25(request, *, kb, model, search, options):
    from . import r18_requirements, r24_retrieval

    start = time.perf_counter()
    trace = Trace(strategy="R25", path="r25_scope_bound_contributions")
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
        trace.warnings.append("r25_simple_analysis_skipped")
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
    matches = [] if trace.api_failed else await r24_retrieval.retrieve(run, plan)
    draft, report, accepted = None, None, _empty(plan)
    if matches and run.model_left >= 2 and not trace.api_failed:
        raw = await run.call(
            r25_generation.R23Draft, r25_generation.answer_messages(request, plan, state, matches)
        )
        if raw is not None:
            prepared = r25_generation.prepare_draft(raw, plan, matches, state, request)
            trace.validation_issues.extend(prepared.issues)
            trace.warnings.extend(
                [
                    f"r25_proposals:{prepared.model_count}",
                    f"r25_reserve_count:{prepared.reserve_count}",
                ]
            )
            draft = prepared.draft
            if draft is not None and r15_cost.has_reviewable_claim(draft):
                scope_errors = r25_review.scope_issues(plan, matches, draft)
                trace.validation_issues.extend(scope_errors)
                if not scope_errors:
                    checked = await run.call(
                        r17_review.R17Review,
                        r25_review.verification_messages(
                            request,
                            plan,
                            state,
                            matches,
                            draft,
                            safety_notices=validation.safety_notices(plan.risk_flags),
                        ),
                    )
                    report = r25_review.to_guarded_report(plan, matches, draft, checked)
                    if report is None:
                        trace.warnings.append("r25_review_structure_invalid")
                else:
                    trace.warnings.append("r25_source_scope_gate_rejected")
            elif draft is not None:
                trace.warnings.append("r25_no_reviewable_claim")
            if draft is not None:
                accepted = r21_validation.validate(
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
        trace.warnings.append("r25_no_eligible_evidence_skip_generation")
    elif run.model_left < 2:
        trace.warnings.append("r25_generation_review_budget_limited")
    rows = _coverage(plan, matches, accepted, report, draft)
    output = _finalize(run, start, plan, state, matches, draft, report, accepted, rows)
    context = _current_user_context(request, output.next_state)
    if context:
        output.answer = context + "\n\n" + output.answer
    return output
