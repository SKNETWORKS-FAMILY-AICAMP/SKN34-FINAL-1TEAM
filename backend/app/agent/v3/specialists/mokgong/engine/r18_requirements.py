"""R18: 실제 사용자 문의와 분석 모델의 검색용 해석을 분리한다."""

from __future__ import annotations

import itertools
import re

from .. import topics
from . import generation
from . import r15_requirements as r15_req
from . import requirements as req
from . import stateful_requirements as stateful
from .evidence import requirement_scope
from .r15_requirements import (
    R15Plan,
    RequirementAtom,
    build_r15_plan,
    validate_relation_graph,
)
from .r16_requirements import build_r16_plan
from .schemas import ConsultInput, QuestionPlan
from .state import family

# 요청 목적의 표면형만 해석한다. 조건, 기술 사실, 정책상 적용성은 만들지 않는다.
_DOCUMENT = re.compile(r"서류|증빙|증명서|인정서|시험성적서|인증서|제출물")
_MEASURE = re.compile(r"실측|치수|측정|재야|재는|잴\s*지|규격|사이즈")
_PRICE = re.compile(r"견적|총액|금액|가격|비용|단가|얼마(?!나\s*(?:걸|오래))")
_DURATION = re.compile(r"기간|며칠|몇\s*일|얼마나\s*걸|언제\s*끝")
_COMPARE = re.compile(r"비교|차이|장단점|어느\s*쪽|(?:바꿀|유지할|살릴)지|살려도|재사용")
_SYMPTOM = re.compile(r"결로|누수|곰팡이|물방울|물자국|젖|물기|습기|물이?\s*새")
_DIAGNOSIS = re.compile(
    r"원인|왜|어디부터|뭐부터|무엇부터|(?:추가|보수|교체|시공).{0,18}(?:되[는나요]|해도|필요)"
)
_PREP = re.compile(r"준비|점검|확인|실측|치수|무엇을\s*정|뭘\s*정")
_REQUEST = re.compile(
    r"[?？]|(?:알고|확인하고|비교하고)\s*싶|궁금|(?:알려|설명|비교|확인|검토)\s*해?\s*(?:주세요|줘)"
)
_OPEN = re.compile(r"^(?:먼저\s*)?(?:뭐|뭘|무엇|어떻게|어디|그럼|그러면)")
_EXCLUDE_LINK = re.compile(r"말고|제외\s*하고|빼\s*고")
_UNCONFIRMED = re.compile(r"아마|만약|가정|모르|같(?:아|아요|은데|습니다)|일지도")
_FOLLOW_UP_CHECK = re.compile(
    r"^(?:(?:먼저|그럼|그러면)\s*){0,2}(?:뭐부터|뭘부터|무엇부터|어디부터|"
    r"뭐|뭘|무엇|어디).{0,36}(?:확인|점검|살펴|시작|검토)"
    r"|^(?:그럼|그러면).{0,36}(?:확인|점검|살펴)"
)
_DESIGN_TARGET = re.compile(
    r"(?:시스템\s*)?에어컨.{0,12}(?:매립|단내림)|"
    r"(?:매립|단내림).{0,12}(?:시스템\s*)?에어컨|"
    r"시스템\s*에어컨|에어컨|냉난방기|실내기|실외기|"
    r"간접\s*조명(?:\s*박스)?|간접등|코브\s*조명(?:\s*박스)?|"
    r"조명\s*박스|단내림"
)
_DESIGN_DELIVERABLE = re.compile(r"평면도|단면도|천장도|상세도|배치도|도면|스케치")
_CLEARANCE_CHECK = re.compile(r"간섭|설치\s*여유|여유|간격|공간|높이|배관|덕트|점검\s*공간")
_CLOSE_SEQUENCE = re.compile(
    r"시공\s*순서|작업\s*순서|공정\s*순서|"
    r"(?:천장|천정).{0,18}(?:닫|마감|막)(?:기|은|을|고)?\s*전(?:에)?|"
    r"(?:닫|마감).{0,12}(?:천장|천정)|은폐\s*전|마감\s*전|닫기\s*전"
)
_ASSEMBLY_SUBJECT = re.compile(
    r"조립(?:된)?\s*(?:벽체|구성체)|구성된\s*벽체|구성체|조립체|"
    r"벽체\s*(?:전체|구성|시스템)|내화구조|방화구획"
)
_ASSEMBLY_PERFORMANCE = re.compile(r"내화\s*성능|방화\s*성능|차음\s*성능|단열\s*성능|내화시간|성능")
_APPLICABILITY = re.compile(
    r"적용\s*(?:범위|대상|조건|여부)|인정\s*(?:대상|범위|내용)|"
    r"건축물|부위|예외|경과\s*규정|적용\s*시점"
)
_DOCUMENTS = re.compile(
    r"품질관리서|시험성적서|인정\s*서류|인정서|인증서|납품확인서|설계도서|"
    r"작업설명서|증빙\s*서류|제출\s*서류|서류"
)
_LOAD_SUBJECT = re.compile(
    r"펜던트(?:\s*조명)?|실링\s*팬|실링팬|무거운\s*(?:조명|기구|설비)|"
    r"등기구|조명\s*기구|중량물"
)
_LOAD_REQUIREMENT = re.compile(r"무게|하중|중량|무거운")
_SUPPORT_COMPONENT = re.compile(r"브라켓|브래킷|보강|지지|고정|체결|앵커|앙카")
_FIXING_POSITION = re.compile(r"고정\s*위치|설치\s*위치|보강\s*위치|지지\s*위치|위치")
_ALTERNATIVE_MODIFIER = re.compile(
    r"(?:벽면\s*)?(?:노출|매립|숨김|히든|일반|접이식|여닫이|미닫이)(?:형|식)?\s*$"
)
_COMPARISON_LINK = re.compile(
    r"와|과|이랑|랑|대|vs\.?|또는|혹은|중(?:에서|에)?|비교|차이|대조|장단점"
)
_POLICY = req._POLICY_INTENTS


