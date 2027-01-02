"""Add a frozen selection to a playlist through the shared preview and execution calls."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QWidget

from beatneat.messages import display_number
from beatneat.ui import messages_inbox as m
from beatneat.ui.inbox_choices import PROGRAMS, MenuContext
from beatneat.ui.inbox_look import (
    Amber,
    Button,
    Card,
    Choice,
    Pick,
    Plain,
    RadioCards,
    Scroll,
    Sheet,
    Words,
    column,
    line,
    scaled,
)
from beatneat.ui.segmented_choice import SegmentedChoice
from beatneat.ui.service_task import TaskRunner

type Service = Callable[[], Any]
ADD = "playlists.songs.add"


# So many playlists are listed at once; a part of the name finds the others.
LISTED: Final = 60


class _Name(Pick):
    """The field for a playlist's name. The list below it has the names, so it opens none."""

    typed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("inboxField", "find")
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setCurrentIndex(-1)
        self.setAccessibleName(m.INBOX_LIST())
        if (edit := self.lineEdit()) is not None:
            edit.setPlaceholderText(m.INBOX_FIND_LIST())
            edit.textEdited.connect(self.typed)
        self.setCompleter(None)  # type: ignore[arg-type]

    def showPopup(self) -> None:
        """Nothing: every name stands below."""


