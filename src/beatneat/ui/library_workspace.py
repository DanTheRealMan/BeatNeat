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
from html import escape
from math import ceil
from pathlib import Path
from typing import Final

import shiboken6
from PySide6.QtCore import (
    QAbstractItemModel,
    QEvent,
    QItemSelection,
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
    QStyleOptionHeader,
    QStyleOptionViewItem,
    QStylePainter,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.analytics import FIRST_YEAR, LAST_YEAR, MAX_TEXT_LENGTH
from beatneat.domain.library import LibraryNeed, LibraryTrackView, LibraryTrackViewCounts
from beatneat.domain.scope import ScanRoot
from beatneat.messages import Message, display_number, inline_field, viewing_draft
from beatneat.ui import messages_albums
from beatneat.ui import messages_library as selection_words
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker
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
from beatneat.ui.library_labels import badge_word, source_label
from beatneat.ui.library_selection_details import SelectionDetails
from beatneat.ui.pane_scroll import PaneScroll
from beatneat.ui.pipeline_ribbon import PipelineCounts as PipelineCounts
from beatneat.ui.pipeline_ribbon import PipelineRibbon as PipelineRibbon
from beatneat.ui.pipeline_ribbon import PipelineStageCard as PipelineStageCard
from beatneat.ui.pipeline_ribbon import next_pipeline_action as next_pipeline_action
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.segment_width import keep_room_for_checked_words
from beatneat.ui.table_fit import TableFit, add_fit_action, fitter_for, show_column
from beatneat.ui.table_paint import TextItemDelegate, TextTableModel
from beatneat.ui.table_widgets import (
    CheckableHeaderView,
    RowHelp,
    ScopeCheckableHeaderView,
    ScopeSelectionCheckBoxTableView,
    SelectionCheckBoxTableView,
)
from beatneat.ui.widget_paint import widget_painter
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
    # 0.7.57: Copied comments (ID3v1 comments earlier writes copied into ID3v2).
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
    open_release_fill: Callable[[], None] = lambda: None
    open_local_lyrics: Callable[[], None] = lambda: None
    open_tag_editor: Callable[[], None] = lambda: None
    # 0.9.8: albums that no database knows.
    open_track_list: Callable[[], None] = lambda: None
    open_album_details: Callable[[], None] = lambda: None
    why_split: Callable[[], None] = lambda: None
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
TRACK_COLUMN_MESSAGES: Final = (
    words.LIBRARY_TITLE,
    words.LIBRARY_ARTIST,
    words.LIBRARY_ALBUM,
    words.LIBRARY_YEAR,
    words.LIBRARY_LENGTH,
    words.LIBRARY_QUALITY,
    words.LIBRARY_STATE,
    words.LIBRARY_FOLDER,
    words.LIBRARY_SELECT,
    words.LIBRARY_COVER,
    words.LIBRARY_NEEDS,
)
TRACK_COLUMNS: Final = tuple(message.text for message in TRACK_COLUMN_MESSAGES)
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
EMPTY_DETAILS_WIDTH: Final = 188
# Room for a title, an artist and an album beside the details.
TRACK_LIST_WIDTH: Final = 360
DETAIL_COLUMN_WIDTHS: Final = (220, 340, 100, 112, 108, 112, 120, 92, 96, 92, 150)
TRACK_COLUMN_WIDTHS: Final = (230, 170, 200, 64, 76, 124, 128, 220, 56, 56, 142)
INVENTORY_COLUMN_WIDTHS: Final = DETAIL_COLUMN_WIDTHS + TRACK_COLUMN_WIDTHS
LIBRARY_NEED_NAMES: Final[dict[LibraryNeed, Message]] = {
    "no_cover": words.LIBRARY_NO_COVER,
    "no_genre": words.LIBRARY_NO_GENRE,
    "no_title": words.LIBRARY_NO_TITLE,
    "damaged": words.LIBRARY_DAMAGED,
    "similar_audio": words.LIBRARY_SIMILAR_AUDIO,
    "incomplete_album": words.LIBRARY_ALBUM_GAPS,
}
LIBRARY_OUTSIDE_CHANGE_LABEL: Final = words.LIBRARY_OUTSIDE.text
LIBRARY_NEEDS_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 197
_NEEDS_MARGIN: Final = 4
_NEEDS_GAP: Final = 4
_NEEDS_CHIP_PADDING: Final = 12
LIBRARY_NEED_HELP: Final[dict[str, Message]] = {
    "no_cover": words.LIBRARY_NO_COVER_TIP,
    "no_genre": words.LIBRARY_NO_GENRE_TIP,
    "no_title": words.LIBRARY_NO_TITLE_TIP,
    "damaged": words.LIBRARY_DAMAGED_TIP,
    "similar_audio": words.LIBRARY_SIMILAR_AUDIO_TIP,
    "incomplete_album": words.LIBRARY_ALBUM_GAPS_TIP,
    "outside": words.LIBRARY_OUTSIDE_TIP,
}


def _paint_track_surface(painter: QPainter, option: QStyleOptionViewItem) -> bool:
    selected = bool(option.state & QStyle.StateFlag.State_Selected)
    if selected:
        painter.fillRect(option.rect, option.palette.brush(QPalette.ColorRole.Highlight))
    elif option.features & QStyleOptionViewItem.ViewItemFeature.Alternate:
        painter.fillRect(option.rect, option.palette.brush(QPalette.ColorRole.AlternateBase))
    return selected


def _semibold(font: QFont) -> QFont:
    result = QFont(font)
    result.setWeight(QFont.Weight.DemiBold)
    return result


class TrackHeader(CheckableHeaderView):
    """Use the same heading weight throughout, with the direction in the accent color."""

    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        if (
            logical_index in (self.checkbox_section, INVENTORY_COVER_COLUMN)
            or not self.isSortIndicatorShown()
            or logical_index != self.sortIndicatorSection()
        ):
            super().paintSection(painter, rect, logical_index)
            return
        option = QStyleOptionHeader()
        self.initStyleOption(option)
        self.initStyleOptionForIndex(option, logical_index)
        option.rect = rect
        option.sortIndicator = QStyleOptionHeader.SortIndicator.None_
        text = option.text
        option.text = ""
        painter.save()
        self.style().drawControl(QStyle.ControlElement.CE_Header, option, painter, self)
        painter.setFont(_semibold(self.font()))
        painter.setPen(self.palette().text().color())
        inner = rect.adjusted(5, 0, -18, 0)
        painter.drawText(
            inner,
            Qt.AlignmentFlag.AlignCenter,
            painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, inner.width()),
        )
        painter.setPen(self.palette().highlight().color())
        up = self.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
        x, y = rect.right() - 11, rect.center().y()
        dy = 1 if up else -1
        painter.drawLine(x, y - 4 * dy, x, y + 4 * dy)
        painter.drawLine(x - 3, y - dy, x, y - 4 * dy)
        painter.drawLine(x + 3, y - dy, x, y - 4 * dy)
        painter.restore()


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
            emphasize = getattr(model, "emphasized", None)
            font = _semibold(option.font) if emphasize and emphasize(column) else option.font
            mode = option.textElideMode
            width = rect.width()
            key = (text, font.key(), mode, width, painter.device().logicalDpiY())
            fitted = self._elided.get(key)
            if fitted is None:
                fitted = QFontMetrics(font).elidedText(text.replace("\n", "\u2028"), mode, width)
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
        rect = option.rect.adjusted(5, 0, -4, 0)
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
            edge = min(24, option.rect.width() - 2, option.rect.height() - 2)
            if edge < 1:
                return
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
        self.setProperty("filterChip", True)
        self.setProperty("actionIcon", "none")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(24)
        self.setAccessibleName(words.LIBRARY_REMOVE_CHIP(text=text))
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

        self.currentIndexChanged.connect(lambda _index: self.updateGeometry())

    def _option(self) -> QStyleOptionComboBox:
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        if self.currentIndex() == 0:
            option.currentText = self._label
        return option

    def sizeHint(self) -> QSize:
        """As wide as the words it shows (0.9.10: a chosen state was cut after five letters)."""

        hint = super().sizeHint()
        option = self._option()
        words_size = QSize(self.fontMetrics().horizontalAdvance(option.currentText) + 4, 0)
        wanted = self.style().sizeFromContents(
            QStyle.ContentsType.CT_ComboBox, option, words_size, self
        )
        return QSize(wanted.width() + 12, hint.height())

    def minimumSizeHint(self) -> QSize:
        hint = self.sizeHint()
        return QSize(hint.width() - 12, hint.height())

    def paintEvent(self, _event: QPaintEvent) -> None:
        option = self._option()
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)


def _track_facet_combo(name: str, label: str, options: Sequence[tuple[str, str]]) -> QComboBox:
    combo = LibraryFacetCombo(label)
    combo.setObjectName(name)
    combo.setAccessibleName(words.LIBRARY_FILTER_BY(label=inline_field(label)))
    combo.setProperty("libraryFacet", True)
    combo.setMinimumContentsLength(max(5, len(label)))
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    for text, value in options:
        combo.addItem(text, value)
    return combo


def _track_text_facet(name: str, label: str, tooltip: str, width: int) -> QLineEdit:
    edit = QLineEdit()
    edit.setObjectName(name)
    edit.setAccessibleName(words.LIBRARY_FILTER_BY(label=inline_field(label)))
    edit.setProperty("libraryFacet", True)
    edit.setPlaceholderText(label)
    edit.setToolTip(tooltip)
    text_width = edit.fontMetrics().horizontalAdvance(label)
    edit.setMinimumWidth(text_width + 24)
    edit.setMaximumWidth(max(width, text_width + 24))
    enable_search_clear(edit, button=False)
    return edit


class RowChecks:
    """Edit a selection using the boxes on tracks and album tiles."""

    def __init__(self) -> None:
        self.changing = False
        self.anchor = QPersistentModelIndex()

    def toggle(
        self, selection: QItemSelectionModel, index: QModelIndex, modifiers: Qt.KeyboardModifier
    ) -> None:
        """Apply the clicked box's new state to one row or an inclusive Shift range."""
        flags = QItemSelectionModel.SelectionFlag
        action = flags.Deselect if selection.isSelected(index) else flags.Select
        if not (modifiers & Qt.KeyboardModifier.ShiftModifier and self.anchor.isValid()):
            self.anchor = QPersistentModelIndex(index)
        first, last = sorted((self.anchor.row(), index.row()))
        rows = QItemSelection(index.siblingAtRow(first), index.siblingAtRow(last))
        selection.setCurrentIndex(index, flags.NoUpdate)
        # selectionChanged is synchronous. Only this edit should keep the other pages.
        self.changing = True
        try:
            selection.select(rows, action | flags.Rows)
        finally:
            self.changing = False


