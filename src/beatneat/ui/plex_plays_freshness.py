"""0.8.64: Plex plays in the desktop: Owned and played's control and the daily read.

:class:`DesktopPlexPlays` is the Genre explorer's ``plays_control``
(``ui/genres_extras.PlaysControl``): its calls run on workers and go through the window's own
automation service (``automation/plex_plays_operations``) or the verified local server holding
the writer lease. Both share the plays cache, so :meth:`DesktopPlexPlays.local_status` answers
at once; :meth:`DesktopPlexPlays.status` also asks the server for what only it knows (its running
read, its last attempt) and can take as long as the server does. Safe Mode reads nothing from
Plex.

:func:`start_freshness` is called once start-up has settled: on a thread of its own it starts
this process's hourly check, which reads Plex's plays when the last read is over a day old.
:func:`stop_freshness` stops it (and a running read, between pages) when the window closes.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import Any, Final

from beatneat.automation import plex_plays_operations
from beatneat.automation.desktop_server import DesktopServer, DesktopServerUnavailable

START_DELAY_MS: Final = 90_000
FIRST_CHECK_SECONDS: Final = 5.0
# What only the server knows of a read it runs (the rest is in the shared plays cache).
_SERVER_FACTS: Final = ("reading", "reading_on_server", "progress")


def _later_attempt(here: object, server: object) -> object:
    """The newer of this program's last read and the server's."""

    def ended(attempt: object) -> str:
        return str(attempt.get("finished_at") or "") if isinstance(attempt, Mapping) else ""

    return server if ended(server) > ended(here) else here


class DesktopPlexPlays:
    """Owned and played's Read plays from Plex now, Read all plays again, its Cancel (0.8.64,
    review T1011f) and its status, for one window."""

    def __init__(self, window: object) -> None:
        self._window = window
        self._service: Any = None
        self._lock = threading.Lock()
        # The server's last answer, for which published read and whether it was reading then.
        self._server_said: tuple[object, bool, Mapping[str, Any]] | None = None

    def service(self) -> Any:
        with self._lock:
            if self._service is None:
                self._service = self._window._automation_service_for_window()  # type: ignore[attr-defined]
            return self._service

    def _safe_mode(self) -> bool:
        return bool(getattr(self._window, "_safe_mode", False))

    def status(self) -> Mapping[str, Any]:
        """The local status with what the server adds (a server that doesn't answer is named
        only while it reads)."""

        local = plex_plays_operations.status(self.service())
        said = None
        try:
            server = self._server_for(local)
            if server is not None:
                return self._server_status(local, server.call(plex_plays_operations.STATUS, {}))
        except DesktopServerUnavailable as error:
            if local.get("reading_elsewhere"):
                local["reader_connection_error"] = str(error)
                said = (local.get("read_key"), True, {"reader_connection_error": str(error)})
        self._server_said = said
        return local

    def local_status(self) -> Mapping[str, Any]:
        """What the shared plays cache says now, without asking the server. What the server
        said last is kept while the same read is published and it still reads (or still
        doesn't), so Pause and Cancel stay in place between two answers."""

        local = plex_plays_operations.status(self.service())
        said = self._server_said
        if said is None or local.get("reading"):
            return local
        read_key, reading, answer = said
        if (read_key, reading) != (local.get("read_key"), bool(local.get("reading_elsewhere"))):
            return local
        last = _later_attempt(local.get("last_attempt"), answer.get("last_attempt"))
        return {**local, **answer, "last_attempt": last}

    def _server_for(self, local: Mapping[str, Any]) -> DesktopServer | None:
        if local.get("reading") or not local.get("configured"):
            return None
        lease = getattr(self._window, "writer_lease_controller", None)
        if lease is None:
            return None
        holder = lease.tool_server_holder()
        if holder is None:
            return None
        if local.get("reading_elsewhere") and local.get("reader_process_id") != holder.process_id:
            return None
        server: DesktopServer | None = lease.connect_tool_server(expected_holder=holder)
        return server

    def _server_status(self, local: Mapping[str, Any], status: Mapping[str, Any]) -> dict[str, Any]:
        """The server's ``status`` as the window shows it, remembered for :meth:`local_status`.
        A read made here after the server's last one is still the last one."""

        reading = bool(status.get("reading"))
        last = _later_attempt(local.get("last_attempt"), status.get("last_attempt"))
        shown = {**status, "reading_on_server": reading, "last_attempt": last}
        facts: dict[str, Any] = {
            key: shown[key] for key in (*_SERVER_FACTS, "last_attempt") if key in shown
        }
        self._server_said = (status.get("read_key"), reading, facts)
        return shown

    def _control_through_reader(
        self,
        operation: str,
        local_call: Callable[[], Mapping[str, Any]],
        arguments: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        local = plex_plays_operations.status(self.service())
        try:
            server = self._server_for(local)
            if server is None:
                return local_call()
            answer = server.call(operation, {} if arguments is None else arguments)
        except DesktopServerUnavailable as error:
            return {"status": "busy", "message": str(error), "plays": local}
        plays = answer.get("plays")
        return (
            {**answer, "plays": self._server_status(local, plays)}
            if isinstance(plays, Mapping)
            else answer
        )

    def read_now(self, *, again: bool = False) -> Mapping[str, Any]:
        service = self.service()
        if self._safe_mode():
            return {
                "status": "not_configured",
                "message": "Safe Mode is on, so nothing is read from Plex.",
                "plays": plex_plays_operations.status(service),
            }
        if again:
            return self._control_through_reader(
                plex_plays_operations.READ,
                lambda: plex_plays_operations.read_now(service, again=True),
                {"again": True},
            )
        return plex_plays_operations.read_now(service)

    def read_all_again(self) -> Mapping[str, Any]:
        """Read all plays again (the whole history twice; see ``application/plex_plays``)."""

        return self.read_now(again=True)

    def pause(self) -> Mapping[str, Any]:
        return self._control_through_reader(
            plex_plays_operations.PAUSE, lambda: plex_plays_operations.pause(self.service())
        )

    def continue_read(self) -> Mapping[str, Any]:
        service = self.service()
        if self._safe_mode():
            return {
                "status": "not_configured",
                "message": "Safe Mode is on, so nothing is read from Plex.",
                "plays": plex_plays_operations.status(service),
            }
        return self._control_through_reader(
            plex_plays_operations.CONTINUE, lambda: plex_plays_operations.continue_read(service)
        )

    def cancel(self) -> Mapping[str, Any]:
        return self._control_through_reader(
            plex_plays_operations.CANCEL, lambda: plex_plays_operations.cancel(self.service())
        )

    def start_schedule(self) -> bool:
        if self._safe_mode():
            return False
        return plex_plays_operations.start_schedule(self.service(), first_delay=FIRST_CHECK_SECONDS)

    def stop(self, *, timeout: float = 0.25) -> None:
        with self._lock:
            service = self._service
        if service is not None:
            plex_plays_operations.stop_schedule(service, timeout=timeout)


def plays_control(window: object) -> DesktopPlexPlays:
    """The window's one control (made on first use)."""

    found = window.__dict__.get("_plex_plays_control")
    if not isinstance(found, DesktopPlexPlays):
        found = DesktopPlexPlays(window)
        window.__dict__["_plex_plays_control"] = found
    return found


def start_freshness(window: object) -> threading.Thread | None:
    """Start the hourly check of Plex plays on a thread of its own (never in Safe Mode or
    after the window began to close)."""

    if getattr(window, "_safe_mode", False) or window.__dict__.get("_components_shut_down"):
        return None
    control = plays_control(window)
    thread = threading.Thread(
        target=control.start_schedule, name="mp3-cleaner-plex-plays-start", daemon=True
    )
    thread.start()
    return thread


def stop_freshness(window: object) -> None:
    found = window.__dict__.get("_plex_plays_control")
    if isinstance(found, DesktopPlexPlays):
        found.stop()


__all__ = [
    "START_DELAY_MS",
    "DesktopPlexPlays",
    "plays_control",
    "start_freshness",
    "stop_freshness",
]
