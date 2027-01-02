"""Finding a cover for the selected Review proposal, and choosing one.

``ArtworkLookupController`` runs the cover art search for the selected proposal (a
``CoverArtMetadataWorker`` off the GUI thread, with a queue timer, a 90-second timeout and the
automatic retry of a lookup a busy job delayed), shows the candidates in the gallery, keeps the
reviewer's choice (follow the best candidate, keep the current cover, or a picture of the
reviewer's own from an image file or a URL, checked before it is offered), fetches the chosen
full-size image (``ArtworkFullImageWorker``) and shows covers at full resolution. It also shares
an approved album cover with the album's other proposals and enables the cover write actions.

The cover choice lives in the shared selection (``window.review_selection``: its
``artwork_candidate``, ``artwork_payload``, ``artwork_provenance`` and ``artwork_generation``),
which the approvals, the cover write (``artwork_apply_controller``) and an Apply with its bundled
cover read too. The lookup is on the job base (``WindowJob`` key ``cover_art``, 0.8.22): it
can be cancelled (its requests end at the next bounded request), not paused, since each lookup
is a few provider requests. Nothing here writes a file.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from mutagen import MutagenError
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Slot
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.home_overview import plural
from beatneat.application.metadata_comparison import metadata_values_differ
from beatneat.application.review_rows import FACT_APPROVED_PENDING, FACT_SAVED_COVER
from beatneat.application.saved_covers import (
    kept_after_undo_sentence,
    saved_cover_for,
    stored_payload,
)
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.config import UserSettings
from beatneat.db.review_repository import ReviewDecisionTarget
from beatneat.domain.identification import CandidateRecord, ReviewQueueItem, carries_exact_values
from beatneat.domain.pipeline import ReviewState
from beatneat.installation_guard import check_installation_admission
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.artwork_policy import REVIEWER_FILE_PROVIDER
from beatneat.providers.coverartarchive import CoverArtRelease
from beatneat.providers.reviewer_artwork import (
    ReviewerArtworkError,
    ReviewerImageChoice,
    read_reviewer_image_file,
)
from beatneat.ui import messages_review as comparison_text
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.artwork_search_indicator import CoverSearchIndicator
from beatneat.ui.background_workers import (
    ArtworkFullImageWorker,
    ArtworkRequestToken,
    ArtworkService,
    CoverArtMetadataWorker,
    ScanCancellationToken,
)
from beatneat.ui.blocking_job import blocking_job_reason
from beatneat.ui.cover_views import cover_size, large_view, picture_scroll
from beatneat.ui.image_decode import decode_image
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit
from beatneat.ui.review_items import (
    REVIEW_REFRESH_HOLD_TEXT,
    CoverSearchState,
    artwork_candidate_list_text,
    proposed_cover_status_text,
)
from beatneat.ui.review_records import (
    ArtworkSelectionSnapshot,
    CurrentCoverRead,
    SharedArtworkProposal,
)
from beatneat.ui.review_selection_reads import read_current_cover
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.window_widgets import FitPixmapLabel

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


# 0.8.65: a row's facts byte (``review_row_facts``) as 1 when the row is approved, not written
# yet and its approval saved a cover.
_COVER_WAITS = FACT_APPROVED_PENDING | FACT_SAVED_COVER
_APPROVED_WITH_COVER = bytes(
    1 if value & _COVER_WAITS == _COVER_WAITS else 0 for value in range(256)
)

# The jobs the cover search and embed run beside (``_has_active_job``'s ignore flags).
_COVER_IGNORED_JOBS = ("identification", "library_processing")


def cover_size_text(byte_count: int) -> str:
    """A cover's file size as every cover caption in Review states it (0.8.65): whole KB of
    1,024 bytes, at least 1. The current cover and the proposed cover share it."""

    return cover_size(byte_count, review=True)


def proposed_cover_measure_text(
    payload: ArtworkImageBytes | None, thumbnail: ArtworkImageBytes | None
) -> str:
    """The proposed cover's dimensions and size (0.8.65). The size is the full picture's, so it
    is stated once the full picture is loaded; before, the caption gave the preview's
    dimensions as if they were the cover's and no size at all."""

    if payload is not None:
        return f"{payload.width} x {payload.height} px · {cover_size_text(len(payload.data))}"
    if thumbnail is not None:
        return words.DETAIL_SIZE(dimensions=f"{thumbnail.width} x {thumbnail.height}")
    return words.DETAIL_AFTER()