class LibraryTrackTable(SelectionCheckBoxTableView):
    """Select rows from either the dedicated check column or Qt's usual row controls."""

    needs_requested = Signal(int, QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.row_checks = RowChecks()
        self.cell_help = RowHelp(self)
        self.cell_help.setObjectName("libraryCellHelp")
        # The table stylesheet leaves the viewport marked translucent. Filling the viewport
        # here lets Qt copy pixels on scroll and repaint only the newly exposed rows.
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def paintEvent(self, event: QPaintEvent) -> None:
        viewport = self.viewport()
        background = viewport.palette().color(viewport.backgroundRole())
        background.setAlpha(255)
        with widget_painter(viewport) as painter:
            painter.fillRect(event.rect(), background)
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

    def setModel(self, model: QAbstractItemModel | None) -> None:
        self.cell_help.hide()
        super().setModel(model)
        if model is not None:
            model.modelAboutToBeReset.connect(self.cell_help.hide)
            model.layoutAboutToBeChanged.connect(self.cell_help.hide)
            model.dataChanged.connect(self.cell_help.hide)
            model.rowsAboutToBeRemoved.connect(self.cell_help.hide)

    def show_cell_help(self, event: QHelpEvent, text: str, box: QRect) -> None:
        self.cell_help.show_at(event.pos(), text, box)

    def viewportEvent(self, event: QEvent) -> bool:
        if isinstance(event, QHelpEvent) and event.type() == QEvent.Type.ToolTip:
            index = self.indexAt(event.pos())
            if not index.isValid() or not self.cell_help.target.contains(event.pos()):
                self.cell_help.hide()
            if index.column() == INVENTORY_NEEDS_COLUMN:
                for key, _label, box in LibraryNeedsDelegate.chips(
                    self.visualRect(index), self.font(), index
                ):
                    if box.contains(event.pos()):
                        help_text = LIBRARY_NEED_HELP.get(key)
                        hint = help_text() if help_text else str(index.data())
                        if key != "outside":
                            hint += " " + words.LIBRARY_FIX_HINT()
                        self.show_cell_help(event, hint, box)
                        return True
        return super().viewportEvent(event)

    def _check_click(self, event: QMouseEvent) -> bool:
        return (
            event.button() == Qt.MouseButton.LeftButton
            and self.indexAt(event.position().toPoint()).column() == INVENTORY_SELECT_COLUMN
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._check_click(event):
            index = self.indexAt(event.position().toPoint())
            self.row_checks.toggle(self.selectionModel(), index, event.modifiers())
            event.accept()
            return
        self.row_checks.anchor = QPersistentModelIndex()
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

    return lambda font: QFontMetrics(_semibold(font)).horizontalAdvance(sample) + 28


def state_column_width(font: QFont) -> int:
    """The widest state badge at ``font`` (the State column's content width)."""

    return max(state_badge_width(font, badge_word(state.key)) for state in STATE_VOCABULARY) + 12


def _needs_column_width(font: QFont) -> int:
    metrics = QFontMetrics(font)
    summary = max(
        metrics.horizontalAdvance(f"+{count}") for count in range(1, len(LIBRARY_NEED_NAMES) + 1)
    )
    return (
        metrics.horizontalAdvance(words.LIBRARY_OUTSIDE())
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
        INVENTORY_COVER_COLUMN: lambda font: (
            QFontMetrics(font).horizontalAdvance(words.LIBRARY_COVER()) + 14
        ),
    },
    # 0.9.10: Title, Artist and Album get the room first; at 1480 px beside the details they had
    # five letters each. The details show what a hidden column would, and Columns brings it back.
    give_way=(
        INVENTORY_FORMAT_COLUMN,
        INVENTORY_NEEDS_COLUMN,
        INVENTORY_LENGTH_COLUMN,
        INVENTORY_YEAR_COLUMN,
        INVENTORY_COVER_COLUMN,
        INVENTORY_STATE_COLUMN,
    ),
    comfort=14,
)


def fitted_column_widths(font: QFont) -> tuple[int, ...]:
    """The default widths before fitting visible columns to the viewport."""
    wanted = {column: width(font) for column, width in TRACK_FIT.compact.items() if callable(width)}

    return tuple(
        max(width, wanted.get(column, 0)) for column, width in enumerate(INVENTORY_COLUMN_WIDTHS)
    )


# The State filter: its words and the Library pipeline filter each one applies.
_STATE_FILTERS: Final = (
    (words.LIBRARY_STATE_ALL, "all"),
    (words.LIBRARY_STATE_REVIEW, "review_required"),
    (words.LIBRARY_STATE_NO_PRINT, "not_fingerprinted"),
    (words.LIBRARY_STATE_PRINT, "fingerprinted"),
    (words.LIBRARY_STATE_READY, "ready_to_identify"),
    (words.LIBRARY_STATE_FOUND, "identified"),
    (words.LIBRARY_STATE_UNRESOLVED, "unresolved"),
    (words.LIBRARY_STATE_FAILED, "failures"),
    (words.LIBRARY_STATE_INTEGRITY, "integrity_attention"),
    (words.LIBRARY_STATE_BAD, "integrity_fail"),
    # 0.7.40: failed audits split into damaged sources and repairable final frames;
    # 0.8.x (part D): wrong duration headers are repairable too.
    (words.LIBRARY_STATE_DAMAGE, "damaged_source"),
    (words.LIBRARY_STATE_REPAIR, "integrity_repairable"),
    # 0.8.63: saved verdicts from an older audit version, counted apart from current damage.
    (words.LIBRARY_STATE_OLD, "integrity_outdated"),
    # 0.8.64: the Full decode check found that the music jumps (information, never damage).
    (words.LIBRARY_STATE_GLITCHES, "decode_glitches"),
    # 0.8.61: the files Duplicates leaves out (Files with a video track in Duplicates).
    (words.LIBRARY_STATE_VIDEO, "video_track"),
)
# Existing consumers of the English names keep the original stable key pairs.
STATE_FILTERS: Final = tuple((label.text, key) for label, key in _STATE_FILTERS)

# The Format filter: its words and the file extensions it keeps.
FORMAT_FILTERS: Final[tuple[tuple[str | Message, tuple[str, ...]], ...]] = (
    (words.LIBRARY_FORMAT_ALL, ()),
    ("MP3", ("mp3",)),
    ("FLAC", ("flac",)),
    (words.LIBRARY_FORMAT_MP4, ("m4a", "mp4")),
    ("Ogg Vorbis", ("ogg",)),
    ("APE", ("ape",)),
    ("WMA", ("wma",)),
    ("MP2", ("mp2",)),
)
# The pipeline counts, in order: key, count with label, tooltip.
PIPELINE_COUNTS: Final = (
    ("scanned", words.LIBRARY_SCAN_COUNT, words.LIBRARY_SCANNED_TIP),
    ("fingerprinted", words.LIBRARY_PRINT_COUNT, words.LIBRARY_FINGERPRINTED_TIP),
    ("identified", words.LIBRARY_FOUND_COUNT, words.LIBRARY_IDENTIFIED_TIP),
    ("to_review", words.LIBRARY_REVIEW_COUNT, words.LIBRARY_REVIEW_TIP),
)


# The arrow between two counts (U+203A, a single right-pointing angle quotation mark).
COUNT_SEPARATOR: Final = chr(0x203A)

TRACK_VIEW_LABELS: Final[tuple[tuple[LibraryTrackView, Message], ...]] = (
    ("all", words.LIBRARY_ALL),
    ("needs_attention", words.LIBRARY_ATTENTION),
    ("ready_to_review", words.LIBRARY_READY),
    ("recently_changed", words.LIBRARY_RECENT),
    ("no_cover", words.LIBRARY_NO_COVER),
    ("lossless", words.LIBRARY_LOSSLESS),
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
        row = self.content_row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 8, 3)
        row.setSpacing(4)
        label = self.caption = QLabel(title)
        label.setTextFormat(Qt.TextFormat.PlainText)
        if viewing_draft():
            label.setWordWrap(True)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(label, 1)
        self.count = QLabel()
        self.count.setObjectName("libraryTrackViewCount")
        self.count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.count)
        self.set_count(None)

    def sizeHint(self) -> QSize:
        """The name beside its count: a larger Text size widens the rail (0.9.10)."""

        inside = self.layout()
        return super().sizeHint() if inside is None else inside.sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def set_count(self, count: int | None) -> None:
        text = "…" if count is None else display_number(count)
        if self.count.text() == text:
            return
        self.count.setText(text)
        name = self.title if count is None else words.LIBRARY_VIEW_COUNT(title=self.title, n=count)
        self.setAccessibleName(name)
        self.setToolTip(name)


class PipelineCountsLine(QFrame):
    """N scanned, N fingerprinted, N identified, N to review: one line, each count a button."""

    count_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("libraryPipelineCounts")
        self.setAccessibleName(words.LIBRARY_PIPELINE())
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.buttons: dict[str, QPushButton] = {}
        for index, (key, _words, tooltip) in enumerate(PIPELINE_COUNTS):
            if index:
                separator = QLabel(COUNT_SEPARATOR)
                separator.setObjectName("libraryCountSeparator")
                separator.setAccessibleName(words.LIBRARY_THEN())
                layout.addWidget(separator)
            button = QPushButton()
            button.setObjectName("libraryCount" + "".join(part.title() for part in key.split("_")))
            button.setProperty("libraryCount", True)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(tooltip())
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
        self._show_counts()

    def set_review_count(self, count: int) -> None:
        self.counts["to_review"] = count
        self._show_counts()

    def _show_counts(self) -> None:
        for key, caption, tooltip in PIPELINE_COUNTS:
            button = self.buttons[key]
            text = caption(n=self.counts[key])
            button.setText(text)
            button.setAccessibleName(f"{text}. {tooltip()}")


