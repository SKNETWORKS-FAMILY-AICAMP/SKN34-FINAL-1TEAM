from __future__ import annotations

import json
from types import SimpleNamespace

from app.agent.v3.specialists.mokgong.engine import r25_generation, r26_generation


def _case(
    monkeypatch,
    *,
    aliases=("E1", "E2"),
    allowed=None,
    owners=None,
    catalog=None,
    allocations=None,
    prepare=None,
):
    allowed = tuple(aliases) if allowed is None else allowed
    catalog = tuple(aliases) if catalog is None else catalog
    owners = owners or {alias: ["q1"] for alias in aliases}
    matches = [
        SimpleNamespace(
            evidence=SimpleNamespace(id=f"source-{alias}"),
            subquestion_ids=owners[alias],
            support="direct",
        )
        for alias in aliases
    ]
    whole = {
        alias: SimpleNamespace(evidence_id=f"source-{alias}", alias=alias, id=f"span-{alias}")
        for alias in catalog
    }
    pairs = {
        ("q1", alias): SimpleNamespace(
            claim=r25_generation.Claim(
                subquestion_id="q1",
                text=f"검토된 {alias} 근거 문장입니다.",
                evidence_ids=[f"source-{alias}"],
                applicability="",
                status="answered",
            ),
            issue=None,
        )
        for alias in catalog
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
                    {
                        "requirements": [
                            {"requirement_id": "q1", "allowed_evidence_ids": list(allowed)}
                        ]
                    }
                ),
            ),
        ],
    )

    prepared_inputs = []

    if prepare is not None:

        def prepare_stub(raw, *_args):
            prepared_inputs.append(raw)
            return prepare(raw)

        monkeypatch.setattr(r25_generation, "prepare_draft", prepare_stub)
    else:
        original_prepare = r25_generation.prepare_draft

        def prepare_spy(raw, *args):
            prepared_inputs.append(raw)
            return original_prepare(raw, *args)

        monkeypatch.setattr(
            r25_generation.r17_generation,
            "resolve_draft",
            lambda draft, *_args: draft,
        )
        monkeypatch.setattr(r25_generation, "prepare_draft", prepare_spy)
    plan = SimpleNamespace(
        subquestions=[SimpleNamespace(id="q1")],
        atoms=[
            SimpleNamespace(id="q1.a2", kind="facet", subquestion_id="q1", request_quote="재료"),
            SimpleNamespace(
                id="q1.a3", kind="facet", subquestion_id="q1", request_quote="시공 전 확인"
            ),
        ],
    )
    raw = r26_generation.R23Draft(
        decisions=[
            r26_generation.R23RequirementDecision(
                requirement_id="q1",
                proposals=[
                    r26_generation.R23Proposal(evidence_id=alias, mode="exact_reviewed", text="")
                    for alias in aliases
                ],
                gap_reason="",
            )
        ],
        clarification="",
        facet_allocations=allocations
        or [
            r26_generation.R26FacetAllocation(atom_id="q1.a2", evidence_ids=["E1"], gap_reason=""),
            r26_generation.R26FacetAllocation(
                atom_id="q1.a3", evidence_ids=[], gap_reason="근거가 없어 확인하지 못했습니다."
            ),
        ],
    )
    return raw, plan, matches, SimpleNamespace(), SimpleNamespace(question="질문"), prepared_inputs


def test_unallocated_proposal_is_quarantined_and_allocated_claim_is_preserved(monkeypatch):
    raw, plan, matches, state, request, prepared_inputs = _case(monkeypatch)

    result = r26_generation.prepare_draft(raw, plan, matches, state, request)

    assert result.draft is not None
    assert [claim.evidence_ids for claim in result.draft.claims] == [["source-E1"]]
    assert isinstance(result, r26_generation.R27PreparedDraft)
    effective = result.effective_raw.decisions[0]
    assert [proposal.evidence_id for proposal in effective.proposals] == ["E1"]
    assert [(item.evidence_id, item.reason) for item in effective.skipped_sources] == [
        ("E2", r26_generation.UNALLOCATED_PROPOSAL_SKIP_REASON)
    ]
    assert result.effective_raw.facet_allocations == raw.facet_allocations
    assert [proposal.evidence_id for proposal in raw.decisions[0].proposals] == ["E1", "E2"]
    assert result.model_count == 2
    assert result.issues == ["r26_facet_allocation_proposal_quarantined:q1:E2"]
    assert len(prepared_inputs) == 1
    assert [proposal.evidence_id for proposal in prepared_inputs[0].decisions[0].proposals] == [
        "E1"
    ]


