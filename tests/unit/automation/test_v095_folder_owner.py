"""A folder cover goes with its album, including when folders change hands."""

from pathlib import Path

import pytest
from sqlalchemy import event
from tests.naming_fixtures import NamedLibrary, named_library

from beatneat.application.filename_rename import FilenameRenameError
from beatneat.db.repositories import InventoryRepository

PATTERN = "{album_artist}/{album}/{title}.mp3"
OCCUPIED = "A folder companion destination already exists: cover"


def _image(folder: Path, name: str = "cover.jpg") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    image = folder / name
    image.write_bytes(folder.name.encode())
    return image


def _songs(
    library: NamedLibrary,
    folder: str,
    album: str,
    *,
    artist: str = "The Alders",
    missing: tuple[int, ...] = (),
) -> list[Path]:
    return [
        library.song(
            f"{folder}/{album[0]}{i}.mp3",
            title=f"Song {album[0]}{i}",
            track=i,
            album=album,
            artist=artist,
            album_artist=None if i in missing else artist,
        )
        for i in (1, 2)
    ]


def _choices(library: NamedLibrary, songs: list[Path]) -> list[dict[str, str]]:
    return [
        {
            "path": str(path),
            "candidate_id": library.approve(path, date="1969", title=f"New {path.stem}"),
        }
        for path in songs
    ]


def _blocked(library: NamedLibrary) -> tuple[Path, Path, Path]:
    a = library.song("The Alders/Piers/one.mp3", title="A")
    b = library.song("Incoming/two.mp3", title="B", album="Piers")
    c = library.song("Incoming/three.mp3", title="C", album="Low Tide")
    a.with_name("cover.jpg").write_bytes(b"Coastlines")
    destination = library.root / "The Alders/Coastlines"
    destination.mkdir(parents=True)
    (destination / "cover.jpg").write_bytes(b"different")
    return a, b, c


