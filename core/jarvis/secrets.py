"""Secrets live only in the OS keychain (Windows Credential Manager via `keyring`)."""

from __future__ import annotations

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "jarvis-assistant"
ANTHROPIC_API_KEY = "anthropic_api_key"
GEMINI_API_KEY = "gemini_api_key"


def set_secret(name: str, value: str) -> None:
    if not value.strip():
        raise ValueError("Refusing to store an empty secret.")
    keyring.set_password(SERVICE, name, value.strip())


def get_secret(name: str) -> str | None:
    return keyring.get_password(SERVICE, name)


def has_secret(name: str) -> bool:
    return get_secret(name) is not None


def delete_secret(name: str) -> None:
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass
