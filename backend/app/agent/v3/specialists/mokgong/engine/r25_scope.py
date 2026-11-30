"""R25: canonical 출처 조건을 실제 주장에 보존하는 사전 조합 경계.

기술 명제는 선택 원문에서만 증명한다. 조건 조합은 검색 적격성,
의미 판정, 수치 검사, 시공 승인 또는 독립 검토의 대체가 아니다.
"""

from __future__ import annotations

import re
import unicodedata

from app.agent.v3 import check
from app.v2 import guard

from . import (
    generation,
    r18_knowledge,
    r21_validation,
    r22_knowledge,
    r23_review,
    validation,
)
from .schemas import EvidenceMatch

_PREFIX = "검토 한국어 요약(원문 직인용 아님). "
_CONDITIONS = " 조건: "
_SCOPE_LABEL = "출처 적용 범위와 제한: "
_MAX_TEXT = 600
_ADMIN_PREFIX = (
    "위험: ",
    "출처표시: ",
    "권리: ",
    "권리 확인: ",
    "라이선스: ",
    "권리 근거 URL: ",
)
_ADMIN_EXACT = {
    "금액·수치 계산 근거 아님; 출처 조건 확인 필수",
    "계산·실제 현장 승인 근거 아님; 조건부 설명과 독립 검토 필수",
}
_INTERNAL_REGISTRATION = re.compile(
    r"^(?:기존 |R\d+ [A-Z0-9-]+의 ).+(?:재등록하지 않는다\.|재등록 금지\.|중복 등록하지 않는다\.)$"
)
# 행정 식별자의 정확한 문형만 제거한다. 수치 전체를 지우거나
# 마스킹된 문자열을 복원하지 않는다. 나머지 숫자가 있으면 fail closed.
_LAW_LOCATOR = re.compile(
    r"(?<![\w])제[1-9]\d*조(?:의[1-9]\d*)?"
    r"(?:\s+제[1-9]\d*(?:·[1-9]\d*)*항)?"
    r"(?:\s+제[1-9]\d*(?:·[1-9]\d*)*호(?:의[1-9]\d*)?)?"
    r"(?:\s+[가나다라마바사아자차카타파하](?:·[가나다라마바사아자차카타파하])*목)?"
    r"(?:의(?=\s))?"
)
_LAW_PART = re.compile(
    r"(?<![\w])제[1-9]\d*(?:·[1-9]\d*)*(?:항|호)"
    r"(?:\s+[가나다라마바사아자차카타파하](?:·[가나다라마바사아자차카타파하])*목)?"
    r"(?:의(?=\s))?"
)
_ADMIN_ID = re.compile(r"(?<![\w])제\d{4}-\d+호(?:의(?=\s))?")
_ADMIN_LAW_NO = re.compile(r"(?<=법률 )제\d+호|(?<=국토교통부령 )제\d+호")
_DATE_START = re.compile(r"^\d{4}-\d{2}-\d{2} 시행(?=\s)")
_APPEND_PERIOD = re.compile(r"[.!?。]$")
_POSSIBLE_EXISTENCE = re.compile(r"^(.{2,48}?)(?:이|가) 있을 수 있으며 (.+)$")
_OPTIONAL_LEGAL_ACTION = re.compile(r"^(.{2,180}?)할 수 있다\.$")
_UNSAFE_METADATA = re.compile(r"[\r\n]|\[출처 링크 생략\]")


def _is_overlay(match: EvidenceMatch) -> bool:
    item = match.evidence
    return (
        r18_knowledge._official_evidence(item)
        or item.id.startswith(("r22-reviewed:", "r22:"))
        or item.stable_rid.startswith("r22:")
        or item.doc_id.startswith("r22:")
        or item.risk_class == "r22_official_conditional"
        or item.authority == "r22_official_provenance"
    )


def _protected(text: str) -> bool:
    return (
        not isinstance(text, str)
        or check.mask(text) != text
        or bool(r23_review._LINK_PREFIX.search(text))
        or r23_review._already_masked(text)
        or bool(
            validation._INJECTION.search(text)
            or guard.BANNED.search(text)
            or check.AI_ACTS.search(text)
        )
    )


