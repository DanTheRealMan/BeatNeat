"""Hear the Sound workshop before it writes: which songs to listen to, and their samples.

A sample is made exactly as the real file would be, only shorter, and is laid beside the song's
own sound in one small file (:mod:`beatneat.domain.sound_sample`). Samples live in BeatNeat's own
temporary folder. They never lie beside the music and never come into the Library. What a crash
leaves behind goes at the next start.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from statistics import median
from threading import Lock, Thread
from typing import Final
from uuid import uuid4

from beatneat.domain.audio_leveling import LevelingMethod
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    SaveStep,
    SoundChain,
)
from beatneat.domain.sound_plan import (
    ALONE,
    Cancelled,
    Context,
    SongPlan,
    SoundEngineError,
)
from beatneat.domain.sound_sample import (
    SAMPLE_SECONDS,
    KnownSong,
    ListeningEngine,
    SoundSample,
    sample_part,
    with_lead,
)
from beatneat.process_alive import process_started_at, program_still_runs

HOW_MANY: Final = 5
# Shorter ones show little, so they are only taken when there is nothing else.
_LONG_ENOUGH_SECONDS: Final = 20.0
_FOLDER: Final = re.compile(r"[0-9a-f]{8}-([0-9]{1,10})(?:\.p[0-9]{1,20})?")
# So many samples stay: the five songs and one more place in one of them. A sample of 30 seconds
# takes up to 70 MB.
KEPT_SAMPLES: Final = 6
# So much of the drive stays free. Listening is never worth a full drive.
_FREE_SHARE: Final = 0.05
_NO_ROOM: Final = (
    "Less than 5% of the drive {drive} is free, so BeatNeat makes no sample. Free some space first."
)


class Why(StrEnum):
    """What makes a song worth hearing."""

    LOUDEST = "loudest"
    QUIETEST = "quietest"
    WIDEST_RANGE = "widest_range"
    HIGHEST_PEAKS = "highest_peaks"
    LONGEST_SILENCE = "longest_silence"
    WIDEST_STEREO = "widest_stereo"
    BEST_SOURCE = "best_source"
    MOST_CHANGED = "most_changed"
    WORST_SOURCE = "worst_source"
    ORDINARY = "ordinary"
    # Nothing is known about how the songs sound.
    FROM_THE_LIST = "from_the_list"


@dataclass(frozen=True, slots=True)
class TypicalSong:
    song: KnownSong
    why: Why
    # 1: the loudest; 2: the second loudest. Another five are honest about it.
    place: int = 1
    # In how many of the songs this is known.
    among: int = 0


type _Fact = Callable[[KnownSong], float | None]


def typical_songs(
    songs: Sequence[KnownSong],
    chain: SoundChain,
    *,
    count: int = HOW_MANY,
    leave_out: Collection[Path] = (),
) -> tuple[TypicalSong, ...]:
    """The songs that show the most of what ``chain`` does: the loudest, the quietest, the one it
    changes most, the worst source, and an ordinary one.

    It uses what is already known, so it answers at once. A song is taken for a reason only when
    that is known of at least two songs that differ. ``leave_out``: the ones already heard."""

    long_enough = [song for song in songs if (song.seconds or 0) >= _LONG_ENOUGH_SECONDS]
    fit = long_enough if len(long_enough) >= count else list(songs)
    taken = set(leave_out)
    found: list[TypicalSong] = []

    def take(why: Why, fact: _Fact) -> bool:
        known = [(value, song) for song in fit if (value := fact(song)) is not None]
        if len({value for value, _song in known}) < 2:
            return False
        known.sort(key=lambda each: -each[0])
        for place, (_value, song) in enumerate(known, 1):
            if song.path not in taken:
                taken.add(song.path)
                found.append(TypicalSong(song, why, place, len(known)))
                return True
        return False

    def quietness(song: KnownSong) -> float | None:
        return None if song.loudness_lufs is None else -song.loudness_lufs

    def badness(song: KnownSong) -> float | None:
        good = song.quality
        minutes = (song.seconds or 60) / 60
        return None if good is None else song.clipped_runs / minutes - good

    take(Why.LOUDEST, lambda song: song.loudness_lufs)
    take(Why.QUIETEST, quietness)
    any(take(why, fact) for why, fact in _most_changed(chain))
    take(Why.WORST_SOURCE, badness)
    del found[max(count - 1, 0) :]
    taken = {*leave_out, *(each.song.path for each in found)}
    rest = [song for song in fit if song.path not in taken]
    if not rest and len(fit) != len(songs):
        rest = [song for song in songs if song.path not in taken]
    return (*found, *_ordinary(rest, fit, count - len(found)))


def _most_changed(chain: SoundChain) -> Iterator[tuple[Why, _Fact]]:
    """What shows best what the steps do, the strongest effect first."""

    steps = chain.steps
    loudness = next((step for step in steps if isinstance(step, LoudnessStep)), None)
    if any(isinstance(step, RangeStep) for step in steps):
        yield Why.WIDEST_RANGE, lambda song: song.range_lu
    if any(isinstance(step, LimiterStep) for step in steps):
        # Songs brought to one loudness: the one with the highest peaks above it meets the
        # limiter most.
        def above(song: KnownSong) -> float | None:
            if song.peak_dbfs is None or (loudness is not None and song.loudness_lufs is None):
                return None
            return song.peak_dbfs - (0 if loudness is None else song.loudness_lufs or 0)

        yield Why.HIGHEST_PEAKS, above
    if any(isinstance(step, ChannelsStep) for step in steps):
        yield Why.WIDEST_STEREO, lambda song: song.stereo_side_db
    if any(isinstance(step, SaveStep) and not step.target.lossless for step in steps):
        yield Why.BEST_SOURCE, lambda song: song.quality
    if any(isinstance(step, CutStep) for step in steps):
        yield Why.LONGEST_SILENCE, lambda song: song.silence_seconds
    if loudness is not None and loudness.method is not LevelingMethod.TAGS:
        target = loudness.target_lufs
        yield (
            Why.MOST_CHANGED,
            lambda song: None if song.loudness_lufs is None else abs(target - song.loudness_lufs),
        )
    yield Why.WIDEST_RANGE, lambda song: song.range_lu


def _ordinary(
    rest: Sequence[KnownSong], songs: Sequence[KnownSong], count: int
) -> Iterator[TypicalSong]:
    """The songs nearest to the middle of all of them."""

    if count <= 0 or not rest:
        return
    levels = [song.loudness_lufs for song in songs if song.loudness_lufs is not None]
    lengths = [song.seconds for song in songs if song.seconds is not None]
    known = [song for song in rest if song.loudness_lufs is not None]
    if len(levels) < 2 or not known:
        # Spread over the list, so that they don't all come from one album.
        step = len(rest) / min(count, len(rest))
        for place in range(min(count, len(rest))):
            yield TypicalSong(rest[int(place * step)], Why.FROM_THE_LIST)
        return
    level, length = median(levels), median(lengths) if lengths else 0.0

    def far(song: KnownSong) -> float:
        loud = abs((song.loudness_lufs or level) - level) / 3
        return loud + abs((song.seconds or length) - length) / 60

    for song in sorted(known, key=far)[:count]:
        yield TypicalSong(song, Why.ORDINARY, among=len(levels))


def samples_root(cache_dir: Path) -> Path:
    return cache_dir / "temp" / "sound_samples"


class SampleFolder:
    """The samples of one page. ``close`` removes them; the next start removes what a crash left.

    The folder's name holds the program that made it, so another BeatNeat that is still running
    keeps its samples."""

    def __init__(self, cache_dir: Path) -> None:
        remove_old_samples(cache_dir)
        pid = os.getpid()
        started = process_started_at(pid)
        birth = "" if started is None else f".p{started}"
        self.path = samples_root(cache_dir) / f"{uuid4().hex[:8]}-{pid}{birth}"
        self._lock = Lock()
        self._samples: list[Path] = []
        self._closed = False

    @contextmanager
    def new(self, suffix: str) -> Iterator[tuple[Path, Path]]:
        """Where to put the new file of a song and where its sample. The new file goes again; the
        sample stays unless something fails."""

        with self._lock:
            if self._closed:
                raise SoundEngineError("Listening was closed.")
            self.path.mkdir(parents=True, exist_ok=True)
        _require_room(self.path)
        name = uuid4().hex
        stage, sample = self.path / f"{name}{suffix}", self.path / f"{name}.sample.wav"
        try:
            yield stage, sample
        except BaseException:
            _remove(sample)
            raise
        finally:
            _remove(stage)
        with self._lock:
            self._samples.append(sample)
            gone, self._samples = (
                self._samples[:-KEPT_SAMPLES],
                self._samples[-KEPT_SAMPLES:],
            )
            closed = self._closed
        for old in (*gone, *([sample] if closed else [])):
            _remove(old)

    def close(self) -> None:
        with self._lock:
            self._closed = True
        shutil.rmtree(self.path, ignore_errors=True)


def remove_old_samples(cache_dir: Path) -> int:
    """Remove the samples of every BeatNeat that doesn't run any more; how many folders went."""

    gone = 0
    try:
        folders = [each for each in samples_root(cache_dir).iterdir() if _is_own_folder(each)]
    except OSError:
        return 0
    for folder in folders:
        name = _FOLDER.fullmatch(folder.name)
        if name is not None and not program_still_runs(folder.name, int(name[1])):
            shutil.rmtree(folder, ignore_errors=True)
            gone += not folder.exists()
    return gone


