"""What the selected Review proposal shows, and which of Review's actions it allows.

``ReviewSelectionController`` follows the Review table's selection
(``on_review_selection_changed``): it shows the selected proposal (``show_review_candidate``: its
header, candidates, current tags, comparison, links, damage banner and reviewer decisions) or
clears it (``clear_review_selection``), and keeps Approve, Keep as is, Skip, the write buttons and
More in step with it (``update_review_decision_actions``, ``update_file_write_actions``, the
operator guidance). It runs the selection's research actions: the album cohort's evidence,
research of the group, rechecks of the original album and of filename conflicts, Deep Research
of the proposal; and it opens the proposal's prevalidated links after a click.

The selection itself is the shared ``window.review_selection`` (``ui/review_selection_state.py``:
the proposal's path, candidate, candidates, current tags and the cover choice), which the cover
lookup, the writes and the approvals read too. Nothing here writes a file.

0.8.33 (part RA): in the desktop application everything the proposal pane needs from the
database and the file (``review_selection_reads``) is read off the GUI thread; the table's
selection moves at once and the pane follows when the read arrives. Only the newest selection's
read is shown (a generation drops the others, and at most one read waits behind the running
one). Until it is shown, the decisions and Apply that act on the shown candidate wait
(``selection_pending``), and an action started meanwhile runs once it is
(``after_selection_shown``). Tests and embedders read on the GUI thread, as before.

0.8.62: a selection of any size costs the same few milliseconds. The selection is read as its
ranges (``SelectedSpans``), never as a model index per row; what the decisions ask of every
selected row (its state, a damaged source, a recheck) is counted over the ranges from the queue
index's per-row facts (``selection_facts``, ``ui/review_selection_facts.py``); and the busy and
in-use checks look the few busy tracks up instead of making a ``Path`` per selected row.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from PySide6.QtCore import QItemSelection, QModelIndex, Qt, QUrl, Slot
from PySide6.QtGui import QAction, QDesktopServices, QImage, QStandardItem
from PySide6.QtWidgets import QPushButton

from beatneat.application.ai_evidence import TrackAiEvidence, why_sources
from beatneat.application.cohort_service import (
    AlbumCohortAnalysis,
    AlbumCohortScope,
    CollectionCohortService,
)
from beatneat.application.evidence_confidence import confidence_threshold_of
from beatneat.application.home_overview import plural
from beatneat.application.marker_names import plain_summary
from beatneat.application.proposal_quality import ready_filename_conflicts
from beatneat.application.release_corroboration import has_musicbrainz_release
from beatneat.application.review_rows import (
    FACT_ALBUM_RECHECK,
    FACT_APPROVED,
    FACT_APPROVED_PENDING,
    FACT_DAMAGED,
    FACT_IDENTITY_RECHECK,
    FACT_REQUIRED,
    filename_artist_alias_guidance,
    filename_disagreement_guidance,
    review_item_approved_not_written,
)
from beatneat.application.review_warnings import approval_warnings
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionRecord,
    ReviewDecisionTarget,
)
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.external_links import build_review_links
from beatneat.domain.identification import (
    DUPLICATE_COPIES_PROVIDER,
    CandidateRecord,
    ReviewQueueItem,
    carries_exact_values,
)
from beatneat.domain.musicbrainz_recheck import RECHECK_REASON
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.plugin_provider import PLUGIN_REVIEW_REASON, badge_of
from beatneat.domain.why import WhyDocument, WhyReviewReason, WhySource
from beatneat.messages import display_date, display_number, viewing_draft
from beatneat.providers.lastfm_top_tags import lastfm_tags_attribution_ready
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as review_text
from beatneat.ui import write_questions
from beatneat.ui.action_availability import set_action_blocker, waits_for
from beatneat.ui.action_icons import action_icon
from beatneat.ui.desktop_writer import review_status_words
from beatneat.ui.join_status import display_cue
from beatneat.ui.messages_pages import LIBRARY_EDIT_SELECTION
from beatneat.ui.page_parts import show_part
from beatneat.ui.recognition_evidence import AUDD_EVIDENCE_LABEL, recognition_evidence_text
from beatneat.ui.review_bulk import SUMMARY_DETAIL_LIMIT, summarise_selection
from beatneat.ui.review_confidence import review_confidence, title_check, warning_text
from beatneat.ui.review_gemini import ReviewGeminiController
from beatneat.ui.review_items import (
    REVIEW_REFRESH_HOLD_TEXT,
    SKIP_APPROVED_TOOLTIP,
    SKIP_TOOLTIP,
    applied_summary,
    candidate_choice_presentations,
    review_damage_lines,
    review_item_requires_album_recheck,
    review_item_requires_identity_recheck,
)
from beatneat.ui.review_keys import with_key
from beatneat.ui.review_proposal_rows import queue_path_at
from beatneat.ui.review_queue_controller import review_apply_hint
from beatneat.ui.review_records import ReviewRowIdentity, ReviewSelectionLoad
from beatneat.ui.review_selection_facts import ReviewViewFacts, SelectedSpans
from beatneat.ui.review_selection_reads import current_tags_or_row, read_review_selection
from beatneat.ui.review_why_panel import ReviewWhyPanel, WhyShown, review_why_extras
from beatneat.ui.review_wikidata import ReviewWikidataController
from beatneat.ui.rule_names import display_evidence, plain_rule_text
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_widgets import selection_spans
from beatneat.ui.why_evidence import display_edition, drawer_versions, evidence_labels
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_text import (
    format_duration_mentions,
    safe_status_error,
)
from beatneat.ui.write_access_question import SameClick

if TYPE_CHECKING:
    from beatneat.db.recognition_repository import RecognitionEvidence
    from beatneat.ui.main_window import MainWindow

type _SelectionWork = Callable[[Progress], ReviewSelectionLoad]
type _QueueRecheck = Literal["original albums", "filename-conflicting proposals"]


@dataclass(frozen=True, slots=True)
class ReviewClick:
    rows: frozenset[ReviewRowIdentity]
    alternative: str | None
    draft: tuple[ReviewDecisionTarget, tuple[str, ...], str] | None
    choices: tuple[object, ...] | None

    def still_shown(self, current: ReviewClick | None) -> bool:
        if current is None:
            return False
        # A newly picked alternative may not have had controls yet. Never inherit
        # choices from the old candidate in that case.
        if self.choices is None:
            current = replace(current, choices=None)
        return self == current


def _row_identity(item: ReviewQueueItem) -> ReviewRowIdentity:
    return item.inventory_record_id, item.path, item.top_candidate_id


SELECTION_READ_FAILED_TEXT = "The proposal could not be read · select it again"
# 0.8.65: what a window connected to the automation server says beside its decisions: the
# server records them for one song at a time, and Approve as is for several.
_SERVER_RECORDS = "The background server records your decision."
_SERVER_RECORDS_ONE = (
    "The background server records decisions for one song at a time. Take over writing to decide "
    "several together."
)
# 0.8.62: up to this many selected rows a busy or in-use check makes each row's path (as Bulk
# Apply's 256 rows); a larger selection looks the busy tracks up in the queue index instead.
_DIRECT_PATH_CHECK_ROWS = 256


def _written_proposal_hint(item: ReviewQueueItem) -> str:
    """Undo restores the file, but the original approval has already been used."""

    if item.candidate_status != "applied":
        return ""
    if not item.apply_undone:
        return "Applied"
    stamp = (
        review_text.UNDONE_AT(time=item.undone_at.astimezone().strftime("%H:%M"))
        if item.undone_at
        else review_text.UNDONE_ROW()
    )
    return f"{stamp} · {review_text.UNDO_AGAIN()}"


_ACOUSTID = "contribute to AcoustID"


class ReviewSelectionController(WindowController):
    """Shows the selected Review proposal and keeps Review's actions in step with it."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.33 (part RA): the selection's background reads (see the module).
        self._selection_runner = TaskRunner(window)
        self._selection_runner.succeeded.connect(self._on_selection_loaded)
        self._selection_runner.failed.connect(self._on_selection_load_failed)
        self._album_read = TaskRunner(window)
        self._album_read.succeeded.connect(self._show_album_analysis)
        self._album_read.failed.connect(self._album_read_failed)
        self._queue_recheck = TaskRunner(window)
        self._queue_recheck.progress.connect(self._show_queue_recheck_progress)
        self._queue_recheck.succeeded.connect(self._start_queue_recheck)
        self._queue_recheck.failed.connect(self._queue_recheck_failed)
        # The decisions' own tooltips, as Review's page made them.
        self._decision_help: tuple[str, ...] | None = None
        self._selection_generation = 0
        self._selection_running = 0
        self._selection_waiting: tuple[int, _SelectionWork] | None = None
        self._cover_only_path: Path | None = None
        self._selection_loading = False
        self._after_shown: list[tuple[ReviewClick, Callable[[], object]]] = []
        self._rendering_load: ReviewSelectionLoad | None = None
        # 0.8.64: Review's status line (its ``revision``) when the first selection read not
        # shown yet was asked for. Showing it empties the line only if nothing was said since:
        # a refusal shown after a refresh's rows outlives the selection they bring. Noted for
        # one row (``_status_revision_path``): reading that row again keeps it, picking another
        # row notes the line afresh (T1017: the second row's refusal stayed under the third).
        # It is kept after the row is shown too (T1017b): Review reading the shown row again on
        # its own (a reload) noted the line with the row's refusal on it, and emptied it.
        self._status_revision: int | None = None
        self._status_revision_path: str | None = None
        # The read ``show_review_candidate`` shows next (the selection's, or a candidate's).
        self._candidate_load: ReviewSelectionLoad | None = None
        # The approval the shown candidate was drawn with (its row, its candidate id), for the
        # decision buttons' comparison in the desktop application.
        self._shown_approval: tuple[ReviewQueueItem, str, ReviewDecisionRecord | None] | None = None
        # Each selection change counts (Apply's continuation renders a row nobody rendered).
        self.selection_requests = 0
        # 0.8.62: the shown rows' facts in display order, for one queue index and one order of
        # its rows (``selection_facts``): (index, rows, presentation revision, facts).
        self._view_facts: tuple[object, object, int, ReviewViewFacts] | None = None
        # The last selection read as spans (``selection_spans``): rows, revision, ranges, spans.
        self._spans_memo: tuple[object, int, QItemSelection, SelectedSpans] | None = None
        # The last answer of ``several_as_is_count``: index, rows, revision, spans, count.
        self._as_is_memo: tuple[object, object, int, SelectedSpans, int] | None = None
        self._gemini: ReviewGeminiController | None = None
        self._wikidata: ReviewWikidataController | None = None

    def attach_review_research(self, panel: ReviewWhyPanel) -> None:
        self._gemini = ReviewGeminiController(self._window, panel)
        self._wikidata = ReviewWikidataController(self._window, panel)

    def shutdown(self) -> None:
        """The window is closing: a selection read still running is shown nowhere."""

        self._selection_runner.discard()
        self._album_read.close()
        self._window.review_page.albums.shutdown()
        self._queue_recheck.close()
        self._selection_waiting = None
        self._after_shown.clear()
        if self._gemini is not None:
            self._gemini.shutdown()
        if self._wikidata is not None:
            self._wikidata.set_selection(None)

    @property
    def selection_pending(self) -> bool:
        """Whether the selected row's proposal is still being read (0.8.33)."""

        return self._selection_loading

    def _alternative(self, item: ReviewQueueItem, spans: SelectedSpans) -> str | None:
        """Only a choice from this row's own list can override its proposal."""
        shown = self._shown_approval
        picker = self._window.review_page.review_candidate_combo
        if spans.count != 1 or picker.currentIndex() <= 0 or shown is None:
            return None
        candidates = self._window.review_selection.candidates
        if (
            _row_identity(shown[0]) == _row_identity(item)
            and candidates
            and candidates[0].id == item.top_candidate_id
        ):
            return next((c.id for c in candidates if c.id == picker.currentData()), None)
        return None

    def shows_selection(self, spans: SelectedSpans) -> bool:
        """The inspector must show the selected row or its explicit alternative."""
        if self._selection_loading or spans.first is None:
            return False
        item = self._window.review_queue_controller.review_item_at_row(spans.first)
        choice = self._alternative(item, spans) or item.top_candidate_id
        page = self._window.review_page
        state = self._window.review_selection
        shown = self._shown_approval
        target = page.review_inline_values.target
        return bool(
            shown is not None
            and _row_identity(shown[0]) == _row_identity(item)
            and state.candidates
            and state.candidates[0].id == item.top_candidate_id
            and state.review_path == Path(item.path)
            and shown[1]
            == state.candidate_id
            == page.review_candidate_combo.currentData()
            == choice
            and (
                target is None
                or (
                    spans.count == 1
                    and target.path == state.review_path
                    and target.candidate_id == choice
                )
            )
        )

    def decision_held(self) -> bool:
        """Check again at dispatch. A row patch need not emit a selection signal."""
        if self._window.review_queue_controller.review_refresh_holds():
            return True
        spans = self.selection_spans()
        if spans and not self.shows_selection(spans):
            if not self._selection_loading:
                self._stale_proposal()
            return True
        return False

    def _shown_choices(self) -> tuple[object, ...]:
        page = self._window.review_page
        state = self._window.review_selection
        art = state.artwork_candidate
        return (
            tuple(box.isChecked() for box in page.keep_boxes),
            page.current_genre_chips.kept_genres(),
            page.proposed_genre_chips.selected_genres(),
            self._window.review_fields_controller.visible_date_choice(),
            page.keep_current_artwork_checkbox.isChecked(),
            state.artwork_provenance,
            None
            if art is None
            else (art.image.provider_key, art.image.image_id, art.image.image_url),
        )

    def guarded_press(
        self, button: QPushButton, decide: Callable[[], object]
    ) -> Callable[[], None]:
        """A held button cannot follow a refreshed selection or a changed draft.

        Compare generations and the few controls on screen. In particular, never
        enumerate a bulk selection on mouse down.
        """
        pressed: tuple[object, ...] | None = None

        def scope() -> tuple[object, ...]:
            page = self._window.review_page
            state = self._window.review_selection
            return (
                self.selection_requests,
                state.render_epoch,
                page.review_model.presentation_revision,
                id(self._window._review_items),
                self.selection_spans(),
                page.review_candidate_combo.currentData(),
                page.review_inline_values.draft(),
                self._shown_choices(),
                page.target_path_preview_value.property("targetPathChanged"),
                state.artwork_generation,
                id(state.artwork_payload),
                id(state.artwork_candidate),
            )

        def remember() -> None:
            nonlocal pressed
            pressed = scope()

        def release() -> None:
            nonlocal pressed
            original, pressed = pressed, None
            if original != scope():
                self._window.review_page.review_action_status.setText(LIBRARY_EDIT_SELECTION())
                return
            decide()

        button.pressed.connect(remember)
        return release

    def selection_click(self) -> ReviewClick | None:
        """Freeze all selected rows only for a click, never for a large selection redraw."""
        spans = self.selection_spans()
        if spans.first is None:
            return None
        item_at = self._window.review_queue_controller.review_item_at_row
        try:
            rows = frozenset(_row_identity(item_at(row)) for row in spans.rows())
            if len(rows) != spans.count:
                return None
            item = item_at(spans.first)
            alternative = self._alternative(item, spans)
            state = self._window.review_selection
            same = (
                spans.count == 1
                and state.review_path == Path(item.path)
                and state.candidate_id == (alternative or item.top_candidate_id)
            )
            return ReviewClick(
                rows,
                alternative,
                self._window.review_page.review_inline_values.draft(),
                self._shown_choices() if same else None,
            )
        except IndexError:
            return None

    def after_selection_shown(self, callback: Callable[[], object]) -> None:
        """Run once for precisely the proposals and draft visible at the click."""
        if not self._selection_loading:
            if self.shows_selection(self.selection_spans()):
                callback()
            else:
                self._window.review_page.review_action_status.setText(LIBRARY_EDIT_SELECTION())
            return
        click = self.selection_click()
        if click is None:
            self._window.review_page.review_action_status.setText(SELECTION_READ_FAILED_TEXT)
            return
        self._after_shown.append((click, callback))
        if len(click.rows) > 1 and len(self._after_shown) == 1:
            # The in-flight read knows only the first song. Include the rest on its worker.
            self.on_review_selection_changed()

    def _check_waiting_clicks(self, *, cleared: bool = False) -> None:
        if not self._after_shown:
            return
        current = None if cleared else self.selection_click()
        waiting = self._after_shown
        self._after_shown = [action for action in waiting if action[0].still_shown(current)]
        if len(self._after_shown) != len(waiting):
            self._window.review_queue_controller.reload_review_queue(after_write=False)
            self._window.review_page.review_action_status.setText(LIBRARY_EDIT_SELECTION())

    def _stale_proposal(self) -> None:
        """A newer list cannot authorize another click through an old row."""
        self._after_shown.clear()
        page = self._window.review_page
        page.review_table.clearSelection()
        self._window.review_queue_controller.reload_review_queue(restore_selection=False)
        page.review_action_status.setText(LIBRARY_EDIT_SELECTION())

    def shown_approval(
        self, item: ReviewQueueItem, candidate_id: str
    ) -> tuple[bool, ReviewDecisionRecord | None]:
        """``(known, approval)``: the approval the shown candidate of ``item`` was read with
        (desktop application; ``known`` is False for any other row or candidate)."""

        shown = self._shown_approval
        if (
            not self._window._defer_startup_work
            or shown is None
            or shown[0] is not item
            or shown[1] != candidate_id
        ):
            return False, None
        return True, shown[2]

    def save_review_evidence_preference(self, always: bool) -> None:
        """The drawer's "Always show evidence": saved at once, like the theme switch."""

        value: Literal["on_demand", "always"] = "always" if always else "on_demand"
        if self._window._user_settings.review_evidence_drawer == value:
            return
        if self._window._safe_mode:
            # Safe Mode saves nothing: the choice applies for this session.
            self._window._user_settings = self._window._user_settings.model_copy(
                update={"review_evidence_drawer": value}
            )
        else:
            try:
                # 0.8.64: only this choice is saved; settings saved elsewhere are kept.
                self._window.settings_form.save_setting_changes({"review_evidence_drawer": value})
            except WriterLeaseUnavailableError as exc:
                self._window.review_workspace.set_always_show_evidence(
                    self._window._user_settings.review_evidence_drawer == "always"
                )
                self._window.writer_lease_controller.show_database_write_refused(str(exc))
                return
        if hasattr(self._window.settings_controls, "review_evidence_settings"):
            self._window.settings_controls.review_evidence_settings.set_values(
                self._window._user_settings
            )

    def update_evidence_subject(self) -> None:
        title = (
            self._window.review_page.review_proposal_title.text()
            if self._window.review_selection.review_path
            else ""
        )
        artist = (
            self._window.review_page.review_proposal_artist.text()
            if self._window.review_selection.review_path
            else ""
        )
        self._window.review_workspace.evidence_subject.setText(
            " · ".join(value for value in (title, artist) if value)
        )

    def update_review_proposal_header(
        self, item: ReviewQueueItem | None, *, candidate: CandidateRecord | None = None
    ) -> None:
        """The proposal's header (its song, artist and place in the queue). Its why has its own
        area (``show_review_why``, 0.8.25)."""

        page = self._window.review_page
        page.albums.select(item if candidate is not None else None)
        page.warning_panel.hide()
        page.decision_warning.hide()
        page.becomes.hide()
        page.becomes.clear()
        page.title_warning = False
        if item is None:
            page.review_proposal_title.setText(review_text.DETAIL_SELECT())
            page.review_proposal_artist.setText("")
            page.review_proposal_summary.hide()
            page.review_proposal_position.setText("")
            page.review_proposal_confidence.clear()
            page.review_evidence_confidence.clear()
            page.review_evidence_confidence_meter.set_score(None)
            page.review_evidence_confidence_meter.hide()
            page.review_why_panel.clear()
            self._window.review_workspace.evidence_versions.setText("")
            page.review_research_button.setEnabled(False)
            self.update_evidence_subject()
            return
        spans = self.selection_spans()
        rows = page.review_model.rowCount()
        title = item.current_title or Path(item.path).stem
        if candidate is not None:
            if item.current_title != candidate.title:
                page.becomes.setText(run_words.REVIEW_BECOMES(title=candidate.title))
            self._show_warnings(item, candidate)
        page.review_proposal_title.setText(title)
        page.review_proposal_title.setToolTip(title)
        page.review_proposal_artist.setText(
            (None if candidate is None else candidate.artist)
            or item.proposed_artist
            or item.current_artist
            or ""
        )
        meter, mode = review_confidence(
            candidate or item,
            self._window._user_settings,
            warning=bool(approval_warnings(item)),
            current_title=item.current_title,
        )
        for label in (page.review_proposal_confidence, page.review_evidence_confidence):
            label.setText(f"{meter.value} · {meter.word}")
            label.setToolTip(mode)
        page.review_evidence_confidence_meter.set_score(meter.percent / 100)
        page.review_evidence_confidence_meter.show()
        show_part(page.review_proposal_confidence, page.warning_panel.isHidden())
        if spans.count > 1:
            position = f"{spans.count:,} selected of {rows:,}"
        else:
            row = spans.first or 0
            position = review_text.ORDINAL(index=row + 1, total=rows)
        page.review_proposal_position.setText(position)
        page.review_research_button.setEnabled(page.research_selected_review_action.isEnabled())
        self.update_evidence_subject()

    def _show_warnings(self, item: ReviewQueueItem, candidate: CandidateRecord) -> None:
        page = self._window.review_page
        # An alternative has its own evidence. File checks still apply to it.
        if candidate.id != item.top_candidate_id:
            item = replace(
                item,
                provider=candidate.provider,
                proposed_title=candidate.title,
                proposed_artist=candidate.artist,
                proposed_album=candidate.album,
                proposed_date=candidate.original_release_date or candidate.release_date,
                reason=candidate.query_summary,
                why_warnings=None,
            )
        reasons = approval_warnings(item)
        page.title_warning = title_check(item, reasons)
        marker = page.title_marker
        if page.title_warning:
            marker.setPixmap(action_icon("warning").pixmap(13, 13))
        else:
            marker.setText("•")
        marker.setAccessibleName(run_words.CHECK_TITLE() if page.title_warning else "")
        if not reasons:
            page.change_warning.clear()
            return
        heading = run_words.CHECK_THE_TITLE() if page.title_warning else review_text.WHY_CHECK()
        lines = [
            run_words.RECHECK_TITLE(title=candidate.title)
            if page.title_warning and reason == RECHECK_REASON
            else warning_text(reason)
            for reason in reasons
        ]
        page.warning_heading.setText(heading)
        page.change_warning.setText("\n".join(lines))
        show_part(page.warning_panel, True)
        show_part(page.decision_warning, self.selected_count() == 1)

    def show_review_why(
        self,
        item: ReviewQueueItem,
        candidate: CandidateRecord,
        document: WhyDocument | None,
        ai_evidence: TrackAiEvidence | None = None,
        recognition_evidence: RecognitionEvidence | None = None,
    ) -> None:
        """The Why area for the shown candidate (0.8.25, part W): its structured why, the
        proposal's state, and the phrases Review adds for the file itself (a duration anomaly, a
        kept spelling). The evidence drawer shows the versions the area hides."""

        page = self._window.review_page
        if self._window.review_workspace.summary_shown:
            # 0.8.62: several rows show their summary and the Why card is hidden: it is drawn
            # when one row is shown again (building it for the first of several rows held the
            # window for 40-100 ms after each Shift-click on production).
            if self._gemini is not None:
                self._gemini.set_selection(None)
            if self._wikidata is not None:
                self._wikidata.set_selection(None)
            page.review_why_panel.clear()
            self._window.review_workspace.evidence_versions.setText("")
            return
        if self._gemini is not None:
            self._gemini.set_selection(item.path, candidate.id)
        if self._wikidata is not None:
            eligible = (
                document is not None
                and candidate.album
                and (candidate.album_artist or candidate.artist)
                and not has_musicbrainz_release(candidate)
            )
            self._wikidata.set_selection(candidate.id if eligible else None)
        if document is None:
            page.review_why_panel.clear()
            self._window.review_workspace.evidence_versions.setText("")
            return
        if candidate.status == "applied":
            state = "applied"
        elif item.review_state == ReviewState.APPROVED.value or candidate.status == "approved":
            state = "approved"
        elif item.review_state == ReviewState.REJECTED.value:
            state = "kept"
        else:
            state = "review"
        reasons: tuple[WhyReviewReason, ...] = ()
        notes: tuple[str, ...] = ()
        if candidate.id == item.top_candidate_id:
            # The phrases Review adds for the file itself (shared with the hover card).
            reasons, notes = review_why_extras(item)
        technical = " ".join(
            part
            for part in (
                # 0.8.37 (part LE): markers by the rule's name, never its code.
                plain_summary(candidate.query_summary),
                item.duration_phrase if candidate.id == item.top_candidate_id else None,
                item.spelling_phrase if candidate.id == item.top_candidate_id else None,
            )
            if part
        )
        # 0.8.37 part AI: the stored AI answers, judged against the candidate shown.
        extra_sources = (
            why_sources(
                ai_evidence,
                {
                    "title": candidate.title,
                    "artist": candidate.artist,
                    "album": candidate.album,
                    "album_artist": candidate.album_artist,
                },
            )
            if ai_evidence is not None
            else ()
        )
        if recognition_evidence is not None:
            extra_sources += (
                WhySource(
                    "audd_paid_recognition",
                    AUDD_EVIDENCE_LABEL,
                    recognition_evidence_text(recognition_evidence),
                    "none",
                ),
            )
        warning = bool(
            document.review.reasons
            or reasons
            or (candidate.id == item.top_candidate_id and approval_warnings(item))
        )
        confidence, mode = review_confidence(
            candidate,
            self._window._user_settings,
            warning=warning,
            current_title=item.current_title,
        )
        shown = WhyShown(
            document=document,
            state=state,
            technical=technical,
            extra_reasons=reasons,
            extra_notes=notes,
            extra_sources=extra_sources,
            overall_confidence=None if document.kind == "manual_values" else confidence,
            confidence_mode=mode,
            warning=warning,
            open_spectrogram=(lambda: self._show_spectrogram(Path(item.path)))
            if candidate.provider == DUPLICATE_COPIES_PROVIDER
            else None,
        )
        page.review_why_panel.show_why(shown)
        self._window.review_workspace.evidence_versions.setText(drawer_versions(document))

    def _show_spectrogram(self, path: Path) -> None:
        from beatneat.ui.lossy_origin_dialog import SpectrogramDialog

        window = self._window
        SpectrogramDialog(window, window._create_ui_automation_service, path).show()

    def sync_approve_menu_button(self) -> None:
        """Approve's menu opens while one of its entries can act."""

        page = self._window.review_page
        page.approve_menu_button.setEnabled(
            page.approve_and_apply_now_action.isEnabled() or page.approve_values_action.isEnabled()
        )

    def sync_review_menu_actions(self) -> None:
        """More's labels follow the selection (each entry mirrors the button it presses)."""

        if not hasattr(self._window.review_page, "recycle_selected_review_action"):
            return
        selected = self.selected_count()
        self._window.review_page.recycle_selected_review_action.setText(
            f"Remove {selected:,} file{'' if selected == 1 else 's'}…"
            if selected
            else "Remove files…"
        )

        self._window.review_page.review_discogs_styles_action.setEnabled(selected == 1)
        lastfm_action = self._window.review_page.review_lastfm_tags_action
        lastfm_enabled = (
            lastfm_tags_attribution_ready() and self._window._user_settings.genre_lastfm_tags
        )
        lastfm_action.setVisible(lastfm_enabled)
        lastfm_action.setEnabled(lastfm_enabled and selected == 1)
        album_action = self._window.review_page.review_album_action
        album_action.setVisible(self._window._user_settings.review_album_mode == "on")
        album_action.setEnabled(selected == 1)
        action = self._window.review_page.acoustid_contribution_action
        action.setVisible(self._window._user_settings.acoustid_contributions_enabled)
        writes = self._window.database_writer_state == "ready"
        read_only = (
            None if writes else self._window.writer_lease_controller.read_only_reason_for(_ACOUSTID)
        )
        enabled = (
            selected == 1 and not self._window._safe_mode and (writes or read_only is not None)
        )
        # 0.9.7 (owner ruling): only read-only: clickable, the click asks, and it says why.
        why = read_only if enabled and read_only is not None else ""
        set_action_blocker(action, why, enabled=enabled)
        action.setStatusTip(why)

    @Slot()
    def open_album_review(self, first_of_several: bool = False) -> None:
        """Album mode for the selected track's album folder (0.8.58: ``first_of_several``, the
        bulk bar's Review as album…: the first of the selected tracks)."""

        from beatneat.ui.review_album_dialog import ReviewAlbumDialog

        window = self._window
        paths: Sequence[Path] = window.reviewer_decisions_controller.review_decision_paths()
        if first_of_several:
            paths = paths[:1]
        if window._user_settings.review_album_mode != "on" or len(paths) != 1:
            return
        queue = window.review_queue_controller

        def approve_blocker(tracks: tuple[Path, ...]) -> str | None:
            if queue.review_refresh_holds():
                return REVIEW_REFRESH_HOLD_TEXT
            # Only at the album dialog's clicks (approve, preview, apply): it asks.
            return window.reviewer_decisions_controller.review_decision_blocker(tracks, ask=True)

        def write_blocker(tracks: tuple[Path, ...]) -> str | None:
            return approve_blocker(tracks) or (
                window.reviewer_decisions_controller.cover_only_write_blocker(tracks)
            )

        dialog = ReviewAlbumDialog(
            paths[0],
            window._create_ui_automation_service,
            approve_blocker=approve_blocker,
            write_blocker=write_blocker,
            parent=window,
        )

        def open_track(path: Path) -> None:
            if not queue.select_review_path(path):
                queue.clear_review_filters()
                queue.select_review_path(path)
            window.review_page.review_table.setFocus()

        dialog.open_track.connect(open_track)
        dialog.approved.connect(window.library_page._after_tag_write)
        dialog.applied.connect(window.library_page._after_tag_write)
        dialog.exec()
        dialog.deleteLater()

    # -- several selected rows (0.8.58, Review option D) ----------------------------------------

    def selected_count(self) -> int:
        """How many rows of the list are selected."""

        return self.selection_spans().count

    def selection_spans(self) -> SelectedSpans:
        """The list's selection as its ranges of rows (0.8.62: no model index per row).

        One selection change asks a dozen times; the spans are kept while the selection is the
        same (Qt compares the ranges) over the same rows in the same order (a sort can leave a
        selection in thousands of ranges: 10-20 ms to read each time)."""

        page = self._window.review_page
        selection = page.review_table.selectionModel().selection()
        model = page.review_model
        memo = self._spans_memo
        if (
            memo is not None
            and memo[0] is model.rows
            and memo[1] == model.presentation_revision
            and memo[2] == selection
        ):
            return memo[3]
        spans = SelectedSpans(selection_spans(selection))
        self._spans_memo = (model.rows, model.presentation_revision, selection, spans)
        return spans

    def selection_facts(self) -> ReviewViewFacts:
        """The shown rows' facts in display order (0.8.62): made once for each queue index and
        order of its rows (a sort, a filter or a reload makes them again, in C)."""

        index = self._window.review_queue_controller.review_queue_index()
        model = self._window.review_page.review_model
        rows = model.rows
        revision = model.presentation_revision
        cached = self._view_facts
        if (
            cached is not None
            and cached[0] is index
            and cached[1] is rows
            and cached[2] == revision
        ):
            return cached[3]
        facts = ReviewViewFacts(index.facts_bytes(), rows)
        self._view_facts = (index, rows, revision, facts)
        return facts

    def _row_path(self, row: int) -> Path:
        """The path of a shown row, read without making its record (IndexError outside)."""

        source = self._window.review_page.review_model.source_index(row)
        items = self._window._review_items
        if not 0 <= source < len(items):
            raise IndexError("Review row no longer maps to a persisted proposal.")
        return Path(queue_path_at(items, source))

    def selection_includes(self, paths: frozenset[Path], spans: SelectedSpans) -> bool:
        """Whether a selected row's file, made absolute, is one of ``paths`` (absolute): the
        test ``any(Path(row path).absolute() in paths)`` over the selected rows. 0.8.62: a large
        selection looks the few ``paths`` up in the queue index instead (a ``Path`` per selected
        row, made three times over, was a large part of a Shift-click's seconds)."""

        if not paths or not spans:
            return False
        spans = spans.clipped(len(self._window._review_items))
        if spans.count <= _DIRECT_PATH_CHECK_ROWS or spans.count <= len(paths):
            for row in spans.rows():
                with suppress(IndexError):
                    if self._row_path(row).absolute() in paths:
                        return True
            return False
        index = self._window.review_queue_controller.review_queue_index()
        model = self._window.review_page.review_model
        selection_model = self._window.review_page.review_table.selectionModel()
        for source in index.sources_at_absolute(tuple(paths)):
            shown = model.row_of_source(source)
            if shown is not None and selection_model.isRowSelected(shown, QModelIndex()):
                return True
        return False

    def selection_conflicts_with_background_work(self, spans: SelectedSpans | None = None) -> bool:
        """``window._background_processing_conflicts`` of the selected rows' paths, without a
        ``Path`` per selected row (0.8.62)."""

        return self.selection_includes(
            self._window._active_background_processing_paths(),
            self.selection_spans() if spans is None else spans,
        )

    def approved_pending_count(self) -> int:
        """How many selected rows are approved and not written yet (0.8.62: the bulk bar's
        Skip N leaves them in the next Apply)."""

        spans = self.selection_spans()
        if spans.count == 1 and spans.first is not None:
            item = self._window.review_queue_controller.review_item_at_row(spans.first)
            return int(review_item_approved_not_written(item))
        return self.selection_facts().count(FACT_APPROVED_PENDING, spans) if spans else 0

    def several_as_is_count(self, spans: SelectedSpans) -> int:
        """Of several selected rows that all wait for a
        decision and whose proposals change no tag, file name or folder, how many Approve
        confirms as they are (damaged sources are left to be approved one at a time); 0 when
        the rows are fewer than two or any of them changes something.

        Read from the queue index, in display order, until the first row with a change."""

        if spans.count < 2:
            return 0
        index = self._window.review_queue_controller.review_queue_index()
        model = self._window.review_page.review_model
        rows = model.rows
        revision = model.presentation_revision
        memo = self._as_is_memo
        if (
            memo is not None
            and memo[0] is index
            and memo[1] is rows
            and memo[2] == revision
            and memo[3] == spans
        ):
            return memo[4]
        facts = self.selection_facts()
        count = 0
        if facts.count(FACT_REQUIRED, spans) == spans.count:
            count = spans.count - facts.count(FACT_DAMAGED, spans)
            has_changes = index.has_changes
            kinds = index.kinds
            sources = (source for top, bottom in spans.spans for source in rows[top : bottom + 1])
            try:
                if any(has_changes[source] or kinds[source] != "none" for source in sources):
                    count = 0
            except IndexError:  # a row of another queue (never once the rows and index agree)
                count = 0
        self._as_is_memo = (index, rows, revision, spans, count)
        return count

    def approved_count(self, spans: SelectedSpans) -> int:
        """How many selected rows are approved (one row: its record; several: their facts)."""

        if spans.count == 1 and spans.first is not None:
            item = self._window.review_queue_controller.review_item_at_row(spans.first)
            return int(item.review_state == ReviewState.APPROVED.value)
        return self.selection_facts().count(FACT_APPROVED, spans) if spans else 0

    @Slot()
    def approve_bulk_selection(self) -> None:
        """The bulk bar's Approve N: Approve, as A does (its refusals and its waiting)."""

        self._window.review_queue_controller.approve_from_keyboard()

    @Slot()
    def keep_bulk_selection(self) -> None:
        """The bulk bar's Keep N as is: Keep as is, as its button does."""

        page = self._window.review_page
        if page.reject_button.isEnabled():
            page.reject_button.click()
            return
        page.review_action_status.setText(
            page.reject_button.toolTip() or "Nothing to keep as is in this selection"
        )

    @Slot()
    def open_album_review_of_selection(self) -> None:
        """The bulk bar's Review as album…: Album mode for the first selected track."""

        self.open_album_review(first_of_several=True)

    @Slot()
    def approve_agreeing(self) -> None:
        """The summary's Approve the N that agree: select them, then approve them."""

        page = self._window.review_page
        spans = self.selection_spans()
        if spans.count < 2:
            return
        self.show_selection_overview(spans)
        summary = self._window.review_workspace.selection_summary.summary
        if summary is None or not summary.agree:
            return
        # The summary's positions are into the selected rows (compared up to its limit).
        rows = list(spans.rows(SUMMARY_DETAIL_LIMIT + 1))
        queue = self._window.review_queue_controller
        paths: list[Path] = []
        for position in summary.agree:
            if position < len(rows):
                with suppress(IndexError):
                    paths.append(Path(queue.review_item_at_row(rows[position]).path))
        if not paths or not queue.select_review_paths(tuple(paths)):
            page.review_action_status.setText("The proposals that agree are no longer shown")
            return
        queue.approve_from_keyboard()

    def show_selection_overview(self, selected: SelectedSpans | Sequence[QModelIndex]) -> None:
        """Several rows: the summary instead of the Proposal and Why cards, and the bulk bar."""

        page = self._window.review_page
        workspace = self._window.review_workspace
        spans = (
            selected
            if isinstance(selected, SelectedSpans)
            else SelectedSpans.from_rows(index.row() for index in selected)
        )
        count = spans.count
        show_part(page.this_track, count == 1)
        if count < 2:
            workspace.show_selection_summary(False, empty=not count)
            if not count:
                page._update_prompt()
            page.place_bulk_bar()
            return
        queue = self._window.review_queue_controller
        index = queue.review_queue_index()
        items = self._window._review_items
        model = page.review_model
        threshold = queue.confidence_threshold_percent()
        chosen: list[ReviewQueueItem] = []
        masks: list[int] = []
        detail = count <= SUMMARY_DETAIL_LIMIT
        # A selection too large to compare is only counted (never walked on the GUI thread).
        for row in spans.rows() if detail else ():
            try:
                source = model.source_index(row)
            except IndexError:
                continue
            if source < len(index.facet_masks):
                masks.append(index.facet_masks[source])
            if detail and 0 <= source < len(items):
                chosen.append(items[source])
        summary = summarise_selection(
            chosen,
            masks,
            threshold_percent=threshold,
            count=count,
            album_agreement=self._window._user_settings.review_album_agreement,
        )
        workspace.selection_summary.set_summary(
            summary,
            threshold_percent=threshold,
            names=[item.proposed_title or Path(item.path).name for item in chosen],
        )
        workspace.show_selection_summary(True)
        page.place_bulk_bar()

    @Slot()
    def open_acoustid_contribution(self) -> None:
        window = self._window
        page = window.review_page
        if (
            window._user_settings.acoustid_contributions_enabled
            and not window._safe_mode
            and window.writer_lease_controller.ask_to_write(
                _ACOUSTID,
                retry=SameClick(
                    self.open_acoustid_contribution,
                    window.library_actions_controller.selected_review_paths,
                    page.acoustid_contribution_action.text().replace("&", ""),
                ),
            )
        ):
            return
        if (
            not window._user_settings.acoustid_contributions_enabled
            or window._safe_mode
            or window.database_writer_state != "ready"
        ):
            return
        spans = self.selection_spans()
        if spans.count != 1 or spans.first is None:
            return
        from beatneat.ui.acoustid_contribution_dialog import AcoustIdContributionDialog

        item = window.review_queue_controller.review_item_at_row(spans.first)
        AcoustIdContributionDialog(
            window, window._create_ui_automation_service, Path(item.path)
        ).show()

    @Slot()
    def on_review_selection_changed(self) -> None:
        page = self._window.review_page
        page.cover_comparison.hide()
        page.albums.select(None)
        page.review_written_button.hide()
        if self._gemini is not None:
            self._gemini.set_selection(None)
        if self._wikidata is not None:
            self._wikidata.set_selection(None)
        # 0.8.62: the selection's ranges (a model index per selected row, listed a dozen times
        # per change, was most of a 10,000-row Shift-click's 6 s).
        spans = self.selection_spans()
        self._album_read.discard()
        # A release inside a menu can otherwise activate an entry for a new song.
        if (menu := page.approve_menu_button.menu()) is not None and menu.isVisible():
            menu.close()
        if self._window.review_selection.review_path is not None and (
            spans.first is None
            or self._row_path(spans.first) != self._window.review_selection.review_path
        ):
            page.all_tags.setChecked(False)
            self._window.review_workspace.proposal_scroll.verticalScrollBar().setValue(0)
        self.selection_requests += 1
        self._window.review_queue_controller.sync_review_header_checkbox()
        self._window.library_actions_controller.update_filename_rename_action()
        page.cohort_evidence_model.removeRows(0, page.cohort_evidence_model.rowCount())
        page.cohort_analysis_status.setText(review_text.REVIEW_ALBUM_GROUP_CHOOSE())
        # 0.8.58: several rows show their summary and the bulk bar.
        self.show_selection_overview(spans)
        if not spans or spans.first is None:
            self._drop_selection_read()
            self.clear_review_selection()
            return
        if spans.count != 1:
            self._window.review_fields_controller.reset_field_locks()
        item = self._window.review_queue_controller.review_item_at_row(spans.first)
        alternative = self._alternative(item, spans)
        settings = self._window._user_settings
        threshold = confidence_threshold_of(settings)
        calibrated_meters = settings.research_confidence_routing == "calibrated"
        if not self._window._defer_startup_work:
            self._status_revision = None  # read and shown at once: nothing said between
            self._show_selection(
                item,
                read_review_selection(
                    self._window._session_factory,
                    generation=self._selection_generation,
                    path=item.path,
                    candidate_id=alternative,
                    confidence_threshold=threshold,
                    calibrated_meters=calibrated_meters,
                    settings=settings,
                ),
            )
            return
        # 0.8.33: the desktop application reads the row off the GUI thread; the header says
        # which row it is at once, and the decisions wait until its proposal is shown.
        decision_paths = self._window.reviewer_decisions_controller.review_decision_paths()
        panel = getattr(page, "reviewer_decision_panel", None)
        reader = panel.read_decisions if panel is not None and decision_paths else None
        factory = self._window._session_factory
        path = item.path

        def work_for(generation: int) -> _SelectionWork:
            waiting = self._after_shown[0][0].rows if self._after_shown else frozenset()
            return lambda _progress: read_review_selection(
                factory,
                generation=generation,
                path=path,
                candidate_id=alternative,
                waiting_rows=waiting,
                decision_paths=decision_paths,
                read_decisions=reader,
                confidence_threshold=threshold,
                calibrated_meters=calibrated_meters,
                settings=settings,
            )

        self._request_selection_read(work_for, path)
        state = self._window.review_selection
        if hasattr(page, "review_proposal_title") and (
            state.review_path != Path(item.path)
            or state.candidate_id != (alternative or item.top_candidate_id)
        ):
            # Never put a different song's heading above the previous controls.
            workspace = self._window.review_workspace
            workspace.metadata_proposal.hide()
            page.cover_comparison.hide()
            self.update_review_proposal_header(item)
            workspace.reading_song.setText(page.review_proposal_title.text())
            show_part(workspace.reading_song, True)
        self.update_review_decision_actions()
        self.update_file_write_actions()

    # -- the selection's background read (0.8.33) -----------------------------------------------

    def _request_selection_read(self, work_for: Callable[[int], _SelectionWork], path: str) -> int:
        """Read the selection (the row at ``path``) with ``work_for(generation)`` once the read
        running (if any) has ended; only the newest request's result is shown. Returns its
        generation."""

        self._selection_generation += 1
        generation = self._selection_generation
        if self._status_revision is None or self._status_revision_path != path:
            # A read of another row than the one noted: what the line says now is that row's
            # (or older) and goes when this row is shown; the same row read again keeps it.
            self._status_revision = self._status_line_revision()
            self._status_revision_path = path
        self._selection_loading = True
        # A refresh can replace the read without changing the songs the click was for.
        self._check_waiting_clicks()
        work = work_for(generation)
        if self._selection_runner.busy:
            self._selection_waiting = (generation, work)
        else:
            self._start_selection_read(generation, work)
        return generation

    def _status_line_revision(self) -> int | None:
        """How many texts Review's status line has had (``ReviewStatusLabel.revision``)."""

        return getattr(self._window.review_page.review_action_status, "revision", None)

    def _start_selection_read(self, generation: int, work: _SelectionWork) -> None:
        self._selection_waiting = None
        self._selection_running = generation
        self._selection_runner.start("review_selection", work)

    def cancel_selection_read(self) -> None:
        """The proposal pane will show none of the selected rows: a read running or waiting
        for them is shown nowhere (and the actions waiting for it are dropped)."""

        self._drop_selection_read()

    def _drop_selection_read(self) -> None:
        """Nothing is selected: a read running or waiting is shown nowhere."""

        self._selection_generation += 1
        self._selection_waiting = None
        self._selection_loading = False
        self._check_waiting_clicks(cleared=True)
        self._status_revision = None

    def _start_waiting_selection_read(self) -> None:
        waiting = self._selection_waiting
        if waiting is not None and not self._selection_runner.busy:
            self._start_selection_read(*waiting)

    def _selection_read_is_current(self) -> bool:
        return (
            self._selection_running == self._selection_generation
            and self._selection_waiting is None
        )

    @Slot(str, object)
    def _on_selection_loaded(self, _phase: str, result: object) -> None:
        if (
            isinstance(result, ReviewSelectionLoad)
            and result.generation == self._selection_generation
            and self._selection_read_is_current()
        ):
            self._selection_loading = False
            self._apply_selection_load(result)
            # A callback can start another read. Its remaining clicks wait for that read.
            while self._after_shown and result.generation == self._selection_generation:
                self._check_waiting_clicks()
                if not self._after_shown:
                    break
                if not self.shows_selection(self.selection_spans()):
                    self._after_shown.clear()
                    self._window.review_page.review_action_status.setText(
                        SELECTION_READ_FAILED_TEXT
                    )
                    break
                _, callback = self._after_shown.pop(0)
                callback()
        self._start_waiting_selection_read()

    @Slot(str, str)
    def _on_selection_load_failed(self, _phase: str, message: str) -> None:
        if self._selection_read_is_current():
            self._selection_loading = False
            self._after_shown.clear()
            self._status_revision = None
            self.clear_review_selection()
            page = self._window.review_page
            page.review_action_status.setText(SELECTION_READ_FAILED_TEXT)
            page.review_action_status.setToolTip(safe_status_error(message))
        self._start_waiting_selection_read()

    def _apply_selection_load(self, load: ReviewSelectionLoad) -> None:
        """Show a selection read that is still the newest one, for the row selected now."""

        spans = self.selection_spans()
        if not spans or spans.first is None:
            self.clear_review_selection()
            return
        try:
            item = self._window.review_queue_controller.review_item_at_row(spans.first)
        except IndexError:
            self.clear_review_selection()
            return
        if item.path != load.path:
            # The rows were redrawn and their selection restored without a signal; read the
            # row selected now.
            self.on_review_selection_changed()
            return
        self._show_selection(item, load)

    def _show_selection(self, item: ReviewQueueItem, load: ReviewSelectionLoad) -> None:
        """A picker change and a row reread use exactly the same rendering and controls."""
        spans = self.selection_spans()
        candidates = list(load.candidates)
        if load.selection_changed or (candidates and candidates[0].id != item.top_candidate_id):
            self._stale_proposal()
            return
        self._rendering_load = load
        try:
            self._show_selection_rows(item, load, spans, candidates)
        finally:
            self._rendering_load = None

    def _show_selection_rows(
        self,
        item: ReviewQueueItem,
        load: ReviewSelectionLoad,
        spans: SelectedSpans,
        candidates: list[CandidateRecord],
    ) -> None:
        page = self._window.review_page
        if not candidates or load.details is None or load.details.dossier is None:
            self.clear_review_selection()
            return
        choice = load.details.candidate_id
        index = next((i for i, value in enumerate(candidates) if value.id == choice), None)
        if index is None or choice != (self._alternative(item, spans) or item.top_candidate_id):
            self._stale_proposal()
            return
        if self._window.review_selection.review_path != Path(item.path):
            self._window.review_fields_controller.reset_field_locks()
        self._window.review_selection.candidates = candidates
        page.review_candidate_combo.blockSignals(True)
        page.review_candidate_combo.clear()
        for candidate, (label, tooltip) in zip(
            candidates,
            candidate_choice_presentations(
                candidates,
                self._window._user_settings,
                current_title=item.current_title,
                show_score=not approval_warnings(item),
            ),
            strict=True,
        ):
            page.review_candidate_combo.addItem(label, candidate.id)
            release = candidate.provider_release_id or candidate.release_group_id or candidate.id
            details = (
                candidate.album or candidate.title,
                candidate.original_release_date or candidate.release_date,
                candidate.edition,
                candidate.provider,
                release,
            )
            page.review_candidate_combo.setItemData(
                page.review_candidate_combo.count() - 1,
                " · ".join(part for part in details if part),
                page.review_candidate_combo.detail_role,
            )
            page.review_candidate_combo.setItemData(
                page.review_candidate_combo.count() - 1,
                tooltip,
                Qt.ItemDataRole.ToolTipRole,
            )
        page.review_candidate_combo.setCurrentIndex(index)
        page.review_candidate_combo.blockSignals(False)
        selected_count = spans.count
        page.review_candidate_combo.setEnabled(selected_count == 1 and bool(candidates))
        self._candidate_load = load
        self.show_review_candidate(item, candidates[index])
        self._show_review_damage_banner(spans)
        self._window.review_fields_controller.set_field_locks_enabled(
            selected_count == 1
            and item.review_state in {ReviewState.REQUIRED.value, ReviewState.APPROVED.value}
        )
        page.analyze_cohort_button.setEnabled(selected_count >= 2)
        page.analyze_cohort_button.setToolTip(review_text.REVIEW_ALBUM_GROUP_CHOOSE())
        page.research_selected_review_action.setEnabled(selected_count >= 1)
        page.group_tools_button.setEnabled(True)
        page.approve_button.setText(review_text.APPROVE())
        page.approve_and_apply_button.setText(review_text.QUEUE_APPROVE_APPLY())
        quantity = display_number(selected_count) if viewing_draft() else str(selected_count)
        page.keep_unresolved_action.setText(review_text.QUEUE_SET_ASIDE(quantity=quantity))
        page.reject_button.setText(
            review_text.KEEP_IS()
            if selected_count == 1
            else review_text.QUEUE_COUNT_KEEP_AS_IS(quantity=quantity)
        )
        self.update_review_decision_actions()
        # 0.8.64: a message said after this selection's read was asked for (a refusal shown
        # again with a refresh's rows) stays; one from before is the previous row's and goes.
        # The noted revision stays until another row is read (T1017b).
        asked_at = self._status_revision
        if (
            self._window._review_research_purpose is None
            and not self._window.review_apply_controller.busy()
            and (asked_at is None or asked_at == self._status_line_revision())
        ):
            page.review_action_status.setText("")
        self.update_review_operator_guidance()
        self.update_file_write_actions()
        self.refresh_reviewer_decision_panel()
        page.show_tag_rows()

    def _show_review_damage_banner(self, spans: SelectedSpans) -> None:
        """Badge the inspector when a selected proposal's file is a damaged source (0.7.40).
        0.8.62: several rows' damaged sources are counted from the queue index's facts."""

        page = self._window.review_page
        selected = spans.count
        single: ReviewQueueItem | None = None
        if selected == 1 and spans.first is not None:
            single = self._window.review_queue_controller.review_item_at_row(spans.first)
            damaged = 1 if single.damaged_source else 0
        else:
            damaged = self.selection_facts().count(FACT_DAMAGED, spans) if selected else 0
        if not damaged:
            page.review_damage_banner.hide()
            page.review_damage_banner.clear()
            return
        if single is not None:
            lines = [review_text.QUEUE_DAMAGE()]
            lines.extend(f"• {line}" for line in review_damage_lines(single))
            lines.append(review_text.LIBRARY_DAMAGE_GUIDANCE())
        else:
            lines = [
                review_text.QUEUE_SELECTION_DAMAGE(
                    damaged=display_number(damaged) if viewing_draft() else str(damaged),
                    selected=display_number(selected) if viewing_draft() else str(selected),
                ),
                review_text.LIBRARY_DAMAGE_GUIDANCE(),
            ]
        page.review_damage_banner.setText("\n".join(lines))
        page.review_damage_banner.show()

    def _sync_cover_choice(self, item: ReviewQueueItem | None) -> None:
        """Count a matching proposal only while its own cover is included in the selection."""
        selection = self._window.review_selection
        queue = self._window.review_queue_controller
        path = (
            Path(item.path)
            if item is not None
            and item.matching_proposal
            and item.candidate_status == "proposed"
            and selection.candidate_id == item.top_candidate_id
            and selection.review_path == Path(item.path)
            and selection.artwork_candidate is not None
            and not self._window.review_page.keep_current_artwork_checkbox.isChecked()
            else None
        )
        previous = self._cover_only_path
        if previous == path and (
            path is None or (item is not None and item.review_state == ReviewState.REQUIRED)
        ):
            return
        self._cover_only_path = path

        def project(row: ReviewQueueItem) -> ReviewQueueItem:
            if not row.matching_proposal or row.candidate_status != "proposed":
                return row
            state = ReviewState.REQUIRED if Path(row.path) == path else ReviewState.NOT_READY
            return replace(row, review_state=state.value)

        paths = tuple(key for key in (previous, path) if key is not None)
        queue.replace_loaded_rows(paths, project)
        queue.update_review_apply_bar()
        if item is not None and item.matching_proposal:
            self._window.review_fields_controller.sync_review_row_state(project(item))

    def update_review_decision_actions(self) -> None:
        """Refresh approval controls after proposal or artwork choices change."""

        page = self._window.review_page
        spans = self.selection_spans()
        count = spans.count
        self._sync_cover_choice(
            self._window.review_queue_controller.review_item_at_row(spans.first)
            if count == 1 and spans.first is not None
            else None
        )
        page.approve_values_action.setEnabled(count == 1)
        page.review_letters_action.setVisible(self._window._user_settings.review_garbled_letters)
        page.review_letters_action.setEnabled(False)
        skip_button = getattr(page, "review_skip_button", None)
        if skip_button is not None:
            skip_button.setEnabled(
                bool(spans)
                and (
                    count > 1
                    or (
                        spans.first is not None
                        and self._window.review_queue_controller.review_item_at_row(
                            spans.first
                        ).candidate_status
                        != "applied"
                    )
                )
            )

        if not spans or spans.first is None:
            if skip_button is not None:
                skip_button.setToolTip(SKIP_TOOLTIP)
            page.approve_button.setEnabled(False)
            page.reject_button.setEnabled(False)
            page.keep_unresolved_action.setEnabled(False)
            page.recheck_selected_albums_action.setEnabled(False)
            page.approve_and_apply_button.setEnabled(False)
            return
        queue = self._window.review_queue_controller
        # 0.8.62: one row is read as before; several are counted from the queue index's facts
        # (a record and both rechecks per selected row were worked out here three times over).
        album_recheck_rows: list[int] = []
        if count == 1:
            first = queue.review_item_at_row(spans.first)
            required = int(first.decision_state == ReviewState.REQUIRED.value)
            approved = int(first.review_state == ReviewState.APPROVED.value)
            album_recheck_required = review_item_requires_album_recheck(first)
            identity_recheck_required = review_item_requires_identity_recheck(first)
            if album_recheck_required:
                album_recheck_rows.append(spans.first)
            if skip_button is not None:
                # 0.8.62: Skip leaves an approval in the next Apply; it says so and asks.
                skip_button.setToolTip(
                    SKIP_APPROVED_TOOLTIP
                    if review_item_approved_not_written(first)
                    else SKIP_TOOLTIP
                )
        else:
            facts = self.selection_facts()
            required = facts.count(FACT_REQUIRED, spans)
            approved = facts.count(FACT_APPROVED, spans)
            album_recheck_required = facts.count(FACT_ALBUM_RECHECK, spans) > 0
            identity_recheck_required = facts.count(FACT_IDENTITY_RECHECK, spans) > 0
            if skip_button is not None:
                skip_button.setToolTip(SKIP_TOOLTIP)
        one_required = count == 1 and required == 1
        one_approved = count == 1 and approved == 1
        decisions_are_pending = required == count
        decisions_are_actionable = required + approved == count
        selected_artwork_is_actionable = bool(
            count == 1
            and self._window.review_selection.artwork_candidate is not None
            and not page.keep_current_artwork_checkbox.isChecked()
        )
        metadata_change_is_actionable = bool(
            self._window.review_selection.candidate_has_metadata_changes
            or self._window.review_fields_controller.selected_target_path_has_change()
        )
        keep_selection_is_actionable = False
        # 0.8.65: nothing is proposed for the one waiting row: Approve as is.
        approve_as_is = False
        if one_required:
            item = queue.review_item_at_row(spans.first)
            candidate = next(
                (
                    value
                    for value in self._window.review_selection.candidates
                    if value.id == self._window.review_selection.candidate_id
                ),
                None,
            )
            keep_selection_is_actionable = bool(
                candidate is not None
                and self._window.review_fields_controller.all_proposed_changes_are_explicitly_kept(
                    item, candidate
                )
            )
            # 0.8.65 verification: also while the automation server holds writing (it records
            # Approve as is through ``review.approve_as_is``), every Keep ticked included.
            approve_as_is = bool(
                candidate is not None
                and self._window.review_fields_controller.nothing_is_proposed(item, candidate)
            )
        # 0.8.33: while the rows shown predate a change or the selected row is still being read,
        # every decision below is held whatever this says: the approval is not read for it.
        refresh_hold = self._window.review_queue_controller._review_rows_predate_write
        reading = not self.shows_selection(spans) or (
            count == 1 and self._window.review_fields_controller.waiting_for_folder()
        )
        if one_approved and not (refresh_hold or reading):
            item = queue.review_item_at_row(spans.first)
            candidate = next(
                (
                    value
                    for value in self._window.review_selection.candidates
                    if value.id == self._window.review_selection.candidate_id
                ),
                None,
            )
            fields = self._window.review_fields_controller
            metadata_change_is_actionable = bool(
                candidate is not None
                and fields.effective_metadata_differs_from_latest_approval(item, candidate)
            )
        has_actionable_change = bool(
            count > 1
            or metadata_change_is_actionable
            or selected_artwork_is_actionable
            or keep_selection_is_actionable
            or approve_as_is
        )
        recheck_is_running = bool(
            album_recheck_required
            and self._window._identification_thread is not None
            and self._window.identification_controller._identification_mode == "deep_research"
            and self._album_rechecks_running(spans, album_recheck_rows)
        )
        inline = page.review_inline_values
        editing_values = inline.target is not None
        as_is = approve_as_is and not editing_values
        # Several waiting rows that change nothing are all
        # confirmed as they are.
        several_as_is = (
            self.several_as_is_count(spans)
            if count > 1 and decisions_are_pending and not editing_values
            else 0
        )
        page.approve_button.setText(
            review_text.LIBRARY_MINE()
            if editing_values
            else review_text.QUEUE_APPROVE_SAME()
            if as_is
            else review_text.QUEUE_APPROVE_SAME_COUNT(n=several_as_is)
            if several_as_is
            else review_text.APPROVE()
        )
        page.approve_button.setAccessibleName(
            review_text.LIBRARY_MINE()
            if editing_values
            else review_text.QUEUE_APPROVE_SAME_TRACK()
            if as_is
            else review_text.QUEUE_APPROVE_SAME_TRACKS()
            if several_as_is
            else review_text.APPROVE_A11Y()
        )
        page.approve_button.setEnabled(
            decisions_are_actionable
            and (inline.ready() if editing_values else has_actionable_change)
        )
        page.reject_button.setEnabled(decisions_are_pending)
        page.keep_unresolved_action.setEnabled(decisions_are_pending)
        page.recheck_selected_albums_action.setEnabled(
            album_recheck_required and not recheck_is_running
        )
        page.recheck_selected_albums_action.setToolTip(
            "Recheck the flagged album proposals with a new Deep Research run."
            if album_recheck_required and not recheck_is_running
            else "An album recheck is already running."
            if recheck_is_running
            else "Select a proposal flagged for album recheck."
        )
        page.approve_and_apply_button.setText(review_text.QUEUE_APPROVE_APPLY())
        page.approve_and_apply_button.setAccessibleName(review_text.QUEUE_APPROVE_APPLY_NAME())
        page.approve_and_apply_button.setEnabled(
            not self._window._safe_mode
            and not editing_values
            and decisions_are_actionable
            and (has_actionable_change or one_approved)
            and (
                (handoff := self._window._queued_approve_and_apply_after_artwork_discovery) is None
                or self._window.review_apply_controller.owns_queued_artwork_handoff(handoff)
            )
        )
        if identity_recheck_required and count == 1:
            recheck_guidance = " " + filename_disagreement_guidance(first)
        elif identity_recheck_required:
            recheck_guidance = " Some file names disagree. Check those rows individually."
        elif album_recheck_required:
            recheck_guidance = " Album recheck is recommended and remains available under More."
        else:
            recheck_guidance = ""
        if as_is and keep_selection_is_actionable:
            approve_help = review_text.QUEUE_APPROVE_KEPT_TIP()
        elif as_is:
            approve_help = review_text.QUEUE_APPROVE_SAME_TIP()
        elif several_as_is:
            approve_help = review_text.QUEUE_APPROVE_SEVERAL_TIP()
        else:
            approve_help = (
                "Records the metadata and artwork choices. The file stays as it is."
                + recheck_guidance
            )
        page.approve_button.setToolTip(
            with_key("approve", page.approve_button.text(), approve_help)
        )
        page.approve_and_apply_button.setToolTip(
            "Approve the current choices, then apply them through verified backup and Undo."
            + recheck_guidance
        )
        # 0.8.x (unreleased, part X5): while this window may not write, the decisions say so
        # before a click (a click is refused before anything starts, and says it again).
        lease = self._window.writer_lease_controller
        read_only = lease.review_read_only_hint("approve")
        decisions: tuple[QPushButton | QAction, ...] = (
            page.reject_button,
            page.keep_unresolved_action,
            page.approve_values_action,
        )
        if self._decision_help is None:
            self._decision_help = tuple(control.toolTip() for control in decisions)
        # 0.8.65: their own words again once this window may write, or while the automation
        # server records the decision made here.
        server_records = bool(read_only and lease.tool_server_connected())
        for control, words in zip(decisions, self._decision_help, strict=True):
            control.setToolTip(_SERVER_RECORDS_ONE if server_records and count > 1 else words)
        if server_records:
            page.approve_button.setToolTip(
                with_key(
                    "approve",
                    page.approve_button.text(),
                    f"{approve_help} {_SERVER_RECORDS}"
                    if count <= 1 or several_as_is
                    else _SERVER_RECORDS_ONE,
                )
            )
            page.approve_and_apply_button.setToolTip(
                "Confirm approval on the background server, then review and confirm Apply."
            )
        elif read_only:
            page.approve_button.setToolTip(with_key("approve", "Approve", read_only))
            page.approve_and_apply_button.setToolTip(
                lease.review_read_only_hint("approve and apply")
            )
            page.reject_button.setToolTip(
                with_key(
                    "keep",
                    review_text.KEEP_IS(),
                    lease.review_read_only_hint("decide"),
                    k_key=self._window._user_settings.review_k_key,
                )
            )
            page.keep_unresolved_action.setToolTip(lease.review_read_only_hint("decide"))
            page.approve_values_action.setToolTip(
                with_key("correct", "Edit proposal values", read_only)
            )
        if (as_is or several_as_is) and (
            self._window.review_approvals_controller.busy()
            or self._window.review_apply_controller.busy()
        ):
            # This is only a decision, so there is no queued write to carry it later.
            page.approve_and_apply_button.setEnabled(False)
            page.approve_and_apply_button.setToolTip(run_words.KEEP_BUSY())
        if refresh_hold or reading:
            # 0.7.80: the rows shown predate the last change; decisions wait for the refresh.
            # 0.8.33: so do they while the selected row's proposal is read (they act on it).
            for control in (
                page.approve_button,
                page.reject_button,
                page.keep_unresolved_action,
                page.approve_values_action,
                page.approve_and_apply_button,
            ):
                control.setEnabled(False)
        if refresh_hold:
            page.approve_button.setToolTip(with_key("approve", "Approve", REVIEW_REFRESH_HOLD_TEXT))
            page.approve_and_apply_button.setToolTip(REVIEW_REFRESH_HOLD_TEXT)
        elif count == 1 and (hint := _written_proposal_hint(first)):
            if not editing_values:
                page.approve_button.setToolTip(with_key("approve", "Approve", hint))
            page.reject_button.setToolTip(
                with_key(
                    "keep",
                    review_text.KEEP_IS(),
                    hint,
                    k_key=self._window._user_settings.review_k_key,
                )
            )
            page.keep_unresolved_action.setToolTip(hint)
            page.approve_and_apply_button.setToolTip(hint)
        page.review_letters_action.setEnabled(
            self._window._user_settings.review_garbled_letters
            and 1 <= count <= 256
            and decisions_are_pending
            and (count > 1 or self._window.review_selection.candidate_id is not None)
            and not (refresh_hold or reading or editing_values or self._window._safe_mode)
        )
        self.update_review_editing()

    def review_busy_paths(self) -> frozenset[Path]:
        """The tracks an Approve or an Apply is working on now (0.8.20)."""

        return (
            self._window.review_apply_controller.busy_paths()
            | self._window.review_approvals_controller.busy_paths()
        )

    def _album_rechecks_running(self, spans: SelectedSpans, album_recheck_rows: list[int]) -> bool:
        """Whether every selected row flagged for an album recheck is a track of the Deep
        Research running now (0.8.62: only the flagged rows' paths are made, and the first one
        not in the run ends the check)."""

        running = {
            path.absolute() for path in self._window.identification_controller._identification_paths
        }
        rows = (
            album_recheck_rows
            if spans.count == 1
            else self.selection_facts().rows_with(FACT_ALBUM_RECHECK, spans)
        )
        return all(self._row_path(row).absolute() in running for row in rows)

    def selection_is_busy(self) -> bool:
        """The selected rows include a track an Approve or an Apply is working on."""

        busy = self.review_busy_paths()
        if not busy:
            return False
        return self.selection_includes(busy, self.selection_spans())

    def update_review_editing(self) -> None:
        """0.8.20: while an Approve or an Apply works on the selected
        track, its decisions and its editing controls wait (Review's progress line says what is
        happening); another row stays open for review. An approval being recorded holds every
        decision (one approval at a time)."""

        page = self._window.review_page
        busy_row = self.selection_is_busy()
        recording = self._window.review_approvals_controller.busy()
        hold = busy_row or recording
        content = getattr(self._window.review_workspace, "proposal_content", None)
        if content is not None:
            content.setEnabled(not busy_row)
        if not hold:
            self.sync_approve_menu_button()
            return
        reason = (
            "Review is recording the approval · this waits until it is saved."
            if recording
            else "Review is writing this track · its decisions wait until the write is verified."
        )
        for control in (
            page.approve_button,
            page.approve_menu_button,
            page.reject_button,
            page.keep_unresolved_action,
            page.approve_values_action,
            page.review_letters_action,
        ):
            control.setEnabled(False)
        page.approve_button.setToolTip(with_key("approve", "Approve", reason))
        if busy_row:
            page.approve_and_apply_button.setEnabled(False)
            page.approve_and_apply_button.setToolTip(reason)
        elif page.approve_and_apply_button.isEnabled():
            page.approve_and_apply_button.setToolTip(
                "Record these choices and queue Apply while the earlier approval is saved."
            )

    @Slot()
    def update_inline_approval_button(self) -> None:
        """Validate typed changes against the Review controls already on screen."""

        page = self._window.review_page
        editor = page.review_inline_values
        if editor.target is None:
            return
        page.approve_button.setText(review_text.LIBRARY_MINE())
        page.approve_button.setAccessibleName(review_text.LIBRARY_MINE())
        page.approve_button.setEnabled(
            editor.ready()
            and page.approve_values_action.isEnabled()
            and not self._window._safe_mode
            and self.shows_selection(self.selection_spans())
            and not self._window.review_queue_controller._review_rows_predate_write
            and not self._window.review_approvals_controller.busy()
            and not self.selection_is_busy()
        )
        page.approve_and_apply_button.setEnabled(False)
        self.sync_approve_menu_button()
        self.update_review_operator_guidance()

    def keep_filename_for_approval(self) -> None:
        self._window.review_page.lock_filename_field_checkbox.setChecked(True)
        self.update_review_operator_guidance()

    def update_review_operator_guidance(self) -> None:
        """Explain the next safe Review step without competing with operation status."""

        spans = self.selection_spans()
        can_confirm = write_questions.click_can_confirm_tags(
            self._window._user_settings, bulk=bool(spans and spans.count > 1)
        )
        if not spans or spans.first is None:
            message = (
                run_words.APPLY_MAY_WRITE()
                if can_confirm
                else (
                    "Select a proposal. Approve records your decision and writes nothing; the "
                    "approved changes are written from the bar below, after one confirmation."
                )
            )
        elif spans.count > 1:
            approved = self.approved_count(spans)
            message = (
                f"{spans.count} selected · {approved} approved. Approve records them; the bar "
                "below writes every approved change."
            )
            if can_confirm and approved == spans.count:
                message = f"{message} {run_words.APPLY_MAY_WRITE()}"
        else:
            item = self._window.review_queue_controller.review_item_at_row(spans.first)
            if hint := _written_proposal_hint(item):
                page = self._window.review_page
                page.filename_disagreement_actions.hide()
                page.review_operator_guidance.setText(hint)
                return
            message = (
                (
                    "Approved · the filename/path change waits in the bar below."
                    if self._window.review_fields_controller.selected_target_path_has_change()
                    else "Approve to save your choices for this track."
                    if item.effective_change_state == "no_changes"
                    else "Approved · Apply in the bar below writes at once, with verified backup "
                    "and Undo."
                    if write_questions.immediate_apply(self._window._user_settings)
                    else run_words.APPLY_MAY_WRITE()
                    if can_confirm
                    else review_text.APPROVED_HINT()
                )
                if item.review_state == ReviewState.APPROVED.value
                else (
                    run_words.DECISION_HINT()
                    if (
                        self._window.review_selection.candidate_has_metadata_changes
                        or (item.matching_proposal and item.review_state == ReviewState.REQUIRED)
                        or self._window.review_fields_controller.selected_target_path_has_change()
                    )
                    # 0.8.65: it said approval was unnecessary, and the row could only wait.
                    else review_text.QUEUE_NOTHING_TO_CHANGE()
                )
            )
        page = self._window.review_page
        filename_conflict = False
        if spans.count == 1 and spans.first is not None:
            item = self._window.review_queue_controller.review_item_at_row(spans.first)
            filename_conflict = review_item_requires_identity_recheck(item)
            if filename_conflict:
                message = filename_disagreement_guidance(item)
            elif review_item_requires_album_recheck(item):
                message = (
                    "Album recheck recommended · use More > Recheck the selected albums for "
                    "more research, or explicitly Approve the metadata choices shown."
                )
            if alias_note := filename_artist_alias_guidance(item):
                message = f"{message} {alias_note}"
            if not page.warning_panel.isHidden():
                message = (
                    run_words.CHECK_BEFORE()
                    if page.title_warning and not page.lock_title_field_checkbox.isChecked()
                    else page.change_warning.text()
                )

        page.filename_disagreement_actions.setVisible(filename_conflict)
        if filename_conflict:
            keep_name = page.lock_filename_field_checkbox.isChecked()
            kept_message = "The file name will be kept when you approve this track."
            if keep_name:
                message = f"{message} {kept_message}"
            page.filename_disagreement_approve.setEnabled(page.approve_button.isEnabled())
            page.filename_disagreement_approve.setToolTip(
                "Approve the proposed tags for this track."
                if page.approve_button.isEnabled()
                else self._window.writer_lease_controller.review_read_only_hint("approve")
                or (
                    "Wait for Review to read the track before approving."
                    if self._selection_loading
                    or self._window.review_queue_controller._review_rows_predate_write
                    else "Approve is waiting for an actionable proposal and an available writer."
                )
            )
            page.filename_disagreement_keep.setEnabled(
                page.lock_filename_field_checkbox.isEnabled() and not keep_name
            )
            page.filename_disagreement_keep.setToolTip(
                kept_message
                if keep_name
                else "Keep the current file name when you approve the tags."
                if page.filename_disagreement_keep.isEnabled()
                else "Wait for the current Review task before keeping the file name."
            )
            page.filename_disagreement_research.setEnabled(
                page.research_selected_review_action.isEnabled()
            )
            page.filename_disagreement_research.setToolTip(
                "Run research again for this track."
                if page.filename_disagreement_research.isEnabled()
                else "Research again needs a current proposal and an available research lane."
            )
        # 0.8.x (unreleased, part X5): a read-only window says so first (its first sentence:
        # the decision area is short; the buttons' tooltips and the banner say the rest).
        # 0.8.65: the automation server records the decisions of a window connected to it.
        lease = self._window.writer_lease_controller
        read_only = lease.review_read_only_hint("approve")
        editor = self._window.review_page.review_inline_values
        if editor.target is not None and not editor.note.text().strip():
            message = review_text.REVIEW_EDIT_NOTE()
        if read_only and lease.tool_server_connected():
            message = (
                f"{message} {_SERVER_RECORDS}"
                if spans.count <= 1 or self.several_as_is_count(spans)
                else f"{spans.count} selected · {_SERVER_RECORDS_ONE}"
            )
        elif read_only:
            message = review_status_words(read_only) + " Decisions are refused here."
        self._window.review_page.review_operator_guidance.setText(message)

    def update_file_write_actions(self) -> None:
        page = self._window.review_page
        # 0.8.62: the selection's ranges and counts (a ``Path`` and a record per selected row,
        # three times over, before).
        spans = self.selection_spans()
        selection = bool(spans)
        selection_count = spans.count
        conflict = self.selection_conflicts_with_background_work(spans)
        cancellable_artwork_discovery = bool(
            self._window._cover_art_thread is not None
            and self._window._cover_art_operation == "discovery"
            and self._window._cover_art_cancellation is not None
        )
        available = (
            not self._window._safe_mode
            and (
                not self._window._has_active_job(
                    ignore_identification=True,
                    ignore_library_processing=True,
                    ignore_automatic_plex=True,
                )
                or cancellable_artwork_discovery
            )
            and not conflict
        )
        queueable_apply = bool(
            self._window._file_mutation_thread is not None
            and write_questions.immediate_apply(self._window._user_settings)
            and selection_count == 1
            and not conflict
        )
        approved_selection = selection and self.approved_count(spans) == selection_count
        # 0.7.80: the rows shown predate the last change; writes wait for the refresh.
        held = self._window.review_queue_controller._review_rows_predate_write
        page.apply_file_changes_button.setEnabled(
            (available or queueable_apply)
            and approved_selection
            and not held
            # 0.8.33: Apply writes the shown candidate: it waits while the row is read.
            and self.shows_selection(spans)
        )
        page.apply_file_changes_button.setText("Apply")
        page.delete_review_files_button.setEnabled(
            bool(selection)
            and selection_count <= 256
            and available
            and self._window._library_delete_thread is None
            and not held
        )
        page.delete_review_files_button.setText(
            f"Remove {selection_count:,} selected…" if selection else "Remove files…"
        )
        bulk_available = available and approved_selection and selection_count >= 2 and not held
        page.bulk_apply_button.setEnabled(bulk_available)
        if held and selection:
            page.apply_file_changes_button.setToolTip(REVIEW_REFRESH_HOLD_TEXT)
            page.bulk_apply_button.setToolTip(REVIEW_REFRESH_HOLD_TEXT)
        elif not selection:
            page.apply_file_changes_button.setToolTip(
                "Select one approved Review row to prepare an exact Apply preview."
            )
            page.bulk_apply_button.setToolTip(run_words.RUN_TIP())
        else:
            page.apply_file_changes_button.setToolTip(
                "This exact track is still being processed; select another row or retry when "
                "the active file completes."
                if conflict
                else (
                    "Queue this approved file behind the active write and continue reviewing."
                    if queueable_apply
                    else run_words.APPLY_MAY_WRITE()
                    if approved_selection
                    and write_questions.click_can_confirm_tags(
                        self._window._user_settings, bulk=selection_count > 1
                    )
                    else "Apply the complete selection when every selected proposal is approved."
                )
            )
            page.bulk_apply_button.setToolTip(
                "One selected track is still being processed; deselect it or retry after its "
                "active read completes."
                if conflict
                else (run_words.RUN_TIP())
            )
        if hint := review_apply_hint(self._window.writer_lease_controller):
            for button in (page.apply_file_changes_button, page.bulk_apply_button):
                if button.isEnabled():
                    button.setToolTip(hint)
        page.undo_file_changes_button.setEnabled(
            not self._window._safe_mode
            and (
                self._window._last_file_receipt is not None
                or self._window.full_auto_controller.last_run is not None
            )
            and not self._window._has_active_job(
                ignore_identification=True, ignore_cover_discovery=True
            )
        )
        page.undo_bulk_file_changes_button.setEnabled(
            not self._window._safe_mode
            and self._window._last_bulk_file_receipt is not None
            and not self._window._has_active_job(
                ignore_identification=True, ignore_cover_discovery=True
            )
        )
        page.undo_file_menu_action.setEnabled(page.undo_file_changes_button.isEnabled())
        page.undo_bulk_menu_action.setEnabled(page.undo_bulk_file_changes_button.isEnabled())
        if hasattr(self._window.history_controller, "undo_file_transaction_button"):
            self._window.history_controller.undo_file_transaction_button.setEnabled(
                page.undo_file_changes_button.isEnabled()
            )
            self._window.history_controller.undo_bulk_file_transaction_button.setEnabled(
                page.undo_bulk_file_changes_button.isEnabled()
            )
        # 0.8.5: the apply bar's Apply waits like the other writes; More's labels follow.
        self._window.review_queue_controller.render_review_apply_bar()
        self.sync_review_menu_actions()

    @Slot()
    def analyze_selected_review_cohort(self) -> None:
        page = self._window.review_page
        spans = self.selection_spans()
        if spans.count < 2:
            page.cohort_analysis_status.setText(review_text.REVIEW_ALBUM_GROUP_CHOOSE())
            return
        # Freeze the mapping before handing work to the worker. It never reads a widget.
        rows = tuple(page.review_model.rows)
        items = tuple(self._window._review_items)
        factory = self._window._session_factory

        def compare(_progress: Progress) -> AlbumCohortAnalysis:
            ids = tuple(items[rows[row]].inventory_record_id for row in spans.rows())
            return CollectionCohortService(factory).infer_scope(AlbumCohortScope(ids))

        page.cohort_analysis_status.setText(review_text.REVIEW_ALBUM_GROUP_READING())
        page._cohort_dialog.show()

        def start() -> None:
            self._album_read.start("album_group", compare)

        self._album_read.replace_when_idle(start)

    @Slot(str, str)
    def _album_read_failed(self, _phase: str, _error: str) -> None:
        page = self._window.review_page
        page.cohort_evidence_model.removeRows(0, page.cohort_evidence_model.rowCount())
        page.cohort_analysis_status.setText(review_text.REVIEW_ALBUM_GROUP_RETRY())

    @Slot(str, object)
    def _show_album_analysis(self, _phase: str, analysis: object) -> None:
        page = self._window.review_page
        if not isinstance(analysis, AlbumCohortAnalysis):
            self._album_read_failed(_phase, "")
            return
        scope = analysis.scope
        cohorts = analysis.cohorts
        page.cohort_evidence_model.removeRows(0, page.cohort_evidence_model.rowCount())
        for cohort in cohorts:
            proposals: list[str] = []
            for label, consensus in (
                ("album artist", cohort.album_artist),
                ("track total", cohort.track_total),
                ("disc total", cohort.disc_total),
                ("date", cohort.date),
                ("genre", cohort.genre),
            ):
                if consensus is not None:
                    proposals.append(
                        f"{label} {consensus.value} "
                        f"({consensus.support}/{consensus.observations}, {consensus.method})"
                    )
            issues = "; ".join(issue.summary for issue in cohort.issues) or "None"
            album_label = cohort.members[0].album or cohort.key
            member_count = QStandardItem()
            member_count.setData(len(cohort.members), Qt.ItemDataRole.DisplayRole)
            row = (
                QStandardItem(album_label),
                member_count,
                QStandardItem("; ".join(proposals) or "No supported consensus"),
                QStandardItem(issues),
            )
            for item in row:
                item.setEditable(False)
            page.cohort_evidence_model.appendRow(list(row))
        noun = "cohort" if len(cohorts) == 1 else "cohorts"
        page.cohort_analysis_status.setText(
            f"{len(cohorts)} {noun} from {len(scope.inventory_record_ids)} selected rows · "
            f"{len(analysis.excluded_inventory_record_ids)} excluded · evidence only; "
            "unselected library tracks were not searched"
        )

    @Slot()
    def research_selected_review_group(self) -> None:
        selected = sorted(
            self._window.review_page.review_table.selectionModel().selectedRows(),
            key=lambda index: index.row(),
        )
        if not selected:
            return
        self._window._research_paths = tuple(
            Path(self._window.review_queue_controller.review_item_at_row(index.row()).path)
            for index in selected
        )
        self.start_review_deep_research(self._window._research_paths)

    @Slot()
    def recheck_selected_original_albums(self) -> None:
        """Run optional album Deep Research without replacing the primary approval action."""

        page = self._window.review_page
        selected = sorted(
            page.review_table.selectionModel().selectedRows(),
            key=lambda index: index.row(),
        )
        paths = tuple(
            Path(
                self._window.review_queue_controller.review_item_at_row(index.row()).path
            ).absolute()
            for index in selected
            if review_item_requires_album_recheck(
                self._window.review_queue_controller.review_item_at_row(index.row())
            )
        )
        if not paths:
            page.review_action_status.setText(
                "No selected proposal currently has an album-recheck recommendation"
            )
            return
        page.review_action_status.setText(
            f"Album recheck accepted · preparing {plural(len(paths), 'selected proposal')}…"
        )
        page.review_action_status.repaint()
        self.start_review_deep_research(paths, purpose="selected original albums")

    @Slot()
    def audit_current_proposal_original_albums(self) -> None:
        self._prepare_queue_recheck("original albums")

    @Slot()
    def recheck_filename_conflicting_proposals(self) -> None:
        self._prepare_queue_recheck("filename-conflicting proposals")

    def _prepare_queue_recheck(self, purpose: _QueueRecheck) -> None:
        status = self._window.review_page.review_action_status
        if self._queue_recheck.busy:
            status.setText("A Review queue recheck is already preparing its list of proposals.")
            return
        factory = self._window._session_factory

        def prepare(progress: Progress) -> tuple[Path, ...]:
            progress(0, 0, "Preparing the recheck · reading current Review proposals…")
            with factory() as session:
                queue = IdentificationReviewRepository(session).list_full_queue()
            paths: dict[Path, None] = {}
            total = len(queue)
            for start in range(0, total, 1024):
                batch = tuple(queue[start : start + 1024])
                if purpose == "filename-conflicting proposals":
                    matches = ready_filename_conflicts(batch)
                else:
                    # Research cannot re-derive reviewer-supplied or written-twin values.
                    matches = tuple(
                        item
                        for item in batch
                        if item.review_state
                        in {ReviewState.REQUIRED.value, ReviewState.APPROVED.value}
                        and not carries_exact_values(item.provider)
                    )
                paths.update(dict.fromkeys(Path(item.path) for item in matches))
                checked = start + len(batch)
                progress(
                    checked,
                    total,
                    f"Checked {checked:,} of {total:,} Review proposals for the recheck…",
                )
            return tuple(paths)

        status.setText(f"Preparing the recheck for {purpose}…")
        self._queue_recheck.start(purpose, prepare)

    @Slot(str, int, int, str)
    def _show_queue_recheck_progress(
        self, _purpose: str, _done: int, _total: int, text: str
    ) -> None:
        self._window.review_page.review_action_status.setText(text)

    @Slot(str, object)
    def _start_queue_recheck(self, purpose: str, result: object) -> None:
        paths = cast(tuple[Path, ...], result)
        if not paths:
            self._window.review_page.review_action_status.setText(
                "No Ready metadata proposals conflict with explicit Artist - Title filenames"
                if purpose == "filename-conflicting proposals"
                else "No current proposals need an original-album recheck"
            )
            return
        self.start_review_deep_research(paths, purpose=purpose)

    @Slot(str, str)
    def _queue_recheck_failed(self, _purpose: str, reason: str) -> None:
        self._window.review_page.review_action_status.setText(
            f"The Review proposals could not be checked. {safe_status_error(reason)}"
        )

    def start_review_deep_research(
        self,
        paths: tuple[Path, ...],
        *,
        purpose: str = "original albums",
    ) -> bool:
        page = self._window.review_page
        if self._window._reject_start_while_busy():
            page.review_action_status.setText(
                "Album recheck not started · another foreground task is active; finish or "
                "cancel it, then retry."
            )
            self.update_review_decision_actions()
            return False
        if not self._window._deep_research_settings_ready():
            message = "Enable Online Lookup and MusicBrainz in Settings before Deep Research."
            page.review_action_status.setText(message)
            self._window._show_notice_box("Deep Research unavailable", message, warning=True)
            self.update_review_decision_actions()
            return False
        # 0.8.62 (round 2): a paused research asks first, as every other entry point does.
        asked = self._window.identification_controller.ask_before_starting()
        if asked != "start":
            page.review_action_status.setText(
                "Album recheck not started · the paused research continues first."
                if asked == "continued"
                else "Album recheck not started · a research is paused; Continue it or Start over."
            )
            self.update_review_decision_actions()
            return False
        self._window._research_paths = paths
        self._window._review_research_purpose = purpose
        page.review_action_status.setText(
            f"Deep Research is rechecking {purpose} for {plural(len(paths), 'proposal')}…"
        )
        page.review_action_status.setToolTip("")
        self._window._resumable_identification_paths = ()
        self._window.identification_controller.start_identification_paths(
            paths,
            self._window._user_settings,
            mode="deep_research",
        )
        self.update_review_decision_actions()
        return True

    @Slot(int)
    def on_candidate_choice_changed(self, _index: int) -> None:
        if self.selected_count() == 1:
            self.on_review_selection_changed()

    def show_review_candidate(self, item: ReviewQueueItem, candidate: CandidateRecord) -> None:
        """Show one candidate of the selected row: from the selection read that brought it, or
        read here (0.8.33: the desktop application reads it off the GUI thread first)."""

        load, self._candidate_load = self._candidate_load, None
        if (
            load is None
            or load.path != item.path
            or load.details is None
            or load.details.candidate_id != candidate.id
        ):
            settings = self._window._user_settings
            load = read_review_selection(
                self._window._session_factory,
                generation=self._selection_generation,
                path=item.path,
                candidate_id=candidate.id,
                confidence_threshold=confidence_threshold_of(settings),
                calibrated_meters=settings.research_confidence_routing == "calibrated",
                settings=settings,
            )
        self._render_candidate(item, candidate, load)

    def open_selected_write(self) -> None:
        selection = self._window.review_selection
        spans = self.selection_spans()
        if spans.count != 1 or spans.first is None or not selection.applied_operation:
            return
        row = self._window.review_queue_controller.review_item_at_row(spans.first)
        if row.top_candidate_id == selection.candidate_id and not row.apply_undone:
            self._window.activity_controller.focus_operation(selection.applied_operation)

    def _render_candidate(
        self, item: ReviewQueueItem, candidate: CandidateRecord, load: ReviewSelectionLoad
    ) -> None:
        """Show one candidate of the selected row from a selection read (0.8.33: the reads of
        the dossier, the why, the approval, the tags, the roots and the cover are the read's)."""

        page = self._window.review_page
        self._window.review_selection.render_epoch += 1
        target = page.review_inline_values.target
        if target is not None and (
            target.path != Path(item.path)
            or target.candidate_id != candidate.id
            or self.selected_count() != 1
        ):
            page.review_inline_values.close()
        details = load.details
        if details is not None and details.candidate_id != candidate.id:
            details = None
        dossier = None if details is None else details.dossier
        why: WhyDocument | None = None if dossier is None or details is None else details.why
        approval = None if dossier is None or details is None else details.approval
        if dossier is None:
            self.clear_review_selection()
            return
        self._shown_approval = (item, candidate.id, approval)
        written = (
            item.candidate_status == "applied"
            and not item.apply_undone
            and item.top_candidate_id == candidate.id
        )
        selection = self._window.review_selection
        selection.applied_summary = applied_summary(item, load.matched_tags) if written else ""
        selection.applied_operation = load.applied_operation if written else None
        page.review_written_button.setVisible(bool(selection.applied_operation))

        self.update_review_proposal_header(item, candidate=candidate)
        self._window.review_workspace.reading_song.hide()
        show_part(self._window.review_workspace.metadata_proposal, True)
        preserve_artwork = bool(
            self._window.review_selection.review_path == Path(item.path)
            and self._window.review_selection.candidate_id == candidate.id
        )
        if not preserve_artwork:
            self._window.artwork_lookup_controller.invalidate_artwork_selection()
        self._window.review_selection.review_path = Path(item.path)
        page.review_filename_value.setText(Path(item.path).name)
        page.review_path_value.setText(str(Path(item.path).parent))
        self._window.review_selection.candidate_id = candidate.id
        self._window.review_selection.cover_art_release_id = candidate.provider_release_id
        page.current_title_value.setText(item.current_title or "—")
        page.proposed_title_value.setText(candidate.title)
        page.current_artist_value.setText(item.current_artist or "—")
        page.proposed_artist_value.setText(candidate.artist)
        page.current_album_value.setText(item.current_album or "—")
        page.proposed_album_value.setText(candidate.album or "—")
        page.current_date_value.setText(item.current_date or "—")
        current_tags = current_tags_or_row(load.current_tags, item.current_genre)
        self._window.review_selection.current_tags = current_tags
        self._window.review_selection.album_artist_keeps = load.album_artist_keeps
        self._window.review_selection.artist_spelling = load.artist_spelling
        for current_label, current_value in (
            (
                page.current_genre_value,
                item.current_genre,
            ),
            (
                page.current_composer_value,
                current_tags.composer,
            ),
            (
                page.current_producer_value,
                current_tags.producer,
            ),
            (
                page.current_publisher_value,
                current_tags.publisher,
            ),
        ):
            current_label.setText(current_value or "—")
        if page.review_inline_values.target is None:
            self._window.review_fields_controller.restore_field_locks_from_approval(
                item, candidate, approval
            )
            self._window.review_fields_controller.refresh_review_field_presentation(item, candidate)
        page.original_release_value.setText(
            candidate.original_release_date
            or candidate.release_date
            or review_text.DETAIL_UNKNOWN()
        )
        # 0.8.62: a plugin's proposal carries its origin badge, in words (never a colour).
        badge = badge_of(candidate.provider, candidate.query_summary)
        recorded = why is not None and why.origin == "recorded" and not badge
        edition = candidate.edition
        if recorded and edition:
            edition = display_edition(edition)
        page.edition_value.setText(edition or review_text.DETAIL_NO_EDITION())
        page.provider_value.setText(badge or candidate.provider)
        page.provider_value.setAccessibleDescription(PLUGIN_REVIEW_REASON if badge else "")
        page.provider_value.setToolTip(PLUGIN_REVIEW_REASON if badge else "")
        page.source_value.setText(candidate.source_url or review_text.DETAIL_NO_SOURCE())
        self._window.review_selection.links = build_review_links(
            title=candidate.title,
            artist=candidate.artist,
            source_url=candidate.source_url,
        )
        page.open_provider_source_button.setEnabled(
            self._window.review_selection.links.source_url is not None
        )
        page.open_provider_source_button.setToolTip(
            review_text.DETAIL_LINK_OPEN()
            if self._window.review_selection.links.source_url
            else review_text.DETAIL_LINK_NONE()
        )
        page.search_musicbrainz_button.setEnabled(True)
        page.search_discogs_button.setEnabled(True)
        if not preserve_artwork:
            page.cover_art_search_progress.finish("Cancelled", candidate_count=0)
            page.cover_art_metadata_status.setToolTip("")
        cover_blocker = self._window._blocking_job_key(
            ignore_identification=True, ignore_library_processing=True
        )
        cover_art_available = bool(
            candidate.artist
            and (candidate.album or candidate.title)
            and self._window._user_settings.online_lookup_enabled
            and cover_blocker is None
            and not self._window._background_processing_conflicts((Path(item.path),))
        )
        page.lookup_cover_art_button.setEnabled(cover_art_available)
        page.lookup_cover_art_button.setToolTip(
            review_text.DETAIL_LOOKUP_HINT()
            if cover_art_available
            else review_text.DETAIL_ENABLE()
            if not self._window._user_settings.online_lookup_enabled
            else review_text.DETAIL_CHOOSE()
            if not (candidate.artist and (candidate.album or candidate.title))
            else waits_for(cover_blocker or "the background read of this file")
        )
        self._window.artwork_lookup_controller.update_reviewer_artwork_actions()
        if not preserve_artwork:
            page.cover_art_metadata_status.setText(
                review_text.DETAIL_AVAILABLE()
                if cover_art_available
                else review_text.DETAIL_REQUIRES()
            )
        if not self._window.artwork_lookup_controller.restore_shared_artwork_proposal(
            item, candidate
        ):
            self._window.artwork_lookup_controller.schedule_changed_album_artwork_lookup(
                item, candidate
            )
        self._window.review_fields_controller.refresh_target_path_preview(
            item, candidate, roots=load.roots
        )
        self._window.review_fields_controller.sync_review_row_state(item)
        self._window.artwork_lookup_controller.render_current_cover_art(Path(item.path), load.cover)
        self.show_review_why(item, candidate, why, load.ai_evidence, load.recognition_evidence)
        page.evidence_model.removeRows(0, page.evidence_model.rowCount())
        for evidence in map(display_evidence, dossier.evidence):
            source_label, kind_label = (
                evidence_labels(evidence.source, evidence.kind)
                if recorded
                else (evidence.source, evidence.kind.replace("_", " "))
            )
            page.evidence_model.appendRow(
                [
                    QStandardItem(
                        review_text.DETAIL_SUPPORTS()
                        if evidence.supports
                        else review_text.DETAIL_CONFLICTS()
                    ),
                    QStandardItem(source_label),
                    QStandardItem(kind_label),
                    QStandardItem(f"{evidence.weight:.0%}"),
                    QStandardItem(
                        format_duration_mentions(
                            # A rule_conflict summary names rules by their setting label.
                            plain_rule_text(display_cue(evidence.kind, evidence.summary)),
                            self._window._user_settings.duration_display,
                        )
                    ),
                    QStandardItem(
                        display_date(evidence.retrieved_at.date())
                        if viewing_draft()
                        else evidence.retrieved_at.date().isoformat()
                    ),
                ]
            )

    def clear_review_selection(self) -> None:
        self._sync_cover_choice(None)
        page = self._window.review_page
        page.review_written_button.hide()
        self._window.review_selection.applied_summary = ""
        self._window.review_selection.applied_operation = None
        page.review_inline_values.close()
        if self._gemini is not None:
            self._gemini.set_selection(None)
        if self._wikidata is not None:
            self._wikidata.set_selection(None)
        self._shown_approval = None
        self._window.review_workspace.reading_song.hide()
        show_part(self._window.review_workspace.metadata_proposal, True)
        self._window.artwork_lookup_controller.invalidate_artwork_selection()
        self._window.review_fields_controller.reset_field_locks()
        self._window.review_selection.review_path = None
        self._window.review_selection.candidate_id = None
        self._window.review_selection.cover_art_release_id = None
        self._window.review_selection.candidates = []
        self._window.review_selection.links = None
        self._window.review_selection.current_tags = None
        self._window.review_selection.album_artist_keeps = {}
        self._window.review_selection.artist_spelling = None
        self._window.review_selection.candidate_has_metadata_changes = False
        page.review_filename_value.setText(review_text.DETAIL_SELECT())
        page.cover_images[0] = QImage()
        page.review_path_value.setText("—")
        page.target_path_preview_value.setProperty("filenameWouldChange", None)
        page.target_path_preview_value.setProperty("targetPathChanged", None)
        self._window.review_fields_controller.set_comparison_pair_changed(
            page.review_path_value, changed=False
        )
        page.current_cover_art_preview.clear()
        page.current_cover_art_preview.setText(review_text.DETAIL_SELECT())
        page.current_cover_art_preview.setEnabled(False)
        page.current_cover_art_preview.unsetCursor()
        page.current_cover_art_status.setText(review_text.DETAIL_NO_FILE())
        self._window.artwork_lookup_controller.render_proposed_cover_art(None, approved=False)
        page.review_candidate_combo.blockSignals(True)
        page.review_candidate_combo.clear()
        page.review_candidate_combo.blockSignals(False)
        page.review_candidate_combo.setEnabled(False)
        for label in (
            page.current_title_value,
            page.proposed_title_value,
            page.current_artist_value,
            page.proposed_artist_value,
            page.current_album_value,
            page.proposed_album_value,
            page.current_album_artist_value,
            page.proposed_album_artist_value,
            page.current_track_value,
            page.proposed_track_value,
            page.current_disc_value,
            page.proposed_disc_value,
            page.current_date_value,
            page.proposed_date_value,
            page.current_genre_value,
            page.proposed_genre_value,
            page.current_composer_value,
            page.proposed_composer_value,
            page.current_producer_value,
            page.proposed_producer_value,
            page.current_publisher_value,
            page.proposed_publisher_value,
            page.original_release_value,
            page.edition_value,
            page.provider_value,
            page.source_value,
            page.target_path_preview_value,
        ):
            label.setText("—")
        for proposed_label in (
            page.proposed_title_value,
            page.proposed_artist_value,
            page.proposed_album_value,
            page.proposed_album_artist_value,
            page.proposed_track_value,
            page.proposed_disc_value,
            page.proposed_date_value,
            page.proposed_genre_value,
            page.proposed_composer_value,
            page.proposed_producer_value,
            page.proposed_publisher_value,
        ):
            self._window.review_fields_controller.set_comparison_pair_changed(
                proposed_label, changed=False
            )
        self._window.review_fields_controller.set_comparison_pair_changed(
            page.target_path_preview_value, changed=False
        )
        page.evidence_model.removeRows(0, page.evidence_model.rowCount())
        page.artwork_thumbnail_list.clear()
        self._window._artwork_discovery = None
        self._window.review_selection.artwork_candidate = None
        page.cover_art_metadata_status.setText("Select one release-backed candidate.")
        page.cover_art_metadata_status.setToolTip("")
        page.approve_button.setText(review_text.APPROVE())
        page.approve_and_apply_button.setText(review_text.QUEUE_APPROVE_APPLY())
        page.reject_button.setText(review_text.KEEP_IS())
        page.approve_button.setEnabled(False)
        page.approve_and_apply_button.setEnabled(False)
        page.reject_button.setEnabled(False)
        page.keep_unresolved_action.setEnabled(False)
        page.keep_unresolved_action.setText(review_text.QUEUE_SET_ASIDE(quantity="0"))
        page.approve_values_action.setEnabled(False)
        page.review_letters_action.setEnabled(False)
        page.analyze_cohort_button.setEnabled(False)
        page.research_selected_review_action.setEnabled(False)
        page.recheck_selected_albums_action.setEnabled(False)
        page.group_tools_button.setEnabled(True)
        page.open_provider_source_button.setEnabled(False)
        page.search_musicbrainz_button.setEnabled(False)
        page.search_discogs_button.setEnabled(False)
        page.lookup_cover_art_button.setEnabled(False)
        page.view_full_artwork_button.setEnabled(False)
        self._window.artwork_lookup_controller.update_reviewer_artwork_actions()
        self.update_review_operator_guidance()
        self.update_file_write_actions()
        self._window.library_actions_controller.update_filename_rename_action()
        self.refresh_reviewer_decision_panel()
        if hasattr(self._window.review_page, "review_proposal_title"):
            self.update_review_proposal_header(None)

    def refresh_reviewer_decision_panel(self) -> None:
        """Show the selected tracks' reviewer decisions (0.7.71); after every selection render.

        0.8.33: a selection read of the desktop application brings them (read on its worker)."""

        panel = getattr(self._window.review_page, "reviewer_decision_panel", None)
        if panel is None:
            return
        load = self._rendering_load
        if (
            load is not None
            and (load.decisions is not None or load.decisions_error is not None)
            and load.decision_paths
        ):
            paths = self._window.reviewer_decisions_controller.review_decision_paths()
            if paths == load.decision_paths:
                panel.show_read(paths, load.decisions, load.decisions_error)
                return
        panel.refresh()

    def open_selected_review_link(
        self, link_kind: Literal["source", "musicbrainz", "discogs"]
    ) -> None:
        """Open one selected, prevalidated link only after an explicit user click."""
        links = self._window.review_selection.links
        if links is None:
            return
        match link_kind:
            case "source":
                url = links.source_url
            case "musicbrainz":
                url = links.musicbrainz_search_url
            case "discogs":
                url = links.discogs_search_url
        if url is not None:
            QDesktopServices.openUrl(QUrl(url))
