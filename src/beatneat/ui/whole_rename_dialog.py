"""A bounded window onto one server or local Rename preview and its one-use decision."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from beatneat.application.job_progress import ScopeProgress
from beatneat.ui import review_messages as words
from beatneat.ui import run_capacity
from beatneat.ui.action_availability import ask_at_click
from beatneat.ui.home_decisions import duration_text
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.operation_run_job import OperationCall, OperationRunJob
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.window_text import format_bytes
from beatneat.ui.wrapping_check_box import WrappingCheckBox

if TYPE_CHECKING:
    from beatneat.db.operation_run_repository import RunCard
    from beatneat.ui.main_window import MainWindow

_KINDS = {
    "move": words.WHOLE_MOVE,
    "unchanged": words.WHOLE_UNCHANGED,
    "held": words.WHOLE_HELD,
    "unavailable": words.WHOLE_UNAVAILABLE,
}
_FILTERS = {
    "all": words.WHOLE_ALL,
    **_KINDS,
    "playlists": words.WHOLE_PLAYLISTS,
    "warnings": words.WHOLE_WARNINGS,
}
_PAGE = 100
_ITEMS = "library.rename.batch.items"


def _label() -> QLabel:
    label = QLabel()
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse
        | Qt.TextInteractionFlag.TextSelectableByKeyboard
    )
    return label


def _button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.setMinimumHeight(28)
    button.setAccessibleName(text)
    return button


def _counts(plan: dict[str, Any], kind: str) -> tuple[str, str]:
    return (words.WHOLE_SONGS(n=plan["songs"][kind]), words.WHOLE_ALBUMS(n=plan["albums"][kind]))


def _seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if isfinite(value) and value >= 0 else None


class _ReadProgress(ScopeProgress):
    """Show the writer's byte-based estimate on Home and in both job controls.

    A few short albums at the start tell us little about the next album's size.
    Do not substitute the desktop's estimate based on the number of albums.
    """

    def __init__(self, execution: OperationRunJob) -> None:
        super().__init__()
        self._execution = execution

    def eta_seconds(self) -> float | None:
        run = self._execution.run
        if self.paused or run.get("status") != "running":
            return None
        return _seconds((run.get("progress") or {}).get("eta_seconds"))


class WholeRenameDialog(QDialog):
    """Closing hides this dialog. Home can follow and control both operations independently."""

    changed = Signal()

    def __init__(self, window: MainWindow, *, blocker: Callable[[], str]) -> None:
        super().__init__(window)
        self.setObjectName("wholeRenameDialog")
        self.setWindowTitle(words.WHOLE_RUN())
        self.resize(980, 680)
        self._blocker = blocker
        self._selected_paths: tuple[Path, ...] | None = None
        self._plan: dict[str, Any] = {}
        self._offset = self._total = 0
        self._ready = self._submitted = False
        self.unseen = False
        self._message = ""
        factory = window._create_ui_automation_service
        server = window.writer_lease_controller.connect_tool_server
        self.preview = OperationRunJob(
            self,
            factory,
            "library.rename.batch.preview",
            key="whole_rename_preview",
            label=words.WHOLE_PREVIEW(),
            unit="steps",
            server_factory=server,
        )
        self.execute = OperationRunJob(
            self,
            factory,
            "library.rename.batch.execute",
            key="whole_rename_execute",
            label=words.WHOLE_RUN(),
            unit="albums",
            server_factory=server,
        )
        self.execute.job.progress = _ReadProgress(self.execute)
        self.execute.job.controls = replace(self.execute.job.controls, writes_files=True)
        self.pages = OperationCall(self, factory, server_factory=server)
        self.pages.succeeded.connect(self._show_page)
        self.pages.failed.connect(self._failed)
        self.preview.finished.connect(self._previewed)
        self.execute.finished.connect(self._executed)
        layout = QVBoxLayout(self)
        self.status = _label()
        layout.addWidget(self.status)
        self.controls = JobControlBar(
            "wholeRename", lambda: [self.preview.job, self.execute.job], parent=self
        )
        layout.addWidget(self.controls)
        for run in (self.preview, self.execute):
            window.register_tool_job(run.job, self.controls)
            run.changed.connect(self._progress)
        self.scope = QPlainTextEdit()
        self.scope.setAccessibleName(words.WHOLE_SCOPE())
        self.scope.setReadOnly(True)
        self.scope.setMaximumHeight(self.fontMetrics().height() * 4 + 16)
        layout.addWidget(self.scope)
        self.counts = _label()
        layout.addWidget(self.counts)
        navigation = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.setAccessibleName(words.WHOLE_SHOW())
        for kind, label in _FILTERS.items():
            self.filter.addItem(label(), kind)
        self.filter.currentIndexChanged.connect(lambda: self._load(0))
        self.previous = _button(words.LIBRARY_PAGE_BACK())
        self.next_page = _button(words.LIBRARY_PAGE_NEXT())
        self.previous.clicked.connect(lambda: self._load(max(0, self._offset - _PAGE)))
        self.next_page.clicked.connect(lambda: self._load(self._offset + _PAGE))
        self.position = _label()
        navigation.addWidget(self.filter)
        navigation.addWidget(self.position, 1)
        navigation.addWidget(self.previous)
        navigation.addWidget(self.next_page)
        layout.addLayout(navigation)
        self.rows = QTreeWidget()
        self.rows.setObjectName("wholeRenameRows")
        self.rows.setAccessibleName(words.WHOLE_SHOW())
        self.rows.setAlternatingRowColors(True)
        self.rows.setHeaderLabels(
            [
                words.LIBRARY_ALBUM(),
                words.WHOLE_STATUS(),
                words.WHOLE_OLD(),
                words.WHOLE_NEW(),
                words.WHOLE_REASON(),
            ]
        )
        header = self.rows.header()
        explain_cut_titles(header)
        header.setMinimumSectionSize(70)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for index, width in enumerate((165, 120, 230, 230, 180)):
            self.rows.setColumnWidth(index, width)
        self.rows.currentItemChanged.connect(self._selection)
        layout.addWidget(self.rows, 1)
        self.details = QPlainTextEdit()
        self.details.setAccessibleName(words.WHOLE_REASON())
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(self.fontMetrics().height() * 4 + 16)
        layout.addWidget(self.details)
        self.question = _label()
        self.question.setProperty("typeStyle", "title")
        layout.addWidget(self.question)
        self.copies = WrappingCheckBox(words.WHOLE_COPY())
        self.copies.setObjectName("wholeRenameCopies")
        self.copies.setAccessibleName(words.WHOLE_COPY())
        self.copies.toggled.connect(self._choice)
        layout.addWidget(self.copies)
        self.storage = _label()
        layout.addWidget(self.storage)
        actions = QHBoxLayout()
        self.again = _button(words.WHOLE_AGAIN())
        self.again.clicked.connect(self.begin)
        self.confirm = _button(words.LIBRARY_RENAME())
        self.confirm.setObjectName("wholeRenameConfirm")
        self.confirm.clicked.connect(self._start)
        close = _button(words.CLOSE())
        close.clicked.connect(self.reject)
        actions.addWidget(self.again)
        actions.addStretch()
        actions.addWidget(close)
        actions.addWidget(self.confirm)
        layout.addLayout(actions)
        self._refresh()

    @property
    def following(self) -> bool:
        return any(run.active or run.can_continue for run in (self.preview, self.execute))

    def shutdown(self) -> None:
        self.preview.shutdown()
        self.execute.shutdown()
        self.pages.shutdown()

    def _reset(self) -> None:
        self._plan = {}
        self._submitted = self._ready = False
        self._message = ""
        self.copies.setChecked(False)
        self.filter.setCurrentIndex(0)
        self.rows.clear()
        for field in (
            self.scope,
            self.counts,
            self.position,
            self.details,
            self.question,
            self.storage,
        ):
            field.clear()
        self._refresh()

    def continue_saved(self, card: RunCard) -> bool:
        """A fresh window follows the existing run with no new arguments or authority."""
        if self.following or self.pages.busy:
            return False
        self._reset()
        self._submitted = card.operation == self.execute.operation
        run = self.execute if self._submitted else self.preview
        return run.continue_run(card.run_id)

    def begin_selection(self, selected: tuple[Path, ...] | None) -> None:
        if self.following or self.pages.busy:
            self.status.setText(words.WHOLE_WAIT())
            return
        self._selected_paths = selected
        self.begin()

    @Slot()
    def begin(self) -> None:
        if self.following or self.pages.busy:
            self.status.setText(words.WHOLE_WAIT())
            return
        self._reset()
        if reason := ask_at_click(self._blocker()):
            self.status.setText(reason)
        else:
            self.status.setText(words.WHOLE_CHECK())
            if self._selected_paths is None:
                self.preview.start()
            else:
                self.copies.setChecked(True)
                self.preview.start({"selected_paths": list(map(str, self._selected_paths))})
        self._refresh()

    @Slot()
    def _progress(self) -> None:
        run = self.execute if self._submitted else self.preview
        if run.error or run.active or run.can_continue:
            self.status.setText(run.line())
        self.controls.refresh()
        self._refresh()

    @Slot(object)
    def _previewed(self, run: dict[str, Any]) -> None:
        if run.get("status") != "completed":
            if run.get("status") == "cancelled":
                self.status.setText(words.WHOLE_STOPPED())
            return
        plan = run.get("result") or {}
        try:
            counts = [
                f"{label()} · {' / '.join(_counts(plan, kind))}" for kind, label in _KINDS.items()
            ]
            counts.append(f"{words.WHOLE_PLAYLISTS()} · {plan['playlist_count']:,}")
            scope = "\n".join([plan["naming_template"], *plan["roots"]])
            if not plan["preview_id"]:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            self.status.setText(words.WHOLE_INVALID())
            return
        self.scope.setPlainText(scope)
        self.unseen = not self.isVisible()
        self.counts.setText("     ".join(counts))
        self._plan = plan
        self._message = words.WHOLE_TIP()
        self._choice()
        self._load(0)

    def _approval(self) -> str | None:
        copies = self.copies.isChecked()
        key = "copy_confirmation_id" if copies else "confirmation_id"
        forecast = self._plan.get("copy_recovery" if copies else "recovery") or {}
        token = self._plan.get("raise_" + key if forecast.get("raise_limits") else key)
        if (
            forecast.get("allowed") is True
            and isinstance(token, str)
            and token
            and self._plan["songs"]["move"]
        ):
            return token
        return None

    @Slot()
    def _choice(self) -> None:
        if not self._plan:
            return
        copies = self.copies.isChecked()
        songs, albums = _counts(self._plan, "move")
        self.question.setText(
            words.WHOLE_ASK(songs=songs, albums=albums)
            if self._plan["songs"]["move"]
            else words.WHOLE_EMPTY()
        )
        forecast = self._plan.get("copy_recovery" if copies else "recovery") or {}
        notes = [words.WHOLE_BACK()]
        if copies:
            notes = [words.WHOLE_KEEP() if self._approval() else words.WHOLE_NO_ROOM()]
        if not copies and self._plan.get("copy_albums"):
            notes.append(words.WHOLE_FALLBACK(n=self._plan["copy_albums"]))
        if "files" in forecast and "bytes" in forecast:
            notes.append(
                words.WHOLE_FILES(files=forecast["files"], size=format_bytes(forecast["bytes"]))
            )
        from beatneat.ui import messages_review

        if room := forecast.get("raise_limits"):
            notes.append(run_capacity.backup_words(room))
            self.confirm.setText(messages_review.RUN_RAISE())
        else:
            notes.append(str(forecast.get("headline") or ""))
            self.confirm.setText(words.LIBRARY_RENAME())
        if reopened := self._plan.get("approvals_reopened", 0):
            notes.append(words.WHOLE_REOPEN(n=reopened))
        if warning := self._plan.get("media_server_warning"):
            notes.append(str(warning))
        size = self._plan.get("read_bytes")
        if type(size) is int and size > 0:
            notes.append(words.WHOLE_READ(size=format_bytes(size)))
            if seconds := _seconds(self._plan.get("estimate_seconds")):
                notes.append(words.WHOLE_ESTIMATE(duration=duration_text(seconds)))
            if copies or self._plan.get("copy_albums"):
                notes.append(words.WHOLE_EXTRA())
        self.storage.setText("  ".join(notes))
        self.confirm.setAccessibleDescription(self.question.text() + " " + self.storage.text())
        self._refresh()

    def _refresh(self) -> None:
        available = not self.following and not self.pages.busy
        self.again.setEnabled(available)
        self.filter.setEnabled(available and bool(self._plan))
        self.previous.setEnabled(available and self._ready and self._offset > 0)
        self.next_page.setEnabled(available and self._ready and self._offset + _PAGE < self._total)
        self.copies.setEnabled(
            self._selected_paths is None and available and bool(self._plan) and not self._submitted
        )
        self.confirm.setEnabled(
            available and self._ready and not self._submitted and bool(self._approval())
        )

    def _load(self, offset: int) -> None:
        if not self._plan:
            return
        if self.pages.busy:
            self.status.setText(words.WHOLE_WAIT())
            return
        self._ready = False
        self._offset = offset
        self.rows.clear()
        self.details.clear()
        self.position.clear()
        self.pages.call(
            _ITEMS,
            {
                "preview_id": self._plan["preview_id"],
                "kind": self.filter.currentData(),
                "offset": offset,
                "limit": _PAGE,
            },
        )
        self._refresh()

    @Slot(str, str)
    def _failed(self, _phase: str, message: str) -> None:
        self._ready = False
        self.status.setText(message)
        self._refresh()

    @Slot(str, object)
    def _show_page(self, _phase: str, page: dict[str, Any]) -> None:
        items = page.get("items")
        total = page.get("total")
        if (
            not isinstance(items, list)
            or type(total) is not int
            or len(items) != min(_PAGE, total - self._offset)
            or any(not isinstance(row, dict) for row in items)
        ):
            self._failed(_phase, words.WHOLE_INVALID())
            return
        self._total = total
        self.status.setText(self._message)
        self.position.setText(
            words.WHOLE_ROWS(
                start=self._offset + int(bool(items)), end=self._offset + len(items), total=total
            )
        )
        parent: QTreeWidgetItem | None = None
        group: object = None
        first: QTreeWidgetItem | None = None
        for row in items:
            album = str(row.get("album") or "")
            key = row.get("album_key", album)
            status = row.get("status", "")
            label = _FILTERS.get(status)
            reason = " · ".join(
                words.WHOLE_OVERSIZED_ALBUM()
                if row[k] == words.WHOLE_OVERSIZED_ALBUM.text
                else str(row[k])
                for k in ("reason", "copy_reason")
                if row.get(k)
            )
            if parent is None or group != key:
                group = key
                parent = QTreeWidgetItem(self.rows, [album])
                parent.setExpanded(True)
            child = QTreeWidgetItem(
                parent,
                [
                    "",
                    label() if label else status,
                    row.get("source") or "",
                    row.get("target") or "",
                    reason,
                ],
            )
            if first is None:
                first = child
        if first is not None:
            self.rows.setCurrentItem(first)
        self._ready = True
        self._refresh()

    @Slot()
    def _selection(self) -> None:
        row = self.rows.currentItem()
        lines: list[str] = []
        if row:
            lines.extend(row.text(i) for i in range(5) if row.text(i))
        self.details.setPlainText("\n".join(lines))

    @Slot()
    def _start(self) -> None:
        token = self._approval()
        if not self.confirm.isEnabled() or self._submitted or not token:
            return
        if reason := ask_at_click(self._blocker()):
            self.status.setText(reason)
            return
        self._submitted = True
        self._refresh()
        self.execute.start({"confirmation_id": token, "keep_copies": self.copies.isChecked()})

    @Slot(object)
    def _executed(self, run: dict[str, Any]) -> None:
        self.changed.emit()
        if run.get("status") in {"completed", "cancelled"}:
            result = run.get("result") or {}
            self._message = str(result.get("message") or words.WHOLE_STOPPED())
            self.unseen = not self.isVisible()
            self.status.setText(self._message)
            if not self._plan and result.get("preview_id"):
                self._plan = {"preview_id": result["preview_id"]}
            self.question.clear()
            self._load(0)
