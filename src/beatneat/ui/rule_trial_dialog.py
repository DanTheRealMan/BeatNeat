"""A comparison of the Settings draft. The only action here is to close it."""

from collections.abc import Callable
from html import escape
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.rule_trial import Factory, compare_rules
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import review_messages as words
from beatneat.ui.service_task import Progress, TaskRunner

_FIELDS = ("album", "artist", "cover", "filename", "plex")


def _label(key: str) -> str:
    return words.TRY_LABELS.get(key, words.TRY_UNKNOWN)()


def _tooltip(text: str) -> str:
    """Qt detects markup in tooltips. Keep paths and tags literal."""
    lines = "<br>".join(escape(line) for line in text.splitlines())
    return f"<qt>{lines}</qt>"


def _cell(field: str, side: dict[str, Any] | None) -> str:
    found = side and side.get(field)
    if not found:
        return words.TRY_UNKNOWN()
    value = found["value"]
    if field == "cover":
        value = _label(value)
    rule = _label(found["rule"])
    if "title_rule" in found:
        rule += " · " + _label(found["title_rule"])
    return f"{value}\n{rule}"


class RuleTrialDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        factory: Factory,
        selection: Callable[[], tuple[tuple[int, Path], ...]],
        count: int,
        changes: dict[str, object],
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(words.TRY_TITLE())
        self.setObjectName("ruleTrialDialog")
        self.resize(820, 540)
        layout = QVBoxLayout(self)
        intro = QLabel(words.TRY_SCOPE())
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.status = QLabel(words.TRY_WORKING())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.tracks = QComboBox()
        self.tracks.setAccessibleName(words.TRY_TRACK())
        self.tracks.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.tracks.setMinimumHeight(24)
        self.tracks.hide()
        layout.addWidget(self.tracks)
        from beatneat.ui.table_fit import explain_cut_titles

        self.table = QTableWidget(0, 3)
        explain_cut_titles(self.table.horizontalHeader())
        self.table.setAccessibleName(words.TRY_TITLE())
        self.table.setHorizontalHeaderLabels(
            [words.TRY_FIELD(), words.TRY_SAVED(), words.TRY_DRAFT()]
        )
        # Without a change there is nothing to compare: the saved rules alone.
        self.table.setColumnHidden(2, not changes)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.hide()
        layout.addWidget(self.table, 1)
        self.close_button = QPushButton(words.CANCEL())
        self.close_button.setMinimumSize(24, 24)
        self.close_button.clicked.connect(self.reject)
        layout.addWidget(self.close_button, alignment=Qt.AlignmentFlag.AlignRight)
        self._report: dict[str, Any] = {}
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._ready)
        self._runner.failed.connect(self._failed)
        self._runner.progress.connect(self._progress)
        self._start = monotonic()
        stop = self._stop = Event()

        def work(progress: Progress) -> dict[str, Any]:
            records = selection()
            if len(records) != count:
                raise ValueError
            with factory() as session:
                saved = UserSettingsRepository(session).read()
            result = compare_rules(
                factory,
                [key for key, _ in records],
                saved,
                changes,
                stopped=stop.is_set,
                progress=lambda done, total: progress(done, total, ""),
            )
            if result and any(
                item["path"] and Path(item["path"]) != path
                for item, (_, path) in zip(result["tracks"], records, strict=True)
            ):
                raise ValueError
            return result

        self._runner.start("compare", work)

    def done(self, result: int) -> None:
        self._stop.set()
        self._runner.leave_read()
        super().done(result)

    def _progress(self, phase: str, done: int, total: int, text: str) -> None:
        remaining = (monotonic() - self._start) * (total - done) / done
        self.status.setText(words.TRY_PROGRESS(done=done, total=total, seconds=round(remaining)))

    def _failed(self, phase: str, message: str) -> None:
        self.status.setText(words.TRY_FAILED())
        self.close_button.setText(words.CLOSE())

    def _ready(self, phase: str, report: dict[str, Any]) -> None:
        if self._stop.is_set():
            return
        self._report = report
        self.status.setText(words.TRY_LIMITS())
        self.close_button.setText(words.CLOSE())
        for index, item in enumerate(report["tracks"], 1):
            self.tracks.addItem(f"{index} · {item['path'] or words.TRY_UNKNOWN()}")
        self.tracks.currentIndexChanged.connect(self._show_track)
        self.tracks.show()
        self.table.show()
        self._show_track(0)
        self.tracks.setFocus()

    def _show_track(self, index: int) -> None:
        tracks = self._report["tracks"]
        item = tracks[index]
        self.tracks.setToolTip(_tooltip(self.tracks.currentText()))
        fields = (*_FIELDS, "keeper") if len(tracks) > 1 else _FIELDS
        self.table.setRowCount(len(fields))
        for row, field in enumerate(fields):
            self._put(row, 0, _label(field))
            for column, key in enumerate(("saved", "draft"), 1):
                value = self._keepers(key) if field == "keeper" else _cell(field, item[key])
                self._put(row, column, value)
        self.table.resizeRowsToContents()

    def _keepers(self, key: str) -> str:
        paths = {row["record_id"]: row["path"] for row in self._report["tracks"]}
        winners = self._report["keepers"][key]
        if not winners:
            return words.TRY_UNKNOWN()
        return "\n".join(
            f"{paths[entry['record_id']]}\n{_label(entry['rule'])}" for entry in winners
        )

    def _put(self, row: int, column: int, text: str) -> None:
        item = QTableWidgetItem(text)
        item.setToolTip(_tooltip(text))
        self.table.setItem(row, column, item)
