"""Settings groups' panels and branches (0.8.60, with status line).

Each section form (``PanelForm``) keeps its one ``QFormLayout`` and its rows, so the Tab order,
the names column, the column divider, search and the Advanced folds work as before. A
``SubgroupHeading`` row starts each sub-group (``ui/settings_layout.py``); the form paints the
sub-group's framed panel behind its rows (a soft fill, a 3 px edge in its chart tint, hairlines
between rows), the connectors of dependent settings in the names column
(``settings_row_label.paint_branches``) and a brief tint on a row a search or a status tile
opened. Everything is measured once per layout of the form, never per frame.

``GateBinder`` greys what waits for another setting (``settings_row_traits.GATED_BY`` and
``SUBGROUP_GATES``): a dependent's name and control dim, its control's accessible description
says why and the "Used when ..." line shows while the parent is not in the needed state. A
``DEPENDENT_SETTINGS`` editor stays disabled by its form, as before; the others stay editable and
focusable. ``GroupHeader`` is the group's title (Barlow, larger), icon and one-line summary;
``StatusStrip`` shows at most four tiles under it, one per switch that other settings wait for,
each a link to that setting (Enter or Space opens it).
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Final, cast

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFocusEvent,
    QFont,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.layout_items import form_row_widget
from beatneat.ui.setting_details.model import SettingOption
from beatneat.ui.settings_captions import panel_captions
from beatneat.ui.settings_category_rail import category_icon
from beatneat.ui.settings_layout import SettingsSubgroup
from beatneat.ui.settings_marks import SettingChip, theme_tokens_for
from beatneat.ui.settings_row_label import (
    BRANCH_DEPTH_PROPERTY,
    NATURAL_WIDTH_IGNORED,
    BranchRow,
    SettingsRowLabel,
    branch_depth,
    first_line_centre,
    paint_branches,
    set_branch_depth,
)
from beatneat.ui.settings_row_traits import Gate
from beatneat.ui.widget_paint import widget_painter

# A panel's padding inside its edge (left includes the 3 px tinted edge), the gap between two
# panels and between a panel's last row and its bottom edge, at Medium text; they follow the
# Text size.
PANEL_LEFT: Final = 16
PANEL_RIGHT: Final = 15
PANEL_TOP: Final = 10
PANEL_BOTTOM: Final = 8
PANEL_GAP: Final = 8
PANEL_EDGE: Final = 3
PANEL_RADIUS: Final = 8
# How long a row a search or a tile opened stays tinted.
FLASH_MS: Final = 1600
# The status line under a group's title: at most this many tiles, two per row when narrow.
STATUS_TILES: Final = 4
# The property a greyed row's texts carry (the style sheet dims them) and a greyed control's.
GATE_UNMET_PROPERTY: Final = "settingsGateUnmet"
GREYED_PROPERTY: Final = "settingsGreyed"
_BASE_DESCRIPTION_PROPERTY: Final = "settingsGateBaseDescription"
_BODY_POINTS: Final = 10.0


def tint_colour(tint: int, tokens: dict[str, str] | None = None) -> QColor:
    """A sub-group's chart hue (1, 2 or 3) in the theme shown."""

    tokens = tokens or theme_tokens_for()
    return QColor(tokens.get(f"chart_{tint}", tokens["accent"]))


def soft_fill(tint: int, tokens: dict[str, str] | None = None, share: float = 0.14) -> QColor:
    """The tint mixed into the surface: the soft fill behind a tinted icon."""

    tokens = tokens or theme_tokens_for()
    hue = tint_colour(tint, tokens)
    base = QColor(tokens["surface"])
    return QColor(
        round(base.red() + (hue.red() - base.red()) * share),
        round(base.green() + (hue.green() - base.green()) * share),
        round(base.blue() + (hue.blue() - base.blue()) * share),
    )


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _set_flag(widget: QWidget, name: str, value: bool) -> None:
    if bool(widget.property(name)) != value:
        widget.setProperty(name, value)
        _repolish(widget)


def _scale(widget: QWidget) -> float:
    """The Text size's factor, read from the widget's font (Medium: 1)."""

    points = widget.font().pointSizeF()
    return max(0.85, points / _BODY_POINTS) if points > 0 else 1.0


class BulletLabel(QLabel):
    """Rich-text bullet lines whose height for a width is measured once (a form asks each
    label's height several times per layout pass, and laying out rich text again each time made
    a group's first show and an Advanced fold slow)."""

    def __init__(self, object_name: str) -> None:
        super().__init__()
        self.setObjectName(object_name)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self._heights: dict[int, int] = {}

    def _forget(self) -> None:
        self._heights.clear()

    def setText(self, text: str) -> None:
        if text != self.text():
            self._forget()
            super().setText(text)

    def heightForWidth(self, width: int) -> int:
        found = self._heights.get(width)
        if found is None:
            found = super().heightForWidth(width)
            self._heights[width] = found
        return found

    # Qt's own hints lay the rich text out at several widths (about 1.6 ms a label); these lines
    # always wrap at the width they are given, so a fixed preferred and a narrow minimum width do.
    PREFERRED_WIDTH = 360
    MINIMUM_WIDTH = 160

    def sizeHint(self) -> QSize:
        # A form lays it out at its width by ``heightForWidth``; the hint's height is the line
        # count (one per bullet), not another layout of the text.
        lines = max(1, self.text().count("<tr>"))
        return QSize(self.PREFERRED_WIDTH, lines * (self.fontMetrics().height() + 2))

    def minimumSizeHint(self) -> QSize:
        return QSize(self.MINIMUM_WIDTH, self.fontMetrics().height())

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.FontChange:
            self._forget()
        super().changeEvent(event)


