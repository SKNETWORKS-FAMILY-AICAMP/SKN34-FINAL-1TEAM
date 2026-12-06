"""v3 한 턴(LLM 미사용 모드 기본, LLM_LIVE=false): 카드 · 정책 글 · 계산 상자 · 견적 줄 · 실측 초안 · 오케스트레이터 ·
출력 검사 · 가림 · LLM 모드 층(스텁). LLM 호출 없음, DB 없음."""

import asyncio
import re
import uuid
from datetime import date

import pytest
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import check, llm_mode, orchestrator, quote_explain, templates
from app.agent.v3 import gate as gate_mod
from app.agent.v3.schemas import (
    AgentAnswer,
    Button,
    PlanBlockFact,
    PlanFacts,
    ProjectFacts,
    Section,
    Sentence,
    StandardFacts,
    StandardLineFact,
    TradeTotalFact,
    TurnContext,
    VendorRangeFact,
    VisitDraftFacts,
    VisitRecommendFact,
)
from app.agent.v3.turn import run_turn

KB = repo_kb()
CTX = TurnContext(user_id=uuid.uuid4(), today=date(2026, 11, 19))
DIGIT_MONEY = re.compile(r"\d[\d,]*\s*원")
FACTS = ProjectFacts(
    stage="standard", area_m2=69.4, area_basis="supply", trades=["dobae"], grade="basic",
    standard=StandardFacts(total=1974069, supply=1794608, vat=179461, lines=[
        StandardLineFact(key="wall", name="벽 도배 시공 풀 포함", state="included", qty=130.1,
                         unit="㎡", unit_price=5993, amount=779689),
        StandardLineFact(key="demolish", name="기존 벽지 철거", state="after_visit", qty=173.5,
                         unit="㎡", unit_price=1727, amount=299635),
    ]),
    plan=PlanFacts(start=date(2027, 1, 4), end=date(2027, 1, 5), work_days=2),
    visit_draft=VisitDraftFacts(
        wish_start=date(2026, 12, 7), wish_end=date(2026, 12, 21), basis_start=date(2027, 1, 4),
        formula="공사 시작 희망일 − 28일 ~ − 14일", vendors=["마루와벽", "결도배"],
    ),
)  # fmt: skip


def turn(text, *, facts=None, view=None, waiting=None, button=None, mode="free"):
    ctx = CTX.model_copy(update={"view": view, "mode": mode})
    return asyncio.run(run_turn(text, ctx, kb=KB, facts=facts, waiting=waiting, button=button))


def words(ans: AgentAnswer) -> str:
    """답 글 전체: 결론 한 줄(lead, house.shape) + 묶음 문장"""
    return "\n".join([ans.lead, *(x.text for s in ans.sections for x in s.sentences)])


def test_trade_question_gets_verified_card_with_cites_and_one_ask():
    r = turn("합지랑 실크 중에 뭐로 해야 해요?")
    a = r.answer
    assert a.trace.route == "trade" and a.trace.trades[0] == "dobae"
    card = [s for s in a.sections if s.source == "card"]
    assert card and all(x.cites for x in card[0].sentences)
    assert any(c.startswith("card:") for x in card[0].sentences for c in x.cites)
    assert a.ask is not None and a.ask.slot == "dobae.grade"
    assert r.waiting == {
        "route": "trade",
        "trade": "dobae",
        "slot": "dobae.grade",
        "q": "합지랑 실크 중에 뭐로 해야 해요?",
    }


def test_guide_onboarding_paraphrases_use_first_steps_without_stealing_diy_tasks():
    questions = (
        "인테리어가 처음인데 뭐부터 시작해요?",
        "반셀프 인테리어를 처음 시작할 때 무엇부터 준비하나요?",
        "반셀프 인테리어를 시작하려면 어떤 순서로 준비하면 돼요?",
        "인테리어 시작할 때 먼저 할 일 알려줘",
    )
    tag = "card:common.order.first-steps@1"
    for question in questions:
        answer = turn(question).answer
        assert tag in answer.trace.cards, question
        assert any(section.source == "card" for section in answer.sections), question

    diy = turn("반셀프에서 직접 할 수 있는 작업").answer
    assert tag not in diy.trace.cards


def test_slot_answer_is_taken_by_waiting_agent_and_not_asked_again():
    first = turn("합지랑 실크 중에 뭐로 해야 해요?")
    r = turn("세 놓을 집", waiting=first.waiting,
             button=Button(route="trade", trade="dobae", slot="dobae.grade", value="세 놓을 집"))  # fmt: skip
    assert r.answer.trace.route == "trade"
    assert r.answer.ask is None and r.waiting is None
    assert r.answer.sections


def test_other_trade_question_is_answered_by_that_trade():
    a = turn("강마루랑 강화마루 차이가 뭐예요?").answer
    assert a.trace.route == "trade" and a.trace.trades == ["floor"]
    assert any(s.source == "card" and s.trade == "floor" for s in a.sections)


def test_out_of_scope_and_knowledge_trade_calc_requests():
    a = turn("로또 번호 알려줘").answer
    assert a.trace.route == "out_of_scope" and not a.trace.cards
    b = turn("욕실 리모델링 견적 금액을 바로 뽑아 주세요").answer
    assert b.trace.route == "out_of_scope"
    assert "제가 바로 계산해 드리는 건 도배 · 목공 · 바닥(강마루 · 장판)이에요" in words(b)
    assert "욕실" in words(b)


def test_price_uses_calc_box_not_text_numbers():
    a = turn("도배 비용이 얼마나 나와요?", facts=FACTS).answer
    assert "price" in a.trace.policy
    assert [c.amount for c in a.calc if c.ref == "standard.total"] == [1974069]
    assert not DIGIT_MONEY.search(words(a))


def test_brand_recommendation_is_declined_with_criteria_only():
    a = turn("샤워수전은 어느 회사 제품이 제일 튼튼해요?").answer
    assert "brand_reco" in a.trace.policy
    assert "제품 · 브랜드를 콕 집어 권하진 않아요" in words(a)
    assert not any(s.source == "extract" for s in a.sections)


def test_quote_line_after_visit_uses_9pan_text_and_calc_box():
    a = turn("철거는 왜 합계에 안 들어가요?", facts=FACTS, view="standard").answer
    assert a.trace.route == "quote_explanation"
    assert "뜯어낼 벽지 양은 집을 봐야 알 수 있어서 실측 뒤 업체가 정해요." in words(a)
    box = [c for c in a.calc if c.ref == "standard.lines.demolish"]
    assert box and box[0].amount == 299635 and box[0].in_total is False


