"""Shell command classification for cmd.exe, PowerShell and POSIX shells.

Order: forbidden patterns (Tier 3) win, then user-allowlisted exact commands, then the
built-in read-only allowlist (Tier 0), otherwise Tier 2 (needs approval).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from jarvis.safety.tiers import RiskTier

_I = re.IGNORECASE


@dataclass(frozen=True)
class ShellVerdict:
    tier: RiskTier
    reason: str


_FORBIDDEN: list[tuple[re.Pattern[str], str]] = [
    # Permanent deletion: deletions must go through the delete tool (OS trash).
    (re.compile(r"(^|[\s;&|(])(rm|rmdir|unlink|shred)(\s|$)", _I), "permanent deletion"),
    (re.compile(r"(^|[\s;&|(])(del|erase|rd)(\s|$)", _I), "permanent deletion"),
    (re.compile(r"\b(remove-item|ri)\b", _I), "permanent deletion"),
    (re.compile(r"\bclear-recyclebin\b|\$recycle\.bin", _I), "emptying the trash"),
    (re.compile(r"\bfind\b.*\s-delete\b", _I), "permanent deletion"),
    # Disks.
    (re.compile(r"(^|[\s;&|])format(\.com)?\s+[a-z]:", _I), "disk formatting"),
    (re.compile(r"\b(mkfs(\.\w+)?|diskpart|fdisk|parted|sfdisk|wipefs)\b", _I), "disk partitioning"),
    (re.compile(r"\b(format-volume|clear-disk|initialize-disk|new-partition|remove-partition)\b", _I),
     "disk formatting"),
    (re.compile(r"\bdd\b.*\bof=", _I), "raw disk write"),
    (re.compile(r"\bcipher\s+/w", _I), "disk wipe"),
    # Privilege elevation.
    (re.compile(r"(^|[\s;&|])(sudo|doas|su|runas|gsudo)(\s|$)", _I), "privilege elevation"),
    (re.compile(r"-verb\s+runas", _I), "privilege elevation"),
    # Security software, firewall, updates.
    (re.compile(r"set-mppreference\b.*-disable", _I), "disabling security software"),
    (re.compile(r"netsh\s+(adv)?firewall\b.*\b(off|disable)", _I), "disabling the firewall"),
    (re.compile(r"\b(stop-service|set-service|sc(\.exe)?\s+(stop|config|delete))\b.*"
                r"\b(windefend|wuauserv|mpssvc|wscsvc|sense|bits)\b", _I),
     "disabling security software or updates"),
    (re.compile(r"\b(ufw\s+disable|systemctl\s+(stop|disable)\s+\S*firewall)", _I),
     "disabling the firewall"),
    (re.compile(r"\bbcdedit\b", _I), "changing boot configuration"),
    (re.compile(r"\breg(\.exe)?\s+(add|delete|import)\s+hklm", _I), "writing system registry"),
    # Download piped into a shell.
    (re.compile(r"\b(curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)\b[^|]*\|\s*"
                r"(sh|bash|zsh|dash|iex|invoke-expression|powershell|pwsh|cmd|python)\b", _I),
     "piping a downloaded script into a shell"),
    (re.compile(r"\b(iex|invoke-expression)\b.*\b(downloadstring|iwr|irm|invoke-webrequest|"
                r"invoke-restmethod|net\.webclient)\b", _I),
     "executing downloaded code"),
    (re.compile(r"(bash|sh)\s+<\(\s*(curl|wget)", _I), "executing downloaded code"),
    (re.compile(r"-(e|enc|encodedcommand)\s+[A-Za-z0-9+/=]{20,}", _I), "obfuscated encoded command"),
    # Credential stores.
    (re.compile(r"(\.ssh|\.aws|\.gnupg|\.azure|\.kube)([\\/]|\b)", _I), "reading credential stores"),
    (re.compile(r"\b(cmdkey|vaultcmd)\b|login data|logins\.json|key[34]\.db|\.kdbx\b", _I),
     "reading credential stores"),
    (re.compile(r"\b(mimikatz|lsass|sekurlsa)\b", _I), "credential theft tooling"),
    # Writing to OS system directories.
    (re.compile(r"(>|copy|move|xcopy|robocopy|set-content|add-content|out-file|new-item|mv|cp|tee)"
                r".*([a-z]:\\windows|\\system32|[a-z]:\\program files)", _I),
     "writing to OS system directories"),
    (re.compile(r"(>|\bmv\b|\bcp\b|\btee\b).*\s/(etc|usr|bin|sbin|boot|system|library)/", _I),
     "writing to OS system directories"),
    (re.compile(r"\b(shutdown|stop-computer|restart-computer)\b.*(/f|-force)", _I),
     "forced shutdown may lose unsaved work"),
]

_CHAINING = re.compile(r"(\|\||&&|[|;&<>`]|\$\(|%[^%\s]+%)")

_READ_ONLY_EXACT = {"pwd", "whoami", "hostname", "date /t", "time /t", "ver", "cd", "get-location",
                    "get-date", "systeminfo", "ipconfig", "git status", "git branch",
                    "python --version", "node --version", "npm --version", "git --version"}
_READ_ONLY_PREFIXES = ("ls", "dir", "cat", "type", "echo", "tree", "where", "which", "get-childitem",
                       "gci", "get-content", "gc", "get-item", "git log", "git diff", "git show",
                       "git status", "git branch", "head", "tail", "wc", "file", "stat",
                       "get-process", "tasklist", "test-path", "resolve-path")


def _normalize(command: str) -> str:
    return " ".join(command.strip().split())


def _is_read_only(command: str) -> bool:
    lowered = _normalize(command).lower()
    if not lowered or _CHAINING.search(lowered):
        return False
    if lowered in _READ_ONLY_EXACT:
        return True
    return any(lowered == p or lowered.startswith(p + " ") for p in _READ_ONLY_PREFIXES)


def classify_command(command: str, user_allowlist: list[str] | None = None) -> ShellVerdict:
    """Classify a shell command into a risk tier. Never pass a string to a shell unchecked."""
    if "\x00" in command or not command.strip():
        return ShellVerdict(RiskTier.FORBIDDEN, "empty or malformed command")
    for pattern, reason in _FORBIDDEN:
        if pattern.search(command):
            return ShellVerdict(RiskTier.FORBIDDEN, reason)
    normalized = _normalize(command)
    if user_allowlist and normalized in {_normalize(c) for c in user_allowlist}:
        return ShellVerdict(RiskTier.READ_ONLY, "exact command allowlisted by you")
    if _is_read_only(command):
        return ShellVerdict(RiskTier.READ_ONLY, "read-only allowlisted command")
    return ShellVerdict(RiskTier.CONSEQUENTIAL, "not on the read-only allowlist; needs approval")
