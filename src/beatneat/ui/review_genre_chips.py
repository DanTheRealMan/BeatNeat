"""Wrapping Review genre chips: one reversible choice per proposed genre, and (0.8.65) one per
current genre that may be kept beside the proposed ones.

The proposed row (``proposed=True``) is as before: every proposed genre is a toggle, on by
default. The current row shows the file's genres; the rule for keeping them:

* with the Genre row's **Keep** ticked, every current genre stays and none can be chosen one by
  one: the row shows plain chips (``offered`` is empty);
* with Keep unticked, a current genre that is **not** among the proposed ones is a toggle, off by
  default: turned on, it is kept as an additional genre, after the proposed ones;
* a current genre that is already proposed is never a toggle (it could only be added twice), and
  neither is a junk genre (never offered).

What may be offered is decided by the caller (``ReviewFieldsController``, with the genre
policy); this widget draws the choice and remembers it across a redraw of the same track.
"""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QLabel, QPushButton, QSizePolicy, QWidget

from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.wrapping_row import WrappingRowLayout


class ReviewGenreChips(QWidget):
    changed = Signal()

    def __init__(self, *, proposed: bool = False) -> None:
        super().__init__()
        self._proposed = proposed
        self._names: tuple[str, ...] = ()
        # 0.8.65 (current row): the genres offered to be kept one by one, the ones kept, why a
        # genre is not offered (its tooltip), and the chip the reviewer toggled last.
        self._offered: frozenset[str] = frozenset()
        self._kept: set[str] = set()
        self._reasons: dict[str, str] = {}
        self.last_toggled: str | None = None
        self._chips: dict[str, QLabel | QPushButton] = {}
        self._width_timer = deferred_layout_timer(self, self._fit_chips)
        self._layout = WrappingRowLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setObjectName("reviewProposedGenreChips" if proposed else "reviewCurrentGenreChips")
        self.setAccessibleName("Proposed genres" if proposed else "Current genres")

    def set_genres(
        self,
        names: tuple[str, ...],
        *,
        included: frozenset[str] | None = None,
        offered: frozenset[str] = frozenset(),
        reasons: Mapping[str, str] | None = None,
    ) -> None:
        """Show ``names``. Proposed row: ``included`` are the genres switched on (None: as they
        are; all on when first shown). Current row: ``offered`` are the genres that may be kept
        one by one (the others are plain chips; ``reasons`` says why, per genre)."""

        offered = frozenset() if self._proposed else offered & frozenset(names)
        if not self._proposed:
            self._reasons = dict(reasons or {})
            if not names:
                self._kept.clear()  # no track shown: nothing is kept for the next one
        if names != self._names or offered != self._offered:
            self._names = names
            self._offered = offered
            while (item := self._layout.takeAt(0)) is not None:
                widget = item.widget()
                if widget is not None:
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
            self._chips.clear()
            for name in names:
                chip: QLabel | QPushButton
                if self._proposed:
                    button = QPushButton()
                    button.setObjectName("reviewProposedGenreChip")
                    button.setCheckable(True)
                    button.setChecked(included is None or name in included)
                    button.toggled.connect(lambda _checked, key=name: self._choice_changed(key))
                    chip = button
                elif name in offered:
                    button = QPushButton()
                    button.setObjectName("reviewCurrentGenreChip")
                    button.setCheckable(True)
                    button.setChecked(name in self._kept)
                    button.toggled.connect(lambda _checked, key=name: self._keep_changed(key))
                    chip = button
                else:
                    chip = QLabel(name)
                    chip.setTextFormat(Qt.TextFormat.PlainText)
                chip.setProperty("proposalGenre", True)
                self._layout.addWidget(chip)
                self._chips[name] = chip
        for name, chip in self._chips.items():
            if isinstance(chip, QPushButton) and self._proposed and included is not None:
                chip.blockSignals(True)
                chip.setChecked(name in included)
                chip.blockSignals(False)
            self._style_chip(name, chip)

    def set_approved(self, approved: bool) -> None:
        """Give selected genres the same approved outline as other proposed values."""

        value = True if approved and self._names and not self.isHidden() else None
        if self.property("approved") == value:
            return
        self.setProperty("approved", value)
        # The selector depends on the row, but the buttons draw the outlines.
        for chip in self._chips.values():
            chip.style().unpolish(chip)
            chip.style().polish(chip)
            chip.update()

    def selected_genres(self) -> tuple[str, ...]:
        """Proposed row: the proposed genres switched on, in order."""

        if not self._proposed:
            return ()
        return tuple(
            name
            for name, chip in self._chips.items()
            if isinstance(chip, QPushButton) and chip.isChecked()
        )

    def kept_genres(self) -> tuple[str, ...]:
        """Current row: the current genres kept one by one, in the file's order (only those
        offered now: a choice made before the Genre row's Keep was ticked counts again when
        Keep is unticked)."""

        if self._proposed:
            return ()
        return tuple(name for name in self._names if name in self._offered and name in self._kept)

    def set_kept(self, names: frozenset[str]) -> None:
        """Current row: keep exactly ``names`` (one not offered now is kept once it is offered:
        an approval's choice is restored before the row is drawn). No ``changed`` signal: the
        caller is setting the state."""

        if self._proposed:
            return
        self._kept = set(names)
        for name, chip in self._chips.items():
            if isinstance(chip, QPushButton):
                chip.blockSignals(True)
                chip.setChecked(name in self._kept)
                chip.blockSignals(False)
                self._style_chip(name, chip)

    def restore_all(self) -> None:
        self.set_genres(self._names, included=frozenset(self._names))
        self.changed.emit()

    def deselect_all(self) -> None:
        """Proposed row: switch every proposed genre off (no ``changed`` signal)."""

        if self._proposed:
            self.set_genres(self._names, included=frozenset())

    def _choice_changed(self, name: str) -> None:
        self.last_toggled = name
        self._style_chip(name, self._chips[name])
        self.changed.emit()

    def _keep_changed(self, name: str) -> None:
        chip = self._chips[name]
        if isinstance(chip, QPushButton) and chip.isChecked():
            self._kept.add(name)
        else:
            self._kept.discard(name)
        self.last_toggled = name
        self._style_chip(name, chip)
        self.changed.emit()

    def _style_chip(self, name: str, chip: QLabel | QPushButton) -> None:
        if not isinstance(chip, QPushButton):
            chip.setText(
                chip.fontMetrics().elidedText(
                    name, Qt.TextElideMode.ElideRight, max(16, self.width() - 14)
                )
            )
            reason = self._reasons.get(name)
            chip.setToolTip(f"{name} · {reason}" if reason else name)
            return
        selected = chip.isChecked()
        suffix = " ×" if selected else " +"  # noqa: RUF001 - multiplication sign is a remove icon
        available = max(16, self.width() - 18 - chip.fontMetrics().horizontalAdvance(suffix))
        text = chip.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, available)
        chip.setText(text.replace("&", "&&") + suffix)
        if self._proposed:
            action = "Remove" if selected else "Put back"
            chip.setAccessibleName(f"{action} {name}")
            chip.setToolTip(f"{action} {name}")
            rejected = not selected
            if chip.property("proposalGenreRemoved") != rejected:
                chip.setProperty("proposalGenreRemoved", rejected)
                chip.style().unpolish(chip)
                chip.style().polish(chip)
            return
        chip.setAccessibleName(
            f"Stop keeping {name}" if selected else f"Keep {name} as an additional genre"
        )
        chip.setToolTip(
            f"{name} is kept as an additional genre, after the proposed ones. Click to drop it."
            if selected
            else f"Keep {name} as an additional genre, after the proposed ones."
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._width_timer.start()

    def _fit_chips(self) -> None:
        for name, chip in self._chips.items():
            self._style_chip(name, chip)
