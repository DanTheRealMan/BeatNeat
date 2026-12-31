"""Tools > Format conversion: a recipe as one sentence, a plan to look at, and the conversion.

0.9.10: the page stands on the shared tool frame (``ToolShell``). **What**, **Into** and
**Where** are three cards (``ui/format_conversion_cards.py``), and a sentence above them says the
same in words. **Plan** reads the files and lists every new one (``ui/format_conversion_files.py``)
without writing anything. **Convert** asks, and starts the conversion as an operation run. Any
change of the recipe makes the plan out of date: only what the list shows is ever converted.

A large choice can start with its first files; the page then offers to plan the others. The files
of the choice are counted while the person looks at the cards, from names alone. Neither counting,
planning nor converting reads media or the database on the window's thread.

However a conversion ends (done, cancelled, failed, interrupted, or its server went away), the
journal says what became of each file, and the page shows that with its Undo. An interrupted
conversion can continue, also after BeatNeat was started again.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePath
from time import monotonic
from typing import Any, Final

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.move_warnings import warning_lines
from beatneat.application.playlists_left import PLAYLISTS_LEFT
from beatneat.automation.desktop_server import (
    DesktopServerRefused,
    DesktopServerUnavailable,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui import run_capacity
from beatneat.ui.audio_progress import run_line
from beatneat.ui.audio_tool_page import AudioToolPage, StepStop
from beatneat.ui.charts import format_bytes
from beatneat.ui.format_conversion_cards import RecipePanel
from beatneat.ui.format_conversion_files import (
    FileRow,
    FileTable,
    Item,
    confirmed_files,
    ended,
    journal_files,
    notice,
    plan_rows,
    quieter_lines,
    why,
    with_results,
)
from beatneat.ui.format_conversion_recipe import (
    count_kinds,
    format_name,
    format_words,
    request,
    short_name,
    why_not,
)
from beatneat.ui.job_choices import confirm_run_cancel
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.path_words import path_end
from beatneat.ui.playlist_file_confirmation import (
    playlist_exception_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_server_service import (
    FROM_DATABASE,
    UNANSWERED,
    ToolServerService,
    ToolService,
    continue_run,
    look_at_run,
    start_run,
    stop_run,
)
from beatneat.ui.tool_status_line import ago
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.whole_check_tool import away_text
from beatneat.ui.write_access_question import WriteBlocked
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_COUNT: Final = "library.convert_formats.plan"
_PLAN: Final = "library.convert_formats.preview"
_EXECUTE: Final = "library.convert_formats.execute"
_UNDO: Final = "library.convert_formats.undo"
_ACTION: Final = "convert formats"
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
# 0.8.61: a cancelled run discarded its progress; only a paused or interrupted one goes on.
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
_CHIPS: Final = (
    ("all", words.CONVERT_SHOW_ALL),
    ("ready", words.CONVERT_SHOW_READY),
    ("done", words.CONVERT_SHOW_DONE),
    ("failed", words.CONVERT_SHOW_FAILED),
    ("left", words.CONVERT_SHOW_LEFT),
)
# It ended on its own, with an error or at its start: nothing continues it.
_BROKE_OFF: Final = frozenset({"failed", "refused"})
# Looks that nobody waits for: what a person asks for goes before them.
_QUIET: Final = frozenset({"poll", "last"})
# Files that a conversion did not do, so that the next plan asks for them again.
_NOT_DONE: Final = frozenset({"same", "failed"})

# The question names so many cue and checksum files.
_NAMED: Final = 3
# What each chip lists.
_STATES: Final[Mapping[str, frozenset[str]]] = {
    "ready": frozenset({"ready", "waiting"}),
    "done": frozenset({"done"}),
    "failed": frozenset({"failed", "recovery", "half", "same", "unsure", "undone"}),
    "left": frozenset({"left"}),
}

type Document = dict[str, Any]


def _writable(service: ToolService) -> ToolService:
    if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
        raise ValueError(words.AUDIO_CONVERT_WRITER.text)
    return service


class FormatConversionPage(AudioToolPage):
    """Choose a recipe, plan it, look at every new file, and convert."""

    wrote = Signal()
    activity_requested = Signal()

    repair_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        write_blocked: WriteBlocked | None = None,
        journal: Callable[[Any, str], Item | None] = journal_files,
    ) -> None:
        super().__init__(
            words.AUDIO_CONVERT_TITLE(),
            "lossless-conversion",
            description=words.CONVERT_SUBTITLE(),
            touches=("files", "undo"),
            writing=self._writes_now,
            running=self._runs_now,
            write_blocked=write_blocked,
        )
        # A plan is kept until it is confirmed, so it needs writing too (owner ruling of 0.9.8:
        # the page opens in a window that only reads, and each click that writes asks).
        self.check_writes = True
        self._factory = service_factory
        self._confirm = confirm
        self._journal = journal
        self._service: ToolService | None = None
        self._selected: tuple[Path, ...] = ()
        self._selection_count = -1
        self._settings: UserSettings | None = None
        # The plan the page shows, the recipe it is for, and why it can no longer be confirmed.
        self._plan_result: Document = {}
        self._plan_key: object = None
        self._planned_at: datetime | None = None
        self._format = ""
        # What the plan asked for, and the files after its first part.
        self._asked_plan: Document | None = None
        self._later: list[str] = []
        # The files a conversion left, as the next plan asks for them.
        self._rest: Document | None = None
        # The same request while the page shows the plan for them.
        self._rest_planned: Document | None = None
        self._rows: tuple[FileRow, ...] = ()
        self._converted = False
        self._run: Document = {}
        self._confirmation = ""
        self._left_out = 0
        # The plan of the conversion that is starting, and its files, in case it is refused.
        self._starting: tuple[Document, tuple[FileRow, ...]] = ({}, ())
        # The step a person waits for, in words, whether it writes, and its Cancel.
        self._doing = ""
        self._doing_writes = False
        self._step_started: float | None = None
        self._step = StepStop()
        self._count_stop = StepStop()
        self._closed = False

        self._work = TaskRunner(self)
        self._work.succeeded.connect(self._finished)
        self._work.failed.connect(self._failed)
        self._work.progress.connect(self._step_progress)
        self._work.busy_changed.connect(self._update)
        self._counter = TaskRunner(self)
        self._counter.succeeded.connect(self._counted)
        self._counter.failed.connect(self._not_counted)
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self._poll)

        self._build(session_factory)
        self._connect_steps()
        self._update()

    # -- building ----------------------------------------------------------------------------

    def _build(self, session_factory: SessionFactory | None) -> None:
        self.recipe = RecipePanel()
        self.recipe.changed.connect(self._recipe_changed)
        self.recipe.scope_changed.connect(self._count)
        self.add_scope(self.recipe)
        # The names a test or a guide picture finds the choices by.
        self.target, self.quality = self.recipe.into.target, self.recipe.into.quality
        self.location, self.output = self.recipe.where.location, self.recipe.where.output
        self.pilot_first = self.recipe.where.pilot_first
        self.scope_kind = self.recipe.what.scope_kind
        self.chips = CountChips([CountChip(value, text()) for value, text in _CHIPS])
        self.chips.chosen.connect(lambda _value: self._show_rows())
        self.add_filters(self.chips)
        body = QWidget()
        body.setObjectName("formatConversionBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        self.empty = QLabel(words.CONVERT_EMPTY())
        self.empty.setObjectName("toolPageNote")
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.empty, 1)
        self.files = FileTable(session_factory)
        self.files.selectionModel().selectionChanged.connect(self._show_file)
        column.addWidget(self.files, 1)
        self.set_body(body)
        self.details = WhyInspector()
        self.set_inspector(self.details)

    def _connect_steps(self) -> None:
        self.repair_button = self.bar.all_button
        self.repair_button.setText(words.REPAIR_FILES_NAME())
        self.repair_button.setAccessibleName(words.REPAIR_FILES_NAME())
        self.repair_button.setToolTip(words.REPAIR_FILES_NAME())
        self.repair_button.clicked.connect(self.repair_requested)
        self.summary.check_button.hide()
        self.plan_button = self.bar.choose_button
        self.plan_button.show()
        self.plan_button.setToolTip(words.CONVERT_PLAN_TIP())
        self.on_write(self.plan_button, _ACTION, self._plan, self._asked_for)
        self.write_button = self.bar.apply_button
        self.on_write(self.write_button, _ACTION, self._write, lambda: id(self._plan_result))
        self.undo_button = self.bar.undo_button
        self.on_write(self.undo_button, "undo this conversion", self._undo_all, self._receipts)
        self.pause_button = self.run_line.pause_button
        self.continue_button = self.run_line.continue_button
        self.cancel_button = self.run_line.cancel_button
        self.cancel_button.setAccessibleName(words.AUDIO_CONVERT_CANCEL())
        self.pause_button.clicked.connect(self._pause)
        self.continue_button.clicked.connect(self._continue)
        self.cancel_button.clicked.connect(self._cancel)
        self.job = OperationRunJob(
            "format_conversion",
            words.AUDIO_CONVERT_TITLE(),
            pause=self.pause_button,
            continue_=self.continue_button,
            cancel=self.cancel_button,
            send_cancel=self._send_cancel,
            unit="files",
            writes_files=True,
        )

    # -- opening -----------------------------------------------------------------------------

    def open_selection(
        self,
        selected: Sequence[Path],
        settings: UserSettings,
        *,
        audit_on_open: bool = False,
        selection_count: int | None = None,
    ) -> None:
        """Show the page. What was planned or converted for the same tracks stays; other tracks
        start a new recipe, unless something runs."""

        del audit_on_open  # the files are counted at once, and only Plan reads them
        if self._closed:
            return
        paths = tuple(selected)
        count = len(paths) if selection_count is None else selection_count
        same = paths == self._selected and count == self._selection_count
        if self._runs_now() or self._paused():
            return
        if (
            same
            and (self._converted or (self._rows and settings == self._settings))
            and (not count or self._planned_for(paths, count))
        ):
            return
        self._service = None
        self._selected, self._selection_count, self._settings = paths, count, settings
        self._plan_result, self._plan_key = {}, None
        self._asked_plan, self._later = None, []
        self._rest = self._rest_planned = None
        self._rows, self._converted, self._run = (), False, {}
        self.say("")
        self._show_rows()
        # The recipe asks for the count of its files.
        self.recipe.set_up(paths, count, settings)
        self._ask_last()

    def _planned_for(self, paths: tuple[Path, ...], count: int) -> bool:
        """The cards, saved request and actual plan must all name this selection."""
        scope = (self._asked_plan or {}).get("scope") or {}
        return (
            len(paths) == count
            and self.recipe.scope().kind == "paths"
            and scope.get("paths") == [str(path) for path in paths]
            and len(self._rows) == count
            and {Path(row.source) for row in self._rows} == set(paths)
        )

    def _ask_last(self) -> None:
        """Whether the last conversion still runs, or stopped before its end: an earlier window
        or the server began it."""

        def last(service: ToolService, _progress: Progress) -> Document:
            runs = service.list_operation_runs(operation=_EXECUTE, limit=1).get("runs") or [{}]
            run, state = runs[0], runs[0].get("status")
            going = state in _ACTIVE | _RESUMABLE or (
                state in _BROKE_OFF and self._some_left(service, str(run["run_id"]))
            )
            return {**run, "run_id": str(run["run_id"]) if going else ""}

        if not self._work.busy:
            self._followed("last", last)

    def _some_left(self, service: ToolService, run_id: str) -> bool:
        """Whether a conversion that broke off did some of its files, and not all of them."""

        found = self._read_conversion(service, look_at_run(service, run_id))
        files = found["run"].get("files")
        if not files or found["request"] is None:
            return False
        states = {row.state for row in with_results(found["rows"], files, others="same")}
        return "done" in states and not states.isdisjoint(_NOT_DONE)

    def _read_conversion(self, service: ToolService, run: Document) -> Document:
        """The files of a conversion that this page did not begin, and what became of them."""

        confirmation = str((run.get("arguments") or {}).get("confirmation_id") or "")
        plan = confirmed_files(service, confirmation) or {}
        return {
            "run": self._stands(service, run, confirmation),
            "rows": with_results(
                plan_rows(plan, (plan.get("request") or {}).get("output_root") or ""),
                (),
                others="waiting",
            ),
            "confirmation": confirmation,
            "format": format_name(str(plan.get("target") or "")),
            "request": plan.get("request"),
        }

    def _tell_last(self, run: Document) -> None:
        if run["run_id"] and not (self._rows or self._run or self.outcome.isVisible()):
            running = run["status"] in _ACTIVE
            self.say(
                (words.CONVERT_EARLIER_RUNNING if running else words.CONVERT_EARLIER)(),
                "neutral",
                [(words.CONVERT_SHOW_IT(), lambda: self._show_last(run["run_id"]))],
            )

    def _show_last(self, run_id: str) -> None:
        """Take up a conversion that this page did not begin."""

        if self._runs_now() or self._paused():
            return

        def read(service: ToolService, _progress: Progress) -> Document:
            return self._read_conversion(service, look_at_run(service, run_id))

        self.say("")
        self._followed("earlier", read)

    def _take_up(self, found: Document) -> None:
        # Plan is about its files that are left, until the cards say something else.
        self._plan_result, self._plan_key = {}, self._key()
        self._asked_plan, self._later = found["request"], []
        self._rest = self._rest_planned = None
        self._rows, self._converted, self._left_out = found["rows"], True, 0
        self._confirmation, self._format = found["confirmation"], found["format"]
        self._show_rows()
        self._follow(found["run"])

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.fit_body.start()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.fit_body.start()

    # -- counting the files ------------------------------------------------------------------

    def _count(self) -> None:
        """Count the files of the scope by their names, away from the window. A new choice stops
        the count of the last one."""

        self._count_stop.cancel()
        self._counter.discard()
        scope = self.recipe.scope()
        if scope.missing():
            # Too many tracks to list: how many they are is known all the same.
            many = scope.kind == "paths" and scope.selected
            self.recipe.show_counts(None, words.CONVERT_COUNTED(n=scope.selected) if many else "")
            return
        if scope.kind == "paths":
            # What Library selected is known already.
            counts = count_kinds(scope.paths)
            self.recipe.show_counts(counts, words.CONVERT_COUNTED(n=counts.total()))
            return
        self.recipe.show_counts(None, words.CONVERT_COUNTING())
        stop, factory, service = StepStop(), self._factory, self._service
        self._count_stop = stop
        arguments = {"request": {"scope": scope.document(), "location": "beside"}}

        def work(progress: Progress) -> tuple[ToolService, object, Document]:
            active = service or factory()
            return active, scope, active.invoke(_COUNT, arguments, controls=stop.controls(progress))

        def start() -> None:
            if stop is self._count_stop and not self._closed:
                self._counter.start("count", work)

        self._counter.replace_when_idle(start)

    @Slot(str, object)
    def _counted(self, _phase: str, outcome: tuple[ToolService, object, Document]) -> None:
        service, scope, result = outcome
        if self._closed or scope != self.recipe.scope() or result.get("cancelled"):
            return
        self._service = self._service or service
        counts = result.get("extensions") or {}
        label = (
            words.CONVERT_COUNTED_SCAN
            if self.scope_kind.currentData() == "library"
            else words.CONVERT_COUNTED
        )
        said = (label(n=int(result.get("total") or 0)), away_text(result))
        self.recipe.show_counts(counts, " ".join(part for part in said if part))

    @Slot(str, str)
    def _not_counted(self, _phase: str, message: str) -> None:
        if not self._closed:
            text = words.CONVERT_NOT_COUNTED(why=ended(notice(message)))
            self.recipe.show_counts(None, text)

    # -- the recipe --------------------------------------------------------------------------

    def _key(self) -> object:
        return self.recipe.recipe(), self.recipe.scope(), self.recipe.place()

    @property
    def _stale(self) -> bool:
        """Whether the plan is for another recipe than the cards say now. With the same recipe
        again it says what it does."""

        return bool(self._plan_result) and self._key() != self._plan_key

    def _recipe_changed(self) -> None:
        self._update()

    def _request(self) -> Document:
        return request(self.recipe.recipe(), self.recipe.scope(), self.recipe.place())

    def _asked_for(self) -> object:
        """What Plan is about (a click that waited for the switch to writing starts only this)."""

        rest = self._others()
        return self._key() if rest is None else id(rest)

    def _others(self) -> Document | None:
        """The request for the files after a first part, when Plan is about them."""

        rest = self._rest if self._converted else self._rest_planned
        return rest if self._key() == self._plan_key else None

    # -- planning ----------------------------------------------------------------------------

    def _plan(self) -> None:
        if self._runs_now() or self._why_no_plan():
            return
        rest, key = self._others(), self._key()
        asked = self._request() if rest is None else rest
        # The files that are left keep the format of their conversion.
        new_format = (
            format_words(self.recipe.recipe(), self.recipe.flac_level)
            if rest is None
            else self._format
        )
        # Counting owns its own worker. Only another scope or shutdown supersedes it.
        self.say("")
        step = StepStop()
        self._step = step

        def plan(service: ToolService, progress: Progress) -> Document:
            result = _writable(service).invoke(
                _PLAN, {"request": asked}, controls=step.controls(progress)
            )
            return {
                "plan": result,
                "rows": plan_rows(result, asked.get("output_root") or ""),
                "asked": asked,
                "others": rest is not None,
                "key": key,
                "format": new_format,
            }

        self._followed("plan", plan, words.CONVERT_PLANNING())

    def _planned(self, outcome: Document) -> None:
        result, asked = outcome["plan"], outcome["asked"]
        if result.get("cancelled"):
            self.say(words.CONVERT_PLAN_CANCELLED())
            return
        self._asked_plan = asked
        self._later = list((result.get("pilot") or {}).get("remaining_paths") or ())
        self._rest = None
        self._rest_planned = asked if outcome["others"] else None
        self._plan_result, self._plan_key = result, outcome["key"]
        self._format = outcome["format"]
        self._planned_at = datetime.now(UTC)
        self._rows, self._converted, self._run = outcome["rows"], False, {}
        self.chips.buttons["all"].setChecked(True)
        self._show_rows()
        self.focus_result(self.files if self._rows else self.empty)

    def _why_no_plan(self) -> str:
        """Why Plan is off; "" when it is on."""

        if self._run.get("status") in _ACTIVE:
            return words.CONVERT_RUNNING_FIRST()
        if self._paused():
            return words.CONVERT_PAUSED_FIRST()
        if self._converted and self._others() is not None:
            return ""
        panel = self.recipe
        return why_not(panel.recipe(), panel.scope(), panel.place(), panel.count())

    # -- converting --------------------------------------------------------------------------

    def _write(self) -> None:
        plan = self._plan_result
        confirmation = run_capacity.token(plan)
        ready = [row for row in self._rows if row.state == "ready"]
        if not (confirmation and ready) or self._stale or self._runs_now() or self._paused():
            return
        if (
            not self._confirm(
                self, run_capacity.recovery_question(self._question(plan, ready), plan)
            )
            or self._closed
        ):
            return
        if self._plan_result is not plan or self._stale or self._work.busy:
            return
        # A plan is good for one conversion.
        self._plan_result, self._starting = {}, (plan, self._rows)
        self._confirmation, self._rest = str(confirmation), None
        self._left_out = len(self._rows) - len(ready)
        self._converted, self._run = True, {}
        self._rows = with_results(self._rows, (), others="waiting")
        self.chips.buttons["all"].setChecked(True)
        self._show_rows()
        self.say("")
        arguments = {"confirmation_id": confirmation}
        if exception_id := plan.get("playlist_exception_confirmation_id"):
            arguments["playlist_exception_confirmation_id"] = exception_id

        def run(service: ToolService, _progress: Progress) -> Document:
            try:
                begun = start_run(_writable(service), _EXECUTE, arguments)
            except UNANSWERED as error:
                return {"lost": str(error)}
            return self._stands(service, begun, str(confirmation))

        self._followed("convert", run, words.CONVERT_STARTING(), writes=True)

    def _question(self, plan: Document, ready: Sequence[FileRow]) -> WriteConfirmationSpec:
        """Every file that is converted and every playlist that follows, before it is done."""

        count = len(ready)
        # What the plan does decides, never what the cards say meanwhile.
        location = plan.get("location")
        replaces = location == "replace" or any(row.replaces for row in ready)
        if replaces:
            effect = words.AUDIO_CONVERT_RETIRE(n=count)
            undo = words.AUDIO_CONVERT_RETURN_ORIGINAL(n=count)
        else:
            stays = (
                words.AUDIO_CONVERT_STAYS_BESIDE
                if location == "beside"
                else words.AUDIO_CONVERT_STAYS
            )
            effect, undo = stays(n=count), words.AUDIO_CONVERT_MOVE_NEW(n=count)
        lossy_copies = not replaces and any(row.loss in {"lossy", "lossy_again"} for row in ready)
        summary = words.AUDIO_CONVERT_SUMMARY(
            n=count, effect=words.CONVERT_COPY_LOSS() if lossy_copies else effect
        )
        field = words.AUDIO_GAIN_FILE() if replaces else words.CONVERT_NEW_FILE()
        left = len(self._rows) - count
        title = words.CONVERT_CONFIRM_FIRST if plan.get("pilot") else words.CONVERT_CONFIRM
        return WriteConfirmationSpec(
            title(n=count),
            summary,
            tuple(
                ChangeRow(
                    row.name,
                    field,
                    path_end(row.source) if replaces else None,
                    path_end(row.target),
                    tooltip=f"{row.source} → {row.target}",
                )
                for row in ready
            )
            + playlist_removal_rows(plan),
            (words.AUDIO_CONVERT_BACKUP(), words.AUDIO_CONVERT_VERIFY()),
            confirm_label=words.CONVERT_CONFIRM_LABEL(n=count),
            unchanged=(
                *((words.CONVERT_CONFIRM_LEFT(n=left),) if left else ()),
                words.CONVERT_CONFIRM_UNCHANGED(),
            ),
            reversibility=undo,
            can_undo=True,
            item_heading=words.CONVERT_FILE(),
            **playlist_exception_dialog_fields(
                plan.get("playlist_problems", ()),
                (
                    *([] if lossy_copies else _lost_quality(ready)),
                    *quieter_lines(ready),
                    *_named_in(ready),
                    *warning_lines(plan),
                ),
                plan.get("playlist_notes", ()),
            ),
        )

    def _stands(self, service: ToolService, run: Document, confirmation: str) -> Document:
        """The run and, once it stands still, what became of its files (``files``). The journal
        knows that, whatever the run's own result says: a run that failed or was interrupted has
        none. ``None``: nobody can say now."""

        if run.get("status") in _ACTIVE:
            return run
        known = self._journal(service, confirmation)
        files = (run.get("result") or {}).get("items") if known is None else known["files"]
        return {**run, "files": files}

    def _follow(self, run: Document) -> None:
        """Show the conversion's state; ask again while it goes on."""

        self._run = run
        state = str(run.get("status") or "")
        if state in _ACTIVE:
            self._timer.start()
            return
        self._timer.stop()
        files, paused = run.get("files"), state in _RESUMABLE
        self._rows = with_results(
            self._rows,
            files or (),
            others="waiting" if paused else "unsure" if files is None else "same",
            goes_on=paused,
        )
        self._rest = None if paused else self._left_over()
        self._show_rows()
        if state != "paused":
            if not paused:
                self.recipe.collapse(True)
            self._tell(state, str((run.get("error") or {}).get("message") or ""))
            self.focus_result()
        if files or files is None:
            # Every list that names these files is from before the conversion.
            self.wrote.emit()

    def _left_over(self) -> Document | None:
        """What a conversion that ended did not do, as the next plan asks for it: the files it
        did not reach or could not convert, and the ones after its first part."""

        paths = [row.source for row in self._rows if row.state in _NOT_DONE] + self._later
        if self._asked_plan is None or not paths:
            return None
        return {**self._asked_plan, "scope": {"paths": paths}, "pilot_first": False}

    def _tell(self, state: str, error: str) -> None:
        states = self._states()
        done, failed, half = states["done"], states["failed"], states["half"]
        if state == "completed" and done == len(self._rows) - states["left"] > 0 and not error:
            # A short run can finish between polls. Only finish the count when the
            # receipts account for every planned conversion, including after a resume.
            progress = {"done": done, "total": done, "percent": 100}
            self._run = {**self._run, "progress": progress}
            self.run_line.progress_bar.setRange(0, 100)
            self.run_line.progress_bar.setValue(100)
            self.run_line.progress_label.setText(self._progress_text(state, progress))
        recovery, unsure, undone = states["recovery"], states["unsure"], states["undone"]
        rest, waiting = states["same"], states["waiting"]
        going = state == "interrupted"
        reason = next((row.why for row in self._rows if row.state == "failed" and row.why), "")
        parts = [
            words.CONVERT_RESULT_CANCELLED() if state == "cancelled" else "",
            words.CONVERT_RESULT_INTERRUPTED() if going else "",
            words.CONVERT_RESULT_DONE(n=done, format=self._format)
            if done
            else words.CONVERT_RESULT_UNKNOWN()
            if unsure or (going and self._run.get("files") is None)
            else ""
            if half or recovery or undone
            else words.CONVERT_RESULT_NONE(),
            _sizes(self._rows) if done else "",
            words.CONVERT_RESULT_FAILED(n=failed, why=ended(reason)) if failed else "",
            words.CONVERT_RESULT_RECOVERY(n=recovery) if recovery else "",
            words.CONVERT_RESULT_UNDONE(n=undone) if undone else "",
            words.CONVERT_RESULT_HALF(n=half) if half and not going else "",
            words.CONVERT_RESULT_REST(n=rest) if rest else "",
            words.CONVERT_RESULT_GOES_ON(n=waiting + half) if going and waiting + half else "",
            words.CONVERT_RESULT_LEFT(n=self._left_out) if self._left_out else "",
            ended(notice(error)) if error and not going else "",
        ]
        wrong = failed or recovery or (error and state == "failed")
        actions = [(words.CONVERT_SEE_ACTIVITY(), self.activity_requested.emit)]
        self.say(
            " ".join(part for part in parts if part),
            "danger"
            if wrong
            else "ok"
            if done and done == len(self._rows) and not error
            else "neutral",
            actions if done or recovery or half or unsure else (),
        )

    # -- undoing -----------------------------------------------------------------------------

    def _receipts(self) -> tuple[str, ...]:
        return tuple(row.operation for row in self._rows if row.operation)

    def _undo_all(self) -> None:
        self._undo([row for row in self._rows if row.operation])

    def _undo_one(self) -> None:
        if self.write_refused(
            "undo this conversion", self._undo_one, words.CONVERT_UNDO_ONE(), self.files.selected
        ):
            return
        row = self.files.selected()
        if row is not None and row.operation:
            self._undo([row])

    def _undo(self, rows: Sequence[FileRow]) -> None:
        # A conversion that waits for Continue lets go of its files: what is undone stays undone.
        if not rows or self._runs_now():
            return
        count, back = len(rows), sum(row.replaces for row in rows)
        field = words.AUDIO_GAIN_FILE()
        summary = (
            words.CONVERT_UNDO_BACK(n=back) if back else "",
            words.CONVERT_UNDO_AWAY(n=count - back) if count > back else "",
            words.CONVERT_UNDO_COMPANIONS(),
            words.CONVERT_UNDO_PLAYLISTS() if back else "",
        )
        confirmed = self._confirm(
            self,
            WriteConfirmationSpec(
                words.CONVERT_UNDO_TITLE(n=count),
                " ".join(part for part in summary if part),
                tuple(
                    ChangeRow(
                        short_name(row.target),
                        field,
                        path_end(row.target),
                        path_end(row.source) if row.replaces else None,
                        tooltip=f"{row.target} → {row.source}" if row.replaces else row.target,
                    )
                    for row in rows
                ),
                (words.CONVERT_UNDO_CHECK(),),
                confirm_label=words.CONVERT_UNDO_LABEL(n=count),
                reversibility=words.AUDIO_CONVERT_UNDO_SAME(),
                item_heading=words.CONVERT_FILE(),
            ),
        )
        if not confirmed or self._closed or self._work.busy:
            return
        # The newest first, as any Undo goes.
        asked = tuple((row.source, row.operation) for row in reversed(rows))
        step = StepStop()
        self._step = step
        self.say("")

        confirmation = self._confirmation

        def undo(service: ToolService, progress: Progress) -> Document:
            result = _undo_files(service, asked, step, progress)
            some = result.get("lost") or any(result["results"].values())
            known = self._journal(service, confirmation) if some else None
            if known is not None:
                # Whatever the answer was, the journal says which files were undone all the same.
                result["files"] = known["files"]
                operations = {operation for _source, operation in asked}
                for file in known["files"]:
                    if file["id"] in operations and file["state"] in {"UNDONE", "FAILED"}:
                        result["results"][file["id"]] = ""
                        if file["state"] == "FAILED":
                            result["settled"][file["id"]] = notice(str(file.get("message") or ""))
            return result

        self._followed("undo", undo, words.CONVERT_UNDOING(), writes=True)

    def undone_elsewhere(self, operations: Collection[str], *, failure: str = "") -> None:
        """Activity took these conversions back: this page does not offer their Undo again."""

        if self._closed or not any(row.operation in operations for row in self._rows):
            return
        self._rows = tuple(
            replace(row, state="failed" if failure else "undone", operation="", why=failure)
            if row.operation in operations
            else row
            for row in self._rows
        )
        self._show_rows()
        self._update()

    def _undone(self, result: Document) -> None:
        results = result["results"]
        settled = result.get("settled") or {}
        already = result.get("already") or ()
        self._rows = tuple(
            row
            if row.operation not in results or results[row.operation]
            else replace(row, state="failed", operation="", why=settled[row.operation])
            if row.operation in settled
            else replace(row, state="undone", operation="", why="")
            for row in with_results(self._rows, result.get("files") or (), goes_on=self._paused())
        )
        self._show_rows()
        undone = sum(not problem for problem in results.values()) - len(settled) - len(already)
        problems = [problem for problem in results.values() if problem]
        rest = int(result["asked"]) - len(results)
        lost = str(result.get("lost") or "")
        stay: Sequence[str] = result.get("stay") or ()
        missed = int(result.get("missed") or 0)
        parts = (
            words.CONVERT_RESULT_CANCELLED() if result.get("cancelled") else "",
            words.CONVERT_UNDONE(n=undone) if undone else "",
            words.CONVERT_UNDO_ALREADY(n=len(already)) if already else "",
            words.CONVERT_RESULT_FAILED(n=len(settled), why=ended(next(iter(settled.values()))))
            if settled
            else "",
            words.CONVERT_UNDO_LEFT(n=len(problems), why=ended(problems[0])) if problems else "",
            words.CONVERT_UNDO_REST(n=rest) if rest and not lost else "",
            words.CONVERT_UNDO_LOST(why=ended(lost)) if lost else "",
            words.CONVERT_UNDO_STAYS(n=len(stay), names=_some_names(stay)) if stay else "",
            words.CONVERT_UNDO_MISSED(n=missed) if missed else "",
            playlists := playlists_left_words([result]),
        )
        actions = [(words.CONVERT_SEE_ACTIVITY(), self.activity_requested.emit)]
        self.say(
            " ".join(part for part in parts if part),
            "danger"
            if problems or lost
            else "neutral"
            if (
                playlists or stay or missed or rest or settled or already or result.get("cancelled")
            )
            else "ok",
            actions if problems or lost or stay or missed else (),
        )
        self.focus_result()
        if undone or lost or settled or already:
            self.wrote.emit()

    # -- calls and runs ----------------------------------------------------------------------

    def _followed(
        self,
        phase: str,
        action: Callable[[ToolService, Progress], Document],
        doing: str = "",
        *,
        writes: bool = False,
    ) -> None:
        """One call off the window's thread. ``doing``: what the person waits for, in words."""

        service, factory = self._service, self._factory

        def work(progress: Progress) -> tuple[ToolService, Document]:
            active = service or factory()
            return active, action(active, progress)

        def start() -> None:
            self._work.start(phase, work)

        self._doing, self._doing_writes = doing, writes
        if doing:
            self._step_started = None
            self.run_line.progress_bar.setRange(0, 0)
            self.run_line.progress_label.setText(words.CONVERT_LOOKING() if phase == "plan" else "")
        if self._work.busy and self._work.phase in _QUIET:
            # What a person asks for goes before the next look at the run.
            self._work.replace_when_idle(start)
        else:
            start()

    @Slot(str, int, int, str)
    def _step_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if phase not in {"plan", "undo"} or not total:
            return
        self.run_line.progress_bar.setRange(0, total)
        self.run_line.progress_bar.setValue(done)
        now = monotonic()
        if done == 0:
            self._step_started = now
        eta = None
        if self._step_started is not None and 0 < done < total:
            eta = (now - self._step_started) * (total - done) / done
        line = run_line(done, total, unit="files", eta_seconds=eta)
        self.run_line.progress_label.setText(f"{line} · {text}" if done < total and text else line)

    @Slot(str, object)
    def _finished(self, phase: str, outcome: tuple[ToolService, Document]) -> None:
        if self._closed:
            return
        self._service, result = outcome
        gone = "lost" in result and isinstance(self._service, ToolServerService)
        if gone or (result.get("run") or result).get(FROM_DATABASE):
            # Its server is gone: the next call looks for the one that writes now.
            self._service = None
        if phase == "last":
            self._tell_last(result)
        elif phase == "earlier":
            self._take_up(result)
        elif phase == "plan":
            self._planned(result)
        elif phase == "undo":
            self._undone(result)
        elif "lost" in result:
            self._lost(ended(notice(result["lost"])))
        else:
            self._follow(result)
        self._update()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        if isinstance(self._service, ToolServerService):
            # The next call looks for the server again: it can have been started again since.
            self._service = None
        if phase in _QUIET:
            # One missed look at a run that goes on is not its end.
            return
        text = ended(notice(message))
        if phase == "plan":
            self.say(words.CONVERT_PLAN_FAILED(why=text), "danger")
        elif phase == "convert":
            # Refused before it began: the plan stands.
            self._plan_result, self._rows = self._starting
            self._converted = False
            self._show_rows()
            self.say(f"{words.CONVERT_RESULT_NONE()} {text}", "danger")
        else:
            self.say(text, "danger")
        self.focus_result()
        self._update()

    def _lost(self, why: str) -> None:
        self._rows = with_results(self._rows, (), others="unsure")
        self._show_rows()
        self.say(
            words.CONVERT_MAYBE(why=why),
            "danger",
            [(words.CONVERT_SEE_ACTIVITY(), self.activity_requested.emit)],
        )
        self.focus_result()
        self.wrote.emit()

    def _change_run(self, phase: str, action: Callable[[ToolService, str], Document]) -> None:
        run_id, confirmation = self._run.get("run_id"), self._confirmation
        if isinstance(run_id, str):
            self._followed(
                phase,
                lambda service, _progress: self._stands(
                    service, action(service, run_id), confirmation
                ),
            )

    def _poll(self) -> None:
        if not self._work.busy:
            self._change_run("poll", look_at_run)

    def _pause(self) -> None:
        self._change_run("run", lambda service, run_id: stop_run(service, run_id, "pause"))

    def _continue(self) -> None:
        if self.write_refused(
            _ACTION, self._continue, self.continue_button.text(), lambda: self._run.get("run_id")
        ):
            return
        self._change_run("run", lambda service, run_id: continue_run(_writable(service), run_id))

    def _cancel(self) -> None:
        if self._asked():
            # The plan or the Undo, between two files; what is undone stays undone.
            self._step.cancel()
            self._update()
            return
        # 0.8.61: Cancel asks first, then discards the run's progress (converted files stay,
        # with their Undo).
        if confirm_run_cancel(
            self, words.AUDIO_CONVERT_CONVERTING(), self._run, unit="files", writes_files=True
        ):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._change_run("run", lambda service, run_id: stop_run(service, run_id, "cancel"))

    # -- what can be done now ----------------------------------------------------------------

    def _asked(self) -> bool:
        """A step the person waits for runs: a plan, the start of a conversion or an Undo."""

        return self._work.busy and self._work.phase in {"plan", "convert", "undo", "earlier"}

    def _runs_now(self) -> bool:
        return self._asked() or self._run.get("status") in _ACTIVE

    def _writes_now(self) -> bool:
        busy = self._work.busy and self._work.phase in {"convert", "undo"}
        return busy or self._run.get("status") in _ACTIVE

    def _paused(self) -> bool:
        return self._run.get("status") in _RESUMABLE

    def refresh_write_access(self) -> None:
        before = self.notice.isHidden()
        super().refresh_write_access()
        if before != self.notice.isHidden():
            self._update()

    def _update(self, *_args: object) -> None:
        if self._closed:
            return
        running, paused, asking = self._run.get("status") in _ACTIVE, self._paused(), self._asked()
        self._show_run_line(running=running, paused=paused, asking=asking)
        self._show_result_panes(planning=asking and self._work.phase == "plan")
        self.recipe.setEnabled(not (running or paused or asking))
        self._show_summary(busy=running or asking)
        self._show_bar(running=running, paused=paused, asking=asking)
        if not self.notice.isHidden():
            self.plan_button.setEnabled(False)
            self.write_button.setEnabled(False)
            self.undo_button.setEnabled(False)
            self.continue_button.setEnabled(False)
        self._show_steps(running=running, paused=paused, asking=asking)
        self.job.update(self._run)
        self.job.say_why_off(self.undo_button)
        self.fit_body.start()

    def _show_run_line(self, *, running: bool, paused: bool, asking: bool) -> None:
        line = self.run_line
        step = asking and not running
        line.setVisible(step or running or paused)
        if step:
            phase = self._work.phase
            notes = {"plan": words.CONVERT_PLANNING_NOTE, "undo": words.CONVERT_UNDOING_NOTE}
            note = notes.get(phase)
            line.set_step(self._doing, note() if note else "", writes=self._doing_writes)
            for button in (self.pause_button, self.continue_button):
                button.hide()
                button.setEnabled(False)
            self.cancel_button.setVisible(phase in notes)
            self.cancel_button.setEnabled(phase in notes and not self._step.asked())
            return
        if not (running or paused):
            line.title_label.setText("")
            for button in (self.pause_button, self.continue_button, self.cancel_button):
                button.setEnabled(False)
            return
        state, progress = str(self._run["status"]), self._run.get("progress") or {}
        line.set_step(words.AUDIO_CONVERT_CONVERTING(), words.CONVERT_NOTE_RUNNING(), writes=True)
        percent = progress.get("percent")
        line.progress_bar.setRange(0, 0 if percent is None and running else 100)
        if percent is not None:
            line.progress_bar.setValue(round(float(percent)))
        line.progress_label.setText(self._progress_text(state, progress))
        controls = self._run.get("controls") or {}
        stopping = progress.get("stop_requested") or self._run.get("control")
        busy = self._work.busy and self._work.phase == "run"
        self.pause_button.setVisible(running)
        self.continue_button.setVisible(paused)
        self.cancel_button.show()
        self.pause_button.setEnabled(
            running and not busy and not stopping and bool(controls.get("pause", True))
        )
        self.continue_button.setEnabled(paused and not busy and bool(controls.get("resume", True)))
        self.cancel_button.setEnabled(
            not busy and stopping != "cancel" and bool(controls.get("cancel", True))
        )

    def _progress_text(self, state: str, progress: Document) -> str:
        done, total = progress.get("done"), progress.get("total")
        if state in _RESUMABLE and self._run.get("files") is not None:
            # The last count can be from before the program ended.
            states = self._states()
            total = len(self._rows) - states["left"]
            done = total - states["waiting"] - states["half"]
        line = run_line(
            done,
            total,
            unit="files",
            eta_seconds=progress.get("eta_seconds"),
            running=state == "running",
        )
        stopping = progress.get("stop_requested")
        if stopping == "cancel" or state == "cancelling":
            text = words.AUDIO_LEVEL_CANCELLING()
        elif stopping or state == "pausing":
            text = words.AUDIO_LEVEL_PAUSING()
        elif state in _RESUMABLE:
            error = str((self._run.get("error") or {}).get("message") or "")
            stopped = (
                words.AUDIO_LEVEL_PAUSED if state == "paused" else (words.AUDIO_LEVEL_INTERRUPTED)
            )
            text = " · ".join(part for part in (notice(error) or stopped(), line) if part)
        elif state == "queued":
            text = words.AUDIO_LEVEL_QUEUED()
        else:
            text = line
        if isinstance(self._service, ToolServerService) and state in _ACTIVE:
            return " · ".join(part for part in (words.HOME_RUNNING_SERVER(), text) if part)
        return text

    def _show_summary(self, *, busy: bool) -> None:
        """What the plan found, or what comes next, beside Plan."""

        plan, rest = self._plan_result, self._others() if self._converted else None
        button = words.CONVERT_PLAN()
        if rest is not None:
            count = len(rest["scope"]["paths"])
            states = self._states()
            whole = states["done"] == len(self._rows) - states["left"] - states["undone"] > 0
            headline = words.CONVERT_REST_LEFT(n=count)
            note = (words.CONVERT_REST_NOTE if whole else words.CONVERT_REST_STOPPED)()
            button = words.CONVERT_PLAN_REST(n=count)
        elif plan and not self._converted:
            headline, note = self._plan_words(plan)
            button = words.CONVERT_PLAN_AGAIN()
        elif self._converted and self._rows:
            headline, note = words.CONVERT_LAST_RESULTS(), ""
        else:
            headline, note = words.CONVERT_NOT_PLANNED(), words.CONVERT_PLANNED_NOTE()
        why = self._why_no_plan()
        self.summary.headline_label.setText(headline)
        self.summary.note_label.setText(why or note)
        stale = self._stale and not (self._converted or why)
        self.summary.set_stale(words.CONVERT_STALE() if stale else "")
        self.plan_button.setText(button)
        self.plan_button.setAccessibleName(button)
        self.plan_button.setAccessibleDescription(why)
        self.plan_button.setEnabled(not busy and not why)
        # While something runs or waits, its own line and the list say everything.
        self.summary.setVisible(not (busy or self._paused()))

    def _states(self) -> Counter[str]:
        """How many files are in each state."""

        return Counter([row.state for row in self._rows])

    def _plan_words(self, plan: Document) -> tuple[str, str]:
        ready = self._states()["ready"]
        have = int(plan.get("same_extension_count") or 0)
        pilot = plan.get("pilot")
        if pilot:
            total = len(self._rows) + len(pilot.get("remaining_paths") or ())
            headline = words.CONVERT_FIRST_OF(count=len(self._rows), n=total)
            have = int(pilot.get("unchanged_count") or 0)
        elif not self._rows:
            headline = words.CONVERT_NOTHING_HERE()
        else:
            headline = words.CONVERT_CAN_CONVERT(count=ready, n=len(self._rows))
        size = sum(row.size or 0 for row in self._rows if row.state == "ready")
        parts = (
            words.CONVERT_WAITING_FOR_PLAN(n=len(self._later)) if self._later and not pilot else "",
            words.CONVERT_SIZE_NOW(size=format_bytes(size)) if size else "",
            words.CONVERT_LOSSY_AGAIN()
            if not self._stale
            and any(row.state == "ready" and row.loss == "lossy_again" for row in self._rows)
            else "",
            words.CONVERT_HAVE_FORMAT(n=have) if have else "",
            words.CONVERT_ALREADY_COUNT(n=plan["already_count"], format=format_name(plan["target"]))
            if plan.get("already_count")
            else "",
            words.CONVERT_PLANNED_WHEN(when=ago(self._planned_at)) if self._planned_at else "",
        )
        return headline, " · ".join(part for part in parts if part)

    def _show_bar(self, *, running: bool, paused: bool, asking: bool) -> None:
        plan = self._plan_result
        states = self._states()
        ready = 0 if self._converted else states["ready"]
        can = bool(run_capacity.token(plan)) and ready > 0 and not self._stale
        if running or asking:
            selection = self.run_line.title_label.text()
            text = words.CONVERT_RUNNING_FIRST() if running else ""
        elif paused:
            selection = words.TOOL_PAGE_FACT_PAUSED()
            text = words.CONVERT_PAUSED_FIRST()
        elif self._converted and self._rows:
            selection = words.CONVERT_PLAN_MORE()
            text = ""
        elif self._stale:
            selection = words.CONVERT_NONE_TO_DO()
            text = words.CONVERT_STALE()
        elif plan and self._rows:
            selection = words.CONVERT_TO_DO(n=ready) if can else words.CONVERT_NONE_TO_DO()
            left = states["left"]
            follow = len(plan.get("playlist_edits") or ())
            text = " · ".join(
                part
                for part in (
                    words.CONVERT_LEFT_COUNT(n=left) if left else "",
                    words.CONVERT_PLAYLISTS(n=follow) if follow else "",
                )
                if part
            )
        else:
            selection = words.CONVERT_NONE_TO_DO()
            text = words.CONVERT_PLAN_FIRST()
        self.repair_button.setVisible(
            not (asking or running or paused) and any(row.damaged for row in self._rows)
        )
        self.write_button.setVisible(can or running or paused)
        set_kind(self.plan_button, "quiet" if can else "primary")
        if not (can or running or paused or asking):
            text = self._why_no_plan() or (text if plan else "")
        self.bar.set_selection(selection)
        self.bar.set_apply(
            words.CONVERT_APPLY(n=ready) if can else words.CONVERT_APPLY_NONE(),
            text,
            enabled=can and not (running or paused or asking),
        )
        undo = len(self._receipts())
        self.bar.done.setVisible(undo > 0 and not running)
        self.undo_button.setText(words.CONVERT_UNDO_ALL(n=undo))
        self.undo_button.setEnabled(undo > 0 and not (running or asking))

    def _show_steps(self, *, running: bool, paused: bool, asking: bool) -> None:
        """Where the person is, with a short fact below each step."""

        planning = asking and self._work.phase == "plan"
        converting = running or paused or (asking and self._work.phase == "convert")
        count = self.recipe.count()
        ready = self._states()["ready"]
        done = self._states()["done"]
        planned = bool(self._plan_result) and not self._converted
        if self._stale and planned:
            checked = words.TOOL_PAGE_FACT_STALE()
        elif planned and self._planned_at is not None:
            checked = words.TOOL_PAGE_FACT_CHECKED(when=ago(self._planned_at))
        else:
            checked = ""
        state = words.TOOL_PAGE_FACT_PAUSED() if paused else words.TOOL_PAGE_FACT_WRITING()
        missed = self._converted and any(
            self._states()[name] for name in ("same", "half", "unsure")
        )
        facts = {
            PAGE_SCOPE: words.CONVERT_FACT_FILES(n=count) if count is not None else "",
            PAGE_CHECK: words.TOOL_PAGE_FACT_PLANNING() if planning else checked,
            PAGE_REVIEW: words.CONVERT_FACT_FILES(n=ready) if planned else "",
            PAGE_APPLY: state
            if converting
            else words.TOOL_PAGE_FACT_UNFINISHED()
            if missed
            else "",
            PAGE_DONE: words.TOOL_PAGE_FACT_DONE(n=done) if done and not converting else "",
        }
        self.steps.set_facts({step: fact for step, fact in facts.items() if fact})
        if converting:
            current = PAGE_APPLY
        elif planning:
            current = PAGE_CHECK
        elif self._converted:
            current = PAGE_DONE
        else:
            current = PAGE_REVIEW if planned and not self._stale else PAGE_SCOPE
        # A file that the plan had to leave out is not all right: neither step may look done.
        left = self._left_out if self._converted else self._states()["left"]
        self.steps.set_current(
            current, stopped=paused, partial=(PAGE_CHECK, PAGE_REVIEW) if left else ()
        )

    # -- the files ---------------------------------------------------------------------------

    def _show_rows(self) -> None:
        """The files of the chosen chip, and the number behind each chip."""

        found = self._states()
        counts = {value: sum(found[state] for state in states) for value, states in _STATES.items()}
        self.chips.set_counts({"all": len(self._rows), **counts})
        for value, button in self.chips.buttons.items():
            button.setVisible(value == "all" or counts[value] > 0)
        chosen = self.chips.value()
        if chosen != "all" and not counts[chosen]:
            self.chips.buttons["all"].setChecked(True)
            chosen = "all"
        shown = [row for row in self._rows if chosen == "all" or row.state in _STATES[chosen]]
        self.files.show_rows(shown, results=self._converted)
        self._show_result_panes(planning=False)
        self._show_file()

    def _show_result_panes(self, *, planning: bool) -> None:
        # Keep the old plan for Cancel, without showing its rows as new results.
        some = bool(self._rows) and not planning
        self.empty.setVisible(not some and not planning)
        self.files.setVisible(some)
        self.details.setVisible(some)
        self.filters.setVisible(some)

    def _show_file(self, *_args: object) -> None:
        row = self.files.selected()
        actions: tuple[InspectorAction, ...] = ()
        if row is not None and row.operation:
            free = not self._runs_now()
            tip = words.CONVERT_UNDO_ONE_TIP() if free else words.AUDIO_RUN_WAIT()
            actions = (InspectorAction(words.CONVERT_UNDO_ONE(), self._undo_one, tip, free),)
        self.details.show_why(
            None if row is None else why(row), actions, writes=not self._converted
        )

    def shutdown(self) -> None:
        self._closed = True
        self._step.cancel()
        self._count_stop.cancel()
        self.job.update({})
        self._timer.stop()
        for runner in (self._work, self._counter):
            runner.close()


