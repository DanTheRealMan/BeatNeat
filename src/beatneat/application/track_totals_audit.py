"""Read-only audit of track numbers and totals larger than the album's track count (0.7.96,
part A).

Approved copies moved from a compilation to the act's own album kept the compilation's track
numbers: Nilsson Schmilsson, Son of Schmilsson and Aerial Ballet carried 19/23, 8/22, 14/20, 13/20,
12/18 and 10/20. A write keeps a file's track numbers when its album does not change (the file
already carried the album's title, or the approval kept the album), so such numbers survive.

``library.track_totals.audit`` lists the current files whose track total, or track number, is
larger than their album's track count. The album's count is the track count of the release the
file's own applied candidate names (``release_track_total``: MusicBrainz's count of the track's
disc), when that candidate's album is the file's album; else the count most applied candidates of
the same album (album key, act and disc) agree on. Each item names the numbers to write: the
album's count as total and the release's own position as number (kept when it already fits; an
item without a known position is ``needs_review``), and ``tranche_items`` carries them as
reviewer values decisions for ``library.tranche.preview`` and ``.execute`` (the normal approval,
backup, verification and journal path). Nothing is written.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text

from beatneat.db.inventory_scope import library_sql
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.filesystem.path_identity import library_key, selection_keys

DEFAULT_LIMIT: Final = 200
MAX_LIMIT: Final = 1_000
REASONS: Final = ("track_total_exceeds_album", "track_number_exceeds_album")
REASON_MESSAGES: Final[dict[str, str]] = {
    "track_total_exceeds_album": "The track total is larger than the album's track count.",
    "track_number_exceeds_album": "The track number is larger than the album's track count.",
}
SOURCES: Final = ("own_release", "album_release")


@dataclass(frozen=True, slots=True)
class TrackTotalItem:
    """One file whose numbers exceed its album's track count."""

    path: str
    album: str | None
    album_artist: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    album_track_count: int
    source: str
    reasons: tuple[str, ...]
    proposed_number: int | None
    candidate_id: str | None = None
    note: str = field(default="")

    @property
    def needs_review(self) -> bool:
        return self.proposed_number is None

    def proposed(self) -> dict[str, int] | None:
        if self.proposed_number is None:
            return None
        return {"track_number": self.proposed_number, "track_total": self.album_track_count}

    def document(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "current": {
                "album": self.album,
                "album_artist": self.album_artist,
                "track_number": self.track_number,
                "track_total": self.track_total,
                "disc_number": self.disc_number,
            },
            "album_track_count": self.album_track_count,
            "source": self.source,
            "candidate_id": self.candidate_id,
            "reasons": list(self.reasons),
            "messages": [REASON_MESSAGES[reason] for reason in self.reasons],
            "proposed": self.proposed(),
            "needs_review": self.needs_review,
        }


def _disc(value: object) -> int:
    return int(value) if isinstance(value, int) and value > 0 else 1


def _key(album: object, act: object) -> tuple[str, str]:
    return (
        album_title_key(base_album_title(str(album or ""))),
        artist_spelling_key(str(act or "")) or "",
    )


