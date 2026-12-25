"""Read a page the way a person does, and note what looks wrong on it (``walk.py`` uses this).

It knows Qt and nothing of BeatNeat: words, buttons with their reasons, lists, and what can be
measured without a screen. Text that is cut off or overlaps, a button that is off and doesn't say
why, a gap in a sentence ("{n} files") and a heading that counts something else than the list.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import Qt, QTextDocument
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QRadioButton,
    QScrollArea,
    QStyle,
    QTableView,
    QWidget,
)

# How much a fault weighs: the index lists the lightest numbers first.
BROKEN, STUCK, REFUSED, SILENT, HARD_TO_READ = range(1, 6)
SLACK: Final = 2
# Of a text that is shortened, at least this part has to stay.
_ENOUGH: Final = 0.7
# Arrows of a list with one page: that they are off explains itself.
_SELF_EVIDENT: Final = frozenset({"PageControls"})
_ROWS_READ: Final = 5
_ROWS_SEARCHED: Final = 200
_F1: Final = re.compile(r"\.?\s*Press F1 for help\.?\s*$")
_GAPS: Final = re.compile(
    r"\{\w*(?:[:!][^}]*)?\}|%\(\w+\)[sd]|(?<!\d)%[sdn]\b|<\w+(?:\.\w+)* object at|Traceback \(most"
)
# "3 track(s)", "3 entrys", "1 files".
_PLURALS: Final = re.compile(
    r"\w+\(s\)|\b[a-z]+[bcdfghjklmnpqrstvwxz]ys\b|\b1 (?:track|song|file|album|folder|change)s\b"
)
# A count, not a time ("15:44"), a date, a size or a share.
_NUMBER: Final = re.compile(
    r"(?<![\w.,:/-])(?:\d{1,3}(?:,\d{3})+|\d+)(?![\w:/%-]|[.,]\d| ?(?:%|MB|GB))"
)


@dataclass(frozen=True, slots=True)
class Fault:
    weight: int
    text: str


@dataclass(frozen=True, slots=True)
class Button:
    text: str
    on: bool
    # While it is off: what it says about why. While it is on: what it says it does.
    says: str


@dataclass(slots=True)
class Sight:
    """What a page says and what is wrong with it."""

    words: list[str] = field(default_factory=list)
    buttons: list[Button] = field(default_factory=list)
    lists: list[str] = field(default_factory=list)
    faults: list[Fault] = field(default_factory=list)


def plain(text: str) -> str:
    """The words without markup."""

    if not Qt.mightBeRichText(text):
        return text.strip()
    document = QTextDocument()
    document.setHtml(text)
    return document.toPlainText().strip()


def gaps(text: str) -> list[str]:
    """Places left open in a sentence, such as ``{n}``, or a program's own words."""

    found = _GAPS.findall(text)
    return found + (["None"] if text.strip() in {"None", "nan"} else [])


def _number_faults(text: str) -> list[Fault]:
    return [Fault(SILENT, f"Wrong plural “{w}”: “{short(text)}”") for w in plurals(text)[:1]]


def plurals(text: str) -> list[str]:
    """Words whose number was put together by a program."""

    return list(dict.fromkeys(_PLURALS.findall(text)))


def reason_of(button: QAbstractButton) -> str:
    """What a button says besides its own name."""

    name = _bare(button.text() or button.accessibleName())
    for said in (button.toolTip(), button.accessibleDescription(), button.statusTip()):
        words = _F1.sub("", plain(said)).strip()
        if words and _bare(words) != name:
            return words
    return ""


def _bare(text: str) -> str:
    return text.replace("&", "").rstrip(".… ").strip().casefold()


def counts_differ(sentences: Iterable[str], rows: int) -> bool:
    """Whether the page's sentences count, but none of them counts the ``rows`` that are listed."""

    numbers = {
        int(number.replace(",", ""))
        for sentence in sentences
        for number in _NUMBER.findall(sentence)
    }
    return bool(numbers) and rows not in numbers


def visible[W: QWidget](root: QWidget, kind: type[W]) -> list[W]:
    """The visible widgets of a kind below ``root``, in the order a person reads them."""

    found = [widget for widget in root.findChildren(kind) if widget.isVisibleTo(root)]

    def place(widget: QWidget) -> tuple[int, int]:
        corner = widget.mapTo(root, widget.rect().topLeft())
        return corner.y() // 12, corner.x()

    return sorted(found, key=place)


