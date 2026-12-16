"""Part N (0.8.20): a desktop Apply's recovery capacity check reuses a recent walk.

Example: every desktop Apply walked the whole recovery folder before its write
(80,144 files in 81,367 folders on a NAS share; a plain walk took 323 s), because the desktop's
check passed no reuse at all and ignored ``recovery_usage_check``. ``assess_recovery_capacity_for``
is now the one settings-driven check the automation service and the desktop share, and
``measure_recovery_usage`` (the desktop's background usage walk) leaves its figures for it.

A temporary folder and a counted walk only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from beatneat.application import recovery_capacity
from beatneat.application.recovery_capacity import (
    assess_recovery_capacity,
    assess_recovery_capacity_for,
    clear_recovery_usage_cache,
    measure_recovery_usage,
)
from beatneat.config import UserSettings


@pytest.fixture(autouse=True)
def _clean_cache() -> Iterator[None]:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


@pytest.fixture
def walks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    counted: list[Path] = []
    real_walk = recovery_capacity._walk

    def walk(root: Path, cancelled: object) -> tuple[int, int]:
        counted.append(root)
        return real_walk(root, cancelled)  # type: ignore[arg-type]

    monkeypatch.setattr(recovery_capacity, "_walk", walk)
    return counted


def _folder(tmp_path: Path) -> Path:
    root = tmp_path / "recovery"
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "song.mp3").write_bytes(b"x" * 1000)
    return root


def _settings(check: str) -> UserSettings:
    return UserSettings(recovery_usage_check=check)  # type: ignore[arg-type]


@pytest.mark.parametrize("check", ["background_refresh", "walk_when_stale"])
def test_a_writes_check_reuses_the_background_usage_walk(
    tmp_path: Path, walks: list[Path], check: str
) -> None:
    root = _folder(tmp_path)
    measurement = measure_recovery_usage(root)
    assert len(walks) == 1

    for _attempt in range(3):
        assessment = assess_recovery_capacity_for(
            _settings(check), root, planned_file_count=1, planned_bytes=500
        )
        assert assessment.allowed
        assert assessment.current_file_count == measurement.file_count == 1

    # Three checks, no walk: the figures came from the usage walk (plus what was reserved).
    assert len(walks) == 1


def test_walk_every_check_still_walks_each_time(tmp_path: Path, walks: list[Path]) -> None:
    root = _folder(tmp_path)
    measure_recovery_usage(root)
    for _attempt in range(2):
        assess_recovery_capacity_for(
            _settings("walk_every_check"), root, planned_file_count=1, planned_bytes=500
        )
    assert len(walks) == 3


def test_what_was_allowed_since_the_walk_still_counts(tmp_path: Path, walks: list[Path]) -> None:
    """A reused walk allows an action only while the walk's figures, what was allowed since and
    the action stay within the limits; otherwise the folder is walked and the exact figures
    decide (0.7.74), as for a check's own walk."""

    root = _folder(tmp_path)
    measure_recovery_usage(root)
    settings = UserSettings(
        recovery_usage_check="walk_when_stale",
        recovery_limit_mode="file_count",
        recovery_max_file_count=3,
    )
    first = assess_recovery_capacity_for(settings, root, planned_file_count=1, planned_bytes=10)
    assert first.allowed and len(walks) == 1
    # 1 on disk + 1 reserved + 1 planned = 3: still within the limit, from the reused walk.
    second = assess_recovery_capacity_for(settings, root, planned_file_count=1, planned_bytes=10)
    assert second.allowed and len(walks) == 1
    # One more would pass the limit counting the reservations: the folder is walked again.
    assess_recovery_capacity_for(settings, root, planned_file_count=1, planned_bytes=10)
    assert len(walks) == 2


def test_an_older_usage_walk_never_replaces_newer_figures(
    tmp_path: Path, walks: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _folder(tmp_path)
    started = recovery_capacity.time.monotonic() - 50.0
    # A check's own walk (newer) stored its figures first.
    assess_recovery_capacity(
        root,
        mode="both",
        maximum_file_count=100,
        maximum_bytes=10**9,
        planned_file_count=0,
        planned_bytes=0,
        usage_cache_seconds=120.0,
    )
    key = recovery_capacity.recovery_root_key(root)
    newer = recovery_capacity._USAGE_CACHE[key]
    recovery_capacity._remember_walk(root, 999, 999, walk_started=started, walk_order=0)
    assert recovery_capacity._USAGE_CACHE[key] is newer


def test_the_service_and_the_desktop_share_the_check() -> None:
    from beatneat.automation import service

    assert service._RECOVERY_USAGE_CACHE_SECONDS == recovery_capacity.RECOVERY_USAGE_CACHE_SECONDS
