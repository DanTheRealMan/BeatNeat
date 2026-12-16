"""Read-only audit of the whole albums past duplicate removals broke (0.7.66).

``library.duplicates.albums.audit``: before 0.7.66 the duplicate-copies removal kept each track's
best copy, so a whole album could lose a track to a better loose copy, or two whole copies of an
album could each lose some tracks to the other (a ledger audit of 15,079 removed copies found
2,264 removals that broke 260 whole albums: 161 lost to a better loose track, 2,103 to a copy in
another whole copy of the same album).

For every journaled removal of a duplicates run (``library_delete`` events whose details name a
``duplicate_run_id``), the folder is reconstructed as it was before the removals: its files the
inventory lists now (current ones, and removed ones whose records stay ``unavailable``) that are
current or that a duplicates run removed. Whole albums are found in it with the album rules
(``domain/duplicate_albums``); a removal broke its album when every file at its track's position
was removed. For each such album the audit lists the removed copies (with the operation id
``duplicates.restore`` restores, and whether it is back), the copy each was removed for and
whether that copy was loose or in a whole album (as its folder was before), and whether the album
is whole again now. Nothing is written but an optional JSON Lines report.

0.7.67: an album the removals took whole is not broken. Since 0.7.66 the album rule (rule 2,
setting "Retain full albums", ``duplicate_copies_keep_whole_albums``) removes a losing whole album
whole, in favour of the kept album: the first album-aware run was reported with dozens of
albums ``broken`` although each had every track missing on purpose. Each album now
has a ``removal_outcome``, what the removals did to it:

- ``removed_whole``: they took every one of its positions, each removal either decided by the
  album rule as a whole-album removal (journaled ``duplicate_album_decision``
  ``album_removed_whole``) or made for a copy in a whole album (``kept_kind`` ``album_same`` /
  ``album_other``; per-track removals that happened to take every track for a whole album);
- ``broken``: some positions remained (the 0.7.61-0.7.63 per-track splits), or a track went to a
  loose copy or to a copy the inventory no longer lists.

and a ``status``, what it is now: ``whole_again`` (no position missing), ``removed_whole`` (removed
whole and every position still missing: intended, never counted as broken) or ``broken`` (a real
break, including an album removed whole and then only partly restored).

0.7.68: each position is judged by its latest removal. On 0.7.67 a real library listed several
albums ``broken`` over all runs (such as The Police's "Synchronicity"): the 0.7.66 album rule
had removed each whole for a kept whole album, but every track's history also held a 0.7.63
per-track removal for a loose copy, restored
before the album rule removed the track again. A removal of a file that a later duplicates removal
removed again is ``superseded`` (read from the whole journal, also when ``run_ids`` names only the
earlier runs: the later removal is then listed too); only each file's latest removal decides the
outcome and is counted. Superseded removals stay listed, flagged, never restorable.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.duplicate_albums import read_folder_tracks
from beatneat.db.duplicate_recovery_repository import payload_path
from beatneat.db.models import DuplicateRecoveryEventModel
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules

MAX_LIMIT: Final = 1_000
DEFAULT_LIMIT: Final = 200
_GONE: Final = frozenset({"unavailable", "error"})
KEPT_KINDS: Final = ("loose", "album_same", "album_other", "unknown")
KEPT_KIND_LABELS: Final[Mapping[str, str]] = {
    "loose": "a loose copy (not in a whole album)",
    "album_same": "a copy in another whole copy of the same album",
    "album_other": "a copy in another whole album",
    "unknown": "a copy the inventory no longer lists",
}
# 0.7.67: what the removals did to an album, and what it is now.
OUTCOMES: Final = ("broken", "removed_whole")
STATUSES: Final = ("broken", "removed_whole", "whole_again")
STATUS_LABELS: Final[Mapping[str, str]] = {
    "broken": "broken: some tracks are missing while others remain, or tracks were removed for "
    "loose copies",
    "removed_whole": "removed whole: every track was removed for a copy in a kept whole album "
    "(intended, not broken)",
    "whole_again": "whole again: every removed track is back",
}
# The journaled album decision of a copy rule 2 removed with its whole album (0.7.66).
ALBUM_REMOVED_WHOLE: Final = "album_removed_whole"
_IN_A_WHOLE_ALBUM: Final = frozenset({"album_same", "album_other"})


@dataclass(frozen=True, slots=True)
class Removal:
    """One journaled removal of a duplicates run."""

    operation_id: str
    run_id: str
    group_id: str | None
    path: str
    kept_path: str | None
    destination: str | None
    recovery_path: str | None
    occurred_at: str
    album_decision: str | None = None
    album_rule: str | None = None


def removal_outcome(
    *, positions: int, positions_removed: int, removals: Sequence[Mapping[str, Any]]
) -> str:
    """What the removals did to a whole album of ``positions`` tracks.

    ``removed_whole`` when they took every position and each removal was either the album rule's
    whole-album removal or made for a copy in a whole album; ``broken`` when some positions
    remained, or a track went to a loose copy or to a copy the inventory no longer lists.
    """

    if positions_removed < positions or not removals:
        return "broken"
    if all(
        entry.get("album_decision") == ALBUM_REMOVED_WHOLE
        or entry.get("kept_kind") in _IN_A_WHOLE_ALBUM
        for entry in removals
    ):
        return "removed_whole"
    return "broken"


def album_status(*, outcome: str, positions: int, positions_missing_now: int) -> str:
    """What a whole album the removals touched is now: ``whole_again`` with no position missing,
    ``removed_whole`` when it was removed whole and every position is still missing, otherwise
    ``broken`` (some positions missing while others are present, or a real break)."""

    if positions_missing_now == 0:
        return "whole_again"
    if outcome == "removed_whole" and positions_missing_now >= positions:
        return "removed_whole"
    return "broken"


@dataclass(slots=True)
class _Folder:
    tracks: list[albums.AlbumTrack] = field(default_factory=list)
    current: set[str] = field(default_factory=set)
    units: list[albums.AlbumUnit] = field(default_factory=list)


def _validated_runs(run_ids: Sequence[str] | None) -> list[str] | None:
    if run_ids is None:
        return None
    runs = list(dict.fromkeys(str(value).strip() for value in run_ids))
    if not runs or len(runs) > 256:
        raise ValueError("run_ids names 1-256 duplicates removal runs.")
    for run in runs:
        if len(run) != 32 or any(character not in "0123456789abcdef" for character in run):
            raise ValueError("Each run_id is a duplicates removal's 32-hex run_id.")
    return runs


def journaled_removals(
    session_factory: sessionmaker[Session], *, run_ids: Sequence[str] | None = None
) -> list[Removal]:
    """Every completed removal of a duplicates run (oldest first)."""

    statement = (
        select(
            DuplicateRecoveryEventModel.operation_id,
            DuplicateRecoveryEventModel.payload_document,
            DuplicateRecoveryEventModel.occurred_at,
        )
        .where(
            DuplicateRecoveryEventModel.transaction_kind == "library_delete",
            DuplicateRecoveryEventModel.event_type == "COMPLETED",
            payload_path("$.details.duplicate_run_id").is_not(None),
        )
        .order_by(DuplicateRecoveryEventModel.sequence)
    )
    wanted = None if run_ids is None else set(run_ids)
    found: list[Removal] = []
    with session_factory() as session:
        for operation_id, document, occurred_at in session.execute(statement):
            try:
                payload = json.loads(str(document))
            except ValueError:
                continue
            details = payload.get("details") if isinstance(payload, dict) else None
            if not isinstance(details, dict):
                continue
            run = str(details.get("duplicate_run_id") or "")
            if not run or (wanted is not None and run not in wanted):
                continue
            path = details.get("path") or payload.get("source_path")
            if not path:
                continue
            found.append(
                Removal(
                    operation_id=str(operation_id),
                    run_id=run,
                    group_id=_text(details.get("duplicate_group_id")),
                    path=str(path),
                    kept_path=_text(details.get("duplicate_kept_path")),
                    destination=_text(details.get("destination")),
                    recovery_path=_text(details.get("recovery_path")),
                    occurred_at=_iso(occurred_at),
                    album_decision=_text(details.get("duplicate_album_decision")),
                    album_rule=_text(details.get("duplicate_album_rule")),
                )
            )
    return found


def restored_operations(session_factory: sessionmaker[Session]) -> set[str]:
    """The removals a managed-recovery restore brought back (``duplicates.restore``)."""

    statement = select(DuplicateRecoveryEventModel.payload_document).where(
        DuplicateRecoveryEventModel.transaction_kind == "duplicate_restore",
        DuplicateRecoveryEventModel.event_type == "COMPLETED",
    )
    found: set[str] = set()
    with session_factory() as session:
        for (document,) in session.execute(statement):
            try:
                payload = json.loads(str(document))
            except ValueError:
                continue
            details = payload.get("details") if isinstance(payload, dict) else None
            if isinstance(details, dict) and details.get("parent_operation_id"):
                found.add(str(details["parent_operation_id"]))
    return found


def _text(value: object) -> str | None:
    return None if value is None or value == "" else str(value)


def _iso(value: object) -> str:
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=UTC)
        return moment.isoformat()
    return str(value)


class BrokenAlbumsAudit:
    """Reconstruct the folders past duplicate removals touched and find the broken albums."""

    def __init__(self, session_factory: sessionmaker[Session], *, min_tracks: int) -> None:
        self._session_factory = session_factory
        self._min_tracks = min_tracks
        self._folders: dict[str, _Folder] = {}
        self._removed: set[str] = set()

    def _folder(self, path: str) -> _Folder:
        key = albums.folder_key(path)
        found = self._folders.get(key)
        if found is not None:
            return found
        folder = _Folder()
        for track, status in read_folder_tracks(self._session_factory, path, statuses="any"):
            path_key = albums.path_key(track.path)
            if status not in _GONE:
                folder.current.add(path_key)
            # The folder before the removals: its current files and every file a duplicates
            # run removed from it (another unavailable file had left before).
            if status not in _GONE or path_key in self._removed:
                folder.tracks.append(track)
        folder.units = albums.whole_album_units(folder.tracks, min_tracks=self._min_tracks)
        self._folders[key] = folder
        return folder

    def _unit_of(self, path: str) -> albums.AlbumUnit | None:
        return next(
            (unit for unit in self._folder(path).units if unit.position(path) is not None),
            None,
        )

    def run(
        self,
        removals: Sequence[Removal],
        restored: set[str],
        *,
        journal: Sequence[Removal] | None = None,
    ) -> dict[str, Any]:
        """Audit the albums ``removals`` touched; ``journal`` (oldest first, default
        ``removals``) is every journaled removal, of which each file's latest decides (0.7.68)."""

        latest: dict[str, Removal] = {}
        for removal in journal if journal is not None else removals:
            latest[albums.path_key(removal.path)] = removal
        selected = {removal.operation_id for removal in removals}
        self._removed = {albums.path_key(removal.path) for removal in removals}
        by_unit: dict[str, list[Removal]] = defaultdict(list)
        units: dict[str, albums.AlbumUnit] = {}
        not_in_album = 0
        not_in_inventory = 0
        for removal in removals:
            folder = self._folder(removal.path)
            if not any(
                albums.path_key(track.path) == albums.path_key(removal.path)
                for track in folder.tracks
            ):
                not_in_inventory += 1
                continue
            unit = self._unit_of(removal.path)
            if unit is None:
                not_in_album += 1
                continue
            units[unit.unit_id] = unit
            by_unit[unit.unit_id].append(removal)
        items: list[dict[str, Any]] = []
        for unit_id, unit_removals in by_unit.items():
            unit = units[unit_id]
            folder = self._folder(unit.paths[0])
            files_at: dict[tuple[int, int], list[str]] = defaultdict(list)
            for path in unit.paths:
                files_at[cast(tuple[int, int], unit.position(path))].append(albums.path_key(path))
            broken_positions = sorted(
                position
                for position, keys in files_at.items()
                if all(key in self._removed for key in keys)
            )
            if not broken_positions:
                continue
            # 0.7.68: a position's latest removal decides, also one of a run not selected.
            listed = {removal.operation_id for removal in unit_removals}
            for position in broken_positions:
                for key in files_at[position]:
                    last = latest.get(key)
                    if last is not None and last.operation_id not in listed:
                        unit_removals.append(last)
                        listed.add(last.operation_id)
            entries: list[dict[str, Any]] = []
            for removal in sorted(unit_removals, key=lambda item: (item.occurred_at, item.path)):
                position = cast(tuple[int, int], unit.position(removal.path))
                if position not in broken_positions:
                    continue
                kind, kept_unit = self._kept_kind(removal, unit)
                key = albums.path_key(removal.path)
                present = key in self._folder(removal.path).current
                is_restored = removal.operation_id in restored
                newest = latest.get(key, removal)
                superseded = newest.operation_id != removal.operation_id
                entries.append(
                    {
                        "path": removal.path,
                        "position": {"disc": position[0], "track": position[1]},
                        "run_id": removal.run_id,
                        "operation_id": removal.operation_id,
                        "group_id": removal.group_id,
                        "removed_at": removal.occurred_at,
                        "destination": removal.destination,
                        "recovery_path": removal.recovery_path,
                        "restored": is_restored,
                        "present_now": present,
                        # A superseded removal is never restored: the latest one is.
                        "restorable": removal.destination == "managed_recovery"
                        and not is_restored
                        and not present
                        and not superseded,
                        "restore": {
                            "operation": "duplicates.restore",
                            "operation_id": removal.operation_id,
                        },
                        "kept_path": removal.kept_path,
                        "kept_kind": kind,
                        "kept_kind_label": KEPT_KIND_LABELS[kind],
                        "kept_album": None if kept_unit is None else kept_unit.document(),
                        # 0.7.67: as journaled (null before 0.7.66 or with the rule off).
                        "album_rule": removal.album_rule,
                        "album_decision": removal.album_decision,
                        # 0.7.68: a later duplicates removal removed the file again.
                        "superseded": superseded,
                        "superseded_by": None
                        if not superseded
                        else {
                            "operation_id": newest.operation_id,
                            "run_id": newest.run_id,
                            "removed_at": newest.occurred_at,
                        },
                        "outside_selected_runs": removal.operation_id not in selected,
                    }
                )
            missing_now = [
                list(position)
                for position, keys in files_at.items()
                if not any(key in folder.current for key in keys)
            ]
            current = [entry for entry in entries if not entry["superseded"]]
            outcome = removal_outcome(
                positions=len(files_at), positions_removed=len(broken_positions), removals=current
            )
            status = album_status(
                outcome=outcome, positions=len(files_at), positions_missing_now=len(missing_now)
            )
            items.append(
                {
                    **unit.document(),
                    "positions_broken": [list(position) for position in broken_positions],
                    "positions_missing_now": sorted(missing_now),
                    "status": status,
                    "status_label": STATUS_LABELS[status],
                    "removal_outcome": outcome,
                    "removed_by_album_rule": bool(current)
                    and all(entry["album_decision"] == ALBUM_REMOVED_WHOLE for entry in current),
                    "removals": entries,
                    # 0.7.68: each file's latest removal; the superseded ones apart.
                    "removal_count": len(current),
                    "superseded_removal_count": len(entries) - len(current),
                    "runs": sorted({entry["run_id"] for entry in entries}),
                    "kept_kinds": _kept_kinds(current),
                }
            )
        items.sort(key=lambda item: (str(item["folder"]).casefold(), str(item["album"])))
        # An album a removal broke: its removals left it broken, or it is broken now (an album
        # removed whole and then partly restored). One removed whole is never counted as broken.
        broken = [
            item
            for item in items
            if item["removal_outcome"] == "broken" or item["status"] == "broken"
        ]
        breaking = [entry for item in broken for entry in _current(item)]
        statuses = {
            status: sum(1 for item in items if item["status"] == status) for status in STATUSES
        }
        return {
            "items": items,
            "summary": {
                "removals_scanned": len(removals),
                "runs_scanned": len({removal.run_id for removal in removals}),
                "albums_listed": len(items),
                "albums_broken": len(broken),
                "removals_breaking": len(breaking),
                "by_kept_kind": {**dict.fromkeys(KEPT_KINDS, 0), **_kept_kinds(breaking)},
                "albums_whole_again": statuses["whole_again"],
                "albums_still_broken": statuses["broken"],
                "albums_removed_whole": statuses["removed_whole"],
                "removals_removing_whole": sum(
                    item["removal_count"]
                    for item in items
                    if item["removal_outcome"] == "removed_whole"
                ),
                "removals_still_out": sum(
                    1
                    for item in items
                    if item["status"] == "broken"
                    for entry in _current(item)
                    if not entry["present_now"]
                ),
                "removals_superseded": sum(item["superseded_removal_count"] for item in items),
                "removals_not_in_a_whole_album": not_in_album,
                "removals_without_inventory_record": not_in_inventory,
            },
        }

    def _kept_kind(
        self, removal: Removal, unit: albums.AlbumUnit
    ) -> tuple[str, albums.AlbumUnit | None]:
        if not removal.kept_path:
            return "unknown", None
        folder = self._folder(removal.kept_path)
        if not any(
            albums.path_key(track.path) == albums.path_key(removal.kept_path)
            for track in folder.tracks
        ):
            return "unknown", None
        kept_unit = self._unit_of(removal.kept_path)
        if kept_unit is None:
            return "loose", None
        same = _album_identity(kept_unit) == _album_identity(unit)
        return ("album_same" if same else "album_other"), kept_unit


