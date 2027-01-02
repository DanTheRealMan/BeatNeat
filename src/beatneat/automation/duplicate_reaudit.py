"""Re-audit past duplicate removals with the detailed quality model (0.7.88 part B).

About 2,600 duplicate copies were removed before 0.7.88 with the coarse ranking (lossless, then
the bit rate, then the integrity verdict). ``library.duplicates.reaudit.preview`` ranks each past
removal group again with today's settings (by default the detailed model): the copy kept then
(``duplicate_kept_path``, a current Library file) against the copies removed for it, which wait in
managed recovery and are compared by the facts their inventory record kept and by their
audio-quality profile, measured read-only where they sit (``library.audio_quality.missing`` with
``scope`` ``past_removals``). It lists the groups where a removed copy would now be kept:

* ``swap``: the removed copy now wins its format class; it is restored and the copy kept then
  goes to managed recovery in its favour (its Plex playlist entries follow it);
* ``restore_keep_both``: the removed copy now wins, but the copy kept then must stay: it is part
  of a whole album and the removed copy was loose (Retain full albums,
  ``duplicate_copies_keep_whole_albums``: a better loose copy is kept beside the album's), or it is
  the best copy of the other format class (``duplicate_copies_keep_per_format_class``); the
  removed copy is restored and both stay;
* ``album_swap``: a whole album removed whole for another whole album now ranks first (its tracks'
  profiles aggregated as the album ranking does): every track of it is restored and the album
  kept then is removed whole when every one of its tracks has a proven copy in the restored
  album, else both albums stay whole.

The other groups are counted: ``kept`` (the decision stands), ``needs_analysis`` (a copy has no
decoded profile and ``require_analysis`` is on, the default), and those that cannot be re-audited
(a Recycle Bin removal, a missing or changed recovery copy, an occupied original path, a kept copy
that is gone or changed, a removal restored already).

0.7.90 (part A; many swaps a preview proposes are decided by the tie-breaks alone or only by a
truncated final frame, which the tool repairs on its next write of the file): ``tie_break_only``
(every quality factor tied; the location, folder fit, tags, standard name or path decided,
``duplicate_reaudit_skip_tie_break_swaps``) and ``truncated_frame_only`` (with every truncated final
frame counted as repaired the copy kept then still ranks first,
``duplicate_reaudit_skip_truncated_frame_only``) are counted (``skipped``, ``not_listed``), never
restored; both settings are on by default and bound into the confirmation when changed. A restored
copy comes back with the raw tags it had when it was removed: the execute lists every restored copy
whose reviewed metadata the duplicates removal did not carry onto it under ``needs_research`` (paths
and the next step) and flags it in its item.

``library.duplicates.reaudit.execute`` plans again with the same arguments, refuses when the
confirmation no longer matches, restores the removed copies (``duplicates.restore``: verified
against their receipt, never overwriting a file), fingerprints them again when fpcalc is there (a
removal cleared the record's fingerprint, the proof the removal needs), then hands the restored
and the kept copies of every item to the duplicates removal itself
(``library.duplicates.remove.preview`` and ``.execute``: proofs, album rules, metadata carry, the
playlist carry, managed recovery, the Plex sync), under one ``batch_run_id``. Whatever that
removal refuses stays: the restored copy and the kept copy are then both in the Library, never
neither. ``library.duplicates.restore`` with the re-audit's ``run_id`` brings back the copies it
removed.

0.8.36 part DQ (the music-loss audit of 2026-11-21: 1,764 removals kept a clearly lower-quality
copy, 17 removed a different recording proven only as "same recording"):

* **The corrected ranking**: a repairable finding (a truncated final frame, a wrong duration
  header) never keeps a clearly worse copy (``domain/audio_quality.repair_reasons``). A removed
  copy's inventory record forgets its integrity verdict and fingerprint when it is removed; the
  verdict is read back from the removal's own record (``duplicate_removed_integrity``, or for
  older removals the quality reason it recorded: "this copy: a truncated final frame").
* **One item per kept copy**: the past removals made in favour of one kept copy (often in
  several runs) are judged together, so only the best removed copy is restored.
* **The corrected proof**: each removal's fingerprints are compared again (the removed copy's
  from its last identification run, the kept copy's stored one, or either measured read-only
  where it sits, bounded): a removed copy whose fingerprints show another recording (or the same
  take in another mix, ``duplicate_copies_other_mix``) is ``different_recording``: restored, and
  both copies stay.
* **The repair**: a restored copy with a repairable finding is repaired with the swap
  (``duplicate_copies_repair_kept_copies``; the existing repairs, journaled).
* **A reviewed list**: ``library.duplicates.reaudit.propose`` records every actionable item as a
  swap proposal (``duplicate_swap_proposals``, database only); ``.proposals`` lists them with the
  kept and recycled copies and their quality; ``.decide`` approves or rejects them; ``.execute``
  carries out only approved proposals whose plan is unchanged (``duplicate_reaudit_execute`` =
  ``approved_proposals``; ``confirmed_page`` is the 0.8.35 behaviour). Nothing is written without
  an approval.

0.8.59. Look in backup folders for files absent from recovery.

* **Backup copies**: a removal whose copy is no longer in managed recovery (missing, changed, or
  sent to the Windows Recycle Bin) is looked up at the same relative path in the mirror folders
  (``application/backup_copies``; ``backup_compare_mirror_roots``, else
  ``genre_restore_mirror_roots``), with ``duplicate_reaudit_use_backup_copies`` on. A copy is used
  only when it is provably the removed file (the recorded size and SHA-256, or the size and the
  fingerprint); it is then measured read-only and judged exactly as a recovery copy, and its swap
  says "Restores from the backup copy in <mirror folder>". A copy that is there but not proven is
  ``backup_copy_unproven``, never used. The execute copies a backup copy into the Library
  (verified by SHA-256 after copying, never moving or changing the backup copy); the Undo
  (``library.duplicates.restore`` with the run id) moves those restored copies to the recovery
  folder.
* **Remembered fingerprints**: the prints a preview or propose measures with fpcalc (at most
  :data:`MAX_MEASURED_PRINTS` per page) and the files fpcalc could not read are stored by file
  identity (``file_check_memory``), so the next pass measures the next files instead of the same
  ones again.
* **Backup originals** (compare with originals and restore only approved copies,
  ``duplicate_reaudit_use_backup_copies`` = ``exact_and_originals``, the
  default): a backup copy that is there but not proven identical (the file before BeatNeat
  retagged it) stands in for the removed file's audio. It is read like a recovery copy
  (``application/backup_copies.measure_original``: the scan's facts and the structural audit;
  its decoded profile from the past removals analysis; its fingerprint), read-only and
  remembered by file identity. It is judged only when it plausibly is the removed file: the same
  relative path, its length within ``duplicate_copies_duration_tolerance_seconds`` of the
  removed copy's, and, where the removed copy's identification stored a fingerprint, a print of
  the same recording (else ``backup_original_mismatch``, "the backup copy doesn't look like the
  removed file"; ``backup_original_unchecked`` while its print is not measured yet). Then
  another recording is ``different_recording`` (restored from the backup, both kept), a quality
  win a swap (or ``restore_keep_both`` under the album and format-class rules), and equal or
  worse audio no proposal: a win by a tie-break alone is always ``tie_break_only`` here,
  whatever the skip setting says. Its proposal says "From your backup in <mirror folder>, with
  its older tags; tags researched after restore", binds the backup file's size, modification
  time and SHA-256, and its execute copies the original in, carries no reviewed tags onto it and
  resets its identification, so it is researched like any changed file.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from bisect import bisect_left, bisect_right
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4
from weakref import WeakKeyDictionary

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from beatneat.application.backup_copies import (
    BACKUP_SOURCE,
    ORIGINAL_PROOF,
    UNPROVEN_MESSAGE,
    BackupCopy,
    BackupCopyFinder,
    BackupLookup,
    OriginalFacts,
    backup_mirror_roots,
    backup_mode,
    backup_restores_of_run,
    measure_original,
    unchanged_since_restore,
    undo_context,
)
from beatneat.application.batch_planning import plan_digest
from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_albums import AlbumIndex, album_track
from beatneat.application.duplicate_copies import (
    AuditSettings,
    CopyRow,
    DuplicateCopiesAuditor,
    FileReader,
    Member,
    TagHistory,
    TagInfo,
    load_rows,
    print_agreement,
    unproven_replacement,
)
from beatneat.application.duplicate_patterns import PAST_PATTERNS, pattern_from_stage
from beatneat.application.duplicate_recycle import removal_destination
from beatneat.application.file_checks import FileCheckMemory, identity_of
from beatneat.application.fingerprint_service import configure_decode_fallback
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_source_identity,
    checked_source_status,
)
from beatneat.application.moved_restores import removal_as_moved
from beatneat.application.removal_playlists import (
    PlaylistRemovalChoice,
    PlaylistRemovalPlan,
    preview_playlist_removal,
)
from beatneat.application.restored_file import restore_notice
from beatneat.application.video_tracks import VideoTrackIndex
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.playback import PlaybackError, PlaybackRequest, audio_file_problem
from beatneat.automation.batched_operations import _payload_details
from beatneat.automation.duplicate_repairs import repair_kept_copies
from beatneat.db.audio_quality_repository import AudioQualityStore, profile_key
from beatneat.db.compressed_text import sql_text
from beatneat.db.data_generations import Generations, read_generations
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.duplicate_swap_repository import STATES as PROPOSAL_STATES
from beatneat.db.duplicate_swap_repository import (
    ProposedItem,
    SwapProposal,
    SwapProposalStore,
)
from beatneat.db.filename_evidence import unpacked_plan
from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    DuplicateRecoveryEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
)
from beatneat.db.moved_places import MovedPlaces
from beatneat.db.repositories import normalize_path
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.chromaprint import decompress_fingerprint
from beatneat.domain.duplicate_playlist_target import RetainedCopy, choose_playlist_target

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_LOGGER = logging.getLogger(__name__)

PREVIEW: Final = "library.duplicates.reaudit.preview"
EXECUTE: Final = "library.duplicates.reaudit.execute"
# 0.8.36 part DQ: the reviewed list of swap proposals.
PROPOSE: Final = "library.duplicates.reaudit.propose"
PROPOSALS: Final = "library.duplicates.reaudit.proposals"
DECIDE: Final = "library.duplicates.reaudit.decide"
DEFAULT_LIMIT: Final = 200
MAX_LIMIT: Final = 2_000
MAX_EXECUTE_ITEMS: Final = 256
MAX_EXECUTE_FILES: Final = 1_024
SWAP_SAMPLE_SECONDS: Final = 30.0
SAMPLE_VERDICTS: Final = frozenset({"swap", "album_swap"})
SAMPLE_STATES: Final = frozenset({"proposed", "approved", "failed"})
# 0.8.36 part DQ: the most fingerprints one preview measures read-only (fpcalc) for removals
# whose prints the database no longer holds.
MAX_MEASURED_PRINTS: Final = 256
ACTIONABLE: Final = frozenset({"swap", "restore_keep_both", "album_swap", "different_recording"})
# 0.8.61: a past removal with a copy holding a video track, left out (never actionable).
VIDEO_TRACK_VERDICT: Final = "video_track"
# 0.8.36 part DQ: the proof kinds whose audio is identical (nothing to compare again).
IDENTICAL_PROOFS: Final = frozenset({"identical_file", "identical_audio"})
# The integrity verdicts a removal may record (domain/source_damage classes).
RECORDED_INTEGRITY: Final = frozenset(
    {"pass", "attention", "repairable", "fail", "damaged", "not_checked", "outdated"}
)
# How older removals worded the removed copy's integrity in their quality reason.
_REASON_INTEGRITY: Final[tuple[tuple[str, str], ...]] = (
    ("this copy: a truncated final frame", "repairable"),
    ("this copy: a repairable finding", "repairable"),
    ("this copy: an integrity failure", "fail"),
    ("this copy: a damaged source", "damaged"),
)
# 0.7.90 (part A): past removals whose swap would be churn, left as they are.
SKIPPED: Final = frozenset({"tie_break_only", "truncated_frame_only"})
NEEDS_RESEARCH_NOTE: Final = (
    "A restored copy comes back with the tags it had when it was removed. Run Deep Research "
    "for the restored copies, or process them in the Library, before Review or Full Auto writes "
    "them."
)
VERDICT_MESSAGES: Final[Mapping[str, str]] = {
    "swap": (
        "A removed copy now wins its format class: it is restored and the copy kept then is "
        "removed in its favour (its playlist entries follow)."
    ),
    "restore_keep_both": (
        "A removed copy now wins, but the copy kept then stays (a whole album's copy beside a "
        "better loose copy, or the best copy of the other format class): the removed copy is "
        "restored and both stay."
    ),
    "album_swap": (
        "A whole album removed whole now ranks first: it is restored, and the album kept then is "
        "removed whole when every track of it has a proven copy in the restored album."
    ),
    # 0.8.36 part DQ: the removal's proof does not hold.
    "different_recording": (
        "The removed copy's fingerprints show another recording (or the same take in another "
        "mix) than the copy kept for it: it was never a duplicate. It is restored and both copies "
        "stay."
    ),
    "kept": "The copy kept then still ranks first; nothing changes.",
    "tie_break_only": (
        "A removed copy now ranks first only by a tie-break (location, folder fit, tags, standard "
        "name or path). Every quality factor ties. Your Duplicate re-audit: tie-break swaps "
        "setting leaves the removal as it is."
    ),
    "truncated_frame_only": (
        "A removed copy now ranks first only because the copy kept then has a truncated final "
        "frame that the tool repairs on its next write of the file. Your Duplicate re-audit: "
        "truncated final frames setting leaves the removal as it is."
    ),
    "needs_analysis": (
        "A copy has no decoded audio-quality profile. Run the audio analysis for past removals "
        "before comparing these copies again."
    ),
    "already_restored": "A removed copy of the group was restored already.",
    "recycle_bin": (
        "The copy went to the Windows Recycle Bin, and no backup copy in the mirror folders was "
        "used; only managed recovery and proven backup copies are re-audited."
    ),
    "recovery_missing": (
        "The managed-recovery copy is missing, and no backup copy in the mirror folders was used."
    ),
    "recovery_changed": "The managed-recovery copy no longer matches its receipt.",
    # 0.8.59: a file at the same place in a mirror folder whose size, SHA-256 or fingerprint do
    # not prove it the removed file.
    "backup_copy_unproven": (
        f"{UNPROVEN_MESSAGE}: the file at the same place in a mirror folder has another size, "
        "SHA-256 or fingerprint than the removal recorded, so it is not used."
    ),
    # 0.8.59: a backup original that fails the checks that it is the removed file.
    "backup_original_mismatch": (
        "The backup copy doesn't look like the removed file: its length is outside the "
        "duplicate length tolerance, or its fingerprint isn't the removed copy's recording. No "
        "proposal; the removal stands."
    ),
    "backup_original_unchecked": (
        "The backup copy can't be judged yet: its fingerprint must match the removed copy's "
        "stored one, and it isn't measured. A later pass measures it when fpcalc is installed; "
        "a file fpcalc can't read waits until it changes. No proposal meanwhile."
    ),
    "target_occupied": "A file is at the removed copy's original path now.",
    "no_inventory_record": "The removed copy has no inventory record left to compare.",
    "kept_copy_missing": "The copy kept then is no longer a current Library file.",
    "kept_copy_changed": "The copy kept then changed since the Library scan; rescan its folder.",
    # 0.8.61: Files with a video track in Duplicates = Leave out.
    VIDEO_TRACK_VERDICT: (
        "A copy has a video track. Files with a video track are left out of Duplicates (Files "
        "with a video track in Duplicates), so this past removal is not compared again: nothing "
        "is restored or removed for it, and it stays as it is."
    ),
}
# 0.8.61: how a preview of every approved swap names one it leaves out.
APPROVAL_CHANGED_NOTE: Final = "Changed since you approved; not included."
UNDO_NOTE: Final = (
    "Undo this re-audit to bring back the copies it removed to the recovery folder and move "
    "copies it restored from backups back to recovery. Copies it restored from the recovery "
    "folder stay in the Library and can be removed again through Duplicates."
)
# 0.8.59: what an execute says of a restored backup original.
ORIGINAL_RESEARCH_NOTE: Final = (
    "Restored from your backup with its older tags; it is not byte-identical to the removed "
    "copy. Its identification was reset, so Library processing identifies and researches it like "
    "any changed file and its tag proposals arrive in Review. No tag was written."
)
# 0.8.59: the removal states a proven backup copy can stand in for (the removed file is not in
# managed recovery as recorded).
BACKUP_STATES: Final = frozenset({"recovery_missing", "recovery_changed", "recycle_bin"})
_BACKUP_KEYS: Final = frozenset({"used", "reason", "mirror_roots", "mode"})


@dataclass(slots=True)
class Removal:
    """One past removal of a duplicate group (a completed library_delete journal event)."""

    operation_id: str
    run_id: str
    batch_run_id: str | None
    group_id: str
    path: str
    recovery_path: str | None
    size_bytes: int | None
    destination: str | None
    kept_path: str | None
    album_rule: str | None
    album_decision: str | None
    album_unit_id: str | None
    proof_kind: str | None
    sequence: int
    occurred_at: datetime
    # 0.8.36 part DQ: the quality reason and (from 0.8.36) the integrity verdict the removal
    # recorded for the removed copy, whose own record forgets its verdict when it is removed.
    quality_reason: str | None = None
    removed_integrity: str | None = None
    # 0.8.59: the SHA-256 the removal recorded for the removed file (its recovery copy's), and
    # the proven backup copy that stands in for a recovery copy no longer there (set by the
    # judgement of this plan).
    recovery_sha256: str | None = None
    backup: BackupCopy | None = None
    # 0.8.60: the removal changed local playlists (their Undo restores them).
    restores_playlists: bool = False
    recorded_path: str | None = None

    @property
    def recovery_location(self) -> str | None:
        """Where to read the copy. Restore documents retain its exact recorded name."""

        from beatneat.platform_paths import managed_path

        return str(managed_path(Path(self.recovery_path))) if self.recovery_path else None

    @property
    def source_path(self) -> str | None:
        """Where the removed file is read: its proven backup copy, else its recovery copy."""

        return self.backup.path if self.backup is not None else self.recovery_location

    def restore_document(self) -> dict[str, Any]:
        """0.8.59: one restored copy and where it comes from."""

        found: dict[str, Any] = {
            "operation_id": self.operation_id,
            "path": self.path,
            "recovery_path": self.recovery_path,
            "size_bytes": self.size_bytes,
        }
        if self.backup is not None:
            found.update(source=BACKUP_SOURCE, backup_copy=self.backup.document())
        return found

    @property
    def recorded_integrity(self) -> str | None:
        """The removed copy's integrity verdict at its removal (None: not recorded)."""

        if self.removed_integrity in RECORDED_INTEGRITY:
            return self.removed_integrity
        text = (self.quality_reason or "").casefold()
        return next((verdict for phrase, verdict in _REASON_INTEGRITY if phrase in text), None)


