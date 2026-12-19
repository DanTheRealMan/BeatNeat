"""Zero-filled spans can also be lost audio. Check every available length claim."""

from dataclasses import replace

import pytest
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio.synthetic_media import mpeg_frames

_FRAME = mpeg_frames(layer=3, frames=1)
_AUDIO = _FRAME * 400
_XING = fx.xing_frame(_AUDIO, frame_count=None, byte_count=None)


def _vbri() -> bytes:
    header = bytearray(fx.vbri_stream()[:417])
    total = len(header) + len(_AUDIO)
    header[46:54] = total.to_bytes(4) + (400).to_bytes(4)
    header[54:62] = bytes.fromhex("0001000100040190")
    header[62:66] = total.to_bytes(4)
    return bytes(header)


def _lame() -> bytes:
    frame = bytearray(_FRAME)
    frame[36:40] = b"Info"
    frame[40:44] = (3).to_bytes(4)
    frame[44:52] = (400).to_bytes(4) + (len(_AUDIO) + len(frame)).to_bytes(4)
    frame[52:61] = b"LAME3.100"
    frame[80:84] = (len(_AUDIO) + len(frame)).to_bytes(4)
    return bytes(frame)


def _tlen(ms: int) -> bytes:
    text = b"\0" + str(ms).encode("ascii")
    frame = b"TLEN" + len(text).to_bytes(4) + bytes(2) + text
    return b"ID3\x03\0\0" + len(frame).to_bytes(4) + frame


def _with_gaps(header: bytes, frames: int = 400) -> bytes:
    return (
        header
        + _FRAME * 80
        + bytes(90)
        + _FRAME * 40
        + bytes(32)
        + _FRAME * (frames - 120)
        + b"TAG"
        + bytes(125)
    )


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_a_length_tag_alone_cannot_prove_a_gap_is_only_padding(missing: int) -> None:
    data = (
        _tlen(10_449)
        + _FRAME * 50
        + bytes(max(90, missing * len(_FRAME)))
        + _FRAME * (350 - missing)
    )
    layout = mhr.read_layout(data)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))
    assert "May be missing audio" in " ".join(diagnosis.messages())
    assert mhr.rebuild(data, layout).length_evidence == "unknown"


@pytest.mark.parametrize("kind", ["leading", "vbri", "gap", "zero_start", "header", "remnant"])
@pytest.mark.parametrize("extra", [-401, -50, 0, 1, 2, 3, 1200])
def test_every_new_repair_checks_a_length_tag_in_units_of_its_stream(kind: str, extra: int) -> None:
    # Allow two frames for delay and padding. This includes any unplayed first frame.
    data = {
        "leading": _FRAME[:96] + _AUDIO,
        "vbri": _vbri()[:58] + bytes.fromhex("0005") + _vbri()[60:] + _AUDIO,
        "gap": _FRAME * 50 + bytes(len(_FRAME)) + _FRAME * 350,
        "zero_start": bytes(5000) + _AUDIO,
        "header": _AUDIO,
        "remnant": b"stray" + _AUDIO,
    }[kind]
    claimed = max(0, 400 + extra)
    milliseconds = round(claimed * 1152 * 1000 / 44100)
    tag = _tlen(milliseconds)
    source = tag + data
    layout = mhr.read_layout(source)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(source))
    if extra > 2 and kind in {"leading", "gap", "zero_start"}:
        assert diagnosis.refusal == "audio_missing"
        assert "missing" in " ".join(diagnosis.messages())
        with pytest.raises(mhr.HeaderRepairError):
            mhr.rebuild(source, layout)
        return
    assert not diagnosis.refusal
    result = mhr.rebuild(source, layout)
    if extra > 2:
        assert result.data.startswith(tag)
        assert result.tlen_after_ms == milliseconds
        assert "May be missing audio" in " ".join(diagnosis.messages())
        assert (result.length_evidence == "unknown") == (kind == "vbri")
    elif kind not in {"gap", "zero_start"} and extra < -2:
        assert result.tlen_after_ms == round(layout.seconds * 1000)


@pytest.mark.parametrize("prefix", [_FRAME[:96], bytes(4097)])
def test_one_millisecond_past_two_frames_blocks_removal(prefix: bytes) -> None:
    limit = round(402 * 1152 * 1000 / 44100)
    source = _tlen(limit + 1) + prefix + _AUDIO
    layout = mhr.read_layout(source)
    assert layout is not None
    with pytest.raises(mhr.HeaderRepairError, match="missing"):
        mhr.rebuild(source, layout)


