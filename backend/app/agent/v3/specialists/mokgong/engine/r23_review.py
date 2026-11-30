"""R23 독립 검토: 선택 기술 근거와 출처의 보수적 적용 제한을 분리."""

from __future__ import annotations

import re

from app.agent.v3 import check

from . import generation, r17_generation, r17_review, r20_review, validation
from .r15_requirements import R15Plan
from .schemas import ConsultationState, ConsultInput, EvidenceMatch, GenerationDraft

_LINK_MARKER = "[출처 링크 생략]"
_LINK_PREFIX = re.compile(r"https?://|www\.", re.IGNORECASE)
# ASCII URI 표기(퍼센트 인코딩 포함). 주변 따옴표·괄호·한글 문장은
# 링크에 합쳐 삭제하지 않는다. 불명확한 경계는 별도 가림 상태로 남긴다.
_LINK_TOKEN = re.compile(
    r"(?:https?://|www\.)[A-Za-z0-9._~:/?#@!$&*+=%-]*",
    re.IGNORECASE | re.ASCII,
)
_END_PUNCTUATION = ".,;:!?"
_MASKED_MARKERS = (
    "(번호 가림)",
    "(동호수 가림)",
    "(이메일 가림)",
    "(주민번호 가림)",
    "(계좌 가림)",
)


def _strip_links(value):
    """(링크만 제거한 값, 링크 제거 여부, 모호한 경계 여부). 원본은 수정하지 않는다."""
    if isinstance(value, str):
        removed = ambiguous = False

        def replace(m):
            nonlocal removed, ambiguous
            removed = True
            token = m.group()
            prefix = _LINK_PREFIX.match(token)
            tail = token[len(prefix.group()) :]
            if not tail or not tail.rstrip(_END_PUNCTUATION):
                ambiguous = True
                return _LINK_MARKER + tail
            # URI에 바로 이어지는 비ASCII 문자/열린 괄호 등은 실제
            # 링크와 서술의 경계가 불명확하다. 삭제하지 않고 검토 차단.
            if m.end() < len(value):
                following = value[m.end()]
                if following.isalnum() or following in "([{":
                    ambiguous = True
                elif following in ",;" and m.end() + 1 < len(value):
                    # 구두점에 붙은 경로/문장 조각은 보존하고 모호함 표시.
                    ambiguous |= not value[m.end() + 1].isspace()
            trimmed = token.rstrip(_END_PUNCTUATION)
            return _LINK_MARKER + token[len(trimmed) :]

        return _LINK_TOKEN.sub(replace, value), removed, ambiguous
    if isinstance(value, (list, dict)):
        values = value if isinstance(value, list) else value.values()
        parts = [_strip_links(item) for item in values]
        cleaned = [part[0] for part in parts]
        if isinstance(value, dict):
            cleaned = dict(zip(value, cleaned, strict=True))
        return cleaned, any(p[1] for p in parts), any(p[2] for p in parts)
    return value, False, False


def _already_masked(value):
    if isinstance(value, str):
        return any(marker in value for marker in _MASKED_MARKERS)
    if isinstance(value, (list, dict)):
        return any(
            _already_masked(item) for item in (value if isinstance(value, list) else value.values())
        )
    return False


def _evidence_catalog(plan, matches, spans):
    rows = r20_review._evidence_catalog(plan, matches, spans)
    for row in rows:
        cleaned, removed, ambiguous = _strip_links(row["source"])
        masked = generation._mask_data(cleaned)
        row["source"] = masked
        row["metadata_link_removed"] = removed
        # URL 토큰 내부의 번호는 의미 메타데이터 가림이 아니다.
        # URL 바깥의 PII나 모호한 링크 경계는 계속 거절 사유다.
        row["metadata_masked"] = ambiguous or masked != cleaned or _already_masked(cleaned)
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
        # 실제 기술 본문/구간은 링크 삭제 후 인용으로 쓰지 않는다.
        # R17의 PII 본문 제외에 더해 링크 포함 본문도 입력에서 제외.
        excluded = {
            m.evidence.id
            for m in matches
            if _LINK_PREFIX.search(validation.evidence_text(m.evidence))
            or _already_masked(validation.evidence_text(m.evidence))
        }
        spans = {
            sid: span
            for sid, span in r17_generation.source_spans(plan, matches).items()
            if span.evidence_id not in excluded
        }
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
                or bool(_LINK_PREFIX.search(claim.text) or _LINK_PREFIX.search(claim.applicability))
                or _already_masked(claim.text)
                or _already_masked(claim.applicability)
            )
            proof_allowed = source is not None and not masked and not source["metadata_masked"]
            row = claim.model_dump(exclude={"evidence_ids"})
            row.update(
                {
                    "claim_index": i,
                    "selected_source_span_id": selected,
                    "selected_source_span": r20_review._span_payload(span)
                    if span is not None
                    else None,
                    "source_context": {
                        "evidence_id": source["evidence_id"],
                        "subquestion_ids": source["subquestion_ids"],
                        "support": source["support"],
                        "source": source["source"],
                        "metadata_link_removed": source["metadata_link_removed"],
                        "metadata_masked": source["metadata_masked"],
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
    # 사용자 입력의 링크도 보내지 않는다. 실제 기술/조건 proof는
    # 앞서 가림·링크가 없는 연속 원문만 선택했으므로 변하지 않는다.
    payload, _, _ = _strip_links(
        {
            **r17_generation.context_payload(request, plan, state),
            "draft": rows,
            "draft_selection_valid": valid,
            "evidence": evidence,
            "fixed_safety_notices": safety_notices or [],
        }
    )
    return generation.messages("verify_r23", payload)
