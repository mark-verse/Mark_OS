"""get_platform picks the OS layer; tests can put a fake in its place (so nothing real opens or speaks)."""

from __future__ import annotations

import sys

import pytest

import jarvis.platform
from jarvis.platform import get_platform
from jarvis.platform.base import GenericPlatform


@pytest.mark.skipif(sys.platform == "win32", reason="Windows gets WindowsPlatform")
def test_generic_platform_off_windows() -> None:
    assert isinstance(get_platform(), GenericPlatform)


def test_a_fake_platform_replaces_the_real_one_everywhere(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = GenericPlatform()
    monkeypatch.setattr(jarvis.platform, "_override", fake)
    assert get_platform() is fake  # every module calls this same function, so all of them see the fake
