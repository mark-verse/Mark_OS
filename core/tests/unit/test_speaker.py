"""Speaker: one spoken line at a time, stoppable at once."""

from __future__ import annotations

from jarvis.platform.base import GenericPlatform
from jarvis.voice.speaker import Speaker


class FakeProc:
    def __init__(self) -> None:
        self.killed = False

    def poll(self) -> int | None:
        return -9 if self.killed else None

    def kill(self) -> None:
        self.killed = True


class FakePlatform:
    def __init__(self) -> None:
        self.spoken: list[tuple[str, str]] = []
        self.procs: list[FakeProc] = []

    def speak(self, text: str, fallback: str) -> FakeProc:
        self.spoken.append((text, fallback))
        self.procs.append(FakeProc())
        return self.procs[-1]


def test_stop_kills_the_speech_process() -> None:
    platform = FakePlatform()
    speaker = Speaker(get_platform=lambda: platform)  # type: ignore[arg-type, return-value]
    speaker.say("Reminder: call Mom")
    assert speaker.speaking
    speaker.stop()
    assert platform.procs[0].killed and not speaker.speaking


def test_new_speech_replaces_the_old_one() -> None:
    platform = FakePlatform()
    speaker = Speaker(get_platform=lambda: platform)  # type: ignore[arg-type, return-value]
    speaker.say("one")
    speaker.say("two", fallback="2")
    assert platform.procs[0].killed and not platform.procs[1].killed
    assert speaker.speaking and platform.spoken == [("one", "one"), ("two", "2")]


def test_stopping_in_silence_is_harmless() -> None:
    speaker = Speaker(get_platform=lambda: FakePlatform())  # type: ignore[arg-type, return-value]
    speaker.stop()
    assert not speaker.speaking


def test_nothing_is_spoken_where_speech_is_not_available() -> None:
    speaker = Speaker(get_platform=GenericPlatform)
    speaker.say("hello")
    assert not speaker.speaking
