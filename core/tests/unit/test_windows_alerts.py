"""Windows notifications and speech: the text goes to PowerShell on stdin, never on the command line."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from jarvis.platform import windows
from jarvis.platform.windows import WindowsPlatform

TRICKY = 'call "Mom" & pay $rent; `whoami` அம்மா'


def test_notification_text_goes_through_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen["argv"], seen["kwargs"] = argv, kwargs
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(windows.subprocess, "run", fake_run)
    assert WindowsPlatform().show_notification("Reminder", TRICKY) is True
    argv = " ".join(seen["argv"])
    assert seen["argv"][0] == "powershell.exe" and "Mom" not in argv and "rent" not in argv
    assert json.loads(seen["kwargs"]["input"]) == {"title": "Reminder", "body": TRICKY}
    assert seen["kwargs"]["creationflags"] == 0x08000000  # no console window flashes up


@pytest.mark.parametrize("outcome", [1, FileNotFoundError("powershell.exe"),
                                     subprocess.TimeoutExpired("powershell.exe", 15)])
def test_a_failed_notification_returns_false(monkeypatch: pytest.MonkeyPatch, outcome: object) -> None:
    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if isinstance(outcome, BaseException):
            raise outcome
        return subprocess.CompletedProcess(argv, int(outcome), b"", b"error")  # type: ignore[call-overload]

    monkeypatch.setattr(windows.subprocess, "run", fake_run)
    assert WindowsPlatform().show_notification("Reminder", "x") is False


class FakeStdin:
    def __init__(self) -> None:
        self.data = b""
        self.closed = False

    def write(self, data: bytes) -> int:
        self.data += data
        return len(data)

    def close(self) -> None:
        self.closed = True


def test_speech_text_goes_through_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[Any] = []

    class FakePopen:
        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            self.argv, self.kwargs, self.stdin = argv, kwargs, FakeStdin()
            made.append(self)

    monkeypatch.setattr(windows.subprocess, "Popen", FakePopen)
    proc = WindowsPlatform().speak(TRICKY, "You have a reminder.")
    assert proc is made[0]
    argv = " ".join(made[0].argv)
    assert made[0].argv[0] == "powershell.exe" and "Mom" not in argv and "reminder" not in argv
    assert json.loads(made[0].stdin.data) == {"text": TRICKY, "fallback": "You have a reminder."}
    assert made[0].stdin.closed and made[0].kwargs["stdin"] is subprocess.PIPE


def test_speech_that_cannot_start_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(argv: list[str], **kwargs: Any) -> None:
        raise FileNotFoundError("powershell.exe")

    monkeypatch.setattr(windows.subprocess, "Popen", missing)
    assert WindowsPlatform().speak("hello", "hello") is None
