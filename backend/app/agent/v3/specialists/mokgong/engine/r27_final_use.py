"""R27.1: one claim/facet/evidence projection for every final-use decision.

The verifier may attach one claim to more than one facet. A bad attachment to
one facet must not erase an independently valid attachment to another facet.
This module validates each edge independently, then derives the accepted claim
set, effective coverage and final-use evidence from the same projection.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from . import generation, r23_review, r27_sources, validation


@dataclass(frozen=True)
class ClaimFacetEvidenceEdge:
    facet_id: str
    subquestion_id: str
    claim_index: int
    evidence_id: str
    claim_quote: str


@dataclass(frozen=True)
class FinalUseResult:
    _accepted_claims: tuple[Mapping[str, Any], ...]
    _accepted_indices: tuple[int, ...]
    _accepted_missing: frozenset[str]
    _accepted_issues: tuple[str, ...]
    _coverage_snapshot: Any
    _evidence_snapshot: Mapping[str, tuple[str, ...]]
    _claim_indices_snapshot: Mapping[str, tuple[int, ...]]
    valid_edges: tuple[ClaimFacetEvidenceEdge, ...]
    issues: tuple[str, ...]
    fatal_issues: tuple[str, ...]

    @property
    def fatal(self) -> bool:
        return bool(self.fatal_issues)

    @property
    def accepted(self) -> validation.Validated:
        """Return a defensive copy; callers cannot mutate the stored projection."""
        return validation.Validated(
            claims=[
                validation.Claim.model_validate(_thaw(payload), strict=True)
                for payload in self._accepted_claims
            ],
            accepted_indices=list(self._accepted_indices),
            missing=set(self._accepted_missing),
            issues=list(self._accepted_issues),
        )

    @property
    def coverage_rows(self) -> list[dict]:
        """Return a fresh mutable copy of the recursively frozen coverage snapshot."""
        rows = _thaw(self._coverage_snapshot)
        return rows if isinstance(rows, list) else []

    @property
    def evidence_by_facet(self) -> Mapping[str, tuple[str, ...]]:
        return self._evidence_snapshot

    @property
    def claim_indices_by_facet(self) -> Mapping[str, tuple[int, ...]]:
        return self._claim_indices_snapshot


def _freeze(value: Any) -> Any:
    """Recursively freeze JSON-like data so the result has no mutable children."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    return deepcopy(value)


def _thaw(value: Any) -> Any:
    """Materialize a caller-owned copy from the immutable internal snapshot."""
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    if isinstance(value, frozenset):
        return {_thaw(item) for item in value}
    return deepcopy(value)


def _result(
    accepted: validation.Validated,
    coverage_rows: list[dict],
    evidence_by_facet: dict[str, tuple[str, ...]],
    claim_indices_by_facet: dict[str, tuple[int, ...]],
    valid_edges: tuple[ClaimFacetEvidenceEdge, ...],
    issues: tuple[str, ...],
    fatal_issues: tuple[str, ...],
) -> FinalUseResult:
    """Build one recursively immutable snapshot with defensive public views."""
    return FinalUseResult(
        _accepted_claims=tuple(_freeze(claim.model_dump(mode="json")) for claim in accepted.claims),
        _accepted_indices=tuple(accepted.accepted_indices),
        _accepted_missing=frozenset(accepted.missing),
        _accepted_issues=tuple(accepted.issues),
        _coverage_snapshot=_freeze(coverage_rows or []),
        _evidence_snapshot=_freeze(evidence_by_facet),
        _claim_indices_snapshot=_freeze(claim_indices_by_facet),
        valid_edges=tuple(valid_edges),
        issues=tuple(issues),
        fatal_issues=tuple(fatal_issues),
    )


