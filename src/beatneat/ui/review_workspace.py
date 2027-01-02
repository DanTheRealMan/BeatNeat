"""The Review workspace (0.8.5): decide fast, apply in batches.

0.8.58. The title row carries the title, the
state segment with counts (To decide, Approved, Applied, Kept, Skipped; ``ui/review_rail.py``),
the slim progress line ("37 of 214 decided · about 20 min") and Identify more…. Below it, from
left to right: the filters rail (saved queues, issues, what changes, evidence, each with its
live count), the proposal list (the search box, the chips of the chosen filters, every sortable
column), the right column (the Proposal card, with Why this proposal folded under its header
since 0.8.65, then the decisions card: Approve, Keep as is, Skip and More; several selected rows
show a summary instead) and the evidence drawer, closed by default and opened with ``E``, a
click, or the sticky "Always show evidence" preference (``review_evidence_drawer``). At the
bottom the one amber bar collects the approved proposals ("12 approved and ready to write")
and applies them as one batch through the one write confirmation (``ui/write_confirmation.py``).
The pipeline band, its Next best action, the queue's tabs and the key-hint block are gone: the
steps are the state segment and the filters, the keys are in the tooltips (0.8.65: the activity
strip's line of keys went too; ``?`` lists them in Help).

The main window fills the panes (``queue_layout``, ``inspector_layout``, ``evidence_layout``)
and the decision row (``operator_heading_layout``, ``decision_layout``); this module owns their
frames, the header, the rail, the drawer and the apply bar. Every colour comes from the theme
(``ui/review_theme.py``).

The proposal starts at one third of the space it shares with the queue on wide windows.
The user's dragged split is remembered in ``ui-review-split-v1``. The evidence drawer keeps
its own width beside them.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QFontMetrics, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.ui_state_repository import (
    REVIEW_SPLIT_MAX_SHARE,
    REVIEW_SPLIT_MIN_SHARE,
    valid_review_split_share,
)
from beatneat.messages import viewing_draft
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as words
from beatneat.ui.design_system import ConfidenceBarDelegate
from beatneat.ui.documentation_rendering import navigation_icon
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.focus_order import stop_while_it_scrolls
from beatneat.ui.page_parts import show_part
from beatneat.ui.review_bulk import ReviewSelectionSummary
from beatneat.ui.review_keys import with_key
from beatneat.ui.review_rail import (
    STATE_SEGMENTS,
    ReviewDecidedProgress,
    ReviewFiltersRail,
    ReviewStateSegment,
)
from beatneat.ui.review_why_panel import ReviewWhyPanel
from beatneat.ui.table_fit import TableFit
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.wrapping_row import WrappingRowLayout

# The state segment of the title row, in order: (filter key, label). 0.8.58: All is no
# segment (choosing the chosen state again shows every proposal).
FILTER_CHIPS: Final[tuple[tuple[str, str], ...]] = tuple(
    (key, label) for key, label, _tip in STATE_SEGMENTS
)
# The width of the right column (the Proposal and Why cards) while the default split applies.
RIGHT_COLUMN_WIDTH: Final = 400


# The queue's columns fit the available width (ui/table_fit.py). Every column shares
# the width (at least its minimum in characters; the text is elided, the whole value shows on
# hover), so the eight columns fit even a 1024 px window at Medium text.
def _confidence_width(font: QFont) -> int:
    """0.8.37 (part RD2, V-04): the Confidence column keeps room for its number and the whole
    Song match bar, so the bar never leaves a narrow window's queue. 0.8.58:
    and the word after the bar (Confident, Needs review)."""

    metrics = QFontMetrics(font)
    return (
        metrics.horizontalAdvance("100%")
        + 32
        + int(ConfidenceBarDelegate.BAR_WITH_WORD)
        + ConfidenceBarDelegate.word_width(metrics)
    )


def _short_confidence_width(font: QFont) -> int:
    """0.9.10: without the word, where the names need its room (Help open, Large text)."""

    return _confidence_width(font) - ConfidenceBarDelegate.word_width(QFontMetrics(font)) - 8


REVIEW_QUEUE_FIT: Final = TableFit(
    elastic={0: 5, 1: 5, 2: 5, 3: 5, 5: 5, 6: 5, 7: 5, 8: 5, 9: 5},
    compact={4: _confidence_width},
    weights={0: 190, 1: 150, 2: 180, 3: 180, 5: 90, 6: 170, 7: 110, 8: 170, 9: 150},
    # Keep what changes beside the title, even when the filters share the width.
    give_way=(7, 5, 3, 1, 8),
    comfort=8,
    short={4: _short_confidence_width},
    short_below=13,
)
# The evidence table in the 400 px drawer: Source, Kind, Evidence and Retrieved share it; the sign
# and the weight keep their content width.
REVIEW_EVIDENCE_FIT: Final = TableFit(
    elastic={1: 5, 2: 4, 4: 10, 5: 6}, compact={0: "+/-", 3: "0.00"}
)
# The evidence drawer's width when it opens (the design system's size-side-panel).
EVIDENCE_WIDTH: Final = 400
# The queue's narrowest useful width: opening the evidence in a window too narrow for this, the
# proposal and the drawer sets the queue aside until the evidence closes.
QUEUE_WIDTH: Final = 380
# Keep room for two covers and the translated comparison columns. Narrow
# windows use the existing Filters button and the very same controls.
RAIL_PAGE_WIDTH: Final = 1000
# The queue's default share of the width it shares with the proposal.
DEFAULT_QUEUE_SHARE: Final = 2 / 3
# The proposal's narrowest width; its decision row wraps onto more lines rather than clip.
PROPOSAL_MIN_WIDTH: Final = 240
# While the default share applies, the proposal gets this width where the queue can spare it.
PROPOSAL_COMFORT_WIDTH: Final = 420
# A dragged position is saved once the divider rests this long (not on every step of a drag).
SPLIT_SAVE_DELAY_MS: Final = 400
# One Bulk Apply writes at most this many files; a larger approved set applies in batches.
APPLY_BATCH_LIMIT: Final = 256
# 0.8.65: the gap between the Proposal card and the decisions card under it.
DECISION_CARD_GAP: Final = 12


# 0.8.58: the state chips became the state segment (``ui/review_rail.py``).
ReviewFilterChips = ReviewStateSegment


class ReviewApplyBar(QFrame):
    """The one amber bar: the approved proposals not written yet, Review them and Apply.

    0.8.58 (option D): "12 approved and ready to write · Review the 12 · Apply 12 changes…";
    Ctrl+Enter is in Apply's tooltip. It shows only while something is approved, or while the
    guided tour shows its example (``show_sample``: the button is disabled and connected to
    nothing).
    """

    apply_requested = Signal()
    show_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewApplyBar")
        self.setAccessibleName(words.BAR_NAME())
        layout = WrappingRowLayout(self)
        layout.setContentsMargins(16, 8, 12, 8)
        layout.setSpacing(12)
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("reviewApplyBarSummary")
        layout.addWidget(self.summary_label)
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("reviewApplyBarDetail")
        self.detail_label.setWordWrap(viewing_draft())
        detail_policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        detail_policy.setHorizontalStretch(1)
        self.detail_label.setSizePolicy(detail_policy)
        layout.addWidget(self.detail_label)
        layout.let_shrink(self.detail_label)
        self.show_button = QPushButton(words.SHOW_ACTION())
        self.show_button.setObjectName("reviewShowApprovedButton")
        self.show_button.setProperty("kind", "quiet")
        self.show_button.setProperty("actionIcon", "none")
        self.show_button.setAccessibleName(words.SHOW_A11Y())
        self.show_button.setToolTip(words.SHOW_TIP())
        self.show_button.clicked.connect(self.show_requested)
        layout.addWidget(self.show_button)
        self.recovery_button = QPushButton(words.QUEUE_CHOOSE_RECOVERY())
        self.recovery_button.setObjectName("reviewChooseRecoveryButton")
        self.recovery_button.setAccessibleDescription(words.QUEUE_NEED_RECOVERY())
        self.recovery_button.setMinimumHeight(24)
        self.recovery_button.hide()
        layout.addWidget(self.recovery_button)
        self.continue_button = QPushButton(run_words.RUN_CONTINUE())
        self.continue_button.setObjectName("reviewContinueApply")
        self.continue_button.setMinimumHeight(24)
        self.continue_button.hide()
        layout.addWidget(self.continue_button)
        self.apply_button = QPushButton(words.APPLY_ACTION())
        self.apply_button.setObjectName("reviewApplyApprovedButton")
        self.apply_button.setProperty("kind", "write")
        self.apply_button.clicked.connect(self.apply_requested)
        layout.addWidget(self.apply_button)
        self._approved = 0
        self._renames = 0
        self._moves = 0
        self._sample = False
        self._held_reason = ""
        self._needs_recovery = False
        self._note = ""
        # 0.9.10: who has the keyboard when Apply goes away under it (else the next button in
        # the window had it: Back, at the top left).
        self.focus_home: QWidget | None = None
        self.hide()

    @property
    def approved(self) -> int:
        return self._approved

    @property
    def batch_count(self) -> int:
        """How many approved changes one press applies."""

        return self._approved

    def set_pending(
        self,
        approved: int,
        *,
        renames: int = 0,
        moves: int = 0,
        held_reason: str = "",
        note: str = "",
        needs_recovery: bool = False,
    ) -> None:
        """Show ``approved`` changes waiting (none hides the bar); ``held_reason`` explains a
        disabled Apply (a running write, Safe Mode, rows that predate the last change); ``note``
        (0.8.x, unreleased, part X5) says what an enabled Apply will do (a read-only window)."""

        self._approved = max(0, int(approved))
        self._renames = max(0, int(renames))
        self._moves = max(0, int(moves))
        self._needs_recovery = needs_recovery and not held_reason
        self._held_reason = words.QUEUE_NEED_RECOVERY() if self._needs_recovery else held_reason
        self._note = note
        if not self._sample:
            self._render()

    def _render(self) -> None:
        count = self._approved
        self.summary_label.setText(
            words.QUEUE_APPROVED_WAITING(n=count)
            if self._held_reason
            else run_words.APPROVED_FILES(n=count)
        )
        self.recovery_button.setVisible(self._needs_recovery and count > 0)
        self.show_button.setText(words.SHOW(n=count))
        details = [words.TAG_COUNT(n=count)]
        if self._renames:
            details.append(words.RENAME_COUNT(n=self._renames))
        if self._moves:
            details.append(words.MOVE_COUNT(n=self._moves))
        details.append(words.BEFORE_WRITE())
        self.detail_label.setWordWrap(bool(self._held_reason) or viewing_draft())
        self.detail_label.setText(self._held_reason or self._note or " · ".join(details))
        self.detail_label.setToolTip(self.detail_label.text())
        ready = count > 0 and not self._held_reason
        if self.focus_home is not None:
            focused = self.window().focusWidget()
            if (focused is self.apply_button and not ready) or (
                focused is self.show_button and not count
            ):
                self.focus_home.setFocus(Qt.FocusReason.OtherFocusReason)
        batch = self.batch_count
        label = words.WRITE_FILES_BUTTON(n=batch) if batch > 1 else words.APPLY_BUTTON(n=batch)
        self.apply_button.setText(label)
        self.apply_button.setAccessibleName(label)
        self.apply_button.setEnabled(ready)
        self.apply_button.setToolTip(
            with_key(
                "apply",
                words.APPLY(),
                self._held_reason or self._note or words.APPLY_HELP(),
            )
        )
        self.continue_button.setEnabled(not self._held_reason)
        self.setVisible(count > 0 or not self.continue_button.isHidden())

    @property
    def sample(self) -> bool:
        return self._sample

    def show_sample(self) -> None:
        """The tour's example: clearly an example, Apply shown but disabled."""

        self._sample = True
        self.recovery_button.hide()
        self.summary_label.setText("Example: 3 approved and ready to write")
        self.detail_label.setText("Tags in 3 files · 1 move to album folders")
        self.show_button.setText("Review the 3")
        self.apply_button.setText("Apply 3 changes…")
        self.apply_button.setEnabled(False)
        self.apply_button.setToolTip("An example: this button does nothing here.")
        self.show()

    def remove_sample(self) -> None:
        self._sample = False
        self._render()


