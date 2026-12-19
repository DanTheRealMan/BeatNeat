"""The Duplicates workspace: groups, copies and the evidence for the selected group.

0.8.10: the groups of the duplicate-copies audit on the left (song,
artist · N copies · size), the selected group's copies in a stack (the kept copy first) or
one at a time for large groups, why the
copy is kept, and the actions Keep a different copy, Check the bytes match and Remove N copies….
More opens the fingerprint look-alikes tool. It uses the same fingerprint, byte verification,
playback and recoverable removal operations.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Any, Final

from PySide6.QtCore import (
    QEvent,
    QLineF,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QSize,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
    QResizeEvent,
    QShortcut,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabBar,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.action_overflow import ActionOverflowBar
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.duplicate_patterns_view import DuplicatePatternsView
from beatneat.ui.duplicate_ranking_view import DuplicateRankingView
from beatneat.ui.duplicate_step_keys import STEP_KEYS_HINT, step_sequences
from beatneat.ui.duplicates_presenter import (
    KEEP_CHOSEN,
    CopyView,
    GroupView,
    group_table_cells,
    list_entry,
    megabytes,
    removal_title,
    summary_text,
    video_note_text,
)
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.page_controls import PageControls
from beatneat.ui.removal_wording import duplicate_safety_text
from beatneat.ui.table_fit import TableFit, TableFitter, install_fit_menu
from beatneat.ui.table_widgets import (
    CheckableHeaderView,
    PersistentTableBehavior,
    SelectionCheckBoxTableView,
    SortableHeaderView,
    save_duplicates_preferences,
)
from beatneat.ui.theme import SPACE, table_row_height
from beatneat.ui.tool_run import STEP_PREVIEW, StepIndicator


@dataclass(frozen=True, slots=True)
class DuplicatesCallbacks:
    """Controller operations used by the evidence-only Duplicates surface."""

    verify_exact: Callable[[], None]
    auto_deduplicate: Callable[[], None]
    auto_deduplicate_all: Callable[[], None]
    refresh: Callable[[], None]
    sort_groups: Callable[[int, bool], None]
    play_selected: Callable[[], None]
    recycle_selected: Callable[[], None]
    undo_recycle: Callable[[], None]
    # 0.7.47: Play uses the built-in player (one track at a time); Stop stops it.
    stop_playback: Callable[[], None] = lambda: None


# 0.8.15: the look-alikes tables' columns fit the width (ui/table_fit.py): paths, sources
# and reasons share it; counts, durations and sizes keep their content width.
EXACT_GROUPS_FIT: Final = TableFit(elastic={1: 10, 3: 14}, compact={0: "000", 2: "000,000,000"})
GROUPS_FIT: Final = TableFit(elastic={1: 14, 2: 10, 4: 10}, compact={0: "000", 3: "00:00"})
MEMBERS_FIT: Final = TableFit(
    elastic={0: 10, 1: 14, 2: 9, 3: 9, 4: 9, 6: 8, 12: 8, 13: 14, 14: 8},
    compact={
        5: "100%",
        7: "000.0 MB",
        8: "00:00",
        9: "000 kbps",
        10: "00,000 Hz",
        11: "0",
    },
)


class LookAlikesView(QWidget):
    """Audit, compare and recoverably remove fingerprint look-alikes."""

    documentation_requested = Signal(str)
    back_requested = Signal()
    apply_requested = Signal()
    preview_cancelled = Signal()

    def __init__(
        self,
        session_factory: SessionFactory,
        callbacks: DuplicatesCallbacks,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._session_factory = session_factory
        self._callbacks = callbacks
        self.setObjectName("duplicatesLookAlikesView")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        self.back_button = QPushButton("Back to Duplicates")
        self.back_button.setObjectName("duplicatesLookAlikesBackButton")
        self.back_button.setProperty("kind", "quiet")
        self.back_button.setToolTip("Return to the groups of copies.")
        self.back_button.clicked.connect(self.back_requested)
        title_row.addWidget(self.back_button)
        title_row.addStretch(1)
        title_row.addWidget(
            DocumentationLinkButton(
                "duplicates", lambda section: self.documentation_requested.emit(section)
            )
        )
        layout.addLayout(title_row)

        title = QLabel("Fingerprint look-alikes")
        title.setObjectName("toolRunTitle")
        title.setAccessibleName("Fingerprint look-alikes")
        layout.addWidget(title)
        self.steps = StepIndicator(write_step="Apply")
        layout.addWidget(self.steps)
        # 0.8.36 (part RD, V-04): the actions fit the width; what does not fit is in More
        # (the row ran off the window's edge at 1366 px).
        actions_bar = ActionOverflowBar(
            object_name="duplicatesLookAlikesActions", accessible_name="Look-alike actions"
        )
        layout.addWidget(actions_bar)
        self.audit_button = QPushButton("Audit")
        self.audit_button.setObjectName("refreshDuplicatesButton")
        self.audit_button.setToolTip("Read the current fingerprint groups.")
        self.audit_button.clicked.connect(callbacks.refresh)
        actions_bar.addWidget(self.audit_button)
        self.verify_exact_duplicates_button = QPushButton("Verify selected bytes")
        self.verify_exact_duplicates_button.setObjectName("verifyExactDuplicatesButton")
        self.verify_exact_duplicates_button.setAccessibleName(
            "Verify selected duplicate candidate bytes"
        )
        self.verify_exact_duplicates_button.setToolTip(
            "Read and hash at most 256 current files; this cannot delete or modify media."
        )
        self.verify_exact_duplicates_button.setEnabled(False)
        self.verify_exact_duplicates_button.clicked.connect(callbacks.verify_exact)
        actions_bar.addWidget(self.verify_exact_duplicates_button)
        self.auto_deduplicate_button = QPushButton("Auto deduplicate…")
        self.auto_deduplicate_button.setObjectName("autoDeduplicateButton")
        self.auto_deduplicate_button.setAccessibleName(
            "Preview auto deduplication of selected groups"
        )
        self.auto_deduplicate_button.setToolTip(
            "For every selected group, keep the highest-scored file and move all others to "
            "recoverable storage after showing a confirmation plan. Ties use the saved "
            "duplicate ranking and a stable file path."
        )
        self.auto_deduplicate_button.setEnabled(False)
        self.auto_deduplicate_button.clicked.connect(callbacks.auto_deduplicate)
        actions_bar.addWidget(self.auto_deduplicate_button)
        self.auto_deduplicate_all_button = QPushButton("Auto deduplicate all…")
        self.auto_deduplicate_all_button.setObjectName("autoDeduplicateAllButton")
        self.auto_deduplicate_all_button.setAccessibleName(
            "Preview auto deduplication of all current groups"
        )
        self.auto_deduplicate_all_button.setToolTip(
            "Build one recoverable-removal plan for every fully loaded duplicate group, keep "
            "the highest-scored file in each group, and ask for confirmation before changing "
            "anything."
        )
        self.auto_deduplicate_all_button.setEnabled(False)
        self.auto_deduplicate_all_button.clicked.connect(callbacks.auto_deduplicate_all)
        actions_bar.addWidget(self.auto_deduplicate_all_button)
        self.selected_removal_blocked = QLabel()
        self.selected_removal_blocked.setObjectName("selectedDuplicateRemovalBlocked")
        self.selected_removal_blocked.setAccessibleName("Why Auto deduplicate is unavailable")
        self.selected_removal_blocked.setTextFormat(Qt.TextFormat.PlainText)
        self.selected_removal_blocked.setWordWrap(True)
        self.selected_removal_blocked.hide()
        layout.addWidget(self.selected_removal_blocked)
        # The words follow Where removed local files go (the controller sets them).
        self.duplicate_safety_label = QLabel(duplicate_safety_text("managed_recovery"))
        self.duplicate_safety_label.setObjectName("duplicateSafetyLabel")
        self.duplicate_safety_label.setWordWrap(True)
        layout.addWidget(self.duplicate_safety_label)
        self.duplicate_status_label = QLabel("Open this workspace to analyze current fingerprints.")
        self.duplicate_status_label.setObjectName("duplicateStatusLabel")
        layout.addWidget(self.duplicate_status_label)
        self.exact_duplicate_status = QLabel(
            "Select one fingerprint candidate group to verify full-file bytes on demand."
        )
        self.exact_duplicate_status.setObjectName("exactDuplicateStatus")
        self.exact_duplicate_status.setWordWrap(True)
        layout.addWidget(self.exact_duplicate_status)

        self.preview_panel = QFrame()
        self.preview_panel.setObjectName("lookAlikesPreview")
        preview_layout = QVBoxLayout(self.preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_heading = QLabel("Preview removal")
        preview_heading.setProperty("typeStyle", "bodyStrong")
        preview_layout.addWidget(preview_heading)
        self.preview_text = QPlainTextEdit()
        self.preview_text.setObjectName("lookAlikesPreviewText")
        self.preview_text.setAccessibleName("Planned duplicate removals")
        self.preview_text.setReadOnly(True)
        self.preview_text.setMaximumHeight(144)
        preview_layout.addWidget(self.preview_text)
        self.apply_button = QPushButton("Apply…")
        self.apply_button.setObjectName("lookAlikesApplyButton")
        self.apply_button.setProperty("kind", "remove")
        self.apply_button.setToolTip("Confirm the previewed moves to recoverable storage.")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_requested)
        clear = QPushButton("Clear preview")
        clear.setProperty("kind", "quiet")
        clear.clicked.connect(self.preview_cancelled)
        self.preview_panel.hide()
        layout.addWidget(self.preview_panel)

        self.duplicate_groups_model = QStandardItemModel(0, 5, self)
        self.duplicate_groups_model.setHorizontalHeaderLabels(
            ["Files", "Sample sources", "Fingerprint", "Duration", "Byte verification"]
        )
        self.duplicate_groups_table = SelectionCheckBoxTableView()
        self.duplicate_groups_table.setObjectName("duplicateGroupsTable")
        self.duplicate_groups_table.setAccessibleName("Duplicate fingerprint candidate groups")
        self.duplicate_groups_table.setModel(self.duplicate_groups_model)
        self.duplicate_groups_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.duplicate_groups_table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.duplicate_groups_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.duplicate_groups_table.setAlternatingRowColors(True)
        groups_header = CheckableHeaderView(self.duplicate_groups_table)
        self.duplicate_groups_table.setHorizontalHeader(groups_header)
        groups_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        groups_header.setStretchLastSection(False)
        for column, width in enumerate((70, 420, 220, 90, 170)):
            self.duplicate_groups_table.setColumnWidth(column, width)
        evidence = QSplitter(Qt.Orientation.Horizontal)
        evidence.setObjectName("lookAlikesEvidenceSplitter")
        evidence.setAccessibleName("Fingerprint groups and selected copies")
        evidence.setChildrenCollapsible(False)
        evidence.addWidget(self.duplicate_groups_table)
        member_panel = QWidget()
        member_layout = QVBoxLayout(member_panel)
        member_layout.setContentsMargins(0, 0, 0, 0)
        evidence.addWidget(member_panel)
        evidence.setSizes([450, 550])
        # 0.8.64: the groups and the selected group's files take the height left under the
        # actions (each table scrolls inside itself); they were capped at 224 and 250 px with an
        # empty band under them.
        layout.addWidget(evidence, 1)

        member_title_row = QHBoxLayout()
        member_title = QLabel("Selected group files")
        member_title.setObjectName("duplicateMemberTitle")
        member_title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        member_layout.addWidget(member_title)
        member_title_row.addStretch(1)
        self.play_duplicate_member_button = QPushButton("Play the selected file")
        self.play_duplicate_member_button.setObjectName("playDuplicateMemberButton")
        self.play_duplicate_member_button.setAccessibleName("Play the selected duplicate file")
        self.play_duplicate_member_button.setToolTip(
            "Play this file in BeatNeat's built-in player; playing another copy stops this "
            "one, so copies are compared one at a time. Double-click a row to open it in the "
            "registered Windows player instead."
        )
        self.play_duplicate_member_button.setEnabled(False)
        self.play_duplicate_member_button.clicked.connect(callbacks.play_selected)
        member_title_row.addWidget(self.play_duplicate_member_button)
        self.stop_duplicate_playback_button = QPushButton("Stop")
        self.stop_duplicate_playback_button.setObjectName("stopDuplicatePlaybackButton")
        self.stop_duplicate_playback_button.setAccessibleName("Stop playback")
        self.stop_duplicate_playback_button.setToolTip("Stop the built-in player.")
        self.stop_duplicate_playback_button.setEnabled(False)
        self.stop_duplicate_playback_button.clicked.connect(callbacks.stop_playback)
        member_title_row.addWidget(self.stop_duplicate_playback_button)
        self.recycle_duplicate_member_button = QPushButton("Move to the recovery folder…")
        self.recycle_duplicate_member_button.setObjectName("recycleDuplicateMemberButton")
        self.recycle_duplicate_member_button.setToolTip(
            "Verify a recovery copy before removing the source. Undo is available in History."
        )
        self.recycle_duplicate_member_button.setEnabled(False)
        self.recycle_duplicate_member_button.clicked.connect(callbacks.recycle_selected)
        member_title_row.addWidget(self.recycle_duplicate_member_button)
        self.undo_duplicate_recovery_button = QPushButton("Undo managed removal")
        self.undo_duplicate_recovery_button.setObjectName("undoDuplicateRecoveryButton")
        self.undo_duplicate_recovery_button.setProperty("kind", "write")
        self.undo_duplicate_recovery_button.setToolTip(
            "Restore the last network duplicate moved into the recovery folder this session. "
            "Open Activity > Duplicates to restore earlier managed removal batches."
        )
        self.undo_duplicate_recovery_button.setEnabled(False)
        self.undo_duplicate_recovery_button.clicked.connect(callbacks.undo_recycle)
        member_title_row.addWidget(self.undo_duplicate_recovery_button)
        layout.addLayout(member_title_row)

        self.duplicate_member_help = QLabel(
            "Select one group to inspect its files. Shift-click another group to select a "
            "range for a batch action."
        )
        self.duplicate_member_help.setObjectName("duplicateMemberHelp")
        self.duplicate_member_help.setAccessibleName("How to use selected group files")
        self.duplicate_member_help.setWordWrap(True)
        # Without a selected group the help takes the panel's height: its words stay at the top.
        self.duplicate_member_help.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        member_layout.addWidget(self.duplicate_member_help)

        self.duplicate_member_model = QStandardItemModel(0, 15, self)
        self.duplicate_member_model.setHorizontalHeaderLabels(
            [
                "File",
                "Path",
                "Identified title",
                "Identified artist",
                "Identified album",
                "ID confidence",
                "Identification",
                "Size",
                "Duration",
                "Bitrate",
                "Sample rate",
                "Channels",
                "Keep guidance",
                "Why",
                "Byte verification",
            ]
        )
        self.duplicate_member_table = SelectionCheckBoxTableView()
        self.duplicate_member_table.setObjectName("duplicateMemberTable")
        self.duplicate_member_table.setAccessibleName("Files in selected duplicate group")
        self.duplicate_member_table.setModel(self.duplicate_member_model)
        self.duplicate_member_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.duplicate_member_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.duplicate_member_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        member_header = CheckableHeaderView(self.duplicate_member_table)
        self.duplicate_member_table.setHorizontalHeader(member_header)
        member_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        member_header.setStretchLastSection(False)
        for column, width in enumerate(
            (180, 340, 190, 170, 190, 110, 180, 100, 90, 100, 110, 80, 180, 440, 250)
        ):
            self.duplicate_member_table.setColumnWidth(column, width)
        self.duplicate_member_table.setVisible(False)
        member_layout.addWidget(self.duplicate_member_table, 1)
        self.duplicate_keep_explanation = QLabel(
            "Select one group file to see the keep score and every contributing factor."
        )
        self.duplicate_keep_explanation.setObjectName("duplicateKeepExplanation")
        self.duplicate_keep_explanation.setAccessibleName("Explainable duplicate keep assistance")
        self.duplicate_keep_explanation.setWordWrap(True)
        self.duplicate_keep_explanation.setTextFormat(Qt.TextFormat.PlainText)
        self.duplicate_keep_explanation.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.duplicate_keep_explanation.setToolTip(
            "Scores compare technical quality and metadata completeness only. They never "
            "authorize removal and cannot determine personal preference."
        )
        self.duplicate_keep_explanation.setVisible(False)
        member_layout.addWidget(self.duplicate_keep_explanation)

        self.exact_duplicate_model = QStandardItemModel(0, 4, self)
        self.exact_duplicate_model.setHorizontalHeaderLabels(
            ["Files", "SHA-256", "Bytes", "Verified paths"]
        )
        self.exact_duplicate_table = QTableView()
        self.exact_duplicate_table.setObjectName("exactDuplicateGroupsTable")
        self.exact_duplicate_table.setAccessibleName("Verified exact-byte duplicate groups")
        self.exact_duplicate_table.setModel(self.exact_duplicate_model)
        self.exact_duplicate_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.exact_duplicate_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        exact_header = SortableHeaderView(self.exact_duplicate_table)
        self.exact_duplicate_table.setHorizontalHeader(exact_header)
        exact_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        exact_header.setStretchLastSection(False)
        for column, width in enumerate((70, 180, 100, 420)):
            self.exact_duplicate_table.setColumnWidth(column, width)
        self.exact_duplicate_table.hide()
        layout.addWidget(self.exact_duplicate_table)
        self.preview_footer = QFrame()
        self.preview_footer.setObjectName("toolRunFooter")
        preview_buttons = QHBoxLayout(self.preview_footer)
        preview_buttons.setContentsMargins(0, 8, 0, 0)
        preview_buttons.addStretch(1)
        preview_buttons.addWidget(clear)
        preview_buttons.addWidget(self.apply_button)
        self.preview_footer.hide()
        layout.addWidget(self.preview_footer)

    def fit_evidence_tables(self) -> None:
        """Fit the verified exact groups to their rows (at most 190 px) under the evidence.

        0.8.64: the groups and the selected group's files are no longer capped: they fill the
        height left under the actions and scroll inside themselves."""

        table = self.exact_duplicate_table
        rows = max(1, table.model().rowCount())
        header = table.horizontalHeader()
        chrome = 2 * table.frameWidth() + table.horizontalScrollBar().sizeHint().height()
        height = max(header.height(), header.sizeHint().height()) + chrome
        height += rows * table.verticalHeader().defaultSectionSize()
        table.setMaximumHeight(min(190, height))
        self.exact_duplicate_table.setVisible(self.exact_duplicate_model.rowCount() > 0)

    def show_preview(self, text: str) -> None:
        self.preview_text.setPlainText(text)
        self.preview_panel.setVisible(bool(text))
        self.preview_footer.setVisible(bool(text))
        self.apply_button.setEnabled(bool(text))
        if text:
            self.steps.set_current(STEP_PREVIEW)
            self.preview_text.setFocus(Qt.FocusReason.OtherFocusReason)

    def install_table_behaviors(self) -> None:
        """Attach persisted sorting after the controller has bound public models."""

        PersistentTableBehavior(
            self.exact_duplicate_table,
            self._session_factory,
            table_id="exact-duplicate-groups",
            default_widths=(70, 180, 100, 420),
            default_descending=True,
            fit=EXACT_GROUPS_FIT,
        )
        PersistentTableBehavior(
            self.duplicate_groups_table,
            self._session_factory,
            table_id="duplicate-groups",
            default_widths=(70, 420, 220, 90, 170),
            default_descending=True,
            server_sort=self._callbacks.sort_groups,
            fit=GROUPS_FIT,
        )
        PersistentTableBehavior(
            self.duplicate_member_table,
            self._session_factory,
            table_id="duplicate-members",
            default_widths=(
                180,
                340,
                190,
                170,
                190,
                110,
                180,
                100,
                90,
                100,
                110,
                80,
                180,
                440,
                250,
            ),
            fit=MEMBERS_FIT,
        )
        for table in (
            self.exact_duplicate_table,
            self.duplicate_groups_table,
            self.duplicate_member_table,
        ):
            install_fit_menu(table)


# -- 0.8.10: the refreshed Duplicates workspace ------------------------------------------

# The reasons pane can scroll at a small window height.
_REASONS_MINIMUM_HEIGHT = 64
# Qt's largest widget size (QWIDGETSIZE_MAX): no fixed or maximum size.
_UNBOUNDED = 16_777_215


# Between a group's title and its artist on the list's one line.
GROUP_ARTIST_SEPARATOR = " · "


@dataclass(frozen=True, slots=True)
class GroupRowText:
    """What a groups-list row shows: the title, and the artist after it ("" with no room)."""

    title: str
    artist: str
    title_rect: QRect
    artist_rect: QRect


def group_row_text(font: QFont, rect: QRect, title: str, artist: str) -> GroupRowText:
    """Lay out "Title · Artist" on one line in ``rect``: the title in body-strong, the artist
    (after the separator) in ``font``. A narrow row shortens the artist first; once not even its
    first letter fits, the artist goes and the title is shortened."""

    strong = QFont(font)
    strong.setWeight(QFont.Weight.DemiBold)
    bold, plain = QFontMetrics(strong), QFontMetrics(font)
    width = max(0, rect.width())
    title_width = bold.horizontalAdvance(title)
    shown_artist = ""
    if artist:
        room = width - title_width - plain.horizontalAdvance(GROUP_ARTIST_SEPARATOR)
        elided = plain.elidedText(artist, Qt.TextElideMode.ElideRight, room) if room > 0 else ""
        if elided.rstrip("…"):
            shown_artist = elided
    shown_title = title
    if not shown_artist:
        shown_title = bold.elidedText(title, Qt.TextElideMode.ElideRight, width)
        title_width = min(width, bold.horizontalAdvance(shown_title))
    title_rect = QRect(rect.left(), rect.top(), title_width, rect.height())
    artist_rect = QRect(
        rect.left() + title_width, rect.top(), max(0, width - title_width), rect.height()
    )
    return GroupRowText(shown_title, shown_artist, title_rect, artist_rect)


class _GroupListDelegate(QStyledItemDelegate):
    """A group in the list on one line (0.8.64): the song in body-strong, then " · " and the
    artist in the secondary text colour, so both show at every Row height (the artist was a
    second line, cut off at 28 px). Library and Review show a song's title and artist each on
    one line too. The text starts where the other columns' text does (the item's padding)."""

    def row_text(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> GroupRowText:
        """What the row at ``index`` shows, and where, in ``option``'s cell."""

        surface = QStyleOptionViewItem(option)
        self.initStyleOption(surface, index)
        widget = surface.widget
        style = widget.style() if widget is not None else None
        rect = (
            style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, surface, widget)
            if style is not None
            else option.rect.adjusted(7, 2, -7, -2)
        )
        return group_row_text(
            option.font,
            rect,
            str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
            str(index.data(GROUP_DETAIL_ROLE) or ""),
        )

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        surface = QStyleOptionViewItem(option)
        self.initStyleOption(surface, index)
        surface.text = ""
        widget = surface.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, surface, painter, widget)
        row = self.row_text(option, index)
        strong = QFont(option.font)
        strong.setWeight(QFont.Weight.DemiBold)
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        painter.save()
        painter.setClipRect(option.rect)
        # The selected row has the accent's soft fill (the style sheet): the title stays the
        # text colour and the artist the secondary text colour in both themes.
        painter.setPen(option.palette.color(QPalette.ColorRole.Text))
        painter.setFont(strong)
        painter.drawText(row.title_rect, flags, row.title)
        if row.artist:
            painter.setPen(group_artist_colour(widget))
            painter.setFont(option.font)
            painter.drawText(row.artist_rect, flags, f"{GROUP_ARTIST_SEPARATOR}{row.artist}")
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        # One line: the Row height setting decides the row's height (the rows are fixed).
        return QSize(220, super().sizeHint(option, index).height())


