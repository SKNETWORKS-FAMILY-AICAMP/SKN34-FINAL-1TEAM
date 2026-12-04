"""견적 설명: 계산 엔진이 낸 시장견적서 줄 · 가견적 차이 · 실측 견적서 비교를 정해 둔 글 + 계산 상자로 풀이한다.

금액을 만들지 않는다. 상자에 옮기는 값은 ProjectFacts(계산 엔진 결과) 그대로다.
업체 파일 · 메모 글은 풀이에 넣지 않는다(데이터 칸만). '파일을 열어 보세요 · 채팅으로 물어보세요'로 넘긴다.
"""

import re

from app.agent.v3 import templates
from app.agent.v3.answer import (
    KB,
    TOTAL_Q,
    WHOLE_Q,
    Part,
    Task,
    calc_box,
    knowledge,
    line_box,
    own_total,
    trade_name,
    use_card,
)
from app.agent.v3.schemas import CalcBox, Choice, StandardLineFact, UiCard
from app.agent.v3.trades import BY_CODE, trades_in
from app.knowledge import bm25
from app.knowledge.suggest import COMMON

ESTIMATE_Q = re.compile(
    r"가견적|업체\s*(?:견적|금액)이?\s*(?:왜|달라|차이)|업체마다|업체끼리|어디가\s*(?:비싸|싸)"
)
VENDOR_QUOTE_Q = re.compile(
    r"실측\s*견적서?|받은\s*견적서|견적서\s*(?:두|세|2|3)\s*(?:곳|장|개)|비교"
)
STANDARD_TOTAL_Q = re.compile(
    r"(?:표준\s*)?견적(?:서)?(?:의|에\s*(?:적힌|나온))?\s*"
    r"(?:총\s*(?:액|금액|비용)|전체\s*(?:금액|비용)|합계)"
    r"(?:[이가은는을를]|요)?(?:\s*[?？.!]?\s*$|\s*(?:얼마|알려|보여|확인해))"
)
VAT_Q = re.compile(r"부가세|공급가|VAT", re.IGNORECASE)
# 가리키는 말만 있고 무엇을 묻는지 이름이 없으면 되묻는다(이어진 말은 LLM 사용일 때 문맥 해석이 먼저 풀어 씀)
POINTER_Q = re.compile(r"(?<!\S)(?:[이그저](?:거|건|게|걸|것)|여기|[이그저]\s*(?:금액|부분))")
LINE_POINTER_Q = re.compile(r"(?<!\S)[이그저]\s*(?:줄|항목|칸)")
ASK_QUOTE_TARGET = "시장견적서 전체 금액과 개별 항목 중 어떤 부분을 확인하고 싶으세요?"
ASK_QUOTE_LINE = "견적서의 어떤 항목인지 이름을 조금 더 알려 주세요."
FLOOR_Q = re.compile(r"바닥|마루|장판|데코타일")
FLOOR_QUOTE_CARD = "floor.price.quote-check"
# 줄 이름에 없는 말 → 줄 이름 낱말 (화면 말 그대로)
ALIAS = {
    "뜯": "철거",
    "떼": "철거",
    "벽지값": "벽지",
    "밑지": "초배지",
    "빠데": "퍼티",
    "인건비": "시공",
    "품삯": "시공",
}


def _words(t: str) -> set[str]:
    return {g for g in bm25.grams(t) if len(g) == 2 and g not in COMMON}


def match_line(q: str, lines: list[StandardLineFact]) -> StandardLineFact | None:
    for k, v in ALIAS.items():
        if k in q:
            q = f"{q} {v}"
    qw = _words(q)
    best: tuple[float, StandardLineFact] | None = None
    for ln in lines:
        nw = _words(ln.name)
        if not nw:
            continue
        s = len(qw & nw) / len(nw)
        if s > 0 and (best is None or s > best[0]):
            best = (s, ln)
    return best[1] if best and best[0] >= 0.3 else None


# 바꾸거나 뺀 뒤의 합계를 묻는 말은 공종 합계 하나로 답하지 않는다
CHANGE_Q = re.compile(r"바꾸|바꿔|빼면|빼고|줄어|늘어|차이|대신")


def _trade_totals(task: Task, q: str) -> tuple[list, list[str], bool]:
    """질문에 든 공종의 시장견적서 합계 · 견적서에 없는 공종 · 전체 합계로 답할지.
    공종이 하나뿐인 견적서면 전체 합계로 답한다."""
    st = task.facts.standard if task.facts else None
    if st is None or not st.trades or not TOTAL_Q.search(q) or CHANGE_Q.search(q):
        return [], [], False
    have = {t.trade for t in st.trades}
    named = [c for c in trades_in(q) if c in BY_CODE]
    missing = [c for c in named if c not in have]
    if len(st.trades) < 2:
        return [], missing, any(c in have for c in named)
    return [t for c in named if (t := own_total(task.facts, c)) is not None], missing, False


def _ask_target(q: str) -> str:
    """줄 · 공종 · 합계 · 부가세 · 견적서 이름 없이 가리키는 말만 있으면 되물을 말."""
    if TOTAL_Q.search(q) or WHOLE_Q.search(q) or VAT_Q.search(q) or trades_in(q) or "견적서" in q:
        return ""
    if LINE_POINTER_Q.search(q):
        return ASK_QUOTE_LINE
    return ASK_QUOTE_TARGET if POINTER_Q.search(q) else ""


