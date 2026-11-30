"""Opt-in R16: requirement-normalized retrieval, atomic claims, bounded repair.

The legacy strategies and R15 numeric/scope policy remain unchanged. Search
gaps are heuristics, not evidence of entailment. Every technical claim must
pass the existing deterministic boundary and a separate semantic verifier.
"""

from __future__ import annotations

import json
import time

from . import generation, r15_cost, r15_coverage, repair, understanding, validation
from .schemas import ConsultOutput, GenerationDraft, Trace
from .state_transitions import apply_transition
from .stateful_requirements import (
    R14Analysis,
    analysis_messages,
    build_stateful_plan,
    prepare_request,
)
from .workflow import _empty, _Run


def _coverage(plan, matches, accepted, report, draft):
    rows = r15_coverage.evaluate(
        plan,
        matches,
        accepted,
        report,
        draft_claim_count=len(draft.claims) if draft is not None else 0,
    )
    accepted.missing |= {row["requirement_id"] for row in rows if row["status"] != "complete"}
    return rows


def _prior(accepted):
    return GenerationDraft(
        claims=[c.model_copy(deep=True) for c in accepted.claims], clarification=""
    )


async def _draft(
    run, request, plan, state, matches, *, prior=None, targets=None, coverage_rows=None
):
    from . import r16_generation

    messages = r16_generation.answer_messages(
        request,
        plan,
        state,
        matches,
        prior=prior,
        targets=targets,
    )
    if prior is not None and coverage_rows is not None:
        # Only server-owned coverage fields and actual request anchors. Never
        # feed the verifier's free-text instructions or an unapproved claim
        # back to the generation model as evidence.
        actual = {a.id: a for a in plan.atoms}
        gaps = []
        for row in coverage_rows:
            sid = row["requirement_id"]
            if sid not in targets:
                continue
            for atom in row.get("r15_atoms", []):
                a = actual.get(atom["atom_id"])
                if a is None or a.subquestion_id != sid:
                    continue
                if atom["status"] != "complete":
                    gaps.append(
                        {
                            "requirement_id": sid,
                            "atom_id": a.id,
                            "request_quote": a.request_quote,
                            "status": atom["status"],
                        }
                    )
        payload = json.loads(messages[1][1])
        payload["missing_atoms"] = gaps
        messages[1] = ("user", json.dumps(generation._mask_data(payload), ensure_ascii=False))
    got = await run.call(GenerationDraft, messages)
    return generation.resolve_draft(got, matches) if got is not None else None


def _repair_additions(run, additions, accepted, targets, plan, matches, state, question):
    """Discard only independently unusable additions; never approve by filtering.

    All remaining claims still go through the semantic verifier and the
    original combine/validation boundary. Out-of-scope additions fail closed.
    """
    if additions is None or not targets or len(additions.claims) > 40:
        return None
    if any(c.subquestion_id not in targets for c in additions.claims):
        return None
    by_id = {m.evidence.id: m for m in matches}
    seen = {repair._text_key(c) for c in accepted.claims}
    kept = []
    for c in additions.claims:
        if c.status in {"needs_input", "no_evidence"}:
            if c.evidence_ids:
                return None
            continue
        key = repair._text_key(c)
        if key in seen:
            continue
        if not repair._valid_claim(c):
            continue
        if (
            validation._claim_issue(c, plan, by_id, state, question, require_review=True)
            is not None
        ):
            continue
        seen.add(key)
        kept.append(c)
    if len(kept) != len(additions.claims):
        run.trace.warnings.append("r16_unusable_repair_additions_removed")
    if not kept:
        return None
    return additions.model_copy(update={"claims": kept})


async def _raw_review(run, request, plan, state, matches, draft, *, prior=None):
    from . import r16_review

    if not r15_cost.has_reviewable_claim(draft):
        run.trace.warnings.append("r16_no_reviewable_claim")
        return None
    messages = r16_review.verification_messages(
        request,
        plan,
        state,
        matches,
        draft,
        prior=prior,
        safety_notices=validation.safety_notices(plan.risk_flags),
    )
    return await run.call(r16_review.R16Review, messages)


async def _review(run, request, plan, state, matches, draft):
    from . import r16_review

    raw = await _raw_review(run, request, plan, state, matches, draft)
    report = r16_review.to_guarded_report(plan, matches, draft, raw)
    if report is None:
        run.trace.warnings.append("r16_review_structure_invalid")
    return report


