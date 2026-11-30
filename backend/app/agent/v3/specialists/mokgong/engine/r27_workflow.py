"""R27: facet-local source admission, independent branch review and selective repair."""

from __future__ import annotations

import hashlib
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from . import (
    generation,
    question_plan,
    r15_cost,
    r15_requirements,
    r16_workflow,
    r18_requirements,
    r21_validation,
    r23_review,
    r24_generation,
    r24_retrieval,
    r25_review,
    r26_generation,
    r26_review,
    r27_answers,
    r27_final_use,
    r27_repair,
    r27_sources,
    understanding,
    validation,
)
from .r27_sources import KR, FacetRequest
from .schemas import ConsultInput, ConsultOutput, Trace
from .state_transitions import apply_transition
from .stateful_requirements import R14Analysis, prepare_request, valid_context_conditions
from .workflow import _empty, _Run

R27_AS_OF = date(2026, 11, 28)
MAX_MODEL_CALLS = 5
MAX_SEARCH_CALLS = 2
MAX_EVIDENCE = 12


def _record_review_outcome(trace, outcome: str, *, source_proof_valid: bool) -> None:
    """Keep the latest usable review decision and make integrity failures sticky."""
    if not source_proof_valid or outcome == "invalid":
        trace.review_outcome = "invalid"
    elif outcome == "approved":
        # A fresh approved draft supersedes an earlier rejected/invalid draft.
        trace.review_outcome = "approved"
    elif trace.review_outcome != "invalid":
        trace.review_outcome = "rejected"


@dataclass(frozen=True, slots=True)
class R27AnalysisPreparation:
    analysis: R14Analysis | None
    model_calls: int
    failed: bool
    risk_flags: tuple[str, ...] = ()


def _bounded_options(options):
    return options.model_copy(
        update={
            "max_model_calls": min(MAX_MODEL_CALLS, options.max_model_calls),
            "max_search_calls": min(MAX_SEARCH_CALLS, options.max_search_calls),
            "evidence_limit": min(MAX_EVIDENCE, options.evidence_limit),
        }
    )


async def _prepare_analysis(run, request, scoped, base):
    skip_analysis = not request.context_conditions and r15_cost.simple_analysis_free(
        request,
        scoped,
        base,
    )
    analysis = None
    if skip_analysis:
        run.trace.warnings.append("r27_simple_analysis_skipped")
    elif run.model_left >= 3:
        analysis = await run.call(
            R14Analysis,
            r18_requirements.analysis_messages(request, scoped, base),
        )
    if analysis is None and not skip_analysis:
        run.trace.requirement_analysis_fallback = True
        run.trace.warnings.append("requirement_analysis_unavailable")
    return analysis, skip_analysis


async def prepare_r27_analysis(
    request: ConsultInput,
    *,
    model,
    options,
) -> R27AnalysisPreparation:
    """Prepare the R14 interpretation under the same R27 model-call ceiling."""
    if not valid_context_conditions(request.context_conditions):
        raise ValueError("목공 비요청 조건 범위 불일치")
    trace = Trace(strategy="R27", path="r27_requirements_source_filter")
    run = _Run(_bounded_options(options), trace, model, None, None, "hybrid")
    scoped = prepare_request(request)
    base = understanding.deterministic_plan(scoped)
    analysis, _ = await _prepare_analysis(run, request, scoped, base)
    frame = question_plan.build_question_frame(request, scoped, base, analysis)
    return R27AnalysisPreparation(
        analysis=analysis,
        model_calls=trace.model_calls,
        failed=trace.api_failed,
        risk_flags=frame.risk_flags,
    )


def _build_legacy_plan(request, scoped, base, analysis):
    """An indivisible active request is one reviewable unit, not zero units.

    R27 uses the exact existing root quote as a single facet only when no
    explicit facets exist for that owner. No new semantic requirement is
    inferred and the R18/R26 planning contracts remain unchanged.
    """
    plan = r18_requirements.build_r27_plan(request, scoped, base, analysis)
    if not r15_requirements.validate_relation_graph(plan):
        return plan
    existing = {atom.id for atom in plan.atoms}
    owners = {atom.subquestion_id for atom in plan.atoms if atom.kind == "facet"}
    atoms = []
    for atom in plan.atoms:
        if atom.kind != "request" or atom.subquestion_id in owners:
            atoms.append(atom)
            continue
        facet_id = f"{atom.subquestion_id}.a2"
        if facet_id in existing:
            return plan
        atoms.append(atom.model_copy(update={"related_atom_ids": [facet_id]}, deep=True))
        atoms.append(
            r15_requirements.RequirementAtom(
                id=facet_id,
                subquestion_id=atom.subquestion_id,
                kind="facet",
                request_quote=atom.request_quote,
                role="facet",
                relation="part_of",
                related_atom_ids=[atom.id],
            )
        )
        existing.add(facet_id)
    return plan.model_copy(update={"atoms": atoms}, deep=True)


def _build_plan(request, scoped, base, analysis):
    return question_plan.build_question_plan(request, scoped, base, analysis)


async def _retrieve_with_first_batch(run: _Run, plan):
    """Capture the first R24 search batch without changing its two-search policy."""
    first_batch = []
    captured = False
    original_search = run.search

    async def capture(search_plan):
        nonlocal captured
        result = await original_search(search_plan)
        if not captured:
            first_batch.extend(result[0])
            captured = True
        return result

    run.search = capture
    try:
        matches = await r24_retrieval.retrieve(run, plan)
    finally:
        run.search = original_search
    return matches, first_batch


def _facet_requests(request, plan, state, matches) -> tuple[FacetRequest, ...]:
    """Build the complete owner-scoped allowlist; lexical hints may only change ordering."""
    hinted = r27_repair._hint_sources(request, plan, state, list(matches))
    by_id = {match.evidence.id: match for match in matches}
    out = []
    for atom in plan.atoms:
        if atom.kind != "facet":
            continue
        hinted_ids = [
            evidence_id
            for evidence_id in hinted.get(atom.id, ())
            if evidence_id in by_id and atom.subquestion_id in by_id[evidence_id].subquestion_ids
        ]
        # R24 resolver eligibility and R27 facet proof decide admissibility. A
        # lexical shared-term/dimension hint is navigation only, never a recall gate.
        owned_ids = [
            match.evidence.id for match in matches if atom.subquestion_id in match.subquestion_ids
        ]
        ids = tuple(dict.fromkeys((*hinted_ids, *owned_ids)))
        out.append(
            FacetRequest(
                facet_id=atom.id,
                subquestion_id=atom.subquestion_id,
                text=atom.request_quote,
                candidate_evidence_ids=ids,
                context_tags=frozenset(),
            )
        )
    return tuple(out)


