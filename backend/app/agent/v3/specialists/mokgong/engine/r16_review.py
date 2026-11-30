"""R16 한 독립 주장/한 근거 전체 의미 검토를 R15 승인 경계에 연결."""

from __future__ import annotations

from pydantic import ValidationError

from . import coverage, generation, r15_coverage, repair
from .coverage import RequirementCheck
from .r15_coverage import AtomCheck, CitationCheck, R15VerificationReport
from .r15_requirements import R15Plan
from .schemas import (
    ClaimReview,
    ConsultationState,
    ConsultInput,
    EvidenceMatch,
    GenerationDraft,
    StrictModel,
)


class R16ClaimCheck(ClaimReview):
    # supported=true는 이 단일 출처가 claim 전체를 함의한다는 명시 판정이다.
    evidence_id: str
    evidence_quote: str
    condition_quote: str


class R16Review(StrictModel):
    reviews: list[R16ClaimCheck]
    requirement_checks: list[RequirementCheck]
    atom_checks: list[AtomCheck]
    missing_subquestion_ids: list[str]
    safety_complete: bool
    clarification_necessary: bool
    combination_safe: bool


def verification_messages(
    request: ConsultInput,
    plan: R15Plan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    *,
    prior: GenerationDraft | None = None,
    safety_notices: list[str] | None = None,
) -> list[tuple[str, str]]:
    result = generation.messages(
        "verify_r16",
        {
            "question": request.question,
            "plan": plan.model_dump(exclude={"fact_updates"}),
            "confirmed_facts": [f.model_dump() for f in state.confirmed_facts],
            "user_constraints": state.constraints,
            "user_preferences": state.preferences,
            "evidence": generation._evidence_data(matches),
            "draft": generation._draft_data(draft, matches),
            "prior_approved_draft": generation._draft_data(prior, matches),
            "new_claim_index_offset": len(prior.claims) if prior else 0,
            "fixed_safety_notices": safety_notices or [],
        },
    )
    result[0] = ("system", generation.prompt("verify") + "\n\n" + result[0][1])
    return result


def _strict(result: R16Review | None) -> R16Review | None:
    if not isinstance(result, R16Review):
        return None
    try:
        return R16Review.model_validate(result.model_dump(warnings=False), strict=True)
    except (ValidationError, TypeError, ValueError, AttributeError):
        return None


def _checks(
    draft: GenerationDraft,
    matches: list[EvidenceMatch],
    checked: R16Review,
    offset: int,
) -> tuple[list[ClaimReview], list[CitationCheck]] | None:
    indices = [r.claim_index for r in checked.reviews]
    if len(indices) != len(set(indices)) or set(indices) != set(range(offset, len(draft.claims))):
        return None
    aliases = generation.evidence_aliases(matches)
    reviews: list[ClaimReview] = []
    citations: list[CitationCheck] = []
    for row in checked.reviews:
        claim = draft.claims[row.claim_index]
        review = ClaimReview(
            claim_index=row.claim_index,
            supported=row.supported,
            applicable=row.applicable,
            safe=row.safe,
            issue=row.issue,
        )
        if row.supported and row.applicable and row.safe:
            # supported는 개별 명제 전체에 대해서만 허용. 잘못된 ID, 복합
            # 출처, 빈/가짜 인용은 일부 관련 문구로 구제하지 않는다.
            if (
                len(claim.evidence_ids) != 1
                or aliases.get(claim.evidence_ids[0]) != row.evidence_id
                or not row.evidence_quote.strip()
            ):
                review = review.model_copy(
                    update={
                        "supported": False,
                        "issue": "r16_single_source_unconfirmed",
                    }
                )
            else:
                # 단일 출처 전체 의미 판정에 한해 검토 대상의 정확한
                # 서버 보유 문장을 사용한다. source/condition quote는 모델의
                # 실제 문자열을 유지하여 기존 guard가 literal 검사한다.
                citations.append(
                    CitationCheck(
                        claim_index=row.claim_index,
                        evidence_id=row.evidence_id,
                        claim_quote=claim.text.strip(),
                        evidence_quote=row.evidence_quote,
                        status="entailed",
                        condition_quote=row.condition_quote,
                        reason=row.issue.strip() or "whole_claim_supported",
                    )
                )
        reviews.append(review)
    return reviews, citations


