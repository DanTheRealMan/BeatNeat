"""Read a healthy tagless MP3 and distinguish it from a file that cannot be used."""

from pathlib import Path

import pytest

from beatneat.audio.media import read_media_embedded_front_cover

FRAME = b"\xff\xfb\x90\x64" + bytes(413)


def test_a_song_without_tags_has_no_cover(tmp_path: Path) -> None:
    song = tmp_path / "Song.mp3"
    song.write_bytes(FRAME * 200)
    assert read_media_embedded_front_cover(song) is None
    assert song.read_bytes() == FRAME * 200


def test_a_tagless_song_must_still_be_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mutagen import MutagenError
    from mutagen.mp3 import MP3

    song = tmp_path / "Song.mp3"
    song.write_bytes(FRAME * 200)

    def fail(*args, **kwargs):
        raise MutagenError(PermissionError("read failed"))

    monkeypatch.setattr(MP3, "__init__", fail)
    with pytest.raises(OSError):
        read_media_embedded_front_cover(song)


@pytest.mark.parametrize("data", [b"", b"unrecognized data", b"ID3\x08\x00\x00" + bytes(30)])
def test_unreadable_input_is_not_reported_as_a_missing_cover(tmp_path: Path, data: bytes) -> None:
    song = tmp_path / "Song.mp3"
    song.write_bytes(data)
    with pytest.raises(ValueError if data else OSError):
        read_media_embedded_front_cover(song)
    assert song.read_bytes() == data