class ButtonActionMirror(QObject):
    """Keeps a menu action's enabled state and tooltip equal to the button it presses."""

    def __init__(self, button: QAbstractButton, action: QAction) -> None:
        super().__init__(button)
        self._button = button
        self._action = action
        button.installEventFilter(self)
        self.sync()

    def sync(self) -> None:
        self._action.setEnabled(self._button.isEnabled())
        self._action.setToolTip(self._button.toolTip())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._button and event.type() in {
            QEvent.Type.EnabledChange,
            QEvent.Type.ToolTipChange,
        }:
            self.sync()
        return False


class ReviewWorkspace(QWidget):
    """The header, the filters rail, the list, the right column, the evidence drawer and the
    apply bar."""

    documentation_requested = Signal(str)
    # The drawer's "Always show evidence" box: the sticky preference changed.
    always_show_evidence_changed = Signal(bool)
    evidence_visibility_changed = Signal(bool)
    # The user dragged the divider between the queue and the proposal: the queue's new share of
    # their width (the window saves it). Sent once the divider rests, and at the latest on close.
    split_changed = Signal(float)
    # 0.8.25 (part W): the user opened or folded Why this proposal (0.8.65: inside the top card);
    # the window saves it with the remembered sections.
    why_expanded_changed = Signal(bool)
    # 0.8.58: Identify more… in the title row.
    identify_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, show_evidence: bool = False) -> None:
        super().__init__(parent)
        self.album_open = False
        self.setObjectName("reviewPage")
        self.pages = QStackedLayout(self)
        queue = QWidget()
        self.pages.addWidget(queue)
        outer = QVBoxLayout(queue)
        outer.setContentsMargins(16, 16, 16, 0)
        outer.setSpacing(12)

        # The Inbox takes all of this room for its own pages (``show_whole``).
        self._whole = False
        self._before_whole = (False, show_evidence)

        # A narrow window puts the states on a line of their own (0.9.10: it cut their words).
        self.title_bar = QWidget()
        title_row = WrappingRowLayout(self.title_bar)
        title_row.setSpacing(12)
        title = QLabel(words.REVIEW_NAME())
        title.setObjectName("reviewTitle")
        title.setAccessibleName("Review workspace")
        # 0.8.58: the keys are in the tooltips and the activity strip (Help lists every key).
        title.setToolTip("Press ? for every key of Review.")
        title_row.addWidget(title)
        self.filters_button = QPushButton(words.QUEUE_FILTERS())
        self.filters_button.setObjectName("reviewShowFilters")
        self.filters_button.setCheckable(True)
        self.filters_button.hide()
        self.filters_button.toggled.connect(self._toggle_filters)
        title_row.addWidget(self.filters_button)
        self.filter_chips = ReviewStateSegment()
        self.state_segment = self.filter_chips
        title_row.addWidget(self.filter_chips)
        title_row.let_move_down(self.filter_chips)
        title_row.let_shrink(self.filter_chips)
        title_row.addStretch(1)
        self.progress = ReviewDecidedProgress()
        title_row.addWidget(self.progress)
        title_row.let_shrink(self.progress)
        self.identify_button = QPushButton(words.IDENTIFY_MORE())
        self.identify_button.setObjectName("reviewIdentifyMoreButton")
        self.identify_button.setAccessibleName("Identify more tracks")
        self.identify_button.setToolTip(
            "Open Library with the tracks that are ready for provider lookup; Identify there "
            "makes proposals and writes no file."
        )
        self.identify_button.clicked.connect(self.identify_requested)
        title_row.addWidget(self.identify_button)
        title_row.addWidget(
            DocumentationLinkButton(
                "review", lambda section: self.documentation_requested.emit(section)
            )
        )
        self.queue_toggle_button = QPushButton(words.HIDE_QUEUE())
        self.queue_toggle_button.setObjectName("toggleReviewQueueButton")
        self.queue_toggle_button.setAccessibleName("Show or hide the Review queue")
        self.queue_toggle_button.setProperty("kind", "quiet")
        self.queue_toggle_button.setToolTip(
            "Hide the filters and the list to give the proposal the width, or show them again."
        )
        title_row.addWidget(self.queue_toggle_button)
        outer.addWidget(self.title_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        # 0.8.58: the filters rail (saved queues, issues, what changes, evidence).
        self.filters_rail = ReviewFiltersRail()
        body.addWidget(self.filters_rail, 0, Qt.AlignmentFlag.AlignLeft)
        self.filters_rail.restore_button.clicked.connect(self._open_recovery)
        self.filters_rail.list_requested.connect(self._leave_filters)
        self.workspace_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.workspace_splitter.setObjectName("reviewWorkspaceSplitter")
        self.workspace_splitter.setChildrenCollapsible(True)
        body.addWidget(self.workspace_splitter, 1)
        self._outer = outer
        self._body = body
        outer.addLayout(body, 1)

        # The list: its toolbar, the chips, the table and the other lists (filled by the window).
        self.queue_panel = QFrame()
        self.queue_panel.setObjectName("reviewQueuePanel")
        self.queue_panel.setMinimumWidth(0)
        self.queue_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        queue_outer = QVBoxLayout(self.queue_panel)
        queue_outer.setContentsMargins(12, 12, 12, 12)
        queue_outer.setSpacing(8)
        self.queue_layout = QVBoxLayout()
        self.queue_layout.setContentsMargins(0, 0, 0, 0)
        self.queue_layout.setSpacing(12)
        queue_outer.addLayout(self.queue_layout, 1)
        self.workspace_splitter.addWidget(self.queue_panel)

        # The proposal: what changes and why (scrolls), then the decision row (anchored).
        self.inspector_panel = QFrame()
        self.inspector_panel.setObjectName("reviewProposalPanel")
        self.inspector_panel.setAccessibleName("Selected proposal")
        # The decision row needs this much; the queue gives way first.
        self.inspector_panel.setMinimumWidth(PROPOSAL_MIN_WIDTH)
        self.inspector_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        proposal_outer = QVBoxLayout(self.inspector_panel)
        proposal_outer.setContentsMargins(0, 0, 0, 0)
        proposal_outer.setSpacing(0)
        self.choose_song = QFrame()
        self.choose_song.setObjectName("reviewChooseSong")
        prompt = QVBoxLayout(self.choose_song)
        prompt.setContentsMargins(20, 12, 20, 12)
        prompt.setSpacing(12)
        prompt.addStretch()
        emblem = QLabel()
        emblem.setPixmap(navigation_icon("review").pixmap(40, 40))
        prompt.addWidget(emblem, 0, Qt.AlignmentFlag.AlignHCenter)
        self.choose_heading = QLabel(run_words.CHOOSE_SONG())
        self.choose_heading.setObjectName("reviewPromptTitle")
        self.choose_help = QLabel(run_words.CHOOSE_HELP())
        self.choose_help.setObjectName("reviewProposalSummary")
        self.start_first = QPushButton(run_words.START_FIRST())
        self.start_first.setProperty("actionIcon", "forward")
        self.walk_hint = QLabel(run_words.WALK_LIST())
        self.walk_hint.setProperty("typeStyle", "caption")
        for label in (self.choose_heading, self.choose_help, self.walk_hint):
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prompt.addWidget(self.choose_heading)
        prompt.addWidget(self.choose_help)
        prompt.addWidget(self.start_first, 0, Qt.AlignmentFlag.AlignHCenter)
        prompt.addWidget(self.walk_hint)
        prompt.addStretch()
        proposal_outer.addWidget(self.choose_song, 1)
        self.choose_song.hide()
        # 0.8.58: several selected rows: what they share and why, instead of one proposal.
        self.selection_summary = ReviewSelectionSummary()
        proposal_outer.addWidget(self.selection_summary, 1)
        proposal_scroll = QScrollArea()
        proposal_scroll.setObjectName("reviewProposalScroll")
        proposal_scroll.setAccessibleName(self.inspector_panel.accessibleName())
        stop_while_it_scrolls(proposal_scroll)
        proposal_scroll.setWidgetResizable(True)
        proposal_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        proposal_scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        proposal_content = QWidget()
        proposal_content.setObjectName("reviewProposalContent")
        proposal_content.setMinimumWidth(0)
        # 0.8.20: disabled while an Approve or an Apply works on the selected track.
        self.proposal_content = proposal_content
        proposal_pages = QVBoxLayout(proposal_content)
        proposal_pages.setContentsMargins(0, 0, 0, 0)
        self.reading_song = QLabel()
        self.reading_song.setTextFormat(Qt.TextFormat.PlainText)
        self.reading_song.setWordWrap(True)
        self.reading_song.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.reading_song.setContentsMargins(16, 8, 16, 8)
        self.reading_song.hide()
        proposal_pages.addWidget(self.reading_song)
        self.metadata_proposal = QWidget()
        # Named so the style sheet keeps the Proposal card's surface behind it (a plain QWidget
        # takes the window's bg, which showed at the rounded corners of its controls).
        self.metadata_proposal.setObjectName("reviewMetadataProposal")
        self.inspector_layout = QVBoxLayout(self.metadata_proposal)
        self.inspector_layout.setContentsMargins(16, 8, 16, 8)
        self.inspector_layout.setSpacing(3)
        proposal_pages.addWidget(self.metadata_proposal)
        proposal_scroll.setWidget(proposal_content)
        # 0.8.65: "Why this proposal" is part of the top card, under its header,
        # opened by a downward caret and folded by default; ReviewPage places it under the
        # header. The proposal scrolls as one card, and nothing has a fixed or maximum height
        # (the 0.8.25 grip and its split are gone).
        self.proposal_scroll = proposal_scroll
        self.why_panel = ReviewWhyPanel()
        self.inspector_layout.addWidget(self.why_panel)
        self._why_fold_save_timer = QTimer(self)
        self._why_fold_save_timer.setObjectName("reviewWhyFoldSaveTimer")
        self._why_fold_save_timer.setSingleShot(True)
        self._why_fold_save_timer.setInterval(SPLIT_SAVE_DELAY_MS)
        self._why_fold_save_timer.timeout.connect(self._emit_why_expanded_changed)
        self.why_panel.expanded_toggled.connect(self._on_why_toggled)
        self.why_panel.open_evidence_requested.connect(lambda: self.set_evidence_visible(True))
        proposal_outer.addWidget(proposal_scroll, 1)
        # The decisions are a card of their own under the proposal (0.8.65).
        proposal_outer.addSpacing(DECISION_CARD_GAP)

        self.decision_bar = QFrame()
        self.decision_bar.setObjectName("reviewDecisionBar")
        self.decision_bar.setAccessibleName("Review decisions")
        self.decision_bar.setProperty("phaseActive", False)
        self._active_stage = 4
        self._apply_phase_controls: list[QWidget] = []
        decision_stack = QVBoxLayout(self.decision_bar)
        decision_stack.setContentsMargins(12, 4, 12, 4)
        decision_stack.setSpacing(4)
        self.operator_heading_layout = QVBoxLayout()
        self.operator_heading_layout.setSpacing(4)
        decision_stack.addLayout(self.operator_heading_layout)
        decision_row = QWidget()
        decision_row.setObjectName("reviewDecisionRow")
        # A manually dragged pane can be narrower than the default proposal width.
        self.decision_layout = WrappingRowLayout(decision_row)
        self.decision_layout.setContentsMargins(0, 0, 0, 0)
        self.decision_layout.setSpacing(4)
        decision_stack.addWidget(decision_row)
        proposal_outer.addWidget(self.decision_bar)
        self.workspace_splitter.addWidget(self.inspector_panel)

        # The evidence drawer: closed by default (E, a click, or "Always show evidence").
        self.evidence_drawer = QFrame()
        self.evidence_drawer.setObjectName("reviewEvidenceDrawer")
        self.evidence_drawer.setAccessibleName(words.DETAIL_HEADING())
        self.evidence_drawer.setMinimumWidth(0)
        self.evidence_drawer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        drawer_outer = QVBoxLayout(self.evidence_drawer)
        drawer_outer.setContentsMargins(0, 0, 0, 0)
        drawer_outer.setSpacing(0)
        header = QWidget()
        header.setObjectName("reviewEvidenceHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(16, 16, 16, 8)
        header_layout.setSpacing(4)
        heading_row = QHBoxLayout()
        heading_row.setSpacing(8)
        evidence_title = QLabel(words.DETAIL_HEADING())
        evidence_title.setObjectName("reviewEvidenceTitle")
        heading_row.addWidget(evidence_title)
        self.evidence_subject = QLabel("")
        self.evidence_subject.setObjectName("reviewEvidenceSubject")
        self.evidence_subject.setTextFormat(Qt.TextFormat.PlainText)
        self.evidence_subject.setWordWrap(viewing_draft())
        self.evidence_subject.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        heading_row.addWidget(self.evidence_subject, 1)
        self.close_evidence_button = QPushButton(words.CLOSE())
        self.close_evidence_button.setObjectName("closeReviewEvidenceButton")
        self.close_evidence_button.setAccessibleName(words.DETAIL_CLOSE_KEY())
        self.close_evidence_button.setToolTip(
            with_key("evidence", words.DETAIL_CLOSE(), words.DETAIL_CLOSE_HINT())
        )
        self.close_evidence_button.clicked.connect(lambda: self.set_evidence_visible(False))
        heading_row.addWidget(self.close_evidence_button)
        header_layout.addLayout(heading_row)
        # 0.8.25 (part W): the versions the Why area hides ("Versions: Original-album
        # verification: version 18 · Rule set: version 1").
        self.evidence_versions = QLabel("")
        self.evidence_versions.setObjectName("reviewEvidenceVersions")
        self.evidence_versions.setAccessibleName(words.DETAIL_VERSIONS())
        self.evidence_versions.setTextFormat(Qt.TextFormat.PlainText)
        self.evidence_versions.setWordWrap(True)
        self.evidence_versions.setProperty("typeStyle", "caption")
        self.evidence_versions.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.evidence_versions.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        header_layout.addWidget(self.evidence_versions)
        self.evidence_actions_layout = WrappingRowLayout() if viewing_draft() else QHBoxLayout()
        self.evidence_actions_layout.setSpacing(8)
        self.always_show_evidence_checkbox = QCheckBox(words.DETAIL_ALWAYS())
        self.always_show_evidence_checkbox.setObjectName("alwaysShowEvidenceCheckBox")
        self.always_show_evidence_checkbox.setAccessibleName(words.DETAIL_ALWAYS_NAME())
        self.always_show_evidence_checkbox.setToolTip(words.DETAIL_ALWAYS_HINT())
        self.always_show_evidence_checkbox.setChecked(show_evidence)
        self.always_show_evidence_checkbox.toggled.connect(self._on_always_show_toggled)
        self.evidence_actions_layout.addWidget(self.always_show_evidence_checkbox)
        self.evidence_actions_layout.addStretch(1)
        header_layout.addLayout(self.evidence_actions_layout)
        drawer_outer.addWidget(header)
        evidence_scroll = QScrollArea()
        evidence_scroll.setObjectName("reviewEvidenceScroll")
        evidence_scroll.setWidgetResizable(True)
        evidence_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        evidence_content = QWidget()
        evidence_content.setObjectName("reviewEvidenceContent")
        evidence_content.setMinimumWidth(0)
        self.evidence_layout = QVBoxLayout(evidence_content)
        self.evidence_layout.setContentsMargins(16, 8, 16, 16)
        self.evidence_layout.setSpacing(12)
        evidence_scroll.setWidget(evidence_content)
        drawer_outer.addWidget(evidence_scroll, 1)
        self.workspace_splitter.addWidget(self.evidence_drawer)

        self.workspace_splitter.setCollapsible(0, True)
        self.workspace_splitter.setCollapsible(1, False)
        self.workspace_splitter.setCollapsible(2, True)
        self.workspace_splitter.setStretchFactor(0, 3)
        self.workspace_splitter.setStretchFactor(1, 1)
        self.workspace_splitter.setStretchFactor(2, 0)
        self._evidence_restore_width = EVIDENCE_WIDTH
        # The queue steps aside while the evidence is open in a window too narrow for all three
        # panes (as in the evidence wireframe), and comes back when the evidence closes.
        self._queue_hidden_for_space = False
        self._queue_only = False
        self._queue_hidden_for_evidence = False
        # A dragged queue share overrides the default.
        self._user_queue_share: float | None = None
        # The user dragged the queue shut (it stays shut on resize until shown again).
        self._queue_dragged_shut = False
        self._split_save_timer = QTimer(self)
        self._split_save_timer.setObjectName("reviewSplitSaveTimer")
        self._split_save_timer.setSingleShot(True)
        self._split_save_timer.setInterval(SPLIT_SAVE_DELAY_MS)
        self._split_save_timer.timeout.connect(self._emit_split_changed)
        self.workspace_splitter.setSizes((670, 330, EVIDENCE_WIDTH))
        self.evidence_drawer.setVisible(show_evidence)
        # Only a drag moves a divider by signal (``setSizes`` does not): that is the user's choice.
        self.workspace_splitter.splitterMoved.connect(self._on_splitter_moved)
        self.workspace_splitter.installEventFilter(self)

        # The proposal header holds the Evidence drawer toggle.
        self.inspector_toggle_button = QPushButton(words.EVIDENCE())
        self.inspector_toggle_button.setObjectName("toggleReviewInspectorButton")
        self.inspector_toggle_button.setCheckable(True)
        self.inspector_toggle_button.setChecked(show_evidence)
        self.inspector_toggle_button.setAccessibleName(words.DETAIL_TOGGLE())
        self.inspector_toggle_button.setToolTip(
            with_key(
                "evidence",
                words.DETAIL_HEADING(),
                words.DETAIL_TOGGLE_HINT(),
            )
        )
        self.inspector_toggle_button.clicked.connect(self.toggle_evidence)
        self._list_focus: QWidget | None = None  # had the focus when the evidence opened

        # 0.8.20: the Apply changes panel: the apply bar (while something is approved). 0.8.58:
        # the one amber bar at the bottom; the keys moved to the tooltips and the activity strip.
        self.apply_panel = QFrame()
        self.apply_panel.setObjectName("reviewApplyPanel")
        self.apply_panel.setAccessibleName("Apply changes")
        apply_layout = QVBoxLayout(self.apply_panel)
        apply_layout.setContentsMargins(0, 0, 0, 12)
        apply_layout.setSpacing(8)
        self._apply_layout = apply_layout
        self.apply_bar = ReviewApplyBar()
        apply_layout.addWidget(self.apply_bar)
        outer.addWidget(self.apply_panel)
        self.queue_toggle_button.clicked.connect(self._toggle_queue)

    def set_identify_count(self, ready: int) -> None:
        """Identify more…'s tooltip: how many tracks are ready for provider lookup."""

        ready = max(0, int(ready))
        self.identify_button.setToolTip(
            f"{ready:,} track{'' if ready == 1 else 's'} ready for provider lookup. Opens "
            "Library with them shown; Identify there makes proposals and writes no file."
        )

    def add_album_page(self, page: QWidget) -> None:
        """The covers of a whole album take the room of the queue, above the Apply changes panel."""

        self._outer.insertWidget(self._outer.indexOf(self.apply_panel), page, 1)

    def add_progress_line(self, line: QWidget) -> None:
        """Review's progress line (0.8.20) across the top of the Apply changes panel."""

        self._apply_layout.insertWidget(0, line)

    def add_workflow_guidance(self, guidance: QLabel) -> None:
        self._apply_layout.insertWidget(0, guidance)

    # -- several selected rows (0.8.58) ----------------------------------------------------------

    @property
    def summary_shown(self) -> bool:
        return not self.selection_summary.isHidden()

    def show_selection_summary(self, shown: bool, *, empty: bool = False) -> None:
        """Several rows selected: their summary instead of the Proposal and Why cards."""

        show_part(self.choose_song, empty)
        show_part(self.selection_summary, shown)
        show_part(self.proposal_scroll, not shown and not empty)
        show_part(self.decision_bar, not empty)

    # -- the evidence drawer ------------------------------------------------------------------

    @property
    def evidence_visible(self) -> bool:
        return not self.evidence_drawer.isHidden()

    def toggle_evidence(self) -> None:
        self.set_evidence_visible(not self.evidence_visible)

    def reveal_proposals(self) -> None:
        """A jump from a result must leave the proposal list in view at any width."""
        self._leave_filters()
        self.set_evidence_visible(False)
        if self.queue_panel.isHidden() or self._queue_dragged_shut:
            self._toggle_queue()

    def show_whole(self, whole: bool) -> None:
        """Give the list's place all of Review: the Inbox has a heading and a way back of its
        own, and nothing to choose in the panes beside it."""

        if whole == self._whole:
            return
        if whole:
            self._leave_filters()
            self._before_whole = (self.queue_panel.isHidden(), self.evidence_visible)
        self._whole = whole
        self.title_bar.setVisible(not whole)
        self.apply_panel.setVisible(not whole)
        page, queue = self.layout(), self.queue_panel.layout()
        if page is not None and queue is not None:
            page.setContentsMargins(*((0, 0, 0, 0) if whole else (16, 16, 16, 0)))
            queue.setContentsMargins(*((0, 0, 0, 0) if whole else (12, 12, 12, 12)))
        self.queue_panel.setProperty("whole", whole)
        restyle(self.queue_panel)
        queue_hidden, evidence = self._before_whole
        self.queue_panel.setVisible(whole or not queue_hidden)
        self.inspector_panel.setVisible(not whole)
        self.evidence_drawer.setVisible(evidence and not whole)
        self._show_rail()
        self.apply_split()

    def set_evidence_visible(self, visible: bool) -> None:
        """Open or close the evidence drawer; the proposal keeps its selection and scroll."""

        if self._whole:
            # The drawer opens with the proposals again.
            self._before_whole = (self._before_whole[0], visible)
            self.inspector_toggle_button.setChecked(visible)
            return
        if visible == self.evidence_visible:
            self.inspector_toggle_button.setChecked(visible)
            return
        sizes = self.workspace_splitter.sizes()
        focused = QApplication.focusWidget()
        if visible:
            in_list = focused is not None and self.queue_panel.isAncestorOf(focused)
            self._list_focus = focused if in_list else None
        closes_on_focus = focused is not None and self.evidence_drawer.isAncestorOf(focused)
        list_was_hidden = self._queue_hidden_for_evidence
        if not visible:
            if (
                self.workspace_splitter.orientation() == Qt.Orientation.Horizontal
                and len(sizes) > 2
                and sizes[2] > 0
            ):
                self._evidence_restore_width = max(320, sizes[2])
            self.evidence_drawer.hide()
            if self._queue_hidden_for_evidence:
                self._queue_hidden_for_evidence = False
                self._toggle_queue()
        else:
            if self._evidence_restore_width < 320:
                self._evidence_restore_width = EVIDENCE_WIDTH
            width = self._evidence_restore_width
            total = self.workspace_splitter.width()
            if self.queue_panel.isVisible() and total < QUEUE_WIDTH + PROPOSAL_MIN_WIDTH + width:
                self._toggle_queue()
                self._queue_hidden_for_evidence = True
            self.evidence_drawer.show()
        self.apply_split()
        if not visible and (list_was_hidden or closes_on_focus) and self._list_focus is not None:
            # 0.9.10: the arrow keys go on in the list; the focus was lost with its pane.
            self._list_focus.setFocus(Qt.FocusReason.OtherFocusReason)
        self.inspector_toggle_button.setChecked(visible)
        self.evidence_visibility_changed.emit(visible)

    def set_always_show_evidence(self, always: bool) -> None:
        """The saved preference changed elsewhere (Settings): reflect it without re-saving."""

        self.always_show_evidence_checkbox.blockSignals(True)
        self.always_show_evidence_checkbox.setChecked(always)
        self.always_show_evidence_checkbox.blockSignals(False)
        if always:
            self.set_evidence_visible(True)

    def _on_always_show_toggled(self, always: bool) -> None:
        if always:
            self.set_evidence_visible(True)
        self.always_show_evidence_changed.emit(always)

    # -- the phases of the pipeline ribbon ------------------------------------------------------

    def set_active_phase(self, stage: int) -> None:
        """Highlight the Review, Apply, or Applied destination selected in the ribbon."""

        review_active = stage in {4, 6}
        apply_active = stage == 5
        self._active_stage = stage
        self.queue_panel.setProperty("phaseActive", review_active)
        self.decision_bar.setProperty("phaseActive", apply_active)
        for widget in (self.queue_panel, self.decision_bar):
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
        for control in self._apply_phase_controls:
            control.setVisible(apply_active)

    def register_apply_phase_control(self, control: QWidget) -> None:
        """Show a mutating operator control only while the Apply phase is active."""

        self._apply_phase_controls.append(control)
        control.setVisible(self._active_stage == 5)

    def reveal_apply_destination(self) -> None:
        """Expose and highlight the decision row and the apply bar."""

        if self.inspector_panel.isHidden() and not self._whole:
            self.inspector_panel.show()
        self.set_active_phase(5)
        self.decision_bar.raise_()

    def _toggle_queue(self) -> None:
        """Collapse or restore the Review queue while preserving selection."""

        self._queue_hidden_for_space = False
        self._queue_hidden_for_evidence = False
        self._queue_only = self.queue_panel.isHidden() or self._queue_dragged_shut
        if self._queue_only and self.evidence_visible:
            self.set_evidence_visible(False)
        if self._queue_dragged_shut and not self.queue_panel.isHidden():
            # Dragged shut: the button brings it back at its share.
            self._queue_dragged_shut = False
        elif not self.queue_panel.isHidden():
            self.queue_panel.hide()
            # 0.8.58: the filters rail goes with the list it filters.
            self._leave_filters()
            self.filters_rail.hide()
            self.queue_toggle_button.setText(words.SHOW_QUEUE())
        else:
            self._queue_dragged_shut = False
            self.queue_panel.show()
            self._show_rail()
            self.queue_toggle_button.setText(words.HIDE_QUEUE())
        self.apply_split()

    # -- the split between the queue and the proposal ----------------------------------------

    @property
    def queue_share(self) -> float:
        """The queue's share of the width it shares with the proposal: the user's dragged
        share, else the default."""

        return DEFAULT_QUEUE_SHARE if self._user_queue_share is None else self._user_queue_share

    @property
    def user_queue_share(self) -> float | None:
        """The share the user dragged to (None: never dragged, the default applies)."""

        return self._user_queue_share

    def set_queue_share(self, share: float | None) -> None:
        """The remembered position (the window loads it at start); None or a value out of
        bounds uses the default."""

        self._user_queue_share = valid_review_split_share(share)
        self._queue_dragged_shut = False
        self.apply_split()

    def apply_split(self) -> None:
        """Size the panes from Review's width: the open evidence drawer keeps its width, and the
        queue and the proposal share the rest by ``queue_share`` (the proposal keeps at least its
        narrowest width). Until the user drags the divider, a narrow window gives the proposal
        at least ``PROPOSAL_COMFORT_WIDTH`` while the queue keeps ``QUEUE_WIDTH`` (0.8.26)."""

        splitter = self.workspace_splitter
        if splitter.count() < 3 or splitter.width() <= 0:
            return
        if self._whole:
            splitter.setSizes((splitter.width(), 0, 0))
            return
        queue_open = not self.queue_panel.isHidden()
        drawer_open = not self.evidence_drawer.isHidden()
        bar = self.proposal_scroll.verticalScrollBar().sizeHint().width()
        fields = self.proposal_content.minimumSizeHint().width()
        minimum = max(PROPOSAL_MIN_WIDTH, fields + bar + 2 * self.proposal_scroll.frameWidth())
        if (
            self._queue_hidden_for_space
            and not drawer_open
            and (splitter.width() >= minimum + QUEUE_WIDTH + splitter.handleWidth())
        ):
            self._toggle_queue()
            return
        # In one column the toggle switches panes. Keep the splitter preference intact.
        if (
            queue_open
            and not drawer_open
            and splitter.width() < minimum + 240 + splitter.handleWidth()
        ):
            if self._queue_only:
                self.inspector_panel.hide()
                splitter.setSizes((splitter.width(), 0, 0))
                return
            self._toggle_queue()
            self._queue_hidden_for_space = True
            return
        self._queue_only = False
        self.inspector_panel.show()
        # With Help beside Review there may be room for just one readable column.
        # Do not save a vertical drag as a preference for the horizontal layout.
        if (
            drawer_open
            and queue_open
            and splitter.width() < minimum + 560 + 2 * splitter.handleWidth()
        ):
            self._toggle_queue()
            self._queue_hidden_for_evidence = True
            return
        if drawer_open and splitter.width() < minimum + 320 + splitter.handleWidth():
            splitter.setOrientation(Qt.Orientation.Vertical)
            # The splitter uses the one-line minimum when dragged. Reserve the
            # wrapped instructions and the whole decision row above Evidence.
            self.decision_bar.setMinimumHeight(
                max(0, self.decision_bar.heightForWidth(splitter.width()))
            )
            height = max(0, splitter.height() - splitter.handleWidth())
            splitter.setSizes((0, height * 3 // 5, height * 2 // 5))
            return
        self.decision_bar.setMinimumHeight(0)
        splitter.setOrientation(Qt.Orientation.Horizontal)
        panes = 1 + int(queue_open) + int(drawer_open)
        available = splitter.width() - splitter.handleWidth() * (panes - 1)
        drawer = (
            min(self._evidence_restore_width, max(0, available - minimum)) if drawer_open else 0
        )
        rest = max(0, available - drawer)
        if queue_open and not self._queue_dragged_shut:
            queue = round(rest * self.queue_share)
            if self._user_queue_share is None and rest - queue < PROPOSAL_COMFORT_WIDTH:
                queue = max(rest - PROPOSAL_COMFORT_WIDTH, min(queue, QUEUE_WIDTH))
            least = PROPOSAL_MIN_WIDTH
            if self._user_queue_share is None:
                # 0.9.10: what the proposal's fields need (they were cut at 1080 px and at
                # Text size Large); it has no scroll bar for its width.
                least = minimum
            queue = min(queue, max(0, rest - least))
        else:
            queue = 0
        splitter.setSizes((queue, rest - queue, drawer))

    def flush_split_save(self) -> None:
        """Window close: a dragged position waiting to be saved is sent now; the delay stops."""

        if self._split_save_timer.isActive():
            self._split_save_timer.stop()
            self._emit_split_changed()
        if self._why_fold_save_timer.isActive():
            self._why_fold_save_timer.stop()
            self._emit_why_expanded_changed()
        # Saved only if a group or an entry differs from what is remembered.
        self.filters_rail.layout_kept.emit(True)

    # -- Why this proposal's fold (0.8.25, part W; 0.8.65: inside the top card) ----------------

    def set_why_expanded(self, expanded: bool) -> None:
        """Restore the startup fold (not sent back to be saved)."""

        self.why_panel.set_expanded(expanded)

    def _on_why_toggled(self, _expanded: bool) -> None:
        self._why_fold_save_timer.start()

    def _emit_why_expanded_changed(self) -> None:
        self.why_expanded_changed.emit(self.why_panel.is_expanded)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # Review's width changed: the panes keep their shares.
        if watched is self.workspace_splitter and event.type() == QEvent.Type.Resize:
            self._show_rail()
            self.apply_split()
        return super().eventFilter(watched, event)

    def _open_recovery(self) -> None:
        from beatneat.ui.main_window import MainWindow

        window = self.window()
        if isinstance(window, MainWindow):
            window.open_earlier_tool("rolled_back_approvals")

    def _leave_filters(self) -> None:
        self.filters_button.setChecked(False)

    def _toggle_filters(self, opened: bool) -> None:
        self._show_rail()
        if opened:
            self.filters_rail.focus_first()
        elif self.filters_button.isVisible():
            self.filters_button.setFocus()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._show_rail()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not event.spontaneous():  # not only back from the taskbar
            self.filters_rail.open_again()

    def _show_rail(self) -> None:
        """The filters rail goes with the list. 0.9.10: with Help open in a narrow window it
        leaves its room to the list, which had none."""

        self._outer.setStretchFactor(self._body, 0 if self.album_open else 1)
        if self.album_open:
            self.filters_button.hide()
            self.workspace_splitter.hide()
            self.filters_rail.hide()
            return
        if self._whole:
            self.workspace_splitter.show()
            self.filters_button.hide()
            self.filters_rail.hide()
            return
        wide = self.width() >= RAIL_PAGE_WIDTH
        focused = self.focusWidget()
        if wide and self.filters_button.isChecked():
            self.filters_button.blockSignals(True)
            self.filters_button.setChecked(False)
            self.filters_button.blockSignals(False)
            if self.queue_panel.isHidden():
                self.reveal_proposals()
            if focused is not None and self.filters_rail.isAncestorOf(focused):
                focused.setFocus()
        narrow = self.filters_button.isChecked()
        self.filters_button.setVisible(not wide)
        self.workspace_splitter.setVisible(not narrow)
        self.filters_rail.fit_width(alone=narrow)
        self.filters_rail.setVisible(narrow or (wide and not self.queue_panel.isHidden()))
        if focused and not wide and not narrow and self.filters_rail.isAncestorOf(focused):
            self.filters_button.setFocus()
        elif wide and focused is self.filters_button:
            self.filters_rail.focus_first()

    def _on_splitter_moved(self, _position: int, index: int) -> None:
        """The user dragged a divider: between the queue and the proposal (1) its share is
        remembered; beside the evidence (2) the drawer's width is, and the shares hold."""

        sizes = self.workspace_splitter.sizes()
        if len(sizes) < 3 or self.workspace_splitter.orientation() == Qt.Orientation.Vertical:
            return
        queue, proposal, drawer = sizes[:3]
        if index == 1:
            self._queue_dragged_shut = queue <= 0 and not self.queue_panel.isHidden()
            if queue > 0 and proposal > 0:
                share = queue / (queue + proposal)
                self._user_queue_share = min(
                    REVIEW_SPLIT_MAX_SHARE, max(REVIEW_SPLIT_MIN_SHARE, share)
                )
                self._split_save_timer.start()
        elif index == 2 and not self.evidence_drawer.isHidden():
            self._evidence_restore_width = drawer
            self.apply_split()

    def _emit_split_changed(self) -> None:
        if self._user_queue_share is not None:
            self.split_changed.emit(self._user_queue_share)


__all__ = [
    "APPLY_BATCH_LIMIT",
    "DECISION_CARD_GAP",
    "DEFAULT_QUEUE_SHARE",
    "EVIDENCE_WIDTH",
    "FILTER_CHIPS",
    "PROPOSAL_COMFORT_WIDTH",
    "PROPOSAL_MIN_WIDTH",
    "QUEUE_WIDTH",
    "RIGHT_COLUMN_WIDTH",
    "ButtonActionMirror",
    "ReviewApplyBar",
    "ReviewFilterChips",
    "ReviewWorkspace",
]