class LibraryFolderButton(QToolButton):
    """The library folder chooser: "M:\\Music, 1 more"; its menu adds and lists folders."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("libraryFolderButton")
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolTip(words.LIBRARY_FOLDERS_TIP())
        # 0.8.36 (part RD, V-04): a long path gives way (elided, whole in the accessible name)
        # instead of squeezing the pipeline counts beside it.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumSize(84, 28)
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
        text = selection_words.ADD_MENU()
        self.setText(text)
        listed = "; ".join(str(root) for root in self.roots)
        self.setAccessibleName(text)
        self.setAccessibleDescription(words.LIBRARY_FOLDERS_NAME(list=listed or text))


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
        self.more_button.setText(words.LIBRARY_MORE())
        self.more_button.setAccessibleName(words.LIBRARY_MORE_NAME())
        self.more_button.setToolTip(words.LIBRARY_MORE_TIP())
        self.more_button.show()
        self._priority: tuple[QAbstractButton, ...] = ()

    def keep_visible(self, *buttons: QAbstractButton) -> None:
        """Reserve room for the current selection's shortcuts without changing tab order."""
        if buttons != self._priority:
            self._priority = buttons
            self.updateGeometry()
            self._schedule()

    def minimumSizeHint(self) -> QSize:
        size = super().minimumSizeHint()
        size.setWidth(
            size.width()
            + sum(button.sizeHint().width() + self._row.spacing() for button in self._priority)
        )
        return size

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
        # Decide which buttons fit in priority order, then keep the usual visual and menu order.
        ordered = sorted(shown, key=lambda pair: pair[1] not in self._priority)
        for slot, widget in ordered:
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
        self._overflowed = [widget for _, widget in shown if widget in overflowed]
        self.updateGeometry()

    def _fill_menu(self) -> None:
        menu = self.more_menu
        for action in menu.actions():
            if submenu := action.menu():
                submenu.setParent(None)
                submenu.deleteLater()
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
            group = menu.addMenu(title)
            group.setToolTipsVisible(True)
            for button in shown:
                self._mirror(button, group)

    def _mirror(self, button: QAbstractButton, menu: QMenu | None = None) -> QAction:
        text = button.text() or button.accessibleName() or button.toolTip()
        literal = text.replace("&&", "&")  # a button text is in mnemonic form
        action = (menu or self.more_menu).addAction(button.icon(), literal.replace("&", "&&"))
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
        copy = menu.addAction(words.LIBRARY_COPY())
        copy.setEnabled(self.hasSelectedText())
        copy.triggered.connect(self.copy_selection)
        whole = menu.addAction(words.LIBRARY_COPY_VALUE())
        whole.setEnabled(bool(self.value))
        whole.triggered.connect(self.copy_value)
        menu.addSeparator()
        select = menu.addAction(words.LIBRARY_SELECT_ALL())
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

    empty_changed = Signal(bool)

    def __init__(self, callbacks: LibraryCallbacks | None = None) -> None:
        super().__init__()
        self.empty = True
        self.setObjectName("libraryTrackDetails")
        self.setAccessibleName(words.LIBRARY_TRACK_DETAILS())
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumWidth(EMPTY_DETAILS_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        self._title = heading = QLabel(words.LIBRARY_TRACK_DETAILS())
        heading.setObjectName("libraryTrackDetailsTitle")
        heading.setProperty("typeStyle", "heading")
        if viewing_draft():
            heading.setWordWrap(True)
        layout.addWidget(heading)
        # 0.9.10: all below the heading scrolls. In a low window the cover, the names and the
        # buttons lay over each other.
        content = QWidget()
        content.setObjectName("libraryTrackDetailsContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(8)

        self.identity = QWidget(content)
        self.identity.setProperty("detailSection", True)
        identity_layout = QHBoxLayout(self.identity)
        identity_layout.setContentsMargins(0, 0, 0, 0)
        self.cover = QLabel()
        self.cover.setObjectName("libraryTrackDetailsCover")
        self.cover.setAccessibleName(words.LIBRARY_TRACK_COVER())
        self.cover.setFixedSize(88, 88)
        identity_layout.setSpacing(12)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        identity_layout.addWidget(self.cover, alignment=Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(4)
        self.track_heading = QLabel()
        self.track_heading.setObjectName("libraryTrackDetailsHeading")
        self.track_heading.setProperty("typeStyle", "heading")
        self.track_subtitle = QLabel()
        self.track_subtitle.setObjectName("libraryTrackArtist")
        self.album = QLabel()
        self.album.setObjectName("libraryTrackDetailsSubtitle")
        self.track_state = QLabel()
        self.track_state.setObjectName("libraryTrackDetailsState")
        for label in (self.track_heading, self.track_subtitle, self.album, self.track_state):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            text.addWidget(label)
        self.track_state.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        text.setAlignment(self.track_state, Qt.AlignmentFlag.AlignLeft)
        text.addStretch()
        identity_layout.addLayout(text, 1)
        content_layout.addWidget(self.identity)
        self.identity.hide()

        self.song_info = QWidget(content)
        self.song_info.setProperty("detailSection", True)
        info = QVBoxLayout(self.song_info)
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(8)
        info.addWidget(self._divider())
        self.waiting = self._caption(selection_words.WAITING_REVIEW())
        self.proposals = QLabel(self.song_info)
        self.proposals.setTextFormat(Qt.TextFormat.RichText)
        self.proposals.setWordWrap(True)
        self.proposals.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        info.addWidget(self.waiting)
        info.addWidget(self.proposals)
        self.needs = QWidget(self.song_info)
        self.needs.setProperty("detailSection", True)
        needs = QGridLayout(self.needs)
        needs.setContentsMargins(0, 0, 0, 0)
        needs.setColumnStretch(0, 1)
        needs.addWidget(self._caption(words.LIBRARY_NEEDS()), 0, 0)
        self.issues = TrackDetailValue("")
        needs.addWidget(self.issues, 1, 0)
        self.fix_button = self._action(words.LIBRARY_FIX(), "libraryDetailsFix", None)
        self.fix_button.setAccessibleName(words.LIBRARY_FIX_NAME())
        needs.addWidget(self.fix_button, 0, 1, 2, 1)
        info.addWidget(self.needs)
        info.addWidget(self._divider())
        facts = QGridLayout()
        facts.setVerticalSpacing(8)
        facts.setColumnMinimumWidth(0, 65)
        facts.setColumnStretch(1, 1)
        facts.setHorizontalSpacing(10)
        self.facts: list[TrackDetailValue] = []
        for row, caption_message in enumerate(
            (words.LIBRARY_LENGTH, words.LIBRARY_QUALITY, words.LIBRARY_INTEGRITY)
        ):
            value = TrackDetailValue("")
            self.facts.append(value)
            facts.addWidget(self._caption(caption_message()), row, 0)
            facts.addWidget(value, row, 1)
        info.addLayout(facts)
        content_layout.addWidget(self.song_info)
        self.file_path: Path | None = None
        self.file_block = QWidget(content)
        self.file_block.setProperty("detailSection", True)
        file_layout = QVBoxLayout(self.file_block)
        file_layout.setSpacing(4)
        file_layout.setContentsMargins(0, 0, 0, 0)
        file_layout.addWidget(self._divider())
        file_layout.addSpacing(3)
        file_layout.addWidget(self._caption(words.LIBRARY_FILE()))
        self.file_name = TrackDetailValue("")
        self.parent_folder = TrackDetailValue("")
        self.parent_folder.setObjectName("libraryTrackDetailsSubtitle")
        file_layout.addWidget(self.file_name)
        file_layout.addWidget(self.parent_folder)
        links = WrappingRowLayout()
        self.copy_path = self._link(selection_words.COPY_FULL_PATH())
        self.copy_path.clicked.connect(self._copy_path)
        links.addWidget(self.copy_path)
        self.expand_path = self._link(selection_words.SHOW_FULL_PATH())
        self.expand_path.setCheckable(True)
        self.expand_path.toggled.connect(self._toggle_path)
        links.addWidget(self.expand_path)
        file_layout.addLayout(links)
        self.full_path = TrackDetailValue("")
        self.full_path.hide()
        file_layout.addWidget(self.full_path)
        content_layout.addWidget(self.file_block)
        self.all_details = self._link(selection_words.ALL_DETAILS())
        self.all_details.setCheckable(True)
        self.all_details.toggled.connect(self._toggle_fields)
        self.more_count = self._caption("")
        disclosure = WrappingRowLayout()
        disclosure.addWidget(self.all_details)
        disclosure.addStretch()
        disclosure.addWidget(self.more_count)
        content_layout.addLayout(disclosure)
        self._undo: Callable[[], object] | None = None
        self.undo_button = self._action(words.LIBRARY_UNDO(), "libraryDetailsUndo", self._run_undo)
        self.undo_button.setProperty("kind", "write")
        content_layout.addWidget(self.undo_button)
        self._activity: Callable[[], object] | None = None
        self.activity_button = self._action(
            words.LIBRARY_ACTIVITY(), "libraryDetailsActivity", self._run_activity
        )
        content_layout.addWidget(self.activity_button)

        self.empty_label = QLabel(selection_words.EMPTY())
        self.empty_label.setObjectName("libraryTrackDetailsEmpty")
        self.empty_label.setWordWrap(True)
        content_layout.addWidget(self.empty_label)
        self._recognition_evidence = QLabel()
        self._recognition_evidence.setObjectName("libraryTrackRecognitionEvidence")
        self._recognition_evidence.setTextFormat(Qt.TextFormat.PlainText)
        self._recognition_evidence.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._recognition_evidence.setWordWrap(True)
        self._recognition_evidence.hide()
        content_layout.addWidget(self._recognition_evidence)
        self._grid_host = QWidget()
        self._grid_host.setObjectName("libraryTrackDetailsGrid")
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(8)
        self._grid.setColumnStretch(1, 1)
        content_layout.addWidget(self._grid_host)
        self._grid_host.hide()
        content_layout.addStretch(1)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("libraryTrackDetailsScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(content)
        layout.addWidget(self._scroll, 1)
        self.multiple = SelectionDetails(self)
        layout.addWidget(self.multiple, 1)
        self.fields: list[tuple[str, str]] = []
        self._visible_fields: tuple[tuple[str, str, str], ...] = ()
        self._rows: list[tuple[QLabel, TrackDetailValue]] = []
        self._reset_song(None)

    def _action(self, text: str, name: str, run: Callable[[], None] | None) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAccessibleName(text.rstrip("…"))
        if run is not None:
            button.clicked.connect(run)
        button.hide()
        return button

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame()
        line.setObjectName("libraryDetailDivider")
        line.setFixedHeight(1)
        return line

    @staticmethod
    def _caption(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("libraryTrackDetailsLabel")
        label.setProperty("typeStyle", "label")
        label.setWordWrap(True)
        return label

    @staticmethod
    def _link(text: str) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("kind", "quiet")
        button.setProperty("detailLink", True)
        button.setProperty("actionIcon", NO_ACTION_ICON)
        button.setMinimumHeight(24)
        return button

    def _toggle_path(self, shown: bool) -> None:
        self.full_path.setVisible(shown and self.file_path is not None)
        self.expand_path.setText(
            selection_words.HIDE_FULL_PATH() if shown else selection_words.SHOW_FULL_PATH()
        )

    def _toggle_fields(self, shown: bool) -> None:
        self._grid_host.setVisible(shown)
        self.all_details.setText(
            ("⌄ " if shown else "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK} ")
            + selection_words.ALL_DETAILS()
        )
        self.more_count.setVisible(not shown and self.file_path is not None)

    @staticmethod
    def copy_path_text(text: str) -> None:
        QApplication.clipboard().setText(text)

    def _copy_path(self) -> None:
        if self.file_path is not None:
            self.copy_path_text(str(self.file_path))

    def _reset_song(self, path: Path | None) -> None:
        self.file_path = path
        self.expand_path.setChecked(False)
        self.all_details.setChecked(False)
        for part in (self.song_info, self.file_block, self.all_details, self.more_count):
            part.setVisible(path is not None)
        self.full_path.set_value(str(path) if path else "")
        self.file_name.set_value(path.name if path else "")
        self.parent_folder.set_value(
            selection_words.IN_FOLDER(folder=path.parent.name or str(path.parent)) if path else ""
        )
        self._scroll.verticalScrollBar().setValue(0)

    def show_track(
        self,
        title: str,
        subtitle: str,
        state: str,
        state_tip: str,
        *,
        path: Path,
        album: str,
        issues: str,
        facts: tuple[str, str, str],
    ) -> None:
        self._single_details()
        self._title.hide()
        if path != self.file_path:
            self._reset_song(path)
            self._toggle_fields(False)
        self.identity.show()
        self.track_heading.setText(title)
        self.track_subtitle.setText(subtitle)
        self.album.setText(album)
        self.track_state.setText(state)
        self.track_state.setToolTip(state_tip)
        self.track_state.setVisible(bool(state))
        self.issues.set_value(issues)
        self.needs.setVisible(bool(issues))
        for widget, value in zip(self.facts, facts, strict=True):
            widget.set_value(value)
        self.cover.show()
        self.empty_label.hide()
        self._say_empty(False)

    def show_proposals(self, changes: Sequence[tuple[str, str]]) -> None:
        self.waiting.setVisible(bool(changes))
        self.proposals.setVisible(bool(changes))
        self.proposals.setText(
            "<br>".join(
                selection_words.BECOMES(field=escape(label), value=f"<b>{escape(value)}</b>")
                for label, value in changes
            )
        )

    def _single_details(self) -> None:
        if not self.multiple.isHidden():
            self.multiple.clear()
        self._title.show()
        self._scroll.show()

    def show_selection(self, count: int, one_album: bool = False) -> None:
        if count > 1:
            self._title.hide()
            self._scroll.hide()
        else:
            self._single_details()
        self.identity.setVisible(count > 0)
        self.track_heading.setText(words.LIBRARY_SELECTED_TRACKS(n=count) if count else "")
        self.track_subtitle.setText(words.LIBRARY_ONE_ALBUM() if one_album else "")
        self.track_state.hide()
        self.cover.hide()
        self.fix_button.hide()
        self._reset_song(None)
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

        return tuple(self._rows[: len(self._visible_fields)])

    def set_recognition_evidence(self, text: str) -> None:
        self._recognition_evidence.setText(text)
        self._recognition_evidence.setAccessibleName(text)
        self._recognition_evidence.setVisible(bool(text))

    def show_fields(self, fields: Sequence[tuple[str, str, str]]) -> None:
        """Show ``(label, value, tooltip)`` rows; no rows shows the empty text."""

        empty = not fields and self.identity.isHidden()
        self.empty_label.setVisible(empty)
        self._say_empty(empty)
        if self.file_path is None:
            self._grid_host.setVisible(bool(fields))
        else:
            self.more_count.setText(selection_words.MORE_FACTS(n=len(fields)))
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
            if viewing_draft():
                name.setWordWrap(True)
                self._grid.addWidget(name, 2 * row, 0, 1, 2)
                self._grid.addWidget(text, 2 * row + 1, 0, 1, 2)
            else:
                self._grid.addWidget(name, row, 0, Qt.AlignmentFlag.AlignTop)
                self._grid.addWidget(text, row, 1, Qt.AlignmentFlag.AlignTop)
            self._rows.append((name, text))
        for (name, text), (label, value, tooltip) in zip(self._rows, fields, strict=False):
            name.setText(label)
            text.set_value(value)
            text.setToolTip(tooltip or value)
            text.setAccessibleName(
                words.LIBRARY_DETAIL_FIELD(label=label, value=value or words.LIBRARY_NONE())
            )
            name.show()
            text.show()
        for name, text in self._rows[len(fields) :]:
            name.hide()
            text.hide()
        self._align_labels()

    def _say_empty(self, empty: bool) -> None:
        if empty != self.empty:
            self.empty = empty
            self.empty_changed.emit(empty)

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

    _folder_group: QButtonGroup
    _folder_list: QVBoxLayout
    chosen_folder: ScanRoot | None
    _scan_roots: dict[Path, ScanRoot]
    folder_options: QToolButton
    all_folders: LibraryTrackViewButton
    folder_note: QLabel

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
    folder_chosen = Signal()
    whole_rename_requested = Signal()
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
        self.setAccessibleName(words.LIBRARY_WORKSPACE())
        self._callbacks = callbacks
        self._played_from: QWidget | None = None

        content = QVBoxLayout(self)
        content.setContentsMargins(16, 16, 16, 12)
        content.setSpacing(12)

        # The header: title, folders, the pipeline counts, Help and Scan now.
        # A narrow window puts the counts on a line of their own (0.9.10: it cut every word).
        header = WrappingRowLayout()
        header.setSpacing(12)
        title = QLabel(words.NAV_LIBRARY())
        title.setObjectName("libraryTitle")
        title.setAccessibleName(words.LIBRARY_WORKSPACE())
        header.addWidget(title)
        header.addWidget(self._build_view_switch())
        self.folder_button = LibraryFolderButton()
        self.pipeline_counts = PipelineCountsLine()
        self.pipeline_counts.count_requested.connect(self.pipeline_count_requested.emit)
        header.addWidget(self.pipeline_counts)
        header.let_move_down(self.pipeline_counts)
        header.addStretch(1)
        self.saved_views_button = QPushButton(words.LIBRARY_SAVED())
        self.saved_views_button.setObjectName("librarySavedViewsButton")
        self.saved_views_button.setAccessibleName(words.LIBRARY_SAVED_NAME())
        self.saved_views_button.setToolTip(words.LIBRARY_SAVED_TIP())
        self.saved_views_button.clicked.connect(callbacks.open_saved_views)
        header.addWidget(self.saved_views_button)
        header.addWidget(
            DocumentationLinkButton(
                "library", lambda section: self.documentation_requested.emit(section)
            )
        )
        self.cancel_button = QPushButton(words.LIBRARY_CANCEL_SCAN())
        self.cancel_button.setObjectName("cancelScanButton")
        self.cancel_button.setAccessibleName(words.LIBRARY_CANCEL_NAME())
        self.cancel_button.setToolTip(words.LIBRARY_CANCEL_TIP())
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(callbacks.cancel_active_job)
        # Shown only while there is a scan to cancel.
        self.cancel_button.setVisible(False)
        self.cancel_button.installEventFilter(self)
        header.addWidget(self.cancel_button)
        self.scan_button = QPushButton(words.LIBRARY_SCAN())
        self.scan_button.setObjectName("scanButton")
        self.scan_button.setAccessibleName(words.LIBRARY_SCAN())
        self.scan_button.setToolTip(words.LIBRARY_SCAN_TIP())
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
        self.workspace_splitter.setSizes((184, 900))
        self.scope_panel.setMinimumWidth(224 if viewing_draft() else 204)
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
        switch.setAccessibleName(words.LIBRARY_VIEW_CHOICE())
        layout = QHBoxLayout(switch)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.view_switch_group = QButtonGroup(switch)
        self.view_switch_group.setExclusive(True)
        self.tracks_view_button = QPushButton(words.LIBRARY_TRACKS(), switch)
        self.albums_view_button = QPushButton(words.LIBRARY_ALBUMS(), switch)
        for button, name, position, key, tooltip in (
            (
                self.tracks_view_button,
                "libraryTracksViewButton",
                "first",
                "tracks",
                words.LIBRARY_TRACKS_TIP(),
            ),
            (
                self.albums_view_button,
                "libraryAlbumsViewButton",
                "last",
                "albums",
                words.LIBRARY_ALBUMS_TIP(),
            ),
        ):
            button.setObjectName(name)
            button.setProperty("segment", True)
            button.setProperty("segmentPosition", position)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setCheckable(True)
            button.setToolTip(tooltip)
            button.setAccessibleName(
                words.LIBRARY_SHOW_TRACKS() if key == "tracks" else words.LIBRARY_SHOW_ALBUMS()
            )
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            keep_room_for_checked_words(button, 28)  # bold when checked (padding 14 px a side)
            button.clicked.connect(lambda _checked=False, value=key: self._choose_view(value))
            self.view_switch_group.addButton(button)
            layout.addWidget(button)
        self.tracks_view_button.setChecked(True)
        self.albums_view_button.setEnabled(False)
        self.albums_view_button.setToolTip(words.LIBRARY_ALBUMS_UNAVAILABLE())
        self.view_switch = switch
        return switch

    def install_albums_view(self, view: QWidget) -> None:
        """Add the Albums view as the switch's second page (the window builds it)."""

        self.albums_view = view
        self.library_view_stack.addWidget(view)
        self.albums_view_button.setEnabled(True)
        self.albums_view_button.setToolTip(words.LIBRARY_ALBUMS_TIP())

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

    def set_library_roots(
        self, roots: Sequence[Path], *, files: int = 0, scan_roots: Sequence[ScanRoot] = ()
    ) -> None:
        self.folder_button.set_roots(roots, files=files)
        self._scan_roots = {r.path.absolute(): r for r in scan_roots}
        for path in self.folder_buttons.keys() - set(roots):
            button = self.folder_buttons.pop(path)
            self._folder_group.removeButton(button)
            button.hide()
            button.deleteLater()
        for index, path in enumerate(roots):
            if path in self.folder_buttons:
                continue
            button = LibraryTrackViewButton(str(path), "folder")
            button.caption.setWordWrap(False)
            button.caption.setMinimumWidth(20)
            button.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            button.caption.installEventFilter(self)
            button.caption.setProperty("folderPath", str(path))
            self._folder_group.addButton(button)
            self.folder_buttons[path] = button
            button.clicked.connect(lambda _checked=False, folder=path: self._pick_folder(folder))
            self._folder_list.insertWidget(index + 1, button)
        self.choose_folder_view(self.chosen_folder)

    def _pick_folder(self, path: Path | None) -> None:
        root = self._scan_roots.get(path) if path is not None else None
        if path is not None and root is None:
            return
        if root is not None and self.chosen_folder and self.chosen_folder.path == root.path:
            return
        self.choose_folder_view(root)
        self.folder_chosen.emit()

    def choose_folder_view(self, choice: ScanRoot | None) -> None:
        root = self._scan_roots.get(choice.path.absolute()) if choice else None
        if root and choice:
            choice = ScanRoot(root.path, root.recursive and choice.recursive)
            button = self.folder_buttons[root.path.absolute()]
            self.folder_options.setAccessibleName(
                selection_words.FOLDER_OPTIONS(folder=str(root.path))
            )
            button.content_row.addWidget(self.folder_options)
            self.folder_options.show()
            note = (
                selection_words.WITH_CHILDREN()
                if choice.recursive
                else selection_words.WITHOUT_CHILDREN()
            )
        else:
            button = self.all_folders
            choice = None
            self.folder_options.hide()
            self.folder_options.setParent(self.folder_panel)
            note = ""
        self.chosen_folder = choice
        button.setChecked(True)
        self.folder_note.setText(" ".join(filter(None, (note, words.LIBRARY_SCOPE_NOTE()))))

    def _folder_options(self) -> None:
        choice = self.chosen_folder
        if choice is None:
            return
        menu = self.folder_options.menu()
        menu.clear()
        include = menu.addAction(words.LIBRARY_SUBFOLDERS())
        include.setCheckable(True)
        include.setChecked(choice.recursive)
        include.setEnabled(self._scan_roots[choice.path.absolute()].recursive)

        def change(checked: bool) -> None:
            if self.chosen_folder == choice:
                self.choose_folder_view(ScanRoot(choice.path, checked))
                self.folder_chosen.emit()

        include.triggered.connect(change)
        manage = menu.addAction(selection_words.MANAGE_SCAN())
        manage.triggered.connect(self.scan_management.show)

    def _fill_folder_menu(self) -> None:
        menu = self.folder_button.folder_menu
        menu.clear()
        add_folder = menu.addAction(words.LIBRARY_ADD_FOLDER())
        add_folder.setObjectName("libraryAddFolderAction")
        add_folder.setToolTip(words.LIBRARY_ADD_FOLDER_TIP())
        add_folder.triggered.connect(self.add_button.click)
        add_files = menu.addAction(words.LIBRARY_ADD_FILES())
        add_files.setObjectName("libraryAddFilesAction")
        add_files.setToolTip(words.LIBRARY_ADD_FILES_TIP())
        add_files.triggered.connect(self.add_files_button.click)
        recursive = menu.addAction(words.LIBRARY_SUBFOLDERS_NEW())
        recursive.setObjectName("libraryIncludeSubfoldersAction")
        recursive.setCheckable(True)
        recursive.setChecked(self.recursive_checkbox.isChecked())
        recursive.toggled.connect(self.recursive_checkbox.setChecked)
        menu.addSeparator()
        manage = menu.addAction(selection_words.MANAGE_SCAN())
        manage.setCheckable(True)
        manage.setChecked(not self.scan_management.isHidden())
        manage.toggled.connect(self.scan_management.setVisible)
        folders = menu.addAction(
            words.LIBRARY_FOLDERS_SHOW()
            if self.folder_panel.isHidden()
            else words.LIBRARY_FOLDERS_HIDE()
        )
        folders.setObjectName("libraryFolderListAction")
        folders.setToolTip(words.LIBRARY_FOLDERS_WHAT())
        folders.triggered.connect(self.scope_toggle_button.click)
        rename = menu.addAction(words.WHOLE_OPEN())
        rename.setObjectName("libraryRenameWholeAction")
        rename.setToolTip(words.WHOLE_TIP())
        rename.triggered.connect(self.whole_rename_requested.emit)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, QLabel) and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.FontChange,
        ):
            path = watched.property("folderPath")
            if isinstance(path, str):
                watched.setText(
                    watched.fontMetrics().elidedText(
                        path, Qt.TextElideMode.ElideMiddle, watched.width()
                    )
                )
        table = getattr(self, "inventory_table", None)
        if (
            watched is table
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and event.matches(QKeySequence.StandardKey.SelectAll)
            and isinstance(self.inventory_header, CheckableHeaderView)
        ):
            # QTableView.selectAll() alone only reaches the loaded page.
            if not event.isAutoRepeat():
                self.inventory_header.toggled_all.emit(True)
            return True
        if (
            watched is table
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Space
            and isinstance(table, LibraryTrackTable)
            and table.currentIndex().column() == INVENTORY_SELECT_COLUMN
        ):
            if not event.isAutoRepeat():
                table.row_checks.toggle(
                    table.selectionModel(), table.currentIndex(), event.modifiers()
                )
            return True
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
                if self.stop_playback_button.isEnabled():
                    self._callbacks.stop_playback()
                else:
                    self._callbacks.play_selected()
                return True
            if event.key() == Qt.Key.Key_F2:
                self._callbacks.open_tag_editor()
                return True
        if event.type() == QEvent.Type.Resize and watched is getattr(self, "table_splitter", None):
            self._fit_details()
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

    def set_playing(self, playing: bool) -> None:
        """Stop is there while a song plays. When it goes, the focus returns to where playing
        started (0.9.10: it went to Remove, and the next Space asked to remove the song)."""

        stop = self.stop_playback_button
        if playing and not stop.isEnabled():
            started = QApplication.focusWidget()
            self._played_from = (
                started if started is not None and self.isAncestorOf(started) else None
            )
            if started is self.play_button:
                stop.setEnabled(True)
                stop.setFocus(Qt.FocusReason.OtherFocusReason)  # the next Space stops it
        elif not playing and stop.hasFocus():
            back = self._played_from
            if back is None or not back.isEnabled() or not back.isVisible():
                back = self.inventory_table
            back.setFocus(Qt.FocusReason.OtherFocusReason)
        stop.setEnabled(playing)

    def _toggle_scope_panel(self) -> None:
        shown = self.folder_panel.isHidden()
        self.folder_panel.setVisible(shown)
        self.scope_toggle_button.setText(words.LIBRARY_HIDE() if shown else words.LIBRARY_SHOW())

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
        rail.setAccessibleName(words.LIBRARY_RAIL())
        # 0.9.10: a low window scrolls the rail; before, its buttons lay over each other.
        rail_outer = QVBoxLayout(rail)
        rail_outer.setContentsMargins(0, 0, 0, 0)
        self.rail_scroll = PaneScroll("libraryRailScroll", rail, minimum_height=0)
        self.rail_scroll.setAccessibleName(words.LIBRARY_RAIL())
        rail_outer.addWidget(self.rail_scroll)
        rail_content = QWidget()
        rail_content.setObjectName("libraryRailContent")
        rail_content.setMinimumWidth(198 if viewing_draft() else 154)
        self.rail_scroll.setWidget(rail_content)
        rail_layout = QVBoxLayout(rail_content)
        rail_layout.setContentsMargins(8, 8, 8, 8)
        rail_layout.setSpacing(4)
        views = QLabel(words.LIBRARY_VIEWS())
        views.setObjectName("libraryPanelTitle")
        rail_layout.addWidget(views)
        group = QButtonGroup(rail)
        self.track_view_buttons: dict[LibraryTrackView, LibraryTrackViewButton] = {}
        for key, title in TRACK_VIEW_LABELS:
            button = LibraryTrackViewButton(title(), key)
            button.clicked.connect(lambda _checked=False, view=key: self._choose_track_view(view))
            group.addButton(button)
            self.track_view_buttons[key] = button
            rail_layout.addWidget(button)
        self.set_track_view("all")
        self.inventory_needs_filter = _track_facet_combo(
            "inventoryNeedsFilter",
            words.LIBRARY_NEEDS(),
            (
                (words.LIBRARY_NEEDS(), ""),
                *((label(), need) for need, label in LIBRARY_NEED_NAMES.items()),
            ),
        )
        rail_layout.addWidget(self.inventory_needs_filter)
        rail_layout.addSpacing(8)

        panel = QFrame()
        panel.setObjectName("libraryScopePanel")
        self.folder_panel = panel
        panel.setMinimumWidth(0)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        heading_row = WrappingRowLayout() if viewing_draft() else QHBoxLayout()
        heading = QLabel(words.LIBRARY_FOLDERS())
        heading.setObjectName("libraryPanelTitle")
        if isinstance(heading_row, WrappingRowLayout):
            heading_row.addWidget(heading)
            heading_row.addStretch()
        else:
            heading_row.addWidget(heading, 1)
        self.scope_toggle_button = QPushButton(words.LIBRARY_HIDE())
        self.scope_toggle_button.setObjectName("toggleScanScopeButton")
        self.scope_toggle_button.setAccessibleName(words.LIBRARY_FOLDERS_TOGGLE())
        self.scope_toggle_button.setProperty("kind", "quiet")
        self.scope_toggle_button.setParent(panel)
        self.scope_toggle_button.hide()
        heading_row.addWidget(self.folder_button)
        rail_layout.addLayout(heading_row)
        self.chosen_folder = None
        self._scan_roots = {}
        self._folder_group = QButtonGroup(panel)
        self.folder_buttons: dict[Path, LibraryTrackViewButton] = {}
        self._folder_list = QVBoxLayout()
        self._folder_list.setSpacing(4)
        self.all_folders = LibraryTrackViewButton(selection_words.ALL_FOLDERS(), "all_folders")
        self._folder_group.addButton(self.all_folders)
        self.all_folders.setChecked(True)
        self.all_folders.clicked.connect(lambda: self._pick_folder(None))
        self._folder_list.addWidget(self.all_folders)
        layout.addLayout(self._folder_list)
        self.folder_options = QToolButton(panel)
        self.folder_options.setObjectName("libraryFolderOptions")
        self.folder_options.setProperty("actionIcon", NO_ACTION_ICON)
        self.folder_options.setText("…")
        self.folder_options.setFixedSize(24, 24)
        self.folder_options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        folder_menu = QMenu(self.folder_options)
        self.folder_options.setMenu(folder_menu)
        folder_menu.aboutToShow.connect(self._folder_options)
        self.folder_options.hide()
        self.folder_note = QLabel(words.LIBRARY_SCOPE_NOTE(), panel)
        self.folder_note.setObjectName("libraryScopeSummary")
        self.folder_note.setWordWrap(True)
        self.folder_note.setContentsMargins(8, 4, 8, 4)
        layout.addWidget(self.folder_note)
        rail_layout.addWidget(panel)
        self.scan_management = QWidget(rail_content)
        rail_layout.addWidget(self.scan_management)
        self.scan_management.hide()
        layout = QVBoxLayout(self.scan_management)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scope_card = QLabel(words.LIBRARY_SCOPE_NONE())
        self.scope_card.setObjectName("libraryScopeSummary")
        self.scope_card.setWordWrap(True)
        layout.addWidget(self.scope_card)

        self.recursive_checkbox = QCheckBox(words.LIBRARY_SUBFOLDERS())
        self.recursive_checkbox.setObjectName("recursiveCheckBox")
        self.recursive_checkbox.setAccessibleName(words.LIBRARY_SUBFOLDERS())
        self.recursive_checkbox.setChecked(default_recursive)
        self.recursive_checkbox.setToolTip(words.LIBRARY_SUBFOLDERS_TIP())
        self.recursive_checkbox.setParent(self.scan_management)
        self.recursive_checkbox.hide()

        self.add_button = QPushButton(words.LIBRARY_ADD_FOLDER())
        self.add_button.setObjectName("addFolderButton")
        self.add_button.setAccessibleName(words.LIBRARY_ADD_FOLDER_NAME())
        self.add_button.setToolTip(words.LIBRARY_ADD_FOLDER_TIP())
        self.add_button.clicked.connect(callbacks.choose_folder)
        self.add_button.setParent(self.scan_management)
        self.add_button.hide()

        self.add_files_button = QPushButton(words.LIBRARY_ADD_FILES())
        self.add_files_button.setObjectName("addFilesButton")
        self.add_files_button.setAccessibleName(words.LIBRARY_ADD_FILES_NAME())
        self.add_files_button.setToolTip(words.LIBRARY_ADD_FILES_LONG())
        self.add_files_button.clicked.connect(callbacks.choose_files)
        self.add_files_button.setParent(self.scan_management)
        self.add_files_button.hide()

        self.remove_button = QPushButton(selection_words.REMOVE_SCAN())
        self.remove_button.setObjectName("removeRootButton")
        self.remove_button.setAccessibleName(selection_words.REMOVE_SCAN())
        self.remove_button.setToolTip(words.LIBRARY_REMOVE_TIP())
        self.remove_button.clicked.connect(callbacks.remove_scope_item)

        self.scope_view = ScopeSelectionCheckBoxTableView()
        self.scope_view.setObjectName("scopeRootsTable")
        self.scope_view.setAccessibleName(words.LIBRARY_SCOPE_NAME())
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
        self.scope_header.setToolTip(words.LIBRARY_SCOPE_HEADER())
        self.scope_view.setHorizontalHeader(self.scope_header)
        self.scope_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.scope_header.setStretchLastSection(False)
        for column, width in enumerate((150, 100)):
            self.scope_view.setColumnWidth(column, width)
        self.scope_view.setToolTip(words.LIBRARY_SCOPE_TIP())
        layout.addWidget(self.scope_view, 1)

        layout.addWidget(self.remove_button)
        rail_layout.addStretch()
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

        filter_bar = WrappingRowLayout()
        filter_bar.setSpacing(3)
        self.inventory_search_box = QLineEdit()
        self.inventory_search_box.setObjectName("inventorySearchBox")
        self.inventory_search_box.setAccessibleName(words.LIBRARY_FILTER_TRACKS())
        self.inventory_search_box.setPlaceholderText(words.LIBRARY_SEARCH())
        self.inventory_search_box.setMinimumWidth(180)
        enable_search_clear(self.inventory_search_box)
        self.inventory_search_box.setToolTip(words.LIBRARY_SEARCH_TIP())
        search_key = QShortcut(QKeySequence("/"), self)
        search_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        search_key.activated.connect(self.inventory_search_box.setFocus)
        self.library_view_changed.connect(lambda view: search_key.setEnabled(view == "tracks"))
        filter_bar.addWidget(self.inventory_search_box)
        filter_bar.let_shrink(self.inventory_search_box)
        search_policy = self.inventory_search_box.sizePolicy()
        search_policy.setHorizontalStretch(1)
        self.inventory_search_box.setSizePolicy(search_policy)

        self.inventory_pipeline_filter = _track_facet_combo(
            "inventoryPipelineFilter",
            words.LIBRARY_STATE(),
            [(label(), key) for label, key in _STATE_FILTERS],
        )
        self.inventory_pipeline_filter.setToolTip(words.LIBRARY_FILTER_STATE())
        for value, tooltip in (
            (
                "damaged_source",
                words.LIBRARY_FILTER_DAMAGE(),
            ),
            (
                "integrity_repairable",
                words.LIBRARY_FILTER_REPAIR(),
            ),
            (
                "video_track",
                words.LIBRARY_FILTER_VIDEO(),
            ),
            (
                "integrity_outdated",
                words.LIBRARY_FILTER_OLD(),
            ),
            (
                "decode_glitches",
                words.LIBRARY_FILTER_GLITCH(),
            ),
        ):
            self.inventory_pipeline_filter.setItemData(
                self.inventory_pipeline_filter.findData(value),
                tooltip,
                Qt.ItemDataRole.ToolTipRole,
            )
        filter_bar.addWidget(self.inventory_pipeline_filter)
        filter_bar.let_shrink(self.inventory_pipeline_filter)

        self.inventory_format_filter = _track_facet_combo(
            "inventoryFormatFilter",
            words.LIBRARY_FORMAT(),
            [
                (label() if isinstance(label, Message) else label, ",".join(formats))
                for label, formats in FORMAT_FILTERS
            ],
        )
        self.inventory_format_filter.setToolTip(words.LIBRARY_FORMAT_TIP())
        filter_bar.addWidget(self.inventory_format_filter)
        filter_bar.let_shrink(self.inventory_format_filter)
        self.inventory_quality_filter = _track_facet_combo(
            "inventoryQualityFilter",
            words.LIBRARY_QUALITY(),
            (
                (words.LIBRARY_QUALITY(), "any"),
                (words.LIBRARY_LOSSLESS(), "lossless"),
                (words.LIBRARY_LOSSY(), "lossy"),
                (words.LIBRARY_UNKNOWN_QUALITY(), "unknown"),
            ),
        )
        self.inventory_quality_filter.setToolTip(words.LIBRARY_QUALITY_TIP())
        self.inventory_genre_filter = _track_text_facet(
            "inventoryGenreFilter", words.LIBRARY_GENRE(), words.LIBRARY_GENRE_TIP(), 76
        )
        self.inventory_genre_filter.setMaxLength(MAX_TEXT_LENGTH)
        self.inventory_year_filter = _track_text_facet(
            "inventoryYearFilter", words.LIBRARY_YEAR(), words.LIBRARY_YEAR_TIP(), 63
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
                (words.LIBRARY_PLEX_MATCH(), "matched"),
                (words.LIBRARY_PLEX_RATING(), "rated"),
                (words.LIBRARY_PLEX_PLAY(), "played"),
            ),
        )
        self.inventory_plex_filter.setToolTip(words.LIBRARY_PLEX_TIP())
        for facet in (
            self.inventory_quality_filter,
            self.inventory_genre_filter,
            self.inventory_year_filter,
            self.inventory_plex_filter,
        ):
            filter_bar.addWidget(facet)
            filter_bar.let_shrink(facet)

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
        self.analytics_filter_clear = QPushButton(words.LIBRARY_CLEAR())
        self.analytics_filter_clear.setObjectName("libraryAnalyticsFilterClear")
        self.analytics_filter_clear.setProperty("kind", "quiet")
        self.analytics_filter_clear.setAccessibleName(words.LIBRARY_CLEAR_SOURCE())
        self.analytics_filter_clear.setToolTip(words.LIBRARY_CLEAR_TIP())
        self.analytics_filter_clear.clicked.connect(self.analytics_filter_cleared)
        chip_layout.addWidget(self.analytics_filter_clear)
        # 0.8.61: each mark and filter of a drill-down in a chip of its own, removed one by one
        # (shown for two or more; Clear removes them all).
        self.analytics_chip_row = QWidget()
        self.analytics_chip_row.setObjectName("libraryAnalyticsChips")
        self.analytics_chip_row.setAccessibleName(words.LIBRARY_SOURCE_PARTS())
        self._analytics_chip_layout = WrappingRowLayout(self.analytics_chip_row)
        self._analytics_chip_layout.setContentsMargins(0, 0, 0, 0)
        self._analytics_chip_layout.setSpacing(8)
        self.analytics_chips: dict[str, QPushButton] = {}
        self.analytics_chip_row.hide()
        chip_column.addWidget(self.analytics_chip_row)
        self.analytics_filter_chip.hide()

        self.inventory_filter_count = QLabel()
        self.inventory_filter_count.setObjectName("inventoryFilterCount")
        self.inventory_filter_count.setAccessibleName(words.LIBRARY_COUNT())
        filter_bar.addWidget(self.inventory_filter_count)

        self.background_queue_status = QLabel(words.LIBRARY_QUEUE_IDLE())
        self.background_queue_status.setObjectName("backgroundTaskQueueStatus")
        self.background_queue_status.setAccessibleName(words.LIBRARY_QUEUE())
        self.background_queue_status.setToolTip(words.LIBRARY_QUEUE_TIP())
        self.background_queue_status.hide()
        filter_bar.addWidget(self.background_queue_status)

        self.clear_inventory_filters_button = QPushButton(words.LIBRARY_CLEAR())
        self.clear_inventory_filters_button.setObjectName("clearInventoryFiltersButton")
        self.clear_inventory_filters_button.setAccessibleName(words.LIBRARY_CLEAR_NAME())
        self.clear_inventory_filters_button.setProperty("kind", "quiet")
        self.clear_inventory_filters_button.setProperty(ICON_KEY_PROPERTY, NO_ACTION_ICON)
        filter_bar.addWidget(self.clear_inventory_filters_button)
        filter_bar.addStretch()

        self.track_details_toggle = QPushButton(words.LIBRARY_DETAILS())
        self.track_details_toggle.setObjectName("libraryDetailsToggle")
        self.track_details_toggle.setCheckable(True)
        self.track_details_toggle.setAccessibleName(words.LIBRARY_SHOW_DETAILS())
        self.track_details_toggle.setToolTip(words.LIBRARY_DETAILS_TIP())
        self.track_details_toggle.toggled.connect(self._show_track_details)
        view_buttons = QHBoxLayout()  # these two stay together when the row wraps
        view_buttons.setSpacing(4)
        view_buttons.addWidget(self.track_details_toggle)
        columns_button = QPushButton(words.LIBRARY_COLUMNS())
        columns_button.setObjectName("libraryColumnsButton")
        columns_button.setAccessibleName(words.LIBRARY_COLUMNS_NAME())
        columns_button.clicked.connect(
            lambda: self.column_menu().exec(
                columns_button.mapToGlobal(QPoint(0, columns_button.height()))
            )
        )
        view_buttons.addWidget(columns_button)
        filter_bar.addLayout(view_buttons)
        layout.addLayout(filter_bar)
        # 0.8.6: the Analytics drill-down's name, on its own row above the table.
        layout.addWidget(self.analytics_filter_chip)

        selection_bar = self._build_selection_bar(callbacks)

        self.inventory_table = inventory_table_factory()
        self.inventory_table.setObjectName("inventoryTable")
        self.inventory_table.setAccessibleName(words.LIBRARY_TABLE())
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
        self.inventory_header.setToolTip(words.LIBRARY_HEADER_TIP())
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
        self.inventory_table.setToolTip(words.LIBRARY_TABLE_TIP())
        self.full_auto_panel = FullAutoDecisionPanel(panel)
        layout.addWidget(self.full_auto_panel, 1)

        self.table_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.table_splitter.setObjectName("libraryTableSplitter")
        self.table_splitter.setChildrenCollapsible(False)
        self.table_splitter.addWidget(self.inventory_table)
        self.track_details = TrackDetailsPanel(callbacks)
        self.track_details.empty_changed.connect(lambda _empty: self._fit_details())
        self.track_details.hide()
        self.table_splitter.addWidget(self.track_details)
        self.table_splitter.setStretchFactor(0, 1)
        self.table_splitter.setStretchFactor(1, 0)
        self._details_width: int | None = None  # the width chosen by hand
        self.table_splitter.splitterMoved.connect(self._details_dragged)
        self.table_splitter.installEventFilter(self)
        layout.addWidget(self.table_splitter, 1)
        layout.addWidget(selection_bar)
        shortcuts = QLabel(words.LIBRARY_SHORTCUTS())
        shortcuts.setObjectName("libraryTrackShortcuts")
        shortcuts.setWordWrap(True)
        footer = QHBoxLayout()
        footer.addWidget(shortcuts, 1)
        from beatneat.ui import messages_full_auto as auto

        self.show_auto = QPushButton(auto.OPEN())
        self.show_auto.hide()
        footer.addWidget(self.show_auto)

        def show_results() -> None:
            self.table_splitter.hide()
            self.show_auto.hide()
            self.full_auto_panel.show()
            panel = self.full_auto_panel
            (panel.queue_table if panel.groups.isHidden() else panel.groups).setFocus()

        def show_songs() -> None:
            self.table_splitter.show()
            self.show_auto.show()
            self.inventory_table.setFocus()

        self.full_auto_panel.opened.connect(show_results)
        self.full_auto_panel.back_button.clicked.connect(show_songs)
        self.show_auto.clicked.connect(show_results)
        self.inventory_paging_hint = QLabel()
        self.inventory_paging_hint.setObjectName("inventoryPagingHint")
        footer.addWidget(self.inventory_paging_hint)
        layout.addLayout(footer)

        self.integrity_status = QLabel(words.LIBRARY_INTEGRITY_NOTE(), panel)
        self.integrity_status.setObjectName("audioIntegrityStatus")
        self.integrity_status.setAccessibleName(words.LIBRARY_INTEGRITY_STATUS())
        self.integrity_status.setWordWrap(True)
        self.integrity_status.hide()
        layout.addWidget(self.integrity_status)

        self.identification_activity_bar = QFrame()
        self.identification_activity_bar.setObjectName("identificationActivityBar")
        self.identification_activity_bar.setAccessibleName(words.LIBRARY_IDENTIFY_CONTROLS())
        activity_layout = QVBoxLayout(self.identification_activity_bar)
        activity_layout.setContentsMargins(12, 8, 12, 8)
        activity_layout.setSpacing(8)
        self.identification_activity_status = QLabel(words.LIBRARY_IDENTIFY_IDLE())
        self.identification_activity_status.setObjectName("identificationActivityStatus")
        self.identification_activity_status.setAccessibleName(words.LIBRARY_IDENTIFY_STATUS())
        self.identification_activity_status.setWordWrap(True)
        activity_layout.addWidget(self.identification_activity_status)
        controls = QHBoxLayout()
        activity_layout.addLayout(controls)
        controls.addStretch()
        controls.addWidget(
            DocumentationLinkButton(
                "deep-research", lambda section: self.documentation_requested.emit(section)
            )
        )

        self.pause_identification_button = QPushButton(words.LIBRARY_PAUSE())
        self.pause_identification_button.setObjectName("pauseIdentificationButton")
        self.pause_identification_button.setAccessibleName(words.LIBRARY_PAUSE_NAME())
        self.pause_identification_button.setToolTip(words.LIBRARY_PAUSE_TIP())
        self.pause_identification_button.clicked.connect(callbacks.toggle_identification_pause)
        controls.addWidget(self.pause_identification_button)

        self.resume_identification_button = QPushButton(words.LIBRARY_RESUME())
        self.resume_identification_button.setObjectName("resumeIdentificationButton")
        self.resume_identification_button.setAccessibleName(words.LIBRARY_RESUME_NAME())
        self.resume_identification_button.setToolTip(words.LIBRARY_RESUME_TIP())
        self.resume_identification_button.clicked.connect(callbacks.resume_identification)
        controls.addWidget(self.resume_identification_button)

        # 0.8.61: Cancel (it asks first) ends after the current file and forgets the files
        # left, so the next research starts over; completed results stay saved. It replaces
        # Stop (now Pause's) and "Cancel now".
        self.cancel_identification_button = QPushButton(words.LIBRARY_CANCEL())
        self.cancel_identification_button.setObjectName("cancelIdentificationButton")
        self.cancel_identification_button.setAccessibleName(words.LIBRARY_CANCEL_RESEARCH())
        self.cancel_identification_button.setToolTip(words.LIBRARY_CANCEL_RESEARCH_TIP())
        self.cancel_identification_button.clicked.connect(callbacks.cancel_identification)
        controls.addWidget(self.cancel_identification_button)
        self.identification_activity_bar.hide()
        layout.addWidget(self.identification_activity_bar)

        # Parented (hidden, in no layout): deleted with the panel, never by Python's collector.
        self.export_status = QLabel("", panel)
        self.export_status.setObjectName("libraryExportStatus")
        self.export_status.setAccessibleName(words.LIBRARY_EXPORT_STATUS())
        self.export_status.hide()
        return panel

    def _build_selection_bar(self, callbacks: LibraryCallbacks) -> QFrame:
        """The actions for the selected tracks: a few buttons, More, and the Recycle Bin."""

        bar = QFrame()
        bar.setObjectName("librarySelectionBar")
        bar.setAccessibleName(words.LIBRARY_ACTIONS())
        bar.setProperty("hasSelection", False)
        # Give the overflow bar a separate line when translated controls may crowd
        # out the selection count or the removal and clear buttons.
        draft_rows = QVBoxLayout(bar) if viewing_draft() else None
        if draft_rows is not None:
            draft_rows.setContentsMargins(12, 8, 8, 8)
            draft_rows.setSpacing(8)
            row = WrappingRowLayout()
            draft_rows.addLayout(row)
        else:
            row = WrappingRowLayout(bar)
            row.setContentsMargins(12, 8, 8, 8)
        row.setSpacing(8)
        self.selection_bar = bar
        self.selection_count_label = QLabel(words.LIBRARY_NO_SELECTION())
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
            words.LIBRARY_IDENTIFY(),
            "identifySelectedButton",
            words.LIBRARY_IDENTIFY_NAME(),
            words.LIBRARY_IDENTIFY_TIP(),
            callbacks.identify_selected,
        )
        self.identify_button.setProperty("kind", "primary")
        self.identify_button.setEnabled(False)
        # Research is an action of the Library: the existing research flow for the selection.
        self.research_button = button(
            words.LIBRARY_RESEARCH(),
            "researchSelectedButton",
            words.LIBRARY_RESEARCH_NAME(),
            words.LIBRARY_RESEARCH_TIP(),
            callbacks.research_selected,
        )
        self.research_button.setEnabled(False)
        self.tag_editor_button = button(
            words.LIBRARY_EDIT_TAGS(),
            "editLibraryTagsButton",
            words.LIBRARY_EDIT_NAME(),
            words.LIBRARY_EDIT_TIP(),
            callbacks.open_tag_editor,
        )
        self.tag_editor_button.setEnabled(False)
        # 0.7.47: the built-in player (one track at a time; library.play uses the same engine).
        self.play_button = button(
            words.LIBRARY_PLAY(),
            "playSelectedTrackButton",
            words.LIBRARY_PLAY_NAME(),
            words.LIBRARY_PLAY_TIP(),
            callbacks.play_selected,
        )
        self.play_button.setEnabled(False)
        self.stop_playback_button = button(
            words.LIBRARY_STOP(),
            "stopPlaybackButton",
            words.LIBRARY_STOP_NAME(),
            words.LIBRARY_STOP_TIP(),
            callbacks.stop_playback,
        )
        self.stop_playback_button.setEnabled(False)
        self.stop_playback_button.setVisible(False)
        self.stop_playback_button.installEventFilter(self)
        self.show_in_review_button = button(
            words.LIBRARY_SHOW_REVIEW(),
            "showInReviewButton",
            words.LIBRARY_SHOW_REVIEW_NAME(),
            words.LIBRARY_SHOW_REVIEW_TIP(),
            callbacks.show_in_review,
        )
        self.show_in_review_button.setEnabled(False)

        self.selection_actions = SelectionActionBar(
            object_name="librarySelectionActions",
            accessible_name=words.LIBRARY_ACTIONS(),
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
        if draft_rows is not None:
            row.addStretch()
            draft_rows.addWidget(self.selection_actions)
        else:
            policy = self.selection_actions.sizePolicy()
            policy.setHorizontalStretch(1)
            self.selection_actions.setSizePolicy(policy)
            row.addWidget(self.selection_actions)
            row.let_shrink(self.selection_actions)

        self.delete_button = button(
            words.LIBRARY_REMOVE_LIBRARY(),
            "deleteLibraryFilesButton",
            words.LIBRARY_REMOVE_LIBRARY_NAME(),
            words.LIBRARY_REMOVE_LIBRARY_TIP(),
            callbacks.delete_selected,
        )
        self.delete_button.setProperty("kind", "remove")
        self.delete_button.setEnabled(False)
        row.addWidget(self.delete_button)
        self.clear_selection_button = button(
            words.LIBRARY_CLEAR_ROWS(),
            "librarySelectionClear",
            words.LIBRARY_CLEAR_ROWS_NAME(),
            words.LIBRARY_CLEAR_ROWS_TIP(),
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
            words.LIBRARY_FINGERPRINT(),
            "fingerprintSelectedButton",
            words.LIBRARY_FINGERPRINT_NAME(),
            words.LIBRARY_FINGERPRINT_TIP(),
            callbacks.fingerprint_selected,
        )
        self.fingerprint_button.setEnabled(False)
        self.deep_research_button = button(
            words.LIBRARY_DEEP(),
            "deepResearchSelectedButton",
            words.LIBRARY_DEEP_NAME(),
            words.LIBRARY_DEEP_TIP(),
            callbacks.deep_research_selected,
        )
        self.deep_research_button.setEnabled(False)
        # As before 0.8.10: Deep research runs from the Research results, not from Library; the
        # button is kept (the window reads it) but belongs to no layout and to no widget. The
        # window holds it, so its deletion parents it first (MainWindow._adopt_parentless_objects)
        # and Qt deletes it with the window, never Python's collector.
        self.deep_research_button.hide()
        self.process_all_button = button(
            words.LIBRARY_PROCESS(),
            "processLibraryButton",
            words.LIBRARY_PROCESS_NAME(),
            words.LIBRARY_PROCESS_TIP(),
            callbacks.process_all,
        )
        self.full_auto_button = button(
            words.LIBRARY_AUTO(),
            "fullAutoProcessButton",
            words.LIBRARY_AUTO_NAME(),
            words.LIBRARY_AUTO_TIP(),
            callbacks.full_auto,
        )
        self.full_auto_button.setProperty("writeAction", True)
        self.full_auto_button.setEnabled(False)
        self.approve_all_button = button(
            words.LIBRARY_APPROVE(),
            "approveAllProposalsButton",
            words.LIBRARY_APPROVE_NAME(),
            words.LIBRARY_APPROVE_TIP(),
            callbacks.approve_all,
        )
        self.approve_all_button.setEnabled(False)
        self.approve_all_button.hide()

        self.audit_button = button(
            words.LIBRARY_AUDIT(),
            "auditSelectedButton",
            words.LIBRARY_AUDIT_NAME(),
            words.LIBRARY_AUDIT_TIP(),
            callbacks.audit_selected,
        )
        self.audit_button.setEnabled(False)
        # 0.7.11: trim a truncated final MPEG frame (integrity "fail") on the selected files.
        self.repair_frames_button = button(
            words.LIBRARY_FRAMES(),
            "repairTruncatedFramesButton",
            words.LIBRARY_FRAMES_NAME(),
            words.LIBRARY_FRAMES_TIP(),
            callbacks.repair_truncated_frames,
        )
        self.repair_frames_button.setProperty("writeAction", True)
        self.repair_frames_button.setEnabled(False)
        # 0.8.x (part D): the lossless audio repairs of the selected files.
        self.repair_duration_header_button = button(
            words.LIBRARY_DURATION(),
            "repairDurationHeaderButton",
            words.LIBRARY_DURATION_NAME(),
            words.LIBRARY_DURATION_TIP(),
            callbacks.repair_duration_headers,
        )
        self.repair_duration_header_button.setProperty("writeAction", True)
        self.repair_duration_header_button.setEnabled(False)
        self.repair_flac_button = button(
            words.LIBRARY_FLAC(),
            "repairFlacButton",
            words.LIBRARY_FLAC_NAME(),
            words.LIBRARY_FLAC_TIP(),
            callbacks.repair_flacs,
        )
        self.repair_flac_button.setProperty("writeAction", True)
        self.repair_flac_button.setEnabled(False)
        # 0.8.64: the MP4 container repair, on its Tools page (the one Tools > Audio files opens).
        self.repair_mp4_container_button = button(
            words.LIBRARY_MP4(),
            "repairMp4ContainersButton",
            words.LIBRARY_MP4_NAME(),
            words.LIBRARY_MP4_TIP(),
            callbacks.open_mp4_container_repair,
        )
        self.repair_mp4_container_button.setProperty("writeAction", True)
        self.repair_mp4_container_button.setEnabled(False)
        self.replace_from_backup_button = button(
            words.LIBRARY_BACKUP(),
            "replaceFromBackupButton",
            words.LIBRARY_BACKUP_NAME(),
            words.LIBRARY_BACKUP_TIP(),
            callbacks.replace_from_backup,
        )
        # The generic repair icon, not the "back" arrow its words would pick.
        self.replace_from_backup_button.setProperty("actionIcon", "action")
        self.replace_from_backup_button.setProperty("writeAction", True)
        self.replace_from_backup_button.setEnabled(False)
        # Format conversion also accepts a folder or filtered Library scope.
        self.convert_lossless_button = button(
            words.LIBRARY_CONVERT(),
            "convertLosslessButton",
            words.LIBRARY_CONVERT_NAME(),
            words.LIBRARY_CONVERT_TIP(),
            callbacks.convert_lossless,
        )
        self.convert_lossless_button.setProperty("writeAction", True)
        self.audio_leveling_button = button(
            words.LIBRARY_LEVEL(),
            "audioLevelingButton",
            words.LIBRARY_LEVEL_NAME(),
            words.LIBRARY_LEVEL_TIP(),
            callbacks.open_audio_leveling,
        )
        self.tempo_key_button = button(
            words.LIBRARY_BPM(),
            "tempoKeyButton",
            words.LIBRARY_BPM_NAME(),
            words.LIBRARY_BPM_TIP(),
            callbacks.open_tempo_key,
        )
        self.release_fill_button = button(
            words.FILL_TITLE(),
            "fillReleaseFieldsButton",
            words.FILL_TITLE(),
            words.FILL_INTRO(),
            callbacks.open_release_fill,
        )
        # 0.9.8: Paste a track list and Copy album details, beside Fill release details.
        self.track_list_button = button(
            words.LIBRARY_PASTE_LIST(),
            "pasteTrackListButton",
            words.PASTE_LIST_TITLE(),
            words.LIBRARY_PASTE_LIST_TIP(),
            callbacks.open_track_list,
        )
        self.track_list_button.setProperty("writeAction", True)
        self.track_list_button.setEnabled(False)
        self.album_details_button = button(
            words.LIBRARY_COPY_DETAILS(),
            "copyAlbumDetailsButton",
            words.COPY_DETAILS_TITLE(),
            words.LIBRARY_COPY_DETAILS_TIP(),
            callbacks.open_album_details,
        )
        self.album_details_button.setProperty("writeAction", True)
        self.album_details_button.setEnabled(False)
        self.why_split_button = button(
            messages_albums.WHY_SPLIT_TITLE(),
            "whySplitButton",
            messages_albums.WHY_SPLIT_TITLE(),
            messages_albums.SPLIT_TIP(),
            callbacks.why_split,
        )
        self.lyrics_button = button(
            words.LIBRARY_LYRICS(),
            "libraryLyricsButton",
            words.LIBRARY_LYRICS_NAME(),
            words.LIBRARY_LYRICS_TIP(),
            callbacks.open_lyrics,
        )
        self.local_lyrics_button = button(
            words.LOCAL_LYRICS_TITLE(),
            "libraryLocalLyricsButton",
            words.LOCAL_LYRICS_TITLE(),
            words.LOCAL_LYRICS_TIP(),
            callbacks.open_local_lyrics,
        )
        # 0.7.71 (part C): a reviewed cover for the selected track, no Review candidate needed.
        self.cover_only_button = button(
            words.LIBRARY_WRITE_COVER(),
            "coverOnlyButton",
            words.LIBRARY_WRITE_COVER_NAME(),
            words.LIBRARY_WRITE_COVER_TIP(),
            callbacks.open_cover_only,
        )
        self.cover_only_button.setProperty("writeAction", True)
        self.cover_only_button.setEnabled(False)

        self.sync_plex_button = button(
            words.LIBRARY_SYNC(),
            "syncPlexButton",
            words.LIBRARY_SYNC_NAME(),
            words.LIBRARY_SYNC_TIP(),
            callbacks.sync_plex,
        )
        self.sync_plex_button.setEnabled(False)
        self.sync_plex_folder_button = button(
            words.LIBRARY_SYNC_FOLDER(),
            "syncPlexFolderButton",
            words.LIBRARY_SYNC_FOLDER_NAME(),
            words.LIBRARY_SYNC_FOLDER_TIP(),
            callbacks.sync_plex_folder,
        )
        self.sync_plex_folder_button.setEnabled(False)
        self.plex_setup_button = button(
            words.LIBRARY_PLEX_SETUP(),
            "openPlexSetupButton",
            words.LIBRARY_PLEX_SETUP_NAME(),
            words.LIBRARY_PLEX_SETUP_TIP(),
            callbacks.open_plex_setup,
        )
        self.plex_setup_button.setProperty("tone", "accent")
        self.plex_setup_button.hide()
        # 0.7.62: Plex artist items whose title or tracks disagree with the tags.
        self.plex_artists_button = button(
            words.LIBRARY_PLEX_ARTISTS(),
            "plexArtistsButton",
            words.LIBRARY_PLEX_ARTISTS_NAME(),
            words.LIBRARY_PLEX_ARTISTS_TIP(),
            callbacks.open_plex_artists,
        )
        # 0.7.44: Plex albums listed more than once under one artist.
        self.album_duplicates_button = button(
            words.LIBRARY_PLEX_ALBUMS(),
            "duplicateAlbumsButton",
            words.LIBRARY_PLEX_ALBUMS_NAME(),
            words.LIBRARY_PLEX_ALBUMS_TIP(),
            callbacks.open_album_duplicates,
        )
        # 0.7.43: folder images Plex shows as the poster of every album in a mixed folder.
        self.folder_art_button = button(
            words.LIBRARY_FOLDER_ART(),
            "folderArtworkButton",
            words.LIBRARY_FOLDER_ART_NAME(),
            words.LIBRARY_FOLDER_ART_TIP(),
            callbacks.open_folder_art,
        )

        # 0.7.46: one exact spelling per artist; run it before Duplicate albums.
        self.artist_names_button = button(
            words.LIBRARY_NAMES(),
            "artistNamesButton",
            words.LIBRARY_NAMES_NAME(),
            words.LIBRARY_NAMES_TIP(),
            callbacks.open_artist_names,
        )
        # 0.7.50: the MusicBrainz release identifiers of the files the tool wrote.
        self.release_ids_button = button(
            words.LIBRARY_RELEASES(),
            "releaseIdsButton",
            words.LIBRARY_RELEASES_NAME(),
            words.LIBRARY_RELEASES_TIP(),
            callbacks.open_release_ids,
        )
        # 0.7.55: credits earlier writes of the tool dropped or joined.
        self.credits_button = button(
            words.LIBRARY_CREDITS(),
            "creditsButton",
            words.LIBRARY_CREDITS_NAME(),
            words.LIBRARY_CREDITS_TIP(),
            callbacks.open_credits,
        )
        # 0.7.57: ID3v1 comments earlier writes of the tool copied into the ID3v2 tag.
        self.comment_frames_button = button(
            words.LIBRARY_COMMENTS(),
            "commentFramesButton",
            words.LIBRARY_COMMENTS_NAME(),
            words.LIBRARY_COMMENTS_TIP(),
            callbacks.open_comment_frames,
        )
        self.duplicate_copies_button = button(
            words.LIBRARY_DUPLICATES(),
            "duplicateCopiesButton",
            words.LIBRARY_DUPLICATES_NAME(),
            words.LIBRARY_DUPLICATES_TIP(),
            callbacks.open_duplicate_copies,
        )

        self.export_button = button(
            words.LIBRARY_EXPORT(),
            "exportLibraryButton",
            words.LIBRARY_EXPORT_NAME(),
            words.LIBRARY_EXPORT_TIP(),
            callbacks.export_library,
        )
        self.import_tags_button = button(
            words.LIBRARY_IMPORT(),
            "libraryImportTagsButton",
            words.LIBRARY_IMPORT_NAME(),
            words.LIBRARY_IMPORT_TIP(),
            callbacks.import_tags,
        )
        # 0.8.x (unreleased; part C): AAC and other audio under an .mp3 name, renamed.
        self.content_mismatch_button = button(
            words.LIBRARY_MISMATCH(),
            "contentMismatchButton",
            words.LIBRARY_MISMATCH_NAME(),
            words.LIBRARY_MISMATCH_TIP(),
            callbacks.open_content_mismatch,
        )
        self.integrity_help_button = button(
            words.LIBRARY_INTEGRITY_HELP(),
            "libraryIntegrityHelpButton",
            words.LIBRARY_INTEGRITY_HELP_NAME(),
            words.LIBRARY_INTEGRITY_HELP_TIP(),
            lambda: self.documentation_requested.emit("audio-integrity"),
        )

        bar = self.selection_actions
        bar.add_group(
            words.LIBRARY_FIND_GROUP(),
            (
                self.fingerprint_button,
                self.process_all_button,
                self.full_auto_button,
                self.approve_all_button,
            ),
        )
        bar.add_group(
            words.LIBRARY_FILES_GROUP(),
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
                self.local_lyrics_button,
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
            words.LIBRARY_TAGS_GROUP(),
            (
                self.release_fill_button,
                self.track_list_button,
                self.album_details_button,
                self.why_split_button,
                self.artist_names_button,
                self.release_ids_button,
                self.credits_button,
                self.comment_frames_button,
                self.duplicate_copies_button,
            ),
        )
        bar.add_group(words.NAV_LIBRARY(), (self.export_button, self.import_tags_button))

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
        menu = QMenu(self)
        menu.setObjectName("libraryColumnMenu")
        from beatneat.ui.local_choices import ColumnSearch, column_choice

        ColumnSearch(menu)
        for position, logical in enumerate((*TRACK_COLUMN_ORDER, *range(DETAIL_COLUMN_COUNT))):
            if position == len(TRACK_COLUMNS):
                menu.addSection(words.LIBRARY_DETAILS())
            title = model.headerData(logical, Qt.Orientation.Horizontal) if model else None
            action = column_choice(menu, self.inventory_table, str(title or logical), logical)
            action.setObjectName(f"libraryColumnAction{logical}")

            action.setEnabled(logical not in (INVENTORY_SELECT_COLUMN, INVENTORY_TITLE_COLUMN))
            action.toggled.connect(
                lambda shown, section=logical: show_column(self.inventory_table, section, shown)
            )
        # 0.8.15: give every column the user resized back to the fit (ui/table_fit.py).
        menu.addSeparator()
        add_fit_action(menu, self.inventory_table)
        action = menu.addAction(words.LIBRARY_INDEX(), self._callbacks.index_custom_tags)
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
            words.LIBRARY_NO_SELECTION() if count == 0 else words.LIBRARY_SELECTED(n=count)
        )
        self.selection_bar.setProperty("hasSelection", count > 0)
        self.clear_selection_button.setEnabled(count > 0)
        style = self.selection_bar.style()
        if style is not None:
            style.unpolish(self.selection_bar)
            style.polish(self.selection_bar)
            style.unpolish(self.identify_button)
            style.polish(self.identify_button)

    def _show_track_details(self, shown: bool) -> None:
        self.track_details.setVisible(shown and self._details_fit())
        self.track_details_toggle.setAccessibleName(
            words.LIBRARY_HIDE_DETAILS() if shown else words.LIBRARY_SHOW_DETAILS()
        )
        self._fit_details()
        self.track_details_toggled.emit(shown)

    def _details_fit(self) -> bool:
        """Whether the list has room for some titles beside the narrowest pane."""

        width = self.table_splitter.width()
        return not self.isVisible() or width >= EMPTY_DETAILS_WIDTH + TRACK_LIST_WIDTH // 2

    def _details_dragged(self, _position: int, _index: int) -> None:
        self._details_width = self.track_details.width()
        if self.inventory_table.width() < TRACK_LIST_WIDTH:
            self._fit_details()

    def _fit_details(self) -> None:
        """The width chosen by hand, else about a quarter of the page. Without a track the pane
        is narrow, and the names in the list get its room. A narrow window takes from the pane
        first: the list keeps the width its titles need."""

        fits = self._details_fit()
        set_action_blocker(self.track_details_toggle, "" if fits else words.LIBRARY_DETAILS_ROOM())
        self.track_details.setVisible(fits and self.track_details_toggle.isChecked())
        if self.track_details.isHidden():
            return
        width = self.table_splitter.width()
        details_width = self._details_width or (
            EMPTY_DETAILS_WIDTH
            if self.track_details.empty
            else (304 if width >= 900 else 236)
            if not self.track_details.multiple.isHidden()
            else min(320, max(280, round(width * 0.27)))
        )
        room = width - self.table_splitter.handleWidth() - TRACK_LIST_WIDTH
        details_width = max(EMPTY_DETAILS_WIDTH, min(details_width, room))
        side = 88 if details_width >= 230 else 60
        self.track_details.cover.setFixedSize(side, side)
        self.table_splitter.setSizes((max(1, width - details_width), details_width))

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
        text = words.LIBRARY_SOURCE(source=source_label(source), label=label)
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
        self.pause_identification_button.setText(
            words.LIBRARY_RESUME() if paused else words.LIBRARY_PAUSE()
        )
        self.pause_identification_button.setAccessibleName(
            words.LIBRARY_RESUME_IDENTIFY() if paused else words.LIBRARY_PAUSE_NAME()
        )
        self.cancel_identification_button.setEnabled(active or resumable)
        self.resume_identification_button.setEnabled(resumable and not active)