_SECOND_NS: Final = 1_000_000_000

# 0.8.61: the kept-copy chain reads the rename, Apply and cover journals (about 87 s cold on
# the production snapshot over the network share). It reports its progress every
# ``_CHAIN_STEP_ROWS`` rows, stops there when asked, and its result is reused while nothing
# it read changed (``_ChainCache``).
_CHAIN_STEP_ROWS: Final = 2_000
_CHAIN_CACHE_SIZE: Final = 2
CHAIN_PHASE: Final = "Reading past renames and cover writes"


class ReauditStopped(RuntimeError):
    """0.8.61: Stop ended the re-audit while it read past renames and cover writes; nothing was
    written."""


class _ChainProgress:
    """0.8.61: the chain walk's progress (rows read of the rows to read) and its Stop."""

    def __init__(
        self,
        progress: Callable[[int, int, str], None] | None,
        is_cancelled: Callable[[], bool] | None,
        total: int,
    ) -> None:
        self._progress = progress
        self._is_cancelled = is_cancelled
        self.total = max(1, total)
        self.done = 0
        self._reported = -_CHAIN_STEP_ROWS

    def step(self, count: int = 1) -> None:
        self.done += count
        if self.done - self._reported < _CHAIN_STEP_ROWS:
            return
        self._reported = self.done
        self.report()

    def report(self) -> None:
        if self._is_cancelled is not None and self._is_cancelled():
            raise ReauditStopped("Stopped while reading past renames; nothing was written.")
        if self._progress is not None:
            self.total = max(self.total, self.done)
            self._progress(min(self.done, self.total), self.total, CHAIN_PHASE)


class _ChainCache:
    """0.8.61: the last kept-copy resolutions of one database (at most ``_CHAIN_CACHE_SIZE``),
    each keyed by the counters and journal positions it read. A propose and the preview that
    follows it walk the journals once."""

    def __init__(self) -> None:
        self._entries: OrderedDict[tuple[object, ...], dict[str, _KeptCopy]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[object, ...]) -> dict[str, _KeptCopy] | None:
        with self._lock:
            found = self._entries.get(key)
            if found is not None:
                self._entries.move_to_end(key)
            return found

    def put(self, key: tuple[object, ...], value: dict[str, _KeptCopy]) -> None:
        with self._lock:
            self._entries[key] = value
            self._entries.move_to_end(key)
            while len(self._entries) > _CHAIN_CACHE_SIZE:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_CHAIN_CACHES: WeakKeyDictionary[object, _ChainCache] = WeakKeyDictionary()
_CHAIN_CACHES_LOCK: Final = threading.Lock()


def _chain_cache(factory: object) -> _ChainCache | None:
    """The chain cache of one database's session factory (none for one that cannot be held)."""

    try:
        with _CHAIN_CACHES_LOCK:
            cache = _CHAIN_CACHES.get(factory)
            if cache is None:
                cache = _CHAIN_CACHES[factory] = _ChainCache()
            return cache
    except TypeError:
        return None


def drop_chain_cache(factory: object) -> None:
    """0.8.61: forget the kept-copy resolutions of this database (after a write)."""

    if (cache := _chain_cache(factory)) is not None:
        cache.clear()


def _same_identity(recorded: tuple[int, int] | None, size: int, modified: int) -> bool:
    """0.8.61: whether a file has the recorded size and modification time (none recorded: yes).

    A network share can report a file's time to the whole second only once it is closed (the
    artwork journal's Undo makes the same allowance): a time that keeps its second matches."""

    if recorded is None:
        return True
    recorded_size, recorded_modified = recorded
    if recorded_size != size:
        return False
    return recorded_modified == modified or (
        (recorded_modified % _SECOND_NS == 0 or modified % _SECOND_NS == 0)
        and recorded_modified // _SECOND_NS == modified // _SECOND_NS
    )


@dataclass(frozen=True, slots=True)
class _KeptCopy:
    path: str
    record_id: int | None = None
    identity: tuple[int, int] | None = None
    blocked: bool = False


@dataclass(frozen=True, slots=True)
class _Departure:
    when: datetime
    path: str
    record_id: int
    discovered_at: datetime
    operation_id: str | None
    folder: bool


@dataclass(frozen=True, slots=True)
class _PathMove:
    operation_id: str
    when: datetime
    target: str
    size: int
    modified: int
    digest: str | None
    before_digest: str | None
    folder_record: int | None = None
    folder_source: tuple[int, int] | None = None


def _move(
    operation: str,
    when: datetime,
    source: object,
    target: object,
    facts: object,
    before_digest: object,
) -> tuple[str, _PathMove] | None:
    if (
        not isinstance(source, str)
        or not isinstance(target, str)
        or not all("\x00" not in path and Path(path).is_absolute() for path in (source, target))
        or not isinstance(facts, dict)
    ):
        return None
    size, modified, digest = (
        facts.get(name) for name in ("size_bytes", "modified_time_ns", "sha256_hex")
    )
    if (
        type(size) is not int
        or type(modified) is not int
        or not isinstance(digest, str)
        or len(digest) != 64
        or not isinstance(before_digest, str)
        or len(before_digest) != 64
    ):
        return None
    return normalize_path(Path(source)), _PathMove(
        operation, when, target, size, modified, digest, before_digest
    )


def _filename_moves(session: Session) -> dict[str, list[_PathMove]]:
    """Read the bytes bound by committed filename moves, keyed by their departed paths."""

    model = FilenameRenameEventModel
    moves: dict[str, list[_PathMove]] = defaultdict(list)
    for operation, kind, document, when in session.execute(
        select(
            model.operation_id, model.transaction_kind, model.payload_document, model.occurred_at
        )
        .where(model.event_type == "COMMITTED")
        .order_by(model.occurred_at, model.sequence)
        .execution_options(yield_per=500)
    ):
        try:
            payload = json.loads(document)
            plan = json.loads(unpacked_plan(payload["plan_document"]))
            members = plan["members"] if payload["plan_id"] == plan["plan_id"] else None
        except (KeyError, RecursionError, TypeError, ValueError):
            continue
        if not isinstance(members, list):
            continue
        for member in members:
            try:
                facts = member["source"]
                source = facts["path"]
                target = member["target_path"]
                digest = facts["sha256_hex"]
            except (KeyError, TypeError):
                continue
            if kind == "filename_undo":
                source, target = target, source
            if (found := _move(operation, when, source, target, facts, digest)) is not None:
                key, move = found
                moves[key].append(move)
    return dict(moves)


def _append_folder_moves(
    session: Session, moves: dict[str, list[_PathMove]], records: Sequence[int]
) -> None:
    """Pair each departure with the takeover of that exact record, including the return leg.

    A sound comparison proves a single move but supplies no digest to join to another write.
    """

    rows = session.execute(
        text("""
            SELECT h.inventory_record_id, h.normalized_path, h.operation_id, h.recorded_at,
                   s.old_key, s.old_path, s.old_size, s.old_time,
                   s.new_key, s.new_path, s.new_size, s.new_time, s.proof, s.sha256, m.state
            FROM inventory_path_history h
            JOIN music_folder_moves m ON m.move_id=h.operation_id
            JOIN music_folder_move_songs s ON s.move=m.id
                AND s.inventory_record_id=h.inventory_record_id
            WHERE h.inventory_record_id IN (SELECT value FROM json_each(:records))
                AND h.reason='folder_moved' AND s.taken=1 AND s.outcome='same'
                AND m.state IN ('taken','undone')
        """),
        {"records": json.dumps(records)},
    )
    for row in rows:
        if row.normalized_path == row.old_key:
            target, size, modified = row.new_path, row.new_size, row.new_time
            source = (row.old_size, row.old_time)
        elif row.normalized_path == row.new_key and row.state == "undone":
            target, size, modified = row.old_path, row.old_size, row.old_time
            source = (row.new_size, row.new_time)
        else:
            continue
        digest = row.sha256 if row.proof == "bytes" else None
        if (row.proof == "bytes" and not digest) or size is None or modified is None:
            continue
        moves.setdefault(row.normalized_path, []).append(
            _PathMove(
                row.operation_id,
                datetime.fromisoformat(row.recorded_at),
                target,
                size,
                modified,
                digest,
                digest,
                row.inventory_record_id,
                source,
            )
        )


_COMMITTED: Final = ("COMMITTED", "RECOVERED_COMMITTED")


def _first_sequence(session: Session, journal: Any, since: datetime) -> int | None:
    """0.8.61: the first journal row at or after ``since`` (its time index)."""

    found = session.scalar(select(func.min(journal.sequence)).where(journal.occurred_at >= since))
    return None if found is None else int(found)


def _committed_count(session: Session, journal: Any, first: int | None) -> int:
    """0.8.61: the committed rows from ``first`` on (its event-type index alone)."""

    if first is None:
        return 0
    found = session.scalar(
        select(func.count())
        .select_from(journal)
        .where(journal.event_type.in_(_COMMITTED), journal.sequence >= first)
    )
    return int(found or 0)


def _append_artwork_moves(
    session: Session,
    moves: dict[str, list[_PathMove]],
    first: int | None,
    paths: set[str],
    walk: _ChainProgress | None = None,
) -> None:
    """0.8.61: a committed cover write (and its Undo) rewrites a file in place: its before and
    after hashes carry the copy's identity across it (on production a renamed kept copy often
    had its cover written before a later removal or Apply)."""

    if first is None:
        return
    model = ArtworkTransactionEventModel
    for operation, document, when in session.execute(
        select(model.operation_id, model.payload_document, model.occurred_at)
        .where(model.event_type.in_(_COMMITTED), model.sequence >= first)
        .execution_options(yield_per=500)
    ):
        if walk is not None:
            walk.step()
        try:
            payload = json.loads(document)
            source, before, after = payload["source_path"], payload["before"], payload["after"]
            facts = {
                "size_bytes": after["size_bytes"],
                "modified_time_ns": after["modified_time_ns"],
                "sha256_hex": after["sha256"],
            }
            before_digest = before["sha256"]
        except (KeyError, RecursionError, TypeError, ValueError):
            continue
        if (found := _move(operation, when, source, source, facts, before_digest)) is not None:
            key, move = found
            if key in paths:
                moves.setdefault(key, []).append(move)


def _append_apply_moves(
    session: Session,
    moves: dict[str, list[_PathMove]],
    first: int | None,
    paths: set[str],
    walk: _ChainProgress | None = None,
) -> None:
    """Use the committed output identity of metadata Apply and Undo as path evidence (and
    order every path's moves, the cover writes appended before included)."""

    model = FileTransactionEventModel
    rows = (
        ()
        if first is None
        else session.execute(
            select(
                model.operation_id,
                model.transaction_kind,
                model.payload_document,
                model.occurred_at,
            )
            .where(model.event_type.in_(_COMMITTED), model.sequence >= first)
            .execution_options(yield_per=500)
        )
    )
    for operation, kind, document, when in rows:
        if walk is not None:
            walk.step()
        try:
            payload = json.loads(document)
            source, target = payload["source"], payload["target"]
            before, after = payload["before"]["sha256_hex"], payload["after"]
        except (KeyError, RecursionError, TypeError, ValueError):
            continue
        if kind == "file_undo":
            source, target = target, source
        if (found := _move(operation, when, source, target, after, before)) is not None:
            key, move = found
            if key in paths:
                moves.setdefault(key, []).append(move)
    for choices in moves.values():
        choices.sort(key=lambda move: move.when)


