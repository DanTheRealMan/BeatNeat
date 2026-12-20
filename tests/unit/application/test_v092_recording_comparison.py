"""Review accepts a strong global match with bounded time differences."""

import math
from random import Random

import pytest

from beatneat.application.review_recording import same_recording
from beatneat.audio.fingerprint import FingerprintResult
from beatneat.domain.chromaprint import compress_fingerprint

_rng = Random(1133)
_ITEMS = [_rng.getrandbits(32) for _ in range(400)]
_STORED = compress_fingerprint(_ITEMS)


@pytest.mark.parametrize("offset", [-9, -8, 0, 8, 9])
@pytest.mark.parametrize("delta", [-2.001, -2, 0, 2, 2.001])
def test_reencoded_song_must_meet_both_time_limits(offset: int, delta: float) -> None:
    # Each item lasts 0.1238 seconds. Eight fit the allowed offset, nine do not.
    shifted = _ITEMS[offset:] if offset >= 0 else [0] * -offset + _ITEMS
    fresh = FingerprintResult(compress_fingerprint([x ^ 3 for x in shifted]), 52 + delta)
    assert same_recording(_STORED, 52, fresh) == (abs(offset) <= 8 and abs(delta) <= 2)


@pytest.mark.parametrize("bits, matches", [(4, True), (5, False)])
def test_only_the_strict_copy_threshold_counts(bits: int, matches: bool) -> None:
    changed = compress_fingerprint([item ^ ((1 << bits) - 1) for item in _ITEMS])
    assert same_recording(_STORED, 52, FingerprintResult(changed, 52)) is matches


def test_short_exact_song_needs_a_real_payload_but_not_the_old_length_estimate() -> None:
    short = compress_fingerprint(_ITEMS[:15])
    assert same_recording(short, 5, FingerprintResult(short, 5))
    assert same_recording(short, 5, FingerprintResult(short, 5.1))
    assert same_recording(short, 125, FingerprintResult(short, 5))
    for payload in ("", "unknown", compress_fingerprint([])):
        assert not same_recording(payload, 5, FingerprintResult(payload, 5))


def test_missing_or_impossible_lengths_cannot_prove_a_match() -> None:
    for bad in (0, -1, math.nan, math.inf):
        assert not same_recording(_STORED, bad, FingerprintResult(_STORED, 52))
        assert not same_recording(_STORED, 52, FingerprintResult(_STORED, bad))
    assert not same_recording(_STORED, None, FingerprintResult(_STORED, 52))
    assert not same_recording(_STORED, 142, FingerprintResult(_STORED, 145))
    assert not same_recording(_STORED, 125, FingerprintResult(_STORED, 120))
    assert same_recording(_STORED, 122, FingerprintResult(_STORED, 120))


def test_complete_prefix_still_needs_a_length_match_just_below_the_limit() -> None:
    prefix = compress_fingerprint((_ITEMS * 3)[:948])
    assert not same_recording(prefix, 150, FingerprintResult(prefix, 119.99))
    assert same_recording(prefix, 121, FingerprintResult(prefix, 119.99))
    shorter = compress_fingerprint((_ITEMS * 3)[:947])
    assert same_recording(shorter, 150, FingerprintResult(shorter, 119.8))
