"""Files that changed by themselves. Opening the page never starts a file check.

One check does all of it: a file with an earlier record is compared with it, and a file without
one gets its first record. What to do about a file that changed is decided apart from the check,
beside the file (``changed_files_results``): use the present file from now on, or undo that. Such
a decision changes BeatNeat's records only, after one question, and never a music file.

The check, each decision and each Undo is an operation run: here while this window writes, else on
the background server. The page follows it, also when an earlier session started it.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import text

from beatneat.application.comparison_export import save_list
from beatneat.automation.changed_files import OPERATION, SPEEDS, UNHEARD
from beatneat.automation.comparison_undo import EXECUTE as UNDO
from beatneat.automation.comparison_undo import PREVIEW as UNDO_PREVIEW
from beatneat.messages import display_number
from beatneat.ui import messages_pages as pages
from beatneat.ui import review_messages as w
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.changed_files_results import (
    CHIPS,
    OPEN,
    ResultPane,
    ResultsTable,
    checked_text,
    chip_counts,
    findings,
    headline,
    left_open,
    not_undone,
    review_fact,
    saved_row,
    size_change,
    size_text,
    undoable,
    when,
    why,
)
from beatneat.ui.home_decisions import duration_text
from beatneat.ui.notices import show_notice
from beatneat.ui.operation_run_job import OperationRunJob, ServerFactory
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_inspector import InspectorAction
from beatneat.ui.tool_left_open import files_left_out
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_SPEEDS: Final = (
    ("gentle", w.CHANGED_GENTLE),
    ("normal", w.CHANGED_NORMAL),
    ("fast", w.CHANGED_FAST),
)
_SELECTED: Final = "selected"
_UNFINISHED: Final = frozenset({"queued", "running", "paused", "interrupted"})
# Why a run paused by itself.
_WAITS: Final = {
    "session_limit": w.CHANGED_TIME_LIMIT,
    "share_unavailable": w.CHANGED_OFFLINE,
    "database_busy": w.CHANGED_DATABASE_BUSY,
}
_LATEST_RUN: Final = text(
    "SELECT run_id,status,json_extract(arguments_document,'$.paths') "
    "FROM operation_runs WHERE operation=:op "
    "ORDER BY submitted_at DESC LIMIT 1"
)
# The chips whose files can all be taken as they are at once.
_BULK: Final = frozenset({"saved_since", "everything"})


def _label(name: str = "") -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class _Tile(QFrame):
    """A number of files and what the check does with them."""

    def __init__(self, note: str) -> None:
        super().__init__()
        self.setObjectName("toolPageSummary")
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 8, 12, 8)
        column.setSpacing(0)
        self.title, self.note = _label("toolPageHeadline"), _label("toolPageNote")
        self.note.setText(note)
        column.addWidget(self.title)
        column.addWidget(self.note)


class ChangedFilesPage(ToolShell):
    """The Files that changed by themselves page (see the module)."""

    # Open Compare with backup copies.
    backups_requested = Signal()

    def __init__(
        self,
        factory: Callable[[], AutomationService],
        *,
        server_factory: ServerFactory = lambda: None,
        busy: Callable[[], bool] = lambda: False,
    ) -> None:
        super().__init__(
            w.CHANGED_TITLE(),
            "audio-integrity",
            description=w.CHANGED_FILES_WHAT(),
            touches=("reads",),
            actions=True,
            running=lambda: self._current().active,
        )
        # No file changes, so the page ends at Review like one that only reads. But the check saves
        # its records and the decisions replace them: the chip says so, and both need writing.
        self.header.touches.set_touches(("records",))
        self.check_writes = True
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
        self._planner = TaskRunner(self)
        self._planner.succeeded.connect(self._undo_planned)
        self._planner.failed.connect(self._undo_refused)
        # The latest check of every chosen folder came to its end.
        self._completed = True
        self._preview: dict[str, Any] = {}
        self._rows: list[dict[str, Any]] = []
        self._after: list[str | None] = [None]
        self._next: str | None = None
        self._loading = False
        self._unread = False  # the saved results could not be read
        # The files the question before this Undo left out, in words: the result names them too.
        self._left_out: list[str] = []
        self._named: tuple[Path, ...] = ()
        self._follow = True
        self.job = self._run_job(OPERATION, "changed_files", w.CHANGED_JOB(), server_factory)
        self.undo_job = self._run_job(
            UNDO, "changed_files_undo", w.CHANGED_UNDO_JOB(), server_factory
        )
        self._build_scope()
        self._build_run()
        self._build_results()
        self._build_bar()
        self.job.changed.connect(self._update)
        self.job.finished.connect(self._ended)
        self.undo_job.changed.connect(self._update)
        self.undo_job.finished.connect(self._undone)
        self._update()

    def _run_job(
        self, operation: str, key: str, label: str, server_factory: ServerFactory
    ) -> OperationRunJob:
        job = OperationRunJob(
            self,
            self._service,
            operation,
            key=key,
            label=label,
            unit="files",
            server_factory=server_factory,
        )
        # Home and the activity strip open the page that holds a job's controls.
        job.job.bar = self.run_line
        return job

    def _current(self) -> OperationRunJob:
        """The job the running line follows: an Undo while it lasts."""

        undo = self.undo_job
        return undo if undo.active or undo.can_continue else self.job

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

    # -- the parts ----------------------------------------------------------------------------

    def _build_scope(self) -> None:
        self.records = QFrame()
        self.records.setObjectName("toolPageSummary")
        column = QVBoxLayout(self.records)
        column.setContentsMargins(12, 8, 12, 10)
        column.setSpacing(4)
        self.coverage, self.coverage_note = _label("toolPageHeadline"), _label("toolPageNote")
        self.coverage_bar = QProgressBar()
        self.coverage_bar.setObjectName("toolPageProgress")
        self.coverage_bar.setAccessibleName(w.CHANGED_FILES_RECORDS_BAR())
        self.coverage_bar.setTextVisible(False)
        self.coverage_bar.setMaximumHeight(8)
        for part in (self.coverage, self.coverage_note, self.coverage_bar):
            column.addWidget(part)

        self.options = QWidget()
        self.options.setObjectName("toolPageScopeCards")  # transparent, like the scope cards
        row = WrappingRowLayout(self.options)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self.folder = QComboBox()
        self.folder.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.folder.setMinimumContentsLength(22)
        self.folder.addItem(w.CHANGED_FILES_LIBRARY(), None)
        self.speed = QComboBox()
        for key, name in _SPEEDS:
            self.speed.addItem(name(), key)
        self.speed.setToolTip(w.CHANGED_SPEED_TIP())
        self.hours = QDoubleSpinBox()
        self.hours.setRange(0, 9999)
        self.hours.setDecimals(2)
        self.hours.setSuffix(" h")
        self.hours.setSpecialValueText(w.CHANGED_FILES_NO_LIMIT())
        self.hours.setToolTip(w.CHANGED_LIMIT_TIP())
        for caption, control in (
            (w.CHANGED_FILES_WHICH(), self.folder),
            (w.CHANGED_SPEED(), self.speed),
            (w.CHANGED_LIMIT(), self.hours),
        ):
            row.addWidget(_named(caption, control))
        self.folder.currentIndexChanged.connect(self._change_scope)
        self.speed.currentIndexChanged.connect(self._update)

        self.tiles = QWidget()
        self.tiles.setObjectName("toolPageScopeCards")
        columns = EqualColumnsLayout(self.tiles, minimum=220)
        columns.setSpacing(8)
        self.with_record = _Tile(w.CHANGED_FILES_WITH_NOTE())
        self.without_record = _Tile(w.CHANGED_FILES_WITHOUT_NOTE())
        for tile in (self.with_record, self.without_record):
            columns.addWidget(tile)
        self.add_scope(self.records, self.options, self.tiles)

        self.add_folder = QPushButton(w.HOME_ADD())
        self.add_folder.setProperty("kind", "primary")
        self.add_folder.setProperty("actionIcon", "folder_add")
        set_action_icon(self.add_folder, "folder_add")
        self.add_folder.setAccessibleName(w.HOME_STEP_NAME(button=w.HOME_ADD()))
        self.add_folder.hide()
        summary = cast(QHBoxLayout, self.summary.layout())
        summary.addWidget(self.add_folder, 0, Qt.AlignmentFlag.AlignVCenter)

    def _build_run(self) -> None:
        self.check_button = self.summary.check_button
        self.on_write(self.check_button, w.CHANGED_FILES_ACTION(), self._check, self._choices)
        line = self.run_line
        for button, tip in (
            (line.pause_button, w.CHANGED_FILES_PAUSE_TIP()),
            (line.continue_button, w.CHANGED_FILES_CONTINUE_TIP()),
            (line.cancel_button, w.CHANGED_FILES_CANCEL_TIP()),
        ):
            button.setToolTip(tip)
        line.pause_button.clicked.connect(lambda: self._current().pause())
        self.on_write(
            line.continue_button,
            w.CHANGED_FILES_ACTION(),
            self._continue,
            lambda: self._current().run.get("run_id"),
        )
        line.cancel_button.clicked.connect(self._cancel)

    def _build_results(self) -> None:
        row = QWidget()
        row.setObjectName("toolPageScopeCards")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        self.chips = CountChips([CountChip(key, name(), tip()) for key, name, tip in CHIPS])
        self.chips.chosen.connect(lambda _value: self._reset_page())
        line.addWidget(self.chips, 1)
        self.export = QPushButton(w.CHANGED_EXPORT())
        self.export.setObjectName("changedFilesSaveList")
        self.export.setToolTip(w.CHANGED_EXPORT_TIP())
        self.export.clicked.connect(self._export)
        line.addWidget(self.export, 0, Qt.AlignmentFlag.AlignTop)
        self.list_note = _label("toolPageScopeNote")
        self.add_filters(row, self.list_note)

        self.table = ResultsTable()
        self.model = self.table.items
        self.table.selectionModel().currentRowChanged.connect(self._show_row)
        self.table.selectionModel().selectionChanged.connect(self._show_row)
        self.set_body(self.table)
        self.why = ResultPane()
        self.set_inspector(self.why)
        self.why.decide.button.clicked.connect(self.backups_requested)
        self.accept = self.why.trust.button
        self.on_write(
            self.accept,
            w.CHANGED_FILES_ACTION_USE(),
            self._accept,
            lambda: tuple(row.get("accept") for row in self.table.chosen()),
        )
        self.undo = self.why.trusted.button
        self.on_write(
            self.undo,
            w.CHANGED_FILES_ACTION_UNDO(),
            self._undo_selected,
            lambda: tuple(undoable(self.table.chosen())),
        )

        self.pages = QWidget()
        self.pages.setObjectName("toolPageScopeCards")
        pages = QHBoxLayout(self.pages)
        pages.setContentsMargins(0, 0, 0, 0)
        self.previous = QPushButton(w.LIBRARY_PAGE_BACK())
        self.previous.clicked.connect(self._back)
        self.next = QPushButton(w.LIBRARY_PAGE_NEXT())
        self.next.clicked.connect(self._forward)
        for button in (self.previous, self.next):
            button.setProperty("kind", "quiet")
        pages.addWidget(self.previous)
        pages.addStretch(1)
        pages.addWidget(self.next)
        self.add_below(self.pages)

    def _build_bar(self) -> None:
        """Under the results: every saved file at once, and the Undo of the latest decision."""

        self.bar.set_reading(False)
        self.use_present = self.bar.apply_button
        self.on_write(
            self.use_present,
            w.CHANGED_FILES_ACTION_USE(),
            self._accept_saves,
            lambda: self._preview.get("use_present"),
        )
        self.undo_latest = self.bar.undo_button
        self.undo_latest.setText(w.CHANGED_UNDO_LATEST())
        self.bar.done.hint_label.setWordWrap(True)
        self.on_write(
            self.undo_latest,
            w.CHANGED_FILES_ACTION_UNDO(),
            self._undo_latest,
            lambda: (self._preview.get("latest_decision") or {}).get("run_id"),
        )

    # -- reading what is saved ----------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._current().active:
            self.refresh()

    def selected_paths(self) -> tuple[Path, ...]:
        return self._named if self.folder.currentData() == _SELECTED else ()

    def _scope_arguments(self) -> dict[str, Any]:
        if self.folder.currentData() == _SELECTED:
            return {"paths": [str(path) for path in self._named]}
        return {"folder": self.folder.currentData()}

    def open_selection(self, paths: tuple[Path, ...]) -> None:
        if self._current().active or self._current().can_continue:
            return
        if not paths and not self._named:
            return
        self._set_selection(paths)
        self._change_scope()

    def _set_selection(self, paths: tuple[Path, ...]) -> None:
        self._named = paths
        with QSignalBlocker(self.folder):
            old = self.folder.findData(_SELECTED)
            if old >= 0:
                self.folder.removeItem(old)
            if paths:
                self.folder.addItem(pages.LIBRARY_SCOPE_NAMED(count=len(paths)), _SELECTED)
            self.folder.setCurrentIndex(self.folder.count() - 1 if paths else 0)

    @Slot()
    def _change_scope(self) -> None:
        self._planner.discard()
        self._rows = []
        self.table.show_rows([])
        self._next = None
        self._preview = {}
        self._say("")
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

    def _read(self, *, count: bool, fresh: bool = False) -> None:
        """Read the page of results; ``count`` reads the numbers too. The chosen chip stays while
        it has files. ``fresh``: a check ended, so its first question is answered first."""

        if self._closed:
            return
        factory = self._factory
        folder = self.folder.currentData()
        scope = self._scope_arguments()
        chosen = self.chips.value()
        keep = bool(self._preview) and not fresh
        after = self._after[-1]
        follow = self._follow
        self._loading = True
        self._update()

        def read(_progress: Any) -> tuple[Any, ...]:
            service = factory()
            unfinished: dict[str, str] = {}
            if follow:
                with service.session_factory() as session:
                    for operation in (OPERATION, UNDO):
                        run = session.execute(_LATEST_RUN, {"op": operation}).first()
                        if run and run[1] in _UNFINISHED:
                            # Opening from Library must not offer Continue for different files
                            # or for a decision that spans a wider scope.
                            if folder == _SELECTED and (
                                not run[2] or json.loads(run[2]) != scope["paths"]
                            ):
                                continue
                            unfinished[operation] = str(run[0])
            totals = (
                service.invoke(
                    "library.changed_files.preview", {**scope, "use_filter": "saved_since"}
                )
                if count
                else None
            )
            selected = chosen
            if totals is not None:
                counts = chip_counts(totals)
                if not keep or not counts[chosen]:
                    # First records give no verdict to review.
                    first = counts["remembered"]
                    selected = (
                        "remembered"
                        if first and first == counts["everything"]
                        else next((key for key in OPEN if counts[key]), "needs_look")
                    )
            result = service.invoke(
                "library.changed_files.results",
                {**scope, "after": after, "outcome": selected},
            )
            return totals, result, unfinished, folder, selected

        def start() -> None:
            self._reader.start("changed_files", read)

        self._reader.replace_when_idle(start)

    @Slot(str, object)
    def _loaded(self, _phase: str, data: Any) -> None:
        if self._closed:
            return
        totals, results, unfinished, folder, selected = data
        self._loading = self._follow = self._unread = False
        if totals is not None:
            self._preview = totals
            # Of the folders chosen here. A check of another one, or a cancelled one, is no answer.
            self._completed = bool(totals["check_complete"])
            with QSignalBlocker(self.chips):
                self.chips.set_counts(chip_counts(totals))
                self.chips.set_value(selected)
            with QSignalBlocker(self.folder):
                self.folder.clear()
                self.folder.addItem(w.CHANGED_FILES_LIBRARY(), None)
                for name in totals["folders"]:
                    self.folder.addItem(name, name)
                if self._named:
                    self._set_selection(self._named)
                self.folder.setCurrentIndex(max(0, self.folder.findData(folder)))
            self.folder.setToolTip(self.folder.currentText())
        self._rows = results["items"]
        self._next = results["next"]
        self.table.show_rows(self._rows)
        self._show_row()
        for job in (self.job, self.undo_job):
            if job.operation in unfinished and not job.run:
                job.attach(unfinished[job.operation])
        self._update()
        if not self._rows and self.list_note.isVisible():
            self.keyboard.say(self.list_note.text())  # the chips said what is chosen, not this

    @Slot(str, str)
    def _failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._loading = False
            self._unread = True
            self._preview = {}
            self._rows = []
            self.table.show_rows([])
            self._say(
                w.CHANGED_FILES_READ_FAILED(reason=message),
                "danger",
                [(w.CHANGED_FILES_READ_AGAIN(), self._read_again)],
            )
            self._update()

    def _read_again(self) -> None:
        self._say("")
        self.refresh()

    @Slot()
    def _show_row(self) -> None:
        row = self.table.current()
        if row is None:
            self.why.show_why(None, writes=False)
        else:
            path = Path(row["path"])
            self.why.show_why(
                why(row),
                [
                    InspectorAction(w.CHANGED_REVEAL(), lambda: self._open_folder(path.parent)),
                    InspectorAction(w.QUEUE_COPY_PATH(), lambda: self._copy_text(str(path))),
                ],
                writes=False,
            )
        self.why.show_decisions(self.table.chosen())

    def _open_folder(self, folder: Path) -> None:
        if not folder.is_absolute() or not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(folder))
        ):
            self._say(w.CHANGED_OPEN_FAILED(), "danger")

    def _copy_text(self, value: str) -> None:
        QApplication.clipboard().setText(value)

    # -- saving the list ----------------------------------------------------------------------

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
            return  # The page has gone away. There is nowhere to say anything.
        if self._exporter.busy:
            self._say(w.CHANGED_EXPORT_BUSY())
            return
        if not (target := self._save_path()):
            return
        scope = self._scope_arguments()
        outcome = self.chips.value()
        stop = self._stop_export
        factory = self._factory

        def write(_progress: Any) -> int:
            service = factory()

            def page(after: str | None) -> dict[str, Any]:
                if stop.is_set():
                    raise InterruptedError
                result = service.invoke(
                    "library.changed_files.results",
                    {**scope, "outcome": outcome, "after": after, "limit": 500},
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
            self._say(w.CHANGED_EXPORT_OK(), "ok")
            self._update()

    @Slot(str, str)
    def _export_failed(self, _phase: str, _message: str) -> None:
        if not self._closed:
            self._say(w.CHANGED_EXPORT_FAILED(), "danger")
            self._update()

    # -- the questions ------------------------------------------------------------------------

    def _ask(
        self,
        question: str,
        message: str,
        action: str,
        paths: list[str] | None = None,
        *,
        undo: bool = True,
    ) -> bool:
        box = show_notice("box", self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle(w.CHANGED_TITLE())
        box.setText(question)
        box.setInformativeText(f"{message}\n\n{w.CHANGED_UNDO_NOTE()}" if undo else message)
        if paths:
            box.setDetailedText("\n".join(paths))
        yes = box.addButton(action.removesuffix("…"), QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton(w.TOOL_RUN_CANCEL().removesuffix("…"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    def _confirm(self, row: Mapping[str, Any]) -> bool:
        if row["outcome"] not in UNHEARD:
            return self._ask(w.CHANGED_ACCEPT_QUESTION(), row["path"], w.CHANGED_FILES_USE_ONE())
        sizes = size_change(row)
        lines = (
            w.CHANGED_FILES_UNHEARD_DETAIL(),
            row["path"],
            f"{w.CHANGED_FILES_SIZE_NAME()}: {sizes}" if sizes else "",
        )
        return self._ask(
            w.CHANGED_FILES_UNHEARD_QUESTION(),
            "\n\n".join(line for line in lines if line),
            w.CHANGED_FILES_USE_ONE(),
        )

    def _confirm_saves(self, count: int) -> bool:
        return self._ask(
            w.CHANGED_USE_FILTER(n=count), w.CHANGED_USE_FILTER_DETAIL(), w.CHANGED_USE_PRESENT()
        )

    def _confirm_findings(self, rows: Sequence[Mapping[str, Any]]) -> bool:
        paths = [row["path"] for row in rows]
        count = len(rows)
        return self._ask(
            w.CHANGED_SELECTED_QUESTION(n=count),
            w.CHANGED_GIVE_UP() + "\n\n" + "\n".join(paths[:3]),
            w.CHANGED_FILES_USE_ONE() if count == 1 else w.CHANGED_FILES_USE(n=count),
            paths if len(paths) > 3 else None,
        )

    # -- the check and the decisions ----------------------------------------------------------

    def _choices(self) -> tuple[object, ...]:
        """What the check acts on: a click repeated after the switch must mean the same."""

        return self.folder.currentData(), self._named, self.speed.currentData(), self.hours.value()

    def _check(self) -> None:
        self._start(remember=True)

    def _accept_saves(self) -> None:
        token = self._preview.get("use_present")
        count = self._preview.get("use_count", 0)
        if token and count and self.chips.value() in _BULK and self._confirm_saves(count):
            self._start(accept=token)

    def _accept(self) -> None:
        rows = self.table.chosen()
        if chosen := findings(rows):
            if self._confirm_findings(chosen):
                self._start(selected=[row["accept"] for row in chosen])
        elif (row := saved_row(rows)) and self._confirm(row):
            self._start(accept=row["accept"])

    def _undo_selected(self) -> None:
        if chosen := undoable(self.table.chosen()):
            self._plan_undo({"decisions": chosen})

    def _undo_latest(self) -> None:
        if latest := self._preview.get("latest_decision"):
            self._plan_undo({"run_id": latest["run_id"]})

    def _plan_undo(self, choice: dict[str, Any]) -> None:
        if self._planner.busy or not self._ready_to_start():
            return
        factory = self._factory
        self._planner.start(
            "changed_files_undo", lambda _progress: factory().invoke(UNDO_PREVIEW, choice)
        )
        self._update()

    @Slot(str, object)
    def _undo_planned(self, _phase: str, plan: Any) -> None:
        if self._closed:
            return
        self._update()
        stays = not_undone(plan)
        if not plan["count"]:
            self._say("\n".join([w.CHANGED_UNDO_NOTHING(), *stays]))
            return
        paths = [item["path"] for item in plan["items"]]
        if (
            self._ask(
                w.CHANGED_UNDO_QUESTION(n=plan["count"]),
                "\n\n".join([w.CHANGED_UNDO_DETAIL(), *stays, "\n".join(paths[:3])]),
                w.CHANGED_UNDO_ACTION(),
                paths if len(paths) > 3 else None,
                undo=False,
            )
            and self._ready_to_start()
        ):
            self._say("")
            self._poll()
            self._left_out = stays
            self.undo_job.start(
                {
                    **{key: plan[key] for key in ("run_id", "decisions") if plan[key]},
                    "confirmation_id": plan["confirmation_id"],
                }
            )

    @Slot(str, str)
    def _undo_refused(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._say(message, "danger")
            self._update()

    def _ready_to_start(self) -> bool:
        """Whether a job can start now; if not, the page says why."""

        if self._closed:
            return False  # A late signal cannot start work or show feedback after shutdown.
        job = self._current()
        if job.can_continue:
            self._say(w.CHANGED_RESUME_FIRST())
        elif job.active:
            self._say(w.CHANGED_CHECK_BUSY())
        elif self._loading:
            self._say(w.CHANGED_RESULTS_BUSY())
        else:
            return True
        return False

    def _start(
        self,
        *,
        remember: bool = False,
        accept: str | None = None,
        selected: list[str] | None = None,
    ) -> None:
        if not self._ready_to_start():
            return
        arguments = {
            **self._scope_arguments(),
            "speed": self.speed.currentData(),
            "hours": self.hours.value() or None,
            "remember": remember,
            "accept": accept,
            "selected": selected,
            "give_up": True if selected else None,
        }
        self._say("")
        self._poll()
        self.job.start({key: value for key, value in arguments.items() if value is not None})

    def _continue(self) -> None:
        self._say("")
        self._poll()
        self._current().resume()

    @Slot()
    def _cancel(self) -> None:
        from beatneat.ui.job_choices import confirm_run_cancel

        job = self._current()
        name = w.CHANGED_JOB() if job is self.job else w.CHANGED_UNDO_JOB()
        if confirm_run_cancel(self, name, job.run, unit="files"):
            job.cancel()

    # -- how a run ended ----------------------------------------------------------------------

    @Slot(object)
    def _ended(self, run: Any) -> None:
        if self._closed:
            return
        if self.job.error:
            self._say(self.job.error, "danger")
        elif not self.job.can_continue:
            self._say(*_check_end(run))
        else:
            arguments = run.get("arguments") or {}
            if arguments.get("paths"):
                self._set_selection(tuple(Path(path) for path in arguments["paths"]))
            else:
                with QSignalBlocker(self.folder):
                    self.folder.setCurrentIndex(
                        max(0, self.folder.findData(arguments.get("folder")))
                    )
            self.hours.setValue(arguments.get("hours") or 0)
            self.speed.setCurrentIndex(max(0, self.speed.findData(arguments.get("speed"))))
        self._after = [None]
        self._read(count=True, fresh=run.get("status") == "completed" and not _decides(run))

    @Slot(object)
    def _undone(self, run: Any) -> None:
        if self._closed:
            return
        if self.undo_job.error:
            self._say(self.undo_job.error, "danger")
        elif not self.undo_job.can_continue:
            result = run.get("result") or {}
            count = int(result.get("undone_count") or 0)
            left = int(result.get("remaining_count") or 0)
            stays = [*not_undone(result), *self._left_out]
            self._left_out = []
            said = [w.CHANGED_UNDO_DONE(n=count)] if count else []
            if left:
                said.append(w.CHANGED_FILES_UNDO_LEFT(n=left))
            if not count and not left:
                said.append(w.CHANGED_UNDO_NOTHING())
            whole = bool(count) and not left and not stays
            self._say("\n".join([*said, *stays]), "ok" if whole else "neutral")
        self.refresh()

    # -- what the page shows ------------------------------------------------------------------

    def _say(
        self,
        words: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
    ) -> None:
        self.outcome.show_outcome(words, tone, actions)

    @Slot()
    def _update(self) -> None:
        if self._closed:
            return
        job = self._current()
        active = job.active
        paused = not active and job.can_continue
        locked = active or paused
        if active and not self._timer.isActive():
            self._poll()
            self._timer.start()
        if not active:
            self._timer.stop()
        has_results = bool(self._preview.get("groups", {}).get("everything"))
        ready = (
            not locked
            and not self._loading
            and not self._exporter.busy
            and bool(self._preview.get("total"))
        )
        self._show_scope(locked, has_results)
        self._show_summary(locked, has_results, ready)
        self._show_run(job, active, paused)
        self._show_results(locked, has_results, ready)
        self._show_bar(has_results, ready)
        self._show_steps(job, locked, paused, has_results)
        self.focus_later()

    def reading_results(self) -> bool:
        return self._loading

    def _show_scope(self, locked: bool, has_results: bool) -> None:
        values = self._preview
        total = int(values.get("total") or 0)
        kept = int(values.get("whole") or 0) + int(values.get("audio_only") or 0)
        first_time = bool(total) and not has_results and not locked
        self.records.setVisible(first_time)
        self.tiles.setVisible(first_time)
        self.options.setVisible(not self._no_music)
        for control in (self.speed, self.folder, self.hours):
            control.setEnabled(not locked)
        if not first_time:
            return
        self.coverage.setText(_coverage(values))
        recorded = values.get("recorded_at")
        self.coverage_note.setText(
            w.CHANGED_FIRST()
            if not kept
            else w.CHANGED_FILES_RECORDS_LATEST(when=when(recorded))
            if recorded
            else w.CHANGED_PRIOR()
        )
        self.coverage_bar.setRange(0, total)
        self.coverage_bar.setValue(min(kept, total))
        self.with_record.title.setText(w.CHANGED_FILES_WITH(n=kept))
        self.without_record.title.setText(w.CHANGED_FILES_WITHOUT(n=int(values["uncovered"])))

    @property
    def _no_music(self) -> bool:
        values = self._preview
        found = values and (values["total"] or values.get("out_of_reach_count"))
        return bool(values) and not found and self.folder.currentData() is None

    def _show_summary(self, locked: bool, has_results: bool, ready: bool) -> None:
        summary, values = self.summary, self._preview
        summary.setVisible(not locked and not self._unread)
        self.add_folder.setVisible(self._no_music)
        self.check_button.setVisible(bool(values) and not self._no_music)
        self.check_button.setEnabled(ready)
        note = ""
        if not values:
            title = w.CHANGED_READING()
        elif self._no_music:
            title = w.CHANGED_ADD_FOLDER()
        else:
            total = int(values["total"])
            self.check_button.setText(w.CHANGED_FILES_CHECK(n=total))
            size = w.CHANGED_FILES_SIZE(size=size_text(values["bytes"]), time=self._how_long())
            self.check_button.setToolTip(f"{w.CHANGED_FILES_CHECK_TIP()}\n{size}")
            if has_results:
                title = headline(values, self._completed)
                note = w.CHANGED_FILES_RESULT_NOTE(
                    checked=checked_text(values), records=_coverage(values)
                )
                if values.get("folder"):
                    note = w.CHANGED_FILES_ONLY_FOLDER(folder=values["folder"], note=note)
                left = files_left_out(0, _gone(values))
            else:
                title, note = w.CHANGED_FILES(n=total), size
                left = files_left_out(int(values.get("out_of_reach_count") or 0), _gone(values))
            note = "\n".join(part for part in (note, left) if part)
        summary.headline_label.setText(title)
        summary.note_label.setText(note)
        summary.note_label.setVisible(bool(values) and not self._no_music)

    def _how_long(self) -> str:
        rate = SPEEDS[self.speed.currentData()]
        return duration_text(self._preview["bytes"] / rate) if rate else w.CHANGED_ESTIMATE()

    def _show_run(self, job: OperationRunJob, active: bool, paused: bool) -> None:
        line, run = self.run_line, job.run
        line.setVisible(active or paused)
        controls = run.get("controls") or {}
        pending = job.command_pending
        line.pause_button.setVisible(not paused)
        line.pause_button.setEnabled(active and not pending and bool(controls.get("pause")))
        line.continue_button.setVisible(paused)
        line.continue_button.setEnabled(paused and not pending)
        line.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))
        if not active and not paused:
            return
        progress = run.get("progress") or {}
        total, done = int(progress.get("total") or 0), int(progress.get("done") or 0)
        line.progress_bar.setRange(0, total)
        line.progress_bar.setValue(min(done, total))
        undoing = job is self.undo_job
        writes = undoing or _decides(run)
        name = (
            w.CHANGED_UNDO_JOB if undoing else w.CHANGED_FILES_RUN_USE if writes else w.CHANGED_JOB
        )
        note = w.CHANGED_FILES_RUN_RECORDS() if writes else w.CHANGED_FILES_LEAVE()
        if paused:
            wait = _WAITS.get(str(run.get("stop_reason")), w.CHANGED_PAUSED)
            line.set_step(
                w.CHANGED_FILES_PAUSED(n=total, done=display_number(done)), note, writes=writes
            )
            line.note_label.setVisible(writes)
            line.progress_label.setText(wait())
            return
        line.set_step(name(), note, writes=writes)
        parts = [w.CHANGED_PROGRESS(done=done, total=total)] if total else []
        position = progress.get("position") or {}
        if "bytes_read" in position:
            read, whole = size_text(position["bytes_read"]), size_text(position["bytes_total"])
            parts.append(f"{read} / {whole}")
        if rate := position.get("bytes_per_second"):
            parts.append(display_number(rate / 1e6, decimals=1) + " MB/s")
            parts.append(w.CHANGED_ETA(time=duration_text(position["eta_seconds"])))
        elif progress.get("message") == "Waiting for other work to finish.":
            parts.append(w.CHANGED_WAITING())
        line.progress_label.setText(" · ".join(parts))

    def _show_results(self, locked: bool, has_results: bool, ready: bool) -> None:
        self.filters.setVisible(has_results)
        # Without a list its place stays, so the parts above keep together.
        for part in (self.table, self.why):
            part.setVisible(has_results and bool(self._rows))
        self.chips.setEnabled(not self._loading)
        self.export.setEnabled(ready and bool(self._rows))
        note = ""
        if has_results and not self._rows and not self._loading:
            looked = self.chips.value() == "needs_look"
            note = w.CHANGED_FILES_NONE_LOOK() if looked else w.CHANGED_FILES_NONE()
        elif locked:
            note = w.CHANGED_FILES_WHILE()
        self.list_note.setText(note)
        self.list_note.setVisible(bool(self.list_note.text()))
        for button in (self.accept, self.undo):
            button.setEnabled(ready and not self._planner.busy)
        self.previous.setVisible(len(self._after) > 1)
        self.next.setVisible(bool(self._next))
        for button in (self.previous, self.next):
            button.setEnabled(not self._loading)
        self.pages.setVisible(has_results and (len(self._after) > 1 or bool(self._next)))

    def _show_bar(self, has_results: bool, ready: bool) -> None:
        values, bar = self._preview, self.bar
        bulk = has_results and self.chips.value() in _BULK and bool(values.get("use_present"))
        latest = values.get("latest_decision") if has_results else None
        bar.setVisible(bulk or bool(latest))
        for part in (bar.buttons, bar.selection_label, self.use_present):
            part.setVisible(bulk)
        if bulk:
            count = int(values["use_count"])
            bar.set_selection(w.CHANGED_FILES_BULK(n=count))
            bar.set_apply(
                w.CHANGED_FILES_BULK_USE(n=count), w.CHANGED_USE_FILTER_DETAIL(), enabled=ready
            )
            self.use_present.setToolTip(w.CHANGED_USE_FILTER_DETAIL())
        else:
            bar.set_why("")
        bar.done.setVisible(bool(latest))
        if latest:
            bar.done.hint_label.setText(
                w.CHANGED_UNDO_LATEST_TIP(n=latest["count"], when=when(latest["decided_at"]))
            )
        self.undo_latest.setEnabled(ready and not self._planner.busy)

    def _show_steps(
        self, job: OperationRunJob, locked: bool, paused: bool, has_results: bool
    ) -> None:
        values = self._preview
        decision = job is self.undo_job or _decides(job.run)
        step = (
            PAGE_REVIEW
            if has_results and (decision or not locked)
            else PAGE_CHECK
            if locked
            else PAGE_SCOPE
        )
        facts = {}
        partial: frozenset[int] = frozenset()  # what may not be called done
        if values and not self._no_music:
            facts[PAGE_SCOPE] = w.CHANGED_FILES(n=int(values["total"]))
        if locked:
            facts[step] = w.TOOL_PAGE_FACT_PAUSED() if paused else w.TOOL_PAGE_FACT_CHECKING()
        elif has_results:
            facts[PAGE_CHECK] = w.TOOL_PAGE_FACT_CHECKED(when=when(values.get("checked_at")))
            facts[PAGE_REVIEW] = review_fact(values, self._completed)
            if left_open(values) or not self._completed:
                partial = frozenset({PAGE_CHECK, PAGE_REVIEW})
        if not locked and PAGE_CHECK not in facts:
            facts[PAGE_CHECK] = w.CHANGED_FILES_SAVES_RECORDS()
        self.steps.set_facts(facts)
        shown = (self.steps.current, self.steps.stopped, self.steps.partial)
        if shown != (step, paused, partial):
            self.steps.set_current(step, stopped=paused, partial=partial)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._reader.close()
        self._stop_export.set()
        self._exporter.close()
        self._planner.close()
        for job in (self.job, self.undo_job):
            job.pause_for_close()
            job.shutdown()


def _named(caption: str, control: QWidget) -> QWidget:
    """A control beside its name; the two stay on one line."""

    pair = QWidget()
    pair.setObjectName("toolPageScopeCards")
    row = QHBoxLayout(pair)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    label = QLabel(caption)
    label.setBuddy(control)
    control.setAccessibleName(caption)
    row.addWidget(label)
    row.addWidget(control)
    return pair


def _gone(values: Mapping[str, Any]) -> int:
    return int(values.get("gone_count") or 0)


def _coverage(values: Mapping[str, Any]) -> str:
    kept = int(values["whole"]) + int(values["audio_only"])
    return w.CHANGED_FILES_RECORDS(n=int(values["total"]), done=display_number(kept))


def _decides(run: Mapping[str, Any]) -> bool:
    """Whether a run makes the present files the new records (else it is a check)."""

    arguments = run.get("arguments") or {}
    return bool(arguments.get("accept") or arguments.get("selected"))


def _check_end(run: Mapping[str, Any]) -> tuple[str, Tone]:
    """What the page says after a check or a decision ("": the results say it all)."""

    result = run.get("result") or {}
    counts = result.get("counts") or {}
    gone = int(counts.get("gone", 0))
    changed = int(counts.get("selection_changed", 0))
    said: list[str] = []
    tone: Tone = "neutral"
    decided = _decides(run)
    if decided:
        used = int(counts.get("accepted", 0))
        kept = max(0, int(result.get("processed") or 0) - used - gone - changed)
        said.append(w.CHANGED_FILES_USED(n=used) if used else w.CHANGED_FILES_USED_NONE())
        if kept:
            said.append(w.CHANGED_FILES_KEPT(n=kept))
        tone = "ok" if used and not kept and not gone and not changed else "neutral"
    if run.get("status") == "cancelled":
        progress = run.get("progress") or {}
        total, done = int(progress.get("total") or 0), int(progress.get("done") or 0)
        said.append(w.CHANGED_FILES_CANCELLED(n=total, done=display_number(done)))
        tone = "neutral"
    if gone:
        said.append(w.CHANGED_GONE(n=gone))
    if changed:
        said.append(w.CHANGED_SELECTION_CHANGED(n=changed))
    retried = max(0, int(result.get("changed_during", 0)) - gone - changed)
    if retried and not decided:
        said.append(w.CHANGED_RETRIED(n=retried))
    return " ".join(said), tone


__all__ = ["ChangedFilesPage"]
