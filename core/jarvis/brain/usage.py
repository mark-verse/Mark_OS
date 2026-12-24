"""Usage meter: free-tier request counts (per Pacific day and per minute) and paid-key spend estimates.

Google resets free daily quotas at midnight Pacific time, so free counts use the Pacific day. Spend caps
follow the owner's local calendar (local day and local month).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Literal
from zoneinfo import ZoneInfo

from jarvis.brain.replies import format_time
from jarvis.brain.types import Usage
from jarvis.config import JarvisConfig, ModelPrice
from jarvis.logging_setup import get_logger
from jarvis.storage.settings import AppSettings, KeyType

log = get_logger(__name__)

PACIFIC = ZoneInfo("America/Los_Angeles")
Period = Literal["day", "month"]
PERIODS: tuple[Period, ...] = ("month", "day")  # month first: it is the bigger promise (the credit)
_MINUTE = timedelta(seconds=60)
_FREE_WARN_RATIO = 0.10  # warn in the UI when 10% or less of the free daily requests are left


def utc_now() -> datetime:
    return datetime.now(UTC)


def estimate_cost(usage: Usage, price: ModelPrice) -> float:
    uncached = max(usage.input_tokens - usage.cached_tokens, 0)
    per_million = (uncached * price.input + usage.cached_tokens * price.cached
                   + usage.output_tokens * price.output)
    return per_million / 1e6


@dataclass(frozen=True)
class BudgetStatus:
    level: Literal["ok", "warn", "over"]
    period: Period | None
    spent_usd: float
    cap_usd: float


@dataclass(frozen=True)
class UsageSummary:
    key_type: KeyType
    text: str
    warn: bool
    requests_today: int
    request_limit: int | None
    today_usd: float
    month_usd: float
    daily_cap_usd: float
    monthly_cap_usd: float


def _ts(moment: datetime) -> str:
    """Fixed-width UTC timestamp, so string comparison in SQL orders correctly."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


