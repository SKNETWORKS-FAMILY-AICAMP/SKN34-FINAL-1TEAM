"""공종 키워드 검색의 시작점."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from app.knowledge import search3

if TYPE_CHECKING:
    from app.agent.v3.answer import KB
    from app.knowledge.bm25 import Result


def retrieve(kb: KB, question: str, *, exclude_kinds: frozenset[str] = frozenset()) -> Result:
    code = Path(__file__).parent.name
    interpretation = kb.interpretations.get((code, question))
    query = getattr(interpretation, "lookup_text", None) or question
    return search3.search(
        kb.ix,
        query,
        trades=[code],
        tags=kb.tags,
        k=8,
        policy_text=question,
        exclude_kinds=exclude_kinds,
    )
