"""Genre text helpers shared by the genre policy and vocabulary (0.8.21)."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Final

_WHITESPACE: Final = re.compile(r"\s+")
# Separators between several genres in one stored value: an ID3v2.3 save joins them with "/",
# some taggers with ";" or a NUL.
_SEPARATORS: Final = re.compile(r"\s*(?:/|;|\x00)\s*")


# A decade: 1950s-2020s as four digits or 50s-20s as two, in any case, with an apostrophe
# before the digits or before the "s" ("'50s", "50's", "1950's", "70S", "1970'S").
_DECADE: Final = re.compile(r"^'?(\d{4}|\d{2})'?s$", re.IGNORECASE)
_DECADE_YEARS: Final = frozenset(range(1950, 2030, 10))
_DECADE_SHORT: Final = frozenset({"50", "60", "70", "80", "90", "00", "10", "20"})


def decade_key(value: str) -> str | None:
    """The plain spelling that groups a decade's variants ("1970s" for "1970's" and "1970S",
    "70s" for "'70s", "70's" and "70S"); ``None`` for anything else (never a word that only
    starts with digits, such as "2Pac Mix")."""

    match = _DECADE.match(_WHITESPACE.sub(" ", unicodedata.normalize("NFC", value)).strip())
    if match is None:
        return None
    digits = match.group(1)
    if len(digits) == 4 and int(digits) not in _DECADE_YEARS:
        return None
    if len(digits) == 2 and digits not in _DECADE_SHORT:
        return None
    return f"{digits}s"


def spelling_key(value: str) -> str:
    """The key the spelling rule groups by: a decade's plain spelling, else ``genre_key``."""

    return decade_key(value) or genre_key(value)


def same_characters(before: str, after: str) -> bool:
    """Whether ``after`` keeps exactly the letters and digits of ``before`` (case aside): the
    guard against a rule that would mangle a value."""

    def characters(text: str) -> list[str]:
        return [character for character in text.casefold() if character.isalnum()]

    return characters(before) == characters(after)


@lru_cache(maxsize=65_536)
def genre_key(value: str) -> str:
    """The key that groups spellings of one genre: NFC, trimmed, one space, case-folded.

    0.9.9: remembered. A check asks for the same few hundred names for every track."""

    return _WHITESPACE.sub(" ", unicodedata.normalize("NFC", value)).strip().casefold()


def compact_genre(value: str | None) -> str | None:
    """``value`` trimmed, NFC and with inner whitespace collapsed; ``None`` when empty."""

    if value is None:
        return None
    compact = _WHITESPACE.sub(" ", unicodedata.normalize("NFC", value)).strip()
    return compact or None


BRACKETS: Final = ("<>", "()", "[]", "{}")


def without_brackets(value: str) -> str:
    """``value`` without one pair of brackets around all of it ("<Unknown>" -> "Unknown")."""

    if len(value) > 2 and value[0] + value[-1] in BRACKETS:
        return value[1:-1].strip()
    return value


def genre_components(value: str) -> tuple[str, ...]:
    """The genres one stored value names ("Alternative Rock/BadMusic" -> two)."""

    return tuple(
        part for part in (compact_genre(item) for item in _SEPARATORS.split(value)) if part
    )


__all__ = [
    "BRACKETS",
    "compact_genre",
    "decade_key",
    "genre_components",
    "genre_key",
    "same_characters",
    "spelling_key",
    "without_brackets",
]
