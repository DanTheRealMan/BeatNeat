"""Tools > Audio files > Split albums into songs (0.9.13).

The page looks for long FLAC and WAV files with a cue sheet, or opens one that the person names. The
album stands below the list as it would be split, and every change there is looked at again. One
question, then the songs are written, all or none. Undo is on the page and in Activity.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any, ClassVar, Final

from PySide6.QtCore import (
    QDir,
    QItemSelection,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.db.left_out_files import GONE
from beatneat.messages import Message
from beatneat.ui import messages_tools_shared as shared
from beatneat.ui import messages_tools_split as words
from beatneat.ui.audio_tool_page import AudioToolPage
from beatneat.ui.charts import format_duration
from beatneat.ui.job_choices import confirm_run_cancel
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.split_album_calls import (
    EXECUTE,
    FIND,
    PREVIEW,
    UNDO,
    Document,
    RunFollower,
    ServiceCalls,
    run_error,
)
from beatneat.ui.split_album_editor import SplitAlbumEditor, fit_rows
from beatneat.ui.split_album_words import (
    original_said,
    split_reason,
    split_undo_spec,
    split_undone,
)
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.tool_header import PAGE_TOUCHES
from beatneat.ui.tool_server_service import ToolService
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.tool_steps import PAGE_APPLY, PAGE_CHECK, PAGE_DONE, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.whole_check_tool import with_gone
from beatneat.ui.window_jobs import JobControls
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_access_question import WriteBlocked
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

HELP_TOPIC: Final = "split-albums"
# A change is looked at when the person stops typing for a moment.
_LOOK_DELAY_MS: Final = 400
_MOST_VISIBLE_ALBUMS: Final = 8
_HEADINGS: Final[tuple[Message, ...]] = (
    words.SPLIT_ALBUM_ARTIST,
    words.SPLIT_ALBUM,
    words.SPLIT_LENGTH,
    words.SPLIT_SONGS,
    words.SPLIT_FILE_COLUMN,
    words.SPLIT_STATE,
)
_WIDTHS: Final = (160, 200, 70, 60, 220, 240)
_FIT: Final = TableFit(
    elastic={0: 8, 1: 10, 4: 10, 5: 10}, weights={0: 160, 1: 200, 4: 220, 5: 240}
)


class _Albums(TextTableModel):
    """What the search found."""

    right_aligned_columns: ClassVar[frozenset[int]] = frozenset({2, 3})

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.rows: list[Document] = []

    def replace(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.beginResetModel()
        self.rows = [dict(row) for row in rows]
        self.endResetModel()

    def mark(self, path: str, split_run_id: str | None) -> None:
        """This file was split, or its split was taken back."""

        for at, row in enumerate(self.rows):
            if row["path"] == path and row.get("split_run_id") != split_run_id:
                row["split_run_id"] = split_run_id
                last = len(_HEADINGS) - 1
                self.dataChanged.emit(self.index(at, last), self.index(at, last))

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(_HEADINGS)

    def text_for_paint(self, row: int, column: int) -> str:
        found = self.rows[row]
        if column == 0:
            return str(found.get("artist") or "")
        if column == 1:
            return str(found.get("album") or "")
        if column == 2:
            seconds = found.get("seconds")
            return "" if seconds is None else format_duration(seconds)
        if column == 3:
            return str(found.get("song_count") or "")
        if column == 4:
            return PureWindowsPath(str(found["path"])).name
        if found.get("reason"):
            return split_reason(str(found["reason"]))
        return words.SPLIT_WAS() if found.get("split_run_id") else words.SPLIT_CAN()

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text_for_paint(index.row(), index.column())
        if role == Qt.ItemDataRole.ToolTipRole:
            path = str(self.rows[index.row()]["path"])
            return path if index.column() == 4 else self.text_for_paint(index.row(), index.column())
        if (
            role == Qt.ItemDataRole.TextAlignmentRole
            and index.column() in self.right_aligned_columns
        ):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADINGS[section]()
        return None


class SplitAlbumPage(AudioToolPage):
    """The page. Its long steps are runs of BeatNeat; it only follows them."""

    key: ClassVar[str] = "split_album"
    # Files were written or taken back.
    wrote = Signal()
    activity_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        write_blocked: WriteBlocked | None = None,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(
            words.SPLIT_TITLE(),
            HELP_TOPIC,
            description=words.SPLIT_SUBTITLE(),
            touches=PAGE_TOUCHES["split_album"],
            writing=lambda: self._follower.kind in {EXECUTE, UNDO},
            running=lambda: self._follower.busy,
            write_blocked=write_blocked,
        )
        self.setObjectName("splitAlbumPage")
        self._confirm = confirm
        self._closed = False
        self._found: Document | None = None
        # Whether what the editor shows is what the person has typed, so it can be written.
        self._current = False
        self._done = False
        calls = ServiceCalls(service_factory)
        self._calls = calls
        self._follower = RunFollower(self, calls)
        self._follower.moved.connect(self._moved)
        self._follower.ended.connect(self._ended)
        self._follower.refused.connect(self._refused)
        self._reader = TaskRunner(self, asked=False)
        self._reader.succeeded.connect(self._looked)
        self._reader.failed.connect(self._not_looked)
        self._look_timer = QTimer(self)
        self._look_timer.setSingleShot(True)
        self._look_timer.setInterval(_LOOK_DELAY_MS)
        self._look_timer.timeout.connect(self._look)
        # Each look keeps its confirmation for an hour, so it needs writing as Apply does.
        self.check_writes = True

        self.add_scope(self._scope_row())
        body = QWidget()
        body.setObjectName("splitAlbumBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.table = self._table(session_factory)
        column.addWidget(self.table)
        self.editor = SplitAlbumEditor()
        self.editor.changed.connect(self._typed)
        self.editor.hide()
        column.addWidget(self.editor)
        column.addStretch(1)
        self.set_body(body)

        self.job = OperationRunJob(
            self.key,
            words.SPLIT_TITLE(),
            pause=self.run_line.pause_button,
            continue_=self.run_line.continue_button,
            cancel=self.run_line.cancel_button,
            send_cancel=self._send_cancel,
            unit="files",
        )
        self.job.controls = JobControls(stop=True)
        self.summary.check_button.setText(words.SPLIT_FIND())
        self.on_write(
            self.summary.check_button, "look for albums", self.search, self.folder_edit.text
        )
        self.on_write(self.bar.apply_button, "split this album", self.apply, self._shown)
        self.on_write(self.bar.undo_button, "undo this change", self.undo, self._split)
        self.bar.undo_button.setText(words.SPLIT_UNDO())
        self.run_line.cancel_button.clicked.connect(self.cancel)
        self.shown.connect(self._shown_again)
        self._update()

    def _scope_row(self) -> QWidget:
        part = QWidget()
        row = WrappingRowLayout(part)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        label = QLabel(words.SPLIT_WHERE())
        self.folder_edit = QLineEdit()
        self.folder_edit.setObjectName("splitAlbumWhere")
        self.folder_edit.setAccessibleName(words.SPLIT_WHERE())
        self.folder_edit.setPlaceholderText(words.SPLIT_LIBRARY())
        self.folder_edit.setMinimumWidth(320)
        self.folder_edit.setClearButtonEnabled(True)
        label.setBuddy(self.folder_edit)
        self.browse_button = _button("splitAlbumBrowse", words.SPLIT_BROWSE())
        self.browse_button.setAccessibleName(words.SPLIT_FOLDER_CHOOSE())
        self.browse_button.clicked.connect(self._choose_folder)
        self.file_button = _button("splitAlbumFile", words.SPLIT_FILE())
        self.file_button.clicked.connect(self._choose_file)
        for widget in (label, self.folder_edit, self.browse_button, self.file_button):
            row.addWidget(widget)
        return part

    def _table(self, session_factory: SessionFactory | None) -> QTableView:
        table = QTableView()
        table.setObjectName("splitAlbumFound")
        table.setAccessibleName(words.SPLIT_ALBUMS())
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(max(28, table.fontMetrics().height() + 12))
        self.albums = _Albums(table)
        table.setModel(self.albums)
        for column, width in enumerate(_WIDTHS):
            table.setColumnWidth(column, width)
        fit_table(table, _FIT, default_widths=_WIDTHS)
        remember_table_layout(
            table,
            session_factory,
            "split-albums-found",
            column_ids=tuple(heading.text for heading in _HEADINGS),
        )
        table.selectionModel().selectionChanged.connect(self._album_chosen)
        table.hide()
        return table

    # Where to look -----------------------------------------------------------------------------

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, words.SPLIT_FOLDER_CHOOSE(), self.folder_edit.text().strip()
        )
        if folder:
            self.folder_edit.setText(QDir.toNativeSeparators(folder))

    def _choose_file(self) -> None:
        start = self.folder_edit.text().strip()
        path, _kind = QFileDialog.getOpenFileName(
            self, words.SPLIT_FILE(), start, f"{words.SPLIT_FILES()} (*.flac *.wav)"
        )
        if path:
            self.open_file(Path(QDir.toNativeSeparators(path)))

    def open_file(self, path: Path) -> None:
        """Show this file's album, from the button, a list or the Library."""

        if self._follower.busy:
            return
        self.say("")
        self._done = False
        self.editor.open_album(str(path))
        self.editor.show()
        self._typed(now=True)

    def open_selection(self, paths: Sequence[Path]) -> None:
        """The songs that were chosen in Library. Only one album can be open."""

        if len(paths) == 1:
            self.open_file(paths[0])
        elif not self._follower.busy:
            self.say(words.SPLIT_ONE_FILE(), "neutral")

    def search(self) -> None:
        folder = self.folder_edit.text().strip()
        self.say("")
        self._done = False
        self._follow(FIND, {"folder": folder} if folder else {})

    @Slot(QItemSelection, QItemSelection)
    def _album_chosen(self, _now: object = None, _before: object = None) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows and not self._follower.busy:
            path = str(self.albums.rows[rows[0].row()]["path"])
            if path != self.editor.path or self.editor.isHidden():
                self.open_file(Path(path))

    # The album that is open --------------------------------------------------------------------

    def _shown(self) -> object:
        """What Apply writes: it is asked again when this changed while writing was asked for."""

        return self.editor.document.get("confirmation_id")

    def _split(self) -> str | None:
        """The split of this file that can be taken back."""

        return self.editor.document.get("split_run_id") or None

    @Slot()
    def _typed(self, *, now: bool = False) -> None:
        self._current = False
        if now:
            self._look()
        else:
            self._look_timer.start()
        self._update()

    @Slot()
    def _look(self) -> None:
        """Read the album with what the person typed. Only the newest answer counts."""

        self._look_timer.stop()
        if self._closed or not self.editor.path:
            return
        if self.write_refused("look at this album", self._look, words.SPLIT_FILE()):
            return
        self._reader.replace_when_idle(self._read)
        self._update()

    def _read(self) -> None:
        request = self.editor.request()
        self._reader.start(
            "look", self._calls.work(lambda service: service.invoke(PREVIEW, request))
        )

    @Slot(str, object)
    def _looked(self, _phase: str, outcome: object) -> None:
        if self._closed:
            return
        document = self._calls.answer(outcome)
        if document.get("path") != self.editor.path or self._look_timer.isActive():
            return
        self._current = True
        self.editor.show_preview(document)
        self.albums.mark(self.editor.path, self._split())
        self.fit_body.start()
        self._update()

    @Slot(str, str)
    def _not_looked(self, _phase: str, message: str) -> None:
        if not self._closed:
            self.editor.set_reason(split_reason(message))
            self.fit_body.start()
            self._update()

    @Slot()
    def _shown_again(self) -> None:
        """Settings, the folder or Activity may have changed something meanwhile."""

        if self.editor.path and not self._follower.busy and self._current:
            self._typed(now=True)

    # Writing -------------------------------------------------------------------------------------

    def apply(self) -> None:
        document = self.editor.document
        if not self._ready() or not self._confirm(self, _question(document)):
            return
        if self._ready() and document is self.editor.document:
            self._done = False
            self.say("")
            self._follow(EXECUTE, {"confirmation_id": document["confirmation_id"]})

    def undo(self) -> None:
        split = self._split()
        if split is None or self._follower.busy:
            return
        songs = [(PureWindowsPath(path).name, path) for path in self.editor.document["split_songs"]]
        question = split_undo_spec(
            songs,
            scope=self.editor.path,
            plex_playlist_songs=self.editor.document.get("plex_playlist_songs"),
        )
        if self._confirm(self, question):
            self.say("")
            self._follow(UNDO, {"run_id": split})

    def _ready(self) -> bool:
        return (
            self._current
            and not self._follower.busy
            and bool(self.editor.document.get("confirmation_id"))
        )

    # Runs ----------------------------------------------------------------------------------------

    def _follow(self, operation: str, arguments: Mapping[str, Any]) -> None:
        self._look_timer.stop()
        if self._follower.start(operation, arguments):
            self._name_step(operation)
            self._update()

    def _name_step(self, operation: str) -> None:
        title, note = {
            FIND: (words.SPLIT_FINDING, words.SPLIT_FIND_NOTE),
            EXECUTE: (words.SPLIT_WRITING, words.SPLIT_WRITING_NOTE),
            UNDO: (words.SPLIT_UNDOING, None),
        }[operation]
        self.run_line.set_step(
            title(), "" if note is None else note(), writes=operation in {EXECUTE, UNDO}
        )
        self.run_line.progress_bar.setRange(0, 0)
        self.run_line.progress_label.setText("")

    def cancel(self) -> None:
        """The page's own button asks first."""

        run = self._follower.run
        if self._follower.busy and confirm_run_cancel(
            self, words.SPLIT_TITLE(), run, unit="files", writes_files=False
        ):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._follower.cancel()
        self.run_line.cancel_button.setEnabled(False)

    @Slot(object)
    def _moved(self, run: object) -> None:
        if not isinstance(run, Mapping):
            return
        self.job.update(run)
        progress = run.get("progress") or {}
        total = int(progress.get("total") or 0)
        self.run_line.progress_bar.setRange(0, total)
        self.run_line.progress_bar.setValue(min(total, int(progress.get("done") or 0)))
        self.run_line.follow_job(self.job, "")
        self._show_buttons()

    @Slot(str, object)
    def _ended(self, kind: str, run: object) -> None:
        document: Document = dict(run) if isinstance(run, Mapping) else {}
        self.job.update({})
        result = document.get("result") or {}
        status = str(document.get("status") or "")
        if kind == FIND:
            self._found_albums(result, status, run_error(document))
        elif kind == EXECUTE:
            self._written(result, status, run_error(document))
        else:
            self._taken_back(result, status, run_error(document))
        self._update()
        self.focus_result()

    @Slot(str, str)
    def _refused(self, _kind: str, message: str) -> None:
        self.job.update({})
        self.say(split_reason(message), "danger")
        self._look_again()
        self._update()
        self.focus_result()

    def _found_albums(self, result: Mapping[str, Any], status: str, error: str) -> None:
        if status not in {"completed", "cancelled", "paused"} or "items" not in result:
            if status != "cancelled":
                self.say(split_reason(error) or words.SPLIT_PAUSED_SEARCH(), "danger")
            return
        self._found = dict(result)
        self.albums.replace(result["items"])
        fit_rows(self.table, len(result["items"]), _MOST_VISIBLE_ALBUMS)
        self.table.setVisible(bool(result["items"]))
        self.fit_body.start()

    def _written(self, result: Mapping[str, Any], status: str, error: str) -> None:
        if status == "completed" and result.get("split_run_id"):
            self._done = True
            became, as_asked = original_said(result.get("original") or {})
            said = [words.SPLIT_DONE(n=int(result["completed_count"])), became]
            tone: Tone = "ok" if as_asked else "neutral"
            self.say(" ".join(filter(None, said)), tone, self._to_activity())
            self.wrote.emit()
        elif status == "cancelled" or (status == "completed" and result.get("stopped")):
            self.say(words.SPLIT_CANCELLED(), "neutral")
        elif error:
            self.say(split_reason(error), "danger", self._to_activity())
        else:
            self.say(words.SPLIT_INTERRUPTED(), "danger", self._to_activity())
        self._look_again()

    def _taken_back(self, result: Mapping[str, Any], status: str, error: str) -> None:
        self._done = False
        if "items" in result or status == "cancelled":
            total = len(self.editor.document.get("split_songs") or ())
            undone = split_undone({"total": total, **result})
            self.say(undone.words, "danger" if undone.left else "ok", self._to_activity())
            if undone.back:
                self.wrote.emit()
        else:
            self.say(
                split_reason(error) or words.SPLIT_INTERRUPTED(), "danger", self._to_activity()
            )
        self._look_again()

    def _to_activity(self) -> tuple[tuple[str, Callable[[], object]], ...]:
        return ((words.SPLIT_ACTIVITY(), self.activity_requested.emit),)

    def _look_again(self) -> None:
        """The album as it is now: a confirmation counts once."""

        self._current = False
        if self.editor.path:
            self._look()

    # What the page shows -----------------------------------------------------------------------

    def _update(self) -> None:
        busy, open_ = self._follower.busy, bool(self.editor.path)
        self.run_line.setVisible(busy)
        self.summary.setVisible(not busy)
        for widget in (self.scope, self.table, self.editor):
            widget.setEnabled(not busy)
        self._show_buttons()
        self._show_summary()
        self._show_bar(open_)
        kind = self._follower.kind
        if kind == FIND:
            step = PAGE_CHECK
        elif kind:
            step = PAGE_APPLY
        elif self._done:
            step = PAGE_DONE
        elif open_ or self._found is not None:
            step = PAGE_REVIEW
        else:
            step = PAGE_SCOPE
        self.steps.set_current(step)
        self.focus_later()

    def _show_buttons(self) -> None:
        line = self.run_line
        for button in (line.pause_button, line.continue_button):
            button.setEnabled(False)
            button.hide()
        line.cancel_button.setVisible(self._follower.busy)
        line.cancel_button.setEnabled(self._follower.busy and not self._follower.cancelling)

    def _show_summary(self) -> None:
        found = self._found
        if found is None:
            self.summary.headline_label.setText(words.SPLIT_NOT_LOOKED())
            self.summary.note_label.setText(words.SPLIT_FIND_NOTE())
            return
        self.summary.headline_label.setText(words.SPLIT_READY(n=int(found["ready_count"])))
        notes = []
        if refused := int(found["refused_count"]):
            notes.append(words.SPLIT_REFUSED(n=refused))
        if without := int(found["without_sheet_count"]):
            notes.append(words.SPLIT_WITHOUT(n=without))
        if away := int(found["out_of_reach_count"]):
            notes.append(shared.TOOL_PAGE_UNREAD_UNREACHABLE(n=away))
        if found.get("stopped"):
            notes.append(
                words.SPLIT_PART(done=int(found["completed_count"]), total=int(found["total"]))
            )
        self.summary.note_label.setText(with_gone(" · ".join(notes), {GONE: found["gone_count"]}))

    def _show_bar(self, open_: bool) -> None:
        document = self.editor.document
        count = len(document.get("songs") or ()) if open_ else 0
        ready = self._ready()
        if ready:
            why = words.SPLIT_BUTTON_NOTE()
        elif not open_:
            why = words.SPLIT_CHOOSE()
        elif not self.editor.reason_label.isHidden():
            why = self.editor.reason_label.text()
        elif self._current and self._split():
            why = ""
        else:
            why = words.SPLIT_WAITS()
        self.bar.set_selection(PureWindowsPath(self.editor.path).name if open_ else "")
        self.bar.set_apply(
            words.SPLIT_APPLY(n=count) if count else words.SPLIT_APPLY_NONE(), why, enabled=ready
        )
        can_undo = open_ and self._split() is not None and not self._follower.busy
        self.bar.done.setVisible(can_undo)
        self.bar.undo_button.setEnabled(can_undo)

    def shutdown(self) -> None:
        """The window closes: stop asking. A run keeps its place."""

        self._closed = True
        self.job.update({})
        self._look_timer.stop()
        self._follower.close()
        self._reader.close()