def _coverage_well_formed(
    plan: R15Plan, draft: GenerationDraft, report: R15VerificationReport
) -> bool:
    """충족 판정 구조와 독립 주장 검토 구조를 분리한다."""
    ids = {sub.id for sub in plan.subquestions}
    legacy, issues = coverage._report_checks(r15_coverage._legacy(report), ids)
    if legacy is None or issues:
        return False
    atoms = r15_coverage._atoms(plan)
    checks = {a.atom_id: a for a in report.atom_checks}
    if atoms is None or len(checks) != len(report.atom_checks) or checks.keys() != atoms.keys():
        return False
    selected = {r.subquestion_id: set(r.claim_indices) for r in report.requirement_checks}
    for r in report.requirement_checks:
        if any(draft.claims[i].subquestion_id != r.subquestion_id for i in r.claim_indices):
            return False
    for aid, item in checks.items():
        sid = atoms[aid].subquestion_id
        if (
            item.subquestion_id != sid
            or not item.reason.strip()
            or (item.status == "unanswered") != (not item.claim_supports)
        ):
            return False
        groups = [item.claim_supports, *(d.claim_supports for d in item.important_details)]
        for group in groups:
            if any(p.claim_index not in selected[sid] for p in group):
                return False
    return True


def _unconfirmed_coverage(plan: R15Plan, report: R15VerificationReport) -> R15VerificationReport:
    """잘못된 충족 판정은 전부 미확인 처리하고 인용/안전 검토는 보존한다.

    원래 모델의 coverage 증거를 수정하여 긍정 판정을 만들어 내지 않는다.
    승인 주장의 귀속/문구는 이후 기존 검증에서 독립적으로 확인된다.
    """
    reason = "r16_coverage_structure_unconfirmed"
    return report.model_copy(
        update={
            "requirement_checks": [
                RequirementCheck(
                    subquestion_id=s.id,
                    status="unanswered",
                    claim_indices=[],
                    reason=reason,
                )
                for s in plan.subquestions
            ],
            "atom_checks": [
                AtomCheck(
                    atom_id=a.id,
                    subquestion_id=a.subquestion_id,
                    status="unanswered",
                    claim_supports=[],
                    conditions_preserved=False,
                    important_details=[],
                    reason=reason,
                )
                for a in plan.atoms
                if a.subquestion_id in {s.id for s in plan.subquestions}
            ],
            "missing_subquestion_ids": [s.id for s in plan.subquestions],
        }
    )


def _guard(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    checked: R16Review,
    reviews: list[ClaimReview],
    citations: list[CitationCheck],
) -> R15VerificationReport | None:
    report = R15VerificationReport(
        reviews=sorted(reviews, key=lambda row: row.claim_index),
        citation_checks=citations,
        atom_checks=checked.atom_checks,
        requirement_checks=checked.requirement_checks,
        missing_subquestion_ids=checked.missing_subquestion_ids,
        safety_complete=checked.safety_complete,
        clarification_necessary=checked.clarification_necessary,
    )
    # 검토 인덱스/인용 구조는 기존 guard에서 그대로 fail closed. coverage만
    # 비정상인 경우에는 어떤 요구도 완결 처리하지 않고 검토 자체를 유지한다.
    if not _coverage_well_formed(plan, draft, report):
        report = _unconfirmed_coverage(plan, report)
    guarded = r15_coverage.guard_review(plan, matches, draft, report)
    if guarded is None:
        return None
    # 모델이 동일 문장을 다른 요구에 반복하고 모두 승인한 경우에도 출력은
    # 한 번만 허용한다. 원래 귀속을 바꾸지 않고 후속 중복을 거절한다.
    seen = set()
    unique_reviews = []
    for row in guarded.reviews:
        if row.supported and row.applicable and row.safe:
            key = repair._text_key(draft.claims[row.claim_index])
            if key in seen:
                row = row.model_copy(update={"supported": False, "issue": "r16_duplicate_claim"})
            else:
                seen.add(key)
        unique_reviews.append(row)
    return guarded.model_copy(update={"reviews": unique_reviews})


def _well_formed(plan: R15Plan, draft: GenerationDraft, matches: list[EvidenceMatch]) -> bool:
    if not isinstance(plan, R15Plan) or plan.validation_revision != "R15":
        return False
    ids = [m.evidence.id for m in matches]
    return (
        len(ids) == len(set(ids))
        and len(draft.claims) <= 40
        and r15_coverage._atoms(plan) is not None
    )


