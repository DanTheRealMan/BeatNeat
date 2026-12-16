"""The list of AI apps and the switch for them (0.8.67), in setup and in Settings.

In setup a tick is a plan, carried out with the installation. In Settings a tick acts at once: the
panel says what was clicked (``app_clicked``, ``switch_clicked``) and shows ``working`` until its
owner reports back (ui/ai_app_settings.py).

The panel needs no database and no other part of the window: setup shows it before BeatNeat is
installed.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.ai_app_choice import OFF, AiAppAccess, starting_point
from beatneat.installer import ai_app_texts as texts
from beatneat.installer.ai_apps import APP, AiApps, CommandRenewal, State
from beatneat.ui.wrapping_check_box import WrappingCheckBox


@dataclass(frozen=True, slots=True)
class AiAppsFound:
    """The apps on this computer, and what is stored about what they may do."""

    states: Mapping[str, State]
    access: AiAppAccess
    earlier: Mapping[str, CommandRenewal | None] = field(default_factory=dict, repr=False)

    @classmethod
    def check(cls, apps: AiApps, access: AiAppAccess) -> AiAppsFound:
        states, earlier = apps.look_for_review()
        return cls(states, access, earlier)


type Look = Callable[[], AiAppsFound]


class _LookThread(QThread):
    found = Signal(object)
    failed = Signal()

    def __init__(self, look: Look, parent: QWidget) -> None:
        super().__init__(parent)
        self._look = look

    def run(self) -> None:
        try:
            found = self._look()
        except Exception:
            self.failed.emit()
        else:
            self.found.emit(found)


def _label(text: str, style: str = "body") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty("typeStyle", style)
    return label


class AiAppsPanel(QWidget):
    """Tick an app to connect it. ``chosen`` and ``may_apply`` are what the person wants."""

    changed = Signal()
    app_clicked = Signal(str, bool)
    switch_clicked = Signal(bool)

    def __init__(
        self,
        look: Look,
        found: AiAppsFound | None = None,
        *,
        in_settings: bool = False,
        apps: Callable[[], AiApps] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Without ``found`` the panel looks for the apps when it is first shown."""

        super().__init__(parent)
        self.setObjectName("aiAppsPanel")
        self._look, self._in_settings = look, in_settings
        self._apps = apps
        self._earlier: dict[str, CommandRenewal | None] = {}
        self._access = OFF
        self._wanted = False
        self._permission_chosen = False
        self._looked_once = found is not None
        self._working: dict[str, str] = {}
        self._notices: dict[str, str] = {}
        self._blocked = ""
        self._states: dict[str, State] = {}
        self._boxes: dict[str, WrappingCheckBox] = {}
        self._rows: dict[str, tuple[QLabel, QLabel]] = {}
        self._thread: _LookThread | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)

        # Settings shows the section's name and frame itself.
        margins = (0, 0, 0, 0) if in_settings else (12, 12, 12, 12)
        card = QFrame()
        card.setObjectName("aiAppsPart" if in_settings else "setupCard")
        body = QVBoxLayout(card)
        body.setContentsMargins(*margins)
        body.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(
            _label(texts.SETTINGS_INTRO) if in_settings else _label(texts.LIST_TITLE, "heading"), 1
        )
        self.look_again = QPushButton("Look again")
        self.look_again.setObjectName("aiAppsLookAgain")
        self.look_again.setAccessibleName("Look for AI apps again")
        self.look_again.setMinimumHeight(32)
        self.look_again.setAutoDefault(False)
        self.look_again.setProperty("kind", "quiet")
        self.look_again.clicked.connect(self._start_looking)
        head.addWidget(self.look_again)
        body.addLayout(head)
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(1)
        self._grid.setColumnStretch(0, 1)
        body.addLayout(self._grid)
        self._none = _label(texts.NONE_FOUND)
        body.addWidget(self._none)
        self._none_notes = [_label(text, "caption") for text in (texts.LOOKED_FOR, texts.WITHOUT)]
        for note in self._none_notes:
            body.addWidget(note)
        self._reads = _label(texts.READS, "caption")
        body.addWidget(self._reads)
        self._review = QPushButton("Review earlier commands…")
        self._review.setObjectName("reviewEarlierCommands")
        self._review.setMinimumHeight(28)
        self._review.setAutoDefault(False)
        self._review.setProperty("kind", "quiet")
        self._review.clicked.connect(self._review_commands)
        self._review.hide()
        body.addWidget(self._review)
        column.addWidget(card)

        self._switch_card = QFrame()
        self._switch_card.setObjectName("aiAppsPart" if in_settings else "setupCard")
        may = QVBoxLayout(self._switch_card)
        may.setContentsMargins(*margins)
        may.setSpacing(6)
        may.addWidget(_label(texts.SWITCH_TITLE, "bodyStrong" if in_settings else "heading"))
        may.addWidget(_label(texts.SWITCH_INTRO))
        self.switch = WrappingCheckBox(texts.SWITCH)
        self.switch.setObjectName("aiAppsMayApply")
        self.switch.setMinimumHeight(24)
        may.addWidget(self.switch)
        self._switch_note = _label("", "caption")
        may.addWidget(self._switch_note)
        column.addWidget(self._switch_card)
        self.switch.clicked.connect(self._choose_switch)
        if found is None:
            self._show_rows({})
            self._none.setText(texts.LOOKING)
            for note in self._none_notes:
                note.hide()
        else:
            self.show_found(found)

    # -- what the person wants --------------------------------------------------------------------
    def _review_commands(self) -> None:
        from beatneat.ui.earlier_commands import EarlierCommands

        if self._apps is not None and self._earlier and not self._blocked:
            dialog = EarlierCommands(self._apps, self._earlier, self)
            dialog.renewed.connect(self._renewed)
            dialog.finished.connect(self._review_finished)
            dialog.open()

    def _renewed(self, key: str) -> None:
        self._earlier.pop(key, None)
        self._review.setVisible(bool(self._earlier))

    def _review_finished(self) -> None:
        target = self._review if self._earlier else self.look_again
        self.window().activateWindow()
        target.setFocus(Qt.FocusReason.OtherFocusReason)

    def chosen(self) -> list[str]:
        return [key for key, box in self._boxes.items() if box.isChecked()]

    def may_apply(self) -> bool | None:
        """Only a deliberate switch choice for a ticked app overrides the library."""

        return self._wanted if self._permission_chosen and self.chosen() else None

    def states(self) -> dict[str, State]:
        return dict(self._states)

    def access(self) -> AiAppAccess:
        return self._access

    def disconnects(self) -> bool:
        return any(
            state == "connected" and not self._boxes[key].isChecked()
            for key, state in self._states.items()
        )

    # -- showing ----------------------------------------------------------------------------------
    def show_found(self, found: AiAppsFound) -> None:
        """Show what was found. In setup, ticks the person made stay where the app is unchanged;
        in Settings the list always shows what is so."""

        before = {key: (self._states[key], box.isChecked()) for key, box in self._boxes.items()}
        connected = "connected" in found.states.values()
        access = starting_point(found.access, connected=connected)
        if self._in_settings or not before:
            self._wanted = access.may_apply
            self._permission_chosen = False
        self._access = access
        made = {
            key: ticked
            for key, (state, ticked) in before.items()
            if not self._in_settings and found.states.get(key) == state
        }
        self._earlier = dict(found.earlier)
        self._review.setVisible(self._apps is not None and bool(self._earlier))
        self._show_rows(found.states, made)

    def _show_rows(
        self, states: Mapping[str, State], made: Mapping[str, bool] | None = None
    ) -> None:
        made = made or {}
        focused = next((key for key, box in self._boxes.items() if box.hasFocus()), None)
        while item := self._grid.takeAt(0):
            if widget := item.widget():
                widget.setParent(None)
                widget.deleteLater()
        self._states = dict(states)
        self._boxes, self._rows = {}, {}
        for index, (key, state) in enumerate(self._states.items()):
            line = QFrame()
            line.setProperty("rowLine", True)
            line.setFixedHeight(1)
            self._grid.addWidget(line, index * 3, 0, 1, 2)
            self._grid.setRowMinimumHeight(index * 3, 7)
            box = WrappingCheckBox(APP[key].name)
            box.setProperty("typeStyle", "bodyStrong")
            box.setObjectName(f"aiApp-{key}")
            box.setMinimumHeight(24)
            box.setChecked(made.get(key, state == "connected"))
            box.setEnabled(state != "blocked")
            status, note = _label("", "caption"), _label("", "caption")
            status.setWordWrap(False)
            status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            note.setContentsMargins(26, 0, 0, 3)
            self._grid.addWidget(box, index * 3 + 1, 0)
            self._grid.addWidget(status, index * 3 + 1, 1)
            self._grid.addWidget(note, index * 3 + 2, 0, 1, 2)
            self._boxes[key], self._rows[key] = box, (status, note)
            box.toggled.connect(self._ticked)
            box.clicked.connect(lambda on, app=key: self._click_app(app, on))
        found = bool(self._states)
        self._reads.setVisible(found)
        self._switch_card.setVisible(found)
        self._none.setText(texts.NONE_FOUND)
        self._none.setVisible(not found)
        for widget in self._none_notes:
            widget.setVisible(not found)
        self._describe()
        if focused is not None and focused in self._boxes:
            self._boxes[focused].setFocus()

    def _ticked(self) -> None:
        self._describe()
        self.changed.emit()

    def _choose_switch(self, on: bool) -> None:
        self._permission_chosen = True
        self._wanted = on
        self._notices.pop("", None)
        self._describe()
        self.changed.emit()
        if self._in_settings:
            self.switch_clicked.emit(on)

    def _click_app(self, key: str, on: bool) -> None:
        if self._in_settings:
            self._notices.pop(key, None)
            self.app_clicked.emit(key, on)

    # -- in Settings, where a click acts at once --------------------------------------------------
    def set_blocked(self, reason: str) -> None:
        """Why nothing can be changed here now, or an empty text."""

        self._blocked = reason
        self._describe()

    def show_working(self, key: str, words: str) -> None:
        """Hold the list while one app is changed (or the switch, with an empty ``key``)."""

        self._working = {key: words}
        self._describe()

    def show_failure(self, key: str, notice: str) -> None:
        """Show the list as it was found last, with what went wrong."""

        self.show_result(key, notice, AiAppsFound(self._states, self._access, self._earlier))

    def show_result(self, key: str, notice: str, found: AiAppsFound) -> None:
        self._working = {}
        if notice:
            self._notices[key] = notice
        self.show_found(found)

    def _describe(self) -> None:
        held = bool(self._working or self._blocked)
        self._review.setEnabled(not held and self._thread is None)
        for key, (status, note) in self._rows.items():
            state, box = self._states[key], self._boxes[key]
            ticked = box.isChecked()
            words = self._working.get(key) or texts.row_state(state, ticked)
            explained = self._notices.get(key) or texts.row_note(
                key, state, ticked, in_settings=self._in_settings
            )
            linked = state == "connected" and ticked and key not in self._working
            status.setText(f"✓ {words}" if linked else words)
            status.setProperty("state", "connected" if linked else "other")
            status.style().unpolish(status)
            status.style().polish(status)
            note.setText(explained)
            box.setAccessibleDescription(f"{words}. {explained}")
            box.setEnabled(state != "blocked" and not held)
        ticked_apps = self.chosen()
        self.switch.setEnabled(bool(ticked_apps) and not held)
        self.switch.setChecked(self._wanted and bool(ticked_apps))
        note_text = (
            self._blocked
            or self._working.get("")
            or self._notices.get("")
            or (
                texts.switch_note(self._states, ticked_apps, self._access)
                if self._wanted or not ticked_apps
                else texts.SWITCH_NOTE
            )
        )
        self._switch_note.setText(note_text)
        self.switch.setAccessibleDescription(note_text)
        self.look_again.setEnabled(self._thread is None and not self._working)

    # -- looking again ----------------------------------------------------------------------------
    @property
    def looking(self) -> bool:
        return self._thread is not None

    def _start_looking(self) -> None:
        if self._thread is not None:
            return
        self._looked_once = True
        self._notices.clear()
        self.look_again.setText("Looking…")
        self._review.setEnabled(False)
        self._thread = _LookThread(self._look, self)
        self.look_again.setEnabled(False)
        self._thread.found.connect(self.show_found)
        self._thread.failed.connect(self._look_failed)
        self._thread.finished.connect(self._looked)
        self._thread.start()

    def _looked(self) -> None:
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.deleteLater()
        self.look_again.setText("Look again")
        self._describe()
        self.changed.emit()

    def _look_failed(self) -> None:
        self._earlier.clear()
        self._review.hide()
        notice = "BeatNeat couldn't check the connections. Choose Look again to retry."
        self._notices = dict.fromkeys(self._states, notice)
        self._show_rows(dict.fromkeys(self._states, "blocked"))
        self._none.setText(notice)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._looked_once:
            self._start_looking()

    def wait_for_look(self) -> None:
        """Let a running look end before the window closes."""

        if self._thread is not None:
            self._thread.wait()


__all__ = ["AiAppsFound", "AiAppsPanel"]
