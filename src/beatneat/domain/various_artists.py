"""Plex's Various Artists items consolidated into one (0.7.85).

Searching Plex for "Various Artists" can return several separate artist items that belong under
one "Various Artists" item. Example: a Plex library held seven artist items for Various Artists:
the agent-matched "Various Artists" (a ``plex://artist/...`` guid) that holds the compilations,
"Vários artistas" (``mbid://89ad4ac3-...``: MusicBrainz's special-purpose Various Artists
artist, which Plex's agent named in Portuguese) and five unmatched "Various Artists" items
(``tv.plex.agents.none://``) that Plex created when a sync set the album artist "Various
Artists" on new album containers. The artist merge (``plex.artists.merge``) refuses them: it is
built for real artists with a canonical spelling.

An item is a Various Artists item when its title is a Various Artists name in English or another
language (:data:`VARIOUS_ARTISTS_NAMES`, compared folded: case, accents, punctuation and spacing
aside), or its guid names MusicBrainz's Various Artists id. :func:`plan_consolidation` keeps one
primary, titled "Various Artists": an agent-matched item titled exactly "Various Artists" first,
then any agent match, then the most albums; the others merge into it. An item titled with a
Various Artists name but matched by Plex's agent to another online artist (not the primary's
match, not MusicBrainz's Various Artists) is a real act's item and is never merged. Pure
functions, no I/O.

0.7.89 (tracks of one compilation, such as "The Best Of Jukebox Rock", showed as separate albums
with the same name and cover): :func:`various_artists_tagged` says whether
a file's tags make it a Various Artists album's track, and :data:`VA_TAG_AUTHORITIES` names the
two values of ``plex_various_artists_tag_authority`` (``enforce``: such an album stays together
under Various Artists in Plex; ``allow_track_artist``: the track artist owns it, as plex.sync did
from 0.6.24 to 0.7.88).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Final, Literal

VARIOUS_ARTISTS_TITLE: Final = "Various Artists"
# MusicBrainz's special-purpose artist for compilations of several artists.
MUSICBRAINZ_VARIOUS_ARTISTS_ID: Final = "89ad4ac3-39f7-470e-963a-56509c546377"
# Various Artists in English and the languages Plex's agent and taggers use. Ambiguous single
# words that name real acts ("Diverse", "Varios") are left out; "Various" and "VA" are the
# library's own album-artist spellings (plex_check.is_various).
VARIOUS_ARTISTS_NAMES: Final[tuple[str, ...]] = (
    "Various Artists",
    "Various Artist",
    "Various",
    "VA",
    "V.A.",
    "V/A",
    "Various Interprets",
    "Various Performers",
    "Vários artistas",
    "Vários intérpretes",
    "Varios artistas",
    "Varios intérpretes",
    "Verschiedene Interpreten",
    "Verschiedene Künstler",
    "Diverse Interpreten",
    "Artistes divers",
    "Artistes variés",
    "Divers artistes",
    "Interprètes divers",
    "Artisti vari",
    "Artisti diversi",
    "AA.VV.",
    "Diverse artiesten",
    "Verschillende artiesten",
    "Olika artister",
    "Blandade artister",
    "Diverse artister",
    "Forskellige kunstnere",
    "Różni wykonawcy",
    "Různí interpreti",
    "Eri esittäjiä",
    "Разные исполнители",
    "Различные исполнители",
    "ヴァリアス・アーティスト",
)
_NON_WORD: Final = re.compile(r"[\W_]+", re.UNICODE)

ItemReason = Literal["various_artists_name", "musicbrainz_various_artists"]
PrimaryReason = Literal[
    "agent_matched_various_artists",
    "agent_matched_item",
    "titled_various_artists",
    "most_albums",
]
PRIMARY_REASONS: Final[dict[str, str]] = {
    "agent_matched_various_artists": (
        "the item Plex's online agent matched, titled exactly Various Artists"
    ),
    "agent_matched_item": (
        "the item Plex's online agent matched (its title is set to Various Artists)"
    ),
    "titled_various_artists": "no item is agent-matched; the item titled exactly Various Artists",
    "most_albums": "no item is agent-matched or titled exactly Various Artists; the most albums",
}
REFUSAL_MESSAGES: Final[dict[str, str]] = {
    "matched_to_another_artist": (
        "Titled with a Various Artists name, but Plex's online agent matched it to another "
        "artist (not the primary's match, not MusicBrainz's Various Artists): a real act's "
        "item, never merged."
    ),
}


# 0.8.65: remembered by value (the Review queue asks for the same credits on every row).
@lru_cache(maxsize=32_768)
def _folded(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _NON_WORD.sub("", stripped.casefold())


_FOLDED_NAMES: Final = frozenset(_folded(name) for name in VARIOUS_ARTISTS_NAMES)


def is_various_artists_name(title: str | None) -> bool:
    """The title is a Various Artists name (case, accents, punctuation and spacing aside)."""

    return bool(title) and _folded(str(title)) in _FOLDED_NAMES


def names_musicbrainz_various_artists(guid: str | None) -> bool:
    """The guid names MusicBrainz's Various Artists artist (``mbid://89ad4ac3-...``)."""

    return bool(guid) and MUSICBRAINZ_VARIOUS_ARTISTS_ID in str(guid).casefold()


