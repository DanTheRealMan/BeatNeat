"""0.8.1 (unreleased): the regroup moves an album's tracks out of a shared container instead
of refusing it (``plex_regroup_shared_containers``; for example "Wanted! The
Outlaws": one folder of two albums by first release, the 1976 original and the 2019 "Expanded
Edition", in 4 Plex containers, one of which mixed both albums' tracks and 4 tracks of another
act; ``plex.regroup.preview`` refused it as ``shared_container`` and ``plex.check.resync`` on
the ``album_split`` tracks fixed it by hand). A fake Plex only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0749_plex_album_splits import SplittingPlex, _service, write_mp3
from tests.unit.automation.test_v0796b_plex_regroup import ModuleTime
from tests.unit.automation.test_v0796b_plex_scan_sweep import _newest_first

import beatneat.automation.plex_regroup_operations as regroup_module
from beatneat.automation.service import AutomationService

FOLDER = "Jennings, Nelson, Colter and Glaser/Wanted! (The Outlaws)"
ORIGINAL = "Wanted! The Outlaws"
ORIGINAL_CREDIT = "Waylon Jennings, Willie Nelson, Jessi Colter, Tompall Glaser"
EXPANDED = "Wanted! The Outlaws (Expanded Edition)"
EXPANDED_CREDIT = "Waylon Jennings, Willie Nelson & Jessi Colter"
ORIGINAL_TRACKS = (
    ("Waylon Jennings", "Honky Tonk Heroes (Like Me)"),
    ("Willie Nelson", "Me and Paul"),
    ("Jessi Colter", "I'm Looking for Blue Eyes"),
    ("Tompall Glaser", "T for Texas"),
)
EXPANDED_TRACKS = (
    ("Waylon Jennings", "Slow Movin' Outlaw"),
    ("Waylon Jennings & Willie Nelson", "Nowhere Road"),
    ("Jessi Colter", "It's Not Easy"),
    ("Willie Nelson", "Healing Hands of Time"),
)
JET_TRACKS = ("Are You Gonna Be My Girl", "Look What You've Done")


def _outlaws_files() -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    for index, (artist, title) in enumerate(ORIGINAL_TRACKS, start=1):
        files[f"{FOLDER}/{artist} - {title}.mp3"] = {
            "title": title,
            "artist": artist,
            "album_artist": ORIGINAL_CREDIT,
            "album": ORIGINAL,
            "date": "1976",
            "track": index,
        }
    for index, (artist, title) in enumerate(EXPANDED_TRACKS, start=12):
        files[f"{FOLDER}/{artist} - {title}.mp3"] = {
            "title": title,
            "artist": artist,
            "album_artist": EXPANDED_CREDIT,
            "album": EXPANDED,
            "date": "2019",
            "track": index,
        }
    for index, title in enumerate(JET_TRACKS, start=1):
        files[f"Jet/Get Born/Jet - {title}.mp3"] = {
            "title": title,
            "artist": "Jet",
            "album_artist": "Jet",
            "album": "Get Born",
            "date": "2003",
            "track": index,
        }
    return files


ECOLOGY_FILES: dict[str, dict[str, Any]] = {
    **{
        f"Rare Earth/Ecology/Rare Earth - {title}.mp3": {
            "title": title,
            "artist": "Rare Earth",
            "album_artist": "Rare Earth",
            "album": "Ecology",
            "date": "1970",
            "track": index,
        }
        for index, title in enumerate(
            ("Born to Wander", "Long Time Leavin'", "Satisfaction Guaranteed"), start=1
        )
    },
    "Rare Earth/Get Ready/Rare Earth - Get Ready.mp3": {
        "title": "Get Ready",
        "artist": "Rare Earth",
        "album_artist": "Rare Earth",
        "album": "Get Ready",
        "date": "1969",
        "track": 6,
    },
}


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(regroup_module, "time", ModuleTime(lambda _seconds: None))
    monkeypatch.setattr(regroup_module, "SCAN_WAIT_SECONDS", 0.0)


def _paths(library: Path, files: dict[str, dict[str, Any]]) -> dict[str, Path]:
    """Each file's title -> its path."""

    return {tags["title"]: library / Path(relative) for relative, tags in files.items()}


