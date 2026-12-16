"""A song title repeated inside one album or show (rule (dh)).

A song title repeated inside one show or album gets a numeric suffix on its later copies, "Title
(2)", "Title (3)", so every file gets the standard "{artist} - {title}" name (bootlegs: Saint
Stephen twice at Cornell 1977, "Jam" five times on one show). The first copy in album order (disc,
track, then path) keeps the plain title; each later copy takes the smallest free number from 2 on.
A title already numbered keeps its number when nothing else holds it.

Pure functions (``title_repeat_suffix``: ``numbered`` applies them, ``off`` does not).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import Final

RULING: Final = "(dh)"
MAX_NUMBER: Final = 99
_SUFFIX: Final = re.compile(r"\s*\((\d{1,2})\)\s*$")


def split_number(title: str | None) -> tuple[str, int | None]:
    """``("Saint Stephen", 2)`` for "Saint Stephen (2)"; a title without a suffix has None.
    A bare "(2)" (nothing before it) is no suffix."""

    text = " ".join(str(title or "").split())
    found = _SUFFIX.search(text)
    if found is None or found.start() == 0:
        return text, None
    number = int(found.group(1))
    if not 2 <= number <= MAX_NUMBER:
        return text, None
    return text[: found.start()].rstrip(), number


def repeat_key(title: str | None) -> str:
    """The title a repeat is recognised by: the plain title (any suffix removed), case, accents
    and punctuation folded ("Jam" = "jam" = "Jam (3)")."""

    base, _number = split_number(title)
    folded = unicodedata.normalize("NFKD", base.casefold())
    return "".join(
        character
        for character in folded
        if character.isalnum() and not unicodedata.combining(character)
    )


def numbered(base: str, number: int) -> str:
    """The title of copy ``number`` (1: the plain title)."""

    return base if number <= 1 else f"{base} ({number})"


@dataclass(frozen=True, slots=True)
class TitledTrack:
    """One track of an album or show. ``fixed``: its title cannot change here (a track outside
    the decisions being planned); it still holds its number."""

    key: Hashable
    title: str
    disc: int | None = None
    track: int | None = None
    path: str = ""
    fixed: bool = False


def _order(track: TitledTrack) -> tuple[int, int, str]:
    return (track.disc or 0, track.track if track.track is not None else 10_000, track.path)


def number_repeats(tracks: Sequence[TitledTrack]) -> dict[Hashable, str]:
    """The new title of each changeable track whose title repeats inside ``tracks`` (one album
    or show), by key; tracks whose title stays are left out.

    Within a repeated title, fixed tracks keep theirs (and hold their numbers); the changeable
    copies, in album order, take the smallest numbers still free: the first copy of all keeps
    the plain title when nothing fixed holds it ("Saint Stephen", then "Saint Stephen (2)")."""

    groups: dict[str, list[TitledTrack]] = {}
    for track in tracks:
        key = repeat_key(track.title)
        if key:
            groups.setdefault(key, []).append(track)
    changes: dict[Hashable, str] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        ordered = sorted(members, key=_order)
        base = split_number(ordered[0].title)[0]
        used: set[int] = set()
        for track in ordered:
            if track.fixed:
                used.add(split_number(track.title)[1] or 1)
        for track in ordered:
            if track.fixed:
                continue
            number = 1
            while number in used and number < MAX_NUMBER:
                number += 1
            used.add(number)
            own_base, _own = split_number(track.title)
            wanted = numbered(own_base or base, number)
            if wanted != " ".join(track.title.split()):
                changes[track.key] = wanted
    return changes


__all__ = [
    "MAX_NUMBER",
    "RULING",
    "TitledTrack",
    "number_repeats",
    "numbered",
    "repeat_key",
    "split_number",
]