# 0.7.89: who owns a Various Artists album in Plex (``plex_various_artists_tag_authority``).
# ``enforce`` (default): a file whose tags say Various Artists is filed under Various Artists;
# ``allow_track_artist``: the 0.6.24-0.7.88 behaviour (the track artist owns it in Plex).
VA_TAG_AUTHORITIES: Final[tuple[str, ...]] = ("enforce", "allow_track_artist")
VA_TAG_AUTHORITY_DEFAULT: Final = "enforce"


def various_artists_tagged(album_artist: str | None, compilation: bool | None = False) -> bool:
    """The file's tags make it a Various Artists album's track (0.7.89).

    The album-artist tag is a Various Artists name in any language (:func:`is_various_artists_name`:
    "Various Artists", "VA", "Vários artistas" ...), or the album-artist tag is empty and the
    compilation flag (ID3 TCMP, MP4 cpil, Vorbis COMPILATION, WMA IsCompilation) is set. An
    album-artist tag that names an act is that act's album whatever the flag says (ruling l: a
    soundtrack credited to its composer is the composer's album).
    """

    cleaned = " ".join(str(album_artist or "").split())
    if cleaned:
        return is_various_artists_name(cleaned)
    return bool(compilation)


def plex_artist_is_various(title: str | None, guid: str | None = None) -> bool:
    """A Plex artist item that is a Various Artists item (title in any language, or matched to
    MusicBrainz's Various Artists)."""

    return is_various_artists_name(title) or names_musicbrainz_various_artists(guid)


