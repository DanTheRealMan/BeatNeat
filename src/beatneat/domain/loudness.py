"""The exact loudness tag values one confirmed metadata write owns."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

TRACK_GAIN: Final = "REPLAYGAIN_TRACK_GAIN"
TRACK_PEAK: Final = "REPLAYGAIN_TRACK_PEAK"
ALBUM_GAIN: Final = "REPLAYGAIN_ALBUM_GAIN"
ALBUM_PEAK: Final = "REPLAYGAIN_ALBUM_PEAK"
LEGACY_MEMBERSHIP: Final = "MP3_CLEANER_REPLAYGAIN_ALBUM_MEMBERSHIP"
ALBUM_MEMBERSHIP: Final = "BEATNEAT_REPLAYGAIN_ALBUM_MEMBERSHIP"
TRACK_TAGS: Final = (TRACK_GAIN, TRACK_PEAK)
ALBUM_TAGS: Final = (ALBUM_GAIN, ALBUM_PEAK, ALBUM_MEMBERSHIP)
R128_TRACK_GAIN: Final = "R128_TRACK_GAIN"
R128_ALBUM_GAIN: Final = "R128_ALBUM_GAIN"
R128_TAGS: Final = (R128_TRACK_GAIN, R128_ALBUM_GAIN)
R128_REFERENCE_LUFS: Final = -23
TAG_NAMES: Final = frozenset((*TRACK_TAGS, *ALBUM_TAGS, *R128_TAGS))
_R128_GAIN = re.compile(r"[+-]?[0-9]{1,6}")
_R128_STEPS_PER_DB: Final = 256
_R128_MINIMUM: Final = -32768
_R128_MAXIMUM: Final = 32767
_GAIN = re.compile(r"[+-]?(?:[0-9]{1,3}(?:\.[0-9]{1,9})?|\.[0-9]{1,9}) dB", re.I)
_PEAK = re.compile(r"(?:[0-9]{1,4}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})")
_MEMBERSHIP = re.compile(r"[0-9a-f]{64}")


def managed_name(name: str) -> str | None:
    """The loudness field that a free-text tag name means, in capitals; None for any other tag.

    A song that MP3 Cleaner leveled still has the album mark under its old name."""

    name = name.upper()
    if name == LEGACY_MEMBERSHIP:
        return ALBUM_MEMBERSHIP
    return name if name in TAG_NAMES else None


def valid_tag(name: str, value: object) -> bool:
    """Accept exact supported gain, peak, and membership fields for the audit."""
    if not isinstance(value, str):
        return False
    if name in R128_TAGS:
        # RFC 7845 section 5.2.1 limits the decimal ASCII representation to six characters.
        return (
            len(value) <= 6
            and _R128_GAIN.fullmatch(value) is not None
            and _R128_MINIMUM <= int(value) <= _R128_MAXIMUM
        )
    if name == ALBUM_MEMBERSHIP:
        return _MEMBERSHIP.fullmatch(value) is not None
    if name in {TRACK_GAIN, ALBUM_GAIN}:
        return _GAIN.fullmatch(value) is not None
    return name in {TRACK_PEAK, ALBUM_PEAK} and _PEAK.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class LoudnessTags:
    """Exact loudness tag values, sorted by name for the immutable manifest."""

    items: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if not self.items or len(self.items) != len(dict(self.items)):
            raise ValueError("A loudness write needs distinct managed fields.")
        if self.items != tuple(sorted(self.items)) or any(
            not valid_tag(name, value) for name, value in self.items
        ):
            raise ValueError("A loudness write needs valid ReplayGain or R128 tags.")

    def document(self) -> dict[str, str]:
        return dict(self.items)

    @classmethod
    def from_document(cls, values: object) -> LoudnessTags:
        if not isinstance(values, Mapping):
            raise ValueError("A loudness write needs a mapping of managed loudness fields.")
        if any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in values.items()
        ):
            raise ValueError("Loudness field names and values must be text.")
        return cls(tuple(sorted(values.items())))

    @classmethod
    def measured(
        cls,
        track_lufs: float,
        track_peak: float,
        *,
        reference_lufs: float,
    ) -> LoudnessTags:
        return cls.from_document(
            {
                TRACK_GAIN: gain_text(reference_lufs, track_lufs),
                TRACK_PEAK: f"{track_peak:.6f}",
            }
        )


def r128_gain_text(gain_db: float) -> str:
    """Encode a playback gain relative to the Opus header's existing output gain."""

    if type(gain_db) not in {int, float} or not -128 <= gain_db < 128:
        raise ValueError("Choose an R128 gain of at least -128 dB and below 128 dB.")
    # Round down so the written gain cannot exceed the calculated peak allowance.
    return str(math.floor(gain_db * _R128_STEPS_PER_DB))


def gain_text(reference_lufs: float, integrated_lufs: float) -> str:
    """The signed playback gain in the ReplayGain tag format."""
    if not math.isfinite(integrated_lufs):
        raise ValueError("ReplayGain needs a finite loudness measurement.")
    return f"{reference_lufs - integrated_lufs:+.2f} dB"
