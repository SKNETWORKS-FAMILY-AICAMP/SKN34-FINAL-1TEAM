"""Demand-first bounded proposals. The server binds the complete real span.

Selection is not approval. No source promotion, fabricated citation, automatic
fallback or relaxed numerical/condition/semantic/safety guard.
"""

from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import ValidationError

from . import (
    generation,
    r17_generation,
    r17_review,
    r18_generation,
    r19_generation,
    r21_validation,
    r23_review,
    validation,
)
from .schemas import Claim, GenerationDraft, StrictModel

MAX_PROPOSALS = 24
MAX_PER_REQUIREMENT = 12
MAX_PER_PAIR = 2
MAX_TEXT = 600


class R23Proposal(StrictModel):
    evidence_id: str
    mode: Literal["exact_reviewed", "grounded_text"]
    text: str


class R23RequirementDecision(StrictModel):
    requirement_id: str
    proposals: list[R23Proposal]
    gap_reason: str


class R23Draft(StrictModel):
    decisions: list[R23RequirementDecision]
    clarification: str


def _available(plan, matches):
    """Use only complete spans that can be presented to independent review."""
    spans = r17_generation.source_spans(plan, matches)
    catalog = r23_review._evidence_catalog(plan, matches, spans)
    by_alias = {r["evidence_id"]: r for r in catalog}
    out = {}
    for m in matches:
        if m.support == "background":
            continue
        body = validation.evidence_text(m.evidence).strip()
        whole = next(
            (s for s in spans.values() if s.evidence_id == m.evidence.id and s.text == body), None
        )
        row = by_alias.get(whole.alias) if whole is not None else None
        if (
            whole is not None
            and row is not None
            and not row["metadata_masked"]
            and not r23_review._LINK_PREFIX.search(body)
            and not r23_review._already_masked(body)
        ):
            out[whole.alias] = whole
    return out, [r for r in catalog if r["evidence_id"] in out]


def whole_spans(plan, matches):
    return _available(plan, matches)[0]


def answer_messages(request, plan, state, matches):
    whole, rows = _available(plan, matches)
    by_id = {m.evidence.id: m for m in matches}
    for row in rows:
        span = whole[row["evidence_id"]]
        row.pop("full_body", None)
        row.pop("source_spans", None)
        row["whole_span_id"] = span.id
        row["technical_body"] = span.text
        row["exact_reviewed_allowed"] = (
            by_id[span.evidence_id].evidence.source_type == "reviewed_claim"
            and 0 < len(span.text) <= MAX_TEXT
        )
    payload, _, _ = r23_review._strip_links(
        {
            **r17_generation.context_payload(request, plan, state),
            "evidence": rows,
            "requirements": [
                {
                    "requirement_id": sub.id,
                    "allowed_evidence_ids": [
                        r["evidence_id"] for r in rows if sub.id in r["subquestion_ids"]
                    ],
                }
                for sub in plan.subquestions
            ],
            "request_inventory": r18_generation.inventory(
                plan, matches, {s.id: s for s in whole.values()}
            ),
            "max_total_proposals": MAX_PROPOSALS,
            "max_per_requirement": MAX_PER_REQUIREMENT,
            "max_per_source_requirement": MAX_PER_PAIR,
        }
    )
    return generation.messages("answer_r23", payload)


def prepare_draft(raw, plan, matches, state, request):
    result = r18_generation.PreparedDraft
    if not isinstance(raw, R23Draft):
        return result(None, [], ["r23_invalid_draft"], 0, 0)
    try:
        raw = R23Draft.model_validate(raw.model_dump(warnings=False), strict=True)
    except (ValidationError, ValueError, TypeError, AttributeError):
        return result(None, [], ["r23_invalid_draft"], 0, 0)
    whole = whole_spans(plan, matches)
    by_id = {m.evidence.id: m for m in matches}
    reqs = {s.id for s in plan.subquestions}
    count = sum(len(d.proposals) for d in raw.decisions)
    if count > MAX_PROPOSALS or len(raw.decisions) > 2 * len(reqs) + 4:
        return result(None, [], ["r23_draft_limit"], count, 0)
    keys = Counter(d.requirement_id for d in raw.decisions)
    issues = ["r23_missing_decision:" + sid for sid in sorted(reqs) if not keys[sid]]
    kept, origins, seen_text = [], [], set()
    for i, decision in enumerate(raw.decisions):
        prefix = f"r23_row_{i}"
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
        selected_counts = Counter(p.evidence_id for p in decision.proposals)
        for j, proposal in enumerate(decision.proposals):
            origin = f"{prefix}_{j}"
            span = whole.get(proposal.evidence_id)
            match = by_id.get(span.evidence_id) if span else None
            if match is None or sid not in match.subquestion_ids or match.support == "background":
                issues.append(origin + ":invalid_source_ownership")
                continue
            if selected_counts[proposal.evidence_id] > MAX_PER_PAIR:
                issues.append(origin + ":per_pair_limit")
                continue
            if proposal.mode == "exact_reviewed":
                if proposal.text or match.evidence.source_type != "reviewed_claim":
                    issues.append(origin + ":invalid_exact_selection")
                    continue
                body = span.text
            else:
                body = proposal.text.strip()
            if not 0 < len(body) <= MAX_TEXT:
                issues.append(origin + ":invalid_text_length")
                continue
            if r23_review._LINK_PREFIX.search(body) or r23_review._already_masked(body):
                issues.append(origin + ":protected_claim_text")
                continue
            normalized = (sid, r18_generation._text_key(body))
            if normalized in seen_text:
                issues.append(origin + ":duplicate_proposal")
                continue
            conditional = match.support == "conditional"
            applicability = r19_generation._literal_scope(body) if conditional else ""
            if conditional and not applicability:
                issues.append(origin + ":conditional_scope_missing")
                continue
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
                issues.append(origin + ":" + problem)
                continue
            if (
                conditional
                and not r17_review.claim_spans(
                    GenerationDraft(claims=[canonical], clarification="")
                )[1]
            ):
                issues.append(origin + ":condition_proof_unavailable")
                continue
            kept.append(claim)
            origins.append(origin + ":" + span.id)
            seen_text.add(normalized)
    draft = r17_generation.resolve_draft(
        GenerationDraft(claims=kept, clarification=raw.clarification), matches, plan
    )
    if draft is None:
        issues.append("r23_invalid_resolved_draft")
    return result(draft, origins, issues, count, 0)
