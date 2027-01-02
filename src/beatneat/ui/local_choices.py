"""Keyboard-first suggestions. Navigating never changes the source field or its target.

* **The order** is the same everywhere: the typed name itself, then the names that begin with the
  typed text, then the rest. Inside each: by count, then by name; a fixed menu keeps its own order.
* **Enter keeps what was typed.** Only a row chosen with an arrow key or a click replaces it.
* **A field that must name an existing thing** takes the row with the typed name, else the first
  row, which is highlighted. Do several things have that name, the person chooses.
"""

from __future__ import annotations

from array import array
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from heapq import merge
from io import StringIO
from itertools import accumulate, batched, islice
from threading import Event
from typing import Any
from unicodedata import combining, normalize

from PySide6.QtCore import (
    QAbstractItemModel,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QAction, QKeyEvent, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QCompleter,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QTableView,
    QWidget,
    QWidgetAction,
)

from beatneat.application.gui_yield import release_pausing
from beatneat.ui import messages_pages as msg
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner


def folded(value: str, *, compatibility: bool = False) -> str:
    if value.isascii():
        return value.lower()
    return "".join(
        c
        for c in normalize("NFKD" if compatibility else "NFD", value.casefold())
        if not combining(c)
    )


SAME_SPELLING, SAME_NAME, BEGINS, HOLDS = range(4)
# A list row's names and what choosing it leads to.
type Listed = tuple[Sequence[str], Hashable]


def rank(typed: str, names: Iterable[str], fold: Callable[[str], str] = folded) -> int:
    """How well a thing with these names answers the typed text; the lowest comes first."""

    term, best = fold(typed), HOLDS
    for name in names:
        if name == typed:
            return SAME_SPELLING
        key = fold(name)
        best = min(best, SAME_NAME if key == term else BEGINS if key.startswith(term) else HOLDS)
    return best


def listed_row(typed: str, rows: Sequence[Listed], fold: Callable[[str], str] = folded) -> int:
    """The row that Enter takes where only a listed thing counts: the one with the typed name,
    else the first. -1: several have that name, so the person chooses."""

    ranks = [rank(typed, names, fold) for names, _target in rows]
    best = min(ranks, default=HOLDS)
    if best > SAME_NAME:
        return 0 if rows else -1
    same = [row for row, value in enumerate(ranks) if value == best]
    return same[0] if len({rows[row][1] for row in same}) == 1 else -1


def ordered[Row](
    rows: Iterable[Row], key: Callable[[Row], Any], piece: int = 10_000
) -> Iterator[Row]:
    """The rows in their order. Sorted in pieces: one long sort would keep Python's lock, and the
    window would wait."""

    parts = [sorted(part, key=key) for part in batched(rows, piece)]
    return iter(parts[0]) if len(parts) == 1 else merge(*parts, key=key)


def in_order[Row](rows: Sequence[Row], key: Callable[[Row], Any], piece: int = 10_000) -> list[Row]:
    return list(ordered(rows, key, piece))


class Names[Row: tuple[Any, ...]]:
    """Rows in their order, each beginning with its folded name, for a search on every key press.

    The names also stand in one text. Rows by count lie all over the memory, so that going
    through 300,000 of them held the window up for a quarter of a second. A list that can grow
    with the library is a :class:`CountedNames`."""

    def __init__(self, rows: Sequence[Row]) -> None:
        self.rows = rows if isinstance(rows, list) else list(rows)
        names = [row[0] for row in rows]
        self.text = "\0".join(("", *names, ""))
        self.starts = array("q", accumulate((len(name) + 1 for name in names), initial=0))

    def __len__(self) -> int:
        return len(self.rows)

    def __iter__(self) -> Iterator[Row]:
        return map(self.row, range(len(self)))

    def row(self, number: int) -> Row:
        return self.rows[number]

    def let_go(self, count: int) -> bool:
        """Free the text and the last rows of a list nobody reads any more. Whether some are left:
        the caller goes on in a later turn, so that the window never waits for all of them."""

        self.text, self.starts = "", array("q", (0,))
        del self.rows[-count:]
        return bool(self.rows)

    def having(self, part: str) -> Iterator[Row]:
        """The rows with this text. ``\\0`` stands for the beginning and the end of a name."""

        at = self.text.find(part)
        while at >= 0:
            number = bisect_right(self.starts, at) - 1
            if number == len(self):
                return
            yield self.row(number)
            at = self.text.find(part, self.starts[number + 1])


