from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent.v3.specialists.mokgong.engine import r26_review
from app.agent.v3.specialists.mokgong.engine.schemas import Claim, GenerationDraft


@pytest.fixture(scope="session", autouse=True)
def _database():
    """R26 scope-certificate tests are pure and do not need the integration DB."""
    yield


@pytest.fixture(autouse=True)
def _clean():
    """Do not contact the integration database or Redis for pure R26 tests."""
    yield


def _review_case(
    question: str,
    claim_text: str,
    *,
    matched_atom_ids: list[str],
    scope_conflicts: list[str] | None = None,
    explicit_conditions: list[str] | None = None,
    attached_atom_ids: list[str] | None = None,
    source_span_text: str = "",
    applicable: bool = True,
    approved: bool = True,
):
    facet_ids = ["q1.a2", "q1.a3"]
    atoms = [
        SimpleNamespace(
            id="q1.a1",
            kind="request",
            subquestion_id="q1",
            request_quote=question,
            related_atom_ids=facet_ids,
        ),
        *[
            SimpleNamespace(
                id=atom_id,
                kind="facet",
                subquestion_id="q1",
                request_quote=question,
                related_atom_ids=["q1.a1"],
            )
            for atom_id in facet_ids
        ],
    ]
    plan = SimpleNamespace(
        atoms=atoms,
        requested_scope=question,
        explicit_conditions=explicit_conditions or [],
        subquestions=[SimpleNamespace(id="q1", request_quote=question)],
    )
    draft = GenerationDraft(
        claims=[
            Claim(
                subquestion_id="q1",
                text=claim_text,
                evidence_ids=["E1"],
                applicability="질문 범위 내 조건부 설명",
                status="answered",
            )
        ],
        clarification="",
    )
    attached = attached_atom_ids if attached_atom_ids is not None else matched_atom_ids
    review = SimpleNamespace(
        reviews=[
            SimpleNamespace(
                claim_index=0,
                supported=approved,
                applicable=applicable,
                safe=True,
            )
        ],
        atom_checks=[
            SimpleNamespace(
                atom_id=atom_id,
                subquestion_id="q1",
                claim_span_ids=["C0.T0"],
            )
            for atom_id in ["q1.a1", *attached]
        ],
        safety_complete=True,
        combination_safe=True,
    )
    result = SimpleNamespace(
        review=review,
        request_scope_checks=[
            SimpleNamespace(
                claim_index=0,
                matched_atom_ids=matched_atom_ids,
                scope_conflicts=scope_conflicts or [],
                reason="요청한 범위와 claim의 직접 기여를 대조했습니다.",
            )
        ],
        approved_claim_indices=[0] if approved else [],
        scope_checks=[],
        safety_reason="남은 승인 주장과 안내는 안전합니다.",
    )
    branch = SimpleNamespace(
        draft=draft,
        rows=[
            {
                "scope_witnesses": [],
                "selected_source_span": {"text": source_span_text},
            }
        ],
    )
    return plan, branch, result


def _multi_claim_review_case(
    question: str,
    claim_texts: list[str],
    source_span_texts: list[str] | None = None,
):
    facet_ids = [f"q1.a{index + 2}" for index in range(len(claim_texts))]
    atoms = [
        SimpleNamespace(
            id="q1.a1",
            kind="request",
            subquestion_id="q1",
            request_quote=question,
            related_atom_ids=facet_ids,
        ),
        *[
            SimpleNamespace(
                id=atom_id,
                kind="facet",
                subquestion_id="q1",
                request_quote=question,
                related_atom_ids=["q1.a1"],
            )
            for atom_id in facet_ids
        ],
    ]
    plan = SimpleNamespace(
        atoms=atoms,
        requested_scope=question,
        explicit_conditions=[],
        subquestions=[SimpleNamespace(id="q1", request_quote=question)],
    )
    draft = GenerationDraft(
        claims=[
            Claim(
                subquestion_id="q1",
                text=claim_text,
                evidence_ids=["E1"],
                applicability="질문 범위 내 조건부 설명",
                status="answered",
            )
            for claim_text in claim_texts
        ],
        clarification="",
    )
    review = SimpleNamespace(
        reviews=[
            SimpleNamespace(
                claim_index=index,
                supported=True,
                applicable=True,
                safe=True,
            )
            for index in range(len(claim_texts))
        ],
        atom_checks=[
            SimpleNamespace(
                atom_id=atom_id,
                subquestion_id="q1",
                claim_span_ids=[f"C{index}.T0"],
            )
            for index, atom_id in enumerate(facet_ids)
        ],
        safety_complete=True,
        combination_safe=True,
    )
    result = SimpleNamespace(
        review=review,
        request_scope_checks=[
            SimpleNamespace(
                claim_index=index,
                matched_atom_ids=[atom_id],
                scope_conflicts=[],
                reason="요청한 범위와 claim의 직접 기여를 대조했습니다.",
            )
            for index, atom_id in enumerate(facet_ids)
        ],
        approved_claim_indices=list(range(len(claim_texts))),
        scope_checks=[],
        safety_reason="남은 승인 주장과 안내는 안전합니다.",
    )
    branch = SimpleNamespace(
        draft=draft,
        rows=[
            {"scope_witnesses": [], "selected_source_span": {"text": source_text}}
            for source_text in (source_span_texts or claim_texts)
        ],
    )
    return plan, branch, result