def analysis_messages(
    request: ConsultInput, scoped: ConsultInput, base: QuestionPlan
) -> list[tuple[str, str]]:
    messages = stateful.analysis_messages(request, scoped, base)
    messages[0] = ("system", messages[0][1] + "\n\n" + generation.prompt("requirements_r18"))
    return messages


def _request_clauses(text: str) -> list[str]:
    return [text[a:b].strip() for a, b in req._clause_spans(text) if _REQUEST.search(text[a:b])]


def _purpose(anchor: str, previous: str, original_intent: str, model_intent: str | None) -> str:
    # 배경 문장에 있는 견적/시공 명사로 마지막 문의의 목적을 바꾸지 않는다.
    # 같은 요청에 명시된 정책 목적은 유지하고, 복수 독립 질문은 기존 계획에 맡긴다.
    clauses = _request_clauses(anchor)
    tail = clauses[-1] if clauses else anchor
    # 제외 표현은 목적 분류에서만 제거한다. 실제 원문/제약/정책 범위는
    # 바꾸지 않는다. 뒤쪽이 명시 요청인 경우에만 제외 앞의 목적을 무시.
    parts = _EXCLUDE_LINK.split(tail)
    if len(parts) == 2 and _REQUEST.search(parts[1]):
        tail = parts[1]
    if _PRICE.search(tail):
        return "price"
    if _DURATION.search(tail):
        return "period"
    if original_intent == "safety" or (
        original_intent == "legal" and "legal" in topics.goals(tail)
    ):
        return original_intent
    if _DOCUMENT.search(tail):
        return "safety" if stateful.risks(anchor) else "prep"
    if _SYMPTOM.search(anchor + " " + previous) and _DIAGNOSIS.search(tail):
        return "defect"
    if _COMPARE.search(tail):
        return "choose"
    if _MEASURE.search(tail):
        return "prep"
    if _PREP.search(tail) and model_intent == "prep":
        return "prep"
    # 실제 원문에 근거한 목표 후보만 허용한다. 모델의 정책 목적 추가 금지.
    if model_intent not in _POLICY and model_intent in set(topics.goals(tail)):
        return model_intent
    return original_intent


def _literal_item(item, request, scope, old):
    quote = item.request_quote
    if (
        not req._literal_anchor(quote, request.question)
        or not req._restricted_anchor(quote, request.question)
        or not any(quote in part for part in scope.parts)
        or any(quote in part for part in scope.cancelled)
        or quote not in old.request_quote
        or item.subject not in req._ALLOWED_SUBJECTS
        or item.intent not in req._ALLOWED_INTENTS
        or not req._safe_generated(item.text, 600)
        or not req._grounded_numbers(item.text, old.request_quote)
        or not req._grounded_scope(item.text, old.request_quote)
        or not req._preserves_restrictions(item.text, request.question)
    ):
        return False
    # 모델 text는 적용 조건이나 기술 요구 본문으로 복사하지 않는다. 현재
    # 원문 또는 검증된 진단 이력에 실제로 있는 대상/목적 힌트만 허용한다.
    allowed = req._specific_families(old.request_quote)
    allowed.add(family(old.subject))
    if _OPEN.search(quote) or not req._specific_families(quote):
        allowed.update(scope.subjects)
    if family(item.subject) not in allowed:
        return False
    if (
        item.intent in _POLICY
        and item.intent != old.intent
        and (item.intent != "safety" or not stateful.risks(old.request_quote))
    ):
        # 기존 위험은 안전 분류를 허용하지만 가격/기간/법률 요청을 만들어내지 않는다.
        return False
    return bool(_REQUEST.search(quote))


