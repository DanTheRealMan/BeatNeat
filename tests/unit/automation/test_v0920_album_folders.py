"""One album, one folder, through Apply, Bulk Apply and Rename (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import select
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library

from beatneat.application import filename_rename
from beatneat.application.companion_files import CompanionMove
from beatneat.application.filename_playlist_recovery import (
    longest_checkpoint,
    recover_interrupted_filename_playlists,
)
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameService,
    _deserialize_plan,
)
from beatneat.application.pending_file_recovery import waiting_changes
from beatneat.application.review_queue_paths import (
    review_item_path_change_kind,
    review_item_proposed_relative_path,
)
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db import filename_evidence, filename_rename_repository
from beatneat.db.filename_rename_repository import CHECKPOINT_LIMIT, FilenameRenameEventStore
from beatneat.db.models import FilenamePlaylistCheckpointModel, FilenameRenameEventModel
from beatneat.db.review_repository import IdentificationReviewRepository


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path) as found:
        yield found


def test_the_first_song_decides_and_every_later_one_follows(library: NamedLibrary) -> None:
    """A rip with a reissue's year: research proves another one, song by song over days."""

    songs = library.album("Incoming/rip", 4, year="1999")
    first = library.approve(songs[0], date="1969-09-26")
    assert library.target(songs[0], first) == "The Alders/Coastlines (1969)/01 - Song 1.mp3"
    library.apply(songs[0], first)
    assert library.folders() == {"Incoming/rip": 3, "The Alders/Coastlines (1969)": 1}

    # Research dates the second song differently, the third keeps the reissue's year.
    library.apply(songs[1], library.approve(songs[1], date="1970"))
    library.apply(songs[2], library.approve(songs[2], date="1969", keep_date=True))
    assert library.folders() == {"Incoming/rip": 1, "The Alders/Coastlines (1969)": 3}


def test_songs_of_a_compilation_with_their_own_years_share_a_folder_without_one(
    library: NamedLibrary,
) -> None:
    songs = library.album(
        "Incoming/mix",
        3,
        years=["1969", "1973", "1981"],
        album="Harbour Hits",
        album_artist="Various Artists",
    )
    for song in reversed(songs):
        candidate = library.approve(song, date=None)
        assert library.target(song, candidate).startswith("Various Artists/Harbour Hits/")
        library.apply(song, candidate)
    assert library.folders() == {"Various Artists/Harbour Hits": 3}


def test_an_organised_album_keeps_its_folder_until_all_its_songs_are_renamed(
    library: NamedLibrary,
) -> None:
    songs = library.album("The Alders/Coastlines", 3, year="1999")
    candidate = library.approve(songs[0], date="1969")
    assert library.target(songs[0], candidate) == "The Alders/Coastlines/01 - Song 1.mp3"
    result = library.apply(songs[0], candidate)
    songs[0] = Path(result["target_path"])
    assert library.folders() == {"The Alders/Coastlines": 3}

    some = library.rename(songs[:2])
    assert [item["message"] for item in some["kept_album_folders"]] == [
        '"Coastlines" keeps its folder: 2 of its 3 songs are selected. Select all of them to '
        "give the folder its new name."
    ]
    assert set(library.folders()) == {"The Alders/Coastlines"}

    present = sorted(library.root.rglob("*.mp3"))
    before = {path: path.read_bytes() for path in present}
    done = library.rename(present)
    assert done["kept_album_folders"] == []
    # The proven year of one song outweighs the reissue year the others still carry.
    assert library.folders() == {"The Alders/Coastlines (1969)": 3}

    library.service.undo_filename_rename(done["operation_id"])
    assert {path: path.read_bytes() for path in present} == before
    assert library.folders() == {"The Alders/Coastlines": 3}


def test_a_year_that_changes_later_moves_nothing(library: NamedLibrary) -> None:
    songs = library.album("The Alders/Coastlines (1987)", 2, year="1987")
    for song in songs:
        candidate = library.approve(song, date="1968")
        preview = library.service.preview_review_apply(song, candidate)
        assert preview["manifest"]["managed_values"]["date"] == "1968"
        assert Path(preview["manifest"]["target_path"]).parent == song.parent
        library.apply(song, candidate)
    assert library.folders() == {"The Alders/Coastlines (1987)": 2}
    # The same, for an album of one song.
    single = library.album("The Alders/Low Tide (1987)", 1, album="Low Tide", year="1987")[0]
    candidate = library.approve(single, date="1968")
    assert library.target(single, candidate).startswith("The Alders/Low Tide (1987)/")
    # A Rename of the whole album gives it the new year.
    library.rename(sorted((library.root / "The Alders/Coastlines (1987)").glob("*.mp3")))
    assert "The Alders/Coastlines (1968)" in library.folders()


