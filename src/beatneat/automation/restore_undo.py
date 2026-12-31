"""0.9.10: Undo for a restore from a backup copy (``library.recovery.restore.undo``).

A restore (*Tools > Compare with backup copies*, ``library.recovery.restore.execute``) puts removed
songs back from the recovery folder. It also puts their playlist lines back and takes back the
ratings, plays, tags and rating frames the kept copies had received for them. This Undo returns
all of it to the state before the restore:

* each song goes back to the recovery folder through the ordinary Library removal
  (``library_delete``: durable intent, verified copy, then the move). The new removal names the
  restore it undoes (``duplicate_undo_of_restore``) and can itself be restored;
* its playlist lines point to the kept copy again, in the same journaled transaction;
* the kept copy gets back exactly what this restore took from it, before the song leaves.

**The run.** Every restore of one run names the run (``recovery_restore_run_id``; also in
``batch_operation_id``, which is indexed). The Undo of a rating carry names it too, and the Undo of
a tag write has an id made from it (``carry_undo_id``), so the journals prove what the run did.
A restore made before this record existed has no Undo. No migration is needed: these are details
of events the journals already hold.

**Safety.** Nothing is guessed. A song is refused, with a plain reason, when it changed (every byte
is compared), when it was removed or restored again later, when its kept copy is gone or can't be
proven to be the recording its removal kept (``restore_undo_proof``), or when the kept copy cannot
get back exactly what it lost. A rating or plays the song got in Plex since the restore go to the
kept copy too (``restore_undo_plex``). Songs that share a rating or tag carry are undone together or
not at all. The confirmation binds the restore, the files, the kept copies, the playlist changes and
what is given back; every recorded attempt changes it.

**When a step fails** (``restore_undo_run``). What a kept copy was given is taken away again only
while every song of its unit is still at its path. A song that left with an unfinished record keeps
everything as it is: the next start finishes the move from the journal.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from operator import itemgetter
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.orm import Session, aliased

from beatneat.application.batch_planning import plan_digest
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.companion_removal import CompanionRemoval
from beatneat.application.duplicate_recycle import same_physical_file
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationReceipt,
    capture_file_identity,
    receipt_from_event,
)
from beatneat.application.mutation_plan import PathIdentity, SourceIdentity
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.playlists_left import PLAYLISTS_LEFT, playlists_left_text
from beatneat.application.removal_playlists import PlaylistRemovalPlan, preview_playlist_removal
from beatneat.application.write_readiness import record_integrity, write_refusal
from beatneat.automation.rename_user_data import (
    REMOVAL_KEY,
    UNDO_STATES,
    restored_entries,
    still_waiting,
)
from beatneat.automation.restore_undo_plex import (
    SINCE_PREFIX,
    KeptItem,
    PlexNow,
    SinceRestore,
    Step,
    add_since,
    everything,
    give_again,
    given_since,
    same_item,
    still_given,
    without,
    without_own,
)
from beatneat.automation.restore_undo_proof import (
    FileIdentity,
    KeptCopyProof,
    KeptLink,
)
from beatneat.automation.returned_copies import left_out_carries
from beatneat.db.duplicate_recovery_repository import payload_path
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import DuplicateRecoveryEventModel
from beatneat.db.plex_repair_journal import (
    USER_DATA_CARRY_SPEC,
    JournalEntry,
    RepairJournal,
    validate_hex_id,
)
from beatneat.db.repositories import InventoryRecord, InventoryRepository, RootRepository
from beatneat.db.repositories import normalize_path as _key
from beatneat.domain.plex_user_data import PlexCarryPlan, PlexUserData, with_waiting

if TYPE_CHECKING:
    from beatneat.automation.duplicate_copy_operations import CarryPlan
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

PREVIEW_OPERATION: Final = "library.recovery.restore.undo.preview"
EXECUTE_OPERATION: Final = "library.recovery.restore.undo.execute"
RUN_KEY: Final = "recovery_restore_run_id"
UNDO_KEY: Final = "duplicate_undo_of_restore"
# On a restore by which an Undo put a song back itself: the restore it goes on undoing.
PUT_BACK_KEY: Final = "restore_undo_put_back"
ACTIVITY_TOOL: Final = "Compare with backup copies"
UNDO_NOTE: Final = (
    "Undo moves the restored songs back to the recovery folder and returns playlists, ratings and "
    "Plex to what they were before the restore. A song that changed since stays."
)

_CARRY_KEYS: Final = ("duplicate_carry_operation_id", "duplicate_user_data_carry_id")
# In a rating carry's record: the write of the reviewed tags that holds its rating frames.
_MERGED_WRITE: Final = "metadata_carry_operation_id"
# How an earlier attempt to give a carry back can stand and leave it free to be given.
_ENDED: Final = frozenset({"STARTED", "UNDONE", "FAILED"})
# The state an earlier attempt's carry really has when Plex no longer holds what it gave.
_TAKEN_BACK: Final = {"gone": "UNDONE", "part": "UNDO_FAILED", "unreadable": "UNREADABLE"}
# Songs in one Library removal, and paths in one journal query.
_REMOVAL_LIMIT: Final = 256
_QUERY_CHUNK: Final = 400
# The newest restores the preview looks through when no run is named.
_NEWEST_RESTORES: Final = 500
_WRITTEN: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
_NOT_WRITTEN: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})

REFUSALS: Final[Mapping[str, str]] = {
    "already_undone": "The restore of this file was already undone.",
    "removed_or_restored_later": (
        "This file was removed or restored again after this restore. It stays as it is."
    ),
    "missing": "The file is no longer where the restore put it.",
    "restore_unfinished": (
        "The restore of this file broke off. Open it in Activity and choose Try again now. Then "
        "Undo can take it back."
    ),
    "move_unfinished": (
        "An earlier Undo moved this file, but BeatNeat has not finished its record. It finishes at "
        "the next start. Restart BeatNeat, or the background server when the server does the "
        "writing. Then look again."
    ),
    "changed": "The file changed since the restore. It stays in the Library.",
    "unreadable": "The file can't be read now. Nothing was changed. Try again later.",
    "record_not_current": (
        "BeatNeat's record of this file isn't current. Rescan its folder, then try again."
    ),
    "no_removal_record": "The removal behind this restore has no complete record.",
    "kept_copy_missing": (
        "The copy that was kept instead is no longer in the Library. This song would leave the "
        "Library without another copy, so it stays."
    ),
    "kept_copy_not_current": (
        "BeatNeat's record of the kept copy isn't current. Rescan its folder, then try again."
    ),
    "kept_copy_other_recording": (
        "The kept copy's audio isn't the recording the removal kept. This song may be your only "
        "good copy, so it stays."
    ),
    "kept_copy_not_proven": (
        "BeatNeat can't read the kept copy's audio or can't prove it is the same recording. The "
        "song stays."
    ),
    "kept_copy_is_same_file": (
        "The kept copy's name opens this same file. Undo would leave no copy, so it stays."
    ),
    "playlist_updates_off": (
        "The restore also changed playlists, but playlist updates are off in Settings. Turn them "
        "on, then try again."
    ),
    "changed_by_later_undo": (
        "The kept copy's ratings or tags were changed by a later restore or Undo. BeatNeat "
        "can't tell what to give back, so the song stays."
    ),
    "carry_unfinished": (
        "The restore could not take back all ratings or tags from the kept copy, or an earlier "
        "Undo stopped while giving them back. The song stays."
    ),
    "kept_copy_changed": (
        "The kept copy changed since the restore. The tags the restore took from it can't be "
        "given back exactly, so the song stays."
    ),
    "kept_copy_not_writable": (
        "The kept copy can't be written now, so the tags the restore took from it can't be given "
        "back. The song stays."
    ),
    "plex_not_readable": (
        "Plex can't be read now, so ratings and plays can't be given back. The song stays. Try "
        "again when Plex answers."
    ),
    "plex_not_checked": (
        "Plex can't be read now, so BeatNeat can't see whether this song got a rating or plays "
        "since the restore. The song stays. Try again when Plex answers, or choose Carry what can "
        "be carried in Duplicate copies: user data."
    ),
    "plex_data_stays": (
        "Plex holds a rating, plays or tags of this song that can't go to the kept copy. The song "
        "stays. To undo it without them, choose Carry what can be carried in Duplicate copies: "
        "user data."
    ),
    "belongs_together": (
        "This song shares ratings or tags with another restored song that must stay. They are "
        "undone together or not at all."
    ),
    "companion_in_use": "This companion file still belongs to a song that stays.",
}
UNKNOWN_RUN: Final = (
    "This restore can't be undone. It was made before BeatNeat kept the record its Undo needs, or "
    "its id is wrong. Nothing was changed."
)
CHANGED_SINCE_PREVIEW: Final = (
    "The files, playlists or settings changed since the preview, or this confirmation was used. "
    "Nothing was changed. Preview the Undo again."
)
NOTHING_TO_UNDO: Final = "Nothing of this restore can be undone now. Preview the Undo again."
STOPPED: Final = "The preview was stopped. Nothing was changed."
NO_RECOVERY_FOLDER: Final = "Choose a recovery folder in Safety settings before this Undo."


def restore_run_context(run_id: str) -> dict[str, object]:
    """The details every restore of run ``run_id`` keeps in the journal."""

    return {"batch_operation_id": run_id, RUN_KEY: run_id}


def carry_undo_id(run_id: str, operation_id: str) -> str:
    """The journal id of the Undo by which restore run ``run_id`` takes tag write
    ``operation_id`` back: the same two ids always give it, so the journal proves it."""

    return hashlib.sha256(f"restore:{run_id}:{operation_id}".encode()).hexdigest()[:32]


def give_back_run_id(run_id: str) -> str:
    """The run id of the rating carries an Undo of restore run ``run_id`` gives back."""

    return hashlib.sha256(f"restore-undo:{run_id}".encode()).hexdigest()[:32]


def restore_undo_document(run_id: str, available: bool) -> dict[str, Any]:
    """What a restore's result says about its own Undo."""

    return {
        "available": available,
        "operation": EXECUTE_OPERATION,
        "preview_operation": PREVIEW_OPERATION,
        "restore_run_id": run_id,
        "note": UNDO_NOTE,
    }