def to_guarded_report(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    result: R16Review | None,
) -> R15VerificationReport | None:
    checked = _strict(result)
    if checked is None or not _well_formed(plan, draft, matches):
        return None
    if not checked.combination_safe:
        return None
    converted = _checks(draft, matches, checked, 0)
    if converted is None:
        return None
    return _guard(plan, matches, draft, checked, *converted)


def _locked_sources(
    prior: GenerationDraft,
    plan: R15Plan,
    old_matches: list[EvidenceMatch],
    matches: list[EvidenceMatch],
) -> bool:
    ids = {s.id for s in plan.subquestions}
    old = r15_coverage._match_map(old_matches, ids)
    new = r15_coverage._match_map(matches, ids)
    for c in prior.claims:
        if len(c.evidence_ids) != 1:
            return False
        rid = c.evidence_ids[0]
        if rid not in old or rid not in new:
            return False
        before, after = old[rid], new[rid]
        if (
            before.evidence != after.evidence
            or before.support != after.support
            or c.subquestion_id not in before.subquestion_ids
            or not set(before.subquestion_ids) <= set(after.subquestion_ids)
        ):
            return False
    return True


def merge_repair_report(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    combined_draft: GenerationDraft,
    result: R16Review | None,
    *,
    prior: GenerationDraft,
    prior_report: R15VerificationReport,
    prior_matches: list[EvidenceMatch],
    prior_accepted_indices: list[int],
) -> R15VerificationReport | None:
    """기존 승인 주장 검토 재사용. 신규 검토는 합쳐진 인덱스만 사용한다.

    호출자는 기존 validate의 실제 승인 claims 및 accepted_indices를 전달해야 한다.
    반환 report에도 guard를 다시 적용한다. 이후 전체 validate 및 coverage와
    기존 승인 유지 여부는 호출자가 검사한다.
    """
    checked = _strict(result)
    previous = r15_coverage._strict_report(prior_report)
    if (
        checked is None
        or previous is None
        or not checked.combination_safe
        or not checked.safety_complete
        or not previous.safety_complete
        or not _well_formed(plan, combined_draft, matches)
    ):
        return None
    offset = len(prior.claims)
    indices = prior_accepted_indices
    if (
        len(indices) != offset
        or indices != sorted(set(indices))
        or any(type(i) is not int or i < 0 for i in indices)
        or offset >= len(combined_draft.claims)
        or combined_draft.claims[:offset] != prior.claims
        or not _locked_sources(prior, plan, prior_matches, matches)
    ):
        return None
    # 정확 표기 반복은 의미 검토가 놓치더라도 거절한다.
    keys = [repair._text_key(c) for c in combined_draft.claims]
    if not all(keys) or len(keys) != len(set(keys)):
        return None
    old_alias = generation.evidence_aliases(prior_matches)
    new_alias = generation.evidence_aliases(matches)
    reviews_by_index = {r.claim_index: r for r in previous.reviews}
    if len(reviews_by_index) != len(previous.reviews):
        return None
    citations_by_index = r15_coverage._citation_map(previous, set(reviews_by_index))
    if citations_by_index is None:
        return None
    reviews: list[ClaimReview] = []
    citations: list[CitationCheck] = []
    for new_i, old_i in enumerate(indices):
        c = prior.claims[new_i]
        row = reviews_by_index.get(old_i)
        old_cites = citations_by_index.get(old_i, [])
        if (
            row is None
            or not (row.supported and row.applicable and row.safe)
            or len(old_cites) != 1
        ):
            return None
        old_cite = old_cites[0]
        rid = c.evidence_ids[0]
        # 기존 승인 R16 인용의 전체 본문과 동일한지 검사한다.
        if old_cite.claim_quote != c.text or old_cite.evidence_id != old_alias.get(rid):
            return None
        reviews.append(row.model_copy(update={"claim_index": new_i}))
        citations.append(
            old_cite.model_copy(
                update={
                    "claim_index": new_i,
                    "evidence_id": new_alias[rid],
                }
            )
        )
    converted = _checks(combined_draft, matches, checked, offset)
    if converted is None:
        return None
    new_reviews, new_citations = converted
    guarded = _guard(
        plan,
        matches,
        combined_draft,
        checked,
        [*reviews, *new_reviews],
        [*citations, *new_citations],
    )
    if guarded is None:
        return None
    # 기존 승인 인용이 재매핑되며 손상됐으면 복구 후보 전체를 거절한다.
    if any(
        not (r.supported and r.applicable and r.safe)
        for r in guarded.reviews
        if r.claim_index < offset
    ):
        return None
    return guarded
