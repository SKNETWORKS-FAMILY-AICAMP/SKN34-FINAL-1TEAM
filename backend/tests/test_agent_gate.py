"""입구 관문: 학습 모델 계산, 코드 라우터, 되묻기, 가림 (LLM_LIVE=false, LLM 호출 없음)."""

import asyncio
import re
import uuid

import pytest

from app.agent import intent, route
from app.agent.gate import OUT_OF_SCOPE_TEXT, classify, fixed_reply, gate
from app.agent.schemas import Intent, TurnContext
from app.agent.trades import has_trade_word
from app.knowledge import bm25

NO_PROJECT = TurnContext(user_id=uuid.uuid4(), chat_id=uuid.uuid4())
WITH_PROJECT = TurnContext(user_id=uuid.uuid4(), chat_id=uuid.uuid4(), project_id=uuid.uuid4())


def gate_of(message, ctx=WITH_PROJECT, waiting=None):
    return asyncio.run(gate({"ctx": ctx, "message": message, "waiting": waiting}))["intent"]


def reply_of(message, ctx=NO_PROJECT):
    """관문 → LLM 없는 고정 응답(범위 밖 · 되묻기)."""
    state = {"ctx": ctx, "message": message}
    found = asyncio.run(gate(state))
    return found["intent"], asyncio.run(fixed_reply({**state, **found}))["answer"]


def model_says(monkeypatch, label, confidence):
    """학습 모델 답을 정해 둔다. 모델을 다시 학습해도 관문 규칙 테스트가 흔들리지 않게"""
    found = Intent(label=label, confidence=confidence, source="model")
    monkeypatch.setattr(intent, "predict", lambda _text: found)


def test_model_matches_training_probs():
    model = intent._model()
    for check in model["checks"]:
        got = intent.probs(check["text"])
        assert [got[label] for label in model["labels"]] == pytest.approx(check["probs"], abs=1e-5)


def test_confident_model_is_used():
    found = gate_of("공사 날짜 언제로 잡혔어요?")
    assert (found.label, found.source) == ("schedule", "model")


def test_out_of_scope_replies_without_llm():
    _, answer = reply_of("욕실 타일 교체하고 싶어요")
    assert answer.sections[0].sentences == [OUT_OF_SCOPE_TEXT]


def test_low_confidence_asks_back():
    found, answer = reply_of("음")
    assert found is None and answer.cards[0].kind == "choices"


def test_short_answer_stays_with_waiting_agent():
    found = gate_of("네 두 개요", waiting="schedule")
    assert (found.label, found.source) == ("schedule", "rule")


def test_kept_waiting_does_not_borrow_other_label_confidence():
    other = Intent(label="trade", confidence=0.4, source="model")
    same = Intent(label="schedule", confidence=0.4, source="model")
    assert route.keep_waiting("schedule", other, 0.7).confidence == 0.0
    assert route.keep_waiting("schedule", same, 0.7).confidence == 0.4


def test_gate_clears_waiting():
    # 관문은 지난 waiting을 읽고 비운다. 이번 턴에 되묻는 역할만 다시 넣는다
    state = {"ctx": WITH_PROJECT, "message": "공사 날짜 언제로 잡혔어요?", "waiting": "trade"}
    assert asyncio.run(gate(state))["waiting"] is None


def test_clear_other_intent_leaves_waiting_agent():
    found = gate_of("시장견적서에 철거비가 따로 계산이라고 되어 있는데 왜 그래요?", waiting="trade")
    assert (found.label, found.source) == ("quote_explanation", "model")


def test_trade_word_turns_out_of_scope_into_trade():
    out = Intent(label="out_of_scope", confidence=0.91, source="model")
    kept = route.keep_in_scope("벽지 추천해 주세요", out)
    assert (kept.label, kept.source, kept.confidence) == ("trade", "rule", 0.0)


def test_keep_in_scope_leaves_others_alone():
    out = Intent(label="out_of_scope", confidence=0.91, source="model")
    # 도배 · 목공 낱말이 없으면 그대로 범위 밖
    assert route.keep_in_scope("주말에 볼 만한 영화 추천해 줘", out) is out
    guide = Intent(label="orchestrator", confidence=0.9, source="model")
    assert route.keep_in_scope("벽지가 뭐예요?", guide) is guide  # 범위 밖이 아니면 그대로
    assert route.keep_in_scope("벽지 추천해 주세요", None) is None