def _answer_messages(request, plan, state, matches, source_filter):
    """Replace broad R26 facet hints with the exact R27 source-filter allowlist."""
    if not r27_sources.is_verified_source_filter_result(source_filter):
        raise TypeError("R27 answer generation requires an issued, unchanged SourceFilterResult")
    messages = r26_generation.answer_messages(request, plan, state, list(matches))
    payload = json.loads(messages[1][1])
    aliases = generation.evidence_aliases(list(matches))
    by_id = {match.evidence.id: match for match in matches}
    hints = []
    policy_decisions = []
    for facet in source_filter.facets:
        candidates = []
        facet_dimensions = r24_generation.dimensions(facet.text)
        facet_terms = r15_requirements._facet_terms(facet.text)
        for evidence_id in source_filter.eligible_by_facet.get(facet.facet_id, ()):
            alias = aliases.get(evidence_id)
            match = by_id.get(evidence_id)
            if alias is not None and match is not None:
                body = validation.evidence_text(match.evidence)
                shared_terms = sorted(facet_terms & r15_requirements._facet_terms(body))[:6]
                dimension_overlap = [
                    dimension
                    for dimension in facet_dimensions
                    if dimension in r24_generation.dimensions(body)
                ]
                candidates.append(
                    {
                        "evidence_id": alias,
                        "shared_terms": shared_terms,
                        "dimension_overlap": dimension_overlap,
                        "semantic_review_required": not bool(shared_terms or dimension_overlap),
                    }
                )
        hints.append(
            {
                "atom_id": facet.facet_id,
                "requirement_id": facet.subquestion_id,
                "request_quote": facet.text,
                "facet_dimensions": list(facet_dimensions),
                "candidate_sources": candidates,
            }
        )
        for decision in source_filter.decisions:
            if decision.facet_id != facet.facet_id or not decision.eligible:
                continue
            alias = aliases.get(decision.evidence_id)
            if alias is None:
                continue
            policy_decisions.append(
                {
                    "atom_id": facet.facet_id,
                    "evidence_id": alias,
                    "jurisdiction": decision.jurisdiction,
                    "edition": decision.edition,
                    "source_class": decision.source_class,
                    "legal_effect": decision.legal_effect,
                    "runtime_status": decision.runtime_status,
                    "conditions": list(decision.conditions),
                    "exclusions": list(decision.exclusions),
                }
            )
    payload["facet_source_hints"] = hints
    payload["r27_source_policy_decisions"] = policy_decisions
    payload["r27_source_policy_notes"] = [
        {"atom_id": facet_id, "notes": list(notes)}
        for facet_id, notes in source_filter.policy_notes_by_facet.items()
        if notes
    ]
    payload = generation._mask_data(payload)
    payload, _, _ = r23_review._strip_links(payload)
    messages[1] = ("user", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    messages[0] = (messages[0][0], messages[0][1] + "\n\n" + generation.prompt("answer_r27"))
    return messages


def _validate_initial_facet_allocations(
    raw, prepared, plan, matches, source_filter, *, raw_only=False
):
    """Bind every initial R26 allocation to R27's exact facet-local allowlist."""
    if not r27_sources.is_verified_source_filter_result(source_filter):
        return {}, ["r27_source_filter_proof_unverified"]
    if raw_only and (
        not r15_requirements.validate_relation_graph(plan)
        or list(source_filter.matches) != list(matches)
    ):
        return {}, ["r27_initial_facet_source_or_graph_invalid"]
    facets = {atom.id: atom for atom in plan.atoms if atom.kind == "facet"}
    if len(facets) != sum(atom.kind == "facet" for atom in plan.atoms):
        return {}, ["r27_duplicate_plan_facet_id"]
    filter_facets = {facet.facet_id: facet for facet in source_filter.facets}
    if (
        set(filter_facets) != set(facets)
        or set(source_filter.eligible_by_facet) != set(facets)
        or any(
            filter_facets[atom_id].subquestion_id != atom.subquestion_id
            or filter_facets[atom_id].text != atom.request_quote
            for atom_id, atom in facets.items()
        )
    ):
        return {}, ["r27_facet_filter_plan_binding_invalid"]
    if not isinstance(raw, r26_generation.R23Draft) or (
        not raw_only and (prepared is None or prepared.draft is None)
    ):
        return {}, ["r27_initial_facet_allocation_draft_missing"]
    rows = raw.facet_allocations
    row_ids = [row.atom_id for row in rows]
    if len(row_ids) != len(set(row_ids)) or set(row_ids) != set(facets):
        return {}, ["r27_initial_facet_allocation_set_invalid"]

    aliases = generation.evidence_aliases(list(matches))
    reverse = {alias: evidence_id for evidence_id, alias in aliases.items()}
    if len(aliases) != len(matches):
        return {}, ["r27_initial_facet_duplicate_evidence_identity"]
    owners = {m.evidence.id: set(m.subquestion_ids) for m in matches}
    claim_sources: dict[str, set[str]] = defaultdict(set)
    if not raw_only:
        for claim in prepared.draft.claims:
            claim_sources[claim.subquestion_id].update(claim.evidence_ids)

    selected: dict[str, tuple[str, ...]] = {}
    issues = []
    for row in rows:
        atom = facets[row.atom_id]
        if len(row.evidence_ids) != len(set(row.evidence_ids)):
            issues.append("r27_initial_facet_allocation_duplicate_source:" + row.atom_id)
            continue
        allowed = set(source_filter.eligible_by_facet.get(row.atom_id, ()))
        actual_ids = []
        for alias in row.evidence_ids:
            evidence_id = reverse.get(alias)
            if evidence_id is None:
                issues.append("r27_initial_facet_allocation_unknown_alias:" + row.atom_id)
                continue
            if evidence_id not in allowed:
                issues.append("r27_initial_facet_allocation_source_not_r27_eligible:" + row.atom_id)
                continue
            if atom.subquestion_id not in owners.get(evidence_id, set()):
                issues.append("r27_initial_facet_allocation_source_wrong_owner:" + row.atom_id)
                continue
            if not raw_only and evidence_id not in claim_sources.get(atom.subquestion_id, set()):
                issues.append(
                    "r27_initial_facet_allocation_source_not_in_surviving_claim:" + row.atom_id
                )
                continue
            actual_ids.append(evidence_id)
        if not actual_ids and not row.gap_reason.strip():
            issues.append("r27_initial_facet_gap_reason_missing:" + row.atom_id)
        selected[row.atom_id] = tuple(dict.fromkeys(actual_ids))
    return selected, list(dict.fromkeys(issues))


_UNALLOCATED_PROPOSAL_SKIP_REASON = "세부 요청에 배분되지 않아 답변에 사용하지 않았습니다."


def _mark_valid_generation_abstention(
    raw, plan, state, request, matches, source_filter, trace
) -> bool:
    """Record a no-claim outcome only for a complete, source-bound R23 abstention."""
    if (
        not isinstance(raw, r26_generation.R23Draft)
        or trace.api_failed
        or trace.errors
        or trace.review_outcome != "not_run"
        or trace.r27_generation_outcome != "not_run"
        or not matches
        or "r27_source_resolution_proof_invalid" in trace.validation_issues
        or "r27_source_resolution_proof_invalid" in trace.warnings
        or not r27_sources.is_verified_source_filter_result(source_filter)
        or list(source_filter.matches) != list(matches)
        or not r15_requirements.validate_relation_graph(plan)
        or getattr(state, "pending_question", "")
        or getattr(state, "unresolved", ())
        or getattr(state, "relevant_evidence_ids", ())
    ):
        return False

    requirement_ids = [sub.id for sub in plan.subquestions]
    if not requirement_ids or len(requirement_ids) != len(set(requirement_ids)):
        return False
    if list(getattr(state, "active_subquestions", ())) != requirement_ids:
        return False
    requirement_set = set(requirement_ids)
    facets = [atom for atom in plan.atoms if atom.kind == "facet"]
    facet_ids = [atom.id for atom in facets]
    if (
        not facets
        or len(facet_ids) != len(set(facet_ids))
        or any(atom.subquestion_id not in requirement_set for atom in facets)
    ):
        return False

    decision_ids = [decision.requirement_id for decision in raw.decisions]
    if len(decision_ids) != len(requirement_ids) or set(decision_ids) != requirement_set:
        return False
    allocation_ids = [row.atom_id for row in raw.facet_allocations]
    if (
        len(allocation_ids) != len(facet_ids)
        or set(allocation_ids) != set(facet_ids)
        or any(row.evidence_ids or not row.gap_reason.strip() for row in raw.facet_allocations)
        or any(not decision.gap_reason.strip() for decision in raw.decisions)
    ):
        return False

    selected, facet_issues = _validate_initial_facet_allocations(
        raw,
        None,
        plan,
        matches,
        source_filter,
        raw_only=True,
    )
    if facet_issues or any(selected.values()):
        return False

    r25 = r26_generation.r25_generation
    try:
        whole, _, pairs = r25._catalog(request, plan, state, matches)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False
    allowed_by_owner: dict[str, set[str]] = defaultdict(set)
    for requirement_id, alias in pairs:
        allowed_by_owner[requirement_id].add(alias)
    by_id = {match.evidence.id: match for match in matches}
    sanitized_decisions = []
    proposal_count = 0

    for decision in raw.decisions:
        requirement_id = decision.requirement_id
        proposals = list(decision.proposals)
        proposal_ids = [proposal.evidence_id for proposal in proposals]
        skipped_ids = [item.evidence_id for item in decision.skipped_sources]
        allowed = allowed_by_owner.get(requirement_id, set())
        proposal_count += len(proposals)
        if (
            len(proposal_ids) != len(set(proposal_ids))
            or len(skipped_ids) != len(set(skipped_ids))
            or set(proposal_ids) & set(skipped_ids)
            or len(proposals) > r25.MAX_PER_REQUIREMENT
            or proposal_count > r25.MAX_PROPOSALS
        ):
            return False

        for proposal in proposals:
            alias = proposal.evidence_id
            span = whole.get(alias)
            match = by_id.get(span.evidence_id) if span is not None else None
            if (
                alias not in allowed
                or match is None
                or requirement_id not in match.subquestion_ids
                or match.support not in {"direct", "conditional"}
                or span.alias != alias
            ):
                return False

        quarantined = [
            r26_generation.R25Skip(
                evidence_id=alias,
                reason=_UNALLOCATED_PROPOSAL_SKIP_REASON,
            )
            for alias in proposal_ids
        ]
        sanitized_decisions.append(
            decision.model_copy(
                update={
                    "proposals": [],
                    "skipped_sources": [*decision.skipped_sources, *quarantined],
                }
            )
        )

    # Re-run the unchanged R25/R26 structural and ownership gates on a private
    # copy. Unallocated proposal text never becomes a claim or public notice.
    sanitized = raw.model_copy(update={"decisions": sanitized_decisions})
    try:
        prepared = r26_generation.prepare_draft(sanitized, plan, matches, state, request)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False
    if prepared.draft is None or prepared.issues or prepared.draft.claims:
        return False

    trace.r27_generation_outcome = "no_evidence"
    return True


def _r25_guard_rejection_ledger(prepared):
    """Return a strict ledger for drafts isolated only from R25 local content guards."""
    if not isinstance(prepared, r26_generation.R27PreparedDraft) or prepared.draft is None:
        return None
    row_issues = [issue for issue in prepared.issues if issue.startswith("r25_row_")]
    guard_audits = [
        issue for issue in prepared.issues if issue.startswith("r27_facet_guard_rejected:")
    ]
    if not row_issues or not guard_audits:
        return None
    if any(
        issue.rsplit(":", 1)[-1] not in r26_generation._LOCAL_GUARD_REJECTIONS
        for issue in row_issues
    ):
        return None
    quarantine_issues = [
        issue
        for issue in prepared.issues
        if issue.startswith("r26_facet_allocation_proposal_quarantined:")
    ]
    if set(prepared.issues) != set(row_issues) | set(guard_audits) | set(quarantine_issues):
        return None
    if len(prepared.issues) != len(set(prepared.issues)) or any(
        not any(issue.endswith(":" + row_issue) for row_issue in row_issues)
        for issue in guard_audits
    ):
        return None
    return row_issues, guard_audits, quarantine_issues


def _r26_quarantine_only_empty_draft(prepared) -> bool:
    """Recognize only an empty R26 draft whose every quarantined proposal is accounted for."""
    if (
        not isinstance(prepared, r26_generation.R27PreparedDraft)
        or prepared.draft is None
        or prepared.draft.claims
        or prepared.origins
        or not isinstance(prepared.effective_raw, r26_generation.R23Draft)
        or any(decision.proposals for decision in prepared.effective_raw.decisions)
    ):
        return False
    quarantine = [
        issue
        for issue in prepared.issues
        if issue.startswith("r26_facet_allocation_proposal_quarantined:")
    ]
    if not quarantine or len(prepared.issues) != len(quarantine):
        return False
    if len(quarantine) != len(set(quarantine)):
        return False

    recorded = set()
    for issue in quarantine:
        parts = issue.split(":", 2)
        if len(parts) != 3:
            return False
        _, requirement_id, alias = parts
        skips = [
            item
            for decision in prepared.effective_raw.decisions
            if decision.requirement_id == requirement_id
            for item in decision.skipped_sources
            if item.evidence_id == alias
            and item.reason == r26_generation.UNALLOCATED_PROPOSAL_SKIP_REASON
        ]
        if len(skips) != 1:
            return False
        recorded.add((requirement_id, alias))
    actual = {
        (decision.requirement_id, item.evidence_id)
        for decision in prepared.effective_raw.decisions
        for item in decision.skipped_sources
        if item.reason == r26_generation.UNALLOCATED_PROPOSAL_SKIP_REASON
    }
    return recorded == actual


def _r25_guard_only_empty_draft(prepared) -> bool:
    """Recognize an empty retry draft backed by an exact R25 guard or R26 quarantine ledger."""
    return bool(
        isinstance(prepared, r26_generation.R27PreparedDraft)
        and prepared.draft is not None
        and not prepared.draft.claims
        and not prepared.origins
        and (
            _r25_guard_rejection_ledger(prepared) is not None
            or _r26_quarantine_only_empty_draft(prepared)
        )
    )


def _verified_zero_approval_review_bundle(request, plan, state, matches, draft, checked) -> bool:
    """Verify every bound R26 branch is a complete, safe, zero-positive rejection."""
    try:
        branches = r26_review.bound_branches(request, plan, state, matches, draft)
        checked = r26_review._strict(checked)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False
    if not branches or checked is None:
        return False
    expected_ids = [branch.branch_id for branch in branches]
    checked_ids = [branch.branch_id for branch in checked.branches]
    if (
        len(expected_ids) != len(set(expected_ids))
        or len(checked_ids) != len(expected_ids)
        or set(checked_ids) != set(expected_ids)
    ):
        return False
    by_id = {branch.branch_id: branch for branch in checked.branches}
    for bound in branches:
        result = by_id[bound.branch_id]
        review = result.review
        indices = [row.claim_index for row in review.reviews]
        if (
            len(indices) != len(bound.rows)
            or len(indices) != len(set(indices))
            or set(indices) != set(range(len(bound.rows)))
            or result.approved_claim_indices
            or any(row.supported and row.applicable and row.safe for row in review.reviews)
            or not review.safety_complete
            or not review.combination_safe
            or any(not row.safe for row in review.reviews)
            or not 0 < len(result.safety_reason.strip()) <= 1000
        ):
            return False
    return True


def _mark_valid_initial_review_rejection_abstention(
    selection,
    request,
    checked,
    plan,
    state,
    matches,
    draft,
    resolution,
    source_filter,
    trace,
    *,
    deferred_requirements=(),
    state_issues=(),
) -> bool:
    """Close only the first R26 review's complete zero-approval rejection."""
    requirement_ids = [sub.id for sub in plan.subquestions]
    issues = getattr(selection, "issues", ())
    accepted = getattr(selection, "accepted", None)
    branch_issues = list(issues[:-1]) if issues else []
    if (
        getattr(selection, "outcome", "") != "rejected"
        or getattr(selection, "report", None) is not None
        or getattr(selection, "branch_id", "")
        or getattr(selection, "draft", None) is None
        or accepted is None
        or getattr(accepted, "claims", None)
        or getattr(accepted, "accepted_indices", None)
        or getattr(accepted, "missing", None) != set(requirement_ids)
        or not branch_issues
        or issues[-1] != "r26_no_certified_branch"
        or any(
            not issue.startswith("r26_") or not issue.endswith(":approved_set")
            for issue in branch_issues
        )
        or trace.review_outcome != "rejected"
        or trace.r27_generation_outcome != "review_required"
        or trace.api_failed
        or trace.errors
        or deferred_requirements
        or state_issues
        or not matches
        or not r27_sources.is_verified_r24_resolution(resolution)
        or not r27_sources.is_verified_source_filter_result(source_filter)
        or list(source_filter.matches) != list(matches)
        or not r15_requirements.validate_relation_graph(plan)
        or not _verified_zero_approval_review_bundle(request, plan, state, matches, draft, checked)
        or getattr(state, "pending_question", "")
        or getattr(state, "unresolved", ())
        or getattr(state, "relevant_evidence_ids", ())
        or list(getattr(state, "active_subquestions", ())) != requirement_ids
    ):
        return False

    trace.r27_generation_outcome = "no_evidence"
    return True


def _initial_review_disposition(
    selection,
    request,
    checked,
    plan,
    state,
    matches,
    draft,
    resolution,
    source_filter,
    trace,
    *,
    deferred_requirements=(),
    state_issues=(),
) -> str:
    """Decide the initial R26 result before creating any retry candidate."""
    if _mark_valid_initial_review_rejection_abstention(
        selection,
        request,
        checked,
        plan,
        state,
        matches,
        draft,
        resolution,
        source_filter,
        trace,
        deferred_requirements=deferred_requirements,
        state_issues=state_issues,
    ):
        return "no_evidence"
    return "retry" if getattr(selection, "report", None) is None else "continue"


def _reconcile_r25_guard_rejected_allocations(
    raw,
    prepared,
    plan,
    state,
    matches,
    request,
    source_filter,
    allocation_issues,
):
    """Rebuild R26's isolated raw after its quarantine wrapper retained the pre-isolation copy."""
    ledger = _r25_guard_rejection_ledger(prepared)
    if (
        ledger is None
        or not isinstance(raw, r26_generation.R23Draft)
        or prepared.effective_raw is not raw
        or not getattr(plan, "question_frame_projection", False)
        or not r15_requirements.validate_relation_graph(plan)
    ):
        return None
    row_issues, guard_audits, quarantine_issues = ledger

    _, raw_issues = _validate_initial_facet_allocations(
        raw,
        None,
        plan,
        matches,
        source_filter,
        raw_only=True,
    )
    if raw_issues:
        return None
    guarded_facets = {
        issue.split(":", 3)[1] for issue in guard_audits if len(issue.split(":", 3)) == 4
    }
    if not allocation_issues or any(
        not issue.startswith("r27_initial_facet_allocation_source_not_in_surviving_claim:")
        and not (
            issue.startswith("r27_initial_facet_gap_reason_missing:")
            and issue.split(":", 1)[1] in guarded_facets
        )
        for issue in allocation_issues
    ):
        return None

    for issue in quarantine_issues:
        parts = issue.split(":", 2)
        if len(parts) != 3:
            return None
        _, requirement_id, alias = parts
        skipped = [
            item
            for decision in raw.decisions
            if decision.requirement_id == requirement_id
            for item in decision.skipped_sources
            if item.evidence_id == alias
        ]
        if (
            len(skipped) != 1
            or skipped[0].reason != r26_generation.UNALLOCATED_PROPOSAL_SKIP_REASON
        ):
            return None

    row_prepared = r26_generation.PreparedDraft(
        draft=prepared.draft,
        origins=prepared.origins,
        issues=row_issues,
        model_count=prepared.model_count,
        reserve_count=prepared.reserve_count,
    )
    isolated = r26_generation._isolate_rejected(
        raw,
        row_prepared,
        plan,
        matches,
        state,
        request,
    )
    if isolated is None:
        return None
    isolated_audits = [
        issue for issue in isolated.issues if issue.startswith("r27_facet_guard_rejected:")
    ]
    if set(isolated_audits) != set(guard_audits):
        return None
    return r26_generation.R27PreparedDraft(
        draft=isolated.draft,
        origins=isolated.origins,
        issues=[*isolated.issues, *quarantine_issues],
        model_count=prepared.model_count,
        reserve_count=prepared.reserve_count,
        effective_raw=isolated.effective_raw,
    )


def _explicit_abstention_coverage(plan, rows):
    """Build public unanswered facets from the server plan, never model gap text."""
    requirement_ids = [sub.id for sub in plan.subquestions]
    by_id = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("requirement_id"), str):
            return None
        sid = row["requirement_id"]
        if sid in by_id:
            return None
        by_id[sid] = row
    if len(by_id) != len(requirement_ids) or set(by_id) != set(requirement_ids):
        return None

    atoms_by_requirement: dict[str, list] = defaultdict(list)
    for atom in plan.atoms:
        if atom.subquestion_id not in by_id:
            return None
        atoms_by_requirement[atom.subquestion_id].append(atom)
    for sid, row in by_id.items():
        atoms = atoms_by_requirement.get(sid, [])
        if not atoms:
            return None
        row["status"] = "unanswered"
        row["evidence_ids"] = []
        row["accepted_claim_indices"] = []
        row["reason_codes"] = list(
            dict.fromkeys(
                [
                    *(
                        row.get("reason_codes", [])
                        if isinstance(row.get("reason_codes"), list)
                        else []
                    ),
                    "r27_generation_explicit_gap",
                ]
            )
        )
        row["r15_atoms"] = [
            {
                "atom_id": atom.id,
                "kind": atom.kind,
                "request_quote": r27_answers._safe(atom.request_quote),
                "status": "unanswered",
                "accepted_claim_indices": [],
                "reason_codes": ["r27_generation_explicit_gap"],
                "important_details": [],
            }
            for atom in atoms
        ]
    return rows