def test_a_long_length_tag_is_kept_even_if_only_the_actual_decode_reveals_the_difference() -> None:
    tag = _tlen(10449)
    source = tag + _AUDIO
    layout = mhr.read_layout(source)
    assert layout is not None
    result = mhr.rebuild(source, layout, decoded_seconds=8.3)
    assert result.data.startswith(tag)
    assert "8,300 ms" in result.document()["tlen_warning"]


def test_a_long_tag_and_a_prefix_too_large_to_be_a_remnant_block_the_trim() -> None:
    source = _tlen(60_029) + b"?" * 1050 + _AUDIO
    layout = mhr.read_layout(source, retain_zero_gaps=True)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal == "audio_missing"
    with pytest.raises(mhr.HeaderRepairError, match="missing"):
        mhr.rebuild(source, layout)


@pytest.mark.parametrize("gaps", [True, False])
def test_vbri_count_can_include_its_own_header(gaps: bool) -> None:
    header = _vbri()[:50] + (401).to_bytes(4) + _vbri()[54:]
    source = _with_gaps(header) if gaps else header + _AUDIO
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal is None


def test_one_extra_vbri_frame_must_also_fit_the_byte_count() -> None:
    header = _vbri()
    count = len(header) + len(_AUDIO) + len(_FRAME)
    source = header[:46] + count.to_bytes(4) + (401).to_bytes(4) + header[54:] + _AUDIO
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal == "header_claims_longer_stream"


@pytest.mark.parametrize("delta", [0, 1])
def test_an_earlier_repair_cannot_show_the_gap_was_only_padding(delta: int) -> None:
    count = len(_AUDIO) + len(_XING) + 122 + delta
    source = _with_gaps(fx.xing_frame(_AUDIO, frame_count=None, byte_count=count))
    layout = mhr.read_layout(source)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(source))
    if delta:
        assert diagnosis.refusal == "audio_missing"
    else:
        assert diagnosis.repairable
        assert mhr.rebuild(source, layout).length_evidence == "unknown"


@pytest.mark.parametrize("frames,extra", [(0, 0), (400, 122), (0, 122), (400, None)])
def test_both_frame_and_gap_exclusive_byte_counts_must_agree(
    frames: int, extra: int | None
) -> None:
    size = len(_AUDIO) + len(_XING) + extra if extra is not None else 0
    source = _with_gaps(fx.xing_frame(_AUDIO, frame_count=frames, byte_count=size))
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.rebuild(source, layout).length_evidence == "unknown"


def test_a_matching_lame_music_length_cannot_outvote_a_byte_count_including_gaps() -> None:
    header = _lame()
    size = len(_AUDIO) + len(header) + 122
    source = _with_gaps(header[:48] + size.to_bytes(4) + header[52:])
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.rebuild(source, layout).length_evidence == "unknown"


@pytest.mark.parametrize("gap", [27, len(_XING), len(_XING) + 1])
def test_byte_count_from_first_audio_frame_including_a_gap_is_ambiguous(gap: int) -> None:
    header = fx.xing_frame(_AUDIO, frame_count=None, byte_count=len(_AUDIO) + gap)
    source = header + _FRAME * 40 + bytes(gap) + _FRAME * 360
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.rebuild(source, layout).length_evidence == "unknown"


@pytest.mark.parametrize("split", [False, True])
def test_only_some_gaps_may_have_been_present_when_the_counts_were_written(split: bool) -> None:
    sizes = [len(_XING) - 5, 5] if split else [len(_XING)]
    source = _XING + b"".join(_FRAME * 40 + bytes(size) for size in [*sizes, 80])
    source += _FRAME * (400 - 40 * (len(sizes) + 1))
    layout = mhr.read_layout(source)
    assert layout is not None
    assert mhr.rebuild(source, layout).length_evidence == "unknown"


