"""Build declarative edits and review the exact effect of one selected-track batch.

0.8.58: an edit of more than 256 tracks (up to Unlimited, setting ``tag_editor_batch_size``)
runs on the job runner: the dialog lists the selection, submits the preview and polls it on
worker threads, shows its percentage and time left with Pause, Continue and Cancel, pages
through the planned changes in batches, and confirms the whole edit once. Nothing per
track runs on the GUI thread. 0.8.61: no Stop; Cancel asks first and discards the run's
progress (the chunks already written stay written, with the edit's Undo), and Preview changes on
a paused edit asks Continue or Start over.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any, Final, cast

from pydantic import TypeAdapter, ValidationError
from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.home_overview import plural
from beatneat.application.job_progress import run_line
from beatneat.automation.tag_editor import (
    MAX_TAG_BATCH,
    TAG_APPLY,
    TAG_INSPECT,
    TAG_NAMES_PREVIEW,
    TAG_PREVIEW,
)
from beatneat.automation.tag_editor_batches import (
    MAX_PAGE,
    TAG_BATCH_APPLY,
    TAG_BATCH_ITEMS,
    TAG_BATCH_PREVIEW,
)
from beatneat.db.engine import SessionFactory
from beatneat.domain.tag_editor import (
    CUSTOM_PREFIX,
    MAX_ACTIONS,
    MULTI_VALUE_FIELDS,
    TAG_FIELDS,
    TagAction,
    custom_tag_name,
)
from beatneat.ui import messages_pages as msg
from beatneat.ui import review_messages as words
from beatneat.ui import run_capacity
from beatneat.ui.action_availability import waits_for
from beatneat.ui.audit_controls import CANCEL_TEXT, CONTINUE_TEXT, PAUSE_TEXT
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.notices import show_notice
from beatneat.ui.page_controls import PageControls
from beatneat.ui.recovery_refusal import recovery_refusal
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_fit import TableFit
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import PersistentTableBehavior
from beatneat.ui.tag_form import LABELS, Common, Reader, TagForm
from beatneat.ui.tag_name_pattern_panel import TagNamePatternPanel
from beatneat.ui.tag_preview_choice import TagPreviewChoice
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write
from beatneat.ui.write_space_words import space_words

if TYPE_CHECKING:
    from beatneat.ui.tool_server_service import ToolService

type _Document = dict[str, Any]
type TrackSource = Callable[[], Sequence[tuple[int, Path]]]

_ACTIONS: Final = (
    ("Set value", "set"),
    ("Clear", "clear"),
    ("Replace text", "replace"),
    ("Change case", "case"),
    ("Fill from a template", "template"),
    ("Split into values", "split"),
    ("Join values", "join"),
)
_ACTION: Final[TypeAdapter[TagAction]] = TypeAdapter(TagAction)
# A large edit's preview is read and shown a page at a time.
PAGE_SIZE: Final = 100
_LIST_ID: Final = "tag-editor-preview"
_CHANGE_HEADERS: Final = ("Track", "Field", "Before", "After")
NAME_MATCH_SAMPLE: Final = 12
# The worker lists a large selection a slice at a time and pauses between slices, so the
# window keeps the interpreter often enough to stay within its 50 ms budget.
_LIST_SLICE: Final = 2_000
_LIST_PAUSE_S: Final = 0.002
_POLL_MS: Final = 500
_ACTIVE: Final = frozenset({"queued", "running"})
_PAGE_KINDS: Final = (
    ("Changes", "changes"),
    ("Left out", "left_out"),
    ("Unchanged", "unchanged"),
)


class _PageRows(TextTableModel):
    """The shown page of a large preview (at most a few hundred rows)."""

    def __init__(self, table: QTableView) -> None:
        super().__init__(table)
        self.headers: tuple[str, ...] = _CHANGE_HEADERS
        self._rows: list[tuple[str, ...]] = []

    def replace(self, headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
        self.beginResetModel()
        self.headers = headers
        self._rows = rows
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.headers)

    def text_for_paint(self, row: int, column: int) -> str:
        return self._rows[row][column]

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if index.isValid() and role in {
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.ToolTipRole,
        }:
            return self._rows[index.row()][index.column()]
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None


def _preview_schema(kind: str, name_mode: bool) -> tuple[str, tuple[str, ...]]:
    if kind == "changes":
        if name_mode:
            return f"{_LIST_ID}-name-changes", (*_CHANGE_HEADERS, "Value from")
        return _LIST_ID, _CHANGE_HEADERS
    if kind == "left_out":
        return f"{_LIST_ID}-left-out", ("Track", "Reason")
    if name_mode:
        return f"{_LIST_ID}-name-matches", ("Track", "Field", "Matched value", "Value from")
    return f"{_LIST_ID}-unchanged", ("Track", "Path")


class TagEditorDialog(QDialog):
    """The editor owns drafts. The service owns the exact preview and authorization."""

    changed = Signal(object)

    def __init__(
        self,
        tracks: Sequence[tuple[int, Path]],
        service_factory: Callable[[], ToolService],
        *,
        parent: QWidget | None = None,
        workflows: Mapping[str, Callable[[], None]] | None = None,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        write_blocker: Callable[[Sequence[Path]], str | None] = lambda _paths: None,
        track_source: TrackSource | None = None,
        track_count: int | None = None,
        custom_fields: Sequence[str] = (),
        sample_source: TrackSource | None = None,
        session_factory: SessionFactory | None = None,
        read_form: Reader | None = None,
        suggestion: tuple[str, tuple[str, ...] | None, str] | None = None,
        rescan: Callable[[], None] | None = None,
        setup: tuple[str, str, Callable[[], None]] | None = None,
        open_recovery: Callable[[str], None] | None = None,
        completed: Callable[[_Document], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tagEditorDialog")
        self.setWindowTitle(msg.LIBRARY_EDIT_WINDOW())
        self.resize(650, min(690, self.screen().availableGeometry().height() - 60))
        self._completed = completed
        # A field, the value the songs share now (None: they differ) and a value to draft for it.
        self._suggestion = suggestion
        self._cancel_read = Event()
        self._rescan = rescan
        self._open_recovery = open_recovery
        self._blocked = setup is not None
        self._cure: Callable[[], None] | None = None
        self._tracks = tuple(tracks)
        # 0.8.58: a large selection is listed by a worker (``track_source``), never here.
        self._source: TrackSource = track_source or (lambda: self._tracks)
        self._sample_source: TrackSource = sample_source or (
            lambda: self._tracks[:NAME_MATCH_SAMPLE]
        )
        self._count = len(self._tracks) if track_count is None else int(track_count)
        self._large = self._count > MAX_TAG_BATCH
        self._factory = service_factory
        self._session_factory = session_factory
        self._page_layout: PersistentTableBehavior | None = None
        self._page_layout_id = ""
        self._page_size = PAGE_SIZE
        self._confirm = confirm
        self._write_blocker = write_blocker
        self._actions: list[TagAction] = []
        self._apply_paths: tuple[Path, ...] = ()
        self._saved_service: ToolService | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        # The large edit's run is polled and controlled on its own worker.
        self._run_runner = TaskRunner(self)
        self._run_runner.succeeded.connect(self._run_finished)
        self._run_runner.failed.connect(self._run_failed)
        self._run: _Document = {}
        self._run_kind = ""
        self._pending_control: str | None = None
        self._batch: _Document = {}
        self._choice = TagPreviewChoice()
        self._page: _Document = {}
        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._name_reader = TaskRunner(self)
        self._name_reader.succeeded.connect(self._show_name_matches)
        self._name_reader.failed.connect(self._show_name_error)
        self._name_timer = QTimer(self)
        self._name_timer.setSingleShot(True)
        self._name_timer.setInterval(225)
        self._name_timer.timeout.connect(self._read_name_matches)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 10, 18, 12)
        heading = QLabel(self.windowTitle(), self)
        heading.setObjectName("tagEditorHeading")
        outer.addWidget(heading)
        self.form_scroll = QScrollArea(self)
        self.form_scroll.setObjectName("tagEditorScroll")
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(self.form_scroll, 1)
        body = QWidget()
        self.form_scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        self.form = TagForm(self._count, self)
        layout.addWidget(self.form)
        self.more = QPushButton(msg.LIBRARY_EDIT_MORE(), self)
        self.more.setCheckable(True)
        self.more.setMinimumHeight(26)
        self.more.setAutoDefault(False)
        options = QHBoxLayout()
        options.setSpacing(12)
        options.addWidget(self.more)
        hint = QLabel(msg.LIBRARY_EDIT_MULTI(), body)
        hint.setObjectName("libraryScopeSummary")
        hint.setWordWrap(True)
        options.addWidget(hint, 1)
        layout.addLayout(options)
        selection = QHBoxLayout()
        self.names_button = QPushButton("Tags from names", self)
        self.names_button.setObjectName("tagEditorNamesButton")
        self.names_button.setMinimumHeight(24)
        self.names_button.setAutoDefault(False)
        self.names_button.setCheckable(True)
        self.names_button.toggled.connect(self._name_mode_changed)
        selection.addWidget(self.names_button)
        layout.addLayout(selection)

        self.manual = QWidget(self)
        manual_layout = QVBoxLayout(self.manual)
        manual_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.manual, 1)
        form = QFormLayout()
        manual_layout.addLayout(form)
        self.field = QComboBox(self)
        self.field.setAccessibleName("Field to edit")
        for field, label in editable_tag_labels(custom_fields).items():
            self.field.addItem(label, field)
        self.field.setCurrentIndex(self.field.findData("title"))
        self.action = QComboBox(self)
        self.action.setAccessibleName("Tag action")
        self._custom_action_mode = False
        for title, action in _ACTIONS:
            self.action.addItem(title, action)
        self.argument = QPlainTextEdit(self)
        self.argument.setMaximumHeight(78)
        self.argument_label = QLabel("Value", self)
        self.argument_label.setBuddy(self.argument)
        self.replacement = QPlainTextEdit(self)
        self.replacement.setMaximumHeight(78)
        self.replacement.setAccessibleName("Replacement text")
        self.replace_label = QLabel("Replacement", self)
        self.replace_label.setBuddy(self.replacement)
        self.case = QComboBox(self)
        self.case.setAccessibleName("Case mode")
        for title, mode in (
            ("Upper case", "upper"),
            ("Lower case", "lower"),
            ("Title case", "title"),
        ):
            self.case.addItem(title, mode)
        self.case_label = QLabel("Case", self)
        self.case_label.setBuddy(self.case)
        form.addRow("&Field", self.field)
        form.addRow("&Action", self.action)
        form.addRow(self.argument_label, self.argument)
        form.addRow(self.replace_label, self.replacement)
        form.addRow(self.case_label, self.case)

        self.action_hint = QLabel(msg.LIBRARY_EDIT_MORE_HINT(), self.manual)
        self.action_hint.setWordWrap(True)
        manual_layout.addWidget(self.action_hint)
        commands = QHBoxLayout()
        manual_layout.addLayout(commands)
        self.add_action = self._button(commands, "Add action", self._add)
        self.add_action.setAccessibleDescription(self.action_hint.text())
        self.remove_action = self._button(commands, "Remove action", self._remove)
        commands.addStretch()
        self.action_list = QListWidget(self)
        self.action_list.setMinimumHeight(78)
        self.action_list.setAccessibleName("Queued tag actions in execution order")
        manual_layout.addWidget(self.action_list, 1)
        self.name_patterns = TagNamePatternPanel(self)
        self.name_patterns.suggest([path for _, path in self._tracks[:NAME_MATCH_SAMPLE]])
        self.name_patterns.setVisible(False)
        self.name_patterns.changed.connect(self._name_pattern_changed)
        layout.addWidget(self.name_patterns)
        self._build_references(layout, workflows or {})
        layout.addStretch()
        self._build_large(outer)
        self.busy_bar = QProgressBar(self)
        self.busy_bar.setAccessibleName(msg.LIBRARY_EDIT_READ_PROGRESS())
        self.busy_bar.setRange(0, 0)
        self.busy_bar.hide()
        outer.addWidget(self.busy_bar)
        self.status = QLabel("", self)
        self.status.setAccessibleName("Tag editor status")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        links = QHBoxLayout()
        outer.addLayout(links)
        self.limit_link = self._button(links, msg.RECOVERY_LIMIT_LINK(), self._visit_limit)
        self.usage_link = self._button(links, msg.RECOVERY_USAGE_LINK(), self._visit_usage)
        self.usage_link.setObjectName("open_backupUsageStatus")
        self._limit_control = ""
        links.addStretch()
        self._hide_recovery_links()
        footer = QHBoxLayout()
        outer.addLayout(footer)
        self.change_count = QLabel(self)
        footer.addWidget(self.change_count)
        self.cure = self._button(footer, msg.LIBRARY_EDIT_SCAN(), self._fix)
        self.cure.hide()
        footer.addStretch()
        self.preview = self._button(footer, self._write_label(), self._preview)
        self.preview.setProperty("kind", "write")
        self.preview.setProperty("writeAction", True)
        for sequence in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(self.preview.click)
        self.apply_button = self._button(footer, "Apply changes…", self._apply_reviewed)
        self.apply_button.setObjectName("tagEditorApplyLargeButton")
        self.apply_button.setProperty("kind", "write")
        self.apply_button.setProperty("writeAction", True)
        self.apply_button.setVisible(False)
        self.close_button = self._button(footer, "Close", self.reject)
        self.action.currentIndexChanged.connect(self._refresh_controls)
        self.field.currentIndexChanged.connect(self._refresh_controls)
        self.action_list.currentRowChanged.connect(self._refresh_controls)
        self._runner.busy_changed.connect(self._busy_changed)
        self._runner.progress.connect(self._reading)
        self.form.changed.connect(self._draft_changed)
        self.more.toggled.connect(self._advanced)
        self._advanced(False)
        if self._large:
            self.status.setText(
                f"This edit of {self._count:,} tracks is previewed and written in chunks of "
                f"{MAX_TAG_BATCH}. You can pause, continue or cancel it; one Undo restores all."
            )
        if setup:
            self._block(*setup)
        elif read_form is not None:
            self._started = time.monotonic()
            self.status.setText(msg.LIBRARY_EDIT_LOADING())
            cancel = self._cancel_read
            self._runner.start("read", lambda progress: read_form(progress, cancel))
        self._refresh_controls()

    def _write_label(self) -> str:
        return (
            msg.LIBRARY_EDIT_WRITE_ONE()
            if self._count == 1
            else msg.LIBRARY_EDIT_WRITE_MANY(n=self._count)
        )

    def _reading(self, phase: str, done: int, total: int, name: str) -> None:
        elapsed = time.monotonic() - self._started
        eta = elapsed * (total - done) / done if done else None
        self.busy_bar.setRange(0, total)
        self.busy_bar.setValue(done)
        self.status.setText(
            msg.LIBRARY_EDIT_PROGRESS(
                name=name[:80], progress=run_line(done, total, unit="songs", eta_seconds=eta)
            )
        )

    def _block(self, reason: str, label: str, action: Callable[[], None]) -> None:
        self._blocked = True
        self.status.setText(reason)
        self.cure.setText(label)
        self.cure.show()
        self._cure = action
        self._refresh_controls()

    def _fix(self) -> None:
        if self._cure:
            self.reject()
            if not self.isVisible():
                QTimer.singleShot(0, self._cure)

    def _hide_recovery_links(self) -> None:
        self.limit_link.hide()
        self.usage_link.hide()
        self.status.setToolTip("")

    def _visit_limit(self) -> None:
        self._visit_recovery(self._limit_control)

    def _visit_usage(self) -> None:
        self._visit_recovery("backupUsageStatus")

    def _visit_recovery(self, control: str) -> None:
        open_page = self._open_recovery
        if open_page and not self._runner.busy and not self._run_active():
            self.reject()
            if not self.isVisible():
                QTimer.singleShot(0, lambda: open_page(control))

    def _draft_changed(self) -> None:
        self._hide_recovery_links()
        self._forget_batch()
        self._refresh_controls()

    def _busy_changed(self, busy: bool) -> None:
        # A result can immediately start another job. Keep the form disabled between
        # the two instead of restyling every editor twice in the same event.
        if busy:
            self._hide_recovery_links()
            self._refresh_controls()
        else:
            QTimer.singleShot(0, self, self._refresh_controls)

    def _advanced(self, active: bool) -> None:
        if not active:
            self.names_button.setChecked(False)
            self.references_button.setChecked(False)
            self.reference_box.hide()
        self.manual.setVisible(active)
        self.names_button.setVisible(active)
        self.references_button.setVisible(active)
        if active:
            self.field.setFocus()
            # The scroll range changes after the newly visible widgets are laid out.
            QTimer.singleShot(0, self, self._reveal_actions)
        self._refresh_controls()

    def _reveal_actions(self) -> None:
        if self.manual.isVisible():
            self.form_scroll.ensureWidgetVisible(self.add_action, 0, 130)

    def _button(self, layout: QHBoxLayout, text: str, call: Callable[[], None]) -> QPushButton:
        button = QPushButton(text, self)
        button.setMinimumHeight(24)
        button.setAutoDefault(False)
        button.clicked.connect(call)
        layout.addWidget(button)
        return button

    def _build_large(self, layout: QVBoxLayout) -> None:
        """The run row (progress, Pause, Continue, Cancel) and the paged preview."""

        self.run_box = QWidget(self)
        self.run_box.setObjectName("tagEditorRunBox")
        self.run_box.setVisible(False)
        run_layout = QHBoxLayout(self.run_box)
        run_layout.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar(self.run_box)
        self.progress.setAccessibleName("Large tag edit progress")
        self.progress.setRange(0, 100)
        run_layout.addWidget(self.progress, 1)
        self.pause_button = self._button(run_layout, PAUSE_TEXT, lambda: self._control("pause"))
        self.continue_button = self._button(
            run_layout, CONTINUE_TEXT, lambda: self._control("resume")
        )
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the edit's progress.
        self.cancel_button = self._button(run_layout, f"{CANCEL_TEXT}…", self._cancel)
        self.cancel_button.setObjectName("tagEditorCancelButton")
        self.cancel_button.setAccessibleName("Cancel: the tag edit")
        layout.addWidget(self.run_box)
        self.run_text = QLabel("", self)
        self.run_text.setAccessibleName("Large tag edit run status")
        self.run_text.setWordWrap(True)
        self.run_text.setVisible(False)
        layout.addWidget(self.run_text)

        self.preview_box = QWidget(self)
        self.preview_box.setObjectName("tagEditorBatchPreview")
        self.preview_box.setVisible(False)
        box = QVBoxLayout(self.preview_box)
        box.setContentsMargins(0, 0, 0, 0)
        self.preview_summary = QLabel("", self.preview_box)
        self.preview_summary.setWordWrap(True)
        self.preview_summary.setAccessibleName("Large tag edit preview summary")
        box.addWidget(self.preview_summary)
        pager = QHBoxLayout()
        self.page_kind = QComboBox(self.preview_box)
        self.page_kind.setAccessibleName("Preview list to show")
        for label, kind in _PAGE_KINDS:
            self.page_kind.addItem(label, kind)
        self.page_kind.currentIndexChanged.connect(lambda _index: self._load_page(0))
        pager.addWidget(self.page_kind)
        self.page_label = QLabel("", self.preview_box)
        self.page_label.setAccessibleName("Preview page")
        pager.addWidget(self.page_label, 1)
        box.addLayout(pager)
        self.pager = PageControls()
        self.pager.page_requested.connect(lambda page: self._load_page(page * self._page_size))
        self.pager.page_size_changed.connect(self._change_page_size)
        box.addWidget(self.pager)
        self.page_table = QTableView(self.preview_box)
        self.page_table.setObjectName("tagEditorBatchPreviewTable")
        self.page_table.setAccessibleName("Planned tag changes, one page")
        self.page_table.verticalHeader().setVisible(False)
        self.page_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.page_rows = _PageRows(self.page_table)
        proxy = QSortFilterProxyModel(self.page_table)
        proxy.setSourceModel(self.page_rows)
        proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.page_table.setModel(proxy)
        box.addWidget(self.page_table, 1)
        layout.addWidget(self.preview_box, 2)

    @Slot()
    def _refresh_controls(self) -> None:
        field = str(self.field.currentData())
        custom = custom_tag_name(field) is not None
        if custom != self._custom_action_mode:
            self._custom_action_mode = custom
            previous = self.action.currentData()
            with QSignalBlocker(self.action):
                self.action.clear()
                for label, value in _ACTIONS:
                    if not custom or value in {"set", "clear"}:
                        self.action.addItem(label, value)
                self.action.setCurrentIndex(max(0, self.action.findData(previous)))
        action = str(self.action.currentData())
        argument_labels = {
            "set": "Value",
            "replace": "Find text",
            "template": "Template",
            "split": "Separator",
            "join": "Separator",
        }
        has_argument = action in argument_labels
        self.argument.setVisible(has_argument)
        self.argument_label.setVisible(has_argument)
        if has_argument:
            label = argument_labels[action]
            self.argument_label.setText(label)
            self.argument.setAccessibleName(label)
        self.argument.setPlaceholderText("{artist} - {title}" if action == "template" else "")
        self.replacement.setVisible(action == "replace")
        self.replace_label.setVisible(action == "replace")
        self.case.setVisible(action == "case")
        self.case_label.setVisible(action == "case")
        running = self._run_active()
        paused = self._run_paused()
        ready = not self._blocked and not self._runner.busy and not running and not paused
        name_mode = self.names_button.isChecked()
        changes = self.form.changed_fields()
        changes.update(item.field for item in self._actions)
        self.change_count.setText(msg.LIBRARY_EDIT_CHANGED_TAGS(n=len(changes)))
        self.change_count.setVisible(bool(changes) and not name_mode)
        self.form.setEnabled(ready and not name_mode)
        self.more.setEnabled(ready)
        self.manual.setEnabled(ready)
        measuring = self._runner.phase in {"read", "count"}
        self.busy_bar.setVisible((self._runner.busy and not self._large) or measuring)
        if not measuring:
            self.busy_bar.setRange(0, 0)
        self.more.setText(
            msg.LIBRARY_EDIT_ACTION_COUNT(n=len(self._actions))
            if self._actions
            else msg.LIBRARY_EDIT_MORE()
        )
        self.names_button.setEnabled(ready)
        self.name_patterns.setEnabled(ready)
        multi = field in MULTI_VALUE_FIELDS
        self.add_action.setEnabled(
            ready
            and len(self._actions) < MAX_ACTIONS
            and (multi or action not in {"split", "join"})
        )
        self.remove_action.setEnabled(ready and self.action_list.currentRow() >= 0)
        has_edit = (
            bool(self.name_patterns.file.text())
            if name_mode
            else bool(self._actions) or self.form.dirty()
        )
        self.preview.setText(
            "Preview changes"
            if name_mode or (self._large and self._actions)
            else self._write_label()
        )
        # 0.8.61: Preview changes on a paused large edit asks Continue or Start over.
        self.preview.setEnabled(
            has_edit
            and (name_mode or self.form.valid())
            and (ready or (not self._runner.busy and paused and self._large))
        )
        self.close_button.setEnabled(
            (not self._runner.busy or self._runner.phase == "read") and not running
        )
        self.references_button.setEnabled(ready)
        self.reference_box.setEnabled(not self._runner.busy)
        status = str(self._run.get("status") or "")
        self.pause_button.setEnabled(running and status == "running")
        self.cancel_button.setEnabled(
            (running or paused)
            and self._run.get("control") != "cancel"
            and bool((self._run.get("controls") or {}).get("cancel", True))
        )
        self.continue_button.setEnabled(paused)
        confirmable = bool(run_capacity.token(self._batch)) and not running
        self.apply_button.setVisible(
            ((self._large and bool(self._actions)) or name_mode) and confirmable
        )
        self.apply_button.setEnabled(confirmable and not self._runner.busy)
        total = int(self._page.get("total") or 0)
        offset = int(self._page.get("offset") or 0)
        self.pager.set_state(offset // self._page_size, self._page_size, total)
        self.pager.setEnabled(not self._runner.busy and bool(self._page))

    def _run_active(self) -> bool:
        return str(self._run.get("status") or "") in _ACTIVE

    def _run_paused(self) -> bool:
        return str(self._run.get("status") or "") == "paused"

    def _build_references(
        self, layout: QVBoxLayout, workflows: Mapping[str, Callable[[], None]]
    ) -> None:
        row = QHBoxLayout()
        layout.addLayout(row)
        self.references_button = self._button(row, words.INSPECT_MORE_TAGS(), self._references)
        self.references_button.setCheckable(True)
        row.addStretch()
        self.reference_box = QWidget(self)
        self.reference_box.setVisible(False)
        layout.addWidget(self.reference_box)
        reference_layout = QVBoxLayout(self.reference_box)
        reference_layout.setContentsMargins(0, 0, 0, 0)
        self.reference_data = QPlainTextEdit(self.reference_box, readOnly=True)
        self.reference_data.setAccessibleName(
            "Existing custom tags and tags managed by other tools"
        )
        self.reference_data.setMaximumHeight(160)
        reference_layout.addWidget(self.reference_data)
        links = QFormLayout()
        links.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        reference_layout.addLayout(links)
        for key, field, label, name in (
            ("musicbrainz", "MusicBrainz identity", "Edit in Research", "tagEditorResearchLink"),
            ("loudness", "ReplayGain and R128", "Open Audio leveling", "tagEditorLoudnessLink"),
            ("artwork", "Embedded artwork", "Write a cover", "tagEditorCoverLink"),
            ("ratings", "Ratings and play counts", "Open Duplicates", "tagEditorRatingsLink"),
        ):
            if callback := workflows.get(key):
                button = QPushButton(label, self.reference_box)
                button.setObjectName(name)
                button.setAutoDefault(False)
                button.setMinimumHeight(24)
                button.clicked.connect(
                    lambda _checked=False, action=callback: self._open_workflow(action)
                )
                links.addRow(field, button)

    @Slot()
    def _references(self) -> None:
        visible = self.references_button.isChecked()
        self.reference_box.setVisible(visible)
        if visible:
            source = self._source
            large = self._large
            self.reference_data.setPlainText(
                f"Reading the first {MAX_TAG_BATCH} selected tracks."
                if large
                else "Reading the selected tracks."
            )

            def arguments() -> dict[str, Any]:
                # Inspect reads at most one batch: a large selection shows its first tracks.
                return {
                    "tracks": [
                        {"inventory_id": inventory_id, "path": str(path)}
                        for inventory_id, path in list(source())[:MAX_TAG_BATCH]
                    ]
                }

            self._invoke("inspect", TAG_INSPECT, arguments)

    def _open_workflow(self, action: Callable[[], None]) -> None:
        if not self._runner.busy and not self._run_active():
            self.reject()
            QTimer.singleShot(0, action)

    @Slot()
    def _add(self) -> None:
        action = str(self.action.currentData())
        field = str(self.field.currentData())
        raw = self.argument.toPlainText()
        args: dict[str, Any] = {"action": action, "field": field}
        if action == "clear":
            args.update(action="set", value=None)
        elif action == "set":
            args["value"] = raw
        elif action == "replace":
            args.update(find=raw, replacement=self.replacement.toPlainText())
        elif action == "case":
            args["mode"] = self.case.currentData()
        elif action == "template":
            args["template"] = raw
        else:
            args["separator"] = raw
        try:
            result = _ACTION.validate_python(args)
        except ValidationError as exc:
            self.status.setText(exc.errors(include_input=False)[0]["msg"])
            return
        self._actions.append(result)
        self.argument.clear()
        self.replacement.clear()
        caption = f"{self.action.currentText()} · {tag_field_label(field)}"
        if raw and action not in {"case", "clear"}:
            caption += f" · {raw.splitlines()[0][:80]}"
        self.action_list.addItem(caption)
        self.action_list.setCurrentRow(len(self._actions) - 1)
        self.status.clear()
        self._forget_batch()
        self._refresh_controls()

    @Slot()
    def _remove(self) -> None:
        position = self.action_list.currentRow()
        if position >= 0:
            self.action_list.takeItem(position)
            self._actions.pop(position)
            self._forget_batch()
            self._refresh_controls()

    @Slot()
    def _preview(self) -> None:
        self._start_preview(TagPreviewChoice())

    def _start_preview(self, scope: TagPreviewChoice) -> None:
        if not self.names_button.isChecked() and not self.form.valid():
            return
        actions = self.form.tag_actions() + [
            action.model_dump(mode="json") for action in self._actions
        ]
        numbering = self.form.number.isChecked()
        name_mode = self.names_button.isChecked()
        pattern = self.name_patterns.arguments() if name_mode else None
        if name_mode:
            self._name_timer.stop()
            self._name_reader.discard()
            self._forget_batch()
        if self._large:
            if self._run_paused():
                choice = run_start_choice(
                    self,
                    "The tag edit",
                    self._run,
                    unit="tracks",
                    writes_files=self._run_kind == "apply",
                )
                if choice == "continue":
                    self._control("resume")
                    return
                if choice != "start_over":
                    return
                # Start over: the paused edit's progress is discarded first.
                self._control("cancel")
                self._run = {}
            self._choice = scope
            self._preview_large(pattern if pattern is not None else {"actions": actions})
            return
        self._choice = scope
        tracks = self._tracks
        if pattern is not None:
            self.status.setText("Preparing exact tag changes from names.")
            self._invoke(
                "names",
                TAG_NAMES_PREVIEW,
                lambda: {
                    "tracks": _track_references(scope.selected(tracks)),
                    **pattern,
                    **scope.arguments(),
                },
            )
            return
        self.status.setText("Preparing exact changes.")
        self._invoke(
            "preview",
            TAG_PREVIEW,
            lambda: {
                "tracks": [
                    {
                        "inventory_id": inventory_id,
                        "path": str(path),
                        "actions": (
                            [
                                *actions,
                                {"field": "track_number", "action": "set", "value": str(index)},
                            ]
                            if numbering
                            else actions
                        ),
                    }
                    for index, (inventory_id, path) in enumerate(scope.selected(tracks), 1)
                ],
                **scope.arguments(),
            },
        )

    def _invoke(
        self, phase: str, operation: str, arguments: Mapping[str, Any] | Callable[[], Any]
    ) -> None:
        saved = self._saved_service
        factory = self._factory

        def work(_progress: Progress) -> tuple[ToolService, dict[str, Any]]:
            service = saved or factory()
            if (
                operation != TAG_INSPECT
                and not isinstance(service, ToolServerService)
                and not service.derived_writes_allowed()
            ):
                raise ValueError("The writer changed. Open a fresh tag preview.")
            values = arguments() if callable(arguments) else dict(arguments)
            return service, service.invoke(operation, values)

        self._runner.start(phase, work)

    # -- live draft matching -----------------------------------------------------------------

    @Slot(bool)
    def _name_mode_changed(self, active: bool) -> None:
        self.names_button.setText("Manual actions" if active else "Tags from names")
        self.manual.setVisible(not active and self.more.isChecked())
        self.form.setVisible(not active)
        self.name_patterns.setVisible(active)
        self._name_pattern_changed()
        if active:
            if self.form.dirty() or self._actions:
                self.status.setText(msg.LIBRARY_EDIT_NAME_ONLY())
            self.name_patterns.preset.setFocus()

    @Slot()
    def _name_pattern_changed(self) -> None:
        self._name_reader.discard()
        self._name_timer.stop()
        self._forget_batch()
        self.status.clear()
        if self.names_button.isChecked():
            self.name_patterns.matches.setPlainText("Matching selected names…")
            self._name_timer.start()
        self._refresh_controls()

    @Slot()
    def _read_name_matches(self) -> None:
        arguments = self.name_patterns.arguments()
        source, factory = self._sample_source, self._factory

        def work(_progress: Progress) -> _Document:
            tracks = _track_references(source())
            if not tracks:
                return {}
            return factory().invoke(
                TAG_NAMES_PREVIEW, {**arguments, "tracks": tracks, "match_only": True}
            )

        def start() -> None:
            self._name_reader.start("matches", work)

        self._name_reader.replace_when_idle(start)

    @Slot(str, object)
    def _show_name_matches(self, _phase: str, result: object) -> None:
        document = cast(_Document, result)
        lines: list[str] = []
        if self._count > NAME_MATCH_SAMPLE:
            lines.append(
                f"First {NAME_MATCH_SAMPLE} selected tracks. Preview changes to check all tracks."
            )
        for item in document.get("items", ()):
            lines.append(Path(item["path"]).name)
            for field, value in item["values"].items():
                source = _name_source_text(item, field)
                lines.append(f"  {tag_field_label(field)} = {value} · {source}")
        for item in (*document.get("unmatched", ()), *document.get("refusals", ())):
            lines.append(f"{Path(item['path']).name} · Left out · {item['reason']}")
        self.name_patterns.matches.setPlainText(
            "\n".join(lines) or "Choose Preview changes to check the selection."
        )

    @Slot(str, str)
    def _show_name_error(self, _phase: str, message: str) -> None:
        self.name_patterns.matches.setPlainText(message)

    # -- a large edit (0.8.58) ---------------------------------------------------------------

    def _preview_large(self, edit: Mapping[str, Any]) -> None:
        source, count, scope = self._source, self._count, self._choice

        def arguments() -> dict[str, Any]:
            tracks = source()
            if len(tracks) != count:
                raise ValueError("The Library selection changed. Select the tracks again.")
            tracks = scope.selected(tracks)
            listed: list[dict[str, Any]] = []
            for start in range(0, len(tracks), _LIST_SLICE):
                for inventory_id, path in tracks[start : start + _LIST_SLICE]:
                    listed.append({"inventory_id": inventory_id, "path": str(path)})
                    pause_for_gui()
                time.sleep(_LIST_PAUSE_S)
            return {"tracks": listed, **edit, **scope.arguments()}

        self._forget_batch()
        self._run_kind = "preview"
        selected = count - sum(map(len, scope.excluded))
        self.status.setText(f"Starting the preview of {plural(selected, 'track')}.")
        self._start_run("run", TAG_BATCH_PREVIEW, arguments)

    def _start_run(self, phase: str, operation: str, arguments: Callable[[], Any]) -> None:
        saved = self._saved_service
        factory = self._factory

        def work(_progress: Progress) -> tuple[ToolService, dict[str, Any]]:
            service = saved or factory()
            if isinstance(service, ToolServerService):
                pass
            elif not service.derived_writes_allowed():
                raise ValueError("The writer changed. Open a fresh tag preview.")
            else:
                service.operation_runs.background = True
            # No full collection walks the listed selection while it is submitted (it would hold
            # the interpreter from the window); what stays alive after it is frozen.
            with long_lived_build():
                return service, service.invoke(operation, arguments())

        self._runner.start(phase, work)

    @Slot()
    def _poll(self) -> None:
        run_id = self._run.get("run_id")
        if run_id and not self._run_runner.busy:
            self._run_call("operations.runs.get", {"run_id": run_id})

    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the edit's progress (written chunks stay,
        with their Undo)."""

        if confirm_run_cancel(
            self,
            "The tag edit",
            self._run,
            unit="tracks",
            writes_files=self._run_kind == "apply",
        ):
            self._control("cancel")

    def _control(self, control: str) -> None:
        run_id = self._run.get("run_id")
        if not run_id:
            return
        operation = {
            "pause": "operations.runs.pause",
            "cancel": "operations.runs.cancel",
            "resume": "operations.runs.resume",
        }[control]
        if self._run_runner.busy:
            self._pending_control = control
            return
        if control == "resume":
            self._timer.start()
        self._run_call(operation, {"run_id": run_id})

    def _run_call(self, operation: str, arguments: dict[str, Any]) -> None:
        service = self._saved_service
        factory = self._factory

        def work(_progress: Progress) -> tuple[ToolService, dict[str, Any]]:
            active = service or factory()
            if operation == "operations.runs.resume" and not isinstance(active, ToolServerService):
                active.operation_runs.background = True
            return active, active.invoke(operation, arguments)

        self._run_runner.start(operation, work)

    @Slot(str, object)
    def _run_finished(self, _phase: str, outcome: object) -> None:
        self._saved_service, document = cast("tuple[ToolService, _Document]", outcome)
        if document.get("run_id") == self._run.get("run_id"):
            self._show_run(document)
        if (control := self._pending_control) is not None:
            self._pending_control = None
            self._control(control)

    @Slot(str, str)
    def _run_failed(self, _phase: str, message: str) -> None:
        self.run_text.setText(space_words(message))
        if (control := self._pending_control) is not None:
            self._pending_control = None
            self._control(control)

    def _show_run(self, document: _Document) -> None:
        self._run = document
        status = str(document.get("status") or "")
        progress = document.get("progress") or {}
        done, total = int(progress.get("done") or 0), int(progress.get("total") or 0)
        percent = 100.0 if status == "completed" else float(progress.get("percent") or 0.0)
        self.run_box.setVisible(True)
        self.run_text.setVisible(True)
        self.progress.setValue(round(percent))
        verb = "Previewing" if self._run_kind == "preview" else "Writing"
        counted = f"{done:,} of {plural(total, 'track')}" if total else "Starting"
        if status in _ACTIVE:
            if not self._timer.isActive():
                self._timer.start()
            control = document.get("control")
            if control == "pause":
                text = f"Pausing after this chunk · {counted}"
            elif control == "cancel":
                text = f"Cancelling after this chunk · {counted}"
            else:
                # 0.8.61: "X of Y tracks done · N%" and the time left ("Estimating…" at first).
                eta = progress.get("eta_seconds")
                line = run_line(done, total, unit="tracks", eta_seconds=eta) if total else ""
                text = f"{verb} · {line}" if line else f"{verb} · Starting"
            self.run_text.setText(text)
        else:
            self._timer.stop()
            if status == "paused":
                self.run_text.setText(f"Paused · {counted}. Continue goes on from the next chunk.")
            elif status == "cancelled":
                note = (
                    " Nothing more was written; the chunks already written stay written, with "
                    "their Undo."
                    if self._run_kind == "apply"
                    else " The next preview starts from the beginning."
                )
                self.run_text.setText(f"Cancelled · {counted}.{note}")
            elif status == "completed":
                result = cast(_Document, document.get("result") or {})
                if self._run_kind == "preview":
                    self._preview_done(result)
                else:
                    self._apply_done(result)
            else:
                error = cast(_Document, document.get("error") or {})
                self.run_text.setText(
                    space_words(
                        str(error.get("message") or f"The tag edit ended: {status or 'unknown'}.")
                    )
                )
        self._refresh_controls()

    def _preview_done(self, result: _Document) -> None:
        writes = int(result.get("write_count") or 0)
        name_mode = self.names_button.isChecked()
        if self._large:
            left_out = int(result.get("left_out_count") or 0)
            unchanged = int(result.get("unchanged_count") or 0)
            selected = int(result.get("selection_count", self._count))
            self.run_text.setText(f"Preview finished for {plural(selected, 'track')}.")
        else:
            left_out = len(result.get("unmatched", ())) + len(result.get("refusals", ()))
            unchanged = len(result.get("unchanged", ()))
        self._batch = result
        ready = result.get("status") == "ready"
        if ready and self._large and not name_mode and not self._actions:
            fields = {a["field"] for a in self.form.tag_actions() if a["value"] is None}
            if fields:
                self._count_removals(fields, result)
            else:
                self._apply_reviewed()
                self._batch = {}
            return
        if not ready and not (name_mode and (not self._large or result.get("preview_id"))):
            reasons = [
                f"{Path(str(row['path'])).name}: {row['reason']}"
                for row in result.get("left_out", [])[:5]
            ]
            self.status.setText(
                "\n".join(reasons) or "The selected tracks already have these values."
            )
            return
        tracks = "track" if writes == 1 else "tracks"
        self.preview_summary.setText(
            f"{writes:,} {tracks} with changes · {left_out:,} left out · {unchanged:,} unchanged."
        )
        self.preview_box.setVisible(True)
        if name_mode:
            self.name_patterns.matches.hide()
        if ready:
            note = result.get("navidrome_wait_note")
            self.status.setText(
                (f"{note} " if note else "")
                + "Review the planned changes, then choose Apply changes."
            )
        elif left_out:
            self.status.setText("Open Left out to see why these tracks could not be edited.")
        else:
            self.status.setText("There are no tag changes to apply.")
        kind = "left_out" if left_out and not ready else "unchanged" if not ready else "changes"
        self.page_kind.blockSignals(True)
        self.page_kind.setCurrentIndex(self.page_kind.findData(kind))
        self.page_kind.blockSignals(False)
        self._load_page(0)
        self._refresh_controls()

    def _count_removals(self, fields: set[str], preview: _Document) -> None:
        """The sample is not a removal count. Read the same immutable preview page by page."""
        saved = self._saved_service
        factory = self._factory
        total = int(preview["write_count"])
        confirmation = preview["confirmation_id"]
        self._started = time.monotonic()
        self.status.setText(msg.LIBRARY_EDIT_COUNT())

        def count(progress: Progress) -> _Document:
            service = saved or factory()
            counts = dict.fromkeys(fields, 0)
            for start in range(0, total, MAX_PAGE):
                page = service.invoke(
                    TAG_BATCH_ITEMS,
                    {
                        "confirmation_id": confirmation,
                        "kind": "changes",
                        "offset": start,
                        "limit": MAX_PAGE,
                    },
                )
                items = page["items"]
                if (
                    page.get("confirmation_id") != confirmation
                    or page.get("total") != total
                    or page.get("offset") != start
                    or len(items) != min(total - start, MAX_PAGE)
                ):
                    raise ValueError(msg.LIBRARY_EDIT_SELECTION())
                for item in items:
                    for change in item["changes"]:
                        key = change["field"]
                        if key in counts and change["before"] and not change["after"]:
                            counts[key] += 1
                progress(start + len(items), total, Path(items[-1]["path"]).name)
            return counts

        self._runner.start("count", count)

    def _load_page(self, offset: int) -> None:
        kind = str(self.page_kind.currentData())
        self._switch_page_layout(kind, self.names_button.isChecked())
        offset = max(0, offset)
        if not self._large and self._batch:
            if kind == "left_out":
                items = [*self._batch.get("unmatched", ()), *self._batch.get("refusals", ())]
            else:
                items = self._batch.get("items" if kind == "changes" else "unchanged", ())
            self.show_page(
                {
                    "kind": kind,
                    "offset": offset,
                    "total": len(items),
                    "items": items[offset : offset + self._page_size],
                }
            )
            return
        confirmation = run_capacity.token(self._batch) or self._batch.get("preview_id")
        if not confirmation:
            return
        arguments = {
            "confirmation_id": confirmation,
            "kind": kind,
            "offset": offset,
            "limit": self._page_size,
        }
        self._invoke("page", TAG_BATCH_ITEMS, arguments)

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._page_layout is not None:
            self._page_layout.set_page_size(size)
        self._load_page(0)

    def show_page(self, document: _Document) -> None:
        """Render one preview page (bounded rows; never the whole selection)."""

        self._page = document
        offset, total = int(document.get("offset") or 0), int(document.get("total") or 0)
        if offset and offset >= total:
            self._load_page(max(0, (total - 1) // self._page_size) * self._page_size)
            return
        kind = str(document.get("kind") or "changes")
        items = document.get("items") or []
        name_mode = self.names_button.isChecked()
        rows: list[tuple[str, ...]]
        if kind == "changes":
            rows = [
                (
                    Path(str(item["path"])).name,
                    tag_field_label(str(change["field"])),
                    _preview_value(list(change["before"])) or "",
                    _preview_value(list(change["after"])) or "",
                    *((_name_source_text(item, change["field"]),) if name_mode else ()),
                )
                for item in items
                for change in item.get("changes", ())
            ]
        elif kind == "left_out":
            rows = [(Path(str(item["path"])).name, str(item.get("reason") or "")) for item in items]
        elif name_mode:
            rows = [
                (
                    Path(item["path"]).name,
                    tag_field_label(field),
                    value,
                    _name_source_text(item, field),
                )
                for item in items
                for field, value in item.get("values", {}).items()
            ]
        else:
            rows = [(Path(str(item["path"])).name, str(item["path"])) for item in items]
        self._set_page_rows(rows, kind, name_mode)
        if len(items) == 1:
            description = f"Track {offset + 1:,} of {total:,}"
        elif items:
            description = f"Tracks {offset + 1:,} to {offset + len(items):,} of {total:,}"
        else:
            description = f"None of {total:,}"
        self.page_label.setText(description)
        self._refresh_controls()

    def _switch_page_layout(self, kind: str, name_mode: bool) -> tuple[str, tuple[str, ...]]:
        list_id, headers = _preview_schema(kind, name_mode)
        if self._page_layout_id == list_id:
            return list_id, headers
        if self._page_layout is not None:
            self._page_layout.release()
            self._page_layout = None
        self._page_layout_id = list_id
        self._page_size = PAGE_SIZE
        factory = self._session_factory
        if factory is not None:
            saved = layout_store(factory).list_layout(factory, list_id, headers)
            if saved is not None and saved.page_size is not None:
                self._page_size = saved.page_size
        return list_id, headers

    def _set_page_rows(self, rows: list[tuple[str, ...]], kind: str, name_mode: bool) -> None:
        list_id, headers = self._switch_page_layout(kind, name_mode)
        self.page_rows.replace(headers, rows)
        header = self.page_table.horizontalHeader()
        widths = {"changes": {1: 100, 2: 64, 3: 96}, "left_out": {0: 175}} if name_mode else {}
        fixed = widths.get(kind, {})
        if self._session_factory is not None:
            if self._page_layout is None:
                for logical in range(header.count()):
                    header.moveSection(header.visualIndex(logical), logical)
                self._page_layout = PersistentTableBehavior(
                    self.page_table,
                    self._session_factory,
                    table_id=list_id,
                    default_widths=tuple(fixed.get(column, 140) for column in range(len(headers))),
                    fit=TableFit(
                        elastic={
                            column: 1.0 for column in range(len(headers)) if column not in fixed
                        }
                    ),
                    default_sort_column=-1,
                    remember_order=True,
                    default_page_size=self._page_size,
                )
                if self._page_layout.fitter is not None:
                    self._page_layout.fitter.apply()
        else:
            header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            for column, width in fixed.items():
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
                header.resizeSection(column, width)

    def _confirm_preview(self, result: _Document, spec: WriteConfirmationSpec) -> bool:
        try:
            scope = self._choice.review(self, result)
        except ValueError as exc:
            self.status.setText(str(exc))
            self._forget_batch()
            self._refresh_controls()
            return False
        if scope is None:
            self.status.setText("Cancelled. No tags were changed.")
            return False
        if scope is not self._choice:
            self._start_preview(scope)
            return False
        if not self.names_button.isChecked():
            notes = [msg.LIBRARY_EDIT_KEEP()]
            for action in self.form.tag_actions():
                if action["value"] is not None:
                    continue
                key = action["field"]
                count = (
                    result["removals"][key]
                    if self._large and "removals" in result
                    else sum(
                        1
                        for row in result.get("items", ())
                        for change in row.get("changes", ())
                        if change["field"] == key and change["before"] and not change["after"]
                    )
                )
                if count:
                    label = LABELS[key]()
                    notes.append(
                        msg.LIBRARY_EDIT_REMOVE_ONE(field=label)
                        if count == 1
                        else msg.LIBRARY_EDIT_REMOVE_MANY(field=label, n=count)
                    )
            spec = replace(spec, summary=" ".join([spec.summary, *notes]))
        confirmed = self._confirm(self, scope.confirmation(result, spec))
        if not confirmed:
            self.status.setText(msg.LIBRARY_EDIT_CANCELLED())
        return confirmed

    @Slot()
    def _apply_reviewed(self) -> None:
        batch = self._batch
        if not run_capacity.token(batch) or self._runner.busy or self._run_active():
            return
        if not self._large:
            self._confirm_small(batch)
            return
        sample = batch.get("items") or []
        paths = tuple(Path(str(item["path"])) for item in sample)
        if (problem := self._write_blocker(paths)) is not None:
            self.status.setText(problem)
            return
        if not self._confirm_preview(
            batch, run_capacity.recovery_question(_large_confirmation(batch), batch)
        ):
            return
        if (problem := self._write_blocker(paths)) is not None:
            self.status.setText(problem)
            return
        arguments = {"confirmation_id": str(run_capacity.token(batch)), **self._choice.arguments()}
        self._run_kind = "apply"
        self.status.setText("Writing the confirmed tag edit in chunks.")
        self._start_run("run", TAG_BATCH_APPLY, lambda: arguments)

    def _apply_done(self, result: _Document) -> None:
        written = int(result.get("written") or 0)
        left_out = int(result.get("left_out_count") or 0)
        chunks = int(result.get("chunks_written") or 0)
        self.run_text.setText(f"Updated {plural(written, 'track')} in {plural(chunks, 'chunk')}.")
        self.status.setText(
            f"Updated {plural(written, 'track')}"
            + (f", {left_out:,} left out (see Activity)" if left_out else "")
            + ". One Undo in Activity restores the whole edit."
        )
        self._batch = {}
        self.preview_box.setVisible(False)
        self.name_patterns.matches.setVisible(self.names_button.isChecked())
        if written:
            self.changed.emit(())
            if self._completed:
                self._completed(result)
                self._name_reader.replace_when_idle(self.accept)

    def _forget_batch(self) -> None:
        if self._run_active() or self._run_paused():
            return
        self._batch = {}
        self._page = {}
        self.preview_box.setVisible(False)
        self.name_patterns.matches.setVisible(self.names_button.isChecked())

    # -- results -------------------------------------------------------------------------------

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        if phase == "count":
            self._batch["removals"] = outcome
            self._apply_reviewed()
            self._batch = {}
            self._refresh_controls()
            return
        if phase == "read":
            common = cast(Common, outcome)
            self.form.load(common)
            self.status.clear()
            if self._suggestion is not None:
                field, before, value = self._suggestion
                if common.get(field, ()) == before:
                    self.form.inputs[field].setText(value)
                else:
                    self.status.setText(words.LIBRARY_TRACK_SELECTION_CHANGED())
                self.form.inputs[field].setFocus()
            else:
                self.form.inputs["title"].setFocus()
            self._refresh_controls()
            return
        self._saved_service, result = cast("tuple[ToolService, dict[str, Any]]", outcome)
        if phase == "inspect":
            self.reference_data.setPlainText(_reference_text(result))
            return
        if phase == "run":
            self._show_run(result)
            return
        if phase == "page":
            self.show_page(result)
            return
        if phase == "names":
            self._preview_done(result)
            return
        if phase == "apply":
            self.status.setText(
                f"Updated {plural(int(result['written']), 'track')}. Undo is in Activity."
            )
            self.changed.emit(self._apply_paths)
            if self._completed:
                self._completed(result)
            self._name_reader.replace_when_idle(self.accept)
            return
        if result.get("status") != "ready":
            refusals = result.get("refusals") or []
            self.status.setText(
                "\n".join(f"{Path(row['path']).name}: {row['reason']}" for row in refusals)
                or "The selected tracks already have these values."
            )
            return
        self._confirm_small(result)

    def _confirm_small(self, result: _Document) -> None:
        paths = tuple(Path(item["path"]) for item in result["items"])
        self.status.setText(f"Changes ready for {len(paths):,} selected tracks.")
        if (problem := self._write_blocker(paths)) is not None:
            self.status.setText(problem)
            return
        if self._confirm_preview(result, _confirmation(result)):
            if (problem := self._write_blocker(paths)) is not None:
                self.status.setText(problem)
                return
            self._apply_paths = paths
            self.status.setText("Applying the reviewed tag changes.")
            self._invoke(
                "apply",
                TAG_APPLY,
                {"confirmation_id": result["confirmation_id"], **self._choice.arguments()},
            )

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if self._open_recovery and (refusal := recovery_refusal(message)):
            self._limit_control, summary = refusal
            self.status.setText(msg.RECOVERY_FULL() + " " + summary)
            self.status.setToolTip(message)
            self.limit_link.setObjectName("open_" + self._limit_control)
            self.limit_link.show()
            self.usage_link.show()
        elif phase == "read":
            self._block(message, msg.LIBRARY_EDIT_SCAN(), self._rescan or self.reject)
        elif phase == "count":
            self._forget_batch()
            self._refresh_controls()
            self.status.setText(message)
        elif phase == "inspect":
            self.reference_data.setPlainText(message)
        else:
            self.status.setText(message)

    def reject(self) -> None:
        if self._runner.phase == "read":
            self._cancel_read.set()
            self._runner.leave_read()
        if self._runner.busy:
            self.status.setText(waits_for("the current tag edit request"))
            return
        if self._run_active():
            self.status.setText("Pause or cancel the tag edit before closing.")
            return
        draft = self.form.dirty() or (
            self.isModal()
            and (self._actions or self.argument.toPlainText() or self.replacement.toPlainText())
        )
        if (
            not self._run_paused()
            and draft
            and show_notice(
                "question",
                self,
                msg.LIBRARY_EDIT_QUESTION(),
                msg.LIBRARY_EDIT_DISCARD(),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        self._timer.stop()
        self._name_timer.stop()
        self._name_reader.replace_when_idle(super().reject)


def _track_references(tracks: Sequence[tuple[int, Path]]) -> list[dict[str, Any]]:
    return [{"inventory_id": inventory_id, "path": str(path)} for inventory_id, path in tracks]


def _name_source_text(item: _Document, field: str) -> str:
    source = item.get("sources", {}).get(field)
    if not source:
        return ""
    kind = "Folder" if source["kind"] == "folder" else "File"
    return f"{kind} · {source['name']}"


def _reference_text(document: dict[str, Any]) -> str:
    lines: list[str] = []
    for item in document["items"]:
        lines.append(Path(item["path"]).name)
        for label, field in (
            ("MusicBrainz identity", "musicbrainz"),
            ("ReplayGain / R128", "loudness"),
        ):
            values = item[field]
            text = "; ".join(
                f"{tag_field_label(name)}: {', '.join(entries)}" for name, entries in values.items()
            )
            lines.append(f"  {label}: {text or 'Empty'}")
        for name, values in item.get("custom_fields", {}).items():
            lines.append(f"  {name}: {', '.join(values)}")
        lines.append(f"  Embedded pictures: {item['artwork_count']}")
        frames = [
            f"rating {frame['rating']}, plays {frame['play_count']}"
            for frame in item["ratings_and_plays"]
        ]
        lines.append(f"  Ratings and plays: {'; '.join(frames) or 'Empty'}")
        lines.append("")
    for refusal in document["refusals"]:
        lines.append(f"{Path(refusal['path']).name}: {refusal['reason']}")
    return "\n".join(lines)


def editable_tag_labels(custom_fields: Sequence[str]) -> dict[str, str]:
    fields = TAG_FIELDS | {CUSTOM_PREFIX + name for name in custom_fields}
    return {
        field: tag_field_label(field)
        for field in sorted(fields, key=lambda field: (tag_field_label(field).casefold(), field))
    }


def tag_field_label(field: str) -> str:
    if (name := custom_tag_name(field)) is not None:
        return name
    return "BPM" if field == "bpm" else field.replace("_", " ").capitalize()


def _preview_value(values: list[str]) -> str | None:
    if len(values) > 1:
        return json.dumps(values, ensure_ascii=False)
    return values[0] if values else None


def _confirmation(result: dict[str, Any]) -> WriteConfirmationSpec:
    items = result["items"]
    count = len(items)
    return WriteConfirmationSpec(
        title=f"Apply tag changes to {count:,} {'track' if count == 1 else 'tracks'}",
        summary="Each file gets a verified backup before any tag is replaced.",
        rows=tuple(
            ChangeRow(
                Path(item["path"]).name,
                tag_field_label(change["field"]),
                _preview_value(change["before"]),
                _preview_value(change["after"]),
                item["path"],
            )
            for item in items
            for change in item["changes"]
        ),
        steps=("Verify the reviewed source bytes.", "Back up, stage and verify each tag edit."),
        reversibility="Undo this entire tag edit in Activity.",
    )


def _large_confirmation(batch: _Document) -> WriteConfirmationSpec:
    """One confirmation for the whole large edit: its counts and a bounded sample of rows."""

    count = int(batch.get("write_count") or 0)
    chunks = int(batch.get("chunk_count") or 0)
    left_out = int(batch.get("left_out_count") or 0)
    sample = batch.get("items") or []
    rows = tuple(
        ChangeRow(
            Path(str(item["path"])).name,
            tag_field_label(str(change["field"])),
            _preview_value(list(change["before"])),
            _preview_value(list(change["after"])),
            str(item["path"]),
        )
        for item in sample
        for change in item.get("changes", ())
    )
    return WriteConfirmationSpec(
        title=f"Apply tag changes to {count:,} {'track' if count == 1 else 'tracks'}",
        summary=(
            f"Writes reviewed tags in {plural(chunks, 'chunk')} of up to {MAX_TAG_BATCH} tracks. "
            f"This list shows the first {plural(len(sample), 'track')}. The preview covers every "
            "change. Each chunk is checked again and backed up before it is written."
        ),
        rows=rows,
        steps=(
            "Verify each chunk's reviewed source bytes.",
            "Back up, stage and verify each tag edit; Pause, Continue and Cancel work "
            "between chunks.",
        ),
        problems=(f"{plural(left_out, 'track')} left out. See Left out in the preview.",)
        if left_out
        else (),
        reversibility="One Undo in Activity restores the whole edit.",
    )
