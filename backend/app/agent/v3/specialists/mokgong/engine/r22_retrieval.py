"""R22 opt-in: widen the *recorded* search observation, then diversify final evidence.

Wiring: RecordingSearch(R22Search(LocalSearch(...)), ...), not outside the
recorder. The R18 overlay remains the authority for its own approved sources.
One delegate call per observation; lexical lanes are local and never embed.
Replay passes the same recorded SearchResults through _Run.search/retrieve.
All ranking signals are lexical heuristics, NOT semantic entailment.
"""

from __future__ import annotations

import asyncio
import importlib
import re
from collections import defaultdict
from dataclasses import dataclass

from app.knowledge import bm25

from .. import topics
from . import generation, r18_knowledge, retrieval_rules, validation
from .evidence import match_for, meaningful_grams, requirement_scope, subject_set
from .schemas import EvidenceMatch, SearchResult

POOL_LIMIT = 30
FINAL_LIMIT = 12
_LANE_LIMIT = 12
_LANE_HITS = 12
query_plan = retrieval_rules.r18_query_plan

# Information roles are generic lexical cues, not source-specific rules.
# A role becomes a retrieval preference only when the active literal asks
# about it (or its already-validated intent indicates it).
_ROLES = (
    (
        "measure",
        r"실측|치수|측정|재야|재는|규격|폭|높이|간격",
        "실측 치수 측정 폭 높이 두께 간격",
        {"prep"},
    ),
    ("condition", r"조건|상태|확인|점검|준비|검토", "조건 상태 확인 점검 검사", {"prep"}),
    ("contrast", r"비교|차이|장단점|구분|선택|각각", "비교 차이 장단점 구분 각각", {"choose"}),
    ("sequence", r"순서|먼저|나중|언제|전후|협의|마감\s*전", "순서 전후 먼저 협의 마감", {"order"}),
    (
        "diagnosis",
        r"원인|증상|왜|하자|결로|누수|불량|손상",
        "원인 증상 조사 진단 손상 재발",
        {"defect"},
    ),
    ("scope", r"범위|포함|별도|제외|항목|구성", "범위 포함 별도 제외 구성 항목", {"price"}),
    (
        "document",
        r"서류|증빙|인정|성적서|인증|증명|기준|도면",
        "서류 증빙 인정 시험성적서 인증 도면 기준",
        {"legal"},
    ),
    ("cost", r"견적|비용|가격|금액|단가|산정", "견적 비용 자재비 인건비 단가 산정", {"price"}),
    (
        "limit",
        r"안전|위험|가능|주의|제한|금지|하중|내화",
        "안전 위험 제한 금지 적용 조건",
        {"safety"},
    ),
    (
        "method",
        r"방법|공법|설치|시공|고정|보수",
        "방법 공법 설치 시공 고정 보수",
        {"method", "diy"},
    ),
    ("material", r"자재|재질|재료|성능|등급|제품", "자재 재질 재료 성능 등급 제품", {"material"}),
    ("duration", r"기간|며칠|몇\s*일|시간|일정", "기간 시간 일정 공정", {"period"}),
)
_ROLES = tuple((name, re.compile(cue), words, intents) for name, cue, words, intents in _ROLES)


def _groups(plan, sub, scope):
    """Only groups grounded in the actual active request, never model queries."""
    active = scope.sub.text
    facets = [
        ("facet", text)
        for text in retrieval_rules._facets(plan, sub, scope)
        if retrieval_rules._ordered_terms(text)
    ]
    subjects = [
        ("subject", name)
        for name in dict.fromkeys(topics.topics(active))
        if name not in topics.CONTEXT_TOPICS and name not in scope.excluded_topics
    ]
    roles = [
        ("role", name)
        for name, cue, _, intents in _ROLES
        if cue.search(active) or sub.intent in intents
    ]
    return tuple(dict.fromkeys([*facets, *subjects, *roles]))


def _role_words(role):
    return next(words for name, _, words, _ in _ROLES if name == role)


def _group_text(kind, value):
    if kind == "subject":
        return topics.BY_TOPIC[value].aliases
    if kind == "role":
        return _role_words(value)
    return value


