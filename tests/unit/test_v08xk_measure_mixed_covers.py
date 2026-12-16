"""0.8.17: the read-only measurement of Use the album's main cover
(scripts/measure_mixed_covers.py).

It opens the database through measure_library's read-only factory (``mode=ro&immutable=1``,
``query_only``) with measure_albums' TEMP stand-ins; the database file is never written and only
numbers come back. The process guard is not installed here (it would bind the whole test process).
A synthetic library only.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from scripts import measure_mixed_covers
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application import album_index
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _library(tmp_path: Path) -> Path:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    try:
        for number in (1, 2, 3):
            track(music / "A" / f"0{number}.mp3", title=f"S{number}", cover=picture(600, seed=1))
        track(music / "Backup" / "x.mp3", title="S4", cover=picture(500, seed=7))
        # 0.8.19: a two-way tie and a three-way tie.
        for album, seeds in (("Two", (1, 1, 7, 7)), ("Three", (1, 1, 7, 7, 4, 4))):
            for number, seed in enumerate(seeds, start=1):
                track(
                    music / album / f"0{number}.mp3",
                    title=f"{album}{number}",
                    album=album,
                    cover=picture(600, seed=seed),
                )
        for number in (1, 2):
            track(
                music / "Hits" / f"0{number}.mp3",
                title=f"H{number}",
                album="Hits",
                album_artist="Various Artists",
                cover=picture(500, seed=number + 2),
            )
        service.add_root(music)
        service.scan(roots=[music])
        return Path(service.paths.database_path)
    finally:
        service.close()


def test_the_measurement_counts_and_times_and_never_writes(tmp_path: Path) -> None:
    database = _library(tmp_path)
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    try:
        report = measure_mixed_covers.measure(str(database), repeat=2)
    finally:
        album_index.clear_album_caches()
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
    assert report["mixed_covers_before_compilation_rule"] == 4
    assert report["mixed_covers_after_compilation_rule"] == 3
    assert report["compilations_left_out"] == 1
    plan = report["plan"]
    assert plan["albums_offered"] == 1 and plan["tracks_offered"] == 1
    assert plan["albums_needing_choice"] == 2
    ties = report["ties"]
    assert ties["albums_tied_under_leave"] == 2 and ties["albums_needing_choice"] == 2
    assert ties["ways"] == {"2": 1, "3": 1, "4_or_more": 0} and ties["candidates"] == 5
    assert set(ties["plan_every_mixed_album_seconds_leave"]) == {"first", "warm"}
    assert report["ties_album_folder_rule"]["albums_tied"] == 2
    assert plan["offered_albums_with_one_odd_track"] == 1
    assert plan["offered_albums_with_tracks_in_several_folders"] == 1
    assert set(report["plan_one_album_seconds"]) == {"first", "warm"}
    assert report["plan_500_albums_seconds"]["albums"] == 3
    # Numbers only: no title, artist or path.
    text = json.dumps(report)
    for word in ("Hits", "Glasshouse", "Juniper", "Music", ".mp3", "Three"):
        assert word not in text