def _outlaws(plex: SplittingPlex, paths: dict[str, Path]) -> dict[str, Any]:
    """The example's shape in 4 containers: "Wanted! The Outlaws" (local) mixes two tracks of
    each album and Jet's "Get Born"; the agent-matched original holds the other two; the
    Expanded Edition has its own container and an agent-matched one under Waylon Jennings."""

    original_artist = plex.artist(ORIGINAL_CREDIT)
    expanded_artist = plex.artist(EXPANDED_CREDIT)
    waylon = plex.artist("Waylon Jennings", guid="plex://artist/waylon")
    mixed = plex.album(original_artist, ORIGINAL)
    original = plex.album(original_artist, ORIGINAL, guid="plex://album/wanted-1976", year=1976)
    expanded = plex.album(expanded_artist, EXPANDED)
    agent_expanded = plex.album(
        waylon, EXPANDED, guid="plex://album/wanted-expanded-edition", year=1976
    )
    holds = {
        mixed: [
            "Me and Paul",
            "I'm Looking for Blue Eyes",
            "Nowhere Road",
            "It's Not Easy",
            *JET_TRACKS,
        ],
        original: ["Honky Tonk Heroes (Like Me)", "T for Texas"],
        expanded: ["Slow Movin' Outlaw"],
        agent_expanded: ["Healing Hands of Time"],
    }
    keys: dict[str, str] = {}
    for album, titles in holds.items():
        for title in titles:
            keys[title] = plex.track(album, paths[title])
    return {
        "mixed": mixed,
        "original": original,
        "expanded": expanded,
        "agent_expanded": agent_expanded,
        "tracks": keys,
    }


def _container(plex: SplittingPlex, path: Path) -> tuple[str, str]:
    album = plex.albums[plex.album_of(path)]
    return album["title"], plex.artists[album["artist"]]["title"]


def _held(plex: SplittingPlex, album: str) -> set[str]:
    return {key for key, track in plex.tracks.items() if track["album"] == album}


def _plan(preview: dict[str, Any], album: str) -> dict[str, Any]:
    return next(plan for plan in preview["albums"] if plan["album"] == album)


def _with_settings(service: AutomationService, **update: Any) -> None:
    """The fake service's settings with ``update`` (both ``_settings`` and Plex's)."""

    settings, client, mapper = service._configured_plex()
    changed = settings.model_copy(update=update)
    service._settings = lambda: changed  # type: ignore[method-assign]
    service._configured_plex = lambda **_kwargs: (changed, client, mapper)  # type: ignore[method-assign]


def _strings(paths: list[Path]) -> list[str]:
    return [str(path) for path in paths]


