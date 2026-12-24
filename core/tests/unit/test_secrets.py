"""Secrets live in the OS keychain; a keychain that cannot be read means no key, never a crash."""

from __future__ import annotations

import keyring
import pytest
from keyring.errors import KeyringError, NoKeyringError

from jarvis import secrets


def _refuse(*_: object) -> None:
    raise NoKeyringError("No recommended backend was available.")


def test_round_trip() -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, "  AIza-test  ")
    assert secrets.get_secret(secrets.GEMINI_API_KEY) == "AIza-test"
    secrets.delete_secret(secrets.GEMINI_API_KEY)
    assert not secrets.has_secret(secrets.GEMINI_API_KEY)


def test_unreadable_keychain_reads_as_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keyring, "get_password", _refuse)
    assert secrets.get_secret(secrets.GEMINI_API_KEY) is None
    assert not secrets.has_secret(secrets.GEMINI_API_KEY)


def test_unwritable_keychain_still_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keyring, "set_password", _refuse)
    with pytest.raises(KeyringError):  # the session turns this into "key not saved"
        secrets.set_secret(secrets.GEMINI_API_KEY, "AIza-test")


def test_unremovable_secret_does_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keyring, "delete_password", _refuse)
    secrets.delete_secret(secrets.GEMINI_API_KEY)
