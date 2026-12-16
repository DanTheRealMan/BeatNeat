"""Synthetic MP3 stream header and checksum repair regressions."""

from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.audio import decoded_audio
from beatneat.audio import mpeg_header_repair as mhr


def test_vbri_repairs_small_count_drift_and_rebuilds_seek_entries() -> None:
    tag, trailer = fx.tag_bytes(), fx.id3v1()
    source = tag + fx.vbri_stream() + trailer
    layout = mhr.read_layout(source)
    assert layout is not None and layout.vbr is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(source))
    assert "vbr_header_bytes_wrong" in diagnosis.problems
    assert diagnosis.repairable

    result = mhr.rebuild(source, layout)
    assert result.header_kind == "VBRI" and result.header_action == "patched"
    assert result.data[: layout.first_frame + 46] == source[: layout.first_frame + 46]
    assert result.data[layout.first_frame + 62 : layout.first_frame + 66] == bytes.fromhex(
        "08250684"
    )
    assert result.data[layout.frames_start :] == source[layout.frames_start :]
    assert mhr.verify_rebuild(source, layout, result)["verified"]


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        pytest.param(fx.vbri_stream(version=2), "vbri_layout", id="unknown-version"),
        pytest.param(fx.vbri_stream(table_width=5), "vbri_layout", id="invalid-entry-width"),
        pytest.param(fx.vbri_stream()[:-3], "vbri_incomplete_stream", id="partial-final-frame"),
    ],
)
def test_vbri_leaves_ambiguous_or_damaged_streams_untouched(data: bytes, reason: str) -> None:
    layout = mhr.read_layout(data)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))
    assert diagnosis.refusal == reason
    with pytest.raises(mhr.HeaderRepairError) as error:
        mhr.rebuild(data, layout)
    assert error.value.code == reason


def test_crc_only_repair_preserves_tags_header_and_every_other_audio_byte(tmp_path: Path) -> None:
    good, damaged = fx.protected_cbr()
    tag, trailer = fx.tag_bytes(), fx.id3v1()
    source = tag + damaged + trailer
    layout = mhr.read_layout(source)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(source))
    assert diagnosis.problems == ("mpeg_crc_mismatch",)
    assert diagnosis.repairable

    rebuilt = mhr.rebuild(source, layout)
    assert rebuilt.document()["mpeg_checksums_repaired"] == 1
    assert rebuilt.data == tag + good + trailer
    assert mhr.verify_rebuild(source, layout, rebuilt)["verified"]

    if fx.has_ffmpeg():
        original = fx.write(tmp_path / "source.mp3", source)
        repaired = fx.write(tmp_path / "repaired.mp3", rebuilt.data)
        before_pcm, _errors = fx.decode(original)
        assert before_pcm and fx.decode(repaired) == (before_pcm, 0)
        ffmpeg = fx.FFMPEG
        assert ffmpeg is not None
        strict_before = decoded_audio.decode_audio(
            original,
            ffmpeg=ffmpeg,
            sample_format="f32le",
            channels=2,
            sample_rate=layout.sample_rate,
            require_valid_frame_checksums=True,
        )
        assert not strict_before.clean

    tampered = bytearray(rebuilt.data)
    tampered[layout.frame_offsets[-1] + 40] ^= 1
    assert not mhr.verify_rebuild(source, layout, replace(rebuilt, data=bytes(tampered)))[
        "verified"
    ]
