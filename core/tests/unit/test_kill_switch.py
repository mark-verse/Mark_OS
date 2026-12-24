"""Kill switch: Stop (typed, the button or the hotkey) cancels the turn, the command it runs and speech."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil
import pytest
from pydantic import BaseModel

from jarvis import secrets
from jarvis.brain.quick import is_stop_command
from jarvis.brain.services import BrainServices
from jarvis.brain.types import ToolCall
from jarvis.config import JarvisConfig
from jarvis.orchestrator.session import Session
from jarvis.orchestrator.state import AssistantState
from jarvis.server import events as ev
from jarvis.storage.db import open_database
from jarvis.voice.speaker import Speaker
from tests.fakes import FakeChatModel, text_reply, tool_reply


class Window:
    """Collects what the session sends, like the app window would receive it."""

    def __init__(self) -> None:
        self.events: list[BaseModel] = []

    async def send(self, event: BaseModel) -> None:
        self.events.append(event)

    def of(self, kind: type[BaseModel]) -> list[Any]:
        return [e for e in self.events if isinstance(e, kind)]

    def states(self) -> list[AssistantState]:
        return [e.payload.state for e in self.of(ev.StateChanged)]

    async def wait_for(self, check: Callable[[], bool], timeout_s: float = 10.0) -> None:
        for _ in range(int(timeout_s / 0.02)):
            if check():
                return
            await asyncio.sleep(0.02)
        raise AssertionError("timed out waiting")


def _session(tmp_path: Path, model: FakeChatModel, allow: list[str] | None = None) -> tuple[Session, Window]:
    config = JarvisConfig(safety={"allowed_roots": [str(tmp_path)], "allowlisted_commands": allow or []})
    conn: sqlite3.Connection = open_database(tmp_path / "j.db")
    services = BrainServices.create(config, conn, model_factory=lambda key, key_type: model)
    services.settings.set_key_type("paid")  # no free-key privacy cards in these tests
    secrets.set_secret(secrets.GEMINI_API_KEY, "AIza-test-key")
    window = Window()
    return Session(window.send, services), window


def _text(text: str) -> ev.UserText:
    return ev.UserText(payload=ev.UserTextPayload(text=text))


class FakeProc:
    def __init__(self) -> None:
        self.killed = False

    def poll(self) -> int | None:
        return -9 if self.killed else None

    def kill(self) -> None:
        self.killed = True


class SpeakingPlatform:
    def __init__(self) -> None:
        self.procs: list[FakeProc] = []

    def speak(self, text: str, fallback: str) -> FakeProc:
        self.procs.append(FakeProc())
        return self.procs[-1]


@pytest.mark.parametrize("text", ["stop", "Stop!", "STOP IT", "stop that", "cancel", "cancel that",
                                  "never mind", "Jarvis, stop", "stop now", "niruthu", "nirutthu",
                                  "stop pannu", "cancel pannunga", "நிறுத்து", "நிறுத்துங்கள்"])
def test_stop_words(text: str) -> None:
    assert is_stop_command(text)


@pytest.mark.parametrize("text", ["stop the music", "cancel my 3 pm meeting", "don't stop", "stopwatch",
                                  "how do I stop a process", "", "stop stop the build"])
def test_not_stop_words(text: str) -> None:
    assert not is_stop_command(text)


async def test_typing_stop_while_a_card_is_open_cancels(tmp_path: Path) -> None:
    doomed = tmp_path / "notes.txt"
    doomed.write_text("keep me")
    model = FakeChatModel([tool_reply(ToolCall("c1", "delete", {"paths": [str(doomed)]})),
                           text_reply("Deleted.")])
    session, window = _session(tmp_path, model)
    await session.handle(_text("delete notes.txt"))
    await window.wait_for(lambda: bool(window.of(ev.ApprovalRequested)))
    await session.handle(_text("stop"))
    assert doomed.exists()  # the card was answered No and the turn stopped
    assert window.states()[-2:] == [AssistantState.CANCELLED, AssistantState.IDLE]
    assert not [e for e in window.of(ev.Error) if e.payload.code == "busy"]
    assert len(model.calls) == 1  # the model was not asked again after Stop


def _gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE  # dead, waiting to be reaped
    except psutil.NoSuchProcess:
        return True


@pytest.mark.skipif(sys.platform == "win32", reason="uses a POSIX shell command")
async def test_cancel_kills_the_running_command_and_skips_later_steps(tmp_path: Path) -> None:
    pids = tmp_path / "pids.txt"
    command = f"sleep 30 & echo $$ $! > '{pids}'; wait"
    later = tmp_path / "later.txt"
    model = FakeChatModel([tool_reply(ToolCall("c1", "run_command", {"command": command})),
                           tool_reply(ToolCall("c2", "create_file", {"path": str(later), "content": "x"})),
                           text_reply("Done.")])
    session, window = _session(tmp_path, model, allow=[command])
    await session.handle(_text("start the long job"))
    await window.wait_for(lambda: pids.exists() and len(pids.read_text().split()) == 2)
    shell, child = (int(pid) for pid in pids.read_text().split())
    await session.handle(ev.Cancel())
    assert _gone(shell) and _gone(child)  # the shell and what it started
    assert not later.exists() and len(model.calls) == 1  # nothing ran after Stop
    assert window.states()[-2:] == [AssistantState.CANCELLED, AssistantState.IDLE]


async def test_cancel_stops_speech(tmp_path: Path) -> None:
    session, _ = _session(tmp_path, FakeChatModel([]))
    platform = SpeakingPlatform()
    speaker = Speaker(get_platform=lambda: platform)  # type: ignore[arg-type, return-value]
    session._services.speaker = speaker
    speaker.say("Reminder: call Mom")
    await session.handle(ev.Cancel())
    assert platform.procs[0].killed and not speaker.speaking


@pytest.mark.parametrize(("text", "expected"), [
    ("stop", "Nothing is running right now."),
    ("niruthu", "Ippo edhuvum nadakkala."),
    ("நிறுத்து", "இப்போது எதுவும் நடக்கவில்லை."),
])
async def test_stop_when_idle_says_nothing_is_running(tmp_path: Path, text: str, expected: str) -> None:
    model = FakeChatModel([])
    session, window = _session(tmp_path, model)
    await session.handle(_text(text))
    assert [e.payload.text for e in window.of(ev.AssistantDone)] == [expected]
    assert model.calls == [] and AssistantState.THINKING not in window.states()


async def test_stop_when_idle_silences_speech(tmp_path: Path) -> None:
    session, window = _session(tmp_path, FakeChatModel([]))
    platform = SpeakingPlatform()
    speaker = Speaker(get_platform=lambda: platform)  # type: ignore[arg-type, return-value]
    session._services.speaker = speaker
    speaker.say("Reminder: call Mom")
    await session.handle(_text("stop"))
    assert platform.procs[0].killed
    assert [e.payload.text for e in window.of(ev.AssistantDone)] == ["Stopped."]
