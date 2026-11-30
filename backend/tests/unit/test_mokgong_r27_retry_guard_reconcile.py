from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from app.agent.v3.specialists.mokgong.engine import (
    r15_cost,
    r15_requirements,
    r25_generation,
    r25_review,
    r26_generation,
    r26_review,
    r27_sources,
    r27_workflow,
)
from app.agent.v3.specialists.mokgong.engine.schemas import EvidenceItem, EvidenceMatch, Trace


def _partial_case(monkeypatch):
    plan = SimpleNamespace(
        subquestions=[
            SimpleNamespace(id="q1", intent="meaning", request_quote="door swing clearance")
        ],
        atoms=[
            SimpleNamespace(
                id="q1.a2", kind="facet", subquestion_id="q1", request_quote="door swing clearance"
            ),
            SimpleNamespace(
                id="q1.a3",
                kind="facet",
                subquestion_id="q1",
                request_quote="door installation position",
            ),
        ],
        risk_flags=[],
        question_frame_projection=True,
    )
    matches = [
        EvidenceMatch(
            evidence=EvidenceItem(
                id=f"source-{alias}",
                stable_rid=f"test/source-{alias}",
                source_sha=chr(97 + index) * 64,
                doc_id=f"test-doc-{alias}",
                title=f"reviewed woodworking source {alias}",
                source_type="reviewed_claim",
                authority="reviewed_card:maker_guide",
                applicability="subject: door; purpose: meaning; scope: mokgong_consult",
                review_status="author_checked",
            ),
            subquestion_ids=["q1"],
            score=2.0 - index,
            support="direct",
        )
        for index, alias in enumerate(("E1", "E2", "E3"))
    ]
    aliases = r27_workflow.generation.evidence_aliases(matches)
    rejected_alias = aliases["source-E1"]
    surviving_alias = aliases["source-E3"]
    whole = {
        alias: SimpleNamespace(
            evidence_id=evidence_id,
            alias=alias,
            id=f"span-{alias}",
            text=f"Reviewed source sentence {alias}.",
        )
        for evidence_id, alias in aliases.items()
    }
    claim = SimpleNamespace(
        subquestion_id="q1",
        text="Evidence needed to check door swing clearance.",
        evidence_ids=["source-E3"],
        status="answered",
    )
    pairs = {
        ("q1", rejected_alias): SimpleNamespace(claim=None, issue="conditional_scope_missing"),
        ("q1", surviving_alias): SimpleNamespace(claim=claim, issue=None),
    }
    monkeypatch.setattr(r25_generation, "_catalog", lambda *_args: (whole, [], pairs))
    monkeypatch.setattr(
        r25_generation,
        "_prepare_pair",
        lambda proposal, requirement_id, *_args: pairs[(requirement_id, proposal.evidence_id)],
    )
    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: True)

    resolution = r27_sources._issue_resolution(matches, r27_sources.SOURCE_PROFILES, (), ())
    facets = tuple(
        r27_sources.FacetRequest(
            facet_id=atom.id,
            subquestion_id=atom.subquestion_id,
            text=atom.request_quote,
            candidate_evidence_ids=tuple(match.evidence.id for match in matches),
        )
        for atom in plan.atoms
    )
    decisions = tuple(
        r27_sources.SourceDecision(
            facet_id=facet.facet_id,
            evidence_id=match.evidence.id,
            eligible=True,
            profile_keys=(),
            jurisdiction=r27_sources.KR,
            edition="2026-11-30",
            source_class="reviewed_claim",
            legal_effect="none",
            runtime_status="eligible",
            support_before=match.support,
            support_after=match.support,
            reason_codes=(),
            conditions=(),
            exclusions=(),
            source_urls=(),
        )
        for facet in facets
        for match in matches
    )
    source_filter = r27_sources._issue_source_filter_result(
        matches,
        facets,
        {facet.facet_id: tuple(match.evidence.id for match in matches) for facet in facets},
        decisions,
        {facet.facet_id: () for facet in facets},
        resolution=resolution,
    )
    state = SimpleNamespace(
        pending_question="",
        unresolved=[],
        relevant_evidence_ids=[],
        active_subquestions=["q1"],
    )
    request = SimpleNamespace(question="How should door swing clearance be checked?")
    return plan, matches, state, request, source_filter, claim, rejected_alias, surviving_alias


