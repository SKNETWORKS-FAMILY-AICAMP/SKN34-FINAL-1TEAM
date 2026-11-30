"""R26 source-local navigation, with the exact R25 proposal/guard contract.

Navigation describes literal text locations, not semantic coverage, evidence
eligibility or approval. Only the already masked R25 packet is inspected.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass

from pydantic import ValidationError

from . import (
    generation,
    r15_requirements,
    r17_generation,
    r18_generation,
    r23_review,
    r24_generation,
    r25_generation,
)
from .schemas import StrictModel


# R26 retains the R25 proposal contract but requires a server-checked mapping
# from every literal request facet to the proposal evidence selected for it.
class R26FacetAllocation(StrictModel):
    atom_id: str
    evidence_ids: list[str]
    gap_reason: str


class R23Draft(r25_generation.R23Draft):
    facet_allocations: list[R26FacetAllocation]


R23Proposal = r25_generation.R23Proposal
R23RequirementDecision = r25_generation.R23RequirementDecision
R25Skip = r25_generation.R25Skip
PreparedDraft = r18_generation.PreparedDraft
whole_spans = r25_generation.whole_spans
MAX_PROPOSALS = r25_generation.MAX_PROPOSALS
MAX_PER_REQUIREMENT = r25_generation.MAX_PER_REQUIREMENT
MAX_PER_PAIR = r25_generation.MAX_PER_PAIR
MAX_TEXT = r25_generation.MAX_TEXT
MAX_FACET_GAP_REASON = 500
UNALLOCATED_PROPOSAL_SKIP_REASON = "세부 요청에 배분되지 않아 답변에 사용하지 않았습니다."


@dataclass
class R27PreparedDraft(PreparedDraft):
    effective_raw: R23Draft


# Only local claim-content failures, never identity, source, owner or shape errors.
_LOCAL_GUARD_REJECTIONS = frozenset(
    {
        "invalid_text_length",
        "protected_claim_text",
        "invalid_claim_text",
        "conditional_scope_missing",
        "conditional_scope_not_expressed",
        "condition_proof_unavailable",
        "invalid_applicability",
        "unverified_number_or_unit",
        "unverified_calc_value",
        "unverified_period",
        "unverified_calculation",
        "technical_number_requires_condition",
        "claim_negation_reversal",
        "unsafe_approval",
    }
)
_REJECTED_GAP = "선택한 제안이 사전 검증을 통과하지 못해 해당 요청을 확인하지 못했습니다."

_MAX_SENTENCES = 8
_MAX_MARKS = 8
# General lexical signals. A phrase ending in a Korean subject particle need
# not be an actor; these cues are never assigned a semantic role by the server.
_SUBJECT_PREFIX = re.compile(r"^([^.!?。！？;:\n]{2,80}?)(?:은|는|이|가)(?=\s)")
_ACTOR = re.compile(
    r"[가-힣A-Za-z]{1,20}(?:수급인|업체|업자|시공자|제조자|전문가|관리자|담당자|기관|팀)"
    r"|관리주체|공급자|사용자|소비자|발주자|신청인|관계인"
)
_ACTION = re.compile(
    r"협의|조율|확인|실측|측정|점검|검사|조사|기록|표시|제출|보존|"
    r"시공|설치|가공|교체|보강|선택|검토|구분|비교|판단|철거|수리|"
    r"요청|제공|관리|결정|확정|유지|보수"
)
_CATEGORY = re.compile(r"[가-힣A-Za-z0-9_-]{1,24}(?:방식|공법|제품|자재|부재|기구|설비|형|식|용)")
_COMPARE = re.compile(
    r"비교|차이|반면|반대로|대신|각각|구분|종류|방식|형태|장단점|"
    r"노출|매립|내부|외부|여유|간섭|(?:과|와)\s|[·ㆍ/]"
)
_CONDITION = re.compile(
    r"경우|때|조건|전제|해당|한정|예외|제외|만으로|"
    r"먼저|이전|이후|(?:하기|되기|설치|시공|작업)\s*전(?:에)?|"
    r"않|금지|불가|보장|단정|(?:하|되|있|없|이)면|하려면|라면|다면|"
    r"사례|안내|기준|시방"
)
_HEAD_CONDITION = re.compile(
    r"^[^.!?。！？;:\n,]{2,120}?(?:경우(?:에는|에만|에|만|는)?|"
    r"때(?:에는|에만|에|만|는)?|(?:하|되|있|없|이)면|하려면|라면|다면)"
    r"(?=\s|[,.;!?。]|$)"
)
_DUPLICATE_REASON = re.compile(r"중복|동일한\s*요지|같은\s*내용")


def _safe_literal(text):
    return (
        isinstance(text, str)
        and generation._mask_data(text) == text
        and not r23_review._already_masked(text)
        and not r23_review._LINK_PREFIX.search(text)
        and "[출처 링크 생략]" not in text
    )


def _marks(pattern, text):
    """Exact short lexical substrings only; do not reconstruct phrases."""
    out = []
    for m in pattern.finditer(text):
        literal = m.group().strip()
        if literal and literal not in out and _safe_literal(literal):
            out.append(literal)
        if len(out) >= _MAX_MARKS:
            break
    return out


def _sentence_navigation(body):
    """Literal sentence locations and cues, never alternative proof IDs."""
    if not _safe_literal(body):
        return [], False
    ranges = r17_generation.literal_ranges(body)
    rows = []
    for start, end in ranges[:_MAX_SENTENCES]:
        value = body[start:end]
        actor = _SUBJECT_PREFIX.match(value)
        prefix = actor.group(1) if actor else ""
        condition = _HEAD_CONDITION.match(value)
        conditional_prefix = condition.group() if condition else ""
        rows.append(
            {
                "start": start,
                "end": end,
                "subject_prefix": prefix,
                "condition_prefix": conditional_prefix,
                "actor_word_cues": _marks(_ACTOR, value),
                "action_cues": _marks(_ACTION, value),
                "category_word_cues": _marks(_CATEGORY, value),
                "comparison_cues": _marks(_COMPARE, value),
                "condition_cues": _marks(_CONDITION, value),
                # Presence of a digit, not verified numeric applicability.
                "contains_digit": any(ch.isdigit() for ch in value),
            }
        )
    return rows, len(ranges) > _MAX_SENTENCES


def contribution_navigation(payload):
    """Read only existing allowed owner/alias pairs from the R25 packet.

    A navigation item points back into technical_body. It creates no new
    source, claim, requirement, condition, comparison or relevance decision.
    """
    allowed = {r["requirement_id"]: set(r["allowed_evidence_ids"]) for r in payload["requirements"]}
    permitted = defaultdict(list)
    for row in payload["source_decisions_required"]:
        sid, eid = row["requirement_id"], row["evidence_id"]
        if eid in allowed.get(sid, set()) and sid not in permitted[eid]:
            permitted[eid].append(sid)
    out = []
    for row in payload["evidence"]:
        eid = row["evidence_id"]
        owners = [sid for sid in permitted[eid] if sid in row["subquestion_ids"]]
        if not owners:
            continue
        body = row["technical_body"]
        clauses, limited = _sentence_navigation(body)
        out.append(
            {
                "evidence_id": eid,
                "requirement_ids": owners,
                "whole_span_id": row["whole_span_id"],
                "sentence_navigation": clauses,
                "additional_sentences_not_tagged": limited,
            }
        )
    return out


def facet_source_hints(payload):
    """Map each literal facet to only its owner's already-allowed source IDs.

    Shared terms and dimension overlaps are lexical navigation aids only.
    They never make a source eligible, relevant, supporting, or approved.
    """
    plan = payload.get("plan", {})
    evidence = payload.get("evidence", [])
    allowed = {
        row["requirement_id"]: set(row["allowed_evidence_ids"])
        for row in payload.get("requirements", [])
    }
    out = []
    for atom in plan.get("atoms", []):
        if atom.get("kind") != "facet":
            continue
        sid = atom.get("subquestion_id", "")
        quote = atom.get("request_quote", "")
        terms = r15_requirements._facet_terms(quote)
        dimensions = r24_generation.dimensions(quote)
        candidates = []
        for row in evidence:
            eid = row["evidence_id"]
            if eid not in allowed.get(sid, set()) or sid not in row.get("subquestion_ids", []):
                continue
            body = row["technical_body"]
            shared = sorted(terms & r15_requirements._facet_terms(body))
            overlap = [dim for dim in dimensions if dim in r24_generation.dimensions(body)]
            if shared or overlap:
                candidates.append(
                    {
                        "evidence_id": eid,
                        "shared_terms": shared[:6],
                        "dimension_overlap": overlap,
                    }
                )
        out.append(
            {
                "atom_id": atom["id"],
                "requirement_id": sid,
                "request_quote": quote,
                "facet_dimensions": list(dimensions),
                "candidate_sources": candidates[:12],
            }
        )
    return out


def answer_messages(request, plan, state, matches):
    """Keep every original R25 field and add source- and facet-local cues."""
    previous = r25_generation.answer_messages(request, plan, state, matches)
    payload = json.loads(previous[1][1])
    payload["contribution_navigation"] = contribution_navigation(payload)
    payload["facet_source_hints"] = facet_source_hints(payload)
    # The base payload has already crossed the R25 masking/link boundary.
    # Reapply it so no newly copied string can bypass it.
    payload, _, _ = r23_review._strip_links(payload)
    messages = generation.messages("answer_r26", payload)
    # Compact only JSON syntax after the original masking boundary.
    # The decoded packet, including every source and navigation cue, is unchanged.
    role, body = messages[1]
    messages[1] = (role, json.dumps(json.loads(body), ensure_ascii=False, separators=(",", ":")))
    return messages


def _facet_allocation_issues(raw, plan, matches, state, request):
    atoms = getattr(plan, "atoms", None)
    if atoms is None or (plan.subquestions and not atoms):
        return ["r26_facet_plan_missing"]
    all_atom_ids = [atom.id for atom in atoms]
    if len(all_atom_ids) != len(set(all_atom_ids)):
        # Atom IDs are the server-side identity for requirement ownership.
        # A duplicate across requirements would make one allocation ambiguous.
        return ["r26_facet_plan_duplicate_atom"]
    facets = [atom for atom in atoms if atom.kind == "facet"]
    expected = {atom.id: atom for atom in facets}
    rows = raw.facet_allocations
    ids = [row.atom_id for row in rows]
    issues = []
    if len(ids) != len(set(ids)):
        issues.append("r26_facet_allocation_duplicate")
    if set(ids) != set(expected):
        issues.append("r26_facet_allocation_set_mismatch")

    decisions = defaultdict(list)
    for decision in raw.decisions:
        decisions[decision.requirement_id].append(decision)
    try:
        payload = json.loads(r25_generation.answer_messages(request, plan, state, matches)[1][1])
    except (KeyError, TypeError, ValueError, IndexError):
        return [*issues, "r26_facet_allocation_context_invalid"]
    allowed = {
        row["requirement_id"]: set(row["allowed_evidence_ids"])
        for row in payload.get("requirements", [])
    }

    for row in rows:
        atom = expected.get(row.atom_id)
        if atom is None:
            continue
        sid = atom.subquestion_id
        if len(row.evidence_ids) != len(set(row.evidence_ids)):
            issues.append(f"r26_facet_allocation_duplicate_source:{row.atom_id}")
        if len(row.gap_reason) > MAX_FACET_GAP_REASON:
            issues.append(f"r26_facet_allocation_gap_too_long:{row.atom_id}")
        if not row.evidence_ids and not row.gap_reason.strip():
            issues.append(f"r26_facet_allocation_gap_missing:{row.atom_id}")
        owners = decisions.get(sid, [])
        if len(owners) != 1:
            issues.append(f"r26_facet_allocation_decision_invalid:{row.atom_id}")
            continue
        proposed = {proposal.evidence_id for proposal in owners[0].proposals}
        for eid in row.evidence_ids:
            if eid not in allowed.get(sid, set()):
                issues.append(f"r26_facet_allocation_source_unallowed:{row.atom_id}:{eid}")
            elif eid not in proposed:
                issues.append(f"r26_facet_allocation_source_unproposed:{row.atom_id}:{eid}")

    # Every proposal for a faceted requirement must be assigned to at least one
    # literal facet; otherwise it remains an unallocated requirement-wide claim.
    for sid in sorted({atom.subquestion_id for atom in facets}):
        owners = decisions.get(sid, [])
        if len(owners) != 1:
            continue
        proposed = {proposal.evidence_id for proposal in owners[0].proposals}
        allocated = {
            eid
            for row in rows
            if expected.get(row.atom_id) is not None and expected[row.atom_id].subquestion_id == sid
            for eid in row.evidence_ids
        }
        for eid in sorted(proposed - allocated):
            issues.append(f"r26_facet_allocation_proposal_unmapped:{sid}:{eid}")
    return list(dict.fromkeys(issues))


def _quarantine_unmapped_proposals(raw, plan, matches, state, request, allocation_issues):
    """Move only valid, owner-bound proposals omitted from every facet to R25 skips."""
    prefix = "r26_facet_allocation_proposal_unmapped:"
    if not allocation_issues or any(not issue.startswith(prefix) for issue in allocation_issues):
        return raw, []

    facets = {atom.id: atom for atom in plan.atoms if atom.kind == "facet"}
    facet_owners = {atom.subquestion_id for atom in facets.values()}
    allocated_by_owner = defaultdict(set)
    for row in raw.facet_allocations:
        atom = facets.get(row.atom_id)
        if atom is None:
            return raw, []
        allocated_by_owner[atom.subquestion_id].update(row.evidence_ids)

    try:
        whole, _, pairs = r25_generation._catalog(request, plan, state, matches)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return raw, []
    by_id = {match.evidence.id: match for match in matches}
    decisions = []
    audit = []
    changed = False

    for decision in raw.decisions:
        if decision.requirement_id not in facet_owners:
            decisions.append(decision)
            continue
        proposal_ids = [proposal.evidence_id for proposal in decision.proposals]
        skipped_ids = [item.evidence_id for item in decision.skipped_sources]
        if (
            len(proposal_ids) != len(set(proposal_ids))
            or len(skipped_ids) != len(set(skipped_ids))
            or set(proposal_ids) & set(skipped_ids)
        ):
            return raw, []

        allocated = allocated_by_owner[decision.requirement_id]
        if not allocated and not decision.gap_reason.strip():
            return raw, []
        unmapped = [
            proposal for proposal in decision.proposals if proposal.evidence_id not in allocated
        ]
        if not unmapped:
            decisions.append(decision)
            continue

        quarantined = []
        for proposal in unmapped:
            alias = proposal.evidence_id
            span = whole.get(alias)
            match = by_id.get(span.evidence_id) if span is not None else None
            if (
                span is None
                or span.alias != alias
                or (decision.requirement_id, alias) not in pairs
                or match is None
                or decision.requirement_id not in match.subquestion_ids
                or match.support not in {"direct", "conditional"}
                or alias in skipped_ids
            ):
                return raw, []
            quarantined.append(R25Skip(evidence_id=alias, reason=UNALLOCATED_PROPOSAL_SKIP_REASON))
            audit.append(
                f"r26_facet_allocation_proposal_quarantined:{decision.requirement_id}:{alias}"
            )

        decisions.append(
            decision.model_copy(
                update={
                    "proposals": [
                        proposal
                        for proposal in decision.proposals
                        if proposal.evidence_id in allocated
                    ],
                    "skipped_sources": [*decision.skipped_sources, *quarantined],
                },
                deep=True,
            )
        )
        changed = True

    if not changed:
        return raw, []
    return raw.model_copy(update={"decisions": decisions}, deep=True), audit


def _isolate_rejected(raw, prepared, plan, matches, state, request):
    """정상적으로 허용된 제안의 실제 본문 검증 실패만 분리한다."""
    whole, _, pairs = r25_generation._catalog(request, plan, state, matches)
    by_id = {m.evidence.id: m for m in matches}
    origins = set(prepared.origins)
    if len(origins) != len(prepared.draft.claims):
        return None
    kept_origins, rejected_issues = set(), set()
    rejected_pairs = defaultdict(list)
    decisions = []
    for i, decision in enumerate(raw.decisions):
        sid = decision.requirement_id
        proposals = []
        skipped_sources = list(decision.skipped_sources)
        skipped_ids = {item.evidence_id for item in skipped_sources}
        for j, proposal in enumerate(decision.proposals):
            alias = proposal.evidence_id
            span = whole.get(alias)
            match = by_id.get(span.evidence_id) if span else None
            if match is None or (sid, alias) not in pairs or sid not in match.subquestion_ids:
                return None
            origin = f"r25_row_{i}_{j}"
            kept = origin + ":" + span.id
            if kept in origins:
                kept_origins.add(kept)
                proposals.append(proposal)
                continue
            pair = r25_generation._prepare_pair(
                proposal,
                sid,
                span,
                match,
                plan,
                by_id,
                state,
                request,
            )
            issue = origin + ":" + (pair.issue or "")
            if (
                pair.claim is not None
                or pair.issue not in _LOCAL_GUARD_REJECTIONS
                or issue not in prepared.issues
                or alias in skipped_ids
            ):
                return None
            rejected_issues.add(issue)
            rejected_pairs[sid, alias].append(issue)
            skipped_sources.append(R25Skip(evidence_id=alias, reason=_REJECTED_GAP))
            skipped_ids.add(alias)
        decisions.append(
            decision.model_copy(
                update={
                    "proposals": proposals,
                    "gap_reason": decision.gap_reason or (_REJECTED_GAP if not proposals else ""),
                    "skipped_sources": skipped_sources,
                }
            )
        )
    if kept_origins != origins or rejected_issues != set(prepared.issues):
        return None
    surviving = defaultdict(set)
    for claim in prepared.draft.claims:
        surviving[claim.subquestion_id].update(claim.evidence_ids)
    facets = {a.id: a for a in plan.atoms if a.kind == "facet"}
    rows, audit = [], []
    for row in raw.facet_allocations:
        sid = facets[row.atom_id].subquestion_id
        aliases = []
        for alias in row.evidence_ids:
            if whole[alias].evidence_id in surviving[sid]:
                aliases.append(alias)
            elif (sid, alias) in rejected_pairs:
                audit.extend(
                    f"r27_facet_guard_rejected:{row.atom_id}:{alias}:{issue}"
                    for issue in rejected_pairs[sid, alias]
                )
            else:
                return None
        rows.append(
            row.model_copy(
                update={
                    "evidence_ids": aliases,
                    "gap_reason": row.gap_reason or (_REJECTED_GAP if not aliases else ""),
                }
            )
        )
    effective = raw.model_copy(update={"decisions": decisions, "facet_allocations": rows})
    if not audit or _facet_allocation_issues(effective, plan, matches, state, request):
        return None
    return R27PreparedDraft(
        prepared.draft,
        prepared.origins,
        [*prepared.issues, *audit],
        prepared.model_count,
        prepared.reserve_count,
        effective,
    )


def prepare_draft(raw, plan, matches, state, request, *, isolate_rejected=False):
    """Quarantine unallocated proposals before applying the unchanged R25 guards."""
    if not isinstance(raw, R23Draft):
        return PreparedDraft(None, [], ["r26_invalid_draft"], 0, 0)
    try:
        raw = R23Draft.model_validate(raw.model_dump(warnings=False), strict=True)
    except (ValidationError, ValueError, TypeError, AttributeError):
        return PreparedDraft(None, [], ["r26_invalid_draft"], 0, 0)

    model_count = sum(len(decision.proposals) for decision in raw.decisions)
    effective_raw = raw
    quarantine_issues = []
    allocation_issues = _facet_allocation_issues(raw, plan, matches, state, request)
    if allocation_issues:
        effective_raw, quarantine_issues = _quarantine_unmapped_proposals(
            raw, plan, matches, state, request, allocation_issues
        )
        if effective_raw is raw:
            return PreparedDraft(None, [], allocation_issues, model_count, 0)
        allocation_issues = _facet_allocation_issues(effective_raw, plan, matches, state, request)
        if allocation_issues:
            return PreparedDraft(None, [], allocation_issues, model_count, 0)

    # The R25 parser intentionally does not know the R26-only allocation field.
    # Rebuild its exact base schema, then keep every existing R25 source/scope guard.
    base = r25_generation.R23Draft(
        decisions=effective_raw.decisions,
        clarification=effective_raw.clarification,
    )
    prepared = r25_generation.prepare_draft(base, plan, matches, state, request)
    if prepared.draft is None:
        if not quarantine_issues:
            return prepared
        return PreparedDraft(
            None,
            [],
            [*prepared.issues, *quarantine_issues],
            model_count,
            prepared.reserve_count,
        )

    aliases = generation.evidence_aliases(matches)
    reverse_aliases = {alias: eid for eid, alias in aliases.items()}
    surviving = defaultdict(set)
    for claim in prepared.draft.claims:
        surviving[claim.subquestion_id].update(claim.evidence_ids)
    unrealized = []
    for row in effective_raw.facet_allocations:
        atom = next((item for item in plan.atoms if item.id == row.atom_id), None)
        if atom is None:
            continue
        for alias in row.evidence_ids:
            canonical = reverse_aliases.get(alias)
            if canonical is None or canonical not in surviving[atom.subquestion_id]:
                unrealized.append(f"r26_facet_allocation_source_unrealized:{row.atom_id}:{alias}")
    if unrealized:
        if (
            isolate_rejected
            and getattr(plan, "question_frame_projection", False)
            and r15_requirements.validate_relation_graph(plan)
        ):
            isolated = _isolate_rejected(effective_raw, prepared, plan, matches, state, request)
            if isolated is not None:
                if quarantine_issues:
                    return R27PreparedDraft(
                        isolated.draft,
                        isolated.origins,
                        [*isolated.issues, *quarantine_issues],
                        model_count,
                        isolated.reserve_count,
                        effective_raw,
                    )
                return isolated
        return PreparedDraft(
            None,
            [],
            [*prepared.issues, *unrealized, *quarantine_issues],
            model_count,
            prepared.reserve_count,
        )
    if quarantine_issues:
        return R27PreparedDraft(
            prepared.draft,
            prepared.origins,
            [*prepared.issues, *quarantine_issues],
            model_count,
            prepared.reserve_count,
            effective_raw,
        )
    return prepared


def contribution_audit(raw, plan, matches, state, request):
    """Offline lexical/selection audit; not a verdict or extra gate.

    Reports observed raw choices and exact-literal retention in surviving
    prechecked claims. Missing cue text can be a valid paraphrase. Only the
    independent reviewer decides the meaning, relevance, and safety.
    """
    payload = json.loads(answer_messages(request, plan, state, matches)[1][1])
    navigation = {r["evidence_id"]: r for r in payload["contribution_navigation"]}
    sources = {r["evidence_id"]: r for r in payload["evidence"]}
    prepared = prepare_draft(raw, plan, matches, state, request)
    rows = []
    decisions = defaultdict(list)
    if isinstance(raw, R23Draft):
        for decision in raw.decisions:
            decisions[decision.requirement_id].append(decision)
    aliases = generation.evidence_aliases(matches)
    claims = defaultdict(list)
    if prepared.draft is not None:
        for claim in prepared.draft.claims:
            if len(claim.evidence_ids) == 1:
                alias = aliases.get(claim.evidence_ids[0])
                if alias is not None:
                    claims[claim.subquestion_id, alias].append(claim.text)
    for pair in payload["source_decisions_required"]:
        sid, eid = pair["requirement_id"], pair["evidence_id"]
        if len(decisions[sid]) == 1:
            decision = decisions[sid][0]
            selected = [p.mode for p in decision.proposals if p.evidence_id == eid]
            skipped = [s for s in decision.skipped_sources if s.evidence_id == eid]
        else:
            selected, skipped = [], []
        body = sources[eid]["technical_body"]
        retained = []
        actual = claims[sid, eid]
        for unit in navigation.get(eid, {}).get("sentence_navigation", []):
            text = body[unit["start"] : unit["end"]]
            # Literal absence is only a review aid; a valid paraphrase may
            # express the same fact without retaining the original strings.
            cues = list(
                dict.fromkeys(
                    cue
                    for key in (
                        "actor_word_cues",
                        "action_cues",
                        "category_word_cues",
                        "comparison_cues",
                        "condition_cues",
                    )
                    for cue in unit[key]
                    if len(cue) > 1
                )
            )
            retained.append(
                {
                    "start": unit["start"],
                    "end": unit["end"],
                    "whole_sentence_verbatim_in_prechecked_claim": any(text in c for c in actual),
                    "cue_literals_absent_from_prechecked_claims": [
                        cue for cue in cues if not any(cue in c for c in actual)
                    ],
                }
            )
        rows.append(
            {
                "requirement_id": sid,
                "evidence_id": eid,
                "selected_modes": selected,
                "skip_count": len(skipped),
                "duplicate_skip_reason_cue": any(
                    _DUPLICATE_REASON.search(s.reason) for s in skipped
                ),
                "prechecked_claim_count": len(actual),
                "literal_sentence_retention": retained,
            }
        )
    return {
        "diagnostic_only": True,
        "semantic_approval": False,
        "pair_count": len(rows),
        "prechecked_claim_count": len(prepared.draft.claims) if prepared.draft is not None else 0,
        "facet_allocations": [
            {"atom_id": row.atom_id, "evidence_ids": row.evidence_ids, "gap_reason": row.gap_reason}
            for row in raw.facet_allocations
        ]
        if isinstance(raw, R23Draft)
        else [],
        "source_rows": rows,
    }
