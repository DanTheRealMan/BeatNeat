"""The Unreadable files list (0.8.x, unreleased; part Y).

Library health's Show files opens it. It lists every file whose audio BeatNeat cannot read
(``library.unreadable.list``): why (copy-protected, all zeros, not audio, mostly unreadable,
damaged frames), its readable copy, whether a backup decodes better and its state. All reads and
writes run off the GUI thread (a ``TaskRunner``):

* **Check backups** lists again with the backup check (the copies in the mirror folders are
  decoded and compared, as Replace from backup does);
* **Remove…** (the red-outline remove button) previews the recoverable removal of the selected
  files, or of every file with a readable copy when none is selected
  (``library.unreadable.recycle.preview``), asks once (the structured confirmation, kind
  "remove") and removes them (``.execute``): the Recycle Bin or managed recovery, each file's
  Plex user data and playlist entries carried to its readable copy;
* **Replace from backup…** previews and runs ``audio.replace_from_backup`` for the selected
  files whose backup decodes better (the lossless repair's confirmation). Both steps count their
  files and have Cancel, which ends the step after the current file; the replacement's asks
  first. Through the automation server each step is a run (0.9.9).

0.8.62: the removal is a job of the window (``ui/dialog_write_job``, key
``unreadable_removal``) with the shared Pause, Continue and Cancel and "X of Y files done · N%":

* **Pause** ends it after the current file; the files left are kept on disk, so it stays paused
  when this list or BeatNeat closes, and the activity strip and Home show it;
* **Continue** opens this list, previews the files left again and asks for the confirmation
  again (declining keeps it paused);
* **Cancel** (it asks first) ends after the current file and forgets the files left; the files
  already removed stay removed, with Restore.

Closing the window hides nothing that runs: a running step goes on and its result reaches the
window's completion messages; the main window's close pauses the removal after the current file
and keeps the files left (``shutdown``).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_checkpoints import JobCheckpoint
from beatneat.ui import lossless_repair_flow, messages_home, messages_tools_audio, unreadable_flow
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import waits_for
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.dialog_write_job import DialogWriteJob, unreadable_removal_job
from beatneat.ui.home_workspace import plural
from beatneat.ui.job_choices import confirm_cancel
from beatneat.ui.playlist_file_confirmation import (
    choose_playlist_removal,
    playlist_removal_arguments,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import fit_table_contents, remember_table_layout
from beatneat.ui.tool_server_service import NoAnswer, ToolWritePreview, ToolWriteRoute
from beatneat.ui.write_confirmation import confirm_write

HEADERS = ("File", "Why it can't be read", "Readable copy", "Backup", "State")
INTRO = (
    "BeatNeat can't read the audio of these files. Remove the ones you have another readable "
    "copy of. Activity can restore the batch from the recovery folder. "
    "When a backup copy decodes better, replace the file's audio "
    "from it instead."
)
_CANCEL_REPLACE = (
    "End the replacement after the current file (it asks first); the files done so far "
    "stay replaced, and Undo puts them back. It can't pause part-way."
)


class UnreadableFilesDialog(QDialog):
    """The list and its three actions (see the module)."""

    def __init__(self, window: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent if parent is not None else window)
        self._window = window
        self.setObjectName("unreadableFilesDialog")
        self.setWindowTitle("Unreadable files")
        self.setAccessibleName("Unreadable files")
        self.resize(960, 560)
        self._items: list[dict[str, Any]] = []
        self._backups_checked = False
        self._service: Any = None
        # The running step's Cancel. The automation server cancels its run for a Cancel, and
        # pauses it when the window closes (``tool_server_service.server_control``).
        self._stop = ScanCancellationToken()
        self._closed = False
        self._preview: dict[str, Any] | None = None
        # What the last step says once the list is read again.
        self._note = ""
        # 0.8.62: the removal is the window's job (paused work kept on disk); a window without
        # the shell's (an embedder) gets one of its own.
        shell = getattr(window, "shell", None)
        writes = getattr(shell, "unreadable_removal", None)
        self._writes: DialogWriteJob = (
            writes
            if isinstance(writes, DialogWriteJob)
            else unreadable_removal_job(window, lambda saved: self.continue_removal(saved))
        )
        # A paused removal whose files left are being checked again (Continue).
        self._continuing: JobCheckpoint | None = None
        self._pending_continue: JobCheckpoint | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        self._runner.busy_changed.connect(lambda _busy: self._update_buttons())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        heading = QLabel("Unreadable files")
        heading.setObjectName("unreadableFilesTitle")
        heading.setProperty("typeStyle", "title")
        layout.addWidget(heading)
        intro = QLabel(INTRO)
        intro.setObjectName("unreadableFilesIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setObjectName("unreadableFilesTable")
        self.table.setAccessibleName("Unreadable files")
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        remember_table_layout(
            self.table, getattr(window, "_session_factory", None), "unreadable-files"
        )
        layout.addWidget(self.table, 1)
        self.status = QLabel("Reading the unreadable files…")
        self.status.setObjectName("unreadableStatusLabel")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        # 0.8.62: the removal's shared Pause, Continue and Cancel, and its progress line.
        self.removal_controls = self._writes.bar(self, "unreadableRemoval")
        layout.addWidget(self.removal_controls)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.check_backups_button = self._button(
            "Check backups",
            "unreadableCheckBackupsButton",
            "quiet",
            "Compare each file with its copies in the mirror folders (decodes them; slower).",
        )
        self.check_backups_button.clicked.connect(lambda: self.refresh(check_backups=True))
        buttons.addWidget(self.check_backups_button)
        self.repair_button = self._button(
            messages_tools_audio.REPAIR_FILES_NAME(),
            "unreadableRepairButton",
            "quiet",
            messages_home.CHECK_REPAIR(),
        )
        self.repair_button.clicked.connect(self._open_repairs)
        buttons.addWidget(self.repair_button)
        buttons.addStretch(1)
        # 0.8.61: Cancel (it asks first) instead of Stop; 0.8.62: the replacement's (the
        # removal's are its shared controls above).
        self.cancel_button = self._button("Cancel…", "unreadableCancelButton", "quiet", "")
        self.cancel_button.clicked.connect(self._request_cancel)
        buttons.addWidget(self.cancel_button)
        self.replace_button = self._button(
            "Replace from backup…",
            "unreadableReplaceButton",
            "write",
            "Take the selected files' audio from the backup copies that decode better, under "
            "their own tags (asks first).",
        )
        self.replace_button.clicked.connect(self.replace_from_backup)
        buttons.addWidget(self.replace_button)
        self.remove_button = self._button(
            "Remove…",
            "unreadableRemoveButton",
            "remove",
            "Remove the selected files that have a readable copy (all of them when none is "
            "selected): recoverable, asks first.",
        )
        self.remove_button.clicked.connect(self.remove_files)
        buttons.addWidget(self.remove_button)
        close = self._button("Close", "unreadableCloseButton", "quiet", "Close this list.")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self._update_buttons()

    @staticmethod
    def _button(text: str, name: str, kind: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setProperty("kind", kind)
        button.setToolTip(tooltip)
        button.setAccessibleName(text.rstrip("…"))
        return button

    # -- the service -----------------------------------------------------------------------------

    def _automation(self) -> Any:
        if self._service is None:
            self._service = self._window._create_ui_automation_service()
        return self._service

    def _close_service(self) -> None:
        service, self._service = self._service, None
        close = getattr(service, "close", None)
        if callable(close):
            close()

    def _start(self, phase: str, work: Callable[[Callable[..., None]], object]) -> bool:
        if self._closed:
            return False
        if self._runner.busy:
            self.status.setText(waits_for("the unreadable files job"))
            return False
        self._stop = ScanCancellationToken()
        started = self._runner.start(phase, work)
        self._update_buttons()
        return started

    # -- reading ---------------------------------------------------------------------------------

    def refresh(self, *, check_backups: bool | None = None) -> None:
        """List the files again (``check_backups``: with the backup check)."""

        if check_backups is not None:
            self._backups_checked = check_backups
        backups = self._backups_checked
        self.status.setText(
            "Comparing the backup copies…" if backups else "Reading the unreadable files…"
        )
        service = self._automation()
        self._start(
            "list",
            lambda _progress: service.list_unreadable_files(limit=1_000, check_backups=backups),
        )

    def show_items(self, items: list[dict[str, Any]]) -> None:
        self._items = items
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            words = unreadable_flow.row_words(item)
            tooltip = unreadable_flow.row_tooltip(item)
            for column, text in enumerate(words):
                cell = QTableWidgetItem(text)
                cell.setToolTip(tooltip)
                cell.setData(Qt.ItemDataRole.UserRole, row)
                self.table.setItem(row, column, cell)
        fit_table_contents(self.table)
        self._update_buttons()

    def selected_items(self) -> list[dict[str, Any]]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [self._items[row] for row in rows if 0 <= row < len(self._items)]

    # -- the actions -----------------------------------------------------------------------------

    def _repairable(self) -> tuple[Path, ...]:
        from beatneat.automation.repair_files import repairs_for

        return tuple(
            Path(item["path"])
            for item in self.selected_items()
            if not item.get("empty")
            and item.get("kind") not in {"drm_protected", "audio_all_zero", "not_audio"}
            and repairs_for(Path(item["path"]))
        )

    def _open_repairs(self) -> None:
        from beatneat.ui.tools_open_audio import open_flagged_repairs

        paths = self._repairable()
        if paths and not self.busy:
            self.accept()
            open_flagged_repairs(self._window.tools_wiring, paths)

    def _removable(self) -> list[dict[str, Any]]:
        chosen = self.selected_items() or self._items
        return [item for item in chosen if item.get("status") == "removable"]

    def _replaceable(self) -> list[dict[str, Any]]:
        return [
            item
            for item in self.selected_items()
            if (item.get("backup") or {}).get("status") == "backup_better"
            and (item.get("backup") or {}).get("replace")
        ]

    def _refused(self) -> bool:
        controller = getattr(self._window, "writer_lease_controller", None)
        return controller is not None and bool(
            controller.change_refused(self.status.setText, action="change these files", ask=True)
        )

    def remove_files(self) -> None:
        from beatneat.ui.job_choices import guard_start

        # 0.8.62: a paused removal asks first: Continue from where it paused, or Start over.
        if not guard_start(self, self._writes.job):
            return
        files = self._removable()
        if not files or self._refused():
            if not files:
                self.status.setText("No selected file has a readable copy to keep instead.")
            return
        paths = [Path(str(item["path"])) for item in files][:256]
        self._continuing = None
        self._preview_removal(paths)

    def _preview_removal(self, paths: list[Path]) -> bool:
        if not self._window.backup_controls.ensure_removal_location(paths):
            return False
        service = self._automation()
        self.status.setText(f"Checking {plural(len(paths), 'file', 'files')} before removing…")
        return self._start("preview", lambda _progress: service.preview_unreadable_recycle(paths))

    def continue_removal(self, saved: JobCheckpoint) -> bool:
        """0.8.62: Continue of a paused removal: the files it left are previewed again and the
        removal asks for the confirmation again (declining keeps it paused). False: nothing
        started yet (it starts once confirmed)."""

        if self._closed or self._refused():
            return False
        if self._runner.busy:
            # Opening the list reads it first; the files left are checked once it is read.
            self._pending_continue = saved
            return False
        self._continuing = saved
        if not self._preview_removal(list(saved.paths())):
            self._continuing = None
            return False
        self.status.setText(
            f"Continuing the paused removal · checking the {plural(saved.left, 'file')} left…"
        )
        return False

    def _hold_continuing(self, words: str) -> None:
        saved, self._continuing = self._continuing, None
        if saved is not None:
            self._writes.durable.hold(saved)
            self.status.setText(f"{words} · the removal stays paused with {saved.left:,} left")

    def replace_from_backup(self) -> None:
        files = self._replaceable()
        if not files:
            self.status.setText(
                "Select files whose backup decodes better (Check backups finds them)."
            )
            return
        route = ToolWriteRoute.begin(
            getattr(self._window, "writer_lease_controller", None), self.status.setText
        )
        if route is None:
            return
        paths = [Path(str(item["path"])) for item in files][:256]
        local = self._automation()

        def work(progress: Callable[..., None]) -> object:
            stop = self._stop
            return route.preview(
                local,
                lambda service: service.preview_backup_replacement(
                    paths, is_cancelled=stop.is_cancelled, progress=progress
                ),
            )

        self.status.setText(f"Comparing {plural(len(paths), 'backup copy', 'backup copies')}…")
        self._start("replace_preview", work)

    def _request_cancel(self) -> None:
        """0.8.61: Cancel asks first, then ends after the current file (written files stay,
        with their Undo). 0.8.62: the replacement's; the removal's Cancel is its shared
        controls'. 0.9.9: the comparison's too, which writes nothing and asks nothing."""

        if self._runner.phase == "remove":
            self.removal_controls.cancel()
            return
        stop = self._stop
        if self._runner.phase == "replace" and not confirm_cancel(
            self, "Replacing from backup", unit="files", writes_files=True
        ):
            return
        stop.request_discard()
        stop.request_cancel()
        if self._runner.busy:
            self.status.setText("Cancelling after the current file…")

    # -- outcomes --------------------------------------------------------------------------------

    def _on_progress(self, phase: str, done: int, total: int, text: str) -> None:
        self.status.setText(f"{text} · {done:,} of {total:,}" if total else text)
        # 0.8.62: the files removed so far (the first pass carries their Plex data).
        if phase == "remove" and not text.startswith("Carrying"):
            self._writes.advance(done, total)

    def _on_failed(self, phase: str, message: str) -> None:
        if phase == "remove":
            self._writes.failed()
        if self._closed:
            return
        ended = {
            "list": "The list could not be read",
            "preview": "The check ended safely · nothing changed",
            "remove": "The removal ended",
            "replace_preview": "The comparison ended safely · nothing changed",
            "replace": "The replacement ended",
        }.get(phase, "Ended")
        self.status.setText(f"{ended}: {message[:300]}")
        if phase == "replace":  # it can have written files before it ended
            self._note = self.status.text()
            self._after_replace()
        if phase == "preview":
            self._hold_continuing(ended)
        self._update_buttons()

    def _on_succeeded(self, phase: str, result: object) -> None:
        if self._closed:
            return
        value = result if isinstance(result, dict) else {}
        if phase == "list":
            measurements = value.get("measurement_failures") or {}
            self.show_items([*(value.get("items") or ()), *(measurements.get("items") or ())])
            note, self._note = self._note, ""
            self.status.setText(
                f"{note} · {self._summary(value)}" if note else self._summary(value)
            )
            pending, self._pending_continue = self._pending_continue, None
            if pending is not None:
                self.continue_removal(pending)
        elif phase == "preview":
            self._confirm_removal(value)
        elif phase == "remove":
            # 0.8.62: a Pause keeps the files left on disk; a Cancel or the end forgets them.
            left = [str(path) for path in value.get("remaining") or []]
            self._writes.ended(left if value.get("stopped") else [])
            self.status.setText(unreadable_flow.outcome_text(value))
            if self._writes.saved is not None:
                self.status.setText(
                    self.status.text()
                    + f" · paused with {plural(len(left), 'file')} left; Continue checks them "
                    "again and asks you to confirm them"
                )
            self.status.setToolTip(
                "\n".join(
                    str(item["path"])
                    for key in ("companion_completed", "companion_failed")
                    for item in value.get(key) or []
                )
            )
            title, detail = unreadable_flow.completion(value)
            shell = getattr(self._window, "shell", None)
            if title and shell is not None:
                shell.announce(title, detail)
            self.refresh()
        elif phase == "replace_preview" and isinstance(result, ToolWritePreview):
            self._confirm_replace(result)
        elif isinstance(result, NoAnswer):
            self._note = words.DECODE_LOST_REPLACE()
            self._after_replace()
        elif phase == "replace":
            title, detail = lossless_repair_flow.completion("backup_replacement", value)
            shell = getattr(self._window, "shell", None)
            if title and shell is not None:
                shell.announce(title, detail)
            elif lossless_repair_flow.nothing_done(value):
                self._note = words.DECODE_REPLACE_CANCELLED()
            else:
                self._note = lossless_repair_flow.outcome_text("backup_replacement", value)
            self._after_replace()
        self._update_buttons()

    def _after_replace(self) -> None:
        """The list here, and what the window keeps of the files (Library, Review, Home and
        Activity), are read again: this list or the automation server wrote them."""

        self.refresh()
        tools = getattr(self._window, "tools_wiring", None)
        if tools is not None:
            tools.after_tool_write("decode_verify")

    @staticmethod
    def _summary(value: dict[str, Any]) -> str:
        # 0.8.37 (part RP): the files the Full decode check could not decode at all.
        decode = value.get("decode_failures")
        failures = int(decode.get("count") or 0) if isinstance(decode, dict) else 0
        decode_note = (
            f" · {plural(failures, 'more file', 'more files')} can't be decoded "
            "(Tools > Full decode check lists them)"
            if failures
            else ""
        )
        measurements = value.get("measurement_failures")
        unreadable = int(measurements.get("count") or 0) if isinstance(measurements, dict) else 0
        if unreadable:
            decode_note += (
                f" · {plural(unreadable, 'file', 'files')} could not be read during measurement"
            )
        count = int(value.get("count") or 0)
        if not count:
            return messages_home.NO_FINGERPRINT_FAILURES() + decode_note
        removable = int(value.get("removable_count") or 0)
        text = (
            f"{plural(count, 'file', 'files')} can't be read · "
            f"{plural(removable, 'has a readable copy', 'have a readable copy')}"
        )
        outdated = int(value.get("outdated_failures") or 0)
        if outdated:
            text += (
                f" · {plural(outdated, 'more file', 'more files')} failed on an older version: "
                "Retry on Home first"
            )
        return text + decode_note

    def _confirm_removal(self, preview: dict[str, Any]) -> None:
        ready = [item for item in preview.get("items") or [] if item.get("status") == "ready"]
        paths = [Path(str(item["path"])) for item in ready]
        if preview.get("playlist_choice_required"):
            choice = choose_playlist_removal(self, preview.get("affected_playlist_paths", ()))
            if choice is None:
                self.status.setText("Removal cancelled. No files changed.")
                self._hold_continuing("Not confirmed")
                return
            service = self._automation()
            self._start(
                "preview",
                lambda _progress: service.preview_unreadable_recycle(
                    paths, playlist_removal_choice=choice
                ),
            )
            return
        if refusal := preview.get("removal_refusal"):
            self.status.setText(str(refusal))
            self._hold_continuing(str(refusal))
            return
        if companion_refusal := preview.get("companion_refusal"):
            self.status.setText(str(companion_refusal))
            self._hold_continuing(str(companion_refusal))
            return
        if not ready or not preview.get("confirmation_id"):
            reasons = unreadable_flow.left_out(preview.get("items") or [])
            self.status.setText("Nothing can be removed: " + "; ".join(reasons[:3]))
            self.status.setToolTip("\n".join(reasons))
            if self._continuing is not None:
                # 0.8.62: none of the files a Pause left can be removed now: nothing is left.
                self._continuing = None
                self._writes.durable.finished()
                self._writes.job.forget()
            return
        if not confirm_write(self, unreadable_flow.removal_confirmation(preview)):
            self.status.setText("Removal cancelled · nothing changed")
            self._hold_continuing("Not confirmed")
            return
        if self._refused():
            self._hold_continuing("Not started")
            return
        confirmation = str(preview["confirmation_id"])
        options = playlist_removal_arguments(preview)
        service = self._automation()
        writes = self._writes
        carried = self._continuing is not None
        self._continuing = None
        scope = [str(path) for path in paths]

        def work(progress: Callable[..., None]) -> object:
            result = service.execute_unreadable_recycle(
                paths,
                confirmation_id=confirmation,
                is_cancelled=writes.stop.is_set,
                progress=lambda done, total, text: progress(done, total, text),
                **options,
            )
            if self._closed and isinstance(result, dict):
                # 0.8.62: the window closed meanwhile (its close paused the removal): the exact
                # files left replace what the close kept.
                writes.keep_from_worker(
                    [str(path) for path in result.get("remaining") or []]
                    if result.get("stopped")
                    else [],
                    cancelled=writes.job.cancel_requested,
                )
            return result

        self.status.setText(f"Removing {plural(len(paths), 'file', 'files')}…")
        writes.begin(scope, carried=carried)
        if not self._start("remove", work):
            writes.failed()

    def _confirm_replace(self, prepared: ToolWritePreview) -> None:
        preview = prepared.data
        if self._stop.is_cancelled() or preview.get("cancelled"):
            self.status.setText(words.DECODE_REPLACE_CANCELLED())
            return
        ready = [item for item in preview.get("items") or [] if item.get("status") == "ready"]
        if not ready or not preview.get("confirmation_id"):
            action = lossless_repair_flow.ACTIONS["backup_replacement"]
            self.status.setText(action.nothing)
            self.status.setToolTip(
                "\n".join(lossless_repair_flow.left_out(preview.get("items") or []))
            )
            return
        spec = lossless_repair_flow.confirmation("backup_replacement", preview)
        if not confirm_write(self, spec):
            self.status.setText("Replacement cancelled · nothing changed")
            return
        if not prepared.route.allows_apply(self.status.setText):
            return
        paths = [Path(str(item["path"])) for item in ready]
        confirmation = str(preview["confirmation_id"])

        def work(progress: Callable[..., None]) -> object:
            stop = self._stop
            return prepared.route.answered(
                lambda: prepared.service.execute_backup_replacement(
                    paths,
                    confirmation_id=confirmation,
                    is_cancelled=stop.is_cancelled,
                    progress=progress,
                )
            )

        self.status.setText(f"Replacing {plural(len(paths), 'file', 'files')}' audio…")
        self._start("replace", work)

    # -- state -----------------------------------------------------------------------------------

    def _update_buttons(self) -> None:
        busy = self._runner.busy
        phase = self._runner.phase
        self.check_backups_button.setEnabled(not busy)
        self.repair_button.setEnabled(not busy and bool(self._repairable()))
        self.remove_button.setEnabled(not busy and bool(self._removable()))
        self.replace_button.setEnabled(not busy and bool(self._replaceable()))
        # 0.8.62: the removal's Cancel is its shared controls' (with its Pause and Continue).
        writing = phase == "replace"
        self.cancel_button.setVisible(busy and (writing or phase == "replace_preview"))
        self.cancel_button.setText(words.TOOL_RUN_CANCEL() if writing else words.CANCEL())
        self.cancel_button.setToolTip(
            _CANCEL_REPLACE if writing else words.DECODE_CANCEL_COMPARE_TIP()
        )
        self.removal_controls.refresh()
        removable = len(self._removable())
        self.remove_button.setText(
            f"Remove {plural(removable, 'file', 'files')}…" if removable else "Remove…"
        )

    def shutdown(self) -> None:
        """The main window is closing: end the running step after its current file; later
        results go nowhere. On the server a comparison is cancelled and a replacement paused."""

        self._closed = True
        if self._runner.phase == "replace_preview":
            self._stop.request_discard()
        self._stop.request_cancel()
        # 0.8.62: a running removal pauses after the current file and keeps the files left.
        if self._runner.phase == "remove":
            self._writes.closing()
        self._runner.discard()
        self.hide()
        if not self._runner.busy:
            self._close_service()

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def done(self, result: int) -> None:
        if not self._runner.busy:
            self._close_service()
        super().done(result)


__all__ = ["HEADERS", "INTRO", "UnreadableFilesDialog"]
