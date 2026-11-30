"""R21: source-led proposal rows, explicit literal scope, unchanged review.

The model must inspect each available requirement/source pair, including
sources that only address one aspect. A skipped or missing row supplies no
claim. Each proposed claim binds one real source span. No source is promoted,
and no claim is accepted until the existing independent semantic and safety
review, citation, scope and numerical guards all accept it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from pydantic import ValidationError

from . import generation, r17_generation, r17_review, r18_generation, r19_generation, r21_validation
from .schemas import Claim, GenerationDraft, StrictModel

MAX_PROPOSALS = 24
MAX_PER_PAIR = 2
MAX_TEXT = 600


class R21Proposal(StrictModel):
    source_span_id: str
    text: str
    scope_quote: str


class R21SourceDecision(StrictModel):
    requirement_id: str
    evidence_id: str
    proposals: list[R21Proposal]
    skip_reason: str


class R21Draft(StrictModel):
    decisions: list[R21SourceDecision]
    clarification: str


@dataclass(frozen=True)
class SourcePair:
    requirement_id: str
    alias: str
    match_id: str
    span_ids: tuple[str, ...]


def source_pairs(plan, matches, spans):
    pairs = {}
    aliases = generation.evidence_aliases(matches)
    for sub in plan.subquestions:
        for match in matches:
            if match.support == "background" or sub.id not in match.subquestion_ids:
                continue
            ids = tuple(s.id for s in spans.values() if s.evidence_id == match.evidence.id)
            if not ids:
                continue
            alias = aliases[match.evidence.id]
            key = (sub.id, alias)
            pairs[key] = SourcePair(sub.id, alias, match.evidence.id, ids)
    return pairs


def answer_messages(request, plan, state, matches):
    spans = r17_generation.source_spans(plan, matches)
    pairs = source_pairs(plan, matches, spans)
    rows = r17_generation.evidence_payload(plan, matches, spans)
    by_alias = {r["evidence_id"]: r for r in rows}
    for row in rows:
        row["source_spans"] = [
            {"span_id": s.id, "start": s.start, "end": s.end, "text": s.text}
            for s in spans.values()
            if s.alias == row["evidence_id"]
        ]
        # The whole selected span is explicit, never reconstructed from parts.
        row.pop("body_parts", None)
    return generation.messages(
        "answer_r21",
        {
            **r17_generation.context_payload(request, plan, state),
            "evidence": rows,
            "source_decisions_required": [
                {
                    "requirement_id": p.requirement_id,
                    "evidence_id": p.alias,
                    "allowed_source_span_ids": list(p.span_ids),
                    "support": by_alias[p.alias]["support"],
                }
                for p in pairs.values()
            ],
            "request_inventory": r18_generation.inventory(plan, matches, spans),
            "max_total_proposals": MAX_PROPOSALS,
            "max_per_source_requirement": MAX_PER_PAIR,
        },
    )


def prepare_draft(raw, plan, matches, state, request):
    """Recompute pair ownership and literal scope, never repair a bad reference."""
    result = r18_generation.PreparedDraft
    if not isinstance(raw, R21Draft):
        return result(None, [], ["r21_invalid_draft"], 0, 0)
    try:
        raw = R21Draft.model_validate(raw.model_dump(warnings=False), strict=True)
    except (ValidationError, ValueError, TypeError, AttributeError):
        return result(None, [], ["r21_invalid_draft"], 0, 0)
    spans = r17_generation.source_spans(plan, matches)
    pairs = source_pairs(plan, matches, spans)
    by_id = {m.evidence.id: m for m in matches}
    count = sum(len(d.proposals) for d in raw.decisions)
    if count > MAX_PROPOSALS or len(raw.decisions) > 2 * len(pairs) + 4:
        return result(None, [], ["r21_draft_limit"], count, 0)
    keys = Counter((d.requirement_id, d.evidence_id) for d in raw.decisions)
    issues = ["r21_missing_decision:" + ":".join(k) for k in pairs if k not in keys]
    kept, origins = [], []
    seen_text = set()
    for i, decision in enumerate(raw.decisions):
        prefix = f"r21_row_{i}"
        key = (decision.requirement_id, decision.evidence_id)
        pair = pairs.get(key)
        if pair is None or keys[key] != 1:
            issues.append(prefix + ":invalid_or_duplicate_pair")
            continue
        if len(decision.proposals) > MAX_PER_PAIR:
            issues.append(prefix + ":per_pair_limit")
            continue
        if bool(decision.proposals) == bool(decision.skip_reason.strip()):
            issues.append(prefix + ":invalid_decision")
            continue
        match = by_id[pair.match_id]
        for j, proposal in enumerate(decision.proposals):
            origin = f"{prefix}_{j}"
            span = spans.get(proposal.source_span_id)
            if span is None or span.id not in pair.span_ids or span.evidence_id != pair.match_id:
                issues.append(origin + ":invalid_span_ownership")
                continue
            body = proposal.text.strip()
            if not 0 < len(body) <= MAX_TEXT:
                issues.append(origin + ":invalid_text_length")
                continue
            normalized = (pair.requirement_id, r18_generation._text_key(body))
            if normalized in seen_text:
                issues.append(origin + ":duplicate_proposal")
                continue
            conditional = match.support == "conditional"
            quote = proposal.scope_quote.strip()
            # A supplied qualifier must be literal and independently recognized.
            # No model-generated scope outside the actual rendered claim.
            if quote and (quote not in body or not r19_generation._literal_scope(quote)):
                issues.append(origin + ":invalid_scope_quote")
                continue
            applicability = (quote or r19_generation._literal_scope(body)) if conditional else ""
            if conditional and not applicability:
                issues.append(origin + ":conditional_scope_missing")
                continue
            claim = Claim(
                subquestion_id=pair.requirement_id,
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
            if conditional:
                # Actual proof must exist in the body before asking the reviewer.
                # Availability is never equivalent to semantic approval.
                _, conditions = r17_review.claim_spans(
                    GenerationDraft(claims=[canonical], clarification="")
                )
                if not conditions:
                    issues.append(origin + ":condition_proof_unavailable")
                    continue
            kept.append(claim)
            origins.append(origin + ":" + span.id)
            seen_text.add(normalized)
    draft = r17_generation.resolve_draft(
        GenerationDraft(claims=kept, clarification=raw.clarification),
        matches,
        plan,
    )
    if draft is None:
        issues.append("r21_invalid_resolved_draft")
    return result(draft, origins, issues, count, 0)