def look(root: QWidget) -> Sight:
    """Read ``root`` and note its faults."""

    sight = Sight()
    labels = [label for label in visible(root, QLabel) if plain(label.text())]
    buttons = visible(root, QAbstractButton)
    for label in labels:
        text = plain(label.text())
        _word(sight, text)
        if "…" in text:
            _shortened(sight, label, text)
        elif _label_cut(label):
            _cut(sight, text)
    for box in visible(root, QPlainTextEdit):
        if box.toPlainText().strip():
            _word(sight, box.toPlainText().strip())
    for button in buttons:
        _button(sight, button)
    for choice in visible(root, QComboBox):
        _word(sight, f"{choice.accessibleName() or 'Choice'}: {choice.currentText()}")
        room = choice.width() - 24
        if choice.fontMetrics().horizontalAdvance(choice.currentText()) > room:
            _cut(sight, choice.currentText())
    for table in visible(root, QTableView):
        _list(sight, table)
    for one, other in overlapping(root, [*labels, *(b for b in buttons if b.text())]):
        sight.faults.append(Fault(HARD_TO_READ, f"Overlaps: “{short(one)}” and “{short(other)}”"))
    sight.faults = list(dict.fromkeys(sight.faults))
    return sight


def _word(sight: Sight, text: str) -> None:
    sight.words.append(text)
    sight.faults.extend(Fault(REFUSED, f"Gap “{gap}” in “{short(text)}”") for gap in gaps(text))
    sight.faults.extend(_number_faults(text))


def _cut(sight: Sight, text: str) -> None:
    sight.faults.append(Fault(HARD_TO_READ, f"Cut off: “{short(text)}”"))


def _shortened(sight: Sight, label: QLabel, text: str) -> None:
    """Words the program shortened itself. A path may be; of others most has to be left."""

    start = text.partition("…")[0].strip()
    whole = next(
        (
            words
            for words in (plain(label.toolTip()), label.accessibleName())
            if start in words and len(words) > len(text)
        ),
        "",
    )
    if "\\" in text or (not whole and not _label_cut(label)):
        return
    if not whole:
        words = f"Shortened, and the whole is said nowhere: “{short(text)}”"
    elif len(text) < _ENOUGH * len(whole):
        words = f"Little is left of “{short(whole)}”: “{short(text)}”"
    else:
        return
    sight.faults.append(Fault(HARD_TO_READ, words))


def short(text: str, most: int = 90) -> str:
    line = " ".join(text.split())
    return line if len(line) <= most else line[: most - 1] + "…"


def _button(sight: Sight, button: QAbstractButton) -> None:
    text = button.text().replace("&&", "\0").replace("&", "").replace("\0", "&").strip()
    name = text or button.accessibleName()
    says = reason_of(button)
    if button.objectName().startswith("qt_"):
        return  # a part of Qt's own lists and fields
    if not name and not says:
        if button.icon().isNull() and button.width() > 8:
            sight.faults.append(Fault(REFUSED, f"A button without words ({button.objectName()})"))
        return
    sight.buttons.append(Button(name or says, button.isEnabled(), says))
    sight.faults.extend(_number_faults(name))
    for gap in (*gaps(text), *gaps(says)):
        sight.faults.append(Fault(REFUSED, f"Gap “{gap}” on the button “{short(name)}”"))
    evident = type(button.parentWidget()).__name__ in _SELF_EVIDENT
    if not button.isEnabled() and not says and not evident:
        sight.faults.append(Fault(SILENT, f"Off without a reason: “{short(name)}”"))
    if _button_cut(button, text):
        _cut(sight, text)


def _list(sight: Sight, table: QTableView) -> None:
    model = table.model()
    if model is None:
        return
    columns = [column for column in range(model.columnCount()) if not table.isColumnHidden(column)]
    header = table.horizontalHeader()
    names = [
        str(model.headerData(column, Qt.Orientation.Horizontal) or "").strip() for column in columns
    ]
    if header.isVisible():
        for column, name in zip(columns, names, strict=True):
            if name and _heading_cut(header, column, name):
                _cut(sight, f"{name} (a column's heading)")
    rows = model.rowCount()
    lines = [" | ".join(filter(None, names)) + f" ({rows} rows)"]
    for row in range(min(rows, _ROWS_SEARCHED)):
        cells = [str(model.index(row, column).data() or "").strip() for column in columns]
        for cell in cells:
            sight.faults.extend(
                Fault(REFUSED, f"Gap “{gap}” in the list: “{short(cell)}”") for gap in gaps(cell)
            )
        if row < _ROWS_READ:
            lines.append(" | ".join(filter(None, cells)))
    sight.lists.append("\n".join(lines))


