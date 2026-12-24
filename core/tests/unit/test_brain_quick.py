from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.brain.quick import match_quick, next_clock_time, run_quick
from jarvis.brain.replies import format_time
from jarvis.config import JarvisConfig
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.tools.catalog import build_registry
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ExecutionResult, ToolExecutor

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 23, 13, 25, tzinfo=IST)


class SpyExecutor:
    def __init__(self, *results: ExecutionResult) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    async def execute(self, name: str, args: dict[str, Any], ctx: RequestContext,
                      reason: str = "") -> ExecutionResult:
        self.calls.append((name, args, ctx.ai_sharing))
        return self.results.pop(0)


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return open_database(tmp_path / "jarvis.db")


@pytest.fixture
def executor_with_db(tmp_path: Path, conn: sqlite3.Connection) -> ToolExecutor:
    async def approve(_: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome("approve")

    return ToolExecutor(build_registry(JarvisConfig(), conn), PolicyEngine(PathGuard([tmp_path])),
                        AuditLog(conn), UndoJournal(conn), approve)


@pytest.mark.parametrize(("text", "intent", "lang"), [
    ("what time is it", "time", "en"), ("What's the time?", "time", "en"), ("time enna", "time", "tanglish"),
    ("mani enna", "time", "tanglish"), ("மணி என்ன", "time", "ta"), ("நேரம் என்ன?", "time", "ta"),
    ("what's the date today", "date", "en"), ("Today's date", "date", "en"),
    ("inniki date enna", "date", "tanglish"), ("இன்று தேதி என்ன", "date", "ta"),
    ("system status", "system", "en"), ("battery evlo irukku", "system", "tanglish"),
    ("பேட்டரி எவ்வளவு", "system", "ta"), ("show my reminders", "list_reminders", "en"),
    ("reminders enna", "list_reminders", "tanglish"), ("நினைவூட்டல்கள் காட்டு", "list_reminders", "ta"),
    ("what can you do", "help", "en"), ("enna panna mudiyum", "help", "tanglish"),
    ("நீ என்ன செய்ய முடியும்", "help", "ta"), ("  what time is it?!  ", "time", "en")])
def test_match_intents(text: str, intent: str, lang: str) -> None:
    m = match_quick(text, NOW)
    assert m is not None and (m.intent, m.lang) == (intent, lang)


@pytest.mark.parametrize(("text", "url"), [("open youtube.com", "https://youtube.com"),
                                           ("open https://example.com/a?b=1", "https://example.com/a?b=1"),
                                           ("Open www.Google.com/Maps", "https://www.Google.com/Maps"),
                                           ("youtube.com open pannu", "https://youtube.com"),
                                           ("youtube.com திற", "https://youtube.com")])
def test_open_url(text: str, url: str) -> None:
    m = match_quick(text, NOW)
    assert m is not None and m.intent == "open_url" and m.args == {"url": url}


@pytest.mark.parametrize(("text", "lang", "reminder", "due"), [
    ("remind me in 10 minutes to call amma", "en", "call amma", "2026-12-23T13:35:00+05:30"),
    ("remind me in 2 hours to check the oven", "en", "check the oven", "2026-12-23T15:25:00+05:30"),
    ("Remind me to stretch in 1 minute.", "en", "stretch", "2026-12-23T13:26:00+05:30"),
    ("10 nimishathula amma ku call pannanum nu remind pannu", "tanglish", "amma ku call pannanum",
     "2026-12-23T13:35:00+05:30"),
    ("10 நிமிடத்தில் அம்மாவை அழைக்க நினைவூட்டு", "ta", "அம்மாவை அழைக்க", "2026-12-23T13:35:00+05:30")])
def test_reminders(text: str, lang: str, reminder: str, due: str) -> None:
    m = match_quick(text, NOW)
    assert m is not None
    assert (m.intent, m.lang, m.args) == ("create_reminder", lang, {"text": reminder, "due_at": due})


@pytest.mark.parametrize("text", ["open the report I wrote yesterday and summarize it",
                                  "what time does the bank open tomorrow?", "remind me later",
                                  "delete my files", "", "open report.pdf", "remind me in 0 minutes to x",
                                  "remind me in 99999 hours to x", "what's the time in London"])
def test_no_match(text: str) -> None:
    assert match_quick(text, NOW) is None


def test_registry_has_every_tool(conn: sqlite3.Connection) -> None:
    names = {t.name for t in build_registry(JarvisConfig(), conn).available()}
    assert {"list_dir", "read_file", "delete", "read_clipboard", "open_url", "get_datetime", "system_info",
            "create_reminder", "list_reminders", "run_command", "fetch_page"} <= names


async def test_run_quick_uses_local_context_and_language() -> None:
    spy = SpyExecutor(ExecutionResult("ok", "x", "id", {"iso": NOW.isoformat()}))
    m = match_quick("time enna", NOW)
    assert m is not None
    text = await run_quick(m, spy, "time enna", NOW)  # type: ignore[arg-type]
    assert spy.calls == [("get_datetime", {}, "none")] and "1:25 PM" in text


async def test_run_quick_date_in_tamil() -> None:
    spy = SpyExecutor(ExecutionResult("ok", "x", "id", {"iso": NOW.isoformat()}))
    m = match_quick("இன்று தேதி என்ன", NOW)
    assert m is not None
    text = await run_quick(m, spy, "இன்று தேதி என்ன", NOW)  # type: ignore[arg-type]
    assert "டிசம்பர்" in text and "23" in text


async def test_run_quick_system_with_and_without_battery() -> None:
    info = {"cpu_percent": 12.3, "ram_percent": 45.6, "disk_free_gb": 120.5, "battery_percent": 87.0,
            "plugged_in": True}
    spy = SpyExecutor(ExecutionResult("ok", "x", "id", info),
                      ExecutionResult("ok", "x", "id", {**info, "battery_percent": None, "plugged_in": None}))
    m = match_quick("system status", NOW)
    assert m is not None
    assert await run_quick(m, spy, "system status", NOW) == \
        "Battery 87%, CPU 12%, RAM 46%, 120.5 GB free on the main drive."  # type: ignore[arg-type]
    assert await run_quick(m, spy, "system status", NOW) == \
        "CPU 12%, RAM 46%, 120.5 GB free on the main drive. No battery found."  # type: ignore[arg-type]


async def test_run_quick_reports_tool_failure() -> None:
    spy = SpyExecutor(ExecutionResult("error", "no browser"))
    m = match_quick("open youtube.com", NOW)
    assert m is not None
    assert await run_quick(m, spy, "open youtube.com", NOW) == "That didn't work: no browser"  # type: ignore[arg-type]
    assert spy.calls == [("open_url", {"url": "https://youtube.com"}, "none")]


async def test_help_needs_no_tool() -> None:
    spy = SpyExecutor()
    m = match_quick("what can you do", NOW)
    assert m is not None
    assert "time" in await run_quick(m, spy, "what can you do", NOW)  # type: ignore[arg-type]
    assert spy.calls == []


async def test_run_quick_creates_and_lists_reminders(executor_with_db: ToolExecutor,
                                                     conn: sqlite3.Connection) -> None:
    now = datetime.now(IST).replace(second=0, microsecond=0)
    text = "remind me in 10 minutes to call amma"
    m = match_quick(text, now)
    assert m is not None
    reply_text = await run_quick(m, executor_with_db, text, now)
    assert tuple(conn.execute("SELECT text, status FROM reminders").fetchone()) == ("call amma", "pending")
    assert format_time(now + timedelta(minutes=10)) in reply_text

    listing = match_quick("show my reminders", now)
    assert listing is not None
    listed = await run_quick(listing, executor_with_db, "show my reminders", now)
    assert "call amma" in listed and format_time(now + timedelta(minutes=10)) in listed


async def test_listing_with_no_reminders(executor_with_db: ToolExecutor) -> None:
    m = match_quick("reminders enna", NOW)
    assert m is not None
    assert await run_quick(m, executor_with_db, "reminders enna", NOW) == \
        "Ungalukku reminders edhuvum illa."


@pytest.mark.parametrize(("text", "lang"), [
    ("undo", "en"), ("Undo that", "en"), ("undo it", "en"), ("undo the last thing", "en"),
    ("reverse that", "en"), ("take that back", "en"), ("undo what you just did", "en"),
    ("adha undo pannu", "tanglish"), ("undo pannu", "tanglish"), ("thirumba maathu", "tanglish"),
    ("செயல்தவிர்", "ta"), ("அதை திரும்பப் பெறு", "ta")])
def test_undo_phrases_match(text: str, lang: str) -> None:
    m = match_quick(text, NOW)
    assert m is not None and (m.intent, m.lang) == ("undo", lang)


@pytest.mark.parametrize("text", ["undo the changes in my report", "how do I undo in Word?"])
def test_undo_needs_the_whole_message(text: str) -> None:
    assert match_quick(text, NOW) is None


async def test_undo_quick_reply(executor_with_db: ToolExecutor, conn: sqlite3.Connection) -> None:
    now = datetime.now(IST).replace(second=0, microsecond=0)
    nothing = match_quick("undo that", now)
    assert nothing is not None
    assert await run_quick(nothing, executor_with_db, "undo that", now) == "There's nothing to undo."

    created = match_quick("remind me in 10 minutes to call amma", now)
    assert created is not None
    await run_quick(created, executor_with_db, "remind me in 10 minutes to call amma", now)
    undo = match_quick("adha undo pannu", now)
    assert undo is not None
    answer = await run_quick(undo, executor_with_db, "adha undo pannu", now)
    assert answer.startswith("Seri, adha undo panniten") and "Reminder cancelled." in answer
    assert conn.execute("SELECT status FROM reminders").fetchone()[0] == "cancelled"


# -- reminders at a clock time ----------------------------------------------------------------------------

CLOCK_NOW = datetime(2026, 12, 23, 15, 0, tzinfo=IST)


@pytest.mark.parametrize(("text", "lang", "reminder", "due"), [
    ("remind me to call Mom at 7 pm", "en", "call Mom", "2026-12-23T19:00:00+05:30"),
    ("at 7:30 am remind me to take tablets", "en", "take tablets", "2026-12-24T07:30:00+05:30"),
    ("remind me to pay rent tomorrow at 9 am", "en", "pay rent", "2026-12-24T09:00:00+05:30"),
    ("remind me to pay rent at 9 am tomorrow", "en", "pay rent", "2026-12-24T09:00:00+05:30"),
    ("remind me to stretch at 7", "en", "stretch", "2026-12-23T19:00:00+05:30"),
    ("remind me to sleep at 12 am", "en", "sleep", "2026-12-24T00:00:00+05:30"),
    ("remind me at 12 pm to eat", "en", "eat", "2026-12-24T12:00:00+05:30"),
    ("Remind me at 6.45pm to leave.", "en", "leave", "2026-12-23T18:45:00+05:30"),
    ("remind me at 19:30 to watch the match", "en", "watch the match", "2026-12-23T19:30:00+05:30"),
    ("tomorrow at 8 a.m. remind me to water the plants", "en", "water the plants",
     "2026-12-24T08:00:00+05:30"),
    ("saayangaalam 7 manikku Amma ku call pannanum nu remind pannu", "tanglish", "Amma ku call pannanum",
     "2026-12-23T19:00:00+05:30"),
    ("naalaikku kaalai 9 manikku rent kattanum nu remind pannu", "tanglish", "rent kattanum",
     "2026-12-24T09:00:00+05:30"),
    ("மாலை 7 மணிக்கு அம்மாவை அழைக்க நினைவூட்டு", "ta", "அம்மாவை அழைக்க", "2026-12-23T19:00:00+05:30"),
    ("நாளை காலை 9 மணிக்கு வாடகை கட்ட நினைவூட்டு", "ta", "வாடகை கட்ட", "2026-12-24T09:00:00+05:30"),
])
def test_clock_time_reminders(text: str, lang: str, reminder: str, due: str) -> None:
    m = match_quick(text, CLOCK_NOW)
    assert m is not None
    assert (m.intent, m.lang, m.args) == ("create_reminder", lang, {"text": reminder, "due_at": due})


def test_a_clock_time_that_has_passed_today_means_tomorrow() -> None:
    evening = CLOCK_NOW.replace(hour=20)
    m = match_quick("remind me to call Mom at 7 pm", evening)
    assert m is not None and m.args["due_at"] == "2026-12-24T19:00:00+05:30"
    later = match_quick("remind me to stretch at 7", evening)  # no am or pm: the next time 7 comes round
    assert later is not None and later.args["due_at"] == "2026-12-24T07:00:00+05:30"


@pytest.mark.parametrize("text", ["remind me at 13 pm to x", "remind me at 0 am to x",
                                  "remind me at 7:75 pm to x", "remind me to x at 25",
                                  "remind me to look at 3 files", "remind me to call at"])
def test_impossible_clock_times_go_to_the_ai(text: str) -> None:
    assert match_quick(text, CLOCK_NOW) is None


@pytest.mark.parametrize(("hour", "minute", "meridiem", "day", "expected"), [
    (12, 0, "am", None, "2026-12-24T00:00"),
    (12, 0, "pm", None, "2026-12-24T12:00"),
    (12, 0, None, None, "2026-12-24T00:00"),  # 12 with no am or pm: midnight comes round first
    (3, 0, "pm", None, "2026-12-24T15:00"),  # it is 3 pm now, so the next 3 pm is tomorrow
    (7, 0, None, "tomorrow", "2026-12-24T07:00"),
    (7, 0, "am", "today", None),  # already past today
    (10, 0, "night", None, "2026-12-23T22:00"),
    (12, 0, "night", None, "2026-12-24T00:00"),
    (2, 0, "night", None, "2026-12-24T02:00"),
    (13, 0, "pm", None, None),
    (7, 60, "pm", None, None),
])
def test_next_clock_time(hour: int, minute: int, meridiem: str | None, day: str | None,
                         expected: str | None) -> None:
    due = next_clock_time(CLOCK_NOW, hour, minute, meridiem, day)
    assert (due.isoformat(timespec="minutes")[:16] if due else None) == expected

