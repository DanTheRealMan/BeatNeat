"""Final frame repairs whose cleanup waits (0.8.64): the notice, Try again now, Keep both copies.

A final frame repair keeps two full copies of the original until the repaired file was read and
judged: the backup, and the original moved aside beside the file. When the file can't be checked
(a read error, a share that did not answer, or the file changed after the repair), that step
waits, and each start tries again.

The owner sees it:

* a notice in Needs you (``WindowBanners.repair_cleanup``). It says why, in plain words, and that
  both copies are kept. The waiting cleanups are read again after the start and after every step
  that may start or end one (:func:`check_repair_cleanups`): a frame repair, its Undo, a Full
  Auto run, and an Apply that planned a final frame repair (done, or put back). So the notice
  comes, and goes, with them;
* **Try again now** runs the step now, as a start does;
* **Keep both copies** stops the retries and keeps both copies as they are (nothing is deleted).
  If the repaired file's last check failed, the next audit checks it again.

Both actions change the database, so they are refused while this window is read-only. Reads and
actions run off the GUI thread, one at a time.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Slot

from beatneat.application.home_overview import plural
from beatneat.ui.service_task import TaskRunner


def check_repair_cleanups(window: Any) -> None:
    """Read the waiting repair cleanups of ``window`` again (a window without the controller, such
    as a test double, has nothing to read)."""

    cleanups = getattr(window, "repair_cleanup_controller", None)
    if cleanups is not None:
        cleanups.check()


class RepairCleanupController(QObject):
    """The waiting repair cleanups of one window (see the module)."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._again = False

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def check(self) -> None:
        """Read the waiting cleanups and show the notice, or remove it when none waits."""

        if not self._start("read", lambda _service: None):
            self._again = True  # a read or an action runs: read once more after it

    @Slot()
    def try_again(self) -> None:
        if not self._refused():
            self._start("retry", lambda service: service.retry_frame_trim_cleanups())

    @Slot()
    def keep_copies(self) -> None:
        if self._refused():
            return

        def keep(service: Any) -> object:
            kept = 0
            for owed in service.frame_trim_cleanups_owed():
                kept += bool(service.keep_frame_trim_copies(owed["operation_id"])["kept"])
            return kept

        self._start("keep", keep)

    def _refused(self) -> bool:
        lease = getattr(self._window, "writer_lease_controller", None)
        return lease is not None and lease.change_refused(
            self._say_refused, action="finish the repair cleanup", ask=True
        )

    def _say_refused(self, message: str) -> None:
        self._window.banners.problem("The repair cleanup did not start", message)

    def _start(self, phase: str, act: Callable[[Any], object]) -> bool:
        factory = self._window._create_ui_automation_service

        def work(_progress: object) -> tuple[object, list[dict[str, Any]]]:
            service = factory()
            try:
                done = act(service)
                return done, service.frame_trim_cleanups_owed()
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        return self._runner.start(phase, work)

    @Slot(str, object)
    def _on_done(self, phase: str, result: object) -> None:
        done, owed = result if isinstance(result, tuple) else (None, [])
        self._window.banners.repair_cleanup(len(owed), self.try_again, self.keep_copies)
        shell = getattr(self._window, "shell", None)
        if phase == "retry" and isinstance(done, dict) and shell is not None:
            waiting = len(owed)
            shell.announce(
                "Repair cleanup tried again",
                "Finished: every waiting cleanup."
                if not waiting
                else f"Still waiting: {plural(waiting, 'repaired file', 'repaired files')} could "
                "not be checked. Both copies of the original are kept.",
            )
        elif phase == "keep" and isinstance(done, int) and shell is not None:
            if done:
                shell.announce(
                    "Both copies kept",
                    f"{plural(done, 'repair', 'repairs')} stopped trying: both copies of the "
                    "original are kept, and nothing was deleted. "
                    + (
                        "If the repaired file's last check failed, the next audit checks it again."
                        if done == 1
                        else "Where a repaired file's last check failed, the next audit checks it "
                        "again."
                    ),
                )
            else:  # finished meanwhile: an Undo, or a cleanup another step completed
                shell.announce(
                    "Nothing was waiting", "No repair cleanup was waiting, so nothing changed."
                )
        if self._again:
            self._again = False
            self.check()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        if phase != "read":
            # Such as a repaired file another program holds: the notice is read again, so it
            # shows what still waits.
            self._window.banners.problem("The repair cleanup did not finish", message[:2000])
            self._again = True
        if self._again:
            self._again = False
            self.check()