@dataclass(slots=True)
class Item:
    """One past group (or one whole album removed whole) and the re-audit's verdict."""

    key: str
    kind: str
    run_id: str
    group_id: str | None
    removals: list[Removal]
    kept_paths: list[str]
    kept_for_removal: dict[str, _KeptCopy] = field(default_factory=dict)
    verdict: str = "kept"
    reason: str = ""
    restore: list[Removal] = field(default_factory=list)
    remove: list[str] = field(default_factory=list)
    members: list[Member] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)
    album_files: list[str] = field(default_factory=list)
    keep_both_pattern: str = "format_classes"
    # 0.8.36 part DQ: each removal's proof compared again (operation id -> PrintAgreement
    # document), the restored copies whose repairable finding is repaired with the swap, and the
    # runs and groups a merged item covers.
    proof_checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    repairs: list[dict[str, Any]] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)
    # The copies of removals restored since: current Library copies the swap never removes.
    current_copies: list[str] = field(default_factory=list)

    def authority(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "verdict": self.verdict,
            "restore": [
                {
                    "operation_id": removal.operation_id,
                    "path": removal.path,
                    "recovery_path": removal.recovery_path,
                    "size_bytes": removal.size_bytes,
                    "identity": _stat(removal.recovery_location),
                    # 0.8.59: a restore from a backup copy binds that copy (only then, so the
                    # plans of recovery restores keep their digest).
                    **(
                        {"backup_copy": removal.backup.authority()}
                        if removal.backup is not None
                        else {}
                    ),
                }
                for removal in self.restore
            ],
            "remove": [{"path": path, "identity": _stat(path)} for path in self.remove],
            "kept": [{"path": path, "identity": _stat(path)} for path in self.kept_paths],
            "album_files": sorted(self.album_files),
            # 0.8.36 part DQ: the planned repairs are part of what is approved, and the current
            # copies (of removals restored since) the comparison counted.
            "repairs": sorted(str(entry.get("path")) for entry in self.repairs),
            "current": [{"path": path, "identity": _stat(path)} for path in self.current_copies],
        }

    def outcome_copies(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """0.8.36 part DQ: the copies that stay after the swap (restored ones and the kept ones
        not removed) and those recycled to managed recovery, each with its quality."""

        restored = {albums.path_key(removal.path) for removal in self.restore}
        backups = {
            albums.path_key(removal.path): removal.backup
            for removal in self.restore
            if removal.backup is not None
        }
        removed = {albums.path_key(path) for path in self.remove}
        kept_then = {albums.path_key(path) for path in [*self.kept_paths, *self.current_copies]}
        repaired = {albums.path_key(str(entry.get("path"))) for entry in self.repairs}
        keep: list[dict[str, Any]] = []
        recycle: list[dict[str, Any]] = []
        seen: set[str] = set()
        for member in self.members:
            key = albums.path_key(member.row.path)
            if key in seen:
                continue
            seen.add(key)
            if key in removed:
                recycle.append(_brief(member, repair=False))
            elif key in restored or key in kept_then:
                copy = {**_brief(member, repair=key in repaired), "restored": key in restored}
                if (backup := backups.get(key)) is not None:
                    # 0.8.59: restored from a backup copy, said in plain words (a backup
                    # original: with its older tags, not byte-identical to the removed copy).
                    copy.update(
                        restored_from=BACKUP_SOURCE,
                        backup_path=backup.path,
                        mirror_root=backup.mirror_root,
                        note=backup.note,
                        original=backup.original,
                        byte_identical=not backup.original,
                        older_tags=backup.original,
                    )
                keep.append(copy)
        return keep, recycle

    def backup_notes(self) -> list[str]:
        """0.8.59: "Restores from the backup copy in <mirror folder>." (a backup original's:
        "From your backup in <mirror folder>, with its older tags; ...") once each."""

        notes = dict.fromkeys(
            removal.backup.note for removal in self.restore if removal.backup is not None
        )
        return list(notes)

    @property
    def from_originals(self) -> bool:
        """0.8.59: whether the item restores a backup original."""

        return any(
            removal.backup is not None and removal.backup.original for removal in self.restore
        )

    def pattern(self) -> str:
        if self.verdict == "different_recording":
            return "different_recording"
        if self.kind == "album":
            return "whole_albums"
        removed = {albums.path_key(path) for path in self.remove}
        former_keepers = [
            rank
            for member in self.members
            if albums.path_key(member.row.path) in removed and (rank := member.ranked) is not None
        ]
        decided = min(former_keepers, key=lambda copy: copy.rank, default=None)
        if decided is None:
            return self.keep_both_pattern if self.verdict == "restore_keep_both" else "other_audio"
        pattern = pattern_from_stage(decided.deciding_stage)
        return "repairable_bitrate" if pattern == "bitrate" and self.repairs else pattern

    def document(self, priority: Sequence[str]) -> dict[str, Any]:
        keep, recycle = self.outcome_copies()
        return {
            "key": self.key,
            "kind": self.kind,
            "run_id": self.run_id,
            "group_id": self.group_id,
            "groups": list(self.groups),
            "verdict": self.verdict,
            "verdict_message": VERDICT_MESSAGES.get(self.verdict, ""),
            "pattern": self.pattern(),
            "reason": self.reason,
            # 0.8.36 part DQ: the outcome in two lists, the copies' quality, the planned repairs
            # and each removal's proof compared again.
            "keep": keep,
            "recycle": recycle,
            "repairs": list(self.repairs),
            "proof_checks": dict(self.proof_checks),
            "current_copies": list(self.current_copies),
            "kept_then": list(self.kept_paths),
            "restore": [removal.restore_document() for removal in self.restore],
            # 0.8.59: the swap relies on backup copies (the plain words, once per folder).
            "restore_notes": self.backup_notes(),
            "remove": list(self.remove),
            "removed_then": [removal.path for removal in self.removals],
            "proof_kind": next(
                (removal.proof_kind for removal in self.removals if removal.proof_kind), None
            ),
            "copies": [member.document(priority) for member in self.members],
            **({"album": self.detail} if self.detail else {}),
        }


def _brief(member: Member, *, repair: bool) -> dict[str, Any]:
    """0.8.36 part DQ: one copy of a swap as the reviewed list shows it."""

    row = member.row
    ranked = member.ranked
    summary = None if ranked is None else ranked.quality_summary
    kbps = None if not row.bitrate else round(row.bitrate / 1000)
    if not summary:
        kind = row.suffix.lstrip(".").upper()
        summary = "lossless" if member.lossless else f"{kind} {kbps} kbps" if kbps else kind
        if member.origin is not None:
            summary = f"{kind} {member.origin.phrase}"
    return {
        "path": row.path,
        "format": row.suffix.lstrip("."),
        "title": row.title,
        "artist": row.artist,
        "album": row.album,
        "lossless": member.lossless,
        "bitrate_kbps": kbps,
        "quality": summary,
        "integrity": member.integrity,
        "repair": repair,
    }


def _stat(path: str | None) -> list[Any]:
    if not path:
        return [None]
    try:
        info = os.stat(path)
    except OSError:
        return ["missing"]
    return [info.st_size, info.st_mtime_ns]


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _kept_key(kept_paths: Sequence[str]) -> str:
    """0.8.36 part DQ: the key of an item merged from several past groups: its kept copies."""

    joined = "\n".join(sorted({albums.path_key(path) for path in kept_paths}))
    return "kept-" + sha256(joined.encode("utf-8")).hexdigest()[:20]


def _merged_by_kept_copy(
    groups: Mapping[tuple[str, str], list[Removal]],
    kept_now: Mapping[str, _KeptCopy],
) -> dict[tuple[str, str], list[Removal]]:
    """0.8.36 part DQ: the past groups whose removals were made in favour of a common kept copy
    (in one run or several), joined: their removed copies are compared together, so only the
    best of them comes back. Keyed by the first (run, group) of each join in sort order."""

    parent: dict[tuple[str, str], tuple[str, str]] = {key: key for key in groups}

    def find(key: tuple[str, str]) -> tuple[str, str]:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    owner: dict[str, tuple[str, str]] = {}
    for key, removals in groups.items():
        for removal in removals:
            if (copy := kept_now.get(removal.operation_id)) is None or copy.blocked:
                continue
            kept = albums.path_key(copy.path)
            other = owner.setdefault(kept, key)
            left, right = find(other), find(key)
            if left != right:
                parent[max(left, right)] = min(left, right)
    joined: dict[tuple[str, str], list[Removal]] = defaultdict(list)
    for key, removals in groups.items():
        joined[find(key)].extend(removals)
    return dict(joined)


def _hex32(value: object, name: str) -> str:
    text = str(value).strip().casefold()
    if len(text) != 32 or any(character not in "0123456789abcdef" for character in text):
        raise ValueError(f"{name} holds 32-hex run ids.")
    return text


class DuplicateReaudit:
    """``library.duplicates.reaudit.preview`` and ``.execute`` (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._sample_resolutions = lru_cache(maxsize=64)(self._sample_paths)

    def _sample_paths(
        self,
        _key: str,
        _digest: str,
        _generation: Generations | None,
        operations: tuple[str, ...],
    ) -> dict[str, _KeptCopy]:
        """Cache only the resolved paths for this exact proposal, never the journal."""

        removals, restored = self._removals()
        resolved = self._kept_paths(removals, restored)
        return {operation: resolved[operation] for operation in operations if operation in resolved}

    def play_sample(self, key: str, *, preferred: bool, is_cancelled: Callable[[], bool]) -> None:
        """Play a bounded local clip from a pending swap and its completed removal receipt."""
        if is_cancelled():
            return
        factory = self._service.session_factory
        proposal = SwapProposalStore(factory).get_many((key,)).get(key)
        if (
            proposal is None
            or proposal.verdict not in SAMPLE_VERDICTS
            or proposal.state not in SAMPLE_STATES
        ):
            raise PlaybackError("This swap is no longer waiting for review.")
        removed = {albums.path_key(path) for path in proposal.document.get("remove", ())}
        history = DuplicateRecoveryEventStore(factory)
        followed: dict[str, _KeptCopy] | None = None
        for candidate in proposal.document.get("restore", ()):
            if is_cancelled():
                return
            operation = str(candidate.get("operation_id", ""))
            events = history.load_operation(operation)
            receipt = next(
                (
                    event.payload.get("details")
                    for event in events
                    if event.event_type == "COMPLETED"
                    and event.transaction_kind in {"library_delete", "duplicate_remove"}
                ),
                None,
            )
            if not isinstance(receipt, dict):
                continue
            kept = receipt.get("duplicate_kept_path")
            if (
                not isinstance(kept, str)
                or receipt.get("destination") != "managed_recovery"
                or receipt.get("artifact") in {"companion_file", "folder_art"}
                or receipt.get("path") != candidate.get("path")
                or receipt.get("recovery_path") != candidate.get("recovery_path")
            ):
                continue
            if albums.path_key(kept) not in removed:
                if followed is None:
                    generation = read_generations(factory, ("inventory",))
                    resolve = self._sample_paths if generation is None else self._sample_resolutions
                    followed = resolve(
                        key,
                        proposal.authority_digest,
                        generation,
                        tuple(
                            str(entry.get("operation_id", ""))
                            for entry in proposal.document.get("restore", ())
                        ),
                    )
                copy = followed.get(operation)
                row = None if copy is None else self._row_of(copy.path, include_unavailable=False)
                if (
                    copy is None
                    or copy.blocked
                    or row is None
                    or albums.path_key(row.path) not in removed
                    or (copy.record_id is not None and copy.record_id != row.record_id)
                    or not _same_identity(copy.identity, row.size_bytes, row.modified_time_ns)
                    or _stat(row.path) != [row.size_bytes, row.modified_time_ns]
                ):
                    continue
                kept = row.path
            original = Path(str(receipt["path"]))
            if path_present(original):
                raise PlaybackError(
                    "The original path is occupied. Compare the past removals again."
                )
            backup = candidate.get("backup_copy")
            if preferred and candidate.get("source") == BACKUP_SOURCE and isinstance(backup, dict):
                # 0.8.59: the swap restores from a backup copy: its sample is that copy.
                self._play_recovery_sample(
                    {
                        "recovery_path": backup.get("path"),
                        "size_bytes": backup.get("size_bytes"),
                        "recovery_sha256": backup.get("sha256"),
                    },
                    is_cancelled=is_cancelled,
                )
            elif preferred:
                self._play_recovery_sample(receipt, is_cancelled=is_cancelled)
            elif not is_cancelled():
                self._service._playback().play(
                    path=kept, preview_seconds=SWAP_SAMPLE_SECONDS, player="builtin"
                )
            return
        raise PlaybackError("No matching managed-recovery sample remains for this swap.")

    def _play_recovery_sample(
        self, receipt: Mapping[str, Any], *, is_cancelled: Callable[[], bool]
    ) -> None:
        from beatneat.platform_paths import managed_path

        path = managed_path(Path(str(receipt["recovery_path"])))
        expected_size = receipt.get("size_bytes")
        expected_hash = receipt.get("recovery_sha256")
        if (
            not path.is_absolute()
            or ".." in path.parts
            or not isinstance(expected_size, int)
            or not isinstance(expected_hash, str)
            or len(expected_hash) != 64
            or audio_file_problem(path) is not None
        ):
            raise PlaybackError("The recovery copy has no readable audio receipt.")
        try:
            if checked_source_status(path).st_size != expected_size:
                raise PlaybackError("The recovery copy no longer matches its receipt.")
            identity = capture_source_identity(path)
        except (OSError, MetadataMutationError) as exc:
            raise PlaybackError("The recovery copy could not be read safely.") from exc
        if identity.size_bytes != expected_size or identity.sha256_hex != expected_hash:
            raise PlaybackError("The recovery copy no longer matches its receipt.")
        if is_cancelled():
            return
        engine = self._service._playback_engine()
        engine.play(
            PlaybackRequest(
                path=path,
                preview_seconds=SWAP_SAMPLE_SECONDS,
                ffmpeg_executable=self._service._settings().ffmpeg_executable,
            )
        )

    # -- the past removals ------------------------------------------------------------------

    def _removals(self) -> tuple[list[Removal], set[str]]:
        model = DuplicateRecoveryEventModel
        found: list[Removal] = []
        restored: set[str] = set()
        with self._service.session_factory() as session:
            places = MovedPlaces(session)
            for operation_id, sequence, moment, payload in session.execute(
                select(
                    model.operation_id, model.sequence, model.occurred_at, model.payload_document
                ).where(
                    model.transaction_kind.in_(("library_delete", "duplicate_remove")),
                    model.event_type == "COMPLETED",
                )
            ):
                details = _payload_details(payload)
                run = details.get("duplicate_run_id")
                group = details.get("duplicate_group_id")
                if not isinstance(run, str) or not isinstance(group, str):
                    continue
                batch = details.get("duplicate_batch_run_id")
                size = details.get("size_bytes")
                recorded = str(details.get("path") or "")
                details, _left = removal_as_moved(places, details, moment)
                found.append(
                    Removal(
                        operation_id=str(operation_id),
                        run_id=run,
                        batch_run_id=batch if isinstance(batch, str) else None,
                        group_id=group,
                        path=str(details.get("path") or ""),
                        recorded_path=recorded,
                        recovery_path=details.get("recovery_path")
                        if isinstance(details.get("recovery_path"), str)
                        else None,
                        size_bytes=int(size) if isinstance(size, int) else None,
                        destination=details.get("destination")
                        if isinstance(details.get("destination"), str)
                        else None,
                        kept_path=details.get("duplicate_kept_path")
                        if isinstance(details.get("duplicate_kept_path"), str)
                        else None,
                        album_rule=details.get("duplicate_album_rule"),
                        album_decision=details.get("duplicate_album_decision"),
                        album_unit_id=details.get("duplicate_album_unit_id"),
                        proof_kind=details.get("duplicate_proof_kind"),
                        sequence=int(sequence),
                        occurred_at=moment,
                        quality_reason=_text(details.get("duplicate_quality_reason")),
                        removed_integrity=_text(details.get("duplicate_removed_integrity")),
                        recovery_sha256=_text(details.get("recovery_sha256")),
                        restores_playlists=bool(details.get("playlist_edits")),
                    )
                )
            for (payload,) in session.execute(
                select(model.payload_document).where(
                    model.transaction_kind == "duplicate_restore",
                    model.event_type == "COMPLETED",
                )
            ):
                parent = _payload_details(payload).get("parent_operation_id")
                if isinstance(parent, str):
                    restored.add(parent)
        found.sort(key=lambda removal: (removal.run_id, removal.group_id, removal.sequence))
        return found, restored

    def _chain_key(
        self, removals: Sequence[Removal], restored: set[str] | frozenset[str]
    ) -> tuple[object, ...] | None:
        """0.8.61: what a kept-copy resolution read, read before it (data_generations): the
        inventory and cover counters, the last position of every journal the chain reads and
        the removals themselves. None (no reuse) on a database without the counters."""

        factory = self._service.session_factory
        generations = read_generations(factory, ("inventory", "cover_journal"))
        if generations is None:
            return None
        columns = (
            DuplicateRecoveryEventModel.sequence,
            FileTransactionEventModel.sequence,
            FilenameRenameEventModel.sequence,
            ArtworkTransactionEventModel.sequence,
            inventory_path_history.c.sequence,
        )
        with factory() as session:
            positions = tuple(session.scalar(select(func.max(column))) for column in columns)
        removed = sha256(
            "\n".join(sorted(removal.operation_id for removal in removals)).encode()
            + b"|"
            + "\n".join(sorted(restored)).encode()
        ).hexdigest()
        return generations, positions, removed

    def _kept_paths(
        self,
        removals: Sequence[Removal],
        restored: set[str] | frozenset[str],
        *,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, _KeptCopy]:
        """Follow committed renames and later still-effective removals in journal order.

        0.8.61: reports its progress (``CHAIN_PHASE``) and stops when asked (``ReauditStopped``);
        a resolution of unchanged data is reused (``_ChainCache``)."""

        cache = _chain_cache(self._service.session_factory)
        key = self._chain_key(removals, restored) if cache is not None else None
        if cache is not None and key is not None and (found := cache.get(key)) is not None:
            if progress is not None:
                progress(1, 1, CHAIN_PHASE)
            return dict(found)
        resolved = self._resolve_kept_paths(removals, restored, progress, is_cancelled)
        if cache is not None and key is not None:
            cache.put(key, resolved)
        return dict(resolved)

    def _resolve_kept_paths(
        self,
        removals: Sequence[Removal],
        restored: set[str] | frozenset[str],
        progress: Callable[[int, int, str], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[str, _KeptCopy]:
        model = InventoryRecordModel
        history = inventory_path_history
        keys = sorted(
            {
                normalize_path(Path(path))
                for removal in removals
                for path in (removal.recorded_path or removal.path, removal.kept_path)
                if path
            }
        )
        aliases: dict[str, list[_Departure]] = defaultdict(list)
        retirements: dict[tuple[str, int], list[datetime]] = defaultdict(list)
        walk = _ChainProgress(progress, is_cancelled, len(keys))
        walk.report()
        with self._service.session_factory() as session:
            for start in range(0, len(keys), 500):
                walk.step(len(keys[start : start + 500]))
                rows = session.execute(
                    select(
                        history.c.normalized_path,
                        history.c.recorded_at,
                        history.c.reason,
                        history.c.operation_id,
                        model.id,
                        model.path,
                        model.discovered_at,
                    )
                    .join(model, model.id == history.c.inventory_record_id)
                    .where(history.c.normalized_path.in_(keys[start : start + 500]))
                    .order_by(history.c.recorded_at, history.c.sequence)
                )
                for key, moment, reason, operation, record_id, path, discovered in rows:
                    if reason == "superseded_row":
                        retirements[key, record_id].append(moment)
                    else:
                        aliases[key].append(
                            _Departure(
                                moment,
                                path,
                                record_id,
                                discovered,
                                operation,
                                reason == "folder_moved",
                            )
                        )
            moves = _filename_moves(session) if aliases else {}
            if aliases:
                # Include writes between a departure and a removal. Committed before and
                # after hashes distinguish a managed rewrite from a path reused by a scan.
                since = min(
                    min(entry.when for entries in aliases.values() for entry in entries),
                    min((choices[0].when for choices in moves.values()), default=datetime.max),
                )
                applied = FileTransactionEventModel
                operations = sorted(
                    {
                        entry.operation_id
                        for entries in aliases.values()
                        for entry in entries
                        if entry.operation_id
                    }
                )
                # 0.8.61: the journals are read from a sequence on, found through their
                # indexes (a row's own sequence is in every index): on the production snapshot
                # the time-bounded reads of the rows themselves took 40 s cold over the share.
                applied_from = _first_sequence(session, applied, since)
                for start in range(0, len(operations), 500):
                    first = session.scalar(
                        select(func.min(applied.sequence)).where(
                            applied.operation_id.in_(operations[start : start + 500])
                        )
                    )
                    if first is not None and (applied_from is None or first < applied_from):
                        applied_from = first
                if applied_from is not None:
                    since = min(
                        since,
                        session.scalar(
                            select(applied.occurred_at).where(applied.sequence == applied_from)
                        )
                        or since,
                    )
                artwork_from = _first_sequence(session, ArtworkTransactionEventModel, since)
                apply_paths = set(keys) | moves.keys()
                record_ids = sorted(
                    {entry.record_id for entries in aliases.values() for entry in entries}
                )
                for start in range(0, len(record_ids), 500):
                    _append_folder_moves(session, moves, record_ids[start : start + 500])
                    apply_paths.update(
                        session.scalars(
                            select(history.c.normalized_path).where(
                                history.c.inventory_record_id.in_(record_ids[start : start + 500])
                            )
                        )
                    )
                apply_paths.update(
                    normalize_path(Path(entry.path))
                    for entries in aliases.values()
                    for entry in entries
                )
                walk.total = (
                    len(keys)
                    + _committed_count(session, ArtworkTransactionEventModel, artwork_from)
                    + _committed_count(session, applied, applied_from)
                )
                _append_artwork_moves(session, moves, artwork_from, apply_paths, walk)
                _append_apply_moves(session, moves, applied_from, apply_paths, walk)
        walk.done = walk.total
        walk.report()
        ordered = sorted(removals, key=lambda removal: removal.sequence)
        successors: dict[str, list[Removal]] = defaultdict(list)
        for removal in ordered:
            if removal.path and removal.kept_path and removal.operation_id not in restored:
                successors[normalize_path(Path(removal.recorded_path or removal.path))].append(
                    removal
                )

        def later_removal(
            key: str, sequence: int, *, after: datetime | None = None
        ) -> Removal | None:
            candidates = successors.get(key, [])
            start = bisect_right(candidates, sequence, key=lambda candidate: candidate.sequence)
            return next(
                (
                    candidates[index]
                    for index in range(start, len(candidates))
                    if after is None or candidates[index].occurred_at >= after
                ),
                None,
            )

        def first_move(key: str, when: datetime, *, inclusive: bool = False) -> _PathMove | None:
            choices = moves.get(key, [])
            search = bisect_left if inclusive else bisect_right
            index = search(choices, when, key=lambda move: move.when)
            return choices[index] if index < len(choices) else None

        def initial_move(key: str, departure: _Departure) -> _PathMove | None:
            if departure.folder:
                return next(
                    (
                        move
                        for move in moves.get(key, ())
                        if move.folder_record == departure.record_id
                        and move.when == departure.when
                        and move.operation_id == departure.operation_id
                    ),
                    None,
                )
            if departure.operation_id is not None:
                return next(
                    (
                        move
                        for move in moves.get(key, ())
                        if move.operation_id == departure.operation_id
                    ),
                    None,
                )
            # The first move away from the path at or after the departure (a write in place
            # there after it, such as a cover, belongs to another file at a reused path).
            choices = moves.get(key, [])
            start = bisect_left(choices, departure.when, key=lambda move: move.when)
            return next(
                (move for move in choices[start:] if normalize_path(Path(move.target)) != key),
                None,
            )

        def followed_move(
            departure: _Departure, move: _PathMove, sequence: int
        ) -> tuple[_KeptCopy, Removal | None]:
            # Use the immutable identity at every leg. A newer receipt with the same path
            # or size is not evidence for this copy. Never skip the first exit.
            while True:
                copy = _KeptCopy(move.target, departure.record_id, (move.size, move.modified))
                key = normalize_path(Path(move.target))
                candidate = later_removal(key, sequence, after=move.when)
                another = first_move(key, move.when)
                retired = retirements.get((key, departure.record_id), [])
                index = bisect_right(retired, move.when)
                end = retired[index] if index < len(retired) else None
                if another is not None and (
                    candidate is None or another.when < candidate.occurred_at
                ):
                    same_record = (
                        move.folder_record == another.folder_record == departure.record_id
                        and another.folder_source == (move.size, move.modified)
                    )
                    if (
                        (move.digest is None and not same_record)
                        or another.before_digest != move.digest
                        or another.folder_record not in (None, departure.record_id)
                        or (end is not None and end < another.when)
                    ):
                        return replace(copy, blocked=True), None
                    move = another
                    continue
                if candidate is not None and (
                    move.digest is None
                    or (candidate.size_bytes, candidate.recovery_sha256) != (move.size, move.digest)
                    or (end is not None and end < candidate.occurred_at)
                ):
                    return replace(copy, blocked=True), None
                return copy, candidate

        resolved: dict[str, _KeptCopy] = {}
        for removal in reversed(ordered):
            path = removal.kept_path
            if not path:
                continue
            copy = _KeptCopy(path)
            key = normalize_path(Path(path))
            later = later_removal(key, removal.sequence)
            departures = aliases.get(key, [])
            start = bisect_right(departures, removal.occurred_at, key=lambda entry: entry.when)
            if start < len(departures):
                moved = departures[start]
                move = initial_move(key, moved)
                event_time = moved.when if move is None else move.when
                if later is None or event_time <= later.occurred_at:
                    if (
                        move is None
                        or event_time < removal.occurred_at
                        or moved.discovered_at > removal.occurred_at
                    ):
                        copy, later = _KeptCopy(moved.path, moved.record_id, blocked=True), None
                    else:
                        copy, later = followed_move(moved, move, removal.sequence)
            resolved[removal.operation_id] = (
                copy if later is None else resolved.get(later.operation_id, copy)
            )
        return resolved

    def _items(
        self,
        removals: Sequence[Removal],
        *,
        keep_whole_albums: bool,
        run_ids: Sequence[str] = (),
        restored: frozenset[str] | set[str] = frozenset(),
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> list[Item]:
        """Past groups, and whole albums removed whole (one item per album and run).

        0.8.36 part DQ: track groups made in favour of one kept copy are joined, following a
        kept copy that a later removal removed in favour of another (not restored since) to the
        copy kept now."""

        album_members: dict[tuple[str, str], list[Removal]] = defaultdict(list)
        groups: dict[tuple[str, str], list[Removal]] = defaultdict(list)
        wanted = set(run_ids)
        for removal in removals:
            if wanted and removal.run_id not in wanted and removal.batch_run_id not in wanted:
                continue
            if (
                keep_whole_albums
                and removal.album_decision == "album_removed_whole"
                and removal.album_unit_id
            ):
                album_members[(removal.run_id, str(removal.album_unit_id))].append(removal)
            else:
                groups[(removal.run_id, removal.group_id)].append(removal)
        if not groups and not album_members:
            return []
        kept_now = self._kept_paths(
            removals, restored, progress=progress, is_cancelled=is_cancelled
        )

        items: list[Item] = []
        for (run, group), members in _merged_by_kept_copy(groups, kept_now).items():
            kept_for_removal = {
                member.operation_id: kept_now[member.operation_id]
                for member in members
                if member.operation_id in kept_now
            }
            kept = sorted({copy.path for copy in kept_for_removal.values()}, key=str.casefold)
            covered = sorted({f"{removal.run_id}:{removal.group_id}" for removal in members})
            # 0.8.36 part DQ: a removal restored since is no past removal any more: its copy is
            # a current Library copy of the item, compared and never removed by the swap.
            active = [removal for removal in members if removal.operation_id not in restored]
            if not active:
                continue
            back = sorted(
                {removal.path for removal in members if removal.operation_id in restored},
                key=str.casefold,
            )
            items.append(
                Item(
                    key=f"{run}:{group}" if len(covered) == 1 else _kept_key(kept),
                    kind="track",
                    run_id=run,
                    group_id=group,
                    removals=sorted(active, key=lambda removal: removal.sequence),
                    kept_paths=kept,
                    kept_for_removal=kept_for_removal,
                    groups=covered,
                    current_copies=back,
                )
            )
        for identity, entries in self._album_groups(album_members, kept_now).items():
            (run, unit), _first = entries[0]
            members = [removal for _key, batch in entries for removal in batch]
            kept_for_removal = {
                member.operation_id: kept_now[member.operation_id]
                for member in members
                if member.operation_id in kept_now
            }
            items.append(
                Item(
                    key=f"{run}:album:{unit}" if len(entries) == 1 else f"kept-album-{identity}",
                    kind="album",
                    run_id=run,
                    group_id=None,
                    removals=sorted(members, key=lambda removal: removal.path.casefold()),
                    kept_paths=sorted(
                        {copy.path for copy in kept_for_removal.values()}, key=str.casefold
                    ),
                    kept_for_removal=kept_for_removal,
                    detail={"album_unit_id": unit},
                    groups=(
                        sorted({f"{removal.run_id}:{removal.group_id}" for removal in members})
                        if len(entries) > 1
                        else []
                    ),
                )
            )
        items.sort(key=lambda item: item.key)
        return items

    def _album_groups(
        self,
        groups: Mapping[tuple[str, str], list[Removal]],
        kept_now: Mapping[str, _KeptCopy],
    ) -> dict[str, list[tuple[tuple[str, str], list[Removal]]]]:
        """Join historical whole albums only when all their kept tracks reach the same album."""

        copies = {
            kept_now[removal.operation_id]
            for members in groups.values()
            for removal in members
            if removal.operation_id in kept_now and not kept_now[removal.operation_id].blocked
        }
        paths = [Path(copy.path) for copy in copies]
        rows = (
            {
                albums.path_key(row.path): row
                for row in load_rows(self._service.session_factory, paths=paths)
            }
            if paths
            else {}
        )
        destinations: dict[_KeptCopy, str] = {}
        for copy in copies:
            row = rows.get(albums.path_key(copy.path))
            if row is None or (copy.record_id is not None and copy.record_id != row.record_id):
                continue
            if not _same_identity(copy.identity, row.size_bytes, row.modified_time_ns):
                continue
            track = album_track(row)
            key = albums.album_unit_key(track)
            if key is not None and track.track_number:
                destinations[copy] = albums.unit_id(row.folder_key, key)
        merged: dict[str, list[tuple[tuple[str, str], list[Removal]]]] = defaultdict(list)
        for (run, unit), members in groups.items():
            album_ids = {
                destinations.get(kept) if (kept := kept_now.get(member.operation_id)) else None
                for member in members
            }
            identity = next(iter(album_ids)) if len(album_ids) == 1 else None
            merged[identity or f"{run}:album:{unit}"].append(((run, unit), members))
        return dict(merged)

    def _current_row(self, path: str) -> CopyRow | None:
        """0.8.36 part DQ: the current Library row of a copy kept then: at its path, else the
        record that had that path before a rename (``inventory_path_history``)."""

        row = self._row_of(path, include_unavailable=False)
        if row is not None:
            return row
        with self._service.session_factory() as session:
            found = session.execute(
                text(
                    "SELECT r.path FROM inventory_path_history AS h "
                    "JOIN inventory_records AS r ON r.id = h.inventory_record_id "
                    "WHERE h.normalized_path = :key AND r.status != 'unavailable' "
                    "ORDER BY h.sequence DESC LIMIT 1"
                ),
                {"key": normalize_path(Path(path))},
            ).first()
        if found is None or albums.path_key(str(found[0])) == albums.path_key(path):
            return None
        return self._row_of(str(found[0]), include_unavailable=False)

    # -- planning ---------------------------------------------------------------------------

    def _plan(
        self,
        *,
        run_ids: Sequence[str] | None,
        group_keys: Sequence[str] | None,
        limit: int,
        offset: int,
        require_analysis: bool,
        measure_prints: bool = True,
        loaded: tuple[list[Item], set[str]] | None = None,
        missing_keys: str = "refuse",
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if not 1 <= limit <= MAX_LIMIT or offset < 0:
            raise ValueError(f"A re-audit page holds 1-{MAX_LIMIT:,} groups.")
        runs = [_hex32(value, "run_ids") for value in (run_ids or [])]
        user_settings = self._service._settings()
        settings = AuditSettings.from_user_settings(user_settings)
        if loaded is None:
            removals, restored = self._removals()
            items = self._items(
                removals,
                keep_whole_albums=settings.keep_whole_albums,
                run_ids=runs,
                restored=restored,
                progress=progress,
                is_cancelled=is_cancelled,
            )
        else:
            items, restored = loaded
        total = len(items)
        unknown: list[str] = []
        if group_keys is not None:
            wanted = set(group_keys)
            unknown = sorted(wanted - {item.key for item in items})
            if unknown and missing_keys == "refuse":
                raise ValueError(f"No past removal group has the key {unknown[0]}.")
            page = [item for item in items if item.key in wanted]
        else:
            page = items[offset : offset + limit]
        if loaded is not None:
            # A proposal run keeps lightweight groupings for paging. The comparison's
            # profiles, proofs and backup matches belong only to this page.
            page = [
                replace(
                    item, removals=[replace(removal) for removal in item.removals], proof_checks={}
                )
                for item in page
            ]
        factory = self._service.session_factory
        auditor = DuplicateCopiesAuditor(
            factory,
            settings,
            history=TagHistory(factory),
            # 0.8.61: the copies with a video track, remembered by file version as the
            # comparison remembers them (the swap's removal plan reads its files again).
            videos=VideoTrackIndex.for_settings(
                factory, user_settings, may_store=self._may_store_checks()
            ),
        )
        store = AudioQualityStore(factory)
        skip = _skip_settings(user_settings)
        # 0.8.36 part DQ: the fingerprints the proof checks compare, and the repair setting.
        # 0.8.59: the prints measured (and the files fpcalc could not read) are remembered by
        # file identity, by a process that may write the database.
        prints = _Prints(
            factory, settings, measure=measure_prints, may_store=self._may_store_checks()
        )
        backups = self._backup_finder(user_settings, prints, settings)
        # 0.8.59: backup originals stand in for removed files (exact_and_originals).
        originals = backups is not None and backup_mode(user_settings) == "exact_and_originals"
        repair = getattr(user_settings, "duplicate_copies_repair_kept_copies", "repair") == "repair"
        for item in page:
            try:
                self._judge(
                    item,
                    restored,
                    auditor,
                    store,
                    settings,
                    require_analysis,
                    skip,
                    prints=prints,
                    repair=repair,
                    backups=backups,
                    originals=originals,
                )
            except Exception as exc:  # one group's surprise is its verdict, never the page's end
                item.verdict = "kept"
                item.reason = f"The group could not be compared: {type(exc).__name__}: {exc}"[:300]
                item.restore = []
                item.remove = []
                item.repairs = []
            _label_backups(item)
        prints.flush()
        actionable = [item for item in page if item.verdict in ACTIONABLE]
        authority = {
            "operation": "library.duplicates.reaudit",
            "settings": settings.document(),
            "require_analysis": require_analysis,
            "items": [item.authority() for item in actionable],
        }
        if skip != _DEFAULT_SKIP:
            # 0.7.90 (part A): bound only when not the default, so the confirmation of an
            # unchanged plan keeps its id.
            authority["skip"] = dict(skip)
        by_verdict: dict[str, int] = defaultdict(int)
        for item in page:
            by_verdict[item.verdict] += 1
        return {
            "settings": settings,
            "skip": skip,
            "items": page,
            "actionable": actionable,
            "total": total,
            "by_verdict": dict(sorted(by_verdict.items())),
            "authority": authority,
            "confirmation_id": plan_digest(authority) if actionable else None,
            "runs": runs,
            "prints": prints.document(),
            "unknown_keys": unknown,
            "backup_copies": _backups_document(backups, user_settings),
        }

    def _may_store_checks(self) -> bool:
        """0.8.59: whether measured prints may be remembered (a process that may write the
        database: not a read-only window, Safe Mode or a server whose writes are refused)."""

        gate = getattr(self._service, "derived_writes_allowed", None)
        if not callable(gate):
            return False
        try:
            return bool(gate())
        except Exception:
            return False

    def _backup_finder(
        self, user_settings: Any, prints: _Prints, settings: AuditSettings
    ) -> BackupCopyFinder | None:
        """0.8.59: the backup copies' finder (None: the setting is off or no mirror folder)."""

        if backup_mode(user_settings) == "off":
            return None
        try:
            roots, _origin = backup_mirror_roots(user_settings)
        except ValueError:
            return None
        if not roots:
            return None

        def agree(first: Sequence[int], second: Sequence[int]) -> bool:
            found = print_agreement(first, second, other_mix=settings.other_mix)
            # The whole print must match (not only its stretches): the same file, not the take.
            return found.verdict == "same" and found.segmented_bit_error_rate is None

        return BackupCopyFinder(
            roots,
            hasher=prints.hash_file,
            measure_print=prints.measured_items,
            prints_agree=agree,
        )

    def _row_of(self, path: str, *, include_unavailable: bool) -> CopyRow | None:
        rows = load_rows(
            self._service.session_factory,
            paths=[Path(path)],
            include_unavailable=include_unavailable,
        )
        return rows[0] if rows else None

    def _judge(
        self,
        item: Item,
        restored: set[str],
        auditor: DuplicateCopiesAuditor,
        store: AudioQualityStore,
        settings: AuditSettings,
        require_analysis: bool,
        skip: Mapping[str, bool] | None = None,
        *,
        prints: _Prints | None = None,
        repair: bool = True,
        backups: BackupCopyFinder | None = None,
        originals: bool = False,
    ) -> None:
        skip = _DEFAULT_SKIP if skip is None else skip
        # The removed copies: waiting, unchanged, their path free, their record kept. 0.8.36
        # part DQ: a merged item judges the removals that can be re-audited (one restored
        # already keeps the whole item as it is: a copy back in the Library is not compared).
        removed_members: list[tuple[Removal, Member]] = []
        states: list[str] = []
        incomplete_albums: set[tuple[str, str | None]] = set()
        sources: dict[int, str] = {}
        # 0.8.59: the removed copies a backup original stands in for (by member), its facts.
        stand_ins: dict[int, OriginalFacts] = {}
        for removal in item.removals:
            backup: BackupCopy | None = None
            facts: OriginalFacts | None = None
            status = _removal_state(removal, restored)
            if status == "already_restored":
                if item.kind != "album":
                    item.verdict = status
                    return
                incomplete_albums.add((removal.run_id, removal.album_unit_id))
            row: CopyRow | None = None
            if status is None:
                row = self._row_of(removal.path, include_unavailable=True)
                if row is None:
                    status = "no_inventory_record"
                else:
                    identity = _stat(removal.recovery_location)
                    if identity[0] != row.size_bytes or identity[1] != row.modified_time_ns:
                        status = "recovery_changed"
            if status in BACKUP_STATES and backups is not None:
                # 0.8.59: the removed file is not in managed recovery as recorded; a proven
                # backup copy at the same place in a mirror folder stands in for it.
                status, row, backup, facts = self._from_backup(
                    item,
                    removal,
                    status,
                    row,
                    backups,
                    prints,
                    # A whole album removed whole is judged from exact copies only.
                    originals=originals and item.kind != "album",
                    settings=settings,
                )
            removal.backup = backup
            if status is not None or row is None:
                status = status or "no_inventory_record"
                if item.kind == "album":
                    incomplete_albums.add((removal.run_id, removal.album_unit_id))
                states.append(status)
                continue
            # 0.8.59: a backup original's own facts (its length, bit rate and structure),
            # at the removed copy's path, where it would be restored.
            member = Member(row if facts is None else _stand_in_row(row, facts))
            if backup is not None:
                source = backup.path
                identity_now = (backup.size_bytes, backup.modified_time_ns)
            else:
                source = cast(str, removal.recovery_location)
                identity_now = (row.size_bytes, row.modified_time_ns)
            member.profile = store.current([(source, *identity_now)]).get(profile_key(source))
            sources[id(member)] = source
            if facts is not None:
                stand_ins[id(member)] = facts
            removed_members.append((removal, member))
        if incomplete_albums:
            removed_members = [
                (removal, member)
                for removal, member in removed_members
                if (removal.run_id, removal.album_unit_id) not in incomplete_albums
            ]
        if not removed_members:
            item.verdict = states[0] if states else "no_inventory_record"
            return
        if states:
            item.detail = {**item.detail, "removals_not_re_audited": dict(Counter(states))}
        # The copies kept then: current and unchanged. 0.8.36 part DQ: followed through a
        # rename since (the record's path history).
        kept_members: list[Member] = []
        current_paths: list[str] = []
        reached: dict[str, str] = {}
        record_ids: dict[str, set[int]] = defaultdict(set)
        recorded_stats: dict[str, set[tuple[int, int]]] = defaultdict(set)
        for copy in item.kept_for_removal.values():
            if copy.blocked:
                item.verdict = "kept_copy_missing"
                return
            if copy.record_id is not None:
                record_ids[copy.path].add(copy.record_id)
            if copy.identity is not None:
                recorded_stats[copy.path].add(copy.identity)
        for path in item.kept_paths:
            kept_row = self._row_of(path, include_unavailable=False)
            expected = record_ids.get(path)
            expected_stats = recorded_stats.get(path)
            if (
                kept_row is None
                or (expected and expected != {kept_row.record_id})
                or any(
                    not _same_identity(recorded, kept_row.size_bytes, kept_row.modified_time_ns)
                    for recorded in expected_stats or ()
                )
            ):
                item.verdict = "kept_copy_missing"
                return
            if _stat(kept_row.path) != [kept_row.size_bytes, kept_row.modified_time_ns]:
                item.verdict = "kept_copy_changed"
                return
            reached[path] = kept_row.path
            if albums.path_key(kept_row.path) in {albums.path_key(p) for p in current_paths}:
                continue
            current_paths.append(kept_row.path)
            kept_members.append(Member(kept_row))
        if not kept_members:
            item.verdict = "kept_copy_missing"
            return
        item.kept_for_removal = {
            operation: replace(copy, path=reached[copy.path])
            for operation, copy in item.kept_for_removal.items()
        }
        if [albums.path_key(path) for path in current_paths] != [
            albums.path_key(path) for path in item.kept_paths
        ]:
            item.detail = {**item.detail, "kept_then_recorded": list(item.kept_paths)}
            item.kept_paths = current_paths
        # 0.8.36 part DQ: the copies of removals restored since are compared, never removed.
        protected: list[Member] = []
        present = {albums.path_key(path) for path in current_paths}
        back_paths: list[str] = []
        for path in item.current_copies:
            back_row = self._current_row(path)
            if back_row is None or albums.path_key(back_row.path) in present:
                continue
            if _stat(back_row.path) != [back_row.size_bytes, back_row.modified_time_ns]:
                continue
            present.add(albums.path_key(back_row.path))
            back_paths.append(back_row.path)
            protected.append(Member(back_row))
        item.current_copies = back_paths
        members = [member for _removal, member in removed_members] + kept_members + protected
        tags = auditor.history.statuses([member.row for member in members])
        for member in members:
            member.tags = tags.get(member.row.record_id, member.tags)
            if id(member) in stand_ins:
                # 0.8.59: a backup original has its older tags, never reviewed.
                member.tags = TagInfo(status="none", reason="not_reviewed")
            auditor.copy_facts(
                member,
                lossless=_stand_in_lossless(auditor, member.row, sources[id(member)])
                if id(member) in stand_ins
                else None,
            )
        # 0.8.36 part DQ: the removed copy's integrity verdict as its removal recorded it (its
        # own record forgot it). 0.8.59: a backup original has its own, measured.
        for removal, member in removed_members:
            if id(member) in stand_ins:
                continue
            recorded = removal.recorded_integrity
            if recorded is not None and member.integrity == "not_checked":
                member.integrity = recorded
                member.integrity_source = "recorded_at_removal"
        item.members = members
        # 0.8.61: a past removal of which a copy holds a video track is left out (Files with a
        # video track in Duplicates = Leave out): never ranked, restored or removed again; the
        # removal stays as it is. A removed copy is read where it waits (recovery, a backup).
        # 0.8.62: under Include too when the copy is a Matroska or WebM video (a read-only row).
        videos = auditor.videos
        if videos.leaves_any_out and any(
            videos.is_video(member.row, at=sources.get(id(member))) for member in members
        ):
            item.verdict = VIDEO_TRACK_VERDICT
            item.reason = VERDICT_MESSAGES[VIDEO_TRACK_VERDICT]
            item.restore = []
            item.remove = []
            item.repairs = []
            return
        different: list[tuple[Removal, Member]] = []
        if item.kind != "album" and prints is not None:
            # 0.8.36 part DQ: each removal's proof compared again; a removed copy of another
            # recording is restored and both stay.
            different = self._check_proofs(item, removed_members, kept_members, prints, settings)
            if different:
                removed_members = [pair for pair in removed_members if pair not in different]
                if not removed_members:
                    self._different_only(item, different, repair)
                    return
        compared = [member for _removal, member in removed_members] + kept_members + protected
        if require_analysis and settings.quality.detailed:
            # 0.8.59: a removed copy is named where it is read (its recovery or backup copy).
            lacking = [
                sources.get(id(member), member.row.path)
                for member in compared
                if member.profile is None or member.profile.decoded is None
            ]
            if lacking:
                item.verdict = "needs_analysis"
                item.reason = f"{len(lacking)} copy(ies) without a decoded profile"
                item.detail = {**item.detail, "without_profile": lacking[:20]}
                self._with_different(item, different, repair)
                return
        if item.kind == "album":
            self._judge_album(item, removed_members, kept_members, auditor, settings, skip)
            self._plan_repairs(item, repair)
            return
        if stand_ins:
            # 0.8.59: equal audio of the same recording never brings a
            # backup original back, whatever the tie-break setting says.
            skip = {**skip, "tie_break_only": True}
        self._judge_track(item, removed_members, kept_members, compared, settings, skip)
        self._plan_repairs(item, repair)
        self._with_different(item, different, repair)

    def _from_backup(
        self,
        item: Item,
        removal: Removal,
        status: str,
        row: CopyRow | None,
        backups: BackupCopyFinder,
        prints: _Prints | None,
        *,
        originals: bool = False,
        settings: AuditSettings | None = None,
    ) -> tuple[str | None, CopyRow | None, BackupCopy | None, OriginalFacts | None]:
        """0.8.59: a removal whose copy is not in managed recovery as recorded: its proven
        backup copy (the state None, the record and the copy), else, with ``originals``, a
        backup original that plausibly is the removed file (and its facts), else why it cannot
        be re-audited."""

        if not removal.path or path_present(Path(removal.path)):
            return "target_occupied", row, None, None
        if row is None:
            row = self._row_of(removal.path, include_unavailable=True)
            if row is None:
                return "no_inventory_record", None, None, None
        record = row

        def removed_print() -> Sequence[int] | None:
            return None if prints is None else prints.identified_items(record.record_id)

        lookup = backups.find(
            removal.path,
            size_bytes=removal.size_bytes,
            sha256=removal.recovery_sha256,
            removed_print=removed_print,
        )
        found = dict(item.detail.get("backup_copies") or {})
        entry: dict[str, Any] = {"recovery_state": status, **lookup.document()}
        found[removal.operation_id] = entry
        item.detail = {**item.detail, "backup_copies": found}
        if lookup.copy is not None:
            return None, row, lookup.copy, None
        if not lookup.unproven:
            return status, row, None, None
        if not originals or prints is None or settings is None:
            return "backup_copy_unproven", row, None, None
        verdict, copy, facts, checks = self._stand_in(lookup, record, prints, settings)
        entry["original"] = checks
        _count(backups, f"originals_{checks.get('outcome')}")
        if copy is None:
            return verdict, row, None, None
        return None, row, copy, facts

    def _stand_in(
        self, lookup: BackupLookup, record: CopyRow, prints: _Prints, settings: AuditSettings
    ) -> tuple[str | None, BackupCopy | None, OriginalFacts | None, dict[str, Any]]:
        """0.8.59: the backup original of the first mirror folder that holds one, measured
        read-only, when it plausibly is the removed file: its length within the duplicate
        tolerance of the removed copy's and, where the removed copy's identification stored a
        fingerprint, a print of that recording (the verdict None, the copy and its facts); else
        why not (the verdict and the checks)."""

        present = lookup.first_present or {}
        path = str(present.get("path") or "")
        root = str(present.get("mirror_root") or "")
        checks: dict[str, Any] = {"path": path, "mirror_root": root}
        facts = measure_original(path, checks=prints.checks) if path else None
        if facts is None:
            checks["outcome"] = "unreadable"
            return "backup_copy_unproven", None, None, checks
        checks["facts"] = facts.document()
        removed_length = record.duration
        checks["removed_duration_seconds"] = removed_length
        checks["tolerance_seconds"] = settings.tolerance
        if (
            facts.duration is None
            or removed_length is None
            or abs(float(facts.duration) - float(removed_length)) > settings.tolerance
        ):
            checks["outcome"] = "length_differs"
            return "backup_original_mismatch", None, None, checks
        removed_print = prints.identified_items(record.record_id)
        checks["removed_fingerprint"] = removed_print is not None
        if removed_print is not None:
            measured = prints.measured_items(path)
            if measured is None:
                checks["outcome"] = "fingerprint_not_measured"
                return "backup_original_unchecked", None, None, checks
            agreement = print_agreement(removed_print, measured, other_mix=settings.other_mix)
            checks["fingerprint"] = agreement.document()
            if agreement.verdict != "same":
                checks["outcome"] = "fingerprint_differs"
                return "backup_original_mismatch", None, None, checks
        digest = prints.hash_file(path)
        if digest is None or identity_of(path) != (facts.size_bytes, facts.modified_time_ns):
            checks["outcome"] = "unreadable"
            return "backup_copy_unproven", None, None, checks
        checks["outcome"] = "judged"
        copy = BackupCopy(
            path=path,
            mirror_root=root,
            size_bytes=facts.size_bytes,
            modified_time_ns=facts.modified_time_ns,
            sha256=digest.casefold(),
            proof=ORIGINAL_PROOF,
        )
        return None, copy, facts, checks

    def _judge_track(
        self,
        item: Item,
        removed_members: Sequence[tuple[Removal, Member]],
        kept_members: Sequence[Member],
        members: list[Member],
        settings: AuditSettings,
        skip: Mapping[str, bool],
    ) -> None:
        """The removed copies of one recording against the copies kept for them."""

        ranked = _rank([member.facts() for member in members], settings)
        by_path = {entry.facts.path: entry for entry in ranked}
        for member in members:
            member.ranked = by_path[member.row.path]
        item.members.sort(
            key=lambda member: member.ranked.rank if member.ranked else len(ranked) + 1
        )
        winners = [removal for removal, member in removed_members if by_path[member.row.path].kept]
        if not winners:
            item.verdict = "kept"
            item.reason = rules.kept_because(ranked)
            return
        losing = [member for member in kept_members if not by_path[member.row.path].kept]
        if (
            skip["tie_break_only"]
            and losing
            and all(
                (by_path[member.row.path].decided_by or "path") in rules.TIE_BREAK_CRITERIA
                for member in losing
            )
        ):
            # 0.7.90 (part A): only a tie-break put the removed copy ahead: churn.
            item.verdict = "tie_break_only"
            item.reason = rules.kept_because(ranked)
            return
        if skip["truncated_frame_only"] and _truncated_frame_decides(
            members, [member for _removal, member in removed_members], settings
        ):
            # 0.7.90 (part A): with the truncated final frames repaired, the decision stands.
            item.verdict = "truncated_frame_only"
            item.reason = rules.kept_because(ranked)
            return
        if (doubt := _unproven_swap(members, losing, settings)) is not None:
            item.verdict = "kept"
            item.reason = doubt
            return
        item.restore = winners
        keep_both = not losing
        album_reason = ""
        if losing and settings.keep_whole_albums:
            index = AlbumIndex.for_rows(
                self._service.session_factory,
                [member.row for member in losing],
                min_tracks=settings.whole_album_min_tracks,
            )
            in_album = [member for member in losing if index.unit_of(member.row.path) is not None]
            # 0.8.36 part DQ: a removed copy that comes back into the same album folder takes
            # the album copy's place (the album stays whole): a swap, not both kept.
            winner_folders = {albums.folder_key(removal.path) for removal in winners}
            displaced = [
                member
                for member in in_album
                if albums.folder_key(member.row.path) in winner_folders
            ]
            if in_album and len(displaced) < len(in_album):
                keep_both = True
                item.keep_both_pattern = "whole_albums"
                unit = index.unit_of(in_album[0].row.path)
                album_reason = (
                    ""
                    if unit is None
                    else f" The copy kept then is part of the whole album {unit.label()}; a copy "
                    "in a whole album is never removed for a loose copy, so both stay."
                )
            elif displaced:
                album_reason = (
                    " The restored copy goes back into the same album folder and takes the "
                    "album copy's place; the album stays whole."
                )
        if keep_both:
            item.verdict = "restore_keep_both"
            item.remove = []
        else:
            item.verdict = "swap"
            item.remove = [member.row.path for member in losing]
        item.reason = rules.kept_because(ranked) + album_reason

    # -- 0.8.36 part DQ: proof checks and repairs ---------------------------------------------

    def _check_proofs(
        self,
        item: Item,
        removed_members: Sequence[tuple[Removal, Member]],
        kept_members: Sequence[Member],
        prints: _Prints,
        settings: AuditSettings,
    ) -> list[tuple[Removal, Member]]:
        """Each removal's fingerprints against the copy it was removed for; the removals whose
        fingerprints show another recording (or the same take in another mix)."""

        kept_by_key = {albums.path_key(member.row.path): member for member in kept_members}
        different: list[tuple[Removal, Member]] = []
        for removal, member in removed_members:
            copy = item.kept_for_removal.get(removal.operation_id)
            path = copy.path if copy is not None else removal.kept_path or ""
            kept = kept_by_key.get(albums.path_key(path)) or kept_members[0]
            check = prints.check(removal, member, kept, settings)
            item.proof_checks[removal.operation_id] = check
            if check["verdict"] in {"different", "other_mix"}:
                different.append((removal, member))
        return different

    def _different_only(
        self, item: Item, different: Sequence[tuple[Removal, Member]], repair: bool
    ) -> None:
        item.verdict = "different_recording"
        item.restore = [removal for removal, _member in different]
        item.remove = []
        item.reason = _different_reason(item, different)
        self._plan_repairs(item, repair)

    def _with_different(
        self, item: Item, different: Sequence[tuple[Removal, Member]], repair: bool
    ) -> None:
        """The removed copies of another recording come back whatever the swap decided."""

        if not different:
            return
        if item.verdict not in ACTIONABLE:
            self._different_only(item, different, repair)
            return
        item.restore = [*item.restore, *(removal for removal, _member in different)]
        item.detail = {
            **item.detail,
            "different_recordings": [removal.path for removal, _member in different],
        }
        item.reason = f"{item.reason} {_different_reason(item, different)}".strip()
        self._plan_repairs(item, repair)

    @staticmethod
    def _plan_repairs(item: Item, repair: bool) -> None:
        """The restored copies with a repairable finding, repaired with the swap
        (``duplicate_copies_repair_kept_copies`` = ``repair``)."""

        item.repairs = []
        if not repair or item.verdict not in ACTIONABLE:
            return
        by_key = {albums.path_key(member.row.path): member for member in item.members}
        for removal in item.restore:
            member = by_key.get(albums.path_key(removal.path))
            if member is None or member.integrity != "repairable":
                continue
            ranked = member.ranked
            item.repairs.append(
                {
                    "path": removal.path,
                    "finding": "a truncated final frame or a wrong duration header",
                    "why": None if ranked is None else ranked.repair,
                    "integrity_source": member.integrity_source,
                }
            )

    def _judge_album(
        self,
        item: Item,
        removed_members: Sequence[tuple[Removal, Member]],
        kept_members: Sequence[Member],
        auditor: DuplicateCopiesAuditor,
        settings: AuditSettings,
        skip: Mapping[str, bool] | None = None,
    ) -> None:
        """A whole album removed whole against the album kept then (both ranked as albums).

        0.7.90 (part A): an album that ranks first only by a tie-break, or only because the album
        kept then has truncated final frames (counted as repaired), is left as it is."""

        skip = _DEFAULT_SKIP if skip is None else skip

        index = AlbumIndex.for_rows(
            self._service.session_factory,
            [member.row for member in kept_members],
            min_tracks=settings.whole_album_min_tracks,
        )
        kept_unit_ids = {
            found.unit_id
            for member in kept_members
            if (found := index.unit_of(member.row.path)) is not None
        }
        if len(kept_unit_ids) != 1 or any(
            index.unit_of(member.row.path) is None for member in kept_members
        ):
            item.verdict = "kept"
            item.reason = "The tracks kept then do not belong to one current whole album."
            return
        kept_unit = index.units[next(iter(kept_unit_ids))]
        facts_by_key: dict[str, rules.CopyFacts] = {}
        kept_rows = index.rows_of(kept_unit.unit_id)
        tags = auditor.history.statuses(kept_rows)
        extra_members: list[Member] = []
        known = {albums.path_key(candidate.row.path): candidate for candidate in kept_members}
        for row in kept_rows:
            found_member = known.get(albums.path_key(row.path))
            if found_member is None:
                found_member = Member(row)
                found_member.tags = tags.get(row.record_id, found_member.tags)
                auditor.copy_facts(found_member)
                extra_members.append(found_member)
            facts_by_key[albums.path_key(row.path)] = found_member.facts()
        common = {
            "order": settings.quality_order,
            "priority": settings.location_priority,
            "prefer_fitting_folders": settings.prefer_fitting_folders,
            "quality": settings.quality,
        }
        # Keep the tracks of each original removal separate. The common survivor is compared
        # with each complete album, without combining releases or reconstituting a partial one.
        historical: dict[tuple[str, str | None], list[tuple[Removal, Member]]] = defaultdict(list)
        for removal, member in removed_members:
            historical[removal.run_id, removal.album_unit_id].append((removal, member))
        candidates: dict[str, tuple[albums.AlbumFacts, list[tuple[Removal, Member]]]] = {}
        for members in sorted(
            historical.values(), key=lambda batch: max(removal.sequence for removal, _ in batch)
        ):
            units = albums.whole_album_units(
                (album_track(member.row) for _, member in members),
                min_tracks=settings.whole_album_min_tracks,
            )
            if len(units) != 1:
                continue
            unit = units[0]
            removed_by_key = {
                albums.path_key(member.row.path): member.facts() for _, member in members
            }
            if unit.unit_id == kept_unit.unit_id or set(unit.positions) != removed_by_key.keys():
                continue
            facts = albums.AlbumFacts(
                unit=unit,
                copies=albums.best_copies(unit, removed_by_key, **common),  # type: ignore[arg-type]
            )
            candidates[unit.unit_id] = facts, members
        if not candidates:
            item.verdict = "kept"
            item.reason = "The removed tracks no longer form a whole album; nothing to compare."
            return
        kept_facts = albums.AlbumFacts(
            unit=kept_unit,
            copies=albums.best_copies(kept_unit, facts_by_key, **common),  # type: ignore[arg-type]
        )
        ranking = albums.rank_albums(
            [kept_facts, *(pair[0] for pair in candidates.values())],
            **common,  # type: ignore[arg-type]
        )
        selected = next(unit for unit in ranking.order if unit != kept_unit.unit_id)
        removed_facts, winning_members = candidates[selected]
        removed_unit = removed_facts.unit
        units_by_id = {kept_unit.unit_id: kept_unit, removed_unit.unit_id: removed_unit}
        facts_by_key.update(
            (albums.path_key(member.row.path), member.facts()) for _, member in winning_members
        )
        removed_lossless = _album_lossless(removed_facts)
        kept_lossless = _album_lossless(kept_facts)
        item.detail = {
            **item.detail,
            "removed_album": removed_unit.document(),
            "kept_album": kept_unit.document(),
            "ranking": [
                {"unit_id": unit, **dict(ranking.summaries.get(unit, {}))} for unit in ranking.order
            ],
        }
        item.album_files = sorted(
            {*(row.path for row in kept_rows), *(member.row.path for _, member in winning_members)},
            key=str.casefold,
        )
        historical_paths = {albums.path_key(member.row.path) for _, member in removed_members}
        item.members = [
            *(member for _, member in winning_members),
            *(
                member
                for member in item.members
                if albums.path_key(member.row.path) not in historical_paths
            ),
        ]
        if ranking.order[0] != removed_unit.unit_id:
            item.verdict = "kept"
            item.reason = albums.unit_sentence(
                albums.UnitDecision(
                    kept_unit.unit_id,
                    "kept_best",
                    rank=1,
                    decided_by=ranking.deciding(kept_unit.unit_id, removed_unit.unit_id),
                ),
                units_by_id,
                ranking,
            )
            return
        deciding = ranking.deciding(removed_unit.unit_id, kept_unit.unit_id)
        criterion = albums.album_criterion_label(deciding)
        if skip["tie_break_only"] and (deciding or "path") in rules.TIE_BREAK_CRITERIA:
            item.verdict = "tie_break_only"
            item.reason = (
                f"The whole album {removed_unit.label()} removed then ranks first only by "
                f"{criterion}; every quality factor ties, so the removal stands."
            )
            return
        if skip["truncated_frame_only"] and any(
            facts.integrity == "repairable" for facts in facts_by_key.values()
        ):
            repaired = {key: _repaired(facts) for key, facts in facts_by_key.items()}
            again = albums.rank_albums(
                [
                    albums.AlbumFacts(
                        unit=unit,
                        copies=albums.best_copies(unit, repaired, **common),  # type: ignore[arg-type]
                    )
                    for unit in (removed_unit, kept_unit)
                ],
                **common,  # type: ignore[arg-type]
            )
            if again.order[0] != removed_unit.unit_id:
                item.verdict = "truncated_frame_only"
                item.reason = (
                    f"The whole album {removed_unit.label()} removed then ranks first only "
                    "because tracks of the album kept then have a truncated final frame, which "
                    "the tool repairs on its next write; the removal stands."
                )
                return
        item.restore = [removal for removal, _member in winning_members]
        if settings.keep_per_format_class and removed_lossless != kept_lossless:
            item.verdict = "restore_keep_both"
            item.remove = []
            item.reason = (
                f"The whole album {removed_unit.label()} removed then now ranks first (it has "
                f"{criterion}). The albums are of different format classes. "
                f"Your {rules.FORMAT_CLASS_SETTING} setting keeps both albums whole."
            )
            return
        paired = {
            albums.path_key(copy.path)
            for removal in item.restore
            if (copy := item.kept_for_removal.get(removal.operation_id)) is not None
        }
        if any(albums.path_key(path) not in paired for path in kept_unit.paths):
            item.verdict = "restore_keep_both"
            item.keep_both_pattern = "whole_albums"
            item.reason = (
                f"The restored album ranks first (it has {criterion}). The current album has "
                "tracks without a replacement in the restore, so both albums stay whole."
            )
            item.members.extend(extra_members)
            return
        current = {albums.path_key(member.row.path): member for member in kept_members}
        pairs = [
            (member, current.get(albums.path_key(item.kept_for_removal[removal.operation_id].path)))
            for removal, member in winning_members
            if removal.operation_id in item.kept_for_removal
        ]
        for back, now in pairs:
            code = None if now is None else unproven_replacement(back, now, settings)
            if code is not None:
                item.verdict = "kept"
                item.restore = []
                item.reason = _UNPROVEN_SWAPS[code]
                return
        item.verdict = "album_swap"
        item.remove = list(kept_unit.paths)
        item.reason = (
            f"The whole album {removed_unit.label()} in {removed_unit.folder} removed then now "
            f"ranks first (it has {criterion}) over {kept_unit.label()} in {kept_unit.folder}: "
            "it is restored, and the album kept then is removed whole when every one of its "
            "tracks has a proven copy in it."
        )
        item.members = [*item.members, *extra_members]

    # -- preview and execute ----------------------------------------------------------------

    def _playlist_plan(
        self, items: Sequence[Item], choice: PlaylistRemovalChoice | None
    ) -> PlaylistRemovalPlan:
        settings = self._service._settings()
        if any(removal.restores_playlists for item in items for removal in item.restore):
            raise ValueError(
                "An earlier removal changed a local playlist. In Activity, review its playlist "
                "Undo separately. Then review the remaining copies in Duplicates."
            )
        sources = {path for item in items for path in item.remove}
        destinations = {
            path: removal_destination(Path(path), settings.local_removal_destination)
            for path in sorted(sources)
        }
        successors: dict[str, Path] = {}
        recovery_sources: dict[Path, Path] = {}
        if settings.playlist_files_follow_changes and choice != "leave_playlists":
            for item in items:
                for removed in item.remove:
                    target = _swap_playlist_target(
                        item,
                        removed,
                        settings.duplicate_copies_playlist_target,
                    )
                    if target is not None:
                        path, evidence = target
                        successors[removed] = path
                        recovery_sources[path] = evidence
        plan = preview_playlist_removal(
            self._service.session_factory,
            destinations,
            enabled=settings.playlist_files_follow_changes,
            choice=choice,
            successors=successors,
            successor_evidence_paths=recovery_sources,
        )
        if choice != "leave_playlists" and any(
            entry.after is None for edit in plan.edits for entry in edit.entries
        ):
            raise ValueError("A playlist entry has no exact retained copy in the reviewed swap.")
        plan.require_recovery_root(
            Path(settings.backup_directory).expanduser().resolve(strict=False)
            if settings.backup_directory
            else None
        )
        return plan

    def _approved_keys(self) -> list[str]:
        """0.8.36 part DQ: the keys of the approved proposals (oldest first)."""

        proposals, _total = SwapProposalStore(self._service.session_factory).listing(
            states=["approved"], limit=MAX_EXECUTE_ITEMS
        )
        return [proposal.key for proposal in proposals]

    def preview(
        self,
        *,
        run_ids: Sequence[str] | None = None,
        group_keys: Sequence[str] | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        require_analysis: bool = True,
        approved: bool = False,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """0.8.36 part DQ: ``approved`` previews the approved proposals (at most
        ``MAX_EXECUTE_ITEMS``) as their ``group_keys``, the plan an execute carries out.

        0.8.61: ``progress`` and ``is_cancelled`` cover reading past renames and cover writes
        (Stop raises ``ReauditStopped``; nothing is written)."""

        started = time.monotonic()
        named_approvals = None
        if approved and group_keys is not None:
            named_approvals = SwapProposalStore(self._service.session_factory).get_many(group_keys)
            if not group_keys or any(
                key not in named_approvals or named_approvals[key].state != "approved"
                for key in group_keys
            ):
                raise ValueError("Every named swap must be approved in Past removals to review.")
        elif approved:
            group_keys = self._approved_keys()
            if not group_keys:
                raise ValueError(
                    "No swap proposal is approved. Open Past removals to review and approve "
                    "the swaps you want to carry out."
                )
        plan = self._plan(
            run_ids=run_ids,
            group_keys=group_keys,
            limit=limit,
            offset=offset,
            require_analysis=require_analysis,
            missing_keys="omit" if approved and named_approvals is None else "refuse",
            progress=progress,
            is_cancelled=is_cancelled,
        )
        settings = cast(AuditSettings, plan["settings"])
        items = cast(list[Item], plan["items"])
        actionable = cast(list[Item], plan["actionable"])
        if named_approvals is not None and (
            len(actionable) != len(named_approvals)
            or any(
                named_approvals[item.key].authority_digest != plan_digest(item.authority())
                for item in actionable
            )
        ):
            raise ValueError("A named swap changed. Find swaps and approve the updated proposal.")
        # 0.8.60: previewing every approved proposal, the ones whose plan changed since they were
        # approved are named: execute carries out only unchanged ones. When none is unchanged
        # there is nothing to confirm (on 2026-11-27 such a preview offered an execute that was
        # refused every time). The preview, its playlist effects and its confirmation cover
        # exactly the unchanged approved swaps, as execute does: a swap left out can neither
        # ask for a playlist choice nor change the confirmation.
        approval_changed: list[str] = []
        not_included: list[dict[str, Any]] = []
        listed = [
            item for item in items if item.verdict in ACTIONABLE or item.verdict == "needs_analysis"
        ]
        confirmation_base = plan["confirmation_id"]
        if approved and named_approvals is None:
            found = SwapProposalStore(self._service.session_factory).get_many(group_keys or ())
            actionable, _left = _unchanged_approvals(actionable, found)
            carried = {item.key for item in actionable}
            current = {item.key: item for item in items}
            for key in group_keys or ():
                if key in carried or (proposal := found.get(key)) is None:
                    continue
                approval_changed.append(key)
                summary = proposal.summary()
                now = current.get(key)
                not_included.append(
                    {
                        "key": key,
                        "verdict": None if now is None else now.verdict,
                        "keep": summary.get("keep") or [],
                        "recycle": summary.get("recycle") or [],
                        "note": APPROVAL_CHANGED_NOTE,
                    }
                )
            listed = list(actionable)
            group_keys = [item.key for item in actionable]
            confirmation_base = _carried_confirmation(plan, actionable)
        next_offset = offset + len(items)
        playlists = self._playlist_plan(actionable, playlist_removal_choice)
        leaving = self._proposals_leaving(actionable)
        confirmation = _playlist_confirmation(confirmation_base, playlists, leaving)
        return {
            "read_only": True,
            "confirmation_id": confirmation,
            "preview_id": confirmation,
            "run_ids": plan["runs"],
            "groups_total": plan["total"],
            "groups_compared": len(items),
            "offset": offset,
            "limit": limit,
            "next_offset": None
            if group_keys is not None or next_offset >= plan["total"]
            else next_offset,
            "by_verdict": plan["by_verdict"],
            "verdict_messages": dict(VERDICT_MESSAGES),
            "actionable_count": len(actionable),
            "files_restored": sum(len(item.restore) for item in actionable),
            # 0.8.59: how many of them come from backup copies, and what the mirror folders held.
            "files_from_backup_copies": sum(
                1 for item in actionable for removal in item.restore if removal.backup is not None
            ),
            "files_from_backup_originals": sum(
                1
                for item in actionable
                for removal in item.restore
                if removal.backup is not None and removal.backup.original
            ),
            "backup_copies": plan["backup_copies"],
            "files_removed": sum(len(item.remove) for item in actionable),
            "proposals_removed": len(leaving),
            "items": [item.document(settings.location_priority) for item in listed],
            "not_listed": {
                verdict: count
                for verdict, count in plan["by_verdict"].items()
                if verdict not in ACTIONABLE and verdict != "needs_analysis"
            },
            "settings": settings.document(),
            # 0.7.90 (part A): the swaps left as they are, and the settings that skip them.
            "skipped": {verdict: plan["by_verdict"].get(verdict, 0) for verdict in sorted(SKIPPED)},
            "skip_settings": {
                "duplicate_reaudit_skip_tie_break_swaps": plan["skip"]["tie_break_only"],
                "duplicate_reaudit_skip_truncated_frame_only": plan["skip"]["truncated_frame_only"],
            },
            "require_analysis": require_analysis,
            # 0.8.36 part DQ: the approved proposals previewed (their keys are the group_keys
            # an execute names), the fingerprints the proof checks compared, the execute mode.
            "approved": approved,
            # 0.8.60: approved proposals whose plan changed since approval (left out by execute);
            # 0.8.61: each with the copies it was approved with and the plain note
            # (``not_included``).
            "approval_changed": approval_changed,
            "not_included": not_included,
            **playlists.document(confirmation),
            "group_keys": None if group_keys is None else list(group_keys),
            "unknown_keys": plan["unknown_keys"],
            "proof_prints": plan["prints"],
            "files_repaired": sum(len(item.repairs) for item in actionable),
            "execute_mode": self._execute_mode(),
            "undo": {"note": UNDO_NOTE},
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "next_step": (
                (
                    "Confirm this preview to carry out these approved swaps."
                    if approved
                    else "Find swaps, then review and approve the proposals you want to carry out."
                    if self._execute_mode() == "approved_proposals"
                    else "Confirm this preview with the same selection and analysis requirement."
                )
                if confirmation
                else None
            ),
        }

    def _execute_mode(self) -> str:
        return str(
            getattr(self._service._settings(), "duplicate_reaudit_execute", "approved_proposals")
        )

    # -- 0.8.36 part DQ: the reviewed list ------------------------------------------------------

    def propose(
        self,
        *,
        run_ids: Sequence[str] | None = None,
        require_analysis: bool = True,
        measure_prints: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Re-audit every past removal (of ``run_ids``, else all) page by page and record each
        actionable item as a swap proposal (database only; no file changes). A full propose (no
        ``run_ids``, not stopped) marks the proposed or approved proposals it no longer finds
        actionable ``stale``."""

        started = time.monotonic()
        runs = [_hex32(value, "run_ids") for value in (run_ids or [])]
        removals, restored = self._removals()
        settings = AuditSettings.from_user_settings(self._service._settings())
        chain_stop: str | None = None
        try:
            scoped_items = self._items(
                removals,
                keep_whole_albums=settings.keep_whole_albums,
                run_ids=runs,
                restored=restored,
                progress=progress,
                is_cancelled=is_cancelled,
            )
        except ReauditStopped:
            # 0.8.61: stopped while reading past renames: nothing is recorded or marked stale.
            scoped_items, chain_stop = [], "cancelled"
        loaded = (scoped_items, restored)
        total = len(scoped_items)
        store = SwapProposalStore(self._service.session_factory)
        recorded: Counter[str] = Counter()
        by_verdict: Counter[str] = Counter()
        actionable_keys: set[str] = set()
        prints: Counter[str] = Counter()
        backups: Counter[str] = Counter()
        backup_document: dict[str, Any] = {}
        stop_reason: str | None = chain_stop
        for offset in range(0, total, MAX_LIMIT):
            if is_cancelled is not None and is_cancelled():
                stop_reason = "cancelled"
                break
            plan = self._plan(
                run_ids=runs,
                group_keys=None,
                limit=MAX_LIMIT,
                offset=offset,
                require_analysis=require_analysis,
                measure_prints=measure_prints,
                loaded=loaded,
            )
            priority = cast(AuditSettings, plan["settings"]).location_priority
            items = cast(list[Item], plan["actionable"])
            recorded.update(
                store.record(
                    [
                        ProposedItem(
                            key=item.key,
                            verdict=item.verdict,
                            authority_digest=plan_digest(item.authority()),
                            document=item.document(priority),
                        )
                        for item in items
                    ]
                )
            )
            actionable_keys.update(item.key for item in items)
            by_verdict.update(plan["by_verdict"])
            prints.update(
                {
                    key: value
                    for key, value in plan["prints"].items()
                    if isinstance(value, int) and not isinstance(value, bool)
                }
            )
            backup_document = dict(plan["backup_copies"])
            backups.update(
                {
                    key: value
                    for key, value in backup_document.items()
                    if isinstance(value, int) and not isinstance(value, bool)
                }
            )
            del items, plan
            if progress is not None:
                progress(min(offset + MAX_LIMIT, total), total, "past removals re-audited")
        stale = 0
        if stop_reason is None and not runs:
            stale = store.mark_stale(store.active_keys() - actionable_keys)
        return {
            "run_ids": runs,
            "groups_total": total,
            "by_verdict": dict(sorted(by_verdict.items())),
            "actionable": len(actionable_keys),
            "recorded": dict(recorded),
            "marked_stale": stale,
            "proposals": store.counts(),
            "proof_prints": dict(sorted(prints.items())),
            # 0.8.59: the backup copies looked at (proven, unproven, absent).
            "backup_copies": {
                **{key: value for key, value in backup_document.items() if key in _BACKUP_KEYS},
                **dict(sorted(backups.items())),
            },
            "require_analysis": require_analysis,
            "stop_reason": stop_reason,
            "status": "stopped" if stop_reason else "completed",
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "next_step": (
                "Open Past removals to review to approve or reject each swap. Preview the approved "
                "swaps, then confirm the preview to carry them out."
            ),
        }

    def proposals(
        self,
        *,
        states: Sequence[str] | None = None,
        verdicts: Sequence[str] | None = None,
        pattern: str | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> dict[str, Any]:
        """The reviewed list: proposals of these states and verdicts, with their kept and
        recycled copies and their quality (read-only)."""

        if not 1 <= limit <= MAX_LIMIT or offset < 0:
            raise ValueError(f"A page of proposals holds 1-{MAX_LIMIT:,} entries.")
        for value in states or ():
            if value not in PROPOSAL_STATES:
                raise ValueError(f"Unknown state {value!r}; states: {', '.join(PROPOSAL_STATES)}.")
        for value in verdicts or ():
            if value not in ACTIONABLE:
                raise ValueError("Choose an outcome supported by Past removals to review.")
        if pattern is not None and pattern not in {item.id for item in PAST_PATTERNS}:
            raise ValueError(f"Unknown pattern for past removals: {pattern!r}.")
        store = SwapProposalStore(self._service.session_factory)
        rows, total = store.listing(
            states=states, verdicts=verdicts, pattern=pattern, limit=limit, offset=offset
        )
        return {
            "read_only": True,
            "total": total,
            "offset": offset,
            "limit": limit,
            "next_offset": None if offset + len(rows) >= total else offset + len(rows),
            "counts": store.counts(),
            "proposals": [row.summary() for row in rows],
            "pattern_counts": store.pattern_counts(states=states, verdicts=verdicts),
            "verdict_messages": {
                verdict: VERDICT_MESSAGES[verdict] for verdict in sorted(ACTIONABLE)
            },
            "execute_mode": self._execute_mode(),
        }

    def decide(
        self, *, keys: Sequence[str], decision: str, note: str | None = None
    ) -> dict[str, Any]:
        """Approve, reject or reopen proposals (database only; nothing is written to a file)."""

        cleaned = [str(key).strip() for key in keys if str(key).strip()]
        if not 1 <= len(cleaned) <= MAX_LIMIT:
            raise ValueError(f"Decide 1-{MAX_LIMIT:,} proposals at a time.")
        store = SwapProposalStore(self._service.session_factory)
        results = store.decide(cleaned, decision, note=note)
        outcomes = Counter(str(result["outcome"]) for result in results.values())
        return {
            "decision": decision,
            "results": results,
            "decided": outcomes.get("decided", 0),
            "refused": {key: value for key, value in outcomes.items() if key != "decided"},
            "counts": store.counts(),
            "next_step": (
                "Preview the approved swaps, then confirm the preview to carry them out."
                if decision == "approve" and outcomes.get("decided")
                else None
            ),
        }

    def execute(
        self,
        *,
        confirmation_id: str,
        run_ids: Sequence[str] | None = None,
        group_keys: Sequence[str] | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        require_analysis: bool = True,
        synchronize_plex: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        approved: bool = False,
        confirm_review: bool = False,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            return self._execute(
                confirmation_id=confirmation_id,
                run_ids=run_ids,
                group_keys=group_keys,
                limit=limit,
                offset=offset,
                require_analysis=require_analysis,
                synchronize_plex=synchronize_plex,
                is_cancelled=is_cancelled,
                progress=progress,
                approved=approved,
                confirm_review=confirm_review,
                playlist_removal_choice=playlist_removal_choice,
                playlist_exception_confirmation_id=playlist_exception_confirmation_id,
            )
        finally:
            # 0.8.61: an execute writes files and journals: the next re-audit reads them again.
            drop_chain_cache(self._service.session_factory)

    def _execute(
        self,
        *,
        confirmation_id: str,
        run_ids: Sequence[str] | None,
        group_keys: Sequence[str] | None,
        limit: int,
        offset: int,
        require_analysis: bool,
        synchronize_plex: bool,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
        approved: bool,
        confirm_review: bool,
        playlist_removal_choice: PlaylistRemovalChoice | None,
        playlist_exception_confirmation_id: str | None,
    ) -> dict[str, Any]:
        started = time.monotonic()
        mode = self._execute_mode()
        require_approval = approved or confirm_review or mode == "approved_proposals"
        if confirm_review:
            settings_now = self._service._settings()
            if not settings_now.duplicate_reaudit_confirm_review:
                raise ValueError("Confirm reviewed swaps in one step is off in Settings.")
            if (
                settings_now.local_removal_destination != "managed_recovery"
                and playlist_removal_choice != "use_recovery"
            ):
                raise ValueError("Choose the recovery folder for local removals before confirming.")
            if not group_keys or len(set(group_keys)) != len(group_keys):
                raise ValueError("Name each reviewed swap in the confirmed preview once.")
        if approved and group_keys is None:
            group_keys = self._approved_keys()
        if require_approval and group_keys is None:
            raise ValueError(
                "Your Duplicate re-audit: swaps setting requires approval. Approve the swaps, "
                "then select those proposals or choose all approved swaps."
            )
        try:
            plan = self._plan(
                run_ids=run_ids,
                group_keys=group_keys,
                limit=limit,
                offset=offset,
                require_analysis=require_analysis,
                missing_keys="omit" if require_approval else "refuse",
                progress=progress,
                is_cancelled=is_cancelled,
            )
        except ReauditStopped:
            # 0.8.61: stopped while reading past renames, before any change.
            return {
                "status": "stopped",
                "stop_reason": "cancelled",
                "items": [],
                "item_count": 0,
                "files_restored": 0,
                "files_removed": 0,
                "files_repaired": 0,
                "restore_failed": 0,
                "not_approved": [],
                "execute_mode": mode,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        if plan["confirmation_id"] is None:
            raise ValueError("Nothing to re-audit: no removed copy now wins; no file changed.")
        actionable = cast(list[Item], plan["actionable"])
        # 0.8.36 part DQ: only approved proposals whose plan is unchanged are carried out.
        # 0.8.61: they are chosen first, so the playlist effects and the confirmation cover
        # exactly them (the preview of every approved swap binds the same set).
        proposals = SwapProposalStore(self._service.session_factory)
        not_approved: list[dict[str, Any]] = []
        confirmation_base = plan["confirmation_id"]
        if require_approval and not confirm_review:
            actionable, not_approved = _unchanged_approvals(
                actionable, proposals.get_many(item.key for item in actionable)
            )
            if not actionable:
                raise ValueError(
                    "None of these swaps is an approved proposal for the current plan. "
                    "Find swaps again and approve the updated proposals. No file changed."
                )
            confirmation_base = _carried_confirmation(plan, actionable)
        playlists = self._playlist_plan(actionable, playlist_removal_choice)
        if playlists.choice_required:
            raise ValueError("Choose how to handle the affected playlists and preview again.")
        leaving = self._proposals_leaving(actionable)
        if _playlist_confirmation(confirmation_base, playlists, leaving) != confirmation_id:
            raise ValueError(
                "The past removals, their copies, the profiles or the settings changed since the "
                "preview; nothing was restored or removed. Preview again."
            )
        playlists.require_playlist_exceptions(confirmation_id, playlist_exception_confirmation_id)
        if len(actionable) > MAX_EXECUTE_ITEMS:
            raise ValueError(
                f"A re-audit execute takes at most {MAX_EXECUTE_ITEMS} groups; name them with "
                "group_keys (or a smaller limit)."
            )
        planned_files = {
            normalize_path(Path(path))
            for item in actionable
            for path in [
                *(removal.path for removal in item.restore),
                *item.kept_paths,
                *item.remove,
                *item.album_files,
            ]
        }
        if len(planned_files) > MAX_EXECUTE_FILES:
            raise ValueError(
                f"A re-audit execute names at most {MAX_EXECUTE_FILES:,} files; name fewer "
                "groups with group_keys."
            )
        if confirm_review:
            if set(group_keys or ()) != {item.key for item in actionable}:
                raise ValueError("A selected swap changed since the preview. Preview again.")
            proposals.confirm_exact(
                {item.key: plan_digest(item.authority()) for item in actionable}
            )
        run_id = uuid4().hex
        store = AudioQualityStore(self._service.session_factory)
        outcomes: list[dict[str, Any]] = []
        removal_paths: list[str] = []
        original_paths: list[str] = []
        removal_items: list[Item] = []
        original_items: list[Item] = []
        approved_retirements: set[str] = set()
        total = sum(len(item.restore) for item in actionable)
        done = 0
        stop_reason: str | None = None
        rescan: list[str] = []
        # 0.8.62: a Pause or a Cancel ends the batch at the next swap; every swap already
        # started is finished below (fingerprinted, its replaced copies removed and repaired),
        # so no swap is left with both copies in the Library. The swaps not started stay as they
        # were (approved or waiting) for a Continue or a later preview.
        for item in actionable:
            if is_cancelled is not None and is_cancelled():
                stop_reason = "cancelled"
                break
            restored: list[dict[str, Any]] = []
            failed: list[dict[str, Any]] = []
            for removal in item.restore:
                if removal.backup is not None:
                    # 0.8.59: copied from its proven backup copy (never moved or changed).
                    self._restore_backup(removal, run_id, store, restored, failed, rescan)
                    done += 1
                    if progress is not None:
                        progress(done, total, removal.path)
                    continue
                if removal.recovery_path:
                    # The restored file has the recovery copy's bytes, size and time.
                    store.copy(removal.recovery_path, removal.path)
                try:
                    result = self._service.restore_duplicate(removal.operation_id, _plex_run=None)
                except Exception as exc:
                    failed.append(
                        {
                            "operation_id": removal.operation_id,
                            "path": removal.path,
                            "message": str(exc) or type(exc).__name__,
                        }
                    )
                else:
                    restored.append(
                        {
                            "operation_id": removal.operation_id,
                            "path": removal.path,
                            "restore_operation_id": result.get("operation_id"),
                            "source": "managed_recovery",
                            **restore_notice(result),
                        }
                    )
                done += 1
                if progress is not None:
                    progress(done, total, removal.path)
            outcome: dict[str, Any] = {
                "key": item.key,
                "verdict": item.verdict,
                "restored": restored,
                "restore_failed": failed,
                "removal": None,
            }
            if restored and item.verdict in {"swap", "album_swap"} and not failed:
                approved_retirements.update(normalize_path(Path(path)) for path in item.remove)
                (original_items if item.from_originals else removal_items).append(item)
                # 0.8.59: a swap that restores a backup original carries no reviewed tags onto
                # it (its tags are researched after the restore): its own removal, carry off.
                (original_paths if item.from_originals else removal_paths).extend(
                    [
                        *(entry["path"] for entry in restored),
                        *item.kept_paths,
                        *item.remove,
                        *item.album_files,
                    ]
                )
            outcomes.append(outcome)
        fingerprinted = 0
        # 0.8.59: a copy restored from a backup copy proven by its fingerprint (no SHA-256 was
        # recorded) is read into the Library again (its tags are the backup copy's).
        if rescan:
            try:
                self._service.scan(selected_files=[Path(path) for path in rescan], after_write=True)
            except Exception:  # the removal refuses a copy its record does not match yet
                _LOGGER.warning("Rescanning %d copies restored from backups failed", len(rescan))
        # 0.8.36 part DQ: every restored copy is fingerprinted again (its removal reset the
        # record's print; the removal's proof and the next re-audit compare it).
        restored_paths = [
            str(entry["path"])
            for outcome, item in zip(outcomes, actionable, strict=False)
            for entry in outcome["restored"]
        ]
        if restored_paths:
            fingerprinted = self._fingerprint(restored_paths)
        removal_result: dict[str, Any] | None = None
        if removal_paths or original_paths:
            if {albums.path_key(path) for path in removal_paths} & {
                albums.path_key(path) for path in original_paths
            }:
                # Swaps that share a copy are removed together, without the carry.
                original_paths, removal_paths = [*original_paths, *removal_paths], []
                original_items, removal_items = [*original_items, *removal_items], []
            two_parts = bool(removal_paths) and bool(original_paths)
            parts: list[dict[str, Any]] = []
            for paths, part_items, carry in (
                (removal_paths, removal_items, True),
                (original_paths, original_items, False),
            ):
                if not paths:
                    continue
                part_playlists = playlists
                if two_parts:
                    # 0.8.60: each part's removal checks the local playlist edits of its own
                    # swaps (one part: the whole plan the preview bound), planned after the
                    # restores and the part before it. A part whose plan is refused keeps
                    # both copies, as a refused removal does.
                    try:
                        part_playlists = self._playlist_plan(part_items, playlist_removal_choice)
                    except ValueError as exc:
                        parts.append({"status": "refused", "message": f"{exc} Both copies stay."})
                        continue
                parts.append(
                    self._remove(
                        paths,
                        run_id=run_id,
                        synchronize_plex=synchronize_plex,
                        playlists=part_playlists,
                        approved_retirements=approved_retirements,
                        carry=carry,
                    )
                )
            removal_result = parts[0] if len(parts) == 1 else _joined_removals(parts)
            removed = {
                normalize_path(Path(str(entry.get("path"))))
                for group in removal_result.get("groups") or []
                for entry in group.get("removed") or []
            }
            for outcome, item in zip(outcomes, actionable, strict=False):
                if item.verdict in {"swap", "album_swap"}:
                    outcome["removal"] = {
                        "removed": [
                            path for path in item.remove if normalize_path(Path(path)) in removed
                        ],
                        "kept": [
                            path
                            for path in item.remove
                            if normalize_path(Path(path)) not in removed
                        ],
                    }
        # 0.8.36 part DQ: the restored copies' repairable findings are repaired with the swap
        # (the existing repairs; a file the removal's own repair fixed is not_needed).
        repaired: list[dict[str, Any]] = []
        if outcomes:
            planned = {
                albums.path_key(str(entry.get("path")))
                for item in actionable
                for entry in item.repairs
            }
            wanted = [path for path in restored_paths if albums.path_key(path) in planned]
            # A swap's own duplicates removal repairs the copy it keeps first.
            done_by_removal = {
                albums.path_key(str(entry.get("path"))): entry
                for entry in (removal_result or {}).get("kept_repairs") or []
                if entry.get("outcome") == "repaired"
            }
            repaired = [
                done_by_removal[albums.path_key(path)]
                for path in wanted
                if albums.path_key(path) in done_by_removal
            ]
            remaining = [path for path in wanted if albums.path_key(path) not in done_by_removal]
            if remaining:
                repaired.extend(repair_kept_copies(self._service, remaining))
            by_path = {albums.path_key(str(entry["path"])): entry for entry in repaired}
            for outcome in outcomes:
                outcome["repairs"] = [
                    by_path[albums.path_key(str(entry["path"]))]
                    for entry in outcome["restored"]
                    if albums.path_key(str(entry["path"])) in by_path
                ]
        if require_approval:
            for outcome in outcomes:
                done = bool(outcome["restored"]) and not outcome["restore_failed"]
                proposals.finish(
                    str(outcome["key"]),
                    applied=done,
                    run_id=run_id,
                    note=None
                    if done
                    else "The swap's restore did not complete; see the execute's result.",
                )
        # 0.7.90 (part A): a restored copy has its old raw tags unless the duplicates removal
        # carried the reviewed metadata of the copy it replaced onto it.
        carried = {
            normalize_path(Path(str(group.get("kept_path"))))
            for group in (removal_result or {}).get("groups") or []
            if group.get("carry_operation_id") and group.get("kept_path")
        }
        needs_research: list[str] = []
        originals_restored: list[str] = []
        for outcome in outcomes:
            for entry in outcome["restored"]:
                flagged = entry.get("original") or (
                    normalize_path(Path(str(entry["path"]))) not in carried
                )
                entry["needs_research"] = bool(flagged)
                if flagged:
                    needs_research.append(str(entry["path"]))
                if entry.get("original"):
                    originals_restored.append(str(entry["path"]))
        restored_count = sum(len(outcome["restored"]) for outcome in outcomes)
        removed_count = sum(
            len((outcome.get("removal") or {}).get("removed") or []) for outcome in outcomes
        )
        failed_count = sum(len(outcome["restore_failed"]) for outcome in outcomes)
        return {
            "run_id": run_id,
            "operation_id": run_id,
            "status": "stopped"
            if stop_reason
            else "completed"
            if restored_count and not failed_count
            else "partial"
            if restored_count
            else "failed",
            "stop_reason": stop_reason,
            "items": outcomes,
            "item_count": len(outcomes),
            "files_restored": restored_count,
            # 0.8.59: the restored copies copied from backup copies (each also in its item).
            "files_from_backup_copies": sum(
                1
                for outcome in outcomes
                for entry in outcome["restored"]
                if entry.get("source") == BACKUP_SOURCE
            ),
            "files_from_backup_originals": sum(
                1 for outcome in outcomes for entry in outcome["restored"] if entry.get("original")
            ),
            "files_fingerprinted": fingerprinted,
            "files_removed": removed_count,
            "proposals_removed": int((removal_result or {}).get("proposals_removed") or 0),
            "restore_failed": failed_count,
            # 0.8.36 part DQ: the repairs, and the items left out (not approved, plan changed).
            "files_repaired": sum(1 for entry in repaired if entry.get("outcome") == "repaired"),
            "repairs": repaired,
            "not_approved": not_approved,
            "execute_mode": mode,
            "duplicates_removal": removal_result,
            "needs_research": {
                "count": len(needs_research),
                "paths": needs_research,
                "note": NEEDS_RESEARCH_NOTE,
                # 0.8.59: the backup originals restored with their older tags, whose
                # identification was reset (Library processing researches them).
                "backup_originals": originals_restored,
                **({"backup_originals_note": ORIGINAL_RESEARCH_NOTE} if originals_restored else {}),
                "next_step": (
                    {"operation": "library.deep_research", "paths": needs_research}
                    if needs_research
                    else None
                ),
            },
            "undo": {
                "available": removed_count > 0
                or any(
                    entry.get("source") == BACKUP_SOURCE
                    for outcome in outcomes
                    for entry in outcome["restored"]
                ),
                "operation": "library.duplicates.restore",
                "run_id": run_id,
                "note": UNDO_NOTE,
            },
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def _restore_backup(
        self,
        removal: Removal,
        run_id: str,
        store: AudioQualityStore,
        restored: list[dict[str, Any]],
        failed: list[dict[str, Any]],
        rescan: list[str],
    ) -> None:
        """0.8.59: one removed copy restored from its proven backup copy; its audio-quality
        profile (measured on the backup copy) carried to the restored file."""

        backup = cast(BackupCopy, removal.backup)
        try:
            result = self._service.restore_duplicate_from_backup(
                removal.operation_id, backup, run_id=run_id
            )
        except Exception as exc:
            failed.append(
                {
                    "operation_id": removal.operation_id,
                    "path": removal.path,
                    "source": BACKUP_SOURCE,
                    "backup_path": backup.path,
                    "message": str(exc) or type(exc).__name__,
                }
            )
            return
        store.copy(
            backup.path,
            removal.path,
            identity=(backup.size_bytes, int(result["modified_time_ns"])),
        )
        if result.get("needs_rescan"):
            rescan.append(removal.path)
        restored.append(
            {
                "operation_id": removal.operation_id,
                "path": removal.path,
                "restore_operation_id": result.get("operation_id"),
                "source": BACKUP_SOURCE,
                "backup_path": backup.path,
                "mirror_root": backup.mirror_root,
                "note": backup.note,
                # 0.8.59: a backup original is not the removed file byte for byte.
                "original": backup.original,
                "byte_identical": not backup.original,
                **({"research": ORIGINAL_RESEARCH_NOTE} if backup.original else {}),
            }
        )

    # -- 0.8.59: the Undo of restores from backup copies ----------------------------------------

    def undo_backup_restores(self, run_id: str) -> dict[str, Any]:
        try:
            return self._undo_backup_restores(run_id)
        finally:
            drop_chain_cache(self._service.session_factory)

    def _undo_backup_restores(self, run_id: str) -> dict[str, Any]:
        """The copies re-audit run ``run_id`` restored from backup copies, moved to the recovery
        folder through the Library removal (its preview, then its execute): only a copy unchanged
        since the restore; a changed one stays and is listed. The backup copies are not read."""

        factory = self._service.session_factory
        restores = backup_restores_of_run(factory, run_id)
        moved: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        ready = []
        for entry in restores:
            # Unchanged since the restore, or changed only by the app's own journaled writes
            # since (the swap's repair, a reviewed tag write): its record knows it as it is.
            if unchanged_since_restore(entry) or self._known_as_it_is(entry.path):
                ready.append(entry)
            else:
                kept.append(
                    {
                        **entry.document(),
                        "message": "The restored copy changed outside BeatNeat or moved since "
                        "the restore; it stays in the Library.",
                    }
                )
        if ready:
            paths = [Path(entry.path) for entry in ready]
            by_path = {normalize_path(Path(entry.path)): entry for entry in ready}
            try:
                preview = self._service.preview_library_delete(paths, include_companions=False)
                result = self._service.execute_library_delete(
                    paths,
                    confirmation_id=str(preview["confirmation_id"]),
                    include_companions=False,
                    event_details={
                        Path(entry.path): undo_context(factory, entry, run_id) for entry in ready
                    },
                )
            except (ValueError, OSError) as exc:
                kept.extend({**entry.document(), "message": str(exc)} for entry in ready)
            else:
                for done in result.get("completed") or []:
                    receipt = done.get("receipt") or {}
                    undone = by_path.get(normalize_path(Path(str(receipt.get("path")))))
                    if undone is not None:
                        moved.append(
                            {
                                **undone.document(),
                                "operation_id": done.get("operation_id"),
                                "destination": receipt.get("destination"),
                                "recovery_path": receipt.get("recovery_path"),
                            }
                        )
                for refused in result.get("failed") or []:
                    left = by_path.get(normalize_path(Path(str(refused.get("path")))))
                    if left is not None:
                        kept.append({**left.document(), "message": refused.get("message")})
        return {"moved_to_recovery": moved, "kept": kept, "count": len(moved)}

    def _proposals_leaving(self, items: Sequence[Item]) -> dict[str, str]:
        from beatneat.db.proposal_continuity import proposals_leaving

        with self._service.session_factory() as session:
            return proposals_leaving(session, [path for item in items for path in item.remove])

    def _known_as_it_is(self, path: str) -> bool:
        """0.8.59: whether a current Library record holds ``path`` with the file's size and
        modification time (the app's own writes keep it so; an outside change does not)."""

        row = self._row_of(path, include_unavailable=False)
        return row is not None and _stat(path) == [row.size_bytes, row.modified_time_ns]

    def _fingerprint(self, paths: Sequence[str]) -> int:
        """Fingerprint the restored copies again (their removal reset the record's fingerprint,
        which the duplicates removal's proof reads); nothing when fpcalc is missing."""

        adapter = ChromaprintAdapter(executable=self._service._settings().fingerprint_executable)
        # 0.7.97 part A (P3-4): with the error-tolerant decode as fallback.
        configure_decode_fallback(adapter, self._service._settings())
        if not adapter.availability().available:
            return 0
        done = 0
        for start in range(0, len(paths), 256):
            chunk = [Path(path) for path in paths[start : start + 256] if os.path.exists(path)]
            if not chunk:
                continue
            try:
                result = self._service.fingerprint(chunk)
            except Exception:  # the removal can still prove identical audio or measure them
                _LOGGER.warning("Re-fingerprinting %d restored copies failed", len(chunk))
            else:
                done += int(result.get("count") or 0)
        return done

    def _remove(
        self,
        paths: Sequence[str],
        *,
        run_id: str,
        synchronize_plex: bool,
        playlists: PlaylistRemovalPlan,
        approved_retirements: set[str],
        carry: bool = True,
    ) -> dict[str, Any]:
        """The duplicates removal of the restored and kept copies (its own preview, then its
        execute under this re-audit's run id); a refusal leaves both copies in place.

        0.8.59: ``carry`` False plans it without the metadata carry (a restored backup
        original keeps its older tags until it is researched)."""

        operations = self._service._duplicate_copies()
        unique = list(dict.fromkeys(paths))
        files = [Path(path) for path in unique if os.path.exists(path)]
        if len(files) < 2:
            return {"status": "not_run", "message": "Fewer than two of the copies are present."}
        try:
            preview = operations.preview(
                paths=files,
                synchronize_plex=synchronize_plex,
                carry_metadata=carry,
                allow_playlist_files=bool(playlists.edits),
                playlist_removal_choice=playlists.choice,
            )
        except ValueError as exc:
            return {"status": "refused", "message": str(exc)}
        if not preview.get("confirmation_id"):
            return {
                "status": "nothing_removed",
                "message": "The duplicates removal found no copy to remove; both copies stay.",
                "refused": preview.get("refused"),
                "refused_by_reason": preview.get("refused_by_reason"),
                "not_grouped": preview.get("not_grouped"),
            }
        try:
            result = operations.execute(
                paths=files,
                confirmation_id=str(preview["confirmation_id"]),
                synchronize_plex=synchronize_plex,
                batch_run_id=run_id,
                carry_metadata=carry,
                playlist_removal_choice=playlists.choice,
                expected_local_playlists=playlists.authority() if playlists.edits else None,
                expected_retirement_paths=approved_retirements,
            )
        except ValueError as exc:
            return {"status": "refused", "message": str(exc)}
        result["refused_by_reason"] = preview.get("refused_by_reason")
        if not carry:
            result["metadata_carry"] = "off: restored backup originals are researched instead"
        return result


def _label_backups(item: Item) -> None:
    """0.8.59: an actionable item that restores from a backup copy says so in its reason (the
    Why of Past removals to review)."""

    if item.verdict not in ACTIONABLE:
        return
    notes = [note for note in item.backup_notes() if note not in item.reason]
    if notes:
        item.reason = " ".join([item.reason.strip(), *notes]).strip()


def _backups_document(backups: BackupCopyFinder | None, settings: Any) -> dict[str, Any]:
    """0.8.59: whether backup copies were looked at, where, and what they held."""

    mode = backup_mode(settings)
    if backups is None:
        return {
            "used": False,
            "mode": mode,
            "reason": "off in Settings" if mode == "off" else "no mirror folder is set",
            "mirror_roots": [],
        }
    return {
        "used": True,
        "mode": mode,
        "mirror_roots": [root.mirror_root for root in backups.roots],
        **dict(sorted(backups.counts.items())),
    }


def _count(backups: BackupCopyFinder, name: str) -> None:
    backups.counts[name] = backups.counts.get(name, 0) + 1


def _joined_removals(parts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """0.8.59: the duplicates removals of one execute (with and without the metadata carry)
    as one result: their groups and repairs together, each part as it was."""

    statuses = [str(part.get("status") or "") for part in parts]
    return {
        "status": statuses[0] if len(set(statuses)) == 1 else "partial",
        "proposals_removed": sum(int(part.get("proposals_removed") or 0) for part in parts),
        "groups": [group for part in parts for group in part.get("groups") or []],
        "kept_repairs": [entry for part in parts for entry in part.get("kept_repairs") or []],
        "parts": [dict(part) for part in parts],
    }


def _stand_in_row(row: CopyRow, facts: OriginalFacts) -> CopyRow:
    """0.8.59: the removed copy's record with a backup original's own audio facts (its size,
    time, length, bit rate, sample rate, channels and structural audit). Its path stays the
    removed copy's, where it would be restored; its tags are compared as not reviewed."""

    return replace(
        row,
        size_bytes=facts.size_bytes,
        modified_time_ns=facts.modified_time_ns,
        duration=facts.duration,
        bitrate=facts.bitrate,
        sample_rate=facts.sample_rate,
        channels=facts.channels,
        integrity_state=facts.integrity_state,
        integrity_findings=facts.integrity_findings,
        integrity_checked_at=None,
        fingerprint_digest=None,
    )


def _stand_in_lossless(auditor: DuplicateCopiesAuditor, row: CopyRow, source: str) -> bool:
    """0.8.59: whether a backup original is lossless, read from the backup file (the removed
    copy's path, which the audit would read, holds no file)."""

    if rules.lossless_suffix(row.suffix):
        return True
    reader = auditor.reader
    if row.family == "mp4":
        return bool(reader.is_alac(source))
    if row.family == "asf":
        return bool(reader.is_wma_lossless(source))
    if row.family == "wavpack":
        return bool(reader.is_wavpack_lossless(source))
    if row.family == "ogg":
        return bool(reader.is_ogg_lossless(source))
    if row.family == "matroska":
        from beatneat.audio.matroska_media import matroska_lossless

        return matroska_lossless(source)
    return False


def _swap_playlist_target(item: Item, source: str, policy: str) -> tuple[Path, Path] | None:
    source_key = albums.path_key(source)
    restored = {
        albums.path_key(removal.path): removal
        for removal in item.restore
        if removal.recovery_path
        and item.proof_checks.get(removal.operation_id, {}).get("verdict")
        not in {"different", "other_mix"}
    }
    present = {albums.path_key(path) for path in (*item.kept_paths, *item.current_copies)}
    available = present | restored.keys()
    removed = {albums.path_key(path) for path in item.remove}
    candidates: list[RetainedCopy] = []
    named: list[RetainedCopy] = []
    source_class = None
    for member in item.members:
        key = albums.path_key(member.row.path)
        audio_class = rules.format_class(member.lossless)
        if key == source_key:
            source_class = audio_class
        if key in removed:
            continue
        recovery = restored.get(key)
        related = recovery is not None and albums.path_key(recovery.kept_path or "") == source_key
        if not related and (item.kind == "album" or key not in available):
            continue
        candidate = RetainedCopy(
            member.row.path, audio_class, None if member.ranked is None else member.ranked.rank
        )
        candidates.append(candidate)
        if related:
            named.append(candidate)
    if not named:
        return None
    preferred = next((copy for copy in named if copy.format_class == source_class), named[0])
    choice = choose_playlist_target(
        policy,
        successor=preferred.path,
        retained=candidates,
        removed_class=source_class,
    )
    if choice.path is None:
        return None
    target = Path(choice.path)
    recovery = restored.get(albums.path_key(choice.path))
    if recovery is None or target.exists():
        # A copy in the Library, a restored one too (an execute plans its parts again after
        # the restores), is read where it is.
        return target, target
    # Not restored yet: from its recovery copy, or from the proven backup copy (or original)
    # that stands in for a recovery copy no longer there.
    return target, Path(str(recovery.source_path))


def _unchanged_approvals(
    actionable: Sequence[Item], found: Mapping[str, SwapProposal]
) -> tuple[list[Item], list[dict[str, Any]]]:
    """0.8.61: the actionable items whose proposal is approved with this plan (what an execute
    carries out), and the others with their state (``plan_changed`` for a changed plan)."""

    carried: list[Item] = []
    left: list[dict[str, Any]] = []
    for item in actionable:
        proposal = found.get(item.key)
        if proposal is None or proposal.state != "approved":
            left.append({"key": item.key, "state": None if proposal is None else proposal.state})
        elif proposal.authority_digest != plan_digest(item.authority()):
            left.append({"key": item.key, "state": "plan_changed"})
        else:
            carried.append(item)
    return carried, left


def _carried_confirmation(plan: Mapping[str, Any], carried: Sequence[Item]) -> str | None:
    """0.8.61: the plan's confirmation for exactly ``carried`` (the plan's own when that is
    every actionable item; none when nothing is carried out)."""

    if not carried:
        return None
    if len(carried) == len(plan["actionable"]):
        return cast(str | None, plan["confirmation_id"])
    authority = dict(plan["authority"])
    authority["items"] = [item.authority() for item in carried]
    return plan_digest(authority)


def _playlist_confirmation(
    digest: str | None, plan: PlaylistRemovalPlan, leaving: Mapping[str, str]
) -> str | None:
    if digest is None or plan.choice_required:
        return None
    authority = plan.authority()
    if leaving:
        authority = {**authority, "proposals_removed": dict(leaving)}
    return plan_digest({"swap": digest, **authority}) if authority else digest


def _different_reason(item: Item, different: Sequence[tuple[Removal, Member]]) -> str:
    words: list[str] = []
    for removal, _member in different:
        check = item.proof_checks.get(removal.operation_id) or {}
        rate = check.get("bit_error_rate")
        kind = (
            "the same take in another mix"
            if check.get("verdict") == "other_mix"
            else ("another recording")
        )
        shown = (
            "" if rate is None else f", {float(rate) * 100:.0f} % of the fingerprint bits differ"
        )
        words.append(f"{PureWindowsPath(removal.path).name} is {kind}{shown}")
    return (
        "The fingerprints do not prove these copies one recording: "
        + "; ".join(words)
        + ". The removed copy is restored and both stay."
    )


class _Prints:
    """0.8.36 part DQ: the fingerprints a proof check compares.

    A removed copy's record forgets its fingerprint when the copy is removed, so its print is the
    one its last identification run used (``identification_runs`` -> ``fingerprints``, a real
    Chromaprint print); a current copy's is its stored print, else that one. Without either, and
    with ``duplicate_copies_acoustic_match`` = ``measure``, fpcalc measures the file read-only
    where it sits (the recovery copy for a removed one), at most :data:`MAX_MEASURED_PRINTS` per
    call.

    0.8.59: each measured print, and each file fpcalc could not read, is remembered by file
    identity (``file_check_memory``, by a process that may write the database), so the next pass
    reuses them (``measured_before``, ``failed_before``) and measures the next files; a changed
    file is measured again. The SHA-256 of a backup copy is remembered the same way."""

    def __init__(
        self, factory: Any, settings: AuditSettings, *, measure: bool, may_store: bool = False
    ) -> None:
        self._factory = factory
        self._reader = FileReader(factory, fingerprint_executable=settings.fingerprint_executable)
        self._checks = FileCheckMemory(factory, may_store=may_store)
        self._reader.checks = self._checks
        self._measure = measure and settings.acoustic_match == "measure"
        self._executable = settings.fingerprint_executable
        self._available: bool | None = None
        self.counts: Counter[str] = Counter()
        # 0.8.59: the prints measured in this pass by path (a read-only pass stores none).
        self._memo: dict[str, str | None] = {}

    @property
    def checks(self) -> FileCheckMemory:
        """0.8.59: the remembered checks (a backup original's facts are kept there too)."""

        return self._checks

    def document(self) -> dict[str, Any]:
        return {
            "measure": self._measure,
            "measure_limit": MAX_MEASURED_PRINTS,
            "remembered": self._checks.may_store,
            **dict(sorted(self.counts.items())),
        }

    def flush(self) -> None:
        """Store the remembered checks still kept (``FileCheckMemory.flush``; never raises)."""

        self._checks.flush()

    def _fpcalc_available(self) -> bool:
        if self._available is None:
            try:
                adapter = ChromaprintAdapter(executable=self._executable)
                self._available = bool(adapter.availability().available)
            except Exception:
                self._available = False
        return self._available

    def hash_file(self, path: str) -> str | None:
        """0.8.59: a file's SHA-256 (a backup copy's), remembered by its identity."""

        try:
            return self._reader.hash_file(path, None)[0]
        except (OSError, ValueError):
            return None

    def identified_items(self, record_id: int) -> tuple[int, ...] | None:
        """0.8.59: the print the record's last identification run used (a removed copy's)."""

        return self._items(self._identified(record_id))

    def measured_items(self, path: str) -> tuple[int, ...] | None:
        """0.8.59: a file's print measured read-only (remembered; bounded per call)."""

        return self._items(self._measured(path))

    def _identified(self, record_id: int) -> str | None:
        with self._factory() as session:
            found = session.execute(
                text(
                    f"SELECT {sql_text('f.fingerprint_payload')} FROM identification_runs AS r "  # nosec B608 # fixed SQL
                    "JOIN fingerprints AS f ON f.id = r.fingerprint_id "
                    "WHERE r.inventory_record_id = :id AND f.algorithm = 'chromaprint' "
                    "ORDER BY r.created_at DESC LIMIT 1"
                ),
                {"id": record_id},
            ).first()
        value = None if found is None else found[0]
        return value if isinstance(value, str) and value.strip() else None

    def _measured(self, path: str | None) -> str | None:
        if not self._measure or not path:
            return None
        if path in self._memo:
            return self._memo[path]
        found = self._measured_now(path)
        if identity_of(path) is not None:
            self._memo[path] = found
        return found

    def _measured_now(self, path: str) -> str | None:
        # 0.8.59: a print (or a failure) remembered for the file as it is now is reused.
        found, before = self._checks.recall(path, "fingerprint")
        if found is not None:
            remembered = found.get("fingerprint")
            if isinstance(remembered, str) and remembered:
                self.counts["measured_before"] += 1
                return remembered
            if found.get("failed"):
                self.counts["failed_before"] += 1
                return None
        if before is None:  # the file is not there (or not a regular file)
            return None
        if self.counts["measured"] >= MAX_MEASURED_PRINTS:
            self.counts["not_measured_limit"] += 1
            return None
        if not self._fpcalc_available():
            return None
        self.counts["measured"] += 1
        measured = self._reader.measured_fingerprint(path)
        if measured:
            self._checks.remember(path, "fingerprint", {"fingerprint": measured}, before)
        else:
            # fpcalc is there but could not read this file: remembered, not measured again
            # until the file changes.
            self.counts["measure_failed"] += 1
            self._checks.remember(
                path, "fingerprint", {"failed": "fpcalc could not fingerprint the file"}, before
            )
        return measured

    @staticmethod
    def _items(payload: str | None) -> tuple[int, ...] | None:
        found = None if payload is None else decompress_fingerprint(payload)
        return None if found is None or not found.items else found.items

    def removed(
        self, member: Member, recovery_path: str | None, *, stand_in: bool = False
    ) -> tuple[int, ...] | None:
        if stand_in:
            # 0.8.59: a backup original's own print first (the audio it would restore).
            items = self._items(self._measured(recovery_path))
            if items is not None:
                self.counts["removed_measured"] += 1
                return items
        items = self._items(self._identified(member.row.record_id))
        if items is not None:
            self.counts["removed_from_identification"] += 1
            return items
        if stand_in:
            self.counts["removed_missing"] += 1
            return None
        items = self._items(self._measured(recovery_path))
        self.counts["removed_measured" if items is not None else "removed_missing"] += 1
        return items

    def current(self, member: Member) -> tuple[int, ...] | None:
        items = self._items(self._reader.stored_fingerprint(member.row.record_id))
        if items is None:
            items = self._items(self._identified(member.row.record_id))
        if items is None:
            items = self._items(self._measured(member.row.path))
        self.counts["kept_found" if items is not None else "kept_missing"] += 1
        return items

    def check(
        self, removal: Removal, member: Member, kept: Member, settings: AuditSettings
    ) -> dict[str, Any]:
        base: dict[str, Any] = {"proof_kind": removal.proof_kind, "kept_path": kept.row.path}
        # 0.8.59: the removal's proof is the removed file's; a backup original is compared.
        stand_in = removal.backup is not None and removal.backup.original
        if not stand_in and removal.proof_kind in IDENTICAL_PROOFS:
            return {**base, "verdict": "identical"}
        if (
            not stand_in
            and settings.recording_proof == "recording_id"
            and removal.proof_kind == "same_recording"
        ):
            return {**base, "verdict": "not_checked"}
        # 0.8.59: a removed copy read from its proven backup copy is measured there.
        first = self.removed(member, removal.source_path, stand_in=stand_in)
        if stand_in:
            base["backup_original"] = True
        second = self.current(kept) if first is not None else None
        if first is None or second is None:
            self.counts["no_fingerprints"] += 1
            return {**base, "verdict": "no_fingerprints"}
        agreement = print_agreement(first, second, other_mix=settings.other_mix)
        self.counts[f"verdict_{agreement.verdict}"] += 1
        return {**base, **agreement.document()}


_DEFAULT_SKIP: Final[Mapping[str, bool]] = {"tie_break_only": True, "truncated_frame_only": True}


def _skip_settings(settings: Any) -> dict[str, bool]:
    """0.7.90 (part A): which churn swaps the re-audit leaves as they are."""

    return {
        "tie_break_only": bool(getattr(settings, "duplicate_reaudit_skip_tie_break_swaps", True)),
        # Counted as repaired only while a write repairs a truncated final frame (0.8.x, part
        # D: and a wrong duration header, the other repairable finding).
        "truncated_frame_only": bool(
            getattr(settings, "duplicate_reaudit_skip_truncated_frame_only", True)
            and getattr(settings, "truncated_frame_handling", "repair") == "repair"
            and getattr(settings, "duration_header_handling", "repair") == "repair"
        ),
    }


def _rank(facts: Sequence[rules.CopyFacts], settings: AuditSettings) -> list[rules.RankedCopy]:
    return list(
        rules.rank_copies(
            list(facts),
            order=settings.quality_order,
            priority=settings.location_priority,
            prefer_fitting_folders=settings.prefer_fitting_folders,
            per_format_class=settings.keep_per_format_class,
            quality=settings.quality,
        )
    )


def _repaired(facts: rules.CopyFacts) -> rules.CopyFacts:
    """A copy as it will be once its truncated final frame is repaired (the integrity verdict
    ``repairable`` is a truncated final frame, which every write of the file repairs)."""

    return replace(facts, integrity="pass") if facts.integrity == "repairable" else facts


def _truncated_frame_decides(
    members: Sequence[Member], removed: Sequence[Member], settings: AuditSettings
) -> bool:
    """Whether a removed copy wins only through a truncated final frame: with every such frame
    counted as repaired, no removed copy is kept (0.7.90 part A)."""

    facts = [member.facts() for member in members]
    if not any(item.integrity == "repairable" for item in facts):
        return False
    ranked = _rank([_repaired(item) for item in facts], settings)
    kept = {entry.facts.path for entry in ranked if entry.kept}
    return not any(member.row.path in kept for member in removed)


def _removal_state(removal: Removal, restored: set[str]) -> str | None:
    """Why a removal cannot be re-audited (None: it can)."""

    if removal.operation_id in restored:
        return "already_restored"
    if removal.destination != "managed_recovery":
        return "recycle_bin"
    location = removal.recovery_location
    if not location or not os.path.exists(location):
        return "recovery_missing"
    if removal.size_bytes is not None and os.path.getsize(location) != int(removal.size_bytes):
        return "recovery_changed"
    if not removal.path or os.path.exists(removal.path):
        return "target_occupied"
    return None


# 0.9.9: why a past removal stands although the removed copy ranks first now.
_UNPROVEN_SWAPS: Final[Mapping[str, str]] = {
    "kept_copy_lossy": (
        "The removed copy is lossy, and the copy in your library is lossless. The removal stands."
    ),
    "kept_copy_origin_unclear": (
        "The removed copy ranks first now, but nothing shows for certain that it is better: it may "
        "come from a file of lower quality, such as an MP3, or the recording itself has no "
        "higher frequencies. "
        "The removal stands."
    ),
    "kept_copy_detail_unproven": (
        "The removed copy ranks first now only by its higher bit depth or sample rate, and "
        "nothing measured shows that the extra detail is real. The removal stands."
    ),
    "kept_copy_flawed": ("The removed copy has more damage. The removal stands."),
    "kept_copy_unmeasured": (
        "The sound of one or more copies has not been measured. The removal stands."
    ),
    "sound_changed_copy": (
        "The Sound workshop changed the sound of one of the two copies, so nothing shows which one "
        "is better. The removal stands."
    ),
}


def _unproven_swap(
    members: Sequence[Member], losing: Sequence[Member], settings: AuditSettings
) -> str | None:
    """Why a copy in the Library is not swapped for a removed one that nothing proves better."""

    by_path = {member.row.path: member for member in members}
    for member in losing:
        ranked = member.ranked
        better = None if ranked is None else by_path.get(ranked.successor or "")
        if ranked is None or better is None:
            continue
        code = unproven_replacement(better, member, settings, deciding_stage=ranked.deciding_stage)
        if code is not None:
            return _UNPROVEN_SWAPS[code]
    return None


def _album_lossless(album: albums.AlbumFacts) -> bool:
    copies = album.copies
    return bool(copies) and sum(1 for copy in copies if copy.lossless) * 2 >= len(copies)


__all__ = [
    "ACTIONABLE",
    "DECIDE",
    "DEFAULT_LIMIT",
    "EXECUTE",
    "MAX_EXECUTE_ITEMS",
    "NEEDS_RESEARCH_NOTE",
    "PREVIEW",
    "PROPOSALS",
    "PROPOSE",
    "SKIPPED",
    "UNDO_NOTE",
    "VERDICT_MESSAGES",
    "DuplicateReaudit",
]