@dataclass(slots=True)
class _File:
    """One restored file of the run: a song or a companion file."""

    restore_id: str
    removal_id: str
    path: Path
    sequence: int
    restored_at: datetime
    details: dict[str, Any]
    companion: bool = False
    code: str | None = None
    message: str | None = None
    identity: PathIdentity | None = None
    kept: Path | None = None
    # The restored songs between it and its kept copy (each was the kept copy of the one before).
    between: list[_File] = field(default_factory=list)
    # The carries the new removal names: the journal key and the carry's id now.
    carries: dict[str, str] = field(default_factory=dict)
    # The carry that gives only its newer Plex data, and another song's carry that takes them too.
    since_carry: str | None = None
    joined: set[str] = field(default_factory=set)
    # What its own Plex item holds, for the new removal's record, and what it still waits for.
    plex_now: PlexUserData | None = None
    waiting: PlexUserData | None = None

    @property
    def undoable(self) -> bool:
        return self.code is None

    def link(self, name: str) -> str | None:
        """The carry its removal names under ``name``."""

        return _text(self.details.get(name))

    def links(self) -> set[str]:
        """The tag write and the rating carries that go with it."""

        found = (*(self.link(name) for name in _CARRY_KEYS), self.since_carry)
        return {value for value in found if value is not None} | self.joined

    def holds(self) -> PlexUserData | None:
        """What Plex knows of the song as it leaves, with what it did not get back yet."""

        if self.plex_now is None or self.waiting is None:
            return self.plex_now
        return with_waiting(self.plex_now, self.waiting)

    def refuse(self, code: str, message: str | None = None) -> None:
        if self.code is None:
            self.code = code
            self.message = message or REFUSALS[code]

    def document(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "path": str(self.path),
            "restore_operation_id": self.restore_id,
            "removal_operation_id": self.removal_id,
        }
        if self.companion:
            entry["artifact"] = "companion_file"
        if self.identity is not None and self.undoable:
            entry["size_bytes"] = self.identity.size_bytes
        if self.undoable:
            entry["kept_path"] = None if self.kept is None else str(self.kept)
        else:
            entry.update(code=self.code, message=self.message)
        return entry


@dataclass(slots=True)
class _TagGift:
    """One journaled write of a kept copy that the restore took back, to be written again."""

    operation_id: str
    receipt: MetadataMutationReceipt
    plan: CarryPlan
    # The bytes it starts from: the file now, or what the write before it leaves.
    source: SourceIdentity
    # The rating carry whose own write this is (None: the reviewed tags).
    carry_id: str | None = None
    # Its place among the writes of the same kept copy.
    turn: int = 0

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.plan.path),
            "what": "tags" if self.carry_id is None else "rating_frames",
        }


@dataclass(slots=True)
class _RatingGift:
    """One rating carry that the restore took back (or a song's newer Plex data): what the kept
    copy gets."""

    scope: str
    # The carry that was taken back; None for a carry of newer data only.
    entry: JournalEntry | None
    song: _File | None = None
    plan: PlexCarryPlan | None = None
    current: PlexUserData | None = None
    # Its own write of the kept copy's rating frames, and whether an earlier attempt wrote it again.
    frames: bool = False
    frames_written: str | None = None
    # The write of the reviewed tags it was merged with, as it stands now.
    tag_write: str | None = None
    # An earlier attempt that began to give it and has no outcome in the journal.
    unsure: JournalEntry | None = None
    # The newer data of its songs: each song's path with what it adds.
    since: list[dict[str, Any]] = field(default_factory=list)
    # The kept copy came back to Plex as a new item, without this carry's values: that item, or ""
    # while Plex does not show the copy with its own values.
    returned: str | None = None

    @property
    def applied(self) -> Mapping[str, Any]:
        return {} if self.entry is None else _part(self.entry.outcome, "applied")

    @property
    def undone(self) -> Mapping[str, Any]:
        undone = {} if self.entry is None else _part(self.entry.outcome, "undone")
        if undone.get("plex_gone") and self.returned is not None:
            return {**undone, **everything(self.applied)}
        return undone

    @property
    def item_key(self) -> str | None:
        """The Plex item the restore took something from."""

        took = any(
            self.undone.get(name)
            for name in ("rating_taken_back", "plays_taken_back", "tags_taken_back")
        )
        if self.returned is not None:
            return self.returned if took else None
        now = self.undone.get("target_rating_key") or self.applied.get("target_rating_key")
        return _text(now) if took else None

    def order(self) -> int:
        """Its place in the journal; two carries can begin at the same time."""

        return _LAST if self.entry is None else self.entry.sequence

    def document(self) -> dict[str, Any]:
        plan = self.plan
        return {
            "path": self.scope,
            "rating": None if plan is None or not plan.rating_changes else plan.rating_after,
            "plays": 0 if plan is None else plan.plays_to_add,
            "plex_tags": {}
            if plan is None
            else {kind: list(values) for kind, values in plan.tags_to_add.items()},
            "rating_frames": self.frames,
            "since_restore": self.since,
        }


@dataclass(frozen=True, slots=True)
class UndoMove:
    """One move back to the recovery folder that an Undo started."""

    operation_id: str
    restore_id: str
    # COMPLETED, FAILED, or STARTED: the next start finishes it from the journal.
    state: str
    recovery_path: str | None = None
    # The playlists that another program changed before a start could finish the move.
    playlists_left: tuple[str, ...] = ()


@dataclass(slots=True)
class _Plan:
    run_id: str
    files: list[_File]
    playlists: PlaylistRemovalPlan
    tags: dict[str, _TagGift]
    ratings: dict[str, _RatingGift]
    units: list[list[_File]]
    companions: list[tuple[_File, CompanionRemoval]]
    recovery_root: Path
    capacity_message: str | None
    synchronize_plex: bool
    confirmation_id: str | None
    notes: list[str]
    # Each kept copy's size and date, proven to be the recording its removal kept.
    kept: dict[str, tuple[int, int]]

    @property
    def songs(self) -> list[_File]:
        return [song for unit in self.units for song in unit]

    def gifts_of(
        self, songs: Sequence[_File]
    ) -> tuple[dict[str, _TagGift], dict[str, _RatingGift]]:
        return _gifts_of(self.tags, self.ratings, {key for song in songs for key in song.links()})


def _gifts_of(
    tags: Mapping[str, _TagGift], ratings: Mapping[str, _RatingGift], links: set[str]
) -> tuple[dict[str, _TagGift], dict[str, _RatingGift]]:
    """The gifts of the carries ``links`` (a rating carry's own write goes with it)."""

    return (
        {
            key: gift
            for key, gift in tags.items()
            if (gift.carry_id if gift.carry_id is not None else key) in links
        },
        {key: gift for key, gift in ratings.items() if key in links},
    )


