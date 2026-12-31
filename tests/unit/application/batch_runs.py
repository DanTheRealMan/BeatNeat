"""Test helper (0.9.10): a Library whose Mood or BPM and key tags are really written, and its rows
in Activity and on Home."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from sqlalchemy import text
from tests.unit.automation.mood_songs import mood_library, reading
from tests.unit.automation.tempo_key_songs import TempoSongs

from beatneat.application.activity_feed import (
    ActivityEntry,
    find_entry,
    read_activity,
    read_home_activity,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.bulk_write_runs import MOOD_FILL, TEMPO_KEY_FILL

NAMES = ("Quiet Hours", "Lantern", "Tidewater")


class Library:
    """A Library with songs that Mood or BPM and key can write."""

    def __init__(self, service: AutomationService, tool: str, paths: list[Path]) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.paths = paths
        self.tool = tool
        self.provider = MOOD_FILL if tool == "mood" else TEMPO_KEY_FILL
        self.tags = "mood tags" if tool == "mood" else "BPM and key tags"

    def write(self, *paths: Path) -> dict[str, Any]:
        measured = {} if self.tool == "mood" else {"run_id": TempoSongs.run_id}
        plan = self.service.invoke(
            f"library.{self.tool}.batch.preview",
            {**measured, "paths": [str(path) for path in paths or self.paths]},
        )
        run = self.service.invoke(
            f"library.{self.tool}.batch.execute", {"confirmation_id": plan["confirmation_id"]}
        )
        assert run["result"]["written_count"] == len(paths or self.paths)
        return dict(run)

    def undo(self, run: dict[str, Any]) -> None:
        undone = self.service.invoke(f"library.{self.tool}.batch.undo", {"run_id": run["run_id"]})
        assert undone["status"] == "completed", undone

    def rows(self, **options: Any) -> list[ActivityEntry]:
        """The rows of file changes, which Home and Activity tell alike."""

        shown = read_activity(self.sessions, activity_filter="file_changes", **options).entries
        home = {entry.key: entry for entry in read_home_activity(self.sessions).entries}
        for entry in shown:
            assert find_entry(self.sessions, entry.key) == entry
            # Home reads fewer entries of the journal, and says the same.
            same = home[entry.key]
            assert entry.operation_ids[: len(same.operation_ids)] == same.operation_ids
            assert entry == replace(
                same, operation_ids=entry.operation_ids, search_text=entry.search_text
            )
        return list(shown)

    def without_runs(self) -> None:
        """As a version before 0.9.10 left the journal."""

        with self.sessions.begin() as session:
            session.execute(text("DELETE FROM bulk_write_runs"))


def operations(run: dict[str, Any]) -> list[str]:
    return [item["operation_id"] for item in run["result"]["items"]]


@contextmanager
def batch_library(tool: str, tmp_path: Path) -> Iterator[Library]:
    """``tool``: ``mood`` or ``tempo_key``. One song for each of ``NAMES``."""

    if tool == "mood":
        calm = reading(("Low", 0.9), ("Positive", 0.9), "Calm")
        with mood_library(tmp_path, dict.fromkeys(NAMES, calm)) as (service, paths):
            yield Library(service, "mood", [paths[name] for name in NAMES])
        return
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-batch-runs")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        songs = TempoSongs(service, seeded.source_path)
        for name in NAMES:
            songs.song(f"{name}.mp3", bpm=90.0, key="A minor")
        for _path, heard in songs.heard:
            heard["tag_comparison"]["proposed"] = {"bpm": 90, "initial_key": "Am"}
        songs.finish()
        yield Library(service, "tempo_key", [path for path, _heard in songs.heard])


__all__ = ["NAMES", "Library", "batch_library", "operations"]
