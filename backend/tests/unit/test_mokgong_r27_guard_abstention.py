from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from app.agent.v3.specialists.mokgong.engine import (
    r15_cost,
    r15_requirements,
    r25_generation,
    r26_generation,
    r27_sources,
    r27_workflow,
)
from app.agent.v3.specialists.mokgong.engine.schemas import EvidenceItem, EvidenceMatch, Trace


def _issued_source_filter(matches, *, facet_ids=("q1.a2", "q1.a3")):
    resolution = r27_sources._issue_resolution(matches, r27_sources.SOURCE_PROFILES, (), ())
    facets = tuple(
        r27_sources.FacetRequest(
            facet_id=facet_id,
            subquestion_id="q1",
            text="문짝" if facet_id == "q1.a2" else "문틀",
            candidate_evidence_ids=("source-E1",),
        )
        for facet_id in facet_ids
    )
    decisions = tuple(
        r27_sources.SourceDecision(
            facet_id=facet.facet_id,
            evidence_id="source-E1",
            eligible=True,
            profile_keys=(),
            jurisdiction=r27_sources.KR,
            edition="2026-11-30",
            source_class="reviewed_claim",
            legal_effect="none",
            runtime_status="eligible",
            support_before="direct",
            support_after="direct",
            reason_codes=(),
            conditions=(),
            exclusions=(),
            source_urls=(),
        )
        for facet in facets
    )
    return r27_sources._issue_source_filter_result(
        matches,
        facets,
        {facet.facet_id: ("source-E1",) for facet in facets},
        decisions,
        {facet.facet_id: () for facet in facets},
        resolution=resolution,
    )


def _case(monkeypatch, *, owner="q1"):
    plan = SimpleNamespace(
        subquestions=[
            SimpleNamespace(id="q1", intent="meaning", request_quote="문짝과 문틀의 차이")
        ],
        atoms=[
            SimpleNamespace(id="q1.a2", kind="facet", subquestion_id="q1", request_quote="문짝"),
            SimpleNamespace(id="q1.a3", kind="facet", subquestion_id="q1", request_quote="문틀"),
        ],
        risk_flags=[],
        question_frame_projection=True,
    )
    evidence = EvidenceItem(
        id="source-E1",
        stable_rid="test/source-E1",
        source_sha="a" * 64,
        doc_id="test-doc",
        title="검토된 목공 자료",
        source_type="reviewed_claim",
        authority="reviewed_card:maker_guide",
        applicability="대상: door; 상담 목적: meaning; 원자료 범위: mokgong_consult",
        review_status="author_checked",
    )
    match = EvidenceMatch(evidence=evidence, subquestion_ids=[owner], score=1.0, support="direct")
    matches = [match]
    whole = {
        "E1": SimpleNamespace(
            evidence_id="source-E1", alias="E1", id="span-E1", text="검토된 원문 문장입니다."
        )
    }
    pairs = {
        (sid, "E1"): SimpleNamespace(claim=None, issue="conditional_scope_missing")
        for sid in match.subquestion_ids
    }
    monkeypatch.setattr(r25_generation, "_catalog", lambda *_args: (whole, [], pairs))
    monkeypatch.setattr(
        r25_generation,
        "answer_messages",
        lambda *_args: [
            ("system", ""),
            (
                "user",
                json.dumps(
                    {"requirements": [{"requirement_id": "q1", "allowed_evidence_ids": ["E1"]}]}
                ),
            ),
        ],
    )
    monkeypatch.setattr(
        r25_generation,
        "_prepare_pair",
        lambda *_args: SimpleNamespace(claim=None, issue="conditional_scope_missing"),
    )
    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: True)
    state = SimpleNamespace(
        pending_question="",
        unresolved=[],
        relevant_evidence_ids=[],
        active_subquestions=["q1"],
    )
    request = SimpleNamespace(question="문짝과 문틀의 차이는 무엇인가요?")
    source_filter = _issued_source_filter(matches)
    return plan, matches, state, request, source_filter


