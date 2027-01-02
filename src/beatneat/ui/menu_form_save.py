"""Remember the main menu's form after a click on its button (0.9.13).

The menu changes at once; the setting ``main_menu_form`` is saved afterwards. A window that may
write saves it itself. In a read-only window the background server saves it when it holds the
database. When nobody can save it (Safe Mode, another window writes, a server of another
version), the form simply holds until the window closes: a click on a menu is no reason to ask
whether this window shall write.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QObject, QTimer, Slot

from beatneat.logging import diagnostic_event
from beatneat.ui.service_task import TaskRunner

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

FIELD: Final = "main_menu_form"


class MenuFormSaver(QObject):
    """Saves the newest choice only: fast clicks in a row are one save."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._wanted: str | None = None
        self._sent = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._save)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._saved)
        self._runner.failed.connect(self._refused)

    @property
    def busy(self) -> bool:
        return self._timer.isActive() or self._runner.busy

    @Slot(str)
    def save(self, choice: str) -> None:
        self._wanted = choice
        self._timer.start()

    @Slot()
    def _save(self) -> None:
        window, choice = self._window, self._wanted
        if choice is None or self._runner.busy:
            return
        self._wanted = None
        lease = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if holder is None:
            problem = window.settings_form.save_choice(FIELD, choice)
            if problem is not None:
                self._refused(FIELD, problem)
            return

        def ask_server(_progress: object) -> str:
            server = lease.connect_tool_server(expected_holder=holder)
            if server is None:
                raise RuntimeError("the background server no longer holds the database")
            server.call("settings.update", {"changes": {FIELD: choice}})
            return choice

        self._sent = choice
        self._runner.start(FIELD, ask_server)

    @Slot(str, object)
    def _saved(self, _phase: str, _result: object) -> None:
        self._window.settings_form.show_saved_choice(FIELD, self._sent)
        self._again()

    @Slot(str, str)
    def _refused(self, _phase: str, reason: str) -> None:
        diagnostic_event("main_menu_form_not_saved", reason=" ".join(reason.split())[:200])
        self._again()

    def _again(self) -> None:
        if self._wanted is not None:
            self._timer.start()

    def shutdown(self) -> None:
        self._timer.stop()
        self._runner.discard()


__all__ = ["MenuFormSaver"]
