"""0.9.10: a removed song's line goes back into a playlist that another program saved since."""

import os
from collections.abc import Mapping
from pathlib import Path

import pytest
from tests.unit.domain.test_v0910_playlist_model import removal

from beatneat.domain.playlist_files import (
    playlist_path_key,
    put_song_back,
    rewrite_playlist,
)

MUSIC = Path(__file__).parent / "Music"
PLAYLIST = MUSIC / "Evening.m3u8"
SAVED = """#EXTM3U
#EXTINF:1,One
one.mp3
#EXTINF:2,Two
two.mp3
#EXTINF:3,Three
three.mp3
#EXTINF:4,Four
four.mp3
"""


def _put(now: str, song: str = "two.mp3", moved: Mapping[str, str | None] | None = None) -> object:
    keys = {
        playlist_path_key(MUSIC / old): None if new is None else playlist_path_key(MUSIC / new)
        for old, new in (moved or {}).items()
    }
    data = now.encode()
    put = put_song_back(
        PLAYLIST, data, SAVED.encode(), MUSIC / song, lambda key: keys.get(key, key)
    )
    if put is None:
        return None
    # The removal gives exactly the same playlist again.
    again = rewrite_playlist(PLAYLIST, put[0], {MUSIC / song: None})
    assert again is not None and again.data == data
    named = [line for line in put[0].decode().splitlines() if line and line[0] != "#"]
    if song == "two.mp3":
        assert "#EXTINF:2,Two\ntwo.mp3" in put[0].decode().replace("\r\n", "\n")
    return [name.partition(".")[0] for name in named], put[1]


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ("one.mp3\nthree.mp3\nfour.mp3\n", (["one", "two", "three", "four"], True)),
        ("#EXTM3U\r\none.mp3\r\nthree.mp3\r\n", (["one", "two", "three"], True)),
        # Another order, another song between them, and a neighbor that somebody took out.
        ("four.mp3\nthree.mp3\none.mp3\n", (["four", "three", "one", "two"], False)),
        ("one.mp3\nnew.mp3\nthree.mp3\n", (["one", "two", "new", "three"], False)),
        ("new.mp3\nthree.mp3\n", (["new", "two", "three"], False)),
        ("new.mp3\nfour.mp3\n", (["new", "two", "four"], False)),
        # Nothing can stand after a last line without its ending.
        ("one.mp3", (["two", "one"], False)),
        ("new.mp3\nhttp://example.test/radio\n", None),
        ("#EXTM3U\n", None),
    ],
)
def test_the_song_goes_between_its_neighbors_or_beside_one(now: str, expected: object) -> None:
    assert _put(now) == expected


def test_a_song_at_either_end_and_neighbors_that_beatneat_changed() -> None:
    assert _put("two.mp3\nthree.mp3\n", "one.mp3") == (["one", "two", "three"], True)
    assert _put("one.mp3\ntwo.mp3\nthree.mp3\n", "four.mp3")[0][-1] == "four"  # type: ignore[index]
    now = "first.mp3\nfour.mp3\n"
    assert _put(now, moved={"one.mp3": "first.mp3", "three.mp3": None}) == (
        ["first", "two", "four"],
        True,
    )


def _substitution(playlist: Path, data: bytes, saved: bytes) -> bytes | None:
    restore = removal(playlist, saved, MUSIC / "copy.mp3", MUSIC / "stays.mp3")
    result, changed = restore(data)
    if not changed:
        assert result == data
        return None
    return result


@pytest.mark.parametrize(
    ("saved", "now"),
    [
        ("one.mp3\ncopy.mp3\n", "x.mp3\nstays.mp3\n"),
        # Another program writes the whole path.
        ("copy.mp3\n", f"{MUSIC / 'stays.mp3'}\n"),
        (
            "copy.mp3\nstays.mp3\n",
            "stays.mp3\nstays.mp3\n# x\n",
        ),
        (
            "copy.mp3\none.mp3\nstays.mp3\n",
            "stays.mp3\nstays.mp3\n",
        ),
        ("copy.mp3\nstays.mp3\n", "stays.mp3\n"),
        # Another program added a line of the copy that stayed.
        (
            "one.mp3\ncopy.mp3\ntwo.mp3\n",
            "one.mp3\nstays.mp3\ntwo.mp3\nstays.mp3\n",
        ),
        (
            "one.mp3\ncopy.mp3\ntwo.mp3\n",
            "stays.mp3\none.mp3\nx.mp3\nstays.mp3\ntwo.mp3\n",
        ),
        ("one.mp3\ncopy.mp3\n", "stays.mp3\nx.mp3\nstays.mp3\ny.mp3\n"),
        ("copy.mp3\n", "one.mp3\n"),
        (
            "one.mp3\ncopy.mp3\ntwo.mp3\n",
            "three.mp3\nstays.mp3\nfour.mp3\n",
        ),
        (
            "x.mp3\n#EXTINF:22,KEEP B\nstays.mp3\ny.mp3\nx.mp3\n"
            "#EXTINF:22,REMOVED A\ncopy.mp3\ny.mp3\n",
            "x.mp3\n#EXTINF:22,KEEP B\nstays.mp3\ny.mp3\nx.mp3\n"
            "#EXTINF:22,REMOVED A\nstays.mp3\ny.mp3\nz.mp3\n",
        ),
        (
            "x.mp3\ncopy.mp3\ny.mp3\n",
            "x.mp3\nstays.mp3\ny.mp3\nx.mp3\nstays.mp3\ny.mp3\n",
        ),
        (
            "#EXTINF:22,REMOVED A\ncopy.mp3\n",
            "#EXTINF:22,KEEP B\nstays.mp3\n",
        ),
    ],
)
def test_only_the_recorded_version_can_return_the_removed_copy(saved: str, now: str) -> None:
    again = _substitution(PLAYLIST, now.encode(), saved.encode())
    assert again is None


