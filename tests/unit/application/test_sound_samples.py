"""Which songs to listen to, and where their samples lie."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.sound_fixtures import (
    RATE,
    FakeListeningEngine,
    loudness,
    read_sound,
    song_plan,
    write_tone,
)

from beatneat.application import sound_samples
from beatneat.application.sound_samples import (
    KEPT_SAMPLES,
    SampleFolder,
    TypicalSong,
    Why,
    make_sample,
    remove_old_samples,
    remove_old_samples_later,
    samples_root,
    typical_songs,
)
from beatneat.domain.audio_leveling import LevelingMethod
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import (
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    SaveStep,
    SoundChain,
    SoundStep,
)
from beatneat.domain.sound_plan import SampleRange, SoundCancelled, SoundEngineError
from beatneat.domain.sound_sample import Heard, KnownSong, sample_part, with_lead

FLAC = SaveStep()


def known(name: str, lufs: float | None = None, **facts: object) -> KnownSong:
    values = {"seconds": 200.0, "bitrate_kbps": 320.0, "lossless": False, **facts}
    return KnownSong(Path(f"/music/{name}.mp3"), name, loudness_lufs=lufs, **values)  # type: ignore[arg-type]


def chain(*steps: SoundStep) -> SoundChain:
    return SoundChain(steps=steps)


def chosen(found: tuple[TypicalSong, ...]) -> list[tuple[str, str, int]]:
    return [(each.song.title, each.why.value, each.place) for each in found]


SONGS = [
    known("Grey Harbour", -14.0),
    known("Static Garden", -6.0),
    known("Slow Machines", -27.0),
    known("Blue Corridor", -18.0, range_lu=21.0),
    known("Long Way Down", -13.0, bitrate_kbps=96.0),
    known("Harbour Lights", -12.0, range_lu=4.0),
    known("Tin Roof", -15.0),
]


def test_five_songs_that_show_the_most() -> None:
    found = typical_songs(SONGS, chain(RangeStep(), loudness(), FLAC))

    assert chosen(found) == [
        ("Static Garden", "loudest", 1),
        ("Slow Machines", "quietest", 1),
        ("Blue Corridor", "widest_range", 1),
        ("Long Way Down", "worst_source", 1),
        ("Grey Harbour", "ordinary", 1),
    ]
    assert [each.among for each in found] == [7, 7, 2, 7, 7]


def test_another_five_do_not_claim_to_be_the_loudest() -> None:
    first = typical_songs(SONGS, chain(FLAC), count=3)
    again = typical_songs(SONGS, chain(FLAC), count=3, leave_out={each.song.path for each in first})

    assert not {each.song.path for each in first} & {each.song.path for each in again}
    assert chosen(again)[0] == ("Harbour Lights", "loudest", 2)


@pytest.mark.parametrize(
    ("steps", "facts", "why"),
    [
        ((RangeStep(), FLAC), {"range_lu": 9.0}, Why.WIDEST_RANGE),
        ((loudness(), LimiterStep(), FLAC), {"peak_dbfs": 0.5}, Why.HIGHEST_PEAKS),
        ((SaveStep(target=ConversionTarget.OPUS),), {"lossless": True}, Why.BEST_SOURCE),
        ((CutStep(), FLAC), {"silence_seconds": 9.0}, Why.LONGEST_SILENCE),
        ((LoudnessStep(method=LevelingMethod.REENCODE), FLAC), {}, Why.MOST_CHANGED),
        ((FLAC,), {"range_lu": 9.0}, Why.WIDEST_RANGE),
    ],
)
def test_the_most_changed_song_depends_on_the_steps(
    steps: tuple[SoundStep, ...], facts: dict[str, object], why: Why
) -> None:
    zero = {
        "range_lu": 3.0,
        "peak_dbfs": -9.0,
        "silence_seconds": 0.0,
        "lossless": False,
        "bitrate_kbps": 128.0,
    }
    songs = [known(f"Song {place}", -10.0 - place, **zero) for place in range(9)]
    # The third loudest, so that neither of the first two reasons takes it.
    songs[2] = known("The one", -12.0, **{**zero, **facts})
    if why is Why.MOST_CHANGED:
        songs[2] = known("The one", -40.0, **zero)
        songs.append(known("Quieter still", -41.0, **zero))

    found = {each.why: each.song.title for each in typical_songs(songs, chain(*steps))}

    assert found[why] == "The one"


def test_no_reason_is_claimed_without_knowing() -> None:
    nothing = [known(f"Song {place:02}", bitrate_kbps=None) for place in range(20)]
    found = typical_songs(nothing, chain(loudness(), FLAC))
    assert chosen(found) == [
        (f"Song {place:02}", "from_the_list", 1) for place in (0, 4, 8, 12, 16)
    ]

    # One song that was measured is neither the loudest nor the quietest.
    one = [*nothing[:2], known("Measured", -9.0, bitrate_kbps=None)]
    assert {each.why for each in typical_songs(one, chain(FLAC))} == {Why.FROM_THE_LIST}
    assert len(typical_songs(one, chain(FLAC))) == 3
    assert typical_songs([], chain(FLAC)) == ()


def test_a_short_jingle_is_only_taken_when_there_is_nothing_else() -> None:
    short = [known(f"Jingle {place}", -1.0 - place, seconds=4.0) for place in range(3)]
    assert not {each.song for each in typical_songs([*SONGS, *short], chain(FLAC))} & {*short}
    assert len(typical_songs(short, chain(FLAC))) == 3


def test_a_lossless_file_made_from_a_lossy_one_is_no_good_source() -> None:
    real = known("Real", lossless=True, bitrate_kbps=900.0)
    fake = known("Fake", lossless=True, bitrate_kbps=900.0, from_lossy=True, cutoff_hz=16_000.0)
    small = known("Small", codec="aac", bitrate_kbps=128.0)
    assert (real.quality, fake.quality) == (1000, 128)
    assert small.quality == pytest.approx(166.4)
    assert known("Nothing", bitrate_kbps=None).quality is None


# -- the sample ------------------------------------------------------------------------------


def test_a_sample_is_made_from_the_real_file_and_only_the_sample_stays(tmp_path: Path) -> None:
    engine, music = FakeListeningEngine(), tmp_path / "music"
    song = write_tone(music / "Slow Machines.wav", 8.0)
    before = {path: path.stat().st_mtime_ns for path in music.iterdir()}
    folder = SampleFolder(tmp_path / "cache")

    plan = song_plan(engine, song, loudness(), SaveStep(target=ConversionTarget.MP3), gain_db=-6)
    sample = make_sample(engine, song, plan, folder, seconds=2)

    assert [call for call, _name in engine.calls][-2:] == ["render", "compare"]
    assert (sample.part, sample.seconds, sample.begins_at_seconds) == (
        SampleRange(2 * RATE, 4 * RATE),
        2.0,
        2.0,
    )
    assert sample.louder_by_lu == pytest.approx(-6, abs=0.01)
    assert sample.turned_down is Heard.BEFORE
    assert read_sound(sample.path)[1:] == (RATE, 24)
    # Nothing beside the music, and the new file itself is gone.
    assert {path: path.stat().st_mtime_ns for path in music.iterdir()} == before
    assert list(folder.path.iterdir()) == [sample.path]
    assert sample.path.is_relative_to(samples_root(tmp_path / "cache"))
    folder.close()
    assert not folder.path.exists()


def test_the_place_in_the_song_can_be_chosen(tmp_path: Path) -> None:
    engine = FakeListeningEngine()
    song = write_tone(tmp_path / "One.wav", 10.0)
    plan = song_plan(engine, song, CutStep(), FLAC, keep=SampleRange(8_000, 72_000))

    assert sample_part(plan, seconds=2) == SampleRange(24_000, 40_000)
    assert sample_part(plan, seconds=2, at=5) == SampleRange(40_000, 56_000)
    # Never outside of what the song keeps.
    assert sample_part(plan, seconds=2, at=0) == SampleRange(8_000, 24_000)
    assert sample_part(plan, seconds=2, at=99) == SampleRange(56_000, 72_000)
    assert sample_part(plan, seconds=30) == plan.keep
    assert with_lead(plan, SampleRange(24_000, 40_000)) == SampleRange(22_000, 42_000)
    assert with_lead(plan, plan.keep) == plan.keep


@pytest.mark.parametrize("call", ["render", "compare"])
def test_nothing_is_left_of_a_sample_that_failed_or_was_stopped(tmp_path: Path, call: str) -> None:
    engine = FakeListeningEngine(fail={call: ("One.wav",)})
    song = write_tone(tmp_path / "One.wav", 3.0)
    folder = SampleFolder(tmp_path / "cache")
    plan = song_plan(engine, song, FLAC)

    with pytest.raises(SoundEngineError):
        make_sample(engine, song, plan, folder)
    engine.fail.clear()
    with pytest.raises(SoundCancelled):
        make_sample(engine, song, plan, folder, is_cancelled=lambda: True)
    assert list(folder.path.iterdir()) == []


def test_only_a_few_samples_stay(tmp_path: Path) -> None:
    folder = SampleFolder(tmp_path)
    made = []
    for _place in range(15):
        with folder.new(".flac") as (stage, sample):
            stage.write_bytes(b"new")
            sample.write_bytes(b"sample")
            made.append(sample)
    assert sorted(folder.path.iterdir()) == sorted(made[-KEPT_SAMPLES:])

    folder.close()
    with pytest.raises(SoundEngineError), folder.new(".flac"):
        pass


def test_no_sample_is_made_on_a_drive_that_is_nearly_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, space = SampleFolder(tmp_path), SimpleNamespace(total=1000, free=49)
    monkeypatch.setattr(sound_samples.shutil, "disk_usage", lambda _at: space)
    with pytest.raises(SoundEngineError, match="Less than 5% of the drive"), folder.new(".flac"):
        pass
    space.free = 50
    with folder.new(".flac") as (_stage, sample):
        sample.write_bytes(b"sample")
    assert sample.exists()


def test_a_sample_that_was_still_being_made_at_the_end_goes_too(tmp_path: Path) -> None:
    folder = SampleFolder(tmp_path)
    with folder.new(".flac") as (_stage, sample):
        folder.close()
        folder.path.mkdir(parents=True)
        sample.write_bytes(b"late")
    assert not sample.exists()


def test_the_next_start_removes_what_a_crash_left(tmp_path: Path) -> None:
    crashed = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sys; from pathlib import Path;"
            "from beatneat.application.sound_samples import SampleFolder;"
            "folder = SampleFolder(Path(sys.argv[1])).path; folder.mkdir(parents=True);"
            "(folder / 'one.sample.wav').write_bytes(b'x'); print(folder, flush=True); os._exit(1)",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    left = Path(crashed.stdout.strip())
    assert left.parent == samples_root(tmp_path) and left.is_dir()
    # Another page of a BeatNeat that still runs, and something that isn't a sample folder.
    mine = SampleFolder.__new__(SampleFolder)
    SampleFolder.__init__(mine, tmp_path / "other")
    running = samples_root(tmp_path) / mine.path.name
    running.mkdir()
    # An old number that belongs to another program by now.
    reused = samples_root(tmp_path) / f"0123abcd-{os.getpid()}.p1"
    reused.mkdir()
    foreign = samples_root(tmp_path) / "notes"
    foreign.mkdir()

    work = remove_old_samples_later(tmp_path)
    assert work is not None
    work.join(10)
    assert sorted(samples_root(tmp_path).iterdir()) == sorted([running, foreign])
    assert remove_old_samples(tmp_path) == 0
    assert remove_old_samples(tmp_path / "nothing here") == 0
    assert remove_old_samples_later(None) is None
