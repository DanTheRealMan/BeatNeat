"""A decoder can play the start of a cut-short file and exit successfully without a warning."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.write_readiness import media_write_refusal
from beatneat.audio import decode_verify
from beatneat.audio.ape_media import ApeStructureError
from beatneat.audio.quality_analysis import _Run
from beatneat.audio.synthetic_media import matroska_bytes
from beatneat.audio.wavpack_media import wavpack_is_hybrid, wavpack_is_lossless
from beatneat.domain.decode_verify import DecodeMeasurement, verdict


def _play_start(
    path: Path, monkeypatch: pytest.MonkeyPatch, *, failed: bool = False
) -> DecodeMeasurement:
    """Half a second of 16-bit PCM at the requested rate and channel count."""

    def play(command: list[str], **options: Any) -> _Run:
        rate = int(command[command.index("-ar") + 1])
        channels = int(command[command.index("-ac") + 1])
        options["on_stdout"](b"\x00\x20" * (rate * channels // 2))
        return _Run(returncode=1 if failed else 0, opened=True)

    monkeypatch.setattr(decode_verify, "_run", play)
    return decode_verify.verify_file(path, ffmpeg="fake")


def _wavpack(total: int, *, flags: int = (9 << 23) | 0x1805) -> bytes:
    # The header declares a 44.1 kHz mono stream. The first block should hold a second.
    header = struct.pack("<4sIHBBIIIII", b"wvpk", 1024, 0x410, 0, 0, total, 0, 44100, flags, 0)
    return header + bytes(1000)


@pytest.mark.parametrize("extension", [".WV", ".mka", ".MKV", ".webm"])
def test_a_clean_partial_decode_is_compared_with_the_intact_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extension: str
) -> None:
    path = tmp_path / ("cut" + extension)
    if extension == ".WV":
        data = _wavpack(7 * 44_100)
    else:
        doc_type = "webm" if extension == ".webm" else "matroska"
        data = matroska_bytes(seconds=7, doc_type=doc_type)
    cut = data[: len(data) // 3]
    path.write_bytes(cut)
    measurement = _play_start(path, monkeypatch)
    assert measurement.status == "decoded" and not measurement.decode_errors
    assert measurement.decoded_seconds == 0.5
    assert measurement.header_seconds == 7
    assert measurement.short_seconds == 6.5
    judged = verdict(DecodeMeasurement.from_document(measurement.document()))
    assert judged.verdict == "damaged"
    assert judged.findings[0].code == "decoded_short"
    assert "6.5 s" in judged.summary
    assert verdict(measurement, "lenient").verdict == "attention"
    assert _play_start(path, monkeypatch, failed=True).failed
    assert media_write_refusal(path) is not None
    assert path.read_bytes() == cut


def test_wavpack_separates_an_unknown_total_from_a_short_playing_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "song.wv"
    path.write_bytes(_wavpack(105_840)[:300])
    short = _play_start(path, monkeypatch)
    assert short.header_seconds == 2.4 and short.short_seconds == 1.9
    assert verdict(short).verdict == "attention"
    assert verdict(short, "strict").verdict == "damaged"
    metadata = struct.pack("<4sIHBBIIIII", b"wvpk", 24, 0x410, 0, 0, 0, 0, 0, 0, 0)
    path.write_bytes(metadata + _wavpack(105_840)[:300])
    assert _play_start(path, monkeypatch).header_seconds == 2.4
    with pytest.raises(ApeStructureError):
        wavpack_is_hybrid(path)
    assert not wavpack_is_lossless(path)
    for data in (
        _wavpack(0xFFFFFFFF),
        _wavpack(0xFFFFFFFF)[:300],
        _wavpack(0)[:300],
        _wavpack(105_840)[:31],
        _wavpack(105_840, flags=(15 << 23) | 0x1805)[:300],
        _wavpack(105_840)[:10] + b"\x01" + _wavpack(105_840)[11:300],
        b"junk" + _wavpack(105_840)[4:300],
    ):
        path.write_bytes(data)
        unknown = _play_start(path, monkeypatch)
        assert unknown.header_seconds is None
        assert not verdict(unknown).findings


def test_webm_needs_a_complete_unambiguous_duration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "song.webm"
    data = matroska_bytes(doc_type="webm", seconds=7)
    path.write_bytes(data[: len(data) // 3])
    assert _play_start(path, monkeypatch).header_seconds == 7
    for options in (
        {"duration": False},
        {"duration_ms": float("nan")},
        {"video": True},
        {"second_audio": True},
    ):
        data = matroska_bytes(doc_type="webm", seconds=7, **options)
        path.write_bytes(data[: len(data) // 3])
        unknown = _play_start(path, monkeypatch)
        assert unknown.header_seconds is None
        assert not verdict(unknown).findings
    path.write_bytes(data[: data.index(b"\x44\x89") + 5])
    assert _play_start(path, monkeypatch).header_seconds is None
    crc = matroska_bytes(doc_type="webm", seconds=7, crc=True)
    path.write_bytes(crc[: len(crc) // 3])
    assert _play_start(path, monkeypatch).header_seconds == 7
    path.write_bytes(path.read_bytes().replace(struct.pack(">d", 7000), struct.pack(">d", 9000)))
    assert _play_start(path, monkeypatch).header_seconds is None