@dataclass(frozen=True, slots=True)
class VariousArtistsItem:
    """One Plex artist item as the consolidation sees it."""

    rating_key: str
    title: str | None
    guid: str | None
    agent_matched: bool
    album_count: int = 0

    @property
    def reason(self) -> ItemReason | None:
        if names_musicbrainz_various_artists(self.guid):
            return "musicbrainz_various_artists"
        if is_various_artists_name(self.title):
            return "various_artists_name"
        return None

    def document(self) -> dict[str, Any]:
        return {
            "rating_key": self.rating_key,
            "title": self.title,
            "guid": self.guid,
            "agent_matched": self.agent_matched,
            "album_count": self.album_count,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class ConsolidationPlan:
    """The primary, the items that merge into it and the items left alone."""

    primary: VariousArtistsItem | None
    primary_reason: PrimaryReason | None
    duplicates: tuple[VariousArtistsItem, ...] = ()
    refused: tuple[dict[str, Any], ...] = ()
    retitle: bool = False
    candidates: tuple[VariousArtistsItem, ...] = field(default_factory=tuple)

    @property
    def mergeable(self) -> bool:
        return self.primary is not None and bool(self.duplicates)

    def document(self) -> dict[str, Any]:
        return {
            "primary": None if self.primary is None else self.primary.document(),
            "primary_reason": self.primary_reason,
            "primary_reason_text": (
                None if self.primary_reason is None else PRIMARY_REASONS[self.primary_reason]
            ),
            "duplicates": [item.document() for item in self.duplicates],
            "refused": list(self.refused),
            "retitle": (
                {"title": VARIOUS_ARTISTS_TITLE, "from": self.primary.title}
                if self.retitle and self.primary is not None
                else None
            ),
            "candidate_count": len(self.candidates),
        }


def _key(value: str) -> tuple[int, str]:
    return (0, f"{int(value):020d}") if value.isdigit() else (1, value)


def choose_primary(
    items: Sequence[VariousArtistsItem],
) -> tuple[VariousArtistsItem | None, PrimaryReason | None]:
    """The item every other Various Artists item merges into."""

    if not items:
        return None, None

    def rank(item: VariousArtistsItem) -> tuple[int, int, int, tuple[int, str]]:
        exact = item.title == VARIOUS_ARTISTS_TITLE
        return (
            0 if item.agent_matched else 1,
            0 if exact else 1,
            -item.album_count,
            _key(item.rating_key),
        )

    primary = sorted(items, key=rank)[0]
    exact = primary.title == VARIOUS_ARTISTS_TITLE
    if primary.agent_matched:
        return primary, "agent_matched_various_artists" if exact else "agent_matched_item"
    return primary, "titled_various_artists" if exact else "most_albums"


def plan_consolidation(
    items: Sequence[VariousArtistsItem],
    *,
    primary: VariousArtistsItem | None = None,
    only: Sequence[str] | None = None,
) -> ConsolidationPlan:
    """Plan merging every Various Artists item of ``items`` into one primary.

    ``primary`` fixes the primary (the after-sync step keeps the library's); ``only`` limits the
    duplicates to those rating keys (the items a sync just created).
    """

    candidates = tuple(item for item in items if item.reason is not None)
    if primary is None:
        # An agent match to another online artist is a real act's item: never the primary.
        eligible = [
            item
            for item in candidates
            if not item.agent_matched
            or item.reason == "musicbrainz_various_artists"
            or item.title == VARIOUS_ARTISTS_TITLE
        ]
        primary, reason = choose_primary(eligible or candidates)
    else:
        reason = choose_primary([primary])[1]
    if primary is None:
        return ConsolidationPlan(primary=None, primary_reason=None, candidates=candidates)
    duplicates: list[VariousArtistsItem] = []
    refused: list[dict[str, Any]] = []
    wanted = None if only is None else set(only)
    for item in sorted(candidates, key=lambda entry: _key(entry.rating_key)):
        if item.rating_key == primary.rating_key:
            continue
        if wanted is not None and item.rating_key not in wanted:
            continue
        if (
            item.agent_matched
            and item.reason != "musicbrainz_various_artists"
            and (item.guid or "").casefold() != (primary.guid or "").casefold()
        ):
            refused.append(
                {
                    **item.document(),
                    "code": "matched_to_another_artist",
                    "message": REFUSAL_MESSAGES["matched_to_another_artist"],
                }
            )
            continue
        duplicates.append(item)
    return ConsolidationPlan(
        primary=primary,
        primary_reason=reason,
        duplicates=tuple(duplicates),
        refused=tuple(refused),
        retitle=primary.title != VARIOUS_ARTISTS_TITLE,
        candidates=candidates,
    )


__all__ = [
    "MUSICBRAINZ_VARIOUS_ARTISTS_ID",
    "PRIMARY_REASONS",
    "REFUSAL_MESSAGES",
    "VARIOUS_ARTISTS_NAMES",
    "VARIOUS_ARTISTS_TITLE",
    "VA_TAG_AUTHORITIES",
    "VA_TAG_AUTHORITY_DEFAULT",
    "ConsolidationPlan",
    "VariousArtistsItem",
    "choose_primary",
    "is_various_artists_name",
    "names_musicbrainz_various_artists",
    "plan_consolidation",
    "plex_artist_is_various",
    "various_artists_tagged",
]
