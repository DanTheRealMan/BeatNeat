"""Prove the whole recorded credit without deriving identities from punctuation."""

from __future__ import annotations

from typing import Any, NamedTuple

from beatneat.domain.song_artists import MAX_ARTISTS, valid_artist_text, valid_ids
from beatneat.domain.various_artists import is_various_artists_name

# Used only between names already bound to IDs in older research. Never split a name.
_JOINS = {
    "and",
    "with",
    "feat.",
    "feat",
    "featuring",
    "ft.",
    "ft",
    "x",
    "vs.",
    "vs",
    "meets",
    "und",
    "et",
    "y",
}


class RecordingCredit(NamedTuple):
    display: str
    names: tuple[str, ...]
    ids: tuple[str, ...]
    main_names: tuple[str, ...]


def _matches_legacy(display: str, names: tuple[str, ...]) -> bool:
    if not display.startswith(names[0]):
        return False
    offset = len(names[0])
    for name in names[1:]:
        matches = []
        for start in range(offset + 1, min(len(display), offset + 101)):
            if not display.startswith(name, start):
                continue
            join = display[offset:start]
            if not any(c.isalnum() for c in join) or (
                join[0].isspace() and join[-1].isspace() and join.strip().casefold() in _JOINS
            ):
                matches.append(start)
        if len(matches) != 1:
            return False
        offset = matches[0] + len(name)
    return offset == len(display)


def recording_credit(payload: dict[str, Any]) -> RecordingCredit | None:
    display = payload.get("artist_credit")
    people = payload.get("artist_identities")
    if (
        not isinstance(display, str)
        or not valid_artist_text(display, limit=4096)
        or not isinstance(people, list)
        or not 1 <= len(people) <= MAX_ARTISTS
        or not all(isinstance(person, dict) for person in people)
    ):
        return None
    ids = tuple(p.get("artist_id") for p in people)
    names = tuple(p.get("credited_name") for p in people)
    main = tuple(p.get("canonical_name") for p in people)
    if not valid_ids(ids) or not all(
        valid_artist_text(n) and not is_various_artists_name(n) for n in names + main
    ):
        return None
    if any("join_phrase" in p for p in people):
        joins = tuple(p.get("join_phrase") for p in people)
        if not all(isinstance(j, str) and len(j) <= 100 and j.isprintable() for j in joins):
            return None
        if "".join(n + j for n, j in zip(names, joins, strict=True)) != display:
            return None
    elif not _matches_legacy(display, names):
        return None
    return RecordingCredit(display, names, ids, main)
