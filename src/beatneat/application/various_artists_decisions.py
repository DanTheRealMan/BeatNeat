"""Which Various Artists tags were decided, and which are raw (0.7.90 part A).

0.7.89's ``plex.various_artists_splits.repair`` filed every track tagged album artist Various
Artists under Various Artists in Plex, also tracks of hits collections whose compilation tags
nobody had decided (identification not started or unresolved). Such tracks often belong to
artists and original albums that should not fall under the Various Artists grouping; they need
research, not regrouping.

``plex_various_artists_split_repair_scope`` ``decided_only`` (default) files a Various
Artists-tagged track under Various Artists only when its Various Artists album artist was
*decided*:

* BeatNeat wrote it: the file's applied candidate (research's proposal, a written twin's
  values or a reviewer's own values, ``review.approve_values``) names a Various Artists album
  artist in any language;
* research decided the song's original is a soundtrack or compilation (the applied candidate
  carries ``VA_ORIGINAL_MARKER``);
* a reviewer verified the file's tags as they are (a Review decision kept with the reason
  "Verified correct as is");
* or its album is one of the convention albums (``plex_various_artists_convention_albums``:
  "Comedy", "Test Tones"), filed under Various Artists by design.

Every other Various Artists-tagged track is *undecided*: the split audit reports it as "needs
research", the repair leaves it, the Plex check calls it ``va_needs_research`` and the post-write
syncs leave it where Plex has it. ``all`` is 0.7.89's behaviour (every Various Artists-tagged
track is decided).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.release_policy import VA_ORIGINAL_MARKER, VERIFIED_AS_IS_REASON
from beatneat.domain.curation_rules import convention_album_key, name_list
from beatneat.domain.various_artists import is_various_artists_name

SCOPES: Final = ("decided_only", "all")
DEFAULT_SCOPE: Final = "decided_only"
NEEDS_RESEARCH_NOTE: Final = (
    "Tracks tagged album artist Various Artists whose Various Artists album artist neither "
    "BeatNeat wrote, nor research decided (a soundtrack or compilation original), nor a reviewer "
    "verified, and whose album is no convention album: raw compilation tags, often of a hits "
    "collection. They are left where Plex has them. Run Deep Research or Library processing on "
    "them to find the artist's original album or a Various Artists album supported by research."
)
_CHUNK: Final = 500


def convention_albums(value: str | Iterable[str]) -> frozenset[str]:
    """The folded titles of ``plex_various_artists_convention_albums``."""

    names = name_list(value, label="convention album") if isinstance(value, str) else value
    return frozenset(convention_album_key(name) for name in names if convention_album_key(name))


def is_convention_album(album: str | None, albums: frozenset[str]) -> bool:
    return bool(album) and convention_album_key(album) in albums


def decided_paths(
    session_factory: sessionmaker[Session],
    *,
    normalized_paths: Sequence[str] | None = None,
) -> frozenset[str]:
    """Normalized paths of current inventory files whose Various Artists album artist was
    decided (written, researched as a Various Artists original, or verified); all files when
    ``normalized_paths`` is None. Convention albums are judged by their title, not here."""

    found: set[str] = set()
    applied = (
        "SELECT i.normalized_path, c.album_artist, "
        "instr(c.query_summary, :marker) > 0 AS original "
        "FROM inventory_records i JOIN identification_candidates c "
        "ON c.inventory_record_id = i.id WHERE c.status = 'applied' "
        "AND (c.album_artist IS NOT NULL OR instr(c.query_summary, :marker) > 0)"
    )
    verified = (
        "SELECT i.normalized_path FROM inventory_records i JOIN review_decisions d "
        "ON d.inventory_record_id = i.id WHERE d.decision = 'kept_unresolved' "
        "AND substr(d.reason, 1, :length) = :reason"
    )
    parameters: dict[str, object] = {
        "marker": VA_ORIGINAL_MARKER,
        "reason": VERIFIED_AS_IS_REASON,
        "length": len(VERIFIED_AS_IS_REASON),
    }
    with session_factory() as session:
        chunks: list[list[str] | None] = (
            [None]
            if normalized_paths is None
            else [
                list(normalized_paths[start : start + _CHUNK])
                for start in range(0, len(normalized_paths), _CHUNK)
            ]
        )
        for chunk in chunks:
            where = ""
            values = dict(parameters)
            if chunk is not None:
                if not chunk:
                    continue
                names = ",".join(f":p{index}" for index in range(len(chunk)))
                where = f" AND i.normalized_path IN ({names})"
                values.update({f"p{index}": value for index, value in enumerate(chunk)})
            for path, album_artist, original in session.execute(
                text(applied + where),  # nosec B608 - bound parameters only
                values,
            ):
                if original or is_various_artists_name(album_artist):
                    found.add(str(path))
            for (path,) in session.execute(
                text(verified + where),  # nosec B608 - bound parameters only
                values,
            ):
                found.add(str(path))
    return frozenset(found)


__all__ = [
    "DEFAULT_SCOPE",
    "NEEDS_RESEARCH_NOTE",
    "SCOPES",
    "convention_albums",
    "decided_paths",
    "is_convention_album",
]