def _canonical_policy(match: EvidenceMatch):
    """기존 잠금 manifest의 실제 동일 item에서만 제한을 가져온다."""
    if match.support != "conditional" or match.evidence.source_type != "reviewed_claim":
        return None
    for package in (r18_knowledge, r22_knowledge):
        records, policies = package._canonical_records()
        eid = match.evidence.id
        if eid in policies:
            canonical = records[eid]
            if not canonical.searchable or canonical.evidence != match.evidence:
                return None
            return policies[eid]
    return None


def _metadata_safe(match: EvidenceMatch) -> bool:
    # R17에 실제로 제공하는 source metadata의 같은 경계를 재사용.
    item = match.evidence
    meta = item.model_dump(
        exclude={
            "id",
            "stable_rid",
            "source_sha",
            "doc_id",
            "search_text",
            "related_refs",
            "original_excerpt",
            "reviewed_claim",
            "parent_context",
        }
    )
    cleaned, _, ambiguous = r23_review._strip_links(meta)
    return (
        not ambiguous
        and not r23_review._already_masked(cleaned)
        and generation._mask_data(cleaned) == cleaned
    )


def _admin_free(text: str) -> str:
    """행정 조문 식별자 대신 관련 조문의 확인 범위를 남긴다."""
    text = _DATE_START.sub("", text.strip()).strip()
    text = _ADMIN_ID.sub("", text)
    text = _ADMIN_LAW_NO.sub("", text)
    # 조항 참조는 본문에서 별도 검증한다. 제한 문장은 해당 조항의
    # 범위를 더 넓히지 않고 별도 원문 확인 대상으로 남긴다.
    text = _LAW_LOCATOR.sub(
        lambda m: "해당 조문의" if m.group().endswith("의") else "해당 조문", text
    )
    text = _LAW_PART.sub(lambda m: "해당 조항의" if m.group().endswith("의") else "해당 조항", text)
    return re.sub(r"\s+", " ", text).strip()


def _period(text: str) -> str:
    return text if _APPEND_PERIOD.search(text) else text + "."


def _scope_origin(text: str) -> str:
    """출처 설명은 적용 범위 표기로만 사용한다."""
    clean = _admin_free(text)
    clean = re.sub(r"^법률\s+(?=\S+법\s)", "", clean)
    # 날짜·법률번호·조문만으로 된 머리 문장은 식별 정보다.
    # 나머지 의미 범위는 전부 남겨야 한다.
    return _period(clean)


def _condition(text: str) -> str:
    clean = _admin_free(text)
    # metadata의 가능성/예외는 기술·법률 사실을 새로 진술하지 않고
    # 해당 가능성 또는 예외의 원문 확인으로 제한한다.
    existence = _POSSIBLE_EXISTENCE.fullmatch(clean)
    if existence:
        clean = existence[1] + " 여부는 별도 확인하며 " + existence[2]
    # 금지 술어를 명확하게 유지하는 문법 변환. 기존 위험 승인
    # 정규식의 완전한 부정 표현을 우회하거나 변경하지 않는다.
    clean = clean.replace("원인 확정이 불가능하다.", "원인을 확정할 수 없다.")
    possible = _OPTIONAL_LEGAL_ACTION.fullmatch(clean)
    if possible:
        clean = possible[1] + "할 수 있는지는 별도 원문 확인이 필요하다."
    # 의무 주체/상대는 이미 선택 기술 본문에 있는 범위와 독립
    # 검토에서 일치해야 하며 범위 표현으로만 제시한다.
    if clean.endswith("이다."):
        clean = clean[:-3] + "인 범위에 한정한다."
    return _period(clean)


