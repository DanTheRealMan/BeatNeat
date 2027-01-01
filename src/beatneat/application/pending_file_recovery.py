"""Protect every path of an interrupted operation until its own journal settles it.

A write asks ``guard_file_paths`` first. It settles a waiting change only when that change names one
of the files it is about to write. Every other waiting change stays for the next start or for Try
again now, so one tag correction never puts another album's songs back.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast
from weakref import WeakKeyDictionary

from beatneat.application import recovery_availability as availability
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
)
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import (
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.filename_rename_repository import FilenameRenameEvent, FilenameRenameEventStore
from beatneat.db.pending_file_recovery import PendingRecovery, pending_recoveries
from beatneat.db.sidecar_settlements import FAMILY as SETTLEMENT
from beatneat.db.sidecar_settlements import SettlementStore

if TYPE_CHECKING:
    from beatneat.application.album_cover_transactions import AlbumCoverTransactions
    from beatneat.application.artist_image_transactions import ArtistFolderImageTransactions
    from beatneat.application.plex_nfo_transactions import PlexNfoTransactions
    from beatneat.db.plex_nfo_repository import PlexNfoEvent
    from beatneat.db.sidecar_settlements import Settlement

_SIDECARS = {
    "album_cover": "album cover",
    "artist_image": "artist image",
    "plex_nfo": "Plex sidecar",
}
_LABELS = {
    "rename": "Rename",
    "file": "tag change",
    "artwork": "cover change",
    SETTLEMENT: "sidecar settlement",
    "bulk": "bulk change",
    **_SIDECARS,
}


def _sidecars(
    factory: SessionFactory, family: str
) -> AlbumCoverTransactions | ArtistFolderImageTransactions | PlexNfoTransactions:
    if family == "album_cover":
        from beatneat.application.album_cover_transactions import AlbumCoverTransactions

        return AlbumCoverTransactions(factory)
    if family == "artist_image":
        from beatneat.application.artist_image_transactions import ArtistFolderImageTransactions

        return ArtistFolderImageTransactions(factory)
    if family == "plex_nfo":
        from beatneat.application.plex_nfo_transactions import PlexNfoTransactions

        return PlexNfoTransactions(factory)
    raise ValueError("Unknown sidecar journal.")


def _label(family: str, *, undo: bool) -> str:
    return f"Undo of a {_LABELS[family]}" if undo else _LABELS[family]


def _group(factory: SessionFactory, pending: PendingRecovery) -> tuple[str, tuple[Path, ...]]:
    from beatneat.application.bulk_file_recovery import bulk_paths

    group = BulkFileTransactionEventStore(factory).load_transaction(pending.operation_id)[-1]
    if group.sequence != pending.event_sequence:
        raise ValueError("The interrupted group changed. Refresh Home.")
    label = "Bulk Undo" if group.transaction_kind == "bulk_file_undo" else "Bulk Apply"
    return label, bulk_paths(group, FileTransactionEventStore(factory), unfinished_only=True)[0]


type _Head = (
    FilenameRenameEvent | FileTransactionEvent | ArtworkTransactionEvent | BulkFileTransactionEvent
)


@dataclass(frozen=True, slots=True)
class WaitingChange:
    """One change that waits: its first song, how many songs it has and the drives it needs."""

    operation_id: str
    label: str
    occurred_at: datetime
    song: str
    songs: int
    volumes: tuple[str, ...]
    can_mark: bool = True
    reason: str = ""  # why it waits and what to do, if more is known than the drives

    @property
    def needs(self) -> str:
        """Example: ``First.mp3 and 11 more songs need D:``."""
        drives = " and ".join(volume.rstrip("\\/") or volume for volume in self.volumes)
        more = self.songs - 1
        if not more:
            return f"{self.song} needs {drives}"
        return f"{self.song} and {more:,} more song{'' if more == 1 else 's'} need {drives}"


def waiting_entries(factory: SessionFactory) -> list[tuple[str, str, datetime]]:
    """Each waiting change's operation, plain name and time."""
    return [(row.operation_id, row.label, row.occurred_at) for row in waiting_changes(factory)]


