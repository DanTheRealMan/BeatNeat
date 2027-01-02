"""0.9.13: whether a music folder moved, song by song. Made-up songs in temporary folders."""

from __future__ import annotations

import os
import shutil
import unicodedata
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.moved_folder_world import SONGS, World, moved_folder_world, sound_of

from beatneat.application import moved_folder_compare, moved_folder_listing
from beatneat.application.check_steps import CheckStopped
from beatneat.application.moved_folder_compare import FolderComparer, check_places
from beatneat.application.moved_folder_listing import list_folder, look_at_old_place
from beatneat.application.moved_folder_values import Rewriter
from beatneat.db.inventory_scope import normalize_path


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with moved_folder_world(tmp_path) as made:
        for name in SONGS:
            made.write(name)
        made.scan()
        yield made


def test_every_song_is_shown_to_be_the_same(world: World) -> None:
    world.remember(*SONGS[:2])
    world.research(SONGS[2])
    before = world.rows("SELECT * FROM inventory_records ORDER BY id")
    world.move()
    seen: list[tuple[int, int, str]] = []
    move = world.compare(progress=lambda *step: seen.append(step))
    assert (move.state, move.document["old_place"], move.document["extra"]) == (
        "compared",
        "gone",
        0,
    )
    found = world.found(move)
    assert [found[name].proof for name in SONGS] == ["bytes", "bytes", "sound"]
    assert found[SONGS[2]].new_path == str(world.new / SONGS[2])
    assert move.document["counts"]["same"] == 3
    assert move.document["sample"] == {"songs": 3, "same": 3}
    assert seen[-1] == (3, 3, "Comparing the contents of the songs")
    assert world.rows("SELECT * FROM inventory_records ORDER BY id") == before, "nothing changed"


def test_each_song_that_is_not_the_same_says_why(world: World) -> None:
    extra = ["Harbour/03 Quay.flac", "Harbour/04 Pier.flac", "Harbour/05 Dock.flac"]
    for name in extra:
        world.write(name)
    world.scan()
    world.remember(SONGS[0], SONGS[1], *extra[:2])
    world.research(extra[2])
    world.move()
    (world.new / SONGS[1]).unlink()
    (world.new / extra[0]).write_bytes((world.new / extra[0]).read_bytes() + b"more")
    same_size = bytearray((world.new / extra[1]).read_bytes())
    same_size[-1] ^= 1
    (world.new / extra[1]).write_bytes(same_size)
    # The same sound with another title of the same length.
    tagged = (world.new / extra[2]).read_bytes()
    assert tagged.count(b"TITLE=05 Dock") == 1
    (world.new / extra[2]).write_bytes(tagged.replace(b"TITLE=05 Dock", b"TITLE=05 Dark"))
    world.write("Harbour/09 New.flac", root=world.new)
    move = world.compare()
    found = world.found(move)
    outcomes = {name: found[name].outcome for name in (*SONGS, *extra)}
    assert outcomes == {
        SONGS[0]: "same",
        SONGS[1]: "missing",
        SONGS[2]: "unproven",
        extra[0]: "changed",
        extra[1]: "changed",
        extra[2]: "changed",
    }
    assert all(song.reason for song in found.values() if song.outcome != "same")
    assert "size" in str(found[extra[0]].reason) and "contents" in str(found[extra[1]].reason)
    assert "tags" in str(found[extra[2]].reason)
    assert move.document["extra_files"] == [str(world.new / "Harbour/09 New.flac")]
    assert move.state == "compared"


