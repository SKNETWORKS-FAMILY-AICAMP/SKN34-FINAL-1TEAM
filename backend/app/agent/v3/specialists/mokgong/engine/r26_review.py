"""R26: separately certified, predeclared review branches.

No branch is an approval candidate until the independent verifier explicitly
certifies its exact accepted set, source-scope witnesses and whole-set safety.
All R25, R17 and R21 guards remain in force.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from . import (
    generation,
    r17_generation,
    r17_review,
    r21_validation,
    r25_review,
    r25_scope,
    validation,
)
from .schemas import GenerationDraft, StrictModel


class R26ScopeCheck(StrictModel):
    claim_index: int
    witness_ids: list[str]


class R26BranchReview(StrictModel):
    branch_id: str
    review: r17_review.R17Review
    approved_claim_indices: list[int]
    scope_checks: list[R26ScopeCheck]
    safety_reason: str


class R26ReviewBundle(StrictModel):
    branches: list[R26BranchReview]


@dataclass(frozen=True)
class Branch:
    name: str
    draft: r17_generation.R17ResolvedDraft


@dataclass(frozen=True)
class BoundBranch:
    branch: Branch
    branch_id: str
    rows: list[dict]

    @property
    def draft(self):
        return self.branch.draft


@dataclass(frozen=True)
class SelectedBranch:
    draft: GenerationDraft
    report: object | None
    accepted: validation.Validated
    branch_id: str
    issues: list[str]
    branch_name: str = ""
    outcome: Literal["approved", "rejected", "invalid"] = "invalid"


def _digest_id(value):
    # A full SHA-256 rendered using a letter-only alphabet. The identity is
    # independent of masking/phone-number heuristics; not a source proof.
    return "B" + r17_generation._digest(value).translate(
        str.maketrans("0123456789abcdef", "abcdefghijklmnop")
    )


def prepare_branches(plan, matches, draft):
    """Predeclare at most two immutable branches BEFORE the review call."""
    if not draft.claims or r25_review.scope_issues(plan, matches, draft):
        return []
    branches = [Branch("full", draft)]
    by_id = {m.evidence.id: m for m in matches}
    scoped = [
        i
        for i, c in enumerate(draft.claims)
        if r25_scope.scope_requirements(by_id[c.evidence_ids[0]])
    ]
    ordinary = [i for i in range(len(draft.claims)) if i not in scoped]
    # A separately reviewed information-only subset may reduce complexity.
    # Being ordinary/unscoped does NOT establish relevance or safety.
    # Do not choose a subset based on any model review outcome.
    if plan.risk_flags and scoped and 0 < len(ordinary) <= 12:
        raw = GenerationDraft(
            claims=[
                draft.claims[i].model_copy(
                    update={
                        "evidence_ids": [draft.selected_span_ids[i]],
                    },
                    deep=True,
                )
                for i in ordinary
            ],
            clarification=draft.clarification,
        )
        smaller = r17_generation.resolve_draft(raw, matches, plan)
        if (
            smaller is None
            or smaller.claims != [draft.claims[i] for i in ordinary]
            or smaller.selected_span_ids != [draft.selected_span_ids[i] for i in ordinary]
            or r25_review.scope_issues(plan, matches, smaller)
        ):
            return []
        branches.append(Branch("restricted", smaller))
    return branches


def _witness_row(name, index, claim, source, row):
    """Bind exact technical boundary and canonical scope to rendered text."""
    fragments = r25_review._safe_scope_fragments(source)
    if (
        fragments is None
        or row.get("text") != claim.text
        or row.get("applicability") != claim.applicability
        or row.get("mandatory_scope_unconfirmed")
        or row.get("mandatory_scope_fragments") != fragments
        or not row.get("whole_claim_span_id")
    ):
        return None
    witnesses = []
    body_end = len(claim.text)
    if fragments:
        suffix = r25_scope.scope_text(source)
        if not suffix or not claim.text.endswith(" " + suffix):
            return None
        body_end -= len(suffix) + 1
        cursor = body_end + 1 + len(r25_scope._SCOPE_LABEL)
        for n, fragment in enumerate(fragments, 1):
            end = cursor + len(fragment)
            if claim.text[cursor:end] != fragment:
                return None
            witnesses.append(
                {
                    "id": f"{name}.W{index}.{n}",
                    "start": cursor,
                    "end": end,
                    "text": fragment,
                }
            )
            cursor = end + 1
        if cursor != len(claim.text) + 1:
            return None
    body = claim.text[:body_end]
    if not body.strip():
        return None
    # Exact selected source span remains the ONLY technical evidence.
    return {
        **row,
        "technical_text": body,
        "technical_start": 0,
        "technical_end": body_end,
        "scope_witnesses": witnesses,
    }


def _bound_packets(request, plan, state, matches, draft, safety_notices=None):
    notices = validation.safety_notices(plan.risk_flags)
    if safety_notices is not None and safety_notices != notices:
        return None, []
    branches = prepare_branches(plan, matches, draft)
    if not branches:
        return None, []
    by_id = {m.evidence.id: m for m in matches}
    common = None
    result = []
    for branch in branches:
        packet = json.loads(
            r25_review.verification_messages(
                request,
                plan,
                state,
                matches,
                branch.draft,
                safety_notices=notices,
            )[1][1]
        )
        rows = packet.pop("draft")
        if not packet.pop("draft_selection_valid") or len(rows) != len(branch.draft.claims):
            return None, []
        if common is None:
            common = packet
        elif common != packet:
            return None, []
        bound_rows = []
        for i, (claim, row) in enumerate(zip(branch.draft.claims, rows, strict=True)):
            if row.get("claim_index") != i:
                return None, []
            bound = _witness_row(
                branch.name,
                i,
                claim,
                by_id[claim.evidence_ids[0]],
                row,
            )
            if bound is None:
                return None, []
            bound_rows.append(bound)
        # No unmasked data or reconstructed hidden source text may enter the
        # packet. Bind the actual masked packet plus the exact canonical draft.
        if generation._mask_data(bound_rows) != bound_rows:
            return None, []
        branch_id = _digest_id(
            {
                "branch": branch.name,
                "draft_sha256": branch.draft.draft_sha256,
                "request_sha256": r17_generation._digest(request.model_dump(mode="json")),
                "state_sha256": r17_generation._digest(state.model_dump(mode="json")),
                "common": common,
                "rows": bound_rows,
            }
        )
        result.append(BoundBranch(branch, branch_id, bound_rows))
    return common, result


def verification_messages(request, plan, state, matches, draft, *, safety_notices=None):
    common, branches = _bound_packets(
        request,
        plan,
        state,
        matches,
        draft,
        safety_notices,
    )
    packet = {
        "draft_selection_valid": bool(branches),
        "common": common or {},
        "branches": [
            {
                "branch_id": b.branch_id,
                "branch_name": b.branch.name,
                "draft_selection_valid": True,
                "draft": b.rows,
            }
            for b in branches
        ],
    }
    return generation.messages("verify_r26", packet)


def bound_branches(request, plan, state, matches, draft):
    """The exact request-bound candidates used in verification and selection."""
    return _bound_packets(request, plan, state, matches, draft)[1]


def _strict(checked):
    if not isinstance(checked, R26ReviewBundle):
        return None
    try:
        return R26ReviewBundle.model_validate(checked.model_dump(warnings=False), strict=True)
    except (ValidationError, TypeError, ValueError, AttributeError):
        return None


def _scope_check_issue(b, result, positive):
    """Check exact scope witnesses for the branch's positive claim set."""
    required_scope = {i for i in positive if b.rows[i]["scope_witnesses"]}
    scope_rows = result.scope_checks
    scope_indices = [row.claim_index for row in scope_rows]
    if (
        len(scope_indices) != len(set(scope_indices))
        or not set(scope_indices) <= set(positive)
        or not required_scope <= set(scope_indices)
    ):
        return "scope_check_indices"
    by_index = {row.claim_index: row for row in scope_rows}
    for index in required_scope:
        row = by_index[index]
        want = [w["id"] for w in b.rows[index]["scope_witnesses"]]
        if row.witness_ids != want:
            return "scope_witnesses"
    # An optional row for an ordinary claim is harmless only when it is
    # explicitly empty. It cannot smuggle a witness or cross-claim proof.
    for index, row in by_index.items():
        if index not in required_scope and row.witness_ids:
            return "scope_witnesses"
    return None


