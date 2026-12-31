"""The spellings of Artist names: chips on each row, and the same choices in the detail pane.

* ``SpellingDelegate`` paints an artist's spellings as chips in the first column. The one to use is
  marked with a filled dot, a border and bold words, never by its color alone. A click picks one.
* ``ArtistNamesPanel`` shows the selected artist beside the table: every spelling as a radio
  button, why this one, what else changes, and what Plex lists. It also gives the table its keys:
  Left and Right move between the spellings of the selected row, Space picks one, or ticks the row.

A pick stays on the page (``ArtistNamesTool.pick``). Nothing is saved or read again, so it also
works in a window that only reads.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QHelpEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLabel,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QStyle,
    QStyleOptionViewItem,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.artist_names import has_lookalikes
from beatneat.messages import Message, current_catalog, display_number
from beatneat.ui import review_messages as words
from beatneat.ui.artist_names_tool import (
    Artist,
    ArtistNamesTool,
    Spelling,
    artist_of,
)
from beatneat.ui.design_system import option_tokens
from beatneat.ui.table_fit import TableFit
from beatneat.ui.tool_changes import (
    LEFT_OUT_ROLE,
    ROW_KEY_ROLE,
    ChangeCellDelegate,
    badge_width,
)
from beatneat.ui.tool_inspector import InspectorAction, ToolPicturePanel, WhyInspector
from beatneat.ui.tool_model import ToolRow

# Where a name goes in a kept message (``_form``): no name holds this character.
_HERE: Final = "\ue000"

if TYPE_CHECKING:
    from beatneat.ui.tool_run import ToolRunPage

# The cell of the spellings holds them for the delegate (a tuple of ``Spelling``).
SPELLINGS_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 20
SPELLING_COLUMN: Final = 1
FILES_COLUMN: Final = 2
# A row shows at most this many spellings; the detail pane lists them all.
MAX_CHIPS: Final = 4
ROW_HEIGHT: Final = 46
_GAP: Final = 6
_PAD: Final = 9
_DOT: Final = 12
_LEAST: Final = 48


def _text_width(font: QFont, text: str) -> int:
    return QFontMetrics(font).horizontalAdvance(text) + 1


def _bold(font: QFont) -> QFont:
    bold = QFont(font)
    bold.setWeight(QFont.Weight.DemiBold)
    return bold


def chip_boxes(
    font: QFont, area: QRect, spellings: Sequence[Spelling], keyboard: str = ""
) -> tuple[list[tuple[QRect, Spelling]], QRect | None, int]:
    """Where each chip stands, where "+n more" stands, and how many spellings it stands for.

    As many chips as fit, ``MAX_CHIPS`` at most. The pane wraps the full names. The spelling the
    ``keyboard`` stands on, and else the one to use, always shows: first when it would not fit."""

    boxes, more, hidden = _boxes_in_order(font, area, spellings)
    needed = next((one for one in spellings if keyboard and one.name == keyboard), None)
    needed = needed or next((one for one in spellings if one.used), None)
    if needed is None or any(shown is needed for _box, shown in boxes):
        return boxes, more, hidden
    return _boxes_in_order(font, area, [needed, *(one for one in spellings if one is not needed)])


def _dot_width(spelling: Spelling) -> int:
    """The room of the radio mark; a spelling that can't be picked has none."""

    return _DOT + _GAP if spelling.usable or spelling.used else 0


