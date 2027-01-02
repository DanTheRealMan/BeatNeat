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

0.9.9: the page's parts live in their own files (``tool_model.py``: rows, outcomes and the
adapter; ``tool_steps.py``, ``tool_header.py``, ``tool_chips.py``, ``tool_status_line.py``,
``tool_changes.py``, ``tool_inspector.py``, ``tool_action_bar.py`` and ``tool_shell.py``); this
module still offers their names.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any, Final, Literal, cast

import shiboken6
from PySide6.QtCore import QObject, QPoint, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.job_progress import ScopeProgress
from beatneat.db.engine import SessionFactory
from beatneat.db.ui_state_repository import LIST_PAGE_SIZES
from beatneat.messages import Catalog, Message, current_catalog, using_catalog, viewing_draft
from beatneat.ui import review_messages as labels
from beatneat.ui import tool_run_labels as display
from beatneat.ui.action_availability import ask_at_click, report_blocker, set_action_blocker
from beatneat.ui.action_icons import mark_write_action
from beatneat.ui.audit_controls import AuditInterrupted, AuditRun
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.external_edits import collect_write_result, display_write_result
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.job_choices import ask_cancel, cancel_question, start_choice
from beatneat.ui.notices import show_notice
from beatneat.ui.page_controls import PageControls
from beatneat.ui.page_parts import keep_out
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.system_error_words import plain_words
from beatneat.ui.table_fit import fit_table, fitter_for
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    SortableHeaderView,
    attach_empty_state,
    table_column_ids,
)
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.tool_action_bar import ToolRunFooter
from beatneat.ui.tool_changes import (
    ROW_KEY_ROLE,
    CellNote,
    change_cell,
    change_item,
    mark_left_out,
    result_widths,
    results_fit,
)
from beatneat.ui.tool_chips import CountChips, FilterRow, OptionRow
from beatneat.ui.tool_header import ToolRunHeader, Touch
from beatneat.ui.tool_inspector import (
    InspectorAction,
    ToolPicturePanel,
    tool_results_with_detail,
)
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.tool_list_facts import Listed, ListFacts, Ticks, facts_of, starts_ticked
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    NextStep,
    PreviewOutcome,
    RowText,
    ToolAction,
    ToolAdapter,
    ToolFilter,
    ToolOption,
    ToolRow,
    tool_writes,
)
from beatneat.ui.tool_page_view import (
    ToolPageView,
    check_again_words,
    on_new_page,
    page_message,
)
from beatneat.ui.tool_recheck import (
    CheckedAgain,
    ListedAgain,
    Written,
    after_a_write,
    changed_by,
    chip_changes,
    finished,
    left_after,
    merged,
    not_as_seen,
    same_proposal,
    undo_rows,
    unsure,
    why_unticked,
)
from beatneat.ui.tool_scope import ScopeCards
from beatneat.ui.tool_shell import TEXT_WIDTH, bind_tool_keys
from beatneat.ui.tool_sort import sorted_at_once, sorted_in_steps
from beatneat.ui.tool_status_line import ToolRunJob, ToolRunProgress, ToolRunSummary, ago
from beatneat.ui.tool_steps import (
    READ_ONLY_STEP_NAMES,
    STEP_APPLY,
    STEP_AUDIT,
    STEP_CHOOSE,
    STEP_NAMES,
    STEP_PREVIEW,
    STEP_RESULTS,
    STEP_REVIEW,
    STEP_RUN,
    STEP_UNDO,
    StepIndicator,
    step_names,
)
from beatneat.ui.window_jobs import ITEM_LOOP, JobControls
from beatneat.ui.window_widgets import set_counted_progress
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write


def audit_key(adapter: ToolAdapter) -> str:
    """0.9.9: the key a tool's last check is saved under, counted again and read back with: its
    optional ``audit_key``, else its ``key``. The tasks of one tool share its key, and each has
    a check of its own. ``wrote`` names the tool: its listeners keep nothing under that key."""

    return str(getattr(adapter, "audit_key", "") or adapter.key)


def _worker_presentation(adapter: object) -> AbstractContextManager[None]:
    """Capture a catalog on the GUI thread only for adapters that build display text.

    Service factories run outside the scope. Tools that render original rows on the GUI
    thread keep their English worker context, as do the messages copied to the support log.
    A redesigned page's tool (0.9.9) builds its texts from messages, so it has the catalog.
    """

    if on_new_page(adapter):
        return using_catalog(current_catalog())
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


_ROW_KEY_ROLE: Final = ROW_KEY_ROLE
# The Results tab keeps this many lines (the windows' logs kept 3,000-5,000).
LOG_LINES: Final = 5_000
# Bound a turn by both time and row count. Decorated rows can cost much more than plain ones.
FILL_BATCH: Final = 250
FILL_TURN: Final = 0.02
# 0.9.9: up to this many changed rows are written into the list as it stands.
FEW_ROWS: Final = 100
# 0.9.9: a longer list is sorted in turns of the event loop, each about this many seconds.
SORT_AT_ONCE: Final = 5_000
SORT_TURN: Final = 0.05
WRITE_FOOTNOTE: Final = labels.TOOL_RUN_WRITE_FOOTNOTE.text
READ_ONLY_FOOTNOTE: Final = labels.TOOL_RUN_READ_FOOTNOTE.text


@dataclass(frozen=True, slots=True)
class _BoundToolPreview:
    result: PreviewOutcome
    service: Any = field(repr=False)


@dataclass(frozen=True, slots=True)
class _CheckedList:
    """What a check found, and the list with it, counted beside the window's thread."""

    outcome: AuditOutcome
    # The list this check goes on from (None: it lists everything anew).
    before: tuple[ToolRow, ...] | None
    facts: ListFacts
    # The list that the person saw, when its ticks are kept, and which of the found results are
    # not what they saw there (and whether each is new).
    seen: tuple[ToolRow, ...] = ()
    other: tuple[tuple[str, bool], ...] | None = None


@dataclass(frozen=True, slots=True)
class _UndoReview:
    adapter: Any
    outcome: ApplyOutcome
    service: Any = field(repr=False)
    preview: PreviewOutcome


@dataclass(frozen=True, slots=True)
class _Again:
    """The rows being checked again after a write, and what they become if that does not end."""

    written: Written
    otherwise: Mapping[str, ToolRow | None] | None
    undone: bool = False
    # How the Apply ended that took these rows (None: a saved choice, an action or an Undo).
    applied: ApplyOutcome | None = None


def _as_now(
    again: _Again, rows: Sequence[ToolRow] | None, adapter: object
) -> dict[str, ToolRow | None]:
    """The rows of a write by their keys as they are now (None: that one is done)."""

    if rows is None:
        if again.otherwise is not None:
            return dict(again.otherwise)
        if again.applied is not None:
            return left_after(again.written, again.applied)
        return {row.key: unsure(row, labels.TOOL_PAGE_UNSURE()) for row in again.written.rows}
    # A row that does not come back is done: the tool looked, and it needs nothing more.
    # A tool that answers for every row it can read did not see a missing one.
    now: dict[str, ToolRow | None] = dict.fromkeys(again.written.keys)
    if getattr(adapter, "recheck_names_all", False):
        refused = {} if again.applied is None else again.applied.left_out
        now = {
            row.key: unsure(row, str(refused.get(row.key) or labels.TOOL_PAGE_UNSURE()))
            for row in again.written.rows
        }
    now.update((row.key, row) for row in rows)
    return now


def _changed_by(again: _Again, now: Mapping[str, ToolRow | None]) -> tuple[str, ...]:
    """The rows whose change (or whose Undo) this was."""

    if again.undone or again.applied is None:
        return again.written.keys
    return changed_by(again.written, again.applied, now)


def _ask(parent: QWidget, title: str, text: str) -> bool:
    return show_notice("question", parent, title, text) == QMessageBox.StandardButton.Yes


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


def _drop_object(target: QObject, *_args: object) -> None:
    if shiboken6.isValid(target):
        shiboken6.delete(target)


