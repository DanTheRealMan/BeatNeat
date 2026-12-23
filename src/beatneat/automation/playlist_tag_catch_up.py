"""Read the BPM, key and mood tags of songs no scan has read yet, in the background (0.9.7).

Rules on BPM, key or mood in a playlist recipe match only songs whose tags were read
(``inventory_records.playlist_audio_ready``). A scan reads them for every file it reads, but it
does not read an unchanged file again, so songs scanned before 0.8.54 (and songs whose facts a
later change reset) waited for **Read BPM, key and mood tags** (``plex.playlists.tags.read``).

**What happens.** The process that holds the database writer (the desktop, or the automation
server) looks every few minutes. When Library songs wait for their tags that no read tried
lately, it starts that same read as a background run (named by :data:`SCHEDULE_NAME`): Activity
shows it with Pause, Continue and Cancel. It reads slowly and gives way to other work
(``automation/plex_playlist_tag_reads``), and each chunk it finishes is kept, so it carries on
where it stopped. Nobody waits for it to be idle: a drain (Take over writing) pauses it at its
next chunk and the next writer's look continues it (``automation/activity.BACKGROUND_SCHEDULES``).

**Once.** The read remembers the songs whose tags it could not read by their identity, for a
week (``plex_playlist_tag_reads.TriedSongs``); the look starts it only for songs not tried, so a
flag reset elsewhere never makes it read every unreadable song again. A storage outage is not a
try: the read pauses itself as ``source_unreachable``, and the look continues it once the
folders answer again.

**The user decides.** A read the user paused waits for the user's Continue. A read the user
cancelled, or one that failed, is not started again for a day. A read paused by a closing window,
a drain or an outage, or left behind by a program that ended, is continued by the next look,
wherever the writer is.

**The writer only.** Like the overnight measurement's look (``overnight_measure_operations``),
each look is admitted under a writer permit and its changes are fenced to this process's lease;
its Continue names the segment and the stop reason it saw, so it is never taken for a person's
Continue and never continues a run that moved on.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.volume_reachability import forget_volume_answers, volume_answers
from beatneat.automation.overnight_measure_operations import may_write
from beatneat.automation.plex_playlist_tag_reads import (
    BACKGROUND_SCHEDULE,
    OPERATION,
    unread_playlist_tag_count,
    untried_playlist_tag_count,
)
from beatneat.automation.runs import NotWriterError, unreachable_roots
from beatneat.automation.writer_permit import WriterPermit

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

# The schedule's name in the runs it starts (``automation/runs.SCHEDULED_BY``): a server's
# restart pass leaves them to this look.
SCHEDULE_NAME: Final = BACKGROUND_SCHEDULE
POLL_SECONDS: Final = 300.0
FIRST_DELAY_SECONDS: Final = 120.0
# A read the user cancelled (or one that failed) is not started again for this long.
RETRY_AFTER: Final = timedelta(days=1)
_USER_PAUSE: Final = "paused"
_USER_ORIGIN: Final = "user"
_OUTAGE: Final = "source_unreachable"
_WAITING: Final = frozenset({"queued", "running"})


def decide(
    unread: int,
    untried: int,
    latest: Mapping[str, Any] | None,
    *,
    now: datetime,
    storage_back: bool | None = None,
) -> tuple[str, str | None]:
    """What to do: ``(reason, action)`` with action ``start``, ``continue`` or None.

    ``unread``: the Library songs waiting for their tags; ``untried``: those no read tried
    lately at their identity; ``latest``: the newest ``plex.playlists.tags.read`` run's document
    (any origin, after a run nobody executes was marked interrupted); ``storage_back``: for a run
    an outage paused, whether its folders answer now."""

    if latest is not None:
        status = str(latest.get("status") or "")
        if status in _WAITING:
            return "reading", None
        if status in {"paused", "interrupted"}:
            reason = _observed_reason(latest)
            if reason == _USER_PAUSE or latest.get("pause_origin") == _USER_ORIGIN:
                return "paused_by_you", None
            if unread <= 0:
                return "nothing_to_read", None
            if reason == _OUTAGE and storage_back is not True:
                return "waiting_for_storage", None
            return "continue", "continue"
    if unread <= 0:
        return "nothing_to_read", None
    if latest is not None and str(latest.get("status") or "") in {
        "cancelled",
        "failed",
        "refused",
    }:
        finished = _moment(latest.get("finished_at") or latest.get("submitted_at"))
        if finished is not None and now - finished < RETRY_AFTER:
            return "declined_recently", None
    if untried <= 0:
        return "already_read", None
    return "start", "start"


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _observed_reason(latest: Mapping[str, Any]) -> str | None:
    """The stop reason the run's Continue is checked against (as the overnight look's)."""

    reason = latest.get("interrupted_reason") if latest.get("status") == "interrupted" else None
    reason = reason or latest.get("stop_reason")
    return str(reason) if reason else None


def latest_read(service: AutomationService) -> dict[str, Any] | None:
    """The newest tag read's document; one its program left queued or running is marked
    interrupted first (only by the writer), so it never reads as running for good."""

    listing = service.list_operation_runs(operation=OPERATION, limit=1)
    runs = listing.get("runs") or ()
    if not runs:
        return None
    run_id = str(runs[0]["run_id"])
    service.operation_runs.reconcile_stale_runs((run_id,))
    return dict(service.get_operation_run(run_id, items_limit=0))


def _storage_back(latest: Mapping[str, Any] | None) -> bool | None:
    if latest is None or latest.get("stop_reason") != _OUTAGE:
        return None
    roots = unreachable_roots(latest.get("result"))
    back = bool(roots) and all(volume_answers(Path(root)) for root in roots)
    if back:
        forget_volume_answers()  # the read asks again, not its cached "away"
    return back


def tick(
    service: AutomationService,
    *,
    transport: str = "schedule",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Look once (see the module): start or continue the background read when it is due."""

    if not may_write(service):
        return {"status": "not_writer", "steps": []}
    # The lease must be this process's in the database too, not only in its cached flag.
    permit = WriterPermit.admit(service)
    if permit is None:
        return {"status": "not_writer", "steps": []}
    try:
        with service.operation_runs.fenced(permit):
            return _look(service, transport=transport, now=now or datetime.now(UTC))
    except NotWriterError:
        return {"status": "not_writer", "steps": []}


