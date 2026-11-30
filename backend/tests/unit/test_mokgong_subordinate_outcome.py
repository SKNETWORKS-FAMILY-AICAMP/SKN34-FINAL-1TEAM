from __future__ import annotations

import pytest

from app.agent.v3.specialists.mokgong.engine import subordinate, validation
from app.agent.v3.specialists.mokgong.engine.schemas import (
    ConsultationState,
    ConsultInput,
    ConsultOutput,
    Trace,
)


def _rejected_no_evidence_case(*, risk_flags=("structure",)):
    request = ConsultInput(question="기존 벽체에 포켓도어를 설치할 수 있나요?")
    prepared = subordinate.PreparedWoodConsultation(
        assigned_trade="mokgong",
        request=request,
        analysis=None,
        model_calls=0,
        analysis_failed=False,
        request_sha256=subordinate._request_fingerprint(request),
        risk_flags=risk_flags,
    )
    trace = Trace(
        strategy="R27",
        path="r27_requirements_source_filter",
        review_outcome="rejected",
        r27_generation_outcome="no_evidence",
        warnings=[
            "r27_initial_final_use_projection_failed",
            "r27_final_use_projection_failed_closed",
        ],
        validation_issues=["r27_final_use_independent_report_missing"],
        requirement_coverage=[
            {
                "requirement_id": "q1",
                "status": "unanswered",
                "evidence_ids": [],
                "accepted_claim_indices": [],
                "r15_atoms": [
                    {
                        "id": "q1.a2",
                        "kind": "facet",
                        "status": "unanswered",
                        "accepted_claim_indices": [],
                    }
                ],
            }
        ],
    )
    output = ConsultOutput(
        answer="요청하신 설치 가능 여부를 확인할 근거가 없습니다.",
        claims=[],
        clarification="",
        sources=[],
        next_state=ConsultationState(
            unresolved=["q1"],
            active_subquestions=["q1"],
        ),
        trace=trace,
    )
    return output, prepared


def test_clean_rejected_no_evidence_is_public_and_keeps_pocket_door_structure_notice():
    output, prepared = _rejected_no_evidence_case()

    public = subordinate._public_output(output, prepared)

    assert public.status == "no_evidence"
    assert public.claims == []
    assert public.sources == []
    assert public.state_proposal is not None
    assert validation._SAFETY_NOTICES["structure"] in public.notices
    assert validation._SAFETY_NOTICES["structure"] in public.answer


def test_invalid_review_outcome_remains_failed_even_when_generation_says_no_evidence():
    output, prepared = _rejected_no_evidence_case()
    output.trace.review_outcome = "invalid"

    assert subordinate._outcome_status(output, prepared, citations_valid=True) == "failed"


def test_source_proof_failure_remains_failed_for_rejected_no_evidence():
    output, prepared = _rejected_no_evidence_case()
    output.trace.warnings.append("r27_source_resolution_proof_invalid")

    assert subordinate._outcome_status(output, prepared, citations_valid=True) == "failed"


def test_unsafe_or_unexpected_final_use_issue_remains_failed_for_rejected_no_evidence():
    output, prepared = _rejected_no_evidence_case()
    output.trace.validation_issues.append("r27_final_use_unsafe_claim")

    assert subordinate._outcome_status(output, prepared, citations_valid=True) == "failed"


def test_incomplete_facet_coverage_remains_failed_for_rejected_no_evidence():
    output, prepared = _rejected_no_evidence_case()
    output.trace.requirement_coverage[0]["r15_atoms"][0]["status"] = "partial"

    assert subordinate._outcome_status(output, prepared, citations_valid=True) == "failed"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("api_failed", True),
        ("errors", ["provider_timeout"]),
    ],
)
def test_execution_failures_remain_failed_for_rejected_no_evidence(field, value):
    output, prepared = _rejected_no_evidence_case()
    setattr(output.trace, field, value)

    assert subordinate._outcome_status(output, prepared, citations_valid=True) == "failed"
