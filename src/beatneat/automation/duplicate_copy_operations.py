"""Duplicate copies of one recording: audit, confirmed removal and restore (0.7.61).

``library.duplicates.audit`` (read-only, ``application/duplicate_copies``) lists the library's
proven duplicate groups (identical audio, the same stored fingerprint or the same reviewed
MusicBrainz recording), the copy the duplicate-copies rule keeps and why, the files kept separate as
other versions and the look-alikes nothing proves; paged, or every group streamed to a JSON Lines
report under the app's data folder.

``library.duplicates.remove.preview`` audits exactly the named files again (1-256 groups) and binds
each group's kept copy and removed copies (path, size, modification time and the digests the
proof read), its metadata carry and the settings into a confirmation id. A group is refused when
its proof is weaker than ``duplicate_copies_required_proof``, its kept copy is damaged, a file
changed since the Library scan, the kept copy cannot receive the removed copy's reviewed metadata
(``duplicate_copies_carry_metadata``), or a removed copy is in a static Plex playlist the playlist
carry cannot follow (playlist carry off, the playlists unreadable, the kept copy outside the Plex
mapping).

``.execute`` re-plans (any change refuses), writes the carried metadata to kept copies first
through the metadata transaction (one approved ``duplicate-copies`` decision per file, journal,
verified backup, staged copy, verification, isolation of a failing file), then removes the other
copies of every group whose carry succeeded through ``library.delete`` (Windows Recycle Bin
locally, verified managed recovery on a network share; never a permanent deletion), with each
removed copy's kept copy as its playlist successor (0.7.45 carry) and the run, group and kept copy
in its journal events, then synchronizes the kept copies with Plex (best effort, 0.7.58 retries;
a failure names the exact ``plex.sync`` retry). ``library.duplicates.restore`` restores every
managed-recovery removal of one run (``duplicates.restore`` per file) and undoes its metadata
carries when their backups were kept.

0.7.98 part A (``automation/duplicate_user_data_operations``, setting
``duplicate_copies_carry_user_data``): the preview also reads each removed copy's Plex user data
(rating, plays, skips, collections, labels, user-edited moods and genres) and its file rating and
play-count frames, plans what the retained copy receives and binds it; a group whose user data
cannot be carried is refused (``user_data_unreadable``, ``user_data_target_not_in_plex``,
``user_data_file_unreadable``, ``user_data_write_refused``). The execute writes the frames with the
metadata carry (or a frames-only write), journals and applies each retained copy's Plex carry
before the copies are removed (``user_data_carry_failed`` keeps a group whose carry failed), and
each removed copy's journal events hold what it had (``duplicate_user_data``) and its carry
(``duplicate_user_data_carry_id``); ``library.duplicates.restore`` undoes the carries too.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from beatneat.application.batch_reads import ordered_reads
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.companion_removal import (
    CompanionRemovalPlan,
    recover_confirmed_companions,
)
from beatneat.application.credits_audit import journal_generation
from beatneat.application.duplicate_albums import (
    AlbumContext,
    AlbumIndex,
    AlbumOutcome,
    album_context,
    apply_album_rules,
    context_limit,
    group_units,
    needed_context,
    touches_album,
)
from beatneat.application.duplicate_copies import (
    AUDIT_INTEGRITY_MEMORY,
    DEFAULT_AUDIT_LIMIT,
    DEFAULT_ITEM_STATUSES,
    KEEP_CHOICE_ALBUM_CODE,
    MAX_AUDIT_LIMIT,
    MAX_CLUSTER_MEMBERS,
    REASON_MESSAGES,
    STATUS_MESSAGES,
    STATUSES,
    AuditSettings,
    CopyRow,
    DuplicateCopiesAuditor,
    FileReader,
    FolderIndex,
    GroupItem,
    HashBudget,
    Member,
    Summary,
    TagHistory,
    apply_album_scope,
    candidate_clusters,
    exclusion_evidence,
    load_rows,
    run_audit,
    with_member_paths,
)
from beatneat.application.duplicate_recycle import (
    RemovalDestination,
    removal_destination,
    same_physical_file,
)
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.file_checks import FileCheckMemory
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.look_alikes import GROUP_COPIES, ChosenGroup, chosen_problem
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    checked_source_status,
)
from beatneat.application.mutation_plan import (
    _playlists_from_document,
    deserialize_mutation_manifest,
    keep_artist_list_version,
)
from beatneat.application.over_long_paths import held_path_refusal
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.playlist_file_updates import problems_needing_choice
from beatneat.application.playlists_left import playlists_left_in
from beatneat.application.recovery_reservation import (
    BatchReservation,
    owns_batch_reservation,
)
from beatneat.application.removal_playlist_undo import (
    PlaylistUndoWaits,
    RemovalPlaylistUndo,
)
from beatneat.application.removal_playlists import (
    PlaylistRemovalChoice,
    PlaylistRemovalPlan,
    PlaylistRemovalPreviewRequired,
    RemovalPlaylistBatch,
    preview_playlist_removal,
)
from beatneat.application.restored_file import restore_notice
from beatneat.application.tool_run_activity import record_left_out
from beatneat.application.unfinished_carries import said_unfinished, takes_back
from beatneat.application.video_tracks import VideoTrackIndex
from beatneat.application.write_readiness import write_refusal
from beatneat.audio.duplicate_waveform import PREVIEW_SECONDS, read_waveform
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation import batch_failures
from beatneat.automation.chunked_runs import chunk_fields, chunked_write
from beatneat.automation.duplicate_audit_memory import (
    AUDIT_MEMORY,
    PAGE_GENERATIONS,
    LibraryLoad,
)
from beatneat.automation.duplicate_compare_checkpoint import (
    CheckpointMismatch,
    CheckpointSession,
    ComparisonCancelled,
    ComparisonCheckpoint,
    ComparisonKeys,
    ComparisonPaused,
    control_answer,
)
from beatneat.automation.duplicate_pattern_snapshot import (
    PATTERN_IDS,
    SAVED_SUBSETS,
    SNAPSHOT_NAME,
    ComparisonIndex,
    PatternReport,
    comparison_stream,
    pattern_page,
    write_line,
)
from beatneat.automation.duplicate_plex_refresh import configuration_key
from beatneat.automation.duplicate_plex_snapshot import PlexFactsStore, PlexMarkedGroups
from beatneat.automation.duplicate_receipts import group_carry_receipt
from beatneat.automation.duplicate_repairs import repair_kept_copies
from beatneat.automation.duplicate_user_data_operations import (
    REFUSAL_MESSAGES as USER_DATA_REFUSALS,
)
from beatneat.automation.duplicate_user_data_operations import (
    DuplicateUserDataOperations,
    TargetCarry,
    frames_backup_retained,
)
from beatneat.automation.isolated_writes import (
    STOPPED_REASON,
    IsolatedMetadataWriter,
    WriteOutcome,
    check_unread_moves,
    no_move_scope,
    stop_document,
)
from beatneat.automation.plex_post_write import failure_document
from beatneat.automation.serialization import jsonable
from beatneat.config import UserSettings
from beatneat.db.data_generations import read_generations
from beatneat.db.duplicate_copies_repository import (
    DUPLICATE_COPIES_CANDIDATE_PREFIX,
    record_duplicate_carry_decision,
)
from beatneat.db.duplicate_exclusion_repository import (
    DuplicateExclusionStore,
    ExcludedCopy,
    ExcludedPair,
)
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEventStore,
    payload_path,
)
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import DuplicateRecoveryEventModel
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain import duplicate_albums as albums
from beatneat.domain.duplicate_copies import format_class
from beatneat.domain.duplicate_playlist_target import RetainedCopy, choose_playlist_target
from beatneat.domain.naming import with_visible_filename
from beatneat.filesystem.executables import find_executable

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_REMOVE_GROUPS: Final = 256
# 0.8.12: an audit page compares only the context clusters its album clusters are decided with
# (``duplicate_albums.needed_context``); True compares the whole context as 0.8.10 did (the
# straightforward path the tests compare it with).
COMPARE_WHOLE_CONTEXT = False
MAX_REMOVE_FILES: Final = 1_024
_DELETE_CHUNK: Final = 256
EXCLUSION_PAGE_LIMIT: Final = 250
# 0.8.64 (T1017g): a comparison this process cancelled whose progress was still in use.
CANCELLED_IN_USE: Final = (
    "The comparison was cancelled, but its progress is still in use (the background server or "
    "another window is reading it). It is discarded as soon as it is free and can't be "
    "continued meanwhile."
)
MAX_WAVEFORM_FILES: Final = 9
REPORT_CHUNK: Final = 256
_PREVIEW_ACTION: Final = "library.duplicates.remove.preview"
# 0.8.33: a removed copy that is another name of a kept copy's file.
SAME_FILE_CODE: Final = "same_file_as_kept"
NOT_STARTED_MESSAGE: Final = (
    "A Pause or Cancel ended the run before this group; nothing was changed."
)
# 0.8.61: a named file left out because it holds a video track.
VIDEO_TRACK_CODE: Final = "video_track"
# 0.8.62 (T0994): a named file left out because its tracks could not be read (not checked yet).
VIDEO_TRACK_UNKNOWN_CODE: Final = "video_track_unknown"
REFUSAL_MESSAGES: Final[Mapping[str, str]] = {
    **REASON_MESSAGES,
    "not_current_inventory": "The file is not a current Library file; scan its folder first.",
    # 0.9.10: looked at again right before each file moves.
    "kept_copy_gone": "The copy to keep is not in its place any more, or it changed. "
    "This copy was not moved.",
    # 0.8.61: Files with a video track in Duplicates = Leave out.
    VIDEO_TRACK_CODE: (
        "The file has a video track. Files with a video track are left out of Duplicates "
        "(Files with a video track in Duplicates), so it is never removed or kept as a copy; it "
        "stays in Library."
    ),
    VIDEO_TRACK_UNKNOWN_CODE: (
        "BeatNeat could not read this file's list of tracks, so it cannot tell whether it "
        "has a video track. It is left out until it can be checked, and it stays in Library."
    ),
    "not_a_duplicate": "The named files do not form a proven duplicate group.",
    "not_selected": "The group is not one of the named group_ids.",
    "group_changed": "No group of the named files has this id now; audit again.",
    "changed_since_scan": (
        "A file changed since the Library scan (size or modification time); rescan its folder."
    ),
    "unavailable": "A file of the group is not available.",
    "backup_directory_required": (
        "Choose a folder for Undo in Settings → Backups and recovery → Backups and Undo → "
        "Recovery folder."
    ),
    "playlist_carry_off": (
        "A removed copy is in a static Plex playlist and playlist carry is off in Settings; its "
        "entries would be lost."
    ),
    "playlists_unreadable": (
        "The Plex playlists could not be read, so the removed copies' playlist entries cannot "
        "be recorded; try again when Plex answers."
    ),
    "kept_copy_outside_plex": (
        "A removed copy is in a static Plex playlist but the kept copy is outside the Plex "
        "folder mapping, so its entries could not follow it."
    ),
    "carry_failed": "The kept copy's metadata carry was not written; nothing was removed.",
    # 0.8.33: two catalog names of one file (a link, a hard link, a folder junction, or a mapped
    # drive and its network name) are never a copy and its duplicate.
    SAME_FILE_CODE: (
        "A copy to remove is the same file as the kept copy (another name for it: a link, a "
        "hard link, a folder junction, or a mapped drive and its network name); removing it "
        "would remove the kept copy, so nothing in the group is removed."
    ),
    # 0.8.10: a kept copy chosen by the user (``keep``).
    KEEP_CHOICE_ALBUM_CODE: (
        "The group's copies are kept or removed with their whole albums, so another kept copy "
        "cannot be chosen for it; every copy is kept."
    ),
    # 0.7.98 part A: the user-data carry.
    **USER_DATA_REFUSALS,
}
ALBUM_RULE_LABELS: Final[Mapping[str, str]] = {
    "per_track": "each track's best copy is kept (no copy is in a whole album)",
    "whole_album": "a copy is in a whole album: it is kept, a better loose copy too",
    "album_vs_album": "copies in two or more whole albums: the best album is kept whole",
}
# 0.8.64: the removal preview's one plain line when JRiver Media Center is on.
JRIVER_REMOVAL_NOTE: Final = "JRiver history will be carried to the kept copy."
UNDO_NOTE: Final = (
    "Undo duplicate removal restores every copy one run moved to verified managed "
    "recovery or the Windows Recycle Bin. It also restores the previous tags."
)


class DuplicateGroupLimitExceeded(ValueError):
    """The removal preview found more groups than one batch can hold."""


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()


def _kept_keys(paths: Sequence[Path], requested: set[str]) -> set[str]:
    from beatneat.ui.messages_duplicates import DUP_KEEP_FILES

    keys = {normalize_path(_absolute(path)) for path in paths}
    if len(keys) != len(paths) or not keys <= requested:
        raise ValueError(DUP_KEEP_FILES.text)
    return keys


def _absolute(path: Path) -> Path:
    return Path(path).expanduser().absolute()


def _touch_profile_reads(profiles: Any, reader: FileReader) -> None:
    """0.8.15: note each file the audio-quality profiles read (their header reads)
    among the files a remembered page depends on."""

    analyse = getattr(profiles, "_analyser", None)
    if analyse is None:
        return

    def touching(path: Any, *args: Any, **kwargs: Any) -> Any:
        reader.touch(str(path))
        return analyse(path, *args, **kwargs)

    profiles._analyser = touching


def _statuses(values: Sequence[str] | None) -> tuple[str, ...]:
    if values is None:
        return DEFAULT_ITEM_STATUSES
    chosen = tuple(dict.fromkeys(str(value) for value in values))
    unknown = [value for value in chosen if value not in STATUSES]
    if not chosen or unknown:
        raise ValueError(f"statuses holds values of: {', '.join(STATUSES)}.")
    return chosen


def _values_document(values: ManagedID3Values) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for name in values.confirmation_fields():
        value = getattr(values, name)
        document[name] = value.document() if hasattr(value, "document") else jsonable(value)
    return document


@dataclass(frozen=True, slots=True)
class CarryPlan:
    """The kept copy of one group and the reviewed values it is written with."""

    record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    library_root: Path
    values: ManagedID3Values
    target_relative: PureWindowsPath
    group_id: str
    source_path: str
    kind: str
    recording_id: str | None = None

    def authority(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "values": _values_document(self.values),
            "source_path": self.source_path,
            "kind": self.kind,
        }

    def document(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "group_id": self.group_id,
            "source_path": self.source_path,
            "kind": self.kind,
        }


@dataclass(slots=True)
class PlannedGroup:
    """One audited group of the named files and what a removal would do with it."""

    item: GroupItem
    refused: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)
    carry: CarryPlan | None = None
    # 0.7.68: the carry held back because the removed copy's reviewed album is a compilation.
    carry_held: dict[str, Any] | None = None
    playlists: dict[str, list[str]] = field(default_factory=dict)
    # 0.7.66: planned because a selected group's losing album is removed whole.
    album_extended: bool = False
    # 0.7.98 part A: the user data each retained copy receives.
    user_data: list[TargetCarry] = field(default_factory=list)

    @property
    def group_id(self) -> str:
        return self.item.group_id

    @property
    def kept(self) -> Member:
        return cast(Member, self.item.kept)

    @property
    def removable(self) -> bool:
        return self.item.removable and not self.refused

    def authority(self) -> dict[str, Any]:
        def identity(member: Member) -> dict[str, Any]:
            return {
                "path": member.row.path,
                "size_bytes": member.row.size_bytes,
                "modified_time_ns": member.row.modified_time_ns,
                "file_sha256": member.signature.file_sha256,
                "audio_sha256": member.signature.payload_sha256,
            }

        authority: dict[str, Any] = {
            "group_id": self.group_id,
            "proof_kind": self.item.proof_kind,
            "keep": identity(self.kept),
            "remove": [identity(member) for member in self.item.removed],
            "carry": None if self.carry is None else self.carry.authority(),
        }
        if self.carry_held is not None:
            # 0.7.68: removed without the carry; bound so a change of the hold refuses.
            authority["carry_held"] = {
                "source_path": self.carry_held.get("source_path"),
                "reasons": self.carry_held.get("reasons"),
            }
        carries = [carry.authority() for carry in self.user_data if carry.carries]
        if carries:
            # 0.7.98 part A: bound only when present, so other confirmations are unchanged.
            authority["user_data"] = carries
        by_album = self.item.album_rule not in {None, "per_track"}
        if by_album or "chosen" in self.detail or "kept_paths" in self.detail:
            # 0.7.66: the album decision is bound too: which copies stay, which copy each removed
            # copy is removed for, and every whole album's fate with its files. 0.9.10: so is a
            # person's decision in Fingerprint look-alikes.
            authority["also_keep"] = [identity(member) for member in self.item.kept_members[1:]]
            authority["successors"] = {
                member.row.path: successor.row.path
                for member in self.item.removed
                if (successor := self.item.successor_of(member)) is not None
            }
        if by_album:
            authority["album"] = {
                "rule": self.item.album_rule,
                "cluster_id": self.item.album_cluster_id,
                "units": [
                    {
                        "unit_id": unit.get("unit_id"),
                        "decision": unit.get("decision"),
                        "beaten_by": unit.get("beaten_by"),
                        "folder": unit.get("folder"),
                    }
                    for unit in self.item.album_units
                ],
            }
        return authority

    def document(self, priority: Sequence[str]) -> dict[str, Any]:
        document = self.item.document(priority)
        document["removable"] = self.removable
        document["refused"] = [
            {"code": code, "message": REFUSAL_MESSAGES.get(code, code)} for code in self.refused
        ]
        document["refusal_detail"] = self.detail
        document["playlists"] = self.playlists
        document["carry_planned"] = self.carry is not None
        document["carry_held"] = self.carry_held
        document["album_extended"] = self.album_extended
        # 0.7.98 part A.
        document["user_data"] = [carry.document() for carry in self.user_data]
        return document


def _protect_copies(
    groups: list[PlannedGroup], auditor: DuplicateCopiesAuditor, protected: set[str], *, bulk: bool
) -> dict[str, Any]:
    """Apply extra keeps before calculating any transfers, capacities or destinations."""
    from beatneat.ui import messages_duplicates as words

    touched: dict[str, list[str]] = {}
    omitted: dict[str, str] = {}
    changed: list[dict[str, Any]] = []
    left_out: list[dict[str, Any]] = []
    albums_held: set[str] = set()
    for group in groups:
        item = group.item
        names = [
            member.row.path for member in item.members if member.row.normalized_path in protected
        ]
        if not names:
            continue
        if len(names) > 30:
            raise ValueError(words.DUP_KEEP_FILES.text)
        touched[group.group_id] = names
        extra = [member for member in item.removed if member.row.normalized_path in protected]
        if not bulk and not extra:
            continue
        if item.album_rule in {"whole_album", "album_vs_album"}:
            albums_held.update(item.album_unit_ids)
            omitted[group.group_id] = words.DUP_KEPT_ALBUM.text
        elif bulk:
            omitted[group.group_id] = words.DUP_KEPT_GROUP.text
        elif len(extra) == len(item.removed):
            omitted[group.group_id] = words.DUP_KEPT_ALL.text
        else:
            for member in extra:
                if member.ranked is None:
                    raise ValueError(words.DUP_KEEP_AGAIN.text)
                member.ranked = replace(
                    member.ranked,
                    kept=True,
                    successor=None,
                    decided_by="chosen",
                    deciding_stage="chosen",
                    quality_reason=None,
                    decided_against=None,
                    repair=None,
                )
                member.because = words.DUP_KEPT_HERE.text
                if member.album_decision:
                    member.album_decision = replace(
                        member.album_decision, kept=True, successor=None, code="per_track_kept"
                    )
            group.detail["kept_paths"] = names
            auditor.conclude(item)
            changed.append(
                {
                    "group_id": group.group_id,
                    "kept_paths": names,
                    "reason": words.DUP_KEPT_HERE.text,
                }
            )
    if sum(map(len, touched.values())) != len(protected):
        raise ValueError(words.DUP_KEEP_FILES.text)
    if albums_held:
        # Album decisions are linked across tracks. A connected album stays intact.
        pending = list(albums_held)
        by_unit: dict[str, list[PlannedGroup]] = {}
        for group in groups:
            for unit in group.item.album_unit_ids:
                by_unit.setdefault(unit, []).append(group)
        while pending:
            for group in by_unit.get(pending.pop(), []):
                omitted[group.group_id] = words.DUP_KEPT_ALBUM.text
                for unit in group.item.album_unit_ids:
                    if unit not in albums_held:
                        albums_held.add(unit)
                        pending.append(unit)
    for group in groups:
        if group.group_id in omitted:
            left_out.append(
                {
                    "group_id": group.group_id,
                    "paths": [m.row.path for m in group.item.members],
                    "kept_paths": touched.get(group.group_id, []),
                    "reason": omitted[group.group_id],
                }
            )
    groups[:] = [group for group in groups if group.group_id not in omitted]
    return {
        "changed_groups": [entry for entry in changed if entry["group_id"] not in omitted],
        "left_out_groups": left_out,
    }


def retained_copies(group: PlannedGroup) -> list[RetainedCopy]:
    """0.7.89: the copies a group keeps, with their format class and rank."""

    return [
        RetainedCopy(
            path=member.row.path,
            format_class=format_class(member.lossless),
            rank=None if member.ranked is None else member.ranked.rank,
        )
        for member in group.item.kept_members
        # 0.9.11: a person's own copy is left alone, so nothing is handed to it.
        if member.own_copy_of is None or member is group.kept
    ]


def playlist_target(group: PlannedGroup, member: Member, policy: str) -> str:
    """0.7.89 (``duplicate_copies_playlist_target``): the retained copy a removed copy's Plex
    playlist entries go to (``domain/duplicate_playlist_target``)."""

    successor = (group.item.successor_of(member) or group.kept).row.path
    choice = choose_playlist_target(
        policy,
        successor=successor,
        retained=retained_copies(group),
        removed_class=format_class(member.lossless),
    )
    return choice.path or successor


def _carry_held_document(group: PlannedGroup) -> dict[str, Any]:
    """0.7.68: the carry a removal holds back because the album is a compilation."""

    carry = cast(dict[str, Any], group.item.carry)
    values = cast(dict[str, Any], carry.get("values") or {})
    return {
        "group_id": group.group_id,
        "kept_path": group.kept.row.path,
        "source_path": carry.get("source_path"),
        "code": "carry_held_compilation",
        "reason": carry.get("held_reason"),
        "reasons": carry.get("held_reasons"),
        "series": carry.get("held_series"),
        "album": values.get("album"),
        "album_artist": values.get("album_artist"),
        "message": carry.get("held_message"),
    }


class DuplicateCopyOperations:
    """The duplicate-copies audit, removal and restore behind every interface."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _settings(self) -> UserSettings:
        return self._service._settings()

    def _user_data(self) -> DuplicateUserDataOperations:
        """0.7.98 part A: the user-data carry."""

        return DuplicateUserDataOperations(self._service)

    # -- audit ----------------------------------------------------------------------------------

    def _may_store_checks(self) -> bool:
        """0.8.15: whether a comparison may store the checks it measured (a process
        that may write the database: not a read-only window, Safe Mode or a server whose
        writes are not accepted)."""

        gate = getattr(self._service, "derived_writes_allowed", None)
        if not callable(gate):
            return False
        try:
            return bool(gate())
        except Exception:
            return False

    def _generation_parts(self, exclusions: Sequence[ExcludedPair]) -> tuple[Any, ...] | None:
        """What a saved comparison depends on (None: the database has no change counters)."""

        factory = self._service.session_factory
        generations = read_generations(factory, PAGE_GENERATIONS)
        if generations is None:
            return None
        database = self._service.paths.database_path.stat()
        with factory() as session:
            journal = journal_generation(session)
        settings = self._settings()
        return (
            database.st_dev,
            database.st_ino,
            generations,
            journal,
            AuditSettings.from_user_settings(settings).document(),
            settings.duplicates_audit_album_scope,
            settings.fingerprint_executable,
            tuple((pair.id, pair.remembered_at) for pair in exclusions),
        )

    def _pattern_generation(self, exclusions: Sequence[ExcludedPair] | None = None) -> str:
        if exclusions is None:
            exclusions = DuplicateExclusionStore(self._service.session_factory).snapshot()
        parts = self._generation_parts(exclusions)
        return uuid4().hex if parts is None else _digest(parts)  # uuid: no stable generation

    def _comparison_keys(self, exclusions: Sequence[ExcludedPair] | None = None) -> ComparisonKeys:
        """0.8.61: the parts of the generation one by one, so a paused comparison can say which
        change keeps it from continuing (``duplicate_compare_checkpoint``)."""

        if exclusions is None:
            exclusions = DuplicateExclusionStore(self._service.session_factory).snapshot()
        parts = self._generation_parts(exclusions)
        if parts is None:
            return ComparisonKeys(uuid4().hex, "", "", "", "", "", stable=False)
        device, inode, generations, journal, audit_settings, scope, fingerprints, pairs = parts
        counters = dict(generations)
        return ComparisonKeys(
            generation=_digest(parts),
            database=_digest((device, inode)),
            library=_digest((counters.get("inventory"), counters.get("identification"), journal)),
            quality=_digest(counters.get("audio_quality")),
            settings=_digest((audit_settings, scope, fingerprints)),
            pairs=_digest(pairs),
        )

    def _checkpoint(self) -> ComparisonCheckpoint:
        return ComparisonCheckpoint(self._service.paths.cache_dir)

    def comparison_checkpoint(
        self,
        *,
        control: str | None = None,
        checkpoint_id: str | None = None,
        segment: str | None = None,
        groups_done: int | None = None,
        intent: str | None = None,
    ) -> dict[str, Any]:
        """0.8.61: the paused comparison (``patterns: "checkpoint"``): its progress and whether
        it can continue (read-only); ``control`` ``"pause"`` (``"stop"`` is its deprecated
        alias) asks a running comparison to pause at its next group boundary, ``"cancel"``
        discards the paused comparison's progress (a running one ends at its next boundary and
        discards it).

        0.8.62: the request is bound to the comparison running now and answered with what it did
        (``outcome`` and a plain ``message``, the words the run controls use): ``requested``,
        ``cancelled`` (the paused progress was discarded), ``already_cancelling`` (a Cancel is on
        its way, so a Pause does not replace it), ``already_completed`` (too late: every group
        was compared) or ``already_finished`` (no comparison runs, or none is paused).

        0.8.64 (T1017c): ``checkpoint_id`` (the window's Cancel) binds the request to the
        comparison it names, as its status gave it: ``replaced`` when another one took its
        place, and nothing is done.

        0.8.64 (T1017e): ``segment`` and ``groups_done`` name an exact pause (its receipt), or a
        running segment (``segment`` alone): ``continued`` when the comparison went on since in
        a newer segment, and nothing is done (``ComparisonCheckpoint.control``).

        0.8.64 (T1017f): ``intent`` is the window's Cancel kept first (``record_cancel_intent``):
        it is answered by what it names, also when another look honoured it first. A read first
        finishes what was accepted and not applied (``ComparisonCheckpoint.reconcile``)."""

        if control == "stop":
            control = "pause"
        if control not in {None, "pause", "cancel"}:
            raise ValueError("Choose 'pause' or 'cancel' to control a comparison.")
        named = checkpoint_id is not None or segment is not None or groups_done is not None
        if named and control is None:
            raise ValueError("checkpoint_id names the comparison a control is about.")
        if intent is not None and control != "cancel":
            raise ValueError("A kept Cancel is answered by control 'cancel'.")
        if active_rehearsal() is not None:
            raise ValueError("A rehearsal cannot read or change a paused duplicate comparison.")
        store = self._checkpoint()
        answer: dict[str, Any] = {}
        discarded = False
        if control is not None:
            outcome, discarded = store.control(
                cast(Literal["pause", "cancel"], control),
                checkpoint_id=checkpoint_id,
                segment=segment,
                groups_done=groups_done,
                intent=intent,
            )
            public, message = control_answer(outcome)
            answer = {"outcome": public, "message": message}
        else:
            # 0.8.64 (T1017g): a read that honoured a kept Cancel discarded progress, and says so.
            discarded = store.reconcile()
        status = store.status(self._comparison_keys())
        return {
            "checkpoint": status,
            "control": control,
            "requested": answer.get("outcome") == "requested",
            "discarded": discarded,
            "read_only": control is None and not discarded,
            **answer,
        }

    def record_cancel_intent(
        self, *, checkpoint_id: str | None, segment: str | None, groups_done: int | None
    ) -> str:
        """0.8.64 (T1017f): keep the window's confirmed Cancel before it is sent (a small file in
        the cache folder, written without waiting for the control lock): closing the window or
        stopping its process never loses it, and the next look at the comparison honours it.
        Returns its id for ``control: "cancel"`` (``intent``)."""

        if active_rehearsal() is not None:
            raise ValueError("A rehearsal cannot read or change a paused duplicate comparison.")
        return self._checkpoint().record_intent(
            checkpoint_id=checkpoint_id, segment=segment, groups_done=groups_done
        )

    def withdraw_cancel_intent(self, intent: str) -> dict[str, Any]:
        """0.8.64 (T1017f): take back a kept Cancel the window could not confirm in time, with
        the receipt of what is paused now (``exists``, ``checkpoint_id``, ``segment_id``,
        ``groups_done``; read from the cache folder only: no database read, so whether it can
        continue is not judged here). ``withdrawn`` False with ``outcome`` and ``discarded``:
        it was honoured first."""

        return self._checkpoint().withdrawal(intent)

    def exclusions(self, *, limit: int, offset: int) -> dict[str, Any]:
        if not 1 <= limit <= EXCLUSION_PAGE_LIMIT or offset < 0:
            raise ValueError(f"An exclusions page holds 1 to {EXCLUSION_PAGE_LIMIT} pairs.")
        entries, total = DuplicateExclusionStore(self._service.session_factory).listing(
            limit=limit, offset=offset
        )
        following = offset + len(entries)
        return {
            "read_only": True,
            "exclusions": [entry.document() for entry in entries],
            "total": total,
            "next_offset": following if following < total else None,
        }

    def exclusion_evidence(
        self, paths: Sequence[Path], rows: Sequence[CopyRow] | None = None
    ) -> tuple[ExcludedCopy, ...]:
        """What a saved choice recognises these files by. They are read, nothing is saved."""

        if rows is None:
            rows = load_rows(
                self._service.session_factory, paths=[_absolute(path) for path in paths]
            )
        if {row.normalized_path for row in rows} != {
            normalize_path(_absolute(path)) for path in paths
        }:
            raise ValueError("Every copy must be in the current Library.")
        limit = AuditSettings.from_user_settings(self._settings()).max_hashed_bytes
        if sum(row.size_bytes for row in rows) > limit:
            raise ValueError("These copies exceed the comparison's hashing limit.")
        budget = HashBudget(limit)
        sources = []
        for row in rows:
            try:
                evidence = exclusion_evidence(row, budget, audio_only=True, require_scanned=True)
                if evidence is None:
                    evidence = exclusion_evidence(
                        row, budget, audio_only=False, require_scanned=True
                    )
            except (OSError, MetadataMutationError) as exc:
                raise ValueError("A copy could not be read safely. Nothing was saved.") from exc
            if evidence is None:
                raise ValueError("These copies exceed the comparison's hashing limit.")
            sources.append(evidence)
        return tuple(sources)

    def remember_exclusion(
        self,
        paths: Sequence[Path],
        *,
        kept_paths: Sequence[Path] | None = None,
        gone: Sequence[ExcludedCopy] = (),
    ) -> dict[str, Any]:
        """Keep copies of one group apart. ``gone``: the copies of the group that a confirmed
        removal has just taken, read before it (``exclusion_evidence``). The choice covers them
        too, so it still holds when Undo brings them back."""

        from beatneat.ui.messages_duplicates import DUP_APART_FILES, DUP_KEEP_FILES

        self._require_exclusions_writer()
        requested = {normalize_path(_absolute(path)) for path in paths}
        if not 2 <= len(paths) <= 30 or len(requested) != len(paths):
            raise ValueError(DUP_APART_FILES.text)
        kept = _kept_keys(paths if kept_paths is None else kept_paths, requested)
        if not kept:
            raise ValueError(DUP_KEEP_FILES.text)
        factory = self._service.session_factory
        rows = load_rows(factory, paths=[_absolute(path) for path in paths])
        sources = [*self.exclusion_evidence(paths, rows), *gone]
        settings = AuditSettings.from_user_settings(self._settings())
        # The removal proved the whole group. Two copies may match only through one that went.
        if not gone and (len(paths) > 2 or kept_paths is not None):
            # Check membership independently of earlier saves so overlapping decisions and
            # retries can still be verified. No album expansion or external files.
            auditor = DuplicateCopiesAuditor(
                factory, settings, history=TagHistory(factory, narrow=True)
            )
            if not any(
                item.status == "copies" and len(item.members) == len(paths)
                for item in auditor.audit_cluster(sorted(rows, key=lambda row: row.normalized_path))
            ):
                raise ValueError(DUP_APART_FILES.text)
        entry, created = DuplicateExclusionStore(factory).remember_group(
            sources,
            {copy.lookup_key for copy in sources if normalize_path(Path(copy.path)) in kept},
        )
        return {**entry.document(), "created": created}

    def forget_exclusion(self, exclusion_id: str) -> dict[str, Any]:
        self._require_exclusions_writer()
        if len(exclusion_id) != 64 or any(char not in "0123456789abcdef" for char in exclusion_id):
            raise ValueError("Choose a saved pair to forget.")
        return {
            "forgotten": DuplicateExclusionStore(self._service.session_factory).forget(exclusion_id)
        }

    def _require_exclusions_writer(self) -> None:
        if active_rehearsal() is not None or not self._service.derived_writes_allowed():
            raise ValueError("Changing saved pairs needs the inventory writer to be available.")

    def waveforms(
        self, paths: Sequence[Path], *, is_cancelled: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        if not 1 <= len(paths) <= MAX_WAVEFORM_FILES:
            raise ValueError(f"Choose between one and {MAX_WAVEFORM_FILES} copies.")
        wanted = [_absolute(path) for path in paths]
        requested = {normalize_path(path) for path in wanted}
        if len(requested) != len(wanted):
            raise ValueError("Choose distinct copies.")
        rows = load_rows(self._service.session_factory, paths=wanted)
        if {row.normalized_path for row in rows} != requested:
            raise ValueError("Every copy must be in the current Library.")
        ffmpeg = find_executable(self._settings().ffmpeg_executable)
        if ffmpeg is None:
            raise ValueError("Set up FFmpeg to measure the waveforms.")

        def measure(row: CopyRow) -> dict[str, object]:
            path = Path(row.path)
            waveform = None
            try:
                if is_cancelled is None or not is_cancelled():
                    before = checked_source_status(path)
                    expected = (row.size_bytes, row.modified_time_ns)
                    if (before.st_size, before.st_mtime_ns) == expected:
                        waveform = read_waveform(path, ffmpeg=ffmpeg, is_cancelled=is_cancelled)
                        after = checked_source_status(path)
                        if (
                            not os.path.samestat(before, after)
                            or (after.st_size, after.st_mtime_ns) != expected
                        ):
                            waveform = None
            except (OSError, MetadataMutationError):
                waveform = None
            return {
                "path": row.path,
                "peaks": [] if waveform is None else list(waveform.peaks),
                "seconds": None if waveform is None else waveform.seconds,
            }

        by_key = {row.normalized_path: row for row in rows}
        ordered = [by_key[normalize_path(path)] for path in wanted]
        return {
            "read_only": True,
            "window_seconds": PREVIEW_SECONDS,
            "bin_seconds": 0.5,
            "copies": list(ordered_reads(measure, ordered, workers=3)),
        }

    def audit_patterns(
        self,
        *,
        mode: str,
        pattern: str | None,
        limit: int,
        offset: int,
        progress: Callable[[int, int | None, str], None] | None = None,
        search: str = "",
        subsets: Sequence[str] = (),
        skipped_groups: Sequence[str] = (),
        from_checkpoint: str = "auto",
        max_groups: int | None = None,
        pause_requested: Callable[[], bool] | None = None,
        cancel_requested: Callable[[], bool] | None = None,
        segment: str | None = None,
        on_plan: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        if mode not in {"compare", "saved"}:
            raise ValueError("Choose 'compare' or 'saved' when listing duplicate patterns.")
        if from_checkpoint not in {"auto", "continue", "start_over"}:
            raise ValueError("Choose 'auto', 'continue' or 'start_over' for a comparison.")
        if max_groups is not None and max_groups < 1:
            raise ValueError("max_groups compares at least one group.")
        if pattern is not None and pattern not in PATTERN_IDS:
            raise ValueError(f"Unknown duplicate pattern: {pattern!r}.")
        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(f"A duplicate patterns page holds 1-{MAX_AUDIT_LIMIT} groups.")
        if (search or subsets or skipped_groups) and mode != "saved":
            raise ValueError("Search and subset filters read a saved comparison.")
        if len(search) > 160 or set(subsets) - SAVED_SUBSETS:
            raise ValueError("Choose a saved comparison subset and up to 160 search characters.")
        if any(len(group) > 64 for group in skipped_groups):
            raise ValueError("A skipped group identifier is too long.")
        if active_rehearsal() is not None:
            raise ValueError("A rehearsal cannot replace or read a saved duplicate comparison.")
        path = self._service.paths.cache_dir / SNAPSHOT_NAME
        exclusions = DuplicateExclusionStore(self._service.session_factory).snapshot()
        keys = self._comparison_keys(exclusions)
        generation = keys.generation
        # 0.8.60: another process may write while the library is compared (the automation
        # server beside a read-only window: an audio-quality analysis, a re-audit, a scan).
        # Until then the comparison failed after all its work ("The library changed while
        # comparing copies"), again on every try while that process kept writing. It is now
        # saved under the generation it started from, so it is listed and reads as stale at
        # once; a pattern removal still asks for a comparison that is not stale, and every
        # removal plans from the library as it is then.
        changed = False
        checkpoint: dict[str, Any] | None = None
        if mode == "compare":
            changed, checkpoint = self._compare_patterns(
                path,
                keys,
                exclusions,
                progress=progress,
                from_checkpoint=from_checkpoint,
                max_groups=max_groups,
                pause_requested=pause_requested,
                cancel_requested=cancel_requested,
                segment=segment,
                on_plan=on_plan,
            )
            if not checkpoint["paused"]:
                generation = self._pattern_generation()
        configuration = configuration_key(self._settings())
        plex = (
            PlexMarkedGroups()
            if configuration is None
            else PlexFactsStore(self._service.paths.cache_dir).duplicate_groups(
                configuration, include_groups="plex" in subsets
            )
        )
        page = pattern_page(
            path,
            generation=generation,
            pattern=pattern,
            limit=limit,
            offset=offset,
            search=search.strip(),
            subsets=subsets,
            skipped_groups=skipped_groups,
            plex=plex,
        )
        result = {
            **page,
            "plex_facts_configured": configuration is not None,
            "changed_while_comparing": changed,
        }
        if checkpoint is not None:
            # 0.8.61: the comparison paused (its groups so far are kept for Continue; the page
            # is the last complete comparison) or finished (no checkpoint is left).
            result["paused"] = bool(checkpoint["paused"])
            result["checkpoint"] = checkpoint
        else:
            # 0.8.64 (T1017f): what was accepted and not applied is finished first.
            # 0.8.64 (T1017g): a read that discarded progress so is not read-only.
            store = self._checkpoint()
            if store.reconcile():
                result["read_only"] = False
                result["discarded"] = True
            result["checkpoint"] = store.status(keys)
        return result

    def _compare_patterns(
        self,
        path: Path,
        keys: ComparisonKeys,
        exclusions: Sequence[ExcludedPair],
        *,
        progress: Callable[[int, int | None, str], None] | None,
        from_checkpoint: str,
        max_groups: int | None,
        pause_requested: Callable[[], bool] | None,
        cancel_requested: Callable[[], bool] | None = None,
        segment: str | None = None,
        on_plan: Callable[[str], None] | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Compare the whole library into the saved comparison, from the first group or from a
        paused comparison's next one; returns whether the library changed during it (0.8.60) and
        the checkpoint's status (``paused``: it holds at a group boundary, to continue later).

        0.8.61: the comparison keeps a checkpoint (``duplicate_compare_checkpoint``). A Pause
        (``pause_requested``, ``max_groups``, another process's request, closing the window)
        holds it at a group boundary, and a later comparison continues it.

        0.8.64 (T1017b): ``cancel_requested`` (this process's Cancel) ends it at its next progress
        report (reading the library) or group boundary, as another process's Cancel does: the
        comparison discards its own progress while it holds the lock, so no other comparison's
        progress is touched. The desktop discarded it after the comparison had let go, and a
        comparison started meanwhile (the automation server's) lost its progress.

        0.8.64 (T1017e): ``segment`` is this segment's nonce, when the caller chose it (the
        window names it in its Cancel). The segment takes the comparison already naming the
        comparison it works on (``plan``), and its result gives the receipt of its own pause,
        read while it still holds the comparison: read after it let go, the status could be
        another comparison's, which a window then discarded on this one's Cancel.

        0.8.64 (T1017f): ``on_plan`` is told which comparison the segment works on as it takes
        it (the window's automatic Continue of a pause it never saw: its Cancel names it)."""

        store = self._checkpoint()
        planned: list[str] = []

        def plan() -> str:
            status = store.status(keys)
            named = status.get("checkpoint_id")
            continues = from_checkpoint != "start_over" and bool(status.get("can_continue"))
            planned.append(named if continues and isinstance(named, str) else uuid4().hex)
            if on_plan is not None:
                with suppress(Exception):  # the caller's note never stops the comparison
                    on_plan(planned[-1])
            return planned[-1]

        if not store.acquire(identity=segment, plan=plan):
            raise ValueError(
                "Another duplicates comparison is running (in the background server or another "
                "window). Pause it, or wait for it to finish."
            )
        changed = False
        # 0.8.62: whether the segment held at a pause (a Cancel that reached it while it was
        # writing that pause still wins when it ends: ``release``).
        paused = False
        reporting = progress
        if cancel_requested is not None:

            def reporting(done: int, total: int | None, message: str) -> None:
                if cancel_requested():
                    raise ComparisonCancelled("The comparison was cancelled.")
                if progress is not None:
                    progress(done, total, message)

        try:
            # 0.8.62: no request is cleared here. The lock names this comparison's identity: a
            # request made for it while it starts is honoured before its first group, and those
            # left for an earlier comparison were dropped when the lock was taken.
            session, continued, set_aside = self._comparison_session(
                store,
                keys,
                from_checkpoint,
                pause_requested,
                max_groups,
                cancel_requested,
                new_id=planned[-1] if planned else None,
            )
            started = session.generation

            def note_changes() -> None:
                nonlocal changed
                changed = self._pattern_generation() != started

            try:
                self.audit(
                    statuses=("copies", "kept_by_album_scope"),
                    report=True,
                    progress=reporting,
                    snapshot=PatternReport(path, started, note_changes, checkpoint=session),
                    exclusions=exclusions,
                )
            except ComparisonPaused:
                pass
            except ComparisonCancelled:
                session.close_stream()
                self._discard_cancelled(store)
                set_aside = "cancelled"
            except CheckpointMismatch as exc:
                session.close_stream()
                session.mismatch()
                raise ValueError(f"The paused comparison can't continue: {exc}") from exc
            except BaseException as exc:
                if (
                    isinstance(exc, Exception)
                    and not session.saved
                    and cancel_requested is not None
                    and cancel_requested()
                ):
                    # 0.8.64 (T1017c): it failed after this process's Cancel (replacing the
                    # saved comparison, after the last report): the Cancel stands. Its progress
                    # is discarded, the last finished comparison stays, and it ends cancelled;
                    # it was left as an interrupted comparison to continue.
                    session.close_stream()
                    self._discard_cancelled(store)
                    set_aside = "cancelled"
                else:
                    # A comparison that failed before its first group leaves no checkpoint; a
                    # later failure (or the process ending) leaves the last one, to continue
                    # from.
                    if not session.began:
                        session.close_stream()
                        store.discard()
                    raise
            finally:
                session.close_stream()
            paused = session.paused
            # 0.8.64 (T1017e): its own status (with the receipt of its pause), while it still
            # holds the comparison.
            status = store.status(self._comparison_keys(exclusions))
        finally:
            # 0.8.64 (T1017c, T1017d): this process's Cancel too (it came while the pause was
            # written, or while the release waits for the control lock): release looks at it.
            if store.release(paused=paused, cancelled_here=cancel_requested):
                # A Cancel arrived while the pause was being written: it discarded the progress.
                paused = False
                set_aside = "cancelled"
                status = {"exists": False, "running": False, "can_continue": False}
        if not paused and set_aside != "cancelled":
            # T0971: read back after publication. A write between the check before publication
            # and the rename (which can wait out a held file for up to 2 s) would otherwise
            # return the comparison as fresh and unchanged.
            changed = changed or self._pattern_generation() != started
        return changed and not paused, {
            **status,
            "paused": paused,
            "continued_from": session.start if continued else None,
            "set_aside": set_aside,
        }

    @staticmethod
    def _discard_cancelled(store: ComparisonCheckpoint) -> None:
        """This process's Cancel ended the segment: its progress goes. 0.8.64 (T1017g): files
        still in use keep the Cancel waiting (the segment's release keeps it), never dropped:
        the next status offered Continue of the cancelled comparison."""

        try:
            store.discard()
        except ValueError as exc:
            store.cancel_once_free()
            raise ValueError(CANCELLED_IN_USE) from exc

    def _comparison_session(
        self,
        store: ComparisonCheckpoint,
        keys: ComparisonKeys,
        from_checkpoint: str,
        pause_requested: Callable[[], bool] | None,
        max_groups: int | None,
        cancel_requested: Callable[[], bool] | None = None,
        *,
        new_id: str | None = None,
    ) -> tuple[CheckpointSession, bool, str | None]:
        """The segment to run: the paused comparison's next one, or a new comparison (with why
        the paused one was set aside: ``start_over`` or its ``cannot_continue`` reason).
        ``new_id``: the id a new comparison takes (the one the segment named when it took the
        comparison); never the paused one's (it was to continue it, and could not read it)."""

        status = store.status(keys)
        state = store.load() if status.get("can_continue") else None
        if from_checkpoint == "continue":
            if not status.get("exists"):
                raise ValueError("There is no paused comparison to continue.")
            if state is None:
                reason = status.get("reason") or "Its saved progress could not be read."
                raise ValueError(f"The paused comparison can't continue: {reason}")
        set_aside: str | None = None
        if from_checkpoint == "start_over" and status.get("exists"):
            state = None
            set_aside = "start_over"
        elif status.get("exists") and state is None:
            set_aside = str(status.get("cannot_continue") or "unreadable")
        if state is None:
            store.discard()
        if new_id is not None and new_id == status.get("checkpoint_id"):
            new_id = None
        session = store.session(
            keys,
            state=state,
            pause_requested=pause_requested,
            max_groups=max_groups,
            cancel_requested=cancel_requested,
            checkpoint_id=None if state is not None else new_id,
        )
        return session, state is not None, set_aside

    def pattern_removal_selection(
        self,
        *,
        pattern: str,
        pilot: bool,
        comparison_id: str | None,
        max_paths: int | None = None,
        exclude_group: Callable[[Mapping[str, Any]], bool] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[tuple[Path, ...], frozenset[str], int]:
        if pattern not in PATTERN_IDS:
            raise ValueError(f"Unknown duplicate pattern: {pattern!r}.")
        if active_rehearsal() is not None:
            raise ValueError("A rehearsal cannot use a saved duplicate comparison.")
        path = self._service.paths.cache_dir / SNAPSHOT_NAME
        generation = self._pattern_generation()
        group_limit = self._settings().duplicate_copies_pattern_pilot_groups if pilot else None
        paths: dict[str, Path] = {}
        group_ids: set[str] = set()
        # An edited group can be on a later page or under another pattern. Resolve whole
        # albums before counting a pilot, retaining only the candidate paths, not the audit.
        candidates: list[tuple[str, str | None, tuple[str, ...]]] = []
        excluded: set[str] = set()
        clusters: set[str] = set()
        offset: int | None = 0
        while offset is not None:
            if is_cancelled is not None and is_cancelled():
                return (), frozenset(), 0
            page = pattern_page(
                path,
                generation=generation,
                pattern=pattern if exclude_group is None else None,
                limit=MAX_AUDIT_LIMIT,
                offset=offset,
                cache_index=False,
            )
            if not page["compared"] or page["stale"]:
                raise ValueError("Compare the library again before previewing a pattern.")
            if comparison_id is None:
                comparison_id = page["comparison_id"]
            if comparison_id != page["comparison_id"]:
                raise ValueError("The saved comparison changed. Choose a pattern again.")
            for item in page["items"]:
                group = str(item["group_id"])
                cluster = item.get("album_cluster_id")
                if exclude_group is not None and exclude_group(item):
                    excluded.add(group)
                    if cluster:
                        clusters.add(cluster)
                if not item["removable"] or item["pattern"] != pattern:
                    continue
                candidates.append((group, cluster, tuple(m["path"] for m in item["members"])))
                if exclude_group is None and len(candidates) == group_limit:
                    break
            if exclude_group is None and len(candidates) == group_limit:
                break
            offset = page["next_offset"]
        skipped = 0
        for group, cluster, members in candidates:
            if group in excluded or cluster in clusters:
                skipped += 1
                continue
            if len(group_ids) == group_limit:
                continue
            group_ids.add(group)
            for member in members:
                member_path = Path(member)
                paths[normalize_path(member_path)] = member_path
            if max_paths is not None and len(paths) > max_paths:
                raise ValueError(f"This preview can name at most {max_paths:,} files.")
        return tuple(paths.values()), frozenset(group_ids), skipped

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        statuses: Sequence[str] | None = None,
        limit: int = DEFAULT_AUDIT_LIMIT,
        offset: int = 0,
        report: bool = False,
        progress: Callable[[int, int | None, str], None] | None = None,
        snapshot: PatternReport | None = None,
        exclusions: Sequence[ExcludedPair] | None = None,
    ) -> dict[str, Any]:
        """Read-only: one page of look-alike clusters (or every one, streamed to a report)."""

        if not 1 <= limit <= MAX_AUDIT_LIMIT or offset < 0:
            raise ValueError(f"A duplicates audit page holds 1-{MAX_AUDIT_LIMIT} groups.")
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        wanted = _statuses(statuses)
        started = time.monotonic()
        user_settings = self._settings()
        settings = AuditSettings.from_user_settings(user_settings)
        factory = self._service.session_factory
        if exclusions is None:
            exclusions = DuplicateExclusionStore(factory).snapshot()

        def reading() -> None:
            # 0.8.12: a report between the library's reads, so a cancel (raised by the report)
            # stops the comparison before its first group too; no total: still reading.
            if progress is not None and (not report or snapshot is not None):
                progress(0, None, "Reading the library.")

        # 0.8.15: a page compared before is returned while nothing it read changed,
        # the files it read included (automation/duplicate_audit_memory).
        page_key: tuple[object, ...] | None = None
        if not report and not exclusions:
            with factory() as session:
                journal = journal_generation(session)
            page_key, remembered = AUDIT_MEMORY.page(
                factory,
                (
                    journal,
                    user_settings.model_dump_json(),
                    None if paths is None else tuple(sorted(str(path) for path in paths)),
                    tuple(wanted),
                    int(limit),
                    int(offset),
                ),
            )
            if remembered is not None:
                remembered["performance"] = {
                    **dict(remembered.get("performance") or {}),
                    "remembered": True,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                }
                return remembered

        may_store = self._may_store_checks()

        def read_library() -> LibraryLoad:
            # 0.8.61: the files with a video track are left out of the comparison (Files with a
            # video track in Duplicates = Leave out); those never checked are read here, many at
            # once, with the comparison's progress, and remembered by file version.
            videos = VideoTrackIndex.for_settings(
                factory,
                user_settings,
                may_store=may_store,
                progress=progress if progress is not None and (not report or snapshot) else None,
            )
            preparation = progress if snapshot is not None else None
            rows = load_rows(factory, videos=videos, progress=preparation)
            reading()
            every = candidate_clusters(rows, tolerance=settings.tolerance, progress=preparation)
            reading()
            return LibraryLoad(
                rows=rows,
                clusters=every,
                index=(
                    AlbumIndex.from_rows(rows, min_tracks=settings.whole_album_min_tracks)
                    if settings.keep_whole_albums
                    else None
                ),
                folders=FolderIndex.from_rows(rows),
                videos=videos.document(),
            )

        # 0.8.15: the library read is remembered while the inventory and the
        # identifications do not change.
        library, library_remembered = AUDIT_MEMORY.library(
            factory,
            (
                settings.tolerance,
                settings.keep_whole_albums,
                settings.whole_album_min_tracks,
                settings.video_tracks,
            ),
            read_library,
        )
        rows = library.rows
        every_cluster = list(library.clusters)
        clusters = every_cluster
        if paths is not None:
            clusters = with_member_paths(clusters, [_absolute(path) for path in paths])
        reading()
        index = library.index
        load_seconds = time.monotonic() - started
        # 0.8.12: a page reads the write journal only for the files it compares (the narrowed
        # journal of 0.8.10: the same chains and statuses; the whole journal took 12-20 s on a
        # production-size library), going on from what earlier pages read while the journals do
        # not change (``TagHistory.shared``); a report of the whole library reads it whole, once.
        auditor = DuplicateCopiesAuditor(
            factory,
            settings,
            history=TagHistory(factory) if report else TagHistory.shared(factory),
            folders=library.folders,
            exclusions=exclusions,
            # 0.8.61: the library's rows are without the files holding a video track already;
            # the auditor leaves out any other (their verdicts are remembered from the read).
            videos=VideoTrackIndex.for_settings(factory, user_settings, may_store=may_store),
        )
        auditor.incomplete_code = "album_context_incomplete"
        # 0.8.15: what earlier comparisons measured from a file, by its identity
        # (file_check_memory); stored only by a process that may write the database.
        checks = FileCheckMemory(factory, may_store=may_store)
        auditor.reader.checks = checks
        if snapshot is not None and snapshot.checkpoint is not None:
            # 0.8.61: a paused comparison's checks are recalled first; new ones are kept.
            snapshot.checkpoint.attach_checks(checks)
        touched: dict[str, Any] = {}
        auditor.reader.touched = touched
        if auditor.profiles is not None:
            _touch_profile_reads(auditor.profiles, auditor.reader)
        # 0.8.12: integrity verdicts an earlier audit of this process measured are reused for a
        # file provably unchanged since (``IntegrityMemory``); each copy says how fresh its
        # verdict is (``integrity_checked``). Removal plans never reuse one.
        if AUDIT_INTEGRITY_MEMORY is not None:
            # For this database only: another one's verdicts are forgotten first.
            AUDIT_INTEGRITY_MEMORY.bind(factory)
        auditor.integrity_memory = AUDIT_INTEGRITY_MEMORY
        # 0.8.0: the album scope as a status of its own in the audit.
        scope_status = (
            user_settings.duplicates_audit_album_scope == "kept_by_album_scope"
            and settings.album_scope == "same_album"
        )
        summary = Summary()
        # 0.8.61: the files left out because they hold a video track, in the counts.
        summary.video_tracks = None if library.videos is None else dict(library.videos)
        report_document: dict[str, Any] | None = None
        items: list[GroupItem] = []
        album_rules: dict[str, Any] = {
            "enabled": settings.keep_whole_albums,
            "min_tracks": settings.whole_album_min_tracks,
            "whole_albums_in_library": None if index is None else len(index.units),
        }
        if report:
            try:
                report_document = self._write_report(
                    auditor,
                    clusters,
                    wanted,
                    summary,
                    progress=progress,
                    index=index,
                    # A report of some files' groups decides only the albums all of whose
                    # copies it compares; the others stay undecided (album_context_incomplete).
                    complete=None
                    if index is None or paths is None
                    else album_context(clusters, every_cluster, index, limit=0).complete,
                    album_scope_status=scope_status,
                    snapshot=snapshot,
                    inventory_files=len(rows),
                )
            except ComparisonPaused:
                # 0.8.61: what the paused comparison measured is stored too (a writer only).
                checks.flush()
                raise
            scanned = len(clusters)
        else:
            page = clusters[offset : offset + limit]
            reading()
            _prefetch_history(auditor, page)
            reading()
            run = run_audit(auditor, page, progress=progress)
            items = run.items
            if index is not None:
                # The page's whole albums are decided with every copy of them: the clusters
                # that hold the albums' other tracks are compared too (not listed).
                context = album_context(page, every_cluster, index, limit=context_limit(limit))
                # 0.8.10: the progress goes on through the albums' other groups (at
                # least 2,000 of them on a large library: most of the page's time). 0.8.12:
                # only the context clusters the page's album clusters are decided with are
                # compared (``needed_context``); the progress runs to the context's end.
                extra, compared = _compare_context(
                    auditor,
                    items,
                    context,
                    index,
                    before=len(page),
                    progress=progress,
                    whole=COMPARE_WHOLE_CONTEXT,
                )
                # 0.8.12: the tag history of every track of the albums decided, in a few reads.
                auditor.history.prefetch(
                    row
                    for unit in sorted(
                        {unit for item in [*items, *extra] for unit in group_units(item, index)}
                    )
                    for row in index.rows_of(unit)
                )
                apply_album_rules(auditor, [*items, *extra], index, complete=context.complete)
                album_rules["context_clusters"] = len(context.clusters)
                album_rules["context_clusters_compared"] = compared
                album_rules["context_truncated"] = context.truncated
            for item in items:
                apply_album_scope(item, enabled=scope_status)
                summary.add(item)
            scanned = len(page)
        # 0.8.37 (part SC): the checks measured and kept to store, stored together.
        checks.flush()
        selected = [item for item in items if item.status in wanted]
        documents = [item.document(settings.location_priority) for item in selected]
        next_offset = offset + scanned
        result: dict[str, Any] = {
            "items": documents,
            "count": len(documents),
            "matching": (
                len(selected)
                if not report
                else sum(summary.by_status.get(status, 0) for status in wanted)
            ),
            "clusters_total": len(clusters),
            "inventory_files": len(rows),
            "scanned": scanned,
            "offset": 0 if report else offset,
            "limit": limit,
            "next_offset": None if report or next_offset >= len(clusters) else next_offset,
            "statuses": list(wanted),
            "summary": summary.document(),
            "summary_scope": "library" if report else "paths" if paths is not None else "page",
            "status_messages": STATUS_MESSAGES,
            "reason_messages": REASON_MESSAGES,
            "settings": settings.document(),
            # 0.8.61: the files left out because they hold a video track.
            "video_tracks": summary.video_tracks,
            # 0.8.0: whether different albums' copies are kept_by_album_scope.
            "album_scope_status": (
                "kept_by_album_scope"
                if scope_status
                else user_settings.duplicates_audit_album_scope
            ),
            "album_rules": album_rules,
            "hashing": auditor.budget.document(),
            "acoustic": auditor.acoustic_document(),
            "integrity_checks_in_memory": auditor.integrity_checks,
            # 0.8.12: of those, the verdicts an earlier audit of this process measured (the file
            # provably unchanged since).
            "integrity_checks_reused": auditor.integrity_reused,
            # 0.7.88 part B: where the detailed model's profiles came from (None: basic).
            "quality_profiles": None if auditor.profiles is None else auditor.profiles.document(),
            "report": report_document,
            "performance": {
                "load_seconds": round(load_seconds, 3),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                # 0.8.15: the library read came from memory (nothing it reads changed).
                "library_remembered": library_remembered,
            },
            # 0.8.15: checks reused from earlier comparisons (by file identity) and
            # stored for later ones; derived rows only, never a media file.
            "file_checks": {
                "recalled": checks.recalled,
                "stored": checks.stored,
                "may_store": checks.may_store,
            },
            "read_only": True,
            "next_action": _PREVIEW_ACTION if any(item.removable for item in selected) else None,
        }
        if not report:
            AUDIT_MEMORY.remember_page(factory, page_key, result, touched)
        return result

    def _write_report(
        self,
        auditor: DuplicateCopiesAuditor,
        clusters: Sequence[Any],
        wanted: Sequence[str],
        summary: Summary,
        *,
        progress: Callable[[int, int | None, str], None] | None,
        directory: Path | None = None,
        index: AlbumIndex | None = None,
        complete: Callable[[str], bool] | None = None,
        album_scope_status: bool = False,
        snapshot: PatternReport | None = None,
        inventory_files: int = 0,
    ) -> dict[str, Any]:
        target = directory or self._service.paths.data_dir / "reports"
        return write_report(
            auditor,
            clusters,
            wanted,
            summary,
            directory=target,
            progress=progress,
            albums_index=index,
            complete=complete,
            album_scope_status=album_scope_status,
            snapshot=snapshot,
            inventory_files=inventory_files,
        )

    # -- removal: plan --------------------------------------------------------------------------

    def _plan(
        self,
        *,
        paths: Sequence[Path],
        group_ids: Sequence[str] | None,
        synchronize_plex: bool,
        held_paths: Sequence[Path] = (),
        keep: Mapping[str, Path] | None = None,
        allow_other_albums: bool = False,
        carry_metadata: bool = True,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        allow_playlist_files: bool = True,
        chosen_groups: Sequence[ChosenGroup] | None = None,
        remove_own_copies: Sequence[Path] = (),
        kept_paths: Sequence[Path] = (),
        omit_kept_groups: bool = False,
    ) -> dict[str, Any]:
        if chosen_groups is not None:
            # 0.9.10: a person decided these groups in Fingerprint look-alikes. No rule forms,
            # ranks or extends them, and the copies that stay keep their tags.
            if (
                paths
                or group_ids is not None
                or keep
                or held_paths
                or allow_other_albums
                or remove_own_copies
                or kept_paths
            ):
                raise ValueError("Chosen groups name their files themselves.")
            if len(chosen_groups) > MAX_REMOVE_GROUPS:
                raise ValueError(f"A removal takes at most {MAX_REMOVE_GROUPS} chosen groups.")
            paths = [file.path for chosen in chosen_groups for file in chosen.files]
            carry_metadata = False
        if not 2 <= len(paths) <= MAX_REMOVE_FILES:
            raise ValueError(f"A duplicates removal names 2-{MAX_REMOVE_FILES} files.")
        requested = {normalize_path(_absolute(path)): _absolute(path) for path in paths}
        if len(requested) != len(paths):
            raise ValueError("The named paths must be distinct.")
        # 0.7.87: files named only so their whole albums are complete (a planned batch of a
        # split component): their groups span batches and are refused there, so they are never
        # grouped, kept or removed here, and an album holding one is never removed whole.
        held = {normalize_path(_absolute(path)) for path in held_paths}
        if not held <= set(requested):
            raise ValueError("held_paths names only files of paths.")
        # 0.9.11: the person's own copies they chose to remove.
        own_copies = {
            normalize_path(_absolute(path)): _absolute(path) for path in remove_own_copies
        }
        if not set(own_copies) <= set(requested) - held:
            raise ValueError("remove_own_copies names only files of paths.")
        protected = (
            _kept_keys(kept_paths, set(requested) - held - set(own_copies)) if kept_paths else set()
        )
        # 0.8.10: the kept copy the user chose, per group id.
        chosen_keep = _keep_choices(keep, requested=set(requested), held=held)
        user_settings = self._settings()
        settings = AuditSettings.from_user_settings(user_settings)
        if allow_other_albums:
            if not user_settings.duplicate_copies_offer_album_override:
                raise ValueError("Remove anyway is off in Settings.")
            if settings.album_scope != "same_album" or len(group_ids or ()) != 1 or held:
                raise ValueError("Remove anyway needs exactly one group held by the album scope.")
            settings = replace(settings, album_scope="any_album")
        if not carry_metadata:
            # 0.8.59 (internal: the re-audit's swaps that restore a backup original, whose tags
            # are researched instead): no metadata carry; the confirmation binds it.
            settings = replace(settings, carry_metadata=False)
        factory = self._service.session_factory
        # 0.8.61: a named file with a video track is left out (Files with a video track in
        # Duplicates = Leave out): never grouped, kept or removed. The plan reads every named
        # file it decides again and remembers nothing (a removal checks what it relies on).
        # 0.8.62 (T0994): it needs a verdict for each: a file whose tracks cannot be read is
        # refused (video_track_unknown), never taken as one without a video track.
        videos = VideoTrackIndex.for_settings(
            factory, user_settings, remember=False, require_verdict=True
        )
        rows = load_rows(factory, paths=list(requested.values()), videos=videos)
        left_out = {
            normalize_path(Path(entry.path)): (
                VIDEO_TRACK_UNKNOWN_CODE if entry.unknown else VIDEO_TRACK_CODE
            )
            for entry in videos.left_out()
        }
        found = {normalize_path(Path(row.path)) for row in rows} | set(left_out)
        refused_files = [
            {
                "path": str(path),
                "reason": left_out.get(key, "not_current_inventory"),
                "message": REFUSAL_MESSAGES[left_out.get(key, "not_current_inventory")],
            }
            for key, path in requested.items()
            if key not in found or key in left_out
        ]
        clusters = (
            candidate_clusters(
                [row for row in rows if normalize_path(Path(row.path)) not in held]
                if held
                else rows,
                tolerance=settings.tolerance,
            )
            if chosen_groups is None
            else []
        )
        # 0.8.10: the journal read only for the paths the plan asks about (the same
        # chains and statuses as the whole journal; one group's plan took 13-22 s parsing it).
        auditor = DuplicateCopiesAuditor(
            factory,
            settings,
            history=TagHistory(factory, narrow=True),
            exclusions=DuplicateExclusionStore(factory).snapshot(),
            videos=videos,
            remove_own=[albums.path_key(str(path)) for path in own_copies.values()],
        )
        items = run_audit(auditor, clusters).items
        copies = [item for item in items if item.status == "copies"]
        others = [item for item in items if item.status != "copies"]
        outcome: AlbumOutcome | None = None
        if settings.keep_whole_albums and chosen_groups is None:
            # 0.7.66: the named files' whole albums, read from the database with every track;
            # an album is decided from the named files only when every file of it is named.
            index = AlbumIndex.for_rows(
                factory, rows, min_tracks=settings.whole_album_min_tracks, videos=videos
            )
            named = {albums.path_key(str(path)) for path in requested.values()}

            def complete(unit: str) -> bool:
                return all(albums.path_key(path) in named for path in index.units[unit].paths)

            outcome = apply_album_rules(auditor, copies, index, complete=complete)
        if allow_other_albums and (
            len(copies) != 1
            or copies[0].album_relation != "different_albums"
            or copies[0].album_rule not in {None, "per_track"}
            or copies[0].group_id not in (group_ids or ())
            or {member.row.normalized_path for member in copies[0].members} != set(requested)
        ):
            raise ValueError(
                "Remove anyway needs one proven group of named files from different albums. "
                "Whole albums stay together."
            )
        wanted_ids = None if group_ids is None else list(dict.fromkeys(group_ids))
        chosen = None if wanted_ids is None else set(wanted_ids)
        extended: set[str] = set()
        if chosen is not None and outcome is not None:
            # A selection that names some of a losing album's groups takes its other groups
            # too (they are within the named files): the album is removed whole or not at all.
            queue = [item for item in copies if item.group_id in chosen]
            while queue:
                current = queue.pop()
                for unit in current.album_unit_ids:
                    decision = outcome.decisions.units.get(unit)
                    if decision is None or decision.kept:
                        continue
                    for other in outcome.unit_items(unit):
                        if other.group_id not in chosen:
                            chosen.add(other.group_id)
                            extended.add(other.group_id)
                            queue.append(other)
        groups: list[PlannedGroup] = []
        not_selected: list[dict[str, Any]] = []
        for item in copies:
            if chosen is not None and item.group_id not in chosen:
                not_selected.append(
                    {
                        "group_id": item.group_id,
                        "reason": "not_selected",
                        "message": REFUSAL_MESSAGES["not_selected"],
                        "paths": [member.row.path for member in item.members],
                    }
                )
                continue
            groups.append(PlannedGroup(item, album_extended=item.group_id in extended))
        chosen_refused: list[dict[str, str]] = []
        if chosen_groups is not None:
            groups, chosen_refused = self._chosen_groups(chosen_groups, rows, left_out, auditor)
        missing_ids = (
            []
            if wanted_ids is None
            else [value for value in wanted_ids if value not in {g.group_id for g in groups}]
        )
        if len(groups) > MAX_REMOVE_GROUPS:
            raise DuplicateGroupLimitExceeded(
                f"A duplicates removal plans 1-{MAX_REMOVE_GROUPS} groups; "
                f"these files form {len(groups)}."
            )
        # 0.8.10: each chosen kept copy replaces the ranked one before the refusals,
        # the metadata carry, the playlists and the user data are planned for it.
        if chosen_keep:
            by_id = {group.group_id: group for group in groups}
            for group_id, key in chosen_keep.items():
                chosen_group = by_id.get(group_id)
                if chosen_group is None:
                    raise ValueError(
                        f"keep names the group {group_id}, which the named files do not form as "
                        "a group of copies to remove (or group_ids leaves out); preview its files "
                        "first and use the group_id the preview lists."
                    )
                member = next(
                    (
                        member
                        for member in chosen_group.item.members
                        if normalize_path(Path(member.row.path)) == key
                    ),
                    None,
                )
                if member is None:
                    raise ValueError(
                        f"keep names a file outside the group {group_id}; choose one of its copies."
                    )
                refused = auditor.keep_chosen(chosen_group.item, member.row.path)
                if refused is not None:
                    chosen_group.refused.append(refused)
                    chosen_group.detail["keep"] = member.row.path
        if own_copies:
            going = {
                normalize_path(Path(member.row.path))
                for group in groups
                for member in group.item.removed
                if member.own_copy_of is not None
            }
            if left := [str(path) for key, path in own_copies.items() if key not in going]:
                raise ValueError(
                    "remove_own_copies names a file that is no copy of yours beside its song in "
                    f"these groups, or the last file of its group: {left[0]}"
                )
        changes = (
            _protect_copies(groups, auditor, protected, bulk=omit_kept_groups) if protected else {}
        )
        roots = None
        backup_root = settings_backup_root(user_settings)
        for group in groups:
            for code in group.item.not_removable:
                if code not in group.refused:
                    group.refused.append(code)
            if group.item.kept is None:
                group.refused.append("not_a_duplicate")
                continue
            # 0.8.33: read at preview (off the GUI thread: the desktop asks through a task) and
            # again just before each move (``_remove``).
            same_file = _same_file_removals(group)
            if same_file:
                group.refused.append(SAME_FILE_CODE)
                group.detail["same_file"] = same_file
                continue
            changed = self._changed_members(group.item)
            if changed is not None:
                group.refused.append(changed[0])
                group.detail["changed"] = changed[1]
            if group.refused:
                continue
            if group.item.carry is not None and group.item.carry.get("held"):
                # 0.7.68: a compilation album is not carried; the removal goes ahead without it.
                if settings.carry_metadata:
                    group.carry_held = _carry_held_document(group)
                continue
            if group.item.carry is not None and settings.carry_metadata:
                if roots is None:
                    with factory() as session:
                        roots = RootRepository(session).list_roots()
                carry = self._carry_plan(
                    group, roots=roots, settings=user_settings, backup_root=backup_root
                )
                if isinstance(carry, CarryPlan):
                    group.carry = carry
                else:
                    group.refused.append(str(carry.get("reason") or "carry_refused"))
                    group.detail["carry"] = carry
        playlist_status = self._check_playlists(groups, user_settings)
        # 0.7.98 part A: each removed copy's user data and what it gives.
        user_data_status = self._user_data().plan_removal(
            groups, user_settings, roots=roots, backup_root=backup_root
        )
        destinations = {
            member.row.path: removal_destination(
                Path(member.row.path), user_settings.local_removal_destination
            )
            for group in groups
            if group.removable
            for member in group.item.removed
        }
        if backup_root is None:
            for group in groups:
                if group.removable and (
                    group.carry is not None
                    or any(
                        destinations[member.row.path] == "managed_recovery"
                        for member in group.item.removed
                    )
                ):
                    group.refused.append("backup_directory_required")
        if outcome is not None:
            _refuse_partial_albums(groups, outcome)
        removable = [group for group in groups if group.removable]
        removed = [member.row for group in removable for member in group.item.removed]
        local_playlists = preview_playlist_removal(
            factory,
            {row.path: destinations[row.path] for row in removed},
            enabled=user_settings.playlist_files_follow_changes,
            choice=playlist_removal_choice,
            successors=(
                {
                    member.row.path: Path(
                        playlist_target(
                            group, member, user_settings.duplicate_copies_playlist_target
                        )
                    )
                    for group in removable
                    for member in group.item.removed
                }
                if allow_playlist_files and playlist_removal_choice != "leave_playlists"
                else None
            ),
        )
        if (
            local_playlists.edits or problems_needing_choice(local_playlists.problems)
        ) and not allow_playlist_files:
            raise PlaylistRemovalPreviewRequired()
        local_playlists.require_recovery_root(backup_root)
        removal_refusal = (
            "Choose a recovery folder in Safety settings before removing these files."
            if local_playlists.choice == "use_recovery" and backup_root is None
            else None
        )
        companions = self._service._library_companion_plan(
            removed, local_playlists.removal_settings(user_settings)
        )
        authority: dict[str, Any] = {
            "operation": "library.duplicates.remove",
            "settings": settings.document(),
            "backup_root": None if backup_root is None else str(backup_root),
            "synchronize_plex": synchronize_plex and user_settings.plex_sync_mode != "prepare",
            "groups": [group.authority() for group in removable],
            "removal_destinations": dict(local_playlists.destinations),
            # 0.7.89: which retained copy the removed copies' playlist entries go to.
            "playlist_target": user_settings.duplicate_copies_playlist_target,
            # 0.7.98 part A: the user-data carry's settings.
            "user_data": DuplicateUserDataOperations.settings_document(user_settings),
            **companions.authority(),
            **local_playlists.authority(),
        }
        if protected:
            authority["kept_paths"] = sorted(protected)
            if omit_kept_groups:
                authority["omit_kept_groups"] = True
        if held:
            # 0.7.87: bound only when present, so every other confirmation is unchanged.
            authority["held_paths"] = sorted(held)
        if allow_other_albums:
            authority["allow_other_albums"] = True
        if chosen_keep:
            # 0.8.10: bound only when present, so every other confirmation is
            # unchanged; each group's authority binds the chosen kept copy and its carries too.
            authority["keep"] = dict(sorted(chosen_keep.items()))
        if own_copies:
            # 0.9.11: bound only when present, so every other confirmation is unchanged.
            authority["remove_own_copies"] = sorted(own_copies)
        if chosen_groups is not None:
            # 0.9.10: bound only when present, so every other confirmation is unchanged.
            authority["chosen"] = [chosen.document() for chosen in chosen_groups]
        from beatneat.db.proposal_continuity import proposals_leaving

        with self._service.session_factory() as session:
            proposals = proposals_leaving(
                session, [member.row.path for group in removable for member in group.item.removed]
            )
        if proposals:
            authority["proposals_removed"] = proposals
        return {
            "groups": groups,
            "removable": removable,
            "others": others,
            "not_selected": not_selected,
            "missing_group_ids": missing_ids,
            "refused_files": refused_files,
            "chosen_refused": chosen_refused,
            "keep_changes": changes,
            "held_paths": [str(requested[key]) for key in sorted(held)],
            "authority": authority,
            "confirmation_id": (
                _digest(authority)
                if removable and not local_playlists.choice_required and removal_refusal is None
                else None
            ),
            "settings": settings,
            "user_settings": user_settings,
            "companions": companions,
            "backup_root": backup_root,
            "playlists": playlist_status,
            "local_playlists": local_playlists,
            "removal_refusal": removal_refusal,
            "user_data": user_data_status,
            "auditor": auditor,
        }

    def _chosen_groups(
        self,
        chosen_groups: Sequence[ChosenGroup],
        rows: Sequence[CopyRow],
        left_out: Mapping[str, str],
        auditor: DuplicateCopiesAuditor,
    ) -> tuple[list[PlannedGroup], list[dict[str, str]]]:
        """0.9.10: the groups a person decided, each checked like any outside input: its files
        still form this group, and each is the file the person saw. Any other group is refused as
        a whole (key, reason and file)."""

        named = [file.key for chosen in chosen_groups for file in chosen.files]
        if len(set(named)) != len(named) or len({each.key for each in chosen_groups}) != len(
            chosen_groups
        ):
            raise ValueError("A chosen file and its group are named once.")
        now = {
            group.key: group
            for group in DuplicateAnalysisService(self._service.session_factory).read_look_alikes(
                keys=[chosen.key for chosen in chosen_groups], member_limit=GROUP_COPIES
            )
        }
        row_of = {normalize_path(Path(row.path)): row for row in rows}
        refused: list[dict[str, str]] = []
        accepted: list[ChosenGroup] = []
        for chosen in chosen_groups:
            video = next((file for file in chosen.files if file.key in left_out), None)
            problem = chosen_problem(chosen, now.get(chosen.key))
            if video is not None:
                reason, path = left_out[video.key], video.path
            elif problem is not None:
                reason, path = problem.reason, problem.path
            elif any(file.key not in row_of for file in chosen.files) or auditor.has_saved_pair(
                [row_of[file.key] for file in chosen.files]
            ):
                reason, path = "not_a_group", chosen.stays[0].path
            else:
                accepted.append(chosen)
                continue
            refused.append({"key": chosen.key, "reason": reason, "path": str(path)})
        items = ordered_reads(
            lambda chosen: auditor.chosen_item(
                [row_of[file.key] for file in chosen.stays],
                [row_of[file.key] for file in chosen.goes],
            ),
            accepted,
        )
        groups = [
            PlannedGroup(item, detail={"chosen": chosen.key})
            for chosen, item in zip(accepted, items, strict=True)
        ]
        return groups, refused

    def _changed_members(self, item: GroupItem) -> tuple[str, list[str]] | None:
        changed: list[str] = []
        for member in item.members:
            try:
                stat = Path(member.row.path).stat()
            except OSError:
                return "unavailable", [member.row.path]
            if (
                stat.st_size != member.row.size_bytes
                or stat.st_mtime_ns != member.row.modified_time_ns
            ):
                changed.append(member.row.path)
        return ("changed_since_scan", changed) if changed else None

    def _carry_plan(
        self,
        group: PlannedGroup,
        *,
        roots: Sequence[Any],
        settings: UserSettings,
        backup_root: Path | None,
    ) -> CarryPlan | dict[str, Any]:
        carry = cast(dict[str, Any], group.item.carry)
        kept = group.kept
        path = Path(kept.row.path)

        def refuse(reason: str, message: str) -> dict[str, Any]:
            return {"path": str(path), "reason": reason, "message": message}

        if carry.get("refused"):
            return refuse(str(carry["refused"]), REFUSAL_MESSAGES[str(carry["refused"])])
        if backup_root is None:
            return refuse(
                "backup_directory_required", REFUSAL_MESSAGES["backup_directory_required"]
            )
        values = self._carried_values(carry)
        if values is not None:
            # 0.8.21, ruling (dm): a junk genre is never carried, and the kept
            # copy's real genre is never replaced by a junk or missing one (a duplicates
            # pass once wrote "BadMusic" over a copy's "Rock").
            values = replace(
                values,
                genre=self._service._genre_policy().carried(values.genre, kept.row.genre),
                keep_artist_list_version=keep_artist_list_version(path, settings),
            )
        if values is None:
            return refuse(
                "carry_refused",
                "The removed copy's reviewed values could not be read from its journaled write.",
            )
        library_root = containing_mutation_root(path, roots, settings)
        if library_root is None:
            return refuse(
                "carry_refused",
                "The kept copy must belong to an available saved library root to be written.",
            )
        # 0.8.63: the verdict this audit measured in memory, else the saved one.
        integrity_state, integrity_findings = kept.verdict()
        refusal = write_refusal(
            path,
            integrity_state=integrity_state,
            integrity_findings=integrity_findings,
            values=values,
            rehearse=settings.rehearse_tag_writes,
            target=path,
            backup_root=backup_root,
            max_path=settings_max_path(settings),
        )
        if refusal is not None:
            document = refusal.document(path)
            document["write_reason"] = document.get("reason")
            document["reason"] = "carry_refused"
            return document
        relative = with_visible_filename(PureWindowsPath(*path.relative_to(library_root).parts))
        if library_root.joinpath(*relative.parts) != path:
            return refuse(
                "carry_refused", "The kept copy's name starts with '.'; rename it before writing."
            )
        # 0.8.x (unreleased): the removal binds the kept copy's path as the removed copies'
        # successor, so a kept copy whose path is too long to write is held, not renamed here.
        held = held_path_refusal(path, library_root, settings)
        if held is not None:
            held["write_reason"] = held["reason"]
            held["reason"] = "carry_refused"
            return held
        return CarryPlan(
            record_id=kept.row.record_id,
            path=path,
            size_bytes=kept.row.size_bytes,
            modified_time_ns=kept.row.modified_time_ns,
            library_root=library_root,
            values=values,
            target_relative=relative,
            group_id=group.group_id,
            source_path=str(carry.get("source_path")),
            kind=str(carry.get("kind")),
            recording_id=kept.row.recording_id
            or next(
                (
                    member.row.recording_id
                    for member in group.item.removed
                    if member.row.recording_id
                ),
                None,
            ),
        )

    def _carried_values(self, carry: Mapping[str, Any]) -> ManagedID3Values | None:
        """The exact values to write: the removed copy's last journaled managed values, or its
        verified tags read again now."""

        if carry.get("kind") == "written" and carry.get("write_operation_id"):
            events = FileTransactionEventStore(self._service.session_factory).load_transaction(
                str(carry["write_operation_id"])
            )
            for event in reversed(events):
                if event.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                    continue
                try:
                    manifest = deserialize_mutation_manifest(
                        str(event.payload.get("manifest_document"))
                    )
                except ValueError:
                    return None
                return replace(
                    manifest.managed_values,
                    involved_people=None,
                    exact_credits=None,
                    remove_copied_v1_comment=None,
                )
            return None
        source = Path(str(carry.get("source_path")))
        inspection = inspect_media(source)
        if inspection.status == "error":
            return None
        metadata = inspection.metadata
        artist = "; ".join(metadata.artists) or None
        if not metadata.title or not artist:
            return None
        try:
            return ManagedID3Values(
                title=metadata.title,
                artist=artist,
                album_artist=metadata.album_artist,
                album=metadata.album,
                track_number=metadata.track_number,
                track_total=metadata.track_total,
                disc_number=metadata.disc_number,
                disc_total=metadata.disc_total,
                date=metadata.date,
                genre=metadata.genre,
                composer=metadata.composer,
                producer=metadata.producer,
                publisher=metadata.publisher,
            )
        except (TypeError, ValueError):
            return None

    def _check_playlists(
        self, groups: Sequence[PlannedGroup], settings: UserSettings
    ) -> dict[str, Any]:
        """Refuse groups whose removed copies are in a static playlist the carry cannot follow."""

        candidates = [group for group in groups if group.removable]
        if not candidates:
            return {"status": "not_needed"}
        if not settings.plex_enabled:
            return {"status": "plex_off", "message": "Plex is off; no playlist is read."}
        try:
            _plex_settings, _client, mapper = self._service._configured_plex()
        except ValueError as exc:
            return {"status": "not_configured", "message": str(exc)}
        removed = [Path(member.row.path) for group in candidates for member in group.item.removed]
        try:
            memberships = self._service._plex_playlists().memberships(removed)
        except Exception as exc:
            for group in candidates:
                group.refused.append("playlists_unreadable")
            return {"status": "unreadable", "message": str(exc) or type(exc).__name__}
        held = 0
        for group in candidates:
            for member in group.item.removed:
                titles = memberships.get(normalize_path(Path(member.row.path)))
                if not titles:
                    continue
                held += 1
                group.playlists[member.row.path] = titles
                if not settings.plex_playlist_carry:
                    if "playlist_carry_off" not in group.refused:
                        group.refused.append("playlist_carry_off")
                    continue
                target = playlist_target(group, member, settings.duplicate_copies_playlist_target)
                try:
                    mapper.to_plex(Path(target))
                except Exception:
                    if "kept_copy_outside_plex" not in group.refused:
                        group.refused.append("kept_copy_outside_plex")
        return {"status": "read", "removed_copies_in_playlists": held}

    # -- removal: preview, execute --------------------------------------------------------------

    def preview(
        self,
        *,
        paths: Sequence[Path],
        group_ids: Sequence[str] | None = None,
        synchronize_plex: bool = True,
        held_paths: Sequence[Path] = (),
        recovery_capacity: bool = True,
        keep: Mapping[str, Path] | None = None,
        allow_other_albums: bool = False,
        carry_metadata: bool = True,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        allow_playlist_files: bool = True,
        chosen: Sequence[ChosenGroup] | None = None,
        remove_own_copies: Sequence[Path] = (),
        kept_paths: Sequence[Path] = (),
        omit_kept_groups: bool = False,
    ) -> dict[str, Any]:
        """Plan the named files' groups and bind the plan into a confirmation id (read-only).

        ``keep`` (0.8.10) maps a group id of this plan to the copy the user chose to
        keep instead of a ranked one. It replaces the kept copy of its own format class only:
        with one copy per format class the other class's kept copy stays kept (a choice in a
        class that kept nothing is kept in addition), with ``single_best`` it is the one copy
        kept. The copies of its class are removed in its favour, and the metadata carry, the
        user data, the playlists and the refusals are planned for it (``kept_by`` "you"). A
        group the whole-album rule decided is refused ``keep_choice_whole_album``; a group id
        the named files do not form, or a file outside its group, refuses the whole preview.

        ``held_paths`` (0.7.87, internal: a planned batch of a split component) are named so
        their whole albums are complete but never grouped, kept or removed.

        ``recovery_capacity`` (0.7.88 part A, internal): False leaves the capacity check out
        (``recovery_capacity`` None); the planned batches forecast every batch from one
        measurement instead of walking (and reserving in) the recovery folder per batch. The
        need is always reported (``recovery_need``).

        ``chosen`` (0.9.10, internal: Fingerprint look-alikes) names whole groups of identical
        fingerprints as a person decided them, in place of ``paths``. Nothing is compared or
        ranked again, a damaged copy may stay, and the reviewed tags are not carried; the rest
        (playlists, ratings, plays, recovery, Undo) is planned as for any other group. A group
        that is not the one the person saw is listed in ``chosen_refused``.

        ``remove_own_copies`` (0.9.11): the copies the person made in the Sound workshop and
        chose to remove. Every other one stays (``duplicate_copies_sound_workshop``).
        """

        planned = self._plan(
            remove_own_copies=remove_own_copies,
            kept_paths=kept_paths,
            omit_kept_groups=omit_kept_groups,
            paths=paths,
            group_ids=group_ids,
            synchronize_plex=synchronize_plex,
            held_paths=held_paths,
            keep=keep,
            allow_other_albums=allow_other_albums,
            carry_metadata=carry_metadata,
            playlist_removal_choice=playlist_removal_choice,
            allow_playlist_files=allow_playlist_files,
            chosen_groups=chosen,
        )
        return self._preview_document(planned, recovery_capacity=recovery_capacity)

    def _media_server_notes(
        self, planned: Mapping[str, Any], removable: Sequence[PlannedGroup]
    ) -> list[str]:
        """0.8.64: "JRiver history will be carried to the kept copy." when JRiver is on and
        Duplicate copies: user data is not Off. Nothing is read from JRiver here."""

        if not removable:
            return []
        user_data = planned["authority"].get("user_data") or {}
        if user_data.get("duplicate_copies_carry_user_data") == "off":
            return []
        jriver = self._service._settings().media_server_jriver
        if not jriver.enabled or not jriver.url or not jriver.mappings:
            return []
        return [JRIVER_REMOVAL_NOTE]

    @staticmethod
    def _recovery_need(
        removable: Sequence[PlannedGroup],
        companions: CompanionRemovalPlan,
        local_playlists: PlaylistRemovalPlan,
    ) -> tuple[int, int]:
        """Count the removed copies, carry backups and companion backups going to recovery."""

        removed_files = [
            member
            for group in removable
            for member in group.item.removed
            if local_playlists.destinations[member.row.path] == "managed_recovery"
        ]
        carried = [group.kept for group in removable if group.carry is not None]
        # 0.7.98 part A: each frames-only rating write keeps a backup too.
        frames = [
            carry.write_plan
            for group in removable
            for carry in group.user_data
            if carry.write_plan is not None
        ]
        playlist_sizes = local_playlists.recovery_sizes(local_playlists.destinations)
        return (
            len(removed_files)
            + len(carried)
            + len(frames)
            + len(companions.members)
            + len(playlist_sizes),
            sum(member.row.size_bytes for member in removed_files)
            + sum(kept.row.size_bytes for kept in carried)
            + sum(plan.size_bytes for plan in frames if plan is not None)
            + sum(item.identity.size_bytes for item in companions.members)
            + sum(playlist_sizes),
        )

    def _preview_document(
        self, planned: Mapping[str, Any], *, recovery_capacity: bool = True
    ) -> dict[str, Any]:
        settings = cast(AuditSettings, planned["settings"])
        profiles = cast(DuplicateCopiesAuditor, planned["auditor"]).profiles
        groups = cast(list[PlannedGroup], planned["groups"])
        removable = cast(list[PlannedGroup], planned["removable"])
        removed_files = [member for group in removable for member in group.item.removed]
        companions = cast(CompanionRemovalPlan, planned["companions"])
        companion_paths_by_owner = companions.paths_by_owner()
        group_documents = [group.document(settings.location_priority) for group in removable]
        playlist_policy = str(planned["authority"]["playlist_target"])
        for group, group_document in zip(removable, group_documents, strict=True):
            group_document["playlist_targets"] = {
                member.row.path: playlist_target(group, member, playlist_policy)
                for member in group.item.removed
                if member.row.path in group.playlists
            }
            for member_document in group_document["members"]:
                if companion_paths := companion_paths_by_owner.get(member_document["path"]):
                    member_document["companion_paths"] = companion_paths
        refused = [group for group in groups if not group.removable]
        refused_documents = [group.document(settings.location_priority) for group in refused]
        if len(groups) == 1:
            # 0.9.10: the steps of this very choice, as the comparison has them: it can differ
            # from the comparison's own when the plan names fewer copies.
            for group_document in (*group_documents, *refused_documents):
                group_document["ranking"] = groups[0].item.ranking_document(settings)
        backup_root = cast(Path | None, planned["backup_root"])
        local_playlists = cast(PlaylistRemovalPlan, planned["local_playlists"])
        need_files, need_bytes = self._recovery_need(removable, companions, local_playlists)
        capacity = (
            None
            if backup_root is None or not need_files or not recovery_capacity
            else self._service._recovery_capacity(
                backup_root,
                planned_file_count=need_files,
                planned_bytes=need_bytes,
                reserve=False,
            )
        )
        return {
            "confirmation_id": planned["confirmation_id"],
            "preview_id": planned["confirmation_id"],
            **planned["keep_changes"],
            "groups": group_documents,
            "companions": companions.document(),
            "companion_refusal": companions.refusal,
            "group_count": len(removable),
            "files_removed": len(removed_files),
            "proposals_removed": len(planned["authority"].get("proposals_removed", {})),
            "bytes_freed": sum(member.row.size_bytes for member in removed_files),
            "carries": [group.carry.document() for group in removable if group.carry],
            "carry_count": sum(1 for group in removable if group.carry is not None),
            # 0.7.68: removals that go ahead without carrying a compilation album.
            "carries_held_compilation": [
                group.carry_held for group in removable if group.carry_held is not None
            ],
            "carries_held_compilation_count": sum(
                1 for group in removable if group.carry_held is not None
            ),
            "refused": refused_documents,
            "refused_count": len(refused),
            "refused_by_reason": _refusal_counts(refused),
            "not_selected": planned["not_selected"],
            "missing_group_ids": planned["missing_group_ids"],
            "refused_files": planned["refused_files"],
            **(
                {"chosen_refused": planned["chosen_refused"]}
                if "chosen" in planned["authority"]
                else {}
            ),
            # 0.7.87: files held in this batch (their groups span batches of a split component).
            **(
                {"held_paths": planned["held_paths"], "held_count": len(planned["held_paths"])}
                if planned["held_paths"]
                else {}
            ),
            "not_grouped": [
                {
                    "status": item.status,
                    "paths": [member.row.path for member in item.members],
                    "reasons": item.reasons,
                }
                for item in cast(list[GroupItem], planned["others"])
            ],
            "playlists": planned["playlists"],
            # 0.7.98 part A: what each retained copy receives.
            "user_data": planned["user_data"],
            "user_data_carries": [
                carry.document()
                for group in removable
                for carry in group.user_data
                if carry.carries
            ],
            "user_data_carry_count": sum(
                1 for group in removable for carry in group.user_data if carry.carries
            ),
            "synchronize_plex": planned["authority"]["synchronize_plex"],
            # 0.8.64: one plain line per other program that carries history after the removal
            # (from its waiting list; a removal never waits for or reads that program, in either
            # update mode: ``after_duplicates_write`` only queues its follow-ups, T1018).
            "media_server_notes": self._media_server_notes(planned, removable),
            "settings": settings.document(),
            # 0.7.88 part B: where the detailed model's profiles came from (None: basic).
            "quality_profiles": None if profiles is None else profiles.document(),
            "destination_policy": "Windows Recycle Bin or verified managed recovery",
            "removal_destinations": dict(local_playlists.destinations),
            "removal_refusal": planned["removal_refusal"],
            **local_playlists.document(planned["confirmation_id"]),
            "recovery_capacity": None if capacity is None else jsonable(capacity),
            # 0.7.88 (part A): what the removal puts in the recovery folder (files, bytes).
            "recovery_need": (
                None if not need_files else {"files": need_files, "bytes": need_bytes}
            ),
            "undo": {"available": True, "note": UNDO_NOTE},
            "read_only": True,
        }

    @owns_batch_reservation
    def execute(
        self,
        *,
        paths: Sequence[Path],
        confirmation_id: str,
        group_ids: Sequence[str] | None = None,
        synchronize_plex: bool = True,
        progress: Callable[[int, int, str], None] | None = None,
        batch_run_id: str | None = None,
        rescan_removed_folders: bool = True,
        held_paths: Sequence[Path] = (),
        keep: Mapping[str, Path] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        allow_other_albums: bool = False,
        carry_metadata: bool = True,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
        expected_local_playlists: Mapping[str, object] | None = None,
        expected_retirement_paths: set[str] | None = None,
        chosen: Sequence[ChosenGroup] | None = None,
        remove_own_copies: Sequence[Path] = (),
        kept_paths: Sequence[Path] = (),
        omit_kept_groups: bool = False,
        _room: BatchReservation | None = None,
    ) -> dict[str, Any]:
        """Re-plan, refuse on change, carry metadata, remove copies, synchronize Plex.

        ``chosen`` (0.9.10): the preview's chosen groups. Each is carried and removed on its own,
        so a Pause or Cancel leaves every later group as it was.

        0.8.64: ``_room`` (internal) owns the run's room in the recovery folder: its check
        reserves it once, the removals inside take their share, and what no copy used goes back.

        0.8.23: with ``is_cancelled`` (an operation run, a desktop job with Stop) the
        metadata carries are written in chunks of 64 (each its own bulk transaction) and the
        removals stop between two groups; a group is carried and removed whole or not started
        (``not_started``), and ``library.duplicates.restore`` of the run restores every chunk.

        ``keep`` (0.8.10): the preview's chosen kept copies, planned again the same
        way (the confirmation binds them).

        ``held_paths`` (0.7.87, internal): the preview's held files, re-planned the same way.

        ``batch_run_id`` (0.7.82 part B, internal): the planned run this batch belongs to
        (``library.duplicates.remove.batches.execute``); each removal journals it as
        ``duplicate_batch_run_id``, so the whole planned run is restored by that id.

        ``rescan_removed_folders`` (0.7.86, internal): with ``synchronize_plex``, the folders
        the removed copies left are rescanned once after the kept copies' sync (those it
        scanned are covered) and Plex is verified to list the removed paths no longer
        (``plex_rescan``). The planned batches pass False and rescan once after their last
        batch.
        """

        planned = self._plan(
            paths=paths,
            group_ids=group_ids,
            synchronize_plex=synchronize_plex,
            held_paths=held_paths,
            keep=keep,
            allow_other_albums=allow_other_albums,
            carry_metadata=carry_metadata,
            playlist_removal_choice=playlist_removal_choice,
            allow_playlist_files=batch_run_id is None or expected_local_playlists is not None,
            chosen_groups=chosen,
            remove_own_copies=remove_own_copies,
            kept_paths=kept_paths,
            omit_kept_groups=omit_kept_groups,
        )
        local_playlists = cast(PlaylistRemovalPlan, planned["local_playlists"])
        if expected_local_playlists is not None and (
            batch_run_id is None or local_playlists.authority() != expected_local_playlists
        ):
            raise ValueError("The local playlist plan changed during the swap. Both copies stay.")
        if local_playlists.choice_required:
            raise ValueError(
                "Choose how to handle the affected playlists and preview removal again."
            )
        if planned["removal_refusal"] is not None:
            raise ValueError(str(planned["removal_refusal"]))
        if planned["confirmation_id"] is None:
            raise ValueError("Nothing to remove; no file changed.")
        if confirmation_id != planned["confirmation_id"]:
            raise ValueError(
                "The files, their groups or the settings changed since the preview; nothing was "
                "removed. Preview again."
            )
        if expected_local_playlists is None:
            local_playlists.require_playlist_exceptions(
                confirmation_id, playlist_exception_confirmation_id
            )
        removable = cast(list[PlannedGroup], planned["removable"])
        if expected_retirement_paths is not None:
            actual = {
                normalize_path(Path(member.row.path))
                for group in removable
                for member in group.item.removed
            }
            if batch_run_id is None or not actual.issubset(expected_retirement_paths):
                raise ValueError("The duplicate plan would retire a copy outside the swap preview.")
        user_settings = cast(UserSettings, planned["user_settings"])
        synchronize_plex = planned["authority"]["synchronize_plex"]
        backup_root = cast(Path | None, planned["backup_root"])
        companions = cast(CompanionRemovalPlan, planned["companions"])
        if companions.refusal is not None:
            raise ValueError(companions.refusal)
        local_playlists.require_ready(self._service.session_factory)
        # Only the metadata carries can change a kept song's identity. Rating frames cannot.
        carries = [group.carry for group in removable if group.carry is not None]
        check_unread_moves(self._service, carries)
        room = _room or BatchReservation()
        need_files, need_bytes = self._recovery_need(removable, companions, local_playlists)
        if need_files:
            if backup_root is None:
                raise ValueError("Choose a recovery folder before removing these copies.")
            self._service._require_recovery_capacity(
                self._service._batch_capacity(room, backup_root, files=need_files, size=need_bytes)
            )
        run_id = uuid4().hex
        started = time.monotonic()
        # 0.7.71 (part D): Plex's highest track key before anything is written, so the kept
        # copies' sync finds a moved or renamed copy among the new items and its scan wait goes
        # on while Plex indexes them (plex_scan_progress_wait_seconds).
        track_watermark = (
            self._service._plex_track_watermark()
            if synchronize_plex and user_settings.plex_enabled
            else None
        )
        # 1. and 2. The carries and the removals; a person's groups one after the other.
        move = partial(
            self._carry_and_remove,
            planned=planned,
            run_id=run_id,
            progress=progress,
            batch_run_id=batch_run_id,
            is_cancelled=is_cancelled,
            approved_playlists=(
                RemovalPlaylistBatch(local_playlists) if local_playlists.edits else None
            ),
            room=room,
        )
        moved = (
            move(removable, carries)
            if chosen is None
            else self._one_by_one(move, removable, user_settings, progress, is_cancelled)
        )
        carry_result, outcomes = moved.carry_result, moved.outcomes
        user_data_results, removal = moved.user_data, moved.removal
        reporter = batch_failures.active()
        stopped_early = bool(reporter and reporter.reason)
        companion_completed, companion_failed = (
            ([], [])
            if stopped_early
            else recover_confirmed_companions(
                companions,
                removed={Path(entry["path"]) for entry in removal["completed"]},
                journal=DuplicateRecoveryEventStore(self._service.session_factory),
                run_id=run_id,
                duplicate_run_id=run_id,
                duplicate_batch_run_id=batch_run_id,
            )
        )
        recovered_paths = {item["path"] for item in companion_completed}
        companion_paths_by_owner = companions.paths_by_owner()
        gone = {normalize_path(Path(entry["path"])) for entry in removal["completed"]}
        for item in companions.members:
            if any(normalize_path(owner) in gone for owner in item.owners):
                room.kept(1, item.identity.size_bytes)
        for entry in removal["completed"]:
            if companion_paths := [
                path
                for path in companion_paths_by_owner.get(entry["path"], ())
                if path in recovered_paths
            ]:
                entry["companion_paths"] = companion_paths
        by_group: dict[str, dict[str, Any]] = {}
        receipts = user_settings.duplicates_receipt_user_data == "per_group"
        for group in removable:
            if any(item["group_id"] == group.group_id for item in outcomes):
                continue
            by_group[group.group_id] = {
                # 0.7.98 part A: the group's user-data carries.
                "user_data_carry_ids": [
                    carry.carry_id for carry in group.user_data if carry.carry_id
                ],
                # 0.8.0: what the group carried, in the receipt, and the run id
                # its carries are journaled under (duplicates_receipt_user_data).
                **(
                    {
                        "user_data_carry": group_carry_receipt(
                            group.user_data,
                            [
                                result
                                for result in user_data_results
                                if result.get("group_id") == group.group_id
                            ],
                            playlists=group.playlists,
                            playlist_targets={
                                member.row.path: playlist_target(
                                    group, member, user_settings.duplicate_copies_playlist_target
                                )
                                for member in group.item.removed
                            },
                            journal_run_id=run_id,
                        )
                    }
                    if receipts
                    else {}
                ),
                "group_id": group.group_id,
                "status": "removed",
                "proof_kind": group.item.proof_kind,
                "kept_path": group.kept.row.path,
                "kept_paths": [member.row.path for member in group.item.kept_members],
                "album_rule": group.item.album_rule,
                "kept_because": group.item.kept_because,
                # 0.8.10: "you" when the user chose the kept copy (``keep``).
                "kept_by": group.item.kept_by,
                # 0.7.88 part B: the quality model and the kept copy's quality in words.
                "quality_model": group.item.quality_model,
                "kept_quality": None
                if group.kept.ranked is None
                else group.kept.ranked.quality_summary,
                "carry_operation_id": group.detail.get("carry_operation_id"),
                "carry_held": group.carry_held,
                "removed": [],
                "failed": [],
            }
        for entry in removal["completed"]:
            target = by_group.get(str(entry["group_id"]))
            if target is not None:
                target["removed"].append(entry)
        for entry in removal["failed"]:
            target = by_group.get(str(entry["group_id"]))
            if target is not None:
                target["failed"].append(entry)
        for target in by_group.values():
            if target["failed"]:
                target["status"] = "partial" if target["removed"] else "failed"
            elif stopped_early and not target["removed"]:
                target["status"] = "not_started"
            outcomes.append(target)
        outcomes.sort(key=lambda item: str(item["group_id"]))
        # 2b. 0.8.36 part DQ: a copy kept with a repairable finding (it was clearly better than
        # the copies without one) is repaired with the removal, before Plex reads it.
        kept_repairs: list[dict[str, Any]] = []
        if not stopped_early and user_settings.duplicate_copies_repair_kept_copies == "repair":
            done_groups = {str(item["group_id"]) for item in outcomes if item.get("removed")}
            wanted = [
                member.row.path
                for group in removable
                if group.group_id in done_groups
                for member in group.item.kept_members
                if member.ranked is not None and member.ranked.repair_planned
            ]
            if wanted:
                kept_repairs = repair_kept_copies(self._service, wanted)
        # 3. Synchronize the kept copies with Plex (best effort).
        plex_sync: dict[str, Any] | None = None
        removed_paths = [Path(str(entry["path"])) for entry in removal["completed"]]
        kept_paths = sorted(
            {
                Path(str(candidate))
                for item in outcomes
                for entry in item.get("removed") or []
                # 0.7.89: the playlist target is synchronized too, so its entries carry.
                for candidate in (
                    entry.get("successor_path") or item["kept_path"],
                    entry.get("playlist_target"),
                )
                if candidate and Path(str(candidate)).exists()
            },
            key=lambda path: str(path).casefold(),
        )
        if not stopped_early and synchronize_plex and user_settings.plex_enabled and kept_paths:
            if progress and chosen is None:
                progress(
                    len(removal["completed"]),
                    len(removal["completed"]) + len(removal["failed"]),
                    "Updating Plex.",
                )
            plex_sync = self._synchronize_plex(
                kept_paths,
                removed_paths,
                new_items_after=track_watermark,
                removal_run=batch_run_id or run_id,
            )
        # 4. 0.7.86: the removed copies' own folders (the kept copies' sync scans only folders
        # holding a kept copy), once, then Plex is verified to list them no longer.
        plex_rescan: dict[str, Any] | None = None
        if (
            synchronize_plex
            and user_settings.plex_enabled
            and removed_paths
            and rescan_removed_folders
        ):
            plex_rescan = self._service._plex_folder_rescan().run(
                removed_paths,
                kind="removed",
                covered=_folders_scanned_by(plex_sync, kept_paths),
                origin="library.duplicates.remove.execute",
            )
        removed_count = sum(len(item.get("removed") or []) for item in outcomes)
        failed_count = sum(len(item.get("failed") or []) for item in outcomes)
        status = (
            "completed"
            if removed_count
            and not failed_count
            and not companion_failed
            and all(o["status"] == "removed" for o in outcomes)
            else "partial"
            if removed_count
            else "failed"
        )
        unstarted = len(removal["not_started"]) + sum(
            1 for item in outcomes if item.get("status") == "not_started"
        )
        if stopped_early:
            unstarted = (
                sum(len(group.item.removed) for group in removable) - removed_count - failed_count
            )
        return {
            "run_id": run_id,
            "operation_id": run_id,
            **({"batch_run_id": batch_run_id} if batch_run_id else {}),
            "status": status,
            "groups": outcomes,
            "group_count": len(outcomes),
            "files_removed": removed_count,
            "proposals_removed": sum(
                str(path) in planned["authority"].get("proposals_removed", {})
                for path in removed_paths
            ),
            "files_failed": failed_count,
            "companion_completed": companion_completed,
            "companion_failed": companion_failed,
            # 0.8.23: a Stop ended the run between two groups.
            **(
                {
                    "cancelled": True,
                    "not_started_count": unstarted,
                }
                if unstarted
                else {}
            ),
            "bytes_freed": sum(int(entry.get("size_bytes") or 0) for entry in removal["completed"]),
            "metadata_carry": carry_result,
            # 0.8.36 part DQ: the kept copies' repairs (duplicate_copies_repair_kept_copies).
            "kept_repairs": kept_repairs,
            "files_repaired": sum(
                1 for entry in kept_repairs if entry.get("outcome") == "repaired"
            ),
            # 0.7.68: groups removed without carrying their compilation album.
            "carries_held_compilation": [
                item["carry_held"]
                for item in outcomes
                if item.get("carry_held") is not None and item.get("removed")
            ],
            "carries_held_compilation_count": sum(
                1 for item in outcomes if item.get("carry_held") is not None and item.get("removed")
            ),
            "playlist_carry": removal["playlist_carry"],
            # 0.7.98 part A: the user-data carries, per retained copy.
            "user_data_carry": {
                "status": cast(dict[str, Any], planned["user_data"]).get("status"),
                "mode": user_settings.duplicate_copies_carry_user_data,
                "carries": user_data_results,
                "counts": dict(Counter(str(item.get("state")) for item in user_data_results)),
                # 0.8.0: the carries are journaled under this run's id.
                "journal_run_id": run_id,
                "journal": {
                    "operation": "library.duplicates.user_data.journal",
                    "arguments": {"duplicates_run_id": batch_run_id or run_id},
                },
            },
            "plex_sync": plex_sync,
            "plex_rescan": plex_rescan,
            "refused": [
                group.document(cast(AuditSettings, planned["settings"]).location_priority)
                for group in cast(list[PlannedGroup], planned["groups"])
                if not group.removable
            ],
            # 0.8.x (unreleased, migration 0086): Activity's row of the copies the run left
            # out (refused groups, failed carries, failed removals), with their reasons.
            "activity_operation_id": record_left_out(
                self._service.session_factory,
                tool="Duplicates removal",
                items=_left_out(cast(list[PlannedGroup], planned["groups"]), removable, outcomes),
            ),
            "undo": {
                "available": removed_count > 0,
                "operation": "library.duplicates.restore",
                "operation_id": run_id,
                "run_id": run_id,
                "note": UNDO_NOTE,
            },
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _carry_and_remove(
        self,
        groups: Sequence[PlannedGroup],
        metadata_carries: Sequence[CarryPlan],
        *,
        planned: Mapping[str, Any],
        run_id: str,
        progress: Callable[[int, int, str], None] | None,
        batch_run_id: str | None,
        is_cancelled: Callable[[], bool] | None,
        approved_playlists: RemovalPlaylistBatch | None,
        room: BatchReservation,
    ) -> _Moved:
        """Give the kept copies of ``groups`` what the removed ones had, then remove these."""

        user_settings = cast(UserSettings, planned["user_settings"])
        backup_root = cast(Path | None, planned["backup_root"])
        local_playlists = cast(PlaylistRemovalPlan, planned["local_playlists"])
        carries = list(metadata_carries)
        # Carry the reviewed metadata to the kept copies first (0.7.98: with the frames-only
        # rating writes of the user-data carry).
        carries.extend(
            carry.write_plan
            for group in groups
            for carry in group.user_data
            if carry.write_plan is not None
        )
        carry_result: dict[str, Any] | None = None
        carried: dict[str, dict[str, Any]] = {}
        carry_stopped: set[str] = set()
        if carries:
            if backup_root is None:
                raise AssertionError("metadata carries are planned with a backup root")
            # Counted before they are written: a carry that stops may leave its backups.
            room.kept(len(carries), sum(carry.size_bytes for carry in carries))
            try:
                outcome = self._writer().write_isolating(
                    carries,
                    backup_root,
                    user_settings,
                    progress,
                    **chunked_write(self._service, "duplicate-copies", is_cancelled),
                )
            except (MetadataMutationError, BulkMetadataMutationError) as exc:
                outcome = WriteOutcome(stop=stop_document(exc, recovery_required=False))
            carry_result = self._carry_result(outcome, user_settings)
            carry_result.update(chunk_fields(outcome))
            carry_stopped = {
                normalize_path(Path(str(item.get("path"))))
                for item in outcome.not_written
                if item.get("reason") == STOPPED_REASON
            }
            for entry in cast(list[dict[str, Any]], outcome.written["files"]):
                carried[normalize_path(Path(str(entry.get("source") or entry.get("path"))))] = entry
        # Then remove the other copies of every group whose carry (if any) was written.
        outcomes: list[dict[str, Any]] = []
        to_remove: list[tuple[PlannedGroup, Member]] = []
        user_data_results: list[dict[str, Any]] = []
        listener = batch_failures.active()
        for group in groups:
            if listener and listener.reason:
                outcomes.append(
                    {
                        "group_id": group.group_id,
                        "status": "not_started",
                        "message": NOT_STARTED_MESSAGE,
                        "kept_path": group.kept.row.path,
                        "removed": [],
                        "failed": [],
                    }
                )
                continue
            carry_entry = (
                None
                if group.carry is None
                else carried.get(normalize_path(Path(group.kept.row.path)))
            )
            if group.carry is not None and carry_entry is None:
                stopped = normalize_path(Path(group.kept.row.path)) in carry_stopped
                outcomes.append(
                    {
                        "group_id": group.group_id,
                        # 0.8.23: a Stop ended the carries before this group's chunk.
                        "status": "not_started" if stopped else "carry_failed",
                        "message": (
                            NOT_STARTED_MESSAGE if stopped else REFUSAL_MESSAGES["carry_failed"]
                        ),
                        "kept_path": group.kept.row.path,
                        "removed": [],
                        "failed": [],
                    }
                )
                continue
            group.detail["carry_operation_id"] = (
                None if carry_entry is None else carry_entry.get("operation_id")
            )
            # 0.7.98 part A: the user data each retained copy receives.
            carried_user_data = self._carry_user_data(
                group,
                carried,
                run_id=run_id,
                settings=user_settings,
                results=user_data_results,
                batch_run_id=batch_run_id,
            )
            if not carried_user_data:
                if listener:
                    listener.record(user_data_results[-1] if user_data_results else {})
                outcomes.append(
                    {
                        "group_id": group.group_id,
                        "status": "user_data_carry_failed",
                        "message": REFUSAL_MESSAGES["user_data_carry_failed"],
                        "kept_path": group.kept.row.path,
                        "removed": [],
                        "failed": [],
                    }
                )
                continue
            to_remove.extend((group, member) for member in group.item.removed)
        removal = self._remove(
            to_remove,
            run_id=run_id,
            destinations=local_playlists.destinations,
            backup_root=backup_root,
            progress=progress,
            batch_run_id=batch_run_id,
            playlist_policy=user_settings.duplicate_copies_playlist_target,
            user_data=_user_data_details(groups),
            is_cancelled=is_cancelled,
            approved_playlists=approved_playlists,
            room=room,
            written=carried,
        )
        return _Moved(carry_result, outcomes, user_data_results, removal)

    def _one_by_one(
        self,
        move: Callable[..., _Moved],
        groups: Sequence[PlannedGroup],
        settings: UserSettings,
        progress: Callable[[int, int, str], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> _Moved:
        """0.9.10: the groups a person chose, each finished before the next one begins: a group
        that was not reached has given nothing to the copies that stay. Plex's playlists are read
        once for all of them."""

        def not_moved(group: PlannedGroup, status: str, message: str) -> dict[str, Any]:
            return {
                "group_id": group.group_id,
                "status": status,
                "message": message,
                "kept_path": group.kept.row.path,
                "removed": [],
                "failed": [
                    {"path": member.row.path, "message": message}
                    for member in group.item.removed
                    if status == "failed"
                ],
            }

        total = _Moved(None, [], [], {"completed": [], "failed": [], "not_started": []})
        successors = {
            Path(member.row.path): Path(
                playlist_target(group, member, settings.duplicate_copies_playlist_target)
            )
            for group in groups
            for member in group.item.removed
        }
        with self._service._plex_playlists().scope(
            list(successors), operation_kind="library.delete", successors=successors
        ) as playlists:
            for place, group in enumerate(groups):
                stopped = is_cancelled is not None and is_cancelled()
                error = ""
                if not stopped:
                    try:
                        # A group is carried and removed whole: only the next one can be stopped.
                        part = move([group], [], progress=None, is_cancelled=None)
                    except Exception as exc:  # the groups before it stand and are reported
                        error = str(exc) or type(exc).__name__
                        total.outcomes.append(not_moved(group, "failed", error))
                if stopped or error:
                    left = groups[place + bool(error) :]
                    total.outcomes.extend(
                        not_moved(each, "not_started", NOT_STARTED_MESSAGE) for each in left
                    )
                    break
                total.outcomes.extend(part.outcomes)
                total.user_data.extend(part.user_data)
                for name in ("completed", "failed"):
                    total.removal[name].extend(part.removal[name])
                if progress is not None:
                    progress(place + 1, len(groups), "Groups done.")
        total.removal["playlist_carry"] = playlists.summary()
        return total

    def _remove(
        self,
        pairs: Sequence[tuple[PlannedGroup, Member]],
        *,
        run_id: str,
        destinations: Mapping[str, RemovalDestination],
        backup_root: Path | None,
        progress: Callable[[int, int, str], None] | None,
        batch_run_id: str | None = None,
        playlist_policy: str = "same_class",
        user_data: Mapping[str, Mapping[str, object]] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        approved_playlists: RemovalPlaylistBatch | None = None,
        room: BatchReservation | None = None,
        written: Collection[str] = (),
    ) -> dict[str, Any]:
        """``library.delete`` in chunks of 256 files, each removed copy succeeded by its kept
        copy in Plex playlists, the run and group in each journal event.

        0.8.23: ``is_cancelled`` is asked before a chunk that starts a new group (a
        group, a losing album among them, is removed whole or not started); the copies of the
        groups not started are listed in ``not_started``.

        0.7.98 part A: ``user_data`` adds, per removed copy (normalized path), what it
        held (``duplicate_user_data``) and the carry that gave it to a retained copy
        (``duplicate_user_data_carry_id``).

        0.7.89: the playlist successor is the retained copy ``playlist_policy``
        (``duplicate_copies_playlist_target``) chooses; ``duplicate_kept_path`` still names the
        copy it was removed in favour of, and ``duplicate_retained_paths`` every copy kept.

        0.9.10: right before each file moves, a copy that stays must be on the disk, unchanged
        but for this run's own writes (``written``).
        """

        staying = _StayingCopies([group for group, _member in pairs], written)
        completed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        carries: list[dict[str, Any]] = []
        group_of: dict[str, PlannedGroup] = {}
        member_of: dict[str, Member] = {}
        not_started: list[str] = []
        reporter = batch_failures.active()
        if reporter and reporter.failed_removals:
            pending = []
            for group, member in pairs:
                prior = reporter.failed_removals.get(str(member.row.path))
                if prior is not None:
                    failed.append(prior)
                else:
                    pending.append((group, member))
            pairs = pending
        for start in range(0, len(pairs), _DELETE_CHUNK):
            if reporter and reporter.reason:
                not_started.extend(str(member.row.path) for _group, member in pairs[start:])
                break
            if (
                is_cancelled is not None
                and (start == 0 or pairs[start - 1][0] is not pairs[start][0])
                and is_cancelled()
            ):
                not_started = [str(member.row.path) for _group, member in pairs[start:]]
                break
            chunk = list(pairs[start : start + _DELETE_CHUNK])
            # 0.8.33: checked again just before the move: a copy that is now another name of
            # a kept copy's file is not removed (its group's preview did not see it so).
            for group, member in list(chunk):
                if member.row.path in _same_file_removals(group):
                    chunk.remove((group, member))
                    failed.append(
                        {
                            "path": member.row.path,
                            "group_id": group.group_id,
                            "reason": SAME_FILE_CODE,
                            "message": REFUSAL_MESSAGES[SAME_FILE_CODE],
                        }
                    )
                    if reporter and reporter.record(failed[-1]) == "stop":
                        not_started.extend(str(other.row.path) for _, other in chunk)
                        not_started.extend(
                            str(other.row.path) for _, other in pairs[start + _DELETE_CHUNK :]
                        )
                        break
            if reporter and reporter.reason:
                break
            if not chunk:
                continue
            files = [Path(member.row.path) for _group, member in chunk]
            # Each removed copy's successor: the kept copy it is removed for (0.7.66: a losing
            # album's copy goes to the kept album's copy, a loose copy to the best kept copy).
            successor_of = {
                normalize_path(Path(member.row.path)): (
                    group.item.successor_of(member) or group.kept
                ).row.path
                for group, member in chunk
            }
            target_of = {
                normalize_path(Path(member.row.path)): playlist_target(
                    group, member, playlist_policy
                )
                for group, member in chunk
            }
            successors = {
                Path(member.row.path): Path(target_of[normalize_path(Path(member.row.path))])
                for _group, member in chunk
            }
            details: dict[Path, Mapping[str, object]] = {}
            for group, member in chunk:
                group_of[normalize_path(Path(member.row.path))] = group
                member_of[normalize_path(Path(member.row.path))] = member
                decision = member.album_decision
                ranked = member.ranked
                details[Path(member.row.path)] = {
                    "duplicate_run_id": run_id,
                    # 0.7.82 part B: the planned run of this batch (None outside one).
                    **({"duplicate_batch_run_id": batch_run_id} if batch_run_id else {}),
                    "duplicate_group_id": group.group_id,
                    # Keep the labels with the receipt even after both paths leave the Library.
                    "duplicate_removed_song": [
                        member.row.title,
                        member.row.artist,
                        member.row.album,
                    ],
                    "duplicate_kept_song": [
                        group.kept.row.title,
                        group.kept.row.artist,
                        group.kept.row.album,
                    ],
                    "duplicate_kept_path": successor_of[normalize_path(Path(member.row.path))],
                    # 0.8.10: who chose the kept copy ("ranking" or "you").
                    "duplicate_kept_by": group.item.kept_by,
                    "duplicate_proof_kind": cast(str, group.item.proof_kind),
                    "duplicate_carry_operation_id": cast(
                        str | None, group.detail.get("carry_operation_id")
                    ),
                    "duplicate_album_rule": group.item.album_rule,
                    "duplicate_album_decision": None if decision is None else decision.code,
                    "duplicate_album_unit_id": None
                    if member.album_unit is None
                    else member.album_unit.unit_id,
                    # 0.7.68: the kept copy's carry was held back (a compilation album).
                    "duplicate_carry_held": None
                    if group.carry_held is None
                    else "carry_held_compilation",
                    "duplicate_carry_held_reasons": None
                    if group.carry_held is None
                    else group.carry_held.get("reasons"),
                    # 0.7.88 part B: the quality model and why this copy lost, in words.
                    "duplicate_quality_model": group.item.quality_model,
                    "duplicate_quality_summary": None if ranked is None else ranked.quality_summary,
                    "duplicate_quality_reason": None if ranked is None else ranked.quality_reason,
                    # 0.8.36 part DQ: the removed copy's integrity verdict (its record forgets it
                    # at the removal; the re-audit of past removals reads it here).
                    "duplicate_removed_integrity": member.integrity,
                    # 0.7.89: where its playlist entries went, and every copy the group kept
                    # (a later plex.playlists.duplicate_removals repair chooses among them).
                    "duplicate_playlist_target": target_of[normalize_path(Path(member.row.path))],
                    "duplicate_playlist_policy": playlist_policy,
                    "duplicate_retained_paths": [
                        copy.document() for copy in retained_copies(group)
                    ],
                    **dict((user_data or {}).get(normalize_path(Path(member.row.path))) or {}),
                }
            try:
                # The outer confirmation owns companion and playlist scope across all chunks.
                preview = self._service.preview_library_delete(
                    files,
                    include_companions=False,
                    include_playlist_files=False,
                    _approved_playlists=approved_playlists,
                    _check_capacity=False,
                )
                result = self._service.execute_library_delete(
                    files,
                    confirmation_id=str(preview["confirmation_id"]),
                    successor_paths=successors,
                    event_details=details,
                    rescan_plex=False,  # 0.7.86: rescanned once for the whole removal
                    include_companions=False,
                    include_playlist_files=False,
                    _approved_playlists=approved_playlists,
                    expected_destinations={
                        normalize_path(Path(member.row.path)): destinations[member.row.path]
                        for _group, member in chunk
                    },
                    expected_recovery_root=backup_root,
                    _refusal=staying.refusal,
                    _room=room,
                )
            except Exception as exc:
                message = str(exc) or type(exc).__name__
                for group, member in chunk:
                    failed.append(
                        {"path": member.row.path, "group_id": group.group_id, "message": message}
                    )
                if reporter:
                    reporter.record(exc, count=len(chunk))
                continue
            not_started.extend(result.get("remaining") or [])
            for entry in cast(list[dict[str, Any]], result.get("completed", [])):
                receipt = cast(dict[str, Any], entry.get("receipt") or {})
                path = str(receipt.get("path"))
                owner = group_of.get(normalize_path(Path(path)))
                removed_member = member_of.get(normalize_path(Path(path)))
                removed_rank = None if removed_member is None else removed_member.ranked
                completed.append(
                    {
                        "path": path,
                        "group_id": None if owner is None else owner.group_id,
                        "operation_id": entry.get("operation_id"),
                        "destination": receipt.get("destination"),
                        "recovery_path": receipt.get("recovery_path"),
                        "size_bytes": receipt.get("size_bytes"),
                        "successor_path": successor_of.get(normalize_path(Path(path))),
                        # 0.7.89: the retained copy its playlist entries go to.
                        "playlist_target": target_of.get(normalize_path(Path(path))),
                        # 0.7.88 part B: the removed copy's quality and why it lost.
                        "quality_summary": None
                        if removed_rank is None
                        else removed_rank.quality_summary,
                        "quality_reason": None
                        if removed_rank is None
                        else removed_rank.quality_reason,
                        # 0.9.10: the playlists that something else saved in that moment.
                        **playlists_left_in([entry]),
                    }
                )
            for entry in cast(list[dict[str, Any]], result.get("failed", [])):
                path = str(entry.get("path"))
                owner = group_of.get(normalize_path(Path(path)))
                failed.append(
                    {
                        "path": path,
                        "group_id": None if owner is None else owner.group_id,
                        "operation_id": entry.get("operation_id"),
                        "message": entry.get("message"),
                    }
                )
            if isinstance(result.get("playlist_carry"), dict):
                carries.append(cast(dict[str, Any], result["playlist_carry"]))
            if progress is not None:
                progress(min(start + len(chunk), len(pairs)), len(pairs), "Copies removed.")
        return {
            "completed": completed,
            "failed": failed,
            "playlist_carry": carries[0] if len(carries) == 1 else carries or None,
            "not_started": not_started,
        }

    def _carry_user_data(
        self,
        group: PlannedGroup,
        written: Mapping[str, Mapping[str, Any]],
        *,
        run_id: str,
        settings: UserSettings,
        results: list[dict[str, Any]],
        batch_run_id: str | None = None,
    ) -> bool:
        """0.7.98 part A: journal and apply the group's user-data carries; False
        when one failed under ``carry_or_refuse`` (what was applied is undone again).

        0.8.0: each carry's journal entry names the removal run (and the planned
        run) it belongs to (``duplicates_run_id``, ``duplicate_batch_run_id``)."""

        refuse = settings.duplicate_copies_carry_user_data == "carry_or_refuse"
        operations = self._user_data()
        retained = frames_backup_retained(settings)
        frame_failure = False
        for carry in group.user_data:
            if carry.write_plan is not None:
                entry = written.get(normalize_path(Path(carry.target_path)))
                carry.write_operation_id = None if entry is None else str(entry.get("operation_id"))
                carry.write_backup_retained = None if entry is None else retained
                if entry is None:
                    frame_failure = True
            elif carry.merged_with_metadata_carry:
                carry.metadata_carry_operation_id = cast(
                    str | None, group.detail.get("carry_operation_id")
                )
        if frame_failure and refuse:
            for carry in group.user_data:
                if carry.write_operation_id:
                    operations_result = self._undo_carry(carry.write_operation_id)
                    results.append(
                        {
                            "group_id": group.group_id,
                            "target_path": carry.target_path,
                            "state": "NOT_STARTED",
                            "compensation": operations_result,
                        }
                    )
            results.append(
                {
                    "group_id": group.group_id,
                    "state": "NOT_STARTED",
                    "message": "A rating-frame write failed; the group's copies stay.",
                }
            )
            return False
        applied: list[str] = []
        pending = [carry for carry in group.user_data if carry.carries]
        for position, carry in enumerate(pending):
            frames_written = (
                None
                if carry.frame_plan is None
                else True
                if carry.merged_with_metadata_carry
                else carry.write_operation_id is not None
            )
            result = operations.apply(
                carry,
                run_id=run_id,
                origin="removal",
                frames_written=frames_written,
                context={
                    "duplicates_run_id": run_id,
                    **({"duplicate_batch_run_id": batch_run_id} if batch_run_id else {}),
                },
            )
            result["group_id"] = group.group_id
            results.append(result)
            applied.append(cast(str, result["carry_id"]))
            if result["state"] != "CARRIED" and refuse:
                # The group's copies stay: what its carries applied is undone again, and the
                # rating frames written for carries not started yet are restored too.
                compensation = operations.undo_entries(applied)
                for later in pending[position + 1 :]:
                    if later.write_operation_id:
                        compensation.append(self._undo_carry(later.write_operation_id))
                result["compensation"] = compensation
                for other in group.user_data:
                    other.carry_id = None
                return False
        return True

    def _synchronize_plex(
        self,
        kept: list[Path],
        removed: list[Path],
        *,
        new_items_after: str | None = None,
        removal_run: str | None = None,
    ) -> dict[str, Any]:
        """The existing Plex sync of the kept copies; the removed copies' folders are scanned.

        ``new_items_after`` (0.7.71 part D): Plex's highest track key before the removal wrote.
        """

        scan_roots = sorted(
            {path.parent for path in (*kept, *removed)}, key=lambda path: str(path).casefold()
        )
        try:
            preview = self._service.preview_plex_sync(
                kept, scan_roots=scan_roots, scan_required=True, new_items_after=new_items_after
            )
            result = self._service.execute_plex_sync(
                kept,
                _removal_run=removal_run,
                confirmation_id=cast(str, preview["confirmation_id"]),
                scan_roots=scan_roots,
                scan_required=True,
                new_items_after=new_items_after,
            )
        except Exception as exc:  # the removals stay valid; Plex is best effort
            return {
                **failure_document(
                    exc,
                    files=kept,
                    client=None,
                    retry={
                        "operation": "plex.sync.preview",
                        "then": "plex.sync.execute",
                        "arguments": {
                            "paths": [str(path) for path in kept],
                            "scan_roots": [str(path) for path in scan_roots],
                            "scan_required": True,
                        },
                    },
                    note=(
                        "The copies were removed. Preview and confirm a Plex sync for "
                        "exactly these files to sync their retained copies and transfer "
                        "waiting playlist entries when Plex sees them."
                    ),
                ),
                "message": str(exc) or type(exc).__name__,
            }
        return {
            key: result.get(key)
            for key in (
                "operation_id",
                "status",
                "metadata_update_count",
                "targeted_scan_count",
                "library_scan_fallback_count",
                "item_refresh_count",
                "tracks_repaired_count",
                "held_split_albums",
                "playlist_carry",
                "elapsed_seconds",
            )
            if key in result
        }

    def _carry_result(self, outcome: WriteOutcome, settings: UserSettings) -> dict[str, Any]:
        written = outcome.written
        bulk_id = written.get("bulk_operation_id")
        file_ids = list(written["file_operation_ids"])
        undo_id = bulk_id if isinstance(bulk_id, str) and bulk_id else (file_ids or [None])[0]
        return {
            "files": written["files"],
            "file_count": len(written["files"]),
            "file_operation_ids": file_ids,
            "bulk_operation_id": bulk_id,
            "message": None if outcome.stop is None else outcome.stop.get("message"),
            **outcome.failure_details(),
            "backup_retained": settings.backup_strategy == "full_file",
            "undo": {
                "available": bool(written["files"]),
                "operation_id": undo_id,
                "kind": "bulk" if bulk_id else "single" if file_ids else None,
            },
        }

    def _writer(self) -> IsolatedMetadataWriter:
        def record(
            session: Session,
            plan: CarryPlan,
            batch_id: str,
            decision_id: str,
            candidate_id: str,
        ) -> None:
            record_duplicate_carry_decision(
                session,
                path=plan.path,
                values=plan.values,
                batch_id=batch_id,
                decision_id=decision_id,
                candidate_id=candidate_id,
                recording_id=plan.recording_id,
            )

        return IsolatedMetadataWriter(
            self._service,
            candidate_prefix=DUPLICATE_COPIES_CANDIDATE_PREFIX,
            record_decision=record,
            move_scope=no_move_scope,
        )

    # -- 0.7.66: the whole albums past removals broke ---------------------------------------------

    def albums_audit(
        self,
        *,
        run_ids: Sequence[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
    ) -> dict[str, Any]:
        """Read-only: the whole albums past duplicates removals broke, as their folders were."""

        from beatneat.application.duplicate_album_history import audit_broken_albums

        settings = self._settings()
        return audit_broken_albums(
            self._service.session_factory,
            min_tracks=settings.duplicate_copies_whole_album_min_tracks,
            run_ids=run_ids,
            limit=limit,
            offset=offset,
            report_directory=self._service.paths.data_dir / "reports" if report else None,
        )

    # -- restore ---------------------------------------------------------------------------------

    def restore(self, run_id: str, *, undo_metadata_carry: bool = True) -> dict[str, Any]:
        """Restore every managed-recovery removal of one run; undo its metadata carries.

        0.9.10: a song whose recovery copy is gone keeps none of the others back. A playlist
        gets the lines of the songs that came back; one that can't is left as it is and named
        (``playlists_left``). A playlist that can't be opened now holds the whole restore back
        before anything changes. A carry stays while a copy it was made for is still removed.

        0.8.59: for a re-audit run, also move the copies it restored from backup copies (and
        unchanged since) to the recovery folder, after its removals came back, so the Library
        never lacks both copies.

        0.9.10: a removal that a restore already reversed is skipped and listed, not tried again:
        a run whose restore was undone has two removals of one song, and only the later stands."""

        from beatneat.application.backup_copies import backup_restores_of_run

        run = str(run_id).strip()
        if len(run) != 32 or any(character not in "0123456789abcdef" for character in run):
            raise ValueError("Restore names a removal's 32-hex run_id.")
        factory = self._service.session_factory
        store = DuplicateRecoveryEventStore(factory)
        with factory() as session:
            operations = [
                (str(operation_id), str(sequence))
                for operation_id, sequence in session.execute(_run_events_query(run))
            ]
        user_data_ids = self._user_data().run_carry_ids(run)
        backup_restores = backup_restores_of_run(factory, run)
        if not operations and not user_data_ids and not backup_restores:
            raise ValueError("No removal of that run_id is journaled.")
        entries: list[tuple[str, dict[str, Any]]] = []
        for operation_id, _sequence in operations:
            events = store.load_operation(operation_id)
            completed = next((event for event in events if event.event_type == "COMPLETED"), None)
            if completed is not None:
                entries.append(
                    (operation_id, cast(dict[str, Any], completed.payload.get("details") or {}))
                )
        playlist_operations = [
            operation_id for operation_id, details in entries if details.get("playlist_edits")
        ]
        restorable: dict[str, str] = {}
        playlists = RemovalPlaylistUndo(factory)
        if playlist_operations:
            # A second Undo after a partial one brings back only what is still missing.
            restorable = store.restorable_library_removals(
                [operation_id for operation_id, _details in entries], include_duplicates=True
            )
            entries.reverse()
            if waits := playlists.waiting(
                edit
                for operation_id, details in entries
                if operation_id in restorable
                for edit in _playlists_from_document(details.get("playlist_edits", []))
            ):
                raise PlaylistUndoWaits(*waits)
        restored: list[dict[str, Any]] = []
        # 0.9.10: what the songs wait for in Plex belongs to this Undo.
        plex_run = uuid4().hex
        recycle_bin: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        already_restored: list[dict[str, Any]] = []
        came_back = self._service._batched()._restored([operation for operation, _ in entries])
        writes = FileTransactionEventStore(factory)
        carry_ids: list[str] = []
        held_carries: set[object] = set()
        for operation_id, details in entries:
            carry_id = details.get("duplicate_carry_operation_id")
            if (
                isinstance(carry_id, str)
                and carry_id
                and carry_id not in carry_ids
                # The restore that brought the song back can have taken its tags back too.
                and not (operation_id in came_back and _undone(writes, carry_id))
            ):
                carry_ids.append(carry_id)
            user_data_id = details.get("duplicate_user_data_carry_id")
            if isinstance(user_data_id, str) and user_data_id not in user_data_ids:
                # 0.7.98 part A: a planned batch's carries are journaled under
                # the batch's own run.
                user_data_ids.append(user_data_id)
            if (
                details.get("destination") != "managed_recovery"
                and details.get("artifact") != "companion_file"
            ):
                recycle_bin.append(
                    {
                        "path": details.get("path"),
                        "operation_id": operation_id,
                        "message": "Moved to the Windows Recycle Bin; restore it from there.",
                    }
                )
                continue
            if operation_id in came_back:
                already_restored.append(
                    {
                        "path": details.get("path"),
                        "operation_id": operation_id,
                        "message": "It was already restored.",
                    }
                )
                continue
            if playlist_operations and operation_id not in restorable:
                continue
            options: dict[str, Any] = {"_plex_run": plex_run}
            if details.get("playlist_edits"):
                options["playlists"] = playlists
            if undo_metadata_carry and (named := takes_back((user_data_id, carry_id))):
                # 0.9.10: what the run takes back from the kept copy, in case it breaks off.
                options["_context"] = named
            try:
                result = self._service.restore_duplicate(operation_id, **options)
            except Exception as exc:
                # The next song's playlists are planned from what is really there.
                playlists = playlists.replanned()
                held_carries |= {carry_id, user_data_id}
                failed.append(
                    {
                        "path": details.get("path"),
                        "operation_id": operation_id,
                        "message": str(exc) or type(exc).__name__,
                    }
                )
                continue
            restored.append(
                {
                    # 0.9.13: where it is back, also when its music folder moved.
                    "path": result["receipt"]["path"],
                    "operation_id": operation_id,
                    "restore_operation_id": result.get("operation_id"),
                    **restore_notice(result),
                    **(
                        {"artifact": "companion_file"}
                        if details.get("artifact") == "companion_file"
                        else {}
                    ),
                    **(
                        {"playlists_left": result["playlists_left"]}
                        if result.get("playlists_left")
                        else {}
                    ),
                }
            )
        carry_undo: list[dict[str, Any]] = []
        user_data_undo: list[dict[str, Any]] = []
        if undo_metadata_carry:
            # 0.7.98 part A: the user-data carries first (Plex, frames-only writes),
            # then the metadata carries (which hold the merged rating frames).
            user_data_undo = self._user_data().undo_entries(
                [value for value in user_data_ids if value not in held_carries]
            )
            user_data_undo += [
                {
                    "carry_id": value,
                    "result": "kept",
                    "message": "Other copies this carry was made for are still removed.",
                }
                for value in user_data_ids
                if value in held_carries
            ]
            for value in carry_ids:
                carry_undo.append(
                    {
                        "operation_id": value,
                        "status": "kept",
                        "message": "Other copies this carry was written for are still removed.",
                    }
                    if value in held_carries
                    else self._undo_carry(value)
                )
        # 0.8.59: the copies a re-audit restored from backup copies leave the Library again (to
        # the recovery folder), only when every copy the run removed came back.
        backup_undo: dict[str, Any] = {"moved_to_recovery": [], "kept": [], "count": 0}
        if backup_restores and failed:
            backup_undo["kept"] = [
                {
                    **entry.document(),
                    "message": "Kept: a copy this run removed could not be restored, so the "
                    "copy restored from a backup copy stays.",
                }
                for entry in backup_restores
            ]
        elif backup_restores:
            backup_undo = self._service._duplicate_reaudit().undo_backup_restores(run)
        in_plex = self._service._restored_songs().finish(
            plex_run,
            [str(item["path"]) for item in restored if not item.get("artifact")],
            origin="library.duplicates.restore",
        )
        return {
            "run_id": run,
            "restored": restored,
            "restored_count": len(restored),
            "recycle_bin": recycle_bin,
            "already_restored": said_unfinished(factory, already_restored),
            "failed": failed,
            "metadata_carry_undo": carry_undo,
            "user_data_carry_undo": user_data_undo,
            "backup_restores_undone": backup_undo,
            **in_plex,
            "note": UNDO_NOTE,
        }

    def _undo_carry(
        self, operation_id: str, *, undo_operation_id: str | None = None
    ) -> dict[str, Any]:
        """0.9.10: ``undo_operation_id``: the id of this Undo in the journal. A restore run chooses
        it, so its own Undo can prove which run took the tags back."""

        factory = self._service.session_factory
        try:
            file_events = FileTransactionEventStore(factory).load_transaction(operation_id)
        except ValueError as exc:
            return {"operation_id": operation_id, "status": "failed", "message": str(exc)}
        try:
            if file_events:
                result = self._service.undo_review_apply(
                    operation_id, _undo_operation_id=undo_operation_id
                )
            else:
                result = self._service.undo_bulk_review_apply(operation_id)
        except Exception as exc:
            return {
                "operation_id": operation_id,
                "status": "not_undone",
                "message": str(exc) or type(exc).__name__,
            }
        return {"operation_id": operation_id, "status": "undone", "result": result}


def warm_plan_reads(session_factory: Any) -> None:
    """0.8.10: read the write journal's index (``credits_audit.journal_index``) ahead of
    the first removal plan; Duplicates calls it while it compares the copies (the first
    comparison can take minutes on a large library), so the first group's plan finds it read (13 s
    from a cold cache on production)."""

    from beatneat.application.credits_audit import journal_index

    journal_index(session_factory)


def _offset_progress(
    progress: Callable[[int, int | None, str], None],
    before: int,
    count: int,
    *,
    total: int | None = None,
    message: str = "Whole albums' other groups compared.",
) -> Callable[[int, int | None, str], None]:
    """A later stage's progress counted on from an earlier one's ``before`` items (of
    ``total``, by default ``before + count``)."""

    def report(done: int, _total: int | None, _message: str) -> None:
        progress(before + done, before + count if total is None else total, message)

    return report


def clusters_digest(clusters: Sequence[Sequence[CopyRow]]) -> str:
    """0.8.61: the look-alike groups a comparison compares, in order (each file's record and
    its size and modification time), so Continue goes on only with the same groups."""

    digest = hashlib.sha256()
    for cluster in clusters:
        digest.update(b"[")
        for row in cluster:
            digest.update(f"{row.record_id}:{row.size_bytes}:{row.modified_time_ns},".encode())
    return digest.hexdigest()


def _prefetch_history(
    auditor: DuplicateCopiesAuditor, clusters: Sequence[Sequence[CopyRow]]
) -> None:
    """0.8.12: the narrowed write journal of the clusters about to be compared, read in a few
    queries instead of a few per cluster (the statuses are the same)."""

    auditor.history.prefetch(
        row for cluster in clusters if len(cluster) <= MAX_CLUSTER_MEMBERS for row in cluster
    )


def _compare_context(
    auditor: DuplicateCopiesAuditor,
    page_items: Sequence[GroupItem],
    context: AlbumContext,
    index: AlbumIndex,
    *,
    before: int,
    progress: Callable[[int, int | None, str], None] | None,
    whole: bool = False,
) -> tuple[list[GroupItem], int]:
    """The compared context clusters' items and how many were compared.

    0.8.12: only the clusters the page's album clusters are decided with (``needed_context``);
    ``whole`` compares every context cluster as 0.8.10 did (the same page decisions; tests
    compare the two). The progress counts on from the page through the whole context (of
    ``before`` + every context cluster), each round's clusters as they are compared, and ends
    at the whole when the last round is done; a cancel in a report stops it."""

    total = before + len(context.clusters)
    if whole or not context.clusters:
        extra = (
            run_audit(
                auditor,
                context.clusters,
                progress=None
                if progress is None
                else _offset_progress(progress, before, len(context.clusters)),
            ).items
            if context.clusters
            else []
        )
        return extra, len(context.clusters)
    done = before

    def compare(clusters: list[list[CopyRow]]) -> list[list[GroupItem]]:
        nonlocal done
        per_cluster: list[list[GroupItem]] = []
        _prefetch_history(auditor, clusters)
        run_audit(
            auditor,
            clusters,
            progress=None
            if progress is None
            else _offset_progress(progress, done, len(clusters), total=total),
            on_items=per_cluster.append,
        )
        done += len(clusters)
        return per_cluster

    extra, compared = needed_context(page_items, context, index, compare)
    if progress is not None:
        progress(total, total, "Whole albums' other groups compared.")
    return extra, compared


@dataclass(slots=True)
class _Moved:
    """What :meth:`DuplicateCopyOperations._carry_and_remove` did."""

    carry_result: dict[str, Any] | None
    outcomes: list[dict[str, Any]]
    user_data: list[dict[str, Any]]
    removal: dict[str, Any]


class _StayingCopies:
    """0.9.10: the copies that stay, as the plan saw them, or as this run's own write left them."""

    def __init__(self, groups: Sequence[PlannedGroup], written: Collection[str]) -> None:
        self._of: dict[str, tuple[tuple[Path, tuple[int, int] | None], ...]] = {}
        for group in {id(group): group for group in groups}.values():
            stays = tuple(
                (path, _identity(path))
                if normalize_path(path := Path(member.row.path)) in written
                else (path, (member.row.size_bytes, member.row.modified_time_ns))
                for member in group.item.kept_members
            )
            for member in group.item.removed:
                self._of[normalize_path(Path(member.row.path))] = stays

    def refusal(self, path: Path) -> str | None:
        """Why ``path`` must not move now, or None."""

        stays = self._of.get(normalize_path(path), ())
        if any(known is not None and _identity(kept) == known for kept, known in stays):
            return None
        return REFUSAL_MESSAGES["kept_copy_gone"]


def _identity(path: Path) -> tuple[int, int] | None:
    """The size and time of a regular file, or None."""

    try:
        found = path.stat()
    except OSError:
        return None
    return (found.st_size, found.st_mtime_ns) if stat.S_ISREG(found.st_mode) else None


def _same_file_removals(group: PlannedGroup) -> list[str]:
    """0.8.33: the group's removed copies that are another name of a kept copy's file."""

    kept = [member.row.path for member in group.item.kept_members]
    return [
        member.row.path
        for member in group.item.removed
        if any(same_physical_file(member.row.path, path) for path in kept)
    ]


def _keep_choices(
    keep: Mapping[str, Path] | None, *, requested: set[str], held: set[str]
) -> dict[str, str]:
    """0.8.10: ``keep`` as group id -> the chosen copy's normalized path.

    Each chosen copy must be one of the named files and not a held one (held files are never
    kept or removed); one copy is chosen per group.
    """

    if not keep:
        return {}
    if not isinstance(keep, Mapping) or len(keep) > MAX_REMOVE_GROUPS:
        raise ValueError(f"keep maps 1-{MAX_REMOVE_GROUPS} group ids to the copy kept.")
    choices: dict[str, str] = {}
    for group_id, path in keep.items():
        if not isinstance(group_id, str) or not group_id.startswith("dup-"):
            raise ValueError("keep maps the group ids a preview lists (dup-...) to a file.")
        key = normalize_path(_absolute(Path(path)))
        if key not in requested:
            raise ValueError("keep names a file that is not one of the named paths.")
        if key in held:
            raise ValueError("keep names a held file; held files are never kept or removed.")
        choices[group_id] = key
    return choices


def _folders_scanned_by(plex_sync: Mapping[str, Any] | None, kept: Sequence[Path]) -> list[Path]:
    """The folders the kept copies' sync scanned after the removal (0.7.86).

    The sync scans the folders holding a kept copy (a scan root without one is dropped), so a
    removed copy beside its kept copy needs no second scan; a full-library fallback scan
    covers every folder. None when the sync did not complete a scan.
    """

    if not plex_sync or plex_sync.get("status") != "completed":
        return []
    if int(plex_sync.get("library_scan_fallback_count") or 0) > 0:
        return sorted({Path(path.anchor) for path in kept if path.anchor}, key=str)
    if int(plex_sync.get("targeted_scan_count") or 0) <= 0:
        return []
    return sorted({path.parent for path in kept}, key=lambda path: str(path).casefold())


def _undone(writes: FileTransactionEventStore, operation_id: str) -> bool:
    """Whether an Undo of this file write is complete."""

    return any(
        event.event_type in {"COMMITTED", "RECOVERED_COMMITTED"}
        for event in writes.undo_heads(operation_id)
    )


def _run_events_query(run_id: str) -> Any:
    # 0.7.82 part B: a planned run's batch_run_id restores every batch of it.
    return (
        select(DuplicateRecoveryEventModel.operation_id, DuplicateRecoveryEventModel.sequence)
        .where(
            DuplicateRecoveryEventModel.transaction_kind == "library_delete",
            DuplicateRecoveryEventModel.event_type == "COMPLETED",
            or_(
                payload_path("$.details.duplicate_run_id") == run_id,
                payload_path("$.details.duplicate_batch_run_id") == run_id,
            ),
        )
        .order_by(DuplicateRecoveryEventModel.sequence)
    )


def _left_out(
    groups: Sequence[PlannedGroup],
    removable: Sequence[PlannedGroup],
    outcomes: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """0.8.x (unreleased): the copies a removal run left in place, each with its reason, for
    Activity's ``tool_run`` row: a refused group's copies (its first refusal), a group whose
    carry failed, and each copy whose removal failed. A Stop leaves nothing out."""

    items: list[dict[str, str]] = []
    for group in groups:
        if group.refused:
            reason = REFUSAL_MESSAGES.get(group.refused[0], group.refused[0])
            items.extend(
                {"path": member.row.path, "message": reason} for member in group.item.removed
            )
    by_id = {group.group_id: group for group in removable}
    for outcome in outcomes:
        failed_group = by_id.get(str(outcome.get("group_id")))
        if failed_group is not None and outcome.get("status") in {
            "carry_failed",
            "user_data_carry_failed",
        }:
            items.extend(
                {"path": member.row.path, "message": str(outcome.get("message") or "")}
                for member in failed_group.item.removed
            )
        for entry in outcome.get("failed") or ():
            items.append(
                {
                    "path": str(entry.get("path") or ""),
                    "message": str(entry.get("message") or "The removal failed."),
                }
            )
    return items


def _user_data_details(groups: Sequence[PlannedGroup]) -> dict[str, dict[str, object]]:
    """0.7.98 part A: per removed copy (normalized path), what it held and the
    carry that gave it to a retained copy (its removal journal keeps both)."""

    details: dict[str, dict[str, object]] = {}
    for group in groups:
        for carry in group.user_data:
            for path in carry.removed:
                captured = carry.captured(path)
                if captured["plex"] is None and captured["file_frames"] is None:
                    continue
                entry: dict[str, object] = {"duplicate_user_data": captured}
                if carry.carry_id:
                    entry["duplicate_user_data_carry_id"] = carry.carry_id
                details[normalize_path(Path(path))] = entry
    return details


def _refuse_partial_albums(groups: Sequence[PlannedGroup], outcome: AlbumOutcome) -> None:
    """A losing whole album is removed whole or not at all (0.7.66): when one of its groups is
    refused, or not planned, every other group of it is refused too."""

    planned = {group.group_id: group for group in groups}
    changed = True
    while changed:
        changed = False
        for unit in outcome.removed_units():
            unit_groups = outcome.decisions.unit_groups(unit)
            mine = [planned[group_id] for group_id in unit_groups if group_id in planned]
            if not mine:
                continue
            missing = sorted(group_id for group_id in unit_groups if group_id not in planned)
            blocking = sorted(group.group_id for group in mine if not group.removable)
            if not missing and not blocking:
                continue
            code = "album_split_selection" if missing else "album_removal_blocked"
            for group in mine:
                if group.removable:
                    group.refused.append(code)
                    group.detail.setdefault(
                        "album",
                        {
                            "unit_id": unit,
                            "folder": outcome.units[unit].folder,
                            "refused_groups": blocking,
                            "groups_not_planned": missing,
                        },
                    )
                    changed = True


def _refusal_counts(groups: Sequence[PlannedGroup]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for group in groups:
        for code in group.refused or group.item.not_removable:
            counts[code] = counts.get(code, 0) + 1
    return dict(sorted(counts.items()))


def write_report(
    auditor: DuplicateCopiesAuditor,
    clusters: Sequence[Any],
    wanted: Sequence[str],
    summary: Summary,
    *,
    directory: Path,
    progress: Callable[[int, int | None, str], None] | None = None,
    name_prefix: str = "duplicates",
    workers: int = 4,
    albums_index: AlbumIndex | None = None,
    complete: Callable[[str], bool] | None = None,
    album_scope_status: bool = False,
    snapshot: PatternReport | None = None,
    inventory_files: int = 0,
) -> dict[str, Any]:
    """Audit every cluster and stream the wanted groups to a JSON Lines report.

    0.7.66: groups with a copy in a whole album are held until every cluster is compared, then
    decided together by the album rules and written after the others.

    0.8.0: ``album_scope_status`` reports the copies groups the album scope keeps
    as ``kept_by_album_scope``; the header names when the report was made (``generated_at``) and
    the summary line says how many groups a pass can remove.
    """

    generated = datetime.now(UTC)
    stamp = generated.strftime("%Y%m%dT%H%M%SZ")
    path = (
        directory / f"{name_prefix}-{stamp}-{uuid4().hex[:8]}.jsonl"
        if snapshot is None
        else snapshot.path
    )
    written = 0
    priority = auditor.settings.location_priority
    # 0.8.61: a saved comparison keeps a checkpoint; a paused one goes on from its next group.
    checkpoint = None if snapshot is None else snapshot.checkpoint
    start = 0 if checkpoint is None else checkpoint.start
    compared_at = generated.isoformat(timespec="seconds")
    if checkpoint is not None:
        compared_at = checkpoint.started(
            clusters_total=len(clusters), digest=clusters_digest(clusters), compared_at=compared_at
        )
    with comparison_stream(path, snapshot=snapshot) as stream:
        index = (
            None
            if snapshot is None
            else ComparisonIndex(stream, snapshot.generation)
            if checkpoint is None
            else checkpoint.index(snapshot.generation)
        )
        if index is None:
            write_line(
                stream,
                {
                    "kind": "header",
                    "statuses": list(wanted),
                    "settings": auditor.settings.document(),
                    "clusters": len(clusters),
                    "generated_at": compared_at,
                    "album_scope_status": album_scope_status,
                },
            )

        held: list[GroupItem] = []

        def write(items: Sequence[GroupItem]) -> None:
            nonlocal written
            for item in items:
                apply_album_scope(item, enabled=album_scope_status)
                summary.add(item)
                if item.status not in wanted:
                    continue
                document = item.document(priority)
                if index is not None:
                    index.add(cast(str, document["pattern"]), document)
                    document["ranking"] = item.ranking_document(auditor.settings)
                write_line(stream, {"kind": "group", **document})
                written += 1
            if index is None:
                stream.flush()

        def holds(item: GroupItem) -> bool:
            return (
                albums_index is not None
                and item.status == "copies"
                and touches_album(item, albums_index)
            )

        def emit(items: list[GroupItem]) -> list[GroupItem]:
            if albums_index is None:
                write(items)
                return []
            ready: list[GroupItem] = []
            kept: list[GroupItem] = []
            for item in items:
                if holds(item):
                    kept.append(item)
                    continue
                if item.status == "copies":
                    item.album_rule = "per_track"
                    for member in item.members:
                        member.album_judged = True
                ready.append(item)
            held.extend(kept)
            write(ready)
            return kept

        compared = 0

        def consume(items: list[GroupItem]) -> None:
            nonlocal compared
            kept = emit(items)
            if checkpoint is not None:
                checkpoint.consumed(start + compared, kept)
            compared += 1

        reported = progress
        if checkpoint is not None:
            checkpoint.attach(auditor, summary)
            if progress is not None:
                progress(start, len(clusters), "Look-alike groups compared.")
                if start:
                    reported = _offset_progress(
                        progress,
                        start,
                        len(clusters) - start,
                        message="Look-alike groups compared.",
                    )
            # The album groups the paused comparison held, decided again from what it measured.
            held.extend(checkpoint.replay_held(auditor, clusters, holds, workers=workers))
        run = run_audit(
            auditor,
            clusters[start : None if checkpoint is None else checkpoint.end(len(clusters))],
            workers=workers,
            progress=reported,
            on_items=consume,
            stop=None if checkpoint is None else checkpoint.should_stop,
        )
        run.clusters += start
        if checkpoint is not None:
            # A Pause holds after the groups in progress; once every look-alike group is
            # compared, a checkpoint before the whole-album rules (they hold no boundary).
            checkpoint.consumed_all(len(clusters))
        if albums_index is not None and held:
            apply_album_rules(auditor, held, albums_index, complete=complete)
            write(held)
        if index is None:
            write_line(
                stream,
                {
                    "kind": "summary",
                    "summary": summary.document(),
                    "hashing": auditor.budget.document(),
                    "acoustic": auditor.acoustic_document(),
                    "integrity_checks_in_memory": auditor.integrity_checks,
                    "integrity_checks_reused": auditor.integrity_reused,
                    "clusters": run.clusters,
                    "files": run.files,
                    "seconds": run.seconds,
                },
            )
        else:
            if progress is not None:
                progress(run.clusters, run.clusters, "Saving the duplicate patterns.")
            index.finish(
                summary=summary.document(),
                clusters=run.clusters,
                inventory=inventory_files,
                compared_at=compared_at,
            )
    return {"path": str(path), "format": "jsonl", "groups_written": written}


__all__ = [
    "MAX_REMOVE_FILES",
    "MAX_REMOVE_GROUPS",
    "REFUSAL_MESSAGES",
    "UNDO_NOTE",
    "CarryPlan",
    "DuplicateCopyOperations",
    "DuplicateGroupLimitExceeded",
    "PlannedGroup",
    "write_report",
]