class UsageMeter:
    def __init__(self, conn: sqlite3.Connection, config: JarvisConfig, settings: AppSettings, *,
                 clock: Callable[[], datetime] = utc_now, local_tz: tzinfo | None = None) -> None:
        self._conn = conn
        self._config = config
        self._settings = settings
        self._clock = clock
        self._local_tz = local_tz
        self._exhausted: dict[str, str] = {}  # model -> Pacific day it was reported used up
        self._warned: set[tuple[Period, str]] = set()

    # -- clocks -------------------------------------------------------------------------------------

    def _now(self) -> datetime:
        now = self._clock()
        return now if now.tzinfo is not None else now.replace(tzinfo=UTC)

    def _local(self, moment: datetime | None = None) -> datetime:
        moment = moment or self._now()
        return moment.astimezone(self._local_tz) if self._local_tz else moment.astimezone()

    def _pacific_day(self) -> str:
        return self._now().astimezone(PACIFIC).date().isoformat()

    def _period_key(self, period: Period) -> str:
        local = self._local()
        return local.date().isoformat() if period == "day" else local.strftime("%Y-%m")

    def next_reset(self) -> datetime:
        """The next midnight in California (when Google resets free daily quotas), in local time."""
        tomorrow: date = self._now().astimezone(PACIFIC).date() + timedelta(days=1)
        return self._local(datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=PACIFIC))

    # -- recording and prices -----------------------------------------------------------------------

    def price_for(self, model: str) -> ModelPrice:
        prices = self._config.models.prices
        if model in prices:
            return prices[model]
        log.warning("brain.unknown_model_price", model=model)
        return max(prices.values(), key=lambda p: p.output)

    def record(self, model: str, key_type: KeyType, usage: Usage, searches: int = 0) -> float:
        """Store one finished model request. Returns its estimated cost (free requests cost nothing).

        searches: Google Search queries the request ran; on paid keys those past the monthly free
        allowance cost search_usd_per_query each.
        """
        cost = 0.0
        if key_type == "paid":
            cost = estimate_cost(usage, self.price_for(model))
            if searches:
                models = self._config.models
                used = self.searches_this_month()
                free_left = max(models.free_searches_per_month - used, 0)
                cost += max(searches - free_left, 0) * models.search_usd_per_query
        now = self._now()
        local = self._local(now)
        self._conn.execute(
            "INSERT INTO brain_usage(ts, day_pt, day_local, month_local, model, key_type, tokens_in, "
            "tokens_cached, tokens_out, cost_usd, searches) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_ts(now), now.astimezone(PACIFIC).date().isoformat(), local.date().isoformat(),
             local.strftime("%Y-%m"), model, key_type, usage.input_tokens, usage.cached_tokens,
             usage.output_tokens, cost, searches),
        )
        self._conn.commit()
        return cost

    def searches_this_month(self) -> int:
        """Paid-key Google Search queries this local month (the free allowance is counted against it)."""
        row = self._conn.execute(
            "SELECT COALESCE(SUM(searches), 0) FROM brain_usage WHERE month_local = ? AND key_type = 'paid'",
            (self._period_key("month"),)).fetchone()
        return int(row[0])

    # -- free tier ----------------------------------------------------------------------------------

    def requests_today(self, model: str) -> int:
        """Free-key requests to `model` today (Pacific day). Paid requests use a separate quota."""
        row = self._conn.execute(
            "SELECT COUNT(*) FROM brain_usage WHERE model = ? AND day_pt = ? AND key_type = 'free'",
            (model, self._pacific_day()),
        ).fetchone()
        return int(row[0])

    def remaining_today(self, model: str) -> int | None:
        limit = self._config.models.free_limits.get(model)
        if limit is None:
            return None
        if self._exhausted.get(model) == self._pacific_day():
            return 0
        return max(limit.rpd - self.requests_today(model), 0)

    def is_exhausted(self, model: str) -> bool:
        return self.remaining_today(model) == 0

    def mark_exhausted(self, model: str) -> None:
        """Google said this model's free requests are used up; trust it until the next Pacific day."""
        self._exhausted[model] = self._pacific_day()

    def seconds_until_slot(self, model: str) -> float:
        """How long to wait before the next free request fits in the per-minute limit (0 = go now)."""
        limit = self._config.models.free_limits.get(model)
        if limit is None:
            return 0.0
        now = self._now()
        rows = self._conn.execute(
            "SELECT ts FROM brain_usage WHERE model = ? AND key_type = 'free' AND ts > ? ORDER BY ts",
            (model, _ts(now - _MINUTE)),
        ).fetchall()
        if len(rows) < limit.rpm:
            return 0.0
        oldest_blocking = datetime.fromisoformat(rows[len(rows) - limit.rpm][0])
        return max((oldest_blocking + _MINUTE - now).total_seconds(), 0.0)

    # -- paid spend ---------------------------------------------------------------------------------

    def spend_today(self) -> float:
        row = self._conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM brain_usage WHERE day_local = ?",
                                 (self._period_key("day"),)).fetchone()
        return float(row[0])

    def spend_month(self) -> float:
        row = self._conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM brain_usage WHERE month_local = ?",
                                 (self._period_key("month"),)).fetchone()
        return float(row[0])

    def _spent_and_cap(self, period: Period) -> tuple[float, float]:
        budget = self._config.budget
        if period == "month":
            return self.spend_month(), budget.monthly_usd
        return self.spend_today(), budget.daily_usd

    def periods_over(self) -> list[Period]:
        """Every period whose cap is reached and not approved, month first."""
        over: list[Period] = []
        for period in PERIODS:
            spent, cap = self._spent_and_cap(period)
            if spent >= cap and not self.overage_approved(period):
                over.append(period)
        return over

    def budget_status(self) -> BudgetStatus:
        for period in self.periods_over()[:1]:
            spent, cap = self._spent_and_cap(period)
            return BudgetStatus("over", period, spent, cap)
        for period in PERIODS:
            spent, cap = self._spent_and_cap(period)
            if spent >= self._config.budget.warn_ratio * cap and not self.overage_approved(period):
                return BudgetStatus("warn", period, spent, cap)
        spent, cap = self._spent_and_cap("month")
        return BudgetStatus("ok", None, spent, cap)

    def approve_overage(self, period: Period) -> None:
        self._settings.set(f"overage_ok_{period}", self._period_key(period))
        self._settings.set(f"overage_no_{period}", "")

    def overage_approved(self, period: Period) -> bool:
        return self._settings.get(f"overage_ok_{period}") == self._period_key(period)

    def decline_overage(self, period: Period) -> None:
        """The owner said no to going past the cap: the AI part stays off until the period resets."""
        self._settings.set(f"overage_no_{period}", self._period_key(period))

    def overage_declined(self, period: Period) -> bool:
        return self._settings.get(f"overage_no_{period}") == self._period_key(period)

    def should_warn(self, period: Period) -> bool:
        """True the first time it is asked in each period (one 80% notice per day and per month)."""
        key = (period, self._period_key(period))
        if key in self._warned:
            return False
        self._warned.add(key)
        return True

    # -- UI summary ---------------------------------------------------------------------------------

    def summary(self, key_type: KeyType, model: str) -> UsageSummary:
        budget = self._config.budget
        today, month = self.spend_today(), self.spend_month()
        used = self.requests_today(model)
        limit = self._config.models.free_limits.get(model)
        if key_type == "paid":
            text = (f"This month: ${month:.2f} of ${budget.monthly_usd:.2f} (estimated). "
                    f"Today: ${today:.2f} of ${budget.daily_usd:.2f}.")
            warn = self.budget_status().level != "ok"
        elif limit is not None:
            remaining = self.remaining_today(model) or 0
            text = (f"Gemini free: {remaining} of {limit.rpd} requests left today, "
                    f"resets {format_time(self.next_reset())}")
            warn = remaining <= limit.rpd * _FREE_WARN_RATIO
        else:
            text = f"Gemini free: {used} requests today"
            warn = False
        return UsageSummary(key_type, text, warn, used, limit.rpd if limit else None, today, month,
                            budget.daily_usd, budget.monthly_usd)
