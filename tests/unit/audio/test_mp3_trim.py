"""Cutting an MP3 at any sample without encoding it again (audio/mp3_trim): real encoder output,
cut at arbitrary samples, must keep every kept frame byte for byte and play exactly the kept
samples of the original in a gapless decoder."""

from __future__ import annotations

import array
import random
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx
from tests.unit.audio.duration_header_fixtures import has_lame

from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio.mp3_trim import (
    MAX_HEADER_SAMPLES,
    Mp3Cut,
    Mp3TrimError,
    build_cut,
    kept_bytes,
    plan_cut,
    read_stream,
)
from beatneat.audio.mpeg_duration import parse_frame_header
from beatneat.audio.mpeg_stream_continuity import stream_continuity

needs_lame = pytest.mark.skipif(not has_lame(), reason="ffmpeg with libmp3lame is not installed")

ENCODINGS = {
    "cbr128": ("-b:a", "128k"),
    "cbr320": ("-b:a", "320k"),
    "cbr64": ("-b:a", "64k"),
    "vbr-v0": ("-q:a", "0"),
    "vbr-v2": ("-q:a", "2"),
    "vbr-v9": ("-q:a", "9"),
    "abr": ("-abr", "1", "-b:a", "160k"),
}


@dataclass(frozen=True)
class Result:
    cut: Mp3Cut
    audio: bytes
    played: bytes
    complaints: str


def _cut(folder: Path, data: bytes, keep_from: int, keep_to: int, *options: str) -> Result:
    stream = read_stream(data)
    cut = plan_cut(stream, keep_from, keep_to)
    audio = build_cut(data, stream, cut)
    # Every kept frame, byte for byte, in one piece at the end of the new audio.
    assert audio.endswith(kept_bytes(data, stream, cut))
    target = folder / "cut.mp3"
    target.write_bytes(audio)
    played, complaints = fx.pcm(target, *options)
    return Result(cut, audio, played, complaints)


def _require_exact(result: Result, reference: bytes, channels: int) -> None:
    cut = result.cut
    expected = fx.samples(reference, channels, cut.keep_from, cut.keep_to)
    assert len(result.played) == len(expected), cut
    assert fx.largest_difference(result.played, expected) <= 2e-6, cut
    assert result.complaints == ""


def _side(audio: bytes, offset: int) -> int:
    header = parse_frame_header(audio, offset)
    assert header is not None
    return mhr._side_info_size(header)


def _require_true_header(result: Result) -> None:
    layout = mhr.read_layout(result.audio)
    assert layout is not None and layout.complete_stream and layout.vbr is not None
    assert layout.vbr.frames == layout.frame_count
    assert layout.vbr.byte_count == len(result.audio) == layout.stream_bytes
    header = layout.vbr.offset + 4 + _side(result.audio, layout.vbr.offset)
    toc = result.audio[header + 16 : header + 116]
    offsets = [offset - layout.vbr.offset for offset in layout.frame_offsets]
    assert toc == mhr.seek_table(offsets, len(result.audio))
    lame = header + 120
    delay, padding = divmod(int.from_bytes(result.audio[lame + 21 : lame + 24], "big"), 4096)
    assert (delay, padding) == (result.cut.encoder_delay, result.cut.encoder_padding)
    total = layout.samples - delay - padding
    assert total == result.cut.keep_to - result.cut.keep_from
    assert int.from_bytes(result.audio[lame + 28 : lame + 32], "big") == len(result.audio)
    music = mhr._crc16_arc(result.audio[layout.frames_start : layout.frames_end])
    assert int.from_bytes(result.audio[lame + 32 : lame + 34], "big") == music
    tag = mhr._crc16_arc(result.audio[: lame + 34])
    assert int.from_bytes(result.audio[lame + 34 : lame + 36], "big") == tag
    # The kept stream has no hole: every frame finds its data where it looks for it.
    walked = stream_continuity(result.audio)
    assert walked is not None and walked.state == "checked" and walked.breaks == 0


