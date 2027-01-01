"""Wait for a confirmed cover run on a desktop worker and relay its controls.

0.8.61: the controls are Pause (``pause``: the run keeps its progress for Continue) and Cancel
(``cancel``: the run ends and its progress is discarded, leaving completed covers in place).
``stop`` is read as Pause.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from queue import Empty, SimpleQueue
from typing import Any, Final

from beatneat.automation.desktop_server import (
    DesktopRunUnconfirmed,
    DesktopServerDisconnected,
    DesktopServerRefused,
    DesktopServerUnavailable,
    DesktopVersionMismatch,
)
from beatneat.ui import review_messages as words
from beatneat.ui.join_status import display_status
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping
from beatneat.ui.tool_server_service import ToolService

COVER_CANCEL_NOTE = words.COVERS_WRITE_CANCEL_NOTE.text

_TERMINAL = frozenset({"paused", "completed", "failed", "refused", "cancelled", "interrupted"})
# An album with more tracks than this is planned by the server as a run: each file is read in
# full, and one request waits only some seconds for its answer.
ONE_REQUEST_TRACKS: Final = 20


def as_run(service: Any) -> dict[str, Progress]:
    """The argument that lets the server do this as a run with progress, instead of one request
    that ends while the server still works. In this window the call takes as long as it needs."""

    if not getattr(service, "writes_via_server", False):
        return {}
    return {"progress": lambda _done, _total, _text: None}


def no_answer(error: Exception) -> bool:
    """Whether the server that writes did not answer: it would not for the other tracks either."""

    return isinstance(
        error, DesktopServerDisconnected | DesktopRunUnconfirmed | DesktopVersionMismatch
    )


def album_refused(error: Exception) -> bool:
    """Whether the plan of this one album was refused, with a reason. False: the server that
    writes does not answer, or can't work now. That says nothing about the album."""

    if isinstance(error, DesktopServerRefused):
        return error.status in {400, 404, 422}
    return not isinstance(error, DesktopServerUnavailable)


def refusal_words(error: Exception) -> str:
    """Why the plan of an album was refused. The service names a picture by its SHA-256; here it
    is the picture the person saw."""

    text = str(error)
    return words.COVER_LEFT_PICTURE() if "SHA-256" in text else display_status(text)


def ended_early(answer: Mapping[str, Any]) -> str:
    """What to say when a run through the server ended without a result ("": it has one). It was
    cancelled or paused in Activity while it waited for its turn, so it did nothing yet."""

    if not (answer.get("cancelled") or answer.get("status") in {"cancelled", "paused"}):
        return ""
    paused = answer.get("status") == "paused" or answer.get("desktop_paused_run_id")
    return words.COVER_RUN_PAUSED() if paused else words.COVER_RUN_CANCELLED()


class PlanEnded(Exception):
    """The run that made a plan was cancelled or paused in Activity: there is no plan."""


def finished_plan(answer: dict[str, Any]) -> dict[str, Any]:
    """``answer`` when it is a plan. Raises ``PlanEnded`` with what to say when its run ended
    before it made one."""

    if ended := ended_early(answer):
        raise PlanEnded(ended)
    return answer


def plans_let_go(service: Any, documents: Sequence[Mapping[str, Any]]) -> int:
    """How many of these cover plans, from the first one on, can't be written any more.

    The service keeps the pictures of its plans in limited memory and lets go of the oldest. In
    this window it can be asked; the server's memory is counted here with the same limits."""

    if not getattr(service, "writes_via_server", False):
        gone = (
            index
            for index, plan in enumerate(documents)
            if service.held_artwork_plan_image(str(plan["confirmation_id"])) is not None
        )
        return next(gone, len(documents))
    from beatneat.automation import service as backend

    kept = size = 0
    for plan in reversed(documents):
        size += int(plan.get("byte_count") or 0)
        size += sum(
            int(image.get("size_bytes") or 0) for image in entries(plan.get("companion_images"))
        )
        if (
            size > backend._ARTWORK_PLAN_CACHE_MAX_BYTES
            or kept == backend._ARTWORK_PLAN_CACHE_MAX_PLANS
        ):
            break
        kept += 1
    return len(documents) - kept


def not_reached(run: Mapping[str, Any], tracks: Sequence[int]) -> int:
    """From which plan on a paused or cancelled run did nothing yet; ``tracks`` has the number of
    tracks of each plan. All plans count as reached when the run ended in any other way."""

    if run["status"] not in {"paused", "cancelled"}:
        return len(tracks)
    done = int(mapping(run.get("result")).get("completed_count") or 0)
    for index, count in enumerate(tracks):
        if done <= 0:
            return index
        done -= count
    return len(tracks)


def plex_changed(result: Mapping[str, Any]) -> bool:
    """Whether a finished write may have changed a poster in Plex."""

    posters = mapping(result.get("plex_posters"))
    return bool(posters.get("updated") or posters.get("open"))


def plex_words(result: Mapping[str, Any]) -> str:
    """What a write did to the posters in Plex that it was asked to update."""

    posters = mapping(result.get("plex_posters"))
    updated, missing, left = (
        int(posters.get(state) or 0) for state in ("updated", "not_in_plex", "open")
    )
    if not (updated or missing or left):
        return words.COVER_PLEX_NOT_ASKED()
    parts = (
        words.COVER_PLEX_UPDATED(n=updated) if updated else "",
        words.COVER_PLEX_MISSING(n=missing) if missing else "",
        words.COVER_PLEX_OPEN(n=left, reason=str(posters.get("reason") or "")) if left else "",
    )
    return " ".join(part.strip() for part in parts if part)


def start_cover_batch(service: ToolService, albums: object, **options: Any) -> dict[str, Any]:
    """Only the writer knows the bundle id. Never guess from paths or submit it twice."""
    try:
        return service.execute_cover_only_batch(albums, **options)
    except (DesktopServerDisconnected, DesktopRunUnconfirmed) as error:
        raise type(error)(f"{error} {words.COVER_RUN_LOST()}") from error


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
            words.COVERS_WRITE_WRITING(),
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
        try:
            run = service.get_operation_run(run_id, wait_seconds=0.3)
        except (DesktopServerDisconnected, DesktopRunUnconfirmed) as error:
            raise type(error)(f"{error} {words.COVER_RUN_LOST()}") from error
    while not requests.empty():
        requests.get_nowait()
    return run
