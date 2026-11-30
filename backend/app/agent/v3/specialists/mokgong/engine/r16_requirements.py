"""R15 원문 검증을 유지하며 확실한 동일 요구만 하나로 정규화."""

from __future__ import annotations

import re

from ..topics import topics
from . import requirements as req
from .evidence import requirement_scope
from .r15_requirements import R15Plan, build_r15_plan
from .schemas import ConsultInput
from .state import family

# 의미 유사도 점수나 일반 명사 삭제로 독립 요구를 합치지 않는다.
# 좁은 의문형 재서술과 조사·접속 표현만 비교용으로 정규화한다.
_CONFIRM_REQUEST = re.compile(
    r"확인해\s*달라고\s*(?:해야\s*할까요|할\s*(?:항목|사항)(?:은|는)?\s*"
    r"(?:무엇|뭐)(?:인가요|예요))"
)
_QUESTION_WORD = re.compile(
    r"(?<![가-힣])(?:무엇(?:을|를|은|는)?|뭘|뭐(?:를|을|은|는)?|"
    r"어떤\s*(?:사항|항목|점)(?:을|은|이|는)?)(?![가-힣])"
)
_POLITE_END = re.compile(r"(?:해요|하나요|할까요|인가요|예요|주세요|주실래요)\s*[?？.!。]*$")
_PARTICLE = re.compile(r"(?:이랑|에게|에서|으로|랑|은|는|을|를|이|가|의|과|와|에)$")
_BACKGROUND = re.compile(
    r"(?:입니다|이에요|예요|있어요|있습니다|없어요|없습니다|"
    r"했어요|했습니다|됐어요|됐습니다|않아요|않습니다|같아요|같습니다|해요|합니다)"
    r"\s*[.!。]?$"
)
_IMPLICIT_REQUEST = re.compile(
    r"(?:알고|확인하고|비교하고|점검하고|설명\s*듣고|물어보고)\s*싶|"
    r"(?:알려|설명|확인|비교|정리|추천|점검)\s*해?\s*(?:줘|주세|주시)|"
    r"(?:어떻게|무엇|뭘|뭐|어느|어떤).{0,60}(?:인지|는지|할지|싶)|"
    r"(?:확인|점검|설명|비교|정리|추천|검토|실측)(?:을|를)?\s*(?:해요|합니다|해야)|"
    r"요청|부탁|해야\s*(?:해요|합니다)"
)

# These grammars recognize complete request frames, not arbitrary word bags.
# Keep the original anchor, including every participant and restriction.
_MEASURE_REQUEST = re.compile(
    r"(?:어떤\s*치수를?|무슨\s*치수를?|무엇을|뭘|뭐)\s*"
    r"(?:재야|측정해야|실측해야)\s*(?:해요|하나요|할까요|하는지\s*확인)[?？.!。]*$"
)
_REPORT_CONTEXT = re.compile(r"다고\s*하는(?:데|\s*경우\s*,?\s*확인을\s*위해)")
_REQUEST_END = re.compile(r"요청해야\s*(?:할까요|하나요|하는가)[?？.!。]*$")
_DOC_QUESTION = re.compile(r"(?:어떤|무슨)\s*(?:서류|자료|문서|증빙)")
_COMPARE_SOURCE = re.compile(
    r"(?P<a>.+?)(?:을|를)\s*(?:넣으려는데|설치하려는데|시공하려는데|사용하려는데)\s+"
    r"(?P<context>.+?)\s*(?:있어요|있습니다)\s*[.]\s*"
    r"(?P<b>.+?)(?:과|와|이랑|랑)\s*비교할\s*때\s*,?\s*"
    r"(?:뭘|무엇을|뭐를)\s*살펴(?:야|봐야)\s*(?:할까요|하나요|해요)[?？]?$"
)
_COMPARE_REWRITE = re.compile(
    r"(?P<a>.+?)(?:과|와|이랑|랑)\s+(?P<b>.+?)(?:을|를)\s*비교할\s*때\s*,?\s*"
    r"(?P<context>.+?)\s*있는\s*(?:점|상황)을\s*포함해\s*"
    r"(?:뭘|무엇을|뭐를)\s*살펴(?:야|봐야)\s*(?:할까요|하나요|해요)[?？]?$"
)
_INTENDED_INSTALL = re.compile(
    r"(?P<target>.+?)\s+(?P<install>달려고|설치하려고|부착하려고|시공하려고)\s*"
    r"(?:합니다|해요|있습니다)[.!。]?$"
)
_PREP_SOURCE = re.compile(
    r"(?:(?:목공|시공자|작업자|업체|목수)(?:이|가)\s+)?"
    r"(?P<target>.+?)(?:을|를)\s*(?P<action>[^\s]+기)\s*전에\s*"
    r"(?:무슨|어떤)\s*준비가\s*필요한가요[?？]?$"
)
_PREP_REWRITE = re.compile(
    r"(?P<target>.+?)(?:을|를)\s*(?P<action>[^\s]+기)\s*전에\s*"
    r"(?P<goal>.+?)\s+(?P<install>설치|부착|시공)(?:을|를)\s*위해\s*"
    r"(?:무슨|어떤)\s*준비가\s*필요한가요[?？]?$"
)


