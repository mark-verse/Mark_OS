"""Policy engine: the single gate every tool call passes before it executes."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from jarvis.safety.path_guard import PathGuard
from jarvis.safety.shell_policy import classify_command
from jarvis.safety.tiers import Decision, RiskTier, decision_for_tier

MAX_EMAIL_RECIPIENTS = 10
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_URL = re.compile(r"https?://[^\s\"'<>]+", re.I)
_PATH_KEYS = {"path", "paths", "source", "destination", "src", "dst", "folder", "directory",
              "file", "files", "cwd"}
_EXFIL_TOOLS = {"send_email", "reply_email", "forward_email", "fetch_page", "browser_submit",
                "browser_fill", "open_url", "web_search"}
_EXECUTABLE_SUFFIXES = {".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse",
                        ".wsf", ".wsh", ".hta", ".msi", ".msp", ".scr", ".lnk", ".pif", ".cpl", ".jar",
                        ".reg", ".url", ".appref-ms"}
_NEVER_ALWAYS_ALLOW = {"send_email", "reply_email", "forward_email", "delete"}
# Tools that take a path away from where it is (the argument keys that name what is taken).
_ROOT_PROTECTED: dict[str, tuple[str, ...]] = {"move": ("source",), "rename": ("path",), "delete": ("paths",)}

# Who sees tool output: Google's free tier (may be reviewed by people), a paid key, or nobody (stays local).
AiSharing = Literal["free", "paid", "none"]
PRIVATE_DATA_KINDS = frozenset({"file_content", "clipboard", "command_output", "email", "screen"})


@dataclass(frozen=True)
class ToolMeta:
    name: str
    risk_tier: RiskTier
    reversible: bool = False
    private_data: str | None = None  # one of PRIVATE_DATA_KINDS when the output holds private data


@dataclass
class RequestContext:
    """Per-request safety state."""

    user_text: str = ""
    untrusted_context: bool = False  # set once web/email/file content entered the context
    named_destinations: set[str] = field(default_factory=set)
    ai_sharing: AiSharing = "free"  # fail closed: assume the free tier unless told otherwise
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)  # groups this request's actions

    def __post_init__(self) -> None:
        found = _EMAIL.findall(self.user_text) + _URL.findall(self.user_text)
        self.named_destinations |= {d.lower() for d in found}


@dataclass(frozen=True)
class GateResult:
    decision: Decision
    tier: RiskTier
    reasons: list[str]
    untrusted_warning: bool = False
    allow_always_option: bool = False


class PolicyEngine:
    def __init__(self, path_guard: PathGuard, shell_allowlist: list[str] | None = None) -> None:
        self.path_guard = path_guard
        self.shell_allowlist = shell_allowlist or []

    def evaluate(self, tool: ToolMeta, args: dict[str, Any], ctx: RequestContext) -> GateResult:
        tier = tool.risk_tier
        reasons: list[str] = [f"{tool.name} is tier {int(tier)} by default"]

        if tool.name == "run_command":
            verdict = classify_command(str(args.get("command", "")), self.shell_allowlist)
            tier, reasons = verdict.tier, [verdict.reason]

        for key, value in args.items():
            if key.lower() not in _PATH_KEYS or value is None:
                continue
            for item in value if isinstance(value, list) else [value]:
                pv = self.path_guard.check(str(item))
                if not pv.allowed:  # sensitive, system, or outside the allowed roots
                    tier = RiskTier.FORBIDDEN
                    reasons.append(f"{key}: {pv.reason}")

        for key in _ROOT_PROTECTED.get(tool.name, ()):  # moving an allowed folder away breaks the setup
            value = args.get(key)
            items = value if isinstance(value, list) else [value]
            if any(self.path_guard.is_root(str(item)) for item in items if item is not None):
                tier = RiskTier.FORBIDDEN
                reasons.append(f"{key}: one of your allowed folders cannot itself be moved, renamed or "
                               "deleted")

        if tool.name in {"open_file", "open_app"} and tier < RiskTier.CONSEQUENTIAL:
            suffix = "." + str(args.get("path", "")).rsplit(".", 1)[-1].lower() if "." in str(
                args.get("path", "")) else ""
            if suffix in _EXECUTABLE_SUFFIXES:
                tier = RiskTier.CONSEQUENTIAL
                reasons.append(f"opening a {suffix} file runs code")

        recipients = _collect_recipients(args)
        if len(recipients) > MAX_EMAIL_RECIPIENTS:
            tier = RiskTier.FORBIDDEN
            reasons.append(f"emailing {len(recipients)} recipients (limit {MAX_EMAIL_RECIPIENTS})")

        if tool.name in _EXFIL_TOOLS and tier < RiskTier.FORBIDDEN:
            destinations = recipients | {u.lower() for u in _URL.findall(_flatten(args))}
            unnamed = {d for d in destinations if d not in ctx.named_destinations}
            if unnamed and tool.name not in {"web_search", "fetch_page", "open_url"}:
                tier = max(tier, RiskTier.CONSEQUENTIAL)
                reasons.append("sends data to a destination you did not name in this request")
            if unnamed and ctx.untrusted_context:
                tier = max(tier, RiskTier.CONSEQUENTIAL)
                reasons.append("destination appeared after reading untrusted content")

        no_output = tool.name == "run_command" and bool(args.get("background"))  # nothing returns to the AI
        if tool.private_data and tier < RiskTier.FORBIDDEN and not no_output:
            privacy = _privacy_reason(tool.private_data, ctx.ai_sharing)
            if privacy:
                tier = max(tier, RiskTier.CONSEQUENTIAL)
                reasons.append(privacy)

        decision = decision_for_tier(tier)
        untrusted_warning = ctx.untrusted_context and decision is Decision.ASK
        allow_always = (
            decision is Decision.ASK
            and tool.name not in _NEVER_ALWAYS_ALLOW
            and not ctx.untrusted_context
        )
        return GateResult(decision, tier, reasons, untrusted_warning, allow_always)


def _privacy_reason(kind: str, sharing: AiSharing) -> str | None:
    """Why a card is needed before this private output reaches the AI, or None when it is fine."""
    if kind == "screen":
        return None if sharing == "none" else "shares your screen with the AI"
    if sharing == "free":
        return f"sends this {kind.replace('_', ' ')} to Google's free Gemini tier, where people may review it"
    return None


def _flatten(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())
    if isinstance(value, list | tuple | set):
        return " ".join(_flatten(v) for v in value)
    return str(value)


def _collect_recipients(args: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for key in ("to", "cc", "bcc", "recipients"):
        if key in args:
            found |= {e.lower() for e in _EMAIL.findall(_flatten(args[key]))}
    return found
