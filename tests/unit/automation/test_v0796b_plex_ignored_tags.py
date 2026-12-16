"""0.7.96 part B: tracks whose tags Plex did not take ("a dozen
or more albums attributed to Ice MC"). Right after tool writes Plex added tracks with no track
artist and no date, under an unrelated artist ("Ice MC") in ``local://`` containers titled after
other acts' albums; "Bloody Tourists" held Roxy Music's "Love Is the Drug" (Siren) and Spooky
Tooth's "Better by You, Better Than Me" (Spooky Two). The regroup moves each track on its own to
the album its tags name, never renaming or merging the shared container. A fake Plex only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0749_plex_album_splits import SplittingPlex, _service
from tests.unit.automation.test_v0796b_plex_regroup import ModuleTime

import beatneat.automation.plex_regroup_operations as regroup_module
from beatneat.automation.plex_regroup_operations import ignored_tags

FOLDER = "Classic Rock II"
FILES: dict[str, dict[str, Any]] = {
    f"{FOLDER}/Roxy Music - Love Is the Drug.mp3": {
        "title": "Love Is the Drug",
        "artist": "Roxy Music",
        "album_artist": "Roxy Music",
        "album": "Siren",
        "date": "1975-10-24",
    },
    f"{FOLDER}/Spooky Tooth - Better by You, Better Than Me.mp3": {
        "title": "Better by You, Better Than Me",
        "artist": "Spooky Tooth",
        "album_artist": "Spooky Tooth",
        "album": "Spooky Two",
        "date": "1969",
    },
    f"{FOLDER}/Huey Lewis and the News - I Want a New Drug.mp3": {
        "title": "I Want a New Drug",
        "artist": "Huey Lewis and the News",
        "album_artist": "Huey Lewis and the News",
        "album": "Sports",
        "date": "1983-09-13",
    },
}
ECOLOGY = "The Battle Of Los Angeles"
ECOLOGY_FILES: dict[str, dict[str, Any]] = {
    f"{ECOLOGY}/Rare Earth - Born to Wander.mp3": {
        "title": "Born to Wander",
        "artist": "Rare Earth",
        "album_artist": "Rare Earth",
        "album": "Ecology",
        "date": "1970",
        "track": 1,
    },
    f"{ECOLOGY}/Rare Earth - Long Time Leavin'.mp3": {
        "title": "Long Time Leavin'",
        "artist": "Rare Earth",
        "album_artist": "Rare Earth",
        "album": "Ecology",
        "date": "1970",
        "track": 2,
    },
    f"{ECOLOGY}/Rage Against the Machine - Testify.mp3": {
        "title": "Testify",
        "artist": "Rage Against the Machine",
        "album_artist": "Rage Against the Machine",
        "album": "The Battle of Los Angeles",
        "date": "1999-11-02",
        "track": 1,
    },
}


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(regroup_module, "time", ModuleTime(lambda _seconds: None))
    monkeypatch.setattr(regroup_module, "SCAN_WAIT_SECONDS", 0.0)


def _path(library: Path, relative: str) -> Path:
    return library / Path(relative)


def _ice_mc(plex: SplittingPlex, library: Path) -> dict[str, str]:
    """The example's shape: Ice MC's "Bloody Tourists" holds Roxy Music and Spooky Tooth, its
    "Bananarama" Huey Lewis."""

    ice = plex.artist("Ice MC", guid="plex://artist/ice-mc")
    tourists = plex.album(ice, "Bloody Tourists")
    bananarama = plex.album(ice, "Bananarama")
    paths = [_path(library, relative) for relative in FILES]
    plex.track(tourists, paths[0])
    plex.track(tourists, paths[1])
    plex.track(bananarama, paths[2])
    return {"tourists": tourists, "bananarama": bananarama, "ice": ice}


def _container(plex: SplittingPlex, path: Path) -> tuple[str, str]:
    album = plex.albums[plex.album_of(path)]
    return album["title"], plex.artists[album["artist"]]["title"]


def test_the_detector_reads_productions_shapes() -> None:
    huey = {
        "status": "misfiled",
        "tags": {
            "title": "I Want a New Drug",
            "artist": "Huey Lewis and the News",
            "album_artist": "Huey Lewis and the News",
            "album": "Sports",
            "date": "1983-09-13",
        },
        "plex": {"artist": None, "album": "Bananarama", "album_artist": "Ice MC", "date": None},
        "album": {"rating_key": "331049", "title": "Bananarama", "artist": "Ice MC"},
        "misfile": {"misfiled": True, "reason": "unrelated_artist"},
    }
    carradine = {
        "status": "va_split",
        "tags": {
            "artist": "Keith Carradine",
            "album_artist": "Various Artists",
            "album": "Nashville",
            "date": "1975",
        },
        "plex": {
            "artist": "Keith Carradine",
            "album": "Aerosmith",
            "album_artist": "Kid Ory\u02bcs Creole Jazz Band",
            "date": None,
        },
        "album": {"title": "Aerosmith", "artist": "Kid Ory\u02bcs Creole Jazz Band"},
        "misfile": {"misfiled": True, "reason": "va_split"},
    }
    lyman = {
        "status": "different",
        "tags": {
            "artist": "Arthur Lyman Group",
            "album_artist": "Arthur Lyman Group",
            "album": "Yellow Bird",
            "date": "1961",
        },
        "plex": {"artist": "Arthur Lyman Group", "album": "Yellow Bird", "date": "1961-01-01"},
        "album": {"title": "Yellow Bird", "artist": "Arthur Lyman"},
        "misfile": {"misfiled": False, "reason": "related_album_artist"},
    }

    assert ignored_tags(huey) == ("no_track_artist_or_date", "unrelated_container")
    assert ignored_tags(carradine) == ("unrelated_container",)
    assert ignored_tags(lyman) == ()
    assert ignored_tags({**huey, "status": "synchronized"}) == ()


def test_a_shared_container_is_split_track_by_track_and_undone(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, FILES)
    try:
        keys = _ice_mc(plex, library)
        paths = [_path(library, relative) for relative in FILES]
        check = service.plex_check(paths)
        preview = service.invoke("plex.regroup.preview", {"paths": [str(path) for path in paths]})
        result = service.invoke(
            "plex.regroup.execute",
            {"paths": [str(path) for path in paths], "confirmation_id": preview["confirmation_id"]},
        )
        after = {path.name: _container(plex, path) for path in paths}
        tourists_left = plex.albums.get(keys["tourists"])
        journal = service.invoke("plex.regroup.journal", {"run_id": result["run_id"]})
        undone = service.invoke("plex.regroup.undo", {"run_id": result["run_id"]})
        restored = {path.name: _container(plex, path) for path in paths}
    finally:
        service.close()

    assert check["ignored_tags_count"] == 3
    assert {entry["reasons"][-1] for entry in check["ignored_tags"]} == {"unrelated_container"}
    assert check["ignored_tags_next_step"]["operation"] == "plex.regroup.preview"
    assert preview["ignored_tags_count"] == 3 and preview["move_count"] == 3
    roxy = next(plan for plan in preview["albums"] if plan["album"] == "Siren")
    (move,) = roxy["moves"]
    assert move["from"]["title"] == "Bloody Tourists" and move["staying"] == 1
    assert move["values"] == {
        "album": "Siren",
        "album_artist": "Roxy Music",
        "date": "1975-10-24",
    }
    assert result["counts"] == {"MERGED": 3}
    assert plex.merges == []  # no container was merged: each track moved on its own
    # The shared container was emptied, never renamed.
    assert tourists_left is None or tourists_left["title"] == "Bloody Tourists"
    assert after == {
        "Roxy Music - Love Is the Drug.mp3": ("Siren", "Roxy Music"),
        "Spooky Tooth - Better by You, Better Than Me.mp3": ("Spooky Two", "Spooky Tooth"),
        "Huey Lewis and the News - I Want a New Drug.mp3": ("Sports", "Huey Lewis and the News"),
    }
    assert {entry["state"] for entry in journal["entries"]} == {"MERGED"}
    assert all(entry["started"]["moves"] for entry in journal["entries"])
    assert {item["state"] for item in undone["results"]} == {"UNDONE"}
    assert restored == {
        "Roxy Music - Love Is the Drug.mp3": ("Bloody Tourists", "Ice MC"),
        "Spooky Tooth - Better by You, Better Than Me.mp3": ("Bloody Tourists", "Ice MC"),
        "Huey Lewis and the News - I Want a New Drug.mp3": ("Bananarama", "Ice MC"),
    }


def test_an_albums_moved_tracks_end_in_one_container(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, ECOLOGY_FILES)
    try:
        ice = plex.artist("Ice MC", guid="plex://artist/ice-mc")
        battle = plex.album(ice, "The Battle of Los Angeles", year=1999)
        paths = [_path(library, relative) for relative in ECOLOGY_FILES]
        for path in paths:
            plex.track(battle, path)
        result = service._plex_regroup().after_resync(paths, origin="test")
        rare_earth = {plex.album_of(path) for path in paths[:2]}
        testify = _container(plex, paths[2])
    finally:
        service.close()

    assert result is not None and result["mode"] == "regroup"
    assert result["result"]["counts"] == {"MERGED": 1}
    (album,) = rare_earth
    assert (plex.albums[album]["title"], plex.artists[plex.albums[album]["artist"]]["title"]) == (
        "Ecology",
        "Rare Earth",
    )
    assert len(plex.merges) == 1  # the two new "Ecology" containers merged into one
    # The shared container keeps its title: Rage Against the Machine's track stays in it.
    assert testify == ("The Battle of Los Angeles", "Ice MC")


def test_report_only_lists_the_tracks_and_moves_nothing(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, FILES, plex_regroup_ignored_tags="report")
    try:
        _ice_mc(plex, library)
        paths = [_path(library, relative) for relative in FILES]
        preview = service.invoke("plex.regroup.preview", {"paths": [str(path) for path in paths]})
        before = {path.name: _container(plex, path) for path in paths}
    finally:
        service.close()

    assert preview["ignored_tags_count"] == 3
    assert preview["move_count"] == 0
    assert all(not plan.get("moves") for plan in preview["albums"])
    assert before["Roxy Music - Love Is the Drug.mp3"] == ("Bloody Tourists", "Ice MC")
    assert plex.reparent_edits == []
