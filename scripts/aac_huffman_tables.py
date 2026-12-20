"""Generate ``src/beatneat/audio/aac_huffman_tables.py`` from FFmpeg's ``aactab.c``.

Lossless AAC gain parses each frame down to its Huffman codes, so it needs the MPEG-4 AAC
scale factor codebook, spectral codebooks 1 to 11 and the scale factor band offsets of ISO/IEC
14496-3. This script copies them, unchanged, from FFmpeg's ``libavcodec/aactab.c``
(LGPL-2.1-or-later, Copyright (c) 2005-2006 Oded Shimon and (c) 2006-2007 Maxim Gavrilov, part
of FFmpeg) and writes the module already formatted, so the output is reproducible byte for byte.

It reads a local copy of ``aactab.c`` given on the command line and never downloads anything.
The module was generated from FFmpeg commit ``FFMPEG_COMMIT``.

    uv run python scripts/aac_huffman_tables.py PATH/TO/aactab.c --check
    uv run python scripts/aac_huffman_tables.py PATH/TO/aactab.c --write
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path

FFMPEG_COMMIT = "73de9781b6319e0051249b73e7d9b4c09451edf2"
TARGET = Path(__file__).resolve().parents[1] / "src/beatneat/audio/aac_huffman_tables.py"
NAMES = (
    "SCALEFACTOR_CODES",
    "SCALEFACTOR_BITS",
    "SPECTRAL_CODES",
    "SPECTRAL_BITS",
    "NUM_SWB_LONG",
    "NUM_SWB_SHORT",
    "SWB_OFFSET_LONG",
    "SWB_OFFSET_SHORT",
)
_COMMENTS = {
    "SPECTRAL_CODES": "# Spectral codebooks 1-11 (index 0 is book 1).",
    "NUM_SWB_LONG": "# By sampling frequency index (0 = 96 kHz ... 12 = 7.35 kHz).",
}
_LINE_LENGTH = 100

type Table = tuple[int, ...] | tuple[tuple[int, ...], ...]


def _array(source: str, aliases: dict[str, str], name: str) -> list[int]:
    while name in aliases:
        name = aliases[name]
    match = re.search(
        rf"(?:static\s+)?const\s+\w+\s+(?:\*\s*const\s+)?{re.escape(name)}\s*\[[^\]]*\]\s*=\s*"
        r"\{(.*?)\};",
        source,
        re.S,
    )
    if match is None:
        raise ValueError(f"{name} is not in the source.")
    body = re.sub(r"/\*.*?\*/", "", match.group(1), flags=re.S)
    return [int(token, 0) for token in re.findall(r"0x[0-9A-Fa-f]+|\d+", body)]


def _names(source: str, name: str) -> list[str]:
    match = re.search(rf"{re.escape(name)}\[\]\s*=\s*\{{(.*?)\}};", source, re.S)
    if match is None:
        raise ValueError(f"{name} is not in the source.")
    body = re.sub(r"/\*.*?\*/", "", match.group(1), flags=re.S)
    return re.findall(r"swb_offset_\w+", body)


def extract(source: str) -> dict[str, Table]:
    """The tables of ``aactab.c``, checked for their ISO/IEC 14496-3 sizes."""

    aliases = dict(re.findall(r"#define\s+(swb_offset_\w+)\s+(swb_offset_\w+)", source))
    sf_codes = _array(source, aliases, "ff_aac_scalefactor_code")
    sf_bits = _array(source, aliases, "ff_aac_scalefactor_bits")
    if not len(sf_codes) == len(sf_bits) == 121:
        raise ValueError("The scale factor codebook needs 121 entries.")
    codes, bits = [], []
    for book in range(1, 12):
        book_codes = _array(source, aliases, f"codes{book}")
        book_bits = _array(source, aliases, f"bits{book}")
        if len(book_codes) != len(book_bits):
            raise ValueError(f"Spectral codebook {book} has unmatched codes and lengths.")
        codes.append(tuple(book_codes))
        bits.append(tuple(book_bits))
    num_long = _array(source, aliases, "ff_aac_num_swb_1024")
    num_short = _array(source, aliases, "ff_aac_num_swb_128")
    long_tables = tuple(
        tuple(_array(source, aliases, name)) for name in _names(source, "ff_swb_offset_1024")
    )
    short_tables = tuple(
        tuple(_array(source, aliases, name)) for name in _names(source, "ff_swb_offset_128")
    )
    for tables, counts, end in ((long_tables, num_long, 1024), (short_tables, num_short, 128)):
        if len(tables) != 13 or len(counts) != 13:
            raise ValueError("The band tables need 13 sampling frequencies.")
        for index, table in enumerate(tables):
            if table[counts[index]] != end:
                raise ValueError(f"Band table {index} does not end at {end}.")
    return {
        "SCALEFACTOR_CODES": tuple(sf_codes),
        "SCALEFACTOR_BITS": tuple(sf_bits),
        "SPECTRAL_CODES": tuple(codes),
        "SPECTRAL_BITS": tuple(bits),
        "NUM_SWB_LONG": tuple(num_long),
        "NUM_SWB_SHORT": tuple(num_short),
        "SWB_OFFSET_LONG": long_tables,
        "SWB_OFFSET_SHORT": short_tables,
    }


def _flat(value: object) -> str:
    if isinstance(value, tuple):
        inner = ", ".join(_flat(item) for item in value)
        return f"({inner},)" if len(value) == 1 else f"({inner})"
    return str(value)


def _lines(value: object, indent: int, head: str, tail: str) -> list[str]:
    """``head + value + tail`` on one line when it fits, else one element per line (Ruff's)."""

    line = " " * indent + head + _flat(value) + tail
    if len(line) <= _LINE_LENGTH or not isinstance(value, tuple):
        return [line]
    lines = [" " * indent + head + "("]
    for item in value:
        lines += _lines(item, indent + 4, "", ",")
    return [*lines, " " * indent + ")" + tail]


def render(values: dict[str, Table], commit: str = FFMPEG_COMMIT) -> str:
    """The module's exact text for ``values``."""

    lines = [
        '"""MPEG-4 AAC Huffman codebooks and scale factor band offsets (generated: do not edit).',
        "",
        "Generated by ``scripts/aac_huffman_tables.py`` from FFmpeg's ``libavcodec/aactab.c`` at",
        f"FFmpeg commit {commit}. It copies, unchanged, the scale",
        "factor codebook (``ff_aac_scalefactor_code`` and ``ff_aac_scalefactor_bits``, 121",
        "entries), the spectral codebooks 1 to 11 (``codes1`` to ``codes11`` and ``bits1`` to",
        "``bits11``) and the scale factor band offsets of 1024- and 128-sample windows for the 13",
        "sampling frequency indexes (``ff_swb_offset_1024``, ``ff_swb_offset_128``,",
        "``ff_aac_num_swb_1024`` and ``ff_aac_num_swb_128``), and checks that every band table",
        "ends at 1024 or 128 samples. The values are the tables of ISO/IEC 14496-3; the codes are",
        "MSB-first.",
        "",
        "FFmpeg's file is LGPL-2.1-or-later, which permits its use under this project's",
        "GPL-3.0-or-later (see THIRD_PARTY_NOTICES.md). Regenerate with the script rather than",
        "edit by hand; ``tests/unit/audio/test_aac_huffman_tables.py`` checks the tables.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "from typing import Final",
        "",
    ]
    for name in NAMES:
        if name in _COMMENTS:
            lines.append(_COMMENTS[name])
        lines += _lines(values[name], 0, f"{name}: Final = ", "")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="a local copy of FFmpeg's aactab.c")
    parser.add_argument("--commit", default=FFMPEG_COMMIT, help="the FFmpeg commit it is from")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true", help="write the module")
    action.add_argument("--check", action="store_true", help="fail if the module differs")
    arguments = parser.parse_args(argv)
    text = render(extract(arguments.source.read_text("utf-8")), arguments.commit)
    if arguments.write:
        TARGET.write_bytes(text.encode("utf-8"))
        print(f"Wrote {TARGET.name} ({len(text.encode('utf-8')):,} bytes).")
        return 0
    if TARGET.read_bytes() != text.encode("utf-8"):
        print(f"{TARGET.name} differs from the tables of {arguments.source}.", file=sys.stderr)
        return 1
    print(f"{TARGET.name} matches {arguments.source}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
