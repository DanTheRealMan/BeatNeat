"""The Library workspace: folders, pipeline counts, filters, the selection bar and the tracks.

0.8.10: one header line (the library folder chooser, the pipeline
counts and Scan now), one filter row, one selection bar (Identify, Research album, Play, Show in
Review, More, Move to the Recycle Bin…) and the track table (Title, Artist, Album, Year, Length,
Format, State, Folder). ``PipelineRibbon`` stays here for Review's pipeline overview.

The Albums view: the header's Tracks | Albums switch shows the tracks (everything above) or the
Albums view (``ui/albums_view.py``, installed by the window with ``install_albums_view``); the
header line stays the same for both.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from typing import Final

import shiboken6
from PySide6.QtCore import (
    QAbstractItemModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QContextMenuEvent,
    QFont,
    QFontMetrics,
    QHelpEvent,
    QIcon,
    QIntValidator,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyleOptionComboBox,
    QStyleOptionViewItem,
    QStylePainter,
    QTableView,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.analytics import FIRST_YEAR, LAST_YEAR, MAX_TEXT_LENGTH
from beatneat.domain.library import LibraryNeed, LibraryTrackView, LibraryTrackViewCounts
from beatneat.ui.action_icons import (
    ICON_KEY_PROPERTY,
    NO_ACTION_ICON,
    mark_write_action,
)
from beatneat.ui.action_overflow import ActionOverflowBar
from beatneat.ui.design_system import (
    ALL_STATES_BY_KEY,
    STATE_KEY_ROLE,
    STATE_VOCABULARY,
    option_tokens,
    paint_state_badge,
    state_badge_width,
)
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel

# 0.8.36 (part RD): the pipeline ribbon lives in ui/pipeline_ribbon.py; re-exported here.
from beatneat.ui.pipeline_ribbon import PipelineCounts as PipelineCounts
from beatneat.ui.pipeline_ribbon import PipelineRibbon as PipelineRibbon
from beatneat.ui.pipeline_ribbon import PipelineStageCard as PipelineStageCard
from beatneat.ui.pipeline_ribbon import next_pipeline_action as next_pipeline_action
from beatneat.ui.segment_width import keep_room_for_checked_words
from beatneat.ui.table_fit import TableFit, add_fit_action, fitter_for
from beatneat.ui.table_paint import TextItemDelegate, TextTableModel
from beatneat.ui.table_widgets import (
    CheckableHeaderView,
    ScopeCheckableHeaderView,
    ScopeSelectionCheckBoxTableView,
    SelectionCheckBoxTableView,
)
from beatneat.ui.window_text import breakable_at_separators, without_break_marks
from beatneat.ui.wrapping_row import WrappingRowLayout


@dataclass(frozen=True, slots=True)
class LibraryCallbacks:
    """Existing MainWindow behavior consumed by the extracted workspace."""

    choose_folder: Callable[[], None]
    choose_files: Callable[[], None]
    remove_scope_item: Callable[[], None]
    start_scan: Callable[[], None]
    fingerprint_selected: Callable[[], None]
    identify_selected: Callable[[], None]
    research_selected: Callable[[], None]
    audit_selected: Callable[[], None]
    process_all: Callable[[], None]
    full_auto: Callable[[], None]
    approve_all: Callable[[], None]
    export_library: Callable[[], None]
    delete_selected: Callable[[], None]
    cancel_active_job: Callable[[], None]
    toggle_identification_pause: Callable[[], None]
    # 0.8.61: the research panel's Cancel (it asks first; no Stop).
    cancel_identification: Callable[[], None]
    resume_identification: Callable[[], None]
    import_tags: Callable[[], None] = lambda: None
    deep_research_selected: Callable[[], None] = lambda: None
    sync_plex: Callable[[], None] = lambda: None
    sync_plex_folder: Callable[[], None] = lambda: None
    # 0.7.43: Library > Folder Artwork (mixed-album folders' folder images).
    open_folder_art: Callable[[], None] = lambda: None
    # 0.7.44: Duplicate albums (Plex artists that list one album more than once; 0.8.37: five
    # steps in Tools).
    open_album_duplicates: Callable[[], None] = lambda: None
    # 0.7.62: Plex artist items (artist items the tags disagree with; 0.8.37: five steps).
    open_plex_artists: Callable[[], None] = lambda: None
    # 0.7.46: Library > Artist Names (one exact spelling per artist).
    open_artist_names: Callable[[], None] = lambda: None
    open_release_ids: Callable[[], None] = lambda: None
    # 0.7.55: Library > Credits (credits earlier writes dropped or joined).
    open_credits: Callable[[], None] = lambda: None
    # 0.7.57: Library > Comment Frames (ID3v1 comments earlier writes copied into ID3v2).
    open_comment_frames: Callable[[], None] = lambda: None
    # 0.7.61: Library > Duplicates (copies of one recording, the copy kept, confirmed removal).
    open_duplicate_copies: Callable[[], None] = lambda: None
    # 0.7.71 (part C): Library > Cover Only (artwork.cover_only for the selected track).
    open_cover_only: Callable[[], None] = lambda: None
    open_plex_setup: Callable[[], None] = lambda: None
    repair_truncated_frames: Callable[[], None] = lambda: None
    # 0.8.x (part D): the lossless audio repairs.
    repair_duration_headers: Callable[[], None] = lambda: None
    repair_flacs: Callable[[], None] = lambda: None
    # 0.8.64: Tools' Repair MP4 containers page for the selection (Library > More).
    open_mp4_container_repair: Callable[[], None] = lambda: None
    replace_from_backup: Callable[[], None] = lambda: None
    # 0.7.42: Convert WAV/SHN files to verified FLAC (they are not Library rows).
    convert_lossless: Callable[[], None] = lambda: None
    open_audio_leveling: Callable[[], None] = lambda: None
    open_tempo_key: Callable[[], None] = lambda: None
    open_lyrics: Callable[[], None] = lambda: None
    open_tag_editor: Callable[[], None] = lambda: None
    # 0.8.x (unreleased; part C): Files named as another format (Tools' five steps).
    open_content_mismatch: Callable[[], None] = lambda: None
    # 0.7.47: play the selected track in the built-in player, and stop it.
    play_selected: Callable[[], None] = lambda: None
    stop_playback: Callable[[], None] = lambda: None
    # 0.8.10: open Review with the selected tracks' proposals selected.
    show_in_review: Callable[[], None] = lambda: None
    open_saved_views: Callable[[], None] = lambda: None
    index_custom_tags: Callable[[], None] = lambda: None


# -- 0.8.10: the refreshed Library -------------------------------------------------------
#
# Header: the library folder chooser, the pipeline counts as one line (each opens Library filtered
# to it; "to review" opens Review) and Scan now. One filter row (Filter tracks, State, Format). One
# selection bar: Identify, Research album, Play, Show in Review, More (every other action, in
# groups) and Move to the Recycle Bin…. The table shows Title, Artist, Album, Year, Length, Format,
# State and Folder; the per-stage columns of earlier releases are kept, hidden, behind the column
# menu and in the track details.

# InventoryTableModel's logical columns: the detail columns 0-10 (File, Path, Metadata,
# Integrity, Fingerprint, Provider, Identification, Confidence, Review, Candidates, Album Art),
# then the Library's own columns.
DETAIL_COLUMN_COUNT: Final = 11
TRACK_COLUMNS: Final = (
    "Title",
    "Artist",
    "Album",
    "Year",
    "Length",
    "Quality",
    "State",
    "Folder",
    "Select",
    "Cover",
    "Needs",
)
INVENTORY_TITLE_COLUMN: Final = 11
INVENTORY_ARTIST_COLUMN: Final = 12
INVENTORY_ALBUM_COLUMN: Final = 13
INVENTORY_YEAR_COLUMN: Final = 14
INVENTORY_LENGTH_COLUMN: Final = 15
INVENTORY_FORMAT_COLUMN: Final = 16
INVENTORY_STATE_COLUMN: Final = 17
INVENTORY_FOLDER_COLUMN: Final = 18
INVENTORY_SELECT_COLUMN: Final = 19
INVENTORY_COVER_COLUMN: Final = 20
INVENTORY_NEEDS_COLUMN: Final = 21
TRACK_COLUMN_ORDER: Final = (
    INVENTORY_SELECT_COLUMN,
    INVENTORY_COVER_COLUMN,
    *range(INVENTORY_TITLE_COLUMN, INVENTORY_STATE_COLUMN + 1),
    INVENTORY_NEEDS_COLUMN,
    INVENTORY_FOLDER_COLUMN,
)
DETAIL_COLUMN_WIDTHS: Final = (220, 340, 100, 112, 108, 112, 120, 92, 96, 92, 150)
TRACK_COLUMN_WIDTHS: Final = (230, 170, 200, 64, 76, 124, 128, 220, 56, 56, 142)
INVENTORY_COLUMN_WIDTHS: Final = DETAIL_COLUMN_WIDTHS + TRACK_COLUMN_WIDTHS
LIBRARY_NEED_NAMES: Final[dict[LibraryNeed, str]] = {
    "no_cover": "No cover",
    "no_genre": "No genre",
    "no_title": "No title",
    "damaged": "Damaged",
    "similar_audio": "Similar audio",
    "incomplete_album": "Missing from album",
}
LIBRARY_OUTSIDE_CHANGE_LABEL: Final = "Changed outside BeatNeat"
LIBRARY_NEEDS_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 197
_NEEDS_MARGIN: Final = 4
_NEEDS_GAP: Final = 4
_NEEDS_CHIP_PADDING: Final = 12
LIBRARY_NEED_HELP: Final[dict[str, str]] = {
    "no_cover": "The indexed tags contain no embedded cover.",
    "no_genre": "The indexed genre is empty or excluded by the genre rules.",
    "no_title": "The indexed title tag is empty.",
    "damaged": "A saved integrity check found damage in the current source.",
    "similar_audio": "Other tracks share the current saved Chromaprint fingerprint.",
    "incomplete_album": "The album's single-disc track tags agree and some positions are missing.",
    "outside": "A later scan found file changes without a matching BeatNeat journal entry.",
}


def _paint_track_surface(painter: QPainter, option: QStyleOptionViewItem) -> bool:
    selected = bool(option.state & QStyle.StateFlag.State_Selected)
    if selected:
        painter.fillRect(option.rect, option.palette.brush(QPalette.ColorRole.Highlight))
    elif option.features & QStyleOptionViewItem.ViewItemFeature.Alternate:
        painter.fillRect(option.rect, option.palette.brush(QPalette.ColorRole.AlternateBase))
    return selected


class LibraryTrackTextDelegate(TextItemDelegate):
    """Draw neutral track text directly from the model's prepared display values."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._elided: dict[tuple[str, str, Qt.TextElideMode, int, int], str] = {}

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        model = index.model()
        if not isinstance(model, TextTableModel):
            super().paint(painter, option, index)
            return
        selected = _paint_track_surface(painter, option)
        column = index.column()
        text = model.text_for_paint(index.row(), column)
        if text:
            rect = option.rect.adjusted(7, 0, -7, 0)
            if column in model.right_aligned_columns:
                align = Qt.AlignmentFlag.AlignRight
            else:
                align = Qt.AlignmentFlag.AlignLeft
            role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
            font = option.font
            mode = option.textElideMode
            width = rect.width()
            key = (text, font.key(), mode, width, painter.device().logicalDpiY())
            fitted = self._elided.get(key)
            if fitted is None:
                fitted = option.fontMetrics.elidedText(text.replace("\n", "\u2028"), mode, width)
                if len(self._elided) >= 1024:
                    self._elided.pop(next(iter(self._elided)))
                self._elided[key] = fitted
            painter.save()
            painter.setPen(option.palette.color(role))
            painter.setFont(font)
            painter.drawText(rect, int(align | Qt.AlignmentFlag.AlignVCenter), fitted)
            painter.restore()
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.save()
            painter.setPen(option.palette.color(QPalette.ColorRole.Highlight))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
            painter.restore()


