"""R16 근거 부족 의심과 실제 원문 기반의 재검색. 의미 충족 판정은 하지 않는다."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable

from app.agent.v3 import check

from .. import topics
from . import requirements, validation
from .evidence import requirement_scope
from .r15_requirements import R15Plan
from .schemas import EvidenceMatch


def _flat(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def _terms(text: str) -> set[str]:
    return requirements._request_terms(text)


def _missing_terms(text: str, bodies: list[str]) -> set[str]:
    joined = [_flat(body) for body in bodies]
    return {term for term in _terms(text) if not any(_flat(term) in body for body in joined)}


def _match_map(matches: list[EvidenceMatch], ids: set[str]) -> dict[str, EvidenceMatch]:
    counts = Counter(m.evidence.id for m in matches)
    return {
        m.evidence.id: m
        for m in matches
        if (
            counts[m.evidence.id] == 1
            and m.evidence.id.strip()
            and m.evidence.stable_rid
            and m.evidence.doc_id
            and re.fullmatch(r"[0-9a-fA-F]{64}", m.evidence.source_sha)
            and m.support in {"direct", "conditional"}
            and validation._usable_evidence(m.evidence)
            and math.isfinite(m.score)
            and m.subquestion_ids
            and len(m.subquestion_ids) == len(set(m.subquestion_ids))
            and set(m.subquestion_ids) <= ids
        )
    }


def _bodies(plan: R15Plan, matches: list[EvidenceMatch]) -> dict[str, list[str]]:
    ids = {sub.id for sub in plan.subquestions}
    eligible = _match_map(matches, ids)
    return {
        sub.id: [
            validation.evidence_text(match.evidence)
            for match in eligible.values()
            if sub.id in match.subquestion_ids
        ]
        for sub in plan.subquestions
    }


def retrieval_gaps(
    plan: R15Plan,
    matches: list[EvidenceMatch],
    unresolved: Iterable[str],
) -> set[str]:
    """실제 귀속된 본문이 없거나 명시 항목의 노출이 부족하면 검색 대상으로 표시.

    문자열 겹침은 검색 우선순위 신호일 뿐이다. 검색 대상이 아니라는 이유로
    생성 누락을 완결 처리하거나 인용/적용성을 승인해서는 안 된다.
    """
    ids = {sub.id for sub in plan.subquestions}
    if len(ids) != len(plan.subquestions):
        return set()
    gaps = set(unresolved) & ids
    bodies = _bodies(plan, matches)
    for sub in plan.subquestions:
        sid = sub.id
        scope = requirement_scope(sub, plan)
        if scope is None:
            # 유효한 원문 anchor 없는 대상은 재검색으로 새 범위를 만들 수 없다.
            gaps.discard(sid)
            continue
        if not bodies[sid]:
            gaps.add(sid)
            continue
        # 취소/제외된 문구의 어휘가 검색 후보에 없다는 이유로 다시 살리지 않는다.
        active = scope.sub.text
        facets = [
            a.request_quote
            for a in plan.atoms
            if a.subquestion_id == sid and a.kind == "facet" and a.request_quote in active
        ]
        if any(_missing_terms(facet, bodies[sid]) for facet in facets):
            gaps.add(sid)
            continue
        terms = _terms(active)
        missing = _missing_terms(active, bodies[sid])
        # 장문의 조건·질문에서 일부 표현만 다르다는 이유로 매번 재검색하지 않는다.
        # 명시 항목의 높은 비율이 없을 때만 넓은 범위 부족으로 의심한다.
        if terms and (len(missing) == len(terms) or len(missing) / len(terms) >= 0.67):
            gaps.add(sid)
    return gaps


def refocus(
    plan: R15Plan,
    targets: set[str],
    matches: list[EvidenceMatch],
) -> R15Plan:
    """기존 ID/anchor/조건/상태를 그대로 유지하고 조회 질의만 바꾼다."""
    bodies = _bodies(plan, matches)
    selected = []
    for sub in plan.subquestions:
        if sub.id not in targets:
            continue
        scope = requirement_scope(sub, plan)
        if scope is None:
            continue
        active = scope.sub.text
        own = bodies[sub.id]
        subject = scope.sub.subject
        # 검색기에는 정책 판단용 sub.text 및 request_quote를 수정하지 않고
        # 실제 원문에서 나온 구체 항목에 우선권을 준다.
        facets = [
            a.request_quote
            for a in plan.atoms
            if a.subquestion_id == sub.id and a.kind == "facet" and a.request_quote in active
        ]
        missing_facets = [facet for facet in facets if _missing_terms(facet, own)]
        missing = _missing_terms(active, own)
        # 원문 순서를 유지한다. 키워드는 실제 원문에서 추출한 것만 사용.
        missing_words = sorted(missing, key=lambda term: (active.casefold().find(term), term))
        prefix = "" if subject == "general" else subject
        fresh = [f"{prefix} {facet}" for facet in [*missing_facets, *facets]]
        if missing_words:
            fresh.append(f"{prefix} {' '.join(missing_words)}")
        fresh.extend([active, topics.expansion(active), f"{prefix} {active}"])
        # 기존 상위 질의 반복보다 새 세부 질의를 우선. 검색기의 3개 cap에 맞춤.
        old = {" ".join(check.mask(q).split()) for q in [sub.text, *sub.queries]}
        queries = []
        fallback = []
        for raw in fresh:
            q = " ".join(check.mask(raw).split())[:300]
            if not q or q in queries or q in fallback:
                continue
            (fallback if q in old else queries).append(q)
        selected.append(sub.model_copy(update={"queries": [*queries, *fallback][:3]}, deep=True))
    return plan.model_copy(
        update={
            "subquestions": selected,
            "queries": list(dict.fromkeys(q for sub in selected for q in sub.queries)),
        },
        deep=True,
    )
