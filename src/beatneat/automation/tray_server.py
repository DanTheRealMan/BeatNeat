"""Expose safe process-local state from the regular guarded API process."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from beatneat.application.local_peer import Channel
from beatneat.application.service_control import Origin
from beatneat.application.startup_progress import StartupEvent
from beatneat.automation.status_channel import Host
from beatneat.installation_guard import InstallationGuard
from beatneat.tray_runtime import installation_id

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_host: Host | None = None


@contextmanager
def serving(port: int, origin: Origin, guard: InstallationGuard) -> Iterator[Host]:
    global _host
    host = Host(
        installation_id(guard), port, origin, check=lambda: guard.check_entrypoint(force=True)
    )
    with host.publishing(), Channel(f"server-{port}", host.respond):
        _host = host
        try:
            yield host
        finally:
            _host = None


def progress(event: StartupEvent) -> None:
    if (host := _host) is not None:
        host.status.startup(event)
        host.changed.set()


def ready(service: AutomationService, review_port: int | None) -> None:
    if (host := _host) is not None:
        host.attach(service, review_port=review_port)


def updating() -> None:
    if (host := _host) is not None:
        host.status.update_waiting()
        host.changed.set()


@contextmanager
def watch_session(service: AutomationService) -> Iterator[None]:
    from beatneat.application.session_end import SessionEnd, server_window

    host = _host
    if host is None or host.stop is None:
        yield
        return
    hold = SessionEnd(host.stop.hold_for_session_end, service.activity.media_writes_in_flight)
    with server_window(hold):
        yield
