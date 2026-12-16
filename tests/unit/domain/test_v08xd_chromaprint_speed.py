"""0.8.12 (the Duplicates comparison at production size): the linear Chromaprint decompression and
the packed comparison give exactly what the earlier code gave.

One Compare copies decompressed about 14,500 stored fingerprints and compared about 26,000 pairs.
The earlier bit reader shifted the whole body once per value (quadratic) and each comparison packed
both prints again. The earlier implementations are kept here, verbatim, as the reference; random
and malformed fingerprints must decode to the same values (or both to None) and every pair must
compare to the same rate, offset, overlap and raw rate.
"""

from __future__ import annotations

import base64
import random

import pytest

from beatneat.domain.chromaprint import (
    MAX_ALIGNMENT_ITEMS,
    MIN_OVERLAP_ITEMS,
    Fingerprint,
    FingerprintComparison,
    PackedFingerprint,
    _bits,
    _packed,
    compress_fingerprint,
    decompress_fingerprint,
    decompress_packed,
    fingerprint_bit_error_rate,
    packed_bit_error_rate,
)

# -- the 0.7.85 implementations, verbatim (the reference) --------------------------------------


def _reference_bits(data: bytes, width: int, count: int, offset: int = 0) -> list[int]:
    stream = int.from_bytes(data[offset:], "little")
    mask = (1 << width) - 1
    return [(stream >> (index * width)) & mask for index in range(count)]


def _reference_decompress(text: str) -> Fingerprint | None:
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
    normal = _reference_bits(body, 3, available)
    found = exceptional = 0
    end = None
    for index, bit in enumerate(normal):
        if bit == 0:
            found += 1
            if found == expected:
                end = index + 1
                break
        elif bit == 7:
            exceptional += 1
    if end is None:
        return None
    normal = normal[:end]
    offset = (end * 3 + 7) // 8
    if exceptional:
        if len(body) < offset + (exceptional * 5 + 7) // 8:
            return None
        extra = iter(_reference_bits(body, 5, exceptional, offset))
        normal = [bit + next(extra) if bit == 7 else bit for bit in normal]
    items: list[int] = []
    value_bits = last = 0
    for bit in normal:
        if bit == 0:
            items.append(value_bits ^ items[-1] if items else value_bits)
            value_bits = last = 0
            continue
        last += bit
        if last > 32:
            return None
        value_bits |= 1 << (last - 1)
    if len(items) != expected:
        return None
    return Fingerprint(algorithm=algorithm, items=tuple(items))


def _reference_rate(
    first: list[int] | tuple[int, ...],
    second: list[int] | tuple[int, ...],
    *,
    max_offset: int = MAX_ALIGNMENT_ITEMS,
    min_overlap: int = MIN_OVERLAP_ITEMS,
) -> FingerprintComparison | None:
    packed_first = _packed(first)
    packed_second = _packed(second)
    best: FingerprintComparison | None = None
    raw: float | None = None
    for offset in range(-max_offset, max_offset + 1):
        start_first = max(0, -offset)
        start_second = max(0, offset)
        overlap = min(len(first) - start_first, len(second) - start_second)
        if overlap < min_overlap:
            continue
        mask = (1 << (32 * overlap)) - 1
        errors = (
            ((packed_first >> (32 * start_first)) ^ (packed_second >> (32 * start_second))) & mask
        ).bit_count()
        rate = errors / (32 * overlap)
        if offset == 0:
            raw = round(rate, 4)
        if best is None or rate < best.bit_error_rate:
            best = FingerprintComparison(round(rate, 4), offset, overlap)
    if best is not None and raw is not None:
        best = FingerprintComparison(
            best.bit_error_rate, best.offset_items, best.overlap_items, raw_bit_error_rate=raw
        )
    return best


# -- fixtures -----------------------------------------------------------------------------------

_RANDOM = random.Random(808)


def _print(count: int, density: float, random_source: random.Random = _RANDOM) -> list[int]:
    """A fingerprint whose sub-fingerprints change ``density`` of their bits from one to the
    next (real prints change about a third)."""

    items = []
    current = random_source.getrandbits(32)
    for _ in range(count):
        for bit in range(32):
            if random_source.random() < density:
                current ^= 1 << bit
        items.append(current)
    return items


def _rip(items: list[int], flip: float, shift: int, seed: int) -> list[int]:
    noise = random.Random(seed)
    changed = []
    for item in items[max(0, shift) :]:
        mask = 0
        for bit in range(32):
            if noise.random() < flip:
                mask |= 1 << bit
        changed.append(item ^ mask)
    return changed


