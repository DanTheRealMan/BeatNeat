"""0.9.11: a playlist file in a new order. Every line, its encoding and its line endings stay."""

from __future__ import annotations

import random
from codecs import BOM_UTF8, BOM_UTF16_LE
from pathlib import Path

import pytest

from beatneat.domain.playlist_files import (
    PlaylistFormatError,
    local_playlist_entries,
    playlist_entry_lines,
    reorder_playlist,
)

M3U8, M3U = Path("C:/Music/Drive.m3u8").absolute(), Path("C:/Music/Drive.m3u").absolute()


def test_a_songs_own_lines_move_with_it_and_the_files_lines_stay() -> None:
    data = (
        b"#EXTM3U\r\n#PLAYLIST:Drive\r\n# made by hand\r\n"
        b"#EXTINF:10,One\r\nA/one.mp3\r\n"
        b"\r\n# side two\r\n#EXTINF:20,Two\r\n#EXTVLCOPT:start-time=3\r\nB/two.mp3\r\n"
        b"C/three.mp3\r\n# the end\r\n"
    )
    lines = playlist_entry_lines(M3U8, data)
    assert lines == ((5, "A/one.mp3"), (10, "B/two.mp3"), (11, "C/three.mp3"))
    assert [row.line for row in local_playlist_entries(M3U8, data)[1]] == [5, 10, 11]
    assert reorder_playlist(M3U8, data, (10, 11, 5)) == (
        b"#EXTM3U\r\n#PLAYLIST:Drive\r\n# made by hand\r\n"
        b"\r\n# side two\r\n#EXTINF:20,Two\r\n#EXTVLCOPT:start-time=3\r\nB/two.mp3\r\n"
        b"C/three.mp3\r\n#EXTINF:10,One\r\nA/one.mp3\r\n# the end\r\n"
    )
    assert reorder_playlist(M3U8, data, (5, 10, 11)) == data


def test_entry_directives_never_become_another_songs_options() -> None:
    head = b"#EXTM3U\n#PLAYLIST:Set\n"
    first = b"#EXTINF:10,Intro\n#EXTVLCOPT:start-time=0\n#EXTART:Band\nset.mp3\n"
    second = b"#EXTINF:10,Encore\n#EXTVLCOPT:stop-time=20\nset.mp3\n"
    assert reorder_playlist(M3U8, head + first + second, (9, 6)) == head + second + first
    assert reorder_playlist(M3U8, head + first + second, (9,)) == head + second


def test_a_repeat_leaves_with_its_own_lines_and_a_plain_comment_stays() -> None:
    data = b"#EXTM3U\n#EXTINF:1,A\na.mp3\nb.mp3\n# from here on slow\n#EXTINF:1,A\na.mp3\nc.mp3\n"
    assert reorder_playlist(M3U8, data, (3, 4, 8)) == (
        b"#EXTM3U\n#EXTINF:1,A\na.mp3\nb.mp3\n# from here on slow\nc.mp3\n"
    )
    assert reorder_playlist(M3U8, data, (4, 7, 8)) == (
        b"#EXTM3U\nb.mp3\n# from here on slow\n#EXTINF:1,A\na.mp3\nc.mp3\n"
    )


@pytest.mark.parametrize(
    "header", [b"#EXTLIBRARY:id=42\n", b"#EXTALB:Harbour\n#EXTART:The Lanterns\n", b"# mine\n"]
)
def test_the_playlists_own_lines_stay_at_the_top(header: bytes) -> None:
    """Also when the first of two equal songs goes, and when a program wrote them that BeatNeat
    does not know."""

    top = b"#EXTM3U\n" + header
    data = top + b"  #EXTINF:2,B\nb.mp3\nb.mp3\nc.mp3\n"
    first, second, third = [number for number, _text in playlist_entry_lines(M3U8, data)]
    assert reorder_playlist(M3U8, data, (second, third)) == top + b"b.mp3\nc.mp3\n"
    assert reorder_playlist(M3U8, data, (third, second, first)) == (
        top + b"c.mp3\nb.mp3\n  #EXTINF:2,B\nb.mp3\n"
    )


