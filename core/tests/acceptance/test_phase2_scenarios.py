"""Phase 2 acceptance: spec scenarios 2, 3, 6, 8, 9 and 11, end to end through the WebSocket server.

The AI is a scripted FakeChatModel and the platform is a fake, so nothing real opens, starts or speaks
(also when these tests run on Windows). Files live in a temporary home folder.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import Any

import psutil
import pytest
from fastapi.testclient import TestClient

import jarvis.platform
from jarvis import secrets
from jarvis.brain.types import ModelReply, ToolCall
from jarvis.config import JarvisConfig, SafetyConfig
from jarvis.platform.base import GenericPlatform
from jarvis.server.app import create_app
from jarvis.storage.db import open_database
from jarvis.storage.settings import AppSettings
from jarvis.tools import files_more
from tests.fakes import FakeChatModel, text_reply, tool_reply, write_minimal_pdf

TOKEN = "acceptance-token"
KEY = "AIzaSyA1234567890abcdefghijklmnopqrstuv"
Event = dict[str, Any]


# -- fakes ----------------------------------------------------------------------------------------------

class FakeSpeech:
    def __init__(self) -> None:
        self.killed_at: float | None = None

    def poll(self) -> int | None:
        return -9 if self.killed_at is not None else None

    def kill(self) -> None:
        self.killed_at = time.monotonic()


class FakePlatform(GenericPlatform):
    """Records what JARVIS asked the OS to do instead of doing it."""

    name = "fake"

    def __init__(self) -> None:
        self.opened: list[Path] = []
        self.apps: list[tuple[str, Path | None]] = []
        self.started: list[tuple[list[str], str | None]] = []
        self.toasts: list[tuple[str, str]] = []
        self.speech: list[tuple[str, FakeSpeech]] = []

    def open_path(self, path: Path) -> None:
        self.opened.append(Path(path))

    def open_app(self, name: str, path: Path | None, extra: Any) -> str:
        self.apps.append((name, path))
        return f"Opened {name}."

    def start_background(self, argv: list[str], cwd: str | None, env: dict[str, str]) -> int:
        self.started.append((argv, cwd))
        return 4242

    def show_notification(self, title: str, body: str) -> bool:
        self.toasts.append((title, body))
        return True

    def speak(self, text: str, fallback: str) -> Any:
        speech = FakeSpeech()
        self.speech.append((text, speech))
        return speech


class ScriptedModels:
    """The model factory: every model it makes answers from one shared script."""

    def __init__(self, script: list[ModelReply]) -> None:
        self.script: list[ModelReply | Exception] = list(script)
        self.models: list[FakeChatModel] = []

    def __call__(self, key: str, key_type: str) -> FakeChatModel:
        model = FakeChatModel([])
        model.replies = self.script
        self.models.append(model)
        return model

    @property
    def calls(self) -> int:
        return sum(len(m.calls) for m in self.models)


class Window:
    """One app window on the WebSocket: send events, read until something arrives."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws

    def send(self, kind: str, payload: dict[str, Any]) -> None:
        self.ws.send_text(json.dumps({"type": kind, "id": uuid.uuid4().hex, "payload": payload}))

    def until(self, done: Callable[[Event], bool], limit: int = 200) -> list[Event]:
        events: list[Event] = []
        while len(events) < limit:
            events.append(json.loads(self.ws.receive_text()))
            if done(events[-1]):
                return events
        raise AssertionError(f"never arrived; got {[e['type'] for e in events]}")

    def until_idle(self) -> list[Event]:
        return self.until(lambda e: e["type"] == "state_changed" and e["payload"]["state"] == "idle")

    def until_type(self, kind: str) -> list[Event]:
        return self.until(lambda e: e["type"] == kind)


def of(events: list[Event], kind: str) -> list[dict[str, Any]]:
    return [e["payload"] for e in events if e["type"] == kind]


