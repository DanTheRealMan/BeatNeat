"""Integrity check: which files are damaged (Tools > Audio files, 0.9.10).

One page for two older tools: the integrity audit of Library's selection, and Check files again
(0.8.63), which looked at the files an older version of the audit had judged.

* The first line says how much of the library was checked. Four cards choose what to check: the
  tracks selected in Library, those an older version checked, those never checked, or a folder.
* **Check** starts ``library.integrity_recheck.run`` as an operation run the window follows
  (``ui/integrity_recheck.IntegrityRecheck``): here while this window writes, else on the
  automation server, so it is never one long request. Pause keeps it for Continue, also after a
  restart; Cancel asks first.
* The results are the files with a verdict since the start
  (``automation/integrity_check_results``): what was known earlier, today's verdict, and why.
* "No damage found" and the green step need a check that read every file it named. A file it
  could not read, or did not reach, is counted and takes both away; so does one that the last
  scan could not reach. A file that is gone does not.

The check reads files and changes nothing in them; it saves verdicts, so a read-only window asks
at Check whether to switch to writing. Repairs belong to Repair files, which the results open.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import (
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QLabel,
    QTableView,
)

from beatneat.automation.integrity_check_results import (
    CheckedFiles,
    IntegrityCoverage,
    Verdict,
    checked_files,
    integrity_coverage,
    record_ids,
    verdicts_before,
)
from beatneat.automation.integrity_recheck_runs import (
    NOT_CHECKED,
    Which,
    count_out_of_reach,
    count_targets,
    count_unchecked,
)
from beatneat.messages import Message
from beatneat.ui import messages_tools_audio as audio_words
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker, set_action_blocker
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.design_system import STATE_KEY_ROLE, StateBadgeDelegate
from beatneat.ui.named_files import folder_is_gone
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import fit_table_contents, remember_table_layout
from beatneat.ui.tool_chips import CountChip, CountChips, FilterRow
from beatneat.ui.tool_damage import repair_note
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_left_open import LeftOpen, files_left_out
from beatneat.ui.tool_model import ToolFilter, Why
from beatneat.ui.tool_scope import CoverageLine, ScopeCards, ScopeChoice
from beatneat.ui.tool_shell import ToolShell, bind_enter
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.window_text import local_time_text

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.ui.integrity_recheck import IntegrityRecheck
    from beatneat.ui.operation_run_job import OperationRunJob

# What is checked: the cards.
SELECTED: Final = "selected"
OUTDATED: Final = "outdated"
NEVER: Final = "never_checked"
PLACE: Final = "folder"
_WHICH: Final[dict[str, Which]] = {
    SELECTED: "all",
    OUTDATED: "outdated",
    NEVER: "never_checked",
    PLACE: "all",
}
_CARDS: Final = (
    (SELECTED, words.INTEGRITY_CHECK_SELECTED, words.INTEGRITY_CHECK_SELECTED_NOTE),
    (OUTDATED, words.INTEGRITY_CHECK_OUTDATED, words.INTEGRITY_CHECK_OUTDATED_NOTE),
    (NEVER, words.INTEGRITY_CHECK_NEVER, words.INTEGRITY_CHECK_NEVER_NOTE),
    (PLACE, words.INTEGRITY_CHECK_PLACE, words.INTEGRITY_CHECK_PLACE_NOTE),
)
_TITLES: Final = {value: title for value, title, _note in _CARDS}

# The chips. A file "needs a look" with any verdict but a pass.
LOOK, PASSED, DAMAGED, SKIPPED, ALL = "look", "pass", "damaged", "skipped", ""
_CHIPS: Final = (
    (LOOK, words.INTEGRITY_CHECK_LOOK),
    (PASSED, words.INTEGRITY_CHECK_PASSED),
    (DAMAGED, words.INTEGRITY_CHECK_DAMAGED),
    (SKIPPED, words.INTEGRITY_CHECK_SKIPPED),
    (ALL, words.INTEGRITY_CHECK_ALL),
)
_NEUTRAL: Final = "not_started"
# Each verdict in the table: its words and the badge's state.
_VERDICTS: Final[dict[str, tuple[Message, str]]] = {
    "pass": (words.INTEGRITY_CHECK_PASSED, "applied"),
    "attention": (words.INTEGRITY_CHECK_ATTENTION, _NEUTRAL),
    "repairable": (words.INTEGRITY_CHECK_REPAIRABLE, "ready"),
    "damaged": (words.INTEGRITY_CHECK_DAMAGED, "failed"),
    "fail": (words.INTEGRITY_CHECK_UNSURE, _NEUTRAL),
    "never": (words.INTEGRITY_CHECK_NEVER, _NEUTRAL),
    "older": (words.INTEGRITY_CHECK_OLDER, _NEUTRAL),
    "unknown": (words.INTEGRITY_CHECK_UNKNOWN, _NEUTRAL),
    SKIPPED: (words.INTEGRITY_CHECK_NOT_CHECKED, _NEUTRAL),
}
_REASONS: Final = {
    "changed_since_scan": words.INTEGRITY_CHECK_CHANGED,
    "unreachable": words.INTEGRITY_CHECK_UNREACHABLE,
    "missing": words.INTEGRITY_CHECK_MISSING,
    "unreadable": words.INTEGRITY_CHECK_UNREADABLE,
    "left_the_library": words.INTEGRITY_CHECK_NOT_IN_LIBRARY,
    "not_in_library": words.INTEGRITY_CHECK_NOT_IN_LIBRARY,
    "failed": words.INTEGRITY_CHECK_FAILED,
}
# The files a check left out that the Library no longer lists: no later check waits for them.
_GONE: Final = ("left_the_library", "not_in_library")
COLUMNS: Final = ("File", "Earlier", "Today")
_HEADERS: Final = (
    words.INTEGRITY_CHECK_FILE,
    words.INTEGRITY_CHECK_EARLIER,
    words.INTEGRITY_CHECK_TODAY,
)
_FOLDER: Final = "folder"
_ROWS_MEASURED: Final = 100
_COUNT_DELAY_MS: Final = 400
_BADGE_ROOM: Final = 40  # what a badge needs beside its words


@dataclass(frozen=True, slots=True)
class CheckRow:
    """One result: a checked file, or one the check left out (``reason``)."""

    path: str
    name: str
    kind: str
    earlier: str
    today: Verdict | None = None
    before: Verdict | None = None
    reason: str = ""
    repairs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Results:
    """What one check found: the listed rows, and the number of files behind each chip.
    Only files in the check can be pending. Files unavailable at the last scan are separate."""

    rows: tuple[CheckRow, ...] = ()
    counts: Mapping[str, int] = field(default_factory=dict)
    repairable: int = 0
    not_reached: int = 0
    unavailable: int = 0

    @property
    def repair_paths(self) -> tuple[Path, ...]:
        return tuple(Path(row.path) for row in self.rows if row.kind == "repairable")

    @property
    def skipped(self) -> int:
        return self.counts.get(SKIPPED, 0)

    @property
    def checked(self) -> int:
        return self.counts.get(ALL, 0) - self.skipped

    @property
    def complete(self) -> bool:
        """Every file of the scope has today's verdict: only then can all be well."""

        return bool(self.checked) and not (self.skipped or self.not_reached or self.unavailable)


@dataclass(frozen=True, slots=True)
class Ending:
    """How the check behind the results ended, and when."""

    status: str
    at: datetime | None = None
    error: str = ""


class ResultsModel(TextTableModel):
    """The rows of the chosen chip. Nothing is built for a row that is not shown."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: Sequence[CheckRow] = ()

    def show_rows(self, rows: Sequence[CheckRow]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADERS[section]() if 0 <= section < len(_HEADERS) else None
        return None

    def text_for_paint(self, row: int, column: int) -> str | None:
        item = self.rows[row]
        if column == 0:
            return item.name
        return _VERDICTS[item.earlier if column == 1 else item.kind][0]()

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid():
            return None
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text_for_paint(index.row(), column)
        item = self.rows[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return item.path if column == 0 else self.text_for_paint(index.row(), column)
        if role == STATE_KEY_ROLE and column:
            # What an older check said is never shown as today's damage.
            return _NEUTRAL if column == 1 else _VERDICTS[item.kind][1]
        return None


class IntegrityCheckPage(ToolShell):
    """The Integrity check page (see the module)."""

    # Repair files, for what a repair can fix.
    repair_requested = Signal(object)

    def __init__(
        self,
        recheck: IntegrityRecheck,
        session_factory: sessionmaker[Session],
        *,
        menus: Callable[[], Any] = lambda: None,
    ) -> None:
        super().__init__(
            words.INTEGRITY_CHECK_NAME(),
            "audio-integrity",
            description=words.INTEGRITY_CHECK_SUBTITLE(),
            touches=("reads",),
            running=lambda: self._busy,
        )
        self.setObjectName("integrityCheckPage")
        # It saves verdicts: a read-only window says that Check needs writing.
        self.check_writes = True
        self.recheck = recheck
        self._factory = session_factory
        self._menus = menus
        self._closed = False
        self._selection: tuple[Path, ...] = ()
        self._selection_count = 0
        self._coverage: IntegrityCoverage | None = None
        self._folder_count: tuple[str, int] | None = None  # the folder, and its tracks
        self._folder_away = 0  # its files that the last scan could not reach
        self._folder_gone = False  # there is no such folder
        self._scope_of = ""  # the run whose scope the cards show
        # The verdicts before the check of this start time (``checked_before`` of its run).
        self._before: tuple[str, dict[int, Verdict]] | None = None
        self._results: Results | None = None
        self._stale = False
        self._checked_scope: tuple[object, ...] | None = None  # what the results answer
        self._ending = Ending("")
        self._press_when_counted = False
        self._counts_failed = False
        self._focus_here = False  # the last widget with the focus is one of the page's
        self._starting: dict[str, Any] = {}
        self._count_again = False
        self._counter = self._reader(self._on_counts, self._on_counts_failed)
        self._starter = self._reader(self._on_ready, self._on_not_ready)
        self._loader = self._reader(self._on_results, self._on_results_failed)
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(_COUNT_DELAY_MS)
        self._typing.timeout.connect(self.refresh_counts)
        self._build_scope()
        self._build_run()
        self._build_results()
        recheck.run_job.changed.connect(self._show_run)
        recheck.run_job.finished.connect(self._run_ended)
        self._show_run()

    def _reader(
        self, done: Callable[[str, object], None], failed: Callable[[str, str], None]
    ) -> TaskRunner:
        runner = TaskRunner(self)
        runner.succeeded.connect(done)
        runner.failed.connect(failed)
        return runner

    def _build_scope(self) -> None:
        self.coverage = CoverageLine()
        self.coverage.show_text(words.INTEGRITY_CHECK_COUNTING())
        self.cards = ScopeCards(
            [ScopeChoice(value, title(), note()) for value, title, note in _CARDS]
        )
        self.cards.setAccessibleName(words.INTEGRITY_CHECK_SCOPE())
        self.cards.changed.connect(lambda _value: self._scope_changed())
        self.folder = FilterRow(browse=True)
        self.folder.build(
            [
                ToolFilter(
                    _FOLDER,
                    words.INTEGRITY_CHECK_FOLDER(),
                    placeholder=words.INTEGRITY_CHECK_FOLDER_HINT(),
                    tooltip=words.INTEGRITY_CHECK_FOLDER_TIP(),
                    browse="folder",
                )
            ],
            lambda text: text,
        )
        self.folder.changed.connect(lambda _key: self._scope_changed())
        self.folder.submitted.connect(self.press_check)
        self.add_scope(self.coverage, self.cards, self.folder)

    def _build_run(self) -> None:
        self.start_button = self.summary.check_button
        self.start_button.setToolTip(words.TOOL_PAGE_CHECK_TIP_KEEPS())
        self.on_write(self.start_button, "check files for damage", self.start, targets=self._chosen)
        line = self.run_line
        self.pause_button = line.pause_button
        self.pause_button.setToolTip(words.INTEGRITY_RECHECK_PAUSE_TIP())
        self.pause_button.clicked.connect(self.pause)
        self.continue_button = line.continue_button
        self.continue_button.clicked.connect(self.resume)
        self.cancel_button = line.cancel_button
        self.cancel_button.setToolTip(words.INTEGRITY_RECHECK_CANCEL_TIP())
        self.cancel_button.clicked.connect(self.cancel)

    def _build_results(self) -> None:
        self.chips = CountChips([CountChip(value, text()) for value, text in _CHIPS])
        self.chips.chosen.connect(lambda _value: self._fill())
        self.list_note = QLabel()
        self.list_note.setObjectName("toolPageScopeNote")
        self.list_note.setWordWrap(True)
        self.add_filters(self.chips, self.list_note)
        self.model = ResultsModel()
        self.model.setParent(self)
        table = self.table = QTableView()
        table.setObjectName("integrityCheckTable")
        table.setAccessibleName(words.INTEGRITY_CHECK_TABLE())
        table.setModel(self.model)
        table.setItemDelegate(StateBadgeDelegate(table))
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setWordWrap(False)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # The rows in view are measured: more than any window shows, but never the whole list.
        # With 0, a table on a page that is not open measured every row (0.9.10).
        header.setResizeContentsPrecision(_ROWS_MEASURED)
        remember_table_layout(table, self._factory, "integrity-check-results", column_ids=COLUMNS)
        table.selectionModel().selectionChanged.connect(lambda *_changed: self._selected())
        self.set_body(table)
        self.why = WhyInspector()
        self.set_inspector(self.why)

    # -- state -------------------------------------------------------------------------------

    @property
    def _job(self) -> OperationRunJob:
        return self.recheck.run_job

    @property
    def running(self) -> bool:
        return self._job.active and not self.recheck.lost

    @property
    def paused(self) -> bool:
        return not self._job.active and self._job.can_continue

    @property
    def _busy(self) -> bool:
        return self.running or self._starter.busy

    def _controls(self) -> Mapping[str, Any]:
        controls = self._job.run.get("controls")
        return controls if isinstance(controls, Mapping) else {}

    def _folder_text(self) -> str:
        return self.folder.widgets[_FOLDER].text().strip().strip('"')  # type: ignore[union-attr]

    def _chosen(self) -> tuple[object, ...]:
        """What Check acts on: a question answered after it changed does not start the check."""

        scope = self.cards.value()
        return (
            scope,
            self._folder_text() if scope == PLACE else "",
            self._selection if scope == SELECTED else (),
        )

    def set_scope(self, scope: str, paths: Sequence[Path] = (), count: int = 0) -> None:
        """What the page was opened for: Library's selection, and the card to start with ("":
        the selection if there is one, else the page chooses). A check that runs or waits keeps
        its own card and files."""

        if self._busy or self.paused:
            return
        selection = tuple(paths)
        self._selection = selection
        self._selection_count = max(count, len(selection))
        if scope or self._selection_count:
            self.cards.set_value(scope or SELECTED)
        elif self.cards.value() == SELECTED:
            self._choose_card(OUTDATED)
        self._compare_scope()
        self._update()

    def _choose_card(self, fallback: str = "") -> None:
        """Without a selection: the files a check helps most, once their numbers are known."""

        coverage = self._coverage
        if coverage is not None:
            fallback = OUTDATED if coverage.outdated else NEVER if coverage.never_checked else ""
        if fallback:
            self.cards.set_value(fallback)

    # -- what a check would take ---------------------------------------------------------------

    def refresh_counts(self) -> None:
        """Read the first line and the cards' counts again, off the GUI thread."""

        if self._closed:
            return
        if self._counter.busy:
            self._count_again = True
            return
        self._count_again = False
        factory = self._factory
        folder = self._folder_text() if self.cards.value() == PLACE else ""

        def read(_progress: Progress) -> object:
            coverage = integrity_coverage(factory)
            if not folder:
                return coverage, "", coverage.tracks, coverage.away, False
            place = Path(folder)
            if not place.is_absolute():
                return coverage, folder, 0, 0, False
            with factory() as session:
                away = count_out_of_reach(session, "all", folder=place)
            found = count_targets(factory, "all", folder=place)
            # 0.9.10: a folder that isn't there is named, not called empty.
            gone = not found and not away and folder_is_gone(folder)
            return coverage, folder, found, away, gone

        self._counter.start("counts", read)

    @Slot(str, object)
    def _on_counts(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple):
            return
        coverage, folder, found, away, self._folder_gone = result
        self._coverage = coverage
        self._counts_failed = False
        self._folder_count = (folder, found)
        self._folder_away = away
        self.coverage.show_text(_coverage_text(coverage))
        if not self.cards.value():
            self._choose_card()
        self._update()
        if self._count_again:
            self.refresh_counts()
        elif self._press_when_counted:
            self.press_check()

    @Slot(str, str)
    def _on_counts_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._counts_failed, self._press_when_counted = True, False
            self.coverage.show_text(words.INTEGRITY_CHECK_COVERAGE_FAILED(error=message[:300]))
            self._update()

    def _count(self) -> int | None:
        """How many files Check would take; None while that is not known."""

        scope = self.cards.value()
        if scope == SELECTED:
            return len(self._selection)
        if self._coverage is None:
            return None
        if scope == OUTDATED:
            return self._coverage.outdated
        if scope == NEVER:
            return self._coverage.never_checked
        folder, found = self._folder_count or ("", 0)
        return found if scope == PLACE and folder == self._folder_text() else None

    def _scope_changed(self) -> None:
        self._compare_scope()
        self._press_when_counted = False
        if self.cards.value() == PLACE:
            self._typing.start()
        self._update()

    def _compare_scope(self) -> None:
        """The list stays when other files are chosen; it says that it is about others."""

        self._stale = self._results is not None and self._checked_scope != self._chosen()

    def _counting_folder(self) -> bool:
        """The folder's files are still being counted: a check would not know what it takes."""

        if self.cards.value() != PLACE or self._part_of_a_path():
            return False
        return self._count() is None and not self._counts_failed

    def _part_of_a_path(self) -> bool:
        folder = self._folder_text()
        return bool(folder) and not Path(folder).is_absolute()

    # -- the check -----------------------------------------------------------------------------

    def _start_blocker(self) -> str:
        """Why Check is off. 0.9.8: while a check runs, while one is paused (its Continue goes
        on; two ways to continue were offered) and when no file needs it."""

        if self.recheck.lost:
            return words.INTEGRITY_CHECK_LOST()
        if self._busy:
            return words.INTEGRITY_RECHECK_WAIT()
        if self.paused:
            return words.INTEGRITY_RECHECK_PAUSED()
        scope = self.cards.value()
        if not scope:
            return words.TOOL_PAGE_SCOPE_NONE()
        if scope == PLACE and self._part_of_a_path():
            return words.INTEGRITY_CHECK_FOLDER_WHOLE()
        if self._counting_folder():
            return words.INTEGRITY_CHECK_COUNTING()
        if scope == SELECTED and len(self._selection) != self._selection_count:
            return words.INTEGRITY_CHECK_SELECT_FIRST()
        if self._count() != 0:
            return ""
        if scope == SELECTED:
            return words.INTEGRITY_CHECK_SELECT_FIRST()
        # Files out of reach: the usual answers speak of every file.
        if scope == PLACE and self._folder_gone:
            return words.TOOL_ANSWERS_NO_FOLDER_AT(folder=self._folder_text())
        if scope == PLACE and self._folder_away:
            return words.TOOL_PAGE_UNREAD_UNREACHABLE(n=self._folder_away)
        if scope == NEVER and self._coverage is not None and self._coverage.away:
            return _coverage_text(self._coverage)
        return {
            OUTDATED: words.INTEGRITY_CHECK_ALL_CURRENT,
            NEVER: words.INTEGRITY_CHECK_NONE_NEW,
            PLACE: words.INTEGRITY_CHECK_FOLDER_EMPTY,
        }[scope]()

    def press_check(self) -> None:
        """Check, as a click does it: a read-only window asks whether to switch to writing.
        Enter in the box for a folder waits for the number of its files."""

        self._press_when_counted = self._counting_folder() and not self._busy and not self.paused
        if self._press_when_counted:
            self._typing.stop()
            self.refresh_counts()
        elif self.start_button.isEnabled():
            self.start_button.click()
        else:
            report_blocker(self._start_blocker(), self._refuse)

    def _refuse(self, reason: str) -> None:
        self.outcome.show_outcome(reason, "danger")

    def start(self) -> bool:
        """Read what is known of the files, then start the check (False when it can't start)."""

        if self._closed or report_blocker(self._start_blocker(), self._refuse):
            return False
        scope = self.cards.value()
        which = _WHICH[scope]
        folder = self._folder_text() if scope == PLACE else ""
        paths = self._selection if scope == SELECTED else None
        since = datetime.now(UTC).isoformat()
        arguments: dict[str, Any] = {"which": which, "checked_before": since}
        if folder:
            arguments["folder"] = folder
        if paths is not None:
            arguments["paths"] = [str(path) for path in paths]
        self._starting = arguments
        factory = self._factory

        def read(_progress: Progress) -> object:
            return verdicts_before(
                factory, which, folder=Path(folder) if folder else None, paths=paths
            )

        started = self._starter.start("before", read)
        if started:
            self._results = None
            self._stale = False
            self._checked_scope = self._chosen()
            self.outcome.hide()
        self._update()
        return started

    @Slot(str, object)
    def _on_ready(self, _phase: str, result: object) -> None:
        arguments, self._starting = self._starting, {}
        if self._closed or not isinstance(result, dict) or not arguments:
            return
        self._before = (str(arguments["checked_before"]), result)
        self._job.start_or_continue(self, arguments)
        self._update()

    @Slot(str, str)
    def _on_not_ready(self, _phase: str, message: str) -> None:
        self._starting = {}
        if not self._closed:
            self._refuse(words.INTEGRITY_CHECK_COVERAGE_FAILED(error=message[:300]))
            self._update()

    def pause(self) -> None:
        if not self._closed and self.running:
            self._job.pause()
            self.run_line.progress_label.setText(words.INTEGRITY_RECHECK_PAUSING())

    def resume(self) -> None:
        if not self._closed and self.paused:
            self._job.resume()

    def cancel(self) -> bool:
        """Cancel (it asks first): end the check and forget its place."""

        if self._closed or not bool(self._controls().get("cancel")):
            return False
        from beatneat.ui.job_choices import confirm_run_cancel

        if not confirm_run_cancel(self, words.INTEGRITY_CHECK_JOB(), self._job.run, unit="files"):
            return False
        self._job.cancel()
        self.run_line.progress_label.setText(words.INTEGRITY_RECHECK_STOPPING())
        return True

    @Slot()
    def _show_run(self) -> None:
        if self._closed:
            return
        run = self._job.run
        run_id = str(run.get("run_id") or "")
        if run_id and run_id != self._scope_of and (self.running or self.paused):
            self._show_scope_of(run)
        if self.recheck.lost:
            self._refuse(words.INTEGRITY_CHECK_LOST())
        elif self._job.error and not self.running and self._results is None:
            self._refuse(self._job.error)
        self._update()

    def _show_scope_of(self, run: Mapping[str, Any]) -> None:
        """The card of a check this page did not start: one an earlier session paused."""

        arguments = run.get("arguments")
        if not isinstance(arguments, Mapping):
            return
        self._scope_of = str(run.get("run_id"))
        which = str(arguments.get("which") or OUTDATED)
        paths = arguments.get("paths")
        if paths:
            self._selection = tuple(Path(str(path)) for path in paths)
            self._selection_count = len(self._selection)
        folder = self.folder.widgets[_FOLDER]
        if which == "all" and not paths:
            folder.setText(str(arguments.get("folder") or ""))  # type: ignore[union-attr]
        self.cards.set_value(SELECTED if paths else PLACE if which == "all" else which)
        self._checked_scope = self._chosen()
        self._stale = False

    @Slot(object)
    def _run_ended(self, run: object) -> None:
        if self._closed or not isinstance(run, Mapping):
            return
        status = str(run.get("status") or "")
        if status not in {"completed", "cancelled", "failed", "paused", "interrupted"}:
            return  # refused before the first file: the job says why
        self._ending = Ending(status, _moment(run.get("finished_at")), self._job.error)
        self._load_results(run)
        self.refresh_counts()

    # -- the results ---------------------------------------------------------------------------

    def _load_results(self, run: Mapping[str, Any]) -> None:
        """List what the check found so far, off the GUI thread."""

        given = run.get("arguments")
        arguments = given if isinstance(given, Mapping) else {}
        result = run.get("result")
        since = str(arguments.get("checked_before") or run.get("submitted_at") or "")
        which = str(arguments.get("which") or OUTDATED)
        folder, paths = arguments.get("folder"), arguments.get("paths")
        before = self._before[1] if self._before is not None and self._before[0] == since else None
        factory = self._factory

        place = Path(str(folder)) if folder else None
        named = [Path(str(path)) for path in paths] if paths else None
        ended = run.get("status") == "completed"

        def read(_progress: Progress) -> object:
            start = datetime.fromisoformat(since)
            found = checked_files(factory, start, folder=place, paths=named)
            left = _left_out(result if isinstance(result, Mapping) else {})
            ids = record_ids(factory, [path for path, _reason in left]) if before else {}
            outcomes = _outcomes(result if isinstance(result, Mapping) else {})
            skipped = sum(outcomes.values())
            waiting = 0
            if not ended:
                chosen = cast("Which", which)
                waiting = count_unchecked(factory, chosen, start, folder=place, paths=named)
                waiting -= skipped - sum(outcomes[reason] for reason in _GONE)
            away = 0
            if not named:  # a named file out of reach is one of the files left out
                with factory() as session:
                    away = count_out_of_reach(session, cast("Which", which), folder=place)
            repairs = self.recheck.fitting_repairs(
                [
                    Path(item.path)
                    for item in found.files
                    if item.kind in {"damaged", "repairable", "fail"}
                ]
            )
            return _results(
                found,
                left,
                ids,
                before,
                which,
                skipped,
                max(waiting, 0),
                unavailable=away,
                repairs=repairs,
            )

        if since:
            self._loader.start("results", read)
        self._update()

    @Slot(str, object)
    def _on_results(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Results):
            return
        self._note_focus()
        typing = self.folder.isAncestorOf(QApplication.focusWidget() or self)
        self._results = result
        self._compare_scope()
        self.chips.set_counts(result.counts)
        # The first list that holds something: a clean result starts with its files.
        start = next((value for value, _text in _CHIPS if result.counts.get(value)), ALL)
        self.chips.set_value(start)
        self._fill()
        text, tone = self._outcome(result)
        actions: list[tuple[str, Callable[[], object]]] = []
        if result.repair_paths:
            actions.append(
                (
                    words.INTEGRITY_CHECK_OPEN_REPAIR(),
                    lambda: self.repair_requested.emit(result.repair_paths),
                )
            )
        if (
            self.cards.value() == NEVER
            and self._coverage
            and self._coverage.outdated
            and self._ending.status == "completed"
        ):
            actions.append((audio_words.SOUND_NEXT_CHECK(), lambda: self.cards.set_value(OUTDATED)))
        self.outcome.show_outcome(text, tone, actions)
        bind_enter(*self.outcome.buttons)
        self._update()
        self._fit_verdicts()
        if self._focus_here and not typing and self.table.isVisible():
            # The person waits for the results: the arrow keys go through them at once.
            self.table.setFocus(Qt.FocusReason.OtherFocusReason)

    def _outcome(self, results: Results) -> tuple[str, Tone]:
        """What the check did, over all its parts: a pause does not start the count again."""

        ending, checked = self._ending, results.checked
        if ending.status in {"paused", "interrupted"}:
            return "", "neutral"
        if not checked:
            parts = [words.INTEGRITY_CHECK_NONE_CHECKED() + "."]
        elif ending.status == "cancelled":
            parts = [words.INTEGRITY_CHECK_CANCELLED(n=checked)]
        else:
            parts = [words.INTEGRITY_CHECK_DONE(n=checked)]
        if ending.error:
            parts.insert(0, ending.error)
        if results.skipped:
            parts.append(words.INTEGRITY_CHECK_DONE_SKIPPED(n=results.skipped))
        if results.not_reached:
            parts.append(words.INTEGRITY_CHECK_NOT_REACHED(n=results.not_reached))
        if results.unavailable:
            parts.append(files_left_out(results.unavailable, 0))
        if ending.status == "failed":
            return " ".join(parts), "danger"
        return " ".join(parts), "ok" if results.complete else "neutral"

    def _fit_verdicts(self) -> None:
        """Room for every verdict in the person's text size. A width they set themselves stays."""

        table = self.table
        table.ensurePolished()
        font = table.font()
        font.setBold(True)
        metrics = QFontMetrics(font)
        widest = max(metrics.horizontalAdvance(text()) for text, _state in _VERDICTS.values())
        fit_table_contents(table, minimums=dict.fromkeys((1, 2), widest + _BADGE_ROOM))

    @Slot(str, str)
    def _on_results_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            text = words.INTEGRITY_CHECK_RESULTS_FAILED(error=message[:300])
            self._refuse(f"{self._ending.error} {text}".strip())
            self._update()

    def _fill(self) -> None:
        """List the files of the chosen chip."""

        results, chosen = self._results or Results(), self.chips.value()
        rows = results.rows
        if chosen == LOOK:
            rows = tuple(row for row in rows if row.kind not in {"pass", SKIPPED})
        elif chosen:
            rows = tuple(row for row in rows if row.kind == chosen)
        self.model.show_rows(rows)
        total = results.counts.get(chosen, 0)
        note = ""
        if results.rows and not total:
            note = words.TOOL_PAGE_CHIP_EMPTY()
        elif len(rows) < total:
            note = (
                words.INTEGRITY_CHECK_SKIPPED_MORE(shown=len(rows), n=total)
                if chosen == SKIPPED
                else words.TOOL_PAGE_PART(shown=len(rows), n=total)
            )
        self.list_note.setText(note)
        self.list_note.setVisible(bool(note))
        if rows:
            self.table.selectionModel().setCurrentIndex(
                self.model.index(0, 0),
                QItemSelectionModel.SelectionFlag.ClearAndSelect
                | QItemSelectionModel.SelectionFlag.Rows,
            )
        self._selected()

    def selected_row(self) -> CheckRow | None:
        index = self.table.selectionModel().currentIndex()
        return self.model.rows[index.row()] if index.isValid() else None

    def _selected(self) -> None:
        """The selected file in full, in the pane."""

        row = self.selected_row()
        self.why.show_why(
            None if row is None else _why(row),
            () if row is None else self._row_actions(row),
            writes=False,
        )

    def _row_actions(self, row: CheckRow) -> tuple[InspectorAction, ...]:
        actions: list[InspectorAction] = []
        if not row.path:
            return ()
        if row.kind == "damaged" and not row.reason:
            wiring = getattr(self.window(), "tools_wiring", None)
            if wiring is not None:
                actions.append(
                    InspectorAction(
                        words.TOOLS_CATALOG_DECODE_VERIFY_NAME(),
                        lambda: wiring.open_for_files("decode_verify", (Path(row.path),)),
                        words.CHECK_DECODE(),
                    )
                )
        elif row.kind == "repairable" and not row.reason:
            actions.append(
                InspectorAction(
                    words.INTEGRITY_CHECK_OPEN_REPAIR(),
                    lambda: self.repair_requested.emit((Path(row.path),)),
                )
            )
        menus = self._menus()
        if menus is not None:
            path = Path(row.path)
            for entry in (
                menus.play_item((path,)),
                menus.show_in_library_item((path,), source="Tools"),
            ):
                actions.append(
                    InspectorAction(entry.text, entry.trigger, entry.tooltip, entry.enabled)
                )
        return tuple(actions)

    # -- what the page shows -------------------------------------------------------------------

    def refresh_write_access(self) -> None:
        before = self.notice.isHidden()
        super().refresh_write_access()
        if before != self.notice.isHidden():
            self._update()

    def _update(self) -> None:
        if self._closed:
            return
        self._note_focus()
        under_way = self._busy or self.paused
        self.cards.setEnabled(not under_way)
        self.folder.setVisible(self.cards.value() == PLACE)
        self.folder.setEnabled(not under_way)
        self.cards.set_counts(self._card_counts())
        self.summary.setVisible(not under_way)
        self.run_line.setVisible(under_way)
        blocker = self._start_blocker()
        set_action_blocker(self.start_button, blocker, enabled=self.notice.isHidden())
        if under_way:
            self.outcome.hide()
            self._show_running()
            if not self.notice.isHidden():
                self.continue_button.setEnabled(False)
        else:
            self._show_start(blocker)
        listed = self._results is not None and bool(self._results.counts.get(ALL))
        for part in (self.chips, self.table, self.why):
            part.setVisible(listed)
        if not listed:
            self.list_note.hide()
        self._show_steps(under_way)
        self._keep_focus()

    def _note_focus(self) -> None:
        focus = QApplication.focusWidget()
        if focus is not None:
            self._focus_here = self.isAncestorOf(focus)

    def _keep_focus(self) -> None:
        """What had the focus can go away with a step: then it moves to what a key can do now."""

        if QApplication.focusWidget() is not None or not self._focus_here or not self.isVisible():
            return
        for widget in (
            self.pause_button,
            self.continue_button,
            self.start_button,
            self.header.back_button,
        ):
            if widget.isVisible() and widget.isEnabled():
                widget.setFocus(Qt.FocusReason.OtherFocusReason)
                return

    def _card_counts(self) -> dict[str, int]:
        counts = {SELECTED: self._selection_count}
        if self._coverage is not None:
            counts |= {OUTDATED: self._coverage.outdated, NEVER: self._coverage.never_checked}
        return counts

    def _show_start(self, blocker: str) -> None:
        count, results = self._count(), self._results
        self.start_button.setText(
            words.INTEGRITY_CHECK_CHECK_FILES(n=count) if count else words.TOOL_PAGE_CHECK()
        )
        # An answer is about the files it was asked for: not about another card or folder.
        answered = results is not None and not self._stale
        if results is not None and answered:
            look = results.counts.get(LOOK, 0)
            if look:
                headline = words.INTEGRITY_CHECK_FOUND(n=look)
            elif results.complete:
                headline = words.INTEGRITY_CHECK_NO_DAMAGE()
            elif results.checked:
                headline = words.INTEGRITY_CHECK_NO_DAMAGE_IN(n=results.checked)
            else:
                headline = words.INTEGRITY_CHECK_NONE_CHECKED()
        elif count and not blocker:
            headline = words.INTEGRITY_CHECK_READY(n=count)
        else:
            headline = blocker or words.INTEGRITY_CHECK_COUNTING()
        self.summary.headline_label.setText(headline)
        # Why Check is off stands once: as the heading, or below the answer.
        why_off = bool(blocker) and answered
        self.summary.note_label.setText(blocker if why_off else words.INTEGRITY_CHECK_ABOUT())
        # "Check again" helps only while there is something to check.
        stale = self._stale and not blocker
        self.summary.set_stale(words.TOOL_PAGE_STALE_SCOPE() if stale else "")

    def _show_running(self) -> None:
        line, paused = self.run_line, self.paused and not self._starter.busy
        controls, pending = self._controls(), self._job.command_pending
        title = words.TOOL_PAGE_FACT_PAUSED if paused else words.INTEGRITY_CHECK_JOB
        note = (
            words.INTEGRITY_CHECK_ON_SERVER if self._job.on_server else words.INTEGRITY_CHECK_LEFT
        )
        line.set_step(title(), "" if paused else note(), writes=False)
        self.pause_button.setVisible(not paused)
        self.pause_button.setEnabled(self.running and not pending and bool(controls.get("pause")))
        self.continue_button.setVisible(paused)
        self.continue_button.setEnabled(not pending and bool(controls.get("resume")))
        self.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))
        progress = self._job.run.get("progress") or {}
        total, done = progress.get("total"), progress.get("done") or 0
        if isinstance(total, int) and total > 0 and not self._starter.busy:
            line.progress_bar.setRange(0, total)
            line.progress_bar.setValue(min(int(done), total))
        else:
            line.progress_bar.setRange(0, 0)
        if paused:
            waiting = self._job.job.line()
            text = (
                words.INTEGRITY_RECHECK_PAUSED_LINE(line=waiting)
                if waiting
                else words.INTEGRITY_RECHECK_PAUSED()
            )
        elif self._starter.busy or not self._job.run.get("progress"):
            text = words.INTEGRITY_RECHECK_CHOOSING()
        else:
            text = progress_line(self._job)
        line.progress_label.setText(text)

    def _show_steps(self, under_way: bool) -> None:
        results = self._results
        # A step is done only when every file was: else it says what is left.
        unfinished = results is not None and not results.complete
        stopped = unfinished and self._ending.status != "completed"
        if under_way:
            step, stopped = PAGE_CHECK, False
        elif results is None or self._stale:
            step, stopped = PAGE_SCOPE, False
        else:
            step = PAGE_CHECK if stopped else PAGE_REVIEW
        partial = frozenset({PAGE_CHECK, PAGE_REVIEW} if unfinished else ())
        if (step, stopped, partial) != (
            self.steps.current,
            self.steps.stopped,
            self.steps.partial,
        ):
            self.steps.set_current(step, stopped=stopped, partial=partial)
        chosen = _TITLES.get(self.cards.value())
        look = 0 if results is None else results.counts.get(LOOK, 0)
        review = words.TOOL_PAGE_FACT_FOUND(n=look) if look else ""
        if under_way:
            paused = self.paused
            check = words.TOOL_PAGE_FACT_PAUSED() if paused else words.TOOL_PAGE_FACT_CHECKING()
        elif results is None:
            check = words.TOOL_PAGE_FACT_READS()
        elif self._stale:
            check, review = words.TOOL_PAGE_FACT_READS(), words.TOOL_PAGE_FACT_STALE()
        elif not unfinished:
            at = self._ending.at
            check = (
                words.TOOL_PAGE_FACT_READS()
                if at is None
                else words.TOOL_PAGE_FACT_CHECKED(when=local_time_text(at))
            )
            review = review or words.TOOL_PAGE_FACT_NOTHING()
        else:
            check = words.TOOL_PAGE_FACT_READ(n=results.checked)
            unchecked = results.skipped + results.not_reached + results.unavailable
            open_words = LeftOpen(unchecked).words()
            left = words.TOOL_PAGE_FACT_UNFINISHED() if stopped else open_words
            review = f"{review} · {left}" if look else left
        self.steps.set_facts(
            {
                PAGE_SCOPE: chosen() if chosen else words.TOOL_PAGE_FACT_CHOOSE(),
                PAGE_CHECK: check,
                PAGE_REVIEW: review,
            }
        )

    # -- the window ----------------------------------------------------------------------------

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self._busy:
            self.refresh_counts()
        self._show_run()

    def shutdown(self) -> None:
        """The window is closing; the check itself is the window's (``IntegrityRecheck``)."""

        self._closed = True
        self._typing.stop()
        for runner in (self._counter, self._starter, self._loader):
            runner.discard()