def _rejected_raw():
    return r26_generation.R23Draft(
        decisions=[
            r26_generation.R23RequirementDecision(
                requirement_id="q1",
                proposals=[
                    r26_generation.R23Proposal(evidence_id="E1", mode="exact_reviewed", text="")
                ],
                gap_reason="",
            )
        ],
        clarification="",
        facet_allocations=[
            r26_generation.R26FacetAllocation(atom_id="q1.a2", evidence_ids=["E1"], gap_reason=""),
            r26_generation.R26FacetAllocation(
                atom_id="q1.a3", evidence_ids=[], gap_reason="문틀 근거가 없습니다."
            ),
        ],
    )


def _prepare_all_rejected(monkeypatch, plan, matches, state, request):
    original_prepare = r25_generation.prepare_draft

    def prepare(raw, *args):
        if raw.decisions[0].proposals:
            return r26_generation.PreparedDraft(
                draft=SimpleNamespace(claims=[]),
                origins=[],
                issues=["r25_row_0_0:conditional_scope_missing"],
                model_count=1,
                reserve_count=0,
            )
        return original_prepare(raw, *args)

    monkeypatch.setattr(r25_generation, "prepare_draft", prepare)
    monkeypatch.setattr(r25_generation.r17_generation, "resolve_draft", lambda draft, *_args: draft)
    return r26_generation.prepare_draft(
        _rejected_raw(), plan, matches, state, request, isolate_rejected=True
    )


def test_all_r25_guard_rejections_are_isolated_with_explicit_skip_ledger(monkeypatch):
    plan, matches, state, request, _source_filter = _case(monkeypatch)

    prepared = _prepare_all_rejected(monkeypatch, plan, matches, state, request)

    assert isinstance(prepared, r26_generation.R27PreparedDraft)
    assert prepared.draft is not None
    assert prepared.draft.claims == []
    assert prepared.effective_raw.decisions[0].proposals == []
    assert [skip.evidence_id for skip in prepared.effective_raw.decisions[0].skipped_sources] == [
        "E1"
    ]
    assert all(
        not row.evidence_ids and row.gap_reason for row in prepared.effective_raw.facet_allocations
    )
    assert "r25_row_0_0:conditional_scope_missing" in prepared.issues
    assert any(issue.startswith("r27_facet_guard_rejected:") for issue in prepared.issues)
    assert r27_workflow._r25_guard_only_empty_draft(prepared)


def test_wrong_owner_cannot_be_converted_to_no_evidence(monkeypatch):
    plan, matches, state, request, _source_filter = _case(monkeypatch)
    whole, _, _ = r25_generation._catalog(request, plan, state, matches)
    monkeypatch.setattr(
        r25_generation,
        "_catalog",
        lambda *_args: (
            whole,
            [],
            {("q2", "E1"): SimpleNamespace(claim=None, issue="conditional_scope_missing")},
        ),
    )

    prepared = _prepare_all_rejected(monkeypatch, plan, matches, state, request)

    assert not isinstance(prepared, r26_generation.R27PreparedDraft)
    assert any(
        issue.startswith("r26_facet_allocation_source_unrealized:") for issue in prepared.issues
    )


def test_verified_all_guard_rejection_reuses_strict_explicit_abstention(monkeypatch):
    plan, matches, state, request, source_filter = _case(monkeypatch)
    prepared = _prepare_all_rejected(monkeypatch, plan, matches, state, request)
    monkeypatch.setattr(r27_sources, "is_verified_source_filter_result", lambda _value: True)
    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: True)
    trace = Trace(strategy="R27", path="r27_requirements_source_filter")

    accepted = r27_workflow._mark_valid_generation_abstention(
        prepared.effective_raw,
        plan,
        state,
        request,
        matches,
        source_filter,
        trace,
    )

    assert accepted is True
    assert trace.r27_generation_outcome == "no_evidence"


def test_abstention_rejects_invalid_provenance_relation_and_pending_state(monkeypatch):
    plan, matches, state, request, source_filter = _case(monkeypatch)
    prepared = _prepare_all_rejected(monkeypatch, plan, matches, state, request)
    monkeypatch.setattr(r27_sources, "is_verified_source_filter_result", lambda _value: False)
    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: True)
    trace = Trace(strategy="R27", path="r27_requirements_source_filter")

    assert not r27_workflow._mark_valid_generation_abstention(
        prepared.effective_raw, plan, state, request, matches, source_filter, trace
    )

    monkeypatch.setattr(r27_sources, "is_verified_source_filter_result", lambda _value: True)
    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: False)
    assert not r27_workflow._mark_valid_generation_abstention(
        prepared.effective_raw, plan, state, request, matches, source_filter, trace
    )

    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: True)
    state.pending_question = "문틀 상태를 먼저 확인해 주세요."
    assert not r27_workflow._mark_valid_generation_abstention(
        prepared.effective_raw, plan, state, request, matches, source_filter, trace
    )

    state.pending_question = ""
    trace.validation_issues.append("r27_source_resolution_proof_invalid")
    assert not r27_workflow._mark_valid_generation_abstention(
        prepared.effective_raw, plan, state, request, matches, source_filter, trace
    )


