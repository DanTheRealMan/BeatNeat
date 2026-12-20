"""The Missing albums report's rules (0.8.61): release types and title keys.

``application/missing_albums.py`` reads the discography and the Library; these are the pure
rules it applies, shared with the desktop's tool (``ui/missing_albums_tool.py``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from beatneat.domain.album_title import album_title_key, base_album_title

# The release types, in the report's order, and their plain names.
RELEASE_TYPES: Final[tuple[str, ...]] = ("album", "ep", "single", "live", "compilation", "other")
TYPE_LABELS: Final[Mapping[str, str]] = {
    "album": "Albums",
    "ep": "EPs",
    "single": "Singles",
    "live": "Live",
    "compilation": "Compilations",
    "other": "Other releases",
}
# ``missing_albums_types``: the types a run lists when it names none.
TYPE_PRESETS: Final[Mapping[str, tuple[str, ...]]] = {
    "albums_and_eps": ("album", "ep"),
    "albums": ("album",),
    "albums_eps_live_compilations": ("album", "ep", "live", "compilation"),
    "all": RELEASE_TYPES,
}


# MusicBrainz's secondary types that make a release group something other than a music release
# of its primary type (an interview, an audiobook, a DJ-mix): the report lists it as Other.
# Soundtrack is not among them: a soundtrack album is an album.
OTHER_SECONDARY_TYPES: Final = frozenset(
    {
        "interview",
        "spokenword",
        "audiobook",
        "audio drama",
        "demo",
        "dj-mix",
        "mixtape/street",
        "remix",
        "field recording",
    }
)


def primary_kind(primary: str | None) -> str:
    """``album``, ``ep`` or ``single`` by a release group's primary type (``other`` else)."""

    return {"album": "album", "ep": "ep", "single": "single"}.get(
        (primary or "").casefold(), "other"
    )


def release_type(primary: str | None, secondary: Iterable[str]) -> str:
    """A release group's type in the report.

    An interview, spoken word, audiobook, audio drama, demo, DJ-mix, mixtape, remix or field
    recording is Other. Live and Compilation (secondary types) decide only for an Album or a
    release group without a primary type; a live EP is an EP and a live single a single. Else
    the primary type: Album, EP or Single, and Other for anything else (a broadcast)."""

    kinds = {value.casefold() for value in secondary}
    if kinds & OTHER_SECONDARY_TYPES:
        return "other"
    kind = primary_kind(primary)
    if kind == "album" or not primary:
        if "live" in kinds:
            return "live"
        if "compilation" in kinds:
            return "compilation"
    return kind


def title_keys(title: str | None) -> frozenset[str]:
    """The normalized keys a title matches by: itself and without a trailing qualifier (case,
    accents, spacing, punctuation, "&" for "and" and a leading "The" ignored)."""

    if not title:
        return frozenset()
    keys = {album_title_key(title), album_title_key(base_album_title(title))}
    keys.discard("")
    return frozenset(keys)


def kind_for_tracks(tracks: int) -> str:
    """The kind of release an album of ``tracks`` tracks most likely is: 1-3 a single, 4-6 an
    EP, else an album."""

    return "single" if tracks <= 3 else "ep" if tracks <= 6 else "album"


def best_title_match(
    candidates: Sequence[tuple[str, str | None, int | None]],
    *,
    tracks: int,
    year: int | None,
) -> str | None:
    """The one release group an unmatched Library album of the same title counts as.

    ``candidates`` are (release group id, primary type, first release year), in the
    discography's order. The release group of the kind the album's track count suggests
    (``kind_for_tracks``) comes first, then the one whose first release year is nearest the
    album's year, then the earlier one. A single "Thriller" of 2 tracks is the single, not the
    album; of two compilations "Greatest Hits", an album of 2004 is the one of 2004."""

    if not candidates:
        return None
    wanted = kind_for_tracks(tracks)

    def order(item: tuple[int, tuple[str, str | None, int | None]]) -> tuple[int, int, int]:
        position, (_identifier, primary, first) = item
        distance = abs(first - year) if first is not None and year is not None else 10_000
        return (0 if primary_kind(primary) == wanted else 1, distance, position)

    return min(enumerate(candidates), key=order)[1][0]


__all__ = [
    "OTHER_SECONDARY_TYPES",
    "RELEASE_TYPES",
    "TYPE_LABELS",
    "TYPE_PRESETS",
    "best_title_match",
    "kind_for_tracks",
    "primary_kind",
    "release_type",
    "title_keys",
]
