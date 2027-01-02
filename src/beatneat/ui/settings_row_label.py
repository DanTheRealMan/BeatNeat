"""Lay out the title, help and captions in a Settings form's label column.

Each part has its own place: the title, with the info button at its right; then the "Changed
from profile" mark and its Reset on a line of their own (Reset under the chip when the two do not
fit); then the summary and the badges. Every text wraps at the column's width and the row grows,
so nothing paints over anything else at any width or Text size.

0.8.60: a setting used only while another one is on hangs from it: its label is indented by
``BRANCH_INDENT`` per level (``SettingsRowLabel.set_branch``), and the connector (a line down from
under the parent, an elbow to each child's name) is painted in the names column by its form
(``paint_branches``, from the rows' geometry, measured once per layout).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QLineF, QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QLayout, QLayoutItem, QSizePolicy, QWidget

_HEADING_GAP = 6
_ROW_GAP = 2
# 0.8.60: a dependent setting's indent per level, where its connector runs (from the names
# column's left edge) and the length of the elbow to its name.
BRANCH_INDENT = 22
BRANCH_X = 9
BRANCH_ELBOW = 11
# The label property that holds a row's level (0: not a dependent).
BRANCH_DEPTH_PROPERTY = "settingsBranchDepth"
# A caption that wraps within the names column whatever its width (a choice list's bullet lines):
# the column's natural width leaves it out.
NATURAL_WIDTH_IGNORED = "settingsNaturalWidthIgnored"
# 0.8.61: a row's description when the row has no setting of its own (no info button gives it
# one): the title label's text property, shown as the row's caption under its name.
ROW_DESCRIPTION_PROPERTY = "settingsRowDescription"


class _LabelLayout(QLayout):
    """Measure and place wrapped labels at the same column widths.

    0.8.61: the one-line width (``natural_width``) and the minimum size are kept until a part
    changes (``invalidate``: Qt calls it when a part is added, shown or hidden, or its text,
    font or size hint changes). Neither depends on the column's width, and the Settings names
    column measured every row's text again at each step of a window resize."""

    _natural: int | None = None
    _minimum: QSize | None = None

    def __init__(self, parent: QWidget, title: QLabel) -> None:
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self._items: list[QLayoutItem] = []
        self.title = title
        self.help: QWidget | None = None
        self.profile: QWidget | None = None
        self.addWidget(title)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if not 0 <= index < len(self._items):
            return None
        item = self._items.pop(index)
        self.invalidate()
        return item

    def invalidate(self) -> None:
        self._natural = None
        self._minimum = None
        super().invalidate()
        # 0.8.58: a part that changed size (a caption polished in the style sheet's font, the
        # mark shown) changes the label's height: the form measures the label again. Qt asks the
        # form only when this layout had been activated, and a form that kept the old height cut
        # the description's last line off.
        widget = self.parentWidget()
        if widget is not None:
            widget.updateGeometry()

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(width)

    def minimumHeightForWidth(self, width: int) -> int:
        return self.heightForWidth(width)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect.width(), rect)

    def sizeHint(self) -> QSize:
        width = self._intrinsic_size(minimum=False).width()
        return QSize(width, self.heightForWidth(width))

    def minimumSize(self) -> QSize:
        if self._minimum is None:
            self._minimum = self._intrinsic_size(minimum=True)
        return QSize(self._minimum)

    def _parts(self) -> tuple[QLayoutItem | None, QLayoutItem | None, list[QLayoutItem]]:
        title = button = None
        rows: list[QLayoutItem] = []
        for item in self._items:
            if item.isEmpty():
                continue
            widget = item.widget()
            if widget is self.title:
                title = item
            elif widget is self.help:
                button = item
            elif widget is self.profile:
                rows.insert(0, item)
            else:
                rows.append(item)
        return title, button, rows

    def natural_width(self) -> int:
        """The width the parts take on one line each: the title with its info button, the
        summary and the badges (0.8.59: the Settings names column's default width). The profile
        mark is left out: it comes and goes as a setting changes, and its Reset wraps under its
        chip when the column is narrow. 0.8.60: the chips count at their one-line width (their
        row's size hint), a dependent's indent and connector with the label's margins
        (``SettingsRowLabel.natural_width``); a choice list's bullet lines wrap within the column
        and are left out (``NATURAL_WIDTH_IGNORED``)."""

        if self._natural is None:
            self._natural = self._measure_natural_width()
        return self._natural

    def _measure_natural_width(self) -> int:
        title, button, rows = self._parts()
        width = self._one_line_width(title) if title is not None else 0
        if button is not None:
            width += button.sizeHint().width() + (_HEADING_GAP if title is not None else 0)
        for row in rows:
            widget = row.widget()
            if widget is self.profile or (
                widget is not None and widget.property(NATURAL_WIDTH_IGNORED)
            ):
                continue
            width = max(width, self._one_line_width(row))
        return width

    def _intrinsic_size(self, *, minimum: bool) -> QSize:
        def size(item: QLayoutItem | None) -> QSize:
            if item is None:
                return QSize(0, 0)
            return item.minimumSize() if minimum else item.sizeHint()

        title, button, rows = self._parts()
        heading = size(title)
        if button is not None:
            action = size(button)
            heading = QSize(
                heading.width() + _HEADING_GAP + action.width(),
                max(heading.height(), action.height()),
            )
        height = heading.height()
        width = heading.width()
        for row in rows:
            bounds = size(row)
            height += _ROW_GAP + bounds.height()
            width = max(width, bounds.width())
        return QSize(width, height)

    @staticmethod
    def _height(item: QLayoutItem, width: int) -> int:
        widget = item.widget()
        if isinstance(widget, QLabel) and widget.wordWrap():
            return max(widget.minimumHeight(), widget.heightForWidth(max(1, width)))
        if item.hasHeightForWidth():
            # The profile mark: Reset under the chip when the two do not fit side by side.
            return item.heightForWidth(max(1, width))
        return item.sizeHint().height()

    @staticmethod
    def _one_line_width(item: QLayoutItem) -> int:
        """The width ``item``'s text takes on one line (its margins and indent included)."""

        widget = item.widget()
        if not isinstance(widget, QLabel):
            return item.sizeHint().width()
        flags = Qt.TextFlag.TextShowMnemonic.value
        text = widget.fontMetrics().size(flags, widget.text()).width()
        margins = widget.contentsMargins()
        extra = margins.left() + margins.right() + 2 * widget.margin() + max(0, widget.indent())
        return text + extra + 2

    def _arrange(self, width: int, rect: QRect | None = None) -> int:
        title, button, rows = self._parts()
        origin_x = rect.x() if rect is not None else 0
        origin_y = rect.y() if rect is not None else 0
        button_size = button.sizeHint() if button is not None else QSize(0, 0)
        title_width = max(0, width - button_size.width() - (_HEADING_GAP if button else 0))
        if title is not None and button is not None:
            # 0.8.58: the info button just after the title's words (the column can be wide).
            title_width = min(title_width, self._one_line_width(title))
        title_height = self._height(title, title_width) if title is not None else 0
        if rect is not None:
            if title is not None:
                title.setGeometry(QRect(origin_x, origin_y, title_width, title_height))
            if button is not None:
                x = origin_x + title_width + _HEADING_GAP if title is not None else origin_x
                x = min(x, origin_x + width - button_size.width())
                button.setGeometry(QRect(x, origin_y, button_size.width(), button_size.height()))
        height = max(title_height, button_size.height())
        for row in rows:
            height += _ROW_GAP
            maximum = row.sizeHint() if row.widget() is self.profile else row.maximumSize()
            row_width = min(width, maximum.width())
            row_height = self._height(row, row_width)
            if rect is not None:
                row.setGeometry(QRect(origin_x, origin_y + height, row_width, row_height))
            height += row_height
        return height