def _is_structurally_valid_rejection(plan, matches, b, result) -> bool:
    """Recognize a complete, request-bound review that approves no usable branch."""
    review = result.review
    count = len(b.rows)
    indices = [r.claim_index for r in review.reviews]
    if len(indices) != count or set(indices) != set(range(count)):
        return False
    if any(
        not (row.supported and row.applicable and row.safe)
        and (row.source_span_id or row.condition_span_id)
        for row in review.reviews
    ):
        return False
    positive = sorted(
        r.claim_index for r in review.reviews if r.supported and r.applicable and r.safe
    )
    if result.approved_claim_indices != positive:
        return False
    if not 0 < len(result.safety_reason.strip()) <= 1000:
        return False
    if _scope_check_issue(b, result, positive) is not None:
        return False
    # Validate the nested requirement/atom coverage and every positive claim's
    # source binding even when whole-set safety refuses the branch. This report
    # is inspection-only; it is never used to accept a claim from a rejection.
    inspected = r17_review.to_guarded_report(
        plan,
        matches,
        b.draft,
        review.model_copy(update={"combination_safe": True}),
    )
    if inspected is None or any(
        row.reason == "r16_coverage_structure_unconfirmed"
        for row in (*inspected.requirement_checks, *inspected.atom_checks)
    ):
        return False
    guarded_by_index = {row.claim_index: row for row in inspected.reviews}
    if any(
        row.supported
        and row.applicable
        and row.safe
        and not (
            guarded_by_index.get(row.claim_index)
            and guarded_by_index[row.claim_index].supported
            and guarded_by_index[row.claim_index].applicable
            and guarded_by_index[row.claim_index].safe
        )
        for row in review.reviews
    ):
        return False
    return not positive or not review.safety_complete or not review.combination_safe


