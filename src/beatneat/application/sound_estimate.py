"""How long a sound check and its write take, and how much room the new files need.

The first numbers are seconds of work for a song of four minutes on one processor core. After a
run, what this computer really took corrects them.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy.orm import Session

from beatneat.application.sound_choice import changes_the_level
from beatneat.application.sound_sizes import PACKED, lossy_kbps, packed_bytes, plain_bytes
from beatneat.application.volume_reachability import volume_root_finder
from beatneat.db.models import AppSettingModel
from beatneat.domain.format_conversion import (
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    plan_conversion_audio,
)
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    SaveStep,
    SoundChain,
    StepKind,
)

type Work = Literal["check", "write"]

_SONG_SECONDS: Final = 240.0
_READ, _MEASURE, _RESAMPLE, _FINGERPRINT = 0.2, 0.8, 0.45, 0.3
_STEPS: Final[Mapping[StepKind, float]] = {
    StepKind.CUT: 0.0,
    StepKind.CHANNELS: 0.1,
    StepKind.RUMBLE: 0.3,
    StepKind.TONE: 0.7,
    StepKind.RANGE: 0.9,
    StepKind.LOUDNESS: 0.0,
    StepKind.LIMITER: 1.0,
    StepKind.SAVE: 0.0,
}
_ENCODE: Final[Mapping[ConversionTarget, float]] = {
    ConversionTarget.FLAC: 0.7,
    ConversionTarget.ALAC: 0.9,
    ConversionTarget.WAV: 0.1,
    ConversionTarget.AIFF: 0.1,
    ConversionTarget.MP3: 2.5,
    ConversionTarget.AAC: 16.2,
    ConversionTarget.OPUS: 2.8,
    ConversionTarget.OGG_VORBIS: 2.5,
}
_OWN_FORMAT: Final[Mapping[str, ConversionTarget]] = {
    ".flac": ConversionTarget.FLAC,
    ".m4a": ConversionTarget.AAC,
    ".mp3": ConversionTarget.MP3,
    ".opus": ConversionTarget.OPUS,
    ".ogg": ConversionTarget.OGG_VORBIS,
}
_USUAL_KBPS: Final[Mapping[ConversionTarget, int]] = {
    ConversionTarget.MP3: 245,
    ConversionTarget.AAC: 256,
    ConversionTarget.OPUS: 160,
    ConversionTarget.OGG_VORBIS: 192,
}
_CD_BYTES: Final = 44_100 * 2 * 2
_PLAIN_SUFFIXES: Final = frozenset({".wav", ".wave", ".aif", ".aiff"})
_PACKED_SUFFIXES: Final = frozenset({".flac", ".ape", ".wv", ".tta", ".shn"})
_PACKED_TARGETS: Final = frozenset({ConversionTarget.FLAC, ConversionTarget.ALAC})
_USUAL_BYTES: Final[Mapping[str, float]] = {
    **{suffix: _CD_BYTES for suffix in _PLAIN_SUFFIXES},
    **{
        suffix: _USUAL_KBPS[target] * 125
        for suffix, target in _OWN_FORMAT.items()
        if target in _USUAL_KBPS
    },
}
# Reading, hashing and tagging take a part of the time too, and the workers wait for the drive.
_BUSY: Final = 0.7
# What every song takes, however short it is: FFmpeg starts many times, once more for a measure.
_START: Final[Mapping[Work, float]] = {"check": 0.2, "write": 0.6}
_START_MEASURE: Final = 0.15
_KEY: Final = "sound-speed-v1"
_LEAST_SECONDS: Final = 5.0


@dataclass(frozen=True, slots=True)
class SongSize:
    """What the Library knows of a song before it is read."""

    suffix: str
    size_bytes: int = 0
    seconds: float | None = None
    sample_rate_hz: int | None = None
    channels: int | None = None

    @property
    def length(self) -> float:
        """Its seconds; from its size when the Library has no length for it."""

        if self.seconds:
            return self.seconds
        if not self.size_bytes:
            return _SONG_SECONDS
        return self.size_bytes / _USUAL_BYTES.get(
            self.suffix.casefold(), _CD_BYTES * PACKED[ConversionTarget.FLAC]
        )


@dataclass(frozen=True, slots=True)
class SoundEstimate:
    check_seconds: int = 0
    write_seconds: int = 0
    new_bytes: int = 0
    backup_bytes: int = 0
    workers: int = 1
    # Whether the times come from what this computer took before.
    measured: bool = False
    free_bytes: int | None = None

    def document(self) -> dict[str, Any]:
        return {
            "check_seconds": self.check_seconds,
            "write_seconds": self.write_seconds,
            "new_bytes": self.new_bytes,
            "backup_bytes": self.backup_bytes,
            "workers": self.workers,
            "measured": self.measured,
            "free_bytes": self.free_bytes,
        }


def estimate(
    chain: SoundChain, songs: Iterable[SongSize], *, workers: int, speed: Speed | None = None
) -> SoundEstimate:
    """Without a look at any song: what the songs need is only known after the check."""

    speed = speed or Speed()
    check = write = 0.0
    new_bytes = backup = 0
    for song in songs:
        seconds = song.length
        check += work_seconds("check", chain, song.suffix, seconds)
        write += work_seconds("write", chain, song.suffix, seconds)
        new_bytes += new_size(chain, song)
        backup += song.size_bytes if chain.in_place else 0
    return SoundEstimate(
        whole_seconds(check / workers * speed.check),
        whole_seconds(write / workers * speed.write),
        new_bytes,
        backup,
        workers,
        speed.measured,
    )


def whole_seconds(seconds: float) -> int:
    """Rounded, and at least one second as long as there is anything to do."""

    return max(1, round(seconds)) if seconds > 0 else 0


def work_seconds(work: Work, chain: SoundChain, suffix: str, seconds: float) -> float:
    """The work of one song on one core, before what this computer showed."""

    steps = sum(_STEPS[kind] for kind in chain.kinds)
    start = _START[work]
    if work == "check":
        cost = _READ
        asks = {LoudnessStep, LimiterStep, RangeStep}
        cost += _READ if chain.find(CutStep) is not None else 0
        if changes_the_level(chain.steps):
            early = steps - (_STEPS[StepKind.LIMITER] if chain.find(LimiterStep) else 0)
            cost += _MEASURE + early
            start += _START_MEASURE
        if chain.find(RangeStep) or not changes_the_level(chain.steps):
            whole = any(isinstance(step, tuple(asks)) for step in chain.steps)
            measured = whole or not _exact(chain)
            cost += _MEASURE if measured else 0
            start += _START_MEASURE if measured else 0
    else:
        save = chain.find(SaveStep)
        target = _target(chain, suffix)
        rate = _RESAMPLE if save is not None and _other_rate(save) else 0
        # Read and write, then read the new file twice: to prove it and with its tags in it.
        cost = _READ + steps + rate + (0.0 if target is None else _ENCODE[target])
        cost += _READ + _MEASURE + _READ
        cost += _FINGERPRINT if target is not None and not target.lossless else 0
    return start + cost * seconds / _SONG_SECONDS / _BUSY


def new_size(chain: SoundChain, song: SongSize) -> int:
    """About how large the new file gets, by what the Library knows of the song."""

    save = chain.find(SaveStep)
    seconds, rate = song.length, song.sample_rate_hz or 44_100
    channels = song.channels or 2
    down = chain.find(ChannelsStep)
    left = channels if down is None else min(channels, down.channels)
    target = save.target if save is not None else _OWN_FORMAT.get(song.suffix)
    if target is not None and not target.lossless:
        if save is None:
            return song.size_bytes
        for usual in (max(rate, 8_000), 48_000):
            try:
                audio = plan_conversion_audio(
                    ConversionSourceAudio(usual, left, 16, True), save.options()
                )
            except ConversionPlanningError:
                continue
            return round(seconds * lossy_kbps(audio) * 125)
        return 0  # the check says which songs can't have this format, such as 5.1 as MP3
    if save is None:
        return round(song.size_bytes * left / channels)
    plain = song.suffix in _PLAIN_SUFFIXES
    lossless = plain or song.suffix in _PACKED_SUFFIXES
    bits = _bits_of(song, seconds, rate, channels) if lossless else save.lossy_source_bits or 16
    new_rate = max(min(rate, save.sample_rate_cap_hz or rate), save.raise_rate_to_hz or 0)
    new_bits = min(bits, save.sample_bits_cap or bits)
    if save.target not in _PACKED_TARGETS:
        return round(plain_bytes(seconds, new_rate, left, new_bits))
    packed = lossless and not plain and song.size_bytes
    before = (
        float(song.size_bytes)
        if packed
        else plain_bytes(seconds, rate, channels, bits) * PACKED[save.target]
    )
    return round(
        packed_bytes(
            before * left / channels,
            seconds=seconds,
            channels=left,
            rates=(rate, new_rate),
            bits=(bits, new_bits),
        )
    )


def _bits_of(song: SongSize, seconds: float, rate: int, channels: int) -> int:
    """The bits of a sample, by the size of the file: the Library doesn't note them. A packed
    file with more than 13 of them for each sample was 24 bits before."""

    each = song.size_bytes * 8 / (seconds * rate * channels) if seconds else 0
    if song.suffix in _PLAIN_SUFFIXES:
        return min((8, 16, 24, 32), key=lambda bits: abs(bits - each)) if each else 16
    return 24 if each > 13 or rate > 48_000 else 16


def _exact(chain: SoundChain) -> bool:
    save = chain.find(SaveStep)
    return save is not None and save.target.lossless and not _other_rate(save)


def _other_rate(save: SaveStep) -> bool:
    return bool(save.sample_rate_cap_hz or save.raise_rate_to_hz)


def _target(chain: SoundChain, suffix: str) -> ConversionTarget | None:
    save = chain.find(SaveStep)
    return save.target if save is not None else _OWN_FORMAT.get(suffix.casefold())


@dataclass(frozen=True, slots=True)
class Speed:
    """What this computer took, for each second that was expected."""

    check: float = 1.0
    write: float = 1.0
    measured: bool = False

    @classmethod
    def of(cls, session: Session) -> Speed:
        row = session.get(AppSettingModel, _KEY)
        if row is None:
            return cls()
        try:
            values = json.loads(row.value)
            return cls(_factor(values.get("check")), _factor(values.get("write")), True)
        except (AttributeError, TypeError, ValueError):
            return cls()

    def learned(self, work: Work, *, took: float, expected: float) -> Speed:
        """Half of what was known, half of the last run. A short run says too little."""

        if took < _LEAST_SECONDS or expected <= 0:
            return self
        now = _factor(took / expected)
        before: float = getattr(self, work)
        value = now if not self.measured else (before + now) / 2
        return replace(self, **{work: value}, measured=True)

    def save(self, session: Session) -> None:
        row = session.get(AppSettingModel, _KEY)
        if row is None:
            row = AppSettingModel(key=_KEY)
            session.add(row)
        row.value = json.dumps({"check": round(self.check, 4), "write": round(self.write, 4)})
        row.updated_at = datetime.now(UTC)


def _factor(value: object) -> float:
    return min(50.0, max(0.02, float(value))) if isinstance(value, int | float) else 1.0


def free_bytes(folder: Path) -> int | None:
    """The room on the drive of ``folder``, which may not exist yet. None: it can't be asked."""

    for place in (folder, *folder.parents):
        try:
            return shutil.disk_usage(place).free
        except FileNotFoundError:
            continue
        except OSError:
            return None
    return None