def waiting_changes(factory: SessionFactory) -> list[WaitingChange]:
    """Read the notices from the journals, never the music drive."""
    from beatneat.application.interrupted_restores import waiting_restores
    from beatneat.application.kodi_playlist_recovery import pending as pending_playlists

    entries = [
        WaitingChange(
            pin.operation_id,
            "Kodi playlist",
            pin.at,
            pin.path.name,
            1,
            (str(pin.path.parent),),
            can_mark=False,
        )
        for pin in pending_playlists(factory)
    ]
    entries += [
        WaitingChange(
            restore.operation_id,
            "restore",
            restore.occurred_at,
            restore.target.name,
            1,
            (restore.target.anchor,),
            can_mark=False,
            reason=restore.reason,
        )
        for restore in waiting_restores(factory)
    ]
    for pending in pending_recoveries(factory):
        op = pending.operation_id
        head: _Head
        if pending.family == "rename":
            head = FilenameRenameEventStore(factory).load_transaction(op)[-1]
        elif pending.family == "file":
            head = FileTransactionEventStore(factory).load_transaction(op)[-1]
        elif pending.family == "artwork":
            head = ArtworkTransactionEventStore(factory).list_events(op)[-1]
        elif pending.family == "bulk":
            head = BulkFileTransactionEventStore(factory).load_transaction(op)[-1]
        elif pending.family in _SIDECARS or pending.family == SETTLEMENT:
            receipt: PlexNfoEvent | Settlement
            if pending.family == SETTLEMENT:
                receipt = SettlementStore(factory).transaction(op)[-1]
            else:
                receipt = _sidecars(factory, pending.family).store.transaction(op)[-1]
            if receipt.sequence == pending.event_sequence:
                at = datetime.fromtimestamp(receipt.occurred_at, UTC)
                label = _label(pending.family, undo=receipt.phase.startswith("UNDO_"))
                try:
                    target = _paths(factory, pending)[0].name
                except (IndexError, KeyError, TypeError, ValueError):
                    target = label
                entries.append(
                    WaitingChange(op, label, at, target, 1, pending.volumes, can_mark=False)
                )
            continue
        else:
            continue
        undo = str(head.transaction_kind).endswith("_undo")
        if pending.family == "bulk":
            label = "Bulk Undo" if undo else "Bulk Apply"
        else:
            label = _label(pending.family, undo=undo)
        if head.sequence == pending.event_sequence:
            try:
                song, songs = _songs(factory, head)
            except (IndexError, KeyError, TypeError, ValueError):
                song, songs = None, 1  # a record that can't be read still has its row on Home
            name = song.name if song else "A song"
            entries.append(WaitingChange(op, label, head.occurred_at, name, songs, pending.volumes))
    return entries


def _songs(factory: SessionFactory, head: _Head) -> tuple[Path | None, int]:
    """The first song of a change and how many it has, as its journal names them."""
    if isinstance(head, FilenameRenameEvent):
        members = json.loads(str(head.payload["plan_document"]))["members"]
        return Path(members[0]["source"]["path"]), len(members)
    if isinstance(head, ArtworkTransactionEvent):
        return Path(str(head.payload["source_path"])), 1
    if isinstance(head, FileTransactionEvent):
        from beatneat.application.file_recovery import recovery_paths

        return recovery_paths(head)[0][0], 1
    from beatneat.application.bulk_file_recovery import first_song

    members = cast(list[object], head.payload["member_operation_ids"])
    return first_song(head, FileTransactionEventStore(factory)), len(members)