def _select_review_bundle(monkeypatch, request, plan, state, matches, *, applicable):
    count = len(applicable)
    draft = SimpleNamespace(claims=[object() for _ in range(count)])
    branch_id = f"branch-{count}"
    bound = r26_review.BoundBranch(
        r26_review.Branch("full", draft), branch_id, [{} for _ in range(count)]
    )
    monkeypatch.setattr(r26_review, "_bound_packets", lambda *_args: (None, [bound]))
    monkeypatch.setattr(r26_review, "_request_scope_issue", lambda *_args: None)
    monkeypatch.setattr(r26_review, "_scope_check_issue", lambda *_args: None)
    monkeypatch.setattr(
        r26_review.r17_review,
        "to_guarded_report",
        lambda *_args: SimpleNamespace(requirement_checks=[], atom_checks=[], reviews=[]),
    )
    review = r26_review.r17_review.R17Review(
        reviews=[
            r26_review.r17_review.R17ClaimCheck(
                claim_index=index,
                supported=True,
                applicable=is_applicable,
                safe=True,
                issue="The selected source does not establish the requested detail.",
                source_span_id="",
                condition_span_id="",
            )
            for index, is_applicable in enumerate(applicable)
        ],
        requirement_checks=[],
        atom_checks=[],
        safety_complete=True,
        clarification_necessary=False,
        combination_safe=True,
    )
    checked = r26_review.R26ReviewBundle(
        branches=[
            r26_review.R26BranchReview(
                branch_id=branch_id,
                review=review,
                approved_claim_indices=[],
                scope_checks=[],
                request_scope_checks=[],
                safety_reason="The reviewed claims are safe but do not answer the requested detail.",
            )
        ]
    )
    selection = r26_review.select_branch(request, plan, state, matches, draft, checked)
    return selection, draft, checked


def _partial_retry_raw(rejected_alias, surviving_alias):
    return r26_generation.R23Draft(
        decisions=[
            r26_generation.R23RequirementDecision(
                requirement_id="q1",
                proposals=[
                    r26_generation.R23Proposal(
                        evidence_id=rejected_alias, mode="exact_reviewed", text=""
                    ),
                    r26_generation.R23Proposal(
                        evidence_id=surviving_alias, mode="exact_reviewed", text=""
                    ),
                ],
                skipped_sources=[
                    r26_generation.R25Skip(
                        evidence_id="E2",
                        reason=r26_generation.UNALLOCATED_PROPOSAL_SKIP_REASON,
                    )
                ],
                gap_reason="Further confirmation is needed for the detailed check.",
            )
        ],
        clarification="",
        facet_allocations=[
            r26_generation.R26FacetAllocation(
                atom_id="q1.a2",
                evidence_ids=[rejected_alias, surviving_alias],
                gap_reason="",
            ),
            r26_generation.R26FacetAllocation(
                atom_id="q1.a3", evidence_ids=[], gap_reason="No installation-position evidence."
            ),
        ],
    )


