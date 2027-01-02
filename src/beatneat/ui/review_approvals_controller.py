"""Review's decisions on the selected proposals: approve, approve and apply, keep unresolved.

``ReviewApprovalsController`` records the reviewer's decisions through the review repository:

* **Approve** the selected proposal or proposals (``approve_selected_candidate``, the Review key A,
  the Approve menu), with the field locks and the reviewer's own values, and the cover chosen
  with them; **Approve all** of a filter's proposals after one question.
* **Approve and Apply**: the approval, then the write through ``window.review_apply_controller``
  (waiting for a cover lookup still running for the selection).
* **Keep unresolved** (the proposal stays undecided, with the reason recorded) and **Approve
  values** (the reviewer's corrected values).
* While the rows predate the last write, a decision waits (``refresh_stale_review_action``).
* 0.8.x (unreleased, part X5): while the window may not write (another process holds the
  database writer lease), a decision is refused before it starts and Review says why, in its
  status line, the window's and the write-refused banner (``_refused``); a refusal on the job
  (the lease lost meanwhile) says the same, and the rows show what was saved.

Recording a decision never changes a file; writes go through the Apply flows.

0.8.65: an approval saves the cover chosen with it (``application/saved_covers``): the picture
is kept in the reviewed-cover store and a cover decision is recorded in the approval's own
transaction, so the choice survives a reload and a restart and every Apply embeds it. The
picture is downloaded by the approval's job when only its preview was loaded; when it cannot be
had, the approval says the cover is not saved.

0.8.20: an approval is recorded by a job on the window's job base
(``approval_job``) in the desktop application: the spelling convergence, the decision rows and
the album cohort a shared cover reaches are read and written off the GUI thread while Review's
progress line says "Recording the approval…" and the row's decisions and editing wait. Tests and
embedders (no ``defer_startup_work``) record it on the GUI thread, as before.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QThread, QTimer, Slot
from PySide6.QtWidgets import QMessageBox

from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.approve_as_is import (
    approve_as_is,
    approve_as_is_if_nothing_changes,
)
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.evidence_confidence import KNOWN_PROPOSAL_PROVIDERS
from beatneat.application.home_overview import plural
from beatneat.application.metadata_mutation import MetadataMutationError, capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.review_rows import (
    respelled_artist,
    review_item_can_approve_in_bulk,
    review_item_has_date_change,
)
from beatneat.application.review_warnings import approval_warnings
from beatneat.application.saved_cover_marks import (
    record_pending,
)
from beatneat.application.saved_covers import (
    chosen_cover_document,
    keep_picture,
    save_approved_cover,
    withdraw_saved_cover,
)
from beatneat.automation.approval_batch import ApprovalBatchTrack
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.domain.identification import CandidateRecord, ReviewQueueItem
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.plugin_provider import is_plugin_provider
from beatneat.domain.review_dates import default_review_date_choice, review_date_confirmation
from beatneat.messages import viewing_draft
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.ui import messages_review as choices
from beatneat.ui import messages_review as decisions
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.action_availability import server_read_only_reason
from beatneat.ui.approval_cover_saves import SAVING as COVER_SAVING
from beatneat.ui.background_workers import FilePreflightWorker, ScanCancellationToken
from beatneat.ui.closing import accepted
from beatneat.ui.desktop_writer import WriteRefused, lease_refusal, review_status_words
from beatneat.ui.messages_pages import LIBRARY_EDIT_SELECTION
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.notices import show_notice
from beatneat.ui.review_progress import STEP_APPROVING, STEP_COVER_ALBUM
from beatneat.ui.review_records import (
    ArtworkSelectionSnapshot,
    QueuedReviewApproval,
    ReviewQueueContinuation,
)
from beatneat.ui.review_removals import proposal_clears
from beatneat.ui.table_widgets import selected_rows as selected_table_rows
from beatneat.ui.window_jobs import (
    NOTE_ONE_ITEM,
    JobController,
    JobControls,
    ProgressRelay,
    WindowJob,
)
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.write_access_question import SameClick

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.review_selection_controller import ReviewClick


_APPROVAL_UNNECESSARY = "No metadata or artwork changes · approval is unnecessary"
_SERVER_APPROVE_AS_IS = "Choose Approve as is to mark this track up to date without writing."


# Several tracks approved as they are go one track at a
# time, so their run can hold between two tracks and end there (``_approve_several_as_is``).
_AS_IS_CONTROLS = JobControls(
    pause=True,
    stop=True,
    pause_note="Hold before the next track; the tracks approved so far stay approved.",
    stop_note=(
        "Cancel ends after the current track: the tracks approved as they are so far stay "
        "approved, and nothing is written."
    ),
)

# 0.8.65 (no silent refusals): Approve on edited values that aren't complete yet.
VALUES_NOT_READY = "Add a note and fill in every value you changed before approving."


def _tracks(count: int) -> str:
    return f"{count:,} track" if count == 1 else f"{count:,} tracks"


@dataclass(frozen=True, slots=True)
class _CombinedApply:
    """The full click and the subset shown while its approval is being recorded."""

    click: ReviewClick
    pending: ReviewClick
    continuation: ReviewQueueContinuation | None
    selection_requests: int

    @property
    def mixed(self) -> bool:
        return self.click.rows != self.pending.rows

    def still_eligible(self, window: MainWindow) -> bool:
        """Narrowing to one row must not grant a single-song exception to a group."""
        selection = window.review_selection_controller
        # A mixed group narrows to its pending rows. A single remaining song
        # can now have controls which did not exist in the group's summary.
        if not self.pending.still_shown(selection.selection_click()):
            return False
        if not self.mixed:
            return True
        if selection.selection_requests != self.selection_requests:
            return False
        paths = tuple(Path(path) for _, path, _ in self.click.rows)
        rows = window.review_queue_controller.review_items_at(paths)
        return len(rows) == len(self.click.rows) and all(map(self._eligible, rows.values()))

    def _eligible(self, item: ReviewQueueItem) -> bool:
        identity = (item.inventory_record_id, item.path, item.top_candidate_id)
        expected = ReviewState.REQUIRED if identity in self.pending.rows else ReviewState.APPROVED
        return (
            identity in self.click.rows
            and item.decision_state == expected.value
            and not item.damaged_source
            and not approval_warnings(item)
        )

    def require_current_group(self, decisions: IdentificationReviewRepository) -> None:
        """On the worker, before a reduced group could receive individual consent."""
        ids = tuple(row[0] for row in self.click.rows)
        for start in range(0, len(ids), 256):
            batch = ids[start : start + 256]
            rows = decisions.list_queue_for_inventory(batch)
            if len(rows) != len(batch) or not all(map(self._eligible, rows)):
                raise ValueError("The proposals changed. Refresh Review and check the songs again.")


@dataclass(frozen=True, slots=True)
class _AsIsOutcome:
    """What approving several tracks as they are did: the tracks confirmed, the ones left out
    (each with why), and whether a Cancel ended it before the last track."""

    confirmed: tuple[Path, ...]
    left_out: tuple[tuple[Path, str], ...]
    cancelled: bool


@dataclass(frozen=True, slots=True)
class _ApproveAllPreview:
    targets: tuple[ReviewDecisionTarget, ...]
    plugin_count: int
    unknown_count: int
    damaged_count: int
    policy_count: int
    date_change_count: int
    # 0.9.10: candidate id -> the artist as Review shows it, and one example of an artist in
    # another spelling than research's, with its songs.
    shown_artists: dict[str, str] = field(default_factory=dict)
    respelled: tuple[str, int] | None = None
    warnings: tuple[str, ...] = ()
    own_count: int = 0


@dataclass(frozen=True, slots=True)
class _LetterProgress:
    progress: Callable[[int, int, str], None]

    def hooks(self, kind: str) -> dict[str, Any]:
        return {"progress": self.progress} if kind == "progress" else {}


@dataclass(frozen=True, slots=True)
class _ApprovalRecorded:
    """What an approval job recorded: the values written, and the shared cover's cohort."""

    values_by_candidate: dict[str, ReviewDecisionValues] | None
    cohort: AlbumArtworkCohort | None
    inline_error: str | None = None
    queued: tuple[QueuedReviewApproval, ...] = ()
    bulk_preview: _ApproveAllPreview | None = None
    bulk_approved: int | None = None
    # 0.8.65: the chosen cover's full picture and source, when the approval saved it; and
    # whether a chosen cover was saved (None: no cover was chosen with the approval).
    picture: tuple[ArtworkImageBytes, ArtworkProvenance] | None = None
    cover_saved: bool | None = None
    # 0.8.65 review: the chosen cover's picture is downloaded and saved after the approval.
    cover_pending: bool = False
    # Several tracks approved as they are.
    as_is: _AsIsOutcome | None = None
    letters: dict[str, Any] | None = None
    changed_song: str = ""
    # 0.9.10: not approved because the artist changed since it was shown (each with why), and
    # their rows as Review shows them now.
    left_out: tuple[tuple[Path, str], ...] = ()
    left_out_rows: tuple[ReviewQueueItem, ...] = ()


def _left_out_status(left_out: Sequence[tuple[Path, str]]) -> tuple[str, str]:
    """The status line's part for the tracks left out, and its tooltip (each one with why)."""

    if not left_out:
        return "", ""
    names = [path.name for path, _reason in left_out[:2]]
    more = len(left_out) - len(names)
    details = "\n".join(f"{path.name}: {reason}" for path, reason in left_out[:50])
    if len(left_out) > 50:
        details += f"\n…and {len(left_out) - 50:,} more"
    return (
        f"left out {_tracks(len(left_out))} ({', '.join(names)}"
        + (f" and {more:,} more" if more else "")
        + f"): {left_out[0][1]}",
        details,
    )


def _several_as_is_status(
    outcome: _AsIsOutcome, total: int, skipped_damaged: int
) -> tuple[str, str]:
    """Review's status line after several tracks were approved as they are, and its tooltip
    (every track left out, with why)."""

    parts: list[str] = []
    if outcome.confirmed:
        how = "as it is" if len(outcome.confirmed) == 1 else "as they are"
        parts.append(
            f"Approved {_tracks(len(outcome.confirmed))} {how} · up to date; nothing was written"
        )
    else:
        parts.append("None approved as they are")
    left_out, details = _left_out_status(outcome.left_out)
    if left_out:
        parts.append(left_out)
    if outcome.cancelled:
        left = total - len(outcome.confirmed) - len(outcome.left_out)
        parts.append(f"cancelled · {_tracks(left)} not approved")
    if skipped_damaged:
        parts.append(
            f"{_tracks(skipped_damaged)} skipped (damaged sources are approved one at a time)"
        )
    return " · ".join(parts), details