def _paths(factory: SessionFactory, pending: PendingRecovery) -> list[Path]:
    op = pending.operation_id
    if pending.family == "rename":
        from beatneat.application.filename_recovery import _moves
        from beatneat.application.filename_rename import _deserialize_plan

        event = FilenameRenameEventStore(factory).load_transaction(op)[-1]
        if event.sequence != pending.event_sequence:
            raise ValueError("The interrupted Rename changed. Try again.")
        plan = _deserialize_plan(str(event.payload.get("plan_document")))
        names = [
            path
            for move in _moves(plan, event)
            for path in (move.old, move.new, move.stage, move.backup, move.held)
        ]
        names.extend(edit.path for edit in plan.playlist_edits)
        return names
    if pending.family == "file":
        from beatneat.application.file_recovery import recovery_paths

        latest = FileTransactionEventStore(factory).load_transaction(op)[-1]
        if latest.sequence != pending.event_sequence:
            raise ValueError("The interrupted tag change advanced. Try again.")
        return list(recovery_paths(latest)[0])
    if pending.family in _SIDECARS:
        sidecars = _sidecars(factory, pending.family)
        receipt = sidecars.store.transaction(op)[-1]
        if receipt.sequence != pending.event_sequence:
            raise ValueError("This sidecar changed. Try again.")
        return sidecars.recovery_paths(receipt)
    if pending.family == SETTLEMENT:
        from beatneat.application.sidecar_settlements import SidecarSettlements

        choice = SettlementStore(factory).transaction(op)[-1]
        if choice.sequence != pending.event_sequence:
            raise ValueError("This sidecar choice changed. Try again.")
        return SidecarSettlements(factory).recovery_paths(choice)
    if pending.family == "artwork":
        from beatneat.application.artwork_recovery import artwork_recovery_paths

        cover = ArtworkTransactionEventStore(factory).list_events(op)[-1]
        if cover.sequence != pending.event_sequence:
            raise ValueError("The interrupted cover change advanced. Try again.")
        return list(artwork_recovery_paths(cover))
    raise ValueError("Unknown recovery journal.")


# The files are as the change left them. Only the library still has to learn about it.
_FILES_DONE: Final = frozenset({"FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"})


def _show(
    factory: SessionFactory,
    pending: PendingRecovery,
    project: Callable[[str], object],
    head: Callable[[], int],
) -> bool:
    """Update the library. While it is locked, the finished change keeps its Try again now."""
    try:
        project(pending.operation_id)
        return True
    except Exception as error:
        if not availability.unavailable(error):
            raise
    availability.defer(
        factory,
        pending.family,
        pending.operation_id,
        head(),
        [Path(volume) for volume in pending.volumes],
    )
    return False