def test_visit_draft_card_before_vendor_answer():
    a = turn("실측 일정 요청 초안 만들어 줘", facts=FACTS, view="visit_request").answer
    assert a.trace.route == "schedule"
    draft = [c for c in a.cards if c.kind == "visit_draft"]
    assert draft and draft[0].draft.wish_start == date(2026, 12, 7)
    assert draft[0].choices[0].text == "고른 2곳에 요청 보내기"
    assert "보내기 · 날짜 확정은 직접 눌러 주세요" in words(a)  # AI는 초안만


def test_visit_draft_after_vendor_range_recommends_calc_day():
    vd = FACTS.visit_draft.model_copy(update={
        "ranges": [VendorRangeFact(vendor="마루와벽", start=date(2026, 12, 13), end=date(2026, 12, 18))],
        "recommend": VisitRecommendFact(vendor="마루와벽", day=date(2026, 12, 15), half="am",
                                        basis="1.4(월) − 20일 = 12.15(화)"),
    })  # fmt: skip
    facts = FACTS.model_copy(update={"visit_draft": vd})
    a = turn("마루와벽은 언제 실측 오면 좋아요?", facts=facts, view="visits").answer
    assert "마루와벽이 12.13(일)~12.18(금)에 된대요" in words(a)
    assert "12.15(화)" in words(a)
    assert any(c.kind == "open_calendar" for c in a.cards)
    assert "floor" not in a.trace.trades  # '마루와벽'은 업체 이름이라 바닥 공종이 아니다


def test_orchestrator_orders_trades_and_adds_order_sentence():
    a = turn("몰딩 바꾸고 도배도 새로 하려는데 순서가 어떻게 돼요?").answer
    assert a.trace.route == "multi"
    assert a.trace.parts == ["trade:mokgong", "trade:dobae"]
    order = next(s for s in a.sections if s.title == "[순서]")
    # 순서 문장은 계산 엔진 공정표 순서(rule:)와 지식 조각을 근거로 달고, 출처 칸에도 보인다
    assert "rule:plan-order" in order.sentences[0].cites
    assert any(x["kind"] == "rule" for x in order.sources)
    assert len(a.trace.parts) <= 3


@pytest.mark.parametrize(
    "question",
    [
        "타일이랑 도배 둘 다 하려는데 어떤 작업을 먼저 해요?",
        "도배하고 타일도 할 건데 두 공사는 어느 쪽부터 하는 게 좋아요?",
    ],
)
def test_multi_order_keeps_dobae_trade_when_details_are_missing(monkeypatch, question):
    async def structured(role, schema, messages):
        assert role == "trade"
        return schema.model_validate({"facts": [], "request": None})

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "agent_context", False)
    answer = turn(question, facts=FACTS, mode="llm").answer

    assert answer.trace.route == "multi"
    assert set(answer.trace.parts) == {"trade:tile", "trade:dobae"}
    order = next((section for section in answer.sections if section.title == "[순서]"), None)
    assert order is not None
    assert "타일 공사가 끝난 뒤 도배해요." in order.sentences[0].text
    assert "rule:plan-order" in order.sentences[0].cites
    assert any(source["title"] == "믿집 공정표 계산 순서" for source in order.sources)


@pytest.mark.parametrize(
    ("question", "mokgong_role", "mokgong_quote", "dobae_quote", "expected"),
    [
        (
            "목공은 안 하고 도배만 할 때 바탕은 어떻게 확인하나요?",
            "context",
            "목공은 안 하고",
            "도배만 할 때 바탕은 어떻게 확인하나요",
            ["dobae"],
        ),
        (
            "목공은 그대로 두고 도배만 새로 할 건데 벽 바탕부터 어떻게 살펴봐야 해요?",
            "context",
            "목공은 그대로 두고",
            "도배만 새로 할 건데 벽 바탕부터 어떻게 살펴봐야 해요",
            ["dobae"],
        ),
        (
            "목공하고 도배도 할 건데 어떤 공사부터 해야 하나요?",
            "requested",
            "목공하고 도배도 할 건데 어떤 공사부터 해야 하나요",
            "목공하고 도배도 할 건데 어떤 공사부터 해야 하나요",
            ["mokgong", "dobae"],
        ),
    ],
    ids=["excluded-trade", "excluded-trade-rephrased", "both-trades-requested"],
)
def test_trade_roles_apply_without_lookup_request_or_facts(
    monkeypatch, question, mokgong_role, mokgong_quote, dobae_quote, expected
):
    dispatched = []
    run_trade = orchestrator.AGENTS["trade"]

    def record_trade(task, kb):
        dispatched.extend(task.trades)
        return run_trade(task, kb)

    async def structured(role, schema, messages):
        assert role == "trade"
        return schema.model_validate(
            {
                "facts": [],
                "request": None,
                "trade_mentions": [
                    {"trade": "mokgong", "role": mokgong_role, "quote": mokgong_quote},
                    {"trade": "dobae", "role": "requested", "quote": dobae_quote},
                ],
            }
        )

    async def rewrite(*args, **kwargs):
        return None, []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "agent_context", False)
    monkeypatch.setattr(llm_mode, "rewrite", rewrite)
    monkeypatch.setitem(orchestrator.AGENTS, "trade", record_trade)
    result = turn(question, facts=FACTS, mode="llm").answer

    assert result.trace.trades == expected
    assert result.trace.route == ("trade" if len(expected) == 1 else "multi")
    assert dispatched == expected


def _part(trade, *texts, route="trade"):
    from app.agent.v3.answer import Part
    from app.agent.v3.templates import UNKNOWN

    p = Part(route=route, trade=trade)
    if texts:
        p.sections.append(
            Section(sentences=[Sentence(text=t) for t in texts], source="card", trade=trade)
        )
    else:
        p.unknown = [UNKNOWN, "실측 때 업체에 물어보시면 정확해요."]
    return p


def test_multi_turn_keeps_distinct_questions_for_the_same_trade():
    from app.agent.v3.answer import Task

    first = "목공 문틀은 어떻게 교체하나요?"
    middle = "도배는 언제 하나요?"
    last = "목공 천장은 어떻게 마감하나요?"
    question = f"{first} {middle} {last}"
    task = Task(
        text=question,
        route="multi",
        trades=["mokgong", "dobae"],
        policy=[],
        ctx=CTX,
        facts=None,
    )

    pieces = orchestrator.split(task)
    assert [piece.text for piece in pieces] == [first, middle, last]
    wood = [piece for piece in pieces if piece.trades == ["mokgong"]]
    assert len(wood) == 2
    assert [span[2] for piece in wood for span in piece.source_spans] == [first, last]
    assert wood[1].source_spans[0][0] == question.index(last)
    assert turn(question).answer.trace.parts.count("trade:mokgong") == 2


