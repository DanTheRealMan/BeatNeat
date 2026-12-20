"""Bounds and text rules shared by lyrics proposals and tag writers."""

from __future__ import annotations

import re
from typing import Final
from unicodedata import category

MAX_LYRIC_CHARACTERS: Final = 20_000
LYRICS_TAG_SUFFIXES: Final = frozenset({".mp3", ".mp2", ".flac", ".ogg", ".m4a", ".mp4"})
ID3_LYRICS_DESCRIPTION: Final = "LRCLIB"
ID3_LYRICS_LANGUAGE: Final = "und"
ID3_LYRICS_KEY: Final = f"USLT:{ID3_LYRICS_DESCRIPTION}:{ID3_LYRICS_LANGUAGE}"
MP4_LYRICS_KEY: Final = "\N{COPYRIGHT SIGN}lyr"
VORBIS_LYRICS_KEY: Final = "LYRICS"
_TIMESTAMPS = re.compile(r"^(?:\[[0-9]{1,3}:[0-5][0-9](?:\.[0-9]{1,3})?\])+")


def lyric_text(value: object) -> str | None:
    """Normalize line endings without truncating, rewriting or guessing any of the lyrics."""

    if not isinstance(value, str) or not 1 <= len(value) <= MAX_LYRIC_CHARACTERS:
        return None
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip() or any(
        category(character) in {"Cc", "Cs"} and character not in "\n\t" for character in text
    ):
        return None
    return text


def words_after_timestamps(line: str) -> str | None:
    """Keep the exact text following one or more leading LRC time stamps."""
    match = _TIMESTAMPS.match(line)
    return None if match is None else line[match.end() :]


def timed_lyric_text(value: object) -> tuple[str, str] | None:
    """Return line-timed LRC and its plain text when every nonblank line has a timestamp."""

    synced = lyric_text(value)
    if synced is None:
        return None
    lyrics: list[str] = []
    for line in synced.split("\n"):
        if not line.strip():
            lyrics.append("")
            continue
        words = words_after_timestamps(line)
        if words is None:
            return None
        lyrics.append(words)
    plain = lyric_text("\n".join(lyrics).strip("\n"))
    return None if plain is None else (synced, plain)
