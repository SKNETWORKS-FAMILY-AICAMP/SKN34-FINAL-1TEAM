import asyncio

import langchain_openai

from app.agent.v3.specialists.mokgong.engine import providers
from app.agent.v3.specialists.mokgong.engine.schemas import GenerationDraft, VerificationReport
from app.agent.v3.specialists.mokgong.engine.stateful_requirements import R14Analysis
from app.config import settings


def test_project_model_uses_short_timeout_only_for_mokgong(monkeypatch):
    calls = []

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def with_structured_output(self, schema, **kwargs):
            self.schema = schema
            return self

        async def ainvoke(self, _messages):
            return self.schema.model_construct()

    monkeypatch.setattr(settings, "llm_live", True)
    monkeypatch.setattr(providers, "require_live", lambda: None)
    monkeypatch.setattr(langchain_openai, "ChatOpenAI", FakeChatOpenAI)

    model = providers.ProjectModel(
        providers.ApiBudget(max_generation_calls=3, max_embedding_calls=0)
    )

    async def run():
        for schema in (R14Analysis, GenerationDraft, VerificationReport):
            await model.structured(schema, [])
        await providers.llm.structured("trade", R14Analysis, [])

    asyncio.run(run())

    assert [call["timeout"] for call in calls] == [20, 20, 20, 30]
    assert [call["max_retries"] for call in calls] == [1, 1, 1, 1]
