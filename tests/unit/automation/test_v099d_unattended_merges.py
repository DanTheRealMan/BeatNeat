"""0.9.9: which split albums a job merges in Plex when nobody confirmed the list of them.

The owner's rule: a split inside one folder is merged, one across folders is held and named. A
merge has no Undo in Plex. Every way that syncs without a person's question is a case here. The
Plex server is the in-process stand-in of ``test_v0749_plex_album_splits``; synthetic MP3 files
only."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation import test_v0749_plex_album_splits as splits
from tests.unit.automation.test_v099d_plex_sync_merges import DatedPlex

from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.plex_album_split_repair import HELD_IN_FOLDERS, record_held_splits
from beatneat.automation.plex_va_split_operations import clear_snapshots
from beatneat.automation.service import (
    AutomationService,
    _combine_plex_lane_results,
    _PlexScanWatch,
)

# The stand-in's own fixture: no waiting between the checks of a sync.
_fast = splits._fast

Way = Callable[[AutomationService, list[Path]], Any]


def _confirmed(service: AutomationService, paths: list[Path]) -> Any:
    scope = {"paths": [str(path) for path in paths], "scan_required": False}
    preview = service.invoke("plex.sync.preview", scope)
    return service.invoke(
        "plex.sync.execute", {**scope, "confirmation_id": preview["confirmation_id"]}
    )


def _confirmed_folder(service: AutomationService, paths: list[Path]) -> Any:
    roots = {"roots": [str(service.list_roots()["items"][0]["path"])]}
    preview = service.invoke("plex.folder_sync.preview", roots)
    return service.invoke(
        "plex.folder_sync.execute", {**roots, "confirmation_id": preview["confirmation_id"]}
    )


def _follow_up(service: AutomationService, paths: list[Path], **more: Any) -> Any:
    options: dict[str, Any] = {"automatic_followup": True, "scan_required": False, **more}
    preview = service.preview_plex_sync(paths, **options)
    return service.execute_plex_sync(
        paths, confirmation_id=str(preview["confirmation_id"]), **options
    )


def _nightly(service: AutomationService, paths: list[Path]) -> Any:
    return _follow_up(service, paths, check_catalog=True, new_items_after="1")


def _applied(service: AutomationService, paths: list[Path]) -> Any:
    return service._automatic_plex_after_apply(paths, scan_required=False, pending_discovery=())


def _covers(service: AutomationService, paths: list[Path]) -> Any:
    return service._automatic_plex_after_apply(paths, scan_required=False)


def _full_auto(service: AutomationService, paths: list[Path]) -> Any:
    watch = _PlexScanWatch()
    watch.new_items_after = "1"
    return service._automatic_plex_after_apply(paths, scan_required=False, scan_watch=watch)


def _artist_names(service: AutomationService, paths: list[Path]) -> Any:
    return service._artist_names()._synchronize_plex(
        paths,
        fields=["artist", "album_artist", "album", "title", "date"],
        scan_required=False,
        renamed=[],
        new_items_after="1",
    )


def _duplicates(service: AutomationService, paths: list[Path]) -> Any:
    return service._duplicate_copies()._synchronize_plex(paths, [], new_items_after="1")


def _plex_check(service: AutomationService, paths: list[Path]) -> Any:
    return service._plex_check().resync_paths(
        [str(path) for path in paths],
        fields=None,
        batch_size=100,
        pause_seconds=0,
        verify=False,
    )


CONFIRMED: dict[str, Way] = {
    "a confirmed sync": _confirmed,
    "a confirmed folder sync": _confirmed_folder,
}
UNATTENDED: dict[str, Way] = {
    "the automatic update": _follow_up,
    "the nightly retry": _nightly,
    "after an Apply": _applied,
    "after a cover write": _covers,
    "Full Auto": _full_auto,
    "artist names": _artist_names,
    "removed duplicates": _duplicates,
    "the Plex check": _plex_check,
}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Any]]:
    """Opens a library whose album ``Buddha`` is in the named folders, two tracks in each half."""

    opened: list[AutomationService] = []

    def build(
        folders: tuple[str, str], *, album_artist: str = "Blink", **settings: Any
    ) -> tuple[AutomationService, DatedPlex, list[Path]]:
        monkeypatch.setattr(splits, "SplittingPlex", DatedPlex)
        files = {
            f"Blink/{folders[index % 2]}/{title}.mp3": {
                "title": title,
                "artist": "Blink",
                "album_artist": album_artist,
                "track": index + 1,
            }
            for index, title in enumerate(splits.TITLES)
        }
        service, root, plex = splits._service(
            tmp_path, files, **{"plex_sync_mode": "automatic", **settings}
        )
        opened.append(service)
        return (
            service,
            plex,
            [
                next(root.glob(f"Blink/{folders[index % 2]}/{title}.mp3"))
                for index, title in enumerate(splits.TITLES)
            ],
        )

    yield build
    for service in opened:
        service.close()
    invalidate_album_catalog_cache()


LAYOUTS = {
    "one folder": ("Buddha", "Buddha"),
    "two folders": ("Buddha", "Buddha (iPod)"),
    # The folders of one album's discs are two folders, as for every merge inside a folder.
    "disc folders": ("Buddha/CD1", "Buddha/CD2"),
}


def _held(result: Any) -> list[dict[str, Any]]:
    """The albums that a job's result names as held, also in a run of several batches."""

    parts = result.get("batches", [result])
    return [album for part in parts for album in part.get("held_split_albums") or ()]