@pytest.mark.parametrize("marker", ["path", "before", "after", "both", "song", "same"])
def test_swapped_blocks_cannot_give_the_original_line_to_the_restored_song(marker: str) -> None:
    def block(title: str, path: str) -> str:
        before = f"#EXTINF:10,{title} X\n" if marker in {"before", "both"} else ""
        after = f"#EXTGRP:{title}\n" if marker == "after" else ""
        x = title if marker == "song" else "x"
        return f"{before}{x}.mp3\n{path}\n{after}y.mp3\n"

    keep = block("First", str(MUSIC / "stays.mp3") if marker in {"path", "both"} else "stays.mp3")
    saved = keep + block("Second", "copy.mp3")
    swapped = block("Second", "stays.mp3") + keep + "# saved elsewhere\n"
    assert _substitution(PLAYLIST, swapped.encode(), saved.encode()) is None


@pytest.mark.parametrize("other", [str(MUSIC / "stays.mp3"), "./stays.mp3", "sub/../stays.mp3"])
@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("copies", [1, 2])
def test_spelling_cannot_break_a_tie_between_equivalent_blocks(
    other: str, first: bool, copies: int
) -> None:
    saved = b"x.mp3\ncopy.mp3\ny.mp3\n" * copies
    written = saved.replace(b"copy.mp3", b"stays.mp3")
    edited = f"x.mp3\n{other}\ny.mp3\n".encode()
    now = edited + written if first else written + edited
    assert _substitution(PLAYLIST, now, saved) is None


def test_equivalent_blocks_of_both_copies_are_ambiguous_even_in_saved_order() -> None:
    saved = b"x.mp3\n./stays.mp3\ny.mp3\nx.mp3\ncopy.mp3\ny.mp3\n"
    now = saved.replace(b"copy.mp3", b"stays.mp3") + b"# edited\n"
    assert _substitution(PLAYLIST, now, saved) is None


def test_each_line_gets_its_own_spelling_back() -> None:
    saved = b"copy.mp3\nx.mp3\nsub/../copy.mp3\n"
    now = b"stays.mp3\nx.mp3\nstays.mp3\n# kept\n"
    assert _substitution(PLAYLIST, now, saved) is None
    assert _substitution(PLAYLIST, now.removesuffix(b"# kept\n"), saved) == saved


@pytest.mark.parametrize(
    "extra",
    [
        "./stays.mp3",
        "sub\\..\\stays.mp3",
        "stays.mp3",
        "%73tays.mp3",
        pytest.param(
            "STAYS.MP3",
            marks=pytest.mark.skipif(
                os.path.normcase("A") == "A", reason="another file where letter case counts"
            ),
        ),
    ],
)
@pytest.mark.parametrize("codec", ["utf-8-sig", "utf-16"])
def test_one_bad_place_leaves_every_line_alone(extra: str, codec: str) -> None:
    saved = b"copy.mp3\nx.mp3\ncopy.mp3\ny.mp3\n"
    written = "stays.mp3\nx.mp3\nstays.mp3\ny.mp3\n"
    for now in (
        "z.mp3\n" + written,
        written.replace("y.mp3", "z.mp3"),
        written + f"#EXTINF:3,Added\n{extra}\n",
        written + (MUSIC / "stays.mp3").as_uri().replace("stays", "%73tays"),
    ):
        assert _substitution(PLAYLIST.with_suffix(".m3u"), now.encode(codec), saved) is None


def test_an_outside_change_of_spelling_and_encoding_stays() -> None:
    now = f"#EXTM3U\r\n{MUSIC / 'x.mp3'}\n./stays.mp3\r\nsub\\..\\y.mp3\nz.mp3"
    restored = _substitution(
        PLAYLIST.with_suffix(".m3u"),
        now.encode("utf-16"),
        b"x.mp3\ncopy.mp3\ny.mp3\n",
    )
    assert restored is None


def test_an_extra_copy_with_the_wrong_neighbor_label_is_not_ours() -> None:
    saved = b"#EXTINF:1,First\nx.mp3\ncopy.mp3\ny.mp3\n"
    now = b"#EXTINF:1,Second\nx.mp3\nstays.mp3\ny.mp3\nstays.mp3\n"
    again = _substitution(PLAYLIST, now, saved)
    assert again is None
