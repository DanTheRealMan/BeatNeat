"""Wait for an installer reservation without opening the application database."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Event, Thread

# 0.8.64: one cancellation for the whole start (the waiting screen's Close is its Cancel).
from beatneat.application.startup_progress import StartupCancelled

_FIRST_RECHECK_SECONDS = 2.0
_MAX_RECHECK_SECONDS = 10.0
# 0.8.64 (T1015c): Close during the installation check is noticed this often (seconds).
_CLOSE_POLL_SECONDS = 0.02

__all__ = ["StartupAdmission", "StartupCancelled", "StartupRestartRequired"]


class StartupRestartRequired(Exception):
    """The running installation changed while it waited to start."""


@dataclass(frozen=True, slots=True)
class StartupAdmission:
    update_pending: Callable[[], bool]
    installation_is_current: Callable[[], bool]
    published_installation_is_current: Callable[[], bool] | None = None

    def wait(self, cancelled: Event, show_wait: Callable[[], None]) -> None:
        """Only continue after the marker is gone and this is still the active installation."""
        pending = self.update_pending()
        verify = self.installation_is_current
        waiting = False
        pause = _FIRST_RECHECK_SECONDS
        while True:
            while pending:
                if not waiting:
                    waiting = True
                    show_wait()
                    if self.published_installation_is_current is not None:
                        verify = self.published_installation_is_current
                if cancelled.wait(pause):
                    raise StartupCancelled
                pending = self.update_pending()
                pause = min(pause * 2, _MAX_RECHECK_SECONDS)
            if cancelled.is_set():
                raise StartupCancelled
            current = _check_unless_closed(verify, cancelled)
            if not current:
                raise StartupRestartRequired
            # A drain can publish a reservation while the package is being verified.
            pending = self.update_pending()
            if not pending:
                return


def _check_unless_closed(verify: Callable[[], bool], cancelled: Event) -> bool:
    """``verify()``, unless Close comes first (0.8.64, T1015c): the check runs on a daemon
    thread and Close returns at once, whatever the check later finds (it only reads the
    installation's files; nothing waits for it). Close during the check wins over its result."""

    outcome: list[bool] = []
    failure: list[BaseException] = []
    done = Event()

    def check() -> None:
        try:
            outcome.append(verify())
        except BaseException as error:  # handed to the waiting thread
            failure.append(error)
        finally:
            done.set()

    Thread(target=check, name="startup-installation-check", daemon=True).start()
    while not done.wait(_CLOSE_POLL_SECONDS):
        if cancelled.is_set():
            raise StartupCancelled
    if cancelled.is_set():
        raise StartupCancelled
    if failure:
        raise failure[0]
    return outcome[0]