def test_the_outlaws_shared_container_is_split_track_by_track_and_undone(
    tmp_path: Path,
) -> None:
    files = _outlaws_files()
    service, library, plex = _service(tmp_path, files)
    by_title = _paths(library, files)
    paths = list(by_title.values())
    try:
        shape = _outlaws(plex, by_title)
        keys = shape["tracks"]
        check = service.plex_check(paths)
        preview = service.invoke("plex.regroup.preview", {"paths": _strings(paths)})
        result = service.invoke(
            "plex.regroup.execute",
            {"paths": _strings(paths), "confirmation_id": preview["confirmation_id"]},
        )
        after = {title: _container(plex, path) for title, path in by_title.items()}
        held_after = {title: plex.album_of(path) for title, path in by_title.items()}
        mixed_after = _held(plex, shape["mixed"])
        mixed_title = plex.albums[shape["mixed"]]["title"]
        expanded_check = service.plex_check([by_title[title] for _artist, title in EXPANDED_TRACKS])
        journal = service.invoke("plex.regroup.journal", {"run_id": result["run_id"]})
        undone = service.invoke("plex.regroup.undo", {"run_id": result["run_id"]})
        restored = {title: _container(plex, path) for title, path in by_title.items()}
    finally:
        service.close()

    statuses = {item["status"] for item in check["items"] if "Jet" not in str(item["path"])}
    assert statuses == {"album_split"}
    expanded = _plan(preview, EXPANDED)
    original = _plan(preview, ORIGINAL)
    jet = _plan(preview, "Get Born")
    # The Expanded Edition's tracks leave the container titled and credited as the original.
    assert expanded["status"] == "ready"
    assert expanded["target"]["rating_key"] == shape["expanded"]
    assert [container["rating_key"] for container in expanded["merge"]] == [shape["agent_expanded"]]
    assert expanded["refused"] == []
    moves = {move["rating_key"]: move for move in expanded["moves"]}
    assert set(moves) == {keys["Nowhere Road"], keys["It's Not Easy"]}
    for move in moves.values():
        assert move["reasons"] == ["shared_container"]
        assert move["from"]["rating_key"] == shape["mixed"]
        assert move["from"]["title"] == ORIGINAL
        assert move["from"]["artist"] == ORIGINAL_CREDIT
        assert move["staying"] == 4  # the original's two tracks and Jet's two
        assert move["values"] == {"album": EXPANDED, "album_artist": EXPANDED_CREDIT}
    # The original's tracks in it are in their album already: kept, not moved.
    assert original["status"] == "kept_in_shared_container"
    assert original["target"]["rating_key"] == shape["original"]
    assert "moves" not in original and original["merge"] == []
    (kept,) = original["kept_in_shared_container"]
    assert kept["rating_key"] == shape["mixed"]
    assert {track["rating_key"] for track in kept["tracks"]} == {
        keys["Me and Paul"],
        keys["I'm Looking for Blue Eyes"],
    }
    assert kept["other_tracks"] == 4 and kept["reason"] == "shared_container"
    assert "preview regrouping this album" in original["next_step"]
    # Jet's tracks leave on their own as tracks whose tags Plex did not take.
    assert {move["reasons"][-1] for move in jet["moves"]} == {"unrelated_container"}
    assert all(plan["refused"] == [] for plan in preview["albums"] if "refused" in plan)
    assert preview["shared_container_move_count"] == 2
    assert preview["kept_in_shared_container_count"] == 2
    assert preview["settings"]["plex_regroup_shared_containers"] == "move_tracks"
    assert preview["executable"] is True

    assert result["counts"] == {"MERGED": 2}
    assert {state["album"] for state in result["results"]} == {EXPANDED, "Get Born"}
    for _artist, title in EXPANDED_TRACKS:
        assert after[title] == (EXPANDED, EXPANDED_CREDIT)
    assert {held_after[title] for _artist, title in EXPANDED_TRACKS} == {shape["expanded"]}
    assert {after[title] for title in JET_TRACKS} == {("Get Born", "Jet")}
    assert len({held_after[title] for title in JET_TRACKS}) == 1
    # The shared container was never renamed: the original's tracks stay in it.
    assert mixed_after == {keys["Me and Paul"], keys["I'm Looking for Blue Eyes"]}
    assert mixed_title == ORIGINAL
    assert plex.merges[:2] == [
        (shape["expanded"], [shape["agent_expanded"]]),  # the container of nothing else
        (shape["expanded"], plex.merges[1][1]),  # the moves' new containers join the target
    ]
    assert len(plex.merges[1][1]) == 2
    assert expanded_check["counts"]["album_split"] == 0
    assert expanded_check["counts"]["misfiled"] == 0
    entries = {entry["started"]["album"]: entry for entry in journal["entries"]}
    assert entries[EXPANDED]["state"] == "MERGED"
    assert entries[EXPANDED]["event_count"] == 2  # STARTED, MERGED
    started = {move["rating_key"]: move for move in entries[EXPANDED]["started"]["moves"]}
    assert started.keys() == moves.keys()
    assert entries[EXPANDED]["started"]["merge"][0]["rating_key"] == shape["agent_expanded"]

    assert {item["state"] for item in undone["results"]} == {"UNDONE"}
    assert restored["Nowhere Road"] == (ORIGINAL, ORIGINAL_CREDIT)
    assert restored["It's Not Easy"] == (ORIGINAL, ORIGINAL_CREDIT)
    assert restored["Healing Hands of Time"] == (EXPANDED, "Waylon Jennings")
    assert restored["Slow Movin' Outlaw"] == (EXPANDED, EXPANDED_CREDIT)
    assert {restored[title] for title in JET_TRACKS} == {(ORIGINAL, ORIGINAL_CREDIT)}


def test_a_later_regroup_merges_the_kept_container(tmp_path: Path) -> None:
    files = _outlaws_files()
    service, library, plex = _service(tmp_path, files)
    by_title = _paths(library, files)
    paths = _strings(list(by_title.values()))
    try:
        shape = _outlaws(plex, by_title)
        first = service.invoke("plex.regroup.preview", {"paths": paths})
        service.invoke(
            "plex.regroup.execute", {"paths": paths, "confirmation_id": first["confirmation_id"]}
        )
        later = service.invoke("plex.regroup.preview", {"paths": paths})
        result = service.invoke(
            "plex.regroup.execute", {"paths": paths, "confirmation_id": later["confirmation_id"]}
        )
        held = {plex.album_of(by_title[title]) for _artist, title in ORIGINAL_TRACKS}
        check = service.plex_check(list(by_title.values()))
    finally:
        service.close()

    (original,) = later["albums"]
    assert original["album"] == ORIGINAL and original["status"] == "ready"
    assert [container["rating_key"] for container in original["merge"]] == [shape["mixed"]]
    assert "kept_in_shared_container" not in original
    assert result["counts"] == {"MERGED": 1}
    assert held == {shape["original"]}
    assert check["counts"]["album_split"] == 0 and check["counts"]["misfiled"] == 0


