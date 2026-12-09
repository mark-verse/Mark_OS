"""Configuration: non-secret settings in config.toml inside the OS app-data directory.

Secrets never live here; see jarvis.secrets (OS keychain).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from platformdirs import user_data_dir
from pydantic import BaseModel, Field, field_validator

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


class ModelsConfig(BaseModel):
    fast: str = "claude-haiku-5-5"
    default: str = "claude-sonnet-5-5"
    deep: str = "claude-opus-5-5"


class BudgetConfig(BaseModel):
    # Placeholder caps until the user sets real ones (spec section 13, question 6).
    daily_usd: float = 2.0
    monthly_usd: float = 20.0
    warn_ratio: float = 0.8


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


class JarvisConfig(BaseModel):
    assistant_name: str = "Jarvis"
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    hotkeys: HotkeysConfig = Field(default_factory=HotkeysConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)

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
