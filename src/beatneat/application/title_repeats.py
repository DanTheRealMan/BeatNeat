"""Repeated song titles inside one album or show, and the numbered titles of ruling (dh).

Rule (dh) (``title_repeat_suffix`` = ``numbered``): a song title
repeated inside one show or album gets "(2)", "(3)" on its later copies so every file gets the
standard "{artist} - {title}" name (bootlegs: Saint Stephen twice at Cornell 1977, "Jam" five
times). One album or show is the tracks of one folder with the same album title (its key) and
album artist (its spelling key, else the artist's).

* :func:`audit` (``library.title_repeats.audit``, read-only): the albums whose titles repeat, each
  copy's proposed title, and the values rows (``tranche_items``) for ``library.tranche.preview``.
* :func:`number_rows` (the tranche preview's planner): the values rows of one decisions document
  whose titles repeat inside their album (with the album's other tracks in the Library holding
  their titles) take the numbered titles, each row saying so (``title_repeat``).

Results name the rule by its setting (``setting``: ``title_repeat_suffix``) and its name
(``rule``: "Repeated titles"), never by its code (0.8.36).
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.inventory_scope import library_sql
from beatneat.db.repositories import normalize_path
from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.curation_rule_names import rule_name
from beatneat.domain.title_repeats import RULING, TitledTrack, number_repeats, repeat_key

MAX_LIMIT: Final = 1_000
DEFAULT_LIMIT: Final = 200
# The governing setting and the rule's name, as results carry them.
SETTING: Final = "title_repeat_suffix"
RULE: Final = rule_name(RULING)
NOTE: Final = (
    f"{RULE}: a song title repeated inside one album or show gets (2), (3) on its later "
    "copies so every file gets the standard {artist} - {title} name."
)


@dataclass(frozen=True, slots=True)
class _Track:
    record_id: int
    path: str
    title: str
    album: str
    album_artist: str
    disc: int | None
    track: int | None


def album_key(path: str, album: str | None, album_artist: str | None) -> tuple[str, str, str]:
    """One album or show: the folder, the album title's key and the album artist's key."""

    folder = normalize_path(Path(path).parent)
    return (folder, album_title_key(album or ""), artist_spelling_key(album_artist or ""))


_COLUMNS: Final = (
    "SELECT id, path, title, album, album_artist, artist, disc_number, track_number "
    "FROM inventory_records WHERE status NOT IN ('unavailable', 'error') "
    "AND title IS NOT NULL AND album IS NOT NULL"
)
# Up to this many folders are read by key range (the normalized path's unique index), more by
# one scan.
_RANGE_FOLDERS: Final = 500


def _tracks(session: Session, folders: Iterable[str] | None = None) -> list[_Track]:
    wanted = None if folders is None else set(folders)
    if wanted is not None and len(wanted) <= _RANGE_FOLDERS:
        rows: list[Any] = []
        for folder in sorted(wanted):
            low = folder.rstrip("/" + os.sep) + os.sep
            high = low[:-1] + chr(ord(os.sep) + 1)
            rows.extend(
                session.execute(
                    text(f"{_COLUMNS} AND normalized_path >= :low AND normalized_path < :high"),
                    {"low": low, "high": high},
                ).all()
            )
    elif wanted is None:
        library, values = library_sql(session)
        rows = list(session.execute(text(f"{_COLUMNS} AND {library}"), values).all())
    else:
        rows = list(session.execute(text(_COLUMNS)).all())
    found: list[_Track] = []
    for record_id, path, title, album, album_artist, artist, disc, track in rows:
        if wanted is not None and normalize_path(Path(str(path)).parent) not in wanted:
            continue
        found.append(
            _Track(
                record_id=int(record_id),
                path=str(path),
                title=str(title),
                album=str(album),
                album_artist=str(album_artist or artist or ""),
                disc=None if disc is None else int(disc),
                track=None if track is None else int(track),
            )
        )
    return found


def _albums(tracks: Iterable[_Track]) -> dict[tuple[str, str, str], list[_Track]]:
    albums: dict[tuple[str, str, str], list[_Track]] = {}
    for track in tracks:
        key = album_key(track.path, track.album, track.album_artist)
        if key[1]:
            albums.setdefault(key, []).append(track)
    return albums


def audit(
    session_factory: sessionmaker[Session],
    *,
    paths: Sequence[Path] | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    numbered: bool = True,
) -> dict[str, Any]:
    """``library.title_repeats.audit`` (read-only; see the module). ``numbered`` False
    (``title_repeat_suffix`` = ``off``): the albums are listed without proposals."""

    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise ValueError(f"A title-repeats page holds 1-{MAX_LIMIT} albums.")
    folders = None if paths is None else {normalize_path(Path(path).parent) for path in paths}
    with session_factory() as session:
        tracks = _tracks(session, folders)
    wanted = None if paths is None else {normalize_path(Path(path)) for path in paths}
    groups: list[dict[str, Any]] = []
    for (folder, _title_key, _artist_key), members in sorted(_albums(tracks).items()):
        if wanted is not None and not any(normalize_path(Path(t.path)) in wanted for t in members):
            continue
        keys: dict[str, list[_Track]] = {}
        for track in members:
            keys.setdefault(repeat_key(track.title), []).append(track)
        repeated = {key: copies for key, copies in keys.items() if key and len(copies) > 1}
        if not repeated:
            continue
        changes = (
            number_repeats(
                [
                    TitledTrack(t.record_id, t.title, t.disc, t.track, t.path)
                    for copies in repeated.values()
                    for t in copies
                ]
            )
            if numbered
            else {}
        )
        groups.append(
            {
                "folder": folder,
                "album": members[0].album,
                "album_artist": members[0].album_artist,
                "repeated": [
                    {
                        "title": copies[0].title,
                        "tracks": [
                            {
                                "path": t.path,
                                "title": t.title,
                                "disc": t.disc,
                                "track": t.track,
                                **(
                                    {"proposed_title": changes[t.record_id]}
                                    if t.record_id in changes
                                    else {}
                                ),
                            }
                            for t in sorted(
                                copies,
                                key=lambda t: (t.disc or 0, t.track or 10_000, t.path),
                            )
                        ],
                    }
                    for copies in repeated.values()
                ],
            }
        )
    page = groups[offset : offset + limit]
    rows = [
        {
            "path": track["path"],
            "decision": "values",
            "values": {"title": track["proposed_title"]},
            "note": NOTE,
        }
        for group in page
        for repeat in group["repeated"]
        for track in repeat["tracks"]
        if "proposed_title" in track
    ]
    return {
        "albums": page,
        "count": len(page),
        "albums_total": len(groups),
        "offset": offset,
        "limit": limit,
        "next_offset": offset + limit if offset + limit < len(groups) else None,
        "title_repeat_suffix": "numbered" if numbered else "off",
        "tranche_items": rows,
        "tranche_item_count": len(rows),
        "setting": SETTING,
        "rule": RULE,
        "media_changed": False,
    }


def number_rows(
    session: Session, items: Sequence[MutableMapping[str, Any]]
) -> list[dict[str, Any]]:
    """Number the repeated titles of a decisions document's values rows (see the module).

    ``items`` are normalized tranche items (``current_path``, ``decision``, ``values``); a row is
    numbered only when its values name a title (a frames-only row never). The album's tracks the
    document does not decide hold their titles. Each changed row's ``values["title"]`` becomes the
    numbered title and the row records ``title_repeat`` (``given``, ``numbered``, ``setting``,
    ``rule``).
    Returns the changes for the preview."""

    rows = [
        item
        for item in items
        if item.get("decision") == "values"
        and not item.get("frames_only")
        and isinstance(item.get("values"), Mapping)
        and isinstance(item["values"].get("title"), str)
        and item.get("current_path")
    ]
    if not rows:
        return []
    with_records: dict[int, MutableMapping[str, Any]] = {
        int(item["inventory_record_id"]): item for item in rows if "inventory_record_id" in item
    }
    folders = {normalize_path(Path(str(item["current_path"])).parent) for item in rows}
    library = {track.record_id: track for track in _tracks(session, folders)}
    albums: dict[tuple[str, str, str], list[TitledTrack]] = {}
    for record_id, track in library.items():
        item = with_records.get(record_id)
        values: Mapping[str, Any] = item["values"] if item is not None else {}
        title = str(values.get("title") or track.title)
        album = str(values.get("album") or track.album)
        album_artist = str(values.get("album_artist") or track.album_artist)
        disc = values.get("disc_number", track.disc)
        number = values.get("track_number", track.track)
        key = album_key(track.path, album, album_artist)
        albums.setdefault(key, []).append(
            TitledTrack(
                record_id,
                title,
                disc if isinstance(disc, int) else None,
                number if isinstance(number, int) else None,
                track.path,
                fixed=item is None,
            )
        )
    changes: list[dict[str, Any]] = []
    for members in albums.values():
        for changed, title in number_repeats(members).items():
            item = with_records.get(int(str(changed)))
            if item is None:
                continue
            given = str(item["values"]["title"])
            item["values"] = {**item["values"], "title": title}
            item["title_repeat"] = {
                "given": given,
                "numbered": title,
                "setting": SETTING,
                "rule": RULE,
            }
            changes.append(
                {
                    "index": item.get("index"),
                    "path": item.get("current_path"),
                    "given": given,
                    "numbered": title,
                }
            )
    return sorted(changes, key=lambda change: int(change.get("index") or 0))


__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "NOTE",
    "RULE",
    "SETTING",
    "album_key",
    "audit",
    "number_rows",
]
