"""The Library's albums, grouped from its tracks (``library.albums.list``; read-only).

An album is the Library's tracks that share an album title and an owner: the album artist, or
the track artist when the file has no album-artist tag (compared without case, as the library
statistics count albums). Each album reports its track count, how many tracks carry an embedded
cover, its years, its most common genre and its formats, and, as the desktop's Albums view shows
it, its cover state (one badge by precedence, and every state), why it is flagged in one plain
sentence, whether it is a live show and its tracks waiting in Review.

The read is ``application/album_index`` (one read of the tracks, grouped in memory), shared with
the Albums view, so the operation and the view list exactly the same albums. 0.8.15: the
read, its facts and each selection are remembered for the process while nothing they read changed
(``album_index.AlbumReadCache``, keyed by the database's change generations), so a filter, sort,
page or one-track change answers from memory:

* ``filter``: ``all`` (default), ``needs_attention``, ``no_cover``, ``some_missing``,
  ``check_cover``, ``small_cover``, ``mixed_covers`` (these two once the cover facts exist) or
  ``not_identified``; ``covers`` (``any``, ``missing``, ``partial``) is kept as it was;
* ``sort`` (``album_artist`` default, ``album``, ``year``, ``tracks``, ``genre``,
  ``cover_state``, ``missing_covers``, ``recently_added``, ``in_review``) and ``descending``;
* ``one_track``: ``show`` (default), ``hide`` (no one-track albums) or ``singles`` (only them);
* ``text`` keeps the albums with a track whose title, artist, album or file name contains it
  (the Library's own search).

The Library is the desktop's: the rows under the saved roots, not unavailable, not hidden.
Nothing here writes; the Assistant reads albums through this operation.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from beatneat.application.album_index import (
    ALBUM_CACHE,
    FILTERS,
    ONE_TRACK_CHOICES,
    SORTS,
    AlbumRules,
    album_document,
    album_tracks,
    read_album_facts,
    read_album_index,
)
from beatneat.db.engine import SessionFactory

type CoverFilter = Literal["any", "missing", "partial"]
COVER_FILTERS: Final = ("any", "missing", "partial")
MAXIMUM_ALBUM_LIMIT: Final = 500
# Paths returned per album with include_paths (a box set's tracks fit).
MAXIMUM_PATHS_PER_ALBUM: Final = 500


def list_albums(
    session_factory: SessionFactory,
    *,
    text: str = "",
    covers: str = "any",
    limit: int = 50,
    offset: int = 0,
    include_paths: bool = False,
    album_filter: str = "all",
    sort: str = "album_artist",
    descending: bool = False,
    one_track: str = "show",
    rules: AlbumRules | None = None,
) -> dict[str, Any]:
    """One page of the Library's albums, in the chosen order (album artist, then title)."""

    if isinstance(limit, bool) or not 1 <= limit <= MAXIMUM_ALBUM_LIMIT:
        raise ValueError(f"limit must be from 1 to {MAXIMUM_ALBUM_LIMIT}.")
    if isinstance(offset, bool) or offset < 0:
        raise ValueError("offset must not be negative.")
    if covers not in COVER_FILTERS:
        raise ValueError("covers must be any, missing or partial.")
    if not isinstance(text, str):
        raise ValueError("text must be text.")
    if album_filter not in FILTERS:
        raise ValueError(f"filter must be one of {', '.join(FILTERS)}.")
    if sort not in SORTS:
        raise ValueError(f"sort must be one of {', '.join(SORTS)}.")
    if not isinstance(descending, bool):
        raise ValueError("descending must be true or false.")
    if one_track not in ONE_TRACK_CHOICES:
        raise ValueError("one_track must be show, hide or singles.")
    chosen_rules = rules or AlbumRules()
    index = read_album_index(session_factory, text_filter=text)
    facts = read_album_facts(session_factory, index)
    # 0.8.15: the index, its facts and this selection (the classified albums and their
    # sort orders) are remembered while nothing they read changed, so a filter, sort or page
    # change reads nothing again.
    selection = ALBUM_CACHE.selection(index, facts, chosen_rules)
    albums = selection.select_rows(
        album_filter=album_filter, sort=sort, descending=descending, one_track=one_track
    )
    if covers == "missing":
        albums = albums.filter_covers(partial=False)
    elif covers == "partial":
        albums = albums.filter_covers(partial=True)
    page = albums[offset : offset + limit]
    documents = []
    for entry in page:
        document = album_document(entry, selection.states[entry.key], chosen_rules, facts)
        if include_paths:
            document["paths"] = [
                track.path
                for track in album_tracks(
                    session_factory, entry.record_ids[:MAXIMUM_PATHS_PER_ALBUM]
                )
            ]
        documents.append(document)
    coverage = facts.coverage
    return {
        "albums": documents,
        "count": len(page),
        "total": len(albums),
        "limit": limit,
        "offset": offset,
        "covers": covers,
        "filter": album_filter,
        "sort": sort,
        "descending": descending,
        "one_track": one_track,
        "text": " ".join(text.split()),
        "counts": selection.counts(one_track=one_track),
        "tracks_without_album": index.tracks_without_album,
        "cover_facts": {
            "available": facts.facts_available,
            "tracks_with_facts": coverage.tracks_with_facts,
            "tracks_in_scope": coverage.tracks_in_scope,
            "last_read_at": None
            if coverage.last_read_at is None
            else coverage.last_read_at.isoformat(),
        },
        "small_cover_min_pixels": chosen_rules.small_cover_min_pixels,
        "live_show_detection": chosen_rules.live_show_detection,
    }


__all__ = ["COVER_FILTERS", "MAXIMUM_ALBUM_LIMIT", "list_albums"]