class ToolRunPage(QWidget):
    """The page one tool fills in.

    0.9.9: a tool with ``page_style = "scope"`` has the redesigned look (``tool_page_view``);
    every other tool keeps the older five steps until it moves. Both run on this one state: the
    same checks, plan, confirmation, write and Undo."""

    back_requested = Signal()
    help_requested = Signal(str)
    full_tool_requested = Signal(str)
    # (tool key, found, headline): an audit finished (the list's badge follows it).
    audited = Signal(str, int, str)
    # 0.9.9: the same after a write, when only the rows it touched were read again: the number
    # is new, the time of the check is not.
    recounted = Signal(str, int, str)
    # A write or an Undo finished (Activity and the window refresh).
    wrote = Signal(str)
    # 0.8.34 (part SB): the page's step started (True) or ended (False).
    busy_changed = Signal(bool)
    # 0.9.9: a result leads on to another tool (its key).
    open_requested = Signal(str)
    open_filtered_requested = Signal(str, object)
    # 0.9.10: (tool key, paths): open another tool for these files.
    files_requested = Signal(str, object)
    # Show a view of the window (a ``Place``: Review's Approved).
    place_requested = Signal(object)
    # 0.9.9: a confirmation was answered (another tool may have waited for it).
    confirmation_closed = Signal()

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
        if parent is not None:
            keep_out(self)  # Built where it will stand: its parts are styled once, when it shows.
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
        # 0.9.9: a confirmation is open; a change was being planned when the person left.
        self._confirming = False
        self._plan_left = False
        # 0.8.20: Pause, Continue and Cancel of the audit (ui/audit_controls).
        self._ask = ask
        # 0.8.36: a typed value (a tool's ``free_choice``).
        self._ask_text = ask_text
        # 0.8.36 (6A): each row's check (kept while a live filter hides it), where Load more
        # goes on, and what the last audit summed up (the empty table's sentence).
        self._checks = Ticks()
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
        # 0.9.9: the selected result while a tool's own content hides the table.
        self._selected_key = ""
        # What was counted of ``_rows``, and of those that the live filters let through.
        self._facts = ListFacts(())
        self._visible_kept: tuple[object, Listed] = (None, Listed(()))
        # 0.9.9: a long list in the order of a column (the rows, the column and direction, the
        # rows in that order), and the order that is being made.
        self._order: tuple[Any, ...] = ((), None, ())
        self._sorting: tuple[Any, ...] | None = None
        self._hold_update = False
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
        self._waiting_since = 0.0
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(200)
        self._pending_progress: deque[tuple[int, int, str]] = deque(maxlen=1)
        self._progress_timer.timeout.connect(self._refresh_progress)
        # 0.9.9: the redesigned look, built for the first tool that has it. Apply there plans the
        # ticked changes first (``_apply_when_planned``); Cancel drops that plan.
        self._view: ToolPageView | None = None
        self._scoped = False
        self._apply_when_planned = False
        self._plan_cancelled = False
        self._audit_read = 0
        self._audit_total_found = 0
        self._audit_counts: Mapping[str, int] = {}
        # Whether the check that listed the results reached its end, and what it left open.
        self.check_complete = True
        self.left_open = LeftOpen()
        # 0.9.10: whether the person named what the last check looked at (then the list has an
        # answer for each), and how many names they typed.
        self.named, self.names = False, 0
        # Whether the last check covered all that the tool can check: only then is it saved.
        self.checked_whole = False
        # 0.9.9: the scope the listed results were checked with, and that of the running check;
        # the write whose rows are read again, the one Undo takes back, and what is known of the
        # list since its check (see ``_check_written``).
        self._checked_scope: dict[str, Any] | None = None
        self._checking: tuple[dict[str, Any], dict[str, Any]] = ({}, {})
        self._checked_query: dict[str, Any] = {}
        self._continuing = False
        self._check_number = 0
        self._written: Written | None = None
        self._undoable: tuple[str, Written] | None = None
        # The plan that is being written, and what the question before its Undo lists (with the
        # operation that Undo takes back).
        self._confirmed_plan: PreviewOutcome | None = None
        self._undo_lists: tuple[str | None, tuple[ChangeRow, ...]] = (None, ())
        self._again: _Again | None = None
        self._action_taken: tuple[ToolRow, ...] = ()
        self._chosen_key = ""
        self._changed_since: set[str] = set()
        # 0.9.9: a write, a saved change or an Undo ran since the check that the person asked for.
        self._wrote = False
        # Why the rows that came back from an Apply have no tick any more: {row key: reason}.
        self._unticked: dict[str, str] = {}
        self._read_note = ""
        self.has_last_check = False  # an earlier visit's, shown when the tool opens
        # Of a check that did not end: how much it had read, of how much, and why it stopped.
        self._stopped: tuple[int, int, str] | None = None
        self._rest_note = ""
        self._rules_changed_during_check = False
        self._list_outdated = False
        # The focus was on Apply when it was pressed: it goes back there when nothing is written.
        self._focus_on_apply = False
        # What the detail pane offers for a row (Play, Show in Library), set by the window.
        self.row_actions: Callable[[ToolRow], Sequence[InspectorAction]] | None = None
        # 0.8.37 (6A stage 2): the workspace a tool was opened from (None: Tools), and the key
        # of the More action that runs.
        self._origin: str | None = None
        self._runner_action = ""
        self._runner = TaskRunner(self, alert_failure=self._alert_failure)
        self._runner.succeeded.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        self._runner.busy_changed.connect(self.busy_changed)
        self.job = ToolRunJob(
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
        self.page_scroll.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # Tab stops at its parts
        outer.addWidget(self.page_scroll)
        body = QWidget()
        body.setObjectName("toolRunBody")
        self.page_scroll.setWidget(body)
        layout = QVBoxLayout(body)
        self._body_layout = layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.header = ToolRunHeader()
        self.back_button = self.header.back_button
        self.back_button.clicked.connect(self._back)
        self.title_label = self.header.title_label
        self.description_label = self.header.description_label
        self.help_button = self.header.help_button
        self.help_button.clicked.connect(lambda: self.help_requested.emit(self.help_topic))
        self.full_tool_button = self.header.full_tool_button
        self.full_tool_button.clicked.connect(self.open_full_tool)
        self.waiting_label = self.header.waiting_label
        layout.addLayout(self.header)

        self.steps = StepIndicator(write_step="Apply")
        self.steps.setObjectName("toolRunSteps")
        layout.addWidget(self.steps)

        self.summary = ToolRunSummary()
        self.headline_label = self.summary.headline_label
        self.note_label = self.summary.note_label
        # 0.8.36 (6A): an audit that found more than a page reads the next one.
        self.load_more_button = self.summary.load_more_button
        self.load_more_button.clicked.connect(self.load_more)
        layout.addLayout(self.summary)

        self.message_label = QLabel()
        self.message_label.setObjectName("toolRunMessage")
        self.message_label.setWordWrap(True)
        self.message_label.hide()
        layout.addWidget(self.message_label)

        # 0.8.36 (6A): the tool's filters (an audit reads them; a live one narrows the list).
        self.filters_row = FilterRow()
        self.filters_row.changed.connect(self._filter_changed)
        self.filters_row.submitted.connect(self.restart_or_audit)
        layout.addWidget(self.filters_row)

        self.options_row = OptionRow()
        self.options_row.changed.connect(self._option_changed)
        layout.addWidget(self.options_row)

        self.progress_box = ToolRunProgress()
        self.progress_bar = self.progress_box.progress_bar
        self.progress_label = self.progress_box.progress_label
        self.pause_button = self.progress_box.pause_button
        self.pause_button.clicked.connect(self.pause)
        self.continue_button = self.progress_box.continue_button
        self.continue_button.clicked.connect(self.continue_audit)
        # 0.8.61: Pause, Continue and Cancel (no Stop); Cancel asks first.
        self.cancel_button = self.progress_box.cancel_button
        self.cancel_button.clicked.connect(self.cancel)
        layout.addWidget(self.progress_box)

        self.table = QTableWidget(0, 1)
        self.table.setObjectName("toolRunTable")
        self.table.setAccessibleName(labels.TOOL_RUN_AUDIT_RESULTS())
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Tab leaves the list for Why and Apply; the arrow keys go through it.
        self.table.setTabKeyNavigation(False)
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
        self.lower_tabs.tabBar().setAccessibleName(labels.TOOL_RUN_HISTORY())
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

        self.footer = self._footer_frame = ToolRunFooter()
        self.selection_label = self.footer.selection_label
        self.more_button = self.footer.more_button
        self.more_menu = self.footer.more_menu
        self.more_menu.aboutToShow.connect(self._refresh_more_menu)
        self.choose_button = self.footer.choose_button
        self.choose_button.clicked.connect(lambda: self._row_menu(None))
        self.audit_button = self.footer.audit_button
        self.audit_button.clicked.connect(self.restart_or_audit)
        self.preview_button = self.footer.preview_button
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = self.footer.apply_button
        self.apply_button.clicked.connect(self.apply)
        self.undo_button = self.footer.undo_button
        self.undo_button.clicked.connect(self.undo)
        outer.addWidget(self.footer)
        self.footnote = QLabel(labels.TOOL_RUN_WRITE_FOOTNOTE())
        self.footnote.setObjectName("toolRunFootnote")
        self.footnote.setProperty("typeStyle", "caption")
        self.footnote.setWordWrap(True)
        self.footnote.setMaximumWidth(TEXT_WIDTH)
        layout.addWidget(self.footnote)
        self._escape_key = bind_tool_keys(
            self,
            self.back_button,
            self.audit_button,
            self.continue_button,
            self.preview_button,
            self.apply_button,
            self.undo_button,
        )
        # What the older look calls these parts (``_show_look`` points them at the shown look).
        self._classic_parts: dict[str, object] = {}
        self._classic_delegate = self.table.itemDelegate()
        self._update()

    # The two looks (0.9.9) --------------------------------------------------------------------

    def _show_look(self, *, scoped: bool) -> None:
        """Show the redesigned look (``scoped``) or the older one, with the page's one table.

        The page's own names for its parts (``apply_button``, ``steps``, ...) then mean the
        shown look's, so everything that drives or reads the page is the same for both."""

        if scoped == self._scoped:
            return
        view = self._make_view()
        self._scoped = scoped
        # The shown look decides what Escape does: two keys would answer to neither.
        self._escape_key.setEnabled(not scoped)
        self.page_scroll.setVisible(not scoped)
        self.footer.setVisible(not scoped)
        view.shell.setVisible(scoped)
        for name, part in (view.parts if scoped else self._classic_parts).items():
            setattr(self, name, part)
        if scoped:
            self.table.setItemDelegate(view.delegate)
            view.shell.set_body(self.table)
            view.shell.add_below(self.results_pager, self._result_cap_note, self.lower_tabs)
            self.lower_tabs.hide()
        else:
            self.table.setItemDelegate(self._classic_delegate)
            self.results_splitter.insertWidget(0, self.table)
            self.splitter.addWidget(self.lower_tabs)
            before = self._body_layout.indexOf(self.footnote)
            self._body_layout.insertWidget(before, self.results_pager)
            self._body_layout.insertWidget(before + 1, self._result_cap_note)
        self.set_origin(self._origin)

    def _make_view(self) -> ToolPageView:
        if self._view is None:
            self._view = ToolPageView(self)
            self._classic_parts = {name: getattr(self, name) for name in self._view.parts}
            cast(QVBoxLayout, self.layout()).addWidget(self._view.shell)
        return self._view

    def prepare_look(self) -> bool:
        """Build one more part of the redesigned look, before a tool is opened here. False: all
        of it is there."""

        if self._scoped:
            return False
        if self._view is None:
            self._make_view()
        else:
            self._show_look(scoped=True)
            self._view.shell.set_inspector(self._view.why)
        return True

    @staticmethod
    def worker_presentation(adapter: object) -> AbstractContextManager[None]:
        return _worker_presentation(adapter)

    def _say(self, message: Message) -> Message:
        """The shown look's words: the redesigned pages say Check, not Audit."""

        return page_message(message) if self._scoped else message

    @property
    def help_topic(self) -> str:
        from beatneat.ui.guide_tasks import TASK_TOPICS

        adapter = self.adapter
        return TASK_TOPICS.get(adapter.key, adapter.help_topic) if adapter else ""

    def open_full_tool(self) -> None:
        adapter = self.adapter
        self.full_tool_requested.emit(
            "" if adapter is None else str(getattr(adapter, "full_tool_key", adapter.key))
        )

    # Opening a tool --------------------------------------------------------------------------

    def open_tool(self, adapter: ToolAdapter, *, last_audit: tuple[datetime, str] | None) -> None:
        if self._tool_command_blocked():
            return
        try:
            self._open_tool(adapter, last_audit)
        except BaseException:
            # Half a page is not the tool: the next click opens it anew.
            self.adapter = None
            raise

    def _open_tool(self, adapter: ToolAdapter, last_audit: tuple[datetime, str] | None) -> None:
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
        self._reset_results(adapter)
        self._show_look(scoped=on_new_page(adapter))
        title = display.tool_title(adapter.key, adapter.name)
        self.title_label.setText(title)
        self.title_label.setAccessibleName(labels.TOOL_RUN_TOOL(name=title))
        self.description_label.setText(display.adapter_text(adapter, adapter.description))
        # 0.8.58: the tool's declaration chooses its steps: five when it writes, else three.
        self._writes = tool_writes(adapter)
        if self._scoped and self._view is not None:
            # A tool that needs no writing says nothing about a window that only reads.
            needs = self._writes or self._keeps()
            self._view.shell.write_blocker = self._page_write_blocker if needs else None
            self._view.shell.check_writes = self._keeps()
            self._view.open(adapter, title)
        else:
            self.steps.set_names(
                step_names(writes=self._writes, undo=bool(getattr(adapter, "has_undo", True)))
            )
            self._set_write_buttons(adapter)
        # 0.9.8: a tool whose audit keeps what it finds (it needs writing to the library
        # database, never to music files) does not say that it never writes.
        self.audit_button.setToolTip(
            self._say(
                labels.TOOL_RUN_AUDIT_TIP_KEEPS if self._keeps() else labels.TOOL_RUN_AUDIT_TIP
            )()
        )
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
        self._say_last_check(last_audit)
        if not self._scoped:
            self.message_label.hide()
            self.filters_row.build(getattr(adapter, "filters", ()), self._tool_text)
            self.options_row.build(getattr(adapter, "options", ()), self._tool_text)
            self._style_apply()
        self._build_more_menu(adapter)
        self._build_picture_panel(adapter)
        self.details.clear()
        self.log.clear()
        self.lower_tabs.setCurrentIndex(0)
        self._fill_table()
        self._update()

    def show_last_check(self, last_audit: tuple[datetime, str] | None) -> None:
        """Say when the open tool was last checked and what that found (None: never)."""

        self._say_last_check(last_audit)
        self._update()

    def _say_last_check(self, last_audit: tuple[datetime, str] | None) -> None:
        adapter = self.adapter
        if adapter is None:
            return
        self.headline_label.setText(
            self._say(labels.TOOL_RUN_NOT_AUDITED if self._writes else labels.TOOL_RUN_NOT_RUN)()
        )
        self.has_last_check = last_audit is not None
        if last_audit is not None:
            when, summary = last_audit
            if adapter.key == "media_servers":
                self.headline_label.setText(summary)
            last = labels.TOOL_RUN_LAST_AUDIT if self._writes else labels.TOOL_RUN_LAST_RUN
            self.note_label.setText(self._say(last)(when=ago(when), summary=summary))
        elif self._writes or self._scoped:
            self.note_label.setText(
                self._say(
                    labels.TOOL_RUN_AUDIT_NOTE_KEEPS
                    if self._keeps()
                    else labels.TOOL_RUN_AUDIT_NOTE
                )()
            )
        else:
            self.note_label.setText(
                (labels.TOOL_RUN_RUN_NOTE_KEEPS if self._keeps() else labels.TOOL_RUN_RUN_NOTE)()
            )

    def _reset_results(self, adapter: ToolAdapter) -> None:
        self._rows = ()
        self._facts = facts_of((), adapter)
        self._visible_kept = (None, Listed(()))
        self._order, self._sorting = ((), None, ()), None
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
        self._checks = Ticks()
        self._next_page = None
        self._audit_summary = None
        self._audit_found = 0
        self._previewed_options = ()
        self._apply_when_planned = False
        self._plan_cancelled = False
        self._audit_read = 0
        self._audit_total_found = 0
        self._audit_counts = {}
        self.check_complete = True
        self.left_open = LeftOpen()
        self.named, self.names = False, 0
        self.checked_whole = False
        self._checked_scope = None
        self._checked_query = {}
        self._written = self._undoable = self._again = None
        self._action_taken = ()
        self._chosen_key = ""
        self._changed_since = set()
        self._unticked = {}
        self._read_note = self._rest_note = ""
        self._stopped = None
        self._wrote = False
        self._rules_changed_during_check = False
        self._list_outdated = False
        self._focus_on_apply = False
        self.audit_run.reset()

    def _build_picture_panel(self, adapter: ToolAdapter) -> None:
        if self.picture_panel is not None:
            self.picture_panel.release()
            if self._view is not None and self._view.shell.inspector is self.picture_panel:
                # Also under the older look, which only hides the frame: it keeps no panel that
                # is about to be deleted.
                self._view.shell.set_inspector(None)
            self.picture_panel.hide()
            self.picture_panel.setParent(None)
            self.picture_panel.deleteLater()
            self.picture_panel = None
            if self._view is not None and self._view.shell.body not in {None, self.table}:
                self.set_body(None)
            self.table.showColumn(self.table.columnCount() - 1)
        build = getattr(adapter, "build_picture_panel", None)
        if self._scoped and self._view is not None:
            if callable(build):
                self.picture_panel = build(self)
                self._view.shell.set_inspector(self.picture_panel)
            return
        picture_mode = callable(build)
        self._body_layout.setSpacing(8 if picture_mode else 12)
        self.header.set_picture_mode(picture_mode)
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
        # A missing confirmation never authorizes a change. The one exception asks the media
        # servers to look again at their folders.
        return (
            not self._protected_apply()
            and preview.count > 0
            and (self.adapter.key, preview.refresh_operation)
            == ("media_servers", "media_servers.refresh")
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

    @property
    def _filter_widgets(self) -> Mapping[str, QLineEdit | QComboBox | CountChips | ScopeCards]:
        if self._scoped and self._view is not None:
            return self._view.filter_widgets
        return self.filters_row.widgets

    @property
    def _option_boxes(self) -> dict[str, QCheckBox]:
        return self.options_row.boxes

    def _tool_text(self, text: str) -> str:
        return display.adapter_text(self.adapter, text)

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
        on_rows = spec.on_checked or spec.on_listed or spec.needs_row
        if spec.writes and on_rows and self.out_of_date():
            return False  # it would change results of another scope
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
        return widget.value() if widget is not None else None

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
            elif widget is not None:
                widget.set_value("" if value is None else str(value))

    def go_on(self, step: NextStep) -> None:
        """Where a button of a tool's own detail pane leads (``Why.steps``)."""

        if self._view is not None:
            self._view.go_on(step)

    def check_for(self, values: Mapping[str, Any]) -> None:
        """0.9.10: fill the filters and check again, as a person who types them and presses
        Enter (a detail pane's "Check Juniper Vale")."""

        self.set_filter_values(values)
        self.restart_or_audit()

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
        if (
            self._scoped
            and self._view is not None
            and (picker := self._view.artist_picker)
            and picker.chosen
        ):
            values["artist_choices"] = tuple(picker.chosen.values())
        values["refresh"] = self._refresh
        return values

    def _options_now(self) -> tuple[tuple[str, bool], ...]:
        return tuple(sorted((key, box.isChecked()) for key, box in self._option_boxes.items()))

    def _filter_changed(self, key: str) -> None:
        if key == "recursive" and self._view is not None:
            self._view.shell.header.refresh_effective()
        # A new file scope must not inherit the earlier list, ticks or approval.
        if (
            key == "target"
            and self.adapter is not None
            and bool(getattr(self.adapter, "selected_files", ()))
            and self.another_scope()
            and not self.busy
            and not self.confirming
            and not self._undo_operation
        ):
            self._reset_results(self.adapter)
            self.headline_label.setText(self._say(labels.TOOL_RUN_NOT_AUDITED)())
            self.note_label.setText(
                display.adapter_text(self.adapter, getattr(self.adapter, "start_text", ""))
            )
            self.details.clear()
            self.log.clear()
            self._fill_table()
        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        spec = next((spec for spec in filters if spec.key == key), None)
        if not self._scoped and callable(getattr(self.adapter, "apply_style", None)):
            self._set_write_buttons(cast(Any, self.adapter))
            self._style_apply()
        if spec is not None and spec.live:
            self._fill_table()
        else:
            self._update()

    def _ticks(self) -> Callable[[ToolRow], bool]:
        """Says of a listed result whether it is ticked: as the person left it, or as it starts. A
        change that Undo takes back only in part (``undo_kind(row)`` is "some_undo") is ticked by
        the person, never for them."""

        kind = getattr(self.adapter, "undo_kind", None)
        in_part = kind if callable(kind) else None
        chosen = self._checks

        def ticked(row: ToolRow) -> bool:
            if not row.selectable:
                return False
            kept = chosen.get(row.key)
            return starts_ticked(row, in_part) if kept is None else kept

        return ticked

    @property
    def facts(self) -> ListFacts:
        """What the page counts of the results. A worker counted a check's before they came; any
        other list is counted when it is asked for."""

        if self._facts.rows is not self._rows:
            self._facts = facts_of(self._rows, self.adapter)
        return self._facts

    @property
    def open_rows(self) -> tuple[ToolRow, ...]:
        """The listed results that are left open, looked for once in each list."""

        return self.facts.left_open.rows

    def _covers_all(self, query: Mapping[str, Any], result: AuditOutcome) -> bool:
        """0.9.9: whether a check with ``query`` read all that the tool can check. Only then may
        its result stand for the tool in the list of tools. A folder, a name, a choice other than
        the first or a card covers a part, and so does a run that ended at its limit. A tool that
        knows better about its scope says so with ``whole_scope(query)``."""

        limited = result.more_available and result.read < result.total
        if result.cancelled or ((limited or self._next_page) and not result.counts_whole):
            return False
        whole = getattr(self.adapter, "whole_scope", None)
        if callable(whole):
            return bool(whole(query))
        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        for spec in filters if self._takes_query() else ():
            if spec.live:
                continue
            if spec.kind == "choice" and spec.choices:
                first = spec.choices[0][1]
                if query.get(spec.key, first) != first:  # also when its value is False or None
                    return False
            elif str(query.get(spec.key) or "").strip():
                return False
        return True

    def _scope_now(self) -> dict[str, Any]:
        """0.9.9: what a check would read of the filters and options now. An option that the tool
        applies to the listed rows itself, or that only Apply reads, is no part of it."""

        if not self._takes_query():
            return {}
        options: Sequence[ToolOption] = getattr(self.adapter, "options", ())
        adjusts = callable(getattr(self.adapter, "adjust_rows", None)) and bool(options)
        left = {spec.key for spec in options if adjusts or spec.apply_only} | {"refresh"}
        return {key: value for key, value in self._planned_query().items() if key not in left}

    def another_scope(self) -> bool:
        """0.9.9: whether the listed results are of another scope than the page shows."""

        return (
            self._scoped
            and self._audit_summary is not None
            and self._checked_scope is not None
            and self._checked_scope != self._scope_now()
        )

    def out_of_date(self) -> str:
        """0.9.9: why the listed results may not be changed any more ("" while they may): they
        are of another scope, or a change they do not know came after them."""

        if self._rules_changed_during_check:
            return labels.TOOL_PAGE_STALE_WRITE()
        if self._scoped and self._audit_summary is not None and self._list_outdated:
            return labels.TOOL_PAGE_STALE_WRITE()
        return labels.TOOL_PAGE_STALE_SCOPE() if self.another_scope() else ""

    def _option_changed(self, _key: str) -> None:
        if self._view is not None:
            self._view.shell.header.refresh_effective()
        adapter = self.adapter
        adjust = getattr(adapter, "adjust_rows", None)
        if callable(adjust) and self._rows:
            self._rows = tuple(adjust(self._rows, self.query()))
            self._fill_table()
        self._update()

    def show_waiting(self, name: str | None) -> None:
        """0.8.34 (part SB): say that the tool ``name`` opens once this tool's step has ended
        (None: hide the line)."""

        if name != self._waiting_for:
            self._waiting_since = time.monotonic()
        self._waiting_for = name or None
        if name and not self.waiting:
            self._leave_plan()
        if not name or self.adapter is None:
            self.waiting_label.hide()
            self.waiting_label.setText("")
            return
        current = display.tool_title(self.adapter.key, self.adapter.name)
        if self._runner.phase == "audit" and self.audit_run.state in {"pausing", "cancelling"}:
            ending = self._say(labels.TOOL_RUN_FINISHING)(name=current)
        elif self._runner.phase == "audit":
            ending = self._say(labels.TOOL_RUN_AUDITING)(name=current)
        elif self.writing:
            ending = labels.TOOL_RUN_WRITING_NOW(name=current)
        else:
            ending = labels.TOOL_RUN_WORKING(name=current)
        text = labels.TOOL_RUN_WAIT(name=name, current=current, ending=ending)
        text = labels.WORK_WAIT(reason=text, n=int(time.monotonic() - self._waiting_since))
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

    @property
    def confirming(self) -> bool:
        """0.9.9: a confirmation of this tool is open: no other tool opens under it."""

        return self._confirming

    def _confirmed(self, spec: WriteConfirmationSpec) -> bool:
        # What its list names: tracks, unless the tool says artists, albums or playlists.
        heading = str(getattr(self.adapter, "item_heading", "") or "")
        if heading and not spec.item_heading:
            spec = replace(spec, item_heading=display.adapter_text(self.adapter, heading))
        self._confirming = True
        try:
            return self._confirm(self, spec)
        finally:
            self._confirming = False
            self.confirmation_closed.emit()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if not event.spontaneous():  # a minimized window is still this page
            self._leave_plan()

    def _leave_plan(self) -> None:
        """0.9.9: the person goes elsewhere while a change is planned (Back, another tool,
        another workspace). Its confirmation would open over a page that is not about it, so the
        plan is given up: nothing is written. A Preview of the older page stays, it asks
        nothing by itself."""

        phase = self._runner.phase
        spec = self._action_spec(self._runner_action) if phase == "action" else None
        if (phase == "preview" and self._apply_when_planned) or phase == "undo_review":
            self._plan_left = True
            self._cancel.set()
        elif spec is not None and spec.writes:
            self._plan_left = True
        elif phase == "recheck" and self._waiting_for:
            self._cancel.set()  # another tool waits: its list is not looked at any more

    def _plan_was_left(self) -> bool:
        """Whether the plan that just ended was given up; it says so on the page."""

        left, self._plan_left = self._plan_left, False
        if left:
            self._set_message(labels.TOOL_PAGE_PLAN_LEFT(), "neutral")
        return left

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
            "recheck": labels.TOOL_RUN_BUSY_AUDIT,
        }.get(self._runner.phase, labels.TOOL_RUN_BUSY_JOB)
        return labels.TOOL_RUN_BUSY(name=name, task=self._say(task)())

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

    def undone_elsewhere(self, operations: Collection[str]) -> None:
        """0.9.9: Activity took these changes back. An adapter whose Undo takes several of them
        (``undone_elsewhere``) says whether some are left; any other Undo is one of them or not."""

        undo = self._undo_operation
        if undo is None:
            return
        some_left = getattr(self.adapter, "undone_elsewhere", None)
        if some_left(undo, operations) if callable(some_left) else undo not in operations:
            return
        self._undo_operation = self._applied = None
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
        if self._tool_command_blocked(adapter is not None, self._say(labels.TOOL_RUN_OPEN_FIRST)()):
            return
        if adapter is None:
            return
        if self._view is not None and self._scoped and self._view.scope_missing():
            # 0.9.9: no scope is chosen for the person, so nothing is checked before they do.
            self._set_message(self._view.scope_reason(), "neutral")
            return
        if keep and self._tool_command_blocked(not (stale := self.out_of_date()), stale):
            return  # going on would mix two scopes in one list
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
            if not self._scoped:
                self._checks = Ticks()  # a redesigned page forgets them when the new list is there
            self._result_page = 0
            self._result_count_known = False
            self._result_cap = False
            if refresh and not self._protected_apply():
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
        self._continuing = continuing
        self._rules_changed_during_check = False
        self._refresh = refresh
        if refresh and not keep:
            self._wrote = False
        self._checking = (self._scope_now(), self.query())
        options: dict[str, Any] = {}
        if self._takes_offset():
            options["offset"] = offset
        if self._takes_query():
            options["query"] = self.query()

        def check() -> bool:
            return cancelled() or stopped()

        presentation = _worker_presentation(adapter)
        scoped = self._scoped
        replaces = bool(getattr(adapter, "continue_replaces", False))
        before = self._rows if keep and not replaces else None
        # A check that runs by itself, and one that goes on, leave the ticks (``_keep_ticks``).
        seen = self._rows if keep or not refresh else None
        proposal = self._proposal()

        def work(progress: Progress) -> object:
            if stopped():
                raise AuditInterrupted
            service = factory()
            with presentation:
                if stopped():
                    raise AuditInterrupted
                found = cast(Any, adapter).audit(service, progress, check, **options)
                if not scoped or not isinstance(found, AuditOutcome):
                    return found
                with long_lived_build():
                    rows = found.rows if before is None else (*before, *found.rows)
                    facts = facts_of(rows, adapter)
                    for _step in facts.steps():
                        if stopped() and not found.cancelled:
                            raise AuditInterrupted
                        pause_for_gui()
                    if not seen:
                        return _CheckedList(found, before, facts)
                    known = {row.key: row for row in seen}
                    other: list[tuple[str, bool]] = []
                    for part in batched(found.rows, 1_000):
                        if stopped() and not found.cancelled:
                            raise AuditInterrupted
                        other += not_as_seen(part, known, proposal)
                        pause_for_gui()
                    return _CheckedList(found, before, facts, seen, tuple(other))

        self._start(
            "audit",
            self._say(labels.TOOL_RUN_READING)(name=display.tool_title(adapter.key, adapter.name)),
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
        if self._scoped and self.audit_run.can_continue and self.out_of_date():
            # Its results are of another scope: there is nothing to go on with or to keep.
            self.audit_run.reset()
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
            if not self._ask(self, self._say(title)(), self._say(question)(n=count)):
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
                self._say(labels.TOOL_RUN_NOT_PAUSED)(),
            )
            or offset is None
        ):
            return
        self._audit_from(offset, keep=True, refresh=False, continuing=True)

    def check_paused(self) -> bool:
        """Whether the check stopped half way and can go on: not once the scope has changed."""

        return self.audit_run.can_continue and not self.out_of_date()

    def _can_continue(self) -> bool:
        if self.busy and self.job.cancellation is not None:
            return self.job.state == "paused"
        return not self.busy and bool(
            self.check_paused() or (self._applied is not None and self._applied.paused)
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
        if self.job.controls.discard_read:
            # 0.9.9: nothing is written while the change is planned, or while its files are
            # checked again: Cancel needs no question.
            self._cancel_now()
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

        if self.busy and self.job.controls.discard_read:
            # Give a cooperative read a turn to return any partial results. Only this
            # exact read may be detached. Never abandon a job with write authority.
            scope = self._scope
            QTimer.singleShot(350, self, lambda: self._leave_cancelled_read(scope))
        if self.busy and self.job.cancellation is not None:
            self.job.request_cancel()
            self.job.state = "cancelling"
            self._apply_cancelled = self._runner.phase == "apply"
            self.pause_button.setEnabled(False)
            self.cancel_button.setEnabled(False)
            self._update()
        elif self._runner.phase == "apply":
            self._control_apply("cancel")
        elif self._runner.phase == "preview":
            self._plan_cancelled = True
            self._cancel.set()
            self.job.state = "cancelling"
            self.progress_label.setText(labels.TOOL_PAGE_PLAN_CANCELLING())
            self.cancel_button.setEnabled(False)
        elif self._runner.phase == "recheck":
            self._cancel.set()
            self.job.state = "cancelling"
            self.progress_label.setText(labels.TOOL_RUN_CANCELLING())
            self.cancel_button.setEnabled(False)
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
                self._applied = replace(applied, message=message, paused=False, next_step=None)
            self._apply_scope = None
            self._set_message(message, "neutral")
            if self._scoped and self._applied is not None:
                self._check_applied(replace(self._applied, problems=(message,)))
            self._update()
        elif self.audit_run.can_cancel and self.audit_run.cancel():
            self.note_label.setText(
                self._say(labels.TOOL_RUN_CANCEL_RESULTS)(n=len(self._rows))
                if self._rows or not self._scoped
                else labels.TOOL_PAGE_CANCELLED_RESULTS_EMPTY()
            )
            self._audit_scope = None
            self._update()

    def _leave_cancelled_read(self, scope: ScopeProgress) -> None:
        phase = self._runner.phase
        if (
            self._closed
            or scope is not self._scope
            or not self._cancel.is_set()
            or not self.job.controls.discard_read
            or phase not in {"audit", "preview", "recheck"}
        ):
            return
        self._runner.leave_read()
        self._on_failed(phase, "")
        if self._scope is scope:
            self._set_message(f"{self.message_label.text()} {labels.WORK_LEFT_READ()}", "neutral")
        self.busy_changed.emit(False)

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
            return self.facts.whole.ticked(self._checks)
        if self._paged_results():
            # The redesigned page lists these rows since its last fill: what a filter hides is
            # never changed, and its ticks wait.
            return self._listed.ticked(self._checks)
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
        stale = self.out_of_date()
        if (
            self._tool_command_blocked(
                adapter is not None and bool(rows) and self._writes and not stale,
                stale or labels.TOOL_RUN_PREVIEW_FIRST(),
            )
            or adapter is None
        ):
            return
        if (
            self._write_refused("apply these changes", self.apply_checked, "Apply")
            if self._scoped
            else self._write_refused("preview these changes", self.preview, "Preview")
        ):
            return
        factory = self._writer_for(adapter)
        self._plan_cancelled = False
        self._cancel = threading.Event()
        stopped = self._cancel.is_set
        self._previewed_keys = tuple(row.key for row in rows)
        self._previewed_options = self._options_now()
        query = self.query() if self._takes_query() else None
        self._previewed_query = None if query is None else self._planned_query()

        catalog = current_catalog()

        options: dict[str, Any] = {}
        if getattr(adapter, "preview_progress", False) is True or query is not None:
            options["query"] = query
        if getattr(adapter, "preview_cancellable", False) is True:
            # 0.9.9: a plan that takes long stops at its next safe point (nothing is written).
            options["is_cancelled"] = stopped

        guard = self.audit_run.guard

        def work(progress: Progress) -> _BoundToolPreview:
            if stopped():
                raise AuditInterrupted
            service = factory()
            # The adapter prepares the write confirmation on the worker, before the UI shows it.
            with using_catalog(catalog):
                if stopped():
                    raise AuditInterrupted
                if getattr(adapter, "preview_progress", False) is True:
                    options["progress"] = guard(progress, stopped)
                result = cast(Any, adapter).preview(service, rows, **options)
                if stopped():
                    raise AuditInterrupted
            return _BoundToolPreview(result, service)

        planning = labels.TOOL_PAGE_PLANNING if self._scoped else labels.TOOL_RUN_PLAN
        limit = getattr(adapter, "preview_limit", None)
        count = min(len(rows), limit) if self._scoped and isinstance(limit, int) else len(rows)
        self._start("preview", planning(n=count), work)

    def apply_checked(self) -> None:
        """0.9.9: Apply on a redesigned page, without a Preview button before it.

        In this order: whether this window may write (a read-only window asks at the click), a
        plan of exactly the ticked changes ("Planning 9 changes", with Cancel), the one
        confirmation of that plan, and the write. A plan is used once: Cancel, a refusal or any
        change drops it, and the next click plans anew."""

        adapter = self.adapter
        stale = self.out_of_date()
        planned = self._planned(self.checked_rows())
        blocked = self.apply_blocker(planned)
        if (
            self._tool_command_blocked(
                adapter is not None and self._writes and not stale and bool(planned),
                stale or blocked or labels.TOOL_PAGE_WHY_CHOOSE(),
            )
            or adapter is None
        ):
            return
        if self._write_refused("apply these changes", self.apply_checked, "Apply"):
            return
        if self._tool_command_blocked(not blocked, blocked):
            return
        if self._protected_apply() and self._blocked_write(self._write_paths()):
            return
        self._drop_plan()
        self._apply_when_planned = True
        focused = self.apply_button.hasFocus()
        self.preview()
        if not self.busy:
            self._apply_when_planned = False
        elif focused:
            # Apply is off while it plans: what a key can do now is Cancel.
            self._focus_on_apply = True
            self.cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def apply_blocker(self, rows: Sequence[ToolRow]) -> str:
        """0.9.9: why exactly these ticks can't be applied, in the tool's own words ("": they can).

        An adapter whose change takes everything or nothing gives ``apply_blocker(rows, total)``:
        the ticked rows Apply would plan, and how many rows of the whole result can be ticked,
        also those a chip or a filter hides. The bar keeps Apply off with this text and
        ``apply_checked`` refuses with the same one."""

        if self._sorting is not None:
            return labels.TOOL_PAGE_WHY_SORTING()  # a plan has its changes in the list's order
        blocker = getattr(self.adapter, "apply_blocker", None)
        if self._view is None or not self._view.total or not callable(blocker):
            return ""
        return str(blocker(rows, self._view.total) or "")

    def _drop_plan(self) -> None:
        self._apply_when_planned = False
        self._preview = None
        self._preview_service = None

    def _planned_result(self, plan: PreviewOutcome) -> None:
        """0.9.9: the plan of an Apply is ready. ``apply`` asks and rechecks, as ever; whatever
        it refuses, the plan is not used again and the ticks stay."""

        if self._plan_was_left():
            self._drop_plan()
        elif self._plan_cancelled:
            self._drop_plan()
            self._set_message(labels.TOOL_PAGE_PLAN_CANCELLED(), "neutral")
        elif not self._apply_when_planned or not self._preview_current():
            self._drop_plan()
            self._set_message(labels.TOOL_PAGE_PLAN_CHANGED(), "neutral")
        elif not self._ready_to_apply(plan):
            # Nothing can be changed: the tool's own words say why.
            self._drop_plan()
            self._set_message(plan.message, "danger")
        else:
            self._apply_when_planned = False
            self._update()
            self.apply()
            if not self.busy:
                self._drop_plan()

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
        # On a redesigned page a click plans anew; a dropped plan never comes back.
        again = self.apply_checked if self._scoped else self.apply
        if self._write_refused("apply these changes", again, "Apply"):
            return
        protected = self._protected_apply()
        paths = self._write_paths() if protected else ()
        if protected and (self._blocked_write(paths) or preview.spec is None):
            return
        asked = preview.spec
        if asked is not None and self._scoped and self._view is not None:
            limit = getattr(adapter, "preview_limit", None)
            planned = self._planned(self.checked_rows())
            planned = planned[: limit if isinstance(limit, int) else None]
            if hidden := self._view.hidden(planned, preview.planned):
                # A picture tool's ticks that a filter hides are applied: the question says so.
                note = labels.TOOL_PAGE_HIDDEN_CONFIRM(n=hidden)
                asked = replace(asked, problems=(note, *asked.problems))
            own = getattr(adapter, "undo_kind", None)
            # A tool with ``undo_in_plan`` words this itself: its plan may leave out the part
            # without an Undo that a row names.
            if getattr(adapter, "undo_in_plan", False):
                own = None
            if callable(own) and any(own(row) == "some_undo" for row in planned):
                # Undo takes back a part of a change: the question says so in view. The tool's own
                # words name the part.
                said = asked.reversibility or labels.TOOL_PAGE_SOME_UNDO_ASKED()
                asked = replace(asked, no_undo=True, reversibility=said)
            elif not asked.no_undo and self._view.all_can_be_undone(planned):
                asked = replace(asked, can_undo=True)
        if asked is not None and not self._confirmed(asked):
            # 0.9.8: a button named for its own action ("Give back…") is not called Apply.
            self._set_message(
                labels.TOOL_PAGE_PLAN_CANCELLED()
                if self._scoped
                else labels.TOOL_RUN_CANCELLED()
                if getattr(adapter, "apply_text", "")
                else labels.TOOL_RUN_APPLY_DECLINED()
                if self._apply_changes_files()
                else labels.EFFECT_DECLINED(),
                "neutral",
            )
            return
        # The modal confirmation yields to the event loop. Only its exact preview can proceed.
        if (
            self.busy
            or self.adapter is not adapter
            or self._preview is not preview
            or not self._preview_current()
        ):
            self._set_message(self._say(labels.TOOL_RUN_PREVIEW_CHANGED)(), "danger")
            self._update()
            return
        if (protected and self._blocked_write(paths)) or self._write_refused(
            "apply these changes", again, "Apply"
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

        if self._scoped:
            limit = getattr(adapter, "preview_limit", None)
            taken = self._planned(self.checked_rows())[: limit if isinstance(limit, int) else None]
            if adapter.key == "backup_compare" and preview.planned:
                # A confirmed album restore can include unticked companions. Recheck every
                # named row, without adding anything to the request that was confirmed. A ticked
                # row that the plan left out is one of them: it loses its tick and says why.
                named = {*preview.planned, *(row.key for row in taken)}
                taken = [row for row in self._rows if row.key in named]
            self._written = Written(tuple(taken), self._rows, self._check_number)
        self._confirmed_plan = preview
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
            reviewing = _worker_presentation(adapter)

            def read(progress: Progress) -> object:
                service = factory()
                with reviewing:
                    preview = cast(Any, adapter).review_undo(service, applied, progress)
                return _UndoReview(adapter, applied, service, preview)

            self._start("undo_review", labels.TOOL_RUN_UNDO_CHECK(), read)
            return
        asked = adapter.undo_spec(applied)
        if not asked.rows and self._undo_lists[0] == operation:
            asked = replace(asked, rows=self._undo_lists[1])
        if not self._confirmed(asked):
            self._set_message(labels.TOOL_RUN_UNDO_DECLINED(), "neutral")
            return
        if self._tool_command_blocked(
            self.adapter is adapter
            and self._applied is applied
            and self._undo_operation == operation,
            labels.TOOL_RUN_UNDO_CHANGED(),
        ):
            return
        # The window may have given up writing while the question was open.
        if self._blocked_write(paths) or self._write_refused("undo this change", self.undo, "Undo"):
            return
        factory = self._writer_for(adapter)
        presentation = _worker_presentation(adapter)

        def work(report: Progress) -> object:
            service = factory()
            with presentation:
                detailed = getattr(adapter, "undo_with_progress", None)
                if callable(detailed):
                    return detailed(service, operation, report)
                return adapter.undo(service, operation)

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
        if not self._confirmed(review.preview.spec):
            self._set_message(labels.TOOL_RUN_UNDO_DECLINED(), "neutral")
            return
        # The window may have given up writing while the question was open.
        if (
            not current()
            or self._blocked_write(())
            or self._write_refused("undo this change", self.undo, "Undo")
        ):
            return

        boundary = (
            ScanCancellationToken()
            if getattr(review.service, "writes_via_server", False) is not True
            else None
        )

        presentation = _worker_presentation(review.adapter)

        def execute(progress: Progress) -> object:
            with presentation:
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
            None if self._scoped else id(self._preview),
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

    def refresh_write_access(self) -> None:
        """0.9.9: a redesigned page says that this window only reads (asks nothing)."""

        if self._view is not None and self._scoped:
            self._view.shell.refresh_write_access()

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

        self._written = Written((row,), self._rows, self._check_number)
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
        self._action_taken = rows
        self._start(
            "action",
            display.adapter_text(adapter, spec.progress_text),
            work,
            unit=spec.progress_unit,
        )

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
        if not self._confirmed(preview.spec):
            self._set_message(labels.TOOL_RUN_CANCELLED(), "neutral")
            return
        if self.adapter is not adapter or self.busy:
            # The question was about another tool: nothing of it is written here.
            self._set_message(labels.TOOL_RUN_CANCELLED(), "neutral")
            return
        spec = self._action_spec(key)
        label = display.adapter_text(adapter, spec.label).rstrip("…").strip() if spec else ""
        # The window may have given up writing while the question was open.
        if self._blocked_write(paths) or self._write_refused(
            _action_verb(label), lambda: self.run_action(key), label
        ):
            return
        factory = self._write_service_factory
        presentation = _worker_presentation(adapter)

        def work(progress: Progress) -> object:
            writer = factory() if service is None else service
            with presentation:
                return cast(Any, adapter).apply_action(writer, key, preview, progress)

        self._written = Written(self._action_taken, self._rows, self._check_number)
        self._confirmed_plan = preview
        self._writing = True
        status = (
            preview.spec.title
            if adapter.key == "artist_names" and key == "alphabet_lookup"
            else labels.KODI_SCAN_WAIT(n=preview.count)
            if preview.spec.kind == "change" and adapter.key == "kodi_album_covers"
            else labels.EFFECT_PLEX()
            if preview.spec.kind == "change"
            else labels.TOOL_SERVER_ACTION_WRITING(action=label)
            if spec
            else labels.TOOL_SERVER_WRITING()
        )
        self._start("action_apply", status, work, unit=spec.progress_unit if spec else "")

    # Running ---------------------------------------------------------------------------------

    def _start(
        self,
        phase: str,
        text: str,
        work: Callable[[Progress], object],
        *,
        previous: ScopeProgress | None = None,
        boundary: ScanCancellationToken | None = None,
        unit: str = "",
    ) -> None:
        if self._closed:
            return
        self.job.cancellation = boundary
        self._scope = self.job.progress = ScopeProgress(require_steady_pace=phase == "audit")
        self._plan_left = False
        if previous is None:
            self._scope.start(None)
        else:
            self._scope.start(
                previous.total, done=previous.done, carried_seconds=previous.elapsed_seconds()
            )
        if phase in {"apply", "undo", "action_apply"}:
            self._wrote = True
        if phase == "audit":
            self._audit_scope = self._scope
        elif phase == "apply":
            self._apply_scope = self._scope
            self._apply_cancelled = False
        self.job.label = self.adapter.name if self.adapter is not None else "Tools"
        # 0.8.62: the unit of "X of Y <items> done" (``progress_unit``, by default items).
        self.job.unit = unit or str(getattr(self.adapter, "progress_unit", "") or "items")
        self.job.state = "running"
        # The redesigned page names the step in the running line's title.
        self.job.step = ""
        self._scope.report("" if self._scoped else text)
        self._set_progress()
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
        planning = phase in {"preview", "recheck"}
        writes = phase in {"apply", "undo"} and self._apply_changes_files()
        self.job.controls = JobControls(
            pause=resumable,
            stop=controlled_apply or stop_after_step or cancellable_audit or planning,
            continue_after_stop=resumable and boundary is None,
            pause_note=("" if resumable else labels.TOOL_RUN_NO_PAUSE()),
            discard_read=planning or (cancellable_audit and not self._keeps()),
            stop_note=labels.WORK_FINISH_REQUEST()
            if not writes
            and not (controlled_apply or stop_after_step or cancellable_audit or planning)
            else "",
            writes_files=writes,
        )
        self.cancel_button.setVisible(
            controlled_apply or stop_after_step or cancellable_audit or planning
        )
        note = getattr(
            self.adapter,
            "apply_cancel_note",
            labels.TOOL_RUN_KEPT(),
        )
        kept = f" {note}" if writes else ""
        self.cancel_button.setToolTip(
            labels.TOOL_PAGE_RECHECK_CANCEL_TIP()
            if phase == "recheck"
            else labels.TOOL_PAGE_PLAN_CANCEL_TIP()
            if planning
            else labels.EFFECT_STOP()
            if not writes and (controlled_apply or stop_after_step)
            else labels.TOOL_RUN_CANCEL_GROUP_TIP() + kept
            if controlled_apply
            else labels.TOOL_RUN_CANCEL_STEP_TIP() + kept
            if stop_after_step
            else self._say(labels.TOOL_RUN_CANCEL_AUDIT_TIP)()
        )
        self.cancel_button.setEnabled(True)
        self.pause_button.setVisible(resumable)
        self.pause_button.setToolTip(
            labels.TOOL_RUN_PAUSE_PICTURE_TIP()
            if boundary is not None
            else labels.TOOL_RUN_PAUSE_GROUP_TIP()
            if controlled_apply
            else self._say(labels.TOOL_RUN_PAUSE_AUDIT_TIP)()
        )
        self.pause_button.setEnabled(True)
        self.progress_box.show()
        if self._scoped and self._view is not None:
            self._view.started(phase, text)

        waits = self._scope.waits
        # A separate mailbox per step keeps an abandoned worker from reporting
        # into its successor. Only the GUI timer and the worker's final flush pop.
        pending: deque[tuple[int, int, str]] = deque(maxlen=1)
        self._pending_progress = pending

        def paced(report: Progress) -> object:
            # A large library can otherwise fill Qt's queue with hundreds of
            # thousands of stale repaints before it handles a Cancel click.
            finished_total = 0

            def update(done: int, total: int, current: str) -> None:
                nonlocal finished_total
                if total > 0 and done == total and total != finished_total:
                    finished_total = total
                    pending.clear()
                    report(done, total, current)
                else:
                    pending.append((done, total, current))

            try:
                with waits.observe():
                    if phase in {"apply", "action_apply"}:
                        return collect_write_result(work, update)
                    return work(update)
            finally:
                try:
                    final = pending.pop()
                except IndexError:
                    pass
                else:
                    report(*final)

        if not self._runner.start(phase, paced):
            self._writing = False
        self._update()
        if self._runner.busy:
            steps = self.steps
            self.job.step = labels.WORK_STEP(stage=steps.current + 1, total=len(steps.names))
            self._refresh_progress()
            self._progress_timer.start()

    def _refresh_progress(self) -> None:
        if self._closed or not self._runner.busy:
            self._progress_timer.stop()
            return
        if self._waiting_for:
            self.show_waiting(self._waiting_for)
        try:
            update = self._pending_progress.pop()
        except IndexError:
            update = None
        if update is not None:
            self._on_progress(self._runner.phase, *update)
        elif self.job.state != "paused":
            self._set_progress()

    def _on_progress(self, _phase: str, done: int, total: int, text: str) -> None:
        if self._closed or self._runner.phase != _phase:
            return
        self._scope.report(text)
        if total <= 0:
            self._scope.set_total(None)
        self._scope.advance(done, total if total > 0 else None)
        self._set_progress()

    def _set_progress(self) -> None:
        scope = self.job.progress
        set_counted_progress(
            self.progress_bar,
            scope.done,
            None if scope.snapshot().waiting else scope.total,
            live=self.job.state != "finished",
        )
        line = self.job.line()
        if self.progress_label.text() != line:
            self.progress_label.setText(line)
            self.progress_label.setAccessibleName(line)

    def _on_done(self, phase: str, result: object) -> None:
        self._progress_timer.stop()
        if phase == "audit" and self._rules_changed_during_check:
            self._on_failed(phase, labels.TOOL_PAGE_STALE_WRITE())
            return
        if (phase == "preview" and self._plan_cancelled) or (
            phase == "audit"
            and self._cancel.is_set()
            and not getattr(
                result.outcome if isinstance(result, _CheckedList) else result, "cancelled", False
            )
        ):
            self._on_failed(phase, "")
            return
        self._writing = False
        self.job.cancellation = None
        self._scope.pause()
        self.progress_box.hide()
        if self._closed or self.adapter is None:
            return
        preview_service = None
        result = display_write_result(self, result)
        if isinstance(result, _BoundToolPreview):
            preview_service, result = result.service, result.result
        counted = None
        if isinstance(result, _CheckedList):
            counted, result = result, result.outcome
        if phase == "audit" and isinstance(result, AuditOutcome):
            if self._view is not None and self._scoped:
                self._view.refresh_choices()
            self._audited_at = datetime.now(UTC)
            self.restore_recent_undo(result.recent_undo)
            appended, before_scope = self._resuming, self._checked_scope
            # 0.8.61: an adapter whose Continue returns the whole list so far
            # (``continue_replaces``) has its rows replaced instead of added to.
            replaces = bool(getattr(self.adapter, "continue_replaces", False))
            if self._scoped and not appended:
                self._new_list(result.rows)
            elif self._scoped and replaces:
                self._keep_ticks(result.rows, counted=counted)
            listed = self._rows if appended and not replaces else None
            if counted is not None and counted.before is listed:
                self._facts, self._rows = counted.facts, counted.facts.rows
            else:
                self._rows = result.rows if listed is None else (*listed, *result.rows)
            self._resuming = False
            self._preview = None
            self._preview_service = None
            self._count_open(result, appended=appended, replaces=replaces)
            # A person who asked for other names than before sees every answer first.
            same = self.named and before_scope == self._checked_scope
            self.named, self.names = result.named and not result.cancelled, result.names
            if self._scoped and self._view is not None:
                self._view.offer_answers(choose=not same)
                self._view.skip_empty(result.counts)
            headline, found_now = result.headline, result.found
            shown_headline, read_note = (
                result.display_summary()
                if result.display_summary is not None and viewing_draft()
                else (headline, result.read_note)
            )
            if self._wrote:
                read_note = after_a_write(read_note)
            # 0.8.60: a read-only audit counts what its pages found; 0.8.61: a Continue that
            # replaces the list counts it afresh.
            self._audit_found = (self._audit_found if appended and not replaces else 0) + (
                result.found
            )
            # A check that was stopped before its first item read none of them.
            went_through = result.read if result.cancelled else result.read or result.total
            if self.left_open.unread and not result.cancelled:
                went_through = max(result.read, result.total)
            self._audit_read = max(self._audit_read if appended else 0, went_through)
            # A check that goes on after a stop has the numbers of what it read since: the chips
            # show the sum. A page of Load more counts the whole result, as the first one did.
            adds = appended and not replaces and self._continuing and not result.counts_whole
            before = self._audit_counts if adds or (appended and not result.counts) else {}
            self._audit_counts = {
                value: before.get(value, 0) + result.counts.get(value, 0)
                for value in (*before, *(key for key in result.counts if key not in before))
            }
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
            self._audit_total_found = (
                self._found(self._rows) if appended or result.cancelled else result.found
            )
            self.check_complete = not result.cancelled
            stopped = (result.read, result.total, result.stop_reason)
            self._stopped = stopped if result.cancelled else None
            self.checked_whole = self._covers_all(self._checking[1], result)
            if self._scoped:
                # A page of the list, or a part of the check: the number is of all it found.
                goes_on = self._continuing and appended and not replaces
                whole = result.found
                if goes_on and not result.counts_whole:
                    whole = self._audit_found
                self._audit_total_found = max(self._audit_total_found, whole)
                found_now = self._audit_total_found
            ran = self._say(labels.TOOL_RUN_AUDITED if self._writes else labels.TOOL_RUN_RAN)
            note = ran(when=ago(self._audited_at), note=read_note)
            if self._next_page is not None:
                note += " · " + labels.TOOL_RUN_MORE_BATCH()
            elif result.more_available:
                note += " · " + labels.TOOL_RUN_MORE_LEFT()
            found_text = getattr(self.adapter, "found_text", None)
            if self._scoped and callable(found_text):
                # 0.9.9: the tool's own words for what the whole result holds, continued or not.
                shown_headline = str(found_text(self._audit_total_found))
                self.headline_label.setText(shown_headline)
                self._audit_summary = (shown_headline, read_note)
            if self.left_open and not result.cancelled:
                shown_headline = self._with_open(shown_headline)
                self.headline_label.setText(shown_headline)
                self._audit_summary = (shown_headline, read_note)
                with using_catalog(Catalog("en")):  # the saved record of this check
                    headline = self._with_open(headline)
            if answers := self._answers_words():
                shown_headline = answers
                self.headline_label.setText(shown_headline)
                self._audit_summary = (shown_headline, read_note)
                with using_catalog(Catalog("en")):
                    headline = self._answers_words()
            self._log_lines(result.lines)
            if result.cancelled:
                if result.total > 0:
                    self._scope.advance(result.read, result.total)
                state = self.audit_run.interrupted(result.next_offset)
                if state == "paused":
                    note = self._say(labels.TOOL_RUN_PAUSED_NOTE)(
                        done=result.read,
                        total=result.total,
                        n=len(self._rows),
                        next=result.read + 1,
                    )
                elif state == "idle":
                    self._audit_scope = None
                    note = self._say(labels.TOOL_RUN_CANCELLED_NOTE)(
                        done=result.read, total=result.total, n=len(self._rows)
                    )
                else:
                    note = self._say(labels.TOOL_RUN_ENDED_NOTE)(
                        done=result.read, total=result.total, n=len(self._rows)
                    )
                if result.stop_reason:
                    note += f" · {result.stop_reason}"
                found = self._found(self._rows)
                heading = (
                    labels.TOOL_RUN_FOUND(found=found) if self._rows else labels.TOOL_RUN_NONE_YET()
                )
                if self._scoped or not (result.read or result.total):
                    note = self._stopped_note(state, *stopped)
                if self._scoped:
                    found = self._audit_total_found
                    heading = (
                        labels.TOOL_RUN_FOUND(found=found)
                        if found
                        else labels.TOOL_PAGE_NO_CHANGE_YET()
                        if self._rows and self._writes
                        else labels.TOOL_RUN_NONE_YET()
                    )
                    heading = self._with_open(heading, ended=False)
                    self._audit_summary = (heading, read_note)
                self.headline_label.setText(heading)
            else:
                self.audit_run.completed()
            self._read_note = read_note
            self.note_label.setText(note)
            self._hold_update = self._scoped  # ``_ended`` brings every control up to date
            try:
                self._fill_table()
            finally:
                self._hold_update = False
            if not result.cancelled:
                if result.focus_key:
                    self.select_key(result.focus_key)
                self.audited.emit(audit_key(self.adapter), found_now, headline)
            if (
                self._refresh
                and not result.cancelled
                and getattr(self.adapter, "preview_after_audit", False)
                and not self._scoped
                and self.checked_rows()
            ):
                self.preview()
        elif phase == "preview" and isinstance(result, PreviewOutcome):
            self._preview = result
            self._preview_service = preview_service
            if self._scoped:
                self._log_lines(result.lines)
                self._planned_result(result)
                self._ended(phase)
                return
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
                result = replace(
                    result,
                    message=labels.WORK_CANCELLED_CHANGE() + kept,
                    next_step=None,
                    cancelled=True,
                )
                self._apply_cancelled = False
            self._applied = result
            self._undo_operation = result.undo_operation_id
            self._undo_lists = result.undo_operation_id, undo_rows(self._confirmed_plan, result)
            self._preview = None
            self._preview_service = None
            self._show_applied(result)
            self._log_lines(result.lines, show=True)
            on_applied = getattr(self.adapter, "on_applied", None)
            if callable(on_applied):
                on_applied(result)
            if self._protected_apply() and (result.count or not result.paused):
                self.wrote.emit(self.adapter.key)
            if self._protected_apply() and not result.paused:
                if self._scoped:
                    self._check_applied(result)
                else:
                    self.audit(refresh=False)
            elif self.whole_list and result.count and not result.paused:
                self.refresh_after_change()
        elif phase == "undo_review" and isinstance(result, _UndoReview):
            self._update()
            if not self._plan_was_left():
                self._confirm_reviewed_undo(result)
            return
        elif phase == "undo":
            operation = self._undo_operation
            moves = self._applied.destinations if self._applied else {}
            partly = isinstance(result, ActionOutcome) and result.keep_undo
            self._undo_lists = (None, ())
            if not partly:
                self._undo_operation = None
                self._applied = None
            message, lines = self._words(result)
            self._set_message(message, "neutral")
            if isinstance(result, ActionOutcome) and self._view is not None and result.result_files:
                self._view.shell.outcome.show_files(
                    result.result_files, destinations=moves, restored=True
                )
            self._log_lines((message, *lines))
            self.wrote.emit(self.adapter.key)
            if isinstance(result, ActionOutcome) and result.reaudit:
                self.refresh_after_change()
            elif self._scoped:
                self._check_undone(operation, partly=partly)
            else:
                self.audit(refresh=False)
        elif phase == "choose":
            self._set_message(str(result), "neutral")
            if self._written is not None:
                self._chosen_key = self._written.keys[0]
            if self._scoped and self._written is not None and self._can_recheck():
                self._check_written(self._written)
            else:
                self.audit(refresh=False)
        elif phase == "recheck" and isinstance(result, CheckedAgain):
            again, self._again = self._again, None
            if again is not None:
                self._list_again(again, result.rows, result.again)
        elif phase == "action" and isinstance(result, PreviewOutcome):
            # 0.8.37: a write action planned its change; it is written after its confirmation.
            key = self._runner_action
            self._log_lines(result.lines)
            self._update()
            if not self._plan_was_left():
                self._write_action(key, result, preview_service)
        elif phase == "action":
            message, lines = self._words(result)
            self._set_message(message, "neutral")
            self._log_lines(lines, show=bool(lines))
            if lines and self._view is not None and self.adapter.key == "album_duplicates":
                self._view.shell.outcome.log_button.setChecked(True)
                self.lower_tabs.show()
                self.lower_tabs.setCurrentWidget(self.log)
                self.log.ensureCursorVisible()
                self._view.shell.page_scroll.ensureWidgetVisible(self.log)
            saved = result if isinstance(result, ActionOutcome) else ActionOutcome(message)
            if saved.recheck and not saved.reaudit and self._can_recheck():
                self._check_written(Written(self._action_taken, self._rows, self._check_number))
            elif saved.recheck or saved.reaudit:
                self.audit(refresh=False)
        elif phase == "action_apply" and isinstance(result, ApplyOutcome):
            if result.undo_operation_id is not None:
                self._applied = result
                self._undo_operation = result.undo_operation_id
                self._undo_lists = result.undo_operation_id, undo_rows(self._confirmed_plan, result)
            self._show_applied(result)
            self._log_lines((result.message, *result.lines), show=True)
            self.wrote.emit(self.adapter.key)
            on_action_applied = getattr(self.adapter, "on_action_applied", None)
            if callable(on_action_applied):
                on_action_applied(self, result)
            elif result.reaudit:
                self.audit()
            elif self._scoped:
                self._check_applied(result)
            elif self._audited_at is not None:
                # The listed rows may have changed (merged items): audit them again.
                self.audit(refresh=False)
        self._ended(phase)

    # What the check left open (0.9.9) ----------------------------------------------------------

    def _count_open(self, result: AuditOutcome, *, appended: bool, replaces: bool) -> None:
        """Add up what is left open, as the chips' numbers: a check that goes on after a stop
        brings its own; a page of the list, and a service that counts everything each time, bring
        those of the whole result. A page that brings none takes nothing back."""

        now = LeftOpen(
            result.unread, result.unsolved, result.unread_reasons, result.unsolved_reasons
        )
        if appended and self._continuing and not replaces and not result.counts_whole:
            now = self.left_open.plus(now)
        elif appended and not self._continuing:
            now = now.at_least(self.left_open)
        listed = LeftOpen(
            sum(row.unread for row in self.open_rows), sum(row.unsolved for row in self.open_rows)
        )
        self.left_open = now.at_least(listed)

    def open_words(self) -> str:
        """ "3 can't be put right here · 2 could not be read", in the current language ("": all of
        the scope was checked, and nothing stays wrong)."""

        return self.left_open.words(getattr(self.adapter, "reason_words", None))

    def _with_open(self, words: str, *, ended: bool = True) -> str:
        """The heading ``words`` with what is left open. When nothing was found, only that is
        said, because "Nothing found" would not be true; a tool can say it in its own words with
        ``open_text(found, checked, words)``."""

        if not self.left_open:
            return words
        found, left = self._audit_total_found, self.open_words()
        own = getattr(self.adapter, "open_text", None)
        if ended and callable(own):
            return str(own(found, max(0, self._audit_read - self.left_open.unread), left))
        return f"{words.rstrip('.')} · {left}" if found else left

    def _stopped_note(self, state: str, done: int, total: int, reason: str) -> str:
        """0.9.9: the line under the heading of a check that did not end. Its list can hold less
        than it found, or nothing yet."""

        listed = len(self._rows)
        if not total and not done:
            if state == "paused":
                note = labels.TOOL_PAGE_PAUSED_COUNTING()
            elif state == "idle":
                note = labels.TOOL_PAGE_CANCELLED_RESULTS_EMPTY()
            else:
                note = labels.TOOL_PAGE_ENDED_COUNTING()
        elif state == "paused":
            note = (
                labels.TOOL_PAGE_PAUSED(done=done, total=total, n=listed, next=done + 1)
                if listed
                else labels.TOOL_PAGE_PAUSED_EMPTY(done=done, total=total, next=done + 1)
            )
        elif state == "idle":
            note = (
                labels.TOOL_PAGE_CANCELLED(done=done, total=total, n=listed)
                if listed
                else labels.TOOL_PAGE_CANCELLED_EMPTY(done=done, total=total)
            )
        else:
            note = (
                labels.TOOL_PAGE_ENDED(done=done, total=total, n=listed)
                if listed
                else labels.TOOL_PAGE_ENDED_EMPTY(done=done, total=total)
            )
        return f"{note} · {reason}" if reason else note

    # After a write: only its own rows are checked again (0.9.9) --------------------------------

    def _new_list(self, rows: Sequence[ToolRow], counted: _CheckedList | None = None) -> None:
        """A check listed everything anew. When it ran by itself (a saved choice), a tick stays
        only on the change it was given for, and a new result starts without one. A check that
        the person asked for starts with the tool's own ticks. One that fails lists nothing, so
        the older results keep theirs."""

        if self._refresh:
            self._checks = Ticks()
        elif self._audit_summary is not None:
            self._keep_ticks(rows, new_too=True, counted=counted)
        self._chosen_key = ""
        self._checked_scope, self._checked_query = self._checking
        self._check_number += 1
        self._changed_since = set()
        self._unticked = {}
        self._rest_note = ""
        self._list_outdated = False

    def _keep_ticks(
        self,
        rows: Sequence[ToolRow],
        seen: Mapping[str, ToolRow] | None = None,
        *,
        new_too: bool = False,
        counted: _CheckedList | None = None,
    ) -> None:
        """A result that is not what the person saw (``seen``: the listed ones) is not ticked for
        them, except the one whose value they just chose. ``new_too``: nor is a new one."""

        if counted is not None and counted.other is not None and counted.seen is self._rows:
            other: Iterable[tuple[str, bool]] = counted.other
        else:
            before = {row.key: row for row in self._rows} if seen is None else seen
            other = not_as_seen(rows, before, self._proposal())
        chosen = self._chosen_key
        self._checks.update(
            [(key, False) for key, new in other if key != chosen and (new_too or not new)]
        )

    def _proposal(self) -> Callable[[ToolRow], object] | None:
        proposal = getattr(self.adapter, "proposal", None)
        return proposal if callable(proposal) else None

    def _same(self, before: ToolRow | None, now: ToolRow) -> bool:
        return same_proposal(before, now, self._proposal())

    def _untick(
        self,
        before: ToolRow | None,
        now: ToolRow,
        outcome: ApplyOutcome,
        *,
        read: bool,
        done: bool,
        untouched: bool,
    ) -> None:
        """A row that a write took came back. Whatever kept it from being done, a tick would
        change on the next click what nobody confirmed. Only a row that the write never got to
        keeps its tick, while it still proposes the same."""

        same = self._same(before, now)
        if same and untouched:
            return
        if now.answer == "right" or not (
            now.selectable or now.left_out or now.key in outcome.left_out
        ):
            return  # nothing is left to change here: the tool lists it as right now
        self._checks[now.key] = False
        # A service's reason may still name the Preview of the old pages.
        self._unticked[now.key] = check_again_words(
            why_unticked(now, outcome, read=read, done=done, same=same)
        )

    def refresh_after_change(self) -> None:
        """Retire the used proposal even if the following check fails or is cancelled."""
        if self._closed or self._audit_summary is None:
            return
        self._list_outdated = True
        self.set_checked([])
        if not self.another_scope() and not self.waiting:
            self.audit(refresh=False)

    def _can_recheck(self) -> bool:
        # A check that needs the writer keeps what it finds: it never runs without a click.
        return (
            self._audit_summary is not None
            and callable(getattr(self.adapter, "recheck", None))
            and not getattr(self.adapter, "audit_uses_writer", False)
        )

    def _check_applied(self, result: ApplyOutcome) -> None:
        """A write ended. The rows it finished are done, any other row it took is checked again
        before it can be changed. The rest of the list stays as it was checked."""

        written = self._written
        if result.undo_operation_id is not None:
            self._undoable = None if written is None else (result.undo_operation_id, written)
        if written is None or not written.rows:
            # What it changed is not known row by row (an action for the whole tool).
            self._list_outdated = self._audit_summary is not None
            return
        self._check_written(written, applied=result)

    def _check_undone(self, operation: str | None, *, partly: bool) -> None:
        """An Undo ended: its files are as they were before the write, and so are their rows."""

        known, written = self._undoable or ("", None)
        if written is None or known != operation or not written.rows:
            # An older write, or a change for the whole tool: its rows are not known.
            self._rest_note = labels.TOOL_PAGE_UNDONE_ELSEWHERE()
            self._show_checked()
            return
        if not partly:
            self._undoable = None
        self._check_written(
            written,
            {
                row.key: unsure(row, labels.TOOL_PAGE_UNSURE()) if partly else row
                for row in written.rows
            },
            undone=not partly,
        )

    def _check_broken_off(self, *, undo: bool) -> None:
        """A write or an Undo broke off: nobody knows what it did (its answer was lost, the
        server is gone). Its rows are read again, and none keeps its tick."""

        if not undo:
            self._check_applied(ApplyOutcome("", None, written=()))
            return
        operation, written = self._undoable or ("", None)
        if written is None or operation != self._undo_operation or not written.rows:
            self._list_outdated = self._audit_summary is not None
            return
        nothing = ApplyOutcome("", None, written=())
        self._check_written(written, applied=nothing)

    def _check_written(
        self,
        written: Written,
        otherwise: Mapping[str, ToolRow | None] | None = None,
        *,
        undone: bool = False,
        applied: ApplyOutcome | None = None,
    ) -> None:
        """Read the rows of ``written`` again with the tool's ``recheck``. ``otherwise`` says what
        they become without it, or when it is cancelled or fails."""

        adapter = self.adapter
        if adapter is None or self._audit_summary is None or not written.rows:
            return  # nothing is listed that could be out of date
        # Only build the fallback list if there is no completed recheck.
        again = _Again(written, otherwise, undone, applied)
        if self.audit_run.can_continue or self._next_page is not None or not self.check_complete:
            # Where a stopped check would go on is counted in files that may have moved. The rest
            # was never read, whatever becomes of the rows that were found.
            self.audit_run.cancel()
            self._next_page = None
            self._rest_note = labels.TOOL_PAGE_REST()
        if not self._can_recheck():
            self._list_again(again, None)
            return
        self._again = again
        factory = self._service_factory
        self._cancel = threading.Event()
        stopped = self._cancel.is_set
        query = {
            **self._checked_query,
            **{key: box.isChecked() for key, box in self._option_boxes.items()},
            "refresh": False,
        }
        presentation = _worker_presentation(adapter)
        listed, same_check = self._rows, written.check == self._check_number
        writes = self._writes
        found_in = getattr(adapter, "found_in", None)

        def count(part: Sequence[ToolRow]) -> int:
            checked = [row for row in part if not (row.unread or row.unsolved)]
            if callable(found_in):
                return int(found_in(checked))
            return sum(row.selectable for row in checked) if writes else 0

        def work(progress: Progress) -> object:
            service = factory()
            with presentation:
                found = cast(Any, adapter).recheck(
                    service, written.keys, progress, stopped, query=query
                )
                if stopped():
                    return CheckedAgain(None)
                with long_lived_build():
                    rows = tuple(found)
                    now = _as_now(again, rows, adapter)
                    after = merged(listed, now, written, same_check=same_check)
                    facts = facts_of(after, adapter).prepare()
                    changed = _changed_by(again, now)
                    previous = [row for row in listed if row.key in now]
                    returned = tuple(row for row in now.values() if row is not None)
                    back = {row.key for row in returned}
                    seen = {row.key: row for row in previous if row.key in back} if back else {}
                    if back:
                        seen.update((row.key, row) for row in written.rows if row.key in back)
                    ready = ListedAgain(
                        listed,
                        now,
                        facts,
                        changed,
                        returned,
                        seen,
                        count(returned) - count(previous),
                        sum(row.unread for row in returned) - sum(row.unread for row in previous),
                        sum(row.unsolved for row in returned)
                        - sum(row.unsolved for row in previous),
                    )
            return CheckedAgain(rows, ready)

        self._start("recheck", labels.TOOL_PAGE_RECHECK(n=len(written.rows)), work)

    def _list_again(
        self,
        again: _Again,
        rows: Sequence[ToolRow] | None,
        ready: ListedAgain | None = None,
    ) -> None:
        """Put the re-read rows into the list, and count what that changes. ``ready``: that list,
        made beside the window's thread from the one that it found."""

        written = again.written
        if ready is not None and ready.before is not self._rows:
            ready = None
        now = _as_now(again, rows, self.adapter) if ready is None else ready.now
        if ready is None:
            before = [row for row in self._rows if row.key in now]
            after = tuple(row for row in now.values() if row is not None)
            back = {row.key for row in after}
            seen: Mapping[str, ToolRow] = {
                row.key: row for row in (*before, *written.rows) if row.key in back
            }
            delta = self._found(after) - self._found(before)
            unread = sum(row.unread for row in after) - sum(row.unread for row in before)
            unsolved = sum(row.unsolved for row in after) - sum(row.unsolved for row in before)
        else:
            after, seen = ready.returned, ready.seen
            delta, unread, unsolved = ready.found_change, ready.unread_change, ready.unsolved_change
        for key in [key for key in self._unticked if key in now]:
            del self._unticked[key]
        if again.applied is None:
            self._keep_ticks(after, seen, new_too=True)
            if self.adapter is not None and self.adapter.key == "repair_files":
                self._checks.update([(row.key, False) for row in after])
        elif after:
            done = finished(written, again.applied)
            untouched = frozenset(again.applied.not_reached)
            for row in after:
                self._untick(
                    seen.get(row.key),
                    row,
                    again.applied,
                    read=rows is not None,
                    done=row.key in done,
                    untouched=row.key in untouched,
                )
        self._chosen_key = ""
        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        if ready is None:
            self._rows = merged(
                self._rows, now, written, same_check=written.check == self._check_number
            )
            changes = chip_changes(filters, before, after)
        else:
            were, self._facts, self._rows = self.facts, ready.facts, ready.facts.rows
            changes = {chip: n - were.chips[chip] for chip, n in ready.facts.chips.items()}
        counts = dict(self._audit_counts)
        for (_filter, value), change in changes.items():
            if value in counts:
                counts[value] = max(0, counts[value] + change)
        self._audit_counts = counts
        self._audit_total_found = max(0, self._audit_total_found + delta)
        self.left_open = self.left_open.changed(unread, unsolved)
        changed = _changed_by(again, now) if ready is None else ready.changed
        if again.undone:
            self._changed_since.difference_update(changed)
        else:
            self._changed_since.update(changed)
        if self._view is not None:
            self._view.recounted(changes, counts, complete=self._result_count_known)
        self._show_checked()
        self._fill_table()
        if self.adapter is not None and not self._rest_note:
            with using_catalog(Catalog("en")):  # the saved record of the last check
                headline = self._found_words()
            self.recounted.emit(audit_key(self.adapter), self._audit_total_found, headline)

    def why_unticked(self, key: str) -> str:
        """Why this result has no tick any more after an Apply ("": it keeps its tick)."""

        return self._unticked.get(key, "")

    def _answers_words(self) -> str:
        """0.9.10: how the things came out that the person named, in one sentence of the tool's
        own (``answers_text(rows, counts)``; "": it has none, or nobody named anything)."""

        own = getattr(self.adapter, "answers_text", None)
        return str(own(self._rows, self._audit_counts)) if self.named and callable(own) else ""

    def _found_words(self) -> str:
        if answers := self._answers_words():
            return answers
        found = self._audit_total_found
        named = getattr(self.adapter, "found_text", None)
        speaks = callable(named) and getattr(self.adapter, "stopped_early", False)
        if not found and not self.check_complete and not speaks:
            # The rest was never read: "all is well" would not be true. A tool that keeps
            # ``stopped_early`` has words of its own for that.
            words = labels.TOOL_PAGE_NO_CHANGE_YET()
        elif callable(named):
            words = str(named(found))
        else:
            words = labels.TOOL_PAGE_LEFT(n=found) if found else labels.TOOL_PAGE_NONE_LEFT()
        return self._with_open(words)

    def _show_checked(self) -> None:
        """The heading and the line under it: when the list was checked, and what changed since."""

        if self._audit_summary is None or self._audited_at is None:
            return
        heading = self._found_words()
        if self._wrote:
            self._read_note = after_a_write(self._read_note)
        if self._stopped is not None:  # never "Checked just now": it read a part
            state = "paused" if self.audit_run.can_continue else "ended"
            note = self._stopped_note(state, *self._stopped)
        else:
            note = self._say(labels.TOOL_RUN_AUDITED if self._writes else labels.TOOL_RUN_RAN)(
                when=ago(self._audited_at), note=self._read_note
            )
        if self._changed_since:
            note += " · " + labels.TOOL_PAGE_CHANGED_SINCE(n=len(self._changed_since))
        if self._unticked:
            note += " · " + labels.TOOL_PAGE_UNTICKED(n=len(self._unticked))
        if self._rest_note:
            note += " · " + self._rest_note
        self._audit_summary = (heading, self._read_note)
        self.headline_label.setText(heading)
        self.note_label.setText(note)

    def _show_applied(self, result: ApplyOutcome) -> None:
        """What a write did, with anything that went wrong."""

        text = plain_words(" ".join(part for part in (result.message, *result.problems) if part))
        if self._scoped and self._view is not None:
            self._view.applied(result, text)
            if result.result_files:
                self._view.shell.outcome.show_files(
                    result.result_files,
                    undo=bool(result.undo_operation_id),
                    destinations=result.destinations,
                )
        else:
            self._set_message(text, "neutral")

    def _ended(self, phase: str) -> None:
        self._update()
        if self._scoped and self._view is not None:
            self._view.ended(phase)

    def _found(self, rows: Sequence[ToolRow]) -> int:
        """What the listed rows count as found: the adapter's ``found_in(rows)`` (0.8.61: a
        read-only report counts what it reports), else what a read-only audit's pages found,
        else the rows that can be changed. A row that is left open is no finding: it has a number
        of its own."""

        if rows is not self._rows or self.open_rows:
            rows = [row for row in rows if not (row.unread or row.unsolved)]
        found_in = getattr(self.adapter, "found_in", None)
        if callable(found_in):
            return int(found_in(rows))
        if not self._writes:
            # 0.8.60: a read-only audit counts what its pages found.
            return self._audit_found
        if rows is self._rows:
            return len(self.facts.whole.able)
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
            self.log.appendPlainText(check_again_words(line) if self._scoped else line)
        if self._scoped:
            return  # "Show every step" on the result card opens it
        self.lower_tabs.show()
        if show:
            self.lower_tabs.setCurrentWidget(self.log)

    def _alert_failure(self, phase: str) -> bool:
        if self._closed or self._cancel.is_set():
            return False
        if phase == "audit":
            return not self._wrote and self.audit_run.state not in {"stopping", "cancelling"}
        return phase in {"apply", "action_apply", "undo"} and not self._apply_cancelled

    def _on_failed(self, phase: str, message: str) -> None:
        self._progress_timer.stop()
        self._writing = False
        self.job.cancellation = None
        self._scope.pause()
        self.progress_box.hide()
        if self._closed:
            return
        if phase == "recheck":
            # The write is done and its card says so. Its rows wait for the next check.
            self._log_lines((f"The check of the changed files did not finish: {message}",))
            again, self._again = self._again, None
            if again is not None:
                self._list_again(again, None)
            self._ended(phase)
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
        # A lost answer to a saved decision: nobody knows whether it was saved.
        action = self._action_spec(self._runner_action) if phase == "action" else None
        saves = phase == "choose" or (
            action is not None and not action.reads_only and not action.writes
        )
        safe = " Nothing was written." if phase in {"audit", "preview", "action"} else ""
        follows = phase == "audit" and self._wrote  # the page's own check after a write
        if follows:
            safe = ""
        if saves:
            safe = " It may have been saved anyway."
        if phase == "audit":
            cancelled = self._cancel.is_set() or self.audit_run.state in {"stopping", "cancelling"}
            self._resuming = False
            if cancelled:
                self.audit_run.failed()
                summary = self._say(labels.TOOL_RUN_AUDIT_CANCELLED)()
                if self._scope.done:
                    summary += " " + labels.WORK_PARTIAL(count=self._scope.text(self.job.unit))
                self._set_message(summary, "neutral")
                self._update()
                return
            self.audit_run.reset()
        if phase in {"preview", "apply"} and (self._scoped or self._plan_cancelled):
            # The next click plans anew: a plan is used once, also when its write broke off.
            self._drop_plan()
            if phase == "preview" and self._plan_was_left():
                self._ended(phase)
                return
            if phase == "preview" and self._plan_cancelled:
                self._set_message(labels.TOOL_PAGE_PLAN_CANCELLED(), "neutral")
                self._ended(phase)
                return
        # Errors are banners, never completion messages.
        banner = {
            "audit": labels.TOOL_RUN_FAIL_AUDIT,
            "preview": labels.TOOL_RUN_FAIL_PREVIEW,
            "apply": labels.TOOL_RUN_FAIL_APPLY,
            "undo": labels.TOOL_RUN_FAIL_UNDO,
            # The older look keeps its translated words until it goes.
            "choose": labels.TOOL_PAGE_FAIL_CHOOSE if self._scoped else labels.TOOL_RUN_FAIL_CHOOSE,
            "action": labels.TOOL_PAGE_FAIL_SAVE if saves else labels.TOOL_RUN_FAIL_ACTION,
            "action_apply": labels.TOOL_RUN_FAIL_WRITE,
        }.get("" if follows else phase, labels.TOOL_RUN_FAIL_STEP)
        detail = display.adapter_error(self.adapter, message) if phase == "audit" else message
        detail = plain_words(detail)
        if self._scoped and self._view is not None:
            self._view.failed(phase)
        self._set_message(self._say(banner)(detail=detail[:400]), "danger")
        self._log_lines((f"{what} did not finish: {message}{safe}",))
        if phase in {"undo", "action_apply"} or (phase == "apply" and self._protected_apply()):
            self.wrote.emit(self.adapter.key if self.adapter else "")
            if self._scoped:
                self._check_broken_off(undo=phase == "undo")
        self._ended(phase)

    def _set_message(self, text: str, tone: str) -> None:
        if self._scoped and self._view is not None:
            self._view.message(text, tone)
            return
        self.message_label.setText(text)
        self.message_label.setProperty("tone", tone)
        style = self.message_label.style()
        if style is not None:
            style.unpolish(self.message_label)
            style.polish(self.message_label)
        self.message_label.setVisible(bool(text))

    # The table -------------------------------------------------------------------------------

    def visible_rows(self) -> tuple[ToolRow, ...]:
        """The rows the live filters let through (all of them without one), or only those that
        are left open."""

        return self._visible().rows

    def _visible(self, facts: ListFacts | None = None) -> Listed:
        """The same with what was counted of them. ``facts``: the same rows in another order."""

        facts = self.facts if facts is None else facts
        if self._view is not None and self._view.only_open:
            return facts.left_open
        filters: Sequence[ToolFilter] = getattr(self.adapter, "filters", ())
        asked = tuple(
            (spec, str(value))
            for spec in filters
            if spec.live and spec.match and (value := self.filter_value(spec.key))
        )
        if self._visible_kept[0] != (facts, asked):
            listed = facts.through(asked)
            if any(value == spec.waiting for spec, value in asked):
                # Take the outstanding choices on entry. A tick made here must stay visible
                # so that it can be reviewed, unticked or included in the preview.
                ticked = self._ticks()
                listed = Listed(row for row in listed.rows if not ticked(row))
            self._visible_kept = ((facts, asked), listed)
        return self._visible_kept[1]

    def _paged_results(self) -> bool:
        """A redesigned page shows long lists in pages (0.9.9); a picture tool keeps its list."""

        if self._scoped:
            return not callable(getattr(self.adapter, "build_picture_panel", None))
        return bool(getattr(self.adapter, "pages", False))

    def _ordered_result_rows(self) -> Listed:
        header = self.table.horizontalHeader()
        column = header.sortIndicatorSection()
        by = (column, header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder)
        known, known_by, ordered = self._order
        if column > 0 and known is self._rows and known_by == by:
            return self._visible(ordered)
        listed = self._visible()
        if column > 0 and self._scoped and len(listed.rows) > SORT_AT_ONCE:
            self._sort_in_turns(self._rows, by)
            return listed  # as they are, until the order is made
        self._sorting = None
        if column <= 0:
            return listed  # the check boxes have no order of their own
        kind = getattr(self.adapter, "undo_kind", None)
        return Listed(
            sorted_at_once(listed.rows, column, reverse=by[1]), kind if callable(kind) else None
        )

    def _sort_in_turns(self, rows: tuple[ToolRow, ...], by: tuple[int, bool]) -> None:
        """0.9.9: sort a long list a little in each turn of the event loop, then show it. The
        order is kept: a page, a filter or a tick needs no other one. Apply waits for it."""

        if self._sorting is not None and self._sorting[0] is rows and self._sorting[1] == by:
            return
        self._sorting = wanted = (rows, by)
        adapter, sorting = self.adapter, sorted_in_steps(rows, by[0], reverse=by[1])

        def ordering() -> Iterator[ListFacts | None]:
            ordered = None
            for ordered in sorting:
                if ordered is None:
                    yield None
            facts = facts_of(ordered or (), adapter)
            for _step in facts.steps():
                yield None
            yield facts

        steps = ordering()

        def turn() -> None:
            if self._sorting is not wanted or self._closed:
                return
            until = time.perf_counter() + SORT_TURN
            ordered = next(steps)
            while ordered is None and time.perf_counter() < until:
                ordered = next(steps)
            if ordered is None:
                QTimer.singleShot(0, self, turn)
                return
            self._sorting, self._order = None, (rows, by, ordered)
            self._show_sorted()

        QTimer.singleShot(0, self, turn)

    def _result_sort_changed(self, _column: int, _order: Qt.SortOrder) -> None:
        if not self._paged_results() or self.table.signalsBlocked():
            return
        self._ordered_result_rows()
        if self._sorting is None:
            self._show_sorted()
        else:
            self._update()

    def _show_sorted(self) -> None:
        """Show the list in its order, at the page that holds the selected result."""

        selected = self._selected_row()
        listed = self._ordered_result_rows()
        if selected is not None:
            for index, row in enumerate(listed.rows):
                if row.key == selected.key:
                    self._result_page = index // self._result_page_size
                    break
        self._fill_table(listed)

    def _show_result_page(self, page: int) -> None:
        self._result_page = page
        self._fill_table(self._view.list if self._scoped and self._view else None)

    def _change_result_page_size(self, size: int) -> None:
        self._result_page_size = size
        if self._result_layout is not None:
            self._result_layout.set_page_size(size)
        self._show_result_page(0)

    def _result_columns(self) -> tuple[tuple[str, ...], str]:
        """The list's headings, and the one of the reasons ("" without one)."""

        adapter = self.adapter
        if adapter is None:
            return ("",), ""
        why_heading = adapter.why_column
        columns = ("", *adapter.columns)
        return ((*columns, why_heading) if why_heading else columns), why_heading

    def _fill_table(self, listed: Listed | None = None) -> None:
        """Show the list anew. With ``listed`` (the same rows, perhaps in another order) only
        the page or the order is new: there is nothing to count again."""

        adapter = self.adapter
        columns, why_heading = self._result_columns()
        paged = self._paged_results()
        view = self._view if self._scoped else None
        if listed is not None and view is not None:
            view.reordered(listed)
        elif listed is None:
            listed = self._ordered_result_rows() if paged else self._visible()
            if view is not None:
                view.filled(listed, self._audit_counts, complete=self._result_count_known)
        rows = listed.rows
        self._result_rows_available = len(rows)
        if paged:
            self._result_page = max(
                0, min(self._result_page, (len(rows) - 1) // self._result_page_size)
            )
            start = self._result_page * self._result_page_size
            rows = rows[start : start + self._result_page_size]
        panel = self.picture_panel
        selected = self._selected_row()
        self._rows_by_key = {row.key: row for row in (rows if paged else self._rows)}
        if self._table_unseen:
            # Nobody sees its lines: it gets the headings only. The page keeps which result is
            # selected as the table would: the same one, else the first.
            if selected is None or all(row.key != selected.key for row in rows):
                selected = rows[0] if rows and panel is not None else None
            self._selected_key = "" if selected is None else selected.key
            rows, selected = (), None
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
        self.table.setColumnHidden(0, not self._writes or self.whole_list)
        self._fill_generation += 1
        fill = (rows, columns, why_heading, panel, selected)
        if not getattr(adapter, "fill_in_batches", False):
            self._fill_rows(fill, 0, len(rows))
            self._finish_fill(fill)
            return
        generation = self._fill_generation

        def step(first: int) -> None:
            if generation != self._fill_generation or self._closed:
                return
            last = self._fill_rows(fill, first, min(first + FILL_BATCH, len(rows)), timed=True)
            if last < len(rows):
                QTimer.singleShot(0, self, lambda: step(last))
            else:
                self._finish_fill(fill)

        step(0)

    @property
    def _table_unseen(self) -> bool:
        """0.9.9: whether a tool's own content (``set_body``) stands where the table does."""

        view = self._view if self._scoped else None
        return view is not None and view.shell.body not in {None, self.table}

    @property
    def filling(self) -> bool:
        """Whether a batched fill (``fill_in_batches``) still has rows to add."""

        return self._filling

    def _fill_rows(
        self, fill: tuple[Any, ...], first: int, last: int, *, timed: bool = False
    ) -> int:
        rows = fill[0]
        if not timed:
            self._write_rows(fill, ((i, rows[i]) for i in range(first, last)))
            return last
        self._filling = True
        until = time.perf_counter() + FILL_TURN
        while first < last:
            end = min(first + 16, last)
            self._write_rows(fill, ((i, rows[i]) for i in range(first, end)))
            first = end
            if time.perf_counter() >= until:
                break
        return first

    def _write_rows(self, fill: tuple[Any, ...], at: Iterable[tuple[int, ToolRow]]) -> None:
        """Write each of these rows into its line of the table."""

        _rows, columns, why_heading, panel, _selected = fill
        heading = str(getattr(self.adapter, "change_column", "") or "") if self._scoped else ""
        change_at = columns.index(heading) if heading in columns else -1
        # 0.9.10: the green check mark of a row that is right stands in the tool's
        # ``right_column``, by default in the change column.
        heading = str(getattr(self.adapter, "right_column", "") or heading)
        right_at = columns.index(heading) if heading in columns else -1
        ticked = self._ticks()
        for index, row in at:
            words, explanation, tip = row.text_for_display()
            check = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if row.selectable and self._writes:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            check.setFlags(flags)
            checked = self._writes and ticked(row)
            # An answer or a row without a choice has nothing to tick, so it has no box.
            if row.selectable and self._writes and not row.answer:
                check.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            check.setData(_ROW_KEY_ROLE, row.key)
            check.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                words[0]
                if row.answer
                else labels.TOOL_RUN_CHANGE(item=words[0] if words else row.key),
            )
            if reason := self._unticked.get(row.key):
                check.setToolTip(reason)
                check.setData(Qt.ItemDataRole.AccessibleDescriptionRole, reason)
            self.table.setItem(index, 0, check)
            cells = [check] if panel is not None else None
            for column, value in enumerate(words, start=1):
                if column == right_at and row.answer == "right":
                    cell = change_item(CellNote("right", value))
                elif column == change_at:
                    cell = change_cell(row, value, explanation)
                else:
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
            if self._scoped and row.left_out:
                mark_left_out(self.table, index)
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
        self.table.setColumnHidden(0, not self._writes or self.whole_list)
        with QSignalBlocker(header):
            self.table.setSortingEnabled(not self._paged_results())
            if self._result_layout is None and not self._paged_results():
                header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        if getattr(self.adapter, "single_choice", False):
            checked = self.checked_rows()
            if len(checked) == 1:
                selected = checked[0]
            elif selected is not None and selected.key in self._unticked:
                # Selecting a radio row ticks it. Do not choose a changed proposal again.
                selected = None
        restored = selected is not None and self.select_key(selected.key, navigate=False)
        if panel is not None and rows and not restored:
            self.table.selectRow(0)
        self.table.blockSignals(False)
        self.empty_state.refresh()
        # Restoring the highlighted row must not choose a partially written playlist again.
        self._selection_changed(choose=False)

    def _install_result_layout(
        self, columns: tuple[str, ...], panel: ToolPicturePanel | None
    ) -> None:
        adapter = self.adapter
        header = self.table.horizontalHeader()
        changes = getattr(adapter, "change_column", "") if self._scoped else ""
        widths = result_widths(
            len(columns),
            columns.index(changes) if changes in columns[1:] else 0,
            getattr(adapter, "column_widths", ()),
        )
        fit = getattr(panel, "results_fit", None) or results_fit(widths)
        fitter = fitter_for(self.table)
        if fitter is not None and fitter.fit is not fit:
            shiboken6.delete(fitter)
            fitter = None
        defaults = (36, *widths)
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
                if getattr(self.adapter, "single_choice", False):
                    self.set_checked([key])
                    return
                self._checks[key] = item.checkState() == Qt.CheckState.Checked
            self._update()

    def _selection_changed(self, *, choose: bool = True) -> None:
        """Present the complete result beside the table."""

        adapter = self.adapter
        row = self._selected_row()
        if (
            choose
            and row is not None
            and row.selectable
            and getattr(adapter, "single_choice", False)
            and not self._checks.get(row.key, False)
        ):
            self.set_checked([row.key])
        if self.picture_panel is not None:
            self.picture_panel.show_row(row)
        elif self._scoped and self._view is not None:
            self._view.show_row(row)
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
        before, self._rows = self._rows, tuple(rows)
        self._preview = None
        self._preview_service = None
        if not self._show_few_changed(before):
            self._fill_table()

    def _show_few_changed(self, before: tuple[ToolRow, ...]) -> bool:
        """0.9.9: write only the lines of the rows that are other objects than ``before``
        (a new list of 10,000 rows takes more than half a second at each decision). False when
        it takes a new list: other rows, many changed ones, or one that comes into the list."""

        if self._filling or self._paged_results() or len(before) != len(self._rows):
            return False
        if self._table_unseen:
            return False  # there is no line to write
        changed: dict[str, ToolRow] = {}
        for old, row in zip(before, self._rows, strict=True):
            if old is row:
                continue
            if old.key != row.key or len(changed) == FEW_ROWS:
                return False
            changed[row.key] = row
        if not changed:
            return False
        visible = self._visible()
        rows = visible.rows
        listed = {row.key for row in rows if row.key in changed}
        lines = {key: self._line_of(key) for key in changed}
        if any(lines[key] < 0 for key in listed):
            return False
        columns, why_heading = self._result_columns()
        fill = (rows, columns, why_heading, self.picture_panel, self._selected_row())
        self._result_rows_available = len(rows)
        if self._scoped and self._view is not None:
            self._view.filled(visible, self._audit_counts, complete=self._result_count_known)
        self._rows_by_key.update(changed)
        self.table.blockSignals(True)
        # Sorted again by ``_finish_fill``: a line would move away while it is written.
        self.table.setSortingEnabled(False)
        self._write_rows(fill, ((lines[key], changed[key]) for key in listed))
        for line in sorted((lines[key] for key in changed if key not in listed), reverse=True):
            if line >= 0:
                self.table.removeRow(line)
        self._finish_fill(fill)
        return True

    # A panel's own content -------------------------------------------------------------------

    def set_body(self, body: QWidget | None) -> None:
        """0.9.9: show ``body`` (a tool's own content, such as cards) where the list of a
        redesigned page stands; None gives the list its place back. Rows, ticks and the
        selection still go through the page. The unseen table is empty: it is filled when it
        gets its place back."""

        view = self._view
        if view is None:
            raise RuntimeError("Only a redesigned page has a place for a tool's own content.")
        selected = self._selected_row()
        if body is None:
            view.shell.set_body(self.table if self._scoped else None)
            self.table.show()
            if self._rows:
                self._fill_table()
                if selected is not None:
                    self.select_key(selected.key)
            return
        view.shell.set_body(body)
        self._selected_key = "" if selected is None else selected.key
        self.table.setParent(self)
        self.table.hide()
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)

    def set_touches(self, touches: Sequence[Touch], *, server: str = "") -> None:
        """0.9.9: say anew in the header what the open tool touches and how it is taken back,
        when that depends on what was chosen on the page."""

        if self._scoped and self._view is not None:
            self._view.set_touches(touches, server=server)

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
        if self._scoped and self._view is not None:
            return self._view.empty_text()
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
        if self._scoped and self._view is not None and not self._view.typed_filter():
            return ""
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

    def _line_of(self, key: str) -> int:
        """The table's line that shows this result now; -1: none."""

        model = self.table.model()
        found = model.match(model.index(0, 0), _ROW_KEY_ROLE, key, 1, Qt.MatchFlag.MatchExactly)
        return found[0].row() if found else -1

    def select_key(self, key: str, *, navigate: bool = True) -> bool:
        """Select the listed row of one result (its key); False when it is not listed."""

        if self._table_unseen and self._view is not None:
            listed = any(row.key == key for row in self._view.listed)
            if listed and key != self._selected_key:
                self._selected_key = key
                self._selection_changed()
            return listed
        if (line := self._line_of(key)) >= 0:
            self.table.selectRow(line)
            return True
        if navigate and self._paged_results():
            for index, row in enumerate(self._ordered_result_rows().rows):
                if row.key == key:
                    self._show_result_page(index // self._result_page_size)
                    return self.select_key(key, navigate=False)
        return False

    @property
    def _listed(self) -> Listed:
        """What the page lists: on every page of the table, under its chips and live filters."""

        return self._view.list if self._scoped and self._view else self._visible()

    @property
    def whole_list(self) -> bool:
        """The server takes the entire proposal in one confirmation."""
        return self._scoped and getattr(self.adapter, "takes_all", None) is not None

    def set_checked(self, keys: Sequence[str]) -> None:
        """Check exactly these listed rows (the ones that can be checked)."""

        if whole := self._paged_results() or self._table_unseen:
            # A radio choice also replaces a choice hidden by a search.
            if getattr(self.adapter, "single_choice", False):
                self.facts.whole.tick(self._checks, keys)
            else:
                self._listed.tick(self._checks, keys)
        wanted: Collection[str] = () if whole else set(keys)
        blocked = self.table.blockSignals(True)
        try:
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 0)
                if item is not None and item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    key = item.data(_ROW_KEY_ROLE)
                    checked = self._checks.get(key, False) if whole else key in wanted
                    if not whole:
                        self._checks[key] = checked
                    item.setCheckState(
                        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                    )
        finally:
            self.table.blockSignals(blocked)
        if len(keys) == 1 and getattr(self.adapter, "single_choice", False):
            self.select_key(keys[0])
        self._update()

    def _selected_row(self) -> ToolRow | None:
        if self._table_unseen:
            return self._rows_by_key.get(self._selected_key)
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
            and not self.out_of_date()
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
        if self._scoped and self._view is not None:
            return self._view.step()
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
        if self._hold_update:
            return
        if self._scoped and self._view is not None:
            self._view.update()
            return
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
            self.preview_button,
            busy_reason or ("" if planned else labels.TOOL_PAGE_WHY_CHOOSE()),
            enabled=not apply_paused,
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
        if self._scoped and self._result_rows_available <= min(LIST_PAGE_SIZES):
            paged = False  # one page holds them all: no pager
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
            parts = [self.open_words() or labels.TOOL_RUN_NOTHING_FOUND()]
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
        self._progress_timer.stop()
        self._closed = True
        self.job.request_cancel()
        self._cancel.set()
        self._runner.discard()
        if self._view is not None:
            self._view.shutdown()


__all__ = [
    "READ_ONLY_STEP_NAMES",
    "STEP_APPLY",
    "STEP_AUDIT",
    "STEP_CHOOSE",
    "STEP_NAMES",
    "STEP_PREVIEW",
    "STEP_RESULTS",
    "STEP_REVIEW",
    "STEP_RUN",
    "STEP_UNDO",
    "ActionOutcome",
    "ApplyOutcome",
    "AuditOutcome",
    "PreviewOutcome",
    "RowText",
    "StepIndicator",
    "ToolAction",
    "ToolAdapter",
    "ToolFilter",
    "ToolOption",
    "ToolPicturePanel",
    "ToolRow",
    "ToolRunPage",
    "ago",
    "bind_tool_keys",
    "step_names",
    "tool_results_with_detail",
    "tool_writes",
]
