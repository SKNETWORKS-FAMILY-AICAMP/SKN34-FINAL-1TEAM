"""R19: server-owned, whole-source proposal bank before model selection.

The model can select exact reviewed propositions or propose narrow single-span
paraphrases. Neither source selection nor a deterministic precheck approves
meaning, applicability, safety, or requirement completion. All selected
claims receive the same independent R17/R15 review and final validation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from pydantic import ValidationError

from . import generation, r17_generation, r17_review, r18_generation, validation
from .schemas import Claim, GenerationDraft, StrictModel

MAX_CLAIMS = 16
MAX_BODY = 320


class R19Selection(StrictModel):
    selected_ids: list[str]
    proposals: list[Claim]
    clarification: str


@dataclass(frozen=True)
class ExactCandidate:
    id: str
    claim: Claim


def _literal_scope(text: str) -> str:
    """Extract actual conditional / inspection context, never invent a scope.

    A mere substring match would make the old conditional check tautological.
    Require the existing independent condition/action detector first (or an
    explicit conditional clause already recognized by R18).
    """
    qualifier = r18_generation._condition_from_body(text)
    if qualifier:
        # A restricted count must retain the complete denial, not an isolated
        # "one item" fragment. The existing numeric policy still checks both
        # the text and this scope independently.
        if qualifier.endswith("만으로"):
            for a, b in r17_generation.literal_ranges(text):
                sentence = text[a:b]
                if qualifier in sentence and len(sentence) <= 240:
                    return sentence
        else:
            return qualifier
    # For a genuine inspection/comparison/action sentence, keep the actual
    # subject and verification action as the applicable context. The whole
    # original body is rendered, not a rewritten or truncated instruction.
    for a, b in r17_generation.literal_ranges(text):
        sentence = text[a:b]
        if len(sentence) <= 240 and validation._condition_expressed(sentence, ""):
            return sentence
        # An explicit temporal prerequisite or consequence is actual scope,
        # even when the existing detector's action vocabulary lacks that
        # verb. Retain the entire sentence containing the temporal relation.
        if len(sentence) <= 240 and re.search(
            r"[가-힣]{2,}(?:한|된|했던|하기|되기)\s*(?:뒤|후|전)(?:에|에는|부터|까지|\s)", sentence
        ):
            return sentence
    return ""


def candidate_bank(request, plan, state, matches):
    spans = r17_generation.source_spans(plan, matches)
    by_id = {m.evidence.id: m for m in matches}
    rows = {}
    for sub in plan.subquestions:
        for match in matches:
            evidence = match.evidence
            if sub.id not in match.subquestion_ids or match.support == "background":
                continue
            # Do not extract arbitrary original snippets. Only complete
            # previously reviewed propositions, with all sentences preserved.
            if evidence.source_type != "reviewed_claim":
                continue
            body = validation.evidence_text(evidence).strip()
            if not 12 <= len(body) <= MAX_BODY:
                continue
            span = next(
                (s for s in spans.values() if s.evidence_id == evidence.id and s.text == body), None
            )
            if span is None:
                continue
            conditional = match.support == "conditional"
            applicability = _literal_scope(body) if conditional else ""
            if conditional and not applicability:
                continue
            raw = Claim(
                subquestion_id=sub.id,
                text=body,
                evidence_ids=[span.id],
                applicability=applicability,
                status="conditional" if conditional else "answered",
            )
            canonical = raw.model_copy(update={"evidence_ids": [evidence.id]})
            if validation._claim_issue(
                canonical, plan, by_id, state, request.question, require_review=True
            ):
                continue
            # IDs bind requirement ownership and one actual whole source span.
            cid = f"{sub.id}:{span.id}"
            rows[cid] = ExactCandidate(cid, raw)
    return rows


def answer_messages(request, plan, state, matches):
    spans = r17_generation.source_spans(plan, matches)
    bank = candidate_bank(request, plan, state, matches)
    return generation.messages(
        "answer_r19",
        {
            **r17_generation.context_payload(request, plan, state),
            "evidence": r17_generation.evidence_payload(plan, matches, spans),
            "request_inventory": r18_generation.inventory(plan, matches, spans),
            "exact_candidates": [
                {"candidate_id": c.id, **c.claim.model_dump()} for c in bank.values()
            ],
        },
    )


def prepare_selection(raw, plan, matches, state, request):
    """Recompute the bank from frozen inputs; fail closed per bad selection."""
    result = r18_generation.PreparedDraft
    if not isinstance(raw, R19Selection):
        return result(None, [], ["r19_invalid_selection"], 0, 0)
    try:
        raw = R19Selection.model_validate(raw.model_dump(warnings=False), strict=True)
    except (ValidationError, ValueError, TypeError, AttributeError):
        return result(None, [], ["r19_invalid_selection"], 0, 0)
    if len(raw.selected_ids) + len(raw.proposals) > MAX_CLAIMS:
        return result(None, [], ["r19_selection_limit"], len(raw.proposals), 0)
    bank = candidate_bank(request, plan, state, matches)
    by_id = {m.evidence.id: m for m in matches}
    spans = r17_generation.source_spans(plan, matches)
    kept, origins, issues = [], [], []
    seen = set()
    used_sources = set()

    def add(claim, origin):
        if claim.status not in {"answered", "conditional"} or len(claim.evidence_ids) != 1:
            issues.append(origin + ":invalid_claim_or_span_count")
            return False
        span = spans.get(claim.evidence_ids[0])
        if span is None or claim.subquestion_id not in by_id[span.evidence_id].subquestion_ids:
            issues.append(origin + ":invalid_span_ownership")
            return False
        source_key = (claim.subquestion_id, span.evidence_id)
        key = (claim.subquestion_id, r18_generation._text_key(claim.text))
        if key in seen or source_key in used_sources:
            issues.append(origin + ":duplicate_selection")
            return False
        canonical = claim.model_copy(update={"evidence_ids": [span.evidence_id]})
        problem = validation._claim_issue(
            canonical, plan, by_id, state, request.question, require_review=True
        )
        if problem:
            issues.append(origin + ":" + problem)
            return False
        kept.append(claim)
        origins.append(origin)
        seen.add(key)
        used_sources.add(source_key)
        return True

    exact_count = 0
    for i, cid in enumerate(raw.selected_ids):
        candidate = bank.get(cid)
        if candidate is None:
            issues.append(f"r19_select_{i}:unknown_candidate")
            continue
        if add(candidate.claim, "exact:" + candidate.id):
            exact_count += 1
    for i, claim in enumerate(raw.proposals):
        add(claim, f"proposal:{i}")
    draft = r17_generation.resolve_draft(
        GenerationDraft(claims=kept, clarification=raw.clarification),
        matches,
        plan,
    )
    if draft is None:
        issues.append("r19_invalid_resolved_draft")
    return result(draft, origins, issues, len(raw.proposals), exact_count)


def review_messages(request, plan, state, matches, prepared, *, safety_notices):
    result = r17_review.verification_messages(
        request,
        plan,
        state,
        matches,
        prepared.draft,
        safety_notices=safety_notices,
    )
    payload = json.loads(result[1][1])
    payload["candidate_origins"] = [
        {"claim_index": i, "origin": origin} for i, origin in enumerate(prepared.origins)
    ]
    # Same semantic/scope/condition/safety checks. Exact text is a proposal,
    # never an approval; don't confuse a separate customer's observation
    # with a requirement for that observation to be in the source itself.
    system = result[0][1] + (
        "\n\nR19: exact 후보는 서버가 선택 범위를 그대로 옮긴 미승인 원문 단위다. "
        "본문과 선택 근거의 전체 의미, 조건, 주체, 적용 범위와 실제 질문 관련성을 모두 확인한다. "
        "원문이 동일해도 실제 상황과 관련 없거나 중요한 적용 제한이 빠졌으면 거절한다. "
        "별도 proposal은 선택한 단일 원문 구간으로만 전체 기술 명제를 검증한다. "
        "고객의 사실·결정은 plan/state로 별도 평가하며 기술 근거인 것처럼 사용하지 않는다. "
        "각 후보의 의미는 독립 판단한다. 다른 필요 항목이 누락됐다는 이유만으로 "
        "유효한 원문 단위를 거절하지 말고, 요구/atom coverage는 실제 승인 기여만 별도 판단한다."
    )
    return [
        ("system", system),
        ("user", json.dumps(generation._mask_data(payload), ensure_ascii=False)),
    ]
