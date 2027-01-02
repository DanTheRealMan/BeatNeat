"""Review's page: every widget of the Review workspace, built once and owned here.

``ReviewPage`` builds Review (``ReviewWorkspace``, which stays on the window as
``window.review_workspace``) in four panels and keeps each widget as its attribute
(``window.review_page.review_table``):

* **The list column** (``_build_queue_column``): 0.8.58 (Review option D) the filters rail and
  the state segment's wiring, the list's toolbar (the search box, "/" focuses it; the count; the
  Columns menu), the chips of the chosen filters, the proposal table (every sortable column,
  Title to Integrity shown, the others in the Columns menu), the floating bulk bar, the other
  lists (damaged files, your decisions, the intake inbox, the kept tracks) behind the list,
  the cohort evidence window and the group tools menu; the list/proposal split and its
  remembered position.
* **The proposal** (``_build_proposal_panel``): its header, the candidate picker, the file and the
  before/after comparison with the field locks, release facts and confidence, the current and
  proposed covers with the reviewer's own cover, and the evidence drawer.
* **The decision row** (``_build_decision_row``): the guidance, Approve and its menu, Keep as is,
  Skip, More (the selection's writes, research, recovery) at the foot of the right column, and
  the apply bar at the bottom of Review.
* **The tour's examples** (``_build_tour_samples``, ``stage_*``): the inert apply bar, Activity row
  and write confirmation the guided tour shows.

The widgets' behaviour lives in the Review controllers and the window: this module builds and
connects. Every objectName is the one the tour, Help and the tests use.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QSignalBlocker, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QAction, QImage, QPixmap, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QSizePolicy,
    QTableView,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.saved_view_repository import SavedViewRepository
from beatneat.db.ui_state_repository import (
    ReviewColumnsStateRepository,
    ReviewRailStateRepository,
    ReviewSplitState,
    ReviewSplitStateRepository,
    ReviewWhyState,
    ReviewWhyStateRepository,
)
from beatneat.domain.saved_views import ReviewViewLayout, ViewLayout
from beatneat.messages import viewing_draft
from beatneat.providers.lastfm_top_tags import (
    LASTFM_TAGS_ATTRIBUTION_HOLD,
    lastfm_tags_attribution_ready,
)
from beatneat.ui import messages_pages as picker_words
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import ask_at_click
from beatneat.ui.action_icons import action_icon, mark_write_action
from beatneat.ui.artwork_search_panel import ArtworkSearchProgressPanel
from beatneat.ui.damaged_sources_panel import DamagedSourcesPanel
from beatneat.ui.design_system import install_review_row_painting, link_split_button
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.inbox_look import SubPage
from beatneat.ui.inbox_page import InboxPage
from beatneat.ui.lastfm_cover_credit import LastFmCoverCredit
from beatneat.ui.library_workspace import TrackDetailValue
from beatneat.ui.local_choices import SearchCombo
from beatneat.ui.page_parts import show_part
from beatneat.ui.review_bulk import ReviewBulkBar
from beatneat.ui.review_cover_strip import ReviewCoverStrip
from beatneat.ui.review_facets import valid_facets
from beatneat.ui.review_fields_controller import NOW_COLUMN, PROPOSED_COLUMN
from beatneat.ui.review_genre_chips import ReviewGenreChips
from beatneat.ui.review_hover_card import ReviewHoverController
from beatneat.ui.review_inline_values import ReviewInlineValues
from beatneat.ui.review_items import SKIP_TOOLTIP
from beatneat.ui.review_kept_view import ReviewKeptView
from beatneat.ui.review_keys import with_key
from beatneat.ui.review_progress import ReviewProgressLine
from beatneat.ui.review_queue_index import (
    CONFIDENCE_COLUMN,
    DURATION_COLUMN,
    REVIEW_COLUMNS,
    STATE_COLUMN,
)
from beatneat.ui.review_queue_model import (
    REVIEW_HEADERS,
    REVIEW_HIDDEN_COLUMNS,
    REVIEW_VISUAL_ORDER,
    ReviewQueueModel,
)
from beatneat.ui.review_rail import ReviewFilterChipRow, ReviewFiltersRail
from beatneat.ui.review_selection_reads import COVER_TILE_SIZE
from beatneat.ui.review_why_panel import ReviewWhyPanel
from beatneat.ui.review_workspace import (
    REVIEW_EVIDENCE_FIT,
    REVIEW_QUEUE_FIT,
    ButtonActionMirror,
    ReviewWorkspace,
)
from beatneat.ui.reviewer_decisions import (
    MAXIMUM_TRACKS as REVIEWER_DECISION_TRACKS,
)
from beatneat.ui.reviewer_decisions import ReviewerDecisionPanel, ReviewerDecisionsView
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.table_fit import add_fit_action, fitter_for, show_column
from beatneat.ui.table_widgets import (
    CheckableHeaderView,
    EmptyStateOverlay,
    PersistentTableBehavior,
    SelectionCheckBoxTableView,
    attach_empty_state,
)
from beatneat.ui.tools_open_audio import open_mood_readings
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_text import BREAK_MARK, breakable_at_separators
from beatneat.ui.window_widgets import (
    ArtworkStatusLabel,
    InteractiveArtworkLabel,
    MatchScoreBar,
    review_section_label,
    two_column_grid,
)
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout
from beatneat.ui.write_confirmation import SAMPLE_CONFIRMATION, WriteConfirmationPanel

if TYPE_CHECKING:
    pass

QueueReadState = Literal["loading", "failed", "ready"]

# The proposal list's pages behind the hidden tab bar (0.8.58): the proposals, then the other
# lists the rail and the state segment open.
PROPOSALS_PAGE = 0
DAMAGED_PAGE = 1
DECISIONS_PAGE = 2
INBOX_PAGE = 3
KEPT_PAGE = 4
# Each other list's title in the header above it.
_LIST_TITLES = {
    DAMAGED_PAGE: words.QUEUE_DAMAGED,
    DECISIONS_PAGE: words.HOME_DECISIONS,
    INBOX_PAGE: words.QUEUE_INTAKE,
    KEPT_PAGE: words.WHY_KEPT,
}
_LIST_PAGES = {"damaged": DAMAGED_PAGE, "decisions": DECISIONS_PAGE, "inbox": INBOX_PAGE}


class _FloatFollower(QObject):
    """Places the bulk bar again when the list's panel or table changes size."""

    def __init__(self, page: ReviewPage) -> None:
        super().__init__(page._window)
        self._page = page

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in {QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Move}:
            self._page.place_bulk_bar()
        return False


@dataclass(frozen=True, slots=True)
class _SessionsOnly:
    """What the reviewer-decision list operation reads through: the database's sessions."""

    session_factory: Any


class _EvidenceLocation(TrackDetailValue):
    """Break folder paths and recording IDs for display. Copy the original value."""

    def setText(self, text: str) -> None:
        self.value = text
        self.setToolTip(text)
        super().setText(breakable_at_separators(text).replace("-", "-" + BREAK_MARK))


def _evidence_buttons(buttons: list[QWidget]) -> QLayout:
    if not viewing_draft():
        return two_column_grid(buttons)
    row = WrappingRowLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    for button in buttons:
        row.addWidget(button)
    return row


class ReviewStatusLabel(QLabel):
    """Only reserve footer room while there is a decision result to display.

    ``revision`` counts the texts set (0.8.64): a selection shown later than a message was set
    can tell whether the message came after its read was asked for.

    0.8.65: it shows whatever it is given. A running Apply's progress goes to Review's progress
    line at the bottom, with the amber Apply bar, because the controller sends it there and
    not here; the label does not guess from a text's shape which texts are progress (a text
    ending in an ellipsis, such as the artwork lookup's, is often not)."""

    def __init__(self) -> None:
        super().__init__()
        self.revision = 0
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.hide()

    def setText(self, text: str) -> None:
        self.revision += 1
        super().setText(text)
        self.setVisible(bool(text))

    def clear(self) -> None:
        self.setText("")