def test_an_album_named_before_each_song_moves_with_its_song() -> None:
    one, two = b"#EXTALB:One\n#EXTINF:1,A\na.mp3\n", b"#EXTINF:1,B\n#EXTALB:Two\nb.mp3\n"
    assert reorder_playlist(M3U8, b"#EXTM3U\n" + one + two, (7, 4)) == b"#EXTM3U\n" + two + one
    assert reorder_playlist(M3U8, b"#EXTM3U\n" + one + two, (7,)) == b"#EXTM3U\n" + two


@pytest.mark.parametrize(
    ("data", "order", "expected"),
    [
        (b"a.mp3\r\nb.mp3\nc.mp3", (3, 1, 2), b"c.mp3\na.mp3\r\nb.mp3"),
        (b"a.mp3\nb.mp3\n# end", (2, 1), b"b.mp3\na.mp3\n# end"),
        (b"a.mp3\nb.mp3\na.mp3", (2, 1), b"b.mp3\na.mp3\n"),
        (b"a.mp3\rb.mp3\r", (2, 1), b"b.mp3\ra.mp3\r"),
    ],
)
def test_the_last_line_can_lack_its_ending(
    data: bytes, order: tuple[int, ...], expected: bytes
) -> None:
    assert reorder_playlist(M3U8, data, order) == expected


def test_the_encoding_and_its_mark_stay() -> None:
    text = "#EXTM3U\nBjörk/Jóga.mp3\nZoë/One.mp3\n"
    turned = "#EXTM3U\nZoë/One.mp3\nBjörk/Jóga.mp3\n"
    for path, mark, encoding in (
        (M3U8, b"", "utf-8"),
        (M3U8, BOM_UTF8, "utf-8"),
        (M3U, BOM_UTF16_LE, "utf-16-le"),
        (M3U, b"", "cp1252"),
    ):
        data = mark + text.encode(encoding)
        assert reorder_playlist(path, data, (3, 2)) == mark + turned.encode(encoding)


def test_what_it_cannot_do_it_refuses() -> None:
    data = b"#EXTM3U\na.mp3\nb.mp3\n"
    for order in ((2, 2), (1, 2), (2, 9)):
        with pytest.raises(PlaylistFormatError, match="does not match"):
            reorder_playlist(M3U8, data, order)
    with pytest.raises(PlaylistFormatError, match="HLS"):
        reorder_playlist(M3U8, b"#EXT-X-VERSION:3\na.ts\nb.ts\n", (3, 2))
    with pytest.raises(PlaylistFormatError, match="encoding"):
        reorder_playlist(M3U8, b"\xff\n", (1,))
    # In the letters of Windows it is another name than in UTF-8, and nothing says which it is.
    with pytest.raises(PlaylistFormatError, match="M3U8"):
        reorder_playlist(M3U, "Ã©.mp3\nö.mp3\n".encode("cp1252"), (1,))


def test_any_order_of_any_file_keeps_every_line() -> None:
    chance = random.Random(11)
    for _ in range(300):
        lines = []
        for _line in range(chance.randint(1, 14)):
            text = chance.choice(["", "#x", "#EXTM3U", "#EXTINF:1,x", "s.mp3", " t.mp3", "u.mp3"])
            lines.append(text + chance.choice(["\n", "\r\n"]))
        data = "".join(lines).rstrip("\r\n" if chance.random() < 0.5 else "").encode()
        entries = dict(playlist_entry_lines(M3U8, data))
        order = list(entries)
        chance.shuffle(order)
        result = reorder_playlist(M3U8, data, order)
        assert [text for _n, text in playlist_entry_lines(M3U8, result)] == [
            entries[number] for number in order
        ]
        assert sorted(result.splitlines()) == sorted(data.splitlines())
        kept = order[: chance.randint(0, len(order))]
        left = reorder_playlist(M3U8, data, kept)
        assert [text for _n, text in playlist_entry_lines(M3U8, left)] == [
            entries[number] for number in kept
        ]
        assert left.count(b"#x") == data.count(b"#x")
