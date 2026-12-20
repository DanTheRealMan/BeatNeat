"""Apply, Bulk Apply and Full Auto take an album's other files along as Rename does (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.automation.test_v0920_album_folders import only_the_short_form_fits
from tests.unit.automation.test_v0920_album_folders_everywhere import _full_auto
from tests.unit.automation.test_v0920_folder_rest import Crash, crash_after, others, put, tree

from beatneat.application import folder_rest_plan
from beatneat.application.transaction_recovery import recover_media_transactions

OLD = "Incoming/The Alders - Coastlines [FLAC]"
NEW = "The Alders/Coastlines (1969)"
ALL = ("rip.log", "Scans/front.png", "cover.jpg")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path) as ready:
        yield ready


def album_with_files(library: NamedLibrary, songs: int = 3, folder: str = OLD) -> list[Path]:
    album = library.album(folder, songs, year="1999")
    for name in ALL:
        put(library, f"{folder}/{name}")
    return album


def approved(library: NamedLibrary, songs: list[Path]) -> list[dict[str, str]]:
    return [
        {"path": str(song), "candidate_id": library.approve(song, date="1969")} for song in songs
    ]


def bulk(library: NamedLibrary, selections: list[dict[str, str]]) -> dict[str, Any]:
    preview = library.service.preview_bulk_review_apply(selections)
    result: dict[str, Any] = library.service.execute_bulk_review_apply(
        selections,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    return {**preview, **result}


def test_bulk_apply_takes_the_files_along_after_the_last_song(library: NamedLibrary) -> None:
    library.service.update_settings({"backup_strategy": "database_history"})
    album = album_with_files(library)
    before = tree(library)
    result = bulk(library, approved(library, album))
    assert [entry["names"] for entry in result["moving_along"]] == [["rip.log", "Scans/front.png"]]
    assert result["moved_along"]["message"] == "2 other files moved along."
    assert others(library) == {f"{NEW}/{name}" for name in ALL}

    library.service.undo_bulk_review_apply(result["operation_id"])

    assert others(library) == {f"{OLD}/{name}" for name in ALL}
    assert tree(library) == before


def test_bulk_apply_keeps_the_originals_also_when_only_other_files_go_along(
    library: NamedLibrary,
) -> None:
    library.service.update_settings({"backup_strategy": "database_history"})
    album = album_with_files(library)
    (library.root / OLD / "cover.jpg").unlink()
    before = tree(library)
    result = bulk(library, approved(library, album))
    assert result["backup_retained"]
    assert result["moved_along"]["moved"] == 2
    library.service.undo_bulk_review_apply(result["operation_id"])
    assert tree(library) == before


def test_part_of_an_album_leaves_the_files_where_they_are(library: NamedLibrary) -> None:
    album = album_with_files(library)
    result = bulk(library, approved(library, album[:2]))
    assert result["moving_along"] == [] and "moved_along" not in result
    assert f"{OLD}/rip.log" in others(library)


def test_the_last_song_of_an_album_takes_the_files_along(library: NamedLibrary) -> None:
    # Such a song keeps its original also under this setting.
    library.service.update_settings({"backup_strategy": "database_history"})
    album = album_with_files(library)
    # The first songs take a copy of the cover along, and that holds the last one back.
    (library.root / OLD / "cover.jpg").unlink()
    selections = approved(library, album)
    bulk(library, selections[:2])
    before = tree(library)

    preview = library.service.preview_review_apply(album[2], selections[2]["candidate_id"])
    assert preview["moving_along"][0]["count"] == 2
    assert preview["backup_retained"]
    result = library.apply(album[2], selections[2]["candidate_id"])

    assert result["moved_along"]["moved"] == 2
    assert f"{NEW}/Scans/front.png" in others(library)
    library.service.undo_review_apply(result["operation_id"])
    assert tree(library) == before


def test_a_file_that_arrives_after_the_preview_keeps_the_others_there(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The songs were confirmed and move. What moves along was confirmed as a list."""

    album = album_with_files(library)
    selections = approved(library, album)
    from beatneat.application.metadata_mutation import MetadataMutationExecutor

    apply = MetadataMutationExecutor.apply

    def apply_then_add(executor: MetadataMutationExecutor, **values: Any) -> Any:
        receipt = apply(executor, **values)
        put(library, f"{OLD}/late.txt")
        return receipt

    monkeypatch.setattr(MetadataMutationExecutor, "apply", apply_then_add)
    result = bulk(library, selections)
    assert library.folders() == {NEW: 3}
    assert result["moved_along"]["message"] == (
        "The other files stay in the old folder. Something in the folder changed after the preview."
    )
    assert f"{OLD}/rip.log" in others(library)