def rows_of(root: QWidget) -> int | None:
    """How many rows the page's largest list has. None: the page shows no list."""

    models = [table.model() for table in visible(root, QTableView)]
    return max((model.rowCount() for model in models if model is not None), default=None)


# Measuring ------------------------------------------------------------------------------------


def _draws_itself(widget: QWidget, base: type[QWidget]) -> bool:
    """Whether a widget paints its own words: those shorten themselves and say the rest."""

    for kind in type(widget).__mro__:
        if kind is base:
            return False
        if "paintEvent" in vars(kind):
            return True
    return False


def _label_cut(label: QLabel) -> bool:
    if _draws_itself(label, QLabel):
        return False
    if label.wordWrap():
        return label.heightForWidth(label.width()) > label.height() + SLACK
    return (
        label.sizeHint().width() > label.width() + SLACK
        or label.fontMetrics().height() > label.height() + SLACK
    )


def _button_cut(button: QAbstractButton, text: str) -> bool:
    if not text or button.hasHeightForWidth() or _draws_itself(button, _base_of(button)):
        return False
    if isinstance(button, (QCheckBox, QRadioButton)):
        return button.sizeHint().width() > button.width() + SLACK
    metrics = button.fontMetrics()
    needed = max(metrics.horizontalAdvance(line) for line in text.splitlines())
    if not button.icon().isNull():
        needed += button.iconSize().width() + 4
    return needed > button.width() - 4 or metrics.height() > button.height()


def _base_of(button: QAbstractButton) -> type[QWidget]:
    """Qt's own class of a button."""

    return next(kind for kind in type(button).__mro__ if kind.__module__.startswith("PySide6"))


def _heading_cut(header: QHeaderView, column: int, name: str) -> bool:
    room = header.sectionSize(column) - 8
    words = name.split() if header.defaultAlignment() & Qt.TextFlag.TextWordWrap else [name]
    return max(header.fontMetrics().horizontalAdvance(word) for word in words) > room


def text_place(widget: QLabel | QAbstractButton) -> QRect:
    """Where a widget's words stand, in its own coordinates."""

    if isinstance(widget, QAbstractButton):
        return widget.rect().adjusted(4, 4, -4, -4)
    room = widget.contentsRect()
    needed = widget.sizeHint()
    if widget.wordWrap():
        needed = QSize(room.width(), widget.heightForWidth(widget.width()))
    size = needed.boundedTo(room.size())
    return QStyle.alignedRect(widget.layoutDirection(), widget.alignment(), size, room)


def overlapping(
    root: QWidget, widgets: Sequence[QLabel | QAbstractButton]
) -> list[tuple[str, str]]:
    """Pairs of words that stand on each other."""

    places: list[tuple[QRect, QLabel | QAbstractButton]] = []
    for widget in widgets:
        shown = widget.visibleRegion().boundingRect().intersected(text_place(widget))
        if not shown.isEmpty():
            places.append((shown.translated(widget.mapTo(root, shown.topLeft() * 0)), widget))
    places.sort(key=lambda place: place[0].top())
    found = []
    for index, (rect, widget) in enumerate(places):
        for other_rect, other in places[index + 1 :]:
            if other_rect.top() > rect.bottom():
                break
            both = rect.intersected(other_rect)
            if (
                min(both.width(), both.height()) > SLACK
                and not widget.isAncestorOf(other)
                and not other.isAncestorOf(widget)
            ):
                found.append((plain(widget.text()), plain(other.text())))
    return found


def more_below(root: QWidget) -> Callable[[], None] | None:
    """Scrolls the page's largest scroll area to its end; None: all of it is in view."""

    areas = [
        area
        for area in visible(root, QScrollArea)
        if not isinstance(area, QAbstractItemView) and area.verticalScrollBar().maximum() > 40
    ]
    if not areas:
        return None
    bar = max(areas, key=lambda area: area.width() * area.height()).verticalScrollBar()
    return lambda: bar.setValue(bar.maximum() if bar.value() < bar.maximum() else 0)
