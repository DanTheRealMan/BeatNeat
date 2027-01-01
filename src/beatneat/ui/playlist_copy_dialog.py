"""A playlist as a file, and as a copy in Kodi, Navidrome (0.9.11) or JRiver (0.9.12).

The window looks at every song by itself as soon as it knows where the playlist goes, and names
each song that stays behind before anything is written. The one amber button writes exactly what
the window shows. "Read back" is said only when the writer answered so.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any, Final, Literal

from PySide6.QtCore import QEvent, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.playlist_contract import Document
from beatneat.domain.naming import NamingError, sanitize_windows_segment
from beatneat.messages import Message, current_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import report_blocker
from beatneat.ui.closing import accepted, window_closing
from beatneat.ui.playlist_arrange_client import LOST, PlaylistClient, Stop, require_writer
from beatneat.ui.playlist_arrange_model import ShownPlaylist, notice_text, playlist_words
from beatneat.ui.playlist_board import song_line
from beatneat.ui.playlist_builder_parts import note, shrinking
from beatneat.ui.segmented_choice import SegmentedChoice
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.tool_status_line import OutcomeCard
from beatneat.ui.typed_path import typed_path

type Kind = Literal["file", "program"]

LOOK_DELAY_MS: Final = 350
FORMATS: Final[Mapping[str, Message]] = {
    "m3u8": words.LISTS_FORMAT_M3U8,
    "m3u": words.LISTS_FORMAT_M3U,
    "pls": words.LISTS_FORMAT_PLS,
    "xspf": words.LISTS_FORMAT_XSPF,
    "csv": words.LISTS_FORMAT_CSV,
}
_REASONS: Final[Mapping[str, Message]] = {
    "no_file": words.LISTS_LEFT_NO_FILE,
    "outside": words.LISTS_LEFT_OUTSIDE,
    "characters": words.LISTS_LEFT_CHARACTERS,
    "encoding": words.LISTS_LEFT_ENCODING,
    "too_long": words.LISTS_LEFT_LONG,
    "not_listed": words.LISTS_LEFT_NOT_LISTED,
    "listed_twice": words.LISTS_LEFT_TWICE,
}
_WARNINGS: Final[Mapping[str, Message]] = {
    "whole_file": words.LISTS_COPY_WHOLE_FILE,
    "options": words.LISTS_COPY_OPTIONS,
    "title": words.LISTS_COPY_LETTERS,
}
_NEW, _NOW = "new", "now"
_KODI: Final = "kodi"
_JRIVER: Final = "jriver"


def program_name(target: Mapping[str, Any], *, several: bool = False) -> str:
    """How a target is called: Kodi with its device, Navidrome with its folder if it has more."""

    if target["program"] == _JRIVER:
        return "JRiver"
    if target["program"] == _KODI:
        return words.LISTS_COPY_NAMED(program="Kodi", name=target["device"])
    if several:
        return words.LISTS_COPY_NAMED(program="Navidrome", name=target["folder"])
    return "Navidrome"


def _file_name(name: str) -> str:
    try:
        return str(sanitize_windows_segment(name))
    except NamingError:
        return words.LISTS_PLAYLIST()


def _ask_for_file(parent: QWidget, start: str, ending: str) -> str:
    chosen, _filter = QFileDialog.getSaveFileName(
        parent,
        words.LISTS_FILE_CHOOSE(),
        start,
        f"{ending.upper()} (*.{ending})",
        # The window itself says when a file is there already.
        options=QFileDialog.Option.DontConfirmOverwrite,
    )
    return chosen


class PlaylistCopyDialog(QDialog):
    """``kind``: a file anywhere, or a copy for one of ``targets``."""

    # Open Settings at this field.
    settings_requested = Signal(str)

    def __init__(
        self,
        item: ShownPlaylist,
        service_factory: Callable[[], ToolService],
        targets: Sequence[Document],
        kind: Kind,
        *,
        folder: Path | None = None,
        ask_for_file: Callable[[QWidget, str, str], str] = _ask_for_file,
        delay: int = LOOK_DELAY_MS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._item, self._factory, self._kind = item, service_factory, kind
        self._targets, self._ask = list(targets), ask_for_file
        self._looked: Document | None = None
        self._looked_at: object = None
        self._stop = Stop()
        # What was written, for the page: its History shows a copy with Undo.
        self.written: Document | None = None
        # A write that wrote nothing: it stays on the card until something else is chosen.
        self._refused: Document | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay)
        self._timer.timeout.connect(self._look)

        self.setObjectName("playlistCopyDialog")
        self.setWindowTitle(
            words.LISTS_FILE_TITLE() if kind == "file" else words.LISTS_COPY_TITLE()
        )
        self.setMinimumWidth(460)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(12)
        title = QLabel(item.playlist.name)
        title.setProperty("typeStyle", "title")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        column.addWidget(title)
        column.addWidget(
            note(words.LISTS_FILE_NOTE() if kind == "file" else words.LISTS_COPY_NOTE())
        )
        self.format = shrinking(QComboBox())
        self.path = QLineEdit()
        self.browse = QPushButton(words.LISTS_FILE_BROWSE())
        self.program = shrinking(QComboBox())
        self.name = QLineEdit(_file_name(item.playlist.name))
        if kind == "file":
            self._add_file_fields(column, folder)
        else:
            self._add_program_fields(column)
        self.order = SegmentedChoice(
            words.LISTS_FILE_ORDER(),
            ((_NEW, words.LISTS_FILE_ORDER_NEW()), (_NOW, words.LISTS_FILE_ORDER_NOW())),
        )
        self.order.chosen.connect(lambda _order: self._changed())
        self.order_part = _part(column, words.LISTS_FILE_ORDER(), self.order)
        if not item.changes:
            self.order.set_value(_NOW)
            self.order_part.hide()

        self.missing_choice = SegmentedChoice(
            words.LISTS_MISSING(),
            (("omit", words.LISTS_LEAVE_OUT()), ("keep", words.LISTS_KEEP_LINE())),
        )
        self.missing_choice.chosen.connect(lambda _choice: self._changed())
        self.missing_row = _part(column, words.LISTS_MISSING(), self.missing_choice)
        self.missing_row.hide()
        self.status = QLabel()
        self.status.setObjectName("playlistCopyStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        # How a write ended, or why the window could not look.
        self.outcome = OutcomeCard()
        self.outcome.close_button.hide()
        column.addWidget(self.outcome)
        self.left = QListWidget()
        self.left.setAccessibleName(words.LISTS_COPY_LEFT())
        self.left.setWordWrap(True)
        self.left.setMaximumHeight(170)
        column.addWidget(self.left)
        self.warning = note()
        column.addWidget(self.warning)
        column.addStretch(1)
        self._add_buttons(column)
        if kind == "program" and not self._targets:
            self.status.setText(words.LISTS_COPY_NONE())
        self._changed(at_once=True)

    # Making the window ----------------------------------------------------------------------------
    def _add_file_fields(self, column: QVBoxLayout, folder: Path | None) -> None:
        for ending, choice in FORMATS.items():
            self.format.addItem(choice(), ending)
        _part(column, words.LISTS_FILE_FORMAT(), self.format)
        documents = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        start = Path(documents) if folder is None else folder
        self.path.setText(str(start / f"{self.name.text()}.m3u8"))
        self.path.textChanged.connect(lambda _text: self._changed())
        self.browse.setProperty("actionIcon", "none")
        self.browse.clicked.connect(self._browse)
        where = QWidget()
        where.setObjectName("toolPageWhyBody")  # it has no background of its own
        row = QHBoxLayout(where)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.path, 1)
        row.addWidget(self.browse)
        _part(column, words.LISTS_FILE_WHERE(), where, self.path)
        self.format.currentIndexChanged.connect(self._format_changed)

    def _add_program_fields(self, column: QVBoxLayout) -> None:
        several = sum(target["program"] == "navidrome" for target in self._targets) > 1
        for number, target in enumerate(self._targets):
            self.program.addItem(program_name(target, several=several), number)
        self._name_for_program()
        self.program.currentIndexChanged.connect(self._program_changed)
        self.name.textChanged.connect(lambda _text: self._changed())
        parts = (
            _part(column, words.LISTS_COPY_PROGRAM(), self.program),
            _part(column, words.LISTS_COPY_NAME(), self.name),
        )
        for part in parts:
            part.setVisible(bool(self._targets))

    def _add_buttons(self, column: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.settings_button = QPushButton(words.LISTS_COPY_SETTINGS())
        self.settings_button.setProperty("actionIcon", "none")
        self.settings_button.clicked.connect(self._open_settings)
        self.close_button = QPushButton(words.LISTS_COPY_CLOSE())
        self.close_button.setProperty("actionIcon", "none")
        self.close_button.clicked.connect(self.reject)
        save = words.LISTS_FILE_SAVE() if self._kind == "file" else words.LISTS_COPY_WRITE()
        self.write_button = QPushButton(save)
        self.write_button.setObjectName("playlistCopyWrite")
        self.write_button.setProperty("actionIcon", "none")
        set_kind(self.write_button, "write")
        self.write_button.setDefault(True)
        self.write_button.clicked.connect(self._write)
        row.addWidget(self.settings_button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        row.addWidget(self.write_button)
        column.addLayout(row)

    # What is chosen -------------------------------------------------------------------------------
    def _browse(self) -> None:
        chosen = self._ask(self, self.path.text(), str(self.format.currentData()))
        if chosen:
            self.path.setText(str(Path(chosen)))
            self._changed(at_once=True)

    def _format_changed(self) -> None:
        """The file's ending follows the kind of file."""

        path = typed_path(self.path.text()) or PurePath(self.path.text())
        if path.suffix.lower().removeprefix(".") in FORMATS:
            self.path.setText(str(path.with_suffix(f".{self.format.currentData()}")))
        self._changed(at_once=True)

    def _program_changed(self) -> None:
        self._name_for_program()
        self._changed()

    def _name_for_program(self) -> None:
        """Until a person writes a name, it is the playlist's own: as it is for JRiver, and without
        the characters no file name can hold for the others."""

        chosen, name = self._chosen(), self._item.playlist.name
        if chosen is not None and self.name.text() in {name, _file_name(name)}:
            self.name.setText(name if chosen["program"] == _JRIVER else _file_name(name))

    def _target(self) -> Document | None:
        """Where the playlist goes, as the operation names it. None: something is missing."""

        if self._kind == "file":
            ending = str(self.format.currentData())
            path = typed_path(self.path.text())
            if path is None or path.suffix.lower() != f".{ending}":
                return None
            export: Document = {"program": "file", "format": ending, "path": str(path)}
            if self.missing_choice.value() == "keep":
                export["keep_missing"] = True
            return export
        chosen = self._chosen()
        if chosen is None or chosen["blocked"] is not None or not self.name.text().strip():
            return None
        wanted: Document = {"program": chosen["program"], "name": self.name.text().strip()}
        if chosen["program"] == _JRIVER:
            return wanted
        where = "device" if chosen["program"] == _KODI else "folder"
        if self.missing_choice.value() == "keep":
            wanted["keep_missing"] = True
        return {**wanted, where: chosen[where]}

    def _chosen(self) -> Document | None:
        number = self.program.currentData()
        return None if number is None else self._targets[int(number)]

    def _wanted(self) -> object:
        return (self._target(), self.order.value())

    def _changed(self, *, at_once: bool = False) -> None:
        """Another place, kind or order: what the window said before is no longer about it."""

        self._looked, self._looked_at, self._refused = None, None, None
        self._timer.start(0 if at_once else self._timer.interval())
        self._show()

    # Looking and writing --------------------------------------------------------------------------
    def _start(self, phase: str, work: Callable[[PlaylistClient], object]) -> None:
        if window_closing(self):
            return
        catalog, factory = current_catalog(), self._factory
        stop = self._stop = Stop()

        def run(progress: Progress) -> object:
            with using_catalog(catalog):
                service = factory()
                require_writer(service, words.LISTS_WRITER_CHANGED)
                return work(PlaylistClient(service, progress, stop))

        self._runner.start(phase, run)
        self._show()

    def _look(self) -> None:
        target = self._target()
        if self.written is not None or self._runner.busy or target is None:
            return  # a look that still runs is followed by one at what is chosen now
        wanted, playlist = self._wanted(), self._item.playlist
        order = self._item.order if self.order.value() == _NEW else None
        self._start("look", lambda client: (wanted, client.look(playlist, order, target)))

    def _write(self) -> None:
        looked = self._looked
        if looked is None or self._looked_at != self._wanted():
            return
        waiting = words.LISTS_WAIT() if self._runner.busy else ""
        if report_blocker(waiting, self.status.setText):
            return
        self._refused = None
        self._start("write", lambda client: client.write(looked))

    def _finished(self, phase: str, result: Any) -> None:
        if phase == "write":
            if result["status"] in {"refused", "stopped"}:
                # Nothing was written: the choices stay open, and a new look makes the button ready
                # for a second try.
                self._looked, self._looked_at, self._refused = None, None, result
                self._look()
                self._show()
                return
            self.written = result
            self._show()
            self.close_button.setFocus()
            return
        wanted, looked = result
        if wanted != self._wanted():
            self._look()
            return
        self._looked, self._looked_at = looked, wanted
        self._show()

    def _failed(self, _phase: str, message: str) -> None:
        self._show()
        self.status.clear()
        self.outcome.show_outcome(message, "danger")

    # What the window says -------------------------------------------------------------------------
    def _show(self) -> None:
        writing = self._runner.phase == "write"
        written, looked = self.written, self._looked
        for field in (self.format, self.path, self.browse, self.program, self.name, self.order):
            field.setEnabled(not writing and written is None)
        ready = looked is not None and looked["status"] == "ready"
        self.missing_row.setVisible(bool(looked and looked.get("missing")) and written is None)
        self.missing_choice.setEnabled(not writing)
        self.write_button.setEnabled(ready and not self._runner.busy)
        somewhere = self._kind == "file" or bool(self._targets)
        self.write_button.setVisible(written is None and somewhere)
        self.close_button.setEnabled(not writing)
        chosen = self._chosen() if self._kind == "program" else None
        missing = self._kind == "program" and (chosen is None or chosen["blocked"] is not None)
        self.settings_button.setVisible(missing and written is None)
        self.outcome.hide()
        self.warning.clear()
        self._show_left([])
        if written is not None:
            self._show_written(written)
        elif writing:
            self.status.setText(words.LISTS_COPY_SAVING())
        elif missing:
            said = words.LISTS_COPY_NONE() if chosen is None else notice_text(chosen["blocked"])
            self.status.setText(said)
        elif self._target() is None:
            self.status.setText(
                words.LISTS_COPY_BAD_PATH(ending=self.format.currentData())
                if self._kind == "file"
                else ""
            )
        elif looked is None:
            # After a look or a write that gave nothing, the card says why.
            waiting = self._runner.busy or self._timer.isActive()
            self.status.setText(words.LISTS_COPY_WORKING() if waiting else "")
        else:
            self._show_looked(looked)
        if self._refused is not None and (looked is None or ready):
            if ready:
                self.status.clear()  # "All songs go along" would read as done
            self._show_refused(self._refused)
        self.warning.setVisible(bool(self.warning.text()))
        if self._kind == "file":
            replaces = written is None and looked is not None and looked.get("replaces") is not None
            save = words.LISTS_FILE_REPLACE_BUTTON if replaces else words.LISTS_FILE_SAVE
            self.write_button.setText(save())

    def _show_looked(self, looked: Mapping[str, Any]) -> None:
        if looked["status"] != "ready":
            blocked = looked.get("blocked")
            self.status.clear()
            self.outcome.show_outcome(
                words.LISTS_CANCELLED() if blocked is None else notice_text(blocked),
                "neutral" if blocked is None else "danger",
            )
            self._show_left(looked["left_out"])
            return
        self._show_count(looked)
        parts = []
        if looked.get("waiting_song"):
            parts.append(words.LISTS_COPY_WAITING())
        if looked["program"] == _JRIVER:
            parts.append(words.LISTS_COPY_FILLS(name=looked["copy_name"]))
        elif self._kind == "program":
            parts.append(words.LISTS_COPY_GOES_TO(path=looked["path"]))
        if looked["replaces"] is not None:
            replace = words.LISTS_FILE_REPLACE if self._kind == "file" else words.LISTS_COPY_REPLACE
            parts.append(replace())
        if titles := int(looked.get("titles_changed", 0)):
            parts.append(words.LISTS_COPY_TITLES(n=titles))
        self.warning.setText("\n".join(parts))

    def _show_count(self, found: Mapping[str, Any]) -> None:
        done, left = int(found["written"]), found["left_out"]
        warnings = found.get("warnings", [])
        names_files = self._kind == "program" and found["program"] != _JRIVER
        if names_files or found.get("missing"):
            self.status.setText(
                words.LISTS_REFERENCES(written=str(done), total=str(done + len(left)))
            )
            self._show_left([*warnings, *left])
            return
        if warnings:
            self.status.setText(words.LISTS_COPY_CHECK(done=done, total=done + len(left)))
            self._show_left([*warnings, *left])
            return
        self.status.setText(
            words.LISTS_COPY_SOME_IN(done=done, total=done + len(left))
            if left
            else words.LISTS_COPY_ALL_IN(n=done)
        )
        self._show_left(left)

    def _show_left(self, songs: Sequence[Mapping[str, Any]]) -> None:
        self.left.clear()
        for song in songs:
            code = str(song["reason"])
            reason = (
                words.LISTS_COPY_MISSING
                if code == "missing"
                else _REASONS.get(code) or _WARNINGS.get(code)
            )
            self.left.addItem(
                words.LISTS_COPY_LINE(
                    place=song["place"],
                    song=str(song.get("path") or song_line(song)),
                    reason=str(song["message"]) if reason is None else reason(),
                )
            )
        self.left.setVisible(bool(songs))

    def _show_written(self, written: Mapping[str, Any]) -> None:
        self.status.clear()
        if written["status"] == LOST:
            text = " ".join((words.LISTS_COPY_LOST(), str(written["message"])))
            self.outcome.show_outcome(text, "danger")
            return
        if written["status"] != "applied":
            self._show_refused(written)
            return
        done = (
            words.LISTS_COPY_MADE(path=written["path"])
            if self._kind == "file"
            else words.LISTS_COPY_WRITTEN(program=self.program.currentText())
        )
        lines = [done, words.LISTS_COPY_READ_BACK()]
        if self._kind == "program":
            if written["program"] == "navidrome":
                lines.append(words.LISTS_COPY_SCAN())
            lines.append(words.LISTS_COPY_UNDO())
        elif written.get("change_id"):
            lines.append(words.LISTS_COPY_RESTORE())
        # Songs that stayed behind are said again: the file is not the whole playlist.
        self._show_count(written)
        whole = not written["left_out"] and not written.get("warnings")
        self.outcome.show_outcome("\n".join(lines), "ok" if whole else "neutral")

    def _show_refused(self, written: Mapping[str, Any]) -> None:
        said = (playlist_words(str(written.get(part) or "")) for part in ("message", "help"))
        self.outcome.show_outcome(
            " ".join(part for part in said if part),
            "neutral" if written["status"] == "stopped" else "danger",
        )

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.WindowActivate:
            self._look_again()
        return super().event(event)

    def _look_again(self) -> None:
        """Back in this window: what stood in the way (a folder, a drive) may be there now."""

        looked = self._looked
        waiting = self._timer.isActive() or self._runner.busy
        if not waiting and (looked is None or looked["status"] != "ready"):
            self._look()

    # Leaving --------------------------------------------------------------------------------------
    @property
    def writing(self) -> bool:
        return self._runner.phase == "write"

    def _open_settings(self) -> None:
        chosen = self._chosen()
        program = _KODI if chosen is None else str(chosen["program"])
        self.reject()
        self.settings_requested.emit(f"media_server_{program}")

    def reject(self) -> None:
        """A write ends first: the window says what became of the file."""

        if not self.writing:
            self._timer.stop()
            self._stop.asked.set()
            # The look goes on without this window: a thread that still runs must not be deleted
            # together with it.
            self._runner.leave_read()
            super().reject()

    def shutdown(self) -> bool:
        """Before the window is deleted. True when nothing of it runs any more."""

        self._timer.stop()
        self._stop.closing.set()
        return self._runner.close()


