"""The Duplicates workspace: groups, copies and the evidence for the selected group.

0.8.10: the groups of the duplicate-copies audit on the left (song,
artist · N copies · size), the selected group's copies in a stack (the kept copy first) or
one at a time for large groups, why the
copy is kept, and the actions Keep a different copy, Check the bytes match and Remove N copies….
More opens Fingerprint look-alikes, a tool of its own (``ui/look_alikes_page.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from html import escape
from itertools import pairwise
from typing import Any, Final

from PySide6.QtCore import (
    QEvent,
    QLineF,
    QModelIndex,
    QPersistentModelIndex,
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
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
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
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import messages_duplicates as ticks
from beatneat.ui import messages_joined_tools as joined
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON, set_action_icon
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.duplicate_grid import ComparisonGrid
from beatneat.ui.duplicate_history_view import RemovalHistory
from beatneat.ui.duplicate_patterns_view import DuplicatePatternsView
from beatneat.ui.duplicate_step_keys import step_sequences
from beatneat.ui.duplicate_ticks import KeepLabel, PlanDelegate, PlanTable, RemoveTick
from beatneat.ui.duplicate_why_panel import DuplicateWhyPanel
from beatneat.ui.duplicates_presenter import (
    CopyView,
    GroupView,
    copy_heading,
    file_name,
    group_sort_cells,
    group_table_cells,
    list_entry,
    megabytes,
    removal_title,
    summary_text,
    video_note_text,
)
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.page_controls import PageControls
from beatneat.ui.pane_scroll import PaneScroll
from beatneat.ui.table_fit import TableFit, TableFitter
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    SortableHeaderView,
    save_duplicates_preferences,
)
from beatneat.ui.theme import SPACE, table_row_height
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.wrapping_row import WrappingRowLayout


@dataclass(frozen=True, slots=True)
class DuplicatesCallbacks:
    """What the workspace asks of the window."""

    # 0.7.47: Play uses the built-in player (one track at a time); Stop stops it.
    stop_playback: Callable[[], None] = lambda: None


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
        rect.setTop(option.rect.top())
        rect.setHeight(option.rect.height())
        if index.data(CHANGED_ROLE):
            rect.setRight(
                rect.right()
                - QFontMetrics(option.font).horizontalAdvance(ticks.DUP_TICK_BADGE())
                - 22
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
        if index.data(CHANGED_ROLE):
            label = ticks.DUP_TICK_BADGE()
            font = QFont(option.font)
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
            painter.setFont(font)
            metrics = painter.fontMetrics()
            width = metrics.horizontalAdvance(label) + 14
            start = row.title_rect.right() + 10
            if row.artist:
                start += QFontMetrics(option.font).horizontalAdvance(
                    GROUP_ARTIST_SEPARATOR + row.artist
                )
            box = QRect(
                min(start, option.rect.right() - width - 4),
                option.rect.center().y() - 10,
                width,
                20,
            )
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(group_artist_colour(widget))
            painter.drawRoundedRect(box, 9, 9)
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)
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
CHANGED_ROLE = int(Qt.ItemDataRole.UserRole) + 9
GROUP_ID_ROLE = int(Qt.ItemDataRole.UserRole) + 1
GROUP_DETAIL_ROLE = int(Qt.ItemDataRole.UserRole) + 2
GROUP_SORT_ROLE = int(Qt.ItemDataRole.UserRole) + 3


class _Waveform(QWidget):
    def __init__(self, peaks: tuple[float, ...], *, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._peaks = peaks
        self.setObjectName("duplicateWaveform")
        self.setAccessibleName(msg.DUP_CARD_WAVE(name=name))
        self.setToolTip(msg.DUP_CARD_WAVE_TIP())
        self.setFixedHeight(36)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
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


_COPY_FIELDS = {
    entry.text: entry
    for entry in (
        msg.DUP_CARD_FILE,
        msg.DUP_CARD_QUALITY,
        msg.DUP_CARD_LENGTH,
        msg.DUP_CARD_TAGS,
        msg.DUP_CARD_COVER,
        msg.DUP_CARD_DECODED,
        msg.DUP_CARD_SIZE,
    )
}


# What ``CopyCard.build`` makes.
_CARD_PARTS = frozenset(
    {
        "artwork",
        "body",
        "play_button",
        "remove_check",
        "tag_label",
        "values",
        "_cover_difference",
    }
)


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
        self,
        copy: CopyView,
        parent: QWidget | None = None,
        *,
        cover_led: bool = False,
        deferred: bool = False,
    ) -> None:
        super().__init__(parent)
        self.copy = copy
        self.built = False
        self._cover_led = cover_led
        self.paired = False
        self.cover_words = copy.cover
        self.cover_area: int | None = None
        self._cover_loaded = False
        self._selected = False
        self._step = 0
        self.setObjectName("duplicateCopyCard")
        self.setProperty("keep", copy.keep)
        self.setAccessibleName(f"{copy.tag}: {copy.heading}, {copy.file}")
        self.setMinimumWidth(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        if not deferred:
            self.build()

    def __getattr__(self, name: str) -> Any:
        # A large group shows one card at a time: a card's parts are made when they are needed.
        if name in _CARD_PARTS and not self.__dict__.get("built", True):
            self.build()
            return self.__dict__[name]
        raise AttributeError(name)

    def build(self) -> None:
        """Make what the card shows (once)."""

        if self.built:
            return
        self.built = True
        copy, cover_led = self.copy, self._cover_led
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
        self._cover_difference: QLabel | None = None
        self.values: dict[str, QLabel] = {}

        self.remove_check: RemoveTick | None = None
        if copy.removable:
            self.remove_check = RemoveTick(self)
            self.remove_check.setObjectName("duplicateCopyRemoveCheck")
            self.remove_check.show_file(copy.path, not copy.keep, msg.DUP_CARD_REMOVE_CHECK())
            self.remove_check.changed.connect(self.remove_toggled)
            layout.addWidget(self.remove_check)
        self.play_button = QPushButton(msg.DUP_CARD_PLAY(), self)
        self.play_button.setObjectName("duplicateCopyPlayButton")
        self.play_button.setAccessibleName(msg.DUP_CARD_PLAY_FILE(file=copy.file))
        self.play_button.setToolTip(msg.DUP_CARD_PLAY_TIP())
        self.play_button.clicked.connect(lambda: self.play_requested.emit(copy.path))

        if self.paired:
            self._build_header(layout)
            return
        self.body = PaneScroll("duplicateCopyCardBody", self, minimum_height=_CARD_BODY_MINIMUM)
        self.body.setAccessibleName(msg.DUP_CARD_DETAILS(file=copy.file))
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
            caption = _COPY_FIELDS[name]() if name in _COPY_FIELDS else name
            label = self._detail(caption, "duplicateCopyFieldLabel", "caption")
            text = self._detail(value, f"duplicateCopy{name}")
            text.setToolTip(copy.path if name == "File" else value)
            text.setAccessibleName(f"{caption}: {value}")
            grid.addWidget(label, row, 0, Qt.AlignmentFlag.AlignTop)
            cell = QVBoxLayout()
            cell.setSpacing(0)
            cell.addWidget(text)
            if cover_led and (difference := differences.get(name)):
                cell.addWidget(self._detail(difference, "duplicateCopyDifference", "caption"))
            if cover_led and name == "Cover" and copy.compilation:
                self._cover_difference = self._detail(
                    msg.DUP_CARD_COMPILATION(), "duplicateCopyDifference", "caption"
                )
                self._cover_difference.hide()
                cell.addWidget(self._cover_difference)
            if cover_led and copy.deciding_field == name:
                cell.addWidget(self._decision_chip(), 0, Qt.AlignmentFlag.AlignLeft)
            grid.addLayout(cell, row, 1)
            self.values[name] = text
        details.addLayout(grid)
        if cover_led and copy.reason:
            details.addWidget(self._detail(copy.reason, "duplicateCopyReason", "caption"))
        details.addStretch(1)
        self.body.setWidget(content)
        layout.addWidget(self.body, 1)
        footer = QHBoxLayout()
        if not cover_led:
            footer.addWidget(self.play_button)
        footer.addStretch(1)
        if footer.count() > 1:
            layout.addLayout(footer)
        self.mark_selected(self._selected)
        self.set_step(self._step)

    cover_changed = Signal()
    partner_picked = Signal(str)

    def _build_header(self, layout: QVBoxLayout) -> None:
        self.setObjectName("duplicateGridHeader")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(4)
        layout.insertLayout(0, top)
        self.tag_label.setText("✓  " + ticks.DUP_GRID_KEEP())
        self.tag_label.setProperty("typeStyle", "caption")
        self.tag_label.setToolTip(self.copy.tag)
        self.tag_label.setVisible(not self.copy.removable)
        top.addWidget(self.tag_label)
        self.partners = QComboBox(self)
        self.partners.setAccessibleName(ticks.DUP_GRID_CHOOSE())
        self.partners.setMinimumHeight(26)
        self.partners.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.partners.activated.connect(
            lambda index: self.partner_picked.emit(str(self.partners.itemData(index)))
        )
        top.addWidget(self.partners, 1)
        if self.remove_check is not None:
            layout.removeWidget(self.remove_check)
            self.remove_check.setMinimumWidth(0)
            self.remove_check.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            top.addWidget(self.remove_check, 1)
        self.artwork = QLabel(msg.DUP_CARD_COVER_BUSY(), self)
        self.artwork.setObjectName("duplicateCopyArtwork")
        self.artwork.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artwork.setWordWrap(True)
        self.album_box = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.album_box.setSpacing(6)
        self.album_box.addWidget(self.artwork, 0, Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(1)
        for value, name, style in (
            (self.copy.heading, "duplicateCopyHeading", "bodyStrong"),
            (self.copy.file, "duplicateCopyFile", "caption"),
        ):
            label = self._detail(value, name, style)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setWordWrap(True)
            label.setToolTip(self.copy.path)
            names.addWidget(label)
        self.album_box.addLayout(names, 1)
        layout.addLayout(self.album_box)
        controls = QHBoxLayout()
        controls.addWidget(self.play_button)
        set_action_icon(self.play_button, "play", size=14)
        self.play_button.setMinimumHeight(28)
        self.duration = self._detail(self.copy.length, "duplicateDuration", "caption")
        controls.addWidget(self.duration)
        if self.copy.waveform:
            self._add_waveform(controls, cover_led=True)
        else:
            controls.addStretch(1)
        layout.addLayout(controls)
        self.format_label = self._detail(self.copy.format_line, "duplicateCopyFormat", "bodyStrong")
        self.format_label.setContentsMargins(0, 0, 0, 6)
        layout.addWidget(self.format_label)
        layout.addStretch(1)
        self.set_step(self._step)

    def fit_header(self, wide: bool) -> None:
        side = 76 if wide else 64
        if self.artwork is not None:
            self.artwork.setFixedSize(side, side)
        self.album_box.setDirection(
            QBoxLayout.Direction.TopToBottom if wide else QBoxLayout.Direction.LeftToRight
        )
        self.format_label.setVisible(not wide)
        self.duration.setVisible(not wide)

    def set_step(self, number: int) -> None:
        """The copy's key in Step through (0: none), in the words of its Play button."""

        self._step = number
        if self.built:
            text = msg.DUP_CARD_PLAY_N(index=number) if number else msg.DUP_CARD_PLAY()
            self.play_button.setText(text)
            self.play_button.setAccessibleName(f"{text}: {self.copy.file}")

    def mark_selected(self, selected: bool) -> None:
        self._selected = selected
        if not self.built:
            return
        self.tag_label.setText(
            msg.DUP_CARD_SELECTED_TAG(tag=self.copy.tag) if selected else self.copy.tag
        )
        if self.tag_label.isVisible():
            self.tag_label.fit_text()
        self.setAccessibleDescription(msg.DUP_CARD_SELECTED() if selected else "")

    def _detail(self, words: str, name: str, style: str = "body") -> QLabel:
        label = QLabel(words, self)
        label.setObjectName(name)
        label.setProperty("copyCardDetail", True)
        label.setProperty("typeStyle", style)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _decision_chip(self) -> QLabel:
        chip = QLabel(msg.DUP_CARD_DECIDES(), self)
        chip.setObjectName("duplicateCopyDecides")
        chip.setProperty("tone", "accent")
        chip.setProperty("emphasis", "solid")
        chip.setToolTip(self.copy.deciding_fact)
        chip.setAccessibleName(msg.DUP_CARD_DECIDES_FACT(fact=self.copy.deciding_fact))
        return chip

    def _add_cover_header(self, layout: QVBoxLayout, heading: QLabel) -> None:
        self.artwork = QLabel(msg.DUP_CARD_COVER_BUSY(), self)
        self.artwork.setObjectName("duplicateCopyArtwork")
        self.artwork.setAccessibleName(msg.DUP_CARD_READING())
        self.artwork.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artwork.setWordWrap(True)
        side = 76 if self.paired else 104
        self.artwork.setFixedSize(side, side)
        header = QHBoxLayout()
        header.setSpacing(SPACE[3])
        if self.paired:
            if not self.copy.removable:
                layout.addWidget(self.tag_label)
            layout.addWidget(self.artwork, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            header.addWidget(self.artwork, 0, Qt.AlignmentFlag.AlignTop)
        description = QVBoxLayout()
        description.setSpacing(SPACE[1])
        if not self.paired:
            description.addWidget(self.tag_label, 0, Qt.AlignmentFlag.AlignLeft)
        elif self.copy.removable:
            self.tag_label.hide()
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
            words = msg.DUP_CARD_WAVE_MISSING() if peaks == () else msg.DUP_CARD_WAVE_UNKNOWN()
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
            msg.DUP_CARD_LOSSLESS()
            if copy.lossless
            else (
                (
                    msg.DUP_CARD_SCALE(rate=copy.bitrate)
                    if viewing_draft()
                    else msg.DUP_CARD_SCALE.text.format(rate=copy.bitrate)
                )
                if copy.bitrate
                else msg.DUP_CARD_UNKNOWN_RATE()
            )
        )
        bar.setAccessibleName(words)
        bar.setToolTip(words)
        layout.addWidget(bar)

    def set_cover(self, image: QImage | None, words: str, area: int = 0) -> None:
        artwork = self.artwork
        if self._cover_loaded or artwork is None:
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
            artwork.setAccessibleName(msg.DUP_CARD_ART(file=self.copy.file))
        else:
            artwork.setText(words)
            artwork.setAccessibleName(words)
        artwork.setToolTip(words)
        self.cover_words = words
        self.cover_area = area or None
        if self.paired:
            self.cover_changed.emit()
            return
        fact = self.values["Cover"]
        fact.setText(words)
        fact.setAccessibleName(msg.DUP_CARD_ART_WORDS(words=words))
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
        self.setAccessibleName(msg.DUP_CARD_REGION())
        self.view: GroupView | None = None
        self._selected_path: str | None = None
        self._step_mode = False
        self._compact_threshold = 6
        self._compact = False
        self._paired = False
        self._wide_pair = False
        self._scroll_after_fit: tuple[str | None, int | None] | None = None
        self._checking_bytes = False
        self._width_timer = deferred_layout_timer(self, self._fit_cards)
        # 0.8.21: called with each copy's card as it is built (its right-click menu).
        self.card_menu_hook: Callable[[CopyCard], None] | None = None
        outer = QVBoxLayout(self)
        self._comparison_layout = outer
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SPACE[2])

        self.empty_label = QLabel(msg.DUP_CARD_EMPTY(), self)
        self.empty_label.setObjectName("duplicatesEmpty")
        self.empty_label.setWordWrap(True)
        self.empty_label.setTextFormat(Qt.TextFormat.PlainText)
        outer.addWidget(self.empty_label)
        self.clear_filters = QPushButton(msg.DUP_FILTER_CLEAR(), self)
        self.clear_filters.setAccessibleName(msg.DUP_FILTER_CLEAR_TIP())
        self.clear_filters.setMinimumHeight(24)
        self.clear_filters.hide()
        outer.addWidget(self.clear_filters)

        self.title_label = QLabel(self)
        self.title_label.setObjectName("duplicateComparisonTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setProperty("typeStyle", "heading")
        self.title_label.setWordWrap(True)
        heading = QHBoxLayout()
        heading.setSpacing(5)
        outer.addLayout(heading)
        names = QVBoxLayout()
        names.setSpacing(1)
        heading.addLayout(names, 1)
        names.addWidget(self.title_label)
        self.proof_label = QLabel(self)
        self.proof_label.setObjectName("duplicateComparisonProof")
        self.proof_label.setTextFormat(Qt.TextFormat.PlainText)
        self.proof_label.setProperty("typeStyle", "caption")
        self.proof_label.setWordWrap(True)
        names.addWidget(self.proof_label)
        self._partner = ""
        self.previous_copy = QPushButton(self)
        self.next_copy = QPushButton(self)
        for button, label, icon, delta in (
            (self.previous_copy, ticks.DUP_GRID_PREV(), "back", -1),
            (self.next_copy, ticks.DUP_GRID_NEXT(), "forward", 1),
        ):
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setObjectName("duplicateCopyArrow")
            button.setFixedSize(28, 28)
            button.setProperty("actionIcon", icon)
            set_action_icon(button, icon, size=14)
            button.clicked.connect(lambda checked=False, d=delta: self._move_copy(d))
            heading.addWidget(button)

        self.cards_scroll = _FitScrollArea(self)
        self.cards_scroll.setObjectName("duplicateCopiesScroll")
        self.cards_scroll.setAccessibleName(msg.DUP_CARD_COPIES())
        self.cards_scroll.setWidgetResizable(True)
        self.cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.copy_table = self._build_copy_table(table_parent or self)
        self.remember = QCheckBox(table_parent or self)
        self.remember.setMinimumHeight(24)
        self.remember.hide()
        self.hint = QLabel(table_parent or self)
        self.hint.setWordWrap(True)
        self.hint.setProperty("typeStyle", "caption")
        self.hint.hide()
        self.album_table = PlanTable(0, 3, self)
        self.album_table.setAccessibleName(ticks.DUP_TICK_ALBUM())
        self.album_table.setHorizontalHeaderLabels(
            [msg.DUP_CARD_FILE(), msg.DUP_CARD_PLAN(), ticks.DUP_GRID_NUMBER()]
        )
        self.album_table.horizontalHeader().moveSection(2, 0)
        self.album_table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.album_table.verticalHeader().hide()
        self.album_table.setColumnWidth(2, 44)
        self.album_table.setItemDelegateForColumn(1, PlanDelegate(self.album_table))
        album_header = self.album_table.horizontalHeader()
        album_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        album_header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.album_table.setSortingEnabled(True)
        self._album_fitter = TableFitter(self.album_table, TableFit(elastic={0: 5}))
        self.album_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.album_table.toggle_current.connect(self.toggle_current)
        self.album_table.hide()
        outer.addWidget(self.album_table, 1)
        self.cards_host = QWidget(self.cards_scroll.viewport())
        self.cards_host.setObjectName("duplicateCopiesHost")
        self.cards_host.setProperty("stacked", True)
        self.cards_layout = QVBoxLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(6)
        self.grid = ComparisonGrid(self.cards_host)
        self.cards_layout.addWidget(self.grid)
        self.reason = QLabel(self.cards_host)
        self.reason.setWordWrap(True)
        self.reason.setTextFormat(Qt.TextFormat.PlainText)
        self.reason.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.cards_layout.addWidget(self.reason)
        self.cards_layout.addStretch(1)
        self.reasons_scroll = PaneScroll(
            "duplicatesReasonsScroll",
            reasons_parent or self,
            minimum_height=_REASONS_MINIMUM_HEIGHT,
        )
        self.reasons_scroll.setAccessibleName(msg.DUP_CARD_WHY())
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

        self.why = DuplicateWhyPanel(reasons)
        self.why.remove_toggled.connect(self.remove_toggled)
        self.why.settings_requested.connect(self.settings_requested)
        reasons_layout.addWidget(self.why)
        self.analyse_button = QPushButton(msg.DUP_CARD_ANALYSE(), reasons)
        self.analyse_button.setObjectName("duplicateAnalyseAudioButton")
        self.analyse_button.setMinimumHeight(24)
        self.analyse_button.clicked.connect(self.analyse_requested)
        reasons_layout.addWidget(self.analyse_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.waveforms_button = QPushButton(msg.DUP_CARD_WAVES(), reasons)
        self.waveforms_button.setObjectName("duplicateWaveformsButton")
        self.waveforms_button.setToolTip(msg.DUP_CARD_WAVES_TIP())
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
        self.keep_other_button = QPushButton(msg.DUP_CARD_DIFFERENT(), self.footer)
        self.keep_other_button.setObjectName("duplicatesKeepOtherButton")
        self.keep_other_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.keep_other_button.setProperty("menuButton", True)
        self.keep_menu = QMenu(self.keep_other_button)
        self.keep_menu.setObjectName("duplicatesKeepOtherMenu")
        self.keep_other_button.setMenu(self.keep_menu)
        actions.addWidget(self.keep_other_button)
        self.byte_check_button = QPushButton(msg.DUP_CARD_BYTES(), self.footer)
        self.byte_check_button.setObjectName("duplicatesByteCheckButton")
        set_action_icon(self.byte_check_button, "duplicate", size=16)
        self.byte_check_button.setToolTip(msg.DUP_CARD_BYTES_TIP())
        self.byte_check_button.clicked.connect(self.byte_check_requested)
        actions.addWidget(self.byte_check_button)
        self.album_settings = QPushButton(msg.DUP_FORMAT_SETTINGS(), self.footer)
        self.album_settings.hide()
        actions.addWidget(self.album_settings)
        self._byte_result = ""
        self.byte_result_label = QLabel(self.footer)
        self.byte_result_label.setObjectName("duplicatesByteCheckResult")
        self.byte_result_label.setWordWrap(True)
        actions.addStretch(1)
        self.remove_button = QPushButton(msg.DUP_CARD_REMOVE(), self.footer)
        self.remove_button.setObjectName("duplicatesRemoveButton")
        self.remove_button.setProperty("kind", "remove")
        set_action_icon(self.remove_button, "remove", size=16)
        self.remove_button.setToolTip(msg.DUP_CARD_REMOVE_TIP())
        self.remove_button.clicked.connect(self.remove_requested)
        actions.addWidget(self.remove_button)
        self.remove_anyway_button = QPushButton(msg.DUP_CARD_ANYWAY(), self.footer)
        self.remove_anyway_button.setObjectName("duplicateRemoveAnyway")
        self.remove_anyway_button.setProperty("kind", "remove")
        self.remove_anyway_button.setToolTip(msg.DUP_CARD_ANYWAY_TIP())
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

        self.waveforms_button.setText(
            msg.DUP_CARD_WAVES_NARROW(br="\n") if narrow else msg.DUP_CARD_WAVES()
        )

    def _plan_width(self) -> int:
        return max(
            100,
            42
            + max(
                self.fontMetrics().horizontalAdvance(label)
                for label in (msg.DUP_WHY_KEEP(), msg.DUP_CARD_DROP())
            ),
        )

    def _put_tick(
        self, table: QTableWidget, row: int, path: str, keep: bool, selectable: bool
    ) -> None:
        cell = table.item(row, 1)
        if cell is None:
            return
        if selectable:
            tick = RemoveTick(table)
            tick.show_file(path, not keep, msg.DUP_WHY_KEEP() if keep else msg.DUP_CARD_DROP())
            tick.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            tick.changed.connect(self.remove_toggled)
            table.setCellWidget(row, 1, tick)
            tick.setAutoFillBackground(False)
            cell.setData(Qt.ItemDataRole.AccessibleTextRole, tick.accessibleName())
        else:
            keep_label = KeepLabel(table)
            keep_label.setObjectName("duplicatePlanKeep")
            table.setCellWidget(row, 1, keep_label)
            keep_label.setAutoFillBackground(False)
            keep_label.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
            cell.setData(Qt.ItemDataRole.AccessibleTextRole, msg.DUP_WHY_KEEP())

    def toggle_current(self) -> None:
        table = self.album_table if not self.album_table.isHidden() else self.copy_table
        tick = table.cellWidget(table.currentRow(), 1)
        if isinstance(tick, RemoveTick):
            tick.click()

    def _show_ticks(self, view: GroupView | None) -> None:
        self.remember.hide()
        self.hint.hide()
        self.album_table.hide()
        if view is None:
            return
        choices = [(index, copy) for index, copy in enumerate(view.copies, 1) if copy.removable]
        cleared = [i for i, c in choices if c.keep and c.path in view.unticked]
        if view.album_paths:
            self.cards_scroll.hide()
            self.album_table.setColumnWidth(1, self._plan_width())
            # Finish every cell and its path-bound tick before restoring the user's order.
            self.album_table.setSortingEnabled(False)
            self.album_table.setRowCount(len(view.album_paths))
            for row, path in enumerate(view.album_paths):
                cell = QTableWidgetItem(file_name(path))
                cell.setToolTip(path)
                position_cell = QTableWidgetItem()
                position_cell.setData(Qt.ItemDataRole.DisplayRole, row + 1)
                self.album_table.setItem(row, 2, position_cell)
                self.album_table.setItem(row, 0, cell)
                self.album_table.setItem(row, 1, QTableWidgetItem())
                self._put_tick(self.album_table, row, path, bool(cleared), True)
            self.album_table.setSortingEnabled(True)
            self.album_table.show()
        if cleared:
            number = len(view.copies) if view.keep_all else len(cleared)
            label = (
                ticks.DUP_TICK_AGAIN(number=cleared[0])
                if not view.keep_all and len(cleared) == 1
                else ticks.DUP_TICK_THESE(n=number)
            )
            self.remember.setText(label)
            self.remember.setChecked(view.remember)
            self.remember.show()
        if choices:
            self.hint.setText(
                ticks.DUP_TICK_ALBUM()
                if view.album_paths
                else ticks.DUP_TICK_ONCE()
                if view.keep_all
                else ticks.DUP_TICK_SAVE()
                if cleared
                else ticks.DUP_TICK_HINT()
            )
            self.remember.setToolTip(self.hint.text())
            self.remember.setAccessibleDescription(self.hint.text())
            self.hint.setVisible(not (cleared and self.property("shortHints")))

    def _build_copy_table(self, parent: QWidget) -> QTableWidget:
        table = PlanTable(0, 6, parent)
        table.setItemDelegateForColumn(1, PlanDelegate(table))
        table.toggle_current.connect(self.toggle_current)
        table.setObjectName("duplicateCompactCopyTable")
        table.setAccessibleName(msg.DUP_CARD_LIST())
        table.setHorizontalHeaderLabels(
            [
                msg.DUP_CARD_COPY(),
                msg.DUP_CARD_PLAN(),
                msg.DUP_CARD_QUALITY(),
                msg.DUP_CARD_DECODED_SHORT(),
                msg.DUP_CARD_FOLDER(),
                "Plex",
            ]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setWordWrap(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().hide()
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        for column, width in enumerate((64, 105, 117, 105, 180, 89)):
            table.setColumnWidth(column, width)
        header.setMinimumSectionSize(36)
        header.moveSection(header.visualIndex(4), 1)
        header.moveSection(header.visualIndex(2), 2)
        table.setColumnWidth(
            0, max(44, self.fontMetrics().horizontalAdvance(msg.DUP_CARD_COPY()) + 14)
        )
        table.setColumnWidth(1, self._plan_width())
        table.setColumnWidth(2, max(112, self.fontMetrics().horizontalAdvance("MP3 320 kbps") + 22))
        table.setColumnHidden(3, True)
        table.setColumnHidden(5, True)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._copy_fitter = TableFitter(table, TableFit(elastic={4: 5}))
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
        self._paired = bool(self.cards)
        self._compact = len(self.cards) >= self._compact_threshold
        table = self.copy_table
        table.blockSignals(True)
        table.setSortingEnabled(False)
        table.setRowCount(len(self.cards))
        selected = (
            0
            if self._compact
            else next((i for i, c in enumerate(self.cards) if c.copy.removable), 0)
        )
        for row, card in enumerate(self.cards):
            copy = card.copy
            if copy.path == selected_path:
                selected = row
            values = (
                row + 1,
                msg.DUP_CARD_DROP() if not copy.keep else msg.DUP_WHY_KEEP(),
                (copy.quality_short or copy.quality).replace(" · ", " "),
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
            self._put_tick(table, row, copy.path, copy.keep, copy.removable)
        selected_item = table.item(selected, 0)
        table.setSortingEnabled(True)
        if selected_item is not None:
            table.setCurrentItem(selected_item)
        table.blockSignals(False)
        table.setVisible(bool(self.cards))
        table.horizontalScrollBar().setValue(0)
        self.title_label.setText(msg.DUP_PAGE_COMPARE())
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
        bar.setValue(0)

    def _move_copy(self, delta: int) -> None:
        row = self.copy_table.currentRow() + delta
        if 0 <= row < len(self.cards):
            self.copy_table.setCurrentCell(row, 0)

    def _pick_partner(self, path: str) -> None:
        self._partner = path
        self._display_selected_copy(self._copy_index(self.copy_table.currentRow()) or 0)

    def _display_selected_copy(self, selected: int) -> None:
        view = self.view
        album = bool(view and view.album_paths)
        for button in (self.previous_copy, self.next_copy):
            button.setVisible(not album and len(self.cards) > 1)
        if not self.cards or view is None:
            return
        self._wide_pair = self.width() >= 398
        self.previous_copy.setEnabled(self.copy_table.currentRow() > 0)
        self.next_copy.setEnabled(self.copy_table.currentRow() + 1 < len(self.cards))
        right = self.cards[selected]
        partners = [
            c for c in self.cards if c is not right and c.copy.keep and not c.copy.removable
        ]
        left = None
        if self._wide_pair and partners and not self._compact:
            left = next((c for c in partners if c.copy.path == self._partner), None)
            if left is None:
                left = next(
                    (c for c in partners if c.copy.lossless == right.copy.lossless), partners[0]
                )
        if not album:
            for card in (left, right):
                if card is not None:
                    card.build()
                    menu = card.partners
                    menu.clear()
                    menu.setVisible(card is left and len(partners) > 1)
                    if card is left:
                        for c in partners:
                            menu.addItem(c.copy.quality.partition(" · ")[0], c.copy.path)
                            menu.setItemData(
                                menu.count() - 1, c.copy.path, Qt.ItemDataRole.ToolTipRole
                            )
                        menu.setCurrentIndex(partners.index(card))
            self.grid.display(left, right)
            self.reason.setText(right.copy.reason or right.copy.deciding_fact)
            self.reason.setVisible(bool(self.reason.text()))
            self._order_copy_controls()
        right.setAccessibleDescription(msg.DUP_CARD_SELECTED())
        if left:
            left.setAccessibleDescription(ticks.DUP_GRID_KEEP())
        self._set_selected_path(right.copy.path)
        self._set_copy_summary(selected)

    def _set_copy_summary(self, index: int) -> None:
        view = self.view
        if view and view.album_paths:
            self.title_label.setText(
                ticks.DUP_GRID_ALBUM(n=len(view.album_paths))
                if not view.keep_all
                else ticks.DUP_KEPT_ALL()
            )
            self.proof_label.setText(
                f"{copy_heading(view.album_paths[0])} · {megabytes(view.bytes_freed)}"
            )
        elif view:
            self.proof_label.setText(
                ticks.DUP_GRID_POSITION(proof=view.proof, index=index + 1, total=len(view.copies))
            )
        copy = view.copies[index] if view and view.copies else None
        self.why.set_encoding(copy.file if copy else "", copy.encoding_facts if copy else ())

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
        for shown in self.grid.shown:
            self.grid.cells.removeWidget(shown)
        self.grid.shown.clear()
        self.grid.left = self.grid.right = None
        self.view = view
        if changed_group:
            self._partner = ""
            self._show_byte_result("")
        for card in self.cards:
            card.hide()
            card.deleteLater()
        self.cards = []
        empty = view is None
        self.clear_filters.hide()
        self.empty_label.setVisible(empty)
        for widget in (self.title_label, self.proof_label, self.cards_scroll):
            widget.setVisible(not empty)
        self._comparison_layout.setStretch(self._empty_stretch, int(empty))
        self.byte_result_label.setVisible(not empty and bool(self._byte_result))
        self.album_settings.setVisible(bool(view and view.album_decided and not view.removable))
        self.note_label.setVisible(bool(view and view.note))
        override = bool(view and view.open_album_override)
        self.remove_anyway_button.setVisible(override)
        self.remove_button.setVisible(not override)
        self.remove_anyway_button.setEnabled(not busy)
        self._show_ticks(view)
        self.why.show_view(
            None if view is None else view.why,
            same_group=not changed_group,
            choices={c.path: not c.keep for c in view.copies if c.removable} if view else {},
            follows=view.follows if view else "",
        )
        self.analyse_button.setVisible(
            view is not None and any(copy.needs_analysis for copy in view.copies)
        )
        self.waveforms_button.setVisible(
            view is not None and any(copy.waveform is None for copy in view.copies)
        )
        if view is None:
            self._show_copy_table()
            # The actions keep their place (disabled), so the layout never jumps.
            self.byte_availability.hide()
            self._byte_result = ""
            self.byte_result_label.clear()
            self.keep_menu.clear()
            for button in (self.keep_other_button, self.byte_check_button, self.remove_button):
                button.setEnabled(False)
            self.remove_button.setText(msg.DUP_CARD_REMOVE())
            return
        for copy in view.copies:
            card = CopyCard(copy, self.grid, cover_led=True, deferred=True)
            card.paired = True
            card.hide()
            card.cover_changed.connect(self.grid.refresh)
            card.partner_picked.connect(self._pick_partner)
            card.play_requested.connect(self.play_requested)
            card.remove_toggled.connect(self.remove_toggled)
            if self.card_menu_hook is not None:
                # 0.8.21: the copy's right-click menu (ui/track_menu_controller.py).
                self.card_menu_hook(card)
            # 0.8.64: no top alignment: each pane is as tall as the copies' row.
            self.cards.append(card)
        self.set_step_mode(self._step_mode)
        self._show_copy_table(selected_path, scroll_position=scroll_position)
        self.cards_scroll.updateGeometry()
        self.note_label.setTextFormat(
            Qt.TextFormat.RichText if view.changed else Qt.TextFormat.PlainText
        )
        self.note_label.setProperty("changed", view.changed)
        self.note_label.style().unpolish(self.note_label)
        self.note_label.style().polish(self.note_label)
        prefix = escape(ticks.DUP_GRID_CHANGED())
        notice = f"<b>{prefix}</b> {escape(ticks.DUP_GRID_AFTER())}"
        self.note_label.setText(notice if view.changed else view.note)
        self.note_label.setVisible(bool(view.changed or view.note))
        self._fill_keep_menu(view)
        count = sum(1 for copy in view.copies if not copy.keep)
        # A whole-album decision can remove files outside this pair. Wait for its preview
        # before naming a total, while still letting the user request the full check.
        if files_removed is None and not (view.album_decided or view.album_cluster_id):
            files_removed = count
        self.remove_button.setText(
            f"{removal_title(files_removed)}…" if files_removed else msg.DUP_CARD_REMOVE()
        )
        kind = "primary" if view.keep_all else "remove"
        if self.remove_button.property("kind") != kind:
            set_action_icon(self.remove_button, "check" if view.keep_all else "remove", size=16)
            self.remove_button.setProperty("kind", kind)
            self.remove_button.style().unpolish(self.remove_button)
            self.remove_button.style().polish(self.remove_button)
        self.remove_button.setToolTip(
            ticks.DUP_KEPT_ALL() if view.keep_all else msg.DUP_CARD_REMOVE_TIP()
        )
        if view.keep_all:
            self.remove_button.setText(
                ticks.DUP_TICK_BOTH()
                if len(view.copies) == 2
                else ticks.DUP_TICK_ALL(n=len(view.copies))
            )
        self.remove_button.setEnabled(
            (view.keep_all or (view.removable and count > 0)) and not busy
        )
        self._update_byte_action(busy)

    def _order_copy_controls(self) -> None:
        order: list[QWidget] = [
            self.copy_table,
            self.previous_copy,
            self.next_copy,
            self.cards_scroll,
        ]
        for card in self.grid.shown:
            if not card.built:
                continue
            order.append(card.partners)
            if card.remove_check is not None:
                order.append(card.remove_check)
            order.append(card.play_button)
        order.extend(
            (
                self.reasons_scroll,
                *self.why.focus_order(),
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
        if self.view is not None and self.view.group_id == group_id and self._byte_result != text:
            self._show_byte_result(text)

    def _show_byte_result(self, text: str) -> None:
        self._byte_result = text
        self.byte_result_label.setText(text)
        self.byte_result_label.setVisible(bool(text) and self.view is not None)
        self._width_timer.start()

    def set_step_mode(self, enabled: bool) -> None:
        # 0.8.64: the panes fill the height in the split view too, so Step through changes only
        # the Play buttons' words (each copy's number is its key).
        self._step_mode = enabled
        for index, card in enumerate(self.cards, start=1):
            card.set_step(index if enabled else 0)

    def _fill_keep_menu(self, view: GroupView) -> None:
        self.keep_menu.clear()
        if view.album_decided:
            self.keep_other_button.setEnabled(False)
            self.keep_other_button.setToolTip(msg.DUP_CARD_ALBUM())
            return
        self.keep_other_button.setEnabled(len(view.copies) >= 2)
        self.keep_other_button.setToolTip(msg.DUP_CARD_CHOOSE())
        kept = view.copies[0] if view.copies and view.copies[0].keep else None
        for copy in view.copies:
            # A copy already kept (the best copy, or the other format class's) is not offered;
            # a copy kept only because "Remove this copy" is cleared still is.
            if (kept is not None and copy.path == kept.path) or (copy.keep and not copy.removable):
                continue
            action = self.keep_menu.addAction(
                msg.DUP_CARD_KEEP_NAMED(heading=copy.heading, file=copy.file)
            )
            action.setObjectName("duplicatesKeepCopyAction")
            action.setData(copy.path)
            action.setToolTip(copy.path)
            action.triggered.connect(
                lambda _checked=False, path=copy.path: self.keep_chosen.emit(path)
            )
        if kept is not None and kept.chosen_by_user:
            self.keep_menu.addSeparator()
            back = self.keep_menu.addAction(msg.DUP_CARD_RANKED())
            back.setObjectName("duplicatesKeepRankedAction")
            back.triggered.connect(lambda: self.keep_chosen.emit(""))

    def set_busy(self, busy: bool, *, checking_bytes: bool) -> None:
        self._checking_bytes = checking_bytes
        self.remove_anyway_button.setEnabled(not busy)
        if self.view is not None:
            count = sum(1 for copy in self.view.copies if not copy.keep)
            self.remove_button.setEnabled(
                (self.view.keep_all or (self.view.removable and count > 0)) and not busy
            )
        self._update_byte_action(busy)

    def _update_byte_action(self, busy: bool) -> None:
        if self._checking_bytes:
            reason = msg.DUP_CARD_WAIT_BYTES()
        elif busy:
            reason = msg.DUP_CARD_WAIT_WRITE()
        elif self.view is None or len(self.view.copies) < 2:
            reason = msg.DUP_CARD_PICK()
        else:
            reason = ""
        self.byte_check_button.setEnabled(not reason)
        self.byte_check_button.setToolTip(reason or msg.DUP_CARD_BYTES_TIP())
        self.byte_availability.setText(reason)
        self.byte_availability.setVisible(bool(reason) and self.view is not None)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def _fit_cards(self) -> None:
        if self._paired and self._wide_pair != (self.width() >= 398):
            self._display_selected_copy(self._copy_index(self.copy_table.currentRow()) or 0)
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
EMPTY_TEXT = msg.DUP_PAGE_INTRO.text
COMPARE_TOOLTIP = msg.DUP_PAGE_READ_TIP.text
PAUSED_COMPARE_TOOLTIP = msg.DUP_PAGE_PAUSED_TIP.text
_GROUP_COLUMNS = (
    msg.DUP_PAGE_SONG,
    msg.DUP_PAGE_COUNT,
    msg.DUP_PAGE_KEEPS,
    msg.DUP_PAGE_REMOVES,
    msg.DUP_PAGE_DECIDED,
    msg.DUP_PAGE_MOVES,
    msg.DUP_PAGE_FREES,
)


class DuplicatesWorkspace(QWidget):
    """Groups and copies, the selected copy, and why it was recommended.

    The groups come from the duplicate-copies audit (``library.duplicates.audit``); a removal goes
    through ``library.duplicates.remove`` unchanged (the ranking, the Plex carry, the Recycle Bin
    or managed recovery, Undo by run). Fingerprint look-alikes stay one click away under More.
    """

    documentation_requested = Signal(str)
    group_selected = Signal(str)
    compare_more_requested = Signal()
    compare_previous_requested = Signal()
    refresh_requested = Signal()
    tool_requested = Signal(str)
    look_alikes_requested = Signal()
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
        self.setAccessibleName(msg.DUP_PAGE_WORKSPACE())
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
        title = QLabel(msg.NAV_DUPLICATES(), self)
        title.setObjectName("duplicatesTitle")
        title.setAccessibleName(msg.DUP_PAGE_WORKSPACE())
        header.addWidget(title)
        self.tabs = QTabBar(self)
        self.tabs.setObjectName("duplicatesTabs")
        self.tabs.setAccessibleName(msg.DUP_PAGE_DECISIONS())
        self.tabs.setExpanding(False)
        # In the title row the tabs need no base line across the page.
        self.tabs.setDrawBase(False)
        self.tabs.addTab(msg.DUP_PAGE_GROUPS())
        self.tabs.addTab(msg.DUP_PAGE_PAST())
        header.addWidget(self.tabs)
        self.header_text = QWidget(self)
        self.header_text.setObjectName("duplicatesHeaderText")
        header_lines = QVBoxLayout(self.header_text)
        header_lines.setContentsMargins(0, 0, 0, 0)
        header_lines.setSpacing(0)
        # 0.9.10: before a comparison there is nothing to count; "0 groups" stood beside the tab's
        # number of groups.
        self.summary_label = QLabel(self.header_text)
        self.summary_label.hide()
        self.summary_label.setObjectName("duplicatesSummary")
        self.summary_label.setWordWrap(True)
        self.summary_label.setMinimumWidth(0)
        header_lines.addWidget(self.summary_label)
        self.status_label = QLabel(msg.DUP_PAGE_NOT_YET(), self.header_text)
        self._not_compared = True  # the status still says that nothing was compared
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
        self.compare_again_button = QPushButton(msg.DUP_PAGE_COMPARE(), self)
        self.compare_again_button.setObjectName("duplicatesCompareAgainButton")
        set_action_icon(self.compare_again_button, "duplicate", size=16)
        self.compare_again_button.setToolTip(msg.DUP_PAGE_READ_TIP())
        self.compare_again_button.clicked.connect(self.refresh_requested)
        header.addWidget(self.compare_again_button)
        # 0.8.21: a push button with a menu, the size of Compare again beside it.
        self.more_button = QPushButton(msg.DUP_PAGE_MORE(), self)
        self.more_button.setObjectName("duplicatesMoreButton")
        self.more_button.setProperty("menuButton", True)
        self.more_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.more_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        set_action_icon(self.more_button, "caret-down", size=14)
        self.more_button.setAccessibleName(msg.DUP_PAGE_MORE_TOOLS())
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName("duplicatesMoreMenu")
        self.more_menu.setToolTipsVisible(True)
        self.more_button.setMenu(self.more_menu)
        self._fill_more_menu()
        self.more_menu.aboutToShow.connect(self._fill_more_menu)
        header.addWidget(self.more_button)
        heading.addLayout(header)
        self._summary_row = QHBoxLayout()
        self._summary_row.setSpacing(SPACE[2])
        heading.addLayout(self._summary_row)
        layout.addLayout(heading)
        from beatneat.ui.joined_tool_parts import duplicate_parts

        self.parts = duplicate_parts(self, 0, self.look_alikes_requested.emit)
        header.insertWidget(2, self.parts)
        self.print_row = QWidget(self)
        prints = QHBoxLayout(self.print_row)
        prints.setContentsMargins(0, 0, 0, 0)
        self.print_note = QLabel(self.print_row)
        self.print_note.setWordWrap(True)
        self.print_note.setMinimumWidth(0)
        self.print_button = QPushButton(self.print_row)
        self.print_button.setObjectName("duplicatesMissingPrints")
        prints.addWidget(self.print_note, 1)
        prints.addWidget(self.print_button)
        self.print_row.hide()
        layout.addWidget(self.print_row)
        self.last_row = QWidget(self)
        last = QHBoxLayout(self.last_row)
        last.setContentsMargins(0, 0, 0, 0)
        self.last_removal = QLabel(self.last_row)
        self.last_removal.setMinimumWidth(0)
        last.addWidget(self.last_removal)
        self.last_undo = QPushButton(msg.DUP_HISTORY_UNDO(), self.last_row)
        last.addWidget(self.last_undo)
        last.addStretch()
        self.last_row.hide()
        layout.addWidget(self.last_row)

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
        self.video_note_button = QPushButton(msg.DUP_PAGE_SHOW(), self.video_note_row)
        self.video_note_button.setObjectName("duplicatesVideoNoteButton")
        self.video_note_button.setProperty("kind", "quiet")
        self.video_note_button.setAccessibleName(msg.DUP_PAGE_SHOW_VIDEO())
        self.video_note_button.setToolTip(msg.DUP_PAGE_VIDEO_FILTER())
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
        stop_preview = QPushButton(msg.DUP_PAGE_STOP(), self.playback_row)
        stop_preview.setObjectName("duplicatePatternStopPlayback")
        stop_preview.clicked.connect(callbacks.stop_playback)
        playback.addWidget(stop_preview)
        self.playback_row.hide()
        layout.addWidget(self.playback_row)
        # While the copies are compared (seconds on a large library): busy while the library is
        # read, then how many look-alike groups are compared (0.8.10).
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setObjectName("duplicatesProgress")
        self.progress_bar.setAccessibleName(msg.DUP_PAGE_PROGRESS())
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMaximumHeight(6)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)
        self.error_banner = QLabel(self)
        self.error_banner.setObjectName("duplicatesErrorBanner")
        self.error_banner.setProperty("tone", "danger")
        self.error_banner.setWordWrap(True)
        self.error_banner.hide()
        self.shown_error = ""  # what ``set_status`` was given last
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
        self.recheck = QPushButton(msg.DUP_HISTORY_RECHECK(), self.past_removals)
        self.recheck.setCheckable(True)
        self.recheck.toggled.connect(self._toggle_removals)
        self.removals = RemovalHistory(self.past_removals)
        self.past_removals_layout.addWidget(self.removals, 1)
        self.past_removals_layout.addWidget(self.recheck, 0, Qt.AlignmentFlag.AlignLeft)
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
        if self.group_pager.property("singlePage"):
            self.group_pager.hide()
        compact = self.width() < 1040
        if self.comparison.property("shortHints") != compact:
            self.comparison.setProperty("shortHints", compact)
            if not self.comparison.remember.isHidden():
                self.comparison.hint.setVisible(not compact)
        if not self._view_state.vertical:
            # Leave the first three groups in view even at the larger text sizes.
            height = self.group_splitter.height() - self.group_splitter.handleWidth()
            groups = self.group_list
            rows = 3 if compact else 6
            top = (
                groups.horizontalHeader().height()
                + rows * groups.verticalHeader().defaultSectionSize()
                + 6
            )
            if not self.group_pager.isHidden():
                top += self.group_pager.sizeHint().height() + SPACE[2]
            if not narrow:
                top += (
                    max(
                        self._group_label.sizeHint().height(),
                        self._columns_button.sizeHint().height(),
                    )
                    + SPACE[2]
                    + 6
                )
            # Layout requests caused by dragging the divider must not move it back.
            fit = (height, top)
            if height > top and self.group_splitter.property("fittedSizes") != fit:
                self.group_splitter.setProperty("fittedSizes", fit)
                self.group_splitter.setSizes((top, height - top))
        if (
            not self._view_state.horizontal
            and self.copies_splitter.property("compactFit") != compact
        ):
            self.copies_splitter.setProperty("compactFit", compact)
            self.copies_splitter.setSizes((372, 260, 196) if compact else (440, 434, 286))
        if narrow != was_narrow:
            self.comparison.fit_reasons(narrow)
            size_label = self.group_pager.findChild(QLabel, "pageControlsSizeLabel")
            if size_label is not None:
                size_label.setText(msg.DUP_PAGE_ROWS() if narrow else msg.DUP_PAGE_PAGE_ROWS())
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
            previous = self.more_button if beside_summary else self.patterns.search
            QWidget.setTabOrder(previous, self._columns_button)

    @property
    def session_factory(self) -> SessionFactory:
        return self._session_factory

    def _toggle_removals(self, checked: bool) -> None:
        self.removals.setVisible(not checked)
        self.recheck.setText(msg.DUP_HISTORY_BACK() if checked else msg.DUP_HISTORY_RECHECK())
        if not checked:
            self.removals.requested.emit(0)

    def _decision_page(self, index: int) -> None:
        self.decision_pages.setCurrentIndex(index)
        for widget in (self.status_label, self.compare_again_button):
            widget.setVisible(index == 0)
        self.summary_label.setVisible(index == 0 and bool(self.summary_label.text()))
        self.video_note_row.setVisible(index == 0 and bool(self.video_note.text()))
        if index == 1:
            self.recheck.setChecked(False)
            self.removals.requested.emit(0)
            self.past_removals_requested.emit()

    def set_tab_count(self, index: int, count: int) -> None:
        if (
            index == 0
            and self.copies_pages.currentWidget() == self.empty_state
            and count
            and self._not_compared
        ):
            self.status_label.setText(msg.DUP_CHECK_FIRST(n=count))
        label = msg.DUP_PAGE_GROUPS() if index == 0 else msg.DUP_PAGE_PAST()
        self.tabs.setTabText(index, f"{label}  {display_number(count)}" if count else label)

    def _fill_more_menu(self) -> None:
        menu = self.more_menu
        menu.clear()
        entries = (
            (
                "look_alikes",
                msg.DUP_PAGE_LOOK(),
                "duplicatesLookAlikesAction",
                msg.DUP_PAGE_LOOK_TIP(),
            ),
            (
                "broken_albums",
                msg.DUP_PAGE_BROKEN(),
                "duplicatesBrokenAlbumsAction",
                msg.DUP_PAGE_BROKEN_TIP(),
            ),
            (
                "repair_playlists",
                msg.DUP_PAGE_REPAIR(),
                "duplicatesRepairPlaylistsAction",
                msg.DUP_PAGE_REPAIR_TIP(),
            ),
            # 0.8.36 part DQ: the re-audit's swap proposals.
            (
                "past_removals",
                msg.DUP_PAGE_PAST_REVIEW(),
                "duplicatesPastRemovalsAction",
                msg.DUP_PAGE_PAST_TIP(),
            ),
        )
        for key, text, name, tooltip in entries:
            action = menu.addAction(text)
            action.setObjectName(name)
            action.setToolTip(tooltip)
            if key == "look_alikes":
                action.triggered.connect(lambda: self.look_alikes_requested.emit())
            else:
                action.triggered.connect(
                    lambda _checked=False, chosen=key: self.tool_requested.emit(chosen)
                )

        if hasattr(self, "patterns") and self.patterns.isVisibleTo(self):
            menu.addSeparator()
            self.patterns.action_bar.add_overflow_actions(menu)

    def _build_empty_state(self, parent: QWidget) -> QWidget:
        """Before the first comparison of the session: what Compare does and how long it takes."""

        panel = QFrame(parent)
        panel.setObjectName("duplicatesEmptyState")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(24, 32, 24, 24)
        layout.setSpacing(12)
        heading = QLabel(msg.DUP_PAGE_HEADING(), panel)
        heading.setObjectName("duplicatesEmptyTitle")
        heading.setProperty("typeStyle", "heading")
        layout.addWidget(heading)
        self.empty_text = QLabel(msg.DUP_PAGE_INTRO(), panel)
        self.empty_text.setObjectName("duplicatesEmptyText")
        self.empty_text.setWordWrap(True)
        self.empty_text.setMaximumWidth(640)
        layout.addWidget(self.empty_text)
        actions = QHBoxLayout()
        self.compare_button = QPushButton(msg.DUP_PAGE_COMPARE(), panel)
        self.compare_button.setObjectName("duplicatesCompareButton")
        self.compare_button.setProperty("emphasis", "primary")
        self.compare_button.setToolTip(msg.DUP_PAGE_COMPARE_TIP())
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
        self.patterns.action_bar.external_menu = True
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
        group_label = self._group_label = QLabel(msg.DUP_PAGE_GROUPS(), groups_panel)
        group_label.setProperty("typeStyle", "heading")
        group_header.addWidget(group_label, 1)
        columns_button = self._columns_button = QPushButton(msg.DUP_PAGE_COLUMNS(), groups_panel)
        columns_button.setObjectName("duplicateGroupColumns")
        columns_button.setAccessibleName(msg.DUP_PAGE_COLUMNS_TIP())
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
        self.group_model.setHorizontalHeaderLabels([column() for column in _GROUP_COLUMNS])
        self.group_sort = QSortFilterProxyModel(self)
        self.group_sort.setSourceModel(self.group_model)
        self.group_sort.setSortRole(GROUP_SORT_ROLE)
        self.group_sort.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.group_list = QTableView(groups_panel)
        self.group_list.setObjectName("duplicateGroupsList")
        self.group_list.setAccessibleName(msg.DUP_PAGE_GROUPS())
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
        heading.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        heading.setMinimumSectionSize(40)
        heading.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        heading.setSortIndicatorClearable(True)
        heading.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        heading.setToolTip(msg.DUP_PAGE_SORT())
        self.group_list.setSortingEnabled(True)
        hidden = self._view_state.hidden_columns
        for column in _GROUP_SECONDARY_COLUMNS if hidden is None else hidden:
            self.group_list.setColumnHidden(column, True)
        self.group_preferences = PersistentTableBehavior(
            self.group_list,
            self._session_factory,
            table_id=_GROUP_LIST_ID,
            column_ids=tuple(column.text for column in _GROUP_COLUMNS),
            default_widths=_GROUP_DEFAULT_WIDTHS,
            default_sort_column=-1,
            remember_order=True,
            default_page_size=_GROUP_PAGE_SIZE,
            fit=TableFit(
                elastic={0: 8, 2: 6, 3: 6, 4: 7},
                compact={1: "0000", 5: msg.DUP_PAGE_READ_PREVIEW(), 6: "000.0 MB"},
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
        self.compare_previous_button = QPushButton(msg.DUP_PAGE_PREV(), groups_panel)
        self.compare_previous_button.setObjectName("duplicatesPreviousPageButton")
        self.compare_previous_button.clicked.connect(self.compare_previous_requested)
        self.compare_previous_button.hide()
        pager.addWidget(self.compare_previous_button)
        self.compare_more_button = QPushButton(msg.DUP_PAGE_MORE_GROUPS(), groups_panel)
        self.compare_more_button.setObjectName("duplicatesCompareMoreButton")
        self.compare_more_button.setToolTip(msg.DUP_PAGE_NEXT_GROUPS())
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
        self.copy_label = QLabel(msg.DUP_CARD_COPIES(), copy_panel)
        self.copy_label.setProperty("typeStyle", "heading")
        self.copy_label.setTextFormat(Qt.TextFormat.PlainText)
        self.copy_label.setMinimumWidth(0)
        self.copy_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.copy_label.setWordWrap(False)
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
        selected_layout.setContentsMargins(7, 0, 1, 0)
        selected_layout.setSpacing(SPACE[2])
        self.step_bar = QWidget(compared)
        steps = WrappingRowLayout(self.step_bar)
        steps.setContentsMargins(0, 0, 0, 0)
        position = QHBoxLayout()
        steps.addLayout(position)
        steps.addStretch()
        step_layout = WrappingRowLayout()
        steps.addLayout(step_layout)
        self.step_back = QPushButton(msg.DUP_PAGE_BACK(), self.step_bar)
        self.step_back.setObjectName("duplicateStepBack")
        self.step_back.setToolTip(msg.DUP_PAGE_BACK_TIP())
        self.step_back.clicked.connect(lambda: self.step_action_requested.emit("back"))
        position.addWidget(self.step_back)
        self.step_status = QLabel(self.step_bar)
        self.step_status.setObjectName("duplicateStepPosition")
        position.addWidget(self.step_status)
        # 0.8.59: the keys follow Review's (ui/duplicate_step_keys.py): A approves the
        # suggestion, S skips, J and P move, U undoes.
        self.step_keep = QPushButton(msg.DUP_PAGE_KEEP(), self.step_bar)
        self.step_keep.setObjectName("duplicateStepKeep")
        self.step_keep.setProperty("keyHint", "A")
        self.step_keep.setToolTip(msg.DUP_PAGE_KEEP_TIP())
        self.step_keep.clicked.connect(lambda: self.step_action_requested.emit("keep"))
        step_layout.addWidget(self.step_keep)
        self.step_skip = QPushButton(msg.DUP_PAGE_SKIP(), self.step_bar)
        self.step_skip.setObjectName("duplicateStepSkip")
        self.step_skip.setProperty("keyHint", "S")
        self.step_skip.setToolTip(msg.DUP_PAGE_SKIP_TIP())
        self.step_skip.clicked.connect(lambda: self.step_action_requested.emit("skip"))
        step_layout.addWidget(self.step_skip)
        self.step_exclude = QPushButton(msg.DUP_PAGE_EXCLUDE(), self.step_bar)
        self.step_exclude.setObjectName("duplicateStepNotDuplicates")
        self.step_exclude.setProperty("keyHint", "N")
        self.step_exclude.setToolTip(msg.DUP_PAGE_EXCLUDE_TIP())
        self.step_exclude.clicked.connect(lambda: self.step_action_requested.emit("exclude"))
        step_layout.addWidget(self.step_exclude)
        self.step_apply = QPushButton(msg.DUP_CARD_PREVIEW_ZERO(), self.step_bar)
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
        self.comparison.clear_filters.clicked.connect(self.patterns.clear_filters)
        self.comparison.copy_selected.connect(self._describe_copy_list)
        self.comparison.why.set_steps_open(self._view_state.steps_open)
        self.comparison.why.steps_toggled.connect(self._remember_steps)
        selected_layout.addWidget(self.comparison, 1)
        copy_layout.addWidget(self.comparison.copy_table, 1)
        copy_layout.addWidget(self.comparison.remember)
        copy_layout.addWidget(self.comparison.hint)
        self._step_shortcuts = []
        # 0.8.59: the same key does the same thing as in Review (ui/duplicate_step_keys.py).
        for key, action in step_sequences():
            shortcut = QShortcut(QKeySequence(key), compared)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setEnabled(False)
            shortcut.activated.connect(lambda step=action: self.step_action_requested.emit(step))
            self._step_shortcuts.append(shortcut)
        self.group_splitter.setSizes(self._view_state.vertical or (215, 320))
        self.group_splitter.splitterMoved.connect(self._remember_vertical_split)
        self.copies_splitter.addWidget(self.group_splitter)
        self.copies_splitter.addWidget(selected_panel)
        self.copies_splitter.addWidget(self.comparison.reasons_scroll)
        # The middle pane starts at least as wide as the buttons under the panes need.
        selected_panel.setMinimumWidth(self.comparison.footer.minimumSizeHint().width())
        self.copies_splitter.setSizes(self._view_state.horizontal or (450, 410, 275))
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

    def _remember_steps(self, opened: bool) -> None:
        self._view_state = replace(self._view_state, steps_open=opened)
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
        self.copy_label.setText(
            msg.DUP_PAGE_COPIES(title=view.title) if view else msg.DUP_CARD_COPIES()
        )
        if view:
            count = sum(not copy.keep for copy in view.copies)
            self.copy_count.setText(
                ticks.DUP_TICK_COUNTS(
                    keep=len(view.copies) - count, remove=count, size=megabytes(view.bytes_freed)
                )
                if count
                else ticks.DUP_TICK_ZERO(keep=len(view.copies))
            )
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
        status = msg.DUP_PAGE_DONE() if done else msg.DUP_PAGE_POSITION(row=row + 1, total=total)
        self.step_status.setText(status)
        self.step_status.setToolTip(msg.DUP_PAGE_KEYS() + " " + ticks.DUP_TICK_STEP())
        self.step_keep.setEnabled(not done)
        self.step_skip.setEnabled(not done)
        self.step_exclude.setEnabled(not done)
        self.step_apply.setText(msg.DUP_PAGE_PREVIEW(n=decisions))
        self.step_apply.setEnabled(decisions > 0)

    def show_compared(self, compared: bool) -> None:
        """The groups and their comparison once a comparison finished; else the empty state."""

        self.copies_pages.setCurrentWidget(self.compared_view if compared else self.empty_state)

    def set_comparing(self, comparing: bool, *, compared: bool, paused: bool = False) -> None:
        """While the copies are compared, Compare is unavailable; the buttons' words follow
        whether this session already compared. 0.8.61: Compare asks whether to continue a paused
        comparison; Cancel is the shared bar's."""

        words = msg.DUP_PAGE_AGAIN() if compared else msg.DUP_PAGE_COMPARE()
        self.compare_again_button.setText(f"{words}…" if paused and not comparing else words)
        self.compare_again_button.setEnabled(not comparing)
        self.compare_again_button.setToolTip(
            msg.DUP_PAGE_PAUSED_TIP() if paused else msg.DUP_PAGE_READ_TIP()
        )
        self.compare_button.setEnabled(not comparing)
        self.compare_button.setText(
            msg.DUP_PAGE_COMPARING()
            if comparing
            else msg.DUP_PAGE_ASK_COMPARE()
            if paused
            else msg.DUP_PAGE_COMPARE()
        )

    def update_plan(self, row: int, item: Mapping[str, Any], changed: bool) -> None:
        entry = self.group_model.item(row, 0)
        if entry is None or entry.data(GROUP_ID_ROLE) != item["group_id"]:
            return
        title, artist = list_entry(item, artist_only=True)
        detail = f"{artist} · {ticks.DUP_TICK_BADGE()}" if changed else artist
        entry.setData(artist, GROUP_DETAIL_ROLE)
        entry.setData(changed, CHANGED_ROLE)
        entry.setData(f"{title}, {detail}", Qt.ItemDataRole.AccessibleTextRole)
        cells = group_table_cells(item)
        _, count, canonical = group_sort_cells(item, title, cells)
        for column, (text, value) in enumerate(
            zip(cells, (count, *canonical, item.get("bytes_freed", 0)), strict=True), 1
        ):
            cell = self.group_model.item(row, column)
            cell.setText(text)
            cell.setToolTip(text)
            cell.setData(value, GROUP_SORT_ROLE)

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
        self.summary_label.setVisible(self.tabs.currentIndex() == 0)
        self.group_list.selectionModel().blockSignals(True)
        self.group_model.removeRows(0, self.group_model.rowCount())
        selected_row = 0
        for row, item in enumerate(items):
            title, detail = list_entry(item, artist_only=True)
            entry = QStandardItem(title)
            entry.setData(str(item.get("group_id") or ""), GROUP_ID_ROLE)
            entry.setData(detail, GROUP_DETAIL_ROLE)
            table_cells = group_table_cells(item)
            sort_title, count, canonical = group_sort_cells(item, title, table_cells)
            entry.setData(sort_title, GROUP_SORT_ROLE)
            entry.setData(f"{title}, {detail}", Qt.ItemDataRole.AccessibleTextRole)
            entry.setToolTip(f"{title} — {detail}")
            entry.setEditable(False)
            cells = [entry]
            bytes_freed = item.get("bytes_freed") if item.get("removable") else None
            sort_values = (
                count,
                *canonical,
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
        self.compare_more_button.setText(
            msg.DUP_PAGE_NEXT() if page_offset is not None else msg.DUP_PAGE_MORE_GROUPS()
        )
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
            self.comparison.empty_label.setText(msg.DUP_PAGE_NONE())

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
        self._not_compared = False
        self.status_label.setText(text)
        self.shown_error = error or ""
        self.error_banner.setText(self.shown_error)
        self.error_banner.setVisible(bool(error))

    def set_missing_prints(self, waiting: int | None, seconds: float | None) -> None:
        from beatneat.ui.review_handoff_card import time_text

        self.print_button.setVisible(waiting is not None)
        self.print_row.setVisible(waiting != 0)
        if waiting is None:
            self.print_note.setText(joined.COUNTING())
            return
        note = msg.DUP_PRINT_GAP(n=waiting) if waiting else ""
        if waiting and seconds:
            note += " " + msg.DUP_PRINT_TIME(time=time_text(seconds * waiting))
        self.print_note.setText(note)
        self.print_button.setText(msg.DUP_MISSING_PRINTS(n=waiting))
        self.print_button.setAccessibleDescription(note)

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
