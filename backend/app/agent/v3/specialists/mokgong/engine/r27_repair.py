"""R27 selective facet repair with a fresh, complete R26 branch review."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from . import (
    generation,
    r17_generation,
    r23_review,
    r24_retrieval,
    r25_review,
    r26_generation,
    r26_review,
    validation,
)
from .r15_requirements import R15Plan
from .r27_sources import SourceFilterResult, is_verified_source_filter_result
from .schemas import ConsultationState, ConsultInput, EvidenceMatch, GenerationDraft

_STATUS_RANK = {"unanswered": 0, "partial": 1, "complete": 2}
_MAX_TARGETS = 12


@dataclass(frozen=True)
class RepairTarget:
    atom_id: str
    requirement_id: str
    request_quote: str
    status: str


@dataclass(frozen=True)
class RepairContext:
    request: ConsultInput
    plan: R15Plan
    state: ConsultationState
    matches: tuple[EvidenceMatch, ...]
    target_plan: R15Plan | None
    candidate_matches: tuple[EvidenceMatch, ...]
    targets: tuple[RepairTarget, ...]
    active_targets: tuple[RepairTarget, ...]
    unresolved_targets: tuple[RepairTarget, ...]
    allowed_sources_by_atom: dict[str, tuple[str, ...]]
    allowed_sources_by_requirement: dict[str, tuple[str, ...]]
    prior_accepted_claims: tuple[Any, ...]
    prior_accepted_indices: tuple[int, ...]
    prior_draft_sha256: str
    prior_branch_ids: tuple[str, ...]
    state_sha256: str
    request_sha256: str
    coverage_status: dict[str, str]
    requirement_status: dict[str, str]
    messages: tuple[tuple[str, str], ...]
    issues: tuple[str, ...]

    @property
    def should_call(self) -> bool:
        return bool(self.active_targets and self.candidate_matches and self.messages)


@dataclass(frozen=True)
class RepairPrepared:
    draft: Any | None
    new_claim_count: int
    issues: tuple[str, ...]


@dataclass(frozen=True)
class RepairReviewRequest:
    messages: tuple[tuple[str, str], ...]
    branch_ids: tuple[str, ...]


@dataclass(frozen=True)
class RepairSelection:
    selected: Any | None
    issues: tuple[str, ...]


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _safe_quote(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    masked = generation._mask_data(value)
    cleaned, _, _ = r23_review._strip_links(masked)
    return cleaned.strip() if isinstance(cleaned, str) else ""


def _usable(match: EvidenceMatch) -> bool:
    """Reuse the canonical evidence usability gate; never infer from score."""
    return validation._usable_evidence(match.evidence)


def _unused_direct_evidence_ids(
    facet_id,
    requirement_id,
    source_filter: SourceFilterResult,
    eligible_by_id: dict[str, EvidenceMatch],
    used: set[str],
    selected_by_facet: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    """Return only new, unused direct sources owned by one unresolved facet."""
    selected = set(selected_by_facet.get(facet_id, ()))
    decisions_by_id = {
        decision.evidence_id: decision
        for decision in source_filter.decisions
        if decision.facet_id == facet_id
    }
    return tuple(
        evidence_id
        for evidence_id in source_filter.eligible_by_facet.get(facet_id, ())
        if evidence_id in eligible_by_id
        and evidence_id in decisions_by_id
        and decisions_by_id[evidence_id].eligible is True
        and decisions_by_id[evidence_id].support_after == "direct"
        and evidence_id not in used
        and evidence_id not in selected
        and eligible_by_id[evidence_id].support == "direct"
        and _usable(eligible_by_id[evidence_id])
        and requirement_id in eligible_by_id[evidence_id].subquestion_ids
    )


def _coverage_maps(plan: R15Plan, rows: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    by_sid: dict[str, dict] = {}
    duplicates: set[str] = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        sid = row.get("requirement_id")
        if not isinstance(sid, str):
            continue
        if sid in by_sid:
            duplicates.add(sid)
        else:
            by_sid[sid] = row
    requirements: dict[str, str] = {}
    facets: dict[str, str] = {}
    for sub in plan.subquestions:
        row = by_sid.get(sub.id)
        if row is None or sub.id in duplicates:
            continue
        status = row.get("status")
        if status in _STATUS_RANK:
            requirements[sub.id] = status
        details = row.get("r15_atoms")
        if not isinstance(details, list):
            continue
        for atom in (a for a in plan.atoms if a.kind == "facet" and a.subquestion_id == sub.id):
            found = [
                item
                for item in details
                if isinstance(item, dict)
                and item.get("atom_id") == atom.id
                and item.get("kind") == "facet"
                and _safe_quote(item.get("request_quote")) == _safe_quote(atom.request_quote)
            ]
            if len(found) == 1 and found[0].get("status") in _STATUS_RANK:
                facets[atom.id] = found[0]["status"]
    return facets, requirements


def _incomplete_facets(plan: R15Plan, rows: list[dict]) -> tuple[RepairTarget, ...]:
    statuses, _ = _coverage_maps(plan, rows)
    out = []
    for atom in plan.atoms:
        if atom.kind != "facet":
            continue
        status = statuses.get(atom.id)
        if status in {"partial", "unanswered"}:
            out.append(
                RepairTarget(
                    atom_id=atom.id,
                    requirement_id=atom.subquestion_id,
                    request_quote=_safe_quote(atom.request_quote),
                    status=status,
                )
            )
    return tuple(out[:_MAX_TARGETS])


def _state_sha(state: ConsultationState) -> str:
    return _digest(state.model_dump(mode="json"))


def _request_sha(request: ConsultInput) -> str:
    return _digest(request.model_dump(mode="json"))


def _no_call_context(
    request,
    plan,
    state,
    matches,
    targets,
    accepted,
    draft,
    coverage_rows,
    issues,
    *,
    prior_branch_ids=(),
) -> RepairContext:
    facet_status, requirement_status = _coverage_maps(plan, coverage_rows)
    return RepairContext(
        # A no-call context is deliberately evidence-free. In particular, a
        # failed source-policy check must never leave raw retrieval matches in
        # a context that a later caller could accidentally forward to a model.
        request=request,
        plan=plan,
        state=state,
        matches=(),
        target_plan=None,
        candidate_matches=(),
        targets=tuple(targets),
        active_targets=(),
        unresolved_targets=tuple(targets),
        allowed_sources_by_atom={},
        allowed_sources_by_requirement={},
        prior_accepted_claims=tuple(getattr(accepted, "claims", [])),
        prior_accepted_indices=tuple(getattr(accepted, "accepted_indices", [])),
        prior_draft_sha256=getattr(draft, "draft_sha256", ""),
        prior_branch_ids=tuple(prior_branch_ids),
        state_sha256=_state_sha(state),
        request_sha256=_request_sha(request),
        coverage_status=facet_status,
        requirement_status=requirement_status,
        messages=(),
        issues=tuple(dict.fromkeys(issues)),
    )


def _target_plan(plan: R15Plan, targets: list[RepairTarget]) -> R15Plan | None:
    sids = {t.requirement_id for t in targets}
    subquestions = [s for s in plan.subquestions if s.id in sids]
    if len(subquestions) != len(sids):
        return None
    atoms = [
        a
        for a in plan.atoms
        if a.subquestion_id in sids
        and (a.kind == "request" or any(t.atom_id == a.id for t in targets))
    ]
    for sid in sids:
        roots = [a for a in atoms if a.kind == "request" and a.subquestion_id == sid]
        if len(roots) != 1:
            return None
    # A narrowed repair packet must not contain links to removed facets.
    # The original full plan remains the independent-review authority.
    retained = {a.id for a in atoms}
    atoms = [
        a.model_copy(
            update={"related_atom_ids": [ref for ref in a.related_atom_ids if ref in retained]},
            deep=True,
        )
        if getattr(a, "related_atom_ids", ())
        else a
        for a in atoms
    ]
    return plan.model_copy(update={"subquestions": subquestions, "atoms": atoms}, deep=True)


def _target_matches(matches: list[EvidenceMatch], sids: set[str]) -> list[EvidenceMatch]:
    out = []
    for match in matches:
        owners = [sid for sid in match.subquestion_ids if sid in sids]
        if owners:
            out.append(match.model_copy(update={"subquestion_ids": owners}, deep=True))
    return out


def _hint_sources(request, plan, state, matches):
    messages = r26_generation.answer_messages(request, plan, state, matches)
    payload = json.loads(messages[1][1])
    aliases = generation.evidence_aliases(matches)
    reverse = {alias: eid for eid, alias in aliases.items()}
    result: dict[str, tuple[str, ...]] = {}
    for row in payload.get("facet_source_hints", []):
        atom_id = row.get("atom_id")
        ids = []
        for source in row.get("candidate_sources", []):
            eid = reverse.get(source.get("evidence_id"))
            if eid and eid not in ids:
                ids.append(eid)
        result[atom_id] = tuple(ids)
    return result


def prepare_context(
    request: ConsultInput,
    plan: R15Plan,
    state: ConsultationState,
    matches: list[EvidenceMatch],
    draft,
    report,
    accepted,
    coverage_rows: list[dict],
    kb,
    source_filter: SourceFilterResult,
    selected_by_facet: dict[str, tuple[str, ...]],
) -> RepairContext:
    """Prepare one repair request, or return an explicit no-call decision.

    The supplied object is the existing R24 index. Candidate sources are
    rechecked through R24's unchanged source/ownership policy before a prompt
    is built. Previously accepted evidence IDs are excluded globally.
    """
    targets = _incomplete_facets(plan, coverage_rows)
    if not targets:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_no_incomplete_facet"],
        )
    if report is None or getattr(report, "safety_complete", False) is not True:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_initial_review_not_repairable"],
        )
    indices = list(getattr(accepted, "accepted_indices", []))
    claims = list(getattr(accepted, "claims", []))
    if (
        len(indices) != len(claims)
        or len(indices) != len(set(indices))
        or indices != sorted(indices)
        or any(not isinstance(i, int) or i < 0 or i >= len(draft.claims) for i in indices)
    ):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_initial_accepted_set_invalid"],
        )
    for index, claim in zip(indices, claims, strict=True):
        original = draft.claims[index]
        expected = original.model_copy(
            update={
                "text": original.text.strip(),
                "evidence_ids": list(dict.fromkeys(original.evidence_ids)),
                "applicability": original.applicability.strip()
                if original.status == "conditional"
                else "",
            }
        )
        if expected.model_dump(mode="json") != claim.model_dump(mode="json"):
            return _no_call_context(
                request,
                plan,
                state,
                matches,
                targets,
                accepted,
                draft,
                coverage_rows,
                ["r27_initial_claim_binding_invalid"],
            )
    if not isinstance(source_filter, SourceFilterResult):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_source_filter_result_required"],
        )
    if not is_verified_source_filter_result(source_filter):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_source_filter_proof_unverified"],
        )
    original_by_id = {m.evidence.id: m for m in matches}
    filtered_by_id = {m.evidence.id: m for m in source_filter.matches}
    if len(filtered_by_id) != len(source_filter.matches) or any(
        eid not in original_by_id
        or original_by_id[eid].evidence.model_dump(mode="json")
        != match.evidence.model_dump(mode="json")
        or not set(match.subquestion_ids).issubset(set(original_by_id[eid].subquestion_ids))
        for eid, match in filtered_by_id.items()
    ):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_source_filter_evidence_identity_mismatch"],
        )
    facet_ids = [facet.facet_id for facet in source_filter.facets]
    if len(facet_ids) != len(set(facet_ids)) or set(source_filter.eligible_by_facet) != set(
        facet_ids
    ):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_source_filter_facet_binding_invalid"],
        )
    candidate_pairs: set[tuple[str, str]] = set()
    for facet in source_filter.facets:
        if len(facet.candidate_evidence_ids) != len(set(facet.candidate_evidence_ids)):
            return _no_call_context(
                request,
                plan,
                state,
                matches,
                targets,
                accepted,
                draft,
                coverage_rows,
                ["r27_source_filter_duplicate_candidate"],
            )
        if any(eid not in original_by_id for eid in facet.candidate_evidence_ids):
            return _no_call_context(
                request,
                plan,
                state,
                matches,
                targets,
                accepted,
                draft,
                coverage_rows,
                ["r27_source_filter_candidate_not_retrieved"],
            )
        candidate_pairs.update((facet.facet_id, eid) for eid in facet.candidate_evidence_ids)
    decisions_by_pair: dict[tuple[str, str], list] = {}
    for decision in source_filter.decisions:
        decisions_by_pair.setdefault((decision.facet_id, decision.evidence_id), []).append(decision)
    if set(decisions_by_pair) != candidate_pairs or any(
        len(rows) != 1 for rows in decisions_by_pair.values()
    ):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_source_filter_decision_binding_invalid"],
        )
    eligible_union: set[str] = set()
    expected_owners: dict[str, list[str]] = {}
    expected_supports: dict[str, list[str]] = {}
    for facet in source_filter.facets:
        allowed = source_filter.eligible_by_facet.get(facet.facet_id, ())
        if len(allowed) != len(set(allowed)):
            return _no_call_context(
                request,
                plan,
                state,
                matches,
                targets,
                accepted,
                draft,
                coverage_rows,
                ["r27_source_filter_duplicate_facet_allowlist"],
            )
        allowed_set = set(allowed)
        for eid in facet.candidate_evidence_ids:
            decision = decisions_by_pair[(facet.facet_id, eid)][0]
            if (decision.eligible is True) != (eid in allowed_set):
                return _no_call_context(
                    request,
                    plan,
                    state,
                    matches,
                    targets,
                    accepted,
                    draft,
                    coverage_rows,
                    ["r27_source_filter_allowlist_decision_mismatch"],
                )
            if eid in allowed_set:
                eligible_union.add(eid)
                owners = expected_owners.setdefault(eid, [])
                if facet.subquestion_id not in owners:
                    owners.append(facet.subquestion_id)
                expected_supports.setdefault(eid, []).append(decision.support_after)
    if set(filtered_by_id) != eligible_union:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_source_filter_filtered_matches_not_eligible"],
        )
    for eid, match in filtered_by_id.items():
        original = original_by_id[eid]
        supports = expected_supports.get(eid, [])
        expected_support = "conditional" if "conditional" in supports else original.support
        if (
            list(match.subquestion_ids) != expected_owners.get(eid, [])
            or match.support != expected_support
        ):
            return _no_call_context(
                request,
                plan,
                state,
                matches,
                targets,
                accepted,
                draft,
                coverage_rows,
                ["r27_source_filter_owner_or_support_mismatch"],
            )
    try:
        # R27's facet-local jurisdiction/edition/applicability result is the
        # authoritative allowlist. R24 is rechecked on that filtered subset.
        eligible, eligibility_issues = r24_retrieval.eligible_matches(
            kb,
            plan,
            list(source_filter.matches),
        )
    except Exception:  # noqa: BLE001
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_r24_eligibility_check_failed"],
        )
    eligible_ids = [m.evidence.id for m in eligible]
    if len(eligible_ids) != len(set(eligible_ids)):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_duplicate_eligible_source"],
        )
    eligible_by_id = {m.evidence.id: m for m in eligible}
    if any(
        eid not in filtered_by_id
        or match.evidence.model_dump(mode="json")
        != filtered_by_id[eid].evidence.model_dump(mode="json")
        or not set(match.subquestion_ids).issubset(set(filtered_by_id[eid].subquestion_ids))
        for eid, match in eligible_by_id.items()
    ):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_r24_result_not_subset_of_r27_filter"],
        )
    if not r17_generation.resolved_valid(draft, plan, eligible):
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_initial_review_not_repairable"],
        )
    scope_issues = r25_review.scope_issues(plan, eligible, draft)
    if scope_issues:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_initial_scope_gate_failed", *scope_issues],
        )
    used = {eid for claim in claims for eid in claim.evidence_ids}
    facets_by_owner_quote: dict[tuple[str, str], list[Any]] = {}
    for facet in source_filter.facets:
        facets_by_owner_quote.setdefault(
            (facet.subquestion_id, _safe_quote(facet.text)),
            [],
        ).append(facet)
    allowed_by_atom: dict[str, tuple[str, ...]] = {}
    for target in targets:
        facet_rows = facets_by_owner_quote.get(
            (target.requirement_id, _safe_quote(target.request_quote)),
            [],
        )
        if len(facet_rows) != 1:
            allowed_by_atom[target.atom_id] = ()
            continue
        facet_id = facet_rows[0].facet_id
        allowed_by_atom[target.atom_id] = _unused_direct_evidence_ids(
            facet_id,
            target.requirement_id,
            source_filter,
            eligible_by_id,
            used,
            selected_by_facet,
        )
    active = [t for t in targets if allowed_by_atom.get(t.atom_id)]
    unresolved = [t for t in targets if not allowed_by_atom.get(t.atom_id)]
    if not active:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_no_unused_eligible_evidence_by_facet", *eligibility_issues],
        )
    active_plan = _target_plan(plan, active)
    if active_plan is None:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_active_target_plan_invalid"],
        )
    active_sids = {s.id for s in active_plan.subquestions}
    allowed_by_requirement: dict[str, set[str]] = {}
    allowed_union = set()
    for target in active:
        allowed_by_requirement.setdefault(target.requirement_id, set()).update(
            allowed_by_atom[target.atom_id]
        )
        allowed_union.update(allowed_by_atom[target.atom_id])
    candidate_matches = [
        m.model_copy(
            update={
                "subquestion_ids": [sid for sid in m.subquestion_ids if sid in active_sids],
            },
            deep=True,
        )
        for m in eligible
        if m.evidence.id in allowed_union and any(sid in active_sids for sid in m.subquestion_ids)
    ]
    if not candidate_matches:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_no_unused_candidate_after_facet_binding", *eligibility_issues],
        )
    messages = r26_generation.answer_messages(request, active_plan, state, candidate_matches)
    # Replace R26's lexical-only navigation hints with the exact R27
    # facet-local allowlist. The model sees no source outside this set.
    payload = json.loads(messages[1][1])
    aliases = generation.evidence_aliases(candidate_matches)
    source_hints = []
    policy_notes = []
    for target in active:
        allowed = allowed_by_atom[target.atom_id]
        source_hints.append(
            {
                "atom_id": target.atom_id,
                "requirement_id": target.requirement_id,
                "request_quote": target.request_quote,
                "facet_dimensions": [],
                "candidate_sources": [
                    {"evidence_id": aliases[eid], "shared_terms": [], "dimension_overlap": []}
                    for eid in allowed
                    if eid in aliases
                ],
            }
        )
        facet = facets_by_owner_quote[(target.requirement_id, _safe_quote(target.request_quote))][0]
        notes = source_filter.policy_notes_by_facet.get(facet.facet_id, ())
        if notes:
            policy_notes.append({"atom_id": target.atom_id, "notes": list(notes)})
    payload["facet_source_hints"] = source_hints
    payload["r27_source_policy_notes"] = policy_notes
    payload = generation._mask_data(payload)
    payload, _, _ = r23_review._strip_links(payload)
    messages[1] = ("user", json.dumps(payload, ensure_ascii=False))
    messages = [
        (role, content + "\n\n" + generation.prompt("repair_r27") if role == "system" else content)
        for role, content in messages
    ]
    prior_branches = r26_review.bound_branches(request, plan, state, eligible, draft)
    prior_ids = tuple(b.branch_id for b in prior_branches)
    if not prior_ids:
        return _no_call_context(
            request,
            plan,
            state,
            matches,
            targets,
            accepted,
            draft,
            coverage_rows,
            ["r27_prior_branch_identity_missing"],
        )
    facet_status, requirement_status = _coverage_maps(plan, coverage_rows)
    return RepairContext(
        request=request,
        plan=plan,
        state=state,
        matches=tuple(eligible),
        target_plan=active_plan,
        candidate_matches=tuple(candidate_matches),
        targets=tuple(targets),
        active_targets=tuple(active),
        unresolved_targets=tuple(unresolved),
        allowed_sources_by_atom={t.atom_id: allowed_by_atom[t.atom_id] for t in active},
        allowed_sources_by_requirement={
            sid: tuple(sorted(ids)) for sid, ids in allowed_by_requirement.items()
        },
        prior_accepted_claims=tuple(claims),
        prior_accepted_indices=tuple(indices),
        prior_draft_sha256=draft.draft_sha256,
        prior_branch_ids=prior_ids,
        state_sha256=_state_sha(state),
        request_sha256=_request_sha(request),
        coverage_status=facet_status,
        requirement_status=requirement_status,
        messages=tuple(messages),
        issues=tuple(
            dict.fromkeys(
                [
                    *eligibility_issues,
                    *(
                        [
                            "r27_facets_without_unused_source:"
                            + ",".join(t.atom_id for t in unresolved)
                        ]
                        if unresolved
                        else []
                    ),
                ]
            )
        ),
    )


def repair_messages(context: RepairContext) -> list[tuple[str, str]]:
    """Return the sole repair-generation request; no eligible source means no call."""
    return list(context.messages) if context.should_call else []


def _claim_prefix_valid(context: RepairContext, draft) -> bool:
    old = list(context.prior_accepted_claims)
    if len(draft.claims) < len(old):
        return False
    return [c.model_dump(mode="json") for c in draft.claims[: len(old)]] == [
        c.model_dump(mode="json") for c in old
    ]


def prepare_repair(raw, context: RepairContext, original_draft) -> RepairPrepared:
    """Resolve target-only proposals and rebuild a fresh full canonical draft."""
    if not context.should_call or context.target_plan is None:
        return RepairPrepared(
            None,
            0,
            tuple(
                dict.fromkeys(
                    [
                        *context.issues,
                        "r27_repair_call_not_authorized",
                    ]
                )
            ),
        )
    if (
        original_draft.draft_sha256 != context.prior_draft_sha256
        or not r17_generation.resolved_valid(original_draft, context.plan, list(context.matches))
        or _state_sha(context.state) != context.state_sha256
        or _request_sha(context.request) != context.request_sha256
    ):
        return RepairPrepared(None, 0, ("r27_repair_context_changed",))
    if not isinstance(raw, r26_generation.R23Draft):
        return RepairPrepared(None, 0, ("r27_invalid_repair_draft",))
    try:
        raw = r26_generation.R23Draft.model_validate(raw.model_dump(warnings=False), strict=True)
    except Exception:  # noqa: BLE001
        return RepairPrepared(None, 0, ("r27_invalid_repair_draft",))
    # 복구 facet은 실제 신규 답변 기여 또는 미해결 중 하나를 선택한다.
    # 답을 모른다는 설명만으로 근거 할당을 정당화하지 않는다.
    if any(row.evidence_ids and row.gap_reason.strip() for row in raw.facet_allocations):
        return RepairPrepared(None, 0, ("r27_repair_conflicting_contribution_and_gap",))
    prepared = r26_generation.prepare_draft(
        raw,
        context.target_plan,
        list(context.candidate_matches),
        context.state,
        context.request,
    )
    if prepared.draft is None:
        return RepairPrepared(
            None,
            0,
            tuple(
                dict.fromkeys(
                    [
                        "r27_repair_generation_rejected",
                        *prepared.issues,
                    ]
                )
            ),
        )
    from . import repair

    target_spans = r17_generation.source_spans(context.target_plan, list(context.candidate_matches))
    full_spans = r17_generation.source_spans(context.plan, list(context.matches))
    candidate_aliases = generation.evidence_aliases(list(context.candidate_matches))
    allocated: dict[str, set[str]] = {}
    for row in raw.facet_allocations:
        if row.atom_id not in context.allowed_sources_by_atom:
            return RepairPrepared(None, 0, ("r27_repair_unknown_facet_allocation",))
        allowed = set(context.allowed_sources_by_atom[row.atom_id])
        for alias in row.evidence_ids:
            eid = next(
                (actual for actual, known in candidate_aliases.items() if known == alias), None
            )
            if eid is None or eid not in allowed:
                return RepairPrepared(None, 0, ("r27_repair_unowned_source_allocation",))
            allocated.setdefault(row.atom_id, set()).add(eid)
    old_keys = {
        (claim.subquestion_id, repair._text_key(claim)) for claim in context.prior_accepted_claims
    }
    raw_claims = []
    for index, claim in zip(
        context.prior_accepted_indices, context.prior_accepted_claims, strict=True
    ):
        selected_id = original_draft.selected_span_ids[index]
        span = full_spans.get(selected_id)
        if (
            span is None
            or len(claim.evidence_ids) != 1
            or span.evidence_id != claim.evidence_ids[0]
        ):
            return RepairPrepared(None, 0, ("r27_prior_accepted_span_changed",))
        raw_claims.append(claim.model_copy(update={"evidence_ids": [selected_id]}))
    if len(prepared.draft.claims) != len(prepared.draft.selected_span_ids):
        return RepairPrepared(None, 0, ("r27_repair_span_count_mismatch",))
    new_keys = set()
    old_used = {
        eid for old_claim in context.prior_accepted_claims for eid in old_claim.evidence_ids
    }
    for claim, selected_id in zip(
        prepared.draft.claims, prepared.draft.selected_span_ids, strict=True
    ):
        if (
            claim.subquestion_id not in context.allowed_sources_by_requirement
            or len(claim.evidence_ids) != 1
            or claim.evidence_ids[0] in old_used
        ):
            return RepairPrepared(None, 0, ("r27_repair_claim_outside_unused_scope",))
        evidence_id = claim.evidence_ids[0]
        eligible_atoms = [
            atom_id
            for atom_id, sources in context.allowed_sources_by_atom.items()
            if evidence_id in sources
            and any(
                t.atom_id == atom_id and t.requirement_id == claim.subquestion_id
                for t in context.active_targets
            )
            and evidence_id in allocated.get(atom_id, set())
        ]
        if not eligible_atoms:
            return RepairPrepared(None, 0, ("r27_repair_claim_not_allocated_to_target_facet",))
        candidate_span = target_spans.get(selected_id)
        if candidate_span is None or candidate_span.evidence_id != evidence_id:
            return RepairPrepared(None, 0, ("r27_repair_selected_span_invalid",))
        full_span = next(
            (
                span
                for span in full_spans.values()
                if span.evidence_id == candidate_span.evidence_id
                and span.text == candidate_span.text
            ),
            None,
        )
        if full_span is None:
            return RepairPrepared(None, 0, ("r27_repair_span_not_in_full_evidence",))
        key = (claim.subquestion_id, repair._text_key(claim))
        if key in old_keys or key in new_keys:
            return RepairPrepared(None, 0, ("r27_repair_duplicate_claim",))
        new_keys.add(key)
        raw_claims.append(claim.model_copy(update={"evidence_ids": [full_span.id]}))
    if len(raw_claims) <= len(context.prior_accepted_claims):
        return RepairPrepared(None, 0, ("r27_repair_no_new_claims",))
    combined = r17_generation.resolve_draft(
        GenerationDraft(claims=raw_claims, clarification=original_draft.clarification),
        list(context.matches),
        context.plan,
    )
    if (
        combined is None
        or not r17_generation.resolved_valid(combined, context.plan, list(context.matches))
        or combined.draft_sha256 == context.prior_draft_sha256
        or not _claim_prefix_valid(context, combined)
    ):
        return RepairPrepared(None, 0, ("r27_repair_combined_draft_invalid",))
    return RepairPrepared(combined, len(combined.claims) - len(context.prior_accepted_claims), ())


def fresh_review_messages(
    context: RepairContext,
    combined_draft,
    *,
    safety_notices: list[str] | None = None,
) -> RepairReviewRequest:
    """Create a new branch packet and fresh witness set; prior review is never passed."""
    if (
        not context.should_call
        or not r17_generation.resolved_valid(combined_draft, context.plan, list(context.matches))
        or not _claim_prefix_valid(context, combined_draft)
        or combined_draft.draft_sha256 == context.prior_draft_sha256
        or _state_sha(context.state) != context.state_sha256
        or _request_sha(context.request) != context.request_sha256
    ):
        raise ValueError("R27 fresh review context invalid")
    scope_issues = r25_review.scope_issues(context.plan, list(context.matches), combined_draft)
    if scope_issues:
        raise ValueError("R27 source scope gate failed")
    branches = r26_review.bound_branches(
        context.request,
        context.plan,
        context.state,
        list(context.matches),
        combined_draft,
    )
    ids = tuple(b.branch_id for b in branches)
    if not ids or len(ids) != len(set(ids)) or set(ids) & set(context.prior_branch_ids):
        raise ValueError("R27 fresh branch identity missing or reused")
    messages = r26_review.verification_messages(
        context.request,
        context.plan,
        context.state,
        list(context.matches),
        combined_draft,
        safety_notices=safety_notices,
    )
    packet = json.loads(messages[1][1])
    packet_ids = tuple(row.get("branch_id") for row in packet.get("branches", []))
    if not packet.get("draft_selection_valid") or packet_ids != ids:
        raise ValueError("R27 fresh branch packet mismatch")
    prompt = generation.prompt("verify_r27_repair")
    messages[0] = (messages[0][0], messages[0][1] + "\n\n" + prompt)
    return RepairReviewRequest(tuple(messages), ids)


def select_repaired_branch(
    context: RepairContext,
    combined_draft,
    review_request: RepairReviewRequest,
    checked,
) -> RepairSelection:
    """Run R26's full validator and require every prior accepted claim again."""
    if (
        _state_sha(context.state) != context.state_sha256
        or _request_sha(context.request) != context.request_sha256
        or combined_draft.draft_sha256 == context.prior_draft_sha256
        or not _claim_prefix_valid(context, combined_draft)
    ):
        return RepairSelection(None, ("r27_repair_context_changed",))
    if set(review_request.branch_ids) & set(context.prior_branch_ids):
        return RepairSelection(None, ("r27_prior_branch_reuse",))
    selected = r26_review.select_branch(
        context.request,
        context.plan,
        context.state,
        list(context.matches),
        combined_draft,
        checked,
    )
    if not selected.branch_id:
        return RepairSelection(None, ("r27_no_fresh_certified_branch", *selected.issues))
    if (
        selected.branch_id not in review_request.branch_ids
        or selected.branch_id in context.prior_branch_ids
        or selected.branch_name != "full"
        or selected.report is None
        or selected.report.safety_complete is not True
        or selected.draft.draft_sha256 != combined_draft.draft_sha256
    ):
        return RepairSelection(None, ("r27_selected_branch_not_full_or_fresh",))
    old_count = len(context.prior_accepted_claims)
    if selected.accepted.accepted_indices[:old_count] != list(range(old_count)) or [
        c.model_dump(mode="json") for c in selected.accepted.claims[:old_count]
    ] != [c.model_dump(mode="json") for c in context.prior_accepted_claims]:
        return RepairSelection(None, ("r27_prior_accepted_claim_not_reapproved",))
    if len(selected.accepted.claims) <= old_count:
        return RepairSelection(None, ("r27_no_new_accepted_repair_claim",))
    for index, claim in zip(
        selected.accepted.accepted_indices[old_count:],
        selected.accepted.claims[old_count:],
        strict=True,
    ):
        if index < old_count or index >= len(selected.draft.claims):
            return RepairSelection(None, ("r27_new_approved_index_invalid",))
        draft_claim = selected.draft.claims[index]
        if (
            claim.model_dump(mode="json") != draft_claim.model_dump(mode="json")
            or draft_claim.subquestion_id not in context.allowed_sources_by_requirement
            or len(draft_claim.evidence_ids) != 1
            or draft_claim.evidence_ids[0]
            not in context.allowed_sources_by_requirement[draft_claim.subquestion_id]
        ):
            return RepairSelection(None, ("r27_new_approved_claim_outside_repair_scope",))
    return RepairSelection(selected, tuple(selected.issues))


