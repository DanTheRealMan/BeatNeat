"""A fresh choice for one confirmed Undo of mapped songs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from beatneat.application.media_server_settings import navidrome_reads_first
from beatneat.ui.write_confirmation import WriteConfirmationSpec, spec_from_legacy
from beatneat.ui.write_dialog import WriteDialogSpec

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.review_progress import StepRelay


class UndoPreflight:
    """Settle Cancel and the first write together. The verified write cannot be interrupted."""

    def __init__(self, steps: StepRelay) -> None:
        self._steps = steps
        self._lock = Lock()
        self._cancelled = False
        self._writing = False

    def cancel(self) -> bool:
        with self._lock:
            if self._writing:
                return False
            self._cancelled = True
            return True

    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def progress(self, message: str) -> None:
        if not self._writing:
            self._steps.emit_cancellable(True)
        self._steps.emit_step(message)

    def begin_write(self, message: str) -> bool:
        with self._lock:
            if self._cancelled:
                return False
            self._writing = True
        self._steps.emit_cancellable(False)
        self._steps.emit_step(message)
        return True


def confirm_apply_undo(
    window: MainWindow,
    spec: WriteDialogSpec | WriteConfirmationSpec,
    paths: Sequence[Path] | None,
    *,
    ask: Callable[..., bool],
) -> bool | None:
    """None cancels. Only an explicit tick allows this Undo without proof of the move."""
    connection = window._user_settings.media_server_navidrome
    # A Review receipt can rule out isolated edits. A grouped Activity row can lack paths.
    if not connection.enabled or (
        paths is not None and not any(navidrome_reads_first(connection, p) for p in paths)
    ):
        return False if ask(window, spec) else None
    structured = spec_from_legacy(spec) if isinstance(spec, WriteDialogSpec) else spec
    choice = replace(
        structured,
        steps=(
            "Check that Navidrome can read the move before restoring the old tags.",
            *structured.steps,
        ),
        optional_choice=(
            "Write now if Navidrome can't read the move. Navidrome loses the plays of these songs."
        ),
    )
    write_now = False

    def record(ticked: bool) -> None:
        nonlocal write_now
        write_now = ticked is True

    return write_now if ask(window, choice, on_choice=record) else None


def waiting_for_navidrome(message: str) -> bool:
    """A refusal before writing, or a return that is waiting for the tags."""
    return (
        message.startswith(("Navidrome hasn't read the move yet.", "Navidrome isn't answering."))
        or "Undo the rest when Navidrome answers." in message
    )
