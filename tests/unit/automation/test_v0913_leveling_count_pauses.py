"""0.9.13: the count on Audio leveling's page lets the window go first.

It reads the name of every song in the library, one row at a time, and each row takes Python's
lock again. Beside it the window took two to three times as long for every step, so the page that
was just opened came later: on a library of 200,000 songs the next tool stood still for up to a
quarter of a second."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application import gui_yield
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import audio_leveling_operations
from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel

SONGS = 40


def test_the_count_asks_for_the_window_at_each_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-leveling-count")
    folder = seeded.media_directory
    for number in range(SONGS):
        (folder / f"Song {number:02}.flac").write_bytes(b"not read by a count")
    asked: list[int] = []
    for module in (gui_yield, audio_leveling_operations):
        # raising=False: before 0.9.13 this count never paused (nothing to replace).
        monkeypatch.setattr(module, "pause_for_gui", lambda: asked.append(1), raising=False)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[folder])
        asked.clear()
        count = service.invoke("library.leveling.plan", {"request": {"scope": {"library": True}}})
    with create_session_factory(create_database(seeded.app_paths.database_path))() as session:
        songs = session.query(InventoryRecordModel).count()
    assert songs >= SONGS
    assert count["total"] == songs, count
    assert len(asked) >= songs, "the window waited for the whole count"