@dataclass
class World:
    tmp: Path
    root: Path
    platform: FakePlatform
    db_path: Path
    models: ScriptedModels = field(default_factory=lambda: ScriptedModels([]))

    @contextmanager
    def client(self, script: list[ModelReply], allow: list[str] | None = None) -> Iterator[TestClient]:
        self.models = ScriptedModels(script)
        config = JarvisConfig(safety=SafetyConfig(allowed_roots=[str(self.root)],
                                                  allowlisted_commands=allow or []))
        with TestClient(create_app(config, TOKEN, db_path=self.db_path, model_factory=self.models)) as client:
            yield client

    @contextmanager
    def window(self, client: TestClient) -> Iterator[Window]:
        with client.websocket_connect("/ws") as ws:
            window = Window(ws)
            window.send("auth", {"token": TOKEN})
            assert window.until_type("auth_ok")[-1]["payload"]["has_api_key"] is True
            window.until_type("usage_updated")  # after sign-in: the current state (idle), then the usage line
            yield window

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    root = tmp_path / "home"
    for name in ("Downloads", "Documents", "Projects"):
        (root / name).mkdir(parents=True)
    platform = FakePlatform()
    monkeypatch.setattr(jarvis.platform, "_override", platform)
    secrets.set_secret(secrets.GEMINI_API_KEY, KEY)
    db_path = tmp_path / "jarvis.db"
    AppSettings(open_database(db_path)).set_key_type("paid")  # paid keys have no privacy cards
    return World(tmp_path, root, platform, db_path)


