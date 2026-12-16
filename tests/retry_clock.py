"""Replace only the clock of the module under test, leaving Python's time.sleep intact."""

from __future__ import annotations

import time
from collections.abc import Callable
from types import SimpleNamespace


def clock_with_sleep(sleep: Callable[[float], None] = lambda _seconds: None) -> SimpleNamespace:
    """Keep the real clocks and skip waits unless the test supplies a callback."""
    return SimpleNamespace(sleep=sleep, monotonic=time.monotonic, time=time.time)