class ReviewApprovalsController(JobController):
    """Records the reviewer's approvals and keep-unresolved decisions."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._queued_records: deque[Callable[[], bool]] = deque()
        # 0.8.20: an approval's reads and writes, off the GUI thread (the desktop application).
        self.approval_job: WindowJob[FilePreflightWorker] = WindowJob(
            "review_approval",
            closing_status="Waiting for the approval to be recorded...",
            label="Recording an approval",
            unit="proposals",
            controls=JobControls(
                pause_note=NOTE_ONE_ITEM,
                stop_note=(
                    "Recording an approval is one database step: it can't be cancelled part-way."
                ),
            ),
        )
        self._approval_paths: frozenset[Path] = frozenset()
        self._approval_finish: Callable[[_ApprovalRecorded], None] | None = None
        self._approval_failed: Callable[[], None] | None = None
        # Several tracks approved as they are run one track
        # at a time with the shared count, Pause, Continue and Cancel; the approval job's own
        # words and controls come back when that run ends.
        self._approval_defaults = (
            self.approval_job.label,
            self.approval_job.unit,
            self.approval_job.controls,
            self.approval_job.closing_status,
        )
        self._letter_job = False
        self._as_is_relay = ProgressRelay(self._count_as_is, window)

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.approval_job,)

    def busy(self) -> bool:
        return self.approval_job.thread is not None

    def busy_paths(self) -> frozenset[Path]:
        """The tracks whose approval is being recorded."""

        return self._approval_paths if self.busy() else frozenset()

    def _show_review_status(self, text: str) -> None:
        status = self._window.review_page.review_action_status
        status.setText(review_status_words(text))
        status.setToolTip(text)

    def _refused(
        self,
        done: str,
        verb: str,
        *,
        via_server: bool = False,
        ask: bool = False,
        retry: Callable[[], None] | None = None,
    ) -> bool:
        """0.8.x (unreleased, part X5): refuse a decision before it starts while this window may
        not write, and say why (True when refused). 0.9.7: at a click (``ask`` or ``retry``) it
        also asks whether to switch this window to writing."""

        if via_server:
            return False
        return self._window.writer_lease_controller.refuse_review_change(
            done, verb, self._show_review_status, ask=ask, retry=retry
        )

    def _server_decision(self, operation: str, arguments: dict[str, object]) -> None:
        writer = self._window.writer_lease_controller.connect_tool_server()
        if writer is None:
            raise RuntimeError("The database writer changed. Review the decision again.")
        writer.call(operation, arguments)

    def _review_job_reason(self) -> str:
        """0.8.65 (no silent refusals): the Review job a decision waits for."""

        if self.busy():
            if self._letter_job:
                return words.LETTERS_WAIT()
            return "Available when the approval being recorded finishes."
        if self._window.review_apply_controller.busy():
            return "Available when the Apply finishes."
        return "Available when the current Review job finishes."

    def selected_approval_server_blocker(self, count: int) -> str | None:
        if count != 1:
            return server_read_only_reason("approve several together")
        page = self._window.review_page
        # 0.8.65 review: a chosen cover goes to the server with the approval (its picture kept
        # in the reviewed-cover store); before, it held the approval here.
        if (
            page.review_inline_values.target is None
            and not page.lock_genre_field_checkbox.isChecked()
            and page.current_genre_chips.kept_genres()
        ):
            # 0.8.65: the server's approval takes proposed genres only.
            return (
                "Keeping a current genre beside the proposed ones is saved by this desktop. "
                + server_read_only_reason("approve it")
            )
        return None

    def _server_approval_options(self, selected_candidate: CandidateRecord) -> dict[str, Any]:
        page = self._window.review_page
        options: dict[str, Any] = {
            "lock_filename": page.lock_filename_field_checkbox.isChecked(),
            "lock_title": page.lock_title_field_checkbox.isChecked(),
            "lock_artist": page.lock_artist_field_checkbox.isChecked(),
            # Review shows the live album when the candidate supplies none.
            "lock_album": page.lock_album_field_checkbox.isChecked()
            or not selected_candidate.album,
            "lock_date": page.lock_date_field_checkbox.isChecked(),
            "lock_genre": page.lock_genre_field_checkbox.isChecked(),
            "lock_composer": page.lock_composer_field_checkbox.isChecked(),
            "lock_producer": page.lock_producer_field_checkbox.isChecked(),
            "lock_publisher": page.lock_publisher_field_checkbox.isChecked(),
            "lock_album_artist": page.lock_album_artist_field_checkbox.isChecked(),
            "lock_track": page.lock_track_field_checkbox.isChecked(),
            "lock_disc": page.lock_disc_field_checkbox.isChecked(),
        }
        fields = self._window.review_fields_controller
        if not options["lock_genre"] and fields._suggested_genres(selected_candidate.genre):
            options["keep_genres"] = list(page.proposed_genre_chips.selected_genres())
        if not options["lock_date"] and (
            date_choice := fields.review_date_choice(selected_candidate)
        ):
            options["date_choice"] = date_choice
        return options

    def _combined_approval_choices(
        self, targets: tuple[ReviewDecisionTarget, ...]
    ) -> tuple[ApprovalBatchTrack, ...]:
        window = self._window
        rows = window.review_queue_controller.review_items_at(tuple(item.path for item in targets))
        choices = []
        for target in targets:
            row = rows.get(target.path)
            # The server's exact batch protocol can only record approvals for Apply.
            # A confirmed keep closes the proposal instead and needs its own action.
            if (
                row is not None
                and row.decision_state == ReviewState.REQUIRED.value
                and (len(targets) > 1 or row.review_state == ReviewState.NOT_READY.value)
                and not any(window.review_queue_controller.review_item_flags(row))
            ):
                raise ValueError(
                    _SERVER_APPROVE_AS_IS
                    if len(targets) == 1
                    else "Select the unchanged tracks separately and choose Approve as is. "
                    "Then apply the remaining tracks."
                )
            if row is None or row.review_state not in {
                ReviewState.REQUIRED.value,
                ReviewState.APPROVED.value,
            }:
                raise ValueError("Select pending or approved proposals that are shown in Review.")
            pending = row.review_state == ReviewState.REQUIRED.value
            options: dict[str, Any] = {}
            if len(targets) == 1:
                candidate = next(
                    (
                        item
                        for item in window.review_selection.candidates
                        if item.id == target.candidate_id
                    ),
                    None,
                )
                if candidate is None:
                    raise ValueError("Choose the current proposal before approving and applying.")
                fields = window.review_fields_controller
                if not pending and fields.effective_metadata_differs_from_latest_approval(
                    row, candidate
                ):
                    raise ValueError("Approve the changed fields before applying on the server.")
                if pending:
                    if fields.all_proposed_changes_are_explicitly_kept(row, candidate):
                        raise ValueError(_SERVER_APPROVE_AS_IS)
                    if not self._single_approval_needed(
                        include_selected_artwork=False, keep_selection=False
                    ):
                        raise ValueError(_APPROVAL_UNNECESSARY)
                    options = self._server_approval_options(candidate)
            choices.append(
                ApprovalBatchTrack(
                    path=target.path,
                    candidate_id=target.candidate_id,
                    needs_approval=pending,
                    **options,
                )
            )
        return tuple(choices)

    def _single_approval_needed(
        self, *, include_selected_artwork: bool, keep_selection: bool
    ) -> bool:
        return (
            self._window.review_selection.candidate_has_metadata_changes
            or self._window.review_fields_controller.selected_target_path_has_change()
            or include_selected_artwork
            or keep_selection
        )

    def combined_approval_server_blocker(
        self, count: int, *, for_queue: bool = False
    ) -> str | None:
        window = self._window
        page = window.review_page
        if count < 1:
            return run_words.RUN_SELECT()
        if window._safe_mode:
            return "Media writes are disabled in Safe Mode."
        if not for_queue and (self.busy() or window.review_apply_controller.busy()):
            return "Wait for the current Review job to finish."
        if window.review_selection_controller.selection_pending:
            return "Wait for Review to finish reading the current proposal."
        if page.review_inline_values.target is not None:
            return "Approve your edited values before applying."
        if count == 1:
            return self.selected_approval_server_blocker(count)
        paths = window.library_actions_controller.selected_review_paths()
        rows = window.review_queue_controller.review_items_at(paths)
        if any(item.damaged_source for item in rows.values()):
            return "Handle a damaged source on its own before applying."
        return None

    def _approve_and_apply_on_server(self, targets: tuple[ReviewDecisionTarget, ...]) -> None:
        if reason := self.combined_approval_server_blocker(len(targets)):
            self._show_review_status(reason)
            return
        try:
            choices = self._combined_approval_choices(targets)
        except ValueError as exc:
            self._show_review_status(str(exc))
            return
        apply = self._window.review_apply_controller
        if not any(choice.needs_approval for choice in choices):
            apply.apply_review_selection()
            return

        def still_reviewed() -> bool:
            if self._window.review_selection_controller.selection_pending or (
                len(targets) == 1 and self.selected_approval_server_blocker(1)
            ):
                return False
            try:
                return self._combined_approval_choices(targets) == choices
            except ValueError:
                return False

        apply.start_combined_server_approval(choices, still_reviewed)

    def _show_refused(self, refused: WriteRefused, *, verb: str = "approve") -> None:
        """A decision the writer lease refused while it was being recorded: say so, and show the
        rows as the database holds them (nothing, or the part saved before the refusal)."""

        if refused.done:
            done = f"Saved {refused.done:,} of {refused.total:,}; the rest not saved"
        else:
            done = "Not approved" if verb == "approve" else "Not saved"
        lease = self._window.writer_lease_controller
        text = lease.review_refusal_text(done, verb)
        self._window.review_queue_controller.clear_review_continuation()
        lease.show_review_refusal(text, self._show_review_status)
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue(
            then=lambda: self._show_review_status(text)
        )

    @Slot()
    def approve_all_proposals(self) -> None:
        """Preview and record bulk approval off the window's thread."""
        if blocker := self._window._review_blocking_job():
            self._window.status_label.setText(self._window._retry_after_job(blocker))
            return
        if holder := self._window.writer_lease_controller.tool_server_holder():
            self._window.review_apply_controller._server_changes().start_approve_all(holder)
            return
        if self._refused("Nothing approved", "approve", retry=self.approve_all_proposals):
            return
        active_paths = self._window._active_background_processing_paths()
        sessions = self._window._session_factory
        settings = self._window._user_settings

        def prepare() -> _ApprovalRecorded:
            from beatneat.application.decode_damage import held_keys
            from beatneat.db.repositories import normalize_path

            with sessions() as session:
                queue = IdentificationReviewRepository(session).list_full_queue(undecided_only=True)
            proposals = [
                item
                for item in queue
                if review_item_can_approve_in_bulk(item)
                and Path(item.path).absolute() not in active_paths
            ]
            plugins = sum(is_plugin_provider(item.provider) for item in proposals)
            eligible = [
                item
                for item in proposals
                if item.provider in KNOWN_PROPOSAL_PROVIDERS
                and not is_plugin_provider(item.provider)
            ]
            unknown = len(proposals) - plugins - len(eligible)
            decode_held = held_keys(sessions, settings)
            approving = []
            damaged = policy_held = date_changes = 0
            for item in eligible:
                path = Path(item.path)
                holds_damage = item.damaged_source or (
                    bool(decode_held) and normalize_path(path) in decode_held
                )
                holds_date = item.field_policy_hold is not None
                damaged += int(holds_damage)
                policy_held += int(holds_date)
                if not holds_damage and not holds_date:
                    date_changes += int(review_item_has_date_change(item))
                    approving.append(item)
            preview = _ApproveAllPreview(
                tuple(
                    ReviewDecisionTarget(path=Path(item.path), candidate_id=item.top_candidate_id)
                    for item in approving
                ),
                plugins,
                unknown,
                damaged,
                policy_held,
                date_changes,
                {item.top_candidate_id: item.proposed_artist for item in approving},
                respelled_artist(approving),
                tuple(reasons[0] for item in queue if (reasons := approval_warnings(item))),
                sum(bool(item.own_edits) for item in approving),
            )
            return _ApprovalRecorded(None, None, bulk_preview=preview)

        self._run_approval(
            (),
            prepare,
            self._confirm_approve_all,
            force_worker=True,
            progress_label="Checking the proposals for approval",
        )

    def _confirm_approve_all(self, result: _ApprovalRecorded) -> None:
        preview = result.bulk_preview
        if preview is None:
            return
        if preview.warnings:
            self._window.review_queue_controller.report_warnings(
                len(preview.warnings), preview.warnings[0]
            )
        unrecognized_note = (
            words.QUEUE_ALL_UNKNOWN(n=preview.unknown_count) if preview.unknown_count else ""
        )
        date_note = review_date_confirmation(preview.date_change_count)
        if preview.date_change_count and viewing_draft():
            date_note = (
                words.QUEUE_ALL_FILE_DATE
                if default_review_date_choice() == "file"
                else words.QUEUE_ALL_PROPOSED_DATE
            )(n=preview.date_change_count)
        skipped_note = (
            (f" · {unrecognized_note}" if preview.unknown_count else "")
            + (
                f" · {plural(preview.plugin_count, 'plugin proposal')} left for your review"
                if preview.plugin_count
                else ""
            )
            + (
                f" · {plural(preview.damaged_count, 'damaged source')} left for manual review"
                if preview.damaged_count
                else ""
            )
            + (
                f" · {preview.policy_count:,} left in Review because a field policy keeps "
                "the date of another album"
                if preview.policy_count
                else ""
            )
        )
        if not preview.targets:
            self._window.status_label.setText(
                "No metadata-changing proposals are awaiting approval" + skipped_note
            )
            self._window.library_page.refresh_summary()
            return
        if self._refused("Nothing approved", "approve", ask=True):
            return
        example = preview.respelled
        answer = show_notice(
            "question",
            self._window,
            words.QUEUE_ALL_TITLE(),
            words.QUEUE_ALL_QUESTION(n=len(preview.targets))
            + "\n\n"
            + (words.QUEUE_ALL_ARTIST(artist=example[0], n=example[1]) + "\n\n" if example else "")
            + (f"{date_note}\n\n" if preview.date_change_count else "")
            + (f"{unrecognized_note}.\n\n" if preview.unknown_count else "")
            + (
                words.QUEUE_ALL_DAMAGE(n=preview.damaged_count) + "\n\n"
                if preview.damaged_count
                else ""
            )
            + (choices.OWN_EDIT_COUNT(n=preview.own_count) + "\n\n" if preview.own_count else "")
            + words.QUEUE_ALL_NO_WRITE(),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        active = self._window._active_background_processing_paths()
        if active and any(target.path.absolute() in active for target in preview.targets):
            self._window.status_label.setText("A track started processing. Open Approve all again.")
            return
        if self.busy() or self._refused("Nothing approved", "approve", ask=True):
            return
        sessions = self._window._session_factory

        def record() -> _ApprovalRecorded | WriteRefused:
            approved = 0
            left_out: list[tuple[Path, str]] = []
            try:
                for start in range(0, len(preview.targets), 500):
                    with sessions.begin() as session:
                        approved += IdentificationReviewRepository(session).approve_candidates(
                            preview.targets[start : start + 500],
                            shown_artists=preview.shown_artists,
                            left_out=left_out,
                        )
            except ValueError as error:
                return _ApprovalRecorded(
                    None, None, inline_error=str(error), bulk_approved=approved
                )
            except Exception as error:
                refusal = lease_refusal(error)
                if refusal is None:
                    raise
                return WriteRefused(str(refusal), approved, len(preview.targets))
            return _ApprovalRecorded(None, None, bulk_approved=approved, left_out=tuple(left_out))

        def finish(recorded: _ApprovalRecorded) -> None:
            approved = recorded.bulk_approved
            if approved is None:
                return
            if recorded.inline_error is None:
                left_out, details = _left_out_status(recorded.left_out)
                self._window.status_label.setText(
                    f"Approved {plural(approved, 'proposal')} · no MP3 files were changed"
                    + skipped_note
                    + (f" · {left_out}" if left_out else "")
                )
                self._window.status_label.setToolTip(details)
            else:
                self._window.status_label.setText(
                    f"Approved {approved:,}; remaining proposals changed and were left pending"
                )
                self._window.status_label.setToolTip(safe_status_error(recorded.inline_error))
            self._window.inventory_model.reload()
            self._window.review_queue_controller.reload_review_queue()
            self._window.library_page.refresh_summary()
            self._window.navigation.setCurrentRow(Workspace.REVIEW)

        self._run_approval(
            (),
            record,
            finish,
            force_worker=True,
            progress_label=f"Approving {len(preview.targets):,} proposals",
        )

    @Slot()
    def approve_selected_candidate(self) -> None:
        """Record user confirmation without applying the proposed metadata."""

        if self._window.review_selection_controller.decision_held():
            return
        if self._window.review_page.review_inline_values.target is not None:
            self._approve_inline_values()
            return
        self.approve_selected_candidates(refresh_models=True)

    def approve_selected_candidates(
        self,
        *,
        refresh_models: bool,
        then: _CombinedApply | None = None,
        queued_failed: Callable[[], None] | None = None,
        queued_recorded: Callable[
            [tuple[QueuedReviewApproval, ...], tuple[tuple[Path, str], ...], tuple[Path, ...]],
            None,
        ]
        | None = None,
    ) -> bool:
        """Persist the selected decision, optionally deferring the expensive queue rebuild.

        Approve & Apply already performs a definitive refresh after the verified file
        transaction. Rebuilding Inventory and every Review row between its approval and
        preflight duplicated that work on the GUI thread and made the combined action feel
        substantially slower as libraries grew.

        0.8.20: the reads and writes run in ``approval_job`` in the desktop application; False
        when nothing was started (refused, or another Review job runs), True when the approval
        was recorded (tests, embedders) or is being recorded. ``then`` keeps the exact scope
        for Approve & Apply until the decision has been recorded and shown.
        """

        page = self._window.review_page
        targets = self.selected_review_targets()
        if not targets:
            return False
        if len(targets) == 1 and self._window.review_fields_controller.waiting_for_folder():
            return False
        if queued_recorded is None and (self.busy() or self._window.review_apply_controller.busy()):
            page.review_action_status.setText(
                "Approval waits · Review is still recording or writing the last change"
            )
            return False
        via_server = then is None and self._window.writer_lease_controller.tool_server_connected()
        if self._refused("Not approved", "approve", via_server=via_server, ask=then is None):
            return False
        if (
            via_server
            and (reason := self.selected_approval_server_blocker(len(targets)))
            # 0.8.65 verification: several tracks that change nothing are approved as they are
            # through the server too.
            and not (len(targets) > 1 and self._all_as_is(targets))
        ):
            self._show_review_status(reason)
            return False
        if queued_recorded is None and self._window._background_processing_conflicts(
            tuple(target.path for target in targets)
        ):
            page.review_action_status.setText(
                "Approval paused · this track is still being processed; select another row or "
                "retry after the active file completes"
            )
            return False
        # Decided before damaged sources are skipped: a multi-row approval stays one even when
        # a single track remains (each file's top proposal, never the inspector's values).
        single = len(targets) == 1
        skipped_damaged = 0
        shown_artists: dict[str, str] = {}
        as_is_targets: tuple[ReviewDecisionTarget, ...] = ()
        if not single:
            # 0.7.40: a multi-row approval never approves a damaged source.
            # 0.8.36: the targets' own rows (every row's Path was made: seconds at 200,000).
            rows = self._window.review_queue_controller.review_items_at(
                tuple(target.path for target in targets)
            )
            warnings = [reasons[0] for row in rows.values() if (reasons := approval_warnings(row))]
            if warnings:
                self._window.review_queue_controller.report_warnings(len(warnings), warnings[0])
                targets = tuple(
                    target
                    for target in targets
                    if target.path in rows and not approval_warnings(rows[target.path])
                )
                if not targets:
                    return False
            kept = tuple(
                target
                for target in targets
                if (row := rows.get(target.path)) is None or not row.damaged_source
            )
            skipped_damaged = len(targets) - len(kept)
            if not kept:
                page.review_action_status.setText(
                    "Approval skipped · every selected track is a damaged source; approve a "
                    "damaged source on its own (one row) after reviewing it"
                )
                return False
            targets = kept
            shown_artists = {row.top_candidate_id: row.proposed_artist for row in rows.values()}
            # Several waiting tracks whose proposals change
            # nothing are confirmed as they are in one go. Before, Approve recorded approvals
            # with nothing to write, and the rows stayed in Review.
            flags = self._window.review_queue_controller.review_item_flags
            matching = tuple(
                target
                for target in targets
                if (item := rows.get(target.path)) is not None
                and item.decision_state == ReviewState.REQUIRED.value
                and not any(flags(item))
            )
            if len(matching) == len(targets):
                return self._approve_several_as_is(
                    targets, via_server=via_server, skipped_damaged=skipped_damaged, then=then
                )
            if then is not None or queued_recorded is not None:
                # A changed sibling is not permission to write to a matching file.
                as_is_targets = matching
        include_selected_artwork = bool(
            single
            and self._window.review_selection.artwork_candidate is not None
            and self._window.review_selection.candidate_id == targets[0].candidate_id
            and not page.keep_current_artwork_checkbox.isChecked()
        )
        selected_item = None
        selected_candidate = None
        if single:
            selected_item = self._window.review_queue_controller.review_items_at(
                (targets[0].path,)
            ).get(targets[0].path)
            selected_candidate = next(
                (
                    candidate
                    for candidate in self._window.review_selection.candidates
                    if candidate.id == targets[0].candidate_id
                ),
                None,
            )
        keep_selection = bool(
            selected_item is not None
            and selected_candidate is not None
            and self._window.review_fields_controller.all_proposed_changes_are_explicitly_kept(
                selected_item, selected_candidate
            )
        )
        if (
            selected_item is not None
            and selected_candidate is not None
            and self._window.review_fields_controller.nothing_is_proposed(
                selected_item, selected_candidate
            )
        ):
            # 0.8.65: nothing is proposed, or every change is kept back. Before, Approve was
            # disabled (or recorded an approval with nothing to write) and the row stayed in
            # Review; now the file is confirmed as it is and leaves Review.
            return self._approve_as_is(targets[0], via_server=via_server, then=then)
        if single and not self._single_approval_needed(
            include_selected_artwork=include_selected_artwork, keep_selection=keep_selection
        ):
            page.review_action_status.setText(_APPROVAL_UNNECESSARY)
            return False
        artwork_snapshot = (
            ArtworkSelectionSnapshot(
                discovery=self._window._artwork_discovery,
                candidate=self._window.review_selection.artwork_candidate,
                payload=self._window.review_selection.artwork_payload,
                provenance=self._window.review_selection.artwork_provenance,
            )
            if include_selected_artwork
            and self._window._artwork_discovery is not None
            and self._window.review_selection.artwork_candidate is not None
            else None
        )
        shared_artwork_count = 0
        # 0.8.65: whether the chosen cover was saved with the approval (None: none chosen), and
        # an approval that keeps the current cover withdraws one an earlier approval saved.
        cover_saved: bool | None = None
        not_approved: tuple[tuple[Path, str], ...] = ()
        keeps_current_cover = bool(single and page.keep_current_artwork_checkbox.isChecked())
        cover_store = self._window.artwork_apply_controller.saved_cover_store()
        values_by_candidate: dict[str, ReviewDecisionValues] | None = None
        released = frozenset[str]()
        if single:
            if selected_item is None or selected_candidate is None:
                self.refresh_stale_review_action()
                return False
            title, artist, album, _album_artist, date = (
                self._window.review_fields_controller.effective_review_values(
                    selected_item, selected_candidate
                )
            )
            # 0.8.20: the artist and album converge in record(), off the GUI thread.
            genre, composer, producer, publisher = (
                self._window.review_fields_controller.effective_supplemental_values(
                    selected_item, selected_candidate
                )
            )
            if not title or not artist:
                page.review_action_status.setText(
                    "Approval unavailable · title and artist cannot be empty"
                )
                return False
            values_by_candidate = {
                selected_candidate.id: ReviewDecisionValues(
                    title=title,
                    artist=artist,
                    album=album,
                    date=date,
                    genre=genre,
                    composer=composer,
                    producer=producer,
                    publisher=publisher,
                    keep_current_filename=page.lock_filename_field_checkbox.isChecked(),
                    keep_current_release_fields=self._window.review_fields_controller.kept_release_fields(),
                    keep_current_text_fields=frozenset(
                        field
                        for field, checkbox in (
                            ("title", page.lock_title_field_checkbox),
                            ("artist", page.lock_artist_field_checkbox),
                            ("album", page.lock_album_field_checkbox),
                            ("date", page.lock_date_field_checkbox),
                            ("genre", page.lock_genre_field_checkbox),
                            ("composer", page.lock_composer_field_checkbox),
                            ("producer", page.lock_producer_field_checkbox),
                            ("publisher", page.lock_publisher_field_checkbox),
                        )
                        if checkbox.isChecked()
                    ),
                    date_choice=self._window.review_fields_controller.review_date_choice(
                        selected_candidate
                    ),
                )
            }
            chosen = values_by_candidate[selected_candidate.id]
            released = (
                frozenset(dict(selected_item.own_edits))
                - chosen.keep_current_text_fields
                - chosen.keep_current_release_fields
            )
        # 0.8.36: the targets' rows from the queue index (the target set was rebuilt and a
        # Path made for every row of the queue: 6.2 s for one proposal at 200,000 rows).
        state_by_path = {
            path: item.decision_state
            for path, item in self._window.review_queue_controller.review_items_at(
                tuple(target.path for target in targets)
            ).items()
        }
        pending_targets = tuple(
            target
            for target in targets
            if state_by_path.get(target.path) == ReviewState.REQUIRED.value
        )
        approved_targets = tuple(
            target
            for target in targets
            if state_by_path.get(target.path) == ReviewState.APPROVED.value
        )
        if len(pending_targets) + len(approved_targets) != len(targets):
            self.refresh_stale_review_action()
            return False

        # Queuing must not turn an existing approval into a fresh decision. Bind it
        # before a prior approval or the source reads can delay this worker.
        queued_ids: dict[str, str] = {}
        queued_group = None
        if queued_recorded is not None and approved_targets:
            with self._window._session_factory() as session:
                repository = IdentificationReviewRepository(session)
                for start in range(0, len(approved_targets), 256):
                    current = repository.get_approved_decisions(
                        approved_targets[start : start + 256]
                    )
                    queued_ids.update((key, item.id) for key, item in current.items())
            if len(queued_ids) != len(approved_targets):
                self.refresh_stale_review_action()
                return False
        if queued_recorded is not None and not single:
            selection = self._window.review_selection_controller
            click = selection.selection_click()
            if click is None or len(click.rows) != len(targets):
                self.refresh_stale_review_action()
                return False
            waiting = {str(item.path) for item in pending_targets}
            pending = replace(click, rows=frozenset(r for r in click.rows if r[1] in waiting))
            queued_group = _CombinedApply(click, pending, None, selection.selection_requests)
        as_is_paths = tuple(target.path for target in as_is_targets)
        unchanged = set(as_is_paths)
        if unchanged:
            pending_targets = tuple(t for t in pending_targets if t.path not in unchanged)
        settings = self._window._user_settings
        roots = tuple(self._window._review_root_paths)

        def require_queued_decisions(
            repository: IdentificationReviewRepository, group: tuple[ReviewDecisionTarget, ...]
        ) -> None:
            if not queued_ids:
                return
            for start in range(0, len(group), 256):
                chunk = group[start : start + 256]
                current = repository.get_approved_decisions(chunk)
                if len(current) != len(chunk) or any(
                    item.id != queued_ids.get(key) for key, item in current.items()
                ):
                    raise ValueError(
                        "The approval changed. Refresh Review and check the songs again."
                    )

        lock_artist = page.lock_artist_field_checkbox.isChecked()
        lock_album = page.lock_album_field_checkbox.isChecked()
        converge = (
            (selected_item, selected_candidate, lock_artist, lock_album)
            if single and selected_item is not None and selected_candidate is not None
            else None
        )
        share_from = (
            (targets[0].path, selected_candidate)
            if artwork_snapshot is not None and selected_candidate is not None and single
            else None
        )

        server_arguments: dict[str, object] = {}
        if via_server and selected_candidate is not None:
            server_arguments = {
                "path": str(targets[0].path),
                "candidate_id": targets[0].candidate_id,
                **self._server_approval_options(selected_candidate),
            }

        def queued_witnesses(
            session: Any,
            decisions: IdentificationReviewRepository,
            batch: tuple[ReviewDecisionTarget, ...],
            sources: dict[Path, SourceIdentity],
        ) -> tuple[QueuedReviewApproval, ...]:
            if queued_recorded is None:
                return ()
            inventory = InventoryRepository(session)
            witnesses = []
            for target in batch:
                saved = decisions.get_approved_decision(target.path, target.candidate_id)
                row = inventory.get_by_path(target.path)
                if saved is None or row is None:
                    raise ValueError("The queued approval changed before it was recorded.")
                observed = sources.get(target.path)
                sha256 = (
                    observed.sha256_hex
                    if observed is not None
                    and (observed.size_bytes, observed.modified_time_ns)
                    == (row.size_bytes, row.modified_time_ns)
                    else None
                )
                witnesses.append(
                    QueuedReviewApproval(
                        target, saved.id, row.size_bytes, row.modified_time_ns, sha256
                    )
                )
            return tuple(witnesses)

        def record() -> _ApprovalRecorded | WriteRefused:
            """The approval's reads and writes (off the GUI thread in the desktop application);
            a refusal of the writer lease is returned, with how many were saved before it."""

            values = values_by_candidate
            sources: dict[Path, SourceIdentity] = {}
            if queued_recorded is not None:
                for target in targets:
                    try:
                        sources[target.path] = capture_source_identity(target.path)
                    except (OSError, MetadataMutationError):
                        # Keep the approval even when the file cannot be safely bound to Apply.
                        continue
            if via_server:
                # 0.8.65 review: the chosen cover goes with the approval (its picture kept in
                # the reviewed-cover store the server reads); one shown only as a preview is
                # saved through the server once it is downloaded.
                arguments = dict(server_arguments)
                loaded = None
                if artwork_snapshot is not None and single:
                    loaded = self._window.artwork_lookup_controller.picture_for_approval(
                        artwork_snapshot, download=False
                    )
                if loaded is not None and artwork_snapshot is not None:
                    keep_picture(cover_store, artwork_snapshot.candidate.image, loaded[0])
                    arguments["cover"] = chosen_cover_document(
                        artwork_snapshot.candidate.image, loaded[0]
                    )
                elif keeps_current_cover:
                    arguments["keep_current_cover"] = True
                elif artwork_snapshot is not None and single:
                    # 0.8.65 verification: the picture still downloading is recorded as pending
                    # with this approval; only it is saved later, while this approval stands.
                    arguments["pending_cover_url"] = artwork_snapshot.candidate.image.image_url
                self._server_decision("review.approve", arguments)
                with self._window._session_factory() as session:
                    captured = queued_witnesses(
                        session, IdentificationReviewRepository(session), targets, sources
                    )
                pending = artwork_snapshot is not None and single and loaded is None
                return _ApprovalRecorded(
                    values,
                    None,
                    picture=loaded,
                    cover_saved=None if artwork_snapshot is None or pending else loaded is not None,
                    cover_pending=pending,
                    queued=captured,
                )
            # 0.8.65: the chosen cover's full picture, kept in the reviewed-cover store before
            # the approval is recorded. 0.8.65 review: only one already loaded; a cover shown as
            # a preview is downloaded and saved after the approval (``approval_cover_saves``),
            # so a slow source never holds Review's decisions.
            picture = None
            if artwork_snapshot is not None and single:
                picture = self._window.artwork_lookup_controller.picture_for_approval(
                    artwork_snapshot, download=False
                )
                if picture is not None:
                    try:
                        keep_picture(cover_store, artwork_snapshot.candidate.image, picture[0])
                    except (OSError, ValueError):
                        picture = None

            def save_cover(session: Any) -> None:
                """In the approval's transaction: the chosen cover, or none any more."""

                if not single:
                    return
                if picture is not None and artwork_snapshot is not None:
                    save_approved_cover(
                        session,
                        path=targets[0].path,
                        candidate_id=targets[0].candidate_id,
                        image=artwork_snapshot.candidate.image,
                        payload=picture[0],
                    )
                elif keeps_current_cover:
                    withdraw_saved_cover(
                        session,
                        targets[0].path,
                        message="Approved again keeping the current cover.",
                        candidate_id=targets[0].candidate_id,
                    )
                elif artwork_snapshot is not None:
                    # 0.8.65 verification: the picture still downloading is recorded as pending
                    # with this approval; only it is saved later, while this approval stands.
                    record_pending(
                        session,
                        candidate_id=targets[0].candidate_id,
                        image_url=artwork_snapshot.candidate.image.image_url,
                    )

            if converge is not None and values is not None:
                item, candidate, locked_artist, locked_album = converge
                decision = values[candidate.id]
                artist, album = self._window.review_fields_controller.converged_approval_values(
                    item,
                    candidate,
                    decision.artist,
                    decision.album,
                    lock_artist=locked_artist,
                    lock_album=locked_album,
                )
                values = {
                    candidate.id: replace(decision, artist=artist or decision.artist, album=album)
                }
            saved = 0
            left_out: list[tuple[Path, str]] = []
            captured_list: list[QueuedReviewApproval] = []
            try:
                if as_is_targets:
                    # A mixed group may have nothing to write for some pending songs.
                    # Confirm those as-is only; a changed song stops the whole handoff.
                    with self._window._session_factory.begin() as session:
                        decisions = IdentificationReviewRepository(session)
                        require_queued_decisions(decisions, approved_targets)
                        if (group := queued_group or then) is not None:
                            group.require_current_group(decisions)
                        for target in as_is_targets:
                            approve_as_is_if_nothing_changes(
                                session,
                                path=target.path,
                                candidate_id=target.candidate_id,
                                settings=settings,
                                available_roots=roots,
                            )
                    saved += len(as_is_targets)
                for start in range(0, len(pending_targets), 500):
                    batch = pending_targets[start : start + 500]
                    with self._window._session_factory.begin() as session:
                        decisions = IdentificationReviewRepository(session)
                        if not start and queued_group is not None and not as_is_targets:
                            require_queued_decisions(decisions, approved_targets)
                            queued_group.require_current_group(decisions)
                        if single and then is not None and then.mixed:
                            then.require_current_group(decisions)
                        elif single:
                            decisions.accept_recording(batch[0].path)
                        decisions.approve_candidates(
                            batch,
                            values_by_candidate=values,
                            released=released,
                            shown_artists=shown_artists,
                            left_out=left_out,
                        )
                        if left_out:
                            skipped = {path for path, _why in left_out}
                            batch = tuple(target for target in batch if target.path not in skipped)
                        captured_list.extend(queued_witnesses(session, decisions, batch, sources))
                        save_cover(session)
                    saved += len(batch)
                for start in range(0, len(approved_targets), 500):
                    renewed = approved_targets[start : start + 500]
                    with self._window._session_factory.begin() as session:
                        decisions = IdentificationReviewRepository(session)
                        require_queued_decisions(decisions, renewed)
                        if (
                            not start
                            and queued_group is not None
                            and not pending_targets
                            and not as_is_targets
                        ):
                            queued_group.require_current_group(decisions)
                        if single and then is not None and then.mixed:
                            then.require_current_group(decisions)
                        elif single:
                            decisions.accept_recording(renewed[0].path)
                        decisions.renew_approved_candidates(
                            renewed,
                            values_by_candidate=values,
                            replace_choices=queued_recorded is None or single,
                            reuse_unused=queued_recorded is not None,
                        )
                        captured_list.extend(queued_witnesses(session, decisions, renewed, sources))
                        save_cover(session)
                    saved += len(renewed)
                left_out_rows: list[ReviewQueueItem] = []
                if left_out and not refresh_models:
                    with self._window._session_factory() as session:
                        rows = IdentificationReviewRepository(session)
                        found = (rows.get_queue_item(path) for path, _why in left_out)
                        left_out_rows.extend(row for row in found if row is not None)
            except Exception as exc:
                refusal = lease_refusal(exc)
                if refusal is None:
                    raise
                return WriteRefused(str(refusal), saved, len(targets))
            cohort = None
            if share_from is not None:
                self._window.review_apply_controller.steps.emit_step(STEP_COVER_ALBUM)
                cohort = self._window.artwork_lookup_controller.approved_artwork_cohort(*share_from)
            pending = artwork_snapshot is not None and single and picture is None
            return _ApprovalRecorded(
                values,
                cohort,
                queued=tuple(captured_list),
                picture=picture,
                cover_saved=None if artwork_snapshot is None or pending else picture is not None,
                cover_pending=pending,
                left_out=tuple(left_out),
                left_out_rows=tuple(left_out_rows),
            )

        window = self._window
        queue = window.review_queue_controller
        selection = window.review_selection_controller
        approving = selection.selection_click() if then is not None else None
        continuation = (
            queue.make_review_continuation()
            if refresh_models and window._review_state_filter == "decide"
            else None
        )

        def finish(recorded: _ApprovalRecorded) -> None:
            nonlocal shared_artwork_count, artwork_snapshot, cover_saved, not_approved
            cover_saved = recorded.cover_saved
            not_approved = recorded.left_out
            if recorded.cover_pending and artwork_snapshot is not None:
                # 0.8.65 review: the picture is downloaded and saved from here on; the row is
                # read again once it is saved.
                self._window.approval_cover_saves.start(
                    targets[0].path,
                    targets[0].candidate_id,
                    artwork_snapshot,
                    via_server=via_server,
                )
            if recorded.picture is not None and artwork_snapshot is not None:
                # The picture the approval saved is the one shown and applied from here on.
                artwork_snapshot = replace(
                    artwork_snapshot,
                    payload=recorded.picture[0],
                    provenance=recorded.picture[1],
                )
            if share_from is not None and artwork_snapshot is not None:
                shared_artwork_count = (
                    self._window.artwork_lookup_controller.share_approved_artwork(
                        share_from[0],
                        share_from[1],
                        artwork_snapshot,
                        cohort=recorded.cohort,
                    )
                )
            shown = targets
            if as_is_paths:
                if then is not None:
                    self._refresh_as_is(
                        as_is_paths,
                        then,
                        other_pending=tuple(target.path for target in pending_targets),
                        left_out=not_approved,
                    )
                    return
                shown = tuple(target for target in targets if target.path not in unchanged)
                window.inventory_model.reload()
                queue.reload_review_queue(changed_paths=as_is_paths, follow_saved_covers=False)
            if not_approved and not refresh_models:
                # 0.9.10: a track that was left out stays as it is, with its new spelling.
                skipped = {path for path, _why in not_approved}
                shown = tuple(target for target in shown if target.path not in skipped)
                fresh = {row.path: row for row in recorded.left_out_rows}
                self._window.review_queue_controller.replace_loaded_rows(
                    tuple(skipped), lambda item: fresh.get(item.path, item)
                )
            # An approval can finish after the reviewer has moved on. Update the rows,
            # but never reselect the old song or clear another song's inspector.
            moved = then is not None and (
                approving is None
                or approving != selection.selection_click()
                or (then.mixed and selection.selection_requests != then.selection_requests)
            )
            self._show_recorded_approval(
                shown,
                approving=approving,
                refresh_models=refresh_models,
                keep_selection=keep_selection,
                show_decision=show_decision
                if queued_recorded is None and not moved
                else lambda: None,
                decision_status=decision_status,
                saved_cover=bool(cover_saved),
            )
            if queued_recorded is not None:
                queued_recorded(recorded.queued, not_approved, as_is_paths)
            if then is not None:
                if moved:
                    self._stop_combined_apply()
                    return
                self._apply_approved_selection(
                    then.click, then.continuation, not_approved, mixed=then.mixed
                )

        def decision_status() -> str:
            if (
                single
                and artwork_snapshot is not None
                and self._window.approval_cover_saves.pending(
                    targets[0].path, targets[0].candidate_id
                )
            ):
                return COVER_SAVING
            if artwork_snapshot is not None and cover_saved is False:
                # 0.8.65: never silently: the choice would be lost at the next reload.
                return (
                    "Approved · the cover could not be downloaded, so it is not saved. Choose "
                    "it again when its source answers."
                )
            if not self._window._user_settings.embed_artwork and artwork_snapshot is not None:
                # 0.7.71 (part D): the cover choice is recorded, but Apply writes the tags only.
                return (
                    "Approved with selected artwork · Apply writes the tags only while artwork "
                    "embedding is off in Settings > Covers and art > Writing covers"
                )
            if artwork_snapshot is not None and shared_artwork_count:
                return (
                    "Approved with selected artwork · cover saved; proposed to "
                    f"{plural(shared_artwork_count, 'matching album track')}; ready to Apply"
                )
            return (
                (
                    "Saved your decision to keep the current tags."
                    if keep_selection and not include_selected_artwork
                    else "Approved with selected artwork · cover saved; ready to Apply; "
                    "current file unchanged"
                    if include_selected_artwork
                    else decisions.APPROVED_PENDING()
                )
                if single
                else (
                    decisions.APPROVED_SEVERAL(n=len(targets) - len(not_approved))
                    if len(targets) > len(not_approved)
                    else "Approved 0 proposals · current tags unchanged"
                )
                + (
                    f" · {plural(skipped_damaged, 'damaged source')} skipped for manual review"
                    if skipped_damaged
                    else ""
                )
                + (f" · {_left_out_status(not_approved)[0]}" if not_approved else "")
            )

        def show_decision() -> None:
            if continuation is not None and window._review_state_filter == "decide":
                # A fresh proposal owns the inspector now. Do not mark its fields approved
                # or restore the previous song's artwork on it.
                if not page.review_table.selectionModel().hasSelection():
                    queue.continue_after_decision(continuation)
                page.review_action_status.setText(decision_status())
                return
            if single:
                self._window.review_queue_controller.select_review_path(targets[0].path)
                # 0.8.33: once the selected row is shown (the desktop application reads it off
                # the GUI thread); a row the reviewer chose meanwhile is left as it is.
                self._window.review_selection_controller.after_selection_shown(finish_decision)
                return
            # Several approved: the proposal pane shows none of them (a read of the first
            # selected row is not shown).
            self._window.review_selection_controller.cancel_selection_read()
            finish_decision()

        def finish_decision() -> None:
            if single:
                if artwork_snapshot is not None:
                    self._window.artwork_lookup_controller.restore_artwork_selection(
                        artwork_snapshot, approved=True
                    )
            else:
                self._window.review_selection_controller.clear_review_selection()
            self._window.review_fields_controller.show_selected_approval_feedback()
            page.review_action_status.setText(decision_status())
            if (
                self._window._user_settings.embed_artwork
                and artwork_snapshot is not None
                and self._window.review_selection.artwork_payload is None
            ):
                QTimer.singleShot(
                    0,
                    lambda: self._window.artwork_lookup_controller.start_selected_artwork_fetch(
                        "bundle"
                    ),
                )

        def start_recording() -> bool:
            return self._run_approval(
                targets, record, finish, force_worker=via_server, on_failure=queued_failed
            )

        if queued_recorded is not None and self.busy():
            self._queued_records.append(start_recording)
            return True
        return start_recording()

    def _all_as_is(self, targets: tuple[ReviewDecisionTarget, ...]) -> bool:
        """Whether every selected track (damaged sources aside, which are skipped) waits in
        Review with a proposal that changes nothing: Approve then confirms them as they are."""

        rows = self._window.review_queue_controller.review_items_at(
            tuple(target.path for target in targets)
        )
        flags = self._window.review_queue_controller.review_item_flags
        kept = [
            target
            for target in targets
            if (row := rows.get(target.path)) is None or not row.damaged_source
        ]
        return bool(kept) and all(
            (item := rows.get(target.path)) is not None
            and item.decision_state == ReviewState.REQUIRED.value
            and not any(flags(item))
            for target in kept
        )

    def _drain_queued_approvals(self) -> None:
        while self._queued_records and not self.busy():
            self._queued_records.popleft()()

    def _refresh_as_is(
        self,
        confirmed: tuple[Path, ...],
        then: _CombinedApply | None,
        *,
        complete: bool = True,
        other_pending: tuple[Path, ...] = (),
        left_out: tuple[tuple[Path, str], ...] = (),
    ) -> None:
        """An as-is decision leaves Review. It never gives Apply permission to write."""
        window = self._window
        queue = window.review_queue_controller
        window.inventory_model.reload()
        if then is None or (not then.mixed and not other_pending):
            queue.reload_review_queue_and_continue(confirmed)
            return
        refreshed = confirmed + other_pending
        if (
            not complete
            or {str(path) for path in refreshed} != {row[1] for row in then.pending.rows}
            or window.review_selection_controller.selection_requests != then.selection_requests
            or not then.still_eligible(window)
        ):
            queue.reload_review_queue(changed_paths=refreshed, follow_saved_covers=False)
            return
        # Only the original rows with changes to write remain. The queue drops
        # this callback if the user moves on during its refresh.
        unchanged = {str(path) for path in confirmed}
        approved = replace(
            then.click, rows=frozenset(r for r in then.click.rows if r[1] not in unchanged)
        )

        def resume() -> None:
            if window.review_selection_controller.selection_requests != then.selection_requests:
                window.review_selection_controller.clear_review_selection()
                self._stop_combined_apply()
                return
            self._apply_approved_selection(approved, then.continuation, left_out, mixed=True)

        queue.reload_review_queue(
            changed_paths=refreshed,
            follow_saved_covers=False,
            defer_selection_render=True,
            restore_selection=False,
            then=resume,
        )

    def _approve_as_is(
        self, target: ReviewDecisionTarget, *, via_server: bool, then: _CombinedApply | None
    ) -> bool:
        """0.8.65: **Approve as is**. The proposal changes nothing, so the file is confirmed as
        it is (``application/approve_as_is``): History gets an approval equal to its tags, the
        row leaves Review as Up to date and research leaves the track alone until the file
        changes. Nothing is written for this row. 0.8.65
        verification: with the automation server holding writing, it records it
        (``review.approve_as_is``)."""

        queue = self._window.review_queue_controller
        if (then is None or not then.mixed) and self._window._pending_review_continuation is None:
            # The row leaves Review: the selection goes on to the next one, as after an Apply.
            queue.capture_review_continuation(replace_existing=True)

        def record() -> _ApprovalRecorded | WriteRefused:
            try:
                if via_server:
                    self._server_decision(
                        "review.approve_as_is",
                        {
                            "selections": [
                                {"path": str(target.path), "candidate_id": target.candidate_id}
                            ]
                        },
                    )
                else:
                    with self._window._session_factory.begin() as session:
                        if then is not None and then.mixed:
                            then.require_current_group(IdentificationReviewRepository(session))
                        approve_as_is(session, path=target.path, candidate_id=target.candidate_id)
            except ValueError as exc:
                return _ApprovalRecorded(None, None, safe_status_error(str(exc)))
            except Exception as exc:
                refusal = lease_refusal(exc)
                if refusal is None:
                    raise
                return WriteRefused(str(refusal), 0, 1)
            return _ApprovalRecorded(None, None)

        def finish(recorded: _ApprovalRecorded) -> None:
            if recorded.inline_error is not None:
                queue.clear_review_continuation()
                self._show_review_status(recorded.inline_error)
                return
            self._refresh_as_is((target.path,), then)
            self._show_review_status(
                "Approved as is · up to date; nothing was written. Research leaves it alone "
                "until the file changes."
            )

        return self._run_approval(
            (target,),
            record,
            finish,
            progress_label="Approving 1 track as it is",
            force_worker=via_server,
        )

    def _approve_several_as_is(
        self,
        targets: tuple[ReviewDecisionTarget, ...],
        *,
        via_server: bool,
        skipped_damaged: int,
        then: _CombinedApply | None,
    ) -> bool:
        """**Approve** on several waiting tracks whose
        proposals change nothing confirms each one as it is (``approve_as_is``), one transaction
        per track, off the GUI thread with the shared count, Pause, Continue and Cancel (between
        two tracks). Each track's row is read again first: one whose proposal changes something
        by then, or whose file changed since its scan, is left out and named. Nothing is
        written for these rows. 0.8.65 verification: with the
        automation server holding writing, it runs them (``review.approve_as_is``, a run with
        the same count, Pause, Continue and Cancel)."""

        queue = self._window.review_queue_controller
        factory = self._window._session_factory
        settings = self._window._user_settings
        roots = tuple(self._window._review_root_paths)
        relay = self._as_is_relay
        token = ScanCancellationToken()
        total = len(targets)
        if (then is None or not then.mixed) and self._window._pending_review_continuation is None:
            # The rows leave Review: the selection goes on to the next one, as after an Apply.
            queue.capture_review_continuation(replace_existing=True)

        def record_on_server() -> _ApprovalRecorded | WriteRefused:
            writer = self._window.writer_lease_controller.connect_tool_server()
            if writer is None:
                raise RuntimeError("The database writer changed. Review the decision again.")
            arguments = {
                "selections": [
                    {"path": str(target.path), "candidate_id": target.candidate_id}
                    for target in targets
                ]
            }

            def control() -> str | None:
                if token.is_cancelled():
                    return "cancel"
                return "pause" if token.is_pause_requested() else None

            resume_id: str | None = None
            while True:
                answer = writer.run_operation(
                    "review.approve_as_is",
                    arguments,
                    progress=lambda done, all_, _text: relay.report(done, all_),
                    control=control,
                    resume_id=resume_id,
                )
                paused = answer.get("desktop_paused_run_id")
                if not isinstance(paused, str) or not paused:
                    break
                # Paused here: Continue goes on with the tracks not decided yet; Cancel ends it.
                if token.checkpoint():
                    writer.cancel_paused_segment(
                        paused, {"segment": answer.get("desktop_paused_segment")}
                    )
                    break
                resume_id = paused
            confirmed = tuple(Path(str(path)) for path in answer.get("confirmed") or ())
            left_out = tuple(
                (Path(str(item.get("path"))), str(item.get("reason") or ""))
                for item in answer.get("left_out") or ()
                if isinstance(item, dict)
            )
            return _ApprovalRecorded(
                None,
                None,
                as_is=_AsIsOutcome(confirmed, left_out, bool(answer.get("cancelled"))),
            )

        def record() -> _ApprovalRecorded | WriteRefused:
            if via_server:
                return record_on_server()
            confirmed: list[Path] = []
            left_out: list[tuple[Path, str]] = []
            cancelled = False
            for done, target in enumerate(targets):
                if token.checkpoint():
                    cancelled = True
                    break
                try:
                    with factory.begin() as session:
                        approve_as_is_if_nothing_changes(
                            session,
                            path=target.path,
                            candidate_id=target.candidate_id,
                            settings=settings,
                            available_roots=roots,
                        )
                except ValueError as exc:
                    left_out.append((target.path, safe_status_error(str(exc))))
                except Exception as exc:
                    refusal = lease_refusal(exc)
                    if refusal is None:
                        raise
                    return WriteRefused(str(refusal), len(confirmed), total)
                else:
                    confirmed.append(target.path)
                relay.report(done + 1, total)
            return _ApprovalRecorded(
                None,
                None,
                as_is=_AsIsOutcome(tuple(confirmed), tuple(left_out), cancelled),
            )

        def finish(recorded: _ApprovalRecorded) -> None:
            outcome = recorded.as_is
            if outcome is None:
                return
            if not outcome.confirmed:
                queue.clear_review_continuation()
            self._refresh_as_is(
                outcome.confirmed,
                then,
                complete=not (outcome.cancelled or token.is_cancelled() or outcome.left_out),
            )
            text, details = _several_as_is_status(outcome, total, skipped_damaged)
            self._show_review_status(text)
            self._window.review_page.review_action_status.setToolTip(details)

        return self._run_approval(
            targets,
            record,
            finish,
            progress_label=f"Approving {_tracks(total)} as they are",
            as_is_token=token,
            force_worker=via_server,
        )

    def _count_as_is(self, done: int, total: int) -> None:
        """Tracks approved as they are so far: the shared count and Review's progress line."""

        if not self.busy():
            return
        self.approval_job.advance(done, total)
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None:
            line.set_progress(done, total)

    def _run_approval(
        self,
        targets: tuple[ReviewDecisionTarget, ...],
        record: Callable[[], _ApprovalRecorded | WriteRefused],
        finish: Callable[[_ApprovalRecorded], None],
        *,
        force_worker: bool = False,
        progress_label: str | None = None,
        progress_step: str = STEP_APPROVING,
        as_is_token: ScanCancellationToken | None = None,
        letter_job: bool = False,
        on_failure: Callable[[], None] | None = None,
    ) -> bool:
        """Record an approval: in ``approval_job`` in the desktop application (the progress line
        names it and the row waits), here in tests and embedders. ``as_is_token``: several
        tracks approved as they are, one at a time: the job counts them and offers Pause,
        Continue and Cancel through it."""

        if not (self._window._defer_startup_work or force_worker):
            try:
                recorded = record()
            except ValueError:
                self.refresh_stale_review_action()
                return False
            if isinstance(recorded, WriteRefused):
                self._show_refused(recorded)
                return False
            finish(recorded)
            return True
        job = self.approval_job
        job.thread = QThread(self._window)
        job.worker = FilePreflightWorker(record)
        job.started_at = time.monotonic()
        job.total = len(targets)
        self._approval_paths = frozenset(target.path.absolute() for target in targets)
        self._approval_finish = finish
        self._approval_failed = on_failure
        self._letter_job = letter_job
        if letter_job:
            job.label = words.LETTERS_TITLE()
            job.unit = "tracks"
            job.closing_status = words.LETTERS_WAIT()
            job.controls = JobControls(pause_note=NOTE_ONE_ITEM, stop_note=words.LETTERS_WAIT())
            job.begin(len(targets))
        elif as_is_token is not None:
            job.cancellation = as_is_token
            job.label = "Approving tracks as they are"
            job.unit = "tracks"
            job.controls = _AS_IS_CONTROLS
            job.begin(len(targets))
        job.worker.moveToThread(job.thread)
        job.worker.finished.connect(self._on_approval_recorded)
        job.worker.failed.connect(self._on_approval_failed)
        job.worker.finished.connect(job.worker.deleteLater)
        job.worker.failed.connect(job.worker.deleteLater)
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None:
            line.start(
                progress_label
                or (
                    "Approving 1 proposal"
                    if len(targets) == 1
                    else f"Approving {len(targets):,} proposals"
                ),
                progress_step,
            )
        self._window.review_selection_controller.update_review_editing()
        thread_lifetime.start_worker(job.thread, job.worker)
        return True

    def withdraw_on_server(
        self,
        target: ReviewDecisionTarget,
        approval_id: str,
        finished: Callable[[], None],
    ) -> None:
        lease = self._window.writer_lease_controller
        holder = lease.tool_server_holder()
        if holder is None or self.busy():
            self._show_review_status("The approval cannot be withdrawn right now.")
            return

        def record() -> _ApprovalRecorded:
            writer = lease.connect_tool_server(expected_holder=holder)
            if writer is None:
                raise ValueError("The database writer changed. Review the approval again.")
            result = writer.call(
                "review.unapprove", {"path": str(target.path), "approval_id": approval_id}
            )
            return _ApprovalRecorded(
                None,
                None,
                None
                if result.get("withdrawn") is True
                else ("The approval changed. Review the current proposal."),
            )

        def complete(result: _ApprovalRecorded) -> None:
            if result.inline_error is not None:
                self._window.review_queue_controller.reload_review_queue(
                    changed_paths=(target.path,)
                )
                self._show_review_status(result.inline_error)
                return
            finished()

        self._run_approval(
            (target,), record, complete, force_worker=True, progress_label="Undoing the decision"
        )

    def _release_approval_job(self) -> Callable[[_ApprovalRecorded], None] | None:
        job = self.approval_job
        thread = job.thread
        if thread is not None and thread_lifetime.release_worker(thread, job.worker):
            thread.deleteLater()
        job.thread = None
        job.worker = None
        if job.cancellation is not None or job.progress.started or self._letter_job:
            # Several tracks approved as they are: their count and controls end with the run,
            # whose outcome Review's status line says.
            job.cancellation = None
            job.label, job.unit, job.controls, job.closing_status = self._approval_defaults
            self._letter_job = False
            job.forget()
        self._approval_paths = frozenset()
        finish, self._approval_finish = self._approval_finish, None
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and not self._window.review_apply_controller.busy():
            line.finish()
        self._window.review_selection_controller.update_review_decision_actions()
        return finish

    @Slot(object)
    def _on_approval_recorded(self, result: object) -> None:
        failed, self._approval_failed = self._approval_failed, None
        finish = self._release_approval_job()
        if isinstance(result, WriteRefused):
            if failed:
                failed()
            self._show_refused(result)
        elif (
            finish is not None
            and isinstance(result, _ApprovalRecorded)
            and (not self._window._close_after_scan or result.queued)
        ):
            finish(result)
        self._finish_or_continue_approval_jobs()

    @Slot(str)
    def _on_approval_failed(self, message: str) -> None:
        failed, self._approval_failed = self._approval_failed, None
        self._release_approval_job()
        if failed:
            failed()
        self._window.review_queue_controller.clear_review_continuation()
        self.refresh_stale_review_action()
        self._window.review_page.review_action_status.setToolTip(safe_status_error(message))
        self._finish_or_continue_approval_jobs()

    def _finish_or_continue_approval_jobs(self) -> None:
        self._drain_queued_approvals()
        if self._window._close_after_scan and not self.busy():
            self._window._close_after_scan = False
            self._window.close()

    def _show_recorded_approval(
        self,
        targets: tuple[ReviewDecisionTarget, ...],
        *,
        refresh_models: bool,
        keep_selection: bool,
        show_decision: Callable[[], None],
        decision_status: Callable[[], str],
        approving: ReviewClick | None = None,
        saved_cover: bool = False,
    ) -> None:
        """Show a recorded approval: refresh the rows, or update the shown rows in place
        (``saved_cover``, 0.8.65: the approval saved its chosen cover)."""

        page = self._window.review_page
        if refresh_models:
            self._window.inventory_model.reload()
            if self._window._defer_startup_work:
                # 0.7.80: the decision is painted now; the refreshed rows, read in the
                # background, show it again (and select it) when they arrive.
                self._window.review_fields_controller.show_selected_approval_feedback()
                page.review_action_status.setText(decision_status())
            # 0.8.36: only the decided rows are read again (without holding Review long).
            self._window.review_queue_controller.reload_review_queue(
                then=show_decision, changed_paths=tuple(target.path for target in targets)
            )
            return

        def mark_approved(item: ReviewQueueItem) -> ReviewQueueItem:
            identity = (item.inventory_record_id, item.path, item.top_candidate_id)
            if approving is not None and identity not in approving.rows:
                return item
            return replace(
                item,
                review_state=ReviewState.APPROVED.value,
                candidate_status="selected",
                effective_change_state="no_changes"
                if keep_selection
                else item.effective_change_state,
                saved_cover=saved_cover,
                matching_proposal=False,
            )

        # 0.8.36: only the approved rows are replaced (with their index values).
        self._window.review_queue_controller.replace_loaded_rows(
            tuple(target.path for target in targets), mark_approved
        )
        # This decision persists even if the following write is cancelled. Publish the
        # patched index's totals without reloading or disturbing the clicked selection.
        self._window.review_queue_controller.update_review_apply_bar()
        # 0.7.80: a background read already running predates this approval; it is ignored
        # and read again (its rows would show these proposals as still pending).
        if (
            self._window._defer_startup_work
            and self._window.review_queue_controller._review_queue_runner.busy
        ):
            self._window.review_queue_controller._request_review_queue_read(supersede=True)
        show_decision()

    @Slot()
    def approve_and_apply_selected(self) -> None:
        """Approve pending rows, preserve the exact selection, then route one Apply."""

        page = self._window.review_page
        if self._window.review_selection_controller.decision_held():
            return
        targets = self.selected_review_targets()
        if not targets:
            page.review_action_status.setText("Select one or more proposals to approve and apply")
            return
        if len(targets) > 1:
            queue = self._window.review_queue_controller
            rows = queue.review_items_at(tuple(target.path for target in targets))
            warnings = [reasons[0] for row in rows.values() if (reasons := approval_warnings(row))]
            if warnings:
                queue.report_warnings(len(warnings), warnings[0])
                return
        again = SameClick(
            # 0.9.7 review: once this window writes, only on the rows that were clicked.
            self.approve_and_apply_selected,
            self.selected_review_targets,
            "Approve & Apply",
        )
        if self._window.writer_lease_controller.server_click("approve and apply", again):
            return
        if self._window.review_apply_controller.queue_review_action(targets, "approve_and_apply"):
            return
        if self._window._background_processing_conflicts(tuple(target.path for target in targets)):
            page.review_action_status.setText(
                "Approve & Apply paused · one selected track is still being processed; select "
                "another row or retry after the active file completes"
            )
            return
        if self._window.writer_lease_controller.tool_server_connected():
            self._approve_and_apply_on_server(targets)
            return
        if self._refused(
            "Not approved or applied",
            "approve and apply",
            retry=again,
        ):
            return
        if (
            self._window._cover_art_thread is not None
            and self._window._cover_art_operation == "discovery"
            and self._window._cover_art_cancellation is not None
        ):
            # Freeze the best validated artwork available at the click boundary and cancel the
            # remaining provider work. Waiting for the full bounded search made a local Apply
            # inherit tens of seconds of unrelated network latency.
            self._window._queued_approve_and_apply_after_artwork_discovery = targets
            self._window._cover_art_cancel_reason = "apply"
            self._window._cover_art_cancellation.request_cancel()
            self._window.review_fields_controller.show_selected_approval_feedback()
            page.approve_and_apply_button.setText("Approve && Apply - Starting")
            page.approve_and_apply_button.setEnabled(False)
            page.review_action_status.setText(
                "Approve & Apply accepted. The best artwork found so far will be included."
            )
            page.cover_art_search_progress.set_detail(
                "Stopping the remaining artwork providers now. The best validated result already "
                "shown will be included."
            )
            return
        selected_paths = tuple(target.path for target in targets)
        # 0.8.36: the selected rows from the queue index (each row of the queue was walked
        # twice, a Path made per row: 6.2 s for one proposal at 200,000 rows).
        selected_rows = self._window.review_queue_controller.review_items_at(selected_paths)
        damaged_selected = sum(item.damaged_source for item in selected_rows.values())
        if len(targets) > 1 and damaged_selected:
            # 0.7.40: a damaged source is approved and applied only on its own.
            page.review_action_status.setText(
                f"Approve & Apply stopped · {plural(damaged_selected, 'selected track')} "
                + (
                    "is a damaged source; deselect it or handle it on its own"
                    if damaged_selected == 1
                    else "are damaged sources; deselect them or handle each one on its own"
                )
                + " · no file changed"
            )
            return
        selection = self._window.review_selection_controller
        click = selection.selection_click()
        if click is None or len(click.rows) != len(selected_paths):
            self._stop_combined_apply()
            return
        # A cancelled read drops its callbacks. Don't publish the next song until the
        # write is dispatched, or an unrelated later Apply can inherit this selection.
        continuation = self._window.review_queue_controller.make_review_continuation()
        state_by_path = {path: item.decision_state for path, item in selected_rows.items()}
        pending_paths = tuple(
            path for path in selected_paths if state_by_path.get(path) == ReviewState.REQUIRED.value
        )
        if any(
            state_by_path.get(path) not in {ReviewState.REQUIRED.value, ReviewState.APPROVED.value}
            for path in selected_paths
        ):
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText(
                "Approve & Apply requires pending or approved proposals · no file changed"
            )
            return
        # Paint the accepted decision before any durable approval/cohort work begins. Exact album
        # cohort discovery is bounded below, but a network-backed database or busy writer can
        # still take time; the click must never appear to have been ignored meanwhile.
        self._window.review_fields_controller.show_selected_approval_feedback()
        page.review_action_status.setText("Approve & Apply accepted.")
        page.review_action_status.repaint()
        for proposed_value in (
            page.review_path_value,
            page.proposed_title_value,
            page.proposed_artist_value,
            page.proposed_album_value,
            page.proposed_date_value,
            page.proposed_genre_value,
            page.proposed_composer_value,
            page.proposed_producer_value,
            page.proposed_publisher_value,
            page.target_path_preview_value,
            page.proposed_cover_art_preview,
        ):
            proposed_value.repaint()
        if pending_paths:
            pending = click
            if pending_paths != selected_paths:
                wanted = {str(path) for path in pending_paths}
                pending = replace(click, rows=frozenset(r for r in click.rows if r[1] in wanted))
                if not self._window.review_queue_controller.select_review_paths(pending_paths):
                    self._stop_combined_apply()
                    return

            # 0.8.20: the approval is recorded in a job (desktop application); Apply follows
            # once it has been recorded and shown.
            def approve_then_apply(combined: _CombinedApply) -> None:
                if self._window._close_committed or self._window._close_after_scan:
                    return
                if not combined.still_eligible(self._window) or selection.decision_held():
                    self._stop_combined_apply()
                    return
                if not self.approve_selected_candidates(
                    refresh_models=False,
                    then=combined,
                ):
                    self._window.review_queue_controller.clear_review_continuation()

            # 0.8.33: the approval takes the shown candidate: once the selection is shown.
            # Reselecting one pending row can start a separate album-dependent folder read.
            def proposal_shown() -> None:
                # A group read requests all its rows after reading the first. Start
                # watching navigation only once that internal reselection has finished.
                combined = _CombinedApply(
                    click, pending, continuation, selection.selection_requests
                )
                if len(pending_paths) == 1:
                    self._window.review_fields_controller.after_folder_shown(
                        lambda: approve_then_apply(combined)
                    )
                else:
                    approve_then_apply(combined)

            selection.after_selection_shown(proposal_shown)
            return
        self._apply_approved_selection(click, continuation)

    def _stop_combined_apply(self) -> None:
        self._window.review_queue_controller.clear_review_continuation()
        self._window.review_page.review_action_status.setText(LIBRARY_EDIT_SELECTION())

    def _apply_approved_selection(
        self,
        click: ReviewClick,
        continuation: ReviewQueueContinuation | None,
        left_out: tuple[tuple[Path, str], ...] = (),
        *,
        mixed: bool = False,
    ) -> None:
        """Approve & Apply's second half: the approved selection, exactly, goes to Apply.

        0.9.10: without the tracks the approval left out; Apply's question names them."""

        if self._window._close_committed or self._window._close_after_scan:
            return
        page = self._window.review_page
        queue = self._window.review_queue_controller
        selection = self._window.review_selection_controller
        if left_out:
            skipped = {str(path) for path, _why in left_out}
            click = replace(click, rows=frozenset(r for r in click.rows if r[1] not in skipped))
            if not click.rows:
                queue.clear_review_continuation()
                return
        said = page.review_action_status.text()
        # Only an explicit exclusion or a mixed pending/approved group needs reselection.
        # The approval callback already checked the pending selection before updating it.
        if mixed or left_out:
            paths = tuple(Path(path) for _, path, _ in click.rows)
            if not queue.select_review_paths(paths):
                self._stop_combined_apply()
                return
        if not click.still_shown(selection.selection_click()):
            self._stop_combined_apply()
            return

        def start() -> None:
            if (
                self._window._close_committed
                or self._window._close_after_scan
                or getattr(self._window, "_components_shut_down", False)
            ):
                return
            spans = selection.selection_spans()
            if (
                not click.still_shown(selection.selection_click())
                or not selection.shows_selection(spans)
                or any(
                    (item := queue.review_item_at_row(row)).review_state
                    != ReviewState.APPROVED.value
                    or (mixed and (item.damaged_source or approval_warnings(item)))
                    for row in spans.rows()
                )
            ):
                self._stop_combined_apply()
                return
            self._window._pending_review_continuation = continuation
            apply = self._window.review_apply_controller
            if left_out:
                page.review_action_status.setText(said)
                apply.apply_review_selection(not_approved=left_out)
            else:
                apply.apply_review_selection()

        # A normal group approval clears the inspector without changing the highlighted
        # rows. Read them again for this continuation only; never bypass the shown check.
        if not selection.selection_pending and not selection.shows_selection(
            selection.selection_spans()
        ):
            selection.on_review_selection_changed()
        selection.after_selection_shown(lambda: QTimer.singleShot(0, start))

    @Slot()
    def keep_selected_unresolved(self) -> None:
        """Reject candidates while preserving current tags and a reason."""
        if self._window.review_selection_controller.decision_held():
            return
        targets = self.selected_review_targets()
        if not targets:
            return
        via_server = self._window.writer_lease_controller.tool_server_connected()
        if self._refused(
            "Not kept as is",
            "decide",
            via_server=via_server,
            retry=SameClick(
                self.keep_selected_unresolved, self.selected_review_targets, "Keep as is"
            ),
        ):
            return
        reason = "User chose to keep this recording unresolved; current tags retained."
        if via_server:
            if len(targets) != 1:
                self._show_review_status(
                    "Select one proposal. " + server_read_only_reason("keep several as is together")
                )
                return
            if self.busy() or self._window.review_apply_controller.busy():
                # 0.8.65 (no silent refusals): before, the click did nothing.
                self._show_review_status(self._review_job_reason())
                return

            def record() -> _ApprovalRecorded:
                target = targets[0]
                self._server_decision(
                    "review.reject",
                    {
                        "path": str(target.path),
                        "candidate_id": target.candidate_id,
                        "reason": reason,
                    },
                )
                return _ApprovalRecorded(None, None)

            self._run_approval(
                targets, record, lambda _saved: self._show_kept_unresolved(1), force_worker=True
            )
            return
        kept = 0
        try:
            for start in range(0, len(targets), 500):
                batch = targets[start : start + 500]
                with self._window._session_factory.begin() as session:
                    IdentificationReviewRepository(session).keep_unresolved_candidates(
                        batch,
                        reason=reason,
                    )
                kept += len(batch)
        except ValueError:
            self.refresh_stale_review_action()
            return
        except Exception as exc:
            refusal = lease_refusal(exc)
            if refusal is None:
                raise
            self._show_refused(WriteRefused(str(refusal), kept, len(targets)), verb="decide")
            return
        self._show_kept_unresolved(len(targets))

    def _show_kept_unresolved(self, count: int) -> None:
        self._window.inventory_model.reload()
        if self._window._defer_startup_work:
            # 0.7.80: the inspector is cleared now, and again once the refreshed rows (read in
            # the background) are shown.
            self._window.review_selection_controller.clear_review_selection()
        self._window.review_queue_controller.reload_review_queue(
            then=self._window.review_selection_controller.clear_review_selection
        )
        self._window.review_page.review_action_status.setText(
            "Unresolved · current tags retained"
            if count == 1
            else f"Kept {count} unresolved · current tags retained"
        )

    @Slot()
    def review_letters(self) -> None:
        """Use Review's job and write guards without recording an approval."""
        from beatneat.automation.tag_editor import LetterRepairChanged
        from beatneat.ui.review_letters import (
            LetterChoices,
            LetterDialog,
            letter_problem,
            selected_songs,
        )

        window = self._window
        songs = selected_songs(window)
        if not songs:
            self._show_review_status(words.LETTERS_STALE())
            return
        paths = tuple(Path(song.path) for song in songs)
        targets = tuple(ReviewDecisionTarget(Path(song.path), song.candidate_id) for song in songs)
        previous: LetterChoices | None = None
        changed = ""

        def available(*, ask: bool) -> bool:
            if selected_songs(window) != songs:
                self._show_review_status(words.LETTERS_STALE())
                return False
            if reason := window.reviewer_decisions_controller.cover_only_write_blocker(paths):
                self._show_review_status(reason)
                return False
            return not self._refused(
                words.LETTERS_CANCEL(),
                words.LETTERS_TITLE(),
                via_server=window.writer_lease_controller.tool_server_connected(),
                ask=ask,
            )

        if not available(ask=True):  # the click
            return
        try:
            service = window.tools_wiring._tool_workflow_service()
        except RuntimeError as exc:
            self._show_review_status(safe_status_error(str(exc)))
            return

        def invoke(operation: str, args: dict[str, Any]) -> _ApprovalRecorded:
            try:
                controls = _LetterProgress(
                    lambda done, total, _text: self._as_is_relay.report(done, total)
                )
                return _ApprovalRecorded(
                    None, None, letters=service.invoke(operation, args, controls=controls)
                )
            except LetterRepairChanged as exc:
                for song in songs:
                    if song.inventory_id == exc.inventory_id:
                        return _ApprovalRecorded(None, None, changed_song=song.path)
                return _ApprovalRecorded(None, None, inline_error=words.LETTERS_STALE())
            except (ValueError, RuntimeError) as exc:
                return _ApprovalRecorded(None, None, inline_error=safe_status_error(str(exc)))

        def written(result: _ApprovalRecorded) -> None:
            nonlocal changed
            if result.changed_song:
                changed = result.changed_song
                # Wait for the specific refusal. A held song may still be unchanged.
                if available(ask=False):
                    preview_songs()
                return
            if result.inline_error:
                self._show_review_status(result.inline_error)
                return
            window.library_page._after_tag_write(paths)
            self._show_review_status(words.LETTERS_DONE())

        def review(result: _ApprovalRecorded) -> None:
            nonlocal previous
            if not available(ask=False):
                return
            preview = result.letters
            if not preview:
                self._show_review_status(result.inline_error or words.LETTERS_STALE())
                return
            if preview.get("navidrome_wait_note"):
                self._show_review_status(preview["navidrome_wait_note"])
                return
            if preview.get("status") != "ready":
                rows = preview.get("refusals") or []
                if changed:
                    rows = [
                        row
                        for row in (*rows, *preview.get("unchanged", ()))
                        if row["path"] == changed
                    ] or rows
                self._show_review_status(letter_problem(rows[0]) if rows else words.LETTERS_EMPTY())
                return
            dialog = LetterDialog(preview, window, previous=previous, changed=changed)
            confirmed = accepted(dialog)
            checked = dialog.selected_rows()
            previous = dialog.choices()
            dialog.deleteLater()
            if not confirmed or not checked:
                self._show_review_status(words.LETTERS_CANCEL())
                return
            if not available(ask=True):  # the dialog's confirm is a click
                return
            args = {"confirmation_id": preview["confirmation_id"], "selected_rows": list(checked)}
            self._run_approval(
                targets,
                lambda: invoke("review.letters.execute", args),
                written,
                force_worker=True,
                progress_label=words.LETTERS_TITLE(),
                progress_step=words.LETTERS_WRITE(),
                letter_job=True,
            )

        def preview_songs() -> None:
            args = {"songs": [song.model_dump(mode="json") for song in songs]}
            self._run_approval(
                targets,
                lambda: invoke("review.letters.preview", args),
                review,
                force_worker=True,
                progress_label=words.LETTERS_TITLE(),
                progress_step=words.LETTERS_CHECK(),
                letter_job=True,
            )

        preview_songs()

    def approve_selected_values(self) -> None:
        """Open the in-place editor on the current, single Review proposal."""

        page = self._window.review_page
        if self._window.review_selection_controller.decision_held():
            return
        if self.busy():
            # 0.8.65 (no silent refusals): before, the click did nothing.
            page.review_action_status.setText(self._review_job_reason())
            return
        editor = page.review_inline_values
        if editor.target is not None:
            editor.note.setFocus()
            return
        selected = page.review_table.selectionModel().selectedRows()
        candidate_id = self._window.review_selection.candidate_id
        if len(selected) != 1 or candidate_id is None:
            page.review_action_status.setText("Select one proposal to edit its values.")
            return
        candidate = next(
            (
                value
                for value in self._window.review_selection.candidates
                if value.id == candidate_id
            ),
            None,
        )
        if candidate is None:
            self.refresh_stale_review_action()
            return
        item = self._window.review_queue_controller.review_item_at_row(selected[0].row())
        target = ReviewDecisionTarget(Path(item.path), candidate_id)
        if self._window._background_processing_conflicts((target.path,)):
            page.review_action_status.setText("This track is still being processed.")
            return
        via_server = self._window.writer_lease_controller.tool_server_connected()
        if self._refused(
            "Values not approved",
            "approve",
            via_server=via_server,
            retry=SameClick(
                self.approve_selected_values, self.selected_review_targets, "Approve values"
            ),
        ):
            return
        fields = self._window.review_fields_controller
        title, artist, album, album_artist, date = fields.effective_review_values(item, candidate)
        genre, composer, producer, publisher = fields.effective_supplemental_values(item, candidate)
        track, track_total, disc, disc_total = fields.effective_positions(item, candidate, album)

        def position(number: int | None, total: int | None) -> str | None:
            if number is None:
                return None
            return str(number) if total is None else f"{number} of {total}"

        editor.begin(
            target,
            {
                "title": title,
                "artist": artist,
                "album": album,
                "album_artist": album_artist,
                "date": date,
                "genre": genre,
                "composer": composer,
                "producer": producer,
                "publisher": publisher,
                "track": position(track, track_total),
                "disc": position(disc, disc_total),
            },
            positions_editable=self._window._user_settings.album_change_track_numbers != "keep",
            cleared_fields=proposal_clears(item, candidate),
            hide=(page.proposed_genre_chips, page.review_genre_choice_note),
        )
        page.show_tag_rows()

    @Slot()
    def cancel_inline_values(self) -> None:
        page = self._window.review_page
        page.review_inline_values.close()
        page.show_tag_rows()
        page.approve_button.setFocus()
        self._window.review_selection_controller.update_review_decision_actions()
        self._window.review_selection_controller.update_review_operator_guidance()

    def _approve_inline_values(self) -> None:
        page = self._window.review_page
        editor = page.review_inline_values
        target = editor.target
        if target is None:
            return
        # 0.8.65 (no silent refusals): before, Approve here did nothing while a value or the
        # note was missing, or while another decision was being recorded.
        if self.busy():
            page.review_action_status.setText(self._review_job_reason())
            return
        if not editor.ready():
            page.review_action_status.setText(VALUES_NOT_READY)
            return
        if self.selected_review_targets() != (target,):
            self.cancel_inline_values()
            self.refresh_stale_review_action()
            return
        if self._window._background_processing_conflicts((target.path,)):
            page.review_action_status.setText("This track is still being processed.")
            return
        via_server = self._window.writer_lease_controller.tool_server_connected()
        if self._refused(
            "Values not approved",
            "approve",
            via_server=via_server,
            retry=SameClick(
                self._approve_inline_values, self.selected_review_targets, "Approve values"
            ),
        ):
            return
        try:
            values = editor.values()
        except ValueError as exc:
            self._show_review_status(str(exc))
            return
        lock_filename = page.lock_filename_field_checkbox.isChecked()
        kept_release_fields = self._window.review_fields_controller.kept_release_fields()

        def record() -> _ApprovalRecorded | WriteRefused:
            if via_server:
                self._server_decision(
                    "review.approve_values",
                    {
                        "path": str(target.path),
                        "evidence_note": values.note,
                        **values.text,
                        **values.numbers,
                        "lock_filename": lock_filename,
                        "lock_album_artist": "album_artist" in kept_release_fields,
                        "lock_track": "track" in kept_release_fields,
                        "lock_disc": "disc" in kept_release_fields,
                        "release_candidate_id": target.candidate_id,
                        "bind_proposal": True,
                        "clear": sorted(values.clear),
                    },
                )
                return _ApprovalRecorded(None, None)
            try:
                self._window._automation_service_for_window().approve_values(
                    target.path,
                    evidence_note=values.note,
                    title=values.text.get("title"),
                    artist=values.text.get("artist"),
                    album=values.text.get("album"),
                    album_artist=values.text.get("album_artist"),
                    date=values.text.get("date"),
                    genre=values.text.get("genre"),
                    composer=values.text.get("composer"),
                    producer=values.text.get("producer"),
                    publisher=values.text.get("publisher"),
                    track_number=values.numbers.get("track_number"),
                    track_total=values.numbers.get("track_total"),
                    disc_number=values.numbers.get("disc_number"),
                    disc_total=values.numbers.get("disc_total"),
                    lock_filename=lock_filename,
                    lock_album_artist="album_artist" in kept_release_fields,
                    lock_track="track" in kept_release_fields,
                    lock_disc="disc" in kept_release_fields,
                    release_candidate_id=target.candidate_id,
                    bind_proposal=True,
                    clear=values.clear,
                )
            except Exception as exc:
                refusal = lease_refusal(exc)
                if refusal is not None:
                    return WriteRefused(str(refusal), 0, 1)
                if not isinstance(exc, (OSError, ValueError)):
                    raise
                return _ApprovalRecorded(None, None, safe_status_error(str(exc)))
            return _ApprovalRecorded(None, None)

        def finish(result: _ApprovalRecorded) -> None:
            if result.inline_error is not None:
                self._show_review_status(result.inline_error)
                return
            editor.close()
            self._window.inventory_model.reload()

            def select_edited_path() -> None:
                if self._window.review_selection.review_path == target.path:
                    self._window.review_queue_controller.select_review_path(target.path)

            self._window.review_queue_controller.reload_review_queue(
                then=select_edited_path,
                changed_paths=(target.path,),
            )
            self._show_review_status("Your values were approved and are ready to apply.")

        self._run_approval((target,), record, finish, force_worker=via_server)

    def selected_review_targets(self) -> tuple[ReviewDecisionTarget, ...]:
        # 0.8.62: the same rows, read from the selection's ranges.
        selected_rows = selected_table_rows(self._window.review_page.review_table.selectionModel())
        explicit_candidate_id = (
            self._window.review_selection.candidate_id if len(selected_rows) == 1 else None
        )
        return tuple(
            ReviewDecisionTarget(
                path=Path(self._window.review_queue_controller.review_item_at_row(row).path),
                candidate_id=(
                    explicit_candidate_id
                    or self._window.review_queue_controller.review_item_at_row(row).top_candidate_id
                ),
            )
            for row in selected_rows
            if 0 <= row < len(self._window._review_items)
        )

    def refresh_stale_review_action(self) -> None:
        self._window.inventory_model.reload()
        if self._window._defer_startup_work:
            self._window.review_selection_controller.clear_review_selection()
        self._window.review_queue_controller.reload_review_queue(
            then=self._window.review_selection_controller.clear_review_selection
        )
        self._window.review_page.review_action_status.setText(
            "Review changed · refreshed current state"
        )
