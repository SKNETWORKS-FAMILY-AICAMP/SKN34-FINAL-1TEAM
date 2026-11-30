"""R15 원문 요구의 결정적 분리 및 활성 범위 위험 보강."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, model_serializer

from ..topics import CONTEXT_TOPICS, TOPICS
from . import requirements as req
from .evidence import requirement_scope
from .schemas import ConsultInput, StrictModel
from .state import family

# 열거와 비교의 명시 구문만 보강한다. 제품별 정답을 코드에 등록하지 않는다.
_LIST_LINK = re.compile(
    r"(?<!\d),|,(?!\d)|[·ㆍ]|"
    # "이랑" is an unambiguous attached conjunction. Bare "랑" is only
    # split with the normal following whitespace so lexical words such as
    # "가랑비" are not cut into unrelated request atoms.
    r"(?<=[가-힣A-Za-z0-9])이랑\s*(?=[가-힣A-Za-z0-9])"
    r"|(?<=[가-힣A-Za-z0-9])랑\s+"
    r"|(?<=[가-힣A-Za-z0-9])(?:및|그리고|또는|혹은)\s*(?=[가-힣A-Za-z0-9])"
    r"|(?<=[가-힣A-Za-z0-9])(?:과|와|하고|이나)\s+"
    r"|\s+(?:및|그리고|또한|또는|혹은|하고)\s+"
)
_QUESTION = re.compile(
    r"[?？]|알려\s*(?:주세요|줘)|설명해\s*(?:주세요|줘)|"
    r"비교해\s*(?:주세요|줘)|확인해\s*(?:주세요|줘)|"
    r"어떤|어떻게|무엇|뭐|뭘|(?:알고|확인하고)\s*싶|궁금"
)
_COMPARISON = re.compile(r"비교|차이|대조|장단점|어느\s*쪽")
# 원문 내 긍정 요구의 분해에만 사용한다. 위험 키워드가 과거 이력에
# 존재하더라도 그것만으로 현재 위험을 부활시키지 않는다.
_CEILING = re.compile(r"천[장정]|반자|단\s*내림|등\s*박스|조명\s*박스|우물\s*천장")
_CEILING_EQUIPMENT = re.compile(
    r"배관|덕트|환기\s*설비|시스템\s*에어컨|냉난방|간접\s*조명|간접\s*등|"
    r"매입\s*등|다운\s*라이트|스프링클러|감지기|소방"
)
_CHANGE = re.compile(
    r"시공|공사|설치|만들|달[아고]|단\s*내림|박스|도면|배치|이동|변경|"
    r"닫기|막[아고]|내리|넣|매립|보강|열[어고]|확인|준비|살펴|정해|정하"
)
_POCKET = re.compile(
    r"포켓\s*(?:도어|문)|벽\s*(?:안|속|내부|체\s*속).{0,18}(?:문짝|미닫이|슬라이딩)"
)
_WALL_WORK = re.compile(
    r"벽(?:체|면|을|에|의|속|안)?|가벽|칸막이|개구부|공간|프레임|"
    r"시공|설치|넣|철거|보강|구조|두께"
)
_MAX_FACETS = 12


class RequirementAtom(StrictModel):
    id: str
    subquestion_id: str
    kind: Literal["request", "facet"]
    request_quote: str
    # 관계는 요청 원문을 바꾸지 않고 원자 사이의 검토 연결만 표현한다.
    role: Literal[
        "request",
        "facet",
        "comparison_alternative",
        "design_target",
        "design_deliverable",
        "clearance_check",
        "assembly_subject",
        "performance",
        "applicability",
        "document",
        "load_subject",
        "load_requirement",
        "support_component",
        "fixing_position",
        "sequence_check",
        "first_inspection",
    ] = "facet"
    relation: Literal[
        "root",
        "part_of",
        "compares",
        "alternative_of",
        "describes",
        "requires",
        "applies_to",
        "documents",
        "precedes",
        "supports",
        "locates",
        "first_check",
    ] = "part_of"
    related_atom_ids: list[str] = Field(default_factory=list)
    # 이전 발화는 현재 요구 인용에 합치지 않고, 출처와 불확실성을 따로 보존한다.
    context_quote: str = ""
    context_history_index: int | None = Field(default=None, ge=0)
    context_source: Literal["none", "prior_user_history"] = "none"
    context_status: Literal["none", "unconfirmed_user_observation"] = "none"

    @model_serializer(mode="wrap")
    def _serialize_atom(self, handler):
        """Preserve exact legacy receipt identity; never omit an explicit R27 field."""
        data = handler(self)
        extensions = {
            "role",
            "relation",
            "related_atom_ids",
            "context_quote",
            "context_history_index",
            "context_source",
            "context_status",
        }
        if (
            not (self.model_fields_set & extensions)
            and self.role == "facet"
            and self.relation == "part_of"
            and not self.related_atom_ids
            and not self.context_quote
            and self.context_history_index is None
            and self.context_source == self.context_status == "none"
        ):
            for name in extensions:
                data.pop(name, None)
        return data


class R15Plan(req.RequirementPlan):
    validation_revision: Literal["R15"] = "R15"
    atoms: list[RequirementAtom] = Field(default_factory=list)


def _facet_terms(text: str) -> set[str]:
    return req._request_terms(text)


def _comparison_labels(quote: str) -> list[str]:
    """앞 문장에 소개한 대상과 뒤 문장의 비교 대상도 실제 표기로 보존."""
    if (
        not _COMPARISON.search(quote)
        or req._RESTRICTION.search(quote)
        or req._UNCERTAIN_CONDITION.search(quote)
    ):
        return []
    groups: dict[str, list[tuple[int, int, str]]] = {}
    for topic in TOPICS:
        if topic.name in CONTEXT_TOPICS:
            continue
        for match in topic.pattern.finditer(quote):
            label = match.group().strip()
            # 대상과 여러 동작이 함께 잡힌 넓은 감지 표현은
            # 비교 대상 자체를 나타내는 짧은 표기로 사용하지 않는다.
            if 2 <= len(label) <= 30 and not re.search(r"[.!?？。;\n]", label):
                groups.setdefault(family(topic.name), []).append(
                    (match.start(), match.end(), label)
                )
    out = []
    for spans in groups.values():
        kept = []
        for start, end, label in sorted(spans, key=lambda s: (-(s[1] - s[0]), s[0])):
            if not any(start < b and end > a for a, b, _ in kept):
                kept.append((start, end, label))
        labels = list(dict.fromkeys(label for _, _, label in sorted(kept)))
        if len(labels) >= 2:
            out.extend(label for label in labels if label not in out)
    return out


def _literal_facets(quote: str) -> list[str]:
    """질문 문장의 명시 목록을 원문 부분 문자열로만 추출한다."""
    pieces = []
    for a, b in req._clause_spans(quote):
        clause = quote[a:b].strip()
        if not clause or not _QUESTION.search(clause):
            continue
        # 제외·가정·선택 범위가 섞인 문장을 긍정 목록으로 바꾸지 않는다.
        # 해당 전체 원문은 별도 request atom에서 그대로 검토한다.
        if req._RESTRICTION.search(clause) or req._UNCERTAIN_CONDITION.search(clause):
            continue
        spans = _LIST_LINK.split(clause)
        if len(spans) < 2:
            # "장단점" 자체는 의미상 두 부분이지만 원문에 없는 항목을
            # 합성 anchor로 만들지 않는다. 비교 전체의 검토를 요구한다.
            continue
        candidates = [s.strip(" \t\r\n.!?？。;") for s in spans]
        meaningful = [s for s in candidates if s and _facet_terms(s)]
        if len(meaningful) < 2:
            continue
        for part in meaningful:
            if part in quote and part not in pieces:
                pieces.append(part)
    for label in _comparison_labels(quote):
        if not any(label in part for part in pieces):
            pieces.append(label)
    # 제한보다 많은 항목은 전체 request atom으로 남는다. 잘린 목록을
    # 모두 충족한 것으로 해석하지 않도록 전체 검토도 반드시 수행한다.
    return pieces[:_MAX_FACETS]


def _owner(facet: str, subs: list[req.RequirementSubquestion]) -> str:
    terms = _facet_terms(facet)
    # 동일 원문을 여러 분석 요구가 공유하면 실제로 해당 항목을 다룬
    # 요구에 한 번만 배정한다. 불명확할 때도 항목을 버리지 않는다.
    return max(
        subs,
        key=lambda s: (
            sum(t in s.text.casefold() for t in terms),
            int(facet in s.text),
            int(s.text == s.request_quote),
            -len(s.text),
        ),
    ).id


def _active_quote(original: ConsultInput, sub, plan) -> str | None:
    quote = sub.request_quote
    if not quote or original.question.count(quote) != 1:
        return None
    scope = requirement_scope(sub, plan)
    return scope.sub.text if scope is not None else None


def build_r15_plan(original: ConsultInput, plan: req.RequirementPlan) -> R15Plan:
    """검증된 R14 계획의 ID, 조건, 사실, 검색 의도를 그대로 유지한다."""
    data = plan.model_dump(exclude={"validation_revision", "atoms"})
    atoms: list[RequirementAtom] = []
    by_anchor: dict[str, list[req.RequirementSubquestion]] = {}
    active_quotes = {}
    flags = list(plan.risk_flags)
    for sub in plan.subquestions:
        active = _active_quote(original, sub, plan)
        if active is None:
            # 유효하지 않은 anchor는 새로운 긍정 범위나 위험 근거가 될 수 없다.
            continue
        active_quotes[sub.id] = active
        atoms.append(
            RequirementAtom(
                id=f"{sub.id}.a1",
                subquestion_id=sub.id,
                kind="request",
                request_quote=sub.request_quote,
            )
        )
        by_anchor.setdefault(sub.request_quote, []).append(sub)
    for quote, owners in by_anchor.items():
        active = active_quotes[owners[0].id]
        # 기존 evidence scope가 제외 문구를 분리한 경우에는 실제 원문
        # 전체만 request atom으로 남기고 합성된 구간을 facet으로 쓰지 않는다.
        if active != quote:
            continue
        facets = _literal_facets(quote)
        for facet in facets:
            sid = _owner(facet, owners)
            n = 1 + sum(a.subquestion_id == sid for a in atoms)
            atoms.append(
                RequirementAtom(
                    id=f"{sid}.a{n}",
                    subquestion_id=sid,
                    kind="facet",
                    request_quote=facet,
                )
            )
    # 독립 요구의 단어끼리 합쳐 위험을 새로 만들지 않는다. 같은 활성
    # 원문에서만 위험 대상과 실제 작업 맥락을 함께 확인한다.
    active_texts = list(dict.fromkeys(active_quotes.values()))
    if any(
        _CEILING.search(text) and _CEILING_EQUIPMENT.search(text) and _CHANGE.search(text)
        for text in active_texts
    ):
        flags.append("fire")
    if any(
        _POCKET.search(text) and _WALL_WORK.search(text) and _CHANGE.search(text)
        for text in active_texts
    ):
        flags.append("structure")
    data.update(
        validation_revision="R15",
        atoms=atoms,
        risk_flags=list(dict.fromkeys(flags)),
        decision_impact="risk" if flags else plan.decision_impact,
    )
    return R15Plan.model_validate(data, strict=True)


def validate_relation_graph(plan: R15Plan) -> bool:
    """원자 관계가 같은 요구 안의 실제 원자만 가리키는지 확인한다."""
    if not isinstance(plan, R15Plan):
        return False
    by_id = {atom.id: atom for atom in plan.atoms}
    if len(by_id) != len(plan.atoms):
        return False
    roots = {sub.id: [] for sub in plan.subquestions}
    for atom in plan.atoms:
        if atom.subquestion_id not in roots:
            return False
        if atom.kind == "request":
            roots[atom.subquestion_id].append(atom)
            if atom.role != "request" or atom.relation not in {"root", "compares"}:
                return False
        elif atom.role == "request" or atom.relation == "root":
            return False
        if len(atom.related_atom_ids) != len(set(atom.related_atom_ids)) or any(
            ref == atom.id or ref not in by_id or by_id[ref].subquestion_id != atom.subquestion_id
            for ref in atom.related_atom_ids
        ):
            return False
        if atom.context_status == "unconfirmed_user_observation":
            if (
                atom.kind != "request"
                or not atom.context_quote
                or atom.context_history_index is None
                or atom.context_source != "prior_user_history"
            ):
                return False
        elif (
            atom.context_quote
            or atom.context_history_index is not None
            or atom.context_source != "none"
        ):
            return False
    return all(len(items) == 1 for items in roots.values())