def _settle(factory: SessionFactory, pending: PendingRecovery, deadline: float | None) -> str:
    """Read the current receipt again after the lock. A stale request has no authority."""
    if not pending.volumes or pending not in pending_recoveries(factory):
        raise ValueError("This file operation is no longer waiting. Refresh Home.")
    op = pending.operation_id
    if pending.family == "rename":
        from beatneat.application.filename_playlist_recovery import (
            recover_interrupted_filename_playlists,
        )
        from beatneat.application.folder_rest import FolderRestService

        recover_interrupted_filename_playlists(
            factory, deferred_only=True, only=op, deadline=deadline
        )
        FolderRestService(factory).recover()
        result = str(FilenameRenameEventStore(factory).load_transaction(op)[-1].event_type)
    elif pending.family == "file":
        from beatneat.application.bulk_undo_recovery import in_open_undo
        from beatneat.application.file_projection import FileProjectionService
        from beatneat.application.file_recovery import settle_open_file
        from beatneat.application.folder_rest import FolderRestService

        store = FileTransactionEventStore(factory)
        event = store.load_transaction(op)[-1]
        if event.sequence != pending.event_sequence:
            raise ValueError("The waiting operation changed. Refresh Home.")
        if in_open_undo(event, store):
            raise ValueError("This song belongs to a batch. Choose Try again now for the batch.")
        done = event.event_type in _FILES_DONE
        if not done:
            decision = settle_open_file(event, store, deadline=deadline)
            if decision is None:
                return "waiting"
            done = decision[0] == "RECOVERED_COMMITTED"
        if done and not _show(
            factory,
            pending,
            FileProjectionService(session_factory=factory).project,
            lambda: store.load_transaction(op)[-1].sequence,
        ):
            return "waiting"
        FolderRestService(factory).recover()
        result = str(store.load_transaction(op)[-1].event_type)
    elif pending.family in _SIDECARS:
        sidecars = _sidecars(factory, pending.family)
        receipt = sidecars.store.transaction(op)[-1]
        if receipt.sequence != pending.event_sequence:
            raise ValueError("The waiting operation changed. Refresh Home.")
        result = sidecars.recover_event(receipt, deadline=deadline).phase
    elif pending.family == SETTLEMENT:
        from beatneat.application.sidecar_settlements import SidecarSettlements

        choice = SettlementStore(factory).transaction(op)[-1]
        if choice.sequence != pending.event_sequence:
            raise ValueError("The waiting operation changed. Refresh Home.")
        result = SidecarSettlements(factory).recover_event(choice, deadline=deadline).phase
    elif pending.family == "artwork":
        from beatneat.application.artwork_projection import ArtworkProjectionService
        from beatneat.application.artwork_recovery import settle_open_artwork

        covers = ArtworkTransactionEventStore(factory)
        latest = covers.list_events(op)[-1]
        if latest.sequence != pending.event_sequence:
            raise ValueError("The waiting operation changed. Refresh Home.")
        done = latest.event_type in _FILES_DONE
        if not done:
            settled = settle_open_artwork(latest, covers, deadline=deadline)
            if settled is None:
                return "waiting"
            done = settled[0] == "FILESYSTEM_COMMITTED"
        if done and not _show(
            factory,
            pending,
            ArtworkProjectionService(session_factory=factory).project,
            lambda: covers.list_events(op)[-1].sequence,
        ):
            return "waiting"
        result = str(covers.list_events(op)[-1].event_type)
    elif pending.family == "bulk":
        from beatneat.application.bulk_file_recovery import settle_open_bulk
        from beatneat.application.file_projection import FileProjectionService

        groups = BulkFileTransactionEventStore(factory)
        group = groups.load_transaction(op)[-1]
        if group.sequence != pending.event_sequence or deadline is not None:
            raise ValueError("The interrupted group changed. Refresh Home.")
        return settle_open_bulk(
            group,
            groups,
            FileTransactionEventStore(factory),
            FileProjectionService(session_factory=factory).project,
            retry=True,
        )
    else:
        raise ValueError("Unknown recovery journal.")
    return {
        "COMMITTED": "committed",
        "SETTLED": "committed",
        "ROLLED_BACK": "rolled_back",
        "ABORTED": "rolled_back",
        "UNDONE": "committed",
        "UNDO_ABORTED": "rolled_back",
        "RECOVERED_NOT_PROMOTED": "rolled_back",
        "RECOVERY_REQUIRED": "recovery_required",
    }.get(result, "waiting")


def retry_file_recovery(factory: SessionFactory, operation_id: str) -> dict[str, str]:
    with availability.settling, availability.recovery_run() as run:
        choices = [p for p in pending_recoveries(factory) if p.operation_id == operation_id]
        if not choices:
            from beatneat.application.kodi_playlist_recovery import recover

            if playlist := recover(factory, operation_id):
                return playlist
            from beatneat.application.interrupted_restores import retry_waiting_restore

            if restore := retry_waiting_restore(factory, operation_id):
                return restore
        if len(choices) != 1:
            raise ValueError("Choose one waiting operation from Home.")
        pending = choices[0]
        undo = _transaction_kind(factory, pending).endswith("_undo")
        outcome = _settle(factory, pending, None)
    details = {
        "waiting": _waiting_for(run),
        "committed": (
            f"The {'Undo' if undo else 'change'} had finished. Its Library record is up to date."
        ),
        "rolled_back": _put_back(pending.family, undo=undo),
        "recovery_required": (
            f"Check the interrupted {_label(pending.family, undo=undo)} in Needs attention."
        ),
    }
    return {"operation_id": operation_id, "outcome": outcome, "detail": details[outcome]}


