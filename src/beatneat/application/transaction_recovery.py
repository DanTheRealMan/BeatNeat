"""Startup recovery of interrupted media transactions, shared by the desktop and the servers.

The desktop and automation servers run this sequence once they hold the database writer lease.
The desktop uses the same sequence on a later takeover and reports progress between families.
Keep the order here so a new family is recovered by every writer.

Since 0.7.29 the servers also run ``recover_interrupted_jobs``, the desktop's recovery of scan
jobs and identification research abandoned by a previous process.

0.8.64: both settle the truncated-frame trims whose receipt is still pending (a stop in the middle
of the swap): finished when the trim took the name, the original put back when it did not
(``application/frame_trim_receipts``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from beatneat.application import kodi_playlist_recovery
from beatneat.application import recovery_availability as availability
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.artist_image_transactions import ArtistFolderImageTransactions
from beatneat.application.artwork_projection import (
    ArtworkProjectionRecoverySummary,
    ArtworkProjectionService,
)
from beatneat.application.artwork_recovery import (
    ArtworkRecoverySummary,
    recover_artwork_transactions,
)
from beatneat.application.bulk_file_recovery import recover_bulk_file_transactions
from beatneat.application.companion_creation import CompanionCreationService
from beatneat.application.companion_removal import recover_companion_removals
from beatneat.application.duplicate_recycle import recover_managed_removals
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.file_recovery import (
    FileRecoveryFailure,
    FileRecoverySummary,
    recover_file_transactions,
)
from beatneat.application.filename_playlist_recovery import (
    recover_interrupted_filename_playlists,
)
from beatneat.application.folder_rest import FolderRestOutcome, FolderRestService
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.frame_trim_receipts import (
    FrameTrimRecovery,
    recover_pending_frame_trims,
)
from beatneat.application.interrupted_restores import recover_interrupted_restores
from beatneat.application.left_folders import acknowledge, return_held_files, settle_left_folders
from beatneat.application.lossless_conversion import (
    LosslessRecoverySummary,
    recover_interrupted_conversions,
)
from beatneat.application.move_without_copy import MoveRecoverySummary, MoveWithoutCopy
from beatneat.application.pending_file_recovery import remember_unsettled_changes
from beatneat.application.playlist_recipe_files import PlaylistFileTransactions
from beatneat.application.plex_activity import close_unfinished_plex_changes
from beatneat.application.plex_nfo_transactions import PlexNfoTransactions
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.removal_playlists import recover_pending_removal_playlists
from beatneat.application.sidecar_settlements import SidecarSettlements
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.plex_arrange_journal import PlexArrangeJournal
from beatneat.db.repositories import ScanJobRepository
from beatneat.filesystem import work_folder_notes


@dataclass(frozen=True, slots=True)
class RecoveryStepFailure:
    """A failed check, with no paths, provider replies or other exception text."""

    step: str
    kind: str
    error: str


class _RecoveryChecks:
    """Finish independent checks and preserve the first exception for the desktop."""

    def __init__(self, before_part: Callable[[str], None] | None = None) -> None:
        self.before_part = before_part
        self.failures: list[RecoveryStepFailure] = []
        self.first_error: Exception | None = None

    @contextmanager
    def part(self, step: str, kind: str) -> Iterator[None]:
        # Cancellation is a request to stop, never a failed check.
        if self.before_part is not None:
            self.before_part(step)
        try:
            yield
        except Exception as error:
            if self.first_error is None:
                self.first_error = error
            self.failures.append(RecoveryStepFailure(step, kind, type(error).__name__))

    def media_part(self, step: str) -> AbstractContextManager[None]:
        """One of :data:`MEDIA_RECOVERY_STEPS`."""

        return self.part(step, MEDIA_RECOVERY_STEPS[step])

    def raise_if_failed(self) -> None:
        if self.first_error is not None:
            steps = tuple(failure.step for failure in self.failures)
            self.first_error.add_note(f"while checking {steps[0]}")
            self.first_error.__dict__["recovery_steps"] = steps
            raise self.first_error


@dataclass(frozen=True, slots=True)
class TransactionRecoverySummary:
    file_examined: int
    file_recovered_committed: int
    file_recovered_not_promoted: int
    file_recovery_required: int
    artwork_projections_examined: int = 0
    artwork_projections_completed: int = 0
    # 0.7.38: recovery-required Applies recorded as committed from their exact bytes, and the
    # hidden rollback copies among them that were kept.
    file_rolled_forward: int = 0
    file_rollback_copies_kept: int = 0
    # 0.7.39: recovery-required artwork Applies recorded as committed from their exact bytes.
    artwork_rolled_forward: int = 0
    # 0.7.42: interrupted lossless WAV/SHN -> FLAC conversions closed from the journal and the
    # files, and those left for attention.
    lossless_conversions_examined: int = 0
    lossless_conversions_recovery_required: int = 0
    # 0.7.51: recovery-required Applies interrupted at their intent that their files prove not
    # promoted, those closed as superseded by a later committed write, and the incomplete staged
    # copies of interrupted Applies moved into the recovery folder.
    file_rechecked_not_promoted: int = 0
    file_superseded: int = 0
    file_interrupted_stages_set_aside: int = 0
    # 0.7.55: the same rules for artwork (cover) Applies.
    artwork_rechecked_not_promoted: int = 0
    artwork_superseded: int = 0
    artwork_interrupted_stages_set_aside: int = 0
    # 0.7.69: recovery-required entries an earlier start judged whose journal and files are
    # unchanged (skipped), and the ones judged in this run (application/recovery_memo).
    judgments_remembered: int = 0
    judged: int = 0
    companion_creations_examined: int = 0
    companion_removals_examined: int = 0
    managed_removals_examined: int = 0
    format_conversions_examined: int = 0
    plex_nfos_examined: int = 0
    album_covers_examined: int = 0
    artist_folder_images_examined: int = 0
    sidecar_settlements_examined: int = 0
    # 0.8.64: truncated-frame trims stopped in the middle of their swap: settled (finished, or
    # the original put back) and left pending (another file holds the name; Undo resolves it).
    frame_trims_resolved: int = 0
    frame_trims_unresolved: int = 0
    # 0.9.1: trims, repairs and conversions of songs (and their Undo) that stopped in the middle.
    repairs_examined: int = 0
    # 0.8.65 (ASF3, H1): file transactions this start could not close, by their file's name.
    # Each stays listed in Activity; the others were recovered all the same.
    file_failures: tuple[FileRecoveryFailure, ...] = ()
    # 0.9.2: files that stayed when this start moved an album's other files after its songs.
    album_files_left: tuple[str, ...] = ()
    step_failures: tuple[RecoveryStepFailure, ...] = ()
    # 0.9.6: albums moved without a copy whose move or Undo stopped: examined, still waiting for
    # a drive, and left for Recovery attention (operation IDs).
    album_moves_examined: int = 0
    album_moves_waiting: tuple[str, ...] = ()
    album_moves_attention: tuple[str, ...] = ()
    # 0.9.12: files that a stopped removal held in a hidden folder and that are back at their
    # places, and the hidden folders this start left as they are (each is named once).
    held_files_returned: int = 0
    hidden_folders_left: tuple[str, ...] = ()


# Each part of the recovery below, in its order, and what it is about. A part that is not here can't
# start, so the number of steps that the start of BeatNeat shows is always right.
MEDIA_RECOVERY_STEPS: Final[Mapping[str, str]] = {
    "files held by an interrupted removal": "song",
    "interrupted cover writes": "picture",
    "the covers the library shows": "picture",
    "interrupted file changes": "song",
    "the files the library shows": "song",
    "interrupted changes to many files": "song",
    "playlists affected by renaming": "playlist",
    "interrupted conversions to FLAC": "song",
    "other interrupted format conversions": "song",
    "hidden folders of interrupted changes": "folder file",
    "interrupted companion file creation": "folder file",
    "interrupted companion file removals": "folder file",
    "playlists affected by removals": "playlist",
    "interrupted file removals": "song",
    "interrupted Plex information file changes": "folder file",
    "interrupted album cover changes": "picture",
    "interrupted artist folder image changes": "picture",
    "interrupted playlist file changes": "playlist",
    "interrupted Kodi playlist changes": "playlist",
    "interrupted folder file decisions": "folder file",
    "files that move along with an album": "folder file",
    "albums that stopped while moving": "song",
    "interrupted trims and repairs of songs": "song",
    "interrupted frame repairs": "song",
    "the Undo of earlier mood, BPM and key changes": "song",
    "unsettled file changes": "file",
}
MEDIA_RECOVERY_PARTS: Final = len(MEDIA_RECOVERY_STEPS)


def recover_media_transactions(
    session_factory: SessionFactory,
    *,
    memo_path: Path | None = None,
    before_part: Callable[[str], None] | None = None,
    on_frame_trim_error: Callable[[Exception], None] | None = None,
    collect_failures: bool = False,
) -> TransactionRecoverySummary:
    """Settle interrupted media transactions and finish pending projections.

    The desktop checks for Cancel in "before_part", between complete recovery operations.
    It reports a failed frame receipt check locally. After the last check, raise the first
    error unless the caller collects failures for the server's status and write guard.

    Never guesses or overwrites bytes: a transaction whose destination already holds the promoted
    content is recorded as committed, one whose source is still the original as not promoted, and
    anything else as requiring recovery (see Transaction History). Since 0.7.38 a recovery-required
    Apply whose destination holds exactly its written bytes and whose backup holds exactly the
    original is rolled forward too, so its projection finishes here; since 0.7.39 so is such an
    artwork Apply (compared by content, as an SMB promotion changes the file ID and time). Since
    0.7.51 an Apply interrupted at its intent is closed as not promoted when its files prove it
    (its own incomplete staged copy moved into the recovery folder, never deleted), or as
    superseded when a later committed write of its file proves it never changed the file; since
    0.7.55 so is a cover Apply, and an Undo interrupted at its intent with its own incomplete
    staged or safety copy, or an Apply with a partial backup, is closed as not promoted.

    0.7.69: ``memo_path`` (the servers and the desktop pass the cache folder's
    ``recovery-judgments-v1.json``) lets recovery skip the recovery-required entries an earlier
    start judged and left as they were while their journal and files are unchanged
    (``application/recovery_memo``: a real library re-judged 290 such entries, 61 s, every start).
    """

    checks = _RecoveryChecks(before_part)
    # Only the program that writes this library runs this, before its first write.
    work_folder_notes.keep_beside(database_path_of(session_factory))
    availability.allow_again()
    told: list[work_folder_notes.WorkFolderNote] = []
    with work_folder_notes.settling():
        with availability.settling, availability.recovery_run():
            summary = _recover_media_transactions(
                session_factory,
                memo_path=memo_path,
                checks=checks,
                told=told,
                on_frame_trim_error=on_frame_trim_error,
            )
        if not collect_failures:
            checks.raise_if_failed()
        if not checks.failures:
            acknowledge(told)
        return summary


def _recover_media_transactions(
    session_factory: SessionFactory,
    *,
    memo_path: Path | None,
    checks: _RecoveryChecks,
    told: list[work_folder_notes.WorkFolderNote],
    on_frame_trim_error: Callable[[Exception], None] | None,
) -> TransactionRecoverySummary:
    memo = None if memo_path is None else RecoveryMemo(memo_path)
    held_files = 0
    with checks.media_part("files held by an interrupted removal"):
        held_files = return_held_files(session_factory)
    artwork_recovery = ArtworkRecoverySummary()
    with checks.media_part("interrupted cover writes"):
        artwork_recovery = recover_artwork_transactions(
            ArtworkTransactionEventStore(session_factory), memo=memo
        )
    artwork = ArtworkProjectionRecoverySummary()
    with checks.media_part("the covers the library shows"):
        artwork = ArtworkProjectionService(session_factory=session_factory).recover_pending()
    files = FileRecoverySummary()
    with checks.media_part("interrupted file changes"):
        files = recover_file_transactions(FileTransactionEventStore(session_factory), memo=memo)
    with checks.media_part("the files the library shows"):
        FileProjectionService(session_factory=session_factory).recover_pending()
    with checks.media_part("interrupted changes to many files"):
        recover_bulk_file_transactions(
            event_store=BulkFileTransactionEventStore(session_factory),
            file_event_store=FileTransactionEventStore(session_factory),
            project=FileProjectionService(session_factory=session_factory).project,
        )
        from beatneat.db.review_runs import ReviewRunStore

        ReviewRunStore(session_factory).settle()
    with checks.media_part("playlists affected by renaming"):
        recover_interrupted_filename_playlists(session_factory)
    conversions = LosslessRecoverySummary()
    with checks.media_part("interrupted conversions to FLAC"):
        conversions = recover_interrupted_conversions(LosslessConversionEventStore(session_factory))
    format_conversions = 0
    with checks.media_part("other interrupted format conversions"):
        format_conversions = FormatConversionTransactions(session_factory).recover_pending(memo)
    folders_left: tuple[str, ...] = ()
    with checks.media_part("hidden folders of interrupted changes"):
        folders_left = settle_left_folders(
            session_factory, FormatConversionTransactions(session_factory), told
        )
    companions = 0
    with checks.media_part("interrupted companion file creation"):
        from beatneat.application.lyric_exports import LyricExports

        companions = CompanionCreationService(session_factory).recover_pending()
        companions += LyricExports(session_factory).recover_pending()
    companion_removals = 0
    with checks.media_part("interrupted companion file removals"):
        companion_removals = recover_companion_removals(session_factory)
    managed_removals = 0
    with checks.media_part("playlists affected by removals"):
        managed_removals = recover_pending_removal_playlists(session_factory)
    with checks.media_part("interrupted file removals"):
        managed_removals += recover_managed_removals(session_factory)
        managed_removals += recover_interrupted_restores(session_factory)
    plex_nfos = 0
    with checks.media_part("interrupted Plex information file changes"):
        plex_nfos = PlexNfoTransactions(session_factory).recover_pending()
    album_covers = 0
    with checks.media_part("interrupted album cover changes"):
        album_covers = AlbumCoverTransactions(session_factory).recover_pending()
    artist_folder_images = 0
    with checks.media_part("interrupted artist folder image changes"):
        artist_folder_images = ArtistFolderImageTransactions(session_factory).recover_pending()
    with checks.media_part("interrupted playlist file changes"):
        PlaylistFileTransactions(session_factory).recover_pending()
        PlexArrangeJournal(session_factory).close_unwritten()
    with checks.media_part("interrupted Kodi playlist changes"):
        kodi_playlist_recovery.recover(session_factory)
    settlements = 0
    with checks.media_part("interrupted folder file decisions"):
        settlements = SidecarSettlements(session_factory).recover_pending()
    moved_along: tuple[FolderRestOutcome, ...] = ()
    with checks.media_part("files that move along with an album"):
        moved_along = FolderRestService(session_factory).recover()
    album_moves = MoveRecoverySummary()
    with checks.media_part("albums that stopped while moving"):
        album_moves = MoveWithoutCopy(session_factory).recover_pending()
    repairs = 0
    with checks.media_part("interrupted trims and repairs of songs"):
        from beatneat.automation.repair_recovery import recover_repairs

        repairs = recover_repairs(session_factory)
    frame_trims = FrameTrimRecovery()
    with checks.media_part("interrupted frame repairs"):
        try:
            frame_trims = recover_pending_frame_trims(session_factory)
        except Exception as error:
            if on_frame_trim_error is None:
                raise
            on_frame_trim_error(error)
    with checks.media_part("the Undo of earlier mood, BPM and key changes"):
        from beatneat.automation.tag_batch_writes import record_earlier_batches

        record_earlier_batches(session_factory)
    with checks.media_part("unsettled file changes"):
        remember_unsettled_changes(
            session_factory, (failure.operation_id for failure in files.failed)
        )
    if memo is not None:
        memo.save()
    return TransactionRecoverySummary(
        file_examined=files.examined,
        file_recovered_committed=files.recovered_committed,
        file_recovered_not_promoted=files.recovered_not_promoted,
        file_recovery_required=files.recovery_required,
        artwork_projections_examined=artwork.examined,
        artwork_projections_completed=artwork.completed,
        file_rolled_forward=files.rolled_forward,
        file_rollback_copies_kept=files.rollback_copies_kept,
        artwork_rolled_forward=artwork_recovery.rolled_forward,
        lossless_conversions_examined=conversions.examined,
        lossless_conversions_recovery_required=conversions.recovery_required,
        file_rechecked_not_promoted=files.rechecked_not_promoted,
        file_superseded=files.superseded,
        file_interrupted_stages_set_aside=files.interrupted_stages_set_aside,
        artwork_rechecked_not_promoted=artwork_recovery.rechecked_not_promoted,
        artwork_superseded=artwork_recovery.superseded,
        artwork_interrupted_stages_set_aside=artwork_recovery.interrupted_stages_set_aside,
        judgments_remembered=0 if memo is None else memo.remembered,
        judged=0 if memo is None else memo.judged,
        companion_creations_examined=companions,
        companion_removals_examined=companion_removals,
        managed_removals_examined=managed_removals,
        format_conversions_examined=format_conversions,
        plex_nfos_examined=plex_nfos,
        album_covers_examined=album_covers,
        artist_folder_images_examined=artist_folder_images,
        sidecar_settlements_examined=settlements,
        frame_trims_resolved=frame_trims.resolved,
        frame_trims_unresolved=frame_trims.unresolved,
        repairs_examined=repairs,
        file_failures=files.failed,
        album_files_left=tuple(name for outcome in moved_along for name, _why in outcome.stayed),
        step_failures=tuple(checks.failures),
        album_moves_examined=album_moves.examined,
        album_moves_waiting=album_moves.waiting,
        album_moves_attention=album_moves.attention,
        held_files_returned=held_files,
        hidden_folders_left=folders_left,
    )


def recover_interrupted_jobs(session_factory: SessionFactory) -> int:
    """Mark scan jobs and identification research abandoned by a previous process resumable.

    The desktop app has always run this at startup; since 0.7.29 the automation API and MCP
    servers run it too once they hold the writer lease, as no other process can then be
    researching. Before that a server never did: after Deep Research of one track raised three
    times, its three runs, their catalog lookups and the source stayed "running"/"querying"
    while the server kept running. Each queued or running run fails retryably with its open
    attempts (``recover_interrupted``), and its source shows identification "failed", so the
    next pass researches it again.
    """

    # A failed scan query must not roll back the research repair, or vice versa.
    checks = _RecoveryChecks()
    timestamp = datetime.now(UTC)
    recovered = 0
    with checks.part("interrupted scans", "scan"), session_factory.begin() as session:
        recovered = ScanJobRepository(session).recover_stale_running(stale_before=timestamp)
    with checks.part("interrupted research", "research"), session_factory.begin() as session:
        recovered += IdentificationWorkRepository(session).recover_interrupted(now=timestamp)
    # 0.9.9: only their Activity rows get an end. Nothing is sent to Plex again.
    with checks.part("unfinished changes of Plex", "plex"):
        close_unfinished_plex_changes(session_factory)
    checks.raise_if_failed()
    return recovered
