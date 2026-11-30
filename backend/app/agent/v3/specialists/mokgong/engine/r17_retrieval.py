"""R17 검색: 활성 요구별 질의 다양화와 실제 후보의 관련성·배분 개선.

적격성, 원문 조건, provenance는 기존 검색/검증 경계에서 결정한다.
여기서 계산하는 모든 점수는 순위용 신호이며 의미 함의 판정이 아니다.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

from app.agent.v3 import check

from .. import topics
from . import generation, r16_retrieval, requirements, validation
from .evidence import goal_set, meaningful_grams, requirement_scope, support_for
from .index import MokgongIndex
from .schemas import EvidenceMatch, SearchResult

# 범용 검색 용어. 적용 조건이나 생성할 정답을 만들지 않는다.
_GOAL_TERMS = {
    "price": "견적 비용 산정 범위 구성 포함 별도 자재 인력 수량",
    "prep": "확인 점검 실측 치수 규격 위치 간섭",
    "order": "순서 협의 도면 배치 작업 전후 마감",
    "choose": "비교 차이 선택 장단점 적용 조건",
    "defect": "원인 조사 상태 점검 보수 재발",
    "safety": "안전 성능 기준 확인 증빙 자료 적용 범위",
    "legal": "적용 기준 확인 서류 인정 증빙",
    "material": "제품 사양 재질 등급 성능 조건",
    "method": "설치 시공 공법 바탕 조건 작업 범위",
    "period": "공정 일정 기간 작업 범위 조건",
    "meaning": "정의 용어 종류 구성",
    "diy": "작업 범위 조건 도구 주의",
}
_SPACE = re.compile(r"\s+")
_GENERIC = frozenset(
    {
        "공사",
        "작업",
        "확인",
        "사항",
        "조건",
        "업체",
        "고객",
        "목수",
        "시공",
        "현장",
        "관련",
        "먼저",
        "정확",
        "일반",
        "하려",
        "하려고",
        "할까",
        "달라",
        "달라고",
        "있어요",
        "합니다",
        "됩니다",
        "하고",
        "같이",
        "함께",
    }
)

# 질의 확장에만 쓰는 정보 목적/증상 어휘. 어떤 출처를 적격으로 만드는
# 조건이 아니며 모델의 광범위한 intent와 실제 문의가 어긋날 때도 사용한다.
_FOCUSES = (
    (r"견적|총액|비용|가격|금액|단가", "견적 금액 자재비 인건비 인력 범위 포함 별도 수량 산정"),
    (
        r"치수|실측|재야|재는|측정|규격|사이즈|주문",
        "치수 실측 규격 폭 높이 두께 간격 여유 개폐 방향 철물",
    ),
    (
        r"결로|누수|곰팡이|물방울|물자국|습기|젖|물기|물이\s*고",
        "결로 누수 습기 원인 표면 온도 열교 물기 건조",
    ),
    (r"서류|증빙|인정|시험성적|인증|증명", "서류 성능 증빙 인정 시험성적서 구성 적용 조건"),
    (r"도면|마감\s*전|닫기\s*전|협의|배관|배선|설비", "도면 배관 배선 설비 위치 보강 협의 마감"),
    (r"무거운|하중|지지|보강|고정", "하중 지지 구조 보강 고정 무게"),
    (r"상태|휨|흔들|뒤틀|견고|손상|부식|파손", "상태 수직 수평 흔들림 뒤틀림 손상 견고 보수"),
    (r"비교|차이|장단점", "비교 차이 방식 공간 간섭 구조 조건"),
)


def _focuses(text):
    clauses = [c.strip() for c in re.split(r"[.!?。？;\n]", text) if c.strip()]
    latest = clauses[-1] if clauses else text
    # 마지막 문의의 명시적 목적을 우선한다. 앞의 상태·증상도
    # 마지막 절에 목적 어휘가 없을 때 조회 신호로 보존한다.
    hits = [words for cue, words in _FOCUSES if re.search(cue, latest)]
    return hits or [words for cue, words in _FOCUSES if re.search(cue, text)]


def _clean(text):
    return _SPACE.sub(" ", check.mask(text)).strip()[:300]


def _ordered_terms(text):
    terms = requirements._request_terms(text) - _GENERIC
    return sorted(terms, key=lambda term: (text.casefold().find(term), term))


def _facets(plan, sub, scope):
    return list(
        dict.fromkeys(
            a.request_quote
            for a in getattr(plan, "atoms", ())
            if a.subquestion_id == sub.id
            and a.kind == "facet"
            and a.request_quote in scope.sub.text
        )
    )


def _labels(text):
    """실제 문구에서 감지한 대상만 사용. 검색용 표준 명칭을 사실로 승격하지 않는다."""
    found = []
    for topic in topics.TOPICS:
        if topic.name in topics.CONTEXT_TOPICS:
            continue
        for hit in topic.pattern.finditer(text):
            label = hit.group().strip()
            if 2 <= len(label) <= 30:
                found.append((hit.start(), -len(label), label))
    labels = []
    for _, _, value in sorted(found):
        if not any(value in old for old in labels):
            labels.append(value)
    return labels[:6]


def query_plan(plan, *, second=False, targets=frozenset(), matches=()):
    """전체 정책 문맥과 모든 ID/anchor를 보존하며 queries 필드만 수정한다."""
    subs = []
    for sub in plan.subquestions:
        scope = requirement_scope(sub, plan)
        if scope is None:
            subs.append(sub.model_copy(update={"queries": []}, deep=True))
            continue
        active = scope.sub.text
        # 상태 분석에서 이미 승인된 재서술은 검색 관련성에만 쓰며 적용 조건에는 쓰지 않는다.
        terms = _ordered_terms(sub.text)
        labels = _labels(active) or _labels(sub.text)
        core = " ".join(dict.fromkeys([*labels, *terms[:8]]))
        goal = " ".join(_focuses(sub.text)) or _GOAL_TERMS.get(sub.intent, "")
        facets = _facets(plan, sub, scope)
        compact = _clean(core)
        contextual = _clean(f"{' '.join(labels) or ' '.join(terms[:4])} {goal}")
        distinct_facets = [_clean(f"{facet} {goal}") for facet in facets]
        old = [_clean(q) for q in [sub.text, *sub.queries]]
        if second and sub.id in targets:
            own = [
                validation.evidence_text(m.evidence) for m in matches if sub.id in m.subquestion_ids
            ]
            joined = _SPACE.sub("", " ".join(own)).casefold()
            missing = [term for term in terms if _SPACE.sub("", term) not in joined]
            missing_facets = [
                _clean(f"{facet} {goal}")
                for facet in facets
                if any(t not in joined for t in _ordered_terms(facet))
            ]
            fresh = [
                *missing_facets,
                _clean(f"{' '.join(missing[:6])} {goal}"),
                contextual,
                *distinct_facets,
                compact,
            ]
        else:
            fresh = [contextual, *distinct_facets[:2], compact]
        # 선택한 세 가지의 목적을 분리: 짧은 대상/요청, 원문 facet, 상담 목적.
        # 기존 검색기는 sub.text와 자체 확장을 별도로 유지한다.
        candidates = []
        for q in [*fresh, *old[1:]]:
            q = _clean(q)
            if q and q != old[0] and q not in candidates:
                candidates.append(q)
        subs.append(sub.model_copy(update={"queries": candidates[:3]}, deep=True))
    return plan.model_copy(
        update={
            "subquestions": subs,
            "queries": list(dict.fromkeys(q for s in subs for q in s.queries)),
        },
        deep=True,
    )


def _grams(text):
    # 짧은 조사/서술어 위주의 일치 신호를 줄이고 실제 출처 본문만 평가.
    return {g for g in meaningful_grams(text) if len(g) > 1}


def _signal(kb, text, body):
    """IDF 가중 어휘 일치율. 의미 적합성이나 조건 충족으로 해석 금지."""
    wanted, have = _grams(text), _grams(body)
    if not wanted:
        return 0.0
    lexical = getattr(kb, "lexical", None)
    n = getattr(lexical, "n", 0)
    df = getattr(lexical, "df", {})
    weights = {g: math.log1p((n + 1) / (df.get(g, 0) + 1)) if n else 1.0 for g in wanted}
    return sum(weights[g] for g in wanted & have) / sum(weights.values())


def _purpose_signal(words, body):
    # 긴 원문에서는 우연한 bigram 겹침이 누적된다. 실제 목적 용어
    # 최소 한 개의 온전한 표기가 있는지 별도 우선순위로 사용한다.
    flat = _SPACE.sub("", body).casefold()
    terms = list(dict.fromkeys(words.casefold().split()))
    hit = sum(term in flat for term in terms)
    return min(1.0, hit / 3)


def _features(kb, plan, sub, match):
    body = validation.evidence_text(match.evidence)
    scope = requirement_scope(sub, plan)
    if scope is None:
        return 0.0, frozenset()
    text = sub.text
    labels = _labels(scope.sub.text) or _labels(text)
    terms = " ".join(_ordered_terms(text))
    requested = set(topics.topics(text)) - topics.CONTEXT_TOPICS
    offered = set(topics.topics(body)) - topics.CONTEXT_TOPICS
    subject_fit = len(requested & offered) / max(1, len(requested))
    goals = goal_set(sub)
    intent_fit = float(bool(goals & set(topics.goals(body))))
    purpose = _GOAL_TERMS.get(sub.intent, "")
    specific = _focuses(text)
    facets = _facets(plan, sub, scope)
    covered = frozenset(
        i
        for i, facet in enumerate(facets)
        if _signal(kb, " ".join(_ordered_terms(facet)) or facet, body) >= 0.30
    )
    focus = _signal(kb, " ".join(labels) or terms, body)
    literal = _signal(kb, terms or text, body)
    goal_fit = _signal(kb, purpose, body)
    # 원문 주제/요청 어휘를 모두 반영. 낮은 후보는 삭제하지 않고 순위만 낮춘다.
    if specific:
        # 여러 목적이면 각 목적의 신호를 별도로 계산하고 한쪽의
        # 일반어가 다른 목적을 완전히 가리지 못하게 한다.
        purpose_fit = sum(_purpose_signal(words, body) for words in specific) / len(specific)
        quality = (
            0.18 * literal
            + 0.14 * focus
            + 0.10 * subject_fit
            + 0.55 * purpose_fit
            + 0.03 * goal_fit
        )
    else:
        quality = (
            0.31 * literal + 0.23 * focus + 0.17 * subject_fit + 0.19 * goal_fit + 0.10 * intent_fit
        )
    return quality, covered


def _eligible(kb, plan, matches):
    """_Run canonical 결과를 원본 전체 정책 문맥에서 다시 확인."""
    canonical, issues = validation.canonical_matches(
        SearchResult(matches=list(matches), mode="r17"), kb, plan, max(1, len(matches))
    )
    by_id = {s.id: s for s in plan.subquestions}
    scoped = generation.search_plan(plan)
    masked_subs = {s.id: s for s in scoped.subquestions}
    out = []
    for m in canonical:
        ids = []
        support = m.support
        for sid in m.subquestion_ids:
            if sid not in by_id or requirement_scope(by_id[sid], plan) is None:
                continue
            if isinstance(kb, MokgongIndex):
                record = kb.records.get(m.evidence.id)
                actual_support = (
                    support_for(record, masked_subs[sid], scoped)
                    if record is not None and sid in masked_subs
                    else None
                )
                if actual_support not in {"direct", "conditional"}:
                    continue
                if actual_support == "conditional":
                    support = "conditional"
            ids.append(sid)
        if ids:
            out.append(m.model_copy(update={"subquestion_ids": ids, "support": support}, deep=True))
    return out, issues


def rank_candidates(kb, plan, batches, limit):
    """반환된 실제 후보만 합친다. 독립 귀속·조건을 보존하고 희소 요구 우선 배분."""
    pool = {}
    positions = defaultdict(dict)
    issues = []
    for batch in batches:
        eligible, found = _eligible(kb, plan, batch)
        issues.extend(found)
        for rank, m in enumerate(eligible):
            eid = m.evidence.id
            observed_ids = tuple(m.subquestion_ids)
            old = pool.get(eid)
            if old is not None and old.evidence != m.evidence:
                issues.append("r17_evidence_identity_conflict")
                continue
            if old is not None:
                m = old.model_copy(
                    update={
                        "subquestion_ids": list(
                            dict.fromkeys([*old.subquestion_ids, *m.subquestion_ids])
                        ),
                        "support": "conditional"
                        if "conditional" in {old.support, m.support}
                        else "direct",
                        "score": max(old.score, m.score),
                    },
                    deep=True,
                )
            pool[eid] = m
            # _eligible preserves the original order when within the search cap.
            for sid in observed_ids:
                positions[sid][eid] = min(rank, positions[sid].get(eid, rank))

    scores = {}
    facets = {}
    for sub in plan.subquestions:
        for eid, m in pool.items():
            if sub.id not in m.subquestion_ids:
                continue
            q, cover = _features(kb, plan, sub, m)
            rank = positions[sub.id].get(eid, limit)
            scores[sub.id, eid] = q + 0.15 / (1 + rank / 3)
            facets[sub.id, eid] = cover

    groups = {}
    for eid, m in pool.items():
        rec = kb.records.get(eid) if isinstance(kb, MokgongIndex) else None
        groups[eid] = rec.duplicate_group or eid if rec is not None else eid
    candidates = {s.id: [eid for eid in pool if (s.id, eid) in scores] for s in plan.subquestions}
    order = sorted(candidates, key=lambda sid: (len({groups[eid] for eid in candidates[sid]}), sid))
    selected = {}
    group_owner = {}
    own_count = defaultdict(int)
    own_facets = defaultdict(set)
    documents = defaultdict(set)

    def add(eid):
        m = pool[eid]
        selected[eid] = m
        group_owner[groups[eid]] = eid
        for sid in m.subquestion_ids:
            own_count[sid] += 1
            own_facets[sid].update(facets[sid, eid])
            documents[sid].add(m.evidence.doc_id)

    def pick(sid):
        available = [
            eid for eid in candidates[sid] if eid not in selected and groups[eid] not in group_owner
        ]
        if not available:
            return False

        def priority(eid):
            novelty = len(facets[sid, eid] - own_facets[sid])
            doc = pool[eid].evidence.doc_id
            return (
                scores[sid, eid]
                + min(0.12, novelty * 0.06)
                + (0.025 if doc not in documents[sid] else 0),
                eid,
            )

        chosen = max(available, key=priority)
        add(chosen)
        return True

    # 첫 1개는 실제로 부족한 요구를 우선. 그 뒤 요구별 순환 배분.
    for sid in order:
        if len(selected) >= limit:
            break
        if not own_count[sid]:
            pick(sid)
    while len(selected) < limit:
        progress = False
        for sid in sorted(order, key=lambda key: own_count[key]):
            if len(selected) >= limit:
                break
            progress = pick(sid) or progress
        if not progress:
            break
    return list(selected.values()), list(dict.fromkeys(issues))


def _targets(kb, plan, matches, unresolved):
    targets = r16_retrieval.retrieval_gaps(plan, matches, unresolved)
    for sub in plan.subquestions:
        if requirement_scope(sub, plan) is None:
            targets.discard(sub.id)
            continue
        own = [m for m in matches if sub.id in m.subquestion_ids]
        specific = _focuses(sub.text)
        purpose_gap = any(
            max(
                (_purpose_signal(words, validation.evidence_text(m.evidence)) for m in own[:5]),
                default=0,
            )
            < 0.34
            for words in specific
        )
        if (
            len(own) < 2
            or purpose_gap
            or max((_features(kb, plan, sub, m)[0] for m in own), default=0) < 0.32
        ):
            targets.add(sub.id)
    return targets


async def retrieve(run, plan) -> list[EvidenceMatch]:
    """최대 검색 2회. 첫 hybrid+rule rerank, 부족시 lexical 질의만 추가."""
    if not plan.subquestions or run.search_left <= 0:
        return []
    old_mode = run.mode
    limit = min(12, run.options.evidence_limit)
    try:
        run.mode = "rerank"
        first, unresolved = await run.search(query_plan(plan))
        ranked, issues = rank_candidates(run.kb, plan, [first], limit)
        run.trace.validation_issues.extend(issues)
        gaps = _targets(run.kb, plan, ranked, unresolved)
        if gaps and run.search_left and not run.trace.api_failed:
            # 원문 전체 정책 문맥 유지. 두 번째 검색은 유료 임베딩을 요구하지 않는다.
            run.mode = "bm25"
            second, _ = await run.search(
                query_plan(plan, second=True, targets=gaps, matches=ranked)
            )
            merged, issues = rank_candidates(run.kb, plan, [first, second], limit)
            run.trace.validation_issues.extend(issues)
            run.trace.warnings.append("r17_lexical_gap_search")
            ranked = merged
        return ranked
    finally:
        run.mode = old_mode