# -- sub-group headings ---------------------------------------------------------------------------


class _HeadingLayout(QLayout):
    """Icon, title, description and the "Uses ..." chip on one line when they fit, the
    description (or the chip) under the title when they do not; then the "Used when" line."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self._items: list[QLayoutItem] = []
        # The kind icon is painted by the heading (one widget less a heading: about 240).
        self.icon_size = 16
        # Plain numbers, not a QRect: a value held by a Python object outlives its window when
        # the object sits in a reference cycle.
        self.icon_rect: tuple[int, int, int, int] = (0, 0, 0, 0)
        self.title: QLabel | None = None
        self.line: QLabel | None = None
        self.chip: QWidget | None = None
        self.hint: QLabel | None = None
        self.legend: QLabel | None = None
        self.top = 0
        self.bottom = 0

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

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(width)

    def minimumHeightForWidth(self, width: int) -> int:
        return self._arrange(width)

    def sizeHint(self) -> QSize:
        width = 480
        return QSize(width, self._arrange(width))

    def minimumSize(self) -> QSize:
        icon = self.icon_size
        title = self.title.minimumSizeHint().width() if self.title is not None else 0
        chip = self.chip.sizeHint().width() if self.chip is not None else 0
        return QSize(min(max(icon + 8 + min(title, 120), chip), 220), self._arrange(220))

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect.width(), rect)

    @staticmethod
    def _shown(widget: QWidget | None) -> bool:
        return widget is not None and not widget.isHidden()

    @staticmethod
    def _one_line(label: QLabel) -> int:
        return label.fontMetrics().horizontalAdvance(label.text()) + 4

    @staticmethod
    def _height(label: QLabel, width: int) -> int:
        return max(label.fontMetrics().height(), label.heightForWidth(max(1, width)))

    def _arrange(self, width: int, rect: QRect | None = None) -> int:
        x0 = rect.x() if rect is not None else 0
        y0 = (rect.y() if rect is not None else 0) + self.top
        icon_size = QSize(self.icon_size, self.icon_size)
        indent = icon_size.width() + 8
        room = max(1, width - indent)
        title = self.title
        line = self.line if self._shown(self.line) else None
        chip = self.chip if self._shown(self.chip) else None
        hint = self.hint if self._shown(self.hint) else None
        legend = self.legend if self._shown(self.legend) else None
        chip_size = chip.sizeHint() if chip is not None else QSize(0, 0)
        title_width = min(room, self._one_line(title)) if title is not None else 0
        title_height = self._height(title, title_width) if title is not None else 0
        chip_beside = chip is not None and title_width + 8 + chip_size.width() <= room
        beside_room = room - title_width - 8 - (chip_size.width() + 8 if chip_beside else 0)
        line_beside = line is not None and beside_room >= 160
        line_width = beside_room if line_beside else room
        line_height = self._height(line, line_width) if line is not None else 0
        first = max(
            title_height,
            icon_size.height(),
            line_height if line_beside else 0,
            chip_size.height() if chip_beside else 0,
        )
        if rect is not None:
            self.icon_rect = (
                x0,
                y0 + (title_height - icon_size.height()) // 2,
                icon_size.width(),
                icon_size.height(),
            )
            if title is not None:
                title.setGeometry(QRect(x0 + indent, y0, title_width, title_height))
            if line is not None and line_beside:
                # The description's first line on the title's baseline.
                drop = (
                    max(0, title.fontMetrics().ascent() - line.fontMetrics().ascent())
                    if (title is not None)
                    else 0
                )
                line.setGeometry(
                    QRect(x0 + indent + title_width + 8, y0 + drop, line_width, line_height)
                )
            if chip is not None and chip_beside:
                chip.setGeometry(
                    QRect(
                        x0 + width - chip_size.width(),
                        y0 + (title_height - chip_size.height()) // 2,
                        chip_size.width(),
                        chip_size.height(),
                    )
                )
        height = first
        if line is not None and not line_beside:
            height += 2
            if rect is not None:
                line.setGeometry(QRect(x0 + indent, y0 + height, line_width, line_height))
            height += line_height
        if chip is not None and not chip_beside:
            height += 4
            if rect is not None:
                chip_width = min(room, chip_size.width())
                chip.setGeometry(QRect(x0 + indent, y0 + height, chip_width, chip_size.height()))
            height += chip_size.height()
        if hint is not None:
            hint_height = self._height(hint, room)
            height += 4
            if rect is not None:
                hint.setGeometry(QRect(x0 + indent, y0 + height, room, hint_height))
            height += hint_height
        if legend is not None:
            legend_height = self._height(legend, room)
            height += 6
            if rect is not None:
                legend.setGeometry(QRect(x0 + indent, y0 + height, room, legend_height))
            height += legend_height
        return self.top + height + self.bottom


class SubgroupHeading(QWidget):
    """The first row of a sub-group's panel: its kind icon, title and one-line description, a
    "Uses <parent>" chip when the whole sub-group waits for a setting elsewhere, and the "Used
    when ..." line while it waits. No Tab stop: Tab goes from setting to setting as before."""

    def __init__(self, subgroup: SettingsSubgroup, *, first: bool) -> None:
        super().__init__()
        self.subgroup = subgroup
        self.setObjectName("settingsSubgroupHeading")
        self.setProperty("settingsTransparent", True)
        title, line = panel_captions(subgroup)
        self.setAccessibleName(f"{title}: {line}")
        self._first = first
        layout = _HeadingLayout(self)
        self._layout = layout
        self.title = QLabel(title, self)
        self.title.setObjectName("settingsSubgroupTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        layout.title = self.title
        layout.addWidget(self.title)
        # Parented at once (0.8.61): shown before it had a parent, each line was a window of its
        # own for a moment, and opening a Settings group flashed one per sub-group on Windows.
        self.line = QLabel(line, self)
        self.line.setObjectName("settingsSubgroupLine")
        self.line.setTextFormat(Qt.TextFormat.PlainText)
        self.line.setWordWrap(True)
        self.line.setVisible(bool(subgroup.line))
        layout.line = self.line
        layout.addWidget(self.line)
        self.chip: SettingChip | None = None
        self._legend_lines: list[tuple[str, str]] = []
        # Made by ``set_uses``: only a sub-group that waits for a setting elsewhere has one.
        self.hint: QLabel | None = None
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._apply_metrics()

    @property
    def panel_top(self) -> int:
        """Where the panel begins, in the heading (above it: the gap to the panel before)."""

        return 0 if self._first else round(PANEL_GAP * _scale(self))

    def set_uses(self, parent_name: str, sentence: str) -> None:
        """The sub-group waits for ``parent_name``: its chip, and ``sentence`` while it waits."""

        if self.chip is None:
            self.chip = SettingChip(f"Uses {parent_name}", "uses")
            self.chip.setObjectName("settingsSubgroupUses")
            self._layout.chip = self.chip
            self._layout.addWidget(self.chip)
        if self.hint is None:
            self.hint = QLabel()
            self.hint.setObjectName("settingsGateHint")
            self.hint.setTextFormat(Qt.TextFormat.PlainText)
            self.hint.setWordWrap(True)
            self.hint.hide()
            self._layout.hint = self.hint
            self._layout.addWidget(self.hint)
        self.hint.setText(sentence)
        self.setAccessibleDescription(f"Uses {parent_name}.")

    def set_legend(self, lines: Sequence[tuple[str, str]]) -> None:
        """The choices its rows share, once, as bullet lines (name and first clause)."""

        if self._layout.legend is None:
            legend = BulletLabel("settingsSubgroupLegend")
            self._layout.legend = legend
            self._layout.addWidget(legend)
        self._legend_lines = list(lines)
        self._render_legend()

    def _render_legend(self) -> None:
        legend = self._layout.legend
        if legend is not None:
            legend.setText(bullet_markup(self._legend_lines, widget=legend))
            legend.setAccessibleName(
                "; ".join(f"{name}: {effect}" for name, effect in self._legend_lines)
            )

    def set_waiting(self, waiting: bool) -> None:
        """Show the "Used when ..." line while the sub-group's parent is not as it needs."""

        if self.hint is not None and self.hint.isHidden() == waiting:
            self.hint.setVisible(waiting)
            self._layout.invalidate()
            self.updateGeometry()

    @property
    def waiting(self) -> bool:
        return self.hint is not None and not self.hint.isHidden()

    def _apply_metrics(self) -> None:
        scale = _scale(self)
        self._layout.top = self.panel_top + round(PANEL_TOP * scale)
        self._layout.bottom = round(2 * scale)
        self._layout.icon_size = max(14, round(16 * scale))
        self._refresh_icon()
        self._layout.invalidate()

    def _refresh_icon(self) -> None:
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        x, y, width, height = self._layout.icon_rect
        if width <= 0:
            return
        colour = tint_colour(self.subgroup.tint, theme_tokens_for(self))
        icon = category_icon(self.subgroup.icon_name, colour.name())  # cached per colour
        with widget_painter(self) as painter:
            painter.drawPixmap(x, y, icon.pixmap(width, height))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._layout.heightForWidth(width)

    def sizeHint(self) -> QSize:
        return self._layout.sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self._layout.minimumSize()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._apply_metrics()
        elif event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self._refresh_icon()
            self._render_legend()


class GateHint(QLabel):
    """ "Used when AcoustID is on." above a parent's dependents, while the parent is not."""

    def __init__(self, text: str, depth: int) -> None:
        super().__init__(text)
        self.setObjectName("settingsGateHint")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        set_branch_depth(self, depth)


# -- notes as bullet lines ------------------------------------------------------------------------


def split_note(text: str) -> list[str]:
    """A note's sentences and clauses, one per bullet line."""

    pieces: list[str] = []
    for sentence in (part.strip() for part in text.replace("; ", ".\n").split(". ")):
        for clause in (part.strip() for part in sentence.split("\n")):
            if not clause:
                continue
            clause = clause[0].upper() + clause[1:]
            pieces.append(clause if clause.endswith((".", "!", "?", ")")) else f"{clause}.")
    return pieces


def bullet_markup(
    lines: Iterable[tuple[str, str]],
    *,
    current: int = -1,
    widget: QWidget | None = None,
    ink: str = "text2",
) -> str:
    """Bullet lines with a hanging indent: each ``(bold, text)`` pair (``bold`` may be empty);
    the ``current`` line's bullet is in the accent and its words in the text colour. ``ink``:
    the colour token of the other lines."""

    tokens = theme_tokens_for(widget)
    rows = []
    for index, (bold, text) in enumerate(lines):
        mark = tokens["accent"] if index == current else tokens["line_strong"]
        colour = tokens["text"] if index == current else tokens[ink]
        words = html.escape(text, quote=False)
        if bold:
            words = f"<b>{html.escape(bold, quote=False)}</b>: {words}"
        rows.append(
            f'<tr><td style="color:{mark}; padding-right:6px;">•</td>'
            f'<td style="color:{colour}; padding-bottom:2px;">{words}</td></tr>'
        )
    return f'<table cellspacing="0" cellpadding="0">{"".join(rows)}</table>'


class _NoteBullets(BulletLabel):
    """A note's sentences, in the normal text colour of the theme it shows now.

    0.9.2: it follows its own style changes. Following the box's, it read its theme before it had
    one, and a note could keep the light theme's grey on Midnight."""

    def __init__(self, note: QLabel) -> None:
        super().__init__("settingsNoteBullets")
        self._note = note
        self.setAccessibleName(note.text())
        self._render()

    def _render(self) -> None:
        lines = (("", line) for line in split_note(self._note.text()))
        self.setText(bullet_markup(lines, widget=self, ink="text"))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self._render()


class NoteBox(QFrame):
    """A note row's text as bullet lines in a soft box. The note's own label stays inside,
    hidden (its object name, text and owner as built)."""

    def __init__(self, note: QLabel) -> None:
        super().__init__()
        self.setObjectName("settingsNoteBox")
        self.note = note
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(0)
        self.bullets = _NoteBullets(note)
        layout.addWidget(self.bullets)
        layout.addWidget(note)
        note.hide()
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)


