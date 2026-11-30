"""R25: every eligible source gets an explicit decision, never an approval.

Technical text stays tied to one canonical whole span. Conservative scope is
composed before independent review and never substitutes for technical proof.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass

from pydantic import Field, ValidationError

from . import (
    generation,
    r17_generation,
    r17_review,
    r18_generation,
    r19_generation,
    r21_validation,
    r23_generation,
    r23_review,
    r24_generation,
    r25_scope,
    validation,
)
from .schemas import Claim, GenerationDraft, StrictModel

MAX_PROPOSALS = r23_generation.MAX_PROPOSALS
MAX_PER_REQUIREMENT = r23_generation.MAX_PER_REQUIREMENT
MAX_PER_PAIR = r23_generation.MAX_PER_PAIR
MAX_TEXT = r23_generation.MAX_TEXT
MAX_SKIP_REASON = 300
R23Proposal = r23_generation.R23Proposal


class R25Skip(StrictModel):
    evidence_id: str
    reason: str


class R23RequirementDecision(StrictModel):
    requirement_id: str
    proposals: list[R23Proposal]
    gap_reason: str
    skipped_sources: list[R25Skip] = Field(default_factory=list)


class R23Draft(StrictModel):
    """R23 proposal fields retained; explicit skip rows added for R25 only."""

    decisions: list[R23RequirementDecision]
    clarification: str


# These are generic comparison/definition cues, not technical answer strings.
# Only the original reviewed text may be wrapped in a conservative boundary.
_COMPARATIVE = re.compile(
    r"비교|차이|반면|다르|구분|종류|방식|형태|구성|"
    r"(?:과|와|은|는).{0,40}(?:필요|줄이|늘리|작아|커|유리)"
)
_GENERIC_SCOPE = (
    "자료의 일반적인 설명에 한정하며, 실제 현장 적용 여부는 현장 조건을 확인한 뒤 판단해야 합니다."
)
_PROFILE_SCOPE = re.compile(r"대상: [a-z_, ]+; 상담 목적: [a-z_, ]+; 원자료 범위: [a-z_, ]+")
_GENERIC_EXCLUSIONS = {
    "검토된 문장 범위만 사용; 원문 인용 허가를 뜻하지 않음",
    "현장 조건·수치·안전 확정으로 확대하지 않음",
}
_GENERIC_ORIGINAL_EXCLUSIONS = {
    "원문 사용 정책: conditional",
    "출처 범위 밖 수치·현장 확정 금지",
}
# 일반 설명의 범위를 붙이는 것으로 특정 현장 판단이나 시공 지시를
# 조건부 설명으로 바꾸지 않는다. 이 검사는 의미 승인을 하지 않는다.
_SITE_OR_MANDATE = re.compile(
    r"현장|고객|(?:우리|저희|귀하|이|해당|현재)\s*(?:집|주택|세대|공간)|"
    r"필수|반드시|의무|무조건|꼭|필요\s*없|(?:설치|시공|철거|교체)\s*(?:해도|하지\s*않아도|하세요)"
)


def _generic_metadata(match):
    """Only a normal reviewed-card profile, never an unknown source restriction."""
    item = match.evidence
    return (
        item.authority.startswith("reviewed_card:")
        and item.review_status in {"author_checked", "ok"}
        and _PROFILE_SCOPE.fullmatch(item.applicability) is not None
        and set(item.exclusions) == _GENERIC_EXCLUSIONS
    )


def _generic_original_definition(proposal, match, plan, sub, body):
    """R27 일반 용어 설명의 출처 제한만 실제 본문에 표현한다."""
    item = match.evidence
    return (
        getattr(plan, "question_frame_projection", False)
        and proposal.mode == "grounded_text"
        and sub is not None
        and sub.intent == "meaning"
        and not plan.risk_flags
        and not r25_scope._is_overlay(match)
        and item.source_type == "original"
        # Both exact LX publisher profiles share the same conditional limits.
        and item.authority in {"maker_guide", "maker"}
        and item.review_status == "verified_policy_identity"
        and item.risk_class == "source_policy"
        and item.applicability in {"mokgong_consult", "cross_trade_consult"}
        and len(item.exclusions) == len(_GENERIC_ORIGINAL_EXCLUSIONS)
        and set(item.exclusions) == _GENERIC_ORIGINAL_EXCLUSIONS
        and not _SITE_OR_MANDATE.search(body)
        and not validation._APPROVAL.search(body)
    )


@dataclass(frozen=True)
class PreparedPair:
    span: r17_generation.SourceSpan
    claim: Claim | None
    issue: str | None


def whole_spans(plan, matches):
    return r23_generation.whole_spans(plan, matches)


def _protected(value):
    # R23 privacy/link handling remains mandatory at every output boundary.
    return bool(
        r23_review._LINK_PREFIX.search(value)
        or r23_review._already_masked(value)
        or generation._mask_data(value) != value
    )


def _prepare_pair(proposal, sid, span, match, plan, by_id, state, request):
    """Recompute exact selection and enforce the existing precheck/condition proof."""

    def fail(problem):
        return PreparedPair(span, None, problem)

    if proposal.mode == "exact_reviewed":
        if proposal.text or match.evidence.source_type != "reviewed_claim":
            return fail("invalid_exact_selection")
        body = span.text
    else:
        body = proposal.text.strip()
    if not 0 < len(body) <= MAX_TEXT:
        return fail("invalid_text_length")
    if _protected(body):
        return fail("protected_claim_text")

    # Scope is canonical server metadata, not model evidence. If the scope
    # module cannot safely express a required restriction, reject this pair.
    # Never relax pre-existing guards or modify the technical source span.
    composed = r25_scope.compose_text(body, match)
    if not isinstance(composed, str) or not composed.strip() or body not in composed:
        return fail("canonical_scope_unavailable")
    body = composed

    conditional = match.support == "conditional"
    applicability = r19_generation._literal_scope(body) if conditional else ""
    if conditional and not applicability:
        # A pure factual comparison may lack a conditional sentence although
        # its only permissible use is a non-site-specific explanation. Add a
        # real restriction to the text, not an artificial proof or new fact.
        # Official/other substantive metadata never uses this fallback.
        sub = next((s for s in plan.subquestions if s.id == sid), None)
        if (
            proposal.mode == "exact_reviewed"
            and match.evidence.source_type == "reviewed_claim"
            and sub is not None
            and sub.intent in {"choose", "meaning", "material"}
            and not r25_scope.scope_requirements(match)
            and _generic_metadata(match)
            and body == span.text
            and _COMPARATIVE.search(span.text)
        ):
            body = body + " " + _GENERIC_SCOPE
            applicability = r19_generation._literal_scope(body)
        elif _generic_original_definition(proposal, match, plan, sub, body):
            # 원문 일반 설명에 대한 비확정 제한이다. 기술 내용, 근거
            # 선택, 출처별 제한 및 독립 의미 검토는 그대로 유지한다.
            body = body + " " + _GENERIC_SCOPE
            applicability = r19_generation._literal_scope(body)
        elif (
            proposal.mode == "exact_reviewed"
            and body == span.text
            and sub is not None
            and sub.intent == "meaning"
            and not r25_scope.scope_requirements(match)
            and _generic_metadata(match)
        ):
            # Only the locked, already approved internal-book term claim.
            # This renders a real restriction; it neither admits a source
            # nor changes conditional support or independent review.
            from . import r27_sources

            if r27_sources.is_locked_book_definition(match.evidence, plan):
                body = body + " " + _GENERIC_SCOPE
                applicability = r19_generation._literal_scope(body)
        if not applicability:
            return fail("conditional_scope_missing")

    if not 0 < len(body) <= MAX_TEXT:
        return fail("invalid_text_length")
    if _protected(body):
        return fail("protected_claim_text")
    if r25_scope.scope_issue(body, match):
        return fail("canonical_scope_missing")
    claim = Claim(
        subquestion_id=sid,
        text=body,
        evidence_ids=[span.id],
        applicability=applicability,
        status="conditional" if conditional else "answered",
    )
    canonical = claim.model_copy(update={"evidence_ids": [span.evidence_id]})
    problem = r21_validation.claim_issue(
        canonical,
        plan,
        by_id,
        state,
        request.question,
        selected_span_text=span.text,
        require_review=True,
    )
    if problem:
        return fail(problem)
    if (
        conditional
        and not r17_review.claim_spans(GenerationDraft(claims=[canonical], clarification=""))[1]
    ):
        return fail("condition_proof_unavailable")
    return PreparedPair(span, claim, None)


def _catalog(request, plan, state, matches):
    """Existing R23 complete-span/privacy eligibility and per-owner exact preview."""
    whole, rows = r23_generation._available(plan, matches)
    by_id = {m.evidence.id: m for m in matches}
    pairs = {}
    for sub in plan.subquestions:
        for row in rows:
            if sub.id not in row["subquestion_ids"]:
                continue
            alias = row["evidence_id"]
            span = whole[alias]
            match = by_id[span.evidence_id]
            p = R23Proposal(evidence_id=alias, mode="exact_reviewed", text="")
            pairs[sub.id, alias] = _prepare_pair(
                p, sub.id, span, match, plan, by_id, state, request
            )
    return whole, rows, pairs


def answer_messages(request, plan, state, matches):
    # Reuse R24's already filtered, masked complete technical packet. New
    # decision rows are bound to the actual canonical owner/alias pairs.
    payload = json.loads(r24_generation.answer_messages(request, plan, state, matches)[1][1])
    whole, _, pairs = _catalog(request, plan, state, matches)
    by_alias = {r["evidence_id"]: r for r in payload["evidence"]}
    for row in payload["evidence"]:
        alias = row["evidence_id"]
        row["exact_reviewed_allowed"] = any(
            pair.claim is not None for (sid, eid), pair in pairs.items() if eid == alias
        )
    required = []
    for requirement in payload["requirements"]:
        sid = requirement["requirement_id"]
        for alias in requirement["allowed_evidence_ids"]:
            pair = pairs[sid, alias]
            row = {
                "requirement_id": sid,
                "evidence_id": alias,
                "whole_span_id": whole[alias].id,
                "exact_reviewed_allowed": pair.claim is not None,
                "dimension_hints": list(
                    r24_generation.dimensions(by_alias[alias]["technical_body"])
                ),
            }
            if pair.claim is not None and pair.claim.text != whole[alias].text:
                row["exact_reviewed_text"] = pair.claim.text
            required.append(row)
    payload["source_decisions_required"] = required
    # All text crosses the same R23 link boundary and generation masking.
    payload, _, _ = r23_review._strip_links(payload)
    return generation.messages("answer_r25", payload)


def prepare_draft(raw, plan, matches, state, request):
    """Missing/invalid decisions are audited locally; never synthesize a claim."""
    result = r18_generation.PreparedDraft
    if not isinstance(raw, R23Draft):
        return result(None, [], ["r25_invalid_draft"], 0, 0)
    try:
        raw = R23Draft.model_validate(raw.model_dump(warnings=False), strict=True)
    except (ValidationError, ValueError, TypeError, AttributeError):
        return result(None, [], ["r25_invalid_draft"], 0, 0)
    whole, _, pairs = _catalog(request, plan, state, matches)
    by_id = {m.evidence.id: m for m in matches}
    reqs = {s.id for s in plan.subquestions}
    count = sum(len(d.proposals) for d in raw.decisions)
    if count > MAX_PROPOSALS or len(raw.decisions) > 2 * len(reqs) + 4:
        return result(None, [], ["r25_draft_limit"], count, 0)
    keys = Counter(d.requirement_id for d in raw.decisions)
    issues = ["r25_missing_decision:" + sid for sid in sorted(reqs) if not keys[sid]]
    kept, origins, seen_text = [], [], set()
    for i, decision in enumerate(raw.decisions):
        prefix = f"r25_row_{i}"
        sid = decision.requirement_id
        if sid not in reqs or keys[sid] != 1:
            issues.append(prefix + ":invalid_or_duplicate_requirement")
            continue
        if len(decision.proposals) > MAX_PER_REQUIREMENT:
            issues.append(prefix + ":per_requirement_limit")
            continue
        if not decision.proposals and not decision.gap_reason.strip():
            issues.append(prefix + ":missing_gap_reason")
            continue
        allowed = {alias for owner, alias in pairs if owner == sid}
        if len(decision.skipped_sources) > 2 * len(allowed) + 4:
            issues.append(prefix + ":skip_limit")
            continue
        selected = Counter(p.evidence_id for p in decision.proposals)
        skipped = Counter(p.evidence_id for p in decision.skipped_sources)
        for j, skip in enumerate(decision.skipped_sources):
            if (
                skip.evidence_id not in allowed
                or skipped[skip.evidence_id] != 1
                or not 0 < len(skip.reason.strip()) <= MAX_SKIP_REASON
            ):
                issues.append(f"{prefix}_skip_{j}:invalid_skip")
        for alias in sorted(allowed - set(selected) - set(skipped)):
            issues.append(f"{prefix}:unconsidered_source:{alias}")
        for alias in sorted(set(selected) & set(skipped)):
            issues.append(f"{prefix}:conflicting_source_decision:{alias}")
        for j, proposal in enumerate(decision.proposals):
            origin = f"{prefix}_{j}"
            span = whole.get(proposal.evidence_id)
            match = by_id.get(span.evidence_id) if span else None
            if match is None or sid not in match.subquestion_ids or match.support == "background":
                issues.append(origin + ":invalid_source_ownership")
                continue
            if selected[proposal.evidence_id] > MAX_PER_PAIR:
                issues.append(origin + ":per_pair_limit")
                continue
            if proposal.evidence_id in skipped:
                continue
            pair = (
                pairs[sid, proposal.evidence_id]
                if proposal.mode == "exact_reviewed" and not proposal.text
                else _prepare_pair(proposal, sid, span, match, plan, by_id, state, request)
            )
            if pair.issue or pair.claim is None:
                issues.append(origin + ":" + (pair.issue or "invalid_proposal"))
                continue
            normalized = (sid, r18_generation._text_key(pair.claim.text))
            if normalized in seen_text:
                issues.append(origin + ":duplicate_proposal")
                continue
            kept.append(pair.claim)
            origins.append(origin + ":" + span.id)
            seen_text.add(normalized)
    draft = r17_generation.resolve_draft(
        GenerationDraft(claims=kept, clarification=raw.clarification), matches, plan
    )
    if draft is None:
        issues.append("r25_invalid_resolved_draft")
    return result(draft, origins, issues, count, 0)
