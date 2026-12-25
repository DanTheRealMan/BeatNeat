"""0.9.9: many playlists are compared with one prepared set of changed files."""

import os
from pathlib import Path

import pytest

from beatneat.domain.playlist_files import (
    PlaylistChanges,
    PlaylistFormatError,
    rewrite_playlist,
)

ROOT = Path("C:/Music") if os.name == "nt" else Path("/music")
PLAYLIST = ROOT / "Lists" / "Mix.m3u8"
CHANGES = {
    ROOT / "Band" / "Song One.mp3": ROOT / "Band" / "First.mp3",
    ROOT / "Band" / "Größe Ä.mp3": ROOT / "Band" / "Size.mp3",
    ROOT / "R.E.V." / "End.": ROOT / "R.E.V." / "Finish.mp3",
    ROOT / "Lists" / "Here.mp3": ROOT / "Lists" / "There.mp3",
}
# Every way an entry can be spelled that names one of these, or nearly does.
LINES = [
    "../Band/Song One.mp3",
    "..\\Band\\Song One.mp3",
    "../BAND/SONG ONE.MP3",
    "../Band/größe ä.MP3",
    "../Band/./Song One.mp3",
    "../Band/x/../Song One.mp3",
    "../Band/Song One.mp3/",
    "../Band/Song One.mp3/.",
    "../Band/Song One.mp3/x/..",
    "../Band//Song One.mp3",
    "../R.E.V./End.",
    "../R.E.V./End",
    "Here.mp3",
    "./Here.mp3",
    ".\\Here.mp3",
    "../Lists/Here.mp3",
    "Here.mp3 ",
    " Here.mp3",
    "C:/Music/Band/Song One.mp3",
    "C:Here.mp3",
    "c:\\music\\band\\song one.mp3",
    "/music/Band/Song One.mp3",
    "\\Music\\Band\\Song One.mp3",
    "\\\\server\\share\\Song One.mp3",
    "//server/share/Song One.mp3",
    "\\\\server\\share\\Other.mp3",
    "\\\\?\\C:\\Music\\Band\\Song One.mp3",
    "file:///C:/Music/Band/Song%20One.mp3",
    "FILE:///music/Band/Song%20One.mp3",
    "file:///C:/Music/Band/Other.mp3",
    "https://example.test/Song One.mp3",
    "Here.mp3:stream",
    "Else/Song Two.mp3",
    "..",
    ".",
]


def _result(line: str, changes: object, *, report: bool) -> object:
    data = f"#EXTM3U\n#EXTINF:1,A\n{line}\n../Else/Other.mp3\n".encode()
    try:
        return rewrite_playlist(PLAYLIST, data, changes, report_unsupported=report)  # type: ignore[arg-type]
    except PlaylistFormatError as exc:
        return str(exc)


@pytest.mark.parametrize("report", [False, True])
def test_the_quick_look_at_a_file_name_never_changes_what_is_found(
    monkeypatch: pytest.MonkeyPatch, report: bool
) -> None:
    prepared = PlaylistChanges(CHANGES)
    quick = [_result(line, prepared, report=report) for line in LINES]
    assert quick == [_result(line, CHANGES, report=report) for line in LINES]
    monkeypatch.setattr(PlaylistChanges, "may_name_one", lambda self, line: True)
    assert quick == [_result(line, CHANGES, report=report) for line in LINES]
    assert quick[0] is not None and quick[LINES.index("Else/Song Two.mp3")] is None


def test_a_removed_files_directives_stay_with_the_entry_they_belong_to() -> None:
    data = b"#EXTINF:1,Else\n../Else/Other.mp3\n#EXTINF:2,Here\nHere.mp3\n"
    rewrite = rewrite_playlist(PLAYLIST, data, {ROOT / "Lists" / "Here.mp3": None})
    assert rewrite is not None and rewrite.data == b"#EXTINF:1,Else\n../Else/Other.mp3\n"


def test_prepared_changes_are_the_same_mapping() -> None:
    prepared = PlaylistChanges.of(CHANGES)
    assert PlaylistChanges.of(prepared) is prepared
    assert dict(prepared) == CHANGES and len(prepared) == len(CHANGES)
