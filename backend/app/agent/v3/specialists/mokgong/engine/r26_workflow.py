"""R26 opt-in: predeclared exact branch review and source-scope witnesses."""

from __future__ import annotations

import time

from . import (
    r15_cost,
    r21_validation,
    r23_review,
    r25_review,
    r26_generation,
    r26_review,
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


def _facet_gap_lines(plan, coverage_rows):
    """Render incomplete literal facets, failing closed when coverage is missing or misbound."""
    atoms = getattr(plan, "atoms", None)
    if not atoms:
        return []

    def safe_quote(value):
        if not isinstance(value, str):
            return ""
        masked = r26_generation.generation._mask_data(value)
        cleaned, _, _ = r23_review._strip_links(masked)
        return cleaned.strip() if isinstance(cleaned, str) else ""

    by_requirement = {}
    duplicate_requirements = set()
    for row in coverage_rows or []:
        if not isinstance(row, dict):
            continue
        sid = row.get("requirement_id")
        if sid in by_requirement:
            duplicate_requirements.add(sid)
        else:
            by_requirement[sid] = row
    lines = []
    seen = set()
    for atom in atoms:
        if atom.kind != "facet":
            continue
        quote = safe_quote(atom.request_quote)
        if not quote:
            continue
        requirement = by_requirement.get(atom.subquestion_id)
        details = (
            requirement.get("r15_atoms", [])
            if requirement and atom.subquestion_id not in duplicate_requirements
            else []
        )
        matches = (
            [row for row in details if isinstance(row, dict) and row.get("atom_id") == atom.id]
            if isinstance(details, list)
            else []
        )
        detail = matches[0] if len(matches) == 1 else None
        detail_quote = safe_quote(detail.get("request_quote")) if detail else ""
        status = (
            detail.get("status")
            if detail is not None
            and detail_quote == quote
            and detail.get("status") in {"complete", "partial", "unanswered"}
            else "unknown"
        )
        if status == "complete":
            continue
        key = atom.subquestion_id, atom.id, quote
        if key in seen:
            continue
        seen.add(key)
        if status == "partial":
            lines.append(
                f"부분 확인: “{quote}” — 관련 설명은 제공했지만 이 세부 요청 전체를 뒷받침하는 근거는 아직 부족합니다."
            )
        elif status == "unanswered":
            lines.append(f"미확인: “{quote}” — 승인된 근거가 없어 답변을 확정하지 않았습니다.")
        else:
            lines.append(
                f"미확인: “{quote}” — 세부 검증 결과가 누락되거나 요청과 일치하지 않아 충족 여부를 확인하지 못했습니다."
            )
    return lines


async def consult_r26(request, *, kb, model, search, options):
    from . import r18_requirements, r24_retrieval

    start = time.perf_counter()
    trace = Trace(strategy="R26", path="r26_certified_review_branch")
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
        trace.warnings.append("r26_simple_analysis_skipped")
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
            r26_generation.R23Draft, r26_generation.answer_messages(request, plan, state, matches)
        )
        if raw is not None:
            prepared = r26_generation.prepare_draft(raw, plan, matches, state, request)
            trace.validation_issues.extend(prepared.issues)
            trace.warnings.extend(
                [
                    f"r26_proposals:{prepared.model_count}",
                    f"r26_reserve_count:{prepared.reserve_count}",
                    f"r26_facet_allocations:{len(raw.facet_allocations)}",
                ]
            )
            draft = prepared.draft
            if draft is not None and r15_cost.has_reviewable_claim(draft):
                scope_errors = r25_review.scope_issues(plan, matches, draft)
                trace.validation_issues.extend(scope_errors)
                messages = (
                    r26_review.verification_messages(
                        request,
                        plan,
                        state,
                        matches,
                        draft,
                        safety_notices=validation.safety_notices(plan.risk_flags),
                    )
                    if not scope_errors
                    else None
                )
                if messages is not None and r26_review.prepare_branches(plan, matches, draft):
                    import json

                    packet = json.loads(messages[1][1])
                    if packet["draft_selection_valid"]:
                        checked = await run.call(r26_review.R26ReviewBundle, messages)
                        selection = r26_review.select_branch(
                            request, plan, state, matches, draft, checked
                        )
                        draft, report, accepted = (
                            selection.draft,
                            selection.report,
                            selection.accepted,
                        )
                        trace.validation_issues.extend(selection.issues)
                        trace.warnings.append(
                            "r26_selected_branch:" + (selection.branch_id or "none")
                        )
                    else:
                        trace.warnings.append("r26_branch_packet_invalid")
                        accepted = r21_validation.validate(
                            draft,
                            plan,
                            matches,
                            state,
                            request.question,
                            report=None,
                            require_review=True,
                        )
                        trace.validation_issues.extend(accepted.issues)
                else:
                    trace.warnings.append("r26_source_scope_gate_rejected")
                    accepted = r21_validation.validate(
                        draft,
                        plan,
                        matches,
                        state,
                        request.question,
                        report=None,
                        require_review=True,
                    )
                    trace.validation_issues.extend(accepted.issues)
            elif draft is not None:
                trace.warnings.append("r26_no_reviewable_claim")
                accepted = r21_validation.validate(
                    draft,
                    plan,
                    matches,
                    state,
                    request.question,
                    report=None,
                    require_review=True,
                )
                trace.validation_issues.extend(accepted.issues)
    elif not matches:
        trace.warnings.append("r26_no_eligible_evidence_skip_generation")
    elif run.model_left < 2:
        trace.warnings.append("r26_generation_review_budget_limited")
    rows = _coverage(plan, matches, accepted, report, draft)
    output = _finalize(run, start, plan, state, matches, draft, report, accepted, rows)
    facet_gaps = _facet_gap_lines(plan, rows)
    if facet_gaps:
        output.answer += "\n\n세부 요청별 확인 상태\n" + "\n".join(
            f"- {line}" for line in facet_gaps
        )
        trace.warnings.append("r26_facet_gap_details_appended")
        trace.warnings = list(dict.fromkeys(trace.warnings))
    context = _current_user_context(request, output.next_state)
    if context:
        output.answer = context + "\n\n" + output.answer
    return output
