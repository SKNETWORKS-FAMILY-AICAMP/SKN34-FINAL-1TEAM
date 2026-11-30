"""목공 독립 상담: 제한된 분석·검색·생성·검증 흐름."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel

from . import generation, understanding, validation
from .schemas import (
    ConsultationState,
    ConsultInput,
    ConsultOptions,
    ConsultOutput,
    EvidenceMatch,
    GenerationDraft,
    KnowledgeIndex,
    ModelPort,
    QuestionPlan,
    SearchPort,
    Trace,
    VerificationReport,
)
from .state import apply_plan

T = TypeVar("T", bound=BaseModel)


@dataclass
class _Run:
    options: ConsultOptions
    trace: Trace
    model: ModelPort
    searcher: SearchPort
    kb: KnowledgeIndex
    mode: str

    @property
    def model_left(self) -> int:
        return self.options.max_model_calls - self.trace.model_calls

    @property
    def search_left(self) -> int:
        return self.options.max_search_calls - self.trace.search_calls

    async def call(self, schema: type[T], messages: list[tuple[str, str]]) -> T | None:
        if self.model_left <= 0:
            self.trace.warnings.append("model_budget_exhausted")
            return None
        self.trace.model_calls += 1
        try:
            got = await self.model.structured(schema, messages)
            # 주입 어댑터의 응답도 strict 재검사. model_construct 등 우회 방지.
            data = got.model_dump() if isinstance(got, BaseModel) else got
            return schema.model_validate(data, strict=True)
        except Exception as exc:  # noqa: BLE001
            self.trace.api_failed = True
            self.trace.errors.append(f"model:{schema.__name__}:{type(exc).__name__}")
            return None

    async def search(self, plan: QuestionPlan) -> tuple[list[EvidenceMatch], set[str]]:
        if self.search_left <= 0:
            self.trace.warnings.append("search_budget_exhausted")
            return [], {s.id for s in plan.subquestions}
        self.trace.search_calls += 1
        try:
            got = await self.searcher.search(
                self.kb,
                generation.search_plan(plan),
                mode=self.mode,
                limit=self.options.evidence_limit,
            )
            self.trace.dense_used |= got.dense_used
            self.trace.reranker_used |= got.reranker_used
            self.trace.warnings.extend(got.warnings[:30])
            if "query_embedding_failed_bm25_fallback" in got.warnings:
                self.trace.api_failed = True
                self.trace.errors.append("search:query_embedding_failed")
            if got.mode != self.mode:
                self.trace.warnings.append("search_mode_changed")
            matches, issues = validation.canonical_matches(
                got, self.kb, plan, self.options.evidence_limit
            )
            self.trace.validation_issues.extend(issues)
            # 검색 자체의 부족 판정에 더해 실제 허용 근거가 없는 요청도 계산한다.
            supported = {sid for m in matches for sid in m.subquestion_ids}
            missing = ({s.id for s in plan.subquestions} - supported) | (
                set(got.unresolved_subquestions) & {s.id for s in plan.subquestions}
            )
            return matches, missing
        except Exception as exc:  # noqa: BLE001
            self.trace.api_failed = True
            self.trace.errors.append(f"search:{type(exc).__name__}")
            return [], {s.id for s in plan.subquestions}


def _mode(strategy: str) -> str:
    return {
        "B1": "bm25",
        "B2": "hybrid",
        "B3": "rerank",
        "B4": "rerank",
        "B5": "rerank",
        "oracle": "oracle",
        "R12": "hybrid",
        "R13": "hybrid",
        "R14": "hybrid",
        "R15": "hybrid",
    }[strategy]


async def _understand(
    run: _Run,
    request: ConsultInput,
    base: QuestionPlan,
) -> QuestionPlan:
    draft = await run.call(QuestionPlan, generation.understanding_messages(request, base))
    return understanding.merge_plan(request, base, draft) if draft is not None else base


async def _generate(
    run: _Run,
    request: ConsultInput,
    plan: QuestionPlan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    *,
    repair: list[str] | None = None,
    prior: GenerationDraft | None = None,
) -> GenerationDraft | None:
    messages = generation.answer_messages(request, plan, state, matches, repair=repair, prior=prior)
    if run.options.strategy == "R15":
        messages[0] = ("system", messages[0][1] + "\n\n" + generation.prompt("answer_r15"))
    draft = await run.call(GenerationDraft, messages)
    return generation.resolve_draft(draft, matches) if draft is not None else None


async def _verify(
    run: _Run,
    request: ConsultInput,
    plan: QuestionPlan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    *,
    repair_review: bool = False,
) -> VerificationReport | None:
    if run.options.strategy == "R15":
        from . import r15_cost, r15_coverage

        if not r15_cost.has_reviewable_claim(draft):
            run.trace.warnings.append("r15_no_reviewable_claim")
            return None
        messages = r15_coverage.verification_messages(
            request,
            plan,
            state,
            matches,
            draft,
            safety_notices=validation.safety_notices(plan.risk_flags),
        )
        if repair_review:
            messages[0] = (
                "system",
                messages[0][1] + "\n\n기존 승인 주장과 새 주장 사이의 중복, 상충 조건을 확인한다. "
                "중복 또는 상충하는 새 주장은 승인하지 않는다.",
            )
        result = await run.call(r15_coverage.R15VerificationReport, messages)
        guarded = r15_coverage.guard_review(plan, matches, draft, result)
        if guarded is None:
            run.trace.warnings.append("r15_review_structure_invalid")
        return guarded
    schema = VerificationReport
    if getattr(plan, "requirement_mode", False):
        from .coverage import RequirementVerificationReport

        schema = RequirementVerificationReport
    return await run.call(
        schema,
        generation.verification_messages(
            request,
            plan,
            state,
            matches,
            draft,
            safety_notices=validation.safety_notices(plan.risk_flags),
        ),
    )


def _empty(plan: QuestionPlan) -> validation.Validated:
    return validation.Validated([], [], {s.id for s in plan.subquestions}, [])


async def consult(
    request: ConsultInput,
    *,
    kb: KnowledgeIndex,
    model: ModelPort,
    search: SearchPort,
    options: ConsultOptions | None = None,
) -> ConsultOutput:
    """상담 요청을 독립 처리한다. 외부 업무 실행·저장·확정 권한은 없다."""
    start = time.perf_counter()
    options = options or ConsultOptions()
    if options.strategy == "R26":
        from .r26_workflow import consult_r26

        return await consult_r26(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R27":
        from .r27_workflow import consult_r27

        return await consult_r27(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R25":
        from .r25_workflow import consult_r25

        return await consult_r25(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R24":
        from .r24_workflow import consult_r24

        return await consult_r24(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R23":
        from .r23_workflow import consult_r23

        return await consult_r23(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R22":
        from .r22_workflow import consult_r22

        return await consult_r22(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R21":
        from .r21_workflow import consult_r21

        return await consult_r21(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R20":
        from .r20_workflow import consult_r20

        return await consult_r20(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R19":
        from .r19_workflow import consult_r19

        return await consult_r19(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R18":
        from .r18_workflow import consult_r18

        return await consult_r18(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R17":
        from .r17_workflow import consult_r17

        return await consult_r17(request, kb=kb, model=model, search=search, options=options)
    if options.strategy == "R16":
        from .r16_workflow import consult_r16

        return await consult_r16(request, kb=kb, model=model, search=search, options=options)
    trace = Trace(strategy=options.strategy)
    run = _Run(options, trace, model, search, kb, _mode(options.strategy))
    r15 = options.strategy == "R15"
    r14 = options.strategy in {"R14", "R15"}
    scoped = request
    if r14:
        from .stateful_requirements import prepare_request

        scoped = prepare_request(request)
    base = understanding.deterministic_plan(scoped)
    plan = base
    b5 = options.strategy == "B5"
    r13 = options.strategy in {"R13", "R14", "R15"}
    r12 = options.strategy in {"R12", "R13", "R14", "R15"}
    # B4/B5의 기존 실행 흐름과 P2 직접 생성 비교의 검증 옵션은 독립한다.
    compare_verification = (
        options.verification_mode if options.strategy in {"B1", "B2", "B3", "oracle"} else "default"
    )
    selective_review = compare_verification == "selective"
    structured = options.strategy == "B4" or (b5 and understanding.needs_analysis(request, base))
    # B1/2/3/Oracle은 직접 생성 기준선. B4는 이해+생성.
    trace.path = "risk" if base.risk_flags else ("complex" if structured else "fast")
    if options.strategy != "B5":
        trace.path = "structured" if structured else "direct"
    if r14:
        from .state_transitions import apply_transition
        from .stateful_requirements import R14Analysis, analysis_messages, build_stateful_plan

        skip_analysis = False
        if r15:
            from . import r15_cost

            skip_analysis = r15_cost.simple_analysis_free(request, scoped, base)
            if skip_analysis:
                trace.warnings.append("r15_simple_analysis_skipped")
        analysis = (
            await run.call(R14Analysis, analysis_messages(request, scoped, base))
            if run.model_left >= 3 and not skip_analysis
            else None
        )
        if analysis is None and not skip_analysis:
            trace.requirement_analysis_fallback = True
            trace.warnings.append("requirement_analysis_unavailable")
        plan = build_stateful_plan(request, scoped, base, analysis)
        if r15:
            from .r15_requirements import build_r15_plan

            plan = build_r15_plan(request, plan)
        trace.requirement_analysis_rejected_count = plan.analysis_rejected_count
        if plan.analysis_fallback and not skip_analysis:
            trace.requirement_analysis_fallback = True
            trace.warnings.append("requirement_analysis_fallback")
        trace.path = "stateful_requirements"
        state, state_issues = apply_transition(
            request,
            scoped,
            plan,
            analysis.directives if analysis is not None else [],
        )
    elif r12:
        # 개선 1~2만 비교: 요구 분석 1회, 검색 1회, 생성 1회, 검토 1회.
        # 재검색·재생성 및 별도 상태 갱신 경로는 이 전략에 추가하지 않는다.
        from .requirements import RequirementAnalysis, analysis_messages, build_plan

        analysis = (
            await run.call(RequirementAnalysis, analysis_messages(request, base))
            if run.model_left >= 3
            else None
        )
        if analysis is None:
            trace.requirement_analysis_fallback = True
            trace.warnings.append("requirement_analysis_unavailable")
        plan = build_plan(request, base, analysis)
        trace.requirement_analysis_rejected_count = plan.analysis_rejected_count
        if plan.analysis_fallback:
            trace.requirement_analysis_fallback = True
            trace.warnings.append("requirement_analysis_fallback")
        trace.path = "requirements"
    elif structured and run.model_left >= 2:
        plan = await _understand(run, request, base)
    elif structured:
        trace.warnings.append("understanding_budget_limited")
    if not r14:
        state, state_issues = apply_plan(request, plan)
    trace.validation_issues.extend(state_issues)

    if r14 and not plan.subquestions:
        # 현재 기술 질문이 없는 상태 변경만 처리. 근거 없이 기술 결론을 생성하지 않는다.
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
            answer=answer,
            claims=[],
            clarification="",
            sources=[],
            next_state=state,
            trace=trace,
        )

    matches, unresolved = await run.search(plan)
    # 빠른 경로의 근거 부족만으로도 complex로 전환할 수 있다.
    if b5 and not structured and unresolved and run.model_left >= 3 and run.search_left:
        structured = True
        trace.path = "complex"
        plan = await _understand(run, request, base)
        state, state_issues = apply_plan(request, plan)
        trace.validation_issues.extend(state_issues)
        # 분석 후 ID가 달라질 수 있으므로 기존 근거를 무조건 재사용하지 않는다.
        # 검색 한도가 남은 경우에만 새 계획으로 검색한다.
        if run.search_left:
            matches, unresolved = await run.search(plan)
        else:
            matches, unresolved = [], {s.id for s in plan.subquestions}
    elif b5 and unresolved and run.search_left:
        more, _ = await run.search(understanding.focused_plan(plan, unresolved))
        matches, issues = validation.merge_matches(matches, more, kb, plan, options.evidence_limit)
        trace.validation_issues.extend(issues)

    # B5 complex/risk는 별도 검증 필요. 한도 부족이면 검증 없는 결과를 승인하지 않는다.
    require_review = (
        r12
        or (b5 and (structured or bool(plan.risk_flags)))
        or compare_verification == "always"
        or (selective_review and bool(plan.risk_flags))
    )
    if compare_verification in {"always", "selective"}:
        trace.path = "direct_verified" if require_review else "direct_selective"
    if b5 and plan.risk_flags:
        trace.path = "risk"
    if r15 and not matches:
        trace.warnings.append("r15_no_eligible_evidence_skip_generation")
        draft = None
    else:
        draft = await _generate(run, request, plan, state, matches)
    review = None
    accepted = _empty(plan)
    accepted_matches = matches
    if draft is not None:
        if require_review:
            review = await _verify(run, request, plan, state, matches, draft)
        accepted = validation.validate(
            draft,
            plan,
            matches,
            state,
            request.question,
            report=review,
            require_review=require_review,
        )
        trace.validation_issues.extend(accepted.issues)

    # 빠른 경로 검증 실패 시 생성된 답을 버리지 않고 복합 검증 경로로 승격.
    # 원래 요청 ID를 유지하여 검색 근거와 질문 연결이 어긋나지 않게 한다.
    if (
        (b5 or selective_review)
        and not require_review
        and draft is not None
        and (accepted.missing or any("semantic_review_required" in x for x in accepted.issues))
        and run.model_left >= 1
    ):
        trace.path = "complex" if b5 else "direct_verified"
        require_review = True
        review = await _verify(run, request, plan, state, matches, draft)
        accepted = validation.validate(
            draft,
            plan,
            matches,
            state,
            request.question,
            report=review,
            require_review=True,
        )
        trace.validation_issues.extend(accepted.issues)

    # 누락된 요청만 최대 한 번 검색하고 수정 1회 + 별도 검증 1회.
    if b5 and draft is not None and (accepted.missing or accepted.issues) and run.model_left >= 2:
        if accepted.missing and run.search_left:
            more, _ = await run.search(understanding.focused_plan(plan, accepted.missing))
            matches, issues = validation.merge_matches(
                matches, more, kb, plan, options.evidence_limit
            )
            trace.validation_issues.extend(issues)
        repaired = await _generate(
            run, request, plan, state, matches, repair=accepted.issues, prior=draft
        )
        if repaired is not None:
            checked = await _verify(run, request, plan, state, matches, repaired)
            repaired_result = validation.validate(
                repaired,
                plan,
                matches,
                state,
                request.question,
                report=checked,
                require_review=True,
            )
            trace.validation_issues.extend(repaired_result.issues)
            # 새 수정이 기존 검증된 응답을 더 많이 잃으면 기존 부분답을 보존한다.
            if (len(repaired_result.missing), -len(repaired_result.claims)) <= (
                len(accepted.missing),
                -len(accepted.claims),
            ):
                draft, review, accepted = repaired, checked, repaired_result
                accepted_matches = matches
        trace.path = "risk" if plan.risk_flags else "complex"

    # R13만 요구별 미충족을 회복한다. 초기 R12 결과와 인용은 잠근다.
    if r13 and draft is not None and review is not None and review.safety_complete:
        from . import repair
        from .coverage import RequirementVerificationReport, evaluate

        if r15:
            from . import r15_cost, r15_coverage

            evaluate = r15_coverage.evaluate
        old_coverage = evaluate(
            plan, accepted_matches, accepted, review, draft_claim_count=len(draft.claims)
        )
        if r15:
            accepted.missing |= {
                row["requirement_id"] for row in old_coverage if row["status"] != "complete"
            }
        targets, search_targets = repair.select_targets(
            plan, accepted_matches, accepted, old_coverage
        )
        if targets and run.model_left >= 2 and not trace.api_failed:
            candidate_matches = accepted_matches
            if search_targets and run.search_left:
                more, _ = await run.search(understanding.focused_plan(plan, search_targets))
                candidate_matches, issues = repair.merge_evidence(
                    accepted_matches, more, accepted, plan, options.evidence_limit
                )
                trace.validation_issues.extend(issues)
            targets &= {
                sid
                for match in candidate_matches
                if match.support in {"direct", "conditional"}
                for sid in match.subquestion_ids
            }
            if targets and not trace.api_failed:
                trace.path = "requirements_repair"
                trace.warnings.append("r13_repair_attempted")
                trace.warnings.append("r13_repair_targets:" + ",".join(sorted(targets)))
                messages = repair.repair_messages(
                    request, plan, state, candidate_matches, accepted, old_coverage, targets
                )
                if r15:
                    messages = r15_cost.repair_messages(messages, old_coverage, targets)
                additions = await run.call(GenerationDraft, messages)
                combined = (
                    repair.combine_draft(
                        generation.resolve_draft(additions, candidate_matches), accepted, targets
                    )
                    if additions is not None
                    else None
                )
                if combined is not None:
                    messages = generation.verification_messages(
                        request,
                        plan,
                        state,
                        candidate_matches,
                        combined,
                        safety_notices=validation.safety_notices(plan.risk_flags),
                    )
                    messages[0] = (
                        "system",
                        messages[0][1]
                        + "\n\n수정 후보 전체에서 중복 주장과 상충하는 기술 조건을 확인한다. "
                        "이전에 검증된 주장과 충돌하거나 같은 내용을 반복하는 새 주장은 "
                        "승인하지 않는다. 기존 요구별 검토 및 인용 기준을 완화하지 않는다.",
                    )
                    if r15:
                        checked = await _verify(
                            run,
                            request,
                            plan,
                            state,
                            candidate_matches,
                            combined,
                            repair_review=True,
                        )
                    else:
                        checked = await run.call(RequirementVerificationReport, messages)
                    if checked is not None and checked.safety_complete:
                        candidate = validation.validate(
                            combined,
                            plan,
                            candidate_matches,
                            state,
                            request.question,
                            report=checked,
                            require_review=True,
                        )
                        trace.validation_issues.extend(candidate.issues)
                        candidate_coverage = evaluate(
                            plan,
                            candidate_matches,
                            candidate,
                            checked,
                            draft_claim_count=len(combined.claims),
                        )
                        if r15:
                            candidate.missing |= {
                                row["requirement_id"]
                                for row in candidate_coverage
                                if row["status"] != "complete"
                            }
                        if repair.should_accept(
                            accepted, candidate, old_coverage, candidate_coverage, targets
                        ) and (
                            not r15
                            or r15_cost.repair_progress(
                                accepted, candidate, old_coverage, candidate_coverage, targets
                            )
                        ):
                            draft, review, accepted = combined, checked, candidate
                            accepted_matches = candidate_matches
                            trace.warnings.append("r13_repair_accepted")
                if "r13_repair_accepted" not in trace.warnings:
                    trace.warnings.append("r13_repair_rejected")
            else:
                trace.warnings.append("r13_repair_no_eligible_evidence")

    # 오류 자체를 숨기거나 스텁을 실제 성공으로 표현하지 않는다.
    if r12:
        from .coverage import evaluate

        if r15:
            from .r15_coverage import evaluate

        trace.requirement_coverage = evaluate(
            plan,
            accepted_matches,
            accepted,
            review,
            draft_claim_count=len(draft.claims) if draft is not None else 0,
        )
        incomplete = {
            item["requirement_id"]
            for item in trace.requirement_coverage
            if item["status"] != "complete"
        }
        accepted.missing |= incomplete
        if incomplete:
            trace.validation_issues.append("incomplete_requirements")
    final_claims = accepted.claims
    question = validation.clarification(
        draft,
        plan,
        accepted.missing,
        report=review,
        conditional=any(c.status == "conditional" for c in final_claims),
    )
    state.pending_question = question
    state.unresolved = sorted(accepted.missing)
    state.relevant_evidence_ids = list(
        dict.fromkeys(r for claim in final_claims for r in claim.evidence_ids)
    )
    trace.evidence_ids = list(state.relevant_evidence_ids)
    final_sources = validation.sources_for(final_claims, accepted_matches)
    numbers = {e.id: i + 1 for i, e in enumerate(final_sources)}
    lines = [
        f"{c.text} [근거 {', '.join(str(numbers[r]) for r in c.evidence_ids)}]"
        for c in final_claims
    ]
    if r14 and any(
        r.status == "cancelled" and r.turn == state.revision for r in state.request_records
    ):
        # 사용자 취소 지시의 상담 범위 반영만 확인한다. 실제 공사/견적 변경을 주장하지 않는다.
        lines.insert(0, "말씀하신 작업 취소를 이번 상담 범위에 반영했어요.")
    if trace.api_failed:
        lines.append("상담 자료를 분석하거나 설명을 만드는 과정에서 오류가 발생했어요.")
    if accepted.missing:
        lines.append("일부 요청은 확인된 근거나 적용 조건이 부족해 답을 확정하지 못했어요.")
    lines.extend(validation.safety_notices(plan.risk_flags))
    if not lines:
        lines.append("확인된 근거로 설명을 만들지 못했어요.")
    trace.validation_issues = list(dict.fromkeys(trace.validation_issues))
    trace.warnings = list(dict.fromkeys(trace.warnings))
    trace.elapsed_ms = (time.perf_counter() - start) * 1000
    return ConsultOutput(
        answer="\n\n".join(lines),
        claims=final_claims,
        clarification=question,
        sources=final_sources,
        next_state=state,
        trace=trace,
    )