@needs_lame
@pytest.mark.parametrize("header", [True, False], ids=["gapless", "no-header"])
@pytest.mark.parametrize("channels", [1, 2], ids=["mono", "stereo"])
@pytest.mark.parametrize("sample_rate", [44_100, 48_000, 22_050])
@pytest.mark.parametrize("encoding", sorted(ENCODINGS))
def test_any_cut_of_real_encoder_output_is_exact(
    tmp_path: Path, encoding: str, sample_rate: int, channels: int, header: bool
) -> None:
    data = fx.mp3(*ENCODINGS[encoding], sample_rate=sample_rate, channels=channels, header=header)
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, complaints = fx.pcm(source)
    stream = read_stream(data)
    total = stream.total_samples
    assert complaints == ""
    assert len(reference) == total * channels * 4
    assert stream.channels == channels and stream.sample_rate == sample_rate
    seeded = random.Random(f"{encoding}-{sample_rate}-{channels}-{header}")
    cuts = [
        (0, total - seeded.randrange(1, 4_000)),
        (seeded.randrange(1, 1_200), total),
        (seeded.randrange(5_000, total // 2), seeded.randrange(total // 2 + 1, total)),
    ]
    for number, (keep_from, keep_to) in enumerate(cuts):
        result = _cut(tmp_path, data, keep_from, keep_to)
        _require_exact(result, reference, channels)
        if number == 2:
            _require_true_header(result)


@needs_lame
@pytest.mark.parametrize("header", [True, False], ids=["gapless", "no-header"])
@pytest.mark.parametrize("silence", [0.1, 1.0, 5.0])
@pytest.mark.parametrize("encoding", ["cbr128", "cbr320", "vbr-v2", "abr"])
def test_a_song_that_starts_with_digital_silence(
    tmp_path: Path, encoding: str, silence: float, header: bool
) -> None:
    """LAME fills a silent frame with its own name, where a header frame has its mark."""

    data = fx.mp3(*ENCODINGS[encoding], header=header, silence=silence, seconds=silence + 2)
    source = tmp_path / "song.mp3"
    source.write_bytes(data)
    layout = mhr.read_layout(data)
    assert layout is not None and (layout.vbr is not None) is header
    if silence >= 1:  # the frame this is about; a shorter silence leaves room for the music's data
        first = layout.frame_offsets[0]
        assert data[first + 4 + _side(data, first) :].startswith(b"LAME")
    reference, _ = fx.pcm(source)
    stream = read_stream(data)
    assert stream.total_samples == len(reference) // 8
    music = round(silence * 44_100)
    for keep_from in (0, 1, music // 2, music, music + 12_345):
        result = _cut(tmp_path, data, keep_from, stream.total_samples - 5_000)
        _require_exact(result, reference, 2)
        _require_true_header(result)


@needs_lame
def test_a_frame_without_the_headers_mark_is_audio_whatever_its_text(tmp_path: Path) -> None:
    """Every decoder plays it, as silence, so the cut counts it."""

    music = dh.vbr_frames()
    frame = bytearray(dh.lame_leftover_frame(music))
    frame[3] = music[3] & 0xCF  # the stream's own flags, or ffmpeg skips the frame for another's
    data = bytes(frame) + music
    source = tmp_path / "song.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)
    stream = read_stream(data)
    assert stream.total_samples == len(reference) // (4 * stream.channels)
    result = _cut(tmp_path, data, 10_000, stream.total_samples)
    _require_exact(result, reference, stream.channels)


@needs_lame
def test_a_first_frame_that_leans_on_the_reservoir_gets_a_lead_in_frame(tmp_path: Path) -> None:
    data = fx.mp3("-b:a", "128k")
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)
    stream = read_stream(data)
    leaning = [
        number
        for number in range(8, len(stream.frames) - 8)
        if stream.frames[number].reservoir_bytes > 0
    ]
    assert len(leaning) > 40, "the encoder uses the bit reservoir"
    for number in leaning[::12]:
        # The cut whose first needed frame is this one.
        keep_from = number * 1152 + 1056 - stream.skipped_start
        result = _cut(tmp_path, data, keep_from, stream.total_samples)
        cut = result.cut
        assert cut.first_frame == number
        assert cut.lead_in_frames == 1 and cut.replaced_frames == 0
        assert cut.carried_bytes == stream.frames[number].reservoir_bytes
        _require_exact(result, reference, 2)
        # Without the carried bytes the first frame would not play as it did.
        layout = mhr.read_layout(result.audio)
        assert layout is not None
        lead_in = layout.frame_offsets[0]
        first = layout.frame_offsets[1]
        emptied = bytearray(result.audio)
        emptied[first - cut.carried_bytes : first] = bytes(cut.carried_bytes)
        assert any(result.audio[lead_in + 36 : first]), "the lead-in frame holds data"
        broken = tmp_path / "broken.mp3"
        broken.write_bytes(emptied)
        assert fx.pcm(broken)[0] != result.played


@needs_lame
def test_a_frame_without_the_reservoir_needs_no_lead_in_frame(tmp_path: Path) -> None:
    data = fx.mp3("-b:a", "320k", "-reservoir", "0")
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)
    result = _cut(tmp_path, data, 60_000, 120_000)
    assert result.cut.lead_in_frames == 0 and result.cut.carried_bytes == 0
    _require_exact(result, reference, 2)
    ignored = result.cut.document()["header_ignored"]
    assert ignored["silent_samples"] == 0
    assert 0 <= ignored["early_samples"] - 1056 < 1152
    assert 0 <= ignored["late_samples"] < 1152


@needs_lame
@pytest.mark.parametrize("encoding", ["cbr128", "vbr-v2"])
def test_a_player_that_ignores_the_header_is_off_by_what_the_plan_says(
    tmp_path: Path, encoding: str
) -> None:
    data = fx.mp3(*ENCODINGS[encoding])
    result = _cut(tmp_path, data, 50_001, 90_000, "-flags2", "+skip_manual")
    ignored = result.cut.document()["header_ignored"]
    kept = 90_000 - 50_001
    extra = len(result.played) // 8 - kept
    assert extra == sum(
        ignored[name] for name in ("silent_samples", "early_samples", "late_samples")
    )
    # Less than a frame more of the old audio than such a player always plays at the start.
    assert ignored["early_samples_before"] == 1105
    assert ignored["early_samples"] - 1105 < 1152
    assert ignored["late_samples"] < 1152
    silent = result.played[: ignored["silent_samples"] * 8]
    assert fx.largest_difference(silent, bytes(len(silent))) == 0.0


@needs_lame
@pytest.mark.parametrize("missing", [7, 23, 41])
def test_a_recording_that_starts_in_the_middle_of_a_stream(tmp_path: Path, missing: int) -> None:
    """A radio recorder joins a running stream: the first frames' data is before the file."""

    data = fx.started_mid_stream(fx.mp3("-b:a", "128k", header=False), missing)
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)
    stream = read_stream(data)
    assert len(reference) == stream.total_samples * 8
    if not stream.unplayable(0):
        pytest.skip("this frame does not use the reservoir")
    exact = stream.first_exact_start()
    assert 1056 < exact < 12_000
    for keep_from in (exact, exact + 333, 40_000):
        _require_exact(_cut(tmp_path, data, keep_from, stream.total_samples), reference, 2)
        _require_exact(_cut(tmp_path, data, keep_from, 100_001), reference, 2)
    try:
        result = _cut(tmp_path, data, 0, 100_001)
    except Mp3TrimError as error:
        assert error.code == "starts_mid_stream"
        assert "Cut at least" in str(error)
    else:
        _require_exact(result, reference, 2)
        assert result.cut.replaced_frames >= 1