def test_disc_folders_stay_disc_folders(library: NamedLibrary) -> None:
    one = library.album("The Alders/Coastlines/CD1", 2, year="1969", disc="1")
    two = [
        library.song(
            f"The Alders/Coastlines/CD2/0{n} old.mp3",
            title=f"Night {n}",
            track=n,
            year="1969",
            disc="2",
        )
        for n in (1, 2)
    ]
    candidate = library.approve(two[0], date="1969")
    assert library.target(two[0], candidate).startswith("The Alders/Coastlines/CD2/")
    library.apply(two[0], candidate)
    assert library.folders() == {"The Alders/Coastlines/CD1": 2, "The Alders/Coastlines/CD2": 2}

    # A new song of the second disc joins that disc.
    late = library.song("Incoming/late.mp3", title="Night 3", track=3, year="1999", disc="2")
    library.apply(late, library.approve(late, date="1969"))
    assert library.folders() == {"The Alders/Coastlines/CD1": 2, "The Alders/Coastlines/CD2": 3}

    assert one[0].is_file()
    library.rename(sorted(library.root.rglob("*.mp3")))
    assert library.folders() == {
        "The Alders/Coastlines (1969)/CD1": 2,
        "The Alders/Coastlines (1969)/CD2": 3,
    }


def test_an_album_split_by_mistake_is_neither_merged_nor_split_by_an_apply(
    library: NamedLibrary,
) -> None:
    plain = library.album("The Alders/Coastlines", 1, year="1969")[0]
    dated = library.song(
        "The Alders/Coastlines (1969)/09 old.mp3", title="Song 9", track=9, year="1969"
    )
    for song in (plain, dated):
        library.apply(song, library.approve(song, date="1969"))
    assert library.folders() == {"The Alders/Coastlines": 1, "The Alders/Coastlines (1969)": 1}
    library.rename(sorted(library.root.rglob("*.mp3")))
    assert library.folders() == {"The Alders/Coastlines (1969)": 2}


def test_two_albums_with_one_name_stay_apart(library: NamedLibrary) -> None:
    library.album("The Alders/The Alders (1969)", 2, album="The Alders", year="1969")
    library.album("The Alders/The Alders (1987)", 3, album="The Alders", year="1987")
    everything = sorted(library.root.rglob("*.mp3"))
    library.rename(everything)
    assert library.folders() == {
        "The Alders/The Alders (1969)": 2,
        "The Alders/The Alders (1987)": 3,
    }
    late = library.song("Incoming/x.mp3", title="Late", track=8, album="The Alders", year="1969")
    candidate = library.approve(late, date="1969")
    assert library.target(late, candidate).startswith("The Alders/The Alders (1969)/")


def test_one_bulk_plan_gives_one_folder_also_when_the_songs_disagree(
    library: NamedLibrary,
) -> None:
    """Tagged as three different albums, approved as one with two years."""

    songs = [
        library.song(f"Incoming/{n}.mp3", title=f"Song {n}", track=n, album=f"rip {n}", year="1999")
        for n in (1, 2, 3)
    ]
    dates = ("1969", "1970", "1969")
    selections = [
        {
            "path": str(song),
            "candidate_id": library.approve(song, date=date, album="Coastlines"),
        }
        for song, date in zip(songs, dates, strict=True)
    ]
    preview = library.service.preview_bulk_review_apply(selections)
    folders = {
        Path(manifest["target_path"]).parent for manifest in preview["confirmation_manifests"]
    }
    assert [library.below(folder) for folder in folders] == ["The Alders/Coastlines (1969)"]
    library.service.execute_bulk_review_apply(
        selections,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )
    assert library.folders() == {"The Alders/Coastlines (1969)": 3}


def test_a_song_that_cannot_move_keeps_the_whole_album_where_it_is(library: NamedLibrary) -> None:
    songs = library.album("The Alders/Coastlines", 3, year="1969")
    taken = library.root / "The Alders/Coastlines (1969)/02 - Song 2.mp3"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"another file")
    preview = library.service.preview_filename_rename(songs)
    assert {Path(change["target"]).parent for change in preview["changes"]} == {songs[0].parent}
    assert "stays together" in preview["kept_album_folders"][0]["message"]
    taken.unlink()
    library.rename(songs)
    assert library.folders() == {"The Alders/Coastlines (1969)": 3}


def test_spellings_windows_calls_the_same_name_are_one_album(library: NamedLibrary) -> None:
    library.album("The Alders/Coastlines (1969)", 2, year="1969")
    late = library.song(
        "Incoming/x.mp3", title="Late", track=8, album="COASTLINES", album_artist="the alders"
    )
    candidate = library.approve(
        late, date="1987", album="COASTLINES", album_artist="the alders", artist="The Alders"
    )
    target = library.target(late, candidate)
    assert target.casefold().startswith("the alders/coastlines (1969)/")