def _body_hits(groups, body):
    offered = set(topics.topics(body))
    hits = set()
    for kind, value in groups:
        if kind == "subject":
            hit = value in offered
        elif kind == "facet":
            hit = retrieval_rules.r18_facet_hit(kind, value, body)
        else:
            # At least one complete role term, not arbitrary bigram overlap.
            hit = retrieval_rules._purpose_signal(_role_words(value), body) >= 1 / 3
        if hit:
            hits.add((kind, value))
    return frozenset(hits)


def literal_hits(plan, sub, match):
    """Public diagnostic: lexical coverage only, not a grading or proof API."""
    scope = requirement_scope(sub, plan)
    if scope is None:
        return frozenset()
    return _body_hits(_groups(plan, sub, scope), validation.evidence_text(match.evidence))


def _quality(kb, plan, sub, match, groups):
    body = validation.evidence_text(match.evidence)
    scope = requirement_scope(sub, plan)
    if scope is None:
        return 0.0, frozenset()
    old, _ = retrieval_rules.r18_features(kb, plan, sub, match)
    hits = _body_hits(groups, body)
    base = getattr(kb, "base", kb)
    literal = retrieval_rules._signal(base, scope.sub.text, body)
    target = {g for g in groups if g[0] in {"facet", "subject"}}
    target_fit = len(hits & target) / max(1, len(target))
    roles = {g for g in groups if g[0] == "role"}
    role_fit = len(hits & roles) / max(1, len(roles))
    # Do not give free role diversity to unrelated bodies merely mentioning
    # a generic term such as '확인'. Policy eligibility is checked separately.
    if target and not hits & target and literal < 0.20:
        hits = frozenset(g for g in hits if g[0] != "role")
        role_fit = 0.0
    return 0.57 * old + 0.23 * literal + 0.13 * target_fit + 0.07 * role_fit, hits


def _overlay_module(kb):
    """Only the explicitly approved R22Index type can use the new policy.

    Lazy import keeps this module independently usable with the frozen R18
    base before the approved supplemental module is integrated.
    """
    if not hasattr(kb, "prior"):
        return None
    module_name = f"{__package__}.r22_knowledge"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name != module_name:
            raise
        raise TypeError("R22 overlay policy is not available") from exc
    if not isinstance(kb, module.R22Index) or not isinstance(kb.prior, r18_knowledge.R18Index):
        raise TypeError("Unrecognized R22 overlay")
    return module


def _eligible(kb, plan, batch):
    module = _overlay_module(kb)
    if module is None:
        return retrieval_rules.r18_eligible(kb, plan, batch)
    canonical, issues = validation.canonical_matches(
        SearchResult(matches=list(batch), mode="r22"), kb, plan, max(1, len(batch))
    )
    prior = kb.prior
    old, old_issues = retrieval_rules.r18_eligible(
        prior, plan, [m for m in canonical if m.evidence.id in prior.records]
    )
    issues.extend(old_issues)
    allowed = {m.evidence.id: m for m in old}
    masked = generation.search_plan(plan)
    subs = {s.id: s for s in masked.subquestions}
    for m in canonical:
        eid = m.evidence.id
        if eid in prior.records:
            continue
        rec = kb.records.get(eid)
        if rec is None:
            issues.append("r22_missing_record")
            continue
        owners = []
        for sid in m.subquestion_ids:
            sub = subs.get(sid)
            scope = requirement_scope(sub, masked) if sub is not None else None
            # The approved additions are conditional-only. No positive
            # eligibility may be inferred from the expanded query or body.
            if scope is None or module.support_for(rec, sub, masked, scope=scope) != "conditional":
                issues.append("r22_policy_ineligible")
                continue
            owners.append(sid)
        if owners:
            allowed[eid] = m.model_copy(
                update={
                    "subquestion_ids": owners,
                    "support": "conditional",
                },
                deep=True,
            )
    return [allowed[m.evidence.id] for m in canonical if m.evidence.id in allowed], issues


