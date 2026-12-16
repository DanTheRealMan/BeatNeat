"""0.7.63: the read-only measurements of the duplicate-copies folder fit and the Plex merges.

``scripts/measure_duplicate_copies.py --rerank-report`` ranks the removable groups of an earlier
report again (without and with the folder fit) and counts the groups whose kept copy changes;
``scripts/measure_plex_artists.py`` counts the merge plans of the duplicate Plex items. Synthetic
libraries and databases only; the databases are opened read-only and stay unchanged.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from scripts import measure_duplicate_copies as duplicates
from scripts import measure_plex_artists as plex_artists
from tests.unit.test_measure_duplicate_copies import _mp3 as _dup_mp3
from tests.unit.test_measure_plex_artists import _mp3 as _plex_mp3

from beatneat.application.plex_artist_audit import ArtistCatalog
from beatneat.application.plex_integration import PlexTrackMembership
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.artist_names import PlexArtistItem

ALAN = "Alan O" + chr(0x2019) + "Day"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_rerank_counts_the_groups_whose_kept_copy_changes(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    scrambled = _dup_mp3(
        music / "Device Copies" / "iPod-1" / "F05" / "Love Shack.mp3",
        title="Love Shack",
        marker=b"AAAA",
    )
    album = music / "Device Copies" / "Alex's Music" / "The B-52's" / "Cosmic Thing" / "08 x.mp3"
    album.parent.mkdir(parents=True)
    shutil.copy2(scrambled, album)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        # The report is written as 0.7.61-0.7.62 ranked: the folder fit off.
        service.update_settings({"duplicate_copies_prefer_fitting_folders": False})
    finally:
        service.close()
    database = next((tmp_path / "app").rglob("inventory.sqlite3"))
    first = tmp_path / "first"
    assert duplicates.main(["--database", str(database), "--output-dir", str(first)]) == 0
    (report,) = first.glob("duplicates-measurement-*.jsonl")
    (group,) = [
        line
        for line in map(json.loads, report.read_text(encoding="utf-8").splitlines())
        if line.get("kind") == "group"
    ]
    assert group["kept_path"] == str(scrambled)  # the shorter path decided
    pilot = tmp_path / "pilot.json"
    pilot.write_text(json.dumps([group["group_id"]]), encoding="utf-8")
    before = _sha(database)
    summary = tmp_path / "rerank.json"

    assert (
        duplicates.main(
            [
                "--database",
                str(database),
                "--output-dir",
                str(tmp_path / "rerank"),
                "--rerank-report",
                str(report),
                "--rerank-pilot",
                str(pilot),
                "--rerank-check-integrity",
                "5",
                "--summary",
                str(summary),
            ]
        )
        == 0
    )

    result = json.loads(summary.read_text(encoding="utf-8"))
    assert (result["removable_groups"], result["ranked"], result["kept_changed"]) == (1, 1, 1)
    assert result["old_rank_matches_report"] == 1
    assert result["changed_by_old_decider"] == {"path": 1}
    assert result["changed_folder_fit"] == {"scrambled_ipod_folder -> artist_album": 1}
    assert result["integrity_sample"]["checked"] == 1
    entry = result["pilot_groups"][group["group_id"]]
    assert entry["kept_after"] == str(album) and entry["decided_after"] == "folder_fit"
    changed = (tmp_path / "rerank" / "rerank-changed.jsonl").read_text(encoding="utf-8")
    assert json.loads(changed)["kept_before"] == str(scrambled)
    assert _sha(database) == before


def test_the_plex_measurement_counts_the_merges(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    _plex_mp3(music / "Alan" / "Angel.mp3", title="Undercover Angel", artist=ALAN, album="A")
    _plex_mp3(music / "Alan" / "Skinny.mp3", title="Skinny Girls", artist=ALAN, album="A")
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(music)
        service.scan(roots=[music])
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(music),
                "plex_server_root": "/music",
            }
        )
    finally:
        service.close()
    database = next((tmp_path / "app").rglob("inventory.sqlite3"))
    before = _sha(database)
    catalog = tmp_path / "catalog.json"
    plex_artists.save_catalog(
        catalog,
        ArtistCatalog(
            artists=(
                PlexArtistItem("249728", ALAN, "plex://artist/alan"),
                PlexArtistItem("310614", ALAN, "tv.plex.agents.none://310614"),
            ),
            membership={
                "249728": [PlexTrackMembership("1", "249728", "9", ("/music/Alan/Skinny.mp3",))],
                "310614": [PlexTrackMembership("2", "310614", "8", ("/music/Alan/Angel.mp3",))],
            },
            track_count=2,
            tracks_without_artist=0,
            read_seconds=0.0,
        ),
    )
    output = tmp_path / "out"
    assert (
        plex_artists.main(
            [
                "--database",
                str(database),
                "--output-dir",
                str(output),
                "--catalog-cache",
                str(catalog),
            ]
        )
        == 0
    )
    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["class_counts"]["duplicate_items"] == 2
    merge = summary["merge"]
    assert (merge["groups"], merge["mergeable_groups"], merge["duplicates_to_merge"]) == (1, 1, 1)
    assert merge["primary_reasons"] == {"agent_canonical": 1}
    assert summary["merge_settings"]["plex_artist_merge_require_canonical_tags"] is True
    (plan,) = [
        json.loads(line)
        for line in (output / "merges.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert plan["primary_rating_key"] == "249728" and plan["duplicate_rating_keys"] == ["310614"]
    assert [item["title"] for item in plan["items"]] == [ALAN, ALAN]
    assert _sha(database) == before
