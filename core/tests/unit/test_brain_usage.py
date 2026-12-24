from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from jarvis.brain.types import Usage
from jarvis.brain.usage import UsageMeter, estimate_cost
from jarvis.config import JarvisConfig, ModelPrice
from jarvis.storage.db import open_database
from jarvis.storage.settings import AppSettings

IST = ZoneInfo("Asia/Kolkata")
FL = "gemini-3.5-flash-lite"
HE = "gemini-helium"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 23, 5, 0, tzinfo=UTC)  # 10:30 AM IST, Dec 22 in California

    def set(self, iso: str) -> None:
        self.now = datetime.fromisoformat(iso)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def meter(clock: Clock) -> UsageMeter:
    conn = open_database(":memory:")
    return UsageMeter(conn, JarvisConfig(), AppSettings(conn), clock=clock, local_tz=IST)


def test_estimate_cost() -> None:
    price = ModelPrice(input=0.30, output=2.50, cached=0.03)
    # 800k uncached x 0.30 + 200k cached x 0.03 + 100k output x 2.50, all per 1M tokens
    assert estimate_cost(Usage(1_000_000, 200_000, 100_000), price) == pytest.approx(0.496)


def test_daily_count_follows_pacific_midnight(meter: UsageMeter, clock: Clock) -> None:
    clock.set("2026-12-23T07:59:00+00:00")  # 11:59 PM on Dec 22 in California
    meter.record(FL, "free", Usage(10, 0, 5))
    assert meter.requests_today(FL) == 1
    clock.set("2026-12-23T08:01:00+00:00")  # 12:01 AM on Dec 23 in California: a new free day
    meter.record(FL, "free", Usage(10, 0, 5))
    assert meter.requests_today(FL) == 1
    assert meter.remaining_today(FL) == 499


def test_next_reset_in_local_time(meter: UsageMeter, clock: Clock) -> None:
    clock.set("2026-12-23T05:00:00+00:00")
    assert meter.next_reset() == datetime(2026, 12, 23, 13, 30, tzinfo=IST)


def test_daily_limit_exhausts(meter: UsageMeter) -> None:
    for _ in range(19):
        meter.record(HE, "free", Usage(1, 0, 1))
    assert not meter.is_exhausted(HE) and meter.remaining_today(HE) == 1
    meter.record(HE, "free", Usage(1, 0, 1))
    assert meter.is_exhausted(HE) and meter.remaining_today(HE) == 0


def test_paid_requests_do_not_use_free_quota_or_free_requests_cost(meter: UsageMeter) -> None:
    for _ in range(20):
        meter.record(HE, "paid", Usage(1, 0, 1))
    assert meter.requests_today(HE) == 0 and not meter.is_exhausted(HE)
    assert meter.record(HE, "free", Usage(0, 0, 1_000_000)) == 0.0
    assert meter.spend_today() == pytest.approx(20 * (1.50 + 7.50) / 1_000_000)  # 1 in + 1 out each


def test_mark_exhausted_lasts_until_next_pacific_day(meter: UsageMeter, clock: Clock) -> None:
    clock.set("2026-12-23T07:00:00+00:00")
    meter.mark_exhausted(FL)
    assert meter.is_exhausted(FL) and not meter.is_exhausted(HE)
    clock.set("2026-12-23T08:30:00+00:00")
    assert not meter.is_exhausted(FL)


def test_model_without_free_limit(meter: UsageMeter) -> None:
    assert meter.remaining_today("mystery") is None and not meter.is_exhausted("mystery")
    assert meter.seconds_until_slot("mystery") == 0.0
    assert meter.price_for("mystery") == JarvisConfig().models.prices["gemini-helium"]
    assert meter.price_for(FL) == JarvisConfig().models.prices[FL]


def test_per_minute_slot(meter: UsageMeter, clock: Clock) -> None:
    for s in range(5):
        clock.set(f"2026-12-23T05:00:0{s}+00:00")
        meter.record(HE, "free", Usage(1, 0, 1))
    clock.set("2026-12-23T05:00:10+00:00")
    assert meter.seconds_until_slot(HE) == pytest.approx(50.0)
    assert meter.seconds_until_slot(FL) == 0.0
    clock.set("2026-12-23T05:01:01+00:00")
    assert meter.seconds_until_slot(HE) == 0.0


