"""Route allowed desktop tool operations to the verified automation writer.

0.8.61 (Pause, Continue and Cancel; no Stop): a local job's stop request (its ``is_cancelled``
answering True) pauses the server's run, so its progress is kept for Continue; only a job whose
token says its Cancel discards the work (``discard_requested``) cancels the run
(``server_control``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from inspect import signature
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopRunUnconfirmed,
    DesktopServer,
    DesktopServerDisconnected,
    DesktopServerUnavailable,
)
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
        "audio.trim.findings",
        "audio.trim.dismiss",
        "audio.trim.preview",
        "audio.trim.undo",
        "library.tempo_key.preview",
        "library.tempo_key.execute",
        "library.tempo_key.batch.plan",
        "library.tempo_key.batch.results",
        "library.tempo_key.batch.preview",
        "library.mood.help",
        "library.mood.preview",
        "library.mood.execute",
        "library.mood.batch.plan",
        "library.mood.batch.results",
        "review.undo",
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
# 0.9.1: these read each song whole, and an Undo copies it too.
_LONG_TRIM_CALLS: Final = frozenset({"audio.trim.preview", "audio.trim.undo"})
_PLAYLIST_RECIPE_RUNS: Final = frozenset(
    f"plex.playlists.recipes.{action}"
    for action in ("preview", "execute", "undo", "delete.preview", "delete")
) | frozenset(f"plex.playlists.m3u.{action}" for action in ("preview", "execute", "undo"))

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
        "audio.repair_duration_header.preview",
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
        "library.leveling.measure",
        "library.leveling.execute",
        "audio.trim.find",
        "audio.trim.execute",
        "library.tempo_key.batch.measure",
        "library.tempo_key.batch.execute",
        "library.mood.batch.measure",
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


class ToolServerService:
    """Present the tool adapter's existing calls while the local database stays read-only.

    Preview and Apply use this same instance. A different lease, even on the same port,
    is refused by the DesktopServer client. Unmapped writes never fall back to the desktop.
    """

    writes_via_server: Final = True

    def __init__(self, local: AutomationService, server: DesktopServer) -> None:
        self._local = local
        self._server = server

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        if operation not in _INVOKE:
            raise DesktopServerUnavailable(server_read_only_reason("run this action"))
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
        if operation.startswith("media_servers.kodi.album_covers.group."):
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
        if operation in {"media_servers.kodi.album_covers.scan.preview", *_LONG_TRIM_CALLS}:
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
        if operation not in _PLAYLIST_RECIPE_RUNS:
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
            progress: Progress | None = arguments.pop("progress", None)
            control: Callable[[], bool] | None = arguments.pop("is_cancelled", None)
            # These are local presentation controls. The server validates recovery capacity
            # for every preview, and records API transport for its own run.
            arguments.pop("recovery_capacity", None)
            arguments.pop("transport", None)
            encoded: dict[str, Any] = jsonable_encoder(arguments)
            if operation in _FOLLOWED_CALLS:
                return self._followed(operation, encoded, progress)
            if progress is not None:
                from beatneat.automation.runs import RUN_SPECS

                # Existing cover jobs return a run of their own. Other operations with a
                # running progress contract use the same run surface as Plex Sync.
                if operation in RUN_SPECS and operation != "artwork.cover_only_batch.execute":
                    return self._server.run_operation(
                        operation,
                        encoded,
                        progress=progress,
                        control=lambda: server_control(control),
                    )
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

    def stop_operation_run(self, run_id: str) -> dict[str, Any]:
        """0.8.61: the deprecated Stop is Pause."""

        return self.pause_operation_run(run_id)

    def submit_operation_run(
        self,
        operation: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        transport: str = "desktop",
    ) -> dict[str, Any]:
        if operation not in _SUBMIT_RUNS:
            raise DesktopServerUnavailable(server_read_only_reason("run this job"))
        return self._server.submit(operation, arguments or {})

    def get_operation_run(
        self,
        run_id: str,
        *,
        items_offset: int = 0,
        items_limit: int = 0,
        wait_seconds: float = 0.0,
    ) -> dict[str, Any]:
        return self._server.get(
            run_id, items_offset=items_offset, items_limit=items_limit, wait_seconds=wait_seconds
        )

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        return self._server.control(run_id, "pause")

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        return self._server.control(run_id, "cancel")

    def resume_operation_run(
        self, run_id: str, *, arguments: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        return self._server.resume(run_id, arguments)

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
    def begin(
        cls, lease: WriterLeaseController | None, show: Callable[[str], None]
    ) -> ToolWriteRoute | None:
        holder = lease.tool_server_holder() if lease is not None else None
        if holder is None and lease is not None and lease.change_refused(show, ask=True):
            return None
        return cls(lease, holder)

    def connect_server(self) -> DesktopServer | None:
        if self.lease is None or self.holder is None:
            return None
        server = self.lease.connect_tool_server(expected_holder=self.holder)
        if server is None:
            raise DesktopServerUnavailable("The database writer changed. Review the action again.")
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
            show("The database writer changed. Preview again.")
            return False
        return True


def undo_with_backups(service: object) -> Literal["undo", "no_undo"]:
    """0.9.9: how a tool whose writes follow Settings > Backup strategy can take a file change
    back now: "undo", or "no_undo" with Database history only. An adapter's ``read_undo`` can
    answer this. The settings are this window's, also while the server writes."""

    from beatneat.application.backup_policy import full_backups_are_on

    local = service._local if isinstance(service, ToolServerService) else service
    sessions = getattr(local, "session_factory", None)
    return "undo" if sessions is None or full_backups_are_on(sessions) else "no_undo"


@dataclass(frozen=True, slots=True)
class ToolWritePreview:
    route: ToolWriteRoute
    service: ToolService
    data: dict[str, Any]


def server_control(is_cancelled: Callable[[], bool] | None) -> str | None:
    """0.8.61: the server run's control for a local job's stop request: "pause" (the run keeps
    its progress for Continue) unless the job's token says its Cancel discards the work
    (``discard_requested``), then "cancel"; None while nothing was asked."""

    if is_cancelled is None or not is_cancelled():
        return None
    token = getattr(is_cancelled, "__self__", None)
    return "cancel" if getattr(token, "discard_requested", False) is True else "pause"