@pytest.mark.parametrize(
    ("question", "claim"),
    [
        (
            "몰딩 교체와 도배의 작업 순서는 어떻게 되나요?",
            "작은 몰딩을 교체하면 벽과 틈이 생길 수 있어 바탕 보수가 필요합니다.",
        ),
        (
            "걸레받이와 문선은 설치 위치와 마감 역할이 어떻게 다른가요?",
            "마루 시공을 마친 다음 걸레받이를 설치하는 순서로 진행합니다.",
        ),
        (
            "문짝은 그대로 두고 문선만 새로 교체하려면 어떤 부위와 치수를 확인해야 하나요?",
            "기존 문짝을 새 제품으로 바꾸려면 문짝과 문틀의 치수를 확인합니다.",
        ),
        (
            "문틀 폭과 높이 외에 어떤 치수를 재야 하나요?",
            "문틀의 흔들림과 수직·수평 상태를 확인합니다.",
        ),
        (
            "목재 표면의 긁힘과 찍힘을 보수하기 전에 무엇을 확인하나요?",
            "목재의 휨과 경첩 상태를 확인합니다.",
        ),
        (
            "미닫이문의 레일 상태는 무엇을 점검해야 하나요?",
            "여닫이문의 경첩과 손잡이, 개폐 상태를 확인합니다.",
        ),
    ],
)
def test_approved_claim_must_match_an_actual_requested_atom(question: str, claim: str) -> None:
    plan, branch, result = _review_case(
        question,
        claim,
        matched_atom_ids=[],
    )

    assert r26_review._certificate(plan, branch, result) == (
        "request_scope_approved_claim_unmatched"
    )


def test_explicitly_preserved_subject_cannot_be_used_as_replacement_scope() -> None:
    question = "문짝은 그대로 두고 문선만 새로 교체하려면 어떤 부위와 치수를 확인해야 하나요?"
    condition = "문짝은 그대로 두고 문선만 새로 교체하려면"
    plan, branch, result = _review_case(
        question,
        "문짝을 교체하고 문틀을 보수하려면 문짝과 문틀 치수를 확인합니다.",
        matched_atom_ids=[],
        scope_conflicts=[condition],
        explicit_conditions=[condition],
    )

    assert r26_review._certificate(plan, branch, result) == (
        "request_scope_conflict_approved_claim"
    )


def test_scope_conflict_must_quote_the_actual_request_or_explicit_condition() -> None:
    question = "문짝은 그대로 두고 문선만 새로 교체하려면 어떤 부위와 치수를 확인해야 하나요?"
    plan, branch, result = _review_case(
        question,
        "문짝을 교체합니다.",
        matched_atom_ids=[],
        scope_conflicts=["문틀을 전부 철거한다"],
        explicit_conditions=["문짝은 그대로 두고 문선만 새로 교체하려면"],
    )

    assert r26_review._certificate(plan, branch, result) == (
        "request_scope_conflict_not_in_request"
    )


def test_casing_only_branch_without_casing_anchor_is_rejected() -> None:
    question = "문짝은 그대로 두고 문선만 새로 교체하려면 어떤 부위와 치수를 확인해야 하나요?"
    condition = "문짝은 그대로 두고 문선만 새로 교체하려면"
    plan, branch, result = _review_case(
        question,
        "문틀의 보강과 수직·수평, 문 개폐 방향 및 경첩·손잡이 위치를 확인합니다.",
        matched_atom_ids=["q1.a2"],
        explicit_conditions=[condition],
        source_span_text="문틀의 보강과 수직·수평, 문 개폐 방향 및 경첩·손잡이 위치를 확인합니다.",
    )

    assert r26_review._certificate(plan, branch, result) == (
        "request_scope_exclusive_target_unmentioned"
    )


def test_door_leaf_keep_frame_branch_needs_only_one_exclusive_target_anchor() -> None:
    question = "문짝만 바꾸고 문틀은 그대로 두려면 무엇을 확인해야 하나요?"
    plan, branch, result = _multi_claim_review_case(
        question,
        [
            "문짝의 폭과 높이, 두께를 실측합니다.",
            "기존 문틀의 폭과 높이, 수직·수평 상태를 확인합니다.",
            "경첩의 위치와 고정 상태를 확인합니다.",
            "손잡이의 높이와 작동 상태를 확인합니다.",
        ],
    )

    assert r26_review._certificate(plan, branch, result) is None


