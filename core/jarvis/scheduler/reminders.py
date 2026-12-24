"""Reminder alerts: a background loop that sends due reminders to every open JARVIS window (spec 7.10).

Each due reminder also goes to the alert (a Windows notification and a spoken line, as configured). A
reminder is done once a window got it or the alert worked; otherwise it stays pending and fires when a
window connects.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from jarvis.logging_setup import get_logger

log = get_logger(__name__)

Notify = Callable[[str, str], Awaitable[int]]  # (title, body) -> how many windows got it
Alert = Callable[[str], Awaitable[bool]]  # reminder text -> whether the owner was alerted outside a window


def utc_now() -> datetime:
    return datetime.now(UTC)


def _due(text: str) -> datetime | None:
    try:
        due = datetime.fromisoformat(text)
    except ValueError:
        return None
    return due if due.tzinfo is not None else due.astimezone()  # no offset: this PC's local time


class ReminderScheduler:
    def __init__(self, conn: sqlite3.Connection, notify: Notify, *, alert: Alert | None = None,
                 clock: Callable[[], datetime] = utc_now, interval_s: float = 15.0) -> None:
        self._conn = conn
        self._notify = notify
        self._alert = alert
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
            delivered = await self._notify("Reminder", text) > 0
            if await self._alerted(text) or delivered:
                self._set_status(reminder_id, "fired")
                fired += 1
        return fired

    async def _alerted(self, text: str) -> bool:
        if self._alert is None:
            return False
        try:
            return await self._alert(text)
        except Exception:  # noqa: BLE001 - a broken notification must not lose the reminder
            log.exception("reminder.alert_failed")
            return False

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