def test_review_says_what_apply_does(library: NamedLibrary) -> None:
    stays = library.album("The Alders/Coastlines", 2, year="1999")[0]
    moves = library.song("Incoming/n.mp3", title="North", track=1, album="Northgate", year="1999")
    settings = library.service._settings()
    roots = (library.root,)
    for song, kind in ((stays, "rename"), (moves, "move")):
        candidate = library.approve(song, date="1969")
        with library.service.session_factory() as session:
            item = IdentificationReviewRepository(session).get_queue_item(song)
        assert item is not None
        assert review_item_path_change_kind(item, settings=settings, available_roots=roots) == kind
        proposed = review_item_proposed_relative_path(
            item,
            settings=settings,
            available_roots=roots,
            session_factory=library.service.session_factory,
        )
        assert proposed is not None
        assert proposed[1].replace("\\", "/") == library.target(song, candidate)


def test_a_locked_file_name_goes_to_the_albums_folder(library: NamedLibrary) -> None:
    library.album("The Alders/Coastlines (1969)", 1, year="1969")
    song = library.song("Incoming/My own name.mp3", title="Late", track=8, year="1999")
    candidate = library.approve(song, date="1987")
    preview = library.service.preview_review_apply(song, candidate, lock_filename=True)
    assert library.below(Path(preview["manifest"]["target_path"])) == (
        "The Alders/Coastlines (1969)/My own name.mp3"
    )


def test_changing_the_pattern_moves_nothing_by_itself(library: NamedLibrary) -> None:
    library.service.update_settings(
        {"naming_template": "{album_artist}/{album}/{disc_track} - {title}.mp3"}
    )
    songs = library.album("Incoming/rip", 2, year="1969")
    for song in songs:
        library.apply(song, library.approve(song, date="1969"))
    library.service.update_settings({"naming_template": YEAR_PATTERN})
    assert library.folders() == {"The Alders/Coastlines": 2}


def test_a_first_letter_folder_waits_for_the_whole_album_too(library: NamedLibrary) -> None:
    library.service.update_settings({"naming_template": "{first_letter}/" + YEAR_PATTERN})
    songs = library.album("The Alders/Coastlines", 2, year="1969")
    candidate = library.approve(songs[0], date="1969")
    assert library.target(songs[0], candidate).startswith("The Alders/Coastlines/")
    new = library.album("Incoming/rip", 1, album="Northgate", year="1969")[0]
    library.apply(new, library.approve(new, date="1969"))
    library.rename(songs)
    assert library.folders() == {
        "A/The Alders/Coastlines (1969)": 2,
        "A/The Alders/Northgate (1969)": 1,
    }


def test_a_genre_folder_needs_one_genre_for_the_album(library: NamedLibrary) -> None:
    library.service.update_settings(
        {"naming_template": "<{genre}/>{album_artist}/{album}/{disc_track} - {title}.mp3"}
    )
    folk = library.album("Incoming/a", 2, genre="Folk")
    mixed = [
        library.song(f"Incoming/b/{n}.mp3", title=f"N {n}", track=n, album="Northgate", genre=genre)
        for n, genre in ((1, "Folk"), (2, "Rock"))
    ]
    library.rename([*folk, *mixed])
    assert library.folders() == {"Folk/The Alders/Coastlines": 2, "The Alders/Northgate": 2}


def test_a_year_in_the_file_name_only_is_one_per_album_too(library: NamedLibrary) -> None:
    library.service.update_settings(
        {"naming_template": "<{year} - >{album} - {disc_track} - {title}.mp3"}
    )
    same = library.album("Loose", 2, year="1969")
    other = [
        library.song(f"Loose/{n}.mp3", title=f"N {n}", track=n, album="Northgate", year=year)
        for n, year in ((1, "1969"), (2, "1970"))
    ]
    library.rename([*same, *other])
    assert sorted(path.name for path in library.root.rglob("*.mp3")) == [
        "1969 - Coastlines - 01 - Song 1.mp3",
        "1969 - Coastlines - 02 - Song 2.mp3",
        "Northgate - 01 - N 1.mp3",
        "Northgate - 02 - N 2.mp3",
    ]


def test_a_long_title_never_gets_its_own_album_folder(library: NamedLibrary) -> None:
    album = " ".join(["Harbour"] * 16)
    titles = ("Low", " ".join(["Tide"] * 34))
    songs = [
        library.song(f"Incoming/{n}.mp3", title=title, track=n, album=album, year="1969")
        for n, title in enumerate(titles, 1)
    ]
    for song in songs:
        library.apply(song, library.approve(song, date="1969"))
    (folder,) = library.folders()
    assert folder.endswith(" (1969)")