def test_retry_reconciles_only_guard_rejected_allocation_and_reviews_survivor(monkeypatch):
    (
        plan,
        matches,
        state,
        request,
        source_filter,
        claim,
        rejected_alias,
        surviving_alias,
    ) = _partial_case(monkeypatch)
    retry_raw = _partial_retry_raw(rejected_alias, surviving_alias)
    prepared = r26_generation.R27PreparedDraft(
        draft=SimpleNamespace(claims=[claim]),
        origins=[f"r25_row_0_1:span-{surviving_alias}"],
        issues=[
            "r25_row_0_0:conditional_scope_missing",
            f"r27_facet_guard_rejected:q1.a2:{rejected_alias}:r25_row_0_0:conditional_scope_missing",
            "r26_facet_allocation_proposal_quarantined:q1:E2",
        ],
        model_count=2,
        reserve_count=0,
        effective_raw=retry_raw,
    )

    def prepare_survivor(raw, *_args):
        assert [proposal.evidence_id for proposal in raw.decisions[0].proposals] == [
            surviving_alias
        ]
        return r26_generation.PreparedDraft(
            draft=SimpleNamespace(claims=[claim]),
            origins=[f"r25_row_0_0:span-{surviving_alias}"],
            issues=[],
            model_count=1,
            reserve_count=0,
        )

    monkeypatch.setattr(r25_generation, "prepare_draft", prepare_survivor)
    monkeypatch.setattr(
        r25_generation,
        "answer_messages",
        lambda *_args: [
            ("system", "R25 source catalog"),
            (
                "user",
                json.dumps(
                    {
                        "requirements": [
                            {
                                "requirement_id": "q1",
                                "allowed_evidence_ids": [rejected_alias, surviving_alias],
                            }
                        ]
                    }
                ),
            ),
        ],
    )
    monkeypatch.setattr(r27_sources, "is_verified_source_filter_result", lambda _value: True)
    monkeypatch.setattr(r27_workflow, "_is_pure_unmapped_allocation_failure", lambda *_args: False)
    monkeypatch.setattr(
        r27_workflow,
        "_answer_messages",
        lambda *_args: [("system", "R27 retry"), ("user", json.dumps({"requirements": []}))],
    )
    monkeypatch.setattr(
        r27_workflow,
        "_prepare_initial_draft",
        lambda *_args: (retry_raw, prepared, ()),
    )
    monkeypatch.setattr(r15_cost, "has_reviewable_claim", lambda _draft: True)
    monkeypatch.setattr(r25_review, "scope_issues", lambda *_args: [])
    monkeypatch.setattr(r26_review, "prepare_branches", lambda *_args: True)
    monkeypatch.setattr(
        r26_review,
        "verification_messages",
        lambda *_args, **_kwargs: [
            ("system", "R26 review"),
            ("user", json.dumps({"draft_selection_valid": True})),
        ],
    )
    accepted = SimpleNamespace(claims=[claim])
    monkeypatch.setattr(
        r26_review,
        "select_branch",
        lambda *_args: SimpleNamespace(
            outcome="approved",
            issues=[],
            report=SimpleNamespace(safety_complete=True),
            accepted=accepted,
            draft=SimpleNamespace(claims=[claim]),
        ),
    )

    class FakeRun:
        model_left = 3
        trace = Trace(strategy="R27", path="r27_requirements_source_filter")

        def __init__(self):
            self.calls = []

        async def call(self, schema, _messages):
            self.calls.append(schema)
            if schema is r26_generation.R23Draft:
                return retry_raw
            if schema is r26_review.R26ReviewBundle:
                return SimpleNamespace()
            raise AssertionError(f"unexpected model schema: {schema}")

    run = FakeRun()
    result = asyncio.run(
        r27_workflow._retry_rejected_initial_draft(
            run,
            request,
            plan,
            state,
            matches,
            source_filter,
            r26_generation.R23Draft(
                decisions=[
                    r26_generation.R23RequirementDecision(
                        requirement_id="q1", proposals=[], gap_reason="initial evidence unavailable"
                    )
                ],
                clarification="",
                facet_allocations=[
                    r26_generation.R26FacetAllocation(
                        atom_id="q1.a2", evidence_ids=[], gap_reason="initial evidence unavailable"
                    ),
                    r26_generation.R26FacetAllocation(
                        atom_id="q1.a3", evidence_ids=[], gap_reason="initial evidence unavailable"
                    ),
                ],
            ),
            ["r25_row_0_0:conditional_scope_missing"],
            allow_explicit_abstention=True,
        )
    )

    assert result is not None, (run.trace.warnings, run.trace.validation_issues, run.trace.errors)
    assert result[4] is False
    assert result[2].claims == [claim]
    assert result[3] == {"q1.a2": ("source-E3",), "q1.a3": ()}
    assert run.calls == [r26_generation.R23Draft, r26_review.R26ReviewBundle]
    assert "r27_rejected_draft_retry_guard_allocations_reconciled" in run.trace.warnings
    assert "r27_rejected_draft_retry_accepted" in run.trace.warnings
    assert "r27_rejected_draft_retry_explicit_abstention" not in run.trace.warnings