def test_door_swing_shape_quarantines_all_unallocated_proposals(monkeypatch):
    aliases = ("E1", "E2", "E3", "E4", "E6")
    raw, plan, matches, state, request, _prepared_inputs = _case(
        monkeypatch,
        aliases=aliases,
    )

    result = r26_generation.prepare_draft(raw, plan, matches, state, request)

    assert result.draft is not None
    assert [claim.evidence_ids for claim in result.draft.claims] == [["source-E1"]]
    effective = result.effective_raw.decisions[0]
    assert [proposal.evidence_id for proposal in effective.proposals] == ["E1"]
    assert [item.evidence_id for item in effective.skipped_sources] == ["E2", "E3", "E4", "E6"]
    assert result.model_count == len(aliases)


def test_frame_retry_shape_preserves_allocated_facets_and_quarantines_the_rest(monkeypatch):
    raw, plan, matches, state, request, _prepared_inputs = _case(
        monkeypatch,
        aliases=("E1", "E2", "E3"),
        allocations=[
            r26_generation.R26FacetAllocation(atom_id="q1.a2", evidence_ids=["E3"], gap_reason=""),
            r26_generation.R26FacetAllocation(atom_id="q1.a3", evidence_ids=["E2"], gap_reason=""),
        ],
    )

    result = r26_generation.prepare_draft(raw, plan, matches, state, request)

    assert result.draft is not None
    assert [claim.evidence_ids for claim in result.draft.claims] == [
        ["source-E2"],
        ["source-E3"],
    ]
    effective = result.effective_raw.decisions[0]
    assert [proposal.evidence_id for proposal in effective.proposals] == ["E2", "E3"]
    assert [item.evidence_id for item in effective.skipped_sources] == ["E1"]
    assert result.effective_raw.facet_allocations == raw.facet_allocations


def test_unallocated_proposal_with_invalid_owner_is_not_quarantined(monkeypatch):
    raw, plan, matches, state, request, prepared_inputs = _case(
        monkeypatch,
        owners={"E1": ["q1"], "E2": ["q2"]},
    )

    result = r26_generation.prepare_draft(raw, plan, matches, state, request)

    assert result.draft is None
    assert "r26_facet_allocation_proposal_unmapped:q1:E2" in result.issues
    assert prepared_inputs == []


def test_unallocated_only_decision_without_gap_reason_is_not_quarantined(monkeypatch):
    raw, plan, matches, state, request, prepared_inputs = _case(monkeypatch)
    raw = raw.model_copy(
        update={
            "facet_allocations": [
                r26_generation.R26FacetAllocation(
                    atom_id="q1.a2", evidence_ids=[], gap_reason="이 항목의 근거가 없습니다."
                ),
                r26_generation.R26FacetAllocation(
                    atom_id="q1.a3", evidence_ids=[], gap_reason="이 항목의 근거가 없습니다."
                ),
            ]
        },
        deep=True,
    )

    result = r26_generation.prepare_draft(raw, plan, matches, state, request)

    assert result.draft is None
    assert "r26_facet_allocation_proposal_unmapped:q1:E1" in result.issues
    assert "r26_facet_allocation_proposal_unmapped:q1:E2" in result.issues
    assert prepared_inputs == []


def test_other_facet_allocation_errors_prevent_quarantine(monkeypatch):
    raw, plan, matches, state, request, prepared_inputs = _case(
        monkeypatch,
        allowed=("E2",),
    )

    result = r26_generation.prepare_draft(raw, plan, matches, state, request)

    assert result.draft is None
    assert any(
        issue.startswith("r26_facet_allocation_source_unallowed:") for issue in result.issues
    )
    assert "r26_facet_allocation_proposal_unmapped:q1:E2" in result.issues
    assert prepared_inputs == []


def test_r25_scope_failure_still_blocks_allocated_claim(monkeypatch):
    def reject_allocated(_raw):
        return r26_generation.PreparedDraft(
            draft=None,
            origins=[],
            issues=["r25_row_0_0:conditional_scope_missing"],
            model_count=1,
            reserve_count=0,
        )

    raw, plan, matches, state, request, _prepared_inputs = _case(
        monkeypatch,
        prepare=reject_allocated,
    )

    result = r26_generation.prepare_draft(raw, plan, matches, state, request)

    assert result.draft is None
    assert "r25_row_0_0:conditional_scope_missing" in result.issues
    assert "r26_facet_allocation_proposal_quarantined:q1:E2" in result.issues