class CountedNames(Names[tuple[str, str, int]]):
    """Rows of a folded name, the name itself and its count, for a whole library of names.

    A row is made when somebody asks for it. Python's garbage collection runs in the window's own
    thread, and it walks through every new object: one tuple for each of 300,000 titles and paths
    held the window up for a third of a second while the person typed. Here it finds a text, a run
    of bytes and some numbers, however many names there are."""

    def __init__(self, rows: Iterable[tuple[str, str, int]]) -> None:
        text, self._spelled = StringIO(), bytearray()
        self.starts, self._ends = array("q", (0,)), array("q", (0,))
        self._counts = array("q")
        for name, spelled, count in rows:
            text.write("\0")
            text.write(name)
            self.starts.append(self.starts[-1] + len(name) + 1)
            self._spelled += spelled.encode("utf-8", "surrogatepass")
            self._ends.append(len(self._spelled))
            self._counts.append(count)
        text.write("\0")
        self.text = text.getvalue()

    def __len__(self) -> int:
        return len(self._counts)

    def row(self, number: int) -> tuple[str, str, int]:
        spelled = self._spelled[self._ends[number] : self._ends[number + 1]]
        return (
            self.text[self.starts[number] + 1 : self.starts[number + 1]],
            spelled.decode("utf-8", "surrogatepass"),
            self._counts[number],
        )

    def let_go(self, count: int) -> bool:
        """Free all of it: these are a few large objects, so nobody waits for that."""

        self.text, self._spelled = "", bytearray()
        self.starts, self._ends = array("q", (0,)), array("q", (0,))
        self._counts = array("q")
        return False


def counted_names(
    counts: Mapping[str, int],
    spelled: Mapping[str, str] | None = None,
    *,
    fold: Callable[[str], str] = folded,
) -> CountedNames:
    """The names with the largest count first, then by name. ``spelled``: how each of them is
    written, where ``counts`` has another key for it. Only a few rows exist at a time."""

    shown = {name: name for name in counts} if spelled is None else spelled
    # Once for each name, as accents take their time. A dictionary of texts is not walked either.
    keys = {name: fold(shown[name]) for name in counts}
    names = ordered(counts, lambda name: (-counts[name], keys[name], shown[name]))
    made = CountedNames((keys[name], shown[name], counts[name]) for name in names)
    release_pausing(keys)
    return made


def best_rows[Row: tuple[Any, ...]](
    names: Names[Row],
    typed: str,
    limit: int,
    spelling: Callable[[Row], str],
    *,
    fold: Callable[[str], str] = folded,
    usable: Callable[[Row], bool] = lambda _row: True,
) -> list[tuple[int, Row]]:
    """The first rows for the typed text, each with its rank, from rows by count and name. The
    typed name is looked for among all of them first, so that no number of others pushes it out."""

    term = fold(typed)
    found = [
        (SAME_SPELLING if spelling(row) == typed else SAME_NAME, row)
        for row in names.having(f"\0{term}\0")
        if usable(row)
    ]
    found = sorted(found, key=lambda entry: entry[0])[:limit]
    begins = (row for row in names.having(f"\0{term}") if row[0] != term and usable(row))
    found += [(BEGINS, row) for row in islice(begins, limit - len(found))]
    holds = (row for row in names.having(term) if not row[0].startswith(term) and usable(row))
    return found + [(HOLDS, row) for row in islice(holds, limit - len(found))]


