"""The last song must carry its shared images out before a newcomer can enter."""

from pathlib import Path

import pytest

from beatneat.application.album_handover import folder_image_holds, handover_order
from beatneat.application.mutation_plan import CompanionMove, PathIdentity
from beatneat.audio.id3_writer import ManagedID3Values


def _move(folder: Path, destination: Path, name: str = "cover.jpg") -> CompanionMove:
    return CompanionMove(
        PathIdentity(folder / name, 100, 1, "0" * 64), destination / name, shared_folder=True
    )


def _tags(album: str) -> ManagedID3Values:
    return ManagedID3Values("Song", "The Alders", None, album, 1, 1, None, None, None, None)


def test_an_interleaved_chain_preserves_the_last_departure_of_each_album(tmp_path: Path) -> None:
    a, b, c, d = (tmp_path / name for name in "ABCD")
    moves = {
        c / "5.mp3": d / "5.mp3",
        b / "2.mp3": c / "2.mp3",
        a / "1.mp3": b / "1.mp3",
        b / "4.mp3": c / "4.mp3",
        c / "3.mp3": d / "3.mp3",
    }
    assert handover_order(moves, ()) == tuple(moves)
    order = handover_order(moves, [_move(c, d), _move(b, c, "disc1.jpg")])
    assert [path.stem for path in order] == ["5", "3", "2", "4", "1"]


def test_an_already_safe_order_including_an_unrelated_song_is_unchanged(tmp_path: Path) -> None:
    a, b, c, d = (tmp_path / name for name in "ABCD")
    moves = {
        b / "1.mp3": c / "1.mp3",
        a / "2.mp3": b / "2.mp3",
        d / "3.mp3": d / "new.mp3",
    }
    assert handover_order(moves, [_move(b, c)]) == tuple(moves)


def test_a_picture_cannot_arrive_before_the_last_song_leaves_a_bare_folder(
    tmp_path: Path,
) -> None:
    a, b, c = (tmp_path / name for name in "ABC")
    moves = {
        a / "1.mp3": b / "1.mp3",
        b / "2.mp3": c / "2.mp3",
        b / "3.mp3": c / "3.mp3",
    }
    assert handover_order(moves, [_move(a, b)]) == (b / "2.mp3", b / "3.mp3", a / "1.mp3")


def test_separate_arriving_pictures_do_not_block_an_unrelated_swap(tmp_path: Path) -> None:
    a, b, c, d = (tmp_path / name for name in "ABCD")
    moves = {
        a / "1.mp3": b / "1.mp3",
        b / "2.mp3": c / "2.mp3",
        c / "3.mp3": b / "3.mp3",
        d / "4.mp3": c / "4.mp3",
    }
    images = [_move(a, b), _move(d, c)]
    assert folder_image_holds(moves, images, {}, values={})[0] == {}


def test_a_circular_sequential_write_keeps_both_paths_before_any_departure(tmp_path: Path) -> None:
    a, b, c = (tmp_path / name for name in "ABC")
    moves = {a / "1.mp3": b / "1.mp3", b / "2.mp3": a / "2.mp3", c / "3.mp3": c / "4.mp3"}
    images = [_move(a, b), _move(b, a, "front.jpg")]
    holds, _ = folder_image_holds(moves, images, {}, values={})
    assert set(holds) == {a / "1.mp3", b / "2.mp3"}
    assert all("Use Rename" in reason for reason in holds.values())
    assert folder_image_holds(moves, images, {})[0] == {}


@pytest.mark.parametrize("name", ["cover.jpg", "poster.png", "folder.jpg", "AlbumArtSmall.jpg"])
def test_link_only_a_true_blocked_cover_and_name_the_immediate_cause(
    tmp_path: Path, name: str
) -> None:
    old, new = tmp_path / "Piers", tmp_path / "Incoming"
    a, b = old / "a.mp3", new / "b.mp3"
    moves = {a: a, b: old / b.name}
    values = {a: _tags("Coastlines"), b: _tags("Piers")}
    old.mkdir()
    a.touch()
    (old / name).touch()
    reason = "This warning may be rephrased"
    holds, notes = folder_image_holds(
        moves, (), {a: reason}, values=values, blocked_roles={a: Path(name).stem}
    )
    assert holds == {b: f"Piers waits because Coastlines can't leave Piers: {reason}."}
    assert not notes
    for other in (
        "A folder companion destination already exists: " + Path(name).stem,
        "A folder companion destination already exists: back",
    ):
        holds, notes = folder_image_holds(moves, (), {a: other}, values=values)
        assert not holds
        assert notes == (f"{name} in Piers may belong to Coastlines, whose songs are still there.",)


def test_completed_arrivals_read_new_paths_without_counting_them_as_neighbours(
    tmp_path: Path,
) -> None:
    from tests.naming_fixtures import named_library

    with named_library(tmp_path) as library:
        resident = library.song("Piers/a.mp3", title="Earlier", track=1, album="Coastlines")
        new = library.song("Piers/b.mp3", title="New", track=2, album="Piers")
        resident.with_name("cover.jpg").write_bytes(b"image")
        moves = {library.root / "Incoming/b.mp3": new}
        holds, notes = folder_image_holds(moves, (), {}, completed=True)
        assert not holds
        assert notes == (
            "cover.jpg in Piers may belong to Coastlines, whose songs are still there.",
        )
        moves[library.root / "Incoming/a.mp3"] = resident
        assert folder_image_holds(moves, (), {}, completed=True) == ({}, ())
        with pytest.raises(ValueError, match="only describe songs that moved"):
            folder_image_holds(moves, (), {resident: "held"}, completed=True)