def _transaction_kind(factory: SessionFactory, pending: PendingRecovery) -> str:
    op = pending.operation_id
    if pending.family == "rename":
        return FilenameRenameEventStore(factory).load_transaction(op)[-1].transaction_kind
    if pending.family == "artwork":
        return ArtworkTransactionEventStore(factory).list_events(op)[-1].transaction_kind
    if pending.family == "bulk":
        return BulkFileTransactionEventStore(factory).load_transaction(op)[-1].transaction_kind
    if pending.family == SETTLEMENT:
        phase = SettlementStore(factory).transaction(op)[-1].phase
        return "sidecar_undo" if phase.startswith("UNDO_") else "sidecar_settlement"
    if pending.family in _SIDECARS:
        receipt = _sidecars(factory, pending.family).store.transaction(op)[-1]
        return "sidecar_undo" if receipt.phase.startswith("UNDO_") else "sidecar_write"
    return FileTransactionEventStore(factory).load_transaction(op)[-1].transaction_kind


def _put_back(family: str, *, undo: bool) -> str:
    """What is there now. After an Undo that was taken back, that is not the original."""
    if not undo:
        return "The original is in place. See Activity for any copies kept."
    now = "The new names are in place" if family == "rename" else "The changed version is in place"
    return f"The Undo was not finished. {now}. Choose Undo again if you still want it."


def _waiting_for(run: availability.RecoveryRun) -> str:
    if run.drive_away:
        return "The drive or share did not answer. Reconnect it and try again."
    if run.library_busy:
        return "Another program is using the library. Try again in a moment."
    return (
        "The drive is there, but a file is in use by another program or access to it is denied. "
        "Close that program or allow access, then try again."
    )


type _Protected = tuple[str, frozenset[str]]
# What each waiting change protects. A batch asks before every song, and reading a waiting group's
# journals again each time would cost more than the write.
_protected: WeakKeyDictionary[object, dict[tuple[str, str, int], _Protected]] = WeakKeyDictionary()


def _protects(factory: SessionFactory, work: tuple[PendingRecovery, ...]) -> list[_Protected]:
    """Each open change's plain name and its paths, read once per journal head."""
    from beatneat.application.filename_rename import _path_key

    known = _protected.get(factory.kw["bind"], {})
    current: dict[tuple[str, str, int], _Protected] = {}
    for item in work:
        key = (item.family, item.operation_id, item.event_sequence)
        found = known.get(key)
        if found is None:
            if item.family == "bulk":
                label, names = _group(factory, item)
            else:
                label, names = _LABELS[item.family], tuple(_paths(factory, item))
            found = label, frozenset(_path_key(path) for path in names)
        current[key] = found
    _protected[factory.kw["bind"]] = current
    return list(current.values())


@dataclass(frozen=True, slots=True)
class _Unsettled:
    # None means the startup read failed. Check every open head until the next successful run.
    operations: frozenset[tuple[str, str]] | None
    failures: frozenset[str]


_unsettled: WeakKeyDictionary[object, _Unsettled] = WeakKeyDictionary()


def remember_unsettled_changes(factory: SessionFactory, failed_files: Iterable[str]) -> None:
    """Record what this startup left open, before admitting any new writes.

    Subsequent writes can have open members of their own. They must never run recovery on
    those members or mistake them for an interrupted batch. Keep IDs only and check the
    current journal projection on every write so a retry or a mark lifts the hold immediately.
    """
    engine = factory.kw["bind"]
    failures = frozenset(failed_files)
    _unsettled[engine] = _Unsettled(None, failures)
    operations = frozenset(
        (item.family, item.operation_id) for item in pending_recoveries(factory, include_open=True)
    )
    _unsettled[engine] = _Unsettled(operations, failures)


