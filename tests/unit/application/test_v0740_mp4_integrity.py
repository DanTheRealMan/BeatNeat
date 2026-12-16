"""MP4/M4A audit findings say what is wrong (0.7.40): a truncated download, a video track."""

import io
import struct
from pathlib import Path

import pytest

import beatneat.application.audio_integrity as integrity
from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.audio.id3_reader import EMPTY_ID3_METADATA, InspectionResult, TechnicalMetadata
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.source_damage import classify_source_integrity


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _track(handler: bytes, sample_entry: bytes) -> bytes:
    hdlr = _box(b"hdlr", bytes(4) + bytes(4) + handler + bytes(12) + b"\0")
    stsd = _box(b"stsd", bytes(4) + struct.pack(">I", 1) + _box(sample_entry, bytes(8)))
    minf = _box(b"minf", _box(b"stbl", stsd))
    mdia = _box(b"mdia", _box(b"mdhd", bytes(24)) + hdlr + minf)
    return _box(b"trak", _box(b"tkhd", bytes(84)) + mdia)


def mp4_bytes(
    *tracks: tuple[bytes, bytes], media: bytes = b"\x01" * 64, declared_media: int | None = None
) -> bytes:
    """A minimal ISO-BMFF file; ``declared_media`` makes ``mdat`` claim more than is present."""

    moov = _box(b"moov", _box(b"mvhd", bytes(100)) + b"".join(_track(*t) for t in tracks))
    mdat_size = 8 + (len(media) if declared_media is None else declared_media)
    mdat = struct.pack(">I4s", mdat_size, b"mdat") + media
    return _box(b"ftyp", b"M4A " + bytes(4) + b"M4A mp42isom") + moov + mdat


def _inspection(_path: Path) -> InspectionResult:
    return InspectionResult(
        status="no_id3",
        metadata=EMPTY_ID3_METADATA,
        technical=TechnicalMetadata(180.0, 128_000, 44_100, 2),
    )


def _record(tmp_path: Path, payload: bytes, name: str = "audio.m4a") -> InventoryRecord:
    path = tmp_path / name
    path.write_bytes(payload)
    identity = path.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    return record


class _RecordingStream(io.BytesIO):
    def __init__(self, payload: bytes) -> None:
        super().__init__(payload)
        self.reads: list[tuple[int, int]] = []

    def read(self, size: int | None = -1, /) -> bytes:
        start = self.tell()
        data = super().read(size)
        self.reads.append((start, start + len(data)))
        return data


def test_box_walk_reads_tracks_and_a_truncated_media_box_without_media_data() -> None:
    payload = mp4_bytes((b"soun", b"mp4a"), (b"vide", b"avc1"), declared_media=10_000)
    stream = _RecordingStream(payload)
    layout = integrity._mp4_layout(stream, len(payload))

    assert layout.tracks == ((b"soun", b"mp4a"), (b"vide", b"avc1"))
    assert layout.truncated == (b"mdat", 10_008, 72)
    # Box headers and a few handler/sample-description bytes only: no media byte is read.
    media_start = len(payload) - 64
    assert all(end <= media_start for _start, end in stream.reads)
    assert layout.bytes_read == sum(end - start for start, end in stream.reads)


def test_audio_only_truncated_download_names_the_missing_media_data(tmp_path: Path) -> None:
    payload = mp4_bytes((b"soun", b"mp4a"), media=b"\x01" * 100, declared_media=400)
    record = _record(tmp_path, payload)

    result = inspect_audio_integrity(record, inspector=_inspection)

    assert result.state == "fail"
    assert [(f.code, f.severity) for f in result.findings] == [("mp4_structure_invalid", "fail")]
    assert result.findings[0].summary == (
        "The MP4 container is truncated: its media-data ('mdat') box declares 408 bytes but only "
        "108 are present (26%); the file is an incomplete copy or download."
    )
    assert record.path.read_bytes() == payload
    damage = classify_source_integrity(
        result.state,
        [{"code": f.code, "severity": f.severity, "summary": f.summary} for f in result.findings],
    )
    assert damage.damaged
    assert damage.findings[0].startswith("The MP4 container is truncated")


def test_video_track_is_named_with_its_codec(tmp_path: Path) -> None:
    payload = mp4_bytes((b"vide", b"avc1"), (b"soun", b"mp4a"))
    record = _record(tmp_path, payload)

    result = inspect_audio_integrity(record, inspector=_inspection)

    assert [(f.code, f.severity) for f in result.findings] == [
        ("mp4_contains_video", integrity.MP4_VIDEO_SEVERITY)
    ]
    assert result.findings[0].summary == (
        "Not an audio-only file: an MP4 video track (H.264) was found."
    )


@pytest.mark.parametrize(
    ("entries", "named"),
    [
        ((b"hvc1",), "track (H.265/HEVC)"),
        ((b"avc1", b"mp4v"), "tracks (H.264, MPEG-4 Visual)"),
        ((b"zzzz",), "track (zzzz)"),
    ],
)
def test_video_codecs_are_named(entries: tuple[bytes, ...], named: str) -> None:
    payload = mp4_bytes(*((b"vide", entry) for entry in entries))
    finding = integrity._mp4_video_finding(integrity._mp4_layout(io.BytesIO(payload), len(payload)))

    assert finding is not None
    assert finding.summary == f"Not an audio-only file: an MP4 video {named} was found."


def test_audio_only_complete_mp4_passes_and_malformed_moov_is_tolerated(tmp_path: Path) -> None:
    record = _record(tmp_path, mp4_bytes((b"soun", b"mp4a")))
    assert inspect_audio_integrity(record, inspector=_inspection).state == "pass"

    # A moov whose child claims more than the moov holds: no tracks, no exception.
    broken = _box(b"moov", struct.pack(">I4s", 999, b"trak") + bytes(16))
    layout = integrity._mp4_layout(io.BytesIO(broken), len(broken))
    assert layout.tracks == ()
    assert layout.truncated is None
    assert integrity._mp4_video_finding(layout) is None
    assert integrity._mp4_video_finding(None) is None
    # Without a walk the old wording stays.
    assert integrity._mp4_structure_summary(None) == (
        "The MP4 container or its media-data payload is structurally invalid."
    )


def test_box_walk_handles_64_bit_and_open_ended_sizes_and_stops_at_its_limit() -> None:
    large = struct.pack(">I4sQ", 1, b"free", 16 + 4) + bytes(4)
    open_ended = struct.pack(">I4s", 0, b"mdat") + bytes(12)
    payload = large + open_ended
    walk = integrity._Mp4BoxWalk(io.BytesIO(payload))
    assert walk.children(0, len(payload), top_level=True) == [
        (b"free", 16, 20),
        (b"mdat", 28, len(payload)),
    ]
    # A box smaller than its own header ends the walk; so does the box budget.
    assert integrity._Mp4BoxWalk(io.BytesIO(struct.pack(">I4s", 4, b"free"))).children(0, 8) == []
    many = _box(b"free", b"") * (integrity._MP4_BOX_LIMIT + 5)
    capped = integrity._Mp4BoxWalk(io.BytesIO(many))
    assert len(capped.children(0, len(many))) == integrity._MP4_BOX_LIMIT


def test_a_short_read_leaves_the_layout_partial(tmp_path: Path) -> None:
    payload = mp4_bytes((b"vide", b"avc1"))
    # Claim a larger file than the buffer holds: the read past the end raises inside the walk.
    layout = integrity._mp4_layout(io.BytesIO(payload[:60]), len(payload))
    assert layout.tracks == ()