def next_choice(key: int, row: int, count: int) -> int:
    if key == Qt.Key.Key_Down:
        return (row + 1) % count
    return (row - 1) % count if row >= 0 else count - 1


class ChoiceCompleter(QCompleter):
    """Highlight on arrows. Accept a row only on an explicit choice.

    ``listed`` gives the rows of a field that must name one of them (``typed`` is its text)."""

    def __init__(
        self,
        edit: QLineEdit,
        listed: Callable[[], Sequence[Listed]] | None = None,
        typed: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(edit)
        self.edit = edit
        self.listed = listed
        self.typed = typed or edit.text
        # Enter or Escape ended this entry: a list that comes later stays closed.
        self.settled = False
        self.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.setMaxVisibleItems(10)
        self._mark = QTimer(self, singleShot=True, interval=0)
        self._mark.timeout.connect(self.preselect)

    def setModel(self, model: QAbstractItemModel) -> None:
        super().setModel(model)
        if (popup := self.popup()) is not None:
            # Qt writes every highlighted row into the field, and Escape would leave it there.
            popup.selectionModel().disconnect(self)

    def commit_row(self, index: QModelIndex) -> None:
        self.activated[QModelIndex].emit(index)  # type: ignore[index]

    def offer(self) -> None:
        self.complete()
        # The field completes once more after its own change and takes the highlight away.
        self._mark.start()

    def row(self) -> int:
        """The highlighted row. Qt's current row can be one that nobody sees as chosen."""

        popup = self.popup()
        chosen = popup.selectionModel().selectedIndexes() if popup is not None else []
        return chosen[0].row() if chosen else -1

    def preselect(self) -> None:
        popup = self.popup()
        if self.listed is None or popup is None or not popup.isVisible() or self.row() >= 0:
            return
        index = popup.model().index(listed_row(self.typed().strip(), self.listed()), 0)
        if index.isValid() and index.flags() & Qt.ItemFlag.ItemIsEnabled:
            popup.setCurrentIndex(index)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        popup = self.popup()
        if (
            not isinstance(event, QKeyEvent)
            or event.type() != QEvent.Type.KeyPress
            or popup is None
            or watched not in (popup, self.edit, self.widget())
        ):
            return super().eventFilter(watched, event)
        key = event.key()
        enter = key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if not popup.isVisible():
            if enter and self.listed is None:
                self.settled = True
            return super().eventFilter(watched, event)
        count = popup.model().rowCount()
        if key == Qt.Key.Key_Escape:
            self.settled = True
            popup.hide()
            return True
        if count and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            popup.setCurrentIndex(popup.model().index(next_choice(key, self.row(), count), 0))
            return True
        if enter:
            if event.isAutoRepeat():
                return True
            self.preselect()
            row = self.row()
            if row < 0 and self.listed is not None:
                return True
            self.settled = True
            popup.hide()
            if row >= 0:
                self.commit_row(popup.model().index(row, 0))
                return True
        elif key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            popup.hide()
        else:
            return super().eventFilter(watched, event)
        # The field gets the key as if there were no list.
        if watched is not popup:
            return False
        again = QKeyEvent(QEvent.Type.KeyPress, key, event.modifiers(), event.text())
        QApplication.sendEvent(self.widget(), again)
        return True


@dataclass(frozen=True, slots=True)
class Choice:
    label: str
    value: str
    key: int = -1
    # What a person types for it, when that is not ``value``.
    names: tuple[str, ...] = ()


type Read = Callable[[Event], list[Choice]]
type Source = Callable[[str], list[Choice] | Read]


def matching(query: str, values: Iterable[str]) -> list[Choice]:
    typed = query.strip()
    needle = folded(typed)
    found = ((rank(typed, (v,)), folded(v), v) for v in values if needle in folded(v))
    return [Choice(v, v) for _rank, _name, v in sorted(found)[:40]]


def units(text: str) -> int:
    """Qt counts UTF-16 units, even when a preceding artist contains a supplementary character."""
    return len(text.encode("utf-16-le")) // 2


def replace_text(edit: QLineEdit, value: str, start: int = 0, end: int | None = None) -> None:
    text = edit.text()
    stop = len(text) if end is None else end
    if units(text[:start] + value + text[stop:]) > edit.maxLength():
        return
    edit.setSelection(units(text[:start]), units(text[start:stop]))
    edit.insert(value)


def cursor(edit: QLineEdit) -> int:
    return len(
        edit.text().encode("utf-16-le")[: edit.cursorPosition() * 2].decode("utf-16-le", "ignore")
    )


def part_at_cursor(edit: QLineEdit) -> tuple[int, int]:
    """Where the name at the cursor stands in a field for several, such as ``A; B``."""
    text, pos = edit.text(), cursor(edit)
    start = text.rfind(";", 0, pos) + 1
    end = text.find(";", pos)
    while start < pos and text[start].isspace():
        start += 1
    return start, len(text) if end < 0 else end


class Suggestions(QObject):
    """The line edit keeps focus. The popup only presents results from the current request."""

    def __init__(
        self,
        edit: QLineEdit,
        source: Source,
        choose: Callable[[Choice], None] | None = None,
        *,
        query: Callable[[], str] | None = None,
        scope: Callable[[], object] | None = None,
        delay: int = 0,
        allow_empty: bool = False,
        reuse_read: bool = False,
        existing: bool | Callable[[], bool] = False,
        on_hide: Callable[[], None] | None = None,
    ) -> None:
        """``existing``: the field must name a listed thing, so Enter always takes a row."""

        super().__init__(edit)
        self.edit = edit
        self.source = source
        self.choose = choose or (lambda option: replace_text(edit, option.value))
        self.query = query or edit.text
        self.scope = scope or (lambda: None)
        self.allow_empty = allow_empty
        self.reuse_read = reuse_read
        self.existing = existing if callable(existing) else lambda: bool(existing)
        self._on_hide = on_hide
        self.read_scope: object = None
        self.popup = QListWidget(edit)
        self.popup.setObjectName("localChoices")
        self.popup.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.popup.setHorizontalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.popup.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.popup.itemClicked.connect(self._accept)
        self.timer = QTimer(self, singleShot=True, interval=delay)
        self.timer.timeout.connect(self.refresh)
        self.runner = TaskRunner(self, asked=False)
        self.runner.succeeded.connect(self._show)
        self.stopped = Event()
        self.options: list[Choice] = []
        self._snapshot: object = None
        self._inserting = False
        self._edited = False
        self._awaited = False
        edit.textEdited.connect(self._typing)
        edit.textChanged.connect(self._changed)
        edit.installEventFilter(self)

    def _typing(self) -> None:
        self._edited = True

    def _changed(self) -> None:
        self.dismiss(keep_read=self._edited and bool(self.edit.text()))
        if self._edited and not self._inserting and self.edit.hasFocus():
            self.timer.start()
        self._edited = False

    @property
    def active(self) -> bool:
        """A list is open or on its way."""
        return (
            self.popup.isVisible()
            or self.timer.isActive()
            or (self._awaited and self.runner.busy and not self.stopped.is_set())
        )

    @property
    def chosen(self) -> int:
        """The highlighted row of the open list."""
        return self.popup.currentRow() if self.popup.isVisible() else -1

    def dismiss(self, *, keep_read: bool = False) -> None:
        self.timer.stop()
        self._awaited = False
        if not (keep_read and self.reuse_read and self.read_scope == self.scope()):
            self.stopped.set()
        self.runner.discard()
        self.popup.hide()
        self.options = []

    def _state(self) -> object:
        return self.edit.text(), self.edit.cursorPosition(), self.scope()

    def refresh(self, *, explicit: bool = False) -> None:
        self.dismiss(keep_read=True)
        query = self.query().strip()
        if (
            not self.edit.hasFocus()
            or self.edit.isReadOnly()
            or not (query or explicit or self.allow_empty)
        ):
            return
        self._snapshot = self._state()
        read = self.source(query)
        self.read_scope = self.scope()
        if self.stopped.is_set():
            self.stopped = Event()
        stop = self.stopped
        if callable(read):
            self._awaited = True

            def start() -> None:
                if not stop.is_set():
                    self.runner.start("suggest", lambda _progress: read(stop))

            self.runner.replace_when_idle(start)
        else:
            self._show("", read)

    def _show(self, _phase: str, options: list[Choice]) -> None:
        edit = self.edit
        self._awaited = False
        if (
            self.stopped.is_set()
            or not options
            or not edit.hasFocus()
            or self._snapshot != self._state()
        ):
            return
        self.options = options
        popup = self.popup
        popup.clear()
        popup.setAccessibleName(edit.accessibleName())
        popup.setFont(edit.font())
        height = max(26, edit.fontMetrics().height() + 10)
        width = max(220, edit.width())
        for option in options:
            item = QListWidgetItem(option.label, popup)
            item.setToolTip(option.label)
            w = edit.fontMetrics().horizontalAdvance(option.label) + 36
            width = max(width, w)
            item.setSizeHint(QSize(w - 24, height))
        screen = edit.screen().availableGeometry().adjusted(4, 4, -4, -4)
        pos = edit.mapToGlobal(QPoint(0, 0))
        bottom = pos.y() + edit.height()
        below = screen.bottom() - bottom
        above = pos.y() - screen.top()
        h = min(height * min(8, len(options)) + 6, max(above, below))
        if h < height:
            return
        w = min(width, screen.width())
        left = max(screen.left(), min(pos.x(), screen.right() - w))
        popup.setGeometry(left, bottom if h <= below else pos.y() - h, w, h)
        listed = [(o.names or (o.value,), (o.value, o.key)) for o in options]
        popup.setCurrentRow(listed_row(self.query().strip(), listed) if self.existing() else -1)
        popup.show()

    def _accept(self) -> None:
        row = self.popup.currentRow()
        if not (
            0 <= row < len(self.options)
            and self._snapshot == self._state()
            and self.edit.isEnabled()
            and not self.edit.isReadOnly()
        ):
            self.dismiss()
            return
        choice = self.options[row]
        self.dismiss()
        self._inserting = True
        try:
            self.choose(choice)
        finally:
            self._inserting = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if kind in (QEvent.Type.Move, QEvent.Type.Resize) and self.popup.isVisible():
            self.dismiss()
        if kind in (QEvent.Type.Hide, QEvent.Type.FocusOut):
            self.dismiss()
            if kind == QEvent.Type.Hide:
                self.runner.leave_read()
                if self._on_hide is not None:
                    self._on_hide()
        if not isinstance(event, QKeyEvent) or kind not in (
            QEvent.Type.KeyPress,
            QEvent.Type.ShortcutOverride,
        ):
            return False
        key = event.key()
        visible, active = self.popup.isVisible(), self.active
        arrows = (Qt.Key.Key_Up, Qt.Key.Key_Down)
        enter = key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if key not in arrows and not (active and (enter or key == Qt.Key.Key_Escape)):
            if kind == QEvent.Type.KeyPress and key in (
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
                Qt.Key.Key_Home,
                Qt.Key.Key_End,
            ):
                self.dismiss()
            return False
        if enter and self.chosen < 0 and not self.existing():
            # Enter is for the typed text, and a list on its way stays closed. A read of the
            # library goes on for the next word.
            if kind == QEvent.Type.KeyPress:
                self.dismiss(keep_read=True)
            return False
        event.accept()
        if kind == QEvent.Type.ShortcutOverride:
            return True
        if key == Qt.Key.Key_Escape:
            self.dismiss()
        elif key in arrows:
            if not visible:
                self.refresh(explicit=True)
            else:
                self.popup.setCurrentRow(
                    next_choice(key, self.popup.currentRow(), len(self.options))
                )
        else:
            self.take()
        return True

    def take(self) -> None:
        """Enter where only a listed thing counts: the highlighted row. None is highlighted when
        several have the typed name; the list then stays open for the person's choice."""

        if self.timer.isActive():
            self.refresh()
        if self.chosen >= 0:
            self._accept()


class SearchCombo(QComboBox):
    """A temporary filter leaves the real list and its current data intact."""

    detail_role = Qt.ItemDataRole.UserRole + 71

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.filter_edit = QLineEdit(self)
        self.filter_edit.hide()
        self.filter_edit.setPlaceholderText(msg.LOCAL_FILTER())
        self.picker = Suggestions(
            self.filter_edit, self._matches, self._picked, allow_empty=True, existing=True
        )
        self.results = self.picker.popup
        self.filter_edit.installEventFilter(self)
        self.model().rowsAboutToBeRemoved.connect(self.hidePopup)
        self.model().modelAboutToBeReset.connect(self.hidePopup)
        self.model().dataChanged.connect(self.hidePopup)
        self.model().rowsAboutToBeInserted.connect(self.hidePopup)

    def _matches(self, query: str) -> list[Choice]:
        found = []
        terms = folded(query).split()
        labels = [
            self.itemData(i, self.detail_role) or self.itemText(i) for i in range(self.count())
        ]
        counts = Counter(labels)
        for i, label in enumerate(labels):
            value = str(self.itemData(i))
            if counts[label] > 1:
                label = f"{label} · {value}"
            normalized = folded(f"{label} {self.itemText(i)}")
            if all(term in normalized for term in terms):
                names = (self.itemText(i), labels[i], *labels[i].split(" · "))
                found.append(Choice(label, value, i, names))
        return sorted(found, key=lambda choice: rank(query, choice.names)) if query else found

    def _picked(self, choice: Choice) -> None:
        self.hidePopup()
        if 0 <= choice.key < self.count() and str(self.itemData(choice.key)) == choice.value:
            self.setCurrentIndex(choice.key)
            self.activated.emit(choice.key)

    def hidePopup(self) -> None:
        if not self.filter_edit.isHidden():
            self.picker.dismiss()
            self.filter_edit.hide()
            self.filter_edit.clear()
            self.setFocus()

    def _place_filter(self) -> None:
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxArrow, self
        )
        self.filter_edit.setGeometry(self.rect().adjusted(2, 1, -max(20, arrow.width()), -1))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self.filter_edit.isHidden():
            highlighted = self.results.currentRow()
            self._place_filter()
            self.picker.refresh(explicit=True)
            self.results.setCurrentRow(highlighted)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.filter_edit.isHidden():
            super().paintEvent(event)
            return
        # The styled line edit can be transparent. Draw the frame without the old caption.
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter = QStylePainter(self)
        try:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        finally:
            painter.end()

    def showPopup(self) -> None:
        self._place_filter()
        self.filter_edit.setAccessibleName(self.accessibleName() or msg.LOCAL_FILTER())
        self.filter_edit.show()
        self.filter_edit.raise_()
        self.update()
        self.filter_edit.setFocus()
        self.picker.refresh(explicit=True)
        self.results.setCurrentRow(self.currentIndex())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self.filter_edit.isHidden():
            self.filter_edit.keyPressEvent(event)
        elif event.key() in (
            Qt.Key.Key_Down,
            Qt.Key.Key_Up,
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_F4,
        ):
            self.showPopup()
        elif event.text() and event.text().isprintable():
            self.showPopup()
            self.filter_edit.insert(event.text())
        else:
            super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.filter_edit:
            if event.type() == QEvent.Type.FocusOut:
                self.picker.dismiss()
                self.filter_edit.hide()
                self.filter_edit.clear()
                self.update()
            elif isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
                if event.key() == Qt.Key.Key_Escape:
                    self.hidePopup()
                    return True
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.picker.take()
                    return True
        return super().eventFilter(watched, event)