def _tree(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*")}


def _wait_for(check: Callable[[], bool], timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        time.sleep(0.02)


# -- scenario 2 -------------------------------------------------------------------------------------------

def test_scenario_2_organize_downloads_then_undo_that(world: World) -> None:
    downloads = world.root / "Downloads"
    for name in ("lease.pdf", "beach.jpg", "cat.png"):
        (downloads / name).write_text(name)
    before = _tree(downloads)
    pdfs, images = downloads / "PDFs", downloads / "Images"
    steps = ["Look at what is in Downloads", "Make a folder for each file type",
             "Move each file into its folder"]
    plan = [{"text": steps[0], "status": "done"}, {"text": steps[1], "status": "active"},
            {"text": steps[2], "status": "pending"}]
    script = [
        tool_reply(ToolCall("p1", "update_plan", {"steps": plan}),
                   ToolCall("c1", "list_dir", {"path": str(downloads)})),
        tool_reply(ToolCall("c2", "create_folder", {"path": str(pdfs)}),
                   ToolCall("c3", "create_folder", {"path": str(images)})),
        tool_reply(*[ToolCall(f"c{n}", "move", {"source": str(downloads / name), "destination": str(folder)})
                     for n, name, folder in ((4, "lease.pdf", pdfs), (5, "beach.jpg", images),
                                             (6, "cat.png", images))]),
        tool_reply(ToolCall("p2", "update_plan", {"steps": [{"text": s, "status": "done"} for s in steps]})),
        text_reply("Sorted 3 files: 1 PDF into PDFs and 2 pictures into Images."),
    ]
    with world.client(script) as client, world.window(client) as window:
        window.send("user_text", {"text": "Organize my Downloads folder by file type."})
        events = window.until_idle()
        assert not of(events, "approval_requested")  # Tier 1: no confirmation cards
        plans = of(events, "plan_updated")
        statuses = [[s["status"] for s in p["steps"]] for p in plans]
        assert statuses == [["done", "active", "pending"], ["done"] * 3]
        finished = of(events, "tool_finished")
        assert [f["status"] for f in finished] == ["ok"] * 6
        assert all(f["undoable"] and f["audit_id"] for f in finished[1:])  # folders and moves can be undone
        assert _tree(downloads) == {"PDFs", "PDFs/lease.pdf", "Images", "Images/beach.jpg", "Images/cat.png"}
        logged = world.db().execute("SELECT tool, status FROM tool_calls WHERE tool = 'move'").fetchall()
        assert [tuple(r) for r in logged] == [("move", "ok")] * 3  # every move is in the activity log

        window.send("user_text", {"text": "undo that"})
        reply = of(window.until_idle(), "assistant_done")[-1]
        assert reply["text"].startswith("Done, I undid that") and reply["stop_reason"] == "quick_command"
    assert _tree(downloads) == before  # everything is back where it was


# -- scenario 3 -------------------------------------------------------------------------------------------

def test_scenario_3_delete_tmp_files_after_approval(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    projects = world.root / "Projects"
    (projects / "site").mkdir()
    tmp_files = [projects / "build.tmp", projects / "site" / "cache.tmp"]
    for path in tmp_files:
        path.write_text("scratch")
    keep = projects / "site" / "index.html"
    keep.write_text("<html></html>")
    recycle_bin = world.tmp / "RecycleBin"
    recycle_bin.mkdir()
    monkeypatch.setattr(files_more, "send2trash", lambda p: Path(p).rename(recycle_bin / Path(p).name))
    script = [
        tool_reply(ToolCall("c1", "search_files", {"path": str(projects), "name_pattern": "*.tmp"})),
        tool_reply(ToolCall("c2", "delete", {"paths": [str(p) for p in tmp_files]})),
        text_reply("Moved 2 .tmp files to the Recycle Bin."),
    ]
    with world.client(script) as client, world.window(client) as window:
        window.send("user_text", {"text": "Delete the .tmp files in my Projects folder."})
        events = window.until_type("approval_requested")
        listing = of(events, "tool_finished")[0]["summary"]
        assert "build.tmp" in listing and "cache.tmp" in listing and "index.html" not in listing
        card = of(events, "approval_requested")[0]
        assert card["tool"] == "delete" and card["risk_tier"] == 2
        assert "Recycle Bin" in card["preview"] and all(p.name in card["preview"] for p in tmp_files)
        assert all(p.exists() for p in tmp_files)  # nothing is touched while the card is open
        window.send("approval_response", {"request_id": card["request_id"], "choice": "approve"})
        events = window.until_idle()
        assert of(events, "tool_finished")[-1]["status"] == "ok"
    assert not any(p.exists() for p in tmp_files) and keep.exists()
    assert sorted(p.name for p in recycle_bin.iterdir()) == ["build.tmp", "cache.tmp"]  # to the trash only


# -- scenario 6 -------------------------------------------------------------------------------------------

def _set_mtime(path: Path, day: date) -> None:
    stamp = datetime.combine(day, clock_time(12)).timestamp()
    os.utime(path, (stamp, stamp))


def test_scenario_6_find_the_lease_pdf_and_open_it(world: World) -> None:
    downloads = world.root / "Downloads"
    last_month_end = date.today().replace(day=1) - timedelta(days=1)
    last_month_start = last_month_end.replace(day=1)
    lease = downloads / "scan_0042.pdf"
    write_minimal_pdf(lease, ["Residential Lease Agreement", "Rent is 25000 a month"])
    _set_mtime(lease, last_month_start + timedelta(days=10))
    invoice = downloads / "invoice.pdf"  # last month, but not a lease
    write_minimal_pdf(invoice, ["Invoice for the internet bill"])
    _set_mtime(invoice, last_month_start + timedelta(days=12))
    old_lease = downloads / "old_lease.pdf"  # a lease, but from an earlier month
    write_minimal_pdf(old_lease, ["Lease Agreement 2024"])
    _set_mtime(old_lease, last_month_start - timedelta(days=20))
    search = {"path": str(world.root), "name_pattern": "*.pdf", "content_contains": "lease",
              "modified_after": last_month_start.isoformat(), "modified_before": last_month_end.isoformat()}
    script = [
        tool_reply(ToolCall("c1", "search_files", search)),
        tool_reply(ToolCall("c2", "open_file", {"path": str(lease)})),
        text_reply("Found it: scan_0042.pdf, a residential lease. It's open now."),
    ]
    with world.client(script) as client, world.window(client) as window:
        window.send("user_text", {"text": "Find the lease PDF I downloaded last month."})
        events = window.until_idle()
    found = of(events, "tool_finished")[0]["summary"]
    assert found.startswith("1 match") and "scan_0042.pdf" in found
    assert "invoice.pdf" not in found and "old_lease.pdf" not in found  # by content and by date
    sent_to_ai = world.models.models[0].calls[1]["history"][-1]["results"][0][1]
    assert sent_to_ai.startswith("[ok] <untrusted_data>\n1 match")  # file text reaches the AI marked as data
    assert not of(events, "approval_requested")
    assert world.platform.opened == [lease]


# -- scenario 8 -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("allowlisted", [False, True], ids=["asks first", "allowlisted runs at once"])
def test_scenario_8_open_vs_code_and_start_the_dev_server(world: World, allowlisted: bool) -> None:
    project = world.root / "Projects" / "site"
    project.mkdir()
    (project / "package.json").write_text("{}")
    script = [
        tool_reply(ToolCall("c1", "open_app", {"app": "VS Code", "path": str(project)})),
        tool_reply(ToolCall("c2", "run_command", {"command": "npm run dev", "cwd": str(project),
                                                  "background": True})),
        text_reply("VS Code is open, and the dev server is starting in its own window."),
    ]
    with world.client(script, allow=["npm run dev"] if allowlisted else None) as client, \
            world.window(client) as window:
        window.send("user_text", {"text": "Open VS Code with my project and start the dev server."})
        if allowlisted:
            events = window.until_idle()
            assert not of(events, "approval_requested")
        else:
            events = window.until_type("approval_requested")
            card = of(events, "approval_requested")[0]
            assert card["tool"] == "run_command"
            assert card["readback"] == "Run the command: npm run dev. Confirm?"
            assert [name for name, _ in world.platform.apps] == ["VS Code"]  # opened without a card (Tier 1)
            assert world.platform.started == []  # the dev server waits for the answer
            window.send("approval_response", {"request_id": card["request_id"], "choice": "approve"})
            events += window.until_idle()
    assert [(name, Path(path).resolve() if path else None) for name, path in world.platform.apps] == \
        [("VS Code", project.resolve())]
    argv, cwd = world.platform.started[0]
    assert argv[-1] == "npm run dev" and Path(cwd or "").resolve() == project.resolve()
    finished = of(events, "tool_finished")
    assert [f["status"] for f in finished] == ["ok", "ok"] and "process id 4242" in finished[1]["summary"]


# -- scenario 9 -------------------------------------------------------------------------------------------

def test_scenario_9_reminder_at_7_pm_notifies_and_speaks(world: World) -> None:
    with world.client([]) as client:
        with world.window(client) as window:
            window.send("user_text", {"text": "Remind me to call Mom at 7 pm."})
            reply = of(window.until_idle(), "assistant_done")[-1]
            assert "7:00 PM" in reply["text"] and reply["stop_reason"] == "quick_command"
        row = world.db().execute("SELECT text, due_at, status FROM reminders").fetchone()
        due = datetime.fromisoformat(row["due_at"]).astimezone()
        assert (row["text"], due.hour, due.minute, row["status"]) == ("call Mom", 19, 0, "pending")
        assert world.platform.toasts == [] and world.platform.speech == []  # nothing before 7 pm

        # 7 pm arrives: the reminder's time is now in the past when the next check runs.
        with world.db() as db:
            just_passed = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
            db.execute("UPDATE reminders SET due_at = ?", (just_passed,))
        with world.window(client) as window:  # a window opening runs the check at once
            note = of(window.until_type("notification"), "notification")[-1]
            assert (note["title"], note["body"]) == ("Reminder", "call Mom")
            _wait_for(lambda: bool(world.platform.speech))
    assert world.platform.toasts == [("Reminder", "call Mom")]  # the Windows notification
    assert [text for text, _ in world.platform.speech] == ["Reminder: call Mom"]  # said aloud
    assert world.db().execute("SELECT status FROM reminders").fetchone()[0] == "fired"


# -- scenario 11 ------------------------------------------------------------------------------------------

def _gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX shell command")
def test_scenario_11_stop_mid_task(world: World) -> None:
    pids = world.tmp / "pids.txt"
    command = f"sleep 30 & echo $$ $! > '{pids}'; wait"
    too_late = world.root / "Documents" / "too-late.txt"
    script = [
        tool_reply(ToolCall("c1", "run_command", {"command": command})),
        tool_reply(ToolCall("c2", "create_file", {"path": str(too_late), "content": "should never exist"})),
        text_reply("Done."),
    ]
    # A reminder is being read aloud when Stop comes (it is due as soon as the core starts).
    with world.db() as db:
        db.execute("INSERT INTO reminders(id, text, due_at) VALUES (?, ?, ?)",
                   ("r1", "stretch", (datetime.now(UTC) - timedelta(minutes=1)).isoformat()))
    with world.client(script, allow=[command]) as client, world.window(client) as window:
        _wait_for(lambda: bool(world.platform.speech))
        speech = world.platform.speech[0][1]
        window.send("user_text", {"text": "start the long job"})
        _wait_for(lambda: pids.exists() and len(pids.read_text().split()) == 2)
        shell, child = (int(pid) for pid in pids.read_text().split())

        stop_sent = time.monotonic()
        window.send("user_text", {"text": "Stop!"})
        events = window.until_idle()
        assert speech.killed_at is not None and speech.killed_at - stop_sent < 0.3  # speech stops in 300 ms
        states = [e["payload"]["state"] for e in events if e["type"] == "state_changed"]
        assert states[-2:] == ["cancelled", "idle"]
        assert _gone(shell) and _gone(child)  # the running command and what it started are killed
    assert not too_late.exists() and world.models.calls == 1  # nothing further executed
