"""Only a folder that is clearly one album's own gives its other files along (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.automation.test_v0920_album_folders_everywhere import _full_auto
from tests.unit.automation.test_v0920_folder_rest import Crash, others, put, tree
from tests.unit.automation.test_v0920_folder_rest_everywhere import bulk

from beatneat.application import folder_rest_plan
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.application.folder_rest import FolderRestService
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.folder_rest_repository import FolderRestStore

PATTERN = "<{genre}/>{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3"
DOUBT = "This folder doesn't look like one album's own folder."
MINE = ("Photos/beach.jpg", "beach.jpg", "guest list.xlsx", "Letters/mum.docx", "diary.txt")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path, naming_template=PATTERN) as ready:
        yield ready


def songs_of(
    library: NamedLibrary, folder: str, title: str, artist: str = "Alma", count: int = 2
) -> list[Path]:
    discs = [name for name in ("CD1", "CD2") if folder.endswith("CD1 + CD2")]
    folder = folder.removesuffix("/CD1 + CD2")
    return [
        library.song(
            "/".join((folder, *([disc] if disc else []), f"{number}.mp3")),
            title=f"Song {number} {disc}",
            track=number,
            artist=f"Singer {number}" if artist == "Various Artists" else artist,
            album_artist=artist,
            album=title,
            year="1969",
            genre="Folk",
            disc=disc[2:] or None,
        )
        for disc in discs or [""]
        for number in range(1, count + 1)
    ]


DOUBTFUL = {
    "a birthday with the title in its name": ("Anna's birthday 2019", "Anna", 1),
    "a live folder": ("Live recordings of my band", "Live", 1),
    "a numbered backup": ("Backup 1", "1", 1),
    "a wedding": ("Wedding 2018", "Pier", 2),
    "documents": ("Documents", "Pier", 2),
    "a phone backup": ("Phone backup", "Pier", 2),
    "the artist's folder with the album of that name": ("Alma", "Alma", 2),
    "the artist's folder, in one format": ("Alma [FLAC]", "Alma", 2),
    "the artist's folder, in other words": ("Alma (complete)", "Alma", 2),
    "the artist's folder with another album": ("Alma", "Pier", 2),
    "the artist's works": ("Alma Discography", "Pier", 2),
    "a genre": ("Rock", "Pier", 2),
    "a year": ("1999", "Pier", 2),
    "another number": ("Alma/Harbour 2", "Harbour", 2),
    "two albums": ("Alma/Pier + Quay", "Pier", 2),
    "another title": ("Alma/Quay", "Pier", 2),
    "only the title": ("Pier", "Pier", 2),
    "a season": ("Summer", "Summer", 2),
    "a season below a person": ("Alma/Summer", "Summer", 2),
    "a wedding below a person": ("Alma/Wedding", "Wedding", 2),
    "a holiday in a place an act is named after": ("Alma (2019)", "Alma", 2),
    "a holiday with its month": ("2019-07 - Alma", "Alma", 2),
    "the artist's years": ("Alma (1969-2003)", "Alma", 2),
    "another year": ("Alma/Pier (2019)", "Pier", 2),
    "a usual title alone": ("Greatest Hits", "Greatest Hits", 2),
}


@pytest.mark.parametrize("case", DOUBTFUL)
def test_a_doubtful_folder_keeps_every_other_file(library: NamedLibrary, case: str) -> None:
    folder, title, count = DOUBTFUL[case]
    songs = songs_of(library, folder, title, count=count)
    for name in MINE:
        put(library, f"{folder}/{name}")
    before = others(library)
    preview = library.service.preview_filename_rename(songs)
    assert preview["moving_along"] == []
    (staying,) = preview["staying_files"]
    assert sorted(staying["names"]) == sorted(MINE)
    assert staying["reason"] == DOUBT and staying["can_go"]
    assert DOUBT in staying["message"]
    library.rename(songs)
    assert others(library) == before


OWN = {
    "artist, title, year and format": ("Rips/Alma - Pier (1969) [FLAC]", "Pier", "Alma"),
    "the year first": ("Rips/Alma/1969 - Pier", "Pier", "Alma"),
    "an edition": ("Rips/Alma/Pier (Deluxe Edition)", "Pier", "Alma"),
    "two discs": ("Rips/Alma/Pier/CD1 + CD2", "Pier", "Alma"),
    "a compilation": (
        "Rips/Various Artists/Harbour Hits (1969)",
        "Harbour Hits",
        "Various Artists",
    ),
    "an album named as its artist": ("Rips/Alma/Alma (1969)", "Alma", "Alma"),
    "a usual title below its artist": ("Rips/Alma/Greatest Hits", "Greatest Hits", "Alma"),
}


@pytest.mark.parametrize("how", ("rename", "bulk apply", "full auto"))
@pytest.mark.parametrize("case", OWN)
def test_an_albums_own_folder_gives_its_files_along(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, case: str, how: str
) -> None:
    folder, title, artist = OWN[case]
    songs = songs_of(library, folder, title, artist)
    folder = folder.removesuffix("/CD1 + CD2")
    names = ("rip.log", "Scans/front.png")
    for name in names:
        put(library, f"{folder}/{name}")
    before = tree(library)
    if how == "rename":
        result = library.rename(songs)
        operation = result["operation_id"]
    elif how == "bulk apply":
        chosen = [
            {"path": str(s), "candidate_id": library.approve(s, date="1969", genre="Folk")}
            for s in songs
        ]
        result = bulk(library, chosen)
    else:
        _plan, result = _full_auto(
            library,
            {song: library.approve(song, date="1969", genre="Folk") for song in songs},
            monkeypatch,
        )
    target = f"Folk/{artist}/{title} (1969)"
    assert others(library) == {f"{target}/{name}" for name in names}, result
    assert not (library.root / folder).exists()
    if how == "rename":
        library.service.undo_filename_rename(operation)
        assert tree(library) == before


def test_apply_and_full_auto_never_take_private_files_along(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = {f"{folder}/{name}" for folder in ("Documents", "Wedding 2018") for name in MINE}
    for name in kept:
        put(library, name)
    songs = songs_of(library, "Documents", "Pier")
    result = bulk(
        library,
        [
            {"path": str(s), "candidate_id": library.approve(s, date="1969", genre="Folk")}
            for s in songs
        ],
    )
    assert result["moving_along"] == [] and len(result["staying_files"][0]["names"]) == len(MINE)
    songs = songs_of(library, "Wedding 2018", "Quay")
    _full_auto(
        library, {s: library.approve(s, date="1969", genre="Folk") for s in songs}, monkeypatch
    )
    assert library.folders() == {"Folk/Alma/Pier (1969)": 2, "Folk/Alma/Quay (1969)": 2}
    assert others(library) == kept


def test_full_auto_names_the_files_that_stay_and_they_may_change(library: NamedLibrary) -> None:
    library.service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
        }
    )
    songs = songs_of(library, "Documents", "Pier")
    put(library, "Documents/diary.txt")
    first = library.service.preview_full_auto(songs)
    assert [entry["names"] for entry in first["staying_files"]] == [["diary.txt"]]
    put(library, "Documents/more.txt")
    second = library.service.preview_full_auto(songs)
    assert len(second["staying_files"][0]["names"]) == 2
    assert second["confirmation_id"] == first["confirmation_id"]


@pytest.mark.parametrize("what", ("no album tag", "a song no one can read", "a closed folder"))
def test_a_folder_beatneat_cannot_be_sure_of_keeps_its_files(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    folder = "Alma/Unknown Album" if what == "no album tag" else "Alma/Pier"
    songs = songs_of(library, folder, "" if what == "no album tag" else "Pier")
    put(library, f"{folder}/Scans/front.png")
    put(library, f"{folder}/rip.log")
    if what == "a song no one can read":
        put(library, f"{folder}/Scans/bonus.wma")
    if what == "a closed folder":
        scan = os.scandir

        def closed(place: Any) -> Any:
            # Linux lists an open folder by its number when pytest clears up.
            if not isinstance(place, int) and Path(place).name == "Scans":
                raise PermissionError(13, "closed", str(place))
            return scan(place)

        monkeypatch.setattr(os, "scandir", closed)
    before = others(library)
    preview = library.rename(songs)
    assert preview["changes"] and preview["moving_along"] == []
    assert others(library) == before


def test_the_songs_of_two_albums_are_a_doubt_also_with_one_new_folder(
    library: NamedLibrary,
) -> None:
    library.service.update_settings({"naming_template": "{album_artist}/{title}.mp3"})
    songs = songs_of(library, "Rips/Alma - Pier", "Pier")
    songs.append(
        library.song(
            "Rips/Alma - Pier/3.mp3", title="3", album="Quay", artist="Alma", album_artist="Alma"
        )
    )
    put(library, "Rips/Alma - Pier/rip.log")
    library.rename(songs)
    assert library.folders() == {"Alma": 3}
    assert others(library) == {"Rips/Alma - Pier/rip.log"}


# -- the album the songs belong to once the write is done ----------------------------------------


@pytest.mark.parametrize("how", ("apply", "bulk apply", "full auto", "rename"))
def test_an_albums_files_never_follow_its_last_song_to_another_album(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    folder = "Rips/Alma - Pier"
    songs = songs_of(library, folder, "Pier", count=4)
    for name in ("rip.log", "Scans/1.png"):
        put(library, f"{folder}/{name}")
    before = others(library)
    *first, last = songs
    approve = {song: library.approve(song, date="1969", genre="Folk") for song in first}
    other = library.approve(last, date="2003", genre="Folk", album="Harbour Hits")
    if how == "rename":
        library.rename(first)
    elif how == "bulk apply":
        bulk(library, [{"path": str(s), "candidate_id": c} for s, c in approve.items()])
    else:
        for song, candidate in approve.items():
            library.apply(song, candidate)
    assert others(library) == before
    if how == "full auto":
        _full_auto(library, {last: other}, monkeypatch)
    else:
        preview = library.service.preview_review_apply(last, other)
        assert preview["moving_along"] == []
        assert preview["staying_files"][0]["reason"] == DOUBT
        library.apply(last, other)
    assert library.folders() == {
        "Folk/Alma/Pier (1969)": 3,
        "Folk/Alma/Harbour Hits (2003)": 1,
    }
    assert others(library) == before


def test_the_files_follow_the_last_song_to_where_the_others_went(library: NamedLibrary) -> None:
    folder = "Rips/Alma - Pier"
    songs = songs_of(library, folder, "Pier", count=3)
    put(library, f"{folder}/rip.log")
    for song in songs:
        library.apply(song, library.approve(song, date="1969", genre="Folk"))
    assert others(library) == {"Folk/Alma/Pier (1969)/rip.log"}


def test_the_files_stay_when_most_songs_went_to_another_folder_of_the_album(
    library: NamedLibrary,
) -> None:
    """The last song has the right title, and goes to a place of its own."""

    folder = "Rips/Alma - Pier"
    songs = songs_of(library, folder, "Pier", count=3)
    put(library, f"{folder}/rip.log")
    for song in songs[:2]:
        library.apply(song, library.approve(song, date="1969", genre="Folk"))
    library.service.update_settings({"naming_template": "{album_artist}/{album}/{title}.mp3"})
    library.apply(songs[2], library.approve(songs[2], date="1969", genre="Folk"))
    assert library.folders() == {"Alma/Pier": 1, "Folk/Alma/Pier (1969)": 2}
    assert others(library) == {f"{folder}/rip.log"}


def test_one_stray_song_does_not_hold_an_albums_files(library: NamedLibrary) -> None:
    songs = songs_of(library, "Alma/Pier", "Pier", count=3)
    put(library, "Alma/Pier/rip.log")
    stray = library.approve(songs[0], date="2003", genre="Folk", album="Quay")
    library.apply(songs[0], stray)
    library.rename(songs[1:])
    assert others(library) == {"Folk/Alma/Pier (1969)/rip.log"}


def test_a_new_title_counts_only_for_a_folder_that_has_it(library: NamedLibrary) -> None:
    """The folder has the old title, with its mistake. That is a doubt."""

    songs = songs_of(library, "Rips/Alma - Peir", "Peir")
    put(library, "Rips/Alma - Peir/rip.log")
    chosen = [
        {
            "path": str(song),
            "candidate_id": library.approve(song, date="1969", genre="Folk", album="Pier"),
        }
        for song in songs
    ]
    result = bulk(library, chosen)
    assert library.folders() == {"Folk/Alma/Pier (1969)": 2}
    assert result["moving_along"] == []
    assert others(library) == {"Rips/Alma - Peir/rip.log"}


def test_a_private_folder_that_beatneat_filled_keeps_its_files(library: NamedLibrary) -> None:
    for name in MINE:
        put(library, f"Pier/{name}")
    library.service.update_settings({"naming_template": "{album}/{title}.mp3"})
    renamed = library.rename(songs_of(library, "Incoming", "Pier"))
    assert library.folders() == {"Pier": 2}
    library.service.update_settings({"naming_template": PATTERN})
    songs = [Path(change["target"]) for change in renamed["changes"]]
    assert library.rename(songs)["staying_files"][0]["can_go"]
    assert library.folders() == {"Folk/Alma/Pier (1969)": 2}
    assert others(library) == {f"Pier/{name}" for name in MINE}


# -- which files ------------------------------------------------------------------------------


def test_only_files_that_come_with_an_album_go_and_the_preview_names_them_all(
    library: NamedLibrary,
) -> None:
    songs = songs_of(library, "Alma/Pier", "Pier")
    go = [f"Scans/{number:02d}.png" for number in range(30)] + ["booklet.pdf", "rip.log"]
    stay = [*MINE[:1], *MINE[2:4], "clip.avi", "Scans/mum.docx", "desktop.ini"]
    for name in (*go, *stay):
        put(library, f"Alma/Pier/{name}")
    before = tree(library)
    preview = library.service.preview_filename_rename(songs)
    assert sorted(preview["moving_along"][0]["names"]) == sorted(go)
    assert [(sorted(entry["names"]), entry["reason"]) for entry in preview["staying_files"]] == [
        (sorted(stay[:-1]), "Only files that come with an album move along.")
    ]
    renamed = library.rename(songs)
    # The old folder stays, and so does what the system put there.
    assert others(library) == {f"Folk/Alma/Pier (1969)/{name}" for name in go} | {
        f"Alma/Pier/{name}" for name in stay
    }
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def test_a_sheet_or_list_stays_beside_a_file_it_names(library: NamedLibrary) -> None:
    songs = songs_of(library, "Alma/Pier", "Pier")
    texts = {
        "image.bin": "disc",
        "image.cue": "a sheet with another name for the image",
        "tracks.cue": 'FILE "IMAGE.BIN" BINARY',
        "sums.md5": "0123 *tracks.cue",  # names a sheet that stays
        "list.m3u8": "extra%20clip.avi",
        "extra clip.avi": "clip",
        "wide.m3u": "\ufeffextra clip.avi".encode("utf-16"),
        "songs.cue": 'FILE "1.mp3" MP3',
        "other.sfv": "front.png 1234",
        "front.png": "front",
        "rip.log": "IMAGE.BIN",  # only says what was done
    }
    for name, text in texts.items():
        put(library, f"Alma/Pier/{name}", text)
    library.rename(songs)
    stayed = {
        "image.bin", "image.cue", "tracks.cue", "sums.md5", "list.m3u8", "extra clip.avi",
        "wide.m3u",
    }  # fmt: skip
    assert others(library) == {
        f"{'Alma/Pier' if name in stayed else 'Folk/Alma/Pier (1969)'}/{name}" for name in texts
    }


def test_a_sheet_that_cannot_be_read_stays(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_rest_plan, "MAX_PLAYLIST_BYTES", 10)
    songs = songs_of(library, "Alma/Pier", "Pier")
    put(library, "Alma/Pier/long.cue", "longer than ten bytes")
    put(library, "Alma/Pier/rip.log")
    preview = library.service.preview_filename_rename(songs)
    assert preview["moving_along"][0]["names"] == ["rip.log"]
    (entry,) = preview["staying_files"]
    assert (entry["names"], entry["reason"]) == (["long.cue"], "BeatNeat couldn't read it.")


# -- the person asks for it -------------------------------------------------------------------


def test_a_doubtful_folder_gives_files_only_with_a_confirmation_that_names_it(
    library: NamedLibrary,
) -> None:
    songs = songs_of(library, "Documents", "Pier")
    for name in (*MINE, "rip.log"):
        put(library, f"Documents/{name}")
    before = tree(library)
    usual = library.service.preview_filename_rename(songs)
    asked = library.service.preview_filename_rename(songs, move_folder_rest=True)
    (entry,) = asked["moving_along"]
    assert entry["doubtful"] and entry["message"].startswith(
        '3 other files of "Documents" move along to "Pier (1969)"'
    )
    assert entry["names"] == ["beach.jpg", "diary.txt", "rip.log"]
    assert asked["confirmation_id"] != usual["confirmation_id"]
    for choice in (True, None):  # never without its own preview
        wrong = usual if choice else asked
        with pytest.raises(Exception, match="preview changed"):
            library.service.execute_filename_rename(
                songs, confirmation_id=wrong["confirmation_id"], move_folder_rest=choice
            )
    assert tree(library) == before
    renamed = library.service.execute_filename_rename(
        songs, confirmation_id=asked["confirmation_id"], move_folder_rest=True
    )
    assert renamed["moved_along"]["moved"] == 3
    assert others(library) == {f"Documents/{name}" for name in (MINE[0], *MINE[2:4])} | {
        f"Folk/Alma/Pier (1969)/{name}" for name in entry["names"]
    }
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def test_a_folder_that_becomes_doubtful_after_the_preview_needs_a_new_one(
    library: NamedLibrary,
) -> None:
    songs = songs_of(library, "Alma - Pier", "Pier")
    put(library, "Alma - Pier/rip.log")
    clear = library.service.preview_filename_rename(songs, move_folder_rest=True)
    library.service.update_settings({"library_container_folders": "Music, Alma - Pier"})
    doubtful = library.service.preview_filename_rename(songs, move_folder_rest=True)
    assert [
        (entry["names"], entry["doubtful"])
        for preview in (clear, doubtful)
        for entry in preview["moving_along"]
    ] == [(["rip.log"], False), (["rip.log"], True)]
    with pytest.raises(Exception, match="preview changed"):
        library.service.execute_filename_rename(
            songs, confirmation_id=clear["confirmation_id"], move_folder_rest=True
        )


def test_one_rename_can_take_only_the_clear_folders_along(library: NamedLibrary) -> None:
    library.service.update_settings({"move_folder_rest": False})
    songs = [*songs_of(library, "Documents", "Pier"), *songs_of(library, "Alma/Quay", "Quay")]
    put(library, "Documents/diary.txt")
    put(library, "Alma/Quay/rip.log")
    assert library.service.preview_filename_rename(songs)["moving_along"] == []
    both = library.service.preview_filename_rename(songs, move_folder_rest=True)
    assert [entry["doubtful"] for entry in both["moving_along"]] == [True, False]
    chosen = library.service.preview_filename_rename(songs, move_folder_rest="own")
    library.service.execute_filename_rename(
        songs, confirmation_id=chosen["confirmation_id"], move_folder_rest="own"
    )
    assert others(library) == {"Documents/diary.txt", "Folk/Alma/Quay (1969)/rip.log"}


def test_no_one_can_ask_for_the_files_of_a_shared_folder(library: NamedLibrary) -> None:
    songs = songs_of(library, "Fresh", "Pier")
    library.service.update_settings({"intake_folders": [str(library.root / "Fresh")]})
    put(library, "Fresh/rip.log")
    preview = library.service.preview_filename_rename(songs, move_folder_rest=True)
    assert preview["moving_along"] == []
    assert preview["staying_files"][0]["reason"] == "This is a library folder or an Intake folder."


# -- the journal comes first ------------------------------------------------------------------


def test_an_interrupted_rename_settled_by_the_next_one_leaves_its_list_alone(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    songs = songs_of(library, "Alma/Pier", "Pier", count=3)
    for name in ("rip.log", "Scans/1.png"):
        put(library, f"Alma/Pier/{name}")
    before = tree(library)
    preview = library.service.preview_filename_rename(songs)

    def stop(*_args: Any, **_more: Any) -> None:
        raise Crash

    with monkeypatch.context() as patched:
        patched.setattr(FilenameRenameService, "_move_member", staticmethod(stop))
        with pytest.raises(Crash):
            library.service.execute_filename_rename(
                songs, confirmation_id=preview["confirmation_id"]
            )
    renamed = library.rename(songs)
    assert renamed["moved_along"]["moved"] == 2
    undone = library.service.undo_filename_rename(renamed["operation_id"])
    assert undone["moved_along"]["moved"] == 2
    assert tree(library) == before


@pytest.mark.parametrize("how", ("rename", "apply", "bulk apply", "full auto"))
def test_settling_other_writes_meanwhile_never_closes_a_running_list(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    songs = songs_of(library, "Rips/Alma/Pier", "Pier", count=1 if how == "apply" else 2)
    put(library, "Rips/Alma/Pier/rip.log")
    before = tree(library)
    factory = library.service.session_factory
    settled: list[object] = []
    for owner in (FilenameRenameService, MetadataMutationExecutor):
        name = "_execute" if owner is FilenameRenameService else "_apply"
        write = getattr(owner, name)

        def meanwhile(service: Any, *args: Any, _write: Any = write, **values: Any) -> Any:
            settled.append(FolderRestService(factory).recover())
            return _write(service, *args, **values)

        monkeypatch.setattr(owner, name, meanwhile)
    candidates = (
        {} if how == "rename" else {s: library.approve(s, date="1969", genre="Folk") for s in songs}
    )
    if how == "rename":
        operation = library.rename(songs)["operation_id"]
        library.service.undo_filename_rename(operation)
    elif how == "apply":
        operation = library.apply(songs[0], candidates[songs[0]])["operation_id"]
        library.service.undo_review_apply(operation)
    elif how == "bulk apply":
        chosen = [{"path": str(s), "candidate_id": c} for s, c in candidates.items()]
        library.service.undo_bulk_review_apply(bulk(library, chosen)["operation_id"])
    else:
        _plan, result = _full_auto(library, candidates, monkeypatch)
        assert others(library) == {"Folk/Alma/Pier (1969)/rip.log"}
        for item in reversed(result["items"]):
            if item["metadata_operation_id"]:
                library.service.undo_review_apply(item["metadata_operation_id"])
            else:
                library.service.undo_filename_rename(item["filename_operation_id"])
    assert settled and set(settled) == {()}
    assert set(tree(library)) == set(before)


def test_a_closed_step_moves_nothing(library: NamedLibrary) -> None:
    songs = songs_of(library, "Alma/Pier", "Pier")
    put(library, "Alma/Pier/rip.log")
    service = FolderRestService(library.service.session_factory)
    renamed = library.rename(songs)
    operation = service._store.operation_of(renamed["operation_id"])
    assert operation is not None
    library.service.undo_filename_rename(renamed["operation_id"])
    before = tree(library)
    events = service._store.events(operation)
    assert events[-1].phase == "UNDONE"
    assert service._follow(operation, events) == events
    assert tree(library) == before


NOT_DONE = (
    "BeatNeat isn't done with the other files of the folder. It goes on with them at its next "
    "start."
)


@pytest.mark.parametrize("phase", ("MOVING", "MOVED", "UNDO_PLANNED", "UNDONE"))
def test_when_the_journal_refuses_a_step_the_person_learns_it(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    songs = songs_of(library, "Alma/Pier", "Pier")
    put(library, "Alma/Pier/rip.log")
    before = tree(library)
    old, new = {"Alma/Pier/rip.log"}, {"Folk/Alma/Pier (1969)/rip.log"}
    append = FolderRestStore.append

    def refuse(store: FolderRestStore, operation: str, parent: str, step: Any, **more: Any) -> None:
        if step == phase:
            raise OSError("the journal is busy")
        append(store, operation, parent, step, **more)

    undo = phase.startswith("UNDO")
    operation = library.rename(songs)["operation_id"] if undo else ""
    with monkeypatch.context() as patched:
        patched.setattr(FolderRestStore, "append", refuse)
        if phase == "UNDO_PLANNED":  # nothing has moved yet, so the Undo can just stop
            with pytest.raises(OSError, match="busy"):
                library.service.undo_filename_rename(operation)
            assert others(library) == new and "Alma/Pier" not in library.folders()
        else:
            result = (
                library.service.undo_filename_rename(operation) if undo else library.rename(songs)
            )
            operation = operation or result["operation_id"]
            assert result["moved_along"]["message"] == NOT_DONE
            assert others(library) == (new if phase == "MOVED" else old)
    if phase == "UNDO_PLANNED":
        library.service.undo_filename_rename(operation)
    else:
        recover_media_transactions(library.service.session_factory)
        if not undo:
            assert others(library) == new
            library.service.undo_filename_rename(operation)
    assert tree(library) == before
