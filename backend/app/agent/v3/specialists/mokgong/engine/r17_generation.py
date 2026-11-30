"""선택 가능한 실제 원문 구간과 R17 생성 경계."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from pydantic import ValidationError

from app.agent.v3 import check

from . import generation, r15_coverage, validation
from .evidence import requirement_scope
from .r15_requirements import R15Plan
from .schemas import ConsultationState, ConsultInput, EvidenceMatch, GenerationDraft

_BREAK = re.compile(r"[.!?。！？](?=\s|$)|\r?\n+")
_MAX_CLAIMS = 40


@dataclass(frozen=True)
class SourceSpan:
    id: str
    evidence_id: str
    alias: str
    start: int
    end: int
    text: str


class R17ResolvedDraft(GenerationDraft):
    """서버에서만 생성하는 canonical 초안과 실제 선택 기록."""

    selected_span_ids: list[str]
    manifest_sha256: str
    draft_sha256: str


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def literal_ranges(text: str) -> list[tuple[int, int]]:
    """원문의 연속 범위만 사용. 문장 내 숫자 소수점은 분리하지 않는다."""
    ranges = []
    left = 0
    for m in _BREAK.finditer(text):
        ranges.append((left, m.end()))
        left = m.end()
    ranges.append((left, len(text)))
    out = []
    for a, b in ranges:
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            out.append((a, b))
    return out


def _valid_plan(plan: R15Plan, matches: list[EvidenceMatch]) -> bool:
    return (
        isinstance(plan, R15Plan)
        and plan.validation_revision == "R15"
        and r15_coverage._atoms(plan) is not None
        and all(requirement_scope(s, plan) is not None for s in plan.subquestions)
        and len({m.evidence.id for m in matches}) == len(matches)
    )


def source_spans(plan: R15Plan, matches: list[EvidenceMatch]) -> dict[str, SourceSpan]:
    """모델에게 허용된 정확한 인용 범위를 원문 위치와 함께 고정한다."""
    if not _valid_plan(plan, matches):
        return {}
    valid = r15_coverage._match_map(matches, {s.id for s in plan.subquestions})
    aliases = generation.evidence_aliases(matches)
    out: dict[str, SourceSpan] = {}
    for match in matches:
        evidence = match.evidence
        if evidence.id not in valid:
            continue
        body = validation.evidence_text(evidence)
        if check.mask(body) != body:
            continue
        ranges = literal_ranges(body)
        if not ranges:
            continue
        alias = aliases[evidence.id]
        # 한 문장에 충분한 근거가 있으면 그 문장만 선택한다.
        # 여러 문장에 전제/예외가 걸쳐 있으면 원문 전체도 실제 구간으로 선택 가능.
        selections = [(f"{alias}.S{i}", a, b) for i, (a, b) in enumerate(ranges, 1)]
        if len(ranges) > 1:
            selections.append((f"{alias}.S0", ranges[0][0], ranges[-1][1]))
        for sid, a, b in selections:
            value = body[a:b]
            if r15_coverage._literal(value, body):
                out[sid] = SourceSpan(sid, evidence.id, alias, a, b, value)
    return out


def evidence_payload(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    spans: dict[str, SourceSpan],
) -> list[dict]:
    """실제 직접 근거와 출처 범위 메타데이터. 원문 전체는 중복 복사하지 않는다."""
    aliases = generation.evidence_aliases(matches)
    rows = []
    for match in matches:
        evidence = match.evidence
        own = [s for s in spans.values() if s.evidence_id == evidence.id]
        if not own:
            continue
        meta = evidence.model_dump(
            exclude={
                "id",
                "stable_rid",
                "source_sha",
                "doc_id",
                "search_text",
                "related_refs",
                "original_excerpt",
                "reviewed_claim",
                "parent_context",
            }
        )
        if evidence.source_type == "original":
            meta["parent_context"] = evidence.parent_context
        body = validation.evidence_text(evidence)
        # 본문을 그대로 한 번만 보내며, ID에 연결된 구간을 순서대로 표시한다.
        # 짧은 문장 등 leaf 인용에서 제외한 구간도 전체 범위 판단에는 제공.
        ranges = literal_ranges(body)
        span_at = {(s.start, s.end): s.id for s in own if not s.id.endswith(".S0")}
        body_parts = [{"span_id": span_at.get((a, b), ""), "text": body[a:b]} for a, b in ranges]
        rows.append(
            {
                "evidence_id": aliases[evidence.id],
                "subquestion_ids": match.subquestion_ids,
                "support": match.support,
                "source": meta,
                "body_parts": body_parts,
                "whole_span_id": next((s.id for s in own if s.id.endswith(".S0")), ""),
            }
        )
    return rows


def _manifest(plan: R15Plan, matches: list[EvidenceMatch]) -> str:
    return _digest(
        {
            "plan": plan.model_dump(mode="json"),
            "matches": [m.model_dump(mode="json") for m in matches],
        }
    )


def _draft_digest(draft: GenerationDraft, selections: list[str], manifest: str) -> str:
    return _digest(
        {
            "draft": draft.model_dump(mode="json", include={"claims", "clarification"}),
            "span_ids": selections,
            "manifest": manifest,
        }
    )


def plan_payload(plan: R15Plan) -> dict:
    data = plan.model_dump(
        exclude={
            "queries",
            "fact_updates",
            "analysis_fallback",
            "analysis_rejected_count",
            "subquestions",
        }
    )
    data["subquestions"] = [s.model_dump(exclude={"queries"}) for s in plan.subquestions]
    return data


def context_payload(request: ConsultInput, plan: R15Plan, state: ConsultationState) -> dict:
    return {
        "question": request.question,
        "plan": plan_payload(plan),
        "confirmed_facts": [f.model_dump() for f in state.confirmed_facts if f.source == "user"],
        "readonly_facts": [f.model_dump() for f in state.confirmed_facts if f.source == "readonly"],
        "user_constraints": state.constraints,
        "user_preferences": state.preferences,
        "assumptions_not_confirmed": state.assumptions,
    }


def answer_messages(
    request: ConsultInput,
    plan: R15Plan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
) -> list[tuple[str, str]]:
    spans = source_spans(plan, matches)
    return generation.messages(
        "answer_r17",
        {
            **context_payload(request, plan, state),
            "evidence": evidence_payload(plan, matches, spans),
        },
    )


def resolve_draft(
    raw: GenerationDraft,
    matches: list[EvidenceMatch],
    plan: R15Plan,
) -> R17ResolvedDraft | None:
    """raw span ID를 실제 근거 ID로 매핑하며 선택하지 않은 근거를 추가하지 않는다."""
    if not isinstance(raw, GenerationDraft) or isinstance(raw, R17ResolvedDraft):
        return None
    try:
        checked = GenerationDraft.model_validate(raw.model_dump(warnings=False), strict=True)
    except (ValidationError, TypeError, ValueError, AttributeError):
        return None
    if len(checked.claims) > _MAX_CLAIMS or not _valid_plan(plan, matches):
        return None
    spans = source_spans(plan, matches)
    by_id = {m.evidence.id: m for m in matches}
    selected = []
    claims = []
    for claim in checked.claims:
        span = spans.get(claim.evidence_ids[0]) if len(claim.evidence_ids) == 1 else None
        if (
            span is not None
            and claim.status in {"answered", "conditional"}
            and claim.subquestion_id in by_id[span.evidence_id].subquestion_ids
        ):
            selected.append(span.id)
            claims.append(claim.model_copy(update={"evidence_ids": [span.evidence_id]}))
        else:
            # 잘못 선택된 해당 주장만 검증 실패하도록 유지한다. 다른 근거/ID로 구제 금지.
            selected.append("")
            claims.append(claim.model_copy(update={"evidence_ids": []}))
    draft = GenerationDraft(claims=claims, clarification=checked.clarification)
    manifest = _manifest(plan, matches)
    return R17ResolvedDraft(
        **draft.model_dump(),
        selected_span_ids=selected,
        manifest_sha256=manifest,
        draft_sha256=_draft_digest(draft, selected, manifest),
    )


def resolved_valid(
    draft: GenerationDraft,
    plan: R15Plan,
    matches: list[EvidenceMatch],
) -> bool:
    """선택 기록 및 실제 초안/근거 범위가 변하지 않았는지 확인."""
    if not isinstance(draft, R17ResolvedDraft) or not _valid_plan(plan, matches):
        return False
    try:
        R17ResolvedDraft.model_validate(draft.model_dump(warnings=False), strict=True)
        if len(draft.claims) > _MAX_CLAIMS or len(draft.claims) != len(draft.selected_span_ids):
            return False
        manifest = _manifest(plan, matches)
        if draft.manifest_sha256 != manifest or draft.draft_sha256 != _draft_digest(
            draft,
            draft.selected_span_ids,
            manifest,
        ):
            return False
        spans = source_spans(plan, matches)
        by_id = {m.evidence.id: m for m in matches}
        for claim, selected in zip(draft.claims, draft.selected_span_ids, strict=True):
            if not selected:
                if claim.evidence_ids:
                    return False
                continue
            span = spans.get(selected)
            if (
                span is None
                or claim.evidence_ids != [span.evidence_id]
                or claim.status not in {"answered", "conditional"}
                or claim.subquestion_id not in by_id[span.evidence_id].subquestion_ids
            ):
                return False
    except (ValidationError, TypeError, ValueError, AttributeError):
        return False
    return True