def rank_candidates(kb, plan, batches, limit=FINAL_LIMIT):
    """Deterministic rank of observed canonical IDs only; no search/injection.

    limit may be up to 30 for the observation pool; retrieve always caps at 12.
    Batches are EvidenceMatch lists (same interface as R18).
    """
    if not 1 <= limit <= POOL_LIMIT:
        raise ValueError("R22 candidate limit")
    issues = []
    pool = {}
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
                    issues.append("r22_evidence_identity_conflict")
                    continue
                m = old.model_copy(
                    update={
                        "subquestion_ids": list(dict.fromkeys([*old.subquestion_ids, *observed])),
                        "support": "conditional"
                        if "conditional" in {old.support, m.support}
                        else "direct",
                        "score": max(old.score, m.score),
                    },
                    deep=True,
                )
            pool[eid] = m
            for sid in observed:
                positions[sid][eid] = min(rank, positions[sid].get(eid, rank))

    duplicate = {eid: kb.records[eid].duplicate_group or eid for eid in pool}
    by_sid, features = {}, {}
    body_grams = {
        eid: retrieval_rules._grams(validation.evidence_text(m.evidence)) for eid, m in pool.items()
    }
    for sub in plan.subquestions:
        sid = sub.id
        scope = requirement_scope(sub, plan)
        groups = _groups(plan, sub, scope) if scope else ()
        by_sid[sid] = [eid for eid, m in pool.items() if sid in m.subquestion_ids]
        for eid in by_sid[sid]:
            q, hits = _quality(kb, plan, sub, pool[eid], groups)
            # IDF sums inside legacy features iterate sets. Quantize below
            # meaningful precision so hash-seed-dependent floating point
            # accumulation cannot break otherwise identical rank ties.
            features[sid, eid] = (round(q + 0.07 / (1 + positions[sid][eid] / 5), 12), hits)

    selected, occupied = {}, set()
    used, covered, cards, words, source_roles = (defaultdict(set) for _ in range(5))
    weights = {"facet": 0.15, "subject": 0.10, "role": 0.09}
    order = sorted(by_sid, key=lambda sid: (len({duplicate[e] for e in by_sid[sid]}), sid))

    def card_key(eid):
        return kb.records[eid].card_id or pool[eid].evidence.doc_id

    def source_role(eid):
        item = pool[eid].evidence
        # Diversity of evidence authority/type, not a bonus for a named
        # source or a specific overlay ID. This only breaks close relevance
        # competition and does not confer any eligibility or proof status.
        return (item.source_type, item.authority.rsplit(":", 1)[-1])

    def pick(sid):
        choices = [
            eid for eid in by_sid[sid] if eid not in selected and duplicate[eid] not in occupied
        ]
        if not choices:
            return False
        best = max(features[sid, e][0] for e in choices)

        def priority(eid):
            quality, hits = features[sid, eid]
            if quality < best * 0.65:
                return quality, eid
            new = hits - covered[sid]
            gain = sum(weights[k] for k, _ in new)
            terms = body_grams[eid]
            novelty = len(terms - words[sid]) / max(1, len(terms))
            # Small independent bonuses; never discard a relevant source
            # solely because another claim has the same card or document.
            return (
                round(
                    quality
                    + min(0.28, gain)
                    + 0.04 * (card_key(eid) not in cards[sid])
                    + 0.08 * (source_role(eid) not in source_roles[sid])
                    + 0.04 * novelty,
                    12,
                ),
                eid,
            )

        eid = max(choices, key=priority)
        m = pool[eid]
        selected[eid] = m
        occupied.add(duplicate[eid])
        for owner in m.subquestion_ids:
            used[owner].add(eid)
            covered[owner].update(features[owner, eid][1])
            cards[owner].add(card_key(eid))
            words[owner].update(body_grams[eid])
            source_roles[owner].add(source_role(eid))
        return True

    for sid in order:
        if len(selected) >= limit:
            break
        if not used[sid]:
            pick(sid)
    while len(selected) < limit:
        progress = False
        for sid in sorted(order, key=lambda s: len(used[s])):
            if len(selected) >= limit:
                break
            progress |= pick(sid)
        if not progress:
            break
    return list(selected.values()), list(dict.fromkeys(issues))


