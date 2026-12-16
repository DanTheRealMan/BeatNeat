"""0.8.36 (part RC): the approved-contradictions audit compares its groups' copies in worker
processes and still lists exactly what it listed comparing them itself
(``automation/approved_contradiction_operations``).

Every ordered pair of every group is compared ahead in workers, both ways (a comparison of two
prints is not symmetric: the windowed and segmented comparisons cut the first print), and each
pair keeps the way the audit first asks for it, as before. Twelve songs of three copies each:
matching, near, different and tape-rip copies, with the windowed comparison on and off.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0796a_approved_contradictions import (
    _EARLY,
    _LATE,
    _MIDDLE,
    _audit,
    _copy,
    _items,
)

from beatneat.application import parallel_work
from beatneat.automation import approved_contradiction_operations as operations_module
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory


@pytest.fixture
def factory(tmp_path: Path) -> Any:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def _songs(factory: Any, root: Path) -> None:
    for song in range(12):
        base = _items(f"song {song}")
        generator = random.Random(song)
        flips = (0, 3 + song % 5, 8 + song % 4)
        when = (_EARLY, _MIDDLE, _LATE)
        for copy, bits in enumerate(flips):
            items = [
                item ^ sum(1 << position for position in generator.sample(range(32), bits))
                for item in base
            ]
            _copy(
                factory,
                root / f"s{song}" / f"c{copy}",
                f"song{song}-{copy}",
                title=f"Song {song}",
                artist=f"Act {song % 4}",
                album=f"Album {copy}",
                album_artist=f"Act {song % 4}" if copy != 2 else "Various Artists",
                date=str(1970 + copy * 10 + song),
                decided_at=when[copy],
                items=items,
                duration=200.0 + (5.0 if song % 3 == 0 and copy == 2 else 0.0),
            )


@pytest.mark.parametrize("window", ["off", "on"])
def test_pairs_compared_in_workers_list_what_the_audit_listed(
    factory: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, window: str
) -> None:
    _songs(factory, tmp_path / "Music")
    settings = UserSettings(fingerprint_window_compare=window)
    with monkeypatch.context() as patch:
        patch.setattr(operations_module, "MINIMUM_WORKER_PAIRS", 10**9)
        here = _audit(factory, settings)
    with monkeypatch.context() as patch:
        patch.setattr(operations_module, "MINIMUM_WORKER_PAIRS", 0)
        # Two workers whatever the machine: on two physical cores BeatNeat keeps both free and
        # compares in-process, as GitHub's hosted runner showed.
        patch.setattr(operations_module, "configured_worker_processes", lambda: 2)
        started = parallel_work.SHARED_POOL.started
        there = _audit(factory, settings)
        assert parallel_work.SHARED_POOL.started == started + 1  # the pairs went to workers
    assert there == here
    assert here["count"] > 0