class ArtworkLookupController(JobController):
    """Finds, shows and keeps the cover chosen for the selected Review proposal."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22: the lookup on the job base (0.8.61: Cancel; no pause between requests).
        self.job: WindowJob[QObject] = WindowJob(
            "cover_art",
            closing_status="Cancelling artwork lookup before exit...",
            label="Looking up covers",
            unit="requests",
            controls=JobControls(
                stop=True,
                pause_note=(
                    "A cover lookup is a few provider requests for one album, asked at once and "
                    "ended within a minute: it can't hold part-way. Cancel ends it; the "
                    "previews found stay visible."
                ),
                continue_note="Look up the cover again from Review to search once more.",
            ),
            before_close=self._closing,
            on_stop=self._stop_lookup,
        )
        self._cover_art_request_release_id: str | None = None
        self._cover_art_request_token: ArtworkRequestToken | None = None
        self._cover_art_search_started_at = 0.0
        self._cover_art_search_active_key: str | None = None
        self._cover_art_search_timer = QTimer(self._window)
        self._cover_art_search_timer.setInterval(1_000)
        self._cover_art_search_timer.timeout.connect(self._update_cover_art_queue_elapsed)
        self._cover_art_timeout_timer = QTimer(self._window)
        self._cover_art_timeout_timer.setSingleShot(True)
        self._cover_art_timeout_timer.setInterval(90_000)
        self._cover_art_timeout_timer.timeout.connect(self._timeout_cover_art_search)
        self._cover_art_search_timed_out = False
        self._automatic_artwork_attempts: set[tuple[Path, str, str]] = set()
        self._pending_automatic_artwork_key: tuple[Path, str, str] | None = None
        self._automatic_artwork_retry_timer = QTimer(self._window)
        self._automatic_artwork_retry_timer.setSingleShot(True)
        self._automatic_artwork_retry_timer.setInterval(1_000)
        self._automatic_artwork_retry_timer.timeout.connect(
            self._retry_pending_automatic_artwork_lookup
        )
        # 0.7.52: covers the reviewer chose for the selected proposal (an image file or URL);
        # they stay in the gallery, after the discovered covers, until the selection changes.
        self._reviewer_artwork_candidates: tuple[ArtworkCandidate, ...] = ()
        self._artwork_selection_follows_best = True
        self._artwork_gallery_programmatic_selection = False
        self._artwork_selection_approved = False
        self._artwork_preview_dialog: QDialog | None = None
        # 0.8.58: where the cover search for the shown proposal stands (the proposed cover's
        # caption while no cover is chosen).
        self._cover_search_state: CoverSearchState = "none"
        self._shared_artwork_service: ArtworkService | None = None
        self._shared_artwork_settings: UserSettings | None = None
        # 0.8.65: the sign over the proposed cover while a search runs (made when first shown).
        self._search_indicator: CoverSearchIndicator | None = None
        # 0.8.35 (part QB): the lookup's worker builds the shared service (_artwork_service_for).
        self._shared_artwork_lock = threading.Lock()

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def _closing(self) -> None:
        self._window._cover_art_cancel_reason = "closing"

    def _stop_lookup(self) -> None:
        """Cancel (the shared controls, or the window's Cancel): the search ends after its
        bounded request."""

        if self.job.cancellation is not None:
            self._window._cover_art_cancel_reason = "manual"
            self.job.cancellation.request_cancel()

    def shutdown(self) -> None:
        """The window is closing: the lookup's queue, timeout and retry timers stop."""

        self._cover_art_search_timer.stop()
        self._cover_art_timeout_timer.stop()
        self._automatic_artwork_retry_timer.stop()

    def schedule_changed_album_artwork_lookup(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> None:
        """Automatically recommend artwork for a changed album or an artwork-empty source."""

        if item.trusted_tag_folder:
            self._set_artwork_follow_best(False)
            return
        if item.candidate_status == "applied":
            return
        proposed_album = (candidate.album or "").strip()
        current_artwork_missing = bool(
            self._window.review_selection.current_tags is not None
            and self._window.review_selection.current_tags.artwork_count == 0
        )
        album_changed = bool(
            proposed_album
            and proposed_album != "-"
            # Look-alike punctuation alone is the same album and needs no new cover (0.7.20).
            and metadata_values_differ(item.current_album, proposed_album)
        )
        if (
            self._window.review_selection_controller.selected_count() != 1
            or not (album_changed or current_artwork_missing)
            or not self._window._user_settings.online_lookup_enabled
            or not candidate.artist
            or not (candidate.album or candidate.title)
        ):
            return
        key = (
            Path(item.path),
            candidate.id,
            (proposed_album or candidate.title).casefold(),
        )
        self._window.review_page.cover_art_metadata_status.setText(
            "Missing cover detected - loading retained research and the best approved "
            "high-resolution front cover..."
            if current_artwork_missing and not album_changed
            else (
                "Album change detected - loading retained research and the best approved "
                "high-resolution front cover..."
            )
        )
        if key in self._automatic_artwork_attempts:
            return
        self._automatic_artwork_attempts.add(key)
        timer = QTimer(self._window)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._start_changed_album_artwork_lookup(key))
        timer.timeout.connect(timer.deleteLater)
        timer.start(500)

    def restore_shared_artwork_proposal(
        self, item: ReviewQueueItem, candidate: CandidateRecord
    ) -> bool:
        """Offer an approved cover to an exact-album sibling without another search.

        0.8.65: first, the cover this row's own approval saved is shown again as approved
        (``restore_saved_cover``): it survives a reload and a restart."""

        if self.restore_saved_cover(item, candidate):
            return True
        if item.trusted_tag_folder:
            # The song's own saved choice wins, but never borrow its sibling's cover.
            return False
        shared = self._window.artwork_apply_controller._shared_artwork_proposals.get(
            Path(item.path)
        )
        if (
            shared is None
            or metadata_values_differ(shared.album, candidate.album)
            or metadata_values_differ(shared.artist, candidate.artist)
        ):
            # 0.8.65: after a restart, the cover saved with another song of the album.
            return self._offer_album_saved_cover(item, candidate)
        snapshot = replace(
            shared.snapshot,
            discovery=replace(shared.snapshot.discovery, context_id=candidate.id),
            provenance=(
                None
                if shared.snapshot.provenance is None
                else replace(shared.snapshot.provenance, context_id=candidate.id)
            ),
        )
        self.restore_artwork_selection(snapshot, approved=False)
        self._window.review_page.cover_art_metadata_status.setText(
            f"Proposed from approved artwork on {shared.source_path.name} · "
            "Approve this track to include it in Apply."
        )
        return True

    def restore_saved_cover(self, item: ReviewQueueItem, candidate: CandidateRecord) -> bool:
        """Show the cover the row's approval saved as its approved cover again (0.8.65).

        Read the saved decision for a pending cover or an undone Apply. Undo clears
        the pending flag. The retained picture is evidence only, never a new selection.
        Leave a cover the reviewer is choosing for this proposal alone."""

        selection = self._window.review_selection
        if (
            not (item.saved_cover or item.apply_undone)
            or item.top_candidate_id != candidate.id
            or selection.candidate_id != candidate.id
            or selection.artwork_candidate is not None
        ):
            return False
        page = self._window.review_page
        try:
            with self._window._session_factory() as session:
                saved = saved_cover_for(session, Path(item.path), candidate_id=candidate.id)
            store = self._window.artwork_apply_controller.saved_cover_store()
            payload = None if saved is None else stored_payload(store, saved)
        except Exception as exc:  # an unreadable store or database: the row still shows
            page.cover_art_metadata_status.setText(
                "The cover saved with this approval could not be read."
            )
            page.cover_art_metadata_status.setToolTip(safe_status_error(str(exc)))
            return False
        if saved is None:
            return False
        if payload is None:
            page.cover_art_metadata_status.setText(
                "The cover saved with this approval is no longer kept on this computer. "
                "Choose the cover again and approve."
            )
            return False
        if item.apply_undone:
            page.cover_art_metadata_status.setText(kept_after_undo_sentence())
            return True
        chosen = ArtworkCandidate(image=saved.image(), thumbnail=payload)
        self.restore_artwork_selection(
            ArtworkSelectionSnapshot(
                discovery=ArtworkDiscovery(
                    release=None,
                    candidates=(chosen,),
                    context_id=candidate.id,
                    sources=(saved.image().provider_name,),
                ),
                candidate=chosen,
                payload=payload,
                provenance=saved.provenance(),
            ),
            approved=True,
        )
        page.cover_art_metadata_status.setText(
            "This cover was saved with the approval. Apply embeds it."
        )
        return True

    def _offer_album_saved_cover(self, item: ReviewQueueItem, candidate: CandidateRecord) -> bool:
        """Offer a waiting song the cover saved with another song of its album (0.8.65), as a
        proposal the reviewer still approves. The offer made when the cover was approved lives
        in this window's memory; this one is read from the saved cover, so it is there after a
        restart too.

        Offered where a cover search would start by itself (the file has no cover, or its album
        changes), to a proposal of the same album by the same artist. Only the rows approved
        with a saved cover are read (found in the queue index's facts, scanned in C), so the
        cost follows the number of saved covers that wait, not the queue's or the Library's
        size, nor the number of approved rows."""

        selection = self._window.review_selection
        current = selection.current_tags
        if (
            (item.review_state != ReviewState.REQUIRED.value and not item.matching_proposal)
            or item.candidate_status == "applied"
            or not candidate.album
            or not candidate.artist
            or selection.candidate_id != candidate.id
            or selection.artwork_candidate is not None
            or not (
                (current is not None and current.artwork_count == 0)
                or metadata_values_differ(item.current_album, candidate.album)
            )
        ):
            return False
        try:
            index = self._window.review_queue_controller.review_queue_index()
            marked = index.facts_bytes().translate(_APPROVED_WITH_COVER)
            source: ReviewQueueItem | None = None
            position = marked.find(1)
            while position != -1 and source is None:
                row = index.items[position]
                if (
                    row.saved_cover
                    and row.inventory_record_id != item.inventory_record_id
                    and not metadata_values_differ(row.proposed_album, candidate.album)
                    and (
                        row.proposed_artist == item.proposed_artist
                        or not metadata_values_differ(row.proposed_artist, candidate.artist)
                    )
                ):
                    source = row
                position = marked.find(1, position + 1)
            if source is None:
                return False
            with self._window._session_factory() as session:
                saved = saved_cover_for(
                    session, Path(source.path), candidate_id=source.top_candidate_id
                )
            store = self._window.artwork_apply_controller.saved_cover_store()
            payload = None if saved is None else stored_payload(store, saved)
        except Exception:  # nothing is offered; the song's own cover search still runs
            return False
        if saved is None or payload is None:
            return False
        chosen = ArtworkCandidate(image=saved.image(), thumbnail=payload)
        self.restore_artwork_selection(
            ArtworkSelectionSnapshot(
                discovery=ArtworkDiscovery(
                    release=None,
                    candidates=(chosen,),
                    context_id=candidate.id,
                    sources=(saved.image().provider_name,),
                ),
                candidate=chosen,
                payload=payload,
                provenance=replace(saved.provenance(), context_id=candidate.id),
            ),
            approved=False,
        )
        self._window.review_page.cover_art_metadata_status.setText(
            f"Proposed from the cover approved on {Path(source.path).name} · "
            "Approve this track to include it in Apply."
        )
        return True

    def picture_for_approval(
        self, snapshot: ArtworkSelectionSnapshot, *, download: bool = True
    ) -> tuple[ArtworkImageBytes, ArtworkProvenance] | None:
        """The chosen cover's full picture and source identity, for an approval to save
        (0.8.65). The picture already loaded is used; otherwise (``download``) it is downloaded
        here, off the window's thread (0.8.65 review: after the approval, by
        ``ui/approval_cover_saves``). None when it cannot be had: the approval then says the
        cover is not saved."""

        if snapshot.payload is not None and snapshot.provenance is not None:
            return snapshot.payload, snapshot.provenance
        if not download or not self._window._user_settings.online_lookup_enabled:
            return None
        image = snapshot.candidate.image
        try:
            check_installation_admission()
            service = self._artwork_service_for(self._window._user_settings)()
            payload = service.fetch_full_resolution(snapshot.discovery, snapshot.candidate)
            if payload.final_url is None:
                return None
            provenance = ArtworkProvenance(
                provider_key=image.provider_key,
                provider_name=image.provider_name,
                candidate_id=str(image.image_id),
                context_id=snapshot.discovery.identity,
                release_id=snapshot.discovery.release.release_id
                if snapshot.discovery.release
                else snapshot.discovery.identity,
                selection_reason="manual",
                expected_url=image.image_url,
                final_url=payload.final_url,
                payload_sha256=hashlib.sha256(payload.data).hexdigest(),
                provider_url=image.provider_url,
            )
        except Exception:  # a provider that does not answer, or a picture it no longer serves
            return None
        return payload, provenance

    def approved_artwork_cohort(
        self, source: Path, candidate: CandidateRecord
    ) -> AlbumArtworkCohort | None:
        """The album cohort an approved cover choice reaches (None: no album and artist).

        It reads the inventory and the whole Review queue (about 7 s warm on production's data),
        so an approval job calls it off the GUI thread (0.8.20)."""

        if not candidate.album or not candidate.artist:
            return None
        return self._window.artwork_apply_controller.resolve_artwork_cohort(
            source,
            candidate=candidate,
            album=candidate.album,
            artist=candidate.artist,
        )

    def share_approved_artwork(
        self,
        source: Path,
        candidate: CandidateRecord,
        snapshot: ArtworkSelectionSnapshot,
        *,
        cohort: AlbumArtworkCohort | None = None,
    ) -> int:
        """Project one artwork choice to exact proposed/current album siblings in this session.

        ``cohort`` is ``approved_artwork_cohort``'s, resolved off the GUI thread; without one it
        is resolved here."""

        if not candidate.album or not candidate.artist:
            return 0
        if cohort is None:
            cohort = self.approved_artwork_cohort(source, candidate)
        if cohort is None or not cohort.shareable:
            return 0
        shared = SharedArtworkProposal(
            source_path=source,
            album=candidate.album,
            artist=candidate.artist,
            snapshot=snapshot,
        )
        count = 0
        for sibling in cohort.paths:
            if sibling != source:
                self._window.artwork_apply_controller._shared_artwork_proposals[sibling] = shared
                count += 1
        return count

    def _start_changed_album_artwork_lookup(self, key: tuple[Path, str, str]) -> None:
        path, candidate_id, _album = key
        if (
            self._window.review_selection_controller.selected_count() != 1
            or self._window.review_selection.review_path != path
            or self._window.review_selection.candidate_id != candidate_id
        ):
            self._automatic_artwork_attempts.discard(key)
            return
        if self._window._artwork_discovery is not None:
            self._pending_automatic_artwork_key = None
            return
        if self.job.thread is not None:
            self._automatic_artwork_attempts.discard(key)
            self._pending_automatic_artwork_key = key
            self._window.review_page.cover_art_metadata_status.setText(
                "Artwork lookup queued behind the previous selection's closing request..."
            )
            return
        if self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=True,
        ) or self._window._background_processing_conflicts((path,)):
            self._automatic_artwork_attempts.discard(key)
            self._pending_automatic_artwork_key = key
            self._automatic_artwork_retry_timer.start()
            return
        self._pending_automatic_artwork_key = None
        self._automatic_artwork_attempts.add(key)
        self.lookup_selected_cover_art_metadata()

    def _retry_pending_automatic_artwork_lookup(self) -> None:
        """Retry the pending search while its owning window still exists."""

        key = self._pending_automatic_artwork_key
        if key is not None:
            self._retry_automatic_artwork_lookup(key)

    def _retry_automatic_artwork_lookup(self, key: tuple[Path, str, str]) -> None:
        """Resume one still-current automatic search after a transient worker conflict."""

        if self._pending_automatic_artwork_key != key:
            return
        self._pending_automatic_artwork_key = None
        self._start_changed_album_artwork_lookup(key)

    def _artwork_service_for(self, settings: UserSettings) -> Callable[[], ArtworkService]:
        """What a lookup's worker calls for the shared cover search service (0.8.35 part QB).

        Building the service builds its provider clients (their transports, the Discogs token,
        the circuit breakers): it ran on the GUI thread when a Review selection started the
        automatic cover search (about 0.3 s per transport for the certificate store before
        0.8.35). The worker builds it now, once per settings; later lookups share it."""

        factory = self._window._artwork_service_factory

        def shared_service() -> ArtworkService:
            with self._shared_artwork_lock:
                if (
                    self._shared_artwork_service is None
                    or self._shared_artwork_settings != settings
                ):
                    self._shared_artwork_service = factory(settings)
                    self._shared_artwork_settings = settings
                return self._shared_artwork_service

        return shared_service

    @Slot()
    def lookup_selected_cover_art_metadata(self) -> None:
        page = self._window.review_page
        release_id = self._window.review_selection.cover_art_release_id
        review_path = self._window.review_selection.review_path
        review_candidate_id = self._window.review_selection.candidate_id
        selected_candidate = next(
            (
                candidate
                for candidate in self._window.review_selection.candidates
                if candidate.id == review_candidate_id
            ),
            None,
        )
        if (
            review_path is None
            or review_candidate_id is None
            or selected_candidate is None
            or not self._window._user_settings.online_lookup_enabled
        ):
            page.cover_art_metadata_status.setText(
                "Artwork lookup requires a selected proposal and online lookups."
            )
            return
        if self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=True,
        ) or self._window._background_processing_conflicts((review_path,)):
            # 0.8.65 (no silent refusals): the job it waits for, by name.
            page.cover_art_metadata_status.setText(
                blocking_job_reason(self._window, (review_path,), ignored=_COVER_IGNORED_JOBS)
            )
            return
        settings_snapshot = self._window._user_settings
        service = self._artwork_service_for(settings_snapshot)  # built by the worker
        alternate_release_ids = tuple(
            dict.fromkeys(
                candidate.provider_release_id
                for candidate in self._window.review_selection.candidates
                if candidate.id != selected_candidate.id
                and candidate.release_group_id == selected_candidate.release_group_id
                and candidate.provider_release_id is not None
            )
        )[:8]
        self._cover_art_request_release_id = release_id
        self._window._cover_art_operation = "discovery"
        request_token = ArtworkRequestToken(
            generation=self._window.review_selection.artwork_generation,
            operation="discovery",
            review_path=review_path,
            review_candidate_id=review_candidate_id,
            release_id=release_id,
        )
        self._cover_art_request_token = request_token
        cancellation_token = ScanCancellationToken()
        self.job.cancellation = cancellation_token
        self.job.begin(None)
        self.job.thread = QThread(self._window)
        self.job.worker = CoverArtMetadataWorker(
            service,
            release_id,
            artist=selected_candidate.artist,
            album=selected_candidate.album,
            title=selected_candidate.title,
            context_id=review_candidate_id,
            release_group_id=selected_candidate.release_group_id,
            source_path=review_path,
            alternate_release_ids=alternate_release_ids,
            request_token=request_token,
            cancellation_token=cancellation_token,
            release_date=selected_candidate.release_date,
            original_release_date=selected_candidate.original_release_date,
            album_artist=selected_candidate.album_artist,
            reviewer_album=carries_exact_values(selected_candidate.provider),
            candidate_discogs=settings_snapshot.artwork_candidate_discogs_sources != "never",
        )
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.finished.connect(self._on_cover_art_metadata_finished)
        self.job.worker.failed.connect(self._on_cover_art_metadata_failed)
        self.job.worker.progress.connect(self._on_cover_art_search_progress)
        self.job.worker.candidates_changed.connect(self._on_cover_art_candidates_discovered)
        self.job.worker.cancelled.connect(self._on_cover_art_search_cancelled)
        self.job.worker.cancelled.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.failed.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.worker.failed.connect(self.job.worker.deleteLater)
        self.job.worker.cancelled.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_cover_art_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        page.lookup_cover_art_button.setEnabled(False)
        page.artwork_thumbnail_list.clear()
        self._begin_cover_art_search_progress(
            f"{selected_candidate.artist} — {selected_candidate.album or selected_candidate.title}"
        )
        self._window._artwork_discovery = None
        self._window.review_selection.artwork_candidate = None
        self._window.review_selection.artwork_payload = None
        self._window.review_selection.artwork_provenance = None
        from beatneat.domain.folder_trust import trusted_folder

        self._set_artwork_follow_best(
            self._window._user_settings.artwork_selection == "ranked"
            and not trusted_folder(review_path, self._window._user_settings.trusted_tag_folders)
        )
        self._artwork_selection_approved = False
        self._cover_search_state = "searching"
        self.render_proposed_cover_art(None, approved=False)
        page.view_full_artwork_button.setEnabled(False)
        self.update_artwork_write_actions()
        page.cover_art_metadata_status.setText(
            "Searching approved artwork sources and loading bounded thumbnails..."
        )
        self._cover_art_search_timed_out = False
        self._window._cover_art_cancel_reason = None
        self._cover_art_timeout_timer.start()
        self._window.cancel_button.setText("Cancel Artwork Search")
        self._window.cancel_button.setAccessibleName("Cancel active artwork search")
        self._window.cancel_button.setToolTip(
            "Cancel after the active bounded provider request; previews already found remain "
            "visible."
        )
        self._window.cancel_button.setEnabled(True)
        self._window.library_actions_controller.update_library_actions()
        thread_lifetime.start_worker(self.job.thread, self.job.worker)

    @Slot(object, str)
    def _on_cover_art_search_progress(self, emitted_token: object, message: str) -> None:
        page = self._window.review_page
        if emitted_token != self._cover_art_request_token:
            return
        clean = " ".join(message.split())
        lowered = clean.casefold()
        if lowered.startswith("preparing"):
            page.cover_art_search_progress.set_stage("prepare", "Preparing", detail=clean)
            self._cover_art_search_active_key = "prepare"
        elif lowered.startswith("querying"):
            page.cover_art_search_progress.set_stage("prepare", "Completed")
            page.cover_art_search_progress.set_stage("providers", "Searching", detail=clean)
            self._cover_art_search_active_key = "providers"
        elif lowered.startswith("ranking"):
            page.cover_art_search_progress.set_stage("providers", "Completed")
            page.cover_art_search_progress.set_stage("previews", "Completed")
            page.cover_art_search_progress.set_stage("ranking", "Ranking", detail=clean)
            self._cover_art_search_active_key = "ranking"
        elif ":" in clean:
            source, detail = clean.split(":", 1)
            state, _, summary = detail.strip().partition("·")
            page.cover_art_search_progress.source_result(
                source.strip(), state.strip(), summary.strip()
            )

    def cover_search_indicator(self) -> CoverSearchIndicator:
        """The sign over the proposed cover while covers are looked for (0.8.65): the small grey
        caption alone did not show that a search was running."""

        if self._search_indicator is None:
            self._search_indicator = CoverSearchIndicator(
                self._window.review_page.proposed_cover_art_preview
            )
        return self._search_indicator

    def _begin_cover_art_search_progress(self, query: str) -> None:
        self._window.review_page.cover_art_search_progress.begin(query)
        self._cover_art_search_started_at = time.monotonic()
        self._cover_art_search_active_key = "prepare"
        self._cover_art_search_timer.start()
        self.cover_search_indicator().start()

    @Slot()
    def _update_cover_art_queue_elapsed(self) -> None:
        key = self._cover_art_search_active_key
        if key is None:
            return
        elapsed = max(0, int(time.monotonic() - self._cover_art_search_started_at))
        self._window.review_page.cover_art_search_progress.update_elapsed(elapsed)
        self.cover_search_indicator().set_elapsed(elapsed)

    def _finish_cover_art_search_queue(self, final_status: str = "Completed") -> None:
        self._cover_art_search_timer.stop()
        self._cover_art_timeout_timer.stop()
        candidate_count = (
            0
            if self._window._artwork_discovery is None
            else len(self._window._artwork_discovery.candidates)
        )
        self._window.review_page.cover_art_search_progress.finish(
            final_status, candidate_count=candidate_count
        )
        self._cover_art_search_active_key = None
        if self._search_indicator is not None:
            self._search_indicator.stop()

    @Slot()
    def _timeout_cover_art_search(self) -> None:
        """Bound one interactive discovery so a slow provider cannot hold Review indefinitely."""

        if self._window._cover_art_operation != "discovery" or self.job.cancellation is None:
            return
        self._cover_art_search_timed_out = True
        self._window._cover_art_cancel_reason = "timeout"
        self.job.cancellation.request_cancel()
        self._window.cancel_button.setEnabled(False)
        self._window.review_page.cover_art_metadata_status.setText(
            "Artwork search reached its 90-second limit; finishing the active request..."
        )
        self._append_cover_art_search_log(
            "Time limit reached. The active provider request is being closed safely."
        )

    def _append_cover_art_search_log(self, message: str) -> None:
        """Keep established status call sites mirrored into the graphical progress detail."""

        self._window.review_page.cover_art_search_progress.set_detail(message)

    @Slot(object, object)
    def _on_cover_art_metadata_finished(self, emitted_token: object, result: object) -> None:
        page = self._window.review_page
        if emitted_token != self._cover_art_request_token:
            return
        token = emitted_token if isinstance(emitted_token, ArtworkRequestToken) else None
        if isinstance(result, CoverArtRelease):
            result = ArtworkDiscovery(
                release=result,
                candidates=tuple(
                    ArtworkCandidate(image=image, thumbnail=None)
                    for image in result.ranked_images[:12]
                ),
                context_id=None if token is None else token.review_candidate_id,
            )
        if not isinstance(result, ArtworkDiscovery):
            self._on_cover_art_metadata_failed(
                emitted_token, "Unexpected cover-art discovery result."
            )
            return
        release = result.release
        if (
            not self._artwork_request_is_current(token=token, operation="discovery")
            or token is None
            or result.identity != token.review_candidate_id
            or (release is not None and token.release_id != release.release_id)
        ):
            return
        result = self._with_reviewer_artwork(result)
        self._window._artwork_discovery = result
        self._cover_search_state = "searched"
        self._finish_cover_art_search_queue()
        self._render_artwork_candidate_gallery(result.candidates)
        sources = ", ".join(result.sources) or "approved providers"
        unavailable = [
            outcome.source for outcome in result.source_outcomes if outcome.state == "failed"
        ]
        no_match = [
            outcome.source for outcome in result.source_outcomes if outcome.state == "no_match"
        ]
        outcome_suffix = ""
        if unavailable:
            outcome_suffix += f" · unavailable: {', '.join(unavailable)}"
        if no_match:
            outcome_suffix += f" · no match: {', '.join(no_match)}"
        page.cover_art_metadata_status.setText(
            f"{len(result.candidates)} artwork candidates from {sources} · "
            f"approved front covers and resolution ranked first{outcome_suffix}"
        )
        page.cover_art_search_progress.set_detail(
            f"Search complete · {plural(len(result.candidates), 'ranked candidate')} "
            f"from {sources}."
        )
        provenance_urls = [
            candidate.image.provider_url
            for candidate in result.candidates
            if candidate.image.provider_url
        ]
        if release is not None:
            provenance_urls.insert(0, release.provenance_url)
        page.cover_art_metadata_status.setToolTip("\n".join(dict.fromkeys(provenance_urls)))

    @Slot(object, object)
    def _on_cover_art_candidates_discovered(
        self, emitted_token: object, candidates_value: object
    ) -> None:
        """Render each validated preview immediately in current best-to-worst order."""

        if emitted_token != self._cover_art_request_token:
            return
        token = emitted_token if isinstance(emitted_token, ArtworkRequestToken) else None
        if (
            token is None
            or not self._artwork_request_is_current(token=token, operation="discovery")
            or not isinstance(candidates_value, tuple)
            or not all(isinstance(candidate, ArtworkCandidate) for candidate in candidates_value)
        ):
            return
        candidates = cast(tuple[ArtworkCandidate, ...], candidates_value)
        self._window._artwork_discovery = self._with_reviewer_artwork(
            ArtworkDiscovery(
                release=None,
                candidates=candidates,
                context_id=token.review_candidate_id,
                sources=tuple(
                    dict.fromkeys(candidate.image.provider_name for candidate in candidates)
                ),
            )
        )
        self._cover_art_search_active_key = "previews"
        self._render_artwork_candidate_gallery(self._window._artwork_discovery.candidates)
        leading_source = candidates[0].image.provider_name if candidates else "trusted sources"
        self._window.review_page.cover_art_search_progress.preview_discovered(
            len(candidates), leading_source
        )
        self.cover_search_indicator().set_found(len(candidates))

    def _render_artwork_candidate_gallery(self, candidates: tuple[ArtworkCandidate, ...]) -> None:
        """Replace the image-only gallery atomically while retaining an exact selection."""

        page = self._window.review_page
        if (
            candidates
            and self._artwork_selection_follows_best
            and self._window._user_settings.artwork_selection == "ranked"
            and not self._artwork_selection_approved
        ):
            self._window.review_selection.artwork_candidate = candidates[0]
            self._window.review_selection.artwork_payload = None
            self._window.review_selection.artwork_provenance = None
            self.render_proposed_cover_art(candidates[0], approved=False)
            page.view_full_artwork_button.setEnabled(
                not self._window._has_active_job(ignore_identification=True)
            )
        selected = self._window.review_selection.artwork_candidate
        selected_key = (
            None
            if selected is None
            else (selected.image.provider_key, selected.image.image_id, selected.image.image_url)
        )
        selected_row = 0 if candidates and self._artwork_selection_follows_best else -1
        page.artwork_thumbnail_list.blockSignals(True)
        page.artwork_thumbnail_list.clear()
        for row_index, candidate in enumerate(candidates):
            image = candidate.image
            thumbnail_item = QListWidgetItem(artwork_candidate_list_text(candidate))
            if candidate.thumbnail is not None:
                # 0.8.65: no interpreter lock in Qt's image locks (ui/image_decode).
                pixmap = QPixmap.fromImage(decode_image(candidate.thumbnail.data))
                if not pixmap.isNull():
                    thumbnail_item.setIcon(QIcon(pixmap))
            thumbnail_item.setToolTip(
                f"{'Approved' if image.approved else 'Unapproved'} · "
                f"{'Front' if image.front else 'Back' if image.back else 'Other'} · "
                f"{image.provider_name} · double-click for selected image"
            )
            page.artwork_thumbnail_list.addItem(thumbnail_item)
            candidate_key = (image.provider_key, image.image_id, image.image_url)
            if selected_key is not None and candidate_key == selected_key:
                selected_row = row_index
        self._artwork_gallery_programmatic_selection = True
        page.artwork_thumbnail_list.setCurrentRow(selected_row)
        self._artwork_gallery_programmatic_selection = False
        page.artwork_thumbnail_list.blockSignals(False)
        page.lastfm_strip_credit.set_candidates(candidates)
        page.lastfm_gallery_credit.set_candidates(candidates)
        proposal_state = page.proposed_cover_art_preview.property("approvalState")
        self._sync_proposed_artwork_gallery_highlight(
            proposal_state if isinstance(proposal_state, str) else "none"
        )
        self.refresh_proposed_cover_status()
        self.update_artwork_write_actions()
        self._window.review_selection_controller.update_review_decision_actions()

    @Slot(int)
    def on_artwork_candidate_selected(self, row: int) -> None:
        # A preview can become selected while discovery is still streaming.
        # That is part of the same immutable search request, so it must not
        # invalidate the token needed by later, better-ranked previews.
        page = self._window.review_page
        if self._window._cover_art_operation != "discovery":
            self._window.review_selection.artwork_generation += 1
        if not self._artwork_gallery_programmatic_selection:
            self._set_artwork_follow_best(False)
            self._artwork_selection_approved = False
        self._window._pending_artwork_embed_generation = None
        discovery = self._window._artwork_discovery
        if discovery is None or row < 0 or row >= len(discovery.candidates):
            self._window.review_selection.artwork_candidate = None
            self._window.review_selection.artwork_payload = None
            page.view_full_artwork_button.setEnabled(False)
            self.render_proposed_cover_art(None, approved=False)
            self.update_artwork_write_actions()
            self._window.review_selection_controller.update_review_decision_actions()
            return
        page.keep_current_artwork_checkbox.blockSignals(True)
        page.keep_current_artwork_checkbox.setChecked(False)
        page.keep_current_artwork_checkbox.blockSignals(False)
        self._window.review_selection.artwork_candidate = discovery.candidates[row]
        self._window.review_selection.artwork_payload = None
        self._window.review_selection.artwork_provenance = None
        reviewer_file = self._window.review_selection.artwork_candidate
        if (
            reviewer_file.image.provider_key == REVIEWER_FILE_PROVIDER
            and reviewer_file.thumbnail is not None
        ):
            # 0.7.52: the chosen file's validated bytes, re-checked against the file at Embed.
            self._select_reviewer_file_payload(reviewer_file, reviewer_file.thumbnail)
        self.render_proposed_cover_art(
            self._window.review_selection.artwork_candidate,
            approved=False,
            payload=self._window.review_selection.artwork_payload,
        )
        page.view_full_artwork_button.setEnabled(
            not self._window._has_active_job(ignore_identification=True)
        )
        self.update_artwork_write_actions()
        self._window.review_selection_controller.update_review_decision_actions()

    @Slot(bool)
    def on_follow_best_artwork_toggled(self, checked: bool) -> None:
        """Resume live best-candidate selection without restarting discovery."""

        if self._artwork_gallery_programmatic_selection:
            return
        if checked and self._window._user_settings.artwork_selection != "ranked":
            self._set_artwork_follow_best(False)
            return
        self._artwork_selection_follows_best = checked
        if not checked:
            return
        self._artwork_selection_approved = False
        discovery = self._window._artwork_discovery
        if discovery is not None and discovery.candidates:
            self._render_artwork_candidate_gallery(discovery.candidates)

    def cover_selection_changed(self) -> None:
        """Discard any automatic pick when switching modes, leaving explicit choices alone."""
        if self._artwork_selection_follows_best and not self._artwork_selection_approved:
            self.invalidate_artwork_selection()
        else:
            self._set_artwork_follow_best(False)

    def _set_artwork_follow_best(self, enabled: bool) -> None:
        self._artwork_selection_follows_best = enabled
        button = getattr(self._window.review_page, "follow_best_artwork_button", None)
        if button is not None:
            button.blockSignals(True)
            button.setEnabled(self._window._user_settings.artwork_selection == "ranked")
            button.setChecked(enabled)
            button.blockSignals(False)

    @Slot(bool)
    def on_keep_current_artwork_changed(self, checked: bool) -> None:
        """Include or exclude the selected artwork without discarding its preview."""

        page = self._window.review_page
        candidate = self._window.review_selection.artwork_candidate
        if candidate is None:
            page.keep_current_artwork_checkbox.blockSignals(True)
            page.keep_current_artwork_checkbox.setChecked(False)
            page.keep_current_artwork_checkbox.blockSignals(False)
            return
        was_approved = page.proposed_cover_art_preview.property("approvalState") == "approved"
        self.render_proposed_cover_art(
            candidate,
            approved=was_approved and not checked,
            payload=self._window.review_selection.artwork_payload,
        )
        page.review_action_status.setText(
            "Current artwork will be kept; metadata changes remain available"
            if checked
            else "Proposed artwork restored; approve to include it with Apply"
        )
        self.update_artwork_write_actions()
        self._window.review_selection_controller.update_review_decision_actions()
        self._window.review_selection_controller.update_review_operator_guidance()

    @Slot()
    def show_selected_artwork_full_resolution(self) -> None:
        candidate = self._window.review_selection.artwork_candidate
        if self._window._cover_art_operation == "discovery" and candidate is not None:
            available_image = self._window.review_selection.artwork_payload or candidate.thumbnail
            pixmap = (
                QPixmap()
                if available_image is None
                else QPixmap.fromImage(decode_image(available_image.data))
            )
            if pixmap.isNull():
                self._window.review_page.proposed_cover_art_status.setText(
                    "Preview is still loading · artwork search continues"
                )
                return
            self.show_artwork_pixmap_dialog(
                pixmap,
                title="Proposed cover art preview",
                candidate=candidate,
                status_text=(
                    f"Available proposed-art preview · {pixmap.width()} x {pixmap.height()} px · "
                    "artwork search continues in the background"
                ),
            )
            return
        self.start_selected_artwork_fetch("full")

    @Slot()
    def show_current_cover_art_full_resolution(self) -> None:
        """Open the exact artwork currently embedded in the selected source media file."""

        page = self._window.review_page
        path = self._window.review_selection.review_path
        if path is None:
            page.current_cover_art_status.setText("Select one proposal first")
            return
        try:
            artwork = read_media_embedded_front_cover(path)
        except (MutagenError, OSError, ValueError) as exc:
            page.current_cover_art_status.setText("Embedded art could not be read")
            page.current_cover_art_preview.setToolTip(safe_status_error(str(exc)))
            return
        if artwork is None:
            page.current_cover_art_status.setText("No embedded cover to inspect")
            return
        pixmap = QPixmap.fromImage(decode_image(artwork.data))
        if pixmap.isNull():
            page.current_cover_art_status.setText(words.INVALID_ART())
            return
        self.show_artwork_pixmap_dialog(
            pixmap,
            title="Current embedded cover art",
            status_text=(
                f"Current embedded artwork · {pixmap.width()} x {pixmap.height()} px · "
                f"{cover_size_text(len(artwork.data))}"
            ),
        )

    def show_artwork_pixmap_dialog(
        self,
        pixmap: QPixmap,
        *,
        title: str,
        status_text: str,
        candidate: ArtworkCandidate | None = None,
    ) -> None:
        """Show one fit-to-window image viewer and replace any stale preview dialog."""

        if self._artwork_preview_dialog is not None:
            self._artwork_preview_dialog.close()
        dialog = large_view(self._window, title, "fullResolutionArtworkDialog")
        dialog.resize(900, 700)
        layout = QVBoxLayout(dialog)
        controls = QHBoxLayout()
        zoom_out_button = QPushButton("Zoom Out")
        zoom_out_button.setObjectName("artworkZoomOutButton")
        zoom_out_button.setToolTip("Reduce the displayed image size; embedded bytes are unchanged.")
        zoom_in_button = QPushButton("Zoom In")
        zoom_in_button.setObjectName("artworkZoomInButton")
        zoom_in_button.setToolTip("Enlarge the displayed image; embedded bytes are unchanged.")
        actual_size_button = QPushButton("100%")
        actual_size_button.setObjectName("artworkActualSizeButton")
        actual_size_button.setToolTip("Show one image pixel per screen pixel.")
        fit_button = QPushButton("Fit")
        fit_button.setObjectName("artworkFitButton")
        fit_button.setToolTip("Scale the whole image to fit the preview window.")
        zoom_status = QLabel("Fit")
        zoom_status.setObjectName("artworkZoomStatus")
        zoom_status.setAccessibleName("Artwork preview zoom level")
        for control in (zoom_out_button, zoom_in_button, actual_size_button, fit_button):
            controls.addWidget(control)
        controls.addWidget(zoom_status)
        controls.addStretch(1)
        layout.addLayout(controls)
        image_label = FitPixmapLabel()
        image_label.setObjectName("fullResolutionArtworkImage")
        image_label.setAccessibleName(title)
        image_label.set_source_pixmap(pixmap)
        scroll = picture_scroll(dialog, image_label, title, fit=True)

        def update_zoom_status(prefix: str = "") -> None:
            zoom_status.setText(f"{prefix}{image_label.zoom_percent}%")

        def zoom(factor: float) -> None:
            scroll.setWidgetResizable(False)
            image_label.zoom_by(factor)
            update_zoom_status()

        def actual_size() -> None:
            scroll.setWidgetResizable(False)
            image_label.show_actual_size()
            update_zoom_status()

        def fit_to_window() -> None:
            scroll.setWidgetResizable(True)
            image_label.fit_to_window()
            update_zoom_status("Fit - ")

        zoom_out_button.clicked.connect(lambda: zoom(0.8))
        zoom_in_button.clicked.connect(lambda: zoom(1.25))
        actual_size_button.clicked.connect(actual_size)
        fit_button.clicked.connect(fit_to_window)
        layout.addWidget(scroll)
        if candidate is not None and candidate.image.provider_key == "lastfm":
            credit = LastFmCoverCredit()
            layout.addWidget(credit)
            credit.set_candidates((candidate,))
        self._artwork_preview_dialog = dialog
        dialog.destroyed.connect(
            lambda _object=None, current=dialog: self._clear_artwork_preview_dialog(current)
        )
        dialog.show()
        fit_to_window()
        dialog.raise_()
        dialog.activateWindow()
        self._window.review_page.cover_art_metadata_status.setText(status_text)

    def _clear_artwork_preview_dialog(self, dialog: QDialog) -> None:
        if self._artwork_preview_dialog is dialog:
            self._artwork_preview_dialog = None

    def start_selected_artwork_fetch(self, operation: Literal["full", "embed", "bundle"]) -> None:
        """Fetch original artwork for an optional preview or a pending Embed action."""

        candidate = self._window.review_selection.artwork_candidate
        discovery = self._window._artwork_discovery
        if candidate is None or discovery is None or candidate not in discovery.candidates:
            return
        if self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=True,
        ):
            return
        settings_snapshot = self._window._user_settings
        service = self._artwork_service_for(settings_snapshot)  # built by the worker
        self._cover_art_request_release_id = self._window.review_selection.cover_art_release_id
        self._window._cover_art_operation = operation
        review_path = self._window.review_selection.review_path
        review_candidate_id = self._window.review_selection.candidate_id
        release_id = self._window.review_selection.cover_art_release_id
        if review_path is None or review_candidate_id is None:
            return
        if self._window._background_processing_conflicts((review_path,)):
            return
        request_token = ArtworkRequestToken(
            generation=self._window.review_selection.artwork_generation,
            operation=operation,
            review_path=review_path,
            review_candidate_id=review_candidate_id,
            release_id=release_id,
            image_id=candidate.image.image_id,
            expected_url=candidate.image.image_url,
            provider_key=candidate.image.provider_key,
            provider_name=candidate.image.provider_name,
            provider_url=candidate.image.provider_url,
            context_id=discovery.identity,
        )
        self._cover_art_request_token = request_token
        cancellation_token = ScanCancellationToken()
        self.job.cancellation = cancellation_token
        self.job.begin(None)
        self.job.thread = QThread(self._window)
        worker = ArtworkFullImageWorker(
            service,
            discovery,
            candidate,
            request_token,
            cancellation_token,
        )
        self.job.worker = worker
        worker.moveToThread(self.job.thread)
        worker.finished.connect(self._on_full_artwork_finished)
        worker.failed.connect(self._on_cover_art_metadata_failed)
        worker.cancelled.connect(self.job.thread.quit)
        worker.finished.connect(self.job.thread.quit)
        worker.failed.connect(self.job.thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        worker.cancelled.connect(worker.deleteLater)
        self.job.thread.finished.connect(self._on_cover_art_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        self._window.review_page.view_full_artwork_button.setEnabled(False)
        self._window.review_page.cover_art_metadata_status.setText(
            "Preparing selected artwork for embedding..."
            if operation in {"embed", "bundle"}
            else "Loading selected full-resolution artwork..."
        )
        thread_lifetime.start_worker(self.job.thread, worker)

    @Slot(object, object)
    def _on_full_artwork_finished(self, emitted_token: object, result: object) -> None:
        page = self._window.review_page
        if emitted_token != self._cover_art_request_token:
            return
        token = emitted_token if isinstance(emitted_token, ArtworkRequestToken) else None
        if not isinstance(result, ArtworkImageBytes):
            self._on_cover_art_metadata_failed(
                emitted_token, "Unexpected full-resolution artwork result."
            )
            return
        operation = token.operation if token is not None else None
        if operation not in {"full", "embed", "bundle"} or not self._artwork_request_is_current(
            token=token, operation=operation, result=result
        ):
            return
        pixmap = QPixmap.fromImage(decode_image(result.data))
        if pixmap.isNull():
            self._on_cover_art_metadata_failed(
                emitted_token, "Downloaded artwork could not be decoded."
            )
            return
        candidate = self._window.review_selection.artwork_candidate
        if token is None or candidate is None or result.final_url is None:
            self._window.review_selection.artwork_payload = None
            self._window.review_selection.artwork_provenance = None
            self._on_cover_art_metadata_failed(emitted_token, "Artwork provenance was incomplete.")
            return
        self._window.review_selection.artwork_payload = result
        self._window.review_selection.artwork_provenance = ArtworkProvenance(
            provider_key=token.provider_key or "",
            provider_name=token.provider_name or "",
            candidate_id=str(candidate.image.image_id),
            context_id=token.context_id or "",
            release_id=token.release_id or token.context_id or "",
            selection_reason="manual",
            expected_url=token.expected_url or "",
            final_url=result.final_url,
            payload_sha256=hashlib.sha256(result.data).hexdigest(),
            provider_url=token.provider_url,
        )
        current_item = page.artwork_thumbnail_list.currentItem()
        if current_item is not None:
            current_item.setText(artwork_candidate_list_text(candidate, result))
        self.render_proposed_cover_art(
            candidate,
            approved=page.proposed_cover_art_preview.property("approvalState") == "approved",
            payload=result,
        )
        self.update_artwork_write_actions()
        if operation in {"embed", "bundle"}:
            page.cover_art_metadata_status.setText(
                f"Artwork selected for {'Apply' if operation == 'bundle' else 'safety checks'} - "
                f"{pixmap.width()} x {pixmap.height()} px"
            )
            return
        self.show_artwork_pixmap_dialog(
            pixmap,
            title="Full-resolution cover art",
            candidate=candidate,
            status_text=f"Full-resolution artwork · {pixmap.width()} x {pixmap.height()} px",
        )

    def update_artwork_write_actions(self) -> None:
        """Keep safe preflight discoverable while naming every missing prerequisite."""

        page = self._window.review_page
        busy = self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=True,
        ) or (
            self._window.review_selection.review_path is not None
            and self._window._background_processing_conflicts(
                (self._window.review_selection.review_path,)
            )
        )
        artwork_selected = (
            self._window.review_selection.artwork_candidate is not None
            and not page.keep_current_artwork_checkbox.isChecked()
        )
        page.keep_current_artwork_checkbox.setEnabled(
            not busy and self._window.review_selection.artwork_candidate is not None
        )
        held = self._window.review_queue_controller._review_rows_predate_write
        page.embed_selected_artwork_button.setEnabled(
            not self._window._safe_mode and not busy and not held and artwork_selected
        )
        if self._window._safe_mode:
            embed_tooltip = "Artwork writes are disabled in Safe Mode."
        elif busy:
            embed_tooltip = blocking_job_reason(
                self._window,
                () if (path := self._window.review_selection.review_path) is None else (path,),
                ignored=_COVER_IGNORED_JOBS,
            )
        elif held:
            embed_tooltip = REVIEW_REFRESH_HOLD_TEXT
        elif page.keep_current_artwork_checkbox.isChecked():
            embed_tooltip = "Keep current artwork is selected; uncheck it to embed this cover."
        elif (
            self._window.review_selection.review_path is None
            or self._window.review_selection.candidate_id is None
        ):
            embed_tooltip = "Select exactly one Review proposal."
        elif (
            self._window.review_selection.artwork_payload is None
            or self._window.review_selection.artwork_provenance is None
            or self._window.review_selection.artwork_candidate is None
        ):
            embed_tooltip = "Find cover art and select a candidate; Embed downloads it as needed."
        elif not self._window._user_settings.embed_artwork:
            embed_tooltip = (
                "Enable artwork embedding in Settings > Covers and art > Writing covers."
            )
        elif not self._window._user_settings.backup_directory:
            embed_tooltip = (
                "Choose a verified backup directory in "
                "Settings > Backups and recovery > Backups and Undo."
            )
        else:
            embed_tooltip = (
                "Inspect the source in the background, confirm the exact artwork change, "
                "then create a verified backup before writing."
            )
        page.embed_selected_artwork_button.setToolTip(embed_tooltip)
        page.undo_artwork_button.setEnabled(
            not self._window._safe_mode
            and self._window._last_artwork_receipt is not None
            and not busy
        )
        if hasattr(self._window.history_controller, "undo_artwork_transaction_button"):
            self._window.history_controller.undo_artwork_transaction_button.setEnabled(
                page.undo_artwork_button.isEnabled()
            )
        self.update_reviewer_artwork_actions()

    def update_reviewer_artwork_actions(self) -> None:
        """Offer cover review for a track and candidate-specific source actions when available."""

        page = self._window.review_page
        cover_tool = getattr(page, "write_cover_only_button", None)
        artist_images = getattr(page, "artist_images_button", None)
        buttons = tuple(
            button
            for button in (
                getattr(page, "choose_artwork_file_button", None),
                getattr(page, "use_artwork_url_button", None),
            )
            if button is not None
        )
        if not buttons and cover_tool is None and artist_images is None:
            return
        enabled = bool(
            not self._window._safe_mode
            and self._window.review_selection.review_path is not None
            and not self._window._has_active_job(
                ignore_identification=True, ignore_library_processing=True
            )
            and not self._window._background_processing_conflicts(
                (self._window.review_selection.review_path,)
            )
        )
        if cover_tool is not None:
            cover_tool.setEnabled(enabled)
        if artist_images is not None:
            artist_images.setEnabled(enabled)
        for button in buttons:
            button.setEnabled(enabled and self._window.review_selection.candidate_id is not None)

    def _reviewer_artwork_unavailable(self) -> str | None:
        if self._window._safe_mode:
            return "Artwork writes are disabled in Safe Mode."
        if (
            self._window.review_selection.review_path is None
            or self._window.review_selection.candidate_id is None
        ):
            return "Select exactly one Review proposal before choosing its cover."
        if self._window._has_active_job(
            ignore_identification=True, ignore_library_processing=True
        ) or self._window._background_processing_conflicts(
            (self._window.review_selection.review_path,)
        ):
            return blocking_job_reason(
                self._window,
                (self._window.review_selection.review_path,),
                ignored=_COVER_IGNORED_JOBS,
            )
        return None

    @Slot()
    def choose_reviewer_artwork_file(self) -> None:
        """Choose a local or network image file as the selected proposal's cover (0.7.52)."""

        blocked = self._reviewer_artwork_unavailable()
        if blocked is not None:
            self._window.review_page.cover_art_metadata_status.setText(blocked)
            return
        if self._window.review_selection.review_path is None:
            raise AssertionError("artwork is available only with a selected proposal")
        filename, _selected_filter = QFileDialog.getOpenFileName(
            self._window,
            "Choose cover image",
            str(self._window.review_selection.review_path.parent),
            "Images (*.jpg *.jpeg *.png)",
        )
        if filename:
            self._add_reviewer_artwork_file(Path(filename))

    @Slot()
    def use_reviewer_artwork_url(self) -> None:
        """Use a trusted provider's HTTPS image as the selected proposal's cover (0.7.52)."""

        blocked = self._reviewer_artwork_unavailable()
        if blocked is not None:
            self._window.review_page.cover_art_metadata_status.setText(blocked)
            return
        url, accepted = QInputDialog.getText(
            self._window,
            "Use image URL",
            "HTTPS image URL from Cover Art Archive, Apple, Deezer or Discogs:",
        )
        if accepted and url.strip():
            self._add_reviewer_artwork_url(url.strip())

    def _add_reviewer_artwork_file(self, path: Path) -> bool:
        """Validate one image file like a provider image and select it as the cover."""

        if self._reviewer_artwork_unavailable() is not None:
            return False
        try:
            choice = ReviewerImageChoice.for_path(str(path))
            if choice.path is None:
                raise AssertionError("an image_path choice carries its path")
            image_file = read_reviewer_image_file(choice.path)
        except ReviewerArtworkError as exc:
            self._refuse_reviewer_artwork(str(exc))
            return False
        self._adopt_reviewer_artwork(
            ArtworkCandidate(image=choice.cover_image(), thumbnail=image_file.image),
            payload=image_file.image,
        )
        self._window.review_page.cover_art_metadata_status.setText(
            f"Chosen image file {image_file.path.name} · {image_file.image.width} x "
            f"{image_file.image.height} px · SHA-256 {image_file.sha256[:12]}…; Embed refuses "
            "it if the file changes."
        )
        self._window.review_page.cover_art_metadata_status.setToolTip(str(image_file.path))
        return True

    def _add_reviewer_artwork_url(self, url: str) -> bool:
        """Select a trusted provider's image URL as the cover; Embed downloads and checks it."""

        if self._reviewer_artwork_unavailable() is not None:
            return False
        if not self._window._user_settings.online_lookup_enabled:
            self._refuse_reviewer_artwork(
                "An image URL is downloaded from its provider; turn on online lookups in "
                "Settings first, or choose an image file."
            )
            return False
        try:
            choice = ReviewerImageChoice.for_url(url)
        except ReviewerArtworkError as exc:
            self._refuse_reviewer_artwork(str(exc))
            return False
        image = choice.cover_image()
        self._adopt_reviewer_artwork(ArtworkCandidate(image=image, thumbnail=None), payload=None)
        self._window.review_page.cover_art_metadata_status.setText(
            f"Image URL from {image.provider_name} selected; View full resolution or Embed "
            "downloads and validates it from that provider's image host."
        )
        self._window.review_page.cover_art_metadata_status.setToolTip(url)
        return True

    def _refuse_reviewer_artwork(self, detail: str) -> None:
        message = safe_status_error(detail)
        self._window.review_page.cover_art_metadata_status.setText(
            "The chosen image cannot be used as a cover."
        )
        self._window.review_page.cover_art_metadata_status.setToolTip(message)
        self._window._show_notice_box("Cover image not usable", message, warning=True)

    def _adopt_reviewer_artwork(
        self, candidate: ArtworkCandidate, *, payload: ArtworkImageBytes | None
    ) -> None:
        """Add a reviewer cover after the discovered ones and select it (as a manual choice)."""

        page = self._window.review_page
        key = (candidate.image.provider_key, candidate.image.image_id)
        self._reviewer_artwork_candidates = (
            *(
                item
                for item in self._reviewer_artwork_candidates
                if (item.image.provider_key, item.image.image_id) != key
            ),
            candidate,
        )
        discovery = self._with_reviewer_artwork(
            self._window._artwork_discovery
            or ArtworkDiscovery(
                release=None,
                candidates=(),
                context_id=self._window.review_selection.candidate_id,
                sources=("Reviewer choice",),
            )
        )
        self._window._artwork_discovery = discovery
        self._window.review_selection.artwork_generation += 1
        self._window._pending_artwork_embed_generation = None
        self._set_artwork_follow_best(False)
        self._artwork_selection_approved = False
        page.keep_current_artwork_checkbox.blockSignals(True)
        page.keep_current_artwork_checkbox.setChecked(False)
        page.keep_current_artwork_checkbox.blockSignals(False)
        selected = next(
            item
            for item in discovery.candidates
            if (item.image.provider_key, item.image.image_id) == key
        )
        self._window.review_selection.artwork_candidate = selected
        self._window.review_selection.artwork_payload = None
        self._window.review_selection.artwork_provenance = None
        self._render_artwork_candidate_gallery(discovery.candidates)
        if payload is not None:
            self._select_reviewer_file_payload(selected, payload)
        self.render_proposed_cover_art(selected, approved=False, payload=payload)
        page.view_full_artwork_button.setEnabled(
            not self._window._has_active_job(ignore_identification=True)
        )
        self.update_artwork_write_actions()
        self._window.review_selection_controller.update_review_decision_actions()

    def _select_reviewer_file_payload(
        self, candidate: ArtworkCandidate, payload: ArtworkImageBytes
    ) -> None:
        """A reviewer image file needs no download: its validated bytes are the full image."""

        discovery = self._window._artwork_discovery
        if discovery is None or payload.final_url is None:
            return
        self._window.review_selection.artwork_payload = payload
        self._window.review_selection.artwork_provenance = ArtworkProvenance(
            provider_key=candidate.image.provider_key,
            provider_name=candidate.image.provider_name,
            candidate_id=str(candidate.image.image_id),
            context_id=discovery.identity,
            release_id=discovery.release.release_id if discovery.release else discovery.identity,
            selection_reason="manual",
            expected_url=candidate.image.image_url,
            final_url=payload.final_url,
            payload_sha256=hashlib.sha256(payload.data).hexdigest(),
            provider_url=candidate.image.provider_url,
        )

    def discovery_belongs_to(self, targets: tuple[ReviewDecisionTarget, ...]) -> bool:
        """Match the running search by its original track and proposal."""
        token = self._cover_art_request_token
        return (
            token is not None
            and token.operation == "discovery"
            and any(
                target.path.absolute() == token.review_path.absolute()
                and target.candidate_id == token.review_candidate_id
                for target in targets
            )
        )

    def _with_reviewer_artwork(self, discovery: ArtworkDiscovery) -> ArtworkDiscovery:
        """A discovery with the reviewer's covers of the selected proposal after its own."""

        if not self._reviewer_artwork_candidates:
            return discovery
        chosen = {
            (item.image.provider_key, item.image.image_id)
            for item in self._reviewer_artwork_candidates
        }
        return replace(
            discovery,
            candidates=(
                *(
                    item
                    for item in discovery.candidates
                    if (item.image.provider_key, item.image.image_id) not in chosen
                ),
                *self._reviewer_artwork_candidates,
            ),
        )

    def _artwork_request_is_current(
        self,
        *,
        token: ArtworkRequestToken | None,
        operation: Literal["discovery", "full", "embed", "bundle"],
        result: ArtworkImageBytes | None = None,
    ) -> bool:
        if token is None or token != self._cover_art_request_token or token.operation != operation:
            return False
        if operation == "discovery" and self._window._cover_art_cancel_reason == "apply":
            return False  # A late result or failure must not change the cover during Apply.
        if (
            token.generation != self._window.review_selection.artwork_generation
            or token.review_path != self._window.review_selection.review_path
            or token.review_candidate_id != self._window.review_selection.candidate_id
            or token.release_id != self._window.review_selection.cover_art_release_id
        ):
            return False
        if operation in {"full", "embed", "bundle"}:
            candidate = self._window.review_selection.artwork_candidate
            return bool(
                candidate is not None
                and token.image_id == candidate.image.image_id
                and token.expected_url == candidate.image.image_url
                and token.provider_key == candidate.image.provider_key
                and token.provider_name == candidate.image.provider_name
                and token.provider_url == candidate.image.provider_url
                and self._window._artwork_discovery is not None
                and token.context_id == self._window._artwork_discovery.identity
                and (
                    result is None
                    or (result.url == token.expected_url and result.final_url is not None)
                )
            )
        return True

    def invalidate_artwork_selection(self) -> None:
        page = self._window.review_page
        if self.job.cancellation is not None:
            self._window._cover_art_cancel_reason = "selection"
            self.job.cancellation.request_cancel()
            if self._window._cover_art_operation == "discovery":
                self._finish_cover_art_search_queue("Selection Changed")
                page.cover_art_metadata_status.setText(
                    "Finishing the previous artwork request because the selection changed..."
                )
        self._window.review_selection.artwork_generation += 1
        self._window._pending_artwork_embed_generation = None
        self._window._queued_file_apply_after_artwork_generation = None
        self._window._queued_file_apply_after_artwork_discovery = None
        self._window._queued_bulk_apply_after_artwork_discovery = False
        queued = self._window._queued_approve_and_apply_after_artwork_discovery
        if (
            queued is not None
            and not self._window.review_apply_controller.owns_queued_artwork_handoff(queued)
        ):
            self._window._queued_approve_and_apply_after_artwork_discovery = None
            page.approve_and_apply_button.setText("Approve && Apply")
            page.review_action_status.setText(
                "Approve & Apply cancelled - the selected proposal changed; source unchanged"
            )
        self._window._artwork_discovery = None
        self._reviewer_artwork_candidates = ()
        self._window.review_selection.artwork_candidate = None
        self._window.review_selection.artwork_payload = None
        self._window.review_selection.artwork_provenance = None
        self._set_artwork_follow_best(self._window._user_settings.artwork_selection == "ranked")
        self._artwork_selection_approved = False
        page.keep_current_artwork_checkbox.blockSignals(True)
        page.keep_current_artwork_checkbox.setChecked(False)
        page.keep_current_artwork_checkbox.setEnabled(False)
        page.keep_current_artwork_checkbox.blockSignals(False)
        self._cover_search_state = "none"
        page.artwork_thumbnail_list.clear()
        self.render_proposed_cover_art(None, approved=False)
        page.view_full_artwork_button.setEnabled(False)
        if self._artwork_preview_dialog is not None:
            self._artwork_preview_dialog.close()
            self._artwork_preview_dialog = None
        self.update_artwork_write_actions()

    def restore_artwork_selection(
        self, snapshot: ArtworkSelectionSnapshot, *, approved: bool = False
    ) -> None:
        """Restore an exact artwork choice after the same proposal is approved."""

        page = self._window.review_page
        self._window.review_selection.artwork_generation += 1
        self._window._artwork_discovery = snapshot.discovery
        # 0.7.52: a reviewer's own covers in the restored choice stay through a new search.
        self._reviewer_artwork_candidates = tuple(
            candidate
            for candidate in snapshot.discovery.candidates
            if "Reviewer choice" in candidate.image.types
        )
        self._window.review_selection.artwork_candidate = snapshot.candidate
        self._window.review_selection.artwork_payload = snapshot.payload
        self._window.review_selection.artwork_provenance = snapshot.provenance
        self._set_artwork_follow_best(False)
        self._artwork_selection_approved = approved
        self._cover_search_state = "searched"
        page.keep_current_artwork_checkbox.blockSignals(True)
        page.keep_current_artwork_checkbox.setChecked(False)
        page.keep_current_artwork_checkbox.blockSignals(False)
        page.artwork_thumbnail_list.blockSignals(True)
        page.artwork_thumbnail_list.clear()
        selected_row = -1
        for row, candidate in enumerate(snapshot.discovery.candidates):
            payload = snapshot.payload if candidate == snapshot.candidate else None
            item = QListWidgetItem(artwork_candidate_list_text(candidate, payload))
            if candidate.thumbnail is not None:
                pixmap = QPixmap.fromImage(decode_image(candidate.thumbnail.data))
                if not pixmap.isNull():
                    item.setIcon(QIcon(pixmap))
            page.artwork_thumbnail_list.addItem(item)
            if candidate == snapshot.candidate:
                selected_row = row
        if selected_row >= 0:
            page.artwork_thumbnail_list.setCurrentRow(selected_row)
        page.artwork_thumbnail_list.blockSignals(False)
        page.lastfm_strip_credit.set_candidates(snapshot.discovery.candidates)
        page.lastfm_gallery_credit.set_candidates(snapshot.discovery.candidates)
        page.view_full_artwork_button.setEnabled(
            not self._window._has_active_job(ignore_identification=True)
        )
        self.render_proposed_cover_art(
            snapshot.candidate,
            approved=approved,
            payload=snapshot.payload,
        )
        page.cover_art_metadata_status.setText(
            "Selected artwork retained in this approval and will be included in Apply."
        )
        self.update_artwork_write_actions()

    @Slot(object, str)
    def _on_cover_art_metadata_failed(self, emitted_token: object, message: str) -> None:
        page = self._window.review_page
        if emitted_token != self._cover_art_request_token:
            return
        token = emitted_token if isinstance(emitted_token, ArtworkRequestToken) else None
        operation = self._window._cover_art_operation
        if operation is None or not self._artwork_request_is_current(
            token=token, operation=operation
        ):
            return
        if self._window._cover_art_operation == "discovery":
            self._finish_cover_art_search_queue("Failed")
            page.artwork_thumbnail_list.clear()
            self._window._artwork_discovery = None
            self._window.review_selection.artwork_candidate = None
            self._cover_search_state = "stopped"
            self.render_proposed_cover_art(None, approved=False)
        elif self._window._cover_art_operation == "embed":
            self._window._pending_artwork_embed_generation = None
        page.cover_art_metadata_status.setText(
            "Cover-art retrieval unavailable · candidate and media unchanged"
        )
        page.cover_art_metadata_status.setToolTip(safe_status_error(message))
        if operation == "embed" and self._window._artwork_workflow_operation_id is not None:
            detail = safe_status_error(message)
            self._window._record_workflow_activity(
                operation_kind="artwork_embed",
                event_type="FAILED",
                source_path=self._window.review_selection.review_path or "Selected Review file",
                message=detail,
                operation_id=self._window._artwork_workflow_operation_id,
            )
            self._window._artwork_workflow_operation_id = None
            self._window._show_operation_warning(
                "Artwork retrieval failed",
                f"The artwork was not changed.\n\n{detail}",
            )

    @Slot(object)
    def _on_cover_art_search_cancelled(self, emitted_token: object) -> None:
        if (
            emitted_token == self._cover_art_request_token
            and self._window._cover_art_operation == "discovery"
        ):
            reason = self._window._cover_art_cancel_reason
            status = (
                "Time Limit Reached"
                if reason == "timeout"
                else "Selection Changed"
                if reason == "selection"
                else "Continuing To Apply"
                if reason == "apply"
                else "Closing"
                if reason == "closing"
                else "Cancelled"
            )
            self._finish_cover_art_search_queue(status)
            detail = {
                "timeout": (
                    "Artwork search reached its time limit; validated results were retained."
                ),
                "selection": "Artwork search stopped because the selected proposal changed.",
                "apply": "Artwork search stopped so the selected Apply operation can continue.",
                "closing": "Artwork search stopped while the application is closing.",
            }.get(reason or "manual", "Artwork search cancelled by the user.")
            self._append_cover_art_search_log(detail)
            self._window.review_page.cover_art_metadata_status.setText(detail)
            if reason != "selection":
                # A changed selection starts its own state (invalidate_artwork_selection).
                self._cover_search_state = "stopped"
                self.refresh_proposed_cover_status()

    @Slot()
    def _on_cover_art_thread_finished(self) -> None:
        # The worker's final preview/result signals and QThread.finished cross
        # thread boundaries independently. Let already-queued result delivery
        # run before invalidating the request token during cleanup.
        QTimer.singleShot(0, self, self._finalize_cover_art_thread_finished)

    @Slot()
    def _finalize_cover_art_thread_finished(self) -> None:
        page = self._window.review_page
        was_discovery = self._window._cover_art_operation == "discovery"
        was_embed_fetch = self._window._cover_art_operation == "embed"
        was_bundle_fetch = self._window._cover_art_operation == "bundle"
        queued_apply_generation = self._window._queued_file_apply_after_artwork_generation
        queued_approve_and_apply = self._window._queued_approve_and_apply_after_artwork_discovery
        continue_embed = bool(
            self._window._pending_artwork_embed_generation
            == self._window.review_selection.artwork_generation
            and self._window._cover_art_operation == "embed"
            and self._window.review_selection.artwork_payload is not None
            and self._window.review_selection.artwork_provenance is not None
        )
        self.job.release()
        if was_discovery and self._search_indicator is not None:
            self._search_indicator.stop()  # 0.8.65: however the search ended
        self._cover_art_request_release_id = None
        self._window._cover_art_operation = None
        self._cover_art_request_token = None
        self._cover_art_timeout_timer.stop()
        self._cover_art_search_timed_out = False
        self._window._cover_art_cancel_reason = None
        self._window._queued_approve_and_apply_after_artwork_discovery = None
        page.approve_and_apply_button.setText("Approve && Apply")
        if was_embed_fetch:
            self._window._pending_artwork_embed_generation = None
        if was_bundle_fetch:
            self._window._queued_file_apply_after_artwork_generation = None
        close_after_job = self._window._close_after_scan
        self._window._close_after_scan = False
        if close_after_job:
            self._window.close()
            return
        page.lookup_cover_art_button.setEnabled(
            bool(
                self._window.review_selection.candidate_id
                and self._window._user_settings.online_lookup_enabled
            )
        )
        page.view_full_artwork_button.setEnabled(
            self._window.review_selection.artwork_candidate is not None
        )
        self.update_artwork_write_actions()
        self._window.library_actions_controller.update_library_actions()
        if not self._window._has_active_job():
            self._window._configure_cancel_action(fingerprinting=False)
            self._window.cancel_button.setEnabled(False)
        if continue_embed:
            QTimer.singleShot(0, self._window.artwork_apply_controller.begin_artwork_embed)
        elif was_bundle_fetch and queued_apply_generation is not None:
            if (
                queued_apply_generation == self._window.review_selection.artwork_generation
                and self._window.review_selection.artwork_payload is not None
                and self._window.review_selection.artwork_provenance is not None
            ):
                page.review_action_status.setText(
                    "Selected artwork is ready · opening the Apply preview…"
                )
                QTimer.singleShot(
                    0, self._window.review_apply_controller.apply_selected_file_changes
                )
            else:
                page.review_action_status.setText(
                    "Apply paused · selected artwork could not be loaded; source unchanged"
                )
        elif (
            queued_approve_and_apply is not None
            and self._window.review_apply_controller.owns_queued_artwork_handoff(
                queued_approve_and_apply
            )
        ):
            self._window.review_apply_controller.resume_queued_artwork_handoff()
        elif queued_approve_and_apply is not None:
            queued_paths = tuple(target.path for target in queued_approve_and_apply)
            if not self._window.review_queue_controller.select_review_paths(queued_paths):
                page.review_action_status.setText(
                    "Approve & Apply cancelled - the queued selection is no longer available"
                )
            else:
                queued = queued_approve_and_apply

                def continue_approve_and_apply() -> None:
                    current_targets = (
                        self._window.review_approvals_controller.selected_review_targets()
                    )
                    queued_identity = {
                        (target.path.absolute(), target.candidate_id) for target in queued
                    }
                    current_identity = {
                        (target.path.absolute(), target.candidate_id) for target in current_targets
                    }
                    if current_identity != queued_identity:
                        page.review_action_status.setText(
                            "Approve & Apply cancelled - a queued proposal changed; source "
                            "unchanged"
                        )
                    else:
                        page.review_action_status.setText(
                            "Artwork search complete - continuing Approve & Apply..."
                        )
                        QTimer.singleShot(
                            0, self._window.review_approvals_controller.approve_and_apply_selected
                        )

                # 0.8.33: the targets take the shown candidate: once the selection is shown.
                self._window.review_selection_controller.after_selection_shown(
                    continue_approve_and_apply
                )
        pending_automatic_artwork = self._pending_automatic_artwork_key
        if pending_automatic_artwork is not None:
            self._automatic_artwork_retry_timer.start(0)

    def show_current_cover_art(self, path: Path) -> None:
        """Render bounded, read-only embedded artwork for the selected source file."""

        self.render_current_cover_art(path, read_current_cover(path))

    def render_current_cover_art(self, path: Path, cover: CurrentCoverRead) -> None:
        """Render a read of the file's embedded cover (0.8.33: Review's selection reads and
        decodes it off the GUI thread, ``review_selection_reads.read_current_cover``)."""

        page = self._window.review_page
        page.cover_comparison.hide()
        page.cover_images[0] = QImage()
        page.current_cover_art_preview.clear()
        page.current_cover_art_preview.setEnabled(False)
        page.current_cover_art_preview.unsetCursor()
        if cover.error is not None:
            page.current_cover_art_preview.setText(words.NO_PREVIEW())
            page.current_cover_art_status.setText(words.DETAIL_UNREADABLE())
            page.current_cover_art_preview.setToolTip(safe_status_error(cover.error))
            return
        artwork = cover.artwork
        if artwork is None:
            page.current_cover_art_preview.setText(words.DETAIL_MISSING())
            page.current_cover_art_status.setText(words.DETAIL_UNCHANGED())
            page.current_cover_art_preview.setToolTip(words.DETAIL_MISSING_TIP())
            return
        if cover.image is None or cover.scaled is None:
            page.current_cover_art_preview.setText(words.NO_PREVIEW())
            page.current_cover_art_status.setText(words.INVALID_ART())
            return
        page.cover_images[0] = cover.image
        page.current_cover_art_preview.setPixmap(QPixmap.fromImage(cover.scaled))
        page.current_cover_art_preview.setEnabled(True)
        page.current_cover_art_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        page.current_cover_art_status.setText(
            f"{cover.image.width()} x {cover.image.height()} px\n"
            f"{cover_size_text(len(artwork.data))} · {comparison_text.IN_FILE()}"
        )
        page.place_cover_pair(
            self._window.review_selection.artwork_candidate is not None,
            self._cover_in_scope(),
        )
        page.current_cover_art_preview.setToolTip(
            words.DETAIL_EMBEDDED(
                description=artwork.description, mime=artwork.mime_type, file=path.name
            )
        )

    def _cover_in_scope(self) -> bool:
        settings = self._window._user_settings
        return self._window.review_apply_controller.selected_cover_in_apply() or bool(
            settings.embed_artwork
            and settings.backup_directory
            and self._window.review_selection.artwork_payload is None
        )

    def render_proposed_cover_art(
        self,
        candidate: ArtworkCandidate | None,
        *,
        approved: bool,
        payload: ArtworkImageBytes | None = None,
    ) -> None:
        """Render the exact selected artwork and its pending/approved authorization state."""

        page = self._window.review_page
        preview = page.proposed_cover_art_preview
        page.cover_comparison.hide()
        page.cover_images[1] = QImage()
        preview.clear()
        approved = bool(
            approved
            or getattr(self._window, "_queued_approve_and_apply_after_artwork_discovery", None)
        )
        keep_current = bool(
            candidate is not None
            and hasattr(self._window.review_page, "keep_current_artwork_checkbox")
            and page.keep_current_artwork_checkbox.isChecked()
        )
        state = (
            "kept"
            if keep_current
            else "approved"
            if candidate is not None and approved
            else "pending"
        )
        if candidate is None:
            state = "none"
            preview.setText(words.NO_COVER())
            preview.setEnabled(False)
            preview.unsetCursor()
            page.proposed_cover_art_status.setText(self._no_cover_status_text())
        else:
            preview.setEnabled(True)
            preview.setCursor(Qt.CursorShape.PointingHandCursor)
            preview.setToolTip(
                (words.DETAIL_LOADING())
                if self._window._cover_art_operation == "discovery"
                else words.DETAIL_INSPECT()
            )
            image_bytes = payload or candidate.thumbnail
            # 0.8.65: the full picture's dimensions and size in KB, as the current cover's
            # caption gives them; a preview says its size comes with the download.
            dimensions = proposed_cover_measure_text(payload, candidate.thumbnail)
            if image_bytes is not None:
                page.cover_images[1] = decode_image(image_bytes.data)
            if page.cover_images[1].isNull():
                preview.setText(words.DETAIL_CHOSEN() + "\n" + words.DETAIL_DEMAND())
            source = (
                comparison_text.LOCAL_COVER()
                if candidate.image.provider_key == REVIEWER_FILE_PROVIDER
                else comparison_text.LINK_COVER()
                if candidate in self._reviewer_artwork_candidates
                else candidate.image.provider_name.strip()
            )
            dimensions = " · ".join(filter(None, (dimensions, source)))
            settings = self._window._user_settings
            if keep_current:
                page.proposed_cover_art_status.setText(words.DETAIL_EXCLUDED(dimensions=dimensions))
            elif not settings.embed_artwork or not settings.backup_directory:
                page.proposed_cover_art_status.setText(dimensions)
            elif approved:
                page.proposed_cover_art_status.setText(words.DETAIL_INCLUDED(dimensions=dimensions))
            else:
                page.proposed_cover_art_status.setText(words.DETAIL_PENDING(dimensions=dimensions))
        preview.setProperty("approvalState", state)
        page.place_cover_pair(candidate is not None, self._cover_in_scope())
        style = preview.style()
        style.unpolish(preview)
        style.polish(preview)
        self._sync_proposed_artwork_gallery_highlight(state)
        # 0.8.60: the summary under the proposal's title names the cover while
        # Apply would embed it.
        fields = getattr(self._window, "review_fields_controller", None)
        if fields is not None:
            fields.render_proposal_summary()

    def _no_cover_status_text(self) -> str:
        """The proposed cover's caption while no cover is chosen (0.8.58): the covers found
        (shown below the covers), a search running, none found, or no search yet."""

        gallery = getattr(self._window.review_page, "artwork_thumbnail_list", None)
        return proposed_cover_status_text(
            self._cover_search_state,
            0 if gallery is None else gallery.count(),
            online_lookups=bool(self._window._user_settings.online_lookup_enabled),
        )

    def refresh_proposed_cover_status(self) -> None:
        """Say again where the cover search stands while no cover is chosen."""

        if self._window.review_selection.artwork_candidate is None:
            self._window.review_page.proposed_cover_art_status.setText(self._no_cover_status_text())

    def _sync_proposed_artwork_gallery_highlight(self, state: str) -> None:
        """Keep the gallery selection visibly and accessibly tied to the proposal preview."""

        gallery = getattr(self._window.review_page, "artwork_thumbnail_list", None)
        if gallery is None:
            return
        strip = getattr(self._window.review_page, "cover_candidate_strip", None)
        if strip is not None:
            # 0.8.58: the strip under the proposal's covers marks the same choice.
            strip.setProperty("proposalState", state)
            strip.style().unpolish(strip)
            strip.style().polish(strip)
            strip.viewport().update()
        gallery.setProperty("proposalState", state)
        current_row = gallery.currentRow() if state in {"pending", "approved"} else -1
        for row in range(gallery.count()):
            item = gallery.item(row)
            if item is None:
                continue
            label = item.text()
            item.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                f"Proposed cover art. {label}" if row == current_row else label,
            )
        style = gallery.style()
        if style is not None:
            style.unpolish(gallery)
            style.polish(gallery)
        gallery.viewport().update()
