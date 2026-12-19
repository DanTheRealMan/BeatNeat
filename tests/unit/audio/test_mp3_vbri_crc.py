"""Synthetic MP3 stream header and checksum repair regressions."""

from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.audio import decoded_audio
from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio.synthetic_media import mpeg_frames


@pytest.mark.parametrize("missing", [2, 674])
def test_vbri_truncated_by_less_than_ten_percent_keeps_its_length_evidence(missing: int) -> None:
    # A valid table for 7,658 frames. Losing the final 674 frames makes it impossible
    # to rebuild in place, but losing just two would still fit the same table.
    frame = mpeg_frames(layer=3, frames=1)
    header = bytearray(frame)
    header[36:46] = b"VBRI" + bytes.fromhex("000104000050")
    header[46:54] = (7659 * len(frame)).to_bytes(4) + (7658).to_bytes(4)
    header[54:62] = bytes.fromhex("004d000100040064")
    entries = [101, *([100] * 75), 58]
    header[62 : 62 + len(entries) * 4] = b"".join((n * len(frame)).to_bytes(4) for n in entries)
    audio = frame * (7658 - missing)
    source = bytes(header) + audio
    layout = mhr.read_layout(source)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(source))
    assert diagnosis.refusal == "header_claims_longer_stream"
    message = " ".join(diagnosis.messages())
    assert ("17.6 s" if missing == 674 else "52.24 ms") in message
    assert "complete copy" in message
    with pytest.raises(mhr.HeaderRepairError):
        mhr.rebuild(source, layout)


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
        pytest.param(fx.vbri_stream(shrink=900), "header_claims_shorter_stream", id="joined"),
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


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        (54, 0xFFFF),  # entries would run into the audio
        (56, 0),  # no scale
        (56, 17),  # existing frame positions do not fit the scale
        (58, 5),  # invalid entry width
        (58, 1),  # valid width but too small for the offsets
        (60, 3),  # the entries do not cover the whole stream
    ],
)
def test_unusable_vbri_table_gets_a_verified_info_frame(offset: int, value: int) -> None:
    damaged = bytearray(fx.vbri_stream())
    damaged[offset : offset + 2] = value.to_bytes(2, "big")
    original = bytes(damaged)
    layout = mhr.read_layout(original)
    assert layout is not None and layout.vbr is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(original))
    assert diagnosis.repairable and "vbri_seek_table_wrong" in diagnosis.problems
    result = mhr.rebuild(original, layout)
    assert (result.header_kind, result.header_action) == ("Info", "replaced")
    assert result.data[result.result_audio_from :] == original[layout.frames_start :]
    assert mhr.verify_rebuild(original, layout, result)["verified"]
    changed = bytearray(result.data)
    changed[88] ^= 1  # seek table, outside the audio and the frame and byte counts
    assert not mhr.verify_rebuild(original, layout, replace(result, data=bytes(changed)))[
        "verified"
    ]


@pytest.mark.parametrize(
    ("offset", "replacement", "reason"),
    [
        (46, bytes(8), "vbri_layout"),  # no proof that decoders skip it
        (50, (100).to_bytes(4, "big"), "header_claims_longer_stream"),
        (46, (1).to_bytes(4, "big"), "header_claims_shorter_stream"),
        (4, b"\x01", "vbri_layout"),  # non-empty side information could carry audio
    ],
)
def test_malformed_vbri_never_bypasses_stream_guards(
    offset: int, replacement: bytes, reason: str
) -> None:
    damaged = bytearray(fx.vbri_stream(table_width=5))
    damaged[offset : offset + len(replacement)] = replacement
    original = bytes(damaged)
    layout = mhr.read_layout(original)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(original)).refusal == reason
    with pytest.raises(mhr.HeaderRepairError) as refused:
        mhr.rebuild(original, layout)
    assert refused.value.code == reason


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