def test_reconciliation_fails_closed_when_source_filter_proof_is_invalid(monkeypatch):
    (
        plan,
        matches,
        state,
        request,
        source_filter,
        claim,
        rejected_alias,
        surviving_alias,
    ) = _partial_case(monkeypatch)
    raw = _partial_retry_raw(rejected_alias, surviving_alias)
    prepared = r26_generation.R27PreparedDraft(
        draft=SimpleNamespace(claims=[claim]),
        origins=[f"r25_row_0_1:span-{surviving_alias}"],
        issues=[
            "r25_row_0_0:conditional_scope_missing",
            f"r27_facet_guard_rejected:q1.a2:{rejected_alias}:r25_row_0_0:conditional_scope_missing",
            "r26_facet_allocation_proposal_quarantined:q1:E2",
        ],
        model_count=2,
        reserve_count=0,
        effective_raw=raw,
    )
    monkeypatch.setattr(r27_sources, "is_verified_source_filter_result", lambda _value: False)

    assert (
        r27_workflow._reconcile_r25_guard_rejected_allocations(
            raw,
            prepared,
            plan,
            state,
            matches,
            request,
            source_filter,
            ["r27_initial_facet_allocation_source_not_in_surviving_claim:q1.a2"],
        )
        is None
    )


def test_r26_three_safe_inapplicable_claims_are_rejected_with_safety_reason(monkeypatch):
    review = r26_review.r17_review.R17Review(
        reviews=[
            r26_review.r17_review.R17ClaimCheck(
                claim_index=index,
                supported=True,
                applicable=False,
                safe=True,
                issue="The source does not answer the requested compatibility check.",
                source_span_id="",
                condition_span_id="",
            )
            for index in range(3)
        ],
        requirement_checks=[],
        atom_checks=[],
        safety_complete=True,
        clarification_necessary=False,
        combination_safe=True,
    )
    branch = SimpleNamespace(
        rows=[{}, {}, {}], draft=SimpleNamespace(claims=[object() for _ in range(3)])
    )
    result = SimpleNamespace(
        review=review,
        approved_claim_indices=[],
        safety_reason="The claims are individually safe but do not answer the requested compatibility question.",
    )
    monkeypatch.setattr(r26_review, "_request_scope_issue", lambda *_args: None)
    monkeypatch.setattr(r26_review, "_scope_check_issue", lambda *_args: None)
    monkeypatch.setattr(
        r26_review.r17_review,
        "to_guarded_report",
        lambda *_args: SimpleNamespace(requirement_checks=[], atom_checks=[], reviews=[]),
    )

    assert r26_review._is_structurally_valid_rejection(SimpleNamespace(), [], branch, result)
    assert not r26_review._is_structurally_valid_rejection(
        SimpleNamespace(),
        [],
        branch,
        SimpleNamespace(review=review, approved_claim_indices=[], safety_reason=""),
    )


def test_first_valid_r26_rejection_closes_before_retry_and_invalid_bundle_cannot_close(monkeypatch):
    plan, matches, state, request, source_filter, *_rest = _partial_case(monkeypatch)
    resolution = r27_sources._ISSUED_FILTER_RESULTS[source_filter][1]
    selection, draft, checked = _select_review_bundle(
        monkeypatch, request, plan, state, matches, applicable=[False, False, False]
    )
    assert selection.outcome == "rejected"
    assert selection.issues == ["r26_full:approved_set", "r26_no_certified_branch"]
    assert selection.accepted.claims == []
    assert selection.accepted.accepted_indices == []
    trace = Trace(strategy="R27", path="r27_requirements_source_filter")
    r27_workflow._record_review_outcome(trace, "rejected", source_proof_valid=True)
    trace.r27_generation_outcome = "review_required"

    disposition = r27_workflow._initial_review_disposition(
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
    )
    assert disposition == "no_evidence"
    assert trace.review_outcome == "rejected"
    assert trace.r27_generation_outcome == "no_evidence"

    # The second QA14 bundle had a positive review row but an empty approved set.
    # R26 therefore classifies it as invalid, not as a structurally valid rejection.
    invalid, invalid_draft, invalid_checked = _select_review_bundle(
        monkeypatch, request, plan, state, matches, applicable=[True]
    )
    assert invalid.outcome == "invalid"
    assert invalid.issues == ["r26_full:approved_set", "r26_no_certified_branch"]
    trace = Trace(strategy="R27", path="r27_requirements_source_filter")
    r27_workflow._record_review_outcome(trace, "invalid", source_proof_valid=True)
    trace.r27_generation_outcome = "review_required"
    disposition = r27_workflow._initial_review_disposition(
        invalid,
        request,
        invalid_checked,
        plan,
        state,
        matches,
        invalid_draft,
        resolution,
        source_filter,
        trace,
    )
    assert disposition == "retry"
    assert trace.review_outcome == "invalid"
    assert trace.r27_generation_outcome == "review_required"