def group_artist_colour(widget: QWidget | None) -> QColor:
    """The groups list's artist colour: the theme's secondary text (``text2``)."""

    tokens = theme_tokens(widget) if widget is not None else {}
    return QColor(tokens.get("text2", "#A5AFC2"))


# The groups list's roles: the group id, its artist and its sort key.
GROUP_ID_ROLE = int(Qt.ItemDataRole.UserRole) + 1
GROUP_DETAIL_ROLE = int(Qt.ItemDataRole.UserRole) + 2
GROUP_SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 3


class _Waveform(QWidget):
    def __init__(self, peaks: tuple[float, ...], *, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._peaks = peaks
        self.setObjectName("duplicateWaveform")
        self.setAccessibleName(f"First 30 seconds of audio in {name}")
        self.setToolTip("First 30 seconds. Each line shows the peak level in half a second.")
        self.setFixedHeight(36)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        middle = self.height() / 2
        tokens = theme_tokens(self)
        painter.setPen(QColor(tokens["line_strong"]))
        painter.drawLine(QLineF(0, middle, self.width(), middle))
        painter.setPen(QPen(QColor(tokens["accent"]), 1.5))
        step = self.width() / 60
        for index, peak in enumerate(self._peaks):
            x = (index + 0.5) * step
            height = 0.5 + peak * (middle - 2)
            painter.drawLine(QLineF(x, middle - height, x, middle + height))
        painter.end()


class _PaneScroll(QScrollArea):
    """A pane's own scroll area (0.8.64): it takes the height its pane is given, and its content
    scrolls inside it when longer. Its size hint is its content's, so a pane with room shows all
    of it; its minimum is ``minimum_height``, so a long content never pushes the panes taller
    than the space below the drag bar."""

    def __init__(self, object_name: str, parent: QWidget, *, minimum_height: int) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._minimum_height = minimum_height

    def sizeHint(self) -> QSize:
        content = self.widget()
        if content is None:
            return super().sizeHint()
        hint = content.sizeHint()
        frame = 2 * self.frameWidth()
        return QSize(hint.width() + frame, hint.height() + frame)

    def minimumSizeHint(self) -> QSize:
        content = self.widget()
        # The content is as wide as the viewport (no horizontal scrolling): never narrower than
        # its own minimum, with room for the vertical scroll bar.
        width = 0 if content is None else content.minimumSizeHint().width()
        bar = self.verticalScrollBar().sizeHint().width()
        return QSize(width + bar + 2 * self.frameWidth(), self._minimum_height)


# 0.8.64: a copy's details scroll inside its pane below this height (about two lines).
_CARD_BODY_MINIMUM = 44


class _CopyTag(QLabel):
    """Keep the whole decision visible beside the cover, including the Selected suffix."""

    def fit_text(self) -> None:
        # The column can give a left-aligned chip less than the width used to measure
        # the row. Reserve the lines at the chip's actual width, and release them again
        # when a wider card, a smaller font or another selection needs fewer lines.
        needed = self.heightForWidth(self.width())
        if needed > 0 and needed != self.minimumHeight():
            self.setMinimumHeight(needed)

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if (
            event.type()
            in (
                QEvent.Type.Resize,
                QEvent.Type.Show,
                QEvent.Type.FontChange,
                QEvent.Type.StyleChange,
            )
            and self.isVisible()
        ):
            self.fit_text()
        return handled


class CopyCard(QFrame):
    """One copy: Keep or Remove, its place, file, quality, length, tags, cover, Plex, Play.

    0.8.64: a pane as tall as the space it is given (the Keep
    and Remove panes use all the height below the drag bar). The tag stays at its top and Play
    and Remove this copy at its bottom; the details between them scroll inside the pane when
    they are longer than it."""

    play_requested = Signal(str)
    remove_toggled = Signal(str, bool)

    FIELDS: Final = ("File", "Quality", "Length", "Tags", "Cover", "Plex")

    def __init__(
        self, copy: CopyView, parent: QWidget | None = None, *, cover_led: bool = False
    ) -> None:
        super().__init__(parent)
        self.copy = copy
        self.setObjectName("duplicateCopyCard")
        self.setProperty("keep", copy.keep)
        self.setAccessibleName(f"{copy.tag}: {copy.heading}, {copy.file}")
        self.setMinimumWidth(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        vertical_margin = SPACE[2] if cover_led else SPACE[3]
        layout.setContentsMargins(14, vertical_margin, 14, vertical_margin)
        layout.setSpacing(SPACE[2])
        self.tag_label = _CopyTag(copy.tag, self)
        self.tag_label.setObjectName("duplicateCopyTag")
        self.tag_label.setProperty("tone", "accent" if copy.keep else "neutral")
        self.tag_label.setProperty("emphasis", "solid")
        self.tag_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        # Word wrap enables height-for-width. Set it after the policy so Selected stays visible.
        self.tag_label.setWordWrap(True)
        self.artwork: QLabel | None = None
        self._cover_loaded = False
        self._cover_difference: QLabel | None = None
        self.values: dict[str, QLabel] = {}

        self.play_button = QPushButton("Play", self)
        self.play_button.setObjectName("duplicateCopyPlayButton")
        self.play_button.setAccessibleName(f"Play {copy.file}")
        self.play_button.setToolTip(
            "Play this copy in the built-in player; playing another copy stops this one."
        )
        self.play_button.clicked.connect(lambda: self.play_requested.emit(copy.path))

        self.body = _PaneScroll("duplicateCopyCardBody", self, minimum_height=_CARD_BODY_MINIMUM)
        self.body.setAccessibleName(f"Details of {copy.file}")
        content = QWidget(self.body.viewport())
        content.setObjectName("duplicateCopyCardContent")
        details = QVBoxLayout(content)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(SPACE[2])
        heading = self._detail(copy.heading, "duplicateCopyHeading", "bodyStrong")
        heading.setToolTip(copy.path)
        if cover_led:
            self._add_cover_header(layout, heading)
            play_row = QHBoxLayout()
            play_row.addWidget(self.play_button)
            self._add_waveform(play_row, cover_led=True)
            layout.addLayout(play_row)
            self._add_format(details)
        else:
            layout.addWidget(self.tag_label)
            details.addWidget(heading)
            self._add_waveform(details, cover_led=False)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        facts = list(
            zip(
                self.FIELDS,
                (copy.file, copy.quality, copy.length, copy.tags, copy.cover, copy.plex),
                strict=True,
            )
        )
        if cover_led:
            facts = facts[2:]
        if copy.decoded:
            facts.append(("Decoded audio", copy.decoded))
        if cover_led and copy.size:
            facts.append(("Size", copy.size))
        differences = {"Length": copy.duration_difference, "Plex": copy.plex_difference}
        for row, (name, value) in enumerate(facts):
            label = self._detail(name, "duplicateCopyFieldLabel", "caption")
            text = self._detail(value, f"duplicateCopy{name}")
            text.setToolTip(copy.path if name == "File" else value)
            text.setAccessibleName(f"{name}: {value}")
            grid.addWidget(label, row, 0, Qt.AlignmentFlag.AlignTop)
            cell = QVBoxLayout()
            cell.setSpacing(0)
            cell.addWidget(text)
            if cover_led and (difference := differences.get(name)):
                cell.addWidget(self._detail(difference, "duplicateCopyDifference", "caption"))
            if cover_led and name == "Cover" and copy.compilation:
                self._cover_difference = self._detail(
                    "compilation cover", "duplicateCopyDifference", "caption"
                )
                self._cover_difference.hide()
                cell.addWidget(self._cover_difference)
            if cover_led and copy.deciding_field == name:
                cell.addWidget(self._decision_chip(), 0, Qt.AlignmentFlag.AlignLeft)
            grid.addLayout(cell, row, 1)
            self.values[name] = text
        details.addLayout(grid)
        if cover_led:
            reason = copy.reason
            if copy.deciding_fact and not copy.deciding_field:
                reason = f"Kept for {copy.deciding_fact}."
            if reason:
                details.addWidget(self._detail(reason, "duplicateCopyReason", "caption"))
        details.addStretch(1)
        self.body.setWidget(content)
        layout.addWidget(self.body, 1)
        footer = QHBoxLayout()
        if not cover_led:
            footer.addWidget(self.play_button)
        footer.addStretch(1)
        self.remove_check: QCheckBox | None = None
        if copy.removable:
            self.remove_check = QCheckBox("Remove this copy", self)
            self.remove_check.setObjectName("duplicateCopyRemoveCheck")
            self.remove_check.setChecked(not copy.keep)
            self.remove_check.setAccessibleName(f"Remove this copy: {copy.file}")
            self.remove_check.toggled.connect(
                lambda checked: self.remove_toggled.emit(copy.path, checked)
            )
            footer.addWidget(self.remove_check)
        if footer.count() > 1:
            layout.addLayout(footer)

    def mark_selected(self, selected: bool) -> None:
        self.tag_label.setText(f"{self.copy.tag} · Selected" if selected else self.copy.tag)
        if self.tag_label.isVisible():
            self.tag_label.fit_text()
        self.setAccessibleDescription("Selected copy" if selected else "")

    def _detail(self, words: str, name: str, style: str = "body") -> QLabel:
        label = QLabel(words, self)
        label.setObjectName(name)
        label.setProperty("copyCardDetail", True)
        label.setProperty("typeStyle", style)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _decision_chip(self) -> QLabel:
        chip = QLabel("Decides", self)
        chip.setObjectName("duplicateCopyDecides")
        chip.setProperty("tone", "accent")
        chip.setProperty("emphasis", "solid")
        chip.setToolTip(self.copy.deciding_fact)
        chip.setAccessibleName(f"Decides: {self.copy.deciding_fact}")
        return chip

    def _add_cover_header(self, layout: QVBoxLayout, heading: QLabel) -> None:
        self.artwork = QLabel("Reading cover…", self)
        self.artwork.setObjectName("duplicateCopyArtwork")
        self.artwork.setAccessibleName("Reading embedded cover")
        self.artwork.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artwork.setWordWrap(True)
        self.artwork.setFixedSize(104, 104)
        header = QHBoxLayout()
        header.setSpacing(SPACE[3])
        header.addWidget(self.artwork, 0, Qt.AlignmentFlag.AlignTop)
        description = QVBoxLayout()
        description.setSpacing(SPACE[1])
        description.addWidget(self.tag_label, 0, Qt.AlignmentFlag.AlignLeft)
        description.addWidget(heading)
        filename = self._detail(self.copy.file, "duplicateCopyFile", "caption")
        filename.setToolTip(self.copy.path)
        self.values["File"] = filename
        description.addWidget(filename)
        if self.copy.deciding_field in {"Folder", "File"}:
            description.addWidget(self._decision_chip(), 0, Qt.AlignmentFlag.AlignLeft)
        description.addStretch(1)
        header.addLayout(description, 1)
        layout.addLayout(header)

    def _add_waveform(self, layout: QBoxLayout, *, cover_led: bool) -> None:
        peaks = self.copy.waveform
        if peaks:
            layout.addWidget(_Waveform(peaks, name=self.copy.file, parent=self), 1)
        elif cover_led or peaks == ():
            words = "Waveform unavailable" if peaks == () else "Waveform not measured"
            layout.addWidget(self._detail(words, "duplicateWaveformNotice", "caption"), 1)

    def _add_format(self, layout: QVBoxLayout) -> None:
        copy = self.copy
        line = self._detail(copy.format_line or copy.quality, "duplicateCopyFormat", "heading")
        self.values["Quality"] = line
        quality = QHBoxLayout()
        quality.setSpacing(SPACE[2])
        quality.addWidget(line, 1)
        if copy.deciding_field == "Quality":
            quality.addWidget(self._decision_chip(), 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(quality)
        bar = QProgressBar(self)
        bar.setObjectName("duplicateCopyQualityBar")
        bar.setTextVisible(False)
        # One shared scale, with the last part reserved for lossless audio.
        bar.setRange(0, 410)
        bar.setValue(410 if copy.lossless else min(390, copy.bitrate))
        bar.setFixedHeight(6)
        words = (
            "Lossless audio"
            if copy.lossless
            else (
                f"{copy.bitrate} kbps on the shared bit rate scale."
                if copy.bitrate
                else "Bit rate not measured"
            )
        )
        bar.setAccessibleName(words)
        bar.setToolTip(words)
        layout.addWidget(bar)

    def set_cover(self, image: QImage | None, words: str) -> None:
        artwork = self.artwork
        if artwork is None or self._cover_loaded:
            return
        self._cover_loaded = True
        if image is not None and not image.isNull():
            scale = artwork.devicePixelRatioF()
            side = round((artwork.width() - 2) * scale)
            pixmap = QPixmap.fromImage(image).scaled(
                side,
                side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pixmap.setDevicePixelRatio(scale)
            artwork.setPixmap(pixmap)
            artwork.setAccessibleName(f"Embedded cover for {self.copy.file}")
        else:
            artwork.setText(words)
            artwork.setAccessibleName(words)
        artwork.setToolTip(words)
        fact = self.values["Cover"]
        fact.setText(words)
        fact.setAccessibleName(f"Cover: {words}")
        fact.setToolTip(words)
        if self._cover_difference is not None:
            self._cover_difference.setVisible(image is not None)


class _FitScrollArea(QScrollArea):
    """A scroll area as tall as its content when there is room (it scrolls only when not)."""

    def sizeHint(self) -> QSize:
        content = self.widget()
        if content is None:
            return super().sizeHint()
        hint = content.sizeHint()
        frame = 2 * self.frameWidth()
        return QSize(hint.width() + frame, hint.height() + frame)

    def minimumSizeHint(self) -> QSize:
        return QSize(120, 120)


_GROUP_SECONDARY_COLUMNS = frozenset({2, 3, 4, 5})
_GROUP_PAGE_SIZE = 250
_GROUP_LIST_ID = "duplicate-compare-book"
_GROUP_DEFAULT_WIDTHS = (230, 56, 125, 125, 145, 126, 86)


class DuplicateComparison(QFrame):
    """The selected group's stack of copies, ranking evidence and actions."""

    play_requested = Signal(str)
    remove_toggled = Signal(str, bool)
    keep_chosen = Signal(str)
    byte_check_requested = Signal()
    remove_requested = Signal()
    remove_anyway_requested = Signal()
    settings_requested = Signal()
    analyse_requested = Signal()
    waveforms_requested = Signal()
    copy_selected = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        table_parent: QWidget | None = None,
        reasons_parent: QWidget | None = None,
        footer_parent: QWidget | None = None,
    ) -> None:
        """The comparison; its copies table, reasons pane and buttons are made in the part of
        the page that shows them (0.8.65), else in the comparison itself. A part made here and
        placed there told every widget in it that its style changed: 12 ms of the page's first
        open."""

        super().__init__(parent)
        self.setObjectName("duplicatesComparison")
        self.setAccessibleName("The copies of the selected group")
        self.view: GroupView | None = None
        self._selected_path: str | None = None
        self._step_mode = False
        self._compact_threshold = 6
        self._compact = False
        self._scroll_after_fit: tuple[str | None, int | None] | None = None
        self._checking_bytes = False
        self._width_timer = deferred_layout_timer(self, self._fit_cards)
        # 0.8.21: called with each copy's card as it is built (its right-click menu).
        self.card_menu_hook: Callable[[CopyCard], None] | None = None
        outer = QVBoxLayout(self)
        self._comparison_layout = outer
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SPACE[2])

        self.empty_label = QLabel("Select a group in the table to compare its copies.", self)
        self.empty_label.setObjectName("duplicatesEmpty")
        self.empty_label.setWordWrap(True)
        outer.addWidget(self.empty_label)

        self.title_label = QLabel(self)
        self.title_label.setObjectName("duplicateComparisonTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setProperty("typeStyle", "heading")
        self.title_label.setWordWrap(True)
        outer.addWidget(self.title_label)
        self.proof_label = QLabel(self)
        self.proof_label.setObjectName("duplicateComparisonProof")
        self.proof_label.setTextFormat(Qt.TextFormat.PlainText)
        self.proof_label.setProperty("typeStyle", "caption")
        self.proof_label.setWordWrap(True)
        outer.addWidget(self.proof_label)

        self.cards_scroll = _FitScrollArea(self)
        self.cards_scroll.setObjectName("duplicateCopiesScroll")
        self.cards_scroll.setAccessibleName("Copies in this group")
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.copy_table = self._build_copy_table(table_parent or self)
        self.cards_host = QWidget(self.cards_scroll.viewport())
        self.cards_host.setObjectName("duplicateCopiesHost")
        self.cards_host.setProperty("stacked", True)
        self.cards_layout = QVBoxLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(SPACE[3])
        self.reasons_scroll = _PaneScroll(
            "duplicatesReasonsScroll",
            reasons_parent or self,
            minimum_height=_REASONS_MINIMUM_HEIGHT,
        )
        self.reasons_scroll.setAccessibleName("Why this copy is kept")
        reasons = QWidget(self.reasons_scroll.viewport())
        reasons.setObjectName("duplicatesReasons")
        reasons_layout = QVBoxLayout(reasons)
        reasons_layout.setContentsMargins(SPACE[2], 0, SPACE[2], 0)
        reasons_layout.setSpacing(SPACE[3])
        self.cards_scroll.setWidget(self.cards_host)
        outer.addWidget(self.cards_scroll, 1)
        # With no group (the empty state) this takes the spare height instead, so the actions
        # keep their place at the bottom.
        self._empty_stretch = outer.count()
        outer.addStretch(0)
        self.cards: list[CopyCard] = []

        self.why_box = QFrame(reasons)
        self.why_box.setObjectName("duplicatesWhyKept")
        why_layout = QVBoxLayout(self.why_box)
        why_layout.setContentsMargins(14, 10, 14, 10)
        why_layout.setSpacing(4)
        why_caption = QLabel("Why this copy is kept", self.why_box)
        why_caption.setObjectName("duplicatesWhyKeptCaption")
        why_caption.setProperty("typeStyle", "heading")
        why_caption.setWordWrap(True)
        why_layout.addWidget(why_caption)
        self.why_label = QLabel(self.why_box)
        self.why_label.setObjectName("duplicatesWhyKeptText")
        self.why_label.setWordWrap(True)
        self.why_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        why_layout.addWidget(self.why_label)
        self.settings_link = QPushButton("Ranking order in Settings", self.why_box)
        self.settings_link.setObjectName("duplicatesOrderSettingButton")
        self.settings_link.setProperty("kind", "quiet")
        self.settings_link.setProperty("actionIcon", NO_ACTION_ICON)
        self.settings_link.setToolTip(
            "Open the duplicate copies settings: which copy the ranking keeps, and in which order "
            "it compares them."
        )
        self.settings_link.clicked.connect(self.settings_requested)
        # A narrow window clips the link instead of widening the comparison.
        self.settings_link.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.settings_link.setMinimumWidth(min(220, self.settings_link.sizeHint().width()))
        why_layout.addWidget(self.settings_link, 0, Qt.AlignmentFlag.AlignLeft)
        reasons_layout.addWidget(self.why_box)
        self.ranking = DuplicateRankingView(reasons, ladder=True)
        reasons_layout.addWidget(self.ranking)
        self.encoding_label = QLabel("Encoding facts", reasons)
        self.encoding_label.setProperty("typeStyle", "label")
        self.encoding = QLabel(reasons)
        self.encoding.setProperty("typeStyle", "caption")
        self.encoding.setTextFormat(Qt.TextFormat.PlainText)
        self.encoding.setWordWrap(True)
        for widget in (self.encoding_label, self.encoding):
            widget.hide()
            reasons_layout.addWidget(widget)
        self.analyse_button = QPushButton("Analyse the audio", reasons)
        self.analyse_button.setObjectName("duplicateAnalyseAudioButton")
        self.analyse_button.setMinimumHeight(24)
        self.analyse_button.clicked.connect(self.analyse_requested)
        reasons_layout.addWidget(self.analyse_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.waveforms_button = QPushButton("Show 30-second waveforms", reasons)
        self.waveforms_button.setObjectName("duplicateWaveformsButton")
        self.waveforms_button.setToolTip("Measure the first 30 seconds of up to nine copies.")
        self.waveforms_button.setMinimumHeight(24)
        self.waveforms_button.clicked.connect(self.waveforms_requested)
        reasons_layout.addWidget(self.waveforms_button, 0, Qt.AlignmentFlag.AlignLeft)
        reasons_layout.addStretch(1)
        self.reasons_scroll.setWidget(reasons)

        self.footer = QWidget(footer_parent or self)
        footer_layout = QVBoxLayout(self.footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(SPACE[2])
        self.note_label = QLabel(self.footer)
        self.note_label.setObjectName("duplicatesGroupNote")
        self.note_label.setProperty("tone", "neutral")
        self.note_label.setWordWrap(True)
        footer_layout.addWidget(self.note_label)

        actions = QHBoxLayout()
        actions.setSpacing(SPACE[2])
        # 0.8.21: a push button with a menu, the size of the buttons beside it.
        self.keep_other_button = QPushButton("Keep a different copy", self.footer)
        self.keep_other_button.setObjectName("duplicatesKeepOtherButton")
        self.keep_other_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.keep_other_button.setProperty("menuButton", True)
        self.keep_menu = QMenu(self.keep_other_button)
        self.keep_menu.setObjectName("duplicatesKeepOtherMenu")
        self.keep_other_button.setMenu(self.keep_menu)
        actions.addWidget(self.keep_other_button)
        self.byte_check_button = QPushButton("Check the bytes match", self.footer)
        self.byte_check_button.setObjectName("duplicatesByteCheckButton")
        self.byte_check_button.setToolTip("Read every copy in full and compare their bytes.")
        self.byte_check_button.clicked.connect(self.byte_check_requested)
        actions.addWidget(self.byte_check_button)
        self.byte_result_label = QLabel(self.footer)
        self.byte_result_label.setObjectName("duplicatesByteCheckResult")
        self.byte_result_label.setWordWrap(True)
        actions.addStretch(1)
        self.remove_button = QPushButton("Remove copies…", self.footer)
        self.remove_button.setObjectName("duplicatesRemoveButton")
        self.remove_button.setProperty("kind", "remove")
        self.remove_button.setToolTip(
            "Review where the copies marked Remove will go and what the kept copy will receive "
            "before confirming the removal."
        )
        self.remove_button.clicked.connect(self.remove_requested)
        actions.addWidget(self.remove_button)
        self.remove_anyway_button = QPushButton("Remove anyway\u2026", self.footer)
        self.remove_anyway_button.setObjectName("duplicateRemoveAnyway")
        self.remove_anyway_button.setProperty("kind", "remove")
        self.remove_anyway_button.setToolTip(
            "Preview removal for this group on different albums. A separate confirmation applies."
        )
        self.remove_anyway_button.clicked.connect(self.remove_anyway_requested)
        actions.addWidget(self.remove_anyway_button)
        footer_layout.addLayout(actions)
        self.byte_availability = QLabel(self.footer)
        self.byte_availability.setObjectName("duplicatesByteCheckAvailability")
        self.byte_availability.setWordWrap(True)
        self.byte_availability.hide()
        footer_layout.addWidget(self.byte_availability)
        # The byte check's result on its own line, so the actions never widen the comparison;
        # shown once there is a result (0.8.64: an empty line took height from the panes).
        footer_layout.addWidget(self.byte_result_label)
        if footer_parent is None:
            outer.addWidget(self.footer)
        self.byte_result_label.hide()
        self.show_group(None)

    def fit_reasons(self, narrow: bool) -> None:
        """Wrap long controls so the reasons leave room for the selected copy."""

        self.settings_link.setText(
            "Ranking order\nin Settings" if narrow else "Ranking order in Settings"
        )
        self.settings_link.setMinimumWidth(min(220, self.settings_link.sizeHint().width()))
        self.waveforms_button.setText(
            "Show 30-second\nwaveforms" if narrow else "Show 30-second waveforms"
        )

    def _build_copy_table(self, parent: QWidget) -> QTableWidget:
        table = QTableWidget(0, 6, parent)
        table.setObjectName("duplicateCompactCopyTable")
        table.setAccessibleName("Copies. Select a row to open its full evidence.")
        table.setHorizontalHeaderLabels(["Copy", "Plan", "Quality", "Decoded", "Folder", "Plex"])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setWordWrap(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().hide()
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        for column, width in enumerate((64, 105, 117, 105, 180, 89)):
            table.setColumnWidth(column, width)
        header.setMinimumSectionSize(36)
        header.moveSection(header.visualIndex(4), 1)
        header.moveSection(header.visualIndex(2), 2)
        table.setColumnWidth(0, header.sectionSizeHint(0))
        table.setColumnWidth(1, 104)
        table.setColumnWidth(2, 100)
        table.setColumnHidden(3, True)
        table.setColumnHidden(5, True)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        TableFitter(table, TableFit(elastic={4: 8}))
        table.setSortingEnabled(True)
        table.currentCellChanged.connect(self._copy_row_changed)
        table.hide()
        return table

    def set_compact_threshold(self, threshold: int) -> None:
        if threshold != self._compact_threshold:
            self._compact_threshold = threshold
            self._show_copy_table(self._selected_path)

    def _show_copy_table(
        self, selected_path: str | None = None, *, scroll_position: int | None = None
    ) -> None:
        self._compact = len(self.cards) >= self._compact_threshold
        table = self.copy_table
        table.blockSignals(True)
        table.setSortingEnabled(False)
        table.setRowCount(len(self.cards))
        selected = 0
        for row, card in enumerate(self.cards):
            copy = card.copy
            if copy.path == selected_path:
                selected = row
            values = (
                row + 1,
                "Remove" if not copy.keep else copy.tag,
                " · ".join(copy.quality.split(" · ")[:2]),
                copy.decoded,
                copy.heading,
                copy.plex,
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem()
                cell.setData(Qt.ItemDataRole.DisplayRole, value or "—")
                cell.setToolTip(copy.path if column in {0, 4} else str(value))
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, row)
                table.setItem(row, column, cell)
        selected_item = table.item(selected, 0)
        table.setSortingEnabled(True)
        if selected_item is not None:
            table.setCurrentItem(selected_item)
        table.blockSignals(False)
        table.setVisible(bool(self.cards))
        self.title_label.setText("Selected copy" if self._compact else "Compare copies")
        self._display_selected_copy(selected)
        self._scroll_after_fit = (self._selected_path, scroll_position)
        self._width_timer.start()

    def _copy_row_changed(self, row: int, *_previous: int) -> None:
        copy_index = self._copy_index(row)
        if copy_index is None:
            return
        self._scroll_after_fit = None
        self._display_selected_copy(copy_index)
        self._scroll_to_selected()

    def _scroll_to_selected(self) -> None:
        bar = self.cards_scroll.verticalScrollBar()
        if (
            not self._compact
            and (index := self._copy_index(self.copy_table.currentRow())) is not None
        ):
            card = self.cards[index]
            top = card.mapTo(self.cards_scroll.viewport(), QPoint(0, 0)).y()
            bar.setValue(bar.value() + top)
        else:
            bar.setValue(0)

    def _display_selected_copy(self, selected: int) -> None:
        for row, card in enumerate(self.cards):
            card.setVisible(not self._compact or row == selected)
            card.mark_selected(not self._compact and row == selected)
        path = self.cards[selected].copy.path if self.cards else None
        self._set_selected_path(path)
        self._set_copy_summary(selected)

    def _set_copy_summary(self, index: int) -> None:
        view = self.view
        if view is not None:
            saving = f" · {megabytes(view.bytes_freed)} to free" if view.removable else ""
            self.proof_label.setText(
                f"{view.proof} · {len(view.copies):,} copies{saving} · "
                f"Copy {index + 1:,} of {len(view.copies):,}"
            )
        facts = view.copies[index].encoding_facts if view and view.copies else ()
        self.encoding.setText("\n".join(f"{name} — {value}" for name, value in facts))
        self.encoding.setVisible(bool(facts))
        self.encoding_label.setVisible(bool(facts))

    def _set_selected_path(self, path: str | None) -> None:
        self._selected_path = path
        self.copy_selected.emit(path or "")

    def _copy_index(self, row: int) -> int | None:
        item = self.copy_table.item(row, 0) if row >= 0 else None
        return int(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def show_group(
        self, view: GroupView | None, *, busy: bool = False, files_removed: int | None = None
    ) -> None:
        """Show one group (None: the empty state)."""

        copy_index = self._copy_index(self.copy_table.currentRow())
        selected_path = (
            self.cards[copy_index].copy.path
            if view is not None
            and self.view is not None
            and view.group_id == self.view.group_id
            and copy_index is not None
            else None
        )
        changed_group = self.view is None or view is None or view.group_id != self.view.group_id
        scroll_position = None
        if not changed_group and view is not None and selected_path is not None:
            old_order = tuple(card.copy.path for card in self.cards)
            new_order = tuple(copy.path for copy in view.copies)
            if old_order == new_order:
                scroll_position = self.cards_scroll.verticalScrollBar().value()
        self.view = view
        if changed_group:
            self._show_byte_result("")
        for card in self.cards:
            card.hide()
            card.deleteLater()
        self.cards = []
        empty = view is None
        self.empty_label.setVisible(empty)
        for widget in (self.title_label, self.proof_label, self.cards_scroll, self.why_box):
            widget.setVisible(not empty)
        self._comparison_layout.setStretch(self._empty_stretch, int(empty))
        self.byte_result_label.setVisible(not empty and bool(self.byte_result_label.text()))
        self.note_label.setVisible(bool(view and view.note))
        override = bool(view and view.open_album_override)
        self.remove_anyway_button.setVisible(override)
        self.remove_button.setVisible(not override)
        self.remove_anyway_button.setEnabled(not busy)
        self.ranking.set_ranking(
            () if view is None else view.ranking_rules,
            () if view is None or view.user_chose else view.ranking_rounds,
        )
        self.analyse_button.setVisible(
            view is not None and any(copy.decoded == "Not measured" for copy in view.copies)
        )
        self.waveforms_button.setVisible(
            view is not None and any(copy.waveform is None for copy in view.copies)
        )
        if view is None:
            self._show_copy_table()
            # The actions keep their place (disabled), so the layout never jumps.
            self.byte_availability.hide()
            self.byte_result_label.clear()
            self.keep_menu.clear()
            for button in (self.keep_other_button, self.byte_check_button, self.remove_button):
                button.setEnabled(False)
            self.remove_button.setText("Remove copies…")
            return
        for copy in view.copies:
            card = CopyCard(copy, self.cards_host, cover_led=True)
            card.play_requested.connect(self.play_requested)
            card.remove_toggled.connect(self.remove_toggled)
            if self.card_menu_hook is not None:
                # 0.8.21: the copy's right-click menu (ui/track_menu_controller.py).
                self.card_menu_hook(card)
            # 0.8.64: no top alignment: each pane is as tall as the copies' row.
            self.cards_layout.addWidget(card, 1)
            self.cards.append(card)
        self.set_step_mode(self._step_mode)
        self._show_copy_table(selected_path, scroll_position=scroll_position)
        self._order_copy_controls()
        self.cards_scroll.updateGeometry()
        self.why_label.setText(view.why)
        self.note_label.setText(view.note)
        self._fill_keep_menu(view)
        count = sum(1 for copy in view.copies if not copy.keep)
        # A whole-album decision can remove files outside this pair. Wait for its preview
        # before naming a total, while still letting the user request the full check.
        if files_removed is None and not (view.album_decided or view.album_cluster_id):
            files_removed = count
        self.remove_button.setText(
            f"{removal_title(files_removed)}…" if files_removed else "Remove copies…"
        )
        self.remove_button.setEnabled(view.removable and count > 0 and not busy)
        self._update_byte_action(busy)

    def _order_copy_controls(self) -> None:
        order: list[QWidget] = [self.copy_table, self.cards_scroll]
        for card in self.cards:
            order.extend((card.play_button, card.body))
            if card.remove_check is not None:
                order.append(card.remove_check)
        order.extend(
            (
                self.reasons_scroll,
                self.settings_link,
                self.analyse_button,
                self.waveforms_button,
                self.keep_other_button,
                self.byte_check_button,
                self.remove_button,
                self.remove_anyway_button,
            )
        )
        for first, second in pairwise(order):
            QWidget.setTabOrder(first, second)

    def set_byte_result(self, group_id: str, text: str) -> None:
        """Show a result for the group the worker actually checked."""
        if (
            self.view is not None
            and self.view.group_id == group_id
            and self.byte_result_label.text() != text
        ):
            self._show_byte_result(text)

    def _show_byte_result(self, text: str) -> None:
        self.byte_result_label.setText(text)
        self.byte_result_label.setVisible(bool(text) and self.view is not None)
        self._width_timer.start()

    def set_step_mode(self, enabled: bool) -> None:
        # 0.8.64: the panes fill the height in the split view too, so Step through changes only
        # the Play buttons' words (each copy's number is its key).
        self._step_mode = enabled
        for index, card in enumerate(self.cards, start=1):
            text = f"Play copy {index}" if enabled else "Play"
            card.play_button.setText(text)
            card.play_button.setAccessibleName(f"{text}: {card.copy.file}")

    def _fill_keep_menu(self, view: GroupView) -> None:
        self.keep_menu.clear()
        if view.album_decided:
            self.keep_other_button.setEnabled(False)
            self.keep_other_button.setToolTip(
                "These copies are kept or removed with their whole albums, so another copy "
                "cannot be chosen here."
            )
            return
        self.keep_other_button.setEnabled(len(view.copies) >= 2)
        self.keep_other_button.setToolTip(
            "Choose a different copy to keep and review the changes before removal."
        )
        kept = view.copies[0] if view.copies and view.copies[0].keep else None
        for copy in view.copies:
            # A copy already kept (the best copy, or the other format class's) is not offered;
            # a copy kept only because "Remove this copy" is cleared still is.
            if (kept is not None and copy.path == kept.path) or (copy.keep and not copy.removable):
                continue
            action = self.keep_menu.addAction(f"Keep {copy.heading} · {copy.file}")
            action.setObjectName("duplicatesKeepCopyAction")
            action.setData(copy.path)
            action.setToolTip(copy.path)
            action.triggered.connect(
                lambda _checked=False, path=copy.path: self.keep_chosen.emit(path)
            )
        if kept is not None and kept.tag == KEEP_CHOSEN:
            self.keep_menu.addSeparator()
            back = self.keep_menu.addAction("Keep the copy the ranking chose")
            back.setObjectName("duplicatesKeepRankedAction")
            back.triggered.connect(lambda: self.keep_chosen.emit(""))

    def set_busy(self, busy: bool, *, checking_bytes: bool) -> None:
        self._checking_bytes = checking_bytes
        self.remove_anyway_button.setEnabled(not busy)
        if self.view is not None:
            count = sum(1 for copy in self.view.copies if not copy.keep)
            self.remove_button.setEnabled(self.view.removable and count > 0 and not busy)
        self._update_byte_action(busy)

    def _update_byte_action(self, busy: bool) -> None:
        if self._checking_bytes:
            reason = "Available when the current byte check finishes."
        elif busy:
            reason = "Available when the current write finishes."
        elif self.view is None or len(self.view.copies) < 2:
            reason = "Select a group with two or more copies."
        else:
            reason = ""
        self.byte_check_button.setEnabled(not reason)
        self.byte_check_button.setToolTip(
            reason or "Read every copy in full and compare their bytes."
        )
        self.byte_availability.setText(reason)
        self.byte_availability.setVisible(bool(reason) and self.view is not None)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def _fit_cards(self) -> None:
        height = self.cards_scroll.viewport().height()
        for card in self.cards:
            maximum = _UNBOUNDED if self._compact else max(height, card.minimumSizeHint().height())
            if card.maximumHeight() != maximum:
                card.setMaximumHeight(maximum)
        pending, self._scroll_after_fit = self._scroll_after_fit, None
        if pending is None:
            return
        selected, scroll_position = pending
        view = self.view
        self.cards_layout.activate()

        def finish_scroll() -> None:
            if self.view is not view or self._selected_path != selected:
                return
            if scroll_position is None:
                self._scroll_to_selected()
            else:
                self.cards_scroll.verticalScrollBar().setValue(scroll_position)

        QTimer.singleShot(0, self, finish_scroll)


# 0.8.10: the empty state before the first comparison of the session.
EMPTY_TEXT = (
    "Duplicates finds copies of the same recording that the library policy can remove, "
    "with proof (identical files, identical audio or matching fingerprints) and the copy "
    "it keeps. Comparing reads the library's look-alike files: no file is changed, and it "
    "runs in the background. The first comparison can take several minutes on a large "
    "library, because it checks the files; comparing again is faster, and what was checked "
    "is remembered while the files are unchanged. The last complete comparison stays here "
    "after a restart. Pause keeps a comparison's progress, so Continue picks up at the next "
    "group, also after you close BeatNeat."
)
COMPARE_TOOLTIP = (
    "Compare the library's look-alike files to find removable copies (reads files, changes "
    "none; the first comparison can take minutes on a large library, comparing again is faster)."
)
# 0.8.61: Start with a paused comparison asks first.
PAUSED_COMPARE_TOOLTIP = (
    "A comparison is paused: choose Continue from its next group, or Start over (asked again, "
    "because it discards the progress)."
)


class DuplicatesWorkspace(QWidget):
    """Groups and copies, the selected copy, and why it was recommended.

    The groups come from the duplicate-copies audit (``library.duplicates.audit``); a removal goes
    through ``library.duplicates.remove`` unchanged (the ranking, the Plex carry, the Recycle Bin
    or managed recovery, Undo by run). The fingerprint look-alikes of earlier releases (Auto
    Deduplicate, one-file recycle, Undo managed removal) stay one click away under More.
    """

    documentation_requested = Signal(str)
    group_selected = Signal(str)
    compare_more_requested = Signal()
    compare_previous_requested = Signal()
    refresh_requested = Signal()
    tool_requested = Signal(str)
    look_alikes_requested = Signal(bool)
    past_removals_requested = Signal()
    step_action_requested = Signal(str)
    # 0.8.61: Show in Library: the files the comparison left out because they hold a video track.
    video_tracks_requested = Signal()

    def __init__(
        self,
        session_factory: SessionFactory,
        callbacks: DuplicatesCallbacks,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("duplicatesPage")
        self._session_factory = session_factory
        self._callbacks = callbacks
        self._view_state = layout_store(session_factory).duplicates_view(
            session_factory, column_count=len(_GROUP_DEFAULT_WIDTHS)
        )
        self._view_state_timer = QTimer(self)
        self._view_state_timer.setSingleShot(True)
        self._view_state_timer.setInterval(180)
        self._view_state_timer.timeout.connect(self._save_view_state)
        self.setAccessibleName("Duplicates workspace")
        # 0.8.64 (less space at the top): the margins and the
        # gaps of the other workspaces' pages (the design system's space-4 and space-3), and one
        # title row with the tabs, the summary and the status line, so the buttons above the
        # groups sit one gap under it.
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE[4], SPACE[4], SPACE[4], SPACE[3])
        layout.setSpacing(SPACE[3])

        heading = QVBoxLayout()
        heading.setSpacing(0)
        self._summary_timer = deferred_layout_timer(self, self._fit_summary)
        header = self._title_row = QHBoxLayout()
        header.setSpacing(SPACE[3])
        title = QLabel("Duplicates", self)
        title.setObjectName("duplicatesTitle")
        title.setAccessibleName("Duplicates workspace")
        header.addWidget(title)
        self.tabs = QTabBar(self)
        self.tabs.setObjectName("duplicatesTabs")
        self.tabs.setAccessibleName("Duplicate decisions")
        self.tabs.setExpanding(False)
        # In the title row the tabs need no base line across the page.
        self.tabs.setDrawBase(False)
        self.tabs.addTab("Groups of copies")
        self.tabs.addTab("Past removals")
        header.addWidget(self.tabs)
        self.header_text = QWidget(self)
        self.header_text.setObjectName("duplicatesHeaderText")
        header_lines = QVBoxLayout(self.header_text)
        header_lines.setContentsMargins(0, 0, 0, 0)
        header_lines.setSpacing(0)
        self.summary_label = QLabel(summary_text(()), self.header_text)
        self.summary_label.setObjectName("duplicatesSummary")
        self.summary_label.setWordWrap(True)
        self.summary_label.setMinimumWidth(0)
        header_lines.addWidget(self.summary_label)
        self.status_label = QLabel("Not compared yet in this session.", self.header_text)
        self.status_label.setObjectName("duplicatesStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(0)
        header_lines.addWidget(self.status_label)
        header.addWidget(self.header_text, 1)
        header.addStretch()
        header.addWidget(
            DocumentationLinkButton(
                "duplicates", lambda section: self.documentation_requested.emit(section)
            )
        )
        # 0.8.10: Duplicates compares only when asked: "Compare copies" until a
        # comparison finished in this session, then "Compare again". 0.8.61 (job controls): its
        # Pause, Continue and Cancel are the shared bar under the progress bar (0.8.64).
        self.compare_again_button = QPushButton("Compare copies", self)
        self.compare_again_button.setObjectName("duplicatesCompareAgainButton")
        self.compare_again_button.setToolTip(COMPARE_TOOLTIP)
        self.compare_again_button.clicked.connect(self.refresh_requested)
        header.addWidget(self.compare_again_button)
        # 0.8.21: a push button with a menu, the size of Compare again beside it.
        self.more_button = QPushButton("More", self)
        self.more_button.setObjectName("duplicatesMoreButton")
        self.more_button.setProperty("menuButton", True)
        self.more_button.setAccessibleName("More duplicate tools")
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName("duplicatesMoreMenu")
        self.more_menu.setToolTipsVisible(True)
        self.more_button.setMenu(self.more_menu)
        self._fill_more_menu()
        header.addWidget(self.more_button)
        heading.addLayout(header)
        self._summary_row = QHBoxLayout()
        self._summary_row.setSpacing(SPACE[2])
        heading.addLayout(self._summary_row)
        layout.addLayout(heading)

        # 0.8.61: the files left out because they hold a video track, and where to see them
        # (never dropped silently; Files with a video track in Duplicates).
        self.video_note_row = QWidget(self)
        self.video_note_row.setObjectName("duplicatesVideoNoteRow")
        video_note = QHBoxLayout(self.video_note_row)
        video_note.setContentsMargins(0, 0, 0, 0)
        video_note.setSpacing(8)
        self.video_note = QLabel(self.video_note_row)
        self.video_note.setObjectName("duplicatesVideoNote")
        self.video_note.setWordWrap(True)
        self.video_note.setMinimumWidth(0)
        video_note.addWidget(self.video_note, 1)
        self.video_note_button = QPushButton("Show in Library", self.video_note_row)
        self.video_note_button.setObjectName("duplicatesVideoNoteButton")
        self.video_note_button.setProperty("kind", "quiet")
        self.video_note_button.setAccessibleName("Show the files with a video track in Library")
        self.video_note_button.setToolTip(
            "Open Library filtered to the files with a video track that Duplicates leaves out."
        )
        self.video_note_button.setMinimumHeight(24)
        self.video_note_button.clicked.connect(self.video_tracks_requested)
        video_note.addWidget(self.video_note_button, 0, Qt.AlignmentFlag.AlignTop)
        self.video_note_row.hide()
        layout.addWidget(self.video_note_row)
        self.playback_row = QWidget(self)
        playback = QHBoxLayout(self.playback_row)
        playback.setContentsMargins(0, 0, 0, 0)
        self.playback_status = QLabel(self.playback_row)
        self.playback_status.setObjectName("duplicatePatternPlaybackStatus")
        playback.addWidget(self.playback_status, 1)
        stop_preview = QPushButton("Stop playback", self.playback_row)
        stop_preview.setObjectName("duplicatePatternStopPlayback")
        stop_preview.clicked.connect(callbacks.stop_playback)
        playback.addWidget(stop_preview)
        self.playback_row.hide()
        layout.addWidget(self.playback_row)
        # While the copies are compared (seconds on a large library): busy while the library is
        # read, then how many look-alike groups are compared (0.8.10).
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setObjectName("duplicatesProgress")
        self.progress_bar.setAccessibleName("Comparing the library's copies")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMaximumHeight(6)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)
        self.error_banner = QLabel(self)
        self.error_banner.setObjectName("duplicatesErrorBanner")
        self.error_banner.setProperty("tone", "danger")
        self.error_banner.setWordWrap(True)
        self.error_banner.hide()
        layout.addWidget(self.error_banner)

        # 0.8.35 (part QA): each part is made in its place (a parent first, then its children):
        # a part built on its own and then placed told every widget in it that its style
        # changed, once per level it was placed through (about 60 ms of the page's first open).
        self.decision_pages = QStackedWidget(self)
        self.copies_view = self._build_copies_view()
        self.decision_pages.addWidget(self.copies_view)
        self.past_removals = QWidget(self.decision_pages)
        self.past_removals_layout = QVBoxLayout(self.past_removals)
        self.past_removals_layout.setContentsMargins(0, 0, 0, 0)
        self.decision_pages.addWidget(self.past_removals)
        self.tabs.currentChanged.connect(self._decision_page)
        layout.addWidget(self.decision_pages, 1)

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest) and self.isVisible():
            self._summary_timer.start()
        return handled

    def _fit_summary(self) -> None:
        """Give the summary and status the full width when they would wrap into a column."""

        row = self._title_row
        was_narrow = row.indexOf(self.header_text) < 0
        # Use the other controls' preferred widths in either arrangement, including Needs you
        # when it appears. The same threshold in both directions keeps the layout stable.
        room = row.contentsRect().width() - row.sizeHint().width()
        room += -row.spacing() if was_narrow else self.header_text.sizeHint().width()
        narrow = room < 36 * self.summary_label.fontMetrics().averageCharWidth()
        if narrow != was_narrow:
            self.comparison.fit_reasons(narrow)
            size_label = self.group_pager.findChild(QLabel, "pageControlsSizeLabel")
            if size_label is not None:
                size_label.setText("Rows" if narrow else "Rows per page")
            if narrow:
                row.removeWidget(self.header_text)
                self._summary_row.addWidget(self.header_text, 1)
            else:
                self._summary_row.removeWidget(self.header_text)
                row.insertWidget(row.indexOf(self.tabs) + 1, self.header_text, 1)

        # The active tab already names the groups. In a narrow window use the end of the
        # summary row for Columns and give that repeated heading's space back to the table.
        beside_summary = narrow and self.groups_panel.isVisibleTo(self)
        if beside_summary != (self._summary_row.indexOf(self._columns_button) >= 0):
            self._group_label.setVisible(not beside_summary)
            source, target = self._group_header, self._summary_row
            if not beside_summary:
                source, target = target, source
            source.removeWidget(self._columns_button)
            target.addWidget(self._columns_button)
            self._columns_button.show()
            previous = self.more_button if beside_summary else self.patterns.action_bar.more_button
            QWidget.setTabOrder(previous, self._columns_button)

    def build_look_alikes(self) -> LookAlikesView:
        """Build the fingerprint tables once, separately from the copies workspace."""

        self.look_alikes_scroll = QScrollArea(self)
        self.look_alikes_scroll.hide()
        view = self.look_alikes = LookAlikesView(
            self._session_factory, self._callbacks, parent=self.look_alikes_scroll.viewport()
        )
        view.back_requested.connect(lambda: self.show_look_alikes(False))
        view.documentation_requested.connect(self.documentation_requested)
        self.look_alikes_scroll.setObjectName("duplicatesLookAlikesScroll")
        self.look_alikes_scroll.setWidgetResizable(True)
        self.look_alikes_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.look_alikes_scroll.setWidget(view)
        return view

    def _decision_page(self, index: int) -> None:
        self.decision_pages.setCurrentIndex(index)
        for widget in (self.summary_label, self.status_label, self.compare_again_button):
            widget.setVisible(index == 0)
        self.video_note_row.setVisible(index == 0 and bool(self.video_note.text()))
        if index == 1:
            self.past_removals_requested.emit()

    def set_tab_count(self, index: int, count: int) -> None:
        label = "Groups of copies" if index == 0 else "Past removals"
        self.tabs.setTabText(index, f"{label}  {count:,}" if count else label)

    def _fill_more_menu(self) -> None:
        menu = self.more_menu
        menu.clear()
        entries = (
            (
                "look_alikes",
                "Fingerprint look-alikes…",
                "duplicatesLookAlikesAction",
                "Files whose fingerprints match: compare them, keep the best-scored file of "
                "selected groups (Auto Deduplicate) or recycle one file at a time.",
            ),
            (
                "broken_albums",
                "Broken albums…",
                "duplicatesBrokenAlbumsAction",
                "See which albums earlier duplicate removals broke.",
            ),
            (
                "repair_playlists",
                "Repair playlists…",
                "duplicatesRepairPlaylistsAction",
                "Preview which Plex playlist entries still point to removed copies.",
            ),
            # 0.8.36 part DQ: the re-audit's swap proposals.
            (
                "past_removals",
                "Past removals to review…",
                "duplicatesPastRemovalsAction",
                "Past removals compared again with today's ranking and proof: the swaps that "
                "would bring a better copy (or another recording) back, for you to approve.",
            ),
        )
        for key, text, name, tooltip in entries:
            action = menu.addAction(text)
            action.setObjectName(name)
            action.setToolTip(tooltip)
            if key == "look_alikes":
                action.triggered.connect(lambda: self.show_look_alikes(True))
            else:
                action.triggered.connect(
                    lambda _checked=False, chosen=key: self.tool_requested.emit(chosen)
                )

    def _build_empty_state(self, parent: QWidget) -> QWidget:
        """Before the first comparison of the session: what Compare does and how long it takes."""

        panel = QFrame(parent)
        panel.setObjectName("duplicatesEmptyState")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(24, 32, 24, 24)
        layout.setSpacing(12)
        heading = QLabel("Compare the library's copies", panel)
        heading.setObjectName("duplicatesEmptyTitle")
        heading.setProperty("typeStyle", "heading")
        layout.addWidget(heading)
        self.empty_text = QLabel(EMPTY_TEXT, panel)
        self.empty_text.setObjectName("duplicatesEmptyText")
        self.empty_text.setWordWrap(True)
        self.empty_text.setMaximumWidth(640)
        layout.addWidget(self.empty_text)
        actions = QHBoxLayout()
        self.compare_button = QPushButton("Compare copies", panel)
        self.compare_button.setObjectName("duplicatesCompareButton")
        self.compare_button.setProperty("emphasis", "primary")
        self.compare_button.setToolTip(
            "Compare the library's look-alike files (reads files, changes nothing)."
        )
        self.compare_button.clicked.connect(self.refresh_requested)
        actions.addWidget(self.compare_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        layout.addStretch(1)
        return panel

    def _build_copies_view(self) -> QWidget:
        view = QStackedWidget(self.decision_pages)
        view.setObjectName("duplicatesCopiesView")
        self.empty_state = self._build_empty_state(view)
        view.addWidget(self.empty_state)
        compared = QWidget(view)
        compared.setObjectName("duplicatesComparedView")
        view.addWidget(compared)
        self.copies_pages = view
        self.compared_view = compared
        layout = QVBoxLayout(compared)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE[2])
        self.copies_splitter = QSplitter(Qt.Orientation.Horizontal, compared)
        self.copies_splitter.setObjectName("duplicatesSplitter")
        self.copies_splitter.setChildrenCollapsible(False)
        self.patterns = DuplicatePatternsView(compared)
        self.patterns.hide()
        layout.addWidget(self.patterns)
        self.group_splitter = QSplitter(Qt.Orientation.Vertical, self.copies_splitter)
        self.group_splitter.setObjectName("duplicateGroupComparisonSplitter")
        self.group_splitter.setChildrenCollapsible(False)
        groups_panel = self.groups_panel = QFrame(self.group_splitter)
        groups_panel.setObjectName("duplicateGroupsPanel")
        groups_layout = QVBoxLayout(groups_panel)
        groups_layout.setContentsMargins(0, 0, 0, 0)
        groups_layout.setSpacing(SPACE[2])
        group_header = self._group_header = QHBoxLayout()
        group_label = self._group_label = QLabel("Groups of copies", groups_panel)
        group_label.setProperty("typeStyle", "heading")
        group_header.addWidget(group_label, 1)
        columns_button = self._columns_button = QPushButton("Columns", groups_panel)
        columns_button.setObjectName("duplicateGroupColumns")
        columns_button.setAccessibleName("Choose visible group columns")
        columns_button.setProperty("kind", "quiet")
        columns_button.setProperty("actionIcon", NO_ACTION_ICON)
        columns_button.setProperty("menuButton", True)
        columns_button.setMinimumHeight(24)
        self._columns_menu = QMenu(columns_button)
        self._columns_menu.aboutToShow.connect(self._fill_group_columns)
        columns_button.setMenu(self._columns_menu)
        group_header.addWidget(columns_button)
        groups_layout.addLayout(group_header)
        self.group_model = QStandardItemModel(0, 7, self)
        self.group_model.setHorizontalHeaderLabels(
            ("Song", "Copies", "Keeps", "Removes", "Decided by", "Moves to Plex", "Frees")
        )
        self.group_sort = QSortFilterProxyModel(self)
        self.group_sort.setSourceModel(self.group_model)
        self.group_sort.setSortRole(GROUP_SORT_ROLE)
        self.group_sort.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.group_list = QTableView(groups_panel)
        self.group_list.setObjectName("duplicateGroupsList")
        self.group_list.setAccessibleName("Groups of copies")
        self.group_list.setModel(self.group_sort)
        self.group_list.setItemDelegateForColumn(0, _GroupListDelegate(self.group_list))
        self.group_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.group_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.group_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.group_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.group_list.setWordWrap(False)
        self.group_list.setShowGrid(False)
        self.group_list.verticalHeader().hide()
        self.group_list.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        # 0.8.64: one line per group; the window's Row height replaces this at build.
        self.group_list.verticalHeader().setDefaultSectionSize(table_row_height())
        heading = SortableHeaderView(self.group_list)
        self.group_list.setHorizontalHeader(heading)
        heading.setMinimumSectionSize(40)
        heading.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        heading.setSortIndicatorClearable(True)
        heading.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        heading.setToolTip("Sort the groups on this page.")
        self.group_list.setSortingEnabled(True)
        hidden = self._view_state.hidden_columns
        for column in _GROUP_SECONDARY_COLUMNS if hidden is None else hidden:
            self.group_list.setColumnHidden(column, True)
        self.group_preferences = PersistentTableBehavior(
            self.group_list,
            self._session_factory,
            table_id=_GROUP_LIST_ID,
            default_widths=_GROUP_DEFAULT_WIDTHS,
            default_sort_column=-1,
            remember_order=True,
            default_page_size=_GROUP_PAGE_SIZE,
            fit=TableFit(
                elastic={0: 8, 2: 6, 3: 6, 4: 7},
                compact={1: "0000", 5: "Read in preview", 6: "000.0 MB"},
                # 0.8.64: the Song column holds the title and the artist, so it has the
                # larger share (the artist fits beside a usual title at 1366 px).
                weights={0: 1.5, 2: 1.0, 3: 1.0, 4: 1.0},
            ),
        )
        self.group_list.setMinimumWidth(280)
        self.group_list.selectionModel().currentChanged.connect(self._current_group_changed)
        groups_layout.addWidget(self.group_list, 1)
        pager = QHBoxLayout()
        pager.addStretch(1)
        self.compare_previous_button = QPushButton("Previous page", groups_panel)
        self.compare_previous_button.setObjectName("duplicatesPreviousPageButton")
        self.compare_previous_button.clicked.connect(self.compare_previous_requested)
        self.compare_previous_button.hide()
        pager.addWidget(self.compare_previous_button)
        self.compare_more_button = QPushButton("Compare more", groups_panel)
        self.compare_more_button.setObjectName("duplicatesCompareMoreButton")
        self.compare_more_button.setToolTip("Compare the next page of look-alike files.")
        self.compare_more_button.clicked.connect(self.compare_more_requested)
        self.compare_more_button.hide()
        pager.addWidget(self.compare_more_button)
        groups_layout.addLayout(pager)
        self.group_pager = PageControls(groups_panel)
        self.group_pager.hide()
        groups_layout.addWidget(self.group_pager)
        self.group_splitter.addWidget(groups_panel)
        copy_panel = QFrame(self.group_splitter)
        copy_panel.setObjectName("duplicateCopyListPanel")
        copy_layout = QVBoxLayout(copy_panel)
        copy_layout.setContentsMargins(0, 0, 0, 0)
        copy_layout.setSpacing(SPACE[2])
        self.copy_label = QLabel("Copies in this group", copy_panel)
        self.copy_label.setProperty("typeStyle", "heading")
        self.copy_label.setTextFormat(Qt.TextFormat.PlainText)
        self.copy_label.setWordWrap(True)
        copies_header = QHBoxLayout()
        copies_header.addWidget(self.copy_label, 1)
        self.copy_count = QLabel(copy_panel)
        self.copy_count.setProperty("typeStyle", "caption")
        self.copy_count.hide()
        copies_header.addWidget(self.copy_count)
        copy_layout.addLayout(copies_header)
        self.group_splitter.addWidget(copy_panel)
        selected_panel = QWidget(self.copies_splitter)
        selected_layout = QVBoxLayout(selected_panel)
        selected_layout.setContentsMargins(0, 0, 0, 0)
        selected_layout.setSpacing(SPACE[2])
        self.step_bar = QWidget(compared)
        step_layout = QHBoxLayout(self.step_bar)
        step_layout.setContentsMargins(0, 0, 0, 0)
        self.step_back = QPushButton("Back to groups", self.step_bar)
        self.step_back.setObjectName("duplicateStepBack")
        self.step_back.setToolTip("Back to the groups table (Esc).")
        self.step_back.clicked.connect(lambda: self.step_action_requested.emit("back"))
        step_layout.addWidget(self.step_back)
        self.step_status = QLabel(self.step_bar)
        self.step_status.setObjectName("duplicateStepPosition")
        step_layout.addWidget(self.step_status, 1)
        # 0.8.59: the keys follow Review's (ui/duplicate_step_keys.py): A approves the
        # suggestion, S skips, J and P move, U undoes.
        self.step_keep = QPushButton("Keep suggested", self.step_bar)
        self.step_keep.setObjectName("duplicateStepKeep")
        self.step_keep.setProperty("keyHint", "A")
        self.step_keep.setToolTip(
            "Keep the suggested copy, as Approve in Review (A or Enter). Nothing is removed "
            "until you preview and confirm the decisions."
        )
        self.step_keep.clicked.connect(lambda: self.step_action_requested.emit("keep"))
        step_layout.addWidget(self.step_keep)
        self.step_skip = QPushButton("Skip", self.step_bar)
        self.step_skip.setObjectName("duplicateStepSkip")
        self.step_skip.setProperty("keyHint", "S")
        self.step_skip.setToolTip("Skip this group for now (S): it waits under Skipped.")
        self.step_skip.clicked.connect(lambda: self.step_action_requested.emit("skip"))
        step_layout.addWidget(self.step_skip)
        self.step_exclude = QPushButton("Not duplicates", self.step_bar)
        self.step_exclude.setObjectName("duplicateStepNotDuplicates")
        self.step_exclude.setProperty("keyHint", "N")
        self.step_exclude.setToolTip("Keep the two copies apart in future comparisons (N).")
        self.step_exclude.clicked.connect(lambda: self.step_action_requested.emit("exclude"))
        step_layout.addWidget(self.step_exclude)
        self.step_apply = QPushButton("Preview 0 decisions", self.step_bar)
        self.step_apply.setObjectName("duplicateStepApply")
        self.step_apply.setProperty("kind", "remove")
        self.step_apply.clicked.connect(lambda: self.step_action_requested.emit("apply"))
        step_layout.addWidget(self.step_apply)
        self.step_bar.hide()
        layout.addWidget(self.step_bar)
        self.comparison = DuplicateComparison(
            selected_panel,
            table_parent=copy_panel,
            reasons_parent=self.copies_splitter,
            footer_parent=compared,
        )
        self.comparison.copy_selected.connect(self._describe_copy_list)
        selected_layout.addWidget(self.comparison, 1)
        copy_layout.addWidget(self.comparison.copy_table, 1)
        self._step_shortcuts = []
        # 0.8.59: the same key does the same thing as in Review (ui/duplicate_step_keys.py).
        for key, action in step_sequences():
            shortcut = QShortcut(QKeySequence(key), compared)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setEnabled(False)
            shortcut.activated.connect(lambda step=action: self.step_action_requested.emit(step))
            self._step_shortcuts.append(shortcut)
        self.group_splitter.setSizes(self._view_state.vertical or (360, 240))
        self.group_splitter.splitterMoved.connect(self._remember_vertical_split)
        self.copies_splitter.addWidget(self.group_splitter)
        self.copies_splitter.addWidget(selected_panel)
        self.copies_splitter.addWidget(self.comparison.reasons_scroll)
        # The middle pane starts at least as wide as the buttons under the panes need.
        selected_panel.setMinimumWidth(self.comparison.footer.minimumSizeHint().width())
        self.copies_splitter.setSizes(self._view_state.horizontal or (390, 360, 310))
        selected_panel.setMinimumWidth(0)
        self.copies_splitter.splitterMoved.connect(self._remember_horizontal_split)
        layout.addWidget(self.copies_splitter, 1)
        layout.addWidget(self.comparison.footer)
        return view

    def _fill_group_columns(self) -> None:
        self._columns_menu.clear()
        for column in range(1, self.group_model.columnCount()):
            label = str(self.group_model.headerData(column, Qt.Orientation.Horizontal))
            action = self._columns_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(not self.group_list.isColumnHidden(column))
            action.toggled.connect(
                lambda shown, column=column: self._set_group_column_visible(column, shown)
            )

    def _set_group_column_visible(self, column: int, shown: bool) -> None:
        self.group_list.setColumnHidden(column, not shown)
        self._view_state = replace(
            self._view_state,
            hidden_columns=frozenset(
                index
                for index in range(1, self.group_model.columnCount())
                if self.group_list.isColumnHidden(index)
            ),
        )
        self._view_state_timer.start()

    def _remember_horizontal_split(self, _position: int, _handle: int) -> None:
        sizes = tuple(self.copies_splitter.sizes())
        if all(sizes):
            self._view_state = replace(self._view_state, horizontal=sizes)
            self._view_state_timer.start()

    def _remember_vertical_split(self, _position: int, _handle: int) -> None:
        sizes = tuple(self.group_splitter.sizes())
        if all(sizes):
            self._view_state = replace(self._view_state, vertical=sizes)
            self._view_state_timer.start()

    def _save_view_state(self) -> None:
        save_duplicates_preferences(self._session_factory, self._view_state)

    def flush_layout_preferences(self) -> None:
        self.group_preferences.flush()
        if self._view_state_timer.isActive():
            self._view_state_timer.stop()
            self._save_view_state()

    def _describe_copy_list(self, _path: str) -> None:
        view = self.comparison.view
        self.copy_label.setText(f"Copies of {view.title}" if view else "Copies in this group")
        self.copy_count.setText(f"{len(view.copies):,} · best first" if view else "")
        self.copy_count.setVisible(view is not None)

    def show_step(self, shown: bool) -> None:
        self.step_bar.setVisible(shown)
        self.comparison.set_step_mode(shown)
        self.groups_panel.setVisible(not shown)
        self.patterns.setEnabled(not shown)
        for shortcut in self._step_shortcuts:
            shortcut.setEnabled(shown)
        if shown:
            self.comparison.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.comparison.setFocus(Qt.FocusReason.ShortcutFocusReason)
        else:
            self.group_list.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def set_step_status(self, row: int, total: int, decisions: int, *, done: bool) -> None:
        status = "Page reviewed" if done else f"{row + 1:,} of {total:,} on this page"
        self.step_status.setText(status)
        self.step_status.setToolTip(STEP_KEYS_HINT)
        self.step_keep.setEnabled(not done)
        self.step_skip.setEnabled(not done)
        self.step_exclude.setEnabled(not done)
        noun = "decision" if decisions == 1 else "decisions"
        self.step_apply.setText(f"Preview {decisions:,} {noun}\u2026")
        self.step_apply.setEnabled(decisions > 0)

    def show_look_alikes(self, shown: bool) -> None:
        self.look_alikes_requested.emit(shown)

    def show_compared(self, compared: bool) -> None:
        """The groups and their comparison once a comparison finished; else the empty state."""

        self.copies_pages.setCurrentWidget(self.compared_view if compared else self.empty_state)

    def set_comparing(self, comparing: bool, *, compared: bool, paused: bool = False) -> None:
        """While the copies are compared, Compare is unavailable; the buttons' words follow
        whether this session already compared. 0.8.61: Compare asks whether to continue a paused
        comparison; Cancel is the shared bar's."""

        words = "Compare again" if compared else "Compare copies"
        self.compare_again_button.setText(f"{words}…" if paused and not comparing else words)
        self.compare_again_button.setEnabled(not comparing)
        self.compare_again_button.setToolTip(PAUSED_COMPARE_TOOLTIP if paused else COMPARE_TOOLTIP)
        self.compare_button.setEnabled(not comparing)
        self.compare_button.setText(
            "Comparing…" if comparing else "Compare copies…" if paused else "Compare copies"
        )

    def set_groups(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        more: bool,
        keep_selection: str | None = None,
        page_offset: int | None = None,
    ) -> None:
        """List the groups (the summary line too); select ``keep_selection`` or the first."""

        self.summary_label.setText(summary_text(items))
        self.group_list.selectionModel().blockSignals(True)
        self.group_model.removeRows(0, self.group_model.rowCount())
        selected_row = 0
        for row, item in enumerate(items):
            title, detail = list_entry(item, artist_only=True)
            entry = QStandardItem(title)
            entry.setData(str(item.get("group_id") or ""), GROUP_ID_ROLE)
            entry.setData(detail, GROUP_DETAIL_ROLE)
            entry.setData(title, GROUP_SORT_ROLE)
            entry.setData(f"{title}, {detail}", Qt.ItemDataRole.AccessibleTextRole)
            entry.setToolTip(f"{title} — {detail}")
            entry.setEditable(False)
            cells = [entry]
            table_cells = group_table_cells(item)
            bytes_freed = item.get("bytes_freed") if item.get("removable") else None
            sort_values = (
                int(table_cells[0]),
                *table_cells[1:-1],
                bytes_freed if isinstance(bytes_freed, (int, float)) else 0,
            )
            for text, sort_value in zip(table_cells, sort_values, strict=True):
                cell = QStandardItem(text)
                cell.setData(str(item.get("group_id") or ""), GROUP_ID_ROLE)
                cell.setData(sort_value, GROUP_SORT_ROLE)
                cell.setToolTip(text)
                cell.setEditable(False)
                cells.append(cell)
            self.group_model.appendRow(cells)
            if keep_selection and item.get("group_id") == keep_selection:
                selected_row = row
        self.group_list.selectionModel().blockSignals(False)
        self.compare_more_button.setText("Next page" if page_offset is not None else "Compare more")
        self.compare_more_button.setVisible(more)
        self.compare_previous_button.setVisible(bool(page_offset))
        if self.group_model.rowCount():
            index = self.group_sort.mapFromSource(self.group_model.index(selected_row, 0))
            if self.group_list.currentIndex() == index:
                self._current_group_changed(index)
            else:
                self.group_list.setCurrentIndex(index)
        else:
            self.comparison.show_group(None)
            self.comparison.empty_label.setText(
                "No copies of one recording were found in what was compared."
            )

    def selected_group_id(self) -> str | None:
        index = self.group_list.currentIndex()
        value = index.data(GROUP_ID_ROLE) if index.isValid() else None
        return value if isinstance(value, str) and value else None

    def _current_group_changed(self, current: QModelIndex, _previous: object = None) -> None:
        value = current.data(GROUP_ID_ROLE) if current.isValid() else None
        if isinstance(value, str) and value:
            self.group_selected.emit(value)

    def set_playback(self, message: str, active: bool) -> None:
        self.playback_status.setText(message)
        self.playback_row.setVisible(active)

    def set_status(self, text: str, *, error: str | None = None) -> None:
        self.status_label.setText(text)
        self.error_banner.setText(error or "")
        self.error_banner.setVisible(bool(error))

    def set_video_note(self, count: int, unknown: int = 0) -> None:
        """0.8.61: say how many files the comparison left out because they hold a video
        track, with Show in Library; hidden when it left none out. 0.8.62 (T0994): and how many
        of them could not be checked yet (``unknown``)."""

        if count <= 0:
            self.video_note_row.hide()
            self.video_note.clear()
            return
        text = video_note_text(count, unknown)
        self.video_note.setText(text)
        self.video_note.setAccessibleName(text)
        self.video_note_row.show()

    def set_progress(self, done: int | None, total: int | None = None) -> None:
        """Show the comparison's progress: ``None`` hides it, no ``total`` is busy."""

        if done is None:
            self.progress_bar.hide()
            return
        if total:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
        else:
            self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
