"""The values Review's flows hand from one step to the next.

A write's preflight result (``FileApplyPreflight``, ``BulkApplyPreflight``,
``ArtworkApplyPreflight``), the cover an Apply embeds with its tags (``BundledArtworkApply``), the
artwork selection a proposal was approved with (``ArtworkSelectionSnapshot``,
``SharedArtworkProposal``), the applies queued behind a running one (``QueuedReviewApply`` and its
result), where the queue continues after a write (``ReviewQueueContinuation``), the queue's
background load and the refreshes waiting for it (``ReviewQueueLoad``, ``ReviewReloadRequest``),
and the selected row's background read (``ReviewSelectionLoad``, ``ReviewCandidateDetails``,
``CurrentCoverRead``). Frozen dataclasses: no widgets.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.application.ai_evidence import TrackAiEvidence
from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.bulk_metadata_mutation import BulkMutationPlan
from beatneat.application.cover_companions import CoverCompanion
from beatneat.application.cover_originals import PreservedCover
from beatneat.application.folder_rest_plan import FolderRest, StayingFiles
from beatneat.application.mutation_plan import MutationManifest, SourceIdentity
from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
from beatneat.application.why_builder import WhyContext
from beatneat.application.write_readiness import WriteRefusal
from beatneat.audio.id3_reader import EmbeddedArtworkPreview, ID3Metadata, InspectionResult
from beatneat.config import UserSettings
from beatneat.db.repositories import InventoryRecord
from beatneat.db.review_repository import ReviewDecisionRecord, ReviewDecisionTarget
from beatneat.domain.identification import CandidateRecord, ReviewDossier, ReviewQueueItem
from beatneat.domain.why import WhyDocument
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.ui.review_queue_index import (
    ReviewQueueIndex,
    ScopeKey,
    build_review_queue_index,
)

if TYPE_CHECKING:
    from PySide6.QtGui import QImage

    from beatneat.application.album_name_parts import AlbumYear
    from beatneat.application.playlist_file_updates import PlaylistProblem
    from beatneat.application.saved_covers import SavedCover
    from beatneat.automation.apply_repairs import DamagePlan
    from beatneat.automation.convert_first_capacity import ConvertFirstNeed
    from beatneat.automation.move_after_tags import WhenUnread
    from beatneat.db.recognition_repository import RecognitionEvidence
    from beatneat.db.review_read_observer import ReviewReadVersion
    from beatneat.ui.damaged_sources_panel import DamagedSourceRow
    from beatneat.ui.recovery_recheck import ApplyReservation


# Inventory identity, exact path and the proposal displayed in the queue.
type ReviewRowIdentity = tuple[int, str, str]


@dataclass(frozen=True, slots=True)
class QueuedReviewApproval:
    """The recorded decision and inventory identity for one queued file."""

    target: ReviewDecisionTarget
    decision_id: str
    size_bytes: int
    modified_time_ns: int
    sha256_hex: str | None

    def matches(self, manifest: MutationManifest) -> bool:
        return (
            manifest.source.path == self.target.path
            and manifest.decision_id == self.decision_id
            and manifest.source.size_bytes == self.size_bytes
            and manifest.source.modified_time_ns == self.modified_time_ns
            and manifest.source.sha256_hex == self.sha256_hex
        )


@dataclass(frozen=True, slots=True)
class BundledArtworkIntent:
    """The cover chosen with a proposal when its Apply was pressed (0.8.20)."""

    candidate_id: str
    payload: ArtworkImageBytes
    provenance: ArtworkProvenance
    backup_directory: Path
    keep_artist_list_version: bool = False


@dataclass(frozen=True, slots=True)
class FileApplyPreflight:
    manifest: MutationManifest
    target: ReviewDecisionTarget
    current: ID3Metadata
    recovery_capacity: RecoveryCapacityAssessment
    skipped_occupied_destination: Path | None = None
    path_change_hold: str | None = None
    # 0.7.56: the write rehearsed in memory (Settings > Safety > Rehearse tag writes).
    write_refusal: WriteRefusal | None = None
    # 0.9.2: what moves along after the album's last song, and what stays.
    moving_along: tuple[FolderRest, ...] = ()
    staying_files: tuple[StayingFiles, ...] = ()
    # 0.8.20: the cover chosen with the proposal at the click, its album cohort
    # (resolved in the preflight, off the GUI thread, only for a cover that will be written) and
    # whether a chosen cover is left out because embedding is off.
    artwork_intent: BundledArtworkIntent | None = None
    artwork_cohort: AlbumArtworkCohort | None = None
    cover_not_embedded: bool = False
    confirmed_artwork_sources: tuple[Path, ...] | None = None
    artwork_siblings: tuple[SourceIdentity, ...] = ()
    playlist_problems: tuple[PlaylistProblem, ...] = ()
    # 0.8.64: the playlist review's plain notes (no choice), such as Kodi's.
    playlist_notes: tuple[PlaylistProblem, ...] = ()
    # 0.8.61 (part repair-on-apply): the repairs Apply runs before the tags when the file's
    # audit found damage (None: no damage), and how the write's worker rebuilds the manifest on
    # the repaired bytes.
    repairs: DamagePlan | None = None
    rebuild: Callable[[], tuple[MutationManifest, tuple[PlaylistProblem, ...]]] | None = None
    # 0.8.63: the Apply's recovery reservation, from this check to its write (T1005 finding 8).
    recovery_reservation: ApplyReservation | None = None
    # 0.8.63 (T1006 finding 2): the room its conversion needs beyond the tag backup.
    convert_first: ConvertFirstNeed | None = None
    keep_review_selection: bool = False
    # None until the queued confirmation. False means confirmed with database history only.
    confirmed_backup_retained: bool | None = None
    # 0.8.67: where the file goes once Navidrome has read its new tags, and whether it goes
    # there too when Navidrome doesn't answer.
    moves_after: Path | None = None
    # 0.9.2: its new folder holds a year that not all songs of the album carry.
    album_year: AlbumYear | None = None
    navidrome_unread: WhenUnread = "leave"
    # 0.8.67: the songs whose plays a removed file with the same tags could take.
    removed_copies: int = 0
    unread_moves: tuple[Path, ...] = ()
    navidrome_write_now: bool = False
    unchanged_approval: bool = False
    reduced_group: bool = False
    # 0.9.10: tracks this Approve & Apply did not approve, each with why; they stay in Review.
    not_approved: tuple[tuple[Path, str], ...] = ()
    folder_image_notes: tuple[str, ...] = ()
    numbered_choice: str = ""


@dataclass(frozen=True, slots=True)
class BulkApplyPreflight:
    plan: BulkMutationPlan
    recovery_capacity: RecoveryCapacityAssessment
    skipped_occupied_destinations: tuple[Path, ...] = ()
    path_change_holds: tuple[tuple[Path, str], ...] = ()
    playlist_problems: tuple[PlaylistProblem, ...] = ()
    # 0.8.64: the playlist review's plain notes (no choice), such as Kodi's.
    playlist_notes: tuple[PlaylistProblem, ...] = ()
    # 0.8.5: each member's current tags (the confirmation's "Now" column), in plan order, and
    # the approved files left out of the batch with the reason.
    currents: tuple[ID3Metadata, ...] = ()
    saved_covers: tuple[SavedCover, ...] = ()
    left_out: tuple[tuple[Path, str], ...] = ()
    # 0.8.61 (part repair-on-apply): the members Apply repairs first, and how the write's worker
    # rebuilds the plan of the files still in the batch on the repaired bytes.
    repairs: tuple[DamagePlan, ...] = ()
    rebuild: (
        Callable[[tuple[Path, ...]], tuple[BulkMutationPlan, tuple[PlaylistProblem, ...]]] | None
    ) = None
    # 0.8.63: the Apply's recovery reservation, from this check to its write (T1005 finding 8).
    recovery_reservation: ApplyReservation | None = None
    # 0.8.63 (T1006 finding 2): the room its conversions need beyond the tag backups.
    convert_first: ConvertFirstNeed | None = None
    keep_review_selection: bool = False
    confirmed_backup_retained: bool | None = None
    navidrome_unread: WhenUnread = "leave"
    # 0.8.67: the songs whose plays a removed file with the same tags could take.
    removed_copies: int = 0
    unread_moves: tuple[Path, ...] = ()
    navidrome_write_now: bool = False
    unchanged_approval: bool = False
    reduced_group: bool = False
    # 0.9.10: tracks this Approve & Apply did not approve, each with why; they stay in Review.
    not_approved: tuple[tuple[Path, str], ...] = ()
    folder_image_notes: tuple[str, ...] = ()
    numbered_choice: str = ""


@dataclass(frozen=True, slots=True)
class ReviewQueueContinuation:
    """Visual queue position to restore after a selected file operation completes."""

    next_path: Path | None
    fallback_row: int
    scroll_value: int


@dataclass(frozen=True, slots=True)
class ArtworkApplyPreflight:
    generation: int
    source: Path
    candidate_id: str
    payload: ArtworkImageBytes
    provenance: ArtworkProvenance
    backup_directory: Path
    inspection: InspectionResult
    recovery_capacity: RecoveryCapacityAssessment
    primary_recovery_capacity: RecoveryCapacityAssessment
    cohort: AlbumArtworkCohort
    cohort_sources: tuple[Path, ...]
    cohort_inspections: tuple[InspectionResult, ...]
    source_identities: tuple[SourceIdentity, ...] = ()
    retained_cover: PreservedCover | None = None
    companion_images: tuple[CoverCompanion, ...] = ()
    keep_artist_list_version: bool = False
    artwork_scope: str = "ask"
    artwork_selection: str = "ranked"
    artwork_replacement: str = "higher_confidence"


@dataclass(frozen=True, slots=True)
class BundledArtworkApply:
    """Selected artwork carried through one confirmed metadata Apply."""

    candidate_id: str
    payload: ArtworkImageBytes
    provenance: ArtworkProvenance
    backup_directory: Path
    source_path: Path
    cohort: AlbumArtworkCohort
    confirmed_sources: tuple[Path, ...] | None = None
    confirmed_siblings: tuple[SourceIdentity, ...] = ()
    backup_retained: bool = True
    keep_artist_list_version: bool = False


@dataclass(frozen=True, slots=True)
class ArtworkSelectionSnapshot:
    """Artwork UI state retained while metadata approval reloads the queue."""

    discovery: ArtworkDiscovery
    candidate: ArtworkCandidate
    payload: ArtworkImageBytes | None
    provenance: ArtworkProvenance | None


@dataclass(frozen=True, slots=True)
class SharedArtworkProposal:
    """An approved album cover offered to exact-album sibling Review tracks."""

    source_path: Path
    album: str
    artist: str
    snapshot: ArtworkSelectionSnapshot


@dataclass(frozen=True, slots=True)
class QueuedReviewApply:
    """One approved file waiting for the serialized writer."""

    target: ReviewDecisionTarget


@dataclass(frozen=True, slots=True)
class QueuedReviewApplyResult:
    """One headless Apply completed from the desktop's serial write queue."""

    path: Path
    result: dict[str, object]


