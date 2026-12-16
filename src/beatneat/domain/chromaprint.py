"""Chromaprint fingerprints: decompression and comparison (0.7.85).

``fpcalc`` prints a fingerprint compressed and base64-encoded (URL-safe, unpadded), as the
inventory stores it. Two rips of one recording (another encoder, bit rate or format: an MP3 at
128 kbps and a FLAC of the same CD track) never have the same compressed fingerprint, so its
digest proves only identical decodes. Decompressed, a fingerprint is one 32-bit sub-fingerprint
per 0.1238 s of audio; two encodings of one recording differ in a few percent of their bits,
two different recordings (another take, a live version, another song) in about half.

:func:`decompress_fingerprint` follows Chromaprint's ``FingerprintDecompressor``: one byte of
algorithm, the number of sub-fingerprints in three bytes (big-endian), then the bit positions
that change from one sub-fingerprint to the next as 3-bit values (little-endian bit order; a
zero ends a sub-fingerprint, a 7 continues in a 5-bit value of the section after them).
:func:`fingerprint_bit_error_rate` aligns two decompressed fingerprints over a bounded offset
and returns the smallest share of differing bits. Pure functions, no I/O.

0.8.12 (the Duplicates comparison at production size): one Compare copies decompressed about
14,500 fingerprints and compared about 26,000 pairs; the bit reading was quadratic (every value
shifted the whole body) and each comparison packed both prints again. :func:`decompress_packed`
reads the same values in linear time, straight into the packed integer the comparisons use
(:class:`PackedFingerprint`), and :func:`packed_bit_error_rate` compares two packed prints with the
very arithmetic of :func:`fingerprint_bit_error_rate`, which now delegates to it. Every result is
the one the earlier code gave (a test compares them with the earlier implementation).
"""

from __future__ import annotations

import base64
import struct
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import chain
from operator import methodcaller
from typing import Final

