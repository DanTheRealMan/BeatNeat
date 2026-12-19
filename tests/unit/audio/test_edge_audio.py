"""Reading the first and last part of real encoder output (0.9.1)."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from weakref import ref

import pytest
from tests.trim_songs import (
    MP3_KINDS,
    RATE,
    crowd,
    ffmpeg,
    hiss,
    joined,
    silence,
    song,
    write_song,
)

from beatneat.audio.edge_audio import levels_of, read_edges, read_whole
from beatneat.audio.lossless_codec import CompletedRun
from beatneat.domain.edge_silence import (
    DIGITAL_ZERO_DB,
    edge_quiet,
    edge_silence,
    frame_place,
    song_level,
    whole_frames,
)

pytest.importorskip("numpy")
pytestmark = pytest.mark.usefixtures("trim_song_cache")


def test_generated_songs_can_be_released_and_recreated_exactly() -> None:
    first = song(101, 0.25, rate=8000)
    expected = first.tobytes()
    oldest = ref(first)
    del first
    for seed in range(102, 110):
        song(seed, 0.25, rate=8000)
    assert oldest() is None
    again = song(101, 0.25, rate=8000)
    assert not again.flags.writeable
    assert again.tobytes() == expected


@pytest.mark.parametrize("kind", sorted(MP3_KINDS))
def test_an_mp3_gives_its_exact_length_and_the_silence_at_both_ends(
    tmp_path: Path, kind: str
) -> None:
    """The length counts what a gapless player plays: not the encoder's delay and padding."""

    audio = joined(silence(4.0), song(3, 80), silence(5.0))
    # FFmpeg's header can only give the padding of a last frame that is at least 529 samples
    # short, as the files of other encoders always are.
    audio = audio[: len(audio) - (len(audio) + 1_105 + 600) % 1_152]
    path = write_song(tmp_path / "Song.mp3", audio, *MP3_KINDS[kind])
    whole = read_whole(path, ffmpeg=ffmpeg())
    assert (whole.state, whole.sample_rate, whole.channels) == ("read", RATE, 2)
    assert whole.total_samples == len(audio)
    song_db = song_level(whole.levels)
    start = edge_silence(whole.start_levels(), level_db=-60, song_db=song_db)
    end = edge_silence(whole.end_levels(), level_db=-60, song_db=song_db)
    assert start is not None and end is not None
    # An encoder smears the first attack a few milliseconds into the silence before it.
    assert start.seconds == pytest.approx(4.0, abs=0.04)
    assert end.seconds == pytest.approx(5.0, abs=0.06)


@pytest.mark.parametrize("suffix", [".flac", ".wav"])
def test_lossless_files_are_measured_at_their_own_rate(tmp_path: Path, suffix: str) -> None:
    rate = 48_000
    audio = joined(hiss(1, 6.0, -70, rate=rate), song(4, 20, rate=rate))
    path = write_song(tmp_path / f"Song{suffix}", audio, rate=rate, channels=1)
    whole = read_whole(path, ffmpeg=ffmpeg())
    assert (whole.sample_rate, whole.channels, whole.total_samples) == (rate, 1, len(audio))
    found = edge_quiet(whole.start_levels())
    assert found.digital is None
    assert found.near is not None
    assert found.near.seconds == pytest.approx(6.0, abs=0.02)
    assert found.near.floor_db == pytest.approx(-70, abs=1.5)


def test_the_quick_look_agrees_with_the_whole_read(tmp_path: Path) -> None:
    audio = joined(silence(3.5), song(5, 100), silence(6.5))
    path = write_song(tmp_path / "Song.mp3", audio, *MP3_KINDS["vbr2"])
    quick = read_edges(path, ffmpeg=ffmpeg(), duration_seconds=len(audio) / RATE)
    assert quick.state == "read" and not quick.whole
    assert len(quick.start_levels) == 3_000
    # FFmpeg 4.4 gives 0.03 s less at the far side of the last 30 s. The end itself is the same.
    assert 2_995 <= len(quick.end_levels) <= 3_000
    whole = read_whole(path, ffmpeg=ffmpeg(), keep_seconds=0)
    for levels, all_levels in (
        (quick.start_levels, whole.start_levels()),
        (quick.end_levels, whole.end_levels()),
    ):
        assert edge_quiet(levels).digital == edge_quiet(all_levels).digital
    start, end = (edge_quiet(levels) for levels in (quick.start_levels, quick.end_levels))
    assert start.digital is not None and end.digital is not None
    assert start.digital.seconds == pytest.approx(3.5, abs=0.04)
    assert end.digital.seconds == pytest.approx(6.5, abs=0.1)


@pytest.mark.parametrize("duration", [None, 12.0])
def test_a_short_file_or_one_of_unknown_length_is_read_whole(
    tmp_path: Path, duration: float | None
) -> None:
    path = write_song(tmp_path / "Song.flac", joined(song(6, 10), silence(2)))
    found = read_edges(path, ffmpeg=ffmpeg(), duration_seconds=duration)
    assert found.whole and len(found.start_levels) == 1_200
    assert found.start_levels == found.end_levels[::-1]
    assert found.end_levels[0] == DIGITAL_ZERO_DB


