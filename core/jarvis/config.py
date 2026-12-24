"""Configuration: non-secret settings in config.toml inside the OS app-data directory.

Secrets never live here; see jarvis.secrets (OS keychain).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path, PureWindowsPath
from typing import Literal

from platformdirs import user_data_dir
from pydantic import BaseModel, ConfigDict, Field, field_validator

APP_NAME = "Jarvis"
LOOPBACK_HOSTS = {"127.0.0.1", "::1"}


def data_dir() -> Path:
    """App-data directory (%LOCALAPPDATA%\\Jarvis on Windows). JARVIS_HOME overrides (tests)."""
    override = os.environ.get("JARVIS_HOME")
    path = Path(override) if override else Path(user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return data_dir() / "config.toml"


ThinkingLevel = Literal["minimal", "low", "medium", "high", "xhigh"]


class ModelPrice(BaseModel):
    """Paid-tier price in USD per 1M tokens. Output includes thinking tokens."""

    model_config = ConfigDict(frozen=True)

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cached: float = Field(default=0.0, ge=0)


class FreeLimit(BaseModel):
    """Free-tier limits per model: requests per minute and per day (the day resets at midnight Pacific)."""

    model_config = ConfigDict(frozen=True)

    rpm: int = Field(ge=1)
    rpd: int = Field(ge=1)


# Checked against Google's pricing and rate-limit pages on 2026-12-23. Edit config.toml when they change.
_DEFAULT_PRICES: dict[str, ModelPrice] = {
    "gemini-3.5-flash-lite": ModelPrice(input=0.30, output=2.50, cached=0.03),
    "gemini-3.1-flash-lite": ModelPrice(input=0.25, output=1.50, cached=0.025),
    "gemini-helium": ModelPrice(input=1.50, output=7.50, cached=0.075),
}
_DEFAULT_FREE_LIMITS: dict[str, FreeLimit] = {
    "gemini-3.5-flash-lite": FreeLimit(rpm=10, rpd=500),
    "gemini-3.1-flash-lite": FreeLimit(rpm=10, rpd=500),
    "gemini-helium": FreeLimit(rpm=5, rpd=20),
}


class ModelsConfig(BaseModel):
    fast: str = "gemini-3.5-flash-lite"
    default: str = "gemini-3.5-flash-lite"
    deep: str = "gemini-helium"
    fallbacks: list[str] = Field(default_factory=lambda: ["gemini-3.1-flash-lite"])
    fast_thinking: ThinkingLevel = "minimal"
    default_thinking: ThinkingLevel = "low"
    deep_thinking: ThinkingLevel = "medium"
    prices: dict[str, ModelPrice] = Field(default_factory=lambda: dict(_DEFAULT_PRICES))
    free_limits: dict[str, FreeLimit] = Field(default_factory=lambda: dict(_DEFAULT_FREE_LIMITS))
    # Google Search grounding (paid keys): billed per search query after a monthly free allowance.
    search_usd_per_query: float = Field(default=0.014, ge=0)
    free_searches_per_month: int = Field(default=5000, ge=0)

    @field_validator("prices", mode="before")
    @classmethod
    def _merge_prices(cls, value: object) -> object:
        """Entries in config.toml add to or replace the built-in ones; the rest stay."""
        return {**_DEFAULT_PRICES, **value} if isinstance(value, dict) else value

    @field_validator("free_limits", mode="before")
    @classmethod
    def _merge_free_limits(cls, value: object) -> object:
        return {**_DEFAULT_FREE_LIMITS, **value} if isinstance(value, dict) else value


class BrainConfig(BaseModel):
    provider: Literal["gemini"] = "gemini"
    quick_commands: bool = True  # time, date, battery, reminders, open a site: answered without the AI
    history_turns: int = Field(default=6, ge=0, le=50)
    max_output_tokens: int = Field(default=8192, ge=256, le=65536)
    request_timeout_s: float = Field(default=60.0, gt=0)


class BudgetConfig(BaseModel):
    # Caps for paid Gemini keys (estimated spend). The monthly cap matches a $10 monthly credit.
    daily_usd: float = Field(default=1.0, ge=0)
    monthly_usd: float = Field(default=10.0, ge=0)
    warn_ratio: float = Field(default=0.8, gt=0, le=1)


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if value not in LOOPBACK_HOSTS:
            raise ValueError("The core only listens on loopback (127.0.0.1 or ::1).")
        return value


class SafetyConfig(BaseModel):
    allowed_roots: list[str] = Field(default_factory=list)  # empty: Documents, Downloads, Desktop
    projects_folder: str = ""
    approval_timeout_s: int = 60
    max_tool_calls_per_request: int = 20
    max_request_seconds: int = 300
    shell_timeout_s: int = 60
    shell_output_limit: int = 20_000
    allowlisted_commands: list[str] = Field(default_factory=list)


class HotkeysConfig(BaseModel):
    command_bar: str = "Alt+Space"
    kill_switch: str = "Ctrl+Alt+Shift+X"
    push_to_talk: str = "Ctrl+Alt+Space"


class VoiceConfig(BaseModel):
    enabled: bool = False
    wake_word: str = "hey_jarvis"
    wake_sensitivity: float = 0.5
    stt_model: str = "small"
    language: str = "en"
    tts_voice: str = "en_US-lessac-medium"
    save_debug_audio: bool = False


class AppsConfig(BaseModel):
    """Extra apps for open_app and close_app: spoken name -> absolute path of its .exe (Windows)."""

    extra: dict[str, str] = Field(default_factory=dict)

    @field_validator("extra")
    @classmethod
    def _absolute_exes(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for name, path in value.items():
            win = PureWindowsPath(path)
            if not (win.is_absolute() and win.suffix.lower() == ".exe"):
                raise ValueError(f"apps.extra[{name!r}] must be the full path of an .exe file")
            cleaned[name.strip().lower()] = path
        return cleaned


class RemindersConfig(BaseModel):
    os_notification: bool = True  # also show due reminders as Windows notifications
    speak: bool = True  # and say them aloud


class JarvisConfig(BaseModel):
    assistant_name: str = "Jarvis"
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    brain: BrainConfig = Field(default_factory=BrainConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    hotkeys: HotkeysConfig = Field(default_factory=HotkeysConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    apps: AppsConfig = Field(default_factory=AppsConfig)
    reminders: RemindersConfig = Field(default_factory=RemindersConfig)

    def resolved_allowed_roots(self) -> list[Path]:
        roots = [Path(p).expanduser() for p in self.safety.allowed_roots]
        if not roots:
            home = Path.home()
            roots = [home / "Documents", home / "Downloads", home / "Desktop"]
        if self.safety.projects_folder:
            roots.append(Path(self.safety.projects_folder).expanduser())
        return roots


def load_config(path: Path | None = None) -> JarvisConfig:
    """Load config.toml; missing file means defaults."""
    target = path or config_path()
    if not target.exists():
        return JarvisConfig()
    with target.open("rb") as handle:
        return JarvisConfig.model_validate(tomllib.load(handle))
