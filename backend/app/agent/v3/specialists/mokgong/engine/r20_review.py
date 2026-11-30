"""R20 독립 검토 입력: 실제 선택 원문과 조건 후보를 주장에 귀속한다."""

from __future__ import annotations

from app.agent.v3 import check

from . import generation, r17_generation, r17_review, validation
from .r15_requirements import R15Plan
from .schemas import ConsultationState, ConsultInput, EvidenceMatch, GenerationDraft


def _span_payload(span: r17_generation.SourceSpan) -> dict:
    return {
        "span_id": span.id,
        "evidence_id": span.alias,
        "start": span.start,
        "end": span.end,
        "text": span.text,
    }


def _evidence_catalog(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    spans: dict[str, r17_generation.SourceSpan],
) -> list[dict]:
    # R17 적격성 및 출처 메타데이터 경계를 재사용한다.
    rows = r17_generation.evidence_payload(plan, matches, spans)
    aliases = generation.evidence_aliases(matches)
    by_alias = {aliases[m.evidence.id]: m for m in matches}
    for row in rows:
        alias = row["evidence_id"]
        row["full_body"] = validation.evidence_text(by_alias[alias].evidence)
        # 전체 구간을 포함한 모든 서버 허용 ID의 정확한 위치와 원문.
        row["source_spans"] = [_span_payload(s) for s in spans.values() if s.alias == alias]
        # 분절된 문장을 다시 합쳐서 전체 원문을 추측하지 않도록 한다.
        del row["body_parts"]
    return rows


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
        evidence = _evidence_catalog(plan, matches, spans)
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
                    "selected_source_span": _span_payload(span) if span is not None else None,
                    "source_context": {
                        "evidence_id": source["evidence_id"],
                        "subquestion_ids": source["subquestion_ids"],
                        "support": source["support"],
                        "source": source["source"],
                        "full_body": source["full_body"],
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
        "verify_r20",
        {
            **r17_generation.context_payload(request, plan, state),
            "draft": rows,
            "draft_selection_valid": valid,
            "evidence": evidence,
            "fixed_safety_notices": safety_notices or [],
        },
    )
