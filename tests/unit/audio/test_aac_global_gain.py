"""Lossless AAC-LC gain on generated M4A files: the parse, the staged bytes and the decode proof."""

from __future__ import annotations

import hashlib
import math
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from tests.unit.audio.aac_gain_support import (
    HE_AAC_CONFIG,
    decode_floats,
    encode_m4a,
    first_window_sequences,
    require_ffmpeg,
    with_decoder_config,
)

from beatneat.audio.aac_global_gain import (
    AAC_GAIN_STEP_DB,
    HE_AAC_REFUSAL,
    REFERENCE_LEVEL_REFUSAL,
    AacGainCancelled,
    AacGainError,
    apply_steps,
    parse_audio_specific_config,
    parse_frame,
    plan_aac_gain,
    stage_aac_gain,
    survey_aac_gain,
    verify_aac_gain,
    write_aac_gain_copy,
)
from beatneat.audio.lossless_codec import CompletedRun
from beatneat.audio.mp3_frame_gain import MP3_GAIN_STEP_DB
from beatneat.audio.mp4_samples import read_mp4_audio_layout
from beatneat.audio.synthetic_media import mp4_aac_bytes


def _bits(*fields: tuple[int, int]) -> bytes:
    """Pack ``(value, width)`` fields MSB first, padded with zeros to whole bytes."""

    value = width = 0
    for field, size in fields:
        value = value << size | field
        width += size
    pad = -width % 8
    return (value << pad).to_bytes((width + pad) // 8, "big")


def _silent_mono_frame(*fill: tuple[int, int]) -> bytes:
    """One single channel element with no bands, then an optional fill element, then END."""

    channel = [(0, 3), (0, 4), (100, 8), (0, 1), (0, 2), (0, 1), (0, 6), (0, 1)]
    tools = [(0, 1), (0, 1), (0, 1)]  # no pulse data, noise shaping or gain control
    return _bits(*channel, *tools, *fill, (7, 3))


@pytest.fixture(scope="module")
def ffmpeg() -> str:
    return require_ffmpeg()


@pytest.fixture(scope="module")
def stereo(tmp_path_factory: pytest.TempPathFactory, ffmpeg: str) -> Path:
    return encode_m4a(ffmpeg, tmp_path_factory.mktemp("aac") / "Stereo.m4a")


def test_the_step_is_mp3_frame_gain_step() -> None:
    assert AAC_GAIN_STEP_DB == MP3_GAIN_STEP_DB == pytest.approx(1.50515, abs=1e-5)


@pytest.mark.parametrize(
    "rate,channels,clicks",
    [(44_100, 1, True), (48_000, 2, True), (44_100, 2, False), (48_000, 1, False)],
)
def test_every_frame_parses_to_its_last_byte(
    tmp_path: Path, ffmpeg: str, rate: int, channels: int, clicks: bool
) -> None:
    source = encode_m4a(
        ffmpeg, tmp_path / "Source.m4a", rate=rate, channels=channels, clicks=clicks
    )
    data = source.read_bytes()

    survey = survey_aac_gain(source)

    layout = read_mp4_audio_layout(data)
    assert survey.frame_count == len(layout.samples) > 40
    assert (survey.sample_rate, survey.channels) == (rate, channels)
    assert survey.source_sha256 == hashlib.sha256(data).hexdigest()
    assert survey.headroom_up > 10 and survey.headroom_down > 10
    windows = set(first_window_sequences(data))
    assert 0 in windows
    if clicks:
        # Transients make the encoder switch to start, eight-short and stop windows.
        assert {1, 2, 3} <= windows
    assert source.read_bytes() == data


@pytest.mark.parametrize(
    "rate,channels,steps", [(44_100, 2, 2), (48_000, 2, -3), (44_100, 1, -1), (48_000, 1, 4)]
)
def test_gain_steps_scale_every_decoded_sample_and_change_only_the_gain_bits(
    tmp_path: Path, ffmpeg: str, rate: int, channels: int, steps: int
) -> None:
    source = encode_m4a(ffmpeg, tmp_path / "Source.m4a", rate=rate, channels=channels)
    original = source.read_bytes()
    stage = tmp_path / "Stage.m4a"
    plan = plan_aac_gain(source, steps)

    result = stage_aac_gain(source, stage, plan, ffmpeg=ffmpeg)

    written = stage.read_bytes()
    assert len(written) == len(original) and written != original
    assert source.read_bytes() == original
    assert read_mp4_audio_layout(written).samples == read_mp4_audio_layout(original).samples
    assert hashlib.sha256(written).hexdigest() == result.staged_sha256 == plan.staged_sha256
    # Every changed bit lies inside one of the planned 8-bit global gains.
    allowed = {offset + bit for offset in plan.offsets for bit in range(8)}
    changed = int.from_bytes(original, "big") ^ int.from_bytes(written, "big")
    total = len(original) * 8
    changed_bits = {total - 1 - bit for bit in range(changed.bit_length()) if changed >> bit & 1}
    assert changed_bits and changed_bits <= allowed
    # The changed frames still parse, with every used gain moved by exactly the steps.
    restaged = plan_aac_gain(stage, -steps)
    assert list(restaged.offsets) == list(plan.offsets)
    assert list(restaged.gains) == [gain + steps for gain in plan.gains]
    # An independent decode: every sample is the original times the gain.
    before, after = decode_floats(ffmpeg, source), decode_floats(ffmpeg, stage)
    factor = 2.0 ** (steps / 4)
    assert len(before) == len(after) == result.sample_frames * channels
    worst = max(abs(b - a * factor) for a, b in zip(before, after, strict=True))
    assert worst <= 2e-6
    assert result.maximum_error == pytest.approx(worst, abs=1e-12)
    assert max(abs(value) for value in before) > 0.1
    assert (result.sample_rate, result.channels) == (rate, channels)


def test_a_frame_moves_by_whole_steps_within_its_headroom(stereo: Path) -> None:
    data = stereo.read_bytes()
    offset, size = read_mp4_audio_layout(data).samples[10]
    frame = data[offset : offset + size]
    parsed = parse_frame(frame, 4, 2)
    assert len(parsed.offsets) == 2

    raised = apply_steps(frame, parsed, 1)

    again = parse_frame(raised, 4, 2)
    assert len(raised) == len(frame)
    assert again.offsets == parsed.offsets
    assert again.gains == tuple(gain + 1 for gain in parsed.gains)
    assert (again.headroom_up, again.headroom_down) == (
        parsed.headroom_up - 1,
        parsed.headroom_down + 1,
    )
    with pytest.raises(AacGainError, match="out of range"):
        apply_steps(frame, parsed, parsed.headroom_up + 1)
    with pytest.raises(AacGainError, match="out of range"):
        apply_steps(frame, parsed, -parsed.headroom_down - 1)


def test_the_file_headroom_limits_the_plan(stereo: Path) -> None:
    survey = survey_aac_gain(stereo)
    assert plan_aac_gain(stereo, survey.headroom_up).steps == survey.headroom_up

    with pytest.raises(AacGainError, match=f"allow \\+{survey.headroom_up} to"):
        plan_aac_gain(stereo, survey.headroom_up + 1)
    with pytest.raises(AacGainError, match="allow"):
        plan_aac_gain(stereo, -survey.headroom_down - 1)


@pytest.mark.parametrize("steps", [True, 0, 1.5, 256, -256])
def test_a_nonzero_whole_step_is_required(stereo: Path, steps) -> None:
    with pytest.raises(AacGainError, match="whole"):
        plan_aac_gain(stereo, steps)


@pytest.mark.parametrize(
    "config,message",
    [
        (_bits((2, 5), (4, 4), (2, 4), (0, 3)), None),
        (_bits((2, 5), (3, 4), (1, 4), (0, 3)), None),
        (_bits((5, 5), (4, 4), (2, 4), (7, 4), (2, 5), (0, 3)), HE_AAC_REFUSAL),
        (_bits((29, 5), (4, 4), (2, 4), (7, 4), (2, 5), (0, 3)), HE_AAC_REFUSAL),
        (HE_AAC_CONFIG, HE_AAC_REFUSAL),
        (_bits((1, 5), (4, 4), (2, 4), (0, 3)), "object type 1"),
        (_bits((2, 5), (4, 4), (0, 4), (0, 3)), "program config"),
        (_bits((2, 5), (4, 4), (2, 4), (4, 3)), "960-sample"),
        (_bits((2, 5), (4, 4), (2, 4), (1, 3)), "not plain AAC-LC"),
        (_bits((2, 5), (13, 4), (2, 4), (0, 3)), "reserved"),
        (b"\x12", "incomplete"),
    ],
)
def test_only_an_aac_lc_configuration_is_accepted(config: bytes, message: str | None) -> None:
    if message is None:
        assert parse_audio_specific_config(config).channel_configuration in {1, 2}
    else:
        with pytest.raises(AacGainError, match=message.replace("(", r"\(").replace(")", r"\)")):
            parse_audio_specific_config(config)


def test_an_explicitly_absent_sbr_extension_stays_aac_lc() -> None:
    config = _bits((2, 5), (4, 4), (2, 4), (0, 3), (0x2B7, 11), (5, 5), (0, 1))

    assert parse_audio_specific_config(config).sample_rate == 44_100


def test_an_sbr_fill_element_is_refused_as_he_aac() -> None:
    plain = parse_frame(_silent_mono_frame(), 4, 1)
    # A channel whose bands are all zero doesn't use its global gain, which then stays put.
    assert (plain.offsets, plain.headroom_up, plain.headroom_down) == ((), 255, 255)
    harmless = _silent_mono_frame((6, 3), (2, 4), (1, 4), (0, 12))
    assert parse_frame(harmless, 4, 1).offsets == ()

    for extension in (13, 14):
        sbr = _silent_mono_frame((6, 3), (2, 4), (extension, 4), (0, 12))
        with pytest.raises(AacGainError) as refused:
            parse_frame(sbr, 4, 1)
        assert str(refused.value) == HE_AAC_REFUSAL


@pytest.mark.parametrize(
    "frame,message",
    [
        (_silent_mono_frame() + b"\x00", "last byte"),
        (_silent_mono_frame()[:-1], "ends early|last byte"),
        (_bits((2, 3), (7, 3)), "coupling"),
        (_bits((5, 3), (7, 3)), "program config"),
        (_bits((7, 3)), "channel elements"),
    ],
)
def test_a_frame_the_parse_cannot_account_for_is_refused(frame: bytes, message: str) -> None:
    with pytest.raises(AacGainError, match=message):
        parse_frame(frame, 4, 1)


def test_the_declared_channel_layout_must_match(stereo: Path) -> None:
    data = stereo.read_bytes()
    offset, size = read_mp4_audio_layout(data).samples[3]

    with pytest.raises(AacGainError, match="channel elements"):
        parse_frame(data[offset : offset + size], 4, 1)


def test_an_he_aac_file_is_refused_before_any_frame(tmp_path: Path, stereo: Path) -> None:
    source = tmp_path / "HE-AAC.m4a"
    source.write_bytes(with_decoder_config(stereo.read_bytes(), HE_AAC_CONFIG))

    with pytest.raises(AacGainError) as refused:
        survey_aac_gain(source)
    assert str(refused.value) == HE_AAC_REFUSAL


def test_a_corrupt_or_truncated_file_is_refused_and_left_alone(tmp_path: Path, stereo: Path):
    data = stereo.read_bytes()
    offset, size = read_mp4_audio_layout(data).samples[20]
    corrupt = tmp_path / "Corrupt.m4a"
    corrupt.write_bytes(data[:offset] + b"\xff" * size + data[offset + size :])
    truncated = tmp_path / "Truncated.m4a"
    truncated.write_bytes(data[: len(data) - 200])
    placeholder = tmp_path / "Placeholder.m4a"
    placeholder.write_bytes(mp4_aac_bytes(seconds=0.5))
    fragmented = tmp_path / "Fragmented.m4a"
    fragmented.write_bytes(mp4_aac_bytes(seconds=0.5, fragmented=True))
    before = {path: path.read_bytes() for path in (corrupt, truncated, placeholder, fragmented)}

    with pytest.raises(AacGainError, match="Frame 21 of the AAC audio"):
        survey_aac_gain(corrupt)
    with pytest.raises(AacGainError, match=r"movie box|sample tables"):
        survey_aac_gain(truncated)
    with pytest.raises(AacGainError, match="Frame 1 of the AAC audio"):
        plan_aac_gain(placeholder, 1)
    with pytest.raises(AacGainError, match="fragmented"):
        survey_aac_gain(fragmented)
    assert {path: path.read_bytes() for path in before} == before


def test_a_stale_plan_or_an_existing_stage_keeps_every_byte(tmp_path: Path, stereo: Path):
    source = tmp_path / "Source.m4a"
    source.write_bytes(stereo.read_bytes())
    original = source.read_bytes()
    plan = plan_aac_gain(source, -2)
    stage = tmp_path / "Stage.m4a"
    source.write_bytes(original[:-1] + bytes((original[-1] ^ 1,)))

    with pytest.raises(AacGainError, match="changed"):
        write_aac_gain_copy(source, stage, plan)
    assert not stage.exists()

    source.write_bytes(original)
    stage.write_bytes(b"occupied")
    with pytest.raises(AacGainError, match="already exists"):
        write_aac_gain_copy(source, stage, plan)
    assert stage.read_bytes() == b"occupied"
    assert source.read_bytes() == original


def test_verification_checks_the_exact_staged_bytes(tmp_path: Path, stereo: Path) -> None:
    stage = tmp_path / "Stage.m4a"
    plan = plan_aac_gain(stereo, 2)
    write_aac_gain_copy(stereo, stage, plan)
    changed = stage.read_bytes()[:-1] + b"!"
    stage.write_bytes(changed)

    with pytest.raises(AacGainError, match="changed"):
        verify_aac_gain(stereo, stage, plan, ffmpeg="unused")
    assert stage.read_bytes() == changed


@pytest.mark.parametrize(
    "fault,message",
    [
        ("altered", "uniform gain"),
        ("shortened", "sample count"),
        ("extended", "sample count"),
        ("nonfinite", "invalid audio"),
        ("unclean", "clean decode"),
    ],
)
def test_the_complete_pcm_comparison_refuses_any_unproved_change(
    tmp_path: Path, stereo: Path, monkeypatch: pytest.MonkeyPatch, fault: str, message: str
) -> None:
    stage = tmp_path / "Stage.m4a"
    plan = plan_aac_gain(stereo, -4)
    expected = [0.25, -0.125, 0.5, 0.0625] * 3000

    def decode(command, *, timeout, on_stdout, is_cancelled):
        values = expected.copy()
        if str(stage) in command:
            values = [value / 2 for value in values]
            if fault == "altered":
                values[-3] += 0.001
            elif fault == "shortened":
                values.pop()
            elif fault == "extended":
                values.append(0.0)
            elif fault == "nonfinite":
                values[-3] = math.nan
            elif fault == "unclean":
                return CompletedRun(0, "Synthetic decoder complaint")
            # Chunks that split samples: the comparison realigns them.
            packed = struct.pack(f"<{len(values)}f", *values)
            on_stdout(packed[:6])
            on_stdout(packed[6:])
            return CompletedRun(0, "")
        on_stdout(struct.pack(f"<{len(values)}f", *values))
        return CompletedRun(0, "")

    monkeypatch.setattr("beatneat.audio.aac_global_gain.run_streaming", decode)
    with pytest.raises(AacGainError, match=message):
        stage_aac_gain(stereo, stage, plan, ffmpeg="fake")
    assert not stage.exists()


def test_the_survey_and_the_verification_can_be_cancelled(tmp_path: Path, stereo: Path) -> None:
    with pytest.raises(AacGainCancelled):
        survey_aac_gain(stereo, is_cancelled=lambda: True)
    stage = tmp_path / "Stage.m4a"
    plan = plan_aac_gain(stereo, 1)
    with pytest.raises(AacGainCancelled):
        write_aac_gain_copy(stereo, stage, plan, is_cancelled=lambda: True)
    assert not stage.exists()


def _top_level(data: bytes) -> dict[bytes, int]:
    boxes: dict[bytes, int] = {}
    position = 0
    while position + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[position : position + 8])
        boxes.setdefault(kind, position)
        position += size
    return boxes


