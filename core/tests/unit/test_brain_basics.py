from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from jarvis.brain.language import detect_language
from jarvis.brain.prompt import build_system_prompt, stamp_user_text
from jarvis.brain.replies import REPLY_KEYS, format_date, format_time, reply
from jarvis.brain.types import Usage

IST = ZoneInfo("Asia/Kolkata")
TAMIL = re.compile("[\u0b80-\u0bff]")


@pytest.mark.parametrize(("text", "lang"), [
    ("What time is it?", "en"), ("time enna?", "tanglish"), ("Time Enna?", "tanglish"),
    ("மணி என்ன?", "ta"), ("open https://example.com பாரு", "ta"),
    ("10 nimishathula remind pannu", "tanglish"), ("battery evlo irukku", "tanglish"),
    ("Please send the report", "en"), ("remind me in 10 minutes to call amma", "en"),
    ("Can you open the downloads folder", "en"), ("", "en")])
def test_detect_language(text: str, lang: str) -> None:
    assert detect_language(text) == lang


SAMPLE: dict[str, object] = {
    "reset": "1:30 PM", "time": "1:25 PM", "date": "x", "battery": 80, "cpu": 10, "ram": 40,
    "disk": 120.5, "url": "https://youtube.com", "items": "a", "text": "call amma", "detail": "d",
    "deep": "Gemini Helium", "model": "Gemini 3.5 Flash Lite", "spent": "$0.85", "cap": "$1.00",
    "failed": "f"}


@pytest.mark.parametrize("lang", ["en", "ta", "tanglish"])
def test_every_reply_exists_in_every_language(lang: str) -> None:
    for key in REPLY_KEYS:
        out = reply(key, lang, **SAMPLE)  # type: ignore[arg-type]
        assert out.strip() and "{" not in out, key


@pytest.mark.parametrize("lang", ["en", "ta", "tanglish"])
def test_values_appear_in_replies(lang: str) -> None:
    assert "1:30 PM" in reply("daily_limit", lang, reset="1:30 PM")  # type: ignore[arg-type]
    assert "https://youtube.com" in reply("open_url", lang, url="https://youtube.com")  # type: ignore[arg-type]
    set_text = reply("reminder_set", lang, time="1:35 PM", text="call amma")  # type: ignore[arg-type]
    assert "1:35 PM" in set_text and "call amma" in set_text


def test_english_time_reply_starts_with_its() -> None:
    assert reply("time", "en", time="1:25 PM") == "It's 1:25 PM."


def test_tamil_is_tamil_script_and_tanglish_is_latin() -> None:
    for key in ("no_key", "help", "daily_limit", "reminders_none"):
        ta, tanglish, en = (reply(key, lang, reset="1:30 PM") for lang in ("ta", "tanglish", "en"))
        assert TAMIL.search(ta), key
        assert not TAMIL.search(tanglish) and tanglish != en, key


def test_unknown_reply_key_raises() -> None:
    with pytest.raises(KeyError):
        reply("nope", "en")


def test_dates_and_times() -> None:
    dt = datetime(2026, 12, 23, 13, 25, tzinfo=IST)
    assert format_time(dt) == "1:25 PM"
    assert format_time(dt.replace(hour=0, minute=5)) == "12:05 AM"
    assert format_time(dt.replace(hour=12, minute=0)) == "12:00 PM"
    assert format_date(dt, "ta") == "புதன், 23 டிசம்பர் 2026"
    assert format_date(dt, "en") == "Wednesday, 23 December 2026"
    assert format_date(dt, "tanglish") == "Wednesday, 23 December 2026"


def test_system_prompt_is_stable_and_has_the_rules() -> None:
    p = build_system_prompt("Jarvis")
    assert p == build_system_prompt("Jarvis")
    for needle in ("Jarvis", "Tanglish", "Tamil", "untrusted_data", "Windows", "Local time"):
        assert needle in p
    assert "Friday" in build_system_prompt("Friday")


def test_stamp_user_text() -> None:
    dt = datetime(2026, 12, 23, 13, 25, tzinfo=IST)
    assert stamp_user_text("hi", dt) == "[Local time: Wednesday 23 December 2026, 01:25 PM, UTC+05:30]\nhi"
    la = datetime(2026, 12, 23, 0, 5, tzinfo=ZoneInfo("America/Los_Angeles"))
    assert stamp_user_text("x", la) == "[Local time: Wednesday 23 December 2026, 12:05 AM, UTC-08:00]\nx"


def test_usage_adds_up() -> None:
    assert Usage(1, 2, 3) + Usage(10, 20, 30) == Usage(11, 22, 33)