def test_partial_claim_or_non_guard_rejection_cannot_enter_abstention(monkeypatch):
    partial = r26_generation.R27PreparedDraft(
        draft=SimpleNamespace(claims=[object()]),
        origins=["r25_row_0_0:span-E1"],
        issues=["r25_row_0_1:conditional_scope_missing"],
        model_count=2,
        reserve_count=0,
        effective_raw=_rejected_raw(),
    )
    assert not r27_workflow._r25_guard_only_empty_draft(partial)

    invalid = r26_generation.R27PreparedDraft(
        draft=SimpleNamespace(claims=[]),
        origins=[],
        issues=[
            "r25_row_0_0:conditional_scope_missing",
            "r27_facet_guard_rejected:q1.a2:E1:r25_row_0_0:conditional_scope_missing",
            "r26_facet_allocation_source_unrealized:q1.a2:E1",
        ],
        model_count=1,
        reserve_count=0,
        effective_raw=_rejected_raw(),
    )
    assert not r27_workflow._r25_guard_only_empty_draft(invalid)


def test_retry_marks_no_evidence_only_after_guard_only_empty_rewrite(monkeypatch):
    plan, matches, state, request, source_filter = _case(monkeypatch)
    initial_raw = _rejected_raw()
    retry_raw = _rejected_raw().model_copy(deep=True)
    retry_raw.decisions[0].proposals[0].text = "다른 검토 문장입니다."
    effective_raw = r26_generation.R23Draft(
        decisions=[
            r26_generation.R23RequirementDecision(
                requirement_id="q1",
                proposals=[],
                gap_reason="선택한 제안이 사전 검증을 통과하지 못했습니다.",
                skipped_sources=[
                    r26_generation.R25Skip(evidence_id="E1", reason="R25 사전 검증 거부")
                ],
            )
        ],
        clarification="",
        facet_allocations=[
            r26_generation.R26FacetAllocation(
                atom_id="q1.a2", evidence_ids=[], gap_reason="검증된 근거가 없습니다."
            ),
            r26_generation.R26FacetAllocation(
                atom_id="q1.a3", evidence_ids=[], gap_reason="검증된 근거가 없습니다."
            ),
        ],
    )
    issues = [
        "r25_row_0_0:conditional_scope_missing",
        "r27_facet_guard_rejected:q1.a2:E1:r25_row_0_0:conditional_scope_missing",
    ]
    prepared = r26_generation.R27PreparedDraft(
        draft=SimpleNamespace(claims=[]),
        origins=[],
        issues=issues,
        model_count=1,
        reserve_count=0,
        effective_raw=effective_raw,
    )
    monkeypatch.setattr(r27_sources, "is_verified_source_filter_result", lambda _value: True)
    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: True)
    monkeypatch.setattr(r27_workflow, "_is_pure_unmapped_allocation_failure", lambda *_args: False)
    monkeypatch.setattr(
        r27_workflow,
        "_proposal_semantics",
        lambda raw, *_args: ("initial",) if raw is initial_raw else ("retry",),
    )
    monkeypatch.setattr(r27_workflow, "_allocation_semantics", lambda _raw: ("same",))
    monkeypatch.setattr(
        r27_workflow, "_answer_messages", lambda *_args: [("system", ""), ("user", "{}")]
    )
    monkeypatch.setattr(
        r27_workflow,
        "_prepare_initial_draft",
        lambda *_args: (effective_raw, prepared, ()),
    )
    monkeypatch.setattr(
        r27_workflow,
        "_validate_initial_facet_allocations",
        lambda raw, *_args, **_kwargs: ({row.atom_id: () for row in raw.facet_allocations}, []),
    )
    monkeypatch.setattr(r15_cost, "has_reviewable_claim", lambda _draft: False)
    abstention_calls = []

    def mark_abstention(*_args):
        abstention_calls.append(True)
        _args[-1].r27_generation_outcome = "no_evidence"
        return True

    monkeypatch.setattr(r27_workflow, "_mark_valid_generation_abstention", mark_abstention)

    class FakeRun:
        model_left = 3
        trace = Trace(strategy="R27", path="r27_requirements_source_filter")

        async def call(self, _schema, _messages):
            return retry_raw

    run = FakeRun()
    result = asyncio.run(
        r27_workflow._retry_rejected_initial_draft(
            run,
            request,
            plan,
            state,
            matches,
            source_filter,
            initial_raw,
            ["r25_row_0_0:conditional_scope_missing"],
            allow_explicit_abstention=True,
        )
    )

    assert result is not None
    assert result[0] is None and result[1] is None
    assert result[2].claims == []
    assert result[3] == {}
    assert result[4] is True
    assert abstention_calls == [True]
    assert run.trace.r27_generation_outcome == "no_evidence"


