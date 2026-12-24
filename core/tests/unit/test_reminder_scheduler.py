from __future__ import annotations

import asyncio
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from jarvis.scheduler.reminders import ReminderScheduler
from jarvis.storage.db import open_database

IST = ZoneInfo("Asia/Kolkata")


class Notes:
    def __init__(self, windows: int = 1) -> None:
        self.windows = windows
        self.got: list[tuple[str, str]] = []

    async def notify(self, title: str, body: str) -> int:
        self.got.append((title, body))
        return self.windows


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    return open_database(tmp_path / "jarvis.db")


@pytest.fixture
def notes() -> Notes:
    return Notes()


def add(conn: sqlite3.Connection, text: str, minutes: float, status: str = "pending",
        tz: ZoneInfo = IST) -> str:
    reminder_id = uuid.uuid4().hex
    due = (datetime.now(UTC) + timedelta(minutes=minutes)).astimezone(tz)
    conn.execute("INSERT INTO reminders(id, text, due_at, status) VALUES (?, ?, ?, ?)",
                 (reminder_id, text, due.isoformat(), status))
    conn.commit()
    return reminder_id


def status(conn: sqlite3.Connection) -> str:
    return str(conn.execute("SELECT status FROM reminders").fetchone()[0])


async def test_due_reminder_fires_once(conn: sqlite3.Connection, notes: Notes) -> None:
    add(conn, "call amma", minutes=-1)
    s = ReminderScheduler(conn, notes.notify)
    assert await s.fire_due() == 1 and notes.got == [("Reminder", "call amma")]
    assert status(conn) == "fired" and await s.fire_due() == 0


async def test_future_reminder_waits(conn: sqlite3.Connection, notes: Notes) -> None:
    add(conn, "later", minutes=5)
    assert await ReminderScheduler(conn, notes.notify).fire_due() == 0 and status(conn) == "pending"


async def test_reminder_fires_when_the_clock_reaches_it(conn: sqlite3.Connection, notes: Notes) -> None:
    add(conn, "later", minutes=5, tz=ZoneInfo("America/Los_Angeles"))  # offsets differ from the clock's
    now = {"t": datetime.now(UTC)}
    s = ReminderScheduler(conn, notes.notify, clock=lambda: now["t"])
    assert await s.fire_due() == 0
    now["t"] += timedelta(minutes=6)
    assert await s.fire_due() == 1 and status(conn) == "fired"


async def test_no_window_keeps_it_pending(conn: sqlite3.Connection) -> None:
    add(conn, "x", minutes=-1)

    async def nobody(title: str, body: str) -> int:
        return 0

    assert await ReminderScheduler(conn, nobody).fire_due() == 0 and status(conn) == "pending"


async def test_cancelled_reminders_are_ignored(conn: sqlite3.Connection, notes: Notes) -> None:
    add(conn, "x", minutes=-1, status="cancelled")
    assert await ReminderScheduler(conn, notes.notify).fire_due() == 0 and notes.got == []


async def test_due_reminders_fire_in_due_order(conn: sqlite3.Connection, notes: Notes) -> None:
    add(conn, "second", minutes=-1)
    add(conn, "first", minutes=-10)
    assert await ReminderScheduler(conn, notes.notify).fire_due() == 2
    assert [body for _, body in notes.got] == ["first", "second"]


async def test_unreadable_time_is_set_aside(conn: sqlite3.Connection, notes: Notes) -> None:
    conn.execute("INSERT INTO reminders(id, text, due_at, status) "
                 "VALUES ('r1', 'x', 'not a time', 'pending')")
    conn.commit()
    assert await ReminderScheduler(conn, notes.notify).fire_due() == 0 and status(conn) == "invalid"


async def test_run_keeps_going_after_an_error(conn: sqlite3.Connection) -> None:
    add(conn, "call amma", minutes=-1)
    got: list[str] = []
    attempts = {"n": 0}

    async def flaky(title: str, body: str) -> int:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("window went away")
        got.append(body)
        return 1

    task = asyncio.create_task(ReminderScheduler(conn, flaky, interval_s=0).run())
    for _ in range(200):
        if got:
            break
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert got == ["call amma"] and status(conn) == "fired"


async def test_overlapping_checks_send_a_reminder_once(conn: sqlite3.Connection) -> None:
    add(conn, "call amma", minutes=-1)
    got: list[str] = []

    async def slow(title: str, body: str) -> int:
        got.append(body)
        await asyncio.sleep(0)  # the other check runs while this one is sending
        return 1

    s = ReminderScheduler(conn, slow)
    assert sum(await asyncio.gather(s.fire_due(), s.fire_due())) == 1 and got == ["call amma"]


class Alerts:
    def __init__(self, works: bool) -> None:
        self.works = works
        self.got: list[str] = []

    async def alert(self, text: str) -> bool:
        self.got.append(text)
        return self.works


async def test_reminder_fires_without_a_window_when_the_alert_works(conn: sqlite3.Connection) -> None:
    reminder_id = add(conn, "call Mom", minutes=-1)
    alerts = Alerts(works=True)
    scheduler = ReminderScheduler(conn, Notes(windows=0).notify, alert=alerts.alert)
    assert await scheduler.fire_due() == 1
    assert alerts.got == ["call Mom"]
    assert conn.execute("SELECT status FROM reminders WHERE id = ?", (reminder_id,)).fetchone()[0] == "fired"


async def test_reminder_stays_pending_when_nothing_delivered(conn: sqlite3.Connection) -> None:
    reminder_id = add(conn, "call Mom", minutes=-1)
    scheduler = ReminderScheduler(conn, Notes(windows=0).notify, alert=Alerts(works=False).alert)
    assert await scheduler.fire_due() == 0
    status = conn.execute("SELECT status FROM reminders WHERE id = ?", (reminder_id,)).fetchone()[0]
    assert status == "pending"


async def test_a_failing_alert_does_not_lose_the_reminder(conn: sqlite3.Connection) -> None:
    reminder_id = add(conn, "call Mom", minutes=-1)

    async def broken(text: str) -> bool:
        raise OSError("no notifications here")

    notes = Notes(windows=1)
    assert await ReminderScheduler(conn, notes.notify, alert=broken).fire_due() == 1  # the window got it
    assert conn.execute("SELECT status FROM reminders WHERE id = ?", (reminder_id,)).fetchone()[0] == "fired"

