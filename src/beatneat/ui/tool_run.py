"""The five steps every tool uses (0.8.9, Activity and Tools): one reusable page.

Every converted tool fills in the same page (``ToolRunPage``) through a ``ToolAdapter``:

1. **Audit** (read-only, off the GUI thread): what the tool read and when it last ran;
2. **Review results**: a table where the user chooses which rows to change, with "Why this"
   and "Needs your choice" rows (unchecked until the user decides);
3. **Preview**: the tool plans exactly the chosen changes and nothing is written;
4. **Apply…**: disabled until a preview has run for the current choice; it asks once through the
   one structured write confirmation (``ui/write_confirmation.py``) and writes through the
   tool's existing transaction (backup, verification, journal, Undo);
5. **Undo if needed**: the tool's own Undo, after the same structured confirmation.

A step indicator (``toolRunSteps``) shows where the user is. "More about this tool" opens its
Help topic; a tool that still has a window of its own also shows "Open the full tool".

0.8.58: a tool that writes nothing declares ``writes = False`` and gets three
steps on the same rail, **Choose what to check** (its filters and options), **Run** (the read,
with its progress, Pause, Continue and Cancel) and **Results** (the table, the selected row in full
and the Results tab), with no check boxes, Preview, Apply or Undo. ``step_names`` gives a tool's
steps from that declaration; the Research page and the read-only tool windows show the same three.

0.8.36 (part RD): the page carries what the tools' own windows kept
apart, so the Artist names, Release IDs and Credits windows retired. A tool's adapter may declare
(every one optional, read with ``getattr``):

* ``filters`` (``ToolFilter``): a text box or a choice on the filter row. The audit reads them
  (``takes_query``), or a ``live`` filter narrows the listed rows at once (``match``);
* ``options`` (``ToolOption``): check boxes the audit or the preview reads; ``adjust_rows``
  re-derives the listed rows when one changes, and a change makes the preview stale;
* ``actions`` (``ToolAction``): its More menu, actions that read or save a decision and never
  write a file (``run_action``), for the selected row or for the tool;
* ``free_choice``: "Use another value…" also offers a typed value;
* ``has_details`` / ``details_text(row)``: additional detail beside the results;
* ``pages``: an audit that found more than a page offers "Load more" (the next page, appended).

The outcomes carry ``lines`` for the "Results" tab: what the audit summed up, what a write did
file by file, what an action read. The results table says what an empty table means
(``attach_empty_state``). Reads run off the GUI thread with progress; a write blocks the window
from closing until it ends. Nothing here talks to the database: adapters call the shared
automation service, the same operations as the HTTP API, MCP and the CLI.

0.8.37 (part RD2, 6A stage 2): the windows of comment frames, duplicate copies, Plex artist items
and duplicate albums retired too, so the page also carries:

* **write actions** (``ToolAction.writes``): a tool's second kind of change (Merge duplicate Plex
  items, Repair playlists) in its More menu, drawn in ``write-text`` (a removal in ``danger``).
  The adapter's ``run_action`` plans it (a ``PreviewOutcome``), the page asks the one structured
  confirmation, and ``apply_action`` writes it; it acts on the checked rows (``on_checked``) or
  on the tool;
* ``apply_kind`` / ``apply_text`` / ``undo_text``: a tool that moves files to the Recycle Bin
  (duplicate copies) has the red removal button ("Remove copies…") and "Restore…";
* ``row_paths(row)``: the files of a row that is a group (a duplicate group's copies), for the
  track menu;
* an **origin**: a tool opened from another workspace (Duplicates > More) goes back there
  ("Back to Duplicates").

An adapter with ``build_picture_panel(page)`` places its picture review beside the table.
The panel presents audit results already held in memory and can revise the page's local choices
through ``update_review_rows``. Reviewing a different picture invalidates the old preview.

0.8.61 (Missing albums, a read-only report) adds three optional members:

* ``found_in(rows)``: what the listed rows count as found after a Pause, a Stop or a Continue
  (by default the rows that can be changed, which a read-only report has none of);
* ``continue_replaces``: a Continue returns the whole list so far, which replaces the listed
  rows instead of being added to them;
* ``fill_in_batches``: a long list fills ``FILL_BATCH`` rows per event-loop turn.

0.8.62: an adapter's ``progress_unit`` names what its progress counts ("X of Y files done"; by
default items).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal, Protocol, cast

import shiboken6
from PySide6.QtCore import QCollator, QObject, QPoint, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import ScopeProgress, job_line
from beatneat.db.engine import SessionFactory
from beatneat.messages import current_catalog, display_date, using_catalog, viewing_draft
from beatneat.ui import review_messages as labels
from beatneat.ui import tool_run_labels as display
from beatneat.ui.action_availability import ask_at_click, report_blocker, set_action_blocker
from beatneat.ui.action_icons import install_menu_painting, mark_write_action, set_action_icon
from beatneat.ui.audit_controls import AuditRun
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.job_choices import ask_cancel, cancel_question, start_choice
from beatneat.ui.page_controls import PageControls
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_fit import TableFit, fit_table, fitter_for
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    SortableHeaderView,
    attach_empty_state,
    table_column_ids,
)
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.window_jobs import ITEM_LOOP, JobControls, WindowJob
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

STEP_NAMES: Final = ("Audit", "Review results", "Preview", "Apply", "Undo if needed")
STEP_AUDIT, STEP_REVIEW, STEP_PREVIEW, STEP_APPLY, STEP_UNDO = range(5)
# 0.8.58: a tool that writes nothing has no Preview, Apply or Undo to show, so it
# uses three steps on the same rail. A tool declares it with ``writes = False``.
READ_ONLY_STEP_NAMES: Final = ("Choose what to check", "Run", "Results")
STEP_CHOOSE, STEP_RUN, STEP_RESULTS = range(3)


def _worker_presentation(adapter: object) -> AbstractContextManager[None]:
    """Capture a catalog on the GUI thread only for adapters that build display text.

    Service factories run outside the scope. Tools that render original rows on the GUI
    thread keep their English worker context, as do the messages copied to the support log.
    """
    if getattr(adapter, "key", None) in {
        "cover_only",
        "folder_art",
        "credits",
        "comment_frames",
        "missing_albums",
        "backup_compare",
        "rolled_back_approvals",
    }:
        return using_catalog(current_catalog())
    return nullcontext()


def tool_writes(tool: object) -> bool:
    """Whether a tool (an adapter, or a ``ToolEntry``) declares that it writes; the default."""

    return bool(getattr(tool, "writes", True))


def step_names(*, writes: bool, undo: bool = True) -> tuple[str, ...]:
    """The steps a tool shows: the five of a tool that writes, else the three read-only ones.
    0.9.8: a tool whose change has no Undo of its own (``has_undo`` False: a restore from backup
    copies, a Plex merge, a server refresh) shows no Undo step."""

    if not writes:
        return READ_ONLY_STEP_NAMES
    return STEP_NAMES if undo else STEP_NAMES[:STEP_UNDO]


_ROW_KEY_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 10
# 0.8.15: a tool's results fit the step's width (ui/table_fit.py): every column after the
# check box shares it (the first two, the names, twice as much), at least six characters wide.
RESULTS_FIT: Final = TableFit(
    elastic={column: 6 for column in range(1, 32)}, weights={1: 2.0, 2: 2.0}
)
# 0.8.36 (V-12): running text on the page stays near 65 characters wide.
TEXT_WIDTH: Final = 640
# The Results tab keeps this many lines (the windows' logs kept 3,000-5,000).
LOG_LINES: Final = 5_000
# 0.8.61: an adapter with ``fill_in_batches`` fills its results this many rows per event-loop
# turn (about 55 ms per 1,000 rows, so a turn stays well under 50 ms).
FILL_BATCH: Final = 250
WRITE_FOOTNOTE: Final = labels.TOOL_RUN_WRITE_FOOTNOTE.text
READ_ONLY_FOOTNOTE: Final = labels.TOOL_RUN_READ_FOOTNOTE.text


# Presentation only. Filtering, selection, support output and commands use the original row.
RowText = tuple[tuple[str, ...], str, str]


@dataclass(frozen=True, slots=True)
class ToolRow:
    """One result of an audit: what it would change and why."""

    key: str
    cells: tuple[str, ...]
    why: str
    needs_choice: bool = False
    selectable: bool = True
    # 0.9.8: the row starts unchecked although nothing waits for a choice (a tool that previews
    # the one row the person picks: "needs your choice" would be said of every row).
    starts_unchecked: bool = False
    tooltip: str = ""
    # Other values the user can choose for this row ("change"); empty when none.
    choices: tuple[str, ...] = ()
    payload: Any = field(default=None, compare=False)
    display_text: Callable[[ToolRow], RowText] | None = field(
        default=None, compare=False, repr=False
    )

    def text_for_display(self) -> RowText:
        if self.display_text is not None and viewing_draft():
            return self.display_text(self)
        return self.cells, self.why, self.tooltip


@dataclass(frozen=True, slots=True)
class AuditOutcome:
    """What an audit found."""

    rows: tuple[ToolRow, ...]
    headline: str
    read_note: str
    found: int
    more_available: bool = False
    # 0.8.20: the audit ended early (Pause or Cancel): what it read so far, the
    # first item it did not read (where a Continue goes on) and how many items it reads in all.
    cancelled: bool = False
    next_offset: int | None = None
    read: int = 0
    total: int = 0
    # 0.8.36: what the audit sums up, for the Results tab (counts by class or status, sources
    # that could not be read).
    lines: tuple[str, ...] = ()
    # A previous journaled write that this tool can still undo.
    recent_undo: ApplyOutcome | None = None
    # 0.8.61: why the audit stopped when nobody asked it to (a provider that did not
    # answer); the page shows it beside Stopped.
    stop_reason: str = ""
    # The badge and support record keep the original result. Only the page renders this pair.
    display_summary: Callable[[], tuple[str, str]] | None = field(
        default=None, compare=False, repr=False
    )


@dataclass(frozen=True, slots=True)
class PreviewOutcome:
    """A planned write: its one confirmation, or why nothing can be written."""

    spec: WriteConfirmationSpec | None
    count: int
    message: str
    context: Any = field(default=None, compare=False)
    lines: tuple[str, ...] = ()
    # Only the two cache/scan requests below can run without a question.
    refresh_operation: str = ""


@dataclass(frozen=True, slots=True)
class _BoundToolPreview:
    result: PreviewOutcome
    service: Any = field(repr=False)


@dataclass(frozen=True, slots=True)
class ApplyOutcome:
    """What a write did, and the operation its Undo takes."""

    message: str
    undo_operation_id: str | None
    count: int = 0
    problems: tuple[str, ...] = ()
    # 0.8.36: what the write did file by file (renamed, failed, merged), for the Results tab.
    lines: tuple[str, ...] = ()
    # 0.8.37: what the adapter's Undo confirmation names (the copies a removal took away).
    context: Any = field(default=None, compare=False)
    paused: bool = False


@dataclass(frozen=True, slots=True)
class _UndoReview:
    adapter: Any
    outcome: ApplyOutcome
    service: Any = field(repr=False)
    preview: PreviewOutcome


@dataclass(frozen=True, slots=True)
class ToolFilter:
    """A filter on the page's filter row (0.8.36): a text box or a choice.

    The audit reads it (an adapter with ``takes_query``), so a change applies at the next audit
    (Enter in a text box audits); a ``live`` filter narrows the listed rows at once instead
    (``match(row, value)``)."""

    key: str
    label: str
    kind: Literal["text", "choice"] = "text"
    placeholder: str = ""
    tooltip: str = ""
    # A choice's (words, value) pairs; the first is the default.
    choices: tuple[tuple[str, Any], ...] = ()
    live: bool = False
    match: Callable[[ToolRow, str], bool] | None = field(default=None, compare=False)
    # A saved device can be named exactly like one of the built-in commands.
    choices_are_data: bool = False


@dataclass(frozen=True, slots=True)
class ToolOption:
    """A check box on the page (0.8.36) that the audit or the preview reads."""

    key: str
    label: str
    tooltip: str
    default: bool = False


@dataclass(frozen=True, slots=True)
class ToolAction:
    """One entry of a tool's More menu (0.8.36): it reads, or saves a decision; it never writes
    a file (writes go through Preview and Apply…). 0.8.37: a write action (``writes``) plans a
    tool's second kind of change and writes it only after the structured confirmation."""

    key: str
    label: str
    tooltip: str
    # The progress line while it runs.
    progress_text: str = "Reading…"
    # It acts on the selected row (else on the tool).
    needs_row: bool = False
    # Whether it applies to that row (None: to every row).
    applies: Callable[[ToolRow], bool] | None = field(default=None, compare=False)
    # 0.8.37 (6A stage 2): a write action ("write", or "remove" for a move to the Recycle Bin):
    # ``run_action`` returns a PreviewOutcome, the page asks its confirmation, ``apply_action``
    # writes. Drawn in write-text (danger for a removal).
    # A "change" also confirms and runs protected, but only updates a library.
    writes: Literal["", "write", "remove", "change"] = ""
    # It acts on the checked rows it applies to (else on the selected row or the tool).
    on_checked: bool = False
    # An explicit action on all visible results, independent of the primary write choices.
    on_listed: bool = False
    # 0.9.8: it only reads (a list, a journal, an export to a file the person chooses; no
    # decision is saved): it runs on the page's read service, also in a read-only window. Any
    # other action needs writing, and in a read-only window its click asks to switch to writing.
    reads_only: bool = False

    def __post_init__(self) -> None:
        if self.reads_only and self.writes:
            # 0.9.8: an action that writes never runs on the read service.
            raise ValueError(f"The {self.key} action cannot both write and only read.")


@dataclass(frozen=True, slots=True)
class ActionOutcome:
    """What an action (or an Undo) did: the message, lines for the Results tab, and whether
    the rows changed (the page audits again)."""

    message: str
    lines: tuple[str, ...] = ()
    reaudit: bool = False
    keep_undo: bool = False


class ToolAdapter(Protocol):
    """One tool's part of the five steps: its words and its service calls.

    The optional members (0.8.36) are described in the module: ``filters``, ``options``,
    ``actions``, ``run_action``, ``free_choice``, ``has_details`` / ``details_text``,
    ``adjust_rows``, ``pages``, ``takes_query``, ``resumable`` and ``has_full_tool``; 0.8.37:
    ``apply_action``, ``apply_kind``, ``apply_text``, ``undo_text`` and ``row_paths``.
    Picture tools supply ``build_picture_panel(page)``."""

    key: str
    name: str
    description: str
    help_topic: str
    columns: tuple[str, ...]
    why_column: str
    noun: str
    # The audit stops early when asked (its operation takes ``is_cancelled``).
    cancellable: bool

    def audit(
        self, service: Any, progress: Progress, is_cancelled: Callable[[], bool]
    ) -> AuditOutcome: ...

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome: ...

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome: ...

    def undo(self, service: Any, operation_id: str) -> str | ActionOutcome: ...

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec: ...

    def choose(self, service: Any, row: ToolRow, value: str) -> str: ...


class ToolPicturePanel(QWidget):
    """A selected result and optional table decoration, using only data from the audit."""

    results_fit = RESULTS_FIT

    def release(self) -> None:
        """Release controls scoped outside this widget before the page replaces it."""

    def show_row(self, row: ToolRow | None) -> None:
        raise NotImplementedError

    def decorate_row(self, row: ToolRow, cells: Sequence[QTableWidgetItem]) -> None:
        """Optional thumbnails or other decorations for the check, value and Why cells."""


