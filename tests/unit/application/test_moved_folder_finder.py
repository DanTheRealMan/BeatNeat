"""0.9.13: which library folders are missing, and where their songs may be. Made-up songs."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.moved_folder_world import SONGS, World, moved_folder_world

from beatneat.application import moved_folder_finder
from beatneat.application.moved_folder_finder import (
    LOOKED_FOR,
    MissingFolder,
    PossiblePlace,
    missing_folders,
)
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with moved_folder_world(tmp_path) as made:
        for number, name in enumerate(SONGS):
            made.write(name, hertz=440 + 100 * number)
        made.scan()
        _save(made, made.old)
        yield made


def _save(world: World, folder: Path, *, recursive: bool = True) -> None:
    with world.service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(folder, recursive=recursive), available=True)


def _missing(world: World, *drives: Path, **more: Any) -> list[MissingFolder]:
    service = world.service
    return missing_folders(
        service.session_factory, service._settings(), drives=lambda: drives, **more
    )


def test_nothing_is_missing(world: World) -> None:
    assert _missing(world) == []


def test_a_folder_that_got_another_name(world: World) -> None:
    there = world.old.with_name("My music")
    world.old.rename(there)
    assert _missing(world) == [
        MissingFolder(str(world.old), "gone", (PossiblePlace(str(there), 3, 3),))
    ]


def test_a_folder_on_another_drive(world: World, tmp_path: Path) -> None:
    """The other drive: the same place below it, or the folder itself at its top."""

    drive = tmp_path / "Second drive"
    there = drive / world.old.name
    drive.mkdir()
    shutil.move(world.old, there)
    (found,) = _missing(world, drive)
    assert found.places == (PossiblePlace(str(there), 3, 3),)
    # An emptied folder counts the same. On Linux it can also be where a drive was mounted.
    world.old.mkdir()
    (found,) = _missing(world, drive)
    empty = "empty" if os.name == "nt" else "unsure"
    assert (found.state, found.places[0].folder) == (empty, str(there))
    world.old.rmdir()
    world.empty_old_folder()
    (found,) = _missing(world, drive)
    assert (found.state, found.places[0].folder) == ("empty", str(there))


def test_another_saved_folder_has_the_songs(world: World) -> None:
    world.move()
    _save(world, world.new)
    (found,) = _missing(world)
    assert found.folder == str(world.old)
    assert [place.folder for place in found.places] == [str(world.new)]


def test_a_drive_that_is_off_may_only_be_disconnected(world: World) -> None:
    world.move()
    _save(world, world.new)

    def answers(place: Path) -> bool:
        return False

    found = _missing(world, answers=answers)
    assert {row.state for row in found} == {"out_of_reach"}
    assert all(row.document()["may_be_disconnected"] for row in found)
    # The songs are named where they are seen, and it stays the person's decision.
    by_folder = {row.folder: row for row in found}
    assert [place.folder for place in by_folder[str(world.old)].places] == [str(world.new)]


def test_a_few_songs_that_look_alike_are_no_place(world: World) -> None:
    there = world.old.with_name("Other")
    world.old.rename(there)
    for name in SONGS[1:]:
        (there / name).unlink()
    (found,) = _missing(world)
    assert found.places == (), "one song of three"


def test_other_sizes_are_other_songs(world: World) -> None:
    there = world.old.with_name("Other")
    world.old.rename(there)
    for name in SONGS:
        with (there / name).open("ab") as song:
            song.write(b"x")
    (found,) = _missing(world)
    assert found.places == ()


def test_only_a_few_songs_are_looked_at(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The question stays short however large the library is."""

    with world.service.session_factory.begin() as session:
        connection = session.connection()
        connection.exec_driver_sql(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<5000) "
            "INSERT INTO inventory_records (path,normalized_path,filename,size_bytes,"
            "modified_time_ns,status,discovered_at,artwork_count) "
            "SELECT ?||i||'.mp3', ?||i||'.mp3', i||'.mp3', 10, 1, 'supported', "
            "'2026-05-04 12:00:00', 0 FROM n",
            (
                str(world.old) + os.sep + "More" + os.sep,
                os.path.normcase(str(world.old)) + os.sep + os.path.normcase("More") + os.sep,
            ),
        )
    world.old.rename(tmp_path / "Away")
    looked: list[str] = []
    real = os.stat

    def stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        looked.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(moved_folder_finder.os, "stat", stat)
    (found,) = _missing(world)
    assert found.state == "gone"
    names = {Path(path).name for path in looked if path.endswith((".mp3", ".flac"))}
    assert len(names) <= LOOKED_FOR + 1


def test_a_saved_folder_without_its_subfolders_or_songs_is_not_asked(
    world: World, tmp_path: Path
) -> None:
    empty, flat = tmp_path / "Empty", tmp_path / "Flat"
    empty.mkdir()
    _save(world, empty)
    _save(world, flat, recursive=False)
    empty.rmdir()
    assert _missing(world) == []
