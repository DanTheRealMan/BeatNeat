"""Wait for a confirmed cover run on a desktop worker and relay its controls.

0.8.61: the controls are Pause (``pause``: the run keeps its progress for Continue) and Cancel
(``cancel``: the run ends and its progress is discarded, leaving completed covers in place).
``stop`` is read as Pause.
"""

from __future__ import annotations

from queue import Empty, SimpleQueue
from typing import Any

from beatneat.ui.service_task import Progress
from beatneat.ui.tool_server_service import ToolService

COVER_CANCEL_NOTE = (
    "Files already written stay written. If their backups are kept, Undo can still put them back."
)

_TERMINAL = frozenset({"paused", "completed", "failed", "refused", "cancelled", "interrupted"})


def wait_for_cover_run(
    service: ToolService,
    run: dict[str, Any],
    requests: SimpleQueue[str],
    progress: Progress,
) -> dict[str, Any]:
    """Keep worker polling bounded and treat a finished run as authoritative."""
    run_id = str(run["run_id"])
    while run["status"] not in _TERMINAL:
        current = run.get("progress") or {}
        progress(
            int(current.get("done") or 0),
            int(current.get("total") or 0),
            "Writing and verifying album covers",
        )
        try:
            action = requests.get_nowait()
        except Empty:
            action = ""
        try:
            if action in {"pause", "stop"}:
                service.pause_operation_run(run_id)
            elif action == "cancel":
                service.cancel_operation_run(run_id)
        except ValueError:
            run = service.get_operation_run(run_id)
            if run["status"] not in _TERMINAL:
                raise
        run = service.get_operation_run(run_id, wait_seconds=0.3)
    while not requests.empty():
        requests.get_nowait()
    return run
