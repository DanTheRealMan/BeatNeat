"""0.8.64: the Plex plays operations (``plex.plays.read``, ``plex.plays.status`` and, review
T1011f, ``plex.plays.cancel``).

The shared automation service delegates here (HTTP, MCP and the CLI's ``automation call`` reach
the same methods). The read itself is ``application/plex_plays``: a whole-library, read-only read
of the configured Plex music library's play counts, play history and accounts into the Plex
plays cache, which the Genre explorer counts. It runs on a thread of its own (the call returns at
once); this process's keeper of the library folder runs one read at a time, and a claim in the
cache file keeps the desktop and the automation server from reading together.

The API server checks every hour whether the last read is over a day old
(``start_schedule``, started with the other monitors); the desktop does the same after start-up
settles (``ui/plex_plays_freshness.py``). 0.8.64: the same
check reads all plays again in the nightly window as the ``plex_plays_read_all_again`` setting
says, only in the program that holds the writer lease (:func:`holds_writer`).

0.8.64 (review T1011f): ``plex.plays.cancel`` cancels a Read all plays again running in this
process (:func:`cancel`), as Owned and played's Cancel does; the status tells a plays cache that
can't be read apart from one never read (``cache_unreadable``: no ``read_ago`` or ``due``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from beatneat.application.plex_plays import (
    DEFAULT_READ_ALL_AGAIN,
    START_DELAY_SECONDS,
    PlexPlaysKeeper,
    PlexPlaysSetup,
    age_text,
    keeper_for,
)
from beatneat.db.writer_lease import live_holder_record

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.domain.library import InventoryFilter

READ: Final = "plex.plays.read"
STATUS: Final = "plex.plays.status"
CANCEL: Final = "plex.plays.cancel"
PAUSE: Final = "plex.plays.pause"
CONTINUE: Final = "plex.plays.continue"


def plays_setup(service: AutomationService) -> PlexPlaysSetup:
    """The configured Plex server, token, library and mapping for a read (a ValueError says
    what is missing; the token is resolved here and never leaves the client)."""

    from beatneat.automation.duplicate_plex_refresh import configuration_key

    settings, client, mapper = service._configured_plex()
    configuration = configuration_key(settings)
    if configuration is None:
        raise ValueError("Finish setting up Plex before reading its plays.")
    return PlexPlaysSetup(configuration, str(settings.plex_library_key), client, mapper)


def configuration_of(service: AutomationService) -> str | None:
    from beatneat.automation.duplicate_plex_refresh import configuration_key

    try:
        return configuration_key(service._settings())
    except ValueError:
        return None


def keeper(service: AutomationService) -> PlexPlaysKeeper:
    return keeper_for(service.paths.data_dir)


def read_all_again_schedule(service: AutomationService) -> str:
    """The ``plex_plays_read_all_again`` setting: manual, weekly or monthly."""

    return str(
        getattr(service._settings(), "plex_plays_read_all_again", DEFAULT_READ_ALL_AGAIN)
        or DEFAULT_READ_ALL_AGAIN
    )


def holds_writer(service: Any) -> bool:
    """Whether this program holds the writer lease now, so its schedule may read all plays
    again: the desktop's gate (its writer lease, outside Safe Mode and before it closes), else a
    server whose writes are accepted (lease held, recovered, not draining). A process without
    a lease (a one-shot call) never does."""

    gate = getattr(service, "derived_writes_gate", None)
    if gate is not None:
        try:
            return bool(gate())
        except Exception:
            return False
    readiness = getattr(service, "writer_readiness", None)
    return readiness is not None and bool(getattr(readiness, "writes_accepted", False))


def read_now(service: AutomationService, *, again: bool = False) -> dict[str, Any]:
    """``plex.plays.read``: start a read now (see the module); ``again``: Read all plays
    again (``application/plex_plays.read_plex_plays``)."""

    started = keeper(service).read_now(lambda: plays_setup(service), again=again)
    return {**started, "plays": status(service)}


def status(service: AutomationService) -> dict[str, Any]:
    """``plex.plays.status``: the last read and what runs now."""

    document = keeper(service).status(
        configuration_of(service), schedule=read_all_again_schedule(service)
    )
    # Review T1011f: a cache that can't be read was not "never" read.
    document["read_ago"] = (
        None if document.get("cache_unreadable") else age_text(document.get("age_seconds"))
    )
    document["default_account"] = str(
        getattr(service._settings(), "genres_over_time_plays_account", "") or ""
    )
    return document


def cancel(service: AutomationService) -> dict[str, Any]:
    """Cancel a full read or its pause, or direct the caller to the reader."""

    answered = keeper(service).cancel_read_all_again(configuration_of(service))
    return _control_result(service, CANCEL, answered)


def pause(service: AutomationService) -> dict[str, Any]:
    answered = keeper(service).pause_read_all_again()
    return _control_result(service, PAUSE, answered)


def continue_read(service: AutomationService) -> dict[str, Any]:
    answered = keeper(service).continue_read_all_again(lambda: plays_setup(service))
    return _control_result(service, CONTINUE, answered)


def _control_result(
    service: AutomationService, operation: str, answered: dict[str, Any]
) -> dict[str, Any]:
    plays = status(service)
    if answered.get("status") in {"busy", "not_running"} and plays.get("reading_elsewhere"):
        process = plays.get("reader_process_id")
        writer = live_holder_record(service.paths.database_path)
        if writer is not None and process is not None and writer.process_id == process:
            message = (
                f"The {writer.program} is reading Plex plays. Use the controls in the Genre "
                f"explorer or send {operation} to that server."
            )
        else:
            reader = f"BeatNeat process {process}" if process else "another BeatNeat program"
            message = f"Plex plays are being read by {reader}. Use the controls in that program."
        answered = {"status": "busy", "message": message}
    return {**answered, "plays": plays}


def pin_plex_read(inventory_filter: InventoryFilter) -> InventoryFilter:
    """``db.repositories.pin_plex_read`` for ``library.inventory.list`` (review T1011f): a plays
    cache that can't be read refuses the call in words (a ``ValueError``), never a count of 0
    as if nothing matched the Plex filter."""

    from beatneat.db.plex_plays import PlexPlaysUnreadable
    from beatneat.db.repositories import pin_plex_read as pin

    try:
        return pin(inventory_filter)
    except PlexPlaysUnreadable as error:
        raise ValueError(
            "Plex's plays couldn't be read just now (the plays cache can't be read), so the "
            "Plex filter can't be applied. Try again later."
        ) from error


def start_schedule(service: AutomationService, *, first_delay: float | None = None) -> bool:
    """Check every hour whether a read is due and read when it is (never while the server
    drains); in the nightly window, whether Read all plays again is due for the writer."""

    return keeper(service).start_schedule(
        lambda: plays_setup(service),
        lambda: configuration_of(service),
        first_delay=START_DELAY_SECONDS if first_delay is None else first_delay,
        paused=service._update_checks_paused,
        read_all_again=lambda: read_all_again_schedule(service),
        writer=lambda: holds_writer(service),
    )


def stop_schedule(service: AutomationService, *, timeout: float = 5.0) -> bool:
    return keeper(service).stop(timeout=timeout)


__all__ = [
    "CANCEL",
    "CONTINUE",
    "PAUSE",
    "READ",
    "STATUS",
    "cancel",
    "configuration_of",
    "continue_read",
    "holds_writer",
    "keeper",
    "pause",
    "pin_plex_read",
    "plays_setup",
    "read_all_again_schedule",
    "read_now",
    "start_schedule",
    "status",
    "stop_schedule",
]
