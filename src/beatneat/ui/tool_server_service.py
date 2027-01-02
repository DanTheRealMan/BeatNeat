"""Route allowed desktop tool operations to the verified automation writer.

0.8.61 (Pause, Continue and Cancel; no Stop): a local job's stop request (its ``is_cancelled``
answering True) pauses the server's run, so its progress is kept for Continue; only a job whose
token says its Cancel discards the work (``discard_requested``) cancels the run
(``server_control``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from inspect import signature
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy.exc import SQLAlchemyError

from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopRequestNeverArrived,
    DesktopRunUnconfirmed,
    DesktopServer,
    DesktopServerDisconnected,
    DesktopServerRefused,
    DesktopServerUnavailable,
    DesktopWriterChanged,
)
from beatneat.automation.desktop_versions import DESKTOP_TOOL_REQUESTS
from beatneat.ui.action_availability import server_read_only_reason
from beatneat.ui.service_task import Progress

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.db.writer_lease import LeaseHolder
    from beatneat.ui.writer_lease_controller import WriterLeaseController

_OPERATIONS: Final = {
    "preview_truncated_frame_repair": "audio.repair_truncated_frames.preview",
    "execute_truncated_frame_repair": "audio.repair_truncated_frames.execute",
    "undo_truncated_frame_repair": "audio.repair.undo",
    "preview_duration_header_repair": "audio.repair_duration_header.preview",
    "execute_duration_header_repair": "audio.repair_duration_header.execute",
    "preview_flac_rebuild": "audio.rebuild_flac.preview",
    "execute_flac_rebuild": "audio.rebuild_flac.execute",
    "preview_mp4_container_repair": "audio.repair_mp4_container.preview",
    "execute_mp4_container_repair": "audio.repair_mp4_container.execute",
    "undo_lossless_repairs": "audio.lossless_repairs.undo",
    # 0.9.10: Repair files asks for each with ``progress``, so each is a run on the server.
    "preview_repair_files": "audio.repair_files.preview",
    "execute_repair_files": "audio.repair_files.execute",
    "undo_repair_files": "audio.repair_files.undo",
    "preview_backup_replacement": "audio.replace_from_backup.preview",
    "execute_backup_replacement": "audio.replace_from_backup.execute",
    "preview_artist_name_unify": "library.artist_names.unify.preview",
    "execute_artist_name_unify": "library.artist_names.unify.execute",
    "undo_artist_name_unify": "library.artist_names.unify.undo",
    "set_artist_name_override": "library.artist_names.overrides.set",
    "remove_artist_name_override": "library.artist_names.overrides.remove",
    "preview_release_id_repair": "library.release_ids.repair.preview",
    "execute_release_id_repair": "library.release_ids.repair.execute",
    "undo_release_id_repair": "library.release_ids.repair.undo",
    "preview_credits_repair": "library.credits.repair.preview",
    "execute_credits_repair": "library.credits.repair.execute",
    "undo_credits_repair": "library.credits.repair.undo",
    "preview_comment_frames_repair": "library.comment_frames.repair.preview",
    "execute_comment_frames_repair": "library.comment_frames.repair.execute",
    "undo_comment_frames_repair": "library.comment_frames.repair.undo",
    "preview_content_mismatch_rename": "library.content_mismatch.rename.preview",
    "execute_content_mismatch_rename": "library.content_mismatch.rename.execute",
    "undo_content_mismatch_rename": "library.content_mismatch.rename.undo",
    "preview_plex_artist_repair": "plex.artists.repair.preview",
    "execute_plex_artist_repair": "plex.artists.repair.execute",
    "undo_plex_artist_repair": "plex.artists.repair.undo",
    "preview_plex_artist_merge": "plex.artists.merge.preview",
    "execute_plex_artist_merge": "plex.artists.merge.execute",
    "execute_plex_playlist_repeats": "plex.playlists.repeats.execute",
    "preview_plex_album_consolidation": "plex.album_duplicates.consolidate.preview",
    "execute_plex_album_consolidation": "plex.album_duplicates.consolidate.execute",
    "preview_plex_various_artists_splits_repair": "plex.various_artists_splits.repair.preview",
    "execute_plex_various_artists_splits_repair": "plex.various_artists_splits.repair.execute",
    "preview_folder_art_quarantine": "library.folder_art.quarantine.preview",
    "execute_folder_art_quarantine": "library.folder_art.quarantine.execute",
    "restore_folder_art": "library.folder_art.restore",
    "preview_plex_folder_art_repair": "plex.folder_art.repair.preview",
    "execute_plex_folder_art_repair": "plex.folder_art.repair.execute",
    "preview_cover_only": "artwork.cover_only.preview",
    "execute_cover_only_batch": "artwork.cover_only_batch.execute",
    "undo_artwork": "artwork.undo",
    "record_reviewer_decision": "review.decisions.record",
    "revoke_reviewer_decision": "review.decisions.revoke",
    "preview_duplicate_copies_removal": "library.duplicates.remove.preview",
    "execute_duplicate_copies_removal": "library.duplicates.remove.execute",
    "restore_duplicate_copies": "library.duplicates.restore",
    # 0.9.10: Compare with backup copies restores, and undoes a restore, on the server too.
    "preview_recovery_restore": "library.recovery.restore.preview",
    "execute_recovery_restore": "library.recovery.restore.execute",
    "preview_recovery_restore_undo": "library.recovery.restore.undo.preview",
    "execute_recovery_restore_undo": "library.recovery.restore.undo.execute",
    # 0.8.63: approvals a failed Apply marked as used (ui/rolled_back_approvals_tool.py).
    "preview_rolled_back_approvals": "review.rolled_back_approvals.preview",
    "execute_rolled_back_approvals": "review.rolled_back_approvals.execute",
    "undo_rolled_back_approvals": "review.rolled_back_approvals.undo",
    "preview_duplicate_removal_playlist_repair": "plex.playlists.duplicate_removals.repair.preview",
    "execute_duplicate_removal_playlist_repair": "plex.playlists.duplicate_removals.repair.execute",
}

_INVOKE: Final = frozenset(
    {
        "plex.nfo.audit",
        "plex.nfo.preview",
        "plex.nfo.execute",
        "plex.nfo.undo",
        "plex.playlists.repeats.audit",
        "plex.playlists.repeats.preview",
        "plex.playlists.repeats.prepare",
        "plex.playlists.repeats.execute",
        "plex.playlists.repeats.undo",
        "plex.playlists.repeats.verify.preview",
        "plex.playlists.repeats.verify.execute",
        "plex.playlists.repeats.history",
        "plex.playlists.recipes.list",
        "plex.playlists.m3u.preview",
        "plex.playlists.m3u.execute",
        "plex.playlists.m3u.undo",
        "plex.playlists.recipes.save",
        "plex.playlists.recipes.delete.preview",
        "plex.playlists.recipes.delete",
        "plex.playlists.recipes.preview",
        "plex.playlists.recipes.execute",
        "plex.playlists.recipes.undo",
        "plex.playlists.tags.read",
        "operations.runs.get",
        "operations.runs.pause",
        "operations.runs.cancel",
        "operations.runs.resume",
        "media_servers.kodi.album_covers.check",
        "media_servers.kodi.album_covers.preview",
        "media_servers.kodi.album_covers.execute",
        "media_servers.kodi.album_covers.undo",
        "media_servers.kodi.album_covers.group.preview",
        "media_servers.kodi.album_covers.group.execute",
        "media_servers.kodi.album_covers.group.undo.preview",
        "media_servers.kodi.album_covers.group.undo.execute",
        "media_servers.kodi.album_covers.scan.preview",
        "history.sidecar_settlement.preview",
        "history.sidecar_settlement.execute",
        "history.sidecar_settlement.undo",
        "media_servers.kodi.playlists.repair.preview",
        "media_servers.kodi.playlists.repair.execute",
        "library.playlists.catch_up.undo",
        # 0.9.11: the Playlists page.
        "library.playlists.list",
        "library.playlists.read",
        "library.playlists.arrange.preview",
        "library.playlists.arrange.execute",
        "library.playlists.arrange.undo",
        "library.playlists.arrange.resolve",
        "library.playlists.arrange.changes",
        "library.playlists.export.targets",
        "playlists.songs.add.preview",
        "playlists.songs.add.execute",
        "playlists.songs.add.undo.preview",
        "playlists.songs.add.undo.execute",
        "library.playlists.export.preview",
        "library.playlists.export.execute",
        "library.playlists.copies.list",
        "library.playlists.copies.set",
        "library.playlists.copies.renew",
        "media_servers.kodi.clean.preview",
        "media_servers.kodi.covers.preview",
        "media_servers.jriver.playlists.repair.preview",
        "media_servers.jriver.playlists.repair.undo",
        "media_servers.jriver.playlists.journal",
        "media_servers.refresh.preview",
        "media_servers.refresh",
        "library.integrity_audit",
        "library.convert_formats.plan",
        "library.convert_formats.preview",
        "library.convert_formats.undo",
        "library.tags.inspect",
        "library.tags.preview",
        "library.tags.names.preview",
        "library.tags.import.preview",
        "library.tags.apply",
        # 0.9.8: Paste a track list and Copy album details.
        "library.tags.track_list.preview",
        "library.tags.album_details.preview",
        "library.tags.album_details.execute",
        "review.letters.preview",
        "review.letters.execute",
        "library.conductor_research.run",
        # 0.9.8: names in your alphabet: the count, then the confirmed lookup.
        "library.artist_names.alphabet_lookup.run",
        "library.tags.release.preview",
        "library.tags.batch.preview",
        "library.tags.batch.items",
        "library.tags.batch.apply",
        "library.tags.undo",
        "library.lyrics.local.exports",
        "library.lyrics.local.interrupted",
        "library.lyrics.local.keep",
        "library.lyrics.local.preview",
        "library.lyrics.local.execute",
        "library.lyrics.local.undo",
        "library.saved_views.save",
        "library.saved_views.delete",
        "library.leveling.plan",
        "library.leveling.preview",
        "library.leveling.undo",
        # 0.9.1: Trim song starts and ends.
        "library.sound.plan",
        "library.sound.rows",
        "library.sound.undo",
        "library.sound.recipes",
        "library.sound.recipes.save",
        "library.sound.recipes.delete",
        "library.split_album.preview",
        "audio.trim.findings",
        "audio.trim.dismiss",
        "audio.trim.preview",
        "audio.trim.undo",
        "library.tempo_key.preview",
        "library.tempo_key.execute",
        "library.tempo_key.batch.plan",
        "library.tempo_key.batch.results",
        "library.tempo_key.batch.preview",
        "library.tempo_key.batch.writes",
        "library.mood.help",
        "library.mood.preview",
        "library.mood.execute",
        "library.mood.batch.plan",
        "library.mood.batch.results",
        "library.mood.readings",
        "library.mood.batch.writes",
        "review.undo",
        "review.mood.confirm",
        "review.decisions.batch.preview",
        "review.decisions.batch.record",
    }
)
# 0.9.9: these ask several servers, or read every saved playlist twice: a run on the server,
# never one request whose answer can be lost to its time limit.
_FOLLOWED: Final = frozenset(
    {
        "media_servers.refresh",
        "media_servers.kodi.playlists.repair.execute",
        "library.playlists.catch_up.undo",
        "media_servers.jriver.playlists.repair.undo",
    }
)
# 0.9.9: checks that read a whole library or folder of another server. Also runs, and the page's
# Stop cancels them: a stopped check starts over, so no paused run waits on the server.
_CHECK_RUNS: Final = frozenset(
    {
        "media_servers.kodi.clean.preview",
        "media_servers.kodi.covers.preview",
        "media_servers.kodi.playlists.repair.preview",
        "media_servers.jriver.playlists.repair.preview",
    }
)
# 0.9.1: these read each song whole, and an Undo copies it too. 0.9.10: as a run, with progress
# and Cancel, for a page that follows them.
_LONG_TRIM_CALLS: Final = frozenset({"audio.trim.preview", "audio.trim.undo"})
# 0.9.10: a conversion's plan reads every file, so it is a run for a page that follows it. Its
# count only reads names, so this window makes it. An Undo copies one whole file back.
_CONVERSION_COUNT: Final = "library.convert_formats.plan"
_RUN_CONTROLS: Final = frozenset(
    {"operations.runs.resume", "operations.runs.pause", "operations.runs.cancel"}
)
_CONVERSION_PLAN: Final = "library.convert_formats.preview"
_CONVERSION_UNDO: Final = "library.convert_formats.undo"
_PLAYLIST_RECIPE_RUNS: Final = frozenset(
    f"plex.playlists.recipes.{action}"
    for action in ("preview", "execute", "undo", "delete.preview", "delete")
) | frozenset(f"plex.playlists.m3u.{action}" for action in ("preview", "execute", "undo"))
_PLAYLIST_ADDITION_RUNS: Final = frozenset(
    f"playlists.songs.add.{step}" for step in ("preview", "execute", "undo.preview", "undo.execute")
)
# 0.9.11: long lists are read, changed and undone as runs with progress.
_PLAYLIST_ARRANGE_RUNS: Final = frozenset(
    {
        "library.playlists.read",
        "library.playlists.arrange.preview",
        "library.playlists.arrange.execute",
        "library.playlists.arrange.undo",
        "library.playlists.arrange.resolve",
        "library.playlists.export.preview",
        "library.playlists.export.execute",
        "library.playlists.copies.renew",
    }
)

_SIDECAR_RUNS: Final = frozenset({"plex.nfo.preview", "plex.nfo.execute"})

# Each repeat edit reads the exact playlist order before and after a Plex write.
_PLEX_REPEAT_TIMEOUT_SECONDS: Final = 900.0
_LONG_PLEX_REPEAT_CALLS: Final = frozenset(
    {
        "plex.playlists.repeats.preview",
        "plex.playlists.repeats.prepare",
        "plex.playlists.repeats.execute",
        "plex.playlists.repeats.undo",
        "plex.playlists.repeats.verify.preview",
        "plex.playlists.repeats.verify.execute",
    }
)

# An exact preview can read every static playlist or decode every selected MP3, twice for a
# possible unplayed first frame. 0.9.9: a plan of up to 256 files reads each of them, and an Undo
# puts each one back. A plan of Plex merges or repairs reads each item again, and an Undo of repairs
# waits for Plex after each one. Each takes longer than one answer usually may.
_LONG_CALLS: Final = frozenset(
    {
        "library.duplicates.remove.preview",
        "audio.repair_truncated_frames.preview",
        "audio.repair_truncated_frames.execute",
        "audio.repair_duration_header.preview",
        # 0.9.10: every byte of each copy or restored file is compared.
        "library.recovery.restore.preview",
        "library.recovery.restore.undo.preview",
        "library.release_ids.repair.preview",
        "library.release_ids.repair.undo",
        "library.credits.repair.preview",
        "library.credits.repair.undo",
        "library.comment_frames.repair.preview",
        "library.comment_frames.repair.undo",
        "library.content_mismatch.rename.preview",
        "library.content_mismatch.rename.undo",
        "review.rolled_back_approvals.preview",
        "review.rolled_back_approvals.execute",
        "review.rolled_back_approvals.undo",
        "plex.album_duplicates.consolidate.preview",
        "plex.artists.merge.preview",
        "plex.artists.repair.preview",
        "plex.artists.repair.undo",
    }
)

# 0.9.9: these can take longer than one answer may (the plan reads the whole library and Plex,
# the Undo writes every file and synchronizes Plex), so the server runs them and is followed.
_FOLLOWED_CALLS: Final = frozenset(
    {"library.artist_names.unify.preview", "library.artist_names.unify.undo"}
)

_ALPHABET_LOOKUP: Final = "library.artist_names.alphabet_lookup.run"
_SUBMIT_RUNS: Final = frozenset(
    {
        "media_servers.kodi.album_covers.scan",
        # 0.9.9: jobs of Activity, as in a window that writes.
        "media_servers.kodi.clean",
        "media_servers.kodi.covers.refresh",
        "media_servers.jriver.playlists.repair.execute",
        "library.convert_formats.execute",
        # 0.9.10: Undo the latest restore, so Activity can stop it between songs.
        "library.recovery.restore.undo.execute",
        "library.leveling.measure",
        "library.leveling.preview",
        "library.leveling.execute",
        "library.sound.check",
        "library.sound.preview",
        "library.sound.execute",
        "library.split_album.find",
        "library.split_album.execute",
        "library.split_album.undo",
        "audio.trim.find",
        "audio.trim.execute",
        "library.tempo_key.batch.measure",
        "library.tempo_key.batch.preview",
        "library.tempo_key.batch.execute",
        "library.tempo_key.batch.undo",
        "library.mood.batch.measure",
        "library.mood.batch.preview",
        "library.mood.batch.execute",
        "library.mood.batch.undo",
        "library.conductor_research.run",
        "library.artist_names.alphabet_lookup.run",
        "library.tags.release.preview",
        "library.tags.batch.preview",
        "library.tags.batch.apply",
        "library.saved_views.export",
    }
)
_WRITE_METHODS: Final = (
    "preview_",
    "execute_",
    "restore_",
    "undo_",
    "set_",
    "remove_",
    "record_",
    "revoke_",
)


# Set on a run that this window read itself, because its server did not answer.
FROM_DATABASE: Final = "from_database"
# A start that got none of these may have arrived all the same.
UNANSWERED: Final = (DesktopServerDisconnected, DesktopRunUnconfirmed)
_ACTIVE: Final = frozenset({"queued", "running"})
_WAITS_FOR_CONTINUE: Final = frozenset({"paused", "interrupted"})
# The database doesn't have the run, or can't be read now: then the first reason stands.
_NOT_FOUND: Final = (LookupError, ValueError, SQLAlchemyError)


class ServerRuns:
    """The runs of the server that holds writing, for every page that starts, follows or stops one.

    0.9.10: an answer can get lost while the run goes on and changes files. This window reads the
    same database, so it looks there before a page says anything: for a start by what was asked,
    and for everything else by the run's id. It never starts a second run. A page gets all of this
    with :func:`start_run`, :func:`continue_run` and :func:`stop_run`, wherever its runs are."""

    writes_via_server: Final = True

    def __init__(self, local: AutomationService, server: DesktopServer) -> None:
        self._local = local
        self._server = server

    def submit_operation_run(
        self,
        operation: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        transport: str = "desktop",
    ) -> dict[str, Any]:
        values = arguments or {}
        return self._followed_here(
            _started(self._local, operation, values, lambda: self._server.submit(operation, values))
        )

    def resume_operation_run(
        self, run_id: str, *, arguments: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        return self._followed_here(
            _continued(self._local, run_id, lambda: self._server.resume(run_id, arguments))
        )

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        return _stopped(self._local, run_id, "pause", lambda: self._server.control(run_id, "pause"))

    def stop_operation_run(self, run_id: str) -> dict[str, Any]:
        """0.8.61: the deprecated Stop is Pause."""

        return self.pause_operation_run(run_id)

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        return _stopped(
            self._local, run_id, "cancel", lambda: self._server.control(run_id, "cancel")
        )

    def get_operation_run(
        self,
        run_id: str,
        *,
        items_offset: int = 0,
        items_limit: int = 0,
        wait_seconds: float = 0.0,
    ) -> dict[str, Any]:
        """A run as its server tells it, and as the database has it while the server doesn't
        answer. A run whose program ended says there that it was interrupted."""

        try:
            return self._server.get(
                run_id,
                items_offset=items_offset,
                items_limit=items_limit,
                wait_seconds=wait_seconds,
            )
        except DesktopServerRefused:
            raise
        except DesktopServerUnavailable:
            asked = {"items_offset": items_offset, "items_limit": items_limit}
            some = {name: value for name, value in asked.items() if value}
            with suppress(*_NOT_FOUND):
                return _from_database(self._local.get_operation_run(run_id, **some))
            raise

    def _followed_here(self, run: dict[str, Any]) -> dict[str, Any]:
        """A run that this window found in its database is one of those that it asks about when it
        closes, like one that the server answered for."""

        if run.get(FROM_DATABASE):
            self._server.followed.follow(self._server, run)
        return run


type RunService = AutomationService | ServerRuns


def start_run(
    service: RunService, operation: str, arguments: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Start a run that a page follows, here or on the server. 0.9.10: a start without an answer can
    have arrived all the same. Then its run is in the database. If it isn't so far, the error
    stays."""

    if not isinstance(service, ServerRuns):
        service.operation_runs.background = True
    return submit_run(service, operation, arguments)


