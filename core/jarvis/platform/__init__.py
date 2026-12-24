"""Platform layer. Windows is the primary target; other OSes plug in behind the same interface."""

from __future__ import annotations

import sys

from jarvis.platform.base import Platform

_override: Platform | None = None  # tests put a fake platform here, so nothing real opens or speaks


def get_platform() -> Platform:
    if _override is not None:
        return _override
    if sys.platform == "win32":
        from jarvis.platform.windows import WindowsPlatform

        return WindowsPlatform()
    from jarvis.platform.base import GenericPlatform

    return GenericPlatform()
