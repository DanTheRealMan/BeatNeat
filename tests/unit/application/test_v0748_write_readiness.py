"""0.7.48: read-only write readiness - will a file's format writer accept it?

Example: a pilot of ``library.artist_names.unify.execute`` (202 files) stopped on
``Journey/[2001] Arrival/02 - All The Way.mp3``, which the ID3 writer refused as "not a verified
MPEG Layer III stream". ``application/write_readiness`` names such a file before it is planned:
the stored damaged-source verdict and each format writer's own source preconditions, without
writing a byte. Synthetic media only.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

import beatneat.audio.id3_writer as id3_writer
import beatneat.audio.mp4_writer as mp4_writer
from beatneat.application.write_readiness import (
    WRITE_REFUSAL_REASONS,
    damaged_source_refusal,
    media_write_refusal,
    readiness_summary,
    stored_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import (
    CodecMismatchError,
    ID3WriteError,
    ManagedID3Values,
    require_id3_writable,
    stage_id3_copy,
)
from beatneat.audio.synthetic_media import (
    mpeg_frames,
    write_ape,
    write_flac,
    write_mp2,
    write_ogg_vorbis,
    write_wma,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audit_currency import AUDIT_VERSION

LAYER_III = mpeg_frames(layer=3, frames=12)
DAMAGED = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    }
]
REPAIRABLE = [
    {
        "code": "truncated_final_frame",
        "severity": "fail",
        "summary": "A final MPEG frame header declares bytes beyond the available audio tail.",
    }
]


def adts_frames(count: int = 40) -> bytes:
    """AAC in ADTS frames (a 12-bit sync, layer bits 00) with bodies that hold no 0xFF byte."""

    body = bytes(range(0x00, 0x80)) * 3
    length = 7 + len(body)
    header = bytes(
        [
            0xFF,
            0xF1,
            0x50,
            0x80 | ((length >> 11) & 0x03),
            (length >> 3) & 0xFF,
            ((length & 0x07) << 5) | 0x1F,
            0xFC,
        ]
    )
    return (header + body) * count


def tagged(path: Path, payload: bytes, *, title: str = "Song", artist: str = "Artist") -> Path:
    """An ID3v2.3 tag (title and artist) followed by ``payload``."""

    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(payload)
    return path


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _descriptor(tag: int, payload: bytes) -> bytes:
    return bytes([tag, len(payload)]) + payload


def aac_mp4_bytes(*, media: bytes = b"\x01" * 64, mdat: bool = True) -> bytes:
    """A minimal ISO-BMFF file with one AAC-LC sound track Mutagen reads (codec mp4a.40.2)."""

    config = _descriptor(0x05, b"\x12\x10")
    decoder = _descriptor(
        0x04, bytes([0x40, 0x15]) + bytes(3) + struct.pack(">II", 128_000, 128_000) + config
    )
    es = _descriptor(0x03, struct.pack(">H", 1) + b"\x00" + decoder + _descriptor(0x06, b"\x02"))
    fields = bytes(6) + struct.pack(">H", 1) + bytes(8)
    fields += struct.pack(">HHHHI", 2, 16, 0, 0, 44_100 << 16)
    entry = _box(b"mp4a", fields + _box(b"esds", bytes(4) + es))
    hdlr = _box(b"hdlr", bytes(8) + b"soun" + bytes(12) + b"\0")
    stsd = _box(b"stsd", bytes(4) + struct.pack(">I", 1) + entry)
    mdhd = _box(b"mdhd", bytes(12) + struct.pack(">II", 44_100, 44_100) + bytes(4))
    trak = _box(
        b"trak",
        _box(b"tkhd", bytes(84)) + _box(b"mdia", mdhd + hdlr + _box(b"minf", _box(b"stbl", stsd))),
    )
    moov = _box(b"moov", _box(b"mvhd", bytes(100)) + trak)
    body = _box(b"mdat", media) if mdat else b""
    return _box(b"ftyp", b"M4A " + bytes(4) + b"M4A mp42isom") + moov + body


def _values() -> ManagedID3Values:
    return ManagedID3Values(
        title="Song",
        artist="Artist",
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
    )


# -- MP3 and MP2: the ID3 writer's own preconditions --------------------------------------------


def test_aac_under_an_mp3_name_is_a_codec_mismatch_named_by_its_bytes(tmp_path: Path) -> None:
    source = tagged(tmp_path / "02 - All The Way.mp3", adts_frames())
    before = source.read_bytes()

    refusal = media_write_refusal(source)

    assert refusal is not None
    assert refusal.reason == "not_writable_codec_mismatch"
    assert refusal.detected == "aac_adts" and refusal.mpeg_frame_offset is None
    assert "not a verified MPEG Layer III stream" in refusal.message
    assert "AAC (ADTS) audio" in refusal.message
    document = refusal.document(source)
    assert document == {
        "path": str(source),
        "reason": "not_writable_codec_mismatch",
        "message": refusal.message,
        "format": "mp3",
        "detected": "aac_adts",
    }
    # The check is the writer's: the staged write refuses the same file with the same class.
    with pytest.raises(CodecMismatchError, match="not a verified MPEG Layer III stream"):
        stage_id3_copy(source, tmp_path / "staged.mp3", _values())
    assert source.read_bytes() == before and not (tmp_path / "staged.mp3").exists()


def test_a_zero_filled_mp3_behind_its_tag_is_named_as_lost_audio(tmp_path: Path) -> None:
    """Library files that read as zero bytes after their tag (or from byte 0), or are empty:
    data the share lost, not another codec; the diagnosis says so."""

    tagged_zero = tagged(tmp_path / "Iris.mp3", bytes(300 * 1024))
    bare_zero = tmp_path / "Queen Of The House.mp3"
    bare_zero.write_bytes(bytes(200 * 1024))
    # Zero audio followed by an ID3v1 trailer: the trailer is no audio.
    trailer = tagged(tmp_path / "trailer.mp3", bytes(300 * 1024) + b"TAG" + bytes(125))
    # Zero bytes at the start only: still an unknown payload, not a lost file.
    partial = tagged(tmp_path / "partial.mp3", bytes(70 * 1024) + b"\x01\x02" * (200 * 1024))
    empty = tmp_path / "Ride the Sky.mp3"
    empty.write_bytes(b"")

    files = (tagged_zero, bare_zero, trailer, partial, empty)
    refusals = [media_write_refusal(path) for path in files]

    assert [item.reason if item else None for item in refusals] == [
        "not_writable_codec_mismatch"
    ] * 5
    assert [item.detected if item else None for item in refusals] == [
        "zero_filled",
        "zero_filled",
        "zero_filled",
        "unknown",
        "empty",
    ]
    assert "the audio data is lost" in refusals[0].message  # type: ignore[union-attr]
    assert "known-good source" in refusals[1].message  # type: ignore[union-attr]
    assert "holds no audio bytes" in refusals[4].message  # type: ignore[union-attr]


def test_a_valid_mp3_and_mp2_are_writable(tmp_path: Path) -> None:
    mp3 = tagged(tmp_path / "song.mp3", LAYER_III)
    mp2 = write_mp2(tmp_path / "song.mp2", tags={"title": "Song", "artist": "Artist"})

    assert media_write_refusal(mp3) is None
    assert media_write_refusal(mp2) is None
    require_id3_writable(mp3)


def test_mpeg_audio_beyond_the_writers_window_is_diagnosed(tmp_path: Path) -> None:
    """The Journey file: its tag declares 374,362 bytes, JPEG data follows and the MPEG frames
    start 1.19 MB later, beyond the 1 MiB the writer verifies."""

    gap = b"\x00\x11" * (600 * 1024)
    source = tagged(tmp_path / "late.mp3", gap + LAYER_III)
    audio_start = source.stat().st_size - len(gap) - len(LAYER_III)

    refusal = media_write_refusal(source)

    assert refusal is not None and refusal.reason == "not_writable_codec_mismatch"
    assert refusal.detected == "mpeg_audio_after_non_audio_bytes"
    assert refusal.mpeg_frame_offset == audio_start + len(gap)
    assert f"byte {audio_start + len(gap):,}" in refusal.message


def test_mp4_bytes_under_an_mp3_name_never_gain_id3_authority(tmp_path: Path) -> None:
    # An MPEG-like Layer III pattern inside the media data must not make it writable.
    source = tmp_path / "renamed.mp3"
    source.write_bytes(aac_mp4_bytes(media=LAYER_III))

    refusal = media_write_refusal(source)

    assert refusal is not None and refusal.reason == "not_writable_codec_mismatch"
    assert refusal.detected == "mp4"
    # 0.7.48: the tag-only writer refuses it too (before, only the cover writer did).
    with pytest.raises(CodecMismatchError, match="MP4"):
        stage_id3_copy(source, tmp_path / "staged.mp3", _values())


def test_a_malformed_id3_header_is_a_structure_refusal(tmp_path: Path) -> None:
    source = tmp_path / "broken.mp3"
    source.write_bytes(b"ID3\x03\x00\x00\x80\x00\x00\x00" + LAYER_III)

    refusal = media_write_refusal(source)

    assert refusal is not None and refusal.reason == "not_writable_structure"
    assert "audio boundary" in refusal.message


def test_unknown_legacy_frames_that_cannot_be_saved_are_a_structure_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tagged(tmp_path / "legacy.mp3", LAYER_III)

    def refuse(_tags: object) -> int:
        raise ID3WriteError("Unknown legacy ID3 frames cannot be converted without data loss.")

    monkeypatch.setattr(id3_writer, "_safe_output_version", refuse)

    refusal = media_write_refusal(source)

    assert refusal is not None and refusal.reason == "not_writable_structure"
    assert "legacy ID3 frames" in refusal.message


def test_the_mpeg_scan_reads_in_steps_and_sees_every_window_of_the_first_mib(
    tmp_path: Path,
) -> None:
    step = id3_writer._MPEG_HEADER_SCAN_STEP
    limit = id3_writer._MPEG_HEADER_SCAN_LIMIT
    header = LAYER_III[:4]
    # A frame header that straddles the first 64 KiB step boundary.
    straddling = tmp_path / "straddling.mp3"
    straddling.write_bytes(b"\x00" * (step - 2) + header + b"\x00" * 64)
    # The last complete 4-byte window of the first MiB, and one byte later (outside it).
    last = tmp_path / "last.mp3"
    last.write_bytes(b"\x00" * (limit - 4) + header + b"\x00" * 64)
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"\x00" * (limit - 3) + header + b"\x00" * 64)

    id3_writer._require_mpeg_payload(straddling, frozenset({3}))
    id3_writer._require_mpeg_payload(last, frozenset({3}))
    with pytest.raises(CodecMismatchError):
        id3_writer._require_mpeg_payload(outside, frozenset({3}))


# -- the other formats: their backend's require_writable ----------------------------------------


def test_valid_synthetic_containers_are_writable(tmp_path: Path) -> None:
    files = [
        write_flac(tmp_path / "a.flac", comments={"TITLE": "Song"}),
        write_ogg_vorbis(tmp_path / "a.ogg", comments={"TITLE": "Song"}),
        write_ape(tmp_path / "a.ape", tags={"Title": "Song"}),
        write_wma(tmp_path / "a.wma", tags={"Title": "Song"}),
    ]
    m4a = tmp_path / "a.m4a"
    m4a.write_bytes(aac_mp4_bytes())

    assert [media_write_refusal(path) for path in [*files, m4a]] == [None] * 5


@pytest.mark.parametrize(
    ("name", "detected"),
    [("song.flac", "mpeg_layer_3"), ("song.ogg", "mpeg_layer_3"), ("song.m4a", "mpeg_layer_3")],
)
def test_mpeg_bytes_under_another_extension_are_a_codec_mismatch(
    tmp_path: Path, name: str, detected: str
) -> None:
    source = tmp_path / name
    source.write_bytes(LAYER_III)

    refusal = media_write_refusal(source)

    assert refusal is not None and refusal.reason == "not_writable_codec_mismatch"
    assert refusal.detected == detected


def test_ape_and_wma_signatures_are_required(tmp_path: Path) -> None:
    ape = tmp_path / "song.ape"
    ape.write_bytes(adts_frames())
    wma = tmp_path / "song.wma"
    wma.write_bytes(write_flac(tmp_path / "x.flac").read_bytes())

    ape_refusal = media_write_refusal(ape)
    wma_refusal = media_write_refusal(wma)

    assert ape_refusal is not None and ape_refusal.reason == "not_writable_codec_mismatch"
    assert ape_refusal.detected == "aac_adts"
    assert wma_refusal is not None and wma_refusal.reason == "not_writable_codec_mismatch"
    assert wma_refusal.detected == "flac"


def test_an_ogg_opus_stream_is_not_written_as_vorbis(tmp_path: Path) -> None:
    from beatneat.audio.synthetic_media import ogg_page

    source = tmp_path / "opus.ogg"
    packet = b"OpusHead" + bytes(11)
    source.write_bytes(
        ogg_page(packet, bytes([len(packet)]), serial=7, sequence=0, granule=0, flags=0x02)
    )

    refusal = media_write_refusal(source)

    assert refusal is not None and refusal.reason == "not_writable_codec_mismatch"
    assert "Opus" in refusal.message


def test_damaged_container_structures_are_structure_refusals(tmp_path: Path) -> None:
    flac = write_flac(tmp_path / "a.flac")
    data = bytearray(flac.read_bytes())
    data[4] = 0x04  # the first metadata block is no longer STREAMINFO
    flac.write_bytes(bytes(data))
    no_media = tmp_path / "no-media.m4a"
    no_media.write_bytes(aac_mp4_bytes(mdat=False))
    bounds = tmp_path / "bounds.m4a"
    bounds.write_bytes(aac_mp4_bytes() + struct.pack(">I4s", 4_096, b"free"))

    refusals = [media_write_refusal(path) for path in (flac, no_media, bounds)]

    assert [item.reason if item else None for item in refusals] == ["not_writable_structure"] * 3
    assert "STREAMINFO" in refusals[0].message  # type: ignore[union-attr]
    assert "media-data" in refusals[1].message  # type: ignore[union-attr]
    assert "box bounds" in refusals[2].message  # type: ignore[union-attr]


def test_an_mp4_codec_other_than_aac_or_alac_is_a_codec_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "ac3.m4a"
    source.write_bytes(aac_mp4_bytes())

    class _Info:
        codec = "ac-3"

    class _Mp4:
        def __init__(self, _path: object) -> None:
            self.info = _Info()

    monkeypatch.setattr(mp4_writer, "MP4", _Mp4)

    refusal = media_write_refusal(source)

    assert refusal is not None and refusal.reason == "not_writable_codec_mismatch"
    assert "AAC or ALAC" in refusal.message and refusal.detected == "mp4"


def test_unsupported_and_missing_files(tmp_path: Path) -> None:
    text = tmp_path / "notes.txt"
    text.write_text("x", encoding="utf-8")

    unsupported = media_write_refusal(text)
    missing = media_write_refusal(tmp_path / "gone.mp3")
    missing_flac = media_write_refusal(tmp_path / "gone.flac")

    assert unsupported is not None and unsupported.reason == "not_writable_unsupported_format"
    assert missing is not None and missing.reason == "unavailable"
    assert missing_flac is not None and missing_flac.reason == "unavailable"


# -- the stored damaged-source rule -------------------------------------------------------------


def test_the_damaged_source_rule_comes_first_and_needs_no_io(tmp_path: Path) -> None:
    findings = json.dumps(DAMAGED)

    damaged = damaged_source_refusal("fail", findings)
    repairable = damaged_source_refusal("fail", json.dumps(REPAIRABLE))
    unchecked = damaged_source_refusal("not_checked", None)
    # A path that does not exist: only the stored verdict is consulted for a damaged source.
    combined = write_refusal(
        tmp_path / "gone.mp3", integrity_state="fail", integrity_findings=findings
    )

    assert damaged is not None and damaged.reason == "damaged_source"
    assert damaged.damage_codes == ("mpeg_header_missing",)
    assert "No MPEG audio header found" in damaged.message
    assert "Replace this file from a known-good source" in damaged.message
    assert repairable is None and unchecked is None
    assert combined == damaged
    assert damaged.document("x.mp3")["damage_codes"] == ["mpeg_header_missing"]


def test_stored_integrity_reads_each_rows_audit_in_batches(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        from datetime import UTC, datetime

        now = datetime(2026, 10, 3, tzinfo=UTC)
        for index, (state, findings) in enumerate(
            (("fail", json.dumps(DAMAGED)), ("pass", "[]"), ("not_checked", None)), start=1
        ):
            path = tmp_path / f"{index}.mp3"
            session.add(
                InventoryRecordModel(
                    path=str(path),
                    normalized_path=str(path).casefold(),
                    filename=path.name,
                    size_bytes=1,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=now,
                    audio_integrity_state=state,
                    audio_integrity_findings=findings,
                    # 0.8.63: today's audit version (an older one reads as outdated).
                    audio_integrity_version=None if state == "not_checked" else AUDIT_VERSION,
                )
            )

    found = stored_integrity(factory, [1, 2, 3, 99])

    assert found[1] == ("fail", json.dumps(DAMAGED))
    assert found[2] == ("pass", "[]") and found[3] == ("not_checked", None)
    assert 99 not in found


def test_readiness_summary_counts_only_readiness_reasons() -> None:
    refused = [
        {"reason": "damaged_source"},
        {"reason": "not_writable_codec_mismatch"},
        {"reason": "not_writable_codec_mismatch"},
        {"reason": "target_collision"},
    ]

    assert readiness_summary(refused) == {
        "damaged_source": 1,
        "not_writable_codec_mismatch": 2,
    }
    assert set(WRITE_REFUSAL_REASONS) >= {"damaged_source", "not_writable_codec_mismatch"}
