"""가이드: 처음 고객의 궁금증 · 시작 순서 · 서비스 · 공통 지식(계약 · 하자 · 관리사무소). 프로젝트 없이도 돈다.

- 일반 금액 · 기간은 숫자 대신 시장견적서 · 예상 공정표(계산 엔진)로 안내한다(프로젝트가 있으면 계산 상자).
- 답: 정책 글 → 서비스 카드 · 공통 카드(질문에 나온 공종 카드까지만) → 조각 문장 → 모름 + 단계별 다음 할 일.
"""

import re

from app.agent.v3 import context, templates
from app.agent.v3.answer import (
    AFTER,
    DATE_ONLY,
    KB,
    ORDER,
    Part,
    Task,
    calc_box,
    drop_promise,
    knowledge,
    plan_box,
    plan_order,
    plan_range,
)
from app.agent.v3.schemas import UiCard

GENERAL_PRICE = (
    "금액은 집마다 달라서 숫자 하나로 말하기 어려워요. "
    "기본 정보를 넣어 주시면 이 집 조건으로 시장견적서를 바로 계산해 드릴게요."
)
# 서비스 흐름을 묻는 말. 못 찾았으면 관리사무소 · 1372 대신 지금 할 일을 알린다
FLOW = re.compile(r"실측|일정|날짜|공정표|견적|업체")
BUDGET = re.compile(r"예산")


def run(task: Task, kb: KB) -> Part:
    part = Part(route="guide", trade="common")
    f = task.facts
    flags = set(task.policy)
    lines: list[str] = []
    # 예산을 물으면 메모의 예산 줄을 먼저 보이고 시장견적서와 견준다
    head = f"{context.NOTE_KO['budget']}:"
    budget = [x for x in task.brief if x.startswith(head)] if BUDGET.search(task.text) else []
    if "price" in flags:
        lines += budget
        if f and f.standard and budget:
            lines.append(templates.BUDGET_COMPARE)
            box = calc_box("standard.total", f)
            if box:
                part.calc.append(box)
        elif f and f.standard:
            lines.append(templates.PRICE_DEEP[f.standard.basis])
            box = calc_box("standard.total", f)
            if box:
                part.calc.append(box)
        else:
            lines.append(GENERAL_PRICE)
    when: list[str] = []  # 공정표 날짜 글(공정표가 없으면 기본 정보 안내)
    if "period" in flags:
        if f and f.plan:
            when = plan_range(f)
            box = calc_box("plan.range", f)
            if box:
                part.calc.append(box)
        else:
            when = [templates.PERIOD_NO_PROJECT]
        lines += when
    if "vendor_reco" in flags:
        lines.append(templates.VENDOR_RECO)
    if "brand_reco" in flags:
        lines.append(templates.BRAND_RECO)
    if "defect_judgement" in flags:
        lines.append(templates.DEFECT)
    if "legal_case" in flags:
        lines.append(templates.OUT["legal"])
    if "my_house" in flags and not ({"price", "period"} & flags):
        lines.append(templates.MY_HOUSE)
    order = plan_order(f) if ORDER.search(task.text) and "price" not in flags else []
    if order and f and f.plan:
        lines = [*order, *(x for x in plan_range(f) if x not in lines), *lines]
        part.calc += [plan_box(b) for b in sorted(f.plan.blocks, key=lambda b: b.start)[:8]]
    if lines:
        part.add(templates.section(lines, route="guide"), "\n".join([*lines, templates.ALLOWED]))
    if order:
        how = "plan"  # 공종 하나의 작업 순서 카드는 붙이지 않는다
    elif (
        when
        and len(lines) == len(when)
        and DATE_ONLY.search(task.text)
        and not AFTER.search(task.text)
    ):
        how = "plan"  # 하자담보 '기간' 같은 자료 검색 글은 붙이지 않는다
    else:
        how = knowledge(
            part, kb, task.text, trade="common", route="guide", facts=f, policy=task.policy,
            named=tuple(task.trades),
        )  # fmt: skip
    if how == "unknown" and lines:
        # 정해 둔 글로 이미 답했다. 공통 확인처(관리사무소 · 1372) 꼬리는 금액 답에 어긋나 뺀다
        part.unknown = []
        drop_promise(part)
    elif how == "unknown" and FLOW.search(task.text):
        now = templates.NOW.get(f.stage, "") if f else templates.NOW_NO_PROJECT
        part.unknown = [templates.UNKNOWN, now] if now else [templates.UNKNOWN]
    nxt = templates.NEXT.get(f.stage, []) if f else templates.NO_PROJECT_NEXT
    if nxt:
        part.cards.append(UiCard(kind="next_step", choices=list(nxt)))
    return part
