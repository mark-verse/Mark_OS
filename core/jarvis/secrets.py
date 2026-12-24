"""Secrets live only in the OS keychain (Windows Credential Manager via `keyring`).

A keychain that cannot be read (a policy blocks Credential Manager, or no backend exists) reads as "no key
saved", so JARVIS keeps working without AI instead of failing. Saving still raises, and the session tells
the owner the key was not saved.
"""

from __future__ import annotations

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from jarvis.logging_setup import get_logger

SERVICE = "jarvis-assistant"
GEMINI_API_KEY = "gemini_api_key"

log = get_logger(__name__)


def set_secret(name: str, value: str) -> None:
    if not value.strip():
        raise ValueError("Refusing to store an empty secret.")
    keyring.set_password(SERVICE, name, value.strip())


def get_secret(name: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, name)
    except KeyringError as exc:
        log.warning("keychain_unreadable", secret=name, error=type(exc).__name__)
        return None


def has_secret(name: str) -> bool:
    return get_secret(name) is not None


def delete_secret(name: str) -> None:
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass
    except KeyringError as exc:
        log.warning("keychain_unwritable", secret=name, error=type(exc).__name__)
