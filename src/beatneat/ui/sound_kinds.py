"""The kinds of files that the Sound workshop works on, such as only WAV and SHN (0.9.11)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping
from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPushButton, QWidget

from beatneat.messages import display_number
from beatneat.ui import review_messages as labels
from beatneat.ui.wrapping_row import WrappingRowLayout

# The other extensions of a kind.
_ALSO: Final[Mapping[str, tuple[str, ...]]] = {"wav": ("wave",), "aiff": ("aif", "aifc")}
_KIND: Final = {other: kind for kind, others in _ALSO.items() for other in others}


def kind_of(suffix: str) -> str:
    """The kind of files an extension (".WAVE") belongs to ("wav")."""

    bare = suffix.removeprefix(".").casefold()
    return _KIND.get(bare, bare)


def kinds_in(counts: Mapping[str, int]) -> Counter[str]:
    """How many files there are of each kind, from the same by extension."""

    kinds: Counter[str] = Counter()
    for suffix, count in counts.items():
        kinds[kind_of(suffix)] += count
    return kinds


def suffixes_of(kinds: Collection[str]) -> list[str]:
    return sorted(end for kind in kinds for end in (kind, *_ALSO.get(kind, ())))


class KindChips(QWidget):
    """The kinds of files of the choice with their numbers; any of them can be on."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageChips")
        self.setAccessibleName(labels.CONVERT_KINDS())
        self.buttons: dict[str, QPushButton] = {}
        self._row = WrappingRowLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(6)

    def show_kinds(self, counts: Mapping[str, int | None], chosen: Collection[str] | None) -> None:
        """One chip for each kind, the largest first; ``chosen`` None is every kind."""

        order = sorted(counts, key=lambda kind: (-(counts[kind] or 0), kind))
        if order != list(self.buttons):
            for button in self.buttons.values():
                self._row.removeWidget(button)
                button.hide()
                button.setParent(None)
                button.deleteLater()
            self.buttons = {}
            for kind in order:
                button = QPushButton()
                button.setObjectName("toolPageChip")
                button.setProperty("actionIcon", "none")
                button.setCheckable(True)
                button.setToolTip(labels.CONVERT_KIND_TIP(kind=kind.upper()))
                button.clicked.connect(self.changed)
                self._row.addWidget(button)
                self.buttons[kind] = button
        for kind, button in self.buttons.items():
            count, name = counts[kind], kind.upper()
            button.setText(name if count is None else f"{name}  {display_number(count)}")
            button.setAccessibleName(
                name if count is None else labels.TOOL_PAGE_CHIP_COUNT(name=name, n=count)
            )
            button.setChecked(chosen is None or kind in chosen)
        self.setVisible(bool(self.buttons))

    def chosen(self) -> frozenset[str]:
        return frozenset(kind for kind, button in self.buttons.items() if button.isChecked())

    def every(self) -> bool:
        return all(button.isChecked() for button in self.buttons.values())
