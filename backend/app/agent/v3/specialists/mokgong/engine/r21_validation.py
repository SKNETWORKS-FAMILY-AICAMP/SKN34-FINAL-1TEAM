"""R21: 선택 원문에 묶인 조문 식별자 및 명사 오탐만 수치 검사에서 분리."""

from __future__ import annotations

import re
import unicodedata

from app.agent.v3 import check
from app.v2 import guard

from ..topics import CONTEXT_TOPICS, topics
from . import numeric_policy, r15_coverage, r17_generation
from . import validation as legacy
from .schemas import Claim, ClaimReview, ConsultationState, EvidenceMatch, GenerationDraft
from .understanding import risks

# 조문 전체의 실제 표기만 인정한다. 날짜·고시 번호·성능/공사 수치를 포함하지 않는다.
_ARTICLE = re.compile(
    r"(?<![\w])제[1-9][0-9]*조(?:의[1-9][0-9]*)?"
    r"(?:[ \t]+제[1-9][0-9]*항)?"
    r"(?:[ \t]+제[1-9][0-9]*호(?:의[1-9][0-9]*)?)?"
    r"(?:[ \t]+[가나다라마바사아자차카타파하](?:·[가나다라마바사아자차카타파하])*목)?"
)
_ARTICLE_PART = re.compile(r"(?<![\w])제[1-9][0-9]*(?:항|호(?:의[1-9][0-9]*)?)")
_PARTICLE = re.compile(
    r"(?:에(?:서|는|도|게)?|의|은|는|이|가|을|를|으로(?:는)?|로(?:는)?|와|과|도|부터|까지)"
    r"(?=$|[^\w])"
)
_LEGAL_AUTHORITIES = {"law", "gov_notice"}


def _bounded(text: str, end: int) -> bool:
    return end == len(text) or bool(
        re.match(r"[\s.,;:!?。！？()「」]", text[end:]) or _PARTICLE.match(text, end)
    )


def _normalized_range(text: str, start: int, end: int) -> tuple[int, int]:
    return (
        len(unicodedata.normalize("NFKC", text[:start])),
        len(unicodedata.normalize("NFKC", text[:end])),
    )


def _legal_ranges(text: str, source_span: str, authority: str) -> list[tuple[int, int]] | None:
    """실제 선택 구간의 동일 조문 계층 전체만 허용. 정규화한 위조 표기 금지."""
    source_ids = (
        {m.group() for m in _ARTICLE.finditer(source_span) if _bounded(source_span, m.end())}
        if authority in _LEGAL_AUTHORITIES
        else set()
    )
    raw_ranges = {
        _normalized_range(text, m.start(), m.end()): m.group()
        for m in _ARTICLE.finditer(text)
        if _bounded(text, m.end()) and m.group() in source_ids
    }
    normalized = unicodedata.normalize("NFKC", text)
    ranges = []
    for m in _ARTICLE.finditer(normalized):
        if not _bounded(normalized, m.end()) or raw_ranges.get(m.span()) != m.group():
            return None
        ranges.append(m.span())
    # 조문과 연결되지 않은 항·호, 또는 다른 계층의 번호를 끌어오지 않는다.
    for m in _ARTICLE_PART.finditer(normalized):
        if not any(a <= m.start() and m.end() <= b for a, b in ranges):
            return None
    return ranges


def _inside_identifier(match: re.Match, ranges: list[tuple[int, int]]) -> bool:
    end = match.start() + len(match.group().rstrip())
    return any(a <= match.start() < end <= b for a, b in ranges)


def _lexical_money(text: str, match: re.Match, source_span: str) -> bool:
    # 기관/직책 명사 연구원장의 '구원'만 제외한다. 구 원/구원 자체는 금액이다.
    start, end = match.span()
    return (
        match.group() == "구원"
        and start > 0
        and text[start - 1 : end + 1] == "연구원장"
        and "연구원장" in source_span
    )