class AddToPlaylist(Sheet):
    """Changing either selector immediately invalidates even an in-flight preview."""

    def __init__(
        self,
        paths: tuple[Path, ...],
        ctx: MenuContext,
        service: Service,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, m.INBOX_ADD_TITLE(n=len(paths)))
        self.paths = paths
        self.ctx = ctx
        self.service = service
        self.choice = SegmentedChoice(
            m.INBOX_WHERE(),
            [(key, name or m.INBOX_FILE_SHORT()) for key, name in PROGRAMS.items()],
        )
        for key in PROGRAMS:
            if key not in ctx.connected:
                self.choice.set_choice_off(key, m.INBOX_NOT_CONNECTED())
        # The list behind the buttons: a narrow dialog shows it in their place.
        self.program = self.choice.menu
        first = next((key for key in PROGRAMS if key in ctx.connected), None)
        if first is not None:
            self.choice.set_value(first)
        where = column(Words(m.INBOX_WHERE(), "label"), self.choice, spacing=5)
        where.addWidget(Words(m.INBOX_ONLY_CONNECTED(), "hint"))
        self.main.addLayout(where)
        self.location = Pick()
        self.location.setAccessibleName(m.INBOX_LOCATION())
        self.choose = Button(m.INBOX_CHOOSE(), self._folder)
        place = line(self.location, self.choose)
        self.location_row = Plain(column(Words(m.INBOX_LOCATION(), "label"), place, spacing=4))
        self.main.addWidget(self.location_row)
        self.playlist = _Name()
        self.main.addLayout(column(Words(m.INBOX_LIST(), "label"), self.playlist, spacing=4))
        self.names = RadioCards(m.INBOX_LIST(), kind="listed")
        self.names.set_spacing(0)
        self.found = Scroll(self.names)
        self.listed = Card("", (1, 1, 1, 1), 0)
        self.listed.column.addWidget(self.found)
        self.more = Words("", "hint")
        self.main.addLayout(column(self.listed, self.more, spacing=4))
        self.result_box = Amber()
        self.main.addWidget(self.result_box)
        self.note = Words("", "soft")
        self.main.addWidget(self.note)
        self.foot.words.say(m.INBOX_UNDO_ONLY())
        self.cancel = Button(m.INBOX_CANCEL(), self.reject)
        self.cancel.setDefault(True)
        self.confirm = Button(m.INBOX_ADD_SONGS(), self._execute, kind="write")
        self.confirm.setEnabled(False)
        self.foot.add(self.cancel, self.confirm)
        self._say(m.INBOX_NOT_CONNECTED() if not ctx.connected else m.INBOX_CHOOSE_LIST())
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._shown)
        self._runner.failed.connect(self._failed)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._preview)
        self._confirmation_id = ""
        self._writing = False
        self._name = ""
        self.playlist.editTextChanged.connect(self._edit_name)
        self.playlist.typed.connect(self._filter)
        self.names.changed.connect(lambda value: self.playlist.setCurrentIndex(int(value)))
        self._targets: list[dict[str, Any]] = []
        self.addition_id = ""
        self.receipt: dict[str, Any] = {}
        self.program.currentIndexChanged.connect(self._program)
        self.location.currentIndexChanged.connect(self._list)
        self.playlist.currentIndexChanged.connect(self._changed)
        self._program()

    def _say(self, text: str) -> None:
        """What the dialog waits for; the amber box stands in its place once it is clear."""

        self.note.say(text)
        self.note.setVisible(bool(text))
        self.result_box.setVisible(False)
        if self.isVisible():
            self.fit()

    def _filter(self, text: str = "") -> None:
        """The playlists whose name has ``text``, with their number of songs."""

        wanted = text.strip().casefold()
        rows = [
            (index, row)
            for index, row in enumerate(self._targets)
            if wanted in str(row["name"]).casefold()
        ]
        self.names.set_choices(
            Choice(
                str(index),
                str(row["name"]),
                right=m.INBOX_SONGS(n=int(row.get("count") or 0)),
                off="" if row["available"] else str(row.get("reason") or m.INBOX_UNAVAILABLE()),
            )
            for index, row in rows[:LISTED]
        )
        hidden = len(rows) - LISTED
        self.more.say(m.INBOX_MORE_LISTS(count=display_number(hidden)) if hidden > 0 else "")
        self.more.setVisible(hidden > 0)
        self.listed.setVisible(bool(rows))
        self._mark_name()
        height = self.names.sizeHint().height()
        self.found.setFixedHeight(min(height, scaled(self, 200)))
        if self.isVisible():
            self.fit()

    def _mark_name(self) -> None:
        """The name in the field is the one chosen in the list."""

        index = self.playlist.currentIndex()
        here = 0 <= index < len(self._targets) and self._targets[index]["name"] == self._name
        self.names.set_value(str(index) if here else "")

    def _program(self) -> None:
        key = self.program.currentData()
        self.location.blockSignals(True)
        self.location.clear()
        self.location_row.setVisible(key in {"kodi", "navidrome", "playlist_file"})
        self.choose.setVisible(key == "playlist_file")
        if key == "kodi":
            for device in self.ctx.settings.media_server_kodi:
                if device.enabled and device.playlist_folder:
                    self.location.addItem(device.label, device.label)
        elif key == "navidrome":
            for mapping in self.ctx.settings.media_server_navidrome.mappings:
                self.location.addItem(str(mapping.local_root), str(mapping.local_root))
        self.location.blockSignals(False)
        self._list()

    def _folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, m.INBOX_LOCATION())
        if chosen:
            self.location.clear()
            self.location.addItem(chosen, chosen)

    def _target(self) -> dict[str, Any]:
        key = self.program.currentData()
        request = {"program": "file" if key == "playlist_file" else key}
        if key in {"playlist_file", "navidrome", "kodi"}:
            request["device" if key == "kodi" else "folder"] = self.location.currentData()
        return request

    def _list(self) -> None:
        self._runner.discard()
        self._timer.stop()
        self._confirmation_id = ""
        self.confirm.setEnabled(False)
        self._targets = []
        self.playlist.clear()
        self.playlist.setEnabled(False)
        self._filter()
        request = self._target()
        if self.program.currentData() not in self.ctx.connected:
            self._say(m.INBOX_NOT_CONNECTED())
            return
        if not all(request.values()):
            self._say(m.INBOX_CHOOSE_PLACE())
            return
        service = self.service
        self._say(m.INBOX_READING())

        def read() -> None:
            self._runner.start("list", lambda progress: service().invoke(ADD + ".preview", request))

        self._runner.replace_when_idle(read)

    def _edit_name(self, name: str) -> None:
        self._name = name.strip()
        self._changed()

    def _changed(self) -> None:
        self._confirmation_id = ""
        self.confirm.setEnabled(False)
        self._runner.discard()
        self._timer.stop()
        self._mark_name()
        if self.program.currentData() not in self.ctx.connected:
            self._say(m.INBOX_NOT_CONNECTED())
        elif not self.ctx.writable or not self.paths:
            self._say(m.INBOX_UNAVAILABLE())
        elif self._name:
            self._say(m.INBOX_READING())
            self._timer.start()
        else:
            self._say(m.INBOX_CHOOSE_LIST())

    def _preview(self) -> None:
        service = self.service
        request = self._target()
        request["paths"] = [str(p) for p in self.paths]
        matching = [row for row in self._targets if row["name"] == self._name]
        if matching:
            target = self.playlist.currentData()
            if target not in matching:
                if len(matching) != 1:
                    self._say(m.INBOX_CHOOSE_LIST())
                    return
                target = matching[0]
            if not target["available"]:
                self._say(target.get("reason") or m.INBOX_UNAVAILABLE())
                return
            request["playlist_id"] = target["playlist_id"]
        elif request["program"] == "jriver":
            self._say(m.INBOX_CHOOSE_LIST())
            return
        else:
            request["name"] = self._name

        def read() -> None:
            self._runner.start(
                "preview", lambda progress: service().invoke(ADD + ".preview", request)
            )

        self._runner.replace_when_idle(read)

    def _shown(self, phase: str, result: Mapping[str, Any]) -> None:
        status = result.get("status")
        if phase == "execute":
            self._writing = False
            self.addition_id = str(result.get("addition_id") or "")
            if status in {"added", "partial"} and self.addition_id and result.get("added", 0) > 0:
                self.receipt = {
                    "run_id": self.addition_id,
                    "addition_id": self.addition_id,
                    "when": self.program.currentText() + " · " + self._name,
                    "summary": m.INBOX_ADDED(n=str(result["added"])),
                    "songs": [str(path) for path in self.paths] if status == "added" else [],
                    "can_undo": True,
                }
            if status == "added" and self.receipt:
                self.accept()
            else:
                self.cancel.setEnabled(True)
                self._say(str(result.get("message") or m.INBOX_RECHECK()))
            return
        if phase == "list":
            if status != "listed":
                self._say(str(result.get("message") or m.INBOX_UNAVAILABLE()))
                return
            self._targets = list(result["playlists"])
            self.playlist.blockSignals(True)
            model: Any = self.playlist.model()
            for row in self._targets:
                self.playlist.addItem(row["name"], row)
                model.item(self.playlist.count() - 1).setEnabled(row["available"])
            self.playlist.setCurrentIndex(-1)
            self.playlist.blockSignals(False)
            self._name = ""
            self.playlist.setEnabled(True)
            self._filter()
            self._say(m.INBOX_CHOOSE_LIST())
            return
        if status not in {"ready", "unchanged"}:
            self._say(str(result.get("message") or m.INBOX_UNAVAILABLE()))
            return
        new, already = int(result["new"]), int(result["already"])
        unknown = int(result["unknown"])
        rest = [m.INBOX_TO_END()] if new else []
        if already:
            rest.append(m.INBOX_ARE_THERE(n=already))
        if unknown:
            rest.append(m.INBOX_NOT_FOUND(n=unknown))
        rest.append(m.INBOX_FILES_STAY())
        self._say("")
        self.result_box.say(m.INBOX_NEW_THERE(n=new) if new else m.INBOX_NONE_NEW(), " ".join(rest))
        self.result_box.setToolTip("\n".join(result.get("unknown_paths", ())))
        self.result_box.setVisible(True)
        self.confirm.setText(m.INBOX_ADD_NOW(n=new))
        if self.isVisible():
            self.fit()
        confirmation = result.get("confirmation_id")
        if (
            status == "ready"
            and isinstance(confirmation, str)
            and confirmation
            and result["new"] > 0
        ):
            self._confirmation_id = confirmation
            self.confirm.setEnabled(True)

    def _execute(self) -> None:
        token = self._confirmation_id
        if not self.ctx.may_write():
            self._failed("preview", "")
            return
        if not token or self._writing:
            return
        self._confirmation_id = ""
        self._writing = True
        self.confirm.setEnabled(False)
        self.cancel.setEnabled(False)
        self.playlist.setEnabled(False)
        self.choice.setEnabled(False)
        self.names.setEnabled(False)
        self.location_row.setEnabled(False)
        service = self.service
        self._runner.start(
            "execute",
            lambda progress: service().invoke(ADD + ".execute", {"confirmation_id": token}),
        )

    def _failed(self, phase: str, reason: str) -> None:
        self._writing = False
        self._confirmation_id = ""
        self.cancel.setEnabled(True)
        self.confirm.setEnabled(False)
        self._say(m.INBOX_RECHECK() if phase == "execute" else m.INBOX_UNAVAILABLE())

    def reject(self) -> None:
        if not self._writing:
            self._timer.stop()
            self._runner.leave_read()
            super().reject()