def _empty_abstention_final_use(plan, accepted, rows):
    """Create an empty projection after the dedicated abstention proof passes."""
    facets = [atom for atom in plan.atoms if atom.kind == "facet"]
    return r27_final_use._result(
        accepted,
        rows,
        {atom.id: () for atom in facets},
        {atom.id: () for atom in facets},
        (),
        (),
        (),
    )


def _initial_noop_candidate(raw, plan):
    """R27 최초 초안에서 내용 없는 중복 행만 후보 정규화한다."""
    if (
        not isinstance(plan, question_plan.R27QuestionPlan)
        or type(raw) is not r26_generation.R23Draft
        or not r15_requirements.validate_relation_graph(plan)
    ):
        return raw, ()
    try:
        checked = r26_generation.R23Draft.model_validate(
            raw.model_dump(warnings=False), strict=True
        )
    except (ValueError, TypeError, AttributeError):
        return raw, ()
    known = {sub.id for sub in plan.subquestions}
    # 원래 행 수 제한과 소유자 경계를 정규화로 우회하지 않는다.
    if len(known) != len(plan.subquestions) or len(checked.decisions) > 2 * len(known) + 4:
        return raw, ()
    grouped = defaultdict(list)
    for index, row in enumerate(checked.decisions):
        grouped[row.requirement_id].append((index, row))
    if set(grouped) != known:
        return raw, ()
    removed = []
    for rows in grouped.values():
        if len(rows) == 1:
            continue
        empty = [
            index
            for index, row in rows
            if not row.proposals and not row.skipped_sources and not row.gap_reason.strip()
        ]
        # 공백 행만 여럿이거나 내용이 있는 중복 행은 기존 검사에 맡긴다.
        if len(empty) != len(rows) - 1:
            return raw, ()
        removed.extend(empty)
    if not removed:
        return raw, ()
    excluded = set(removed)
    candidate = checked.model_copy(
        update={
            "decisions": [
                row for index, row in enumerate(checked.decisions) if index not in excluded
            ],
        },
        deep=True,
    )
    return candidate, tuple(sorted(removed))


