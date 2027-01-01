"""A tool's filters and options: the rows above its results.

0.9.9: moved out of ``tool_run.py``. ``CountChips`` are the redesigned pages' chips above the
results ("To repair 9"): one is chosen, each says how many results it holds.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QDir, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QWidget,
)

from beatneat.messages import display_number
from beatneat.ui import review_messages as labels
from beatneat.ui.focus_order import one_tab_stop
from beatneat.ui.page_parts import show_part
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.tool_choices import ResponsiveChoice
from beatneat.ui.tool_model import ToolFilter, ToolOption
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.wrapping_row import WrappingRowLayout


def _clear(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget() if item is not None else None
        if widget is not None:
            widget.hide()
            widget.deleteLater()


def _grow(widget: QWidget) -> None:
    policy = widget.sizePolicy()
    policy.setHorizontalStretch(1)
    widget.setSizePolicy(policy)


class _NamedField(QWidget):
    """A field with its name before it. They stay together on a line; where even one field is
    too wide, its name stands above it."""

    def __init__(self, *parts: QWidget, grows: bool) -> None:
        super().__init__()
        row = WrappingRowLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for part in parts:
            row.addWidget(part)
        if grows:
            _grow(self)


class FilterRow(QWidget):
    """The tool's filters (an audit reads them; a live one narrows the list). They wrap onto
    more lines when the page is narrow or the words are long."""

    # The changed filter's key, and Enter in a text box the audit reads.
    changed = Signal(str)
    submitted = Signal()

    def __init__(self, *, browse: bool = False) -> None:
        super().__init__()
        self.setObjectName("toolRunFilters")
        # 0.9.9: a redesigned page names each field and offers a folder dialog for a folder.
        self._browse = browse
        self.widgets: dict[str, QLineEdit | QComboBox] = {}
        self._row = WrappingRowLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(8)
        self.hide()

    def build(self, filters: Sequence[ToolFilter], text: Callable[[str], str]) -> None:
        """Show ``filters``; ``text`` gives the words of the tool's own texts."""

        _clear(self._row)
        self.widgets = {}
        for spec in filters:
            widget: QLineEdit | QComboBox
            if spec.kind == "choice":
                combo = QComboBox()
                for words, value in spec.choices:
                    combo.addItem(words if spec.choices_are_data else text(words), value)
                combo.currentIndexChanged.connect(
                    lambda _index, key=spec.key: self.changed.emit(key)
                )
                widget = combo
                # 0.9.8: a choice says what it chooses (a text box has its placeholder).
                caption = QLabel(text(spec.label))
                caption.setObjectName(f"toolRunFilterLabel_{spec.key}")
                caption.setBuddy(combo)
                self._row.addWidget(_NamedField(caption, combo, grows=False))
            else:
                edit = QLineEdit()
                edit.setPlaceholderText(text(spec.placeholder))
                enable_search_clear(edit)
                edit.textChanged.connect(lambda _text, key=spec.key: self.changed.emit(key))
                if not spec.live:
                    # Enter audits with the filter.
                    edit.returnPressed.connect(self.submitted)
                widget = edit
                _grow(edit)
                parts: list[QWidget] = [edit]
                if self._browse:
                    caption = QLabel(text(spec.label))
                    caption.setObjectName(f"toolRunFilterLabel_{spec.key}")
                    caption.setBuddy(edit)
                    parts.insert(0, caption)
                if self._browse and spec.browse:
                    button = QPushButton(labels.TOOL_PAGE_BROWSE())
                    button.setObjectName(f"toolRunBrowse_{spec.key}")
                    button.setProperty("actionIcon", "none")
                    button.setAccessibleName(f"{text(spec.label)}: {labels.TOOL_PAGE_BROWSE()}")
                    button.clicked.connect(lambda _checked=False, field=edit: self._folder(field))
                    parts.append(button)
                self._row.addWidget(_NamedField(*parts, grows=True) if len(parts) > 1 else edit)
            widget.setObjectName(f"toolRunFilter_{spec.key}")
            widget.setAccessibleName(text(spec.label))
            widget.setToolTip(
                text(spec.tooltip)
                or (labels.TOOL_RUN_FILTER_LIVE() if spec.live else labels.TOOL_RUN_FILTER_ENTER())
            )
            self.widgets[spec.key] = widget
        show_part(self, bool(filters))

    def _folder(self, field: QLineEdit) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, labels.TOOL_PAGE_BROWSE_TITLE(), field.text().strip()
        )
        if folder:
            field.setText(QDir.toNativeSeparators(folder))


class OptionRow(QWidget):
    """The tool's check boxes that its audit or preview reads."""

    changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolRunOptions")
        self.boxes: dict[str, QCheckBox] = {}
        self._row = WrappingRowLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(16)
        self._row.setLineSpacing(8)
        self.hide()

    def build(self, options: Sequence[ToolOption], text: Callable[[str], str]) -> None:
        _clear(self._row)
        self.boxes = {}
        for spec in options:
            box = WrappingCheckBox(text(spec.label))
            box.setObjectName(f"toolRunOption_{spec.key}")
            box.setAccessibleName(text(spec.label))
            box.setToolTip(text(spec.tooltip))
            box.setChecked(spec.default)
            box.toggled.connect(lambda _checked, key=spec.key: self.changed.emit(key))
            self.boxes[spec.key] = box
            self._row.addWidget(box)
        self.setVisible(bool(options))