def _safe_atom_quote(quote: str, anchor: str) -> bool:
    return bool(
        quote
        and quote == quote.strip()
        and anchor.count(quote) == 1
        and generation._mask_data(quote) == quote
        and req._literal_anchor(quote, anchor)
    )


def _positive_relation_clauses(text: str) -> list[str]:
    """부정·가정 문장을 긍정으로 바꾸지 않고 명시된 대조 뒤의 활성 절만 사용."""
    out = []
    for a, b in req._clause_spans(text):
        clause = text[a:b].strip()
        if not clause:
            continue
        if _UNCONFIRMED.search(clause):
            continue
        if req._RESTRICTION.search(clause):
            parts = re.split(r"(?:아니라|말고)\s*", clause)
            if len(parts) < 2:
                continue
            clause = parts[-1].strip()
            if not clause or req._RESTRICTION.search(clause) or _UNCONFIRMED.search(clause):
                continue
        out.append(clause)
    return out


def _relation_span_matches(pattern: re.Pattern, clause: str) -> list[str]:
    spans = []
    for match in pattern.finditer(clause):
        quote = match.group().strip()
        if _safe_atom_quote(quote, clause):
            spans.append((match.start(), match.end(), quote))
    kept = []
    for start, end, quote in sorted(spans, key=lambda item: (-(item[1] - item[0]), item[0])):
        if not any(start < other_end and end > other_start for other_start, other_end, _ in kept):
            kept.append((start, end, quote))
    return list(dict.fromkeys(quote for _, _, quote in sorted(kept)))


def _comparison_alternatives(clause: str, *, anchor: str | None = None) -> list[str]:
    """같은 주제 계열의 서로 다른 실제 표기만 비교 대안으로 연결한다."""
    labels = r15_req._comparison_labels(clause)
    if len(labels) < 2:
        return []
    spans = []
    for label in labels:
        start = clause.rfind(label)
        if start < 0:
            return []
        spans.append((start, start + len(label), label))
    # 짧은 별칭과 긴 표기가 같은 위치를 가리키면 하나의 대상으로 취급한다.
    kept = []
    for start, end, label in sorted(spans, key=lambda item: (-(item[1] - item[0]), item[0])):
        if not any(start < other_end and end > other_start for other_start, other_end, _ in kept):
            kept.append((start, end, label))
    positions = sorted(kept)
    if len(positions) < 2:
        return []
    families = [
        {family(name) for name in topics.topics(label) if name not in topics.CONTEXT_TOPICS}
        for _, _, label in positions
    ]
    common_families = set.intersection(*families) if families and all(families) else set()
    if len(common_families) != 1:
        return []
    linked = any(
        _COMPARISON_LINK.search(clause[left_end:right_start])
        for (_, left_end, _), (right_start, _, _) in itertools.pairwise(positions)
    ) or bool(_COMPARISON_LINK.search(clause[positions[-1][1] :]))
    if not linked:
        return []
    expanded = []
    target_anchor = anchor or clause
    for label_start, label_end, label in positions:
        start = label_start
        prefix = clause[:label_start]
        modifier = _ALTERNATIVE_MODIFIER.search(prefix)
        if modifier:
            start = modifier.start()
        quote = clause[start:label_end]
        # The span must still be an exact literal and contain the topic label.
        if label not in quote or not _safe_atom_quote(quote, target_anchor):
            quote = label
        if not _safe_atom_quote(quote, target_anchor):
            return []
        if quote not in expanded:
            expanded.append(quote)
    return expanded if len(expanded) >= 2 else []


def _clause_topic_labels(clause: str) -> dict[str, list[str]]:
    """비교 후보 절에서 기존 주제 사전의 실제 표기를 계열별로 추출한다."""
    grouped: dict[str, list[tuple[int, int, str]]] = {}
    for topic in topics.TOPICS:
        if topic.name in topics.CONTEXT_TOPICS:
            continue
        for match in topic.pattern.finditer(clause):
            label = match.group().strip()
            if not 2 <= len(label) <= 30 or re.search(r"[.!?？。;\n]", label):
                continue
            start = match.start()
            modifiers = list(_ALTERNATIVE_MODIFIER.finditer(clause[:start]))
            if modifiers and not clause[modifiers[-1].end() : start].strip():
                start = modifiers[-1].start()
                label = clause[start : match.end()].strip()
            grouped.setdefault(family(topic.name), []).append((start, match.end(), label))
    result = {}
    for family_name, spans in grouped.items():
        kept = []
        for start, end, label in sorted(spans, key=lambda item: (-(item[1] - item[0]), item[0])):
            if not any(
                start < other_end and end > other_start for other_start, other_end, _ in kept
            ):
                kept.append((start, end, label))
        labels = list(dict.fromkeys(label for _, _, label in sorted(kept)))
        if labels:
            result[family_name] = labels
    return result


