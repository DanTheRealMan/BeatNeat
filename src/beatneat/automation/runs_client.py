"""``beatneat automation runs``: operation runs on the running API server (0.7.78).

A terminal client of the server's run routes (``automation/runs.py``): ``submit`` an operation
(its arguments as with ``automation call``), ``get`` / ``list`` runs, ``cancel``, ``pause``,
``resume``, and ``wait`` for a run while printing its progress to stderr. The run belongs to the
server. Closing the terminal or killing the client leaves it running. Read the result again
with ``get``.

0.8.22: ``continue`` is the user-facing word for ``resume``, and the progress line names the
percentage of the whole scope and the estimated time left. 0.8.61: the controls are Pause,
Continue and Cancel (``cancel`` discards the run's progress); ``stop`` is a deprecated alias of
``pause``, and the line is the run's own ("524 of 845 files done · 62% · about 8 min left").

It never opens the database. The server and its full-access token are found as ``automation
drain`` finds them (``--url`` / ``--token``, ``BEATNEAT_API_TOKEN``, the published connection
and token files, the OS credential store); the token is never printed. Exit status: 0 done (for
``wait``: the run completed), 1 the run ended otherwise or ``--wait`` ran out, 2 the server could
not be reached or refused the request.
"""

from __future__ import annotations

import time
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Any, Final

from beatneat.application.job_progress import progress_text, time_left_text

from .drain_client import DrainClient

# 0.8.60: "refused": its operation refused it before any work (nothing changed).
TERMINAL: Final = frozenset({"completed", "failed", "refused", "cancelled", "interrupted"})
# Below the client's 30 s request timeout.
WAIT_SLICE_SECONDS: Final = 3.0


class RunsClient(DrainClient):
    """The server's ``/v1/operations/runs`` routes (see the module)."""

    def submit(self, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/v1/operations/runs/submit",
            {"operation": operation, "arguments": dict(arguments)},
        )
        return result if isinstance(result, dict) else {}

    def get(
        self,
        run_id: str,
        *,
        items_offset: int = 0,
        items_limit: int = 100,
        wait_seconds: float = 0.0,
    ) -> dict[str, Any]:
        query = urllib.parse.urlencode(
            {
                "items_offset": int(items_offset),
                "items_limit": int(items_limit),
                "wait_seconds": float(wait_seconds),
            }
        )
        result = self._request(
            "GET", f"/v1/operations/runs/{urllib.parse.quote(run_id, safe='')}?{query}"
        )
        return result if isinstance(result, dict) else {}

    def list(
        self,
        *,
        status: str | None = None,
        operation: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        values: dict[str, Any] = {"limit": int(limit), "offset": int(offset)}
        if status:
            values["status"] = status
        if operation:
            values["operation"] = operation
        result = self._request("GET", f"/v1/operations/runs?{urllib.parse.urlencode(values)}")
        return result if isinstance(result, dict) else {}

    def control(
        self, run_id: str, action: str, *, paused_segment: int | None = None
    ) -> dict[str, Any]:
        if action not in {"cancel", "pause"}:
            raise ValueError(f"Unknown run action: {action}")
        route = f"/v1/operations/runs/{urllib.parse.quote(run_id, safe='')}/{action}"
        if paused_segment is not None:
            if action != "cancel":
                raise ValueError("Only Cancel accepts a paused segment.")
            route += "?" + urllib.parse.urlencode({"paused_segment": paused_segment})
        result = self._request("POST", route, {})
        return result if isinstance(result, dict) else {}

    def resume(self, run_id: str, arguments: Mapping[str, Any] | None) -> dict[str, Any]:
        body: dict[str, Any] = {} if arguments is None else {"arguments": dict(arguments)}
        result = self._request(
            "POST", f"/v1/operations/runs/{urllib.parse.quote(run_id, safe='')}/resume", body
        )
        return result if isinstance(result, dict) else {}

    def wait_for(
        self,
        run_id: str,
        *,
        wait_seconds: float,
        progress: Callable[[str], None] = lambda _message: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> dict[str, Any]:
        """Poll in short slices so an unchanged job still reports how long it has waited."""

        deadline = clock() + max(0.0, float(wait_seconds))
        last = ""
        while True:
            remaining = max(0.0, deadline - clock())
            document = self.get(
                run_id, items_limit=0, wait_seconds=min(WAIT_SLICE_SECONDS, remaining)
            )
            message = progress_line(document)
            if message != last:
                progress(message)
                last = message
            if document.get("status") in TERMINAL or document.get("status") == "paused":
                return self.get(run_id, items_limit=100)
            if clock() >= deadline:
                return document


def progress_line(document: Mapping[str, Any]) -> str:
    """One line about a run: its status, its share of the whole scope and the time left
    (0.8.22), its items and stage (without items: its position)."""

    found = document.get("progress")
    progress: Mapping[str, Any] = found if isinstance(found, dict) else {}
    total = progress.get("items_total")
    done = (progress.get("items_completed") or 0) + (progress.get("items_failed") or 0)
    parts = [f"{document.get('operation')} {document.get('run_id')}: {document.get('status')}"]
    if "quiet_seconds" in progress and progress.get("line"):
        # A live line already includes the step, wait, position and any requested stop.
        return ", ".join([*parts, str(progress["line"])])
    scope_done, scope_total = progress.get("done"), progress.get("total")
    scope_shown = False
    unit = progress.get("unit_name")
    if not isinstance(unit, str) or not unit:
        unit = "items" if total else "steps"
    if isinstance(scope_done, int) and isinstance(scope_total, int) and scope_total > 0:
        scope_shown = True
        # 0.8.61: "524 of 845 files done · 62%", then the time left ("Estimating…" first).
        parts.append(progress_text(scope_done, scope_total, unit))
        if document.get("status") == "running" and scope_done < scope_total:
            eta = progress.get("eta_seconds")
            parts.append(time_left_text(float(eta) if isinstance(eta, int | float) else None))
    elif isinstance(scope_done, int) and document.get("status") == "running" and not total:
        scope_shown = True
        parts.append(progress_text(scope_done, None, unit))
    # The older counts say the same as the scope line, so they show only without it.
    if total and not scope_shown:
        parts.append(f"{done}/{total} items")
    if progress.get("stage"):
        parts.append(str(progress["stage"]))
    # 0.7.81: a run without items (maintenance.database.prune) reports a position and a phase.
    position = progress.get("position")
    if not total and isinstance(position, dict) and isinstance(position.get("total"), int):
        if not scope_shown:
            parts.append(f"{position.get('done')}/{position['total']}")
        if isinstance(progress.get("message"), str) and progress["message"]:
            parts.append(str(progress["message"]))
    requested = progress.get("stop_requested")
    if requested:
        word = "cancel" if requested == "cancel" else "pause"
        parts.append(f"{word} requested")
    waiting = progress.get("waiting_for")
    if isinstance(waiting, dict) and waiting.get("error"):
        parts.append(f"waiting: {waiting['error']}")
    return ", ".join(parts)
