"""0.8.36 (part RC): the shared pool's round-2 wiring (``application/parallel_work``).

* A read still using the pool when it is shut down (the window closed) works its remaining
  items in this process, with the same results in the same order (before: the next submit
  raised "cannot schedule new futures after shutdown" out of the read).
* ``configure_worker_processes``: every load and save of the settings gives the process the
  ``worker_processes`` setting, which the reads deep inside an operation use.
* The desktop's fine timer is the application's one request, which also asks Windows 11 to keep
  the resolution while the window is hidden.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.application import parallel_work
from beatneat.application.parallel_work import (
    configure_worker_processes,
    configured_worker_processes,
    ordered_map,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository


def _slow_double(value: int) -> int:
    time.sleep(0.02)
    return value * 2


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    configure_worker_processes(0)
    yield
    configure_worker_processes(0)
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def test_a_read_goes_on_here_when_the_pool_is_shut_down_under_it() -> None:
    items = list(range(120))
    stats = parallel_work.ParallelStats()
    results = []
    for index, value in enumerate(
        ordered_map(_slow_double, items, processes=2, chunk_size=4, stats=stats)
    ):
        results.append(value)
        if index == 10:
            parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    assert results == [value * 2 for value in items]
    assert stats.items_here > 0
    assert stats.fallback is not None
    assert parallel_work.SHARED_POOL.size == 0


def test_the_settings_give_the_process_its_worker_processes(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        UserSettingsRepository(session).save(UserSettings(worker_processes=1))
        session.commit()
    assert configured_worker_processes() == 1
    configure_worker_processes(0)
    with factory() as session:
        UserSettingsRepository(session).load()
    assert configured_worker_processes() == 1
    configure_worker_processes(UserSettings(worker_processes=0))
    assert configured_worker_processes() == parallel_work.worker_processes(0)


def test_the_desktops_fine_timer_keeps_its_resolution_while_hidden() -> None:
    from beatneat.ui.app import FINE_TIMER_MS, request_fine_timer

    calls: list[str] = []

    class Winmm:
        def timeBeginPeriod(self, period: int) -> int:
            calls.append(f"begin {period}")
            return 0

        def timeEndPeriod(self, period: int) -> int:
            calls.append(f"end {period}")
            return 0

    def keep() -> bool:
        calls.append("keep when hidden")
        return True

    restore = request_fine_timer(platform="win32", winmm=Winmm(), keep_when_hidden=keep)
    assert calls == ["keep when hidden", f"begin {FINE_TIMER_MS}"]
    restore()
    assert calls[-1] == f"end {FINE_TIMER_MS}"
    calls.clear()
    request_fine_timer(platform="linux", winmm=Winmm(), keep_when_hidden=keep)()
    assert calls == []
