"""Quick commands: common requests answered on this PC without the AI, in English, Tamil and Tanglish.

Matching is strict on purpose: a pattern must cover the whole message (after trimming spaces and trailing
?, . or !). Anything not matched with confidence goes to the AI. Quick commands still run their tools
through the ToolExecutor, with ai_sharing="none" because nothing they read is sent to a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from jarvis.brain.language import Lang, detect_language
from jarvis.brain.replies import format_date, format_time, reply
from jarvis.safety.policy import RequestContext
from jarvis.tools.executor import ToolExecutor, UndoReport

Intent = Literal["time", "date", "system", "open_url", "list_reminders", "create_reminder", "help",
                 "undo"]


@dataclass(frozen=True)
class QuickMatch:
    intent: Intent
    lang: Lang
    args: dict[str, Any] = field(default_factory=dict)


def _full(*alternatives: str) -> re.Pattern[str]:
    return re.compile(r"^(?:" + "|".join(alternatives) + r")$", re.IGNORECASE)


def _each(*alternatives: str) -> tuple[re.Pattern[str], ...]:
    """One anchored pattern per alternative, for alternatives that reuse group names."""
    return tuple(_full(alternative) for alternative in alternatives)


def _first(patterns: tuple[re.Pattern[str], ...], text: str) -> re.Match[str] | None:
    for pattern in patterns:
        match = pattern.match(text)
        if match:
            return match
    return None


# -- simple intents ----------------------------------------------------------------------------------

_SIMPLE: list[tuple[Intent, re.Pattern[str]]] = [
    ("time", _full(
        r"what time is it(?: now)?", r"what(?:'s| is) the time(?: now)?", r"(?:tell me )?the time(?: now)?",
        r"current time", r"time now",
        r"(?:ippo |ippa )?(?:time|mani|neram) (?:enna|evlo|ennachu)(?: aachu)?",
        r"(?:ippo |ippa )?enna (?:time|mani)(?: aachu)?",
        r"(?:இப்போது |இப்ப )?(?:மணி|நேரம்) (?:என்ன|எத்தனை)(?: ஆச்சு| ஆகிறது)?",
    )),
    ("date", _full(
        r"(?:what(?:'s| is) )?(?:the )?date(?: today)?", r"(?:what(?:'s| is) )?today'?s date",
        r"what day is (?:it|today)(?: today)?",
        r"(?:inniki|innikku|innaiku|innaikku) (?:date|thethi|thedhi)(?: enna)?",
        r"(?:inniki |innikku |innaiku |innaikku )?enna (?:date|thethi|thedhi|kizhamai)",
        r"(?:date|thethi|thedhi) enna",
        r"(?:இன்று |இன்னைக்கு |இன்றைய )?(?:என்ன )?தேதி(?: என்ன)?", r"இன்று என்ன கிழமை",
    )),
    ("system", _full(
        r"system (?:status|info|information|stats)", r"(?:pc|computer|laptop) status",
        r"battery(?: level| status| percentage)?", r"how much battery(?: is left| left)?",
        r"what(?:'s| is) (?:my |the )?battery(?: level)?",
        r"(?:battery|charge|charging|system(?: status)?|laptop|pc) "
        r"(?:evlo|evvalavu|enna|eppadi|epdi)(?: irukku| irukka| iruku)?",
        r"(?:பேட்டரி|சார்ஜ்|சிஸ்டம்)(?: நிலை)?(?: எவ்வளவு| என்ன)?(?: இருக்கு| இருக்கிறது)?",
    )),
    ("list_reminders", _full(
        r"(?:show|list|read|tell)(?: me)? (?:my |all |all my )?(?:the )?(?:pending |upcoming )?reminders",
        r"(?:what are )?my reminders", r"what reminders do i have", r"(?:do i have )?any reminders",
        r"(?:en |enoda |ennoda )?reminders? (?:enna|kaattu|kaatu|sollu|list pannu|irukka|irukku)(?: irukku)?",
        r"(?:என் |எனது )?நினைவூட்டல்(?:கள்|களை)(?: காட்டு| என்ன| சொல்லு)?",
    )),
    ("undo", _full(
        r"undo", r"undo (?:that|it|this|the last (?:thing|action|step|change))",
        r"undo what you (?:just )?did", r"(?:reverse|revert) (?:that|it|the last (?:thing|action|change))",
        r"take (?:that|it) back", r"put (?:it|them|everything) back",
        r"(?:adha |idha |athai |adhai )?undo (?:pannu|pannunga|panni vidu|pannidu)",
        r"(?:adha |idha |athai |adhai )?thirumba (?:maathu|mathu|maathidu|maathunga|vechidu|vaichidu)",
        r"(?:pazhaya|munnadi) (?:padi|maathiri|mathiri) (?:maathu|mathu|vechidu|vaichidu)",
        r"(?:அதை |இதை )?செயல்தவிர்(?:க்கவும்|த்திடு|த்துவிடு)?",
        r"(?:அதை |இதை )?திரும்பப் ?பெறு(?:ங்கள்)?",
        r"(?:பழைய|முந்தைய) (?:நிலைக்கு|படி) (?:மாற்று|வை)(?:ங்கள்)?",
    )),
    ("help", _full(
        r"what can you do(?: for me)?", r"help", r"how can you help(?: me)?", r"what can i ask(?: you)?",
        r"(?:nee |neenga |unaku |unakku |ungalaala )?enna(?: ellam)? (?:panna|seyya) mudiyum",
        r"help (?:pannu|venum)",
        r"(?:நீ |நீங்கள் |உன்னால் |உங்களால் )?என்ன(?: எல்லாம்)? (?:செய்ய|பண்ண) முடியும்", r"உதவி",
    )),
]

# -- open a web page ---------------------------------------------------------------------------------

_URL = r"(?P<url>https?://\S+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/\S*)?)"
_OPEN_URL = _each(
    r"(?:open|go to|launch|visit|browse(?: to)?) " + _URL,
    _URL + r" (?:open|open pannu|open pannunga|open panni kaattu|thira|thirangal)",
    _URL + r"(?:ஐ)? (?:திற|திறந்து காட்டு|திறக்கவும்)",
)
# A bare name ending in a file extension is a file, not a web site ("open report.pdf" goes to the AI).
_FILE_EXTENSIONS = frozenset({
    "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "rtf", "odt", "jpg", "jpeg", "png",
    "gif", "bmp", "svg", "webp", "mp3", "wav", "mp4", "mkv", "avi", "mov", "zip", "rar", "exe", "msi",
    "bat", "cmd", "ps1", "py", "js", "ts", "json", "xml", "ini", "log", "md", "lnk", "html", "htm",
})

# -- set a reminder ----------------------------------------------------------------------------------

_MINUTE_WORDS = r"(?:minutes?|mins?)"
_HOUR_WORDS = r"(?:hours?|hrs?)"
_REMIND_EN = _each(
    r"remind me (?:in|after) (?P<n>\d+) (?P<unit>" + _MINUTE_WORDS + "|" + _HOUR_WORDS
    + r") (?:to|that|about) (?P<text>.+)",
    r"remind me (?:to|that|about) (?P<text>.+?) (?:in|after) (?P<n>\d+) (?P<unit>" + _MINUTE_WORDS + "|"
    + _HOUR_WORDS + r")",
    r"(?:in|after) (?P<n>\d+) (?P<unit>" + _MINUTE_WORDS + "|" + _HOUR_WORDS
    + r"),? remind me (?:to|that|about) (?P<text>.+)",
)
_TANGLISH_MINUTES = r"(?:nimishathula|nimishattula|nimishathil|nimisham kalichu|minutes? ?la|mins? ?la)"
_TANGLISH_HOURS = r"(?:mani nerathula|mani nerathil|mani neram kalichu|manineram kalichu|hours? ?la|hrs? ?la)"
_REMIND_TANGLISH = _each(
    r"(?P<n>\d+) (?P<unit>" + _TANGLISH_MINUTES + "|" + _TANGLISH_HOURS + r") (?P<text>.+?) "
    r"(?:nu |apdinu )?remind (?:pannu|pannunga|panni vidu|panna sollu)",
)
_TAMIL_MINUTES = r"(?:நிமிடத்தில்|நிமிடங்களில்|நிமிடம் கழித்து|நிமிடத்துல)"
_TAMIL_HOURS = r"(?:மணி நேரத்தில்|மணிநேரத்தில்|மணி நேரம் கழித்து|மணி நேரத்துல)"
_REMIND_TAMIL = _each(
    r"(?P<n>\d+) (?P<unit>" + _TAMIL_MINUTES + "|" + _TAMIL_HOURS + r") (?P<text>.+?) (?:என்று )?"
    r"நினைவூட்டு(?:ங்கள்|வும்)?",
)
_MAX_MINUTES = 7 * 24 * 60  # a week; anything further goes to the AI
_HOUR_UNITS = re.compile(r"hour|hr|mani|மணி", re.IGNORECASE)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).rstrip("?.!").strip()


def _as_url(raw: str) -> str | None:
    if re.match(r"https?://", raw, re.IGNORECASE):
        return raw
    host = raw.split("/", 1)[0]
    if host.rsplit(".", 1)[-1].lower() in _FILE_EXTENSIONS:
        return None
    return "https://" + raw


def _reminder(text: str, now: datetime) -> dict[str, Any] | None:
    for patterns in (_REMIND_EN, _REMIND_TANGLISH, _REMIND_TAMIL):
        match = _first(patterns, text)
        if match is None:
            continue
        amount = int(match.group("n"))
        minutes = amount * 60 if _HOUR_UNITS.search(match.group("unit")) else amount
        what = match.group("text").strip()
        if not 1 <= minutes <= _MAX_MINUTES or not what:
            return None
        local_now = now if now.tzinfo is not None else now.astimezone()
        due = (local_now + timedelta(minutes=minutes)).replace(microsecond=0)
        return {"text": what, "due_at": due.isoformat()}
    return None


def match_quick(text: str, now: datetime) -> QuickMatch | None:
    cleaned = _normalize(text)
    if not cleaned:
        return None
    lang = detect_language(cleaned)
    for intent, pattern in _SIMPLE:
        if pattern.match(cleaned):
            return QuickMatch(intent, lang)
    opened = _first(_OPEN_URL, cleaned)
    if opened:
        url = _as_url(opened.group("url"))
        return QuickMatch("open_url", lang, {"url": url}) if url else None
    reminder = _reminder(cleaned, now)
    if reminder:
        return QuickMatch("create_reminder", lang, reminder)
    return None


# -- running a match ---------------------------------------------------------------------------------


def undo_reply(report: UndoReport, lang: Lang) -> str:
    """What JARVIS says after "undo that", in the owner's language (the step lines stay as written)."""
    done, failed = "\n".join(report.undone), "\n".join(report.failed)
    if report.nothing:
        return reply("undo_nothing", lang)
    if not report.failed:
        return reply("undo_done", lang, items=done)
    if not report.undone:
        return reply("undo_failed", lang, failed=failed)
    return reply("undo_partial", lang, items=done, failed=failed)