def _prepare_initial_draft(raw, plan, matches, state, request, source_filter):
    """원본 할당을 먼저 검사하고 정규화 후보에도 모든 기존 검사를 적용한다."""
    _, raw_issues = _validate_initial_facet_allocations(
        raw,
        None,
        plan,
        matches,
        source_filter,
        raw_only=True,
    )
    if raw_issues:
        return (
            raw,
            r26_generation.PreparedDraft(
                None,
                [],
                raw_issues,
                sum(len(d.proposals) for d in raw.decisions),
                0,
            ),
            (),
        )
    candidate, removed = _initial_noop_candidate(raw, plan)
    if removed:
        prepared = r26_generation.prepare_draft(candidate, plan, matches, state, request)
        # 정상적으로 검증되는 행만 복원한다. 출처나 본문 실패의 국소
        # 분리와 중복 행 정규화를 결합하지 않는다.
        if prepared.draft is not None and not prepared.issues:
            _, issues = _validate_initial_facet_allocations(
                candidate,
                prepared,
                plan,
                matches,
                source_filter,
            )
            if not issues and not r25_review.scope_issues(plan, matches, prepared.draft):
                return candidate, prepared, removed
    return (
        raw,
        r26_generation.prepare_draft(
            raw,
            plan,
            matches,
            state,
            request,
            isolate_rejected=True,
        ),
        (),
    )


def _add_repair_allocations(selected_by_facet, raw, context) -> dict[str, tuple[str, ...]]:
    out = {key: list(value) for key, value in selected_by_facet.items()}
    aliases = generation.evidence_aliases(list(context.candidate_matches))
    reverse = {alias: evidence_id for evidence_id, alias in aliases.items()}
    for row in getattr(raw, "facet_allocations", ()) or ():
        for alias in row.evidence_ids:
            evidence_id = reverse.get(alias)
            if evidence_id and evidence_id not in out.setdefault(row.atom_id, []):
                out[row.atom_id].append(evidence_id)
    return {key: tuple(value) for key, value in out.items()}


