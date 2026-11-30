"""R13의 누락 요구 선택, 근거 잠금 및 추가 주장 채택 경계."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

from pydantic import ValidationError

from . import generation, validation
from .evidence import requirement_scope
from .schemas import (
    Claim,
    ConsultationState,
    ConsultInput,
    EvidenceMatch,
    GenerationDraft,
    QuestionPlan,
)

# coverage.evaluate의 요구별 사유만 회복 대상으로 허용한다.
# 검토 누락/구조 오류/안전 검토 실패/알 수 없는 사유는 전역 차단이다.
_LOCAL_REASONS = {
    "no_eligible_evidence",
    "eligible_evidence_unused",
    "no_accepted_claim",
    "requirement_marked_missing",
    "requirement_claim_not_accepted",
    "accepted_claim_not_selected",
    "requirement_claim_review_not_approved",
    "requirement_review_unanswered",
    "requirement_review_partial",
    "requirement_completion_unconfirmed",
}
_RANK = {"unanswered": 0, "partial": 1, "complete": 2}
_MAX_CLAIMS = 40
_UNKNOWN_REFS = {"unrecognized_model_evidence_id", "unavailable_evidence_id"}


def _unique(values: list) -> bool:
    return len(values) == len(set(values))


def _valid_claim(claim: Claim) -> bool:
    return (
        claim.status in {"answered", "conditional"}
        and bool(claim.subquestion_id.strip())
        and bool(claim.text.strip())
        and len(claim.text.strip()) <= 1200
        and 0 < len(claim.evidence_ids) <= 6
        and _unique(claim.evidence_ids)
        and all(r.strip() and r not in _UNKNOWN_REFS for r in claim.evidence_ids)
        and len(claim.applicability.strip()) <= 300
        and (claim.status != "conditional" or bool(claim.applicability.strip()))
    )


def _claims_by_index(accepted: validation.Validated) -> dict[int, Claim] | None:
    indices = accepted.accepted_indices
    if (
        len(indices) != len(accepted.claims)
        or any(type(i) is not int or not 0 <= i < _MAX_CLAIMS for i in indices)
        or not _unique(indices)
        or indices != sorted(indices)
    ):
        return None
    try:
        claims = [Claim.model_validate(c.model_dump(), strict=True) for c in accepted.claims]
    except (ValidationError, AttributeError, TypeError, ValueError):
        return None
    if any(not _valid_claim(c) for c in claims):
        return None
    return dict(zip(indices, claims, strict=True))


def _coverage_map(
    rows: list[dict],
    accepted: validation.Validated,
) -> dict[str, dict] | None:
    """실제 승인 배열, 원초안 인덱스 및 인용을 coverage 결과와 대조한다."""
    claims = _claims_by_index(accepted)
    if claims is None or not isinstance(rows, list) or not rows:
        return None
    out = {}
    seen: set[int] = set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        sid = row.get("requirement_id")
        status = row.get("status")
        reasons = row.get("reason_codes")
        indices = row.get("accepted_claim_indices")
        refs = row.get("evidence_ids")
        if (
            not isinstance(sid, str)
            or not sid.strip()
            or sid in out
            or not isinstance(status, str)
            or status not in _RANK
            or not isinstance(row.get("text"), str)
            or not row["text"].strip()
            or not isinstance(reasons, list)
            or any(not isinstance(r, str) or r not in _LOCAL_REASONS for r in reasons)
            or not isinstance(indices, list)
            or any(type(i) is not int or i not in claims for i in indices)
            or not _unique(indices)
            or indices != sorted(indices)
            or seen.intersection(indices)
            or not isinstance(refs, list)
            or any(not isinstance(r, str) for r in refs)
            or not _unique(refs)
        ):
            return None
        own = [i for i, claim in claims.items() if claim.subquestion_id == sid]
        used = list(dict.fromkeys(ref for i in own for ref in claims[i].evidence_ids))
        if own != indices or used != refs:
            return None
        if status != "unanswered" and not own:
            return None
        if status == "complete" and sid in accepted.missing:
            return None
        seen.update(indices)
        out[sid] = row
    if seen != set(claims) or not accepted.missing <= out.keys():
        return None
    return out


def _valid_match(match: EvidenceMatch, ids: set[str]) -> bool:
    e = match.evidence
    return (
        match.support in {"direct", "conditional"}
        and bool(e.id.strip())
        and bool(e.stable_rid)
        and bool(e.doc_id)
        and bool(re.fullmatch(r"[0-9a-fA-F]{64}", e.source_sha))
        and validation._usable_evidence(e)
        and bool(match.subquestion_ids)
        and _unique(match.subquestion_ids)
        and set(match.subquestion_ids) <= ids
        and math.isfinite(match.score)
    )


def _used_by_requirement(accepted: validation.Validated) -> dict[str, set[str]]:
    used: dict[str, set[str]] = {}
    for claim in accepted.claims:
        used.setdefault(claim.subquestion_id, set()).update(claim.evidence_ids)
    return used


def select_targets(
    plan: QuestionPlan,
    matches: list[EvidenceMatch],
    accepted: validation.Validated,
    coverage_rows: list[dict],
) -> tuple[set[str], set[str]]:
    """미충족 중 회복 가능한 요구와 그중 재검색이 필요한 요구를 고른다."""
    rows = _coverage_map(coverage_rows, accepted)
    ids = {s.id for s in plan.subquestions}
    if (
        rows is None
        or set(rows) != ids
        or len(ids) != len(plan.subquestions)
        or len(accepted.claims) >= _MAX_CLAIMS
        or any(not s.id.strip() or not s.text.strip() for s in plan.subquestions)
    ):
        return set(), set()
    counts = Counter(m.evidence.id for m in matches)
    if any(n != 1 for n in counts.values()):
        return set(), set()
    eligible = {m.evidence.id: m for m in matches if _valid_match(m, ids)}
    # 기존 승인 근거가 지금도 실제 적용 가능한지 먼저 확인한다.
    for c in accepted.claims:
        if any(
            r not in eligible
            or c.subquestion_id not in eligible[r].subquestion_ids
            or (eligible[r].support == "conditional" and c.status != "conditional")
            for r in c.evidence_ids
        ):
            return set(), set()
    used = _used_by_requirement(accepted)
    targets, search_targets = set(), set()
    for sub in plan.subquestions:
        sid = sub.id
        if rows[sid]["status"] == "complete":
            continue
        # 원문 anchor가 없는 요구에 긍정 적용 범위를 새로 만들어 주지 않는다.
        if getattr(plan, "requirement_mode", False) and requirement_scope(sub, plan) is None:
            continue
        available = {r for r, m in eligible.items() if sid in m.subquestion_ids}
        targets.add(sid)
        if not available - used.get(sid, set()):
            search_targets.add(sid)
    return targets, search_targets


def merge_evidence(
    matches: list[EvidenceMatch],
    more: list[EvidenceMatch],
    accepted: validation.Validated,
    plan: QuestionPlan,
    limit: int,
) -> tuple[list[EvidenceMatch], list[str]]:
    """실제 focused search의 귀속만 추가하고 기존 승인 근거는 잠근다."""
    ids = {s.id for s in plan.subquestions}
    issues: list[str] = []
    if type(limit) is not int or limit < 1 or len(ids) != len(plan.subquestions):
        return [], ["repair_invalid_evidence_limit_or_plan"]
    old_counts = Counter(m.evidence.id for m in matches)
    if any(n != 1 for n in old_counts.values()):
        return [], ["repair_duplicate_original_evidence"]
    pool = {m.evidence.id: m for m in matches if _valid_match(m, ids)}
    if len(pool) != len(matches):
        issues.append("repair_invalid_original_evidence")
    old_used = _used_by_requirement(accepted)
    locked = {r for refs in old_used.values() for r in refs}
    if (
        len(locked) > limit
        or not locked <= pool.keys()
        or any(
            c.subquestion_id not in pool[r].subquestion_ids
            or (pool[r].support == "conditional" and c.status != "conditional")
            for c in accepted.claims
            for r in c.evidence_ids
        )
    ):
        # 호출자는 기존 후보로 복귀한다. 잠금 근거를 일부 잃은 후보는 반환하지 않는다.
        return [], [*issues, "repair_locked_evidence_unavailable"]
    more_counts = Counter(m.evidence.id for m in more)
    fresh: set[str] = set()
    focused_ids: set[str] = set()
    for m in more:
        rid = m.evidence.id
        if more_counts[rid] != 1:
            issues.append("repair_duplicate_focused_evidence")
            continue
        if not _valid_match(m, ids):
            issues.append("repair_invalid_focused_evidence")
            continue
        previous = pool.get(rid)
        if rid in old_counts and previous is None:
            issues.append("repair_evidence_identity_conflict")
            continue
        if previous is not None:
            if previous.evidence != m.evidence:
                issues.append("repair_evidence_identity_conflict")
                continue
            if previous.support != m.support:
                issues.append("repair_evidence_support_conflict")
                continue
            # 기존 identity, support, 귀속, 점수 보존. 실제 재검색의 새 귀속만 추가.
            pool[rid] = previous.model_copy(
                update={
                    "subquestion_ids": list(
                        dict.fromkeys([*previous.subquestion_ids, *m.subquestion_ids])
                    ),
                }
            )
        else:
            pool[rid] = m.model_copy(deep=True)
            fresh.add(rid)
        focused_ids.update(m.subquestion_ids)

    selected = {r for r in pool if r in locked}
    needs = (accepted.missing | focused_ids) & ids
    ranked = sorted(pool, key=lambda r: (r not in fresh, -pool[r].score, r))
    # 근거가 부족한 요구마다 미사용 후보를 먼저 하나씩 보존한다.
    order = [s.id for s in plan.subquestions if s.id in needs]
    candidates = {
        sid: [
            r
            for r in ranked
            if sid in pool[r].subquestion_ids and r not in old_used.get(sid, set())
        ]
        for sid in order
    }
    for sid in order:
        if len(selected) >= limit:
            break
        if selected.intersection(candidates[sid]):
            continue
        if candidates[sid]:
            selected.add(candidates[sid][0])

    # 남은 새 후보도 요구별 순환으로 배분하고, 그 다음 기존 후보를 보존한다.
    while len(selected) < limit:
        before = len(selected)
        for sid in order:
            if len(selected) >= limit:
                break
            rid = next((r for r in candidates[sid] if r in fresh and r not in selected), None)
            if rid is not None:
                selected.add(rid)
        if len(selected) == before:
            break
    for rid in ranked:
        if len(selected) >= limit:
            break
        selected.add(rid)
    # 기존 근거의 표시 순서는 유지한다. 재생성 모델에는 새 E번호를 매핑한다.
    return [m.model_copy(deep=True) for r, m in pool.items() if r in selected], list(
        dict.fromkeys(issues)
    )


def repair_messages(
    request: ConsultInput,
    plan: QuestionPlan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    accepted: validation.Validated,
    coverage_rows: list[dict],
    targets: set[str],
) -> list[tuple[str, str]]:
    """원래 승인 주장과 근거는 참고 데이터로, 새 주장만 모델에 요청한다."""
    aliases = generation.evidence_aliases(matches)
    prior = GenerationDraft(claims=accepted.claims, clarification="")
    indices = {i: j for j, i in enumerate(accepted.accepted_indices)}
    rows = [
        {
            "requirement_id": row["requirement_id"],
            "status": row["status"],
            "reason_codes": row["reason_codes"],
            "evidence_ids": [
                aliases.get(r, "unavailable_evidence_id") for r in row["evidence_ids"]
            ],
            "accepted_claim_indices": [indices[i] for i in row["accepted_claim_indices"]],
        }
        for row in coverage_rows
    ]
    result = generation.messages(
        "repair_requirements",
        {
            "question": request.question,
            "plan": plan.model_dump(exclude={"fact_updates"}),
            "confirmed_facts": [f.model_dump() for f in state.confirmed_facts],
            "user_constraints": state.constraints,
            "user_preferences": state.preferences,
            "assumptions_not_confirmed": state.assumptions,
            "evidence": generation._evidence_data(matches),
            "previous_draft": generation._draft_data(prior, matches),
            "requirement_coverage": rows,
            "targets": [s.id for s in plan.subquestions if s.id in targets],
            "max_additional_claims": max(0, _MAX_CLAIMS - len(accepted.claims)),
        },
    )
    result[0] = (
        "system",
        "\n\n".join(
            (
                generation.prompt("answer"),
                generation.prompt("answer_requirements"),
                result[0][1],
            )
        ),
    )
    return result


def _text_key(claim: Claim) -> str:
    # 표현 차이에 대한 의미 판단은 별도 검토가 담당한다. 표기 반복은 먼저 차단한다.
    text = unicodedata.normalize("NFKC", claim.text).casefold()
    return re.sub(r"\s+", "", text).rstrip(".!?。")


def combine_draft(
    additions: GenerationDraft,
    accepted: validation.Validated,
    targets: set[str],
) -> GenerationDraft | None:
    """새 초안을 기존 승인 주장 뒤에 고정 결합한다. 대상 외 수정은 거절한다."""
    if _claims_by_index(accepted) is None or not targets:
        return None
    try:
        additions = GenerationDraft.model_validate(additions.model_dump(), strict=True)
    except (ValidationError, AttributeError, TypeError, ValueError):
        return None
    if not additions.claims or len(accepted.claims) + len(additions.claims) > _MAX_CLAIMS:
        return None
    seen = {_text_key(c) for c in accepted.claims}
    for c in additions.claims:
        key = _text_key(c)
        if c.subquestion_id not in targets or not _valid_claim(c) or not key or key in seen:
            return None
        seen.add(key)
    return GenerationDraft(
        claims=[c.model_copy(deep=True) for c in [*accepted.claims, *additions.claims]],
        clarification=additions.clarification,
    )


def should_accept(
    old: validation.Validated,
    new: validation.Validated,
    old_coverage: list[dict],
    new_coverage: list[dict],
    targets: set[str],
) -> bool:
    """기존 승인과 모든 요구 상태가 보존되고 실제 개선된 결과만 채택한다."""
    previous = _coverage_map(old_coverage, old)
    candidate = _coverage_map(new_coverage, new)
    if (
        previous is None
        or candidate is None
        or previous.keys() != candidate.keys()
        or not targets
        or not targets <= previous.keys()
        or any(previous[s]["status"] == "complete" for s in targets)
        or len(new.claims) < len(old.claims)
        or new.claims[: len(old.claims)] != old.claims
        or new.accepted_indices[: len(old.claims)] != list(range(len(old.claims)))
        or not new.missing <= old.missing
    ):
        return False
    improved = False
    for sid, row in previous.items():
        after = candidate[sid]
        if (
            row["text"] != after["text"]
            or _RANK[after["status"]] < _RANK[row["status"]]
            or not set(row["evidence_ids"]) <= set(after["evidence_ids"])
        ):
            return False
        if sid in targets and _RANK[after["status"]] > _RANK[row["status"]]:
            improved = True
    seen = {_text_key(c) for c in old.claims}
    for c in new.claims[len(old.claims) :]:
        key = _text_key(c)
        if c.subquestion_id not in targets or not key or key in seen:
            return False
        seen.add(key)
        row = candidate[c.subquestion_id]
        # 새 승인 주장이 요구 해결에 사용되었는지 불명확하면 후보 전체를 거절한다.
        if row["status"] == "unanswered" or set(row["reason_codes"]) & {
            "accepted_claim_not_selected",
            "requirement_claim_review_not_approved",
        }:
            return False
        improved = True
    return improved