# Chromaprint's normal 3-bit value that continues in the 5-bit section.
_MAX_NORMAL_VALUE: Final = 7
# One sub-fingerprint covers 4096 samples at 11025 Hz with a third overlap: about 0.1238 s.
SECONDS_PER_ITEM: Final = 0.1238
# Two encodings of one recording start within a few seconds of each other (leading silence, an
# encoder's delay): offsets up to this many items are tried. 0.7.92:
# about 10 s (was 40 items, about 5 s): copies of one recording with 2-5 s more lead-in scored a
# bit error of 0.16-0.27 at the edge of the old window instead of about 0.05 once aligned.
MAX_ALIGNMENT_ITEMS: Final = 81
# The overlap a comparison needs (about 30 s).
MIN_OVERLAP_ITEMS: Final = 240
# 0.7.94 part B, A9: copies of one recording whose lead-ins differ by more than ten
# seconds (a review needed offsets up to 50 s) are aligned by a coarse-to-fine search
# up to ``fingerprint_alignment_max_seconds`` (60 s by default, 10-90): beyond the exact search of
# ``MAX_ALIGNMENT_ITEMS`` a coarse pass scores every ``COARSE_STEP_ITEMS``-th offset on one in
# ``COARSE_SUBSAMPLE`` sub-fingerprints (an eighth of the bits: the score of a 4-minute pair still
# within about 0.01), then the ``COARSE_CANDIDATES`` best are refined within ``FINE_RADIUS_ITEMS``
# at full resolution. Every offset is scored coarsely: neighbouring sub-fingerprints of a
# misaligned pair share too few bits for a one-second grid to find the true offset reliably.
DEFAULT_ALIGNMENT_SECONDS: Final = 60.0
COARSE_STEP_ITEMS: Final = 1
COARSE_SUBSAMPLE: Final = 8
COARSE_CANDIDATES: Final = 3
FINE_RADIUS_ITEMS: Final = 3
# The bit error rate under which two fingerprints are one recording. Measured (0.7.85): the
# MP3 and FLAC rips of one track differ in 2-9 % of their bits; another recording of the song
# (a live take, a re-recording, a remix) in 30 % or more; unrelated songs in about 50 %.
MATCH_BIT_ERROR_RATE: Final = 0.15
# 0.7.96 part A, ruling cz: a radio or tape rip started and stopped by hand runs a
# few seconds longer and its tape speed drifts, so one global alignment of the two prints scores
# above the match rate although every stretch of the music matches. The segmented comparison
# aligns each window of about 10 s on its own (within ``SEGMENT_MAXIMUM_OFFSET_ITEMS``, about 20 s,
# of its own position) and takes the median window: lead-in, lead-out and drift do not
# count. A median at most ``SEGMENT_MATCH_BIT_ERROR_RATE`` is the same recording.
SEGMENT_WINDOW_ITEMS: Final = 80
SEGMENT_MAXIMUM_OFFSET_ITEMS: Final = 2 * MAX_ALIGNMENT_ITEMS
SEGMENT_MINIMUM_WINDOWS: Final = 2
SEGMENT_MATCH_BIT_ERROR_RATE: Final = 0.20
# 0.7.96 part B: a clip shorter than ``MIN_OVERLAP_ITEMS`` (about
# 30 s) is compared by containment: it is the same recording as a longer copy when it lies inside
# it, at any offset, over at least ``CONTAINMENT_MIN_SHARE`` of its own sub-fingerprints (Homer's
# 19.8 s beer song inside the 39.8 s album track; the Bud Light ad, 50 s of a 63 s CD track). A
# clip under ``CONTAINMENT_MIN_ITEMS`` (about 3 s) is too short, and a clip whose
# sub-fingerprints barely vary (silence, a steady tone: under ``CONTAINMENT_MIN_VARIETY`` distinct
# values) matches too much to count.
CONTAINMENT_MIN_SHARE: Final = 0.8
CONTAINMENT_MIN_ITEMS: Final = 24
CONTAINMENT_MIN_VARIETY: Final = 0.5
# 0.7.97 part A (P3-13):
# 15-second windows of one print, each aligned at its best offset anywhere in the other, tell
# apart what one whole-file bit error cannot: another mix of the same take (every window 0.15-0.27
# at about the same shift: Al Green's "Heaven"), another recording (0.36-0.43 at scattered shifts:
# Ned Miller, Coolio) and an edit or overlay (windows that match at shifts that jump: the
# Jock Jams "Timber" mix).
WINDOW_COMPARE_ITEMS: Final = 121
WINDOW_MINIMUM_WINDOWS: Final = 3
WINDOW_SAME_TAKE_MAXIMUM: Final = 0.30
WINDOW_STEADY_SHIFT_ITEMS: Final = 16
WINDOW_MATCH_SHARE: Final = 0.6


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """A decompressed Chromaprint fingerprint."""

    algorithm: int
    items: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PackedFingerprint:
    """0.8.12: a decompressed fingerprint as one integer, sub-fingerprint ``i`` in bits
    ``32 i`` to ``32 i + 31`` (what every comparison reads), with its algorithm and length."""

    algorithm: int
    count: int
    packed: int

    @classmethod
    def of(cls, fingerprint: Fingerprint) -> PackedFingerprint:
        return cls(fingerprint.algorithm, len(fingerprint.items), _packed(fingerprint.items))

    def unpacked(self) -> Fingerprint:
        """The same fingerprint with its sub-fingerprints as integers."""

        data = self.packed.to_bytes(4 * self.count, "little")
        return Fingerprint(self.algorithm, struct.unpack(f"<{self.count}I", data))


