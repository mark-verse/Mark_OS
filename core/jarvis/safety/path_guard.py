"""Filesystem guard: real paths only, inside allowed roots, never sensitive locations."""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path

from jarvis.safety.tiers import RiskTier

SENSITIVE_DIR_NAMES = {".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".password-store",
                       "keychains", "1password", "bitwarden", "keepass", "keepassxc"}
SENSITIVE_SUBPATHS = [
    ("microsoft", "credentials"), ("microsoft", "protect"), ("microsoft", "vault"),
    ("google", "chrome", "user data"), ("microsoft", "edge", "user data"),
    ("bravesoftware", "brave-browser", "user data"), ("mozilla", "firefox", "profiles"),
]
SENSITIVE_FILE_GLOBS = ["id_rsa*", "id_ed25519*", "id_ecdsa*", "*.kdbx", "*.pem", "*.pfx", "*.p12",
                        "login data", "cookies", "logins.json", "key3.db", "key4.db", ".env",
                        ".netrc", ".git-credentials", "credentials"]
SYSTEM_DIRS = [r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)", r"C:\ProgramData",
               "/etc", "/usr", "/bin", "/sbin", "/boot", "/System", "/Library"]


@dataclass(frozen=True)
class PathVerdict:
    allowed: bool
    tier: RiskTier | None  # FORBIDDEN for sensitive/system paths, None otherwise
    resolved: Path | None
    reason: str


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _within(child: Path, root: Path) -> bool:
    child_n, root_n = _norm(child), _norm(root)
    return child_n == root_n or child_n.startswith(root_n.rstrip("\\/") + os.sep)


class PathGuard:
    def __init__(self, allowed_roots: list[Path]) -> None:
        self.allowed_roots = [Path(os.path.realpath(r)) for r in allowed_roots]

    def check(self, raw: str | Path) -> PathVerdict:
        text = str(raw)
        if not text or "\x00" in text:
            return PathVerdict(False, RiskTier.FORBIDDEN, None, "malformed path")
        if text.startswith(("\\\\", "//")):
            return PathVerdict(False, RiskTier.FORBIDDEN, None, "network and device paths are blocked")
        candidate = Path(text).expanduser()
        if not candidate.is_absolute():
            return PathVerdict(False, None, None, "relative paths are not accepted; use a full path")
        resolved = Path(os.path.realpath(candidate))  # follows symlinks and removes '..'
        if self.is_sensitive(resolved):
            return PathVerdict(False, RiskTier.FORBIDDEN, resolved, "sensitive credential location")
        if any(_within(resolved, Path(d)) for d in SYSTEM_DIRS if Path(d).anchor):
            if not any(_within(resolved, root) for root in self.allowed_roots):
                return PathVerdict(False, RiskTier.FORBIDDEN, resolved, "OS system directory")
        if not any(_within(resolved, root) for root in self.allowed_roots):
            return PathVerdict(False, None, resolved, "outside your allowed folders")
        return PathVerdict(True, None, resolved, "inside allowed folders")

    def is_root(self, raw: str | Path) -> bool:
        """True when the path is one of the allowed folders itself (not something inside it)."""
        text = str(raw)
        if not text or "\x00" in text or not Path(text).expanduser().is_absolute():
            return False
        resolved = _norm(Path(os.path.realpath(Path(text).expanduser())))
        return any(resolved == _norm(root) for root in self.allowed_roots)

    @staticmethod
    def is_sensitive(path: Path) -> bool:
        parts = [p.lower() for p in path.parts]
        if any(p in SENSITIVE_DIR_NAMES for p in parts):
            return True
        for sub in SENSITIVE_SUBPATHS:
            for i in range(len(parts) - len(sub) + 1):
                if tuple(parts[i : i + len(sub)]) == sub:
                    return True
        name = path.name.lower()
        return any(fnmatch.fnmatch(name, g) for g in SENSITIVE_FILE_GLOBS)