def _certificate(b, result):
    """The certificate is an additional rejection boundary, not a verdict."""
    review = result.review
    count = len(b.rows)
    indices = [r.claim_index for r in review.reviews]
    if len(indices) != count or set(indices) != set(range(count)):
        return "review_indices"
    positive = sorted(
        r.claim_index for r in review.reviews if r.supported and r.applicable and r.safe
    )
    if not positive or result.approved_claim_indices != positive:
        return "approved_set"
    if not review.safety_complete or not review.combination_safe:
        return "unsafe_or_incomplete"
    if not 0 < len(result.safety_reason.strip()) <= 1000:
        return "missing_safety_reason"
    return _scope_check_issue(b, result, positive)


def _none(plan, draft, issues, *, outcome: Literal["rejected", "invalid"] = "invalid"):
    missing = {s.id for s in plan.subquestions}
    return SelectedBranch(
        draft,
        None,
        validation.Validated([], [], missing, []),
        "",
        [*issues, "r26_no_certified_branch"],
        "",
        outcome,
    )


def select_branch(request, plan, state, matches, draft, checked):
    """Recompute request-bound branches; never borrow approvals between them."""
    _, branches = _bound_packets(request, plan, state, matches, draft)
    checked = _strict(checked)
    if not branches or checked is None:
        return _none(plan, draft, ["r26_invalid_review_bundle"])
    ids = [row.branch_id for row in checked.branches]
    if len(ids) != len(branches) or set(ids) != {b.branch_id for b in branches}:
        return _none(plan, draft, ["r26_branch_identity_mismatch"])
    by_id = {r.branch_id: r for r in checked.branches}
    issues = []
    all_branches_rejected = True
    for b in branches:
        row = by_id[b.branch_id]
        prefix = f"r26_{b.branch.name}:"
        if _is_structurally_valid_rejection(plan, matches, b, row):
            positive = [
                r.claim_index for r in row.review.reviews if r.supported and r.applicable and r.safe
            ]
            issues.append(prefix + ("approved_set" if not positive else "unsafe_or_incomplete"))
            continue
        all_branches_rejected = False
        issue = _certificate(b, row)
        if issue:
            issues.append(prefix + issue)
            continue
        guarded = r25_review.to_guarded_report(
            plan,
            matches,
            b.branch.draft,
            row.review,
        )
        if guarded is None or not guarded.safety_complete:
            issues.append(prefix + "guarded_report_invalid")
            continue
        accepted = r21_validation.validate(
            b.branch.draft,
            plan,
            matches,
            state,
            request.question,
            report=guarded,
            require_review=True,
        )
        # The exact accepted set must be the one independently assessed for
        # whole-set safety. A later guard dropping even one certified member
        # invalidates this branch, not a license to emit an unreviewed subset.
        wanted = row.approved_claim_indices
        if accepted.accepted_indices != wanted or accepted.claims != [
            b.branch.draft.claims[i] for i in wanted
        ]:
            issues.append(prefix + "certified_set_mismatch")
            issues.extend(accepted.issues)
            continue
        return SelectedBranch(
            b.branch.draft,
            guarded,
            accepted,
            b.branch_id,
            [*issues, *accepted.issues],
            b.branch.name,
            "approved",
        )
    return _none(
        plan,
        draft,
        issues,
        outcome="rejected" if all_branches_rejected else "invalid",
    )
