"""Read-only comparisons for unbranded single-track M4A; never relax writable formats."""

import struct
from pathlib import Path

import pytest
from tests.unit.audio.aac_gain_support import decode_floats, encode_m4a, require_ffmpeg

from beatneat.application.comparison_reader import Pace, read_file
from beatneat.audio.id3_writer import CodecMismatchError
from beatneat.audio.mp4_writer import require_mp4_writable
from beatneat.audio.synthetic_media import mp4_aac_bytes


def _legacy(*, title: str = "Old", config: bytes = b"\x12\x10") -> bytes:
    original = mp4_aac_bytes(title=title, config=config)
    data = bytearray(original[int.from_bytes(original[:4], "big") :])
    position = data.index(b"stco") + 12
    data[position : position + 4] = (data.index(b"mdat") + 4).to_bytes(4)
    return bytes(data)


def _write_the_whole_length(data: bytearray) -> None:
    """FFmpeg 4 leaves the encoder's lead-in out of the track's length, FFmpeg 8 counts it.

    The comparison wants the length of all samples, so both have to build the same file here."""

    table = data.index(b"stts") + 4
    runs = int.from_bytes(data[table + 4 : table + 8])
    spans = struct.iter_unpack(">II", data[table + 8 : table + 8 + 8 * runs])
    header = data.index(b"mdhd") + 4
    assert data[header] == 0  # the short form: dates, time base and length take four bytes each
    data[header + 16 : header + 20] = sum(count * ticks for count, ticks in spans).to_bytes(4)


def _digest(path: Path, data: bytes) -> bytes | None:
    path.write_bytes(data)
    result = read_file(path, True, Pace(0, lambda: False))
    assert result.digest and not result.problem
    assert path.read_bytes() == data
    return result.audio


def test_unbranded_comparison_excludes_the_title_but_keeps_media_and_layout(tmp_path: Path):
    song = tmp_path / "older.m4a"
    data = _legacy()
    digest = _digest(song, data)
    assert digest
    assert _digest(song, _legacy(title="A much longer title")) == digest
    assert _digest(song, data[:-1] + bytes([data[-1] ^ 1])) not in (None, digest)
    # Different decoder settings with the same media bytes are not a tag-only change.
    assert _digest(song, _legacy(config=b"\x12\x08")) not in (None, digest)
    assert _digest(song, mp4_aac_bytes()) not in (None, digest)
    assert _digest(tmp_path / "other.mp4", data) is None


@pytest.mark.parametrize(
    "problem",
    [
        "damage",
        "partial",
        "zero",
        "metadata",
        "late brand",
        "fragment",
        "tail",
        "encrypted",
        "duplicate",
        "bad time",
        "wrong track",
        "bad config",
        "extra sample",
        "too many samples",
    ],
)
def test_unsafe_content_only_gets_a_whole_file_record(tmp_path: Path, problem: str):
    data = _legacy()
    if problem == "damage":
        data = mp4_aac_bytes().replace(b"ftyp", b"gtyp", 1)
    elif problem == "partial":
        data = data[:-1]
    elif problem == "zero":
        data = data.replace(b"mdat", b"free", 1)
    elif problem == "metadata":
        pos = data.index(b"stco") + 12
        data = data[:pos] + (8).to_bytes(4) + data[pos + 4 :]
    elif problem == "late brand":
        data += b"\0\0\0\x0cftypM4A "
    elif problem == "fragment":
        fragmented = mp4_aac_bytes(fragmented=True)
        data = fragmented[int.from_bytes(fragmented[:4], "big") :]
    elif problem == "tail":
        data += b"!"
    elif problem == "encrypted":
        data = data.replace(b"mp4a", b"enca", 1)
    elif problem == "duplicate":
        data += data
    elif problem == "bad time":
        data = data.replace(b"stts", b"free", 1)
    elif problem == "wrong track":
        data = data.replace(b"soun", b"vide", 1)
    elif problem == "bad config":
        data = _legacy(config=b"\x00\x00")
    elif problem == "extra sample":
        pos = data.index(b"stts") + 12
        data = data[:pos] + (2).to_bytes(4) + data[pos + 4 :]
    else:
        pos = data.index(b"stsz") + 8
        data = data[:pos] + (1).to_bytes(4) + (50_000_000).to_bytes(4) + data[pos + 8 :]
    assert _digest(tmp_path / "unsafe.m4a", data) is None