def _local(iso: Any, now: datetime) -> datetime:
    try:
        moment = datetime.fromisoformat(str(iso))
    except ValueError:
        return now
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment.astimezone(now.tzinfo) if now.tzinfo is not None else moment


def _when(moment: datetime, now: datetime, lang: Lang) -> str:
    """A time today is just the time; another day also gets its date."""
    if moment.date() == now.date():
        return format_time(moment)
    return f"{format_time(moment)}, {format_date(moment, lang)}"


async def run_quick(match: QuickMatch, executor: ToolExecutor, user_text: str, now: datetime) -> str:
    lang = match.lang
    if match.intent == "help":
        return reply("help", lang)
    if match.intent == "undo":
        return undo_reply(await executor.undo_request(), lang)
    ctx = RequestContext(user_text=user_text, ai_sharing="none")
    tool = {"time": "get_datetime", "date": "get_datetime", "system": "system_info",
            "open_url": "open_url", "list_reminders": "list_reminders",
            "create_reminder": "create_reminder"}[match.intent]
    result = await executor.execute(tool, dict(match.args), ctx)
    if result.status != "ok":
        return reply("tool_failed", lang, detail=result.summary)
    data = result.data
    info: dict[str, Any] = data if isinstance(data, dict) else {}

    if match.intent in ("time", "date"):
        moment = _local(info.get("iso"), now)
        if match.intent == "time":
            return reply("time", lang, time=format_time(moment))
        return reply("date", lang, date=format_date(moment, lang))
    if match.intent == "system":
        cpu, ram = round(float(info.get("cpu_percent", 0))), round(float(info.get("ram_percent", 0)))
        disk = info.get("disk_free_gb", 0)
        battery = info.get("battery_percent")
        if battery is None:
            return reply("system_no_battery", lang, cpu=cpu, ram=ram, disk=disk)
        return reply("system", lang, battery=round(float(battery)), cpu=cpu, ram=ram, disk=disk)
    if match.intent == "open_url":
        return reply("open_url", lang, url=match.args["url"])
    if match.intent == "list_reminders":
        rows = data if isinstance(data, list) else []
        if not rows:
            return reply("reminders_none", lang)
        items = "\n".join(f"- {_when(_local(row.get('due_at'), now), now, lang)}: {row.get('text', '')}"
                          for row in rows)
        return reply("reminders_list", lang, items=items)
    due = _local(match.args["due_at"], now)
    return reply("reminder_set", lang, time=_when(due, now, lang), text=match.args["text"])