def _bits(data: bytes, width: int, count: int, offset: int = 0) -> list[int]:
    """``count`` unsigned ``width``-bit values of ``data`` from byte ``offset``, little-endian
    (zeros past the end).

    ``width`` bytes hold exactly eight values, so the data is read in such slices: linear in the
    data (0.8.12; one shift of the whole data per value was quadratic)."""

    if count <= 0:
        return []
    mask = (1 << width) - 1
    body = data[offset:]
    needed = -(-count // 8) * width
    if len(body) < needed:
        body += bytes(needed - len(body))
    shifts = [index * width for index in range(8)]
    values: list[int] = []
    extend = values.extend
    for start in range(0, needed, width):
        chunk = int.from_bytes(body[start : start + width], "little")
        extend([(chunk >> shift) & mask for shift in shifts])
    del values[count:]
    return values


# 0.8.12, the linear decompression: each 3-bit value (an octal digit of the little-endian body)
# becomes the bits it adds to its sub-fingerprint's changes, least significant first: a value v
# moves v bit positions and sets the bit there ("a" a clear bit, "b" a set one, "x" the 7 that
# continues in the 5-bit section); a zero ends the sub-fingerprint ("|"). The letters keep one
# replacement from touching another's output.
_VALUE_TEXT: Final = (
    (b"0", b"|"),
    *((str(value).encode("ascii"), b"a" * (value - 1) + b"b") for value in range(1, 7)),
    (b"7", b"a" * (_MAX_NORMAL_VALUE - 1) + b"x"),
)
# A 7 continued by the 5-bit value e moves 7 + e positions: six more clear bits, e more, a set one.
_EXCEPTIONAL_TEXT: Final = tuple(b"a" * extra + b"b" for extra in range(32))
_ITEM_BITS: Final = 32
_PAD_ITEM: Final = methodcaller("ljust", _ITEM_BITS, b"a")
_TEXT_BITS: Final = bytes.maketrans(b"ab", b"01")


def decompress_packed(text: str) -> PackedFingerprint | None:
    """The sub-fingerprints of a compressed, base64-encoded Chromaprint fingerprint, packed, or
    None when the text is not one (0.8.12; the values of :func:`decompress_fingerprint`).

    The 3-bit values are the body's octal digits; their bits per sub-fingerprint are spelled as
    text and read as one binary number of the changes, and the sub-fingerprints are the running
    XOR of the changes, taken on the whole packed number in doubling steps."""

    if not isinstance(text, str) or not text.strip():
        return None
    value = text.strip()
    try:
        data = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError):
        return None
    if len(data) < 4:
        return None
    algorithm = data[0]
    expected = int.from_bytes(data[1:4], "big")
    if expected <= 0:
        return None
    body = data[4:]
    available = len(body) * 8 // 3
    # The ``available`` 3-bit values, first value first (zeros past the highest set bit).
    digits = format(int.from_bytes(body, "little"), "o").encode("ascii")[::-1]
    if len(digits) < available:
        digits += b"0" * (available - len(digits))
    else:
        digits = digits[:available]
    # The values up to the ``expected``-th zero (the end of the last sub-fingerprint).
    runs = digits.split(b"0", expected)
    if len(runs) <= expected:
        return None
    end = sum(map(len, runs[:expected])) + expected
    normal = digits[:end]
    exceptional = normal.count(b"7")
    for digit, spelled in _VALUE_TEXT:
        normal = normal.replace(digit, spelled)
    if exceptional:
        offset = (end * 3 + 7) // 8
        if len(body) < offset + (exceptional * 5 + 7) // 8:
            return None
        pieces = [_EXCEPTIONAL_TEXT[extra] for extra in _bits(body, 5, exceptional, offset)]
        pieces.append(b"")
        normal = b"".join(chain.from_iterable(zip(normal.split(b"x"), pieces, strict=True)))
    items = normal.split(b"|")
    del items[expected:]
    if max(map(len, items)) > _ITEM_BITS:
        return None  # a change past the 32nd bit
    width = _ITEM_BITS * expected
    changes = int(b"".join(map(_PAD_ITEM, items)).translate(_TEXT_BITS)[::-1], 2)
    mask = (1 << width) - 1
    shift = _ITEM_BITS
    while shift < width:
        changes = (changes ^ (changes << shift)) & mask
        shift <<= 1
    return PackedFingerprint(algorithm=algorithm, count=expected, packed=changes)


