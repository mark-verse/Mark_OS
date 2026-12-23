"""Reminder alerts: a background loop that sends due reminders to every open JARVIS window (spec 7.10).

If no window is connected, a due reminder stays pending and fires when one connects.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from jarvis.logging_setup import get_logger

log = get_logger(__name__)

Notify = Callable[[str, str], Awaitable[int]]  # (title, body) -> how many windows got it


def utc_now() -> datetime:
    return datetime.now(UTC)


def _due(text: str) -> datetime | None:
    try:
        due = datetime.fromisoformat(text)
    except ValueError:
        return None
    return due if due.tzinfo is not None else due.astimezone()  # no offset: this PC's local time


class ReminderScheduler:
    def __init__(self, conn: sqlite3.Connection, notify: Notify, *,
                 clock: Callable[[], datetime] = utc_now, interval_s: float = 15.0) -> None:
        self._conn = conn
        self._notify = notify
        self._clock = clock
        self._interval_s = interval_s
        self._lock = asyncio.Lock()  # a check on connect may overlap the timed one

    async def fire_due(self) -> int:
        """Send every pending reminder that is due. Returns how many were delivered and marked fired."""
        async with self._lock:
            return await self._fire_due()

    async def _fire_due(self) -> int:
        now = self._clock()
        due: list[tuple[datetime, str, str]] = []
        for row in self._conn.execute("SELECT id, text, due_at FROM reminders WHERE status = 'pending'"):
            when = _due(str(row["due_at"]))
            if when is None:
                log.warning("reminder.bad_time", reminder_id=row["id"])
                self._set_status(str(row["id"]), "invalid")  # never fixable; stop checking it
            elif when <= now:
                due.append((when, str(row["id"]), str(row["text"])))

        fired = 0
        for _, reminder_id, text in sorted(due):
            if await self._notify("Reminder", text) > 0:
                self._set_status(reminder_id, "fired")
                fired += 1
        return fired

    async def run(self) -> None:
        while True:
            try:
                await self.fire_due()
            except Exception:  # noqa: BLE001 - the loop must survive anything a single check hits
                log.exception("reminder.check_failed")
            await asyncio.sleep(self._interval_s)

    def _set_status(self, reminder_id: str, status: str) -> None:
        self._conn.execute("UPDATE reminders SET status = ? WHERE id = ?", (status, reminder_id))
        self._conn.commit()