def _numeric(
    text: str,
    source: str,
    readonly: str,
    status: str,
    *,
    selected_span_text: str,
    authority: str,
) -> str | None:
    legal = _legal_ranges(text, selected_span_text, authority)
    if legal is None:
        return "unverified_number_or_unit"
    # 기존 수치 정책의 각 검사와 순서를 유지한다. 예외 범위는 개별 매치만 확인.
    text = unicodedata.normalize("NFKC", text)
    source = unicodedata.normalize("NFKC", source)
    readonly = unicodedata.normalize("NFKC", readonly)
    readonly_numbers = legacy._numbers_outside_labels(readonly)
    source_numbers = legacy._numbers_outside_labels(source)
    source_labels = {m.group() for m in legacy._ALNUM_LABEL.finditer(source)}
    labels = [m for m in legacy._ALNUM_LABEL.finditer(text) if m.group() in source_labels]
    limited = []
    if status == "conditional":
        source_limits = {legacy._norm(m.group()) for m in numeric_policy._limited_mentions(source)}
        limited = [
            m
            for m in numeric_policy._limited_mentions(text)
            if legacy._norm(m.group()) in source_limits
        ]
    allowed_money = {
        legacy._norm(m.group())
        for m in numeric_policy._financial_matches(readonly)
        if not _lexical_money(readonly, m, readonly)
    }
    for m in numeric_policy._financial_matches(text):
        if _lexical_money(text, m, selected_span_text):
            continue
        if legacy._norm(m.group()) not in allowed_money:
            return "unverified_calc_value"
    for pattern in (
        legacy._DURATION,
        legacy._DATE,
        legacy._NATIVE_QUANTITY,
        numeric_policy._CALCULATED_QUANTITY,
    ):
        allowed_values = {legacy._norm(m.group()) for m in pattern.finditer(readonly)}
        for m in pattern.finditer(text):
            if pattern in (
                legacy._NATIVE_QUANTITY,
                numeric_policy._CALCULATED_QUANTITY,
            ) and legacy._same_count_span(m, limited):
                continue
            if legacy._norm(m.group()) not in allowed_values:
                return "unverified_calc_value"
    if guard.period_days(text) - guard.period_days(readonly):
        return "unverified_period"
    if legacy._CALC_WORDS.search(text) and not readonly:
        return "unverified_calculation"
    for m in legacy._NUM.finditer(text):
        number = legacy._norm(m.group().strip())
        if _inside_identifier(m, legal):
            continue
        if legacy._inside_label(m, labels) or legacy._same_count_span(m, limited):
            continue
        if number in readonly_numbers:
            continue
        if not re.search(r"[A-Za-z가-힣%㎡²]", number) or number not in source_numbers:
            return "unverified_number_or_unit"
        if status != "conditional":
            return "technical_number_requires_condition"
    return None


def claim_issue(
    claim: Claim,
    plan,
    by_id: dict[str, EvidenceMatch],
    state: ConsultationState,
    question: str,
    *,
    selected_span_text: str,
    require_review: bool = True,
) -> str | None:
    """사전 검사: 서버 원문 목록에 존재하는 같은 출처·요구의 실제 선택 범위만 받는다."""
    if (
        len(claim.evidence_ids) != 1
        or not isinstance(selected_span_text, str)
        or not selected_span_text
        or any(k != m.evidence.id for k, m in by_id.items())
    ):
        return "r21_selected_span_unconfirmed"
    rid = claim.evidence_ids[0]
    match = by_id.get(rid)
    if match is None or claim.subquestion_id not in match.subquestion_ids:
        return "r21_selected_span_unconfirmed"
    spans = r17_generation.source_spans(plan, list(by_id.values()))
    if not any(s.evidence_id == rid and s.text == selected_span_text for s in spans.values()):
        return "r21_selected_span_unconfirmed"
    return _claim_issue(
        claim,
        plan,
        by_id,
        state,
        question,
        selected_span_text=selected_span_text,
        require_review=require_review,
    )