def _safe_quote(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    masked = generation._mask_data(value)
    cleaned, _, _ = r23_review._strip_links(masked)
    return cleaned.strip() if isinstance(cleaned, str) else ""


def _copy_accepted(accepted, claims, indices, missing, issues):
    """Return the engine's canonical validated shape; never mutate caller state."""
    return validation.Validated(
        claims=list(claims),
        accepted_indices=list(indices),
        missing=set(missing),
        issues=list(dict.fromkeys(issues)),
    )


# R15 records the redundant whole-requirement verdict before R27 projects the
# actual requested facets. Only these summary codes may be cleared when that
# projection independently proves completion. Unknown or structural codes
# remain fail-closed.
_SUMMARY_REASONS = {
    "eligible_evidence_unused",
    "requirement_marked_missing",
    "requirement_review_partial",
    "requirement_completion_unconfirmed",
    "r27_final_use_incomplete_facet",
}


def _project_details(detail, edges):
    """Check required detail coverage against the same surviving claim edges."""
    important = detail.get("important_details", [])
    if not isinstance(important, list):
        return False
    complete = True
    for item in important:
        if not isinstance(item, dict):
            complete = False
            continue
        raw_indices = item.get("accepted_claim_indices", [])
        indices = [
            index
            for index in (raw_indices if isinstance(raw_indices, list) else [])
            if type(index) is int
            and any(
                edge.claim_index == index and edge.evidence_id == item.get("evidence_id")
                for edge in edges
            )
        ]
        item["accepted_claim_indices"] = indices
        if not indices:
            item["status"] = "unanswered"
        elif len(indices) != len(raw_indices):
            item["status"] = "partial"
        complete &= item.get("status") == "complete"
    return complete


def _empty_result(plan, accepted, coverage_rows, issue: str) -> FinalUseResult:
    rows = deepcopy(coverage_rows or [])
    facets = [atom for atom in getattr(plan, "atoms", ()) if getattr(atom, "kind", "") == "facet"]
    missing = set(getattr(accepted, "missing", set()) or set())
    by_facet: dict[str, tuple[str, ...]] = {}
    indices_by_facet: dict[str, tuple[int, ...]] = {}
    for atom in facets:
        missing.add(atom.subquestion_id)
        by_facet[atom.id] = ()
        indices_by_facet[atom.id] = ()
    rows_by_sid: dict[str, list[dict]] = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("requirement_id"), str):
            rows_by_sid.setdefault(row["requirement_id"], []).append(row)
    for sid in dict.fromkeys(atom.subquestion_id for atom in facets):
        for row in rows_by_sid.get(sid, []):
            details = row.get("r15_atoms", [])
            for detail in details if isinstance(details, list) else []:
                if isinstance(detail, dict):
                    detail["status"] = "unanswered"
                    detail["accepted_claim_indices"] = []
                    _project_details(detail, ())
                    detail["reason_codes"] = list(
                        dict.fromkeys(
                            [
                                *(
                                    detail.get("reason_codes", [])
                                    if isinstance(detail.get("reason_codes"), list)
                                    else []
                                ),
                                "r27_final_use_fatal_projection",
                            ]
                        )
                    )
            row["status"] = "unanswered"
            row["accepted_claim_indices"] = []
            row["evidence_ids"] = []
            row["reason_codes"] = list(
                dict.fromkeys(
                    [
                        *(
                            row.get("reason_codes", [])
                            if isinstance(row.get("reason_codes"), list)
                            else []
                        ),
                        "r27_final_use_fatal_projection",
                    ]
                )
            )
    projected = _copy_accepted(
        accepted,
        (),
        (),
        missing,
        [*(getattr(accepted, "issues", []) or []), issue],
    )
    return _result(
        projected,
        rows,
        by_facet,
        indices_by_facet,
        (),
        (issue,),
        (issue,),
    )