def progress_line(job: OperationRunJob) -> str:
    """The run's own words and the shared count, in the person's language."""

    progress = job.run.get("progress") or {}
    said, line = str(progress.get("message") or ""), job.job.line()
    done, total = progress.get("done"), progress.get("total")
    counted = isinstance(total, int) and isinstance(done, int) and said.startswith("Checked ")
    if said == words.INTEGRITY_RECHECK_WRITING.text:
        shown = words.INTEGRITY_RECHECK_WRITING()
    elif isinstance(total, int) and said.startswith("Checking "):
        shown = words.INTEGRITY_CHECK_BEGIN(n=total)
    elif not said or counted:  # the shared count says it
        return line if line else words.INTEGRITY_RECHECK_STARTING()
    else:
        shown = said
    return f"{shown} · {line}" if line else shown


def _moment(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _coverage_text(coverage: IntegrityCoverage) -> str:
    parts = [words.INTEGRITY_CHECK_COVERAGE(checked=coverage.checked, n=coverage.tracks)]
    if coverage.outdated:
        parts.append(words.INTEGRITY_CHECK_COVERAGE_OLDER(n=coverage.outdated))
    if coverage.away:
        parts.append(words.TOOL_PAGE_UNREAD_UNREACHABLE(n=coverage.away))
    return " · ".join(parts)


def _outcomes(result: Mapping[str, Any]) -> dict[str, int]:
    """How many files the check left out, for each reason."""

    given = result.get("by_outcome")
    counts = given if isinstance(given, Mapping) else {}
    return {reason: int(counts.get(reason) or 0) for reason in NOT_CHECKED}


def _left_out(result: Mapping[str, Any]) -> list[tuple[str, str]]:
    listed = result.get("not_checked")
    return [
        (str(item["path"]), str(item.get("reason") or ""))
        for item in (listed if isinstance(listed, list) else ())
        if isinstance(item, Mapping) and item.get("path")
    ]


def _results(
    found: CheckedFiles,
    left: Sequence[tuple[str, str]],
    ids: Mapping[str, int],
    before: Mapping[int, Verdict] | None,
    which: str,
    skipped: int,
    not_reached: int,
    *,
    unavailable: int = 0,
    repairs: Mapping[str, tuple[str, ...]] | None = None,
) -> Results:
    """The rows and counts of one check. ``before`` is None after a restart: only the kind of
    check then says something about the earlier verdicts."""

    def earlier(record_id: int | None) -> tuple[str, Verdict | None]:
        if before is None or record_id is None:
            return {OUTDATED: "older", NEVER: "never"}.get(which, "unknown"), None
        verdict = before.get(record_id)
        return ("never", None) if verdict is None else (verdict.read().classification, verdict)

    rows: list[CheckRow] = []
    counts_now = dict(found.counts)
    for item in found.files:
        word, verdict = earlier(item.record_id)
        name = PureWindowsPath(item.path).name
        kinds = (repairs or {}).get(item.path, ())
        kind = item.kind
        if (
            kind == "repairable"
            and repairs is not None
            and (not kinds or kinds == ("unavailable",))
        ):
            counts_now[kind] -= 1
            kind = "damaged"
            counts_now[kind] = counts_now.get(kind, 0) + 1
        elif kinds and kinds != ("unavailable",) and kind != "repairable":
            counts_now[kind] -= 1
            kind = "repairable"
            counts_now[kind] = counts_now.get(kind, 0) + 1
        rows.append(CheckRow(item.path, name, kind, word, item.today, verdict, repairs=kinds))
    for path, reason in left:
        word, verdict = earlier(ids.get(path))
        name = PureWindowsPath(path).name
        rows.append(CheckRow(path, name, SKIPPED, word, before=verdict, reason=reason))
    passed = found.counts.get("pass", 0)
    counts = {
        LOOK: found.total - passed,
        PASSED: passed,
        DAMAGED: counts_now.get("damaged", 0),
        SKIPPED: skipped,
        ALL: found.total + skipped,
    }
    return Results(tuple(rows), counts, counts_now.get("repairable", 0), not_reached, unavailable)


def _why(row: CheckRow) -> Why:
    """What the pane says of one file: today's findings, and what an older check had said."""

    if row.reason or row.today is None:
        reason = _REASONS.get(row.reason, words.INTEGRITY_CHECK_FAILED)
        text = reason()
    else:
        text = (
            " ".join(audio_problem(finding) for finding in row.today.read().findings)
            or words.INTEGRITY_CHECK_CLEAN()
        )
    if row.before is not None and row.before.older:
        findings = " ".join(audio_problem(finding) for finding in row.before.read().findings)
        if findings:
            text += "\n\n" + words.INTEGRITY_CHECK_EARLIER_FOUND(findings=findings)
    note = ""
    if row.repairs:
        note = repair_note(row.repairs)
    elif row.kind == "damaged":
        note = words.CHECK_DECODE()
    elif row.kind == "repairable":
        note = words.INTEGRITY_CHECK_REPAIR_NOTE()
    return Why(
        title=row.name,
        path=row.path,
        text=text,
        facts=(
            (words.INTEGRITY_CHECK_EARLIER(), _VERDICTS[row.earlier][0]()),
            (words.INTEGRITY_CHECK_TODAY(), _VERDICTS[row.kind][0]()),
        ),
        note=note,
    )


__all__ = [
    "NEVER",
    "OUTDATED",
    "PLACE",
    "SELECTED",
    "IntegrityCheckPage",
]