def _write_barriers(factory: SessionFactory) -> tuple[PendingRecovery, ...]:
    start = _unsettled.get(factory.kw["bind"])
    if start is None or (start.operations == frozenset() and not start.failures):
        return pending_recoveries(factory, include_active_renames=True)
    work = [
        item
        for item in pending_recoveries(factory, include_open=True)
        if item.volumes
        or item.family == "rename"
        or start.operations is None
        or (item.family, item.operation_id) in start.operations
    ]
    # A failed recheck can concern a terminal RECOVERY_REQUIRED outside the open index.
    # A later proven resolution supersedes it. Never make such a recheck a new retry.
    for op in start.failures.difference(
        item.operation_id for item in work if item.family == "file"
    ):
        events = FileTransactionEventStore(factory).load_transaction(op)
        if (
            events
            and events[-1].event_type == "RECOVERY_REQUIRED"
            and events[-1].payload.get("recovery_resolution") is None
        ):
            work.append(PendingRecovery("file", op, events[-1].sequence, ()))
    return tuple(work)


def files_of_waiting_changes(factory: SessionFactory) -> frozenset[str]:
    """The paths of every interrupted change that isn't settled, for a preview. Settles none."""
    work = tuple(i for i in _write_barriers(factory) if not availability.is_running(i.operation_id))
    if not work:
        return frozenset()
    return frozenset().union(*(names for _label, names in _protects(factory, work)))


def open_change_of(factory: SessionFactory, path: Path) -> str | None:
    """0.9.11: the ID of the change (a Rename, a song's Apply, a group of them or an Undo) that
    writes this file and isn't finished, for a preview. Unlike :func:`guard_file_paths` it settles
    nothing."""

    from beatneat.application.filename_rename import _path_key

    work, key = _write_barriers(factory), _path_key(path)
    for item, (_label, names) in zip(work, _protects(factory, work) if work else (), strict=True):
        if key in names:
            return item.operation_id
    return None


def guard_file_paths(
    factory: SessionFactory, paths: Iterable[Path], refusal: type[Exception] = ValueError
) -> None:
    """One indexed read on the normal path. Never settle a live operation."""
    work = _write_barriers(factory)
    if not work:
        return
    from beatneat.application.bulk_file_recovery import settling_group
    from beatneat.application.filename_rename import _path_key

    keys = {_path_key(path) for path in paths}
    affected = [
        (item, label)
        for item, (label, names) in zip(work, _protects(factory, work), strict=True)
        if not names.isdisjoint(keys)
    ]
    # Refuse group conflicts before considering even a single waiting file. Only the
    # exact group's own recovery can pass through to its individual restores.
    current = settling_group.get()
    for item, label in affected:
        if item.family == "bulk" and item.operation_id == current:
            continue
        if not item.volumes and item.family != "rename":
            raise refusal(
                f"An interrupted {label} of this file is still open. "
                "Restart BeatNeat or the background server to check it again."
            )
        if item.family == "bulk":
            raise refusal(
                f"An interrupted {label} of these songs is waiting. Choose Try again now."
            )
    deadline = time.monotonic() + 2.0
    for item, label in affected:
        if item.family == "bulk":
            continue
        if current is not None:
            raise availability.RecoveryUnavailable
        if not item.volumes and availability.is_running(item.operation_id):
            raise refusal("A Rename of this song is still in progress.")
        result = "waiting"
        if availability.settling.acquire(timeout=max(0, deadline - time.monotonic())):
            try:
                if not item.volumes:
                    # Interrupted in this session. Home offers Try again now from here on.
                    availability.defer(
                        factory,
                        item.family,
                        item.operation_id,
                        item.event_sequence,
                        _paths(factory, item),
                    )
                waiting = _waiting(factory, item)
                if waiting is None:
                    continue  # settled while this write waited for its turn
                if time.monotonic() < deadline:
                    result = _settle(factory, waiting, deadline)
            finally:
                availability.settling.release()
        if result == "recovery_required":
            raise refusal(f"Check the interrupted {label} of this song in Needs attention.")
        if result == "waiting":
            raise refusal(
                f"An interrupted {label} of this song is waiting. Choose Try again now on Home."
            )


def _waiting(factory: SessionFactory, item: PendingRecovery) -> PendingRecovery | None:
    """The change as it waits now, or None when it no longer does."""
    return next(
        (
            row
            for row in pending_recoveries(factory, include_active_renames=True)
            if (row.family, row.operation_id) == (item.family, item.operation_id)
        ),
        None,
    )
