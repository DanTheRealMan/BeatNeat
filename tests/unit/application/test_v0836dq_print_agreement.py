"""0.8.36 part DQ: whether two fingerprints prove one recording (``print_agreement``).

A duplicate is removed only when its fingerprints agree: a match within the match rate, or the
segmented comparison's median stretch within its rate. The windowed comparison's "same take,
another mix" is another recording unless ``duplicate_copies_other_mix`` says otherwise. The
music-loss audit's 17 removals of another recording had fingerprints 23-47 % apart.
Synthetic prints (random sub-fingerprints, a share of their bits flipped), no files.
"""

from __future__ import annotations

import random

from beatneat.application.duplicate_copies import PrintAgreement, print_agreement

ITEMS = 970  # about 120 s of Chromaprint sub-fingerprints


def _print(seed: int) -> list[int]:
    generator = random.Random(seed)
    return [generator.getrandbits(32) for _ in range(ITEMS)]


def _flipped(items: list[int], share: float, seed: int) -> list[int]:
    generator = random.Random(seed)
    result = []
    for item in items:
        mask = 0
        for bit in range(32):
            if generator.random() < share:
                mask |= 1 << bit
        result.append(item ^ mask)
    return result


def test_identical_prints_agree() -> None:
    first = _print(1)
    found = print_agreement(first, list(first))
    assert found.verdict == "same" and found.agrees and found.bit_error_rate == 0.0


def test_a_few_bits_apart_is_one_recording() -> None:
    first = _print(2)
    found = print_agreement(first, _flipped(first, 0.05, 3))
    assert found.agrees and found.bit_error_rate is not None and found.bit_error_rate < 0.15


def test_unrelated_prints_are_another_recording() -> None:
    found = print_agreement(_print(4), _print(5))
    assert found.verdict == "different" and not found.agrees
    assert found.bit_error_rate is not None and found.bit_error_rate > 0.4


def test_the_same_take_in_another_mix_is_another_recording_by_default() -> None:
    first = _print(6)
    other = _flipped(first, 0.22, 7)
    found = print_agreement(first, other)
    assert found.verdict == "other_mix" and found.window == "same_take_other_mix"
    assert found.bit_error_rate is not None and 0.15 < found.bit_error_rate < 0.30
    # Counted as the same recording, the segmented median (about 0.22) still does not prove it.
    assert print_agreement(first, other, other_mix="same_recording").verdict == "unproven"


def test_the_segmented_comparison_proves_a_close_mix_only_when_the_setting_allows_it() -> None:
    first = _print(8)
    other = _flipped(first, 0.18, 9)
    default = print_agreement(first, other)
    assert default.verdict == "other_mix"
    allowed = print_agreement(first, other, other_mix="same_recording")
    assert allowed.verdict == "same" and allowed.segmented_bit_error_rate is not None
    assert allowed.segmented_bit_error_rate <= 0.20


def test_the_document_names_every_measure() -> None:
    found = PrintAgreement("other_mix", 0.3133, 0.31, "same_take_other_mix")
    assert found.document() == {
        "verdict": "other_mix",
        "bit_error_rate": 0.3133,
        "segmented_bit_error_rate": 0.31,
        "window_comparison": "same_take_other_mix",
    }