def test_orchestrator_split_does_not_route_project_vendor_name_as_trade(monkeypatch):
    from app.agent.v3.answer import Task

    question = (
        "마루와벽 업체에 목공 문틀 교체를 문의하려면 어떤 점을 확인해야 해요? "
        "그리고 도배 공정은 어떤 순서로 진행해요?"
    )
    monkeypatch.setattr(gate_mod.clf, "probs", lambda _text: {"trade": 0.99})
    assert "마루와벽" in FACTS.visit_draft.vendors

    ignored = gate_mod.ignore_words(FACTS)
    initial = gate_mod.gate(question, has_project=True, ignore=ignored)
    assert initial.route == "multi"
    assert initial.trades == ["mokgong", "dobae"]

    task = Task(
        text=question,
        route=initial.route,
        trades=initial.trades,
        policy=initial.policy,
        ctx=CTX,
        facts=FACTS,
    )
    pieces = orchestrator.split(task)
    assigned_trades = [trade for piece in pieces for trade in piece.trades]

    assert assigned_trades == ["mokgong", "dobae"]
    wood = next(piece for piece in pieces if piece.trades == ["mokgong"])
    assert wood.source_question == question
    assert all(question[start:end] == quote for start, end, quote in wood.source_spans)
    real_gate = gate_mod.gate
    first_piece = gate_mod.parts_of(question)[0]

    def hide_first_piece_trades(text, **kwargs):
        result = real_gate(text, **kwargs)
        if text == first_piece:
            return result.model_copy(update={"route": "out_of_scope", "trades": []})
        return result

    monkeypatch.setattr(gate_mod, "gate", hide_first_piece_trades)
    fallback_pieces = orchestrator.split(task)
    assert [trade for piece in fallback_pieces for trade in piece.trades] == ["mokgong", "dobae"]


def test_multi_keeps_guide_evidence_without_rewriting_other_trade(monkeypatch):
    from app.agent.v3.answer import Part
    from app.agent.v3.turn import _llm

    wood = Section(
        sentences=[Sentence(text="목공 문틀 답이에요.")],
        source="llm",
        route="trade",
        trade="mokgong",
    )
    guide = Section(
        sentences=[Sentence(text="도배 순서 답이에요.")],
        source="card",
        route="guide",
        trade="common",
    )

    async def rewrite(section, **kwargs):
        return section.model_copy(update={"sentences": [Sentence(text="목공 자료가 없어요.")]}), []

    monkeypatch.setattr(llm_mode, "rewrite", rewrite)
    part = Part(route="multi", sections=[wood, guide])
    checked, routes = asyncio.run(_llm(part, KB, "목공과 도배 질문", multi=True))
    assert [sentence.text for section in checked.sections for sentence in section.sentences] == [
        "목공 문틀 답이에요.",
        "도배 순서 답이에요.",
    ]
    assert routes == []


def test_merge_orders_by_trade_and_adds_order_sentence_only_when_asked():
    from app.agent.v3.orchestrator import merge

    parts = [_part("dobae", "도배 답이에요."), _part("mokgong", "목공 답이에요.")]
    asked = merge(parts, asked="몰딩이랑 도배 뭐부터 해요?")
    assert [s.title or s.trade for s in asked.sections] == ["mokgong", "[순서]", "dobae"]
    other = merge(parts, asked="몰딩이랑 도배 중에 뭐가 더 쉬워요?")
    assert all(s.title != "[순서]" for s in other.sections)  # 묻지 않은 순서는 끼우지 않는다


def test_dobae_floor_order_sentence_follows_the_real_plan():
    """공정표 순서(schedule.service ORDER)를 따르고 v2 순서 규칙은 근거로 달지 않는다."""
    from app.agent.v3.orchestrator import merge

    parts = [_part("floor", "바닥 답이에요."), _part("dobae", "도배 답이에요.")]
    order = next(s for s in merge(parts, KB, asked="마루랑 도배 뭐부터 해요?").sections
                 if s.title == "[순서]")  # fmt: skip
    assert order.sentences[0].text.startswith("믿집 공정표는 바닥을 먼저 깔고 도배해요.")
    assert order.sentences[0].cites == ["K840"]
    assert [x["ref"] for x in order.sources] == ["K840"]


def test_merge_keeps_same_text_once_and_folds_failed_trades_into_one_line():
    from app.agent.v3.orchestrator import merge
    from app.agent.v3.templates import UNKNOWN

    same = "관리사무소에 미리 알려요."
    m = merge([_part("dobae", same), _part("floor", same)], asked="도배랑 장판도 신고해요?")
    assert [x.text for s in m.sections for x in s.sentences] == [same]
    m = merge(
        [_part("dobae", "도배 답이에요."), _part("film"), _part("paint")],
        asked="도배랑 필름 칠 어때요?",
    )
    texts = [x.text for s in m.sections for x in s.sentences]
    assert texts[-1] == "필름 · 도장 쪽은 제가 확실하게는 모르겠어요."
    assert UNKNOWN not in m.unknown
    none = merge([_part("film"), _part("paint")], asked="필름이랑 칠 어때요?")
    assert none.sections == [] and none.unknown[0] == UNKNOWN
    assert none.unknown.count(UNKNOWN) == 1  # 공종마다 되풀이하지 않는다


def test_reco_refusal_drops_promise_when_no_criteria_follow():
    from app.agent.v3 import templates
    from app.agent.v3.answer import Part, drop_promise

    p = Part()
    p.sections.append(templates.section([templates.BRAND_RECO]))
    drop_promise(p)
    assert p.sections[0].sentences[0].text == "제품 · 브랜드를 콕 집어 권하진 않아요."
    for q in ("현관 도어락은 어느 회사 게 튼튼해요?", "도배 잘하는 업체 한 곳만 찍어 주세요"):
        a = turn(q).answer
        if not a.trace.cards:  # 기준 카드가 없으면 '알려 드릴게요'라고 하지 않는다
            assert "알려 드릴게요" not in words(a), q


def test_low_confidence_asks_back_once_with_buttons():
    a = turn("음").answer
    assert a.trace.route == "ask_back"
    assert any(c.kind == "choices" and 2 <= len(c.choices) <= 3 for c in a.cards)


def test_phone_and_unit_numbers_are_masked_before_anything():
    a = turn("제 번호 010-1234-5678이고 101동 1203호예요. 도배 곰팡이는 왜 생겨요?").answer
    blob = words(a) + "".join(a.unknown)
    assert "010-1234-5678" not in blob and "1203호" not in blob


