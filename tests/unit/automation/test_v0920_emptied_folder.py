"""An album's old folder goes once everything in it has moved, and Undo makes it again (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library
from tests.unit.automation.test_v0786_removed_folder_rescan import (  # noqa: F401
    ScanningPlex,
    plexed,
)
from tests.unit.automation.test_v0920_folder_rest import NEW, OLD, Crash, put, tree
from tests.unit.automation.test_v0920_folder_rest_everywhere import OLD as RIP
from tests.unit.automation.test_v0920_folder_rest_everywhere import _full_auto, approved, bulk

from beatneat.application import folder_rest
from beatneat.application.folder_rest import FolderRestService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path, naming_template=YEAR_PATTERN) as ready:
        yield ready


def folders(library: NamedLibrary) -> set[str]:
    return {library.below(path) for path in library.root.rglob("*") if path.is_dir()}


def test_the_folder_of_an_album_with_only_songs_goes_and_comes_back(library: NamedLibrary) -> None:
    album = library.album(OLD, 3, year="1969")
    before = tree(library)
    preview = library.service.preview_filename_rename(album)
    assert [entry["message"] for entry in preview["moving_along"]] == [
        'The old folder "Coastlines" is removed once it is empty.'
    ]
    renamed = library.rename(album)
    assert folders(library) == {"The Alders", NEW}
    assert "moved_along" not in renamed  # nothing to say beside the songs
    assert FolderRestService(library.service.session_factory).lists([renamed["operation_id"]]) == (
        ("Old folder Coastlines", "Removed: it was empty."),
    )

    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before
    library.rename(album)  # and once more
    assert folders(library) == {"The Alders", NEW}


def test_it_goes_after_the_other_files_with_the_folders_of_the_discs(
    library: NamedLibrary,
) -> None:
    songs = [
        library.song(
            f"{OLD}/CD{disc}/01.mp3", title=f"Disc {disc}", track=1, disc=str(disc), year="1969"
        )
        for disc in (1, 2)
    ]
    put(library, f"{OLD}/Scans/Booklet/1.png")
    put(library, f"{OLD}/CD1/Thumbs.db")
    before, places = tree(library), folders(library)
    renamed = library.rename(songs)
    assert not (library.root / OLD).exists()
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before
    assert {place for place in folders(library) if not place.startswith(NEW)} == places


def test_bulk_apply_and_the_last_song_empty_the_folder(library: NamedLibrary) -> None:
    library.service.update_settings({"backup_strategy": "database_history"})
    album = library.album(RIP, 3, year="1999")
    selections = approved(library, album)
    bulk(library, selections[:2])
    assert (library.root / RIP).is_dir()
    preview = library.service.preview_review_apply(album[2], selections[2]["candidate_id"])
    assert preview["moving_along"][0]["count"] == 0
    # An empty folder alone needs no backup of the song.
    assert not preview["backup_retained"]
    library.apply(album[2], selections[2]["candidate_id"])
    assert folders(library) == {"Incoming", "The Alders", NEW}


@pytest.mark.parametrize(
    ("pattern", "destination"),
    [(YEAR_PATTERN, NEW), ("{album_artist}/{album}/{disc_track} - {title}.mp3", OLD)],
)
def test_full_auto_empties_the_folder_and_each_song_can_come_back_alone(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, pattern: str, destination: str
) -> None:
    library.service.update_settings({"backup_strategy": "full_file", "naming_template": pattern})
    album = library.album(RIP, 3, year="1999")
    before = tree(library)
    candidates = {song: library.approve(song, date="1969") for song in album}
    _plan, result = _full_auto(library, candidates, monkeypatch)
    assert folders(library) == {"Incoming", "The Alders", destination}
    for item in result["items"]:  # the first song first: its folder is gone
        library.service.undo_review_apply(item["metadata_operation_id"])
    assert set(tree(library)) == set(before)


@pytest.mark.parametrize("what", ("a late file", "an empty folder", "a file in use"))
def test_a_folder_with_anything_in_it_stays(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    album = library.album(OLD, 2, year="1969")
    put(library, f"{OLD}/rip.log")
    if what == "an empty folder":
        (library.root / OLD / "Mine").mkdir()
        library.rename(album)
        assert (library.root / OLD / "Mine").is_dir()
    elif what == "a late file":
        remove = folder_rest._remove_emptied

        def arrives_first(*values: object) -> list[str]:
            put(library, f"{OLD}/late.txt")
            return remove(*values)  # type: ignore[arg-type]

        monkeypatch.setattr(folder_rest, "_remove_emptied", arrives_first)
        library.rename(album)
        assert (library.root / OLD / "late.txt").is_file()
    elif os.name != "nt":
        pytest.skip("Only Windows keeps an open file in its place.")
    else:
        with (library.root / OLD / "rip.log").open("rb"):
            renamed = library.rename(album)
        assert (library.root / OLD / "rip.log").is_file()
        assert renamed["moved_along"]["message"] == (
            '"rip.log" stays where it is. Another program is using it.'
        )


@pytest.mark.parametrize(
    ("folder", "settings"),
    (
        (".", {}),
        ("The Alders", {}),
        ("Downloads", {}),
        ("Fresh", {"intake_folders": ["Fresh"]}),
        (OLD, {"move_folder_rest": False}),
    ),
)
def test_a_folder_that_is_not_the_albums_own_stays_empty(
    library: NamedLibrary, folder: str, settings: dict[str, object]
) -> None:
    if "intake_folders" in settings:
        settings = {"intake_folders": [str(library.root / "Fresh")]}
    library.service.update_settings(settings)
    album = library.album(folder, 2, year="1969")
    preview = library.service.preview_filename_rename(album)
    assert len(preview["changes"]) == 2 and preview["moving_along"] == []
    library.rename(album)
    assert (library.root / folder).is_dir()


def test_the_next_start_removes_the_folder_and_undo_still_makes_it_again(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = library.album(OLD, 2, year="1969")
    put(library, f"{OLD}/Scans/front.png")
    before = tree(library)
    remove = folder_rest._remove_emptied

    def removed_then_crash(*values: object) -> None:
        remove(*values)  # type: ignore[arg-type]
        raise Crash

    monkeypatch.setattr(folder_rest, "_remove_emptied", removed_then_crash)
    with pytest.raises(Crash):
        library.rename(album)
    monkeypatch.undo()
    service = FolderRestService(library.service.session_factory)
    (operation,) = service._store.unfinished()
    recover_media_transactions(library.service.session_factory)
    assert folders(library) == {"The Alders", NEW, f"{NEW}/Scans"}
    assert service._store.events(operation)[-1].details["removed"] == [[0, "Scans"], [0, "."]]
    library.service.undo_filename_rename(service._store.events(operation)[0].parent_operation_id)
    assert tree(library) == before


@pytest.mark.parametrize(
    ("old", "scanned"),
    (("The Alders/Coastlines", "/music/The Alders"), ("The Alders - Coastlines", "/music")),
)
def test_plex_notices_that_the_songs_left_a_folder_that_is_gone(
    plexed: tuple[AutomationService, Path, ScanningPlex],  # noqa: F811
    tmp_path: Path,
    old: str,
    scanned: str,
) -> None:
    service, music, plex = plexed
    service.update_settings(
        {
            "plex_sync_mode": "automatic",
            "path_update_mode": "standardized",
            "naming_template": YEAR_PATTERN,
            "backup_directory": str(tmp_path / "backups"),
        }
    )
    library = NamedLibrary(service, music)
    album = library.album(old, 2, year="1969")
    for song in album:
        plex.index(song)
    preview = service.preview_filename_rename(album)
    renamed = service.execute_filename_rename(album, confirmation_id=preview["confirmation_id"])
    new = [Path(change["target"]) for change in renamed["changes"]]
    assert not (music / old).exists()
    assert scanned in plex.scans
    assert all(plex.listed(song) for song in new) and not any(plex.listed(song) for song in album)

    service.undo_filename_rename(renamed["operation_id"])
    assert all(plex.listed(song) for song in album) and not any(plex.listed(song) for song in new)
