"""The Windows app catalog and helpers behind open_app, focus_window and close_app.

Pure functions only (no Windows calls), so they are tested on any OS. Apps start through ShellExecute
(os.startfile with an argument string), never through cmd.exe: a path with spaces, "&" or Tamil letters
reaches the app as one quoted argument and is never parsed by a shell. VS Code starts from Code.exe,
never from its code.cmd wrapper, for the same reason.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Literal

AppKind = Literal["exe", "vscode", "uri", "explorer"]


@dataclass(frozen=True)
class AppEntry:
    key: str
    label: str  # what JARVIS calls it in replies
    kind: AppKind
    target: str  # what ShellExecute opens: an exe name or path, or a URI such as ms-settings:
    image: str | None  # the process image name, for close_app
    title_hint: str | None  # text its window titles contain, for focus_window
    folder_flag: str | None = None  # the app takes a folder after this flag (and no files)


# key -> (entry, other names people use). Exe names resolve through PATH or the App Paths registry.
_CATALOG: tuple[tuple[AppEntry, tuple[str, ...]], ...] = (
    (AppEntry("vscode", "VS Code", "vscode", "Code.exe", "Code.exe", "Visual Studio Code"),
     ("vs code", "vscode", "visual studio code", "code", "vs code editor")),
    (AppEntry("notepad", "Notepad", "exe", "notepad.exe", "notepad.exe", "Notepad"), ("notepad",)),
    (AppEntry("explorer", "File Explorer", "explorer", "explorer.exe", "explorer.exe", None),
     ("file explorer", "explorer", "windows explorer", "files", "this pc", "my computer")),
    (AppEntry("settings", "Settings", "uri", "ms-settings:", "SystemSettings.exe", "Settings"),
     ("settings", "windows settings", "pc settings")),
    (AppEntry("calculator", "Calculator", "exe", "calc.exe", "CalculatorApp.exe", "Calculator"),
     ("calculator", "calc")),
    (AppEntry("terminal", "Terminal", "exe", "wt.exe", "WindowsTerminal.exe", None, folder_flag="-d"),
     ("terminal", "windows terminal")),
    (AppEntry("paint", "Paint", "exe", "mspaint.exe", "mspaint.exe", "Paint"), ("paint", "ms paint")),
    (AppEntry("snipping", "Snipping Tool", "exe", "SnippingTool.exe", "SnippingTool.exe", "Snipping Tool"),
     ("snipping tool", "snip")),
    (AppEntry("edge", "Microsoft Edge", "exe", "msedge.exe", "msedge.exe", "Microsoft Edge"),
     ("edge", "microsoft edge")),
    (AppEntry("chrome", "Google Chrome", "exe", "chrome.exe", "chrome.exe", "Google Chrome"),
     ("chrome", "google chrome")),
    (AppEntry("firefox", "Firefox", "exe", "firefox.exe", "firefox.exe", "Mozilla Firefox"),
     ("firefox", "mozilla firefox")),
    (AppEntry("word", "Word", "exe", "winword.exe", "WINWORD.EXE", "Word"),
     ("word", "microsoft word", "ms word")),
    (AppEntry("excel", "Excel", "exe", "excel.exe", "EXCEL.EXE", "Excel"),
     ("excel", "microsoft excel", "ms excel")),
    (AppEntry("powerpoint", "PowerPoint", "exe", "powerpnt.exe", "POWERPNT.EXE", "PowerPoint"),
     ("powerpoint", "microsoft powerpoint", "ms powerpoint")),
    (AppEntry("outlook", "Outlook", "exe", "outlook.exe", "OUTLOOK.EXE", "Outlook"),
     ("outlook", "microsoft outlook")),
)

# Processes close_app never touches: Windows itself, security software, and what JARVIS runs on.
PROTECTED_IMAGES = frozenset({
    "explorer.exe", "dwm.exe", "winlogon.exe", "csrss.exe", "lsass.exe", "services.exe", "smss.exe",
    "wininit.exe", "svchost.exe", "system", "registry", "fontdrvhost.exe", "sihost.exe", "taskhostw.exe",
    "ctfmon.exe", "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "runtimebroker.exe", "lockapp.exe", "logonui.exe", "conhost.exe", "taskmgr.exe",
    "msmpeng.exe", "nissrv.exe", "mssense.exe", "securityhealthservice.exe", "securityhealthsystray.exe",
    "smartscreen.exe", "python.exe", "pythonw.exe", "powershell.exe", "jarvis.exe", "jarvis-core.exe",
})

_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\ufeff]")


def _norm(text: str) -> str:
    text = _ZERO_WIDTH.sub("", text).lower()
    text = re.sub(r"[^\w\s.]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(the|my) ", "", text)
    return re.sub(r" (app|application|program)$", "", text)


def resolve_app(name: str, extra: Mapping[str, str]) -> AppEntry | None:
    """The catalog entry (or owner-configured exe) for a spoken app name, or None."""
    wanted = _norm(name)
    for key, path in extra.items():
        if _norm(key) == wanted:
            return AppEntry(key, key, "exe", path, PureWindowsPath(path).name, None)
    for entry, names in _CATALOG:
        exe_names = {entry.target.lower(), (entry.image or "").lower()}
        if wanted == entry.key or wanted in names or wanted in exe_names:
            return entry
    return None


def known_apps() -> str:
    return ", ".join(entry.label for entry, _ in _CATALOG)


def quote_arg(text: str) -> str:
    """One always-quoted Windows command-line argument (Windows paths cannot contain quotes)."""
    if '"' in text:
        raise ValueError("a Windows path cannot contain a double quote")
    trailing = len(text) - len(text.rstrip("\\"))
    return '"' + text + "\\" * trailing + '"'  # backslashes before the closing quote are doubled


def launch_spec(entry: AppEntry, path: Path | None,
                find_code: Callable[[], Path | None]) -> tuple[str, str]:
    """(file, arguments) for ShellExecute."""
    if entry.kind == "uri":
        if path is not None:
            raise ValueError(f"{entry.label} can't open a file or folder")
        return entry.target, ""
    if entry.kind == "explorer":
        if path is None:
            return entry.target, ""
        return entry.target, quote_arg(str(path)) if path.is_dir() else "/select," + quote_arg(str(path))
    target = entry.target
    if entry.kind == "vscode":
        code = find_code()
        if code is None:
            raise LookupError("I couldn't find VS Code (Code.exe) on this computer")
        target = str(code)
    if path is None:
        return target, ""
    if entry.folder_flag:
        if not path.is_dir():
            raise ValueError(f"{entry.label} opens folders, not files")
        return target, f"{entry.folder_flag} {quote_arg(str(path))}"
    return target, quote_arg(str(path))


def find_vscode(env: Mapping[str, str], exists: Callable[[Path], bool],
                which: Callable[[str], str | None]) -> Path | None:
    """Code.exe from the user install, the system install, or next to the code.cmd on PATH."""
    candidates: list[Path] = []
    if env.get("LOCALAPPDATA"):
        candidates.append(Path(env["LOCALAPPDATA"]) / "Programs" / "Microsoft VS Code" / "Code.exe")
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if env.get(var):
            candidates.append(Path(env[var]) / "Microsoft VS Code" / "Code.exe")
    wrapper = which("code")
    if wrapper:
        bin_dir = Path(wrapper).parent
        if bin_dir.name.lower() == "bin":
            candidates.append(bin_dir.parent / "Code.exe")
    return next((c for c in candidates if exists(c)), None)


def pick_window(windows: Sequence[tuple[int, str]], query: str,
                hint: str | None) -> tuple[int, str] | None:
    """The window to bring forward: an exact title, else one with the app's title hint, else a substring.
    `windows` comes in Z-order (most recently used first), so the first match wins."""
    wanted = _norm(query)
    if not wanted:
        return None
    titled = [(hwnd, title, _norm(title)) for hwnd, title in windows if title.strip()]
    for test in (lambda t: t == wanted,
                 lambda t: hint is not None and _norm(hint) in t,
                 lambda t: wanted in t):
        for hwnd, title, normalized in titled:
            if test(normalized):
                return hwnd, title
    return None
