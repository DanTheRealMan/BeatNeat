"""``library.playlists.copies.*``: the copies in other programs, renewed every night (0.9.12).

``application/playlist_nightly_copies.NightlyCopies`` does the work. Here are the operations with
their routes and tools, and the look that starts the renewal: every two minutes the program that
writes looks whether the overnight hours of Settings have begun. A copy that stayed as it was for a
reason that can pass, such as a program that doesn't answer, gets up to three tries in one night.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from fastapi import FastAPI
from pydantic import Field

from beatneat.application.playlist_contract import Document, PlaylistControls
from beatneat.application.playlist_nightly_copies import (
    MOST_TRIES,
    TRY_AGAIN,
    CopiesState,
    Night,
    NightlyCopies,
    overnight_window,
    waits_for_another_try,
)
from beatneat.automation.ai_app_limits import AI_APP_CALL
from beatneat.automation.overnight_measure_operations import may_write
from beatneat.automation.playlist_arrange_http import _Body
from beatneat.automation.playlist_arrange_operations import _required_string, _texts
from beatneat.automation.playlist_export_operations import playlist_copies
from beatneat.automation.scheduled_runs import WORKS
from beatneat.automation.writer_permit import WriterPermit

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from beatneat.automation.service import AutomationService

SCHEDULE_NAME: Final = "playlist_copies"
POLL_SECONDS: Final = 120.0
FIRST_DELAY_SECONDS: Final = 150.0
RENEW: Final = "library.playlists.copies.renew"

_COPY: Final = (
    "`copy_id`, `program` (`kodi`, `navidrome` or `jriver`), `device`, `folder`, `name`, `path` "
    "(null in JRiver), `playlist`, `playlist_name`, `written_at`, `change_id`, `every_night`, "
    "`by_app` (an AI app chose that), `blocked` (null, or why Settings keep it from being renewed: "
    "`code`, `reason` and `help`), `open` (null, or the change that stopped while it was writing "
    "this copy, with its `choices` for `library.playlists.arrange.resolve`) and `last` (null, or "
    "how its last renewal ended: `status`, `at`, `code`, `message`, `help`, `change_id`, `written` "
    "and `left_out`, the numbers of songs, and `songs`, the first few that aren't in the copy)"
)
_WAITS: Final = (
    "While BeatNeat still has to put a song back into the playlist in Plex, the copy stays (`code` "
    "`waiting_song`; `song_overdue` after 7 days)."
)
_ENDS: Final = (
    "`renewed`, `current` (nothing to do), `left` (somebody changed the copy or took it away), "
    "`kept` (the playlist is empty, gone or can't be read, something doesn't answer, or songs "
    "can't be found) or "
    "`failed` (a write stopped halfway)"
)

# (name, description, flags of the catalog row)
PLAYLIST_NIGHTLY_CATALOG: Final[tuple[tuple[str, str, dict[str, Any]], ...]] = (
    (
        "library.playlists.copies.list",
        "List the copies of playlists that BeatNeat made for Kodi, Navidrome and JRiver, and which "
        f"are renewed every night. Result: `copies` ({_COPY}), `schedule` (`start` and `end` of "
        "the overnight hours in Settings), `next_at` (null when no copy is ticked), `last_run` "
        "(null, or `at` and how many copies ended as `renewed`, `current`, `left`, `kept` and "
        "`failed`) and `unreadable` (true when BeatNeat could not read every choice; those copies "
        "aren't renewed until the person chooses them again). Safety: read-only.",
        {},
    ),
    (
        "library.playlists.copies.set",
        "Choose whether a copy is renewed every night. It is off at first. Arguments: `copy_id` "
        "from `library.playlists.copies.list` and `every_night`. Result: the copy as in the list. "
        "Safety: saves the choice; no playlist changes now. From then on BeatNeat renews the copy "
        "in the overnight hours without another question, each time with an Undo. The choice ends "
        "when the only copy is undone, and an AI app's choice when the person takes back its right "
        "to apply changes.",
        {"mutates_database": True},
    ),
    (
        RENEW,
        "Renew the copies with `every_night` now, one after the other, as BeatNeat does every "
        "night. Arguments: optional `copies` (some of their `copy_id`s). Result: `copies` as in "
        f"the list, each with its `last.status`: {_ENDS}; `counts`, `total` and `stopped`. Safety: "
        "replaces only what BeatNeat wrote there itself, reads each copy back, and never makes one "
        "that is gone. It takes no song out of a copy because it isn't found. "
        f"{_WAITS} Undo each renewal "
        "with `library.playlists.arrange.undo` and its `last.change_id`; one that was undone "
        "waits until its playlist changes.",
        {
            "mutates_media": True,
            "mutates_database": True,
            "uses_network": True,
            "confirmation": "none",
        },
    ),
)


def nightly_copies(service: AutomationService, operation: str) -> NightlyCopies:
    return NightlyCopies(playlist_copies(service, operation))


# ---- the calls -----------------------------------------------------------------------------------
def copies_list(
    copies: NightlyCopies, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    return copies.listing()


def copies_set(
    copies: NightlyCopies, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    if type(values.get("every_night")) is not bool:
        raise ValueError("every_night is true or false.")
    copy_id, app = _required_string(values, "copy_id"), AI_APP_CALL.get()
    return copies.tick(copy_id, values["every_night"], by_app=app)


def copies_renew(
    copies: NightlyCopies, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    wanted = None if values.get("copies") is None else _texts(values["copies"], "copies")
    return copies.renew(wanted, PlaylistControls(**hooks))


PLAYLIST_NIGHTLY_CALLS: Final = {
    "library.playlists.copies.list": copies_list,
    "library.playlists.copies.set": copies_set,
    RENEW: copies_renew,
}


# ---- HTTP and MCP --------------------------------------------------------------------------------
class PlaylistCopiesSetRequest(_Body):
    copy_id: str = Field(min_length=1, max_length=64)
    every_night: bool = Field(strict=True)


class PlaylistCopiesRenewRequest(_Body):
    copies: list[str] | None = Field(default=None, max_length=1000)


def add_playlist_nightly_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    """The routes of ``library.playlists.copies.*``."""

    def run(operation: str, request: _Body | None = None) -> dict[str, Any]:
        values = {} if request is None else request.model_dump(mode="json", exclude_none=True)
        result: dict[str, Any] = refusals_as_400(lambda: service.invoke(operation, values))
        return result

    @app.get("/v1/library/playlists/copies/list", tags=["library"], dependencies=dependencies)
    def library_playlists_copies_list() -> dict[str, Any]:
        """The copies for Kodi, Navidrome and JRiver, and which are renewed every night."""
        return run("library.playlists.copies.list")

    @app.post("/v1/library/playlists/copies/set", tags=["library"], dependencies=dependencies)
    def library_playlists_copies_set(request: PlaylistCopiesSetRequest) -> dict[str, Any]:
        """Choose whether a copy is renewed every night."""
        return run("library.playlists.copies.set", request)

    @app.post("/v1/library/playlists/copies/renew", tags=["library"], dependencies=dependencies)
    def library_playlists_copies_renew(request: PlaylistCopiesRenewRequest) -> dict[str, Any]:
        """Renew the copies with a nightly renewal now, each with its own Undo."""
        return run(RENEW, request)


def add_playlist_nightly_tools(
    server: MCPServer, service: Any, present: Callable[..., Any]
) -> None:
    """The MCP tools of the same operations."""

    from mcp.types import ToolAnnotations

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = service.invoke(operation, arguments)
        return result

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_playlists_copies_list() -> dict[str, Any]:
        """The copies of playlists that BeatNeat made for Kodi, Navidrome and JRiver, which of them
        are renewed every night, how that went last and when it is next."""
        return invoke("library.playlists.copies.list", {})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_playlists_copies_set(copy_id: str, every_night: bool) -> dict[str, Any]:
        """Choose whether BeatNeat renews this copy every night, without another question. Ask the
        person first."""
        return invoke(
            "library.playlists.copies.set", present(copy_id=copy_id, every_night=every_night)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_playlists_copies_renew(copies: list[str] | None = None) -> dict[str, Any]:
        """Renew the copies with a nightly renewal now. Each one replaces only what BeatNeat wrote
        there itself and has its own Undo."""
        return invoke(RENEW, present(copies=copies))


# ---- the night -----------------------------------------------------------------------------------
def tick(
    service: AutomationService, *, transport: str = "schedule", now: datetime | None = None
) -> dict[str, Any]:
    """Look once whether copies are due. Only the program that writes does anything."""

    if not may_write(service):
        return {"status": "not_writer"}
    permit = WriterPermit.admit(service)
    if permit is None:
        return {"status": "not_writer"}
    now = now or datetime.now().astimezone()
    with service.operation_runs.fenced(permit):
        return {"status": _look(service, now, transport)}


def _look(service: AutomationService, now: datetime, transport: str) -> str:
    copies = nightly_copies(service, RENEW)
    copies.tell_lost()
    if not copies.store.load().ticked:
        return "off"
    began = overnight_window(service._settings()).window_containing(now)
    if began is None:
        return "outside"
    state = copies.active()
    if not state.ticked:
        return "off"  # Settings have none of the programs, or the copies are gone
    night = state.night
    if night is None or night.window != began.isoformat():
        night = Night(began.isoformat())
    if night.done:
        return "done"

    def keep(changed: Night) -> None:
        def step(known: CopiesState) -> CopiesState:
            return replace(known, night=changed)

        copies.store.change(step, now)

    if night.run_id is not None:
        found = _run_status(service, night.run_id)
        if found in WORKS:
            return "busy"
        again = (now + TRY_AGAIN).isoformat()
        night = replace(night, run_id=None, next_at=again, done=found == "cancelled")
        keep(night)
        if night.done:
            return "cancelled"  # the person stopped it, so it is over for tonight
    due = waits_for_another_try(state, night)
    if not due or night.tries >= MOST_TRIES:
        keep(replace(night, done=True))
        return "done"
    if night.next_at is not None and now < datetime.fromisoformat(night.next_at):
        return "waits"
    arguments: dict[str, object] = {"copies": list(due)} if night.tries else {}
    started = service.submit_operation_run(
        RENEW, arguments, transport=transport, scheduled_by=SCHEDULE_NAME
    )
    keep(replace(night, tries=night.tries + 1, run_id=str(started["run_id"]), next_at=None))
    return "renews"


def _run_status(service: AutomationService, run_id: str) -> str:
    try:
        return str(service.get_operation_run(run_id, items_limit=0).get("status"))
    except ValueError:
        return "gone"


def start_monitor(
    service: Callable[[], AutomationService],
    *,
    transport: str,
    paused: Callable[[], bool],
    report: Callable[[str], None] | None = None,
    first_delay_seconds: float = FIRST_DELAY_SECONDS,
) -> Any:
    """Look every two minutes on a thread of its own, while this program writes."""

    from beatneat.automation.overnight_measure_operations import OvernightMeasureMonitor

    monitor = OvernightMeasureMonitor(
        tick=lambda: tick(service(), transport=transport),
        paused=paused,
        poll_seconds=POLL_SECONDS,
        first_delay_seconds=first_delay_seconds,
        report=report,
        thread_name="beatneat-playlist-copies",
        label="nightly playlist copies",
    )
    monitor.start()
    return monitor


__all__ = [
    "PLAYLIST_NIGHTLY_CALLS",
    "PLAYLIST_NIGHTLY_CATALOG",
    "RENEW",
    "SCHEDULE_NAME",
    "add_playlist_nightly_routes",
    "add_playlist_nightly_tools",
    "nightly_copies",
    "start_monitor",
    "tick",
]
