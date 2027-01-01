"""Follow a run that a schedule started, through the end of its program (0.9.11)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

# Where a run stopped because its program went away, and not because somebody wanted it.
_PROGRAM_WENT: Final = frozenset({"drain", "closing"})
WORKS: Final = frozenset({"queued", "running", "paused"})


def followed(service: AutomationService, run_id: str) -> Mapping[str, Any] | None:
    """The run as it is now, without its items. One whose program ended goes on, and one that the
    person paused waits for them. None: its record is gone."""

    try:
        run = service.get_operation_run(run_id, items_limit=0)
    except ValueError:
        return None
    went = run.get("status") == "interrupted" or (
        run.get("status") == "paused" and run.get("stop_reason") in _PROGRAM_WENT
    )
    if went and run.get("pause_origin") != "user":
        return service.resume_operation_run(run_id)
    return run


__all__ = ["WORKS", "followed"]
