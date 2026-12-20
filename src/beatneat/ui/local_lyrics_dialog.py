"""One local lyrics comparison and the Undo receipts for the selected song."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.segment_width import keep_room_for_checked_words
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_HISTORY = "library.lyrics.local.exports"
_PREVIEW = "library.lyrics.local.preview"
_COPY = "library.lyrics.local.execute"
_REMOVE = "library.lyrics.local.undo"
_RESTORE = "review.undo"


@dataclass(frozen=True)
class _Receipt:
    operation: str
    identifier: str
    path: Path
    first_line: str = ""


def _label(text: str, style: str = "body") -> QLabel:
    label = QLabel()
    label.setProperty("typeStyle", style)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse
        | Qt.TextInteractionFlag.TextSelectableByKeyboard
    )
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


def _button(text: str, name: str, callback: Callable[[], None]) -> QPushButton:
    button = QPushButton(text)
    button.setAccessibleName(text)
    button.setObjectName(name)
    button.setAutoDefault(False)
    button.setMinimumHeight(28)
    button.clicked.connect(callback)
    return button


def _combo(title: str) -> QComboBox:
    combo = QComboBox()
    combo.setAccessibleName(title)
    combo.setMinimumHeight(28)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    combo.hide()
    return combo


def _pane(row: QHBoxLayout, title: str, file_name: QLabel | None = None) -> QPlainTextEdit:
    column = QVBoxLayout()
    row.addLayout(column, 1)
    labels = QHBoxLayout()
    column.addLayout(labels)
    heading = _label(title, "bodyStrong")
    labels.addWidget(heading)
    if file_name is not None:
        heading.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        labels.addWidget(file_name, 1)
    text = QPlainTextEdit()
    text.setReadOnly(True)
    text.setAccessibleName(title)
    text.setTabChangesFocus(True)
    column.addWidget(text, 1)
    return text


class LocalLyricsDialog(QDialog):
    """Reading one of the two sources never authorizes a write."""

    changed = Signal(object)

    def __init__(
        self,
        track: tuple[int, Path],
        service_factory: Callable[[], ToolService],
        *,
        enabled: bool,
        write_blocker: Callable[[Sequence[Path]], str | None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        inventory_id, self._song = track
        self._track = {"path": str(self._song), "inventory_id": inventory_id}
        self._factory = service_factory
        self._enabled = enabled
        self._blocker = write_blocker
        self._preview: dict[str, Any] = {}
        self._receipts: list[_Receipt] = []
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._buttons)

        self.setObjectName("localLyricsDialog")
        self.setWindowTitle(words.LOCAL_LYRICS_TITLE())
        self.resize(800, 535)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(_label(words.LOCAL_LYRICS_HEADING(title=self._song.stem), "title"))
        layout.addWidget(_label(str(self._song), "caption"))
        self._intro = words.LOCAL_LYRICS_INTRO() if enabled else words.LOCAL_LYRICS_OFF()
        layout.addWidget(_label(self._intro))
        self.former_files = _label("")
        self.former_files.hide()
        layout.addWidget(self.former_files)
        sources = QHBoxLayout()
        sources.setSpacing(0)
        layout.addLayout(sources)
        self.from_song = _button(
            words.LOCAL_LYRICS_FROM_SONG(), "localLyricsReadSong", self._from_song
        )
        self.from_file = _button(
            words.LOCAL_LYRICS_FROM_FILE(), "localLyricsPickFile", self._from_file
        )
        self._directions = QButtonGroup(self)
        for button, position in ((self.from_song, "first"), (self.from_file, "last")):
            button.setCheckable(True)
            button.setProperty("segment", True)
            button.setProperty("segmentPosition", position)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            keep_room_for_checked_words(button, 28)
            self._directions.addButton(button)
            sources.addWidget(button)
        sources.addStretch()
        self.versions = _combo(words.LOCAL_LYRICS_CHOOSE())
        self.versions.currentIndexChanged.connect(self._select_version)
        layout.addWidget(self.versions)
        self.file_path = _label("", "caption")
        self.file_path.hide()
        row = QHBoxLayout()
        layout.addLayout(row, 1)
        self.tag_words = _pane(row, words.LOCAL_LYRICS_TAG())
        self.file_words = _pane(row, words.LOCAL_LYRICS_FILE(), self.file_path)
        self.status = _label("")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.receipts = _combo(words.LOCAL_LYRICS_RECEIPT())
        actions.addWidget(self.receipts, 1)
        self.undo = _button(words.LOCAL_LYRICS_UNDO(), "localLyricsUndo", self._undo)
        self.write = _button(words.LOCAL_LYRICS_COPY(), "localLyricsWrite", self._write)
        self.close_button = _button(words.CLOSE(), "localLyricsClose", self.reject)
        actions.addWidget(self.undo)
        actions.addStretch()
        actions.addWidget(self.write)
        actions.addWidget(self.close_button)
        self.write.setProperty("writeAction", True)
        self._start(_HISTORY, dict(self._track))

    @Slot()
    def _buttons(self) -> None:
        ready = not self._runner.busy
        for widget in (self.from_song, self.from_file, self.versions):
            widget.setEnabled(ready and self._enabled)
        self.receipts.setEnabled(ready)
        self.write.setEnabled(ready and bool(self._preview))
        self.undo.setEnabled(ready and bool(self._receipts))
        self.close_button.setEnabled(ready)

    def _clear(self, *, keep_versions: bool = False) -> None:
        self._preview = {}
        self.file_path.clear()
        self.file_path.setToolTip("")
        self.file_path.hide()
        self.tag_words.clear()
        self.file_words.clear()
        self.tag_words.setPlaceholderText("")
        self.file_words.setPlaceholderText("")
        self.status.clear()
        if not keep_versions:
            with QSignalBlocker(self.versions):
                self.versions.clear()
                self.versions.hide()
        self._buttons()

    @Slot()
    def _from_song(self) -> None:
        self._clear()
        self._start(_PREVIEW, {**self._track, "direction": "export"})

    @Slot()
    def _from_file(self) -> None:
        self._clear()
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            words.LOCAL_LYRICS_FROM_FILE(),
            str(self._song.parent),
            words.LOCAL_LYRICS_FILE_TYPE(),
        )
        if chosen:
            self._start(_PREVIEW, {**self._track, "direction": "import", "lyric_file": chosen})

    @Slot(int)
    def _select_version(self, index: int) -> None:
        if self._runner.busy:
            return
        self._clear(keep_versions=True)
        if index > 0:
            self._start(
                _PREVIEW,
                {**self._track, "direction": "export", "number": self.versions.itemData(index)},
            )

    def _show_preview(self, result: dict[str, Any]) -> None:
        if result.get("status") == "choose":
            with QSignalBlocker(self.versions):
                self.versions.addItem(words.LOCAL_LYRICS_CHOOSE())
                for choice in result["versions"]:
                    parts = (
                        str(choice["number"]),
                        choice["language"],
                        choice["description"],
                        " ".join(choice["sample"].split()),
                    )
                    self.versions.addItem(
                        " · ".join(part for part in parts if part), choice["number"]
                    )
            self.versions.show()
            self.versions.setFocus()
            self.status.setText(words.LOCAL_LYRICS_CHOOSE())
            return
        ready = (
            result.get("status") == "ready"
            and result.get("write_count") == 1
            and result.get("confirmation_id")
            and result.get("lyrics")
            and result.get("lyric_file")
            and result.get("path") == str(self._song)
            and result.get("direction") in ("import", "export")
        )
        lyrics = str(result.get("lyrics", ""))
        if path := result.get("lyric_file"):
            file = Path(path)
            self.file_path.setText(file.name if file.parent == self._song.parent else str(file))
            self.file_path.setToolTip(str(file))
            self.file_path.show()
        if result.get("direction") == "import":
            self.file_words.setPlainText(lyrics)
            self.tag_words.setPlainText("\n\n".join(result.get("existing_lyrics", ())))
            if ready:
                self.tag_words.setPlaceholderText(words.LOCAL_LYRICS_EMPTY())
        else:
            self.tag_words.setPlainText(lyrics)
            if ready:
                self.file_words.setPlainText(lyrics)
            elif path:
                self.file_words.setPlaceholderText(words.LOCAL_LYRICS_EXISTING())
        if ready:
            self._preview = result
            self.status.setText(
                words.LOCAL_LYRICS_READY()
                if result["direction"] == "import"
                else words.LOCAL_LYRICS_NEW()
            )
        else:
            refusals = result.get("refusals")
            reason = refusals[0].get("reason") if refusals else result.get("reason")
            self.status.setText(reason or words.LOCAL_LYRICS_FAILED())

    @Slot()
    def _write(self) -> None:
        preview = self._preview
        if not preview or self._runner.busy:
            return
        export = preview["direction"] == "export"
        lyric_file = Path(preview["lyric_file"])
        field = words.LOCAL_LYRICS_FILE() if export else words.LOCAL_LYRICS_TAG()
        subject = lyric_file if export else self._song
        spec = WriteConfirmationSpec(
            title=words.LOCAL_LYRICS_SAVE() if export else words.LOCAL_LYRICS_WRITE(),
            scope=f"{self._song}\n{lyric_file}",
            summary=" ".join(
                (
                    words.LOCAL_LYRICS_EXPORT() if export else words.LOCAL_LYRICS_IMPORT(),
                    words.LOCAL_LYRICS_VERIFY() if export else words.LOCAL_LYRICS_BACKUP(),
                )
            ),
            rows=(
                ChangeRow(
                    self._song.name,
                    field,
                    None,
                    lyric_file.name if export else preview["lyrics"].splitlines()[0],
                    str(subject),
                ),
            ),
            steps=(words.LOCAL_LYRICS_SEPARATE(),),
            extra_details=preview["lyrics"],
            extra_details_name=field,
        )
        if confirm_write(self, spec) and self._preview is preview:
            self._start(
                _COPY,
                {"direction": preview["direction"], "confirmation_id": preview["confirmation_id"]},
            )

    @Slot()
    def _undo(self) -> None:
        index = self.receipts.currentIndex()
        if self._runner.busy or index < 0:
            return
        receipt = self._receipts[index]
        remove = receipt.operation == _REMOVE
        action = words.LOCAL_LYRICS_REMOVE() if remove else words.LOCAL_LYRICS_RESTORE()
        spec = WriteConfirmationSpec(
            title=action,
            scope=str(receipt.path),
            summary=words.LOCAL_LYRICS_UNDO_NOTE(),
            rows=(
                ChangeRow(
                    self._song.name,
                    words.LOCAL_LYRICS_FILE() if remove else words.LOCAL_LYRICS_TAG(),
                    receipt.path.name if remove else receipt.first_line,
                    None,
                ),
            ),
            steps=(),
            kind="remove" if remove else "write",
        )
        if confirm_write(self, spec):
            self._clear()
            self._start(receipt.operation, {"operation_id": receipt.identifier})

    def _start(self, operation: str, arguments: dict[str, Any]) -> None:
        if operation != _HISTORY and (reason := self._blocker((self._song,))):
            self._failed(operation, reason)
            return
        factory = self._factory

        def work(_progress: Progress) -> dict[str, Any]:
            return factory().invoke(operation, arguments)

        if self._runner.start(operation, work):
            self.status.setText(
                words.LOCAL_LYRICS_CHECKING()
                if operation in (_PREVIEW, _HISTORY)
                else words.LOCAL_LYRICS_WAIT()
            )

    def _show_receipts(self) -> None:
        self.receipts.clear()
        for receipt in self._receipts:
            self.receipts.addItem(receipt.path.name)
        self.receipts.setVisible(bool(self._receipts))
        self._buttons()

    @Slot(str, object)
    def _finished(self, operation: str, value: object) -> None:
        if not isinstance(value, dict):
            self._failed(operation, words.LOCAL_LYRICS_FAILED())
            return
        if operation == _HISTORY:
            paths = value.get("former_files", ())
            self.former_files.setText(
                "\n".join(words.LOCAL_LYRICS_FORMER_FILE(path=path) for path in paths)
            )
            self.former_files.setVisible(bool(paths))
            self._receipts = [
                _Receipt(_REMOVE, item["operation_id"], Path(item["lyric_file"]))
                for item in value.get("exports", ())
            ]
            self._show_receipts()
            self.status.clear()
        elif operation == _PREVIEW:
            self._show_preview(value)
        elif operation == _COPY:
            expected = _REMOVE if self._preview.get("direction") == "export" else _RESTORE
            if value.get("undo_operation") != expected or not value.get("operation_id"):
                self._failed(operation, words.LOCAL_LYRICS_FAILED())
                return
            path = Path(self._preview["lyric_file"]) if expected == _REMOVE else self._song
            self._receipts = [
                _Receipt(
                    expected, value["operation_id"], path, self._preview["lyrics"].splitlines()[0]
                ),
                *(item for item in self._receipts if item.path != path),
            ]
            self._clear()
            self._show_receipts()
            self.status.setText(words.LOCAL_LYRICS_SAVED())
            self.changed.emit((self._song,))
        else:
            self._receipts.pop(self.receipts.currentIndex())
            self._show_receipts()
            self.status.setText(words.LOCAL_LYRICS_UNDONE())
            self.changed.emit((self._song,))
        self._buttons()

    @Slot(str, str)
    def _failed(self, operation: str, message: str) -> None:
        self._clear()
        self.status.setText(message or words.LOCAL_LYRICS_FAILED())

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()
