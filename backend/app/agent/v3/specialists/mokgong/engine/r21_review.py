"""R21 검토 입력: 조건부 설명과 현장 적용 판단을 분리한다."""

from __future__ import annotations

from app.agent.v3 import check

from . import generation, r17_generation, r17_review, r20_review
from .r15_requirements import R15Plan
from .schemas import ConsultationState, ConsultInput, EvidenceMatch, GenerationDraft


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
    evidence = []
    rows = []
    if valid:
        spans = r17_generation.source_spans(plan, matches)
        proofs, conditions = r17_review.claim_spans(draft)
        evidence = r20_review._evidence_catalog(plan, matches, spans)
        by_alias = {row["evidence_id"]: row for row in evidence}
        for i, (claim, selected) in enumerate(
            zip(draft.claims, draft.selected_span_ids, strict=True)
        ):
            span = spans.get(selected)
            source = by_alias[span.alias] if span is not None else None
            masked = (
                check.mask(claim.text) != claim.text
                or check.mask(claim.applicability) != claim.applicability
            )
            proof_allowed = source is not None and not masked
            row = claim.model_dump(exclude={"evidence_ids"})
            row.update(
                {
                    "claim_index": i,
                    "selected_source_span_id": selected,
                    "selected_source_span": r20_review._span_payload(span)
                    if span is not None
                    else None,
                    # 전체 본문은 evidence의 동일 ID에서만 조회한다.
                    # 선택 구간과 적용 범위 메타데이터는 주장 바로 옆에 유지한다.
                    "source_context": {
                        "evidence_id": source["evidence_id"],
                        "subquestion_ids": source["subquestion_ids"],
                        "support": source["support"],
                        "source": source["source"],
                        "metadata_masked": generation._mask_data(source["source"])
                        != source["source"],
                    }
                    if source is not None
                    else None,
                    "claim_text_or_applicability_masked": masked,
                    "condition_required": (
                        claim.status == "conditional"
                        or (source is not None and source["support"] == "conditional")
                    ),
                    "whole_claim_span_id": (
                        f"C{i}.T0" if proof_allowed and f"C{i}.T0" in proofs else ""
                    ),
                    "claim_parts": [
                        {"span_id": p.id, "text": p.text}
                        for p in proofs.values()
                        if proof_allowed and p.claim_index == i and not p.id.endswith(".T0")
                    ],
                    "condition_spans": [
                        {"span_id": p.id, "text": p.text}
                        for p in conditions.values()
                        if proof_allowed and p.claim_index == i
                    ],
                }
            )
            rows.append(row)
    return generation.messages(
        "verify_r21",
        {
            **r17_generation.context_payload(request, plan, state),
            "draft": rows,
            "draft_selection_valid": valid,
            "evidence": evidence,
            "fixed_safety_notices": safety_notices or [],
        },
    )
