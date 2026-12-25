"""The Files that changed by themselves form. Opening it never starts a file check."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import (
    QDesktopServices,
    QIcon,
    QResizeEvent,
    QShowEvent,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QBoxLayout,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableView,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import text

from beatneat.application.comparison_export import save_list
from beatneat.automation.changed_files import FINDINGS, OPERATION, SAVES, SOURCES, SPEEDS
from beatneat.messages import display_date, display_number
from beatneat.ui import review_messages as w
from beatneat.ui.action_icons import set_action_icon, state_glyph_pixmap
from beatneat.ui.home_decisions import duration_text
from beatneat.ui.operation_run_job import OperationRunJob, ServerFactory
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.tool_catalog import tool_steps
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS, STEP_RUN, StepIndicator

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_RESULTS = {
    "different": w.CHANGED_DIFFERENT,
    "sound": w.CHANGED_SOUND,
    "conflict": w.CHANGED_CONFLICT,
    "saved": w.CHANGED_SAVED,
    "tags": w.CHANGED_TAGS_ROW,
    "sound_saved": w.CHANGED_SOUND_ROW,
    "sound_lost": w.CHANGED_SOUND_LOST_ROW,
    "sound_uncertain": w.CHANGED_SOUND_UNCERTAIN_ROW,
    "written": w.CHANGED_WRITTEN,
    "missing": w.CHANGED_MISSING,
    "unreadable": w.CHANGED_UNREADABLE,
    "unstable": w.CHANGED_UNSTABLE,
    "audio_unknown": w.CHANGED_AUDIO_UNKNOWN,
    "uncovered": w.CHANGED_UNCOVERED,
    "remembered": w.CHANGED_REMEMBERED,
    "accepted": w.CHANGED_ACCEPTED,
    "audio_same": w.CHANGED_AUDIO_SAME,
    "same": w.CHANGED_SAME,
}
_SOURCES = {
    SOURCES["duplicates"]: w.CHANGED_DUPLICATES,
    SOURCES["manifest"]: w.CHANGED_MANIFEST,
    SOURCES["remembered"]: w.CHANGED_THIS_PAGE,
    SOURCES["beatneat"]: w.CHANGED_BEATNEAT,
    SOURCES["accepted"]: w.CHANGED_ACCEPTED_SAVE,
}


_GROUPS = {
    "needs_look": w.CHANGED_NEEDS_LOOK,
    "saved_since": w.CHANGED_SAVED_SINCE,
    "unchanged": w.CHANGED_UNCHANGED,
    "could_not_read": w.CHANGED_COULD_NOT_READ,
    "everything": w.CHANGED_EVERYTHING,
}


def _headline(values: dict[str, Any], completed: bool) -> str:
    groups = values["groups"]
    counts = values["counts"]
    total = values["total"]
    changed = counts.get("different", 0) + counts.get("sound", 0)
    partial = (
        not completed
        or groups["everything"] != total
        or groups["could_not_read"]
        or counts.get("conflict")
        or counts.get("uncovered")
    )
    sound_saved = counts.get("sound_saved", 0)
    check_sound = counts.get("sound_lost", 0) + counts.get("sound_uncertain", 0)
    if changed or sound_saved or check_sound:
        parts = [w.CHANGED_CHANGED_COUNT(n=changed)] if changed else []
        if sound_saved:
            parts.append(w.CHANGED_SOUND_SAVED_COUNT(n=sound_saved))
        if check_sound:
            parts.append(w.CHANGED_CHECK_SOUND_COUNT(n=check_sound))
        if groups["saved_since"]:
            parts.append(w.CHANGED_SAVED_COUNT(n=groups["saved_since"]))
        if groups["unchanged"]:
            parts.append(w.CHANGED_UNCHANGED_COUNT(count=groups["unchanged"]))
        if partial:
            parts.append(w.CHANGED_PARTIAL())
        return "  ·  ".join(parts)
    if counts.get("remembered"):
        summary = w.CHANGED_REMEMBERED_COUNT(n=counts["remembered"])
        return summary + ("  " + w.CHANGED_PARTIAL() if partial else "")
    if partial:
        return w.CHANGED_PARTIAL()
    if groups["unchanged"] == total:
        return w.CHANGED_NONE() + " " + w.CHANGED_COMPARED(n=total)
    return w.CHANGED_NONE()


def _primary(button: QPushButton, primary: bool) -> None:
    kind = "primary" if primary else ""
    if button.property("kind") != kind:
        button.setProperty("kind", kind)
        button.style().unpolish(button)
        button.style().polish(button)


def _label(value: str = "", style: str = "") -> QLabel:
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if style:
        label.setProperty("typeStyle", style)
    return label


def _when(value: str | None) -> str:
    if not value:
        return "—"
    local = datetime.fromisoformat(value).astimezone()
    return f"{display_date(local.date())}  {local:%H:%M}"


def _size(size: int) -> str:
    for unit, divisor in (("TB", 10**12), ("GB", 10**9), ("MB", 10**6), ("KB", 10**3)):
        if size >= divisor:
            return f"{display_number(size / divisor, decimals=1)} {unit}"
    return f"{display_number(size)} B"


class ChangedFilesPage(QWidget):
    def __init__(
        self,
        factory: Callable[[], AutomationService],
        *,
        server_factory: ServerFactory = lambda: None,
        busy: Callable[[], bool] = lambda: False,
    ) -> None:
        super().__init__()
        self.setObjectName("changedFilesForm")
        self.setAccessibleName(w.CHANGED_TITLE())
        self._closed = False
        self._factory = factory
        self._busy = busy
        self._blocked = threading.Event()
        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._poll)
        self._reader = TaskRunner(self)
        self._reader.succeeded.connect(self._loaded)
        self._reader.failed.connect(self._failed)
        self._exporter = TaskRunner(self)
        self._exporter.succeeded.connect(self._exported)
        self._exporter.failed.connect(self._export_failed)
        self._stop_export = threading.Event()
        self._completed = True
        self._preview: dict[str, Any] = {}
        self._rows: list[dict[str, Any]] = []
        self._after: list[str | None] = [None]
        self._next: str | None = None
        self._loading = False
        self._follow = True
        self.job = OperationRunJob(
            self,
            self._service,
            OPERATION,
            key="changed_files",
            label=w.CHANGED_JOB(),
            unit="files",
            server_factory=server_factory,
        )
        self.steps = StepIndicator(names=tool_steps("changed_files"))
        for label in self.steps.labels:
            label.setWordWrap(True)
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        self.intro = _label(w.CHANGED_ABOUT())
        body.addWidget(self.intro)
        self._choices(body)
        summary = QHBoxLayout()
        self.totals = _label(w.CHANGED_READING(), "bodyStrong")
        summary.addWidget(self.totals)
        self.add_folder = QPushButton(w.HOME_ADD())
        self.add_folder.setProperty("kind", "primary")
        self.add_folder.setProperty("actionIcon", "folder_add")
        set_action_icon(self.add_folder, "folder_add")
        self.add_folder.setAccessibleName(w.HOME_STEP_NAME(button=w.HOME_ADD()))
        self.add_folder.setMinimumHeight(28)
        self.add_folder.hide()
        summary.addWidget(self.add_folder)
        summary.addStretch()
        body.addLayout(summary)
        self.coverage = _label()
        body.addWidget(self.coverage)
        self.prior = _label(w.CHANGED_PRIOR(), "caption")
        body.addWidget(self.prior)
        self._actions(body)
        self.status = _label()
        self.status.setAccessibleName(w.CHANGED_JOB())
        self.bar = QProgressBar()
        self.bar.setAccessibleName(w.CHANGED_JOB())
        body.addWidget(self.bar)
        body.addWidget(self.status)
        self.results = QWidget()
        result_layout = QVBoxLayout(self.results)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.setSpacing(8)
        self._results(result_layout)
        result_layout.addStretch(0)
        body.addWidget(self.results, 1)
        body.addStretch(0)
        self.job.changed.connect(self._update)
        self.job.finished.connect(self._ended)
        self._update()

    def _service(self) -> AutomationService:
        service = self._factory()
        service.desktop_writes_running = self._blocked.is_set
        return service

    @Slot()
    def _poll(self) -> None:
        if self._busy():
            self._blocked.set()
        else:
            self._blocked.clear()

    def _choices(self, body: QVBoxLayout) -> None:
        choices = QGridLayout()
        choices.setHorizontalSpacing(8)
        self.folder = QComboBox()
        self.folder.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.folder.setMinimumContentsLength(5)
        self.folder.addItem(w.NAV_LIBRARY(), None)
        self.speed = QComboBox()
        self.speed.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.speed.setMinimumContentsLength(10)
        for key, speed_name in (
            ("gentle", w.CHANGED_GENTLE),
            ("normal", w.CHANGED_NORMAL),
            ("fast", w.CHANGED_FAST),
        ):
            self.speed.addItem(speed_name(), key)
        self.speed.setToolTip(w.CHANGED_SPEED_TIP())
        self.hours = QDoubleSpinBox()
        self.hours.setRange(0, 9999)
        self.hours.setDecimals(2)
        self.hours.setSuffix(" h")
        self.hours.setSpecialValueText(w.CHANGED_UNLIMITED())
        self.hours.setToolTip(w.CHANGED_LIMIT_TIP())
        for col, (text_label, control) in enumerate(
            (
                (w.CHANGED_FOLDER(), self.folder),
                (w.CHANGED_SPEED(), self.speed),
                (w.CHANGED_LIMIT(), self.hours),
            )
        ):
            label = _label(text_label, "caption")
            label.setBuddy(control)
            control.setAccessibleName(text_label)
            control.setMinimumHeight(28)
            choices.addWidget(label, 0, col)
            choices.addWidget(control, 1, col)
        choices.setColumnStretch(0, 3)
        choices.setColumnStretch(1, 2)
        choices.setColumnStretch(2, 1)
        body.addLayout(choices)
        self.folder.currentIndexChanged.connect(self.refresh)
        self.speed.currentIndexChanged.connect(self._estimates)

    def _actions(self, body: QVBoxLayout) -> None:
        actions = QHBoxLayout()
        self.remember = QPushButton(w.CHANGED_REMEMBER())
        self.remember.setToolTip(w.CHANGED_REMEMBER_TIP())
        self.remember.clicked.connect(lambda: self._start(remember=True))
        self.compare = QPushButton(w.CHANGED_COMPARE())
        self.compare.setToolTip(w.CHANGED_COMPARE_TIP())
        self.compare.setProperty("kind", "primary")
        self.compare.clicked.connect(lambda: self._start(remember=False))
        self.pause = QPushButton(w.TOOL_RUN_PAUSE())
        self.pause.clicked.connect(self._toggle)
        self.cancel = QPushButton(w.TOOL_RUN_CANCEL())
        self.cancel.clicked.connect(self._cancel)
        for button in (self.remember, self.compare, self.pause, self.cancel):
            button.setMinimumHeight(28)
            actions.addWidget(button)
        actions.addStretch()
        body.addLayout(actions)

    def _results(self, body: QVBoxLayout) -> None:
        self.headline = _label(style="heading")
        self.headline.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        body.addWidget(self.headline)
        self.filter = QComboBox()
        self.everything = QPushButton()
        self.everything.setProperty("kind", "quiet")
        self.everything.clicked.connect(
            lambda: self.filter.setCurrentIndex(self.filter.findData("everything"))
        )
        body.addWidget(self.everything, 0, Qt.AlignmentFlag.AlignLeft)
        heading = QHBoxLayout()
        self.filter.setAccessibleName(w.CHANGED_RESULT())
        self.filter.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.filter.setMinimumContentsLength(13)
        self.export = QPushButton(w.CHANGED_EXPORT())
        self.export.setToolTip(w.CHANGED_EXPORT_TIP())
        self.export.clicked.connect(self._export)
        self.filter.currentIndexChanged.connect(self._reset_page)
        self.previous = QPushButton(w.LIBRARY_PAGE_BACK())
        self.previous.clicked.connect(self._back)
        self.next = QPushButton(w.LIBRARY_PAGE_NEXT())
        self.next.clicked.connect(self._forward)
        for button in (self.previous, self.next):
            button.setProperty("kind", "quiet")
            button.setMinimumHeight(28)
        heading.addWidget(self.filter, 1)
        heading.addWidget(self.export)
        body.addLayout(heading)
        pages = QHBoxLayout()
        pages.addWidget(self.previous)
        pages.addStretch()
        pages.addWidget(self.next)
        body.addLayout(pages)
        self.table = QTableView()
        self.table.setAccessibleName(w.CHANGED_ALL())
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setMinimumHeight(150)
        self.model = QStandardItemModel(0, 5, self)
        self.model.setHorizontalHeaderLabels(
            [
                w.CHANGED_RESULT(),
                w.ACTIVITY_FILE_FIELD(),
                w.CHANGED_SOURCE(),
                w.CHANGED_DATE(),
                w.CHANGED_ALBUM(),
            ]
        )
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setMinimumSectionSize(28)
        header = self.table.horizontalHeader()
        explain_cut_titles(header)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(
            2,
            max(
                self.fontMetrics().horizontalAdvance(label())
                for label in (*_SOURCES.values(), w.CHANGED_SOURCE)
            )
            + 64,
        )
        header.moveSection(4, 2)
        self.table.selectionModel().currentRowChanged.connect(self._show_row)
        self.table.selectionModel().selectionChanged.connect(self._show_row)
        body.addWidget(self.table, 1)
        self.detail = _label()
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByKeyboard
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        body.addWidget(self.detail)
        self.backup = _label(w.CHANGED_BACKUP(), "bodyStrong")
        body.addWidget(self.backup)
        actions = QHBoxLayout()
        self.reveal = QPushButton(w.CHANGED_REVEAL())
        self.reveal.clicked.connect(self._reveal)
        self.copy = QPushButton(w.QUEUE_COPY_PATH())
        self.copy.clicked.connect(self._copy)
        actions.addWidget(self.reveal)
        actions.addWidget(self.copy)
        actions.addStretch()
        body.addLayout(actions)
        self.accept = QPushButton(w.CHANGED_ACCEPT())
        # 0.9.8: these two replace saved records (no music), with no Undo: they look like the
        # other buttons that change something, and their questions say so.
        self.accept.setProperty("writeAction", True)
        self.accept.clicked.connect(self._accept)
        self._agreements = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._agreements.addWidget(self.accept, 0, Qt.AlignmentFlag.AlignLeft)
        self.use_present = QPushButton(w.CHANGED_USE_PRESENT() + "…")
        self.use_present.setToolTip(w.CHANGED_USE_FILTER_DETAIL())
        self.use_present.setProperty("writeAction", True)
        self.use_present.clicked.connect(self._accept_saves)
        self.use_present.hide()
        self._agreements.addWidget(self.use_present, 0, Qt.AlignmentFlag.AlignLeft)
        self._agreements.setAlignment(Qt.AlignmentFlag.AlignLeft)
        body.addLayout(self._agreements)
        self._show_row()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        # Keep the result and filename readable. Narrow windows show dates
        # and sources in the selected file's detail, accessible by keyboard.
        width = event.size().width()
        unit = self.fontMetrics().horizontalAdvance("0")
        self._agreements.setDirection(
            QBoxLayout.Direction.TopToBottom
            if width
            < self.fontMetrics().horizontalAdvance(
                w.CHANGED_USE_SELECTED() + w.CHANGED_USE_PRESENT()
            )
            + 130
            else QBoxLayout.Direction.LeftToRight
        )
        self.table.setColumnHidden(4, width < 116 * unit)
        self.table.setColumnHidden(3, width < 105 * unit)
        self.table.setColumnHidden(2, width < 86 * unit)
        self._show_row()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self.job.active:
            self.refresh()

    @Slot()
    def refresh(self) -> None:
        self._after = [None]
        self._read(count=True)

    @Slot()
    def _reset_page(self) -> None:
        self._after = [None]
        self._read(count=False)

    @Slot()
    def _forward(self) -> None:
        if self._next:
            self._after.append(self._next)
            self._read(count=False)

    @Slot()
    def _back(self) -> None:
        if len(self._after) > 1:
            self._after.pop()
            self._read(count=False)

    def _read(self, *, count: bool) -> None:
        if self._closed:
            return
        factory = self._factory
        folder = self.folder.currentData()
        outcome = self.filter.currentData()
        after = self._after[-1]
        follow = self._follow
        self._loading = True
        self._update()

        def read(_progress: Any) -> tuple[Any, ...]:
            service = factory()
            run_id = None
            completed = True
            if follow:
                with service.session_factory() as session:
                    row = session.execute(
                        text(
                            "SELECT run_id,status FROM operation_runs WHERE operation=:op "
                            "ORDER BY submitted_at DESC LIMIT 1"
                        ),
                        {"op": OPERATION},
                    ).first()
                if row:
                    completed = row[1] == "completed"
                    if row[1] in {"queued", "running", "paused", "interrupted"}:
                        run_id = str(row[0])
            totals = (
                service.invoke(
                    "library.changed_files.preview", {"folder": folder, "use_filter": "saved_since"}
                )
                if count
                else None
            )
            selected = outcome
            if totals is not None:
                groups = totals["groups"]
                # A first record gives no comparison verdict to review.
                first = totals["counts"].get("remembered", 0)
                selected = "everything" if first and first == groups["everything"] else "needs_look"
            result = service.invoke(
                "library.changed_files.results",
                {"folder": folder, "after": after, "outcome": selected},
            )
            return totals, result, run_id, folder, selected, completed

        def start() -> None:
            self._reader.start("changed_files", read)

        self._reader.replace_when_idle(start)

    @Slot(str, object)
    def _loaded(self, _phase: str, data: Any) -> None:
        if self._closed:
            return
        totals, results, run_id, folder, selected, completed = data
        if self._follow:
            self._completed = completed
        self._loading = self._follow = False
        if totals is not None:
            self._preview = totals
            with QSignalBlocker(self.filter):
                self.filter.clear()
                for key, label in _GROUPS.items():
                    self.filter.addItem(label(count=totals["groups"][key]), key)
                self.filter.setCurrentIndex(self.filter.findData(selected))
            self.everything.setText(w.CHANGED_EVERYTHING(count=totals["groups"]["everything"]))
            with QSignalBlocker(self.folder):
                self.folder.clear()
                self.folder.addItem(w.NAV_LIBRARY(), None)
                for name in totals["folders"]:
                    self.folder.addItem(name, name)
                self.folder.setCurrentIndex(max(0, self.folder.findData(folder)))
            self._estimates()
        self._rows = results["items"]
        self._next = results["next"]
        self.model.removeRows(0, self.model.rowCount())
        warning = QIcon(state_glyph_pixmap("warning", self.palette().windowText().color(), 16))
        for row in self._rows:
            source = _SOURCES.get(row["source"])
            parts = (
                _RESULTS[row["outcome"]](),
                Path(row["path"]).name,
                source() if source else "—",
                _when(row["recorded_at"]),
                str(Path(*Path(row["path"]).parent.parts[-2:])),
            )
            items = [QStandardItem(value) for value in parts]
            if row["outcome"] in FINDINGS:
                items[0].setIcon(warning)
            items[1].setToolTip(row["path"])
            self.model.appendRow(items)
        if self._rows:
            self.table.selectRow(0)
        self._show_row()
        if run_id and not self.job.run:
            self.job.attach(run_id)
        self._update()

    @Slot(str, str)
    def _failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._loading = False
            self._preview = {}
            self.add_folder.hide()
            self.totals.clear()
            self.status.setText(message)
            self._update()

    @Slot()
    def _estimates(self) -> None:
        values = self._preview
        if not values:
            return
        first = not (values["whole"] or values["audio_only"])
        _primary(self.remember, first)
        _primary(self.compare, not first)
        self.compare.setToolTip(w.CHANGED_WHY_DISABLED() if first else w.CHANGED_COMPARE_TIP())
        self.intro.setText(w.CHANGED_FIRST() if first else w.CHANGED_ABOUT())
        self.folder.setToolTip(self.folder.currentData() or w.NAV_LIBRARY())
        empty = not values["total"] and self.folder.currentData() is None
        self.add_folder.setVisible(empty)
        self.totals.setWordWrap(not empty)
        if empty:
            self.totals.setText(w.CHANGED_ADD_FOLDER())
            self.coverage.hide()
            return
        rate = SPEEDS[self.speed.currentData()]
        estimate = duration_text(values["bytes"] / rate) if rate else w.CHANGED_ESTIMATE()
        self.totals.setText(
            "   ·   ".join([w.CHANGED_FILES(n=values["total"]), _size(values["bytes"]), estimate])
        )
        comparable = []
        if values["whole"]:
            comparable.append(w.CHANGED_WHOLE_COUNT(n=values["whole"]))
        if values["audio_only"]:
            comparable.append(w.CHANGED_SOUND_COUNT(n=values["audio_only"]))
        parts = [w.CHANGED_COVERAGE(files=", ".join(comparable))] if comparable else []
        if values["uncovered"]:
            parts.append(w.CHANGED_NOT_REMEMBERED(files=w.CHANGED_FILES(n=values["uncovered"])))
        self.coverage.setText(" ".join(parts))
        self.coverage.setVisible(bool(parts))

    def _selected(self) -> dict[str, Any]:
        index = self.table.currentIndex().row()
        return self._rows[index] if 0 <= index < len(self._rows) else {}

    @Slot()
    def _show_row(self) -> None:
        row = self._selected()
        chosen = self._findings()
        saved = (
            bool(row.get("accept"))
            and row.get("outcome") in SAVES
            and len(self.table.selectionModel().selectedRows()) == 1
        )
        self.accept.setVisible(bool(chosen) or saved)
        self.accept.setText(w.CHANGED_USE_SELECTED() if chosen else w.CHANGED_ACCEPT())
        self.reveal.setVisible(bool(row))
        self.copy.setVisible(bool(row))
        self.backup.setVisible(row.get("outcome") in (*FINDINGS, *SAVES))
        if not row:
            self.detail.setText(w.CHANGED_EMPTY())
            return
        parts = [w.CHANGED_CHECKED(when=_when(row["checked_at"]))]
        if row["comparison"]:
            parts.insert(
                0, w.CHANGED_AUDIO() if row["comparison"] == "Sound only" else w.CHANGED_WHOLE()
            )
        if self.table.isColumnHidden(3) and row["recorded_at"]:
            source = _SOURCES.get(row["source"])
            name = source() if source else w.CHANGED_DATE()
            parts.append(f"{name}  {_when(row['recorded_at'])}")
        lines = [row["path"], "   ·   ".join(parts)]
        if row["outcome"] == "sound":
            lines.append(w.CHANGED_SOUND_DETAIL())
        elif row["outcome"] == "tags":
            lines.append(w.CHANGED_TAGS())
        elif row["outcome"] == "sound_saved":
            lines.append(w.CHANGED_SOUND_SAVED())
        elif row["outcome"] == "sound_lost":
            lines.append(w.CHANGED_SOUND_LOST())
        elif row["outcome"] == "sound_uncertain":
            lines.append(w.CHANGED_SOUND_UNCERTAIN())
        if row.get("sound_recorded") is False and row["comparison"] == "Whole file":
            lines.append(w.CHANGED_WHOLE_ONLY())
        if row.get("last_problem"):
            lines.append(w.CHANGED_RETAINED())
        self.detail.setText("\n".join(lines))

    @Slot()
    def _reveal(self) -> None:
        if path := self._selected().get("path"):
            self._open_folder(Path(path).parent)

    def _open_folder(self, folder: Path) -> None:
        if not folder.is_absolute() or not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(folder))
        ):
            self.status.setText(w.CHANGED_OPEN_FAILED())
            self._update()

    @Slot()
    def _copy(self) -> None:
        if path := self._selected().get("path"):
            self._copy_text(path)

    def _copy_text(self, value: str) -> None:
        QApplication.clipboard().setText(value)

    def _save_path(self) -> Path | None:
        name, _ = QFileDialog.getSaveFileName(
            self,
            w.CHANGED_EXPORT(),
            "files.csv",
            w.TOOL_META_SAVE_FILTER(),
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        return Path(name) if name else None

    @Slot()
    def _export(self) -> None:
        if self._closed:
            return  # The page has gone away. There is no status line to update.
        if self._exporter.busy:
            self._explain_wait(w.CHANGED_EXPORT_BUSY())
            return
        if not (target := self._save_path()):
            return
        folder = self.folder.currentData()
        outcome = self.filter.currentData()
        stop = self._stop_export
        factory = self._factory

        def write(_progress: Any) -> int:
            service = factory()

            def page(after: str | None) -> dict[str, Any]:
                if stop.is_set():
                    raise InterruptedError
                result = service.invoke(
                    "library.changed_files.results",
                    {"folder": folder, "outcome": outcome, "after": after, "limit": 500},
                )
                if stop.is_set():
                    raise InterruptedError
                return dict(result)

            return save_list(target, page)

        self._exporter.start("csv", write)
        self._update()

    @Slot(str, object)
    def _exported(self, _phase: str, _count: object) -> None:
        if not self._closed:
            self.status.setText(w.CHANGED_EXPORT_OK())
            self._update()

    @Slot(str, str)
    def _export_failed(self, _phase: str, _message: str) -> None:
        if not self._closed:
            self.status.setText(w.CHANGED_EXPORT_FAILED())
            self._update()

    def _ask(
        self, question: str, message: str, action: str, paths: list[str] | None = None
    ) -> bool:
        box = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle(w.CHANGED_TITLE())
        box.setText(question)
        box.setInformativeText(f"{message}\n\n{w.CHANGED_NO_UNDO()}")
        if paths:
            box.setDetailedText("\n".join(paths))
        yes = box.addButton(action.removesuffix("…"), QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton(w.TOOL_RUN_CANCEL().removesuffix("…"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    def _confirm(self) -> bool:
        return self._ask(w.CHANGED_ACCEPT_QUESTION(), self._selected()["path"], w.CHANGED_ACCEPT())

    def _confirm_saves(self, count: int) -> bool:
        return self._ask(
            w.CHANGED_USE_FILTER(n=count), w.CHANGED_USE_FILTER_DETAIL(), w.CHANGED_USE_PRESENT()
        )

    def _confirm_findings(self, rows: list[dict[str, Any]]) -> bool:
        paths = [row["path"] for row in rows]
        return self._ask(
            w.CHANGED_SELECTED_QUESTION(n=len(rows)),
            w.CHANGED_GIVE_UP() + "\n\n" + "\n".join(paths[:3]),
            w.CHANGED_USE_SELECTED(),
            paths if len(paths) > 3 else None,
        )

    def _findings(self) -> list[dict[str, Any]]:
        indexes = self.table.selectionModel().selectedRows()
        rows = [self._rows[i.row()] for i in indexes if 0 <= i.row() < len(self._rows)]
        return rows if all(r.get("accept") and r["outcome"] in FINDINGS for r in rows) else []

    @Slot()
    def _accept_saves(self) -> None:
        token = self._preview.get("use_present")
        count = self._preview.get("use_count", 0)
        if (
            token
            and count
            and self.filter.currentData() in {"everything", "saved_since"}
            and self._confirm_saves(count)
        ):
            self._start(remember=False, accept=token)

    @Slot()
    def _accept(self) -> None:
        rows = self._findings()
        if rows:
            if self._confirm_findings(rows):
                self._start(remember=False, selected=[r["accept"] for r in rows])
            return
        row = self._selected()
        token = row.get("accept")
        if token and row.get("outcome") in SAVES and self._confirm():
            self._start(remember=False, accept=token)

    def _explain_wait(self, message: str) -> None:
        self.status.setText(message)
        self.status.show()

    def _start(
        self, *, remember: bool, accept: str | None = None, selected: list[str] | None = None
    ) -> None:
        if self._closed:
            return  # A late signal cannot start work or show feedback after shutdown.
        if self.job.can_continue:
            self._explain_wait(w.CHANGED_RESUME_FIRST())
            return
        if self.job.active:
            self._explain_wait(w.CHANGED_CHECK_BUSY())
            return
        if self._loading:
            self._explain_wait(w.CHANGED_RESULTS_BUSY())
            return
        arguments = {
            "folder": self.folder.currentData(),
            "speed": self.speed.currentData(),
            "hours": self.hours.value() or None,
            "remember": remember,
            "accept": accept,
            "selected": selected,
            "give_up": True if selected else None,
        }
        self._poll()
        self.job.start({key: value for key, value in arguments.items() if value is not None})

    @Slot()
    def _toggle(self) -> None:
        if self.job.can_continue:
            self._poll()
            self.job.resume()
        else:
            self.job.pause()

    @Slot()
    def _cancel(self) -> None:
        from beatneat.ui.job_choices import confirm_run_cancel

        if confirm_run_cancel(self, w.CHANGED_JOB(), self.job.run, unit="files"):
            self.job.cancel()

    @Slot()
    def _update(self) -> None:
        if self._closed:
            return
        run = self.job.run
        active = self.job.active
        paused = not active and self.job.can_continue
        locked = active or paused
        if active and not self._timer.isActive():
            self._poll()
            self._timer.start()
        if not active:
            self._timer.stop()
        showing_results = bool(self._preview.get("groups", {}).get("everything"))
        self.results.setVisible(showing_results)
        clean = (
            showing_results
            and self._completed
            and not locked
            and self._preview["groups"]["unchanged"] == self._preview["total"]
            and self.filter.currentData() == "needs_look"
        )
        if showing_results:
            self.headline.setText(
                w.CHANGED_PREVIOUS() if locked else _headline(self._preview, self._completed)
            )
        self.everything.setVisible(clean)
        self.filter.setVisible(not clean)
        self.export.setVisible(not clean)
        self.detail.setVisible(not clean)
        self.prior.setVisible(not locked and not showing_results)
        self.table.setVisible(bool(self._rows))
        self.export.setEnabled(
            not locked and not self._loading and bool(self._rows) and not self._exporter.busy
        )
        step = STEP_RUN if locked else STEP_RESULTS if showing_results else STEP_CHOOSE
        if self.steps.current != step:
            self.steps.set_current(step)
        for control in (self.speed, self.folder, self.hours):
            control.setEnabled(not locked)
        ready = (
            not locked
            and not self._loading
            and not self._exporter.busy
            and bool(self._preview.get("total"))
        )
        self.compare.setEnabled(
            ready and bool(self._preview.get("whole") or self._preview.get("audio_only"))
        )
        self.remember.setEnabled(ready)
        self.accept.setEnabled(ready)
        self.use_present.setVisible(
            showing_results
            and self.filter.currentData() in {"saved_since", "everything"}
            and bool(self._preview.get("use_present"))
        )
        self.use_present.setEnabled(ready)
        for button in (self.compare, self.remember):
            button.setVisible(not locked)
        self.pause.setVisible(locked)
        self.cancel.setVisible(locked)
        self.pause.setText(w.TOOL_RUN_CONTINUE() if paused else w.TOOL_RUN_PAUSE())
        controls = run.get("controls") or {}
        self.pause.setEnabled(
            not self.job.command_pending and (paused or bool(controls.get("pause")))
        )
        self.cancel.setEnabled(not self.job.command_pending and bool(controls.get("cancel")))
        self.previous.setVisible(len(self._after) > 1)
        self.next.setVisible(bool(self._next))
        for pager in (self.previous, self.next, self.filter):
            pager.setEnabled(not self._loading)
        self.bar.setVisible(locked)
        progress = run.get("progress") or {}
        total = int(progress.get("total") or 0)
        done = int(progress.get("done") or 0)
        if locked:
            self.bar.setRange(0, total)
            self.bar.setValue(min(done, total))
        if self.job.error:
            self.status.setText(self.job.error)
        elif paused:
            message = {
                "session_limit": w.CHANGED_TIME_LIMIT,
                "share_unavailable": w.CHANGED_OFFLINE,
                "database_busy": w.CHANGED_DATABASE_BUSY,
            }.get(str(run.get("stop_reason")), w.CHANGED_PAUSED)
            self.status.setText(message() + "  " + w.CHANGED_PROGRESS(done=done, total=total))
        elif active:
            parts = [w.CHANGED_PROGRESS(done=done, total=total)] if total else [w.CHANGED_JOB()]
            position = progress.get("position") or {}
            if "bytes_read" in position:
                parts.append(_size(position["bytes_read"]) + " / " + _size(position["bytes_total"]))
            if rate := position.get("bytes_per_second"):
                parts.append(display_number(rate / 1e6, decimals=1) + " MB/s")
                parts.append(w.CHANGED_ETA(time=duration_text(position["eta_seconds"])))
            elif progress.get("message") == "Waiting for other work to finish.":
                parts.append(w.CHANGED_WAITING())
            self.status.setText("   ·   ".join(parts))
        self.status.setVisible(bool(self.status.text()))

    @Slot(object)
    def _ended(self, run: Any) -> None:
        if self._closed:
            return
        self._completed = run.get("status") == "completed"
        if not self.job.error:
            self.status.clear()
            if self._completed:
                result = run.get("result") or {}
                counts = result.get("counts") or {}
                gone = int(counts.get("gone", 0))
                changed = int(counts.get("selection_changed", 0))
                retried = max(0, int(result.get("changed_during", 0)) - gone - changed)
                notices = []
                if gone:
                    notices.append(w.CHANGED_GONE(n=gone))
                if changed:
                    notices.append(w.CHANGED_SELECTION_CHANGED(n=changed))
                if retried:
                    notices.append(w.CHANGED_RETRIED(n=retried))
                self.status.setText(" ".join(notices))
        if self.job.can_continue:
            arguments = run.get("arguments") or {}
            with QSignalBlocker(self.folder):
                self.folder.setCurrentIndex(max(0, self.folder.findData(arguments.get("folder"))))
            self.hours.setValue(arguments.get("hours") or 0)
            self.speed.setCurrentIndex(max(0, self.speed.findData(arguments.get("speed"))))
        self.refresh()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._reader.close()
        self._stop_export.set()
        self._exporter.close()
        self.job.pause_for_close()
        self.job.shutdown()