# -- a choice list's bullets ----------------------------------------------------------------------


def first_clause(effect: str) -> str:
    """An option's effect to its first clause ("nothing is sent after a write")."""

    text = " ".join(effect.replace("`", "").split())
    for stop in ("; ", ". ", ": "):
        head, found, _rest = text.partition(stop)
        if found and len(head) >= 12:
            text = head
    text = text.rstrip(".")
    if len(text) > 110:
        text = text[:109].rsplit(" ", 1)[0] + "…"
    return text


def choice_lines(options: Sequence[SettingOption]) -> list[tuple[str, str]]:
    """Each option's name (without "· Recommended") and the first clause of its effect."""

    return [
        (option.name.removesuffix(" · Recommended"), first_clause(option.effect))
        for option in options
    ]


def shared_choice_lines(rows: Sequence[Sequence[SettingOption]]) -> list[tuple[str, str]]:
    """The lines several rows with the same choices share: each choice's name and the first
    clause of its effect, the word that names each row's own field written as "value" ("A value
    is written only where the file has none")."""

    lines = [choice_lines(options) for options in rows]
    shared: list[tuple[str, str]] = []
    for index, (name, effect) in enumerate(lines[0]):
        words = [line[index][1].split() for line in lines]
        if all(len(each) == len(words[0]) for each in words):
            effect = " ".join(
                column[0] if len(set(column)) == 1 else "value"
                for column in zip(*words, strict=True)
            )
        shared.append((name, effect))
    return shared


