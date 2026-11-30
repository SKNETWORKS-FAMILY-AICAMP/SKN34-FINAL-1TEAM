"""R25: deterministic source-scope gate around independent claim review.

The gate only rejects. It cannot create a claim, approve a claim, synthesize
citations or change semantic/coverage/safety decisions.
"""

from __future__ import annotations

import json

from . import generation, r17_generation, r17_review, r23_generation, r23_review


def _safe_scope_fragments(source):
    from . import r25_scope

    fragments = r25_scope.scope_requirements(source)
    safe, removed, ambiguous = r23_review._strip_links(fragments)
    masked = generation._mask_data(safe)
    if removed or ambiguous or masked != safe or r23_review._already_masked(safe):
        return None
    return masked


def scope_issues(plan, matches, draft):
    """Recompute actual selected source ownership and required metadata scope."""
    from . import r25_scope

    if not r17_generation.resolved_valid(draft, plan, matches):
        return ["r25_invalid_resolved_draft"]
    by_id = {m.evidence.id: m for m in matches}
    available = {span.evidence_id for span in r23_generation.whole_spans(plan, matches).values()}
    issues = []
    for i, claim in enumerate(draft.claims):
        match = by_id.get(claim.evidence_ids[0]) if len(claim.evidence_ids) == 1 else None
        if (
            match is None
            or match.evidence.id not in available
            or claim.subquestion_id not in match.subquestion_ids
        ):
            issues.append(f"r25_claim_{i}:scope_source_unconfirmed")
            continue
        issue = r25_scope.scope_issue(claim.text, match)
        if issue or _safe_scope_fragments(match) is None:
            # Do not write arbitrary metadata, claim text or personal data to trace.
            issues.append(f"r25_claim_{i}:required_source_scope_missing_or_invalid")
    return issues


def verification_messages(request, plan, state, matches, draft, *, safety_notices=None):
    """Reuse the actual R23 selected span packet and all privacy boundaries."""
    original = r23_review.verification_messages(
        request,
        plan,
        state,
        matches,
        draft,
        safety_notices=safety_notices,
    )
    packet = json.loads(original[1][1])
    errors = scope_issues(plan, matches, draft)
    if errors:
        # This path should not be sent to the model by R25 workflow.
        packet["draft_selection_valid"] = False
        packet["draft"] = []
    else:
        by_id = {m.evidence.id: m for m in matches}
        for row, claim in zip(packet["draft"], draft.claims, strict=True):
            source = by_id[claim.evidence_ids[0]]
            fragments = _safe_scope_fragments(source)
            if fragments is None:
                row["mandatory_scope_unconfirmed"] = True
                row["mandatory_scope_fragments"] = []
            else:
                row["mandatory_scope_unconfirmed"] = False
                row["mandatory_scope_fragments"] = fragments
            row["claim_evaluation_unit"] = "one_independent_contribution"
    return generation.messages("verify_r25", packet)


def to_guarded_report(plan, matches, draft, checked):
    """Scope is necessary, never sufficient; reuse the exact R17 proof gate."""
    if scope_issues(plan, matches, draft):
        return None
    return r17_review.to_guarded_report(plan, matches, draft, checked)