def test_a_corrected_album_artist_keeps_the_year_of_the_folder(library: NamedLibrary) -> None:
    """The songs' own years differ; the folder's year was settled before."""

    songs = library.album(
        "The Aldrs/Coastlines (1969)", 3, album_artist="The Aldrs", years=["1969", "1971", "1975"]
    )
    for song in (songs[2], songs[0]):
        candidate = library.approve(song, date=None, album_artist="The Alders")
        library.apply(song, candidate)
    assert library.folders() == {
        "The Alders/Coastlines (1969)": 2,
        "The Aldrs/Coastlines (1969)": 1,
    }


def _pier(library: NamedLibrary, folder: str, *years: str | None) -> list[Path]:
    first = 1 + len(list(library.root.rglob("*.mp3")))
    return [
        library.song(
            f"The Alders/{folder}/{number}.mp3",
            title=f"Song {number}", track=number, album="Pier", year=year,
        )
        for number, year in enumerate(years, first)
    ]  # fmt: skip


def _images(library: NamedLibrary) -> dict[str, bytes]:
    return {library.below(path): path.read_bytes() for path in library.root.rglob("*.jpg")}


@pytest.mark.parametrize("backwards", (False, True))
def test_songs_may_take_the_folder_that_others_leave_in_the_same_rename(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, backwards: bool
) -> None:
    """The cover leaves "Pier" with its songs, although new songs, or their own picture, are there
    by then."""

    songs = [
        *_pier(library, "Pier", "1969", "1969"),
        *_pier(library, "Pier (2003)", "2003"),
        *_pier(library, "Pier (1990)", None, None),
    ]
    songs = songs[::-1] if backwards else songs
    (library.root / "The Alders/Pier/cover.jpg").write_bytes(b"\xff\xd8\xff\xe0 of 1969")
    (library.root / "The Alders/Pier (1990)/back.jpg").write_bytes(b"\xff\xd8\xff\xe0 undated")
    before = (library.folders(), _images(library))
    renamed = library.rename(songs)
    after = {
        "The Alders/Pier": 2, "The Alders/Pier (1969)": 2, "The Alders/Pier (2003)": 1,
    }  # fmt: skip
    assert library.folders() == after
    assert _images(library) == {
        "The Alders/Pier (1969)/cover.jpg": b"\xff\xd8\xff\xe0 of 1969",
        "The Alders/Pier/back.jpg": b"\xff\xd8\xff\xe0 undated",
    }
    library.service.undo_filename_rename(renamed["operation_id"])
    assert (library.folders(), _images(library)) == before

    # Audio that this Rename did not bring still stops the images, and everything goes back.
    move = FilenameRenameService._move_member
    arrived = library.root / "The Alders/Pier/stranger.mp3"

    def stranger(member: Any, **options: Any) -> None:
        move(member, **options)
        if not arrived.exists():
            arrived.write_bytes(b"from another program")

    monkeypatch.setattr(FilenameRenameService, "_move_member", staticmethod(stranger))
    with pytest.raises(FilenameRenameError, match="gained audio"):
        library.rename(songs)
    arrived.unlink()
    assert (library.folders(), _images(library)) == before


@pytest.mark.parametrize("backwards", (False, True))
def test_a_copied_cover_may_come_into_a_folder_that_a_song_leaves(
    library: NamedLibrary, backwards: bool
) -> None:
    """The guest's song takes a copy of the cover along, and another song leaves that folder."""

    library.service.update_settings(
        {
            "naming_template": "{artist}/{album}/{title}.mp3",
            "copy_shared_album_images": True,
        }
    )
    songs = [
        library.song(f"{folder}/{title}.mp3", title=title, album="Pier", artist=artist)
        for folder, title, artist in (
            ("The Alders/Pier", "Tide", "The Alders"),
            ("The Alders/Pier", "Guest", "Bert"),
            ("Bert/Pier", "Low Tide", "The Alders"),
        )
    ]
    (library.root / "The Alders/Pier/cover.jpg").write_bytes(b"of Pier")
    before = (library.folders(), _images(library))
    renamed = library.rename(songs[::-1] if backwards else songs)
    assert library.folders() == {"Bert/Pier": 1, "The Alders/Pier": 2}
    assert _images(library) == {
        "Bert/Pier/cover.jpg": b"of Pier",
        "The Alders/Pier/cover.jpg": b"of Pier",
    }
    library.service.undo_filename_rename(renamed["operation_id"])
    assert (library.folders(), _images(library)) == before