def audit_track_totals(
    session_factory: Any, *, paths: Sequence[Path] | None = None
) -> list[TrackTotalItem]:
    """The files whose track total or number exceeds their album's track count (see the
    module), sorted by path."""

    rows_statement = (
        "SELECT i.id, i.path, i.album, i.album_artist, i.artist, i.track_number, "
        "i.track_total, i.disc_number FROM inventory_records i "
        "WHERE i.status NOT IN ('unavailable', 'missing', 'error') "
        "AND (i.track_total IS NOT NULL OR i.track_number IS NOT NULL)"
    )
    with session_factory() as session:
        library, values = library_sql(session, "i")
        # 0.9.10: the whole library is its own songs, and only they say how long an album is.
        candidates_statement = (
            "SELECT c.inventory_record_id, c.id, c.album, "  # nosec B608 # bound values
            "COALESCE(NULLIF(c.album_artist, ''), c.artist), c.release_track_number, "
            f"c.release_track_total, c.release_disc_number, {library} "
            "FROM identification_candidates c "
            "JOIN inventory_records i ON i.id = c.inventory_record_id "
            "WHERE c.status = 'applied' AND c.release_track_total IS NOT NULL "
            "AND c.release_track_total > 0 ORDER BY c.retrieved_at"
        )
        if paths is None:
            rows = session.execute(text(f"{rows_statement} AND {library}"), values).all()
        else:
            rows = session.execute(text(rows_statement)).all()
        candidates = session.execute(text(candidates_statement), values).all()
    # 0.7.98 part B: matched as the inventory spells a path (case, separators and
    # a mapped drive's UNC spelling do not count).
    wanted = None if paths is None else selection_keys(paths)
    own: dict[int, tuple[str, str | None, int | None, int, int]] = {}
    by_album: dict[tuple[str, str, int], Counter[int]] = {}
    for record_id, found_id, album, act, number, total, disc, in_library in candidates:
        # The latest applied candidate of a file is its own (ordered by retrieval).
        own[int(record_id)] = (
            str(found_id),
            None if album is None else str(album),
            None if number is None else int(number),
            int(total),
            _disc(disc),
        )
        key = (*_key(album, act), _disc(disc))
        if key[0] and in_library:
            by_album.setdefault(key, Counter())[int(total)] += 1
    items: list[TrackTotalItem] = []
    for record_id, path, album, album_artist, artist, number, total, disc in rows:
        if wanted is not None and library_key(str(path)) not in wanted:
            continue
        track_number = None if number is None else int(number)
        track_total = None if total is None else int(total)
        disc_number = None if disc is None else int(disc)
        album_key = album_title_key(base_album_title(str(album or "")))
        if not album_key:
            continue
        count: int | None = None
        source = "own_release"
        position: int | None = None
        candidate_id: str | None = None
        found = own.get(int(record_id))
        if (
            found is not None
            and album_title_key(base_album_title(found[1] or "")) == album_key
            and found[4] == _disc(disc_number)
        ):
            candidate_id, _album, position, count, _disc_number = found
        else:
            votes = by_album.get(
                (*_key(album, album_artist or artist), _disc(disc_number)), Counter()
            )
            ranked = votes.most_common(2)
            if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
                count, source = ranked[0][0], "album_release"
        if count is None:
            continue
        reasons = tuple(
            reason
            for reason, value in (
                ("track_total_exceeds_album", track_total),
                ("track_number_exceeds_album", track_number),
            )
            if value is not None and value > count
        )
        if not reasons:
            continue
        if position is None or position > count:
            position = track_number if track_number is not None and track_number <= count else None
        items.append(
            TrackTotalItem(
                path=str(path),
                album=None if album is None else str(album),
                album_artist=None if album_artist is None else str(album_artist),
                track_number=track_number,
                track_total=track_total,
                disc_number=disc_number,
                album_track_count=count,
                source=source,
                reasons=reasons,
                proposed_number=position,
                candidate_id=candidate_id,
            )
        )
    items.sort(key=lambda item: item.path.casefold())
    return items


def tranche_items(items: Sequence[TrackTotalItem]) -> list[dict[str, Any]]:
    """The proposed numbers as tranche decisions (reviewer values) for
    ``library.tranche.preview`` and ``.execute``; items that need review are left out."""

    found: list[dict[str, Any]] = []
    for item in items:
        proposed = item.proposed()
        if proposed is None:
            continue
        found.append(
            {
                "path": item.path,
                "decision": "values",
                "values": proposed,
                "note": (
                    f"The track totals check found {item.album_track_count} tracks on this album. "
                    f"Track {proposed['track_number']} of {proposed['track_total']} replaces "
                    f"{item.track_number}/{item.track_total}."
                )[:500],
            }
        )
    return found


def summarize(items: Sequence[TrackTotalItem]) -> dict[str, Any]:
    reasons = Counter(reason for item in items for reason in item.reasons)
    return {
        "files": len(items),
        "reasons": {reason: reasons.get(reason, 0) for reason in REASONS},
        "needs_review": sum(item.needs_review for item in items),
        "sources": dict(Counter(item.source for item in items)),
    }


__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "REASONS",
    "REASON_MESSAGES",
    "SOURCES",
    "TrackTotalItem",
    "audit_track_totals",
    "summarize",
    "tranche_items",
]
