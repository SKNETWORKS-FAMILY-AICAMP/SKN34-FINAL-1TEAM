"""R15 숫자 검증: 고객 계산값과 인용의 제한형 기술 표현을 분리한다."""

from __future__ import annotations

import re
import unicodedata

from app.v2 import guard

from . import validation as legacy

# '부족이 원인', '확인 없이 원인을'에서 조사의 이 + 원인 명사를
# 돈으로 오인한 경우만 제외한다. 숫자 표기/다자리 한자 수사/실제 원 단위는 유지한다.
_NATIVE_WON = re.compile(r"[일이삼사오육칠팔구]\s+원$")
# 명사 뒤 보조사 '만'과 원인 명사의 결합. 실제 만 원, 수만 원,
# 한자 수사 및 금액을 뜻할 수 있는 수량 한정어는 제외하지 않는다.
_ONLY_WON = re.compile(r"만\s+원$")
_CAUSE_NOUN_TAIL = re.compile(r"인(?:으로|을|이|은|의|과|도|만|에)(?![가-힣])")
_AMOUNT_PREFIX = re.compile(r"(?:[일이삼사오육칠팔구십백천만억조경수몇한약총최소최대대략가량]|\d)$")
# 단위 뒤에 조사/서술어가 바로 붙는 면적·수량도 계산값이다.
_CALCULATED_QUANTITY = re.compile(
    r"\d+(?:,\d{3})*(?:\.\d+)?\s*(?:m2|㎡|m²|평|품|명|인(?!칭)|장|짝|개(?!월)|겹|회)", re.IGNORECASE
)
_CAUSE_TAIL = re.compile(
    r"인(?:을|이|은|의|과|도|만|에|으로|부터|까지|이라고|이라(?:고|는)|"
    r"인지|인지를|입니다|이다|이에요|이라서|이며|이므로|[.!?。])"
)
# 실제 제한 대상과 동일 절의 명백한 부정 술어만 허용한다.
# 복합 '보장된다고 볼 수는 없다', 인과형 '아니므로/없으므로' 지원.
_DENIAL = re.compile(
    r"(?:판단|단정|확정|보장|입증|증명|충족|확인|대체|충분|결정)"
    r"(?:하|되|할|될|하는|되는|한|된|하기|되기)?"
    r"(?:다고\s*(?:볼|판단할|단정할|확정할|말할)\s*수(?:는|도)?|"
    r"\s*(?:것은|것이|수(?:는|도)?|근거가))?"
    r"\s*(?:지\s*)?(?:없(?:다|어요|습니다|으므로)|"
    r"아니(?:다|에요|므로)|아닙니다|않(?:는다|다|아요|습니다|으므로)|"
    r"못(?:한다|해요|합니다)|어렵(?:다|습니다|어요))\s*$"
)
_AFFIRMATIVE_PREFIX = re.compile(
    r"(?:설치|시공|사용|철거|적용|구입|주문|보강|고정|충분|가능)"
    r"(?:하|되|해|돼|할|될|한|하는|되는|이면|하다면|합니다|하세요|해도|"
    r"하기|할\s*수|된다|되며|하고|하며|하므로)"
)


def _financial_matches(text: str):
    for match in legacy._FINANCIAL.finditer(text):
        raw = match.group()
        # 단일 음절이 앞 어절에 붙은 상태에서 원인 명사의 일부를
        # 소비한 경우만 허용. 실제 금액인 '2원인 경우', '이십 원'은 제외하지 않는다.
        if (
            _NATIVE_WON.fullmatch(raw)
            and match.start() > 0
            and re.fullmatch(r"[가-힣]", text[match.start() - 1])
            and _CAUSE_TAIL.match(text[match.end() :])
        ):
            continue
        if (
            _ONLY_WON.fullmatch(raw)
            and match.start() > 0
            and re.fullmatch(r"[가-힣]", text[match.start() - 1])
            and not _AMOUNT_PREFIX.search(text[: match.start()])
            and _CAUSE_NOUN_TAIL.match(text[match.end() :])
        ):
            continue
        yield match


def _limited_mentions(text: str) -> list[re.Match]:
    valid = []
    for count in legacy._LIMIT_COUNT.finditer(text):
        clause = legacy._LIMIT_CLAUSE_BOUNDARY.split(text[count.end() :], maxsplit=1)[0]
        limiter = legacy._COUNT_ONLY.match(clause)
        if limiter is None:
            continue
        predicate = clause[limiter.end() :]
        denial = _DENIAL.search(predicate)
        if denial is None:
            continue
        prefix = predicate[: denial.start()]
        if legacy._LIMIT_CONJUNCTION.search(prefix) or _AFFIRMATIVE_PREFIX.search(prefix):
            continue
        # 부정의 부정이나 다른 숫자·별개 문장으로의 확대를 허용하지 않는다.
        if re.search(r"(?:아니|없|않|못)(?:지|지는|다고|다는)", prefix):
            continue
        valid.append(count)
    return valid


def check_numeric(text: str, source: str, readonly: str, status: str) -> str | None:
    """인용 자료의 정확한 수치·단위·조건과 read-only 계산 경계는 그대로 유지한다."""
    text = unicodedata.normalize("NFKC", text)
    source = unicodedata.normalize("NFKC", source)
    readonly = unicodedata.normalize("NFKC", readonly)
    readonly_numbers = legacy._numbers_outside_labels(readonly)
    source_numbers = legacy._numbers_outside_labels(source)
    source_labels = {m.group() for m in legacy._ALNUM_LABEL.finditer(source)}
    labels = [m for m in legacy._ALNUM_LABEL.finditer(text) if m.group() in source_labels]
    limited = []
    if status == "conditional":
        source_limits = {legacy._norm(m.group()) for m in _limited_mentions(source)}
        limited = [m for m in _limited_mentions(text) if legacy._norm(m.group()) in source_limits]
    allowed_money = {legacy._norm(m.group()) for m in _financial_matches(readonly)}
    if any(legacy._norm(m.group()) not in allowed_money for m in _financial_matches(text)):
        return "unverified_calc_value"
    for pattern in (legacy._DURATION, legacy._DATE, legacy._NATIVE_QUANTITY, _CALCULATED_QUANTITY):
        allowed_values = {legacy._norm(m.group()) for m in pattern.finditer(readonly)}
        for m in pattern.finditer(text):
            if pattern in (
                legacy._NATIVE_QUANTITY,
                _CALCULATED_QUANTITY,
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
        if legacy._inside_label(m, labels) or legacy._same_count_span(m, limited):
            continue
        if number in readonly_numbers:
            continue
        if not re.search(r"[A-Za-z가-힣%㎡²]", number) or number not in source_numbers:
            return "unverified_number_or_unit"
        if status != "conditional":
            return "technical_number_requires_condition"
    return None