@dataclass(frozen=True, slots=True)
class CountChip:
    """One chip: the value it filters by, its words and what it means (its tooltip)."""

    value: str
    text: str
    tooltip: str = ""


class CountChips(ResponsiveChoice):
    """Filter chips with the number of results in each. Exactly one is chosen.

    The counts are for the whole result, never for the page that is loaded; a chip whose count
    is not known shows none. The chips wrap onto more lines when the page is narrow."""

    chosen = Signal(str)

    def __init__(
        self, chips: Sequence[CountChip] = (), *, lines: int = 2, caption: str = ""
    ) -> None:
        super().__init__(caption or labels.TOOL_PAGE_CHIPS(), lines=lines)
        self.setObjectName("toolPageChips")
        self.setAccessibleName(labels.TOOL_PAGE_CHIPS())
        self.chips: tuple[CountChip, ...] = ()
        self.buttons: dict[str, QPushButton] = {}
        self._counts: dict[str, int] = {}
        # 0.9.10: the chips that are not offered, and the one that stays when it holds nothing
        # ("": every chip does).
        self._not_offered: set[str] = set()
        self._keeps = ""
        self._decides = False
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._group.buttonToggled.connect(lambda _button, _on: self._show_offered())
        self._row = self.row_layout
        self.set_chips(chips)

    def set_chips(self, chips: Sequence[CountChip]) -> None:
        """Show ``chips``; the first one is chosen (nothing is emitted)."""

        for button in self.buttons.values():
            self._group.removeButton(button)
            self._row.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.chips = tuple(chips)
        self.buttons, self._counts, self._not_offered, self._keeps = {}, {}, set(), ""
        self._decides = False
        for chip in self.chips:
            button = QPushButton()
            button.setObjectName("toolPageChip")
            button.setProperty("actionIcon", "none")
            button.setCheckable(True)
            button.setAutoExclusive(True)  # to a screen reader: one of these, not a tick box
            button.setToolTip(chip.tooltip)
            button.clicked.connect(lambda _checked=False, value=chip.value: self._chosen(value))
            self._group.addButton(button)
            self._row.addWidget(button)
            self.buttons[chip.value] = button
        if self.chips:
            self.buttons[self.chips[0].value].setChecked(True)
        self._show_counts()
        show_part(self, bool(self.chips))

    def offer(self, value: str, offered: bool, *, choose: bool = False) -> None:
        """Show or hide one chip (nothing is emitted). ``choose``: it is the chosen one now. The
        first of the others takes the place of a chosen one that goes."""

        button = self.buttons.get(value)
        if button is None:
            return
        self._decides = True
        self._not_offered = self._not_offered - {value} if offered else self._not_offered | {value}
        others = (other for other in self.buttons.values() if other is not button)
        if offered and choose:
            button.setChecked(True)
        elif not offered and button.isChecked() and (first := next(others, None)) is not None:
            first.setChecked(True)
        self._show_offered()

    def hide_empty(self, but: str) -> None:
        """Show only the chips that hold something, the chosen one and ``but``."""

        self._keeps, self._decides = but, True
        self._show_offered()

    def _show_offered(self) -> None:
        # A page that never says what is offered hides its chips itself (Research does).
        for value, button in self.buttons.items() if self._decides else ():
            empty = bool(self._keeps) and value != self._keeps and self._counts.get(value) == 0
            button.setVisible(value not in self._not_offered and (not empty or button.isChecked()))
        one_tab_stop(self.buttons.values())
        self.adapt()

    def set_counts(self, counts: Mapping[str, int]) -> None:
        """How many results each chip holds; a value left out shows no number."""

        if dict(counts) != self._counts:
            self._counts = dict(counts)
            self._show_counts()

    def count(self, value: str) -> int | None:
        return self._counts.get(value)

    def _show_counts(self) -> None:
        for chip in self.chips:
            count = self._counts.get(chip.value)
            button = self.buttons[chip.value]
            plain = chip.text.replace("&", "&&")
            if count is None:
                button.setText(plain)
                button.setAccessibleName(chip.text)
            else:
                button.setText(f"{plain}  {display_number(count)}")
                button.setAccessibleName(labels.TOOL_PAGE_CHIP_COUNT(name=chip.text, n=count))
        self._show_offered()

    def value(self) -> str:
        return next((value for value, button in self.buttons.items() if button.isChecked()), "")

    def set_value(self, value: str) -> None:
        """Choose a chip (as a click does); an unknown value changes nothing."""

        button = self.buttons.get(value)
        if button is not None and not button.isChecked():
            button.setChecked(True)
            self.chosen.emit(value)

    def _chosen(self, value: str) -> None:
        self.chosen.emit(value)


__all__ = ["CountChip", "CountChips", "FilterRow", "OptionRow"]