async def _retrieve(run, plan):
    from . import r16_retrieval

    matches, unresolved = await run.search(plan)
    gaps = r16_retrieval.retrieval_gaps(plan, matches, unresolved)
    ids = {s.id for s in plan.subquestions}
    gaps = (set(gaps) | set(unresolved)) & ids
    if gaps:
        run.trace.warnings.append("r16_initial_retrieval_gaps:" + ",".join(sorted(gaps)))
    if gaps and run.search_left and not run.trace.api_failed:
        focused = r16_retrieval.refocus(plan, gaps, matches)
        # No model-produced or stale requirement IDs may enter a new search.
        if focused.subquestions and {s.id for s in focused.subquestions} <= gaps:
            more, _ = await run.search(focused)
            merged, issues = repair.merge_evidence(
                matches, more, _empty(plan), plan, run.options.evidence_limit
            )
            run.trace.validation_issues.extend(issues)
            if merged:
                matches = merged
            run.trace.warnings.append("r16_focused_retrieval")
    return matches


async def _repair(run, request, plan, state, matches, draft, report, accepted, rows):
    """Only repair a local gap; retain the first approved claims and their proofs."""
    from . import r16_retrieval, r16_review

    original = (matches, draft, report, accepted, rows)
    if (
        draft is None
        or report is None
        or not report.safety_complete
        or run.model_left < 2
        or run.trace.api_failed
    ):
        return original
    targets, search_targets = repair.select_targets(plan, matches, accepted, rows)
    if not targets:
        return original
    candidate_matches = matches
    # A source that merely shares the subject may omit a requested comparison,
    # condition or procedure. Re-search only within the remaining active gaps.
    search_targets |= set(r16_retrieval.retrieval_gaps(plan, matches, set())) & targets
    if search_targets and run.search_left:
        focused = r16_retrieval.refocus(plan, search_targets, matches)
        if focused.subquestions and {s.id for s in focused.subquestions} <= search_targets:
            more, _ = await run.search(focused)
            merged, issues = repair.merge_evidence(
                matches,
                more,
                accepted,
                plan,
                run.options.evidence_limit,
            )
            run.trace.validation_issues.extend(issues)
            if merged:
                candidate_matches = merged
            run.trace.warnings.append("r16_repair_retrieval")
    targets &= {
        sid
        for match in candidate_matches
        if match.support in {"direct", "conditional"}
        for sid in match.subquestion_ids
    }
    if not targets or run.trace.api_failed:
        return original
    run.trace.warnings.append("r16_repair_attempted")
    run.trace.warnings.append("r16_repair_targets:" + ",".join(sorted(targets)))
    prior = _prior(accepted)
    additions = await _draft(
        run,
        request,
        plan,
        state,
        candidate_matches,
        prior=prior,
        targets=targets,
        coverage_rows=rows,
    )
    additions = _repair_additions(
        run, additions, accepted, targets, plan, candidate_matches, state, request.question
    )
    combined = repair.combine_draft(additions, accepted, targets) if additions is not None else None
    if combined is not None:
        raw = await _raw_review(
            run, request, plan, state, candidate_matches, additions, prior=prior
        )
        merged_report = r16_review.merge_repair_report(
            plan,
            candidate_matches,
            combined,
            raw,
            prior=prior,
            prior_report=report,
            prior_matches=matches,
            prior_accepted_indices=accepted.accepted_indices,
        )
        if merged_report is not None and merged_report.safety_complete:
            candidate = validation.validate(
                combined,
                plan,
                candidate_matches,
                state,
                request.question,
                report=merged_report,
                require_review=True,
            )
            run.trace.validation_issues.extend(candidate.issues)
            new_rows = _coverage(plan, candidate_matches, candidate, merged_report, combined)
            # Rechecking deterministic rules is cheap; semantic approval of
            # immutable prior claims is carried forward by merge_repair_report.
            # New claims need genuine accepted proof and no coverage regression.
            if repair.should_accept(accepted, candidate, rows, new_rows, targets):
                run.trace.path = "r16_partial_repair"
                run.trace.warnings.append("r16_repair_accepted")
                return candidate_matches, combined, merged_report, candidate, new_rows
    run.trace.warnings.append("r16_repair_rejected")
    return original


