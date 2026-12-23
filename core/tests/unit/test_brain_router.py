from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from jarvis.brain.router import Route, choose_route, wants_deep
from jarvis.brain.types import Usage
from jarvis.brain.usage import UsageMeter
from jarvis.config import JarvisConfig, ModelsConfig
from jarvis.storage.db import open_database
from jarvis.storage.settings import AppSettings

CFG = JarvisConfig()


@pytest.fixture
def meter() -> UsageMeter:
    conn = open_database(":memory:")
    return UsageMeter(conn, CFG, AppSettings(conn), clock=lambda: datetime(2026, 12, 23, 5, 0, tzinfo=UTC),
                      local_tz=ZoneInfo("Asia/Kolkata"))


def _use(meter: UsageMeter, model: str, times: int, key_type: str = "free") -> None:
    for _ in range(times):
        meter.record(model, key_type, Usage(1, 0, 1))  # type: ignore[arg-type]


def test_simple_request_uses_default(meter: UsageMeter) -> None:
    assert choose_route("what's on my desktop", CFG.models, meter, "free") == \
        Route("gemini-3.5-flash-lite", "default", "low", None)


@pytest.mark.parametrize("text", ["think carefully about my folder plan", "Explain it STEP BY STEP",
                                  "nalla yosichu sollu", "விரிவாக சொல்"])
def test_deep_words_pick_helium(meter: UsageMeter, text: str) -> None:
    assert wants_deep(text)
    assert choose_route(text, CFG.models, meter, "free") == Route("gemini-helium", "deep", "medium", None)


@pytest.mark.parametrize("text", ["what time is it", "open youtube.com", "seri", ""])
def test_plain_requests_are_not_deep(text: str) -> None:
    assert not wants_deep(text)


def test_deep_keeps_helium_with_three_requests_left(meter: UsageMeter) -> None:
    _use(meter, "gemini-helium", 17)  # 3 of 20 left: enough for a typical turn
    assert choose_route("think carefully", CFG.models, meter, "free").model == "gemini-helium"  # type: ignore[union-attr]


def test_deep_falls_back_when_free_quota_low(meter: UsageMeter) -> None:
    _use(meter, "gemini-helium", 18)  # 2 left
    route = choose_route("think carefully", CFG.models, meter, "free")
    assert route == Route("gemini-3.5-flash-lite", "default", "low",
                          "Gemini Helium has used up today's free requests, so I'm answering with "
                          "Gemini 3.5 Flash Lite.")


def test_fallback_notice_follows_language(meter: UsageMeter) -> None:
    meter.mark_exhausted("gemini-helium")
    route = choose_route("nalla yosichu sollu", CFG.models, meter, "free", lang="tanglish")
    assert route is not None and route.notice == (
        "Gemini Helium oda inniki free requests mudinjiduchu, adhanaala Gemini 3.5 Flash Lite vechu "
        "answer panren.")


def test_paid_key_ignores_free_limits(meter: UsageMeter) -> None:
    _use(meter, "gemini-helium", 20)
    meter.mark_exhausted("gemini-3.5-flash-lite")
    assert choose_route("think carefully", CFG.models, meter, "paid") == \
        Route("gemini-helium", "deep", "medium", None)
    assert choose_route("hi", CFG.models, meter, "paid") == Route("gemini-3.5-flash-lite", "default", "low")


def test_default_exhausted_uses_fallback(meter: UsageMeter) -> None:
    meter.mark_exhausted("gemini-3.5-flash-lite")
    route = choose_route("hi", CFG.models, meter, "free")
    assert route is not None and (route.model, route.tier, route.thinking) == (
        "gemini-3.1-flash-lite", "default", "low")
    assert route.notice and "Gemini 3.1 Flash Lite" in route.notice


def test_everything_exhausted_returns_none(meter: UsageMeter) -> None:
    meter.mark_exhausted("gemini-3.5-flash-lite")
    meter.mark_exhausted("gemini-3.1-flash-lite")
    assert choose_route("hi", CFG.models, meter, "free") is None
    # Helium has its own free quota, so a deep request still works...
    deep = choose_route("think carefully", CFG.models, meter, "free")
    assert deep == Route("gemini-helium", "deep", "medium")
    meter.mark_exhausted("gemini-helium")  # ...until that is used up too
    assert choose_route("think carefully", CFG.models, meter, "free") is None


def test_deep_model_without_known_free_limit_is_tried(meter: UsageMeter) -> None:
    models = ModelsConfig(deep="my-big-model")
    assert choose_route("think hard", models, meter, "free") == Route("my-big-model", "deep", "medium")
