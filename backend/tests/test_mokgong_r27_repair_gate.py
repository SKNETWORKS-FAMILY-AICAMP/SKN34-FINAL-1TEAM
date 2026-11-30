from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.agent.v3.specialists.mokgong.engine import r27_repair, r27_workflow


def test_repair_candidates_require_new_unused_direct_facet_evidence(monkeypatch):
    monkeypatch.setattr(r27_repair, "_usable", lambda _match: True)
    source_filter = SimpleNamespace(
        eligible_by_facet={
            "facet-a": (
                "direct-new",
                "conditional-new",
                "direct-used",
                "direct-selected",
                "direct-other-owner",
            )
        },
        decisions=(
            SimpleNamespace(
                facet_id="facet-a", evidence_id="direct-new", eligible=True, support_after="direct"
            ),
            SimpleNamespace(
                facet_id="facet-a",
                evidence_id="conditional-new",
                eligible=True,
                support_after="conditional",
            ),
            SimpleNamespace(
                facet_id="facet-a", evidence_id="direct-used", eligible=True, support_after="direct"
            ),
            SimpleNamespace(
                facet_id="facet-a",
                evidence_id="direct-selected",
                eligible=True,
                support_after="direct",
            ),
            SimpleNamespace(
                facet_id="facet-a",
                evidence_id="direct-other-owner",
                eligible=True,
                support_after="direct",
            ),
        ),
    )
    eligible_by_id = {
        "direct-new": SimpleNamespace(support="direct", subquestion_ids=["q1"]),
        "conditional-new": SimpleNamespace(support="conditional", subquestion_ids=["q1"]),
        "direct-used": SimpleNamespace(support="direct", subquestion_ids=["q1"]),
        "direct-selected": SimpleNamespace(support="direct", subquestion_ids=["q1"]),
        "direct-other-owner": SimpleNamespace(support="direct", subquestion_ids=["q2"]),
    }

    allowed = r27_repair._unused_direct_evidence_ids(
        "facet-a",
        "q1",
        source_filter,
        eligible_by_id,
        {"direct-used"},
        {"facet-a": ("direct-selected",)},
    )

    assert allowed == ("direct-new",)
    conditional_only = SimpleNamespace(
        eligible_by_facet={"facet-a": ("conditional-new",)},
        decisions=(
            SimpleNamespace(
                facet_id="facet-a",
                evidence_id="conditional-new",
                eligible=True,
                support_after="conditional",
            ),
        ),
    )
    assert (
        r27_repair._unused_direct_evidence_ids(
            "facet-a", "q1", conditional_only, eligible_by_id, set(), {}
        )
        == ()
    )
    r24_direct_but_r27_conditional = SimpleNamespace(
        eligible_by_facet={"facet-a": ("direct-new",)},
        decisions=(
            SimpleNamespace(
                facet_id="facet-a",
                evidence_id="direct-new",
                eligible=True,
                support_after="conditional",
            ),
        ),
    )
    assert (
        r27_repair._unused_direct_evidence_ids(
            "facet-a", "q1", r24_direct_but_r27_conditional, eligible_by_id, set(), {}
        )
        == ()
    )


def test_repair_no_call_keeps_initially_accepted_claims(monkeypatch):
    accepted_claim = object()
    accepted = SimpleNamespace(claims=[accepted_claim], accepted_indices=[0])
    draft = object()
    report = SimpleNamespace(safety_complete=True)
    source_filter = SimpleNamespace(matches=("initial-match",))
    coverage_rows = [{"requirement_id": "q1", "status": "partial"}]
    context = SimpleNamespace(
        should_call=False,
        issues=("r27_no_unused_eligible_evidence_by_facet",),
    )
    monkeypatch.setattr(r27_workflow.r27_repair, "prepare_context", lambda *args: context)
    run = SimpleNamespace(
        trace=SimpleNamespace(warnings=[]),
        kb=object(),
        call=AsyncMock(),
    )

    result = asyncio.run(
        r27_workflow._attempt_repair(
            run,
            object(),
            object(),
            object(),
            (),
            source_filter,
            draft,
            report,
            accepted,
            coverage_rows,
            {},
        )
    )

    assert result[1] is draft
    assert result[2] is report
    assert result[3] is accepted
    assert result[3].claims == [accepted_claim]
    assert result[4] is coverage_rows
    run.call.assert_not_awaited()
    assert "r27_repair_skipped_no_unused_eligible_facet_source" in run.trace.warnings