@dataclass(frozen=True, slots=True)
class ReviewQueueLoad:
    """One background Review load (0.7.74): its generation, its inputs and the loaded rows.

    The worker computes each row's change flags for these exact settings and library roots.
    0.8.33 (part RA): ``index`` is
    everything Review shows for the rows (``review_queue_index``), built on the worker against
    ``previous`` (the rows shown when the read started), and ``damaged`` the damaged sources
    the read found (the Damaged sources tab).
    """

    generation: int
    settings: UserSettings
    roots: tuple[Path, ...]
    items: Sequence[ReviewQueueItem] = ()
    artwork_path: Path | None = None
    previous: Sequence[ReviewQueueItem] | None = None
    index: ReviewQueueIndex | None = None
    damaged: tuple[InventoryRecord, ...] | None = None
    # The operation scope when the read started: the rows' membership is computed on the worker.
    scope: ScopeKey | None = None
    # The index of the rows shown when the read started: an unchanged row keeps its values.
    previous_index: ReviewQueueIndex | None = None
    # The Damaged sources tab's rows for these rows (made on the worker).
    damaged_rows: tuple[DamagedSourceRow, ...] | None = None
    # 0.8.36 (part RA): the column Review is sorted by and whether descending: its order is
    # worked out on the worker too (sorting the arrived rows took 0.76 s on the GUI thread on
    # production, 2.8 s at 200,000 rows).
    sort: tuple[int, bool] | None = None
    compact: bool = False
    database_version: ReviewReadVersion | None = None

    def loaded(
        self,
        items: Sequence[ReviewQueueItem],
        damaged: Sequence[InventoryRecord] | None = None,
        *,
        yield_gil: Callable[[], None] | None = None,
        path_kinds: Callable[[Sequence[ReviewQueueItem]], list[str]] | None = None,
        processes: int = 1,
    ) -> ReviewQueueLoad:
        index = build_review_queue_index(
            items,
            settings=self.settings,
            roots=self.roots,
            artwork_path=self.artwork_path,
            previous=self.previous,
            yield_gil=yield_gil,
            reuse=self.previous_index,
            reuse_equal=True,
            path_kinds=path_kinds,
            processes=processes,
        )
        return self.with_index(index, damaged, yield_gil=yield_gil)

    def with_index(
        self,
        index: ReviewQueueIndex,
        damaged: Sequence[InventoryRecord] | None,
        *,
        yield_gil: Callable[[], None] | None,
    ) -> ReviewQueueLoad:
        """Prepare the requested scope and sort, including when the rows are already current."""

        if self.scope is not None:
            index.waiting_count(self.scope, yield_gil=yield_gil)
        if self.sort is not None:
            index.prepare_sort(*self.sort, yield_gil=yield_gil)
        index.warm_lookups(yield_gil=yield_gil)
        # 0.8.58: the filters rail's bit sets, on the worker too.
        index.facets(yield_gil=yield_gil)
        if self.compact:
            index = index.compacted(yield_gil=yield_gil)
        return replace(
            self,
            items=index.items,
            index=index,
            damaged=None if damaged is None else tuple(damaged),
        )