class PageChoices:
    """Cache completed pages until the list changes. Interrupted reads can reuse earlier pages."""

    def __init__(self) -> None:
        self.pages: dict[int, tuple[list[Choice], int | None]] = {}

    def clear(self) -> None:
        self.pages = {}

    def find(self, query: str, page: Callable[[int], tuple[list[Choice], int | None]]) -> Read:
        pages = self.pages
        typed = query.strip()
        needle = folded(typed)

        def read(stop: Event) -> list[Choice]:
            # Every page: the typed name may stand on the last one.
            found: list[tuple[int, Choice]] = []
            offset = 0
            while not stop.is_set():
                if offset not in pages:
                    pages[offset] = page(offset)
                rows, following = pages[offset]
                for choice in rows:
                    if needle in folded(choice.label):
                        found.append((rank(typed, choice.names or (choice.label,)), choice))
                if following is None or following <= offset or not rows:
                    break
                offset = following
            found.sort(key=lambda entry: entry[0])
            return [choice for _rank, choice in found[:40]]

        return read


def column_choice(menu: QMenu, table: QTableView, title: str, logical: int) -> QAction:
    from beatneat.ui.table_fit import fitter_for

    action = menu.addAction(title)
    action.setCheckable(True)

    def sync(*, opening: bool = True) -> None:
        # The fit may change between building and showing the menu. Reflect it without
        # firing the user's visibility command or persisting a temporary change.
        fit = fitter_for(table)
        temporary = fit is not None and logical in fit.given_way
        with QSignalBlocker(action):
            action.setChecked(temporary or not table.horizontalHeader().isSectionHidden(logical))
            if opening:
                action.setText(msg.LIBRARY_TEMPORARY_COLUMN(name=title) if temporary else title)

    sync(opening=False)
    menu.aboutToShow.connect(sync)
    return action


