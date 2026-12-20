"""0.7.96 part C (P3-7): warm recovery figures at a tranche start.

A tranche's freeze starts a background walk of the recovery folder (0.7.93 F1's single flight)
when its figures are missing or older than the capacity checks reuse them, so the job's first
write reads the walk's figures instead of walking (follow-up g's pilot waited 69.8 s for one
walk after an idle hour). The synthetic UAT seed and a temporary recovery folder.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0782_tranche_jobs import RELEASE, Library

import beatneat.application.recovery_capacity as capacity
from beatneat.application.recovery_capacity import (
    clear_recovery_usage_cache,
    recovery_root_key,
    warm_recovery_usage,
)


def _wait_for_walks(root: Path) -> None:
    key = recovery_root_key(root)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        with capacity._USAGE_CACHE_LOCK:
            if key not in capacity._WALKS_IN_FLIGHT and key in capacity._USAGE_CACHE:
                return
        time.sleep(0.01)
    raise AssertionError("the background walk did not finish")


@pytest.fixture(autouse=True)
def _no_figures() -> Iterator[None]:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


def test_missing_or_old_figures_start_one_background_walk(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    (root / "a").mkdir(parents=True)
    (root / "a" / "one.mp3").write_bytes(b"x" * 10)

    started = warm_recovery_usage(root, refresh_seconds=900)
    assert started == {"status": "started", "age_seconds": None, "reason": "missing"}
    _wait_for_walks(root)
    assert warm_recovery_usage(root, refresh_seconds=900)["status"] == "fresh"
    with capacity._USAGE_CACHE_LOCK:
        cached = capacity._USAGE_CACHE[recovery_root_key(root)]
        assert (cached.file_count, cached.total_bytes) == (1, 10)
        cached.walk_finished -= 1000  # the figures are now older than the refresh interval
    stale = warm_recovery_usage(root, refresh_seconds=900)
    assert stale["status"] == "started" and stale["reason"] == "stale"
    _wait_for_walks(root)
    # A folder that does not exist (or a link) is never walked from here.
    assert warm_recovery_usage(tmp_path / "missing", refresh_seconds=900)["status"] == "skipped"


def _run(library: Library) -> dict[str, Any]:
    library.service.update_settings({"tranche_pilot_size": 0})
    done = library.run(
        [
            {
                "path": str(library.paths[0]),
                "decision": "candidate",
                "release_id": RELEASE,
                "note": "The first release.",
            }
        ],
        name="after an idle hour",
    )
    assert done["status"] == "completed", done
    return done


def test_the_first_write_after_the_freeze_does_not_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path, monkeypatch, "v0796c-warmup")
    try:
        root = Path(str(library.service._settings().backup_directory))
        original = capacity.start_background_walk

        def walk_then_wait(walked: Path, **options: Any) -> bool:
            # The freeze and record steps of a real job outlast the walk; here the test waits.
            begun = original(walked, **options)
            _wait_for_walks(walked)
            return begun

        monkeypatch.setattr(capacity, "start_background_walk", walk_then_wait)
        done = _run(library)

        timing = done["receipt"]["timing"]
        assert timing["steps"]["freeze"]["recovery_warmup_walks"] == 1
        assert timing["writes"]["recovery_walks"] == 0
        assert recovery_root_key(root) in capacity._USAGE_CACHE
    finally:
        library.close()


def test_without_the_warm_up_the_first_write_walks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path, monkeypatch, "v0796c-cold")
    try:
        monkeypatch.setattr(library.service, "warm_recovery_figures", lambda: None)
        done = _run(library)

        timing = done["receipt"]["timing"]
        assert "recovery_warmup_walks" not in timing["steps"].get("freeze", {})
        assert timing["writes"]["recovery_walks"] >= 1
    finally:
        library.close()