def _lexical_lanes(kb, plan):
    """Search the eligible legacy index locally before either output cap.

    New official candidates are handled solely by R18Search. No supplemental
    records are inferred from the base corpus or accepted by name.
    """
    out = []
    for sub in plan.subquestions:
        scope = requirement_scope(sub, plan)
        if scope is None:
            continue
        active = scope.sub.text
        groups = _groups(plan, sub, scope)
        primary = " ".join(retrieval_rules._labels(active)[:3])
        # Alternate literal facets, subjects and requested roles so a long
        # list of one kind cannot monopolize the bounded lexical lanes.
        buckets = [[g for g in groups if g[0] == kind] for kind in ("facet", "subject", "role")]
        ordered = [
            bucket[i]
            for i in range(max(map(len, buckets), default=0))
            for bucket in buckets
            if i < len(bucket)
        ]
        queries = [active]
        for kind, value in ordered:
            text = _group_text(kind, value)
            if kind == "role" and primary:
                text = primary + " " + text
            queries.append(text)
        queries = list(dict.fromkeys(retrieval_rules._clean(q) for q in queries if q))[:_LANE_LIMIT]

        # The same prefilter as LocalSearch plus R18 policy dispatch. Queries
        # cannot supply additional positive source conditions.
        allowed = {}
        qgrams = meaningful_grams(f"{sub.subject} {sub.text}")
        qsubjects = subject_set(sub, plan) - topics.CONTEXT_TOPICS
        for eid, rec in kb.records.items():
            support = r18_knowledge.support_for(rec, sub, plan, scope=scope)
            if support not in {"direct", "conditional"}:
                continue
            if not qsubjects and len(qgrams & meaningful_grams(rec.body)) < min(2, len(qgrams)):
                continue
            allowed[eid] = support
        scores = defaultdict(float)
        for i, query in enumerate(queries):
            hits = bm25._bm25(
                kb.lexical,
                query,
                n=_LANE_HITS,
                only=lambda x, allowed=allowed: x.chunk.ref in allowed,
            )
            for rank, item in enumerate(hits, 1):
                scores[item.chunk.ref] += (1.0 if i == 0 else 0.55) / (60 + rank)
        out.extend(
            match_for(kb.records[eid], allowed[eid], [sub.id], score)
            for eid, score in sorted(scores.items(), key=lambda x: (-x[1], x[0]))
        )
    return out


@dataclass
class _WideDelegate:
    """One real base delegate, cached wide result for the existing R18 overlay.

    R18 still sees its bounded result and performs its unmodified official
    eligibility and lexical search. The wide base observation is retained
    inside this search call, not added after the recorder.
    """

    base_search: object
    wide_limit: int
    result: SearchResult | None = None

    async def search(self, kb, plan, *, mode, limit):
        if self.result is not None:
            raise RuntimeError("R22 repeated base delegate")
        self.result = await self.base_search.search(kb, plan, mode=mode, limit=self.wide_limit)
        kept = self.result.matches[:limit]
        seen = {sid for m in kept if m.support != "background" for sid in m.subquestion_ids}
        return self.result.model_copy(
            update={
                "matches": kept,
                "unresolved_subquestions": list(
                    dict.fromkeys(
                        [
                            *self.result.unresolved_subquestions,
                            *(s.id for s in plan.subquestions if s.id not in seen),
                        ]
                    )
                ),
            },
            deep=True,
        )