def _boxes_in_order(
    font: QFont, area: QRect, spellings: Sequence[Spelling]
) -> tuple[list[tuple[QRect, Spelling]], QRect | None, int]:
    height = min(area.height() - 8, QFontMetrics(font).height() + 10)
    top = area.top() + (area.height() - height) // 2
    boxes: list[tuple[QRect, Spelling]] = []
    left = area.left()
    for index, spelling in enumerate(spellings[:MAX_CHIPS]):
        rest = len(spellings) - index - 1
        more = _text_width(font, words.ARTIST_NAMES_MORE(n=rest)) + _GAP if rest else 0
        room = area.right() - left - more
        name = _text_width(_bold(font) if spelling.used else font, spelling.name)
        count = _text_width(font, display_number(spelling.files))
        # QRect.right() is inclusive. Leave room for the last glyph's bearing too.
        width = _PAD * 2 + _dot_width(spelling) + name + _GAP + count + 5
        if boxes and width > room:
            break
        width = max(_LEAST, min(width, room))
        boxes.append((QRect(left, top, width, height), spelling))
        left += width + _GAP
    hidden = len(spellings) - len(boxes)
    if not hidden:
        return boxes, None, 0
    return boxes, QRect(left, top, max(0, area.right() - left), height), hidden


class SpellingDelegate(ChangeCellDelegate):
    """Paints the spellings of an artist as chips; a click on one picks it."""

    def __init__(
        self,
        view: QAbstractItemView,
        locked: Callable[[], bool],
        pick: Callable[[str, str], None],
        cursor: Callable[[str], str],
    ) -> None:
        super().__init__(view, locked)
        self._pick = pick
        # The spelling the keyboard stands on in a row, by the row's key ("" none).
        self._cursor = cursor

    @staticmethod
    def _spellings(index: QModelIndex | QPersistentModelIndex) -> tuple[Spelling, ...]:
        found = index.data(SPELLINGS_ROLE)
        return found if isinstance(found, tuple) else ()

    def boxes(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> tuple[list[tuple[QRect, Spelling]], QRect | None, int]:
        area = option.rect.adjusted(6, 0, -6, 0)
        key = str(index.sibling(index.row(), 0).data(ROW_KEY_ROLE))
        return chip_boxes(option.font, area, self._spellings(index), self._cursor(key))

    def at(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
        x: int,
        y: int,
    ) -> Spelling | None:
        boxes, _more, _hidden = self.boxes(option, index)
        return next((spelling for box, spelling in boxes if box.contains(x, y)), None)

    def editorEvent(
        self,
        event: QEvent,
        model: object,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
            and not (self._locked is not None and self._locked())
        ):
            point = event.position().toPoint()
            spelling = self.at(option, index, point.x(), point.y())
            if spelling is not None and spelling.usable:
                self._pick(str(index.sibling(index.row(), 0).data(ROW_KEY_ROLE)), spelling.name)
                return True
        return super().editorEvent(event, model, option, index)

    def helpEvent(
        self,
        event: QHelpEvent,
        view: QAbstractItemView,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        spelling = self.at(option, index, event.pos().x(), event.pos().y())
        if event.type() == QEvent.Type.ToolTip and (found := self._spellings(index)):
            # On a chip its own tip, beside the chips every spelling (a row shows a few of them).
            every = "\n".join(one.text() for one in found)
            tip = every if spelling is None else spelling.tip()
            QToolTip.showText(event.globalPos(), tip, view)
            return True
        return bool(super().helpEvent(event, view, option, index))

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        if not self._spellings(index):
            super().paint(painter, option, index)
            return
        shown = QStyleOptionViewItem(option)
        self.initStyleOption(shown, index)
        shown.text = ""
        widget = shown.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, shown, painter, widget)
        tokens = option_tokens(shown, widget)
        dimmed = bool(index.sibling(index.row(), 0).data(LEFT_OUT_ROLE))
        cursor = self._cursor(str(index.sibling(index.row(), 0).data(ROW_KEY_ROLE)))
        boxes, more, hidden = self.boxes(option, index)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            for box, spelling in boxes:
                self._paint_chip(
                    painter,
                    box,
                    option.font,
                    tokens,
                    spelling,
                    dimmed=dimmed,
                    current=bool(cursor) and spelling.name == cursor,
                )
            if more is not None:
                painter.setFont(option.font)
                painter.setPen(QColor(tokens["text2"]))
                text = QFontMetrics(option.font).elidedText(
                    words.ARTIST_NAMES_MORE(n=hidden), Qt.TextElideMode.ElideRight, more.width()
                )
                align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
                painter.drawText(more, int(align), text)
        finally:
            painter.restore()

    @staticmethod
    def _paint_chip(
        painter: QPainter,
        box: QRect,
        font: QFont,
        tokens: dict[str, str],
        spelling: Spelling,
        *,
        dimmed: bool,
        current: bool,
    ) -> None:
        accent, muted = QColor(tokens["accent"]), QColor(tokens["muted"])
        shape = QRectF(box).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = shape.height() / 2
        used = spelling.used and not dimmed
        painter.setPen(QPen(accent if used else QColor(tokens["line_strong"]), 1))
        painter.setBrush(QColor(tokens["accent_bg" if used else "surface"]))
        painter.drawRoundedRect(shape, radius, radius)
        if current:
            painter.setPen(QPen(QColor(tokens["focus"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(box).adjusted(-2, -2, 2, 2), radius + 2, radius + 2)
        left = box.left() + _PAD
        dot = QRectF(left, box.center().y() + 0.5 - _DOT / 2, _DOT, _DOT)
        if _dot_width(spelling):
            painter.setPen(
                QPen(accent if used else QColor(tokens["line_strong"]), 4 if used else 1)
            )
            painter.setBrush(QColor(tokens["surface"]))
            painter.drawEllipse(dot.adjusted(2, 2, -2, -2) if used else dot)
        left += _dot_width(spelling)
        align = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        count = display_number(spelling.files)
        count_width = _text_width(font, count)
        name_font = _bold(font) if spelling.used else font
        name_width = max(0, box.right() - _PAD - count_width - _GAP - left)
        painter.setFont(name_font)
        painter.setPen(muted if dimmed else QColor(tokens["text" if used else "text2"]))
        name = QFontMetrics(name_font).elidedText(
            spelling.name, Qt.TextElideMode.ElideMiddle, name_width
        )
        painter.drawText(QRect(left, box.top(), name_width, box.height()), align, name)
        painter.setFont(font)
        painter.setPen(muted if dimmed else QColor(tokens["text2"]))
        painter.drawText(
            QRect(box.right() - _PAD - count_width, box.top(), count_width + 1, box.height()),
            align,
            count,
        )


class _SpellingButton(QRadioButton):
    """A spelling with its files. Wrap long spellings so even a single difference is visible."""

    def __init__(self, spelling: Spelling) -> None:
        super().__init__()
        self.spelling = spelling
        self._full = spelling.text()
        self.setObjectName("artistNamesSpelling")
        self.setChecked(spelling.used)
        self.setEnabled(spelling.usable)
        self.setAccessibleName(self._full)
        self.setToolTip(spelling.tip())
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setText(self._full.replace("&", "&&"))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        room = max(40, self.width() - 36)
        metrics = self.fontMetrics()
        lines = [""]
        for letter in self._full:
            if lines[-1] and metrics.horizontalAdvance(lines[-1] + letter) > room:
                lines.append("")
            lines[-1] += letter
        self.setText("\n".join(lines).replace("&", "&&"))
        height = max(24, metrics.lineSpacing() * len(lines) + 6)
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)


class SpellingList(QWidget):
    """Every spelling of the selected artist, one of them to use, and who uses each."""

    def __init__(self, pick: Callable[[str], None]) -> None:
        super().__init__()
        self.setObjectName("artistNamesSpellings")
        self.setAccessibleName(words.ARTIST_NAMES_SPELLINGS())
        # The pane's own background shows through, not the page's.
        self.setStyleSheet("QRadioButton { background: transparent; }")
        self._pick = pick
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(4)
        self.changes = QLabel()
        self.changes.setObjectName("toolPageWhyKey")
        self.changes.setTextFormat(Qt.TextFormat.PlainText)
        self._column.addWidget(self.changes)
        heading = QLabel(words.ARTIST_NAMES_SPELLINGS())
        heading.setObjectName("toolPageWhyHeading")
        self._column.addWidget(heading)
        self.buttons: list[_SpellingButton] = []
        self._shown: list[QWidget] = []
        self._artist: Artist | None = None

    def show_artist(self, artist: Artist | None) -> None:
        self.setVisible(artist is not None)
        if artist is None or artist == self._artist:
            return
        focused = next((b.spelling.name for b in self.buttons if b.hasFocus()), "")
        for widget in self._shown:
            self._column.removeWidget(widget)
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        self.buttons, self._shown, self._artist = [], [], artist
        ready = artist.choosable and bool(artist.used)
        self.changes.setVisible(ready)
        if ready:
            self.changes.setText(words.ARTIST_NAMES_PANE_CHANGES(n=artist.to_change()))
        for spelling in artist.spellings():
            if not artist.choosable:
                # Kept separate, or nothing to change: there is nothing to pick.
                plain = QLabel(spelling.text())
                plain.setTextFormat(Qt.TextFormat.PlainText)
                plain.setWordWrap(True)
                self._shown.append(plain)
                self._column.addWidget(plain)
                continue
            button = _SpellingButton(spelling)
            button.clicked.connect(partial(self._clicked, spelling.name))
            self.buttons.append(button)
            self._shown.append(button)
            self._column.addWidget(button)
            if spelling.sources:
                note = QLabel(" · ".join(spelling.sources))
                note.setObjectName("toolPageWhyKey")
                note.setTextFormat(Qt.TextFormat.PlainText)
                note.setWordWrap(True)
                note.setIndent(24)
                self._shown.append(note)
                self._column.addWidget(note)
            if spelling.name == focused:
                button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _clicked(self, name: str, _checked: bool = False) -> None:
        self._pick(name)


class ArtistNamesPanel(ToolPicturePanel):
    """The selected artist beside the table, and the table's chips and keys."""

    results_fit = TableFit(
        # The last column shows "Needs your choice" and "Left out" whole in every language.
        elastic={
            SPELLING_COLUMN: 30,
            3: lambda font: badge_width(
                font, words.TOOL_PAGE_NEEDS_CHOICE(), words.TOOL_PAGE_LEFT_OUT()
            ),
        },
        weights={SPELLING_COLUMN: 3.0, 3: 1.0},
        compact={
            FILES_COLUMN: lambda font: _text_width(_bold(font), words.ARTIST_NAMES_TO_CHANGE()) + 34
        },
    )

    def __init__(self, page: ToolRunPage, tool: ArtistNamesTool) -> None:
        # The table's own row height, given back in ``release`` (0: nothing to give back).
        self._usual_height = 0
        super().__init__()
        self.page, self.tool = page, tool
        self.lookup_button = QPushButton(words.ARTIST_NAMES_LOOKUP_BUTTON())
        self.lookup_button.setToolTip(words.TOOL_ADAPTER_ALPHABET_LOOKUP_TIP())
        self.lookup_button.clicked.connect(lambda: page.run_action("alphabet_lookup"))
        self.lookup_button.hide()
        if page._view is not None:
            layout = page._view.shell.summary.layout()
            if layout is not None:
                layout.addWidget(self.lookup_button)
        self._row: ToolRow | None = None
        # Where the keyboard stands: a row's key and a spelling ("" on the row itself).
        self._cursor = ("", "")
        self.setObjectName("artistNamesPanel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.inspector = WhyInspector()
        outer.addWidget(self.inspector)
        self.spellings = SpellingList(self._pick_selected)
        body = self.inspector.changes.parentWidget()
        column = body.layout() if body is not None else None
        if isinstance(column, QVBoxLayout):
            column.insertWidget(column.indexOf(self.inspector.changes), self.spellings)
        else:
            outer.addWidget(self.spellings)
        table = page.table
        self.delegate = SpellingDelegate(
            table, lambda: page.busy, self._pick_later, self._cursor_name
        )
        table.setItemDelegateForColumn(SPELLING_COLUMN, self.delegate)
        table.installEventFilter(self)
        self._usual_height = table.verticalHeader().defaultSectionSize()
        self._forms: dict[tuple[str, str, int | None], str] = {}
        self._fit_rows()
        self.show_row(None)
        page.options_row.changed.connect(self._option_changed)

    def _option_changed(self, key: str) -> None:
        """The header describes the next write even before an artist has been listed."""

        if key == "plex":
            self.page.set_touches(
                self.tool.tool_touches if self.page.option("plex") else self.tool.touches
            )

    def release(self) -> None:
        """Give the table back as the next tool expects it."""

        self.page.options_row.changed.disconnect(self._option_changed)
        self.lookup_button.hide()
        self.lookup_button.deleteLater()
        table = self.page.table
        table.removeEventFilter(self)
        table.setItemDelegateForColumn(SPELLING_COLUMN, None)  # type: ignore[arg-type]
        table.verticalHeader().setDefaultSectionSize(self._usual_height)
        self._usual_height = 0
        self.delegate.deleteLater()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._fit_rows()

    def _fit_rows(self) -> None:
        """Rows tall enough for a chip, also with Large text."""

        if self._usual_height:
            table = self.page.table
            # Two lines: a badge, and why the row is left out.
            height = max(ROW_HEIGHT, 2 * QFontMetrics(table.font()).height() + 12)
            table.verticalHeader().setDefaultSectionSize(height)

    # The table's rows ----------------------------------------------------------------------------

    def decorate_row(self, row: ToolRow, cells: Sequence[QTableWidgetItem]) -> None:
        artist = artist_of(row)
        if artist is None:
            return
        found = artist.spellings()
        name, files = cells[SPELLING_COLUMN], cells[FILES_COLUMN]
        name.setData(SPELLINGS_ROLE, found)
        name.setData(Qt.ItemDataRole.AccessibleTextRole, self._spoken(found))
        files.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if artist.choosable and artist.used:
            # A number sorts as a number. Qt keeps the text when the number reads the same.
            count = artist.to_change()
            files.setText("")
            files.setData(Qt.ItemDataRole.DisplayRole, count)
            files.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                self._form(words.ARTIST_NAMES_PANE_CHANGES, count),
            )

    def _spoken(self, found: Sequence[Spelling]) -> str:
        text = "; ".join(
            self._form(words.ARTIST_NAMES_SPELLING_FILES, one.files, name=_HERE).replace(
                _HERE, one.name
            )
            for one in found
        )
        if not any(one.used for one in found):
            return text
        return self._form(words.ARTIST_NAMES_SPOKEN, None, spelling=_HERE).replace(_HERE, text)

    def _form(self, message: Message, count: int | None, **names: str) -> str:
        """The message for one number, made once: 10,000 artists share a few hundred of them."""

        key = (current_catalog().language, message.context, count)
        if (form := self._forms.get(key)) is None:
            number = {} if count is None else {"n": count}
            form = self._forms[key] = message(**names, **number)
        return form

    def show_row(self, row: ToolRow | None) -> None:
        self.lookup_button.setVisible(bool(self.tool.checked.needs_lookup and self.page.rows))
        if row is None or self._row is None or row.key != self._row.key:
            self._cursor = ("", "")
        self._row = row
        artist = artist_of(row)
        self.spellings.show_artist(artist)
        if row is None:
            self.inspector.show_why(None)
            return
        actions = []
        if artist is not None and artist.choosable:
            actions.append(
                InspectorAction(
                    words.ARTIST_NAMES_TYPE(), self._type, words.ARTIST_NAMES_TYPE_TIP()
                )
            )
        why = self.tool.why(row)
        actions.extend(
            InspectorAction(step.text, partial(self.page.go_on, step)) for step in why.steps
        )
        if self.page.row_actions is not None:
            actions.extend(self.page.row_actions(row))
        if reason := self.page.why_unticked(row.key):
            why = replace(why, note=f"{reason} {why.note}".strip())
        self.inspector.show_why(why, actions, writes=not row.answer)

    # Picking a spelling --------------------------------------------------------------------------

    def _pick_later(self, key: str, spelling: str) -> None:
        # The table fills its rows again, which it cannot do while it answers a click.
        QTimer.singleShot(0, self, lambda: self.pick(key, spelling))

    def _pick_selected(self, spelling: str) -> None:
        if self._row is not None:
            self._pick_later(self._row.key, spelling)

    def pick(self, key: str, spelling: str) -> None:
        """Use ``spelling`` for one artist and tick its row. Nothing is saved before Apply.

        A spelling that merges artists in Plex, which has no Undo, never ticks the row; when it
        is the first one that does, it also takes back a tick made before. The spelling in use
        answers no "Same artist?", so it doesn't tick such a row."""

        page = self.page
        row = next((row for row in page.rows if row.key == key), None)
        if page.busy or row is None:
            return
        picked = self.tool.pick(row, spelling)
        artist = artist_of(picked)
        if artist is None or artist.used != spelling:
            return
        if artist != artist_of(row):
            page.update_review_rows([picked if one is row else one for one in page.rows])
        elif row.needs_choice:
            return
        if not picked.starts_unchecked:
            self._tick(key, True)
        elif not row.starts_unchecked:
            self._tick(key, False)

    def _tick(self, key: str, wanted: bool | None = None) -> None:
        """Tick or untick a row (None: the other way round), also one that a chip hides or that
        is still being filled."""

        page = self.page
        if (row := page._rows_by_key.get(key)) is None or not row.selectable:
            return
        item = page.table.item(page._line_of(key), 0)
        if item is None:
            page._checks[key] = wanted is not False
            return
        if wanted is None:
            wanted = item.checkState() != Qt.CheckState.Checked
        item.setCheckState(Qt.CheckState.Checked if wanted else Qt.CheckState.Unchecked)

    def _type(self) -> None:
        """Ask for a spelling that no file has yet, and refuse another name in plain words."""

        row, artist = self._row, artist_of(self._row)
        if row is None or artist is None or self.page.busy:
            return
        typed = self.page._ask_text(
            self.page,
            words.ARTIST_NAMES_TYPE().rstrip("…"),
            words.TOOL_RUN_TYPED_VALUE(item=artist.name),
            artist.name,
        )
        name = " ".join((typed or "").split())
        if not name:
            return
        if not artist.can_use(name):
            refused = words.ARTIST_NAMES_TYPE_REFUSED(name=name, artist=artist.name)
            if has_lookalikes(name):
                refused = words.ARTIST_NAMES_TYPE_STAND_IN(name=name)
            self.page._set_message(refused, "danger")
            return
        self.pick(row.key, name)

    # Keys ----------------------------------------------------------------------------------------

    def _cursor_name(self, key: str) -> str:
        return self._cursor[1] if self._cursor[0] == key else ""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and watched is self.page.table
            and event.modifiers()
            in {Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier}
            and self._key(Qt.Key(event.key()))
        ):
            return True
        # The table learns its text size after the panel does.
        if event.type() == QEvent.Type.FontChange and watched is self.page.table:
            self._fit_rows()
        return bool(super().eventFilter(watched, event))

    def _key(self, key: Qt.Key) -> bool:
        """Left, Right and Space on the selected row; any other key is the table's own."""

        row, found = self._row, artist_of(self._row)
        ours = {Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Space}
        if row is None or found is None or self.page.busy or key not in ours:
            return False
        table = self.page.table
        index = table.model().index(table.currentRow(), SPELLING_COLUMN)
        names = [one.name for one in found.spellings() if one.usable]
        at = self._cursor_name(row.key)
        if key == Qt.Key.Key_Space:
            if at and at in names:
                self.pick(row.key, at)
            else:
                self._tick(row.key)
            return True
        # Before the first spelling stands the row itself, where Space ticks it.
        stops = ["", *names]
        step = 1 if key == Qt.Key.Key_Right else -1
        place = stops.index(at) + step if at in stops else 0
        self._cursor = (row.key, stops[max(0, min(place, len(stops) - 1))])
        table.viewport().update(table.visualRect(index))
        return True


__all__ = ["ArtistNamesPanel", "SpellingDelegate", "SpellingList", "chip_boxes"]
