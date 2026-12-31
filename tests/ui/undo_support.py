"""Review's Undo looks for the last change in the background, then puts the file back."""

from __future__ import annotations

from typing import Any


def undo_ended(controller: Any) -> bool:
    """Whether a pressed Undo has ended: its look for the last change, and the work itself (its
    own, or Activity's for a change with several parts)."""

    activity = getattr(controller._window, "activity_controller", None)
    return (
        not controller._last_change.busy
        and controller.mutation_job.thread is None
        and not (activity is not None and activity._undo_runner.busy)
    )