def test_budget_warn_over_and_approval(meter: UsageMeter) -> None:
    meter.record(HE, "paid", Usage(0, 0, 113_334))  # about $0.85 of the $1.00 daily cap
    st = meter.budget_status()
    assert (st.level, st.period) == ("warn", "day") and st.spent_usd == pytest.approx(0.85, abs=0.01)
    assert st.cap_usd == 1.0
    meter.record(HE, "paid", Usage(0, 0, 30_000))  # +$0.225
    assert meter.budget_status().level == "over" and meter.periods_over() == ["day"]
    meter.approve_overage("day")
    assert meter.budget_status().level == "ok" and meter.periods_over() == []


def test_big_spend_is_over_for_month_and_day(meter: UsageMeter) -> None:
    meter.record(HE, "paid", Usage(0, 0, 1_500_000))  # $11.25
    assert meter.periods_over() == ["month", "day"]
    st = meter.budget_status()
    assert (st.level, st.period, st.cap_usd) == ("over", "month", 10.0)


def test_day_approval_ends_with_the_local_day(meter: UsageMeter, clock: Clock) -> None:
    meter.record(HE, "paid", Usage(0, 0, 150_000))  # $1.125 today
    meter.approve_overage("day")
    assert meter.periods_over() == []
    clock.set("2026-12-23T19:00:00+00:00")  # 00:30 IST on Dec 24: a new local day
    meter.record(HE, "paid", Usage(0, 0, 150_000))
    assert meter.periods_over() == ["day"]


def test_month_approval_does_not_carry_over(meter: UsageMeter, clock: Clock) -> None:
    clock.set("2026-12-31T10:00:00+00:00")
    meter.approve_overage("month")
    assert meter.overage_approved("month")
    clock.set("2027-01-01T10:00:00+00:00")
    assert not meter.overage_approved("month")


def test_decline_is_remembered_for_the_period(meter: UsageMeter, clock: Clock) -> None:
    clock.set("2026-12-31T10:00:00+00:00")
    meter.decline_overage("month")
    assert meter.overage_declined("month") and not meter.overage_declined("day")
    clock.set("2027-01-01T10:00:00+00:00")
    assert not meter.overage_declined("month")


def test_warn_once_per_period(meter: UsageMeter, clock: Clock) -> None:
    assert meter.should_warn("day") and not meter.should_warn("day")
    assert meter.should_warn("month")
    clock.set("2026-12-25T10:00:00+00:00")
    assert meter.should_warn("day") and not meter.should_warn("month")


def test_free_summary(meter: UsageMeter) -> None:
    meter.record(FL, "free", Usage(1, 0, 1))
    s = meter.summary("free", FL)
    assert s.text == "Gemini free: 499 of 500 requests left today, resets 1:30 PM"
    assert (s.requests_today, s.request_limit, s.warn) == (1, 500, False)
    meter.mark_exhausted(FL)
    exhausted = meter.summary("free", FL)
    assert exhausted.text.startswith("Gemini free: 0 of 500") and exhausted.warn


def test_paid_summary(meter: UsageMeter) -> None:
    meter.record(HE, "paid", Usage(0, 0, 113_334))
    s = meter.summary("paid", FL)
    assert s.text == "This month: $0.85 of $10.00 (estimated). Today: $0.85 of $1.00."
    assert s.warn and s.daily_cap_usd == 1.0 and s.monthly_cap_usd == 10.0


def test_search_cost_counts_after_the_free_allowance(clock: Clock) -> None:
    conn = open_database(":memory:")
    config = JarvisConfig(models={"free_searches_per_month": 1})
    meter = UsageMeter(conn, config, AppSettings(conn), clock=clock, local_tz=IST)
    assert meter.record(FL, "paid", Usage(), searches=1) == 0.0  # inside the monthly allowance
    assert meter.record(FL, "paid", Usage(), searches=2) == pytest.approx(2 * 0.014)
    tokens = Usage(input_tokens=1000, output_tokens=100)
    assert meter.record(FL, "paid", tokens, searches=1) == pytest.approx(
        estimate_cost(tokens, config.models.prices[FL]) + 0.014)
    assert meter.searches_this_month() == 4
    clock.set("2027-01-01T00:00:00+05:30")  # a new month: the allowance starts again
    assert meter.searches_this_month() == 0
    assert meter.record(FL, "paid", Usage(), searches=1) == 0.0
