"""Lossless gain for AAC-LC audio in M4A files: change every channel's ``global_gain`` (0.8.61).

AAC codes each channel of a frame with an 8-bit ``global_gain``: the start of its scale factors,
one step being 2^(1/4) in amplitude (about 1.5 dB, the same step as MP3 frame gain). Adding the
same number of steps to the global gain of every channel scales the decoded audio uniformly: the
scale factors and the noise energies follow it, while the spectral data, every frame's size,
the encoder delay and the MP4 boxes stay exactly as they were. In a stereo frame the second
channel's global gain comes after the first channel's whole coded spectrum, so each frame is
parsed down to its Huffman codes (``aac_huffman_tables``, ISO/IEC 14496-3 4.4.2 and 4.6), but
nothing is dequantised.

Only AAC-LC with a fixed channel layout, as the MP4's AudioSpecificConfig declares it.
Refused, with a plain reason (:class:`AacGainError`):

* HE-AAC, signalled in the configuration (object types 5 and 29, or an explicit SBR extension)
  or implicitly by an SBR fill element in a frame;
* a coupling channel, a program config element, prediction, gain control or 960-sample frames;
* channel elements that don't match the declared layout;
* a dynamic range fill element that declares a program reference level (a player normalising
  to it could level the gain back);
* any frame the parse can't account for to its last byte, a scale factor out of range, and a
  gain the scale factors or noise energies would not follow uniformly.

The write path mirrors MP3 frame gain: :func:`plan_aac_gain` reads and parses the exact source
bytes once, :func:`write_aac_gain_copy` writes a new disposable stage with only the global gain
bits changed, and :func:`verify_aac_gain` checks the stage's exact bytes and then decodes both
files with FFmpeg's AAC decoder and compares every sample with ``before x gain``. The inner
loops index lookup tables (built on the first parse) by the next bits of the frame; no Python
call runs per bit.
"""

from __future__ import annotations

import array
import hashlib
import math
import operator
import os
import stat
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event
from typing import Final

from beatneat.audio.decoded_audio import decode_timeout
from beatneat.audio.lossless_codec import LOCAL_AUDIO_INPUT_OPTIONS, run_streaming
from beatneat.audio.mp4_samples import Mp4LayoutError, read_mp4_audio_layout
from beatneat.media_reads import paired_verification, read_slot

AAC_GAIN_STEP_DB: Final = 20.0 * math.log10(2.0) / 4.0
AAC_SUFFIXES: Final = frozenset({".m4a", ".mp4"})
HE_AAC_REFUSAL: Final = "HE-AAC (spectral band replication) can't take lossless gain."
# A decoder that normalises playback to a frame's program reference level could undo the gain.
REFERENCE_LEVEL_REFUSAL: Final = (
    "AAC that declares a program reference level can't take lossless gain, because a player "
    "could level it back."
)
_PLAIN_REFUSALS: Final = frozenset({HE_AAC_REFUSAL, REFERENCE_LEVEL_REFUSAL})
_ID_SCE, _ID_CPE, _ID_CCE, _ID_LFE, _ID_DSE, _ID_PCE, _ID_FIL, _ID_END = range(8)
# The channel elements of each channel configuration (ISO/IEC 14496-3 Table 1.19).
_LAYOUTS: Final = {
    1: (_ID_SCE,),
    2: (_ID_CPE,),
    3: (_ID_SCE, _ID_CPE),
    4: (_ID_SCE, _ID_CPE, _ID_SCE),
    5: (_ID_SCE, _ID_CPE, _ID_CPE),
    6: (_ID_SCE, _ID_CPE, _ID_CPE, _ID_LFE),
    7: (_ID_SCE, _ID_CPE, _ID_CPE, _ID_CPE, _ID_LFE),
}
_CHANNELS: Final = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 8}
_SAMPLE_RATES: Final = (
    96_000,
    88_200,
    64_000,
    48_000,
    44_100,
    32_000,
    24_000,
    22_050,
    16_000,
    12_000,
    11_025,
    8_000,
    7_350,
)
_EIGHT_SHORT: Final = 2
_ZERO_HCB, _NOISE_HCB, _INTENSITY_HCB2 = 0, 13, 14
_EXT_DYNAMIC_RANGE, _EXT_SBR_DATA, _EXT_SBR_DATA_CRC = 11, 13, 14
# The decoder's noise energy range: FFmpeg clips outside it, which would not follow the gain.
_NOISE_LOW, _NOISE_HIGH = -100, 155
_NOISE_OFFSET, _NOISE_PRE = 90, 256
_TNS_MAX_ORDER_LONG, _TNS_MAX_ORDER_SHORT = 12, 7
_MPEG4_AUDIO, _MPEG2_AAC_LC = 0x40, 0x67
_PAD: Final = b"\x00" * 8
# Match MP3 frame gain's bound on the source read into memory.
_MAX_SOURCE_BYTES: Final = 256 * 1024 * 1024
_CANCEL_CHECK_FRAMES: Final = 256
_PCM_WIDTH: Final = 4
_PIPE_POLL_SECONDS: Final = 0.1
# Allow the decoder's floating-point rounding about 114 dB below full scale (as MP3 frame gain).
_SAMPLE_ABSOLUTE_TOLERANCE: Final = 2e-6
_SAMPLE_RELATIVE_TOLERANCE: Final = 2e-6