def coverage_improved(
    context: RepairContext, new_coverage_rows: list[dict]
) -> tuple[bool, list[str]]:
    """Require a real newly accepted contribution to an improved target facet."""
    new_facets, new_requirements = _coverage_maps(context.plan, new_coverage_rows)
    issues = []
    for atom_id, old_status in context.coverage_status.items():
        new_status = new_facets.get(atom_id)
        if new_status not in _STATUS_RANK or _STATUS_RANK[new_status] < _STATUS_RANK[old_status]:
            issues.append("r27_coverage_regressed:" + atom_id)
    for sid, old_status in context.requirement_status.items():
        new_status = new_requirements.get(sid)
        if new_status not in _STATUS_RANK or _STATUS_RANK[new_status] < _STATUS_RANK[old_status]:
            issues.append("r27_requirement_coverage_regressed:" + sid)
    old_count = len(context.prior_accepted_claims)
    improved = False
    for target in context.active_targets:
        if _STATUS_RANK.get(new_facets.get(target.atom_id), -1) <= _STATUS_RANK.get(
            context.coverage_status.get(target.atom_id), -1
        ):
            continue
        details = [
            detail
            for row in new_coverage_rows
            if row.get("requirement_id") == target.requirement_id
            for detail in row.get("r15_atoms", [])
            if detail.get("atom_id") == target.atom_id
        ]
        if len(details) == 1 and any(
            type(i) is int and i >= old_count for i in details[0].get("accepted_claim_indices", [])
        ):
            improved = True
    if not improved:
        issues.append("r27_no_target_facet_improved")
    return not issues and improved, issues