def build_final_use(
    plan,
    report,
    draft,
    accepted,
    source_filter,
    selected_by_facet: dict[str, tuple[str, ...]],
    coverage_rows: list[dict],
) -> FinalUseResult:
    """Validate every accepted claim→facet→evidence edge independently.

    A facet with no valid edge remains unanswered. A claim survives when it
    has at least one valid edge and its complete evidence set is allocated to
    one or more of those valid edges. Invalid sibling edges are diagnostics,
    not a reason to discard the valid claim or other facets.
    """
    if not r27_sources.is_verified_source_filter_result(source_filter):
        return _empty_result(
            plan, accepted, coverage_rows, "r27_final_use_source_filter_proof_unverified"
        )
    if report is None or draft is None:
        return _empty_result(
            plan, accepted, coverage_rows, "r27_final_use_independent_report_missing"
        )
    if getattr(report, "safety_complete", None) is not True:
        return _empty_result(
            plan, accepted, coverage_rows, "r27_final_use_independent_safety_incomplete"
        )

    plan_atoms = list(getattr(plan, "atoms", ()) or ())
    plan_by_id: dict[str, Any] = {}
    for atom in plan_atoms:
        atom_id = getattr(atom, "id", None)
        if not isinstance(atom_id, str) or not atom_id or atom_id in plan_by_id:
            return _empty_result(
                plan, accepted, coverage_rows, "r27_final_use_plan_atom_identity_invalid"
            )
        plan_by_id[atom_id] = atom
    facet_atoms = [atom for atom in plan_atoms if getattr(atom, "kind", "") == "facet"]
    facets = {atom.id: atom for atom in facet_atoms}
    filter_facet_rows = list(getattr(source_filter, "facets", ()) or ())
    filter_facets = {facet.facet_id: facet for facet in filter_facet_rows}
    eligible = getattr(source_filter, "eligible_by_facet", {})
    if (
        len(filter_facets) != len(filter_facet_rows)
        or set(filter_facets) != set(facets)
        or set(eligible) != set(facets)
        or any(
            filter_facets[facet_id].subquestion_id != atom.subquestion_id
            or _safe_quote(filter_facets[facet_id].text) != _safe_quote(atom.request_quote)
            for facet_id, atom in facets.items()
        )
    ):
        return _empty_result(
            plan, accepted, coverage_rows, "r27_final_use_facet_filter_plan_binding_invalid"
        )

    accepted_indices = list(getattr(accepted, "accepted_indices", ()) or ())
    accepted_claims = list(getattr(accepted, "claims", ()) or ())
    if (
        len(accepted_indices) != len(accepted_claims)
        or len(accepted_indices) != len(set(accepted_indices))
        or accepted_indices != sorted(accepted_indices)
        or any(
            type(index) is not int or index < 0 or index >= len(draft.claims)
            for index in accepted_indices
        )
    ):
        return _empty_result(
            plan, accepted, coverage_rows, "r27_final_use_accepted_claim_binding_invalid"
        )
    accepted_by_index = dict(zip(accepted_indices, accepted_claims, strict=True))
    claim_identity_ok = {
        index: claim.model_dump(mode="json") == draft.claims[index].model_dump(mode="json")
        for index, claim in accepted_by_index.items()
    }

    # Coverage is an independent deterministic projection. It must contain
    # exactly one matching facet detail for every plan facet before a claim
    # can be rendered as final-use evidence.
    rows = deepcopy(coverage_rows or [])
    rows_by_sid: dict[str, list[dict]] = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("requirement_id"), str):
            rows_by_sid.setdefault(row["requirement_id"], []).append(row)
    coverage_by_facet: dict[str, dict] = {}
    facet_issues: dict[str, list[str]] = {facet_id: [] for facet_id in facets}
    for facet_id, atom in facets.items():
        owner_rows = rows_by_sid.get(atom.subquestion_id, [])
        if len(owner_rows) != 1:
            facet_issues[facet_id].append("r27_final_use_coverage_row_missing_or_duplicate")
            continue
        details = owner_rows[0].get("r15_atoms", [])
        matches = (
            [
                detail
                for detail in details
                if isinstance(detail, dict)
                and detail.get("atom_id") == facet_id
                and detail.get("kind") == "facet"
                and _safe_quote(detail.get("request_quote")) == _safe_quote(atom.request_quote)
            ]
            if isinstance(details, list)
            else []
        )
        if len(matches) != 1:
            facet_issues[facet_id].append("r27_final_use_coverage_facet_missing_or_duplicate")
        else:
            coverage_by_facet[facet_id] = matches[0]

    # Allocation defects are isolated to the affected facet.
    issues: list[str] = []
    for unknown_id in sorted(set(selected_by_facet) - set(facets)):
        issues.append(f"r27_final_use_selected_unknown_facet:{unknown_id}")
    selected: dict[str, set[str]] = {}
    for facet_id in facets:
        raw_ids = tuple(selected_by_facet.get(facet_id, ()) or ())
        allowed = set(eligible.get(facet_id, ()))
        if len(raw_ids) != len(set(raw_ids)) or not set(raw_ids).issubset(allowed):
            facet_issues[facet_id].append("r27_final_use_selected_allocation_invalid")
            selected[facet_id] = set()
        else:
            selected[facet_id] = set(raw_ids)

    checks_by_id: dict[str, Any] = {}
    duplicate_facet_checks: set[str] = set()
    seen_nonfacet_checks: set[str] = set()
    nonfacet_checks: dict[str, Any] = {}
    invalid_nonfacet_checks: set[str] = set()
    seen_unknown_checks: set[str] = set()
    for check in getattr(report, "atom_checks", ()) or ():
        atom_id = getattr(check, "atom_id", "")
        if not isinstance(atom_id, str) or not atom_id:
            issues.append("r27_final_use_atom_check_id_invalid")
            continue
        plan_atom = plan_by_id.get(atom_id)
        if plan_atom is None:
            if atom_id in seen_unknown_checks:
                issues.append(f"r27_final_use_duplicate_unknown_atom_check:{atom_id}")
            else:
                seen_unknown_checks.add(atom_id)
                issues.append(f"r27_final_use_unknown_atom_check:{atom_id}")
            continue
        if getattr(plan_atom, "kind", "") != "facet":
            if atom_id in seen_nonfacet_checks:
                issues.append(f"r27_final_use_duplicate_nonfacet_atom_check:{atom_id}")
                invalid_nonfacet_checks.add(atom_id)
            else:
                seen_nonfacet_checks.add(atom_id)
                nonfacet_checks[atom_id] = check
            if getattr(check, "subquestion_id", None) != getattr(plan_atom, "subquestion_id", None):
                issues.append(f"r27_final_use_nonfacet_atom_owner_mismatch:{atom_id}")
                invalid_nonfacet_checks.add(atom_id)
            continue
        if atom_id in checks_by_id:
            duplicate_facet_checks.add(atom_id)
            continue
        checks_by_id[atom_id] = check
    for facet_id in duplicate_facet_checks:
        checks_by_id.pop(facet_id, None)
        facet_issues[facet_id].append("r27_final_use_duplicate_facet_check")

    for facet_id, atom in facets.items():
        check = checks_by_id.get(facet_id)
        if check is None:
            facet_issues[facet_id].append("r27_final_use_facet_check_missing")
            continue
        if getattr(check, "subquestion_id", None) != atom.subquestion_id:
            facet_issues[facet_id].append("r27_final_use_facet_owner_mismatch")
        status = getattr(check, "status", None)
        supports = list(getattr(check, "claim_supports", ()) or ())
        if status not in {"complete", "partial", "unanswered"}:
            facet_issues[facet_id].append("r27_final_use_facet_status_invalid")
        if not str(getattr(check, "reason", "")).strip():
            facet_issues[facet_id].append("r27_final_use_facet_reason_missing")
        if getattr(check, "conditions_preserved", False) is not True:
            facet_issues[facet_id].append("r27_final_use_facet_conditions_not_preserved")
        if status == "unanswered" and supports:
            facet_issues[facet_id].append("r27_final_use_unanswered_has_claim_supports")
        elif status in {"complete", "partial"} and not supports:
            facet_issues[facet_id].append("r27_final_use_answered_without_claim_supports")

    edges: list[ClaimFacetEvidenceEdge] = []
    for facet_id, atom in facets.items():
        check = checks_by_id.get(facet_id)
        if check is None or facet_issues[facet_id] or check.status == "unanswered":
            continue
        detail = coverage_by_facet.get(facet_id)
        if detail is None or detail.get("status") not in {"complete", "partial"}:
            facet_issues[facet_id].append("r27_final_use_coverage_facet_unconfirmed")
            continue
        coverage_indices = {
            index for index in detail.get("accepted_claim_indices", []) if type(index) is int
        }
        seen_supports: set[int] = set()
        for support in getattr(check, "claim_supports", ()) or ():
            index = getattr(support, "claim_index", None)
            quote_value = getattr(support, "claim_quote", "")
            quote = quote_value.strip() if isinstance(quote_value, str) else ""
            if type(index) is not int:
                facet_issues[facet_id].append("r27_final_use_claim_support_index_invalid")
                continue
            if index in seen_supports:
                facet_issues[facet_id].append("r27_final_use_duplicate_claim_support")
                continue
            seen_supports.add(index)
            claim = accepted_by_index.get(index)
            if claim is None or not claim_identity_ok.get(index, False):
                facet_issues[facet_id].append("r27_final_use_claim_identity_invalid")
                continue
            if claim.subquestion_id != atom.subquestion_id:
                facet_issues[facet_id].append(
                    f"r27_final_use_support_wrong_subquestion:{facet_id}:{index}"
                )
                continue
            if not quote or quote not in str(claim.text):
                facet_issues[facet_id].append(
                    f"r27_final_use_support_quote_missing:{facet_id}:{index}"
                )
                continue
            if index not in coverage_indices:
                facet_issues[facet_id].append(
                    f"r27_final_use_support_not_in_coverage:{facet_id}:{index}"
                )
                continue
            if len(claim.evidence_ids) != 1:
                facet_issues[facet_id].append(f"r27_final_use_claim_evidence_not_atomic:{index}")
                continue
            evidence_id = claim.evidence_ids[0]
            if evidence_id not in set(eligible.get(facet_id, ())):
                facet_issues[facet_id].append(
                    f"r27_final_use_claim_has_no_allocated_source:{facet_id}:{index}"
                )
                facet_issues[facet_id].append(
                    f"r27_final_use_claim_source_not_allocated_to_supporting_facet:{index}:{evidence_id}"
                )
                continue
            if evidence_id not in selected[facet_id]:
                facet_issues[facet_id].append(
                    f"r27_final_use_claim_has_no_allocated_source:{facet_id}:{index}"
                )
                facet_issues[facet_id].append(
                    f"r27_final_use_claim_source_not_allocated_to_supporting_facet:{index}:{evidence_id}"
                )
                continue
            edges.append(
                ClaimFacetEvidenceEdge(
                    facet_id=facet_id,
                    subquestion_id=atom.subquestion_id,
                    claim_index=index,
                    evidence_id=evidence_id,
                    claim_quote=quote,
                )
            )

    # A claim may support several facets. Keep it if at least one exact edge
    # survives, and ensure every cited evidence item is used by a valid edge.
    valid_by_claim: dict[int, list[ClaimFacetEvidenceEdge]] = {}
    for edge in edges:
        valid_by_claim.setdefault(edge.claim_index, []).append(edge)
    surviving_indices = []
    surviving_claims = []
    for index, claim in accepted_by_index.items():
        if not claim_identity_ok.get(index, False):
            issues.append(f"r27_final_use_accepted_claim_draft_identity_mismatch:{index}")
            continue
        valid_edges = valid_by_claim.get(index, [])
        if not valid_edges:
            issues.append(f"r27_final_use_accepted_claim_missing_facet_support:{index}")
            continue
        used_sources = {edge.evidence_id for edge in valid_edges}
        if set(claim.evidence_ids) - used_sources:
            issues.append(f"r27_final_use_claim_source_not_allocated_to_supporting_facet:{index}")
            continue
        surviving_indices.append(index)
        surviving_claims.append(claim)

    evidence_by_facet: dict[str, tuple[str, ...]] = {}
    indices_by_facet: dict[str, tuple[int, ...]] = {}
    valid_edges_by_facet: dict[str, list[ClaimFacetEvidenceEdge]] = {}
    for edge in edges:
        if edge.claim_index in surviving_indices:
            valid_edges_by_facet.setdefault(edge.facet_id, []).append(edge)
    for facet_id in facets:
        facet_edges = valid_edges_by_facet.get(facet_id, [])
        evidence_by_facet[facet_id] = tuple(dict.fromkeys(edge.evidence_id for edge in facet_edges))
        indices_by_facet[facet_id] = tuple(dict.fromkeys(edge.claim_index for edge in facet_edges))
        for code in facet_issues[facet_id]:
            if f":{facet_id}:" in code or code.endswith(f":{facet_id}"):
                issues.append(code)
            else:
                issues.append(f"{code}:{facet_id}")

    # Project coverage from the same valid edge set. A bad edge only downgrades
    # its facet; a claim with another valid facet edge remains visible.
    missing = set(getattr(accepted, "missing", set()) or set())
    for facet_id, atom in facets.items():
        row_list = rows_by_sid.get(atom.subquestion_id, [])
        if len(row_list) != 1:
            missing.add(atom.subquestion_id)
            continue
        row = row_list[0]
        details = row.get("r15_atoms", [])
        if not isinstance(details, list):
            missing.add(atom.subquestion_id)
            continue
        for detail in details:
            if (
                not isinstance(detail, dict)
                or detail.get("atom_id") != facet_id
                or detail.get("kind") != "facet"
            ):
                continue
            raw_status = detail.get("status")
            valid_indices = list(indices_by_facet[facet_id])
            detail["accepted_claim_indices"] = valid_indices
            details_complete = _project_details(
                detail,
                valid_edges_by_facet.get(facet_id, ()),
            )
            if not valid_indices:
                detail["status"] = "unanswered"
            elif (
                raw_status == "complete"
                and checks_by_id[facet_id].status == "complete"
                and not facet_issues[facet_id]
                and details_complete
            ):
                detail["status"] = "complete"
            else:
                detail["status"] = "partial"
            if facet_issues[facet_id]:
                detail["reason_codes"] = list(
                    dict.fromkeys(
                        [
                            *(
                                detail.get("reason_codes", [])
                                if isinstance(detail.get("reason_codes"), list)
                                else []
                            ),
                            "r27_final_use_edge_rejected",
                        ]
                    )
                )
    # The owner summary is derived once, from all of its final-use facets.
    # An independent facet marked partial is never promoted by aggregation.
    for sid in dict.fromkeys(atom.subquestion_id for atom in facets.values()):
        owner_rows = rows_by_sid.get(sid, [])
        if len(owner_rows) != 1:
            missing.add(sid)
            continue
        row = owner_rows[0]
        details = row.get("r15_atoms", [])
        if not isinstance(details, list):
            missing.add(sid)
            continue
        owner_facets = [atom for atom in facets.values() if atom.subquestion_id == sid]
        owner_ids = {atom.id for atom in owner_facets}
        owner_edges = [
            edge for atom in owner_facets for edge in valid_edges_by_facet.get(atom.id, ())
        ]
        row_indices = sorted({edge.claim_index for edge in owner_edges})
        all_complete = (
            all(
                coverage_by_facet.get(atom.id, {}).get("status") == "complete"
                for atom in owner_facets
            )
            and {
                detail.get("atom_id")
                for detail in details
                if isinstance(detail, dict) and detail.get("kind") == "facet"
            }
            == owner_ids
        )
        # The root may have an independent condition or detail guard. Preserve
        # it even when all child facet claims are accepted.
        roots = [
            atom for atom in plan_atoms if atom.kind == "request" and atom.subquestion_id == sid
        ]
        root_details = [
            detail
            for detail in details
            if isinstance(detail, dict) and detail.get("kind") == "request"
        ]
        root_complete = not roots and not root_details
        if len(roots) == len(root_details) == 1:
            root, root_detail = roots[0], root_details[0]
            root_check = nonfacet_checks.get(root.id)
            root_supports = getattr(root_check, "claim_supports", ()) or ()
            root_indices = {getattr(support, "claim_index", None) for support in root_supports}
            root_complete = (
                root_detail.get("atom_id") == root.id
                and _safe_quote(root_detail.get("request_quote")) == _safe_quote(root.request_quote)
                and root.id not in invalid_nonfacet_checks
                and root_check is not None
                and getattr(root_check, "conditions_preserved", False) is True
                and getattr(root_check, "status", None) == "complete"
                and bool(str(getattr(root_check, "reason", "")).strip())
                and root_detail.get("status") == "complete"
                and bool(root_indices)
                and all(type(index) is int for index in root_indices)
                and root_indices <= set(row_indices)
                and root_indices
                <= set(root_detail.get("accepted_claim_indices", []))
                <= set(row_indices)
                and all(
                    isinstance(getattr(support, "claim_quote", None), str)
                    and support.claim_quote
                    and support.claim_quote in accepted_by_index[support.claim_index].text
                    for support in root_supports
                )
                and not root_detail.get("reason_codes", [])
            )
            root_complete = _project_details(root_detail, owner_edges) and root_complete
        row_reasons = list(row.get("reason_codes", []))
        complete = (
            bool(row_indices)
            and all_complete
            and root_complete
            and not (set(row_reasons) - _SUMMARY_REASONS)
        )
        row["accepted_claim_indices"] = row_indices
        row["evidence_ids"] = list(
            dict.fromkeys(
                eid for index in row_indices for eid in accepted_by_index[index].evidence_ids
            )
        )
        if complete:
            row["status"] = "complete"
            missing.discard(sid)
            row["reason_codes"] = [
                reason for reason in row_reasons if reason == "eligible_evidence_unused"
            ]
        elif row_indices:
            row["status"] = "partial"
        else:
            row["status"] = "unanswered"
        for root_detail in root_details:
            root_detail["status"] = row["status"]
            if complete:
                root_detail["accepted_claim_indices"] = row_indices
                root_detail["reason_codes"] = []
            else:
                root_detail["accepted_claim_indices"] = [
                    index
                    for index in root_detail.get("accepted_claim_indices", [])
                    if index in row_indices
                ]
        if not complete:
            missing.add(sid)
            row["reason_codes"] = list(
                dict.fromkeys(
                    [
                        *row_reasons,
                        "r27_final_use_incomplete_facet"
                        if not all_complete
                        else "r27_final_use_root_unconfirmed",
                    ]
                )
            )

    all_issues = list(dict.fromkeys(issues))
    projected = _copy_accepted(
        accepted,
        surviving_claims,
        surviving_indices,
        missing,
        [
            *(
                issue
                for issue in (getattr(accepted, "issues", []) or [])
                if issue != "missing_subquestions" or missing
            ),
            *all_issues,
        ],
    )
    return _result(
        projected,
        rows,
        evidence_by_facet,
        indices_by_facet,
        tuple(edge for edge in edges if edge.claim_index in surviving_indices),
        tuple(all_issues),
        (),
    )