class _NameDialog(QDialog):
    def __init__(self, parent: QWidget, name: str) -> None:
        super().__init__(parent)
        self.setObjectName("playlistNameDialog")
        self.setWindowTitle(words.LISTS_NAME_TITLE())
        self.setMinimumWidth(400)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(12)
        self.name = QLineEdit(words.LISTS_NAME_START(name=name))
        self.name.setMaxLength(120)
        self.name.selectAll()
        _part(column, words.LISTS_NAME_LABEL(), self.name)
        column.addWidget(note(words.LISTS_NAME_NOTE(name=name)))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.cancel_button = QPushButton(words.CANCEL())
        self.cancel_button.setProperty("actionIcon", "none")
        self.cancel_button.clicked.connect(self.reject)
        self.go_button = QPushButton(words.LISTS_NAME_BUTTON())
        self.go_button.setProperty("actionIcon", "none")
        self.go_button.setProperty("kind", "primary")
        self.go_button.setDefault(True)
        self.go_button.clicked.connect(self.accept)
        self.name.textChanged.connect(lambda text: self.go_button.setEnabled(bool(text.strip())))
        row.addStretch(1)
        row.addWidget(self.cancel_button)
        row.addWidget(self.go_button)
        column.addLayout(row)


def ask_copy_name(parent: QWidget, name: str) -> str | None:
    """The name of the new playlist. None: the person changed their mind."""

    dialog = _NameDialog(parent, name)
    try:
        if not accepted(dialog):
            return None
        return dialog.name.text().strip()
    finally:
        dialog.deleteLater()


def _part(
    column: QVBoxLayout, caption: str, field: QWidget, named: QWidget | None = None
) -> QWidget:
    """A field under its caption. ``named``: the widget that takes the keys."""

    part = QWidget()
    part.setObjectName("toolPageWhyBody")  # it has no background of its own
    inside = QVBoxLayout(part)
    inside.setContentsMargins(0, 0, 0, 0)
    inside.setSpacing(4)
    label = QLabel(caption)
    label.setBuddy(named or field)
    (named or field).setAccessibleName(caption)
    inside.addWidget(label)
    inside.addWidget(field)
    column.addWidget(part)
    return part


__all__ = [
    "FORMATS",
    "LOOK_DELAY_MS",
    "PlaylistCopyDialog",
    "ask_copy_name",
    "program_name",
]
