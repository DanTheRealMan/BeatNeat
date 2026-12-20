"""Bring back Plex history a stopped batch dropped (0.8.65).

``application/dropped_plex_history`` finds the rating-and-plays and playlist-place records a
stopped batch closed as "the file did not move" although the file moved, and records them
again, open. This module decides when that may happen and then runs the carries that already
exist (``rename_user_data``, ``plex_playlist_operations``), so the history reaches the file's
new Plex item, journaled and with the carries' own Undo.

It runs once per start (``repair_once``): at a server's start-up recovery, or, on the desktop,
at the first Plex synchronization (from the carries' ``apply_after_sync``). A server's first
synchronization does not run it again once it has looked. A look that changed nothing because
Plex did not answer, or because the repair failed, does not count as the start's one look: the
next synchronization looks again (0.8.65 review; a running batch is protected by its records,
which wait while their batch has no end).

It does nothing, and changes nothing, when:

* Plex is off or not configured, or both carries are off in Settings;
* nothing was dropped and nothing recorded again is still waiting (then Plex is not
  contacted at all);
* Plex does not answer: the records stay as they are and the next start looks again.

A record whose new Plex item is not indexed yet stays open; the next Plex synchronization of
the file, or the next start, carries it.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.dropped_plex_history import (
    MoveFinder,
    find_dropped_playlist_entries,
    find_dropped_user_data,
    open_playlist_repairs,
    open_user_data_repairs,
    reopen_playlist_entries,
    reopen_user_data,
)
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.db.file_transaction_repository import FileTransactionEventStore

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_LOCK: Final = threading.Lock()
# The databases already looked at in this process (``repair_once``).
_LOOKED: Final[set[str]] = set()


def repair_once(service: AutomationService) -> dict[str, Any] | None:
    """Run the repair the first time this is called for ``service``; never raises.

    Called from the carries after a Plex synchronization: the first one after a start does
    the work, every later one returns None at once.
    """

    database = _database_of(service)
    with _LOCK:
        if database in _LOOKED:
            return None
        _LOOKED.add(database)
    try:
        result = repair_dropped_plex_history(service)
    except Exception as exc:  # a repair never blocks or fails the carry that called it
        result = {"status": "failed", "message": str(exc)[:300] or type(exc).__name__}
    if not _looked(result):
        # Plex was away or the repair failed: nothing changed, so the next synchronization of
        # this start looks again.
        with _LOCK:
            _LOOKED.discard(database)
    return result


def _looked(result: dict[str, Any]) -> bool:
    """Whether a look counts as the start's one look: it reached a decision (nothing to do, a
    setting off, or carried), rather than Plex not answering or a carry failing."""

    if result.get("status") in {"plex_unreachable", "failed"}:
        return False
    return not any(
        isinstance(part, dict) and part.get("status") == "failed"
        for part in (result.get("user_data"), result.get("playlists"))
    )


def repair_dropped_plex_history(service: AutomationService) -> dict[str, Any]:
    """Record dropped Plex history again and carry it; a summary of what was done.

    ``status`` is ``plex_off``, ``not_configured``, ``carries_off``, ``nothing_to_repair``,
    ``plex_unreachable`` (nothing was changed in any of these) or ``repaired``.
    """

    settings = service._settings()
    if not settings.plex_enabled:
        return {"status": "plex_off"}
    user_data_on = getattr(settings, "plex_rename_user_data_carry", "carry") == "carry"
    playlists_on = bool(settings.plex_playlist_carry)
    if not user_data_on and not playlists_on:
        return {"status": "carries_off"}
    try:
        _settings, client, _mapper = service._configured_plex()
    except ValueError:
        return {"status": "not_configured"}

    session_factory = service.session_factory
    finder = MoveFinder(FileTransactionEventStore(session_factory))
    dropped_user_data = (
        find_dropped_user_data(session_factory, finder=finder) if user_data_on else ()
    )
    dropped_playlists = (
        find_dropped_playlist_entries(session_factory, finder=finder) if playlists_on else ()
    )
    waiting_user_data = open_user_data_repairs(session_factory) if user_data_on else ()
    waiting_playlists = open_playlist_repairs(session_factory) if playlists_on else ()
    if not (dropped_user_data or dropped_playlists or waiting_user_data or waiting_playlists):
        return {"status": "nothing_to_repair"}

    try:
        client.status()
    except PlexIntegrationError:
        return {
            "status": "plex_unreachable",
            "waiting_count": len(dropped_user_data)
            + len(dropped_playlists)
            + len(waiting_user_data)
            + len(waiting_playlists),
        }

    summary: dict[str, Any] = {
        "status": "repaired",
        "user_data_recorded_again": len(reopen_user_data(session_factory, dropped_user_data)),
        "playlist_entries_recorded_again": len(
            reopen_playlist_entries(session_factory, dropped_playlists)
        ),
    }
    if user_data_on:
        entries = open_user_data_repairs(session_factory)
        if entries:
            summary["user_data"] = _guarded(
                lambda: service._rename_user_data()._carry(
                    entries, {}, look_up=True, check_setting=True
                )
            )
    if playlists_on:
        carry_ids = open_playlist_repairs(session_factory)
        if carry_ids:
            summary["playlists"] = _guarded(
                lambda: service._plex_playlists().apply(
                    carry_ids=list(carry_ids), record_missing=False
                )
            )
    return summary


def _database_of(service: AutomationService) -> str:
    """One name per database: a window makes a new service for every synchronization."""

    path = getattr(getattr(service, "paths", None), "database_path", None)
    if path is not None:
        return str(path)
    bind = getattr(service.session_factory, "kw", {}).get("bind")
    return str(getattr(bind, "url", id(service.session_factory)))


def _guarded(carry: Any) -> dict[str, Any]:
    """One carry's result; a failure leaves its records open for the next start."""

    try:
        result = carry()
    except Exception as exc:
        return {"status": "failed", "message": str(exc)[:300] or type(exc).__name__}
    return {
        "status": str(result.get("status") or ""),
        "counts": dict(result.get("counts") or {}),
    }


__all__ = ["repair_dropped_plex_history", "repair_once"]