def _question(document: Mapping[str, Any]) -> WriteConfirmationSpec:
    """The one question, with exactly the songs that are written."""

    songs = document["songs"]
    moves = bool((document.get("move_original") or {}).get("chosen"))
    steps = [words.SPLIT_ASK_CUT(), words.SPLIT_ASK_PROVE(), words.SPLIT_ASK_PLACE()]
    if moves:
        steps.append(words.SPLIT_ASK_MOVE())
    return WriteConfirmationSpec(
        title=words.SPLIT_ASK_TITLE(n=len(songs)),
        summary=words.SPLIT_ASK_SUMMARY(),
        rows=tuple(
            ChangeRow(
                f"{song['number']}. {song['title']}",
                words.SPLIT_ASK_FIELD(),
                None,
                str(song["file_name"]),
                str(song["target"]),
                kind="names",
                file=str(song["target"]),
            )
            for song in songs
        ),
        steps=tuple(steps),
        confirm_label=words.SPLIT_CONFIRM(n=len(songs)),
        unchanged=() if moves else (words.SPLIT_ASK_STAYS(),),
        reversibility=words.SPLIT_ASK_UNDO(),
        can_undo=True,
        scope=str(document["path"]),
    )


def _button(name: str, text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("actionIcon", "none")
    return button


__all__ = ["HELP_TOPIC", "SplitAlbumPage"]