def _named(service: AutomationService) -> list[tuple[str, str, str]]:
    """What Activity says of held albums: each row's title and its first album."""

    named: list[tuple[str, str, str]] = []
    for entry in read_activity(service.session_factory).entries:
        if "held" in entry.title:
            first = read_activity_detail(service.session_factory, entry).tracks[0]
            named.append((entry.title, first.title, first.detail))
    return named


HELD_ROW = [("Plex sync held 1 split album", "Blink · Buddha", "2 albums in Plex")]


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("way", [*CONFIRMED, *UNATTENDED])
def test_only_a_confirmed_sync_merges_a_split_across_folders(
    library: Any, way: str, layout: str
) -> None:
    service, plex, paths = library(LAYOUTS[layout])
    artist = plex.artist("Blink")
    halves = [plex.album(artist, "Buddha", year=1994) for _half in range(2)]
    for index, path in enumerate(paths):
        plex.track(halves[index % 2], path)

    result = (CONFIRMED | UNATTENDED)[way](service, paths)

    if way in CONFIRMED or layout == "one folder":
        assert len(plex.merges) == 1 and len({plex.album_of(path) for path in paths}) == 1
        assert _held(result) == [] and _named(service) == []
        return
    assert plex.merges == []
    [album] = _held(result)
    assert (album["album_artist"], album["album"], album["plex_album_count"]) == (
        "Blink",
        "Buddha",
        2,
    )
    assert album["folders"] == sorted({str(path.parent) for path in paths})
    assert album["message"] == HELD_IN_FOLDERS and "Duplicate albums" in HELD_IN_FOLDERS
    assert album["next_step"] == {"operation": "plex.album_duplicates.audit"}
    assert _named(service) == HELD_ROW


def test_the_parts_inside_each_folder_are_merged_when_the_album_is_held(library: Any) -> None:
    service, plex, paths = library(LAYOUTS["two folders"])
    artist = plex.artist("Blink")
    parts = [plex.album(artist, "Buddha", year=1994) for _part in range(4)]
    for index, path in enumerate(paths):
        plex.track(parts[index % 4], path)

    result = _full_auto(service, paths)

    by_folder = {
        folder: {plex.album_of(path) for path in paths if path.parent == folder}
        for folder in {path.parent for path in paths}
    }
    assert [len(albums) for albums in by_folder.values()] == [1, 1]
    assert len(set().union(*by_folder.values())) == 2 and len(plex.merges) == 2
    assert [album["plex_album_count"] for album in _held(result)] == [2]
    assert _named(service) == HELD_ROW


@pytest.mark.parametrize("way", [*CONFIRMED, *UNATTENDED])
def test_two_albums_that_get_one_title_are_not_merged_unasked(library: Any, way: str) -> None:
    service, plex, paths = library(LAYOUTS["two folders"])
    artist = plex.artist("Blink")
    halves = [plex.album(artist, title, year=1994) for title in ("Buddha", "Buddha (Demo)")]
    for index, path in enumerate(paths):
        plex.track(halves[index % 2], path)

    result = (CONFIRMED | UNATTENDED)[way](service, paths)

    # Each folder's tracks are one album in Plex. (The edits made an album for every track.)
    assert len({plex.album_of(path) for path in paths}) == (1 if way in CONFIRMED else 2)
    assert [album["plex_album_count"] for album in _held(result)] == (
        [] if way in CONFIRMED else [2]
    )


