"""A header without an average bit rate never makes a valid stream "damaged" (0.7.58).

Example: ``library.release_ids.repair.preview`` refused 7 M4As as
``damaged_source`` for ``bitrate_missing`` alone. They are fragmented MP4 (YouTube DASH audio):
the esds ``avgBitrate`` is 0 and the moov sample tables are empty, the samples live in moof
fragments. 85 MP3s carry a Xing header whose byte count is present but 0, so Mutagen reports 0
there too. ffmpeg decoded all of them completely. The readers now take the rate from the audio
itself (sample bytes over playing time); the audit's rule is unchanged.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4

import beatneat.audio.mp4_reader as mp4_reader
from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.application.scan_service import ScanService
from beatneat.audio.asf_media import inspect_asf
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.audio.media import inspect_media
from beatneat.audio.mp4_reader import inspect_mp4
from beatneat.audio.mp4_samples import read_mp4_audio_samples
from beatneat.audio.synthetic_media import (
    asf_bytes,
    mp4_aac_bytes,
    mp4_aac_sample_sizes,
    write_m4a,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.domain.source_damage import classify_source_integrity

SECONDS = 3.0
SIZES = mp4_aac_sample_sizes(seconds=SECONDS, kbps=128)
TICKS = 1024 * len(SIZES)
EXPECTED_BITRATE = round(sum(SIZES) * 8 / (TICKS / 44_100))


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


# -- the sample walk ---------------------------------------------------------------------------


def test_plain_mp4_samples_come_from_the_sample_table(tmp_path: Path) -> None:
    path = write_m4a(tmp_path / "plain.m4a", avg_bitrate=0)

    samples = read_mp4_audio_samples(path)

    assert samples is not None
    assert not samples.fragmented
    assert samples.sample_count == len(SIZES)
    assert samples.sample_bytes == sum(SIZES)
    assert samples.sample_ticks == TICKS == samples.duration_ticks
    assert samples.average_bitrate == EXPECTED_BITRATE


def test_fragmented_mp4_samples_come_from_every_fragment(tmp_path: Path) -> None:
    path = write_m4a(tmp_path / "dash.m4a", avg_bitrate=0, fragmented=True, fragments=4)

    samples = read_mp4_audio_samples(path)

    assert samples is not None and samples.fragmented
    assert (samples.sample_count, samples.sample_bytes) == (len(SIZES), sum(SIZES))
    # trex supplies the 1,024-tick duration each trun sample omits.
    assert samples.sample_ticks == TICKS
    assert samples.average_bitrate == EXPECTED_BITRATE


def test_an_unknown_media_header_duration_uses_the_samples_durations(tmp_path: Path) -> None:
    path = write_m4a(
        tmp_path / "no-duration.m4a", avg_bitrate=0, fragmented=True, media_header_duration=0
    )

    samples = read_mp4_audio_samples(path)

    assert samples is not None and samples.duration_ticks == 0
    assert samples.seconds == pytest.approx(TICKS / 44_100)
    assert samples.average_bitrate == EXPECTED_BITRATE


def test_a_fragment_of_another_track_is_not_counted(tmp_path: Path) -> None:
    payload = mp4_aac_bytes(avg_bitrate=0, fragmented=True, fragments=1)
    # A second track's fragment: tfhd track 2 with 50 samples of 1,000 bytes.
    tfhd = _box(b"tfhd", bytes(4) + struct.pack(">I", 2))
    trun = _box(
        b"trun", bytes([0, 0, 0x02, 0]) + struct.pack(">I", 50) + struct.pack(">I", 1000) * 50
    )
    foreign = _box(b"moof", _box(b"traf", tfhd + trun)) + _box(b"mdat", bytes(50_000))
    path = tmp_path / "two-tracks.m4a"
    path.write_bytes(payload + foreign)

    samples = read_mp4_audio_samples(path)

    assert samples is not None
    assert (samples.sample_count, samples.sample_bytes) == (len(SIZES), sum(SIZES))


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"\x00" * 64,
        _box(b"ftyp", b"M4A ") + _box(b"mdat", b"\x01" * 32),  # no moov
        _box(b"moov", _box(b"trak", _box(b"mdia", b""))),  # no sound track
    ],
)
def test_without_a_countable_audio_track_there_is_no_rate(tmp_path: Path, payload: bytes) -> None:
    path = tmp_path / "broken.m4a"
    path.write_bytes(payload)

    samples = read_mp4_audio_samples(path)

    assert samples is None or samples.average_bitrate is None


def test_a_malformed_fragment_gives_no_rate_rather_than_a_guess(tmp_path: Path) -> None:
    payload = bytearray(mp4_aac_bytes(avg_bitrate=0, fragmented=True, fragments=1))
    trun = payload.find(b"trun")
    # The run claims far more samples than its box holds.
    payload[trun + 8 : trun + 12] = struct.pack(">I", 10_000_000)
    path = tmp_path / "bad-trun.m4a"
    path.write_bytes(bytes(payload))

    assert read_mp4_audio_samples(path) is None


# -- the readers -------------------------------------------------------------------------------


def test_mp4_reader_takes_the_rate_from_the_samples_when_the_esds_has_none(
    tmp_path: Path,
) -> None:
    path = write_m4a(
        tmp_path / "dash.m4a", avg_bitrate=0, fragmented=True, padding=400_000, title="Song"
    )
    assert MP4(path).info.bitrate == 0

    technical = inspect_mp4(path).technical

    # The samples' rate, not the file size's: the padding (as embedded artwork) is not audio.
    assert technical.bitrate == EXPECTED_BITRATE
    assert path.stat().st_size * 8 / SECONDS > 2 * EXPECTED_BITRATE
    assert technical.duration_seconds == pytest.approx(TICKS / 44_100)


def test_mp4_reader_takes_the_duration_from_the_samples_when_the_header_has_none(
    tmp_path: Path,
) -> None:
    path = write_m4a(tmp_path / "x.m4a", avg_bitrate=0, fragmented=True, media_header_duration=0)
    assert MP4(path).info.length == 0

    technical = inspect_mp4(path).technical

    assert technical.duration_seconds == pytest.approx(TICKS / 44_100)
    assert technical.bitrate == EXPECTED_BITRATE


def test_a_declared_average_is_kept_and_the_samples_are_not_walked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_m4a(tmp_path / "plain.m4a", avg_bitrate=192_000)
    calls: list[object] = []
    monkeypatch.setattr(mp4_reader, "read_mp4_audio_samples", lambda p: calls.append(p))

    assert inspect_mp4(path).technical.bitrate == 192_000
    assert calls == []


def _mpeg_frame(kbps_index: int = 9) -> bytes:
    # MPEG-1 Layer III, 128 kb/s (index 9), 44.1 kHz, no padding, stereo: 417 bytes.
    return bytes([0xFF, 0xFB, kbps_index << 4, 0x00]) + bytes(413)


def _xing_mp3(frames: int, *, byte_count: int, trailer: bytes = b"") -> bytes:
    xing = bytearray(_mpeg_frame())
    # Stereo MPEG-1: the Xing tag follows 32 bytes of side information.
    xing[36:52] = b"Xing" + struct.pack(">III", 0x0000000F, frames, byte_count)
    return bytes(xing) + _mpeg_frame() * frames + trailer


def test_mp3_with_a_zero_xing_byte_count_gets_the_rate_of_its_audio_bytes(
    tmp_path: Path,
) -> None:
    frames = 200
    ape_items = b"\x05\x00\x00\x00\x00\x00\x00\x00Title\x00Hello"
    ape_size = len(ape_items) + 32
    ape_footer = b"APETAGEX" + struct.pack("<IIII", 2000, ape_size, 1, 0) + bytes(8)
    id3v1 = b"TAG" + bytes(125)
    path = tmp_path / "xing-zero.mp3"
    path.write_bytes(_xing_mp3(frames, byte_count=0, trailer=ape_items + ape_footer + id3v1))
    info = MP3(path).info
    assert info.bitrate == 0

    technical = inspect_mp3(path).technical

    length = frames * 1152 / 44_100
    assert technical.duration_seconds == pytest.approx(length)
    # Every frame (the Xing frame too), without the APEv2 tag and the ID3v1 trailer.
    assert technical.bitrate == round((frames + 1) * 417 * 8 / length)


def test_mp3_with_a_real_xing_byte_count_keeps_mutagens_rate(tmp_path: Path) -> None:
    frames = 200
    path = tmp_path / "xing.mp3"
    path.write_bytes(_xing_mp3(frames, byte_count=(frames + 1) * 417))

    assert inspect_mp3(path).technical.bitrate == MP3(path).info.bitrate > 0


def test_wma_without_an_average_gets_the_rate_of_its_data_object(tmp_path: Path) -> None:
    path = tmp_path / "zero.wma"
    path.write_bytes(asf_bytes(bitrate=0, seconds=3.0, packets=8, packet_size=3_200))

    technical = inspect_asf(path).technical

    assert technical.bitrate == round(8 * 3_200 * 8 / 3.0)


# -- the audit and the damage rule -------------------------------------------------------------


def _record(tmp_path: Path, path: Path) -> InventoryRecord:
    identity = path.stat()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return record


def _classification(result: object) -> str:
    findings = [
        {"code": f.code, "severity": f.severity, "summary": f.summary}
        for f in result.findings  # type: ignore[attr-defined]
    ]
    return classify_source_integrity(result.state, findings).classification  # type: ignore[attr-defined]


def test_a_fragmented_m4a_without_an_average_is_not_a_damaged_source(tmp_path: Path) -> None:
    path = write_m4a(tmp_path / "dash.m4a", avg_bitrate=0, fragmented=True, title="Song")
    before = path.read_bytes()

    result = inspect_audio_integrity(_record(tmp_path, path), inspector=inspect_media)

    assert "bitrate_missing" not in {finding.code for finding in result.findings}
    assert _classification(result) != "damaged"
    assert path.read_bytes() == before


def test_an_m4a_without_any_audio_samples_still_fails_for_its_missing_rate(
    tmp_path: Path,
) -> None:
    payload = bytearray(mp4_aac_bytes(avg_bitrate=0, fragmented=True, fragments=1))
    moof = payload.find(b"moof") - 4
    path = tmp_path / "empty.m4a"
    # The moov alone: an empty sample table and no fragment, no audio to account for.
    path.write_bytes(bytes(payload[:moof]) + _box(b"mdat", b"\x00" * 16))

    result = inspect_audio_integrity(_record(tmp_path, path), inspector=inspect_media)

    finding = next(f for f in result.findings if f.code == "bitrate_missing")
    assert finding.severity == "fail"
    assert finding.summary == (
        "Audio bitrate is unavailable: neither the stream header nor the audio data gives one."
    )
    assert _classification(result) == "damaged"


# -- a scan reads such rows again ----------------------------------------------------------------


class _Inspector:
    def __init__(self, bitrate: int | None) -> None:
        self.bitrate = bitrate
        self.calls: list[Path] = []

    def __call__(self, path: Path) -> dict[str, object]:
        self.calls.append(path)
        return {
            "status": "ok",
            "error_message": None,
            "title": "T",
            "artist": "A",
            "album": "B",
            "album_artist": None,
            "track_number": None,
            "track_total": None,
            "disc_number": None,
            "disc_total": None,
            "year": None,
            "date": None,
            "genre": None,
            "artwork_count": 0,
            "duration_seconds": 200.0,
            "bitrate": self.bitrate,
            "sample_rate": 44_100,
            "channels": 2,
        }


def test_a_scan_reads_an_unchanged_row_without_a_rate_again_once(tmp_path: Path) -> None:
    library = tmp_path / "library"
    library.mkdir()
    path = library / "song.m4a"
    path.write_bytes(b"x")
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    scope = OperationScope(roots=(ScanRoot(library, recursive=False),))
    ScanService(factory, inspector=_Inspector(None)).scan(scope)

    again = _Inspector(128_000)
    ScanService(factory, inspector=again).scan(scope)
    settled = _Inspector(128_000)
    ScanService(factory, inspector=settled).scan(scope)

    assert again.calls == [path]
    assert settled.calls == []
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None and record.bitrate == 128_000
