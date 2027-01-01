"""A removed duplicate's user data follows it to the copy the removal keeps (0.7.98
part A).

Duplicate removal checks whether the removed track is part of a playlist or collection, was given
stars or was tagged. If so, the remaining track receives that metadata, so it is not lost when the
lesser-quality duplicate is removed. Removed copies can hold Plex ratings or plays the kept copy
does not share (``domain/plex_user_data``).

**Carry with a removal** (``library.duplicates.remove.preview`` / ``.execute``, setting
``duplicate_copies_carry_user_data``): the preview reads, for every removable group, each removed
copy's Plex user data (``PlexClient.read_user_data``: rating, plays, last played, skips,
collections, labels, moods, genres and which tag fields are user-edited) and its file rating and
play-count frames (``audio/user_frames``), and the same of the retained copy that receives them
(``duplicate_copies_user_data_target``: the playlist target, or the copy it was removed for).
What the retained copy receives (``domain/plex_user_data.plan_plex_carry``,
``domain/user_frames.plan_user_frames``) is bound into the confirmation. Under ``carry_or_refuse``
(default) a group is refused when Plex does not answer (``user_data_unreadable``), the retained
copy is not in Plex while a removed copy has Plex user data (``user_data_target_not_in_plex``), a
file's frames cannot be read (``user_data_file_unreadable``) or the retained copy cannot be written
(``user_data_write_refused``); ``carry_best_effort`` removes such a group and reports what was not
carried. The execute writes the frames through the metadata transaction first (merged into the
group's metadata carry when it writes the same copy, else a frames-only write that keeps its
verified backup under ``frames_only_backup`` = ``retain``), then journals each retained copy's carry
(``duplicate_user_data_events``, migration 0079: ``STARTED`` with what each removed copy and the
retained copy held), applies the Plex changes (``/:/rate``, one ``/:/scrobble`` per play, the
section edit for tags), reads them back and journals ``CARRIED``, ``PARTIAL`` or ``FAILED``. A group
whose carry failed under ``carry_or_refuse`` keeps its copies (what was applied is undone at once,
``user_data_carry_failed``). Each removed copy's journal events name the carry
(``duplicate_user_data_carry_id``) and hold what it had (``duplicate_user_data``).

**Undo**: ``library.duplicates.restore`` (a run's carries, with ``undo_metadata_carry``) and
``library.recovery.restore`` (a carry once all the copies it was made for are back) undo carries:
the rating goes back when the retained copy still has the carried one; the plays: Plex has no
decrement, so the play count is set back by ``/:/unscrobble`` and one ``/:/scrobble`` per play the
copy had of its own (its last-played time becomes the undo's time); the added tags are removed and
the field's lock restored; a frames-only write is undone from its backup (``review.undo``), a
merged one with the metadata carry.

**Past removals** (``library.duplicates.user_data.audit`` read-only, ``.restore.preview`` /
``.execute`` / ``.undo``, ``.journal``): the journaled removals not restored since, with a Plex
database backup file (``application/plex_backup_user_data``: read-only, immutable) for the user data
Plex deleted with the removed items, and the removed copy's frames read from managed recovery.
Each removed copy is reported (``restorable``, ``nothing_lost``, ``shared_identity``,
``already_restored``, ``not_in_backup``, ``no_retained_copy``, ``target_not_in_plex``); the restore
carries to each retained copy like a removal, journaled the same way.

0.7.99, performance (the audit over about 30,000 journaled removals
with a 1 GB backup on a hard disk took ~25 minutes, the restore preview 22, and the execute
re-planned for as long before it wrote): the retained copies' existence and the removed copies'
frames in managed recovery are read in parallel (``duplicate_user_data_read_workers``) and the
frames kept per recovery file (path, size, modification time) for the server's lifetime; a backup
is read once per identity for the server's lifetime (``duplicate_user_data_backup_cache``); the
retained copies' live Plex data is read by the rating keys the backup names, in multi-item
requests, each confirmed by its media part's path (``duplicate_user_data_live_lookup`` =
``backup_keys_first``; a ``file=`` path lookup only for the rest); the execute reuses the
preview's bound plan when the backups, the settings and the journals' high-water marks are
unchanged (``duplicate_user_data_restore_plan`` = ``reuse_preview``) and still checks each target's
current Plex data (read in batches) and file before writing it. Every plan reports its
``timings`` by phase.

Limitations: Plex has no setter for a play count or a last-played time (the play count is reached
by scrobbles and the last-played time is the carry's), nor an endpoint that adds skips (skips are
recorded and reported, not carried); the API acts for the token's account only (a backup's other
accounts are reported, not restored).
"""

from __future__ import annotations

import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import batched
from pathlib import Path, PureWindowsPath
from stat import S_ISREG
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import select

