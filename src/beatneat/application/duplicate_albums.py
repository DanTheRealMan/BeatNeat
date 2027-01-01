"""Duplicate copies: whole albums are kept together (0.7.66), the orchestration.

``domain/duplicate_albums`` holds the rules; this module finds the whole albums of the folders an
audit or a removal looks at (:class:`AlbumIndex`, from the rows an audit loaded or one folder at a
time from the database for a removal preview), ranks them with the facts of every one of their
tracks (:class:`AlbumFactsProvider`), applies the rules to audited duplicate groups
(:func:`apply_album_rules`, repeating while an album whose removal a group refuses must be kept
whole), and widens an audit page to the clusters that hold the other copies of its albums
(:func:`album_context`). Nothing here writes.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.duplicate_copies import (
    CopyRow,
    DuplicateCopiesAuditor,
    GroupItem,
    Member,
    load_rows,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.video_tracks import VideoTrackIndex
from beatneat.db.inventory_scope import library_files, normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

# The most files of one folder an album read takes from the database.
FOLDER_LIMIT: Final = 5_000
# An audit page reads at most this many more look-alike clusters to reach every copy of its
# albums (a chain of compilations can link much of a library).
CONTEXT_MINIMUM: Final = 2_000
CONTEXT_FACTOR: Final = 10


def album_track(row: CopyRow) -> albums.AlbumTrack:
    return albums.AlbumTrack(
        path=row.path,
        album=row.album,
        album_artist=row.album_artist,
        artist=row.artist,
        track_number=row.track_number,
        track_total=row.track_total,
        disc_number=row.disc_number,
        disc_total=row.disc_total,
        folder=row.folder_key,
    )


def read_folder_tracks(
    session_factory: sessionmaker[Session],
    path: str,
    *,
    statuses: str = "current",
) -> list[tuple[albums.AlbumTrack, str]]:
    """The files directly in the folder of ``path`` from the database, each with its status.

    ``statuses``: ``current`` (the files of your library that a scan could read) or ``any``.
    """

    normalized = normalize_path(Path(path))
    separator = os.sep
    prefix = normalized[: normalized.rfind(separator) + 1]
    if not prefix:
        return []
    table = InventoryRecordModel
    found: list[tuple[albums.AlbumTrack, str]] = []
    with session_factory() as session:
        current = () if statuses == "any" else (table.status != "error", *library_files(session))
        rows = session.execute(
            select(
                table.path,
                table.album,
                table.album_artist,
                table.artist,
                table.track_number,
                table.track_total,
                table.disc_number,
                table.disc_total,
                table.status,
            )
            .where(
                table.normalized_path > prefix,
                table.normalized_path < prefix[:-1] + chr(ord(separator) + 1),
                func.instr(func.substr(table.normalized_path, len(prefix) + 1), separator) == 0,
                *current,
            )
            .order_by(table.normalized_path)
            .limit(FOLDER_LIMIT)
        )
        for (
            file_path,
            album,
            album_artist,
            artist,
            track_number,
            track_total,
            disc_number,
            disc_total,
            status,
        ) in rows:
            found.append(
                (
                    albums.AlbumTrack(
                        path=str(file_path),
                        album=album,
                        album_artist=album_artist,
                        artist=artist,
                        track_number=track_number,
                        track_total=track_total,
                        disc_number=disc_number,
                        disc_total=disc_total,
                    ),
                    str(status or ""),
                )
            )
    return found


class AlbumIndex:
    """The whole albums of some folders and the inventory rows of their tracks."""

    def __init__(self, units: Iterable[albums.AlbumUnit], rows: Iterable[CopyRow]) -> None:
        # 0.8.64: built a file at a time, pausing for a busy window (``gui_yield``): a
        # comparison indexes every file of the library on a worker thread of the desktop.
        self.units: dict[str, albums.AlbumUnit] = {unit.unit_id: unit for unit in units}
        self._by_path: dict[str, str] = {}
        for unit in self.units.values():
            pause_for_gui()
            for path in unit.paths:
                self._by_path[albums.path_key(path)] = unit.unit_id
        self._rows: dict[str, CopyRow] = {}
        for row in rows:
            pause_for_gui()
            self._rows[albums.path_key(row.path)] = row

    @classmethod
    def from_rows(cls, rows: Sequence[CopyRow], *, min_tracks: int) -> AlbumIndex:
        """Every whole album among an audit's rows (every current inventory file).

        0.8.64: pausing for a busy window at each file and album (``gui_yield``)."""

        units = albums.whole_album_units(
            (album_track(row) for row in rows), min_tracks=min_tracks, pause=pause_for_gui
        )
        return cls(units, rows)

    @classmethod
    def for_rows(
        cls,
        session_factory: sessionmaker[Session],
        rows: Sequence[CopyRow],
        *,
        min_tracks: int,
        videos: VideoTrackIndex | None = None,
    ) -> AlbumIndex:
        """The whole albums holding any of ``rows`` (a removal preview's named files): each
        folder is read from the database, then the rows of the albums' tracks.

        ``videos`` (0.8.61): a track with a video track is no track of a whole album the rules
        decide (Files with a video track in Duplicates = Leave out; 0.8.62: a Matroska or WebM
        one under Include too), as in the comparison, which reads the library without them."""

        units: dict[str, albums.AlbumUnit] = {}
        named = {albums.path_key(row.path) for row in rows}
        folders: dict[str, str] = {}
        for row in rows:
            folders.setdefault(albums.folder_key(row.path), row.path)
        by_folder = {
            path: [track for track, _status in read_folder_tracks(session_factory, path)]
            for path in folders.values()
        }
        if videos is not None and videos.leaves_any_out:
            every = [track.path for tracks in by_folder.values() for track in tracks]
            with_video = {
                albums.path_key(row.path)
                for row in load_rows(session_factory, paths=[Path(path) for path in every])
                if videos.is_video(row)
            }
            if with_video:
                by_folder = {
                    path: [
                        track for track in tracks if albums.path_key(track.path) not in with_video
                    ]
                    for path, tracks in by_folder.items()
                }
        for tracks in by_folder.values():
            for unit in albums.whole_album_units(tracks, min_tracks=min_tracks):
                if any(albums.path_key(member) in named for member in unit.paths):
                    units[unit.unit_id] = unit
        known = {albums.path_key(row.path): row for row in rows}
        missing = sorted(
            {
                path
                for unit in units.values()
                for path in unit.paths
                if albums.path_key(path) not in known
            }
        )
        loaded = list(rows)
        if missing:
            loaded.extend(
                load_rows(session_factory, paths=[Path(path) for path in missing], videos=videos)
            )
        return cls(units.values(), loaded)

    def unit_of(self, path: str) -> albums.AlbumUnit | None:
        found = self._by_path.get(albums.path_key(path))
        return None if found is None else self.units[found]

    def rows_of(self, unit: str) -> list[CopyRow]:
        return [
            row
            for path in self.units[unit].paths
            if (row := self._rows.get(albums.path_key(path))) is not None
        ]


class AlbumFactsProvider:
    """Rank whole albums with the facts of every one of their tracks (cached per album)."""

    def __init__(self, auditor: DuplicateCopiesAuditor, index: AlbumIndex) -> None:
        self._auditor = auditor
        self._index = index
        self._facts: dict[str, albums.AlbumFacts] = {}

    def facts(self, unit: str) -> albums.AlbumFacts:
        cached = self._facts.get(unit)
        if cached is not None:
            return cached
        auditor = self._auditor
        settings = auditor.settings
        rows = self._index.rows_of(unit)
        tags = auditor.history.statuses(rows) if rows else {}
        if rows and auditor.profiles is not None:
            # 0.8.12: the album's cached quality profiles in one read (the same profiles
            # ``copy_facts`` would read one by one); a track without one is read as before.
            auditor.profiles.prefetch(
                ((row.path, row.size_bytes, row.modified_time_ns) for row in rows),
                read_headers=False,
            )
        by_key: dict[str, rules.CopyFacts] = {}
        for row in rows:
            member = Member(row)
            member.tags = tags.get(row.record_id, member.tags)
            by_key[albums.path_key(row.path)] = auditor.copy_facts(member)
        found = albums.AlbumFacts(
            unit=self._index.units[unit],
            copies=albums.best_copies(
                self._index.units[unit],
                by_key,
                order=settings.quality_order,
                priority=settings.location_priority,
                prefer_fitting_folders=settings.prefer_fitting_folders,
                quality=settings.quality,
            ),
        )
        self._facts[unit] = found
        return found

    def lossless(self, unit: str) -> bool:
        """0.7.85: an album's format class: lossless when most of its tracks' best copies are."""

        copies = self.facts(unit).copies
        return bool(copies) and sum(1 for copy in copies if copy.lossless) * 2 >= len(copies)

    def rank(self, units: Sequence[str]) -> albums.AlbumRanking:
        settings = self._auditor.settings
        return albums.rank_albums(
            [self.facts(unit) for unit in units],
            order=settings.quality_order,
            priority=settings.location_priority,
            prefer_fitting_folders=settings.prefer_fitting_folders,
            quality=settings.quality,
        )


@dataclass(frozen=True, slots=True)
class AlbumOutcome:
    """The album rules' decisions over audited groups."""

    decisions: albums.AlbumDecisions
    units: Mapping[str, albums.AlbumUnit]
    items: Mapping[str, GroupItem]

    def unit_items(self, unit: str) -> list[GroupItem]:
        return [
            self.items[group] for group in self.decisions.unit_groups(unit) if group in self.items
        ]

    def removed_units(self) -> list[str]:
        return sorted(unit for unit, decision in self.decisions.units.items() if not decision.kept)


def apply_album_rules(
    auditor: DuplicateCopiesAuditor,
    items: Sequence[GroupItem],
    index: AlbumIndex,
    *,
    complete: Callable[[str], bool] | None = None,
) -> AlbumOutcome | None:
    """Keep whole albums together in audited groups (in place); ``None`` when no group holds a
    copy in a whole album.

    A losing album is removed whole or not at all: when one of its groups cannot be removed
    (its kept copy is damaged, a carry is refused, the copies are on different albums ...), the
    album is kept whole and the groups are decided again.
    """

    copies = [
        item
        for item in items
        if item.status == "copies" and all(member.ranked is not None for member in item.members)
    ]
    touched: list[GroupItem] = []
    groups: list[albums.CopyGroup] = []
    for item in copies:
        # 0.9.11: a person's own copy that is left alone decides nothing about an album.
        members = [member for member in item.members if member.own_copy_of is None]
        units = [index.unit_of(member.row.path) for member in members]
        for member in item.members:
            member.album_judged = True
        if len(members) < 2 or not any(unit is not None for unit in units):
            continue
        touched.append(item)
        groups.append(
            albums.CopyGroup(
                group_id=item.group_id,
                proof_kind=str(item.proof_kind),
                copies=tuple(
                    albums.GroupCopy(
                        path=member.row.path,
                        rank=member.ranked.rank if member.ranked is not None else 1,
                        unit_id=None if unit is None else unit.unit_id,
                        lossless=member.lossless,
                    )
                    for member, unit in zip(members, units, strict=True)
                ),
            )
        )
    # 0.8.12: by identity (a value comparison of every group with every touched one took a few
    # seconds a page; two distinct groups never hold the same copies).
    touched_ids = {id(item) for item in touched}
    for item in copies:
        if id(item) not in touched_ids:
            item.album_rule = "per_track"
    if not touched:
        return None
    provider = AlbumFactsProvider(auditor, index)
    rankings: dict[tuple[str, ...], albums.AlbumRanking] = {}

    def rank(units: Sequence[str]) -> albums.AlbumRanking:
        key = tuple(units)
        if key not in rankings:
            rankings[key] = provider.rank(units)
        return rankings[key]

    required = rules.REQUIRED_PROOF_KINDS[auditor.settings.required_proof]
    by_id = {item.group_id: item for item in touched}
    blocked: frozenset[str] = frozenset()
    pending = touched
    while True:
        decisions = albums.decide_albums(
            groups,
            index.units,
            rank_units=rank,
            required_kinds=required,
            complete=complete or (lambda _unit: True),
            blocked=blocked,
            per_format_class=auditor.settings.keep_per_format_class,
            unit_lossless=provider.lossless,
        )
        for item in pending:
            _reset(item)
            auditor.apply_album_decision(item, decisions, index.units)
        newly = {
            unit
            for unit, decision in decisions.units.items()
            if not decision.kept
            and any(
                not by_id[group].removable
                for group in decisions.unit_groups(unit)
                if group in by_id
            )
        }
        if newly <= blocked:
            break
        blocked = blocked | frozenset(newly)
        # Only the clusters of the newly blocked albums decide differently: the others are
        # decided again identically, so their groups are not applied again.
        affected = {decisions.units[unit].cluster_id for unit in newly}
        pending = [
            item for item in touched if decisions.groups[item.group_id].cluster_id in affected
        ]
    return AlbumOutcome(decisions=decisions, units=index.units, items=by_id)


def _reset(item: GroupItem) -> None:
    """Undo an earlier album decision before deciding again: the per-track ranks stay."""

    for member in item.members:
        if member.own_copy_of is not None:
            continue
        if member.per_track is not None:
            member.ranked = member.per_track
        member.album_decision = None
        member.because = None
    item.album_units = []


@dataclass(frozen=True, slots=True)
class AlbumContext:
    """The clusters an audit page reads beyond its own to decide its albums."""

    clusters: list[list[CopyRow]]
    complete: Callable[[str], bool]
    truncated: bool
    # 0.8.12: the position in ``clusters`` of each of their files (``albums.path_key``).
    positions: Mapping[str, int] = field(default_factory=dict)

    def positions_of(self, unit: albums.AlbumUnit) -> set[int]:
        """The context clusters holding a file of ``unit``."""

        return {
            position
            for path in unit.paths
            if (position := self.positions.get(albums.path_key(path))) is not None
        }


def album_context(
    page: Sequence[Sequence[CopyRow]],
    clusters: Sequence[Sequence[CopyRow]],
    index: AlbumIndex,
    *,
    limit: int,
) -> AlbumContext:
    """The look-alike clusters that hold the other copies of the whole albums a page touches,
    and theirs, up to ``limit`` clusters; ``complete(unit)``: every file of the album is in a
    cluster read (or in none)."""

    cluster_of: dict[str, int] = {}
    for number, cluster in enumerate(clusters):
        for row in cluster:
            cluster_of[albums.path_key(row.path)] = number
    included: set[int] = set()
    for cluster in page:
        for row in cluster:
            found = cluster_of.get(albums.path_key(row.path))
            if found is not None:
                included.add(found)
    pending: list[str] = sorted(
        {
            touched.unit_id
            for cluster in page
            for row in cluster
            if (touched := index.unit_of(row.path)) is not None
        }
    )
    seen: set[str] = set(pending)
    extra: list[int] = []
    truncated = False
    while pending and not truncated:
        current = pending.pop()
        for path in index.units[current].paths:
            position = cluster_of.get(albums.path_key(path))
            if position is None or position in included:
                continue
            if len(extra) >= limit:
                truncated = True
                break
            included.add(position)
            extra.append(position)
            for row in clusters[position]:
                other = index.unit_of(row.path)
                if other is not None and other.unit_id not in seen:
                    seen.add(other.unit_id)
                    pending.append(other.unit_id)

    def complete(unit: str) -> bool:
        return all(
            (position := cluster_of.get(albums.path_key(path))) is None or position in included
            for path in index.units[unit].paths
        )

    extra.sort()
    selected = [list(clusters[position]) for position in extra]
    return AlbumContext(
        clusters=selected,
        complete=complete,
        truncated=truncated,
        positions={
            albums.path_key(row.path): number
            for number, cluster in enumerate(selected)
            for row in cluster
        },
    )


class _UnitUnion:
    """Whole albums joined by the proven groups that hold copies of both (the album clusters
    ``domain.duplicate_albums.decide_albums`` decides one by one)."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, unit: str) -> str:
        self.parent.setdefault(unit, unit)
        while self.parent[unit] != unit:
            self.parent[unit] = self.parent[self.parent[unit]]
            unit = self.parent[unit]
        return unit

    def union(self, left: str, right: str) -> None:
        a, b = self.find(left), self.find(right)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def group_units(item: GroupItem, index: AlbumIndex) -> list[str]:
    """The whole albums of a group the album rules decide (the groups ``apply_album_rules``
    takes: proven copies, every copy ranked), or none."""

    if item.status != "copies" or any(member.ranked is None for member in item.members):
        return []
    return sorted(
        {
            unit.unit_id
            for member in item.members
            if (unit := index.unit_of(member.row.path)) is not None
        }
    )


def needed_context(
    page_items: Sequence[GroupItem],
    context: AlbumContext,
    index: AlbumIndex,
    compare: Callable[[list[list[CopyRow]]], list[list[GroupItem]]],
) -> tuple[list[GroupItem], int]:
    """0.8.12: compare only the context clusters the page's whole albums are decided with.

    The album rules decide each album cluster (whole albums joined by proven groups) on its own:
    from its albums' facts (every track's, with the integrity verdicts the audit measured while
    comparing that track's own cluster), which of their files a proven group covers, which of
    their groups cannot be removed, and whether every file of them was read
    (``context.complete``, fixed by the context's selection). A page's groups are therefore
    decided exactly as with the whole context once every context cluster holding a file of an
    album in the page's album clusters is compared. ``compare`` (the clusters given, their items
    per cluster, in order) runs round by round on the clusters of the albums the last round's
    groups joined to the page's album clusters, until no album is added. The other context
    clusters (most of the 2,000 or more a large library's page selects) cannot change a page's
    group and are not compared. Returns the compared clusters' items in context order and how
    many clusters were compared.
    """

    union = _UnitUnion()

    def join(items: Iterable[GroupItem]) -> set[str]:
        found: set[str] = set()
        for item in items:
            units = group_units(item, index)
            for unit in units:
                union.find(unit)
            for left, right in pairwise(units):
                union.union(left, right)
            found.update(units)
        return found

    page_units = join(page_items)
    compared: dict[int, list[GroupItem]] = {}
    expanded: set[str] = set()
    while True:
        roots = {union.find(unit) for unit in page_units}
        wanted = {unit for unit in list(union.parent) if union.find(unit) in roots} - expanded
        if not wanted:
            break
        expanded |= wanted
        positions = sorted(
            {
                position
                for unit in wanted
                for position in context.positions_of(index.units[unit])
                if position not in compared
            }
        )
        if not positions:
            continue
        found = compare([context.clusters[position] for position in positions])
        for position, items in zip(positions, found, strict=True):
            compared[position] = items
            join(items)
    items = [item for position in sorted(compared) for item in compared[position]]
    return items, len(compared)


def context_limit(page_size: int) -> int:
    return max(CONTEXT_MINIMUM, CONTEXT_FACTOR * page_size)


def touches_album(item: GroupItem, index: AlbumIndex) -> bool:
    return any(index.unit_of(member.row.path) is not None for member in item.members)


def folder_units(
    tracks: Iterable[albums.AlbumTrack], *, min_tracks: int
) -> dict[str, list[albums.AlbumUnit]]:
    """Whole albums by folder key."""

    found: dict[str, list[albums.AlbumUnit]] = defaultdict(list)
    for unit in albums.whole_album_units(tracks, min_tracks=min_tracks):
        found[albums.folder_key(unit.paths[0])].append(unit)
    return found


def folder_of(path: str) -> str:
    return rules.display_folder(path)


__all__ = [
    "CONTEXT_FACTOR",
    "CONTEXT_MINIMUM",
    "FOLDER_LIMIT",
    "AlbumContext",
    "AlbumFactsProvider",
    "AlbumIndex",
    "AlbumOutcome",
    "album_context",
    "album_track",
    "apply_album_rules",
    "context_limit",
    "folder_of",
    "folder_units",
    "group_units",
    "needed_context",
    "read_folder_tracks",
    "touches_album",
]