@pytest.mark.parametrize("backwards", (False, True))
def test_a_song_called_cover_may_come_into_a_folder_that_a_picture_leaves(
    library: NamedLibrary, backwards: bool
) -> None:
    """ "Cover.jpg" belongs to that song. It is no picture of the album that leaves."""

    library.service.update_settings({"naming_template": "{album_artist}/{album}/{title}.mp3"})
    songs = [
        library.song("The Alders/Pier/1.mp3", title="Tide", album="Quay"),
        library.song("Incoming/2.mp3", title="Cover", album="Pier"),
    ]
    (library.root / "The Alders/Pier/back.jpg").write_bytes(b"back of Quay")
    (library.root / "Incoming/2.jpg").write_bytes(b"of the song")
    before = (library.folders(), _images(library))
    renamed = library.rename(songs[::-1] if backwards else songs)
    assert library.folders() == {"The Alders/Pier": 1, "The Alders/Quay": 1}
    assert _images(library) == {
        "The Alders/Pier/Cover.jpg": b"of the song",
        "The Alders/Quay/back.jpg": b"back of Quay",
    }
    library.service.undo_filename_rename(renamed["operation_id"])
    assert (library.folders(), _images(library)) == before


@pytest.mark.parametrize("stop_at", ("cover.jpg", "back.jpg", "3.mp3"))
def test_the_next_start_puts_back_a_rename_that_stopped_between_songs_and_images(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, stop_at: str
) -> None:
    songs = [
        *_pier(library, "Pier", "1969", "1969"),
        *_pier(library, "Pier (2003)", "2003"),
        *_pier(library, "Pier (1990)", None, None),
    ]
    (library.root / "The Alders/Pier/cover.jpg").write_bytes(b"\xff\xd8\xff\xe0 of 1969")
    (library.root / "The Alders/Pier (1990)/back.jpg").write_bytes(b"\xff\xd8\xff\xe0 undated")
    before = (library.folders(), _images(library))
    move = FilenameRenameService._move_member

    class Crash(BaseException):
        pass

    def crash(member: Any, **options: Any) -> None:
        if member.source.path.name == stop_at:
            raise Crash
        move(member, **options)

    monkeypatch.setattr(FilenameRenameService, "_move_member", staticmethod(crash))
    with pytest.raises(Crash):
        library.rename(songs)
    monkeypatch.undo()
    recover_media_transactions(library.service.session_factory)
    assert (library.folders(), _images(library)) == before


def test_an_album_whose_cover_finds_another_one_stays_and_the_others_go(
    library: NamedLibrary,
) -> None:
    """The place of a cover is free only after this Rename. The preview says what waits."""

    songs = [
        *_pier(library, "Pier", "1969", "1969"),
        *_pier(library, "Pier (2003)", "2003"),
        *_pier(library, "Pier (1990)", None, None),
        *library.album("Incoming/rip", 2, year="1975"),
    ]
    for folder in ("Pier", "Pier (1990)"):
        (library.root / f"The Alders/{folder}/cover.jpg").write_bytes(folder.encode())
    preview = library.service.preview_filename_rename(songs)
    assert [album["message"] for album in preview["kept_album_folders"]] == [
        '"Pier" keeps its folder: a song of it can\'t move, and the album stays together. '
        'The new folder already has a picture called "cover".'
    ]
    assert preview["skipped"] == []
    before = {folder: count for folder, count in library.folders().items() if "Pier" in folder}
    images = _images(library)
    library.rename(songs)
    assert library.folders() == {**before, "The Alders/Coastlines (1975)": 2}
    assert _images(library) == images


def test_the_preview_says_which_songs_keep_an_album_where_it_is(library: NamedLibrary) -> None:
    """Two songs with one name: the line is the same in whatever order they are selected."""

    songs = [
        library.song(
            f"The Alders/Pier/{number}.mp3", title="Tide", track=1, album="Pier", year="1969"
        )
        for number in (1, 2, 3)
    ]
    for selected in (songs, songs[::-1], [songs[1], songs[2], songs[0]]):
        preview = library.service.preview_filename_rename(selected)
        assert preview["changes"] == []
        assert [album["message"] for album in preview["kept_album_folders"]] == [
            '"Pier" keeps its folder: a song of it can\'t move, and the album stays together. '
            'Two of its songs, such as "1.mp3", would get the same file name.'
        ]


def test_two_folders_with_a_cover_of_another_format_do_not_stop_the_others(
    library: NamedLibrary,
) -> None:
    """ "cover.jpg" and "cover.png" are one cover for Plex: only one of them fits the folder."""

    songs = [
        *_pier(library, "Pier one", "1969"),
        *_pier(library, "Pier two", "1969"),
        *library.album("Incoming/rip", 2, year="1975"),
    ]
    (library.root / "The Alders/Pier one/cover.jpg").write_bytes(b"one")
    (library.root / "The Alders/Pier two/cover.png").write_bytes(b"two")
    preview = library.service.preview_filename_rename(songs)
    assert {Path(skip["source"]).parent.name: skip["reason"] for skip in preview["skipped"]} == {
        "Pier one": "Multiple companion files would use the same name.",
        "Pier two": "Multiple companion files would use the same name.",
    }
    library.rename(songs)
    assert library.folders() == {
        "The Alders/Coastlines (1975)": 2, "The Alders/Pier one": 1, "The Alders/Pier two": 1,
    }  # fmt: skip