def _restrictions(match: EvidenceMatch) -> tuple[str, ...] | None:
    """None은 검증 불가, ()는 이 모듈 대상이 아닌 일반 근거."""
    if match.support not in {"direct", "conditional"} or not validation._usable_evidence(
        match.evidence
    ):
        return None
    if not _is_overlay(match):
        return ()
    policy = _canonical_policy(match)
    if policy is None or not _metadata_safe(match):
        return None
    source = match.evidence.applicability
    conditions = policy.get("conditions")
    exclusions = policy.get("exclusions")
    if (
        not isinstance(conditions, list)
        or not conditions
        or not isinstance(exclusions, list)
        or not exclusions
    ):
        return None
    suffix = _CONDITIONS + " / ".join(conditions)
    if not source.startswith(_PREFIX) or not source.endswith(suffix):
        return None
    origin = source[len(_PREFIX) : -len(suffix)]
    if not origin.strip() or _CONDITIONS in origin:
        return None
    raw = [origin, *conditions, *exclusions]
    # 실제 substantive metadata가 가려지거나 링크를 포함하면
    # 잘라서 조건을 새로 만들어내지 않는다.
    if any(not x.strip() or _protected(x) or _UNSAFE_METADATA.search(x) for x in raw):
        return None
    parts = [_scope_origin(origin), *(_condition(x) for x in conditions)]
    parts.extend(
        _period(_admin_free(x))
        for x in exclusions
        if not (
            x.startswith(_ADMIN_PREFIX) or x in _ADMIN_EXACT or _INTERNAL_REGISTRATION.fullmatch(x)
        )
    )
    unique = tuple(dict.fromkeys(parts))
    # 의미 있는 값은 임의로 생략하지 않는다. 남은 숫자나 PII,
    # URL, 검증되지 않은 어구는 전체 제한 조합을 실패시킨다.
    if not unique or any(
        not x.strip(". ")
        or _protected(x)
        or _UNSAFE_METADATA.search(x)
        or any(ch.isnumeric() for ch in unicodedata.normalize("NFKC", x))
        for x in unique
    ):
        return None
    rendered = _SCOPE_LABEL + " ".join(unique)
    body = validation.evidence_text(match.evidence)
    if r21_validation._numeric(
        rendered,
        body,
        "",
        "conditional",
        selected_span_text=body,
        authority=match.evidence.authority,
    ):
        return None
    return unique


def scope_requirements(match: EvidenceMatch) -> list[str]:
    """실제 조합에 필요한 원문 유래 제한 문장. 기술 proof ID가 아니다."""
    return list(_restrictions(match) or ())


def scope_text(match: EvidenceMatch) -> str:
    """검증된 제한의 일관된 본문 표기; 불명확하면 빈 문자열."""
    requirements = _restrictions(match)
    return _SCOPE_LABEL + " ".join(requirements) if requirements else ""


def scope_issue(text: str, match: EvidenceMatch) -> str | None:
    """실제 최종 주장 본문에서 완전한 canonical 제한을 다시 확인한다."""
    if _protected(text) or not text.strip() or len(text) > _MAX_TEXT:
        return "r25_invalid_scope_body"
    requirements = _restrictions(match)
    if requirements is None:
        return "r25_scope_unverified"
    if not requirements:
        return None if _SCOPE_LABEL not in text else "r25_scope_unverified"
    suffix = _SCOPE_LABEL + " ".join(requirements)
    if text.count(_SCOPE_LABEL) != 1 or not text.endswith(" " + suffix):
        return "r25_scope_missing"
    body = text[: -len(suffix)].strip()
    return None if any(ch.isalnum() for ch in body) else "r25_scope_missing"


def compose_text(body: str, match: EvidenceMatch) -> str:
    """생성 기술문을 보존하며 검증 가능한 같은 출처 제한만 덧붙인다."""
    if _protected(body) or not body.strip() or len(body) > _MAX_TEXT:
        return ""
    body = body.strip()
    requirements = _restrictions(match)
    if requirements is None:
        return ""
    if not requirements:
        return body if scope_issue(body, match) is None else ""
    if _SCOPE_LABEL in body:
        return body if scope_issue(body, match) is None else ""
    result = _period(body) + " " + _SCOPE_LABEL + " ".join(requirements)
    return result if scope_issue(result, match) is None else ""