def _sizes(rows: Sequence[FileRow]) -> str:
    before = after = 0
    for row in rows:
        if row.state == "done":
            if row.size is None or row.new_size is None:
                return ""
            before += row.size
            after += row.new_size

    def amount(size: int) -> str:
        if 1_000_000 <= size < 1_000_000_000:
            return f"{display_number(size / 1_000_000, decimals=1)} MB"
        return format_bytes(size)

    if not any(row.replaces for row in rows if row.state == "done"):
        return words.CONVERT_ADDED(size=amount(after))
    return words.CONVERT_SIZES(before=amount(before), after=amount(after))


def _lost_quality(rows: Sequence[FileRow]) -> list[str]:
    """What the new files lack for good, most clearly when they take the originals' places."""

    found = Counter(row.loss for row in rows if row.loss)
    kinds = {
        "lossy": words.CONVERT_CONFIRM_LOSS,
        "lossy_again": words.CONVERT_CONFIRM_LOSSY,
        "reduced": words.CONVERT_CONFIRM_REDUCED,
    }
    lines = [text(n=found[loss]) for loss, text in kinds.items() if found[loss]]
    if leaving := sum(bool(row.loss) and row.replaces for row in rows):
        lines.append(words.CONVERT_CONFIRM_LEAVES(n=leaving))
    return lines


