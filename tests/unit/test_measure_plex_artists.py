"""0.7.62: the read-only Plex artist measurement script (scripts/measure_plex_artists.py).

The script opens an inventory database read-only (``mode=ro``, ``PRAGMA query_only``), runs the
audit engine against a Plex catalog (here a saved catalog file, so no server is read) and writes
the report, the counts, the named cases and a pilot. A synthetic library and database only; the
test checks the database is not written.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from scripts import measure_plex_artists as measure

from beatneat.application.plex_artist_audit import ArtistCatalog
from beatneat.application.plex_integration import PlexTrackMembership
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.artist_names import PlexArtistItem

JAY_STYLED = "JA" + chr(0x178) + "-Z"
JAY = "Jay" + chr(0x2010) + "Z"


def _mp3(path: Path, *, title: str, artist: str, album: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TPE2(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + path.name.encode() * 64)
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_measurement_reports_classes_cases_and_a_pilot_read_only(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    _mp3(music / "Jay" / "Izzo.mp3", title="Izzo", artist=JAY, album="The Blueprint")
    _mp3(music / "Alan" / "Angel.mp3", title="Undercover Angel", artist="Alan O'Day", album="A")
    _mp3(music / "Peter" / "Weave.mp3", title="Weave Me", artist="Peter Yarrow", album="P")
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
    measure.save_catalog(
        catalog,
        ArtistCatalog(
            artists=(
                PlexArtistItem("185471", JAY_STYLED, "plex://artist/1"),
                PlexArtistItem("310614", "Dan O'Day", "mbid://2"),
                PlexArtistItem("500", "Peter Yarrow", "plex://artist/3"),
            ),
            membership={
                "185471": [PlexTrackMembership("1", "185471", "9", ("/music/Jay/Izzo.mp3",))],
                "310614": [PlexTrackMembership("2", "310614", "8", ("/music/Alan/Angel.mp3",))],
                "500": [PlexTrackMembership("3", "500", "7", ("/music/Peter/Weave.mp3",))],
            },
            track_count=3,
            tracks_without_artist=0,
            read_seconds=0.0,
        ),
    )
    output = tmp_path / "out"

    assert (
        measure.main(
            [
                "--database",
                str(database),
                "--output-dir",
                str(output),
                "--catalog-cache",
                str(catalog),
                "--case-title",
                JAY_STYLED,
                "--case-title",
                "Dan O'Day",
                "--case-path",
                str(music / "Alan" / "Angel.mp3"),
                "--pilot-include",
                "185471",
                "--pilot-size",
                "5",
            ]
        )
        == 0
    )

    summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    assert summary["read_only"] is True and summary["catalog_from_cache"] is True
    assert summary["class_counts"]["title_differs"] == 1
    assert summary["class_counts"]["unrelated"] == 1
    assert summary["class_counts"]["ok"] == 1
    assert summary["remedy_counts"] == {
        "title_differs:retitle": 1,
        "unrelated:unmatch+retitle": 1,
    }
    (jay,) = summary["cases"]["titles"][JAY_STYLED]
    assert jay["class"] == "title_differs" and jay["plan"]["steps"][0]["title"] == JAY
    (holder,) = summary["cases"]["paths"][str(music / "Alan" / "Angel.mp3")]
    assert holder["item"]["title"] == "Dan O'Day" and holder["item"]["class"] == "unrelated"
    pilot = json.loads((output / "pilot.json").read_text(encoding="utf-8"))
    assert pilot["rating_keys"][0] == "185471" and set(pilot["rating_keys"]) == {"185471", "310614"}
    lines = (output / "plex-artists.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["kind"] for line in lines] == ["header", *["item"] * 3, "summary"]
    assert _sha(database) == before


def test_the_database_is_opened_read_only(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    sqlite3.connect(database).execute("CREATE TABLE t (x INTEGER)").connection.commit()
    connection = measure.connect_read_only(database)
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("INSERT INTO t VALUES (1)")
    finally:
        connection.close()


def test_an_unconfigured_database_is_refused(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.close()
    database = next((tmp_path / "app").rglob("inventory.sqlite3"))
    assert measure.main(["--database", str(database), "--output-dir", str(tmp_path / "o")]) == 2