class SettingsRowLabel(QLabel):
    """Keep the form's label role and let the original title draw inside the layout."""

    def __init__(self, title: QLabel) -> None:
        super().__init__()
        self.title = title
        self.title.setWordWrap(True)
        self.setWordWrap(True)
        self.setProperty("settingsTransparent", True)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        # 0.8.58: a form shows a label that does not grow vertically no taller than 7/4 of the
        # size hint it last measured, and a hint measured before a caption took its font cut the
        # description's last line off. A label that can grow takes its row's height, which the
        # form sets from the label's height at its width. (A form's card is never stretched: the
        # group's page gives its spare height to the space under its cards.)
        policy.setVerticalPolicy(QSizePolicy.Policy.Expanding)
        self.setSizePolicy(policy)
        self._column = _LabelLayout(self, title)
        title.show()

    def text(self) -> str:
        return self.title.text()

    def add_help(self, button: QWidget) -> None:
        self._column.help = button
        self._column.addWidget(button)
        button.show()

    def add_description(self, text: str) -> QLabel:
        """0.8.61: the row's description caption (styled like an info button's summary)."""

        description = QLabel(text)
        description.setObjectName("settingsRowSummary")
        description.setTextFormat(Qt.TextFormat.PlainText)
        description.setAccessibleName(text)
        self.add_caption(description)
        return description

    def add_caption(self, caption: QWidget) -> None:
        """A line under the name: a description, a choice list's bullets or the chips."""

        if isinstance(caption, QLabel):
            caption.setWordWrap(True)
        self._column.addWidget(caption)
        caption.show()

    def add_profile_mark(self, mark: QWidget) -> None:
        self._column.profile = mark
        self._column.addWidget(mark)

    def set_branch(self, depth: int) -> None:
        """Indent the label as a dependent of the row above it (``depth`` levels; 0: none)."""

        set_branch_depth(self, depth)
        self.title.setContentsMargins(0, 0, 0, 0)
        self.updateGeometry()

    def _sides(self) -> tuple[int, int]:
        margins = self.contentsMargins()
        return margins.left() + margins.right(), margins.top() + margins.bottom()

    def sizeHint(self) -> QSize:
        # 0.8.58: measured at the width the label gets (the Settings column fixes it): a form
        # shows a label no taller than 7/4 of its size hint's height, so a hint measured wider
        # than the column cut the last lines of a description off.
        across, down = self._sides()
        intrinsic = self._column.sizeHint().width() + across
        width = min(max(intrinsic, self.minimumWidth()), self.maximumWidth())
        return QSize(width, self._column.heightForWidth(max(1, width - across)) + down)

    def minimumSizeHint(self) -> QSize:
        across, down = self._sides()
        minimum = self._column.minimumSize()
        height = minimum.height() + down
        # Once the names column is fixed, the form must leave room for every wrapped line.
        if self.minimumWidth() == self.maximumWidth():
            height = max(height, self.heightForWidth(self.minimumWidth()))
        return QSize(minimum.width() + across, height)

    def natural_width(self) -> int:
        """The width the name and its description take unwrapped (``_LabelLayout``)."""

        margins = self.contentsMargins()
        return self._column.natural_width() + margins.left() + margins.right()

    def heightForWidth(self, width: int) -> int:
        across, down = self._sides()
        return self._column.heightForWidth(max(1, width - across)) + down

    def first_line_centre(self) -> int:
        """The middle of the name's first line, in the label (where a connector's elbow ends)."""

        title = self.title.geometry()
        line = self.title.fontMetrics().height()
        return title.top() + min(title.height(), line) // 2