def tool_results_with_detail(table: QTableView) -> QSplitter:
    """Show the selected result beside a tool's table without reading beyond its model."""

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.addWidget(table)
    details = QPlainTextEdit()
    details.setObjectName("toolRunDetails")
    details.setAccessibleName(labels.TOOL_RUN_SELECTED_DETAIL())
    details.setReadOnly(True)
    details.setPlaceholderText(labels.TOOL_RUN_SELECT_ROW())
    splitter.addWidget(details)
    splitter.setStretchFactor(0, 2)
    splitter.setStretchFactor(1, 1)
    splitter.setSizes([800, 400])

    def show_selected() -> None:
        model, selection = table.model(), table.selectionModel().selectedRows()
        if model is None or not selection:
            details.clear()
            return
        facts = []
        for column in range(model.columnCount()):
            value = model.data(model.index(selection[0].row(), column))
            header = model.headerData(column, Qt.Orientation.Horizontal)
            if value:
                facts.append(f"{header}\n{value}")
        details.setPlainText("\n\n".join(facts))

    table.selectionModel().selectionChanged.connect(show_selected)
    return splitter


class StepIndicator(QFrame):
    """Show the steps of a workflow with the current step marked."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        names: tuple[str, ...] = STEP_NAMES,
        write_step: str | None = None,
        write_description: str = "Changes files.",
    ) -> None:
        super().__init__(parent)
        self._write_description = write_description
        self.names: tuple[str, ...] = ()
        self.setAccessibleName(labels.TOOL_RUN_STEPS())
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self._cards: list[QFrame] = []
        self.labels: list[QLabel] = []
        self.marks: list[QLabel] = []
        self.current = STEP_AUDIT
        self.set_names(names, write_step=write_step)

    def set_names(self, names: tuple[str, ...], *, write_step: str | None = None) -> None:
        """0.8.58: show another set of steps (a read-only tool's three), at its first step."""

        if names == self.names:
            self.set_write_step(write_step)
            self.set_current(STEP_AUDIT)
            return
        for card in self._cards:
            self._layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.names = names
        self._cards, self.labels, self.marks = [], [], []
        for name in self.names:
            card = QFrame()
            card.setObjectName("toolRunStepCard")
            card.setProperty("writes", name == write_step)
            self._cards.append(card)
            row = QHBoxLayout(card)
            row.setContentsMargins(8, 6, 8, 6)
            row.setSpacing(6)
            mark = QLabel()
            mark.setObjectName("toolRunStepMark")
            mark.setProperty("typeStyle", "label")
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setMinimumWidth(16)
            self.marks.append(mark)
            row.addWidget(mark)
            label = QLabel()
            label.setObjectName("toolRunStep")
            label.setProperty("typeStyle", "label")
            self.labels.append(label)
            row.addWidget(label, 1)
            self._layout.addWidget(card, 1)
        self.set_current(STEP_AUDIT)

    def set_write_step(self, name: str | None) -> None:
        for card, step in zip(self._cards, self.names, strict=True):
            card.setProperty("writes", step == name)
        self.set_current(self.current)

    def set_current(self, step: int) -> None:
        self.current = step
        for index, (label, name) in enumerate(zip(self.labels, self.names, strict=True)):
            state = "done" if index < step else "now" if index == step else "todo"
            mark = self.marks[index]
            if state == "done":
                # A painted check: every font and platform draws it the same.
                mark.setText("")
                set_action_icon(mark, "check", size=16)
            else:
                mark.setPixmap(QPixmap())
                mark.setText(str(index + 1))
            card = self._cards[index]
            card.setProperty("step", state)
            mark.setProperty("step", state)
            title = display.step_name(name)
            label.setText(title)
            label.setProperty("step", state)
            spoken = {
                "done": labels.TOOL_RUN_STEP_DONE,
                "now": labels.TOOL_RUN_STEP_NOW,
                "todo": labels.TOOL_RUN_STEP_TODO,
            }[state](stage=index + 1, name=title)
            if card.property("writes"):
                spoken += f". {display.step_name(self._write_description)}"
            label.setAccessibleName(spoken)
            for widget in (card, label, mark):
                style = widget.style()
                if style is not None:
                    style.unpolish(widget)
                    style.polish(widget)
        self.setAccessibleDescription(
            labels.TOOL_RUN_STEP_POSITION(
                stage=step + 1, total=len(self.names), name=display.step_name(self.names[step])
            )
        )


def ago(moment: datetime | None, now: datetime | None = None) -> str:
    """'just now', '2 min ago', '3 h ago', '4 days ago', '2 weeks ago'."""

    if moment is None:
        return ""
    current = now or datetime.now(UTC)
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    seconds = max(0, int((current - aware).total_seconds()))
    if seconds < 60:
        return labels.TOOL_RUN_NOW()
    if seconds < 3600:
        return labels.TOOL_RUN_MINUTES(minutes=seconds // 60)
    if seconds < 86400:
        return labels.TOOL_RUN_HOURS(hours=seconds // 3600)
    days = seconds // 86400
    if days < 14:
        return labels.TOOL_RUN_DAYS(n=days)
    weeks = days // 7
    if weeks < 9:
        return labels.TOOL_RUN_WEEKS(n=weeks)
    if viewing_draft():
        return display_date(aware.astimezone().date())
    return aware.astimezone().strftime("%Y-%m-%d")


def _ask(parent: QWidget, title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text) == QMessageBox.StandardButton.Yes


def _ask_text(parent: QWidget, title: str, label: str, current: str) -> str | None:
    """A typed value (Use another value… > Type another…), or None when cancelled."""

    text, accepted = QInputDialog.getText(parent, title, label, QLineEdit.EchoMode.Normal, current)
    return text.strip() if accepted and text.strip() else None


def _plural(count: int, noun: str, many: str | None = None) -> str:
    return f"{count:,} {noun if count == 1 else (many or noun + 's')}"


# Names that keep their capital at the start of an action ("Plex posters…").
_PROPER_NAMES: Final = frozenset({"Plex", "Kodi", "JRiver", "MusicBrainz", "Various"})


def _action_verb(label: str) -> str:
    """A More action's label as the question names it ("To merge duplicate items, ...")."""

    first = label.split(" ", 1)[0]
    return label if first in _PROPER_NAMES else label[:1].lower() + label[1:]


def _starts_checked(row: ToolRow) -> bool:
    return not (row.needs_choice or row.starts_unchecked)


def _drop_object(target: QObject, *_args: object) -> None:
    if shiboken6.isValid(target):
        shiboken6.delete(target)


class _ToolRunJob(WindowJob[QObject]):
    """The strip controls for a job whose worker exits at a Pause boundary.

    0.8.61: Pause, Continue and Cancel; the page keeps its own state. Cancel here has asked
    already (the shared bar asks), so ``on_cancel`` cancels without asking again."""

    def pause(self) -> bool:
        if not self.can_pause() or self.on_pause is None:
            return False
        self.on_pause()
        return True

    def can_stop(self) -> bool:
        return self.can_pause()

    def stop(self) -> bool:
        return self.pause()

    def can_cancel(self) -> bool:
        if not self.controls.stop or self.on_cancel is None or self.state == "cancelling":
            return False
        return bool(self.busy is not None and self.busy()) or self.can_continue()

    def cancel(self) -> bool:
        if not self.can_cancel() or self.on_cancel is None:
            return False
        self.on_cancel()
        return True

    def can_continue(self) -> bool:
        return self.continue_ready is not None and self.continue_ready()

    def continue_(self) -> bool:
        return self.can_continue() and self.on_continue is not None and self.on_continue()


def bind_tool_keys(page: QWidget, back: QPushButton, *actions: QPushButton) -> None:
    escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), page)
    escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    escape.setAutoRepeat(False)
    escape.activated.connect(back.click)
    for button in actions:
        enter = QShortcut(button)
        enter.setKeys([QKeySequence(Qt.Key.Key_Return), QKeySequence(Qt.Key.Key_Enter)])
        enter.setContext(Qt.ShortcutContext.WidgetShortcut)
        enter.setAutoRepeat(False)
        enter.activated.connect(button.click)


class ToolRunPage(QWidget):
    """The five-step page one tool fills in."""

    back_requested = Signal()
    help_requested = Signal(str)
    full_tool_requested = Signal(str)
    # (tool key, found, headline): an audit finished (the list's badge follows it).
    audited = Signal(str, int, str)
    # A write or an Undo finished (Activity and the window refresh).
    wrote = Signal(str)
    # 0.8.34 (part SB): the page's step started (True) or ended (False).
    busy_changed = Signal(bool)

    def __init__(
        self,
        service_factory: Callable[[], Any],
        *,
        write_service_factory: Callable[[], Any] | None = None,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        ask: Callable[[QWidget, str, str], bool] = _ask,
        ask_text: Callable[[QWidget, str, str, str], str | None] = _ask_text,
        parent: QWidget | None = None,
        session_factory: SessionFactory | None = None,
        write_blocker: Callable[[str, Callable[[], None]], str | None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("toolRunPage")
        self._service_factory = service_factory
        # 0.9.8 (owner ruling of 0.9.7): why a step that writes can't run in this window now
        # (``write_blocker(action, retry)``; None: it can). A read-only reason asks, at the click,
        # whether to switch this window to writing; once it writes, ``retry`` clicks again.
        self._page_write_blocker = write_blocker
        self._session_factory = session_factory
        self._result_layout: PersistentTableBehavior | None = None
        self._result_page = 0
        self._result_page_size = 250
        self._result_rows_available = 0
        self._result_count_known = False
        self._result_cap = False
        self._write_service_factory = write_service_factory or service_factory
        self._confirm = confirm
        # 0.8.20: Pause, Continue and Cancel of the audit (ui/audit_controls).
        self._ask = ask
        # 0.8.36: a typed value (a tool's ``free_choice``).
        self._ask_text = ask_text
        # 0.8.36 (6A): the filter row's widgets, the options' check boxes, each row's check
        # (kept while a live filter hides it), where Load more goes on, and what the last
        # audit summed up (the empty table's sentence).
        self._filter_widgets: dict[str, QLineEdit | QComboBox] = {}
        self._option_boxes: dict[str, QCheckBox] = {}
        self._checks: dict[str, bool] = {}
        self._next_page: int | None = None
        self._audit_summary: tuple[str, str] | None = None
        self._audit_found = 0
        self._previewed_options: tuple[tuple[str, bool], ...] = ()
        self._refresh = True
        self.audit_run = AuditRun()
        # 0.8.22: the running step's progress against its scope, and its ETA.
        self._scope = ScopeProgress()
        self._audit_scope: ScopeProgress | None = None
        self._apply_scope: ScopeProgress | None = None
        self._apply_cancelled = False
        self.adapter: ToolAdapter | None = None
        self.picture_panel: ToolPicturePanel | None = None
        self._rows: tuple[ToolRow, ...] = ()
        self._rows_by_key: dict[str, ToolRow] = {}
        # 0.8.61: which table fill a batch belongs to (``fill_in_batches``).
        self._fill_generation = 0
        self._filling = False
        self._preview: PreviewOutcome | None = None
        self._preview_service: Any = None
        self._previewed_keys: tuple[str, ...] = ()
        self._previewed_query: dict[str, Any] | None = None
        self._undo_operation: str | None = None
        self._applied: ApplyOutcome | None = None
        self._audited_at: datetime | None = None
        self._writing = False
        # 0.8.58: the open tool's declaration (``writes``): False shows the three read-only steps.
        self._writes = True
        self._closed = False
        self._cancel = threading.Event()
        self._resuming = False
        self._waiting_for: str | None = None
        # 0.8.37 (6A stage 2): the workspace a tool was opened from (None: Tools), and the key
        # of the More action that runs.
        self._origin: str | None = None
        self._runner_action = ""
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        self._runner.busy_changed.connect(self.busy_changed)
        self.job = _ToolRunJob(
            "tool_workflow",
            label="Tools",
            unit="items",
            busy=lambda: self.busy,
            on_pause=self.pause,
            on_stop=self.pause,
            on_continue=self._continue_job,
            continue_ready=self._can_continue,
            on_cancel=self._cancel_now,
            progress=self._scope,
        )

        # 0.8.36 (part RD, V-04): the page scrolls when a short window cannot hold it whole,
        # instead of squeezing its description and results until their words are cut.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("toolRunScroll")
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.page_scroll)
        body = QWidget()
        body.setObjectName("toolRunBody")
        self.page_scroll.setWidget(body)
        layout = QVBoxLayout(body)
        self._body_layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        header = QVBoxLayout()
        header.setSpacing(4)
        self.back_button = QPushButton(labels.TOOL_RUN_BACK())
        self.back_button.setObjectName("toolRunBackButton")
        self.back_button.setProperty("kind", "quiet")
        self.back_button.setProperty("actionIcon", "none")
        self.back_button.setAccessibleName(labels.TOOL_RUN_BACK())
        self.back_button.clicked.connect(self._back)
        header.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.title_label = QLabel()
        self.title_label.setObjectName("toolRunTitle")
        self._title_row = QHBoxLayout()
        self._title_row.addWidget(self.title_label, 1)
        header.addLayout(self._title_row)
        description_row = QHBoxLayout()
        self._description_row = description_row
        self.description_label = QLabel()
        self.description_label.setObjectName("toolRunDescription")
        self.description_label.setWordWrap(True)
        self.description_label.setMaximumWidth(TEXT_WIDTH)
        # 0.8.36 (part RD, V-04): its whole height, always (a short window squeezed it).
        description_policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        description_policy.setHeightForWidth(True)
        self.description_label.setSizePolicy(description_policy)
        description_row.addWidget(self.description_label, 1)
        self.help_button = QPushButton(labels.TOOL_RUN_HELP())
        self.help_button.setObjectName("toolRunHelpButton")
        self.help_button.setProperty("kind", "quiet")
        self.help_button.setProperty("actionIcon", "none")
        self.help_button.clicked.connect(
            lambda: self.help_requested.emit(self.adapter.help_topic if self.adapter else "")
        )
        description_row.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignTop)
        self.full_tool_button = QPushButton(labels.TOOL_RUN_FULL())
        self.full_tool_button.setObjectName("toolRunFullToolButton")
        self.full_tool_button.setProperty("kind", "quiet")
        self.full_tool_button.setProperty("actionIcon", "none")
        self.full_tool_button.setToolTip(labels.TOOL_RUN_FULL_TIP())
        self.full_tool_button.clicked.connect(
            lambda: self.full_tool_requested.emit(
                str(getattr(self.adapter, "full_tool_key", self.adapter.key))
                if self.adapter
                else ""
            )
        )
        description_row.addWidget(self.full_tool_button, 0, Qt.AlignmentFlag.AlignTop)
        header.addLayout(description_row)
        # 0.8.34 (part SB): another tool asked for while this one runs or stops opens when it
        # ends; this line says so (before, Tools showed the busy tool without a word).
        self.waiting_label = QLabel()
        self.waiting_label.setObjectName("toolRunWaiting")
        self.waiting_label.setProperty("typeStyle", "caption")
        self.waiting_label.setWordWrap(True)
        self.waiting_label.hide()
        header.addWidget(self.waiting_label)
        layout.addLayout(header)

        self.steps = StepIndicator(write_step="Apply")
        self.steps.setObjectName("toolRunSteps")
        layout.addWidget(self.steps)

        headline_row = QHBoxLayout()
        headline_row.setSpacing(12)
        self.headline_label = QLabel()
        self.headline_label.setObjectName("toolRunHeadline")
        self.headline_label.setProperty("typeStyle", "bodyStrong")
        headline_row.addWidget(self.headline_label)
        self.note_label = QLabel()
        self.note_label.setObjectName("toolRunNote")
        self.note_label.setProperty("typeStyle", "caption")
        self.note_label.setWordWrap(True)
        headline_row.addWidget(self.note_label, 1)
        self.audit_button = QPushButton(labels.TOOL_RUN_AUDIT())
        self.audit_button.setObjectName("toolRunAuditButton")
        self.audit_button.setProperty("actionIcon", "none")
        self.audit_button.setToolTip(labels.TOOL_RUN_AUDIT_TIP())
        self.audit_button.clicked.connect(self.restart_or_audit)
        self.continue_button = QPushButton(labels.TOOL_RUN_CONTINUE())
        self.continue_button.setObjectName("toolRunContinueButton")
        self.continue_button.setProperty("actionIcon", "none")
        self.continue_button.setToolTip(labels.TOOL_RUN_CONTINUE_TIP())
        self.continue_button.clicked.connect(self.continue_audit)
        self.continue_button.hide()
        # 0.8.36 (6A): an audit that found more than a page reads the next one.
        self.load_more_button = QPushButton(labels.TOOL_RUN_MORE_RESULTS())
        self.load_more_button.setObjectName("toolRunLoadMoreButton")
        self.load_more_button.setProperty("actionIcon", "none")
        self.load_more_button.setToolTip(labels.TOOL_RUN_MORE_RESULTS_TIP())
        self.load_more_button.clicked.connect(self.load_more)
        self.load_more_button.hide()
        headline_row.addWidget(self.load_more_button)
        layout.addLayout(headline_row)

        self.message_label = QLabel()
        self.message_label.setObjectName("toolRunMessage")
        self.message_label.setWordWrap(True)
        self.message_label.hide()
        layout.addWidget(self.message_label)

        # 0.8.36 (6A): the tool's filters (an audit reads them; a live one narrows the list).
        self.filters_row = QWidget()
        self.filters_row.setObjectName("toolRunFilters")
        self._filters_layout = QHBoxLayout(self.filters_row)
        self._filters_layout.setContentsMargins(0, 0, 0, 0)
        self._filters_layout.setSpacing(8)
        self.filters_row.hide()
        layout.addWidget(self.filters_row)

        self.options_row = QWidget()
        self.options_row.setObjectName("toolRunOptions")
        self._options_layout = QHBoxLayout(self.options_row)
        self._options_layout.setContentsMargins(0, 0, 0, 0)
        self._options_layout.setSpacing(16)
        self.options_row.hide()
        layout.addWidget(self.options_row)

        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("toolRunProgress")
        self.progress_bar.setAccessibleName(labels.TOOL_RUN_PROGRESS())
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMaximumHeight(8)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_label = QLabel()
        self.progress_label.setObjectName("toolRunProgressText")
        self.progress_label.setProperty("typeStyle", "caption")
        progress_row.addWidget(self.progress_label, 2)
        self.pause_button = QPushButton(labels.TOOL_RUN_PAUSE())
        self.pause_button.setObjectName("toolRunPauseButton")
        self.pause_button.setProperty("actionIcon", "none")
        self.pause_button.setToolTip(labels.TOOL_RUN_PAUSE_TIP())
        self.pause_button.clicked.connect(self.pause)
        progress_row.addWidget(self.pause_button)
        # 0.8.61: Pause, Continue and Cancel (no Stop); Cancel asks first.
        self.cancel_button = QPushButton(labels.TOOL_RUN_CANCEL())
        self.cancel_button.setObjectName("toolRunCancelButton")
        self.cancel_button.setProperty("actionIcon", "none")
        self.cancel_button.setAccessibleName(labels.TOOL_RUN_CANCEL_JOB())
        self.cancel_button.setToolTip(labels.TOOL_RUN_CANCEL_TIP())
        self.cancel_button.clicked.connect(self.cancel)
        progress_row.addWidget(self.continue_button)
        progress_row.addWidget(self.cancel_button)
        self.progress_box = QWidget()
        self.progress_box.setObjectName("toolRunProgressBox")
        self.progress_box.setLayout(progress_row)
        self.progress_box.hide()
        layout.addWidget(self.progress_box)

        self.table = QTableWidget(0, 1)
        self.table.setObjectName("toolRunTable")
        self.table.setAccessibleName(labels.TOOL_RUN_AUDIT_RESULTS())
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        # Like every table: each header sorts and each column resizes by dragging its edge.
        self.table.setHorizontalHeader(SortableHeaderView(self.table))
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().sortIndicatorChanged.connect(self._result_sort_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._row_menu)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        # 5A (0.8.36): an empty table says why, with the next step.
        self.empty_state = attach_empty_state(
            self.table,
            self._empty_text,
            action_text=self._empty_action_text,
            action=self._empty_action,
        )
        # The table deletes its own model with itself, and that model resets as it goes: the
        # empty state is dropped first (``destroyed`` comes before the table's children go), so
        # it never asks a table that is being deleted for its rows.
        self.table.destroyed.connect(partial(_drop_object, self.empty_state))
        # The selected row stays beside its table. The results log is a separate pane below.
        self.lower_tabs = QTabWidget()
        self.lower_tabs.setObjectName("toolRunLowerTabs")
        self.lower_tabs.setDocumentMode(True)
        self.details = QPlainTextEdit()
        self.details.setObjectName("toolRunDetails")
        self.details.setAccessibleName(labels.TOOL_RUN_SELECTED_DETAIL())
        self.details.setReadOnly(True)
        self.details.setPlaceholderText(labels.TOOL_RUN_SELECT_ROW())
        self.log = QPlainTextEdit()
        self.log.setObjectName("toolRunLog")
        self.log.setAccessibleName(labels.TOOL_RUN_HISTORY())
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(LOG_LINES)
        self.lower_tabs.addTab(self.log, labels.TOOL_RUN_RESULTS())
        self.lower_tabs.hide()
        # V-04: in a short window the details give way first; the results keep three rows.
        self.lower_tabs.setMinimumHeight(1)
        self.table.setMinimumHeight(120)
        self.results_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.results_splitter.setObjectName("toolRunResultsSplitter")
        self.results_splitter.setChildrenCollapsible(False)
        self.results_splitter.addWidget(self.table)
        self.results_splitter.addWidget(self.details)
        self.results_splitter.setStretchFactor(0, 2)
        self.results_splitter.setStretchFactor(1, 1)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setObjectName("toolRunSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.results_splitter)
        self.splitter.addWidget(self.lower_tabs)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        layout.addWidget(self.splitter, 1)
        self.results_pager = PageControls()
        self.results_pager.page_requested.connect(self._show_result_page)
        self.results_pager.page_size_changed.connect(self._change_result_page_size)
        self.results_pager.hide()
        layout.addWidget(self.results_pager)
        self._result_cap_note = QLabel()
        self._result_cap_note.setWordWrap(True)
        self._result_cap_note.hide()
        layout.addWidget(self._result_cap_note)

        footer_frame = QFrame()
        self._footer_frame = footer_frame
        footer_frame.setObjectName("toolRunFooter")
        footer = QHBoxLayout(footer_frame)
        footer.setContentsMargins(0, 12, 0, 0)
        footer.setSpacing(12)
        self.selection_label = QLabel()
        self.selection_label.setObjectName("toolRunSelection")
        self.selection_label.setProperty("typeStyle", "caption")
        self.selection_label.setWordWrap(True)
        footer.addWidget(self.selection_label, 1)
        # 0.8.36 (6A): the tool's other actions (its saved choices, its journal); none writes.
        self.more_button = QPushButton(labels.TOOL_RUN_MORE())
        self.more_button.setObjectName("toolRunMoreButton")
        self.more_button.setProperty("actionIcon", "none")
        self.more_button.setAccessibleName(labels.TOOL_RUN_MORE_ACTIONS())
        self.more_button.setToolTip(labels.TOOL_RUN_MORE_TIP())
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName("toolRunMoreMenu")
        self.more_menu.aboutToShow.connect(self._refresh_more_menu)
        # 0.8.37: a write action is drawn in write-text, a removal in danger (V-01).
        install_menu_painting(self.more_menu)
        self.more_button.setMenu(self.more_menu)
        self.more_button.hide()
        footer.addWidget(self.more_button)
        self.choose_button = QPushButton(labels.TOOL_RUN_ANOTHER())
        self.choose_button.setObjectName("toolRunChooseButton")
        self.choose_button.setProperty("actionIcon", "none")
        self.choose_button.setToolTip(labels.TOOL_RUN_ANOTHER_TIP())
        self.choose_button.clicked.connect(lambda: self._row_menu(None))
        footer.addWidget(self.choose_button)
        footer.addWidget(self.audit_button)
        self.preview_button = QPushButton(labels.TOOL_RUN_PREVIEW())
        self.preview_button.setObjectName("toolRunPreviewButton")
        self.preview_button.setProperty("kind", "primary")
        self.preview_button.setProperty("actionIcon", "none")
        self.preview_button.clicked.connect(self.preview)
        footer.addWidget(self.preview_button)
        self.apply_button = QPushButton(labels.TOOL_RUN_APPLY_BUTTON())
        self.apply_button.setObjectName("toolRunApplyButton")
        # It changes files: the amber write button; one structured confirmation follows.
        self.apply_button.setProperty("kind", "write")
        self.apply_button.setProperty("writeAction", True)
        self.apply_button.setProperty("actionIcon", "none")
        self.apply_button.clicked.connect(self.apply)
        footer.addWidget(self.apply_button)
        self.undo_button = QPushButton(labels.TOOL_RUN_UNDO_BUTTON())
        self.undo_button.setObjectName("toolRunUndoButton")
        self.undo_button.setProperty("kind", "write")
        self.undo_button.setProperty("writeAction", True)
        self.undo_button.setProperty("actionIcon", "none")
        self.undo_button.clicked.connect(self.undo)
        footer.addWidget(self.undo_button)
        outer.addWidget(footer_frame)
        self.footnote = QLabel(labels.TOOL_RUN_WRITE_FOOTNOTE())
        self.footnote.setObjectName("toolRunFootnote")
        self.footnote.setProperty("typeStyle", "caption")
        self.footnote.setWordWrap(True)
        self.footnote.setMaximumWidth(TEXT_WIDTH)
        layout.addWidget(self.footnote)
        bind_tool_keys(
            self,
            self.back_button,
            self.audit_button,
            self.continue_button,
            self.preview_button,
            self.apply_button,
            self.undo_button,
        )
        self._update()

    # Opening a tool --------------------------------------------------------------------------

    def open_tool(self, adapter: ToolAdapter, *, last_audit: tuple[datetime, str] | None) -> None:
        if self._tool_command_blocked():
            return
        self.show_waiting(None)
        if self._result_layout is not None:
            self._result_layout.release()
            self._result_layout = None
            if fitter := fitter_for(self.table):
                shiboken6.delete(fitter)
        self._result_page = 0
        self._result_page_size = 250
        self._result_count_known = False
        self._result_cap = False
        self.adapter = adapter
        self._rows = ()
        self._preview = None
        self._preview_service = None
        self._previewed_keys = ()
        self._previewed_query = None
        self._undo_operation = None
        self._applied = None
        self._audit_scope = None
        self._apply_scope = None
        self._apply_cancelled = False
        self._audited_at = None
        self._checks = {}
        self._next_page = None
        self._audit_summary = None
        self._audit_found = 0
        self._previewed_options = ()
        self.audit_run.reset()
        title = display.tool_title(adapter.key, adapter.name)
        self.title_label.setText(title)
        self.title_label.setAccessibleName(labels.TOOL_RUN_TOOL(name=title))
        self.description_label.setText(display.adapter_text(adapter, adapter.description))
        # 0.8.58: the tool's declaration chooses its steps: five when it writes, else three.
        self._writes = tool_writes(adapter)
        self.steps.set_names(
            step_names(writes=self._writes, undo=bool(getattr(adapter, "has_undo", True)))
        )
        # 0.9.8: a tool whose audit keeps what it finds (it needs writing to the library
        # database, never to music files) does not say that it never writes.
        self.audit_button.setToolTip(
            labels.TOOL_RUN_AUDIT_TIP_KEEPS() if self._keeps() else labels.TOOL_RUN_AUDIT_TIP()
        )
        self._set_write_buttons(adapter)
        self.footnote.setText(
            labels.TOOL_RUN_WRITE_FOOTNOTE() if self._writes else labels.TOOL_RUN_READ_FOOTNOTE()
        )
        self.table.setAccessibleName(
            labels.TOOL_RUN_AUDIT_RESULTS() if self._writes else labels.TOOL_RUN_RESULTS()
        )
        # 0.8.x (unreleased; part C): a tool with no older window has no full tool.
        self.full_tool_button.setVisible(bool(getattr(adapter, "has_full_tool", True)))
        self.full_tool_button.setText(
            display.adapter_text(
                adapter, str(getattr(adapter, "full_tool_label", labels.TOOL_RUN_FULL()))
            )
        )
        self.headline_label.setText(
            labels.TOOL_RUN_NOT_AUDITED() if self._writes else labels.TOOL_RUN_NOT_RUN()
        )
        if last_audit is not None:
            when, summary = last_audit
            last = labels.TOOL_RUN_LAST_AUDIT if self._writes else labels.TOOL_RUN_LAST_RUN
            self.note_label.setText(last(when=ago(when), summary=summary))
        elif self._writes:
            self.note_label.setText(
                (
                    labels.TOOL_RUN_AUDIT_NOTE_KEEPS
                    if self._keeps()
                    else labels.TOOL_RUN_AUDIT_NOTE
                )()
            )
        else:
            self.note_label.setText(
                (labels.TOOL_RUN_RUN_NOTE_KEEPS if self._keeps() else labels.TOOL_RUN_RUN_NOTE)()
            )
        self.message_label.hide()
        self._build_filters(adapter)
        self._build_options(adapter)
        self._style_apply()
        self._build_more_menu(adapter)
        self._build_picture_panel(adapter)
        self.details.clear()
        self.log.clear()
        self.lower_tabs.setCurrentIndex(0)
        self._fill_table()
        self._update()

    def _build_picture_panel(self, adapter: ToolAdapter) -> None:
        if self.picture_panel is not None:
            self.picture_panel.release()
            self.picture_panel.hide()
            self.picture_panel.setParent(None)
            self.picture_panel.deleteLater()
            self.picture_panel = None
            self.table.showColumn(self.table.columnCount() - 1)
        build = getattr(adapter, "build_picture_panel", None)
        picture_mode = callable(build)
        self._body_layout.setSpacing(8 if picture_mode else 12)
        self._description_row.removeWidget(self.help_button)
        self._title_row.removeWidget(self.help_button)
        if picture_mode:
            self._title_row.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            self._description_row.insertWidget(1, self.help_button, 0, Qt.AlignmentFlag.AlignTop)
        self.footnote.setVisible(
            not picture_mode
            and bool(getattr(adapter, "show_footnote", True))
            and (not self._writes or self._apply_changes_files())
        )
        self.description_label.setVisible(not picture_mode)
        if callable(build):
            self.picture_panel = build(self)
            self.results_splitter.addWidget(self.picture_panel)
            self.results_splitter.setStretchFactor(0, 1)
            self.results_splitter.setStretchFactor(2, 2)
            self.results_splitter.setSizes([400, 0, 800])
        else:
            self.results_splitter.setStretchFactor(0, 2)
            self.results_splitter.setSizes([800, 400])

    def _set_write_buttons(self, adapter: ToolAdapter) -> None:
        """0.8.37: Apply and Undo in the tool's words; a removal tool's Apply is the red removal
        button (V-01: amber writes, red removals)."""

        apply_kind = getattr(adapter, "apply_kind", "write")
        remove = apply_kind == "remove"
        changes_files = self._apply_changes_files()
        self.steps.set_write_step(
            STEP_NAMES[STEP_APPLY] if changes_files and self._writes else None
        )
        self.apply_button.setText(
            display.adapter_text(adapter, str(getattr(adapter, "apply_text", "") or ""))
            or labels.TOOL_RUN_APPLY_BUTTON()
        )
        self.undo_button.setText(
            display.adapter_text(adapter, str(getattr(adapter, "undo_text", "") or ""))
            or labels.TOOL_RUN_UNDO_BUTTON()
        )
        self.apply_button.setProperty(
            "kind", "remove" if remove else "write" if changes_files else "primary"
        )
        self.apply_button.setProperty("writeAction", True if changes_files and not remove else None)
        self.undo_button.setProperty("kind", "write" if changes_files else "primary")
        self.undo_button.setProperty("writeAction", True if changes_files else None)
        restyle(self.apply_button)
        restyle(self.undo_button)

    def _style_apply(self) -> None:
        """0.9.8: a tool whose Apply changes another program without the page's write guard
        (``apply_kind`` "read": Kodi's library clean, JRiver's playlist repair) declares how its
        button is drawn (``apply_style``, or a function of the filters): amber for a change with
        Undo, red for one without (it was a plain primary button)."""

        style = getattr(self.adapter, "apply_style", None)
        if callable(style):
            style = style(self.query())
        if style not in {"write", "remove"}:
            return
        kind = "remove" if style == "remove" else "write"
        self.apply_button.setProperty("kind", kind)
        self.apply_button.setProperty("writeAction", True if kind == "write" else None)
        restyle(self.apply_button)

    def _keeps(self) -> bool:
        """0.9.8: the tool's audit keeps what it finds (``audit_uses_writer``: the integrity
        audit records findings, a repair's check stores its preview)."""

        return bool(getattr(self.adapter, "audit_uses_writer", False))

    def _protected_apply(self) -> bool:
        """Keep the write guard and refresh for changes to a library too."""
        return self._writes and getattr(self.adapter, "apply_kind", "write") != "read"

    def _apply_changes_files(self) -> bool:
        return self._protected_apply() and getattr(self.adapter, "apply_kind", "write") != "change"

    def _ready_to_apply(self, preview: PreviewOutcome) -> bool:
        if self.adapter is None or not self._writes:
            return False
        if preview.spec is not None:
            return self._protected_apply() or preview.count > 0
        # A missing confirmation never authorizes a change. The two exceptions
        # ask other programs to look again or drop cached cover images.
        return (
            not self._protected_apply()
            and preview.count > 0
            and (self.adapter.key, preview.refresh_operation)
            in {
                ("media_servers", "media_servers.refresh"),
                ("kodi_library", "media_servers.kodi.covers.refresh"),
            }
        )

    def set_origin(self, origin: str | None) -> None:
        """0.8.37: the workspace the tool was opened from ("Duplicates"); Back goes there.
        None: Tools."""

        self._origin = origin or None
        text = display.back_to(self._origin)
        self.back_button.setText(text)
        self.back_button.setAccessibleName(text)

    @property
    def origin(self) -> str | None:
        return self._origin

    # Filters, options and actions (0.8.36, 6A) -------------------------------------------------

    def _clear_layout(self, layout: QHBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _build_filters(self, adapter: ToolAdapter) -> None:
        self._clear_layout(self._filters_layout)
        self._filter_widgets = {}
        filters: Sequence[ToolFilter] = getattr(adapter, "filters", ())
        for spec in filters:
            widget: QLineEdit | QComboBox
            if spec.kind == "choice":
                combo = QComboBox()
                for words, value in spec.choices:
                    combo.addItem(
                        words if spec.choices_are_data else display.adapter_text(adapter, words),
                        value,
                    )
                combo.currentIndexChanged.connect(
                    lambda _index, key=spec.key: self._filter_changed(key)
                )
                widget = combo
                # 0.9.8: a choice says what it chooses (a text box has its placeholder).
                caption = QLabel(display.adapter_text(adapter, spec.label))
                caption.setObjectName(f"toolRunFilterLabel_{spec.key}")
                caption.setBuddy(combo)
                self._filters_layout.addWidget(caption)
                self._filters_layout.addWidget(combo)
            else:
                edit = QLineEdit()
                edit.setPlaceholderText(display.adapter_text(adapter, spec.placeholder))
                edit.setClearButtonEnabled(True)
                edit.textChanged.connect(lambda _text, key=spec.key: self._filter_changed(key))
                if not spec.live:
                    # Enter audits with the filter.
                    edit.returnPressed.connect(self.restart_or_audit)
                widget = edit
                self._filters_layout.addWidget(edit, 1)
            widget.setObjectName(f"toolRunFilter_{spec.key}")
            widget.setAccessibleName(display.adapter_text(adapter, spec.label))
            widget.setToolTip(
                display.adapter_text(adapter, spec.tooltip)
                or (labels.TOOL_RUN_FILTER_LIVE() if spec.live else labels.TOOL_RUN_FILTER_ENTER())
            )
            self._filter_widgets[spec.key] = widget
        if not any(spec.kind == "text" for spec in filters):
            # 0.8.37: a row of choices alone keeps their width (a lone choice filled the row).
            self._filters_layout.addStretch(1)
        self.filters_row.setVisible(bool(filters))

    def _build_options(self, adapter: ToolAdapter) -> None:
        self._clear_layout(self._options_layout)
        self._option_boxes = {}
        options: Sequence[ToolOption] = getattr(adapter, "options", ())
        for spec in options:
            box = QCheckBox(display.adapter_text(adapter, spec.label))
            box.setObjectName(f"toolRunOption_{spec.key}")
            box.setAccessibleName(display.adapter_text(adapter, spec.label))
            box.setToolTip(display.adapter_text(adapter, spec.tooltip))
            box.setChecked(spec.default)
            box.toggled.connect(lambda _checked, key=spec.key: self._option_changed(key))
            self._option_boxes[spec.key] = box
            self._options_layout.addWidget(box)
        self._options_layout.addStretch(1)
        self.options_row.setVisible(bool(options))

    def _build_more_menu(self, adapter: ToolAdapter) -> None:
        self.more_menu.clear()
        actions: Sequence[ToolAction] = getattr(adapter, "actions", ())
        writes = False
        for spec in actions:
            if spec.writes and not writes and self.more_menu.actions():
                # 0.8.37: the actions that write after the ones that read.
                self.more_menu.addSeparator()
            action = self.more_menu.addAction(display.adapter_text(adapter, spec.label))
            action.setObjectName(f"toolRunAction_{spec.key}")
            action.setToolTip(display.adapter_text(adapter, spec.tooltip))
            action.setStatusTip(display.adapter_text(adapter, spec.tooltip))
            action.setProperty("toolActionKey", spec.key)
            if spec.writes:
                writes = True
                if spec.writes != "change":
                    mark_write_action(action, remove=spec.writes == "remove")
            action.triggered.connect(lambda _checked=False, key=spec.key: self.run_action(key))
        self.more_menu.setToolTipsVisible(True)
        self.more_button.setVisible(bool(actions))
        self.more_button.setToolTip(
            labels.TOOL_RUN_MORE_WRITE()
            if any(action.writes in {"write", "remove"} for action in actions)
            else labels.EFFECT_MORE()
            if writes
            else labels.TOOL_RUN_MORE_READ()
        )

    def _refresh_more_menu(self) -> None:
        """Each action applies to the selected row, or to the tool (enabled per row)."""

        row = self._selected_row()
        for action in self.more_menu.actions():
            spec = self._action_spec(str(action.property("toolActionKey") or ""))
            action.setEnabled(spec is not None and self._action_available(spec, row))

    def _action_spec(self, key: str) -> ToolAction | None:
        actions: Sequence[ToolAction] = getattr(self.adapter, "actions", ())
        return next((spec for spec in actions if spec.key == key), None)

    def _action_available(self, spec: ToolAction, row: ToolRow | None) -> bool:
        if self.busy:
            return False
        if spec.on_checked or spec.on_listed:
            return bool(self._action_rows(spec))
        if not spec.needs_row:
            return True
        return row is not None and (spec.applies is None or spec.applies(row))

    def _action_rows(self, spec: ToolAction) -> tuple[ToolRow, ...]:
        """The rows a batch action applies to."""

        return tuple(
            row
            for row in (self.visible_rows() if spec.on_listed else self.checked_rows())
            if spec.applies is None or spec.applies(row)
        )

    def filter_value(self, key: str) -> Any:
        """A filter's value: a text box's words, a choice's value (None when there is none)."""

        widget = self._filter_widgets.get(key)
        if isinstance(widget, QLineEdit):
            return widget.text().strip()
        if isinstance(widget, QComboBox):
            return widget.currentData()
        return None

    def set_filter_values(self, values: Mapping[str, Any]) -> None:
        """Fill the filters (a tool opened from Library's selection: its artist or folder)."""

        for key, value in values.items():
            widget = self._filter_widgets.get(key)
            if isinstance(widget, QLineEdit):
                widget.setText("" if value is None else str(value))
            elif isinstance(widget, QComboBox):
                index = widget.findData(value)
                if index >= 0:
                    widget.setCurrentIndex(index)

    def option(self, key: str) -> bool:
        box = self._option_boxes.get(key)
        return bool(box is not None and box.isChecked())

    def option_checkbox(self, key: str) -> QCheckBox | None:
        """Let a picture panel place an option next to the image it affects."""

        return self._option_boxes.get(key)

    def query(self) -> dict[str, Any]:
        """The filters' and options' values the adapter's audit and preview read."""

        values: dict[str, Any] = {key: self.filter_value(key) for key in self._filter_widgets}
        values.update({key: box.isChecked() for key, box in self._option_boxes.items()})
        values["refresh"] = self._refresh
        return values

    def _options_now(self) -> tuple[tuple[str, bool], ...]:
        return tuple(sorted((key, box.isChecked()) for key, box in self._option_boxes.items()))

    def _filter_changed(self, key: str) -> None:
        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        spec = next((spec for spec in filters if spec.key == key), None)
        if callable(getattr(self.adapter, "apply_style", None)):
            self._set_write_buttons(cast(Any, self.adapter))
            self._style_apply()
        if spec is not None and spec.live:
            self._fill_table()
        else:
            self._update()

    def _option_changed(self, _key: str) -> None:
        adapter = self.adapter
        adjust = getattr(adapter, "adjust_rows", None)
        if callable(adjust) and self._rows:
            self._rows = tuple(adjust(self._rows, self.query()))
            self._fill_table()
        self._update()

    def show_waiting(self, name: str | None) -> None:
        """0.8.34 (part SB): say that the tool ``name`` opens once this tool's step has ended
        (None: hide the line)."""

        self._waiting_for = name or None
        if not name or self.adapter is None:
            self.waiting_label.hide()
            self.waiting_label.setText("")
            return
        current = display.tool_title(self.adapter.key, self.adapter.name)
        if self._runner.phase == "audit" and self.audit_run.state in {"pausing", "cancelling"}:
            ending = labels.TOOL_RUN_FINISHING(name=current)
        elif self._runner.phase == "audit":
            ending = labels.TOOL_RUN_AUDITING(name=current)
        elif self.writing:
            ending = labels.TOOL_RUN_WRITING_NOW(name=current)
        else:
            ending = labels.TOOL_RUN_WORKING(name=current)
        text = labels.TOOL_RUN_WAIT(name=name, current=current, ending=ending)
        self.waiting_label.setText(text)
        self.waiting_label.setAccessibleName(text)
        self.waiting_label.show()

    @property
    def waiting(self) -> bool:
        return not self.waiting_label.isHidden()

    # The steps -------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def _tool_busy_reason(self) -> str:
        if not self.busy:
            return ""
        name = (
            display.tool_title(self.adapter.key, self.adapter.name)
            if self.adapter is not None
            else labels.NAV_TOOLS()
        )
        task = {
            "audit": labels.TOOL_RUN_BUSY_AUDIT,
            "preview": labels.TOOL_RUN_BUSY_PREVIEW,
            "apply": labels.TOOL_RUN_APPLY,
            "undo": labels.TOOL_RUN_BUSY_UNDO,
            "choose": labels.TOOL_RUN_BUSY_CHOICE,
        }.get(self._runner.phase, labels.TOOL_RUN_BUSY_JOB)
        return labels.TOOL_RUN_BUSY(name=name, task=task())

    def _tool_command_blocked(self, ready: bool = True, reason: str = "") -> bool:
        return report_blocker(
            self._tool_busy_reason() or ("" if ready else reason),
            lambda message: self._set_message(message, "neutral"),
        )

    @property
    def writing(self) -> bool:
        return self._writing and self._runner.busy

    @property
    def rows(self) -> tuple[ToolRow, ...]:
        return self._rows

    @property
    def service_factory(self) -> Callable[[], Any]:
        """Factory for the picture panel's explicit background reads."""
        return self._service_factory

    def restore_recent_undo(self, outcome: ApplyOutcome | None) -> None:
        """Remember a journaled Undo found when this tool opened."""
        if self._undo_operation is None and outcome is not None:
            self._applied = outcome
            self._undo_operation = outcome.undo_operation_id
            self._update()

    def audit(self, *, refresh: bool = True) -> None:
        """Audit from the first item (Apply, Undo and a choice audit again this way, with
        ``refresh`` False: a tool that keeps a model of the library reuses it)."""

        self._audit_from(0, keep=False, refresh=refresh)

    def _resumable(self) -> bool:
        return bool(self.adapter is not None and getattr(self.adapter, "resumable", False))

    def _takes_offset(self) -> bool:
        return self._resumable() or bool(getattr(self.adapter, "pages", False))

    def _takes_query(self) -> bool:
        return bool(getattr(self.adapter, "takes_query", False))

    def _audit_from(
        self, offset: int, *, keep: bool, refresh: bool = True, continuing: bool = False
    ) -> None:
        adapter = self.adapter
        if self._tool_command_blocked(adapter is not None, labels.TOOL_RUN_OPEN_FIRST()):
            return
        if adapter is None:
            return
        audit_blocker = getattr(adapter, "audit_blocker", None)
        if callable(audit_blocker) and (reason := audit_blocker()):
            if not continuing:
                ask_at_click(reason)  # 0.9.7: a read-only refusal at the click also asks
            self._set_message(reason, "danger")
            return
        factory = (
            self._writer_for(adapter)
            if getattr(adapter, "audit_uses_writer", False)
            else self._service_factory
        )
        if not keep:
            self.audit_run.reset()
            self._checks = {}
            self._result_page = 0
            self._result_count_known = False
            self._result_cap = False
            if not self._protected_apply():
                # 0.9.8: forget the change and its Undo together, so the audit's own
                # ``recent_undo`` fills them again (else Undo stayed in view with nothing to undo).
                self._applied = None
                self._undo_operation = None
        self._preview = None
        self._preview_service = None
        cancelled = self.audit_run.begin()
        self._cancel = threading.Event()
        stopped = self._cancel.is_set
        self._resuming = keep
        self._refresh = refresh
        options: dict[str, Any] = {}
        if self._takes_offset():
            options["offset"] = offset
        if self._takes_query():
            options["query"] = self.query()

        def check() -> bool:
            return cancelled() or stopped()

        presentation = _worker_presentation(adapter)

        def work(progress: Progress) -> object:
            service = factory()
            with presentation:
                return cast(Any, adapter).audit(service, progress, check, **options)

        self._start(
            "audit",
            labels.TOOL_RUN_READING(name=display.tool_title(adapter.key, adapter.name)),
            work,
            previous=self._audit_scope if continuing else None,
        )

    def load_more(self) -> None:
        """Load more: the next page of an audit that found more, added to the list."""

        offset = self._next_page
        if self._tool_command_blocked(offset is not None, labels.TOOL_RUN_NO_MORE()):
            return
        if offset is None:
            return
        self._audit_from(offset, keep=True, refresh=False)

    def restart_or_audit(self) -> None:
        """The audit button: Audit, or Audit again (a fresh audit from the first item).

        0.8.61: when a paused audit can continue, it asks first: Continue from where it paused
        (the default) or Start over (its place and the results it listed are discarded). It
        asks before discarding the results an audit that ended early lists, too."""

        if self._tool_command_blocked():
            return
        if self.audit_run.can_continue:
            scope = self._audit_scope
            choice = start_choice(
                self,
                self.adapter.name if self.adapter is not None else labels.TOOL_RUN_AUDIT_TASK(),
                done=scope.done if scope is not None else 0,
                total=scope.total if scope is not None else None,
                unit=self.job.unit,
            )
            if choice == "continue":
                self.continue_audit()
                return
            if choice is None:
                return
            self.audit_run.reset()
            self.audit()
            return
        if self.audit_run.state in {"paused", "stopped"} and self._rows:
            count = len(self._rows)
            title = labels.TOOL_RUN_RESTART_AUDIT if self._writes else labels.TOOL_RUN_RESTART_CHECK
            question = (
                labels.TOOL_RUN_RESTART_QUESTION
                if self._writes
                else labels.TOOL_RUN_RESTART_CHECK_QUESTION
            )
            if not self._ask(self, title(), question(n=count)):
                return
        self.audit()

    def pause(self) -> None:
        """Pause the running audit (resumable tools): what it found stays listed."""

        if self.busy and self.job.cancellation is not None and self.job.state == "running":
            self.job.cancellation.request_pause()
            self.job.state = "paused"
            self._scope.pause()
            self.progress_label.setText(labels.TOOL_RUN_PAUSE_PICTURE())
            self.pause_button.setEnabled(False)
            self._update()
        elif self._runner.phase == "audit" and self.audit_run.pause():
            self.job.state = "pausing"
            self.progress_label.setText(labels.TOOL_RUN_PAUSING())
            self.pause_button.setEnabled(False)
        elif self._runner.phase == "apply":
            self._control_apply("pause")

    def continue_audit(self) -> None:
        """Continue: go on with the paused audit (or write) where it ended."""

        if self.busy and self.job.cancellation is not None and self.job.state == "paused":
            self.job.cancellation.request_resume()
            self.job.state = "running"
            self._scope.resume()
            self.pause_button.setEnabled(True)
            self._update()
            return
        if self._tool_command_blocked():
            return
        if self._applied is not None and self._applied.paused:
            self._continue_apply()
            return
        offset = self.audit_run.resume_offset
        if (
            self._tool_command_blocked(
                self.audit_run.can_continue and offset is not None,
                labels.TOOL_RUN_NOT_PAUSED(),
            )
            or offset is None
        ):
            return
        self._audit_from(offset, keep=True, refresh=False, continuing=True)

    def _can_continue(self) -> bool:
        if self.busy and self.job.cancellation is not None:
            return self.job.state == "paused"
        return not self.busy and bool(
            self.audit_run.can_continue or (self._applied is not None and self._applied.paused)
        )

    def _continue_job(self) -> bool:
        self.continue_audit()
        return self.busy

    def _apply_paused(self) -> bool:
        return self._applied is not None and self._applied.paused

    def cancel(self) -> None:
        """0.8.61: Cancel (it asks first): end a running audit or write at its next safe point,
        or a paused one at once, and discard where a Continue would go on. A write's files
        already written stay written."""

        if not self.job.can_cancel() and not (self.audit_run.paused or self._apply_paused()):
            return
        scope = self.job.progress
        writes = (self._runner.phase in {"apply", "undo"} or self._apply_paused()) and (
            self._apply_changes_files()
        )
        question = cancel_question(
            self.adapter.name if self.adapter is not None else labels.TOOL_RUN_JOB_TASK(),
            done=scope.done if scope.started else 0,
            total=scope.total,
            unit=self.job.unit,
            writes_files=writes,
            paused=not self.busy,
        )
        if writes and (note := getattr(self.adapter, "apply_cancel_note", None)):
            question = replace(question, detail=labels.TOOL_RUN_CANCEL_NOTE(note=note))
        if not ask_cancel(self, question):
            return
        self._cancel_now()

    def _cancel_now(self) -> None:
        """Cancel without asking (the shared bar and Home asked already)."""

        if self.busy and self.job.cancellation is not None:
            self.job.request_cancel()
            self.job.state = "cancelling"
            self._apply_cancelled = self._runner.phase == "apply"
            self.pause_button.setEnabled(False)
            self.cancel_button.setEnabled(False)
            self._update()
        elif self._runner.phase == "apply":
            self._control_apply("cancel")
        elif self._runner.phase == "audit":
            if not self.audit_run.cancel():
                return
            self.job.state = "cancelling"
            self._cancel.set()
            self.progress_label.setText(labels.TOOL_RUN_CANCELLING())
            self.cancel_button.setEnabled(False)
            self.pause_button.setEnabled(False)
            if self._waiting_for:
                self.show_waiting(self._waiting_for)
        elif self._apply_paused():
            cancel_apply = getattr(self.adapter, "cancel_apply", None)
            if not callable(cancel_apply):
                return
            try:
                message = str(cancel_apply())
            except (OSError, RuntimeError, ValueError) as error:
                self._set_message(labels.TOOL_RUN_CANCEL_FAILED(detail=str(error)), "danger")
                return
            applied = self._applied
            if applied is not None:
                self._applied = ApplyOutcome(
                    message,
                    applied.undo_operation_id,
                    count=applied.count,
                    problems=applied.problems,
                    lines=applied.lines,
                    context=applied.context,
                )
            self._apply_scope = None
            self._set_message(message, "neutral")
            self._update()
        elif self.audit_run.can_cancel and self.audit_run.cancel():
            self.note_label.setText(labels.TOOL_RUN_CANCEL_RESULTS(n=len(self._rows)))
            self._audit_scope = None
            self._update()

    def _control_apply(self, action: Literal["pause", "cancel"]) -> None:
        control = getattr(self.adapter, "apply_control", None)
        cancel_after_step = action == "cancel" and callable(
            getattr(self.adapter, "apply_with_stop", None)
        )
        if self.job.state != "running":
            return
        if cancel_after_step:
            self._cancel.set()
        elif callable(control):
            control(action)
        else:
            return
        status = (
            labels.TOOL_RUN_PAUSE_GROUP
            if action == "pause"
            else labels.TOOL_RUN_CANCEL_STEP
            if cancel_after_step
            else labels.TOOL_RUN_CANCEL_GROUP
        )
        self.job.state = "pausing" if action == "pause" else "cancelling"
        self._apply_cancelled = action == "cancel"
        self.progress_label.setText(status())
        self.cancel_button.setEnabled(False)
        self.pause_button.setEnabled(False)

    def _continue_apply(self) -> None:
        resume = getattr(self.adapter, "continue_apply", None)
        if self.busy or not callable(resume):
            return
        remaining = getattr(self.adapter, "continue_paths", None)
        paths = tuple(remaining()) if callable(remaining) else ()
        if self._blocked_write(paths) or self._write_refused(
            "continue writing", self.continue_audit, "Continue"
        ):
            return
        self._writing = True
        presentation = _worker_presentation(self.adapter)
        factory = self._write_service_factory

        def work(progress: Progress) -> object:
            service = factory()
            with presentation:
                return resume(service, progress)

        self._start(
            "apply",
            labels.TOOL_RUN_CONTINUING(),
            work,
            previous=self._apply_scope,
        )

    def checked_rows(self) -> list[ToolRow]:
        if not self._writes:
            # A read-only tool lists what it found; there is nothing to choose to change.
            return []
        if self.picture_panel is not None:
            # A photo-review filter changes what is visible, while earlier approvals stay valid.
            return [
                row
                for row in self._rows
                if row.selectable and self._checks.get(row.key, _starts_checked(row))
            ]
        if self._paged_results():
            return [
                row
                for row in self.visible_rows()
                if row.selectable and self._checks.get(row.key, _starts_checked(row))
            ]
        rows: list[ToolRow] = []
        for index in range(self.table.rowCount()):
            item = self.table.item(index, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                key = item.data(_ROW_KEY_ROLE)
                row = self._rows_by_key.get(key)
                if row is not None and row.selectable:
                    rows.append(row)
        return rows

    def preview(self) -> None:
        adapter = self.adapter
        rows = self._planned(self.checked_rows())
        if (
            self._tool_command_blocked(
                adapter is not None and bool(rows) and self._writes,
                labels.TOOL_RUN_PREVIEW_FIRST(),
            )
            or adapter is None
        ):
            return
        if self._write_refused("preview these changes", self.preview, "Preview"):
            return
        factory = self._writer_for(adapter)
        self._previewed_keys = tuple(row.key for row in rows)
        self._previewed_options = self._options_now()
        query = self.query() if self._takes_query() else None
        self._previewed_query = None if query is None else self._planned_query()

        catalog = current_catalog()

        def work(_progress: Progress) -> _BoundToolPreview:
            service = factory()
            # The adapter prepares the write confirmation on the worker, before the UI shows it.
            with using_catalog(catalog):
                if getattr(adapter, "preview_progress", False) is True:
                    result = cast(Any, adapter).preview(
                        service, rows, query=query, progress=_progress
                    )
                elif query is not None:
                    result = cast(Any, adapter).preview(service, rows, query=query)
                else:
                    result = adapter.preview(service, rows)
            return _BoundToolPreview(result, service)

        self._start("preview", labels.TOOL_RUN_PLAN(n=len(rows)), work)

    def apply(self) -> None:
        adapter = self.adapter
        preview = self._preview
        if (
            self._tool_command_blocked(
                adapter is not None and preview is not None and self._ready_to_apply(preview),
                labels.TOOL_RUN_APPLY_FIRST(),
            )
            or adapter is None
            or preview is None
        ):
            return
        if not self._preview_current():
            self._set_message(
                self._preview_change_warning(),
                "danger",
            )
            self._update()
            return
        if self._write_refused("apply these changes", self.apply, "Apply"):
            return
        protected = self._protected_apply()
        paths = self._write_paths() if protected else ()
        if protected and (self._blocked_write(paths) or preview.spec is None):
            return
        if preview.spec is not None and not self._confirm(self, preview.spec):
            # 0.9.8: a button named for its own action ("Give back…") is not called Apply.
            self._set_message(
                labels.TOOL_RUN_CANCELLED()
                if getattr(adapter, "apply_text", "")
                else labels.TOOL_RUN_APPLY_DECLINED()
                if self._apply_changes_files()
                else labels.EFFECT_DECLINED(),
                "neutral",
            )
            return
        # The modal confirmation yields to the event loop. Only its exact preview can proceed.
        if self.busy or self._preview is not preview or not self._preview_current():
            self._set_message(labels.TOOL_RUN_PREVIEW_CHANGED(), "danger")
            self._update()
            return
        if (protected and self._blocked_write(paths)) or self._write_refused(
            "apply these changes", self.apply, "Apply"
        ):
            return
        factory, preview_service = self._writer_for(adapter), self._preview_service
        self._cancel = threading.Event()
        holds = getattr(adapter, "holds_between_items", None)
        boundary = (
            ScanCancellationToken()
            if callable(holds)
            and holds(preview)
            and getattr(preview_service, "writes_via_server", False) is not True
            else None
        )

        cancel = self._cancel

        def stopped() -> bool:
            return cancel.is_set() or (boundary is not None and not boundary.wait_for_permission())

        apply_with_stop = getattr(adapter, "apply_with_stop", None)
        presentation = _worker_presentation(adapter)

        def work(progress: Progress) -> object:
            service = factory() if preview_service is None else preview_service
            with presentation:
                if callable(apply_with_stop):
                    return apply_with_stop(service, preview, progress, stopped)
                return adapter.apply(service, preview, progress)

        self._writing = protected
        message = getattr(adapter, "apply_progress", None)
        if message:
            message = display.adapter_text(adapter, message)
        else:
            message = (
                labels.TOOL_RUN_WRITING()
                if self._apply_changes_files()
                else labels.TOOL_RUN_SENDING()
            )
        self._start("apply", message, work, boundary=boundary)

    def undo(self) -> None:
        adapter = self.adapter
        applied = self._applied
        operation = self._undo_operation
        if (
            self._tool_command_blocked(
                adapter is not None and applied is not None and operation is not None,
                labels.TOOL_RUN_NO_UNDO(),
            )
            or adapter is None
            or applied is None
            or operation is None
        ):
            return
        elsewhere = self._undo_selection_reason()
        if self._tool_command_blocked(not elsewhere, elsewhere) or self._write_refused(
            "undo this change", self.undo, "Undo"
        ):
            return
        undo_paths = getattr(adapter, "undo_paths", None)
        paths = tuple(undo_paths()) if callable(undo_paths) else ()
        if self._blocked_write(paths):
            return
        needs_review = getattr(adapter, "needs_undo_review", None)
        if callable(needs_review) and needs_review(applied):
            factory = self._writer_for(adapter)

            def read(progress: Progress) -> object:
                service = factory()
                preview = cast(Any, adapter).review_undo(service, applied, progress)
                return _UndoReview(adapter, applied, service, preview)

            self._start("undo_review", labels.TOOL_RUN_UNDO_CHECK(), read)
            return
        if not self._confirm(self, adapter.undo_spec(applied)):
            self._set_message(labels.TOOL_RUN_UNDO_DECLINED(), "neutral")
            return
        if self._tool_command_blocked(
            self.adapter is adapter
            and self._applied is applied
            and self._undo_operation == operation,
            labels.TOOL_RUN_UNDO_CHANGED(),
        ):
            return
        if self._blocked_write(paths):
            return
        factory = self._writer_for(adapter)

        def work(_progress: Progress) -> object:
            return adapter.undo(factory(), operation)

        self._writing = True
        progress = getattr(adapter, "undo_progress", "")
        self._start(
            "undo",
            display.adapter_text(adapter, progress) if progress else labels.TOOL_RUN_UNDO_RESTORE(),
            work,
        )

    def _confirm_reviewed_undo(self, review: _UndoReview) -> None:
        def current() -> bool:
            return (
                not self._closed
                and not self.busy
                and self.adapter is review.adapter
                and self._applied is review.outcome
                and self._undo_operation == review.outcome.undo_operation_id
            )

        if not current() or not review.preview.spec:
            return
        if not self._confirm(self, review.preview.spec):
            self._set_message(labels.TOOL_RUN_UNDO_DECLINED(), "neutral")
            return
        if not current() or self._blocked_write(()):
            return

        boundary = (
            ScanCancellationToken()
            if getattr(review.service, "writes_via_server", False) is not True
            else None
        )

        def execute(progress: Progress) -> object:
            return review.adapter.undo_reviewed(
                review.service,
                review.preview.context,
                progress,
                lambda: boundary is not None and not boundary.wait_for_permission(),
            )

        self._writing = True
        self._start("undo", labels.TOOL_RUN_UNDO_MOVE(), execute, boundary=boundary)

    def _writer_for(self, adapter: ToolAdapter) -> Callable[[], Any]:
        factory = getattr(adapter, "write_service_factory", None)
        return factory if callable(factory) else self._write_service_factory

    def _write_paths(self) -> tuple[Path, ...]:
        row_paths = getattr(self.adapter, "row_paths", None)
        if not callable(row_paths) or not callable(getattr(self.adapter, "write_blocker", None)):
            return ()
        return tuple(path for row in self._planned(self.checked_rows()) for path in row_paths(row))

    def _undo_selection_reason(self) -> str:
        """0.9.8: an Undo that belongs to one listed row (an adapter's ``undo_row``: Plex
        playlist repeats restores one playlist) is offered only while that row is selected, so
        it never acts on something the person does not see ("" when it can act)."""

        undo_row = getattr(self.adapter, "undo_row", None)
        applied = self._applied
        if not callable(undo_row) or applied is None or self._undo_operation is None:
            return ""
        target = undo_row(applied)
        if target is None:
            return ""
        key, name = target
        selected = self._selected_row()
        if selected is not None and selected.key == key:
            return ""
        return labels.TOOL_RUN_UNDO_SELECT(item=name)

    def _clicked(self) -> object:
        """What a click acted on (a ``SameClick``'s targets): the tool, its checked and
        selected rows, its preview and the change its Undo takes. A retry after the switch to
        writing runs only while these are the same."""

        selected = self._selected_row()
        return (
            self.adapter,
            tuple(row.key for row in self.checked_rows()),
            None if selected is None else selected.key,
            id(self._preview),
            self._undo_operation,
        )

    def _write_refused(self, action: str, run: Callable[[], None], button: str) -> bool:
        """0.9.8 (owner ruling of 0.9.7): a step that needs writing (``action``) while this
        window can't write and no automation server writes for it: say why, where the click
        was, and ask whether to switch this window to writing. Once it writes, ``run`` clicks
        ``button`` again (only on what was clicked). True when refused."""

        blocker = self._page_write_blocker
        if blocker is None or self.adapter is None:
            return False
        reason = ask_at_click(blocker(action, SameClick(run, self._clicked, button)))
        if reason:
            self._set_message(str(reason), "danger")
        return bool(reason)

    def _blocked_write(self, paths: Sequence[Path]) -> bool:
        blocker = getattr(self.adapter, "write_blocker", None)
        # 0.9.7 (owner ruling): at the click, a read-only refusal also asks to switch.
        reason = ask_at_click(blocker(paths)) if callable(blocker) else None
        if reason:
            self._set_message(str(reason), "danger")
        return bool(reason)

    def choose(self, row: ToolRow, value: str) -> None:
        adapter = self.adapter
        if self._tool_command_blocked(adapter is not None, labels.TOOL_RUN_REOPEN()):
            return
        if adapter is None or self._write_refused(
            "save your choice", lambda: self.choose(row, value), "Use another value"
        ):
            return
        factory = self._write_service_factory
        presentation = _worker_presentation(adapter)

        def work(_progress: Progress) -> object:
            service = factory()
            with presentation:
                return adapter.choose(service, row, value)

        self._start("choose", labels.TOOL_RUN_SAVING(value=value), work)

    def choose_typed(self, row: ToolRow | None = None) -> None:
        """Use another value… > Type another…: the tool saves a typed value (its
        ``free_choice``), a decision that writes no file."""

        row = row or self._selected_row()
        label = str(getattr(self.adapter, "free_choice", "") or "")
        if (
            self._tool_command_blocked(
                row is not None and bool(label), labels.TOOL_RUN_CHOOSE_VALUE()
            )
            or row is None
        ):
            return
        value = self._ask_text(
            self,
            display.adapter_text(self.adapter, label).rstrip("…"),
            labels.TOOL_RUN_TYPED_VALUE(item=row.cells[0] if row.cells else row.key),
            row.choices[0] if row.choices else "",
        )
        if value:
            self.choose(row, value)

    def run_action(self, key: str) -> None:
        """Run one of the tool's More actions: it reads or saves a decision, or (0.8.37, a write
        action) plans a change that is written only after its confirmation."""

        adapter = self.adapter
        spec = self._action_spec(key)
        row = self._selected_row()
        if (
            self._tool_command_blocked(
                adapter is not None and spec is not None and self._action_available(spec, row),
                labels.TOOL_RUN_ACTION_UNAVAILABLE(),
            )
            or adapter is None
            or spec is None
        ):
            return
        label = display.adapter_text(adapter, spec.label).rstrip("…").strip()
        if not spec.reads_only and self._write_refused(
            _action_verb(label), lambda: self.run_action(key), label
        ):
            return
        if spec.on_checked or spec.on_listed:
            rows: tuple[ToolRow, ...] = self._action_rows(spec)
        else:
            rows = (row,) if spec.needs_row and row is not None else ()
        prepare_action = getattr(adapter, "prepare_action", None)
        if callable(prepare_action):
            row_paths = getattr(adapter, "row_paths", None)
            affected = (
                tuple(path for item in rows for path in row_paths(item))
                if callable(row_paths)
                else ()
            )
            if self._blocked_write(affected) or not prepare_action(key, rows):
                return
        # 0.9.8: an action that only reads runs on the read service (a read-only window has no
        # writer to run it on); one that saves a decision or plans a change needs the writer.
        factory = self._service_factory if spec.reads_only else self._write_service_factory
        query = self.query()

        # Secondary write previews need the same language as the primary confirmation.
        presentation = (
            using_catalog(current_catalog()) if spec.writes else _worker_presentation(adapter)
        )

        def work(_progress: Progress) -> object:
            service = factory()
            with presentation:
                result = cast(Any, adapter).run_action(service, key, rows, query)
            return (
                _BoundToolPreview(result, service) if isinstance(result, PreviewOutcome) else result
            )

        self._runner_action = key
        self._start("action", display.adapter_text(adapter, spec.progress_text), work)

    def _write_action(self, key: str, preview: PreviewOutcome, service: Any = None) -> None:
        """0.8.37: a write action's plan is ready: the one structured confirmation, then the
        adapter's ``apply_action`` writes it."""

        adapter = self.adapter
        if adapter is None or self.busy:
            return
        if preview.spec is None:
            self._set_message(preview.message, "danger")
            return
        action_paths = getattr(adapter, "action_write_paths", None)
        paths = tuple(action_paths(preview)) if callable(action_paths) else ()
        if self._blocked_write(paths):
            return
        self._set_message(preview.message, "neutral")
        if not self._confirm(self, preview.spec):
            self._set_message(labels.TOOL_RUN_CANCELLED(), "neutral")
            return
        if self._blocked_write(paths):
            return
        factory = self._write_service_factory

        def work(progress: Progress) -> object:
            return cast(Any, adapter).apply_action(
                factory() if service is None else service, key, preview, progress
            )

        spec = self._action_spec(key)
        self._writing = True
        status = (
            labels.EFFECT_KODI()
            if preview.spec.kind == "change" and adapter.key == "kodi_album_covers"
            else labels.EFFECT_PLEX()
            if preview.spec.kind == "change"
            else labels.TOOL_SERVER_ACTION_WRITING(
                action=display.adapter_text(adapter, spec.label).rstrip("…")
            )
            if spec
            else labels.TOOL_SERVER_WRITING()
        )
        self._start("action_apply", status, work)

    # Running ---------------------------------------------------------------------------------

    def _start(
        self,
        phase: str,
        text: str,
        work: Callable[[Progress], object],
        *,
        previous: ScopeProgress | None = None,
        boundary: ScanCancellationToken | None = None,
    ) -> None:
        if self._closed:
            return
        self.job.cancellation = boundary
        self._scope = self.job.progress = ScopeProgress()
        if previous is None:
            self._scope.start(None)
        else:
            self._scope.start(
                previous.total, done=previous.done, carried_seconds=previous.elapsed_seconds()
            )
        if phase == "audit":
            self._audit_scope = self._scope
        elif phase == "apply":
            self._apply_scope = self._scope
            self._apply_cancelled = False
        self.job.label = self.adapter.name if self.adapter is not None else "Tools"
        # 0.8.62: the unit of "X of Y <items> done" (``progress_unit``, by default items).
        self.job.unit = str(getattr(self.adapter, "progress_unit", "") or "items")
        self.job.state = "running"
        self._set_progress(text)
        controlled_apply = phase == "apply" and callable(
            getattr(self.adapter, "apply_control", None)
        )
        stop_after_step = phase == "apply" and callable(
            getattr(self.adapter, "apply_with_stop", None)
        )
        cancellable_audit = phase == "audit" and bool(
            self.adapter is not None and self.adapter.cancellable
        )
        resumable = (
            boundary is not None or controlled_apply or (phase == "audit" and self._resumable())
        )
        stop_after_step = stop_after_step or boundary is not None
        writes = phase in {"apply", "undo"} and self._apply_changes_files()
        self.job.controls = JobControls(
            pause=resumable,
            stop=controlled_apply or stop_after_step or cancellable_audit,
            continue_after_stop=resumable and boundary is None,
            pause_note=("" if resumable else labels.TOOL_RUN_NO_PAUSE()),
            writes_files=writes,
        )
        self.cancel_button.setVisible(controlled_apply or stop_after_step or cancellable_audit)
        note = getattr(
            self.adapter,
            "apply_cancel_note",
            labels.TOOL_RUN_KEPT(),
        )
        kept = f" {note}" if writes else ""
        self.cancel_button.setToolTip(
            labels.EFFECT_STOP()
            if not writes and (controlled_apply or stop_after_step)
            else labels.TOOL_RUN_CANCEL_GROUP_TIP() + kept
            if controlled_apply
            else labels.TOOL_RUN_CANCEL_STEP_TIP() + kept
            if stop_after_step
            else labels.TOOL_RUN_CANCEL_AUDIT_TIP()
        )
        self.cancel_button.setEnabled(True)
        self.pause_button.setVisible(resumable)
        self.pause_button.setToolTip(
            labels.TOOL_RUN_PAUSE_PICTURE_TIP()
            if boundary is not None
            else labels.TOOL_RUN_PAUSE_GROUP_TIP()
            if controlled_apply
            else labels.TOOL_RUN_PAUSE_AUDIT_TIP()
        )
        self.pause_button.setEnabled(True)
        self.progress_box.show()
        if not self._runner.start(phase, work):
            self._writing = False
        self._update()

    def _on_progress(self, _phase: str, done: int, total: int, text: str) -> None:
        if total > 0:
            self._scope.advance(done, total)
        self._set_progress(text)

    def _set_progress(self, text: str = "") -> None:
        scope = self.job.progress
        self.progress_bar.setRange(0, scope.total or 0)
        if scope.total:
            self.progress_bar.setValue(min(scope.done, scope.total))
        line = job_line(scope, unit=self.job.unit, state=self.job.state)
        self.progress_label.setText(" · ".join(part for part in (line, text) if part)[:240])

    def _on_done(self, phase: str, result: object) -> None:
        self._writing = False
        self.job.cancellation = None
        self._scope.pause()
        self.progress_box.hide()
        if self._closed or self.adapter is None:
            return
        preview_service = None
        if isinstance(result, _BoundToolPreview):
            preview_service, result = result.service, result.result
        if phase == "audit" and isinstance(result, AuditOutcome):
            self._audited_at = datetime.now(UTC)
            self.restore_recent_undo(result.recent_undo)
            appended = self._resuming
            # 0.8.61: an adapter whose Continue returns the whole list so far
            # (``continue_replaces``) has its rows replaced instead of added to.
            replaces = bool(getattr(self.adapter, "continue_replaces", False))
            self._rows = (*self._rows, *result.rows) if appended and not replaces else result.rows
            self._resuming = False
            self._preview = None
            self._preview_service = None
            headline, found_now = result.headline, result.found
            shown_headline, read_note = (
                result.display_summary()
                if result.display_summary is not None and viewing_draft()
                else (headline, result.read_note)
            )
            # 0.8.60: a read-only audit counts what its pages found; 0.8.61: a Continue that
            # replaces the list counts it afresh.
            self._audit_found = (self._audit_found if appended and not replaces else 0) + (
                result.found
            )
            if appended and self._takes_offset() and not result.cancelled and not replaces:
                # 0.8.36: a page added by Load more (or a Continue): the whole list's count.
                found_now = self._found(self._rows)
                if not self._writes:
                    headline = (
                        f"{_plural(len(self._rows), 'result')} · {found_now:,} need attention"
                    )
                else:
                    headline = (
                        f"{_plural(len(self._rows), 'result')} listed, {found_now:,} to change"
                        if self._rows
                        else result.headline
                    )
                if not self._writes or self._rows:
                    title = (
                        labels.TOOL_RUN_TO_CHANGE
                        if self._writes
                        else labels.TOOL_RUN_NEED_ATTENTION
                    )
                    shown_headline = title(
                        results=labels.TOOL_RUN_RESULTS_COUNT(n=len(self._rows)), found=found_now
                    )
            self.headline_label.setText(shown_headline)
            self._audit_summary = (shown_headline, read_note)
            # 0.8.36 (6A): an audit that found more than a page offers Load more.
            self._next_page = (
                result.next_offset
                if result.more_available
                and not result.cancelled
                and result.next_offset is not None
                and self._takes_offset()
                else None
            )
            self._result_count_known = not result.more_available and not result.cancelled
            self._result_cap = (
                result.more_available and self._next_page is None and not result.cancelled
            )
            ran = labels.TOOL_RUN_AUDITED if self._writes else labels.TOOL_RUN_RAN
            note = ran(when=ago(self._audited_at), note=read_note)
            if self._next_page is not None:
                note += " · " + labels.TOOL_RUN_MORE_BATCH()
            elif result.more_available:
                note += " · " + labels.TOOL_RUN_MORE_LEFT()
            self._log_lines(result.lines)
            if result.cancelled:
                if result.total > 0:
                    self._scope.advance(result.read, result.total)
                state = self.audit_run.interrupted(result.next_offset)
                if state == "paused":
                    note = labels.TOOL_RUN_PAUSED_NOTE(
                        done=result.read,
                        total=result.total,
                        n=len(self._rows),
                        next=result.read + 1,
                    )
                elif state == "idle":
                    self._audit_scope = None
                    note = labels.TOOL_RUN_CANCELLED_NOTE(
                        done=result.read, total=result.total, n=len(self._rows)
                    )
                else:
                    note = labels.TOOL_RUN_ENDED_NOTE(
                        done=result.read, total=result.total, n=len(self._rows)
                    )
                if result.stop_reason:
                    note += f" · {result.stop_reason}"
                found = self._found(self._rows)
                self.headline_label.setText(
                    labels.TOOL_RUN_FOUND(found=found) if self._rows else labels.TOOL_RUN_NONE_YET()
                )
            else:
                self.audit_run.completed()
            self.note_label.setText(note)
            self._fill_table()
            if not result.cancelled:
                self.audited.emit(self.adapter.key, found_now, headline)
            if (
                self._refresh
                and not result.cancelled
                and getattr(self.adapter, "preview_after_audit", False)
                and self.checked_rows()
            ):
                self.preview()
        elif phase == "preview" and isinstance(result, PreviewOutcome):
            self._preview = result
            self._preview_service = preview_service
            tone = "neutral" if self._ready_to_apply(result) else "danger"
            self._set_message(result.message, tone)
            self._log_lines(result.lines)
        elif phase == "apply" and isinstance(result, ApplyOutcome):
            if self._apply_cancelled and not result.paused:
                # A tool with different backup choices reports its actual Undo count.
                kept = ""
                if self._apply_changes_files() and result.count:
                    kept = (
                        " " + labels.TOOL_RUN_ALREADY_WRITTEN()
                        if getattr(self.adapter, "apply_cancel_note", None)
                        else " " + labels.TOOL_RUN_ALREADY_UNDO()
                    )
                result = ApplyOutcome(
                    labels.TOOL_RUN_CANCELLED_APPLY(message=result.message) + kept,
                    result.undo_operation_id,
                    count=result.count,
                    problems=result.problems,
                    lines=result.lines,
                    context=result.context,
                )
                self._apply_cancelled = False
            self._applied = result
            self._undo_operation = result.undo_operation_id
            self._preview = None
            self._preview_service = None
            self._set_message(
                result.message + "".join(f" {problem}" for problem in result.problems), "neutral"
            )
            self._log_lines(result.lines, show=True)
            on_applied = getattr(self.adapter, "on_applied", None)
            if callable(on_applied):
                on_applied(result)
            if self._protected_apply() and (result.count or not result.paused):
                self.wrote.emit(self.adapter.key)
            if self._protected_apply() and not result.paused:
                self.audit(refresh=False)
        elif phase == "undo_review" and isinstance(result, _UndoReview):
            self._update()
            self._confirm_reviewed_undo(result)
            return
        elif phase == "undo":
            if not isinstance(result, ActionOutcome) or not result.keep_undo:
                self._undo_operation = None
                self._applied = None
            message, lines = self._words(result)
            self._set_message(message, "neutral")
            self._log_lines((message, *lines))
            self.wrote.emit(self.adapter.key)
            self.audit(refresh=False)
        elif phase == "choose":
            self._set_message(str(result), "neutral")
            self.audit(refresh=False)
        elif phase == "action" and isinstance(result, PreviewOutcome):
            # 0.8.37: a write action planned its change; it is written after its confirmation.
            key = self._runner_action
            self._log_lines(result.lines)
            self._update()
            self._write_action(key, result, preview_service)
        elif phase == "action":
            message, lines = self._words(result)
            self._set_message(message, "neutral")
            self._log_lines(lines, show=bool(lines))
            if isinstance(result, ActionOutcome) and result.reaudit:
                self.audit(refresh=False)
        elif phase == "action_apply" and isinstance(result, ApplyOutcome):
            if result.undo_operation_id is not None:
                self._applied = result
                self._undo_operation = result.undo_operation_id
            self._set_message(
                result.message + "".join(f" {problem}" for problem in result.problems), "neutral"
            )
            self._log_lines((result.message, *result.lines), show=True)
            self.wrote.emit(self.adapter.key)
            if self._audited_at is not None:
                # The listed rows may have changed (merged items): audit them again.
                self.audit(refresh=False)
        self._update()

    def _found(self, rows: Sequence[ToolRow]) -> int:
        """What the listed rows count as found: the adapter's ``found_in(rows)`` (0.8.61: a
        read-only report counts what it reports), else what a read-only audit's pages found,
        else the rows that can be changed."""

        found_in = getattr(self.adapter, "found_in", None)
        if callable(found_in):
            return int(found_in(rows))
        if not self._writes:
            # 0.8.60: a read-only audit counts what its pages found.
            return self._audit_found
        return sum(row.selectable for row in rows)

    @staticmethod
    def _words(result: object) -> tuple[str, tuple[str, ...]]:
        if isinstance(result, ActionOutcome):
            return result.message, result.lines
        return str(result), ()

    def _log_lines(self, lines: Sequence[str], *, show: bool = False) -> None:
        """Add a step's lines to the Results tab (``show``: bring the tab forward)."""

        if not lines:
            return
        for line in lines:
            self.log.appendPlainText(line)
        self.lower_tabs.show()
        if show:
            self.lower_tabs.setCurrentWidget(self.log)

    def _on_failed(self, phase: str, message: str) -> None:
        self._writing = False
        self.job.cancellation = None
        self._scope.pause()
        self.progress_box.hide()
        if self._closed:
            return
        what = {
            "audit": "The audit",
            "preview": "The preview",
            "apply": "Apply",
            "undo": "Undo",
            "choose": "Saving your choice",
            "action": "The action",
            "action_apply": "The write",
        }.get(phase, "The step")
        safe = " Nothing was written." if phase in {"audit", "preview", "choose", "action"} else ""
        if phase == "audit":
            cancelled = self._cancel.is_set() or self.audit_run.state in {"stopping", "cancelling"}
            self._resuming = False
            if cancelled:
                self.audit_run.failed()
                self._set_message(labels.TOOL_RUN_AUDIT_CANCELLED(), "neutral")
                self._update()
                return
            self.audit_run.reset()
        # Errors are banners, never completion messages.
        banner = {
            "audit": labels.TOOL_RUN_FAIL_AUDIT,
            "preview": labels.TOOL_RUN_FAIL_PREVIEW,
            "apply": labels.TOOL_RUN_FAIL_APPLY,
            "undo": labels.TOOL_RUN_FAIL_UNDO,
            "choose": labels.TOOL_RUN_FAIL_CHOOSE,
            "action": labels.TOOL_RUN_FAIL_ACTION,
            "action_apply": labels.TOOL_RUN_FAIL_WRITE,
        }.get(phase, labels.TOOL_RUN_FAIL_STEP)
        detail = display.adapter_error(self.adapter, message) if phase == "audit" else message
        self._set_message(banner(detail=detail[:400]), "danger")
        self._log_lines((f"{what} did not finish: {message}{safe}",))
        if phase in {"undo", "action_apply"} or (phase == "apply" and self._protected_apply()):
            self.wrote.emit(self.adapter.key if self.adapter else "")
        self._update()

    def _set_message(self, text: str, tone: str) -> None:
        self.message_label.setText(text)
        self.message_label.setProperty("tone", tone)
        style = self.message_label.style()
        if style is not None:
            style.unpolish(self.message_label)
            style.polish(self.message_label)
        self.message_label.setVisible(bool(text))

    # The table -------------------------------------------------------------------------------

    def visible_rows(self) -> tuple[ToolRow, ...]:
        """The rows the live filters let through (all of them without one)."""

        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        active = [
            (spec, value)
            for spec in filters
            if spec.live and spec.match is not None
            for value in (self.filter_value(spec.key),)
            if value
        ]
        if not active:
            return self._rows
        return tuple(
            row
            for row in self._rows
            if all(spec.match is not None and spec.match(row, str(value)) for spec, value in active)
        )

    def _paged_results(self) -> bool:
        return bool(getattr(self.adapter, "pages", False))

    def _ordered_result_rows(self) -> tuple[ToolRow, ...]:
        rows = self.visible_rows()
        header = self.table.horizontalHeader()
        column = header.sortIndicatorSection()
        if column < 0:
            return rows

        collator = QCollator()

        def value(row: ToolRow) -> str:
            if column == 0:
                return ""
            if column <= len(row.cells):
                return row.cells[column - 1]
            return row.why

        return tuple(
            sorted(
                rows,
                key=lambda row: collator.sortKey(value(row)),
                reverse=header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder,
            )
        )

    def _result_sort_changed(self, _column: int, _order: Qt.SortOrder) -> None:
        if not self._paged_results() or self.table.signalsBlocked():
            return
        selected = self._selected_row()
        if selected is not None:
            for index, row in enumerate(self._ordered_result_rows()):
                if row.key == selected.key:
                    self._result_page = index // self._result_page_size
                    break
        self._fill_table()

    def _show_result_page(self, page: int) -> None:
        self._result_page = page
        self._fill_table()

    def _change_result_page_size(self, size: int) -> None:
        self._result_page_size = size
        if self._result_layout is not None:
            self._result_layout.set_page_size(size)
        self._show_result_page(0)

    def _fill_table(self) -> None:
        adapter = self.adapter
        why_heading = adapter.why_column if adapter else ""
        columns = ("", *adapter.columns) if adapter else ("",)
        if why_heading:
            columns += (why_heading,)
        paged = self._paged_results()
        rows = self._ordered_result_rows() if paged else self.visible_rows()
        self._result_rows_available = len(rows)
        if paged:
            self._result_page = max(
                0, min(self._result_page, (len(rows) - 1) // self._result_page_size)
            )
            start = self._result_page * self._result_page_size
            rows = rows[start : start + self._result_page_size]
        panel = self.picture_panel
        selected = self._selected_row()
        self._rows_by_key = {row.key: row for row in self._rows}
        self.table.blockSignals(True)
        self.table.setSortingEnabled(False)
        self.table.clear()
        self.table.setColumnCount(len(columns))
        # Existing layouts use the English schema, including keys for empty or repeated headers.
        self.table.setHorizontalHeaderLabels(list(columns))
        if self._session_factory is not None and self._result_layout is None:
            self._result_column_ids = table_column_ids(self.table.model())
        if viewing_draft():
            self.table.setHorizontalHeaderLabels(
                [display.adapter_text(adapter, text) for text in columns]
            )
        self.table.setRowCount(len(rows))
        self.table.setColumnHidden(0, not self._writes)
        self._fill_generation += 1
        fill = (rows, columns, why_heading, panel, selected)
        if not getattr(adapter, "fill_in_batches", False) or len(rows) <= FILL_BATCH:
            self._fill_rows(fill, 0, len(rows))
            self._finish_fill(fill)
            return
        # 0.8.61: a long list fills a batch per event-loop turn, so the window stays
        # responsive; a newer fill ends the older one's batches.
        self._fill_rows(fill, 0, FILL_BATCH)
        generation = self._fill_generation

        def step(first: int) -> None:
            if generation != self._fill_generation or self._closed:
                return
            last = min(first + FILL_BATCH, len(rows))
            self._fill_rows(fill, first, last)
            if last < len(rows):
                QTimer.singleShot(0, self, lambda: step(last))
            else:
                self._finish_fill(fill)

        QTimer.singleShot(0, self, lambda: step(FILL_BATCH))

    @property
    def filling(self) -> bool:
        """Whether a batched fill (``fill_in_batches``) still has rows to add."""

        return self._filling

    def _fill_rows(self, fill: tuple[Any, ...], first: int, last: int) -> None:
        rows, columns, why_heading, panel, _selected = fill
        self._filling = last < len(rows)
        for index in range(first, last):
            row = rows[index]
            words, explanation, tip = row.text_for_display()
            check = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if row.selectable and self._writes:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            check.setFlags(flags)
            checked = (
                self._checks.get(row.key, _starts_checked(row)) and row.selectable and self._writes
            )
            check.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            check.setData(_ROW_KEY_ROLE, row.key)
            check.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                labels.TOOL_RUN_CHANGE(item=words[0] if words else row.key),
            )
            self.table.setItem(index, 0, check)
            cells = [check] if panel is not None else None
            for column, value in enumerate(words, start=1):
                cell = QTableWidgetItem(value)
                cell.setToolTip(tip or value)
                if column == 1:
                    font = cell.font()
                    font.setBold(True)
                    cell.setFont(font)
                self.table.setItem(index, column, cell)
                if cells is not None:
                    cells.append(cell)
            if why_heading:
                why = QTableWidgetItem(
                    explanation
                    if not row.needs_choice
                    else labels.TOOL_RUN_NEEDS_CHOICE(why=explanation)
                )
                why.setToolTip(explanation)
                self.table.setItem(index, len(columns) - 1, why)
                if cells is not None:
                    cells.append(why)
            if panel is not None and cells is not None:
                panel.decorate_row(row, cells)

    def _finish_fill(self, fill: tuple[Any, ...]) -> None:
        rows, columns, _why, panel, selected = fill
        self._filling = False
        header = self.table.horizontalHeader()
        if self._result_layout is None:
            sort_before = (header.sortIndicatorSection(), header.sortIndicatorOrder())
            self._install_result_layout(columns, panel)
            if self._paged_results() and sort_before != (
                header.sortIndicatorSection(),
                header.sortIndicatorOrder(),
            ):
                self._fill_table()
                return
        # A read-only tool has no check boxes (nothing to choose to change).
        self.table.setColumnHidden(0, not self._writes)
        with QSignalBlocker(header):
            self.table.setSortingEnabled(not self._paged_results())
            if self._result_layout is None and not self._paged_results():
                header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        restored = selected is not None and self.select_key(selected.key, navigate=False)
        if panel is not None and rows and not restored:
            self.table.selectRow(0)
        self.table.blockSignals(False)
        self.empty_state.refresh()
        self._selection_changed()

    def _install_result_layout(
        self, columns: tuple[str, ...], panel: ToolPicturePanel | None
    ) -> None:
        adapter = self.adapter
        header = self.table.horizontalHeader()
        fit = getattr(panel, "results_fit", RESULTS_FIT)
        fitter = fitter_for(self.table)
        if fitter is not None and fitter.fit is not fit:
            shiboken6.delete(fitter)
            fitter = None
        widths: Sequence[int] = getattr(adapter, "column_widths", ())
        defaults = (
            36,
            *(
                widths[index - 1] if index <= len(widths) else (220 if index <= 2 else 110)
                for index in range(1, len(columns))
            ),
        )
        stretch = bool(getattr(adapter, "stretch_why", False))
        if adapter is not None and self._session_factory is not None:
            if fitter is not None:
                shiboken6.delete(fitter)
            for logical in range(header.count()):
                header.moveSection(header.visualIndex(logical), logical)
            self._result_layout = PersistentTableBehavior(
                self.table,
                self._session_factory,
                table_id=f"tool-{adapter.key}",
                default_widths=defaults,
                default_sort_column=-1,
                default_page_size=self._result_page_size if self._paged_results() else None,
                sorts_loaded_rows=True,
                remember_order=True,
                column_ids=self._result_column_ids,
                fit=fit,
            )
            if self._result_layout.page_size is not None:
                self._result_page_size = self._result_layout.page_size
            return
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(stretch)
        with fitter.setting_widths() if fitter is not None else nullcontext():
            for column, width in enumerate(defaults):
                self.table.setColumnWidth(column, width)
        if fitter is None:
            fit_table(self.table, fit)

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            key = item.data(_ROW_KEY_ROLE)
            if isinstance(key, str):
                self._checks[key] = item.checkState() == Qt.CheckState.Checked
            self._update()

    def _selection_changed(self) -> None:
        """Present the complete result beside the table."""

        adapter = self.adapter
        row = self._selected_row()
        if self.picture_panel is not None:
            self.picture_panel.show_row(row)
        elif row is None or adapter is None:
            self.details.clear()
        elif getattr(adapter, "has_details", False):
            self.details.setPlainText(cast(Any, adapter).details_text(row))
        else:
            words, explanation, _ = row.text_for_display()
            facts = [
                f"{display.adapter_text(adapter, heading)}\n{value}"
                for heading, value in zip(adapter.columns, words, strict=False)
                if value
            ]
            if explanation:
                heading = (
                    display.adapter_text(adapter, adapter.why_column)
                    if adapter.why_column
                    else labels.TOOL_RUN_WHY()
                )
                facts.append(f"{heading}\n{explanation}")
            self.details.setPlainText("\n\n".join(facts))
        self._update()

    def update_review_rows(self, rows: Sequence[ToolRow]) -> None:
        """Store local choices made in the picture panel and require a fresh preview."""

        if self.picture_panel is None or self.busy:
            return
        self._rows = tuple(rows)
        self._preview = None
        self._preview_service = None
        self._fill_table()

    # The empty table (5A) ----------------------------------------------------------------------

    def _live_filter_words(self) -> str:
        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        return next(
            (
                self._filter_words(spec)
                for spec in filters
                if spec.live and self.filter_value(spec.key)
            ),
            "",
        )

    def _filter_words(self, spec: ToolFilter) -> str:
        """0.9.8: a filter's value as the person sees it: a choice's words, not its key
        ("left_out")."""

        value = self.filter_value(spec.key)
        if spec.kind != "choice":
            return str(value)
        words = next((words for words, data in spec.choices if data == value), str(value))
        return words if spec.choices_are_data else display.adapter_text(self.adapter, words)

    def _empty_text(self) -> str:
        if self.adapter is None or (self.busy and not self._rows):
            return ""
        if self._rows:
            words = self._live_filter_words()
            return labels.TOOL_RUN_NONE_MATCH(query=words) if words else ""
        if self._audit_summary is None:
            if not getattr(self.adapter, "audit_available", True):
                # 0.9.8: nothing to audit yet (a repair opened without tracks): what to do, not
                # what an audit would read.
                return display.adapter_text(self.adapter, self.adapter.description)
            if not self._writes:
                return (
                    labels.TOOL_RUN_EMPTY_READ_KEEPS
                    if self._keeps()
                    else labels.TOOL_RUN_EMPTY_READ
                )()
            return (
                labels.TOOL_RUN_EMPTY_WRITE_KEEPS if self._keeps() else labels.TOOL_RUN_EMPTY_WRITE
            )()
        headline, note = self._audit_summary
        summary = f"{headline.rstrip('.')}."
        if note:
            summary += f" {note[:1].upper()}{note[1:].rstrip('.')}."
        return summary

    def _empty_action_text(self) -> str:
        return labels.TOOL_RUN_CLEAR_FILTER() if self._rows else ""

    def _empty_action(self) -> None:
        if self._rows:
            filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
            for spec in filters:
                widget = self._filter_widgets.get(spec.key)
                if spec.live and isinstance(widget, QLineEdit):
                    widget.clear()
                elif spec.live and isinstance(widget, QComboBox):
                    # 0.9.8: a live choice goes back to its first entry (it was left as it was).
                    widget.setCurrentIndex(0)
            return

    def select_key(self, key: str, *, navigate: bool = True) -> bool:
        """Select the listed row of one result (its key); False when it is not listed."""

        for index in range(self.table.rowCount()):
            item = self.table.item(index, 0)
            if item is not None and item.data(_ROW_KEY_ROLE) == key:
                self.table.selectRow(index)
                return True
        if navigate and self._paged_results():
            for index, row in enumerate(self._ordered_result_rows()):
                if row.key == key:
                    self._show_result_page(index // self._result_page_size)
                    return self.select_key(key, navigate=False)
        return False

    def set_checked(self, keys: Sequence[str]) -> None:
        """Check exactly these listed rows (the ones that can be checked)."""

        wanted = set(keys)
        if self._paged_results():
            self._checks.update(
                (row.key, row.key in wanted) for row in self.visible_rows() if row.selectable
            )
        blocked = self.table.blockSignals(True)
        try:
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 0)
                if item is not None and item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    key = item.data(_ROW_KEY_ROLE)
                    checked = key in wanted
                    self._checks[key] = checked
                    item.setCheckState(
                        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                    )
        finally:
            self.table.blockSignals(blocked)
        self._update()

    def _selected_row(self) -> ToolRow | None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return None
        item = self.table.item(indexes[0].row(), 0)
        return self._rows_by_key.get(item.data(_ROW_KEY_ROLE)) if item is not None else None

    def _row_menu(self, position: QPoint | None) -> None:
        row = self._selected_row()
        typed = str(getattr(self.adapter, "free_choice", "") or "")
        if row is None or not (row.choices or typed):
            return
        if self._tool_command_blocked():
            return
        menu = QMenu(self)
        menu.setObjectName("toolRunChoiceMenu")
        for value in row.choices:
            action = menu.addAction(labels.TOOL_RUN_USE(value=value))
            action.triggered.connect(lambda _checked=False, choice=value: self.choose(row, choice))
        if typed:
            if row.choices:
                menu.addSeparator()
            action = menu.addAction(display.adapter_text(self.adapter, typed))
            action.setObjectName("toolRunTypedChoice")
            action.triggered.connect(lambda _checked=False: self.choose_typed(row))
        anchor = (
            self.table.viewport().mapToGlobal(position)
            if position is not None
            else self.choose_button.mapToGlobal(QPoint(0, self.choose_button.height()))
        )
        menu.popup(anchor)

    # State -----------------------------------------------------------------------------------

    def _planned(self, rows: Sequence[ToolRow]) -> list[ToolRow]:
        """0.9.8: the checked rows Preview plans (an adapter's ``previews``; by default all of
        them). Plex artist items keeps the duplicate items checked for its merge action, but
        its Preview repairs only the repairable items: they are not counted as previewed."""

        previews = getattr(self.adapter, "previews", None)
        return [row for row in rows if previews(row)] if callable(previews) else list(rows)

    def _planned_query(self) -> dict[str, Any]:
        """0.9.8: what a preview depends on of the filters and options: a live filter only
        narrows the listed rows (typing in it no longer makes a preview out of date)."""

        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        live = {spec.key for spec in filters if spec.live}
        return {key: value for key, value in self.query().items() if key not in live}

    def _preview_current(self, checked: Sequence[ToolRow] | None = None) -> bool:
        rows = self.checked_rows() if checked is None and self._preview is not None else checked
        return (
            self._preview is not None
            and rows is not None
            and tuple(row.key for row in self._planned(rows)) == self._previewed_keys
            and self._options_now() == self._previewed_options
            and (self._previewed_query is None or self._planned_query() == self._previewed_query)
        )

    def _preview_change_warning(self, *, short: bool = False) -> str:
        if self._options_now() != self._previewed_options:
            return labels.TOOL_RUN_SHORT_OPTIONS() if short else labels.TOOL_RUN_STALE_OPTIONS()
        if self._previewed_query is not None and self._planned_query() != self._previewed_query:
            return labels.TOOL_RUN_SHORT_FILTERS() if short else labels.TOOL_RUN_STALE_FILTERS()
        return labels.TOOL_RUN_SHORT_CHOICE() if short else labels.TOOL_RUN_STALE_CHOICE()

    def current_step(self, checked: Sequence[ToolRow] | None = None) -> int:
        if not self._writes:
            # 0.8.58: Choose what to check, Run (also while a paused run can go on), Results.
            if self._runner.phase == "audit" or self.audit_run.can_continue:
                return STEP_RUN
            return STEP_RESULTS if self._audit_summary is not None else STEP_CHOOSE
        if self._runner.phase == "undo":
            return STEP_UNDO
        if self._runner.phase in {"apply", "action_apply"} or (
            self._applied is not None and self._applied.paused
        ):
            return STEP_APPLY
        if self._runner.phase == "audit" and self._refresh:
            return STEP_AUDIT
        if self._runner.phase == "preview" or self._preview_current(checked):
            return STEP_PREVIEW
        if self._undo_operation is not None and self._applied is not None:
            return STEP_UNDO
        if self._applied is not None:
            return STEP_APPLY
        if self._audit_summary is not None:
            return STEP_REVIEW
        return STEP_AUDIT

    def _update(self) -> None:
        adapter = self.adapter
        busy_reason = self._tool_busy_reason()
        busy = bool(busy_reason)
        checked = self.checked_rows()
        step = self.current_step(checked)
        if step != self.steps.current:
            self.steps.set_current(step)
        noun = adapter.noun if adapter else "change"
        state = self.audit_run.state
        apply_paused = self._applied is not None and self._applied.paused
        self.audit_button.setText(
            labels.TOOL_RUN_AGAIN()
            if self._audited_at or state in {"paused", "stopped"}
            else labels.TOOL_RUN_AUDIT()
        )
        set_action_blocker(
            self.audit_button,
            busy_reason,
            enabled=adapter is not None
            and bool(getattr(adapter, "audit_available", True))
            and not apply_paused,
        )
        can_continue = self._can_continue()
        self.continue_button.setToolTip(
            busy_reason
            or (
                labels.TOOL_RUN_CONTINUE_APPLY() if apply_paused else labels.TOOL_RUN_CONTINUE_TIP()
            )
        )
        if self.busy and self.job.cancellation is not None:
            self.continue_button.setToolTip(labels.TOOL_RUN_CONTINUE_PICTURE())
        self.continue_button.setVisible(can_continue)
        self.continue_button.setEnabled(can_continue)
        if not busy:
            self._show_job_checkpoint(can_continue, apply_paused)
        more_pages = self._next_page is not None and not self.audit_run.can_continue
        self.load_more_button.setVisible(more_pages)
        set_action_blocker(self.load_more_button, busy_reason, enabled=more_pages)
        self._update_result_pager(busy)
        set_action_blocker(self.more_button, busy_reason, enabled=adapter is not None)
        for widget in (*self._filter_widgets.values(), *self._option_boxes.values()):
            widget.setEnabled(not busy)
        self.lower_tabs.setVisible(not self.log.document().isEmpty())
        self.details.setVisible(self.picture_panel is None and bool(self._rows))
        if self.picture_panel is not None:
            self.picture_panel.setEnabled(not busy)
        self.empty_state.refresh()
        planned = len(self._planned(checked))
        # 0.9.8: a tool's preview plans at most ``preview_limit`` rows: the button promises no
        # more, and the selection line says how many wait for the next preview.
        declared = getattr(adapter, "preview_limit", None)
        limit = declared if isinstance(declared, int) and 0 < declared < planned else planned
        limited = limit < planned
        self.preview_button.setText(
            display.preview_count(limit, noun) if planned else labels.TOOL_RUN_PREVIEW()
        )
        set_action_blocker(
            self.preview_button, busy_reason, enabled=bool(planned) and not apply_paused
        )
        preview_current = self._preview_current(checked)
        ready = (
            self._preview is not None
            and self._ready_to_apply(self._preview)
            and preview_current
            and not busy
            and not apply_paused
        )
        self.apply_button.setEnabled(ready)
        # 0.9.8: a preview that went out of date keeps its Apply in view, unavailable, and says
        # why (before, Apply vanished while a live filter was typed in).
        stale = (
            self._preview is not None
            and self._ready_to_apply(self._preview)
            and not preview_current
            and not busy
        )
        self.apply_button.setVisible(ready or stale or self._runner.phase == "apply")
        self.apply_button.setToolTip(
            busy_reason
            or (
                (
                    labels.TOOL_RUN_APPLY_READY()
                    if self._apply_changes_files()
                    else labels.EFFECT_CONFIRM()
                    if self._preview is not None and self._preview.spec is not None
                    else labels.TOOL_RUN_REQUEST()
                )
                if ready
                else self._preview_change_warning()
                if stale
                else labels.TOOL_RUN_PREVIEW_REQUIRED()
            )
        )
        # 0.9.8: the last write's Undo stays in view while a new preview is made (it hid).
        self.undo_button.setVisible(
            self._undo_operation is not None or bool(getattr(adapter, "show_undo", False))
        )
        set_action_blocker(
            self.undo_button,
            busy_reason or self._undo_selection_reason(),
            enabled=self._undo_operation is not None and not apply_paused,
        )
        self.preview_button.setVisible(
            self._writes and (bool(checked) or step in {STEP_REVIEW, STEP_PREVIEW})
        )
        preview_main = step == STEP_REVIEW or (step == STEP_PREVIEW and not ready)
        for button, kind in (
            (self.audit_button, "primary" if step == STEP_AUDIT else "quiet"),
            (self.preview_button, "primary" if preview_main else "quiet"),
        ):
            if button.property("kind") != kind:
                button.setProperty("kind", kind)
                restyle(button)
        selected = self._selected_row()
        typed = bool(getattr(adapter, "free_choice", ""))
        self.choose_button.setVisible(any(row.choices for row in self._rows) or typed)
        set_action_blocker(
            self.choose_button,
            busy_reason,
            enabled=selected is not None and (bool(selected.choices) or typed),
        )
        total = len(self._rows)
        shown = self.table.rowCount()
        waiting = sum(row.needs_choice for row in self._rows)
        if total:
            parts = [labels.TOOL_RUN_SELECTION(selected=len(checked), total=total)]
        elif self._audit_summary is not None:
            parts = [labels.TOOL_RUN_NONE_SELECTED()]
        else:
            parts = [labels.TOOL_RUN_BEGIN()]
        if total and shown != total:
            parts.append(labels.TOOL_RUN_SHOWN(shown=shown))
        if waiting:
            parts.append(labels.TOOL_RUN_WAITING(count=waiting))
        if limited:
            parts.append(labels.TOOL_RUN_PREVIEW_LIMIT(limit=limit, n=planned))
        if self._preview is not None and not preview_current:
            parts.append(self._preview_change_warning(short=True))
        self.selection_label.setText(" · ".join(parts))
        if not self._writes:
            self._update_read_only(step, total, shown)

    def _update_result_pager(self, busy: bool) -> None:
        paged = self._paged_results() and self._audit_summary is not None
        self.results_pager.setVisible(paged)
        self._result_cap_note.setVisible(paged and self._result_cap)
        if not paged:
            return
        self.results_pager.set_state(
            self._result_page,
            self._result_page_size,
            self._result_rows_available if self._result_count_known else None,
            loaded_rows=self._result_rows_available,
            capped=self._result_cap,
        )
        self.results_pager.setEnabled(not busy)
        if self._result_cap:
            self._result_cap_note.setText(labels.TOOL_RUN_CAP(count=len(self._rows)))

    def _update_read_only(self, step: int, total: int, shown: int) -> None:
        """0.8.58: a read-only tool's bar: Run (Run again), and what it found; it has no
        Preview, Apply, Undo or chosen values."""

        for button in (self.preview_button, self.apply_button, self.undo_button):
            button.hide()
        self.choose_button.hide()
        state = self.audit_run.state
        self.audit_button.setText(
            labels.TOOL_RUN_RUN_AGAIN()
            if self._audited_at or state in {"paused", "stopped"}
            else labels.TOOL_RUN_RUN()
        )
        kind = "quiet" if step == STEP_RESULTS else "primary"
        if self.audit_button.property("kind") != kind:
            self.audit_button.setProperty("kind", kind)
            restyle(self.audit_button)
        if total:
            parts = [labels.TOOL_RUN_RESULTS_COUNT(n=total)]
            if shown != total:
                parts.append(labels.TOOL_RUN_SHOWN(shown=shown))
        elif self._audit_summary is not None:
            parts = [labels.TOOL_RUN_NOTHING_FOUND()]
        else:
            parts = [labels.TOOL_RUN_CHOOSE_THEN_RUN()]
        self.selection_label.setText(" · ".join(parts))

    def _show_job_checkpoint(self, can_continue: bool, apply_paused: bool) -> None:
        self.progress_box.setVisible(can_continue)
        self.pause_button.hide()
        paused_audit = can_continue and not apply_paused and self.audit_run.paused
        # 0.8.61: a paused write can be cancelled when its tool can end the paused run.
        paused_write = (
            can_continue and apply_paused and callable(getattr(self.adapter, "cancel_apply", None))
        )
        self.cancel_button.setVisible(paused_audit or paused_write)
        self.cancel_button.setEnabled(paused_audit or paused_write)
        if not can_continue:
            self.job.state = "idle"
            return
        if apply_paused:
            self.job.state = "paused"
            checkpoint = self._apply_scope
        else:
            self.job.state = "paused" if paused_audit else "stopped"
            checkpoint = self._audit_scope
        self.job.controls = (
            ITEM_LOOP
            if paused_audit
            else JobControls(
                pause=True,
                stop=paused_write,
                continue_after_stop=True,
                writes_files=apply_paused and self._apply_changes_files(),
            )
        )
        if checkpoint is not None:
            self.job.progress = checkpoint
        self._set_progress()

    def _back(self) -> None:
        self.back_requested.emit()

    def shutdown(self) -> None:
        self._closed = True
        self.job.request_cancel()
        self._cancel.set()
        self._runner.discard()


__all__ = [
    "READ_ONLY_STEP_NAMES",
    "STEP_NAMES",
    "ActionOutcome",
    "ApplyOutcome",
    "AuditOutcome",
    "PreviewOutcome",
    "StepIndicator",
    "ToolAction",
    "ToolAdapter",
    "ToolFilter",
    "ToolOption",
    "ToolPicturePanel",
    "ToolRow",
    "ToolRunPage",
    "ago",
    "step_names",
    "tool_results_with_detail",
    "tool_writes",
]