def _literal(text: str) -> str:
    return re.sub(r"[!?？。.]+$", "", text.strip()).strip()


def _signature(text: str) -> tuple[str, ...]:
    text = _CONFIRM_REQUEST.sub("확인요청", _literal(text))
    if re.search(r"주문(?:하기)?\s*전에", text):
        text = _MEASURE_REQUEST.sub("치수측정요청", text)
    text = _QUESTION_WORD.sub(" ", text)
    text = _POLITE_END.sub("", text)
    text = re.sub(r"(?<![가-힣])(?:같이|함께)(?![가-힣])", "함께", text)
    text = re.sub(r"(?<![가-힣])(?:만들|시공할)\s+때(?![가-힣])", "시공때", text)
    text = re.sub(r"(?<![가-힣])주문하기\s+전에(?![가-힣])", "주문 전에", text)
    words = []
    for word in re.findall(r"[가-힣A-Za-z0-9]+", text.casefold()):
        stem = _PARTICLE.sub("", word)
        words.append(stem if len(stem) >= 2 else word)
    return tuple(words)


def _scope_compatible(a, b) -> bool:
    if a.intent != b.intent or family(a.subject) != family(b.subject):
        return False
    if a.subject == b.subject:
        return True
    root = family(a.subject)
    # 같은 큰 분류 아래 서로 다른 구체 부위는 각각 독립 대상일 수 있다.
    if root not in {a.subject, b.subject}:
        return False
    specific = b.subject if a.subject == root else a.subject
    return specific in topics(a.request_quote) and specific in topics(b.text)


def _single_request_context(wide: str, narrow: str) -> str | None:
    if wide.count(narrow) != 1:
        return None
    clauses = [wide[a:b].strip() for a, b in req._clause_spans(wide) if wide[a:b].strip()]
    requests = [c for c in clauses if req._EXPLICIT_REQUEST.search(c)]
    if len(requests) != 1 or _literal(requests[0]) != _literal(narrow):
        return None
    background = [c for c in clauses if c != requests[0]]
    if not background or any(
        not _BACKGROUND.search(c) or _IMPLICIT_REQUEST.search(c) or req._CANCEL.search(c)
        for c in background
    ):
        return None
    return " ".join(background)


def _same_comparison(source: str, rewrite: str) -> bool:
    left = _COMPARE_SOURCE.fullmatch(source.strip())
    right = _COMPARE_REWRITE.fullmatch(rewrite.strip())
    if left is None or right is None:
        return False
    # Preserve which objects are compared and the exact positive observation.
    # Do not treat an unordered vocabulary match as semantic equivalence.
    return all(
        not re.search(r"[.?!？。;]", left[key])
        and re.sub(r"\s+", "", left[key]) == re.sub(r"\s+", "", right[key])
        for key in ("a", "b", "context")
    )


def _same_prep_context(context: str, narrow: str, rewrite: str) -> bool:
    intention = _INTENDED_INSTALL.fullmatch(context.strip())
    left = _PREP_SOURCE.fullmatch(narrow.strip())
    right = _PREP_REWRITE.fullmatch(rewrite.strip())
    if intention is None or left is None or right is None:
        return False
    # The temporal action must stay the same; all new target words must
    # reconstruct the literal installation intention in its original order.
    target = left["target"].split()
    expanded = right["target"].split()
    goal = right["goal"].split()
    install = {
        "달려고": "설치",
        "설치하려고": "설치",
        "부착하려고": "부착",
        "시공하려고": "시공",
    }[intention["install"]]
    original = intention["target"].split()
    return bool(
        target
        and goal
        and len(expanded) >= len(target)
        and expanded[-len(target) :] == target
        and left["action"] == right["action"]
        and install == right["install"]
        and original
        in (
            [*expanded[:-1], expanded[-1] + "에", *goal],
            [*expanded[:-1], expanded[-1] + "에", *goal[:-1], goal[-1] + "을"],
            [*expanded[:-1], expanded[-1] + "에", *goal[:-1], goal[-1] + "를"],
        )
        and not any(re.search(r"[.?!？。;]", x) for x in original)
    )


