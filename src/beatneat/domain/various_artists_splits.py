"""Various Artists albums that Plex splits into same-named albums (0.7.89): pure rules.

Problem: tracks of one compilation (example: "The Best Of Jukebox Rock") showed in Plex as separate
albums with the same name and cover. A read-only audit found thousands of Library files tagged
album artist Various Artists (often with the compilation flag) filed by Plex under another
artist, usually the track artist, in thousands of Plex albums (Billboard Hot 100 Singles NNNN,
Time-Life Treasury of Christmas, Comedy, Test Tones ...). Example:
``D:\\Music\\Albums\\Jukebox Hits\\1957\\15 Jodie Sands - With All My Heart.mp3`` (TPE2 Various
Artists, TALB "The Best Of Jukebox Rock") was an album by Jodie Sands; the folder's other tracks
sat in same-named albums under Guy Mitchell, The Del-Vikings ... beside the Various Artists
album.

A *split* is a Plex track whose file is tagged as a Various Artists album's track
(``various_artists_tagged``) under a Plex artist that is not Various Artists. The audit groups the
splits by *unit*: one folder's album (the folder and the album title identity), because one
folder's Various Artists album belongs in one Plex album under Various Artists. Nothing here reads
or writes; ``automation/plex_va_split_operations`` does.

0.7.90 (part A, ``plex_various_artists_split_repair_scope`` decided_only): a split whose Various
Artists album artist nobody decided (``SplitFact.decided`` False: raw compilation tags, often a
hits collection's) is not repaired; the audit groups such tracks into their own units and reports
them as "needs research" (:func:`research_counts`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from beatneat.domain.plex_album_duplicates import album_title_identity

SAMPLE_PATHS: Final = 50


@dataclass(frozen=True, slots=True)
class SplitFact:
    """One Plex track whose file is a Various Artists album's track (split or not)."""

    path: str
    folder: str
    album: str | None
    album_artist: str | None
    artist: str | None
    track_rating_key: str
    album_rating_key: str | None
    artist_rating_key: str | None
    plex_artist: str | None
    under_various_artists: bool = False
    compilation: bool | None = None
    various_original: bool = False
    # 0.7.90 (part A): its Various Artists album artist was decided (written, researched,
    # verified, or a convention album); False only under the decided_only scope.
    decided: bool = True


def unit_key(folder: str, album: str | None) -> str:
    """One folder's album: the folder (case-folded) and the album-title identity."""

    title = album_title_identity(album).key if album else ""
    return f"{folder.casefold()}|{title}"