def decompress_fingerprint(text: str) -> Fingerprint | None:
    """The sub-fingerprints of a compressed, base64-encoded Chromaprint fingerprint, or None
    when the text is not one."""

    found = decompress_packed(text)
    return None if found is None else found.unpacked()


def compress_fingerprint(items: Sequence[int], algorithm: int = 1) -> str:
    """The compressed, base64-encoded form of ``items`` (Chromaprint's
    ``FingerprintCompressor``): the inverse of :func:`decompress_fingerprint`."""

    normal: list[int] = []
    exceptional: list[int] = []
    previous = 0
    for index, item in enumerate(items):
        value = item & 0xFFFFFFFF
        difference = value ^ previous if index else value
        previous = value
        bit = 1
        last = 0
        while difference:
            if difference & 1:
                step = bit - last
                if step >= _MAX_NORMAL_VALUE:
                    normal.append(_MAX_NORMAL_VALUE)
                    exceptional.append(step - _MAX_NORMAL_VALUE)
                else:
                    normal.append(step)
                last = bit
            difference >>= 1
            bit += 1
        normal.append(0)

    def pack(values: Sequence[int], width: int) -> bytes:
        stream = 0
        for index, value in enumerate(values):
            stream |= value << (index * width)
        return stream.to_bytes((len(values) * width + 7) // 8, "little")

    count = len(items)
    data = bytes([algorithm & 0xFF, (count >> 16) & 0xFF, (count >> 8) & 0xFF, count & 0xFF])
    data += pack(normal, 3) + pack(exceptional, 5)
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


@dataclass(frozen=True, slots=True)
class FingerprintComparison:
    """The best alignment of two fingerprints."""

    bit_error_rate: float
    offset_items: int
    overlap_items: int
    # 0.7.92: the unaligned score (offset 0), kept for the evidence; None without the overlap.
    raw_bit_error_rate: float | None = None
    # 0.7.94 (A9): how many offsets were scored (coarse sub-sampled and full ones), the CPU bound.
    offsets_scored: int | None = None
    # 0.7.96 part B: the overlap this comparison needed (a containment needs 80 %
    # of the clip; every other comparison about 30 s), and whether it was a containment.
    min_overlap: int = MIN_OVERLAP_ITEMS
    containment: bool = False

    @property
    def offset_seconds(self) -> float:
        return round(self.offset_items * SECONDS_PER_ITEM, 2)

    def matches(self, threshold: float = MATCH_BIT_ERROR_RATE) -> bool:
        return self.overlap_items >= self.min_overlap and self.bit_error_rate <= threshold


def contained_bit_error_rate(
    first: Sequence[int],
    second: Sequence[int],
    *,
    min_share: float = CONTAINMENT_MIN_SHARE,
) -> FingerprintComparison | None:
    """0.7.96 part B: the shorter fingerprint inside the longer one, scored exactly
    at every offset where it overlaps by at least ``min_share`` of its own length (a positive
    offset: ``first[i]`` against ``second[i + offset]``, as in
    :func:`fingerprint_bit_error_rate`); None for a clip under ``CONTAINMENT_MIN_ITEMS``, one too
    uniform to identify, or no such overlap."""

    swapped = len(first) > len(second)
    short, long = (second, first) if swapped else (first, second)
    if len(short) < CONTAINMENT_MIN_ITEMS or not long:
        return None
    if len(set(short)) < CONTAINMENT_MIN_VARIETY * len(short):
        return None
    need = max(CONTAINMENT_MIN_ITEMS, -(-int(min_share * 1000) * len(short) // 1000))
    packed_short = _packed(short)
    packed_long = _packed(long)
    best: FingerprintComparison | None = None
    scored = 0
    for offset in range(-(len(short) - need), len(long) - need + 1):
        start_short = max(0, -offset)
        start_long = max(0, offset)
        overlap = min(len(short) - start_short, len(long) - start_long)
        if overlap < need:
            continue
        scored += 1
        mask = (1 << (32 * overlap)) - 1
        errors = (
            ((packed_short >> (32 * start_short)) ^ (packed_long >> (32 * start_long))) & mask
        ).bit_count()
        rate = errors / (32 * overlap)
        if best is None or rate < best.bit_error_rate:
            best = FingerprintComparison(
                round(rate, 4),
                -offset if swapped else offset,
                overlap,
                min_overlap=need,
                containment=True,
            )
    return None if best is None else replace(best, offsets_scored=scored)


def fingerprint_bit_error_rate(
    first: Sequence[int],
    second: Sequence[int],
    *,
    max_offset: int = MAX_ALIGNMENT_ITEMS,
    min_overlap: int = MIN_OVERLAP_ITEMS,
) -> FingerprintComparison | None:
    """The smallest share of differing bits of ``first`` and ``second`` over every offset up to
    ``max_offset`` items with at least ``min_overlap`` items in common, or None."""

    # Each fingerprint as one integer, sub-fingerprint i in bits 32i..32i+31: an alignment's
    # differing bits are one XOR and one bit count of two shifted, masked integers (in C), not a
    # Python loop over the items (an audit compares thousands of pairs at 81 offsets each).
    return _best_alignment(
        _packed(first),
        len(first),
        _packed(second),
        len(second),
        max_offset=max_offset,
        min_overlap=min_overlap,
    )


def packed_bit_error_rate(
    first: PackedFingerprint,
    second: PackedFingerprint,
    *,
    max_offset: int = MAX_ALIGNMENT_ITEMS,
    min_overlap: int = MIN_OVERLAP_ITEMS,
) -> FingerprintComparison | None:
    """:func:`fingerprint_bit_error_rate` of two packed fingerprints (0.8.12: the duplicates
    audit keeps each print packed once instead of packing it for every comparison)."""

    return _best_alignment(
        first.packed,
        first.count,
        second.packed,
        second.count,
        max_offset=max_offset,
        min_overlap=min_overlap,
    )


def _best_alignment(
    packed_first: int,
    count_first: int,
    packed_second: int,
    count_second: int,
    *,
    max_offset: int,
    min_overlap: int,
) -> FingerprintComparison | None:
    """The comparison of :func:`fingerprint_bit_error_rate` over two packed prints.

    0.8.12: the same offsets, bit counts, rates and rounding in the same order (the first offset
    with the smallest rate wins, as each rate is compared with the best rate rounded); a print
    starting at its first item is not shifted, and one mask serves every offset of one overlap."""

    best_rate = 0.0
    best_offset: int | None = None
    best_overlap = 0
    raw: float | None = None
    masks: dict[int, int] = {}
    for offset in range(-max_offset, max_offset + 1):
        start_first = max(0, -offset)
        start_second = max(0, offset)
        overlap = min(count_first - start_first, count_second - start_second)
        if overlap < min_overlap:
            continue
        mask = masks.get(overlap)
        if mask is None:
            mask = masks[overlap] = (1 << (32 * overlap)) - 1
        if start_first:
            difference = (packed_first >> (32 * start_first)) ^ packed_second
        elif start_second:
            difference = packed_first ^ (packed_second >> (32 * start_second))
        else:
            difference = packed_first ^ packed_second
        rate = (difference & mask).bit_count() / (32 * overlap)
        if offset == 0:
            raw = round(rate, 4)
        if best_offset is None or rate < best_rate:
            best_rate = round(rate, 4)
            best_offset = offset
            best_overlap = overlap
    if best_offset is None:
        return None
    return FingerprintComparison(best_rate, best_offset, best_overlap, raw_bit_error_rate=raw)


def alignment_items(seconds: float) -> int:
    """The offset in sub-fingerprints ``seconds`` of audio span, never below the exact search of
    ``MAX_ALIGNMENT_ITEMS`` (about 10 s)."""

    return max(MAX_ALIGNMENT_ITEMS, round(max(0.0, seconds) / SECONDS_PER_ITEM))


def aligned_bit_error_rate(
    first: Sequence[int],
    second: Sequence[int],
    *,
    max_seconds: float = DEFAULT_ALIGNMENT_SECONDS,
    min_overlap: int = MIN_OVERLAP_ITEMS,
) -> FingerprintComparison | None:
    """The best alignment of two fingerprints over up to ``max_seconds`` either way (0.7.94, A9).

    Offsets up to ``MAX_ALIGNMENT_ITEMS`` (about 10 s) are all scored exactly, as 0.7.92 did, so
    nearby alignments give the same answer as :func:`fingerprint_bit_error_rate`. Beyond them a
    coarse pass scores every ``COARSE_STEP_ITEMS``-th offset on one in ``COARSE_SUBSAMPLE``
    sub-fingerprints (an eighth of the bits each), and the ``COARSE_CANDIDATES`` best coarse
    offsets are scored exactly within ``FINE_RADIUS_ITEMS``. The CPU per comparison is bounded:
    ``offsets_scored`` is at most 163 exact offsets + the coarse offsets of the wider window
    (each an eighth of an exact one) + ``COARSE_CANDIDATES`` x (2 x ``FINE_RADIUS_ITEMS`` + 1)
    exact offsets: about 300 exact-offset costs at 60 s instead of 970."""

    near = fingerprint_bit_error_rate(first, second, min_overlap=min_overlap)
    limit = alignment_items(max_seconds)
    scored = 2 * MAX_ALIGNMENT_ITEMS + 1
    if limit <= MAX_ALIGNMENT_ITEMS:
        return None if near is None else replace(near, offsets_scored=scored)
    packed_first = _packed(first)
    packed_second = _packed(second)
    phases_first = [_packed(first[phase::COARSE_SUBSAMPLE]) for phase in range(COARSE_SUBSAMPLE)]
    phases_second = [_packed(second[phase::COARSE_SUBSAMPLE]) for phase in range(COARSE_SUBSAMPLE)]
    counts_first = [len(first[phase::COARSE_SUBSAMPLE]) for phase in range(COARSE_SUBSAMPLE)]
    counts_second = [len(second[phase::COARSE_SUBSAMPLE]) for phase in range(COARSE_SUBSAMPLE)]

    def overlap_at(offset: int) -> int:
        return min(len(first) - max(0, -offset), len(second) - max(0, offset))

    def coarse_rate(offset: int) -> float | None:
        if overlap_at(offset) < min_overlap:
            return None
        if offset >= 0:
            phase_first, skip_first = 0, 0
            phase_second, skip_second = offset % COARSE_SUBSAMPLE, offset // COARSE_SUBSAMPLE
        else:
            phase_first, skip_first = (-offset) % COARSE_SUBSAMPLE, (-offset) // COARSE_SUBSAMPLE
            phase_second, skip_second = 0, 0
        count = min(
            counts_first[phase_first] - skip_first, counts_second[phase_second] - skip_second
        )
        if count <= 0:
            return None
        mask = (1 << (32 * count)) - 1
        errors = (
            (
                (phases_first[phase_first] >> (32 * skip_first))
                ^ (phases_second[phase_second] >> (32 * skip_second))
            )
            & mask
        ).bit_count()
        return errors / (32 * count)

    def exact_rate(offset: int) -> tuple[float, int] | None:
        overlap = overlap_at(offset)
        if overlap < min_overlap:
            return None
        start_first = max(0, -offset)
        start_second = max(0, offset)
        mask = (1 << (32 * overlap)) - 1
        errors = (
            ((packed_first >> (32 * start_first)) ^ (packed_second >> (32 * start_second))) & mask
        ).bit_count()
        return errors / (32 * overlap), overlap

    coarse: list[tuple[float, int]] = []
    for magnitude in range(MAX_ALIGNMENT_ITEMS + 1, limit + 1, COARSE_STEP_ITEMS):
        for offset in (magnitude, -magnitude):
            rate = coarse_rate(offset)
            scored += 1
            if rate is not None:
                coarse.append((rate, offset))
    best = near
    refined: set[int] = set()
    for _rate, centre in sorted(coarse)[:COARSE_CANDIDATES]:
        for offset in range(centre - FINE_RADIUS_ITEMS, centre + FINE_RADIUS_ITEMS + 1):
            if abs(offset) <= MAX_ALIGNMENT_ITEMS or abs(offset) > limit or offset in refined:
                continue
            refined.add(offset)
            scored += 1
            found = exact_rate(offset)
            if found is None:
                continue
            rate, overlap = found
            if best is None or rate < best.bit_error_rate:
                best = FingerprintComparison(
                    round(rate, 4),
                    offset,
                    overlap,
                    raw_bit_error_rate=None if near is None else near.raw_bit_error_rate,
                )
    return None if best is None else replace(best, offsets_scored=scored)


def segmented_bit_error_rate(
    first: Sequence[int],
    second: Sequence[int],
    *,
    window_items: int = SEGMENT_WINDOW_ITEMS,
    max_offset_items: int = SEGMENT_MAXIMUM_OFFSET_ITEMS,
    min_windows: int = SEGMENT_MINIMUM_WINDOWS,
) -> float | None:
    """The median bit error rate of ``first``'s windows of ``window_items``, each aligned on its
    own against ``second`` within ``max_offset_items`` of its own position (0.7.96, ruling cz: a
    lead-in, lead-out and tape-speed tolerant comparison), or None with fewer than
    ``min_windows`` comparable windows."""

    if window_items <= 0 or len(first) < window_items or len(second) < window_items:
        return None
    packed_second = _packed(second)
    mask = (1 << (32 * window_items)) - 1
    rates: list[float] = []
    for start in range(0, len(first) - window_items + 1, window_items):
        window = _packed(first[start : start + window_items])
        best: float | None = None
        low = max(0, start - max_offset_items)
        high = min(len(second) - window_items, start + max_offset_items)
        for offset in range(low, high + 1):
            errors = (window ^ ((packed_second >> (32 * offset)) & mask)).bit_count()
            rate = errors / (32 * window_items)
            if best is None or rate < best:
                best = rate
        if best is not None:
            rates.append(best)
    if len(rates) < min_windows:
        return None
    ordered = sorted(rates)
    middle = len(ordered) // 2
    median = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
    return round(median, 4)


@dataclass(frozen=True, slots=True)
class WindowScore:
    """One window of the first print: its start, the best offset in the second and the bit
    error there (items)."""

    start_items: int
    offset_items: int
    bit_error_rate: float

    @property
    def shift_items(self) -> int:
        return self.offset_items - self.start_items

    def document(self) -> dict[str, float]:
        return {
            "start_seconds": round(self.start_items * SECONDS_PER_ITEM, 1),
            "shift_seconds": round(self.shift_items * SECONDS_PER_ITEM, 1),
            "bit_error_rate": round(self.bit_error_rate, 4),
        }


@dataclass(frozen=True, slots=True)
class WindowComparison:
    """0.7.97 part A (P3-13): the windowed comparison of two prints and its class:
    ``same_recording`` (most windows match at one shift), ``same_take_other_mix`` (most windows
    within 0.30 at one shift, few matching), ``edit_or_overlay`` (matching windows at shifts that
    jump) or ``other_recording``."""

    kind: str
    windows: tuple[WindowScore, ...]
    median_bit_error_rate: float
    steady_share: float

    def document(self) -> dict[str, object]:
        return {
            "class": self.kind,
            "median_bit_error_rate": round(self.median_bit_error_rate, 4),
            "steady_share": round(self.steady_share, 3),
            "windows": [window.document() for window in self.windows[:40]],
        }


def window_compare(
    first: Sequence[int],
    second: Sequence[int],
    *,
    window_items: int = WINDOW_COMPARE_ITEMS,
    min_windows: int = WINDOW_MINIMUM_WINDOWS,
) -> WindowComparison | None:
    """0.7.97 part A (P3-13): ``first`` in windows of ``window_items`` (about 15 s),
    each aligned at its best offset anywhere in ``second``; the class (see
    :class:`WindowComparison`), or None with fewer than ``min_windows`` windows."""

    if window_items <= 0 or len(first) < window_items or len(second) < window_items:
        return None
    packed_second = _packed(second)
    mask = (1 << (32 * window_items)) - 1
    windows: list[WindowScore] = []
    for start in range(0, len(first) - window_items + 1, window_items):
        window = _packed(first[start : start + window_items])
        best: tuple[float, int] | None = None
        for offset in range(0, len(second) - window_items + 1):
            errors = (window ^ ((packed_second >> (32 * offset)) & mask)).bit_count()
            rate = errors / (32 * window_items)
            if best is None or rate < best[0]:
                best = (rate, offset)
        if best is not None:
            windows.append(WindowScore(start, best[1], best[0]))
    if len(windows) < min_windows:
        return None
    rates = sorted(window.bit_error_rate for window in windows)
    middle = len(rates) // 2
    median = rates[middle] if len(rates) % 2 else (rates[middle - 1] + rates[middle]) / 2
    shifts = sorted(window.shift_items for window in windows)
    typical = shifts[len(shifts) // 2]
    steady = [
        window
        for window in windows
        if abs(window.shift_items - typical) <= WINDOW_STEADY_SHIFT_ITEMS
    ]
    steady_share = len(steady) / len(windows)
    matching = [window for window in windows if window.bit_error_rate <= MATCH_BIT_ERROR_RATE]
    matching_shifts = sorted(window.shift_items for window in matching)
    jumps = bool(matching_shifts) and (
        matching_shifts[-1] - matching_shifts[0] > 2 * WINDOW_STEADY_SHIFT_ITEMS
    )
    kind: str
    if len(matching) / len(windows) >= WINDOW_MATCH_SHARE and not jumps:
        kind = "same_recording"
    elif len(matching) >= 2 and jumps:
        kind = "edit_or_overlay"
    elif median <= WINDOW_SAME_TAKE_MAXIMUM and steady_share >= WINDOW_MATCH_SHARE:
        kind = "same_take_other_mix"
    else:
        kind = "other_recording"
    return WindowComparison(kind, tuple(windows), median, steady_share)


def _packed(items: Sequence[int]) -> int:
    return int.from_bytes(
        b"".join((item & 0xFFFFFFFF).to_bytes(4, "little") for item in items), "little"
    )


__all__ = [
    "COARSE_CANDIDATES",
    "COARSE_STEP_ITEMS",
    "COARSE_SUBSAMPLE",
    "DEFAULT_ALIGNMENT_SECONDS",
    "FINE_RADIUS_ITEMS",
    "MATCH_BIT_ERROR_RATE",
    "MAX_ALIGNMENT_ITEMS",
    "MIN_OVERLAP_ITEMS",
    "SECONDS_PER_ITEM",
    "SEGMENT_MATCH_BIT_ERROR_RATE",
    "SEGMENT_MAXIMUM_OFFSET_ITEMS",
    "SEGMENT_MINIMUM_WINDOWS",
    "SEGMENT_WINDOW_ITEMS",
    "WINDOW_COMPARE_ITEMS",
    "Fingerprint",
    "FingerprintComparison",
    "PackedFingerprint",
    "WindowComparison",
    "WindowScore",
    "aligned_bit_error_rate",
    "alignment_items",
    "compress_fingerprint",
    "decompress_fingerprint",
    "decompress_packed",
    "fingerprint_bit_error_rate",
    "packed_bit_error_rate",
    "segmented_bit_error_rate",
    "window_compare",
]
