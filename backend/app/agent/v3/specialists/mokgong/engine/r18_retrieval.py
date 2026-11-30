"""R18 검색: 실제 질문 목적과 여러 근거 측면을 우선 배분한다.

검색 신호는 의미 함의나 현장 적용 승인에 사용하지 않는다.
"""

from __future__ import annotations

from collections import defaultdict

from .. import topics
from . import generation, r16_retrieval, r17_retrieval, validation
from .question_plan import requirement_scope
from .schemas import EvidenceMatch, SearchResult


def _purpose_groups(sub, active, plan=None):
    # 문의 목적을 먼저, 실제 원문에 있는 개별 대상은 별도 그룹으로 둔다.
    # 모델의 확장 질의에만 있는 표기는 새로운 측면/적용 조건이 아니다.
    if getattr(plan, "question_frame_projection", False):
        purpose = r17_retrieval._GOAL_TERMS.get(sub.intent, "")
        return [purpose] if purpose else []
    groups = r17_retrieval._focuses(sub.text)
    if not groups:
        purpose = r17_retrieval._GOAL_TERMS.get(sub.intent, "")
        groups = [purpose] if purpose else []
    return list(dict.fromkeys(groups))


def _facets(plan, sub, scope):
    """원문 atom, 실제 대상, 목적을 독립 검색 신호로 사용."""
    active = scope.sub.text
    facets = [("facet", s) for s in r17_retrieval._facets(plan, sub, scope)]
    facets.extend(("purpose", s) for s in _purpose_groups(sub, active, plan))
    # 주된 대상의 표준 별칭은 검색만을 위한 힌트다. 배경 부위의 명사나
    # 위험 분류 자체를 별개의 요구로 부풀리지 않는다.
    if sub.subject in topics.BY_TOPIC and sub.subject not in topics.CONTEXT_TOPICS:
        facets.append(("subject", topics.BY_TOPIC[sub.subject].aliases))
    return list(dict.fromkeys(facets))


def query_plan(plan, *, second=False, targets=frozenset(), matches=()):
    """원문·의도·조건·위험을 변경하지 않고 제한된 검색어를 배분한다."""
    subs = []
    for sub in plan.subquestions:
        scope = requirement_scope(sub, plan)
        if scope is None:
            subs.append(sub.model_copy(update={"queries": []}, deep=True))
            continue
        active = scope.sub.text
        facets = _facets(plan, sub, scope)
        labels = r17_retrieval._labels(active)
        primary = (
            topics.BY_TOPIC[sub.subject].aliases
            if sub.subject in topics.BY_TOPIC and sub.subject not in topics.CONTEXT_TOPICS
            else " ".join(labels[:3])
        )
        purposes = _purpose_groups(sub, active, plan)
        old = [r17_retrieval._clean(q) for q in sub.queries]
        own = [validation.evidence_text(m.evidence) for m in matches if sub.id in m.subquestion_ids]
        missing = [
            text
            for kind, text in facets
            if kind != "subject" and not any(_facet_hit(kind, text, body) for body in own)
        ]
        focused = [r17_retrieval._clean(f"{primary} {words}") for words in purposes]
        split = [
            r17_retrieval._clean(f"{facet} {' '.join(purposes[:1])}")
            for kind, facet in facets
            if kind == "facet"
        ]
        # 검증된 모델 질의는 주된 정보 목적을 명시하고 있으므로 보존한다.
        # 위험 키워드에서 얻은 광범위 동의어로 전부 대체하지 않는다.
        # 두 번째는 누락 측면과 다른 어휘의 lexical 조회에 집중한다.
        if second and sub.id in targets:
            ordered = [
                *(r17_retrieval._clean(f"{primary} {x}") for x in missing),
                *split,
                *focused,
                *old,
            ]
        else:
            ordered = [*old[1:2], *split, *focused, *old]
        queries = [q for q in dict.fromkeys(ordered) if q and q != r17_retrieval._clean(sub.text)][
            :3
        ]
        subs.append(sub.model_copy(update={"queries": queries}, deep=True))
    return plan.model_copy(
        update={
            "subquestions": subs,
            "queries": list(dict.fromkeys(q for s in subs for q in s.queries)),
        },
        deep=True,
    )


def _facet_hit(kind, text, body):
    if kind == "facet":
        terms = r17_retrieval._ordered_terms(text)
        flat = r17_retrieval._SPACE.sub("", body).casefold()
        hits = sum(term in flat for term in terms)
        return bool(terms and hits >= min(2, len(terms)) and hits / len(terms) >= 0.40)
    return r17_retrieval._purpose_signal(text, body) >= (0.34 if kind == "purpose" else 0.33)


def _eligible(kb, plan, matches):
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
            if sub is None or requirement_scope(sub, masked) is None:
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


def _features(kb, plan, sub, match):
    scope = requirement_scope(sub, plan)
    if scope is None:
        return 0.0, frozenset()
    body = validation.evidence_text(match.evidence)
    base = getattr(kb, "base", kb)
    quality, _ = r17_retrieval._features(base, plan, sub, match)
    groups = _facets(plan, sub, scope)
    hits = frozenset((kind, text) for kind, text in groups if _facet_hit(kind, text, body))
    # 대상 적합성과 직접 문의 목적 신호를 분리한다. 단순 배경 명사
    # 일치가 목적에 직접 답하는 자료의 순위를 압도하지 않도록 한다.
    primary = topics.BY_TOPIC.get(sub.subject)
    subject_signal = r17_retrieval._purpose_signal(primary.aliases, body) if primary else 0.0
    purposes = _purpose_groups(sub, scope.sub.text, plan)
    purpose_signal = max((r17_retrieval._purpose_signal(p, body) for p in purposes), default=0.0)
    return 0.65 * quality + 0.20 * purpose_signal + 0.15 * subject_signal, hits


def rank_candidates(kb, plan, batches, limit):
    """유효 후보 안에서 직접 관련성과 실제 측면·본문 다양성을 함께 확보."""
    pool = {}
    issues = []
    positions = defaultdict(dict)
    for batch in batches:
        eligible, found = _eligible(kb, plan, batch)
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
            quality, hits = _features(kb, plan, sub, pool[eid])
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
            body_terms = r17_retrieval._grams(validation.evidence_text(pool[eid].evidence))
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
            words[owner].update(r17_retrieval._grams(validation.evidence_text(m.evidence)))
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


def _targets(kb, plan, matches, unresolved):
    gaps = r16_retrieval.retrieval_gaps(plan, matches, unresolved)
    for sub in plan.subquestions:
        scope = requirement_scope(sub, plan)
        if scope is None:
            gaps.discard(sub.id)
            continue
        own = [m for m in matches if sub.id in m.subquestion_ids]
        hits = set().union(*(_features(kb, plan, sub, m)[1] for m in own))
        required = {(kind, text) for kind, text in _facets(plan, sub, scope) if kind != "subject"}
        if len(own) < 2 or required - hits:
            gaps.add(sub.id)
    return gaps


async def retrieve(run, plan) -> list[EvidenceMatch]:
    """최대 2회, 두 번째는 추가 임베딩 없이 BM25. 적격 결과 최대 12개."""
    if not plan.subquestions or run.search_left <= 0 or run.trace.api_failed:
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
            run.mode = "bm25"
            second, _ = await run.search(
                query_plan(plan, second=True, targets=gaps, matches=ranked)
            )
            ranked, issues = rank_candidates(run.kb, plan, [first, second], limit)
            run.trace.validation_issues.extend(issues)
            run.trace.warnings.append("r18_lexical_gap_search")
        return ranked
    finally:
        run.mode = old_mode