_LAST: Final = sys.maxsize


class _Stopped(ValueError):
    """Stop came while the files were read; nothing was changed."""

    def __init__(self, songs: int) -> None:
        super().__init__(STOPPED)
        self.songs = songs


def _done_or_open(model: type[DuplicateRecoveryEventModel]) -> ColumnElement[bool]:
    """A finished step, or one that began and has no outcome yet."""

    later = aliased(model)
    return or_(
        model.event_type == "COMPLETED",
        and_(
            model.event_type == "STARTED",
            ~select(later.sequence)
            .where(later.operation_id == model.operation_id, later.event_index > model.event_index)
            .exists(),
        ),
    )


def undo_moves(session: Session, files: Mapping[str, Path]) -> list[UndoMove]:
    """Every move an Undo started for these restores (their ids and paths), oldest first."""

    model = DuplicateRecoveryEventModel
    started: list[tuple[int, str, str, str | None]] = []
    for chunk in _chunks(sorted({str(path) for path in files.values()}), _QUERY_CHUNK):
        started.extend(
            (int(sequence), str(operation), str(restore), _text(recovery))
            for sequence, operation, restore, recovery in session.execute(
                select(
                    model.sequence,
                    model.operation_id,
                    payload_path(f"$.details.{UNDO_KEY}"),
                    payload_path("$.details.recovery_path"),
                ).where(
                    model.transaction_kind == "library_delete",
                    model.event_type == "STARTED",
                    payload_path("$.source_path").in_(chunk),
                )
            )
            if restore in files
        )
    ends: dict[str, tuple[str, tuple[str, ...]]] = {}
    for operations in _chunks([found[1] for found in started], _QUERY_CHUNK):
        for operation, event_type, left in session.execute(
            select(
                model.operation_id,
                model.event_type,
                payload_path(f"$.details.{PLAYLISTS_LEFT}"),
            ).where(
                model.operation_id.in_(operations), model.event_type.in_(("COMPLETED", "FAILED"))
            )
        ):
            ends[str(operation)] = (str(event_type), tuple(json.loads(left)) if left else ())
    moves = []
    for _sequence, operation, restore, recovery in sorted(started, key=itemgetter(0)):
        state, playlists = ends.get(operation, ("STARTED", ()))
        moves.append(UndoMove(operation, restore, state, recovery, playlists))
    return moves


def unfinished_text(text: str, recovery_path: str | None) -> str:
    """``text`` about a move without a finished record, and where the song is."""

    where = f' If a restart doesn\'t help, the song is here: "{recovery_path}".'
    return text if recovery_path is None else text + where


