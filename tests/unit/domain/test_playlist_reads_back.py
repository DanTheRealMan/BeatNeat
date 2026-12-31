"""A changed playlist still names the songs it was meant to name, read the way BeatNeat reads any
playlist: made-up names, and no file is needed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from beatneat.domain import playlist_files
from beatneat.domain.playlist_files import (
    PlaylistEntryChange,
    PlaylistFormatError,
    PlaylistRewrite,
    local_playlist_entries,
    playlist_entry_matches_change,
    relocate_playlist,
    replace_playlist_lines,
    require_changed_playlist,
    require_playlist_songs,
    rewrite_playlist,
)

ONLY_WINDOWS = pytest.mark.skipif(os.name != "nt", reason="A path that only Windows has.")


@pytest.fixture(autouse=True)
def western_letters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playlist_files.locale, "getencoding", lambda: "cp1252")


def _change(playlist: Path, data: bytes, old: str, new: str | None) -> PlaylistRewrite:
    folder = playlist.parent
    changes = {folder / old: None if new is None else folder / new}
    rewrite = rewrite_playlist(playlist, data, changes, report_unsupported=True)
    if rewrite is None:
        raise AssertionError("The playlist names the changed file.")
    return rewrite


def _songs(playlist: Path, data: bytes) -> list[Path | None]:
    return [entry.path for entry in local_playlist_entries(playlist, data)[1]]


@pytest.mark.parametrize("name", ["#rock.mp3", " #rock.mp3", "\u3000#rock.mp3"])
def test_a_new_name_never_reads_as_a_comment(tmp_path: Path, name: str) -> None:
    playlist = tmp_path / "list.m3u8"
    data = b"#EXTINF:3,One\r\na.mp3\r\nb.mp3\r\n"
    rewrite = _change(playlist, data, "a.mp3", name)
    assert _songs(playlist, rewrite.data) == [tmp_path / name, tmp_path / "b.mp3"]
    [entry] = rewrite.entries
    assert playlist_entry_matches_change(playlist, entry, tmp_path / "a.mp3", tmp_path / name)
    # A later change finds the song, and an Undo gives back every byte.
    assert _change(playlist, rewrite.data, name, None).data == b"b.mp3\r\n"
    back = {entry.line: ((entry.after or "",), entry.before)}
    assert replace_playlist_lines(playlist, rewrite.data, back) == data


def test_a_name_an_earlier_version_hid_is_found_by_the_next_change(tmp_path: Path) -> None:
    playlist = tmp_path / "list.m3u8"
    hidden = b"#EXTINF:3,One\n #rock.mp3\n # a note\nb.mp3\n"
    moved = _change(playlist, hidden, " #rock.mp3", " #roll.mp3")
    assert _songs(playlist, moved.data) == [tmp_path / " #roll.mp3", tmp_path / "b.mp3"]
    assert _change(playlist, hidden, " #rock.mp3", None).data == b" # a note\nb.mp3\n"


@pytest.mark.parametrize("between", ["", "   \r\n", "  # a note\r\n", "\t\r\n# a note\r\n"])
@pytest.mark.parametrize("indent", ["", "  "])
def test_a_removed_song_takes_its_own_lines_along(
    tmp_path: Path, between: str, indent: str
) -> None:
    playlist = tmp_path / "list.m3u8"
    data = f"#EXTM3U\r\n{indent}#EXTINF:12,One\r\n{between}a.mp3\r\n#EXTINF:9,Two\r\nb.mp3\r\n"
    kept = f"#EXTM3U\r\n{between}#EXTINF:9,Two\r\nb.mp3\r\n"
    assert _change(playlist, data.encode(), "a.mp3", None).data == kept.encode()


def test_an_m3u_that_would_be_read_in_other_letters_is_not_proposed(tmp_path: Path) -> None:
    playlist = tmp_path / "list.m3u"
    data = "#EXTINF:1,x\r\nÃ©.mp3\r\nö.mp3\r\n".encode("cp1252")
    assert _songs(playlist, data) == [tmp_path / "Ã©.mp3", tmp_path / "ö.mp3"]
    for new in (None, "o.mp3"):  # what is left reads as UTF-8, and there it is é.mp3
        with pytest.raises(PlaylistFormatError, match="M3U8"):
            _change(playlist, data, "ö.mp3", new)
    # Away from Windows a plain file takes no such letter at all.
    with pytest.raises(PlaylistFormatError, match="M3U8" if os.name == "nt" else "encoding"):
        _change(playlist, b"a.mp3\r\n", "a.mp3", "Ã©.mp3")
    # The proof of an earlier change still gets the bytes that were written then.
    earlier = rewrite_playlist(playlist, data, {tmp_path / "ö.mp3": None})
    assert earlier is not None and earlier.data == "#EXTINF:1,x\r\nÃ©.mp3\r\n".encode("cp1252")
    # Another letter that UTF-8 does not have keeps the file readable, and so does M3U8.
    assert _change(playlist, data + b"\xfc.mp3\r\n", "ö.mp3", None).data.endswith(b"\xfc.mp3\r\n")
    named = playlist.with_suffix(".m3u8")
    assert _songs(named, _change(named, b"a.mp3\n", "a.mp3", "Ã©.mp3").data) == [
        tmp_path / "Ã©.mp3"
    ]
    # Only a title changes its letters: no song is lost.
    title = "#EXTINF:1,Ã©\r\na.mp3\r\nö.mp3\r\n".encode("cp1252")
    assert _songs(playlist, _change(playlist, title, "ö.mp3", None).data) == [tmp_path / "a.mp3"]


def test_a_name_that_reads_as_an_address_is_not_proposed(tmp_path: Path) -> None:
    with pytest.raises(PlaylistFormatError, match="one playlist line"):
        _change(tmp_path / "list.m3u8", b"a.mp3\n", "a.mp3", "ab:c.mp3")


def test_a_first_name_that_begins_like_a_byte_order_mark_is_not_proposed(tmp_path: Path) -> None:
    with pytest.raises(PlaylistFormatError, match="read again"):
        _change(tmp_path / "list.m3u8", b"a.mp3\n", "a.mp3", "\ufeffa.mp3")


def test_what_is_written_must_hold_every_song_at_its_place(tmp_path: Path) -> None:
    playlist = tmp_path / "list.m3u8"
    data = b"#EXTM3U\na.mp3\n # note\nb.mp3\nc.mp3\n"
    entries = (PlaylistEntryChange(2, "a.mp3", None), PlaylistEntryChange(4, "b.mp3", "x.mp3"))
    require_changed_playlist(playlist, data, b"#EXTM3U\n # note\nx.mp3\nc.mp3\n", entries)
    for wrong in (b"x.mp3\n", b"c.mp3\nx.mp3\n", b"x.mp3\nc.mp3\nc.mp3\n", data, b"\xff"):
        with pytest.raises(PlaylistFormatError):
            require_changed_playlist(playlist, data, wrong, entries)
    for entry in (PlaylistEntryChange(2, "b.mp3", None), PlaylistEntryChange(9, "a.mp3", None)):
        with pytest.raises(PlaylistFormatError, match="no longer"):
            require_changed_playlist(playlist, data, data, (entry,))
    require_playlist_songs(playlist, b"#EXTM3U\n\n", ())


def test_a_list_that_moves_with_its_folder_finds_every_song(tmp_path: Path) -> None:
    old, new = tmp_path / "Old", tmp_path / "New"
    source, target = old / "Disc 1" / "x.m3u8", new / "Disc 1" / "x.m3u8"
    inside, beside = old / "Disc 1" / "t.mp3", old / "Disc 2" / "u.mp3"
    lines = [
        "t.mp3",
        "../Disc 2/u.mp3",
        "../../Old/Disc 1/t.mp3",
        "./../../Old/Disc 2/u.mp3",
        str(inside),
        "../../Other/v.mp3",
        "https://radio.example/live",
        "#../../Old/t.mp3",
    ]
    data = "\r\n".join(lines).encode()
    before = [inside, beside, inside, beside, inside, tmp_path / "Other" / "v.mp3", None]
    assert _songs(source, data) == before
    moved = relocate_playlist(source, data, target, folder=old)
    now = [new / song.relative_to(old) if song in {inside, beside} else song for song in before]
    assert _songs(target, moved) == now
    kept = moved.decode().split("\r\n")
    # What finds its song from the new place stays as written.
    assert [kept[place] for place in (0, 1, 5, 6, 7)] == [lines[place] for place in (0, 1, 5, 6, 7)]


@ONLY_WINDOWS
def test_a_way_from_the_drive_moves_with_the_folder(tmp_path: Path) -> None:
    old, new = tmp_path / "Old", tmp_path / "New"
    root = str(tmp_path).removeprefix(tmp_path.drive)
    data = f"{root}\\Old\\t.mp3\n{root}\\v.mp3\n".encode()
    moved = relocate_playlist(old / "x.m3u8", data, new / "x.m3u8", folder=old)
    assert _songs(new / "x.m3u8", moved) == [new / "t.mp3", tmp_path / "v.mp3"]


def test_a_moved_m3u_is_read_in_the_same_letters(tmp_path: Path) -> None:
    old, new = tmp_path / "ö", tmp_path / "o"
    data = f"Ã©.mp3\r\n{old / 't.mp3'}\r\n".encode("cp1252")
    with pytest.raises(PlaylistFormatError, match="M3U8"):
        relocate_playlist(old / "x.m3u", data, new / "x.m3u", folder=old)
