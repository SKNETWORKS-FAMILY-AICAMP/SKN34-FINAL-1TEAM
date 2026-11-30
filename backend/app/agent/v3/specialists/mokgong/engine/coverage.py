"""요구별 의미 검토와 실제 승인된 주장의 교차 확인."""

from __future__ import annotations

import re
from collections import Counter
from typing import Literal

from pydantic import ValidationError

from app.agent.v3 import check

from . import validation
from .schemas import Claim, EvidenceMatch, QuestionPlan, StrictModel, VerificationReport


class RequirementCheck(StrictModel):
    subquestion_id: str
    status: Literal["complete", "partial", "unanswered"]
    claim_indices: list[int]
    reason: str


class RequirementVerificationReport(VerificationReport):
    requirement_checks: list[RequirementCheck]


def _unique(values: list) -> bool:
    return len(values) == len(set(values))


def _report_checks(
    report: RequirementVerificationReport | None,
    requested: set[str],
) -> tuple[RequirementVerificationReport | None, list[str]]:
    if report is None:
        return None, ["requirement_report_missing"]
    if not isinstance(report, RequirementVerificationReport):
        return None, ["requirement_report_invalid"]
    try:
        # model_construct/model_copy로 검사를 우회한 입력도 신뢰하지 않는다.
        report = RequirementVerificationReport.model_validate(report.model_dump(), strict=True)
    except (ValidationError, TypeError, ValueError, AttributeError):
        return None, ["requirement_report_invalid"]
    issues: list[str] = []
    ids = [r.subquestion_id for r in report.requirement_checks]
    if not _unique(ids):
        issues.append("duplicate_requirement_check")
    if set(ids) - requested:
        issues.append("unknown_requirement_check")
    if requested - set(ids):
        issues.append("missing_requirement_check")
    missing = report.missing_subquestion_ids
    if not _unique(missing) or set(missing) - requested:
        issues.append("invalid_missing_requirement_ids")
    if set(missing) != {
        r.subquestion_id for r in report.requirement_checks if r.status != "complete"
    }:
        issues.append("requirement_missing_report_conflict")
    reviews = [r.claim_index for r in report.reviews]
    if not _unique(reviews) or set(reviews) != set(range(len(reviews))):
        # 원초안의 전체 인덱스를 검토해야 한다. 필터 뒤 배열 위치가 아니다.
        issues.append("invalid_claim_reviews")
    for item in report.requirement_checks:
        indices = item.claim_indices
        if not _unique(indices) or set(indices) - set(reviews):
            issues.append("invalid_requirement_claim_indices")
        if not item.reason.strip() or (item.status == "unanswered") != (not indices):
            issues.append("invalid_requirement_check")
    selected = [i for item in report.requirement_checks for i in item.claim_indices]
    if not _unique(selected):
        issues.append("duplicate_requirement_claim_index")
    return report, list(dict.fromkeys(issues))


