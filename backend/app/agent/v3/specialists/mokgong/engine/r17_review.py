"""R17 독립 의미 검토: 실제 선택 ID만 기존 승인 자료로 변환."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from . import generation, r15_coverage, r15_requirements, r16_review, r17_generation, repair
from .coverage import RequirementCheck
from .r15_coverage import (
    AtomCheck,
    CitationCheck,
    ClaimSupport,
    DetailCheck,
    R15VerificationReport,
)
from .r15_requirements import R15Plan
from .schemas import (
    ClaimReview,
    ConsultationState,
    ConsultInput,
    EvidenceMatch,
    GenerationDraft,
    StrictModel,
)

Status = Literal["complete", "partial", "unanswered"]


class R17ClaimCheck(ClaimReview):
    source_span_id: str
    condition_span_id: str


class R17DetailCheck(StrictModel):
    kind: Literal["condition", "procedure"]
    source_span_id: str
    status: Status
    claim_span_ids: list[str]
    reason: str


class R17AtomCheck(StrictModel):
    atom_id: str
    subquestion_id: str
    status: Status
    claim_span_ids: list[str]
    conditions_preserved: bool
    important_details: list[R17DetailCheck]
    reason: str


class R17Review(StrictModel):
    reviews: list[R17ClaimCheck]
    requirement_checks: list[RequirementCheck]
    atom_checks: list[R17AtomCheck]
    safety_complete: bool
    clarification_necessary: bool
    combination_safe: bool


@dataclass(frozen=True)
class ClaimSpan:
    id: str
    claim_index: int
    text: str


def claim_spans(draft: GenerationDraft) -> tuple[dict[str, ClaimSpan], dict[str, ClaimSpan]]:
    """본문의 실제 문장/조건 구간만 제공한다. 빈 조건이나 가공 문구 생성 금지."""
    proofs: dict[str, ClaimSpan] = {}
    conditions: dict[str, ClaimSpan] = {}
    for i, claim in enumerate(draft.claims):
        if claim.status not in {"answered", "conditional"}:
            continue
        text = claim.text.strip()
        if not r15_coverage._literal(text, claim.text):
            continue
        # 원자 주장의 전체 의미를 승인 후보로 선택할 수 있다.
        key = f"C{i}.T0"
        proofs[key] = ClaimSpan(key, i, text)
        ranges = r17_generation.literal_ranges(claim.text)
        if len(ranges) > 1:
            for n, (a, b) in enumerate(ranges, 1):
                value = claim.text[a:b]
                if r15_coverage._literal(value, claim.text):
                    key = f"C{i}.T{n}"
                    proofs[key] = ClaimSpan(key, i, value)
        condition = claim.applicability
        # R16처럼 모델이 applicability/condition_quote를 두 번 복사하는
        # 정확도에 의존하지 않는다. 실제 본문에서 기존 guard가 인정할 수
        # 있는 연속 구간만 후보화하며, 독립 검토기가 의미 일치를 판단한다.
        # 후보 등록은 승인이나 조건 의미의 추론이 아니다.
        if claim.status == "conditional" and condition.strip():
            candidates = []
            if condition == condition.strip() and condition in claim.text:
                candidates.append(condition)
            candidates.extend(claim.text[a:b] for a, b in ranges)
            candidates.append(text)
            n = 0
            for value in dict.fromkeys(candidates):
                if r15_coverage._condition_proof(value, claim):
                    n += 1
                    key = f"C{i}.A{n}"
                    conditions[key] = ClaimSpan(key, i, value)
    return proofs, conditions


def verification_messages(
    request: ConsultInput,
    plan: R15Plan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    *,
    safety_notices: list[str] | None = None,
) -> list[tuple[str, str]]:
    valid = r17_generation.resolved_valid(draft, plan, matches)
    spans = r17_generation.source_spans(plan, matches) if valid else {}
    proofs, conditions = claim_spans(draft) if valid else ({}, {})
    rows = []
    if valid:
        for i, (claim, selected) in enumerate(
            zip(draft.claims, draft.selected_span_ids, strict=True)
        ):
            row = claim.model_dump(exclude={"evidence_ids"})
            row.update(
                {
                    "claim_index": i,
                    "selected_source_span_id": selected,
                    # 전체 본문 T0은 text와 동일하여 복사하지 않는다.
                    "whole_claim_span_id": f"C{i}.T0" if f"C{i}.T0" in proofs else "",
                    "claim_parts": [
                        {"span_id": p.id, "text": p.text}
                        for p in proofs.values()
                        if p.claim_index == i and not p.id.endswith(".T0")
                    ],
                    "condition_spans": [
                        {"span_id": p.id, "text": p.text}
                        for p in conditions.values()
                        if p.claim_index == i
                    ],
                }
            )
            rows.append(row)
    return generation.messages(
        "verify_r17",
        {
            **r17_generation.context_payload(request, plan, state),
            "draft": rows,
            "draft_selection_valid": valid,
            "evidence": r17_generation.evidence_payload(plan, matches, spans),
            "fixed_safety_notices": safety_notices or [],
        },
    )


def _strict(result: R17Review | None) -> R17Review | None:
    if not isinstance(result, R17Review):
        return None
    try:
        return R17Review.model_validate(result.model_dump(warnings=False), strict=True)
    except (ValidationError, TypeError, ValueError, AttributeError):
        return None


def _claim_reviews(
    draft: r17_generation.R17ResolvedDraft,
    matches: list[EvidenceMatch],
    checked: R17Review,
    source_spans: dict[str, r17_generation.SourceSpan],
    conditions: dict[str, ClaimSpan],
) -> tuple[list[ClaimReview], list[CitationCheck]] | None:
    indices = [r.claim_index for r in checked.reviews]
    if len(indices) != len(set(indices)) or set(indices) != set(range(len(draft.claims))):
        return None
    by_id = {m.evidence.id: m for m in matches}
    reviews = []
    citations = []
    for row in sorted(checked.reviews, key=lambda r: r.claim_index):
        i = row.claim_index
        claim = draft.claims[i]
        review = ClaimReview(
            claim_index=i,
            supported=row.supported,
            applicable=row.applicable,
            safe=row.safe,
            issue=row.issue,
        )
        if row.supported and row.applicable and row.safe:
            span = source_spans.get(row.source_span_id)
            valid = bool(
                span is not None
                and row.source_span_id == draft.selected_span_ids[i]
                and claim.evidence_ids == [span.evidence_id]
                and claim.subquestion_id in by_id[span.evidence_id].subquestion_ids
                and claim.status in {"answered", "conditional"}
            )
            condition_quote = ""
            if valid and (
                claim.status == "conditional" or by_id[span.evidence_id].support == "conditional"
            ):
                condition = conditions.get(row.condition_span_id)
                valid = bool(
                    claim.status == "conditional"
                    and condition is not None
                    and condition.claim_index == i
                    and r15_coverage._condition_proof(condition.text, claim)
                )
                if valid:
                    condition_quote = condition.text
            elif valid and row.condition_span_id:
                valid = False
            if valid:
                # 모델이 명시적으로 주장 전체를 승인하고 실제 선택 ID를
                # 확인한 경우에만 서버의 원문 범위를 정확히 연결한다.
                citations.append(
                    CitationCheck(
                        claim_index=i,
                        evidence_id=span.alias,
                        claim_quote=claim.text.strip(),
                        evidence_quote=span.text,
                        status="entailed",
                        condition_quote=condition_quote,
                        reason=row.issue.strip() or "selected_span_whole_claim_supported",
                    )
                )
            else:
                review = review.model_copy(
                    update={
                        "supported": False,
                        "issue": "r17_selected_span_unconfirmed",
                    }
                )
        reviews.append(review)
    return reviews, citations


def _coverage_proofs(
    span_ids: list[str],
    sid: str,
    draft: GenerationDraft,
    proofs: dict[str, ClaimSpan],
) -> list[ClaimSupport] | None:
    if len(span_ids) != len(set(span_ids)):
        return None
    result = []
    for sid_proof in span_ids:
        proof = proofs.get(sid_proof)
        if proof is None or draft.claims[proof.claim_index].subquestion_id != sid:
            return None
        result.append(ClaimSupport(claim_index=proof.claim_index, claim_quote=proof.text))
    return result


def _same_quote_root_for_facet(plan: R15Plan, facet):
    """같은 owner의 단일 root/facet이 정확히 같은 요청일 때만 root를 돌려준다."""
    if facet.kind != "facet" or not r15_requirements.validate_relation_graph(plan):
        return None
    own = [atom for atom in plan.atoms if atom.subquestion_id == facet.subquestion_id]
    roots = [atom for atom in own if atom.kind == "request"]
    facets = [atom for atom in own if atom.kind == "facet"]
    if len(roots) != 1 or len(facets) != 1:
        return None
    root = roots[0]
    if (
        root.role != "request"
        or root.relation != "root"
        or facet.role != "facet"
        or facet.relation != "part_of"
        or root.request_quote != facet.request_quote
        or root.related_atom_ids != [facet.id]
        or facet.related_atom_ids != [root.id]
    ):
        return None
    return root


def _atom_checks(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    draft: r17_generation.R17ResolvedDraft,
    checked: R17Review,
    spans: dict[str, r17_generation.SourceSpan],
    proofs: dict[str, ClaimSpan],
) -> list[AtomCheck] | None:
    atoms = r15_coverage._atoms(plan)
    if atoms is None:
        return None
    indices = [a.atom_id for a in checked.atom_checks]
    if len(indices) != len(set(indices)) or not set(indices).issubset(atoms):
        return None
    checked_by_id = {row.atom_id: row for row in checked.atom_checks}
    for atom_id, atom in atoms.items():
        if atom_id in checked_by_id:
            continue
        root = _same_quote_root_for_facet(plan, atom)
        root_check = checked_by_id.get(root.id) if root is not None else None
        if root_check is None or root_check.subquestion_id != atom.subquestion_id:
            return None
        checked_by_id[atom_id] = root_check.model_copy(
            update={"atom_id": atom_id},
            deep=True,
        )
    checked_rows = [checked_by_id[atom_id] for atom_id in atoms]
    by_id = {m.evidence.id: m for m in matches}
    result = []
    for row in checked_rows:
        sid = row.subquestion_id
        if atoms[row.atom_id].subquestion_id != sid:
            return None
        own = _coverage_proofs(row.claim_span_ids, sid, draft, proofs)
        if own is None:
            return None
        details = []
        for detail in row.important_details:
            span = spans.get(detail.source_span_id)
            if span is None or sid not in by_id[span.evidence_id].subquestion_ids:
                return None
            supports = _coverage_proofs(detail.claim_span_ids, sid, draft, proofs)
            if supports is None:
                return None
            # 실제 해당 주장에 선택된 source 범위에 상세 증거가
            # 포함된 경우만 긍정 기여를 연결한다. 원문 다른 부분으로 구제 금지.
            for support in supports:
                selected = spans.get(draft.selected_span_ids[support.claim_index])
                if (
                    selected is None
                    or selected.evidence_id != span.evidence_id
                    or not selected.start <= span.start < span.end <= selected.end
                ):
                    return None
            details.append(
                DetailCheck(
                    kind=detail.kind,
                    evidence_id=span.alias,
                    evidence_quote=span.text,
                    status=detail.status,
                    claim_supports=supports,
                    reason=detail.reason,
                )
            )
        result.append(
            AtomCheck(
                atom_id=row.atom_id,
                subquestion_id=sid,
                status=row.status,
                claim_supports=own,
                conditions_preserved=row.conditions_preserved,
                important_details=details,
                reason=row.reason,
            )
        )
    return result


def _align_requirement_claim_indices(
    plan: R15Plan,
    draft: GenerationDraft,
    report: R15VerificationReport,
) -> R15VerificationReport | None:
    """검증된 원자 근거 인덱스의 누락분만 요구사항 요약에 연결한다."""
    atoms = r15_coverage._atoms(plan)
    if atoms is None:
        return None
    verified = {
        row.claim_index for row in report.reviews if row.supported and row.applicable and row.safe
    } & {row.claim_index for row in report.citation_checks if row.status == "entailed"}
    required_by_subquestion: dict[str, set[int]] = {}
    for check in report.atom_checks:
        atom = atoms.get(check.atom_id)
        if atom is None or atom.subquestion_id != check.subquestion_id:
            return None
        groups = [
            check.claim_supports,
            *(detail.claim_supports for detail in check.important_details),
        ]
        for group in groups:
            for support in group:
                index = support.claim_index
                quote = support.claim_quote.strip()
                if (
                    type(index) is int
                    and 0 <= index < len(draft.claims)
                    and index in verified
                    and quote
                    and quote in draft.claims[index].text
                    and draft.claims[index].subquestion_id == check.subquestion_id
                ):
                    required_by_subquestion.setdefault(check.subquestion_id, set()).add(index)

    aligned = []
    seen_subquestions = set()
    for row in report.requirement_checks:
        sid = row.subquestion_id
        current = list(row.claim_indices)
        if sid in seen_subquestions or len(current) != len(set(current)):
            return None
        if any(type(index) is not int for index in current):
            return None
        seen_subquestions.add(sid)
        missing = sorted(required_by_subquestion.get(sid, set()) - set(current))
        if missing:
            row = row.model_copy(
                update={"claim_indices": [*current, *missing]},
                deep=True,
            )
        aligned.append(row)
    if set(required_by_subquestion) - seen_subquestions:
        return None
    return report.model_copy(update={"requirement_checks": aligned}, deep=True)


def to_guarded_report(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    result: R17Review | None,
) -> R15VerificationReport | None:
    """독립 의미 판정과 실제 선택만 기존 R15 guard에 전달한다."""
    checked = _strict(result)
    if (
        checked is None
        or not checked.combination_safe
        or not r17_generation.resolved_valid(draft, plan, matches)
    ):
        return None
    spans = r17_generation.source_spans(plan, matches)
    proofs, conditions = claim_spans(draft)
    converted = _claim_reviews(draft, matches, checked, spans, conditions)
    if converted is None:
        return None
    reviews, citations = converted
    atom_checks = _atom_checks(plan, matches, draft, checked, spans, proofs)
    report = R15VerificationReport(
        reviews=reviews,
        citation_checks=citations,
        atom_checks=atom_checks or [],
        requirement_checks=checked.requirement_checks,
        # 모델이 명시한 완결 상태에서만 결정한다. 별도의 중복 ID 목록을
        # 다시 받아쓰지 않는다. 불완전/유효하지 않은 구조는 아래에서 내린다.
        missing_subquestion_ids=[
            r.subquestion_id for r in checked.requirement_checks if r.status != "complete"
        ],
        safety_complete=checked.safety_complete,
        clarification_necessary=checked.clarification_necessary,
    )
    if atom_checks is not None:
        aligned = _align_requirement_claim_indices(plan, draft, report)
        if aligned is None:
            report = r16_review._unconfirmed_coverage(plan, report)
        else:
            report = aligned
    if atom_checks is None or not r16_review._coverage_well_formed(plan, draft, report):
        report = r16_review._unconfirmed_coverage(plan, report)
    guarded = r15_coverage.guard_review(plan, matches, draft, report)
    if guarded is None:
        return None
    seen = set()
    unique_reviews = []
    for row in guarded.reviews:
        if row.supported and row.applicable and row.safe:
            key = repair._text_key(draft.claims[row.claim_index])
            if key in seen:
                row = row.model_copy(update={"supported": False, "issue": "r17_duplicate_claim"})
            else:
                seen.add(key)
        unique_reviews.append(row)
    return guarded.model_copy(update={"reviews": unique_reviews})