class LibraryTrackStateDelegate(LibraryTrackTextDelegate):
    """Reuse labels and glyphs with the same palette, font and pixel scale."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._badges: dict[tuple[int, str, int, int, float, str, str | None], QPixmap] = {}

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        model = index.model()
        key = model.data(index, STATE_KEY_ROLE)
        state = ALL_STATES_BY_KEY.get(key) if isinstance(key, str) else None
        rect = option.rect.adjusted(5, 2, -4, -2)
        if state is None or rect.width() < 1 or rect.height() < 1:
            super().paint(painter, option, index)
            return
        label = (
            model.text_for_paint(index.row(), index.column())
            if isinstance(model, TextTableModel)
            else model.data(index, Qt.ItemDataRole.DisplayRole)
        )
        word = label if isinstance(label, str) and label != state.word else None
        ratio = painter.device().devicePixelRatioF()
        cache_key = (
            option.palette.cacheKey(),
            option.font.key(),
            rect.width(),
            rect.height(),
            ratio,
            state.key,
            word,
        )
        badge = self._badges.get(cache_key)
        if badge is None:
            tokens = option_tokens(option, option.widget)
            if not tokens:
                super().paint(painter, option, index)
                return
            badge = QPixmap(ceil(rect.width() * ratio), ceil(rect.height() * ratio))
            badge.setDevicePixelRatio(ratio)
            badge.fill(Qt.GlobalColor.transparent)
            drawing = QPainter(badge)
            try:
                paint_state_badge(
                    drawing,
                    QRectF(0, 0, rect.width(), rect.height()),
                    state,
                    tokens,
                    option.font,
                    word=word,
                )
            finally:
                drawing.end()
            if len(self._badges) >= 64:
                self._badges.pop(next(iter(self._badges)))
            self._badges[cache_key] = badge
        _paint_track_surface(painter, option)
        painter.drawPixmap(rect.topLeft(), badge)


class LibraryTrackAdornmentDelegate(TextItemDelegate):
    """Paint track covers and use the native checkbox indicator."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        if index.column() != INVENTORY_COVER_COLUMN:
            super().paint(painter, option, index)
            return
        _paint_track_surface(painter, option)
        icon = index.model().data(index, Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon):
            edge = min(28, option.rect.width(), option.rect.height())
            rect = QRect(0, 0, edge, edge)
            rect.moveCenter(option.rect.center())
            icon.paint(painter, rect)

    def initStyleOption(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        if index.column() != INVENTORY_SELECT_COLUMN or not index.isValid():
            super().initStyleOption(option, index)
            return
        model = index.model()
        option.index = (
            index if isinstance(index, QModelIndex) else model.index(index.row(), index.column())
        )
        checked = model.data(index, Qt.ItemDataRole.CheckStateRole)
        if isinstance(checked, Qt.CheckState):
            option.checkState = checked
            option.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        # A check-only cell has no text or decoration to prepare.
        option.styleObject = None  # type: ignore[assignment]  # Qt uses a null style object.


# The remove mark after a chip's text (a multiplication sign).
_REMOVE_MARK: Final = "\N{MULTIPLICATION SIGN}"


class _RemovableChip(QPushButton):
    """0.8.61: one part of an Analytics drill-down in the Library: its text and a remove mark;
    a click, Space, Enter or Delete removes it (24 px tall at least)."""

    def __init__(self, text: str, action: str, parent: QWidget | None = None) -> None:
        super().__init__(f"{text}  {_REMOVE_MARK}", parent)
        self.setProperty("reviewChip", True)
        self.setProperty("actionIcon", "none")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(24)
        self.setAccessibleName(f"Remove {text}")
        self.setAccessibleDescription(action)
        self.setToolTip(f"{action}.")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in {Qt.Key.Key_Delete, Qt.Key.Key_Backspace}:
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class LibraryNeedsDelegate(LibraryTrackTextDelegate):
    """Draw repeated Needs labels on one small surface per layout."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._tiles: dict[
            tuple[int, str, int, int, float, tuple[tuple[str, str], ...]], QPixmap
        ] = {}

    @staticmethod
    def chips(
        rect: QRect, font: QFont, index: QModelIndex | QPersistentModelIndex
    ) -> list[tuple[str, str, QRect]]:
        values = index.model().data(index, LIBRARY_NEEDS_ROLE)
        return LibraryNeedsDelegate._layout_chips(rect, font, values) if values else []

    @staticmethod
    def _layout_chips(
        rect: QRect, font: QFont, values: Sequence[tuple[str, str]]
    ) -> list[tuple[str, str, QRect]]:
        metrics = QFontMetrics(font)
        x = rect.left() + _NEEDS_MARGIN
        right = rect.right() + 1 - _NEEDS_MARGIN
        height = min(rect.height() - 4, metrics.height() + 4)
        if height <= 0:
            return []
        top = rect.center().y() - height // 2
        widths = [metrics.horizontalAdvance(label) + _NEEDS_CHIP_PADDING for _, label in values]
        fit_all = sum(widths) + _NEEDS_GAP * (len(widths) - 1) <= right - x
        chips: list[tuple[str, str, QRect]] = []
        for (key, label), width in zip(values, widths, strict=True):
            remaining_after = len(values) - len(chips) - 1
            reserve = (
                _NEEDS_GAP + metrics.horizontalAdvance(f"+{remaining_after}") + _NEEDS_CHIP_PADDING
                if not fit_all and remaining_after
                else 0
            )
            if x + width > right:
                break
            if x + width + reserve > right and key != "outside":
                break
            chips.append((key, label, QRect(x, top, width, height)))
            x += width + _NEEDS_GAP
        remaining = len(values) - len(chips)
        if remaining:
            label = f"+{remaining}"
            width = metrics.horizontalAdvance(label) + _NEEDS_CHIP_PADDING
            if x + width <= right:
                chips.append(("more", label, QRect(x, top, width, height)))
        return chips

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        needs = index.model().data(index, LIBRARY_NEEDS_ROLE)
        if not needs:
            super().paint(painter, option, index)
            return
        rect, font = option.rect, option.font
        ratio = painter.device().devicePixelRatioF()
        key = (
            option.palette.cacheKey(),
            font.key(),
            rect.width(),
            rect.height(),
            ratio,
            tuple(needs),
        )
        tile = self._tiles.get(key)
        if tile is None:
            local = QRect(0, 0, rect.width(), rect.height())
            chips = self._layout_chips(local, font, needs)
            tokens = option_tokens(option, option.widget)
            if not chips or not tokens:
                super().paint(painter, option, index)
                return
            tile = QPixmap(ceil(local.width() * ratio), ceil(local.height() * ratio))
            tile.setDevicePixelRatio(ratio)
            tile.fill(Qt.GlobalColor.transparent)
            drawing = QPainter(tile)
            try:
                drawing.setFont(font)
                drawing.setRenderHint(QPainter.RenderHint.Antialiasing)
                for kind, label, box in chips:
                    drawing.setPen(QColor(tokens["line"]))
                    drawing.setBrush(QColor(tokens["danger_bg" if kind == "damaged" else "raised"]))
                    drawing.drawRoundedRect(box, 5, 5)
                    drawing.setPen(QColor(tokens["danger" if kind == "damaged" else "text"]))
                    drawing.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)
            finally:
                drawing.end()
            if len(self._tiles) >= 64:
                self._tiles.pop(next(iter(self._tiles)))
            self._tiles[key] = tile
        _paint_track_surface(painter, option)
        painter.drawPixmap(rect.topLeft(), tile)


class LibraryFacetCombo(QComboBox):
    def __init__(self, label: str) -> None:
        super().__init__()
        self._label = label

    def paintEvent(self, _event: QPaintEvent) -> None:
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        if self.currentIndex() == 0:
            option.currentText = self._label
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)


def _track_facet_combo(name: str, label: str, options: Sequence[tuple[str, str]]) -> QComboBox:
    combo = LibraryFacetCombo(label)
    combo.setObjectName(name)
    combo.setAccessibleName(f"Filter tracks by {label.lower()}")
    combo.setProperty("libraryFacet", True)
    combo.setMinimumContentsLength(5)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    for text, value in options:
        combo.addItem(text, value)
    return combo


def _track_text_facet(name: str, label: str, tooltip: str, width: int) -> QLineEdit:
    edit = QLineEdit()
    edit.setObjectName(name)
    edit.setAccessibleName(f"Filter tracks by {label.lower()}")
    edit.setProperty("libraryFacet", True)
    edit.setPlaceholderText(label)
    edit.setToolTip(tooltip)
    edit.setFixedWidth(width)
    return edit


class LibraryTrackTable(SelectionCheckBoxTableView):
    """Select rows from either the dedicated check column or Qt's usual row controls."""

    needs_requested = Signal(int, QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # The table stylesheet leaves the viewport marked translucent. Filling the viewport
        # here lets Qt copy pixels on scroll and repaint only the newly exposed rows.
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def paintEvent(self, event: QPaintEvent) -> None:
        viewport = self.viewport()
        background = viewport.palette().color(viewport.backgroundRole())
        background.setAlpha(255)
        painter = QPainter(viewport)
        try:
            painter.fillRect(event.rect(), background)
        finally:
            painter.end()
        super().paintEvent(event)

    def fit_new_rows(self) -> None:
        """Fit an overflowing result before Qt brings in its vertical scrollbar."""
        bar = self.verticalScrollBar()
        if self.verticalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAsNeeded or bar.maximum():
            return
        viewport = self.maximumViewportSize()
        if self.verticalHeader().length() <= viewport.height():
            return
        style = bar.style()
        if style is None or style.pixelMetric(
            QStyle.PixelMetric.PM_ScrollView_ScrollBarOverlap, None, bar
        ):
            return  # An overlay scrollbar does not take away a gutter in the viewport.
        fitter = fitter_for(self)
        if fitter is not None:
            # A fit to the old width would briefly require a horizontal scrollbar too.
            fitter.apply(available=viewport.width() - bar.sizeHint().width())

    def viewportEvent(self, event: QEvent) -> bool:
        if isinstance(event, QHelpEvent) and event.type() == QEvent.Type.ToolTip:
            index = self.indexAt(event.pos())
            if index.column() == INVENTORY_NEEDS_COLUMN:
                for key, _label, box in LibraryNeedsDelegate.chips(
                    self.visualRect(index), self.font(), index
                ):
                    if box.contains(event.pos()):
                        hint = LIBRARY_NEED_HELP.get(key, str(index.data()))
                        if key != "outside":
                            hint += " Double-click for the available fixes."
                        QToolTip.showText(event.globalPos(), hint, self.viewport(), box)
                        return True
        return super().viewportEvent(event)

    def _check_click(self, event: QMouseEvent) -> bool:
        return (
            event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and self.indexAt(event.position().toPoint()).column() == INVENTORY_SELECT_COLUMN
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._check_click(event):
            index = self.indexAt(event.position().toPoint())
            selection = self.selectionModel()
            selection.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
            selection.select(
                index,
                QItemSelectionModel.SelectionFlag.Toggle | QItemSelectionModel.SelectionFlag.Rows,
            )
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._check_click(event):
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and index.column() == INVENTORY_NEEDS_COLUMN:
            self.needs_requested.emit(index.row(), event.globalPosition().toPoint())
            event.accept()
            return
        if index.column() == INVENTORY_SELECT_COLUMN:
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def _content_width(sample: str) -> Callable[[QFont], int]:
    """A compact column's width at a font: its widest content sample and the cell padding."""

    return lambda font: QFontMetrics(font).horizontalAdvance(sample) + 28


def state_column_width(font: QFont) -> int:
    """The widest state badge at ``font`` (the State column's content width)."""

    return max(state_badge_width(font, state.word) for state in STATE_VOCABULARY) + 12


def _needs_column_width(font: QFont) -> int:
    metrics = QFontMetrics(font)
    summary = max(
        metrics.horizontalAdvance(f"+{count}") for count in range(1, len(LIBRARY_NEED_NAMES) + 1)
    )
    return (
        metrics.horizontalAdvance(LIBRARY_OUTSIDE_CHANGE_LABEL)
        + summary
        + 2 * (_NEEDS_CHIP_PADDING + _NEEDS_MARGIN)
        + _NEEDS_GAP
        + 1  # Table grid line.
    )


# The text columns share the space between the two side panels. Full values remain available on
# hover. Year, Length and Cover keep their compact widths.
TRACK_FIT: Final = TableFit(
    elastic={
        INVENTORY_TITLE_COLUMN: 6,
        INVENTORY_ARTIST_COLUMN: 5,
        INVENTORY_ALBUM_COLUMN: 5,
        INVENTORY_FOLDER_COLUMN: 5,
        0: 10,  # File (a detail column)
        1: 14,  # Path (a detail column)
    },
    compact={
        INVENTORY_YEAR_COLUMN: _content_width("0000"),
        INVENTORY_LENGTH_COLUMN: _content_width("000.0 s"),
        INVENTORY_FORMAT_COLUMN: _content_width("MP3 · 320 kbps"),
        INVENTORY_STATE_COLUMN: state_column_width,
        INVENTORY_NEEDS_COLUMN: _needs_column_width,
        INVENTORY_COVER_COLUMN: lambda font: QFontMetrics(font).horizontalAdvance("Cover") + 14,
    },
)


def fitted_column_widths(font: QFont) -> tuple[int, ...]:
    """The default widths before fitting visible columns to the viewport."""
    wanted = {column: width(font) for column, width in TRACK_FIT.compact.items() if callable(width)}

    return tuple(
        max(width, wanted.get(column, 0)) for column, width in enumerate(INVENTORY_COLUMN_WIDTHS)
    )


# The State filter: its words and the Library pipeline filter each one applies.
STATE_FILTERS: Final = (
    ("Any state", "all"),
    ("Waiting in Review", "review_required"),
    ("Not fingerprinted", "not_fingerprinted"),
    ("Fingerprinted", "fingerprinted"),
    ("Ready to identify", "ready_to_identify"),
    ("Identified", "identified"),
    ("Unresolved", "unresolved"),
    ("Failed", "failures"),
    ("Integrity attention", "integrity_attention"),
    ("Integrity failed", "integrity_fail"),
    # 0.7.40: failed audits split into damaged sources and repairable final frames;
    # 0.8.x (part D): wrong duration headers are repairable too.
    ("Damaged sources (manual review)", "damaged_source"),
    ("Repairable (final frame or header)", "integrity_repairable"),
    # 0.8.63: saved verdicts from an older audit version, counted apart from current damage.
    ("Checked by an older version", "integrity_outdated"),
    # 0.8.64: the Full decode check found that the music jumps (information, never damage).
    ("Plays with glitches", "decode_glitches"),
    # 0.8.61: the files Duplicates leaves out (Files with a video track in Duplicates).
    ("With a video track", "video_track"),
)
# The Format filter: its words and the file extensions it keeps.
FORMAT_FILTERS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("Any format", ()),
    ("MP3", ("mp3",)),
    ("FLAC", ("flac",)),
    ("M4A and MP4", ("m4a", "mp4")),
    ("Ogg Vorbis", ("ogg",)),
    ("APE", ("ape",)),
    ("WMA", ("wma",)),
    ("MP2", ("mp2",)),
)
# The pipeline counts, in order: key, the words after the number, the tooltip.
PIPELINE_COUNTS: Final = (
    ("scanned", "scanned", "Show every scanned track."),
    ("fingerprinted", "fingerprinted", "Show the tracks with a fingerprint."),
    ("identified", "identified", "Show the identified tracks."),
    ("to_review", "to review", "Open Review: these proposals wait for your decision."),
)


# The arrow between two counts (U+203A, a single right-pointing angle quotation mark).
COUNT_SEPARATOR: Final = chr(0x203A)

TRACK_VIEW_LABELS: Final[tuple[tuple[LibraryTrackView, str], ...]] = (
    ("all", "All tracks"),
    ("needs_attention", "Needs attention"),
    ("ready_to_review", "Ready to review"),
    ("recently_changed", "Recently changed"),
    ("no_cover", "No cover"),
    ("lossless", "Lossless"),
)


class LibraryTrackViewButton(QPushButton):
    def __init__(self, title: str, key: str) -> None:
        super().__init__()
        self.setObjectName("libraryTrackView" + "".join(word.title() for word in key.split("_")))
        self.setProperty("libraryTrackView", True)
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self.setCheckable(True)
        self.setMinimumHeight(28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title = title
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 8, 3)
        row.setSpacing(4)
        label = QLabel(title)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(label, 1)
        self.count = QLabel()
        self.count.setObjectName("libraryTrackViewCount")
        self.count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.count)
        self.set_count(None)

    def set_count(self, count: int | None) -> None:
        text = "…" if count is None else f"{count:,}"
        if self.count.text() == text:
            return
        self.count.setText(text)
        units = "track" if count == 1 else "tracks"
        name = self.title if count is None else f"{self.title}, {count:,} {units}"
        self.setAccessibleName(name)
        self.setToolTip(name)


class PipelineCountsLine(QFrame):
    """N scanned, N fingerprinted, N identified, N to review: one line, each count a button."""

    count_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("libraryPipelineCounts")
        self.setAccessibleName("Library pipeline counts")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.buttons: dict[str, QPushButton] = {}
        for index, (key, _words, tooltip) in enumerate(PIPELINE_COUNTS):
            if index:
                separator = QLabel(COUNT_SEPARATOR)
                separator.setObjectName("libraryCountSeparator")
                separator.setAccessibleName("then")
                layout.addWidget(separator)
            button = QPushButton()
            button.setObjectName("libraryCount" + "".join(part.title() for part in key.split("_")))
            button.setProperty("libraryCount", True)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(tooltip)
            # 0.8.36 (part RD, V-04): a count is never cut ("27 fingerprinted" read
            # "' fingerprint" at 1366 px); the folder button beside it elides its path instead.
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            button.clicked.connect(
                lambda _checked=False, chosen=key: self.count_requested.emit(chosen)
            )
            self.buttons[key] = button
            layout.addWidget(button)
        self.counts: dict[str, int] = {}
        self.update_counts(PipelineCounts(0, 0, 0, 0, 0, 0))

    def update_counts(self, counts: PipelineCounts) -> None:
        fingerprinted = (
            max(0, counts.indexed - counts.not_fingerprinted)
            if counts.fingerprint_ready is None
            else counts.fingerprint_ready
        )
        values = {
            "scanned": counts.indexed,
            "fingerprinted": fingerprinted,
            "identified": 0 if counts.identified is None else counts.identified,
            "to_review": counts.awaiting_review,
        }
        self.counts = values
        for key, words, tooltip in PIPELINE_COUNTS:
            button = self.buttons[key]
            text = f"{values[key]:,} {words}"
            button.setText(text)
            button.setAccessibleName(f"{text}. {tooltip}")


class LibraryFolderButton(QToolButton):
    """The library folder chooser: "M:\\Music, 1 more"; its menu adds and lists folders."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("libraryFolderButton")
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolTip("The folders the Library scans. Choose one to add folders or files.")
        # 0.8.36 (part RD, V-04): a long path gives way (elided, whole in the accessible name)
        # instead of squeezing the pipeline counts beside it.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(148)
        self.folder_menu = QMenu(self)
        self.folder_menu.setObjectName("libraryFolderMenu")
        self.folder_menu.setToolTipsVisible(True)
        self.setMenu(self.folder_menu)
        self.roots: tuple[Path, ...] = ()
        self.files = 0
        self.set_roots((), files=0)

    def set_roots(self, roots: Sequence[Path], *, files: int) -> None:
        self.roots = tuple(roots)
        self.files = files
        if not self.roots and not files:
            text = "Choose a library folder"
        elif not self.roots:
            text = f"{files:,} selected file{'' if files == 1 else 's'}"
        else:
            text = str(self.roots[0])
            more = len(self.roots) - 1 + (1 if files else 0)
            if more:
                text += f", {more} more"
        self.setText(text)
        listed = "; ".join(str(root) for root in self.roots)
        self.setAccessibleName(f"Library folders: {listed or text}")


class SelectionActionBar(ActionOverflowBar):
    """The selection bar's buttons with a More menu that is always there.

    The primary buttons keep their natural width; the ones that do not fit go to the top of More.
    Below them More lists every other Library action in groups (``add_group``): buttons that never
    show in the bar (they live in a hidden holder, so ``findChild`` and ``click()`` still work and
    a button the application hides, such as Plex setup while it is not needed, is left out).
    The menu is rebuilt each time it opens, from the buttons' current text, state and tooltip.
    """

    def __init__(
        self, *, object_name: str, accessible_name: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(object_name=object_name, accessible_name=accessible_name, parent=parent)
        self._groups: list[tuple[str, tuple[QAbstractButton, ...]]] = []
        self._holder = QWidget(self)
        self._holder.setObjectName(f"{object_name}Holder")
        self._holder.hide()
        self.more_button.setText("More")
        self.more_button.setAccessibleName("More actions")
        self.more_button.setToolTip("Every other action for the selected tracks and the library.")
        self.more_button.show()

    def add_group(self, title: str, buttons: Sequence[QAbstractButton]) -> None:
        for button in buttons:
            button.setParent(self._holder)
        self._groups.append((title, tuple(buttons)))

    @property
    def groups(self) -> tuple[tuple[str, tuple[QAbstractButton, ...]], ...]:
        return tuple(self._groups)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(
            hint.width() + self.more_button.sizeHint().width() + self._row.spacing(),
            hint.height(),
        )

    def _relayout(self) -> None:
        self._slots = self._live()
        if not shiboken6.isValid(self) or not shiboken6.isValid(self.more_button):
            return
        shown = [(slot, widget) for slot, widget in self._slots if not widget.isHidden()]
        for slot, widget in self._slots:
            if widget.isHidden():
                slot.hide()
        spacing = self._row.spacing()
        budget = self.width() - self.more_button.sizeHint().width() - spacing
        used = 0
        fits = True
        overflowed: list[QWidget] = []
        for slot, widget in shown:
            width = widget.sizeHint().width()
            need = width + (spacing if used else 0)
            if fits and used + need <= budget:
                used += need
                slot.setFixedWidth(width)
                slot.show()
            else:
                fits = False
                slot.hide()
                overflowed.append(widget)
        self.more_button.show()
        self._overflowed = overflowed
        self.updateGeometry()

    def _fill_menu(self) -> None:
        menu = self.more_menu
        menu.clear()
        for widget in self._overflowed:
            if shiboken6.isValid(widget) and isinstance(widget, QAbstractButton):
                self._mirror(widget)
        for title, buttons in self._groups:
            shown = [
                button for button in buttons if shiboken6.isValid(button) and not button.isHidden()
            ]
            if not shown:
                continue
            menu.addSection(title)
            for button in shown:
                self._mirror(button)

    def _mirror(self, button: QAbstractButton) -> QAction:
        text = button.text() or button.accessibleName() or button.toolTip()
        literal = text.replace("&&", "&")  # a button text is in mnemonic form
        action = self.more_menu.addAction(button.icon(), literal.replace("&", "&&"))
        action.setObjectName(f"{button.objectName()}MenuAction")
        action.setToolTip(button.toolTip())
        action.setEnabled(button.isEnabled())
        action.setProperty(ICON_KEY_PROPERTY, button.property(ICON_KEY_PROPERTY))
        if button.property("kind") == "remove" or button.property("dangerAction"):
            mark_write_action(action, remove=True)
        elif button.property("writeAction") or button.property("kind") == "write":
            mark_write_action(action)  # 0.8.36 (V-01): a write shows in write-text
        action.triggered.connect(button.click)
        return action


class TrackDetailValue(QLabel):
    """One value of the track details: selectable, wrapping (a path at its folders, 0.8.x
    unreleased), and what is copied is the value itself, without the break marks."""

    def __init__(self, value: str) -> None:
        super().__init__(breakable_at_separators(value) if value else "—")
        self.value = value
        self.setObjectName("libraryTrackDetailsValue")
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # The first line at the top whatever height the row gets, beside its label.
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        # It takes the width it is given, so the panel never scrolls sideways; a word longer
        # than that (rare: a path wraps at its folders and spaces) is cut, never the panel, and
        # the tooltip and a copy keep it whole (as Settings' wrapping lines do).
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)  # its height follows its width (the wrapped lines)
        self.setSizePolicy(policy)
        self.setMinimumWidth(1)

    def copy_selection(self) -> None:
        if self.hasSelectedText():
            QApplication.clipboard().setText(without_break_marks(self.selectedText()))

    def set_value(self, value: str) -> None:
        if self.value != value:
            self.value = value
            self.setText(breakable_at_separators(value) if value else "—")

    def copy_value(self) -> None:
        QApplication.clipboard().setText(self.value)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.matches(QKeySequence.StandardKey.Copy) and self.hasSelectedText():
            self.copy_selection()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        menu.setObjectName("libraryTrackDetailsValueMenu")
        copy = menu.addAction("Copy")
        copy.setEnabled(self.hasSelectedText())
        copy.triggered.connect(self.copy_selection)
        whole = menu.addAction("Copy the whole value")
        whole.setEnabled(bool(self.value))
        whole.triggered.connect(self.copy_value)
        menu.addSeparator()
        select = menu.addAction("Select all")
        select.triggered.connect(lambda: self.setSelection(0, len(self.text())))
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        menu.popup(event.globalPos())
        event.accept()


class TrackDetailsPanel(QFrame):
    """The current track's details: full path, technical facts and every pipeline stage.

    0.8.x (unreleased): one grid row per field, each label on the first line of its value
    whatever the wrapping (both at the top of their row, the label moved down to the value's
    baseline), and the rows keep their own height (the space left over goes below the last
    row; before, a tall panel shared it out among the rows and centred each value in its taller
    row, away from its label). A long path wraps at its folders.
    """

    def __init__(self, callbacks: LibraryCallbacks | None = None) -> None:
        super().__init__()
        self.setObjectName("libraryTrackDetails")
        self.setAccessibleName("Track details")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumWidth(240)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        heading = QLabel("Track details")
        heading.setObjectName("libraryTrackDetailsTitle")
        heading.setProperty("typeStyle", "heading")
        layout.addWidget(heading)

        self.identity = QWidget()
        identity_layout = QHBoxLayout(self.identity)
        identity_layout.setContentsMargins(0, 0, 0, 0)
        self.cover = QLabel()
        self.cover.setObjectName("libraryTrackDetailsCover")
        self.cover.setAccessibleName("Track cover")
        self.cover.setFixedSize(48, 48)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        identity_layout.addWidget(self.cover, alignment=Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(4)
        self.track_heading = QLabel()
        self.track_heading.setObjectName("libraryTrackDetailsHeading")
        self.track_heading.setProperty("typeStyle", "heading")
        self.track_subtitle = QLabel()
        self.track_subtitle.setObjectName("libraryTrackDetailsSubtitle")
        self.track_state = QLabel()
        self.track_state.setObjectName("libraryTrackDetailsState")
        for label in (self.track_heading, self.track_subtitle, self.track_state):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            text.addWidget(label)
        identity_layout.addLayout(text, 1)
        layout.addWidget(self.identity)
        self.identity.hide()

        self.play_button = self._action(
            "Play", "libraryDetailsPlay", None if callbacks is None else callbacks.play_selected
        )
        self.review_button = self._action(
            "Show in Review",
            "libraryDetailsReview",
            None if callbacks is None else callbacks.show_in_review,
        )
        self.edit_button = self._action(
            "Edit tags…",
            "libraryDetailsEdit",
            None if callbacks is None else callbacks.open_tag_editor,
        )
        self.research_button = self._action(
            "Research album",
            "libraryDetailsResearch",
            None if callbacks is None else callbacks.research_selected,
        )
        self.fix_button = QPushButton("Fix…")
        self.fix_button.setObjectName("libraryDetailsFix")
        self.fix_button.setAccessibleName("Fix an indexed need for this track")
        self.fix_button.hide()
        actions = QGridLayout()
        actions.setSpacing(4)
        actions.addWidget(self.play_button, 0, 0)
        actions.addWidget(self.review_button, 0, 1)
        actions.addWidget(self.edit_button, 1, 0, 1, 2)
        actions.addWidget(self.research_button, 2, 0, 1, 2)
        actions.addWidget(self.fix_button, 3, 0, 1, 2)
        layout.addLayout(actions)
        self._undo: Callable[[], object] | None = None
        self.undo_button = self._action("Undo last change…", "libraryDetailsUndo", self._run_undo)
        self.undo_button.setProperty("kind", "write")
        layout.addWidget(self.undo_button)
        self._activity: Callable[[], object] | None = None
        self.activity_button = self._action(
            "Show in Activity", "libraryDetailsActivity", self._run_activity
        )
        layout.addWidget(self.activity_button)

        self.empty_label = QLabel("Select a track to see its details.")
        self.empty_label.setObjectName("libraryTrackDetailsEmpty")
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)
        self._recognition_evidence = QLabel()
        self._recognition_evidence.setObjectName("libraryTrackRecognitionEvidence")
        self._recognition_evidence.setTextFormat(Qt.TextFormat.PlainText)
        self._recognition_evidence.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._recognition_evidence.setWordWrap(True)
        self._recognition_evidence.hide()
        layout.addWidget(self._recognition_evidence)
        self._grid_host = QWidget()
        self._grid_host.setObjectName("libraryTrackDetailsGrid")
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(8)
        self._grid.setColumnStretch(1, 1)
        content = QWidget()
        content.setObjectName("libraryTrackDetailsContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._grid_host)
        content_layout.addStretch(1)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("libraryTrackDetailsScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidget(content)
        layout.addWidget(self._scroll, 1)
        self.fields: list[tuple[str, str]] = []
        self._visible_fields: tuple[tuple[str, str, str], ...] = ()
        self._rows: list[tuple[QLabel, TrackDetailValue]] = []

    def _action(self, text: str, name: str, run: Callable[[], None] | None) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAccessibleName(text.rstrip("…"))
        if run is not None:
            button.clicked.connect(run)
        button.hide()
        return button

    def show_track(self, title: str, subtitle: str, state: str, state_tip: str) -> None:
        self.identity.show()
        self.track_heading.setText(title)
        self.track_subtitle.setText(subtitle)
        self.track_state.setText(state)
        self.track_state.setToolTip(state_tip)
        self.track_state.setVisible(bool(state))
        self.cover.show()
        self.empty_label.hide()
        self.play_button.show()
        self.review_button.show()
        self.edit_button.show()
        self.research_button.hide()

    def show_selection(self, count: int, one_album: bool = False) -> None:
        self.identity.setVisible(count > 0)
        self.track_heading.setText(f"{count:,} tracks selected" if count else "")
        self.track_subtitle.setText("Looks like one album" if one_album else "")
        self.track_state.hide()
        self.cover.hide()
        self.fix_button.hide()
        for button in (self.play_button, self.review_button, self.edit_button):
            button.hide()
        self.research_button.setVisible(one_album)
        self.set_undo(None)
        self.set_activity(None)
        self.show_fields(())

    def set_cover(self, image: QPixmap | None) -> None:
        if image is None:
            self.cover.clear()
        else:
            self.cover.setPixmap(
                image.scaled(
                    self.cover.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def set_undo(
        self, run: Callable[[], object] | None, *, enabled: bool = True, tooltip: str = ""
    ) -> None:
        self._undo = run
        self.undo_button.setEnabled(enabled)
        self.undo_button.setToolTip(tooltip)
        self.undo_button.setVisible(run is not None)

    def _run_undo(self) -> None:
        if self._undo is not None:
            self._undo()

    def set_activity(self, run: Callable[[], object] | None) -> None:
        self._activity = run
        self.activity_button.setVisible(run is not None)

    def _run_activity(self) -> None:
        if self._activity is not None:
            self._activity()

    def rows(self) -> tuple[tuple[QLabel, TrackDetailValue], ...]:
        """Each shown field's label and value widgets."""

        return tuple(self._rows[: len(self.fields)])

    def set_recognition_evidence(self, text: str) -> None:
        self._recognition_evidence.setText(text)
        self._recognition_evidence.setAccessibleName(text)
        self._recognition_evidence.setVisible(bool(text))

    def show_fields(self, fields: Sequence[tuple[str, str, str]]) -> None:
        """Show ``(label, value, tooltip)`` rows; no rows shows the empty text."""

        self.empty_label.setVisible(not fields and self.identity.isHidden())
        if tuple(fields) == self._visible_fields:
            return
        self._visible_fields = tuple(fields)
        self.fields = [(label, value) for label, value, _tooltip in fields]
        while len(self._rows) < len(fields):
            row = len(self._rows)
            name = QLabel()
            name.setObjectName("libraryTrackDetailsLabel")
            name.setProperty("typeStyle", "label")
            text = TrackDetailValue("")
            self._grid.addWidget(name, row, 0, Qt.AlignmentFlag.AlignTop)
            self._grid.addWidget(text, row, 1, Qt.AlignmentFlag.AlignTop)
            self._rows.append((name, text))
        for (name, text), (label, value, tooltip) in zip(self._rows, fields, strict=False):
            name.setText(label)
            text.set_value(value)
            text.setToolTip(tooltip or value)
            text.setAccessibleName(f"{label}: {value or 'none'}")
            name.show()
            text.show()
        for name, text in self._rows[len(fields) :]:
            name.hide()
            text.hide()
        self._align_labels()

    def _align_labels(self) -> None:
        """Move each label down to its value's first baseline (the label type is smaller)."""

        for name, text in self.rows():
            name.ensurePolished()
            text.ensurePolished()
            drop = text.fontMetrics().ascent() - name.fontMetrics().ascent()
            name.setContentsMargins(0, max(0, drop), 0, 0)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._align_labels()


class LibraryWorkspace(QWidget):
    """The Library: folders and counts, filters, the selection bar and the track table."""

    pipeline_action_requested = Signal(str)
    pipeline_stage_requested = Signal(int)
    documentation_requested = Signal(str)
    # 0.8.6: the Analytics drill-down chip's Clear.
    analytics_filter_cleared = Signal()
    # 0.8.61: one part of the drill-down removed (its chip's key).
    analytics_chip_removed = Signal(str)
    # 0.8.10: a pipeline count of the header (scanned, fingerprinted, identified,
    # to_review), and the track details' toggle.
    pipeline_count_requested = Signal(str)
    track_details_toggled = Signal(bool)
    # The Albums view: the page shown ("tracks" or "albums"), and the switch the user pressed.
    library_view_changed = Signal(str)
    library_view_chosen = Signal(str)
    track_view_requested = Signal()
    # 0.8.34: the selection bar's Clear was pressed (it also stops a Select all being read).
    selection_cleared = Signal()

    def __init__(
        self,
        *,
        scope_model: QAbstractItemModel,
        inventory_model: QAbstractItemModel,
        default_recursive: bool,
        callbacks: LibraryCallbacks,
        inventory_table_factory: Callable[[], QTableView],
        inventory_header_factory: Callable[[QTableView], QHeaderView],
    ) -> None:
        super().__init__()
        self.setObjectName("libraryPage")
        self.setAccessibleName("Library workspace")
        self._callbacks = callbacks

        content = QVBoxLayout(self)
        content.setContentsMargins(16, 16, 16, 12)
        content.setSpacing(12)

        # The header: title, folders, the pipeline counts, Help and Scan now.
        header = QHBoxLayout()
        header.setSpacing(12)
        title = QLabel("Library")
        title.setObjectName("libraryTitle")
        title.setAccessibleName("Library workspace")
        header.addWidget(title)
        header.addWidget(self._build_view_switch())
        self.folder_button = LibraryFolderButton()
        self.pipeline_counts = PipelineCountsLine()
        self.pipeline_counts.count_requested.connect(self.pipeline_count_requested.emit)
        header.addWidget(self.pipeline_counts)
        header.addStretch(1)
        self.saved_views_button = QPushButton("Saved views…")
        self.saved_views_button.setObjectName("librarySavedViewsButton")
        self.saved_views_button.setAccessibleName("Saved Library views")
        self.saved_views_button.setToolTip(
            "Save this filter or open, order and export a saved view."
        )
        self.saved_views_button.clicked.connect(callbacks.open_saved_views)
        header.addWidget(self.saved_views_button)
        header.addWidget(
            DocumentationLinkButton(
                "library", lambda section: self.documentation_requested.emit(section)
            )
        )
        self.cancel_button = QPushButton("Cancel scan")
        self.cancel_button.setObjectName("cancelScanButton")
        self.cancel_button.setAccessibleName("Cancel active scan")
        self.cancel_button.setToolTip("End the active read-only scan after the current file.")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(callbacks.cancel_active_job)
        # Shown only while there is a scan to cancel.
        self.cancel_button.setVisible(False)
        self.cancel_button.installEventFilter(self)
        header.addWidget(self.cancel_button)
        self.scan_button = QPushButton("Scan now")
        self.scan_button.setObjectName("scanButton")
        self.scan_button.setAccessibleName("Scan now")
        self.scan_button.setToolTip(
            "Read the library folders again: new, changed and missing files. Scanning never "
            "changes a file."
        )
        self.scan_button.clicked.connect(callbacks.start_scan)
        header.addWidget(self.scan_button)
        content.addLayout(header)

        self.workspace_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.workspace_splitter.setObjectName("libraryWorkspaceSplitter")
        self.workspace_splitter.setChildrenCollapsible(True)
        self.scope_panel = self._build_scope_panel(
            scope_model=scope_model,
            default_recursive=default_recursive,
            callbacks=callbacks,
        )
        self.inventory_panel = self._build_inventory_panel(
            inventory_model=inventory_model,
            callbacks=callbacks,
            inventory_table_factory=inventory_table_factory,
            inventory_header_factory=inventory_header_factory,
        )
        self.workspace_splitter.addWidget(self.scope_panel)
        self.workspace_splitter.addWidget(self.inventory_panel)
        self.workspace_splitter.setCollapsible(0, True)
        self.workspace_splitter.setCollapsible(1, False)
        self.workspace_splitter.setStretchFactor(0, 0)
        self.workspace_splitter.setStretchFactor(1, 1)
        self.workspace_splitter.setSizes((218, 900))
        self.scope_toggle_button.clicked.connect(self._toggle_scope_panel)
        # The Tracks page (everything above) and, once installed, the Albums view.
        self.library_view_stack = QStackedWidget(self)
        self.library_view_stack.setObjectName("libraryViewStack")
        self.library_view_stack.addWidget(self.workspace_splitter)
        self.library_view_stack.currentChanged.connect(self._library_page_changed)
        self.albums_view: QWidget | None = None
        content.addWidget(self.library_view_stack, 1)

        self.folder_button.folder_menu.aboutToShow.connect(self._fill_folder_menu)

    # -- the header ---------------------------------------------------------------------------

    def _build_view_switch(self) -> QWidget:
        """Tracks | Albums: a two-button segmented control, the choice remembered."""

        switch = QWidget(self)
        switch.setObjectName("libraryViewSwitch")
        switch.setAccessibleName("Show tracks or albums")
        layout = QHBoxLayout(switch)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.view_switch_group = QButtonGroup(switch)
        self.view_switch_group.setExclusive(True)
        self.tracks_view_button = QPushButton("Tracks", switch)
        self.albums_view_button = QPushButton("Albums", switch)
        for button, name, position, key, tooltip in (
            (
                self.tracks_view_button,
                "libraryTracksViewButton",
                "first",
                "tracks",
                "Show the library's tracks, with their filters and actions.",
            ),
            (
                self.albums_view_button,
                "libraryAlbumsViewButton",
                "last",
                "albums",
                "Show the library's albums as covers, to find the covers that need attention.",
            ),
        ):
            button.setObjectName(name)
            button.setProperty("segment", True)
            button.setProperty("segmentPosition", position)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setCheckable(True)
            button.setToolTip(tooltip)
            button.setAccessibleName(f"Show {key}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            keep_room_for_checked_words(button, 28)  # bold when checked (padding 14 px a side)
            button.clicked.connect(lambda _checked=False, value=key: self._choose_view(value))
            self.view_switch_group.addButton(button)
            layout.addWidget(button)
        self.tracks_view_button.setChecked(True)
        self.albums_view_button.setEnabled(False)
        self.albums_view_button.setToolTip("The Albums view is not available here.")
        self.view_switch = switch
        return switch

    def install_albums_view(self, view: QWidget) -> None:
        """Add the Albums view as the switch's second page (the window builds it)."""

        self.albums_view = view
        self.library_view_stack.addWidget(view)
        self.albums_view_button.setEnabled(True)
        self.albums_view_button.setToolTip(
            "Show the library's albums as covers, to find the covers that need attention."
        )

    @property
    def library_view(self) -> str:
        """The page shown: "albums" while the Albums view shows, else "tracks"."""

        current = self.library_view_stack.currentWidget()
        return "albums" if current is not None and current is self.albums_view else "tracks"

    def show_library_view(self, view: str) -> None:
        """Show the Tracks page or the Albums view (as the switch does, without remembering)."""

        target = self.albums_view if view == "albums" else self.workspace_splitter
        if target is None:
            target = self.workspace_splitter
        self.library_view_stack.setCurrentWidget(target)
        self._sync_view_switch()

    def _choose_view(self, view: str) -> None:
        self.show_library_view(view)
        self.library_view_chosen.emit(self.library_view)

    def _sync_view_switch(self) -> None:
        albums = self.library_view == "albums"
        self.albums_view_button.setChecked(albums)
        self.tracks_view_button.setChecked(not albums)

    def _library_page_changed(self, _index: int) -> None:
        self._sync_view_switch()
        self.library_view_changed.emit(self.library_view)

    def update_pipeline_counts(self, counts: PipelineCounts) -> None:
        self.pipeline_counts.update_counts(counts)

    def set_library_roots(self, roots: Sequence[Path], *, files: int = 0) -> None:
        self.folder_button.set_roots(roots, files=files)

    def _fill_folder_menu(self) -> None:
        menu = self.folder_button.folder_menu
        menu.clear()
        if self.folder_button.roots:
            menu.addSection("Folders in the library")
            for root in self.folder_button.roots:
                entry = menu.addAction(str(root))
                entry.setEnabled(False)
        add_folder = menu.addAction("Add a folder…")
        add_folder.setObjectName("libraryAddFolderAction")
        add_folder.setToolTip("Add a folder to the library; it is read when you scan.")
        add_folder.triggered.connect(self.add_button.click)
        add_files = menu.addAction("Add files…")
        add_files.setObjectName("libraryAddFilesAction")
        add_files.setToolTip("Add single files to this session's library list.")
        add_files.triggered.connect(self.add_files_button.click)
        recursive = menu.addAction("Include subfolders of new folders")
        recursive.setObjectName("libraryIncludeSubfoldersAction")
        recursive.setCheckable(True)
        recursive.setChecked(self.recursive_checkbox.isChecked())
        recursive.toggled.connect(self.recursive_checkbox.setChecked)
        menu.addSeparator()
        folders = menu.addAction(
            "Show the folder list" if self.folder_panel.isHidden() else "Hide the folder list"
        )
        folders.setObjectName("libraryFolderListAction")
        folders.setToolTip(
            "Every folder and file of the library, with Remove and the subfolder choice."
        )
        folders.triggered.connect(self.scope_toggle_button.click)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        table = getattr(self, "inventory_table", None)
        if (
            watched is table
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and isinstance(table, SelectionCheckBoxTableView)
        ):
            if (
                event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and table.currentIndex().isValid()
            ):
                self.track_details_toggle.setChecked(True)
                self.track_details.setFocus(Qt.FocusReason.ShortcutFocusReason)
                return True
            if event.key() == Qt.Key.Key_Space:
                self._callbacks.play_selected()
                return True
            if event.key() == Qt.Key.Key_F2:
                self._callbacks.open_tag_editor()
                return True
        # Stop (playback) shows only while it can stop something. 0.8.22: the old Cancel
        # scan button stays hidden: the header's job controls (Pause, Continue, Cancel) replace
        # it.
        if (
            event.type() == QEvent.Type.EnabledChange
            and isinstance(watched, QWidget)
            and watched is getattr(self, "stop_playback_button", None)
        ):
            watched.setVisible(watched.isEnabled())
        return super().eventFilter(watched, event)

    def _toggle_scope_panel(self) -> None:
        shown = self.folder_panel.isHidden()
        self.folder_panel.setVisible(shown)
        self.scope_toggle_button.setText("Hide" if shown else "Show")

    def set_track_view(self, view: LibraryTrackView) -> None:
        self.current_track_view = view
        self.track_view_buttons[view].setChecked(True)

    def set_track_view_counts(self, counts: LibraryTrackViewCounts | None) -> None:
        for key, button in self.track_view_buttons.items():
            button.set_count(None if counts is None else getattr(counts, key))

    def _choose_track_view(self, view: LibraryTrackView) -> None:
        self.set_track_view(view)
        self.track_view_requested.emit()

    def _build_scope_panel(
        self,
        *,
        scope_model: QAbstractItemModel,
        default_recursive: bool,
        callbacks: LibraryCallbacks,
    ) -> QFrame:
        rail = QFrame()
        rail.setObjectName("libraryViewsRail")
        rail.setAccessibleName("Library views and folders")
        rail.setMinimumWidth(168)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(8, 8, 8, 8)
        rail_layout.setSpacing(4)
        views = QLabel("Views")
        views.setObjectName("libraryPanelTitle")
        rail_layout.addWidget(views)
        group = QButtonGroup(rail)
        self.track_view_buttons: dict[LibraryTrackView, LibraryTrackViewButton] = {}
        for key, title in TRACK_VIEW_LABELS:
            button = LibraryTrackViewButton(title, key)
            button.clicked.connect(lambda _checked=False, view=key: self._choose_track_view(view))
            group.addButton(button)
            self.track_view_buttons[key] = button
            rail_layout.addWidget(button)
        self.set_track_view("all")
        self.inventory_needs_filter = _track_facet_combo(
            "inventoryNeedsFilter",
            "Needs",
            (("Needs", ""), *((label, need) for need, label in LIBRARY_NEED_NAMES.items())),
        )
        rail_layout.addWidget(self.inventory_needs_filter)
        rail_layout.addSpacing(8)
        rail_layout.addWidget(self.folder_button)

        panel = QFrame()
        panel.setObjectName("libraryScopePanel")
        self.folder_panel = panel
        panel.setMinimumWidth(0)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        heading_row = QHBoxLayout()
        heading = QLabel("Folders")
        heading.setObjectName("libraryPanelTitle")
        heading_row.addWidget(heading, 1)
        self.scope_toggle_button = QPushButton("Hide")
        self.scope_toggle_button.setObjectName("toggleScanScopeButton")
        self.scope_toggle_button.setAccessibleName("Show or hide the folder list")
        self.scope_toggle_button.setProperty("kind", "quiet")
        heading_row.addWidget(self.scope_toggle_button)
        layout.addLayout(heading_row)
        self.scope_card = QLabel("0 folders selected")
        self.scope_card.setObjectName("libraryScopeSummary")
        self.scope_card.setWordWrap(True)
        layout.addWidget(self.scope_card)

        self.recursive_checkbox = QCheckBox("Include subfolders")
        self.recursive_checkbox.setObjectName("recursiveCheckBox")
        self.recursive_checkbox.setAccessibleName("Include subfolders")
        self.recursive_checkbox.setChecked(default_recursive)
        self.recursive_checkbox.setToolTip("Include the files in subfolders of new folders.")
        layout.addWidget(self.recursive_checkbox)

        add_row = QVBoxLayout()
        add_row.setSpacing(4)
        self.add_button = QPushButton("Add a folder…")
        self.add_button.setObjectName("addFolderButton")
        self.add_button.setAccessibleName("Add folder")
        self.add_button.setToolTip("Add a folder to the library; it is read when you scan.")
        self.add_button.clicked.connect(callbacks.choose_folder)
        add_row.addWidget(self.add_button)

        self.add_files_button = QPushButton("Add files…")
        self.add_files_button.setObjectName("addFilesButton")
        self.add_files_button.setAccessibleName("Add MP3 files")
        self.add_files_button.setToolTip(
            "Add single files to this session's library list. Large selections are paged in "
            "the table."
        )
        self.add_files_button.clicked.connect(callbacks.choose_files)
        add_row.addWidget(self.add_files_button)
        layout.addLayout(add_row)

        self.remove_button = QPushButton("Remove")
        self.remove_button.setObjectName("removeRootButton")
        self.remove_button.setAccessibleName("Remove selected scope item")
        self.remove_button.setToolTip(
            "Take the selected folder or file off this list. No file is changed or moved."
        )
        self.remove_button.clicked.connect(callbacks.remove_scope_item)
        layout.addWidget(self.remove_button)

        self.scope_view = ScopeSelectionCheckBoxTableView()
        self.scope_view.setObjectName("scopeRootsTable")
        self.scope_view.setAccessibleName("Scan scope folders and selected files")
        self.scope_view.setModel(scope_model)
        self.scope_view.setAlternatingRowColors(True)
        self.scope_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.scope_view.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.scope_view.verticalHeader().setVisible(False)
        self.scope_view.verticalHeader().setDefaultSectionSize(42)
        self.scope_view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.scope_view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.scope_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scope_view.horizontalScrollBar().setSingleStep(12)
        self.scope_header = ScopeCheckableHeaderView(self.scope_view)
        self.scope_header.setObjectName("scopeRootsTableHeader")
        self.scope_header.setToolTip(
            "Use the checkbox to include all folders; click a title to sort."
        )
        self.scope_view.setHorizontalHeader(self.scope_header)
        self.scope_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.scope_header.setStretchLastSection(False)
        for column, width in enumerate((150, 100)):
            self.scope_view.setColumnWidth(column, width)
        self.scope_view.setToolTip(
            "Each folder keeps its subfolder choice; selected files count for this session only."
        )
        layout.addWidget(self.scope_view, 1)

        scope_note = QLabel("The list is read when a scan starts.")
        scope_note.setObjectName("scopeSnapshotNote")
        scope_note.setWordWrap(True)
        layout.addWidget(scope_note)
        rail_layout.addWidget(panel, 1)
        return rail

    # -- filters, the selection bar and the table -------------------------------------------------

    def _build_inventory_panel(
        self,
        *,
        inventory_model: QAbstractItemModel,
        callbacks: LibraryCallbacks,
        inventory_table_factory: Callable[[], QTableView],
        inventory_header_factory: Callable[[QTableView], QHeaderView],
    ) -> QFrame:
        panel = QFrame()
        panel.setObjectName("libraryInventoryPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        filter_bar = QHBoxLayout()
        filter_bar.setSpacing(4)
        self.inventory_search_box = QLineEdit()
        self.inventory_search_box.setObjectName("inventorySearchBox")
        self.inventory_search_box.setAccessibleName("Filter tracks")
        self.inventory_search_box.setPlaceholderText("Search tracks")
        self.inventory_search_box.setMinimumWidth(120)
        self.inventory_search_box.setClearButtonEnabled(True)
        self.inventory_search_box.setToolTip(
            "Search tracks by title, artist, album or folder. Press / to focus it."
        )
        search_key = QShortcut(QKeySequence("/"), self)
        search_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        search_key.activated.connect(self.inventory_search_box.setFocus)
        self.library_view_changed.connect(lambda view: search_key.setEnabled(view == "tracks"))
        filter_bar.addWidget(self.inventory_search_box, 1)

        self.inventory_pipeline_filter = _track_facet_combo(
            "inventoryPipelineFilter", "State", STATE_FILTERS
        )
        self.inventory_pipeline_filter.setToolTip("Show only the tracks in one state.")
        for value, tooltip in (
            (
                "damaged_source",
                "Failed audits with damage a tag write cannot fix (a truncated MP4, no MPEG "
                "audio header, unreadable bit rate or length). Never written automatically.",
            ),
            (
                "integrity_repairable",
                "Failed audits whose only failure is a truncated final MP3 frame, which Repair "
                "frames trims.",
            ),
            (
                "video_track",
                "Files with a video track (a music video saved as an MP4, M4A or WMA file). "
                "Duplicates leaves them out: they are never grouped, kept or removed as copies "
                "of a song.",
            ),
            (
                "integrity_outdated",
                "Files an older version of the integrity audit checked. Today's audit judges "
                "some files differently, so their saved verdict is not trusted: check them again "
                "(Home > Check again, or Tools > Audio files > Check files again).",
            ),
            (
                "decode_glitches",
                "MP3 files whose music jumps where frames are missing or damaged, as the Full "
                "decode check found (Tools > Audio files > Full decode check). Information only: "
                "nothing is held or removed for it. A good copy in the backup folders can replace "
                "one.",
            ),
        ):
            self.inventory_pipeline_filter.setItemData(
                self.inventory_pipeline_filter.findData(value),
                tooltip,
                Qt.ItemDataRole.ToolTipRole,
            )
        filter_bar.addWidget(self.inventory_pipeline_filter)

        self.inventory_format_filter = _track_facet_combo(
            "inventoryFormatFilter",
            "Format",
            [(label, ",".join(formats)) for label, formats in FORMAT_FILTERS],
        )
        self.inventory_format_filter.setToolTip("Show only the tracks of one file format.")
        filter_bar.addWidget(self.inventory_format_filter)
        self.inventory_quality_filter = _track_facet_combo(
            "inventoryQualityFilter",
            "Quality",
            (
                ("Quality", "any"),
                ("Lossless", "lossless"),
                ("Lossy", "lossy"),
                ("Unknown quality", "unknown"),
            ),
        )
        self.inventory_quality_filter.setToolTip("Filter by indexed audio quality.")
        self.inventory_genre_filter = _track_text_facet(
            "inventoryGenreFilter", "Genre", "Enter one exact genre. Case does not matter.", 76
        )
        self.inventory_genre_filter.setMaxLength(MAX_TEXT_LENGTH)
        self.inventory_year_filter = _track_text_facet(
            "inventoryYearFilter", "Year", "Enter one year, for example 1996.", 63
        )
        self.inventory_year_filter.setValidator(
            QIntValidator(FIRST_YEAR, LAST_YEAR, self.inventory_year_filter)
        )
        self.inventory_year_filter.setMaxLength(4)
        self.inventory_plex_filter = _track_facet_combo(
            "inventoryPlexFilter",
            "Plex",
            (
                ("Plex", "any"),
                ("Plex match", "matched"),
                ("Rated in Plex", "rated"),
                ("Played in Plex", "played"),
            ),
        )
        self.inventory_plex_filter.setToolTip(
            "Filter by BeatNeat's daily read of your Plex library: the files Plex lists, the "
            "tracks you rated, or the tracks anyone in your Plex Home played."
        )
        for facet in (
            self.inventory_quality_filter,
            self.inventory_genre_filter,
            self.inventory_year_filter,
            self.inventory_plex_filter,
        ):
            filter_bar.addWidget(facet)

        # 0.8.6: an Analytics drill-down is named in a chip with Clear (placed below).
        self.analytics_filter_chip = QFrame()
        self.analytics_filter_chip.setObjectName("libraryAnalyticsFilter")
        chip_column = QVBoxLayout(self.analytics_filter_chip)
        chip_column.setContentsMargins(12, 4, 4, 4)
        chip_column.setSpacing(4)
        chip_layout = QHBoxLayout()
        chip_layout.setSpacing(8)
        chip_column.addLayout(chip_layout)
        self.analytics_filter_label = QLabel()
        self.analytics_filter_label.setObjectName("libraryAnalyticsFilterLabel")
        self.analytics_filter_label.setWordWrap(True)
        chip_layout.addWidget(self.analytics_filter_label, 1)
        self.analytics_filter_clear = QPushButton("Clear")
        self.analytics_filter_clear.setObjectName("libraryAnalyticsFilterClear")
        self.analytics_filter_clear.setProperty("kind", "quiet")
        self.analytics_filter_clear.setAccessibleName("Clear the Analytics filter")
        self.analytics_filter_clear.setToolTip("Show every track again.")
        self.analytics_filter_clear.clicked.connect(self.analytics_filter_cleared)
        chip_layout.addWidget(self.analytics_filter_clear)
        # 0.8.61: each mark and filter of a drill-down in a chip of its own, removed one by one
        # (shown for two or more; Clear removes them all).
        self.analytics_chip_row = QWidget()
        self.analytics_chip_row.setObjectName("libraryAnalyticsChips")
        self.analytics_chip_row.setAccessibleName("Parts of the Analytics filter")
        self._analytics_chip_layout = WrappingRowLayout(self.analytics_chip_row)
        self._analytics_chip_layout.setContentsMargins(0, 0, 0, 0)
        self._analytics_chip_layout.setSpacing(8)
        self.analytics_chips: dict[str, QPushButton] = {}
        self.analytics_chip_row.hide()
        chip_column.addWidget(self.analytics_chip_row)
        self.analytics_filter_chip.hide()

        self.inventory_filter_count = QLabel()
        self.inventory_filter_count.setObjectName("inventoryFilterCount")
        self.inventory_filter_count.setAccessibleName("Filtered Library track count")
        filter_bar.addWidget(self.inventory_filter_count)

        self.background_queue_status = QLabel("No background tasks")
        self.background_queue_status.setObjectName("backgroundTaskQueueStatus")
        self.background_queue_status.setAccessibleName("Background task queue status")
        self.background_queue_status.setToolTip(
            "Shows the active and queued Process to approval and Full Auto Process batches."
        )
        self.background_queue_status.hide()
        filter_bar.addWidget(self.background_queue_status)

        self.clear_inventory_filters_button = QPushButton("Clear")
        self.clear_inventory_filters_button.setObjectName("clearInventoryFiltersButton")
        self.clear_inventory_filters_button.setAccessibleName("Clear Library filters")
        self.clear_inventory_filters_button.setProperty("kind", "quiet")
        self.clear_inventory_filters_button.setProperty(ICON_KEY_PROPERTY, NO_ACTION_ICON)
        filter_bar.addWidget(self.clear_inventory_filters_button)

        self.track_details_toggle = QPushButton("Details")
        self.track_details_toggle.setObjectName("libraryDetailsToggle")
        self.track_details_toggle.setCheckable(True)
        self.track_details_toggle.setAccessibleName("Show the track details")
        self.track_details_toggle.setToolTip(
            "Show the selected track's full path, technical facts and every stage it went through."
        )
        self.track_details_toggle.toggled.connect(self._show_track_details)
        filter_bar.addWidget(self.track_details_toggle)
        columns_button = QPushButton("Columns")
        columns_button.setObjectName("libraryColumnsButton")
        columns_button.setAccessibleName("Choose Library track columns")
        columns_button.clicked.connect(
            lambda: self.column_menu().exec(
                columns_button.mapToGlobal(QPoint(0, columns_button.height()))
            )
        )
        filter_bar.addWidget(columns_button)
        layout.addLayout(filter_bar)
        # 0.8.6: the Analytics drill-down's name, on its own row above the table.
        layout.addWidget(self.analytics_filter_chip)

        selection_bar = self._build_selection_bar(callbacks)

        self.inventory_table = inventory_table_factory()
        self.inventory_table.setObjectName("inventoryTable")
        self.inventory_table.setAccessibleName("Library tracks")
        self.inventory_table.setIconSize(QSize(28, 28))
        self.inventory_table.setModel(inventory_model)
        self.inventory_table.setSortingEnabled(True)
        self.inventory_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.inventory_table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.inventory_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.inventory_table.horizontalScrollBar().setSingleStep(12)
        self.inventory_table.setAlternatingRowColors(True)
        self.inventory_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.inventory_table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.inventory_table.verticalHeader().setVisible(False)
        self.inventory_header = inventory_header_factory(self.inventory_table)
        self.inventory_header.setObjectName("inventoryTableHeader")
        self.inventory_header.setToolTip(
            "Click a column title to sort; drag a boundary to resize. Right-click to choose "
            "the columns."
        )
        self.inventory_table.setHorizontalHeader(self.inventory_header)
        self.inventory_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.inventory_header.setStretchLastSection(False)
        self.inventory_header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.inventory_header.customContextMenuRequested.connect(self._show_column_menu)
        if inventory_model.columnCount() == len(INVENTORY_COLUMN_WIDTHS):
            for column, width in enumerate(fitted_column_widths(self.inventory_table.font())):
                self.inventory_table.setColumnWidth(column, width)
            self.arrange_track_columns()
        self.inventory_table.setItemDelegate(LibraryTrackTextDelegate(self.inventory_table))
        self.inventory_table.setItemDelegateForColumn(
            INVENTORY_STATE_COLUMN, LibraryTrackStateDelegate(self.inventory_table)
        )
        for column in (INVENTORY_SELECT_COLUMN, INVENTORY_COVER_COLUMN):
            self.inventory_table.setItemDelegateForColumn(
                column, LibraryTrackAdornmentDelegate(self.inventory_table)
            )
        self.inventory_table.setItemDelegateForColumn(
            INVENTORY_NEEDS_COLUMN, LibraryNeedsDelegate(self.inventory_table)
        )
        # The table's shortcuts reuse the existing Play and Edit tags actions.
        self.inventory_table.installEventFilter(self)
        self.inventory_table.setToolTip(
            "Click a track to select it. Shift-click another track to select the range. "
            "Space plays, Enter opens details, and F2 opens Edit tags."
        )
        self.full_auto_panel = FullAutoDecisionPanel(panel)
        layout.addWidget(self.full_auto_panel)

        self.table_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.table_splitter.setObjectName("libraryTableSplitter")
        self.table_splitter.setChildrenCollapsible(False)
        self.table_splitter.addWidget(self.inventory_table)
        self.track_details = TrackDetailsPanel(callbacks)
        self.track_details.hide()
        self.table_splitter.addWidget(self.track_details)
        self.table_splitter.setStretchFactor(0, 1)
        self.table_splitter.setStretchFactor(1, 0)
        layout.addWidget(self.table_splitter, 1)
        layout.addWidget(selection_bar)
        shortcuts = QLabel("/ Search  ·  Space Play  ·  Enter Details  ·  F2 Edit tags")
        shortcuts.setObjectName("libraryTrackShortcuts")
        shortcuts.setWordWrap(True)
        footer = QHBoxLayout()
        footer.addWidget(shortcuts, 1)
        self.inventory_paging_hint = QLabel()
        self.inventory_paging_hint.setObjectName("inventoryPagingHint")
        footer.addWidget(self.inventory_paging_hint)
        layout.addLayout(footer)

        self.integrity_status = QLabel(
            "Integrity audit · select up to 256 files for bounded read-only checks.", panel
        )
        self.integrity_status.setObjectName("audioIntegrityStatus")
        self.integrity_status.setAccessibleName("Audio integrity audit status")
        self.integrity_status.setWordWrap(True)
        self.integrity_status.hide()
        layout.addWidget(self.integrity_status)

        self.identification_activity_bar = QFrame()
        self.identification_activity_bar.setObjectName("identificationActivityBar")
        self.identification_activity_bar.setAccessibleName("Identification activity controls")
        activity_layout = QHBoxLayout(self.identification_activity_bar)
        activity_layout.setContentsMargins(12, 8, 12, 8)
        activity_layout.setSpacing(8)
        self.identification_activity_status = QLabel("Identification is idle.")
        self.identification_activity_status.setObjectName("identificationActivityStatus")
        self.identification_activity_status.setAccessibleName("Identification activity status")
        self.identification_activity_status.setMinimumWidth(0)
        activity_layout.addWidget(self.identification_activity_status, 1)
        activity_layout.addWidget(
            DocumentationLinkButton(
                "deep-research", lambda section: self.documentation_requested.emit(section)
            )
        )

        self.pause_identification_button = QPushButton("Pause")
        self.pause_identification_button.setObjectName("pauseIdentificationButton")
        self.pause_identification_button.setAccessibleName("Pause identification")
        self.pause_identification_button.setToolTip(
            "Pause after the current file: completed results stay saved and Continue does the "
            "rest. An active provider request finishes first."
        )
        self.pause_identification_button.clicked.connect(callbacks.toggle_identification_pause)
        activity_layout.addWidget(self.pause_identification_button)

        self.resume_identification_button = QPushButton("Continue")
        self.resume_identification_button.setObjectName("resumeIdentificationButton")
        self.resume_identification_button.setAccessibleName(
            "Continue with the files that did not finish"
        )
        self.resume_identification_button.setToolTip(
            "Continue only the files that did not finish in the prior identification activity."
        )
        self.resume_identification_button.clicked.connect(callbacks.resume_identification)
        activity_layout.addWidget(self.resume_identification_button)

        # 0.8.61: Cancel (it asks first) ends after the current file and forgets the files
        # left, so the next research starts over; completed results stay saved. It replaces
        # Stop (now Pause's) and "Cancel now".
        self.cancel_identification_button = QPushButton("Cancel…")
        self.cancel_identification_button.setObjectName("cancelIdentificationButton")
        self.cancel_identification_button.setAccessibleName("Cancel: research")
        self.cancel_identification_button.setToolTip(
            "End after the current file and forget the files left, so the next research starts "
            "over. Results already completed stay saved. It asks first."
        )
        self.cancel_identification_button.clicked.connect(callbacks.cancel_identification)
        activity_layout.addWidget(self.cancel_identification_button)
        self.identification_activity_bar.hide()
        layout.addWidget(self.identification_activity_bar)

        # Parented (hidden, in no layout): deleted with the panel, never by Python's collector.
        self.export_status = QLabel("", panel)
        self.export_status.setObjectName("libraryExportStatus")
        self.export_status.setAccessibleName("Library export status")
        self.export_status.hide()
        return panel

    def _build_selection_bar(self, callbacks: LibraryCallbacks) -> QFrame:
        """The actions for the selected tracks: a few buttons, More, and the Recycle Bin."""

        bar = QFrame()
        bar.setObjectName("librarySelectionBar")
        bar.setAccessibleName("Actions for the selected tracks")
        bar.setProperty("hasSelection", False)
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 8, 8, 8)
        row.setSpacing(8)
        self.selection_bar = bar
        self.selection_count_label = QLabel("No tracks selected")
        self.selection_count_label.setObjectName("librarySelectionCount")
        self.selection_count_label.setMinimumWidth(0)
        row.addWidget(self.selection_count_label)

        def button(
            text: str, name: str, accessible: str, tooltip: str, slot: Callable[[], None]
        ) -> QPushButton:
            created = QPushButton(text)
            created.setObjectName(name)
            created.setAccessibleName(accessible)
            created.setToolTip(tooltip)
            created.clicked.connect(slot)
            return created

        self.identify_button = button(
            "Identify",
            "identifySelectedButton",
            "Identify selected files",
            "Unavailable until fingerprints exist and an online provider is enabled and "
            "configured.",
            callbacks.identify_selected,
        )
        self.identify_button.setProperty("kind", "primary")
        self.identify_button.setEnabled(False)
        # Research is an action of the Library: the existing research flow for the selection.
        self.research_button = button(
            "Research album",
            "researchSelectedButton",
            "Research the album of the selected tracks",
            "Research the selected tracks and their album; the ranked album and cover "
            "evidence waits in Review. Nothing is written.",
            callbacks.research_selected,
        )
        self.research_button.setEnabled(False)
        self.tag_editor_button = button(
            "Edit tags…",
            "editLibraryTagsButton",
            "Edit tags of selected tracks",
            "Preview exact tag changes on one or several selected tracks.",
            callbacks.open_tag_editor,
        )
        self.tag_editor_button.setEnabled(False)
        # 0.7.47: the built-in player (one track at a time; library.play uses the same engine).
        self.play_button = button(
            "Play",
            "playSelectedTrackButton",
            "Play the selected track",
            "Play the one selected track in BeatNeat's built-in player. Double-click a row "
            "to open it in the registered Windows player instead.",
            callbacks.play_selected,
        )
        self.play_button.setEnabled(False)
        self.stop_playback_button = button(
            "Stop",
            "stopPlaybackButton",
            "Stop playback",
            "Stop the built-in player.",
            callbacks.stop_playback,
        )
        self.stop_playback_button.setEnabled(False)
        self.stop_playback_button.setVisible(False)
        self.stop_playback_button.installEventFilter(self)
        self.show_in_review_button = button(
            "Show in Review",
            "showInReviewButton",
            "Show the selected tracks in Review",
            "Open Review with the selected tracks' proposals selected.",
            callbacks.show_in_review,
        )
        self.show_in_review_button.setEnabled(False)

        self.selection_actions = SelectionActionBar(
            object_name="librarySelectionActions",
            accessible_name="Actions for the selected tracks",
        )
        for widget in (
            self.identify_button,
            self.research_button,
            self.tag_editor_button,
            self.play_button,
            self.stop_playback_button,
            self.show_in_review_button,
        ):
            self.selection_actions.addWidget(widget)
        self._build_more_actions(callbacks)
        row.addWidget(self.selection_actions, 1)

        self.delete_button = button(
            "Remove from Library…",
            "deleteLibraryFilesButton",
            "Preview a recoverable removal of the selected files",
            "Preview the selected files and their recovery destinations before confirming.",
            callbacks.delete_selected,
        )
        self.delete_button.setProperty("kind", "remove")
        self.delete_button.setEnabled(False)
        row.addWidget(self.delete_button)
        self.clear_selection_button = button(
            "Clear",
            "librarySelectionClear",
            "Clear the selection",
            "Clear the track selection.",
            self._clear_selection,
        )
        self.clear_selection_button.setProperty("kind", "quiet")
        self.clear_selection_button.setEnabled(False)
        row.addWidget(self.clear_selection_button)
        return bar

    def _build_more_actions(self, callbacks: LibraryCallbacks) -> None:
        """Every other Library action, listed under More in groups; each is a real button."""

        def button(
            text: str, name: str, accessible: str, tooltip: str, slot: Callable[[], None]
        ) -> QPushButton:
            created = QPushButton(text)
            created.setObjectName(name)
            created.setAccessibleName(accessible)
            created.setToolTip(tooltip)
            created.clicked.connect(slot)
            return created

        self.fingerprint_button = button(
            "Fingerprint",
            "fingerprintSelectedButton",
            "Fingerprint selected files",
            "Compute the fingerprints of the selected tracks on this PC.",
            callbacks.fingerprint_selected,
        )
        self.fingerprint_button.setEnabled(False)
        self.deep_research_button = button(
            "Deep research",
            "deepResearchSelectedButton",
            "Deep research selected unresolved files",
            "Use filenames, current tags, MusicBrainz recording search, known-version labels, "
            "and duration matching for the selected unresolved tracks. Nothing is written.",
            callbacks.deep_research_selected,
        )
        self.deep_research_button.setEnabled(False)
        # As before 0.8.10: Deep research runs from the Research results, not from Library; the
        # button is kept (the window reads it) but belongs to no layout and to no widget. The
        # window holds it, so its deletion parents it first (MainWindow._adopt_parentless_objects)
        # and Qt deletes it with the window, never Python's collector.
        self.deep_research_button.hide()
        self.process_all_button = button(
            "Process to approval",
            "processLibraryButton",
            "Process selected tracks to Review approval",
            "Audit, fingerprint, identify, research, and conditionally deepen research for the "
            "exact selected tracks. MP3 files are not changed.",
            callbacks.process_all,
        )
        self.full_auto_button = button(
            "Full Auto Process",
            "fullAutoProcessButton",
            "Fully process selected tracks and change files",
            "Disabled by default. Enable Full Auto Process in Settings > Automation > Full Auto "
            "to let BeatNeat select artwork, approve proposals, and apply verified file "
            "changes.",
            callbacks.full_auto,
        )
        self.full_auto_button.setProperty("writeAction", True)
        self.full_auto_button.setEnabled(False)
        self.approve_all_button = button(
            "Approve All Proposals",
            "approveAllProposalsButton",
            "Approve every current Review proposal",
            "Record approval for every current proposal. This does not write MP3 files.",
            callbacks.approve_all,
        )
        self.approve_all_button.setEnabled(False)
        self.approve_all_button.hide()

        self.audit_button = button(
            "Check audio integrity",
            "auditSelectedButton",
            "Audit selected audio integrity",
            "Read bounded file regions and parser facts for up to 256 selected files; media "
            "bytes are never changed or uploaded.",
            callbacks.audit_selected,
        )
        self.audit_button.setEnabled(False)
        # 0.7.11: trim a truncated final MPEG frame (integrity "fail") on the selected files.
        self.repair_frames_button = button(
            "Repair truncated frames…",
            "repairTruncatedFramesButton",
            "Repair truncated final MP3 frames",
            "Trim the incomplete last MP3 frame (at most ~26 ms that cannot be decoded) of the "
            "selected files whose integrity audit reports it. Every complete frame and the tags "
            "stay byte-for-byte; Undo follows the Safety backup setting.",
            callbacks.repair_truncated_frames,
        )
        self.repair_frames_button.setProperty("writeAction", True)
        self.repair_frames_button.setEnabled(False)
        # 0.8.x (part D): the lossless audio repairs of the selected files.
        self.repair_duration_header_button = button(
            "Repair duration header…",
            "repairDurationHeaderButton",
            "Repair the length header of the selected MP3 files",
            "Give each selected MP3 whose header shows players a wrong playing time a correct "
            "header. Every audio frame stays byte for byte and the decoded audio is checked to "
            "be identical; the original goes to managed recovery and Undo is in Activity.",
            callbacks.repair_duration_headers,
        )
        self.repair_duration_header_button.setProperty("writeAction", True)
        self.repair_duration_header_button.setEnabled(False)
        self.repair_flac_button = button(
            "Repair FLAC…",
            "repairFlacButton",
            "Repair the selected FLAC files whose frames don't verify",
            "A forgotten padding block between the tags and the audio is joined to the tags "
            "(nothing re-encoded); anything else is encoded again with the same sample rate, bit "
            "depth and channels. The preview says how many samples, if any, the decoder already "
            "drops. Never automatic; Undo is in Activity.",
            callbacks.repair_flacs,
        )
        self.repair_flac_button.setProperty("writeAction", True)
        self.repair_flac_button.setEnabled(False)
        # 0.8.64: the MP4 container repair, on its Tools page (the one Tools > Audio files opens).
        self.repair_mp4_container_button = button(
            "Repair MP4 containers…",
            "repairMp4ContainersButton",
            "Repair the container size of the selected M4A and MP4 files",
            "Open Repair MP4 containers in Tools for the selected files: an M4A whose container "
            "size still counts a video track a downloader removed gets the right size. Every "
            "audio sample, tag and cover stays; preview first, Undo in Activity.",
            callbacks.open_mp4_container_repair,
        )
        self.repair_mp4_container_button.setProperty("writeAction", True)
        self.repair_mp4_container_button.setEnabled(False)
        self.replace_from_backup_button = button(
            "Take audio from a backup copy…",
            "replaceFromBackupButton",
            "Take the selected files' audio from cleaner mirror copies",
            "Look for each selected file in the mirror folders (Settings > Tags and names > "
            "Genres > Genre repair: mirror folders); when a copy is the same recording and "
            "decodes with fewer errors, the file gets that copy's audio and keeps its own tags "
            "and cover. Never automatic; Undo is in Activity.",
            callbacks.replace_from_backup,
        )
        # The generic repair icon, not the "back" arrow its words would pick.
        self.replace_from_backup_button.setProperty("actionIcon", "action")
        self.replace_from_backup_button.setProperty("writeAction", True)
        self.replace_from_backup_button.setEnabled(False)
        # Format conversion also accepts a folder or filtered Library scope.
        self.convert_lossless_button = button(
            "Format conversion…",
            "convertLosslessButton",
            "Choose an audio format and preview a verified conversion",
            "Convert the selected tracks, a folder or the filtered Library to another audio "
            "format, with a preview first (WAV and SHN to FLAC is one of its presets). A FLAC "
            "from a lossless source is kept only after its decoded audio is proven identical to "
            "the original's; originals move to the recovery folder when Settings > Audio and "
            "formats > Formats and conversion > Converted originals says so. Pause, Continue and "
            "Cancel work as for every long job, and Undo is available.",
            callbacks.convert_lossless,
        )
        self.convert_lossless_button.setProperty("writeAction", True)
        self.audio_leveling_button = button(
            "Audio leveling…",
            "audioLevelingButton",
            "Open Audio leveling for the selected tracks",
            "Measure playback loudness, then preview the leveling changes.",
            callbacks.open_audio_leveling,
        )
        self.tempo_key_button = button(
            "BPM and key…",
            "tempoKeyButton",
            "Open BPM and key for the selected tracks",
            "Measure tempo and opening key, then preview suggested tags.",
            callbacks.open_tempo_key,
        )
        self.lyrics_button = button(
            "Lyrics…",
            "libraryLyricsButton",
            "Look up missing lyrics for an album or the Library",
            "Review lyrics in batches before writing empty tags or creating synced lyrics files.",
            callbacks.open_lyrics,
        )
        # 0.7.71 (part C): a reviewed cover for the selected track, no Review candidate needed.
        self.cover_only_button = button(
            "Write a cover…",
            "coverOnlyButton",
            "Write a reviewed cover to the selected track without changing its tags",
            "Review and write front covers for selected tracks without "
            "a Review candidate: an image file, an image URL with its SHA-256, a reviewed-cover "
            "store pin or a discovered image. Preview, confirm, write; Undo is available.",
            callbacks.open_cover_only,
        )
        self.cover_only_button.setProperty("writeAction", True)
        self.cover_only_button.setEnabled(False)

        self.sync_plex_button = button(
            "Sync with Plex",
            "syncPlexButton",
            "Synchronize selected tracks with Plex",
            "Compare and directly synchronize the exact selected tracks without relying on "
            "Plex Prefer local metadata.",
            callbacks.sync_plex,
        )
        self.sync_plex_button.setEnabled(False)
        self.sync_plex_folder_button = button(
            "Sync Plex folder",
            "syncPlexFolderButton",
            "Synchronize selected saved library folders with Plex",
            "Synchronize every current track under the selected library folder. Plex scans "
            "each root once, updates path-stable tracks in parallel, and verifies the result.",
            callbacks.sync_plex_folder,
        )
        self.sync_plex_folder_button.setEnabled(False)
        self.plex_setup_button = button(
            "Plex setup",
            "openPlexSetupButton",
            "Open Plex integration setup",
            "Complete and test Plex setup before synchronization is enabled.",
            callbacks.open_plex_setup,
        )
        self.plex_setup_button.setProperty("tone", "accent")
        self.plex_setup_button.hide()
        # 0.7.62: Plex artist items whose title or tracks disagree with the tags.
        self.plex_artists_button = button(
            "Plex artist items…",
            "plexArtistsButton",
            "Audit and repair Plex artist items that disagree with their tracks' tags",
            "Find Plex artist items whose title is another spelling of their artist, that hold "
            "another act's tracks or several acts, and preview and confirm the repair in Plex. "
            "Undo puts titles and matches back.",
            callbacks.open_plex_artists,
        )
        # 0.7.44: Plex albums listed more than once under one artist.
        self.album_duplicates_button = button(
            "Duplicate albums in Plex…",
            "duplicateAlbumsButton",
            "Audit and merge duplicate Plex albums",
            "Find Plex artists that list the same album more than once, review each group's "
            "cause and proposal, and preview and confirm merging the duplicates into one album "
            "in Plex.",
            callbacks.open_album_duplicates,
        )
        # 0.7.43: folder images Plex shows as the poster of every album in a mixed folder.
        self.folder_art_button = button(
            "Folder artwork",
            "folderArtworkButton",
            "Audit and quarantine folder artwork",
            "Find Folder.jpg and Windows Media Player AlbumArt images that Plex shows as the "
            "poster of every album in a mixed-album folder; preview their quarantine (Undo "
            "available) and repair the Plex posters.",
            callbacks.open_folder_art,
        )

        # 0.7.46: one exact spelling per artist; run it before Duplicate albums.
        self.artist_names_button = button(
            "Artist name spellings…",
            "artistNamesButton",
            "Audit and unify artist spellings",
            "Find artists spelled more than one way, choose each one's canonical spelling, and "
            "preview and confirm writing it to the tags, renaming the files and syncing Plex.",
            callbacks.open_artist_names,
        )
        # 0.7.50: the MusicBrainz release identifiers of the files the tool wrote.
        self.release_ids_button = button(
            "Release IDs…",
            "releaseIdsButton",
            "Audit and repair MusicBrainz release ids",
            "Find files BeatNeat wrote whose MusicBrainz release identifiers still name "
            "another album, and preview and confirm writing the chosen release's identifiers.",
            callbacks.open_release_ids,
        )
        # 0.7.55: credits earlier writes of the tool dropped or joined.
        self.credits_button = button(
            "Credits…",
            "creditsButton",
            "Audit and repair credits earlier writes changed",
            "Find files BeatNeat wrote whose credits an earlier write dropped or joined, and "
            "preview and confirm writing them back exactly.",
            callbacks.open_credits,
        )
        # 0.7.57: ID3v1 comments earlier writes of the tool copied into the ID3v2 tag.
        self.comment_frames_button = button(
            "Comment frames…",
            "commentFramesButton",
            "Audit and remove ID3v1 comments earlier writes copied into the tag",
            "Find files BeatNeat wrote that hold a copied ID3v1 comment, and preview and "
            "confirm removing exactly those frames.",
            callbacks.open_comment_frames,
        )
        self.duplicate_copies_button = button(
            "Open Duplicates",
            "duplicateCopiesButton",
            "Audit duplicate copies of one recording and remove the other copies",
            "Open Duplicates to compare copies, preview a removal pattern or review past removals.",
            callbacks.open_duplicate_copies,
        )

        self.export_button = button(
            "Export…",
            "exportLibraryButton",
            "Export Library report or playlist",
            "Export a CSV/JSON report or M3U8 playlist with an explicit path-privacy choice.",
            callbacks.export_library,
        )
        self.import_tags_button = button(
            "Import tags from CSV…",
            "libraryImportTagsButton",
            "Import tags from a spreadsheet",
            "Match exact Library paths or track IDs and review the tag changes before writing.",
            callbacks.import_tags,
        )
        # 0.8.x (unreleased; part C): AAC and other audio under an .mp3 name, renamed.
        self.content_mismatch_button = button(
            "Files named as another format…",
            "contentMismatchButton",
            "Rename AAC and other audio stored under an .mp3 name",
            "Find files whose content is another format than their extension, and preview and "
            "confirm renaming each to its content's extension in the same folder (Undo "
            "available).",
            callbacks.open_content_mismatch,
        )
        self.integrity_help_button = button(
            "About integrity checks",
            "libraryIntegrityHelpButton",
            "Open the integrity check guide",
            "Why scanning and the integrity check are separate.",
            lambda: self.documentation_requested.emit("audio-integrity"),
        )

        bar = self.selection_actions
        bar.add_group(
            "Find and identify",
            (
                self.fingerprint_button,
                self.process_all_button,
                self.full_auto_button,
                self.approve_all_button,
            ),
        )
        bar.add_group(
            "Check and repair files",
            (
                self.audit_button,
                self.repair_frames_button,
                self.repair_duration_header_button,
                self.repair_flac_button,
                self.repair_mp4_container_button,
                self.replace_from_backup_button,
                self.convert_lossless_button,
                self.audio_leveling_button,
                self.tempo_key_button,
                self.lyrics_button,
                self.content_mismatch_button,
                self.cover_only_button,
                self.integrity_help_button,
            ),
        )
        bar.add_group(
            "Plex",
            (
                self.sync_plex_button,
                self.sync_plex_folder_button,
                self.plex_setup_button,
                self.plex_artists_button,
                self.album_duplicates_button,
                self.folder_art_button,
            ),
        )
        bar.add_group(
            "Tags and names",
            (
                self.artist_names_button,
                self.release_ids_button,
                self.credits_button,
                self.comment_frames_button,
                self.duplicate_copies_button,
            ),
        )
        bar.add_group("Library", (self.export_button, self.import_tags_button))

    # -- the table's columns ----------------------------------------------------------------------

    def arrange_track_columns(self) -> None:
        """Put the track columns first and leave additional columns in the Columns menu."""

        header = self.inventory_header
        for visual, logical in enumerate(TRACK_COLUMN_ORDER):
            header.moveSection(header.visualIndex(logical), visual)
        for logical in (*range(DETAIL_COLUMN_COUNT), INVENTORY_FOLDER_COLUMN):
            header.hideSection(logical)
        if isinstance(header, CheckableHeaderView):
            header.set_checkbox_section(INVENTORY_SELECT_COLUMN)

    def column_menu(self) -> QMenu:
        """Every column with a check mark: the Library's columns and the detail columns."""

        model = self.inventory_table.model()
        header = self.inventory_header
        menu = QMenu(self)
        menu.setObjectName("libraryColumnMenu")
        for position, logical in enumerate((*TRACK_COLUMN_ORDER, *range(DETAIL_COLUMN_COUNT))):
            if position == len(TRACK_COLUMNS):
                menu.addSection("Details")
            title = model.headerData(logical, Qt.Orientation.Horizontal) if model else None
            action = menu.addAction(str(title or logical))
            action.setObjectName(f"libraryColumnAction{logical}")
            action.setCheckable(True)
            action.setChecked(not header.isSectionHidden(logical))
            action.setEnabled(logical not in (INVENTORY_SELECT_COLUMN, INVENTORY_TITLE_COLUMN))
            action.toggled.connect(
                lambda shown, section=logical: header.setSectionHidden(section, not shown)
            )
        # 0.8.15: give every column the user resized back to the fit (ui/table_fit.py).
        menu.addSeparator()
        add_fit_action(menu, self.inventory_table)
        action = menu.addAction("Index custom tags", self._callbacks.index_custom_tags)
        action.setObjectName("indexCustomTagsAction")
        return menu

    def _show_column_menu(self, position: QPoint) -> None:
        self.column_menu().exec(self.inventory_header.mapToGlobal(position))

    # -- the selection and the details ------------------------------------------------------------

    def _clear_selection(self) -> None:
        self.inventory_table.clearSelection()
        self.selection_cleared.emit()

    def set_selection_count(self, count: int) -> None:
        self.selection_count_label.setText(
            "No tracks selected" if count == 0 else f"{count:,} selected"
        )
        self.selection_bar.setProperty("hasSelection", count > 0)
        self.clear_selection_button.setEnabled(count > 0)
        style = self.selection_bar.style()
        if style is not None:
            style.unpolish(self.selection_bar)
            style.polish(self.selection_bar)

    def _show_track_details(self, shown: bool) -> None:
        self.track_details.setVisible(shown)
        self.track_details_toggle.setAccessibleName(
            "Hide the track details" if shown else "Show the track details"
        )
        if shown:
            width = max(self.table_splitter.width(), 900)
            details_width = min(320, max(244, round(width * 0.27)))
            self.table_splitter.setSizes((width - details_width, details_width))
        self.track_details_toggled.emit(shown)

    def set_track_details(self, fields: Sequence[tuple[str, str, str]]) -> None:
        self.track_details.show_fields(fields)

    def set_analytics_filter(self, label: str | None, *, source: str = "Analytics") -> None:
        """Show (or hide, for None) the Analytics drill-down the Library lists; the Albums view's
        Show tracks names its albums the same way (``source="Albums"``)."""

        # 0.8.61: a new name starts without the parts' chips and the level note (an Analytics
        # drill-down sets them after it).
        self.set_analytics_chips([])
        self.analytics_filter_chip.setAccessibleDescription("")
        if label is None:
            self.analytics_filter_chip.hide()
            self.analytics_filter_label.clear()
            return
        text = f"From {source}: {label}"
        self.analytics_filter_label.setText(text)
        self.analytics_filter_label.setToolTip(text)
        self.analytics_filter_chip.setAccessibleName(text)
        self.analytics_filter_chip.show()

    def set_analytics_chips(self, chips: Sequence[tuple[str, str, str]]) -> None:
        """0.8.61: the drill-down's removable parts, ``(key, text, what removing it does)``;
        none hides the row. A chip's click (or Space, Enter or Delete on it) removes its part."""

        while (item := self._analytics_chip_layout.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None:
                # Deleted once the event that removed it returns (a chip's own click often
                # does): it keeps its parent until then, so Qt, not Python, deletes it.
                widget.hide()
                widget.deleteLater()
        self.analytics_chips = {}
        for key, text, action in chips:
            chip = _RemovableChip(text, action)
            chip.setObjectName("libraryAnalyticsChip")
            chip.clicked.connect(
                lambda _checked=False, value=key: self.analytics_chip_removed.emit(value)
            )
            self._analytics_chip_layout.addWidget(chip)
            self.analytics_chips[key] = chip
        self.analytics_chip_row.setVisible(bool(chips))

    def set_analytics_level_note(self, note: str | None) -> None:
        """0.8.61: an album or artist chart's drill-down says so in the chip's tooltip."""

        label = self.analytics_filter_label.text()
        self.analytics_filter_label.setToolTip(f"{label}\n{note}" if note else label)
        self.analytics_filter_chip.setAccessibleDescription(note or "")

    def set_identification_activity(
        self,
        status: str,
        *,
        active: bool,
        paused: bool = False,
        resumable: bool = False,
    ) -> None:
        """Render one compact, truthful long-running identification control strip."""

        self.identification_activity_status.setText(status)
        self.identification_activity_bar.setVisible(active or resumable)
        self.pause_identification_button.setEnabled(active)
        self.pause_identification_button.setText("Continue" if paused else "Pause")
        self.pause_identification_button.setAccessibleName(
            "Continue identification" if paused else "Pause identification"
        )
        self.cancel_identification_button.setEnabled(active or resumable)
        self.resume_identification_button.setEnabled(resumable and not active)