def evaluate(
    plan: QuestionPlan,
    matches: list[EvidenceMatch],
    accepted: validation.Validated,
    report: RequirementVerificationReport | None,
    *,
    draft_claim_count: int | None = None,
) -> list[dict]:
    """승인 주장을 수정하지 않고 요구별 충족 판정과 고정 이유 코드만 반환한다.

    evidence_ids는 해당 요구에 실제 귀속된 유효 승인 주장에 사용된 정규 근거 ID다.
    accepted_claim_indices는 원초안 인덱스다. 검색 후보 전체 또는 E번호가 아니다.
    의미 판단은 검토 모델이 하며, 이 함수는 그 판정의 구조와 승인 여부를 검사한다.
    """
    ids = [s.id for s in plan.subquestions]
    requested = set(ids)
    global_issues: list[str] = []
    if not _unique(ids) or any(not s.id.strip() or not s.text.strip() for s in plan.subquestions):
        global_issues.append("invalid_requirement_plan")

    report, report_issues = _report_checks(report, requested)
    global_issues.extend(report_issues)
    checks = {r.subquestion_id: r for r in report.requirement_checks} if report else {}
    reviews = {r.claim_index: r for r in report.reviews} if report else {}
    report_missing = set(report.missing_subquestion_ids) if report else set()
    # 검토 목록 자체의 연속성만 검사하면 마지막 초안 주장들을 누락한
    # 짧은 검토 목록도 통과한다. 실제 원초안의 길이까지 대조한다.
    if (
        draft_claim_count is not None
        and report is not None
        and set(reviews) != set(range(draft_claim_count))
    ):
        global_issues.append("incomplete_draft_claim_review")
    if report is not None and not report.safety_complete:
        global_issues.append("safety_review_incomplete")

    # 정규 검색 결과를 받지만 잘못된 ID, 중복, 배경 자료는 충족 근거가 될 수 없다.
    counts = Counter(m.evidence.id for m in matches)
    by_id = {
        m.evidence.id: m
        for m in matches
        if (
            counts[m.evidence.id] == 1
            and m.evidence.id.strip()
            and m.evidence.stable_rid
            and m.evidence.doc_id
            and re.fullmatch(r"[0-9a-fA-F]{64}", m.evidence.source_sha)
            and m.support in {"direct", "conditional"}
            and validation._usable_evidence(m.evidence)
            and m.subquestion_ids
            and _unique(m.subquestion_ids)
            and set(m.subquestion_ids) <= requested
        )
    }
    if any(count > 1 for count in counts.values()):
        global_issues.append("duplicate_evidence_id")

    # Validated.claims의 위치와 원초안 인덱스는 다를 수 있다.
    indices = accepted.accepted_indices
    valid: dict[int, Claim] = {}
    invalid_by_requirement: set[str] = set()
    if (
        len(indices) != len(accepted.claims)
        or any(type(i) is not int or not 0 <= i < 40 for i in indices)
        or not _unique(indices)
        or indices != sorted(indices)
    ):
        global_issues.append("invalid_accepted_claim_indices")
    else:
        for i, claim in zip(indices, accepted.claims):
            if claim.subquestion_id not in requested:
                global_issues.append("unknown_accepted_requirement")
                continue
            refs = claim.evidence_ids
            if (
                claim.status not in {"answered", "conditional"}
                or not claim.text.strip()
                or not refs
                or not _unique(refs)
                or any(
                    ref not in by_id or claim.subquestion_id not in by_id[ref].subquestion_ids
                    for ref in refs
                )
                or (claim.status == "conditional" and not claim.applicability.strip())
                or (
                    claim.status != "conditional"
                    and any(by_id[ref].support == "conditional" for ref in refs)
                )
            ):
                invalid_by_requirement.add(claim.subquestion_id)
                continue
            valid[i] = claim
    if accepted.missing - requested:
        global_issues.append("invalid_accepted_missing_ids")

    # 조작된 교차 귀속은 보고서 전체의 complete 신뢰를 깨뜨린다.
    if report is not None:
        for item in report.requirement_checks:
            if any(
                i in valid and valid[i].subquestion_id != item.subquestion_id
                for i in item.claim_indices
            ):
                global_issues.append("requirement_claim_wrong_subquestion")
        if any(i not in reviews for i in valid):
            global_issues.append("accepted_claim_review_missing")

    result = []
    for sub in plan.subquestions:
        sid = sub.id
        reasons = list(global_issues)
        own = {i: c for i, c in valid.items() if c.subquestion_id == sid}
        used = list(dict.fromkeys(ref for c in own.values() for ref in c.evidence_ids))
        available = {ref for ref, m in by_id.items() if sid in m.subquestion_ids}
        if not available:
            reasons.append("no_eligible_evidence")
        elif available - set(used):
            reasons.append("eligible_evidence_unused")
        if not own:
            reasons.append("no_accepted_claim")
        if sid in invalid_by_requirement:
            reasons.append("accepted_claim_evidence_invalid")
        if sid in accepted.missing or sid in report_missing:
            reasons.append("requirement_marked_missing")

        item = checks.get(sid)
        # 검토 자체가 없거나 그 구조가 깨진 경우 의미 완결은 추정하지 않는다.
        status = "partial" if own else "unanswered"
        if item is not None:
            selected = set(item.claim_indices)
            selected_accepted = selected & set(own)
            if selected - set(own):
                reasons.append("requirement_claim_not_accepted")
            if set(own) - selected:
                reasons.append("accepted_claim_not_selected")
            approved = {
                i
                for i in selected_accepted
                if i in reviews
                and (reviews[i].supported and reviews[i].applicable and reviews[i].safe)
            }
            if selected_accepted - approved:
                reasons.append("requirement_claim_review_not_approved")
            if item.status == "unanswered":
                status = "unanswered"
                reasons.append("requirement_review_unanswered")
            elif item.status == "partial":
                status = "partial" if approved else "unanswered"
                reasons.append("requirement_review_partial")
            else:
                status = "partial" if approved else "unanswered"
                blockers = (
                    global_issues
                    or sid in invalid_by_requirement
                    or sid in accepted.missing
                    or sid in report_missing
                    or not selected
                    or selected != approved
                )
                if not blockers:
                    status = "complete"
                else:
                    reasons.append("requirement_completion_unconfirmed")
        result.append(
            {
                "requirement_id": sid,
                "text": check.mask(sub.text),
                "status": status,
                "evidence_ids": used,
                "accepted_claim_indices": list(own),
                "reason_codes": list(dict.fromkeys(reasons)),
            }
        )
    return result