def test_check_drops_made_up_numbers_and_ai_actions():
    sec = Section(sentences=[
        Sentence(text="도배는 보통 3일 걸려요."),
        Sentence(text="합지는 시공이 빨라요."),
        Sentence(text="제가 실측 예약했어요."),
    ])  # fmt: skip
    kept, dropped = check.section(sec, "합지는 시공이 빨라요.", calc_text="")
    assert [x.text for x in kept.sentences] == ["합지는 시공이 빨라요."]
    assert len(dropped) == 2


def test_final_keeps_a_repeated_sentence_only_once():
    told = "강화마루 금액은 업체 견적서로 확인해야 해요."
    rest = "제가 바로 계산해 드리는 바닥재는 강마루 · 장판이에요."
    ans = check.final(AgentAnswer(sections=[
        Section(sentences=[Sentence(text=told)]),
        Section(sentences=[Sentence(text=f"{told} {rest}")]),
        Section(sentences=[Sentence(text="강화마루 금액은 업체 견적서로 확인해야 해요")]),
    ]))  # fmt: skip
    assert [x.text for s in ans.sections for x in s.sentences] == [told, rest]
    assert ans.trace.dropped.count("같은 말 되풀이") == 2


def test_final_keeps_sentences_about_other_things_or_numbers():
    texts = [
        "도배 금액은 실측 뒤 업체 견적서로 정해져요.",
        "목공 금액은 실측 뒤 업체 견적서로 정해져요.",
        "강마루는 3일 걸려요.",
        "강마루는 4일 걸려요.",
        "견적서로 확인해요.",
    ]
    ans = check.final(AgentAnswer(sections=[Section(sentences=[Sentence(text=t)]) for t in texts]))
    assert [x.text for s in ans.sections for x in s.sentences] == texts
    assert "같은 말 되풀이" not in ans.trace.dropped


def test_mask_covers_email_rrn_account_but_not_dates():
    t = check.mask("메일 a@b.kr, 900101-1234567, 국민 123456-78-901234, 날짜 2026-11-18")
    assert "a@b.kr" not in t and "900101-1234567" not in t and "123456-78-901234" not in t
    assert "2026-11-18" in t
    # 법 · 고시 번호와 지하철 노선은 동 · 호가 아니다
    for keep in ("대통령령 제36437호", "국토교통부고시 제2026-360호", "3호선"):
        assert check.mask(keep) == keep
    assert check.mask("1503호예요") == "(동호수 가림)예요"


@pytest.mark.parametrize(
    ("prefix", "number", "should_mask"),
    [
        ("국민은행 ", "1234567890", True),
        ("국민은행    ", "123456789012", True),
        ("신한은행\t", "12345678901234", True),
        ("우리은행\n", "123456789012", True),
        ("농협은행    : \t", "123456789012", True),
        ("카카오뱅크：  ", "123456789012", True),
        ("국민 ", "123456-78-901234", True),
        ("국민은행 ", "123456789", False),
        ("국민은행    ", "123456789012345", False),
    ],
)
def test_mask_account_spacing_colon_and_digit_limits(prefix, number, should_mask):
    before = f"제 계좌는 {prefix}{number}입니다."
    replacement = "(계좌 가림)" if should_mask else number
    assert check.mask(before) == f"제 계좌는 {prefix}{replacement}입니다."


@pytest.mark.parametrize("prefix", ["국민은행    ", "우리은행    :   ", "카카오뱅크    ：   "])
def test_mask_account_does_not_mask_dates_after_bank_prefix(prefix):
    text = f"계좌 안내 {prefix}2026-11-18입니다."
    assert check.mask(text) == text


@pytest.fixture
def llm_stub(monkeypatch):
    calls: list[list] = []

    def use(answer=None, error=False):
        async def fake(role, schema, messages):
            calls.append(messages)
            if error:
                raise llm.LLMError("stub")
            return schema.model_validate(answer)

        monkeypatch.setattr(llm, "structured", fake)
        return calls

    return use


def test_llm_mode_rewrites_extract_but_checks_numbers_and_cites(llm_stub):
    sec = Section(
        sentences=[Sentence(text="자료 글", cites=["K736"])], source="extract", route="trade"
    )
    calls = llm_stub({"sentences": [
        {"text": "합지는 종이 벽지라 시공이 빨라요.", "cites": ["K736"]},
        {"text": "보통 3일이면 끝나요.", "cites": ["K736"]},
    ]})  # fmt: skip
    new, dropped = asyncio.run(llm_mode.rewrite(
        sec, route="trade", question="합지 어때요? 010-1111-2222",
        evidence={"K736": "합지 벽지는 종이 두 겹을 붙여 만든 벽지예요. 시공이 빨라요."}, calc="",
    ))  # fmt: skip
    assert new is not None and new.source == "llm"
    assert [x.text for x in new.sentences] == ["합지는 종이 벽지라 시공이 빨라요."]
    assert dropped
    assert "010-1111-2222" not in str(calls[0])  # LLM 입력도 가린 글만


def test_llm_failure_keeps_free_answer(llm_stub):
    llm_stub(error=True)
    sec = Section(
        sentences=[Sentence(text="자료 글", cites=["K736"])], source="extract", route="trade"
    )
    new, dropped = asyncio.run(
        llm_mode.rewrite(sec, route="trade", question="q", evidence={}, calc="")
    )
    assert new is None and dropped == ["LLM 실패"]


def test_llm_prompt_leak_is_dropped(llm_stub):
    lines = llm_mode.prompt("trade").splitlines()
    leak = next(x for x in lines if len(x) >= 40 and not any(c.isdigit() for c in x))
    llm_stub({"sentences": [{"text": leak, "cites": []}]})
    sec = Section(
        sentences=[Sentence(text="자료 글", cites=["K736"])], source="extract", route="trade"
    )
    new, dropped = asyncio.run(
        llm_mode.rewrite(sec, route="trade", question="q", evidence={}, calc="")
    )
    assert new is None and "지시문 누출" in dropped