def test_names_and_a_sample_come_first_and_the_rest_continues(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.remember(*SONGS)
    world.move()
    monkeypatch.setattr(moved_folder_compare, "SAMPLE_SONGS", 1)
    named = world.compare(depth="names")
    assert (named.state, named.document["counts"]["waiting"]) == ("comparing", 3)
    sampled = world.compare(depth="sample")
    assert sampled.document["sample"] == {"songs": 1, "same": 1}
    assert (sampled.state, sampled.document["counts"]["waiting"]) == ("comparing", 2)
    read: list[Path] = []
    real = moved_folder_compare.sha256_of
    monkeypatch.setattr(
        moved_folder_compare,
        "sha256_of",
        lambda path, **more: (read.append(path), real(path, **more))[1],
    )
    full = world.compare()
    assert (full.move_id, full.state) == (named.move_id, "compared")
    assert len(read) == 2, "the sample is not read again"
    # A song that changed since is.
    changed = world.new / SONGS[0]
    os.utime(changed, ns=(1, 1))
    assert world.compare().document["counts"]["same"] == 3
    assert read[2:] == [changed]


def test_a_stopped_comparison_keeps_what_it_did(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.remember(*SONGS)
    world.move()
    monkeypatch.setattr(moved_folder_compare, "_PROVED_AT_ONCE", 1)
    done: list[int] = []
    with pytest.raises(CheckStopped, match="kept"):
        world.compare(
            progress=lambda n, _total, words: done.append(n) if "contents" in words else None,
            is_cancelled=lambda: bool(done) and done[-1] == 1,
        )
    read: list[Path] = []
    real = moved_folder_compare.sha256_of
    monkeypatch.setattr(
        moved_folder_compare,
        "sha256_of",
        lambda path, **more: (read.append(path), real(path, **more))[1],
    )
    assert world.compare().state == "compared"
    assert len(read) == 2


def test_a_copy_and_a_disconnected_drive_are_not_a_move(world: World, tmp_path: Path) -> None:
    world.remember(*SONGS)
    shutil.copytree(world.old, world.new)
    move = world.compare()
    assert (move.document["old_place"], move.document["still_there"]) == ("still_there", 3)
    shutil.rmtree(world.old)
    known = frozenset(normalize_path(world.old / name) for name in SONGS)
    place = look_at_old_place(world.old, world.new, known, answers=lambda _drive: False)
    assert place == ("out_of_reach", 0)
    assert look_at_old_place(world.old, world.new, known) == ("gone", 0)
    # The folder above it is gone too: that looks like a drive that is mounted there.
    shutil.rmtree(world.old.parent)
    assert look_at_old_place(world.old, world.new, known) == ("unsure", 0)
    world.old.mkdir(parents=True)
    empty = look_at_old_place(world.old, world.new, known)
    assert empty == ("empty" if os.name == "nt" else "unsure", 0)
    (world.old / "cover.jpg").write_bytes(b"picture")
    assert look_at_old_place(world.old, world.new, known) == ("empty", 0)


def test_the_new_folder_must_answer(world: World) -> None:
    with pytest.raises(ValueError, match="can't be opened"):
        world.compare()
    world.move()
    comparer = FolderComparer(
        world.service.session_factory, world.service._settings(), answers=lambda _drive: False
    )
    with pytest.raises(ValueError, match="can't be opened"):
        comparer.run(str(world.old), str(world.new))
    with pytest.raises(ValueError, match="knows no songs"):
        FolderComparer(world.service.session_factory, world.service._settings()).run(
            str(world.new.parent), str(world.new.parent.parent / "app")
        )


def test_folders_that_cannot_be_read_and_links_are_named(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.remember(*SONGS)
    world.move()
    closed = world.new / "Closed"
    closed.mkdir()
    elsewhere = tmp_path / "Elsewhere"
    world.write("Linked.flac", root=elsewhere)
    linked = world.new / "Linked"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(elsewhere), str(linked))
    else:
        linked.symlink_to(elsewhere, target_is_directory=True)
    real = os.scandir

    def scandir(folder: str) -> object:
        if Path(folder) == closed:
            raise PermissionError(folder)
        return real(folder)

    monkeypatch.setattr(moved_folder_listing.os, "scandir", scandir)
    move = world.compare()
    assert move.document["unreadable_places"] == [str(closed)]
    assert move.document["link_places"] == [str(linked)]
    assert move.document["extra"] == 0
    assert move.document["counts"]["same"] == 3


def test_a_song_with_choices_at_the_new_place_is_left(world: World) -> None:
    world.remember(*SONGS)
    world.move()
    world.scan(world.new)
    old, world.old = world.old, world.new
    world.research(SONGS[0], approve=True)
    world.old = old
    move = world.compare()
    found = world.found(move)
    assert [found[name].outcome for name in SONGS] == ["claimed", "same", "same"]


def test_accents_and_letter_case(world: World, tmp_path: Path) -> None:
    """One disk writes an accent as one sign, another one as two. A name without the accent is
    another song."""

    world.remember(*SONGS)
    world.move()
    composed = world.new / SONGS[2]
    split = composed.with_name(unicodedata.normalize("NFD", composed.name))
    composed.rename(split)
    move = world.compare()
    found = world.found(move)[SONGS[2]]
    assert (found.outcome, found.new_path) == ("same", str(split))
    split.rename(composed.with_name("Cafe Lights.flac"))
    assert world.found(world.compare())[SONGS[2]].outcome == "missing"
    # Two files that show the same letters: none of them is guessed.
    shutil.copy2(composed.with_name("Cafe Lights.flac"), split)
    twin = composed.with_name(unicodedata.normalize("NFD", composed.name).replace("L", "l"))
    if os.name != "nt":
        shutil.copy2(split, twin)
        assert world.found(world.compare())[SONGS[2]].outcome == "missing"


def test_the_two_places_are_different_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    root = "M:\\" if os.name == "nt" else "/m/"
    for old, new, words in (
        (root + "Music", root + "Music", "the same"),
        (root + "Music", os.path.join(root, "Music", "New"), "inside the other"),
        (os.path.join(root, "Music", "Old"), root + "Music", "inside the other"),
        ("Music", root + "Music", "full path"),
        (root + "Music", "", "full path"),
    ):
        with pytest.raises(ValueError, match=words):
            check_places(old, new)
    places = check_places(root + "Müsic", root + "Songs")
    assert places.old_key == normalize_path(root + "Müsic")


@pytest.mark.skipif(os.name != "nt", reason="Drive letters and network paths are Windows names.")
def test_a_drive_letter_and_its_network_path(monkeypatch: pytest.MonkeyPatch) -> None:
    drives = ((r"\\server\share" + "\\", "M:\\"),)
    monkeypatch.setattr(moved_folder_compare, "mapped_drive_roots", lambda: drives)
    places = check_places("M:\\Music", r"\\server\share\Music")
    assert places.new_key == r"\\server\share\music"
    assert check_places("M:\\Music", r"\\server\other\Music").old == Path("M:\\Music")
    with pytest.raises(ValueError, match="inside the other"):
        check_places("M:\\Music", r"\\server\share\Music\Rock")
    assert check_places(r"\\server\share\Music", "N:\\Music").new_key == "n:\\music"


def test_a_removed_song_follows_without_a_file(world: World) -> None:
    """A song that BeatNeat itself removed has no file to compare. Its record goes along, so that
    it can still be brought back."""

    world.remember(*SONGS)
    with world.service.session_factory.begin() as session:
        from sqlalchemy import text

        session.execute(
            text(
                "UPDATE inventory_records SET status='unavailable',error_message='Removed as a "
                "duplicate.' WHERE path=:path"
            ),
            {"path": str(world.old / SONGS[1])},
        )
    (world.old / SONGS[1]).unlink()
    world.move()
    move = world.compare()
    song = world.found(move)[SONGS[1]]
    assert (song.outcome, song.new_path) == ("record", str(world.new / SONGS[1]))
    assert move.document["songs"] == 2


def test_the_listing_leaves_out_what_a_scan_does(tmp_path: Path) -> None:
    for name in ("a.flac", ".hidden/b.flac", "Sub/c.mp3", "Sub/notes.txt"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    listing = list_folder(tmp_path)
    assert sorted(Path(song.path).name for song in listing.songs.values()) == ["a.flac", "c.mp3"]
    assert len(list_folder(tmp_path, include_hidden=True).songs) == 3
    assert not listing.unreadable and not listing.links
    with pytest.raises(CheckStopped):
        list_folder(tmp_path, is_cancelled=lambda: True)


def test_the_stand_in_for_fpcalc_ignores_tags(tmp_path: Path) -> None:
    world = World.__new__(World)
    one = World.write(world, "one.flac", root=tmp_path, TITLE="One")
    two = World.write(world, "two.flac", root=tmp_path, TITLE="Two")
    other = World.write(world, "three.flac", root=tmp_path, hertz=880)
    assert sound_of(one) == sound_of(two) != sound_of(other)


@pytest.mark.skipif(os.name != "nt", reason="A Library key differs from its path on Windows only.")
@pytest.mark.parametrize(
    ("old", "new"), [("M:\\Music", "N:\\Neue Songs"), ("m:\\music", r"\\Server\Share\Songs")]
)
def test_a_saved_document_names_the_new_place(old: str, new: str) -> None:
    """A path stays a path and a Library key stays a key, also when both are spelled alike."""

    document = {
        "path": old,
        "normalized_path": old.lower(),
        "songs": {f"{old}\\Tide\\01.flac": {"path_key": f"{old.lower()}\\tide\\01.flac"}},
        "folders": [f"{old}\\Tide", f"{old} 2", "Tide", 7, None],
        "note": f"was in {old}",
    }
    assert Rewriter(old, new).walk(document) == {
        "path": new,
        "normalized_path": new.lower(),
        "songs": {f"{new}\\Tide\\01.flac": {"path_key": f"{new.lower()}\\tide\\01.flac"}},
        "folders": [f"{new}\\Tide", f"{old} 2", "Tide", 7, None],
        "note": f"was in {old}",
    }
    assert Rewriter(new, old).walk(Rewriter(old, new).walk(document)) == document
