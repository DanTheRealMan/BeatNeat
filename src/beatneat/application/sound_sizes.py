"""About how large a new file of the Sound workshop gets, before it is made.

WAV and AIFF hold every sample, so their size is exact. A packed file is judged by how small this
very song was before: what a change of the sample rate, the bits or the loudness does to that was
measured on made-up music. The lossy encoders keep near the bitrate they are asked for.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from itertools import pairwise
from typing import Final

from beatneat.domain.format_conversion import (
    OPUS_KBPS_A_CHANNEL,
    ConversionAudioPlan,
    ConversionTarget,
    Mp3Preset,
)

# About how small a packed file gets, of its plain samples, when nothing is known of the song.
PACKED: Final[Mapping[ConversionTarget, float]] = {
    ConversionTarget.FLAC: 0.62,
    ConversionTarget.ALAC: 0.64,
    ConversionTarget.WAV: 1.0,
    ConversionTarget.AIFF: 1.0,
}
# The bits that a packed sample takes at least, where the dither is louder than the music.
_LEAST_BITS: Final = 4.5
# What each sample takes that a higher rate adds. There is nothing in it but the dither, yet the
# louder the sound, the less of that a packed file can use.
_ADDED_BITS: Final = 2.2
_ADDED_SHARE: Final = 0.3
_ADDED_FROM: Final = 9.0
_DB_A_BIT: Final = 6.02
_MP3_KBPS: Final[Mapping[Mp3Preset, int]] = {Mp3Preset.V0: 245, Mp3Preset.V2: 190}
_VORBIS_KBPS: Final[Sequence[tuple[float, int]]] = (
    (-1, 48),
    (0, 64),
    (1, 80),
    (2, 96),
    (3, 112),
    (4, 128),
    (5, 160),
    (6, 192),
    (7, 224),
    (8, 256),
    (9, 320),
    (10, 500),
)
_USUAL_KBPS: Final = 192
# With a variable bitrate one channel, or half of the tones, takes about half.
_HALF: Final = 0.52
# AAC takes no more than these bits for one sample.
_AAC_BITS: Final = 4.5


def larger(codec: str, target: ConversionTarget) -> float:
    """How large the same samples get in another packed format: ALAC is a little behind FLAC."""

    own = {"flac": ConversionTarget.FLAC, "alac": ConversionTarget.ALAC}.get(codec.casefold())
    return 1.0 if own is None else PACKED[target] / PACKED[own]


def plain_bytes(seconds: float, rate: int, channels: int, bits: int) -> float:
    """The samples themselves."""

    return seconds * rate * channels * bits / 8


def packed_bytes(
    before_bytes: float,
    *,
    seconds: float,
    channels: int,
    rates: tuple[int, int],
    bits: tuple[int, int],
    louder_db: float = 0.0,
) -> float:
    """How large the samples of a packed file get that took ``before_bytes`` before.

    ``rates`` and ``bits`` are those of the song and of the new file, ``louder_db`` its gain."""

    rate, new_rate = rates
    old_bits, new_bits = bits
    if not (seconds and channels and rate):
        return 0.0
    each = before_bytes * 8 / (seconds * rate * channels)
    fewer = max(0, old_bits - new_bits)
    if fewer or louder_db:
        after = each - fewer + louder_db / _DB_A_BIT
        # Two noises add up by their strength, not by their bits.
        after = math.log2(4**after + 4 ** min(_LEAST_BITS, each)) / 2
        each = min(after, each) if louder_db <= 0 else after
    added = _ADDED_BITS + _ADDED_SHARE * max(0.0, each - _ADDED_FROM)
    total = each * min(rate, new_rate) + added * max(0, new_rate - rate)
    return min(seconds * total * channels / 8, plain_bytes(seconds, new_rate, channels, new_bits))


def lossy_kbps(audio: ConversionAudioPlan) -> int:
    """About the bitrate of a lossy file."""

    rate, channels = audio.sample_rate_hz, audio.channels
    kbps: float = audio.bitrate_kbps or _USUAL_KBPS
    if audio.target is ConversionTarget.OPUS:
        return round(min(kbps, OPUS_KBPS_A_CHANNEL * channels))
    if audio.target is ConversionTarget.AAC:
        return round(min(kbps, _AAC_BITS * channels * rate / 1000))
    if audio.mp3_preset is Mp3Preset.CBR_320:
        return 320
    if audio.mp3_preset is not None:
        kbps = _MP3_KBPS[audio.mp3_preset]
    elif audio.target is ConversionTarget.OGG_VORBIS and audio.quality is not None:
        kbps = _between(_VORBIS_KBPS, float(audio.quality))
    if channels == 1:
        kbps *= _HALF
    return round(kbps * _HALF if rate <= 24_000 else kbps)


def _between(table: Sequence[tuple[float, int]], at: float) -> float:
    for (low, first), (high, then) in pairwise(table):
        if at <= high:
            return first + (then - first) * max(0.0, at - low) / (high - low)
    return table[-1][1]


__all__ = ["PACKED", "larger", "lossy_kbps", "packed_bytes", "plain_bytes"]
