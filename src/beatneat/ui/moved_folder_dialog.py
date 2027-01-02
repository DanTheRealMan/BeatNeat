"""Music folder moved: compare both places, show what changes, take over (0.9.13).

Settings and Home open this window. What it shows is the preview: the songs that stay out, the
folders and settings that change, and what the person has to do elsewhere. Its one button is the
confirmation of exactly that. The comparison and the takeover are operation runs, so they go on
while the window is closed, and Activity shows them too.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application import moved_folder_steps as steps
from beatneat.ui import messages_moved_folder as words
from beatneat.ui import review_messages as review_words
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.operation_run_job import (
    OperationCall,
    OperationRunJob,
    ServerFactory,
    ServiceFactory,
)
from beatneat.ui.playlist_builder_parts import heading, note, shrinking
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.tool_status_line import OutcomeCard, Tone
from beatneat.ui.window_text import format_bytes, format_duration
from beatneat.ui.write_access_question import SameClick

type Document = Mapping[str, Any]

FIND: Final = "library.moved_folder.find"
COMPARE: Final = "library.moved_folder.compare"
STATUS: Final = "library.moved_folder.status"
SONGS: Final = "library.moved_folder.songs"
TAKE_PREVIEW: Final = "library.moved_folder.takeover.preview"
TAKE: Final = "library.moved_folder.takeover.execute"
UNDO_PREVIEW: Final = "library.moved_folder.undo.preview"
UNDO: Final = "library.moved_folder.undo.execute"
JOB_KEY: Final = "moved_folder"
_NAMED: Final = 200
_DISCONNECTED: Final = ("unsure", "out_of_reach")
_WORTH_SAYING: Final = 3  # seconds in which nothing else can be changed
_STEPS: Final = {
    steps.LOOKING: words.MOVED_STEP_LOOKING,
    steps.COPYING: words.MOVED_STEP_COPYING,
    steps.CHECKING_COPY: words.MOVED_STEP_CHECKING,
    steps.TAKING: words.MOVED_STEP_TAKING,
    steps.RETURNING: words.MOVED_STEP_RETURNING,
}
_COUNTED: Final = (
    ("same", words.MOVED_SAME),
    ("changed", words.MOVED_CHANGED),
    ("missing", words.MOVED_GONE),
    ("unproven", words.MOVED_UNPROVEN),
    ("claimed", words.MOVED_CLAIMED),
)
_REASONS: Final = {
    "changed": words.MOVED_ROW_CHANGED,
    "missing": words.MOVED_ROW_MISSING,
    "unproven": words.MOVED_ROW_UNPROVEN,
    "claimed": words.MOVED_ROW_CLAIMED,
}


def _choose_folder(parent: QWidget, start: str) -> str:
    return QFileDialog.getExistingDirectory(parent, words.MOVED_CHOOSE(), start)


class MovedFolderDialog(QDialog):
    """Kept by the main window: closing it only hides it."""

    # The Library's places and some settings are different now.
    places_changed = Signal()

    def __init__(
        self,
        service_factory: ServiceFactory,
        *,
        server_factory: ServerFactory = lambda: None,
        refused: Callable[[str, Callable[[], None]], bool] = lambda _action, _retry: False,
        choose_folder: Callable[[QWidget, str], str] = _choose_folder,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._choose = choose_folder
        # 0.9.13: another program writes: the click asks who shall make the change.
        self._asks_first = refused
        self._missing: dict[str, Document] = {}
        self._move: Document | None = None
        self._plan: Document | None = None
        self._undo: Document | None = None
        self._left: list[Document] = []
        self._looking = False
        self._whole = 0.0  # seconds that the running step takes, as it was said before the click
        self._collections: ExitStack | None = None
        # The folders of the last comparison: only that one can go on.
        self._compared: tuple[str, str] = ("", "")
        # One short question at a time; the answers draw the window.
        self._asked: deque[tuple[str, dict[str, Any]]] = deque()
        self._call = OperationCall(self, service_factory, writes=False)
        self._call.succeeded.connect(self._answered)
        self._call.failed.connect(self._not_answered)
        self.job = OperationRunJob(
            self,
            service_factory,
            COMPARE,
            key=JOB_KEY,
            label=words.MOVED_TITLE(),
            unit="songs",
            server_factory=server_factory,
        )
        self.job.changed.connect(self._show_running)
        self.job.finished.connect(self._ended)
        self._build()
        self._show_all()

    # ---- making the window ----------------------------------------------------------------------
    def _build(self) -> None:
        self.setObjectName("movedFolderDialog")
        self.setWindowTitle(words.MOVED_TITLE())
        self.setMinimumWidth(560)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(12)
        title = QLabel(words.MOVED_TITLE())
        title.setProperty("typeStyle", "title")
        column.addWidget(title)
        column.addWidget(note(words.MOVED_NOTE()))

        self.old = shrinking(QComboBox())
        # A folder inside a library folder can have moved too: its place can be typed.
        self.old.setEditable(True)
        self.old.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.old.currentTextChanged.connect(lambda _text: self._old_chosen())
        self.new = QLineEdit()
        self.new.textChanged.connect(lambda _text: self._new_chosen())
        self.browse = QPushButton(words.MOVED_BROWSE())
        self.browse.setProperty("actionIcon", "none")
        self.browse.clicked.connect(self._browse)
        _under(column, words.MOVED_OLD(), self.old)
        _under(column, words.MOVED_NEW(), self.new, self.browse)
        self.hint = note()
        column.addWidget(self.hint)

        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.line = QLabel()
        self.line.setObjectName("movedFolderProgress")
        self.line.setTextFormat(Qt.TextFormat.PlainText)
        self.line.setWordWrap(True)
        self.pause = QPushButton(words.MOVED_PAUSE())
        self.pause.setProperty("actionIcon", "none")
        self.pause.clicked.connect(self.job.pause)
        self.cancel = QPushButton(words.MOVED_CANCEL())
        self.cancel.setProperty("actionIcon", "none")
        self.cancel.clicked.connect(self.job.cancel)
        running = QHBoxLayout()
        running.addWidget(self.line, 1)
        running.addWidget(self.pause)
        running.addWidget(self.cancel)
        column.addWidget(self.bar)
        column.addLayout(running)
        self.waits = note(words.MOVED_WAITS())
        self.waits.setObjectName("movedFolderWaits")
        column.addWidget(self.waits)

        self.outcome = OutcomeCard()
        self.outcome.close_button.hide()
        column.addWidget(self.outcome)
        self.counts = QLabel()
        self.counts.setObjectName("movedFolderCounts")
        self.counts.setTextFormat(Qt.TextFormat.PlainText)
        self.counts.setWordWrap(True)
        column.addWidget(self.counts)
        self.left_caption = heading(words.MOVED_LEFT())
        self.left = QListWidget()
        self.left.setAccessibleName(words.MOVED_LEFT())
        self.left.setWordWrap(True)
        self.left.setMaximumHeight(130)
        column.addWidget(self.left_caption)
        column.addWidget(self.left)
        self.what_caption = heading(words.MOVED_WHAT())
        self.what = note()
        self.after_caption = heading(words.MOVED_AFTERWARDS())
        self.after = note()
        for widget in (self.what_caption, self.what, self.after_caption, self.after):
            column.addWidget(widget)
        self.for_good = QCheckBox(words.MOVED_GONE_FOR_GOOD())
        self.for_good.toggled.connect(lambda _on: self._look_at_plan())
        column.addWidget(self.for_good)
        column.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.close_button = QPushButton(words.MOVED_CLOSE())
        self.undo_button = QPushButton(words.MOVED_UNDO())
        self.compare_button = QPushButton(words.MOVED_COMPARE())
        self.take_button = QPushButton()
        self.take_button.setObjectName("movedFolderTakeOver")
        for button in (
            self.close_button,
            self.undo_button,
            self.compare_button,
            self.take_button,
        ):
            button.setProperty("actionIcon", "none")
            button.setAutoDefault(False)
        set_kind(self.take_button, "primary")
        self.close_button.clicked.connect(self.close)
        self.undo_button.clicked.connect(self._take_back)
        self.compare_button.clicked.connect(self._compare)
        self.take_button.clicked.connect(self._take_over)
        row.addWidget(self.close_button)
        row.addStretch(1)
        row.addWidget(self.undo_button)
        row.addWidget(self.compare_button)
        row.addWidget(self.take_button)
        column.addLayout(row)

    # ---- opening --------------------------------------------------------------------------------
    def open_for(self, folders: Sequence[str], folder: str = "") -> None:
        """Show the window for the library folders of now; ``folder``: the one that is missing."""

        chosen = folder or self._old_folder()
        if not self.job.active:
            self.old.blockSignals(True)
            self.old.clear()
            self.old.addItems(list(folders))
            if chosen:
                self.old.setCurrentText(chosen)
            self.old.blockSignals(False)
            self._looking = True
            self._ask(FIND, {})
            self._ask(STATUS, {})
        self._show_all()
        self.show()
        self.raise_()
        self.activateWindow()

    def shutdown(self) -> None:
        self._asked.clear()
        self._call.shutdown()
        self.job.shutdown()
        self._collect_often(False)

    # ---- what is chosen -------------------------------------------------------------------------
    def _old_folder(self) -> str:
        return self.old.currentText().strip()

    def _new_folder(self) -> str:
        return self.new.text().strip()

    def _browse(self) -> None:
        if chosen := self._choose(self, self._new_folder()):
            self.new.setText(chosen)

    def _old_chosen(self) -> None:
        places = self._missing.get(self._old_folder(), {}).get("places") or ()
        self.new.setText(str(places[0]["folder"]) if places else "")
        self._forget()

    def _new_chosen(self) -> None:
        self._forget()

    def _forget(self) -> None:
        """Other folders: what the window said is no longer about them."""

        self._move = self._plan = self._undo = None
        self._left = []
        self.outcome.hide()
        self._show_all()

    # ---- the steps ------------------------------------------------------------------------------
    def _compare(self) -> None:
        if self._can_go_on():
            self.job.resume()
            return
        self._forget()
        self._compared = self._folders()
        old, new = self._compared
        self._start(COMPARE, {"old_folder": old, "new_folder": new})

    def _folders(self) -> tuple[str, str]:
        return self._old_folder(), self._new_folder()

    def _can_go_on(self) -> bool:
        return self.job.can_continue and self._compared == self._folders()

    def _take_over(self) -> None:
        plan = self._plan
        if plan is not None and plan["confirmation_id"]:
            again = SameClick(self._take_over, lambda: self._plan, words.MOVED_TITLE())
            if self._asks_first("take over the moved folder", again):
                return
            self._start(
                TAKE,
                {
                    "move_id": plan["move_id"],
                    "confirmation_id": plan["confirmation_id"],
                    "old_folder_is_gone": plan["old_folder_is_gone"],
                },
                plan["seconds"]["all"],
            )

    def _take_back(self) -> None:
        undo = self._undo
        if undo is not None and undo["confirmation_id"]:
            again = SameClick(self._take_back, lambda: self._undo, words.MOVED_TITLE())
            if self._asks_first("undo this change", again):
                return
            self._start(
                UNDO,
                {"move_id": undo["move_id"], "confirmation_id": undo["confirmation_id"]},
                undo["seconds"]["all"],
            )

    def _start(self, operation: str, arguments: dict[str, Any], whole: float = 0.0) -> bool:
        if self.job.active:
            return False
        self._whole = whole
        self.outcome.hide()
        self.job.operation = operation
        started = self.job.start(arguments)
        self._show_all()
        return started

    @Slot(object)
    def _ended(self, run: Any) -> None:
        state, result = run.get("status"), run.get("result") or {}
        step = self.job.operation
        if state == "completed" and not result.get("cancelled"):
            if step == COMPARE:
                self._move = result
                self._ask(SONGS, {"move_id": result["move_id"], "limit": _NAMED})
                self._look_at_plan()
            else:
                self._plan = self._undo = None
                if step == TAKE:
                    self._move = {**(self._move or {}), **result}
                    self._left = [
                        {"old_path": song["path"], "reason": song["reason"]}
                        for song in result["left_out_songs"][:_NAMED]
                    ]
                    said = [words.MOVED_TAKEN(n=result["taken"])]
                    if result["left_out"]:
                        said.append(words.MOVED_LEFT_OUT(n=result["left_out"]))
                    self._ask(UNDO_PREVIEW, {"move_id": result["move_id"]})
                else:
                    self._move, self._left = None, []
                    said = [words.MOVED_UNDONE()]
                self._say(" ".join(said), "ok")
                self.places_changed.emit()
        elif state in {"cancelled", "completed"}:
            stopped = words.MOVED_STOPPED if step == COMPARE else words.MOVED_NOT_DONE
            self._say(stopped(), "neutral")
        elif state in {"failed", "refused"} and step == TAKE:
            self._look_at_plan()
        elif state in {"failed", "refused"} and step == UNDO and self._move is not None:
            self._ask(UNDO_PREVIEW, {"move_id": self._move["move_id"]})
        self._show_all()

    def _look_at_plan(self) -> None:
        move = self._move
        if move is None or move.get("state") not in ("comparing", "compared"):
            return
        if self._plan is not None:
            self._plan = {**self._plan, "can_take_over": False}  # until the new one is here
            self._show_buttons()
        self._ask(
            TAKE_PREVIEW,
            {"move_id": move["move_id"], "old_folder_is_gone": self.for_good.isChecked()},
        )

    # ---- questions and answers ------------------------------------------------------------------
    def _ask(self, operation: str, arguments: dict[str, Any]) -> None:
        self._asked = deque(asked for asked in self._asked if asked[0] != operation)
        self._asked.append((operation, arguments))
        self._ask_next()

    def _ask_next(self) -> None:
        if self._asked and not self._call.busy:
            self._call.call(*self._asked.popleft())

    @Slot(str, object)
    def _answered(self, operation: str, answer: Any) -> None:
        if operation == FIND:
            self._looking = False
            self._show_missing(answer["folders"])
        elif operation == STATUS:
            self._show_earlier(answer["moves"])
        elif self._move is not None:
            if operation == SONGS:
                self._left = list(answer["songs"])
            elif answer.get("move_id") == self._move["move_id"]:
                if operation == TAKE_PREVIEW:
                    if self._plan is not None and self._plan["blockers"]:
                        self.outcome.hide()  # what stood in the way may be gone
                    self._plan = answer
                elif operation == UNDO_PREVIEW:
                    self._undo = answer
        self._show_all()
        self._ask_next()

    @Slot(str, str)
    def _not_answered(self, operation: str, message: str) -> None:
        if operation == FIND:
            self._looking = False
        self._say(message, "danger")
        self._show_all()
        self._ask_next()

    def _show_missing(self, folders: Sequence[Document]) -> None:
        self._missing = {str(folder["folder"]): folder for folder in folders}
        if self.job.active or self._move is not None or self._new_folder():
            return
        if self._missing and self._old_folder() not in self._missing:
            self.old.setCurrentText(next(iter(self._missing)))
        else:
            self._old_chosen()

    def _show_earlier(self, moves: Sequence[Document]) -> None:
        """Go on with an earlier comparison, or undo the newest takeover."""

        if self.job.active or self._move is not None:
            return
        old = self._old_folder().casefold()
        begun = next((move for move in moves if move["state"] in ("comparing", "compared")), None)
        if begun is not None and str(begun["old_folder"]).casefold() == old:
            self.new.setText(str(begun["new_folder"]))
            return
        taken = next((move for move in moves if move["state"] == "taken"), None)
        # A folder that is missing now comes first.
        if taken is not None and not self._missing and not self._new_folder():
            self._move = taken
            self._ask(UNDO_PREVIEW, {"move_id": taken["move_id"]})

    # ---- what the window says -------------------------------------------------------------------
    def reject(self) -> None:
        if self.isModal():
            return  # Cancel ends it at a safe point.
        super().reject()

    def _hold_the_main_window(self, held: bool) -> None:
        """While songs are taken over, or put back, nothing else is changed in BeatNeat: the
        database takes one long write then, and a click on another page would wait for it."""

        wanted = Qt.WindowModality.WindowModal if held else Qt.WindowModality.NonModal
        if self.windowModality() == wanted:
            return
        shown = self.isVisible()
        self.hide()  # Qt takes a new modality only while the window is hidden.
        self.setWindowModality(wanted)
        self.setVisible(shown)

    def _collect_often(self, wanted: bool) -> None:
        """Hundreds of thousands of songs are many objects. Collected often, no collection holds
        the window for long."""

        if wanted and self._collections is None:
            self._collections = ExitStack()
            self._collections.enter_context(long_lived_build())
        elif not wanted and self._collections is not None:
            self._collections.close()
            self._collections = None

    def _show_running(self) -> None:
        active = self.job.active
        self._collect_often(active)
        held = active and self.job.operation != COMPARE
        self._hold_the_main_window(held)
        self.close_button.setEnabled(not held)
        paused = self._can_go_on()
        self.bar.setVisible(active)
        self.pause.setVisible(active and self.job.operation == COMPARE)
        self.cancel.setVisible(active)
        self.line.setVisible(active or paused)
        self.waits.setVisible(held)
        if active or paused:
            progress = self.job.run.get("progress") or {}
            total = int(progress.get("total") or 0)
            self.bar.setRange(0, total)
            self.bar.setValue(int(progress.get("done") or 0))
            self.line.setText(self._held_line(progress) if held else self.job.line())
        elif self.job.error:
            # The run never started, or its answers stopped.
            self._say(self.job.error, "danger")
        for field in (self.old, self.new, self.browse, self.for_good):
            field.setEnabled(not active)
        self._show_buttons()

    def _held_line(self, progress: Document) -> str:
        """The step, how much is done, how long it still takes, and how long it runs already."""

        pace = self.job.job.progress
        step = _STEPS.get(str(progress.get("message") or ""), words.MOVED_STARTING)
        share = int(progress.get("done") or 0) / max(1, int(progress.get("total") or 0))
        left = _time_left(share, pace.active_seconds(), self._whole)
        return " · ".join(
            (
                step(),
                f"{pace.percent or 0}%",
                words.MOVED_TIME_LEFT(time=_time_words(left)),
                review_words.WORK_ELAPSED(n=_counted(pace.active_seconds())),
            )
        )

    def _show_buttons(self) -> None:
        active, move, plan = self.job.active, self._move, self._plan
        state = None if move is None else move.get("state")
        in_the_way = plan is not None and bool(plan["blockers"])
        self.compare_button.setVisible(state not in ("compared", "taken") or in_the_way)
        self.compare_button.setText(
            words.MOVED_CONTINUE() if self._can_go_on() else words.MOVED_COMPARE()
        )
        self.compare_button.setEnabled(
            not active and bool(self._old_folder()) and bool(self._new_folder())
        )
        self.take_button.setVisible(state == "compared")
        self.take_button.setText(words.MOVED_TAKE(n=0 if plan is None else int(plan["songs"])))
        self.take_button.setEnabled(not active and plan is not None and plan["can_take_over"])
        self.undo_button.setVisible(state == "taken" and self._undo is not None)
        self.undo_button.setEnabled(
            not active and self._undo is not None and bool(self._undo["can_undo"])
        )

    def _show_all(self) -> None:
        self._show_hint()
        self._show_result()
        self._show_plan()
        self._show_running()

    def _show_hint(self) -> None:
        said = []
        folder = self._missing.get(self._old_folder())
        if self._move is None:
            if self._looking:
                said.append(words.MOVED_LOOKING())
            elif folder is not None:
                if folder["may_be_disconnected"]:
                    said.append(words.MOVED_MAYBE_OFF())
                place = next(
                    (place for place in folder["places"] if place["folder"] == self._new_folder()),
                    None,
                )
                if place is not None:
                    said.append(
                        words.MOVED_FOUND(found=place["found"], looked_for=place["looked_for"])
                    )
                elif not folder["places"]:
                    said.append(words.MOVED_NOTHING_FOUND())
            elif not self._missing:
                said.append(words.MOVED_NONE_MISSING())
            said.append(words.MOVED_COMPARE_NOTE())
        elif self._move.get("state") == "taken" and self._undo is not None:
            said.append(words.MOVED_UNDO_NOTE(folder=self._undo["new_folder"]))
            if self._undo["can_undo"]:
                said.extend(_what_it_takes(self._undo))
            said.extend(self._undo["blockers"])
        self.hint.setText(" ".join(said))
        self.hint.setVisible(bool(said))

    def _show_result(self) -> None:
        move = self._move
        lines: list[str] = []
        if move is not None and move.get("state") in ("comparing", "compared"):
            counts = move.get("counts") or {}
            lines = [text(n=int(counts[name])) for name, text in _COUNTED if counts.get(name)]
            for name, text in (("extra", words.MOVED_EXTRA), ("links", words.MOVED_LINKS)):
                if move.get(name):
                    lines.append(text(n=int(move[name])))
        self.counts.setText("\n".join(lines))
        self.counts.setVisible(bool(lines))
        shown = self._left if move is not None else []
        self.left.clear()
        for song in shown:
            known = _REASONS.get(str(song.get("outcome")))
            reason = song.get("reason") if known is None else known()
            self.left.addItem(
                words.MOVED_ROW(song=song["old_path"], reason=reason)
                if reason
                else str(song["old_path"])
            )
        counts = {} if move is None else move.get("counts") or {}
        more = sum(int(counts.get(name) or 0) for name in _REASONS) - len(shown)
        if shown and more > 0:
            self.left.addItem(words.MOVED_ROWS_MORE(n=more))
        self.left.setVisible(bool(shown))
        self.left_caption.setVisible(bool(shown))

    def _show_plan(self) -> None:
        plan = self._plan
        changes: list[str] = []
        notes: list[str] = []
        if plan is not None:
            changes = [
                words.MOVED_CHANGE(before=row["before"], after=row["after"])
                for row in plan["saved_folders"]
                if row["before"]
            ]
            if plan["settings"]:
                changes.append(words.MOVED_SETTINGS(n=len(plan["settings"])))
        # What the person has to do elsewhere stays in view after the takeover.
        if (told := plan or self._move) is not None:
            notes = [
                *([] if plan is None or plan["blockers"] else _what_it_takes(plan)),
                *(told.get("notes") or ()),
                *(row["text"] for row in told.get("elsewhere") or ()),
            ]
        self.what.setText("\n".join(changes))
        self.after.setText("\n".join(notes))
        for widget in (self.what_caption, self.what):
            widget.setVisible(bool(changes))
        for widget in (self.after_caption, self.after):
            widget.setVisible(bool(notes))
        off = plan is not None and plan["old_place"] in _DISCONNECTED
        self.for_good.setVisible(off)
        if plan is not None and plan["blockers"] and not self.job.active:
            self._say(" ".join(plan["blockers"]), "neutral")

    def _say(self, message: str, tone: Tone) -> None:
        self.outcome.show_outcome(message, tone)
        self.outcome.close_button.hide()


def _what_it_takes(preview: Document) -> list[str]:
    """What the person should know before the click: the copy, the time, and what goes."""

    copy, seconds = preview["backup"], preview["seconds"]
    said = words.MOVED_TIME(time=_time_words(seconds["all"]))
    if seconds["alone"] >= _WORTH_SAYING:
        said += " " + words.MOVED_ALONE(time=_time_words(seconds["alone"]))
    notes = [
        said,
        words.MOVED_COPY_KEPT()
        if copy["made_already"]
        else words.MOVED_COPY(
            folder=str(Path(copy["path"]).parent),
            size=format_bytes(copy["size_bytes"]),
            free=format_bytes(copy["free_bytes"]),
        ),
    ]
    if lost := preview.get("undos_lost"):
        notes.insert(0, words.MOVED_LOST(n=lost))
    return notes


def _time_left(share: float, passed: float, whole: float) -> float:
    """At first what was said before the click, and more and more what the bar shows."""

    return (1 - share) * ((1 - share) * whole + passed)


def _counted(seconds: float) -> int | str:
    """A minute long nothing would move while SQLite saves the change: every second counts."""

    return int(seconds) if seconds < 60 else format_duration(int(seconds), "minutes_seconds")


def _time_words(seconds: float) -> str:
    """Rounded up: 5, 10, 15 seconds and so on, and minutes from a minute and a half."""

    if seconds < 90:
        return words.MOVED_SECONDS(n=max(5, 5 * math.ceil(seconds / 5)))
    return words.MOVED_MINUTES(n=math.ceil(seconds / 60))


def _under(
    column: QVBoxLayout, caption: str, field: QWidget, beside: QWidget | None = None
) -> None:
    label = QLabel(caption)
    label.setBuddy(field)
    field.setAccessibleName(caption)
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(field, 1)
    if beside is not None:
        row.addWidget(beside)
    part = QVBoxLayout()
    part.setSpacing(4)
    part.addWidget(label)
    part.addLayout(row)
    column.addLayout(part)


__all__ = ["JOB_KEY", "MovedFolderDialog"]
