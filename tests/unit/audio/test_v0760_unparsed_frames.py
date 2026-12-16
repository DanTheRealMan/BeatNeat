"""v0.7.60: a frame no reader can parse is written back byte for byte, not refused.

Example: "Al Dimeola - Beyond The Mirage.mp3" (ID3v2.3) holds a TOPE
(original artist) frame and a TENC (encoded by, flags 0x4000) frame that contain only their
encoding byte, and a WXXX (user URL) frame with an empty description and no URL. Mutagen drops
such frames as junk when it reads a tag, so every save dropped them, and the 0.7.54 tag
preservation invariant refused every write of the file ("TOPE (ID3) (a frame no reader can parse
would be dropped)"). The writer now hands each such frame back to Mutagen as an unknown frame,
which a save of the same ID3 version writes verbatim. Synthetic fixtures with the real
frames' exact bytes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3

import beatneat.audio.id3_writer as id3_writer_module
from beatneat.application.write_readiness import identity_write_refusal
from beatneat.audio import tag_preservation
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ManagedID3Values,
    read_id3v2_tag_bytes,
    rehearse_id3_write,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import write_mp2
from beatneat.audio.tag_preservation import TagPreservationError, capture

# The three frames as the production file stores them (ID3v2.3: big-endian sizes).
TOPE = bytes.fromhex("544f504500000001000000")
TENC = bytes.fromhex("54454e4300000001400000")
WXXX = bytes.fromhex("575858580000000200000000")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de")


def _synchsafe(size: int) -> bytes:
    return bytes(((size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F))


def _with_frames(path: Path, *raw_frames: bytes, version: int = 3) -> Path:
    """Insert ``raw_frames`` right after the tag header (sizes kept consistent)."""

    data = bytearray(path.read_bytes())
    assert data[:3] == b"ID3"
    if version == 4:
        tags: Any = ID3(path)
        tags.save(path, v2_version=4)
        data = bytearray(path.read_bytes())
    size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
    inserted = b"".join(raw_frames)
    data[10:10] = inserted
    data[6:10] = _synchsafe(size + len(inserted))
    path.write_bytes(bytes(data))
    return path


def _source(tmp_path: Path, *raw_frames: bytes, version: int = 3) -> Path:
    path = write_mp2(
        tmp_path / "Al Dimeola - Beyond The Mirage.mp3",
        layer=3,
        tags={"title": "Beyond the Mirage", "artist": "Al Dimeola", "album": "House Of Blues"},
    )
    return _with_frames(path, *raw_frames, version=version)


def _values(path: Path, **changes: Any) -> ManagedID3Values:
    metadata = inspect_media(path).metadata
    fields: dict[str, Any] = {
        "title": metadata.title,
        "artist": "; ".join(metadata.artists) or None,
        "album_artist": metadata.album_artist,
        "album": metadata.album,
        "track_number": metadata.track_number,
        "track_total": metadata.track_total,
        "disc_number": metadata.disc_number,
        "disc_total": metadata.disc_total,
        "date": metadata.date,
        "genre": metadata.genre,
        "composer": None,
        "producer": None,
        "publisher": None,
    }
    fields.update(changes)
    return ManagedID3Values(**fields)


def _stored_frames(path: Path) -> list[bytes]:
    data = read_id3v2_tag_bytes(path)
    assert data
    return [raw for _frame_id, raw in tag_preservation.unparsed_id3_frames(data)]


def test_the_production_frames_are_found_with_their_exact_bytes(tmp_path: Path) -> None:
    source = _source(tmp_path, TOPE, TENC, WXXX)
    data = read_id3v2_tag_bytes(source)
    assert data is not None

    assert tag_preservation.unparsed_id3_frames(data) == (
        ("TOPE", TOPE),
        ("TENC", TENC),
        ("WXXX", WXXX),
    )
    assert [item.key for item in capture(source).unreadable] == ["ID3:TOPE", "ID3:TENC", "ID3:WXXX"]


def test_a_tag_write_keeps_every_unparsed_frame_byte_for_byte(tmp_path: Path) -> None:
    source = _source(tmp_path, TOPE, TENC, WXXX)
    original = source.read_bytes()
    staged = tmp_path / ".staged.stage.mp3"

    stage_id3_copy(source, staged, _values(source, artist="Al Di Meola"))

    assert _stored_frames(staged) == [TOPE, TENC, WXXX]
    written = inspect_media(staged).metadata
    assert written.artists == ("Al Di Meola",) and written.title == "Beyond the Mirage"
    assert ID3(staged).version == (2, 3, 0)
    assert source.read_bytes() == original


def test_the_rehearsal_and_the_preview_no_longer_refuse_the_file(tmp_path: Path) -> None:
    source = _source(tmp_path, TOPE, TENC, WXXX)

    assert rehearse_id3_write(source, _values(source, artist="Al Di Meola")) is True
    assert identity_write_refusal(source) is None


def test_a_cover_write_keeps_them_too(tmp_path: Path) -> None:
    source = _source(tmp_path, TOPE, TENC, WXXX)
    staged = tmp_path / ".cover.stage"

    stage_artwork_copy(
        source,
        staged,
        EmbeddedArtwork(data=PNG, mime_type="image/png", description="Front cover"),
    )

    assert _stored_frames(staged) == [TOPE, TENC, WXXX]


def test_an_id3v24_tag_keeps_its_version_and_the_frame(tmp_path: Path) -> None:
    junk = b"TOPE" + _synchsafe(1) + b"\x00\x00" + b"\x00"
    source = _source(tmp_path, junk, version=4)
    staged = tmp_path / ".v24.stage.mp3"

    stage_id3_copy(source, staged, _values(source, title="Beyond The Mirage (Live)"))

    assert _stored_frames(staged) == [junk]
    assert ID3(staged).version == (2, 4, 0)
    assert inspect_media(staged).metadata.title == "Beyond The Mirage (Live)"


def test_an_unparsed_frame_of_a_field_the_write_manages_is_replaced(tmp_path: Path) -> None:
    empty_album = b"TALB" + (1).to_bytes(4, "big") + b"\x00\x00" + b"\x00"
    source = _source(tmp_path, empty_album, TOPE)
    staged = tmp_path / ".managed.stage.mp3"

    stage_id3_copy(source, staged, _values(source, album="Beyond The Mirage"))

    assert _stored_frames(staged) == [TOPE]
    assert inspect_media(staged).metadata.album == "Beyond The Mirage"


def test_a_frame_that_still_cannot_be_kept_is_refused_with_actionable_advice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source(tmp_path, TOPE)
    monkeypatch.setattr(id3_writer_module, "keep_unparsed_frames", lambda *_args: ())

    with pytest.raises(TagPreservationError) as raised:
        stage_id3_copy(source, tmp_path / ".refused.stage.mp3", _values(source, title="New"))

    message = str(raised.value)
    assert "TOPE (ID3) (Original Artist/Performer: a damaged frame no reader can parse" in message
    assert "remove the damaged frame with a tag editor" in message
    assert not (tmp_path / ".refused.stage.mp3").exists()
