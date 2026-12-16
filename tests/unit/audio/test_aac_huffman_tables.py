"""The generated AAC tables: complete prefix codes, ISO sizes, and the generator reproduces them."""

from __future__ import annotations

import hashlib
import json
import os
from itertools import pairwise
from pathlib import Path

import pytest
from scripts.aac_huffman_tables import NAMES, TARGET, extract, render

from beatneat.audio import aac_huffman_tables as tables

# SHA-256 of the tables' values as compact JSON, in NAMES order: a hand edit of any value fails.
_VALUES_SHA256 = "cc9de80215924d368e8ed5f03c74f9e442e216ddb7d76836a8382a711cfa9921"
# ISO/IEC 14496-3 Table 4.129 onward: scale factor bands by sampling frequency index.
_NUM_SWB_LONG = (41, 41, 47, 49, 49, 51, 47, 47, 43, 43, 43, 40, 40)
_NUM_SWB_SHORT = (12, 12, 12, 14, 14, 14, 15, 15, 15, 15, 15, 15, 15)
_SYMBOLS = (81, 81, 81, 81, 81, 81, 64, 64, 169, 169, 289)


def _values() -> dict[str, object]:
    return {name: getattr(tables, name) for name in NAMES}


def _codebooks() -> list[tuple[str, tuple[int, ...], tuple[int, ...]]]:
    books = [("scale factors", tables.SCALEFACTOR_CODES, tables.SCALEFACTOR_BITS)]
    for book, (codes, bits) in enumerate(
        zip(tables.SPECTRAL_CODES, tables.SPECTRAL_BITS, strict=True), start=1
    ):
        books.append((f"book {book}", codes, bits))
    return books


@pytest.mark.parametrize(("name", "codes", "bits"), _codebooks())
def test_every_codebook_is_a_complete_prefix_code(name: str, codes, bits) -> None:
    longest = max(bits)
    assert all(
        0 < length <= 19 and code < 1 << length for code, length in zip(codes, bits, strict=True)
    )
    # Kraft: the code space is used exactly once.
    assert sum(1 << (longest - length) for length in bits) == 1 << longest, name
    # Left-aligned, no codeword's interval reaches into the next one: no code is a prefix.
    spans = sorted(
        (code << (longest - length), 1 << (longest - length))
        for code, length in zip(codes, bits, strict=True)
    )
    assert all(start + size <= after for (start, size), (after, _) in pairwise(spans)), name


def test_the_codebooks_have_their_iso_symbol_counts() -> None:
    assert len(tables.SCALEFACTOR_CODES) == len(tables.SCALEFACTOR_BITS) == 121
    assert tuple(len(codes) for codes in tables.SPECTRAL_CODES) == _SYMBOLS
    assert tuple(len(bits) for bits in tables.SPECTRAL_BITS) == _SYMBOLS


@pytest.mark.parametrize(
    ("offsets", "counts", "expected", "end"),
    [
        (tables.SWB_OFFSET_LONG, tables.NUM_SWB_LONG, _NUM_SWB_LONG, 1024),
        (tables.SWB_OFFSET_SHORT, tables.NUM_SWB_SHORT, _NUM_SWB_SHORT, 128),
    ],
)
def test_every_band_table_covers_its_window_in_multiples_of_four(
    offsets, counts, expected, end
) -> None:
    assert counts == expected
    assert len(offsets) == 13
    for index, table in enumerate(offsets):
        assert table[0] == 0 and table[counts[index]] == end, index
        bands = table[: counts[index] + 1]
        assert all(low < high for low, high in pairwise(bands)), index
        assert all(offset % 4 == 0 for offset in bands), index


def test_the_values_match_their_recorded_digest() -> None:
    document = json.dumps(_values(), separators=(",", ":")).encode()

    assert hashlib.sha256(document).hexdigest() == _VALUES_SHA256


def test_the_generator_writes_the_module_byte_for_byte() -> None:
    assert Path(tables.__file__).resolve() == TARGET

    assert render(_values()).encode("utf-8") == TARGET.read_bytes()


def test_the_generator_reproduces_the_tables_from_ffmpeg_source() -> None:
    """Runs where a local copy of FFmpeg's ``aactab.c`` is named; nothing is downloaded."""

    source = os.environ.get("MP3_CLEANER_FFMPEG_AACTAB")
    if not source or not Path(source).is_file():
        pytest.skip("Set MP3_CLEANER_FFMPEG_AACTAB to a local copy of FFmpeg's aactab.c")

    assert extract(Path(source).read_text("utf-8")) == _values()