def _look(service: AutomationService, *, transport: str, now: datetime) -> dict[str, Any]:
    latest = latest_read(service)
    unread = unread_playlist_tag_count(service)
    untried = untried_playlist_tag_count(service, unread, now=now.timestamp())
    reason, action = decide(unread, untried, latest, now=now, storage_back=_storage_back(latest))
    if action is None:
        return {"status": reason, "unread": unread, "steps": []}
    step: dict[str, Any] = {"action": action, "kind": "playlist tags"}
    try:
        if action == "continue" and latest is not None:
            # The segment and stop reason this look saw: a run that moved on since (the user
            # paused or continued it) is refused, and this Continue is no person's.
            document = service.operation_runs.resume(
                str(latest["run_id"]),
                segment=int(latest["segment"]),
                stop_reasons=(_observed_reason(latest),),
            )
        else:
            document = service.submit_operation_run(
                OPERATION, {}, transport=transport, scheduled_by=SCHEDULE_NAME
            )
        step["run_id"] = document.get("run_id")
        step["outcome"] = "done"
    except NotWriterError:
        raise
    except ValueError as error:
        # A run another process continued first, one that ended or moved on meanwhile: said,
        # never raised; the next look decides again.
        step["outcome"] = "refused"
        step["message"] = str(error)[:300]
    return {"status": reason, "unread": unread, "steps": [step]}


def start_monitor(
    service_factory: Any,
    *,
    transport: str,
    paused: Any,
    report: Any = None,
    first_delay_seconds: float = FIRST_DELAY_SECONDS,
) -> Any:
    """The look on a daemon thread every :data:`POLL_SECONDS` (the overnight measurement's
    monitor; ``paused`` skips a look: a draining server, a window that does not write)."""

    from beatneat.automation.overnight_measure_operations import OvernightMeasureMonitor

    monitor = OvernightMeasureMonitor(
        tick=lambda: tick(service_factory(), transport=transport),
        paused=paused,
        poll_seconds=POLL_SECONDS,
        first_delay_seconds=first_delay_seconds,
        report=report,
        thread_name="beatneat-playlist-tag-catch-up",
        label="playlist tag read",
    )
    monitor.start()
    return monitor


__all__ = [
    "FIRST_DELAY_SECONDS",
    "POLL_SECONDS",
    "RETRY_AFTER",
    "SCHEDULE_NAME",
    "decide",
    "latest_read",
    "start_monitor",
    "tick",
]
