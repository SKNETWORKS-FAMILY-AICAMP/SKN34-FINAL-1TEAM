"""R16 원자 주장 작성에 필요한 데이터만 전달한다."""

from __future__ import annotations

import re

from . import generation
from .evidence import requirement_scope
from .r15_requirements import R15Plan
from .schemas import ConsultationState, ConsultInput, EvidenceMatch, GenerationDraft

_PRICE_DETERMINATION = re.compile(
    r"(?:총액|금액|비용|가격|단가|견적).{0,32}(?:확정|산정|계산|정해|얼마|알\s*수)|"
    r"(?:얼마|확정|산정|계산).{0,24}(?:총액|금액|비용|가격|단가|견적)"
)


def price_availability_notice(plan: R15Plan, state: ConsultationState) -> str:
    """산정 입력 미제공을 기술 주장이나 업체의 실제 상태로 바꾸지 않는다."""
    if any(f.source == "readonly" for f in state.confirmed_facts):
        # 입력이 있을 때는 이 안내로 판단을 대신하지 않는다.
        return ""
    for sub in plan.subquestions:
        if sub.intent != "price":
            continue
        scope = requirement_scope(sub, plan)
        if scope is not None and _PRICE_DETERMINATION.search(scope.sub.text):
            return "현재 상담에 확인된 산정 입력이 없어 공사 금액을 확정할 수 없어요."
    return ""


def answer_messages(
    request: ConsultInput,
    plan: R15Plan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    *,
    prior: GenerationDraft | None = None,
    targets: set[str] | None = None,
) -> list[tuple[str, str]]:
    """전체 검색 결과의 alias를 유지하고 복구에서는 새 대상 주장만 요청."""
    ids = {s.id for s in plan.subquestions}
    selected = ids if targets is None else ids & targets
    plan_data = plan.model_dump(
        exclude={
            "fact_updates",
            "queries",
            "analysis_fallback",
            "analysis_rejected_count",
            "subquestions",
            "atoms",
        }
    )
    plan_data["subquestions"] = [
        s.model_dump(exclude={"queries"}) for s in plan.subquestions if s.id in selected
    ]
    plan_data["atoms"] = [a.model_dump() for a in plan.atoms if a.subquestion_id in selected]
    evidence = []
    # 별도 대상 필터링 전에 전체 매치에서 alias를 부여한다.
    # 호출 후 기존 resolve_draft와 정확히 같은 ID 매핑을 유지한다.
    for item in generation._evidence_data(matches):
        item["subquestion_ids"] = [sid for sid in item["subquestion_ids"] if sid in selected]
        if (
            item["subquestion_ids"]
            and item["support"] in {"direct", "conditional"}
            and item["evidence"]["source_type"] != "background"
        ):
            # 검토기가 실제 인용을 대조하는 본문 필드를 명시한다.
            # 원문 근거의 비검증 요약이 기술 명제의 대체 근거가 되지 않도록
            # 본문 외 자료는 범위와 제외 조건을 해석하는 데만 사용한다.
            source = item["evidence"]
            if source["source_type"] == "original":
                source["reviewed_claim"] = ""
                item["claim_basis_field"] = "original_excerpt"
            else:
                item["claim_basis_field"] = "reviewed_claim"
            evidence.append(item)
    facts = state.confirmed_facts
    result = generation.messages(
        "answer_r16",
        {
            "question": request.question,
            "plan": plan_data,
            "confirmed_facts": [f.model_dump() for f in facts if f.source == "user"],
            "readonly_facts": [f.model_dump() for f in facts if f.source == "readonly"],
            "user_constraints": state.constraints,
            "user_preferences": state.preferences,
            "assumptions_not_confirmed": state.assumptions,
            "evidence": evidence,
            "repair_mode": prior is not None or targets is not None,
            "target_requirement_ids": [s.id for s in plan.subquestions if s.id in selected],
            "approved_prior": generation._draft_data(prior, matches),
        },
    )
    return result