@pytest.mark.parametrize(
    "message", ["퍼티 추천해 주세요", "정배 추천해 주세요", "경첩 추천해 주세요"]
)
def test_route_only_words_are_in_scope_too(message):
    # 담당 고르기(bm25)에만 있던 낱말도 관문이 범위 안으로 본다
    out = Intent(label="out_of_scope", confidence=0.95, source="model")
    assert route.keep_in_scope(message, out).label == "trade"


@pytest.mark.parametrize(
    "message",
    [
        "실크 스카프 추천해 줘",
        "사진 테두리 예쁘게 꾸며 줘",
        "주문선택 화면에서 결제해 주세요",  # '문선'이 다른 말 속에 있다
        "중앙분리대 사고 났어요 보험 처리해 주세요",  # '분리대'
    ],
)
def test_everyday_word_alone_stays_out_of_scope(message):
    # '실크' · '테두리'처럼 일상에서도 쓰는 낱말만으로는 범위 안으로 보지 않는다
    out = Intent(label="out_of_scope", confidence=0.9, source="model")
    assert route.keep_in_scope(message, out) is out


def test_everyday_word_with_trade_word_is_in_scope():
    out = Intent(label="out_of_scope", confidence=0.9, source="model")
    assert route.keep_in_scope("합지랑 실크 중에 추천해 주세요", out).label == "trade"


# 담당 고르기(bm25.TRADE_WORDS) 낱말 중 관문이 범위 안으로 보지 않는 것과 그 이유
NOT_GATE_WORDS = {
    "실크": "스카프 · 블라우스에도 쓴다",
    "방문": "실측 방문 · 방문 상담",
    "문짝": "싱크대 · 붙박이장 문짝",
    "도어": "도어락",
    "석고": "석고보드로 본다",
    "단열": "창호 · 보일러에도 쓴다",
    "목재": "가구에도 쓴다",
    "칸막이": "사무실 · 욕실 칸막이",
    "문선": "주문선택 · 전문선처럼 다른 말 속에 들어간다",
    "분리대": "중앙분리대",
}


def test_gate_knows_route_words():
    """담당 고르기에 낱말을 더하면 agent/trades의 낱말에도 더하거나, 위 목록에 이유와 함께 적는다."""
    plain = {
        w
        for t in bm25.SCOPES
        for w in re.sub(r"\(\?<?[!=][^)]*\)", "", bm25.TRADE_WORDS[t]).split("|")
    }
    assert sorted(w for w in plain - set(NOT_GATE_WORDS) if not has_trade_word(w)) == []


@pytest.mark.parametrize(
    "message",
    ["벽지 추천해 주세요", "합지랑 실크 중에 추천해 주세요", "도배지 추천해 주실 수 있어요?"],
)
def test_wallpaper_request_is_not_out_of_scope(message):
    # 실제 모델로 본다. 지금 모델은 '추천해 주세요'를 범위 밖으로 확신하지만 고정 안내로 끝나면 안 된다
    found = asyncio.run(classify(message))
    assert found is None or found.label != "out_of_scope"


def test_confident_out_of_scope_with_trade_word_goes_to_trade(monkeypatch):
    model_says(monkeypatch, "out_of_scope", 0.91)
    found = asyncio.run(classify("벽지 추천해 주세요"))
    assert (found.label, found.source) == ("trade", "rule")


@pytest.mark.parametrize("label", ["quote_explanation", "schedule"])
def test_no_project_goes_to_orchestrator(label):
    message = {
        "quote_explanation": "시장견적서에 철거비가 따로 계산이라고 되어 있는데 왜 그래요?",
        "schedule": "공사 날짜 언제로 잡혔어요?",
    }[label]
    assert gate_of(message, ctx=WITH_PROJECT).label == label
    found = gate_of(message, ctx=NO_PROJECT)
    assert (found.label, found.source) == ("orchestrator", "rule")


def test_phone_and_unit_are_masked():
    assert intent.clean("010-1234-5678 105동 1203호 음") == "<전화> <동호수> 음"


@pytest.mark.parametrize(
    "phone", ["010\u20131234\u20135678", "010\u20141234\u20145678", "\uff10\uff11\uff10-1234-5678"]
)
def test_phone_with_other_dashes_is_masked(phone):
    assert intent.clean(f"{phone} 음") == "<전화> 음"


def test_missing_model_asks_back(monkeypatch):
    monkeypatch.setattr(intent, "MODEL", intent.MODEL.with_name("없는_모델.json.gz"))
    intent._model.cache_clear()
    try:
        assert gate_of("공사 날짜 언제로 잡혔어요?") is None
    finally:
        intent._model.cache_clear()