def no_room(
    new_bytes: int, *, replaced_bytes: int, target: Path, recovery: Path | None, free: int | None
) -> str | None:
    """Why the new files don't fit on their drive, else None.

    A replaced song leaves room, unless its original is kept on the same drive."""

    if free is None:
        return None
    root_of = volume_root_finder()
    drive = _drive(target, root_of)
    stays = recovery is None or _drive(recovery, root_of) == drive
    needed = new_bytes - (0 if stays else replaced_bytes)
    if needed <= free:
        return None
    return (
        f"The drive {drive} has {_size(free)} free, and the new files need about {_size(needed)}."
    )


def no_room_now(
    places: Iterable[tuple[Path, int]], free: Callable[[Path], int | None] = free_bytes
) -> str | None:
    """Why the next files of a write don't fit, else None: each folder with what goes into it."""

    # Start again for every pre-write check, even within the same sound job.
    root_of = volume_root_finder()
    needed: dict[str, tuple[Path, int]] = {}
    for folder, size in places:
        drive = _drive(folder, root_of)
        first, before = needed.get(drive, (folder, 0))
        needed[drive] = (first, before + size)
    for drive, (folder, size) in needed.items():
        there = free(folder)
        if there is not None and size > there:
            return f"The drive {drive} has {_size(there)} free, and this needs about {_size(size)}."
    return None


def _drive(path: Path, root_of: Callable[[Path], Path]) -> str:
    """The letter of a drive or the name of a share. Linux and macOS have neither: there it is
    the folder the drive is at."""

    letter = os.path.splitdrive(path)[0].casefold().upper()
    return letter or str(root_of(path)).rstrip("\\")


def _size(count: int) -> str:
    return f"{count / 1e9:.1f} GB" if count >= 1e9 else f"{max(1, round(count / 1e6))} MB"


__all__ = [
    "SongSize",
    "SoundEstimate",
    "Speed",
    "Work",
    "estimate",
    "free_bytes",
    "new_size",
    "no_room",
    "no_room_now",
    "work_seconds",
]