def _source_audit_trace(trace, resolution, source_filter, metrics) -> None:
    if not r27_sources.is_verified_r24_resolution(resolution):
        raise TypeError("R27 source audit requires an issued, unchanged R24SourceResolution")
    if not r27_sources.is_verified_source_filter_result(source_filter):
        raise TypeError("R27 source audit requires an issued, unchanged SourceFilterResult")
    audit_rows = [
        {
            "evidence_id": row.evidence_id,
            "source_identity": row.source_identity,
            "publisher": row.publisher,
            "hostname": row.hostname,
            "edition_date": row.edition_date,
            "retrieval": row.retrieval,
            "raw_extract": row.raw_extract,
            "result": row.result,
            "reason": row.reason,
        }
        for row in resolution.audit
    ]
    audit_json = json.dumps(audit_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    trace.warnings.append(
        "r27_source_resolver_audit_sha256:" + hashlib.sha256(audit_json.encode("utf-8")).hexdigest()
    )
    trace.warnings.append("r27_source_resolver_audit:" + audit_json)
    decision_rows = [
        {
            "facet_id": row.facet_id,
            "evidence_id": row.evidence_id,
            "eligible": row.eligible,
            "jurisdiction": row.jurisdiction,
            "edition": row.edition,
            "source_class": row.source_class,
            "legal_effect": row.legal_effect,
            "runtime_status": row.runtime_status,
            "support_before": row.support_before,
            "support_after": row.support_after,
            "reason_codes": list(row.reason_codes),
        }
        for row in source_filter.decisions
    ]
    decision_json = json.dumps(
        decision_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    trace.warnings.append("r27_source_filter_decisions:" + decision_json)
    trace.warnings.append(
        "r27_facet_evidence_metrics:"
        + json.dumps(metrics, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


async def _attempt_repair(
    run,
    request,
    plan,
    state,
    r24_matches,
    source_filter,
    draft,
    report,
    accepted,
    coverage_rows,
    selected_by_facet,
):
    """Run one selective repair and one completely fresh full branch review."""
    original = (list(source_filter.matches), draft, report, accepted, coverage_rows, {})
    if draft is None or report is None or report.safety_complete is not True:
        return original
    context = r27_repair.prepare_context(
        request,
        plan,
        state,
        list(r24_matches),
        draft,
        report,
        accepted,
        coverage_rows,
        run.kb,
        source_filter,
        selected_by_facet,
    )
    run.trace.warnings.extend(context.issues)
    if not context.should_call:
        issue_set = set(context.issues)
        if "r27_no_incomplete_facet" in issue_set:
            reason = "r27_repair_skipped_no_incomplete_facet"
        elif issue_set & {
            "r27_no_unused_eligible_evidence_by_facet",
            "r27_no_unused_candidate_after_facet_binding",
        }:
            reason = "r27_repair_skipped_no_unused_eligible_facet_source"
        else:
            reason = "r27_repair_skipped_invalid_context"
        run.trace.warnings.append(reason)
        return original
    if run.model_left < 2 or run.trace.api_failed:
        run.trace.warnings.append("r27_repair_budget_limited")
        return original

    raw = await run.call(r26_generation.R23Draft, r27_repair.repair_messages(context))
    if raw is None:
        run.trace.warnings.append("r27_repair_generation_unavailable")
        return original
    prepared = r27_repair.prepare_repair(raw, context, draft)
    run.trace.validation_issues.extend(prepared.issues)
    if prepared.draft is None:
        run.trace.warnings.append("r27_repair_draft_rejected")
        return original
    try:
        review_request = r27_repair.fresh_review_messages(
            context,
            prepared.draft,
            safety_notices=validation.safety_notices(plan.risk_flags),
        )
    except Exception as exc:  # noqa: BLE001 - malformed review packet must fail closed
        run.trace.validation_issues.append("r27_fresh_review_packet_invalid:" + type(exc).__name__)
        return original
    checked = await run.call(r26_review.R26ReviewBundle, list(review_request.messages))
    selection = r27_repair.select_repaired_branch(
        context,
        prepared.draft,
        review_request,
        checked,
    )
    run.trace.validation_issues.extend(selection.issues)
    if selection.selected is None:
        run.trace.warnings.append("r27_repair_fresh_review_rejected")
        return original

    selected = selection.selected
    new_matches = list(context.matches)
    combined_selected = _add_repair_allocations(selected_by_facet, raw, context)
    raw_rows = r16_workflow._coverage(
        plan,
        new_matches,
        selected.accepted,
        selected.report,
        selected.draft,
    )
    final_use = r27_final_use.build_final_use(
        plan,
        selected.report,
        selected.draft,
        selected.accepted,
        source_filter,
        combined_selected,
        raw_rows,
    )
    run.trace.validation_issues.extend(final_use.issues)
    if final_use.fatal:
        run.trace.warnings.append("r27_repair_final_use_projection_failed")
        return original
    new_accepted = final_use.accepted
    new_rows = final_use.coverage_rows
    old_prefix = [claim.model_dump(mode="json") for claim in accepted.claims]
    if [
        claim.model_dump(mode="json") for claim in new_accepted.claims[: len(old_prefix)]
    ] != old_prefix:
        run.trace.validation_issues.append("r27_repair_final_use_prior_claim_prefix_changed")
        run.trace.warnings.append("r27_repair_final_use_projection_rejected")
        return original
    if len(new_accepted.claims) <= len(accepted.claims):
        run.trace.validation_issues.append("r27_repair_no_new_final_use_claim")
        run.trace.warnings.append("r27_repair_final_use_projection_rejected")
        return original
    improved, issues = r27_repair.coverage_improved(context, new_rows)
    if not r15_cost.repair_progress(
        accepted,
        new_accepted,
        coverage_rows,
        new_rows,
        {target.requirement_id for target in context.active_targets},
    ):
        improved = False
        issues.append("r27_existing_coverage_or_detail_regressed_or_no_new_contribution")
    run.trace.validation_issues.extend(issues)
    if not improved:
        run.trace.warnings.append("r27_repair_coverage_not_improved")
        return original
    run.trace.path = "r27_selective_repair_fresh_full_review"
    run.trace.warnings.append("r27_repair_accepted")
    return (
        new_matches,
        selected.draft,
        selected.report,
        new_accepted,
        new_rows,
        _add_repair_allocations({}, raw, context),
    )


def _proposal_semantics(raw, plan, matches, state, request):
    """Return effective claim content, independent of proposal mode or formatting."""
    if not isinstance(raw, r26_generation.R23Draft):
        return None
    whole = r26_generation.whole_spans(plan, matches)
    by_id = {match.evidence.id: match for match in matches}

    def normalized(value):
        punctuation = ".,!?:;，。！？；：·ㆍ…"
        return "".join(
            character
            for character in value
            if not character.isspace() and character not in punctuation
        )

    rows = []
    for decision in raw.decisions:
        proposals = []
        for proposal in decision.proposals:
            span = whole.get(proposal.evidence_id)
            match = by_id.get(span.evidence_id) if span is not None else None
            pair = (
                r26_generation.r25_generation._prepare_pair(
                    proposal,
                    decision.requirement_id,
                    span,
                    match,
                    plan,
                    by_id,
                    state,
                    request,
                )
                if span is not None and match is not None
                else None
            )
            claim = pair.claim if pair is not None else None
            body = (
                claim.text
                if claim is not None
                else span.text
                if span is not None and proposal.mode == "exact_reviewed"
                else proposal.text.strip()
            )
            proposals.append(
                (
                    proposal.evidence_id,
                    normalized(body),
                    claim.status if claim is not None else "unprepared",
                    normalized(claim.applicability) if claim is not None else "",
                )
            )
        rows.append((decision.requirement_id, tuple(sorted(proposals))))
    return tuple(sorted(rows))


def _allocation_semantics(raw):
    """Return the source-to-facet mapping, excluding explanatory gap wording."""
    if not isinstance(raw, r26_generation.R23Draft):
        return None
    return tuple(
        sorted((row.atom_id, tuple(sorted(row.evidence_ids))) for row in raw.facet_allocations)
    )


def _is_pure_unmapped_allocation_failure(raw, plan, matches, state, request, source_filter):
    """Allow unchanged claims only when R25 passed and allocation alone failed."""
    _, raw_issues = _validate_initial_facet_allocations(
        raw,
        None,
        plan,
        matches,
        source_filter,
        raw_only=True,
    )
    if raw_issues:
        return False
    allocation_issues = r26_generation._facet_allocation_issues(
        raw,
        plan,
        matches,
        state,
        request,
    )
    if not allocation_issues or any(
        not issue.startswith("r26_facet_allocation_proposal_unmapped:")
        for issue in allocation_issues
    ):
        return False
    base = r26_generation.r25_generation.R23Draft(
        decisions=raw.decisions,
        clarification=raw.clarification,
    )
    prepared = r26_generation.r25_generation.prepare_draft(
        base,
        plan,
        matches,
        state,
        request,
    )
    return bool(
        prepared.draft is not None
        and prepared.draft.claims
        and not prepared.issues
        and not r25_review.scope_issues(plan, matches, prepared.draft)
    )


async def _retry_rejected_initial_draft(
    run,
    request,
    plan,
    state,
    matches,
    source_filter,
    initial_raw,
    rejection_codes,
    *,
    allow_explicit_abstention=False,
):
    """Retry one rejected R23 draft with the same eligible pool and a fresh R26 review."""
    if initial_raw is None or run.trace.api_failed:
        return None
    if run.model_left < 2:
        run.trace.warnings.append("r27_rejected_draft_retry_skipped_budget")
        return None
    if (
        not r15_requirements.validate_relation_graph(plan)
        or not r27_sources.is_verified_source_filter_result(source_filter)
        or list(source_filter.matches) != list(matches)
    ):
        run.trace.warnings.append("r27_rejected_draft_retry_skipped_invalid_source_proof")
        return None

    facets = {atom.id: atom for atom in plan.atoms if atom.kind == "facet"}
    filter_facets = {facet.facet_id: facet for facet in source_filter.facets}
    if (
        not facets
        or len(filter_facets) != len(source_filter.facets)
        or set(filter_facets) != set(facets)
        or set(source_filter.eligible_by_facet) != set(facets)
        or any(
            filter_facets[facet_id].subquestion_id != atom.subquestion_id
            or filter_facets[facet_id].text != atom.request_quote
            for facet_id, atom in facets.items()
        )
    ):
        run.trace.warnings.append("r27_rejected_draft_retry_skipped_invalid_facet_binding")
        return None

    by_id = {match.evidence.id: match for match in matches}
    has_eligible_incomplete_facet = False
    for facet_id, facet in filter_facets.items():
        eligible_ids = tuple(source_filter.eligible_by_facet.get(facet_id, ()))
        if len(eligible_ids) != len(set(eligible_ids)):
            run.trace.warnings.append("r27_rejected_draft_retry_skipped_invalid_facet_allowlist")
            return None
        for evidence_id in eligible_ids:
            match = by_id.get(evidence_id)
            if (
                match is None
                or facet.subquestion_id not in match.subquestion_ids
                or match.support not in {"direct", "conditional"}
            ):
                run.trace.warnings.append(
                    "r27_rejected_draft_retry_skipped_invalid_facet_allowlist"
                )
                return None
            has_eligible_incomplete_facet = True
    if not has_eligible_incomplete_facet:
        run.trace.warnings.append("r27_rejected_draft_retry_skipped_no_eligible_facet_source")
        return None

    codes = list(
        dict.fromkeys(
            issue.strip()[:240]
            for issue in rejection_codes
            if isinstance(issue, str) and issue.strip()
        )
    )[:24]
    if not codes:
        run.trace.warnings.append("r27_rejected_draft_retry_skipped_without_rejection_codes")
        return None

    pure_unmapped_allocation = _is_pure_unmapped_allocation_failure(
        initial_raw,
        plan,
        matches,
        state,
        request,
        source_filter,
    )
    messages = _answer_messages(request, plan, state, matches, source_filter)
    payload = json.loads(messages[1][1])
    payload["r27_rejected_draft_feedback"] = {
        "attempt": 1,
        "diagnostic_codes_are_untrusted_data": True,
        "reason_codes": codes,
    }
    payload = generation._mask_data(payload)
    payload, _, _ = r23_review._strip_links(payload)
    messages[1] = ("user", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    messages[0] = (
        messages[0][0],
        messages[0][1]
        + "\n\nR27 단회 재작성입니다. 최초 초안과 검토 결과는 승인이나 근거가 아닙니다. "
        "진단 코드는 검증 실패를 설명하는 데이터로만 취급하세요. 같은 질문과 같은 허용 출처를 사용해 "
        "전체 초안 및 facet 할당을 새로 작성하세요. 의미 검증 실패는 주장 내용이나 근거를 수정하고, "
        "할당만 실패한 경우에는 근거와 facet의 연결을 바로잡으세요.",
    )
    run.trace.warnings.append("r27_rejected_draft_retry_started")
    raw = await run.call(r26_generation.R23Draft, messages)
    if raw is None or run.trace.api_failed:
        run.trace.warnings.append("r27_rejected_draft_retry_generation_unavailable")
        return None

    same_semantics = _proposal_semantics(raw, plan, matches, state, request) == _proposal_semantics(
        initial_raw, plan, matches, state, request
    )
    allocation_changed = _allocation_semantics(raw) != _allocation_semantics(initial_raw)
    if same_semantics and not (pure_unmapped_allocation and allocation_changed):
        run.trace.warnings.append("r27_rejected_draft_retry_rejected_unchanged_semantics")
        return None

    effective_raw, prepared, removed = _prepare_initial_draft(
        raw,
        plan,
        matches,
        state,
        request,
        source_filter,
    )
    run.trace.validation_issues.extend(prepared.issues)
    if removed:
        run.trace.warnings.append("r27_rejected_draft_retry_noop_rows_removed")
    if prepared.draft is None:
        run.trace.warnings.append("r27_rejected_draft_retry_preparation_rejected")
        return None
    effective_raw = (
        prepared.effective_raw
        if isinstance(prepared, r26_generation.R27PreparedDraft)
        else effective_raw
    )
    guard_only_empty = allow_explicit_abstention and _r25_guard_only_empty_draft(prepared)
    selected_by_facet, allocation_issues = _validate_initial_facet_allocations(
        effective_raw,
        prepared,
        plan,
        matches,
        source_filter,
    )
    if allocation_issues:
        reconciled = _reconcile_r25_guard_rejected_allocations(
            effective_raw,
            prepared,
            plan,
            state,
            matches,
            request,
            source_filter,
            allocation_issues,
        )
        if reconciled is None:
            run.trace.validation_issues.extend(allocation_issues)
            run.trace.warnings.append("r27_rejected_draft_retry_allocation_rejected")
            return None
        effective_raw = reconciled.effective_raw
        reprepared = r26_generation.prepare_draft(
            effective_raw,
            plan,
            matches,
            state,
            request,
        )
        if reprepared.draft is None or reprepared.issues:
            run.trace.validation_issues.extend(reprepared.issues)
            run.trace.warnings.append("r27_rejected_draft_retry_guard_reprepare_rejected")
            return None
        selected_by_facet, allocation_issues = _validate_initial_facet_allocations(
            effective_raw,
            reprepared,
            plan,
            matches,
            source_filter,
        )
        if allocation_issues:
            run.trace.validation_issues.extend(allocation_issues)
            run.trace.warnings.append(
                "r27_rejected_draft_retry_guard_reprepare_allocation_rejected"
            )
            return None
        prepared = r26_generation.R27PreparedDraft(
            draft=reprepared.draft,
            origins=reprepared.origins,
            issues=[],
            model_count=reprepared.model_count,
            reserve_count=reprepared.reserve_count,
            effective_raw=effective_raw,
        )
        run.trace.warnings.append("r27_rejected_draft_retry_guard_allocations_reconciled")
    else:
        run.trace.validation_issues.extend(allocation_issues)
    if not r15_cost.has_reviewable_claim(prepared.draft):
        run.trace.warnings.append("r27_rejected_draft_retry_no_reviewable_claim")
        if (
            guard_only_empty
            and not prepared.draft.claims
            and not prepared.origins
            and _mark_valid_generation_abstention(
                effective_raw,
                plan,
                state,
                request,
                matches,
                source_filter,
                run.trace,
            )
        ):
            run.trace.warnings.append("r27_rejected_draft_retry_explicit_abstention")
            return None, None, _empty(plan), {}, True
        return None
    scope_issues = r25_review.scope_issues(plan, matches, prepared.draft)
    run.trace.validation_issues.extend(scope_issues)
    if scope_issues:
        run.trace.warnings.append("r27_rejected_draft_retry_scope_rejected")
        return None
    if not r26_review.prepare_branches(plan, matches, prepared.draft):
        run.trace.warnings.append("r27_rejected_draft_retry_branch_preparation_failed")
        return None

    review_messages = r26_review.verification_messages(
        request,
        plan,
        state,
        matches,
        prepared.draft,
        safety_notices=validation.safety_notices(plan.risk_flags),
    )
    review_packet = json.loads(review_messages[1][1])
    if isinstance(prepared, r26_generation.R27PreparedDraft):
        review_packet["r27_effective_facet_allocations"] = [
            {
                "atom_id": row.atom_id,
                "evidence_ids": row.evidence_ids,
                "gap_recorded": bool(row.gap_reason.strip()),
            }
            for row in effective_raw.facet_allocations
        ]
        review_messages[1] = (
            review_messages[1][0],
            json.dumps(review_packet, ensure_ascii=False),
        )
    review_messages[0] = (
        review_messages[0][0],
        review_messages[0][1] + "\n\n" + generation.prompt("verify_r27"),
    )
    if not review_packet.get("draft_selection_valid"):
        run.trace.warnings.append("r27_rejected_draft_retry_review_packet_invalid")
        return None
    checked = await run.call(r26_review.R26ReviewBundle, review_messages)
    if checked is None or run.trace.api_failed:
        run.trace.warnings.append("r27_rejected_draft_retry_review_unavailable")
        return None
    selection = r26_review.select_branch(
        request,
        plan,
        state,
        matches,
        prepared.draft,
        checked,
    )
    _record_review_outcome(
        run.trace,
        selection.outcome,
        source_proof_valid=r27_sources.is_verified_source_filter_result(source_filter),
    )
    run.trace.validation_issues.extend(selection.issues)
    if (
        selection.report is None
        or selection.report.safety_complete is not True
        or not selection.accepted.claims
    ):
        run.trace.warnings.append("r27_rejected_draft_retry_fresh_review_rejected")
        return None
    run.trace.warnings.append("r27_rejected_draft_retry_accepted")
    return selection.draft, selection.report, selection.accepted, selected_by_facet, False


async def consult_r27(
    request: ConsultInput,
    *,
    kb,
    model,
    search,
    options,
    precomputed_analysis: R14Analysis | None = None,
    precomputed_analysis_ready: bool = False,
    precomputed_model_calls: int = 0,
    precomputed_analysis_failed: bool = False,
) -> ConsultOutput:
    start = time.perf_counter()
    if not valid_context_conditions(request.context_conditions):
        raise ValueError("목공 비요청 조건 범위 불일치")
    trace = Trace(strategy="R27", path="r27_requirements_source_filter")
    bounded = _bounded_options(options)
    run = _Run(bounded, trace, model, search, kb, "hybrid")

    scoped = prepare_request(request)
    base = understanding.deterministic_plan(scoped)
    has_precomputed_analysis = precomputed_analysis_ready or precomputed_analysis is not None
    if has_precomputed_analysis:
        if precomputed_analysis is not None and not isinstance(precomputed_analysis, R14Analysis):
            raise TypeError("R27 precomputed analysis must be R14Analysis")
        if (
            not isinstance(precomputed_model_calls, int)
            or isinstance(precomputed_model_calls, bool)
            or precomputed_model_calls < 0
            or precomputed_model_calls > bounded.max_model_calls
        ):
            raise ValueError("R27 precomputed analysis call count exceeds the model budget")
        if precomputed_analysis_failed and (
            precomputed_model_calls < 1 or precomputed_analysis is not None
        ):
            raise ValueError("R27 failed precomputed analysis metadata is inconsistent")
        trace.model_calls = precomputed_model_calls
        if precomputed_analysis_failed:
            trace.api_failed = True
            trace.errors.append("model:R14Analysis:PreparationFailed")
        analysis = precomputed_analysis
        skip_analysis = not request.context_conditions and r15_cost.simple_analysis_free(
            request,
            scoped,
            base,
        )
        if skip_analysis:
            trace.warnings.append("r27_simple_analysis_skipped")
        elif analysis is None:
            trace.requirement_analysis_fallback = True
            trace.warnings.append("requirement_analysis_unavailable")
    else:
        if precomputed_model_calls or precomputed_analysis_failed:
            raise ValueError(
                "R27 precomputed analysis metadata requires an explicit prepared result"
            )
        analysis, skip_analysis = await _prepare_analysis(run, request, scoped, base)

    frame = question_plan.build_question_frame(request, scoped, base, analysis)
    plan = question_plan.project_r15_plan(frame)
    trace.requirement_analysis_rejected_count = plan.analysis_rejected_count
    if plan.analysis_fallback and not skip_analysis:
        trace.requirement_analysis_fallback = True
        trace.warnings.append("requirement_analysis_fallback")
    state, state_issues = apply_transition(
        request,
        scoped,
        plan,
        question_plan.project_directives(frame),
    )
    trace.validation_issues.extend(state_issues)
    if not plan.subquestions:
        trace.path = "r27_state_only"
        state.pending_question = ""
        state.unresolved = []
        state.relevant_evidence_ids = []
        changed = any(record.turn == state.revision for record in state.request_records)
        answer = "요청 변경 내용을 확인했어요. 이어서 확인할 사항을 말씀해 주세요."
        if not changed or state_issues or trace.api_failed:
            answer = "요청 변경의 적용 범위를 다시 확인해 주세요."
        trace.elapsed_ms = (time.perf_counter() - start) * 1000
        return ConsultOutput(
            answer=answer,
            claims=[],
            clarification="",
            sources=[],
            next_state=state,
            trace=trace,
            notices=[answer],
        )

    retrieved, first_retrieval = await _retrieve_with_first_batch(run, plan)
    trace.validation_issues.extend([])
    resolution = (
        r27_sources.resolve_r24_source_profiles(kb, plan, retrieved)
        if retrieved
        else r27_sources.empty_r24_source_resolution()
    )
    if not r27_sources.is_verified_r24_resolution(resolution):
        trace.validation_issues.append("r27_source_resolution_proof_invalid")
        resolution = r27_sources.empty_r24_source_resolution()
    trace.validation_issues.extend(resolution.issues)
    facets = _facet_requests(request, plan, state, resolution.matches)
    source_filter = r27_sources.filter_r24_resolution_before_draft(
        request.question,
        resolution,
        facets,
        jurisdiction=KR,
        as_of=R27_AS_OF,
    )
    matches = list(source_filter.matches)
    trace.warnings.append(f"r27_r24_retrieved:{len(retrieved)}")
    trace.warnings.append(f"r27_source_resolved:{len(resolution.matches)}")
    trace.warnings.append(f"r27_source_filter_eligible:{len(matches)}")

    draft = None
    report = None
    accepted = _empty(plan)
    selected_by_facet: dict[str, tuple[str, ...]] = {}
    retry_candidate = None
    explicit_abstention = False
    if not matches:
        trace.warnings.append("r27_no_facet_eligible_evidence_skip_generation")
    elif run.model_left < 2:
        trace.warnings.append("r27_generation_review_budget_limited")
    elif not trace.api_failed:
        messages = _answer_messages(request, plan, state, matches, source_filter)
        raw = await run.call(r26_generation.R23Draft, messages)
        if raw is not None:
            explicit_abstention = bool(
                not frame.deferred_requirements
                and not state_issues
                and _mark_valid_generation_abstention(
                    raw,
                    plan,
                    state,
                    request,
                    matches,
                    source_filter,
                    trace,
                )
            )
            if not explicit_abstention:
                initial_raw, prepared, removed = _prepare_initial_draft(
                    raw,
                    plan,
                    matches,
                    state,
                    request,
                    source_filter,
                )
                if removed:
                    # 공급자 원본을 변경하지 않고 내용 없는 행의 위치와 원본
                    # 해시만 기록한다. 사용자 문구나 제안 본문은 로그에 추가하지 않는다.
                    trace.warnings.append(
                        "r27_initial_noop_decisions_removed:"
                        + json.dumps(
                            {
                                "raw_sha256": hashlib.sha256(
                                    raw.model_dump_json().encode("utf-8")
                                ).hexdigest(),
                                "raw_rows": len(raw.decisions),
                                "removed": [
                                    {"index": i, "requirement_id": raw.decisions[i].requirement_id}
                                    for i in removed
                                ],
                                "effective_rows": len(initial_raw.decisions),
                            },
                            separators=(",", ":"),
                        )
                    )
                trace.validation_issues.extend(prepared.issues)
                trace.warnings.extend(
                    [
                        f"r27_proposals:{prepared.model_count}",
                        f"r27_reserve_count:{prepared.reserve_count}",
                        f"r27_facet_allocations:{len(raw.facet_allocations)}",
                    ]
                )
                if prepared.draft is not None:
                    effective_raw = (
                        prepared.effective_raw
                        if isinstance(prepared, r26_generation.R27PreparedDraft)
                        else initial_raw
                    )
                    selected_by_facet, allocation_issues = _validate_initial_facet_allocations(
                        effective_raw,
                        prepared,
                        plan,
                        matches,
                        source_filter,
                    )
                    trace.validation_issues.extend(allocation_issues)
                    if allocation_issues:
                        trace.warnings.append("r27_initial_facet_allocation_rejected")
                        retry_candidate = (effective_raw, allocation_issues)
                    else:
                        draft = prepared.draft
                        if r15_cost.has_reviewable_claim(draft):
                            trace.r27_generation_outcome = "review_required"
                            scope_issues = r25_review.scope_issues(plan, matches, draft)
                            trace.validation_issues.extend(scope_issues)
                            branches = (
                                r26_review.prepare_branches(plan, matches, draft)
                                if not scope_issues
                                else []
                            )
                            if not scope_issues and branches:
                                review_messages = r26_review.verification_messages(
                                    request,
                                    plan,
                                    state,
                                    matches,
                                    draft,
                                    safety_notices=validation.safety_notices(plan.risk_flags),
                                )
                                review_packet = json.loads(review_messages[1][1])
                                if isinstance(prepared, r26_generation.R27PreparedDraft):
                                    # 정규화된 실제 할당만 검토 데이터로 제공한다.
                                    # 할당은 의미 증명이나 승인 여부가 아니다.
                                    review_packet["r27_effective_facet_allocations"] = [
                                        {
                                            "atom_id": row.atom_id,
                                            "evidence_ids": row.evidence_ids,
                                            "gap_recorded": bool(row.gap_reason.strip()),
                                        }
                                        for row in effective_raw.facet_allocations
                                    ]
                                    review_messages[1] = (
                                        review_messages[1][0],
                                        json.dumps(review_packet, ensure_ascii=False),
                                    )
                                review_messages[0] = (
                                    review_messages[0][0],
                                    review_messages[0][1]
                                    + "\n\n"
                                    + generation.prompt("verify_r27"),
                                )
                                if review_packet.get("draft_selection_valid"):
                                    checked = await run.call(
                                        r26_review.R26ReviewBundle, review_messages
                                    )
                                    selection = r26_review.select_branch(
                                        request,
                                        plan,
                                        state,
                                        matches,
                                        draft,
                                        checked,
                                    )
                                    _record_review_outcome(
                                        trace,
                                        selection.outcome,
                                        source_proof_valid=(
                                            r27_sources.is_verified_r24_resolution(resolution)
                                            and r27_sources.is_verified_source_filter_result(
                                                source_filter
                                            )
                                        ),
                                    )
                                    draft, report, accepted = (
                                        selection.draft,
                                        selection.report,
                                        selection.accepted,
                                    )
                                    trace.validation_issues.extend(selection.issues)
                                    trace.warnings.append(
                                        "r27_selected_branch:" + (selection.branch_id or "none")
                                    )
                                    disposition = _initial_review_disposition(
                                        selection,
                                        request,
                                        checked,
                                        plan,
                                        state,
                                        matches,
                                        draft,
                                        resolution,
                                        source_filter,
                                        trace,
                                        deferred_requirements=frame.deferred_requirements,
                                        state_issues=state_issues,
                                    )
                                    if disposition == "no_evidence":
                                        explicit_abstention = True
                                        draft, report, accepted = None, None, _empty(plan)
                                        selected_by_facet = {}
                                        trace.warnings.append(
                                            "r27_review_rejection_explicit_abstention"
                                        )
                                    elif disposition == "retry":
                                        retry_candidate = (
                                            effective_raw,
                                            selection.issues or ["r26_no_certified_branch"],
                                        )
                                else:
                                    trace.warnings.append("r27_initial_branch_packet_invalid")
                                    retry_candidate = (
                                        effective_raw,
                                        ["r26_initial_branch_packet_invalid"],
                                    )
                                    accepted = r21_validation.validate(
                                        draft,
                                        plan,
                                        matches,
                                        state,
                                        request.question,
                                        report=None,
                                        require_review=True,
                                    )
                                    trace.validation_issues.extend(accepted.issues)
                            else:
                                trace.warnings.append("r27_initial_scope_gate_rejected")
                                retry_candidate = (
                                    effective_raw,
                                    scope_issues or ["r26_initial_branch_preparation_failed"],
                                )
                                accepted = r21_validation.validate(
                                    draft,
                                    plan,
                                    matches,
                                    state,
                                    request.question,
                                    report=None,
                                    require_review=True,
                                )
                                trace.validation_issues.extend(accepted.issues)
                        else:
                            trace.warnings.append("r27_no_reviewable_claim")
                            if prepared.issues:
                                retry_candidate = (effective_raw, prepared.issues)
                            accepted = r21_validation.validate(
                                draft,
                                plan,
                                matches,
                                state,
                                request.question,
                                report=None,
                                require_review=True,
                            )
                            trace.validation_issues.extend(accepted.issues)
                elif prepared.issues:
                    retry_candidate = (initial_raw, prepared.issues)

    if (
        retry_candidate is not None
        and report is None
        and not accepted.claims
        and not trace.api_failed
    ):
        initial_raw, rejection_codes = retry_candidate
        retried = await _retry_rejected_initial_draft(
            run,
            request,
            plan,
            state,
            matches,
            source_filter,
            initial_raw,
            rejection_codes,
            allow_explicit_abstention=(
                not frame.deferred_requirements
                and not state_issues
                and not state.pending_question
                and not state.unresolved
                and not state.relevant_evidence_ids
            ),
        )
        if retried is not None:
            draft, report, accepted, selected_by_facet, retry_abstention = retried
            explicit_abstention = retry_abstention

    rows = r16_workflow._coverage(plan, matches, accepted, report, draft)
    if explicit_abstention:
        projected_rows = _explicit_abstention_coverage(plan, rows)
        if projected_rows is None:
            trace.r27_generation_outcome = "invalid"
            trace.validation_issues.append("r27_generation_abstention_coverage_invalid")
            initial_final_use = r27_final_use.build_final_use(
                plan,
                report,
                draft,
                accepted,
                source_filter,
                selected_by_facet,
                rows,
            )
        else:
            rows = projected_rows
            initial_final_use = _empty_abstention_final_use(plan, accepted, rows)
    else:
        initial_final_use = r27_final_use.build_final_use(
            plan,
            report,
            draft,
            accepted,
            source_filter,
            selected_by_facet,
            rows,
        )
    trace.validation_issues.extend(initial_final_use.issues)
    if initial_final_use.fatal:
        trace.warnings.append("r27_initial_final_use_projection_failed")
    elif initial_final_use.issues:
        trace.warnings.append("r27_final_use_invalid_edges_isolated")
    accepted = initial_final_use.accepted
    rows = initial_final_use.coverage_rows
    final_matches = matches
    if initial_final_use.fatal:
        trace.warnings.append("r27_repair_skipped_fatal_initial_final_use")
    elif draft is not None and report is not None and report.safety_complete is True:
        repaired = await _attempt_repair(
            run,
            request,
            plan,
            state,
            resolution.matches,
            source_filter,
            draft,
            report,
            accepted,
            rows,
            selected_by_facet,
        )
        final_matches, draft, report, accepted, rows, repair_selected = repaired
        if repair_selected:
            selected_by_facet = {
                key: tuple(dict.fromkeys((*selected_by_facet.get(key, ()), *values)))
                for key, values in {
                    **selected_by_facet,
                    **repair_selected,
                }.items()
            }
    if accepted.claims and (draft is None or report is None or report.safety_complete is not True):
        trace.validation_issues.append("r27_final_claim_without_full_independent_review")
        trace.warnings.append("r27_final_claims_removed_without_full_independent_review")
        draft, report, accepted = None, None, _empty(plan)
        selected_by_facet = {}
    if (
        explicit_abstention
        and trace.r27_generation_outcome == "no_evidence"
        and not initial_final_use.fatal
    ):
        final_use = initial_final_use
    else:
        final_use = r27_final_use.build_final_use(
            plan,
            report,
            draft,
            accepted,
            source_filter,
            selected_by_facet,
            rows,
        )
    trace.validation_issues.extend(final_use.issues)
    if final_use.fatal:
        trace.warnings.append("r27_final_use_projection_failed_closed")
    accepted = final_use.accepted
    rows = final_use.coverage_rows
    metrics = r27_sources.facet_evidence_metrics(
        source_filter,
        first_retrieval,
        selected_evidence_ids_by_facet=selected_by_facet,
        final_use_evidence_ids_by_facet=final_use.evidence_by_facet,
    )
    metric_payload = {
        facet_id: {
            "retrieval_owner_top5_ids": list(value.retrieval_owner_top5_ids),
            "hit_at_5_ids": list(value.hit_at_5_ids),
            "eligible_hit_at_5_ids": list(value.eligible_hit_at_5_ids),
            "direct_support_ids": list(value.direct_support_ids),
            "selected_ids": list(value.selected_ids),
            "eligible_selected_ids": list(value.eligible_selected_ids),
            "final_use_ids": list(value.final_use_ids),
            "eligible_but_unused_ids": list(value.eligible_but_unused_ids),
            "unselected_eligible_ids": list(value.unselected_eligible_ids),
            "selected_but_unused_ids": list(value.selected_but_unused_ids),
            "final_use_ineligible_ids": list(value.final_use_ineligible_ids),
        }
        for facet_id, value in metrics.items()
    }
    _source_audit_trace(trace, resolution, source_filter, metric_payload)
    trace.validation_issues = list(
        dict.fromkeys(
            issue
            for issue in trace.validation_issues
            if issue != "missing_subquestions" or final_use.fatal or accepted.missing
        )
    )
    trace.warnings = list(dict.fromkeys(trace.warnings))
    output = r16_workflow._finalize(
        run,
        start,
        plan,
        state,
        final_matches,
        draft,
        report,
        accepted,
        rows,
    )
    answer = r27_answers.assemble(
        request,
        plan,
        state,
        accepted,
        output,
        rows,
        source_filter=source_filter,
        final_use=final_use,
    )
    if frame.deferred_requirements:
        # 미실행 요청에는 검토·검색·인용 결과를 제조하지 않는다.
        deferred_rows = [
            {
                "requirement_id": sub.id,
                "text": generation._mask_data(sub.request_quote),
                "subject": sub.subject,
                "intent": sub.intent,
                "status": "unanswered",
                "evidence_ids": [],
                "accepted_claim_indices": [],
                "reason_codes": ["r27_requirement_budget_deferred"],
            }
            for sub in frame.deferred_requirements
        ]
        output.trace.requirement_coverage = [*output.trace.requirement_coverage, *deferred_rows]
        output.trace.warnings.append(f"r27_requirement_budget_deferred:{len(deferred_rows)}")
        output.trace.validation_issues = list(
            dict.fromkeys(
                [
                    *output.trace.validation_issues,
                    "incomplete_requirements",
                ]
            )
        )
        ids = [row["requirement_id"] for row in deferred_rows]
        output.next_state.unresolved = list(dict.fromkeys([*output.next_state.unresolved, *ids]))
        output.next_state.active_subquestions = list(
            dict.fromkeys(
                [
                    *output.next_state.active_subquestions,
                    *ids,
                ]
            )
        )
        quotes = list(dict.fromkeys(row["text"] for row in deferred_rows))
        notice = "이번 상담에서 처리 범위를 초과해 아직 검토하지 못한 요청:\n" + "\n".join(
            f"- {quote}" for quote in quotes
        )
        answer += "\n\n" + notice
        output.notices.append(notice)
        if output.display_order is not None:
            output.display_order.append(("notice", len(output.notices) - 1))
    return output.model_copy(update={"answer": answer})
