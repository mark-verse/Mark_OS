"""Reminder tools: create_reminder and cancel_reminder (Tier 1, undoable), list_reminders (Tier 0).

Storage only. Firing at the due time (OS notification + spoken reminder) arrives with the scheduler.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


class CreateReminderInput(BaseModel):
    text: str = Field(description="What to remind about", min_length=1, max_length=500)
    due_at: str = Field(description="ISO 8601 local date-time with offset, e.g. 2026-12-09T19:00:00+05:30")

    @field_validator("due_at")
    @classmethod
    def _future_iso(cls, value: str) -> str:
        due = datetime.fromisoformat(value)
        if due.tzinfo is None:
            due = due.astimezone()  # assume local time
        if due <= datetime.now(UTC):
            raise ValueError("due_at must be in the future")
        return due.isoformat()


class ReminderIdInput(BaseModel):
    reminder_id: str


class NoInput(BaseModel):
    pass


def register_reminder_tools(registry: ToolRegistry, conn: sqlite3.Connection) -> None:
    def _set_status(reminder_id: str, status: str) -> None:
        conn.execute("UPDATE reminders SET status = ? WHERE id = ?", (status, reminder_id))
        conn.commit()

    async def create_reminder(args: CreateReminderInput) -> ToolResult:
        reminder_id = uuid.uuid4().hex
        conn.execute("INSERT INTO reminders(id, text, due_at, status) VALUES (?, ?, ?, 'pending')",
                     (reminder_id, args.text, args.due_at))
        conn.commit()
        return ToolResult(summary=f"Reminder set for {args.due_at}: {args.text}",
                          data={"reminder_id": reminder_id}, inverse={"reminder_id": reminder_id,
                                                                    "restore": "cancelled"})

    async def cancel_reminder(args: ReminderIdInput) -> ToolResult:
        row = conn.execute("SELECT status FROM reminders WHERE id = ?", (args.reminder_id,)).fetchone()
        if row is None or row["status"] != "pending":
            raise ValueError("no pending reminder with that id")
        _set_status(args.reminder_id, "cancelled")
        return ToolResult(summary="Reminder cancelled.",
                          inverse={"reminder_id": args.reminder_id, "restore": "pending"})

    async def undo(inverse: dict[str, Any]) -> str:
        _set_status(str(inverse["reminder_id"]), str(inverse["restore"]))
        return "Reminder cancelled." if inverse["restore"] == "cancelled" else "Reminder restored."

    async def list_reminders(_: NoInput) -> ToolResult:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, text, due_at FROM reminders WHERE status = 'pending' ORDER BY due_at")]
        lines = "\n".join(f"{r['due_at']}: {r['text']} ({r['id']})" for r in rows) or "No reminders."
        return ToolResult(summary=lines, data=rows)

    registry.register(ToolSpec("create_reminder", "Set a reminder for a future time.", CreateReminderInput,
                               create_reminder, RiskTier.REVERSIBLE, reversible=True, undo_handler=undo,
                               timeout_s=5))
    registry.register(ToolSpec("cancel_reminder", "Cancel a pending reminder.", ReminderIdInput,
                               cancel_reminder, RiskTier.REVERSIBLE, reversible=True, undo_handler=undo,
                               timeout_s=5))
    registry.register(ToolSpec("list_reminders", "List pending reminders.", NoInput, list_reminders,
                               RiskTier.READ_ONLY, timeout_s=5))