@pytest.mark.parametrize("side_info", [False, True])
def test_a_gap_cannot_bypass_vbri_replacement_or_header_checks(side_info: bool) -> None:
    header = bytearray(_vbri())
    header[58:60] = (5).to_bytes(2)
    if side_info:
        header[4] = 1
    original = _with_gaps(bytes(header))
    layout = mhr.read_layout(original)
    assert layout is not None
    if side_info:
        with pytest.raises(mhr.HeaderRepairError, match="VBRI"):
            mhr.rebuild(original, layout)
        return
    result = mhr.rebuild(original, layout)
    assert result.header_kind == "Info" and result.header_action == "replaced"
    assert mhr.verify_rebuild(original, layout, result)["verified"]
    tampered = bytearray(result.data)
    tampered[92] ^= 1
    changed = replace(result, data=bytes(tampered))
    assert not mhr.verify_rebuild(original, layout, changed)["verified"]


@pytest.mark.parametrize("header", [_XING, _vbri(), _lame()], ids=["xing", "vbri", "lame"])
def test_matching_length_removes_only_interframe_zeros_and_keeps_the_header(header: bytes) -> None:
    data = _with_gaps(header)
    layout = mhr.read_layout(data)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))
    assert diagnosis.repairable and "zero_gaps" in diagnosis.problems
    rebuilt = mhr.rebuild(data, layout)
    assert rebuilt.data == header + _AUDIO + b"TAG" + bytes(125)
    assert rebuilt.document()["length_evidence"] == "matches"
    assert [hit["bytes"] for hit in rebuilt.document()["damage"]] == [90, 32]
    assert mhr.verify_rebuild(data, layout, rebuilt)["verified"]
    tampered = bytearray(rebuilt.data)
    tampered[len(header) + len(_FRAME) * 111 + 53] ^= 1
    assert not mhr.verify_rebuild(data, layout, replace(rebuilt, data=bytes(tampered)))["verified"]


@pytest.mark.parametrize(
    "claim", ["xing_frames", "xing_bytes", "vbri_frames", "vbri_bytes", "lame_bytes", "tlen"]
)
def test_any_claim_of_missing_audio_prevents_a_cosmetic_gap_repair(claim: str) -> None:
    header = bytearray(_vbri() if claim.startswith("vbri") else _lame())
    if claim == "tlen":
        header = bytearray(_tlen(13_649)) + header
    elif claim.endswith("frames"):
        offset = 50 if claim.startswith("vbri") else 44
        header[offset : offset + 4] = (522).to_bytes(4)
    else:
        offset = {"xing_bytes": 48, "vbri_bytes": 46, "lame_bytes": 80}[claim]
        header[offset : offset + 4] = (len(_AUDIO) + len(header) + 51_200).to_bytes(4)
    data = _with_gaps(bytes(header))
    layout = mhr.read_layout(data)
    assert layout is not None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))
    assert diagnosis.refusal == "audio_missing"
    message = " ".join(diagnosis.messages())
    assert "3.2 s" in message and "0:02" in message and "complete copy" in message
    with pytest.raises(mhr.HeaderRepairError):
        mhr.rebuild(data, layout)


def test_padding_after_the_last_frame_is_neither_a_gap_nor_damaged_audio() -> None:
    data = _XING + _AUDIO + bytes(100) + b"TAG" + bytes(125)
    layout = mhr.read_layout(data)
    assert layout is not None and layout.trailing_bytes == 100
    assert not layout.damage and layout.manual_repair is None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))
    assert not diagnosis.problems and diagnosis.refusal is None


@pytest.mark.parametrize("header", [b"", _XING], ids=["audio", "header"])
@pytest.mark.parametrize("size", [4096, 4097, 126828])
def test_zeros_before_the_first_frame_need_a_choice_beyond_padding(
    header: bytes, size: int
) -> None:
    original = bytes(size) + header + _AUDIO
    for automatic in (True, False):
        layout = mhr.read_layout(original, retain_zero_gaps=automatic)
        assert layout is not None
        if size <= 4096:
            assert layout.manual_repair is None
            continue
        assert layout.manual_repair == "remove_zero_gaps"
        rebuilt = mhr.rebuild(original, layout)
        assert rebuilt.data == header + _AUDIO
        assert rebuilt.length_evidence == "unknown" and rebuilt.dropped_leading_bytes == size
        assert f"{size:,} bytes" in rebuilt.damage[0].message()
        assert mhr.verify_rebuild(original, layout, rebuilt)["verified"]
        changed = replace(rebuilt, data=b"x" + rebuilt.data)
        assert not mhr.verify_rebuild(original, layout, changed)["verified"]


