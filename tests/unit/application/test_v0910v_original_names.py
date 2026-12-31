"""0.9.10: the cue and checksum files that go on naming a song after a conversion replaced it."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.original_names import lists_beside


@pytest.mark.parametrize(
    ("name", "content", "names"),
    [
        ("Album.cue", 'PERFORMER "Pines"\nFILE "01 Song.wav" WAVE\n  TRACK 01 AUDIO\n', True),
        ("Album.CUE", "\ufeffFILE Song.wav WAVE\n", False),
        ("sums.md5", "0123456789abcdef0123456789abcdef *01 Song.wav\n", True),
        ("sums.md5", "0123456789abcdef0123456789abcdef  sub\\01 SONG.WAV\r\n", True),
        ("sums.sfv", "; made by hand\n01 Song.wav 0F1E2D3C\n", True),
        ("sums.ffp", "01 Song.wav:0123456789abcdef0123456789abcdef\n", True),
        ("sums.ffp", "01 Song.flac:0123456789abcdef0123456789abcdef\n", False),
        ("notes.txt", "01 Song.wav is the best one\n", None),
    ],
)
def test_a_list_names_the_songs_in_it(
    tmp_path: Path, name: str, content: str, names: bool | None
) -> None:
    (tmp_path / name).write_text(content, encoding="utf-8")

    lists = lists_beside(tmp_path)

    # Other text files are no lists of songs.
    assert (("01 song.wav" in lists[name]) if name in lists else None) is names


def test_names_in_other_encodings_are_read_and_a_missing_folder_is_no_error(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.cue").write_bytes('FILE "Café.wav" WAVE\n'.encode("cp1252"))
    (tmp_path / "b.cue").write_bytes('FILE "Café.wav" WAVE\n'.encode("utf-16"))
    assert all("café.wav" in found for found in lists_beside(tmp_path).values())
    assert len(lists_beside(tmp_path)) == 2
    assert lists_beside(tmp_path / "missing") == {}