def _current(item: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """An album's latest removals (0.7.68: a superseded removal no longer counts)."""

    return [entry for entry in item["removals"] if not entry.get("superseded")]


def _album_identity(unit: albums.AlbumUnit) -> tuple[str, str]:
    return rules.title_key(unit.album), rules.artist_key(unit.album_artist)


def _kept_kinds(entries: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    found = {str(entry["kept_kind"]) for entry in entries}
    return {
        kind: sum(1 for entry in entries if entry["kept_kind"] == kind) for kind in sorted(found)
    }


def audit_broken_albums(
    session_factory: sessionmaker[Session],
    *,
    min_tracks: int,
    run_ids: Sequence[str] | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    report_directory: Path | None = None,
) -> dict[str, Any]:
    """The whole albums past duplicate removals broke (read-only; a page, or every album
    written to a JSON Lines report in ``report_directory``)."""

    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise ValueError(f"A broken-albums audit page holds 1-{MAX_LIMIT} albums.")
    runs = _validated_runs(run_ids)
    # 0.7.68: the whole journal, so each file's latest removal decides whatever runs are named.
    journal = journaled_removals(session_factory)
    wanted = None if runs is None else set(runs)
    removals = [removal for removal in journal if wanted is None or removal.run_id in wanted]
    result = BrokenAlbumsAudit(session_factory, min_tracks=min_tracks).run(
        removals, restored_operations(session_factory), journal=journal
    )
    items = cast(list[dict[str, Any]], result["items"])
    report: dict[str, Any] | None = None
    if report_directory is not None:
        report = _write_report(report_directory, items, result["summary"], runs, min_tracks)
    page = items[offset : offset + limit]
    next_offset = offset + len(page)
    return {
        "items": [] if report is not None else page,
        "count": 0 if report is not None else len(page),
        "matching": len(items),
        "offset": offset,
        "limit": limit,
        "next_offset": None if report is not None or next_offset >= len(items) else next_offset,
        "run_ids": runs,
        "summary": result["summary"],
        "min_tracks": min_tracks,
        "kept_kind_labels": dict(KEPT_KIND_LABELS),
        "status_labels": dict(STATUS_LABELS),
        "report": report,
        "read_only": True,
        # A restore is suggested for a real break only; an album removed whole stays restorable
        # (each removal's operation_id) but is not one.
        "next_action": "duplicates.restore"
        if any(
            entry["restorable"]
            for item in items
            if item["status"] == "broken"
            for entry in item["removals"]
        )
        else None,
    }


def _write_report(
    directory: Path,
    items: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
    runs: Sequence[str] | None,
    min_tracks: int,
) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"duplicate-albums-broken-{stamp}-{uuid4().hex[:8]}.jsonl"
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(
            json.dumps({"kind": "header", "run_ids": runs, "min_tracks": min_tracks}) + "\n"
        )
        for item in items:
            stream.write(json.dumps({"kind": "album", **item}, ensure_ascii=False) + "\n")
        stream.write(json.dumps({"kind": "summary", "summary": dict(summary)}) + "\n")
    return {"path": str(path), "format": "jsonl", "albums_written": len(items)}


__all__ = [
    "ALBUM_REMOVED_WHOLE",
    "DEFAULT_LIMIT",
    "KEPT_KINDS",
    "KEPT_KIND_LABELS",
    "MAX_LIMIT",
    "OUTCOMES",
    "STATUSES",
    "STATUS_LABELS",
    "BrokenAlbumsAudit",
    "Removal",
    "album_status",
    "audit_broken_albums",
    "journaled_removals",
    "removal_outcome",
    "restored_operations",
]