def run(task: Task, kb: KB) -> Part:
    part = Part(route="quote_explanation")
    f = task.facts
    q = task.text
    if f is None or f.standard is None:
        part.add(
            templates.section([templates.NO_STANDARD], route="quote_explanation"),
            templates.NO_STANDARD,
        )
        part.cards.append(UiCard(kind="next_step", choices=list(templates.NO_PROJECT_NEXT)))
        return part
    st = f.standard
    lines: list[str] = []
    allowed: list[str] = []
    trade = task.trades[0] if task.trades else None
    floor_check = None  # 바닥 실측 견적서 비교일 때 본답 뒤에 붙일 카드
    if ESTIMATE_Q.search(q) and f.estimates:
        lines.append(templates.ESTIMATE_GAP)
        for e in f.estimates[:3]:
            pct = e.vs_standard
            note = (
                "" if pct is None else f"표준보다 {abs(pct)}% {'많아요' if pct >= 0 else '적어요'}"
            )
            part.calc.append(
                CalcBox(
                    label=f"{e.vendor} 가견적", ref="estimates.total", amount=e.total, note=note
                )
            )
            up = sorted((x for x in e.lines if x.diff > 0), key=lambda x: -x.diff)[:2]
            if up:
                lines.append(
                    templates.ESTIMATE_GAP_TOP.format(
                        vendor=templates.josa(e.vendor, "은", "는"),
                        lines=" · ".join(x.name for x in up),
                    )
                )
                part.calc.extend(
                    CalcBox(
                        label=f"{e.vendor} {x.name}",
                        ref=f"estimates.{x.key}",
                        amount=x.diff,
                        note="줄 차이",
                    )
                    for x in up
                )
            if e.separate:
                lines.append(
                    templates.ESTIMATE_SEPARATE.format(
                        vendor=templates.josa(e.vendor, "은", "는"),
                        lines=" · ".join(e.separate[:3]),
                    )
                )
            allowed.append(e.vendor)
        part.cards.append(
            UiCard(kind="next_step", choices=[Choice(text="업체 보기", action="vendors")])
        )
    elif VENDOR_QUOTE_Q.search(q) and "실측" in q:
        lines.append(templates.QUOTE_COMPARE)
        part.cards.append(
            UiCard(kind="next_step", choices=[Choice(text="실측 견적서 비교", action="quotes")])
        )
        # 바닥 견적서는 금액 비교 대신 볼 항목 카드(자재값 · 시공비 · 본드 · 철거 · 단위)를 본답 뒤에 붙여요
        if "floor" in task.trades or FLOOR_Q.search(q):
            floor_check = kb.cards.by_id.get(FLOOR_QUOTE_CARD)
    else:
        totals, missing, whole = _trade_totals(task, q)
        wants_total = bool(STANDARD_TOTAL_Q.search(q)) or whole
        ln = None if wants_total or totals or missing else match_line(q, st.lines)
        if not (wants_total or totals or missing or ln) and (ask := _ask_target(q)):
            part.add(templates.section([ask], route="quote_explanation"), ask)
            return part
        if totals:
            for t in totals:
                total = templates.won(t.total)
                name = trade_name(t, short=True)
                lines.append(templates.TRADE_TOTAL.format(trade=name, total=total))
                if box := calc_box(f"standard.trades.{t.trade}", f):
                    part.calc.append(box)
            trade = trade or totals[0].trade
        elif ln is not None:
            key = (ln.key, ln.state)
            text = templates.LINE_STATE_SPECIAL.get(key) or templates.LINE_STATE[ln.state].format(
                name=ln.name, name_eun=templates.josa(ln.name, "은", "는")
            )
            lines.append(text)
            part.calc.append(line_box(ln))
            trade = trade or ln.trade
            allowed.append(ln.name)
        elif wants_total or not missing:
            lines.append(templates.STANDARD_IS[st.basis])
            box = calc_box("standard.total", f)
            if box:
                part.calc.append(box)
        lines += [templates.NOT_IN_ESTIMATE.format(ko=BY_CODE[c].ko) for c in missing]
        if VAT_Q.search(q):
            part.calc.append(CalcBox(label="공급가", ref="standard.supply", amount=st.supply))
            part.calc.append(CalcBox(label="부가세", ref="standard.vat", amount=st.vat))
    part.add(
        templates.section(lines, route="quote_explanation", trade=trade),
        "\n".join([*lines, *allowed, templates.ALLOWED]),
    )
    # 줄 풀이에 이어 용어 · 견적 읽기 카드가 맞으면 붙인다(모름 문장은 붙이지 않음: 이미 계산으로 답함)
    how = knowledge(
        part, kb, q, trade=trade, route="quote_explanation", facts=f, allow_extract=False
    )
    if how == "unknown":
        part.unknown = []
    if floor_check is not None and not any(FLOOR_QUOTE_CARD in c for c in part.used_cards):
        use_card(part, kb, floor_check, route="quote_explanation", trade="floor", facts=f)
    return part