def test_the_kept_ends_are_the_files_own_samples(tmp_path: Path) -> None:
    from tests.trim_songs import pcm

    audio = song(7, 13)
    path = write_song(tmp_path / "Song.flac", audio)
    whole = read_whole(path, ffmpeg=ffmpeg(), keep_seconds=5)
    data, kept = pcm(audio), 5 * RATE * 4
    assert whole.head == data[:kept]
    assert whole.tail == data[-kept:]


def test_a_damaged_file_proposes_nothing(tmp_path: Path) -> None:
    broken = tmp_path / "Broken.mp3"
    broken.write_bytes(b"not audio" * 4_000)
    assert read_edges(broken, ffmpeg=ffmpeg(), duration_seconds=200).state == "unreadable"
    assert read_whole(broken, ffmpeg=ffmpeg()).state == "unreadable"


def test_only_the_decoders_own_finding_about_the_file_makes_it_unreadable(tmp_path: Path) -> None:
    """A file that is away, a read that took too long and a program that is no decoder say
    nothing about what is in the file."""

    path = write_song(tmp_path / "Song.flac", song(6, 20))
    for duration in (None, 200.0):
        gone = read_edges(tmp_path / "Gone.mp3", ffmpeg=ffmpeg(), duration_seconds=duration)
        assert gone.state == "failed"
        other = read_edges(path, ffmpeg=sys.executable, duration_seconds=duration)
        assert other.state == "failed"

    def says(stderr: str, *, code: int = 0, late: bool = False) -> str:
        def run(_command: Sequence[str], **options: Any) -> CompletedRun:
            options["on_stdout"](wav[:200_000])
            return CompletedRun(code, stderr, late, False)

        return read_whole(path, ffmpeg="ffmpeg", runner=run).state

    wav = write_song(tmp_path / "Plain.wav", song(6, 20)).read_bytes()
    assert says("") == "read"
    assert says("", code=1) == "failed"
    assert says("", late=True) == "failed"
    assert says("[in#0 @ 0a1b] Error during demuxing: Input/output error") == "failed"
    damaged = "[in#0 @ 0a1b] Error opening input: Invalid data found when processing input"
    assert says(damaged, code=1) == "unreadable"


@pytest.mark.parametrize("rate", [48_000, 44_100, 32_000, 22_050, 11_025, 8_000])
def test_a_frame_lies_where_its_hundredth_of_a_second_does(tmp_path: Path, rate: int) -> None:
    """At some rates a hundredth of a second is no whole number of samples: nothing may drift."""

    before = 120.0
    audio = joined(silence(before, rate=rate), song(1, 20, rate=rate), silence(before, rate=rate))
    path = write_song(tmp_path / "Song.wav", audio[:-7], rate=rate, channels=1)
    whole = read_whole(path, ffmpeg=ffmpeg())
    assert len(whole.levels) == 25_999
    heard = [index for index, level in enumerate(whole.levels) if level > -80]
    assert heard[0] * 0.01 == pytest.approx(before, abs=0.011)
    assert heard[-1] * 0.01 == pytest.approx(before + 20, abs=0.021)
    assert frame_place(heard[0], rate) / rate == pytest.approx(before, abs=0.011)
    assert whole_frames(whole.total_samples, rate) == 25_999


def test_the_same_audio_has_the_same_identity_whatever_its_tags_say(tmp_path: Path) -> None:
    first = write_song(tmp_path / "One.flac", song(6, 20), "-metadata", "title=One")
    second = write_song(tmp_path / "Two.flac", song(6, 20), "-metadata", "title=Two")
    other = write_song(tmp_path / "Other.flac", song(7, 20))
    one, two, three = (read_whole(path, ffmpeg=ffmpeg()) for path in (first, second, other))
    assert first.read_bytes() != second.read_bytes()
    assert one.identity == two.identity != three.identity


def test_a_stopped_read_says_so(tmp_path: Path) -> None:
    def stop(_command: object, **_options: object) -> CompletedRun:
        return CompletedRun(returncode=1, stderr=b"", timed_out=False, cancelled=True)

    path = tmp_path / "Song.mp3"
    for duration in (None, 200.0):
        found = read_edges(path, ffmpeg="ffmpeg", duration_seconds=duration, runner=stop)
        assert found.state == "cancelled"
    assert read_whole(path, ffmpeg="ffmpeg", runner=stop).state == "cancelled"


def test_the_louder_channel_counts() -> None:
    import numpy as np

    stereo = np.zeros((RATE, 2), "<i2")
    stereo[:, 1] = np.round(crowd(1, 1.0) * 32_767)
    left_is_silent = levels_of(stereo.tobytes(), RATE, 2)
    assert len(left_is_silent) == 100
    assert min(left_is_silent) > -40
