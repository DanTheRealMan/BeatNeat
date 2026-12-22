"""Wait for a batch job without imposing a deadline on the whole batch."""

from collections.abc import Callable
from typing import Any


def wait_for_progress(
    qtbot: Any,
    done: Callable[[], bool],
    progress: Callable[[], object],
    *,
    idle_ms: int = 30_000,
) -> None:
    """Give each advance a fresh idle interval. Count work, never timer ticks."""
    while not done():
        before = progress()
        qtbot.waitUntil(lambda start=before: done() or progress() != start, timeout=idle_ms)