def test_a_long_zero_prefix_disguised_with_other_junk_cannot_be_auto_removed() -> None:
    source = _tlen(10_449) + bytes(5000) + b"stray" + _AUDIO
    layout = mhr.read_layout(source, retain_zero_gaps=True)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(source)).refusal


def test_nonzero_bytes_in_a_healthy_stream_are_kept_and_never_become_a_gap_repair() -> None:
    data = _XING + _FRAME * 30 + b"\x00\x01\x00" + _FRAME * 370
    layout = mhr.read_layout(data)
    assert layout is not None and layout.manual_repair is None
    diagnosis = mhr.diagnose(layout, mhr.reader_view(data))
    assert not diagnosis.problems and not diagnosis.refusal
    assert mhr.rebuild(data, layout).data.endswith(data[len(_XING) :])


@pytest.mark.parametrize("where", ["after_header", "too_many"])
def test_a_zero_gap_requires_intact_audio_frames_on_both_sides(where: str) -> None:
    audio = {
        "after_header": bytes(100) + _AUDIO,
        "too_many": (_FRAME * 10 + bytes(12)) * 21 + _FRAME * 190,
    }[where]
    data = _XING + audio + b"TAG" + bytes(125)
    layout = mhr.read_layout(data)
    assert layout is not None and layout.vbr is not None
    assert not mhr.diagnose(layout, mhr.reader_view(data)).repairable
    with pytest.raises(mhr.HeaderRepairError):
        mhr.rebuild(data, layout)


@pytest.mark.parametrize("body", [b"\0\xb2", b"\0" + b"1" * 4500], ids=["unicode", "oversized"])
def test_invalid_length_tag_cannot_abort_a_batch_or_prove_a_gap_safe(body: bytes) -> None:
    frame = b"TLEN" + len(body).to_bytes(4) + bytes(2) + body
    size = bytes((0, 0, len(frame) >> 7, len(frame) & 127))
    data = b"ID3\x03\0\0" + size + frame + _with_gaps(_XING)
    layout = mhr.read_layout(data)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(data)).refusal == "length_unverified"


def test_legacy_id3_length_cannot_go_unchecked_even_if_the_frame_count_agrees() -> None:
    # ID3v2.2 calls its length frame TLE and uses a three-byte frame length.
    length = b"TLE\x00\x00\x06\x0013649"
    data = b"ID3\x02\0\0" + len(length).to_bytes(4) + length + _with_gaps(_XING)
    layout = mhr.read_layout(data)
    assert layout is not None
    assert mhr.diagnose(layout, mhr.reader_view(data)).refusal == "length_unverified"
    with pytest.raises(mhr.HeaderRepairError):
        mhr.rebuild(data, layout)


def test_retaining_a_gap_and_legacy_tag_does_not_require_parsing_old_length_frames() -> None:
    length = b"TLE\x00\x00\x06\x0013649"
    tag = b"ID3\x02\0\0" + len(length).to_bytes(4) + length
    body = _with_gaps(b"")
    # A missing VBR header may be added, but neither the old tag nor the gaps may change.
    variable = mpeg_frames(layer=3, frames=10, kbps=192)
    source = tag + variable + body
    layout = mhr.read_layout(source, retain_zero_gaps=True)
    assert layout is not None and layout.manual_repair is None
    assert mhr.diagnose(layout, mhr.reader_view(source)).repairable
    rebuilt = mhr.rebuild(source, layout)
    assert rebuilt.data.startswith(tag) and rebuilt.data.endswith(variable + body)
    assert mhr.verify_rebuild(source, layout, rebuilt)["verified"]


def test_protected_frames_with_a_checksum_error_cannot_prove_a_gap_safe() -> None:
    _, damaged = fx.protected_cbr()
    cut = len(damaged) // 2
    data = damaged[:cut] + bytes(13) + damaged[cut:]
    layout = mhr.read_layout(data)
    assert layout is not None and layout.mpeg_crc_patches and layout.gap_bytes == 13
    for checksums in (True, False):
        diagnosis = mhr.diagnose(layout, mhr.reader_view(data), repair_checksums=checksums)
        assert diagnosis.refusal == "damaged_audio_frames"
        with pytest.raises(mhr.HeaderRepairError):
            mhr.rebuild(data, layout, repair_checksums=checksums)
