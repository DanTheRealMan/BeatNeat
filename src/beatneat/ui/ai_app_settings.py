"""Settings > AI providers > AI apps (0.8.67): connect AI apps and choose what they may do.

The same list and switch as in setup (ui/ai_apps_panel.py). Here a click acts at once, on a worker:

* a tick connects the app, a cleared tick disconnects it (installer/ai_apps.py changes only
  BeatNeat's own entry in the app's settings);
* the switch stores the choice in the library. A window that may not write the library asks the
  automation server to store it, as keys' references are stored (ui/credential_writes.py).

An app that was connected before 0.8.67 keeps its permission until the person clears the switch;
the update looked for one once (migration 0182).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ai_app_choice import AiAppAccess
from beatneat.application.ai_app_access import read_ai_app_access, save_ai_app_access
from beatneat.installer import ai_app_texts as texts
from beatneat.installer import system
from beatneat.installer.ai_apps import APP, AiApps
from beatneat.ui.ai_apps_panel import AiAppsFound, AiAppsPanel
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_workspace import set_search_terms

ROW_LABEL: Final = "AI apps"
SAFE_MODE: Final = "Safe Mode changes nothing. Start BeatNeat normally to change this."
NO_WRITER: Final = (
    "Another BeatNeat program writes this library now. Close it, or take over writing, then try "
    "again."
)
_CHOICE: Final = "settings.ai_apps.update"


def tool_server_command(source_file: Path | None = None) -> list[str]:
    """What an AI app starts: setup's launcher, which survives updates, or this program."""

    from beatneat.installer.launcher_command import installed_launcher

    if getattr(sys, "frozen", False):
        # The command-line program beside the window's one: an AI app talks to it over a pipe.
        name = "beatneat.exe" if sys.platform == "win32" else "beatneat"
        return [str(Path(sys.executable).with_name(name)), "automation", "mcp"]
    launcher = installed_launcher(source_file or Path(__file__))
    if launcher is not None:
        return [*launcher, "mcp"]
    python = Path(sys.executable)
    if python.name.casefold() == "pythonw.exe":
        python = python.with_name("python.exe")
    return [str(python), "-m", "beatneat", "automation", "mcp"]


class AiAppSettings:
    """The ``@aiAppsPanel`` row and what its clicks do."""

    def __init__(
        self,
        window: Any,
        *,
        apps: Callable[[], AiApps] | None = None,
        command: Callable[[], list[str]] = tool_server_command,
    ) -> None:
        self._window = window
        self._apps = apps or system.apps_on_this_computer
        self._command = command
        self.panel = AiAppsPanel(self.look, in_settings=True, apps=self._apps)
        self.panel.setAccessibleName(ROW_LABEL)
        self._runner = TaskRunner(self.panel)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)
        self.panel.app_clicked.connect(self._change_app)
        self.panel.switch_clicked.connect(self._change_switch)
        self.panel.look_again.clicked.connect(self._show_blocked)
        set_search_terms(
            self.panel.switch,
            "AI apps",
            "MCP",
            "let them apply changes",
            *(app.name for app in APP.values()),
        )
        self._show_blocked()

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(self.panel)

    @property
    def busy(self) -> bool:
        return self._runner.busy or self.panel.looking

    def close(self) -> None:
        self._runner.close()
        self.panel.wait_for_look()

    # -- reading ----------------------------------------------------------------------------------
    def look(self) -> AiAppsFound:
        """The apps and the stored choice (on a worker)."""

        with self._window._session_factory() as session:
            access = read_ai_app_access(session)
        return AiAppsFound.check(self._apps(), access)

    def _show_blocked(self) -> None:
        self.panel.set_blocked(SAFE_MODE if getattr(self._window, "_safe_mode", False) else "")

    # -- changing ---------------------------------------------------------------------------------
    def _change_app(self, key: str, connect: bool) -> None:
        def change(_progress: object) -> tuple[str, AiAppsFound | None]:
            apps = self._apps()
            if connect:
                done = apps.connect(key, self._command())
                notice = APP[key].done if done.ok else done.message
            else:
                done = apps.disconnect(key)
                notice = texts.disconnected(key) if done.ok else done.message
            return self._looked_after(notice)

        self.panel.show_working(key, "Connecting…" if connect else "Disconnecting…")
        self._runner.start(key, change)

    def _change_switch(self, may_apply: bool) -> None:
        store = self._storer()

        def change(_progress: object) -> tuple[str, AiAppsFound | None]:
            store(may_apply)
            return self._looked_after("")

        self.panel.show_working("", "Saving…")
        self._runner.start("", change)

    def _looked_after(self, notice: str) -> tuple[str, AiAppsFound | None]:
        """How things are after a change. The change is made even when this look fails."""

        try:
            return notice, self.look()
        except Exception:
            return f"{notice} BeatNeat could not check the result. Choose Look again.".strip(), None

    def _storer(self) -> Callable[[bool], AiAppAccess | None]:
        """How this window stores the choice now; called on the GUI thread, run on the worker."""

        window = self._window
        if getattr(window, "database_writer_state", "ready") == "ready":

            def here(may_apply: bool) -> AiAppAccess:
                with window._session_factory() as session:
                    access = save_ai_app_access(session, may_apply)
                    session.commit()
                return access

            return here
        lease = getattr(window, "writer_lease_controller", None)
        holder = None if lease is None else lease.tool_server_holder()

        def through_the_server(may_apply: bool) -> None:
            writer = None
            if lease is not None and holder is not None:
                writer = lease.connect_tool_server(expected_holder=holder)
            if writer is None:
                raise RuntimeError(NO_WRITER)
            writer.call(_CHOICE, {"may_apply": may_apply})

        return through_the_server

    def _done(self, key: str, result: object) -> None:
        if (
            not isinstance(result, tuple)
            or len(result) != 2
            or not isinstance(result[0], str)
            or not isinstance(result[1], AiAppsFound | None)
        ):
            self._failed(key, "")
            return
        notice, found = result
        if found is None:
            self.panel.show_failure(key, notice)
        else:
            self.panel.show_result(key, notice, found)

    def _failed(self, key: str, message: str) -> None:
        notice = (
            f"This could not be saved. {NO_WRITER}"
            if message == NO_WRITER
            else "BeatNeat couldn't verify the change. Choose Look again before retrying."
        )
        self.panel.show_failure(key, notice)


__all__ = ["ROW_LABEL", "AiAppSettings", "tool_server_command"]
