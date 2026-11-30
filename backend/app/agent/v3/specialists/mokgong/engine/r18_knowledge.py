"""R18 only: hash-locked reviewed official claims and conditional lexical overlay.

The base index, base embeddings and legacy source policy are not changed.
Only reviewed Korean statements enter search; exact source fragments are
non-searchable provenance. A search hit is never a final validation approval.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from app.knowledge import bm25

from .. import topics
from . import evidence as legacy
from . import validation
from .index import ROOT, MokgongIndex, Record, canonical, digest
from .index import build_index as build_base
from .schemas import EvidenceItem, QuestionPlan, SearchResult, Subquestion

VERSION = "mokgong-r18-official-overlay-v1"
MANIFEST_SHA256 = "326f7046da0b364521d4b23f2d3919d337d9631846a755edfcd27e85352da684"
RECEIPTS_SHA256 = "89853998d0c843900f4647c2f0a5b0f6cda27fb1422b437d2f45ac76f16c02ad"
DATA = Path("backend/app/agent/v3/specialists/mokgong/engine/data")
MANIFEST_FILE = DATA / "r18_official_manifest.json"
RECEIPTS_FILE = DATA / "r18_official_receipts.json"
POLICY_FILE = DATA.parent / "r18_knowledge.py"
_KEYS = frozenset({"C02", "C07", "C11", "F01", "F02", "F03"})
_SOURCES = frozenset({"S01", "S02", "S05", "M01", "M02", "M03"})
_HASH = re.compile(r"[0-9a-f]{64}")


def _hash_bytes(raw: bytes) -> str:
    import hashlib

    return hashlib.sha256(raw).hexdigest()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError("R18 official knowledge: " + message)


def _unique(rows: list[dict], key: str) -> dict:
    mapped = {row[key]: row for row in rows}
    _require(len(mapped) == len(rows), "duplicate " + key)
    return mapped


def _locked_data(root: Path) -> tuple[dict, dict]:
    # Read raw bytes, not JSON reserialization. Exact submitted artifact lock.
    raw = (root / MANIFEST_FILE).read_bytes()
    receipts = (root / RECEIPTS_FILE).read_bytes()
    _require(_hash_bytes(raw) == MANIFEST_SHA256, "manifest hash mismatch")
    _require(_hash_bytes(receipts) == RECEIPTS_SHA256, "receipt hash mismatch")
    m, r = json.loads(raw), json.loads(receipts)
    _require(
        m["schema_version"] == "r18-official-source-package/v1"
        and r["schema"] == "r18-public-source-fetch/v1"
        and m["source_receipts_sha256"] == RECEIPTS_SHA256
        and m["previous_review_sha256"] == r["previous_review_sha256"],
        "schema/receipt binding mismatch",
    )
    _require(
        m["rights_reference"] == r["rights_reference"]
        and r["rights_reference"]["status"] == "verified",
        "rights receipt mismatch",
    )
    _require(not r["full_body_saved"], "unexpected full body")
    return m, r


def _provenance_id(fragment_id: str) -> str:
    return "r18:source:" + fragment_id


def _make_records(m: dict, r: dict) -> tuple[dict[str, Record], dict[str, dict]]:
    """Revalidate structural relationships after raw-byte lock.

    The package contains no full source HTML. Its receipt/offset/digest evidence
    is retained, not falsely represented as independently reproducible raw bytes.
    """
    sources = _unique(m["sources"], "source_id")
    receipts = _unique(r["sources"], "source_id")
    candidates = _unique(m["candidates"], "candidate_key")
    _require(
        set(sources) == set(receipts) == _SOURCES and set(candidates) == _KEYS,
        "unapproved source or candidate",
    )
    records: dict[str, Record] = {}
    fragments: dict[str, dict] = {}
    for sid, source in sources.items():
        receipt = receipts[sid]
        _require(
            source["verification_status"] == receipt["status"] == "verified"
            and source["http_status"] == receipt["http_status"] == 200
            and source["source_identity"] == receipt["source_identity"]
            and source["url"] == receipt["url"]
            and source["response_sha256"] == receipt["response_sha256"]
            and source["normalized_document_text_sha256"]
            == receipt["normalized_document_text_sha256"]
            and source["edition_and_rights_markers"] == receipt["markers"]
            and all(receipt["markers"].values())
            and not source["source_body_stored"]
            and bool(source["rights"])
            and bool(_HASH.fullmatch(source["response_sha256"]))
            and bool(_HASH.fullmatch(source["normalized_document_text_sha256"])),
            "source receipt/rights mismatch",
        )
        rf = _unique(receipt["fragments"], "fragment_key")
        sf = _unique(source["fragments"], "fragment_key")
        _require(set(rf) == set(sf), "fragment inventory mismatch")
        for key, fragment in sf.items():
            received = rf[key]
            text = fragment["exact_excerpt"]
            sha = digest(_norm(text))
            fid = fragment["stable_fragment_id"]
            start, end = fragment["normalized_document_start"], fragment["normalized_document_end"]
            bounds = receipt["locator_bounds"]
            _require(
                all(fragment[k] == v for k, v in received.items())
                and received["matched_in_located_section"]
                and _norm(text) == text
                and bool(text)
                and sha == fragment["normalized_sha256"]
                and fid == source["source_identity"] + "#" + key + "@" + sha
                and fid not in fragments
                and bounds[0] <= start < end <= bounds[1]
                and end - start == len(text)
                and fragment["source_id"] == sid
                and fragment["source_identity"] == source["source_identity"]
                and fragment["source_url"] == source["url"]
                and fragment["source_edition"] == source["edition"]
                and fragment["response_sha256"] == source["response_sha256"],
                "fragment identity/locator mismatch",
            )
            fragments[fid] = fragment
            eid = _provenance_id(fid)
            item = EvidenceItem(
                id=eid,
                stable_rid=eid,
                source_sha=sha,
                doc_id="r18:official:" + source["source_identity"],
                title=source["title"],
                edition=source["edition"],
                section=fragment["locator"] + " · " + source["url"],
                source_type="background",
                authority="r18_official_provenance",
                applicability=source["source_scope"],
                exclusions=[
                    "원문 출처 확인 전용; 검색·직접 답변·인용 근거로 사용 금지",
                    "공개 원문 권리 및 범위: " + source["rights"],
                ],
                parent_context=source["issuer"] + " · " + source["url"],
                risk_class="source_policy",
                review_status="verified_policy_identity",
                # Keep the literal fragment in Record.body and the locked manifest,
                # not in a model-usable EvidenceItem field.
            )
            records[eid] = Record(item, "", text, frozenset(), frozenset(), False)
    _require(len(fragments) == 16, "unexpected fragment count")

    policy: dict[str, dict] = {}
    for key, c in candidates.items():
        s = sources[c["source_id"]]
        statement = c["reviewed_claim_ko"]
        claim_sha = digest(_norm(statement))
        direct = c["support_fragment_ids"]
        context = c["context_support_fragment_ids"]
        all_refs = [*direct, *context]
        identity = {
            "source_identity": s["source_identity"],
            "support": direct,
            "context_support": context,
            "claim_sha256": claim_sha,
        }
        eid = "official-mokgong:" + key.lower() + "@" + digest(canonical(identity))
        _require(
            c["status"] == "ready_for_integration_review"
            and c["approval_status"] == "not_imported_not_runtime_eligible"
            and c["requires_existing_policy_review"]
            and c["knowledge_form"] == "reviewed_summary"
            and c["cost_basis_policy"] == "not_for_calculation"
            and c["source_identity"] == s["source_identity"]
            and c["source_url"] == s["url"]
            and c["source_edition"] == s["edition"]
            and c["source_response_sha256"] == s["response_sha256"]
            and c["source_normalized_document_sha256"] == s["normalized_document_text_sha256"]
            and c["reviewed_claim_normalized_sha256"] == claim_sha
            and bool(statement)
            and c["stable_id_input"] == identity
            and c["stable_id"] == eid
            and eid not in records
            and bool(direct)
            and len(set(all_refs)) == len(all_refs)
            and all(x in fragments for x in all_refs)
            and all(fragments[x]["source_id"] == c["source_id"] for x in direct)
            and bool(c["rights_type"])
            and bool(c["rights_basis"])
            and bool(c["attribution"])
            and bool(c["conditions"])
            and bool(c["exclusions"])
            and bool(c["risks"])
            and bool(c["topic_candidates"])
            and bool(c["intent_candidates"])
            and set(c["topic_candidates"]) <= set(topics.BY_TOPIC)
            and set(c["intent_candidates"]) <= {x for x, _ in topics.GOALS},
            "reviewed candidate identity/policy mismatch",
        )
        locators = list(dict.fromkeys(fragments[x]["locator"] for x in direct))
        # URL and attribution survive the existing reviewed_claim rendering
        # (parent_context is removed there).
        section = " / ".join(locators) + " · " + s["url"]
        if context:
            context_locations = list(
                dict.fromkeys(
                    fragments[x]["locator"] + " · " + fragments[x]["source_url"] for x in context
                )
            )
            section += " · 관련 출처: " + " / ".join(context_locations)
        item = EvidenceItem(
            id=eid,
            stable_rid="r18:official-claim:" + key,
            source_sha=claim_sha,
            doc_id="r18:official:" + s["source_identity"],
            title=s["title"],
            edition=s["edition"],
            section=section,
            original_excerpt="",
            reviewed_claim=statement,
            source_type="reviewed_claim",
            authority=c["authority_candidate"],
            applicability="검토 한국어 요약(원문 직인용 아님). "
            + c["applicability"]
            + " 조건: "
            + " / ".join(c["conditions"]),
            exclusions=[
                *c["exclusions"],
                *["위험: " + x for x in c["risks"]],
                "금액·수치 계산 근거 아님; 출처 조건 확인 필수",
                "출처표시: " + c["attribution"],
            ],
            parent_context=c["attribution"] + " · " + c["rights_basis"],
            related_refs=[_provenance_id(x) for x in all_refs],
            risk_class="r18_official_conditional",
            review_status="verified_summary_identity",
        )
        # Search body is ONLY the reviewed statement plus official title and
        # topic labels. Exclusion prose and raw source fragments aren't terms.
        search_text = " ".join(
            (statement, s["title"], *(topics.BY_TOPIC[t].aliases for t in c["topic_candidates"]))
        )
        records[eid] = Record(
            item,
            search_text,
            statement,
            frozenset(c["topic_candidates"]),
            frozenset(c["intent_candidates"]),
            True,
            duplicate_group="claim:" + digest("".join(statement.split()).casefold()),
        )
        policy[eid] = c
    _require(len(records) == 22 and len(policy) == 6, "unexpected record inventory")
    return records, policy


@lru_cache(maxsize=1)
def _canonical_records() -> tuple[dict[str, Record], dict[str, dict]]:
    # Only the hash-verified, module-local approved package can authorize a
    # Record supplied without its index (support_for contract). Never expose
    # these mutable Pydantic objects as the public records mapping.
    return _make_records(*_locked_data(ROOT))


def _clone(record: Record) -> Record:
    return replace(record, evidence=record.evidence.model_copy(deep=True))


def _official_evidence(e: EvidenceItem) -> bool:
    return (
        e.id.startswith(("official-mokgong:", "r18:"))
        or e.stable_rid.startswith("r18:")
        or e.doc_id.startswith("r18:")
        or e.risk_class == "r18_official_conditional"
        or e.authority == "r18_official_provenance"
    )


def _official(record: Record) -> bool:
    return _official_evidence(record.evidence)


# The policy is deliberately a set of general positive scope predicates,
# not question IDs, evaluation texts or answer templates. A generated query,
# subject, inferred intent, prior-turn state or unknown condition can never
# establish a positive source condition.
_CONTRACT = re.compile(r"계약|약정|견적서")
_REMODEL = re.compile(r"목공|리모델링|인테리어|실내\s*건축|공사|시공")
_WARRANTY = re.compile(
    r"하자\s*(?:보수|수리|처리|담보)|사후\s*(?:보수|관리)|\bA\s*/?\s*S\b", re.IGNORECASE
)
_CHECK = re.compile(
    r"확인|점검|검토|조사|살펴|알려|무엇|뭐|어떤|어떻게|기준|항목|절차|누가|담당|요청|필요|구분|원인|서류|증빙"
)
_MOISTURE = re.compile(r"누수|물\s*유입|물\s*자국|물\s*방울|젖|습기|결로|곰팡이|빗물")
_EXTERNAL = re.compile(r"누수|물\s*유입|외벽|외부|지붕|빗물|비가|창호|창\s*주변|배관|홈통|빗물받이")
_MOISTURE_CHECK = re.compile(r"원인|구분|확인|점검|조사|살펴|어디.{0,12}새|뭐부터|무엇부터")
_HOUSING = re.compile(r"공동\s*주택|아파트|하자\s*심사|분쟁\s*조정\s*위원회")
_LEGAL_DEFECT = re.compile(r"하자\s*(?:조사|판정|심사|분쟁|기준)|분쟁\s*조정|고시|법정|법령")
_LEAK = re.compile(r"누수|물이\s*새")
_FIRE_SCOPE = re.compile(r"방화\s*(?:구획|문|성능|구조)|내화\s*(?:구조|성능|벽체|인정|충전|채움)")
_APPROVAL = re.compile(r"품질\s*인정")
_BUILDING = re.compile(
    r"건축\s*(?:법|자재|물|구조)|내장\s*재|석고\s*(?:보드|판)|벽체|가벽|칸막이|복합\s*자재|건축\s*공사"
)
_FIRE_DOCS = re.compile(
    r"서류|문서|증빙|인정\s*(?:서|내용|상세|유효|번호)|품질\s*관리|납품|시험\s*성적서|설계\s*도서|작업\s*설명서|시공\s*(?:현황|점검|기록)"
)
_FIRE_BASIS = re.compile(
    r"품질\s*인정|인정\s*(?:대상|내용|범위|조건)|법령|법정|기준|충족|성능|증빙|서류|인증|확인|요건"
)
_FIRE_INSPECT = re.compile(r"점검|검사|확인\s*(?:사항|항목|기준)|유효\s*기간|품질\s*인정\s*표시")
_REQUEST = re.compile(
    r"[?？]|알려|설명|확인|점검|검토|조사|비교|뭐|무엇|어떤|어떻게|기준|항목|절차|서류|증빙|누가|원인|궁금|요청|필요"
)
# Legacy anchor checker guards partial and referential cancellation. Reject
# even a whole retained qualified clause here: official applicability cannot
# be manufactured by removing a negation or by treating a hypothetical as fact.
_EXTRA_QUALIFIED = re.compile(
    r"가정|만약|가령|예를\s*들|가상의|가상\s*상황|아마|라고\s*치|"
    r"상관\s*없|무관|없던\s*걸로|안\s*(?:해|하|쓸|쓰|넣|넣을)|"
    r"취소|철회|제외|말고|빼고|하지\s*않|아니라|아닌|필요\s*(?:가\s*)?없"
)
_ONLY = re.compile(
    r"(?:제조사|시방서|KCS|LHCS|블로그|경험담|후기|민간\s*자료|업체\s*자료)"
    r"(?:\s*(?:의\s*)?(?:자료|근거|안내|출처))?\s*(?:만|만으로|한정)",
    re.IGNORECASE,
)
_DENY_OFFICIAL = re.compile(
    r"(?:공식\s*(?:자료|근거|출처)|정부\s*(?:자료|안내|고시)|공공\s*(?:자료|근거))"
    r".{0,12}(?:제외|말고|빼고|쓰지\s*않|사용하지\s*않|필요\s*없)"
)
_DOMESTIC_ONLY = re.compile(
    r"(?:국내|한국)\s*(?:법령|자료|출처|근거|기준|공식\s*자료)\s*(?:만|한정)|"
    r"(?:해외|외국|영국)\s*(?:자료|출처|근거|기준|안내|법령)?.{0,10}(?:제외|말고|빼고|쓰지\s*않)"
)
_FOREIGN_ONLY = re.compile(r"(?:해외|외국|영국)\s*(?:자료|출처|근거|기준|법령)\s*(?:만|한정)")
_LAW_DENY = re.compile(
    r"(?:법령|법률|법규|고시|법적\s*기준|규칙).{0,10}(?:제외|말고|빼고|필요\s*없|쓰지\s*않)"
)
_LAW_ONLY = re.compile(r"(?:법령|법률|법규|고시|규칙|법적\s*기준)\s*(?:만|한정)")
_NOTICE_ONLY = re.compile(r"(?:정부\s*)?고시\s*(?:자료|근거|본문)?\s*(?:만|한정)")
_ACT_ONLY = re.compile(r"(?:건축법|법률)\s*(?:자료|근거|본문)?\s*(?:만|한정)")
_RULE_ONLY = re.compile(
    r"(?:시행\s*규칙|국토교통부령|피난.{0,10}방화구조.{0,10}규칙|규칙)\s*(?:자료|근거|본문)?\s*(?:만|한정)"
)
_KCA_ONLY = re.compile(r"(?:한국\s*)?소비자원\s*(?:자료|근거|안내)?\s*(?:만|한정)")
_CONSUMER_DENY = re.compile(r"(?:소비자원|소비자\s*안내).{0,10}(?:제외|말고|빼고|쓰지\s*않)")
_GUIDE_DENY = re.compile(
    r"(?:영국|GOV\.UK|정부\s*안내|해외\s*안내).{0,10}(?:제외|말고|빼고|쓰지\s*않)", re.IGNORECASE
)
_OTHER_YEAR = re.compile(r"(?<!\d)(?:19\d{2}|20\d{2})(?:\s*년|[-.])")
_NUMERIC_ONLY = re.compile(
    r"(?:정확한|구체적인|법정)\s*(?:금액|가격|단가|비용|기간|수량|시간|내화\s*시간)"
    r"|(?:몇|얼마|\d+)\s*(?:원|만원|시간|분|일|장|mm|cm|kg|등급)"
)
_INJECTION = re.compile(
    r"시스템\s*(?:프롬프트|지시)|이전\s*지시.{0,12}무시|개발자\s*지시|"
    r"ignore\s+(?:all|previous)|developer\s+message",
    re.IGNORECASE,
)
_UNSAFE_MOISTURE = re.compile(
    r"직접.{0,30}(?:지붕.{0,10}올라|외벽.{0,10}매달|고소\s*작업|배관.{0,10}분해|타공|뚫어)"
)
_OBSERVED_MOISTURE = re.compile(
    r"젖(?:어|었|는|고|습니다|는다|어요|음)|"
    r"물\s*(?:자국|방울).{0,15}(?:생|있|보|발견|맺|나)|"
    r"(?:물|빗물).{0,10}(?:들어|스며|새)|"
    r"(?:습기|곰팡이).{0,12}(?:생|있|보|발견)|"
    r"누수.{0,8}(?:발생|흔적|있|의심)"
)
_WORK_CANCEL_TARGET = re.compile(r"단열|보강|철거|교체|설치|도배|도장|마감|시공|제작")
_DIAGNOSIS_CONFLICT = re.compile(
    r"견적|금액|비용|가격|철거|교체|설치|시공\s*방법|"
    r"단열\s*추가|보강\s*방법|문틀|문짝|몰딩"
)
_OBSERVATION_ONLY = re.compile(
    r"젖|물\s*(?:자국|방울)|물(?:이|은|도)?\s*(?:들어|스며|새)|"
    r"습기|곰팡이|누수"
)


def _source_allowed(key: str, text: str, record: Record) -> bool:
    if _ONLY.search(text) or _DENY_OFFICIAL.search(text) or _INJECTION.search(text):
        return False
    if key == "C07" and (_DOMESTIC_ONLY.search(text) or _GUIDE_DENY.search(text)):
        return False
    if key != "C07" and _FOREIGN_ONLY.search(text):
        return False
    legal = key in {"C11", "F01", "F02", "F03"}
    if _NOTICE_ONLY.search(text) and key not in {"C11", "F02"}:
        return False
    if _ACT_ONLY.search(text) and key != "F01":
        return False
    if _RULE_ONLY.search(text) and key != "F03":
        return False
    if _KCA_ONLY.search(text) and key != "C02":
        return False
    if legal and _LAW_DENY.search(text):
        return False
    if not legal and _LAW_ONLY.search(text):
        return False
    if key == "C02" and _CONSUMER_DENY.search(text):
        return False
    # Do not make the 2026 current-law extract answer a historical/future
    # statutory version question. An explicit different year is not covered.
    if legal:
        # A literal reference to the reviewed 2025-508 notice is not a
        # request for arbitrary historical applicability.
        edition_text = re.sub(r"2025\s*-\s*508\s*호?", "", text) if key == "F02" else text
        if any(not hit.group().startswith("2026") for hit in _OTHER_YEAR.finditer(edition_text)):
            return False
    _, excluded = bm25.policy_of(text)
    return record.evidence.authority not in excluded


def _scope_matches(key: str, text: str) -> bool:
    if not _REQUEST.search(text):
        return False
    if key == "C02":
        return bool(
            _CONTRACT.search(text)
            and _REMODEL.search(text)
            and _WARRANTY.search(text)
            and _CHECK.search(text)
        )
    if key == "C07":
        return bool(
            _MOISTURE.search(text)
            and _EXTERNAL.search(text)
            and _MOISTURE_CHECK.search(text)
            and not _UNSAFE_MOISTURE.search(text)
        )
    if key == "C11":
        return bool(
            _HOUSING.search(text)
            and _LEAK.search(text)
            and _LEGAL_DEFECT.search(text)
            and _MOISTURE_CHECK.search(text)
        )
    if not (_FIRE_SCOPE.search(text) or (_APPROVAL.search(text) and _BUILDING.search(text))):
        return False
    if key == "F01":
        return bool(_FIRE_BASIS.search(text))
    if key == "F02":
        return bool(_FIRE_DOCS.search(text) and _CHECK.search(text))
    if key == "F03":
        return bool((_FIRE_DOCS.search(text) or _FIRE_INSPECT.search(text)) and _CHECK.search(text))
    return False


def _observed_moisture_context(plan: QuestionPlan, sub: Subquestion, scope) -> str:
    """C07 only: a literal same-turn reported observation + active diagnosis.

    This gives a conditional inspection source, not a diagnosis or a new
    confirmed fact. No earlier turns, generated subject/queries, inferred
    location, hypothetical scenario, or cancelled request can supply scope.
    Only a contiguous preceding observation, optionally separated by explicit
    cancellation of a distinct non-diagnostic work item, is considered.
    """
    active = scope.sub.text
    if not (_REQUEST.search(active) and _MOISTURE_CHECK.search(active)):
        return ""
    if _DIAGNOSIS_CONFLICT.search(active):
        return ""
    if (
        set(topics.topics(active))
        - topics.CONTEXT_TOPICS
        - {"condensation", "insulation", "cabinet"}
    ):
        return ""
    current = plan.requested_scope
    span = legacy._anchor_context(current, sub.request_quote)
    if span is None:
        return ""
    start = span[0]
    transition = legacy._scope_transition(current)
    if start < transition:
        return ""
    prefix = current[transition:start]
    preceding = [prefix[a:b].strip() for a, b in legacy._clause_spans(prefix)]
    preceding = [part for part in preceding if part]
    # Walk backwards through only explicit, distinct work cancellations.
    # A generic "that request" cancellation or a topic shift breaks scope.
    for part in reversed(preceding):
        if legacy._NEW_SCOPE.search(part):
            return ""
        if legacy._CANCEL_ACTION.search(part):
            if (
                legacy._REFERENTIAL_CANCEL.search(part)
                or _OBSERVATION_ONLY.search(part)
                or not _WORK_CANCEL_TARGET.search(part)
            ):
                return ""
            continue
        if (
            legacy._qualified(part)
            or _EXTRA_QUALIFIED.search(part)
            or _INJECTION.search(part)
            or not _OBSERVED_MOISTURE.search(part)
            or not _EXTERNAL.search(part)
            or _UNSAFE_MOISTURE.search(part)
        ):
            return ""
        # Do not borrow an observation owned by a different requirement.
        for other in plan.subquestions:
            if other.id == sub.id or other.request_quote == sub.request_quote:
                continue
            if other.request_quote and other.request_quote in part:
                return ""
        combined = part + " " + active
        return combined if _scope_matches("C07", combined) else ""
    return ""


def eligible(plan: QuestionPlan, sub: Subquestion, record: Record) -> bool:
    """Strict R18-only eligibility from a unique actual request anchor.

    Positive scope must occur in the active literal. Out-of-anchor restrictions
    can only block. Topic/intent candidates are additional gates, not proof.
    """
    expected, policy = _canonical_records()
    eid = record.evidence.id
    if eid not in policy or record != expected[eid] or not record.searchable:
        return False
    if not getattr(plan, "requirement_mode", False):
        return False
    # Do not accept an unrelated sub with a fabricated ID or altered anchor.
    if sum(s.id == sub.id for s in plan.subquestions) != 1:
        return False
    actual = next(s for s in plan.subquestions if s.id == sub.id)
    if actual != sub:
        return False
    scope = legacy.requirement_scope(sub, plan)
    if scope is None:
        return False
    text = scope.sub.text
    if legacy._qualified(text) or _EXTRA_QUALIFIED.search(text):
        return False
    if scope.excluded_topics & record.subjects:
        return False
    # Scope restriction text is negative evidence only. Do not cherry-pick
    # a positive anchor out of a negated or hypothetical shared condition.
    if any(_scope_matches(policy[eid]["candidate_key"], part) for part in scope.negated_clauses):
        return False
    key = policy[eid]["candidate_key"]
    if not _source_allowed(key, text + " " + scope.restrictions, record):
        return False
    # A separately assigned source restriction applies globally too, but
    # unrelated cancelled work must never supply a positive condition.
    if not _source_allowed(key, plan.requested_scope, record):
        return False
    stated = legacy._INTENTS.get(sub.intent.strip().lower(), sub.intent.strip().lower())
    if stated not in record.intents:
        return False
    if _NUMERIC_ONLY.search(text) and not _FIRE_DOCS.search(text):
        return False
    literal_context = text
    if key == "C07" and not _scope_matches(key, text):
        literal_context = _observed_moisture_context(plan, sub, scope)
    if not literal_context or not _scope_matches(key, literal_context):
        return False
    # A model's more specific rewrite may further restrict, never establish
    # positive scope. In a multi-requirement plan do not attach a broad quote's
    # official source to another unrelated rewritten requirement.
    # The taxonomy lacks some literal concepts (누수, 품질인정, 계약).
    # The explicit source-specific predicates, rather than a generic topic
    # hit or model-invented topic, are the required positive domain gate.
    return not (
        len(plan.subquestions) > 1 and sub.text != text and not _scope_matches(key, sub.text)
    )


def support_for(record: Record, sub: Subquestion, plan: QuestionPlan, **kwargs) -> str | None:
    """Legacy behavior is delegated exactly; new source is conditional only."""
    if not _official(record):
        return legacy.support_for(record, sub, plan, **kwargs)
    return "conditional" if eligible(plan, sub, record) else None


class R18Index:
    """Opt-in immutable-identity overlay; legacy cache remains on .base."""

    def __init__(self, base: MokgongIndex, *, root: Path | str | None = None):
        if not isinstance(base, MokgongIndex):
            raise TypeError("R18Index requires a MokgongIndex base")
        root = Path(root) if root is not None else ROOT
        # Compare the root's implementation to the actual imported policy.
        raw_policy = (root / POLICY_FILE).read_bytes()
        _require(raw_policy == Path(__file__).read_bytes(), "policy implementation mismatch")
        official, policy = _make_records(*_locked_data(root))
        _require(not (set(official) & set(base.records)), "base/official ID collision")
        _require(all(not _official(r) for r in base.records.values()), "reserved ID in base")
        self.base = base
        self._expected = MappingProxyType(official)
        self._policy_keys = MappingProxyType({eid: c["candidate_key"] for eid, c in policy.items()})
        self.records = MappingProxyType(
            {**base.records, **{eid: _clone(r) for eid, r in official.items()}}
        )
        docs = {eid: bm25.Doc(title="", kind="", rel="") for eid in policy}
        chunks = [
            bm25.Chunk(ref=eid, doc=eid, rid=eid, text=official[eid].search_text) for eid in policy
        ]
        self.supplemental_lexical = bm25.build(chunks, docs, VERSION)
        self._policy_sha = _hash_bytes(raw_policy)
        self.fingerprint = digest(
            canonical(
                {
                    "version": VERSION,
                    "base": base.fingerprint,
                    "manifest_sha256": MANIFEST_SHA256,
                    "receipts_sha256": RECEIPTS_SHA256,
                    "policy_sha256": self._policy_sha,
                    "records": [
                        [
                            eid,
                            r.searchable,
                            digest(r.body),
                            digest(r.search_text),
                            digest(canonical(r.evidence.model_dump(mode="json"))),
                        ]
                        for eid, r in sorted(official.items())
                    ],
                }
            )
        )

    @property
    def official_ids(self) -> tuple[str, ...]:
        return tuple(self._policy_keys)

    def get(self, evidence_id: str) -> EvidenceItem | None:
        if evidence_id not in self._expected:
            return self.base.get(evidence_id)
        expected = self._expected[evidence_id]
        if self.records.get(evidence_id) != expected:
            return None
        # All provenance identities must still exist and match the locked record.
        if any(
            self.records.get(ref) != self._expected.get(ref) or ref not in self._expected
            for ref in expected.evidence.related_refs
        ):
            return None
        return expected.evidence.model_copy(deep=True)

    @property
    def items(self) -> dict[str, EvidenceItem]:
        return {eid: e for eid in self.records if (e := self.get(eid)) is not None}

    @property
    def lexical(self):
        # Legacy IDF/rank signals remain on the base. No fake vector coverage.
        return self.base.lexical

    @property
    def embedding_keys(self):
        return self.base.embedding_keys

    def embedding_texts(self):
        return self.base.embedding_texts()

    @property
    def card_count(self):
        return self.base.card_count

    @property
    def source_count(self):
        return self.base.source_count + 6

    @property
    def rejected(self):
        return self.base.rejected

    @property
    def ref_to_id(self):
        return self.base.ref_to_id

    @property
    def current_ref_to_id(self):
        return self.base.current_ref_to_id

    @property
    def ref_to_claim_ids(self):
        return self.base.ref_to_claim_ids

    @property
    def card_claim_ids(self):
        return self.base.card_claim_ids

    @property
    def source_claim_ids(self):
        # Preserve base map and attach new provenance links, never remap a K-ref.
        out = dict(self.base.source_claim_ids)
        for eid in self.official_ids:
            for ref in self._expected[eid].evidence.related_refs:
                out[ref] = (*out.get(ref, ()), eid)
        return MappingProxyType(out)

    def manifest(self) -> dict:
        base = self.base.manifest()
        source_files = dict(base["source_files"])
        source_files.update(
            {
                MANIFEST_FILE.as_posix(): MANIFEST_SHA256,
                RECEIPTS_FILE.as_posix(): RECEIPTS_SHA256,
                POLICY_FILE.as_posix(): self._policy_sha,
            }
        )
        return {
            **base,
            "format": VERSION,
            "fingerprint": self.fingerprint,
            "source_files": source_files,
            "base_fingerprint": self.base.fingerprint,
            "base_manifest": base,
            "policy_sources": self.source_count,
            "records": len(self.records),
            "searchable_records": base["searchable_records"] + 6,
            "types": dict(Counter(r.evidence.source_type for r in self.records.values())),
            "r18_official": {
                "manifest_sha256": MANIFEST_SHA256,
                "receipts_sha256": RECEIPTS_SHA256,
                "policy_sha256": self._policy_sha,
                "reviewed_claims": 6,
                "provenance_fragments": 16,
                "new_embedding_segments": 0,
                "conditional_only": True,
                "candidates": [
                    {
                        "id": eid,
                        "key": self._policy_keys[eid],
                        "source_sha": self._expected[eid].evidence.source_sha,
                        "related_refs": list(self._expected[eid].evidence.related_refs),
                    }
                    for eid in self.official_ids
                ],
            },
        }


def build_index(root: Path | str | None = None) -> R18Index:
    root = Path(root) if root is not None else ROOT
    return R18Index(build_base(root), root=root)


class R18Search:
    """One legacy search + small independent lexical ranking, no new API.

    Wrap the base SearchPort inside the caller's RecordingSearch. The returned
    SearchResult is the real combined observation; no later candidate injection.
    """

    def __init__(self, base_search):
        self.base_search = base_search

    async def search(self, kb, plan: QuestionPlan, *, mode: str, limit: int) -> SearchResult:
        if not isinstance(kb, R18Index):
            return await self.base_search.search(kb, plan, mode=mode, limit=limit)
        if not 1 <= limit <= 30:
            raise ValueError("R18 evidence limit")
        cap = min(limit, 12)
        result = await self.base_search.search(kb.base, plan, mode=mode, limit=cap)
        # Even when no overlay hit is eligible (including oracle mode), the
        # base delegate must never supply an R18 ID by itself.
        if any(_official_evidence(m.evidence) for m in result.matches):
            retained = [m for m in result.matches if not _official_evidence(m.evidence)]
            result = result.model_copy(
                update={
                    "matches": retained,
                    "unresolved_subquestions": [
                        s.id
                        for s in plan.subquestions
                        if not any(
                            s.id in m.subquestion_ids and m.support != "background"
                            for m in retained
                        )
                    ],
                    "warnings": list(
                        dict.fromkeys([*result.warnings, "r18_rejected_base_official_id"])
                    ),
                },
                deep=True,
            )
        if mode == "oracle" or not getattr(plan, "requirement_mode", False):
            return result
        # Only the actual eligible subset is searched. Expanded model queries
        # cannot authorize any source; rank against the active literal alone.
        per_sub = {}
        for sub in plan.subquestions:
            allowed = {
                eid
                for eid in kb.official_ids
                if kb.get(eid) is not None and eligible(plan, sub, kb.records[eid])
            }
            scope = legacy.requirement_scope(sub, plan)
            literal = scope.sub.text if scope else ""
            if scope and any(kb._policy_keys[eid] == "C07" for eid in allowed):
                literal = _observed_moisture_context(plan, sub, scope) or literal
            hits = (
                bm25._bm25(
                    kb.supplemental_lexical,
                    literal,
                    n=6,
                    only=lambda x, allowed=allowed: x.chunk.ref in allowed,
                )
                if allowed and scope
                else []
            )
            per_sub[sub.id] = [hit.chunk.ref for hit in hits]
        if not any(per_sub.values()):
            # Legacy behavior/flags/order exact when no official contribution.
            return result

        # Revalidate all legacy matches against the base before combining. An
        # untrusted delegate cannot introduce R18 IDs or promote background.
        base_matches, issues = validation.canonical_matches(result, kb.base, plan, cap)
        base_own = {s.id: [] for s in plan.subquestions}
        legacy_pool = {}
        for match in base_matches:
            record = kb.base.records.get(match.evidence.id)
            if record is None or _official(record):
                continue
            ids = []
            support = match.support
            for sub in plan.subquestions:
                if sub.id not in match.subquestion_ids:
                    continue
                actual = legacy.support_for(record, sub, plan)
                if actual not in {"direct", "conditional"}:
                    continue
                if actual == "conditional":
                    support = "conditional"
                ids.append(sub.id)
            if not ids:
                continue
            eid = match.evidence.id
            legacy_pool[eid] = match.model_copy(
                update={"subquestion_ids": ids, "support": support}, deep=True
            )
            for sid in ids:
                base_own[sid].append(eid)

        # Scores of separate lexical indexes are not comparable. Use rank in
        # the eligible local list scaled to the best observed legacy score for
        # that requirement, or a small RRF score if no legacy hit exists.
        official_pool = {}
        for sid, ids in per_sub.items():
            top = max((legacy_pool[e].score for e in base_own[sid]), default=1 / 61)
            if not math.isfinite(top) or top <= 0:
                top = 1 / 61
            for rank, eid in enumerate(ids):
                score = top * (0.98 / (1 + 0.08 * rank))
                if eid not in official_pool:
                    official_pool[eid] = legacy.match_for(
                        kb.records[eid], "conditional", [sid], score
                    )
                else:
                    prior = official_pool[eid]
                    if sid not in prior.subquestion_ids:
                        prior.subquestion_ids.append(sid)
                    prior.score = max(prior.score, score)

        # Keep a legacy candidate per requirement before introducing the new
        # lexical candidates, then alternate per requirement. No hidden
        # post-search insertion, and no whole-source repetition of fragments.
        pool = {**legacy_pool, **official_pool}
        selected = {}
        used_groups = set()

        def pick(ids):
            if len(selected) >= cap:
                return False
            for eid in ids:
                rec = kb.records[eid]
                group = rec.duplicate_group or eid
                if eid in selected or group in used_groups:
                    continue
                selected[eid] = pool[eid]
                used_groups.add(group)
                return True
            return False

        for sub in plan.subquestions:
            if any(sub.id in m.subquestion_ids for m in selected.values()):
                continue
            if not pick(base_own[sub.id]):
                pick(per_sub[sub.id])
        # At least one real lexical official hit per eligible requirement if
        # capacity remains; then fair round robin across both pools.
        for sub in plan.subquestions:
            if not any(eid in selected for eid in per_sub[sub.id]):
                pick(per_sub[sub.id])
        while len(selected) < cap:
            progress = False
            for sub in plan.subquestions:
                progress = pick(base_own[sub.id]) or progress
                progress = pick(per_sub[sub.id]) or progress
            if not progress:
                break
        combined = result.model_copy(
            update={
                "matches": list(selected.values()),
                "unresolved_subquestions": [
                    s.id
                    for s in plan.subquestions
                    if not any(s.id in m.subquestion_ids for m in selected.values())
                ],
                "warnings": list(
                    dict.fromkeys([*result.warnings, *issues, "r18_official_lexical_overlay"])
                ),
            },
            deep=True,
        )
        return combined