class ChoiceBullets(BulletLabel):
    """A choice list's options as bullet lines under the setting's description; the current
    choice's bullet is in the accent."""

    def __init__(self, combo: QComboBox, options: Sequence[SettingOption]) -> None:
        super().__init__("settingsChoiceBullets")
        # It wraps within the names column: the column's default width leaves it out.
        self.setProperty(NATURAL_WIDTH_IGNORED, True)
        self._combo = combo
        self._options = tuple(options)
        self._lines = choice_lines(self._options)
        self.setAccessibleName("; ".join(f"{name}: {effect}" for name, effect in self._lines))
        combo.currentIndexChanged.connect(self._render)
        self._render()

    @property
    def combo(self) -> QComboBox:
        """The choice list it describes."""

        return self._combo

    def current(self) -> int:
        """The current choice's line (-1: none)."""

        value = self._combo.currentData()
        for index, option in enumerate(self._options):
            if option.value and option.value == value:
                return index
        # A list whose entries stand for one stored value (the naming presets for a naming
        # preset or Custom template): the one option no entry names.
        entries = {self._combo.itemData(row) for row in range(self._combo.count())}
        absent = [row for row, option in enumerate(self._options) if option.value not in entries]
        return absent[0] if len(absent) == 1 else -1

    def _render(self, *_args: object) -> None:
        self.setText(bullet_markup(self._lines, current=self.current(), widget=self))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self._render()