class AacGainError(ValueError):
    """The audio is not AAC-LC this module can change and prove (the reason is the message)."""


class AacGainCancelled(RuntimeError):
    """The caller asked to stop while the AAC audio was being read or checked."""


def _lookup(codes: tuple[int, ...], bits: tuple[int, ...]) -> tuple[int, list[int]]:
    """A table indexed by the next ``width`` bits: ``symbol << 5 | length`` (0: invalid)."""

    width = max(bits)
    table = [0] * (1 << width)
    for symbol, (code, length) in enumerate(zip(codes, bits, strict=True)):
        shift = width - length
        start = code << shift
        table[start : start + (1 << shift)] = [symbol << 5 | length] * (1 << shift)
    return width, table


def _spectral_skip(book: int, symbol: int) -> int:
    """For spectral book ``book``: the sign bits after the codeword, and the escape flags.

    Returns ``signs | escape_y << 8 | escape_z << 9`` (book 11's value 16 is an escape)."""

    if book <= 2:  # signed quads, each value -1..1: no sign bits
        return 0
    if book <= 4:  # unsigned quads, each value 0..2
        values = (symbol // 27, symbol // 9 % 3, symbol // 3 % 3, symbol % 3)
        return sum(1 for value in values if value)
    if book <= 6:  # signed pairs -4..4
        return 0
    modulus = 8 if book <= 8 else 13 if book <= 10 else 17
    y, z = divmod(symbol, modulus)
    signs = (1 if y else 0) + (1 if z else 0)
    if book == 11:
        return signs | (y == 16) << 8 | (z == 16) << 9
    return signs


@dataclass(frozen=True, slots=True)
class _Tables:
    """The parse's lookup tables: built on the first parse, so importing the module is cheap."""

    sf_width: int
    sf_table: list[int]
    # Per book (1-11): (peek width, table of ``codeword length + sign bits | escapes << 8``,
    # values per codeword); index 0 is unused.
    books: list[tuple[int, list[int], int]]
    num_swb_long: tuple[int, ...]
    num_swb_short: tuple[int, ...]
    swb_offset_long: tuple[tuple[int, ...], ...]
    swb_offset_short: tuple[tuple[int, ...], ...]


@cache
def _tables() -> _Tables:
    from beatneat.audio import aac_huffman_tables as tables

    sf_width, sf_table = _lookup(tables.SCALEFACTOR_CODES, tables.SCALEFACTOR_BITS)
    books: list[tuple[int, list[int], int]] = [(0, [], 0)]
    for book in range(1, 12):
        codes, bits = tables.SPECTRAL_CODES[book - 1], tables.SPECTRAL_BITS[book - 1]
        width, raw = _lookup(codes, bits)
        skip = [_spectral_skip(book, symbol) for symbol in range(len(codes))]
        table = [
            0
            if not entry
            else (entry & 31) + (skip[entry >> 5] & 0xFF) | (skip[entry >> 5] & 0x300)
            for entry in raw
        ]
        books.append((width, table, 4 if book <= 4 else 2))
    return _Tables(
        sf_width,
        sf_table,
        books,
        tables.NUM_SWB_LONG,
        tables.NUM_SWB_SHORT,
        tables.SWB_OFFSET_LONG,
        tables.SWB_OFFSET_SHORT,
    )


@dataclass(frozen=True, slots=True)
class FrameGains:
    """One frame's gains: the bit offset and value of each global gain that its audio uses.

    A channel whose bands are all zero or intensity bands doesn't use its global gain, which
    stays as it is (its silence scales to silence). ``headroom_up`` and ``headroom_down`` are
    the most steps every scale factor, noise energy and used global gain of the frame follows.
    """

    offsets: tuple[int, ...]
    gains: tuple[int, ...]
    headroom_up: int
    headroom_down: int


@dataclass(frozen=True, slots=True)
class AacConfig:
    """What an MP4's AudioSpecificConfig declares for AAC-LC audio."""

    sampling_index: int
    channel_configuration: int

    @property
    def sample_rate(self) -> int:
        return _SAMPLE_RATES[self.sampling_index]

    @property
    def channels(self) -> int:
        return _CHANNELS[self.channel_configuration]


def parse_audio_specific_config(data: bytes) -> AacConfig:
    """Read an AudioSpecificConfig (ISO/IEC 14496-3 1.6.2.1); refuse anything but AAC-LC."""

    value = int.from_bytes(data + _PAD, "big")
    total = (len(data) + len(_PAD)) * 8
    available = len(data) * 8
    pos = 0

    def read(count: int) -> int:
        nonlocal pos
        if pos + count > available:
            raise AacGainError("The AAC configuration is incomplete.")
        result = (value >> (total - pos - count)) & ((1 << count) - 1)
        pos += count
        return result

    def object_type() -> int:
        kind = read(5)
        return 32 + read(6) if kind == 31 else kind

    kind = object_type()
    if kind in (5, 29):
        raise AacGainError(HE_AAC_REFUSAL)
    if kind != 2:
        raise AacGainError(
            f"Only AAC-LC can take lossless gain (this is audio object type {kind})."
        )
    index = read(4)
    if index == 15:
        rate = read(24)
        if rate not in _SAMPLE_RATES:
            raise AacGainError("The AAC sampling frequency is not a standard one.")
        index = _SAMPLE_RATES.index(rate)
    if index >= len(_SAMPLE_RATES):
        raise AacGainError("The AAC sampling frequency is reserved.")
    configuration = read(4)
    if configuration not in _LAYOUTS:
        raise AacGainError("The AAC channel layout needs a program config element.")
    if read(1):
        raise AacGainError("AAC with 960-sample frames can't take lossless gain.")
    if read(1) or read(1):  # depends on a core coder; the extension flag
        raise AacGainError("The AAC configuration is not plain AAC-LC.")
    # Backward-compatible explicit SBR signalling after the AAC-LC configuration.
    if available - pos >= 16 and (value >> (total - pos - 11)) & 0x7FF == 0x2B7:
        read(11)
        if object_type() == 5 and read(1):
            raise AacGainError(HE_AAC_REFUSAL)
    return AacConfig(index, configuration)


def parse_frame(frame: bytes, sampling_index: int, channel_configuration: int) -> FrameGains:
    """Parse one AAC-LC raw data block; the global gains its audio uses and their headroom.

    The parse must end at the frame's last byte, which checks it. A frame that is HE-AAC
    raises :class:`AacGainError` with :data:`HE_AAC_REFUSAL`."""

    if not 0 <= sampling_index < len(_SAMPLE_RATES):
        raise AacGainError("unknown sampling frequency")
    layout = _LAYOUTS.get(channel_configuration)
    if layout is None:
        raise AacGainError("unsupported channel layout")
    try:
        return _parse(frame, sampling_index, layout)
    except AacGainError:
        raise
    except ValueError as error:  # a read past the padding: a negative shift count
        raise AacGainError("the frame ends early") from error


def _parse(frame: bytes, sampling_index: int, layout: tuple[int, ...]) -> FrameGains:
    value = int.from_bytes(frame + _PAD, "big")
    total = (len(frame) + len(_PAD)) * 8
    limit = len(frame) * 8
    pos = 0
    offsets: list[int] = []
    gains: list[int] = []
    elements: list[int] = []
    low, high = 255, 0
    noise_low, noise_high = _NOISE_HIGH, _NOISE_LOW
    tables = _tables()
    swb_long = tables.swb_offset_long[sampling_index]
    swb_short = tables.swb_offset_short[sampling_index]
    num_long = tables.num_swb_long[sampling_index]
    num_short = tables.num_swb_short[sampling_index]
    sf_table, sf_width = tables.sf_table, tables.sf_width
    sf_mask = (1 << sf_width) - 1
    books = tables.books

    def read(count: int) -> int:
        nonlocal pos
        result = (value >> (total - pos - count)) & ((1 << count) - 1)
        pos += count
        return result

    def ics_info() -> tuple[int, int, list[int]]:
        if read(1):
            raise AacGainError("a reserved bit is set")
        sequence = read(2)
        read(1)  # window shape
        if sequence == _EIGHT_SHORT:
            max_sfb = read(4)
            grouping = read(7)
            groups = [1]
            for bit in range(6, -1, -1):
                if grouping >> bit & 1:
                    groups[-1] += 1
                else:
                    groups.append(1)
            if max_sfb > num_short:
                raise AacGainError("too many scale factor bands")
            return sequence, max_sfb, groups
        max_sfb = read(6)
        if read(1):
            raise AacGainError("prediction is not AAC-LC")
        if max_sfb > num_long:
            raise AacGainError("too many scale factor bands")
        return sequence, max_sfb, [1]

    def channel(info: tuple[int, int, list[int]] | None) -> None:
        nonlocal pos, low, high, noise_low, noise_high
        gain_at = pos
        gain = read(8)
        sequence, max_sfb, groups = info if info is not None else ics_info()
        short = sequence == _EIGHT_SHORT
        swb = swb_short if short else swb_long
        sect_bits, sect_escape = (3, 7) if short else (5, 31)
        # Section data: each window group's bands and their codebooks.
        band_books: list[list[int]] = []
        for _group in groups:
            books_of_group = [0] * max_sfb
            band = 0
            while band < max_sfb:
                book = read(4)
                if book == 12:
                    raise AacGainError("a reserved codebook")
                length = 0
                while (increment := read(sect_bits)) == sect_escape:
                    length += sect_escape
                length += increment
                if band + length > max_sfb:
                    raise AacGainError("a section runs past the bands")
                if pos > limit:
                    raise AacGainError("the frame ends early")
                for index in range(band, band + length):
                    books_of_group[index] = book
                band += length
            band_books.append(books_of_group)
        # Scale factors: Huffman deltas from the global gain. Noise energies start 90 below it
        # (with a 9-bit first value); intensity positions start at 0 and don't depend on it.
        scale = gain
        noise = gain - _NOISE_OFFSET
        noise_first = True
        used = False
        for books_of_group in band_books:
            for book in books_of_group:
                if book == _ZERO_HCB:
                    continue
                if book == _NOISE_HCB and noise_first:
                    noise_first = False
                    noise += read(9) - _NOISE_PRE
                    used = True
                    noise_low, noise_high = min(noise_low, noise), max(noise_high, noise)
                    continue
                entry = sf_table[(value >> (total - pos - sf_width)) & sf_mask]
                if not entry:
                    raise AacGainError("an unreadable scale factor")
                pos += entry & 31
                if book >= _INTENSITY_HCB2:
                    continue
                if book == _NOISE_HCB:
                    noise += (entry >> 5) - 60
                    noise_low, noise_high = min(noise_low, noise), max(noise_high, noise)
                    continue
                used = True
                scale += (entry >> 5) - 60
                if not 0 <= scale <= 255:
                    raise AacGainError("a scale factor out of range")
                if scale < low:
                    low = scale
                if scale > high:
                    high = scale
        if used:
            offsets.append(gain_at)
            gains.append(gain)
            low, high = min(low, gain), max(high, gain)
        if read(1):  # pulse data
            if short:
                raise AacGainError("pulse data in a short window")
            pulses = read(2) + 1
            start = read(6)
            if start >= num_long:
                raise AacGainError("pulse data past the bands")
            position = swb_long[start]
            for _pulse in range(pulses):
                position += read(5)
                read(4)
                if position >= swb_long[num_long]:
                    raise AacGainError("pulse data past the spectrum")
        if read(1):  # temporal noise shaping
            windows, order_limit = (8, _TNS_MAX_ORDER_SHORT) if short else (1, _TNS_MAX_ORDER_LONG)
            for _window in range(windows):
                filters = read(1 if short else 2)
                if filters:
                    resolution = read(1)
                    for _filter in range(filters):
                        read(4 if short else 6)
                        order = read(3 if short else 5)
                        if order > order_limit:
                            raise AacGainError("a noise shaping filter order is too high")
                        if order:
                            read(1)
                            compress = read(1)
                            pos += order * (resolution + 3 - compress)
        if read(1):
            raise AacGainError("gain control is not AAC-LC")
        # Spectral data: skip every codeword with its sign bits and escapes.
        for group, books_of_group in zip(groups, band_books, strict=True):
            for band, book in enumerate(books_of_group):
                if book == _ZERO_HCB or book >= _NOISE_HCB:
                    continue
                width, table, per = books[book]
                mask = (1 << width) - 1
                count = (swb[band + 1] - swb[band]) * group // per
                for _ in range(count):
                    entry = table[(value >> (total - pos - width)) & mask]
                    if not entry:
                        raise AacGainError("unreadable spectral data")
                    pos += entry & 0xFF
                    if entry > 0xFF:
                        for flag in (0x100, 0x200):
                            if entry & flag:
                                ones = 0
                                while (value >> (total - pos - 1)) & 1:
                                    ones += 1
                                    pos += 1
                                    if ones > 8:
                                        raise AacGainError("a bad escape")
                                pos += 1 + ones + 4
                if pos > limit:
                    raise AacGainError("the frame ends early")

    while True:
        element = read(3)
        if element == _ID_END:
            break
        if element in (_ID_SCE, _ID_LFE):
            read(4)
            elements.append(element)
            channel(None)
        elif element == _ID_CPE:
            read(4)
            elements.append(element)
            if read(1):  # common window
                info = ics_info()
                ms_mask = read(2)
                if ms_mask == 3:
                    raise AacGainError("a reserved stereo mask")
                if ms_mask == 1:
                    pos += len(info[2]) * info[1]
                channel(info)
                channel(info)
            else:
                channel(None)
                channel(None)
        elif element == _ID_FIL:
            count = read(4)
            if count == 15:
                count += read(8) - 1
            end = pos + count * 8
            if count:
                kind = read(4)
                if kind in (_EXT_SBR_DATA, _EXT_SBR_DATA_CRC):
                    raise AacGainError(HE_AAC_REFUSAL)
                # Dynamic range info (4.4.2.7): skip to its program reference level flag.
                if kind == _EXT_DYNAMIC_RANGE:
                    if read(1):  # a program config element tag and reserved bits
                        read(8)
                    if read(1):  # excluded channels: 7 mask bits while more follow
                        read(7)
                        while read(1):
                            read(7)
                    if read(1):  # dynamic range bands
                        bands = 1 + read(4)
                        read(4)
                        pos += 8 * bands
                    if read(1):
                        raise AacGainError(REFERENCE_LEVEL_REFUSAL)
            pos = end
        elif element == _ID_DSE:
            read(4)
            aligned = read(1)
            count = read(8)
            if count == 255:
                count += read(8)
            if aligned:
                pos = (pos + 7) // 8 * 8
            pos += count * 8
        elif element == _ID_CCE:
            raise AacGainError("a coupling channel")
        else:
            raise AacGainError("a program config element in the audio")
        if pos > limit:
            raise AacGainError("the frame ends early")
    if (pos + 7) // 8 != len(frame):
        raise AacGainError("the parse does not end at the frame's last byte")
    if tuple(elements) != layout:
        raise AacGainError("the channel elements don't match the declared channel layout")
    if noise_low < _NOISE_LOW or noise_high > _NOISE_HIGH:
        return FrameGains(tuple(offsets), tuple(gains), 0, 0)
    up = min(255 - high, _NOISE_HIGH - noise_high)
    down = min(low, noise_low - _NOISE_LOW)
    return FrameGains(tuple(offsets), tuple(gains), up, down)


def apply_steps(frame: bytes, gains: FrameGains, steps: int) -> bytes:
    """``frame`` with each used global gain moved by ``steps`` (same size, same codes)."""

    if steps > gains.headroom_up or -steps > gains.headroom_down:
        raise AacGainError("The gain would take a scale factor out of range.")
    data = bytearray(frame)
    _patch(data, gains.offsets, gains.gains, steps)
    return bytes(data)


def _patch(data: bytearray, offsets: Sequence[int], gains: Sequence[int], steps: int) -> None:
    """Move the 8-bit gain at each bit offset by ``steps``; every other bit stays as it is."""

    for offset, gain in zip(offsets, gains, strict=True):
        byte, bit = divmod(offset, 8)
        shift = 8 - bit
        span = (data[byte] << 8 | data[byte + 1]) & ~(0xFF << shift) | (gain + steps) << shift
        data[byte] = span >> 8
        data[byte + 1] = span & 0xFF


@dataclass(frozen=True, slots=True)
class AacGainSurvey:
    """What a whole AAC-LC file allows: its frames and the steps every one of them follows."""

    source_size: int
    source_sha256: str
    sample_rate: int
    channels: int
    frame_count: int
    headroom_up: int
    headroom_down: int


@dataclass(frozen=True, slots=True)
class AacGainPlan:
    """The exact source, the steps, and the SHA-256 of the staged bytes those steps produce."""

    steps: int
    survey: AacGainSurvey
    staged_sha256: str
    # The absolute bit offset and value of every used global gain, in file order.
    offsets: array.array[int] = field(repr=False, compare=False)
    gains: bytes = field(repr=False, compare=False)

    @property
    def gain_db(self) -> float:
        return self.steps * AAC_GAIN_STEP_DB

    @property
    def source_size(self) -> int:
        return self.survey.source_size

    @property
    def source_sha256(self) -> str:
        return self.survey.source_sha256


@dataclass(frozen=True, slots=True)
class AacGainVerification:
    staged_sha256: str
    output_pcm_sha256: str
    sample_rate: int
    channels: int
    sample_frames: int
    maximum_error: float


def survey_aac_gain(
    source: Path, *, is_cancelled: Callable[[], bool] | None = None
) -> AacGainSurvey:
    """Read and parse every frame of an M4A's AAC-LC audio; how many steps it allows."""

    return _parse_file(_read_media(source), is_cancelled)[0]


def plan_aac_gain(
    source: Path, steps: int, *, is_cancelled: Callable[[], bool] | None = None
) -> AacGainPlan:
    """Bind the exact source bytes and check that every used global gain can take ``steps``."""

    _check_steps(steps)
    data = _read_media(source)
    survey, offsets, gains = _parse_file(data, is_cancelled)
    if steps > survey.headroom_up or -steps > survey.headroom_down:
        raise AacGainError(
            f"The AAC scale factors allow +{survey.headroom_up} to -{survey.headroom_down} "
            "gain steps."
        )
    changed = bytearray(data)
    _patch(changed, offsets, gains, steps)
    return AacGainPlan(steps, survey, hashlib.sha256(changed).hexdigest(), offsets, gains)


def write_aac_gain_copy(
    source: Path,
    staged: Path,
    plan: AacGainPlan,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    """Create a new disposable stage from the confirmed source bytes."""

    _write_stage(source, staged, plan, is_cancelled)


def verify_aac_gain(
    source: Path,
    staged: Path,
    plan: AacGainPlan,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
) -> AacGainVerification:
    """Check the exact staged bytes, then compare every decoded sample with ``before x gain``."""

    _check_cancelled(is_cancelled)
    _require_hash(staged, plan.source_size, plan.staged_sha256, is_cancelled)
    factor = 2.0 ** (plan.steps / 4.0)
    maximum_error, output_pcm, samples = _compare_pcm(source, staged, factor, ffmpeg, is_cancelled)
    channels = plan.survey.channels
    if samples % channels:
        raise AacGainError("The AAC decode has an incomplete sample frame.")
    _require_hash(source, plan.source_size, plan.source_sha256, is_cancelled)
    _require_hash(staged, plan.source_size, plan.staged_sha256, is_cancelled)
    return AacGainVerification(
        plan.staged_sha256,
        output_pcm,
        plan.survey.sample_rate,
        channels,
        samples // channels,
        maximum_error,
    )


def stage_aac_gain(
    source: Path,
    staged: Path,
    plan: AacGainPlan,
    *,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None = None,
) -> AacGainVerification:
    """Create and verify a disposable stage, removing that stage if verification fails."""

    owned = _write_stage(source, staged, plan, is_cancelled)
    try:
        return verify_aac_gain(source, staged, plan, ffmpeg=ffmpeg, is_cancelled=is_cancelled)
    except BaseException:
        _discard_owned_stage(staged, owned)
        raise


def _check_steps(steps: int) -> None:
    if type(steps) is not int or not steps or abs(steps) > 255:
        raise AacGainError("Choose a nonzero whole AAC gain step from -255 to 255.")


def _check_cancelled(is_cancelled: Callable[[], bool] | None) -> None:
    if is_cancelled is not None and is_cancelled():
        raise AacGainCancelled("The AAC gain check was cancelled.")


def _parse_file(
    data: bytes, is_cancelled: Callable[[], bool] | None
) -> tuple[AacGainSurvey, array.array[int], bytes]:
    try:
        layout = read_mp4_audio_layout(data)
    except Mp4LayoutError as error:
        raise AacGainError(str(error)) from error
    if layout.sample_entry != b"mp4a" or layout.object_type not in {_MPEG4_AUDIO, _MPEG2_AAC_LC}:
        raise AacGainError("Lossless gain works on MP3 and AAC-LC audio; this M4A is not AAC.")
    config = parse_audio_specific_config(layout.decoder_config)
    sampling, channels = config.sampling_index, config.channel_configuration
    offsets: array.array[int] = array.array("q")
    gains = bytearray()
    up = down = 255
    for index, (start, size) in enumerate(layout.samples):
        if not index % _CANCEL_CHECK_FRAMES:
            _check_cancelled(is_cancelled)
        try:
            parsed = parse_frame(data[start : start + size], sampling, channels)
        except AacGainError as error:
            if str(error) in _PLAIN_REFUSALS:
                raise
            raise AacGainError(
                f"Frame {index + 1:,} of the AAC audio can't be checked exactly: {error}."
            ) from error
        base = start * 8
        offsets.extend(base + offset for offset in parsed.offsets)
        gains.extend(parsed.gains)
        up = min(up, parsed.headroom_up)
        down = min(down, parsed.headroom_down)
    survey = AacGainSurvey(
        len(data),
        hashlib.sha256(data).hexdigest(),
        config.sample_rate,
        config.channels,
        len(layout.samples),
        up,
        down,
    )
    return survey, offsets, bytes(gains)


@read_slot()
def _read_media(path: Path, *, expected_size: int | None = None) -> bytes:
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            size = info.st_size
            if not stat.S_ISREG(info.st_mode) or not 0 < size <= _MAX_SOURCE_BYTES:
                raise AacGainError("The AAC file is empty or larger than 256 MiB.")
            if expected_size is not None and size != expected_size:
                raise AacGainError("The file changed after the AAC gain plan.")
            data = stream.read(size + 1)
            after = os.fstat(stream.fileno())
        if (
            len(data) != size
            or not _same_snapshot(info, after)
            or not _same_snapshot(info, path.stat())
        ):
            raise AacGainError("The AAC file changed while it was being read.")
    except OSError as error:
        raise AacGainError("The AAC file could not be read.") from error
    return data


def _same_snapshot(first: os.stat_result, last: os.stat_result) -> bool:
    return (
        os.path.samestat(first, last)
        and first.st_size == last.st_size
        and first.st_mtime_ns == last.st_mtime_ns
    )


@read_slot()
def _require_hash(
    path: Path, size: int, sha256: str, is_cancelled: Callable[[], bool] | None
) -> None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            if before.st_size != size or not stat.S_ISREG(before.st_mode):
                raise AacGainError("The file changed during AAC gain staging or verification.")
            consumed = 0
            while chunk := stream.read(1024 * 1024):
                _check_cancelled(is_cancelled)
                consumed += len(chunk)
                if consumed > size:
                    raise AacGainError("The file changed during AAC gain verification.")
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        if (
            consumed != size
            or digest.hexdigest() != sha256
            or not _same_snapshot(before, after)
            or not _same_snapshot(before, path.stat())
        ):
            raise AacGainError("The file changed during AAC gain staging or verification.")
    except OSError as error:
        raise AacGainError("The exact AAC gain file could not be verified.") from error


def _write_stage(
    source: Path, staged: Path, plan: AacGainPlan, is_cancelled: Callable[[], bool] | None
) -> os.stat_result:
    _check_cancelled(is_cancelled)
    _check_steps(plan.steps)
    data = _read_media(source, expected_size=plan.source_size)
    if hashlib.sha256(data).hexdigest() != plan.source_sha256:
        raise AacGainError("The source changed after the AAC gain plan.")
    changed = bytearray(data)
    _patch(changed, plan.offsets, plan.gains, plan.steps)
    if hashlib.sha256(changed).hexdigest() != plan.staged_sha256:
        raise AacGainError("The AAC gain plan does not match its source.")
    owned = None
    try:
        with staged.open("xb") as output:
            owned = os.fstat(output.fileno())
            output.write(changed)
            output.flush()
            os.fsync(output.fileno())
    except FileExistsError as error:
        raise AacGainError("The disposable AAC gain stage already exists.") from error
    except OSError as error:
        if owned is not None:
            _discard_owned_stage(staged, owned)
        raise AacGainError("The disposable AAC gain stage could not be written.") from error
    return owned


def _discard_owned_stage(staged: Path, owned: os.stat_result) -> None:
    with suppress(OSError):
        if os.path.samestat(staged.lstat(), owned):
            staged.unlink()


def _compare_pcm(
    source: Path,
    staged: Path,
    factor: float,
    ffmpeg: str,
    is_cancelled: Callable[[], bool] | None,
) -> tuple[float, str, int]:
    """Decode both files at once and compare them: (worst error, staged PCM SHA-256, samples)."""

    reference: Queue[bytes] = Queue(maxsize=8)
    stop = Event()
    output_pcm = hashlib.sha256()
    compared = 0
    pending_reference = pending_output = b""
    maximum_error = 0.0

    def reference_cancelled() -> bool:
        return stop.is_set() or (is_cancelled is not None and is_cancelled())

    def publish(chunk: bytes) -> None:
        while True:
            _check_cancelled(reference_cancelled)
            try:
                reference.put(chunk, timeout=_PIPE_POLL_SECONDS)
                return
            except Full:
                continue

    with paired_verification() as decoder:
        source_done = decoder.submit(_decode_pcm, source, ffmpeg, publish, reference_cancelled)

        def next_reference_chunk() -> bytes | None:
            while True:
                _check_cancelled(is_cancelled)
                try:
                    return reference.get(timeout=_PIPE_POLL_SECONDS)
                except Empty:
                    if source_done.done():
                        source_done.result()
                        with suppress(Empty):
                            return reference.get_nowait()
                        return None

        def compare(chunk: bytes) -> None:
            nonlocal compared, maximum_error, pending_reference, pending_output
            pending_output += chunk
            while len(pending_output) >= _PCM_WIDTH:
                if len(pending_reference) < _PCM_WIDTH:
                    more = next_reference_chunk()
                    if more is None:
                        raise AacGainError("The AAC gain changed the decoded sample count.")
                    pending_reference += more
                    continue
                count = min(len(pending_output), len(pending_reference))
                count -= count % _PCM_WIDTH
                error = _compare_samples(pending_reference[:count], pending_output[:count], factor)
                maximum_error = max(maximum_error, error)
                output_pcm.update(pending_output[:count])
                compared += count
                pending_reference = pending_reference[count:]
                pending_output = pending_output[count:]

        try:
            _decode_pcm(staged, ffmpeg, compare, is_cancelled)
            if pending_output or pending_reference or next_reference_chunk() is not None:
                raise AacGainError("The AAC gain changed the decoded sample count.")
            source_done.result()
        finally:
            # Either side can fail first. Release a blocked publisher and its decoder before the
            # executor joins the reader, including when the check is cancelled.
            stop.set()
    if not compared:
        raise AacGainError("The AAC audio decoded to no samples.")
    return maximum_error, output_pcm.hexdigest(), compared // _PCM_WIDTH


def _compare_samples(reference: bytes, output: bytes, factor: float) -> float:
    """The largest ``|after - before x factor|``; refuse a sample beyond the tolerance."""

    before = array.array("f", reference)
    after = array.array("f", output)
    if sys.byteorder == "big":
        before.byteswap()
        after.byteswap()
    # A NaN or an infinity makes a sum non-finite; finite audio samples never overflow one.
    if not math.isfinite(sum(before)) or not math.isfinite(sum(after)):
        raise AacGainError("The AAC gain produced invalid audio.")
    worst = max(map(abs, map(operator.sub, after, map(factor.__mul__, before))), default=0.0)
    if worst > _SAMPLE_ABSOLUTE_TOLERANCE:
        # Audio above full scale gets the same relative rounding allowance as MP3 frame gain.
        for value, adjusted in zip(before, after, strict=True):
            expected = value * factor
            allowed = max(_SAMPLE_ABSOLUTE_TOLERANCE, abs(expected) * _SAMPLE_RELATIVE_TOLERANCE)
            if abs(adjusted - expected) > allowed:
                raise AacGainError(
                    "The complete decoded AAC does not have the planned uniform gain."
                )
    return worst


def _decode_pcm(
    path: Path,
    ffmpeg: str,
    consume: Callable[[bytes], None],
    is_cancelled: Callable[[], bool] | None,
) -> None:
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-xerror",
        "-err_detect",
        "explode",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        "-f",
        "mov",
        "-c:a",
        "aac",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-c:a",
        "pcm_f32le",
        "-f",
        "f32le",
        "pipe:1",
    ]
    try:
        result = run_streaming(
            command, timeout=decode_timeout(path), on_stdout=consume, is_cancelled=is_cancelled
        )
    except OSError as error:
        raise AacGainError("The full AAC gain decode could not be verified.") from error
    _check_cancelled(is_cancelled)
    if result.returncode or result.stderr or result.timed_out or result.cancelled:
        raise AacGainError("The AAC gain requires a full, clean decode of both files.")


__all__ = [
    "AAC_GAIN_STEP_DB",
    "AAC_SUFFIXES",
    "HE_AAC_REFUSAL",
    "REFERENCE_LEVEL_REFUSAL",
    "AacConfig",
    "AacGainCancelled",
    "AacGainError",
    "AacGainPlan",
    "AacGainSurvey",
    "AacGainVerification",
    "FrameGains",
    "apply_steps",
    "parse_audio_specific_config",
    "parse_frame",
    "plan_aac_gain",
    "stage_aac_gain",
    "survey_aac_gain",
    "verify_aac_gain",
    "write_aac_gain_copy",
]