def test_the_confirmation_binds_the_shared_containers_moves(tmp_path: Path) -> None:
    files = _outlaws_files()
    service, library, plex = _service(tmp_path, files)
    by_title = _paths(library, files)
    paths = _strings(list(by_title.values()))
    try:
        shape = _outlaws(plex, by_title)
        first = service.invoke("plex.regroup.preview", {"paths": paths})
        again = service.invoke("plex.regroup.preview", {"paths": paths})
        # Plex files one of the Expanded Edition's tracks in its album meanwhile.
        plex.tracks[shape["tracks"]["It's Not Easy"]]["album"] = shape["expanded"]
        changed = service.invoke("plex.regroup.preview", {"paths": paths})
        with pytest.raises(ValueError, match="confirmation"):
            service.invoke(
                "plex.regroup.execute",
                {"paths": paths, "confirmation_id": first["confirmation_id"]},
            )
        edits_after_refusal = list(plex.reparent_edits)
    finally:
        service.close()

    assert first["confirmation_id"] == again["confirmation_id"]
    assert changed["confirmation_id"] != first["confirmation_id"]
    (move,) = _plan(changed, EXPANDED)["moves"]
    assert move["rating_key"] == shape["tracks"]["Nowhere Road"]
    assert move["staying"] == 4  # the original's two tracks and Jet's two
    assert edits_after_refusal == []


def test_refuse_keeps_the_0_8_0_shared_container_refusal(tmp_path: Path) -> None:
    files = _outlaws_files()
    service, library, plex = _service(tmp_path, files)
    by_title = _paths(library, files)
    paths = _strings(list(by_title.values()))
    try:
        shape = _outlaws(plex, by_title)
        moving = service.invoke("plex.regroup.preview", {"paths": paths})
        _with_settings(service, plex_regroup_shared_containers="refuse")
        preview = service.invoke("plex.regroup.preview", {"paths": paths})
    finally:
        service.close()

    expanded = _plan(preview, EXPANDED)
    original = _plan(preview, ORIGINAL)
    assert preview["settings"]["plex_regroup_shared_containers"] == "refuse"
    assert expanded["refused"] == [
        {"rating_key": shape["mixed"], "reason": "shared_container", "other_tracks": 4}
    ]
    assert not expanded.get("moves")
    assert expanded["status"] == "ready"  # the agent-matched container still merges
    assert original["refused"] == [
        {"rating_key": shape["mixed"], "reason": "shared_container", "other_tracks": 4}
    ]
    assert original["status"] == "blocked"
    assert "kept_in_shared_container" not in original
    assert preview["shared_container_move_count"] == 0
    assert preview["confirmation_id"] != moving["confirmation_id"]


def test_without_a_container_of_the_albums_title_the_moves_create_it(tmp_path: Path) -> None:
    service, library, plex = _service(tmp_path, ECOLOGY_FILES)
    by_title = _paths(library, ECOLOGY_FILES)
    ecology = [by_title[title] for title in by_title if title != "Get Ready"]
    try:
        rare_earth = plex.artist("Rare Earth", guid="plex://artist/rare-earth")
        get_ready = plex.album(rare_earth, "Get Ready", guid="plex://album/get-ready", year=1969)
        generation = plex.album(rare_earth, "Generation")
        get_ready_track = plex.track(get_ready, by_title["Get Ready"])
        born = plex.track(get_ready, by_title["Born to Wander"])
        leavin = plex.track(get_ready, by_title["Long Time Leavin'"])
        satisfaction = plex.track(generation, by_title["Satisfaction Guaranteed"])
        _with_settings(service, plex_regroup_shared_containers="refuse")
        refused = service.invoke("plex.regroup.preview", {"paths": _strings(ecology)})
        _with_settings(service, plex_regroup_shared_containers="move_tracks")
        preview = service.invoke("plex.regroup.preview", {"paths": _strings(ecology)})
        result = service.invoke(
            "plex.regroup.execute",
            {"paths": _strings(ecology), "confirmation_id": preview["confirmation_id"]},
        )
        after = {plex.album_of(path) for path in ecology}
        after_names = {_container(plex, path) for path in ecology}
        get_ready_after = _held(plex, get_ready)
        undone = service.invoke("plex.regroup.undo", {"run_id": result["run_id"]})
        restored = {path.name: _container(plex, path) for path in ecology}
    finally:
        service.close()

    (before,) = refused["albums"]
    assert before["status"] == "target_missing"  # 0.8.0: the targeted scan's case
    (plan,) = preview["albums"]
    assert plan["target_choice"] == "target_missing"
    assert plan["status"] == "ready" and plan["target"] is None
    assert {move["rating_key"] for move in plan["moves"]} == {born, leavin}
    assert {move["staying"] for move in plan["moves"]} == {1}
    assert {move["reasons"][0] for move in plan["moves"]} == {"shared_container"}
    assert [container["rating_key"] for container in plan["merge"]] == [generation]
    assert [track["rating_key"] for track in plan["merge"][0]["tracks"]] == [satisfaction]
    assert preview["scan_count"] == 0
    assert result["counts"] == {"MERGED": 1}
    (entry,) = result["results"]
    assert entry["merged"]["after_moves"]["merged"][-1] == generation
    assert len(after) == 1 and after_names == {("Ecology", "Rare Earth")}
    assert get_ready_after == {get_ready_track}  # the shared container keeps its own track
    assert plex.albums[get_ready]["title"] == "Get Ready"
    assert {item["state"] for item in undone["results"]} == {"UNDONE"}
    assert restored == {
        "Rare Earth - Born to Wander.mp3": ("Get Ready", "Rare Earth"),
        "Rare Earth - Long Time Leavin'.mp3": ("Get Ready", "Rare Earth"),
        "Rare Earth - Satisfaction Guaranteed.mp3": ("Generation", "Rare Earth"),
    }