def _finalize(run, start, plan, state, matches, draft, report, accepted, rows):
    from .r16_generation import price_availability_notice

    trace = run.trace
    trace.requirement_coverage = rows
    if accepted.missing:
        trace.validation_issues.append("incomplete_requirements")
    question = validation.clarification(
        draft,
        plan,
        accepted.missing,
        report=report,
        conditional=any(c.status == "conditional" for c in accepted.claims),
    )
    state.pending_question = question
    state.unresolved = sorted(accepted.missing)
    state.relevant_evidence_ids = list(
        dict.fromkeys(r for claim in accepted.claims for r in claim.evidence_ids)
    )
    trace.evidence_ids = list(state.relevant_evidence_ids)
    sources = validation.sources_for(accepted.claims, matches)
    numbers = {e.id: i + 1 for i, e in enumerate(sources)}
    lines = [
        f"{c.text} [근거 {', '.join(str(numbers[r]) for r in c.evidence_ids)}]"
        for c in accepted.claims
    ]
    # Exact duplicate presentation is redundant, not new evidence. Keep the
    # underlying accepted claims/requirement attribution for the audit.
    lines = list(dict.fromkeys(lines))
    notices = []
    prefix_count = 0
    # This is a capability/availability limitation, not a technical claim or
    # proof of requirement completion; do not fabricate a source citation.
    notice = price_availability_notice(plan, state)
    if notice:
        lines.insert(0, notice)
        notices.insert(0, notice)
        prefix_count += 1
    if any(r.status == "cancelled" and r.turn == state.revision for r in state.request_records):
        lines.insert(0, "말씀하신 작업 취소를 이번 상담 범위에 반영했어요.")
        notices.insert(0, lines[0])
        prefix_count += 1
    if trace.api_failed:
        lines.append("상담 자료를 분석하거나 설명을 만드는 과정에서 오류가 발생했어요.")
        notices.append(lines[-1])
    if accepted.missing:
        lines.append("일부 요청은 확인된 근거나 적용 조건이 부족해 답을 확정하지 못했어요.")
        notices.append(lines[-1])
    safety = validation.safety_notices(plan.risk_flags)
    lines.extend(safety)
    notices.extend(safety)
    if not lines:
        lines.append("확인된 근거로 설명을 만들지 못했어요.")
        notices.append(lines[-1])
    trace.validation_issues = list(dict.fromkeys(trace.validation_issues))
    trace.warnings = list(dict.fromkeys(trace.warnings))
    trace.elapsed_ms = (time.perf_counter() - start) * 1000
    return ConsultOutput(
        answer="\n\n".join(lines),
        claims=accepted.claims,
        clarification=question,
        sources=sources,
        next_state=state,
        trace=trace,
        notices=notices if trace.strategy == "R27" else [],
        display_order=(
            [("notice", i) for i in range(prefix_count)]
            + [("claim", i) for i in range(len(accepted.claims))]
            + [("notice", i) for i in range(prefix_count, len(notices))]
        )
        if trace.strategy == "R27"
        else None,
    )


async def consult_r16(request, *, kb, model, search, options):
    from .r16_requirements import build_r16_plan

    start = time.perf_counter()
    trace = Trace(strategy="R16", path="r16_requirements")
    run = _Run(options, trace, model, search, kb, "hybrid")
    scoped = prepare_request(request)
    base = understanding.deterministic_plan(scoped)
    skip = r15_cost.simple_analysis_free(request, scoped, base)
    analysis = None
    if skip:
        trace.warnings.append("r16_simple_analysis_skipped")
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
    # State transition sees the normalized, active requirements. R14 directive
    # grounding/ownership checks are kept and cannot be bypassed by retrieval.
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
    matches = await _retrieve(run, plan)
    draft, report, accepted = None, None, _empty(plan)
    if matches and run.model_left >= 2 and not trace.api_failed:
        draft = await _draft(run, request, plan, state, matches)
        if draft is not None:
            report = await _review(run, request, plan, state, matches, draft)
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
        trace.warnings.append("r16_no_eligible_evidence_skip_generation")
    elif run.model_left < 2:
        trace.warnings.append("r16_generation_review_budget_limited")
    rows = _coverage(plan, matches, accepted, report, draft)
    matches, draft, report, accepted, rows = await _repair(
        run,
        request,
        plan,
        state,
        matches,
        draft,
        report,
        accepted,
        rows,
    )
    return _finalize(run, start, plan, state, matches, draft, report, accepted, rows)