class ColumnSearch(QLineEdit):
    def __init__(self, menu: QMenu) -> None:
        super().__init__(menu)
        self.menu = menu
        self.setObjectName("columnSearch")
        self.setAccessibleName(msg.LIBRARY_FIND_COLUMNS())
        self.setPlaceholderText(msg.LIBRARY_FIND_COLUMNS())
        self.setMinimumHeight(28)
        enable_search_clear(self)
        self.row = QWidgetAction(menu)
        self.row.setDefaultWidget(self)
        menu.addAction(self.row)
        menu.aboutToShow.connect(lambda: QTimer.singleShot(0, self, self.setFocus))
        self.textChanged.connect(self._filter)

    def _choices(self) -> list[QAction]:
        return [
            a for a in self.menu.actions() if a.isCheckable() and a.isEnabled() and a.isVisible()
        ]

    def _filter(self, text: str) -> None:
        needle = folded(text.strip())
        for action in self.menu.actions():
            if action is not self.row:
                action.setVisible(
                    not needle or (action.isCheckable() and needle in folded(action.text()))
                )
        if self.hasFocus():
            # Show which column Enter takes. The menu takes the keys along with its highlight.
            choices = self._choices() if needle else []
            row = listed_row(text.strip(), [((a.text(),), a) for a in choices])
            self.menu.setActiveAction(choices[row] if row >= 0 else self.row)
            self.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.menu.close()
            return
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Enter, Qt.Key.Key_Return):
            choices = self._choices()
            current = self.menu.activeAction()
            if choices:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if current is not None and current in choices:
                        current.trigger()
                        self.menu.close()
                else:
                    step = 1 if key == Qt.Key.Key_Down else -1
                    index = (
                        choices.index(current) if current in choices else (-1 if step == 1 else 0)
                    )
                    self.menu.setActiveAction(choices[(index + step) % len(choices)])
            return
        super().keyPressEvent(event)
