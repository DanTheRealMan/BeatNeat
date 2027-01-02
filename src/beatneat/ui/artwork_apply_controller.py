"""Writing the chosen cover into the selected proposal's files, and undoing it.

``ArtworkApplyController`` embeds the cover the reviewer chose (in
``window.artwork_lookup_controller``): it resolves which tracks share it (the album cohort,
confirmed when the scope is wider than the selection), runs the preflight off the GUI thread
(``FilePreflightWorker``), asks once through the structured write confirmation, and writes
through ``ArtworkMutationWorker`` (at most ``_MAX_PARALLEL_ARTWORK_WRITES`` files at a time)
with the verified backup, journal and Undo every write keeps. An Apply that carries a cover
with its tags hands it here (``start_bundled_artwork_apply``). **Undo** reverts the last cover
write from its receipt.

0.8.65: a cover an approval saved (``application/saved_covers``) is embedded by every Apply. One
Apply carries it as its bundled cover; after a Bulk Apply or a queued Apply, Review's refresh
names the written files (``note_written_paths``) and, once the writes rest, the saved covers
those files still wait for are embedded here (``embed_saved_covers``), each through the same
verified artwork transaction with its own backup, journal and Undo. A cover write then settles
the saved cover it embedded, so no later Apply writes it again.

0.8.65 verification: at its start a window reads the covers still owed off its thread and writes
only those an Apply's confirmation listed (sealed, then held or failed); every other one waits for
Activity's Write them now. A window that doesn't hold writing tries none: Activity's band shows
them and Write them now asks the writer. A cover that waits (a changed file, Settings' Cover
field write policy) says "Cover waiting: ...", never that a transaction failed.

Its jobs are on the job base (0.8.22): ``preflight_job`` (key ``artwork_preflight``, the
checks before a cover write) and ``mutation_job`` (``artwork_mutation``, the write of one album's
files, each a verified write of its own); both finish in seconds and cannot stop part-way, which
their controls' tooltips say. ``closeEvent`` waits for a running write. The restart-safe Undo
receipt (``_last_artwork_receipt``) stays on the window.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from PySide6.QtCore import Qt, QThread, QTimer, Slot
from PySide6.QtWidgets import QMessageBox

from beatneat.application.album_artwork_cohort import (
    AlbumArtworkCohort,
    AlbumArtworkCohortService,
    artwork_paths_equivalent,
    bind_artwork_cohort_primary,
)
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationError,
    ArtworkMutationExecutor,
    ArtworkMutationReceipt,
    ArtworkProvenance,
    ChangedArtworkSource,
)
from beatneat.application.artwork_projection import (
    ArtworkProjectionResult,
    ArtworkProjectionService,
)
from beatneat.application.backup_policy import release_after_write
from beatneat.application.companion_creation import CompanionCreationService
from beatneat.application.cover_companions import (
    CoverCompanion,
    finish_cover_companions,
    plan_cover_companions,
    publish_cover_companions,
    selected_archive_release,
    verify_cover_companions,
)
from beatneat.application.cover_originals import require_folder_originals
from beatneat.application.external_edits import changed_file
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import (
    SourceIdentity,
    keep_artist_list_version,
    keeps_id3v24,
)
from beatneat.application.provider_runtime import (
    create_artwork_discovery_service,
    create_cover_art_archive_gateway,
)
from beatneat.application.recovery_reservation import ApplyReservation
from beatneat.application.restored_file import shown_notices
from beatneat.application.review_tag_history import remember
from beatneat.application.reviewed_cover_store import (
    ReviewedCoverStore,
    reviewed_cover_store_for,
)
from beatneat.application.saved_cover_writes import (
    CHANGED,
    WAITING_PREFIX,
    owed_saved_covers,
    settle_lost_records,
    waiting_reason,
    write_saved_covers,
)
from beatneat.application.saved_covers import (
    SavedCover,
    confirmed_cover_source,
    covers_waiting_after_apply,
    kept_after_undo,
    kept_after_undo_sentence,
    saved_cover_for,
    settle_embedded,
    stored_payload,
    withdraw_saved_cover,
)
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import inspect_media, media_format_for_path
from beatneat.config import AppPaths
from beatneat.db.artwork_execution_repository import (
    ArtworkAuthorizationRepository,
    ArtworkExecutionSnapshotRepository,
)
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import database_path_of
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import CandidateRecord
from beatneat.domain.pipeline import ReviewState
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.ui import plex_undo, thread_lifetime, write_questions
from beatneat.ui.background_workers import (
    ArtworkMutationResult,
    ArtworkMutationWorker,
    FilePreflightWorker,
)
from beatneat.ui.desktop_writer import lease_refusal
from beatneat.ui.home_workspace import plural
from beatneat.ui.image_decode import decode_image, encode_image
from beatneat.ui.messages_review import RUN_HISTORY_UNDO
from beatneat.ui.messages_tools_shared import WRITE_STOPPED, WRITE_STOPPED_CHECK
from beatneat.ui.notices import show_notice
from beatneat.ui.review_items import require_reviewer_artwork_file_unchanged
from beatneat.ui.review_records import (
    ArtworkApplyPreflight,
    BundledArtworkIntent,
    SharedArtworkProposal,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import BannerSpec
from beatneat.ui.window_jobs import NOTE_ONE_WRITE, JobController, JobControls, WindowJob
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.write_confirmation import confirm_write, spec_from_legacy
from beatneat.ui.write_dialog import WriteDialogSpec

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


_LOGGER = logging.getLogger(__name__)
# A confirmed cover that waited while its Apply was undone: nothing failed, and it is not written.
_APPLY_UNDONE = "This Apply was undone, so its cover was not written."
_MAX_PARALLEL_ARTWORK_WRITES = 4
# 0.8.64: the two rooms one cover preflight checks (the whole album's, and the selected track's
# alone), until the confirmation picks one.
_ALBUM_ROOM = "album"
_TRACK_ROOM = "track"
# 0.8.65: how often the saved covers of an Apply's files look again whether the job that
# holds them back has ended (a quarter second). They wait for as long as it runs: before its
# review they gave up after half an hour, and nothing tried them again.
_SAVED_COVER_WAIT_MS = 250


def embedded_artwork_for_file(
    payload: ArtworkImageBytes, *, maximum: int, source: Path | None
) -> EmbeddedArtwork:
    """The picture as it is embedded in ``source``: as it is when it fits the largest cover side
    and the file's format takes it (0.7.41: WebP only in MP3), else scaled and encoded again
    (PNG stays PNG, the rest JPEG at quality 92).

    0.8.65 review: the one rule for every desktop cover write (the chosen cover, a bundled one,
    a saved one). It was two copies, ``embedded_artwork_from_image`` and the controller's
    ``_embedded_artwork_for_settings``. ``QImage`` only, decoded and encoded without the
    interpreter lock in Qt's image locks (``ui/image_decode``), so a worker can call it."""

    image = decode_image(payload.data)
    if image.isNull():
        raise ValueError("The selected artwork could not be decoded for embedding.")
    target_format = None if source is None else media_format_for_path(source)
    format_requires_transcode = target_format is not None and not target_format.accepts_artwork(
        payload.content_type
    )
    if image.width() <= maximum and image.height() <= maximum and not format_requires_transcode:
        return EmbeddedArtwork(payload.data, payload.content_type)
    scaled = image.scaled(
        maximum,
        maximum,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    output_mime = (
        "image/png" if payload.content_type in {"image/png", "image/webp"} else "image/jpeg"
    )
    encoded = encode_image(scaled, b"png" if output_mime == "image/png" else b"jpeg", 92)
    if not encoded:
        raise ValueError("The selected artwork could not be scaled safely.")
    return EmbeddedArtwork(encoded, output_mime)


def waiting_covers_title(count: int) -> str:
    """The one name and count of the covers waiting to be written (0.8.65 trial merge): the
    desktop's banner and Activity's band say the same (every owed cover, each confirmed with
    its approval: what Write them now offers)."""

    return (
        f"{plural(count, 'confirmed cover')} {'is' if count == 1 else 'are'} waiting to be written"
    )


def waiting_covers_banner_text(*, server_writes: bool, confirmed_at_apply: int) -> str:
    """What really happens to the waiting covers while this window doesn't hold writing: the
    writer writes the ones an Apply confirmed when it takes over writing (its start-up
    catch-up); once the automation server holds writing it has already tried them, so only
    Write them now writes them."""

    if server_writes:
        return (
            "The background server holds writing and has already tried the waiting covers an "
            "Apply confirmed. Write them now in Activity writes them through it."
        )
    if confirmed_at_apply:
        return (
            "The background server, or this window once it holds writing, writes the waiting "
            "covers an Apply confirmed when it starts writing. Write them now in Activity writes "
            "the rest."
        )
    return (
        "The background server, or this window once it holds writing, doesn't write these "
        "waiting covers by itself: Write them now in Activity writes them."
    )


def _size_or_nothing(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class ArtworkApplyController(JobController):
    """Embeds the chosen cover through the verified write path, and undoes it."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22: the checks and the write on the job base.
        self.preflight_job: WindowJob[FilePreflightWorker] = WindowJob(
            "artwork_preflight",
            closing_status="Waiting for artwork safety checks before exit...",
            label="Checking a cover before writing",
            controls=JobControls(
                pause_note=(
                    "The checks before a cover write take a few seconds and change nothing; "
                    "they can't hold part-way."
                ),
                stop_note=(
                    "The checks before a cover write take a few seconds and change nothing; "
                    "close the question that follows to write nothing."
                ),
            ),
        )
        self.mutation_job: WindowJob[ArtworkMutationWorker] = WindowJob(
            "artwork_mutation",
            closing_status="Waiting for the cover write to finish before exit...",
            label="Embedding covers",
            controls=JobControls(
                pause_note=(
                    "An album's cover write runs its files' verified writes together and "
                    "finishes in seconds: it can't hold part-way."
                ),
                stop_note=NOTE_ONE_WRITE,
                writes_files=True,
            ),
        )
        self._shared_artwork_proposals: dict[Path, SharedArtworkProposal] = {}
        # 0.8.65: the files an Apply wrote whose approval saved a cover, until the running
        # writes rest; and the records of those applied with Keep current artwork ticked (their
        # saved cover is withdrawn instead of embedded).
        self._saved_cover_paths: set[Path] = set()
        self._confirmed_bulk_covers: dict[int, SavedCover] = {}
        self._saved_cover_kept_records: set[int] = set()
        # 0.8.65 review: the track whose Apply was clicked with Keep current artwork ticked, by
        # the name it had and its Library record, as the box was at the click. Before, the box
        # was read when Review refreshed after the write, so a tick made meanwhile on another
        # selection could withdraw a saved cover (and an untick keep one).
        self._kept_current_at_click: dict[Path, int] = {}
        # 0.8.65 review: the saved covers already read whose file research or library
        # processing is reading, by record: looked at again without reading the database.
        self._saved_covers_being_read: dict[int, SavedCover] = {}
        self._saved_cover_timer = QTimer(self._window)
        self._saved_cover_timer.setSingleShot(True)
        self._saved_cover_timer.setInterval(_SAVED_COVER_WAIT_MS)
        self._saved_cover_timer.timeout.connect(self._embed_saved_covers_when_idle)
        # 0.8.65 review: once the window is up, the saved covers a write applied and never
        # embedded (the window closed first, or a job held them) are read from the database,
        # off the window's thread, and written as an Apply's are.
        self._saved_cover_catch_up = True
        self._saved_cover_reader: TaskRunner | None = None
        self._bundles_embedded_during_read: set[str] = set()
        # 0.8.65 verification: covers read off the window's thread (the start-up catch-up's
        # sealed ones, Write them now's confirmed ones), written as read: no read here.
        self._saved_covers_ready: dict[int, SavedCover] = {}
        self._saved_cover_notice_timer = QTimer(self._window)
        self._saved_cover_notice_timer.setSingleShot(True)
        self._saved_cover_notice_timer.setInterval(10_000)
        self._saved_cover_notice_timer.timeout.connect(self.resume_confirmed_cover_writes)
        # The running cover write is the saved covers' (its outcome is worded as theirs).
        self._saved_cover_write_running: tuple[SavedCover, ...] = ()
        self._saved_cover_timer.start()
        self._confirmed_cover_paths: set[Path] = set()
        self._bundled_apply_operation_id: str | None = None
        self._saved_cover_intent: tuple[tuple[Path, str], BundledArtworkIntent | None] | None = None
        self._shows_mutation_progress = False
        # 0.8.64: the cover write's room in the recovery folder, from its checks (the preview)
        # to its write, with one owner (application/recovery_reservation): given back exactly
        # once when no write takes it (declined, refused, failed, cancelled, closed).
        self._preview_reservation: ApplyReservation | None = None
        self._write_reservation: ApplyReservation | None = None
        self._retain_write_backup = False
        self._bundled_artwork_scope: tuple[Path, ...] | None = None
        self._bundled_artwork_retry = QTimer(self)
        self._bundled_artwork_retry.setSingleShot(True)
        self._bundled_artwork_retry.setInterval(250)
        self._bundled_artwork_retry.timeout.connect(self.start_bundled_artwork_apply)

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.preflight_job, self.mutation_job)

    # -- covers saved by an approval (0.8.65) -----------------------------------------------

    def saved_cover_store(self) -> ReviewedCoverStore:
        """The reviewed-cover store beside this window's database: where an approval keeps the
        chosen picture (whatever Full Auto's setting for that store says)."""

        database_path = (
            database_path_of(self._window._session_factory)
            or AppPaths.from_platform().database_path
        )
        return reviewed_cover_store_for(database_path.parent)

    def saved_cover_intent(self, candidate_id: str, *, chosen: bool) -> BundledArtworkIntent | None:
        """The cover the approval of ``candidate_id`` saved, for the Apply of the selected
        proposal, when the window shows no cover for it (``chosen``: one is shown and included;
        that one is the Apply's then, and one shown with Keep current artwork ticked stays out).

        Only a row the queue marks is read (its decision and its picture: one track's)."""

        window = self._window
        selection = window.review_selection
        settings = window._user_settings
        path = selection.review_path
        if path is not None and selection.candidate_id == candidate_id:
            self._kept_current_at_click.pop(path, None)
            # A cover is shown and left out: Keep current artwork is ticked at this click.
            if not chosen and selection.artwork_candidate is not None:
                record_id = self._record_id(path)
                if record_id is not None:
                    self._kept_current_at_click[path] = record_id
        if (
            chosen
            or path is None
            or selection.candidate_id != candidate_id
            or selection.artwork_candidate is not None
            or not settings.embed_artwork
            or not settings.backup_directory
        ):
            return None
        row = window.review_queue_controller.review_items_at((path,)).get(path)
        if row is None or not row.saved_cover:
            return None
        key = (path, candidate_id)
        if self._saved_cover_intent is not None and self._saved_cover_intent[0] == key:
            return self._saved_cover_intent[1]
        intent: BundledArtworkIntent | None = None
        try:
            with window._session_factory() as session:
                saved = saved_cover_for(session, path, candidate_id=candidate_id)
            payload = None if saved is None else stored_payload(self.saved_cover_store(), saved)
            if saved is not None and payload is not None:
                intent = BundledArtworkIntent(
                    candidate_id=candidate_id,
                    payload=payload,
                    provenance=saved.provenance(),
                    backup_directory=Path(settings.backup_directory),
                    keep_artist_list_version=keeps_id3v24(settings),
                )
        except Exception:  # an unreadable store or record: this Apply writes the tags only
            intent = None
        self._saved_cover_intent = (key, intent)
        return intent

    def note_written_paths(self, paths: Sequence[Path]) -> None:
        """Review is refreshing these files after a change (an Apply names the files it wrote,
        old and new names). Those whose approval saved a cover are remembered; once the running
        writes rest, the covers their Apply still owes are embedded.

        Only the loaded rows are asked (the queue marks a row with a saved cover), so every
        other change costs a lookup per named file and no read."""

        window = self._window
        self._saved_cover_intent = None
        try:
            rows = window.review_queue_controller.review_items_at(tuple(paths))
            # Only a row that was approved and not written yet: an Apply's file. An Undo of an
            # applied row, or any other change, never brings a cover write with it.
            marked = {
                path
                for path, row in rows.items()
                if row.saved_cover
                and row.review_state == ReviewState.APPROVED.value
                and row.candidate_status != "applied"
            }
            # The tracks whose Apply was clicked with Keep current artwork ticked (read at the
            # click, never here): their saved cover is withdrawn instead of embedded.
            clicked = [
                kept
                for kept in self._kept_current_at_click
                if any(artwork_paths_equivalent(kept, path) for path in paths)
            ]
            kept_records = {self._kept_current_at_click.pop(kept) for kept in clicked}
            if not marked:
                return
            self._saved_cover_kept_records.update(kept_records)
            self._saved_cover_paths.update(marked)
        except Exception:
            # Review's refresh never fails for this: the covers stay saved, and the next start
            # catches up on them (Embed on the row writes one now).
            return
        self._saved_cover_timer.start()

    def note_confirmed_bulk_covers(
        self, written_paths: Sequence[Path], covers: Sequence[SavedCover]
    ) -> None:
        """Queue only the pictures shown for members that actually committed."""
        written = {path.absolute() for path in written_paths}
        for cover in covers:
            if cover.path.absolute() in written:
                self._saved_cover_paths.add(cover.path)
                self._confirmed_bulk_covers[cover.inventory_record_id] = cover
        if self._saved_cover_paths:
            self._saved_cover_timer.start()

    def _saved_covers_held(self) -> bool:
        """Whether a running job holds the saved covers' write back: one that writes or moves
        files, or reads every file (a scan, a check). The automatic Plex step, research, library
        processing and Review's cover search never hold it back (0.8.65 review): they read the
        Library, a server or a provider, and each file research or library processing is
        reading is left out of the write by itself (``_embed_saved_covers_when_idle``)."""

        return self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=True,
            ignore_cover_discovery=True,
            ignore_automatic_plex=True,
        )

    def resume_confirmed_cover_writes(self) -> None:
        """Refresh what is owed after startup or a writing-role change."""
        window = self._window
        if not getattr(window, "_components_shut_down", False) and not window._safe_mode:
            self._saved_cover_catch_up = True
            self._saved_cover_timer.start()

    def waiting_cover_count(self) -> int:
        being_read = {saved.path for saved in self._saved_covers_being_read.values()}
        return len(self._saved_cover_paths | self._confirmed_cover_paths | being_read)

    def note_confirmed_cover(self, source: Path, operation_id: str) -> None:
        self._confirmed_cover_paths.add(source)
        self._bundled_apply_operation_id = operation_id

    @Slot()
    def _embed_saved_covers_when_idle(self) -> None:
        """Embed the saved covers the remembered files still wait for, once no write runs."""

        window = self._window
        if window._close_committed:
            return  # The close pause still processes timers. Leave these for the next start.
        # Merge the startup snapshot with the pending confirmations before dispatch.
        # Otherwise its late result can requeue a cover that just finished writing.
        if self._saved_cover_write_running or (
            self._saved_cover_reader is not None and self._saved_cover_reader.busy
        ):
            self._saved_cover_timer.start()
            return
        if self._saved_cover_catch_up:
            self._saved_cover_catch_up = False
            self._read_owed_saved_covers()
            if self._saved_cover_paths or self._saved_covers_ready or self._saved_covers_being_read:
                self._saved_cover_timer.start()
            return
        if window._safe_mode or window.database_writer_state != "ready":
            return
        if window._pending_bundled_artwork_source is not None:
            self._saved_cover_timer.start()
            return
        if (
            not self._saved_cover_paths
            and not self._saved_covers_being_read
            and not self._saved_covers_ready
        ):
            return
        if self._saved_covers_held():
            # Tried again when the job ends, however long it runs; meanwhile the covers stay
            # saved and their rows say so.
            self._saved_cover_timer.start()
            return
        # 0.8.65 verification: covers already read off the window's thread wait like a file
        # being read meanwhile, and are written as read.
        self._saved_covers_being_read.update(self._saved_covers_ready)
        self._saved_covers_ready.clear()
        # 0.8.65 review: a file read meanwhile is looked at again in memory. Before, each look
        # (four a second) read the database again and wrote the status line.
        freed = [
            saved
            for saved in self._saved_covers_being_read.values()
            if not window._background_processing_conflicts((saved.path,))
        ]
        for saved in freed:
            del self._saved_covers_being_read[saved.inventory_record_id]
        if not self._saved_cover_paths:
            if self._saved_covers_being_read:
                self._saved_cover_timer.start()
            if freed:
                self.embed_saved_covers(tuple(freed))
            return
        paths = tuple(sorted(self._saved_cover_paths))
        confirmed, self._confirmed_bulk_covers = self._confirmed_bulk_covers, {}
        kept_records = set(self._saved_cover_kept_records)
        self._saved_cover_paths.clear()
        self._saved_cover_kept_records.clear()
        status = window.review_page.cover_art_metadata_status
        try:
            with window._session_factory() as session:
                waiting = covers_waiting_after_apply(session, paths)
            # A renamed file is found by its record, whatever name the tick was made under.
            declined = [saved for saved in waiting if saved.inventory_record_id in kept_records]
            if declined:
                with window._session_factory.begin() as session:
                    for saved in declined:
                        withdraw_saved_cover(
                            session,
                            saved.path,
                            message="Applied with Keep current artwork ticked.",
                        )
                waiting = [saved for saved in waiting if saved not in declined]
            left = confirmed.keys() - {saved.inventory_record_id for saved in waiting}
            undone = 0
            if left:
                with window._session_factory() as session:
                    undone = kept_after_undo(session, [confirmed[record].path for record in left])
        except Exception as exc:  # the covers stay saved; the next Apply of these files asks again
            status.setText("The saved covers of the applied files could not be read.")
            status.setToolTip(safe_status_error(str(exc)))
            return
        if confirmed:
            matched: list[SavedCover] = []
            for saved in waiting:
                planned = confirmed.get(saved.inventory_record_id)
                if planned is None:
                    matched.append(saved)
                elif (saved.decision_id, saved.sha256) == (planned.decision_id, planned.sha256):
                    # Re-reading the file after a delay must preserve a fresh confirmation.
                    if planned.backup_retained is not None:
                        saved = replace(
                            saved,
                            backup_retained=planned.backup_retained or saved.backup_promised,
                        )
                    matched.append(saved)
            waiting = matched
            waiting_ids = {saved.inventory_record_id for saved in waiting}
            missing = confirmed.keys() - waiting_ids
            if missing and len(missing) == undone:
                status.setText(kept_after_undo_sentence(undone))
            elif missing:
                status.setText("A saved cover changed after Apply was confirmed. Review it again.")
        # 0.8.65 review: a file research or library processing is reading right now waits for
        # the read to end; the others are written. Before, only the batch's first file was
        # checked, so a later one could be written while it was being read.
        being_read = [
            saved for saved in waiting if window._background_processing_conflicts((saved.path,))
        ]
        if being_read:
            self._saved_covers_being_read.update(
                (saved.inventory_record_id, saved) for saved in being_read
            )
            self._saved_cover_timer.start()
            waiting = [saved for saved in waiting if saved not in being_read]
        # The same committed file can be ready both from the startup read and this Apply.
        # A stronger backup promise must not schedule a second write.
        ready = {saved.inventory_record_id: saved for saved in waiting}
        for saved in freed:
            prior = ready.get(saved.inventory_record_id)
            if prior is None:
                ready[saved.inventory_record_id] = saved
            elif (
                saved.decision_id == prior.decision_id
                and saved.sha256 == prior.sha256
                and saved.backup_retained is True
            ):
                ready[saved.inventory_record_id] = replace(prior, backup_retained=True)
        if ready:
            self.embed_saved_covers(tuple(ready.values()))

    def _read_owed_saved_covers(self) -> None:
        """Read, off the window's thread, the saved covers a write applied and never embedded
        (``application/saved_cover_writes.owed_saved_covers``: each one's records too, so the
        window's thread reads none). A failed read changes nothing: the covers stay saved. A
        window that holds writing first records the covers already in their files whose record
        was lost (``settle_lost_records``)."""

        factory = self._window._session_factory
        settles = self.window_writes()
        reader = self._saved_cover_reader
        if reader is None:
            reader = self._saved_cover_reader = TaskRunner(self._window)
            reader.succeeded.connect(self._owed_saved_covers_read)

        def read(_progress: object) -> tuple[SavedCover, ...]:
            if settles:
                settle_lost_records(factory)
            with factory() as session:
                return tuple(owed_saved_covers(session))

        if reader.start("saved covers owed", read):
            self._bundles_embedded_during_read.clear()

    def _bundled_cover_embedded(self, cover: SavedCover) -> None:
        """Retire this Apply from the startup snapshot, even if it is still on the way.

        A same-file read can hold a bundled cover between the tag and picture writes.
        Startup sees it as owed in that gap. Retrying that snapshot after success would
        replace the completion message with a refusal. Another Apply keeps its own turn.
        """

        apply_id = cover.apply_operation_id
        if apply_id is None:
            return
        if self._saved_cover_reader is not None and self._saved_cover_reader.busy:
            self._bundles_embedded_during_read.add(apply_id)
        for pending in (self._saved_covers_ready, self._saved_covers_being_read):
            saved = pending.get(cover.inventory_record_id)
            if saved is not None and saved.apply_operation_id == apply_id:
                del pending[cover.inventory_record_id]

    def write_owed_saved_covers(self, covers: Sequence[SavedCover]) -> None:
        """Activity's Write them now (0.8.65 review): the covers its confirmation listed wait as
        an Apply's do, so a job reading or writing them still holds them until it ends. Exactly
        those (0.8.65 verification): each is checked to be still the track's saved cover when
        it is written."""

        self._saved_covers_ready.update((saved.inventory_record_id, saved) for saved in covers)
        self._saved_cover_timer.start()

    def window_writes(self) -> bool:
        """0.8.65 verification: whether this window holds writing (no automation server or
        other process does)."""

        window = self._window
        return (
            window.database_writer_state == "ready"
            and not window.writer_lease_controller.tool_server_connected()
        )

    def _record_id(self, path: Path) -> int | None:
        """The Library record of the track at ``path`` (one indexed read), or None."""

        try:
            with self._window._session_factory() as session:
                resolved = resolve_inventory_path(session, path.absolute())
        except Exception:  # the box then counts as unticked: the cover stays saved
            return None
        return None if resolved is None else int(resolved.inventory_record_id)

    @Slot(str, object)
    def _owed_saved_covers_read(self, _phase: str, result: object) -> None:
        """The owed covers' read (0.8.65; with the verification's catch-up): a window that holds
        writing writes the owed covers an Apply confirmed (sealed: the desktop's confirmation at
        that Apply's click, or the server's seal), each only into the file exactly as its Apply
        left it; every other one waits for Write them now. A window that doesn't hold writing
        writes none and says so in one banner, with the count Activity shows (every owed cover:
        what Write them now offers), and what really happens to them
        (``waiting_covers_banner_text``)."""

        if not isinstance(result, tuple):
            return
        window = self._window
        covers = [
            saved
            for saved in result
            if isinstance(saved, SavedCover)
            and saved.apply_operation_id not in self._bundles_embedded_during_read
        ]
        key = "confirmed-cover-waiting"
        self._saved_cover_notice_timer.stop()
        if self.window_writes():
            window.banners.area.remove(key)
            sealed = [saved for saved in covers if saved.sealed]
            if sealed:
                for saved in sealed:
                    # A manual Write them now can have raised the promise during the read.
                    if saved.inventory_record_id not in self._saved_covers_being_read:
                        self._saved_covers_ready.setdefault(saved.inventory_record_id, saved)
                self._saved_cover_timer.start()
            return
        if not covers:
            window.banners.area.remove(key)
            return
        window.banners.show(
            BannerSpec(
                key=key,
                tone="info",
                title=waiting_covers_title(len(covers)),
                text=waiting_covers_banner_text(
                    server_writes=window.writer_lease_controller.tool_server_connected(),
                    confirmed_at_apply=sum(saved.sealed for saved in covers),
                ),
                state=str(len(covers)),
            )
        )
        self._saved_cover_notice_timer.start()

    def embed_saved_covers(self, waiting: tuple[SavedCover, ...]) -> None:
        """Embed each saved cover in its file through the verified artwork transaction: its own
        authorization, backup, journal, verification and Undo, one file after the other (the
        time grows with the number of saved covers in the Apply, never with the Library)."""

        window = self._window
        settings = window._user_settings
        status = window.review_page.cover_art_metadata_status
        count = plural(len(waiting), "saved cover")
        if not settings.embed_artwork:
            status.setText(
                f"{count} not embedded: cover embedding is off in Settings > Covers and art. "
                "The covers stay saved."
            )
            window.activity_controller.local_covers_finished(waiting, status.text())
            return
        if not settings.backup_directory:
            status.setText(
                f"{count} not embedded: choose a backup folder in Settings > Backups and "
                "recovery. The covers stay saved."
            )
            window.activity_controller.local_covers_finished(waiting, status.text())
            return
        store = self.saved_cover_store()
        backup_root = Path(settings.backup_directory).expanduser().resolve(strict=False)
        maximum = settings.artwork_max_dimension

        def keep_backup(saved: SavedCover) -> bool:
            if saved.backup_retained is not None:
                return saved.backup_retained
            # Older sealed covers predate the choice. A later setting cannot release them.
            return saved.sealed or settings.backup_strategy == "full_file"

        reservation = ApplyReservation()
        controls = window.backup_controls
        factory = window._session_factory

        def apply(progress_callback: Callable[[object], None]) -> ArtworkMutationResult:
            capacity = controls.assess_recovery_capacity(
                backup_root,
                planned_file_count=len(waiting),
                # 0.8.65 review: a file gone since its Apply counts nothing here and fails by
                # itself below; it failed every saved cover of the Apply before.
                planned_bytes=sum(_size_or_nothing(saved.path) for saved in waiting),
                on_reserved=reservation.holder(controls.configured_spelling(backup_root)),
            )
            if not capacity.allowed:
                raise ArtworkMutationError(capacity.message)
            current = {"index": 0}

            def report(value: object) -> None:
                if isinstance(value, dict):
                    finished = value.get("event") != "file_started"
                    value = {
                        **value,
                        "completed": current["index"] + finished,
                        "total": len(waiting),
                    }
                progress_callback(value)

            def write_one(
                saved: SavedCover,
                artwork: EmbeddedArtwork,
                provenance: ArtworkProvenance,
                authorization: ArtworkMutationAuthorization,
                identity: SourceIdentity | None,
            ) -> tuple[ArtworkMutationReceipt, bool]:
                # 0.8.65 verification: still the file as checked, right before the write.
                try:
                    now = saved.path.stat()
                except OSError as exc:
                    raise ArtworkMutationError(CHANGED) from exc
                if identity is not None and (now.st_size, now.st_mtime_ns) != (
                    identity.size_bytes,
                    identity.modified_time_ns,
                ):
                    raise ArtworkMutationError(CHANGED)
                reservation.writing = True  # backups from here on
                result = self._execute_authorized_artwork_cohort(
                    authorizations=[(saved.path, authorization)],
                    artwork=artwork,
                    backup_directory=backup_root,
                    provenance=provenance,
                    primary_source=saved.path,
                    retain_backup=keep_backup(saved),
                    expected_artist_option=keeps_id3v24(settings),
                    progress_callback=report,
                    source_identities=() if identity is None else (identity,),
                )
                kept.extend(result.backup_notices)
                return result.receipt, result.projection_pending

            kept: list[str] = []
            # 0.8.65 review: the steps every route runs (``application/saved_cover_writes``).
            outcome = write_saved_covers(
                factory,
                waiting,
                store=store,
                prepare=lambda payload, path: embedded_artwork_for_file(
                    payload, maximum=maximum, source=path
                ),
                write_one=write_one,
                fatal=lambda exc: lease_refusal(exc) is not None,
                started=lambda index, _saved: current.update(index=index),
                # 0.8.65 verification: Settings' Cover field write policy, file by file.
                policy=settings.field_policy_cover,
            )
            failures = [f"{saved.path.name}: {reason}" for saved, reason in outcome.failed]
            if not outcome.written:
                if outcome.failed and all(waiting_reason(reason) for _s, reason in outcome.failed):
                    # 0.8.65 verification: nothing failed; the covers wait (said, not warned).
                    first, reason = outcome.failed[0]
                    count = plural(len(outcome.failed), "saved cover")
                    words = (
                        reason
                        if len(outcome.failed) == 1
                        else f"{count} wait ({first.path.name}: {reason})"
                    )
                    raise ArtworkMutationError(WAITING_PREFIX + words)
                raise ArtworkMutationError(
                    "No saved cover was embedded; the covers stay saved. " + "; ".join(failures[:3])
                )
            receipts = [receipt for _saved, receipt in outcome.written]
            return ArtworkMutationResult(
                receipt=receipts[0],
                projection_pending=receipts[0].source_path in outcome.projection_pending,
                cohort_receipts=tuple(receipts),
                projection_pending_paths=tuple(outcome.projection_pending),
                backup_retained=keep_backup(outcome.written[0][0]),
                backups_retained_count=sum(keep_backup(saved) for saved, _ in outcome.written)
                + len(kept),
                backup_notices=tuple(kept),
                partial_failure=(
                    None
                    if not failures
                    else f"{plural(len(failures), 'saved cover')} could not be embedded and "
                    f"stay saved; {failures[0]}"
                ),
            )

        if self._start_saved_cover_write(
            apply,
            f"Embedding {count} from the approved changes...",
            protected_paths=tuple(saved.path for saved in waiting),
            reservation=reservation,
            retain_backup=any(keep_backup(saved) for saved in waiting),
        ):
            self._saved_cover_write_running = waiting
        else:
            # Another task started first: the covers stay saved and are tried again when it ends.
            self.note_confirmed_bulk_covers(tuple(saved.path for saved in waiting), waiting)

    def _start_saved_cover_write(
        self,
        action: Callable[..., ArtworkMutationResult],
        status: str,
        *,
        protected_paths: tuple[Path, ...],
        reservation: ApplyReservation,
        retain_backup: bool,
    ) -> bool:
        """Start the write of the covers approvals saved on the cover-write worker; False when
        it may not start now (the covers stay saved and wait).

        It waits only for what ``_saved_covers_held`` names, and for a file research or library
        processing is reading right now (each file it writes, 0.8.65 review). Kept apart from
        ``_start_artwork_mutation``, whose conflict check is the one-file write's."""

        window = self._window
        if (
            self.mutation_job.thread is not None
            or self._saved_covers_held()
            or window._background_processing_conflicts(protected_paths)
        ):
            reservation.give_back()
            return False
        self._hand_reservation_to_write(reservation, retain_backup=retain_backup)
        job = self.mutation_job
        job.begin(None)
        job.thread = QThread(window)
        job.worker = ArtworkMutationWorker(action, accepts_progress=True)
        job.worker.moveToThread(job.thread)
        job.worker.progress.connect(self._on_artwork_mutation_progress)
        job.worker.finished.connect(self._on_artwork_mutation_finished)
        job.worker.failed.connect(self._on_artwork_mutation_failed)
        job.worker.finished.connect(job.thread.quit)
        job.worker.failed.connect(job.thread.quit)
        job.worker.finished.connect(job.worker.deleteLater)
        job.worker.failed.connect(job.worker.deleteLater)
        job.thread.finished.connect(self._on_artwork_mutation_thread_finished)
        job.thread.finished.connect(job.thread.deleteLater)
        window.review_page.cover_art_metadata_status.setText(status)
        window.artwork_lookup_controller.update_artwork_write_actions()
        thread_lifetime.start_worker(job.thread, job.worker)
        return True

    def _settle_saved_covers(
        self,
        result: ArtworkMutationResult,
        source_sha256: str,
        *,
        chosen_for: Path | None = None,
        apply_operation_id: str | None = None,
    ) -> None:
        """A cover write committed (on its worker): the saved cover of each written file, when
        it is the embedded picture, no longer waits for Apply. ``chosen_for``: the file whose
        cover was chosen at the click; another cover saved for it earlier is withdrawn, so no
        later Apply embeds that one over this one. ``apply_operation_id``: the Apply that wrote
        that file's tags just before (its one Undo puts this cover back first). A failure here
        changes no file and leaves the cover saved."""

        factory = self._window._session_factory
        for receipt in result.cohort_receipts or (result.receipt,):
            chosen = chosen_for is not None and artwork_paths_equivalent(
                receipt.source_path, chosen_for
            )
            try:
                with factory.begin() as session:
                    settled = settle_embedded(
                        session,
                        path=receipt.source_path,
                        sha256=source_sha256,
                        operation_id=receipt.operation_id,
                        apply_operation_id=apply_operation_id if chosen else None,
                    )
                    if not settled and chosen:
                        withdraw_saved_cover(
                            session,
                            receipt.source_path,
                            message="Another cover, chosen at the write, was embedded.",
                        )
            except Exception:
                # The write stands. Its saved cover still reads as waiting; the next look at the
                # waiting covers settles it from this write's receipt.
                _LOGGER.warning(
                    "The cover write %s is done, but could not be recorded. The next look at the "
                    "waiting covers records it.",
                    receipt.operation_id,
                    exc_info=True,
                )
                continue

    def shutdown(self) -> None:
        self._bundled_artwork_retry.stop()
        self._drop_preview_reservation()  # 0.8.64: the window closes: no write takes it
        self._saved_cover_timer.stop()  # 0.8.65: the covers stay saved; the next start writes them
        self._saved_cover_notice_timer.stop()
        if self._saved_cover_reader is not None:
            self._saved_cover_reader.discard()
        super().shutdown()

    def _begin_preview_reservation(self) -> ApplyReservation:
        self._drop_preview_reservation()
        reservation = self._preview_reservation = ApplyReservation()
        return reservation

    def _drop_preview_reservation(self) -> None:
        """0.8.64: the checks ended without a write: their room goes back (a check still
        running gives its own back as soon as it makes it)."""

        reservation, self._preview_reservation = self._preview_reservation, None
        if reservation is not None and not reservation.handed_to_write:
            reservation.give_back()

    def _hand_reservation_to_write(
        self, reservation: ApplyReservation | None, *, retain_backup: bool
    ) -> None:
        """0.8.64: the write takes the room: kept while its backups stay (see the end)."""

        if reservation is None:
            return
        reservation.handed_to_write = True
        if self._preview_reservation is reservation:
            self._preview_reservation = None
        self._write_reservation = reservation
        self._retain_write_backup = retain_backup

    def _end_write_reservation(self, *, committed: bool, partial: bool = False) -> None:
        """0.8.64: a committed cover write keeps its room only while its backups stay (Backup
        strategy: full files, or a track it refused: its backup may stay); a failed one keeps it
        once it began writing, else gives it back."""

        reservation, self._write_reservation = self._write_reservation, None
        if reservation is None:
            return
        keep = (self._retain_write_backup or partial) if committed else reservation.writing
        if keep:
            reservation.keep()
        else:
            reservation.give_back()

    def resolve_artwork_cohort(
        self,
        source: Path,
        *,
        candidate: CandidateRecord,
        album: str | None = None,
        artist: str | None = None,
    ) -> AlbumArtworkCohort:
        """Return an immutable, candidate-bound, accessible exact-album cohort."""

        source = source.expanduser().resolve(strict=False)
        if self._window._user_settings.artwork_scope == "selected":
            from beatneat.ui.messages_pages import COVER_ONLY

            return AlbumArtworkCohort(
                album or candidate.album or "",
                artist or candidate.artist or "",
                (source,),
                candidate_id=candidate.id,
                shareable=False,
                scope_reason=COVER_ONLY(),
            )
        cohort = AlbumArtworkCohortService(self._window._session_factory).resolve_candidate(
            source,
            candidate,
            album=album,
            artist=artist,
            # 0.8.36 (part RA): Review's loaded rows when current (the whole queue was read).
            review_rows=self._window.review_queue_controller.queue_rows_for_cohorts(),
        )
        usable = [cohort.paths[0]]
        for sibling in cohort.paths[1:]:
            try:
                if sibling.is_file() and not sibling.is_symlink():
                    usable.append(sibling)
            except OSError:
                continue
        return replace(cohort, paths=tuple(usable))

    def _confirm_shared_artwork_scope(
        self,
        source: Path,
        *,
        cohort: AlbumArtworkCohort,
    ) -> tuple[Path, ...]:
        """Ask whether one approved cover should be reused across its bound album siblings."""

        resolved_source = source.expanduser().resolve(strict=False)
        normalized_paths = bind_artwork_cohort_primary(source, cohort.paths)
        if (
            self._window._user_settings.artwork_scope == "selected"
            or not cohort.shareable
            or cohort.candidate_id is None
            or not cohort.paths
            or not artwork_paths_equivalent(cohort.paths[0], resolved_source)
            or len(cohort.paths) <= 1
        ):
            return (resolved_source,)
        siblings = tuple(path for path in normalized_paths if path != resolved_source)
        box = show_notice("box", self._window)
        box.setObjectName("sharedArtworkConfirmationDialog")
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Apply Artwork To Matching Album Tracks?")
        box.setText(
            f"{source.name} is bound to {cohort.artist} — {cohort.album}.\n"
            f"{plural(len(siblings), 'other track')} "
            f"{'shares' if len(siblings) == 1 else 'share'} that exact verified album identity."
        )
        box.setInformativeText(
            "Apply this approved cover to all matching current or proposed album tracks? "
            "Choose No to update only the selected track."
        )
        box.setDetailedText("\n".join(str(path) for path in siblings))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.Yes)
        return (
            normalized_paths if box.exec() == QMessageBox.StandardButton.Yes else (resolved_source,)
        )

    @Slot()
    def begin_artwork_embed(self) -> None:
        """Validate cheap prerequisites, then inspect the source outside the GUI thread."""

        if self._window._close_committed:
            return
        page = self._window.review_page
        if self._window._safe_mode:
            message = "Artwork writes are disabled in Safe Mode"
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=self._window.review_selection.review_path or "No Review file selected",
                message=message,
            )
            return
        if blocker := self._window._blocking_job_key(
            ignore_identification=True,
            ignore_library_processing=True,
        ):
            message = self._window._retry_after_job(blocker)
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=self._window.review_selection.review_path or "No Review file selected",
                message=message,
            )
            return
        source = self._window.review_selection.review_path
        candidate_id = self._window.review_selection.candidate_id
        payload = self._window.review_selection.artwork_payload
        provenance = self._window.review_selection.artwork_provenance
        backup = self._window._user_settings.backup_directory
        if source is None or candidate_id is None:
            message = "Select exactly one Review proposal before embedding artwork."
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path="No Review file selected",
                message=message,
            )
            return
        if self._window._background_processing_conflicts((source,)):
            message = "Artwork embedding paused because this exact track is still being processed."
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=source,
                message=message,
            )
            return
        if not self._window._user_settings.embed_artwork:
            message = (
                "Enable artwork embedding in "
                "Settings > Covers and art > Writing covers before continuing."
            )
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=source,
                message=message,
            )
            return
        if not backup:
            message = (
                "Choose a verified backup directory in Settings > Backups and recovery > Backups "
                "and Undo before continuing."
            )
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=source,
                message=message,
            )
            return
        if self._window.review_selection.artwork_candidate is None:
            message = "Find cover art and select one candidate before embedding it."
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=source,
                message=message,
            )
            return
        if self._window._artwork_workflow_operation_id is None:
            self._window._artwork_workflow_operation_id = uuid4().hex
        if payload is None or provenance is None:
            self._window._pending_artwork_embed_generation = (
                self._window.review_selection.artwork_generation
            )
            self._window.artwork_lookup_controller.start_selected_artwork_fetch("embed")
            return
        generation = self._window.review_selection.artwork_generation
        review_candidate = next(
            (
                candidate
                for candidate in self._window.review_selection.candidates
                if candidate.id == candidate_id
            ),
            None,
        )
        if review_candidate is None:
            message = "Artwork context changed before safety checks; source unchanged."
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="CANCELLED",
                source_path=source,
                message=message,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            return
        settings = self._window._user_settings
        discovered = self._window._artwork_discovery
        chosen = self._window.review_selection.artwork_candidate
        factory = self._window._session_factory
        backup_root = Path(backup).expanduser().resolve(strict=False)
        reservation = self._begin_preview_reservation()
        controls = self._window.backup_controls

        def prepare() -> ArtworkApplyPreflight:
            spelled = controls.configured_spelling(backup_root)
            cohort = self.resolve_artwork_cohort(
                source,
                candidate=review_candidate,
                album=review_candidate.album,
                artist=review_candidate.artist,
            )
            cohort_sources = cohort.paths
            identities = tuple(capture_source_identity(path) for path in cohort_sources)
            inspections = tuple(inspect_media(path) for path in cohort_sources)
            release = None
            if (
                chosen is not None
                and settings.online_lookup_enabled
                and (settings.artwork_save_back_cover or settings.artwork_save_disc_images)
            ):
                release = selected_archive_release(
                    discovered,
                    chosen.image,
                    load=lambda identity: create_cover_art_archive_gateway(
                        factory,
                        settings,
                    ).release(identity),
                )
            retained, companions = plan_cover_companions(
                factory,
                cohort_sources,
                settings=settings,
                backup_root=backup_root,
                front=payload,
                release=release,
                load_image=lambda bound, item: create_artwork_discovery_service(
                    factory,
                    settings,
                ).fetch_full_resolution(bound, item),
            )
            if companions and settings.backup_strategy != "full_file":
                raise ValueError("Choose full-file backups before creating album image files.")
            primary_companions = tuple(
                item for item in companions if item.target.parent == source.parent
            )
            return ArtworkApplyPreflight(
                generation=generation,
                source=source,
                candidate_id=candidate_id,
                payload=payload,
                provenance=provenance,
                backup_directory=backup_root,
                inspection=inspections[0],
                recovery_capacity=controls.assess_recovery_capacity(
                    backup_root,
                    planned_file_count=len(cohort_sources) + len(companions),
                    planned_bytes=(
                        sum(path.stat().st_size for path in cohort_sources)
                        + sum(len(item.image.data) for item in companions)
                    ),
                    on_reserved=reservation.holder(spelled, _ALBUM_ROOM),
                ),
                primary_recovery_capacity=controls.assess_recovery_capacity(
                    backup_root,
                    planned_file_count=1 + len(primary_companions),
                    planned_bytes=(
                        source.stat().st_size
                        + sum(len(item.image.data) for item in primary_companions)
                    ),
                    on_reserved=reservation.holder(spelled, _TRACK_ROOM),
                ),
                cohort=cohort,
                cohort_sources=cohort_sources,
                cohort_inspections=inspections,
                source_identities=identities,
                retained_cover=retained,
                companion_images=companions,
                keep_artist_list_version=keeps_id3v24(settings),
                artwork_scope=settings.artwork_scope,
                artwork_selection=settings.artwork_selection,
                artwork_replacement=settings.artwork_replacement,
            )

        self._start_artwork_preflight(prepare)

    def _start_artwork_preflight(self, action: Callable[[], ArtworkApplyPreflight]) -> None:
        page = self._window.review_page
        if self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=True,
        ) or (
            self._window.review_selection.review_path is not None
            and self._window._background_processing_conflicts(
                (self._window.review_selection.review_path,)
            )
        ):
            message = "Artwork safety checks could not start because another task became active."
            page.cover_art_metadata_status.setText(message)
            if self._window._artwork_workflow_operation_id is not None:
                self._window._record_workflow_activity(
                    operation_kind="artwork_embed",
                    event_type="BLOCKED",
                    source_path=self._window.review_selection.review_path or "Selected Review file",
                    message=message,
                    operation_id=self._window._artwork_workflow_operation_id,
                )
                self._window._artwork_workflow_operation_id = None
            return
        self.preflight_job.begin(None)
        self.preflight_job.thread = QThread(self._window)
        self.preflight_job.worker = FilePreflightWorker(action)
        self.preflight_job.worker.moveToThread(self.preflight_job.thread)
        self.preflight_job.worker.finished.connect(self._on_artwork_preflight_finished)
        self.preflight_job.worker.failed.connect(self._on_artwork_preflight_failed)
        self.preflight_job.worker.finished.connect(self.preflight_job.worker.deleteLater)
        self.preflight_job.worker.failed.connect(self.preflight_job.worker.deleteLater)
        page.cover_art_metadata_status.setText(
            "Checking source and artwork safety in the background..."
        )
        page.cover_art_metadata_status.setToolTip(
            "Reading the current file without blocking the interface or changing the source."
        )
        self._window.artwork_lookup_controller.update_artwork_write_actions()
        thread_lifetime.start_worker(self.preflight_job.thread, self.preflight_job.worker)

    def _finish_artwork_preflight_thread(self) -> None:
        thread = self.preflight_job.thread
        if thread is not None and thread_lifetime.release_worker(thread, self.preflight_job.worker):
            thread.deleteLater()
        self.preflight_job.thread = None
        self.preflight_job.worker = None
        self.preflight_job.release()
        self._window.artwork_lookup_controller.update_artwork_write_actions()

    @Slot(object)
    def _on_artwork_preflight_finished(self, result: object) -> None:
        try:
            self._present_artwork_preflight(result)
        finally:
            # 0.8.64: a confirmation declined, a refusal, a warning answered No, a result of no
            # use: no write took the room, so it goes back.
            self._drop_preview_reservation()

    def _present_artwork_preflight(self, result: object) -> None:
        page = self._window.review_page
        self._finish_artwork_preflight_thread()
        if self._window._close_after_scan:
            self._window._close_after_scan = False
            self._window.close()
            return
        if not isinstance(result, ArtworkApplyPreflight):
            message = "Artwork safety check returned no usable result; source unchanged."
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="FAILED",
                source_path=self._window.review_selection.review_path or "Selected Review file",
                message=message,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            return
        if (
            result.artwork_scope != self._window._user_settings.artwork_scope
            or result.artwork_selection != self._window._user_settings.artwork_selection
            or result.artwork_replacement != self._window._user_settings.artwork_replacement
            or result.generation != self._window.review_selection.artwork_generation
            or result.source != self._window.review_selection.review_path
            or result.candidate_id != self._window.review_selection.candidate_id
            or result.payload != self._window.review_selection.artwork_payload
            or result.provenance != self._window.review_selection.artwork_provenance
        ):
            message = "Artwork selection changed during the safety check; source unchanged."
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="CANCELLED",
                source_path=result.source,
                message=message,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            return
        if result.cohort.candidate_id != result.candidate_id:
            message = (
                "Artwork album scope no longer matches the selected proposal; source unchanged."
            )
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="CANCELLED",
                source_path=result.source,
                message=message,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            return
        confirmed_sources = self._confirm_shared_artwork_scope(
            result.source,
            cohort=result.cohort,
        )
        album_scope = not (len(confirmed_sources) == 1 and len(result.cohort_sources) > 1)
        if self._preview_reservation is not None:
            # 0.8.64: the scope is chosen; the room of the other one goes back.
            self._preview_reservation.give_back(_TRACK_ROOM if album_scope else _ALBUM_ROOM)
        if not album_scope:
            retained = result.retained_cover
            if retained is not None:
                retained_paths = tuple(
                    path for path in retained.paths if path.parent == result.source.parent
                )
                retained = replace(retained, paths=retained_paths) if retained_paths else None
            result = replace(
                result,
                recovery_capacity=result.primary_recovery_capacity,
                cohort=replace(result.cohort, paths=(result.source,)),
                cohort_sources=(result.source,),
                cohort_inspections=(result.inspection,),
                source_identities=tuple(
                    item for item in result.source_identities if item.path == result.source
                ),
                retained_cover=retained,
                companion_images=tuple(
                    replace(item, owner=result.source)
                    for item in result.companion_images
                    if item.target.parent == result.source.parent
                ),
            )
        if not result.recovery_capacity.allowed:
            message = result.recovery_capacity.message
            page.cover_art_metadata_status.setText("Artwork blocked by recovery capacity limit")
            page.cover_art_metadata_status.setToolTip(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=result.source,
                message=message,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            self._window._show_operation_warning("Recovery location limit reached", message)
            return
        if self._window._background_processing_conflicts(result.cohort_sources):
            message = "Artwork sharing paused because a matching album track is still processing."
            page.cover_art_metadata_status.setText(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="BLOCKED",
                source_path=result.source,
                message=message,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            return
        failed_inspection = next(
            (
                (path, inspection)
                for path, inspection in zip(
                    result.cohort_sources, result.cohort_inspections, strict=True
                )
                if inspection.status == "error"
            ),
            None,
        )
        if failed_inspection is not None:
            failed_path, inspection = failed_inspection
            page.cover_art_metadata_status.setText(
                "Artwork change refused because an exact-album file could not be inspected."
            )
            page.cover_art_metadata_status.setToolTip(
                safe_status_error(inspection.error_message or "Media inspection failed.")
            )
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="FAILED",
                source_path=result.source,
                message=(
                    f"{failed_path}: {inspection.error_message or 'Media inspection failed.'}"
                ),
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            return
        self._present_artwork_apply_confirmation(result)

    @Slot(str)
    def _on_artwork_preflight_failed(self, message: str) -> None:
        self._drop_preview_reservation()  # 0.8.64: no write takes it
        self._finish_artwork_preflight_thread()
        if self._window._close_after_scan:
            self._window._close_after_scan = False
            self._window.close()
            return
        self._window.review_page.cover_art_metadata_status.setText(
            "Artwork unavailable - source unchanged"
        )
        safe_message = safe_status_error(message)
        self._window.review_page.cover_art_metadata_status.setToolTip(safe_message)
        self._window._record_workflow_activity(
            operation_kind="artwork_embed",
            event_type="FAILED",
            source_path=self._window.review_selection.review_path or "No Review file selected",
            message=safe_message,
            operation_id=self._window._artwork_workflow_operation_id,
        )
        self._window._artwork_workflow_operation_id = None
        if self._window.isVisible():
            self._window._show_operation_warning(
                "Artwork replacement unavailable",
                f"The artwork was not changed.\n\n{safe_message}",
            )

    def _present_artwork_apply_confirmation(self, preflight: ArtworkApplyPreflight) -> None:
        if self._window._close_committed:
            return
        page = self._window.review_page
        # The question runs a nested event loop. Use one decision for its words, the
        # write and its result even if the settings change while that question is open.
        retain_artwork_backup = (
            bool(preflight.companion_images)
            or self._window._user_settings.backup_strategy == "full_file"
        )
        capacity = preflight.recovery_capacity
        confirmation_required = (
            capacity.low_disk_warning
            or bool(preflight.companion_images)
            or write_questions.ask_about_cover(self._window._user_settings)
        )
        if confirmation_required and not self._confirm_artwork_embedding(
            preflight.source,
            artwork_count=sum(
                inspection.metadata.artwork_count for inspection in preflight.cohort_inspections
            ),
            cohort_sources=preflight.cohort_sources,
            companions=preflight.companion_images,
            retain_backup=retain_artwork_backup,
            problems=(capacity.message,) if capacity.low_disk_warning else (),
        ):
            page.cover_art_metadata_status.setText("Artwork change cancelled - source unchanged")
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="CANCELLED",
                source_path=preflight.source,
                message="Artwork embed was cancelled at confirmation; the source was unchanged.",
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            return
        try:
            artwork = self._embedded_artwork_for_settings(preflight.payload)
        except ValueError as exc:
            page.cover_art_metadata_status.setText(
                "Artwork change refused because the selected image could not be prepared."
            )
            page.cover_art_metadata_status.setToolTip(safe_status_error(str(exc)))
            detail = safe_status_error(str(exc))
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="FAILED",
                source_path=preflight.source,
                message=detail,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            self._window._show_operation_warning(
                "Artwork replacement unavailable",
                f"The artwork was not changed.\n\n{detail}",
            )
            return
        provenance = replace(
            preflight.provenance,
            payload_sha256=hashlib.sha256(artwork.data).hexdigest(),
        )
        try:
            with self._window._session_factory.begin() as session:
                authorizations = []
                for source in preflight.cohort_sources:
                    authorization = ArtworkAuthorizationRepository(session).authorize(
                        source=source,
                        candidate_id=preflight.candidate_id,
                    )
                    ArtworkExecutionSnapshotRepository(session).bind(
                        source=source,
                        provenance=provenance,
                        authorization=authorization,
                    )
                    authorizations.append((source, authorization))
        except Exception as exc:
            page.cover_art_metadata_status.setText(
                "Artwork change refused because its durable artwork authorization did not match."
            )
            page.cover_art_metadata_status.setToolTip(safe_status_error(str(exc)))
            detail = safe_status_error(str(exc))
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="FAILED",
                source_path=preflight.source,
                message=detail,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            self._window._show_operation_warning(
                "Artwork replacement unavailable",
                f"The artwork was not changed.\n\n{detail}",
            )
            self._window.artwork_lookup_controller.update_artwork_write_actions()
            return
        reservation = self._preview_reservation

        def apply(progress_callback: Callable[[object], None]) -> ArtworkMutationResult:
            require_reviewer_artwork_file_unchanged(preflight.provenance, preflight.payload)
            if preflight.retained_cover is not None:
                retained = preflight.retained_cover
                folders = {path.parent for path in retained.paths}
                existing = require_folder_originals(
                    self._window._session_factory,
                    tuple(path for path in preflight.cohort_sources if path.parent in folders),
                    retained.sha256,
                    retained.size,
                )
                if set(existing) != set(retained.paths):
                    raise ArtworkMutationError("The full-size original changed after preview.")
            if reservation is not None:
                reservation.writing = True  # 0.8.64: backups from here on
            result = self._execute_authorized_artwork_cohort(
                authorizations=authorizations,
                artwork=artwork,
                backup_directory=preflight.backup_directory,
                provenance=provenance,
                primary_source=preflight.source,
                retain_backup=retain_artwork_backup,
                progress_callback=progress_callback,
                companions=preflight.companion_images,
                source_identities=preflight.source_identities,
                expected_artist_option=preflight.keep_artist_list_version,
            )
            # 0.8.65: a cover saved with an approval and embedded here no longer waits.
            self._settle_saved_covers(
                result,
                hashlib.sha256(preflight.payload.data).hexdigest(),
                chosen_for=preflight.source,
            )
            return result

        self._start_artwork_mutation(
            apply,
            (
                f"Embedding verified artwork in {len(preflight.cohort_sources)} album tracks..."
                if len(preflight.cohort_sources) > 1
                else "Embedding verified artwork..."
            ),
            protected_paths=(preflight.source,),
            accepts_progress=True,
            reservation=reservation,
            retain_backup=retain_artwork_backup,
        )

    @Slot()
    def _embed_selected_artwork(self) -> None:
        if self._window.review_queue_controller.review_refresh_holds(
            self._window.review_page.cover_art_metadata_status
        ):
            return
        self.begin_artwork_embed()

    def _confirm_artwork_embedding(
        self,
        source: Path,
        *,
        artwork_count: int | None = None,
        cohort_sources: tuple[Path, ...] | None = None,
        companions: tuple[CoverCompanion, ...] = (),
        retain_backup: bool | None = None,
        problems: tuple[str, ...] = (),
    ) -> bool:
        """Require explicit approval, including a truthful existing-artwork replacement warning."""

        if artwork_count is None:
            inspection = inspect_media(source)
            if inspection.status == "error":
                self._window.review_page.cover_art_metadata_status.setText(
                    "Artwork change refused because the current file could not be inspected."
                )
                self._window.review_page.cover_art_metadata_status.setToolTip(
                    safe_status_error(inspection.error_message or "Media inspection failed.")
                )
                return False
            artwork_count = inspection.metadata.artwork_count
        sources = cohort_sources or (source,)
        if retain_backup is None:
            retain_backup = self._window._user_settings.backup_strategy == "full_file"
        action = (
            f"replace {artwork_count} existing artwork frame{'s' if artwork_count != 1 else ''}"
            if artwork_count
            else "embed artwork where matching tracks currently have none"
        )
        spec = WriteDialogSpec(
            title="Confirm artwork metadata write",
            operation=(
                f"Embed approved cover artwork in {plural(len(sources), 'exact-album track')}; "
                f"this will {action}."
            ),
            scope=(
                str(source)
                if len(sources) == 1
                else f"{source}\n+ {plural(len(sources) - 1, 'exact-album sibling track')}"
            ),
            changes=(
                f"APIC artwork: {plural(artwork_count, 'existing frame')} across "
                f"{plural(len(sources), 'file')} → 1 approved image per file",
                *(
                    f"Create {item.target} ({item.image.width} x {item.image.height} pixels)"
                    for item in companions
                ),
            ),
            unchanged=("Text tags", "Audio frames", "File path and filename"),
            sequence=(
                "Revalidate each exact source identity.",
                "Create and verify an exact backup for every file.",
                "Stage the approved image and remove existing APIC frames.",
                "Verify the staged MP3 and atomically promote it.",
                (
                    "Retain the verified backup and record the transaction in Activity."
                    if retain_backup
                    else "Record database history, then release the temporary backup."
                ),
            ),
            reversibility=(
                "Undo restores the exact verified pre-write backup."
                if retain_backup
                else RUN_HISTORY_UNDO()
            ),
            confirm_label="Embed Artwork",
        )
        return confirm_write(self._window, replace(spec_from_legacy(spec), problems=problems))

    @Slot()
    def undo_last_artwork_change(self) -> None:
        if self._window._safe_mode:
            self._window.review_page.cover_art_metadata_status.setText(
                "Artwork Undo is disabled in Safe Mode"
            )
            return
        receipt = self._window._last_artwork_receipt
        if receipt is None:
            return
        menu = self._window.track_menu_controller
        if reason := menu.server_change_blocker("files"):
            self._window.review_page.cover_art_metadata_status.setText(reason)
            self._window.writer_lease_controller.ask_to_write(
                "undo the cover change", retry=self.undo_last_artwork_change
            )
            return
        if self._window.writer_lease_controller.server_click(
            "undo the cover change", self.undo_last_artwork_change
        ):
            return
        holder = self._window.writer_lease_controller.tool_server_holder()
        companions = CompanionCreationService(self._window._session_factory).undo_paths(
            receipt.operation_id
        )
        if not confirm_write(
            self._window,
            WriteDialogSpec(
                title="Undo artwork change",
                operation="Restore the verified artwork backup.",
                scope=str(receipt.source_path),
                changes=(
                    "Entire MP3: current committed version → exact pre-artwork backup",
                    *plex_undo.question(self._window),
                    *(f"Remove the image created at {path}" for path in companions),
                ),
                unchanged=("Library settings", "Recorded Review decision"),
                sequence=(
                    "Revalidate the current file and backup identities.",
                    *(("Verify and back up each reviewed image.",) if companions else ()),
                    "Stage the exact backup.",
                    "Atomically restore the source path.",
                    *(("Remove the verified created images.",) if companions else ()),
                    "Record the linked Undo transaction in Activity.",
                ),
                reversibility="The current committed version remains auditable in Activity.",
                confirm_label="Restore Backup",
            ),
        ):
            self._window.review_page.cover_art_metadata_status.setText(
                "Artwork Undo cancelled · source unchanged"
            )
            return

        blocker = menu.server_change_blocker if holder is not None else menu.change_blocker
        if reason := blocker("files"):
            self._window.review_page.cover_art_metadata_status.setText(reason)
            return
        if holder is not None:
            self._window.review_apply_controller._server_changes().undo(
                "artwork.undo", receipt.operation_id, (receipt.source_path,), holder
            )
            return

        def undo() -> ArtworkProjectionResult:
            event_store = ArtworkTransactionEventStore(self._window._session_factory)
            operation_id = ArtworkMutationExecutor(event_store=event_store).undo(
                receipt.operation_id
            )
            return ArtworkProjectionService(
                session_factory=self._window._session_factory,
                inspector=inspect_media,
            ).project(operation_id)

        self._start_artwork_mutation(undo, "Restoring verified artwork backup...")

    def _artwork_mutation_busy(self, paths: tuple[Path, ...], *, bundled: bool = False) -> bool:
        return self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=bool(paths),
            ignore_automatic_plex=bundled,
        ) or self._window._background_processing_conflicts(paths)

    def _start_artwork_mutation(
        self,
        action: Callable[..., ArtworkMutationResult | ArtworkProjectionResult],
        status: str,
        *,
        protected_paths: tuple[Path, ...] = (),
        accepts_progress: bool = False,
        reservation: ApplyReservation | None = None,
        retain_backup: bool = False,
        bundled: bool = False,
    ) -> bool:
        if self._window._close_committed:
            if reservation is not None:
                reservation.give_back()
            return False
        if self._artwork_mutation_busy(protected_paths, bundled=bundled):
            if reservation is not None:
                reservation.give_back()  # 0.8.64: the write could not start
            if bundled:
                return False
            message = "Artwork embed could not start because another task became active."
            self._window.review_page.cover_art_metadata_status.setText(message)
            if self._window._artwork_workflow_operation_id is not None:
                self._window._record_workflow_activity(
                    operation_kind="artwork_embed",
                    event_type="BLOCKED",
                    source_path=self._window.review_selection.review_path or "Selected Review file",
                    message=message,
                    operation_id=self._window._artwork_workflow_operation_id,
                )
                self._window._artwork_workflow_operation_id = None
            return False
        self._hand_reservation_to_write(reservation, retain_backup=retain_backup)
        self.mutation_job.begin(None)
        self.mutation_job.thread = QThread(self._window)
        self.mutation_job.worker = ArtworkMutationWorker(
            action,
            accepts_progress=accepts_progress,
        )
        self.mutation_job.worker.moveToThread(self.mutation_job.thread)
        self.mutation_job.worker.progress.connect(self._on_artwork_mutation_progress)
        self.mutation_job.worker.external_edits.connect(self._show_external_edits)
        self.mutation_job.worker.finished.connect(self._on_artwork_mutation_finished)
        self.mutation_job.worker.failed.connect(self._on_artwork_mutation_failed)
        self.mutation_job.worker.finished.connect(self.mutation_job.thread.quit)
        self.mutation_job.worker.failed.connect(self.mutation_job.thread.quit)
        self.mutation_job.worker.finished.connect(self.mutation_job.worker.deleteLater)
        self.mutation_job.worker.failed.connect(self.mutation_job.worker.deleteLater)
        self.mutation_job.thread.finished.connect(self._on_artwork_mutation_thread_finished)
        self.mutation_job.thread.finished.connect(self.mutation_job.thread.deleteLater)
        self._window.review_page.cover_art_metadata_status.setText(status)
        line = self._window.review_page.review_progress
        self._shows_mutation_progress = accepts_progress and (bundled or not line.busy)
        if self._shows_mutation_progress:
            if line.busy:
                line.set_step(status)
            else:
                line.start("Applying artwork", status)
        self._window.artwork_lookup_controller.update_artwork_write_actions()
        thread_lifetime.start_worker(self.mutation_job.thread, self.mutation_job.worker)
        return True

    @Slot(object)
    def _show_external_edits(self, edits: list[Any]) -> None:
        from beatneat.ui.external_edits import show_external_edits

        if self.sender() is self.mutation_job.worker and not self.mutation_job.preview_abandoned:
            show_external_edits(self._window, edits)

    def _execute_authorized_artwork_cohort(
        self,
        *,
        authorizations: Sequence[tuple[Path, ArtworkMutationAuthorization]],
        artwork: EmbeddedArtwork,
        backup_directory: Path,
        provenance: ArtworkProvenance,
        primary_source: Path,
        retain_backup: bool,
        progress_callback: Callable[[object], None] | None = None,
        companions: tuple[CoverCompanion, ...] = (),
        source_identities: tuple[SourceIdentity, ...] = (),
        expected_artist_option: bool | None = None,
    ) -> ArtworkMutationResult:
        """Commit a primary artwork write, then bounded-parallel independent siblings.

        Each member retains its own authorization, backup, event journal, verification, and
        inventory projection.  Only the independent sibling transactions overlap; the explicitly
        selected source commits first so a cohort failure can never conceal failure of the user's
        primary action.
        """

        ordered = tuple(authorizations)
        primary = next(
            (item for item in ordered if artwork_paths_equivalent(item[0], primary_source)),
            None,
        )
        if primary is None:
            raise ArtworkMutationError("Artwork cohort omitted the explicitly selected source.")

        factory = self._window._session_factory
        with factory() as session:
            settings = UserSettingsRepository(session).load()
        if (
            expected_artist_option is not None
            and keeps_id3v24(settings) != expected_artist_option
            and any(path.suffix.casefold() in {".mp3", ".mp2"} for path, _ in ordered)
        ):
            raise ArtworkMutationError(
                "The separate artist setting changed. Preview the cover again."
            )
        if settings.field_policy_cover != "propose":
            from beatneat.application.field_policies import cover_write_lock

            for path, _ in ordered:
                if message := cover_write_lock(settings.field_policy_cover, path, strong=True):
                    raise ArtworkMutationError(f"{path.name}: {message}")
        if companions:
            verify_cover_companions(
                factory,
                tuple(path for path, _ in ordered),
                companions,
                settings=settings,
                backup_root=backup_directory,
                backup_retained=retain_backup,
            )
        parents, published = publish_cover_companions(
            factory,
            companions,
            backup_root=backup_directory,
            authorizations=ordered,
            source_identities=source_identities,
        )
        expected = {item.path: item for item in source_identities}
        changed: list[SourceIdentity] = []
        total = len(ordered)
        progress_lock = threading.Lock()
        completed_count = 0
        kept: dict[str, str] = {}  # the backups that have to stay, and why

        def report(event: str, path: Path, **values: object) -> None:
            if progress_callback is not None:
                progress_callback(
                    {
                        "event": event,
                        "path": str(path),
                        "total": total,
                        **values,
                    }
                )

        def commit_one(
            item: tuple[Path, ArtworkMutationAuthorization],
        ) -> tuple[Path, ArtworkMutationReceipt | None, bool, str | None]:
            nonlocal completed_count
            cohort_source, authorization = item
            report("file_started", cohort_source, completed=completed_count)
            try:
                receipt = ArtworkMutationExecutor(
                    event_store=ArtworkTransactionEventStore(self._window._session_factory)
                ).apply(
                    source=cohort_source,
                    artwork=artwork,
                    backup_directory=backup_directory,
                    provenance=provenance,
                    authorization=authorization,
                    operation_id=parents.get(cohort_source),
                    expected_source=expected.get(cohort_source),
                    keep_artist_list_version=keep_artist_list_version(cohort_source, settings),
                )
                projection_pending = False
                try:
                    ArtworkProjectionService(
                        session_factory=self._window._session_factory,
                        inspector=inspect_media,
                    ).project(receipt.operation_id)
                except Exception:
                    projection_pending = True
                else:
                    if (
                        not retain_backup
                        and cohort_source not in parents
                        and remember(self._window._session_factory, receipt)
                        and (notice := release_after_write(receipt, backup_directory))
                    ):
                        kept[receipt.operation_id] = notice
                with progress_lock:
                    completed_count += 1
                    completed = completed_count
                report(
                    "file_completed",
                    cohort_source,
                    completed=completed,
                    operation_id=receipt.operation_id,
                    projection_pending=projection_pending,
                )
                return cohort_source, receipt, projection_pending, None
            except Exception as exc:
                detail = str(exc) or type(exc).__name__
                with progress_lock:
                    if isinstance(exc, ChangedArtworkSource) and cohort_source in expected:
                        changed.append(expected[cohort_source])
                    completed_count += 1
                    completed = completed_count
                report("file_failed", cohort_source, completed=completed, detail=detail)
                return cohort_source, None, False, detail

        primary_path, primary_receipt, primary_pending, primary_error = commit_one(primary)
        if primary_receipt is None:
            finish_cover_companions(factory, published)
            for identity in changed:
                changed_file(settings, factory, identity)
            raise ArtworkMutationError(primary_error or "Primary artwork transaction failed.")

        results: list[tuple[Path, ArtworkMutationReceipt | None, bool, str | None]] = [
            (primary_path, primary_receipt, primary_pending, None)
        ]
        siblings = tuple(item for item in ordered if item != primary)
        if siblings:
            with ThreadPoolExecutor(
                max_workers=min(_MAX_PARALLEL_ARTWORK_WRITES, len(siblings)),
                thread_name_prefix="artwork-apply",
            ) as executor:
                results.extend(executor.map(commit_one, siblings))

        receipts = tuple(
            receipt for _path, receipt, _pending, _error in results if receipt is not None
        )
        pending_paths = tuple(
            path for path, receipt, pending, _error in results if receipt is not None and pending
        )
        image_results = finish_cover_companions(factory, published)
        for identity in changed:
            changed_file(settings, factory, identity)
        failures = tuple(
            f"{path.name}: {error}"
            for path, _receipt, _pending, error in results
            if error is not None
        ) + tuple(
            f"{Path(str(item['path'])).name}: The album image needs recovery."
            for item in image_results
            if item["status"] == "recovery_required"
        )
        return ArtworkMutationResult(
            receipt=primary_receipt,
            projection_pending=primary_pending,
            cohort_receipts=receipts,
            projection_pending_paths=pending_paths,
            backup_retained=retain_backup
            or primary_path in parents
            or primary_receipt.operation_id in kept,
            backups_retained_count=sum(
                retain_backup or item.source_path in parents or item.operation_id in kept
                for item in receipts
            ),
            backup_notices=tuple(kept.values()),
            partial_failure=(
                None
                if not failures
                else f"{plural(len(failures), 'album sibling')} "
                f"{'was' if len(failures) == 1 else 'were'} refused; {failures[0]}"
            ),
        )

    def _retry_bundled_artwork(self, source: Path, original: Path) -> None:
        window = self._window
        page = window.review_page
        paths = (source,) if source == original else (source, original)
        reason = (
            "the track finishes processing"
            if window._background_processing_conflicts(self._bundled_artwork_scope or paths)
            else "the conflicting job finishes"
        )
        status = f"Cover waiting · {source.name} · starts when {reason}"
        page.review_action_status.setText(status)
        page.cover_art_metadata_status.setText(status)
        queue = window.review_queue_controller
        for item in queue.review_items_at(paths).values():
            row = queue.review_row_for_item(item)
            if row is not None:
                page.review_model.set_state_text(row, "Applied · Cover waiting")
        self._bundled_artwork_retry.start()

    def _clear_bundled_artwork(self) -> None:
        self._window._pending_bundled_artwork = None
        self._window._pending_bundled_artwork_source = None
        self._bundled_apply_operation_id = None
        self._bundled_artwork_scope = None
        self._bundled_artwork_retry.stop()

    @Slot()
    def start_bundled_artwork_apply(self) -> None:
        """Apply artwork included in the user's already-confirmed metadata Apply."""

        bundle = self._window._pending_bundled_artwork
        source = self._window._pending_bundled_artwork_source
        if bundle is None or source is None:
            return
        if self._window._close_committed or getattr(self._window, "_components_shut_down", False):
            return  # 0.9.10: the window closed; the next start writes the saved cover
        if self._artwork_mutation_busy(self._bundled_artwork_scope or (source,), bundled=True):
            self._retry_bundled_artwork(source, bundle.source_path)
            return
        retain_artwork_backup = bundle.backup_retained
        cohort_sources = self._bundled_artwork_scope
        if cohort_sources is None:
            # A tag confirmation lists one cover. Never offer to add other files
            # after the metadata has already been committed. Only an explicit
            # preview scope can supply paths beyond the renamed primary.
            cohort_sources = bind_artwork_cohort_primary(
                source,
                bundle.confirmed_sources or (bundle.source_path,),
                replaced_source=bundle.source_path,
            )
            self._bundled_artwork_scope = cohort_sources
        try:
            artwork = self._embedded_artwork_for_settings(bundle.payload, source=source)
            provenance = replace(
                bundle.provenance,
                payload_sha256=hashlib.sha256(artwork.data).hexdigest(),
            )
        except Exception as exc:
            self._clear_bundled_artwork()
            status = "Metadata applied, but the bundled cover could not be prepared"
            self._window.review_page.review_action_status.setText(status)
            self._window.review_page.cover_art_metadata_status.setText(status)
            self._window.review_page.cover_art_metadata_status.setToolTip(
                safe_status_error(str(exc))
            )
            QTimer.singleShot(
                0, self._window.plex_sync_controller.start_pending_automatic_plex_sync
            )
            return

        reservation = ApplyReservation()
        controls = self._window.backup_controls
        confirmed_operation = self._bundled_apply_operation_id
        payload_sha256 = hashlib.sha256(bundle.payload.data).hexdigest()

        def apply(progress_callback: Callable[[object], None]) -> ArtworkMutationResult:
            if any(
                capture_source_identity(saved.path) != saved for saved in bundle.confirmed_siblings
            ):
                raise ArtworkMutationError(
                    "A file in the approved cover's album changed. Preview the cover again."
                )
            require_reviewer_artwork_file_unchanged(bundle.provenance, bundle.payload)
            capacity = controls.assess_recovery_capacity(
                bundle.backup_directory,
                planned_file_count=len(cohort_sources),
                planned_bytes=sum(path.stat().st_size for path in cohort_sources),
                # 0.8.64: held by the write, given back when it stops before its first backup.
                on_reserved=reservation.holder(
                    controls.configured_spelling(bundle.backup_directory)
                ),
            )
            if not capacity.allowed:
                raise ArtworkMutationError(capacity.message)
            with self._window._session_factory.begin() as session:
                expected = None
                saved = None
                if confirmed_operation is not None:
                    saved = saved_cover_for(session, source, candidate_id=bundle.candidate_id)
                    if (
                        saved is None
                        or saved.apply_operation_id != confirmed_operation
                        or saved.sha256 != payload_sha256
                        or (
                            expected := confirmed_cover_source(
                                FileTransactionEventStore(self._window._session_factory), saved
                            )
                        )
                        is None
                    ):
                        raise ArtworkMutationError(
                            f"{_APPLY_UNDONE} {kept_after_undo_sentence()}"
                            if kept_after_undo(session, (source,))
                            else "The song or its cover changed after this Apply was confirmed, "
                            "so the cover was not written. Check the song in Review."
                        )
                authorizations = []
                for cohort_source in cohort_sources:
                    authorization = ArtworkAuthorizationRepository(session).authorize(
                        source=cohort_source,
                        candidate_id=bundle.candidate_id,
                    )
                    ArtworkExecutionSnapshotRepository(session).bind(
                        source=cohort_source,
                        provenance=provenance,
                        authorization=authorization,
                    )
                    authorizations.append((cohort_source, authorization))
            reservation.writing = True  # 0.8.64: backups from here on
            result = self._execute_authorized_artwork_cohort(
                authorizations=authorizations,
                artwork=artwork,
                backup_directory=bundle.backup_directory,
                provenance=provenance,
                primary_source=source,
                retain_backup=retain_artwork_backup,
                expected_artist_option=bundle.keep_artist_list_version,
                progress_callback=progress_callback,
                source_identities=(
                    bundle.confirmed_siblings
                    if expected is None
                    else (expected, *bundle.confirmed_siblings)
                ),
            )
            # 0.8.65: the cover the approval saved is embedded: it no longer waits.
            self._settle_saved_covers(
                result,
                payload_sha256,
                chosen_for=source,
                apply_operation_id=confirmed_operation,
            )
            return replace(result, bundled_cover=saved)

        if self._start_artwork_mutation(
            apply,
            "Applying selected artwork from approved changes...",
            protected_paths=cohort_sources,
            accepts_progress=True,
            reservation=reservation,
            retain_backup=retain_artwork_backup,
            bundled=True,
        ):
            self._clear_bundled_artwork()
        else:
            self._retry_bundled_artwork(source, bundle.source_path)

    @Slot(object)
    def _on_artwork_mutation_progress(self, value: object) -> None:
        """Expose every exact-album member write in live status and durable activity."""

        if not isinstance(value, dict):
            return
        event = value.get("event")
        path_value = value.get("path")
        completed = value.get("completed")
        total = value.get("total")
        if (
            event not in {"file_started", "file_completed", "file_failed"}
            or not isinstance(path_value, str)
            or isinstance(completed, bool)
            or not isinstance(completed, int)
            or isinstance(total, bool)
            or not isinstance(total, int)
        ):
            return
        if event != "file_started":
            self.mutation_job.advance(completed, total)
        filename = Path(path_value).name
        event_type: Literal["STARTED", "COMPLETED", "FAILED"]
        if event == "file_started":
            activity_operation_id = None
            status = f"Applying album artwork · {completed + 1:,} of {total:,} · {filename}"
            event_type = "STARTED"
            message = f"Shared artwork file operation started ({completed + 1:,} of {total:,})."
        elif event == "file_completed":
            status = f"Applied album artwork · {completed:,} of {total:,} · {filename}"
            event_type = "COMPLETED"
            operation_id = value.get("operation_id")
            activity_operation_id = (
                operation_id if isinstance(operation_id, str) and operation_id else None
            )
            message = (
                f"Shared artwork file transaction {operation_id} committed and verified "
                f"({completed:,} of {total:,})."
            )
        else:
            activity_operation_id = None
            status = f"Artwork file refused · {completed:,} of {total:,} · {filename}"
            event_type = "FAILED"
            message = (
                f"Shared artwork file operation was refused ({completed:,} of {total:,}): "
                f"{safe_status_error(str(value.get('detail') or 'unknown failure'))}"
            )
        self._window.review_page.cover_art_metadata_status.setText(status)
        if self._shows_mutation_progress:
            line = self._window.review_page.review_progress
            line.set_progress(completed, total)
            line.set_step(filename)
        self._window._record_workflow_activity(
            operation_kind="artwork_embed",
            event_type=event_type,
            source_path=path_value,
            message=message,
            operation_id=activity_operation_id,
        )

    @Slot(object)
    def _on_artwork_mutation_finished(self, result: object) -> None:
        saved_covers, self._saved_cover_write_running = self._saved_cover_write_running, ()
        if isinstance(result, ArtworkMutationResult) and result.bundled_cover is not None:
            self._bundled_cover_embedded(result.bundled_cover)
        # 0.8.64: the write committed: its room stays counted only while its backups stay.
        self._end_write_reservation(
            committed=True,
            partial=isinstance(result, ArtworkMutationResult)
            and result.partial_failure is not None,
        )
        page = self._window.review_page
        projection_pending = isinstance(result, ArtworkMutationResult) and bool(
            result.projection_pending_paths or result.projection_pending
        )
        receipt = result.receipt if isinstance(result, ArtworkMutationResult) else result
        receipts = (
            result.cohort_receipts or (result.receipt,)
            if isinstance(result, ArtworkMutationResult)
            else ((receipt,) if isinstance(receipt, ArtworkMutationReceipt) else ())
        )
        partial_failure = (
            result.partial_failure if isinstance(result, ArtworkMutationResult) else None
        )
        retained = (
            result.backup_retained
            if isinstance(result, ArtworkMutationResult) and result.backup_retained is not None
            else self._window._user_settings.backup_strategy == "full_file"
        )
        retained_count = (
            result.backups_retained_count
            if isinstance(result, ArtworkMutationResult)
            and result.backups_retained_count is not None
            else len(receipts)
            if retained
            else 0
        )
        backup_note = (
            "Verified backups kept." if retained_count == len(receipts) else RUN_HISTORY_UNDO()
        )
        refresh_path = (
            receipt.source_path
            if isinstance(receipt, ArtworkMutationReceipt)
            else (
                self._window._last_artwork_receipt.source_path
                if self._window._last_artwork_receipt is not None
                else None
            )
        )
        if isinstance(receipt, ArtworkMutationReceipt):
            primary_projection_pending = isinstance(result, ArtworkMutationResult) and (
                result.projection_pending or receipt.source_path in result.projection_pending_paths
            )
            self._window._last_artwork_receipt = receipt if not primary_projection_pending else None
            self._window.plex_sync_controller.queue_automatic_plex_sync(
                tuple(cohort_receipt.source_path for cohort_receipt in receipts)
            )
            if isinstance(result, ArtworkMutationResult):
                pending_paths = set(result.projection_pending_paths)
                if result.projection_pending:
                    pending_paths.add(receipt.source_path)
                projected = tuple(
                    item.operation_id for item in receipts if item.source_path not in pending_paths
                )
                if projected:
                    self._window.queue_media_server_refresh(projected)
            for cohort_receipt in receipts:
                self._shared_artwork_proposals.pop(cohort_receipt.source_path, None)
                self._confirmed_cover_paths.discard(cohort_receipt.source_path)
            if self._window._artwork_workflow_operation_id is not None:
                self._window._record_workflow_activity(
                    operation_kind="artwork_embed",
                    event_type="COMPLETED",
                    source_path=receipt.source_path,
                    message=(
                        f"Artwork embedded in {plural(len(receipts), 'track')}; inventory refresh "
                        "will recover on restart"
                        if projection_pending
                        else f"Artwork embedded and verified in {plural(len(receipts), 'track')}"
                    ),
                    operation_id=self._window._artwork_workflow_operation_id,
                )
                self._window._artwork_workflow_operation_id = None
        else:
            if isinstance(result, ArtworkProjectionResult):
                self._window.queue_media_server_refresh((result.operation_id,))
            self._window._last_artwork_receipt = None
            page.cover_art_metadata_status.setText("Artwork restored from verified backup")
        self._window.inventory_model.reload()
        # 0.8.36 (part RA): only the covered files' rows are read again (Review held every
        # decision while the whole queue was read: minutes at 200,000 rows).
        changed = tuple(cohort_receipt.source_path for cohort_receipt in receipts) or (
            (refresh_path,) if refresh_path is not None else ()
        )
        if self._window._pending_review_continuation is not None:
            self._window.review_queue_controller.reload_review_queue_and_continue(changed or None)
        else:

            def show_refreshed_cover() -> None:
                if (
                    refresh_path is not None
                    and refresh_path == self._window.review_selection.review_path
                ):
                    self._window.review_queue_controller.select_review_path(refresh_path)
                    self._window.artwork_lookup_controller.show_current_cover_art(refresh_path)

            self._window.review_queue_controller.reload_review_queue(
                then=show_refreshed_cover, changed_paths=changed or None
            )
        if isinstance(receipt, ArtworkMutationReceipt):
            if projection_pending:
                page.cover_art_metadata_status.setText(
                    "Artwork embedded and verified; Library refresh is pending recovery on restart"
                )
                page.cover_art_metadata_status.setToolTip(
                    "The cover write committed. The Library refresh did not finish. "
                    "Check Activity after startup recovery for the status of each write."
                )
            else:
                page.cover_art_metadata_status.setText(
                    f"Artwork embedded in {plural(len(receipts), 'track')}. {backup_note}"
                )
                page.cover_art_metadata_status.setToolTip("")
            if partial_failure is not None and saved_covers:
                # 0.8.65 review: each saved cover is its own write; the ones refused stay saved,
                # and their rows say so (they read as an album's stopped writes before).
                detail = safe_status_error(partial_failure)
                page.cover_art_metadata_status.setText(
                    f"{plural(len(receipts), 'saved cover')} embedded; {detail}"[:240]
                )
                page.cover_art_metadata_status.setToolTip(detail)
            elif partial_failure is not None:
                detail = safe_status_error(partial_failure)
                page.cover_art_metadata_status.setText(
                    f"Artwork embedded in {plural(len(receipts), 'track')}; "
                    "remaining album tracks stopped"
                )
                page.cover_art_metadata_status.setToolTip(detail)
                self._window._show_operation_warning(
                    "Shared artwork partially completed",
                    f"{plural(len(receipts), 'track')} {'was' if len(receipts) == 1 else 'were'} "
                    "updated before the next safe transaction was refused. Completed writes remain "
                    f"available in Activity.\n\n{detail}",
                )
        else:
            page.cover_art_metadata_status.setText("Artwork restored from verified backup")
            page.cover_art_metadata_status.setToolTip("")
        if saved_covers:
            self._window.activity_controller.local_covers_finished(
                saved_covers, page.cover_art_metadata_status.text()
            )
        # 0.8.4 (part B): the completion message (a partial failure keeps its warning instead).
        if isinstance(receipt, ArtworkMutationReceipt) and partial_failure is None:
            self._window.shell.announce(
                f"Embedded the cover in {plural(len(receipts), 'track')}.",
                "The Library refreshes after the next start."
                if projection_pending
                else f"{receipt.source_path.name} · verified backup kept"
                if retained
                and len(receipts) == 1
                and self._window._last_artwork_receipt is not None
                else backup_note,
                view=self._window.shell.view_history("artwork"),
                # Undo reverses one cover; an album's covers are undone from History.
                undo=(
                    self.undo_last_artwork_change
                    if len(receipts) == 1 and self._window._last_artwork_receipt is not None
                    else None
                ),
                job=self.mutation_job.thread,
            )
        elif not isinstance(receipt, ArtworkMutationReceipt):
            plex_note, compare = plex_undo.after_restore(
                self._window, [(refresh_path, refresh_path)] if refresh_path else []
            )
            self._window.shell.announce(
                "Restored 1 track.",
                "Its earlier cover came back from the verified backup." + plex_note,
                view=compare or self._window.shell.view_history("artwork"),
                view_label=plex_undo.compare_label() if compare else "View",
                job=self.mutation_job.thread,
            )
        self._window.history_controller.reload_artwork_transaction_history()
        self._window.job_surface_controller.refresh_job_drawer()
        self._window.artwork_lookup_controller.update_artwork_write_actions()
        if isinstance(result, ArtworkMutationResult) and result.backup_notices:
            self._window._show_operation_warning(
                "Backups were kept", "\n\n".join(shown_notices(result.backup_notices))
            )

    @Slot(str)
    def _on_artwork_mutation_failed(self, message: str) -> None:
        saved_covers, self._saved_cover_write_running = self._saved_cover_write_running, ()
        waiting = saved_covers and message.startswith(WAITING_PREFIX)
        # 0.8.64: refused before its first backup: its room goes back; after it: kept.
        self._end_write_reservation(committed=False)
        if waiting:
            # 0.8.65 verification: saved covers that wait (a changed file, Settings' Cover field
            # write policy) are said on the status line; nothing failed and nothing needs
            # recovery.
            status = self._window.review_page.cover_art_metadata_status
            status.setText(message[:240])
            status.setToolTip(message)
            self._window.activity_controller.local_covers_finished(saved_covers, status.text())
            self._window.job_surface_controller.refresh_job_drawer()
            return
        detail = safe_status_error(message)
        undone = message.startswith(_APPLY_UNDONE)
        if not undone:
            self.mutation_job.notify_failure(self._window)
        self._window.review_page.cover_art_metadata_status.setText(
            detail if undone else f"{WRITE_STOPPED()} · {detail[:180]}"
        )
        self._window.review_page.cover_art_metadata_status.setToolTip(detail)
        if saved_covers:
            self._window.activity_controller.local_covers_finished(
                saved_covers, self._window.review_page.cover_art_metadata_status.text()
            )
        if self._window._artwork_workflow_operation_id is not None:
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="FAILED",
                source_path=self._window.review_selection.review_path or "Selected Review file",
                message=detail,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
        if not undone:
            self._window._show_operation_warning(
                WRITE_STOPPED(), f"{detail}\n\n{WRITE_STOPPED_CHECK()}"
            )
        self._window.history_controller.reload_artwork_transaction_history()
        if self._window._pending_review_continuation is not None:
            # A bundled metadata Apply defers its intermediate model rebuild. Artwork failure
            # must still publish the already-committed metadata result before continuing.
            self._window.inventory_model.reload()
            self._window.review_queue_controller.reload_review_queue_and_continue()
        self._window.job_surface_controller.refresh_job_drawer()

    @Slot()
    def _on_artwork_mutation_thread_finished(self) -> None:
        close_after_transaction = self._window._close_after_scan
        self.mutation_job.release()
        if self._shows_mutation_progress:
            self._window.review_page.review_progress.finish()
            self._shows_mutation_progress = False
        self._window._close_after_scan = False
        if close_after_transaction:
            self._window.close()
            return
        self._window.artwork_lookup_controller.update_artwork_write_actions()
        self._window.review_selection_controller.update_file_write_actions()
        QTimer.singleShot(
            0,
            self._window.review_apply_controller.start_next_queued_review_apply
            if self._window.review_apply_controller._queued_review_applies
            else self._window.plex_sync_controller.start_pending_automatic_plex_sync,
        )

    def _embedded_artwork_for_settings(
        self, payload: ArtworkImageBytes, *, source: Path | None = None
    ) -> EmbeddedArtwork:
        """The picture as the selected track (or ``source``) embeds it under Settings' largest
        cover side (``embedded_artwork_for_file``)."""

        return embedded_artwork_for_file(
            payload,
            maximum=self._window._user_settings.artwork_max_dimension,
            source=source or self._window.review_selection.review_path,
        )