def test_r26_quarantine_only_empty_retry_uses_strict_no_evidence_gate(monkeypatch):
    plan, matches, state, request, source_filter, *_rest = _partial_case(monkeypatch)
    aliases = r27_workflow.generation.evidence_aliases(matches)
    alias_ids = {alias for alias in aliases.values()}
    whole, _, _ = r25_generation._catalog(request, plan, state, matches)
    monkeypatch.setattr(
        r25_generation,
        "_catalog",
        lambda *_args: (
            whole,
            [],
            {
                ("q1", alias): SimpleNamespace(claim=None, issue="conditional_scope_missing")
                for alias in alias_ids
            },
        ),
    )
    monkeypatch.setattr(
        r25_generation,
        "answer_messages",
        lambda *_args: [
            ("system", "R25 source catalog"),
            (
                "user",
                json.dumps(
                    {
                        "requirements": [
                            {"requirement_id": "q1", "allowed_evidence_ids": sorted(alias_ids)}
                        ]
                    }
                ),
            ),
        ],
    )
    monkeypatch.setattr(r25_generation.r17_generation, "resolve_draft", lambda draft, *_args: draft)
    quarantined_alias = aliases["source-E2"]
    raw = r26_generation.R23Draft(
        decisions=[
            r26_generation.R23RequirementDecision(
                requirement_id="q1",
                proposals=[],
                skipped_sources=[
                    r26_generation.R25Skip(
                        evidence_id=aliases["source-E1"], reason="Outside requested scope."
                    ),
                    r26_generation.R25Skip(
                        evidence_id=quarantined_alias,
                        reason=r26_generation.UNALLOCATED_PROPOSAL_SKIP_REASON,
                    ),
                    r26_generation.R25Skip(
                        evidence_id=aliases["source-E3"], reason="Outside requested scope."
                    ),
                ],
                gap_reason="The eligible sources do not establish the requested product specification.",
            )
        ],
        clarification="",
        facet_allocations=[
            r26_generation.R26FacetAllocation(
                atom_id="q1.a2", evidence_ids=[], gap_reason="No matching product specification."
            ),
            r26_generation.R26FacetAllocation(
                atom_id="q1.a3", evidence_ids=[], gap_reason="No matching finish classification."
            ),
        ],
    )
    prepared = r26_generation.R27PreparedDraft(
        draft=SimpleNamespace(claims=[]),
        origins=[],
        issues=[f"r26_facet_allocation_proposal_quarantined:q1:{quarantined_alias}"],
        model_count=1,
        reserve_count=0,
        effective_raw=raw,
    )
    assert r27_workflow._r26_quarantine_only_empty_draft(prepared)
    assert r27_workflow._r25_guard_only_empty_draft(prepared)
    trace = Trace(strategy="R27", path="r27_requirements_source_filter")

    assert r27_workflow._mark_valid_generation_abstention(
        raw, plan, state, request, matches, source_filter, trace
    )
    assert trace.r27_generation_outcome == "no_evidence"

    invalid = r26_generation.R27PreparedDraft(
        draft=prepared.draft,
        origins=prepared.origins,
        issues=[*prepared.issues, "r26_facet_allocation_source_unrealized:q1.a2"],
        model_count=prepared.model_count,
        reserve_count=prepared.reserve_count,
        effective_raw=raw,
    )
    assert not r27_workflow._r26_quarantine_only_empty_draft(invalid)