def _prior_rain_observation(request: ConsultInput, sub) -> tuple[str, int] | None:
    """현재의 열린 확인 질문에 허용된 과거 사용자 관찰을 미확정 문맥으로만 연결."""
    scope = stateful._scope(request)
    if (
        scope.reset
        or not _FOLLOW_UP_CHECK.search(sub.request_quote)
        or not any(sub.request_quote in part for part in scope.parts)
    ):
        return None
    allowed = {(message.role, message.text) for message in scope.history if message.role == "user"}
    for index in range(len(request.history) - 1, -1, -1):
        message = request.history[index]
        if message.role != "user" or (message.role, message.text) not in allowed:
            continue
        if req._INJECTION.search(message.text):
            continue
        for clause in reversed(stateful._clauses(message.text)):
            if (
                stateful._RAIN.search(clause)
                and stateful._MOISTURE.search(clause)
                and stateful._ASSERTION.search(clause)
                and not stateful._REQUEST.search(clause)
                and not stateful._is_cancel(clause)
                and _safe_atom_quote(clause, message.text)
            ):
                return clause, index
    return None


def _first_inspection_quote(quote: str) -> str | None:
    """현재 질문에서 첫 점검을 묻는 정확한 부분 문자열만 분리한다."""
    for a, b in req._clause_spans(quote):
        clause = quote[a:b].strip()
        match = re.search(r"뭐부터|뭘부터|무엇부터|어디부터", clause)
        if match is None:
            continue
        candidate = clause[match.start() :]
        if (
            re.search(r"확인|점검|살펴|검사|조사", candidate)
            and _REQUEST.search(candidate)
            and not _UNCONFIRMED.search(candidate)
            and not req._RESTRICTION.search(candidate)
            and _safe_atom_quote(candidate, quote)
        ):
            return candidate
    return None