@pytest.mark.parametrize(
    "template", ("{album_artist}/{title}.mp3", "{album_artist}/<{genre}/>{title}.mp3")
)
def test_covers_that_stay_anyway_do_not_hold_back_another_one(
    library: NamedLibrary, template: str
) -> None:
    """Three folders become one. The two "cover.jpg" stop each other, "cover.png" can move."""

    library.service.update_settings({"naming_template": template})
    songs = []
    for number, suffix in ((1, "png"), (2, "jpg"), (3, "jpg")):
        songs.append(
            library.song(
                f"Incoming/{number}/{number}.mp3", title=f"Song {number}", album=f"Album {number}"
            )
        )
        (library.root / f"Incoming/{number}/cover.{suffix}").write_bytes(b"%d" % number)
    preview = library.service.preview_filename_rename(songs)
    assert [Path(skip["source"]).name for skip in preview["skipped"]] == ["2.mp3", "3.mp3"]
    library.rename(songs)
    assert library.folders() == {"Incoming/2": 1, "Incoming/3": 1, "The Alders": 1}
    assert (library.root / "The Alders/cover.png").read_bytes() == b"1"


def test_one_picture_name_in_other_letters_is_one_role_on_every_system(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """On Linux the preview let "Cover.jpg" and "cover.png" through, and the write stopped all."""

    def role(name: str) -> str:
        return filename_rename._companion_role(
            cast(CompanionMove, SimpleNamespace(target_path=tmp_path / name))
        )

    monkeypatch.setattr(os.path, "normcase", lambda path: path)
    assert role("Cover.jpg") == role("cover.png") == role("COVER.JPEG")
    assert role("Cover.jpg") != role("Back.jpg")
    # A lyrics file is no picture: its name counts as the system sees it.
    assert role("Tide.lrc") != role("tide.lrc")


def test_a_song_called_cover_stops_only_its_own_album(library: NamedLibrary) -> None:
    """Its own picture would become "Cover.jpg", beside the album's "cover.png"."""

    songs = [
        *(
            library.song(f"Incoming/p/{n}.mp3", title=title, track=n, album="Pier", year="1969")
            for n, title in enumerate(("Cover", "Tide"), 1)
        ),
        library.song("Incoming/q/3.mp3", title="Low Tide", track=1, album="Quay", year="1969"),
    ]
    library.service.update_settings(
        {"naming_template": "{album_artist}/{album}< ({year})>/{title}.mp3"}
    )
    (library.root / "Incoming/p/1.jpg").write_bytes(b"the song's")
    (library.root / "Incoming/p/cover.png").write_bytes(b"the album's")
    # Two pictures of one song do not stop each other, as before.
    for suffix in ("jpg", "png"):
        (library.root / f"Incoming/q/3.{suffix}").write_bytes(suffix.encode())
    library.rename(songs)
    assert library.folders() == {"Incoming/p": 2, "The Alders/Quay (1969)": 1}
    assert _images(library) == {
        "Incoming/p/1.jpg": b"the song's",
        "The Alders/Quay (1969)/Low Tide.jpg": b"jpg",
    }
    assert (library.root / "The Alders/Quay (1969)/Low Tide.png").read_bytes() == b"png"


def test_a_file_that_is_not_scanned_yet_keeps_the_album_together(library: NamedLibrary) -> None:
    songs = library.album("The Alders/Coastlines", 2, year="1969")
    new = library.song("The Alders/Coastlines/03 new.mp3", title="New", track=3, scan=False)
    preview = library.rename(songs)
    assert [item["message"] for item in preview["kept_album_folders"]] == [
        '"Coastlines" keeps its folder: 1 file in it isn\'t in the Library yet. Scan it, then '
        "rename the whole album."
    ]
    assert library.folders() == {"The Alders/Coastlines": 3}

    library.service.scan(selected_files=[new])
    everything = sorted(library.root.rglob("*.mp3"))
    assert library.rename(everything)["kept_album_folders"] == []
    assert library.folders() == {"The Alders/Coastlines (1969)": 3}


def test_an_unscanned_disc_and_a_song_of_another_album_keep_the_folder_too(
    library: NamedLibrary,
) -> None:
    discs = library.album("The Alders/Coastlines/CD1", 2, year="1969")
    for number in (1, 2):
        library.song(f"The Alders/Coastlines/CD2/{number}.mp3", title=f"Two {number}", scan=False)
    assert "2 files in it aren't in the Library yet" in _kept(library.rename(discs))

    songs = library.album("The Alders/Harbour", 2, album="Harbour", year="1987")
    stray = library.song("The Alders/Harbour/x.mp3", title="Stray", album="Other", year="1970")
    assert "1 song of another album is in it too. Select it as well." in _kept(
        library.rename(songs)
    )
    library.rename([*library.root.glob("The Alders/Harbour/0*.mp3"), stray])
    assert library.folders() == {
        "The Alders/Coastlines/CD1": 2,
        "The Alders/Coastlines/CD2": 2,
        "The Alders/Harbour (1987)": 2,
        "The Alders/Other (1970)": 1,
    }


def _kept(preview: dict[str, object]) -> str:
    (album,) = preview["kept_album_folders"]  # type: ignore[misc]
    return str(album["message"])


def test_an_intake_folder_is_left_as_before(library: NamedLibrary) -> None:
    """Songs leave an intake folder for their album, whatever else is in it."""

    songs = library.album("Incoming", 2, year="1969")
    library.song("Incoming/not yet.mp3", title="New", scan=False)
    assert library.rename(songs)["kept_album_folders"] == []
    assert library.folders() == {"The Alders/Coastlines (1969)": 2, "Incoming": 1}


def test_the_preview_names_the_files_that_stay(library: NamedLibrary) -> None:
    """With the setting off, only covers and lyrics move."""

    library.service.update_settings({"move_folder_rest": False})
    songs = library.album("The Alders/Coastlines", 2, year="1969")
    folder = songs[0].parent
    for name in ("cover.jpg", "01 old.lrc", "album.cue", "rip.log", "Thumbs.db"):
        (folder / name).write_bytes(b"synthetic")
    (folder / "Scans").mkdir()
    (folder / "Scans/back.png").write_bytes(b"synthetic")
    (folder / "notes.txt").write_bytes(b"synthetic")
    preview = library.rename(songs)
    assert [item["message"] for item in preview["staying_files"]] == [
        '4 other files stay in the old folder "Coastlines": album.cue, notes.txt, rip.log '
        "and 1 more."
    ]
    moved = library.root / "The Alders/Coastlines (1969)"
    assert (moved / "cover.jpg").exists()
    assert sorted(path.name for path in folder.iterdir()) == [
        "Scans",
        "Thumbs.db",
        "album.cue",
        "notes.txt",
        "rip.log",
    ]
    # A rename inside the folder leaves nothing behind.
    assert library.rename(sorted(library.root.rglob("*.mp3"))).get("staying_files") == []


def only_the_short_form_fits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever the length of the folder the tests run in."""

    size = filename_evidence._size

    def measured(payload: dict[str, object]) -> int:
        short = filename_evidence._short_plan(payload["plan_document"]) is not None
        return size(payload) if short else filename_evidence.EVIDENCE_LIMIT + 1

    monkeypatch.setattr(filename_evidence, "_size", measured)


def _damage(library: NamedLibrary, operation: object) -> None:
    """One stored short form loses a name, as after a disk fault."""

    path = library.service.session_factory.kw["bind"].url.database
    with closing(sqlite3.connect(path)) as database, database:
        triggers = database.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger' "
            "AND tbl_name='filename_rename_events'"
        ).fetchall()
        for name, _sql in triggers:
            database.execute(f"DROP TRIGGER {name}")
        database.execute("PRAGMA ignore_check_constraints=ON")
        changed = database.execute(
            "UPDATE filename_rename_events "
            "SET payload_document=replace(payload_document, 'folders', 'folderz') "
            "WHERE operation_id=?",
            (operation,),
        ).rowcount
        for _name, sql in triggers:
            database.execute(sql)
    assert changed


def test_a_damaged_short_entry_stops_neither_the_list_nor_the_other_renames(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_the_short_form_fits(monkeypatch)
    damaged = library.rename(library.album("The Alders/Coastlines", 3, year="1969"))
    other = library.rename(library.album("The Alders/Piers", 2, year="1971", album="Piers"))
    _damage(library, damaged["operation_id"])

    service, factory = library.service, library.service.session_factory
    listed = service.history(limit=100)["filename_transactions"]
    said = {
        row["operation_id"]: row["payload"].get("unreadable")
        for row in listed
        if row["event_type"] == "COMMITTED"
    }
    assert said == {
        damaged["operation_id"]: "BeatNeat can't read its record of this Rename. "
        "So it can't undo the Rename or finish it.",
        other["operation_id"]: None,
    }
    # What a start reads.
    assert recover_interrupted_filename_playlists(factory) is not None
    assert waiting_changes(factory) == []
    store = FilenameRenameEventStore(factory)
    later = {operation for _at, operation, _members in store.finished_after(0, limit=100)}
    assert later == {other["operation_id"]}

    with pytest.raises(FilenameRenameError, match="can't read its record of this Rename"):
        service.undo_filename_rename(str(damaged["operation_id"]))
    assert library.folders() == {"The Alders/Coastlines (1969)": 3, "The Alders/Piers (1971)": 2}
    service.undo_filename_rename(str(other["operation_id"]))
    assert library.folders() == {"The Alders/Coastlines (1969)": 3, "The Alders/Piers": 2}
    # And the next Rename works.
    library.rename(library.album("The Alders/Low Tide", 2, year="1975", album="Low Tide"))
    assert library.folders()["The Alders/Low Tide (1975)"] == 2


def test_a_large_rename_and_its_undo_use_the_short_form(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What 256 songs with long paths need, here with six songs, lyrics and a playlist: 0.9.1
    refused such a Rename after the confirmation. The database checks the playlist's evidence
    in the short form too."""

    songs = library.album("The Alders/Coastlines", 6, year="1969")
    (songs[0].parent / "01 old.lrc").write_text("[00:01.00] Synthetic words", encoding="utf-8")
    playlist = library.root / "pier.m3u8"
    lines = "\n".join(f"The Alders/Coastlines/{song.name}" for song in songs)
    playlist.write_text(f"#EXTM3U\n{lines}\n", encoding="utf-8")
    only_the_short_form_fits(monkeypatch)

    operation = library.rename(songs)["operation_id"]
    assert library.folders() == {"The Alders/Coastlines (1969)": 6}
    assert "Coastlines (1969)/06 - Song 6.mp3" in playlist.read_text(encoding="utf-8")
    with library.service.session_factory() as session:
        documents = session.scalars(select(FilenameRenameEventModel.payload_document)).all()
    assert len(documents) == 8
    assert all('\\"short_form\\":1' in document for document in documents)

    library.service.undo_filename_rename(operation)
    assert sorted(library.root.rglob("*.mp3")) == songs
    assert (songs[0].parent / "01 old.lrc").exists()
    assert playlist.read_text(encoding="utf-8") == f"#EXTM3U\n{lines}\n"


def test_a_rename_of_256_songs_that_a_playlist_names_works_and_comes_back(
    library: NamedLibrary,
) -> None:
    """The usual form of the plan is longer here than one event of the journal. Each song has its
    lyrics beside it."""

    folders = [f"The Alders/An Album With A Rather Usual Name {number}" for number in range(1, 17)]
    songs = [
        song
        for folder in folders
        for song in library.album(folder, 16, year="1969", album=folder.partition("/")[2])
    ]
    for song in songs:
        song.with_suffix(".lrc").write_text("[00:01.00] Synthetic words", encoding="utf-8")
    playlist = library.root / "pier.m3u8"
    lines = "\n".join(library.below(song) for song in songs[::40])
    playlist.write_text(f"#EXTM3U\n{lines}\n", encoding="utf-8")
    before = {path: path.read_bytes() for path in library.root.rglob("*") if path.is_file()}

    preview = library.service.preview_filename_rename(songs)
    renamed = library.service.execute_filename_rename(
        songs, confirmation_id=preview["confirmation_id"]
    )
    assert library.folders() == {f"{folder} (1969)": 16 for folder in folders}
    entries = playlist.read_text(encoding="utf-8").splitlines()[1:]
    assert len(entries) == 7 and all((library.root / entry).is_file() for entry in entries)

    library.service.undo_filename_rename(str(renamed["operation_id"]))
    after = {path: path.read_bytes() for path in library.root.rglob("*") if path.is_file()}
    assert after == before

    store = FilenameRenameEventStore(library.service.session_factory)
    event = store.load_transaction(str(renamed["operation_id"]))[0]
    document = str(event.payload["plan_document"])
    assert len(document) > filename_evidence.EVIDENCE_LIMIT
    with library.service.session_factory() as session:
        written = session.scalars(select(FilenamePlaylistCheckpointModel.evidence_document)).all()
    assert len(written) == 4
    # The preview counts at least what is written then, so it never lets one through.
    most = longest_checkpoint(_deserialize_plan(document))
    assert max(map(len, written)) <= most <= CHECKPOINT_LIMIT


def test_a_playlist_record_that_would_be_too_long_is_refused_in_the_preview(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = library.album("The Alders/Coastlines", 3, year="1969")
    monkeypatch.setattr(filename_rename_repository, "CHECKPOINT_LIMIT", 500)
    library.service.preview_filename_rename(songs)  # no playlist names them
    (library.root / "pier.m3u8").write_text(
        f"The Alders/Coastlines/{songs[0].name}\n", encoding="utf-8"
    )
    with pytest.raises(FilenameRenameError, match="Select fewer songs"):
        library.service.preview_filename_rename(songs)
    assert library.folders() == {"The Alders/Coastlines": 3}


def test_a_rename_the_journal_cannot_record_is_refused_in_its_preview(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = library.album("The Alders/Coastlines", 3, year="1969")
    monkeypatch.setattr(filename_evidence, "EVIDENCE_LIMIT", 500)
    with pytest.raises(FilenameRenameError, match="Select fewer songs"):
        library.service.preview_filename_rename(songs)
    assert library.folders() == {"The Alders/Coastlines": 3}
