"""Speaker: says one line at a time through the platform, and stops at once when asked.

A new line replaces the one being said. The kill switch and Stop call stop().
"""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable

from jarvis.platform import get_platform as default_platform
from jarvis.platform.base import Platform

MAX_CHARS = 1000  # spoken alerts are short; a long text is cut rather than read for minutes


class Speaker:
    def __init__(self, get_platform: Callable[[], Platform] = default_platform) -> None:
        self._get_platform = get_platform
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    @property
    def speaking(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    def say(self, text: str, fallback: str | None = None) -> None:
        """Start saying text (fallback: what to say when no installed voice can say text)."""
        line = text[:MAX_CHARS]
        with self._lock:
            self._stop_locked()
            self._proc = self._get_platform().speak(line, (fallback or line)[:MAX_CHARS])

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()
