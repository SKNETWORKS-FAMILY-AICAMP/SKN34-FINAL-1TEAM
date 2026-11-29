"""고객 질문에서 핵심 요청과 공종의 역할을 읽는다."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.agent import llm
from app.agent.v3.trades import BY_CODE, trades_in


class TradeMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade: str
    role: Literal["requested", "context"]
    quote: str


class QuestionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lookup_text: str | None
    quote: str | None
    trade_mentions: list[TradeMention]


@dataclass(frozen=True)
class Conditions:
    lookup_text: str | None = None
    requested_trades: frozenset[str] = frozenset()
    contextual_trades: frozenset[str] = frozenset()


@cache
def _prompt() -> str:
    return Path(__file__).with_name("question_prompt_v1.md").read_text(encoding="utf-8")


async def interpret_question(question: str, *, context: str = "") -> Conditions:
    candidates = {code: BY_CODE[code].ko for code in trades_in(question)}
    payload = {"질문": question, "문맥": context, "검토할 공종": candidates}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    parsed = await llm.structured("trade", QuestionOutput, [("system", _prompt()), ("user", data)])
    quote = (parsed.quote or "").strip()
    lookup_text = (parsed.lookup_text or "").strip() if quote and quote in question else ""
    requested: set[str] = set()
    contextual: set[str] = set()
    for mention in parsed.trade_mentions:
        evidence = mention.quote.strip()
        if mention.trade in candidates and evidence and evidence in question:
            roles = requested if mention.role == "requested" else contextual
            roles.add(mention.trade)
    if not lookup_text and (requested or contextual):
        lookup_text = question
    return Conditions(lookup_text or None, frozenset(requested), frozenset(contextual - requested))