def _same_single_document_request(wide, other) -> bool:
    # Two subject classifiers may label the very same document request
    # differently. Only collapse a complete, equivalent literal request,
    # never two separately anchored or merely related technical questions.
    if wide.intent != other.intent or family(wide.subject) == family(other.subject):
        return False
    if wide.request_quote != other.request_quote or wide.text != wide.request_quote:
        return False
    literal_topics = set(topics(wide.request_quote))
    if not {wide.subject, other.subject} <= literal_topics:
        return False
    if len([c for a, b in req._clause_spans(wide.text) if (c := wide.text[a:b].strip())]) != 1:
        return False
    if not _DOC_QUESTION.search(wide.text) or not _DOC_QUESTION.search(other.text):
        return False

    def key(text):
        # Only these equivalent reporting/request endings may differ.
        text = _REPORT_CONTEXT.sub("다고 하는상황", _literal(text))
        text = _REQUEST_END.sub("요청", text)
        return re.sub(r"\s+", "", text)

    return key(wide.text) == key(other.text)


def _same_request(wide, other) -> bool:
    if not _scope_compatible(wide, other):
        return _same_single_document_request(wide, other)
    if wide.request_quote == other.request_quote and wide.text == other.text:
        return True
    # 포함/재서술 제거의 기준은 원문 그대로의 넓은 요청이다.
    if _literal(wide.text) != _literal(wide.request_quote):
        return False
    if wide.request_quote == other.request_quote:
        left, right = _signature(wide.text), _signature(other.text)
        return bool(left and left == right) or _same_comparison(wide.text, other.text)
    context = _single_request_context(wide.request_quote, other.request_quote)
    if context is None:
        return False
    left, right = _signature(other.request_quote), _signature(other.text)
    if not left:
        return False
    if left == right:
        return True
    if _same_prep_context(context, other.request_quote, other.text):
        return True
    # 생략된 질문 대상의 명시적인 복원만 허용한다.
    # 앞의 관찰에서 다른 행위·조건·숫자를 가져온 재작성은 합치지 않는다.
    extra_count = len(right) - len(left)
    if extra_count <= 0 or right[extra_count:] != left:
        return False
    extra = right[:extra_count]
    context_words = re.findall(r"[가-힣A-Za-z0-9]+", context.casefold())
    # 한정 조사 '만'은 의미 비교에서 지우지 않되, 원문의 명시 대상을
    # 복원했는지 확인하는 용도에만 허용한다. 대표 원문은 그대로 남는다.
    grounded = all(
        any(w == t or w == t + "만" or _PARTICLE.sub("", w) == t for w in context_words)
        for t in extra
    )
    return (
        grounded
        and req._specific_families(" ".join(extra)) == {family(wide.subject)}
        and not req._tokens(" ".join(extra))
    )


def _valid(request: ConsultInput, sub, plan) -> bool:
    return (
        req._literal_anchor(sub.request_quote, request.question)
        and req._restricted_anchor(sub.request_quote, request.question)
        and requirement_scope(sub, plan) is not None
    )


def _merge_queries(wide, other):
    # 원문과 초점 질의를 함께 남기며 기존 요구별 검색 상한을 유지한다.
    return wide.model_copy(
        update={
            "queries": list(dict.fromkeys([wide.text, *other.queries, *wide.queries]))[
                : req._MAX_QUERIES
            ]
        }
    )


def build_r16_plan(request: ConsultInput, plan: req.RequirementPlan) -> R15Plan:
    """기존 ID/원문/조건/위험을 보존하고 독립 중복만 제거한다."""
    baseline = build_r15_plan(request, plan)
    remaining = list(baseline.subquestions)
    valid = {s.id for s in remaining if _valid(request, s, baseline)}
    # 이미 유효하지 않은 ID 구조에는 정규화를 적용하지 않는다.
    if len({s.id for s in remaining}) != len(remaining):
        return baseline
    dropped = False
    i = 0
    while i < len(remaining):
        candidate = remaining[i]
        if candidate.id not in valid:
            i += 1
            continue
        j = i + 1
        while j < len(remaining):
            other = remaining[j]
            if other.id not in valid:
                j += 1
                continue
            if _same_request(candidate, other):
                candidate = _merge_queries(candidate, other)
                remaining[i] = candidate
                remaining.pop(j)
                dropped = True
                continue
            if _same_request(other, candidate):
                # 대표는 넓은 원문을 가진 기존 ID이며 나머지 ID는 재번호화하지 않는다.
                candidate = _merge_queries(other, candidate)
                remaining[i] = candidate
                remaining.pop(j)
                dropped = True
                continue
            j += 1
        i += 1
    if not dropped:
        return baseline
    normalized = baseline.model_copy(
        update={
            "subquestions": remaining,
            "queries": list(dict.fromkeys(q for s in remaining for q in s.queries))[:24],
        }
    )
    # 삭제된 요구의 원자 귀속만 새로 구성한다. 위험·조건·상태 변경은
    # 원래 R15 계획에서 보존되며 기존 검증이 다시 실행된다.
    return build_r15_plan(request, normalized)
