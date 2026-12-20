"""Keep a Saved Views dialog's mutations on the writer it opened with."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.ui.tool_server_service import ToolServerService

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.tool_server_service import ToolService

_PREFERENCE_WRITES: Final = frozenset({"library.saved_views.save", "library.saved_views.delete"})
_WRITER_CHANGED: Final = "The database writer changed. Reopen Saved views."


class SavedViewServices:
    def __init__(self, window: MainWindow) -> None:
        self._window = window
        self._holder = window.writer_lease_controller.tool_server_holder()
        self._local_writer = not window._safe_mode and window.database_writer_state == "ready"
        self.writable = self._local_writer or self._holder is not None

    def writer(self) -> ToolService:
        """Connect on the worker. Never fall back to a different writer."""
        window = self._window
        if window._safe_mode:
            raise DesktopServerUnavailable(_WRITER_CHANGED)
        if self._holder is not None:
            remote = window.writer_lease_controller.connect_tool_server(
                expected_holder=self._holder
            )
            if remote is not None:
                return ToolServerService(window._create_ui_automation_service(), remote)
        elif self._local_writer and window.database_writer_state == "ready":
            return window._create_ui_automation_service()
        raise DesktopServerUnavailable(_WRITER_CHANGED)

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        service = (
            self.writer()
            if operation in _PREFERENCE_WRITES
            else self._window._create_ui_automation_service()
        )
        return service.invoke(operation, arguments)