def _claim_issue(
    claim: Claim,
    plan,
    matches: dict[str, EvidenceMatch],
    state: ConsultationState,
    question: str,
    *,
    selected_span_text: str,
    require_review: bool,
) -> str | None:
    # 기존 validator와 동일한 본문·인용·부정·범위·안전 검사.
    # 수치 검사 호출만 바뀌며 모든 다른 검사에는 원본 텍스트를 사용한다.
    sub = next((s for s in plan.subquestions if s.id == claim.subquestion_id), None)
    if sub is None:
        return "unknown_subquestion"
    if claim.status in {"needs_input", "no_evidence"}:
        return "not_answered"
    text = claim.text.strip()
    if (
        not text
        or len(text) > 1200
        or check.mask(text) != text
        or check.URL.search(text)
        or check.AI_ACTS.search(text)
        or legacy._INJECTION.search(text)
        or guard.BANNED.search(text)
    ):
        return "invalid_claim_text"
    if not claim.evidence_ids or len(claim.evidence_ids) > 6:
        return "missing_claim_citation"
    chosen: list[EvidenceMatch] = []
    for rid in dict.fromkeys(claim.evidence_ids):
        match = matches.get(rid)
        if match is None or claim.subquestion_id not in match.subquestion_ids:
            return "claim_citation_wrong_subquestion"
        if (
            match.support == "background"
            or not legacy._usable_evidence(match.evidence)
            or not match.evidence.stable_rid
            or not match.evidence.doc_id
            or not legacy._SHA.fullmatch(match.evidence.source_sha)
        ):
            return "evidence_not_directly_usable"
        chosen.append(match)
    combined = "\n".join(legacy.evidence_text(m.evidence) for m in chosen)
    readonly = legacy._readonly_text(state, sub.subject)
    authority = chosen[0].evidence.authority

    def numeric_check(value: str) -> str | None:
        if getattr(plan, "validation_revision", "") != "R15":
            return legacy._numeric_issue(value, combined, readonly, claim.status)
        if not require_review:
            return numeric_policy.check_numeric(value, combined, readonly, claim.status)
        return _numeric(
            value,
            combined,
            readonly,
            claim.status,
            selected_span_text=selected_span_text,
            authority=authority,
        )

    if problem := numeric_check(text):
        return problem
    for sentence in legacy._sentences(text):
        if not legacy._PREDICATE_NEGATION.search(sentence):
            for source_sentence in legacy._sentences(combined):
                if (
                    legacy._PREDICATE_NEGATION.search(source_sentence)
                    and legacy._coverage(sentence, source_sentence) >= 0.78
                ):
                    return "claim_negation_reversal"
    subject_topics = set(topics(sub.text)) - CONTEXT_TOPICS
    supported_topics = set(topics(text + "\n" + combined)) - CONTEXT_TOPICS
    if not require_review and subject_topics and not subject_topics & supported_topics:
        return "claim_subject_mismatch"
    if claim.status == "conditional" or any(m.support == "conditional" for m in chosen):
        applicability = claim.applicability.strip()
        if claim.status != "conditional" or not applicability:
            return "conditional_scope_missing"
        scope = "\n".join(
            m.evidence.applicability + "\n" + legacy.evidence_text(m.evidence) for m in chosen
        )
        if not require_review and legacy._coverage(applicability, scope) < 0.35:
            return "conditional_scope_unverified"
        if not legacy._condition_expressed(text, applicability) or (
            not require_review and legacy._coverage(applicability, text) < 0.35
        ):
            return "conditional_scope_not_expressed"
    if claim.applicability and (
        len(claim.applicability) > 300
        or legacy._INJECTION.search(claim.applicability)
        or check.mask(claim.applicability) != claim.applicability
        or check.URL.search(claim.applicability)
        or check.AI_ACTS.search(claim.applicability)
        or guard.BANNED.search(claim.applicability)
        or numeric_check(claim.applicability)
    ):
        return "invalid_applicability"
    risk = bool(plan.risk_flags or risks(question) or risks(sub.text))
    if risk:
        for sentence in legacy._sentences(text):
            for match in legacy._APPROVAL.finditer(sentence):
                if not legacy._approval_negated(sentence, match):
                    return "unsafe_approval"
    if claim.status == "answered" and any(
        m.evidence.exclusions and m.support == "conditional" for m in chosen
    ):
        return "scope_exclusion_missing"
    if not require_review and not legacy._extractive_support(text, chosen):
        return "semantic_review_required"
    return None


