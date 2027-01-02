"""The measuring workbench (0.9.10): settings on the left, readings on the right.

Audio leveling, BPM and key, and Mood measure songs, show what they read and write some of it.
``MeasuringPage`` does everything they share: it counts the tracks, runs the measurement (Pause,
Continue, Cancel), lists the readings, keeps the ticks, plans the write, asks once, writes and
undoes. A tool is a subclass that says what is its own::

    class LoudnessPage(MeasuringPage):
        key = "audio_leveling"                          # its job and its remembered table
        measure_operation = "library.leveling.measure"
        write_operation = "library.leveling.execute"

        def columns(self) -> Sequence[MeasureColumn]: ...      # the table
        def chips(self) -> Sequence[CountChip]: ...            # the first lists what can change
        def build_settings(self, column: QVBoxLayout) -> None: ...  # below Which tracks

        # These run beside the window's thread and touch no widget:
        def count(self, service, request) -> MeasureCount: ...
        def read_rows(self, service, run_id, options, group, offset) -> MeasureRows: ...
        def plan(self, service, run_id, options, rows, steps) -> MeasurePlan: ...
        def written(self, run) -> MeasureWritten: ...

        def why(self, row) -> Why: ...                         # the pane of the selected track

Everything else has a default that a tool may replace: ``request`` (what to measure),
``view_options`` (choices that only change what the readings mean: call ``readings_changed``
after one), ``proposal`` (when a tick is only for the change it was given for), ``how_far`` (what
could not be measured), ``row_actions``, ``undo_changes``, the words, ``set_results`` (another
view of the readings, such as a map) and ``set_inspector`` with ``show_row`` (another pane).

Every write of the page keeps its Undo until the window closes: after another Apply, and after
other readings were opened. A tool whose Undo is not one operation ID for each track asks for it
with ``ask_undo``.

The window opens the page with ``wiring.show_tool_form(page)`` and then ``open_selection`` or
``open_run``.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path, PureWindowsPath
from threading import Event
from time import monotonic
from typing import Any, Final, Literal, cast

from PySide6.QtCore import QEvent, QTimer, Signal, Slot
from PySide6.QtGui import QHideEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import QBoxLayout, QCheckBox, QFrame, QLabel, QPushButton, QVBoxLayout
from PySide6.QtWidgets import QWidget as Widget

from beatneat.application.external_edits import ExternalEdit
from beatneat.application.format_conversion_transactions import UNDOABLE
from beatneat.audio.quality_analysis import MEASUREMENT_DECODER_UNAVAILABLE
from beatneat.automation.desktop_server import DesktopRunUnconfirmed, DesktopServerDisconnected
from beatneat.automation.measured_writes import (
    FileWrite,
    is_in_doubt,
    is_over,
    is_undone,
    writing_run,
    written_files,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.messages import Message, current_catalog, using_catalog
from beatneat.ui import review_messages as labels
from beatneat.ui.audio_progress import run_line
from beatneat.ui.closing import window_closing
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.measuring_parts import (
    MeasureColumn,
    MeasureRow,
    MeasureScope,
    MeasureTable,
    scope_words,
)
from beatneat.ui.named_files import folder_is_gone
from beatneat.ui.page_parts import show_with_page
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_chips import CountChip, CountChips
from beatneat.ui.tool_header import MEASUREMENT_TOUCHES
from beatneat.ui.tool_inspector import InspectorAction, WhyInspector
from beatneat.ui.tool_left_open import CHANGED, UNREACHABLE, UNREADABLE, LeftOpen
from beatneat.ui.tool_model import Why
from beatneat.ui.tool_server_service import (
    FROM_DATABASE,
    ToolServerService,
    ToolService,
    continue_run,
    look_at_run,
    start_run,
    stop_run,
)
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import Tone, ago
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.window_jobs import JobControls
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write
from beatneat.ui.write_results import IN_DOUBT, conversion_ends

type Document = dict[str, Any]
type Stage = Literal[
    "setup", "measuring", "paused", "review", "planning", "writing", "write_paused", "undoing"
]

_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
_POLL_MS: Final = 500
# When the other side did not answer: ask again, but not twice a second.
_RETRY_MS: Final = 5_000
# These errors mean that nobody answered: what was asked may have been done all the same.
_NO_ANSWER: Final = (OSError, DesktopServerDisconnected, DesktopRunUnconfirmed)
# After such an error the write may begin a moment later: look for its run a few times.
_LOOKS: Final = 3
# Why a track was left out before measuring: its file format.
OTHER_KIND: Final = "other_kind"
_LOOK_SECONDS = 1.0
# How many readings are listed while the measurement still runs. The rest come at its end.
LIVE_ROWS: Final = 500
_EVERY: Final = ""
# How many of the files that an Undo left are named in the card.
_NAMED: Final = 5


@dataclass(frozen=True, slots=True)
class MeasureWords:
    """What the page calls its first step, for a tool that checks songs instead of measuring
    them. The fields of each message stay those of the default."""

    start: Message = labels.TOOL_MEASURE_START
    again: Message = labels.TOOL_MEASURE_AGAIN
    tip: Message = labels.TOOL_MEASURE_TIP
    not_yet: Message = labels.TOOL_MEASURE_NOT_MEASURED
    note: Message = labels.TOOL_MEASURE_NOTE
    first: Message = labels.TOOL_MEASURE_FIRST
    latest: Message = labels.TOOL_MEASURE_LATEST
    latest_tip: Message = labels.TOOL_MEASURE_LATEST_TIP
    no_latest: Message = labels.TOOL_MEASURE_NO_LATEST
    listing: Message = labels.TOOL_MEASURE_LISTING
    waiting: Message = labels.TOOL_MEASURE_WAITING
    paused: Message = labels.TOOL_MEASURE_PAUSED
    cancelled: Message = labels.TOOL_MEASURE_CANCELLED
    when: Message = labels.TOOL_MEASURE_ON
    other_tracks: Message = labels.TOOL_MEASURE_OTHER_TRACKS
    nothing_read: Message = labels.TOOL_MEASURE_NOTHING_READ
    nothing_there: Message = labels.TOOL_MEASURE_NOTHING_THERE
    which: Message = labels.TOOL_MEASURE_WHICH
    newer: Message = labels.TOOL_MEASURE_NEWER
    readings: Message = labels.TOOL_MEASURE_READINGS
    not_listed: Message = labels.TOOL_MEASURE_NOT_LISTED
    undoing: Message = labels.TOOL_MEASURE_UNDOING


@dataclass(frozen=True, slots=True)
class MeasureCount:
    """What the chosen scope holds: how many tracks a measurement would read, in words, and why
    it can't start (``problem``), with the ``setting`` that would let it. ``away`` and ``gone`` are
    the others of the scope: those that the last scan could not reach, and those that somebody
    deleted or moved."""

    tracks: int
    text: str
    note: str = ""
    problem: str = ""
    away: int = 0
    gone: int = 0
    setting: str = ""
    albums: tuple[str, ...] = ()

    @property
    def beside(self) -> str:
        """What stands beside ``text``: the tracks out of reach first."""

        away = labels.TOOL_PAGE_UNREAD_UNREACHABLE(n=self.away) if self.away else ""
        said = (away, self.problem or self.note, gone_words(self.gone))
        return " · ".join(part for part in said if part)


@dataclass(frozen=True, slots=True)
class MeasureRows:
    """One page of readings. ``total`` counts the asked group, ``counts`` every chip. ``extra``
    is for the tool (``show_extra``): what a chart draws."""

    rows: Sequence[MeasureRow]
    total: int
    counts: Mapping[str, int] = field(default_factory=dict)
    extra: Any = None


@dataclass(frozen=True, slots=True)
class MeasureReached:
    """How far a measurement got in the tracks it was asked for: ``read`` were measured, ``left``
    names what was not (and what this tool can't put right). Without a ``total`` the page knows
    only what it read, so it never says that nothing was found."""

    read: int
    left: LeftOpen = field(default_factory=LeftOpen)
    total: int | None = None

    @property
    def whole(self) -> bool:
        """Every track of the scope got an answer, and none is left wrong."""

        return self.total is not None and not self.left


@dataclass(frozen=True, slots=True)
class MeasurePlan:
    """What Apply would write: the arguments of ``write_operation`` and the one question.
    ``left_out`` says which tracks changed since they were listed, and why. A plan without a
    question writes nothing and says so (``nothing``)."""

    arguments: Mapping[str, Any] = field(default_factory=dict)
    question: WriteConfirmationSpec | None = None
    left_out: Mapping[str, str] = field(default_factory=dict)
    nothing: str = ""


@dataclass(frozen=True, slots=True)
class MeasureWritten:
    """What a write did: its words, the Undo of each written track, and what it left out. The page
    itself names the tracks in doubt (``run_items``). ``no_undo``: written, too, and the question
    said that nothing takes these back."""

    text: str
    changes: Mapping[str, str] = field(default_factory=dict)
    left_out: Mapping[str, str] = field(default_factory=dict)
    tone: Tone = "ok"
    no_undo: frozenset[str] = frozenset()

    @property
    def files(self) -> frozenset[str]:
        """Every written track."""

        return self.no_undo | self.changes.keys()


@dataclass(frozen=True, slots=True)
class MeasureUndone:
    """What an Undo restored, and why it left the others as they are."""

    restored: tuple[str, ...]
    left_out: Mapping[str, str] = field(default_factory=dict)
    stopped: bool = False
    # Those of ``left_out`` that may be restored all the same: nobody answered.
    unsure: frozenset[str] = frozenset()
    # Those of ``left_out`` whose change or Undo stopped in the middle, as the journal says.
    in_doubt: frozenset[str] = frozenset()
    # Those of ``left_out`` with nothing left to undo: another program's file stays.
    over: frozenset[str] = frozenset()


class MeasureStoppedError(Exception):
    """The person cancelled while the change was planned."""


class MeasureSteps:
    """How a step beside the window's thread reports, and learns that Cancel was pressed."""

    def __init__(self, progress: Progress, stop: Event) -> None:
        self._progress, self._stop = progress, stop

    def report(self, done: int, total: int, text: str = "") -> None:
        self._progress(done, total, text)

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def check(self) -> None:
        """End the step here when the person cancelled it."""

        if self.stopped:
            raise MeasureStoppedError

    def follow_run(
        self, service: ToolService, operation: str, arguments: Mapping[str, Any]
    ) -> Document:
        """Run ``operation`` as a job with progress and return its result. For a plan that reads
        every file: as one request it would outlast the other side's patience."""

        run = submit_run(service, operation, arguments)
        while run.get("status") in _ACTIVE:
            if self.stopped:
                stop_run(service, run["run_id"], "cancel")
                raise MeasureStoppedError
            progress = run.get("progress") or {}
            self.report(int(progress.get("done") or 0), int(progress.get("total") or 0))
            self._stop.wait(_POLL_MS / 1000)
            run = look_at_run(service, run["run_id"])
        if run.get("status") != "completed":
            raise ValueError(_run_error(run) or labels.TOOL_MEASURE_PLAN_ENDED())
        return dict(run.get("result") or {})


def gone_words(gone: int) -> str:
    """How many files somebody deleted or moved: only named, as nobody has to do anything."""

    return labels.TAGS_GONE(n=gone).rstrip(".") if gone else ""


def beside_the_tags() -> tuple[str, ...]:
    """What a write of measured tags leaves alone, for its question."""

    return (
        labels.TOOL_ADAPTER_AUDIO(),
        labels.AUDIO_TRIM_OTHER_TAGS(),
        labels.AUDIO_TRIM_COVERS(),
        labels.AUDIO_TRIM_NAMES(),
    )


def submit_run(
    service: ToolService, operation: str, arguments: Mapping[str, Any], *, replaces: str = ""
) -> Document:
    """Start a run in the background. ``replaces`` is the paused run it starts over."""

    if replaces:
        stop_run(service, replaces, "cancel")
    return start_run(service, operation, arguments)


def writer(service: ToolService) -> ToolService:
    """The service for a step that writes: this window's only while it may write."""

    if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
        raise ValueError(labels.TOOL_MEASURE_NEEDS_WRITER())
    return service


def _run_error(run: Mapping[str, Any]) -> str:
    message = str((run.get("error") or {}).get("message") or "")
    if message in {
        MEASUREMENT_DECODER_UNAVAILABLE,
        "Choose a working FFmpeg executable before measuring tempo and key.",
    } and (run.get("status") in _RESUMABLE or MeasuringPage._can_resume(run)):
        return labels.AUDIO_MEASURE_DECODER()
    if message == "Choose working FFmpeg and FFprobe executables in Settings.":
        return labels.AUDIO_LEVEL_DECODER()
    return message


def _receipt(write: FileWrite, told: str = "") -> Document:
    """What the journal knows of one file, as the result of a run would tell it. ``told``: what
    the run said of a file that the journal has no sentence for."""

    written, in_doubt = write.state == "written", write.state == "unfinished"
    message = write.message if in_doubt or write.state == "failed" else ""
    if in_doubt and not message:
        said = (told and f"{told.rstrip('. ')}.", labels.TOOL_MEASURE_UNCONFIRMED())
        message = " ".join(filter(None, said))
    elif not (written or message):
        undone = write.state == "undone"
        message = (
            labels.TOOL_MEASURE_UNDONE_SINCE if undone else labels.TOOL_MEASURE_NOT_CHANGED
        )()
    return {
        "path": write.path,
        "scope": write.path,
        "status": "written" if written else "blocked",
        "state": "COMMITTED" if written else "FAILED",
        "operation_id": (write.operation_id or None) if written or in_doubt else None,
        "message": message,
        "in_doubt": in_doubt,
    }


def _as_told(item: Document) -> Document:
    """A file of a run whose journal can't be read. One that broke off is still in doubt."""

    broke_off = item.get("recovery_required") or (
        "state" in item and conversion_ends([item]) == (IN_DOUBT,)
    )
    if not broke_off:
        return item
    scope = str(item.get("scope") or item.get("path"))
    return {
        **item,
        "scope": scope,
        "path": scope,
        "in_doubt": True,
        "operation_id": item.get("operation_id") if item.get("state") in UNDOABLE else None,
        "message": str(item.get("message") or "") or labels.TOOL_MEASURE_UNCONFIRMED(),
    }


def _is_written(item: Mapping[str, Any]) -> bool:
    return item.get("status") == "written" or item.get("state") == "COMMITTED"


def run_items(run: Mapping[str, Any], *, in_doubt: bool = False) -> list[Document]:
    """The files of a write's run whose end is known: written or left out. ``in_doubt``: the
    others, which stopped in the middle. They count as neither."""

    items = (run.get("result") or {}).get("items") or ()
    return [item for item in items if bool(item.get("in_doubt")) == in_doubt]


def undo_left_words(left: Mapping[str, str]) -> str:
    """How many files an Undo left as they are. Of several, the first five by name with the
    reason of each."""

    first = list(left.items())[:_NAMED]
    if len(left) == 1:
        return labels.TOOL_MEASURE_UNDO_LEFT(n=1, detail=first[0][1])
    names = " ".join(f"{PureWindowsPath(path).name}: {why}" for path, why in first)
    if more := len(left) - len(first):
        names = labels.CHANGE_MORE(names=names, n=more)
    return labels.TOOL_MEASURE_UNDO_LEFT(n=len(left), detail=names)


def _doubt_words(doubts: Mapping[str, str]) -> str:
    """How many tracks are in doubt, and the first by its name with the reason."""

    if not doubts:
        return ""
    path, why = next(iter(doubts.items()))
    return labels.TOOL_MEASURE_IN_DOUBT(n=len(doubts), file=PureWindowsPath(path).name, detail=why)


class _Group:
    """The readings of one chip, as far as they were read."""

    def __init__(self, most: int) -> None:
        self.rows: list[MeasureRow] = []
        self.keys: set[str] = set()
        # The keys of the rows that can be ticked, in the order of ``rows``.
        self.writable: list[str] = []
        self.changes = 0
        self.most = most
        self.total: int | None = None

    @property
    def wanted(self) -> bool:
        if len(self.rows) >= self.most:
            return False
        return self.total is None or len(self.rows) < self.total

    def add(self, rows: Sequence[MeasureRow]) -> list[MeasureRow]:
        """Keep those of ``rows`` that are not here yet, and return them."""

        new = list({row.key: row for row in rows if row.key not in self.keys}.values())
        self.rows.extend(new)
        self.keys.update(row.key for row in new)
        self.writable.extend(row.key for row in new if row.writes)
        self.changes += 1
        return new

    def show_changed(self, changed: Mapping[str, MeasureRow]) -> None:
        """These tracks have another reading. Each row keeps its place."""

        if self.keys.isdisjoint(changed):
            return
        self.rows = [changed.get(row.key, row) for row in self.rows]
        self.writable = [row.key for row in self.rows if row.writes]
        self.changes += 1


class MeasuringPage(ToolShell):
    """A tool that measures songs. See the module for what a tool fills in."""

    wrote = Signal()
    # The page went on to another ``Stage``.
    stage_changed = Signal(str)
    activity_requested = Signal()
    addons_requested = Signal()
    settings_requested = Signal(str)
    # Play this file with the app's player, from a second on, for so many seconds (0: all of it).
    play_requested = Signal(object, float, float)
    stop_requested = Signal()

    key = ""
    measure_operation = ""
    write_operation = ""
    undo_operation = "review.undo"
    # What a window that only reads is asked to do ("Switch to writing to measure songs?").
    measure_action = "measure songs"
    write_action = "write tags"
    undo_action = "undo this change"
    words = MeasureWords()
    # The listed changes start ticked. Never for a change that can't be undone.
    starts_ticked = False
    # Words for the reasons in ``reached`` that only this tool has.
    reason_words: Mapping[str, Message] = {OTHER_KIND: labels.TOOL_MEASURE_OTHER_KIND}
    # One measurement takes this many tracks at most (None: any number), one Apply this many.
    most_measured: int | None = None
    most_written: int | None = None
    # Offer to write the first few songs before the others, from this many ticks on (0: never).
    pilot_from = 1_000
    pilot_size = 50
    pilot_default = True
    # The readings of one request, and how many a chip lists before Read more results.
    page_rows = 250
    most_rows = 10_000
    # While it measures, a full list still asks for ``extra`` (a chart that goes on filling).
    live_extra = False

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        title: str,
        help_topic: str,
        description: str = "",
        confirm: Callable[[Widget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        staged: bool = False,
        parent: Widget | None = None,
    ) -> None:
        super().__init__(
            title,
            help_topic,
            parent=parent,
            description=description,
            touches=MEASUREMENT_TOUCHES,
            writing=lambda: self._closed is False and self._is_writing(),
            running=self.running_now,
        )
        self._title = title
        self._confirm = confirm
        self._service_factory = service_factory
        self._service: ToolService | None = None
        self._closed = False
        self._asking = False
        self._changing = False
        # The measurement, the request it was started with, and the write.
        self.run: Document = {}
        self._measured: Document = {}
        self.write_run: Document = {}
        self._counted: MeasureCount | None = None
        self._step_started: float | None = None
        self._counted_for: Document = {}
        self._problem = ""
        self._answers = True
        # The readings of each chip; a new generation drops what is still on its way.
        self._groups: dict[str, _Group] = {}
        self._generation = 0
        # The Undo of each track that this page wrote and that still stands (path: operation ID),
        # the newest last. Of a track that was written twice it is the last write.
        self.changes: dict[str, str] = {}
        # The same for the tracks in doubt: their change or its Undo stopped in the middle.
        self.doubts: dict[str, str] = {}
        # The written tracks that nothing takes back, as their question said.
        self._no_undo: frozenset[str] = frozenset()
        # Whether an Apply wrote some of the readings that are listed now.
        self._applied = False
        self._planned: tuple[MeasureRow, ...] = ()
        self._stop = Event()
        self._closing = Event()
        self._keep_selected = ""
        # The tracks under Which tracks when these readings were made or opened.
        self._scope_then: object = None
        # The change that each tick was given for (``proposal``), from before the list was read.
        self._agreed: dict[str, object] = {}
        # What the write was started with, and whether the person left while it was planned.
        self._sent: Document = {}
        self._plan_left = False
        self._list_failed = False
        self._beside = True
        # What the measurement that starts now reads. Until it started, the page keeps the old one.
        self._fresh: Document | None = None
        self._listed_before: frozenset[str] = frozenset()
        self._shown_step: tuple[int, bool, frozenset[int]] | None = None
        self._shown_stage: Stage | None = None
        # What the player plays for this page: the file and the second it started at.
        self._playing: tuple[str, float] | None = None
        # The measurement reads and keeps what it finds, so it needs writing as Apply does.
        self.check_writes = True

        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.progress.connect(self._show_progress)
        self._runner.busy_changed.connect(lambda _busy: self._update())
        self._reader = TaskRunner(self, asked=False)
        self._reader.succeeded.connect(self._rows_read)
        self._reader.failed.connect(self._rows_failed)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.setInterval(350)
        self._count_timer.timeout.connect(self._count_now)
        self._reread_timer = QTimer(self)
        self._reread_timer.setSingleShot(True)
        self._reread_timer.setInterval(150)
        self._reread_timer.timeout.connect(self._reread)

        self._build_factory = session_factory
        if not staged:
            for _ in self.build_steps():
                pass

    def build_steps(self) -> Iterator[None]:
        """Build a hidden workbench in pieces before publishing it to the user."""
        yield from self._build_body(self._build_factory)
        self.job = OperationRunJob(
            self.key,
            self._title,
            pause=self.run_line.pause_button,
            continue_=self.run_line.continue_button,
            cancel=self.run_line.cancel_button,
            send_cancel=self._send_cancel,
        )
        self.on_write(
            self.summary.check_button, self.measure_action, self.measure, self._measure_targets
        )
        self.on_write(self.bar.apply_button, self.write_action, self.apply, self._apply_targets)
        self.on_write(
            self.bar.undo_button, self.undo_action, self.undo, lambda: tuple(self._undoable())
        )
        self.run_line.continue_button.clicked.connect(self._continue_clicked)
        self.run_line.pause_button.clicked.connect(self.pause)
        self.run_line.cancel_button.clicked.connect(self.cancel)
        self.summary.load_more_button.clicked.connect(self._read_more)
        self.summary.settings_button.clicked.connect(
            lambda: self.settings_requested.emit(self._setting())
        )
        self.bar.all_button.clicked.connect(self._tick_all)
        yield
        self._arrange_workbench()
        self._update()

    # What a tool fills in -------------------------------------------------------------------

    def columns(self) -> Sequence[MeasureColumn]:
        raise NotImplementedError

    def chips(self) -> Sequence[CountChip]:
        """The groups of the readings. The first one lists what Apply can write."""

        raise NotImplementedError

    def build_settings(self, column: QVBoxLayout) -> None:
        """The tool's own choices, below Which tracks."""

    def count(self, service: ToolService, request: Document) -> MeasureCount:
        raise NotImplementedError

    def read_rows(
        self, service: ToolService, run_id: str, options: Document, group: str, offset: int
    ) -> MeasureRows:
        """The readings of ``group`` from ``offset`` on, ``page_rows`` at most. The group "" is
        every reading in the order it was read; a running measurement asks for it."""

        raise NotImplementedError

    def plan(
        self,
        service: ToolService,
        run_id: str,
        options: Document,
        rows: Sequence[MeasureRow],
        steps: MeasureSteps,
    ) -> MeasurePlan:
        """Plan the write of exactly these rows, and compare it with what they showed: a track
        whose change is no longer the listed one is left out with its reason."""

        raise NotImplementedError

    def written(self, run: Document) -> MeasureWritten:
        """What the ended write did, from its run (also when it was cancelled part of the way)."""

        raise NotImplementedError

    def why(self, row: MeasureRow) -> Why:
        raise NotImplementedError

    def proposal(self, _row: MeasureRow) -> object:
        """The change that a tick on this row agrees to. When another choice proposes something
        else for the track, its tick goes. None: a tick is for the track, whatever is chosen."""

        return None

    def starts_row_ticked(self, _row: MeasureRow) -> bool:
        """Whether this change starts ticked while ``starts_ticked`` is on: never one without an
        Undo."""

        return True

    def reached(self) -> MeasureReached:
        """How much of the chosen scope has an answer: ``how_far``, and the tracks that the last
        scan could not reach. A measurement from an earlier version did not count these, so it
        does not know its whole scope."""

        found, away = self.how_far(), self.out_of_reach()
        if not away:
            return found if away is not None else replace(found, total=None)
        return MeasureReached(
            found.read,
            found.left.plus(LeftOpen(away, unread_reasons={UNREACHABLE: away})),
            None if found.total is None else found.total + away,
        )

    def out_of_reach(self) -> int | None:
        """The tracks of the scope that the last scan could not reach. No measurement opens them,
        so ``how_far`` knows nothing of them. None: they were not counted."""

        away = (self.run.get("result") or {}).get("out_of_reach_count")
        return None if away is None else int(away)

    def how_far(self) -> MeasureReached:
        """How many of the tracks that it took the measurement read, from what the run counted."""

        found = self.run.get("result") or {}
        total, possible = found.get("total"), found.get("potential_count")
        if total is None or possible is None:
            counts = [self.group_chips.count(chip.value) for chip in self.group_chips.chips]
            if any(count is not None for count in counts):
                return MeasureReached(sum(count or 0 for count in counts))
            return MeasureReached(int((self.run.get("progress") or {}).get("done") or 0))
        reasons = {
            reason: int(found.get(name) or 0)
            for reason, name in (
                (UNREADABLE, "unreadable_count"),
                (CHANGED, "source_changed_count"),
                (UNREACHABLE, "unavailable_count"),
            )
        }
        read = int(found.get("measured") or 0)
        if "unreadable_count" in found:
            read = int(found.get("completed_count") or 0) - sum(reasons.values())
        reasons[OTHER_KIND] = max(0, int(total) - int(possible))
        unread = max(0, int(total) - read)
        return MeasureReached(read, LeftOpen(unread, unread_reasons=reasons), int(total))

    def row_actions(self, row: MeasureRow) -> Sequence[InspectorAction]:
        """Buttons under the selected track, such as Play."""

        return ()

    def request(self) -> Document:
        """What to measure: the arguments of ``measure_operation``. ``ValueError`` says what is
        missing."""

        return {"scope": self.tracks.scope()}

    def request_scope(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        """The scope inside such arguments."""

        return cast("Mapping[str, Any]", request.get("scope") or {})

    def view_options(self) -> Document:
        """Choices that change what the readings mean, never the readings."""

        return {}

    def view_facts(self) -> Sequence[str]:
        """These choices in a few words, for the line that folds the settings."""

        return ()

    def show_settings(self, settings: UserSettings) -> None:
        """Start the tool's choices from the saved settings."""

    def show_measured(self, run: Document) -> None:
        """An earlier measurement was opened: show the choices it was made with."""

    def show_extra(self, extra: Any) -> None:
        """What came with the last page of readings, such as the numbers of a chart. None: there
        are no readings."""

    def readings_outdated(self) -> None:
        """Files were written or restored: drop what the tool keeps of the readings."""

    def needs_measuring(self) -> str:
        """Why the choices need a new measurement, or "". Nothing can be applied then."""

        return ""

    def missing_addon(self) -> str:
        """Why nothing can be measured now (an add-on is not installed), or ""."""

        return ""

    def undo_changes(
        self, service: ToolService, changes: Sequence[tuple[str, str]], steps: MeasureSteps
    ) -> MeasureUndone:
        """Undo these (path, operation ID) one by one, each in a request of its own. One track
        that can't be restored stops no other one."""

        restored: list[str] = []
        left_out: dict[str, str] = {}
        unsure: set[str] = set()
        in_doubt: set[str] = set()
        over: set[str] = set()
        stopped = False
        for done, (path, operation) in enumerate(changes):
            steps.report(done, len(changes), path)
            if stopped := steps.stopped:
                break
            try:
                why = self.undo_change(service, operation)
            except Exception as error:
                if self.change_undone(service, operation):
                    why = ""  # only the answer was lost
                elif isinstance(error, _NO_ANSWER):
                    why = labels.TOOL_MEASURE_UNCONFIRMED()
                    unsure.add(path)
                else:
                    why = str(error) or type(error).__name__
            if not why:
                restored.append(path)
                continue
            left_out[path] = why
            if path not in unsure and self.change_in_doubt(service, operation):
                in_doubt.add(path)
            if path not in unsure and self.change_over(service, operation):
                over.add(path)
        return MeasureUndone(
            tuple(restored),
            left_out,
            stopped,
            frozenset(unsure),
            frozenset(in_doubt),
            frozenset(over),
        )

    def undo_change(self, service: ToolService, operation: str) -> str:
        """Undo one change. Returns why it stays, or "" when the file is restored."""

        service.invoke(self.undo_operation, {"operation_id": operation})
        return ""

    def undone(self, restored: Sequence[str]) -> None:
        """These tracks are as they were before Apply, or their Undo stopped in the middle."""

    # The journal knows what a write did when its run ended without saying so.

    def settled(self, service: ToolService, run: Document) -> Document:
        """The write's run with every file that it took. A run that failed, was cancelled or lost
        its server has no list of them: the journal has. It also knows whether a file that the run
        did not finish is left as it was. ``unsure``: the journal was not read."""

        if run.get("status") in {*_ACTIVE, "paused"}:
            return run
        result = dict(run.get("result") or {})
        if not isinstance(service, ToolServerService) and any(
            row.get("external_edit") for row in result.get("items") or ()
        ):
            from beatneat.application.external_edits import (
                collect_external_edits,
                collect_run_edits,
            )

            with collect_external_edits() as edits:
                collect_run_edits(
                    service.session_factory,
                    result["items"],
                    {Path(row.key) for row in self._planned},
                )
            if edits:
                run = {**run, "_external_edits": edits}
        told = {
            str(item.get("path") or item.get("scope")): item for item in result.get("items") or ()
        }
        asked = None
        if result and run.get("status") == "completed":
            asked = [path for path, item in told.items() if not _is_written(item)]
            if not asked:
                return run
        try:
            found = written_files(
                service.session_factory,
                self.write_operation,
                str(self._sent["confirmation_id"]),
                asked,
            )
        except Exception:
            items = [_as_told(item) for item in told.values()]
            return {**run, "result": {**result, "items": items}, "unsure": True}
        for write in found:
            item = told.get(write.path)
            if item is None:
                told[write.path] = _receipt(write)
            elif not _is_written(item) and write.state in {"written", "unfinished"}:
                told[write.path] = _receipt(write, str(item.get("message") or ""))
        return {**run, "result": {**result, "items": list(told.values())}}

    def writing_run(self, service: ToolService) -> str | None:
        """The run that began the confirmed write, although its start was not answered."""

        return writing_run(
            service.session_factory, self.write_operation, str(self._sent["confirmation_id"])
        )

    def change_undone(self, service: ToolService, operation: str) -> bool:
        """Whether the journal says that this change is undone."""

        with suppress(Exception):
            return is_undone(service.session_factory, self.write_operation, operation)
        return False

    def change_in_doubt(self, service: ToolService, operation: str) -> bool:
        """Whether the journal says that this change, or its Undo, stopped in the middle."""

        with suppress(Exception):
            return is_in_doubt(service.session_factory, self.write_operation, operation)
        return False

    def change_over(self, service: ToolService, operation: str) -> bool:
        """Whether the journal says that this change has ended without being written."""

        with suppress(Exception):
            return is_over(service.session_factory, self.write_operation, operation)
        return False

    def update_view(self, stage: Stage, *, settings: bool) -> None:
        """The page was brought up to date: show or hide the tool's own parts. ``settings``
        says whether the settings are open."""

    # The words. A tool may name its own result ("Level 12 songs…").

    def idle_text(self) -> str:
        """Beside the empty list, before the first measurement."""

        return labels.TOOL_MEASURE_EMPTY()

    def measured_text(self, tracks: int) -> str:
        return labels.TOOL_MEASURE_MEASURED(n=tracks)

    def measuring_text(self) -> str:
        return labels.TOOL_MEASURE_MEASURING()

    def apply_text(self, tracks: int) -> str:
        return labels.TOOL_PAGE_APPLY_FILES(n=tracks)

    def apply_note(self) -> str:
        """Beside Apply while it is on."""

        return labels.TOOL_PAGE_WHY_READY()

    def undo_fact(self) -> str:
        """Where the Undo is: at the last step, before anything is written."""

        return labels.TOOL_PAGE_FACT_UNDO()

    def left_words(self) -> str:
        """What the readings leave open, under the headline, and how many files are gone."""

        gone = int((self.run.get("result") or {}).get("gone_count") or 0)
        said = (self.reached().left.words(self.reason_words), gone_words(gone))
        return " · ".join(part for part in said if part)

    def undo_question(self, changes: int) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(
            labels.TOOL_MEASURE_UNDO_TITLE(),
            labels.TOOL_MEASURE_UNDO_SUMMARY(n=changes),
            (),
            (labels.AUDIO_TEMPO_GUARD(),),
            confirm_label=labels.TOOL_MEASURE_UNDO_CONFIRM(),
        )

    def restored_text(self, restored: Sequence[str]) -> str:
        """What an Undo did, by the paths that it settled."""

        return labels.TOOL_MEASURE_RESTORED(n=len(restored))

    # Its parts --------------------------------------------------------------------------------

    def _build_body(self, session_factory: SessionFactory | None) -> Iterator[None]:
        # Each part stands in its place before it is filled: Qt styles a full one that moves anew.
        body = Widget(self.splitter)
        body.hide()
        body.setObjectName("measureWorkbench")
        self._bench = QBoxLayout(QBoxLayout.Direction.LeftToRight, body)
        self._bench.setContentsMargins(0, 0, 0, 0)
        self._bench.setSpacing(12)
        # The settings stand on the card style of the status line.
        self.settings_card = QFrame(body)
        self.settings_card.setObjectName("toolPageSummary")
        self.settings_card.setAccessibleName(labels.TOOL_MEASURE_SETTINGS())
        self.settings_column = QVBoxLayout(self.settings_card)
        self.settings_column.setContentsMargins(12, 10, 12, 12)
        self.settings_column.setSpacing(8)
        self.settings_column.addWidget(setting_name(self.words.which()))
        self.tracks = MeasureScope()
        self.settings_column.addWidget(self.tracks)
        yield
        self.build_settings(self.settings_column)
        self.latest_button = _button("measureLatestButton", self.words.latest())
        self.latest_button.setToolTip(self.words.latest_tip())
        self.latest_button.clicked.connect(self.open_latest)
        self.settings_column.addWidget(self.latest_button)
        self.settings_column.addStretch(1)
        self._bench.addWidget(self.settings_card)

        yield
        right = Widget(body)
        right.setObjectName("measureReadings")
        self.readings_column = QVBoxLayout(right)
        self.readings_column.setContentsMargins(0, 0, 0, 0)
        self.readings_column.setSpacing(8)
        self.change_button = _button("measureChangeButton", labels.TOOL_MEASURE_CHANGE())
        self.change_button.setCheckable(True)
        self.change_button.setToolTip(labels.TOOL_MEASURE_CHANGE_TIP())
        self.change_button.toggled.connect(self._change_settings)
        summary_row = cast(QBoxLayout, self.summary.layout())
        summary_row.insertWidget(summary_row.count() - 1, self.change_button)
        for part in (self.summary, self.run_line):
            self.readings_column.addWidget(part)
        # Setting the choices makes the chips visible. Give them a parent first.
        self.group_chips = CountChips()
        self.readings_column.addWidget(self.group_chips)
        self.group_chips.set_chips(tuple(self.chips()))
        self.group_chips.chosen.connect(self._show_group)
        yield
        self.table = MeasureTable(
            self.columns(),
            name=self.words.readings(name=self._title),
            layout_key=f"tool-{self.key}",
            empty=self._empty_text,
            locked=lambda: self.stage not in {"review", "setup"},
            session_factory=session_factory,
        )
        self.model = self.table.readings
        self.model.ticks_changed.connect(self._update)
        self.table.selected.connect(self._row_selected)
        self.results: Widget = self.table
        self.readings_column.addWidget(self.table, 1)
        self._bench.addWidget(right, 1)
        yield
        self.why_pane = WhyInspector()
        # Before the readings: the splitter measures all that it holds for each part it takes in.
        self.set_inspector(self.build_pane())
        self.set_body(body)
        self.pilot_box = QCheckBox()
        self.pilot_box.setObjectName("measurePilot")
        self.pilot_box.setText(labels.TOOL_MEASURE_PILOT(n=self.pilot_size))
        self.pilot_box.setToolTip(labels.TOOL_MEASURE_PILOT_TIP())
        self.pilot_box.setChecked(self.pilot_default)
        self.pilot_box.toggled.connect(lambda _on: self._update())
        self.add_below(self.pilot_box)
        self.tracks.changed.connect(self.settings_changed)
        self._settle_bench = deferred_layout_timer(self, self._arrange_workbench)

    def build_pane(self) -> Widget:
        """What stands beside the readings: why the selected track is listed."""

        return self.why_pane

    def add_above_readings(self, widget: Widget) -> None:
        """Put a chart or a line between the chips and the list."""

        self.readings_column.insertWidget(self.readings_column.indexOf(self.group_chips), widget)

    def set_results(self, results: Widget) -> None:
        """Show ``results`` (a map) in place of the list, or the list again (``self.table``).
        The list keeps the readings: a map reads ``self.model.rows``."""

        if results is self.results:
            return
        self.results.hide()
        if self.readings_column.indexOf(results) < 0:
            self.readings_column.addWidget(results, 1)
        self.results = results
        results.show()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._settle_bench.start()

    def _arrange_workbench(self) -> None:
        """Settings beside the readings while there is room, above them before."""

        letter = self.fontMetrics().averageCharWidth()
        beside = self.width() >= self.WIDE_LETTERS * letter
        moved, self._beside = beside != self._beside, beside
        direction = QBoxLayout.Direction.LeftToRight if beside else QBoxLayout.Direction.TopToBottom
        if self._bench.direction() != direction:
            self._bench.setDirection(direction)
        self.settings_card.setMaximumWidth(48 * letter if beside else 16_777_215)
        self.settings_card.setMinimumWidth(38 * letter if beside else 0)
        if moved:
            self._update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self.resuming_part:
            self._look_again()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._look_again()

    def hideEvent(self, event: QHideEvent) -> None:
        """The person goes elsewhere while a change is planned: its question would open over a
        page that is not about it, so the plan is given up. (A minimized window is still here.)"""

        super().hideEvent(event)
        if not event.spontaneous() and self._runner.phase == "plan":
            self._plan_left = True
            self._stop.set()

    # Opening ----------------------------------------------------------------------------------

    def open_selection(
        self,
        paths: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int | None = None,
        defer_count: bool = False,
    ) -> None:
        """Open the tool on Library's selection. Readings of the same selection stay, and so
        does everything while a step runs."""

        count = len(paths) if selection_count is None else selection_count
        same = tuple(paths) == self.tracks.selected and count == self.tracks.selected_count
        if self._closed or self.stage not in {"setup", "review"}:
            return
        if self.run and same and (not count or self._measured_for(paths, count)):
            self._update()
            return
        self._service = None
        self._forget()
        self.outcome.show_outcome("")
        self.tracks.open_with(paths, count, settings.default_library_location or "")
        # BPM and key already follows the saved preference. The other tools
        # keep their previous whole-selection behavior until explicitly changed.
        if not self.pilot_default:
            self.pilot_box.setChecked(False)
        self.show_settings(settings)
        if defer_count:
            # The workshop still has to choose the step and the final scope. Coalesce those
            # changes into the same timer as an edit, after the page has been shown.
            self.settings_changed()
        else:
            self._count_now()

    def _measured_for(self, paths: Sequence[Path], count: int) -> bool:
        """Last readings and Home can load a run unrelated to the selection on the cards."""
        names = [str(path) for path in paths]
        return (
            len(names) == count
            and self._chosen_scope() == self.request_scope(self._measured) == {"paths": names}
            and {key for group in self._groups.values() for key in group.keys} == set(names)
        )

    def open_run(self, run_id: str) -> None:
        """Show the readings of this measurement (Home's suggestions to review)."""

        if self._closed or not run_id or self.stage not in {"setup", "review"}:
            return
        self._service = None
        self._open(lambda service: look_at_run(service, run_id))

    def open_latest(self) -> None:
        """Show the readings of the last measurement that finished. A newer one that is not
        finished is offered beside them."""

        operation = self.measure_operation

        def read(service: ToolService) -> Document:
            done = service.list_operation_runs(operation=operation, status="completed", limit=1)
            last = service.list_operation_runs(operation=operation, limit=1)
            good: Document = next(iter(done["runs"]), {})
            newer: Document = next(iter(last["runs"]), {})
            if newer.get("status") not in _ACTIVE | _RESUMABLE:
                newer = {}
            if not (chosen := good or newer):
                return {}
            run = look_at_run(service, chosen["run_id"])
            return {**run, "newer_run": newer["run_id"]} if good and newer else run

        self._open(read)

    def _open(self, read: Callable[[ToolService], Document]) -> None:
        if self._runner.phase == "count":
            self._runner.replace_when_idle(lambda: self._open(read))
            return
        self._count_timer.stop()
        self._start("open", read)

    def _forget(self) -> None:
        """Drop the measurement and everything read from it."""

        self._timer.stop()
        self.run = {}
        self._measured = {}
        self.write_run = {}
        self._applied = False
        self._no_undo = frozenset()
        self._drop_rows()
        self.model.clear_ticks()
        self.model.left_out = {}
        self._agreed = {}
        self._listed_before = frozenset()
        self.model.replace(())
        self.group_chips.set_counts({})
        self._changing = False
        self.show_extra(None)

    # The settings -----------------------------------------------------------------------------

    def settings_changed(self) -> None:
        """What to measure changed: count it again. Existing readings stay in the list until the
        next measurement."""

        self._counted = None
        self._problem = ""
        self._count_timer.start()
        self._update()

    def readings_changed(self) -> None:
        """A choice of ``view_options`` changed: list the same readings with their new meaning.
        Nothing is measured again."""

        if self.has_readings:
            self._reread_timer.start()
        self._update()

    def _change_settings(self, shown: bool) -> None:
        self._changing = shown
        self._update()

    def _setting(self) -> str:
        """The setting that the check waits for, else ""."""

        shown = self._changing or not self.has_readings
        return self._counted.setting if shown and self._counted is not None else ""

    def _look_again(self) -> None:
        """A person came back, from Settings or from another program: what stood in the way of the
        check may be gone."""

        if self.isVisible() and self._counted is not None and self._counted.problem:
            self._count_timer.start()

    def _count_now(self) -> None:
        self._count_timer.stop()
        if self._closed or self.stage not in {"setup", "review"}:
            return
        if self._runner.phase == "count":
            self._runner.replace_when_idle(self._count_now)
            return
        if self._runner.busy:
            return
        try:
            request = self.request()
        except ValueError as error:
            self._counted, self._problem = None, str(error)
            self._update()
            return
        self._problem = ""
        self._counted_for = request
        folder = str(self.request_scope(request).get("folder") or "")
        self._start("count", lambda service: self._counted_in(folder, service, request))

    def _counted_in(self, folder: str, service: ToolService, request: Document) -> MeasureCount:
        """What the scope holds. 0.9.10: a ``folder`` that isn't there is named."""

        gone = MeasureCount(0, labels.TOOL_ANSWERS_NO_FOLDER_AT(folder=folder))
        try:
            found = self.count(service, request)
        except ValueError:
            if folder and folder_is_gone(folder):
                return gone
            raise
        # Its songs of the last scan are still known: they are counted as out of reach.
        nothing = not (found.tracks or found.away or found.gone)
        return gone if folder and nothing and folder_is_gone(folder) else found

    # Measuring --------------------------------------------------------------------------------

    @property
    def stage(self) -> Stage:
        phase = self._runner.phase
        if phase == "undo":
            return "undoing"
        if phase in {"plan", "undo_preview"} or self._asking:
            return "planning"
        if phase == "write" or self.write_run.get("status") in _ACTIVE:
            return "writing"
        if self.write_run.get("status") in _RESUMABLE:
            return "write_paused"
        if phase == "measure" or self.run.get("status") in _ACTIVE:
            return "measuring"
        if self.run.get("status") in _RESUMABLE or self._can_resume(self.run):
            return "paused"
        return "review" if self.has_readings else "setup"

    @property
    def has_readings(self) -> bool:
        return self.run.get("status") == "completed"

    def _is_writing(self) -> bool:
        return self.stage in {"writing", "undoing"}

    def running_now(self) -> bool:
        """Whether a step runs: Escape does not leave the page then."""

        return self.stage in {"measuring", "planning", "writing", "undoing"}

    @staticmethod
    def _can_resume(run: Mapping[str, Any]) -> bool:
        """A run that failed part of the way can go on when its controls say so."""

        return run.get("status") == "failed" and bool((run.get("controls") or {}).get("resume"))

    def _followed(self) -> Document:
        """The run that the strip, Pause and Cancel are about."""

        return {} if self._fresh is not None else self.write_run or self.run

    def _measure_targets(self) -> object:
        try:
            return (self.request(), self.run.get("run_id"))
        except ValueError:
            return None

    def measure(self) -> None:
        """Measure the chosen tracks. A paused measurement of the same tracks offers Continue;
        when the choice changed since, it starts over."""

        if self._runner.phase == "count":
            self._runner.replace_when_idle(self.measure)
            return
        if self._runner.busy or self.missing_addon():
            return
        try:
            request = self.request()
        except ValueError as error:
            self.outcome.show_outcome(str(error), "danger")
            return
        replaces = ""
        if self.stage == "paused":
            if request == self._measured:
                choice = run_start_choice(self, self._title, self.run, unit="tracks")
                if choice == "continue":
                    self.continue_run()
                if choice != "start_over":
                    return
            if self.run.get("status") in _RESUMABLE:
                replaces = str(self.run.get("run_id") or "")
        operation = self.measure_operation
        self._fresh = request
        self.outcome.show_outcome("")
        self.change_button.setChecked(False)
        self._start(
            "measure",
            lambda service: submit_run(writer(service), operation, request, replaces=replaces),
        )

    def pause(self) -> None:
        self._control(lambda service, run_id: stop_run(service, run_id, "pause"))

    def _continue_clicked(self) -> None:
        action = self.write_action if self.write_run else self.measure_action
        if not self.write_refused(
            action,
            self._continue_clicked,
            labels.TOOL_RUN_CONTINUE(),
            lambda: self._followed().get("run_id"),
        ):
            self.continue_run()

    def continue_run(self) -> None:
        self.outcome.show_outcome("")
        self._control(continue_run)

    def cancel(self) -> None:
        """End the running step. A plan ends at once; a run and an Undo ask first."""

        stage = self.stage
        if stage == "planning":
            self._stop.set()
            self.run_line.note_label.setText(labels.TOOL_PAGE_PLAN_CANCELLING())
        elif stage == "undoing":
            self._stop.set()
        elif confirm_run_cancel(
            self, self.job.label, self._followed(), unit="tracks", writes_files=bool(self.write_run)
        ):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._control(lambda service, run_id: stop_run(service, run_id, "cancel"))

    def _control(self, action: Callable[[ToolService, str], Document]) -> None:
        run_id = self._followed().get("run_id")
        if not isinstance(run_id, str):
            return
        phase = "write" if self.write_run else "measure"
        if self._runner.phase in {"write", "measure"}:
            # Only a poll is in the way: what the person asked goes first.
            self._runner.replace_when_idle(lambda: self._control(action))
            return
        self._timer.stop()
        self._start(phase, lambda service: self._looked(service, phase, action(service, run_id)))

    def _poll(self) -> None:
        run_id = self._followed().get("run_id")
        if self._closed or self._runner.busy or not isinstance(run_id, str):
            return
        phase = "write" if self.write_run else "measure"

        self._start(
            phase, lambda service: self._looked(service, phase, look_at_run(service, run_id))
        )

    def _looked(self, service: ToolService, phase: str, run: Document) -> Document:
        return self.settled(service, run) if phase == "write" else run

    # The readings -----------------------------------------------------------------------------

    @property
    def ready_group(self) -> str:
        return self.group_chips.chips[0].value

    @property
    def group(self) -> str:
        """The chip whose readings are listed; every reading while the measurement runs."""

        return self.group_chips.value() if self.has_readings else _EVERY

    def _drop_rows(self) -> None:
        self._generation += 1
        self._groups = {}
        self._list_failed = False
        self._reread_timer.stop()

    def _reread(self) -> None:
        """List the readings anew, with the ticks and the selected track as they were."""

        selected = self.table.selected_row()
        self._keep_selected = selected.key if selected else self._keep_selected
        # A track that was listed without a tick is not ticked again.
        rows, ticked = self.listed_rows, self.model.ticked
        self._listed_before |= {row.key for row in rows}
        self._agreed.update((row.key, self.proposal(row)) for row in rows if row.key in ticked)
        self._drop_rows()
        if self.has_readings:
            self._read(self.ready_group)

    def _show_group(self, group: str) -> None:
        if not self.has_readings:
            return
        found = self._groups.get(group)
        self.model.replace(found.rows if found else ())
        self.table.empty_state.refresh()
        self._reselect()
        self._read(group)
        self._update()

    def _read_more(self) -> None:
        if (found := self._groups.get(self.group)) is not None:
            found.most += self.most_rows
            self._read(self.group)

    def _read(self, group: str, *, for_extra: bool = False) -> None:
        """Read the next page of a chip's readings, unless it has them all."""

        run_id = self.run.get("run_id")
        if self._closed or not isinstance(run_id, str) or self._reader.busy:
            return
        found = self._groups.setdefault(
            group, _Group(self.most_rows if self.has_readings else LIVE_ROWS)
        )
        if not found.wanted and not for_extra:
            return
        generation, options, offset = self._generation, self.view_options(), len(found.rows)

        def read(service: ToolService) -> object:
            # A whole library's readings are made at once: no pause for old ones meanwhile.
            with long_lived_build():
                page = self.read_rows(service, run_id, options, group, offset)
            return generation, group, page

        self._reader.start("rows", self._with_service(read))

    @Slot(str, object)
    def _rows_read(self, _phase: str, outcome: object) -> None:
        if self._closed:
            return
        _service, (generation, group, page) = cast("tuple[Any, Any]", outcome)
        if generation != self._generation:
            # The list was dropped while this page was on its way.
            self._read(self.ready_group if self.has_readings else _EVERY)
            self._update()
            return
        found = self._groups[group]
        first, ready = not found.rows, group == self.ready_group
        ticked = self._ticked_in(found) if ready else 0
        rows = found.add(page.rows)
        # A page without a new row ends the list: asking on would never end.
        found.total = page.total if rows else len(found.rows)
        if ready:
            self._drop_other_ticks(rows)
            if self.starts_ticked:
                # One that was listed without a tick stays without it.
                self.model.add_ticks(
                    row.key
                    for row in rows
                    if row.writes
                    and row.key not in self._listed_before
                    and self.starts_row_ticked(row)
                )
            # Only new rows got or lost a tick here, so the others are not counted again.
            now = self.model.ticked
            self._keep_count(found, ticked + sum(r.writes and r.key in now for r in rows))
        if page.counts:
            self.group_chips.set_counts(page.counts)
        self.show_extra(page.extra)
        if group == self.group:
            if first:
                self.model.replace(found.rows)
                self._reselect()
            else:
                self.model.extend(rows)
        if group == self.ready_group and first and not page.counts.get(self.group):
            self._open_first_group(page.counts)
        for wanted in (self.group, group):
            if self.has_readings or wanted == _EVERY:
                self._read(wanted)
        self._update()

    def _drop_other_ticks(self, rows: Sequence[MeasureRow]) -> None:
        """A tick is for the change that was listed when it was given."""

        ticked, agreed = self.model.ticked, self._agreed
        others = []
        for row in rows:
            given = agreed.get(row.key) if row.key in ticked else None
            if given is not None and given != self.proposal(row):
                others.append(row.key)
        self.model.drop_ticks(others)

    @property
    def listing(self) -> bool:
        """The list is read (again): it does not show yet all that Apply would write."""

        if not self.has_readings:
            return False
        found = self._groups.get(self.ready_group)
        if self._reread_timer.isActive():
            return True
        return self._reader.busy if found is None else found.wanted

    def reading_results(self) -> bool:
        return self.listing and not self._list_failed

    def _open_first_group(self, counts: Mapping[str, int]) -> None:
        """The listed group is empty: list the first one that has something. What Apply can write
        comes first, so the page never shows an empty list beside its ticks."""

        for chip in self.group_chips.chips:
            if counts.get(chip.value):
                self.group_chips.set_value(chip.value)
                return

    @Slot(str, str)
    def _rows_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._list_failed = True
            self.outcome.show_outcome(
                self.words.not_listed(detail=message),
                "danger",
                ((labels.TOOL_MEASURE_LIST_AGAIN(), self._list_again),),
            )
            self._update()

    def _list_again(self) -> None:
        self.outcome.show_outcome("")
        if self.has_readings:
            self._reread()
        else:
            self._read(_EVERY)
        self._update()

    def _reselect(self) -> None:
        self.table.select(self._keep_selected)
        self._keep_selected = ""
        self._row_selected()

    def _row_selected(self) -> None:
        self.show_row(self.table.selected_row())

    def show_row(self, row: MeasureRow | None) -> None:
        """Show the selected track in the pane. A tool with another pane fills that one."""

        if row is None:
            self.why_pane.show_why(None)
            return
        actions = list(self.row_actions(row))
        if row.key in self._undoable() and self.stage == "review":
            actions.append(
                InspectorAction(labels.TOOL_MEASURE_UNDO_ONE(), lambda: self._undo_one(row.key))
            )
        self.why_pane.show_why(self.why(row), actions, writes=row.writes)

    def play_action(
        self, path: str, start: float = 0.0, seconds: float = 0.0, *, text: str = ""
    ) -> InspectorAction:
        """A button that plays the file, or ``seconds`` of it from ``start`` on, with the app's
        own player. While it plays, the same button stops it."""

        if self._playing == (path, start):
            return InspectorAction(labels.TOOL_MEASURE_STOP(), self.stop_requested.emit)
        return InspectorAction(
            text or labels.TOOL_MEASURE_PLAY(), lambda: self._play(path, start, seconds)
        )

    def _play(self, path: str, start: float, seconds: float) -> None:
        self._playing = (path, start)
        self.play_requested.emit(Path(path), start, seconds)
        self._row_selected()

    def set_playback(self, active: bool) -> None:
        """The app's player started or stopped."""

        if not active and self._playing is not None and not self._closed:
            self._playing = None
            self._row_selected()

    def _empty_text(self) -> str:
        if self.stage == "measuring":
            return self.words.waiting()
        if self._reader.busy:
            return self.words.listing()
        return labels.TOOL_PAGE_CHIP_EMPTY() if self.has_readings else self.idle_text()

    # Ticks ------------------------------------------------------------------------------------

    @property
    def listed_rows(self) -> Sequence[MeasureRow]:
        """The list's own rows that can be written, as far as they were read. Their ticks stay
        what they are while a tool shows another view."""

        found = self._groups.get(self.ready_group)
        return found.rows if found and self.has_readings else ()

    @property
    def ready_rows(self) -> Sequence[MeasureRow]:
        """What Apply can write in the view that is shown."""

        return self.listed_rows

    def _tick_counts(self) -> tuple[int, int]:
        """How many rows Apply can write in the view that is shown (``ready_rows``), and how many
        of them are ticked (``chosen``)."""

        found = self._groups.get(self.ready_group)
        if found is None or not self.has_readings:
            return 0, 0
        return len(found.writable), self._ticked_in(found)

    # What was counted (the group and its ticks, each as it was), and the count.
    _count_kept: tuple[object, int] = (None, 0)

    def _ticked_in(self, found: _Group) -> int:
        if self._count_kept[0] != (found, found.changes, self.model.tick_changes):
            self._keep_count(found, sum(map(self.model.ticked.__contains__, found.writable)))
        return self._count_kept[1]

    def _keep_count(self, found: _Group, ticked: int) -> None:
        self._count_kept = ((found, found.changes, self.model.tick_changes), ticked)

    @property
    def chosen(self) -> Sequence[MeasureRow]:
        """The ticked rows, in the order of the readings."""

        ticked = self.model.ticked
        return [row for row in self.ready_rows if row.writes and row.key in ticked]

    def _tick_all(self) -> None:
        rows, ticked = self._tick_counts()
        found = self._groups.get(self.ready_group)
        self.model.set_ticks(() if found is None or rows == ticked else found.writable)

    def _apply_targets(self) -> object:
        return (
            self.run.get("run_id"),
            self.view_options(),
            frozenset(self.model.ticked),
            self.pilot_box.isChecked(),
        )

    def _now(self, chosen: Sequence[MeasureRow]) -> Sequence[MeasureRow]:
        """The ticked rows that the next Apply takes."""

        return chosen[: self._now_count(len(chosen))]

    def _now_count(self, chosen: int) -> int:
        """How many of so many ticked rows the next Apply takes."""

        if self._pilot(chosen):
            return min(chosen, self.pilot_size)
        return chosen if self.most_written is None else min(chosen, self.most_written)

    def _pilot(self, chosen: int) -> bool:
        return self._offers_pilot(chosen) and self.pilot_box.isChecked()

    def _offers_pilot(self, chosen: int) -> bool:
        # After a write the person has seen what it does.
        return 0 < self.pilot_from < chosen and not self.changes

    # Writing ----------------------------------------------------------------------------------

    def apply(self) -> None:
        """Plan the ticked rows, ask once, and write exactly what the question named."""

        if self._runner.phase == "count":
            # Only the count for another measurement is in the way. It goes on afterwards.
            self._runner.replace_when_idle(self.apply)
            return
        rows = tuple(self._now(self.chosen))
        run_id = self.run.get("run_id")
        if self._runner.busy or not rows or self.stage != "review" or not isinstance(run_id, str):
            return
        if self._outdated() or self.listing:
            return
        self._planned = rows
        self._plan_left = False
        self._stop = Event()
        self.outcome.show_outcome("")
        self.model.set_left_out({})
        options, stop = self.view_options(), self._stop

        def plan(service: ToolService, progress: Progress) -> MeasurePlan | None:
            steps = MeasureSteps(progress, stop)
            try:
                with long_lived_build():
                    made = self.plan(writer(service), run_id, options, rows, steps)
            except MeasureStoppedError:
                return None
            return None if steps.stopped else made

        self._start_with_progress("plan", plan)

    def _planned_write(self, plan: MeasurePlan | None) -> None:
        if window_closing(self):
            return
        if self._plan_left:
            self._plan_left = False
            self.outcome.show_outcome(labels.TOOL_PAGE_PLAN_LEFT())
            return
        if plan is None:
            self.outcome.show_outcome(labels.TOOL_PAGE_PLAN_CANCELLED())
            return
        self.model.set_left_out(plan.left_out)
        self._row_selected()
        if plan.question is None:
            self.outcome.show_outcome(plan.nothing or labels.TOOL_PAGE_WHY_NOTHING(), "danger")
            return
        # A long plan: another program may have taken the writing over meanwhile.
        if self.write_refused(
            self.write_action,
            self.apply,
            labels.TOOL_PAGE_APPLY(),
            self._apply_targets,
        ):
            return
        self._asking = True
        self._update()
        try:
            agreed = self._confirm(self, plan.question)
        finally:
            self._asking = False
        if self._closed:
            return
        if not agreed:
            self.outcome.show_outcome(labels.TOOL_PAGE_PLAN_CANCELLED())
            return
        self._sent = dict(plan.arguments)
        self._start("write", self._send_write)

    def _send_write(self, service: ToolService) -> Document:
        """Start the confirmed write. When nobody answers, the write may have begun all the same:
        the journal knows its run, and the page follows that."""

        try:
            return self.settled(
                service, submit_run(writer(service), self.write_operation, self._sent)
            )
        except Exception as error:
            unsure = isinstance(error, _NO_ANSWER)
            for look in range(_LOOKS if unsure else 1):
                if look:
                    self._closing.wait(_LOOK_SECONDS)
                with suppress(Exception):
                    if run_id := self.writing_run(service):
                        # Its next answer says how far it is.
                        return {"run_id": run_id, "status": "running"}
            if not unsure:
                raise
            return self.settled(service, {"status": "unknown"})

    def _write_ended(self) -> None:
        """The write is over, whole or in part: say what it did and read the list again."""

        run = self.write_run
        done = self.written(run)
        state, error = run.get("status"), _run_error(run)
        unsure = state == "unknown" or bool(run.get("unsure"))
        stopped = run_items(run, in_doubt=True)
        doubts = {str(item["scope"]): str(item["message"]) for item in stopped}
        left_out = {**self.model.left_out, **done.left_out, **doubts}
        if unsure:
            for row in self._planned:
                if row.key not in done.files:
                    left_out.setdefault(row.key, labels.TOOL_MEASURE_UNCONFIRMED())
        said, tone = [done.text, _doubt_words(doubts)], done.tone
        untouched = not (done.files or doubts or unsure)
        if state == "cancelled":
            said.insert(
                0,
                labels.TOOL_MEASURE_NOT_WRITTEN()
                if untouched
                else labels.TOOL_MEASURE_WRITE_CANCELLED(),
            )
            tone = "neutral"
        elif state not in {"completed", "unknown"}:
            said.insert(0, error or labels.TOOL_MEASURE_WRITE_ENDED())
            tone = "danger"
        if unsure:
            said.append(labels.TOOL_MEASURE_GONE_ON())
        if unsure or doubts:
            tone = "danger"
        elif untouched and (state != "completed" or not done.left_out) and state != "cancelled":
            said.append(labels.TOOL_MEASURE_NOT_STARTED())
        if tone == "ok" and (left_out or not self.reached().whole):
            tone = "neutral"  # green only when all is well
        self.write_run = {}
        for path in (*done.files, *doubts):
            self.changes.pop(path, None)
            self.doubts.pop(path, None)
        self.changes.update(done.changes)
        self._no_undo |= done.no_undo
        self.doubts.update(
            (str(item["scope"]), str(item["operation_id"]))
            for item in stopped
            if item["operation_id"]
        )
        self._applied = self._applied or bool(done.files)
        # What was left out waits for the person to tick it again.
        self.model.drop_ticks(done.files, left_out)
        self._show_written(said, tone)
        self.outcome.show_files(done.changes, undo=True)
        self._read_again(left_out)
        if not untouched:
            self.wrote.emit()

    def _write_interrupted(self) -> None:
        """The program that wrote is gone. The write can go on; until then this is what it did."""

        run = self.write_run
        said = [_run_error(run) or labels.TOOL_MEASURE_WRITE_ENDED(), self.written(run).text]
        doubts = run_items(run, in_doubt=True)
        said.append(_doubt_words({str(item["scope"]): str(item["message"]) for item in doubts}))
        if run.get("unsure"):
            said.append(labels.TOOL_MEASURE_GONE_ON())
        self._show_written(said, "danger")

    def _show_written(self, said: Sequence[str], tone: Tone) -> None:
        self.outcome.show_outcome(
            " ".join(part for part in said if part),
            tone,
            ((labels.TOOL_MEASURE_ACTIVITY(), self.activity_requested.emit),),
        )

    def _read_again(self, left_out: Mapping[str, str]) -> None:
        """After a write or an Undo nothing that is listed counts any more."""

        self.readings_outdated()
        self.model.set_left_out(left_out)
        self._listed_before |= left_out.keys()
        self._reread()

    def _undoable(self) -> dict[str, str]:
        """Every Undo that this page still has."""

        return {**self.changes, **self.doubts}

    def undone_elsewhere(self, operations: Collection[str]) -> None:
        """Activity took these changes back: this page does not offer their Undo a second time."""

        back = tuple(path for path, change in self._undoable().items() if change in operations)
        if not back or self._closed:
            return
        self._no_longer_written(MeasureUndone(back))
        if self.stage in {"setup", "review"}:
            self._read_again({})
        self._update()

    def undo(self) -> None:
        """Undo everything that this page wrote and that still stands."""

        self._ask_undo(tuple(self._undoable().items()))

    def _undo_one(self, path: str) -> None:
        if self.write_refused(
            self.undo_action,
            lambda: self._undo_one(path),
            labels.TOOL_MEASURE_UNDO_ONE(),
            lambda: self._undoable().get(path),
        ):
            return
        if (operation := self._undoable().get(path)) is not None:
            self._ask_undo(((path, operation),))

    def _ask_undo(self, changes: Sequence[tuple[str, str]]) -> None:
        if not changes:
            return
        # The newest write first, as Activity undoes them.
        items = tuple(reversed(changes))

        def undo(service: ToolService, steps: MeasureSteps) -> MeasureUndone:
            try:
                return self.undo_changes(writer(service), items, steps)
            except Exception as error:
                return self._undone_so_far(service, items, error)

        question = self.undo_question(len(changes))
        self.ask_undo(question.for_files((path for path, _ in changes), undo=True), undo)

    def ask_undo(
        self,
        question: WriteConfirmationSpec,
        undo: Callable[[ToolService, MeasureSteps], MeasureUndone],
    ) -> None:
        """Ask, and then undo beside the window's thread. Also before anything is measured."""

        if self._runner.phase == "count":
            # Only the count for another measurement is in the way. It goes on afterwards.
            self._runner.replace_when_idle(lambda: self.ask_undo(question, undo))
            return
        if (
            self._closed
            or window_closing(self)
            or self._runner.busy
            or self.stage not in {"setup", "review"}
        ):
            return
        self._count_timer.stop()
        self._asking = True
        try:
            agreed = self._confirm(self, question)
        finally:
            self._asking = False
        if not agreed or self._closed:
            self._count_again()
            self._update()
            return
        self._stop = stop = Event()
        self.outcome.show_outcome("")

        def restore(service: ToolService, progress: Progress) -> object:
            from beatneat.ui.external_edits import collect_write_result

            return collect_write_result(
                lambda report: undo(service, MeasureSteps(report, stop)), progress
            )

        self._start_with_progress("undo", restore)

    def _undone_so_far(
        self, service: ToolService, items: Sequence[tuple[str, str]], error: Exception
    ) -> MeasureUndone:
        """An Undo that broke off: the journal says which files it restored."""

        restored = tuple(path for path, change in items if self.change_undone(service, change))
        unsure = isinstance(error, _NO_ANSWER)
        if not (restored or unsure):
            raise error
        why = labels.TOOL_MEASURE_UNCONFIRMED() if unsure else str(error) or type(error).__name__
        left_out = {path: why for path, _change in items if path not in restored}
        return MeasureUndone(restored, left_out, unsure=frozenset(left_out if unsure else ()))

    def _undone(self, result: MeasureUndone) -> None:
        self._no_longer_written(result)
        words = []
        if result.restored or not result.unsure:
            words.append(self.restored_text(result.restored))
        if result.stopped:
            words.append(labels.TOOL_MEASURE_UNDO_STOPPED(n=len(self._undoable())))
        open_ones = result.unsure | result.in_doubt
        if stays := {path: why for path, why in result.left_out.items() if path not in open_ones}:
            words.append(undo_left_words(stays))
        words.append(
            _doubt_words(
                {path: why for path, why in result.left_out.items() if path in result.in_doubt}
            )
        )
        if result.unsure:
            words.append(labels.TOOL_MEASURE_GONE_ON())
        self._show_written(words, "danger" if result.left_out else "ok")
        self.outcome.show_files(result.restored)
        self._read_again(result.left_out)
        if result.restored:
            self.wrote.emit()

    def _no_longer_written(self, result: MeasureUndone) -> None:
        """These tracks are as they were. They are not ticked again for the next Apply. One in
        doubt is not listed as written either, and keeps its Undo."""

        for path in (*result.restored, *result.over):
            self.changes.pop(path, None)
            self.doubts.pop(path, None)
        for path in result.in_doubt & self.changes.keys():
            self.doubts[path] = self.changes.pop(path)
        self._applied = self._applied and bool(self.changes or self._no_undo)
        self._listed_before |= frozenset(result.restored)
        self.undone((*result.restored, *result.in_doubt, *result.over))

    # Calls beside the window's thread ---------------------------------------------------------

    def _with_service(
        self, action: Callable[[ToolService], object]
    ) -> Callable[[Progress], object]:
        service, factory, catalog = self._service, self._service_factory, current_catalog()

        def work(_progress: Progress) -> tuple[ToolService, object]:
            active = service or factory()
            with using_catalog(catalog):
                return active, action(active)

        return work

    def _start(self, phase: str, action: Callable[[ToolService], object]) -> None:
        if not self._closed and not window_closing(self):
            self._runner.start(phase, self._with_service(action))
            self._update()

    def _start_with_progress(
        self, phase: str, action: Callable[[ToolService, Progress], object]
    ) -> None:
        service, factory, catalog = self._service, self._service_factory, current_catalog()

        def work(progress: Progress) -> tuple[ToolService, object]:
            active = service or factory()
            with using_catalog(catalog):
                return active, action(active, progress)

        if not self._closed and not window_closing(self):
            self._step_started = monotonic()
            self.run_line.progress_bar.setRange(0, 0)
            self.run_line.progress_label.setText("")
            self._runner.start(phase, work)
            self._update()

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        if self._closed:
            return
        self._service, result = cast("tuple[ToolService, Any]", outcome)
        self._answers = not (isinstance(result, dict) and result.get(FROM_DATABASE))
        if not self._answers:
            # Only the database told it: the next call looks for the server that writes now.
            self._service = None
        if phase == "count":
            self._counted = result
            if (
                result.albums
                and self.tracks.album.completer() is self.tracks.suggestions
                and self.request_scope(self._counted_for) == self._chosen_scope()
            ):
                self.tracks.album_names.setStringList(list(result.albums))
                if self.tracks.album.hasFocus() and self.tracks.album.text() not in result.albums:
                    self.tracks.suggestions.setCompletionPrefix(self.tracks.album.text())
                    self.tracks.suggestions.complete()
        elif phase == "open":
            self._opened(result)
        elif phase == "measure":
            if self._fresh is not None:
                fresh, self._fresh = self._fresh, None
                self._forget()
                self._measured, self._scope_then = fresh, self._chosen_scope()
            self._measure_moved(result)
        elif phase == "plan":
            self._planned_write(result)
        elif phase == "write":
            edits = result.pop("_external_edits", None)
            if (
                isinstance(edits, list)
                and edits
                and all(isinstance(e, ExternalEdit) for e in edits)
            ):
                from beatneat.ui.external_edits import show_external_edits

                show_external_edits(self, edits)
            self.write_run = result
            if result.get("status") in _ACTIVE:
                self._timer.start(_POLL_MS)
            elif result.get("status") not in _RESUMABLE or not (
                (result.get("controls") or {}).get("resume", True)
            ):
                self._write_ended()
            elif result.get("status") == "interrupted":
                self._write_interrupted()
        elif phase == "undo":
            from beatneat.ui.external_edits import display_write_result

            self._undone(cast(MeasureUndone, display_write_result(self, result)))
        self._count_again()
        self._update()

    def _count_again(self) -> None:
        """Go on with the count that Apply or Undo interrupted."""

        idle = not self._runner.busy and self.stage in {"setup", "review"}
        wanted = self._changing or self.stage == "setup"
        if idle and self._counted is None and not self._problem and wanted:
            self._count_timer.start()

    def _opened(self, run: Document) -> None:
        if not run:
            self.outcome.show_outcome(self.words.no_latest())
            return
        self.outcome.show_outcome("")
        self._forget()
        self._measured = dict(run.get("arguments") or {})
        self._scope_then = self._chosen_scope()
        self.show_measured(run)
        self._measure_moved(run)
        if newer := run.get("newer_run"):
            self.outcome.show_outcome(
                self.words.newer(),
                "neutral",
                ((labels.TOOL_MEASURE_OPEN_NEWER(), lambda: self.open_run(str(newer))),),
            )

    def _measure_moved(self, run: Document) -> None:
        """The measurement went on, or ended."""

        before = (self.run.get("progress") or {}).get("done")
        self.run = run
        state = run.get("status")
        if state in _ACTIVE:
            self._timer.start(_POLL_MS)
            if (run.get("progress") or {}).get("done") != before:
                if (live := self._groups.get(_EVERY)) is not None:
                    live.total = None
                self._read(_EVERY, for_extra=self.live_extra)
            return
        self._drop_rows()
        if state == "completed":
            self.group_chips.set_value(self.ready_group)
            self._read(self.ready_group)
            if note := (run.get("result") or {}).get("left_out_note"):
                self.outcome.show_outcome(str(note))
        elif state in _RESUMABLE or self._can_resume(run):
            self._read(_EVERY)
            if error := _run_error(run):
                self.outcome.show_outcome(error, "danger")
        else:
            error = _run_error(run)
            self._forget()
            self.outcome.show_outcome(
                error or self.words.cancelled(), "danger" if error else "neutral"
            )
            self._count_timer.start()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        fresh, self._fresh = self._fresh, None
        if phase == "count":
            self._counted, self._problem = None, message
        elif (
            phase in {"measure", "write"}
            and fresh is None
            and self._followed().get("status") in _ACTIVE
        ):
            # A question about a running job got no answer. The job itself may well go on. A
            # server that started again is another one to ask.
            self._answers = False
            if isinstance(self._service, ToolServerService):
                self._service = None
            self._timer.start(_RETRY_MS)
        elif phase == "plan":
            left, self._plan_left = self._plan_left, False
            if left:
                self.outcome.show_outcome(labels.TOOL_PAGE_PLAN_LEFT())
            else:
                self.outcome.show_outcome(labels.TOOL_PAGE_PLAN_FAILED(detail=message), "danger")
        else:
            self.outcome.show_outcome(message, "danger")
            if phase == "undo":
                self._count_again()
        self._update()

    # What the page shows ----------------------------------------------------------------------

    @Slot(str, int, int, str)
    def _show_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if phase not in {"plan", "undo"} or self._closed:
            return
        bar = self.run_line.progress_bar
        bar.setRange(0, max(0, total))
        bar.setValue(done)
        name = PureWindowsPath(text).name if text else ""
        now = monotonic()
        if done == 0:
            self._step_started = now
        eta = None
        if self._step_started is not None and 0 < done < total:
            eta = (now - self._step_started) * (total - done) / done
        counted = run_line(done, total, unit="tracks", eta_seconds=eta) if total else ""
        self.run_line.progress_label.setText(" · ".join(part for part in (counted, name) if part))

    def refresh_write_access(self) -> None:
        before = self.notice.isHidden()
        super().refresh_write_access()
        if before != self.notice.isHidden():
            self._update()

    def _update(self) -> None:
        if self._closed:
            return
        stage = self.stage
        busy = self.running_now()
        # Above the readings they would push Pause and Cancel out of a small window.
        settings = (
            stage == "setup"
            or self._changing
            or (self._beside and stage in {"measuring", "paused"})
        )
        show_with_page(self.settings_card, settings)
        self.settings_card.setEnabled(stage in {"setup", "paused", "review"})
        self.latest_button.setVisible(stage == "setup")
        self.latest_button.setEnabled(self._runner.phase != "open")
        self.group_chips.setVisible(self.has_readings)
        self.model.set_ticking(self.has_readings)
        if self.inspector is not None:
            show_with_page(self.inspector, self.has_readings and not self._changing)
        self._update_steps(stage)
        self._update_summary(stage)
        self._update_run_line(stage)
        self._update_bar(stage, busy)
        self.update_view(stage, settings=settings)
        if not self.notice.isHidden():
            self.summary.check_button.setEnabled(False)
            self.bar.apply_button.setEnabled(False)
            self.bar.undo_button.setEnabled(False)
            self.run_line.continue_button.setEnabled(False)
        self.table.empty_state.refresh()
        self.job.label = self._title
        writes = bool(self.write_run)
        if self.job.controls.writes_files != writes:
            self.job.controls = JobControls(
                pause=True, stop=True, continue_after_stop=True, writes_files=writes
            )
        self.job.update(self._followed())
        self.job.say_why_off(self.bar.undo_button)
        if stage != self._shown_stage:
            self._shown_stage = stage
            self.stage_changed.emit(stage)
        self.focus_later()

    def _update_steps(self, stage: Stage) -> None:
        step = {
            "setup": PAGE_SCOPE,
            "measuring": PAGE_CHECK,
            "paused": PAGE_CHECK,
            "review": PAGE_DONE if self._applied else PAGE_REVIEW,
        }.get(stage, PAGE_APPLY)
        stopped = stage in {"paused", "write_paused"}
        # A step behind the page is done only when every track of the scope got its answer.
        open_steps = self.has_readings and not self.reached().whole
        partial = frozenset({PAGE_CHECK, PAGE_REVIEW} if open_steps else ())
        if self._shown_step != (step, stopped, partial):
            self._shown_step = (step, stopped, partial)
            self.steps.set_current(step, stopped=stopped, partial=partial)
        facts = {
            PAGE_SCOPE: self.scope_text(),
            PAGE_APPLY: labels.TOOL_PAGE_FILES(),
            PAGE_DONE: self.undo_fact(),
        }
        if self.has_readings:
            facts[PAGE_CHECK] = labels.TOOL_PAGE_FACT_READ(n=self.measured_count())
            if (ready := self.group_chips.count(self.ready_group)) is not None:
                facts[PAGE_REVIEW] = self._found_fact(ready)
        elif stage in {"measuring", "paused"}:
            facts[PAGE_CHECK] = (
                labels.TOOL_PAGE_FACT_PAUSED()
                if stage == "paused"
                else labels.TOOL_PAGE_FACT_CHECKING()
            )
        if self._applied:
            written = self.changes.keys() | self._no_undo
            facts[PAGE_DONE] = labels.TOOL_PAGE_FACT_DONE(n=len(written))
        self.steps.set_facts(facts)

    def _found_fact(self, ready: int) -> str:
        """ "Nothing found" is for a scope that was measured whole."""

        reached = self.reached()
        left = reached.left.short()
        if not ready and self.changes:
            ready = len(self.changes)
        if ready or reached.total is None:
            found = labels.TOOL_PAGE_FACT_FOUND(n=ready)
            return f"{found} · {left}" if left else found
        return left or labels.TOOL_PAGE_FACT_NOTHING()

    def scope_text(self) -> str:
        """The tracks of the readings, or those that would be measured now."""

        if self.run:
            arguments = self.run.get("arguments")
            request = arguments if isinstance(arguments, dict) else self._measured
            return scope_words(self.request_scope(request))
        return self.tracks.kind.currentText()

    def measured_count(self) -> int:
        """How many tracks were measured."""

        return self.reached().read

    def _measured_when(self) -> str:
        """When the readings were made: they may be older than the songs are now."""

        try:
            ended = datetime.fromisoformat(str(self.run.get("finished_at") or ""))
        except ValueError:
            return ""
        return self.words.when(when=ago(ended))

    def _update_summary(self, stage: Stage) -> None:
        line = self.summary
        # The running step stands in its place.
        show_with_page(line, stage in {"setup", "review", "paused"})
        blocked = self.missing_addon()
        found = self._groups.get(self.group)
        more = bool(
            self.has_readings
            and found
            and found.total is not None
            and len(found.rows) >= found.most
            and len(found.rows) < found.total
        )
        line.load_more_button.setVisible(more)
        line.settings_button.setVisible(bool(self._setting()))
        self.change_button.setVisible(self.has_readings or (stage == "paused" and not self._beside))
        if self.has_readings:
            line.headline_label.setText(self.measured_text(self.measured_count()))
            facts = [self.scope_text(), self._measured_when(), *self.view_facts()]
            facts.append(self.left_words())
            if more and found:
                facts.append(
                    labels.TOOL_MEASURE_LISTED(shown=len(found.rows), n=int(found.total or 0))
                )
            if self._changing and (new := self._problem or (self._counted and self._counted.text)):
                facts = [str(new), self._counted.beside if self._counted else ""]
            line.note_label.setText(" · ".join(fact for fact in facts if fact))
        else:
            counted = self._counted
            line.headline_label.setText(counted.text if counted else self.words.not_yet())
            counting = self._runner.phase == "count" or self._count_timer.isActive()
            line.note_label.setText(
                blocked
                or self._problem
                or (counted.beside if counted else "")
                or (labels.TOOL_MEASURE_COUNTING() if counting else self.words.note())
            )
        again = self.has_readings
        line.check_button.setText(self.words.again() if again else self.words.start())
        line.check_button.setAccessibleName(line.check_button.text())
        line.check_button.setToolTip(blocked or self.words.tip())
        # Measuring again only repeats the work while nothing was changed: the quiet button.
        line.check_button.setVisible(not again or self._changing)
        line.check_button.setEnabled(not blocked and self._can_measure(stage))

    def _can_measure(self, stage: Stage) -> bool:
        if stage not in {"setup", "review", "paused"} or self._problem:
            return False
        counted = self._counted
        if counted is None:
            # The readings on the page were counted when they were made.
            return self.has_readings or stage == "paused"
        return counted.tracks > 0 and not counted.problem

    def _update_run_line(self, stage: Stage) -> None:
        line = self.run_line
        run = self._followed()
        shown = stage not in {"setup", "review"}
        show_with_page(line, shown)
        if not shown:
            return
        titles = {
            "planning": labels.TOOL_PAGE_PLANNING(n=len(self._planned)),
            "writing": labels.TOOL_MEASURE_WRITING(),
            "write_paused": labels.TOOL_MEASURE_WRITE_PAUSED(),
            "undoing": self.words.undoing(),
            "paused": self.words.paused(),
        }
        writes = stage in {"writing", "write_paused", "undoing"}
        note = labels.TOOL_PAGE_RUN_NOTE_WRITES() if writes else labels.TOOL_PAGE_RUN_NOTE()
        if self._stop.is_set() and stage == "planning":
            note = labels.TOOL_PAGE_PLAN_CANCELLING()
        if stage in {"measuring", "writing"}:
            if not self._answers:
                note = labels.TOOL_MEASURE_NO_ANSWER()
            elif isinstance(self._service, ToolServerService):
                note = f"{labels.HOME_RUNNING_SERVER()} · {note}"
        line.set_step(titles.get(stage) or self.measuring_text(), note, writes=writes)
        own = stage in {"planning", "undoing"}
        controls = run.get("controls") or {}
        control = run.get("control")
        active = run.get("status") in {"queued", "running"}
        paused = stage in {"paused", "write_paused"}
        line.pause_button.setVisible(not own and not paused)
        line.pause_button.setEnabled(active and not control and bool(controls.get("pause", True)))
        line.continue_button.setVisible(paused and bool(controls.get("resume", True)))
        line.continue_button.setEnabled(paused and not self._runner.busy)
        line.cancel_button.setEnabled(
            not self._stop.is_set()
            if own
            else control != "cancel" and bool(run) and bool(controls.get("cancel", True))
        )
        if own:
            return  # ``_show_progress`` shows how far it is
        progress = run.get("progress") or {}
        if stage == "measuring" and not progress.get("total"):
            # The count belongs to the chosen settings. It is not a checkpoint
            # or the total the worker will report after collecting the files.
            preparing = labels.TOOL_MEASURE_PREPARING()
            if self._counted and self._counted_for == (self._fresh or self._measured):
                preparing = f"{self._counted.text} · {preparing}"
            line.progress_bar.setRange(0, 0)
            line.progress_label.setText(preparing)
            return
        line.progress_bar.setRange(0, 100)
        line.progress_bar.setValue(
            min(99 if active else 100, round(float(progress.get("percent") or 0)))
        )
        counted = run_line(
            progress.get("done"),
            progress.get("total"),
            unit="tracks",
            eta_seconds=progress.get("eta_seconds"),
            running=active,
        )
        current = progress.get("message")
        name = PureWindowsPath(current).name if active and isinstance(current, str) else ""
        line.progress_label.setText(" · ".join(part for part in (counted, name) if part))

    def _update_bar(self, stage: Stage, busy: bool) -> None:
        bar = self.bar
        rows, chosen = self._tick_counts()
        now = self._now_count(chosen)
        offered = stage == "review" and self._offers_pilot(chosen)
        self.pilot_box.setVisible(offered)
        self.below.setVisible(offered)
        bar.set_selection(
            labels.TOOL_PAGE_CHOSEN(chosen=chosen, total=rows)
            if chosen
            else labels.TOOL_PAGE_NONE_CHOSEN()
        )
        outdated = self._outdated()
        if not self.has_readings:
            why = self.words.first()
        elif stage == "write_paused":
            why = labels.TOOL_PAGE_WHY_PAUSED()
        elif outdated:
            why = outdated
        elif self.listing:
            why = "" if self._list_failed else self.words.listing()
        elif not rows:
            why = self._why_nothing()
        elif not chosen:
            why = labels.TOOL_PAGE_WHY_CHOOSE()
        elif chosen > now and not self._pilot(chosen):
            why = labels.TOOL_PAGE_WHY_LIMIT(limit=self.most_written)
        else:
            why = self.apply_note()
        bar.set_apply(
            self.apply_text(now) if now else labels.TOOL_PAGE_APPLY_BUTTON(),
            why,
            enabled=stage == "review" and bool(now) and not outdated and not self.listing,
        )
        everything = bool(rows) and chosen == rows
        bar.all_button.setText(
            labels.TOOL_PAGE_CHOOSE_NONE() if everything else labels.TOOL_MEASURE_TICK_ALL(n=rows)
        )
        bar.all_button.setVisible(bool(rows))
        bar.all_button.setEnabled(not busy)
        undoable = len(self._undoable())
        bar.done.setVisible(bool(undoable))
        bar.undo_button.setText(labels.TOOL_PAGE_UNDO_COUNT(n=undoable))
        bar.undo_button.setEnabled(stage in {"setup", "review"})

    def _chosen_scope(self) -> object:
        """What stands under Which tracks. None: not said yet."""

        with suppress(ValueError):
            return self.tracks.scope()
        return None

    def _outdated(self) -> str:
        """Why the listed readings are not for what the settings say now ("": they are)."""

        if not self.has_readings:
            return ""
        chosen = self._chosen_scope()
        if chosen not in (self._scope_then, dict(self.request_scope(self._measured))):
            return self.words.other_tracks()
        return self.needs_measuring()

    def _why_nothing(self) -> str:
        reached = self.reached()
        if reached.whole:
            return labels.TOOL_PAGE_WHY_NOTHING()
        if reached.total is None or reached.left.unsolved:
            return labels.TOOL_PAGE_WHY_OPEN()
        if not reached.read:
            return self.words.nothing_read()
        return self.words.nothing_there(n=reached.read)

    def shutdown(self) -> None:
        """The window closes: stop asking. A run goes on by itself or keeps its place."""

        self.job.update({})
        self._closed = True
        self._stop.set()
        self._closing.set()
        for timer in (self._timer, self._count_timer, self._reread_timer):
            timer.stop()
        self._reader.close()
        self._runner.close()


def setting_name(text: str) -> QLabel:
    """The name over a group of settings."""

    label = QLabel(text)
    label.setObjectName("toolPageHeadline")
    label.setWordWrap(True)
    return label


def _button(name: str, text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("actionIcon", "none")
    button.setProperty("kind", "quiet")
    return button


__all__ = [
    "LIVE_ROWS",
    "OTHER_KIND",
    "MeasureCount",
    "MeasurePlan",
    "MeasureReached",
    "MeasureRows",
    "MeasureSteps",
    "MeasureStoppedError",
    "MeasureUndone",
    "MeasureWords",
    "MeasureWritten",
    "MeasuringPage",
    "beside_the_tags",
    "run_items",
    "setting_name",
    "submit_run",
    "undo_left_words",
    "writer",
]