def test_full_auto_takes_the_files_along_and_says_it_in_one_line(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = album_with_files(library)
    candidates = {song: library.approve(song, date="1969") for song in album}
    before = tree(library)
    _plan, result = _full_auto(library, candidates, monkeypatch)
    assert library.folders() == {NEW: 3}, result["items"]
    assert result["moved_along"]["message"] == "2 other files moved along."
    assert others(library) == {f"{NEW}/{name}" for name in ALL}
    for item in reversed(result["items"]):
        library.service.undo_review_apply(item["metadata_operation_id"])
    assert set(tree(library)) == set(before)


def test_full_auto_lists_the_files_before_it_is_confirmed(library: NamedLibrary) -> None:
    album = album_with_files(library)
    library.service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
        }
    )
    preview = library.service.preview_full_auto(album)["preview"]
    (entry,) = preview["folder_rests"]
    assert entry["names"] == ["rip.log", "Scans/front.png"]
    assert entry["path"] == str(album[-1])


@pytest.mark.parametrize("files_first", (0, 1))
def test_the_next_start_finishes_a_bulk_apply_that_stopped_there(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, files_first: int
) -> None:
    album = album_with_files(library)
    crash_after(monkeypatch, files_first)
    with pytest.raises(Crash):
        bulk(library, approved(library, album))
    monkeypatch.undo()
    recover_media_transactions(library.service.session_factory)
    assert others(library) == {f"{NEW}/{name}" for name in ALL}


@pytest.mark.parametrize(
    ("folder", "goes"),
    (
        ("Incoming/The Alders - Coastlines", True),
        ("Incoming/Coastlines rip", False),
        ("Rips", False),
    ),
)
def test_songs_without_tags_take_the_files_along_only_from_a_folder_with_the_albums_name(
    library: NamedLibrary, folder: str, goes: bool
) -> None:
    songs = library.album(folder, 2, artist="", album_artist=None, album=None)
    put(library, f"{folder}/rip.log")
    selections = [
        {
            "path": str(song),
            "candidate_id": library.approve(
                song,
                date="1969",
                artist="The Alders",
                album_artist="The Alders",
                album="Coastlines",
            ),
        }
        for song in songs
    ]
    result = bulk(library, selections)
    assert library.folders() == {NEW: 2}
    assert others(library) == {f"{NEW if goes else folder}/rip.log"}
    assert len(result["moving_along"]) == goes


def test_bulk_apply_says_that_too_many_files_stay(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_rest_plan, "MAX_FILES", 1)
    album = album_with_files(library)
    result = bulk(library, approved(library, album))
    (entry,) = result["staying_files"]
    assert "There are more than" in entry["reason"]
    assert f"{OLD}/rip.log" in others(library)


def test_the_undo_of_an_album_move_by_full_auto_brings_the_files_back(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.service.update_settings({"full_auto_album_move_undo": True})
    album = album_with_files(library)
    before = tree(library)
    candidates = {song: library.approve(song, date="1969") for song in album}
    _plan, result = _full_auto(library, candidates, monkeypatch)
    (group,) = result["album_undo_groups"]
    preview = library.service.preview_full_auto_album_undo(group["group_id"])
    library.service.invoke(
        "library.full_auto.album_undo.execute",
        {"group_id": group["group_id"], "confirmation_id": preview["confirmation_id"]},
    )
    assert others(library) == {f"{OLD}/{name}" for name in ALL}
    assert set(tree(library)) == set(before)


def test_a_bulk_apply_that_fails_at_its_last_song_moves_no_other_file(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.metadata_mutation import MetadataMutationExecutor

    album = album_with_files(library)
    selections = approved(library, album)
    write = MetadataMutationExecutor._apply

    def fail_last(executor: MetadataMutationExecutor, **values: Any) -> Any:
        if values["manifest"].source.path == album[-1]:
            raise OSError("the disk said no")
        return write(executor, **values)

    monkeypatch.setattr(MetadataMutationExecutor, "_apply", fail_last)
    with pytest.raises(Exception, match=r"."):
        bulk(library, selections)
    monkeypatch.undo()
    recover_media_transactions(library.service.session_factory)
    assert {f"{OLD}/{name}" for name in ALL} <= others(library)
    assert album[-1].is_file()


def test_an_album_folder_that_is_a_junction_keeps_its_files(
    library: NamedLibrary, tmp_path: Path
) -> None:
    if os.name != "nt":
        pytest.skip("Junctions are a Windows matter.")
    import _winapi

    album = album_with_files(library)
    real = tmp_path / "elsewhere"
    (library.root / OLD).rename(real)
    _winapi.CreateJunction(str(real), str(library.root / OLD))
    preview = library.service.preview_filename_rename(album)
    assert preview["moving_along"] == []
    assert (real / "rip.log").is_file()


def test_a_large_rename_whose_list_is_stored_short_still_comes_back(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The short form of a large Rename holds the list of the other files too."""

    only_the_short_form_fits(monkeypatch)
    album = library.album(OLD, 14, year="1969")
    put(library, f"{OLD}/Scans/front.png")
    before = tree(library)
    renamed = library.rename(album)
    with library.service.session_factory() as session:
        stored = session.execute(text("SELECT payload_document FROM filename_rename_events"))
        assert all("short_form" in row[0] for row in stored)
    assert renamed["moved_along"]["moved"] == 1
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before