class ReviewPage(WindowController):
    """Builds the Review workspace's widgets in panels and owns them."""

    queue_read_state: QueueReadState
    _queue_overlay: EmptyStateOverlay

    # Assigned by tuple unpacking or in a loop: declared for mypy.
    current_album_artist_value: QLabel
    current_album_value: QLabel
    current_artist_value: QLabel
    current_composer_value: QLabel
    current_date_value: QLabel
    current_disc_value: QLabel
    current_genre_chips: ReviewGenreChips
    current_genre_value: QLabel
    current_producer_value: QLabel
    current_publisher_value: QLabel
    current_title_value: QLabel
    current_track_value: QLabel
    lock_album_artist_field_checkbox: QCheckBox
    lock_album_field_checkbox: QCheckBox
    lock_artist_field_checkbox: QCheckBox
    lock_composer_field_checkbox: QCheckBox
    lock_date_field_checkbox: QCheckBox
    lock_disc_field_checkbox: QCheckBox
    lock_filename_field_checkbox: QCheckBox
    lock_genre_field_checkbox: QCheckBox
    lock_producer_field_checkbox: QCheckBox
    lock_publisher_field_checkbox: QCheckBox
    lock_title_field_checkbox: QCheckBox
    lock_track_field_checkbox: QCheckBox
    proposed_album_artist_value: QLabel
    proposed_album_value: QLabel
    proposed_artist_value: QLabel
    proposed_composer_value: QLabel
    proposed_date_value: QLabel
    proposed_disc_value: QLabel
    proposed_genre_chips: ReviewGenreChips
    proposed_genre_value: QLabel
    proposed_producer_value: QLabel
    proposed_publisher_value: QLabel
    proposed_title_value: QLabel
    proposed_track_value: QLabel
    review_evidence_confidence: QLabel
    review_evidence_confidence_meter: MatchScoreBar
    review_filename_value: QLabel
    review_genre_choice_note: QLabel
    review_inline_values: ReviewInlineValues
    review_progress: ReviewProgressLine
    target_path_preview_value: QLabel

    def _load_review_split(self) -> ReviewSplitState:
        try:
            with self._window._session_factory() as session:
                return ReviewSplitStateRepository(session).load()
        except Exception:  # an unreadable database keeps the default 3:1 and the ribbon
            return ReviewSplitState()

    def _save_review_split(self, update: Callable[[ReviewSplitState], ReviewSplitState]) -> None:
        # Interface state, not a setting: a read-only window keeps it unsaved.
        try:
            with self._window._session_factory.begin() as session:
                repository = ReviewSplitStateRepository(session)
                repository.save(update(repository.load()))
        except Exception:
            return

    def _load_review_columns(self) -> frozenset[int]:
        """The columns the list hides: the user's Columns menu choice (0.8.58), else the
        defaults. Title always shows (it holds the select-all box)."""

        try:
            with self._window._session_factory() as session:
                saved = ReviewColumnsStateRepository(session).load(column_count=REVIEW_COLUMNS)
        except Exception:  # an unreadable database keeps the defaults
            saved = None
        hidden = REVIEW_HIDDEN_COLUMNS if saved is None else saved
        return frozenset(hidden) - {REVIEW_VISUAL_ORDER[0]}

    def _save_review_columns(self) -> None:
        """Remember the columns the Columns menu hides (interface state, not a setting: a
        read-only window keeps it unsaved)."""

        hidden = frozenset(self._review_hidden_columns)
        try:
            with self._window._session_factory.begin() as session:
                ReviewColumnsStateRepository(session).save(hidden, column_count=REVIEW_COLUMNS)
        except Exception:
            return

    def _restore_review_rail(self, rail: ReviewFiltersRail) -> None:
        """Open the list on the left as it was left: its folded groups, its entries and its
        tick Show all filters."""

        try:
            with self._window._session_factory() as session:
                self._review_rail_saved = ReviewRailStateRepository(session).load()
        except Exception:  # an unreadable database opens every group
            self._review_rail_saved = frozenset(), {}, False
        self._review_rail_saver = ThreadPoolExecutor(1, thread_name_prefix="review-rail")
        rail.set_letter_count(
            self._window._user_settings.review_garbled_letters, None, failed=False
        )
        rail.restore_layout(*self._review_rail_saved)
        self._keep_saved_filters()

    @Slot()
    def _keep_saved_filters(self) -> None:
        """The list keeps the entries of the filters the person saved, also with nothing in
        them."""

        with suppress(Exception), self._window._session_factory() as session:
            self.review_filters_rail.keep_saved(
                key
                for saved in SavedViewRepository(session).listing("review")
                if isinstance(saved.view.layout, ReviewViewLayout)
                for key in saved.view.layout.facets
            )

    def save_review_rail(self, closing: bool) -> None:
        """Remember the folded groups, the entries and the tick (interface state, not a setting: a
        read-only window keeps it unsaved). A fold is saved off the GUI thread in the desktop
        application: a run that writes may hold the database for a while."""

        state = self.review_filters_rail.layout_state()
        if state == self._review_rail_saved:
            return
        self._review_rail_saved = state
        factory = self._window._session_factory

        def save() -> None:
            with suppress(Exception), factory.begin() as session:
                ReviewRailStateRepository(session).save(*state)

        if closing or not getattr(self._window, "_defer_startup_work", False):
            save()
        else:
            self._review_rail_saver.submit(save)

    def set_review_column_shown(self, column: int, shown: bool) -> None:
        """Show or hide one of the list's columns (the Columns menu) and remember it."""

        if column == REVIEW_VISUAL_ORDER[0] or not 0 <= column < REVIEW_COLUMNS:
            return
        if shown:
            self._review_hidden_columns.discard(column)
        else:
            self._review_hidden_columns.add(column)
        show_column(self.review_table, column, shown)
        self._save_review_columns()

    def _save_review_split_share(self, share: float) -> None:
        self._save_review_split(lambda state: replace(state, queue_share=share))

    def _read_reviewer_decisions(self, paths: Sequence[Path]) -> Mapping[str, Any]:
        """``review.decisions.list`` of the selected tracks, open ones only (the decision
        panel's read; the operation needs only the database, not the automation service)."""

        from beatneat.automation.reviewer_decision_operations import (
            ReviewerDecisionOperations,
        )

        operations = ReviewerDecisionOperations(
            cast(Any, _SessionsOnly(self._window._session_factory))
        )
        return operations.list_decisions(
            paths=list(paths[:REVIEWER_DECISION_TRACKS]),
            statuses=["active", "stale"],
            limit=1000,
        )

    def _load_review_why(self) -> ReviewWhyState:
        try:
            with self._window._session_factory() as session:
                return ReviewWhyStateRepository(session).load()
        except Exception:  # an unreadable database keeps the defaults
            return ReviewWhyState()

    def _save_review_why(self, update: Callable[[ReviewWhyState], ReviewWhyState]) -> None:
        # Interface state, not a setting: a read-only window keeps it unsaved.
        try:
            with self._window._session_factory.begin() as session:
                repository = ReviewWhyStateRepository(session)
                repository.save(update(repository.load()))
        except Exception:
            return

    def _save_review_why_section(self, key: str, opened: bool) -> None:
        field = {"steps": "steps_open", "evidence": "evidence_open", "rules": "rules_open"}.get(key)
        if field is not None:
            self._save_review_why(lambda state: replace(state, **{field: opened}))

    def _save_review_why_expanded(self, expanded: bool) -> None:
        try:
            with self._window._session_factory.begin() as session:
                ReviewWhyStateRepository(session).save_expanded(expanded)
        except Exception:  # a read-only window keeps its own fold unsaved
            return

    @Slot()
    def open_saved_review_filters(self) -> None:
        from beatneat.ui.saved_view_services import SavedViewServices
        from beatneat.ui.saved_views_dialog import SavedViewsDialog

        window = self._window
        queue = window.review_queue_controller
        current = ReviewViewLayout.model_validate(
            {
                "source": "review",
                "text": self.review_search_box.text(),
                "state": window._review_state_filter,
                "facets": tuple(queue.review_facets),
            }
        )
        services = SavedViewServices(window)
        dialog = SavedViewsDialog(
            window,
            current,
            invoke=services.invoke,
            apply=self._apply_saved_review_filters,
            writable=services.writable,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(self._keep_saved_filters)
        dialog.open()

    def _apply_saved_review_filters(self, layout: ViewLayout) -> None:
        if not isinstance(layout, ReviewViewLayout):
            raise ValueError("Open Tracks or Albums views in Library.")
        queue = self._window.review_queue_controller
        facets = set(layout.facets)
        if valid_facets(facets) != facets:
            raise ValueError("This preset uses a Review filter unavailable in this version.")
        with QSignalBlocker(self.review_search_box):
            self.review_search_box.setText(layout.text)
        queue.set_review_facets(facets)
        queue.set_review_state_filter(layout.state)

    def _review_filtered(self) -> bool:
        return (
            bool(self.review_search_box.text().strip())
            or (getattr(self._window, "_review_state_filter", "all") != "all")
            or bool(self._window.review_queue_controller.review_facets)
        )

    def set_queue_read_state(self, state: QueueReadState) -> None:
        """An empty model can outlast a read. Refresh its overlay even without a row change."""

        if self.queue_read_state == "failed":
            self.review_filter_count.setToolTip("")
        self.queue_read_state = state
        self.review_filter_count.setAccessibleDescription(
            words.QUEUE_LOADING_HINT() if state == "loading" else ""
        )
        if state == "loading":
            self.review_filter_count.setText(words.QUEUE_LOADING())
        elif state == "failed":
            self.review_filter_count.setText(words.QUEUE_LOAD_FAILED())
        self.refresh_empty_detail()
        self._queue_overlay.refresh()

    def refresh_empty_detail(self) -> None:
        """Keep the inspector in step with the queue, even before its first row."""
        if self.queue_read_state == "loading":
            text = words.QUEUE_LOADING()
        elif self.queue_read_state == "failed":
            text = words.QUEUE_LOAD_FAILED()
        elif self._window._review_items:
            text = self._review_empty_message()
        elif self._empty_queue():
            text = f"{run_words.NOTHING_TO_DECIDE()} {words.DETAIL_NO_PROPOSALS()}"
        else:
            text = words.QUEUE_LOADING()
        self.review_empty_state.setText(text)
        self.review_empty_state.setAccessibleName(text)
        self.review_empty_state.setToolTip("")
        self._update_prompt()

    def _empty_queue(self) -> bool:
        return (
            self.queue_read_state == "ready"
            and not self._window._review_items
            and not self._window.review_queue_controller._review_rows_predate_write
        )

    def _update_prompt(self) -> None:
        workspace = self._window.review_workspace
        available = self.review_model.rowCount() > 0 and self.queue_read_state not in {
            "loading",
            "failed",
        }
        empty = self._empty_queue()
        show_part(self.review_filter_count, not empty)
        show_part(self.clear_review_filter_button, not empty and self._review_filtered())
        workspace.choose_heading.setText(
            run_words.NOTHING_TO_DECIDE() if empty else run_words.CHOOSE_SONG()
        )
        workspace.start_first.setText(
            (
                words.LIBRARY_SCAN()
                if self._window.scope_model.rowCount()
                else words.LIBRARY_ADD_FOLDER()
            )
            if empty
            else run_words.START_FIRST()
        )
        workspace.start_first.setEnabled(available or empty)
        show_part(workspace.start_first, available or empty)
        show_part(workspace.walk_hint, available)
        workspace.choose_help.setText(
            run_words.CHOOSE_HELP()
            if available
            else words.DETAIL_NO_PROPOSALS()
            if empty
            else self.review_empty_state.text()
        )

    def _start_first(self) -> None:
        if self._empty_queue():
            action = "scan" if self._window.scope_model.rowCount() else "add_folder"
            self._window.library_page.handle_pipeline_action(action)
            return
        if (
            self.review_model.rowCount()
            and not self._window.review_selection_controller.selected_count()
        ):
            self.review_table.setFocus(Qt.FocusReason.OtherFocusReason)
            self.review_table.selectRow(0)

    def _review_empty_message(self) -> str:
        """5A: what an empty queue says: the filter that hides every proposal, or that nothing
        waits (never while the queue is still being read)."""

        if self.queue_read_state != "ready":
            return ""
        if not self._window._review_items:
            return run_words.NO_PROPOSALS() if self._empty_queue() else ""
        words = self.review_search_box.text().strip()
        if words:
            return f"No proposals match '{words}'."
        if self._window.review_queue_controller.review_facets:
            return "No proposals match these filters."
        if self._review_filtered():
            return "No proposals in this state."
        return ""

    def build_page(self) -> QWidget:
        """Build Review: the queue column, the proposal, the decision row, the tour's examples."""

        page, group_menu = self._build_queue_column()
        from beatneat.ui.review_album_controller import ReviewAlbumController

        self.albums = ReviewAlbumController(self._window)
        self.album_covers_link = self.albums.link
        self._build_proposal_panel(page, group_menu)
        self._build_decision_row(page, group_menu)
        page.start_first.clicked.connect(self._start_first)
        scope = self._window.scope_model
        for signal in (scope.rowsInserted, scope.rowsRemoved, scope.modelReset):
            signal.connect(self._update_prompt)
        page.show_selection_summary(False, empty=True)
        self._build_tour_samples(page)
        return page

    def _build_queue_column(self) -> tuple[ReviewWorkspace, QMenu]:
        """The workspace and its queue column: tabs, state chips, filters, the proposal table, the
        cohort evidence window and the group tools menu (returned for the panels that add to it)."""

        # 0.8.5: the evidence drawer opens by itself only with "Always show evidence".
        page = ReviewWorkspace(
            show_evidence=self._window._user_settings.review_evidence_drawer == "always"
        )
        self._window.review_workspace = page
        # 0.8.14: the queue takes three quarters of Review and the
        # proposal one quarter until the user drags the divider; the dragged position is
        # remembered (interface state) and wins from then on.
        split = self._load_review_split()
        page.set_queue_share(split.queue_share)
        page.split_changed.connect(self._save_review_split_share)
        # 0.8.58 (option D): the pipeline band is gone; Identify more… opens Library with the
        # tracks ready for provider lookup (the band's Identify step).
        page.identify_requested.connect(lambda: self._window.library_page.handle_pipeline_stage(3))
        page.documentation_requested.connect(self._window.navigation_controller.show_documentation)
        # The filters rail and the state segment (``ui/review_rail.py``); the segment shows the
        # state Review opens on (the setting "Review opens on").
        self.review_filters_rail = page.filters_rail
        self.review_state_segment = page.state_segment
        page.state_segment.set_current(getattr(self._window, "_review_state_filter", "all"))
        page.filters_rail.facet_toggled.connect(
            self._window.review_queue_controller.toggle_review_facet
        )
        page.filters_rail.list_requested.connect(self.show_review_list)
        page.filters_rail.save_button.clicked.connect(self.open_saved_review_filters)
        self._restore_review_rail(page.filters_rail)
        page.filters_rail.layout_kept.connect(self.save_review_rail)
        # 0.7.40: the queue has two sections: the proposals, and the damaged sources retained
        # for manual review (with or without a proposal).
        # 0.8.58: the queue's sections are no tabs: the proposals list, and behind it the other
        # lists the rail opens (damaged files, your decisions, the inbox) and the kept tracks the
        # state segment's Kept shows; the header above one of them goes back to the proposals.
        self.review_list_header = QWidget()
        self.review_list_header.setObjectName("reviewListHeader")
        list_header = QHBoxLayout(self.review_list_header)
        list_header.setContentsMargins(0, 0, 0, 0)
        list_header.setSpacing(8)
        self.review_list_back_button = QPushButton(words.QUEUE_BACK())
        self.review_list_back_button.setObjectName("reviewListBackButton")
        self.review_list_back_button.setProperty("kind", "quiet")
        self.review_list_back_button.setProperty("actionIcon", "none")
        self.review_list_back_button.setAccessibleName(words.QUEUE_BACK_NAME())
        self.review_list_back_button.setToolTip("Back to the proposal list.")
        self.review_list_back_button.clicked.connect(self.show_proposals_list)
        list_header.addWidget(self.review_list_back_button)
        self.review_list_title = QLabel("")
        self.review_list_title.setObjectName("reviewListTitle")
        list_header.addWidget(self.review_list_title, 1)
        self.review_list_header.hide()
        page.queue_layout.addWidget(self.review_list_header)
        self.review_queue_tabs: QTabWidget = QTabWidget()
        self.review_queue_tabs.setObjectName("reviewQueueTabs")
        self.review_queue_tabs.setAccessibleName("Review queue sections")
        self.review_queue_tabs.setDocumentMode(True)
        self.review_queue_tabs.tabBar().hide()
        # Its focus would go to the hidden bar, and Tab would end there.
        self.review_queue_tabs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        proposals_tab = QWidget()
        proposals_tab.setObjectName("reviewProposalsTab")
        queue_column = QVBoxLayout(proposals_tab)
        queue_column.setContentsMargins(0, 0, 0, 0)
        queue_column.setSpacing(8)
        self.damaged_sources_panel: DamagedSourcesPanel = DamagedSourcesPanel(
            lambda: DocumentationLinkButton(
                "damaged-sources", self._window.navigation_controller.show_documentation
            ),
            session_factory=self._window._session_factory,
        )
        self.damaged_sources_panel.show_in_library_requested.connect(
            self._window.review_queue_controller._show_damaged_source_in_library
        )
        self.damaged_sources_panel.open_proposal_requested.connect(
            self._window.review_queue_controller.open_source_proposal
        )
        self.review_queue_tabs.addTab(proposals_tab, words.QUEUE_PROPOSALS())
        self.review_queue_tabs.addTab(self.damaged_sources_panel, words.QUEUE_DAMAGED_SOURCES())
        self.review_queue_tabs.setTabToolTip(
            1, "Damaged sources retained for manual review; never written automatically."
        )
        # 0.7.71 (part C): every reviewer decision, stale first (review.decisions.*).
        self.reviewer_decisions_view: ReviewerDecisionsView = ReviewerDecisionsView(
            self._window._create_ui_automation_service,
            session_factory=self._window._session_factory,
            documentation_button=lambda: DocumentationLinkButton(
                "reviewer-decisions", self._window.navigation_controller.show_documentation
            ),
        )
        # 0.8.23: its reconcile joins the activity strip.
        self._window.register_tool_job(self.reviewer_decisions_view.job)
        self.reviewer_decisions_view.open_track_requested.connect(
            self._window.reviewer_decisions_controller.open_decision_track
        )
        self.reviewer_decisions_view.decisions_changed.connect(
            self._window.reviewer_decisions_controller.on_decision_list_changed
        )
        self.review_queue_tabs.addTab(
            self.reviewer_decisions_view, words.ACTIVITY_FILTER_DECISIONS()
        )
        self.review_queue_tabs.setTabToolTip(
            2,
            "Reviewer decisions (keep, hold, values, chosen or rejected release, cover), stale "
            "first: revoke, reconcile, open the track.",
        )
        self.review_queue_tabs.currentChanged.connect(
            self._window.reviewer_decisions_controller.on_review_queue_tab_changed
        )
        from beatneat.application.inbox_rules import InboxRules
        from beatneat.ui.inbox_settings import context
        from beatneat.ui.navigation_map import Workspace

        def inbox_settings(path: Path | None) -> None:
            self._window._open_documented_setting("library", "intakeFoldersEdit")
            panel = self._window.settings_workspace.inbox_panel
            if panel is not None and path in panel.paths:
                panel.tabs.setCurrentIndex(panel.paths.index(path) + 1)

        def inbox_setup() -> None:
            inbox_settings(None)
            if (panel := self._window.settings_workspace.inbox_panel) is not None:
                panel.add.click()

        def inbox_choice(path: Path, key: str) -> None:
            inbox_settings(path)
            workspace = self._window.settings_workspace
            panel = workspace.inbox_panel
            if panel is not None and panel.folder == path and key in panel.rows:
                workspace.reveal(panel.rows[key])

        def inbox_runs(runs: Sequence[Mapping[str, Any]]) -> None:
            self._window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
            self._window.activity_workspace.show_inbox_runs(
                runs,
                self._window._create_ui_automation_service,
                writable=context(self._window).may_write,
            )

        self.intake_inbox = InboxPage(
            InboxRules(self._window._session_factory),
            context(self._window),
            self._window._create_ui_automation_service,
            settings=inbox_settings,
            open_choice=inbox_choice,
            setup=inbox_setup,
            refresh_context=lambda: context(self._window),
            activity=inbox_runs,
        )
        self.intake_inbox.waits_changed.connect(self.set_inbox_waits)
        self.intake_inbox.proposal_requested.connect(
            self._window.review_queue_controller.open_source_proposal
        )
        self.intake_inbox.back_requested.connect(self.show_proposals_list)
        self.intake_inbox.library_requested.connect(
            self._window.reviewer_decisions_controller.show_path_in_library
        )
        intake_tab = self.review_queue_tabs.addTab(self.intake_inbox, words.QUEUE_INBOX())
        self.review_queue_tabs.currentChanged.connect(
            lambda index: self.intake_inbox.reload() if index == intake_tab else None
        )
        # 0.9.10: the Mood tool shows and confirms the measured moods; Back returns to Review.
        self.review_mood_button = QPushButton(words.TOOL_MOOD_FROM_REVIEW())
        self.review_mood_button.setObjectName("reviewMoodMeasurements")
        self.review_mood_button.setAccessibleName(words.TOOL_MOOD_FROM_REVIEW_NAME())
        self.review_mood_button.setMinimumHeight(24)
        self.review_mood_button.clicked.connect(
            lambda _checked=False: open_mood_readings(self._window.tools_wiring)
        )
        # 0.8.58: the tracks kept as they are (the state segment's Kept).
        self.review_kept_view: ReviewKeptView = ReviewKeptView(
            self._window._session_factory,
            background=lambda: self._window._defer_startup_work,
        )
        self.review_kept_view.show_in_library_requested.connect(
            self._window.reviewer_decisions_controller.show_path_in_library
        )
        self.review_kept_view.activity_requested.connect(self._window._open_apply_history)
        self.review_kept_view.undo_requested.connect(self._window.review_queue_controller.undo_keep)
        self.review_queue_tabs.addTab(self.review_kept_view, "Kept")
        self.review_queue_tabs.currentChanged.connect(self._review_list_changed)
        page.queue_layout.addWidget(self.review_queue_tabs, 1)

        review_filter_bar = WrappingRowLayout()
        review_filter_bar.setSpacing(8)
        self.review_search_box: QLineEdit = QLineEdit()
        self.review_search_box.setObjectName("reviewSearchBox")
        self.review_search_box.setAccessibleName("Filter Review proposals by text")
        self.review_search_box.setPlaceholderText(picker_words.REVIEW_SEARCH_TRACKS())
        self.review_search_box.setToolTip(
            with_key(
                "search",
                "Search",
                "the file name, artist, title, album, provider, state and integrity",
            )
        )
        enable_search_clear(self.review_search_box)
        # 0.8.34: the desktop application filters once typing pauses (review_filter_typed).
        self.review_search_box.textChanged.connect(
            self._window.review_queue_controller.review_filter_typed
        )
        self.review_search_box.setMinimumWidth(112)
        search_policy = self.review_search_box.sizePolicy()
        search_policy.setHorizontalStretch(1)
        self.review_search_box.setSizePolicy(search_policy)
        review_filter_bar.addWidget(self.review_search_box)
        review_filter_bar.let_shrink(self.review_search_box)
        self.review_filter_count: QLabel = QLabel("0 proposals")
        self.review_filter_count.setObjectName("reviewFilterCount")
        self.review_filter_count.setAccessibleName("Filtered Review proposal count")
        self.review_filter_count.setProperty("typeStyle", "caption")
        review_filter_bar.addWidget(self.review_filter_count)
        self.clear_review_filter_button: QPushButton = QPushButton(words.LIBRARY_CLEAR_FILTERS())
        self.clear_review_filter_button.setObjectName("clearReviewFilterButton")
        self.clear_review_filter_button.setAccessibleName(words.QUEUE_CLEAR())
        self.clear_review_filter_button.setProperty("kind", "quiet")
        self.clear_review_filter_button.setToolTip(
            "Clear the search, the state and every filter of the rail."
        )
        self.clear_review_filter_button.clicked.connect(
            self._window.review_queue_controller.clear_review_filters
        )
        review_filter_bar.addWidget(self.clear_review_filter_button)
        review_filter_bar.addWidget(self.review_mood_button)
        self.review_columns_button: QPushButton = QPushButton(words.LIBRARY_COLUMNS())
        self.review_columns_button.setObjectName("reviewColumnsButton")
        self.review_columns_button.setProperty("kind", "quiet")
        self.review_columns_button.setProperty("actionIcon", "none")
        self.review_columns_button.setAccessibleName(words.QUEUE_CHOOSE_COLUMNS())
        self.review_columns_button.setToolTip(
            "Show or hide columns: Evidence, State, File and Provider are here."
        )
        self.review_columns_button.clicked.connect(self._show_columns_menu_below_button)
        review_filter_bar.addWidget(self.review_columns_button)
        queue_column.addLayout(review_filter_bar)
        # The chips of the rail's chosen filters, each with ✕ (0.8.58).
        self.review_filter_chip_row = ReviewFilterChipRow()
        self.review_filter_chip_row.removed.connect(
            lambda key: self._window.review_queue_controller.toggle_review_facet(key, False)
        )
        queue_column.addWidget(self.review_filter_chip_row)
        self.warning_notice = QWidget()
        notice = QHBoxLayout(self.warning_notice)
        notice.setContentsMargins(0, 0, 0, 0)
        self.warning_count = QLabel()
        self.warning_count.setTextFormat(Qt.TextFormat.PlainText)
        self.warning_count.setWordWrap(True)
        notice.addWidget(self.warning_count, 1)
        self.show_warnings = QPushButton(words.SHOW_WARNINGS())
        self.show_warnings.clicked.connect(self._window.review_queue_controller.show_warning_rows)
        notice.addWidget(self.show_warnings)
        queue_column.addWidget(self.warning_notice)
        self.warning_notice.hide()

        self.review_table: SelectionCheckBoxTableView = SelectionCheckBoxTableView(review_text=True)
        self.review_table.setObjectName("reviewQueueTable")
        self.review_table.setAccessibleName(words.LIBRARY_ROW_REVIEW())
        self.review_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.review_table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        # 0.8.33 (part RA): a model over the loaded proposals, not an item per cell
        # (ui/review_queue_model.py); its column titles are the ones the standard model had.
        self.review_model: ReviewQueueModel = ReviewQueueModel(self.review_table)
        self.review_table.setModel(self.review_model)
        from beatneat.ui.local_suggestions import review_picker

        review_picker(self.review_search_box, self.review_model)
        # 0.8.36: neutral rows; the State column is a StateBadge and the
        # Confidence column carries the slim confidence bar. 5A: an empty queue says why.
        # 0.8.58: the bar is followed by its word (Confident, Needs review).
        install_review_row_painting(
            self.review_table,
            confidence_column=CONFIDENCE_COLUMN,
            state_column=STATE_COLUMN,
            confidence_word=self._window.review_queue_controller.confidence_word,
            integrity_column=DURATION_COLUMN,
        )
        # 0.8.58 (option D): neutral rows on the surface, no row numbers.
        self.review_table.setAlternatingRowColors(False)
        self.review_table.verticalHeader().hide()
        self.queue_read_state = "loading"
        self._queue_overlay = attach_empty_state(
            self.review_table,
            self._review_empty_message,
        )
        self.review_header: CheckableHeaderView = CheckableHeaderView(
            self.review_table, auto_toggle_parent=False, coalesce_input_paints=True
        )
        self.review_header.setObjectName("reviewTableHeader")
        self.review_header.setToolTip(
            "Click a column title to sort; drag a boundary to resize the column. Right-click to "
            "choose the columns."
        )
        self.review_table.setHorizontalHeader(self.review_header)
        self.review_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.review_header.setStretchLastSection(False)
        self.review_header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.review_header.customContextMenuRequested.connect(self._show_columns_menu)
        review_widths = (190, 160, 190, 190, 100, 110, 90, 110, 170, 150)
        for column, width in enumerate(review_widths):
            self.review_table.setColumnWidth(column, width)
        self.review_table.verticalHeader().setDefaultSectionSize(46)
        self.review_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.review_table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.review_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.review_table.horizontalScrollBar().setSingleStep(12)
        # 0.8.14: the queue takes three quarters of Review; its table fills that width. 0.8.15:
        # its columns fit it (ui/table_fit.py).
        # 0.8.58 (option D): Title, Artist, Album, Changes, Confidence and Integrity first; the
        # Columns menu shows Evidence, State, File and Provider, and remembers what it shows.
        # The select-all box is Title's.
        for visual, logical in enumerate(REVIEW_VISUAL_ORDER):
            self.review_header.moveSection(self.review_header.visualIndex(logical), visual)
        self._review_hidden_columns: set[int] = set(self._load_review_columns())
        for logical in self._review_hidden_columns:
            self.review_header.hideSection(logical)
        self.review_header.set_checkbox_section(REVIEW_VISUAL_ORDER[0])
        PersistentTableBehavior(
            self.review_table,
            self._window._session_factory,
            table_id="review-proposal-queue",
            column_ids=REVIEW_HEADERS,
            remember_order=True,
            default_widths=review_widths,
            fit=REVIEW_QUEUE_FIT,
        )
        self._queue_viewport = self.review_table.viewport()
        self._queue_viewport.installEventFilter(self)
        self.review_header.toggled_all.connect(
            self._window.review_queue_controller.toggle_all_review_rows
        )
        self.review_table.setToolTip("Shows only persisted, sourced identification proposals.")
        queue_column.addWidget(self.review_table, 1)
        # 0.8.x (unreleased; part H): the hover card of the row under the pointer
        # (review_row_hover; ui/review_hover_card.py).
        self.review_hover: ReviewHoverController = ReviewHoverController(
            self._window, self.review_table
        )
        # 0.8.58: the floating bar of a multi-row selection, over the list's foot.
        self.review_bulk_bar: ReviewBulkBar = ReviewBulkBar(page.queue_panel)
        selection = self._window.review_selection_controller
        guard = selection.guarded_press
        self.review_bulk_bar.approve_requested.connect(
            guard(self.review_bulk_bar.approve_button, selection.approve_bulk_selection)
        )
        self.review_bulk_bar.keep_requested.connect(
            guard(self.review_bulk_bar.keep_button, selection.keep_bulk_selection)
        )
        self.review_bulk_bar.skip_requested.connect(
            guard(
                self.review_bulk_bar.skip_button,
                self._window.review_queue_controller.skip_selected_proposals,
            )
        )
        self.review_bulk_bar.album_requested.connect(selection.open_album_review_of_selection)
        self.review_bulk_bar.clear_requested.connect(self.review_table.clearSelection)
        self._float_follower = _FloatFollower(self)
        page.queue_panel.installEventFilter(self._float_follower)
        self.review_table.installEventFilter(self._float_follower)
        page.selection_summary.approve_agreeing_requested.connect(
            guard(page.selection_summary.approve_agreeing_button, selection.approve_agreeing)
        )

        self.cohort_analysis_status: QLabel = QLabel(
            "Select at least two Review rows for cohort evidence."
        )
        self.cohort_analysis_status.setObjectName("cohortAnalysisStatus")
        self.cohort_analysis_status.setWordWrap(True)

        self.cohort_evidence_model: QStandardItemModel = QStandardItemModel(0, 4, self._window)
        self.cohort_evidence_model.setHorizontalHeaderLabels(
            ["Album cohort", "Members", "Consensus proposals", "Issues"]
        )
        self.cohort_evidence_table = QTableView()
        self.cohort_evidence_table.setObjectName("cohortEvidenceTable")
        self.cohort_evidence_table.setAccessibleName("Selected album cohort evidence")
        self.cohort_evidence_table.setModel(self.cohort_evidence_model)
        self.cohort_evidence_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cohort_evidence_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.cohort_evidence_table.setMaximumHeight(150)
        cohort_header = self.cohort_evidence_table.horizontalHeader()
        cohort_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        cohort_header.setStretchLastSection(False)
        for column, width in enumerate((160, 90, 340, 220)):
            self.cohort_evidence_table.setColumnWidth(column, width)
        PersistentTableBehavior(
            self.cohort_evidence_table,
            self._window._session_factory,
            table_id="review-cohort-evidence",
            remember_order=True,
            default_widths=(160, 90, 340, 220),
        )
        self._cohort_dialog: QDialog = QDialog(self._window)
        self._cohort_dialog.setObjectName("cohortAnalysisDialog")
        self._cohort_dialog.setWindowTitle("Selected album-group analysis")
        self._cohort_dialog.resize(960, 480)
        cohort_dialog_layout = QVBoxLayout(self._cohort_dialog)
        cohort_dialog_layout.addWidget(self.cohort_analysis_status)
        cohort_dialog_layout.addWidget(self.cohort_evidence_table, 1)
        close_cohort = QPushButton("Close")
        close_cohort.clicked.connect(self._cohort_dialog.close)
        cohort_dialog_layout.addWidget(close_cohort, 0, Qt.AlignmentFlag.AlignRight)
        # 0.8.21: a push button with a menu, the size of the buttons beside it. 0.8.58: More.
        self.group_tools_button: QPushButton = QPushButton(words.MORE_MENU())
        self.group_tools_button.setObjectName("reviewGroupToolsButton")
        self.group_tools_button.setAccessibleName(words.MORE_A11Y())
        self.group_tools_button.setToolTip(
            "Apply, rename or recycle the selection, research it again, Album mode, your "
            "decisions and recovery."
        )
        self.group_tools_button.setProperty("menuButton", True)
        group_menu = QMenu(self.group_tools_button)
        self.review_album_action: QAction = QAction(words.QUEUE_REVIEW_ALBUM(), group_menu)
        self.review_album_action.setObjectName("reviewAlbumAction")
        self.review_album_action.setVisible(self._window._user_settings.review_album_mode == "on")
        self.review_album_action.triggered.connect(
            self._window.review_selection_controller.open_album_review
        )
        group_menu.addAction(self.review_album_action)
        self.analyze_cohort_button: QAction = QAction("Analyze the album group", group_menu)
        self.analyze_cohort_button.setObjectName("analyzeCohortAction")
        self.analyze_cohort_button.setEnabled(False)
        self.group_tools_button.setEnabled(False)
        self.analyze_cohort_button.triggered.connect(
            self._window.review_selection_controller.analyze_selected_review_cohort
        )
        group_menu.addAction(self.analyze_cohort_button)
        self.research_selected_review_action: QAction = QAction(words.DETAIL_RESEARCH(), group_menu)
        self.research_selected_review_action.setObjectName("researchReviewGroupAction")
        self.research_selected_review_action.triggered.connect(
            self._window.review_selection_controller.research_selected_review_group
        )
        group_menu.addAction(self.research_selected_review_action)
        self.recheck_selected_albums_action: QAction = QAction(
            words.LIBRARY_CHECK_ALBUMS(), group_menu
        )
        self.recheck_selected_albums_action.setObjectName("recheckSelectedAlbumsAction")
        self.recheck_selected_albums_action.setToolTip(
            "Run cancellable Deep Research for collection-like or uncertain album proposals. "
            "This is optional; explicit Approve and Approve & Apply choices remain available."
        )
        self.recheck_selected_albums_action.triggered.connect(
            self._window.review_selection_controller.recheck_selected_original_albums
        )
        self.recheck_selected_albums_action.setEnabled(False)
        group_menu.addAction(self.recheck_selected_albums_action)
        self.audit_original_albums_action: QAction = QAction(
            "Recheck all original albums", group_menu
        )
        self.audit_original_albums_action.setObjectName("auditOriginalAlbumsAction")
        self.audit_original_albums_action.setToolTip(
            "Deep Research every current proposal across the complete Review queue and replace "
            "collection fallbacks only when an original artist album is proven."
        )
        self.audit_original_albums_action.triggered.connect(
            self._window.review_selection_controller.audit_current_proposal_original_albums
        )
        group_menu.addAction(self.audit_original_albums_action)
        self.recheck_filename_conflicts_action: QAction = QAction(
            "Recheck filename conflicts", group_menu
        )
        self.recheck_filename_conflicts_action.setObjectName("recheckFilenameConflictsAction")
        self.recheck_filename_conflicts_action.setToolTip(
            "Deep Research every Ready proposal that disagrees with an explicit Artist - Title "
            "filename, using song length as strong corroboration."
        )
        self.recheck_filename_conflicts_action.triggered.connect(
            self._window.review_selection_controller.recheck_filename_conflicting_proposals
        )
        group_menu.addAction(self.recheck_filename_conflicts_action)
        self.review_lyrics_action: QAction = QAction("Look up lyrics…", group_menu)
        self.review_lyrics_action.setObjectName("reviewLyricsAction")
        self.review_lyrics_action.triggered.connect(self._open_review_lyrics)
        group_menu.addAction(self.review_lyrics_action)
        self.review_discogs_styles_action: QAction = QAction("Discogs styles…", group_menu)
        self.review_discogs_styles_action.setObjectName("reviewDiscogsStylesAction")
        self.review_discogs_styles_action.setEnabled(False)
        self.review_discogs_styles_action.triggered.connect(self._open_review_discogs_styles)
        group_menu.addAction(self.review_discogs_styles_action)
        self.review_lastfm_tags_action: QAction = QAction("Last.fm genre evidence…", group_menu)
        self.review_lastfm_tags_action.setObjectName("reviewLastfmTagsAction")
        self.review_lastfm_tags_action.setEnabled(False)
        self.review_lastfm_tags_action.setVisible(
            lastfm_tags_attribution_ready() and self._window._user_settings.genre_lastfm_tags
        )
        self.review_lastfm_tags_action.triggered.connect(self._open_review_lastfm_tags)
        group_menu.addAction(self.review_lastfm_tags_action)
        group_menu.addSeparator()
        self.approve_values_action: QAction = QAction(words.EDIT_VALUES_MENU(), group_menu)
        self.approve_values_action.setObjectName("approveValuesAction")
        self.approve_values_action.setToolTip(
            with_key(
                "correct",
                words.EDIT_VALUES(),
                words.EDIT_VALUES_TIP(),
            )
        )
        self.approve_values_action.triggered.connect(
            self._window.review_approvals_controller.approve_selected_values
        )
        self.approve_values_action.setEnabled(False)
        group_menu.addAction(self.approve_values_action)
        self.review_letters_action = QAction(words.LETTERS_MENU(), group_menu)
        self.review_letters_action.setObjectName("reviewLettersAction")
        self.review_letters_action.setToolTip(words.LETTERS_TIP())
        self.review_letters_action.setVisible(self._window._user_settings.review_garbled_letters)
        self.review_letters_action.setEnabled(False)
        mark_write_action(self.review_letters_action)
        self.review_letters_action.triggered.connect(
            self._window.review_approvals_controller.review_letters
        )
        group_menu.addAction(self.review_letters_action)
        self.keep_unresolved_action: QAction = QAction(
            words.QUEUE_SET_ASIDE(quantity="0"), group_menu
        )
        self.keep_unresolved_action.setObjectName("keepSelectedUnresolvedAction")
        self.keep_unresolved_action.setToolTip(
            "Dismiss the selected candidates while retaining current tags and evidence history."
        )
        self.keep_unresolved_action.triggered.connect(
            self._window.review_approvals_controller.keep_selected_unresolved
        )
        group_menu.addAction(self.keep_unresolved_action)
        # 0.8.62 (T0913): Review in a browser on this computer, with a one-time sign-in.
        self.open_review_in_browser_action: QAction = QAction(
            "Open Review in a browser…", group_menu
        )
        self.open_review_in_browser_action.setObjectName("openReviewInBrowserAction")
        self.open_review_in_browser_action.setToolTip(
            "Read and decide Review in a browser on this computer (Review in a browser in "
            "Settings). Apply stays here."
        )
        self.open_review_in_browser_action.triggered.connect(self._window.open_review_in_browser)
        group_menu.addAction(self.open_review_in_browser_action)
        self.bulk_apply_button: QPushButton = QPushButton("Bulk apply selected…", page)
        self.bulk_apply_button.setObjectName("bulkApplyButton")
        self.bulk_apply_button.setAccessibleName(
            "Apply approved changes to all selected Review rows"
        )
        self.bulk_apply_button.setToolTip(run_words.RUN_TIP())
        self.bulk_apply_button.clicked.connect(
            self._window.review_apply_controller.bulk_apply_selected_file_changes
        )
        self.bulk_apply_button.hide()
        self.undo_bulk_file_changes_button: QPushButton = QPushButton(
            "Undo the last bulk apply", page
        )
        self.undo_bulk_file_changes_button.setObjectName("undoBulkFileChangesButton")
        self.undo_bulk_file_changes_button.setAccessibleName(
            "Undo every file from the last committed Bulk Apply"
        )
        self.undo_bulk_file_changes_button.setToolTip(
            "Restore every verified backup from the most recent committed Bulk Apply."
        )
        self.undo_bulk_file_changes_button.clicked.connect(
            self._window.review_apply_controller.undo_last_bulk_file_changes
        )
        self.undo_bulk_file_changes_button.hide()
        return page, group_menu

    @Slot()
    def _open_review_lyrics(self) -> None:
        path = self._window.review_selection.review_path
        if path is None or self._window.review_selection_controller.selected_count() != 1:
            self.review_action_status.setText("Select one Review track to look up lyrics.")
            return
        from beatneat.ui.lyrics_dialog import LyricsDialog

        dialog = LyricsDialog(
            self._window._create_ui_automation_service,
            path,
            # 0.9.7 review: it writes here only; a read-only window asks at Save.
            write_blocker=self._window.reviewer_decisions_controller.local_write_blocker(
                "save the lyrics"
            ),
            parent=self._window,
        )
        dialog.changed.connect(
            lambda: self._window._queue_live_list_refresh(path, review=True, history=True)
        )
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def _open_review_discogs_styles(self) -> None:
        window = self._window
        paths = window.library_actions_controller.selected_review_paths()
        if len(paths) != 1:
            self.review_action_status.setText("Select one Review track to look up Discogs styles.")
            return
        from beatneat.ui.review_discogs_styles_dialog import ReviewDiscogsStylesDialog

        (path,) = paths
        selection = window.review_selection_controller.selection_requests

        def current() -> bool:
            return (
                not getattr(window, "_components_shut_down", False)
                and window.review_selection_controller.selection_requests == selection
                and window.library_actions_controller.selected_review_paths() == paths
            )

        def blocked() -> str | None:
            # Only at the dialog's write clicks: a read-only refusal also asks (0.9.7).
            return ask_at_click(
                window.track_menu_controller.change_blocker("files")
                or window.reviewer_decisions_controller.cover_only_write_blocker(paths)
            )

        dialog = ReviewDiscogsStylesDialog(
            window._create_ui_automation_service,
            path,
            offers_enabled=window._user_settings.genre_discogs_styles,
            selection_is_current=current,
            write_blocker=blocked,
            open_activity=window.activity_controller.focus_operation,
            parent=window,
        )
        dialog.wrote.connect(
            lambda: window._queue_live_list_refresh(path, review=True, history=True)
        )
        dialog.open()

    @Slot()
    def _open_review_lastfm_tags(self) -> None:
        window = self._window
        paths = window.library_actions_controller.selected_review_paths()
        # 0.8.65 (no silent refusals): before, each of these did nothing.
        if len(paths) != 1:
            self.review_action_status.setText("Select one Review track to look up Last.fm tags.")
            return
        if not lastfm_tags_attribution_ready():
            self.review_action_status.setText(LASTFM_TAGS_ATTRIBUTION_HOLD)
            return
        if not window._user_settings.genre_lastfm_tags:
            self.review_action_status.setText(
                "Turn on Last.fm genre evidence in Settings > Tags and names > Genres to look up "
                "Last.fm tags."
            )
            return
        from beatneat.ui.review_lastfm_tags_dialog import ReviewLastFmTagsDialog

        (path,) = paths
        selection = window.review_selection_controller.selection_requests

        def current() -> bool:
            return (
                not getattr(window, "_components_shut_down", False)
                and window._user_settings.genre_lastfm_tags
                and window.review_selection_controller.selection_requests == selection
                and window.library_actions_controller.selected_review_paths() == paths
            )

        dialog = ReviewLastFmTagsDialog(
            window._create_ui_automation_service,
            path,
            selection_is_current=current,
            parent=window,
        )
        dialog.open()

    def show_identification_proposals(self) -> None:
        self.review_queue_tabs.setCurrentIndex(0)

    # -- the list and its other lists (0.8.58) ---------------------------------------------------

    @Slot(str)
    def show_review_list(self, name: str) -> None:
        """Open one of the other lists (``damaged``, ``decisions``, ``inbox``) in the list's
        place; the header above it goes back to the proposals."""

        page = _LIST_PAGES.get(name)
        if page is None:
            return
        if page == DECISIONS_PAGE:
            self._window.reviewer_decisions_controller.show_all_reviewer_decisions()
            return
        self.review_queue_tabs.setCurrentIndex(page)

    @Slot()
    def show_proposals_list(self) -> None:
        """Back to the proposals (from another list, or from Kept)."""

        if getattr(self._window, "_review_state_filter", "all") == "kept":
            self._window.review_queue_controller.set_review_state_filter("all")
        self.review_queue_tabs.setCurrentIndex(PROPOSALS_PAGE)

    def set_inbox_waits(self, count: int) -> None:
        """One waiting count for all folders. Keep proposal and Inbox rows separate."""
        window = self._window
        window.navigation_rail.set_inbox_waits(count)
        self.review_filters_rail.set_list_count("inbox", count or None)
        window.home_workspace.set_inbox_waits(count)
        if tools := getattr(window, "tools_workspace", None):
            tools.list_page.set_inbox_waits(count)

    def open_inbox_page(self, page: SubPage) -> None:
        """Show a page of the Inbox (a new folder's steps) in its place."""

        from beatneat.ui.navigation_map import Workspace

        self._window.navigation.setCurrentRow(int(Workspace.REVIEW))
        self.review_queue_tabs.setCurrentIndex(INBOX_PAGE)
        self.intake_inbox.show_page(page)

    @Slot(int)
    def _review_list_changed(self, index: int) -> None:
        on_proposals = index == PROPOSALS_PAGE
        # The Inbox is a page of its own: its heading leads back.
        self._window.review_workspace.show_whole(index == INBOX_PAGE)
        self.review_list_header.setVisible(not on_proposals and index != INBOX_PAGE)
        title = _LIST_TITLES.get(index)
        self.review_list_title.setText(title() if title else "")
        if index == KEPT_PAGE:
            self.review_kept_view.load()
        elif getattr(self._window, "_review_state_filter", "all") == "kept":
            # Another list than Kept: the state segment shows every state again.
            self._window._review_state_filter = "all"
            self._window.review_workspace.filter_chips.set_current("all")
        self.place_bulk_bar()

    @Slot()
    def focus_review_search(self) -> None:
        """/ (a Review key): the proposal list's search box."""

        if self.review_queue_tabs.currentIndex() != PROPOSALS_PAGE:
            self.show_proposals_list()
        self.review_search_box.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.review_search_box.selectAll()

    def place_bulk_bar(self) -> None:
        """Show the bulk bar while two or more proposals are selected in the shown list."""

        bar = getattr(self, "review_bulk_bar", None)
        if bar is None or not shiboken6.isValid(bar):
            return
        if bar.sample:
            # 0.8.59: the tour's example stays over the list until its stop ends.
            bar.place(self.review_table)
            bar.show()
            return
        count = self._window.review_selection_controller.selected_count()
        wanted = (
            count >= 2
            and self.review_queue_tabs.currentIndex() == PROPOSALS_PAGE
            and not self._window.review_workspace.queue_panel.isHidden()
        )
        if wanted:
            settings = self._window._user_settings
            bar.album_button.setVisible(settings.review_album_mode == "on")
            bar.set_selection(
                count,
                keep_key="K" if settings.review_k_key == "keep" else None,
                # 0.8.62: Skip N leaves the approved ones in the next Apply; the tip says so.
                approved_pending=self._window.review_selection_controller.approved_pending_count(),
            )
            bar.place(self.review_table)
        bar.setVisible(wanted)
        if wanted:
            bar.raise_()

    def review_column_menu(self) -> QMenu:
        """Every column of the list with a check mark (Title always shows: it holds the
        select-all box), then Fit columns to the window."""

        menu = QMenu(self.review_table)
        menu.setObjectName("reviewColumnMenu")
        from beatneat.ui.local_choices import ColumnSearch, column_choice

        ColumnSearch(menu)
        header = self.review_header
        model = self.review_model
        for visual in range(header.count()):
            logical = header.logicalIndex(visual)
            title = str(model.headerData(logical, Qt.Orientation.Horizontal) or logical)
            action = column_choice(menu, self.review_table, title, logical)
            action.setObjectName(f"reviewColumnAction{logical}")

            action.setEnabled(logical != REVIEW_VISUAL_ORDER[0])
            action.toggled.connect(
                lambda shown, section=logical: self.set_review_column_shown(section, shown)
            )
        menu.addSeparator()
        add_fit_action(menu, self.review_table)
        return menu

    def _show_columns_menu(self, position: QPoint) -> None:
        self.review_column_menu().exec(self.review_header.mapToGlobal(position))

    def _show_columns_menu_below_button(self) -> None:
        button = self.review_columns_button
        self.review_column_menu().exec(button.mapToGlobal(QPoint(0, button.height())))

    def show_tag_rows(self) -> None:
        """Keep every decision, including exclusions and policy explanations, above the fold."""
        editing = self.review_inline_values.target is not None
        changed: list[tuple[QLabel, QWidget]] = []
        same: list[tuple[QLabel, QWidget]] = []
        for caption, value, pair in self.tag_rows:
            policy = pair.findChild(
                QLabel, pair.objectName().removesuffix("ComparisonPair") + "PolicyReason"
            )
            important = (
                value.property("changed") is True
                or (policy is not None and not policy.isHidden())
                or (value is self.proposed_title_value and self.title_warning)
                or (
                    value is self.target_path_preview_value
                    and self.review_path_value.property("changed") is True
                )
            )
            (changed if important else same).append((caption, pair))
        expanded = self.all_tags.isChecked()
        self.all_tags.setText(run_words.FEWER_TAGS() if expanded else run_words.ALL_TAGS())
        self.all_tags.setIcon(action_icon("caret-down" if expanded else "forward", size=12))
        self.unchanged_count.setText(run_words.UNCHANGED_TAG_COUNT(n=len(same)))
        show_part(self.tag_fold, bool(same) and not editing)
        for index, (caption, pair) in enumerate(changed + same, start=1):
            visible = index <= len(changed) or expanded or editing
            position = index if index <= len(changed) else index + 1
            for column, widget in enumerate((caption, pair)):
                self._position_tag(widget, position, column)
                show_part(widget, visible)
        self._position_tag(self.tag_fold, len(changed) + 1, 0, 2)
        show_part(self.tag_header, bool(changed) or expanded or editing)
        show_part(
            self.becomes,
            not editing
            and self.proposed_title_value.property("changed") is True
            and not self.lock_title_field_checkbox.isChecked()
            and bool(self.becomes.text()),
        )

    def _position_tag(self, widget: QWidget, row: int, column: int, span: int = 1) -> None:
        grid = self.tag_grid
        index = grid.indexOf(widget)
        if index < 0 or cast(tuple[int, ...], grid.getItemPosition(index))[0] != row:
            grid.addWidget(widget, row, column, 1, span)

    def place_cover_pair(self, chosen: bool, included: bool) -> None:
        """Moving the same widgets preserves the cover choice and its bindings."""
        layout = self._window.review_workspace.inspector_layout
        index = layout.indexOf(self.cover_pair)
        first = layout.indexOf(self.warning_panel) + 1
        if chosen != (index == first):
            layout.removeWidget(self.cover_pair)
            layout.insertWidget(
                first if chosen else layout.indexOf(self.cover_candidate_strip), self.cover_pair
            )
        self.cover_now.setText(run_words.COVER_NOW() if chosen else words.CURRENT_COVER())
        self.cover_new.setText(words.PROPOSED() if chosen else words.PROPOSED_COVER())
        show_part(self.cover_scope, chosen)
        show_part(self.compare_covers, chosen)
        self.cover_scope.setText(
            run_words.COVER_KEPT()
            if self.keep_current_artwork_checkbox.isChecked()
            else run_words.SONG_ONLY()
            if included
            else run_words.NO_EMBED()
        )
        self._size_covers(chosen)
        self.compare_covers.setEnabled(not self.cover_images[1].isNull())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._queue_viewport and event.type() in (
            QEvent.Type.Show,
            QEvent.Type.Resize,
        ):
            # Fit before the first paint. A delayed horizontal scrollbar change would resize
            # the entire viewport during the next selection, dirtying every row.
            fit = fitter_for(self.review_table)
            if fit is not None and not fit.applying:
                fit.apply()
        elif event.type() == QEvent.Type.Resize and watched is self.cover_pair:
            self._size_covers(not self.compare_covers.isHidden())
        return super().eventFilter(watched, event)

    def _size_covers(self, chosen: bool) -> None:
        edge = max(96, min(206, (self.cover_pair.width() - 12) // 2))
        size = edge if chosen else min(edge, COVER_TILE_SIZE)
        for preview, image in zip(
            (self.current_cover_art_preview, self.proposed_cover_art_preview),
            self.cover_images,
            strict=True,
        ):
            preview.setFixedSize(size, size)
            if not image.isNull():
                scaled = image.scaled(
                    size - 10,
                    size - 10,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
                preview.setPixmap(QPixmap.fromImage(scaled))

    def _compare_covers(self) -> None:
        if self._window.review_selection_controller.decision_held():
            return
        dialog = self.cover_comparison
        size = max(140, min(650, (self._window.width() - 60) // 2, self._window.height() - 190))
        for label, image, preview, status in zip(
            self.large_covers,
            self.cover_images,
            (self.current_cover_art_preview, self.proposed_cover_art_preview),
            (self.current_cover_art_status, self.proposed_cover_art_status),
            strict=True,
        ):
            label.setFixedSize(size, size)
            label.setToolTip(status.text())
            if image.isNull():
                label.setText(preview.text())
            else:
                label.setPixmap(
                    QPixmap.fromImage(
                        image.scaled(
                            size,
                            size,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.FastTransformation,
                        )
                    )
                )
        dialog.adjustSize()
        dialog.show()

    def _build_proposal_panel(self, page: ReviewWorkspace, group_menu: QMenu) -> None:
        """The proposal: header, candidate picker, file and comparison with the field locks,
        release facts and confidence, the covers and the evidence drawer."""

        inspector = page.inspector_layout
        evidence = page.evidence_layout
        # 0.8.5: the proposal's header: the song, its artist, where it is in the queue.
        proposal_header = QWidget()
        proposal_header.setObjectName("reviewProposalHeader")
        proposal_header_layout = WrappingRowLayout(proposal_header)
        proposal_header_layout.setContentsMargins(0, 0, 0, 0)
        proposal_header_layout.setSpacing(8)
        self.review_proposal_title = QLabel(words.DETAIL_SELECT())
        self.review_proposal_title.setObjectName("reviewProposalTitle")
        self.review_proposal_title.setTextFormat(Qt.TextFormat.PlainText)
        self.review_proposal_title.setWordWrap(True)
        title_policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        title_policy.setHorizontalStretch(1)
        title_policy.setHeightForWidth(True)
        self.review_proposal_title.setSizePolicy(title_policy)
        proposal_header_layout.addWidget(self.review_proposal_title)
        proposal_header_layout.let_shrink(self.review_proposal_title)
        self.review_proposal_artist = QLabel("")
        self.review_proposal_artist.setObjectName("reviewProposalArtist")
        self.review_proposal_artist.setTextFormat(Qt.TextFormat.PlainText)
        self.review_proposal_artist.setWordWrap(True)
        self.review_proposal_position = QLabel("")
        self.review_proposal_position.setObjectName("reviewProposalPosition")
        proposal_header_layout.addWidget(self.review_proposal_position)
        proposal_header_layout.addWidget(page.inspector_toggle_button)
        inspector.addWidget(proposal_header)
        self.becomes = QLabel()
        self.becomes.setObjectName("reviewBecomes")
        self.becomes.setWordWrap(True)
        self.becomes.setTextFormat(Qt.TextFormat.PlainText)
        self.becomes.hide()
        inspector.addWidget(self.becomes)
        proposal_facts = QHBoxLayout()
        proposal_facts.addWidget(self.review_proposal_artist, 1)
        self.review_proposal_confidence = QLabel()
        self.review_proposal_confidence.setObjectName("reviewProposalConfidence")
        proposal_facts.addWidget(self.review_proposal_confidence)
        inspector.addLayout(proposal_facts)
        self.review_proposal_summary = QLabel("")
        self.review_proposal_summary.setObjectName("reviewProposalSummary")
        self.review_proposal_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.review_proposal_summary.setWordWrap(True)
        self.review_proposal_summary.hide()
        inspector.addWidget(self.review_proposal_summary)
        self.review_written_button = QPushButton(words.WRITTEN_ACTIVITY())
        self.review_written_button.clicked.connect(
            self._window.review_selection_controller.open_selected_write
        )
        self.review_written_button.hide()
        inspector.addWidget(self.review_written_button)

        # 0.7.40: the selected proposal's file is a damaged source.
        self.review_damage_banner = QLabel()
        self.review_damage_banner.setObjectName("reviewDamagedSourceBanner")
        self.review_damage_banner.setAccessibleName(words.DETAIL_WARNING())
        self.review_damage_banner.setWordWrap(True)
        self.review_damage_banner.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.review_damage_banner.setProperty("tone", "danger")
        self.review_damage_banner.hide()
        inspector.addWidget(self.review_damage_banner)
        self.title_warning = False
        self.warning_panel = QFrame()
        self.warning_panel.setObjectName("reviewChangeWarning")
        warning_layout = QGridLayout(self.warning_panel)
        warning_layout.setContentsMargins(12, 8, 12, 8)
        warning_layout.setHorizontalSpacing(10)
        warning_layout.setVerticalSpacing(3)
        self.warning_heading = QLabel()
        self.warning_heading.setObjectName("reviewWarningHeading")
        self.warning_heading.setWordWrap(True)
        self.warning_icon = QLabel()
        self.warning_icon.setPixmap(action_icon("warning").pixmap(16, 16))
        warning_layout.addWidget(self.warning_icon, 0, 0)
        warning_layout.addWidget(self.warning_heading, 0, 1)
        self.change_warning = QLabel()
        self.change_warning.setWordWrap(True)
        self.change_warning.setTextFormat(Qt.TextFormat.PlainText)
        warning_layout.addWidget(self.change_warning, 1, 1)
        self.warning_panel.hide()
        inspector.addWidget(self.warning_panel)
        # Move Why and the release picker together below the changed values.
        inspector.removeWidget(page.why_panel)

        self.review_candidate_combo = SearchCombo()
        self.review_candidate_combo.setObjectName("reviewCandidateComboBox")
        self.review_candidate_combo.setAccessibleName(words.DETAIL_RELEASE())
        self.review_candidate_combo.setToolTip(words.DETAIL_CANDIDATE_TIP())
        self.review_candidate_combo.setEnabled(False)
        self.review_candidate_combo.setMinimumContentsLength(12)
        self.review_candidate_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.review_candidate_combo.currentIndexChanged.connect(
            self._window.review_selection_controller.on_candidate_choice_changed
        )
        candidate_picker_row = QWidget(page.metadata_proposal)
        candidate_picker_row.setObjectName("candidatePickerRow")
        candidate_picker_layout = QHBoxLayout(candidate_picker_row)
        candidate_picker_layout.setContentsMargins(0, 0, 0, 0)
        candidate_picker_layout.setSpacing(8)
        candidate_picker_label = QLabel(words.RELEASE_PICKER())
        candidate_picker_label.setObjectName("candidatePickerLabel")
        candidate_picker_label.setBuddy(self.review_candidate_combo)
        candidate_picker_layout.addWidget(candidate_picker_label)
        candidate_picker_layout.addWidget(self.review_candidate_combo, 1)
        evidence.addWidget(review_section_label(words.DETAIL_MATCH()))
        # 0.8.65: Tab goes from Evidence to Why's heading (and an open Why's own controls), then
        # to the release picker, in the order they are seen. Why is made with the workspace, so
        # it is linked here; otherwise its heading came 46 Tabs later.
        tab_chain = [
            page.inspector_toggle_button,
            *page.why_panel.focus_chain(),
            self.review_candidate_combo,
        ]
        for before, after in pairwise(tab_chain):
            QWidget.setTabOrder(before, after)
        # 0.7.71 (part C): the selected track's reviewer decisions; record, revoke, list.
        self.reviewer_decision_panel: ReviewerDecisionPanel = ReviewerDecisionPanel(
            self._window._create_ui_automation_service,
            paths_provider=self._window.reviewer_decisions_controller.review_decision_paths,
            selection_provider=self._window.reviewer_decisions_controller.review_decision_selection,
            record_blocker=self._window.reviewer_decisions_controller.record_decision_blocker,
            capture_record_service=self._window.reviewer_decisions_controller.capture_decision_service,
            documentation_button=lambda: DocumentationLinkButton(
                "reviewer-decisions", self._window.navigation_controller.show_documentation
            ),
            # 0.8.33 (part RA): the desktop application reads them off the GUI thread, and
            # the read needs no automation service (making one read a large cache and compiled
            # 44,000 lines while holding the GIL, which stalled the GUI thread too).
            background_reads=lambda: self._window._defer_startup_work,
            decisions_reader=self._read_reviewer_decisions,
        )
        self.reviewer_decision_panel.decisions_changed.connect(
            self._window.reviewer_decisions_controller.on_review_decision_recorded
        )
        self.reviewer_decision_panel.show_all_requested.connect(
            self._window.reviewer_decisions_controller.show_all_reviewer_decisions
        )
        # The same decision menu under More, after the set-aside action.
        group_menu.addMenu(self.reviewer_decision_panel.menu)

        file_context = QFormLayout()
        file_context.setContentsMargins(0, 0, 0, 4)
        file_context.setVerticalSpacing(2)
        self.review_path_value: QLabel = _EvidenceLocation("—") if viewing_draft() else QLabel("—")
        self.review_path_value.setObjectName("reviewPathValue")
        self.review_path_value.setAccessibleName(words.DETAIL_FOLDER_NAME())
        self.review_path_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.review_path_value.setWordWrap(True)
        file_context.addRow(words.DETAIL_FOLDER(), self.review_path_value)
        evidence.addLayout(file_context)
        (
            filename_pair,
            self.review_filename_value,
            self.target_path_preview_value,
            self.lock_filename_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Filename")
        self.review_filename_value.setObjectName("reviewFilenameValue")
        self.review_filename_value.setAccessibleName(words.DETAIL_CURRENT())
        self.target_path_preview_value.setObjectName("targetPathPreviewValue")
        self.target_path_preview_value.setAccessibleName(words.DETAIL_PROPOSED())
        self.target_path_preview_value.setToolTip(words.DETAIL_PATH_HINT())
        filename_pair.setObjectName("filenameComparisonPair")
        self.review_empty_state: QLabel = QLabel(words.DETAIL_NO_PROPOSALS())
        self.review_empty_state.setObjectName("reviewEmptyState")
        self.review_empty_state.setTextFormat(Qt.TextFormat.PlainText)
        self.review_empty_state.setAccessibleName(words.DETAIL_EMPTY())
        self.review_empty_state.setWordWrap(True)
        self.review_empty_state.setToolTip(words.DETAIL_EMPTY_HINT())
        inspector.addWidget(self.review_empty_state)
        self.tag_grid = QGridLayout()
        self.tag_grid.setVerticalSpacing(2)
        self.tag_grid.setHorizontalSpacing(8)
        self.tag_grid.setColumnStretch(1, 1)
        self.tag_header = self._window.review_fields_controller.comparison_header()
        self.tag_grid.addWidget(self.tag_header, 0, 1)
        (
            title_pair,
            self.current_title_value,
            self.proposed_title_value,
            self.lock_title_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Title")
        self.title_marker = cast(QLabel, title_pair.findChild(QLabel, "proposalChangeMarker"))
        (
            artist_pair,
            self.current_artist_value,
            self.proposed_artist_value,
            self.lock_artist_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Artist")
        (
            album_pair,
            self.current_album_value,
            self.proposed_album_value,
            self.lock_album_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Album")
        (
            album_artist_pair,
            self.current_album_artist_value,
            self.proposed_album_artist_value,
            self.lock_album_artist_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("AlbumArtist")
        (
            track_pair,
            self.current_track_value,
            self.proposed_track_value,
            self.lock_track_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Track")
        (
            disc_pair,
            self.current_disc_value,
            self.proposed_disc_value,
            self.lock_disc_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Disc")
        (
            date_pair,
            self.current_date_value,
            self.proposed_date_value,
            self.lock_date_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Date")
        (
            genre_pair,
            self.current_genre_value,
            self.proposed_genre_value,
            self.lock_genre_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Genre")
        self.current_genre_chips = ReviewGenreChips()
        self.proposed_genre_chips = ReviewGenreChips(proposed=True)
        genre_columns = cast(QGridLayout, genre_pair.layout())
        genre_columns.addWidget(self.current_genre_chips, 0, NOW_COLUMN)
        genre_columns.addWidget(self.proposed_genre_chips, 0, PROPOSED_COLUMN)
        self.review_genre_choice_note = QLabel()
        self.review_genre_choice_note.setObjectName("reviewGenreChoiceNote")
        self.review_genre_choice_note.setWordWrap(True)
        self.review_genre_choice_note.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        self.review_genre_choice_note.linkActivated.connect(
            lambda _link: self.proposed_genre_chips.restore_all()
        )
        self.review_genre_choice_note.hide()
        genre_columns.addWidget(self.review_genre_choice_note, 3, NOW_COLUMN, 1, 2)
        self.proposed_genre_chips.changed.connect(
            self._window.review_fields_controller.on_genre_choice_changed
        )
        (
            composer_pair,
            self.current_composer_value,
            self.proposed_composer_value,
            self.lock_composer_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Composer")
        (
            producer_pair,
            self.current_producer_value,
            self.proposed_producer_value,
            self.lock_producer_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Producer")
        (
            publisher_pair,
            self.current_publisher_value,
            self.proposed_publisher_value,
            self.lock_publisher_field_checkbox,
        ) = self._window.review_fields_controller.build_comparison_pair("Publisher")
        self.original_release_value: QLabel = self._window.review_fields_controller.review_value(
            "originalReleaseValue"
        )
        self.edition_value: QLabel = self._window.review_fields_controller.review_value(
            "editionValue"
        )
        self.provider_value: QLabel = self._window.review_fields_controller.review_value(
            "providerValue"
        )
        if viewing_draft():
            self.source_value: QLabel = _EvidenceLocation("—")
            self.source_value.setObjectName("sourceValue")
        else:
            self.source_value = self._window.review_fields_controller.review_value("sourceValue")
        self.tag_rows = (
            (QLabel(words.FIELD_TITLE()), self.proposed_title_value, title_pair),
            (QLabel(words.FIELD_ARTIST()), self.proposed_artist_value, artist_pair),
            (QLabel(words.FIELD_ALBUM()), self.proposed_album_value, album_pair),
            (
                QLabel(words.FIELD_ALBUM_ARTIST()),
                self.proposed_album_artist_value,
                album_artist_pair,
            ),
            (QLabel(words.FIELD_DATE()), self.proposed_date_value, date_pair),
            (QLabel(words.FIELD_TRACK()), self.proposed_track_value, track_pair),
            (QLabel(words.FIELD_DISC()), self.proposed_disc_value, disc_pair),
            (QLabel(words.FIELD_GENRE()), self.proposed_genre_value, genre_pair),
            (QLabel(words.FIELD_COMPOSER()), self.proposed_composer_value, composer_pair),
            (QLabel(words.FIELD_PRODUCER()), self.proposed_producer_value, producer_pair),
            (QLabel(words.FIELD_PUBLISHER()), self.proposed_publisher_value, publisher_pair),
            (QLabel(words.FIELD_FILENAME()), self.target_path_preview_value, filename_pair),
        )
        for index, (caption, _value, pair) in enumerate(self.tag_rows, 1):
            self.tag_grid.addWidget(caption, index, 0)
            self.tag_grid.addWidget(pair, index, 1)
        self.tag_fold = QFrame()
        self.tag_fold.setObjectName("reviewTagFold")
        fold = QHBoxLayout(self.tag_fold)
        fold.setContentsMargins(0, 3, 0, 4)
        self.all_tags = QPushButton(run_words.ALL_TAGS())
        self.all_tags.setProperty("kind", "quiet")
        self.all_tags.setCheckable(True)
        self.all_tags.toggled.connect(self.show_tag_rows)
        self.unchanged_count = QLabel()
        self.unchanged_count.setObjectName("reviewUnchanged")
        fold.addWidget(self.all_tags)
        fold.addStretch()
        fold.addWidget(self.unchanged_count)
        self.tag_grid.addWidget(self.tag_fold, len(self.tag_rows) + 1, 0, 1, 2)
        self.keep_boxes = (
            self.lock_title_field_checkbox,
            self.lock_artist_field_checkbox,
            self.lock_album_field_checkbox,
            self.lock_album_artist_field_checkbox,
            self.lock_date_field_checkbox,
            self.lock_track_field_checkbox,
            self.lock_disc_field_checkbox,
            self.lock_genre_field_checkbox,
            self.lock_composer_field_checkbox,
            self.lock_producer_field_checkbox,
            self.lock_publisher_field_checkbox,
            self.lock_filename_field_checkbox,
        )
        inspector.addLayout(self.tag_grid)
        self.review_inline_values = ReviewInlineValues(
            {
                "title": (self.proposed_title_value, self.lock_title_field_checkbox),
                "artist": (self.proposed_artist_value, self.lock_artist_field_checkbox),
                "album": (self.proposed_album_value, self.lock_album_field_checkbox),
                "album_artist": (
                    self.proposed_album_artist_value,
                    self.lock_album_artist_field_checkbox,
                ),
                "date": (self.proposed_date_value, self.lock_date_field_checkbox),
                "track": (self.proposed_track_value, self.lock_track_field_checkbox),
                "disc": (self.proposed_disc_value, self.lock_disc_field_checkbox),
                "genre": (self.proposed_genre_value, self.lock_genre_field_checkbox),
                "composer": (self.proposed_composer_value, self.lock_composer_field_checkbox),
                "producer": (self.proposed_producer_value, self.lock_producer_field_checkbox),
                "publisher": (self.proposed_publisher_value, self.lock_publisher_field_checkbox),
            },
            parent=self,
        )
        self.review_inline_values.changed.connect(
            self._window.review_selection_controller.update_inline_approval_button
        )
        self.review_inline_values.canceled.connect(
            self._window.review_approvals_controller.cancel_inline_values
        )
        inspector.addWidget(self.review_inline_values.note_row)
        inspector.addWidget(page.why_panel)
        inspector.addWidget(candidate_picker_row)
        release_summary = QWidget()
        release_summary.setObjectName("releaseEvidenceSummary")
        if viewing_draft():
            for field in (
                self.original_release_value,
                self.edition_value,
                self.provider_value,
            ):
                field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        release_summary_layout = QHBoxLayout(release_summary)
        release_summary_layout.setContentsMargins(0, 0, 0, 0)
        release_summary_layout.setSpacing(16)
        provenance = QFormLayout()
        provenance.setContentsMargins(0, 0, 0, 0)
        provenance.addRow(words.RELEASE_PICKER(), self.original_release_value)
        provenance.addRow(words.DETAIL_EDITION(), self.edition_value)
        provenance.addRow(words.DETAIL_PROVIDER(), self.provider_value)
        provenance.addRow(words.WHY_SOURCE(), self.source_value)
        release_summary_layout.addLayout(provenance, 1)
        self.review_evidence_confidence = QLabel()
        self.review_evidence_confidence.setObjectName("reviewEvidenceConfidence")
        self.review_evidence_confidence.setWordWrap(viewing_draft())
        self.review_evidence_confidence_meter = MatchScoreBar(words.DETAIL_CONFIDENCE())
        self.review_evidence_confidence_meter.setObjectName("reviewEvidenceConfidenceMeter")
        self.review_evidence_confidence_meter.hide()
        confidence = QHBoxLayout()
        confidence.setContentsMargins(0, 0, 0, 0)
        confidence.setSpacing(8)
        confidence.addWidget(self.review_evidence_confidence)
        confidence.addWidget(self.review_evidence_confidence_meter)
        confidence.addStretch()
        provenance.addRow(words.CONFIDENCE(), confidence)
        evidence.addWidget(release_summary)
        current_art_panel = QWidget()
        self.cover_pair = QWidget()
        self.cover_pair.installEventFilter(self)
        self.cover_pair.setObjectName("reviewCoverPair")
        pair_layout = QVBoxLayout(self.cover_pair)
        pair_layout.setContentsMargins(0, 4, 0, 4)
        pair_layout.addWidget(current_art_panel)
        self.cover_scope = QLabel()
        self.cover_scope.setObjectName("reviewCoverScope")
        self.cover_scope.setWordWrap(True)
        self.cover_scope.hide()
        pair_layout.addWidget(self.cover_scope)
        self.cover_images = [QImage(), QImage()]
        # Drop both full-size images on the GUI thread, before cycles reach Python's GC.
        self.destroyed.connect(self.cover_images.clear)
        self.cover_comparison = QDialog(self._window)
        self.cover_comparison.setWindowTitle(run_words.COMPARE_LARGE())
        large = QGridLayout(self.cover_comparison)
        self.large_covers = (QLabel(), QLabel())
        for i, image in enumerate(self.large_covers):
            cover_caption = words.PROPOSED_COVER() if i else words.CURRENT_COVER()
            image.setAccessibleName(cover_caption)
            image.setAlignment(Qt.AlignmentFlag.AlignCenter)
            large.addWidget(QLabel(cover_caption), 0, i)
            large.addWidget(image, 1, i)
        current_art_panel.setObjectName("currentCoverArtPanel")
        # Side by side, or one under the other in a narrow pane.
        cover_row = EqualColumnsLayout(current_art_panel)
        cover_row.setContentsMargins(0, 0, 0, 0)
        cover_row.setSpacing(12)
        current_art, proposed_art = QWidget(), QWidget()
        current_art_layout = QVBoxLayout(current_art)
        proposed_art_layout = QVBoxLayout(proposed_art)
        for cover_column in (current_art_layout, proposed_art_layout):
            cover_column.setContentsMargins(0, 0, 0, 0)
            cover_column.setSpacing(4)
        for cover_side in (current_art, proposed_art):
            cover_side.setObjectName("reviewCoverSide")
            cover_row.addWidget(cover_side)
        current_art_title = QLabel(words.CURRENT_COVER())
        self.cover_now = current_art_title
        current_art_title.setObjectName("currentCoverArtTitle")
        current_art_layout.addWidget(current_art_title)
        self.current_cover_art_preview: InteractiveArtworkLabel = InteractiveArtworkLabel(
            words.DETAIL_SELECT()
        )
        self.current_cover_art_preview.setObjectName("currentCoverArtPreview")
        self.current_cover_art_preview.setAccessibleName(words.DETAIL_ART())
        self.current_cover_art_preview.setToolTip(words.DETAIL_ART_TIP())
        self.current_cover_art_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.current_cover_art_preview.setFixedSize(COVER_TILE_SIZE, COVER_TILE_SIZE)
        self.current_cover_art_preview.setWordWrap(True)
        self.current_cover_art_preview.setEnabled(False)
        self.current_cover_art_preview.activated.connect(
            self._window.artwork_lookup_controller.show_current_cover_art_full_resolution
        )
        current_art_layout.addWidget(
            self.current_cover_art_preview, 0, Qt.AlignmentFlag.AlignHCenter
        )
        self.current_cover_art_status: QLabel = QLabel(words.DETAIL_NO_FILE())
        self.current_cover_art_status.setObjectName("currentCoverArtStatus")
        self.current_cover_art_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.current_cover_art_status.setWordWrap(True)
        current_art_layout.addWidget(self.current_cover_art_status)
        # 0.8.58 (owner): the cover's Keep box sits under the current cover, below its size,
        # as each field's Keep sits beside its current value.
        self.keep_current_artwork_checkbox: QCheckBox = QCheckBox(words.KEEP_COVER())
        self.keep_current_artwork_checkbox.setObjectName("keepCurrentArtworkCheckBox")
        self.keep_current_artwork_checkbox.setAccessibleName(words.DETAIL_KEEP())
        self.keep_current_artwork_checkbox.setToolTip(words.DETAIL_KEEP_TIP())
        self.keep_current_artwork_checkbox.setEnabled(False)
        self.keep_current_artwork_checkbox.toggled.connect(
            self._window.artwork_lookup_controller.on_keep_current_artwork_changed
        )
        current_art_layout.addWidget(
            self.keep_current_artwork_checkbox, 0, Qt.AlignmentFlag.AlignHCenter
        )
        current_art_layout.addStretch(1)
        proposed_art_title = QLabel(words.PROPOSED_COVER())
        self.cover_new = proposed_art_title
        proposed_art_title.setObjectName("proposedCoverArtTitle")
        proposed_art_layout.addWidget(proposed_art_title)
        self.proposed_cover_art_preview: InteractiveArtworkLabel = InteractiveArtworkLabel(
            words.NO_COVER()
        )
        self.proposed_cover_art_preview.setObjectName("proposedCoverArtPreview")
        self.proposed_cover_art_preview.setAccessibleName(words.PROPOSED_COVER())
        self.proposed_cover_art_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.proposed_cover_art_preview.setFixedSize(COVER_TILE_SIZE, COVER_TILE_SIZE)
        self.proposed_cover_art_preview.setWordWrap(True)
        self.proposed_cover_art_preview.setProperty("approvalState", "none")
        self.proposed_cover_art_preview.setToolTip(words.DETAIL_PREVIEW_HINT())
        self.proposed_cover_art_preview.activated.connect(
            self._window.artwork_lookup_controller.show_selected_artwork_full_resolution
        )
        proposed_art_layout.addWidget(
            self.proposed_cover_art_preview, 0, Qt.AlignmentFlag.AlignHCenter
        )
        # 0.8.58: says what is there (the found covers below, a search, or none found); it said
        # "Choose an artwork candidate below" while no candidate was below.
        self.proposed_cover_art_status: QLabel = QLabel(words.DETAIL_NO_ART())
        self.proposed_cover_art_status.setObjectName("proposedCoverArtStatus")
        self.proposed_cover_art_status.setTextFormat(Qt.TextFormat.PlainText)
        self.proposed_cover_art_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.proposed_cover_art_status.setWordWrap(True)
        proposed_art_layout.addWidget(self.proposed_cover_art_status)
        self.compare_covers = QPushButton(run_words.COMPARE_LARGE())
        self.compare_covers.setProperty("kind", "quiet")
        self.compare_covers.setProperty("actionIcon", "search")
        self.compare_covers.clicked.connect(self._compare_covers)
        self.compare_covers.hide()
        proposed_art_layout.addWidget(self.compare_covers, 0, Qt.AlignmentFlag.AlignHCenter)
        proposed_art_layout.addStretch(1)
        for caption in (
            current_art_title,
            proposed_art_title,
            self.current_cover_art_status,
            self.proposed_cover_art_status,
        ):
            caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        pair_layout.addWidget(self.albums.strip)
        inspector.addWidget(self.cover_pair)

        external_link_buttons: list[QWidget] = []
        self.open_provider_source_button: QPushButton = QPushButton(words.DETAIL_LINK())
        self.open_provider_source_button.setObjectName("openProviderSourceButton")
        self.open_provider_source_button.setAccessibleName(words.DETAIL_LINK_NAME())
        self.open_provider_source_button.setToolTip(words.DETAIL_LINK_HINT())
        self.open_provider_source_button.setEnabled(False)
        self.open_provider_source_button.clicked.connect(
            lambda: self._window.review_selection_controller.open_selected_review_link("source")
        )
        external_link_buttons.append(self.open_provider_source_button)

        self.search_musicbrainz_button: QPushButton = QPushButton(words.DETAIL_MB())
        self.search_musicbrainz_button.setObjectName("searchMusicBrainzButton")
        self.search_musicbrainz_button.setAccessibleName(words.DETAIL_MB_NAME())
        self.search_musicbrainz_button.setEnabled(False)
        self.search_musicbrainz_button.clicked.connect(
            lambda: self._window.review_selection_controller.open_selected_review_link(
                "musicbrainz"
            )
        )
        external_link_buttons.append(self.search_musicbrainz_button)

        self.search_discogs_button: QPushButton = QPushButton(words.DETAIL_DISCOGS())
        self.search_discogs_button.setObjectName("searchDiscogsButton")
        self.search_discogs_button.setAccessibleName(words.DETAIL_DISCOGS_NAME())
        self.search_discogs_button.setEnabled(False)
        self.search_discogs_button.clicked.connect(
            lambda: self._window.review_selection_controller.open_selected_review_link("discogs")
        )
        external_link_buttons.append(self.search_discogs_button)
        self.lookup_cover_art_button: QPushButton = QPushButton(words.DETAIL_LOOKUP())
        self.lookup_cover_art_button.setObjectName("lookupCoverArtMetadataButton")
        self.lookup_cover_art_button.setAccessibleName(words.DETAIL_LOOKUP_NAME())
        self.lookup_cover_art_button.setToolTip(words.DETAIL_LOOKUP_HINT())
        self.lookup_cover_art_button.setEnabled(False)
        self.lookup_cover_art_button.clicked.connect(
            self._window.artwork_lookup_controller.lookup_selected_cover_art_metadata
        )
        external_link_buttons.append(self.lookup_cover_art_button)
        self.artist_images_button: QPushButton = QPushButton(words.DETAIL_ARTIST())
        self.artist_images_button.setObjectName("reviewArtistImagesButton")
        self.artist_images_button.setAccessibleName(words.DETAIL_ARTIST_NAME())
        self.artist_images_button.setToolTip(words.DETAIL_ARTIST_HINT())
        self.artist_images_button.setMinimumHeight(24)
        self.artist_images_button.setEnabled(False)
        self.artist_images_button.clicked.connect(
            self._window.reviewer_decisions_controller.open_review_artist_images
        )
        external_link_buttons.append(self.artist_images_button)

        self.cover_art_metadata_status: ArtworkStatusLabel = ArtworkStatusLabel(
            words.DETAIL_ONE(), self._window
        )
        self.cover_art_metadata_status.setObjectName("coverArtMetadataStatus")
        self.cover_art_metadata_status.setWordWrap(True)
        self.cover_art_metadata_status.hide()

        self.cover_art_search_progress: ArtworkSearchProgressPanel = ArtworkSearchProgressPanel(
            self._window
        )
        self.cover_art_metadata_status.status_changed.connect(
            self.cover_art_search_progress.set_detail
        )

        self.artwork_thumbnail_list: QListWidget = QListWidget()
        self.artwork_thumbnail_list.setObjectName("artworkThumbnailList")
        self.artwork_thumbnail_list.setAccessibleName(words.DETAIL_GALLERY())
        self.artwork_thumbnail_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.artwork_thumbnail_list.setIconSize(QSize(140, 140))
        self.artwork_thumbnail_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.artwork_thumbnail_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.artwork_thumbnail_list.setMaximumHeight(205)
        self.artwork_thumbnail_list.currentRowChanged.connect(
            self._window.artwork_lookup_controller.on_artwork_candidate_selected
        )
        self.artwork_thumbnail_list.itemDoubleClicked.connect(
            lambda _item: (
                self._window.artwork_lookup_controller.show_selected_artwork_full_resolution()
            )
        )
        # 0.8.58: the found covers again under the proposal's covers (the gallery above is in
        # the evidence drawer, closed by default); the same model and selection.
        self.cover_candidate_strip: ReviewCoverStrip = ReviewCoverStrip(self.artwork_thumbnail_list)
        self.cover_candidate_strip.open_requested.connect(
            self._window.artwork_lookup_controller.show_selected_artwork_full_resolution
        )
        inspector.insertWidget(inspector.indexOf(self.cover_pair) + 1, self.cover_candidate_strip)
        self.lastfm_strip_credit: LastFmCoverCredit = LastFmCoverCredit()
        self.lastfm_gallery_credit: LastFmCoverCredit = LastFmCoverCredit()
        for credit in (self.lastfm_strip_credit, self.lastfm_gallery_credit):
            self.artwork_thumbnail_list.model().modelReset.connect(credit.reset_credit)
        inspector.insertWidget(
            inspector.indexOf(self.cover_candidate_strip) + 1, self.lastfm_strip_credit
        )

        artwork_action_buttons: list[QWidget] = []
        self.follow_best_artwork_button: QPushButton = QPushButton(words.DETAIL_FOLLOW())
        self.follow_best_artwork_button.setObjectName("followBestArtworkButton")
        self.follow_best_artwork_button.setCheckable(True)
        self.follow_best_artwork_button.setChecked(True)
        self.follow_best_artwork_button.setToolTip(words.DETAIL_FOLLOW_TIP())
        self.follow_best_artwork_button.toggled.connect(
            self._window.artwork_lookup_controller.on_follow_best_artwork_toggled
        )
        artwork_action_buttons.append(self.follow_best_artwork_button)
        self.view_full_artwork_button: QPushButton = QPushButton(words.DETAIL_FULL())
        self.view_full_artwork_button.setObjectName("viewFullArtworkButton")
        self.view_full_artwork_button.setEnabled(False)
        self.view_full_artwork_button.setToolTip(words.DETAIL_FULL_TIP())
        self.view_full_artwork_button.clicked.connect(
            self._window.artwork_lookup_controller.show_selected_artwork_full_resolution
        )
        artwork_action_buttons.append(self.view_full_artwork_button)
        self.embed_selected_artwork_button: QPushButton = QPushButton(words.DETAIL_EMBED())
        self.embed_selected_artwork_button.setObjectName("embedSelectedArtworkButton")
        self.embed_selected_artwork_button.setEnabled(False)
        self.embed_selected_artwork_button.setToolTip(words.DETAIL_EMBED_TIP())
        self.embed_selected_artwork_button.clicked.connect(
            self._window.artwork_apply_controller.begin_artwork_embed
        )
        artwork_action_buttons.append(self.embed_selected_artwork_button)
        self.undo_artwork_button: QPushButton = QPushButton(words.DETAIL_UNDO())
        self.undo_artwork_button.setObjectName("undoArtworkButton")
        self.undo_artwork_button.setEnabled(False)
        self.undo_artwork_button.clicked.connect(
            self._window.artwork_apply_controller.undo_last_artwork_change
        )
        artwork_action_buttons.append(self.undo_artwork_button)
        # 0.7.52: the reviewer's own cover when no provider describes the album (a live show's
        # folder photo, a prepared image, or a trusted provider's image of another album).
        self.choose_artwork_file_button: QPushButton = QPushButton(words.DETAIL_IMAGE())
        self.choose_artwork_file_button.setObjectName("chooseArtworkFileButton")
        self.choose_artwork_file_button.setAccessibleName(words.DETAIL_IMAGE_NAME())
        self.choose_artwork_file_button.setToolTip(words.DETAIL_IMAGE_TIP())
        self.choose_artwork_file_button.setEnabled(False)
        self.choose_artwork_file_button.clicked.connect(
            self._window.artwork_lookup_controller.choose_reviewer_artwork_file
        )
        artwork_action_buttons.append(self.choose_artwork_file_button)
        self.use_artwork_url_button: QPushButton = QPushButton(words.DETAIL_URL())
        self.use_artwork_url_button.setObjectName("useArtworkUrlButton")
        self.use_artwork_url_button.setAccessibleName(words.DETAIL_URL_NAME())
        self.use_artwork_url_button.setToolTip(words.DETAIL_URL_TIP())
        self.use_artwork_url_button.setEnabled(False)
        self.use_artwork_url_button.clicked.connect(
            self._window.artwork_lookup_controller.use_reviewer_artwork_url
        )
        artwork_action_buttons.append(self.use_artwork_url_button)
        # 0.7.71 (part C): artwork.cover_only for the selected track (no candidate needed).
        self.write_cover_only_button: QPushButton = QPushButton(words.DETAIL_WRITE())
        self.write_cover_only_button.setObjectName("writeCoverOnlyButton")
        self.write_cover_only_button.setAccessibleName(words.DETAIL_WRITE_NAME())
        self.write_cover_only_button.setToolTip(words.DETAIL_WRITE_TIP())
        self.write_cover_only_button.setEnabled(False)
        self.write_cover_only_button.clicked.connect(
            self._window.reviewer_decisions_controller.open_review_cover_only
        )
        artwork_action_buttons.append(self.write_cover_only_button)

        self.evidence_table = QTableView()
        self.evidence_table.setObjectName("evidenceTable")
        self.evidence_model: QStandardItemModel = QStandardItemModel(0, 6, self.evidence_table)
        self.evidence_model.setHorizontalHeaderLabels(
            [
                "+/-",
                words.WHY_SOURCE(),
                words.DETAIL_KIND(),
                words.DETAIL_WEIGHT(),
                words.DETAIL_HEADING(),
                words.DETAIL_RETRIEVED(),
            ]
        )
        self.evidence_table.setModel(self.evidence_model)
        self.evidence_table.setAlternatingRowColors(True)
        evidence_header = self.evidence_table.horizontalHeader()
        evidence_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        evidence_header.setStretchLastSection(False)
        for column, width in enumerate((38, 90, 90, 50, 340, 100)):
            self.evidence_table.setColumnWidth(column, width)
        PersistentTableBehavior(
            self.evidence_table,
            self._window._session_factory,
            table_id="review-evidence",
            # Layouts saved before the trial used these exact English keys.
            column_ids=("+/-", "Source", "Kind", "Wt", "Evidence", "Retrieved"),
            remember_order=True,
            default_widths=(56, 90, 90, 56, 340, 100),
            fit=REVIEW_EVIDENCE_FIT,  # 0.8.15: the columns fit the drawer
        )
        # 0.8.25 (part W): "Why this proposal" (``ReviewWorkspace.why_panel``; 0.8.65: inside
        # the top card under its header, no grip); the one-line "Why:" label is gone. Its
        # footer's Open the full evidence keeps the old button's objectName.
        self.review_why_panel: ReviewWhyPanel = page.why_panel
        self._window.review_selection_controller.attach_review_research(page.why_panel)
        self.review_see_evidence_button: QPushButton = page.why_panel.open_evidence_button
        why_state = self._load_review_why()
        page.why_panel.set_open_sections(why_state.open_sections)
        why_start = self._window._user_settings.review_why_pane_start
        page.set_why_expanded(
            why_start == "expanded" or (why_start == "last" and why_state.expanded)
        )
        page.why_panel.section_toggled.connect(self._save_review_why_section)
        page.why_expanded_changed.connect(self._save_review_why_expanded)
        page.why_panel.copied.connect(
            lambda _text: self.review_action_status.setText(words.DETAIL_COPIED())
        )
        inspector.addStretch(1)

        # The evidence drawer, after the match: the statements, the covers, then the reviewer's
        # own decisions for the track.
        evidence.addWidget(review_section_label(words.DETAIL_STATEMENTS()))
        evidence.addWidget(self.evidence_table, 1)
        evidence.addWidget(review_section_label(words.DETAIL_COVERS()))
        evidence.addLayout(_evidence_buttons(external_link_buttons))
        evidence.addWidget(self.cover_art_search_progress)
        evidence.addWidget(self.artwork_thumbnail_list)
        evidence.addWidget(self.lastfm_gallery_credit)
        evidence.addLayout(_evidence_buttons(artwork_action_buttons))
        evidence.addWidget(review_section_label(words.DETAIL_DECIDE()))
        evidence.addWidget(self.reviewer_decision_panel)
        self.review_research_button: QPushButton = QPushButton(words.DETAIL_RESEARCH())
        self.review_research_button.setObjectName("reviewResearchButton")
        self.review_research_button.setAccessibleName(words.DETAIL_RESEARCH_NAME())
        self.review_research_button.setToolTip(words.DETAIL_RESEARCH_TIP())
        self.review_research_button.setEnabled(False)
        self.review_research_button.clicked.connect(
            self._window.review_selection_controller.research_selected_review_group
        )
        page.evidence_actions_layout.addWidget(self.review_research_button)

    def _build_decision_row(self, page: ReviewWorkspace, group_menu: QMenu) -> None:
        """The guidance, Approve and its menu, Keep as is, Skip, More and the apply bar."""

        # Decisions stay with the proposal; guidance spans Review below the panes.
        heading_row = page.operator_heading_layout
        guard = self._window.review_selection_controller.guarded_press
        self.review_apply_title = QLabel("Review operator", page.decision_bar)
        self.review_apply_title.setObjectName("reviewApplyTitle")
        self.review_apply_title.setAccessibleName("Review decision and file-operation controls")
        self.review_apply_title.hide()
        self.review_operator_guidance = QLabel(
            "Select a proposal, approve or keep it as is, then apply the approved changes from "
            "the bar below; nothing is written before its confirmation."
        )
        self.review_operator_guidance.setObjectName("reviewOperatorGuidance")
        self.review_operator_guidance.setAccessibleName("Review workflow guidance")
        self.review_operator_guidance.setWordWrap(True)
        self.review_operator_guidance.setTextFormat(Qt.TextFormat.PlainText)
        self.review_operator_guidance.setProperty("typeStyle", "caption")
        # 0.8.58: above the decisions at the foot of the right column (the bottom of Review is
        # the one amber bar).
        self.review_operator_guidance.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        scope = QHBoxLayout()
        self.this_track = QLabel(run_words.THIS_TRACK())
        self.this_track.setObjectName("reviewThisTrack")
        scope.addWidget(self.this_track, 0, Qt.AlignmentFlag.AlignTop)
        self.decision_warning = QLabel()
        self.decision_warning.setPixmap(action_icon("warning").pixmap(14, 14))
        self.decision_warning.hide()
        scope.addWidget(self.decision_warning)
        scope.addWidget(self.review_operator_guidance, 1)
        heading_row.addLayout(scope)
        self.filename_disagreement_actions = QWidget(page.decision_bar)
        self.filename_disagreement_actions.setObjectName("filenameDisagreementActions")
        filename_buttons: list[QWidget] = []
        self.filename_disagreement_approve = QPushButton("Approve")
        self.filename_disagreement_approve.setAccessibleName("Approve the proposed metadata")
        self.filename_disagreement_approve.clicked.connect(
            guard(
                self.filename_disagreement_approve,
                self._window.review_approvals_controller.approve_selected_candidate,
            )
        )
        self.filename_disagreement_keep = QPushButton("Keep the name")
        self.filename_disagreement_keep.setAccessibleName("Keep the current file name")
        self.filename_disagreement_keep.setToolTip("Keep the file name when you approve the tags.")
        self.filename_disagreement_keep.clicked.connect(
            guard(
                self.filename_disagreement_keep,
                self._window.review_selection_controller.keep_filename_for_approval,
            )
        )
        self.filename_disagreement_research = QPushButton(words.DETAIL_RESEARCH())
        self.filename_disagreement_research.setAccessibleName("Research this track again")
        self.filename_disagreement_research.clicked.connect(
            self._window.review_selection_controller.research_selected_review_group
        )
        for button in (
            self.filename_disagreement_approve,
            self.filename_disagreement_keep,
            self.filename_disagreement_research,
        ):
            button.setMinimumSize(24, 24)
            filename_buttons.append(button)
        filename_layout = two_column_grid(filename_buttons)
        filename_layout.setContentsMargins(0, 0, 0, 0)
        self.filename_disagreement_actions.setLayout(filename_layout)
        self.filename_disagreement_actions.hide()
        heading_row.addWidget(self.filename_disagreement_actions)
        self.review_action_status: ReviewStatusLabel = ReviewStatusLabel()
        self.review_action_status.setObjectName("reviewActionStatus")
        self.review_action_status.setAccessibleName("Review operation status")
        # 0.8.14: it wraps under the guidance (the proposal is a quarter of Review by default),
        # so a long result never holds the pane wider.
        self.review_action_status.setWordWrap(True)
        self.review_action_status.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )

        action_row = page.decision_layout
        self.approve_button: QPushButton = QPushButton(words.APPROVE())
        self.approve_button.setObjectName("approveProposalButton")
        self.approve_button.setAccessibleName(words.APPROVE_A11Y())
        self.approve_button.setToolTip(with_key("approve", words.APPROVE(), words.APPROVE_TIP()))
        self.approve_button.setProperty("kind", "primary")
        self.approve_button.setProperty("splitFace", True)
        self.approve_button.setEnabled(False)
        self.approve_button.clicked.connect(
            guard(
                self.approve_button,
                self._window.review_approvals_controller.approve_selected_candidate,
            )
        )
        approve_split = QHBoxLayout()
        approve_split.setContentsMargins(0, 0, 0, 0)
        approve_split.setSpacing(0)
        approve_split.addWidget(self.approve_button)
        self.approve_menu_button: QToolButton = QToolButton()
        self.approve_menu_button.setObjectName("approveMenuButton")
        self.approve_menu_button.setArrowType(Qt.ArrowType.DownArrow)
        self.approve_menu_button.setProperty("actionIcon", "none")
        self.approve_menu_button.setAccessibleName(words.APPROVE_MENU())
        self.approve_menu_button.setToolTip(words.APPROVE_MENU_TIP())
        self.approve_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        approve_menu = QMenu(self.approve_menu_button)
        approve_menu.setObjectName("approveMenu")
        self.approve_and_apply_now_action: QAction = QAction(words.APPROVE_NOW(), approve_menu)
        self.approve_and_apply_now_action.setObjectName("approveAndApplyNowAction")
        # 0.8.36 (V-01): it writes: shown in write-text in the menu.
        mark_write_action(self.approve_and_apply_now_action)
        self.approve_and_apply_now_action.setToolTip(words.APPROVE_NOW_TIP())
        self.approve_and_apply_now_action.triggered.connect(
            self._window.review_approvals_controller.approve_and_apply_selected
        )
        approve_menu.addAction(self.approve_and_apply_now_action)
        approve_menu.addAction(self.approve_values_action)
        approve_menu.addAction(self.review_letters_action)
        self.approve_menu_button.setMenu(approve_menu)
        link_split_button(self.approve_button, self.approve_menu_button)  # V-17
        approve_split.addWidget(self.approve_menu_button)
        action_row.addLayout(approve_split)

        # Kept as a button (tests, the queued Approve & Apply state); the face is the menu entry.
        self.approve_and_apply_button: QPushButton = QPushButton(words.QUEUE_APPROVE_APPLY(), page)
        self.approve_and_apply_button.setObjectName("approveAndApplyChangesButton")
        self.approve_and_apply_button.setAccessibleName(words.QUEUE_APPROVE_APPLY_NAME())
        self.approve_and_apply_button.setToolTip(
            "Record approval, then apply the exact selected proposals as one transaction scope."
        )
        self.approve_and_apply_button.setProperty("writeAction", True)
        self.approve_and_apply_button.setEnabled(False)
        self.approve_and_apply_button.clicked.connect(
            guard(
                self.approve_and_apply_button,
                self._window.review_approvals_controller.approve_and_apply_selected,
            )
        )
        self.approve_and_apply_button.hide()

        self.reject_button: QPushButton = QPushButton(words.KEEP_IS())
        self.reject_button.setObjectName("rejectProposalButton")
        self.reject_button.setAccessibleName(words.KEEP_A11Y())
        self.reject_button.setToolTip(
            with_key(
                "keep",
                words.KEEP_IS(),
                "the current tags stay and the proposal is set aside; nothing is written.",
                k_key=self._window._user_settings.review_k_key,
            )
        )
        self.reject_button.setEnabled(False)
        self.reject_button.clicked.connect(
            guard(
                self.reject_button,
                self._window.review_approvals_controller.keep_selected_unresolved,
            )
        )
        action_row.addWidget(self.reject_button)

        self.review_skip_button: QPushButton = QPushButton(words.SKIP())
        self.review_skip_button.setObjectName("reviewSkipButton")
        self.review_skip_button.setAccessibleName(words.SKIP_A11Y())
        self.review_skip_button.setToolTip(SKIP_TOOLTIP)
        self.review_skip_button.clicked.connect(
            guard(
                self.review_skip_button, self._window.review_queue_controller.skip_review_proposal
            )
        )
        action_row.addWidget(self.review_skip_button)

        self.apply_file_changes_button: QPushButton = QPushButton(words.APPLY(), page)
        self.apply_file_changes_button.setObjectName("applySelectedChangesButton")
        self.apply_file_changes_button.setAccessibleName(words.APPLY_A11Y())
        self.apply_file_changes_button.setToolTip(words.APPLY_TIP())
        self.apply_file_changes_button.setProperty("writeAction", True)
        self.apply_file_changes_button.setEnabled(False)
        self.apply_file_changes_button.clicked.connect(
            self._window.review_apply_controller.apply_review_selection
        )
        self.apply_file_changes_button.hide()

        self.rename_selected_files_button: QPushButton = QPushButton("Rename", page)
        self.rename_selected_files_button.setObjectName("renameSelectedFilesButton")
        self.rename_selected_files_button.setAccessibleName(
            "Rename selected files with the saved naming format"
        )
        self.rename_selected_files_button.setToolTip(
            "Select proposal rows in Apply, or use the Library selection as a fallback, "
            "then preview a byte-preserving transaction with verified backup, Activity, and Undo."
        )
        self.rename_selected_files_button.setProperty("writeAction", True)
        self.rename_selected_files_button.setEnabled(False)
        self.rename_selected_files_button.clicked.connect(
            self._window.filename_rename_controller.rename_selected_files
        )
        self.rename_selected_files_button.hide()

        self.delete_review_files_button: QPushButton = QPushButton("Remove files…", page)
        self.delete_review_files_button.setObjectName("deleteReviewFilesButton")
        self.delete_review_files_button.setAccessibleName(
            "Preview a recoverable removal of the selected Review files"
        )
        self.delete_review_files_button.setToolTip(
            "Move the selected files to the Windows Recycle Bin or verified BeatNeat "
            "Recovery after an exact confirmation preview."
        )
        self.delete_review_files_button.setProperty("dangerAction", True)
        self.delete_review_files_button.setEnabled(False)
        self.delete_review_files_button.clicked.connect(
            self._window.library_delete_controller.delete_selected_review
        )
        self.delete_review_files_button.hide()

        # More: the selection's writes first (each opens its confirmation), then research,
        # the secondary decisions, recovery and History.
        self.apply_selected_review_action: QAction = QAction(words.APPLY_MENU(), group_menu)
        self.apply_selected_review_action.setObjectName("applySelectedReviewAction")
        self.apply_selected_review_action.triggered.connect(self.apply_file_changes_button.click)
        self.rename_selected_review_action: QAction = QAction("Rename only…", group_menu)
        self.rename_selected_review_action.setObjectName("renameSelectedReviewAction")
        self.rename_selected_review_action.triggered.connect(
            self.rename_selected_files_button.click
        )
        self.recycle_selected_review_action: QAction = QAction("Remove files…", group_menu)
        self.recycle_selected_review_action.setObjectName("recycleSelectedReviewAction")
        self.recycle_selected_review_action.triggered.connect(self.delete_review_files_button.click)
        self.acoustid_contribution_action: QAction = QAction("Contribute to AcoustID…", group_menu)
        self.acoustid_contribution_action.setObjectName("acoustidContributionAction")
        self.acoustid_contribution_action.setVisible(False)
        self.acoustid_contribution_action.triggered.connect(
            self._window.review_selection_controller.open_acoustid_contribution
        )
        group_menu.aboutToShow.connect(
            self._window.review_selection_controller.sync_review_menu_actions
        )
        first_action = group_menu.actions()[0]
        group_menu.insertActions(
            first_action,
            [
                self.apply_selected_review_action,
                self.rename_selected_review_action,
                self.recycle_selected_review_action,
                self.acoustid_contribution_action,
            ],
        )
        group_menu.insertSeparator(first_action)
        action_row.addStretch(1)
        action_row.addWidget(self.group_tools_button)
        self._review_action_mirrors = [
            ButtonActionMirror(button, action)
            for button, action in (
                (self.approve_and_apply_button, self.approve_and_apply_now_action),
                (self.apply_file_changes_button, self.apply_selected_review_action),
                (self.rename_selected_files_button, self.rename_selected_review_action),
                (self.delete_review_files_button, self.recycle_selected_review_action),
            )
        ]
        for action in (self.approve_and_apply_now_action, self.approve_values_action):
            action.changed.connect(
                self._window.review_selection_controller.sync_approve_menu_button
            )
        self._window.review_selection_controller.sync_approve_menu_button()

        self.undo_file_changes_button: QPushButton = QPushButton(words.UNDO_MENU(), page)
        self.undo_file_changes_button.setObjectName("undoFileChangesButton")
        self.undo_file_changes_button.setAccessibleName(words.UNDO_A11Y())
        self.undo_file_changes_button.setEnabled(False)
        self.undo_file_changes_button.clicked.connect(
            self._window.review_apply_controller.undo_last_file_changes
        )
        self.undo_file_changes_button.hide()
        activity = words.ACTIVITY_AND_UNDO().replace("&", "&&")
        self.open_apply_history_button = QPushButton(activity, page)
        self.open_apply_history_button.setObjectName("openApplyHistoryButton")
        self.open_apply_history_button.setAccessibleName("Open Activity and Undo")
        self.open_apply_history_button.setToolTip(
            "Open Activity: committed file, batch and artwork changes with restart-safe Undo."
        )
        self.open_apply_history_button.clicked.connect(self._window._open_apply_history)
        self.open_apply_history_button.hide()

        group_menu.addSeparator()
        self.undo_file_menu_action: QAction = group_menu.addAction(words.UNDO_MENU())
        self.undo_file_menu_action.triggered.connect(
            self._window.review_apply_controller.undo_last_file_changes
        )
        self.undo_bulk_menu_action: QAction = group_menu.addAction("Undo the last bulk apply")
        self.undo_bulk_menu_action.triggered.connect(
            self._window.review_apply_controller.undo_last_bulk_file_changes
        )
        group_menu.addSeparator()
        self.open_apply_history_menu_action: QAction = group_menu.addAction(activity)
        self.open_apply_history_menu_action.triggered.connect(self._window._open_apply_history)
        self.group_tools_button.setMenu(group_menu)
        self.group_tools_button.setEnabled(True)
        heading_row.addWidget(self.review_action_status, 1)
        # 0.8.20: what a running Approve or Apply is doing, step by step (ui/review_progress.py),
        # across the top of the Apply changes panel (the whole width, at every size).
        self.review_progress = ReviewProgressLine(page.apply_panel)
        self.review_progress.stop_requested.connect(
            self._window.review_apply_controller.stop_preflight
        )
        # 0.8.61: Pause, Cancel and Continue of an Apply's playlist search.
        self.review_progress.pause_requested.connect(
            self._window.review_apply_controller.pause_preflight
        )
        self.review_progress.cancel_requested.connect(
            self._window.review_apply_controller.cancel_preflight
        )
        self.review_progress.continue_requested.connect(
            self._window.review_apply_controller.continue_preflight
        )
        # 0.8.64: Skip of the whole check an Apply waits on.
        self.review_progress.skip_requested.connect(
            self._window.review_apply_controller.skip_whole_check
        )
        page.add_progress_line(self.review_progress)

        # 0.8.5: the apply bar applies every approved change not written yet, as one batch.
        page.apply_bar.focus_home = self.review_table
        page.apply_bar.continue_button.clicked.connect(
            self._window.review_apply_controller.resume_run
        )
        QTimer.singleShot(0, self._window, self._window.review_apply_controller.offer_run)
        page.apply_bar.recovery_button.clicked.connect(
            lambda: self._window.navigation_controller.setup_open_settings("backup_directory")
        )
        page.apply_bar.apply_requested.connect(
            guard(
                page.apply_bar.apply_button,
                self._window.review_queue_controller.apply_approved_from_bar,
            )
        )
        page.apply_bar.show_requested.connect(
            lambda: self._window.review_queue_controller.show_whole_state("approved")
        )
        page.filter_chips.filter_changed.connect(
            self._window.review_queue_controller.choose_review_state
        )
        page.always_show_evidence_changed.connect(
            self._window.review_selection_controller.save_review_evidence_preference
        )
        page.evidence_visibility_changed.connect(
            lambda _visible: self._window.review_selection_controller.update_evidence_subject()
        )
        self.review_table.selectionModel().selectionChanged.connect(
            self._window.review_selection_controller.on_review_selection_changed
        )
        self.review_table.file_activated.connect(self._window._open_review_audio_file)
        if self._window._defer_startup_work:
            # The shell starts the hidden preload after Home has painted and read its totals.
            self.set_queue_read_state("loading")
        else:
            self._window.review_queue_controller.reload_review_queue()
        self._window.library_actions_controller.update_filename_rename_action()

    def _build_tour_samples(self, page: ReviewWorkspace) -> None:
        """The tour's inert example of the write confirmation, over the proposal."""

        # 0.8.5: the tour's example confirmation, over the proposal while its stop shows.
        self.review_confirmation_sample = QFrame(page)
        self.review_confirmation_sample.setObjectName("reviewConfirmationSample")
        sample_layout = QVBoxLayout(self.review_confirmation_sample)
        sample_layout.setContentsMargins(0, 0, 0, 0)
        sample_layout.addWidget(
            WriteConfirmationPanel(SAMPLE_CONFIRMATION, interactive=False),
        )
        self.review_confirmation_sample.hide()

    def stage_apply_bar_sample(self) -> Callable[[], None]:
        """The tour's apply-bar stop: an example count, Apply disabled."""

        bar = self._window.review_workspace.apply_bar
        bar.show_sample()

        def remove() -> None:
            if shiboken6.isValid(bar):
                bar.remove_sample()

        return remove

    def stage_bulk_bar_sample(self) -> Callable[[], None]:
        """0.8.59: the tour's bulk-bar stop: an example of three selected proposals over the
        list, its buttons disabled so they decide nothing; the real bar returns after it."""

        if self.review_queue_tabs.currentIndex() != PROPOSALS_PAGE:
            self.show_proposals_list()
        bar = self.review_bulk_bar
        bar.show_sample(self.review_table)

        def remove() -> None:
            if shiboken6.isValid(bar):
                bar.remove_sample()
                self.place_bulk_bar()

        return remove

    def stage_activity_row_sample(self) -> Callable[[], None]:
        """The tour's Activity stop: an example row, its Undo disabled and connected to nothing."""

        workspace = self._window.activity_workspace
        workspace.show_sample_row()

        def remove() -> None:
            if shiboken6.isValid(workspace):
                workspace.remove_sample_row()

        return remove

    def stage_confirmation_sample(self) -> Callable[[], None]:
        """The tour's confirmation stop: an example confirmation over the proposal, its
        buttons disabled and connected to nothing."""

        sample = self.review_confirmation_sample
        page = self._window.review_workspace
        width = max(420, min(600, page.width() // 2))
        sample.setFixedWidth(width)
        sample.adjustSize()
        sample.move(24, max(56, (page.height() - sample.height()) // 3))
        sample.show()
        sample.raise_()

        def remove() -> None:
            if shiboken6.isValid(sample):
                sample.hide()

        return remove