def test_the_after_resync_regroup_moves_shared_containers_tracks(tmp_path: Path) -> None:
    files = _outlaws_files()
    service, library, plex = _service(tmp_path, files)
    by_title = _paths(library, files)
    try:
        shape = _outlaws(plex, by_title)
        regroup = service._plex_regroup().after_resync(list(by_title.values()), origin="test")
        after = {title: _container(plex, path) for title, path in by_title.items()}
    finally:
        service.close()

    assert regroup is not None and regroup["mode"] == "regroup"
    summary = regroup["preview"]
    assert summary["shared_container_move_count"] == 2
    assert summary["kept_in_shared_container_count"] == 2
    albums = {album["album"]: album for album in summary["albums"]}
    assert albums[EXPANDED]["shared_container_moves"] == 2
    assert albums[EXPANDED]["refused"] == []
    assert albums[ORIGINAL]["kept_in_shared_container"] == [shape["mixed"]]
    assert regroup["result"]["counts"] == {"MERGED": 2}
    for _artist, title in EXPANDED_TRACKS:
        assert after[title] == (EXPANDED, EXPANDED_CREDIT)
    assert after["Me and Paul"] == (ORIGINAL, ORIGINAL_CREDIT)


def test_the_post_scan_sweeps_regroup_moves_shared_containers_tracks(tmp_path: Path) -> None:
    # Jet's tracks are files the inventory does not know (as in the example, outside the
    # regroup's paths): the sweep leaves them alone and they stay in the shared container.
    files = {
        relative: tags for relative, tags in _outlaws_files().items() if tags["artist"] != "Jet"
    }
    service, library, plex = _service(tmp_path, files, plex_sync_mode="automatic")
    by_title = _paths(library, files)
    for index, title in enumerate(JET_TRACKS, start=1):
        by_title[title] = write_mp3(
            library / "Jet" / "Get Born" / f"Jet - {title}.mp3",
            title=title,
            artist="Jet",
            album_artist="Jet",
            album="Get Born",
            date="2003",
            track=index,
        )
    try:
        _newest_first(plex)
        shape = _outlaws(plex, by_title)
        preview = service.invoke("plex.post_scan_sweep.preview", {"after_rating_key": "1000"})
        result = service.invoke(
            "plex.post_scan_sweep.execute",
            {"confirmation_id": preview["confirmation_id"], "after_rating_key": "1000"},
        )
        after = {title: _container(plex, path) for title, path in by_title.items()}
        mixed_after = _held(plex, shape["mixed"])
    finally:
        service.close()

    assert preview["counts"]["album_split"] == 8
    assert sorted(preview["regroup_paths"]) == sorted(
        str(by_title[title]) for _artist, title in (*ORIGINAL_TRACKS, *EXPANDED_TRACKS)
    )
    assert result["mode"] == "repair"
    regroup = result["regroup"]
    assert regroup["mode"] == "regroup"
    assert regroup["preview"]["shared_container_move_count"] == 2
    assert regroup["result"]["counts"] == {"MERGED": 1}
    for _artist, title in EXPANDED_TRACKS:
        assert after[title] == (EXPANDED, EXPANDED_CREDIT)
    keys = shape["tracks"]
    assert mixed_after == {
        keys["Me and Paul"],
        keys["I'm Looking for Blue Eyes"],
        *(keys[title] for title in JET_TRACKS),
    }
