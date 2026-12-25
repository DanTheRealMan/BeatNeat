"""0.7.90 (part B): a text frame that holds no text is written back byte for byte.

Example (a read-only copy): "Marshall Marz Mason - Ghetto Blues.mp3" (ID3v2.3, an
mp3.com download) holds TCOP (copyright) and TCOM (composer) frames of exactly three bytes: the
UTF-16 encoding byte and a byte-order mark. Mutagen reads each as ``text=[""]``, but its save
skips every text frame whose text joins to nothing (``mutagen.id3._tags.save_frame``), so the
staged copy lost both and the tag preservation invariant refused the tranche's write: "Managed ID3
staging would fail: The staged MP3 copy would change tag data this metadata write does not
manage: TCOP (ID3) (removed: 1 value(s) before, 0 after); TCOM (ID3) (removed: 1 value(s)
before, 0 after)". The writer now gives such frames back to Mutagen as stored bytes, as it does
since 0.7.60 with frames Mutagen cannot read. Synthetic fixtures with the real frames'
exact bytes (the file also holds the 0.7.60 junk frames TOPE, TENC and WXXX, and an empty TRCK).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mutagen.id3 import ID3
from tests.unit.audio.test_v0760_unparsed_frames import (
    PNG,
    TENC,
    TOPE,
    WXXX,
    _source,
    _values,
    _with_frames,
)

from beatneat.application.write_readiness import staging_refusal
from beatneat.audio import tag_preservation
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    read_id3v2_tag_bytes,
    rehearse_id3_write,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.synthetic_media import write_mp2
from beatneat.audio.tag_preservation import capture

# The production frames (ID3v2.3: big-endian sizes): encoding 1 (UTF-16) and a byte-order mark.
TCOP = b"TCOP" + bytes.fromhex("00000003") + b"\x00\x00" + b"\x01\xff\xfe"
TCOM = b"TCOM" + bytes.fromhex("00000003") + b"\x00\x00" + b"\x01\xff\xfe"
TRCK = b"TRCK" + bytes.fromhex("00000003") + b"\x00\x00" + b"\x01\xff\xfe"


def _raw_frames(path: Path) -> list[bytes]:
    data = read_id3v2_tag_bytes(path)
    assert data
    return [raw for _frame_id, _key, raw in tag_preservation.empty_text_id3_frames(data)]


def test_the_production_frames_are_found_and_read_as_empty_text(tmp_path: Path) -> None:
    source = _source(tmp_path, WXXX, TCOP, TOPE, TCOM, TRCK, TENC)
    data = read_id3v2_tag_bytes(source)
    assert data is not None
    assert tag_preservation.empty_text_id3_frames(data) == (
        ("TCOP", "TCOP", TCOP),
        ("TCOM", "TCOM", TCOM),
        ("TRCK", "TRCK", TRCK),
    )
    loaded: Any = ID3(source, translate=False)
    assert loaded["TCOP"].text == [""] and loaded["TCOM"].text == [""]
    keys = {item.key for item in capture(source).items}
    assert {"ID3:TCOP", "ID3:TCOM"} <= keys


def test_the_tranche_write_is_no_longer_refused_and_keeps_both_frames(tmp_path: Path) -> None:
    source = _source(tmp_path, WXXX, TCOP, TOPE, TCOM, TRCK, TENC)
    values = _values(source, artist='Marshall "Marz" Mason', track_number=1)
    assert staging_refusal(source, values) is None
    assert rehearse_id3_write(source, values) is True
    original = source.read_bytes()
    staged = tmp_path / ".ghetto.stage.mp3"

    stage_id3_copy(source, staged, values)

    assert source.read_bytes() == original
    assert _raw_frames(staged) == [TCOP, TCOM]
    written: Any = ID3(staged, translate=False)
    assert written["TCOP"].text == [""] and written["TCOM"].text == [""]
    # The managed empty TRCK was replaced by the written track number.
    assert written["TRCK"].text == ["1"]
    # The 0.7.60 junk frames are still kept byte for byte.
    staged_data = read_id3v2_tag_bytes(staged)
    assert staged_data is not None
    assert [raw for _id, raw in tag_preservation.unparsed_id3_frames(staged_data)] == [
        WXXX,
        TOPE,
        TENC,
    ]


def test_a_write_that_sets_the_composer_replaces_the_empty_composer(tmp_path: Path) -> None:
    source = _source(tmp_path, TCOP, TCOM)
    staged = tmp_path / ".composer.stage.mp3"

    stage_id3_copy(source, staged, _values(source, composer="Marshall Mason"))

    written: Any = ID3(staged, translate=False)
    assert written["TCOM"].text == ["Marshall Mason"]
    assert _raw_frames(staged) == [TCOP]


def test_an_empty_user_text_frame_of_an_id3v24_tag_is_kept(tmp_path: Path) -> None:
    desc = b"Catalog"
    body = b"\x03" + desc + b"\x00\x00"  # the description, then an empty value
    txxx = b"TXXX" + bytes((0, 0, 0, len(body))) + b"\x00\x00" + body
    path = write_mp2(
        tmp_path / "Artist - Song.mp3", layer=3, tags={"title": "Song", "artist": "Artist"}
    )
    source = _with_frames(path, txxx, version=4)
    data = read_id3v2_tag_bytes(source)
    assert data is not None and data[3] == 4
    assert tag_preservation.empty_text_id3_frames(data) == (("TXXX", "TXXX:Catalog", txxx),)
    staged = tmp_path / ".v24.stage.mp3"

    stage_id3_copy(source, staged, _values(source, title="Song (Remastered)"))

    written = read_id3v2_tag_bytes(staged)
    assert written is not None and written[3] == 4
    assert [raw for _id, _key, raw in tag_preservation.empty_text_id3_frames(written)] == [txxx]


def test_an_empty_utf16_comment_is_kept(tmp_path: Path) -> None:
    """Mutagen reads and drops it like the other empty texts, so every write was refused."""
    body = b"\x01eng\xff\xfe\x00\x00\xff\xfe"
    comment = b"COMM" + len(body).to_bytes(4, "big") + b"\x00\x00" + body
    source = _source(tmp_path, comment, TCOP)
    loaded: Any = ID3(source, translate=False)
    assert loaded["COMM::eng"].text == [""]
    values = _values(source, title="Song (Remastered)")
    assert rehearse_id3_write(source, values) is True
    staged = tmp_path / ".comment.stage.mp3"

    stage_id3_copy(source, staged, values)

    assert _raw_frames(staged) == [comment, TCOP]


def test_a_cover_write_keeps_the_empty_frames(tmp_path: Path) -> None:
    source = _source(tmp_path, TCOP, TCOM, TOPE)
    staged = tmp_path / ".cover.stage.mp3"

    stage_artwork_copy(source, staged, EmbeddedArtwork(data=PNG, mime_type="image/png"))

    assert _raw_frames(staged) == [TCOP, TCOM]


def test_a_merged_frame_with_text_is_left_to_the_save(tmp_path: Path) -> None:
    # An empty TCOP and a TCOP with text merge into one frame that the save writes.
    body = b"\x00(c) 2000 mp3.com"
    filled = b"TCOP" + bytes((0, 0, 0, len(body))) + b"\x00\x00" + body
    source = _source(tmp_path, TCOP, filled)
    staged = tmp_path / ".merged.stage.mp3"

    stage_id3_copy(source, staged, _values(source, artist="Al Di Meola"))

    written: Any = ID3(staged, translate=False)
    assert written["TCOP"].text == ["", "(c) 2000 mp3.com"]
