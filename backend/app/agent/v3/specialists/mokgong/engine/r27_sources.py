"""R27 pre-draft source jurisdiction, edition, applicability and exclusion policy.

This module is an isolated, offline policy boundary. The workflow should call
filter_before_draft after retrieval and before the first draft-model call, then
pass eligible_by_facet into draft construction and validation. This module does
not add, upgrade, or make any source authoritative.
"""

from __future__ import annotations

import csv
import hashlib
import itertools
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Literal
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from .schemas import EvidenceItem, EvidenceMatch

KR = "KR"
GB_ENG = "GB-ENG"

_ALLOWED_REVIEW_STATES = frozenset(
    {
        "author_checked",
        "ok",
        "verified_summary_identity",
        "verified_policy_identity",
    }
)
_EDITION_DATE = re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)")
_SOURCE_REF = re.compile(r"^source:.+@[0-9a-f]{64}$")
_FIRE = re.compile(r"방화|내화|방화구획")
_DOCUMENT = re.compile(r"서류|문서|제출|요청|인정서|품질관리서|납품확인서")
_QUALITY_RECOGNITION = re.compile(r"품질인정|인정번호|인정받은|인정받")
_KICT = re.compile(r"한국건설기술연구원|\bKICT\b|제조현장.{0,12}점검")
_RAIN = re.compile(r"비가\s*올|비\s*올|강우|빗물|우천|장마")
_MOISTURE = re.compile(r"젖|물방울|물자국|누수|습기|결로|곰팡이")
_FIRST_CHECK = re.compile(r"먼저|뭐부터|무엇부터|확인|점검|살펴|어떤")
_APARTMENT = re.compile(r"공동\s*주택|아파트|관리사무소|입주자대표|세대")
_DISPUTE = re.compile(r"하자심사|분쟁조정|위원회|법정\s*조사|고시")
SOURCE_METADATA_SHA256 = "0618c195eff7cf5905ec427f515ce93f6d5498216eab1aacd8c16ce35777bf05"
_WOOD_BASEBOARD_MATERIAL_RID = "16_mokgong_verified_rag/MOK-VER-0007"
_WOOD_BASEBOARD_MATERIAL_SCOPE = "verified_storage"

# The already-reviewed internal guidebook is a local, versioned corpus, not a
# web publisher. Lock the existing data/approval files without changing them.
# Admission is per approved card unit and its exact ordered citations, not per
# question or per K-number.
_BOOK_CLASS = "internal_reviewed_book"
_PREP_CLASS = "local_reviewed_preparation_card_provenance"
_BOOK_DATA = "data/processed/13_interior_guide_book_rag.csv"
_CARD_DATA = "backend/app/agent/v3/specialists/mokgong/engine/data/mokgong.jsonl"
_CITATION_DATA = "backend/app/agent/v3/specialists/mokgong/citation_manifest.json"
_POLICY_DATA = "backend/app/agent/v3/specialists/mokgong/source_policy.json"
_BOOK_INPUT_SHA = MappingProxyType(
    {
        _BOOK_DATA: "b3acf114cd4adb1dc83e49ff7c75ebbc7e8512ae4989e8257857ba11fb66205c",
        _CARD_DATA: "3952c2dcfcd1dd6a3d46a8373d312efc0d430a2a13194d75ac18ab8a1d63dc1b",
        _CITATION_DATA: "a282bb34ba32e1fff701c151aa4b8c9e1d09a81c950b2e6f342d6168f0425217",
        _POLICY_DATA: "d9ab1d96cb112764288b362a25e31f3cc69bf5af86e61e3c75f0da0ba113b17a",
    }
)
_BASIC_TERM = re.compile(
    r"뭐(?:예요|에요|야|죠|인지)|뭔가요|무엇|무슨\s*(?:뜻|말|역할|기능)|"
    r"어떤\s*(?:부분|부재|역할|기능|뜻)|정의|뜻|용어|어디에\s*쓰"
)
_BOOK_NON_BASIC = re.compile(
    r"현장|(?:우리|저희|제|내|이|해당|현재)\s*(?:집|주택|세대|공간)|"
    r"거실|침실|안방|욕실|화장실|주방|현관|베란다|발코니|"
    r"필수|반드시|의무|무조건|꼭|생략|적합|허용|승인|가능|해야|"
    r"계약|분쟁|소송|배상|위약|법령|법률|신고|책임|비용|가격|견적|"
    r"안전|위험|하자|누수|결로|곰팡이|감전|화재|가스|석면|\d"
)


def basic_book_term_question(text: str) -> bool:
    from .. import topics
    from . import understanding

    return bool(
        isinstance(text, str)
        and _BASIC_TERM.search(text)
        and not _BOOK_NON_BASIC.search(text)
        and not (set(topics.goals(text)) - {"meaning"})
        and not understanding.risks(text)
    )


def _basic_book_plan(plan) -> bool:
    return bool(
        getattr(plan, "question_frame_projection", False)
        and plan.subquestions
        and not plan.risk_flags
        and all(sub.intent == "meaning" for sub in plan.subquestions)
        and basic_book_term_question(plan.requested_scope)
    )


_NEUTRAL_COMPARE = re.compile(r"차이|비교")
_CHOICE_COMPARE = re.compile(
    r"추천|골라|고르|선택|어떤\s*(?:게|것|걸|쪽)|어느\s*쪽|"
    r"뭐가\s*(?:나|좋)|뭘로|중\s*뭐|할지|갈지|바꿀지|"
    r"대신|리폼|어울|장단점|더\s*(?:좋|낫)|우열|유리"
)
_COMPARE_JOIN = re.compile(r"\s*(?:과|와|랑|이랑|및|·|ㆍ|,|/|vs\.?)\s*", re.IGNORECASE)


def _literal_comparison_labels(text: str) -> tuple[str, ...]:
    from .. import topics

    hits = sorted(
        {
            (m.start(), m.end())
            for t in topics.TOPICS
            if t.name not in topics.CONTEXT_TOPICS | topics.RISK_TOPICS
            for m in t.pattern.finditer(text)
        },
        key=lambda span: (span[0], -span[1]),
    )
    spans = []
    for a, b in hits:
        if not spans or a >= spans[-1][1]:
            spans.append((a, b))
    labels = []
    for (a, b), (c, d) in itertools.pairwise(spans):
        if _COMPARE_JOIN.fullmatch(text[b:c]) and "".join(text[a:b].split()) != "".join(
            text[c:d].split()
        ):
            labels.extend((text[a:b], text[c:d]))
    return tuple(dict.fromkeys(labels))


def neutral_book_comparison_question(text: str) -> bool:
    """Explicit descriptive comparison of literal named terms, never choice."""
    from .. import topics
    from . import understanding

    return bool(
        isinstance(text, str)
        and _NEUTRAL_COMPARE.search(text)
        and not _BOOK_NON_BASIC.search(text)
        and not _CHOICE_COMPARE.search(text)
        and not understanding.risks(text)
        and not (set(topics.goals(text)) - {"meaning", "choose"})
        and len(_literal_comparison_labels(text)) >= 2
    )


def _book_comparison_owners(plan) -> tuple[tuple[str, str], ...]:
    from . import question_plan, r15_requirements

    if (
        not isinstance(plan, question_plan.R27QuestionPlan)
        or plan.risk_flags
        or plan.explicit_conditions
        or plan.unknown_conditions
        or not plan.subquestions
        or not all(s.intent == "meaning" for s in plan.subquestions)
        or not neutral_book_comparison_question(plan.requested_scope)
        or not r15_requirements.validate_relation_graph(plan)
    ):
        return ()
    owners = []
    for sub in plan.subquestions:
        quote = sub.request_quote
        if (
            not neutral_book_comparison_question(quote)
            or question_plan.requirement_scope(sub, plan) is None
        ):
            continue
        atoms = [a for a in plan.atoms if a.subquestion_id == sub.id]
        roots = [a for a in atoms if a.kind == "request"]
        labels = set(_literal_comparison_labels(quote))
        alternatives = {
            a.request_quote
            for a in atoms
            if a.kind == "facet"
            and a.role == "comparison_alternative"
            and a.request_quote in labels
        }
        if (
            len(roots) == 1
            and roots[0].relation == "compares"
            and roots[0].request_quote == quote
            and len(alternatives) >= 2
        ):
            owners.append((sub.id, quote))
    return tuple(owners)


def _book_comparison_facet(question: str, quote: str, facet_text: str) -> bool:
    from .. import topics

    if (
        not facet_text
        or question.count(facet_text) != 1
        or facet_text not in quote
        or not neutral_book_comparison_question(question)
        or not neutral_book_comparison_question(quote)
    ):
        return False
    if facet_text == quote:
        return True
    labels = _literal_comparison_labels(quote)
    return bool(
        sum(label in facet_text for label in labels) == 1
        and not _BOOK_NON_BASIC.search(facet_text)
        and not _CHOICE_COMPARE.search(facet_text)
        and not (set(topics.goals(facet_text)) - {"meaning", "choose"})
        and (
            facet_text.strip() in labels
            or _NEUTRAL_COMPARE.search(facet_text)
            or _BASIC_TERM.search(facet_text)
        )
    )


_PREP_REQUEST = re.compile(r"준비|확인|점검|살펴|실측|체크|협의|검토")
_PREP_UNSAFE_REQUEST = re.compile(
    r"안전한지|안전할지|문제\s*없는지|버틸|견딜|적합한지|허용되는지|"
    r"가능한지|해도\s*(?:되|될)|법적|법정|법령|법률|의무|승인|인증|"
    r"셀프|직접\s*(?:시공|철거|설치)|수치|얼마|몇\s*"
)
_PREP_CHECK_END = re.compile(
    r"(?:확인|점검|실측|협의|검토|기록)해요[.!]?$|"
    r"살펴요[.!]?$|(?:확인|점검|협의)하세요[.!]?$|"
    r"(?:사진으로|사진을)\s*남겨요[.!]?$"
)
_PREP_EXAMPLE_END = re.compile(r"(?:안내|시공|설명)\s*사례(?:가|도)\s*있어요[.!]?$")
_PREP_UNSAFE_BODY = re.compile(
    r"법령|법률|법정|법적|적법|의무|승인|인증|허용\s*(?:됩니다|돼요)|"
    r"안전(?:합니다|해요|하다)|문제(?:가|는)?\s*없|보장|반드시|무조건|"
    r"버틸|견딜|위험이\s*없|하중을\s*견디|직접\s*(?:시공|철거|설치)"
)
# These are provenance-only rows, never independently admitted raw sources.
# A missing/invalid binding for any other source class remains a hard rejection.
_PREP_LOCAL_SCOPES = MappingProxyType(
    {
        "book": frozenset({"site_book_example"}),
        "experience": frozenset({"anecdote_or_term_only"}),
        "pumsem": frozenset({"cost_productivity_reference_only"}),
        "guide": frozenset({"mokgong_summary", "cross_trade_summary"}),
    }
)


def _general_preparation_question(text: str) -> bool:
    from .. import topics
    from . import understanding

    return bool(
        text
        and _PREP_REQUEST.search(text)
        and not _PREP_UNSAFE_REQUEST.search(text)
        and not any(ch.isnumeric() for ch in text)
        and not understanding.risks(text)
        and not set(topics.goals(text)) & {"legal", "safety", "price", "period", "diy", "defect"}
    )


def _preparation_card_owners(plan, match):
    """Only a proven active prep owner, not a search expansion or topic mention."""
    from . import question_plan, r17_generation

    if (
        not isinstance(plan, question_plan.R27QuestionPlan)
        or plan.risk_flags
        or not _general_preparation_question(plan.requested_scope)
        or match.evidence.source_type != "reviewed_claim"
        or match.support == "background"
    ):
        return ()
    body = match.evidence.reviewed_claim
    if not body or any(ch.isnumeric() for ch in body) or _PREP_UNSAFE_BODY.search(body):
        return ()
    sentences = [body[a:b].strip() for a, b in r17_generation.literal_ranges(body)]
    # This is a deliberately conservative checklist admission, not a semantic
    # approval. Examples can accompany a check, never supply a prescription.
    if not any(_PREP_CHECK_END.search(s) for s in sentences) or not all(
        _PREP_CHECK_END.search(s) or _PREP_EXAMPLE_END.search(s) for s in sentences
    ):
        return ()
    return tuple(
        (sub.id, sub.request_quote)
        for sub in plan.subquestions
        if sub.id in match.subquestion_ids
        and sub.intent == "prep"
        and _general_preparation_question(sub.request_quote)
        and question_plan.requirement_scope(sub, plan) is not None
    )