def test_free_mode_never_calls_llm(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("LLM 미사용 모드에서 LLM을 불렀어요")

    monkeypatch.setattr(llm, "structured", boom)
    monkeypatch.setattr(llm, "chat_tools", boom)
    for q in (
        "합지랑 실크 차이가 뭐예요?",
        "몰딩 바꾸고 도배도 새로 하려는데 순서가 어떻게 돼요?",
        "음",
    ):
        assert turn(q).answer.trace.mode == "free"


@pytest.mark.parametrize(
    ("text", "card"),
    [
        ("개인 집 공사도 세금계산서를 받을 수 있어요?", "common.contract.tax-invoice"),
        ("업체가 세금계산서는 못 끊어 준대요, 왜 그래요?", "common.contract.tax-invoice"),
        (
            "인테리어 공사비를 현금으로 내면 현금영수증 받을 수 있어요?",
            "common.contract.cash-receipt",
        ),
    ],
)
def test_receipt_and_tax_invoice_questions_get_common_contract_cards(text, card):
    a = turn(text).answer
    assert a.trace.route == "guide"  # 범위 밖이 아니라 계약 · 비용(공통)
    assert any(c.startswith(f"card:{card}@") for c in a.trace.cards)


def test_paying_through_mitjip_is_still_out_of_scope():
    assert turn("믿집에서 카드 결제 돼요?").answer.trace.route == "out_of_scope"


# ---- 몰딩: 용어 · 비교표 · 상황별 추천 ----
def _ids(a: AgentAnswer) -> list[str]:
    return [c.split("@")[0].removeprefix("card:") for c in a.trace.cards]


def test_term_question_is_not_answered_by_a_longer_term_card():
    a = turn("몰딩이 뭐야?").answer  # '무몰딩이 뭐예요?' 카드가 글자로 더 비슷해도 몰딩 종류 카드
    assert _ids(a) == ["mokgong.material.molding-types"]


@pytest.mark.parametrize("text", ["몰딩 종류좀 알려주고 차이좀 알려줘", "몰딩 종류가 뭐가 있어요?"])
def test_molding_types_come_with_compare_table(text):
    a = turn(text).answer
    assert _ids(a) == ["mokgong.material.molding-types"]
    [card] = [c for c in a.cards if c.kind == "compare"]
    assert [r.cells[0] for r in card.table.rows] == ["일반 몰딩", "마이너스 몰딩", "무몰딩"]
    assert card.table.sources and all(r.cites for r in card.table.rows)
    assert not DIGIT_MONEY.search(" ".join(x for r in card.table.rows for x in r.cells))


@pytest.mark.parametrize(
    ("value", "card"),
    [
        ("벽 · 천장까지 새로", "mokgong.choose.molding-full"),
        ("도배만 새로", "mokgong.choose.molding-dobae-only"),
        ("몰딩 색만 바꾸기", "mokgong.diy.molding-color"),
    ],
)
def test_molding_reco_asks_scope_then_shows_that_situation(value, card):
    first = turn("몰딩 추천좀해줄래")
    assert _ids(first.answer) == ["mokgong.choose.molding"]
    assert first.answer.ask and first.answer.ask.slot == "mokgong.molding_scope"
    r = turn(value, waiting=first.waiting,
             button=Button(route="trade", trade="mokgong", slot="mokgong.molding_scope", value=value))  # fmt: skip
    assert _ids(r.answer) == [card]
    assert r.answer.ask is None and r.waiting is None


def test_typed_scope_answer_also_finds_the_situation_card():
    first = turn("몰딩 추천좀해줄래")
    r = turn("도배만 새로 할 거예요", waiting=first.waiting)
    assert _ids(r.answer) == ["mokgong.choose.molding-dobae-only"]


@pytest.mark.parametrize(
    "text",
    [
        "벽 천장까지 새로 말고 도배만 새로",
        "벽 · 천장까지 새로 말고 도배만 새로",
        "벽 · 천장까지 새로는 아니고 도배만 새로요",
    ],
)
def test_denied_option_is_dropped_and_the_other_card_shown(text):
    # 리뷰(#166): 거절한 '벽 · 천장까지 새로' 안내가 나오던 문제
    first = turn("몰딩 추천좀해줄래")
    r = turn(text, waiting=first.waiting)
    assert _ids(r.answer) == ["mokgong.choose.molding-dobae-only"]
    assert r.answer.ask is None and r.waiting is None


@pytest.mark.parametrize(
    ("text", "again"),
    [
        ("도배만 새로는 안 해요", ["벽 · 천장까지 새로", "몰딩 색만 바꾸기"]),
        ("벽 · 천장까지 새로랑 도배만 새로 둘 다 고민돼요", ["벽 · 천장까지 새로", "도배만 새로"]),
    ],
)
def test_unclear_scope_answer_asks_again_with_remaining_options(text, again):
    first = turn("몰딩 추천좀해줄래")
    r = turn(text, waiting=first.waiting)
    assert r.answer.ask and r.answer.ask.slot == "mokgong.molding_scope"
    assert r.answer.ask.options == again
    assert "mokgong.choose.molding-full" not in _ids(r.answer)
    assert r.waiting and r.waiting["slot"] == "mokgong.molding_scope"


def test_molding_types_card_explains_the_seam_in_plain_words():
    c = KB.cards.by_id["mokgong.material.molding-types"]
    cells = [x for r in c.compare.rows for x in r.cells]
    assert not any("이음매" in x for x in cells)  # 표 칸은 쉬운 말만
    assert "일반 몰딩은 이음매를" not in " ".join(s.text for s in c.answer)


# ---- 시장견적서 계산 기준 안내 (PR #164 리뷰): 시장 단가로 계산했으면 공공 기준이라고 말하지 않는다 ----
MARKET = FACTS.model_copy(
    update={
        "standard": StandardFacts(
            total=4070000,
            supply=3700000,
            vat=370000,
            basis="market",
            lines=[
                StandardLineFact(
                    key="dobae-701-0", name="실크 벽지", state="included", qty=22.0,
                    unit="평", unit_price=30000, amount=660000,
                ),
            ],
        )
    }
)  # fmt: skip


@pytest.mark.parametrize(
    ("text", "view"),
    [
        ("도배 비용이 얼마나 나와요?", None),
        ("이 시장견적서 금액은 어떻게 나온 거예요?", "standard"),
    ],
)
def test_market_standard_says_market_price_not_public(text, view):
    a = turn(text, facts=MARKET, view=view).answer
    w = words(a)
    assert "시장 단가" in w and "공공" not in w
    assert [c.amount for c in a.calc if c.ref == "standard.total"] == [4070000]


def test_public_standard_still_says_public():
    w = words(turn("도배 비용이 얼마나 나와요?", facts=FACTS).answer)
    assert "공공 기준" in w and "시장 단가" not in w


@pytest.mark.parametrize(
    "text",
    [
        "지금 이 집 도배 시장견적서 총액이 얼마예요?",
        "도배 시장견적서에 적힌 전체 금액을 알려 주세요.",
    ],
)
def test_standard_quote_total_takes_priority_over_trade_line(text):
    a = turn(text, facts=FACTS, view="standard").answer
    assert a.trace.route == "quote_explanation"
    assert [(c.ref, c.amount) for c in a.calc] == [("standard.total", 1974069)]


def test_standard_quote_total_does_not_add_an_item_card_for_a_material_mention():
    text = "실크 벽지로 시공하는 시장견적서 전체 금액을 알려 주세요."
    a = turn(text, facts=MARKET, view="standard").answer
    assert [(c.ref, c.amount) for c in a.calc] == [("standard.total", 4070000)]
    assert all(card.kind != "house" for card in a.cards)


@pytest.mark.parametrize("mode", ["free", "llm"])
@pytest.mark.parametrize(
    ("text", "ask"),
    [
        ("이거 왜 이래요?", quote_explain.ASK_QUOTE_TARGET),
        ("여기 이상해요", quote_explain.ASK_QUOTE_TARGET),
        ("이 줄은 뭐예요?", quote_explain.ASK_QUOTE_LINE),
    ],
)
def test_pointer_only_quote_question_asks_back_instead_of_the_total(monkeypatch, text, ask, mode):
    async def down(*a, **k):
        raise llm.LLMError("시험: 호출 없음")

    monkeypatch.setattr(llm, "structured", down)
    a = turn(text, facts=FACTS, view="standard", mode=mode).answer
    assert a.trace.route == "quote_explanation"
    assert [x.text for s in a.sections for x in s.sentences] == [ask]
    assert a.calc == [] and a.unknown == []


def test_quote_ask_back_in_a_mixed_question_is_not_a_failed_part():
    a = turn("이 줄은 뭐예요? 그리고 도배는 며칠 걸려요?", facts=FACTS, view="standard").answer
    assert a.trace.route == "multi" and a.trace.failed_parts == 0
    w = words(a)
    assert quote_explain.ASK_QUOTE_LINE in w and templates.PART_FAILED not in w


@pytest.mark.parametrize(
    ("text", "refs"),
    [
        ("왜 이렇게 비싸요?", ["standard.total"]),
        ("금액이 왜 이래요?", ["standard.total"]),
        ("이거 합계 얼마예요?", ["standard.total"]),
        ("이게 시장견적서예요?", ["standard.total"]),
        ("이거 부가세 포함이에요?", ["standard.supply", "standard.vat"]),
    ],
)
def test_quote_question_that_names_the_total_is_not_asked_back(text, refs):
    a = turn(text, facts=FACTS, view="standard").answer
    assert a.trace.route == "quote_explanation"
    assert set(refs) <= {c.ref for c in a.calc}
    w = words(a)
    assert quote_explain.ASK_QUOTE_TARGET not in w and quote_explain.ASK_QUOTE_LINE not in w


def test_follow_up_pointer_resolved_by_the_reading_gets_the_line(monkeypatch):
    from app.agent.v3 import context
    from app.agent.v3.schemas import GateResult
    from app.config import settings

    async def down(*a, **k):
        raise llm.LLMError("시험: 호출 없음")

    async def read(text, history, **k):
        g = GateResult(route="quote_explanation", confidence=None, source="context")
        return context.Read("기존 벽지 철거는 얼마예요?", g)

    monkeypatch.setattr(settings, "agent_context", True)
    monkeypatch.setattr(llm, "structured", down)
    monkeypatch.setattr(context, "read", read)
    a = turn("그건 얼마예요?", facts=FACTS, view="standard", mode="llm").answer
    assert a.trace.route == "quote_explanation"
    assert [c.ref for c in a.calc] == ["standard.lines.demolish"]
    assert quote_explain.ASK_QUOTE_TARGET not in words(a)


def test_live_waiting_slot_keeps_context_when_followup_mentions_multiple_trades(monkeypatch):
    from types import SimpleNamespace

    from app.agent.v3.answer import Part
    from app.agent.v3.specialists import Specialist
    from app.agent.v3.trades import BY_CODE

    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": "벽지가 들떠요"}
    question = "도배랑 목공은 어디를 보면 돼요?"
    slot_question = next(
        slot.question for slot in BY_CODE["dobae"].slots if slot.key == "dobae.mold"
    )
    expected_context = f"{waiting['q']}\n확인 중인 질문: {slot_question}"
    calls = []

    def interpreter(code):
        async def run(text, *, context=""):
            calls.append((code, text, context))
            return SimpleNamespace(
                lookup_text=None,
                requested_trades=frozenset(),
                contextual_trades=frozenset(),
            )

        return run

    specialists = {
        code: Specialist(interpret_question=interpreter(code)) for code in ("dobae", "mokgong")
    }
    monkeypatch.setattr(gate_mod.clf, "probs", lambda _: {"trade": 0.99})
    monkeypatch.setattr("app.agent.v3.turn.settings.agent_context", False)
    monkeypatch.setattr("app.agent.v3.turn.registered", lambda: specialists)
    monkeypatch.setitem(
        orchestrator.AGENTS,
        "trade",
        lambda task, _kb: Part(route="trade", trade=task.trades[0]),
    )

    followup = turn(question, waiting=waiting, view="thread", mode="llm")
    assert followup.source == "waiting"
    assert followup.answer.trace.route == "trade" and followup.answer.trace.trades == ["dobae"]
    assert calls == [("dobae", question, expected_context)]


def test_check_period_basis_half_and_frequency():
    """v3 출력 검사도 v2 guard 기간 규칙을 그대로 쓴다(QA 세 건)."""

    def dropped(text: str, calc: str) -> bool:
        _, d = check.section(Section(sentences=[Sentence(text=text)]), calc, calc_text=calc)
        return bool(d)

    assert dropped("도배는 3일 걸려요.", "시작일 2026-12-03, 공사 기간 1일")
    assert dropped("도배는 5일 걸려요.", "인원 5명, 공사 기간 1일")
    assert dropped("도배는 2일 반 걸려요.", "공사 기간 2일")
    assert not dropped("도배는 2일 걸려요.", "공사 기간 2일")
    assert not dropped("한 달에 한 번 점검하고 공사를 완료합니다.", "공사 기간 2일")


# 도배 · 마루 시장 단가 견적(공종별 합계의 합이 전체 합계)
MULTI = FACTS.model_copy(
    update={
        "trades": ["dobae", "floor"],
        "standard": StandardFacts(
            total=8_822_000, supply=8_020_000, vat=802_000, basis="market",
            lines=[
                StandardLineFact(key="dobae-wall-0", name="실크 벽지", state="included",
                                 qty=30, unit="평", unit_price=100_000, amount=3_000_000),
                StandardLineFact(key="floor-1101-kang-0", name="강마루 (자재 + 시공)",
                                 state="included", qty=23, unit="평", unit_price=120_000,
                                 amount=2_760_000, trade="floor"),
            ],
            trades=[
                TradeTotalFact(trade="dobae", name="도배", supply=4_480_000, vat=448_000,
                               total=4_928_000),
                TradeTotalFact(trade="floor", name="마루", supply=3_540_000, vat=354_000,
                               total=3_894_000),
            ],
        ),
    }
)  # fmt: skip


@pytest.mark.parametrize(
    ("q", "code", "head"),
    [
        ("도배 비용 얼마예요?", "dobae", "우리 집 시장견적서의 도배 합계는 492만 8,000원이에요(부가세 포함)."),
        ("마루 합계 얼마예요?", "floor", "우리 집 시장견적서의 마루 합계는 389만 4,000원이에요(부가세 포함)."),
        ("바닥 총액은?", "floor", "우리 집(공급 69.4㎡) 기준 우리 집 시장견적서의 마루 합계는 389만 4,000원이에요(부가세 포함)."),
    ],
)  # fmt: skip
def test_trade_price_in_a_multi_trade_estimate_shows_that_trade_total(q, code, head):
    a = turn(q, facts=MULTI).answer
    assert head in words(a).split("\n")[:3]
    box = next(c for c in a.calc if c.ref == f"standard.trades.{code}")
    assert box.amount == next(t.total for t in MULTI.standard.trades if t.trade == code)
    # 전체 합계(8,822,000원)는 말하지 않음
    assert "882만" not in words(a)


def test_single_trade_estimate_keeps_the_standard_total():
    a = turn("도배 비용 얼마예요?", facts=FACTS).answer
    assert any(c.ref == "standard.total" for c in a.calc)
    assert not any(c.ref.startswith("standard.trades.") for c in a.calc)


def test_total_words_are_asking_a_total_not_what_is_included():
    from app.agent.v3.answer import TOTAL_Q

    for q in ("마루 합계만 알려줘", "바닥 총액은?", "도배 총 비용 얼마예요?", "다 해서 얼마예요?",
              "목공 합계는요?"):  # fmt: skip
        assert TOTAL_Q.search(q), q
    for q in ("걸레받이도 합계에 들어가요?", "합계에서 빠진 게 있어요?", "총괄 반장은 누가 와요?"):
        assert not TOTAL_Q.search(q), q


SINGLE = FACTS.model_copy(
    update={
        "standard": FACTS.standard.model_copy(
            update={"trades": [TradeTotalFact(trade="dobae", name="도배", supply=1794608,
                                              vat=179461, total=1974069)]}
        )
    }
)  # fmt: skip


def test_total_of_the_only_trade_is_the_standard_total_not_a_line():
    a = turn("도배 합계 알려줘", facts=SINGLE).answer
    assert [c.ref for c in a.calc][:1] == ["standard.total"]
    assert "줄은 합계에" not in words(a)


def test_total_of_a_trade_not_in_the_estimate_says_it_is_not_there():
    a = turn("마루 합계 얼마예요?", facts=SINGLE).answer
    assert "우리 집 시장견적서에는 바닥 공사가 없어요." in words(a)
    assert not any(c.ref.startswith("standard.") for c in a.calc)


def test_price_of_one_line_does_not_lead_with_the_trade_total():
    a = turn("실크 벽지 얼마예요?", facts=MULTI).answer
    assert "도배 합계는" not in words(a)
    assert any(c.ref == "standard.trades.dobae" for c in a.calc)


def test_sum_of_every_trade_adds_the_standard_total_but_not_a_partial_sum():
    from app.agent.v3.answer import Part, with_whole_total
    from app.agent.v3.schemas import CalcBox

    def part():
        p = Part(route="multi")
        p.calc = [CalcBox(label=f"{t.name} 합계", ref=f"standard.trades.{t.trade}", amount=t.total)
                  for t in MULTI.standard.trades]  # fmt: skip
        return p

    got = with_whole_total(part(), "도배랑 마루 다 해서 얼마예요?", MULTI)
    assert got.calc[0].ref == "standard.total" and got.calc[0].amount == 8_822_000
    assert got.sections[0].sentences[0].text == (
        "공종을 모두 더한 우리 집 시장견적서 합계는 882만 2,000원이에요(부가세 포함)."
    )
    # 공종 일부의 합은 계산 엔진 값이 없어 더하지 않음
    some = part()
    some.calc = some.calc[:1]
    assert with_whole_total(some, "도배만 다 해서 얼마예요?", MULTI).calc == some.calc
    assert not with_whole_total(part(), "도배랑 마루 각각 얼마예요?", MULTI).sections


# ---- 공정표 기간 · 순서와 범위 밖 답 ----
PLANNED = MULTI.model_copy(
    update={
        "plan": PlanFacts(
            start=date(2027, 1, 18), end=date(2027, 1, 31), work_days=9,
            blocks=[
                PlanBlockFact(trade="floor", ko="마루", start=date(2027, 1, 22),
                              end=date(2027, 1, 26), days=3),
                PlanBlockFact(trade="dobae", ko="도배", start=date(2027, 1, 27),
                              end=date(2027, 1, 28), days=2),
            ],
        )
    }
)  # fmt: skip


@pytest.mark.parametrize(
    ("q", "code", "head", "days"),
    [
        ("마루 까는 데 며칠 걸려요?", "floor", "마루는 예상 공정표에서 1.22(금)~1.26(화)에 해요.", 3),
        ("도배 언제 해요?", "dobae", "도배는 예상 공정표에서 1.27(수)~1.28(목)에 해요.", 2),
    ],
)  # fmt: skip
def test_trade_period_is_told_from_its_plan_block(q, code, head, days):
    a = turn(q, facts=PLANNED).answer
    said = words(a).split("\n")
    assert any(head in line for line in said[:2]) and f"일하는 날로 {days}일이에요." in " ".join(
        said
    )
    box = next(c for c in a.calc if c.ref == f"plan.blocks.{code}")
    assert box.qty == days and box.note == head.split("에서 ")[1].split("에 해요")[0].replace(
        "~", " ~ "
    )
    # 자료 검색 글을 붙이지 않음
    assert all(s.source == "template" for s in a.sections)


def test_whole_period_is_told_from_the_plan_range():
    a = turn("공사 기간이 얼마나 걸려요?", facts=PLANNED).answer
    assert (
        "전체 공사 기간은 일하는 날로 9일이에요. 예상 공정표에서 1.18(월)~1.31(일)에 해요."
        in words(a)
    )
    assert any(c.ref == "plan.range" for c in a.calc)


@pytest.mark.parametrize("q", ["공사 순서 다시 정리해 주세요.", "우리 집 공사 순서가 어떻게 돼요?"])
def test_work_order_is_told_from_the_plan(q):
    a = turn(q, facts=PLANNED).answer
    said = words(a)
    assert "우리 집 예상 공정표는 마루 → 도배 순서로 잡혀 있어요." in said
    assert (
        "전체 공사 기간은 일하는 날로 9일이에요. 예상 공정표에서 1.18(월)~1.31(일)에 해요." in said
    )
    blocks = [c.ref for c in a.calc if c.ref.startswith("plan.blocks.")]
    assert blocks == ["plan.blocks.floor", "plan.blocks.dobae"]
    assert all(s.source == "template" for s in a.sections) and not a.unknown
    # 공정표가 없거나 공종이 하나면 지식 카드로 답함
    assert "순서로 잡혀 있어요" not in words(turn(q).answer)
    one = PLANNED.model_copy(update={"plan": PLANNED.plan.model_copy(
        update={"blocks": PLANNED.plan.blocks[1:]})})  # fmt: skip
    assert "순서로 잡혀 있어요" not in words(turn(q, facts=one).answer)


def test_trade_without_a_plan_block_does_not_get_dates():
    a = turn("마루 까는 데 며칠 걸려요?", facts=FACTS).answer  # 도배만 있는 공사
    assert "예상 공정표에서" not in words(a)
    assert not any(c.ref.startswith("plan.blocks.") for c in a.calc)


@pytest.mark.parametrize("q", ["목공 언제 해요?", "타일 언제 해요?", "목공 며칠 걸려요?"])
def test_trade_missing_from_the_plan_is_told_so(q):
    a = turn(q, facts=PLANNED).answer
    code, ko = ("mokgong", "목공") if "목공" in q else ("tile", "타일")
    assert templates.PLAN_NO_TRADE.format(ko=ko) in words(a)
    assert "예상 공정표에서" not in words(a)
    assert not any(c.ref == f"plan.blocks.{code}" for c in a.calc)
    assert all(s.source == "template" for s in a.sections) and not a.unknown


@pytest.mark.parametrize(
    "q",
    [
        "마루 까는 데 며칠 걸려요?",
        "타일 언제 해요?",
        "도배 며칠 걸려요?",
        "공사 기간 얼마나 걸려요?",
    ],
)
def test_guest_period_points_to_basic_info_without_extra_lines(q):
    a = turn(q).answer
    said = [x.text for s in a.sections for x in s.sentences]
    assert said == [templates.PERIOD_NO_PROJECT] and not a.unknown


def test_knowledge_trade_price_does_not_repeat_where_to_ask():
    a = turn("욕실 공사 얼마예요?").answer
    assert templates.PRICE_KNOWLEDGE.format(ko="욕실") in words(a) and not a.unknown


@pytest.mark.parametrize(
    ("q", "head"),
    [
        ("로또 번호 알려줘", "로또가 궁금하셨군요!"),
        ("오늘 날씨 어때?", "날씨를 물으셨군요!"),
        ("심심해", "말동무가 생각나셨군요!"),
        ("치킨 시켜 줘", "오, 치킨이군요!"),
        ("이사 업체 알려줘", "이사도 챙기시는군요!"),
    ],
)
def test_out_of_scope_echoes_the_word_then_says_why_and_what_now(q, head):
    a = turn(q, facts=FACTS).answer
    said = words(a)
    assert head in said and templates.NOW["standard"] in said
    assert templates.ASK_BACK not in said and templates.OUT["vendor"] not in said
    assert "도와드리기 어려워요" not in said and "믿집" not in said


def test_vendor_pick_request_points_to_the_vendor_list():
    a = turn("업체 추천해 줘", facts=FACTS).answer
    assert templates.OUT["vendor"] in words(a)
    assert any(c.action == "vendors" for card in a.cards for c in card.choices)


def test_floor_quote_request_offers_the_floor_price_button():
    a = turn("강마루 견적 뽑아 주세요", facts=FACTS).answer
    assert "강마루 금액은 바로 계산해 드릴 수 있어요." in words(a)
    picks = [c for card in a.cards for c in card.choices]
    assert [(c.text, c.route, c.trade) for c in picks] == [("강마루 얼마예요?", "trade", "floor")]


@pytest.mark.parametrize(
    ("q", "kind"),
    [
        ("고마워요", "thanks"),
        ("너 사람이야?", "about"),
        ("진짜 사람 아니지?", "about"),
        ("뭐 할 수 있어요?", "about"),
        ("너 이름 뭐야", "about"),
        ("상담원 연결해 줘", "human"),
        ("안녕", "greet"),
        ("ㅋㅋㅋ", "ok"),
        ("네", "ok"),
    ],
)
def test_short_social_words_get_the_social_line_without_llm(q, kind):
    a = turn(q, facts=FACTS).answer
    assert templates.SOCIAL[kind] in words(a)
    assert templates.ASK_BACK not in words(a) and not a.unknown


def test_greeting_with_a_question_is_still_answered():
    a = turn("안녕하세요 도배 얼마예요?", facts=FACTS).answer
    assert templates.SOCIAL["greet"] not in words(a) and a.trace.route == "trade"


def test_short_reply_to_an_asked_question_is_not_taken_as_small_talk():
    first = turn("합지랑 실크 중에 뭐로 해야 해요?")
    assert first.waiting and first.waiting.get("slot") == "dobae.grade"
    r = turn("네", waiting=first.waiting)
    assert templates.SOCIAL["ok"] not in words(r.answer)


def test_refund_question_gets_the_contract_line():
    a = turn("환불 받을 수 있어요?", facts=FACTS).answer
    assert words(a).strip() == templates.OUT["refund"]


def test_guide_price_answer_has_no_unrelated_where_to_ask_tail():
    for facts in (FACTS, None):
        a = turn("견적 얼마 나왔어요?", facts=facts).answer
        assert a.sections and not a.unknown
        assert "일반 시세" not in words(a)


def _card_trades(a: AgentAnswer) -> set[str]:
    return {KB.cards.by_id[t.removeprefix("card:").split("@")[0]].trade for t in a.trace.cards}


def test_guide_uses_common_cards_and_only_trades_named_in_question():
    for q in ("입주 청소는 언제 해요?", "공사 끝나고 뭘 확인해야 해요?"):
        a = turn(q).answer
        assert a.trace.route == "guide" and _card_trades(a) <= {"common"}, q
    vat = turn("견적서에 '부가세 별도'라고 쓰여 있으면 무슨 뜻이에요?").answer
    assert vat.trace.route == "guide" and _card_trades(vat) == {"common"}
    assert vat.ask is None  # 목공 카드의 되묻기가 붙지 않음
    # 질문에 나온 공종 카드는 쓴다
    long = turn("도배 작업을 열흘이나 잡아 달라는데 원래 그렇게 오래 걸려요?").answer
    assert long.trace.route == "guide" and long.trace.trades == ["dobae"]
    assert _card_trades(long) == {"dobae"}


def test_flow_question_without_an_answer_points_to_what_to_do_now():
    a = turn("실측 언제 와요?", facts=FACTS).answer
    assert a.trace.route == "guide" and templates.NOW["standard"] in a.unknown
    assert not any("1372" in u for u in a.unknown)