def _named_in(rows: Sequence[FileRow]) -> list[str]:
    """The cue and checksum files that go on naming the originals, which leave their places."""

    found = {
        (PurePath(row.source).parent, name): name
        for row in rows
        for name in (row.item or {}).get("named_in") or ()
    }
    if not found:
        return []
    return [words.CONVERT_CONFIRM_NAMED(n=len(found), names=_some_names(list(found.values())))]


def _some_names(found: Sequence[str]) -> str:
    names, more = ", ".join(found[:_NAMED]), len(found) - _NAMED
    return words.CONVERT_AND_MORE(names=names, n=more) if more > 0 else names


def _undo_files(
    service: ToolService, asked: Sequence[tuple[str, str]], step: StepStop, progress: Progress
) -> Document:
    """Undo one conversion after the other. ``results`` holds, by receipt, "" or why it could not
    be undone; ``lost`` says why nobody knows what became of the rest. ``playlists_left`` are the
    playlists that stay as they are, because something else saved them since. ``stay``: the new
    files that got another name since and stay. ``missed``: how many nobody found."""

    _writable(service)
    results: dict[str, str] = {}
    playlists: list[Document] = []
    stay: list[str] = []
    document: Document = {
        "results": results,
        "settled": {},
        "already": [],
        "asked": len(asked),
        PLAYLISTS_LEFT: playlists,
        "stay": stay,
        "missed": 0,
    }
    for done, (source, operation) in enumerate(asked):
        if step.asked():
            document["cancelled"] = True
            break
        progress(done, len(asked), short_name(source))
        if step.asked():
            document["cancelled"] = True
            break
        try:
            answer = service.invoke(_UNDO, {"operation_id": operation})
        except UNANSWERED as error:
            document["lost"] = str(error)
            break
        except SQLAlchemyError:
            # The database broke off somewhere in this Undo. It would refuse the others as well.
            document["lost"] = words.CONVERT_UNDO_DATABASE()
            break
        except (DesktopServerUnavailable, OSError, ValueError) as error:
            results[operation] = str(error) or type(error).__name__
            if isinstance(error, DesktopServerUnavailable) and not isinstance(
                error, DesktopServerRefused
            ):
                # Another program writes now: it would refuse every other file as well.
                break
            continue
        if answer.get("state") == "FAILED":
            document["settled"][operation] = notice(str(answer.get("message") or ""))
            results[operation] = ""
            continue
        undone = answer.get("state") == "UNDONE"
        if undone and answer.get("already_undone"):
            document["already"].append(operation)
        playlists.extend(answer.get(PLAYLISTS_LEFT) or ())
        if answer.get("new_file"):
            stay.append(short_name(str(answer["new_file"])))
        elif answer.get("new_file_missed"):
            document["missed"] += 1
        results[operation] = "" if undone else notice(str(answer.get("message") or "")) or "?"
    return document


__all__ = ["FormatConversionPage"]
