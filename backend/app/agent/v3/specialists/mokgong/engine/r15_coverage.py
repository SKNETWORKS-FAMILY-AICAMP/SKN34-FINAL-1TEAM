"""R15 원자 요구의 의미 판정과 실제 승인 주장/인용 교차 확인."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Literal

from pydantic import ValidationError

from app.agent.v3 import check

from . import coverage, generation, validation
from .r15_requirements import R15Plan, RequirementAtom
from .schemas import (
    Claim,
    ConsultationState,
    ConsultInput,
    EvidenceMatch,
    GenerationDraft,
    QuestionPlan,
    StrictModel,
)

Status = Literal["complete", "partial", "unanswered"]

_GLOBAL_REASONS = {
    "invalid_requirement_plan",
    "requirement_report_missing",
    "requirement_report_invalid",
    "duplicate_requirement_check",
    "unknown_requirement_check",
    "missing_requirement_check",
    "invalid_missing_requirement_ids",
    "requirement_missing_report_conflict",
    "invalid_claim_reviews",
    "invalid_requirement_claim_indices",
    "invalid_requirement_check",
    "duplicate_requirement_claim_index",
    "incomplete_draft_claim_review",
    "safety_review_incomplete",
    "duplicate_evidence_id",
    "invalid_accepted_claim_indices",
    "unknown_accepted_requirement",
    "invalid_accepted_missing_ids",
    "requirement_claim_wrong_subquestion",
    "accepted_claim_review_missing",
}


class ClaimSupport(StrictModel):
    claim_index: int
    claim_quote: str


class CitationCheck(StrictModel):
    claim_index: int
    evidence_id: str
    claim_quote: str
    evidence_quote: str
    status: Literal["entailed", "partial", "wrong"]
    condition_quote: str
    reason: str


class DetailCheck(StrictModel):
    """필수 조건/절차에 해당하는 실제 근거 본문과 답변 기여를 확인."""

    kind: Literal["condition", "procedure"]
    evidence_id: str
    evidence_quote: str
    status: Status
    claim_supports: list[ClaimSupport]
    reason: str


class AtomCheck(StrictModel):
    atom_id: str
    subquestion_id: str
    status: Status
    claim_supports: list[ClaimSupport]
    conditions_preserved: bool
    important_details: list[DetailCheck]
    reason: str


class R15VerificationReport(coverage.RequirementVerificationReport):
    atom_checks: list[AtomCheck]
    citation_checks: list[CitationCheck]


def verification_messages(
    request: ConsultInput,
    plan: QuestionPlan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    *,
    safety_notices: list[str] | None = None,
) -> list[tuple[str, str]]:
    messages = generation.verification_messages(
        request,
        plan,
        state,
        matches,
        draft,
        safety_notices=safety_notices,
    )
    if getattr(plan, "validation_revision", "") == "R15":
        messages[0] = ("system", messages[0][1] + "\n\n" + generation.prompt("verify_r15"))
    return messages


def _strict_report(report):
    if not isinstance(report, R15VerificationReport):
        return None
    try:
        return R15VerificationReport.model_validate(report.model_dump(warnings=False), strict=True)
    except (ValidationError, TypeError, ValueError, AttributeError):
        return None


def _legacy(report: R15VerificationReport) -> coverage.RequirementVerificationReport:
    # 기존 StrictModel에 새 필드를 그대로 넣으면 전체 검토가 invalid가 된다.
    return coverage.RequirementVerificationReport.model_validate(
        report.model_dump(include=set(coverage.RequirementVerificationReport.model_fields)),
        strict=True,
    )


def _literal(quote: str, text: str) -> bool:
    if not quote or quote != quote.strip() or check.mask(quote) != quote or quote not in text:
        return False
    # 짧은 일반 단어만 인용해 복합 주장 전체가 검증됐다고 표시하지 않는다.
    return len(re.sub(r"[\W_]", "", quote)) >= min(6, len(re.sub(r"[\W_]", "", text)))


def _covers_text(text: str, quotes: list[str]) -> bool:
    covered = set()
    for quote in quotes:
        if not _literal(quote, text) or text.count(quote) != 1:
            return False
        offset = text.index(quote)
        covered.update(range(offset, offset + len(quote)))
    return all(i in covered for i, ch in enumerate(text) if ch.isalnum())


def _match_map(matches: list[EvidenceMatch], ids: set[str]) -> dict[str, EvidenceMatch]:
    counts = Counter(m.evidence.id for m in matches)
    return {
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
            and math.isfinite(m.score)
            and m.subquestion_ids
            and len(m.subquestion_ids) == len(set(m.subquestion_ids))
            and set(m.subquestion_ids) <= ids
        )
    }


def _positive(review) -> bool:
    return review.supported and review.applicable and review.safe


def _citation_map(report, review_ids: set[int]) -> dict[int, list[CitationCheck]] | None:
    out: dict[int, list[CitationCheck]] = {}
    for c in report.citation_checks:
        # Unknown claim ownership is a global structural error. Repeated evidence
        # for a known claim is local: keep every row, then _citation_ok rejects
        # that claim through its exact cardinality and identity check.
        if c.claim_index not in review_ids:
            return None
        out.setdefault(c.claim_index, []).append(c)
    return out


# A verifier may quote only a subordinate clause, not its main predicate.
# Recognize explicit conditional/concessive verb endings on that literal span.
# Full claim condition, applicability, source scope and semantic checks remain.
_CONDITIONAL_FRAGMENT = re.compile(
    r"(?<=[가-힣])(?:다면|려면|더라도|않으면|으면|았으면|었으면|는다면|ㄴ다면)$"
)


def _condition_proof(quote: str, claim: Claim) -> bool:
    if not _literal(quote, claim.text):
        return False
    if not validation._condition_expressed(claim.text, claim.applicability):
        return False
    return validation._condition_expressed(quote, claim.applicability) or bool(
        _CONDITIONAL_FRAGMENT.search(quote.rstrip(" ,.!?。"))
    )


def _citation_ok(
    claim: Claim,
    checks: list[CitationCheck],
    aliases: dict[str, str],
    matches: dict[str, EvidenceMatch],
) -> bool:
    refs = claim.evidence_ids
    if (
        claim.status not in {"answered", "conditional"}
        or not refs
        or len(refs) != len(set(refs))
        or any(ref not in matches or ref not in aliases for ref in refs)
        or {c.evidence_id for c in checks} != {aliases[ref] for ref in refs}
        or len(checks) != len(refs)
    ):
        return False
    by_alias = {aliases[ref]: matches[ref] for ref in refs}
    for c in checks:
        match = by_alias[c.evidence_id]
        if (
            c.status != "entailed"
            or not c.reason.strip()
            or claim.subquestion_id not in match.subquestion_ids
            or not _literal(c.claim_quote, claim.text)
            or not _literal(c.evidence_quote, validation.evidence_text(match.evidence))
        ):
            return False
        if claim.status == "conditional" or match.support == "conditional":
            # 조건은 applicability 메타만으로는 고객에게 전달되지 않는다.
            if (
                claim.status != "conditional"
                or not claim.applicability.strip()
                or not _condition_proof(c.condition_quote, claim)
            ):
                return False
        elif c.condition_quote and not _literal(c.condition_quote, claim.text):
            return False
    return _covers_text(claim.text, [c.claim_quote for c in checks])


def guard_review(
    plan: QuestionPlan,
    matches: list[EvidenceMatch],
    draft: GenerationDraft,
    report: R15VerificationReport | None,
) -> R15VerificationReport | None:
    """기존 validate 이전에 실제 초안 인용을 대조해 승인 후보만 제한한다.

    원자 요구 누락은 기존에 유효한 부분 주장까지 제거하는 사유가 아니다.
    인용/검토 구조 오류와 실제 인용이 확인되지 않는 주장만 차단한다.
    """
    if getattr(plan, "validation_revision", "") != "R15":
        return report
    checked = _strict_report(report)
    if checked is None:
        return None
    ids = {s.id for s in plan.subquestions}
    legacy, issues = coverage._report_checks(_legacy(checked), ids)
    if legacy is None or issues or len(ids) != len(plan.subquestions):
        return None
    reviews = {r.claim_index: r for r in checked.reviews}
    if set(reviews) != set(range(len(draft.claims))) or len(draft.claims) > 40:
        return None
    citations = _citation_map(checked, set(reviews))
    if citations is None:
        return None
    valid_matches = _match_map(matches, ids)
    aliases = generation.evidence_aliases(matches)
    result = []
    for review in checked.reviews:
        i = review.claim_index
        claim = draft.claims[i]
        if _positive(review) and (
            claim.subquestion_id not in ids
            or not _citation_ok(claim, citations.get(i, []), aliases, valid_matches)
        ):
            result.append(
                review.model_copy(
                    update={
                        "supported": False,
                        "issue": "r15_citation_unconfirmed",
                    }
                )
            )
        else:
            result.append(review)
    return checked.model_copy(update={"reviews": result})


def _atoms(plan: QuestionPlan) -> dict[str, RequirementAtom] | None:
    if not isinstance(plan, R15Plan):
        return None
    subs = {s.id: s for s in plan.subquestions}
    if len(subs) != len(plan.subquestions):
        return None
    # focused_plan은 전체 atoms 필드를 보존한다. 현재 요구만 검토한다.
    selected = [a for a in plan.atoms if a.subquestion_id in subs]
    if len({a.id for a in selected}) != len(selected):
        return None
    out = {}
    for sid, sub in subs.items():
        own = [a for a in selected if a.subquestion_id == sid]
        root = [a for a in own if a.kind == "request"]
        if (
            len(root) != 1
            or root[0].request_quote != sub.request_quote
            or not sub.request_quote
            or plan.requested_scope.count(sub.request_quote) != 1
        ):
            return None
        if any(
            not a.id.strip()
            or not a.request_quote.strip()
            or a.request_quote not in sub.request_quote
            for a in own
        ):
            return None
        out.update({a.id: a for a in own})
    return out


def _support(
    supports: list[ClaimSupport],
    sid: str,
    selected: set[int],
    accepted: dict[int, Claim],
    reviews: dict,
    citation_ok: set[int],
    *,
    evidence_id: str | None = None,
) -> tuple[set[int], list[str], set[tuple[int, str]]]:
    """실제 승인 주장의 귀속과 정확한 본문을 확인. 의미는 검토 모델이 판정."""
    good: set[int] = set()
    problems: list[str] = []
    quotes: set[tuple[int, str]] = set()
    for proof in supports:
        i = proof.claim_index
        key = i, proof.claim_quote
        if key in quotes or i not in reviews or i not in selected:
            problems.append("r15_invalid_claim_proof")
            continue
        quotes.add(key)
        c = accepted.get(i)
        if c is None:
            problems.append("r15_claim_not_accepted")
            continue
        if (
            c.subquestion_id != sid
            or not _literal(proof.claim_quote, c.text)
            or (evidence_id is not None and evidence_id not in c.evidence_ids)
        ):
            problems.append("r15_invalid_claim_proof")
            continue
        if i not in citation_ok or not _positive(reviews[i]):
            problems.append("r15_citation_unconfirmed")
            continue
        good.add(i)
    return good, list(dict.fromkeys(problems)), quotes


def _detail(
    item: DetailCheck,
    sid: str,
    selected: set[int],
    accepted: dict[int, Claim],
    reviews: dict,
    citation_ok: set[int],
    by_alias: dict[str, EvidenceMatch],
) -> tuple[dict, set[int], bool]:
    match = by_alias.get(item.evidence_id)
    if (
        match is None
        or sid not in match.subquestion_ids
        or not _literal(item.evidence_quote, validation.evidence_text(match.evidence))
        or not item.reason.strip()
        or (item.status == "unanswered") != (not item.claim_supports)
    ):
        return (
            {"kind": item.kind, "status": "unanswered", "reason_codes": ["r15_invalid_detail"]},
            set(),
            True,
        )
    good, problems, _ = _support(
        item.claim_supports,
        sid,
        selected,
        accepted,
        reviews,
        citation_ok,
        evidence_id=match.evidence.id,
    )
    status = "unanswered"
    if good:
        status = "complete" if item.status == "complete" and not problems else "partial"
    if item.status != "complete":
        problems.append("r15_detail_incomplete")
    return (
        {
            "kind": item.kind,
            "status": status,
            "evidence_id": match.evidence.id,
            "accepted_claim_indices": sorted(good),
            "reason_codes": list(dict.fromkeys(problems)),
        },
        good,
        "r15_invalid_claim_proof" in problems,
    )


def evaluate(
    plan: QuestionPlan,
    matches: list[EvidenceMatch],
    accepted: validation.Validated,
    report: coverage.RequirementVerificationReport | None,
    *,
    draft_claim_count: int | None = None,
) -> list[dict]:
    """기존 coverage 결과보다 상향하지 않고 실제 원자 충족을 교차 검증한다."""
    if getattr(plan, "validation_revision", "") != "R15":
        return coverage.evaluate(
            plan, matches, accepted, report, draft_claim_count=draft_claim_count
        )
    checked = _strict_report(report)
    legacy = _legacy(checked) if checked is not None else None
    rows = coverage.evaluate(plan, matches, accepted, legacy, draft_claim_count=draft_claim_count)
    if checked is None:
        # legacy 호환 이유 코드로 구조 오류를 표시한다. repair는 이를 회복하지 않는다.
        if report is not None:
            for row in rows:
                row["reason_codes"].append("requirement_report_invalid")
        return rows
    atoms = _atoms(plan)
    review_ids = {r.claim_index for r in checked.reviews}
    reviews = {r.claim_index: r for r in checked.reviews}
    citations = _citation_map(checked, review_ids)
    checks = {a.atom_id: a for a in checked.atom_checks}
    invalid = (
        atoms is None
        or citations is None
        or len(checks) != len(checked.atom_checks)
        or set(checks) != set(atoms or {})
        or any(
            c.subquestion_id != atoms[c.atom_id].subquestion_id
            for c in checks.values()
            if atoms is not None and c.atom_id in atoms
        )
    )
    if invalid:
        for row in rows:
            if row["status"] == "complete":
                row["status"] = "partial"
            row["reason_codes"] = list(
                dict.fromkeys([*row["reason_codes"], "requirement_report_invalid"])
            )
        return rows

    ids = {s.id for s in plan.subquestions}
    accepted_by_index = dict(zip(accepted.accepted_indices, accepted.claims))
    valid_matches = _match_map(matches, ids)
    aliases = generation.evidence_aliases(matches)
    by_alias = {aliases[rid]: m for rid, m in valid_matches.items()}
    approved_citations = {
        i
        for i, c in accepted_by_index.items()
        if i in reviews
        and _positive(reviews[i])
        and _citation_ok(c, citations.get(i, []), aliases, valid_matches)
    }
    legacy_checks = {r.subquestion_id: r for r in checked.requirement_checks}
    global_invalid = any(set(row["reason_codes"]) & _GLOBAL_REASONS for row in rows)
    for row in rows:
        sid = row["requirement_id"]
        legacy_check = legacy_checks.get(sid)
        selected = set(legacy_check.claim_indices) if legacy_check else set()
        used = set()
        details = []
        facet_quotes: set[tuple[int, str]] = set()
        structural = False
        for atom in (a for a in atoms.values() if a.subquestion_id == sid):
            item = checks[atom.id]
            good, problems, proof_quotes = _support(
                item.claim_supports,
                sid,
                selected,
                accepted_by_index,
                reviews,
                approved_citations,
            )
            if not item.reason.strip() or (item.status == "unanswered") != (
                not item.claim_supports
            ):
                problems.append("r15_invalid_atom_status")
                structural = True
            if atom.kind == "facet":
                # 서로 다른 명시 세부 요청을 동일한 인용 부분 하나로
                # 복사해 완결 처리하지 않는다. 한 claim의 다른 부분은 허용.
                if facet_quotes & proof_quotes:
                    problems.append("r15_reused_facet_proof")
                facet_quotes.update(proof_quotes)
            if not item.conditions_preserved:
                problems.append("r15_condition_incomplete")
            detail_rows = []
            seen_details = set()
            for d in item.important_details:
                key = d.kind, d.evidence_id, d.evidence_quote
                if key in seen_details:
                    structural = True
                    problems.append("r15_duplicate_detail")
                    continue
                seen_details.add(key)
                detail_row, detail_used, bad = _detail(
                    d,
                    sid,
                    selected,
                    accepted_by_index,
                    reviews,
                    approved_citations,
                    by_alias,
                )
                structural |= bad
                detail_rows.append(detail_row)
                used.update(detail_used)
                if detail_row["status"] != "complete":
                    problems.append("r15_detail_incomplete")
            used.update(good)
            structural |= "r15_invalid_claim_proof" in problems
            status = "unanswered"
            if good:
                status = "complete" if item.status == "complete" and not problems else "partial"
            if item.status != "complete":
                problems.append("r15_atom_incomplete")
            details.append(
                {
                    "atom_id": atom.id,
                    "kind": atom.kind,
                    "request_quote": check.mask(atom.request_quote),
                    "status": status,
                    "accepted_claim_indices": sorted(good),
                    "reason_codes": list(dict.fromkeys(problems)),
                    "important_details": detail_rows,
                }
            )
        row["r15_atoms"] = details
        own = set(row["accepted_claim_indices"])
        reasons = row["reason_codes"]
        if own - approved_citations:
            reasons.append("requirement_claim_review_not_approved")
        if own - used:
            reasons.append("accepted_claim_not_selected")
        if structural:
            global_invalid = True
        all_complete = bool(details) and all(a["status"] == "complete" for a in details)
        if not all_complete or own - approved_citations or own - used:
            if row["status"] == "complete":
                row["status"] = "partial" if used else "unanswered"
            elif row["status"] == "partial" and not used:
                row["status"] = "unanswered"
            reasons.append("requirement_completion_unconfirmed")
        row["reason_codes"] = list(dict.fromkeys(reasons))
    if global_invalid:
        # 다른 요구의 실제 인용이나 claim으로 조작된 세부 판정은
        # 전역 구조 오류다. 유효한 부분 답은 유지하되 complete는 금지.
        for row in rows:
            if row["status"] == "complete":
                row["status"] = "partial"
            for atom in row["r15_atoms"]:
                if atom["status"] == "complete":
                    atom["status"] = "partial"
                    atom["reason_codes"].append("r15_global_review_invalid")
                for detail in atom["important_details"]:
                    if detail["status"] == "complete":
                        detail["status"] = "partial"
                        detail["reason_codes"].append("r15_global_review_invalid")
            row["reason_codes"] = list(
                dict.fromkeys([*row["reason_codes"], "requirement_report_invalid"])
            )
    return rows