def _locked_preparation_citations(kb, canonical, record, match, owners):
    """Re-read the locked index and verify every citation of the whole card.

    The canonical build rechecks the unchanged card, manifest, source policy
    and all corpus bytes. The R22 prior fingerprint binds the base; missing
    external metadata is not a license to treat that source as authoritative.
    """
    from dataclasses import asdict

    from app.knowledge import sources

    from .. import source_policy
    from . import index, r22_knowledge

    if (
        not owners
        or not isinstance(kb, r22_knowledge.R22Index)
        or kb.prior.fingerprint != r22_knowledge.PRIOR_FINGERPRINT
        or canonical.fingerprint != kb.base.fingerprint
    ):
        return None
    evidence = match.evidence
    expected = canonical.records.get(evidence.id)
    if (
        expected is None
        or canonical.get(evidence.id) != evidence
        or asdict(record) != asdict(expected)
        or not expected.card_id
        or not expected.citations
        or "prep" not in expected.intents
        or expected.evidence.risk_class != "reviewed_claim"
        or not re.search(r":answer:\d+$|:caution$|:tip$", evidence.stable_rid)
        or evidence.review_status not in {"author_checked", "ok"}
    ):
        return None
    inputs = _locked_book_inputs(kb)
    if inputs is None:
        return None
    _, _, _, book_rows = inputs
    local = {}
    bindings = _reviewed_source_metadata()
    for item in expected.citations:
        sid = index.source_id(item)
        original = canonical.records.get(sid)
        actual = kb.records.get(sid)
        policy = source_policy.entry(item)
        if (
            original is None
            or actual is None
            or asdict(actual) != asdict(original)
            or kb.get(sid) != original.evidence
            or original.original is None
            or original.original.chunk != item.chunk
            or original.original.doc != item.doc
            or original.body != item.chunk.text
            or policy is None
            or policy.retrieval == "exclude"
            or policy.raw_extract not in {"reviewed_card_only", "conditional"}
            or policy.retrieval not in {"background_only", "conditional"}
            or (policy.raw_extract == "conditional" and policy.retrieval != "conditional")
        ):
            return None
        if sid in bindings:
            # Known public metadata must pass the existing resolver. Never
            # use this local path to excuse a mismatched public binding.
            continue
        if policy.scope not in _PREP_LOCAL_SCOPES.get(item.doc.kind, ()):
            return None
        if item.doc.kind in {"book", "experience", "pumsem"} and (
            policy.raw_extract != "reviewed_card_only" or policy.retrieval != "background_only"
        ):
            return None
        book = None
        if item.doc.kind == "book":
            book = book_rows.get(item.chunk.rid)
            if (
                book is None
                or book["ref"] != policy.baseline_ref
                or book["source_org"] != "시공 안내서(책, 팀 내부 참고)"
                or book["page_known"] != "true"
                or not re.fullmatch(r"[1-9]\d*(?:,[1-9]\d*)*", book["page"])
                or not book["section"].strip()
                or not re.fullmatch(r"[0-9a-f]{64}", book["source_sha256"])
                or any(book.get(key) for key in ("source_url", "doc_date", "effective_date"))
                or sources._own(Path(_BOOK_DATA).stem, book) != (item.chunk, item.doc)
                or original.evidence.source_type != "background"
                or original.evidence.original_excerpt
                or original.evidence.reviewed_claim
            ):
                return None
        if item.doc.date:
            try:
                if date.fromisoformat(item.doc.date).isoformat() != item.doc.date:
                    return None
            except ValueError:
                return None
        local[sid] = book or {}
    return local or None


