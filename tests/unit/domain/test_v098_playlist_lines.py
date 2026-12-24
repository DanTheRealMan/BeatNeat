"""0.9.8: change single playlist lines, and put them back, keeping every other byte."""

from codecs import BOM_UTF8, BOM_UTF16_LE
from pathlib import Path

import pytest

from beatneat.domain.playlist_files import (
    PlaylistEntryChange,
    PlaylistFormatError,
    replace_playlist_lines,
    split_playlist_lines,
)

PLAYLIST = Path("Lists") / "Morning.m3u8"
BEFORE = BOM_UTF8 + (
    b"#EXTM3U\r\n#EXTINF:12,The Alders - Sea\r\n../Rip/a.mp3\r\nD:/Music/b.mp3\r\n../Rip/c.mp3"
)
A = PlaylistEntryChange(3, "../Rip/a.mp3", "../The Alders/Café/a.mp3")
B = PlaylistEntryChange(4, "D:/Music/b.mp3", "D:/Music/The Alders/b.mp3")


def _text(data: bytes) -> str:
    return data.removeprefix(BOM_UTF8).decode()


def test_one_line_changes_and_every_other_byte_stays() -> None:
    changed = replace_playlist_lines(PLAYLIST, BEFORE, {3: ((A.before,), A.after or "")})
    assert changed.startswith(BOM_UTF8)
    assert _text(changed) == _text(BEFORE).replace("../Rip/a.mp3", "../The Alders/Café/a.mp3")
    with pytest.raises(PlaylistFormatError):
        replace_playlist_lines(PLAYLIST, BEFORE, {3: (("../Rip/other.mp3",), "x.mp3")})
    with pytest.raises(PlaylistFormatError):
        replace_playlist_lines(PLAYLIST, BEFORE, {9: ((A.before,), "x.mp3")})


def test_each_group_gets_only_its_own_lines_one_version_at_a_time() -> None:
    groups = iter([{3: (A.before, A.after or "")}, {4: (B.before, B.after or "")}])
    versions = split_playlist_lines(PLAYLIST, BEFORE, groups)
    first = next(versions)
    # The next group is not read before the first version is taken.
    assert next(groups) == {4: (B.before, B.after or "")}
    assert first == replace_playlist_lines(PLAYLIST, BEFORE, {3: ((A.before,), A.after or "")})
    second = split_playlist_lines(PLAYLIST, BEFORE, [{4: (B.before, B.after or "")}])
    assert list(second) == [
        replace_playlist_lines(PLAYLIST, BEFORE, {4: ((B.before,), B.after or "")})
    ]
    with pytest.raises(PlaylistFormatError):
        list(split_playlist_lines(PLAYLIST, BEFORE, [{4: (A.before, "x.mp3")}]))


@pytest.mark.parametrize("bom,encoding", [(BOM_UTF16_LE, "utf-16-le"), (b"", "cp1252")])
def test_other_encodings_keep_their_bytes(bom: bytes, encoding: str) -> None:
    m3u = PLAYLIST.with_suffix(".m3u")
    data = bom + "#EXTINF:5,Ça va\r../Rip/a.mp3\r".encode(encoding)
    changed = replace_playlist_lines(m3u, data, {2: (("../Rip/a.mp3",), "../Été/a.mp3")})
    assert changed == bom + "#EXTINF:5,Ça va\r../Été/a.mp3\r".encode(encoding)
    (split,) = split_playlist_lines(m3u, data, [{2: ("../Rip/a.mp3", "../Été/a.mp3")}])
    assert split == changed
