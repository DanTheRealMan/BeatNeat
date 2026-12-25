"""An automation server whose work takes longer than one request may (30 seconds)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from beatneat.automation.desktop_server import DesktopServerDisconnected
from beatneat.db.writer_lease import LeaseHolder

HOLDER = LeaseHolder("automation API server", 4321, "synthetic-fixture")


class SlowServer:
    """One request gives up, as the real client does after half a minute. A run counts its items
    and holds before item ``hold``, until the test lets it go on, it is told to stop, or the
    connection is lost."""

    def __init__(self, results: dict[str, Any], *, items: int = 3, hold: int = 1) -> None:
        self.results, self.items, self.hold = results, items, hold
        self.calls: list[str] = []
        self.runs: list[tuple[str, dict[str, Any]]] = []
        self.asked: list[str] = []
        self.holding, self.go_on, self.lost = (threading.Event() for _ in range(3))

    def call(self, operation: str, _arguments: Any, *, timeout: float | None = None) -> Any:
        self.calls.append(operation)
        raise DesktopServerDisconnected("The background server did not answer in time.")

    def run_operation(
        self,
        operation: str,
        arguments: Any,
        *,
        progress: Callable[[int, int, str], None],
        control: Callable[[], str | None] = lambda: None,
        **_options: Any,
    ) -> dict[str, Any]:
        self.runs.append((operation, dict(arguments)))
        self.holding.clear()
        for done in range(self.items):
            progress(done, self.items, "Background server")
            while done == self.hold:
                self.holding.set()
                if self.lost.is_set():
                    raise DesktopServerDisconnected("The connection was closed.")
                if asked := control():
                    self.asked.append(asked)
                    return {
                        **self._result(operation, done),
                        "cancelled": True,
                        "desktop_cancelled": asked == "cancel",
                        **({"desktop_paused_run_id": "9" * 32} if asked == "pause" else {}),
                    }
                if self.go_on.wait(0.01):
                    self.go_on.clear()  # the next run holds again
                    break
        progress(self.items, self.items, "Background server")
        return self._result(operation, self.items)

    def _result(self, operation: str, done: int) -> dict[str, Any]:
        result = self.results.get(operation, {})
        return dict(result(done) if callable(result) else result)


def hold_writing(window: Any, patch: Any, server: SlowServer) -> None:
    """The server holds writing, and answers this window."""

    lease = window.writer_lease_controller
    patch.setattr(lease, "tool_server_holder", lambda: HOLDER)
    patch.setattr(lease, "tool_server_connected", lambda: True)
    patch.setattr(lease, "connect_tool_server", lambda **_options: server)
