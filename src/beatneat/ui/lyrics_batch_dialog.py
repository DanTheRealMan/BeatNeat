"""Run and review one album or Library lyrics lookup in the desktop."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.lookup_consent import UNREADABLE
from beatneat.ui import messages_tools_audio as choices
from beatneat.ui.audit_controls import CANCEL_TEXT, CONTINUE_TEXT, PAUSE_TEXT
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_LOOKUP: Final = "library.lyrics.batch.lookup"
_PREVIEW: Final = "library.lyrics.batch.preview"
_EXECUTE: Final = "library.lyrics.batch.execute"
_ACTIVE: Final = frozenset({"queued", "running"})
_STATUS: Final = {
    "queued": "Waiting to look up lyrics.",
    "running": "Looking up lyrics.",
    "completed": "Lyrics lookup finished.",
    "paused": "Lookup paused. Continue to check the remaining tracks.",
    # 0.8.61: a run paused by a Stop before 0.8.61 is paused like any other.
    "stopped": "Lookup paused. Continue to check the remaining tracks.",
    "cancelled": "Lookup cancelled. The next lookup starts from the beginning.",
    "interrupted": "Lookup was interrupted. Continue from the saved checkpoint.",
    "lyrics_provider_unavailable": "LRCLIB is temporarily unavailable. Try Continue later.",
    "lookups_off": "Online lookups are off in Settings.",
    "settings_unreadable": UNREADABLE,
}

type _Document = dict[str, Any]
type _Call = Callable[["AutomationService"], _Document]


class LyricsBatchDialog(QDialog):
    """Show exact proposed text and paths before asking to write the whole batch."""

    changed = Signal(object)

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        write_blocker: Callable[[Sequence[Path]], str | None] = lambda _paths: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("lyricsBatchDialog")
        self.setWindowTitle("Lyrics")
        self.resize(680, 575)
        self._factory = service_factory
        self._service: AutomationService | None = None
        self._confirm = confirm
        self._block_write = write_blocker
        self._run: _Document = {}
        self._preview: _Document = {}
        self._receipt: _Document = {}
        self._undo_items: list[_Document] = []
        self._applied: set[tuple[str, int]] = set()
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._refresh_buttons)
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(lambda: self._run_action("get"))

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.scope = QComboBox(self)
        self.scope.addItems([choices.TOOL_MEASURE_ALBUM(), choices.TOOL_MEASURE_LIBRARY()])
        self.scope.setAccessibleName("Lyrics lookup scope")
        self.album = QLineEdit(self, maxLength=1024)
        self.album_artist = QLineEdit(self, maxLength=1024)
        self.album.setAccessibleName("Album")
        self.album_artist.setAccessibleName("Album artist")
        form.addRow("&Scope", self.scope)
        form.addRow("&Album", self.album)
        form.addRow("Album a&rtist", self.album_artist)
        self.scope.currentIndexChanged.connect(self._refresh_buttons)
        self.album.textChanged.connect(self._refresh_buttons)
        self.album_artist.textChanged.connect(self._refresh_buttons)
        note = QLabel(
            "LRCLIB receives the artist, title, album and duration of tracks with empty lyrics.",
            self,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        lookup_actions = QHBoxLayout()
        layout.addLayout(lookup_actions)
        self.lookup = self._button(lookup_actions, "Look up lyrics", self._lookup)
        self.pause = self._button(lookup_actions, PAUSE_TEXT, lambda: self._run_action("pause"))
        self.continue_run = self._button(
            lookup_actions, CONTINUE_TEXT, lambda: self._run_action("resume")
        )
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the lookup's progress.
        self.cancel = self._button(lookup_actions, f"{CANCEL_TEXT}…", self._cancel)
        self.cancel.setObjectName("lyricsBatchCancelButton")
        self.cancel.setAccessibleName("Cancel: Finding lyrics")
        self.progress = QProgressBar(self)
        self.progress.setAccessibleName("Lyrics lookup progress")
        layout.addWidget(self.progress)
        self.status = QLabel("Checking for a saved lyrics lookup.", self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAccessibleName("Lyrics status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        batch_actions = QHBoxLayout()
        layout.addLayout(batch_actions)
        batch_label = QLabel("&Batch", self)
        self.batch = QSpinBox(self)
        self.batch.setRange(1, 1)
        self.batch.setMinimumHeight(24)
        self.batch.setAccessibleName("Lyrics batch number")
        batch_label.setBuddy(self.batch)
        self.batch.valueChanged.connect(self._clear_preview)
        batch_actions.addWidget(batch_label)
        batch_actions.addWidget(self.batch)
        self.preview = self._button(batch_actions, "Preview batch", self._preview_batch)
        batch_actions.addStretch(1)
        self.evidence = QPlainTextEdit(self, readOnly=True)
        self.evidence.setAccessibleName("Exact lyrics and synced files for this batch")
        layout.addWidget(self.evidence, 1)

        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.write = self._button(actions, "Write batch…", self._write, writes=True)
        self.undo = self._button(actions, "Undo batch…", self._undo, writes=True)
        actions.addStretch(1)
        self.close_button = self._button(actions, "Close", self.reject)
        self.close_button.setToolTip("Pause or cancel an active lookup before closing.")
        self._refresh_buttons()
        self._task("run", self._latest)

    def _button(
        self, layout: QHBoxLayout, text: str, action: Callable[[], None], *, writes: bool = False
    ) -> QPushButton:
        button = QPushButton(text, self, autoDefault=False)
        button.setMinimumHeight(24)
        button.setAccessibleName(text)
        if writes:
            button.setProperty("writeAction", True)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    @staticmethod
    def _latest(service: AutomationService) -> _Document:
        found = service.invoke("operations.runs.list", {"operation": _LOOKUP, "limit": 1})["runs"]
        if not found:
            return {}
        return service.invoke("operations.runs.get", {"run_id": found[0]["run_id"]})

    def _task(self, phase: str, call: _Call) -> None:
        service, factory = self._service, self._factory

        def work(_progress: Progress) -> tuple[AutomationService, _Document]:
            active = service or factory()
            active.operation_runs.background = True
            return active, call(active)

        self._runner.start(phase, work)

    def _invoke(self, phase: str, operation: str, arguments: _Document) -> None:
        self._task(phase, lambda service: service.invoke(operation, arguments))

    @Slot()
    def _lookup(self) -> None:
        paused_run_id = ""
        if self._run.get("status") in {"paused", "interrupted"} and (
            self._run.get("controls") or {}
        ).get("resume"):
            # 0.8.61: Start asks first when the last lookup is paused.
            choice = run_start_choice(self, "Finding lyrics", self._run, unit="tracks")
            if choice == "continue":
                self._run_action("resume")
                return
            if choice != "start_over":
                return
            paused_run_id = str(self._run.get("run_id") or "")
        self._clear_preview()
        scope = (
            {"library": True}
            if self.scope.currentIndex() == 1
            else {"album": self.album.text(), "album_artist": self.album_artist.text()}
        )
        self.status.setText("Starting the lyrics lookup.")
        if not paused_run_id:
            self._invoke("run", _LOOKUP, {"scope": scope})
            return

        def start_over(service: AutomationService) -> _Document:
            # Start over: the paused lookup's progress is discarded first.
            service.invoke("operations.runs.cancel", {"run_id": paused_run_id})
            return service.invoke(_LOOKUP, {"scope": scope})

        self._task("run", start_over)

    def _run_action(self, action: str) -> None:
        if run_id := self._run.get("run_id"):
            self._invoke("run", f"operations.runs.{action}", {"run_id": run_id})

    @Slot()
    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the lookup's progress (written batches
        stay, with their Undo)."""

        if confirm_run_cancel(self, "Finding lyrics", self._run, unit="tracks"):
            self._run_action("cancel")

    def _target(self) -> tuple[str, int]:
        return str(self._run["run_id"]), self.batch.value()

    @Slot()
    def _clear_preview(self) -> None:
        self._preview = {}
        self.evidence.clear()
        self._refresh_buttons()

    @Slot()
    def _preview_batch(self) -> None:
        run_id, batch = self._target()
        self._clear_preview()
        self._invoke("preview", _PREVIEW, {"run_id": run_id, "batch": batch})

    def _confirmation(self, items: list[_Document], *, undo: bool) -> tuple[Path, ...] | None:
        paths = tuple(Path(item["path"]) for item in items)
        if reason := self._block_write(paths):
            self.status.setText(reason)
            return None
        rows: list[ChangeRow] = []
        for path, item in zip(paths, items, strict=True):
            current, proposed = (item["lyrics"], None) if undo else (None, item["lyrics"])
            rows.append(ChangeRow(path.name, "Lyrics tag", current, proposed, str(path)))
            if sidecar := item.get("sidecar"):
                current, proposed = (
                    (sidecar["synced_lyrics"], None) if undo else (None, sidecar["synced_lyrics"])
                )
                rows.append(ChangeRow(str(sidecar["path"]), "Synced lyrics", current, proposed))
        title = (
            f"Undo lyrics for {len(paths)} tracks"
            if undo
            else f"Write lyrics to {len(paths)} tracks"
        )
        spec = WriteConfirmationSpec(
            title=title,
            summary=(
                "Restore the verified backups and recover the synced lyrics files."
                if undo
                else "Fill the empty lyrics tags and create the listed synced lyrics files."
            ),
            rows=tuple(rows),
            steps=(
                ("Verify the current files and backups.", "Restore the whole batch together.")
                if undo
                else ("Verify each file and destination.", "Back up and journal the whole batch.")
            ),
            reversibility="Activity contains one Undo for the batch." if not undo else "",
        )
        return paths if self._confirm(self, spec) else None

    @Slot()
    def _write(self) -> None:
        items = self._preview["items"]
        if self._confirmation(items, undo=False) is None:
            return
        run_id, batch = self._target()
        self.status.setText("Backing up tracks and writing the confirmed lyrics.")
        self._invoke(
            "write",
            _EXECUTE,
            {"run_id": run_id, "batch": batch, "confirmation_id": self._preview["confirmation_id"]},
        )

    @Slot()
    def _undo(self) -> None:
        if self._confirmation(self._undo_items, undo=True) is None:
            return
        self.status.setText("Restoring the lyrics batch from verified backups.")
        self._invoke(
            "undo", self._receipt["undo_operation"], {"operation_id": self._receipt["operation_id"]}
        )

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        self._service, result = cast("tuple[AutomationService, _Document]", outcome)
        if phase == "run":
            self._show_run(result)
        elif phase == "preview":
            self._preview = result
            self._show_preview(result["items"])
        elif phase == "write":
            self._applied.add(self._target())
            self._receipt = result
            self._undo_items = self._preview["items"]
            self._preview = {}
            self.status.setText(
                "The synced lyrics file needs recovery. Open Activity & Undo."
                if result["status"] == "recovery_required"
                else f"Lyrics written for {result['written']} tracks."
            )
            self.changed.emit(tuple(Path(item["path"]) for item in self._undo_items))
        else:
            self.status.setText("Restored the whole lyrics batch.")
            self.changed.emit(tuple(Path(item["path"]) for item in self._undo_items))
            self._receipt = {}
            self._undo_items = []
        self._refresh_buttons()

    def _show_run(self, document: _Document) -> None:
        self._run = document
        state = str(document.get("status") or "")
        reason = str(document.get("stop_reason") or "")
        if state in _ACTIVE:
            self._timer.start()
        else:
            self._timer.stop()
        progress = document.get("progress") or {}
        self.progress.setValue(100 if state == "completed" else round(progress.get("percent") or 0))
        summary = document.get("result") or {}
        count = int(summary.get("batch_count", 0))
        self.batch.setMaximum(max(1, count))
        message = (
            (document.get("error") or {}).get("message")
            or _STATUS.get(reason)
            or _STATUS.get(state, "Choose an album or the entire Library.")
        )
        if summary:
            message += f" {summary['matched']:,} matches in {count:,} reviewable batches."
        self.status.setText(message)

    def _show_preview(self, items: list[_Document]) -> None:
        sections: list[str] = []
        for item in items:
            sections.extend((str(item["path"]), str(item["source_url"]), str(item["lyrics"])))
            if sidecar := item.get("sidecar"):
                sections.extend((str(sidecar["path"]), str(sidecar["synced_lyrics"])))
            sections.append("")
        self.evidence.setPlainText("\n".join(sections))
        self.status.setText(f"Review the exact lyrics and paths for {len(items)} tracks.")

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase in {"preview", "write"}:
            self._clear_preview()
        self.status.setText(message)
        self._refresh_buttons()

    @Slot()
    def _refresh_buttons(self) -> None:
        busy = self._runner.busy
        active = self._run.get("status") in _ACTIVE
        controls = self._run.get("controls") or {}
        can_lookup = not busy and not active
        is_album = self.scope.currentIndex() == 0
        self.scope.setEnabled(can_lookup)
        self.album.setEnabled(can_lookup and is_album)
        self.album_artist.setEnabled(can_lookup and is_album)
        self.lookup.setEnabled(
            can_lookup
            and (
                not is_album or bool(self.album.text().strip() and self.album_artist.text().strip())
            )
        )
        has_request = self._run.get("control") in {"pause", "cancel", "drain"}
        self.pause.setEnabled(not busy and not has_request and bool(controls.get("pause")))
        self.cancel.setEnabled(not busy and not has_request and bool(controls.get("cancel")))
        self.continue_run.setEnabled(not busy and bool(controls.get("resume")))
        reviewable = can_lookup and bool((self._run.get("result") or {}).get("batch_count"))
        self.batch.setEnabled(reviewable)
        self.preview.setEnabled(reviewable and self._target() not in self._applied)
        self.write.setEnabled(can_lookup and bool(self._preview))
        self.undo.setEnabled(can_lookup and bool(self._receipt))
        self.close_button.setEnabled(can_lookup)

    def reject(self) -> None:
        if self.close_button.isEnabled():
            self._timer.stop()
            if self._service is not None:
                self._service.operation_runs.stop()
            super().reject()