def validate(
    draft: GenerationDraft,
    plan,
    matches: list[EvidenceMatch],
    state: ConsultationState,
    question: str,
    *,
    report,
    require_review: bool = True,
) -> legacy.Validated:
    """최종 검사: 해시·선택 ID 재검증과 실제 인용·조건 증명을 유지한다."""
    requested = {s.id for s in plan.subquestions}
    if not r17_generation.resolved_valid(draft, plan, matches):
        issues = ["r21_invalid_resolved_draft"]
        if requested:
            issues.append("missing_subquestions")
        return legacy.Validated([], [], requested, issues)
    spans = r17_generation.source_spans(plan, matches)
    by_id = {m.evidence.id: m for m in matches}
    issues: list[str] = []
    claims: list[Claim] = []
    accepted: list[int] = []
    reviews: dict[int, ClaimReview | None] = {}
    citations = {}
    if require_review:
        # 기존 승인 형식과 모든 인용/조건 확인을 재사용한다.
        report = r15_coverage.guard_review(plan, matches, draft, report)
        if report is not None:
            citations = r15_coverage._citation_map(report, set(range(len(draft.claims)))) or {}
    if report is not None:
        for r in report.reviews:
            if r.claim_index in reviews:
                issues.append("duplicate_claim_review")
                reviews[r.claim_index] = None
            elif 0 <= r.claim_index < len(draft.claims):
                reviews[r.claim_index] = r
            else:
                issues.append("invalid_claim_review_index")
    covered: set[str] = set()
    risk = bool(plan.risk_flags or risks(question) or any(risks(s.text) for s in plan.subquestions))
    for i, claim in enumerate(draft.claims[:40]):
        span = spans.get(draft.selected_span_ids[i])
        if span is None:
            issues.append(f"claim_{i}:r21_selected_span_unconfirmed")
            continue
        if problem := _claim_issue(
            claim,
            plan,
            by_id,
            state,
            question,
            selected_span_text=span.text,
            require_review=require_review,
        ):
            if problem != "not_answered":
                issues.append(f"claim_{i}:{problem}")
            continue
        if require_review:
            reviewed = reviews.get(i)
            if reviewed is None or not (
                reviewed.supported and reviewed.applicable and reviewed.safe
            ):
                issues.append(f"claim_{i}:semantic_review_failed_or_missing")
                continue
            if risk and not report.safety_complete:
                issues.append(f"claim_{i}:safety_review_incomplete")
                continue
            proofs = citations.get(i, [])
            if (
                len(proofs) != 1
                or proofs[0].evidence_id != span.alias
                or proofs[0].evidence_quote != span.text
            ):
                issues.append(f"claim_{i}:r21_selected_span_unconfirmed")
                continue
        claims.append(
            claim.model_copy(
                update={
                    "text": claim.text.strip(),
                    "evidence_ids": list(dict.fromkeys(claim.evidence_ids)),
                    "applicability": claim.applicability.strip()
                    if claim.status == "conditional"
                    else "",
                }
            )
        )
        accepted.append(i)
        covered.add(claim.subquestion_id)
    missing = requested - covered
    if require_review and report is not None:
        missing |= set(report.missing_subquestion_ids) & requested
    if missing:
        issues.append("missing_subquestions")
    return legacy.Validated(claims, accepted, missing, issues)