def test_retry_does_not_abstain_when_state_gate_is_not_authorized(monkeypatch):
    plan, matches, state, request, source_filter = _case(monkeypatch)
    initial_raw = _rejected_raw()
    retry_raw = _rejected_raw().model_copy(deep=True)
    retry_raw.decisions[0].proposals[0].text = "다른 검토 문장입니다."
    effective_raw = r26_generation.R23Draft(
        decisions=[
            r26_generation.R23RequirementDecision(
                requirement_id="q1", proposals=[], gap_reason="검증 실패", skipped_sources=[]
            )
        ],
        clarification="",
        facet_allocations=[
            r26_generation.R26FacetAllocation(
                atom_id="q1.a2", evidence_ids=[], gap_reason="미확인"
            ),
            r26_generation.R26FacetAllocation(
                atom_id="q1.a3", evidence_ids=[], gap_reason="미확인"
            ),
        ],
    )
    issues = [
        "r25_row_0_0:conditional_scope_missing",
        "r27_facet_guard_rejected:q1.a2:E1:r25_row_0_0:conditional_scope_missing",
    ]
    prepared = r26_generation.R27PreparedDraft(
        draft=SimpleNamespace(claims=[]),
        origins=[],
        issues=issues,
        model_count=1,
        reserve_count=0,
        effective_raw=effective_raw,
    )
    monkeypatch.setattr(r27_sources, "is_verified_source_filter_result", lambda _value: True)
    monkeypatch.setattr(r15_requirements, "validate_relation_graph", lambda _plan: True)
    monkeypatch.setattr(r27_workflow, "_is_pure_unmapped_allocation_failure", lambda *_args: False)
    monkeypatch.setattr(
        r27_workflow,
        "_proposal_semantics",
        lambda raw, *_args: ("initial",) if raw is initial_raw else ("retry",),
    )
    monkeypatch.setattr(r27_workflow, "_allocation_semantics", lambda _raw: ("same",))
    monkeypatch.setattr(
        r27_workflow, "_answer_messages", lambda *_args: [("system", ""), ("user", "{}")]
    )
    monkeypatch.setattr(
        r27_workflow, "_prepare_initial_draft", lambda *_args: (effective_raw, prepared, ())
    )
    monkeypatch.setattr(
        r27_workflow,
        "_validate_initial_facet_allocations",
        lambda raw, *_args, **_kwargs: ({row.atom_id: () for row in raw.facet_allocations}, []),
    )
    monkeypatch.setattr(r15_cost, "has_reviewable_claim", lambda _draft: False)
    abstention_calls = []
    monkeypatch.setattr(
        r27_workflow,
        "_mark_valid_generation_abstention",
        lambda *_args: abstention_calls.append(True) or True,
    )

    class FakeRun:
        model_left = 3
        trace = Trace(strategy="R27", path="r27_requirements_source_filter")

        async def call(self, _schema, _messages):
            return retry_raw

    result = asyncio.run(
        r27_workflow._retry_rejected_initial_draft(
            FakeRun(),
            request,
            plan,
            state,
            matches,
            source_filter,
            initial_raw,
            ["r25_row_0_0:conditional_scope_missing"],
            allow_explicit_abstention=False,
        )
    )

    assert result is None
    assert abstention_calls == []