def _texts() -> list[str]:
    texts = [
        compress_fingerprint(_print(count, density), algorithm=algorithm)
        for count in (1, 2, 3, 7, 8, 9, 64, 300, 970, 1500)
        for density in (0.0, 0.02, 0.3, 0.5, 0.95)
        for algorithm in (1, 2)
    ]
    texts += ["", "   ", "AQ", "AQAA", "AQAAAA", "AQAAAQ", "!!!!", "AQAAAQAA", "AQAABQ" + "_" * 20]
    for _ in range(600):
        raw = bytes(_RANDOM.getrandbits(8) for _ in range(_RANDOM.randint(0, 48)))
        texts.append(base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="))
    for _ in range(300):
        whole = compress_fingerprint(_print(_RANDOM.randint(1, 60), _RANDOM.random()))
        texts.append(whole[: _RANDOM.randint(1, len(whole))])
    return texts


def test_the_bits_are_read_as_before() -> None:
    for _ in range(400):
        data = bytes(_RANDOM.getrandbits(8) for _ in range(_RANDOM.randint(0, 80)))
        for width in (3, 5, 8):
            for offset in (0, 1, 2, 5):
                count = _RANDOM.randint(0, len(data) * 8 // width + 12)
                assert _bits(data, width, count, offset) == _reference_bits(
                    data, width, count, offset
                )


def test_every_fingerprint_decompresses_to_the_earlier_values() -> None:
    texts = _texts()
    decoded = 0
    for text in texts:
        expected = _reference_decompress(text)
        assert decompress_fingerprint(text) == expected, text[:40]
        packed = decompress_packed(text)
        if expected is None:
            assert packed is None
            continue
        decoded += 1
        assert packed == PackedFingerprint.of(expected)
        assert packed.unpacked() == expected
    # The generated prints all decode; the random bytes mostly do not.
    assert decoded >= 100
    assert decompress_packed(123) is None  # type: ignore[arg-type]


def test_the_seven_and_the_long_gaps_decode_as_before() -> None:
    # Changes 7 and more bits apart need the 5-bit section; a change past bit 32 is invalid.
    spread = [1 << 31, (1 << 31) | 1, 1, (1 << 7) | (1 << 30), 0, 0xFFFFFFFF, 0x80000001]
    text = compress_fingerprint(spread)
    assert decompress_fingerprint(text) == _reference_decompress(text)
    assert decompress_fingerprint(text) == Fingerprint(1, tuple(spread))


@pytest.mark.parametrize("min_overlap", [MIN_OVERLAP_ITEMS, 1, 50])
def test_the_packed_comparison_gives_the_earlier_rate_offset_and_overlap(min_overlap: int) -> None:
    base = _print(900, 0.3)
    pairs = [
        (base, _rip(base, 0.03, 4, 1)),
        (base, _rip(base, 0.10, 0, 2)),
        (_rip(base, 0.02, 9, 3), base),
        (base, _print(900, 0.3)),
        (base[:250], _rip(base, 0.05, 2, 4)),
        (base[:200], base),
        (base, base),
        (base[:10], base[:12]),
        (base[100:400], base[95:500]),
    ]
    for first, second in pairs:
        expected = _reference_rate(first, second, min_overlap=min_overlap)
        assert fingerprint_bit_error_rate(first, second, min_overlap=min_overlap) == expected
        packed = packed_bit_error_rate(
            PackedFingerprint(1, len(first), _packed(first)),
            PackedFingerprint(1, len(second), _packed(second)),
            min_overlap=min_overlap,
        )
        assert packed == expected
    for max_offset in (0, 3, 120):
        first, second = base, _rip(base, 0.04, 7, 5)
        assert fingerprint_bit_error_rate(first, second, max_offset=max_offset) == _reference_rate(
            first, second, max_offset=max_offset
        )


def test_ties_keep_the_first_offset_compared_with_the_rounded_best() -> None:
    # A periodic print scores the same at many offsets: the first (most negative) one wins.
    periodic = [0x0F0F0F0F, 0xF0F0F0F0] * 400
    expected = _reference_rate(periodic, periodic)
    assert expected is not None
    assert fingerprint_bit_error_rate(periodic, periodic) == expected
    assert expected.offset_items == -MAX_ALIGNMENT_ITEMS + 1
