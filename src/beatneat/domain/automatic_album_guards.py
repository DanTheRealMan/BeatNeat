"""What an automatic Full Auto write may not take as a track's album (0.7.69, roadmap 8).

An accuracy review found Full Auto writes that kept a chart, promo or DJ compilation as the
track's album (Promo Only, Billboard Top Hits, Jukebox Hits, Now That's What I
Call..., Top of the Pops, Dance Mix USA), and Full Auto wrote Jerry Butler's 1972 single as the
album while the file kept a Billboard 1972 sleeve. A reviewer's approval is the reviewer's
decision; these rules are for automatic writes only (setting full_auto_hold_compilation_albums
and full_auto_single_album_proof).

* ``compilation_album_reasons``: a recognized DJ/promo/compilation series
  (``domain/duplicate_copies.COMPILATION_SERIES``, the 0.7.68 carry guard's list), or a Various
  Artists album whose release type is a compilation unless research proved it the song's
  original release (a soundtrack or compilation original under the VA-originals rule).
* ``generic_sleeve_series``: the series whose generic sleeve a file still carries when its album
  changes away from it without a new cover.
* ``single_release``: the written album is a single (its MusicBrainz release group is a Single,
  or a store titles it "- Single").
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from beatneat.domain.duplicate_copies import (
    COMPILATION_RELEASE_TYPES,
    compilation_series,
    is_various_artists,
)

COMPILATION_HOLD_REASONS: Final = frozenset(
    {"compilation_album_automatic", "compilation_sleeve_kept", "single_as_album_unproven"}
)
_STORE_SINGLE = re.compile(r"\s(?:-|\N{EN DASH})\s+single\s*$|\(\s*single\s*\)\s*$", re.I)


def compilation_album_reasons(
    *,
    album: str | None,
    album_artist: str | None,
    release_types: Iterable[str] = (),
    proven_original: bool = False,
) -> tuple[str, ...]:
    """Why an album may not be an automatic write's album: ``compilation_series`` and/or
    ``various_artists_compilation``; ``()`` when it may."""

    reasons: list[str] = []
    if compilation_series(album) is not None:
        reasons.append("compilation_series")
    kinds = {str(kind).strip().casefold() for kind in release_types}
    if (
        not proven_original
        and is_various_artists(album_artist)
        and kinds & COMPILATION_RELEASE_TYPES
    ):
        reasons.append("various_artists_compilation")
    return tuple(reasons)


def generic_sleeve_series(album: str | None) -> tuple[str, str] | None:
    """The series (code, label) whose generic sleeve an album of it carries, else None."""

    return compilation_series(album)


def single_release(*, album: str | None, release_types: Iterable[str] = ()) -> bool:
    """The album is a single: a MusicBrainz Single release group, or a store's "- Single"."""

    kinds = [str(kind).strip().casefold() for kind in release_types]
    if kinds and kinds[0] == "single":
        return True
    return bool(album and _STORE_SINGLE.search(album))


__all__ = [
    "COMPILATION_HOLD_REASONS",
    "compilation_album_reasons",
    "generic_sleeve_series",
    "single_release",
]