class R22Search:
    """SearchPort; wrap a *raw base* LocalSearch inside the external recorder."""

    def __init__(self, base_search):
        self.base_search = base_search

    async def search(self, kb, plan, *, mode, limit):
        if not 1 <= limit <= POOL_LIMIT:
            raise ValueError("R22 observation limit")
        module = _overlay_module(kb)
        prior = kb.prior if module else kb
        if mode == "oracle" or not getattr(plan, "requirement_mode", False):
            return await r18_knowledge.R18Search(self.base_search).search(
                prior, plan, mode=mode, limit=limit
            )
        base = getattr(prior, "base", prior)
        delegate = _WideDelegate(self.base_search, POOL_LIMIT)
        official = await r18_knowledge.R18Search(delegate).search(
            prior, plan, mode=mode, limit=limit
        )
        raw = delegate.result
        if raw is None:
            raise RuntimeError("R22 missing base observation")
        # Validate base results against the base index, not the overlay:
        # a base delegate cannot introduce an official ID on its own.
        wide, issues = validation.canonical_matches(raw, base, plan, POOL_LIMIT)
        if "query_embedding_failed_bm25_fallback" in raw.warnings:
            # Keep failure semantics; do not start supplemental retrieval.
            bounded, found = _eligible(kb, plan, wide)
            bounded = bounded[:limit]
            seen = {sid for m in bounded for sid in m.subquestion_ids}
            return raw.model_copy(
                update={
                    "matches": bounded,
                    "unresolved_subquestions": [
                        s.id for s in plan.subquestions if s.id not in seen
                    ],
                    "warnings": list(dict.fromkeys([*raw.warnings, *issues, *found])),
                },
                deep=True,
            )
        local = await asyncio.to_thread(_lexical_lanes, base, plan)
        # The approved overlay is a separately real lexical observation.
        # Use only its newly observed non-base matches. Legacy matches have
        # already been captured above with their actual owner and score.
        supplemental = [m for m in official.matches if m.evidence.id not in base.records]
        additions = []
        if module is not None:
            additions = list(module.supplemental_matches(kb, plan))
            if any(m.evidence.id in prior.records for m in additions):
                issues.append("r22_rejected_supplemental_prior_id")
                additions = [m for m in additions if m.evidence.id not in prior.records]
        ranked, rank_issues = rank_candidates(
            kb, plan, [wide, supplemental, local, additions], limit
        )
        covered = {sid for m in ranked for sid in m.subquestion_ids}
        return raw.model_copy(
            update={
                "matches": ranked,
                "unresolved_subquestions": [s.id for s in plan.subquestions if s.id not in covered],
                "warnings": list(
                    dict.fromkeys(
                        [
                            *raw.warnings,
                            *official.warnings,
                            *issues,
                            *rank_issues,
                            "r22_expanded_recorded_pool",
                        ]
                    )
                ),
                "reranker_used": True,
            },
            deep=True,
        )


def gap_targets(kb, plan, ranked, unresolved):
    """Public shared gap decision for runner audit and exact replay."""
    gaps = retrieval_rules.r18_targets(kb, plan, ranked, unresolved)
    for sub in plan.subquestions:
        scope = requirement_scope(sub, plan)
        if scope is None:
            continue
        actual = {g for g in _groups(plan, sub, scope) if g[0] == "facet"}
        seen = set().union(
            *(literal_hits(plan, sub, m) for m in ranked if sub.id in m.subquestion_ids)
        )
        if actual - seen:
            gaps.add(sub.id)
    return gaps


async def retrieve(run, plan) -> list[EvidenceMatch]:
    """Same first embedding query plan as R18; widen recorded cap, final <=12."""
    if not plan.subquestions or run.search_left <= 0 or run.trace.api_failed:
        return []
    old_mode, old_options = run.mode, run.options
    limit = min(FINAL_LIMIT, old_options.evidence_limit)
    try:
        run.options = old_options.model_copy(update={"evidence_limit": POOL_LIMIT})
        run.mode = "rerank"
        first, unresolved = await run.search(query_plan(plan))
        ranked, issues = rank_candidates(run.kb, plan, [first], limit)
        run.trace.validation_issues.extend(issues)
        gaps = gap_targets(run.kb, plan, ranked, unresolved)
        if gaps and run.search_left and not run.trace.api_failed:
            run.mode = "bm25"
            second, _ = await run.search(
                query_plan(plan, second=True, targets=gaps, matches=ranked)
            )
            ranked, issues = rank_candidates(run.kb, plan, [first, second], limit)
            run.trace.validation_issues.extend(issues)
            run.trace.warnings.append("r22_lexical_gap_search")
        return ranked
    finally:
        run.mode, run.options = old_mode, old_options
