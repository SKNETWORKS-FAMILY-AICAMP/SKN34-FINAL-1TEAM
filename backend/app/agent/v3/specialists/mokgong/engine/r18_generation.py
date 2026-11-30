"""R18 evidence inventory and independently reviewed exact-source reserve.

Role tags are retrieval/generation hints, never proof or an eligibility decision.
No source is promoted, and no reserve statement bypasses the unchanged R15/R17
citation, condition, semantic-review, numeric or safety boundaries.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass

from . import generation, r17_generation, r17_review, validation
from .schemas import Claim, GenerationDraft

# Generic answer dimensions; not case IDs, canned answers, or evaluation rubrics.
_ROLE_PATTERNS = {
    "definition": r"뜻|의미|정의|이란|말한다|구분|종류|구성|현상",
    "difference": r"비교|차이|다르|반면|장점|단점|방식|별도|대신",
    "decision": r"선택|적합|가능|불가능|보장|대체|유지|교체|권장|결정",
    "condition": r"경우|조건|전제|적용|한정|제외|때|면[ ,.]|만으로|안전|확인",
    "cause": r"원인|때문|발생|열교|누수|습기|결로|온도|변형|균열|유입",
    "inspection": r"확인|검토|점검|조사|실측|측정|치수|검사|살피|상태",
    "procedure": r"먼저|이후|이전|전[에 ]|후[에 ]|순서|진행|설치|보수|협의|마감",
    "cost_scope": r"가격|비용|금액|견적|단가|공사비|인건비|자재비|수량|포함|범위",
    "documentation": r"서류|문서|도면|인정|성적서|증빙|품질관리|시방서|기준",
    "safety_limit": r"위험|안전|전문가|하지 않|하지 말|임의|금지|확정|보장|내화|방화",
}
_INTENT_ROLES = {
    "meaning": ("definition", "difference", "condition"),
    "choose": ("difference", "decision", "condition", "inspection"),
    "material": ("definition", "difference", "condition", "decision"),
    "method": ("decision", "condition", "procedure", "inspection", "safety_limit"),
    "prep": ("inspection", "condition", "procedure", "documentation"),
    "order": ("procedure", "inspection", "condition", "documentation"),
    "defect": ("cause", "difference", "inspection", "procedure", "safety_limit"),
    "safety": ("condition", "safety_limit", "documentation", "inspection"),
    "legal": ("condition", "documentation", "safety_limit"),
    "price": ("cost_scope", "condition", "inspection"),
    "period": ("procedure", "condition", "cost_scope"),
    "diy": ("condition", "procedure", "safety_limit"),
}
_COMPILED = {key: re.compile(pattern) for key, pattern in _ROLE_PATTERNS.items()}
# Genuine literal qualifiers only. No invented condition is extracted.
_CONDITION = re.compile(
    r"[^.!?。！？\n;]{2,120}?(?:하는 경우|한 경우|인 경우|일 경우|인 때|할 때|한 때|"
    r"하는 때|할 경우|할 수 있는 경우|(?:하|이|있|없|되|하였|했|으)면|"
    r"하려면|한다면|이라면|라면|다면|는다면|(?:시공|설치|철거|작업|마감|교체)\s*전(?:에)?|"
    r"만으로|에 한해|에 한정(?:해|하여|한다)?)"
)
_NEGATION = re.compile(r"아니|않|못|불가|금지|없|제한|단정|보장할 수 없")
_MAX_RESERVE = 6
_MAX_EXACT_BODY = 320


def roles(text: str) -> tuple[str, ...]:
    return tuple(name for name, pattern in _COMPILED.items() if pattern.search(text))


def expected_roles(sub) -> tuple[str, ...]:
    # Explicit request cues supplement the high-level intent, not the factual plan.
    explicit = tuple(
        r
        for r in roles(sub.text)
        if r in ("difference", "documentation", "cost_scope", "cause", "inspection")
    )
    return tuple(
        dict.fromkeys([*_INTENT_ROLES.get(sub.intent, ("inspection", "condition")), *explicit])
    )


def inventory(plan, matches, spans):
    """The actual available source spans, grouped by requirement and useful roles."""
    result = []
    for sub in plan.subquestions:
        expected = expected_roles(sub)
        rows = []
        for m in matches:
            if sub.id not in m.subquestion_ids:
                continue
            owned = [s for s in spans.values() if s.evidence_id == m.evidence.id]
            if not owned:
                continue
            available = []
            for span in owned:
                tagged = tuple(r for r in roles(span.text) if r in expected)
                available.append({"span_id": span.id, "role_hints": list(tagged)})
            rows.append({"support": m.support, "spans": available})
        result.append(
            {
                "requirement_id": sub.id,
                "request_quote": sub.request_quote,
                "answer_dimensions": list(expected),
                "available_source_spans": rows,
            }
        )
    return result


def answer_messages(request, plan, state, matches):
    spans = r17_generation.source_spans(plan, matches)
    return generation.messages(
        "answer_r18",
        {
            **r17_generation.context_payload(request, plan, state),
            "evidence": r17_generation.evidence_payload(plan, matches, spans),
            "request_inventory": inventory(plan, matches, spans),
        },
    )


def _text_key(text):
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", text).casefold())


def _condition_from_body(body):
    for match in _CONDITION.finditer(body):
        part = match.group().strip(" ,·:;")
        # The limitation '-만으로' is meaningful only in the same negative clause.
        if part.endswith("만으로"):
            tail = re.split(r"[.!?。！？\n;]", body[match.end() :], maxsplit=1)[0]
            if not _NEGATION.search(tail):
                continue
        if 6 <= len(part) <= 140 and part in body:
            return part
    return ""


@dataclass
class PreparedDraft:
    draft: r17_generation.R17ResolvedDraft | None
    origins: list[str]
    issues: list[str]
    model_count: int
    reserve_count: int


def prepare_draft(raw, plan, matches, state, request, *, reserve_limit=_MAX_RESERVE):
    """Precheck existing draft; add only independently reviewable exact claims.

    Both original model output and final expanded draft remain in runner audit.
    The reserve uses already eligible reviewed statements, not new advice,
    inferred prerequisites, or repaired approval. It receives independent
    semantic review with the rest of the draft. Invalid candidates are omitted.
    """
    resolved = r17_generation.resolve_draft(raw, matches, plan) if raw is not None else None
    if resolved is None:
        return PreparedDraft(None, [], ["r18_invalid_draft"], 0, 0)
    by_id = {m.evidence.id: m for m in matches}
    spans = r17_generation.source_spans(plan, matches)
    kept, origins, issues = [], [], []
    keys = set()
    used = set()
    failed_sources = set()
    covered_roles = {s.id: set() for s in plan.subquestions}
    count = len(raw.claims)
    for i, (original, canonical) in enumerate(zip(raw.claims, resolved.claims, strict=True)):
        if canonical.status in {"needs_input", "no_evidence"}:
            if canonical.evidence_ids or original.evidence_ids:
                issues.append(f"r18_precheck_model_{i}:unanswered_citation")
            continue
        problem = validation._claim_issue(
            canonical,
            plan,
            by_id,
            state,
            request.question,
            require_review=True,
        )
        if problem:
            issues.append(f"r18_precheck_model_{i}:{problem}")
            # A failed rendering is not an approved claim. A complete exact
            # statement from its already eligible source can still be proposed
            # for independent review (never repaired into approval).
            if len(canonical.evidence_ids) == 1:
                failed_sources.add((canonical.subquestion_id, canonical.evidence_ids[0]))
            continue
        key = (canonical.subquestion_id, _text_key(canonical.text))
        if key in keys:
            issues.append(f"r18_precheck_model_{i}:exact_duplicate")
            continue
        keys.add(key)
        used.add((canonical.subquestion_id, canonical.evidence_ids[0]))
        covered_roles[canonical.subquestion_id].update(roles(canonical.text))
        kept.append(original)
        origins.append(f"model:{i}")
    if not 0 <= reserve_limit <= _MAX_RESERVE:
        raise ValueError("R18 reserve limit")
    candidates = []
    # Only previously reviewed complete statements. No raw long original
    # excerpts, no new paraphrase, no splitting a source's conditions.
    for rank, m in enumerate(matches):
        body = validation.evidence_text(m.evidence)
        if m.evidence.source_type != "reviewed_claim" or not 12 <= len(body) <= _MAX_EXACT_BODY:
            continue
        span = next(
            (
                s
                for s in spans.values()
                if s.evidence_id == m.evidence.id and s.text == body.strip()
            ),
            None,
        )
        if span is None:
            continue
        conditional = m.support == "conditional"
        qualifier = _condition_from_body(span.text) if conditional else ""
        if conditional and not qualifier:
            continue
        for sub in plan.subquestions:
            if sub.id not in m.subquestion_ids or (sub.id, m.evidence.id) in used:
                continue
            key = (sub.id, _text_key(span.text))
            if key in keys:
                continue
            candidate = Claim(
                subquestion_id=sub.id,
                text=span.text,
                evidence_ids=[span.id],
                applicability=qualifier,
                status="conditional" if conditional else "answered",
            )
            canonical = candidate.model_copy(update={"evidence_ids": [m.evidence.id]})
            if validation._claim_issue(
                canonical, plan, by_id, state, request.question, require_review=True
            ):
                continue
            tagged = set(roles(span.text)) & set(expected_roles(sub))
            if not tagged:
                continue
            candidates.append((rank, sub.id, m.evidence.id, candidate, tagged, key))
    reserve_count = 0
    while candidates and reserve_count < reserve_limit and len(kept) < 40:
        # Prefer uncovered dimensions and underserved requirements, then actual
        # retrieval order. Tags are hints; the review must judge relevance.
        def priority(row):
            rank, sid, eid, _, tagged, _ = row
            missing = tagged - covered_roles[sid]
            return (
                (sid, eid) in failed_sources,
                bool(missing),
                len(missing),
                -sum(c.subquestion_id == sid for c in kept),
                -rank,
            )

        rank, sid, eid, candidate, tagged, key = max(candidates, key=priority)
        candidates.remove((rank, sid, eid, candidate, tagged, key))
        if key in keys or (sid, eid) in used:
            continue
        # Do not add semantically redundant reserve statements merely to fill
        # a quota. At least one dimension must be new or the requirement empty.
        # The full candidate is still useful if an actual model selection
        # failed the existing precheck (e.g. a lost literal condition).
        if (
            (sid, eid) not in failed_sources
            and not tagged - covered_roles[sid]
            and any(c.subquestion_id == sid for c in kept)
        ):
            continue
        kept.append(candidate)
        origins.append("source_reserve:" + candidate.evidence_ids[0])
        keys.add(key)
        used.add((sid, eid))
        covered_roles[sid].update(tagged)
        reserve_count += 1
    final = r17_generation.resolve_draft(
        GenerationDraft(claims=kept, clarification=raw.clarification),
        matches,
        plan,
    )
    if final is None:
        return PreparedDraft(None, [], [*issues, "r18_invalid_expanded_draft"], count, 0)
    return PreparedDraft(final, origins, issues, count, reserve_count)


def review_messages(request, plan, state, matches, prepared, *, safety_notices):
    result = r17_review.verification_messages(
        request,
        plan,
        state,
        matches,
        prepared.draft,
        safety_notices=safety_notices,
    )
    payload = json.loads(result[1][1])
    payload["candidate_origins"] = [
        {"claim_index": i, "origin": origin} for i, origin in enumerate(prepared.origins)
    ]
    payload["request_inventory"] = inventory(
        plan, matches, r17_generation.source_spans(plan, matches)
    )
    # Independent review does not trust an exact-source proposal as an approval.
    system = result[0][1] + (
        "\n\nR18: source_reserve 후보도 미검토 초안이다. 그대로 옮긴 문장도 질문에 직접 "
        "필요하며 실제 적용 범위가 온전히 유지되는 경우에만 승인한다. 후보의 개수를 목표로 "
        "삼지 않는다. 사용자가 요구한 결론·비교·원인·절차 등 별개 의미를 실제 승인 문장으로 "
        "충족했는지 확인하며, 근거 후보 존재나 role_hints 자체를 완료 증거로 사용하지 않는다. "
        "중복 또는 불필요한 일반 설명은 승인하지 않는다. 다른 주장의 누락만으로 독립적으로 "
        "유효한 기술 명제를 거절하지 않는다."
    )
    return [
        ("system", system),
        ("user", json.dumps(generation._mask_data(payload), ensure_ascii=False)),
    ]