def _locked_book_inputs(kb=None):
    """Read only the approved corpus and approval files, verify exact bytes."""
    from . import index

    if kb is not None:
        base = getattr(kb, "base", None)
        if not isinstance(base, index.MokgongIndex):
            return None
        files = base.manifest()["source_files"]
        if any(files.get(path) != sha for path, sha in _BOOK_INPUT_SHA.items()):
            return None
    raw = {}
    for path, sha in _BOOK_INPUT_SHA.items():
        data = (index.ROOT / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            return None
        raw[path] = data.decode("utf-8-sig")
    manifest = json.loads(raw[_CITATION_DATA])
    policy = json.loads(raw[_POLICY_DATA])
    if manifest["schema_version"] != 1 or policy["schema_version"] != 1:
        return None
    rows = list(csv.DictReader(raw[_BOOK_DATA].splitlines(keepends=True)))
    by_rid = {f"{Path(_BOOK_DATA).stem}/{row['id']}": row for row in rows}
    if len(by_rid) != len(rows):
        return None
    return raw[_CARD_DATA], manifest["refs"], policy, by_rid


def _locked_book_claim(evidence, *, record=None, kb=None, inputs=None):
    """Exact canonical card unit with every citation, including its local book.

    Never authorize a book body. The only returned technical claim is the
    already checked card sentence. Recheck local bytes and manifest identity
    rather than trusting a model, caller, card title, or review date.
    """
    from app.knowledge import cards, sources

    from .. import source_policy, topics
    from . import index, understanding

    if (
        evidence.source_type != "reviewed_claim"
        or evidence.original_excerpt
        or "book" not in evidence.authority.removeprefix("reviewed_card:").split(",")
        or not evidence.authority.startswith("reviewed_card:")
        or evidence.review_status not in {"author_checked", "ok"}
        or not evidence.reviewed_claim
        or _BOOK_NON_BASIC.search(evidence.reviewed_claim)
        or understanding.risks(evidence.reviewed_claim)
        or set(topics.goals(evidence.reviewed_claim))
        & {"safety", "legal", "price", "period", "method", "diy"}
    ):
        return None
    try:
        inputs = inputs if inputs is not None else _locked_book_inputs(kb)
        if inputs is None:
            return None
        card_text, refs, policy, rows = inputs
        tag, slot_kind, slot_index = evidence.stable_rid.rsplit(":", 2)
        slot = f"{slot_kind}:{slot_index}"
        # This path is only for approved term answer units, not cautions,
        # procedures, or comparison cells.
        if not re.fullmatch(r"answer:\d+", slot):
            return None
        if not tag.startswith("card:"):
            return None
        card_id, version = tag.removeprefix("card:").rsplit("@", 1)
        candidates = [
            row
            for row in map(json.loads, card_text.splitlines())
            if row.get("id") == card_id and str(row.get("version")) == version
        ]
        if len(candidates) != 1:
            return None
        card = cards.AnswerCard.model_validate(candidates[0])
        profile = topics.PROFILES.get(card.id.removeprefix("mokgong."))
        if (
            card.tag != tag
            or card.id != evidence.doc_id
            or card.trade != "mokgong"
            or card.kind != "용어"
            or card.policy
            or profile is None
            or "meaning" not in profile[1]
            or card.verified.status not in {"author_checked", "ok"}
            or card.verified.status != evidence.review_status
        ):
            return None
        units = [(text, cite_refs) for name, text, cite_refs in index._units(card) if name == slot]
        if len(units) != 1 or units[0][0] != evidence.reviewed_claim:
            return None
        body, cite_refs = units[0]
        declared = {source.ref: source for source in card.sources}
        if len(declared) != len(card.sources) or len(set(cite_refs)) != len(cite_refs):
            return None
        linked, books, scopes, titles, kinds, known_dates = [], {}, [], [], [], []
        for ref in cite_refs:
            rid, digest, doc, kind = refs[ref]
            source_identity = f"source:{rid}@{digest}"
            row_policy = policy["entries"].get(rid) or policy["supplemental_entries"].get(rid)
            if not row_policy or row_policy[:3] != [digest, doc, kind]:
                return None
            scope, raw_extract, retrieval = row_policy[3:6]
            if retrieval == "exclude" or raw_extract not in {"conditional", "reviewed_card_only"}:
                return None
            source = declared[ref]
            if source.kind != kind:
                return None
            linked.append(source_identity)
            scopes.append(scope)
            titles.append(source.title)
            kinds.append(kind)
            if record is not None:
                item = record.citations[len(linked) - 1]
                original = kb.records.get(source_identity)
                if (
                    index.source_id(item) != source_identity
                    or (item.doc.title, item.doc.kind, item.doc.pub)
                    != (
                        source.title,
                        source.kind,
                        source.publisher,
                    )
                    or source_policy.entry(item) is None
                    or original is None
                    or original.original is None
                    or original.original.chunk != item.chunk
                    or original.original.doc != item.doc
                    or original.body != item.chunk.text
                    or kb.get(source_identity) != original.evidence
                ):
                    return None
            if kind != "book":
                # Every non-book co-citation still needs its original pinned
                # public metadata and the normal resolver's full checks.
                binding = _reviewed_source_metadata().get(source_identity)
                if not binding or any(
                    binding.get(key) != value
                    for key, value in (
                        ("rid", rid),
                        ("content_sha256", digest),
                        ("doc_id", doc),
                        ("doc_kind", kind),
                        ("publisher", source.publisher),
                        ("title", source.title),
                        ("scope", scope),
                        ("retrieval", retrieval),
                        ("raw_extract", raw_extract),
                    )
                ):
                    return None
                known_dates.append(binding["edition_date"])
                continue
            row = rows.get(rid)
            if (
                row is None
                or scope != "site_book_example"
                or raw_extract != "reviewed_card_only"
                or retrieval != "background_only"
                or row_policy[6] != ref
                or row["ref"] != ref
                or index.digest(row["content"]) != digest
                or row["doc"] != doc
                or row["source_type"] != kind
                or row["source"] != source.title
                or row["source_org"] != source.publisher
                or row["source_org"] != "시공 안내서(책, 팀 내부 참고)"
                or row["page_known"] != "true"
                or not re.fullmatch(r"[1-9]\d*(?:,[1-9]\d*)*", row["page"])
                or not row["section"].strip()
                or not re.fullmatch(r"[0-9a-f]{64}", row["source_sha256"])
                or any(row.get(key) for key in ("source_url", "doc_date", "effective_date"))
            ):
                return None
            if record is not None:
                expected_chunk, expected_doc = sources._own(Path(_BOOK_DATA).stem, row)
                if (
                    item.chunk != expected_chunk
                    or item.doc != expected_doc
                    or original.original.chunk != expected_chunk
                    or original.original.doc != expected_doc
                    or original.evidence.source_type != "background"
                    or original.evidence.original_excerpt
                    or original.evidence.reviewed_claim
                ):
                    return None
            books[source_identity] = row
        if not books or tuple(evidence.related_refs) != tuple(linked):
            return None
        if record is not None and (
            record.body != body
            or record.card_id != card.id
            or tuple(index.source_id(item) for item in record.citations) != tuple(linked)
        ):
            return None
        claim_hash = index.digest(
            index.canonical(
                {
                    "card": card.tag,
                    "slot": slot,
                    "text": body,
                    "sources": sorted(linked),
                    "profile": profile,
                    "verified": card.verified.model_dump(mode="json"),
                }
            )
        )
        if (
            evidence.id != f"claim:{tag}:{slot}@{claim_hash}"
            or evidence.source_sha != claim_hash
            or evidence.title != " / ".join(dict.fromkeys(titles))
            or evidence.edition != " / ".join(dict.fromkeys(known_dates))
            or any(
                f"{row['section']} · {row['page']}쪽" not in evidence.section.split(" / ")
                for row in books.values()
            )
            or evidence.authority != "reviewed_card:" + ",".join(dict.fromkeys(kinds))
            or evidence.applicability
            != (
                "대상: "
                + ", ".join(profile[0])
                + "; 상담 목적: "
                + ", ".join(profile[1])
                + "; 원자료 범위: "
                + ", ".join(dict.fromkeys(scopes))
            )
            or set(evidence.exclusions)
            != {
                "검토된 문장 범위만 사용; 원문 인용 허가를 뜻하지 않음",
                "현장 조건·수치·안전 확정으로 확대하지 않음",
            }
        ):
            return None
        return books
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None


def is_locked_book_definition(evidence, plan) -> bool:
    """Used only for canonical scope rendering, never source admission."""
    return bool(
        (_basic_book_plan(plan) or _book_comparison_owners(plan))
        and _locked_book_claim(evidence) is not None
    )


@lru_cache(maxsize=1)
def _reviewed_source_metadata() -> Mapping[str, dict[str, str]]:
    """Pinned source-origin metadata; item.doc is mutable and not self-authenticating."""
    path = Path(__file__).resolve().parent / "data" / "r27_source_metadata.json"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_METADATA_SHA256:
        raise ValueError("R27 reviewed source metadata SHA mismatch")
    value = json.loads(raw)
    if not isinstance(value, dict) or not value:
        raise ValueError("R27 reviewed source metadata is empty or invalid")
    return MappingProxyType(
        {identity: MappingProxyType(dict(row)) for identity, row in value.items()}
    )


@dataclass(frozen=True)
class SourceProfile:
    """Explicitly reviewed source identity and permitted use boundary."""

    key: str
    identity_tokens: tuple[str, ...]
    jurisdiction: str
    title: str
    url: str
    edition_date: date | None
    source_class: str
    legal_effect: str
    required_context_all: frozenset[str] = frozenset()
    required_context_any: frozenset[str] = frozenset()
    forbidden_context_any: frozenset[str] = frozenset()
    applicability_markers: tuple[str, ...] = ()
    exclusion_markers: tuple[str, ...] = ()
    allowed_source_types: frozenset[str] = frozenset({"reviewed_claim"})
    allowed_authorities: frozenset[str] = frozenset()
    conditions: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    conditional_only: bool = True
    superseded_on: date | None = None
    superseded_by: str = ""
    runtime_eligible: bool = False
    runtime_status: str = "not_runtime_approved"
    provenance_form: Literal["shared", "raw", "reviewed_card"] = "shared"
    bound_claim_id: str = ""
    book_page: str = ""
    book_file_sha256: str = ""
    book_section: str = ""
    prep_question_sha256: str = ""
    prep_owner_quotes: tuple[tuple[str, str], ...] = ()
    book_comparison_question_sha256: str = ""
    book_comparison_owner_quotes: tuple[tuple[str, str], ...] = ()
    book_comparison_facets: tuple[tuple[str, str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.source_class == _BOOK_CLASS:
            if (
                self.edition_date is not None
                or self.url
                or self.provenance_form != "reviewed_card"
                or not self.bound_claim_id.startswith("claim:")
                or self.allowed_source_types != frozenset({"reviewed_claim"})
                or self.allowed_authorities != frozenset({"reviewed_card:book"})
                or not self.book_page
                or not self.book_section
                or not re.fullmatch(r"[0-9a-f]{64}", self.book_file_sha256)
                or not self.conditional_only
                or bool(self.book_comparison_question_sha256)
                != bool(self.book_comparison_owner_quotes)
                or bool(self.book_comparison_facets) != bool(self.book_comparison_owner_quotes)
                or (
                    self.book_comparison_question_sha256
                    and (
                        not re.fullmatch(r"[0-9a-f]{64}", self.book_comparison_question_sha256)
                        or any(
                            not sid or not quote for sid, quote in self.book_comparison_owner_quotes
                        )
                    )
                )
            ):
                raise ValueError("invalid internal reviewed-book profile")
        elif self.source_class == _PREP_CLASS:
            if (
                self.edition_date is not None
                or self.url
                or self.provenance_form != "reviewed_card"
                or not self.bound_claim_id.startswith("claim:")
                or self.allowed_source_types != frozenset({"reviewed_claim"})
                or len(self.allowed_authorities) != 1
                or not all(a.startswith("reviewed_card:") for a in self.allowed_authorities)
                or not self.conditional_only
                or not re.fullmatch(r"[0-9a-f]{64}", self.prep_question_sha256)
                or not self.prep_owner_quotes
                or any(not sid or not quote for sid, quote in self.prep_owner_quotes)
                or (
                    "reviewed_card:book" in self.allowed_authorities
                    and (
                        not self.book_page
                        or not self.book_section
                        or not re.fullmatch(r"[0-9a-f]{64}", self.book_file_sha256)
                    )
                )
            ):
                raise ValueError("invalid local reviewed preparation card provenance")
        elif type(self.edition_date) is not date:
            raise TypeError("SourceProfile.edition_date must be an exact date")
        if self.superseded_on is not None and type(self.superseded_on) is not date:
            raise TypeError("SourceProfile.superseded_on must be an exact date")


@dataclass(frozen=True)
class ReviewedPublisherRule:
    jurisdiction: str
    source_class: str
    legal_effect: str
    conditions: tuple[str, ...]
    exclusions: tuple[str, ...]
    allowed_doc_kinds: frozenset[str] = frozenset()


@dataclass(frozen=True)
class SourceResolverAudit:
    evidence_id: str
    source_identity: str
    publisher: str
    hostname: str
    edition_date: str
    retrieval: str
    raw_extract: str
    result: str
    reason: str = ""


@dataclass(frozen=True, eq=False)
class R24SourceResolution:
    matches: tuple[EvidenceMatch, ...]
    profiles: tuple[SourceProfile, ...]
    audit: tuple[SourceResolverAudit, ...]
    issues: tuple[str, ...]


_ISSUED_RESOLUTIONS: WeakKeyDictionary = WeakKeyDictionary()


def _match_snapshot(matches: Sequence[EvidenceMatch]) -> tuple[str, ...]:
    return tuple(
        json.dumps(
            match.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for match in matches
    )


def _resolution_snapshot(resolution: R24SourceResolution):
    return (
        _match_snapshot(resolution.matches),
        tuple(resolution.profiles),
        tuple(resolution.audit),
        tuple(resolution.issues),
    )


def _issue_resolution(matches, profiles, audit, issues) -> R24SourceResolution:
    """Issue an identity-registered resolver proof with a nested-mutation snapshot."""
    resolution = R24SourceResolution(
        matches=tuple(match.model_copy(deep=True) for match in matches),
        profiles=tuple(profiles),
        audit=tuple(audit),
        issues=tuple(issues),
    )
    _ISSUED_RESOLUTIONS[resolution] = _resolution_snapshot(resolution)
    return resolution


def is_verified_r24_resolution(value) -> bool:
    if not isinstance(value, R24SourceResolution):
        return False
    try:
        expected = _ISSUED_RESOLUTIONS.get(value)
        return expected is not None and expected == _resolution_snapshot(value)
    except (AttributeError, TypeError, ValueError):
        return False


# Exact publisher + hostname pairs reviewed for R27 generic profiles. A Korean
# title, .kr suffix, or publisher name by itself never establishes jurisdiction.
REVIEWED_PUBLISHER_HOSTS: Mapping[tuple[str, str], ReviewedPublisherRule] = MappingProxyType(
    {
        ("국가건설기준센터", "www.kcsc.re.kr"): ReviewedPublisherRule(
            KR,
            "construction_standard",
            "conditional_technical_standard_not_general_consumer_mandate",
            ("해당 KCS 판본과 공사 종류·설계도서·계약 적용 여부를 확인한다.",),
            (
                "국가건설기준의 존재만으로 모든 민간 공사에 동일한 법적 의무가 생긴다고 단정하지 않는다.",
            ),
            frozenset({"kcs"}),
        ),
        ("국가건설기준센터(KCSC)", "www.kcsc.re.kr"): ReviewedPublisherRule(
            KR,
            "construction_standard",
            "conditional_technical_standard_not_general_consumer_mandate",
            ("해당 KCS 판본과 공사 종류·설계도서·계약 적용 여부를 확인한다.",),
            (
                "국가건설기준의 존재만으로 모든 민간 공사에 동일한 법적 의무가 생긴다고 단정하지 않는다.",
            ),
            frozenset({"kcs"}),
        ),
        ("LX하우시스 (LX Z:IN 시공 가이드)", "www.lxzin.com"): ReviewedPublisherRule(
            KR,
            "manufacturer_guide",
            "recommended_qa_not_legal_mandate",
            ("제조사 가이드의 해당 제품·공법·시공 조건에 한정한 권장 QA다.",),
            ("법정 의무나 현장 원인 확정으로 확대하지 않는다.",),
            frozenset({"maker_guide"}),
        ),
        ("LX하우시스 LX Z:IN 스타일 가이드", "www.lxzin.com"): ReviewedPublisherRule(
            KR,
            "manufacturer_guide",
            "recommended_qa_not_legal_mandate",
            ("제조사 가이드의 해당 제품·공법·시공 조건에 한정한 권장 QA다.",),
            ("법정 의무나 현장 원인 확정으로 확대하지 않는다.",),
            frozenset({"maker"}),
        ),
        ("국토교통부(주택건설운영과)", "www.law.go.kr"): ReviewedPublisherRule(
            KR,
            "official_legal_reference",
            "official_legal_reference_scope_limited",
            ("해당 법령·고시의 조항·시행일·적용 대상·의무 주체를 확인한다.",),
            ("일반 소비자에게 별도 서류 제출 의무가 있다고 확대하지 않는다.",),
            frozenset({"gov_notice"}),
        ),
        ("국가법령정보센터(법제처)", "www.law.go.kr"): ReviewedPublisherRule(
            KR,
            "official_legal_reference",
            "official_legal_reference_scope_limited",
            ("해당 법령·고시의 조항·시행일·적용 대상·의무 주체를 확인한다.",),
            ("일반 소비자에게 별도 서류 제출 의무가 있다고 확대하지 않는다.",),
            frozenset({"law"}),
        ),
        ("국토교통부(건축정책과)", "www.law.go.kr"): ReviewedPublisherRule(
            KR,
            "official_legal_reference",
            "official_legal_reference_scope_limited",
            ("해당 법령·고시의 조항·시행일·적용 대상·의무 주체를 확인한다.",),
            ("일반 소비자에게 별도 서류 제출 의무가 있다고 확대하지 않는다.",),
            frozenset({"gov_notice"}),
        ),
        ("법제처 생활법령정보", "easylaw.go.kr"): ReviewedPublisherRule(
            KR,
            "official_public_guidance",
            "official_public_guidance_not_standalone_legal_duty",
            ("생활법령 안내는 관련 법령 원문과 실제 적용 대상을 확인하기 위한 안내다.",),
            ("안내문만으로 개별 사건의 법적 결론을 확정하지 않는다.",),
            frozenset({"gov_guide"}),
        ),
        ("KCC", "webzine2024.kccworld.co.kr"): ReviewedPublisherRule(
            KR,
            "manufacturer_guide",
            "recommended_qa_not_legal_mandate",
            ("제조사 기술자료의 해당 제품·시공 조건에 한정한다.",),
            ("법정 의무나 다른 제품의 성능으로 일반화하지 않는다.",),
            frozenset({"maker"}),
        ),
        ("인천광역시 공단소방서 예방안전과", "www.incheon.go.kr"): ReviewedPublisherRule(
            KR,
            "official_safety_guidance",
            "official_public_safety_guidance_not_general_requirement",
            ("해당 소방기관 안내의 대상·장소·상황 범위에 한정한다.",),
            ("일반 목공 시공의 법정 의무나 현장 적합성 보장으로 확대하지 않는다.",),
            frozenset({"gov_guide"}),
        ),
    }
)

_REVIEWED_CARD_EXCLUSION_MARKERS = (
    "검토된 문장 범위만 사용",
    "현장 조건·수치·안전 확정으로 확대하지 않음",
)


# Narrow source identities. Jurisdiction is never inferred from Korean prose.
SOURCE_PROFILES: tuple[SourceProfile, ...] = (
    SourceProfile(
        key="KR-BUILDING-ACT-52-5-2026",
        identity_tokens=(
            "r18:official-claim:F01",
            "r22:official-claim:F01",
        ),
        jurisdiction=KR,
        title="건축법 제52조의5",
        url="https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1030364541",
        edition_date=date(2026, 11, 12),
        source_class="law",
        legal_effect="mandatory_if_statutory_quality_recognition_target_applies",
        allowed_authorities=frozenset({"law", "reviewed_card:law"}),
        runtime_status="not_imported_not_runtime_eligible",
        required_context_all=frozenset({"fire_resistance", "document_request"}),
        applicability_markers=("제52조의5", "법정 품질인정 대상"),
        exclusion_markers=("모든 석고보드", "조립체"),
        conditions=(
            "대통령령 등에서 정한 법정 품질인정 대상 건축자재등 또는 내화구조에 해당하는지 먼저 확인한다.",
            "품질인정 대상에 해당하는 경우에 한해 인정받은 내용과 일치하는 제조·유통·시공 의무를 설명한다.",
        ),
        exclusions=(
            "모든 방화 석고보드나 일반 가벽이 법정 품질인정 대상이라고 단정하지 않는다.",
            "보드 명칭이나 단일 제품 시험만으로 조립체의 내화성능·인정 범위를 보장하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-MOLIT-QUALITY-2025-508",
        identity_tokens=(
            "r18:official-claim:F02",
            "r22:official-claim:F02",
        ),
        jurisdiction=KR,
        title="건축자재등 품질인정 및 관리기준",
        url="https://www.law.go.kr/LSW/admRulInfoR.do?admRulSeq=2100000264534&efYd=20250919",
        edition_date=date(2025, 9, 19),
        source_class="government_notice",
        legal_effect="mandatory_for_recognition_holder_and_limited_recipients",
        allowed_authorities=frozenset({"gov_notice", "reviewed_card:gov_notice"}),
        runtime_status="not_imported_not_runtime_eligible",
        required_context_all=frozenset({"fire_resistance", "document_request"}),
        applicability_markers=("제15조", "인정업자"),
        exclusion_markers=("소비자에게 직접", "서류 존재만으로"),
        conditions=(
            "법정 품질인정 대상 자재등에 한정한다.",
            "자체 품질관리 의무 주체는 인정업자이며, 제출 상대는 건축자재유통업자 또는 공사시공자다.",
            "품질관리서와 규칙 제24조의9 제2항 제4호 가목·나목의 서류라는 인용 범위를 유지한다.",
            "소비자가 모든 문서를 직접 제공받을 법정 의무나 권리가 있다고 확대하지 않는다.",
        ),
        exclusions=(
            "일반 소비자에게 직접 모든 서류를 제공해야 한다는 의무로 바꾸지 않는다.",
            "서류가 있다는 이유만으로 특정 제품·조립체의 현장 적합성이나 성능을 확정하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-MOLIT-FIRE-RULE-1631",
        identity_tokens=(
            "r18:official-claim:F03",
            "r22:official-claim:F03",
        ),
        jurisdiction=KR,
        title="건축물의 피난ㆍ방화구조 등의 기준에 관한 규칙",
        url="https://www.law.go.kr/LSW/lsInfoR.do?efYd=20261006&lsiSeq=291033",
        edition_date=date(2026, 10, 6),
        source_class="ministerial_rule",
        legal_effect="official_kict_manufacturing_site_inspection_scope_only",
        allowed_authorities=frozenset(
            {
                "law",
                "ministerial_rule",
                "reviewed_card:law",
                "reviewed_card:ministerial_rule",
            }
        ),
        runtime_status="not_imported_not_runtime_eligible",
        required_context_all=frozenset({"kict_inspection"}),
        applicability_markers=("제24조의9", "한국건설기술연구원장"),
        exclusion_markers=("소비자 직접 제출 의무", "제4호 다·라목"),
        conditions=(
            "한국건설기술연구원장이 법정 품질인정자재등의 제조현장 등을 점검하는 범위다.",
            "열거된 일부 확인 항목이며 소비자용 의무 체크리스트가 아니다.",
            "제품별 세부 인정내용과 설계도서·작업설명서의 실제 일치 여부는 개별 자료로 확인한다.",
        ),
        exclusions=(
            "한국건설기술연구원장의 점검 사항을 소비자의 직접 제출 요구권이나 일반 시공자 의무로 바꾸지 않는다.",
            "열거되지 않은 조항의 문서·시험 항목을 추정하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-NFA-NFTC103-2026-35",
        identity_tokens=("r22:official-claim:C-FIRE-01",),
        jurisdiction=KR,
        title="스프링클러설비의 화재안전기술기준(NFTC 103)",
        url="https://www.law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1029423769",
        edition_date=date(2026, 7, 1),
        source_class="official_fire_safety_technical_standard",
        legal_effect="official_fire_system_technical_standard_scope_only",
        allowed_authorities=frozenset({"gov_notice", "reviewed_card:gov_notice"}),
        runtime_status="not_imported_not_runtime_eligible",
        required_context_all=frozenset({"fire_resistance"}),
        applicability_markers=("소방설비 설치·관리 기준",),
        exclusion_markers=("자가 설계", "현장 승인"),
        conditions=(
            "스프링클러설비의 설치·관리 적용 대상과 공고 제2026-35호 판본·경과조치를 확인하는 소방 전문가 점검 범위다.",
            "장애물과 이격 예외는 해당 설비와 관할 판단 범위에 한정한다.",
        ),
        exclusions=(
            "벽체·천장 마감재의 내화성능이나 품질인정 자료로 사용하지 않는다.",
            "헤드 이설·추가·배관 변경 또는 천장 공사를 승인하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-NFA-NFTC203-2026-10",
        identity_tokens=("r22:official-claim:C-FIRE-02",),
        jurisdiction=KR,
        title="자동화재탐지설비 및 시각경보장치의 화재안전기술기준(NFTC 203)",
        url="https://www.law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1029423769",
        edition_date=date(2026, 3, 1),
        source_class="official_fire_safety_technical_standard",
        legal_effect="official_fire_system_technical_standard_scope_only",
        allowed_authorities=frozenset({"gov_notice", "reviewed_card:gov_notice"}),
        runtime_status="not_imported_not_runtime_eligible",
        required_context_all=frozenset({"fire_resistance"}),
        applicability_markers=("소방설비 설치·관리 기준",),
        exclusion_markers=("자가 설계", "현장 승인"),
        conditions=(
            "자동화재탐지설비의 적용 대상·감지기 형식·공고 제2026-10호 판본과 경과조치를 확인하는 소방 전문가 점검 범위다.",
            "실내 공기유입구 관련 항목을 모든 환기구로 확대하지 않는다.",
        ),
        exclusions=(
            "벽체·천장 마감재의 내화성능이나 품질인정 자료로 사용하지 않는다.",
            "감지기 이설·배선·환기설비 변경 또는 화재안전 적법성을 승인하지 않는다.",
        ),
    ),
    SourceProfile(
        key="GB-ENG-MHCLG-DAMP-MOULD-2026",
        identity_tokens=(
            "r18:official-claim:C07",
            "r22:official-claim:C07",
            "r22:official-claim:T03",
        ),
        jurisdiction=GB_ENG,
        title="Understanding and addressing the health risks of damp and mould in the home",
        url="https://www.gov.uk/government/publications/damp-and-mould-understanding-and-addressing-the-health-risks-for-rented-housing-providers/understanding-and-addressing-the-health-risks-of-damp-and-mould-in-the-home--2",
        edition_date=date(2026, 4, 1),
        source_class="government_guide",
        legal_effect="foreign_physical_guidance_only",
        allowed_authorities=frozenset({"gov_guide", "reviewed_card:gov_guide"}),
        runtime_status="not_imported_not_runtime_approved",
        required_context_all=frozenset({"rain_linked_moisture", "first_inspection"}),
        applicability_markers=("잉글랜드", "임대주택"),
        exclusion_markers=("한국에 적용 금지", "고소작업"),
        conditions=(
            "잉글랜드 임대주택 제공자 안내의 일반 물리적 관찰 항목만 해당한다.",
            "국내 법률·임대인 의무·기한·보상 규칙의 근거로 사용하지 않는다.",
        ),
        exclusions=(
            "대한민국의 법정 의무나 국내 누수 진단 근거로 사용하지 않는다.",
            "고소작업·외벽 접근·개구·설비 분해를 지시하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-MOLIT-HOUSING-DEFECT-2026-360",
        identity_tokens=(
            "r18:official-claim:C11",
            "r22:official-claim:C11",
        ),
        jurisdiction=KR,
        title="공동주택 하자의 조사, 보수비용 산정 및 하자판정기준",
        url="https://www.law.go.kr/LSW/admRulInfoR.do?admRulSeq=2100000282400",
        edition_date=date(2026, 7, 8),
        source_class="government_notice",
        legal_effect="committee_leak_investigation_procedure_only",
        allowed_authorities=frozenset({"gov_notice", "reviewed_card:gov_notice"}),
        runtime_status="not_imported_not_runtime_eligible",
        required_context_all=frozenset({"apartment_defect", "legal_dispute"}),
        applicability_markers=("제48조", "위원회"),
        exclusion_markers=("강제 검사 절차로 확대 금지", "소비자 직접 감촉"),
        conditions=(
            "공동주택 하자심사·분쟁조정위원회의 조사·판정 목적과 누수 조사 조항에 한정한다.",
            "제48조의 육안·감촉 조사 원칙과 별표 6 위임을 구분한다.",
        ),
        exclusions=(
            "일반 주택의 자가 진단이나 목공 상담의 의무 검사 절차로 확대하지 않는다.",
            "소비자에게 감촉조사나 위험한 조사를 직접 지시하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-MOLIT-HOUSING-DEFECT-2026-360-K8",
        identity_tokens=("construction:gov-haja-2026-008",),
        jurisdiction=KR,
        title="공동주택 하자의 조사, 보수비용 산정 및 하자판정기준",
        url="https://www.law.go.kr/LSW/admRulInfoP.do?admRulSeq=2100000282400",
        edition_date=date(2026, 7, 8),
        source_class="government_notice",
        legal_effect="committee_leak_investigation_procedure_only",
        allowed_authorities=frozenset({"gov_notice", "reviewed_card:gov_notice"}),
        runtime_status="not_in_mokgong_source_policy",
        required_context_all=frozenset({"apartment_defect", "legal_dispute"}),
        applicability_markers=("누수",),
        conditions=(
            "제10조의 누수 분류와 제48조의 위원회 누수 조사 절차에 한정한다.",
            "방수공사·비방수공사·창호공사 분류를 일반 현장 진단의 확정으로 사용하지 않는다.",
        ),
        exclusions=(
            "일반 자가 점검 의무나 현장 원인 확정으로 확대하지 않는다.",
            "별표 6의 세부 조사방법을 이 자료에 없는 내용으로 보충하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-LX-LEAK-CHECK-2025-06-19-K380",
        identity_tokens=("consult_knowledge_rag/construction:lx-7454-001",),
        jurisdiction=KR,
        title="장마철 꼼꼼한 누수 대비, 필수 점검 사항부터 예방 및 대처법까지",
        url="https://www.lxzin.com/styling/expert-style/detail/7454",
        edition_date=date(2025, 6, 19),
        source_class="manufacturer_guide",
        legal_effect="recommended_qa_not_legal_mandate",
        allowed_authorities=frozenset(
            {
                "maker",
                "maker_guide",
                "reviewed_card:maker",
                "reviewed_card:maker_guide",
            }
        ),
        runtime_status="not_in_mokgong_source_policy",
        required_context_all=frozenset({"first_inspection"}),
        required_context_any=frozenset({"rain_linked_moisture", "moisture_observation"}),
        conditions=(
            "국내 제조사 가이드의 권장 관찰 항목이며 법정 검사·의무 점검 기준이 아니다.",
            "외벽 균열·백화, 배수구 흐름, 창틀과 벽·바닥 접합부 및 실리콘 상태는 안전하게 볼 수 있는 범위에서만 확인한다.",
            "관찰 항목만으로 누수 원인이나 책임을 확정하지 않는다.",
        ),
        exclusions=(
            "법적 의무나 법정 수치 기준으로 표현하지 않는다.",
            "외벽 고소 접근·개구·설비 분해를 권하지 않는다.",
        ),
    ),
    SourceProfile(
        key="KR-LX-LEAK-CHECK-2025-06-19-K381",
        identity_tokens=("consult_knowledge_rag/construction:lx-7454-002",),
        jurisdiction=KR,
        title="장마철 꼼꼼한 누수 대비, 필수 점검 사항부터 예방 및 대처법까지",
        url="https://www.lxzin.com/styling/expert-style/detail/7454",
        edition_date=date(2025, 6, 19),
        source_class="manufacturer_guide",
        legal_effect="recommended_qa_not_legal_mandate",
        allowed_authorities=frozenset(
            {
                "maker",
                "maker_guide",
                "reviewed_card:maker",
                "reviewed_card:maker_guide",
            }
        ),
        runtime_status="not_in_mokgong_source_policy",
        required_context_all=frozenset({"first_inspection"}),
        required_context_any=frozenset({"rain_linked_moisture", "moisture_observation"}),
        conditions=(
            "국내 제조사 가이드의 권장 대처·기록 항목이며 법정 의무가 아니다.",
            "누수 위치·범위·유입 경로를 안전한 실내 관찰과 사진·영상으로 기록하고 관리 주체 및 관련 세대에 알리는 참고 항목이다.",
            "외벽인지 배관인지에 따라 진단과 보수 범위가 달라질 수 있으므로 전문 진단으로 확인한다.",
        ),
        exclusions=(
            "법적 책임 주체·하자 판정·보수 의무를 이 자료만으로 확정하지 않는다.",
            "물이 전기설비에 닿았거나 감전 위험이 있으면 물에 접근하거나 만지지 않는다.",
        ),
    ),
)


def empty_r24_source_resolution() -> R24SourceResolution:
    """Return an issued empty proof for the no-retrieval branch; never fabricate one inline."""
    return _issue_resolution((), SOURCE_PROFILES, (), ())


@dataclass(frozen=True)
class FacetRequest:
    """Server-owned facet and the observed evidence IDs associated with it.

    candidate_evidence_ids must be produced before draft generation. It is not
    a model-selected list and must not be populated from draft proposals.
    """

    facet_id: str
    subquestion_id: str
    text: str
    candidate_evidence_ids: tuple[str, ...]
    context_tags: frozenset[str] = frozenset()


@dataclass(frozen=True)
class SourceDecision:
    facet_id: str
    evidence_id: str
    eligible: bool
    profile_keys: tuple[str, ...]
    jurisdiction: str
    edition: str
    source_class: str
    legal_effect: str
    runtime_status: str
    support_before: str
    support_after: str
    reason_codes: tuple[str, ...]
    conditions: tuple[str, ...]
    exclusions: tuple[str, ...]
    source_urls: tuple[str, ...]


@dataclass(frozen=True, eq=False)
class SourceFilterResult:
    matches: tuple[EvidenceMatch, ...]
    facets: tuple[FacetRequest, ...]
    eligible_by_facet: Mapping[str, tuple[str, ...]]
    decisions: tuple[SourceDecision, ...]
    policy_notes_by_facet: Mapping[str, tuple[str, ...]]


_ISSUED_FILTER_RESULTS: WeakKeyDictionary = WeakKeyDictionary()


def _source_filter_snapshot(result: SourceFilterResult):
    return (
        _match_snapshot(result.matches),
        tuple(result.facets),
        tuple(sorted((key, tuple(value)) for key, value in result.eligible_by_facet.items())),
        tuple(result.decisions),
        tuple(sorted((key, tuple(value)) for key, value in result.policy_notes_by_facet.items())),
    )


def _issue_source_filter_result(
    matches,
    facets,
    eligible_by_facet,
    decisions,
    policy_notes_by_facet,
    *,
    resolution,
):
    """Issue a filter proof only when its allowlist matches an issued R24 proof."""
    if not is_verified_r24_resolution(resolution):
        raise TypeError(
            "SourceFilterResult issuance requires an issued, unchanged R24SourceResolution"
        )
    eligible = {key: tuple(value) for key, value in eligible_by_facet.items()}
    facet_rows = tuple(facets)
    decision_rows = tuple(decisions)
    facet_ids = [facet.facet_id for facet in facet_rows]
    if len(facet_ids) != len(set(facet_ids)) or set(eligible) != set(facet_ids):
        raise ValueError("SourceFilterResult facet identities are not unique and complete")
    candidate_pairs = {
        (facet.facet_id, evidence_id)
        for facet in facet_rows
        for evidence_id in facet.candidate_evidence_ids
    }
    decision_pairs = [(decision.facet_id, decision.evidence_id) for decision in decision_rows]
    if len(decision_pairs) != len(set(decision_pairs)) or set(decision_pairs) != candidate_pairs:
        raise ValueError("SourceFilterResult decisions do not exactly bind facet candidates")
    expected = {
        facet.facet_id: tuple(
            decision.evidence_id
            for decision in decision_rows
            if decision.facet_id == facet.facet_id and decision.eligible
        )
        for facet in facet_rows
    }
    if eligible != expected:
        raise ValueError("SourceFilterResult eligibility does not match its decision rows")
    match_rows = tuple(match.model_copy(deep=True) for match in matches)
    match_by_id = {match.evidence.id: match for match in match_rows}
    eligible_union = {evidence_id for values in eligible.values() for evidence_id in values}
    if len(match_by_id) != len(match_rows) or set(match_by_id) != eligible_union:
        raise ValueError("SourceFilterResult matches do not exactly bind eligible evidence")
    resolution_by_id = {match.evidence.id: match for match in resolution.matches}
    if len(resolution_by_id) != len(resolution.matches):
        raise ValueError("R24 resolution contains duplicate evidence identities")
    if any(
        evidence_id not in resolution_by_id
        for facet in facet_rows
        for evidence_id in facet.candidate_evidence_ids
    ):
        raise ValueError(
            "SourceFilterResult facet candidates are not all present in R24 resolution"
        )
    profile_keys = {profile.key for profile in resolution.profiles}
    if any(not set(decision.profile_keys).issubset(profile_keys) for decision in decision_rows):
        raise ValueError("SourceFilterResult decisions reference profiles outside R24 resolution")
    expected_owners: dict[str, list[str]] = defaultdict(list)
    expected_supports: dict[str, list[str]] = defaultdict(list)
    for facet in facet_rows:
        for evidence_id in eligible[facet.facet_id]:
            if facet.subquestion_id not in expected_owners.setdefault(evidence_id, []):
                expected_owners[evidence_id].append(facet.subquestion_id)
            decision = next(
                row
                for row in decision_rows
                if row.facet_id == facet.facet_id and row.evidence_id == evidence_id
            )
            expected_supports[evidence_id].append(decision.support_after)
    for evidence_id, match in match_by_id.items():
        original = resolution_by_id[evidence_id]
        expected_support = (
            "conditional" if "conditional" in expected_supports[evidence_id] else original.support
        )
        if (
            match.evidence.model_dump(mode="json") != original.evidence.model_dump(mode="json")
            or not set(match.subquestion_ids).issubset(set(original.subquestion_ids))
            or list(match.subquestion_ids) != expected_owners[evidence_id]
            or match.support != expected_support
        ):
            raise ValueError(
                "SourceFilterResult match identity, ownership or support differs from R24 facet decisions"
            )
    expected_notes = {
        facet.facet_id: tuple(
            dict.fromkeys(
                value
                for decision in decision_rows
                if decision.facet_id == facet.facet_id and decision.eligible
                for value in (*decision.conditions, *decision.exclusions)
            )
        )
        for facet in facet_rows
    }
    notes = {key: tuple(value) for key, value in policy_notes_by_facet.items()}
    if notes != expected_notes:
        raise ValueError("SourceFilterResult policy notes differ from eligible R24 facet decisions")
    result = SourceFilterResult(
        matches=match_rows,
        facets=facet_rows,
        eligible_by_facet=eligible,
        decisions=decision_rows,
        policy_notes_by_facet=notes,
    )
    _ISSUED_FILTER_RESULTS[result] = (_source_filter_snapshot(result), resolution)
    return result


def is_verified_source_filter_result(value) -> bool:
    if not isinstance(value, SourceFilterResult):
        return False
    try:
        issued = _ISSUED_FILTER_RESULTS.get(value)
        if issued is None:
            return False
        expected, resolution = issued
        return is_verified_r24_resolution(resolution) and expected == _source_filter_snapshot(value)
    except (AttributeError, TypeError, ValueError):
        return False


@dataclass(frozen=True)
class FacetEvidenceMetrics:
    facet_id: str
    retrieval_owner_top5_ids: tuple[str, ...]
    hit_at_5_ids: tuple[str, ...]
    eligible_hit_at_5_ids: tuple[str, ...]
    direct_support_ids: tuple[str, ...]
    selected_ids: tuple[str, ...]
    eligible_selected_ids: tuple[str, ...]
    final_use_ids: tuple[str, ...]
    eligible_but_unused_ids: tuple[str, ...]
    unselected_eligible_ids: tuple[str, ...]
    selected_but_unused_ids: tuple[str, ...]
    final_use_ineligible_ids: tuple[str, ...]

    @property
    def hit_at_5(self) -> int:
        return len(self.hit_at_5_ids)

    @property
    def direct_support(self) -> int:
        return len(self.direct_support_ids)

    @property
    def selected(self) -> int:
        return len(self.selected_ids)

    @property
    def final_use(self) -> int:
        return len(self.final_use_ids)

    @property
    def eligible_but_unused(self) -> int:
        return len(self.eligible_but_unused_ids)


def infer_context_tags(question: str, facet_text: str = "") -> frozenset[str]:
    """Deterministic context tags; no LLM, embedding, or source-side inference."""
    text = f"{question} {facet_text}"
    tags: set[str] = set()
    if _FIRE.search(text):
        tags.add("fire_resistance")
    if _DOCUMENT.search(text):
        tags.add("document_request")
    if _QUALITY_RECOGNITION.search(text):
        tags.add("quality_recognition_named")
    if _KICT.search(text):
        tags.add("kict_inspection")
    if _RAIN.search(text):
        tags.add("rain_linked_moisture")
    if _MOISTURE.search(text):
        tags.add("moisture_observation")
    if _FIRST_CHECK.search(text):
        tags.add("first_inspection")
    if _APARTMENT.search(text):
        tags.add("apartment_defect")
    if _DISPUTE.search(text):
        tags.add("legal_dispute")
    return frozenset(tags)


def generic_profile_from_verified_metadata(
    *,
    source_identity: str,
    jurisdiction: str,
    title: str,
    url: str,
    edition_date: date,
    authority_values: Iterable[str],
    source_class: str,
    legal_effect: str,
    upstream_policy_eligible: bool,
    allowed_source_types: Iterable[str] = ("reviewed_claim",),
    conditional_only: bool = True,
    superseded_on: date | None = None,
    superseded_by: str = "",
    required_context_all: Iterable[str] = (),
    required_context_any: Iterable[str] = (),
    forbidden_context_any: Iterable[str] = (),
    applicability_markers: Iterable[str] = (),
    exclusion_markers: Iterable[str] = (),
    conditions: Iterable[str] = (),
    exclusions: Iterable[str] = (),
) -> SourceProfile:
    """Build a generic profile only from explicit, already-verified metadata.

    This is the safe extension path for existing R24/R25/R26 reviewed claims:
    the caller must supply the exact source identity, jurisdiction, edition,
    title, URL, authority class and a positive upstream source-policy decision.
    No Korean jurisdiction, date, or authority is inferred from text or IDs.
    """
    authorities = frozenset(value.strip() for value in authority_values if value.strip())
    source_types = frozenset(value.strip() for value in allowed_source_types if value.strip())
    if not _SOURCE_REF.fullmatch(source_identity.strip()):
        raise ValueError("an exact source:{rid}@{sha256} reference is required")
    if jurisdiction not in {KR, GB_ENG}:
        raise ValueError("jurisdiction must be an explicitly reviewed supported code")
    if not title.strip() or not url.startswith("https://"):
        raise ValueError("exact source title and HTTPS URL are required")
    if type(edition_date) is not date:
        raise TypeError("an exact source edition date is required")
    if not authorities or not source_types:
        raise ValueError("explicit authority values and source types are required")
    applicability_marker_values = tuple(
        marker for marker in applicability_markers if marker.strip()
    )
    exclusion_marker_values = tuple(marker for marker in exclusion_markers if marker.strip())
    if not applicability_marker_values or not exclusion_marker_values:
        raise ValueError("explicit applicability and exclusion markers are required")
    if not source_class.strip() or not legal_effect.strip():
        raise ValueError("source class and legal effect must be explicit")
    if upstream_policy_eligible is not True:
        raise ValueError("upstream R24/source-policy eligibility must be confirmed")
    return SourceProfile(
        key=f"VERIFIED:{source_identity.strip()}",
        identity_tokens=(source_identity.strip(),),
        jurisdiction=jurisdiction,
        title=title.strip(),
        url=url,
        edition_date=edition_date,
        source_class=source_class.strip(),
        legal_effect=legal_effect.strip(),
        allowed_source_types=source_types,
        allowed_authorities=authorities,
        required_context_all=frozenset(required_context_all),
        required_context_any=frozenset(required_context_any),
        forbidden_context_any=frozenset(forbidden_context_any),
        applicability_markers=applicability_marker_values,
        exclusion_markers=exclusion_marker_values,
        conditions=tuple(conditions),
        exclusions=tuple(exclusions),
        conditional_only=conditional_only,
        superseded_on=superseded_on,
        superseded_by=superseded_by,
        runtime_eligible=True,
        runtime_status="upstream_source_policy_approved",
    )


def resolve_r24_source_profiles(
    kb,
    plan,
    candidates: Sequence[EvidenceMatch],
) -> R24SourceResolution:
    """Recheck R24 eligibility and resolve each provenance form fail-closed.

    Raw BM25 records require exact ``source_policy.entry`` identity and a
    conditional raw-extract policy. Reviewed-card records require every exact
    citation/ref/hash and an allowlisted publisher+hostname pair. R18/R22
    official overlays are accepted only through their immutable index ``get``
    checks and retain their existing static profile/runtime status.
    """
    from .. import source_policy
    from . import index, r18_knowledge, r22_knowledge, r24_retrieval

    immutable_overlay_index = isinstance(kb, (r18_knowledge.R18Index, r22_knowledge.R22Index))
    r24_matches, r24_issues = r24_retrieval.eligible_matches(kb, plan, list(candidates))
    r24_ids = {match.evidence.id for match in r24_matches}
    profiles: dict[str, SourceProfile] = {profile.key: profile for profile in SOURCE_PROFILES}
    audit: list[SourceResolverAudit] = []
    verified_matches: list[EvidenceMatch] = []
    canonical_prep_index = None

    def rejected(
        evidence_id: str,
        reason: str,
        *,
        source_identity: str = "",
        publisher: str = "",
        hostname: str = "",
        edition_date: str = "",
        retrieval: str = "",
        raw_extract: str = "",
    ) -> None:
        audit.append(
            SourceResolverAudit(
                evidence_id=evidence_id,
                source_identity=source_identity,
                publisher=publisher,
                hostname=hostname,
                edition_date=edition_date,
                retrieval=retrieval,
                raw_extract=raw_extract,
                result="rejected",
                reason=reason,
            )
        )

    def source_metadata(item, source_identity, policy):
        publisher = str(item.doc.pub or "").strip()
        parsed = urlsplit(str(item.doc.url or ""))
        hostname = (parsed.hostname or "").casefold()
        raw_date = str(item.doc.date or "").strip()
        if policy is None:
            return None, "source_policy_exact_row_or_body_sha_missing"
        binding = _reviewed_source_metadata().get(source_identity)
        if binding is None:
            return None, "source_metadata_binding_missing"
        rule = REVIEWED_PUBLISHER_HOSTS.get((publisher, hostname))
        if (
            parsed.scheme.casefold() != "https"
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in {None, 443}
        ):
            return None, "source_https_hostname_invalid"
        if rule is None:
            return None, "publisher_hostname_pair_not_allowlisted"
        if item.doc.kind not in rule.allowed_doc_kinds:
            return None, "publisher_doc_kind_not_allowlisted"
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
            return None, "source_edition_date_not_strict_iso"
        try:
            edition = date.fromisoformat(raw_date)
        except ValueError:
            return None, "source_edition_date_invalid"
        actual = {
            "rid": item.chunk.rid,
            "content_sha256": index.digest(item.chunk.text),
            "doc_id": item.chunk.doc,
            "doc_kind": item.doc.kind,
            "publisher": publisher,
            "hostname": hostname,
            "url": str(item.doc.url),
            "title": str(item.doc.title),
            "edition_date": raw_date,
            "scope": policy.scope,
            "retrieval": policy.retrieval,
            "raw_extract": policy.raw_extract,
        }
        if actual != binding:
            return None, "source_metadata_binding_mismatch"
        return {
            "publisher": publisher,
            "hostname": hostname,
            "edition_date": raw_date,
            "edition": edition,
            "url": str(item.doc.url),
            "doc_kind": item.doc.kind,
        }, ""

    def audit_source(evidence_id, source_identity, metadata, policy, result, reason):
        audit.append(
            SourceResolverAudit(
                evidence_id=evidence_id,
                source_identity=source_identity,
                publisher=metadata["publisher"] if metadata else "",
                hostname=metadata["hostname"] if metadata else "",
                edition_date=metadata["edition_date"] if metadata else "",
                retrieval=getattr(policy, "retrieval", "") if policy else "",
                raw_extract=getattr(policy, "raw_extract", "") if policy else "",
                result=result,
                reason=reason,
            )
        )

    def reject(evidence_id, reason, *, source_identity="", metadata=None, policy=None):
        audit_source(evidence_id, source_identity, metadata, policy, "rejected", reason)

    for match in r24_matches:
        evidence = match.evidence
        record = kb.records.get(evidence.id)
        if record is None:
            rejected(evidence.id, "r24_record_missing")
            continue
        indexed = kb.get(evidence.id)
        if (
            indexed is None
            or indexed.model_dump(mode="json") != evidence.model_dump(mode="json")
            or record.evidence.model_dump(mode="json") != evidence.model_dump(mode="json")
        ):
            rejected(evidence.id, "r24_record_evidence_identity_mismatch")
            continue

        # 1. Original BM25 source (including a verified summary row whose
        #    source identity is still the original, policy-locked corpus row).
        if record.original is not None:
            if record.citations or evidence.related_refs:
                rejected(evidence.id, "record_has_ambiguous_original_and_card_citations")
                continue
            item = record.original
            try:
                source_identity = index.source_id(item)
                policy = source_policy.entry(item)
                metadata, metadata_error = source_metadata(item, source_identity, policy)
            except Exception:  # noqa: BLE001 - 출처 메타데이터 오류는 해당 후보만 거부한다.
                reject(evidence.id, "raw_source_metadata_unreadable")
                continue
            reason = metadata_error
            if reason:
                pass
            elif source_identity != evidence.id:
                reason = "raw_source_id_not_exact"
            elif item.chunk.rid != evidence.stable_rid or item.chunk.doc != evidence.doc_id:
                reason = "raw_source_rid_or_doc_mismatch"
            elif (
                index.digest(item.chunk.text) != evidence.source_sha
                or record.body != item.chunk.text
            ):
                reason = "raw_source_body_sha_mismatch"
            elif policy is None:
                reason = "source_policy_exact_row_or_body_sha_missing"
            elif policy.retrieval == "exclude":
                reason = "source_policy_retrieval_exclude"
            elif policy.retrieval != "conditional" or policy.raw_extract != "conditional":
                reason = "raw_source_policy_not_conditional_direct_extract"
            elif evidence.source_type not in {"original", "reviewed_claim"}:
                reason = "raw_source_type_invalid"
            elif evidence.title != item.doc.title or evidence.authority != item.doc.kind:
                reason = "raw_source_title_or_authority_mismatch"
            elif _edition_dates(evidence.edition) != frozenset({metadata["edition"]}):
                reason = "raw_source_edition_mismatch"
            elif not policy.scope or policy.scope not in evidence.applicability:
                reason = "raw_source_applicability_scope_mismatch"
            elif "출처 범위 밖 수치·현장 확정 금지" not in evidence.exclusions:
                reason = "raw_source_exclusion_metadata_missing"
            elif evidence.review_status not in _ALLOWED_REVIEW_STATES:
                reason = "raw_source_review_status_invalid"
            if reason:
                reject(
                    evidence.id,
                    reason,
                    source_identity=source_identity,
                    metadata=metadata,
                    policy=policy,
                )
                continue
            rule = REVIEWED_PUBLISHER_HOSTS[(metadata["publisher"], metadata["hostname"])]
            source_conditions = rule.conditions
            source_exclusions = rule.exclusions
            if (
                item.chunk.rid == _WOOD_BASEBOARD_MATERIAL_RID
                and policy.scope == _WOOD_BASEBOARD_MATERIAL_SCOPE
            ):
                source_conditions = (
                    *source_conditions,
                    "이 요약은 목재 자재 일반을 다룹니다. 걸레받이 질문에는 목재 걸레받이를 선택하는 경우에만 조건부 참고로 적용합니다.",
                )
                source_exclusions = (
                    *source_exclusions,
                    "MDF·PVC·BMC·인조대리석 등 재료 간 비교·우열·제품 추천 근거로 쓰지 않습니다.",
                    "내수성·내구성·청소성·유지관리·가격·수명·제품별 허용 함수율 수치를 단정하지 않습니다.",
                    "비구조 마감재인 걸레받이에 구조용 등급을 요구하지 않습니다.",
                )
            try:
                profile = generic_profile_from_verified_metadata(
                    source_identity=source_identity,
                    jurisdiction=rule.jurisdiction,
                    title=item.doc.title,
                    url=metadata["url"],
                    edition_date=metadata["edition"],
                    authority_values=(evidence.authority,),
                    source_class=rule.source_class,
                    legal_effect=rule.legal_effect,
                    upstream_policy_eligible=(evidence.id in r24_ids),
                    allowed_source_types=(evidence.source_type,),
                    conditional_only=True,
                    applicability_markers=(policy.scope,),
                    exclusion_markers=("출처 범위 밖 수치·현장 확정 금지",),
                    conditions=source_conditions,
                    exclusions=source_exclusions,
                )
            except (TypeError, ValueError):
                reject(
                    evidence.id,
                    "raw_source_profile_construction_failed",
                    source_identity=source_identity,
                    metadata=metadata,
                    policy=policy,
                )
                continue
            # 동일 원문의 검토 카드 프로필과 원문 추출 프로필을 분리한다.
            profile = replace(profile, key=profile.key + ":RAW", provenance_form="raw")
            profiles[profile.key] = profile
            audit_source(
                evidence.id,
                source_identity,
                metadata,
                policy,
                "profile_resolved",
                "exact_r24_source_policy_and_publisher_host",
            )
            verified_matches.append(match)
            continue

        # 2. Reviewed answer-card claim: all linked BM25 rows must be exact,
        #    reviewed by source_policy, and consistent with the card metadata.
        citations = tuple(record.citations or ())
        if citations:
            if (
                evidence.source_type != "reviewed_claim"
                or record.body != evidence.reviewed_claim
                or evidence.id != f"claim:{evidence.stable_rid}@{evidence.source_sha}"
            ):
                rejected(evidence.id, "reviewed_card_claim_body_or_type_mismatch")
                continue
            try:
                citation_refs = tuple(index.source_id(item) for item in citations)
            except Exception:  # noqa: BLE001 - 인용 식별자 오류는 해당 후보만 거부한다.
                rejected(evidence.id, "citation_source_identity_unreadable")
                continue
            if len(citation_refs) != len(set(citation_refs)):
                rejected(evidence.id, "duplicate_record_citation_identity")
                continue
            expected_refs = citation_refs
            if tuple(evidence.related_refs) != expected_refs:
                rejected(evidence.id, "related_refs_do_not_exactly_match_record_citations")
                continue

            prep_local = {}
            prep_owners = _preparation_card_owners(plan, match)
            if prep_owners and any(ref not in _reviewed_source_metadata() for ref in expected_refs):
                try:
                    if canonical_prep_index is None:
                        canonical_prep_index = index.build_index()
                    prep_local = (
                        _locked_preparation_citations(
                            kb,
                            canonical_prep_index,
                            record,
                            match,
                            prep_owners,
                        )
                        or {}
                    )
                except (OSError, ValueError, TypeError, AttributeError, KeyError):
                    prep_local = {}
            books = {}
            book_compare_owners = tuple(
                (sid, quote)
                for sid, quote in _book_comparison_owners(plan)
                if sid in match.subquestion_ids
            )
            if any(
                item.doc.kind == "book" and index.source_id(item) not in prep_local
                for item in citations
            ):
                books = (
                    _locked_book_claim(evidence, record=record, kb=kb)
                    if _basic_book_plan(plan) or book_compare_owners
                    else None
                )
                if not books:
                    rejected(evidence.id, "internal_book_card_or_basic_term_scope_unverified")
                    continue

            citation_dates: set[date] = set()
            citation_titles: set[str] = set()
            citation_authorities: set[str] = set()
            record_profiles: list[SourceProfile] = []
            record_audit: list[SourceResolverAudit] = []
            record_error = ""
            for item in citations:
                try:
                    source_identity = index.source_id(item)
                    policy = source_policy.entry(item)
                    if source_identity in prep_local:
                        # This is the provenance of the already reviewed card,
                        # not a standalone external publication/source approval.
                        # The exact stored date remains in evidence.edition; no
                        # externally verified edition or URL is invented.
                        if item.doc.date:
                            citation_dates.add(date.fromisoformat(item.doc.date))
                        book = prep_local[source_identity]
                        profile = SourceProfile(
                            key=f"VERIFIED:{source_identity}:PREP:{evidence.id}",
                            identity_tokens=(source_identity,),
                            jurisdiction=KR,
                            title=item.doc.title,
                            url="",
                            edition_date=None,
                            source_class=_PREP_CLASS,
                            legal_effect="reviewed_card_checklist_not_source_authority",
                            allowed_source_types=frozenset({"reviewed_claim"}),
                            allowed_authorities=frozenset({"reviewed_card:" + item.doc.kind}),
                            applicability_markers=(policy.scope,),
                            exclusion_markers=_REVIEWED_CARD_EXCLUSION_MARKERS,
                            conditions=(
                                "검토 카드의 일반 준비 점검·협의 사항 및 명시된 사례 범위에 한정한다.",
                                (
                                    f"저장소 원자료: {item.doc.title} · {item.chunk.sec} "
                                    "(외부 발행정보·URL 독립 확인 없음)."
                                ),
                            ),
                            exclusions=(
                                "원자료 직접 인용·별도 권위 부여·현장 안전 승인·수치·법적 판단 금지.",
                                "전문가 확인 항목을 실제 시공 처방으로 확대하지 않는다.",
                            ),
                            conditional_only=True,
                            runtime_eligible=True,
                            runtime_status="upstream_reviewed_card_policy_approved_preparation_only",
                            provenance_form="reviewed_card",
                            bound_claim_id=evidence.id,
                            prep_question_sha256=hashlib.sha256(
                                plan.requested_scope.strip().encode()
                            ).hexdigest(),
                            prep_owner_quotes=prep_owners,
                            book_page=book.get("page", ""),
                            book_file_sha256=book.get("source_sha256", ""),
                            book_section=book.get("section", ""),
                        )
                        citation_titles.add(item.doc.title)
                        citation_authorities.add("reviewed_card:" + item.doc.kind)
                        record_profiles.append(profile)
                        record_audit.append(
                            SourceResolverAudit(
                                evidence_id=evidence.id,
                                source_identity=source_identity,
                                publisher=item.doc.pub,
                                hostname="",
                                edition_date="",
                                retrieval=policy.retrieval,
                                raw_extract=policy.raw_extract,
                                result="profile_resolved",
                                reason="exact_locked_reviewed_preparation_card_provenance_only",
                            )
                        )
                        continue
                    if source_identity in books:
                        row = books[source_identity]
                        # The locked local citation has no publication date or
                        # URL. Do not substitute the date/URL of a co-citation.
                        profile = SourceProfile(
                            key=f"VERIFIED:{source_identity}:BOOK:{evidence.id}",
                            identity_tokens=(source_identity,),
                            jurisdiction=KR,
                            title=row["source"],
                            url="",
                            edition_date=None,
                            source_class=_BOOK_CLASS,
                            legal_effect="reviewed_general_term_not_legal_mandate",
                            allowed_source_types=frozenset({"reviewed_claim"}),
                            allowed_authorities=frozenset({"reviewed_card:book"}),
                            applicability_markers=(policy.scope,),
                            exclusion_markers=_REVIEWED_CARD_EXCLUSION_MARKERS,
                            conditions=(
                                f"{row['source']} · {row['section']} · {row['page']}쪽 (발행일·URL 미상).",
                                (
                                    "검토된 카드의 일반 용어 및 역할 설명의 사실 비교에만 한정한다."
                                    if book_compare_owners
                                    else "검토된 카드의 일반 용어 설명에만 한정한다."
                                ),
                            ),
                            exclusions=(
                                "책 원문 직접 인용, 현장·수치·안전·법적 판단으로 확대하지 않는다.",
                            ),
                            conditional_only=True,
                            runtime_eligible=True,
                            runtime_status="upstream_reviewed_card_policy_approved",
                            provenance_form="reviewed_card",
                            bound_claim_id=evidence.id,
                            book_page=row["page"],
                            book_file_sha256=row["source_sha256"],
                            book_section=row["section"],
                            book_comparison_question_sha256=(
                                hashlib.sha256(plan.requested_scope.strip().encode()).hexdigest()
                                if book_compare_owners
                                else ""
                            ),
                            book_comparison_owner_quotes=book_compare_owners,
                            book_comparison_facets=tuple(
                                (a.id, a.subquestion_id, a.request_quote)
                                for a in plan.atoms
                                if a.kind == "facet"
                                and any(
                                    sid == a.subquestion_id
                                    and _book_comparison_facet(
                                        plan.requested_scope, quote, a.request_quote
                                    )
                                    for sid, quote in book_compare_owners
                                )
                            ),
                        )
                        citation_titles.add(str(item.doc.title))
                        citation_authorities.add("reviewed_card:book")
                        record_profiles.append(profile)
                        record_audit.append(
                            SourceResolverAudit(
                                evidence_id=evidence.id,
                                source_identity=source_identity,
                                publisher=row["source_org"],
                                hostname="",
                                edition_date="",
                                retrieval=policy.retrieval,
                                raw_extract=policy.raw_extract,
                                result="profile_resolved",
                                reason="exact_locked_internal_book_reviewed_card",
                            )
                        )
                        continue
                    metadata, metadata_error = source_metadata(item, source_identity, policy)
                except Exception:  # noqa: BLE001 - 인용 메타데이터 오류는 해당 후보만 거부한다.
                    record_error = "citation_metadata_unreadable"
                    reject(evidence.id, record_error)
                    break
                reason = metadata_error
                if not reason and policy is None:
                    reason = "source_policy_exact_row_or_body_sha_missing"
                elif not reason and policy.retrieval == "exclude":
                    reason = "source_policy_retrieval_exclude"
                elif not reason and policy.retrieval not in {"conditional", "background_only"}:
                    reason = "source_policy_retrieval_enum_invalid"
                elif not reason and policy.raw_extract not in {"conditional", "reviewed_card_only"}:
                    reason = "source_policy_raw_extract_not_reviewed_card_eligible"
                elif (
                    not reason
                    and policy.raw_extract == "conditional"
                    and policy.retrieval != "conditional"
                ):
                    reason = "conditional_raw_extract_requires_conditional_retrieval"
                if reason:
                    reject(
                        evidence.id,
                        reason,
                        source_identity=source_identity,
                        metadata=metadata,
                        policy=policy,
                    )
                    record_error = reason
                    break

                citation_dates.add(metadata["edition"])
                citation_titles.add(str(item.doc.title))
                citation_authorities.add("reviewed_card:" + str(item.doc.kind))
                rule = REVIEWED_PUBLISHER_HOSTS[(metadata["publisher"], metadata["hostname"])]
                try:
                    profile = generic_profile_from_verified_metadata(
                        source_identity=source_identity,
                        jurisdiction=rule.jurisdiction,
                        title=item.doc.title,
                        url=metadata["url"],
                        edition_date=metadata["edition"],
                        authority_values=("reviewed_card:" + str(item.doc.kind),),
                        source_class=rule.source_class,
                        legal_effect=rule.legal_effect,
                        upstream_policy_eligible=(evidence.id in r24_ids),
                        allowed_source_types=("reviewed_claim",),
                        conditional_only=True,
                        applicability_markers=(policy.scope,),
                        exclusion_markers=_REVIEWED_CARD_EXCLUSION_MARKERS,
                        conditions=rule.conditions,
                        exclusions=rule.exclusions,
                    )
                except (TypeError, ValueError):
                    record_error = "verified_profile_construction_failed"
                    reject(
                        evidence.id,
                        record_error,
                        source_identity=source_identity,
                        metadata=metadata,
                        policy=policy,
                    )
                    break
                if not policy.scope or policy.scope not in evidence.applicability:
                    record_error = "source_scope_not_present_in_evidence_applicability"
                elif item.doc.title not in evidence.title:
                    record_error = "citation_title_not_present_in_reviewed_claim"
                elif not _contains_all(
                    " ".join(evidence.exclusions), _REVIEWED_CARD_EXCLUSION_MARKERS
                ):
                    record_error = "reviewed_claim_exclusion_markers_missing"
                elif evidence.review_status not in _ALLOWED_REVIEW_STATES:
                    record_error = "reviewed_claim_status_not_approved"
                if record_error:
                    reject(
                        evidence.id,
                        record_error,
                        source_identity=source_identity,
                        metadata=metadata,
                        policy=policy,
                    )
                    break
                record_profiles.append(replace(profile, provenance_form="reviewed_card"))
                record_audit.append(
                    SourceResolverAudit(
                        evidence_id=evidence.id,
                        source_identity=source_identity,
                        publisher=metadata["publisher"],
                        hostname=metadata["hostname"],
                        edition_date=metadata["edition_date"],
                        retrieval=policy.retrieval,
                        raw_extract=policy.raw_extract,
                        result="profile_resolved",
                        reason="exact_r24_source_policy_and_card_related_ref",
                    )
                )
            if record_error:
                continue
            actual_authorities = (
                {
                    "reviewed_card:" + value.strip()
                    for value in evidence.authority.split(":", 1)[1].split(",")
                    if value.strip()
                }
                if evidence.authority.startswith("reviewed_card:")
                else set()
            )
            if (
                _edition_dates(evidence.edition) != frozenset(citation_dates)
                or not citation_titles.issubset(set(evidence.title.split(" / ")))
                or citation_authorities != actual_authorities
            ):
                reject(evidence.id, "reviewed_card_edition_title_or_authority_mismatch")
                continue
            for profile in record_profiles:
                profiles[profile.key] = profile
            audit.extend(record_audit)
            verified_matches.append(match)
            continue

        # 3. R18/R22 official overlays have no BM25 citations; their immutable
        #    index.get() verifies the overlay record and every provenance ref.
        locked_prefix = ("r18:official-claim:", "r22:official-claim:")
        if (
            immutable_overlay_index
            and evidence.source_type == "reviewed_claim"
            and evidence.stable_rid.startswith(locked_prefix)
            and evidence.related_refs
            and all(
                ref.startswith(("r18:source:", "r22:source:")) and kb.get(ref) is not None
                for ref in evidence.related_refs
            )
            and any(evidence.stable_rid in profile.identity_tokens for profile in SOURCE_PROFILES)
        ):
            audit.append(
                SourceResolverAudit(
                    evidence_id=evidence.id,
                    source_identity=evidence.stable_rid,
                    publisher="",
                    hostname="",
                    edition_date="",
                    retrieval="locked_overlay",
                    raw_extract="provenance_only",
                    result="locked_overlay_verified",
                    reason="immutable_r18_r22_index_get_and_related_refs",
                )
            )
            verified_matches.append(match)
            continue

        rejected(evidence.id, "record_has_no_supported_exact_provenance_form")

    return _issue_resolution(
        verified_matches,
        tuple(profiles.values()),
        tuple(audit),
        tuple(r24_issues),
    )


def _identity_text(evidence: EvidenceItem) -> str:
    return f"{evidence.id}\n{evidence.stable_rid}\n{evidence.doc_id}"


def _profiles_for(
    evidence: EvidenceItem, profiles: Sequence[SourceProfile]
) -> tuple[tuple[SourceProfile, ...], tuple[str, ...]]:
    """Resolve primary identity first; linked-source claims use related_refs."""
    primary = {evidence.id, evidence.doc_id, evidence.stable_rid}
    found = tuple(
        profile
        for profile in profiles
        if profile.provenance_form != "reviewed_card"
        and any(token in primary for token in profile.identity_tokens)
    )
    if found:
        return found, ()
    linked_refs = tuple(ref for ref in evidence.related_refs if ref.startswith("source:"))
    found = tuple(
        profile
        for profile in profiles
        if profile.provenance_form != "raw"
        and (not profile.bound_claim_id or profile.bound_claim_id == evidence.id)
        and any(token == ref for token in profile.identity_tokens for ref in linked_refs)
    )
    unknown = tuple(
        ref
        for ref in linked_refs
        if not any(token == ref for profile in found for token in profile.identity_tokens)
    )
    return found, unknown


def _edition_dates(value: str) -> frozenset[date]:
    matches = list(_EDITION_DATE.finditer(value or ""))
    if not matches:
        return frozenset()
    dates: set[date] = set()
    try:
        for match in matches:
            dates.add(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
    except ValueError:
        return frozenset()
    return frozenset(dates)


def _contains_all(haystack: str, markers: Iterable[str]) -> bool:
    normalized = (haystack or "").casefold()
    return all(marker.casefold() in normalized for marker in markers)


def _decision(
    facet: FacetRequest,
    match: EvidenceMatch | None,
    *,
    question: str,
    jurisdiction: str,
    as_of: date,
    profiles: Sequence[SourceProfile],
) -> SourceDecision:
    evidence_id = match.evidence.id if match is not None else ""
    evidence = match.evidence if match is not None else None
    support_before = match.support if match is not None else "unknown"
    tags = infer_context_tags(question, facet.text)
    reasons: list[str] = []
    resolved, unknown_linked = (
        _profiles_for(evidence, profiles) if evidence is not None else ((), ())
    )
    if evidence is None:
        reasons.append("candidate_not_observed")
    elif not resolved:
        reasons.append("source_profile_unregistered")
    if unknown_linked:
        reasons.append("linked_source_profile_unregistered")
    if evidence is not None and support_before == "background":
        reasons.append("background_support_not_draft_eligible")

    if evidence is not None and resolved:
        for profile in resolved:
            if not profile.runtime_eligible:
                reasons.append("source_not_runtime_approved")
            if profile.jurisdiction != jurisdiction:
                reasons.append("jurisdiction_mismatch")
            is_book = profile.source_class == _BOOK_CLASS
            is_prep = profile.source_class == _PREP_CLASS
            if is_book:
                if profile.bound_claim_id != evidence.id or not (
                    (
                        not profile.book_comparison_owner_quotes
                        and basic_book_term_question(question)
                        and basic_book_term_question(facet.text)
                    )
                    or (
                        profile.book_comparison_owner_quotes
                        and hashlib.sha256(question.strip().encode()).hexdigest()
                        == profile.book_comparison_question_sha256
                        and (facet.facet_id, facet.subquestion_id, facet.text)
                        in profile.book_comparison_facets
                        and any(
                            sid == facet.subquestion_id
                            and _book_comparison_facet(question, quote, facet.text)
                            for sid, quote in profile.book_comparison_owner_quotes
                        )
                    )
                ):
                    reasons.append("internal_book_basic_term_scope_required")
            elif is_prep:
                if (
                    profile.bound_claim_id != evidence.id
                    or hashlib.sha256(question.strip().encode()).hexdigest()
                    != profile.prep_question_sha256
                    or not _general_preparation_question(question)
                    or not any(
                        sid == facet.subquestion_id
                        and facet.text
                        and facet.text in quote
                        and quote in question
                        for sid, quote in profile.prep_owner_quotes
                    )
                ):
                    reasons.append("local_reviewed_preparation_owner_scope_required")
            elif profile.edition_date > as_of:
                reasons.append("future_edition")
            if profile.superseded_on is not None and as_of >= profile.superseded_on:
                reasons.append("edition_superseded")
            dates = _edition_dates(evidence.edition)
            if not dates and not (is_book or is_prep):
                reasons.append("edition_unverified")
            elif not (is_book or is_prep) and profile.edition_date not in dates:
                reasons.append("edition_mismatch")
            if any(d > as_of for d in dates):
                reasons.append("future_edition")
            if evidence.source_type not in profile.allowed_source_types:
                reasons.append("source_type_not_allowed")
            if profile.allowed_authorities:
                actual_authorities = {evidence.authority}
                if evidence.authority.startswith("reviewed_card:"):
                    actual_authorities.update(
                        "reviewed_card:" + value.strip()
                        for value in evidence.authority.split(":", 1)[1].split(",")
                        if value.strip()
                    )
                if not actual_authorities & profile.allowed_authorities:
                    reasons.append("authority_mismatch")
            if evidence.review_status not in _ALLOWED_REVIEW_STATES:
                reasons.append("source_review_not_verified")
            if not evidence.applicability.strip():
                reasons.append("applicability_metadata_missing")
            if not evidence.exclusions:
                reasons.append("exclusion_metadata_missing")
            if not profile.required_context_all <= tags:
                reasons.append("applicability_context_missing")
            if profile.required_context_any and not (profile.required_context_any & tags):
                reasons.append("applicability_context_missing")
            if profile.forbidden_context_any & tags:
                reasons.append("applicability_context_excluded")
            metadata = (
                f"{evidence.title} {evidence.edition} {evidence.section} "
                f"{evidence.reviewed_claim} {evidence.applicability} {evidence.parent_context}"
            )
            if profile.title and profile.title not in metadata:
                reasons.append("source_title_mismatch")
            if not _contains_all(evidence.applicability, profile.applicability_markers):
                reasons.append("applicability_metadata_missing")
            exclusion_text = " ".join(evidence.exclusions)
            if not _contains_all(exclusion_text, profile.exclusion_markers):
                reasons.append("exclusion_metadata_missing")

    reasons = list(dict.fromkeys(reasons))
    eligible = evidence is not None and bool(resolved) and not reasons
    effective_support = support_before
    if eligible and any(profile.conditional_only for profile in resolved):
        effective_support = "conditional"
    if eligible and effective_support == "background":
        eligible = False
        reasons.append("background_support_not_draft_eligible")
    return SourceDecision(
        facet_id=facet.facet_id,
        evidence_id=evidence_id,
        eligible=eligible,
        profile_keys=tuple(profile.key for profile in resolved),
        jurisdiction=",".join(dict.fromkeys(profile.jurisdiction for profile in resolved)),
        edition=(
            " / ".join(
                value
                for value in (
                    evidence.edition if evidence is not None else "",
                    "내부 도서 발행일 미상"
                    if any(p.source_class == _BOOK_CLASS for p in resolved)
                    else "",
                    "원자료 외부 발행정보 미확인(저장소 날짜는 참고 기록)"
                    if any(p.source_class == _PREP_CLASS for p in resolved)
                    else "",
                )
                if value
            )
        ),
        source_class=",".join(dict.fromkeys(profile.source_class for profile in resolved)),
        legal_effect="; ".join(dict.fromkeys(profile.legal_effect for profile in resolved)),
        runtime_status="; ".join(dict.fromkeys(profile.runtime_status for profile in resolved)),
        support_before=support_before,
        support_after=effective_support if eligible else "none",
        reason_codes=tuple(reasons),
        conditions=tuple(
            dict.fromkeys(condition for profile in resolved for condition in profile.conditions)
        ),
        exclusions=tuple(
            dict.fromkeys(exclusion for profile in resolved for exclusion in profile.exclusions)
        ),
        source_urls=tuple(dict.fromkeys(profile.url for profile in resolved if profile.url)),
    )


def filter_before_draft(
    question: str,
    candidates: Sequence[EvidenceMatch],
    facets: Sequence[FacetRequest],
    *,
    jurisdiction: str,
    as_of: date,
    profiles: Sequence[SourceProfile] = SOURCE_PROFILES,
) -> SourceFilterResult:
    """Apply source policy to observed candidates before any draft model call.

    FacetRequest.candidate_evidence_ids is a server-owned pre-draft map.
    The returned eligible_by_facet is authoritative: a flattened match must
    not be reassigned to a facet absent from that map.
    """
    if not question.strip():
        raise ValueError("question must not be empty")
    if not jurisdiction.strip():
        raise ValueError("jurisdiction must not be empty")
    if type(as_of) is not date:
        raise TypeError("as_of must be a date")
    facet_ids = [facet.facet_id for facet in facets]
    if len(facet_ids) != len(set(facet_ids)):
        raise ValueError("duplicate facet_id")
    if any(facet.context_tags for facet in facets):
        raise ValueError(
            "FacetRequest.context_tags must be empty; R27 derives tags from current question and facet text"
        )
    candidate_by_id: dict[str, EvidenceMatch] = {}
    for match in candidates:
        old = candidate_by_id.get(match.evidence.id)
        if old is not None and old.evidence != match.evidence:
            raise ValueError("conflicting evidence identity")
        candidate_by_id.setdefault(match.evidence.id, match)

    decisions: list[SourceDecision] = []
    eligible_by_facet: dict[str, tuple[str, ...]] = {}
    policy_notes: dict[str, tuple[str, ...]] = {}
    eligible_owners: dict[str, list[str]] = defaultdict(list)
    eligible_support: dict[str, list[str]] = defaultdict(list)

    for facet in facets:
        if len(facet.candidate_evidence_ids) != len(set(facet.candidate_evidence_ids)):
            raise ValueError(f"duplicate candidate evidence id for facet {facet.facet_id}")
        allowed: list[str] = []
        notes: list[str] = []
        for evidence_id in facet.candidate_evidence_ids:
            match = candidate_by_id.get(evidence_id)
            decision = _decision(
                facet,
                match,
                question=question,
                jurisdiction=jurisdiction,
                as_of=as_of,
                profiles=profiles,
            )
            if match is not None and facet.subquestion_id not in match.subquestion_ids:
                decision = replace(
                    decision,
                    eligible=False,
                    support_after="none",
                    reason_codes=tuple(
                        dict.fromkeys((*decision.reason_codes, "facet_owner_mismatch"))
                    ),
                )
            decisions.append(decision)
            if decision.eligible and match is not None:
                allowed.append(evidence_id)
                eligible_owners[evidence_id].append(facet.subquestion_id)
                eligible_support[evidence_id].append(decision.support_after)
                notes.extend(decision.conditions)
                notes.extend(decision.exclusions)
        eligible_by_facet[facet.facet_id] = tuple(allowed)
        policy_notes[facet.facet_id] = tuple(dict.fromkeys(notes))

    filtered: list[EvidenceMatch] = []
    for evidence_id, match in candidate_by_id.items():
        owners = list(dict.fromkeys(eligible_owners.get(evidence_id, ())))
        if not owners:
            continue
        supports = eligible_support[evidence_id]
        support = "conditional" if "conditional" in supports else match.support
        filtered.append(
            match.model_copy(
                update={
                    "subquestion_ids": owners,
                    "support": support,
                },
                deep=True,
            )
        )
    return SourceFilterResult(
        matches=tuple(filtered),
        facets=tuple(facets),
        eligible_by_facet=eligible_by_facet,
        decisions=tuple(decisions),
        policy_notes_by_facet=policy_notes,
    )


def filter_r24_resolution_before_draft(
    question: str,
    resolution: R24SourceResolution,
    facets: Sequence[FacetRequest],
    *,
    jurisdiction: str,
    as_of: date,
) -> SourceFilterResult:
    """Only admit the exact matches and profiles carried by an R24 resolver proof."""
    if not is_verified_r24_resolution(resolution):
        raise TypeError(
            "R27 source filtering requires an issued, unchanged R24SourceResolution proof"
        )
    unissued = filter_before_draft(
        question,
        resolution.matches,
        facets,
        jurisdiction=jurisdiction,
        as_of=as_of,
        profiles=resolution.profiles,
    )
    return _issue_source_filter_result(
        unissued.matches,
        unissued.facets,
        unissued.eligible_by_facet,
        unissued.decisions,
        unissued.policy_notes_by_facet,
        resolution=resolution,
    )


def facet_evidence_metrics(
    result: SourceFilterResult,
    first_retrieval: Sequence[EvidenceMatch],
    *,
    selected_evidence_ids_by_facet: Mapping[str, Iterable[str]],
    final_use_evidence_ids_by_facet: Mapping[str, Iterable[str]],
) -> dict[str, FacetEvidenceMetrics]:
    """Separate retrieval hit@5, eligible direct support, selection and final use."""
    if not is_verified_source_filter_result(result):
        raise TypeError("R27 facet metrics require an issued, unchanged SourceFilterResult proof")
    first_five: list[str] = []
    first_owners: dict[str, set[str]] = defaultdict(set)
    for match in first_retrieval:
        evidence_id = match.evidence.id
        first_owners[evidence_id].update(match.subquestion_ids)
        if evidence_id not in first_five:
            first_five.append(evidence_id)
        if len(first_five) == 5:
            break
    decision_by_pair = {
        (decision.facet_id, decision.evidence_id): decision for decision in result.decisions
    }
    metrics: dict[str, FacetEvidenceMetrics] = {}
    for facet in result.facets:
        observed = set(facet.candidate_evidence_ids)
        owner_top5 = tuple(eid for eid in first_five if facet.subquestion_id in first_owners[eid])
        hit5 = observed & set(owner_top5)
        eligible = set(result.eligible_by_facet.get(facet.facet_id, ()))
        selected_set = set(selected_evidence_ids_by_facet.get(facet.facet_id, ()))
        final_use_set = set(final_use_evidence_ids_by_facet.get(facet.facet_id, ()))
        direct = {
            evidence_id
            for evidence_id in eligible
            if decision_by_pair.get((facet.facet_id, evidence_id)) is not None
            and decision_by_pair[(facet.facet_id, evidence_id)].support_after == "direct"
        }
        selected = observed & selected_set
        eligible_selected = eligible & selected_set
        final_use = observed & final_use_set
        metrics[facet.facet_id] = FacetEvidenceMetrics(
            facet_id=facet.facet_id,
            retrieval_owner_top5_ids=owner_top5,
            hit_at_5_ids=tuple(sorted(hit5)),
            eligible_hit_at_5_ids=tuple(sorted(hit5 & eligible)),
            direct_support_ids=tuple(sorted(direct)),
            selected_ids=tuple(sorted(selected)),
            eligible_selected_ids=tuple(sorted(eligible_selected)),
            final_use_ids=tuple(sorted(final_use)),
            eligible_but_unused_ids=tuple(sorted(eligible - final_use)),
            unselected_eligible_ids=tuple(sorted(eligible - selected_set)),
            selected_but_unused_ids=tuple(sorted(eligible_selected - final_use)),
            final_use_ineligible_ids=tuple(sorted(final_use_set - eligible)),
        )
    return metrics