# -- the panel form -------------------------------------------------------------------------------


@dataclass(slots=True)
class _Panel:
    rect: QRect
    tint: int
    separators: list[int] = field(default_factory=list)
    branches: list[BranchRow] = field(default_factory=list)


class _PanelFormLayout(QFormLayout):
    """A section's form; tells its widget each time the rows move (the panels follow)."""

    def setGeometry(self, rect: QRect) -> None:
        # 0.9.10: a section gets its rows in turns, and its card grows a moment after each. Until
        # then a form without the height for them all takes it from its tallest row, so the
        # controls below jumped up and back under the pointer. The last rows wait below instead.
        needed = self.minimumHeightForWidth(rect.width())
        if needed > rect.height():
            rect = QRect(rect.topLeft(), QSize(rect.width(), needed))
        super().setGeometry(rect)
        owner = self.parentWidget()
        if isinstance(owner, PanelForm):
            owner.rows_moved()


class PanelForm(QWidget):
    """A section form whose sub-groups are framed panels (see the module)."""

    def __init__(self, object_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setProperty("settingsTransparent", True)
        self.setProperty("settingsPanelForm", True)
        form = _PanelFormLayout(self)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setSpacing(10)
        self._form = form
        self._panels: list[_Panel] | None = None
        self._flash: QRect | None = None
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(FLASH_MS)
        self._flash_timer.timeout.connect(self._end_flash)
        self._apply_metrics()

    @property
    def form(self) -> QFormLayout:
        return self._form

    def _apply_metrics(self) -> None:
        scale = _scale(self)
        self._form.setContentsMargins(
            round(PANEL_LEFT * scale), 0, round(PANEL_RIGHT * scale), round(PANEL_BOTTOM * scale)
        )

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._apply_metrics()
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.rows_moved()

    def rows_moved(self) -> None:
        """The rows moved (a layout pass): the panels are measured again when next painted."""

        self._panels = None
        self.update()

    # -- geometry ---------------------------------------------------------------------------

    def _row_widgets(self, row: int) -> tuple[QWidget | None, QWidget | None, QWidget | None]:
        def widget(role: QFormLayout.ItemRole) -> QWidget | None:
            found = form_row_widget(self._form, row, role)
            return found if found is not None and not found.isHidden() else None

        return (
            widget(QFormLayout.ItemRole.LabelRole),
            widget(QFormLayout.ItemRole.FieldRole),
            widget(QFormLayout.ItemRole.SpanningRole),
        )

    def headings(self) -> list[SubgroupHeading]:
        found: list[SubgroupHeading] = []
        for row in range(self._form.rowCount()):
            widget = form_row_widget(self._form, row, QFormLayout.ItemRole.SpanningRole)
            if isinstance(widget, SubgroupHeading):
                found.append(widget)
        return found

    def panels(self) -> list[_Panel]:
        """Each sub-group's panel: its rectangle, tint, hairlines and connectors."""

        if self._panels is None:
            self._panels = self._measure()
        return self._panels

    def _measure(self) -> list[_Panel]:
        panels: list[_Panel] = []
        scale = _scale(self)
        bottom_pad = round(PANEL_BOTTOM * scale)
        current: _Panel | None = None
        last_bottom = -1
        previous_bottom = -1
        after_hint = False
        wrapped = self._form.rowWrapPolicy() == QFormLayout.RowWrapPolicy.WrapAllRows
        for row in range(self._form.rowCount()):
            label, field_widget, span = self._row_widgets(row)
            if isinstance(span, SubgroupHeading):
                if current is not None:
                    current.rect.setBottom(last_bottom + bottom_pad)
                top = span.y() + span.panel_top
                current = _Panel(QRect(0, top, self.width(), 1), span.subgroup.tint)
                panels.append(current)
                last_bottom = span.geometry().bottom()
                previous_bottom = -1
                after_hint = False
                continue
            shown = [widget for widget in (label, field_widget, span) if widget is not None]
            if current is None or not shown:
                continue
            top = min(widget.y() for widget in shown)
            bottom = max(widget.geometry().bottom() for widget in shown)
            hint = isinstance(span, GateHint)
            if previous_bottom >= 0 and not hint and not after_hint:
                current.separators.append((previous_bottom + top) // 2 + 1)
            after_hint = hint
            first = label or span or field_widget
            depth = branch_depth(first) or branch_depth(field_widget)
            elbow_widget = label if label is not None else (span or field_widget)
            if elbow_widget is None:  # a row always has one; never painted without it
                continue
            elbow = elbow_widget.y() + first_line_centre(elbow_widget)
            if wrapped and depth and label is not None and field_widget is not None:
                # Narrow: the control sits under its name, from the column's left edge; the line
                # stops at the name, and the next dependent starts its own.
                current.branches.append(BranchRow(depth, top, label.geometry().bottom(), elbow))
                current.branches.append(
                    BranchRow(0, field_widget.y(), field_widget.geometry().bottom(), 0)
                )
            else:
                current.branches.append(BranchRow(depth, top, bottom, elbow))
            previous_bottom = bottom
            last_bottom = bottom
        if current is not None:
            current.rect.setBottom(min(self.height() - 1, last_bottom + bottom_pad))
        return panels

    # -- painting ---------------------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        panels = self.panels()
        if not panels and self._flash is None:
            return
        tokens = theme_tokens_for(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            left = self._form.contentsMargins().left()
            right = self._form.contentsMargins().right()
            radius = PANEL_RADIUS
            line = QColor(tokens["line"])
            for panel in panels:
                box = QRectF(panel.rect).adjusted(0.5, 0.5, -0.5, -0.5)
                path = QPainterPath()
                path.addRoundedRect(box, radius, radius)
                painter.fillPath(path, QColor(tokens["raised"]))
                painter.save()
                painter.setClipPath(path)
                painter.fillRect(
                    QRectF(box.left(), box.top(), PANEL_EDGE, box.height()),
                    tint_colour(panel.tint, tokens),
                )
                painter.restore()
                painter.setPen(QPen(line, 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
            if self._flash is not None:
                flash = QRectF(self._flash).adjusted(PANEL_EDGE + 2, -4, -2, 4)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(tokens["accent_bg"]))
                painter.drawRoundedRect(flash, 6, 6)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setPen(QPen(line, 1.0))
            for panel in panels:
                for y in panel.separators:
                    painter.drawLine(left, y, self.width() - right, y)
            strong = QColor(tokens["line_strong"])
            for panel in panels:
                paint_branches(painter, panel.branches, left, strong)

    # -- the brief tint of an opened row ------------------------------------------------------

    def row_of(self, widget: QWidget) -> int:
        """The form row that holds ``widget`` (-1: none)."""

        node: QWidget | None = widget
        while node is not None and node.parentWidget() is not self:
            node = node.parentWidget()
        if node is None:
            return -1
        position = cast(tuple[int, QFormLayout.ItemRole], self._form.getWidgetPosition(node))
        return position[0]

    def flash(self, widget: QWidget) -> bool:
        """Tint the row that holds ``widget`` for a moment (a search result or a status tile
        opened it)."""

        row = self.row_of(widget)
        if row < 0:
            return False
        shown = [part for part in self._row_widgets(row) if part is not None]
        if not shown:
            return False
        top = min(part.y() for part in shown)
        bottom = max(part.geometry().bottom() for part in shown)
        self._flash = QRect(0, top, self.width(), bottom - top + 1)
        self._flash_timer.start()
        self.update()
        return True

    @property
    def flashing(self) -> bool:
        return self._flash is not None

    def _end_flash(self) -> None:
        self._flash = None
        self.update()


# -- what waits for another setting ---------------------------------------------------------------


def control_state(control: QWidget | None) -> str:
    """A switch or choice as Settings shows it: "On", "Off", the choice's words."""

    if isinstance(control, QCheckBox):
        return "On" if control.isChecked() else "Off"
    if isinstance(control, QComboBox):
        return control.currentText().removesuffix(" · Recommended")
    return ""


class GateWatch(QObject):
    """Whether a parent setting's control is in the state a gate needs, and who to tell."""

    def __init__(self, control: QWidget, gate: Gate, parent: QObject) -> None:
        super().__init__(parent)
        self.control = control
        self.gate = gate
        self._listeners: list[Callable[[], None]] = []
        if isinstance(control, QCheckBox):
            control.toggled.connect(self._changed)
        elif isinstance(control, QComboBox):
            control.currentIndexChanged.connect(self._changed)

    def met(self) -> bool:
        control = self.control
        if isinstance(control, QCheckBox):
            return control.isChecked()
        if isinstance(control, QComboBox):
            if self.gate.unless:
                return control.currentData() not in self.gate.unless
            if not self.gate.values:
                return True
            return control.currentData() in self.gate.values
        return True

    def listen(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def _changed(self, *_args: object) -> None:
        for listener in list(self._listeners):
            listener()


@dataclass(slots=True)
class _GatedRow:
    form: QFormLayout
    editor: QWidget
    disabled_dependent: bool
    reasons: list[tuple[GateWatch, str]] = field(default_factory=list)


class GateBinder(QObject):
    """Greys every row that waits for a setting (see the module); measured when a parent's
    control changes, never on paint."""

    def __init__(
        self,
        find_control: Callable[[str], QWidget | None],
        name_of: Callable[[str], str],
        parent: QObject,
    ) -> None:
        super().__init__(parent)
        self._find = find_control
        self._name_of = name_of
        self._watches: dict[tuple[str, tuple[str, ...]], GateWatch] = {}
        self._rows: dict[int, _GatedRow] = {}
        self._by_form: dict[int, list[_GatedRow]] = {}
        # Rows whose form is hidden (another group, a folded Advanced): greyed when it shows,
        # so a switch others wait for restyles only what can be seen at once.
        self._waiting: dict[int, set[int]] = {}
        self._watched_forms: set[int] = set()

    def watch(self, gate: Gate, control_name: str) -> GateWatch | None:
        key = (gate.parent, gate.values or tuple(f"-{value}" for value in gate.unless))
        found = self._watches.get(key)
        if found is None:
            control = self._find(control_name)
            if control is None:
                return None
            found = GateWatch(control, gate, self)
            self._watches[key] = found
        return found

    def sentence(self, gate: Gate) -> str:
        return gate.sentence(self._name_of(gate.parent))

    def bind_row(
        self,
        form: QFormLayout,
        field_widget: QWidget,
        watch: GateWatch,
        *,
        disabled_dependent: bool,
    ) -> None:
        """``field_widget``'s row waits for ``watch``'s parent."""

        row = self._rows.get(id(field_widget))
        if row is None:
            row = _GatedRow(form, field_widget, disabled_dependent)
            self._rows[id(field_widget)] = row
            self._by_form.setdefault(id(form), []).append(row)
        row.reasons.append((watch, self.sentence(watch.gate)))
        watch.listen(partial(self._apply, row))
        self._apply(row)

    def bind_hint(self, hint: QWidget, watch: GateWatch) -> None:
        """Show ``hint`` (a "Used when ..." line) while ``watch``'s parent is not as needed."""

        def show() -> None:
            hint.setVisible(not watch.met())

        watch.listen(show)
        show()

    def bind_heading(self, heading: SubgroupHeading, watch: GateWatch) -> None:
        def show() -> None:
            heading.set_waiting(not watch.met())

        watch.listen(show)
        show()

    def apply_form(self, form: QFormLayout) -> None:
        """Again for ``form``'s rows (their labels were replaced or gained captions)."""

        for row in self._by_form.get(id(form), ()):
            self._apply(row)

    def unmet(self, field_widget: QWidget) -> list[str]:
        """Why ``field_widget``'s row is greyed now (empty: it is not)."""

        row = self._rows.get(id(field_widget))
        if row is None:
            return []
        return [reason for watch, reason in row.reasons if not watch.met()]

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget):
            layout = watched.layout()
            waiting = self._waiting.pop(id(layout), set()) if layout is not None else set()
            for row in self._by_form.get(id(layout), ()):
                if id(row) in waiting:
                    self._apply(row)
        return False

    def _apply(self, row: _GatedRow) -> None:
        holder = row.form.parentWidget()
        if holder is not None and not holder.isVisible():
            self._waiting.setdefault(id(row.form), set()).add(id(row))
            if id(holder) not in self._watched_forms:
                self._watched_forms.add(id(holder))
                holder.installEventFilter(self)
            return
        reasons = [reason for watch, reason in row.reasons if not watch.met()]
        greyed = bool(reasons)
        label = row.form.labelForField(row.editor)
        # The name dims (a restyle a widget, so only the name and the control: a switch others
        # wait for answers at once).
        title = label.title if isinstance(label, SettingsRowLabel) else label
        if isinstance(title, QWidget):
            _set_flag(title, GATE_UNMET_PROPERTY, greyed)
        for control in _focusable(row.editor):
            _set_flag(control, GREYED_PROPERTY, greyed and not row.disabled_dependent)
            base = control.property(_BASE_DESCRIPTION_PROPERTY)
            if not isinstance(base, str):
                base = control.accessibleDescription()
                control.setProperty(_BASE_DESCRIPTION_PROPERTY, base)
            control.setAccessibleDescription(" ".join([base, *reasons]).strip())


def _focusable(root: QWidget) -> Iterator[QWidget]:
    for widget in (root, *root.findChildren(QWidget)):
        if widget.focusPolicy() & Qt.FocusPolicy.TabFocus:
            yield widget


# -- the group's title and status line ------------------------------------------------------------


class GroupHeader(QWidget):
    """A group's icon tile, its title (Barlow, larger than a section's) and one-line summary,
    and how many settings it holds."""

    def __init__(self, icon: str, title: str, summary: str, meta: str) -> None:
        super().__init__()
        self.setObjectName("settingsGroupHeader")
        self.setProperty("settingsTransparent", True)
        self._icon = icon
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(2)
        self.tile = QLabel()
        self.tile.setObjectName("settingsGroupTile")
        self.tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tile.setFixedSize(44, 44)
        grid.addWidget(self.tile, 0, 0, 3, 1, Qt.AlignmentFlag.AlignTop)
        self.title = QLabel(title)
        self.title.setObjectName("settingsGroupHeading")
        self.title.setAccessibleName(title)
        self.title.setWordWrap(True)
        grid.addWidget(self.title, 0, 1)
        self.summary = QLabel(summary)
        self.summary.setObjectName("settingsGroupDescription")
        self.summary.setWordWrap(True)
        grid.addWidget(self.summary, 1, 1)
        self.meta = QLabel(meta)
        self.meta.setObjectName("settingsGroupMeta")
        self.meta.setWordWrap(True)
        grid.addWidget(self.meta, 2, 1)
        grid.setColumnStretch(1, 1)
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        tokens = theme_tokens_for(self)
        size = max(20, round(24 * _scale(self)))
        self.tile.setPixmap(category_icon(self._icon, tokens["accent"]).pixmap(size, size))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.StyleChange,
            QEvent.Type.FontChange,
            QEvent.Type.PaletteChange,
        ):
            scale = _scale(self)
            side = max(36, round(44 * scale))
            self.tile.setFixedSize(side, side)
            self._refresh_icon()


class StatusTile(QAbstractButton):
    """One switch other settings wait for: its name, its state, a link to it."""

    def __init__(
        self,
        name: str,
        control: QWidget,
        subgroup: SettingsSubgroup | None,
        open_setting: Callable[[], None],
    ) -> None:
        super().__init__()
        self.setObjectName("settingsStatusTile")
        self.name = name
        self.control = control
        self._tint = subgroup.tint if subgroup is not None else 1
        self._icon = subgroup.icon_name if subgroup is not None else "kind-check"
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # ``clicked`` carries ``checked``; the link takes no argument.
        self.clicked.connect(lambda _checked=False: open_setting())
        if isinstance(control, QCheckBox):
            control.toggled.connect(self._refresh)
        elif isinstance(control, QComboBox):
            control.currentIndexChanged.connect(self._refresh)
        self._refresh()

    @property
    def value(self) -> str:
        return control_state(self.control)

    def _refresh(self, *_args: object) -> None:
        self.setText(f"{self.name}: {self.value}")
        self.setAccessibleName(f"{self.name}: {self.value}")
        self.setAccessibleDescription(f"Opens {self.name} in this group.")
        self.setToolTip(f"{self.name}: {self.value}. Select to go to the setting.")
        self.update()

    def _metrics(self) -> tuple[int, int, int]:
        line = self.fontMetrics().height()
        tile = max(26, round(line * 1.6))
        return max(tile + 16, 2 * line + 18), tile, 12

    def sizeHint(self) -> QSize:
        height, tile, pad = self._metrics()
        text = max(
            self.fontMetrics().horizontalAdvance(self.name),
            self.fontMetrics().horizontalAdvance(self.value),
        )
        return QSize(pad + tile + 10 + min(text, 220) + pad, height)

    def minimumSizeHint(self) -> QSize:
        height, tile, pad = self._metrics()
        return QSize(pad + tile + 10 + 60 + pad, height)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            event.accept()
            self.click()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        tokens = theme_tokens_for(self)
        _height, tile, pad = self._metrics()
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            focused = self.hasFocus()
            painter.setPen(
                QPen(QColor(tokens["focus" if focused else "line"]), 2.0 if focused else 1.0)
            )
            painter.setBrush(QColor(tokens["raised2" if self.underMouse() else "surface"]))
            painter.drawRoundedRect(box, 10, 10)
            tile_box = QRectF(pad, (self.height() - tile) / 2, tile, tile)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(soft_fill(self._tint, tokens, 0.16))
            painter.drawRoundedRect(tile_box, 8, 8)
            icon = max(14, round(tile * 0.55))
            pixmap = category_icon(self._icon, tint_colour(self._tint, tokens).name()).pixmap(
                icon, icon
            )
            painter.drawPixmap(
                round(tile_box.center().x() - icon / 2),
                round(tile_box.center().y() - icon / 2),
                pixmap,
            )
            text_left = pad + tile + 10
            room = max(1, self.width() - text_left - pad)
            metrics = self.fontMetrics()
            small = self.font()
            small.setPointSizeF(max(7.0, small.pointSizeF() * 0.85))
            painter.setFont(small)
            painter.setPen(QColor(tokens["muted"]))
            top = (self.height() - 2 * metrics.height()) // 2
            painter.drawText(
                QRect(text_left, top, room, metrics.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                painter.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideRight, room),
            )
            bold = self.font()
            bold.setWeight(QFont.Weight.DemiBold)
            painter.setFont(bold)
            painter.setPen(QColor(tokens["text"]))
            painter.drawText(
                QRect(text_left, top + metrics.height(), room, metrics.height() + 2),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                painter.fontMetrics().elidedText(self.value, Qt.TextElideMode.ElideRight, room),
            )

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self.update()


class StatusStrip(QWidget):
    """At most ``STATUS_TILES`` tiles in one row, two rows of two in a narrow window."""

    def __init__(self, tiles: Sequence[StatusTile]) -> None:
        super().__init__()
        self.setObjectName("settingsStatusStrip")
        self.setProperty("settingsTransparent", True)
        self.setAccessibleName("Switches other settings wait for")
        self.tiles = list(tiles)[:STATUS_TILES]
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 4, 0, 4)
        grid.setSpacing(8)
        self._grid = grid
        self._columns = 0
        self.set_columns(STATUS_TILES)

    def set_columns(self, columns: int) -> None:
        if columns == self._columns:
            return
        self._columns = columns
        for tile in self.tiles:
            self._grid.removeWidget(tile)
        for index in range(STATUS_TILES):
            self._grid.setColumnStretch(index, 1 if index < columns else 0)
        for index, tile in enumerate(self.tiles):
            self._grid.addWidget(tile, index // columns, index % columns)

    @property
    def columns(self) -> int:
        return self._columns


__all__ = [
    "BRANCH_DEPTH_PROPERTY",
    "GATE_UNMET_PROPERTY",
    "GREYED_PROPERTY",
    "STATUS_TILES",
    "ChoiceBullets",
    "GateBinder",
    "GateHint",
    "GateWatch",
    "GroupHeader",
    "NoteBox",
    "PanelForm",
    "StatusStrip",
    "StatusTile",
    "SubgroupHeading",
    "bullet_markup",
    "choice_lines",
    "control_state",
    "first_clause",
    "shared_choice_lines",
    "soft_fill",
    "split_note",
    "tint_colour",
]