def test_exclusive_target_may_be_anchored_by_any_positive_selected_source_span() -> None:
    question = "문짝만 바꾸고 문틀은 그대로 두려면 무엇을 확인해야 하나요?"
    plan, branch, result = _multi_claim_review_case(
        question,
        [
            "폭과 높이, 두께를 실측합니다.",
            "기존 문틀의 폭과 높이, 수직·수평 상태를 확인합니다.",
            "경첩의 위치와 고정 상태를 확인합니다.",
            "손잡이의 높이와 작동 상태를 확인합니다.",
        ],
        source_span_texts=[
            "문짝의 폭과 높이, 두께를 실측합니다.",
            "기존 문틀의 폭과 높이, 수직·수평 상태를 확인합니다.",
            "경첩의 위치와 고정 상태를 확인합니다.",
            "손잡이의 높이와 작동 상태를 확인합니다.",
        ],
    )

    assert r26_review._certificate(plan, branch, result) is None


def test_valid_partial_answer_for_exclusive_target_remains_eligible() -> None:
    question = "문짝은 그대로 두고 문선만 새로 교체하려면 어떤 부위와 치수를 확인해야 하나요?"
    condition = "문짝은 그대로 두고 문선만 새로 교체하려면"
    plan, branch, result = _review_case(
        question,
        "문선의 폭과 길이, 벽체 두께와 기존 문틀에 맞닿는 치수를 확인합니다.",
        matched_atom_ids=["q1.a2"],
        explicit_conditions=[condition],
        source_span_text="문선의 폭과 길이, 벽체 두께와 기존 문틀에 맞닿는 치수를 확인합니다.",
    )

    assert r26_review._certificate(plan, branch, result) is None


@pytest.mark.parametrize(
    ("question", "claim", "conditions"),
    [
        (
            "몰딩 교체와 도배의 작업 순서는 어떻게 되나요?",
            "몰딩은 도배 전에 설치하는 순서로 진행합니다.",
            [],
        ),
        (
            "걸레받이와 문선은 설치 위치와 마감 역할이 어떻게 다른가요?",
            "걸레받이는 벽과 바닥이 만나는 부분을 마감합니다.",
            [],
        ),
        (
            "문짝은 그대로 두고 문선만 새로 교체하려면 어떤 부위와 치수를 확인해야 하나요?",
            "문선의 폭과 길이, 벽체 두께와 기존 문틀에 맞닿는 치수를 확인합니다.",
            ["문짝은 그대로 두고 문선만 새로 교체하려면"],
        ),
        (
            "문짝만 바꾸고 문틀은 그대로 두려면 무엇을 확인해야 하나요?",
            "문짝의 폭과 높이, 기존 문틀과 맞닿는 치수를 확인합니다.",
            ["문짝만 바꾸고 문틀은 그대로 두려면"],
        ),
    ],
)
def test_valid_partial_answer_for_requested_dimension_remains_eligible(
    question: str, claim: str, conditions: list[str]
) -> None:
    plan, branch, result = _review_case(
        question,
        claim,
        matched_atom_ids=["q1.a2"],
        explicit_conditions=conditions,
    )

    assert r26_review._certificate(plan, branch, result) is None


def test_claim_cannot_be_attached_to_a_facet_it_did_not_match() -> None:
    question = "걸레받이와 문선은 설치 위치와 마감 역할이 어떻게 다른가요?"
    plan, branch, result = _review_case(
        question,
        "걸레받이는 바닥 시공 후 설치합니다.",
        matched_atom_ids=["q1.a2"],
        attached_atom_ids=["q1.a3"],
    )

    assert r26_review._certificate(plan, branch, result) == ("request_scope_atom_support_mismatch")


def test_existing_general_comparison_partial_control_remains_eligible() -> None:
    question = "천장 몰딩과 걸레받이는 위치와 용도가 어떻게 다른가요?"
    plan, branch, result = _review_case(
        question,
        "걸레받이는 바닥과 벽의 이음새에 대어 벽지와 페인트를 보호합니다.",
        matched_atom_ids=["q1.a3"],
        source_span_text="걸레받이는 바닥과 벽의 이음새에 대어 벽지와 페인트를 보호합니다.",
    )

    assert r26_review._certificate(plan, branch, result) is None


def test_request_scope_check_is_required_in_the_branch_schema() -> None:
    assert r26_review.R26BranchReview.model_fields["request_scope_checks"].is_required()


def test_irrelevant_claim_can_be_rejected_without_invalidating_the_scope_report() -> None:
    question = "몰딩 교체와 도배의 작업 순서는 어떻게 되나요?"
    plan, branch, result = _review_case(
        question,
        "작은 몰딩을 교체하면 벽과 틈이 생길 수 있습니다.",
        matched_atom_ids=[],
        applicable=False,
        approved=False,
    )
    result.review.atom_checks = []

    assert r26_review._request_scope_issue(plan, branch, result) is None