def _details(payload: object) -> dict[str, Any]:
    try:
        document = json.loads(str(payload))
    except (TypeError, ValueError):
        return {}
    details = document.get("details") if isinstance(document, dict) else None
    return details if isinstance(details, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _part(value: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    found = value.get(name)
    return found if isinstance(found, Mapping) else {}


def _chunks[T](values: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _stat(path: Path) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns


def _never() -> bool:
    return False


class RestoreUndoOperations:
    """The Undo of one restore run: a read-only preview, then the confirmed Undo."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- the two operations ------------------------------------------------------------------------

    def preview(
        self,
        *,
        restore_run_id: str | None = None,
        synchronize_plex: bool | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """What the Undo of a restore run would do; without an id, of the newest restore."""

        run_id = self._newest_run() if restore_run_id is None else restore_run_id
        plan = self._plan(
            run_id,
            synchronize_plex=synchronize_plex,
            is_cancelled=is_cancelled,
            progress=progress,
        )
        songs = plan.songs
        refused = [item for item in plan.files if not item.undoable]
        return {
            "read_only": True,
            "restore_run_id": plan.run_id,
            "confirmation_id": plan.confirmation_id,
            "preview_id": plan.confirmation_id,
            "undoable": [song.document() for song in songs],
            "undoable_count": len(songs),
            "companions": [item.document() for item, _removal in plan.companions],
            "refused": [item.document() for item in refused],
            "refused_count": len(refused),
            "only_copy_count": sum(song.kept is None for song in songs),
            "total_bytes": sum(song.identity.size_bytes for song in songs if song.identity),
            "gives_back": {
                "ratings": [gift.document() for gift in plan.ratings.values()],
                "tags": [gift.document() for gift in plan.tags.values()],
            },
            "notes": plan.notes,
            "recovery_root": str(plan.recovery_root),
            "recovery_capacity_message": plan.capacity_message,
            "synchronize_plex": plan.synchronize_plex,
            **plan.playlists.document(plan.confirmation_id),
            "next_step": (
                f"Confirm this preview with {EXECUTE_OPERATION} for the same restore run."
                if plan.confirmation_id
                else None
            ),
        }

    def execute(
        self,
        *,
        restore_run_id: str,
        confirmation_id: str,
        playlist_exception_confirmation_id: str | None = None,
        synchronize_plex: bool | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Undo exactly the previewed restore; stops only between songs."""

        from beatneat.automation.restore_undo_run import UndoRun, undo_result

        started = time.monotonic()

        def checking(_done: int, total: int, name: str) -> None:
            if progress is not None:
                progress(0, total, name)

        try:
            plan = self._plan(
                restore_run_id,
                synchronize_plex=synchronize_plex,
                is_cancelled=is_cancelled,
                progress=checking,
            )
        except _Stopped as stop:
            return undo_result(
                restore_run_id,
                status="stopped",
                remaining=stop.songs,
                elapsed_seconds=time.monotonic() - started,
            )
        if plan.confirmation_id is None:
            raise ValueError(plan.capacity_message or NOTHING_TO_UNDO)
        if confirmation_id != plan.confirmation_id:
            raise ValueError(CHANGED_SINCE_PREVIEW)
        plan.playlists.require_playlist_exceptions(
            confirmation_id, playlist_exception_confirmation_id
        )
        plan.playlists.require_ready(self._service.session_factory)
        run = UndoRun(self._service, plan, progress)
        run.run(is_cancelled)
        return run.result(time.monotonic() - started)

    # -- planning ----------------------------------------------------------------------------------

    def _newest_run(self) -> str:
        """The newest restore run that keeps the record its Undo needs."""

        model = DuplicateRecoveryEventModel
        with self._service.session_factory() as session:
            rows = session.scalars(
                select(payload_path(f"$.details.{RUN_KEY}"))
                .where(model.transaction_kind == "duplicate_restore", _done_or_open(model))
                .order_by(model.sequence.desc())
                .limit(_NEWEST_RESTORES)
            )
            newest = next((value for value in rows if _text(value)), None)
        if newest is None:
            raise ValueError("No restore with an Undo was found. Nothing was changed.")
        return str(newest)

    def _files(self, run_id: str) -> list[_File]:
        """Every restore of the run, with its removal's own details. One that broke off and still
        waits is refused with what helps."""

        model = DuplicateRecoveryEventModel
        with self._service.session_factory() as session:
            rows = [
                (str(operation), int(sequence), occurred_at, json.loads(str(payload)), state)
                for operation, sequence, occurred_at, payload, state in session.execute(
                    select(
                        model.operation_id,
                        model.sequence,
                        model.occurred_at,
                        model.payload_document,
                        model.event_type,
                    )
                    .where(
                        payload_path("$.details.batch_operation_id") == run_id,
                        model.transaction_kind == "duplicate_restore",
                        _done_or_open(model),
                    )
                    .order_by(model.sequence)
                )
            ]
            rows = [row for row in rows if _part(row[3], "details").get(RUN_KEY) == run_id]
            parents = [
                str(_part(row[3], "details").get("parent_operation_id") or "") for row in rows
            ]
            removals: dict[str, dict[str, Any]] = {}
            for chunk in _chunks(parents, _QUERY_CHUNK):
                for operation, payload in session.execute(
                    select(model.operation_id, model.payload_document).where(
                        model.operation_id.in_(chunk),
                        model.transaction_kind.in_(("duplicate_remove", "library_delete")),
                        model.event_type == "COMPLETED",
                    )
                ):
                    removals[str(operation)] = _details(payload)
        files: list[_File] = []
        for (operation, sequence, occurred_at, payload, state), parent in zip(
            rows, parents, strict=True
        ):
            details = removals.get(parent, {})
            item = _File(
                restore_id=operation,
                removal_id=parent,
                path=Path(str(payload.get("source_path") or details.get("path") or "")),
                sequence=sequence,
                restored_at=_aware(occurred_at),
                details=details,
                companion=details.get("artifact") == "companion_file",
            )
            digest = details.get("sha256" if item.companion else "recovery_sha256")
            if state != "COMPLETED":
                item.refuse("restore_unfinished")
            if not isinstance(details.get("size_bytes"), int) or not isinstance(digest, str):
                item.refuse("no_removal_record")
            files.append(item)
        return files

    def _later_steps(self, files: Sequence[_File], moves: Sequence[UndoMove]) -> None:
        """Refuse a file with a later removal or restore; that file is no longer this run's.

        This Undo's own removal, and then its own restore that put the song back because another
        song of its unit could not leave, lead back to where the run left the file."""

        model = DuplicateRecoveryEventModel
        by_path: dict[str, list[_File]] = {}
        for item in files:
            by_path.setdefault(str(item.path), []).append(item)
        steps: list[tuple[int, str, str, str | None, str | None]] = []
        with self._service.session_factory() as session:
            for chunk in _chunks(list(by_path), _QUERY_CHUNK):
                steps.extend(
                    (int(sequence), str(source), str(kind), _text(undone), _text(put_back))
                    for sequence, source, kind, undone, put_back in session.execute(
                        select(
                            model.sequence,
                            payload_path("$.source_path"),
                            model.transaction_kind,
                            payload_path(f"$.details.{UNDO_KEY}"),
                            payload_path(f"$.details.{PUT_BACK_KEY}"),
                        ).where(
                            model.transaction_kind.in_(
                                ("duplicate_remove", "duplicate_restore", "library_delete")
                            ),
                            model.event_type == "COMPLETED",
                            payload_path("$.source_path").in_(chunk),
                        )
                    )
                )
        now: dict[int, str | None] = {}
        for sequence, source, kind, undone, put_back in sorted(steps):
            for item in by_path.get(source, ()):
                if sequence <= item.sequence or now.get(id(item)) == "removed_or_restored_later":
                    continue
                if kind == "duplicate_restore" and put_back == item.restore_id:
                    now[id(item)] = None
                elif kind != "duplicate_restore" and undone == item.restore_id:
                    now[id(item)] = "already_undone"
                else:
                    now[id(item)] = "removed_or_restored_later"
        # A start can finish a move without the playlists another program changed by then.
        left = {move.restore_id: move.playlists_left for move in moves if move.state == "COMPLETED"}
        for item in files:
            code = now.get(id(item))
            playlists = left.get(item.restore_id) if code == "already_undone" else None
            if playlists:
                item.refuse(
                    "already_undone",
                    f"{REFUSALS['already_undone']} {playlists_left_text(playlists)}",
                )
            elif code is not None:
                item.refuse(code)

    def _moves(self, files: Sequence[_File]) -> list[UndoMove]:
        with self._service.session_factory() as session:
            return undo_moves(session, {item.restore_id: item.path for item in files})

    def _records(self, paths: Sequence[Path]) -> dict[str, InventoryRecord]:
        with self._service.session_factory() as session:
            repository = InventoryRepository(session)
            found = {_key(path): repository.get_by_path(path) for path in paths}
        return {key: record for key, record in found.items() if record is not None}

    def _check_bytes(
        self,
        files: Sequence[_File],
        gifts: _GiftPlanner,
        unfinished: Mapping[str, str | None],
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
    ) -> None:
        """Every byte of each restored file against what the restore put there.

        The kept copy of another restored song may differ: the same restore took that song's
        tags back from it. The journal then names the bytes it left."""

        waiting: list[tuple[_File, set[FileIdentity]]] = []
        for item in files:
            if not item.undoable:
                continue
            digest = str(item.details["sha256" if item.companion else "recovery_sha256"])
            expected = gifts.left_by_the_restore(item.path, (item.details["size_bytes"], digest))
            now = _stat(item.path)
            if now is None:
                if item.restore_id in unfinished:
                    where = unfinished[item.restore_id]
                    item.refuse(
                        "move_unfinished", unfinished_text(REFUSALS["move_unfinished"], where)
                    )
                else:
                    item.refuse("missing")
            elif now[0] not in {size for size, _digest in expected}:
                item.refuse("changed")
            else:
                waiting.append((item, expected))

        def read(entry: tuple[_File, set[FileIdentity]]) -> PathIdentity | None:
            try:
                return capture_file_identity(entry[0].path)
            except (MetadataMutationError, OSError):
                return None

        for done, ((item, expected), identity) in enumerate(
            zip(waiting, ordered_reads(read, waiting, stop=is_cancelled), strict=False), start=1
        ):
            if identity is None:
                item.refuse("unreadable")
            elif (identity.size_bytes, identity.sha256_hex) not in expected:
                item.refuse("changed")
            else:
                item.identity = identity
            if progress is not None:
                progress(done, len(waiting), item.path.name)

    def _check_songs(self, songs: Sequence[_File], settings: UserSettings) -> None:
        records = self._records([song.path for song in songs if song.undoable])
        for song in songs:
            if not song.undoable or song.identity is None:
                continue
            record = records.get(_key(song.path))
            if record is None or (record.size_bytes, record.modified_time_ns) != (
                song.identity.size_bytes,
                song.identity.modified_time_ns,
            ):
                song.refuse("record_not_current")
            elif song.details.get("playlist_edits") and not settings.playlist_files_follow_changes:
                song.refuse("playlist_updates_off")
            else:
                song.path = Path(record.path)  # the Library's own spelling

    @staticmethod
    def _first_kept(song: _File) -> Path | None:
        kept = _text(song.details.get("duplicate_playlist_target")) or _text(
            song.details.get("duplicate_kept_path")
        )
        return None if kept is None else Path(kept)

    def _prove_kept(
        self,
        songs: Sequence[_File],
        gifts: _GiftPlanner,
        settings: UserSettings,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[tuple[str, str], str]:
        """The refusal of each song whose kept copy is not proven to be the same recording, by
        the song's and the kept copy's path."""

        pairs = [
            (song, kept)
            for song in songs
            if song.undoable
            and not gifts.refuses(song)  # its carry says why
            and (kept := self._first_kept(song)) is not None
        ]
        records = self._records([path for song, kept in pairs for path in (song.path, kept)])
        links = []
        for song, kept in pairs:
            record, kept_record = records.get(_key(song.path)), records.get(_key(kept))
            if (
                record is None
                or kept_record is None
                or _stat(kept) != (kept_record.size_bytes, kept_record.modified_time_ns)
            ):
                continue  # ``_check_kept`` says why
            successor = _part(song.details, "playlist_successor")
            named = _text(successor.get("path"))
            links.append(
                KeptLink(
                    song=record,
                    kept=kept_record,
                    audio=(
                        _text(successor.get("audio_sha256"))
                        if named is not None and _key(Path(named)) == _key(kept)
                        else None
                    ),
                    files=gifts.recorded_files(song, kept),
                )
            )
        return KeptCopyProof(self._service, settings, is_cancelled or _never).refusals(links)

    def _check_kept(
        self, songs: Sequence[_File], unproven: Mapping[tuple[str, str], str]
    ) -> dict[str, tuple[int, int]] | None:
        """The kept copy of every song that would leave, each with its size and date; None when
        a song was refused (then the songs that stay change what the others keep).

        A kept copy that this Undo moves too stands for its own kept copy."""

        leaving = {_key(song.path): song for song in songs if song.undoable}
        for song in leaving.values():
            kept, seen = self._first_kept(song), {_key(song.path)}
            song.between = []
            while kept is not None and (next_song := leaving.get(_key(kept))) is not None:
                if _key(kept) in seen:
                    kept = None
                    song.refuse("kept_copy_missing")
                    break
                seen.add(_key(kept))
                song.between.append(next_song)
                kept = self._first_kept(next_song)
                if kept is None:
                    song.refuse("kept_copy_missing")
            song.kept = kept
        records = self._records([song.kept for song in leaving.values() if song.kept is not None])
        found: dict[str, tuple[int, int]] = {}
        for song in leaving.values():
            if not song.undoable or song.kept is None:
                continue
            record, now = records.get(_key(song.kept)), _stat(song.kept)
            first = cast(Path, self._first_kept(song))
            if record is None or now is None:
                song.refuse("kept_copy_missing")
            elif now != (record.size_bytes, record.modified_time_ns):
                song.refuse("kept_copy_not_current")
            elif same_physical_file(song.kept, song.path):
                song.refuse("kept_copy_is_same_file")
            elif code := unproven.get((_key(song.path), _key(first))):
                song.refuse(code)
            else:
                found[_key(song.kept)] = now
        return None if any(not song.undoable for song in leaving.values()) else found

    def _plan(
        self,
        run_id: str,
        *,
        synchronize_plex: bool | None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> _Plan:
        validate_hex_id(run_id, "restore_run_id")
        files = self._files(run_id)
        if not files:
            raise ValueError(UNKNOWN_RUN)
        settings = self._service._settings()
        recovery_root = settings_backup_root(settings)
        if recovery_root is None:
            raise ValueError(NO_RECOVERY_FOLDER)
        songs = [item for item in files if not item.companion]

        def stop_here() -> None:
            if is_cancelled is not None and is_cancelled():
                raise _Stopped(len(songs))

        moves = self._moves(files)
        self._later_steps(files, moves)
        gifts = _GiftPlanner(self._service, run_id, settings, recovery_root)
        gifts.read_journals(songs)
        stop_here()
        unfinished = {
            move.restore_id: move.recovery_path for move in moves if move.state == "STARTED"
        }
        self._check_bytes(files, gifts, unfinished, is_cancelled, progress)
        stop_here()
        self._check_songs(songs, settings)
        unproven = self._prove_kept(songs, gifts, settings, is_cancelled)
        stop_here()
        while True:
            kept = self._check_kept(songs, unproven)
            if gifts.refuse_together(songs) or kept is None:
                continue
            leaving = [song for song in songs if song.undoable]
            if not gifts.plan_plex(leaving):
                break
        stop_here()
        tags, ratings = gifts.for_songs(leaving)
        playlists = self._playlists(leaving, settings)
        companions = self._companions(files, leaving, settings)
        capacity = (
            self._service._recovery_capacity(
                recovery_root,
                planned_file_count=len(leaving) + len(companions) + len(tags),
                planned_bytes=sum(
                    item.identity.size_bytes for item in leaving if item.identity is not None
                )
                + sum(removal.identity.size_bytes for _item, removal in companions)
                + sum(gift.source.size_bytes for gift in tags.values()),
                reserve=False,
            )
            if leaving
            else None
        )
        blocked = capacity is not None and not capacity.allowed
        synchronize = (
            settings.recovery_restore_plex_sync if synchronize_plex is None else synchronize_plex
        )
        authority = {
            "operation": EXECUTE_OPERATION,
            "restore_run_id": run_id,
            # Every attempt that was recorded ends its confirmation.
            "attempts": len(moves) + gifts.attempts(),
            "kept": sorted([path, *stat] for path, stat in kept.items()),
            "songs": [
                {
                    **song.document(),
                    "modified_time_ns": cast(PathIdentity, song.identity).modified_time_ns,
                    "sha256": cast(PathIdentity, song.identity).sha256_hex,
                    "carries": song.carries,
                }
                for song in leaving
            ],
            "companions": [removal.document() for _item, removal in companions],
            "tags": [
                [gift.operation_id, gift.source.size_bytes, gift.source.sha256_hex]
                for gift in tags.values()
            ],
            "ratings": [[key, gift.document()] for key, gift in ratings.items()],
            "playlists": playlists.authority(),
            "recovery_root": str(recovery_root),
            "synchronize_plex": bool(synchronize),
        }
        return _Plan(
            run_id=run_id,
            files=files,
            playlists=playlists,
            tags=tags,
            ratings=ratings,
            units=gifts.units(leaving),
            companions=companions,
            recovery_root=recovery_root,
            capacity_message=(
                f"The recovery folder has no room for this Undo. {capacity.message}"
                if capacity is not None and blocked
                else None
            ),
            synchronize_plex=bool(synchronize),
            confirmation_id=plan_digest(authority) if leaving and not blocked else None,
            notes=gifts.notes,
            kept=kept,
        )

    def _playlists(self, leaving: Sequence[_File], settings: UserSettings) -> PlaylistRemovalPlan:
        """The exact playlist changes; the songs always go to the recovery folder."""

        plan = preview_playlist_removal(
            self._service.session_factory,
            {str(song.path): "managed_recovery" for song in leaving},
            enabled=settings.playlist_files_follow_changes,
            choice=None,
            successors={str(song.path): song.kept for song in leaving if song.kept is not None},
        )
        return replace(plan, choice="use_recovery")

    def _companions(
        self, files: Sequence[_File], leaving: Sequence[_File], settings: UserSettings
    ) -> list[tuple[_File, CompanionRemoval]]:
        """The restored companion files that no song needs once these songs left."""

        restored = {_key(item.path): item for item in files if item.companion and item.undoable}
        if not restored:
            return []
        records = self._records([song.path for song in leaving])
        planned = self._service._library_companion_plan(
            list(records.values()),
            settings.model_copy(update={"local_removal_destination": "managed_recovery"}),
        )
        found: list[tuple[_File, CompanionRemoval]] = []
        if planned.refusal is None:
            for removal in planned.members:
                item = restored.get(_key(removal.identity.path))
                if item is not None and item.identity == removal.identity:
                    found.append((item, removal))
        orphans = {id(item) for item, _removal in found}
        for item in restored.values():
            if id(item) not in orphans:
                item.refuse("companion_in_use", planned.refusal)
        return found


@dataclass(slots=True)
class _Write:
    """One write of a kept copy that this restore took back, not yet planned."""

    operation_id: str
    receipt: MetadataMutationReceipt
    carry_id: str | None = None

    @property
    def before(self) -> FileIdentity:
        return self.receipt.before.size_bytes, self.receipt.before.sha256_hex

    @property
    def after(self) -> FileIdentity:
        return self.receipt.after.size_bytes, self.receipt.after.sha256_hex


class _GiftPlanner:
    """What the restore took from the kept copies, read from the journals (never guessed)."""

    def __init__(
        self,
        service: AutomationService,
        run_id: str,
        settings: UserSettings,
        backup_root: Path,
    ) -> None:
        self._service = service
        self._run_id = run_id
        self._settings = settings
        self._backup_root = backup_root
        self._files = FileTransactionEventStore(service.session_factory)
        self._journal = RepairJournal(service.session_factory, USER_DATA_CARRY_SPEC)
        self._plex = PlexNow(service, settings)
        self._taken: dict[str, list[_RatingGift]] = {}
        self._mixed: set[str] = set()
        self._given: dict[str, JournalEntry] = {}
        self._attempts = 0
        self._tags: dict[str, _TagGift] = {}
        self._ratings: dict[str, _RatingGift] = {}
        # The writes the restore took back, by the kept copy; what each write left, by its id.
        self._writes: dict[str, list[_Write]] = {}
        self._recorded: dict[str, tuple[Path, FileIdentity, FileIdentity]] = {}
        # A rating carry's own write of the kept copy's rating frames.
        self._frames: dict[str, str] = {}
        # A carry's id in the removal -> its id now (None: nothing of it stands).
        self._now: dict[str, str | None] = {}
        self._refused: dict[str, str] = {}
        self.notes: list[str] = []

    def attempts(self) -> int:
        """The rating carries earlier attempts of this Undo gave."""

        return self._attempts

    def read_journals(self, songs: Sequence[_File]) -> None:
        """What became of every tag write and rating carry these songs' removals made."""

        entries = self._journal.run_entries(give_back_run_id(self._run_id))
        self._attempts = len(entries)
        for entry in entries:
            carry = _text(entry.started.get("given_back_from"))
            if carry is not None and (
                carry not in self._given or entry.sequence >= self._given[carry].sequence
            ):
                self._given[carry] = entry
        self._check_given()
        for song in songs:
            tag_write, rating = (song.link(name) for name in _CARRY_KEYS)
            known = {*self._now, *self._refused}
            if tag_write is not None and tag_write not in known:
                self._tag_write(tag_write, song.restored_at)
            if rating is not None and rating not in known:
                self._rating(rating, song.restored_at)
        for writes in self._writes.values():
            self._order_writes(writes)
        for gift in self._ratings.values():
            merged = _text(cast(JournalEntry, gift.entry).started.get(_MERGED_WRITE))
            gift.tag_write = None if merged is None else self._now.get(merged)

    # The tag writes.

    def _check_given(self) -> None:
        """A power cut can end an attempt while it takes a carry back: the journal then still
        calls it given. Plex and the file journal say what became of it."""

        given = {key: entry for key, entry in self._given.items() if entry.state == "CARRIED"}
        self._plex.load(keys=[key for entry in given.values() if (key := _item_of(entry))])
        for key, entry in given.items():
            found = self._still_given(entry)
            if found != "stands":
                self._given[key] = replace(entry, state=_TAKEN_BACK[found])

    def _still_given(self, entry: JournalEntry) -> str:
        """``stands``, ``gone`` or ``part`` (see ``still_given``), or ``unreadable``."""

        applied, key = _part(entry.outcome, "applied"), _item_of(entry)
        frames = _text(entry.started.get("write_operation_id"))
        if key is None:
            taken = frames is not None and any(
                event.event_type in _WRITTEN for event in self._files.undo_heads(frames)
            )
            return "gone" if taken else "stands"
        if not self._plex.enabled:
            return "stands"
        if not self._plex.load(keys=[key]):
            return "unreadable"
        now = self._plex.by_key(key)
        return "stands" if now is None else still_given(applied, now)

    def _tag_write(self, operation_id: str, restored_at: datetime) -> None:
        """What became of one journaled write of a kept copy since the removal."""

        outcome = self._write_outcome(operation_id, restored_at)
        if isinstance(outcome, MetadataMutationReceipt):
            self._wait(_Write(operation_id, outcome))
            self._now[operation_id] = None
        elif outcome in REFUSALS:
            self._refused[operation_id] = cast(str, outcome)
        else:
            self._now[operation_id] = outcome

    def _wait(self, write: _Write) -> None:
        self._writes.setdefault(_key(write.receipt.target_path), []).append(write)

    def _write_outcome(
        self, operation_id: str, restored_at: datetime
    ) -> MetadataMutationReceipt | str | None:
        """The write to give back, the id of the write that stands, None when nothing of it was
        there before the restore either, or a refusal's code."""

        try:
            events = self._files.load_transaction(operation_id)
            mine = self._files.load_transaction(carry_undo_id(self._run_id, operation_id))
            undos = self._files.undo_heads(operation_id)
        except ValueError:
            return "carry_unfinished"
        written = next((event for event in reversed(events) if event.event_type in _WRITTEN), None)
        if written is None:
            return "carry_unfinished"
        receipt = receipt_from_event(written, verify_current_files=False)
        write = _Write(operation_id, receipt)
        self._recorded[operation_id] = (receipt.target_path, write.before, write.after)
        if not mine or mine[-1].event_type in _NOT_WRITTEN:
            others = [event for event in undos if event.event_type not in _NOT_WRITTEN]
            if not others:
                return operation_id
            if any(event.event_type not in _WRITTEN for event in others):
                return "carry_unfinished"
            later = any(_aware(event.occurred_at) >= restored_at for event in others)
            return "changed_by_later_undo" if later else None
        if mine[-1].event_type not in _WRITTEN:
            return "carry_unfinished"
        if _key(receipt.target_path) != _key(receipt.source_path):
            return "kept_copy_changed"
        return receipt

    def left_by_the_restore(self, path: Path, restored: FileIdentity) -> set[FileIdentity]:
        """The bytes this restore can have left at ``path``: what it put there, less the writes
        it then took back from the same file (as the kept copy of another song)."""

        found, now = {restored}, restored
        waiting = list(self._writes.get(_key(path), ()))
        while write := next((item for item in waiting if item.after == now), None):
            waiting.remove(write)
            now = write.before
            found.add(now)
        return found

    def recorded_files(self, song: _File, kept: Path) -> frozenset[FileIdentity]:
        """The kept copy's own bytes as the writes of this song's removal recorded them."""

        found: set[FileIdentity] = set()
        tag_write, rating = (song.link(name) for name in _CARRY_KEYS)
        for operation in (tag_write, self._frames.get(rating or "")):
            recorded = self._recorded.get(operation or "")
            if recorded is not None and _key(recorded[0]) == _key(kept):
                found.update(recorded[1:])
        return frozenset(found)

    def _order_writes(self, writes: list[_Write]) -> None:
        """Plan the writes of one kept copy again, in the order that made its bytes.

        Each write must start from exactly what the one before it left. An earlier attempt can
        have written the first of them already; the file then holds what they left."""

        after = {write.after for write in writes}
        first = [write for write in writes if write.before not in after or len(writes) == 1]
        chain = first if len(first) == 1 else []
        while 0 < len(chain) < len(writes):
            following = [
                item for item in writes if item not in chain and item.before == chain[-1].after
            ]
            if len(following) != 1:
                break
            chain.append(following[0])
        code = "kept_copy_changed" if len(chain) != len(writes) else self._plan_writes(chain)
        if code is not None:
            for write in writes:
                self._refused.setdefault(write.carry_id or write.operation_id, code)

    def _plan_writes(self, chain: Sequence[_Write]) -> str | None:
        """The writes to make again; a refusal's code when they can't be made exactly."""

        path = chain[0].receipt.target_path
        try:
            found = capture_file_identity(path)
        except (MetadataMutationError, OSError):
            return "kept_copy_changed"
        now = (found.size_bytes, found.sha256_hex)
        done = 0
        if now != chain[0].before:
            done = next((index for index, item in enumerate(chain, 1) if item.after == now), 0)
            if not done:
                return "kept_copy_changed"
        for write in chain[:done]:
            standing = self._written_again(write)
            if standing is None:
                return "kept_copy_changed"
            if write.carry_id is None:
                self._now[write.operation_id] = standing
            else:
                self._ratings[write.carry_id].frames_written = standing
        left = chain[done:]
        if not left:
            return None
        with self._service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            root = containing_mutation_root(
                path, RootRepository(session).list_roots(), self._settings
            )
        if (
            record is None
            or root is None
            or (record.size_bytes, record.modified_time_ns)
            != (found.size_bytes, found.modified_time_ns)
        ):
            return "kept_copy_not_writable"
        gifts: list[_TagGift] = []
        for turn, write in enumerate(left):
            gift = self._gift(write, record, root, found)
            if gift is None:
                return "kept_copy_not_writable"
            gift.turn = turn
            gifts.append(gift)
        self._tags.update((gift.operation_id, gift) for gift in gifts)
        return None

    def _written_again(self, write: _Write) -> str | None:
        """The write by which an earlier attempt gave this one back and then stopped."""

        for event in reversed(self._files.committed_writes_from(*write.before)):
            if (
                event.kind == "metadata"
                and event.operation_id != write.operation_id
                and (event.after.size_bytes, event.after.sha256) == write.after
                and _key(Path(event.after.path)) == _key(write.receipt.target_path)
            ):
                return event.operation_id
        return None

    def _gift(
        self, write: _Write, record: InventoryRecord, root: Path, found: PathIdentity
    ) -> _TagGift | None:
        """The write as it is made again; None when the kept copy can't be written."""

        from beatneat.automation.duplicate_copy_operations import CarryPlan

        path, values = write.receipt.target_path, write.receipt.manifest.managed_values
        integrity_state, integrity_findings = record_integrity(record)
        refusal = write_refusal(
            path,
            integrity_state=integrity_state,
            integrity_findings=integrity_findings,
            values=values,
            rehearse=self._settings.rehearse_tag_writes,
            target=path,
            backup_root=self._backup_root,
            max_path=settings_max_path(self._settings),
        )
        if refusal is not None:
            return None
        size, digest = write.before
        return _TagGift(
            operation_id=write.operation_id,
            receipt=write.receipt,
            carry_id=write.carry_id,
            source=SourceIdentity(path, size, found.modified_time_ns, digest),
            plan=CarryPlan(
                record_id=record.id,
                path=path,
                size_bytes=size,
                modified_time_ns=found.modified_time_ns,
                library_root=root,
                values=values,
                target_relative=PureWindowsPath(*path.relative_to(root).parts),
                group_id=write.operation_id,
                source_path=str(path),
                kind="restore_undo",
            ),
        )

    # The rating carries (Plex ratings, plays and tags, and the file's own rating frames).

    def _rating(self, carry_id: str, restored_at: datetime) -> None:
        entry = self._journal.entry(carry_id)
        if entry is None or entry.state == "STARTED":
            self._refused[carry_id] = "carry_unfinished"
            return
        frames = _text(entry.started.get("write_operation_id"))
        frames_outcome = None if frames is None else self._write_outcome(frames, restored_at)
        if frames is not None:
            self._frames[carry_id] = frames
        if entry.state in {"CARRIED", "PARTIAL"}:
            # The restore itself can have been cut short while it took this carry back.
            found = self._still_given(entry)
            if found == "stands":
                self._now[carry_id] = carry_id
            else:
                self._refused[carry_id] = (
                    "plex_not_readable" if found == "unreadable" else "carry_unfinished"
                )
            return
        if entry.state == "FAILED":
            self._now[carry_id] = None
            return
        if entry.state != "UNDONE":
            self._refused[carry_id] = "carry_unfinished"
            return
        if entry.outcome.get("restore_run_id") != self._run_id:
            if _aware(entry.updated_at) >= restored_at:
                self._refused[carry_id] = "changed_by_later_undo"
            else:
                self._now[carry_id] = None
            return
        earlier = self._given.get(carry_id)
        if earlier is not None and earlier.state == "CARRIED":
            self._now[carry_id] = earlier.entry_id
            return
        if earlier is not None and earlier.state not in _ENDED:
            self._refused[carry_id] = (
                "plex_not_readable"
                if earlier.state == _TAKEN_BACK["unreadable"]
                else "carry_unfinished"
            )
            return
        gift = _RatingGift(scope=entry.scope, entry=entry)
        if earlier is not None and earlier.state == "STARTED":
            gift.unsure = earlier
        if frames is not None and _part(entry.outcome, "undone").get("file_write"):
            if not isinstance(frames_outcome, MetadataMutationReceipt):
                self._refused[carry_id] = (
                    frames_outcome
                    if frames_outcome is not None and frames_outcome in REFUSALS
                    else "carry_unfinished"
                )
                return
            self._wait(_Write(frames, frames_outcome, carry_id))
            gift.frames = True
        self._ratings[carry_id] = gift
        self._now[carry_id] = None

    # What Plex holds now.

    def plan_plex(self, leaving: Sequence[_File]) -> bool:
        """Plan what each kept copy's Plex item gets; whether something was refused by it.

        First what the restore took away, oldest first, as it first came. Then what the leaving
        songs got in Plex since the restore."""

        self.notes = []
        for song in leaving:
            song.since_carry, song.plex_now = None, None
            song.joined.clear()
        for key in [key for key, gift in self._ratings.items() if gift.entry is None]:
            del self._ratings[key]
            self._now.pop(key, None)
        self._find_returned()
        links = {carry for song in leaving for carry in song.links()}
        gifts = sorted(
            ((key, gift) for key, gift in self._ratings.items() if key in links),
            key=lambda item: item[1].order(),
        )
        # What the restore took from each Plex item, and the items it took more from than these
        # songs give back: their rating is not the listener's newer one.
        self._taken = {}
        for gift in self._ratings.values():
            if gift.item_key is not None:
                self._taken.setdefault(gift.item_key, []).append(gift)
        self._mixed = {
            gift.item_key
            for key, gift in self._ratings.items()
            if key not in links and gift.item_key is not None
        }
        refused = len(self._refused)
        wanted = {key: gift.item_key for key, gift in gifts if gift.item_key is not None}
        self._plex.load(keys=list(wanted.values()))
        for carry_id, item_key in wanted.items():
            if self._plex.by_key(item_key) is None:
                self._refused[carry_id] = "plex_not_readable"
        if len(self._refused) > refused:
            return True
        since = self._since(leaving)
        givers: dict[str, list[_File]] = {}
        for song in leaving:
            if song.restore_id in since and song.kept is not None:
                for carry in {carry for item in (song, *song.between) for carry in item.links()}:
                    givers.setdefault(carry, []).append(song)
        kept: dict[str, KeptItem] = {}
        for carry_id, gift in gifts:
            songs = [
                song
                for song in givers.get(carry_id, ())
                if song.restore_id in since and _key(cast(Path, song.kept)) == _key(gift.scope)
            ]
            self._plan_gift(carry_id, gift, kept, songs, since)
        for song in leaving:
            if song.restore_id in since:
                self._separate(song, since[song.restore_id], kept)
        for song in leaving:
            item = None if song.plex_now is None else kept.get(song.plex_now.rating_key or "")
            if item is not None:
                song.plex_now = item.now
        return len(self._refused) > refused or any(not song.undoable for song in leaving)

    def _find_returned(self) -> None:
        """The kept copies that came back without the values of a carry: their items now."""

        away = {
            carry: gift
            for carry, gift in self._ratings.items()
            if gift.undone.get("plex_gone") or gift.undone.get("from_waiting")
        }
        if not away or not self._plex.enabled:
            return
        factory = self._service.session_factory
        scopes = sorted({gift.scope for gift in away.values()})
        without = left_out_carries(factory, scopes)
        back = {
            carry: gift
            for carry, gift in away.items()
            if gift.undone.get("from_waiting") or carry in without
        }
        waiting = still_waiting(restored_entries(factory, scopes))
        self._plex.load(paths=[Path(gift.scope) for gift in back.values()])
        for gift in back.values():
            item = self._plex.by_path(Path(gift.scope))
            ready = item is not None and _key(Path(gift.scope)) not in waiting
            gift.returned = (item.rating_key or "") if item is not None and ready else ""

    def _since(self, leaving: Sequence[_File]) -> dict[str, SinceRestore]:
        """The newer Plex data of each song, by its restore's id."""

        if not self._plex.enabled or not leaving:
            return {}
        carries = self._settings.duplicate_copies_carry_user_data
        try:
            self._service._configured_plex()
        except ValueError:
            return {}  # Plex is not set up: there is nothing to look for
        if not self._plex.load(paths=[song.path for song in leaving]):
            for song in leaving:
                if carries == "carry_or_refuse" and song.kept is not None:
                    song.refuse("plex_not_checked")
            return {}
        found: dict[str, SinceRestore] = {}
        # The songs' own values, which Plex got again after the restore or still waits for.
        own = restored_entries(self._service.session_factory, [song.path for song in leaving])
        waiting = still_waiting(own)
        again = {
            entry.started.get(REMOVAL_KEY): entry for entry in own if entry.state in UNDO_STATES
        }
        for song in leaving:
            song.waiting = waiting.get(_key(song.path))
            now = self._plex.by_path(song.path)
            earlier = self._given.get(SINCE_PREFIX + song.restore_id)
            if earlier is not None and earlier.state == "CARRIED":
                song.carries[_CARRY_KEYS[1]] = earlier.entry_id
            elif earlier is not None and earlier.state not in _ENDED:
                song.refuse("carry_unfinished")
                continue
            if now is None:
                continue
            song.plex_now = now
            held = self._held_before(song, now)
            if (gave := again.get(song.removal_id)) is not None:
                now, held = without_own(now, held, _part(gave.outcome, "applied"))
            newer = given_since(now, held)
            if not newer.empty:
                found[song.restore_id] = newer
        kept = [song.kept for song in leaving if song.kept and song.restore_id in found]
        self._plex.load(paths=kept)
        return found

    def _standing(self, song: _File) -> JournalEntry | None:
        """The carry of an earlier attempt that still stands for this song."""

        for name in (song.link(_CARRY_KEYS[1]), SINCE_PREFIX + song.restore_id):
            entry = self._given.get(name or "")
            if entry is not None and entry.state == "CARRIED":
                return entry
        return None

    def _held_before(self, song: _File, now: PlexUserData) -> PlexUserData | None:
        """What the song's Plex item held when it left, less what this restore took from it."""

        standing = self._standing(song)
        documents = (
            [_part(song.details, "duplicate_user_data")]
            if standing is None
            else [
                item
                for item in standing.started.get("removed") or ()
                if isinstance(item, Mapping)
                and _key(Path(str(item.get("path")))) == _key(song.path)
            ]
        )
        held = next((item["plex"] for item in documents if item.get("plex")), None)
        if held is None:
            # Never give twice what an earlier attempt can have given already.
            return None if standing is None else now
        before = PlexUserData.from_document(held)
        for gift in self._taken.get(now.rating_key or "", ()):
            before = without(before, gift.applied, gift.undone)
        return before

    def _plan_gift(
        self,
        carry_id: str,
        gift: _RatingGift,
        kept: dict[str, KeptItem],
        songs: Sequence[_File],
        since: dict[str, SinceRestore],
    ) -> None:
        """One carry again, with the newer data of the songs it was made for."""

        gift.plan, gift.current, gift.since = None, None, []
        live = (
            self._plex.by_key(gift.item_key)
            if gift.item_key is not None
            else self._plex.by_path(Path(gift.scope))
            if songs
            else None
        )
        if live is None or live.rating_key is None:
            return
        item = kept.setdefault(live.rating_key, KeptItem(live, live.rating_key in self._mixed))
        if gift.unsure is not None and not _nothing_given(gift.unsure, item.now):
            self._refused[carry_id] = "carry_unfinished"
            return
        step, changed = give_again(
            item, gift.applied, gift.undone, self._settings.duplicate_copies_user_data_rating
        )
        if changed:
            self.notes.append(
                f"{Path(gift.scope).name}: you changed the rating in Plex after the restore. It "
                "stays as it is."
            )
        if self._settings.duplicate_copies_carry_user_data != "off":
            for song in songs:
                self._add(song, since.pop(song.restore_id), step, item, gift)
                song.joined.add(carry_id)
        self._finish(gift, step, item)

    def _add(
        self,
        song: _File,
        newer: SinceRestore,
        step: Step,
        item: KeptItem,
        gift: _RatingGift,
    ) -> None:
        now = cast(PlexUserData, song.plex_now)
        if same_item(item.now, now):
            return  # one Plex item: the kept copy shows it already
        left = add_since(
            step,
            item,
            now,
            newer,
            before=self._held_before(song, now),
            settings=self._settings,
        )
        gift.since.append(newer.document(song.path))
        if not left.empty:
            self._note_left(song, left, "Your user data settings keep the kept copy's own.")

    def _finish(self, gift: _RatingGift, step: Step, item: KeptItem) -> None:
        gift.current = item.now
        gift.plan = PlexCarryPlan(
            target_rating_key=item.now.rating_key,
            rating_before=item.now.user_rating,
            rating_after=step.rating,
            plays_to_add=step.plays,
            plays_capped=step.capped,
            tags_to_add=step.tags,
            skips_not_carried=0,
            shared=(),
            sources=(),
        )
        item.now = step.apply_to(item.now)

    def _separate(self, song: _File, newer: SinceRestore, kept: dict[str, KeptItem]) -> None:
        """A song whose removal gave the kept copy nothing: its newer data gets its own carry."""

        carries = self._settings.duplicate_copies_carry_user_data
        if song.kept is None:
            self._note_left(song, newer, "The Library has no other copy of this song.")
            return
        if carries == "off":
            self._note_left(song, newer, "Your settings carry no user data to the kept copy.")
            return
        live = self._plex.by_path(song.kept)
        why = None
        if live is None or live.rating_key is None:
            why = "Plex does not list the kept copy."
        elif song.carries.get(_CARRY_KEYS[1]) or self._now.get(song.link(_CARRY_KEYS[1]) or ""):
            why = "The kept copy already got this song's data once."
        if why is not None or live is None or live.rating_key is None:
            if carries == "carry_or_refuse":
                song.refuse(
                    "plex_data_stays", f"{REFUSALS['plex_data_stays']} It is: {newer.text()}. {why}"
                )
            else:
                self._note_left(song, newer, str(why))
            return
        attempt = self._given.get(SINCE_PREFIX + song.restore_id)
        if attempt is not None and attempt.state == "STARTED" and not _nothing_given(attempt, live):
            song.refuse("carry_unfinished")
            return
        item, step = kept.setdefault(live.rating_key, KeptItem(live)), Step()
        gift = _RatingGift(scope=str(song.kept), entry=None, song=song)
        self._add(song, newer, step, item, gift)
        self._finish(gift, step, item)
        if cast(PlexCarryPlan, gift.plan).empty:
            return
        song.since_carry = SINCE_PREFIX + song.restore_id
        self._ratings[song.since_carry] = gift
        self._now[song.since_carry] = None

    def _note_left(self, song: _File, left: SinceRestore, why: str) -> None:
        self.notes.append(f"{song.path.name}: this stays behind in Plex: {left.text()}. {why}")

    # Together or not at all.

    def refuses(self, song: _File) -> bool:
        return bool(song.links() & self._refused.keys())

    def _bonds(self, songs: Sequence[_File]) -> list[set[str]]:
        """What binds each song to others: the gifts still to give that it needs or receives (as
        the kept copy of another restored song), and the file its tag gifts are written to."""

        received: dict[str, set[str]] = {}
        files: dict[str, str] = {}
        for key, gift in self._tags.items():
            path = _key(gift.plan.path)
            files[gift.carry_id or key] = f"file:{path}"
            received.setdefault(path, set()).add(f"file:{path}")
        for key, rating in self._ratings.items():
            received.setdefault(_key(rating.scope), set()).add(key)
        found = []
        for song in songs:
            links = song.links()
            found.append(
                (links & self._ratings.keys())
                | {files[key] for key in links & files.keys()}
                | received.get(_key(song.path), set())
            )
        return found

    def refuse_together(self, songs: Sequence[_File]) -> bool:
        """Refuse the songs of a carry that cannot be given back or whose other songs stay;
        whether a song was refused."""

        changed = False
        for song in songs:
            for carry in sorted(song.links() & self._refused.keys()):
                if song.undoable:
                    song.refuse(self._refused[carry])
                    changed = True
        members: dict[str, list[_File]] = {}
        for song, bonds in zip(songs, self._bonds(songs), strict=True):
            for bond in bonds:
                members.setdefault(bond, []).append(song)
        for group in members.values():
            if any(not song.undoable for song in group):
                for song in group:
                    if song.undoable:
                        song.refuse("belongs_together")
                        changed = True
        return changed

    def for_songs(
        self, leaving: Sequence[_File]
    ) -> tuple[dict[str, _TagGift], dict[str, _RatingGift]]:
        """The gifts these songs need, and the carries each new removal names."""

        for song in leaving:
            for name in _CARRY_KEYS:
                carry = song.link(name)
                now = None if carry is None else self._now.get(carry)
                if now is not None:
                    song.carries[name] = now
        return _gifts_of(
            self._tags, self._ratings, {key for song in leaving for key in song.links()}
        )

    def units(self, leaving: Sequence[_File]) -> list[list[_File]]:
        """Songs that share a gift are one unit, the oldest gifts first; the others go in
        removals of up to 256."""

        groups: list[tuple[set[str], list[_File]]] = []
        plain: list[_File] = []
        for song, bonds in zip(leaving, self._bonds(leaving), strict=True):
            if not bonds:
                plain.append(song)
                continue
            joined = [group for group in groups if group[0] & bonds]
            groups = [group for group in groups if not group[0] & bonds]
            members = [member for group in joined for member in group[1]]
            for group in joined:
                bonds |= group[0]
            groups.append((bonds, [*members, song]))

        def oldest(group: tuple[set[str], list[_File]]) -> int:
            return min(
                (self._ratings[key].order() for key in group[0] if key in self._ratings),
                default=_LAST,
            )

        return [
            *(members for _bonds, members in sorted(groups, key=oldest)),
            *(list(chunk) for chunk in _chunks(plain, _REMOVAL_LIMIT)),
        ]


def _item_of(entry: JournalEntry) -> str | None:
    """The Plex item a carry gave something to."""

    applied = _part(entry.outcome, "applied")
    gave = any(applied.get(name) for name in ("rating", "plays_added", "tags"))
    return _text(applied.get("target_rating_key")) if gave else None


def _nothing_given(attempt: JournalEntry, now: PlexUserData) -> bool:
    """An attempt without an outcome changed nothing: Plex holds what it held before it."""

    held = attempt.started.get("plex_target")
    if held is None:
        return True
    before = PlexUserData.from_document(held)
    return _held(before) == _held(now)


def _held(item: PlexUserData) -> tuple[float | None, int, dict[str, set[str]]]:
    tags = {kind: {value.casefold() for value in values} for kind, values in item.tags.items()}
    return item.user_rating, item.view_count, {kind: value for kind, value in tags.items() if value}


__all__ = [
    "ACTIVITY_TOOL",
    "EXECUTE_OPERATION",
    "PREVIEW_OPERATION",
    "PUT_BACK_KEY",
    "REFUSALS",
    "RUN_KEY",
    "UNDO_KEY",
    "UNDO_NOTE",
    "RestoreUndoOperations",
    "UndoMove",
    "carry_undo_id",
    "give_back_run_id",
    "restore_run_context",
    "restore_undo_document",
    "undo_moves",
    "unfinished_text",
]
