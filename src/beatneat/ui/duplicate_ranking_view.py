"""The ranking steps and their values from the saved duplicate decision."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QPalette, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as msg
from beatneat.ui.duplicate_ranking_text import policy_text, step_label, step_value
from beatneat.ui.duplicates_presenter import copy_heading, file_name
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.theme import SPACE

_STATES = {
    "tie": msg.DUP_RANK_TIE,
    "decides": msg.DUP_CARD_DECIDES,
    "not_needed": msg.DUP_RANK_NOT_NEEDED,
}


def _result(state: str) -> str:
    form = _STATES.get(state)
    return form() if form else ""


class DuplicateRankingView(QWidget):
    def __init__(self, parent: QWidget | None = None, *, ladder: bool = False) -> None:
        super().__init__(parent)
        self._ladder = ladder
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        self.toggle = QCheckBox(msg.DUP_RANK_SHOW(), self)
        self.toggle.setObjectName("duplicateRankingToggle")
        self.toggle.setMinimumHeight(24)
        self.toggle.toggled.connect(self._show_steps)
        outer.addWidget(self.toggle)
        self.toggle.setVisible(not ladder)
        self._body = QWidget(self)
        self._body.setVisible(False)
        self._layout = QVBoxLayout(self._body)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        outer.addWidget(self._body)
        self._rounds: Sequence[Mapping[str, Any]] = ()
        self._rules: Sequence[str] = ()
        self._compact = False
        self._selected_copy: str | None = None
        self.hide()

    def set_compact_layout(self, compact: bool, selected_copy: str | None) -> None:
        if (compact, selected_copy) == (self._compact, self._selected_copy):
            return
        self._compact, self._selected_copy = compact, selected_copy
        if not self._ladder and self.toggle.isChecked():
            self._show_steps(True)

    def set_ranking(self, rules: Sequence[str], rounds: Sequence[Mapping[str, Any]]) -> None:
        if (self._rules, self._rounds) == (rules, rounds):
            return
        self._rules = rules
        self._rounds = rounds
        self.setVisible(bool(rounds))
        if self._ladder or self.toggle.isChecked():
            self._show_steps(True)

    def _show_steps(self, shown: bool) -> None:
        self._body.setVisible(shown and bool(self._rounds))
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()
        if not shown or not self._rounds:
            return
        if self._ladder:
            caption = self._label(msg.DUP_RANK_ORDER(), "label")
            self._layout.addWidget(caption)
            if self._rules:
                self._layout.addWidget(
                    self._label("\n".join(map(policy_text, self._rules)), "body")
                )
            for round_data in self._rounds:
                self._add_ladder_round(round_data)
            return
        if self._rules:
            policy = QLabel("\n".join(map(policy_text, self._rules)), self._body)
            policy.setTextFormat(Qt.TextFormat.PlainText)
            policy.setWordWrap(True)
            self._layout.addWidget(policy)
        for round_data in self._rounds:
            self._layout.addWidget(self._table(round_data))

    def _label(self, words: str, style: str) -> QLabel:
        label = QLabel(words, self._body)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setProperty("typeStyle", style)
        label.setWordWrap(True)
        return label

    def _add_ladder_round(self, round_data: Mapping[str, Any]) -> None:
        paths = tuple(str(path) for path in round_data["paths"])
        winner = str(round_data.get("kept") or "")
        if len(self._rounds) > 1 and winner:
            title = self._label(msg.DUP_RANK_KEPT(file=file_name(winner)), "bodyStrong")
            title.setToolTip(winner)
            self._layout.addWidget(title)
        for step in round_data["steps"]:
            state = str(step.get("state") or "")
            decides = state == "decides"
            frame = QFrame(self._body)
            frame.setObjectName("duplicateRankingStep")
            frame.setProperty("decides", decides)
            row = QHBoxLayout(frame)
            row.setContentsMargins(SPACE[2], 2, SPACE[2], 2)
            row.setSpacing(SPACE[2])
            detail = QVBoxLayout()
            detail.setSpacing(0)
            label = self._label(step_label(step), "bodyStrong" if decides else "body")
            detail.addWidget(label)
            values = {
                path: step_value(step, value)
                for path, value in zip(paths, step["values"], strict=False)
            }
            evidence = "\n".join(f"{copy_heading(path)}: {value}" for path, value in values.items())
            label.setToolTip(evidence)
            label.setAccessibleDescription(evidence)
            if decides and (winning_value := values.get(winner)):
                other_values = dict.fromkeys(
                    value for path, value in values.items() if path != winner
                )
                comparison = (
                    msg.DUP_RANK_AGAINST(value=winning_value, others=", ".join(other_values))
                    if other_values
                    else winning_value
                )
                value_label = self._label(comparison, "caption")
                detail.addWidget(value_label)
            row.addLayout(detail, 1)
            result = self._label(_result(state), "caption")
            if decides:
                result.setProperty("tone", "accent")
                result.setProperty("emphasis", "solid")
            row.addWidget(result, 0, Qt.AlignmentFlag.AlignTop)
            self._layout.addWidget(frame)

    def _table(self, round_data: Mapping[str, Any]) -> QTableView:
        paths = tuple(str(path) for path in round_data["paths"])
        table = QTableView(self._body)
        table.setObjectName("duplicateRankingSteps")
        explain_cut_titles(table.horizontalHeader())
        table.setAccessibleName(msg.DUP_RANK_AUTOMATIC(files=", ".join(map(file_name, paths))))
        model = QStandardItemModel(table)
        shown_paths = (
            [path for path in paths if path == self._selected_copy] if self._compact else paths
        )
        model.setHorizontalHeaderLabels(
            (msg.DUP_RANK_STEP(), *(map(copy_heading, shown_paths)), msg.DUP_RANK_RESULT())
        )
        for column, path in enumerate(shown_paths, start=1):
            item = model.horizontalHeaderItem(column)
            if item is not None:
                item.setToolTip(path)
        strong = QFont(table.font())
        strong.setWeight(QFont.Weight.DemiBold)
        highlight = table.palette().color(QPalette.ColorRole.AlternateBase)
        for step in round_data["steps"]:
            state = str(step.get("state"))
            by_path = dict(zip(paths, step["values"], strict=False))
            values = [
                step_label(step),
                *(step_value(step, by_path.get(path)) for path in shown_paths),
                _result(state),
            ]
            cells = [QStandardItem(value) for value in values]
            for cell, value in zip(cells, values, strict=True):
                cell.setEditable(False)
                cell.setToolTip(value)
                if state == "decides":
                    cell.setFont(strong)
                    cell.setBackground(highlight)
            model.appendRow(cells)
        table.setModel(model)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setShowGrid(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(27)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.horizontalHeader().setMinimumSectionSize(124)
        table.horizontalHeader().setStretchLastSection(True)
        table.setColumnWidth(0, 220)
        if self._compact:
            header = table.horizontalHeader()
            header.setMinimumSectionSize(72)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(
                model.columnCount() - 1, QHeaderView.ResizeMode.ResizeToContents
            )
        # 0.8.64: as tall as its header, its rows and a needed horizontal scroll bar, measured
        # (27 px a row plus 64 px left a band under the rows). The tables keep their rows'
        # height; the reasons pane they are in fills the height and scrolls them.
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.verticalHeader().sectionResized.connect(lambda *_: _fit_rows(table))
        table.horizontalScrollBar().rangeChanged.connect(lambda *_: _fit_rows(table))
        _fit_rows(table)
        return table


def _fit_rows(table: QTableView) -> None:
    """Make ``table`` exactly as tall as its header, its rows and a needed scroll bar."""

    table.ensurePolished()
    header = table.horizontalHeader()
    header.ensurePolished()
    bar = table.horizontalScrollBar()
    scroll = bar.sizeHint().height() if bar.maximum() > 0 else 0
    table.setFixedHeight(
        header.sizeHint().height()
        + table.verticalHeader().length()
        + 2 * table.frameWidth()
        + scroll
    )