@pytest.mark.parametrize(
    "fields,refused",
    [
        # Dynamic range info with no tag, excluded channels or bands, and no reference level.
        (((11, 4), (0, 1), (0, 1), (0, 1), (0, 1), (0, 8)), False),
        (((11, 4), (0, 1), (0, 1), (0, 1), (1, 1), (80, 7), (0, 1), (0, 8)), True),
        # A tag, two groups of excluded channels and two bands come before the reference level.
        (
            (
                (11, 4),
                (1, 1),
                (0x5A, 8),
                (1, 1),
                (0x7F, 7),
                (1, 1),
                (0x01, 7),
                (0, 1),
                (1, 1),
                (1, 4),
                (0, 4),
                (0x10, 8),
                (0x20, 8),
                (1, 1),
                (80, 7),
                (0, 1),
            ),
            True,
        ),
    ],
)
def test_a_declared_program_reference_level_is_refused(fields, refused: bool) -> None:
    width = sum(size for _value, size in fields)
    count = -(-width // 8)
    frame = _silent_mono_frame((6, 3), (count, 4), *fields, (0, count * 8 - width))

    if refused:
        with pytest.raises(AacGainError) as error:
            parse_frame(frame, 4, 1)
        assert str(error.value) == REFERENCE_LEVEL_REFUSAL
    else:
        assert parse_frame(frame, 4, 1).offsets == ()


def test_files_the_layout_cannot_account_for_are_refused(
    tmp_path: Path, ffmpeg: str, stereo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = stereo.read_bytes()
    two_tracks = encode_m4a(ffmpeg, tmp_path / "Two tracks.m4a", audio_tracks=2)
    faststart = encode_m4a(ffmpeg, tmp_path / "Faststart.m4a", faststart=True)
    fast = faststart.read_bytes()
    boxes = _top_level(fast)
    assert boxes[b"moov"] < boxes[b"mdat"]
    cut_media = tmp_path / "Cut inside the media data.m4a"
    cut_media.write_bytes(fast[: (boxes[b"mdat"] + len(fast)) // 2])
    cut_movie = tmp_path / "Cut before the movie box.m4a"
    cut_movie.write_bytes(data[: _top_level(data)[b"moov"]])
    entry = data.index(b"mp4a", _top_level(data)[b"moov"])
    cases = {
        two_tracks: "more than one audio track",
        cut_media: "outside the media data",
        cut_movie: "exactly one movie box",
    }
    for kind in (b"enca", b"drms"):
        encrypted = tmp_path / f"Encrypted {kind.decode()}.m4a"
        encrypted.write_bytes(data[:entry] + kind + data[entry + 4 :])
        cases[encrypted] = "encrypted"
    before = {path: path.read_bytes() for path in cases}

    for path, message in cases.items():
        with pytest.raises(AacGainError, match=message):
            survey_aac_gain(path)
    assert survey_aac_gain(faststart).frame_count > 40
    monkeypatch.setattr("beatneat.audio.aac_global_gain._MAX_SOURCE_BYTES", len(data) - 1)
    with pytest.raises(AacGainError, match="larger than 256 MiB"):
        survey_aac_gain(stereo)
    assert {path: path.read_bytes() for path in cases} == before


def test_importing_the_module_builds_no_tables() -> None:
    probe = (
        "import sys, beatneat.audio.aac_global_gain as gain; "
        "print('beatneat.audio.aac_huffman_tables' in sys.modules, "
        "gain._tables.cache_info().currsize)"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=60
    )
    assert result.stdout.split() == ["False", "0"]
