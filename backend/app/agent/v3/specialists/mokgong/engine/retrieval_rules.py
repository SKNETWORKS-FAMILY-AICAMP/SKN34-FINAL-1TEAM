"""목공 검색의 근거 공백, 질의 구성, 후보 배분 규칙."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable

from app.agent.v3 import check

from .. import topics
from . import generation, requirements, validation
from .evidence import goal_set, meaningful_grams, requirement_scope, support_for
from .index import MokgongIndex
from .question_plan import requirement_scope as r18_requirement_scope
from .r15_requirements import R15Plan
from .schemas import EvidenceMatch, SearchResult

# R16: 원문 근거의 공백을 찾아 재검색 대상을 좁힌다.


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


# R17: 활성 요구별 질의 구성과 후보 관련성·배분.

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
    targets = retrieval_gaps(plan, matches, unresolved)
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


# R18: 질문 목적과 근거 측면을 반영한 질의·후보 배분.


def _purpose_groups(sub, active, plan=None):
    # 문의 목적을 먼저, 실제 원문에 있는 개별 대상은 별도 그룹으로 둔다.
    # 모델의 확장 질의에만 있는 표기는 새로운 측면/적용 조건이 아니다.
    if getattr(plan, "question_frame_projection", False):
        purpose = _GOAL_TERMS.get(sub.intent, "")
        return [purpose] if purpose else []
    groups = _focuses(sub.text)
    if not groups:
        purpose = _GOAL_TERMS.get(sub.intent, "")
        groups = [purpose] if purpose else []
    return list(dict.fromkeys(groups))


def r18_facets(plan, sub, scope):
    """원문 atom, 실제 대상, 목적을 독립 검색 신호로 사용."""
    active = scope.sub.text
    facets = [("facet", s) for s in _facets(plan, sub, scope)]
    facets.extend(("purpose", s) for s in _purpose_groups(sub, active, plan))
    # 주된 대상의 표준 별칭은 검색만을 위한 힌트다. 배경 부위의 명사나
    # 위험 분류 자체를 별개의 요구로 부풀리지 않는다.
    if sub.subject in topics.BY_TOPIC and sub.subject not in topics.CONTEXT_TOPICS:
        facets.append(("subject", topics.BY_TOPIC[sub.subject].aliases))
    return list(dict.fromkeys(facets))


def r18_query_plan(plan, *, second=False, targets=frozenset(), matches=()):
    """원문·의도·조건·위험을 변경하지 않고 제한된 검색어를 배분한다."""
    subs = []
    for sub in plan.subquestions:
        scope = r18_requirement_scope(sub, plan)
        if scope is None:
            subs.append(sub.model_copy(update={"queries": []}, deep=True))
            continue
        active = scope.sub.text
        facets = r18_facets(plan, sub, scope)
        labels = _labels(active)
        primary = (
            topics.BY_TOPIC[sub.subject].aliases
            if sub.subject in topics.BY_TOPIC and sub.subject not in topics.CONTEXT_TOPICS
            else " ".join(labels[:3])
        )
        purposes = _purpose_groups(sub, active, plan)
        old = [_clean(q) for q in sub.queries]
        own = [validation.evidence_text(m.evidence) for m in matches if sub.id in m.subquestion_ids]
        missing = [
            text
            for kind, text in facets
            if kind != "subject" and not any(r18_facet_hit(kind, text, body) for body in own)
        ]
        focused = [_clean(f"{primary} {words}") for words in purposes]
        split = [
            _clean(f"{facet} {' '.join(purposes[:1])}") for kind, facet in facets if kind == "facet"
        ]
        # 검증된 모델 질의는 주된 정보 목적을 명시하고 있으므로 보존한다.
        # 위험 키워드에서 얻은 광범위 동의어로 전부 대체하지 않는다.
        # 두 번째는 누락 측면과 다른 어휘의 lexical 조회에 집중한다.
        if second and sub.id in targets:
            ordered = [
                *(_clean(f"{primary} {x}") for x in missing),
                *split,
                *focused,
                *old,
            ]
        else:
            ordered = [*old[1:2], *split, *focused, *old]
        queries = [q for q in dict.fromkeys(ordered) if q and q != _clean(sub.text)][:3]
        subs.append(sub.model_copy(update={"queries": queries}, deep=True))
    return plan.model_copy(
        update={
            "subquestions": subs,
            "queries": list(dict.fromkeys(q for s in subs for q in s.queries)),
        },
        deep=True,
    )


def r18_facet_hit(kind, text, body):
    if kind == "facet":
        terms = _ordered_terms(text)
        flat = _SPACE.sub("", body).casefold()
        hits = sum(term in flat for term in terms)
        return bool(terms and hits >= min(2, len(terms)) and hits / len(terms) >= 0.40)
    return _purpose_signal(text, body) >= (0.34 if kind == "purpose" else 0.33)


def r18_eligible(kb, plan, matches):
    """모든 후보의 실제 identity/인용 가능 상태와 각 귀속의 정책을 확인."""
    from . import r18_knowledge

    valid, issues = validation.canonical_matches(
        SearchResult(matches=list(matches), mode="r18"),
        kb,
        plan,
        max(1, len(matches)),
    )
    masked = generation.search_plan(plan)
    by_sid = {s.id: s for s in masked.subquestions}
    out = []
    for m in valid:
        record = kb.records.get(m.evidence.id)
        if record is None:
            issues.append("r18_missing_record")
            continue
        ids = []
        support = m.support
        for sid in m.subquestion_ids:
            sub = by_sid.get(sid)
            if sub is None or r18_requirement_scope(sub, masked) is None:
                continue
            actual = r18_knowledge.support_for(record, sub, masked)
            if actual not in {"direct", "conditional"}:
                issues.append("r18_policy_ineligible")
                continue
            if actual == "conditional":
                support = "conditional"
            ids.append(sid)
        if ids:
            out.append(m.model_copy(update={"subquestion_ids": ids, "support": support}, deep=True))
    return out, issues


def r18_features(kb, plan, sub, match):
    scope = r18_requirement_scope(sub, plan)
    if scope is None:
        return 0.0, frozenset()
    body = validation.evidence_text(match.evidence)
    base = getattr(kb, "base", kb)
    quality, _ = _features(base, plan, sub, match)
    groups = r18_facets(plan, sub, scope)
    hits = frozenset((kind, text) for kind, text in groups if r18_facet_hit(kind, text, body))
    # 대상 적합성과 직접 문의 목적 신호를 분리한다. 단순 배경 명사
    # 일치가 목적에 직접 답하는 자료의 순위를 압도하지 않도록 한다.
    primary = topics.BY_TOPIC.get(sub.subject)
    subject_signal = _purpose_signal(primary.aliases, body) if primary else 0.0
    purposes = _purpose_groups(sub, scope.sub.text, plan)
    purpose_signal = max((_purpose_signal(p, body) for p in purposes), default=0.0)
    return 0.65 * quality + 0.20 * purpose_signal + 0.15 * subject_signal, hits


def r18_rank_candidates(kb, plan, batches, limit):
    """유효 후보 안에서 직접 관련성과 실제 측면·본문 다양성을 함께 확보."""
    pool = {}
    issues = []
    positions = defaultdict(dict)
    for batch in batches:
        eligible, found = r18_eligible(kb, plan, batch)
        issues.extend(found)
        for rank, m in enumerate(eligible):
            eid = m.evidence.id
            observed = tuple(m.subquestion_ids)
            old = pool.get(eid)
            if old is not None:
                if old.evidence != m.evidence:
                    issues.append("r18_evidence_identity_conflict")
                    continue
                m = old.model_copy(
                    update={
                        "subquestion_ids": list(dict.fromkeys([*old.subquestion_ids, *observed])),
                        "support": "conditional"
                        if "conditional" in {old.support, m.support}
                        else "direct",
                        "score": max(old.score, m.score),
                    }
                )
            pool[eid] = m
            for sid in observed:
                positions[sid][eid] = min(rank, positions[sid].get(eid, rank))
    by_sid = {}
    features = {}
    groups = {}
    for eid, m in pool.items():
        record = kb.records[eid]
        groups[eid] = record.duplicate_group or eid
    for sub in plan.subquestions:
        sid = sub.id
        by_sid[sid] = [eid for eid, m in pool.items() if sid in m.subquestion_ids]
        for eid in by_sid[sid]:
            quality, hits = r18_features(kb, plan, sub, pool[eid])
            features[sid, eid] = (quality + 0.10 / (1 + positions[sid][eid] / 3), hits)

    selected = {}
    occupied = set()
    used = defaultdict(set)
    facets = defaultdict(set)
    cards = defaultdict(set)
    words = defaultdict(set)
    order = sorted(by_sid, key=lambda sid: (len({groups[e] for e in by_sid[sid]}), sid))

    def card_key(eid):
        record = kb.records[eid]
        return record.card_id or pool[eid].evidence.doc_id

    def pick(sid):
        choices = [
            eid for eid in by_sid[sid] if eid not in selected and groups[eid] not in occupied
        ]
        if not choices:
            return False
        best = max(features[sid, e][0] for e in choices)

        def priority(eid):
            quality, hits = features[sid, eid]
            # 다양한 후보에 점수를 주되, 명백히 관련성이 낮은 후보를
            # 다양성만으로 상위에 올리지 않는다.
            if quality < best * 0.60:
                return quality, eid
            novelty = hits - facets[sid]
            gain = sum(0.10 if kind == "facet" else 0.06 for kind, _ in novelty)
            body_terms = _grams(validation.evidence_text(pool[eid].evidence))
            new_terms = len(body_terms - words[sid]) / max(1, len(body_terms))
            return (
                quality
                + min(0.22, gain)
                + (0.05 if card_key(eid) not in cards[sid] else 0)
                + 0.04 * new_terms,
                eid,
            )

        eid = max(choices, key=priority)
        m = pool[eid]
        selected[eid] = m
        occupied.add(groups[eid])
        for owner in m.subquestion_ids:
            used[owner].add(eid)
            facets[owner].update(features[owner, eid][1])
            cards[owner].add(card_key(eid))
            words[owner].update(_grams(validation.evidence_text(m.evidence)))
        return True

    # 희소 요구의 최소 유효 근거 확보, 이후 부족한 요구부터 순환한다.
    for sid in order:
        if len(selected) >= limit:
            break
        if not used[sid]:
            pick(sid)
    while len(selected) < limit:
        progressed = False
        for sid in sorted(order, key=lambda x: len(used[x])):
            if len(selected) >= limit:
                break
            progressed |= pick(sid)
        if not progressed:
            break
    return list(selected.values()), list(dict.fromkeys(issues))


def r18_targets(kb, plan, matches, unresolved):
    gaps = retrieval_gaps(plan, matches, unresolved)
    for sub in plan.subquestions:
        scope = r18_requirement_scope(sub, plan)
        if scope is None:
            gaps.discard(sub.id)
            continue
        own = [m for m in matches if sub.id in m.subquestion_ids]
        hits = set().union(*(r18_features(kb, plan, sub, m)[1] for m in own))
        required = {
            (kind, text) for kind, text in r18_facets(plan, sub, scope) if kind != "subject"
        }
        if len(own) < 2 or required - hits:
            gaps.add(sub.id)
    return gaps


async def r18_retrieve(run, plan) -> list[EvidenceMatch]:
    """최대 2회, 두 번째는 추가 임베딩 없이 BM25. 적격 결과 최대 12개."""
    if not plan.subquestions or run.search_left <= 0 or run.trace.api_failed:
        return []
    old_mode = run.mode
    limit = min(12, run.options.evidence_limit)
    try:
        run.mode = "rerank"
        first, unresolved = await run.search(r18_query_plan(plan))
        ranked, issues = r18_rank_candidates(run.kb, plan, [first], limit)
        run.trace.validation_issues.extend(issues)
        gaps = r18_targets(run.kb, plan, ranked, unresolved)
        if gaps and run.search_left and not run.trace.api_failed:
            run.mode = "bm25"
            second, _ = await run.search(
                r18_query_plan(plan, second=True, targets=gaps, matches=ranked)
            )
            ranked, issues = r18_rank_candidates(run.kb, plan, [first, second], limit)
            run.trace.validation_issues.extend(issues)
            run.trace.warnings.append("r18_lexical_gap_search")
        return ranked
    finally:
        run.mode = old_mode
