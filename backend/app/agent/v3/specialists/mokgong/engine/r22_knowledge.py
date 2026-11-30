"""R22 전용 검토 명제 증분 색인. 원문·벡터·기존 정책은 변경하지 않는다."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from app.knowledge import bm25

from .. import topics
from . import evidence as legacy
from . import r18_knowledge as prior_policy
from .index import ROOT, Record, canonical, digest
from .schemas import EvidenceItem, EvidenceMatch, QuestionPlan, Subquestion

VERSION = "mokgong-r22-reviewed-overlay-v1"
MANIFEST_SHA256 = "37091dfc6a5c65293b8e3d431b5f910606fe41770e19bd286677e196030225eb"
RECEIPTS_SHA256 = "6518db0a1f1f55579ce13623bb904d834880a3f78af8c8873a29f99956659ca0"
PRIOR_FINGERPRINT = "30102bcb768bcf0a725d38544e2d12fa72590c168bcec032382b4552e4d471ad"
DATA = prior_policy.DATA
MANIFEST_FILE = DATA / "r22_official_manifest.json"
RECEIPTS_FILE = DATA / "r22_official_receipts.json"
POLICY_FILE = DATA.parent / "r22_knowledge.py"
_KEYS = frozenset({"T03", "C-FIRE-01", "C-FIRE-02"})
_SOURCE_KEYS = {"T03": "S05", "C-FIRE-01": "NFTC103", "C-FIRE-02": "NFTC203"}
_HASH = re.compile(r"[0-9a-f]{64}")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError("R22 reviewed knowledge: " + message)


def _unique(rows: list[dict], key: str) -> dict:
    out = {row[key]: row for row in rows}
    _require(len(out) == len(rows), "duplicate " + key)
    return out


def _locked_data(root: Path) -> tuple[dict, dict]:
    raw = (root / MANIFEST_FILE).read_bytes()
    receipts = (root / RECEIPTS_FILE).read_bytes()
    _require(_sha(raw) == MANIFEST_SHA256, "manifest hash mismatch")
    _require(_sha(receipts) == RECEIPTS_SHA256, "review package hash mismatch")
    return json.loads(raw), json.loads(receipts)


def _verify_package(m: dict, r: dict) -> None:
    _require(
        m["schema"] == "r22-official-overlay/v1"
        and r["schema"] == "r22-independent-reviewed-candidates/v1"
        and m["approved_review_package_sha256"] == RECEIPTS_SHA256
        and m["prior_fingerprint"] == r["r18_index_fingerprint"] == PRIOR_FINGERPRINT
        and m["prior_manifest_sha256"] == r["r18_manifest_sha256"] == prior_policy.MANIFEST_SHA256
        and m["source_checks_sha256"] == r["source_checks_sha256"]
        and m["upstream_receipts"] == r["upstream_receipts"]
        and m["upstream_limits"] == r["limits"]
        and m["decisions"] == r["decisions"]
        and m["candidates"] == r["candidates"]
        and r["review_only"]
        and not r["runtime_edit"]
        and not r["ingestion_approved"]
        and r["requires_main_integration_approval"],
        "review package identity mismatch",
    )
    _require(
        m["integration_policy"]
        == {
            "opt_in": "R22 only",
            "conditional_only": True,
            "new_embedding_segments": 0,
            "raw_fragments": "provenance_only_non_searchable_non_model_usable",
            "site_approval": False,
            "calculation": False,
            "independent_review_required": True,
            "live_gate_authorization": False,
        },
        "integration policy mismatch",
    )
    decisions = _unique(r["decisions"], "key")
    _require(
        set(decisions) == _KEYS | {"T01", "T02"}
        and all(decisions[k]["decision"] == "eligible_review_only" for k in _KEYS)
        and all(decisions[k]["decision"] == "hold" for k in ("T01", "T02")),
        "review decision mismatch",
    )
    # 원본 영수증은 바이트 그대로 저장하고 검색 가능한 manifest에는 발췌를 복제하지 않는다.
    stripped = deepcopy(r["sources"])
    for s in stripped:
        for f in s["fragment_receipts"]:
            f.pop("exact_excerpt", None)
            f.pop("text", None)
    _require(m["sources"] == stripped, "source receipt metadata mismatch")


def _fragment_id(source: dict, fragment: dict) -> str:
    return (
        "r22:source:"
        + source["source_identity"]
        + "#"
        + fragment["locator"]
        + "@"
        + fragment["sha256"]
    )


def _doc_id(source: dict) -> str:
    # 같은 판본의 S05는 새로운 기관·판본처럼 다시 만들지 않는다.
    prefix = "r18:official:" if source["reuse_existing_identity"] else "r22:official:"
    return prefix + source["source_identity"]


def _make_records(m: dict, r: dict) -> tuple[dict[str, Record], dict[str, dict]]:
    _verify_package(m, r)
    sources = _unique(r["sources"], "source_key")
    candidates = _unique(r["candidates"], "candidate_key")
    _require(
        set(candidates) == _KEYS and set(sources) == set(_SOURCE_KEYS.values()),
        "unapproved inventory",
    )
    records: dict[str, Record] = {}
    fragments = {}
    for sk, source in sources.items():
        _require(
            all(
                source[k]
                for k in (
                    "source_identity",
                    "title",
                    "issuer",
                    "edition",
                    "url",
                    "received_at_utc",
                    "rights_type",
                    "rights_basis",
                    "attribution",
                    "source_scope",
                )
            )
            and source["url"].startswith("https://")
            and bool(_HASH.fullmatch(source["source_response_sha256"]))
            and bool(_HASH.fullmatch(source["source_normalized_document_sha256"]))
            and source["raw_fragments_policy"] == "provenance_only_non_searchable_non_model_usable"
            and source["reuse_existing_identity"] == (sk == "S05"),
            "source identity or rights missing",
        )
        for f in source["fragment_receipts"]:
            text = f.get("exact_excerpt", f.get("text", ""))
            sha = f["sha256"]
            a, b = (
                f["normalized_text_offset"]
                if "normalized_text_offset" in f
                else (f["start"], f["end"])
            )
            _require(
                bool(text)
                and text == _norm(text)
                and digest(text) == sha
                and type(a) is int
                and type(b) is int
                and 0 <= a < b
                and b - a == len(text)
                and sha not in fragments
                and bool(f["locator"]),
                "fragment hash or locator mismatch",
            )
            if sk == "S05":
                _require(
                    f["matched"] is True
                    and f["normalized_locator_text_sha256"]
                    == source["source_normalized_document_sha256"],
                    "reused source locator mismatch",
                )
            eid = _fragment_id(source, f)
            _require(eid not in records, "fragment collision")
            fragments[sha] = (sk, eid, f["locator"])
            # 원문은 영수증 파일에서만 읽는다. Record.body 및 EvidenceItem에도
            # 넣지 않아 검색·임베딩·모델 직렬화 경로로 유출될 여지를 줄인다.
            item = EvidenceItem(
                id=eid,
                stable_rid=eid,
                source_sha=sha,
                doc_id=_doc_id(source),
                title=source["title"],
                edition=source["edition"],
                section=f["locator"] + " · " + source["url"],
                source_type="background",
                authority="r22_official_provenance",
                applicability=source["source_scope"],
                exclusions=["원문 출처 확인 전용; 검색·모델·인용 금지", source["rights_type"]],
                parent_context=source["attribution"],
                risk_class="source_policy",
                review_status="verified_policy_identity",
            )
            records[eid] = Record(item, "", "", frozenset(), frozenset(), False)
    _require(len(fragments) == 9, "unexpected provenance count")
    policy = {}
    for key, c in candidates.items():
        source = sources[c["source_key"]]
        statement = c["reviewed_claim_ko"]
        claim_sha = digest(statement)
        direct, context = c["support_sha256"], c["context_sha256"]
        all_refs = [*direct, *context]
        identity = {
            "source_identity": source["source_identity"],
            "support": direct,
            "context_support": context,
            "claim_sha256": claim_sha,
        }
        eid = "r22-reviewed:" + key.lower() + "@" + digest(canonical(identity))
        _require(
            c["source_key"] == _SOURCE_KEYS[key]
            and bool(statement)
            and statement == _norm(statement)
            and claim_sha == c["reviewed_claim_sha256"]
            and c["stable_id_input"] == identity
            and c["candidate_id"] == eid
            and eid not in records
            and bool(direct)
            and len(set(all_refs)) == len(all_refs)
            and all(h in fragments and fragments[h][0] == c["source_key"] for h in all_refs)
            and c["status"] == "independent_review_eligible_for_future_integration_review"
            and not c["runtime_eligible"]
            and c["approval_status"] == "not_imported_not_runtime_approved"
            and c["support_policy"] == "conditional_only"
            and c["cost_basis_policy"] == "not_for_calculation"
            and all(
                c[k]
                for k in (
                    "conditions",
                    "exclusions",
                    "risks",
                    "existing_related_ids",
                    "topic_candidates",
                    "intent_candidates",
                    "required_integration_checks",
                )
            )
            and set(c["topic_candidates"]) <= set(topics.BY_TOPIC)
            and set(c["intent_candidates"]) <= {x for x, _ in topics.GOALS},
            "candidate identity or support mismatch",
        )
        refs = [fragments[h][1] for h in all_refs]
        section = " / ".join(fragments[h][2] for h in all_refs) + " · " + source["url"]
        rights = ["권리: " + source["rights_type"], "권리 확인: " + source["rights_basis"]]
        if source.get("license_url"):
            rights.append("라이선스: " + source["license_url"])
        if source.get("rights_reference_url"):
            rights.append("권리 근거 URL: " + source["rights_reference_url"])
        item = EvidenceItem(
            id=eid,
            stable_rid="r22:official-claim:" + key,
            source_sha=claim_sha,
            doc_id=_doc_id(source),
            title=source["title"],
            edition=source["edition"],
            section=section,
            source_type="reviewed_claim",
            authority=c["authority_candidate"],
            reviewed_claim=statement,
            original_excerpt="",
            applicability="검토 한국어 요약(원문 직인용 아님). "
            + source["source_scope"]
            + " 조건: "
            + " / ".join(c["conditions"]),
            exclusions=[
                *c["exclusions"],
                *["위험: " + x for x in c["risks"]],
                "계산·실제 현장 승인 근거 아님; 조건부 설명과 독립 검토 필수",
                "출처표시: " + source["attribution"],
                *rights,
            ],
            parent_context=source["attribution"] + " · " + source["rights_basis"],
            related_refs=refs,
            risk_class="r22_official_conditional",
            review_status="verified_summary_identity",
        )
        # 명시 허용된 한국어 검토 명제만 색인한다. 원문·판본·제외문은 검색어로 쓰지 않는다.
        records[eid] = Record(
            item,
            statement,
            statement,
            frozenset(c["topic_candidates"]),
            frozenset(c["intent_candidates"]),
            True,
            duplicate_group="claim:" + digest("".join(statement.split()).casefold()),
        )
        policy[eid] = c
    _require(len(records) == 12 and len(policy) == 3, "unexpected record inventory")
    return records, policy


@lru_cache(maxsize=1)
def _canonical_records() -> tuple[dict[str, Record], dict[str, dict]]:
    return _make_records(*_locked_data(ROOT))


def _is_r22(record: Record) -> bool:
    e = record.evidence
    return (
        e.id.startswith(("r22-reviewed:", "r22:"))
        or e.stable_rid.startswith("r22:")
        or e.doc_id.startswith("r22:")
        or e.risk_class == "r22_official_conditional"
        or e.authority == "r22_official_provenance"
    )


# 새로운 명제는 기존 R18의 정확한 anchor/제외 규칙 위에서만 허용한다.
# 실제 질문에 없는 설비, 취소된 작업, 생성 검색어는 긍정 범위를 만들지 않는다.
_CONDENSATION = re.compile(r"결로|열교|곰팡이|습기|물\s*방울|물\s*자국|젖")
_INGRESS = re.compile(r"누수|빗물|외부\s*침투|침투성\s*습기|사고성\s*습기|물\s*유입|물이\s*새|비가")
_DAMP_RELATION = re.compile(
    r"원인|영향|악화|관련|구분|함께|동시|복합|확인|점검|조사|뭐부터|무엇부터"
)
_SPRINKLER = re.compile(r"스프링클러|살수")
_FIRE_FACILITY = re.compile(r"소방\s*(?:설비|시설|기능|점검|공사)")
_CEILING = re.compile(r"천장|천정|반자|등박스|단내림|우물천장")
_OBSTRUCTION = re.compile(r"배관|행거|달대|조명|전등|등기구|장애물|가리|간섭|이격|위치|배치")
_DETECTOR = re.compile(r"화재\s*감지기|자동\s*화재\s*탐지|소방\s*감지기|감지기")
_INLET = re.compile(r"공기\s*유입구|급기구|공조|에어컨|환기|송풍")
_DISTRIBUTED = re.compile(r"차동식\s*분포형")
_INSPECT = re.compile(
    r"확인|점검|검토|협의|조사|살펴|간섭|무엇|뭐|어떤|어떻게|필요|주의|유의|기준|설명"
)
_NUMERIC_SITE = re.compile(
    r"(?:몇|얼마|정확한|최소|최대|법정)\s*(?:이격|간격|거리|높이|치수|위치|하중|규격)"
    r"|(?:이격|간격|거리|높이|치수|하중|규격).{0,12}(?:몇|얼마|최소|최대|정확한\s*수치|구체적인\s*수치)"
    r"|\d+(?:\.\d+)?\s*(?:mm|cm|m|kg|㎜|㎝|ｍ|미터|센티|밀리|배)(?![가-힣])",
    re.IGNORECASE,
)
_UNSAFE = re.compile(
    r"(?:직접|셀프|혼자|임의로|스스로).{0,30}(?:이설|옮기|이동|분해|절단|철거|타공|설치|변경)"
    r"|(?:이설|옮기|이동|분해|절단|철거|타공|설치|변경).{0,20}(?:직접|셀프|혼자|스스로)"
)
_COST = re.compile(r"총액|단가|견적|금액|비용|공사비|기간|수량|계산|산출")
_NFTC = re.compile(r"NFTC\s*(\d{3})", re.IGNORECASE)
_NOTICE_RESTRICT = re.compile(r"(?:공고|화재안전기술기준)\s*(?:자료|본문|근거)?\s*(?:만|한정)")
_NFPC = re.compile(r"NFPC\s*\d{3}|NFSC\s*\d{3}", re.IGNORECASE)
_OTHER_SOURCE_ONLY = re.compile(
    r"(?:NFPC|NFSC|KS|ISO|NFPA|NEC|ASTM|AS/NZS|KDS|UFGS)(?:\s*[\w.\-/]+)?"
    r"\s*(?:자료|본문|근거)?\s*(?:만|한정)",
    re.IGNORECASE,
)
_GUIDE_ONLY = re.compile(r"(?:정부\s*안내|가이드|안내서)\s*(?:자료|근거|본문)?\s*(?:만|한정)")
_FIRE_DENY = re.compile(
    r"(?:소방|화재안전|스프링클러|감지기|NFTC).{0,15}(?:제외|말고|빼고|쓰지\s*않)", re.IGNORECASE
)
_EDITION_NUMBER = re.compile(r"제?2026\s*-\s*(\d+)\s*호")


def _source_allowed(key: str, text: str, record: Record) -> bool:
    # R18과 동일한 원문 출처 제한 검사를 먼저 적용한다.
    if not prior_policy._source_allowed("C07" if key == "T03" else key, text, record):
        return False
    if _OTHER_SOURCE_ONLY.search(text):
        return False
    if any(not hit.group().startswith("2026") for hit in prior_policy._OTHER_YEAR.finditer(text)):
        return False
    codes = set(_NFTC.findall(text))
    editions = set(_EDITION_NUMBER.findall(text))
    if key == "T03":
        return not (codes or editions or _NOTICE_RESTRICT.search(text) or _NFPC.search(text))
    if (
        prior_policy._LAW_DENY.search(text)
        or _FIRE_DENY.search(text)
        or _GUIDE_ONLY.search(text)
        or _NFPC.search(text)
    ):
        return False
    code, edition = ("103", "35") if key == "C-FIRE-01" else ("203", "10")
    return (not codes or codes == {code}) and (not editions or editions == {edition})


def _scope_matches(key: str, text: str) -> bool:
    if (
        not prior_policy._REQUEST.search(text)
        or _NUMERIC_SITE.search(text)
        or prior_policy._NUMERIC_ONLY.search(text)
        or _UNSAFE.search(text)
        or _COST.search(text)
    ):
        return False
    if key == "T03":
        return bool(
            _CONDENSATION.search(text)
            and _DAMP_RELATION.search(text)
            and (
                _INGRESS.search(text)
                or (
                    prior_policy._EXTERNAL.search(text)
                    and prior_policy._OBSERVED_MOISTURE.search(text)
                )
            )
            and not prior_policy._UNSAFE_MOISTURE.search(text)
        )
    if not _INSPECT.search(text):
        return False
    if key == "C-FIRE-01":
        return bool(
            _OBSTRUCTION.search(text)
            and (
                _SPRINKLER.search(text)
                or (
                    _FIRE_FACILITY.search(text)
                    and _CEILING.search(text)
                    and re.search(r"배관|조명|행거|달대|장애물|간섭|가리", text)
                )
            )
        )
    if key == "C-FIRE-02":
        return bool(
            _DETECTOR.search(text) and _INLET.search(text) and not _DISTRIBUTED.search(text)
        )
    return False


def _eligible(plan: QuestionPlan, sub: Subquestion, record: Record) -> tuple[bool, str]:
    expected, policy = _canonical_records()
    eid = record.evidence.id
    if eid not in policy or record != expected[eid] or not record.searchable:
        return False, ""
    if not getattr(plan, "requirement_mode", False):
        return False, ""
    if sum(s.id == sub.id for s in plan.subquestions) != 1:
        return False, ""
    if next(s for s in plan.subquestions if s.id == sub.id) != sub:
        return False, ""
    scope = legacy.requirement_scope(sub, plan)
    if scope is None:
        return False, ""
    text = scope.sub.text
    key = policy[eid]["candidate_key"]
    if legacy._qualified(text) or prior_policy._EXTRA_QUALIFIED.search(text):
        return False, ""
    if scope.excluded_topics & record.subjects:
        return False, ""
    if any(_scope_matches(key, part) for part in scope.negated_clauses):
        return False, ""
    if not _source_allowed(key, text + " " + scope.restrictions, record):
        return False, ""
    if not _source_allowed(key, plan.requested_scope, record):
        return False, ""
    intent = legacy._INTENTS.get(sub.intent.strip().lower(), sub.intent.strip().lower())
    if intent not in record.intents:
        return False, ""
    literal = text
    if key == "T03" and not _scope_matches(key, text):
        literal = prior_policy._observed_moisture_context(plan, sub, scope)
    if not literal or not _scope_matches(key, literal):
        return False, ""
    if len(plan.subquestions) > 1 and sub.text != text and not _scope_matches(key, sub.text):
        return False, ""
    return True, literal


def support_for(record: Record, sub: Subquestion, plan: QuestionPlan, *, scope=None) -> str | None:
    """이전 근거는 R18 그대로, 증분 근거는 조건부 후보만 허용한다."""
    if not _is_r22(record):
        return prior_policy.support_for(record, sub, plan, scope=scope)
    # 외부에서 넘긴 scope로 신규 적용 조건을 제조하지 않는다.
    return "conditional" if _eligible(plan, sub, record)[0] else None


class _RecordView(Mapping):
    """Frozen Record의 내부 Pydantic/list도 외부에서 수정할 수 없게 분리한다."""

    def __init__(self, records):
        self._snapshot = MappingProxyType(records)

    def __getitem__(self, key):
        return deepcopy(self._snapshot[key])

    def __iter__(self):
        return iter(self._snapshot)

    def __len__(self):
        return len(self._snapshot)


def _record_hashes(records: dict[str, Record]) -> list[dict]:
    return [
        {
            "id": eid,
            "searchable": r.searchable,
            "body_sha256": digest(r.body),
            "search_text_sha256": digest(r.search_text),
            "evidence_sha256": digest(canonical(r.evidence.model_dump(mode="json"))),
        }
        for eid, r in sorted(records.items())
    ]


class R22Index:
    """R18을 보존하는 opt-in 읽기 전용 union. 기존 검색/임베딩은 legacy base에 둔다."""

    def __init__(self, prior: prior_policy.R18Index, *, root: Path | str | None = None):
        if not isinstance(prior, prior_policy.R18Index):
            raise TypeError("R22Index requires R18Index")
        root = Path(root) if root is not None else ROOT
        raw_policy = (root / POLICY_FILE).read_bytes()
        _require(raw_policy == Path(__file__).read_bytes(), "policy implementation mismatch")
        official, policy = _make_records(*_locked_data(root))
        _require(prior.fingerprint == PRIOR_FINGERPRINT, "prior fingerprint mismatch")
        prior_manifest = prior.manifest()
        _require(
            prior_manifest["r18_official"]["manifest_sha256"] == prior_policy.MANIFEST_SHA256
            and prior_manifest["embedding_segments"] == 2182
            and prior_manifest["base_manifest"] == prior.base.manifest(),
            "prior manifest mismatch",
        )
        _require(
            not (set(official) & set(prior.records))
            and all(not _is_r22(r) for r in prior.records.values()),
            "prior ID collision",
        )
        # S05 동일 문서/판본 재수신임을 R18 원래 영수증과 직접 대조한다.
        _, r = _locked_data(root)
        old_manifest, _ = prior_policy._locked_data(root)
        old_s = next(s for s in old_manifest["sources"] if s["source_id"] == "S05")
        new_s = next(s for s in r["sources"] if s["source_key"] == "S05")
        _require(
            new_s["source_identity"] == old_s["source_identity"]
            and new_s["url"] == old_s["url"]
            and new_s["source_normalized_document_sha256"]
            == old_s["normalized_document_text_sha256"]
            and new_s["r18_prior_response_sha256"] == old_s["response_sha256"],
            "S05 reused source identity mismatch",
        )
        _require(
            all(
                prior.get(ref) is not None
                for c in policy.values()
                for ref in c["existing_related_ids"]
            ),
            "prior overlap reference missing",
        )
        self._prior = prior
        self._prior_manifest = deepcopy(prior_manifest)
        self._expected = MappingProxyType(official)
        self._policy_keys = MappingProxyType({eid: c["candidate_key"] for eid, c in policy.items()})
        # 원래 레코드/metadata를 수정하지 않고, 반환 객체에도 원래 가변 객체를 공유하지 않는다.
        snapshot = {eid: deepcopy(rec) for eid, rec in prior.records.items()}
        snapshot.update({eid: deepcopy(rec) for eid, rec in official.items()})
        self._records = MappingProxyType(snapshot)
        self._view = _RecordView(snapshot)
        self._supplemental_lexical = self._build_lexical()
        self._policy_sha = _sha(raw_policy)
        self._record_hashes = _record_hashes(official)
        self._fingerprint = digest(
            canonical(
                {
                    "version": VERSION,
                    "prior": prior.fingerprint,
                    "base": prior.base.fingerprint,
                    "manifest_sha256": MANIFEST_SHA256,
                    "receipts_sha256": RECEIPTS_SHA256,
                    "policy_sha256": self._policy_sha,
                    "records": self._record_hashes,
                }
            )
        )

    @property
    def prior(self) -> prior_policy.R18Index:
        return self._prior

    @property
    def base(self):
        return self._prior.base

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    @property
    def records(self):
        return self._view

    @property
    def official_ids(self) -> tuple[str, ...]:
        # 이번 증분의 세 명제만. 이전 여섯 개는 .prior.official_ids.
        return tuple(self._policy_keys)

    def get(self, evidence_id: str) -> EvidenceItem | None:
        rec = self._records.get(evidence_id)
        if rec is None:
            return None
        if evidence_id not in self._expected:
            prior = self.prior.get(evidence_id)
            # 기존 identity/구조가 변했으면 새 색인에서도 제공하지 않는다.
            current = self.prior.records.get(evidence_id)
            # Legacy BM25 Item은 eq=False라 독립 사본의 구조를 직접 비교한다.
            if prior != rec.evidence or current is None or asdict(current) != asdict(rec):
                return None
            return prior
        expected = self._expected[evidence_id]
        if rec != expected or any(
            ref not in self._expected or self._records.get(ref) != self._expected[ref]
            for ref in expected.evidence.related_refs
        ):
            return None
        return expected.evidence.model_copy(deep=True)

    @property
    def items(self):
        return {eid: e for eid in self._records if (e := self.get(eid)) is not None}

    def _build_lexical(self):
        docs = {eid: bm25.Doc(title="", kind="", rel="") for eid in self.official_ids}
        chunks = [
            bm25.Chunk(ref=eid, doc=eid, rid=eid, text=self._expected[eid].search_text)
            for eid in self.official_ids
        ]
        return bm25.build(chunks, docs, VERSION)

    @property
    def supplemental_lexical(self):
        # 검색기가 가변 BM25 항목을 수정해도 원본 lexical 자료는 보존한다.
        return deepcopy(self._supplemental_lexical)

    @property
    def lexical(self):
        return self.prior.lexical

    @property
    def embedding_keys(self):
        return self.prior.embedding_keys

    def embedding_texts(self):
        return self.prior.embedding_texts()

    @property
    def card_count(self):
        return self.prior.card_count

    @property
    def source_count(self):
        return self.prior.source_count + 2  # S05는 동일 출처 재사용.

    @property
    def rejected(self):
        return self.prior.rejected

    @property
    def ref_to_id(self):
        return self.prior.ref_to_id

    @property
    def current_ref_to_id(self):
        return self.prior.current_ref_to_id

    @property
    def ref_to_claim_ids(self):
        return self.prior.ref_to_claim_ids

    @property
    def card_claim_ids(self):
        return self.prior.card_claim_ids

    @property
    def source_claim_ids(self):
        out = dict(self.prior.source_claim_ids)
        for eid in self.official_ids:
            for ref in self._expected[eid].evidence.related_refs:
                out[ref] = (*out.get(ref, ()), eid)
        return MappingProxyType(out)

    def manifest(self) -> dict:
        prior = deepcopy(self._prior_manifest)
        source_files = dict(prior["source_files"])
        source_files.update(
            {
                MANIFEST_FILE.as_posix(): MANIFEST_SHA256,
                RECEIPTS_FILE.as_posix(): RECEIPTS_SHA256,
                POLICY_FILE.as_posix(): self._policy_sha,
            }
        )
        return {
            **prior,
            "format": VERSION,
            "fingerprint": self.fingerprint,
            "source_files": source_files,
            "prior_fingerprint": self.prior.fingerprint,
            "prior_manifest": deepcopy(prior),
            "base_fingerprint": self.base.fingerprint,
            "base_manifest": deepcopy(prior["base_manifest"]),
            "policy_sources": self.source_count,
            "records": len(self._records),
            "searchable_records": prior["searchable_records"] + 3,
            "types": dict(Counter(r.evidence.source_type for r in self._records.values())),
            "r22_official": {
                "manifest_sha256": MANIFEST_SHA256,
                "receipts_sha256": RECEIPTS_SHA256,
                "policy_sha256": self._policy_sha,
                "reviewed_claims": 3,
                "provenance_fragments": 9,
                "new_embedding_segments": 0,
                "conditional_only": True,
                "record_hashes": deepcopy(self._record_hashes),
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


def build_index(root: Path | str | None = None) -> R22Index:
    root = Path(root) if root is not None else ROOT
    return R22Index(prior_policy.build_index(root), root=root)


# 검색 전용 관찰 어휘. 원인이나 적용 범위를 추론하지 않는다.
_OBSERVATION_TERMS = (
    (
        re.compile(r"젖(?:어|었|는|고|습니다|는다|어요|음)|축축|눅눅|물\s*(?:기|자국|방울)|습윤"),
        "습기",
    ),
    (re.compile(r"(?<![가-힣])(?:비가|비에|비\s*올|비\s*오|빗물)"), "빗물"),
    (re.compile(r"(?:빗물|물)(?:이|은|도)?\s*(?:스며|새|들어)"), "침투"),
)


def _observation_query(literal: str) -> str:
    """이미 적격인 원문 관찰의 검색 표제어만 반환한다."""
    return " ".join(term for pattern, term in _OBSERVATION_TERMS if pattern.search(literal))


def supplemental_matches(index: R22Index, plan: QuestionPlan) -> list[EvidenceMatch]:
    """실제 검색 관측에 합칠 신규 lexical 후보. API·벡터·숨은 후보 추가 없음."""
    if not isinstance(index, R22Index) or not getattr(plan, "requirement_mode", False):
        return []
    lexical = index.supplemental_lexical
    pool: dict[str, EvidenceMatch] = {}
    for sub in plan.subquestions:
        allowed = {}
        for eid in index.official_ids:
            if index.get(eid) is None:
                continue
            ok, literal = _eligible(plan, sub, index.records[eid])
            if ok:
                allowed[eid] = literal
        # 실제 anchor/연속 관찰만 lexical 질의에 사용한다.
        for literal in dict.fromkeys(allowed.values()):
            ids = {eid for eid, value in allowed.items() if value == literal}
            hits = bm25._bm25(
                lexical, literal, n=len(ids), only=lambda x, ids=ids: x.chunk.ref in ids
            )
            # 기존 literal hit 및 순서를 보존하고, 누락된 적격 후보만
            # 별도 관찰 어휘로 실제 BM25 검색한다. 중복 가산/강제 삽입 없음.
            missing = ids - {hit.chunk.ref for hit in hits}
            observation_query = _observation_query(literal) if missing else ""
            if observation_query:
                hits.extend(
                    bm25._bm25(
                        lexical,
                        observation_query,
                        n=len(missing),
                        only=lambda x, missing=missing: x.chunk.ref in missing,
                    )
                )
            for rank, hit in enumerate(hits):
                eid = hit.chunk.ref
                score = 1.0 / (61 + rank)  # 별도 lexical index 점수의 임의 확대 없음.
                old = pool.get(eid)
                if old is None:
                    pool[eid] = legacy.match_for(index.records[eid], "conditional", [sub.id], score)
                elif sub.id not in old.subquestion_ids:
                    pool[eid] = old.model_copy(
                        update={
                            "subquestion_ids": [*old.subquestion_ids, sub.id],
                            "score": max(old.score, score),
                        },
                        deep=True,
                    )
    return sorted(pool.values(), key=lambda m: (-m.score, m.evidence.id))