def _peak(samples: bytes) -> float:
    return max((abs(value) for value in array.array("f", samples)), default=0.0)


@needs_lame
@pytest.mark.parametrize("missing", [0, 1, 2, 3, 7, 20, 23, 41])
@pytest.mark.parametrize("encoding", ["cbr64", "cbr128", "vbr-v2"])
def test_a_player_that_decodes_the_header_frame_hears_no_noise(
    tmp_path: Path, encoding: str, missing: int
) -> None:
    """Windows' own decoder plays the header frame as if it were audio. The first kept frame must
    not take that frame's bytes for its own missing data, or a burst of noise plays: the music here
    is quiet, so a burst stands out."""

    quiet = fx.mp3(*ENCODINGS[encoding], "-af", "volume=-30dB", header=False)
    data = fx.started_mid_stream(quiet, missing) if missing else quiet
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)
    stream = read_stream(data)
    refused = []
    for keep_from in (0, 1, 528, 529, 600, 863, 1055, 1056, 1500, 2207, 2208, 2800, 3359, 3360):
        try:
            cut = plan_cut(stream, keep_from, stream.total_samples)
        except Mp3TrimError as error:
            assert error.code == "starts_mid_stream"
            refused.append(keep_from)
            continue
        audio = build_cut(data, stream, cut)
        # Without its marker the header frame is an audio frame to ffmpeg too.
        marker = next(name for name in (b"Info", b"Xing") if name in audio[:64])
        unmarked = tmp_path / "unmarked.mp3"
        unmarked.write_bytes(audio.replace(marker, bytes(4), 1))
        played, _ = fx.pcm(unmarked)
        assert _peak(played) < 2 * _peak(reference), (keep_from, cut)
        start = (1152 + cut.hidden_start) * 8
        expected = fx.samples(reference, 2, keep_from, stream.total_samples)
        assert fx.largest_difference(played[start : start + len(expected)], expected) <= 2e-6
    assert not refused or max(refused) < stream.first_exact_start()