@dataclass(frozen=True, slots=True)
class ReviewCandidateDetails:
    """What the proposal pane shows for one candidate of the selected row (0.8.33).

    ``dossier`` (None: the candidate is gone), its structured ``why`` and the row's newest
    ``approval`` of it; ``stale`` when the file moved between reading its candidates and its
    approval (the pane then shows nothing until the queue is read again, as before)."""

    candidate_id: str
    dossier: ReviewDossier | None
    why: WhyDocument | None
    approval: ReviewDecisionRecord | None
    stale: bool = False


@dataclass(frozen=True, slots=True)
class CurrentCoverRead:
    """The selected file's embedded front cover, read off the GUI thread (0.8.33).

    ``artwork`` is the embedded picture (None and no ``error``: the file has none), ``image``
    the decoded picture and ``scaled`` the preview (``QImage``: safe to make on a worker; None
    when it does not decode), ``error`` the read's failure.
    """

    artwork: EmbeddedArtworkPreview | None = None
    image: QImage | None = None
    scaled: QImage | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewSelectionLoad:
    """One background read of the selected Review row (0.8.33, part RA).

    The current ``candidates``, the chosen candidate's ``details``, the file's
    ``current_tags`` (None: unreadable), the available
    library ``roots`` the target-path preview places the file under, the embedded ``cover``, and
    the reviewer decisions of the selected tracks (``decisions``: the read's page, or its error).
    """

    generation: int
    path: str
    candidates: tuple[CandidateRecord, ...]
    details: ReviewCandidateDetails | None
    current_tags: ID3Metadata | None
    roots: tuple[Path, ...]
    cover: CurrentCoverRead
    # 0.8.62: the selected tracks (``review_decision_paths``: equal to their tuple).
    decision_paths: Sequence[Path] = ()
    decisions: Mapping[str, object] | None = None
    decisions_error: str | None = None
    # 0.8.37 part AI: the track's stored AI research report and cover reading (or None).
    ai_evidence: TrackAiEvidence | None = None
    recognition_evidence: RecognitionEvidence | None = None
    album_artist_keeps: dict[str, str | None] = field(default_factory=dict)
    # 0.9.10: the artist an approval of the shown candidate records.
    artist_spelling: str | None = None
    selection_changed: bool = False
    applied_operation: str | None = None
    matched_tags: WhyContext | None = None


type ReviewSelection = tuple[frozenset[str], str | None]


@dataclass(frozen=True, slots=True)
class ReviewReloadRequest:
    """An action's Review refresh waiting for its background read (0.7.80).

    ``selection`` is the Review selection (the selected rows' paths and the current row's)
    when the action asked. When the rows arrive, the request's selection options and ``then``
    (the Apply continuation, a reselection) apply only while the selection is still that one:
    a row the reviewer chose meanwhile is kept.
    """

    defer_selection_render: bool
    restore_selection: bool
    selection: ReviewSelection
    then: Callable[[], object] | None
