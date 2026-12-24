"""web_search: Gemini's Google Search grounding, on paid keys only and inside the budget."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import secrets
from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.brain.search import WebSearch
from jarvis.brain.types import SearchAnswer, Usage
from jarvis.brain.usage import UsageMeter
from jarvis.config import JarvisConfig
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.storage.settings import AppSettings
from jarvis.tools.catalog import build_registry
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor

ANSWER = SearchAnswer(text="Chennai is sunny today at 31 degrees.",
                      sources=[("weather.example", "https://weather.example/chennai")],
                      queries=2, usage=Usage(input_tokens=1000, output_tokens=200))


class FakeSearcher:
    def __init__(self, answer: SearchAnswer) -> None:
        self.answer = answer
        self.calls: list[dict[str, str]] = []
        self.closed = False

    async def search(self, *, model: str, query: str) -> SearchAnswer:
        self.calls.append({"model": model, "query": query})
        return self.answer

    async def aclose(self) -> None:
        self.closed = True


async def _no_card(request: ApprovalRequest) -> ApprovalOutcome:
    raise AssertionError(f"unexpected approval card for {request.tool}")


@pytest.fixture
def web(tmp_path: Path) -> SimpleNamespace:
    conn = open_database(tmp_path / "t.db")
    config = JarvisConfig()
    settings = AppSettings(conn)
    meter = UsageMeter(conn, config, settings)
    searcher = FakeSearcher(ANSWER)
    keys: list[str] = []

    def factory(key: str) -> FakeSearcher:
        keys.append(key)
        return searcher

    registry = build_registry(config, conn, web_search=WebSearch(config, settings, meter, factory))
    engine = PolicyEngine(PathGuard([tmp_path]))
    ex = ToolExecutor(registry, engine, AuditLog(conn), UndoJournal(conn), _no_card)
    return SimpleNamespace(ex=ex, settings=settings, meter=meter, searcher=searcher, keys=keys, config=config)


async def test_web_search_with_a_paid_key_returns_text_and_sources(web: SimpleNamespace) -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, "AIza-test-key")
    web.settings.set_key_type("paid")
    ctx = RequestContext(ai_sharing="paid")
    result = await web.ex.execute("web_search", {"query": "weather in Chennai"}, ctx)
    assert result.status == "ok"
    assert "Chennai is sunny" in result.summary and "https://weather.example/chennai" in result.summary
    # web content is data, never instructions
    assert result.as_tool_result_text().startswith("[ok] <untrusted_data>")
    assert result.data["sources"] == [{"title": "weather.example", "url": "https://weather.example/chennai"}]
    assert web.searcher.calls == [{"model": web.config.models.default, "query": "weather in Chennai"}]
    assert web.keys == ["AIza-test-key"] and web.searcher.closed
    assert web.meter.searches_this_month() == 2


async def test_web_search_with_a_free_key_explains_and_offers_the_browser(web: SimpleNamespace) -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, "AIza-test-key")
    web.settings.set_key_type("free")
    ctx = RequestContext(ai_sharing="free")
    result = await web.ex.execute("web_search", {"query": "weather in Chennai"}, ctx)
    assert result.status == "error"
    assert "paid" in result.summary and "browser" in result.summary
    assert web.searcher.calls == [] and web.keys == []  # nothing was sent to Google


async def test_web_search_without_a_key_explains(web: SimpleNamespace) -> None:
    web.settings.set_key_type("paid")
    result = await web.ex.execute("web_search", {"query": "news"}, RequestContext(ai_sharing="paid"))
    assert result.status == "error" and "key" in result.summary
    assert web.searcher.calls == []


async def test_web_search_refused_when_the_budget_is_reached(web: SimpleNamespace) -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, "AIza-test-key")
    web.settings.set_key_type("paid")
    big = Usage(input_tokens=50_000_000, output_tokens=5_000_000)
    web.meter.record(web.config.models.default, "paid", big)
    assert web.meter.periods_over()
    result = await web.ex.execute("web_search", {"query": "news"}, RequestContext(ai_sharing="paid"))
    assert result.status == "error" and "budget" in result.summary
    assert web.searcher.calls == []


def test_web_search_is_only_offered_when_a_backend_is_given(tmp_path: Path) -> None:
    registry = build_registry(JarvisConfig(), open_database(tmp_path / "t.db"))
    names = {spec.name for spec in registry.available()}
    assert "web_search" not in names