def _attach_relation_atoms(request: ConsultInput, plan: R15Plan) -> R15Plan:
    """원문 facet에만 일반 관계를 연결하고 계획·사실·위험 값은 바꾸지 않는다."""
    atoms = list(plan.atoms)
    by_sub = {sub.id: sub for sub in plan.subquestions}
    query_updates: dict[str, str] = {}
    for sid, sub in by_sub.items():
        own = [atom for atom in atoms if atom.subquestion_id == sid]
        root = next((atom for atom in own if atom.kind == "request"), None)
        if root is None:
            return plan
        for atom in own:
            if atom.kind == "facet":
                atoms[atoms.index(atom)] = atom.model_copy(
                    update={
                        "role": "facet",
                        "relation": "part_of",
                        "related_atom_ids": [root.id],
                    }
                )
        root = root.model_copy(
            update={
                "role": "request",
                "relation": "root",
                "related_atom_ids": list(
                    dict.fromkeys(atom.id for atom in own if atom.kind == "facet")
                ),
            }
        )
        atoms[atoms.index(next(a for a in atoms if a.id == root.id))] = root
        scope = requirement_scope(sub, plan)
        if scope is None:
            continue
        # Scope가 원문 전체와 다르면 취소·제외된 절을 관계 facet으로 복원하지 않는다.
        active_text = scope.sub.text
        if active_text == sub.request_quote:
            clauses = _positive_relation_clauses(active_text)
            raw_clauses = [
                active_text[a:b].strip()
                for a, b in req._clause_spans(active_text)
                if active_text[a:b].strip()
            ]
            eligible_context_clauses = list(clauses)
            eligible_context_clauses.extend(
                clause
                for clause in raw_clauses
                if clause not in clauses
                and not req._RESTRICTION.search(clause)
                and (_UNCONFIRMED.search(clause) or req._UNCERTAIN_CONDITION.search(clause))
            )
            eligible_context_clauses = list(dict.fromkeys(eligible_context_clauses))
            node_specs: dict[str, tuple[str, str, set[str]]] = {}
            action_quotes: list[str] = []
            comparison_quotes: list[str] = []

            def add_nodes(
                quotes,
                role,
                relation,
                related_roles=(),
                *,
                request_quote=sub.request_quote,
                target_specs=node_specs,
            ):
                for quote in quotes:
                    if not _safe_atom_quote(quote, request_quote):
                        continue
                    if quote not in target_specs:
                        target_specs[quote] = (role, relation, set(related_roles))
                    else:
                        target_specs[quote][2].update(related_roles)

            def add_comparison(alternatives, comparison_quotes, current_atoms):
                nonlocal root
                if not alternatives:
                    return
                comparison_quotes.extend(alternatives)
                add_nodes(
                    alternatives,
                    "comparison_alternative",
                    "alternative_of",
                    {"request", "comparison_alternative"},
                )
                current_root = next(a for a in current_atoms if a.id == root.id)
                root = current_root.model_copy(update={"relation": "compares"})
                current_atoms[current_atoms.index(current_root)] = root

            # 마지막 활성 요청 절을 검토 가능한 작업 단위로 보존한다.
            # 원문 전체는 root에 남기고, 이 절은 검색과 생성에 전달한다.
            request_clauses = [clause for clause in clauses if _REQUEST.search(clause)]
            if request_clauses:
                action_quote = request_clauses[-1]
                needs_action_facet = len(clauses) > 1 or bool(_COMPARE.search(action_quote))
                if needs_action_facet and _safe_atom_quote(action_quote, sub.request_quote):
                    action_quotes.append(action_quote)
                    add_nodes([action_quote], "facet", "requires", {"comparison_alternative"})

            for clause in clauses:
                targets = _relation_span_matches(_DESIGN_TARGET, clause)
                deliverables = _relation_span_matches(_DESIGN_DELIVERABLE, clause)
                clearances = _relation_span_matches(_CLEARANCE_CHECK, clause)
                sequences = _relation_span_matches(_CLOSE_SEQUENCE, clause)
                if targets and (deliverables or clearances or sequences):
                    add_nodes(
                        targets,
                        "design_target",
                        "requires",
                        {"design_deliverable", "clearance_check", "sequence_check"},
                    )
                    add_nodes(deliverables, "design_deliverable", "describes", {"design_target"})
                    add_nodes(clearances, "clearance_check", "applies_to", {"design_target"})
                    add_nodes(
                        sequences,
                        "sequence_check",
                        "precedes",
                        {"design_target", "clearance_check"},
                    )

                assemblies = _relation_span_matches(_ASSEMBLY_SUBJECT, clause)
                performances = _relation_span_matches(_ASSEMBLY_PERFORMANCE, clause)
                applicability = _relation_span_matches(_APPLICABILITY, clause)
                documents = _relation_span_matches(_DOCUMENTS, clause)
                if assemblies and (performances or applicability or documents):
                    add_nodes(
                        assemblies,
                        "assembly_subject",
                        "requires",
                        {"performance", "applicability", "document"},
                    )
                    add_nodes(performances, "performance", "applies_to", {"assembly_subject"})
                    add_nodes(applicability, "applicability", "applies_to", {"assembly_subject"})
                    add_nodes(
                        documents,
                        "document",
                        "documents",
                        {"assembly_subject", "applicability", "performance"},
                    )
                elif applicability and documents:
                    add_nodes(applicability, "applicability", "part_of")
                    add_nodes(documents, "document", "documents", {"applicability"})

                load_subjects = _relation_span_matches(_LOAD_SUBJECT, clause)
                loads = _relation_span_matches(_LOAD_REQUIREMENT, clause)
                supports = _relation_span_matches(_SUPPORT_COMPONENT, clause)
                positions = _relation_span_matches(_FIXING_POSITION, clause)
                close_steps = _relation_span_matches(_CLOSE_SEQUENCE, clause)
                if load_subjects and (loads or supports or positions or close_steps):
                    add_nodes(
                        load_subjects,
                        "load_subject",
                        "requires",
                        {
                            "load_requirement",
                            "support_component",
                            "fixing_position",
                            "sequence_check",
                        },
                    )
                    add_nodes(loads, "load_requirement", "applies_to", {"load_subject"})
                    add_nodes(
                        supports,
                        "support_component",
                        "supports",
                        {"load_subject", "load_requirement"},
                    )
                    add_nodes(
                        positions,
                        "fixing_position",
                        "locates",
                        {"support_component", "load_subject"},
                    )
                    add_nodes(
                        close_steps,
                        "sequence_check",
                        "precedes",
                        {"support_component", "fixing_position"},
                    )

                add_comparison(
                    _comparison_alternatives(clause, anchor=sub.request_quote),
                    comparison_quotes,
                    atoms,
                )

            # 첫 대안은 앞 문장에, 비교 요청은 마지막 문장에 있을 수 있다.
            # 긍정 절만 연결하고 모든 인용이 원문에 그대로 있는지 다시 확인한다.
            comparison_request = next(
                (clause for clause in reversed(request_clauses) if _COMPARE.search(clause)),
                None,
            )
            if comparison_request:
                marker = _COMPARE.search(comparison_request)
                request_labels = _clause_topic_labels(comparison_request)
                for family_name, labels in request_labels.items():
                    combined_labels = []
                    for clause in eligible_context_clauses:
                        if clause == comparison_request:
                            continue
                        combined_labels.extend(_clause_topic_labels(clause).get(family_name, []))
                    combined_labels.extend(labels)
                    combined_labels = list(dict.fromkeys(combined_labels))
                    if len(combined_labels) < 2:
                        continue
                    probe = " ".join([*combined_labels, marker.group()])
                    add_comparison(
                        _comparison_alternatives(probe, anchor=sub.request_quote),
                        comparison_quotes,
                        atoms,
                    )

            if action_quotes:
                action_quote = action_quotes[-1]
                context_clauses = [
                    condition
                    for condition in plan.explicit_conditions
                    if condition in raw_clauses
                    and condition != action_quote
                    and not req._RESTRICTION.search(condition)
                    and _safe_atom_quote(condition, sub.request_quote)
                ]
                context_clauses.extend(
                    clause
                    for clause in eligible_context_clauses
                    if clause != action_quote
                    and any(label in clause for label in comparison_quotes)
                )
                context_clauses = list(dict.fromkeys(context_clauses))
                query = action_quote.rstrip(" \t\r\n.!?？。;")
                for context_clause in reversed(context_clauses):
                    candidate = f"{context_clause.rstrip(' \t\r\n.!?？。;')} {query}".strip()
                    if len(candidate) <= 300:
                        query = candidate
                facet_count = sum(
                    atom.subquestion_id == sid and atom.kind == "facet" for atom in atoms
                )
                if (
                    (
                        action_quote.rstrip(" \t\r\n.!?？。;") != sub.text.rstrip(" \t\r\n.!?？。;")
                        or context_clauses
                        or facet_count >= r15_req._MAX_FACETS
                    )
                    and req._safe_generated(query, 300)
                    and req._preserves_restrictions(query, request.question)
                ):
                    query_updates[sid] = query
            # Reuse existing exact facets. Add only missing literal spans and
            # never exceed the existing per-request facet ceiling.
            current = [a for a in atoms if a.subquestion_id == sid]
            root_id = root.id
            next_index = (
                max(
                    (
                        int(m.group(1))
                        for a in current
                        if (m := re.fullmatch(re.escape(sid) + r"\.a(\d+)", a.id))
                    ),
                    default=0,
                )
                + 1
            )
            quote_to_id = {a.request_quote: a.id for a in current if a.kind == "facet"}
            for quote, (role, relation, related_roles) in node_specs.items():
                atom_id = quote_to_id.get(quote)
                if atom_id is None:
                    if role == "comparison_alternative":
                        equivalent = [
                            atom
                            for atom in current
                            if atom.kind == "facet"
                            and atom.role == "facet"
                            and atom.relation == "part_of"
                            and atom.request_quote != quote
                            and atom.request_quote in quote
                            and req._specific_families(atom.request_quote)
                            & req._specific_families(quote)
                        ]
                        if len(equivalent) == 1:
                            old = equivalent[0]
                            canonical_quote = max((old.request_quote, quote), key=len)
                            promoted = old.model_copy(
                                update={
                                    "request_quote": canonical_quote,
                                    "role": role,
                                    "relation": relation,
                                    "related_atom_ids": [root_id],
                                }
                            )
                            atoms[atoms.index(old)] = promoted
                            current[current.index(old)] = promoted
                            quote_to_id[quote] = old.id
                            quote_to_id[old.request_quote] = old.id
                            atom_id = old.id
                    if atom_id is None:
                        facet_count = sum(a.kind == "facet" for a in current)
                        if facet_count >= r15_req._MAX_FACETS:
                            # 기존의 독립 점검 항목을 버려 새 작업 facet을 만들지 않는다.
                            # 이 경우에도 root와 우선 검색 질의에 요청 전체를 보존한다.
                            continue
                        atom_id = f"{sid}.a{next_index}"
                        next_index += 1
                        atom = RequirementAtom(
                            id=atom_id,
                            subquestion_id=sid,
                            kind="facet",
                            request_quote=quote,
                            role=role,
                            relation=relation,
                            related_atom_ids=[root_id],
                        )
                        atoms.append(atom)
                        current.append(atom)
                        quote_to_id[quote] = atom_id
                else:
                    old = next(a for a in current if a.id == atom_id)
                    atom = old.model_copy(
                        update={
                            "role": role,
                            "relation": relation,
                            "related_atom_ids": list(
                                dict.fromkeys([root_id, *old.related_atom_ids])
                            ),
                        }
                    )
                    atoms[atoms.index(old)] = atom
                    current[current.index(old)] = atom
            # Resolve role links only after every exact quote has an atom ID.
            role_ids: dict[str, list[str]] = {}
            for atom in current:
                if atom.kind == "facet":
                    role_ids.setdefault(atom.role, []).append(atom.id)
            for quote, (role, relation, related_roles) in node_specs.items():
                atom_id = quote_to_id.get(quote)
                if atom_id is None:
                    continue
                old = next(a for a in atoms if a.id == atom_id)
                links = [root_id]
                links.extend(
                    candidate
                    for related_role in sorted(related_roles)
                    for candidate in role_ids.get(related_role, [])
                    if candidate != atom_id
                )
                new = old.model_copy(
                    update={
                        "role": role,
                        "relation": relation,
                        "related_atom_ids": list(dict.fromkeys(links)),
                    }
                )
                atoms[atoms.index(old)] = new
            current_ids = {a.id for a in atoms if a.subquestion_id == sid and a.kind == "facet"}
            root = next(a for a in atoms if a.id == root_id)
            root_links = list(
                dict.fromkeys(
                    [
                        *root.related_atom_ids,
                        *sorted(current_ids),
                    ]
                )
            )
            atoms[atoms.index(root)] = root.model_copy(
                update={
                    "related_atom_ids": root_links,
                }
            )
            action_ids = {quote_to_id[quote] for quote in action_quotes if quote in quote_to_id}
            if action_ids:
                positions = [i for i, atom in enumerate(atoms) if atom.subquestion_id == sid]
                if positions:
                    first = positions[0]
                    before = atoms[:first]
                    after = [atom for atom in atoms[first:] if atom.subquestion_id != sid]
                    sub_atoms = [atom for atom in atoms if atom.subquestion_id == sid]
                    sub_root = next(atom for atom in sub_atoms if atom.kind == "request")
                    ordered_facets = [
                        atom for atom in sub_atoms if atom.kind == "facet" and atom.id in action_ids
                    ]
                    ordered_facets.extend(
                        atom
                        for atom in sub_atoms
                        if atom.kind == "facet" and atom.id not in action_ids
                    )
                    atoms = [*before, sub_root, *ordered_facets, *after]
        # 과거 강우 관련 증상은 열린 점검 요청에 미확정 사용자 관찰로만 연결한다.
        context = _prior_rain_observation(request, sub)
        if context is not None:
            quote, history_index = context
            root = next(a for a in atoms if a.subquestion_id == sid and a.kind == "request")
            first_quote = _first_inspection_quote(sub.request_quote)
            first_atom_id = None
            if first_quote is not None:
                existing = next(
                    (
                        a
                        for a in atoms
                        if a.subquestion_id == sid
                        and a.kind == "facet"
                        and a.request_quote == first_quote
                    ),
                    None,
                )
                if existing is not None:
                    first_atom = existing.model_copy(
                        update={
                            "role": "first_inspection",
                            "relation": "first_check",
                            "related_atom_ids": [root.id],
                        }
                    )
                    atoms[atoms.index(existing)] = first_atom
                    first_atom_id = first_atom.id
                elif (
                    sum(a.subquestion_id == sid and a.kind == "facet" for a in atoms)
                    < r15_req._MAX_FACETS
                ):
                    next_index = (
                        max(
                            (
                                int(m.group(1))
                                for a in atoms
                                if a.subquestion_id == sid
                                and (m := re.fullmatch(re.escape(sid) + r"\.a(\d+)", a.id))
                            ),
                            default=0,
                        )
                        + 1
                    )
                    first_atom = RequirementAtom(
                        id=f"{sid}.a{next_index}",
                        subquestion_id=sid,
                        kind="facet",
                        request_quote=first_quote,
                        role="first_inspection",
                        relation="first_check",
                        related_atom_ids=[root.id],
                    )
                    atoms.append(first_atom)
                    first_atom_id = first_atom.id
            root = next(a for a in atoms if a.id == root.id)
            links = list(
                dict.fromkeys(
                    [
                        *root.related_atom_ids,
                        *([first_atom_id] if first_atom_id else []),
                    ]
                )
            )
            atoms[atoms.index(root)] = root.model_copy(
                update={
                    "context_quote": quote,
                    "context_history_index": history_index,
                    "context_source": "prior_user_history",
                    "context_status": "unconfirmed_user_observation",
                    "related_atom_ids": links,
                }
            )
    updates = {"atoms": atoms}
    if query_updates:
        subquestions = []
        for sub in plan.subquestions:
            if sub.id not in query_updates:
                subquestions.append(sub)
                continue
            # R18 query_plan은 0번 슬롯에 원문을 두고 1번 슬롯을 첫 검색 질의로 쓴다.
            queries = req._unique([sub.text, query_updates[sub.id], *sub.queries])[
                : req._MAX_QUERIES
            ]
            subquestions.append(sub.model_copy(update={"queries": queries}, deep=True))
        updates.update(
            {
                "subquestions": subquestions,
                "queries": req._unique(q for sub in subquestions for q in sub.queries)[:24],
            }
        )
    updated = plan.model_copy(update=updates, deep=True)
    return updated if validate_relation_graph(updated) else plan