@pytest.mark.parametrize("faststart", [False, True])
def test_encoded_aac_no_writer_and_no_hidden_edit_changes(tmp_path: Path, faststart: bool):
    ffmpeg = require_ffmpeg()
    original = encode_m4a(ffmpeg, tmp_path / "normal.m4a", faststart=faststart)
    pcm = decode_floats(ffmpeg, original)
    raw = original.read_bytes()
    # Remove the brand, keeping all absolute offsets valid.
    unbranded = bytearray(raw[int.from_bytes(raw[:4], "big") :])
    p = unbranded.index(b"stco") + 12
    unbranded[p : p + 4] = (unbranded.index(b"mdat") + 4).to_bytes(4)
    _write_the_whole_length(unbranded)
    song = tmp_path / "unbranded.m4a"
    digest = _digest(song, bytes(unbranded))
    assert digest and pcm and decode_floats(ffmpeg, song) == pcm
    with pytest.raises(CodecMismatchError, match="ftyp"):
        require_mp4_writable(song)
    # Alter the edit list trim, not the compressed audio.
    unbranded[unbranded.index(b"elst") + 19] ^= 1
    assert _digest(song, bytes(unbranded)) != digest


@pytest.mark.parametrize("tag", [b"tkhd", b"mvhd", b"stts", b"mdhd", b"smhd"])
def test_lost_header_or_changed_duration_is_not_a_tag_edit(tmp_path: Path, tag: bytes):
    data = _legacy()
    damaged = data.replace(tag, b"free", 1)
    assert _digest(tmp_path / "broken.m4a", damaged) is None


def test_no_tag_only_result_for_changed_balance_or_unknown_playback_metadata(tmp_path: Path):
    path = tmp_path / "older.m4a"
    data = _legacy()
    digest = _digest(path, data)
    assert digest is not None
    balance = bytearray(data)
    balance[balance.index(b"smhd") + 8] = 1
    assert _digest(path, bytes(balance)) != digest
    assert _digest(path, data.replace(b"\xa9nam", b"----", 1)) is None


def test_partial_sample_table_cannot_authorize_a_comparison(tmp_path: Path):
    data = _legacy()
    i = data.index(b"stsc") + 16
    data = data[:i] + bytes(4) + data[i + 4 :]
    assert _digest(tmp_path / "older.m4a", data) is None


def test_only_header_dates_can_change_without_affecting_playback(tmp_path: Path):
    path = tmp_path / "old.m4a"
    data = _legacy()
    digest = _digest(path, data)
    assert digest
    for header in (b"tkhd", b"mvhd", b"mdhd"):
        updated = bytearray(data)
        updated[updated.index(header) + 15] ^= 1
        assert _digest(path, bytes(updated)) == digest
    for header, offset in ((b"mdhd", 23), (b"stsd", 4)):
        updated = bytearray(data)
        updated[updated.index(header) + offset] ^= 1
        assert _digest(path, bytes(updated)) is None


@pytest.mark.parametrize(
    ("tag", "offset"),
    [
        (b"hdlr", 4),
        (b"mp4a", 28),
        (b"esds", 4),
        (b"esds", 16),
        (b"esds", 10),
    ],
)
def test_reject_malformed_aac_descriptors(tmp_path: Path, tag: bytes, offset: int):
    data = bytearray(_legacy())
    data[data.index(tag) + offset] ^= 0x10
    assert _digest(tmp_path / "bad.m4a", bytes(data)) is None