from beatneat.application.audio_origins import AudioOrigins
from beatneat.application.batch_planning import plan_digest
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.application.over_long_paths import held_path_refusal
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.plex_fields import recording, undo_fields
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexLocalFileProbe,
    PlexPathMapper,
    normalize_plex_path,
    plex_path_match_key,
)
from beatneat.application.write_readiness import record_integrity, write_refusal
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.audio.user_frames import read_user_frames
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import (
    USER_DATA_CARRY_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_playlist_target import choose_playlist_target
from beatneat.domain.genre_policy import GenrePolicy, genre_write_fields
from beatneat.domain.naming import with_visible_filename
from beatneat.domain.plex_user_data import (
    PlexCarryPlan,
    PlexUserData,
    plan_plex_carry,
    with_waiting,
)
from beatneat.domain.user_frames import (
    USER_FRAME_SUFFIXES,
    FramePlanOutcome,
    UserFramePlan,
    UserFrames,
    plan_user_frames,
)

if TYPE_CHECKING:
    from beatneat.automation.duplicate_copy_operations import CarryPlan, PlannedGroup
    from beatneat.automation.service import AutomationService

AUDIT_OPERATION: Final = "library.duplicates.user_data.audit"
PREVIEW_OPERATION: Final = "library.duplicates.user_data.restore.preview"
EXECUTE_OPERATION: Final = "library.duplicates.user_data.restore.execute"
UNDO_OPERATION: Final = "library.duplicates.user_data.restore.undo"
JOURNAL_OPERATION: Final = "library.duplicates.user_data.journal"
MAX_FALLBACK_BACKUPS: Final = 16
_WRITE_CHUNK: Final = 256
MAX_LISTED: Final = 5_000
# Undoing plays replays the retained copy's own plays after /:/unscrobble; beyond this many the
# plays are left as they are (reported).
MAX_UNDO_REPLAYS: Final = 5_000
REFUSAL_MESSAGES: Final[Mapping[str, str]] = {
    "user_data_unreadable": (
        "Plex did not answer, so the removed copies' ratings, plays and tags could not be "
        "recorded. Try again when Plex answers, or choose Carry what can be carried in "
        "Duplicate copies: user data to allow such removals and report what could not be "
        "carried."
    ),
    "user_data_target_not_in_plex": (
        "A removed copy has a Plex rating, plays or tags, but the retained copy that "
        "would receive them is not in Plex; synchronize it and preview again."
    ),
    "user_data_file_unreadable": (
        "A copy's rating and play-count frames could not be read, so they could not be carried."
    ),
    "user_data_write_refused": (
        "The retained copy cannot be written with the removed copy's rating and play-count "
        "frames (see refusal_detail)."
    ),
    "user_data_carry_failed": (
        "The removed copies' user data was not carried to the retained copy; nothing was "
        "removed (what was applied was undone)."
    ),
}
STATUS_MESSAGES: Final[Mapping[str, str]] = {
    "restorable": "The removed copy's user data is missing from the retained copy; the restore "
    "carries it.",
    "nothing_lost": "The removed copy had no rating, plays, tags or rating frames the retained "
    "copy lacks.",
    "shared_identity": "The removed copy shared its Plex identity (guid) with the retained copy: "
    "its rating and plays live on there.",
    "already_restored": "A journaled carry already gave this copy's user data to the retained "
    "copy.",
    "not_in_backup": "The removed copy is not in the Plex database backup (added after it, or "
    "outside the Plex folder mapping).",
    "no_retained_copy": "No copy the removal kept is a current Library file any more.",
    "target_not_in_plex": "The retained copy is not in Plex; synchronize it first.",
}
UNDO_NOTE: Final = (
    "Each transfer is journaled. Undo the removal to reverse its user-data transfers, or "
    "undo a separate user-data restore through its restore run. A rating is restored only "
    "if its transferred value still matches. Play counts are rebuilt from the original "
    "count because Plex cannot subtract plays. The journal records changes for each item."
)
LIMITATIONS: Final = (
    "Plex has no setter for a play count or a last-played time: plays are carried as one "
    "/:/scrobble each (at most 1,000 per retained copy) and the last-played time becomes the "
    "carry's time (the removed copy's own time is in the journal). Plex has no endpoint that adds "
    "skips: skips are recorded and reported, not carried. The Plex API acts for the token's "
    "account (the server owner's)."
)


def _key(path: str | Path) -> str:
    return normalize_path(Path(str(path)))


# 0.7.99: the removed copies' frames in managed recovery, by (path, size,
# modification time): a recovery file never changes, so the audit, the preview and the execute
# read each once for the server's lifetime.
_FRAMES_CACHE: dict[tuple[str, int, int], UserFrames | None] = {}
_FRAMES_CACHE_LOCK = threading.Lock()
_FRAMES_CACHE_LIMIT: Final = 200_000
# The preview's bound plan, per service, reused by the execute (``reuse_preview``): (service id,
# confirmation id) -> (fingerprint, plan); single use, the newest few kept.
_PLAN_CACHE_SIZE: Final = 4
_PLAN_CACHE: dict[tuple[int, str], tuple[dict[str, Any], dict[str, Any]]] = {}
_PLAN_CACHE_LOCK = threading.Lock()


def _same_user_data(planned: PlexUserData | None, now: PlexUserData | None) -> bool:
    """Whether a retained copy's Plex rating, plays and tags are still those the plan saw."""

    if planned is None or now is None:
        return planned is None and now is None
    return (
        planned.user_rating == now.user_rating
        and planned.view_count == now.view_count
        and {kind: sorted(values) for kind, values in planned.tags.items() if values}
        == {kind: sorted(values) for kind, values in now.tags.items() if values}
    )


def clear_user_data_caches() -> None:
    """Forget the frames cache (tests; the backup cache is ``plex_backup_user_data``'s)."""

    with _FRAMES_CACHE_LOCK:
        _FRAMES_CACHE.clear()


def _parallel[T, R](workers: int, call: Callable[[T], R], items: Sequence[T]) -> list[R]:
    """``call`` over ``items`` in order, in up to ``workers`` threads (I/O on network storage)."""

    if workers <= 1 or len(items) <= 1:
        return [call(item) for item in items]
    with ThreadPoolExecutor(
        max_workers=min(workers, len(items)), thread_name_prefix="user-data-read"
    ) as executor:
        return list(executor.map(call, items))


def _recovery_frames(path: str) -> tuple[str, UserFrames | None]:
    """A recovery copy's frames (``frames_source`` and the frames), cached by identity."""

    source = Path(path)
    try:
        stat = source.stat()  # one request on the share: exists, is a file, its identity
    except OSError:
        return "recovery_missing", None
    if not S_ISREG(stat.st_mode):
        return "recovery_missing", None
    identity = (path, int(stat.st_size), int(stat.st_mtime_ns))
    with _FRAMES_CACHE_LOCK:
        if identity in _FRAMES_CACHE:
            frames = _FRAMES_CACHE[identity]
            return ("unreadable" if frames is None else "managed_recovery"), frames
    frames = read_user_frames(source)
    with _FRAMES_CACHE_LOCK:
        if len(_FRAMES_CACHE) >= _FRAMES_CACHE_LIMIT:
            _FRAMES_CACHE.clear()
        _FRAMES_CACHE[identity] = frames
    return ("unreadable" if frames is None else "managed_recovery"), frames


def _cancelled(is_cancelled: Callable[[], bool] | None) -> bool:
    return is_cancelled is not None and bool(is_cancelled())


@dataclass(slots=True)
class TargetCarry:
    """One retained copy and the user data the copies removed for it give it."""

    group_id: str
    target_path: str
    target_reason: str
    removed: list[str] = field(default_factory=list)
    plex_target: PlexUserData | None = None
    plex_removed: dict[str, PlexUserData] = field(default_factory=dict)
    plex_plan: PlexCarryPlan | None = None
    file_target: UserFrames | None = None
    file_removed: dict[str, UserFrames] = field(default_factory=dict)
    frames: FramePlanOutcome | None = None
    write_plan: CarryPlan | None = None
    merged_with_metadata_carry: bool = False
    notes: list[dict[str, Any]] = field(default_factory=list)
    # Past removals: the removal journal entries (operation ids) of the removed copies.
    removal_operations: dict[str, str] = field(default_factory=dict)
    # Set while it is carried.
    carry_id: str | None = None
    write_operation_id: str | None = None
    write_backup_retained: bool | None = None
    metadata_carry_operation_id: str | None = None

    @property
    def plex_changes(self) -> bool:
        return self.plex_plan is not None and not self.plex_plan.empty

    @property
    def frame_plan(self) -> UserFramePlan | None:
        return None if self.frames is None else self.frames.plan

    @property
    def carries(self) -> bool:
        return self.plex_changes or self.frame_plan is not None

    def captured(self, path: str) -> dict[str, Any]:
        """What one removed copy held (its removal journal keeps it)."""

        plex = self.plex_removed.get(path)
        frames = self.file_removed.get(path)
        return {
            "plex": None if plex is None else plex.document(),
            "file_frames": None if frames is None else frames.document(),
        }

    def authority(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "target": self.target_path,
            "removed": sorted(self.removed, key=str.casefold),
            "plex": None
            if not self.plex_changes
            else cast(PlexCarryPlan, self.plex_plan).authority(),
            "frames": None if self.frame_plan is None else self.frame_plan.document(),
            "merged": self.merged_with_metadata_carry,
        }

    def document(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "target_path": self.target_path,
            "target_reason": self.target_reason,
            "removed_paths": list(self.removed),
            "carries": self.carries,
            "plex": None if self.plex_plan is None else self.plex_plan.document(),
            "plex_target": None if self.plex_target is None else self.plex_target.document(),
            "file_frames": None if self.frames is None else self.frames.document(),
            "file_write": (
                "with_metadata_carry"
                if self.merged_with_metadata_carry
                else "frames_only"
                if self.write_plan is not None
                else None
            ),
            "notes": self.notes,
            **({"carry_id": self.carry_id} if self.carry_id else {}),
        }


@dataclass(slots=True)
class _PendingCarry:
    """0.7.99: one carry between its writes and its read-back (the restore reads
    a chunk of targets back in one request)."""

    carry: TargetCarry
    carry_id: str
    run_id: str
    frames_written: bool | None
    applied: dict[str, Any] = field(
        default_factory=lambda: {"rating": None, "plays_added": 0, "tags": {}}
    )
    failures: list[str] = field(default_factory=list)
    current: PlexUserData | None = None
    plex_key: str | None = None


# How many targets the restore's execute writes before reading them back in one request.
_READ_BACK_CHUNK: Final = 100


def _restore_targets(targets: Iterable[TargetCarry], *, live: bool) -> list[TargetCarry]:
    """The complete, ordered scope shared by the digest, preview and execution."""
    return sorted(
        (
            target
            for target in targets
            if target.carries and not (live and target.plex_changes and target.plex_target is None)
        ),
        key=lambda target: target.target_path.casefold(),
    )


class DuplicateUserDataOperations:
    """The user-data carry of duplicate removals, its undo and the restore of past removals."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, USER_DATA_CARRY_SPEC)

    # -- the retained copy that receives a removed copy's user data ------------------------------

    @staticmethod
    def target_of(group: PlannedGroup, member: Any, settings: UserSettings) -> tuple[str, str]:
        """The retained copy and why (``duplicate_copies_user_data_target``)."""

        from beatneat.automation.duplicate_copy_operations import playlist_target

        if settings.duplicate_copies_user_data_target == "same_class":
            successor = group.item.successor_of(member) or group.kept
            return successor.row.path, "same_class"
        return (
            playlist_target(group, member, settings.duplicate_copies_playlist_target),
            "playlist_target",
        )

    # -- planning a removal's carries --------------------------------------------------------------

    def plan_removal(
        self,
        groups: Sequence[PlannedGroup],
        settings: UserSettings,
        *,
        roots: Sequence[Any] | None,
        backup_root: Path | None,
    ) -> dict[str, Any]:
        """Read and plan the carries of every removable group; refuse what cannot be carried
        under ``carry_or_refuse`` (each group's ``user_data`` lists its carries)."""

        mode = settings.duplicate_copies_carry_user_data
        if mode == "off":
            return {"status": "off", "mode": mode}
        candidates = [group for group in groups if group.removable]
        if not candidates:
            return {"status": "not_needed", "mode": mode}
        refuse = mode == "carry_or_refuse"
        carries: dict[str, list[TargetCarry]] = {}
        for group in candidates:
            by_target: dict[str, TargetCarry] = {}
            for member in group.item.removed:
                target, reason = self.target_of(group, member, settings)
                carry = by_target.setdefault(
                    _key(target),
                    TargetCarry(group_id=group.group_id, target_path=target, target_reason=reason),
                )
                carry.removed.append(member.row.path)
            carries[group.group_id] = list(by_target.values())
        by_id = {group.group_id: group for group in candidates}

        def problem(
            group: PlannedGroup, carry: TargetCarry | None, code: str, **detail: Any
        ) -> None:
            note = {"code": code, "message": REFUSAL_MESSAGES[code], **detail}
            if refuse:
                if code not in group.refused:
                    group.refused.append(code)
                group.detail.setdefault("user_data", []).append(note)
            elif carry is not None:
                carry.notes.append(note)
            else:
                group.detail.setdefault("user_data_notes", []).append(note)

        frames_status = self._plan_frames(carries, by_id, settings, problem)
        plex_status = self._plan_plex(carries, by_id, settings, problem)
        writes = 0
        for group_id, items in carries.items():
            group = by_id[group_id]
            for carry in items:
                if carry.frame_plan is None or not group.removable:
                    continue
                written = self._frames_write(group, carry, settings, roots, backup_root)
                if written is not None:
                    problem(group, carry, "user_data_write_refused", refusal=written)
                    if not refuse:
                        carry.frames = replace(
                            cast(FramePlanOutcome, carry.frames),
                            plan=None,
                            not_carried=[
                                *cast(FramePlanOutcome, carry.frames).not_carried,
                                {"reason": "write_refused", "refusal": written},
                            ],
                        )
                else:
                    writes += 1
            # Every carry that gives something, notes something, or whose removed copies held
            # user data (their removal journal records it even when nothing is carried: a shared
            # Plex identity, a rating the kept copy keeps).
            group.user_data = [
                carry
                for carry in items
                if carry.carries
                or carry.notes
                or any(item.has_user_data("all") for item in carry.plex_removed.values())
                or any(not frames.empty for frames in carry.file_removed.values())
            ]
        planned = [carry for items in carries.values() for carry in items if carry.carries]
        return {
            "status": "planned",
            "mode": mode,
            "settings": self.settings_document(settings),
            "plex": plex_status,
            "file_frames": frames_status,
            "targets": len(planned),
            "plex_carries": sum(1 for carry in planned if carry.plex_changes),
            "frame_writes": writes,
        }

    @staticmethod
    def settings_document(settings: UserSettings) -> dict[str, Any]:
        return {
            **({"fill_missing_song_artists": True} if settings.fill_missing_song_artists else {}),
            "duplicate_copies_carry_user_data": settings.duplicate_copies_carry_user_data,
            "duplicate_copies_user_data_target": settings.duplicate_copies_user_data_target,
            "duplicate_copies_user_data_rating": settings.duplicate_copies_user_data_rating,
            "duplicate_copies_user_data_play_counts": (
                settings.duplicate_copies_user_data_play_counts
            ),
            "duplicate_copies_user_data_tags": settings.duplicate_copies_user_data_tags,
            "duplicate_copies_user_data_file_frames": (
                settings.duplicate_copies_user_data_file_frames
            ),
        }

    def _plan_frames(
        self,
        carries: Mapping[str, list[TargetCarry]],
        groups: Mapping[str, PlannedGroup],
        settings: UserSettings,
        problem: Callable[..., None],
    ) -> dict[str, Any]:
        policy = settings.duplicate_copies_user_data_file_frames
        if policy == "off":
            return {"status": "off"}
        read = 0
        with_frames = 0
        for group_id, items in carries.items():
            group = groups[group_id]
            for carry in items:
                removed: list[tuple[str, UserFrames]] = []
                for path in carry.removed:
                    if Path(path).suffix.casefold() not in USER_FRAME_SUFFIXES:
                        continue
                    frames = read_user_frames(Path(path))
                    read += 1
                    if frames is None:
                        problem(group, carry, "user_data_file_unreadable", path=path)
                        continue
                    carry.file_removed[path] = frames
                    if not frames.empty:
                        removed.append((path, frames))
                if not removed:
                    continue
                with_frames += len(removed)
                target_frames = (
                    read_user_frames(Path(carry.target_path))
                    if Path(carry.target_path).suffix.casefold() in USER_FRAME_SUFFIXES
                    else None
                )
                if target_frames is None:
                    if Path(carry.target_path).suffix.casefold() in USER_FRAME_SUFFIXES:
                        problem(group, carry, "user_data_file_unreadable", path=carry.target_path)
                    else:
                        carry.notes.append(
                            {
                                "code": "target_format_keeps_no_frames",
                                "message": "The retained copy's format keeps no rating frames.",
                            }
                        )
                    continue
                carry.file_target = target_frames
                carry.frames = plan_user_frames(
                    target_frames,
                    removed,
                    rating_policy=settings.duplicate_copies_user_data_rating,
                    play_count_policy=settings.duplicate_copies_user_data_play_counts,
                    file_frame_policy=policy,
                )
        return {"status": "read", "files_read": read, "removed_copies_with_frames": with_frames}

    def _plan_plex(
        self,
        carries: Mapping[str, list[TargetCarry]],
        groups: Mapping[str, PlannedGroup],
        settings: UserSettings,
        problem: Callable[..., None],
    ) -> dict[str, Any]:
        from beatneat.automation.rename_user_data import restored_entries, still_waiting

        if not settings.plex_enabled:
            return {"status": "plex_off", "message": "Plex is off; no Plex user data is read."}
        try:
            plex_settings, client, mapper = self._service._configured_plex()
        except ValueError as exc:
            return {"status": "not_configured", "message": str(exc)}
        library_key = str(plex_settings.plex_library_key or "")
        tag_policy = settings.duplicate_copies_user_data_tags

        def read(paths: Sequence[str]) -> tuple[dict[str, str], dict[str, PlexUserData]]:
            found_keys = _rating_keys(client, mapper, library_key, paths)
            found = (
                {
                    item.rating_key: item
                    for item in client.read_user_data(sorted(set(found_keys.values())))
                    if item.rating_key
                }
                if found_keys
                else {}
            )
            return found_keys, found

        # Two passes: the removed copies first; the retained copies only of the carries whose
        # removed copies hold user data (most hold none), so a batch costs Plex half the lookups.
        removed_paths = sorted(
            {path for items in carries.values() for carry in items for path in carry.removed},
            key=str.casefold,
        )
        try:
            keys, data = read(removed_paths)
            # 0.9.10: a song that came back a moment ago can still wait for its own values.
            waiting = still_waiting(restored_entries(self._service.session_factory, removed_paths))
            wanted_targets: list[str] = []
            for items in carries.values():
                for carry in items:
                    for path in carry.removed:
                        now = data.get(keys.get(_key(path)) or "")
                        if (waits := waiting.get(_key(path))) is not None:
                            now = waits if now is None else with_waiting(now, waits)
                        if now is not None:
                            carry.plex_removed[path] = now
                    if any(item.has_user_data("all") for item in carry.plex_removed.values()):
                        wanted_targets.append(carry.target_path)
            if wanted_targets:
                target_keys, target_data = read(sorted(set(wanted_targets), key=str.casefold))
                keys.update(target_keys)
                data.update(target_data)
        except Exception as exc:  # any failure to read: the user data is unknown
            for group_id in carries:
                problem(groups[group_id], None, "user_data_unreadable", error=str(exc)[:300])
            return {"status": "unreadable", "message": str(exc) or type(exc).__name__}
        with_data = 0
        for group_id, items in carries.items():
            group = groups[group_id]
            for carry in items:
                if not any(item.has_user_data(tag_policy) for item in carry.plex_removed.values()):
                    # Nothing to carry from Plex; the captured values still go to the journal.
                    continue
                target_key = keys.get(_key(carry.target_path))
                carry.plex_target = None if target_key is None else data.get(target_key)
                plan = plan_plex_carry(
                    carry.plex_target,
                    list(carry.plex_removed.items()),
                    rating_policy=settings.duplicate_copies_user_data_rating,
                    play_count_policy=settings.duplicate_copies_user_data_play_counts,
                    tag_policy=tag_policy,
                )
                with_data += 1
                if carry.plex_target is None and not plan.empty:
                    problem(
                        group,
                        carry,
                        "user_data_target_not_in_plex",
                        path=carry.target_path,
                        # 0.9.10: the copies that have the data (the desktop names them).
                        removed_paths=[
                            path
                            for path, item in carry.plex_removed.items()
                            if item.has_user_data(tag_policy)
                        ],
                    )
                    continue
                carry.plex_plan = plan
        return {
            "status": "read",
            "items_found": len(data),
            "removed_copies_with_user_data": with_data,
        }

    def _frames_write(
        self,
        group: PlannedGroup,
        carry: TargetCarry,
        settings: UserSettings,
        roots: Sequence[Any] | None,
        backup_root: Path | None,
    ) -> dict[str, Any] | None:
        """Put the frame plan into the group's metadata carry (the same copy) or a frames-only
        write; the refusal when the copy cannot be written."""

        plan = cast(UserFramePlan, carry.frame_plan)
        target = Path(carry.target_path)
        if backup_root is None:
            return {
                "path": str(target),
                "reason": "backup_directory_required",
                "message": "A rating-frame carry needs a backup folder in Safety settings.",
            }
        member = next(
            (
                item
                for item in group.item.kept_members
                if _key(item.row.path) == _key(carry.target_path)
            ),
            None,
        )
        if member is None:
            return {"path": str(target), "reason": "not_retained", "message": "Not a kept copy."}
        if group.carry is not None and _key(group.carry.path) == _key(target):
            values = replace(group.carry.values, user_frames=plan)
            # 0.8.63: the verdict the audit measured in memory, else the saved one.
            integrity_state, integrity_findings = member.verdict()
            refusal = write_refusal(
                target,
                integrity_state=integrity_state,
                integrity_findings=integrity_findings,
                values=values,
                rehearse=settings.rehearse_tag_writes,
            )
            if refusal is not None:
                return refusal.document(target)
            group.carry = replace(group.carry, values=values)
            carry.merged_with_metadata_carry = True
            return None
        if roots is None:
            with self._service.session_factory() as session:
                from beatneat.db.repositories import RootRepository

                roots = RootRepository(session).list_roots()
        built = own_values_plan(
            target,
            plan,
            record_id=member.row.record_id,
            size_bytes=member.row.size_bytes,
            modified_time_ns=member.row.modified_time_ns,
            integrity=(member.row.integrity_state, member.row.integrity_findings),
            roots=roots,
            settings=settings,
            backup_root=backup_root,
            group_id=group.group_id,
            source_path=carry.removed[0],
            recording_id=member.row.recording_id,
        )
        if isinstance(built, dict):
            return built
        carry.write_plan = built
        return None

    # -- applying one carry ------------------------------------------------------------------------

    def apply(
        self,
        carry: TargetCarry,
        *,
        run_id: str,
        origin: str,
        frames_written: bool | None,
        context: Mapping[str, Any] | None = None,
        current: PlexUserData | None = None,
    ) -> dict[str, Any]:
        """Journal ``STARTED``, apply the Plex changes, read them back, journal the outcome
        (0.7.99: ``current``, the target's Plex state read in a batch beforehand)."""

        pending = self._begin(
            carry,
            run_id=run_id,
            origin=origin,
            frames_written=frames_written,
            context=context,
            current=current,
        )
        after: PlexUserData | None = None
        read_error: str | None = None
        if pending.plex_key is not None:
            try:
                settings, client, _mapper = self._service._configured_plex()
                del settings
                (after,) = [
                    item
                    for item in client.read_user_data([pending.plex_key])
                    if item.rating_key == pending.plex_key
                ]
            except (PlexIntegrationError, ValueError) as exc:
                read_error = str(exc)[:200]
        return self._finish(pending, after, read_error)

    def _begin(
        self,
        carry: TargetCarry,
        *,
        run_id: str,
        origin: str,
        frames_written: bool | None,
        context: Mapping[str, Any] | None,
        current: PlexUserData | None,
    ) -> _PendingCarry:
        """Journal ``STARTED`` and apply the Plex changes (no read-back yet)."""

        journal = self._journal()
        carry_id = uuid4().hex
        carry.carry_id = carry_id
        started_details: dict[str, Any] = {
            "origin": origin,
            "group_id": carry.group_id,
            "target_path": carry.target_path,
            "target_reason": carry.target_reason,
            "removed": [
                {
                    "path": path,
                    "removal_operation_id": carry.removal_operations.get(path),
                    **carry.captured(path),
                }
                for path in carry.removed
            ],
            "plex_target": None if carry.plex_target is None else carry.plex_target.document(),
            "plex_plan": None if carry.plex_plan is None else carry.plex_plan.authority(),
            "frames": None if carry.frame_plan is None else carry.frame_plan.document(),
            "file_target": None if carry.file_target is None else carry.file_target.document(),
            "write_operation_id": carry.write_operation_id,
            "write_backup_retained": carry.write_backup_retained,
            "merged_with_metadata_carry": carry.merged_with_metadata_carry,
            "metadata_carry_operation_id": carry.metadata_carry_operation_id,
            **dict(context or {}),
        }
        journal.append(
            NewJournalEvent(
                entry_id=carry_id,
                event_type="STARTED",
                run_id=run_id,
                scope=carry.target_path,
                message=(
                    f"{len(carry.removed)} removed cop(y/ies) give their user data to "
                    f"{Path(carry.target_path).name}."
                ),
                details=_bounded(started_details),
            )
        )
        pending = _PendingCarry(
            carry=carry, carry_id=carry_id, run_id=run_id, frames_written=frames_written
        )
        if frames_written is False:
            pending.failures.append("file_frames_not_written")
        if carry.plex_changes:
            pending.current = self._apply_plex_writes(
                carry, pending.applied, pending.failures, current
            )
            if pending.current is not None:
                pending.plex_key = cast(PlexCarryPlan, carry.plex_plan).target_rating_key
        return pending

    def _finish(
        self, pending: _PendingCarry, after: PlexUserData | None, read_error: str | None
    ) -> dict[str, Any]:
        """Check what Plex reads back (``after``) and journal the carry's outcome."""

        carry = pending.carry
        applied = pending.applied
        failures = pending.failures
        verification: dict[str, Any] = {}
        if pending.plex_key is not None and pending.current is not None:
            plan = cast(PlexCarryPlan, carry.plex_plan)
            if after is None:
                failures.append(f"read_back: {read_error or 'Plex did not list the item'}")
            else:
                verification["rating"] = after.user_rating
                verification["view_count"] = after.view_count
                if applied["rating"] is not None and after.user_rating != plan.rating_after:
                    failures.append("rating_not_read_back")
                if after.view_count < pending.current.view_count + applied["plays_added"]:
                    failures.append("plays_not_read_back")
                for kind, info in applied["tags"].items():
                    have = {value.casefold() for value in after.tags.get(kind, ())}
                    if any(value.casefold() not in have for value in info["added"]):
                        failures.append(f"{kind}_not_read_back")
                if plan.plays_capped:
                    verification["plays_capped"] = True
        frames_written = pending.frames_written
        did = bool(
            applied["rating"] is not None
            or applied["plays_added"]
            or applied["tags"]
            or frames_written
        )
        state = "CARRIED" if not failures else "PARTIAL" if did else "FAILED"
        self._journal().append(
            NewJournalEvent(
                entry_id=pending.carry_id,
                event_type=state,
                run_id=pending.run_id,
                scope=carry.target_path,
                message=(
                    "Carried and read back."
                    if state == "CARRIED"
                    else f"Not everything was carried: {', '.join(failures)}."
                ),
                details=_bounded(
                    {
                        "applied": {**applied, "target_rating_key": _target_key(carry)},
                        "frames_written": frames_written,
                        "write_operation_id": carry.write_operation_id,
                        "failures": failures,
                        "verification": verification,
                    }
                ),
            )
        )
        return {
            "carry_id": pending.carry_id,
            "state": state,
            "target_path": carry.target_path,
            "removed_paths": list(carry.removed),
            "applied": applied,
            "frames_written": frames_written,
            "failures": failures,
            "verification": verification,
        }

    def _apply_plex_writes(
        self,
        carry: TargetCarry,
        applied: dict[str, Any],
        failures: list[str],
        current: PlexUserData | None = None,
    ) -> PlexUserData | None:
        """Apply the rating, plays and tags; the target's state before them (``current``, read
        here unless given: 0.7.99, the restore's batched read), None when it could not be read."""

        plan = cast(PlexCarryPlan, carry.plex_plan)
        key = cast(str, plan.target_rating_key)
        try:
            settings, client, _mapper = self._service._configured_plex()
            library_key = str(settings.plex_library_key or "")
            if current is None:
                (current,) = [
                    item for item in client.read_user_data([key]) if item.rating_key == key
                ]
        except (PlexIntegrationError, ValueError) as exc:
            failures.append(f"plex_unreadable: {str(exc)[:200]}")
            return None
        run = self._service._run_plex_mutation
        if plan.rating_changes:
            try:
                run(client.rate_item, key, plan.rating_after)
                applied["rating"] = {"before": current.user_rating, "after": plan.rating_after}
            except (PlexIntegrationError, ValueError) as exc:
                failures.append(f"rating: {str(exc)[:200]}")
        for _play in range(plan.plays_to_add):
            try:
                run(client.scrobble_item, key)
            except (PlexIntegrationError, ValueError) as exc:
                failures.append(f"plays: {str(exc)[:200]}")
                break
            applied["plays_added"] += 1
        applied["view_count_before"] = current.view_count
        for kind, values in plan.tags_to_add.items():
            present = {value.casefold() for value in current.tags.get(kind, ())}
            new = [value for value in values if value.casefold() not in present]
            if not new:
                continue
            try:
                run(
                    recording(
                        client, self._service.session_factory, str(carry.carry_id)
                    ).add_item_tags,
                    library_key,
                    key,
                    kind,
                    new,
                    existing=list(current.tags.get(kind, ())),
                )
                applied["tags"][kind] = {
                    "added": new,
                    "was_locked": current.locked is not None and kind in current.locked,
                }
            except (PlexIntegrationError, ValueError) as exc:
                failures.append(f"{kind}: {str(exc)[:200]}")
        return current

    # -- undo ----------------------------------------------------------------------------------

    def undo_entries(
        self, carry_ids: Sequence[str], *, restore_run_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Undo these carries (newest first); a carry already undone is reported as such.

        0.9.10: ``restore_run_id``: the restore run that asks. The journal names it, so the
        run's own Undo gives back exactly what this took away."""

        journal = self._journal()
        entries = [
            entry
            for entry in (journal.entry(carry_id) for carry_id in dict.fromkeys(carry_ids))
            if entry is not None
        ]
        entries.sort(key=lambda entry: entry.sequence, reverse=True)
        return [self._undo_one(journal, entry, restore_run_id) for entry in entries]

    def run_carry_ids(self, run_id: str) -> list[str]:
        return [entry.entry_id for entry in self._journal().run_entries(run_id)]

    def _undo_one(
        self, journal: RepairJournal, entry: JournalEntry, restore_run_id: str | None = None
    ) -> dict[str, Any]:
        if entry.state not in {"CARRIED", "PARTIAL", "UNDO_FAILED"}:
            return {"carry_id": entry.entry_id, "result": "nothing_to_undo", "state": entry.state}
        applied = cast(dict[str, Any], entry.outcome.get("applied") or {})
        done = cast(dict[str, Any], entry.outcome.get("undone") or {})
        undone: dict[str, Any] = dict(done)
        failures: list[str] = []
        notes: list[str] = []
        key = applied.get("target_rating_key")
        plex_work = bool(applied.get("rating") or applied.get("plays_added") or applied.get("tags"))
        if plex_work and isinstance(key, str):
            self._undo_plex(
                key,
                applied,
                undone,
                failures,
                notes,
                kept_path=entry.scope,
                operation=entry.entry_id,
            )
        started = entry.started
        operation = started.get("write_operation_id")
        if (
            isinstance(operation, str)
            and operation
            and not started.get("merged_with_metadata_carry")
            and not undone.get("file_write")
        ):
            from beatneat.automation.restore_undo import carry_undo_id

            result = self._service._duplicate_copies()._undo_carry(
                operation,
                undo_operation_id=(
                    carry_undo_id(restore_run_id, operation) if restore_run_id else None
                ),
            )
            if result.get("status") == "undone":
                undone["file_write"] = operation
            else:
                failures.append(f"file_write: {str(result.get('message'))[:200]}")
        elif started.get("merged_with_metadata_carry"):
            notes.append("The rating frames are undone with the metadata carry.")
        event = "UNDONE" if not failures else "UNDO_FAILED"
        journal.append(
            NewJournalEvent(
                entry_id=entry.entry_id,
                event_type=event,
                run_id=entry.run_id,
                scope=entry.scope,
                message="Undone." if not failures else f"The undo failed: {', '.join(failures)}.",
                details=_bounded(
                    {
                        "applied": applied,
                        "undone": undone,
                        "failures": failures,
                        "notes": notes,
                        **({"restore_run_id": restore_run_id} if restore_run_id else {}),
                    }
                ),
            )
        )
        return {
            "carry_id": entry.entry_id,
            "target_path": entry.scope,
            "result": "undone" if not failures else "undo_failed",
            "undone": undone,
            "failures": failures,
            "notes": notes,
        }

    def _undo_plex(
        self,
        key: str,
        applied: Mapping[str, Any],
        undone: dict[str, Any],
        failures: list[str],
        notes: list[str],
        kept_path: str | None = None,
        *,
        operation: str,
    ) -> None:
        """``kept_path``: the kept copy, which can have left Plex and come back since (0.9.10)."""

        from beatneat.automation.restore_undo_plex import everything
        from beatneat.automation.returned_copies import from_returned

        try:
            settings, client, _mapper = self._service._configured_plex()
            library_key = str(settings.plex_library_key or "")
            found = [item for item in client.read_user_data([key]) if item.rating_key == key]
            back = (
                None
                if found or kept_path is None
                else from_returned(self._service.session_factory, kept_path, applied)
            )
            if back is not None and back.key is not None:
                key = back.key
                found = [item for item in client.read_user_data([key]) if item.rating_key == key]
                if found:
                    applied = back.on(found[0], applied)
                    if back.field_operation:
                        operation = back.field_operation
                    undone["target_rating_key"] = key
        except (PlexIntegrationError, ValueError) as exc:
            failures.append(f"plex_unreadable: {str(exc)[:200]}")
            return
        if back is not None and back.unsure is not None:
            failures.append(f"plex_waits: {back.unsure}")
            return
        if not found:
            if back is None:
                undone["plex_gone"] = True
            elif back.from_waiting:
                undone.update(everything(applied), from_waiting=True)
            notes.append(
                "The kept copy waits for Plex; it gets only its own rating, plays and tags."
                if back is not None and back.from_waiting
                else "Plex no longer has the retained copy's item; nothing to undo there."
            )
            undone.update(rating=True, plays=True, tags=True)
            return
        current = found[0]
        run = self._service._run_plex_mutation
        rating = applied.get("rating")
        if isinstance(rating, Mapping) and not undone.get("rating"):
            if current.user_rating == rating.get("after"):
                try:
                    before = rating.get("before")
                    run(client.rate_item, key, None if before is None else float(before))
                    undone["rating"] = True
                    undone["rating_taken_back"] = True
                except (PlexIntegrationError, ValueError) as exc:
                    failures.append(f"rating: {str(exc)[:200]}")
            else:
                notes.append("The rating was changed since the carry; it is left as it is.")
                undone["rating"] = True
        added = int(applied.get("plays_added") or 0)
        if added and not undone.get("plays"):
            wanted = max(0, current.view_count - added)
            if wanted > MAX_UNDO_REPLAYS:
                notes.append(
                    f"The copy has {wanted:,} plays of its own; more than {MAX_UNDO_REPLAYS:,} "
                    "are not replayed, so the carried plays stay."
                )
                undone["plays"] = True
            else:
                try:
                    run(client.unscrobble_item, key)
                    for _play in range(wanted):
                        run(client.scrobble_item, key)
                    undone["plays"] = True
                    undone["view_count"] = wanted
                    undone["plays_taken_back"] = current.view_count - wanted
                except (PlexIntegrationError, ValueError) as exc:
                    failures.append(f"plays: {str(exc)[:200]}")
        tags = applied.get("tags")
        if isinstance(tags, Mapping) and not undone.get("tags"):
            for kind, info in tags.items():
                if not isinstance(info, Mapping):
                    continue
                have = {value.casefold(): value for value in current.tags.get(str(kind), ())}
                present = [
                    have[str(value).casefold()]
                    for value in info.get("added") or []
                    if str(value).casefold() in have
                ]
                if not present:
                    continue
                try:
                    fields = run(
                        undo_fields,
                        self._service.session_factory,
                        client,
                        library_key,
                        operation,
                        only_item=key,
                        only_fields={str(kind)},
                        only_added_tags=present,
                    )
                    if fields["unknown"] or fields["left"]:
                        from beatneat.ui.messages_tools_plex import (
                            PLEX_LOCK_LEFT,
                            PLEX_LOCK_UNKNOWN,
                        )

                        failures.append(
                            f"{kind}: "
                            + (
                                PLEX_LOCK_UNKNOWN()
                                if fields["unknown"]
                                else PLEX_LOCK_LEFT(fields=str(kind))
                            )
                        )
                        continue
                    undone.setdefault("tags_taken_back", {})[str(kind)] = present
                except (PlexIntegrationError, ValueError) as exc:
                    failures.append(f"{kind}: {str(exc)[:200]}")
            if not any(
                item.startswith(("collection", "label", "mood", "genre")) for item in failures
            ):
                undone["tags"] = True

    # -- the journal -----------------------------------------------------------------------------

    def journal(
        self,
        *,
        run_id: str | None = None,
        states: Sequence[str] | None = None,
        limit: int = 200,
        duplicates_run_id: str | None = None,
    ) -> dict[str, Any]:
        """The carries (all runs, or one run_id; states narrows them), read-only.

        0.8.0: ``duplicates_run_id`` (a removal's run id, or a planned run's
        ``batch_run_id``) lists the carries of every removal run it names: a planned run's
        carries are journaled under the batch's own run id."""

        if run_id is not None:
            validate_hex_id(run_id, "run_id")
        if duplicates_run_id is not None:
            validate_hex_id(duplicates_run_id, "duplicates_run_id")
        store = self._journal()
        resolved: list[str] | None = None
        if duplicates_run_id is not None:
            resolved = self.removal_run_ids(duplicates_run_id)
            if run_id is not None:
                resolved = [value for value in resolved if value == run_id]
            found: list[JournalEntry] = []
            for value in resolved:
                found.extend(store.list_recent(limit=int(limit), run_id=value, states=states))
            found.sort(key=lambda entry: entry.last_sequence, reverse=True)
            entries: Sequence[JournalEntry] = tuple(found[: int(limit)])
        else:
            entries = store.list_recent(limit=int(limit), run_id=run_id, states=states)
        return {
            "read_only": True,
            "runs": store.runs(limit=50) if run_id is None and duplicates_run_id is None else [],
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "run_id": run_id,
            # 0.8.0: the removal runs a duplicates run id named.
            "duplicates_run_id": duplicates_run_id,
            "journal_run_ids": resolved,
            "states": None if states is None else list(states),
            "undo": {"note": UNDO_NOTE},
            "limitations": LIMITATIONS,
        }

    def removal_run_ids(self, duplicates_run_id: str) -> list[str]:
        """0.8.0: the removal runs whose carries are journaled under their own run
        id: the id itself, and every run whose removals journaled it as their planned run
        (``duplicate_batch_run_id``) or whose carries name it."""

        from beatneat.db.duplicate_recovery_repository import payload_path
        from beatneat.db.models import DuplicateRecoveryEventModel

        found: dict[str, None] = {duplicates_run_id: None}
        with self._service.session_factory() as session:
            for (value,) in session.execute(
                select(payload_path("$.details.duplicate_run_id"))
                .where(
                    DuplicateRecoveryEventModel.transaction_kind == "library_delete",
                    payload_path("$.details.duplicate_batch_run_id") == duplicates_run_id,
                )
                .distinct()
            ):
                if isinstance(value, str) and value:
                    found[value] = None
        return list(found)

    def carried_removed_paths(self) -> dict[str, str]:
        """Removed copies whose user data a carry gave (not undone): path -> carry id."""

        found: dict[str, str] = {}
        journal = self._journal()
        before = None
        while page := journal.recent_page(limit=5_000, run_id=None, before=before):
            for entry in page:
                if entry.state not in {"CARRIED", "PARTIAL", "UNDO_FAILED"}:
                    continue
                for item in entry.started.get("removed") or []:
                    if isinstance(item, Mapping) and isinstance(item.get("path"), str):
                        found.setdefault(_key(str(item["path"])), entry.entry_id)
            if len(page) < 5_000:
                break
            before = page[-1].last_sequence
        return found

    # -- past removals ---------------------------------------------------------------------------

    def _retro_plan(
        self,
        *,
        backup_path: Path,
        account_id: int,
        run_ids: Sequence[str] | None,
        is_cancelled: Callable[[], bool] | None,
        fallback_backup_paths: Sequence[Path] = (),
    ) -> dict[str, Any]:
        from beatneat.application.plex_backup_user_data import (
            backup_identity,
            match_key,
            read_backup_user_data_cached,
            resolve_backup_path,
        )
        from beatneat.automation.playlist_repair_operations import DuplicatePlaylistRepair

        started = time.monotonic()
        timings: dict[str, float] = {}
        phase = [started]

        def lap(name: str) -> None:
            now = time.monotonic()
            timings[name] = round(now - phase[0], 3)
            phase[0] = now

        settings = self._service._settings()
        workers = int(settings.duplicate_user_data_read_workers)
        if not settings.plex_windows_root or not settings.plex_server_root:
            raise ValueError(
                "Configure the Windows and Plex music roots in Settings first so the "
                "backup's Plex paths map to Library paths."
            )
        mapper = PlexPathMapper(settings.plex_windows_root, settings.plex_server_root)
        wanted_runs = None if run_ids is None else {str(value) for value in run_ids}
        for value in wanted_runs or ():
            validate_hex_id(value, "run_ids")
        repair = DuplicatePlaylistRepair(self._service)
        removals = {
            key: removal
            for key, removal in repair.removals().items()
            if wanted_runs is None
            or removal.run_id in wanted_runs
            or (removal.batch_run_id is not None and removal.batch_run_id in wanted_runs)
        }
        origins = AudioOrigins(self._service.session_factory)
        group_retained = repair._group_retained(removals, origins)
        candidates = sorted(
            {
                copy.path
                for removal in removals.values()
                for copy in group_retained.get((removal.run_id, removal.group_id), [])
            },
            key=str.casefold,
        )
        current = repair._current_files(candidates) if candidates else {}
        carried = self.carried_removed_paths()
        lap("removals")
        # 0.7.99: each current retained copy's existence once, in parallel (a stat
        # on the network share each; otherwise tens of thousands one after the other).
        present_paths = sorted({str(value["path"]) for value in current.values()})
        present = {
            _key(path)
            for path, exists in zip(
                present_paths, _parallel(workers, os.path.exists, present_paths), strict=True
            )
            if exists
        }
        lap("retained_copies")
        items: list[dict[str, Any]] = []
        targets: dict[str, TargetCarry] = {}
        for key, removal in sorted(removals.items(), key=lambda pair: pair[1].path.casefold()):
            # 0.7.99: each retained copy in the inventory's current spelling, not
            # the removal journal's (example: a case-only rename after the
            # removal, "Reflections Of My Life" -> "Reflections of My Life", failed the
            # restore's execution snapshot).
            retained = [
                replace(copy, path=str(current[_key(copy.path)]["path"]))
                for copy in group_retained.get((removal.run_id, removal.group_id), [])
                if _key(copy.path) in current and _key(copy.path) in present
            ]
            successor = removal.kept_path
            if successor and _key(successor) not in current:
                successor = None
            elif successor:
                successor = str(current[_key(successor)]["path"])
            if settings.duplicate_copies_user_data_target == "same_class":
                choice = choose_playlist_target(
                    "same_class",
                    successor=successor,
                    retained=retained,
                    removed_class=origins.format_class(removal.path),
                )
            else:
                choice = choose_playlist_target(
                    settings.duplicate_copies_playlist_target,
                    successor=successor,
                    retained=retained,
                    removed_class=origins.format_class(removal.path),
                )
            item: dict[str, Any] = {
                "removed_path": removal.path,
                "removal_operation_id": removal.operation_id,
                "run_id": removal.run_id,
                "group_id": removal.group_id,
                "destination": removal.destination,
                "recovery_path": removal.recovery_path,
                "target_path": choice.path,
                "target_reason": choice.reason,
            }
            items.append(item)
            if key in carried:
                item["status"] = "already_restored"
                item["carry_id"] = carried[key]
                continue
            if choice.path is None:
                item["status"] = "no_retained_copy"
                continue
            target = targets.setdefault(
                _key(choice.path),
                TargetCarry(
                    group_id=removal.group_id,
                    target_path=choice.path,
                    target_reason=choice.reason,
                ),
            )
            target.removed.append(removal.path)
            target.removal_operations[removal.path] = removal.operation_id
            item["_target"] = _key(choice.path)
        if _cancelled(is_cancelled):
            return {"cancelled": True}
        wanted = sorted(
            {path for target in targets.values() for path in (*target.removed, target.target_path)},
            key=str.casefold,
        )
        # The backup first; a removed copy it lacks (removed and purged before it was taken) is
        # looked up in each fallback backup in order (older backups). The 0.7.98 merge: a bare
        # file name is a backup in plex_database_folder (part B's machine-local setting).
        backups = [
            resolve_backup_path(item, settings.plex_database_folder)
            for item in (backup_path, *fallback_backup_paths)
        ]
        found: dict[str, PlexUserData] = {}
        styles: dict[str, tuple[str, ...]] = {}
        source_of: dict[str, str] = {}
        facts: list[dict[str, Any]] = []
        for number, source in enumerate(backups):
            missing = [path for path in wanted if match_key(path) not in found]
            read = read_backup_user_data_cached(
                source,
                missing if number else wanted,
                to_windows=mapper.to_windows,
                mapping=f"{settings.plex_windows_root}|{settings.plex_server_root}",
                account_id=account_id,
                library_folder=self._service.paths.data_dir,
                cache=settings.duplicate_user_data_backup_cache == "server_lifetime",
            )
            facts.append({**read.facts, **backup_identity(source), "found": len(read.user_data)})
            for key, entry in read.user_data.items():
                if key not in found:
                    found[key] = entry
                    source_of[key] = source.name
            for key, listed in read.styles.items():
                styles.setdefault(key, listed)
        # Only the retained copies of removed copies that held user data are read from Plex (few
        # removals have any): a lookup costs Plex a pass over its media parts.
        needing_live = [
            target
            for target in targets.values()
            if any(
                (data := found.get(match_key(path))) is not None and data.has_user_data("all")
                for path in target.removed
            )
        ]
        lap("backup_read")
        live, live_status = self._live_targets(needing_live, settings, found=found)
        live_status["targets_looked_up"] = len(needing_live)
        lap("live_plex")
        frame_policy = settings.duplicate_copies_user_data_file_frames
        by_target_items: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            if "_target" in item:
                by_target_items.setdefault(item["_target"], []).append(item)
        for target_key, target in targets.items():
            target.plex_target = live.get(target_key) if live_status["live"] else None
            if not live_status["live"]:
                target.plex_target = found.get(match_key(target.target_path))
            for path in target.removed:
                data = found.get(match_key(path))
                if data is not None:
                    target.plex_removed[path] = data
            if target.plex_removed:
                target.plex_plan = plan_plex_carry(
                    target.plex_target,
                    list(target.plex_removed.items()),
                    rating_policy=settings.duplicate_copies_user_data_rating,
                    play_count_policy=settings.duplicate_copies_user_data_play_counts,
                    tag_policy=settings.duplicate_copies_user_data_tags,
                )
        if frame_policy != "off":
            # 0.7.99: every removed copy's frames in parallel, cached by identity.
            recovery = sorted(
                {
                    str(item["recovery_path"])
                    for item in items
                    if "_target" in item
                    and item.get("destination") == "managed_recovery"
                    and item.get("recovery_path")
                    and Path(str(item["recovery_path"])).suffix.casefold()
                    == Path(str(item["removed_path"])).suffix.casefold()
                }
            )
            frames_read = dict(
                zip(recovery, _parallel(workers, _recovery_frames, recovery), strict=True)
            )
            for target_key, target in targets.items():
                self._retro_frames(
                    target, by_target_items.get(target_key, []), settings, frames_read
                )
        lap("frames")
        roots: Sequence[Any] | None = None
        backup_root = settings_backup_root(settings)
        for target_key, target in targets.items():
            plan_items = by_target_items.get(target_key, [])
            missing_in_plex = (
                live_status["live"] and target.plex_changes and target.plex_target is None
            )
            if target.frame_plan is not None:
                if roots is None:
                    from beatneat.db.repositories import RootRepository

                    with self._service.session_factory() as session:
                        roots = RootRepository(session).list_roots()
                built = self._retro_write(target, settings, roots, backup_root)
                if isinstance(built, dict):
                    target.notes.append({"code": "user_data_write_refused", "refusal": built})
                    target.frames = replace(cast(FramePlanOutcome, target.frames), plan=None)
                else:
                    target.write_plan = built
            for item in plan_items:
                path = str(item["removed_path"])
                data = target.plex_removed.get(path)
                frames = target.file_removed.get(path)
                item["removed_plex"] = None if data is None else data.document()
                item["removed_frames"] = None if frames is None else frames.document()
                item["target_plex"] = (
                    None if target.plex_target is None else target.plex_target.document()
                )
                contributes = self._contributes(target, path, data, frames, settings)
                if data is None and frames is None:
                    item["status"] = "not_in_backup"
                elif missing_in_plex and data is not None and contributes:
                    item["status"] = "target_not_in_plex"
                elif contributes:
                    item["status"] = "restorable"
                elif (
                    data is not None
                    and target.plex_target is not None
                    and data.guid
                    and target.plex_target.guid
                    and data.guid.casefold() == target.plex_target.guid.casefold()
                    and data.has_user_data(settings.duplicate_copies_user_data_tags)
                ):
                    item["status"] = "shared_identity"
                else:
                    item["status"] = "nothing_lost"
                if target.plex_plan is not None:
                    item["plex_plan"] = target.plex_plan.document()
                if target.frames is not None:
                    item["frames_plan"] = target.frames.document()
                item["styles_not_carried"] = list(styles.get(match_key(path), ()))
                item["backup"] = source_of.get(match_key(path))
        for item in items:
            item.pop("_target", None)
            item["message"] = STATUS_MESSAGES[str(item["status"])]
        bound = _restore_targets(targets.values(), live=live_status["live"])
        authority = {
            "operation": "library.duplicates.user_data.restore",
            "backup": [backup_identity(source) for source in backups],
            "account_id": account_id,
            "run_ids": None if wanted_runs is None else sorted(wanted_runs),
            "settings": self.settings_document(settings),
            "targets": [target.authority() for target in bound],
        }
        statuses = Counter(str(item["status"]) for item in items)
        lap("plan")
        return {
            "items": items,
            "targets": targets,
            "bound": bound,
            "timings": timings,
            "confirmation_id": plan_digest(authority) if bound else None,
            "backup": facts[0],
            "fallback_backups": facts[1:],
            "plex": live_status,
            "counts": {
                "removals_not_restored": len(removals),
                **{status: int(statuses.get(status, 0)) for status in STATUS_MESSAGES},
                "targets": len(targets),
                "actionable_targets": len(bound),
                "bound_targets": len(bound),
                "rated": sum(
                    1
                    for item in items
                    if item["status"] == "restorable"
                    and (item.get("removed_plex") or {}).get("user_rating")
                ),
                "played": sum(
                    1
                    for item in items
                    if item["status"] == "restorable"
                    and int((item.get("removed_plex") or {}).get("view_count") or 0) > 0
                ),
            },
            "settings": self.settings_document(settings),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    @staticmethod
    def _contributes(
        target: TargetCarry,
        path: str,
        data: PlexUserData | None,
        frames: UserFrames | None,
        settings: UserSettings,
    ) -> bool:
        """Whether this removed copy gives the target something it lacks."""

        if data is not None and target.plex_plan is not None and not target.plex_plan.empty:
            single = plan_plex_carry(
                target.plex_target,
                [(path, data)],
                rating_policy=settings.duplicate_copies_user_data_rating,
                play_count_policy=settings.duplicate_copies_user_data_play_counts,
                tag_policy=settings.duplicate_copies_user_data_tags,
            )
            if not single.empty:
                return True
        if frames is not None and target.frame_plan is not None and target.file_target is not None:
            single_frames = plan_user_frames(
                target.file_target,
                [(path, frames)],
                rating_policy=settings.duplicate_copies_user_data_rating,
                play_count_policy=settings.duplicate_copies_user_data_play_counts,
                file_frame_policy=settings.duplicate_copies_user_data_file_frames,
            )
            if single_frames.plan is not None:
                return True
        return False

    def _retro_frames(
        self,
        target: TargetCarry,
        items: Sequence[dict[str, Any]],
        settings: UserSettings,
        frames_read: Mapping[str, tuple[str, UserFrames | None]] | None = None,
    ) -> None:
        """The removed copies' frames from managed recovery (read-only), and the plan; 0.7.99:
        ``frames_read`` holds the reads the plan made in parallel."""

        removed: list[tuple[str, UserFrames]] = []
        for item in items:
            path = str(item["removed_path"])
            recovery = item.get("recovery_path")
            if item.get("destination") != "managed_recovery" or not recovery:
                item["frames_source"] = "recycle_bin" if item.get("destination") else None
                continue
            source = Path(str(recovery))
            if source.suffix.casefold() != Path(path).suffix.casefold():
                item["frames_source"] = "recovery_suffix_differs"
                continue
            known = None if frames_read is None else frames_read.get(str(recovery))
            frames_source, frames = known if known is not None else _recovery_frames(str(recovery))
            if frames is None:
                item["frames_source"] = frames_source
                continue
            item["frames_source"] = "managed_recovery"
            target.file_removed[path] = frames
            if not frames.empty:
                removed.append((path, frames))
        if not removed:
            return
        if Path(target.target_path).suffix.casefold() not in USER_FRAME_SUFFIXES:
            target.notes.append({"code": "target_format_keeps_no_frames"})
            return
        target_frames = read_user_frames(Path(target.target_path))
        if target_frames is None:
            target.notes.append({"code": "user_data_file_unreadable", "path": target.target_path})
            return
        target.file_target = target_frames
        target.frames = plan_user_frames(
            target_frames,
            removed,
            rating_policy=settings.duplicate_copies_user_data_rating,
            play_count_policy=settings.duplicate_copies_user_data_play_counts,
            file_frame_policy=settings.duplicate_copies_user_data_file_frames,
        )

    def _retro_write(
        self,
        target: TargetCarry,
        settings: UserSettings,
        roots: Sequence[Any],
        backup_root: Path | None,
    ) -> CarryPlan | dict[str, Any]:
        path = Path(target.target_path)
        if backup_root is None:
            return {
                "path": str(path),
                "reason": "backup_directory_required",
                "message": "A rating-frame carry needs a backup folder in Safety settings.",
            }
        with self._service.session_factory() as session:
            row = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(path)
                )
            )
            facts = (
                None
                if row is None
                else (
                    int(row.id),
                    int(row.size_bytes),
                    int(row.modified_time_ns),
                    # 0.8.63: an outdated verdict is judged again in memory.
                    *record_integrity(row),
                )
            )
            spelled = path if row is None else row.path
        if facts is None:
            return {"path": str(path), "reason": "not_current_inventory", "message": "Not scanned."}
        # 0.7.99: the write names the file as the inventory spells it now.
        path = Path(str(spelled))
        return own_values_plan(
            path,
            cast(UserFramePlan, target.frame_plan),
            record_id=facts[0],
            size_bytes=facts[1],
            modified_time_ns=facts[2],
            integrity=(facts[3], facts[4]),
            roots=roots,
            settings=settings,
            backup_root=backup_root,
            group_id=target.group_id,
            source_path=target.removed[0],
            recording_id=None,
        )

    def _live_targets(
        self,
        targets: Sequence[TargetCarry],
        settings: UserSettings,
        *,
        found: Mapping[str, PlexUserData] | None = None,
    ) -> tuple[dict[str, PlexUserData], dict[str, Any]]:
        """The retained copies' current Plex user data by normalized path.

        0.7.99: under ``duplicate_user_data_live_lookup`` = ``backup_keys_first``
        each target the backup names (``found``: its rating key then) is read by that key in
        multi-item requests and kept only when the item's media part is still the target's file;
        the others get the ``file=`` path lookup as before (``paths``: all of them)."""

        from beatneat.application.plex_backup_user_data import match_key

        if not settings.plex_enabled:
            return {}, {"live": False, "status": "plex_off"}
        try:
            plex_settings, client, mapper = self._service._configured_plex()
        except ValueError as exc:
            return {}, {"live": False, "status": "not_configured", "message": str(exc)}
        live: dict[str, PlexUserData] = {}
        by_backup_key = 0
        rest = list(targets)
        try:
            reader = getattr(client, "read_user_data_with_parts", None)
            if (
                found
                and callable(reader)
                and settings.duplicate_user_data_live_lookup == "backup_keys_first"
            ):
                wanted: dict[str, str] = {}
                for target in targets:
                    known = found.get(match_key(target.target_path))
                    if known is not None and known.rating_key:
                        wanted[known.rating_key] = _key(target.target_path)
                for data, parts in reader(sorted(wanted)) if wanted else ():
                    target_key = wanted.get(str(data.rating_key))
                    if target_key is None:
                        continue
                    for part in parts:
                        local = mapper.to_windows(part)
                        if local is not None and _key(str(local)) == target_key:
                            live[target_key] = data
                            by_backup_key += 1
                            break
                rest = [target for target in targets if _key(target.target_path) not in live]
            paths = [target.target_path for target in rest]
            keys = _rating_keys(client, mapper, str(plex_settings.plex_library_key or ""), paths)
            data_by_key = (
                {
                    item.rating_key: item
                    for item in client.read_user_data(sorted(set(keys.values())))
                    if item.rating_key
                }
                if keys
                else {}
            )
        except Exception as exc:  # any failure to read: the targets are not live
            return {}, {"live": False, "status": "unreadable", "message": str(exc)[:300]}
        live.update({path: data_by_key[key] for path, key in keys.items() if key in data_by_key})
        return live, {
            "live": True,
            "status": "read",
            "targets_in_plex": len(live),
            "read_by_backup_key": by_backup_key,
            "looked_up_by_path": len(rest),
        }

    def _retro_document(
        self, plan: Mapping[str, Any], items: Sequence[dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "read_only": True,
            "backup": plan["backup"],
            "fallback_backups": plan["fallback_backups"],
            "plex": plan["plex"],
            "counts": plan["counts"],
            "settings": plan["settings"],
            "items": list(items),
            "statuses": dict(STATUS_MESSAGES),
            "limitations": LIMITATIONS,
            "elapsed_seconds": plan["elapsed_seconds"],
            "timings": plan.get("timings"),
        }

    def audit(
        self,
        *,
        backup_path: Path,
        fallback_backup_paths: Sequence[Path] = (),
        account_id: int = 1,
        run_ids: Sequence[str] | None = None,
        statuses: Sequence[str] | None = None,
        limit: int = 500,
        offset: int = 0,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Read-only: each removed copy's lost user data, from the backup (see the module)."""

        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_LISTED:
            raise ValueError(f"limit is 1-{MAX_LISTED:,}.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        wanted = None if statuses is None else set(statuses)
        if wanted is not None and not wanted <= set(STATUS_MESSAGES):
            raise ValueError(f"statuses holds values of: {', '.join(STATUS_MESSAGES)}.")
        plan = self._retro_plan(
            backup_path=backup_path,
            account_id=account_id,
            run_ids=run_ids,
            is_cancelled=is_cancelled,
            fallback_backup_paths=fallback_backup_paths,
        )
        if plan.get("cancelled"):
            return {"cancelled": True, "read_only": True, "items": []}
        if progress is not None:
            progress(1, 1, "Removals compared with the Plex backup.")
        items = [
            item
            for item in cast(list[dict[str, Any]], plan["items"])
            if wanted is None or item["status"] in wanted
        ]
        listed = items[int(offset) : int(offset) + int(limit)]
        document = self._retro_document(plan, listed)
        document.update(
            count=len(listed),
            matching=len(items),
            offset=int(offset),
            limit=int(limit),
            truncated=int(offset) + int(limit) < len(items),
            next_step=(
                "Preview restoring ratings and plays from the same backup, then confirm the "
                "preview."
                if plan["bound"]
                else None
            ),
        )
        return document

    def preview(
        self,
        *,
        backup_path: Path,
        fallback_backup_paths: Sequence[Path] = (),
        account_id: int = 1,
        run_ids: Sequence[str] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Bind every retained copy's restore into a confirmation id (read-only)."""

        plan = self._retro_plan(
            backup_path=backup_path,
            account_id=account_id,
            run_ids=run_ids,
            is_cancelled=is_cancelled,
            fallback_backup_paths=fallback_backup_paths,
        )
        if plan.get("cancelled"):
            return {"cancelled": True, "read_only": True}
        if progress is not None:
            progress(1, 1, "Restore planned.")
        bound = cast(list[TargetCarry], plan["bound"])
        settings = self._service._settings()
        if plan["confirmation_id"] and settings.duplicate_user_data_restore_plan == "reuse_preview":
            fingerprint = self._fingerprint(
                backup_path, fallback_backup_paths, account_id, run_ids, settings
            )
            with _PLAN_CACHE_LOCK:
                _PLAN_CACHE[(id(self._service), str(plan["confirmation_id"]))] = (
                    fingerprint,
                    plan,
                )
                while len(_PLAN_CACHE) > _PLAN_CACHE_SIZE:
                    _PLAN_CACHE.pop(next(iter(_PLAN_CACHE)))
        items = [
            item
            for item in cast(list[dict[str, Any]], plan["items"])
            if item["status"] == "restorable"
        ]
        document = self._retro_document(plan, items)
        document.update(
            confirmation_id=plan["confirmation_id"],
            preview_id=plan["confirmation_id"],
            targets=[target.document() for target in bound],
            target_count=len(bound),
            truncated=int(plan["counts"]["actionable_targets"]) > len(bound),
            effects=(
                "Per retained copy: the rating frames the removed copies had are written first "
                "(through the metadata transaction: verified backup kept, staged copy, "
                "verification, journal), then the Plex rating is set, one play is counted per "
                "play to carry and the collections and labels are added, read back and "
                "journaled. " + UNDO_NOTE
            ),
            next_step=("Confirm this restore preview with the same backup." if bound else None),
        )
        return document

    def execute(
        self,
        *,
        backup_path: Path,
        fallback_backup_paths: Sequence[Path] = (),
        confirmation_id: str,
        account_id: int = 1,
        run_ids: Sequence[str] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Re-plan (any change refuses), then carry each retained copy's restore, journaled.

        0.7.99: under ``duplicate_user_data_restore_plan`` = ``reuse_preview`` the
        preview's bound plan is used again when its backups (path, size, modification time),
        account, runs, settings and the removal and carry journals' high-water marks are
        unchanged; every target's current Plex data (read in batches) must still be what the plan
        saw, and a frames write still checks the file, before anything is written."""

        started = time.monotonic()
        settings = self._service._settings()
        plan: dict[str, Any] | None = None
        reused = False
        if settings.duplicate_user_data_restore_plan == "reuse_preview":
            with _PLAN_CACHE_LOCK:
                cached = _PLAN_CACHE.pop((id(self._service), str(confirmation_id)), None)
            if cached is not None and cached[0] == self._fingerprint(
                backup_path, fallback_backup_paths, account_id, run_ids, settings
            ):
                plan, reused = cached[1], True
        if plan is None:
            plan = self._retro_plan(
                backup_path=backup_path,
                account_id=account_id,
                run_ids=run_ids,
                is_cancelled=is_cancelled,
                fallback_backup_paths=fallback_backup_paths,
            )
        if plan.get("cancelled"):
            return {"cancelled": True, "status": "cancelled"}
        if not plan["bound"]:
            raise ValueError("Nothing to restore; no removed copy's user data is missing now.")
        if plan["confirmation_id"] != confirmation_id:
            raise ValueError(
                "The removals, the backup, the retained copies or the settings changed since the "
                "preview; nothing was changed. Preview again."
            )
        bound = cast(list[TargetCarry], plan["bound"])
        currents: dict[str, PlexUserData] = {}
        changed: set[str] = set()
        if any(target.plex_changes for target in bound):
            _plex_settings, client, _mapper = self._service._configured_plex(
                validate_connection=True
            )
            # 0.7.99: every target's current Plex data in multi-item requests (one
            # per 100 targets instead of one per target), checked against the plan.
            keys = sorted(
                {
                    str(target.plex_plan.target_rating_key)
                    for target in bound
                    if target.plex_changes and target.plex_plan is not None
                }
            )
            currents = {
                str(item.rating_key): item
                for item in client.read_user_data(keys)
                if item.rating_key
            }
            for target in bound:
                if not target.plex_changes or target.plex_plan is None:
                    continue
                now = currents.get(str(target.plex_plan.target_rating_key))
                if not _same_user_data(target.plex_target, now):
                    changed.add(_key(target.target_path))
        run_id = uuid4().hex
        written: dict[str, bool] = {}
        results: list[dict[str, Any]] = []
        tally: Counter[str] = Counter()
        stopped: str | None = None
        pending: list[_PendingCarry] = []

        def read_back() -> None:
            """0.7.99: the chunk's targets read back in one request."""

            keys = sorted({item.plex_key for item in pending if item.plex_key is not None})
            after: dict[str, PlexUserData] = {}
            error: str | None = None
            if keys:
                try:
                    _plex_settings, client, _mapper = self._service._configured_plex()
                    after = {
                        str(item.rating_key): item
                        for item in client.read_user_data(keys)
                        if item.rating_key
                    }
                except (PlexIntegrationError, ValueError) as exc:
                    error = str(exc)[:200]
            for item in pending:
                result = self._finish(
                    item, None if item.plex_key is None else after.get(item.plex_key), error
                )
                tally[str(result["state"])] += 1
                results.append(result)
            pending.clear()

        for number, target in enumerate(bound, start=1):
            # Finish the journal for every frame already written before honouring a stop.
            if (number - 1) % _WRITE_CHUNK == 0:
                read_back()
                if _cancelled(is_cancelled):
                    stopped = "cancelled"
                    break
                part = bound[number - 1 : number - 1 + _WRITE_CHUNK]
                writable = [t for t in part if _key(t.target_path) not in changed]
                written = self._write_frames(writable, settings, None)
            if _key(target.target_path) in changed:
                tally["SKIPPED"] += 1
                results.append(
                    {
                        "state": "SKIPPED",
                        "reason": "target_changed_since_preview",
                        "target_path": target.target_path,
                        "removed_paths": list(target.removed),
                        "message": (
                            "The retained copy's Plex rating, plays or tags changed since the "
                            "preview; nothing was carried to it. Preview again."
                        ),
                    }
                )
                continue
            frames_written = (
                None if target.write_plan is None else written.get(_key(target.target_path))
            )
            pending.append(
                self._begin(
                    target,
                    run_id=run_id,
                    origin="restore",
                    frames_written=frames_written,
                    context={"backup": plan["backup"].get("name"), "account_id": account_id},
                    current=(
                        None
                        if target.plex_plan is None
                        else currents.get(str(target.plex_plan.target_rating_key))
                    ),
                )
            )
            if len(pending) >= _READ_BACK_CHUNK:
                read_back()
            if progress is not None:
                progress(number, len(bound), Path(target.target_path).name)
        read_back()
        carried = int(tally.get("CARRIED", 0)) + int(tally.get("PARTIAL", 0))
        return {
            "status": (
                "cancelled"
                if stopped
                else "failed"
                if not carried
                else "partial"
                if tally.get("PARTIAL") or tally.get("FAILED") or tally.get("SKIPPED")
                else "completed"
            ),
            "stop_reason": stopped,
            # 0.7.99: whether the preview's bound plan was used again, and the
            # plan's phase timings (the preview's when reused).
            "reused_plan": reused,
            "plan_timings": plan.get("timings"),
            "run_id": run_id,
            "operation_id": run_id,
            "confirmation_id": confirmation_id,
            "counts": dict(tally),
            "items": results,
            "undo": {
                "available": carried > 0,
                "operation": UNDO_OPERATION,
                "operation_id": run_id,
                "note": UNDO_NOTE,
            },
            "limitations": LIMITATIONS,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _fingerprint(
        self,
        backup_path: Path,
        fallback_backup_paths: Sequence[Path],
        account_id: int,
        run_ids: Sequence[str] | None,
        settings: UserSettings,
    ) -> dict[str, Any]:
        """0.7.99: what the preview's plan depends on beyond each target's state:
        the backups' identities, the account, the runs, the settings, and the removal and carry
        journals' high-water marks (a removal, restore or carry since the preview replans)."""

        from sqlalchemy import text

        from beatneat.application.plex_backup_user_data import (
            backup_identity,
            resolve_backup_path,
        )

        backups = [
            backup_identity(resolve_backup_path(item, settings.plex_database_folder))
            for item in (backup_path, *fallback_backup_paths)
        ]
        with self._service.session_factory() as session:
            removals = session.execute(
                text("SELECT max(sequence) FROM duplicate_recovery_events")
            ).scalar()
            carries = session.execute(
                text(f"SELECT max(rowid) FROM {USER_DATA_CARRY_SPEC.table}")  # nosec B608
            ).scalar()
        return {
            "backups": backups,
            "account_id": account_id,
            "run_ids": None if run_ids is None else sorted(run_ids),
            "settings": {
                **self.settings_document(settings),
                "duplicate_copies_playlist_target": settings.duplicate_copies_playlist_target,
                "duplicate_user_data_live_lookup": settings.duplicate_user_data_live_lookup,
                "plex_windows_root": settings.plex_windows_root,
                "plex_server_root": settings.plex_server_root,
                "backup_directory": settings.backup_directory,
                "frames_only_backup": settings.frames_only_backup,
                "backup_strategy": settings.backup_strategy,
            },
            "journals": [removals, carries],
        }

    def _write_frames(
        self,
        targets: Sequence[TargetCarry],
        settings: UserSettings,
        progress: Callable[[int, int, str], None] | None,
    ) -> dict[str, bool]:
        """The frames-only writes of these targets (one isolating batch); written or not."""

        from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
        from beatneat.application.metadata_mutation import MetadataMutationError
        from beatneat.automation.isolated_writes import WriteOutcome, stop_document

        plans = [target.write_plan for target in targets if target.write_plan is not None]
        if not plans:
            return {}
        backup_root = settings_backup_root(settings)
        if backup_root is None:
            return {_key(plan.path): False for plan in plans}
        done: dict[str, str] = {}
        writer = self._service._duplicate_copies()._writer()
        # One metadata transaction writes at most 256 files: the plans go in chunks.
        for start in range(0, len(plans), _WRITE_CHUNK):
            chunk = plans[start : start + _WRITE_CHUNK]
            try:
                outcome = writer.write_isolating(chunk, backup_root, settings, progress)
            except (MetadataMutationError, BulkMetadataMutationError) as exc:
                outcome = WriteOutcome(stop=stop_document(exc, recovery_required=False))
            for entry in cast(list[dict[str, Any]], outcome.written["files"]):
                done[_key(str(entry.get("source") or entry.get("path")))] = str(
                    entry.get("operation_id") or ""
                )
        retained = frames_backup_retained(settings)
        for target in targets:
            if target.write_plan is None:
                continue
            operation = done.get(_key(target.target_path))
            target.write_operation_id = operation or None
            target.write_backup_retained = retained if operation else None
        return {_key(plan.path): _key(plan.path) in done for plan in plans}

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Undo one restore run (its operation_id), newest carry first."""

        validate_hex_id(operation_id, "operation_id")
        journal = self._journal()
        entries = journal.run_entries(operation_id)
        if not entries:
            raise ValueError("No user-data restore run has this operation_id.")
        results = self.undo_entries([entry.entry_id for entry in entries])
        tally = Counter(str(item["result"]) for item in results)
        return {
            "status": "failed"
            if tally.get("undo_failed") and not tally.get("undone")
            else "partial"
            if tally.get("undo_failed")
            else "completed"
            if tally.get("undone")
            else "nothing_to_undo",
            "operation_id": operation_id,
            "counts": dict(tally),
            "items": results,
            "note": UNDO_NOTE,
        }


def frames_backup_retained(settings: UserSettings) -> bool:
    """Whether a frames-only rating write keeps its verified backup (Undo restores the file)."""

    return settings.backup_strategy == "full_file" or settings.frames_only_backup == "retain"


def own_values_plan(
    path: Path,
    plan: UserFramePlan,
    *,
    record_id: int,
    size_bytes: int,
    modified_time_ns: int,
    integrity: tuple[str | None, str | None],
    roots: Sequence[Any],
    settings: UserSettings,
    backup_root: Path,
    group_id: str,
    source_path: str,
    recording_id: str | None,
) -> CarryPlan | dict[str, Any]:
    """A frames-only write of ``path``: every managed value is the file's own, read again, and
    only the planned rating and play-count frames change (rehearsed; refused like any write)."""

    from beatneat.automation.duplicate_copy_operations import CarryPlan

    def refuse(reason: str, message: str) -> dict[str, Any]:
        return {"path": str(path), "reason": reason, "message": message}

    try:
        stat = path.stat()
    except OSError:
        return refuse("unavailable", "The file is not available.")
    if stat.st_size != size_bytes or stat.st_mtime_ns != modified_time_ns:
        return refuse("changed_since_scan", "The file changed since the Library scan; rescan it.")
    inspection = inspect_media(path)
    if inspection.status == "error":
        return refuse("unreadable", inspection.error_message or "The tags could not be read.")
    metadata = inspection.metadata
    artist = "; ".join(metadata.artists) or None
    if not metadata.title or not artist:
        return refuse("missing_title_or_artist", "A rating-frame write needs a title and artist.")
    library_root = containing_mutation_root(path, roots, settings)
    if library_root is None:
        return refuse(
            "outside_library_root", "The file must belong to an available saved library root."
        )
    try:
        values = ManagedID3Values(
            title=metadata.title,
            keep_artist_list_version=keep_artist_list_version(path, settings),
            artist=artist,
            album_artist=metadata.album_artist,
            album=metadata.album,
            track_number=metadata.track_number,
            track_total=metadata.track_total,
            disc_number=metadata.disc_number,
            disc_total=metadata.disc_total,
            date=metadata.date,
            # 0.8.21, ruling (dm): never a junk genre.
            **genre_write_fields(
                GenrePolicy.from_settings(settings),
                metadata,
                several_format=settings.genre_multi_value_format,
            ),
            # Not managed: the credits frames stay exactly as they are.
            composer=None,
            producer=None,
            publisher=None,
            user_frames=plan,
        )
    except (TypeError, ValueError) as exc:
        return refuse("not_writable", f"A current value cannot be written back exactly ({exc}).")
    refusal = write_refusal(
        path,
        integrity_state=integrity[0],
        integrity_findings=integrity[1],
        values=values,
        rehearse=settings.rehearse_tag_writes,
        target=path,
        backup_root=backup_root,
        max_path=settings_max_path(settings),
    )
    if refusal is not None:
        return refusal.document(path)
    relative = with_visible_filename(PureWindowsPath(*path.relative_to(library_root).parts))
    if library_root.joinpath(*relative.parts) != path:
        return refuse("hidden_name", "The file's name starts with '.'; rename it before writing.")
    # 0.8.x (unreleased): the carry binds the retained copy's path and Plex item, so a retained
    # copy whose path is too long to write is held, not renamed here.
    held = held_path_refusal(path, library_root, settings)
    if held is not None:
        return held
    return CarryPlan(
        record_id=record_id,
        path=path,
        size_bytes=size_bytes,
        modified_time_ns=modified_time_ns,
        library_root=library_root,
        values=values,
        target_relative=relative,
        group_id=group_id,
        source_path=source_path,
        kind="user_frames",
        recording_id=recording_id,
    )


def _rating_keys(
    client: PlexClient,
    mapper: Any,
    library_key: str,
    paths: Sequence[str],
    *,
    batch_size: int | None = None,
    stopped: Callable[[], bool] | None = None,
    ambiguous: set[str] | None = None,
) -> dict[str, str]:
    """Each path's Plex item (exact path; no catalog fallback), by normalized path."""

    if not paths or not library_key:
        return {}
    wanted: dict[str, set[str]] = {}
    aliases: dict[tuple[str, ...], set[str]] = {}
    for path in paths:
        try:
            name = normalize_plex_path(mapper.to_plex(path))
        except (PlexIntegrationError, ValueError):
            continue
        wanted.setdefault(name, set()).add(_key(path))
        aliases.setdefault(plex_path_match_key(name), set()).add(name)

    # Keep the client's binding. A folded spelling is evidence only if unique on both
    # sides, including across the bounded lookups of a large restore.
    exact: dict[str, set[str]] = {}
    folded: dict[str, set[str]] = {}
    probe = PlexLocalFileProbe(getattr(mapper, "to_windows", None))
    for chunk in batched(wanted, batch_size or len(paths)):
        if stopped and stopped():
            break
        options: dict[str, Any] = {}
        if ambiguous is not None:
            options["ambiguous"] = ambiguous
        tracks = client.list_tracks_for_paths(
            library_key, path_titles=dict.fromkeys(chunk), allow_catalog_fallback=False, **options
        )
        for track in tracks:
            bound = track.matched_path
            for part in track.file_paths or (track.file_path,):
                name = normalize_plex_path(part)
                if name in wanted:
                    exact.setdefault(name, set()).add(track.rating_key)
                    continue
                possible = aliases.get(plex_path_match_key(name))
                if not possible:
                    continue
                if len(possible) != 1:
                    if ambiguous is not None:
                        ambiguous.update(possible)
                    continue
                (candidate,) = possible
                if bound and normalize_plex_path(bound) != candidate:
                    continue
                if probe.is_distinct_file(candidate, name):
                    if ambiguous is not None:
                        ambiguous.add(candidate)
                    continue
                folded.setdefault(candidate, set()).add(track.rating_key)
    found: dict[str, str] = {}
    for name, destinations in wanted.items():
        keys = exact.get(name) or folded.get(name)
        if len(destinations) == 1 and keys and len(keys) == 1:
            found[next(iter(destinations))] = next(iter(keys))
        elif ambiguous is not None and (
            keys or len(destinations) > 1 or len(aliases[plex_path_match_key(name)]) > 1
        ):
            ambiguous.add(name)
    return found


def _target_key(carry: TargetCarry) -> str | None:
    return None if carry.plex_plan is None else carry.plex_plan.target_rating_key


def _bounded(details: dict[str, Any]) -> dict[str, Any]:
    """A journal payload within the 64 KB bound: long lists are trimmed, never the ids."""

    import json

    document = json.dumps(details, ensure_ascii=False, default=str)
    if len(document.encode("utf-8")) <= 60_000:
        return details
    trimmed = dict(details)
    for name in ("file_target", "plex_target"):
        trimmed.pop(name, None)
    removed = trimmed.get("removed")
    if isinstance(removed, list):
        trimmed["removed"] = [
            {key: value for key, value in item.items() if key in {"path", "removal_operation_id"}}
            if isinstance(item, dict)
            else item
            for item in removed
        ]
        trimmed["removed_trimmed"] = True
    return trimmed


__all__ = [
    "AUDIT_OPERATION",
    "EXECUTE_OPERATION",
    "JOURNAL_OPERATION",
    "LIMITATIONS",
    "PREVIEW_OPERATION",
    "REFUSAL_MESSAGES",
    "STATUS_MESSAGES",
    "UNDO_NOTE",
    "UNDO_OPERATION",
    "DuplicateUserDataOperations",
    "TargetCarry",
    "frames_backup_retained",
    "own_values_plan",
]