def submit_run(
    service: RunService, operation: str, arguments: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Follow a start without changing the scheduling of a service owned by another page."""
    values = dict(arguments or {})
    if isinstance(service, ServerRuns):
        return service.submit_operation_run(operation, values, transport="desktop")
    return _started(
        service,
        operation,
        values,
        lambda: service.submit_operation_run(operation, values, transport="desktop"),
    )


def continue_run(
    service: RunService, run_id: str, arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Continue a run that a page follows. 0.9.10: without an answer, and when Continue is refused,
    the database says whether the run went on all the same, here or in another window. If it still
    waits, the error stays and so does the run."""

    given: dict[str, Any] = {} if arguments is None else {"arguments": arguments}
    if isinstance(service, ServerRuns):
        return service.resume_operation_run(run_id, **given)
    service.operation_runs.background = True
    return _continued(service, run_id, lambda: service.resume_operation_run(run_id, **given))


def stop_run(service: RunService, run_id: str, how: Literal["pause", "cancel"]) -> dict[str, Any]:
    """Pause or cancel a run that a page follows. 0.9.10: without an answer, and when it is refused,
    the database says whether the run has ended meanwhile, here or in another window. Then that run
    is the answer, so the page shows its end and Undo."""

    if how == "pause":
        ask = partial(service.pause_operation_run, run_id)
    else:
        ask = partial(service.cancel_operation_run, run_id)
    return ask() if isinstance(service, ServerRuns) else _stopped(service, run_id, how, ask)


def look_at_run(service: RunService, run_id: str) -> dict[str, Any]:
    """A run as it is now, also while its server doesn't answer
    (:meth:`ServerRuns.get_operation_run`)."""

    return service.get_operation_run(run_id)


def _from_database(run: Mapping[str, Any]) -> dict[str, Any]:
    return {**run, FROM_DATABASE: True}


def _started(
    local: AutomationService,
    operation: str,
    asked: Mapping[str, Any],
    submit: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """What ``submit`` answers. Without an answer: the newest run that began since with the same
    confirmation, or with exactly these arguments when there is none. An older run can have had the
    same ones: after its Undo the files are as they were."""

    since = datetime.now(UTC)
    try:
        return submit()
    except UNANSWERED:
        with suppress(*_NOT_FOUND):
            if (run := _begun(local, operation, asked, since)) is not None:
                return _from_database(run)
        raise


def _begun(
    local: AutomationService, operation: str, asked: Mapping[str, Any], since: datetime
) -> dict[str, Any] | None:
    confirmation = asked.get("confirmation_id")
    same = json.loads(json.dumps(asked, default=str))
    for listed in local.list_operation_runs(operation=operation, limit=5)["runs"]:
        run = local.get_operation_run(listed["run_id"])
        saved = run.get("arguments") or {}
        if datetime.fromisoformat(run["submitted_at"]) >= since and (
            saved == same if confirmation is None else saved.get("confirmation_id") == confirmation
        ):
            return run
    return None


def _continued(
    local: AutomationService, run_id: str, resume: Callable[[], dict[str, Any]]
) -> dict[str, Any]:
    try:
        return resume()
    except (DesktopServerUnavailable, ValueError) as error:
        with suppress(*_NOT_FOUND):
            found = _became(local, run_id)
            if found["run_id"] != run_id or found["status"] not in _WAITS_FOR_CONTINUE:
                return _from_database(found)
        _without_number(error, run_id)
        raise


def _stopped(
    local: AutomationService,
    run_id: str,
    how: Literal["pause", "cancel"],
    ask: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """What ``ask`` answers. When it is refused or gets no answer: the run, once it has ended, or
    once it is where Pause or Cancel wanted it."""

    try:
        return ask()
    except (DesktopServerUnavailable, ValueError) as error:
        with suppress(*_NOT_FOUND):
            found = _became(local, run_id)
            waits = found["status"] in _WAITS_FOR_CONTINUE
            goes_on = found["status"] in _ACTIVE and found.get("control") != how
            if not goes_on and not (waits and how == "cancel"):
                return _from_database(found)
        _without_number(error, run_id)
        raise


def _became(local: AutomationService, run_id: str) -> dict[str, Any]:
    """The run as the database has it. An interrupted run stays one when it goes on: the run that
    continues it counts then."""

    run = local.get_operation_run(run_id)
    if run["status"] == "interrupted":
        for listed in local.list_operation_runs(operation=run["operation"], limit=20)["runs"]:
            if (listed.get("progress") or {}).get("resumed_from") == run_id:
                return local.get_operation_run(listed["run_id"])
    return run


def _without_number(error: Exception, run_id: str) -> None:
    """The number of a run says nothing to a person."""

    if run_id in (said := str(error)):
        said = said.replace(f"Operation run {run_id}", "This run").replace(f": {run_id}", "")
        error.args = (said.replace(f"run {run_id}", "this run").replace(run_id, "it"),)


class ToolServerService(ServerRuns):
    """Present the tool adapter's existing calls while the local database stays read-only.

    Preview and Apply use this same instance. A different lease, even on the same port,
    is refused by the DesktopServer client. Unmapped writes never fall back to the desktop.
    """

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        if operation not in _INVOKE:
            raise DesktopServerUnavailable(server_read_only_reason("run this action"))
        if operation in _RUN_CONTROLS:
            run_id = str(arguments.get("run_id"))

            def ask() -> dict[str, Any]:
                return self._server.call(operation, arguments)

            if operation == "operations.runs.resume":
                return self._followed_here(_continued(self._local, run_id, ask))
            how: Literal["pause", "cancel"] = (
                "pause" if operation == "operations.runs.pause" else "cancel"
            )
            return _stopped(self._local, run_id, how, ask)
        if operation == _CONVERSION_COUNT:
            return self._local.invoke(operation, dict(arguments), controls=controls)
        if operation in {"review.letters.preview", "library.conductor_research.run"}:
            return self._server.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
        if operation == _ALPHABET_LOOKUP:
            # 0.9.8: the confirmed lookup runs on the server that holds writing, with progress
            # and Stop; the count is one long call.
            if arguments.get("confirmation_id") and controls is not None:
                return self._server.run_operation(
                    operation,
                    arguments,
                    progress=controls.progress,
                    control=lambda: server_control(controls.is_cancelled),
                )
            return self._server.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
        if operation == "review.letters.execute":
            receipt = self._server.run_operation(
                operation, arguments, progress=controls.progress if controls else lambda *_: None
            )
            if receipt.get("status") != "written" or not receipt.get("operation_id"):
                raise DesktopServerUnavailable("No verified repair receipt. Check Activity.")
            return receipt
        if operation in _SIDECAR_RUNS and controls is not None:
            # 0.9.9: a plan reads every track of the folder, so it can outlast one request.
            return self._server.run_operation(operation, arguments, progress=controls.progress)
        if (
            operation.startswith("media_servers.kodi.album_covers.group.")
            or operation in _LONG_TRIM_CALLS
            or operation == _CONVERSION_PLAN
        ):
            if controls is not None:
                return self._server.run_operation(
                    operation,
                    arguments,
                    progress=controls.progress,
                    control=lambda: server_control(controls.is_cancelled),
                )
            return self._server.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
        if operation in _CHECK_RUNS and controls is not None:
            return self._server.run_operation(
                operation,
                arguments,
                progress=controls.progress,
                control=lambda: "cancel" if controls.is_cancelled() else None,
            )
        if operation in _FOLLOWED or operation in _CHECK_RUNS:
            return self._server.run_operation(
                operation, arguments, progress=controls.progress if controls else lambda *_: None
            )
        if operation.startswith("library.lyrics.local."):
            return self._server.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
        if operation in {"media_servers.kodi.album_covers.scan.preview", _CONVERSION_UNDO}:
            return self._server.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
        if operation in _LONG_PLEX_REPEAT_CALLS or (
            operation == "plex.playlists.repeats.audit"
            and arguments.get("playlist_key") is not None
        ):
            return self._server.call(operation, arguments, timeout=_PLEX_REPEAT_TIMEOUT_SECONDS)
        return self._server.call(operation, arguments)

    def follow_playlist_recipe(
        self,
        operation: str,
        arguments: Mapping[str, Any],
        *,
        progress: Progress,
        control: Callable[[], str | None],
        on_document: Callable[[Mapping[str, Any]], None],
        reconnect_while: Callable[[], bool],
    ) -> dict[str, Any]:
        if (
            operation
            not in _PLAYLIST_RECIPE_RUNS | _PLAYLIST_ARRANGE_RUNS | _PLAYLIST_ADDITION_RUNS
        ):
            raise DesktopServerUnavailable(server_read_only_reason("run this playlist action"))
        try:
            return self._server.run_operation(
                operation,
                arguments,
                progress=progress,
                control=control,
                on_document=on_document,
                reconnect_while=reconnect_while,
            )
        except DesktopRunUnconfirmed:
            confirmation = arguments.get("confirmation_id")
            if (
                operation in {"plex.playlists.recipes.execute", "plex.playlists.m3u.execute"}
                and isinstance(confirmation, str)
                and reconnect_while()
            ):
                # The signed confirmation's nonce is the exact playlist journal ID.
                change_id = confirmation.split(".", 1)[0]
                try:
                    history = self._server.call(
                        "plex.playlists.recipes.list", {"include_targets": False}
                    )
                except DesktopServerUnavailable:
                    history = {}
                if any(
                    isinstance(item, Mapping)
                    and item.get("id") == change_id
                    and item.get("state") == "EDITED"
                    for item in history.get("changes", ())
                ):
                    return {"status": "applied", "change_id": change_id}
            raise

    def __getattr__(self, name: str) -> Any:
        operation = _OPERATIONS.get(name)
        if operation is None:
            if name.startswith(_WRITE_METHODS):
                raise DesktopServerUnavailable(server_read_only_reason("run this action"))
            return getattr(self._local, name)
        local_method = getattr(self._local, name)

        def routed(*args: Any, **kwargs: Any) -> dict[str, Any]:
            from fastapi.encoders import jsonable_encoder

            arguments = signature(local_method).bind(*args, **kwargs).arguments
            if any(key.startswith("_") for key in arguments):
                raise DesktopServerUnavailable(server_read_only_reason("run this action"))
            run_id: str | None = arguments.pop("operation_run_id", None)
            progress: Progress | None = arguments.pop("progress", None)
            control: Callable[[], bool] | None = arguments.pop("is_cancelled", None)
            # These are local presentation controls. The server validates recovery capacity
            # for every preview, and records API transport for its own run.
            arguments.pop("recovery_capacity", None)
            arguments.pop("transport", None)
            encoded: dict[str, Any] = jsonable_encoder(arguments)
            if run_id is not None or operation in DESKTOP_TOOL_REQUESTS:
                _require_named_run(operation, progress)
            if operation in _FOLLOWED_CALLS:
                return self._followed(operation, encoded, progress)
            if progress is not None:
                from beatneat.automation.runs import RUN_SPECS

                # Existing cover jobs return a run of their own. Other operations with a
                # running progress contract use the same run surface as Plex Sync.
                again: dict[str, Any] = {}
                if operation in DESKTOP_TOOL_REQUESTS:
                    # 0.9.10: it goes on in the server when the window loses it. So this window
                    # names the run, and looks for that one for a while. A tool's journals keep
                    # the name, too (``repair_files.journaled_repairs``).
                    again.update(
                        reconnect_while=lambda: True, identified_review=True, request_id=run_id
                    )
                if operation in RUN_SPECS and operation != "artwork.cover_only_batch.execute":
                    try:
                        return self._server.run_operation(
                            operation,
                            encoded,
                            progress=progress,
                            control=lambda: server_control(control),
                            **again,
                        )
                    except DesktopRequestNeverArrived as error:
                        from beatneat.ui import review_messages as words

                        raise DesktopRequestNeverArrived(words.TOOL_PAGE_NOT_SENT()) from error
            if operation in _LONG_CALLS:
                return self._server.call(operation, encoded, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
            return self._server.call(operation, encoded)

        return routed

    def _followed(
        self, operation: str, arguments: Mapping[str, Any], progress: Progress | None
    ) -> dict[str, Any]:
        """Run ``operation`` on the server to its end (0.9.9). A run that someone cancelled in
        Activity has no answer; that is said, never taken for an empty one."""

        result = self._server.run_operation(
            operation, arguments, progress=progress or (lambda *_: None)
        )
        if result.get("cancelled"):
            from beatneat.ui.review_messages import TOOL_SERVER_RUN_CANCELLED

            raise DesktopServerUnavailable(TOOL_SERVER_RUN_CANCELLED())
        return result

    def submit_operation_run(
        self,
        operation: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        transport: str = "desktop",
    ) -> dict[str, Any]:
        if operation not in _SUBMIT_RUNS:
            raise DesktopServerUnavailable(server_read_only_reason("run this job"))
        return super().submit_operation_run(operation, arguments, transport=transport)

    def list_operation_runs(
        self, *, operation: str, status: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        if operation not in _SUBMIT_RUNS:
            raise DesktopServerUnavailable(server_read_only_reason("run this job"))
        if status is not None:
            return self._server.list(operation=operation, status=status, limit=limit)
        return self._server.list(operation=operation, limit=limit)


type ToolService = AutomationService | ToolServerService


class NoAnswer:
    """The automation server went away during a write: what it wrote isn't known here."""


@dataclass(frozen=True, slots=True)
class ToolWriteRoute:
    """Use the same writer for a dialog's preview and confirmed Apply."""

    lease: WriterLeaseController | None
    holder: LeaseHolder | None

    @classmethod
    def at_click(
        cls,
        lease: WriterLeaseController | None,
        show: Callable[[str], None],
        *,
        action: str,
        retry: Callable[[], None],
    ) -> ToolWriteRoute | None:
        """The writer of ``action``; None when the click asked who shall write (0.9.13: also
        when the background server would make the change), ``retry`` being the click again."""

        if lease is not None and lease.server_click(action, retry):
            return None
        holder = lease.tool_server_holder() if lease is not None else None
        if (
            holder is None
            and lease is not None
            and lease.change_refused(show, action=action, retry=retry)
        ):
            return None
        return cls(lease, holder)

    def connect_server(self) -> DesktopServer | None:
        if self.lease is None or self.holder is None:
            return None
        server = self.lease.connect_tool_server(expected_holder=self.holder)
        if server is None:
            raise DesktopWriterChanged("The database writer changed. Review the action again.")
        return server

    def service(self, local: AutomationService) -> ToolService:
        server = self.connect_server()
        return local if server is None else ToolServerService(local, server)

    def preview(
        self, local: AutomationService, read_plan: Callable[[ToolService], dict[str, Any]]
    ) -> ToolWritePreview:
        service = self.service(local)
        return ToolWritePreview(self, service, read_plan(service))

    def answered(self, write: Callable[[], object]) -> object:
        """What ``write`` gives, or ``NoAnswer`` when its server was lost, which is not a write
        that failed. A server that ends lets go of writing, which its client reports as a changed
        writer. Connect before this: a server that could not be reached was asked nothing."""

        try:
            return write()
        except DesktopServerDisconnected:
            return NoAnswer()
        except DesktopServerUnavailable:
            lease = self.lease
            if self.holder is None or lease is None or lease.tool_server_holder() == self.holder:
                raise
            return NoAnswer()

    def allows_apply(self, show: Callable[[str], None]) -> bool:
        if self.lease is None:
            return True
        if self.holder is None:
            return not self.lease.change_refused(show, ask=True)
        if self.lease.tool_server_holder() != self.holder:
            show("The write access changed meanwhile. Preview again.")
            return False
        return True


def undo_with_backups(service: object) -> Literal["undo"]:
    """Both local and server tag repairs have Undo with either backup setting."""
    return "undo"


@dataclass(frozen=True, slots=True)
class ToolWritePreview:
    route: ToolWriteRoute
    service: ToolService
    data: dict[str, Any]


def _require_named_run(operation: str, progress: Progress | None) -> None:
    """0.9.10: a call that names its run, or whose operation is one that must have a name, goes as
    a named run or not at all. Without the name, a lost answer could be mistaken for another
    window's. This is the tool's own mistake, so it fails in its first test."""

    from beatneat.automation.runs import RUN_SPECS

    if progress is None:
        raise RuntimeError(f"{operation}: pass progress, so it goes to the server as a named run.")
    if operation not in DESKTOP_TOOL_REQUESTS or operation not in RUN_SPECS:
        raise RuntimeError(f"{operation}: a named run needs DESKTOP_TOOL_REQUESTS and RUN_SPECS.")


def server_control(is_cancelled: Callable[[], bool] | None) -> str | None:
    """0.8.61: the server run's control for a local job's stop request: "pause" (the run keeps
    its progress for Continue) unless the job's token says its Cancel discards the work
    (``discard_requested``), then "cancel"; None while nothing was asked."""

    if is_cancelled is None or not is_cancelled():
        return None
    token = getattr(is_cancelled, "__self__", None)
    return "cancel" if getattr(token, "discard_requested", False) is True else "pause"