@pytest.mark.parametrize("way", [*CONFIRMED, *UNATTENDED])
def test_an_album_that_the_sync_takes_apart_comes_together_again(library: Any, way: str) -> None:
    """Plex makes a new album for every track whose album artist a sync edits."""

    service, plex, paths = library(LAYOUTS["disc folders"])
    whole = plex.album(plex.artist("Blink feat. Someone"), "Buddha", year=1994)
    for path in paths:
        plex.track(whole, path)

    result = (CONFIRMED | UNATTENDED)[way](service, paths)

    assert plex.reparent_edits and len({plex.album_of(path) for path in paths}) == 1
    assert _held(result) == []


@pytest.mark.parametrize("title", ["Buddha", "[Unknown Album]"])
def test_an_album_that_the_scan_added_comes_together_again(library: Any, title: str) -> None:
    """Plex files the new tracks of both discs into one album; the sync's edits split it. Tracks
    that Plex has no title for are only side by side, not an album."""

    service, plex, paths = library(LAYOUTS["disc folders"])
    whole = plex.album(plex.artist("Blink feat. Someone"), title, year=1994)
    for path in paths:
        plex.scanner_albums[plex_folder(path, plex)] = whole

    result = _follow_up(service, paths, scan_required=True)

    together = title == "Buddha"
    assert plex.reparent_edits
    assert len({plex.album_of(path) for path in paths}) == (1 if together else 2)
    assert [album["plex_album_count"] for album in _held(result)] == ([] if together else [2])


def plex_folder(path: Path, plex: DatedPlex) -> str:
    return splits.Mapper(plex.library).to_plex(path).rpartition("/")[0]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_various_artists_repair_follows_the_rule(library: Any, layout: str) -> None:
    clear_snapshots()
    service, plex, paths = library(
        LAYOUTS[layout],
        album_artist="Various Artists",
        plex_various_artists_split_repair_scope="all",
        plex_check_resync_pause_seconds=0,
    )
    for path in paths:
        plex.track(plex.album(plex.artist(path.stem), "Buddha", year=1994), path)
    preview = service.invoke("plex.various_artists_splits.repair.preview", {})

    result = service.invoke(
        "plex.various_artists_splits.repair.execute",
        {"paths": preview["paths"], "confirmation_id": preview["confirmation_id"]},
    )

    folders = len({path.parent for path in paths})
    assert result["counts"]["repaired"] == len(paths)
    assert len({plex.album_of(path) for path in paths}) == folders
    held = [album for batch in result["batches"] for album in batch["sync"]["held_split_albums"]]
    assert [album["plex_album_count"] for album in held] == ([] if folders == 1 else [2])


def test_a_batch_names_a_held_album_in_activity_once(library: Any) -> None:
    """Full Auto syncs the same tracks in several lanes."""

    service, plex, paths = library(LAYOUTS["two folders"])
    artist = plex.artist("Blink")
    halves = [plex.album(artist, "Buddha", year=1994) for _half in range(2)]
    for index, path in enumerate(paths):
        plex.track(halves[index % 2], path)
    watch = _PlexScanWatch()
    lanes = {
        name: service._automatic_plex_after_apply(paths, scan_required=False, scan_watch=watch)
        for name in ("wave", "check again")
    }

    combined = _combine_plex_lane_results(lanes)

    assert combined is not None and len(combined["held_split_albums"]) == 1
    assert _named(service) == HELD_ROW


def test_activity_names_every_held_album(library: Any) -> None:
    service, _plex, _paths = library(LAYOUTS["one folder"])
    held = [
        {"album_artist": "AC/DC", "album": f"Highway {number}", "plex_album_count": 2}
        for number in range(45)
    ]

    record_held_splits(service.session_factory, held)

    feed = read_activity(service.session_factory)
    rows = [entry for entry in feed.entries if "held" in entry.title]
    assert [entry.title for entry in rows] == [
        "Plex sync held 5 split albums",
        "Plex sync held 20 split albums",
        "Plex sync held 20 split albums",
    ]
    named = {
        track.title
        for entry in rows
        for track in read_activity_detail(service.session_factory, entry).tracks
    }
    assert named == {f"AC/DC · Highway {number}" for number in range(45)}


def test_merges_can_be_off(library: Any) -> None:
    service, plex, paths = library(LAYOUTS["two folders"], plex_merge_sync_album_splits=False)
    artist = plex.artist("Blink")
    halves = [plex.album(artist, "Buddha", year=1994) for _half in range(2)]
    for index, path in enumerate(paths):
        plex.track(halves[index % 2], path)

    result = _full_auto(service, paths)

    assert plex.merges == [] and result["album_consolidation_skipped_count"] == 1
    assert _held(result) == [] and _named(service) == []