@needs_lame
def test_frames_with_checksums_stay_whole(tmp_path: Path) -> None:
    data = fx.with_checksums(fx.mp3("-b:a", "128k", header=False))
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, complaints = fx.pcm(source, "-err_detect", "crccheck+explode")
    stream = read_stream(data)
    assert complaints == "" and len(reference) == stream.total_samples * 8
    assert any(frame.reservoir_bytes for frame in stream.frames)
    for keep_from, keep_to in ((0, 100_003), (33_333, stream.total_samples), (33_334, 99_999)):
        result = _cut(tmp_path, data, keep_from, keep_to, "-err_detect", "crccheck+explode")
        _require_exact(result, reference, 2)
        _require_true_header(result)


@needs_lame
def test_a_fraunhofer_header_is_replaced(tmp_path: Path) -> None:
    data = fx.with_vbri(fx.mp3("-b:a", "128k", header=False))
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)
    layout = mhr.read_layout(data)
    assert layout is not None and layout.vbr is not None and layout.vbr.kind == "VBRI"
    result = _cut(tmp_path, data, 20_001, 110_000)
    _require_exact(result, reference, 2)
    _require_true_header(result)
    assert b"VBRI" not in result.audio and result.cut.document()["gapless_header_added"] is True


@needs_lame
def test_the_encoders_own_record_stays_except_what_described_the_old_audio(tmp_path: Path) -> None:
    data = fx.with_lame_tag(fx.mp3("-q:a", "2"), flags=0xF4)
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)

    def block(audio: bytes) -> bytes:
        at = audio.index(b"LAME3.100")
        return audio[at : at + 36]

    before = block(data)
    total = read_stream(data).total_samples
    for keep_from, keep_to, flags in (
        (12_000, 90_000, 0x34),
        (12_000, total, 0x74),
        (0, 90_000, 0xB4),
    ):
        result = _cut(tmp_path, data, keep_from, keep_to)
        _require_exact(result, reference, 2)
        _require_true_header(result)
        after = block(result.audio)
        assert after[:11] == before[:11]  # the encoder, its method and its lowpass
        assert any(before[11:19]) and not any(after[11:19])  # the peak and the gains
        assert after[19] == flags  # "gapless with the next/previous track" only where uncut
        assert after[20] == before[20] and after[24:28] == before[24:28]


@needs_lame
def test_the_shortest_and_the_longest_cut(tmp_path: Path) -> None:
    data = fx.mp3("-b:a", "128k")
    source = tmp_path / "source.mp3"
    source.write_bytes(data)
    reference, _ = fx.pcm(source)
    total = read_stream(data).total_samples
    second = 44_100  # the trim tool keeps at least one
    ends = ((1, total), (0, total - 1), (0, second), (total - second, total), (0, total))
    for keep_from, keep_to in ends:
        result = _cut(tmp_path, data, keep_from, keep_to)
        _require_exact(result, reference, 2)
        assert 0 <= result.cut.encoder_delay <= MAX_HEADER_SAMPLES
        assert 0 <= result.cut.encoder_padding <= MAX_HEADER_SAMPLES


def _refused(data: bytes) -> str:
    with pytest.raises(Mp3TrimError) as caught:
        read_stream(data)
    assert str(caught.value).endswith(".")
    return caught.value.code


@needs_lame
def test_what_cannot_be_exact_is_refused() -> None:
    data = fx.mp3("-b:a", "128k")
    bare = fx.mp3("-b:a", "128k", header=False)
    frames = fx.frame_bytes(bare, read_stream(bare))
    assert _refused(b"not music at all" * 400) == "no_frame_stream"
    assert _refused(data[:-100]) == "truncated_final_frame"
    assert _refused(data + b"some other bytes that are no tag") == "damaged"
    assert _refused(data + b"LYRICSBEGININD00002110" + b"000037LYRICS200") == "timed_lyrics"
    assert _refused(b"junk" * 40 + data) == "leading_junk"
    assert _refused(b"".join(frames[:40]) + b"x" * 700 + b"".join(frames[40:])) == "damaged"
    # A header that describes another stream: frames are missing from the middle.
    layout = mhr.read_layout(data)
    assert layout is not None
    missing = data[: layout.frame_offsets[50]] + data[layout.frame_offsets[60] :]
    assert _refused(missing) == "header_mismatch"
    # Free format: the bit rate field is empty.
    free = b"".join(bytes((f[0], f[1], f[2] & 0x0F)) + f[3:] for f in frames)
    assert _refused(free) == "no_frame_stream"
    mono = fx.mp3("-b:a", "128k", channels=1, header=False)
    assert _refused(bare + mono) == "changing_stream"


@needs_lame
def test_the_cut_lies_inside_the_audio() -> None:
    stream = read_stream(fx.mp3("-b:a", "128k"))
    for keep_from, keep_to in ((-1, 100), (100, 100), (200, 100), (0, stream.total_samples + 1)):
        with pytest.raises(Mp3TrimError, match="outside"):
            plan_cut(stream, keep_from, keep_to)