@pytest.mark.parametrize("reverse", [False, True])
def test_a_cover_that_cannot_move_keeps_both_albums_out_of_each_others_way(
    tmp_path: Path, reverse: bool
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a, b, c = _blocked(library)
        done = library.rename([c, b, a] if reverse else [a, b, c])
        reasons = {Path(item["source"]): item["reason"] for item in done["skipped"]}
        assert reasons.keys() == {a, b}
        assert reasons[a] == OCCUPIED
        assert reasons[b] == f"Piers waits because Coastlines can't leave Piers: {OCCUPIED}."
        assert a.is_file() and b.is_file() and not c.exists()
        assert a.with_name("cover.jpg").read_bytes() == b"Coastlines"
        library.service.undo_filename_rename(done["operation_id"])
        assert c.is_file()


@pytest.mark.parametrize("name", ["cover.jpg", "Cover.png"])
def test_two_independently_blocked_covers_keep_their_own_refusal_without_checking_history(
    tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_history(*args: object) -> None:
        pytest.fail("A cover with an occupied destination cannot leave its folder.")

    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("The Alders/Piers/one.mp3", title="A")
        b = library.song("Incoming/two.mp3", title="B", album="Piers")
        a.with_name("cover.jpg").write_bytes(b"Coastlines")
        b.with_name("cover.jpg").write_bytes(b"Piers")
        destination = library.root / "The Alders/Coastlines"
        destination.mkdir(parents=True)
        (destination / name).write_bytes(b"different")
        monkeypatch.setattr(
            InventoryRepository, "rename_destination_with_previous_albums", unexpected_history
        )
        preview = library.service.preview_filename_rename([a, b])
        assert not preview["changes"]
        reasons = {Path(item["source"]): item["reason"] for item in preview["skipped"]}
        assert reasons[a] == reasons[b] == OCCUPIED


@pytest.mark.parametrize("arrives_at_copy", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_shared_cover_copy_keeps_a_different_album_out_of_either_folder(
    tmp_path: Path, arrives_at_copy: bool, reverse: bool
) -> None:
    with named_library(tmp_path, naming_template="{album}/{title}.mp3") as library:
        a = library.song("Piers/one.mp3", title="A")
        library.song("Piers/stay.mp3", title="Remain")
        a.with_name("cover.jpg").write_bytes(b"Coastlines")
        b = library.song(
            "Incoming/two.mp3",
            title="B",
            artist="Other Band",
            album_artist="Other Band",
            album="Coastlines" if arrives_at_copy else "Piers",
        )
        c = library.song("Incoming/three.mp3", title="C", album="Low Tide")
        songs = [c, b, a] if reverse else [a, b, c]
        preview = library.service.preview_filename_rename(songs)
        assert [Path(item["source"]) for item in preview["skipped"]] == [b]
        assert all(
            word in preview["skipped"][0]["reason"]
            for word in ("The Alders", "Other Band", "cover.jpg")
        )
        done = library.rename(songs)
        copy = library.root / "Coastlines/cover.jpg"
        assert copy.read_bytes() == b"Coastlines"
        assert b.is_file() and not (a.exists() or c.exists())
        library.service.undo_filename_rename(done["operation_id"])
        assert a.is_file() and c.is_file() and not copy.exists()


def test_a_cover_already_in_an_empty_folder_is_left_there_without_warning(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        destination = library.root / "The Alders/Coastlines"
        destination.mkdir(parents=True)
        cover = destination / "cover.jpg"
        cover.write_bytes(b"already here")
        done = library.rename(library.album("Incoming", 2))
        assert len(done["changes"]) == 2 and cover.read_bytes() == b"already here"
        assert "folder_image_notes" not in done


def test_a_later_arrival_can_join_an_existing_album_but_the_cover_is_named(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a, b, c = _blocked(library)
        assert library.rename([a, c])["skipped"]
        done = library.rename([b])
        assert a.is_file() and a.with_name("B.mp3").is_file()
        assert done["folder_image_notes"] == [
            "cover.jpg in Piers may belong to Coastlines, whose songs are still there."
        ]


def test_a_cover_left_in_a_mixed_folder_gets_one_warning_when_it_goes_later(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        earlier = library.song("Downloads/other.mp3", title="First", album="Piers")
        later = library.album("Downloads", 2)
        cover = earlier.with_name("cover.jpg")
        cover.write_bytes(b"whose cover?")
        first = library.rename([earlier])
        assert len(first["changes"]) == 1 and cover.is_file()
        assert "folder_image_notes" not in first
        queries: list[tuple[str, object]] = []

        def capture(
            connection: object,
            cursor: object,
            statement: str,
            parameters: object,
            context: object,
            many: bool,
        ) -> None:
            if "inventory_path_history" in statement and "album_artist" in statement:
                queries.append((statement, parameters))

        engine = library.service.engine
        event.listen(engine, "before_cursor_execute", capture)
        try:
            library.service.preview_filename_rename(later)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(queries) == 1
        statement, parameters = queries[0]
        assert isinstance(parameters, tuple)
        with engine.connect() as connection:
            # Read to the end: an open read would keep this connection's view of the library.
            plan = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters).all()
            assert any("ix_inventory_path_history_path" in row[3] for row in plan)
        done = library.rename(later)
        assert len(done["changes"]) == 2
        assert (library.root / "The Alders/Coastlines/cover.jpg").read_bytes() == b"whose cover?"
        assert done["folder_image_notes"] == [
            "cover.jpg goes along. Songs of another album were in Downloads before, "
            "so check that it is the right cover."
        ]


def test_songs_from_a_subfolder_or_the_same_album_are_no_evidence(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        other = library.song("Downloads/Discs/other.mp3", title="Other", album="Piers")
        same = library.song("Downloads/same.mp3", title="First")
        later = library.album("Downloads", 2)
        library.rename([same, other])
        later[0].with_name("cover.jpg").write_bytes(b"Coastlines")
        done = library.rename(later)
        assert len(done["changes"]) == 2
        assert "folder_image_notes" not in done


@pytest.mark.parametrize("later", [False, True])
def test_a_mixed_folder_can_be_emptied_and_refilled(tmp_path: Path, later: bool) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        first = library.song("The Alders/Piers/one.mp3", title="A")
        second = library.song("The Alders/Piers/two.mp3", title="D", album="Rivers")
        newcomer = library.song("Incoming/b.mp3", title="B", album="Piers")
        cover = first.with_name("cover.jpg")
        cover.write_bytes(b"unknown")
        sent = [first, second] if later else [first, second, newcomer]
        done = library.rename(sent)
        assert len(done["changes"]) == len(sent)
        if later:
            done = library.rename([newcomer])
            assert len(done["changes"]) == 1
        assert cover.read_bytes() == b"unknown"
        assert cover.with_name("B.mp3").is_file()
        assert len(list(library.root.rglob("cover.jpg"))) == 1


def test_bulk_apply_keeps_the_two_paths_but_can_write_the_tags(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a, b, c = _blocked(library)
        choices = [
            {"path": str(path), "candidate_id": library.approve(path, date="1969")}
            for path in (a, b, c)
        ]
        preview = library.service.preview_bulk_review_apply(choices)
        reasons = {Path(item["path"]): item["reason"] for item in preview["path_change_holds"]}
        assert reasons.keys() == {a, b}
        assert reasons[a] == OCCUPIED
        assert reasons[b] == f"Piers waits because Coastlines can't leave Piers: {OCCUPIED}."
        library.service.execute_bulk_review_apply(
            choices,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert a.is_file() and b.is_file() and not c.exists()
        for path in (a, b):
            assert str(library.service.get_inventory(path)["year"]) == "1969"


@pytest.mark.parametrize("arrives_at_copy", [False, True])
def test_bulk_apply_checks_both_folders_using_the_approved_album(
    tmp_path: Path, arrives_at_copy: bool
) -> None:
    with named_library(tmp_path, naming_template="{album}/{title}.mp3") as library:
        a = library.song("Piers/one.mp3", title="A")
        library.song("Piers/stay.mp3", title="Remain")
        a.with_name("cover.jpg").write_bytes(b"Coastlines")
        b = library.song("Incoming/two.mp3", title="B")
        c = library.song("Incoming/three.mp3", title="C", album="Low Tide")
        incoming = library.approve(
            b,
            date="1969",
            artist="Other Band",
            album_artist="Other Band",
            album="Coastlines" if arrives_at_copy else "Piers",
        )
        choices = [
            {"path": str(b), "candidate_id": incoming},
            {"path": str(a), "candidate_id": library.approve(a, date="1969")},
            {"path": str(c), "candidate_id": library.approve(c, date="1969")},
        ]
        preview = library.service.preview_bulk_review_apply(choices)
        assert [Path(item["path"]) for item in preview["path_change_holds"]] == [b]
        assert "Other Band" in preview["path_change_holds"][0]["reason"]
        library.service.execute_bulk_review_apply(
            choices,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert (library.root / "Coastlines/cover.jpg").read_bytes() == b"Coastlines"
        assert b.is_file() and not (a.exists() or c.exists())


@pytest.mark.parametrize(
    "late", ["other", "spelling", "compilation", "untagged", "broken", "empty", "flac"]
)
def test_undo_warns_but_returns_the_cover_beside_new_songs(tmp_path: Path, late: str) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("Incoming/one.mp3", title="A")
        a.with_name("cover.jpg").write_bytes(b"Coastlines")
        done = library.rename([a])
        a.parent.mkdir(parents=True, exist_ok=True)
        if late == "other":
            stranger = library.song("Incoming/late.mp3", title="Late", album="Piers")
        elif late == "spelling":
            stranger = library.song("Incoming/late.mp3", title="Late", album="Coastlines (Live)")
        elif late == "compilation":
            stranger = library.song(
                "Incoming/late.mp3", title="Late", album_artist="Various Artists"
            )
        else:
            stranger = a.with_name("late.flac" if late == "flac" else "late.mp3")
            stranger.write_bytes(
                {
                    "broken": b"ID3\x04\x00\x00\x7f\x7f\x7f\x7f" + b"junk" * 100,
                    "empty": b"",
                    "untagged": b"\xff\xfb\x90\x64" + b"\0" * 5000,
                    "flac": b"fLaC" + b"\0" * 100,
                }[late]
            )
        before = stranger.read_bytes()
        preview = library.service.preview_filename_undo(done["operation_id"])
        result = library.service.undo_filename_rename(done["operation_id"])
        assert preview["folder_image_notes"] == result["folder_image_notes"]
        assert result["folder_image_notes"] == [
            "cover.jpg goes back to Incoming, where songs of another album are now."
        ]
        assert stranger.read_bytes() == before
        assert a.is_file()
        assert a.with_name("cover.jpg").read_bytes() == b"Coastlines"


def test_undo_may_return_a_cover_beside_a_late_song_of_its_own_album(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("The Alders/Piers/one.mp3", title="A")
        a.with_name("cover.jpg").write_bytes(b"Coastlines")
        done = library.rename([a])
        late = library.song("The Alders/Piers/late.mp3", title="Late")
        before = late.read_bytes()
        result = library.service.undo_filename_rename(done["operation_id"])
        assert "folder_image_notes" not in result
        assert late.read_bytes() == before
        assert a.is_file() and a.with_name("cover.jpg").read_bytes() == b"Coastlines"


@pytest.mark.parametrize("name", ["cover.png", "Cover.png"])
def test_undo_names_both_covers_and_preserves_the_newer_one(tmp_path: Path, name: str) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("Incoming/one.mp3", title="A")
        original = a.read_bytes()
        a.with_name("cover.jpg").write_bytes(b"Coastlines")
        done = library.rename([a])
        a.parent.mkdir(parents=True, exist_ok=True)
        alias = a.with_name(name)
        alias.write_bytes(b"another album")
        preview = library.service.preview_filename_undo(done["operation_id"])
        assert preview["folder_image_notes"] == [
            f"Incoming now has two covers, cover.jpg and {name}."
            " Remove one before you rename this album again."
        ]
        result = library.service.undo_filename_rename(done["operation_id"])
        assert result["folder_image_notes"] == preview["folder_image_notes"]
        assert alias.read_bytes() == b"another album"
        assert a.read_bytes() == original
        assert a.with_name("cover.jpg").read_bytes() == b"Coastlines"


@pytest.mark.parametrize("name", ["cover.png", "Cover.png"])
def test_rename_after_undo_names_both_covers_in_the_source_folder(
    tmp_path: Path, name: str
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        songs = _songs(library, "Incoming", "Coastlines")
        cover = _image(songs[0].parent)
        original = {path: path.read_bytes() for path in [*songs, cover]}
        done = library.rename(songs)
        other = _image(cover.parent, name)
        other.write_bytes(b"new picture")
        library.service.undo_filename_rename(done["operation_id"])
        preview = library.service.preview_filename_rename(songs)
        assert not preview["changes"]
        assert {Path(item["source"]) for item in preview["skipped"]} == set(songs)
        for item in preview["skipped"]:
            reason = item["reason"]
            assert "Incoming" in reason and "cover.jpg" in reason and name in reason
            assert "destination" not in reason
        assert other.read_bytes() == b"new picture"
        assert original == {path: path.read_bytes() for path in original}


def test_undo_still_refuses_the_exact_cover_name_even_after_a_clear_preview(
    tmp_path: Path,
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        a = library.song("Incoming/one.mp3", title="A")
        cover = a.with_name("cover.jpg")
        cover.write_bytes(b"Coastlines")
        done = library.rename([a])
        cover.parent.mkdir(parents=True, exist_ok=True)
        assert "folder_image_notes" not in library.service.preview_filename_undo(
            done["operation_id"]
        )
        cover.write_bytes(b"keep me")
        with pytest.raises(FilenameRenameError, match=r"cover\.jpg"):
            library.service.undo_filename_rename(done["operation_id"])
        assert cover.read_bytes() == b"keep me" and not a.exists()
        assert (library.root / "The Alders/Coastlines/cover.jpg").read_bytes() == b"Coastlines"


@pytest.mark.parametrize(
    "pattern", ["{album_artist}/{title}.mp3", "{album_artist}/{album} - {title}.mp3"]
)
@pytest.mark.parametrize("name", ["cover.jpg", "fanart.jpg", "disc1.jpg", "back.jpg"])
def test_artist_folder_shared_by_pattern_never_holds_an_album(
    tmp_path: Path, pattern: str, name: str
) -> None:
    with named_library(tmp_path, naming_template=pattern) as library:
        songs = [
            song
            for index in range(5)
            for song in _songs(library, f"Incoming/{index}", f"{index} Records")
        ]
        image = _image(songs[0].parent, name)
        done = library.rename(songs)
        assert len(done["changes"]) == 10 and not done["skipped"]
        assert (library.root / "The Alders" / name).read_bytes() == b"0"
        if name != "cover.jpg":
            assert "folder_image_notes" not in done
        library.service.undo_filename_rename(done["operation_id"])
        assert image.read_bytes() == b"0" and all(song.exists() for song in songs)


@pytest.mark.parametrize("selected", [False, True])
def test_one_album_folder_shared_by_two_artists_warns_about_a_moving_cover(
    tmp_path: Path, selected: bool
) -> None:
    with named_library(tmp_path, naming_template="{album}/{title}.mp3") as library:
        first = _songs(library, "Incoming", "Greatest Hits")
        _image(first[0].parent, "poster.jpg")
        second = library.song(
            "Other/one.mp3" if selected else "Greatest Hits/one.mp3",
            title="Second",
            album="Greatest Hits",
            artist="One Band",
            album_artist="One Band",
        )
        done = library.rename(first + ([second] if selected else []))
        assert not done["skipped"] and len(done["changes"]) == 2 + int(selected)
        (note,) = done["folder_image_notes"]
        assert all(word in note for word in ("Greatest Hits", "poster.jpg", "One Band"))


@pytest.mark.parametrize("a,b", [((1, 2), ()), ((), (1,)), ((1,), (1, 2)), ((1, 2), (1, 2))])
def test_artist_fallback_holds_both_albums_together(
    tmp_path: Path, a: tuple[int, ...], b: tuple[int, ...]
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        outgoing = _songs(library, "The Alders/Piers", "Coastlines", missing=a)
        incoming = _songs(library, "Incoming", "Piers", missing=b)
        _image(outgoing[0].parent)
        _image(library.root / "The Alders/Coastlines")
        preview = library.service.preview_filename_rename([*incoming, *outgoing])
        assert not preview["changes"]
        assert {Path(row["source"]) for row in preview["skipped"]} == {*incoming, *outgoing}


@pytest.mark.parametrize("with_residents", [True, False])
def test_a_stuck_song_does_not_own_its_neighbours_cover(
    tmp_path: Path, with_residents: bool
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        residents = _songs(library, "The Alders/Piers", "Piers") if with_residents else []
        stray = library.song("The Alders/Piers/odd.mp3", title="Taken")
        _image(stray.parent)
        library.song("The Alders/Coastlines/Taken.mp3", title="Taken")
        arriving = library.song("Incoming/later.mp3", title="New", album="Piers")
        preview = library.service.preview_filename_rename([stray, *residents, arriving])
        (refusal,) = preview["skipped"]
        assert Path(refusal["source"]) == stray
        assert refusal["reason"].startswith(
            "The destination belongs to another current Library record"
        )
        assert len(preview["changes"]) == 1 + len(residents)
        if not with_residents:
            assert preview["folder_image_notes"] == [
                "cover.jpg in Piers may belong to Coastlines, whose songs are still there."
            ]


def test_chain_of_retained_covers_names_just_the_neighbour(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        files = []
        for index in range(7):
            song = library.song(
                f"The Alders/Album {index + 1}/x.mp3", title=f"T{index}", album=f"Album {index}"
            )
            if index == 0:
                _image(song.parent)
            files.append(song)
        # Use different cover names so only the first collision is an independent refusal.
        for index, song in enumerate(files[1:], 1):
            _image(song.parent, "front.jpg" if index % 2 else "cover.jpg")
        _image(library.root / "The Alders/Album 0")
        preview = library.service.preview_filename_rename(files[::-1])
        reasons = {Path(row["source"]): row["reason"] for row in preview["skipped"]}
        assert not preview["changes"] and reasons[files[0]] == OCCUPIED
        for index, path in enumerate(files[1:], 1):
            assert f"Album {index - 1}" in reasons[path]
            assert len(reasons[path]) < 160
            if index >= 2:
                assert f"Album {index - 2}" not in reasons[path]


def test_a_cover_above_disc_folders_that_stays_behind_is_named(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        discs = [
            library.song(f"The Alders/Piers/CD{i}/a.mp3", title=f"A{i}", disc=str(i))
            for i in (1, 2)
        ]
        cover = _image(discs[0].parent.parent)
        incoming = _songs(library, "Incoming", "Piers")
        done = library.rename([*discs, *incoming])
        assert len(done["changes"]) == 4 and cover.read_bytes() == b"Piers"
        (note,) = done["folder_image_notes"]
        assert all(word in note for word in ("cover.jpg", "Piers", "Coastlines"))


def test_single_and_bulk_apply_warn_about_another_albums_cover(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        _songs(library, "The Alders/Piers", "Coastlines")
        _image(library.root / "The Alders/Piers")
        incoming = _songs(library, "Incoming", "Piers")
        choices = _choices(library, incoming)
        preview = library.service.preview_review_apply(incoming[0], choices[0]["candidate_id"])
        bulk = library.service.preview_bulk_review_apply(choices)
        expected = ["cover.jpg in Piers may belong to Coastlines, whose songs are still there."]
        assert preview["folder_image_notes"] == bulk["folder_image_notes"] == expected
        assert not bulk["path_change_holds"]


@pytest.mark.parametrize("order", [(2, 3, 0, 1), (0, 2, 1, 3), (0, 1, 2, 3)])
def test_bulk_apply_finishes_the_departure_before_the_first_arrival(
    tmp_path: Path, order: tuple[int, ...]
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        outgoing = _songs(library, "The Alders/Piers", "Coastlines")
        cover = _image(outgoing[0].parent)
        incoming = _songs(library, "Incoming", "Piers")
        songs = outgoing + incoming
        choices = _choices(library, [songs[index] for index in order])
        preview = library.service.preview_bulk_review_apply(choices)
        assert not preview["path_change_holds"]
        assert [Path(change["source"]) for change in preview["path_changes"]] == songs
        library.service.execute_bulk_review_apply(
            choices,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert (library.root / "The Alders/Coastlines/cover.jpg").read_bytes() == b"Piers"
        assert not cover.exists() and all(not path.exists() for path in songs)
        assert library.folders() == {"The Alders/Coastlines": 2, "The Alders/Piers": 2}


@pytest.mark.parametrize("side", [0, 2])
@pytest.mark.parametrize("order", [(0, 1, 2, 3), (2, 3, 0, 1), (0, 2, 1, 3)])
def test_one_moving_picture_holds_both_sides_of_a_bulk_swap_before_writing(
    tmp_path: Path, side: int, order: tuple[int, ...]
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        songs = _songs(library, "The Alders/Piers", "Coastlines") + _songs(
            library, "The Alders/Coastlines", "Piers"
        )
        image = _image(songs[side].parent)
        before = image.read_bytes()
        choices = _choices(library, [songs[index] for index in order])
        preview = library.service.preview_bulk_review_apply(choices)
        assert {Path(row["path"]): row["reason"] for row in preview["path_change_holds"]} == {
            path: "Two folders need each other's songs to leave first. Use Rename."
            for path in songs
        }
        assert not preview["path_changes"]
        library.service.execute_bulk_review_apply(
            choices,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert image.read_bytes() == before
        assert list(library.root.rglob("cover.jpg")) == [image]
        for path in songs:
            assert path.is_file()
            assert library.service.get_inventory(path)["title"] == f"New {path.stem}"