def set_branch_depth(label: QWidget, depth: int) -> None:
    """Indent ``label`` (a row's name, or a whole label) ``depth`` levels as a dependent."""

    label.setProperty(BRANCH_DEPTH_PROPERTY, depth)
    margins = label.contentsMargins()
    label.setContentsMargins(
        depth * BRANCH_INDENT, margins.top(), margins.right(), margins.bottom()
    )


def branch_depth(label: QWidget | None) -> int:
    value = label.property(BRANCH_DEPTH_PROPERTY) if label is not None else None
    return value if isinstance(value, int) else 0


def first_line_centre(widget: QWidget) -> int:
    """The middle of ``widget``'s first line of text, in the widget."""

    if isinstance(widget, SettingsRowLabel):
        return widget.first_line_centre()
    margins = widget.contentsMargins()
    return margins.top() + min(widget.height(), widget.fontMetrics().height() + 2) // 2


@dataclass(frozen=True, slots=True)
class BranchRow:
    """One row of a form, as its connector sees it: its level, top and bottom, and the height
    of its name's first line's middle (all in the form's coordinates)."""

    depth: int
    top: int
    bottom: int
    elbow: int


def branch_lines(rows: Sequence[BranchRow], left: int, *, lead: int = 4) -> list[QLineF]:
    """The connector of each run of dependents: a line down from just above a parent's first
    dependent to the elbow of its last one, and an elbow to each dependent's name. ``left`` is
    the names column's left edge; each deeper level runs ``BRANCH_INDENT`` further right, and a
    deeper row between two of a level's rows is passed by its line."""

    lines: list[QLineF] = []
    deepest = max((row.depth for row in rows), default=0)
    for level in range(1, deepest + 1):
        x = left + BRANCH_X + (level - 1) * BRANCH_INDENT
        index = 0
        while index < len(rows):
            if rows[index].depth < level:
                index += 1
                continue
            end = index
            while end < len(rows) and rows[end].depth >= level:
                end += 1
            run = rows[index:end]
            elbows = [row for row in run if row.depth == level]
            if elbows:
                lines.append(QLineF(x, run[0].top - lead, x, elbows[-1].elbow))
                lines.extend(QLineF(x, row.elbow, x + BRANCH_ELBOW, row.elbow) for row in elbows)
            index = end
    return lines


def paint_branches(painter: QPainter, rows: Sequence[BranchRow], left: int, colour: QColor) -> None:
    """Draw ``branch_lines`` in the names column (1.5 px, the strong line colour)."""

    lines = branch_lines(rows, left)
    if not lines:
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setPen(QPen(colour, 1.5))
    painter.drawLines(lines)
    painter.restore()