@dataclass(slots=True)
class SplitUnit:
    """One folder's Various Artists album: its split tracks and its containers under Various
    Artists (tracks of the same folder and album already there)."""

    key: str
    folder: str
    album: str | None
    splits: list[SplitFact] = field(default_factory=list)
    filed: list[SplitFact] = field(default_factory=list)

    @property
    def track_count(self) -> int:
        return len(self.splits)

    @property
    def paths(self) -> list[str]:
        return sorted(dict.fromkeys(fact.path for fact in self.splits), key=str.casefold)

    def plex_album_keys(self) -> list[str]:
        return sorted({fact.album_rating_key for fact in self.splits if fact.album_rating_key})

    def various_album_keys(self) -> list[str]:
        return sorted({fact.album_rating_key for fact in self.filed if fact.album_rating_key})

    def document(self, albums: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
        albums = albums or {}

        def container(key: str, facts: Sequence[SplitFact]) -> dict[str, Any]:
            info = albums.get(key) or {}
            members = [fact for fact in facts if fact.album_rating_key == key]
            return {
                "rating_key": key,
                "title": info.get("title") or (members[0].album if members else None),
                "artist": info.get("artist") or (members[0].plex_artist if members else None),
                "artist_rating_key": members[0].artist_rating_key if members else None,
                "guid": info.get("guid"),
                "track_count": len(members),
            }

        plex_albums = [container(key, self.splits) for key in self.plex_album_keys()]
        plex_albums.sort(key=lambda item: (-int(item["track_count"]), str(item["rating_key"])))
        return {
            "unit": self.key,
            "folder": self.folder,
            "album": self.album,
            "track_count": self.track_count,
            "plex_album_count": len(plex_albums),
            "plex_albums": plex_albums[:100],
            "plex_artists": sorted({str(fact.plex_artist) for fact in self.splits})[:20],
            "various_artists_albums": [
                container(key, self.filed) for key in self.various_album_keys()
            ],
            "filed_under_various_artists_count": len(self.filed),
            "compilation_flag_only": sum(
                1 for fact in self.splits if not fact.album_artist and fact.compilation
            ),
            "paths": self.paths[:SAMPLE_PATHS],
        }


def group_splits(splits: Iterable[SplitFact], filed: Iterable[SplitFact] = ()) -> list[SplitUnit]:
    """The units of the split tracks (most tracks first, then folder), each with the same
    folder's album tracks Plex already files under Various Artists."""

    units: dict[str, SplitUnit] = {}
    for fact in splits:
        key = unit_key(fact.folder, fact.album)
        unit = units.get(key)
        if unit is None:
            unit = units[key] = SplitUnit(key=key, folder=fact.folder, album=fact.album)
        unit.splits.append(fact)
    for fact in filed:
        unit = units.get(unit_key(fact.folder, fact.album))
        if unit is not None:
            unit.filed.append(fact)
    return sorted(units.values(), key=lambda unit: (-unit.track_count, unit.folder.casefold()))


def album_summary(
    units: Sequence[SplitUnit], albums: Mapping[str, Mapping[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """The splits by album title (identity): tracks, Plex albums, folders and artists."""

    titles: dict[str, dict[str, Any]] = {}
    for unit in units:
        identity = album_title_identity(unit.album).key if unit.album else ""
        entry = titles.setdefault(
            identity,
            {
                "title": unit.album,
                "track_count": 0,
                "plex_album_keys": set(),
                "folders": set(),
                "plex_artists": set(),
            },
        )
        entry["track_count"] += unit.track_count
        entry["plex_album_keys"].update(unit.plex_album_keys())
        entry["folders"].add(unit.folder)
        entry["plex_artists"].update(str(fact.plex_artist) for fact in unit.splits)
    documents = [
        {
            "title": entry["title"],
            "track_count": entry["track_count"],
            "plex_album_count": len(entry["plex_album_keys"]),
            "folder_count": len(entry["folders"]),
            "plex_artist_count": len(entry["plex_artists"]),
            "folders": sorted(entry["folders"], key=str.casefold)[:20],
        }
        for entry in titles.values()
    ]
    documents.sort(key=lambda item: (-int(item["track_count"]), str(item["title"]).casefold()))
    return documents


def select_units(units: Sequence[SplitUnit], limit: int | None) -> list[SplitUnit]:
    """Whole units in order until at least ``limit`` tracks (all without a limit; at least one
    unit with a limit): a pilot never repairs part of a folder's album."""

    if limit is None:
        return list(units)
    if limit < 1:
        raise ValueError("limit is at least 1 track.")
    chosen: list[SplitUnit] = []
    tracks = 0
    for unit in sorted(units, key=lambda unit: (unit.track_count, unit.folder.casefold())):
        if chosen and tracks + unit.track_count > limit:
            continue
        chosen.append(unit)
        tracks += unit.track_count
        if tracks >= limit:
            break
    return sorted(chosen, key=lambda unit: unit.folder.casefold())


def counts(units: Sequence[SplitUnit]) -> dict[str, int]:
    keys = {key for unit in units for key in unit.plex_album_keys()}
    titles = {album_title_identity(unit.album).key if unit.album else "" for unit in units}
    return {
        "split_tracks": sum(unit.track_count for unit in units),
        "split_albums": len(keys),
        "split_album_titles": len(titles),
        "split_folders": len(units),
        "split_artists": len(
            {
                fact.artist_rating_key
                for unit in units
                for fact in unit.splits
                if fact.artist_rating_key
            }
        ),
    }


def research_counts(units: Sequence[SplitUnit]) -> dict[str, int]:
    """0.7.90 (part A): the counts of the undecided Various Artists-tagged tracks Plex files
    under another artist (the decided_only scope leaves them for research)."""

    found = counts(units)
    return {
        "needs_research_tracks": found["split_tracks"],
        "needs_research_albums": found["split_albums"],
        "needs_research_album_titles": found["split_album_titles"],
        "needs_research_folders": found["split_folders"],
        "needs_research_artists": found["split_artists"],
    }


__all__ = [
    "SplitFact",
    "SplitUnit",
    "album_summary",
    "counts",
    "group_splits",
    "research_counts",
    "select_units",
    "unit_key",
]
