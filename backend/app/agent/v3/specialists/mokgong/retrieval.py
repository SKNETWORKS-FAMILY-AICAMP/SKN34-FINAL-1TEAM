"""Common answer-path retrieval restricted to approved Mokgong extracts."""

from __future__ import annotations

from app.knowledge import bm25, search3

from . import source_policy, topics


def retrieve(kb, question: str) -> bm25.Result:
    """Return only exact-manifest evidence approved for direct extraction.

    Static answer cards are checked separately by ``answer.knowledge``. A
    missing policy manifest therefore disables extract retrieval while still
    allowing a cited, reviewed card to be considered.
    """
    try:
        result = search3.search(
            kb.ix,
            question,
            trades=["mokgong"],
            tags=kb.tags,
            k=8,
            policy_text=question,
        )
    except FileNotFoundError:
        return bm25.Result([], False, [])

    detected = set(topics.topics(question))
    goal = topics.main_goal(question, tuple(detected))
    approved = []
    try:
        for hit in result.hits:
            item = kb.ix.by_ref.get(hit.ref)
            if item is not None and source_policy.extract_allowed(item, question, detected, goal):
                approved.append(hit)
    except FileNotFoundError:
        return bm25.Result([], False, result.policy)

    # Recompute coverage using approved rows only. An unapproved top hit must
    # never make a lower-ranked approved row look sufficient for extraction.
    queries = [(question or "")[:80]]
    synonym = bm25._syn_query(queries[0])
    if synonym and synonym not in queries:
        queries.append(synonym)
    coverage = max(
        (
            bm25._coverage(query, kb.ix.by_ref[hit.ref])
            for query in queries
            for hit in approved
            if hit.ref in kb.ix.by_ref
        ),
        default=0.0,
    )
    enough = bool(approved) and coverage >= bm25.CONF["enough_cov"]
    return bm25.Result(approved, enough, result.policy)