def build_plan(
    request: ConsultInput,
    scoped: ConsultInput,
    base: QuestionPlan,
    analysis: stateful.R14Analysis | None,
) -> R15Plan:
    """기존 상태 전이·위험·제약을 유지하고 실제 문의 단위만 검색용 정규화."""
    checked = stateful._validated(analysis)
    original = build_r16_plan(request, stateful.build_stateful_plan(request, scoped, base, checked))
    fallback = build_r16_plan(request, stateful.build_stateful_plan(request, scoped, base, None))
    scope = stateful._scope(request)
    if not scope.parts or not fallback.subquestions or checked is None:
        return original

    # 원래 결정적 요구에 대한 보수적인 투영. 후보가 여러 독립 원문에
    # 걸치는 경우는 기존 검증 계획을 유지한다. 누락 요구가 생기지 않는다.
    projected = []
    used = set()
    for sub in fallback.subquestions:
        if not requirement_scope(sub, fallback):
            return original
        candidates = [
            (i, item)
            for i, item in enumerate(checked.subquestions)
            if _literal_item(item, request, scope, sub)
            and sum(item.request_quote in s.request_quote for s in fallback.subquestions) == 1
        ]
        if len(candidates) != 1:
            projected.append(sub)
            continue
        i, item = candidates[0]
        if len(_request_clauses(sub.request_quote)) > 1:
            # 복수의 실제 독립 요청을 단일 모델 힌트로 덮지 않는다.
            projected.append(sub)
            continue
        text = sub.request_quote
        prior_context = " ".join(m.text for m in scope.history if m.role == "user")
        context = f"{text} {prior_context}"
        if scope.moisture:
            # 기존 안전한 진단 재서술은 그대로 유지한다.
            text = sub.text
        intent = _purpose(sub.request_quote, prior_context, sub.intent, item.intent)
        subject = item.subject
        if intent == "defect" and _SYMPTOM.search(context):
            subject = "condensation"
        elif subject not in topics.topics(sub.request_quote):
            # 원문에 해당 대상 표기가 없으면 기존 안전한 주제 유지.
            subject = sub.subject
        allowed = req._specific_families(sub.request_quote) | {family(subject)}
        policies = set(topics.goals(sub.request_quote)) & _POLICY
        if sub.intent in _POLICY:
            policies.add(sub.intent)
        queries = req._query_list(
            text, item.queries, sub.request_quote, allowed, policies, request.question
        )
        # 원문 및 기존의 안전한 진단 질의를 함께 보존한다.
        queries = req._unique([*queries, *sub.queries])[: req._MAX_QUERIES]
        projected.append(
            sub.model_copy(
                update={"text": text, "subject": subject, "intent": intent, "queries": queries}
            )
        )
        used.add(i)

    # 일부 원문 단위라도 투영 못 하면 기존에 검증된 다른 독립 요구를 잃지 않는다.
    if not used:
        return original
    if any(
        not any(s.request_quote in p.request_quote for p in projected)
        for s in original.subquestions
    ):
        return original
    # 같은 문의 원문에 대한 기존 관찰/질문 재서술만 정규화한다.
    # 기존 위험 플래그를 하나라도 제거하지 않는다.
    plan = req.RequirementPlan.model_validate(
        original.model_dump(exclude={"atoms", "validation_revision"})
    )
    plan = plan.model_copy(
        update={
            "subquestions": projected,
            "intents": req._unique(s.intent for s in projected),
            "operation": projected[0].intent if projected else plan.operation,
            "queries": req._unique(q for s in projected for q in s.queries)[:24],
            "risk_flags": req._unique([*original.risk_flags, *fallback.risk_flags]),
            "analysis_fallback": len(used) < len(projected),
            "analysis_rejected_count": max(0, len(checked.subquestions) - len(used)),
        }
    )
    return build_r15_plan(request, plan)


def build_r27_plan(
    request: ConsultInput,
    scoped: ConsultInput,
    base: QuestionPlan,
    analysis: stateful.R14Analysis | None,
) -> R15Plan:
    """Attach relationship metadata only for the R27 workflow."""
    return _attach_relation_atoms(request, build_plan(request, scoped, base, analysis))
