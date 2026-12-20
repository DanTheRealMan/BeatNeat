"""Check for new playlists and Playlists to catch up on every interface (0.8.64).

``library.playlists.check.*`` read the checks of every library folder for new playlists and
control the server's (``automation/playlist_check_server.py``); ``library.playlists.catch_up.*``
list, preview, apply and leave the playlists that still name a moved song's old place
(``application/playlist_catch_up.py``). The catalog rows (:data:`PLAYLIST_CHECK_CATALOG`) join
the service's catalog; ``automation/playlist_check_http.py`` adds the HTTP routes and the MCP
tools.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

_PLAYLIST_SETTINGS: Final = (
    "Settings: `playlist_index_check_mode`, `playlist_files_follow_changes`, "
    "`playlist_index_enabled`, `nas_read_lanes`."
)

# (name, description, flags of the catalog row)
PLAYLIST_CHECK_CATALOG: Final[tuple[tuple[str, str, dict[str, Any]], ...]] = (
    (
        "library.playlists.check.status",
        "Say when every library folder was last checked for new playlists and what the checks do "
        "now. Result: `mode` and `mode_label` (Check for new playlists), `enabled`, "
        "`last_checked_at` and `last_checked` (such as 'Playlists last checked 2 h ago'), "
        "`playlists_to_catch_up`, and `check` (`state`: `idle`, `checking`, `pausing`, `paused`, "
        "`waiting` or `stopped`, with `status` in plain words and the last check's outcome). "
        f"Safety: read-only. {_PLAYLIST_SETTINGS}",
        {},
    ),
    (
        "library.playlists.check.start",
        "Check every library folder for new and changed playlists now (Check for new playlists "
        "now). On the server the check starts at once when no write or run is under way, else "
        "as soon as the server is quiet; elsewhere it runs before the call returns. Result: the "
        "same document as `library.playlists.check.status`. Safety: reads every library folder "
        "a few at a time; writes only the playlist index's own cache file; steps aside for an "
        "Apply; never runs beside another window's or server's check. "
        f"{_PLAYLIST_SETTINGS}",
        {"controls_server": True},
    ),
    (
        "library.playlists.check.pause",
        "Pause the server's check for new playlists at its next folder; what it checked is kept "
        "and no scheduled check starts until `library.playlists.check.continue`. Result: the "
        "same document as `library.playlists.check.status`. Safety: changes no file.",
        {"controls_server": True},
    ),
    (
        "library.playlists.check.continue",
        "Go on with the server's check for new playlists after a pause. Result: the same "
        "document as `library.playlists.check.status`. Safety: reads every library folder a "
        "few at a time; writes only the playlist index's own cache file.",
        {"controls_server": True},
    ),
    (
        "library.playlists.check.cancel",
        "End the server's check for new playlists and keep nothing it found this time; the "
        "playlists known from the last check stay, and the next scheduled check is a whole "
        "interval later. Result: the same document as `library.playlists.check.status`. "
        "Safety: changes no file.",
        {"controls_server": True},
    ),
    (
        "library.playlists.catch_up.list",
        "List the playlists to catch up: playlists a check of every folder found that still "
        "name a moved song's old place (added or changed outside the moving songs' folders "
        "after the last check). Result: `playlists` (`path`, `old_places`, `found_at`), "
        "`count` and `last_checked`. Safety: read-only.",
        {},
    ),
    (
        "library.playlists.catch_up.preview",
        "Preview catching up the listed playlists: the exact entries that would change to each "
        "song's current place, read from each playlist now. Arguments: optional `paths` (some "
        "of the listed playlists; default all). Result: `playlists` (`path`, `entries` with "
        "`line`, `before`, `after`), `playlist_problems` (a playlist that cannot be read stays "
        "on the list; the others are carried), `nothing_to_change`, `executable` and the "
        "`confirmation_id` for `library.playlists.catch_up.apply`. Safety: preview; changes "
        "nothing.",
        {},
    ),
    (
        "library.playlists.catch_up.apply",
        "Catch up the previewed playlists with the moved songs' current places. Arguments: "
        "`confirmation_id` from `library.playlists.catch_up.preview` and the same optional "
        "`paths`. Result: `operation_id`, `changed`, `backups` and `message`; `stopped` when a "
        "playlist changed meanwhile (the ones before it stay changed). Safety: refused when "
        "anything changed since the preview, or while another window or server is writing to "
        "the library (it holds the writer lease for the whole run, and stops before the next "
        "file when another program takes it over); keeps a verified copy of each playlist in "
        "the recovery folder first, replaces it without overwriting, and records one History "
        "line; a playlist whose new file can't be confirmed after the change, or whose change "
        "its record couldn't save, is caught up without its Undo, and the message says so; "
        "staged copies are removed only when they are the very file made (another file is "
        "named in the message); the playlists carried leave the list. Settings: "
        "`backup_directory`.",
        {"mutates_media": True, "mutates_database": True, "confirmation": "preview_id"},
    ),
    (
        "library.playlists.catch_up.undo",
        "Undo a catch-up of playlists: put back each playlist it changed, from the verified copy "
        "it kept. Also restores Kodi saved playlist repairs. Arguments: `operation_id` from "
        "`library.playlists.catch_up.apply`, `media_servers.kodi.playlists.repair.execute` "
        "or Activity. Result: `operation_id` (the Undo's History line), `restored` and `message`. "
        "Safety: refused before any change, naming each playlist, when one is not the exact "
        "file the catch-up (or an Undo of it that stopped) left there, even with the same "
        "contents, or was removed after it was put back, or its copy is missing or changed; "
        "refused while another window or server is writing to the library (it holds the writer "
        "lease for the whole run, and stops before the next file when another program takes it "
        "over); only a change the catch-up's record confirms is put back (for any other, Undo "
        "isn't available and the message says so); an empty playlist gets its earlier copy back "
        "only while both staged copies of its replacement prove it was under way, never over a "
        "file (Activity names such a playlist as missing and offers this Undo); "
        "replaces each playlist without overwriting; an Undo that stops continues on the next "
        "try, and a failure it handles part-way catches up again the ones that try put back; "
        "records one History line. Finds the catch-up's record where it was kept, then in the "
        "recovery folder. Settings: `backup_directory`.",
        {"mutates_media": True, "mutates_database": True, "confirmation": "operation_id"},
    ),
    (
        "library.playlists.catch_up.leave",
        "Take playlists off the list of playlists to catch up without changing them. "
        "Arguments: `paths` (listed playlists). Result: `left`, how many left the list. "
        "Safety: changes no playlist; writes only the playlist index's own cache file.",
        {"mutates_database": True},
    ),
)

_IDLE: Final = {"state": "idle", "status": "No check for new playlists runs in this process."}


class PlaylistCheckOperations:
    """The operations over one automation service (see the module)."""

    def __init__(self, service: Any) -> None:
        self._service = service

    def _checks(self) -> Any:
        return getattr(self._service, "playlist_checks", None)

    def status(self) -> dict[str, Any]:
        from beatneat.application.playlist_check import check_status

        document = check_status(self._service.session_factory, self._service._settings())
        checks = self._checks()
        document["check"] = dict(_IDLE) if checks is None else checks.state()
        return document

    def start(self) -> dict[str, Any]:
        """The server's check starts at its next quiet moment; elsewhere it runs now."""

        checks = self._checks()
        if checks is not None:
            checks.check_now()
            return self.status()
        from beatneat.application.playlist_check import run_whole_check

        outcome = run_whole_check(self._service.session_factory, self._service._settings())
        document = self.status()
        document["check"] = {
            "state": "idle",
            "status": outcome.message,
            "last_check": {"state": outcome.state, "message": outcome.message},
        }
        return document

    def _control(self, name: str) -> dict[str, Any]:
        checks = self._checks()
        if checks is not None:
            getattr(checks, name)()
        return self.status()

    def pause(self) -> dict[str, Any]:
        return self._control("pause")

    def continue_(self) -> dict[str, Any]:
        return self._control("continue_")

    def cancel(self) -> dict[str, Any]:
        return self._control("cancel")

    def catch_up_list(self) -> dict[str, Any]:
        from beatneat.application.playlist_catch_up import list_catch_up
        from beatneat.application.playlist_check import age_words
        from beatneat.application.playlist_index import playlist_index_for

        factory = self._service.session_factory
        listed = list_catch_up(factory)
        return {
            "playlists": listed,
            "count": len(listed),
            "last_checked": age_words(playlist_index_for(factory).whole_check_ns()),
        }

    def catch_up_preview(self, paths: Sequence[str] | None) -> dict[str, Any]:
        from beatneat.application.playlist_catch_up import preview_catch_up

        return preview_catch_up(self._service.session_factory, paths).document()

    def catch_up_apply(self, confirmation_id: str, paths: Sequence[str] | None) -> dict[str, Any]:
        from beatneat.application.playlist_catch_up import CatchUpStopped, apply_catch_up

        try:
            result = apply_catch_up(
                self._service.session_factory,
                self._service._settings(),
                confirmation_id,
                paths,
            )
        except CatchUpStopped as stopped:
            return {**stopped.result.document(), "stopped": True}
        return {**result.document(), "stopped": False}

    def catch_up_undo(self, operation_id: str) -> dict[str, Any]:
        from beatneat.application.playlist_catch_up import undo_catch_up

        return undo_catch_up(
            self._service.session_factory, self._service._settings(), operation_id
        ).document()

    def catch_up_leave(self, paths: Sequence[str]) -> dict[str, Any]:
        from beatneat.application.playlist_catch_up import leave_catch_up

        if not paths:
            raise ValueError("Name the playlists to leave as they are (paths).")
        return {"left": leave_catch_up(self._service.session_factory, paths)}


__all__ = ["PLAYLIST_CHECK_CATALOG", "PlaylistCheckOperations"]
