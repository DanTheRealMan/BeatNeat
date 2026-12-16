"""Staged lyrics-only writes preserve the audio and every other tag."""

from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, SYLT, TIT2, TXXX, USLT
from mutagen.mp4 import MP4
from mutagen.oggvorbis import OggVorbis

from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values, stage_id3_copy
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.synthetic_media import mpeg_frames, write_flac, write_m4a, write_ogg_vorbis
from beatneat.audio.tag_preservation import capture

LYRICS = "A small lantern in the snow\nAnd on we go ♫"


def _source(path: Path) -> tuple[Any, str]:
    if path.suffix == ".mp3":
        tags = ID3()
        tags.add(TIT2(encoding=3, text=["First title", "Another title"]))
        tags.add(TXXX(encoding=3, desc="OTHER", text=["Keep this"]))
        tags.save(path)
        with path.open("ab") as stream:
            stream.write(mpeg_frames(layer=3))
        return ID3, "USLT:LRCLIB:und"
    if path.suffix == ".m4a":
        write_m4a(path, title="A title")
        return MP4, "©lyr"
    comments = {"TITLE": "A title", "ALBUMARTIST": "Another act", "REPLAYGAIN_TRACK_GAIN": "-2 dB"}
    if path.suffix == ".flac":
        write_flac(path, comments=comments)
        return FLAC, "LYRICS"
    write_ogg_vorbis(path, comments=comments)
    return OggVorbis, "LYRICS"


def _values() -> ManagedID3Values:
    return ManagedID3Values(
        title="Ignored title",
        artist="Ignored artist",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        lyrics=LYRICS,
    )


@pytest.mark.parametrize("suffix", [".mp3", ".flac", ".ogg", ".m4a"])
def test_staged_lyrics_preserve_audio_and_every_existing_tag(tmp_path: Path, suffix: str) -> None:
    source = tmp_path / f"song{suffix}"
    staged = tmp_path / f"staged{suffix}"
    reader, key = _source(source)
    before = source.read_bytes()
    snapshot = capture(source)

    stage_id3_copy(source, staged, _values())

    assert source.read_bytes() == before
    assert media_audio_payload_digest(source) == media_audio_payload_digest(staged)
    tags = reader(staged)
    stored = tags[key].text if suffix == ".mp3" else tags[key][0]
    assert stored == LYRICS
    written_unmanaged = {
        key: value
        for key, value in capture(staged).values_by_key().items()
        if key not in {item.key for item in capture(staged).items if item.field == "lyrics"}
    }
    assert written_unmanaged == snapshot.values_by_key()


@pytest.mark.parametrize("suffix", [".mp3", ".flac", ".ogg", ".m4a"])
def test_staging_refuses_existing_lyrics_even_under_another_tag_name(
    tmp_path: Path, suffix: str
) -> None:
    source = tmp_path / f"song{suffix}"
    staged = tmp_path / f"staged{suffix}"
    reader, _key = _source(source)
    tags: Any = reader(source)
    if suffix == ".mp3":
        tags.add(SYLT(encoding=1, lang="fra", format=2, type=1, desc="", text=[("Existing", 100)]))
        tags.save(source)
    elif suffix == ".m4a":
        tags["----:com.apple.iTunes:UNSYNCED LYRICS"] = [b"Existing"]
        tags.save()
    else:
        tags["SYNCEDLYRICS"] = ["[00:05.12]Existing"]
        tags.save()
    before = source.read_bytes()

    with pytest.raises(ID3WriteError, match="already contain lyrics"):
        stage_id3_copy(source, staged, _values())

    assert source.read_bytes() == before
    assert not staged.exists()


def test_write_fills_an_existing_empty_id3_lyrics_frame(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    _source(source)
    tags = ID3(source)
    tags.add(USLT(encoding=1, lang="und", desc="LRCLIB", text=""))
    tags.save(source)
    staged = tmp_path / "staged.mp3"

    stage_id3_copy(source, staged, _values())

    assert ID3(staged)["USLT:LRCLIB:und"].text == LYRICS


def test_write_preserves_legacy_id3v1_even_when_it_differs_from_id3v2(tmp_path: Path) -> None:
    source = tmp_path / "song.mp3"
    _source(source)
    legacy = (
        b"TAG"
        + b"Old title".ljust(30)
        + b"Old artist".ljust(30)
        + b"Old album".ljust(30)
        + b"1998"
        + b"Old comment".ljust(30)
        + b"\x01"
    )
    with source.open("ab") as stream:
        stream.write(legacy)
    staged = tmp_path / "staged.mp3"

    stage_id3_copy(source, staged, _values())

    assert staged.read_bytes().endswith(legacy)
    assert ID3(staged)["USLT:LRCLIB:und"].text == LYRICS