def remove_old_samples_later(cache_dir: Path | None) -> Thread | None:
    """The same without waiting for it, for the start of the window."""

    if cache_dir is None:
        return None
    work = Thread(
        target=remove_old_samples, args=(cache_dir,), name="beatneat-old-samples", daemon=True
    )
    work.start()
    return work


def make_sample(
    engine: ListeningEngine,
    source: Path,
    plan: SongPlan,
    folder: SampleFolder,
    *,
    context: Context = ALONE,
    seconds: float = SAMPLE_SECONDS,
    at: float | None = None,
    is_cancelled: Cancelled | None = None,
) -> SoundSample:
    """Make ``seconds`` of the song as the plan says, really encoded and decoded again, and lay
    before, after and the difference into one file of ``folder``. The song is only read."""

    part = sample_part(plan, seconds=seconds, at=at)
    made = with_lead(plan, part)
    with folder.new(plan.audio.target.suffix) as (stage, target):
        engine.render(source, stage, plan, context=context, excerpt=made, is_cancelled=is_cancelled)
        return engine.compare(
            source, stage, plan, target, part=part, made=made, is_cancelled=is_cancelled
        )


def _require_room(folder: Path) -> None:
    space = shutil.disk_usage(folder)
    if space.free < space.total * _FREE_SHARE:
        raise SoundEngineError(_NO_ROOM.format(drive=folder.anchor))


def _is_own_folder(path: Path) -> bool:
    return not path.is_symlink() and not path.is_junction() and path.is_dir()


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return  # a player still reads it: it goes with the folder, or at the next start
