"""Model Context Protocol server for BeatNeat."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool, StrictInt

from beatneat import __version__
from beatneat.application.backup_retention import BackupRetentionError
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.removal_playlists import PlaylistRemovalChoice
from beatneat.application.tag_import import TagImportEncoding, TagImportIdentity
from beatneat.application.update_check import UpdateCheckError
from beatneat.automation.acoustid_link_contract import (
    ACOUSTID_LINK_INPUT_ERROR,
    ACOUSTID_LINK_OPERATIONS,
    validate_acoustid_link_request,
)
from beatneat.automation.ai_app_limits import AI_APP_CALL, REFUSED_CODE
from beatneat.domain.album_details import AlbumDetailField
from beatneat.domain.audio_leveling import LevelingMethod, LevelingMode, LevelingTarget
from beatneat.domain.credential_test import (
    CREDENTIAL_TEST_INPUT_ERROR,
    CREDENTIAL_TEST_OPERATION,
    CredentialProvider,
    CredentialTestRequest,
    CredentialTestResult,
)
from beatneat.domain.garbled_letters import LetterPreviewRequest
from beatneat.domain.leveling_preview import LevelingPreview
from beatneat.domain.mood_measurements import EnergyChoice, ValenceChoice
from beatneat.domain.mood_review import MoodGroup
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput
from beatneat.domain.rename_batch_requests import (
    RenameBatchID,
    RenameBatchKind,
    RenameBatchLimit,
    RenameBatchOffset,
)
from beatneat.domain.representative_cover import RepresentativeKind
from beatneat.domain.sound_requests import SoundRecipeInput
from beatneat.domain.split_album_requests import (
    SplitAlbumPreviewRequest,
    SplitAlbumSong,
    SplitAlbumValues,
)
from beatneat.domain.tag_editor import TagAction
from beatneat.domain.tag_names import DEFAULT_FILE_PATTERN
from beatneat.domain.tempo_key_choice import ExistingValue, MeasuredTag
from beatneat.domain.track_list import (
    AlbumFieldValues,
    TrackListChoice,
    TrackListEntry,
    TrackListField,
    TrackReference,
)
from beatneat.installation_guard import (
    InstallationChangedError,
    check_installation_admission,
)

from .activity import ActivityRegistry
from .approval_batch import ApprovalBatchPreview, ApprovalBatchRecord, ApprovalBatchTrack
from .argument_requests import check_tool_arguments, say_what_tools_know
from .audio_leveling_operations import LevelingRequest
from .format_conversion_operations import FormatConversionRequest
from .lanes import LaneUnavailableError
from .lyrics_batch import LYRICS_LOOKUP, LyricsBatchScope
from .mcp_installation import installation_tool_error
from .musicbrainz_recheck_runs import RECHECK_START, RECHECK_STATUS, RecheckScope
from .playback_server import add_playback_tools
from .plugin_runs import PLUGIN_RESULTS, PLUGIN_RUN, PluginRunScope
from .release_fill import PREVIEW as RELEASE_FILL_PREVIEW
from .selection_request import SelectionFilter, SongId
from .service import AutomationService, _provider_recovery_arguments
from .sound_operations import SoundRequest
from .standing_decision_contract import (
    StandingBatchKind,
    StandingBatchPreview,
    StandingBatchRecord,
    StandingBatchTrack,
)
from .tag_editor import (
    TAG_APPLY,
    TAG_INSPECT,
    TAG_NAMES_PREVIEW,
    TAG_PREVIEW,
    TagEditTrack,
    TagTrackReference,
)
from .tag_editor_batches import (
    TAG_BATCH_APPLY,
    TAG_BATCH_ITEMS,
    TAG_BATCH_PREVIEW,
    TAG_UNDO,
    ItemKind,
)
from .tag_import import TAG_IMPORT_PREVIEW
from .tempo_key_batch import TempoKeyScope
from .transaction_refusals import TRANSACTION_REFUSAL_STATUS, transaction_refusal_detail

# Tool calls a probe makes without registering itself as work (0.7.54). 0.7.78: reading an
# operation run (a client polls it) is a probe too.
_PROBE_TOOLS = frozenset(
    {
        "system_status",
        "system_activity",
        "system_capabilities",
        "operations_runs_get",
        "operations_runs_list",
    }
)


def _track_tool_calls(server: MCPServer, service: AutomationService) -> None:
    """Register every tool call in the service's activity registry."""

    registry = getattr(service, "activity", None)
    if not isinstance(registry, ActivityRegistry):
        return
    from .interface_map import tool_operation

    catalog = _catalog_names()

    def operation_of(tool: str) -> str:
        # 0.7.69: the shared tool -> operation map (interface_map.TOOL_OPERATIONS included).
        return tool_operation(tool, catalog) or f"mcp {tool}"

    manager: Any = server._tool_manager
    original = manager.call_tool

    async def tracked(name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        try:
            check_installation_admission()
        except InstallationChangedError as exc:
            raise installation_tool_error(name, exc) from exc
        if name in _PROBE_TOOLS:
            return await original(name, arguments, *args, **kwargs)
        if name == "operation_call":
            operation = str(arguments.get("operation", name))
            inner = arguments.get("arguments")
            values = inner if isinstance(inner, dict) else {}
        else:
            operation = operation_of(name)
            values = arguments if isinstance(arguments, dict) else {}
        lane_arguments = None
        if registry.lane_of(operation) is not None:
            # 0.7.78: the lane check compares the files the call names; the cached
            # research_lane_concurrent is refreshed on a worker thread.
            lane_arguments = values
            policy = registry.lanes
            if policy is not None:
                await anyio.to_thread.run_sync(policy.refresh)
        try:
            activity_id = registry.begin(operation, transport="mcp", arguments=lane_arguments)
        except InstallationChangedError as exc:
            raise installation_tool_error(name, exc) from exc
        except LaneUnavailableError as exc:
            detail = {"status": 409, **exc.document()}
            raise ToolError(f"Error executing tool {name}: {json.dumps(detail)}") from exc
        outcome = "failed"
        try:
            result = await original(name, arguments, *args, **kwargs)
            outcome = "completed"
            return result
        finally:
            registry.end(activity_id, outcome=outcome)

    manager.call_tool = tracked


def _typed_tool_refusals(server: MCPServer) -> None:
    """Report an anticipated refusal as a typed tool error, not an opaque crash.

    The MCP SDK reports any exception but its own ``ToolError`` as "Error executing tool <name>" and
    withholds its text, so a refusal (``ValueError``) or a rolled-back rename
    (``FilenameRenameError``) would reach the client without its reason. Such a failure becomes a
    ``ToolError`` whose text is "Error executing tool <name>: " and a JSON object: ``status`` (409
    for a rename refusal, 400 for another refusal, as on HTTP), ``error`` (the code:
    ``filename_rename_refused``, ``filename_rename_rolled_back``,
    ``filename_rename_recovery_required``, ``backup_plan_refused`` with its ``reason`` and
    ``next_steps``, or ``refused``) and ``message``. 0.8.34 (part SC): an update check that could
    not complete (``UpdateCheckError``) is the HTTP API's 502/503 with its ``update_check_<kind>``
    code, ``update_check_unavailable`` when GitHub cannot be reached. 0.8.37 (part LA): a metadata
    write, cover write, duplicate removal, lossless conversion or folder-art move the transaction
    refused or rolled back is the HTTP API's 409 with its code (``metadata_mutation_failed``,
    ``artwork_write_failed``, ``duplicate_removal_refused``, ``lossless_conversion_refused``,
    ``folder_art_refused``; ``automation/transaction_refusals``). Other exceptions stay crashes.
    """

    manager: Any = server._tool_manager
    original = manager.call_tool

    async def typed(name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        from beatneat.automation.genre_history_catalog import (
            PLAYED_BY_YEAR_MOVED,
            RETIRED_PLAYED_BY_YEAR,
        )

        if name == RETIRED_PLAYED_BY_YEAR.replace(".", "_"):
            raise ToolError(PLAYED_BY_YEAR_MOVED)
        if name == "settings_credentials_test" or (
            name == "operation_call" and arguments.get("operation") == CREDENTIAL_TEST_OPERATION
        ):
            # Validate before SDK error formatting can include a key pasted by mistake.
            values = (
                arguments if name == "settings_credentials_test" else arguments.get("arguments")
            )
            try:
                CredentialTestRequest.model_validate(values)
            except ValueError:
                raise ToolError(CREDENTIAL_TEST_INPUT_ERROR) from None
        operation = (
            arguments.get("operation") if name == "operation_call" else name.replace("_", ".")
        )
        if isinstance(operation, str) and operation in ACOUSTID_LINK_OPERATIONS:
            values = arguments.get("arguments") if name == "operation_call" else arguments
            try:
                validate_acoustid_link_request(operation, values)
            except ValueError:
                raise ToolError(ACOUSTID_LINK_INPUT_ERROR) from None
        try:
            return await original(name, arguments, *args, **kwargs)
        except UnexpectedToolError as exc:
            # The tool body raised (argument validation errors are plain ToolErrors already).
            cause = exc.__cause__
            if isinstance(cause, InstallationChangedError):
                raise installation_tool_error(name, cause) from cause
            if isinstance(cause, FilenameRenameError):
                detail: dict[str, object] = {"status": 409, **cause.document()}
            elif isinstance(cause, BackupRetentionError):
                # 0.8.x (unreleased; part H): a refused backup cleanup plan, with its reason
                # and next steps.
                detail = {"status": 400, **cause.document()}
            elif isinstance(cause, UpdateCheckError):
                detail = {"status": cause.http_status, **cause.document()}
            elif cause is not None and (refusal := transaction_refusal_detail(cause)) is not None:
                detail = {"status": TRANSACTION_REFUSAL_STATUS, **refusal}
            elif isinstance(cause, ValueError):
                detail = {"status": 400, "error": "refused", "message": str(cause)}
            else:
                raise
            raise ToolError(f"Error executing tool {name}: {json.dumps(detail)}") from cause

    manager.call_tool = typed


def _limit_connected_apps(server: MCPServer, service: AutomationService) -> None:
    """Let a connected app look and prepare only, until the person allows more (0.8.67).

    This wraps every other layer, so a refused call reaches no tool, lane or activity entry. A
    tool without a catalog operation is refused too (automation/ai_app_limits.py)."""

    from .interface_map import tool_operation

    catalog = _catalog_names()
    manager: Any = server._tool_manager
    original = manager.call_tool

    async def limited(name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        operation: str | None
        values: object
        if name == "operation_call":
            wanted = arguments.get("operation") if isinstance(arguments, dict) else None
            operation = wanted if isinstance(wanted, str) else None
            values = arguments.get("arguments") if isinstance(arguments, dict) else None
        else:
            operation, values = tool_operation(name, catalog), arguments
        refusal = await anyio.to_thread.run_sync(service.ai_app_refusal, operation, values)
        if isinstance(refusal, str):
            detail = {"status": 403, "error": REFUSED_CODE, "message": refusal}
            raise ToolError(f"Error executing tool {name}: {json.dumps(detail)}")
        mark = AI_APP_CALL.set(True)
        try:
            return await original(name, arguments, *args, **kwargs)
        finally:
            AI_APP_CALL.reset(mark)

    manager.call_tool = limited


def _present(**arguments: Any) -> dict[str, Any]:
    """An operation's arguments without the optional ones left unset."""

    return {name: value for name, value in arguments.items() if value is not None}


def _catalog_names() -> list[str]:
    from .service import _CAPABILITIES

    return [item.name for item in _CAPABILITIES]


def create_mcp_server(
    service: AutomationService, *, on_ready: Callable[[], None] | None = None
) -> MCPServer:
    """Create a typed MCP server over the shared automation facade."""

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
        if on_ready is not None:
            on_ready()
        yield

    server = MCPServer(
        name="beatneat",
        title="BeatNeat",
        version=__version__,
        description=(
            "Safe, explainable MP3/M4A/MP4/FLAC/Ogg/APE/MP2/WMA inventory, research, "
            "Review, and transaction tools."
        ),
        instructions=(
            "Prefer read-only tools first. Never execute a media mutation without calling its "
            "preview tool and presenting the exact confirmation identifier to the user. "
            f"When a tool answers {REFUSED_CODE}, the person has not allowed connected apps to "
            "apply changes: tell them what you prepared and that they can apply it in BeatNeat, "
            "and don't look for another way."
        ),
        lifespan=lifespan if on_ready is not None else None,
    )

    _track_tool_calls(server, service)
    _typed_tool_refusals(server)
    check_tool_arguments(server)
    _limit_connected_apps(server, service)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_status(
        integrity_check: bool = False, full_integrity_check: bool = False
    ) -> dict[str, Any]:
        """Return sanitized application and database health without waiting for running work.

        Includes AcoustID user API key availability and local Chromaprint version advice.
        ``integrity_check`` runs SQLite's quick_check. ``full_integrity_check`` runs the full
        integrity_check. Both read the live database and can take a while.
        """
        return service.system_status(
            integrity_check=integrity_check, full_integrity_check=full_integrity_check
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_activity() -> dict[str, Any]:
        """What this server is doing now: operations in flight, a running write, its lease."""
        return service.system_activity()

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def system_drain(
        exit_when_drained: bool = True,
        wait_seconds: float = 0.0,
        reason: str | None = None,
        stop_runs: bool = False,
    ) -> dict[str, Any]:
        """Drain this server for a restart: refuse new writes, let those in flight finish, then
        (``exit_when_drained``) exit; ``wait_seconds`` waits for the drain. ``stop_runs`` stops
        every operation run at its next safe boundary (paused)."""
        return service.drain_writes(
            exit_when_drained=exit_when_drained,
            wait_seconds=wait_seconds,
            reason=reason,
            stop_runs=stop_runs,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def system_drain_cancel() -> dict[str, Any]:
        """Accept writes again after system_drain, unless the server already started exiting."""
        return service.cancel_drain()

    # 0.8.59: the desktop app hands writing to a running server.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def system_take_writing(wait_seconds: float = 0.0) -> dict[str, Any]:
        """Make this read-only server the writer now, when no other BeatNeat process writes
        (``wait_seconds``, 0-60, keeps trying meanwhile); never takes it from a live writer."""
        return service.take_writing(wait_seconds=wait_seconds)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_capabilities() -> dict[str, Any]:
        """List automation operations, safety classifications and platform limits."""
        return service.capabilities()

    # 0.7.78: durable asynchronous operation runs.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def operations_runs_submit(
        operation: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Run a catalog operation asynchronously: returns run_id at once; the run, its items and
        its result are kept server-side (operations_runs_get). ``arguments`` are the operation's own
        (an execute still names its preview's confirmation_id)."""
        return service.submit_operation_run(operation, arguments, transport="mcp")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def operations_runs_get(
        run_id: str, items_offset: int = 0, items_limit: int = 100, wait_seconds: float = 0.0
    ) -> dict[str, Any]:
        """One operation run: status, progress (done, total, percent of the whole scope and
        eta_seconds), a page of its items (state, outcome, per-track receipt), its result or
        error; ``wait_seconds`` (0-300) waits for a status change."""
        return service.get_operation_run(
            run_id, items_offset=items_offset, items_limit=items_limit, wait_seconds=wait_seconds
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def operations_runs_list(
        status: str | None = None, operation: str | None = None, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """The kept operation runs, newest first (status: comma-separated, or active)."""
        return service.list_operation_runs(
            status=status, operation=operation, limit=limit, offset=offset
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=True
        )
    )
    def operations_runs_cancel(
        run_id: str, paused_segment: Annotated[int | None, Field(ge=1, strict=True)] = None
    ) -> dict[str, Any]:
        """Cancel an operation run: end it at its next safe boundary (a queued or paused run at
        once) and discard its progress and saved position, so the next submit begins fresh
        (0.8.61; to keep them, pause). Finished writes stay, with their Undo. Supply
        paused_segment to end only the paused segment you observed."""
        return service.cancel_operation_run(run_id, paused_segment=paused_segment)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def operations_runs_pause(run_id: str) -> dict[str, Any]:
        """Pause an operation run at its next safe boundary and keep its progress;
        operations_runs_resume (Continue) goes on, after a restart too."""
        return service.pause_operation_run(run_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def operations_runs_stop(run_id: str) -> dict[str, Any]:
        """Deprecated: an alias of operations_runs_pause, kept for older clients."""
        return service.stop_operation_run(run_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def operations_runs_resume(
        run_id: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Continue (resume) a paused (or, as a new run, an interrupted) run with the items
        left; Full Auto and plex.sync.execute need ``arguments.confirmation_id`` of a new
        preview."""
        return service.resume_operation_run(run_id, arguments=arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_sqlite_status() -> dict[str, Any]:
        """The SQLite this process runs on and its updates: the running version and library, the
        bundled package, the latest SQLite and package the last check found, an update staged for
        the next start and the notice; no network request (system_sqlite_update_check is generic).
        """
        return service.sqlite_status()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_update_status() -> dict[str, Any]:
        """The scheduled update checks: schedule, release channel, the last check and its result,
        the next check; no network request (system_update_check is generic)."""
        return service.update_status()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_media_formats() -> dict[str, Any]:
        """List the native audio formats and the checks that protect each container."""
        return service.media_formats()

    # Plugins that propose: system.plugins.* (automation/plugin_operations.py).
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_plugins_list() -> dict[str, Any]:
        """The installed plugins, their states and grants, and whether plugins can run here."""
        return service.plugins_list()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_plugins_get(plugin_id: str) -> dict[str, Any]:
        """One installed plugin: manifest, permissions in plain words, limits, recent journal."""
        return service.plugins_get(plugin_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_plugins_journal(
        plugin_id: str | None = None, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """The append-only plugin journal, newest first."""
        return service.plugins_journal(plugin_id=plugin_id, limit=limit, offset=offset)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def system_plugins_install_preview(
        package_path: str, grants: list[str] | None = None
    ) -> dict[str, Any]:
        """Check a plugin package; name the plugin, its version and every permission, and
        return the single-use confirmation_id that binds them (stored for ten minutes;
        nothing is installed)."""
        return service.plugins_install_preview(Path(package_path), grants=grants)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def system_plugins_install_execute(
        package_path: str, confirmation_id: str, grants: list[str] | None = None
    ) -> dict[str, Any]:
        """Install exactly what the preview showed; writes the database and plugin folder."""
        return service.plugins_install_execute(
            Path(package_path), grants=grants, confirmation_id=confirmation_id
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def system_plugins_update_preview(
        plugin_id: str, package_path: str, grants: list[str] | None = None
    ) -> dict[str, Any]:
        """Check a newer version of a plugin, show its permission changes and store the
        single-use confirmation_id (nothing is updated)."""
        return service.plugins_update_preview(plugin_id, Path(package_path), grants=grants)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def system_plugins_update_execute(
        plugin_id: str, package_path: str, confirmation_id: str, grants: list[str] | None = None
    ) -> dict[str, Any]:
        """Update exactly what the preview showed."""
        return service.plugins_update_execute(
            plugin_id, Path(package_path), grants=grants, confirmation_id=confirmation_id
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def system_plugins_enable(plugin_id: str) -> dict[str, Any]:
        """Check the plugin's signature, files and reviewed list again, then enable it."""
        return service.plugins_enable(plugin_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def system_plugins_disable(plugin_id: str) -> dict[str, Any]:
        """Disable a plugin; its grants, findings and proposals stay."""
        return service.plugins_disable(plugin_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def system_plugins_permissions_preview(plugin_id: str, grants: list[str]) -> dict[str, Any]:
        """Show a plugin's permissions after a change and store the single-use
        confirmation_id a grant needs."""
        return service.plugins_permissions_preview(plugin_id, grants)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def system_plugins_permissions_set(
        plugin_id: str, grants: list[str], confirmation_id: str | None = None
    ) -> dict[str, Any]:
        """Set the previewed permissions; a grant needs confirmation_id, a revoke does not."""
        return service.plugins_permissions_set(plugin_id, grants, confirmation_id=confirmation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def system_plugins_remove_preview(plugin_id: str) -> dict[str, Any]:
        """Show where a plugin's package goes and how many of its proposals wait in Review,
        and store the single-use confirmation_id."""
        return service.plugins_remove_preview(plugin_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def system_plugins_remove_execute(plugin_id: str, confirmation_id: str) -> dict[str, Any]:
        """Remove a plugin as previewed: its package to managed recovery, never deleted."""
        return service.plugins_remove_execute(plugin_id, confirmation_id=confirmation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def system_plugins_sandbox_preview() -> dict[str, Any]:
        """Show what Remove plugin sandbox removes (the plugin AppContainer profiles and the
        runtime folder), with the confirmation_id."""
        return service.plugins_sandbox_preview()

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def system_plugins_sandbox_remove(confirmation_id: str) -> dict[str, Any]:
        """Remove the plugin sandbox as previewed; installed plugins do not change."""
        return service.plugins_sandbox_remove(confirmation_id=confirmation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def operation_call(operation: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invoke any catalog operation; inspect capabilities and preview writes first."""
        return service.invoke(operation, arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_list_roots() -> dict[str, Any]:
        """List saved scan roots."""
        return service.list_roots()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_add_root(path: str, recursive: bool = True) -> dict[str, Any]:
        """Add or update an existing local or UNC directory as a scan root."""
        return service.add_root(Path(path), recursive=recursive)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_remove_root(path: str) -> dict[str, Any]:
        """Remove a saved scan root without changing media files."""
        return service.remove_root(Path(path))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_selection_summary(
        ids: list[SongId] | None = None,
        filter: SelectionFilter | None = None,
        excluded_ids: list[SongId] | None = None,
    ) -> dict[str, Any]:
        """Read totals and common tags by inventory ids or Library filter minus unticked ids."""
        return service.invoke(
            "library.selection.summary",
            _present(
                ids=ids,
                filter=filter.model_dump(exclude_unset=True) if filter is not None else None,
                excluded_ids=excluded_ids,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_list_inventory(
        limit: int = 100,
        offset: int = 0,
        sort_column: int = 0,
        descending: bool = False,
        active_roots_only: bool = True,
        pipeline: str = "all",
        text: str = "",
        formats: list[str] | None = None,
        view: str = "all",
        quality: str = "any",
        genre: str | None = None,
        year: int | None = None,
        need: str | None = None,
        plex: str = "any",
        recent_changes_days: int | None = None,
        recent_changes_include_outside: bool | None = None,
        include_needs: bool = False,
        include_view_counts: bool = False,
    ) -> dict[str, Any]:
        """Page and sort the persisted supported-media inventory.

        ``pipeline`` is a Library filter value, e.g. ``damaged_source`` (damaged sources retained
        for manual review), ``integrity_outdated`` (a saved verdict from an older audit version:
        check it again), ``integrity_repairable`` (only a truncated final frame),
        ``decode_glitches`` (0.8.64: the files the Full decode check found playing with glitches)
        or ``video_track`` (the files with a video track, which Duplicates leaves out). ``text`` is
        the Library's search: words matched against title, artist, album, file name and path.
        ``formats`` keeps only those file extensions (e.g. ``["flac"]``).
        Set a built-in ``view`` and optional quality, genre, year, issue or cached Plex filter. Use
        ``include_needs`` to include indexed issues and the ``similar_tracks`` count. Filter
        ``need`` with ``similar_audio`` for exact indexed fingerprint matches or
        ``incomplete_album`` for gaps under a consistent tagged single-disc total.
        Use ``include_view_counts`` to count the views.
        """
        return service.list_inventory(
            limit=limit,
            offset=offset,
            sort_column=sort_column,
            descending=descending,
            active_roots_only=active_roots_only,
            pipeline=pipeline,
            text=text,
            formats=formats,
            view=view,
            quality=quality,
            genre=genre,
            year=year,
            need=need,
            plex=plex,
            recent_changes_days=recent_changes_days,
            recent_changes_include_outside=recent_changes_include_outside,
            include_needs=include_needs,
            include_view_counts=include_view_counts,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_saved_views_list(source: Literal["tracks", "albums", "review"]) -> dict[str, Any]:
        """List named Library views and their available column groups."""
        return service.invoke("library.saved_views.list", {"source": source})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_saved_views_save(
        view: dict[str, Any], view_id: str | None = None, expected_revision: str | None = None
    ) -> dict[str, Any]:
        """Save a view preference from its name and layout, or update it at a given revision."""
        return service.invoke(
            "library.saved_views.save",
            _present(view=view, view_id=view_id, expected_revision=expected_revision),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_saved_views_delete(view_id: str, expected_revision: str) -> dict[str, Any]:
        """Remove a saved view preference at its current revision."""
        return service.invoke(
            "library.saved_views.delete",
            _present(view_id=view_id, expected_revision=expected_revision),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_saved_views_read(
        view_id: str | None = None,
        layout: dict[str, Any] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read one ordered page, including any requested indexed custom text."""
        return service.invoke(
            "library.saved_views.read",
            _present(view_id=view_id, layout=layout, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_albums_why_split(title: str) -> dict[str, Any]:
        """Read an album's songs and name the players that split it, and why. Changes nothing."""
        return service.invoke("library.albums.why_split", {"title": title})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_albums_list(
        text: str = "",
        covers: str = "any",
        limit: int = 50,
        offset: int = 0,
        include_paths: bool = False,
        filter: str = "all",
        sort: str = "album_artist",
        descending: bool = False,
        one_track: str = "show",
    ) -> dict[str, Any]:
        """Read-only: the Library's albums (tracks grouped by album title and album artist) with
        their track count, tracks with an embedded cover, years, genre, formats, cover state and
        why it is flagged, as the desktop's Albums view lists them. ``covers``: ``any``,
        ``missing`` (no track has a cover) or ``partial`` (some lack one). ``filter``: ``all``,
        ``needs_attention``, ``no_cover``, ``some_missing``, ``check_cover``, ``small_cover``,
        ``mixed_covers`` or ``not_identified``. ``sort``: ``album_artist``, ``album``,
        ``year``, ``tracks``, ``genre``, ``cover_state``, ``missing_covers``,
        ``recently_added`` or ``in_review``, with ``descending``. ``one_track``: ``show``,
        ``hide`` or ``singles``."""

        return service.invoke(
            "library.albums.list",
            _present(
                text=text or None,
                covers=covers,
                limit=limit,
                offset=offset,
                include_paths=include_paths,
                filter=filter,
                sort=sort,
                descending=descending,
                one_track=one_track,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_albums_completeness_audit(
        status: Literal["incomplete", "complete", "unknown", "all"] = "incomplete",
        limit: int = 50,
        offset: int = 0,
        csv_output: bool = False,
    ) -> dict[str, Any]:
        """Report missing positions and discs, extra tracks and split folders for exact chosen
        albums with cached MusicBrainz tracklists. Reads only the local database."""
        return service.invoke(
            "library.albums.completeness.audit",
            _present(status=status, limit=limit, offset=offset, csv_output=csv_output),
        )

    # 0.8.61: MusicBrainz's Add Release form, filled in for an album research found nothing for.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_albums_add_to_musicbrainz_prepare(album_key: str) -> dict[str, Any]:
        """Prepare a local page that fills in MusicBrainz's Add Release form from the reviewed
        tags of an album research looked for and found no MusicBrainz release for. Sends
        nothing; the person submits it on the website."""
        return service.invoke(
            "library.albums.add_to_musicbrainz.prepare", _present(album_key=album_key)
        )

    # 0.8.61: the release groups MusicBrainz knows for an artist that the Library lacks.
    @server.tool(
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
    )
    def library_missing_albums_report(
        artist: str,
        artist_id: str | None = None,
        types: list[Literal["album", "ep", "single", "live", "compilation", "other"]] | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        official_only: bool | None = None,
        title_match: bool | None = None,
        include_owned: bool = False,
        offset: int = 0,
        csv_output: bool = False,
    ) -> dict[str, Any]:
        """Read-only: the albums, EPs, singles, live albums and compilations MusicBrainz lists
        for an artist that the Library lacks, by release type. The Library has a release group
        when a matched file belongs to it, or (title_match) when an unmatched album of the
        artist has its normalized title. Status choose_artist lists candidates to pass back as
        artist_id; csv only when the whole discography was read from offset 0. The artist's
        library.out_of_reach_count files were not there at the last scan: an album of theirs can
        be listed as missing, so say so. Reads MusicBrainz (the mirror when configured); writes no
        file or Library record."""

        return service.invoke(
            "library.missing_albums.report",
            _present(
                artist=artist,
                artist_id=artist_id,
                types=types,
                year_from=year_from,
                year_to=year_to,
                official_only=official_only,
                title_match=title_match,
                include_owned=include_owned,
                offset=offset,
                csv_output=csv_output,
            ),
        )

    # 0.8.x (unreleased; over_long_paths): every current path a write could not keep.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_paths_check(
        reasons: list[str] | None = None, limit: int = 200, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: every current file whose path a write could not keep (path_too_long,
        unsafe_name, unsafe_folder, hidden_name), with Library health's line and the
        library.rename.preview (over_long_only) that renames the too-long ones to fit."""

        return service.invoke(
            "library.paths.check", _present(reasons=reasons, limit=limit, offset=offset)
        )

    # 0.8.21, rulings (dm)-(dr): the genre rules and the genre repair.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_genres_classify(
        values: list[str] | None = None, limit: int = 500, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: classify genre values with the saved genre rules (category: junk, missing,
        spelling, merge, list, descriptor (decades too), content_label, holiday, keep or refused;
        the target value; the
        genres it names). Without values, every current genre value with its file count, and
        the canonical spellings."""

        return service.invoke(
            "library.genres.classify", _present(values=values, limit=limit, offset=offset)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def library_genres_repair_plan(
        plan_id: str | None = None,
        paths: list[str] | None = None,
        reasons: list[str] | None = None,
        sources: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        compare_sources: bool = False,
        compare_hierarchy: bool = False,
    ) -> dict[str, Any]:
        """Read-only: plan the genre repair: every file whose genre is junk, missing, a minority
        spelling, a merged name, a list, a descriptor or a resolvable Holiday, with the proposed
        genre, its source (MusicBrainz, the earliest backup, a mirror copy) and evidence. Rows
        needing several genres are held. Long: submit as an operation run. ``plan_id`` pages a
        kept plan without planning again. Set ``compare_hierarchy`` to use the bundled MusicBrainz
        genre tree and audit the order of the stored list of genres. The
        ``stats.out_of_reach_count`` songs are in no other number: the last scan could not reach
        them."""

        return service.invoke(
            "library.genres.repair.plan",
            _present(
                plan_id=plan_id,
                paths=paths,
                reasons=reasons,
                sources=sources,
                limit=limit,
                offset=offset,
                compare_sources=compare_sources,
                compare_hierarchy=compare_hierarchy,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def library_genres_styles_review(path: str) -> dict[str, Any]:
        """Show fresh Discogs style evidence for one verified track and link its exact release."""
        return service.invoke("library.genres.styles.review", {"path": path})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def library_genres_lastfm_review(
        path: str, scope: Literal["album", "artist"] = "album"
    ) -> dict[str, Any]:
        """Show Last.fm genre evidence with its source and attribution for personal use."""
        return service.invoke("library.genres.lastfm.review", {"path": path, "scope": scope})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def library_genres_repair_preview(
        plan_id: str | None = None,
        paths: list[str] | None = None,
        reasons: list[str] | None = None,
        sources: list[str] | None = None,
        limit: int | None = None,
        genre_choices: dict[str, list[str]] | None = None,
        discogs_style: str | None = None,
    ) -> dict[str, Any]:
        """Preview the genre repair: bind a plan's writable rows (or a filtered subset, or the
        first ``limit`` as a pilot) into a confirmation_id, with counts, a sample per source,
        the backups' size and the recovery folder's capacity. Each row names the genres it
        writes (several as several values); ``genre_choices`` (record id -> genres) are the
        user's picks among a row's values and choices. Show the user the counts and the
        samples before executing. Provide one path and the bundled MusicBrainz name in
        ``discogs_style`` to preview an explicit style offer."""

        return service.invoke(
            "library.genres.repair.preview",
            _present(
                plan_id=plan_id,
                paths=paths,
                reasons=reasons,
                sources=sources,
                limit=limit,
                genre_choices=genre_choices,
                discogs_style=discogs_style,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_evidence_confidence_refit_preview() -> dict[str, Any]:
        """Fit a new evidence confidence model on the decided proposals and compare it with the
        active one, held out (before and after per field, with 95 % intervals). Stores only
        the waiting preview; applies nothing. Long: submit as an operation run (its Continue
        goes on after the last finished fit)."""

        return service.invoke("library.evidence_confidence.refit.preview", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_evidence_confidence_refit_execute(confirmation_id: str) -> dict[str, Any]:
        """Apply a previewed refit on its confirmation_id: research uses the new model for new
        proposals (database only; never a media file). Returns the operation_id for Undo and
        the refresh that brings the stored values to the new model."""

        return service.invoke(
            "library.evidence_confidence.refit.execute", {"confirmation_id": confirmation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_evidence_confidence_refit_undo(operation_id: str) -> dict[str, Any]:
        """Undo an applied refit on its operation_id: the model active before it is used again
        (database only)."""

        return service.invoke(
            "library.evidence_confidence.refit.undo", {"operation_id": operation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_accuracy_report_run() -> dict[str, Any]:
        """Measure how often confident proposals were right in the latest decisions, by field
        and evidence kind with 95 % intervals, and store the report (database only; never a
        media file). Suggests a refit when the model falls behind; never refits. Long: submit
        as an operation run (its Continue goes on after the last batch of decisions counted)."""

        return service.invoke("library.accuracy_report.run", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_accuracy_report_latest() -> dict[str, Any]:
        """The newest accuracy report, its standing refit suggestion, the active model and the
        schedule (read-only)."""

        return service.invoke("library.accuracy_report.latest", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_accuracy_report_history(limit: int = 24) -> dict[str, Any]:
        """Every stored accuracy report's confident band, newest first (read-only)."""

        return service.invoke("library.accuracy_report.history", {"limit": limit})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_evidence_confidence_refresh(
        all_current: bool = False,
        limit: int | None = None,
        count_only: bool = False,
    ) -> dict[str, Any]:
        """Work out the evidence confidence of every track's current research candidates
        (stored before 0.8.37, or from another model): stores it in the database (no file
        changes). count_only says how many are selected. Long: submit as an operation run."""

        return service.invoke(
            "library.evidence_confidence.refresh",
            _present(all_current=all_current or None, limit=limit, count_only=count_only or None),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_genres_read(
        paths: list[str] | None = None,
        limit: int | None = None,
        workers: int | None = None,
        count_only: bool = False,
    ) -> dict[str, Any]:
        """Read every genre of the Library files scanned before every genre was kept
        (their rows hold the first genre only): the genre tag only, never the audio; stores
        the genres in the database (no file changes). count_only says how many rows are left, and
        in out_of_reach_count how many songs the last scan could not reach. Long: submit as an
        operation run."""

        return service.invoke(
            "library.genres.read",
            _present(paths=paths, limit=limit, workers=workers, count_only=count_only or None),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_genres_repair_execute(
        confirmation_id: str, batch_size: int = 128, synchronize_plex: bool = True
    ) -> dict[str, Any]:
        """Write a confirmed genre repair in batches: only the genre changes, through the
        metadata transaction (backup, verification, journal, Undo per batch), with a Plex sync
        per batch. Hours for the whole library: submit as an operation run (pause, resume and
        cancel stop between batches; a resume continues with the same confirmation)."""

        return service.invoke(
            "library.genres.repair.execute",
            _present(
                confirmation_id=confirmation_id,
                batch_size=batch_size,
                synchronize_plex=synchronize_plex,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_genres_repair_undo(operation_id: str) -> dict[str, Any]:
        """Restore one genre repair batch (its undo_operation_id) from its verified backups."""

        return service.invoke("library.genres.repair.undo", _present(operation_id=operation_id))

    # 0.8.17: Use the album's main cover on a Mixed covers album's odd tracks.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_albums_mixed_covers_plan(
        keys: list[str] | None = None, status: str = "all", limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: plan Use the album's main cover for the named albums (``keys`` from
        library_albums_list), or every Mixed covers album: the main cover (most tracks' picture,
        its largest rendition and the file it comes from), each odd track (why it is odd; a
        reviewed, kept, waiting or stand-in cover is offered unchecked) and the albums left out
        with why (compilation, small main cover, ...). A tie (no clear main cover) is
        ``needs_choice`` with its ``candidates``: the user picks one, never you on their behalf.
        ``status``: ``all``, ``offered``, ``needs_choice`` or ``skipped``. No media file is
        opened."""

        return service.invoke(
            "library.albums.mixed_covers.plan",
            _present(keys=keys, status=status, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def library_albums_mixed_covers_preview(
        keys: list[str], choices: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Preview the selected albums. Read the main cover's bytes from
        the album's own file (it must still have the SHA-256 its facts chose), checks each odd
        track on disk and the compilation flags, and returns the plan with a confirmation_id
        (held 15 minutes, used once). A tied album without a choice comes back
        ``needs_choice`` with its ``candidates`` and is not bound: show the user the tied
        pictures and pass the one they pick in ``choices`` (album key -> the candidate's
        ``choice``). Show the user the main cover and the odd tracks before executing. Writes
        nothing."""

        return service.invoke(
            "library.albums.mixed_covers.preview", _present(keys=keys, choices=choices)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_albums_mixed_covers_execute(
        confirmation_id: str,
        record_ids: list[int] | None = None,
        synchronize_plex: bool = True,
        keys: list[str] | None = None,
        choices: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Write the album's main cover to the odd tracks of a confirmed preview (``record_ids``:
        the tracks to write, default the ones offered checked) through the artwork transaction:
        backup, verification, journal; artwork_undo reverses each operation_id. Tags and file
        names are unchanged. ``keys`` and ``choices`` (the preview's albums and picks) let
        another process rebuild the confirmation; a pick that differs from the preview's is
        refused."""

        return service.invoke(
            "library.albums.mixed_covers.execute",
            _present(
                confirmation_id=confirmation_id,
                record_ids=record_ids,
                synchronize_plex=synchronize_plex,
                keys=keys,
                choices=choices,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_get_inventory(path: str) -> dict[str, Any]:
        """Read one current inventory record by exact path.

        If recording_check_pending is true, a person must listen before individual approval.
        """
        return service.get_inventory(Path(path))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_pipeline_summary(active_roots_only: bool = True) -> dict[str, Any]:
        """Return exhaustive pipeline outcomes that reconcile to the inventory total."""

        return service.pipeline_summary(active_roots_only=active_roots_only)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_list(
        limit: int = 100,
        offset: int = 0,
        damaged_only: bool = False,
        undecided_only: bool = False,
        include_why: bool = False,
    ) -> dict[str, Any]:
        """List current Review proposals; ``damaged_only`` keeps damaged sources.

        Each item names the reviewer decision that governs its track (``reviewer_decision``);
        ``undecided_only`` leaves out tracks an active keep, hold, values or candidate decision
        governs; ``include_why`` adds each item's structured ``why`` (see review_get_why).
        If recording_check_pending is true, a person must listen before individual approval.
        """
        return service.list_review(
            limit=limit,
            offset=offset,
            damaged_only=damaged_only,
            undecided_only=undecided_only,
            include_why=include_why,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def review_unapprove(
        path: str, approval_id: str | None = None, precondition: str | None = None
    ) -> dict[str, Any]:
        """Withdraw an approval that has not been applied yet; the proposal waits again.

        The approval's decision stays in History but no longer authorizes Apply; withdrawn is
        false when the track was not approved or approval_id no longer matches the active
        approval. precondition (from review_queue_page) refuses it when the row changed since
        it was shown. No media is written.
        """
        return service.unapprove(Path(path), approval_id=approval_id, precondition=precondition)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_keep(path: str, note: str) -> dict[str, Any]:
        """Accept a track's current tags as reviewed: a durable keep decision.

        Closes its Review row, survives renames and new research, and Full Auto leaves the track as
        it is (outcome reviewer_kept). A former path of a renamed file works. No media is written.
        """
        return service.keep_reviewed(Path(path), note=note)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_decisions_record(
        path: str,
        kind: Literal["keep", "hold", "values", "candidate", "reject", "cover"],
        note: str,
        release_id: str | None = None,
        recording_id: str | None = None,
        values: dict[str, Any] | None = None,
        locks: list[str] | None = None,
        cover: dict[str, Any] | None = None,
        clear: list[str] | None = None,
    ) -> dict[str, Any]:
        """Record a durable reviewer decision for a track, by its current or a former path.

        If a recording check is pending, a person must have listened to the current file
        before choosing candidate or values. The approval accepts that file and returns
        recording_accepted and a message.

        kind: keep (current tags right), hold (never written automatically), values
        (review_approve_values's fields in ``values``, optional MusicBrainz ``release_id``),
        candidate (research's candidate of MusicBrainz ``release_id``, optional
        ``recording_id``; not a candidate id), reject (never propose or approve automatically a
        candidate of ``release_id``) or cover (``cover``: image_url and sha256, image_path, or
        keep_current). ``locks`` keep fields current (candidate, values). A note is required.
        The decision survives renames and new research; candidate and values become the
        track's manual approval on its current research. No media is written.
        """
        return service.record_reviewer_decision(
            Path(path),
            kind=kind,
            note=note,
            release_id=release_id,
            recording_id=recording_id,
            values=values,
            locks=locks,
            cover=cover,
            clear=clear,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_decisions_batch_preview(
        tracks: list[StandingBatchTrack],
        kind: StandingBatchKind,
        selection_id: str | None = None,
        note: str | None = None,
        cover: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Show the exact standing decisions and seal the supplied details."""
        return service.preview_standing_decision_batch(
            StandingBatchPreview(
                tracks=tracks, kind=kind, selection_id=selection_id, note=note, cover=cover
            )
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_decisions_batch_record(
        tracks: list[StandingBatchTrack],
        kind: StandingBatchKind,
        note: str,
        scope_id: str,
        selection_id: str,
        cover: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record a reviewed standing decision batch in one database transaction."""
        return service.record_standing_decision_batch(
            StandingBatchRecord(
                tracks=tracks,
                kind=kind,
                note=note,
                scope_id=scope_id,
                cover=cover,
                selection_id=selection_id,
            )
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_decisions_list(
        paths: list[str] | None = None,
        kinds: list[str] | None = None,
        statuses: list[str] | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List reviewer decisions newest first, with their events and whether each fits.

        Filters: paths (current or former), kinds (keep, hold, values, candidate, reject,
        cover), statuses (active, stale, superseded, revoked). Read-only.
        """
        return service.list_reviewer_decisions(
            paths=None if paths is None else [Path(item) for item in paths],
            kinds=kinds,
            statuses=statuses,
            limit=limit,
            offset=offset,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_decisions_revoke(decision_id: str, reason: str) -> dict[str, Any]:
        """Withdraw an active or stale reviewer decision with a reason; no media is written."""
        return service.revoke_reviewer_decision(decision_id, reason=reason)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def review_decisions_reconcile(
        paths: list[str] | None = None, limit: int = 500
    ) -> dict[str, Any]:
        """Record stale decisions and make fitting candidate/values decisions the approval.

        For the given paths or every track with an open decision. No media is written.
        """
        return service.reconcile_reviewer_decisions(
            paths=None if paths is None else [Path(item) for item in paths], limit=limit
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_paths_resolve(paths: list[str]) -> dict[str, Any]:
        """Resolve current or former file paths to the files' current paths (read-only).

        A write that renamed or moved a file leaves its old path in the inventory's path
        history, so a selection made before the rename still names the file.
        """
        return service.resolve_library_paths([Path(item) for item in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_list_damaged_sources(limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List damaged sources retained for manual review, with their plain-language damage."""
        return service.list_damaged_sources(limit=limit, offset=offset)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_list_candidates(path: str, limit: int = 100) -> dict[str, Any]:
        """List current candidate alternatives for one inventory path."""
        return service.list_candidates(Path(path), limit=limit)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_get_dossier(candidate_id: str) -> dict[str, Any]:
        """Read evidence for one Review candidate."""
        return service.get_dossier(candidate_id)

    # 0.8.x (unreleased; part C): approvals that wrote other values than their candidate.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_approval_divergence_audit(
        paths: list[str] | None = None,
        classes: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: current files whose newest approval wrote other values than its candidate
        (title, artist, album, album artist or date) while the file still carries the written
        album, each with both values and its class: genuine (the rules choose the candidate),
        legitimate, punctuation_only, unclear; manual approvals are counted as owner_values."""

        return service.invoke(
            "review.approval_divergence.audit",
            _present(paths=paths, classes=classes, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_approval_divergence_reopen_preview(
        paths: list[str] | None = None, include_unclear: bool = False
    ) -> dict[str, Any]:
        """Read-only: the genuine files (include_unclear adds unclear ones) that would go back to
        Review as proposals of their candidate's values; a confirmation_id."""

        return service.invoke(
            "review.approval_divergence.reopen.preview",
            _present(paths=paths, include_unclear=include_unclear),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_approval_divergence_reopen_execute(
        confirmation_id: str, paths: list[str] | None = None, include_unclear: bool = False
    ) -> dict[str, Any]:
        """Send the files of an unchanged reopen preview back to Review with the reason in their
        Why area; database only, nothing is written; undoable by run_id."""

        return service.invoke(
            "review.approval_divergence.reopen.execute",
            _present(confirmation_id=confirmation_id, paths=paths, include_unclear=include_unclear),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_approval_divergence_reopen_undo(run_id: str) -> dict[str, Any]:
        """Undo one reopen run for the files still waiting in Review with its proposal."""

        return service.invoke("review.approval_divergence.reopen.undo", {"run_id": run_id})

    # 0.8.63: approvals a failed Apply marked as used although it put the files back.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_rolled_back_approvals_preview(record_ids: list[int] | None = None) -> dict[str, Any]:
        """Read-only: the files whose approval a failed Apply marked as used although it put the
        file back (reads each file's SHA-256), the files left out with their reasons, the files
        no longer in the library, and a confirmation_id; record_ids keeps only those files."""

        return service.invoke(
            "review.rolled_back_approvals.preview", _present(record_ids=record_ids)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_rolled_back_approvals_execute(
        confirmation_id: str, record_ids: list[int] | None = None
    ) -> dict[str, Any]:
        """Give the files of an unchanged preview their approvals back, ready to write again in
        Review's Approved queue; database only, no file is written; undoable by run_id."""

        return service.invoke(
            "review.rolled_back_approvals.execute",
            _present(confirmation_id=confirmation_id, record_ids=record_ids),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_rolled_back_approvals_undo(run_id: str) -> dict[str, Any]:
        """Mark the approvals one give-back run gave back as used again, exactly as before."""

        return service.invoke("review.rolled_back_approvals.undo", {"run_id": run_id})

    # 0.8.65: put back everything a stopped Bulk Apply wrote.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_stopped_batch_undo_preview(
        operation_id: str, group_members: list[str] | None = None
    ) -> dict[str, Any]:
        """Preview a grouped Review row or a stopped Bulk Apply by batch_undo_operation_id.
        Return the files newest first, any refusals and the confirmation_id. To go on with a
        paused Undo of a group, pass its group_members."""

        return service.invoke(
            "review.stopped_batch_undo.preview",
            {"operation_id": operation_id, "group_members": group_members},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=True
        )
    )
    def review_stopped_batch_undo_execute(
        operation_id: str,
        confirmation_id: str,
        with_repairs: bool = False,
        group_members: list[str] | None = None,
    ) -> dict[str, Any]:
        """Undo the confirmed Review group or stopped batch newest first, optionally with repairs.
        Each file is checked again. Changed files are listed and left in place."""

        return service.invoke(
            "review.stopped_batch_undo.execute",
            {
                "operation_id": operation_id,
                "confirmation_id": confirmation_id,
                "with_repairs": with_repairs,
                "group_members": group_members,
            },
        )

    # 0.8.65 review: the covers approvals saved that a write applied and never embedded.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_saved_covers_preview() -> dict[str, Any]:
        """Read-only: the saved covers still owed, each with what it waits for, and a
        confirmation_id."""

        return service.invoke("review.saved_covers.preview", {})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def review_saved_covers_save(
        path: str, candidate_id: str, cover: dict[str, Any]
    ) -> dict[str, Any]:
        """Save the cover chosen with an approval whose picture arrived after it (only while
        that approval stands; for a proposal already applied, only the picture its approval
        recorded as pending). Nothing is written to the file here."""

        return service.invoke(
            "review.saved_covers.save",
            {"path": path, "candidate_id": candidate_id, "cover": cover},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_saved_covers_execute(confirmation_id: str) -> dict[str, Any]:
        """Write the owed covers the preview offered, each through the verified cover write."""

        return service.invoke("review.saved_covers.execute", {"confirmation_id": confirmation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_saved_covers_catch_up() -> dict[str, Any]:
        """Write the owed covers an Apply's confirmation listed and that were held or failed."""

        return service.invoke("review.saved_covers.catch_up", {})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_acoustid_contribution_preview(path: str) -> dict[str, Any]:
        """Preview the exact AcoustID fields from one manually approved track. Sends nothing."""
        return service.invoke("review.acoustid_contribution.preview", {"path": path})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_acoustid_contribution_execute(path: str, confirmation_id: str) -> dict[str, Any]:
        """Confirm the previewed contribution to AcoustID. The external send has no Undo."""
        return service.invoke(
            "review.acoustid_contribution.execute",
            {"path": path, "confirmation_id": confirmation_id},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_recognition_get(path: str) -> dict[str, Any]:
        """Read saved AudD recognition evidence for one indexed track."""
        return service.get_recognition_evidence(Path(path))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_get_why(candidate_id: str | None = None, path: str | None = None) -> dict[str, Any]:
        """Read why one proposal is as it is: the structured document Review shows (the verdict,
        two meters, the steps in order of precedence with the deciding rule, the sources and
        their verdicts, the rules that changed nothing, why Review is required). Name a
        ``candidate_id`` or a track ``path`` (its top candidate)."""
        return service.get_review_why(
            candidate_id=candidate_id, path=None if path is None else Path(path)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_release_corroboration_get(candidate_id: str) -> dict[str, Any]:
        """Read Wikidata release corroboration and source links for one Review proposal."""
        return service.get_review_release_corroboration(candidate_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_proposal_quality_audit() -> dict[str, Any]:
        """Audit aggregate Ready-proposal filename agreement without returning track data."""
        return service.audit_proposal_quality()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_proposal_quality_recheck() -> dict[str, Any]:
        """Deep Research filename-conflicting or original-album-risk Ready proposals."""
        return service.recheck_proposal_quality()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def review_approve(
        path: str,
        candidate_id: str,
        lock_filename: bool = False,
        lock_title: bool = False,
        lock_artist: bool = False,
        lock_album: bool = False,
        lock_date: bool = False,
        lock_genre: bool = False,
        lock_composer: bool = False,
        lock_producer: bool = False,
        lock_publisher: bool = False,
        lock_album_artist: bool = False,
        lock_track: bool = False,
        lock_disc: bool = False,
        keep_genres: list[str] | None = None,
        date_choice: str | None = None,
        precondition: str | None = None,
        cover: dict[str, Any] | None = None,
        keep_current_cover: bool = False,
        pending_cover_url: str | None = None,
    ) -> dict[str, Any]:
        """Approve tag values, or renew current immutable approval, without writing media.

        If a recording check is pending, a person must have listened to the current file
        first. This approval accepts that file and returns recording_accepted and a message.

        date_choice selects a date offered in Review.
        precondition (from review_queue_page) refuses it when the proposal changed since it
        was shown (review_changed); nothing is recorded then. cover saves the cover chosen
        with the approval (its picture kept in the reviewed-cover store, by sha256);
        keep_current_cover withdraws one an earlier approval saved; pending_cover_url names
        the chosen cover still being downloaded (review_saved_covers_save accepts that picture
        later, while this approval stands).
        """
        return service.approve(
            Path(path),
            candidate_id,
            lock_filename=lock_filename,
            lock_title=lock_title,
            lock_artist=lock_artist,
            lock_album=lock_album,
            lock_date=lock_date,
            lock_genre=lock_genre,
            lock_composer=lock_composer,
            lock_producer=lock_producer,
            lock_publisher=lock_publisher,
            lock_album_artist=lock_album_artist,
            lock_track=lock_track,
            lock_disc=lock_disc,
            keep_genres=keep_genres,
            date_choice=date_choice,
            precondition=precondition,
            cover=cover,
            keep_current_cover=keep_current_cover,
            pending_cover_url=pending_cover_url,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_approve_as_is(selections: list[dict[str, str]]) -> dict[str, Any]:
        """Confirm tracks as they are (each selection: path, candidate_id); nothing is written
        to the files. One track is confirmed whatever its proposal says; with several, each
        must still change nothing as Review shows it, and one that does is left out and named.
        """

        return service.invoke("review.approve_as_is", {"selections": selections})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_approvals_batch_preview(selections: list[ApprovalBatchTrack]) -> dict[str, Any]:
        """Preview exact selected approval values and return their confirmation ID."""
        return service.preview_review_approval_batch(ApprovalBatchPreview(selections=selections))

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_approvals_batch_record(
        selections: list[ApprovalBatchTrack], confirmation_id: str
    ) -> dict[str, Any]:
        """Record one exact confirmed set of approvals and return their durable IDs."""
        return service.record_review_approval_batch(
            ApprovalBatchRecord(selections=selections, confirmation_id=confirmation_id)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_letters_preview(
        songs: list[LetterPreviewRequest],
    ) -> dict[str, Any]:
        """Show proven repairs for up to 256 proposed songs in Review."""
        return service.invoke(
            "review.letters.preview",
            {"songs": [song.model_dump(mode="json") for song in songs]},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_letters_execute(
        confirmation_id: str, selected_rows: list[int] | None = None
    ) -> dict[str, Any]:
        """Confirm all rows or just the listed row numbers, counted from one. One Undo."""
        return service.invoke(
            "review.letters.execute",
            {"confirmation_id": confirmation_id, "selected_rows": selected_rows},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_approve_values(
        path: str,
        evidence_note: str,
        title: str | None = None,
        artist: str | None = None,
        album: str | None = None,
        album_artist: str | None = None,
        date: str | None = None,
        genre: str | None = None,
        composer: str | None = None,
        track_number: int | None = None,
        track_total: int | None = None,
        disc_number: int | None = None,
        disc_total: int | None = None,
        lock_filename: bool = False,
        lock_title: bool = False,
        lock_artist: bool = False,
        lock_album: bool = False,
        lock_date: bool = False,
        lock_genre: bool = False,
        lock_composer: bool = False,
        release_candidate_id: str | None = None,
        clear: list[str] | None = None,
        producer: str | None = None,
        publisher: str | None = None,
        bind_proposal: bool = False,
        lock_album_artist: bool = False,
        lock_track: bool = False,
        lock_disc: bool = False,
    ) -> dict[str, Any]:
        """Approve explicit values research never offered; evidence_note is required.

        If a recording check is pending, a person must have listened to the current file
        first. This approval accepts that file and returns recording_accepted and a message.

        clear names fields the approval clears: date, genre, track, disc.

        Omitted fields keep the current file values; date is YYYY, YYYY-MM or YYYY-MM-DD.
        release_candidate_id (a candidate of the same track and current run) keeps its MusicBrainz
        release context so artwork discovery can offer that release's covers. Records a manual
        approval only; Apply or Full Auto writes it after its own preview.
        """
        return service.approve_values(
            Path(path),
            evidence_note=evidence_note,
            title=title,
            artist=artist,
            album=album,
            album_artist=album_artist,
            date=date,
            genre=genre,
            composer=composer,
            producer=producer,
            publisher=publisher,
            track_number=track_number,
            track_total=track_total,
            disc_number=disc_number,
            disc_total=disc_total,
            lock_filename=lock_filename,
            lock_title=lock_title,
            lock_artist=lock_artist,
            lock_album=lock_album,
            lock_date=lock_date,
            lock_genre=lock_genre,
            lock_composer=lock_composer,
            lock_album_artist=lock_album_artist,
            lock_track=lock_track,
            lock_disc=lock_disc,
            release_candidate_id=release_candidate_id,
            bind_proposal=bind_proposal,
            clear=clear,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def review_approve_all() -> dict[str, Any]:
        """Approve current eligible proposals from recognized sources without writing media."""
        return service.approve_all()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def review_approve_all_preview() -> dict[str, Any]:
        """Preview the exact eligible set for Approve all."""
        return service.invoke("review.approve_all.preview", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_approve_all_confirmed(confirmation_id: str) -> dict[str, Any]:
        """Approve the unchanged proposals from the confirmed set in one transaction."""
        return service.invoke("review.approve_all.confirmed", {"confirmation_id": confirmation_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_recheck_original_albums() -> dict[str, Any]:
        """Deep Research every current Review track and reject collection-only album context."""
        return service.recheck_original_albums()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def review_reject(
        path: str, candidate_id: str, reason: str, precondition: str | None = None
    ) -> dict[str, Any]:
        """Keep one proposal unresolved without writing media.

        precondition (from review_queue_page) refuses it when the proposal changed since it
        was shown (review_changed).
        """
        return service.reject(Path(path), candidate_id, reason=reason, precondition=precondition)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def review_reject_batch(selections: list[dict[str, Any]], reason: str) -> dict[str, Any]:
        """Keep selected proposals as they are in one transaction; no media written.

        Each selection names path, candidate_id and an optional precondition. The whole batch
        is refused, with nothing recorded, when a row changed since it was shown.
        """
        return service.reject_batch(selections, reason=reason)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_queue_page(
        state: str | None = None,
        facets: list[str] | None = None,
        search: str | None = None,
        sort: str | None = None,
        descending: bool = False,
        cursor: str | None = None,
        limit: int = 50,
        include_counts: bool = False,
    ) -> dict[str, Any]:
        """Read one keyset page of the Review queue (at most 100 rows), as Review in a browser.

        state: decide (default), approved, applied, kept or all; facets: the filters rail's keys;
        cursor: the previous page's. Each row carries the precondition a decision may send.
        If recording_check_pending is true, a person must listen before individual approval.
        Read-only.
        """
        return service.review_queue_page(
            state=state,
            facets=facets,
            search=search,
            sort=sort,
            descending=descending,
            cursor=cursor,
            limit=limit,
            include_counts=include_counts,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, idempotent_hint=False, open_world_hint=True
        )
    )
    def settings_credentials_test(provider: CredentialProvider) -> CredentialTestResult:
        """Test a saved or built-in credential under its feature's network rule."""
        return service.test_stored_credential(provider)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, idempotent_hint=False, open_world_hint=True
        )
    )
    def settings_acoustid_link_start() -> dict[str, Any]:
        """Start an AcoustID account link and return the browser link, code and time left."""
        return service.start_acoustid_link()

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=False,
            open_world_hint=True,
        )
    )
    def settings_acoustid_link_poll(link_id: str) -> dict[str, Any]:
        """Check whether approval is complete and store the approved key on this host."""
        return service.poll_acoustid_link(link_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def settings_acoustid_link_cancel(link_id: str) -> dict[str, Any]:
        """Cancel the active AcoustID account link."""
        return service.cancel_acoustid_link(link_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def settings_get() -> dict[str, Any]:
        """Read validated operational settings; secret values are never returned."""
        return service.get_settings()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_refresh_preview(
        operation_ids: list[str], folder: str | None = None
    ) -> dict[str, Any]:
        """Count verified receipt changes and mapped requests, optionally inside a local folder."""
        return service.preview_media_server_refresh(operation_ids, folder=folder)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_refresh(
        operation_ids: list[str], folder: str | None = None
    ) -> dict[str, Any]:
        """Ask servers to refresh exact verified receipt changes, optionally inside a folder."""
        return service.refresh_media_servers(operation_ids, folder=folder)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_lidarr_check() -> dict[str, Any]:
        """Check whether Lidarr can retag files in the same mapped folders."""
        return service.check_lidarr_tag_settings()

    # 0.8.63: JRiver Media Center (automation/jriver_operations.py).
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_jriver_test() -> dict[str, Any]:
        """Test the JRiver connection: certificate, version, log-in and a suggested mapping."""
        return service.test_jriver()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_jriver_check() -> dict[str, Any]:
        """Compare JRiver's library with BeatNeat's, read-only (best as a run)."""
        return service.invoke("media_servers.jriver.check", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_waiting() -> dict[str, Any]:
        """List the media server changes waiting to be sent, and how many Navidrome hasn't
        read (contacts no server)."""
        return service.media_servers_waiting()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def media_servers_navidrome_scan() -> dict[str, Any]:
        """Scan now: one quick scan of everything in Navidrome, and the proof that it ran."""
        return service.invoke("media_servers.navidrome.scan", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_waiting_preview(
        follow_up_ids: list[str] | None = None, server: str | None = None
    ) -> dict[str, Any]:
        """Preview the waiting JRiver and Kodi changes exactly and get their confirmation
        (``server``: jriver or kodi; without it every program with waiting changes)."""
        return service.preview_media_servers_waiting(follow_up_ids=follow_up_ids, server=server)

    # 0.8.64: destructive, because a send can remove an old JRiver library entry (a removed
    # duplicate copy's, opt-in; never a file).
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_waiting_send(confirmation_id: str) -> dict[str, Any]:
        """Send a confirmed preview to JRiver and Kodi, entry by entry (best as a run). It can
        remove a removed duplicate copy's old JRiver library entry (opt-in; never a file)."""
        return service.invoke("media_servers.waiting.send", {"confirmation_id": confirmation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def media_servers_follow_up_undo(operation_id: str) -> dict[str, Any]:
        """Undo one sent JRiver follow-up, checking each entry before restoring it."""
        return service.undo_media_server_follow_up(operation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_history_copy() -> dict[str, Any]:
        """Copy JRiver's and Kodi's ratings and plays for the mapped folders now (best as a
        run)."""
        return service.invoke("media_servers.history_copy", {})

    # 0.8.64: JRiver playlist repair (automation/jriver_playlist_operations.py).
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_jriver_playlists_repair_preview(
        playlist_ids: list[int] | None = None, all_removals: bool = False
    ) -> dict[str, Any]:
        """Plan the JRiver playlist repair: each removed copy's place goes to the kept copy at
        the same position; Smartlists are listed, never touched (read-only). Only the removals
        since the last repair unless ``all_removals``."""
        arguments: dict[str, Any] = {"all_removals": all_removals}
        if playlist_ids is not None:
            arguments["playlist_ids"] = playlist_ids
        return service.invoke("media_servers.jriver.playlists.repair.preview", arguments)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_jriver_playlists_repair_execute(
        confirmation_id: str, playlist_ids: list[int] | None = None, all_removals: bool = False
    ) -> dict[str, Any]:
        """Repair the confirmed JRiver playlists, one by one (best as a run). Destructive: it
        rewrites JRiver playlists; Undo rebuilds each one exactly."""
        arguments: dict[str, Any] = {
            "confirmation_id": confirmation_id,
            "all_removals": all_removals,
        }
        if playlist_ids is not None:
            arguments["playlist_ids"] = playlist_ids
        return service.invoke("media_servers.jriver.playlists.repair.execute", arguments)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_jriver_playlists_repair_undo(operation_id: str) -> dict[str, Any]:
        """Rebuild each repaired JRiver playlist exactly from its journaled order (it clears
        and refills the playlist, as Plex's repair Undo rewrites its playlists)."""
        return service.undo_jriver_playlist_repair(operation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_jriver_playlists_journal(
        operation_id: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        """The JRiver playlist repairs and their playlists (read-only)."""
        return service.jriver_playlist_journal(operation_id=operation_id, limit=limit)

    # 0.8.63: Kodi (automation/kodi_operations.py).
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_kodi_test(device: str | None = None) -> dict[str, Any]:
        """Test one Kodi device: certificate, version, the web-server user and a mapping."""
        return service.test_kodi(device=device)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_kodi_check(device: str | None = None) -> dict[str, Any]:
        """Compare one Kodi device's library with BeatNeat's, read-only (best as a run)."""
        return service.invoke(
            "media_servers.kodi.check", {} if device is None else {"device": device}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_kodi_album_covers_check(device: str) -> dict[str, Any]:
        """List saved covers offline. Submit a run for folder progress and cancellation."""
        return service.invoke("media_servers.kodi.album_covers.check", {"device": device})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_kodi_album_covers_preview(
        device: str, path: str, replace_existing: Annotated[bool, Field(strict=True)] = False
    ) -> dict[str, Any]:
        """Preview one approved album picture, requesting replacement explicitly if needed."""
        return service.invoke(
            "media_servers.kodi.album_covers.preview",
            {"device": device, "path": path, "replace_existing": replace_existing},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_kodi_album_covers_execute(confirmation_id: str) -> dict[str, Any]:
        """Write one exact previewed album cover and keep a verified recovery copy."""
        return service.invoke(
            "media_servers.kodi.album_covers.execute", {"confirmation_id": confirmation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_kodi_album_covers_undo(operation_id: str) -> dict[str, Any]:
        """Restore the album folder picture from its verified receipt."""
        return service.invoke(
            "media_servers.kodi.album_covers.undo", {"operation_id": operation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_kodi_album_covers_group_preview(
        device: str, paths: list[str]
    ) -> dict[str, Any]:
        """Review new album pictures for distinct folders on one mapped device."""
        return service.invoke(
            "media_servers.kodi.album_covers.group.preview", {"device": device, "paths": paths}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_kodi_album_covers_group_execute(confirmation_id: str) -> dict[str, Any]:
        """Save exactly one reviewed selection of new album pictures."""
        return service.invoke(
            "media_servers.kodi.album_covers.group.execute", {"confirmation_id": confirmation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_kodi_album_covers_group_undo_preview(group_id: str) -> dict[str, Any]:
        """Review matching pictures and see why other members are skipped."""
        return service.invoke(
            "media_servers.kodi.album_covers.group.undo.preview", {"group_id": group_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_kodi_album_covers_group_undo_execute(confirmation_id: str) -> dict[str, Any]:
        """Move the confirmed matching pictures into verified recovery."""
        return service.invoke(
            "media_servers.kodi.album_covers.group.undo.execute",
            {"confirmation_id": confirmation_id},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_kodi_album_covers_scan_preview(
        device: str, operation_ids: list[str]
    ) -> dict[str, Any]:
        """Preview a scan of the folders with newly saved pictures using their exact receipts."""
        return service.invoke(
            "media_servers.kodi.album_covers.scan.preview",
            {"device": device, "operation_ids": operation_ids},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def media_servers_kodi_album_covers_scan(confirmation_id: str) -> dict[str, Any]:
        """Ask Kodi to scan the confirmed folders for new album pictures (best as a run)."""
        return service.invoke(
            "media_servers.kodi.album_covers.scan", {"confirmation_id": confirmation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def media_servers_kodi_playlists_repair_preview(device: str) -> dict[str, Any]:
        """Check one saved Kodi playlist folder and preview proved path replacements."""
        return service.preview_kodi_playlist_files(device)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_kodi_playlists_repair_execute(
        device: str, confirmation_id: str
    ) -> dict[str, Any]:
        """Apply the exact preview and retain the verified backups and Undo receipt."""
        return service.repair_kodi_playlist_files(device, confirmation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_kodi_clean_preview(
        device: str | None = None, every_song: bool = False
    ) -> dict[str, Any]:
        """Preview Kodi's Clean: the exact songs it would remove, or why it is refused."""
        return service.preview_kodi_clean(device=device, every_song=every_song)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def media_servers_kodi_clean(
        confirmation_id: str, deleted_folders: list[str] | None = None
    ) -> dict[str, Any]:
        """Run a previewed Kodi Clean after checking everything again (best as a run). When the
        preview has gone_folders, ask the person whether they were really deleted, and pass
        exactly these names as deleted_folders."""
        return service.invoke(
            "media_servers.kodi.clean",
            {"confirmation_id": confirmation_id, "deleted_folders": deleted_folders},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def media_servers_kodi_covers_preview(folder: str, device: str | None = None) -> dict[str, Any]:
        """Preview a refresh for replaced covers in Kodi. New pictures need a folder scan."""
        return service.preview_kodi_covers(folder, device=device)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def media_servers_kodi_covers_refresh(confirmation_id: str) -> dict[str, Any]:
        """Refresh replaced covers in Kodi (best as a run). New pictures need a folder scan."""
        return service.invoke(
            "media_servers.kodi.covers.refresh", {"confirmation_id": confirmation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def settings_update(changes: dict[str, Any]) -> dict[str, Any]:
        """Update validated credential-free operational settings.

        plex_sync_mode accepts manual, prepare (compare and wait for approval) or automatic.

        The AudD pilot choice, quote and limit require confirmation in desktop Settings.
        Only a person in desktop Settings can turn Last.fm covers on. Clients can turn them off.

        ``warnings`` names a recovery limit above the limit proposed from the recovery volume, or
        more than the volume could hold; it is saved all the same.
        """
        return service.update_settings(changes)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def settings_presets() -> dict[str, Any]:
        """The starting profiles settings start from, the chosen one and what differs from it.

        Each profile's values, and every saved setting whose value differs from the chosen
        profile's. Each write_safety list previews only protective changes. Send the desired
        setting and profile_value pairs to settings_update to keep them. Read-only.
        """
        return service.settings_presets_report()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def settings_profile_named_list(name: str | None = None) -> dict[str, Any]:
        """List saved profiles and their setting differences."""
        return service.list_named_settings_profiles(name)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def settings_profile_named_save(name: str) -> dict[str, Any]:
        """Save current portable preferences as a new profile."""
        return service.save_named_settings_profile(name)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def settings_profile_named_preview_load(name: str) -> dict[str, Any]:
        """Preview the preferences that would change on loading a saved profile."""
        return service.preview_named_settings_profile(name)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def settings_profile_named_load(name: str, confirmation_id: str) -> dict[str, Any]:
        """Apply the exact preview of a named profile."""
        return service.load_named_settings_profile(name, confirmation_id=confirmation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def settings_try_rules(
        record_ids: list[int], changes: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Compare saved and draft rules for 1 to 24 Library tracks using saved evidence."""
        return service.try_rules(record_ids, changes)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def settings_conflicts(changes: dict[str, Any] | None = None) -> dict[str, Any]:
        """The rules' precedence and every conflict the settings allow.

        Precedence conflicts (two rules that can disagree on one track, the winner and a real
        example), inert settings (switched off by another) and unresolvable ones (refused by
        settings_update); ``changes`` judges settings not yet saved. Read-only.
        """
        return service.rule_conflict_report(changes=changes)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def settings_recovery_limit(
        changes: dict[str, Any] | None = None, refresh: bool = False
    ) -> dict[str, Any]:
        """Measure the recovery folder and its volume and propose a recovery limit.

        The proposal is the folder's usage plus recovery_limit_proposal_share_percent of the
        volume's free space beyond the recovery_min_free_percent reserve, rounded down: never all
        the free space. Returns the measurement, the proposal and its explanation, the limits a
        capacity check enforces now (recovery_limit_sizing) and the warnings for the saved limits,
        or for ``changes`` (recovery-limit settings only) as if saved. ``refresh`` walks the folder
        again instead of reusing a walk up to ten minutes old.
        """
        return service.recovery_limit_report(changes=changes, refresh=refresh)

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
    )
    def artwork_artist_images_discover(
        path: str, include_wikimedia: bool = False
    ) -> dict[str, Any]:
        """Find images and licences for a scanned track's exact MusicBrainz album artist."""
        return service.invoke(
            "artwork.artist_images.discover", {"path": path, "include_wikimedia": include_wikimedia}
        )

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
    )
    def artwork_artist_images_thumbnail(
        path: str, selection_id: str, include_wikimedia: bool = False
    ) -> dict[str, Any]:
        """Read one bounded artist image preview from the exact gallery."""
        return service.invoke(
            "artwork.artist_images.thumbnail",
            {
                "path": path,
                "selection_id": selection_id,
                "include_wikimedia": include_wikimedia,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, open_world_hint=True
        )
    )
    def artwork_artist_images_preview(
        path: str,
        selection_id: str,
        destination: Literal["folder", "navidrome", "kodi", "plex"],
        include_wikimedia: bool = False,
        replace_existing: bool = False,
        personal_use_confirmed: bool = False,
    ) -> dict[str, Any]:
        """Review the exact image, licence and folder, Navidrome, Kodi or Plex target."""
        return service.invoke(
            "artwork.artist_images.preview",
            {
                "path": path,
                "selection_id": selection_id,
                "destination": destination,
                "include_wikimedia": include_wikimedia,
                "replace_existing": replace_existing,
                "personal_use_confirmed": personal_use_confirmed,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, open_world_hint=True
        )
    )
    def artwork_artist_images_execute(confirmation_id: str) -> dict[str, Any]:
        """Save one exact confirmed artist image with recovery evidence."""
        return service.invoke("artwork.artist_images.execute", {"confirmation_id": confirmation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, open_world_hint=True
        )
    )
    def artwork_artist_images_undo(operation_id: str) -> dict[str, Any]:
        """Restore the prior artist folder image or Plex poster from an exact receipt."""
        return service.invoke("artwork.artist_images.undo", {"operation_id": operation_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_nfo_audit(path: str, kind: Literal["artist", "album"]) -> dict[str, Any]:
        """Read the expected sidecar fields and destination without recording a preview."""
        return service.invoke("plex.nfo.audit", {"path": path, "kind": kind})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_nfo_preview(
        path: str, kind: Literal["artist", "album"], replace_existing: bool = False
    ) -> dict[str, Any]:
        """Preview a local artist or album sidecar, including the XML and existing file identity."""
        return service.invoke(
            "plex.nfo.preview",
            {"path": path, "kind": kind, "replace_existing": replace_existing},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_nfo_execute(confirmation_id: str) -> dict[str, Any]:
        """Publish the exact confirmed sidecar."""
        return service.invoke("plex.nfo.execute", {"confirmation_id": confirmation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_nfo_undo(operation_id: str) -> dict[str, Any]:
        """Undo the exact committed sidecar."""
        return service.invoke("plex.nfo.undo", {"operation_id": operation_id})

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
    )
    def plex_nfo_check(operation_id: str) -> dict[str, Any]:
        """Compare current Plex metadata with one committed music sidecar after refresh."""
        return service.invoke("plex.nfo.check", {"operation_id": operation_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_status() -> dict[str, Any]:
        """Test configured Plex access without changing its library-wide metadata policy."""
        return service.plex_status()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_list_libraries() -> dict[str, Any]:
        """Discover music libraries and Plex-host-local paths."""
        return service.list_plex_libraries()

    # 0.9.7: the automatic Plex follow-up, why each file still needs you, and Keep Plex's artist.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_followup_get(limit: int = 500) -> dict[str, Any]:
        """In prepare mode list paths awaiting review in Sync to Plex. In automatic mode
        report what still waits, each file that needs you with
        the reason and the steps that can work, and the Plex artists kept."""

        return service.plex_followup(limit=limit)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def plex_followup_keep_artist(paths: list[str]) -> dict[str, Any]:
        """Keep the artist Plex lists these files under (an artist difference BeatNeat leaves):
        the follow-up stops asking about them. No file and nothing in Plex changes; the undo
        is plex_followup_reopen."""

        return service.keep_plex_followup_artist([Path(path) for path in paths])

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def plex_followup_reopen(paths: list[str]) -> dict[str, Any]:
        """Undo Keep Plex's artist: the follow-up asks about these files again."""

        return service.reopen_plex_followup_artist([Path(path) for path in paths])

    # 0.8.64: Plex plays for the Genre explorer. Review T1011e: it writes the plays cache, and
    # ``again`` may drop cached plays, so it is not read-only.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_plays_read(again: bool = False) -> dict[str, Any]:
        """Read the Plex music library's plays now, in the background: every track's play
        count, the play history of every account in the Plex Home and the accounts (Plex is
        only read; only the plays cache is written). ``again``: Read all plays again (the
        whole history twice; stored plays Plex no longer lists are dropped only when both
        lists agree)."""

        return service.read_plex_plays(again=again)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_plays_status() -> dict[str, Any]:
        """The last read of Plex plays (when, how many tracks and plays, the accounts) and
        whether a read runs now."""

        return service.plex_plays_status()

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def plex_plays_pause() -> dict[str, Any]:
        """Pause the full Plex plays read after the current page."""
        return service.pause_plex_plays()

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_plays_continue() -> dict[str, Any]:
        """Start the paused full Plex plays read again from the first page."""
        return service.continue_plex_plays()

    # 0.8.64 (review T1011f): Cancel for Read all plays again; it changes no plays.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def plex_plays_cancel() -> dict[str, Any]:
        """Cancel the Read all plays again running in this program: it ends after the page
        it is reading, publishes nothing and keeps the plays already read."""

        return service.cancel_plex_plays()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_compare(paths: list[str]) -> dict[str, Any]:
        """Preflight the stored token/server, then compare exact MP3 and Plex metadata."""
        return service.compare_plex([Path(item) for item in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_misfiled_list(
        paths: list[str] | None = None,
        roots: list[str] | None = None,
        limit: int = 1_000,
    ) -> dict[str, Any]:
        """List verified real-artist tracks Plex still files under Various Artists.

        Scope: exact paths, 1-100 saved roots, or (neither) the whole library. The returned
        paths are plex_sync_preview input; nothing is written.
        """
        return service.list_plex_misfiled(
            None if paths is None else [Path(item) for item in paths],
            roots=None if roots is None else [Path(item) for item in roots],
            limit=limit,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_sync_preview(
        paths: list[str],
        scan_roots: list[str] | None = None,
        scan_required: bool = True,
        refresh_catalog: bool = False,
    ) -> dict[str, Any]:
        """Preview exact Plex requests. Set refresh_catalog to read the whole library again.

        ``scan_roots`` / ``scan_required`` run a batch writer's failed post-write sync again exactly
        (the arguments of its result's ``retry``).
        """
        arguments: dict[str, Any] = {"paths": paths, "scan_required": scan_required}
        if scan_roots is not None:
            arguments["scan_roots"] = scan_roots
        if refresh_catalog:
            arguments["refresh_catalog"] = True
        return service.invoke("plex.sync.preview", arguments)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_sync_execute(
        paths: list[str],
        confirmation_id: str,
        fields: list[str] | None = None,
        scan_roots: list[str] | None = None,
        scan_required: bool = True,
        leave_out: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        """Direct-update matched tracks; scan/retry unmatched tracks and report progress.

        ``fields`` limits the Plex fields changed, ``leave_out`` those of single files
        (``{path: [fields]}``). Use ``album_merge`` in ``leave_out`` to keep a split album apart
        while sending the other changes. Use the preview's ``scan_roots`` and ``scan_required``.
        """
        arguments: dict[str, Any] = {
            "paths": paths,
            "confirmation_id": confirmation_id,
            "scan_required": scan_required,
        }
        if fields is not None:
            arguments["fields"] = fields
        if leave_out is not None:
            arguments["leave_out"] = leave_out
        if scan_roots is not None:
            arguments["scan_roots"] = scan_roots
        return service.invoke("plex.sync.execute", arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_folder_sync_preview(roots: list[str]) -> dict[str, Any]:
        """Preview synchronization of every current track under available saved roots.
        ``not_compared`` names what it has no answer about, also the files of the folders that the
        last scan could not reach (``not_reached``)."""

        return service.preview_plex_folder_sync([Path(item) for item in roots])

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_folder_sync_execute(
        roots: list[str], confirmation_id: str, leave_out: dict[str, list[str]] | None = None
    ) -> dict[str, Any]:
        """Execute a confirmed root-deduplicated folder synchronization. ``leave_out`` names
        fields of single files that it doesn't change (``{path: [fields]}``). Include
        ``album_merge`` for a song to keep its split album apart."""

        arguments: dict[str, Any] = {"roots": roots, "confirmation_id": confirmation_id}
        if leave_out is not None:
            arguments["leave_out"] = leave_out
        return service.invoke("plex.folder_sync.execute", arguments)

    # 0.7.43: folder-level album art in mixed-album folders.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_folder_art_audit(
        paths: list[str] | None = None,
        roots: list[str] | None = None,
        excluded_roots: list[str] | None = None,
        classification: Literal["all", "mixed_album", "single_album", "eligible"] = "all",
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List folder images Plex/WMP show as album art; classify single vs mixed-album folders.

        Pass exact folders (or files) as ``paths``, recursive ``roots``, or neither for the
        whole library. Configured intake folders and their subfolders are the manual lane.
        Read-only.
        """

        return service.audit_folder_art(
            [Path(item) for item in paths] if paths else None,
            roots=[Path(item) for item in roots] if roots else None,
            excluded_roots=[Path(item) for item in excluded_roots or []],
            classification=classification,
            limit=limit,
            offset=offset,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_folder_art_quarantine_preview(
        folders: list[str], excluded_roots: list[str] | None = None
    ) -> dict[str, Any]:
        """Preview eligible mixed-album images outside intake folders and their subfolders."""

        return service.preview_folder_art_quarantine(
            [Path(item) for item in folders],
            excluded_roots=[Path(item) for item in excluded_roots or []],
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_folder_art_quarantine_execute(
        folders: list[str], confirmation_id: str, excluded_roots: list[str] | None = None
    ) -> dict[str, Any]:
        """Move an unchanged preview's folder images to managed recovery or the Recycle Bin."""

        return service.execute_folder_art_quarantine(
            [Path(item) for item in folders],
            confirmation_id=confirmation_id,
            excluded_roots=[Path(item) for item in excluded_roots or []],
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_folder_art_restore(operation_id: str) -> dict[str, Any]:
        """Undo a folder-art quarantine (batch or folder operation) from managed recovery."""

        return service.restore_folder_art(operation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_folder_art_repair_preview(folders: list[str]) -> dict[str, Any]:
        """Plan each Plex album's own poster for the tracks in these folders."""

        return service.preview_plex_folder_art_repair([Path(item) for item in folders])

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_folder_art_repair_execute(folders: list[str], confirmation_id: str) -> dict[str, Any]:
        """Upload embedded covers or refresh albums, then verify each poster by content."""

        return service.execute_plex_folder_art_repair(
            [Path(item) for item in folders], confirmation_id=confirmation_id
        )

    # 0.7.44: Plex artists that list the same album more than once.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_album_duplicates_audit(
        artists: list[str] | None = None,
        artist_rating_keys: list[str] | None = None,
        status: Literal["all", "consolidate", "keep_separate"] = "all",
        limit: int = 100,
        offset: int = 0,
        details: bool = True,
        max_tag_reads: int = 2_000,
        refresh: bool = False,
        report: bool = False,
    ) -> dict[str, Any]:
        """List Plex album containers that hold the same album, with cause and proposal.

        Read-only. Pages groups (``limit``/``offset``); ``report`` streams every group to a JSON
        Lines file under the app's data folder and returns its path and summary.
        """

        return service.audit_plex_album_duplicates(
            artists=artists,
            artist_rating_keys=artist_rating_keys,
            status=status,
            limit=limit,
            offset=offset,
            details=details,
            max_tag_reads=max_tag_reads,
            refresh=refresh,
            report=report,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_album_duplicates_consolidate_preview(
        group_ids: list[str], scope: Literal["group", "same_folder"] = "group"
    ) -> dict[str, Any]:
        """Preview merging selected duplicate-album groups; returns a confirmation ID. A mixed
        group (containers in several folders) is planned in same-folder parts under
        plex_album_consolidation_mixed_groups = same_folder_parts; scope = same_folder merges
        same-folder parts only."""

        return service.preview_plex_album_consolidation(group_ids, scope=scope)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_album_duplicates_consolidate_execute(
        group_ids: list[str],
        confirmation_id: str,
        scope: Literal["group", "same_folder"] = "group",
    ) -> dict[str, Any]:
        """Merge an unchanged preview's duplicate containers into their primaries (no Undo)."""

        return service.execute_plex_album_consolidation(
            group_ids, confirmation_id=confirmation_id, scope=scope
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_album_duplicates_journal(
        limit: int = 100, group_id: str | None = None
    ) -> dict[str, Any]:
        """List journaled duplicate-album merges, newest first."""

        return service.plex_album_merge_journal(limit=limit, group_id=group_id)

    # 0.7.62: Plex artist items against their tracks' tags.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_audit(
        classes: list[
            Literal[
                "ok",
                "title_differs",
                "unrelated",
                "mixed",
                "duplicate_items",
                "unknown_tracks",
                "empty",
            ]
        ]
        | None = None,
        query: str | None = None,
        rating_keys: list[str] | None = None,
        repairable_only: bool = False,
        limit: int = 100,
        offset: int = 0,
        report: bool = False,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Classify the Plex artist items against their tracks' tags, with the planned repair.

        Read-only. Default classes: title_differs, unrelated, mixed, duplicate_items. Pages items
        (``limit``/``offset``); ``report`` streams every selected item to a JSON Lines file.
        """

        return service.audit_plex_artists(
            classes=classes,
            query=query,
            rating_keys=rating_keys,
            repairable_only=repairable_only,
            limit=limit,
            offset=offset,
            report=report,
            refresh=refresh,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_repair_preview(rating_keys: list[str]) -> dict[str, Any]:
        """Preview repairing 1-256 Plex artist items; returns a confirmation ID."""

        return service.preview_plex_artist_repair(rating_keys)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_artists_repair_execute(rating_keys: list[str], confirmation_id: str) -> dict[str, Any]:
        """Repair an unchanged preview's artist items (title and lock, unmatch, re-file) and
        verify; the batch_id undoes it."""

        return service.execute_plex_artist_repair(rating_keys, confirmation_id=confirmation_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_sync_undo(operation_id: str) -> dict[str, Any]:
        """Restore unchanged Plex fields and locks from one sync in Activity."""
        return service.invoke("plex.sync.undo", {"operation_id": operation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_artists_repair_undo(operation_id: str) -> dict[str, Any]:
        """Undo one artist repair (operation_id) or a batch (batch_id): titles, locks, matches."""

        return service.undo_plex_artist_repair(operation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_journal(
        limit: int = 100, rating_key: str | None = None, batch_id: str | None = None
    ) -> dict[str, Any]:
        """List journaled Plex artist repairs and merges, newest first."""

        return service.plex_artist_repair_journal(
            limit=limit, rating_key=rating_key, batch_id=batch_id
        )

    # 0.7.97 part B: agent matches of same-named acts.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_agent_mismatch_audit(
        rating_keys: list[str] | None = None,
        names: list[str] | None = None,
        verdicts: list[str] | None = None,
        offset: int = 0,
        limit: int = 50,
        tag_reads: int = 8,
    ) -> dict[str, Any]:
        """Read-only: Plex artists whose agent match names another act of the same name than
        their files' MusicBrainz artist ids say ("The Other Ones" matched to another band)."""

        return service.invoke(
            "plex.artists.agent_mismatch.audit",
            _present(
                rating_keys=rating_keys,
                names=names,
                verdicts=verdicts,
                offset=offset,
                limit=limit,
                tag_reads=tag_reads,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_agent_mismatch_preview(
        rating_keys: list[str], guids: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Read-only: each mismatch's fix (match to the agent entry with the files' MusicBrainz
        id, else unmatch; guids picks a listed candidate); returns a confirmation_id."""

        return service.invoke(
            "plex.artists.agent_mismatch.preview", _present(rating_keys=rating_keys, guids=guids)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_artists_agent_mismatch_execute(
        rating_keys: list[str], confirmation_id: str, guids: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Apply an unchanged preview's agent-match fixes (journaled, read back, undoable)."""

        return service.invoke(
            "plex.artists.agent_mismatch.execute",
            _present(rating_keys=rating_keys, confirmation_id=confirmation_id, guids=guids),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_artists_agent_mismatch_undo(
        fix_ids: list[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Match each fixed artist to the agent guid it had again."""

        return service.invoke(
            "plex.artists.agent_mismatch.undo", _present(fix_ids=fix_ids, run_id=run_id)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_agent_mismatch_journal(
        run_id: str | None = None, limit: int = 200
    ) -> dict[str, Any]:
        """Read-only: the agent-match fix journal."""

        return service.invoke(
            "plex.artists.agent_mismatch.journal", _present(run_id=run_id, limit=limit)
        )

    # 0.7.98 part B: the files' contradicting MusicBrainz artist ids.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_agent_mismatch_file_ids_preview(
        paths: list[str],
        from_musicbrainz_ids: list[str],
        to_musicbrainz_id: str,
        include_paths: list[str] | None = None,
        fill_missing_ids: bool = False,
    ) -> dict[str, Any]:
        """Read-only: plan rewriting the MusicBrainz artist ids of files that name the wrong
        same-named act (each id of from_musicbrainz_ids becomes to_musicbrainz_id); returns a
        confirmation_id. A file whose own id names another act of the same name is skipped
        (distinct_act_same_name, identity_unknown) unless include_paths names it. fill_missing_ids
        (the same-name split of file_ids.split_offer) also fills a file's empty id fields that name
        the act."""

        return service.invoke(
            "plex.artists.agent_mismatch.file_ids.preview",
            _present(
                paths=paths,
                from_musicbrainz_ids=from_musicbrainz_ids,
                to_musicbrainz_id=to_musicbrainz_id,
                include_paths=include_paths,
                fill_missing_ids=fill_missing_ids,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_artists_agent_mismatch_file_ids_execute(
        paths: list[str],
        from_musicbrainz_ids: list[str],
        to_musicbrainz_id: str,
        confirmation_id: str,
        include_paths: list[str] | None = None,
        fill_missing_ids: bool = False,
    ) -> dict[str, Any]:
        """Write an unchanged file-id preview through the metadata transaction (journal,
        verified backup, Undo); the same include_paths (and fill_missing_ids) as the
        preview."""

        return service.invoke(
            "plex.artists.agent_mismatch.file_ids.execute",
            _present(
                paths=paths,
                from_musicbrainz_ids=from_musicbrainz_ids,
                to_musicbrainz_id=to_musicbrainz_id,
                confirmation_id=confirmation_id,
                include_paths=include_paths,
                fill_missing_ids=fill_missing_ids,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_artists_agent_mismatch_file_ids_undo(operation_id: str) -> dict[str, Any]:
        """Restore one file-id rewrite's files from their verified backups."""

        return service.invoke(
            "plex.artists.agent_mismatch.file_ids.undo", _present(operation_id=operation_id)
        )

    # 0.7.99: joint credits whose MusicBrainz ids name one member.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_joint_credit_ids_audit(
        paths: list[str] | None = None,
        statuses: list[str] | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Read-only: Library files whose album artist joins two or more acts with fewer
        MusicBrainz artist ids than acts (id_names_one_member; Plex files such an album under
        the one member), paged or for named paths."""

        return service.invoke(
            "library.joint_credit_ids.audit",
            _present(paths=paths, statuses=statuses, offset=offset, limit=limit),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_joint_credit_ids_preview(
        paths: list[str], member_ids: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Read-only: plan rewriting the files' MusicBrainz artist ids to the full joint
        credit's (all members in the credit's order; member_ids names missing members' ids);
        returns a confirmation_id."""

        return service.invoke(
            "library.joint_credit_ids.preview", _present(paths=paths, member_ids=member_ids)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_joint_credit_ids_execute(
        paths: list[str], confirmation_id: str, member_ids: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Write an unchanged joint-credit id preview through the metadata transaction
        (journal, verified backup, Undo)."""

        return service.invoke(
            "library.joint_credit_ids.execute",
            _present(paths=paths, confirmation_id=confirmation_id, member_ids=member_ids),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_joint_credit_ids_undo(operation_id: str) -> dict[str, Any]:
        """Restore one joint-credit id rewrite's files from their verified backups."""

        return service.invoke("library.joint_credit_ids.undo", _present(operation_id=operation_id))

    # 0.7.98 part B: audio files of formats BeatNeat does not read.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_unsupported_audio_list(
        statuses: list[str] | None = None,
        suffixes: list[str] | None = None,
        zero_length_only: bool = False,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: the audio files a library scan found that BeatNeat does not read
        (Shorten, WAV, DSD, disc images ...), their size, whether they are empty (lost audio)
        and what their bytes hold."""

        return service.invoke(
            "library.unsupported_audio.list",
            _present(
                statuses=statuses,
                suffixes=suffixes,
                zero_length_only=zero_length_only,
                limit=limit,
                offset=offset,
            ),
        )

    # 0.8.4 part C: library statistics snapshots.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_statistics_snapshots_list(
        since: str | None = None,
        until: str | None = None,
        metrics: list[str] | None = None,
        triggers: list[str] | None = None,
        limit: int = 500,
        offset: int = 0,
        newest_first: bool = False,
    ) -> dict[str, Any]:
        """Read-only: the library statistics snapshots in a time range (oldest first), each with
        its counts, size, playing time, changes since the snapshot before it and the metric
        groups `metrics` selects (`["all"]` for every metric)."""

        return service.invoke(
            "library.statistics.snapshots.list",
            _present(
                since=since,
                until=until,
                metrics=metrics,
                triggers=triggers,
                limit=limit,
                offset=offset,
                newest_first=newest_first,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_statistics_snapshots_get(
        snapshot_id: int | None = None,
        latest: bool | None = None,
        metrics: list[str] | None = None,
    ) -> dict[str, Any]:
        """Read-only: one library statistics snapshot (by id, or the latest) with every
        metric, or only the metric groups `metrics` names."""

        return service.invoke(
            "library.statistics.snapshots.get",
            _present(snapshot_id=snapshot_id, latest=latest, metrics=metrics),
        )

    # Writes one statistics row of the database (never a media file).
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_statistics_snapshots_take(metrics: list[str] | None = None) -> dict[str, Any]:
        """Take a library statistics snapshot now (writes one statistics row; refused while
        this server cannot write), then apply the retention."""

        return service.invoke("library.statistics.snapshots.take", _present(metrics=metrics))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_statistics_trend(days: int = 7, metrics: list[str] | None = None) -> dict[str, Any]:
        """Read-only: the latest library statistics snapshot compared with the one taken `days`
        before it: each count's change and the changes applied in between."""

        return service.invoke("library.statistics.trend", _present(days=days, metrics=metrics))

    # Genres over time (unreleased): one read-only tool per analytics.genres.* figure.
    from .genre_history_http import add_genre_history_tools

    add_genre_history_tools(server, service, _present)

    # 0.8.64: Check for new playlists and Playlists to catch up.
    from .playlist_check_http import add_playlist_check_tools

    add_playlist_check_tools(server, service, _present)

    # 0.9.11: the Playlists page.
    from .playlist_arrange_http import add_playlist_arrange_tools

    add_playlist_arrange_tools(server, service, _present)
    from .playlist_add_operations import add_tools as add_playlist_songs_tools
    from .playlist_export_operations import add_playlist_export_tools

    add_playlist_songs_tools(server, service, _present)

    add_playlist_export_tools(server, service, _present)
    from .playlist_nightly_operations import add_playlist_nightly_tools

    add_playlist_nightly_tools(server, service, _present)
    from .inbox_operations import add_inbox_tools

    add_inbox_tools(server, service)

    # 0.9.13: a music folder that moved.
    from .moved_folder_operations import add_moved_folder_tools

    add_moved_folder_tools(server, service, _present)

    # 0.8.6: the Analytics figures.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def analytics_metrics(
        tab: str | None = None,
        metrics: list[str] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Read-only: the figures the Analytics workspace shows for one `tab` (default
        `overview`) or the named `metrics`, scoped by `filters` (`folders`, `genres`,
        `year_from`, `year_to`, `year_by` set to `release` by default, `original` or `added`),
        each with its rows, units and drill-downs."""

        return service.invoke(
            "analytics.metrics", _present(tab=tab, metrics=metrics, filters=filters)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def analytics_catalog(filter_options: bool = False) -> dict[str, Any]:
        """Read-only: Analytics tabs with group IDs, metrics, figures left out and why, and with
        `filter_options` the roots, folders, genres and years the filters can choose."""

        return service.invoke("analytics.catalog", {"filter_options": filter_options})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def analytics_tracks(
        facet: dict[str, str] | None = None,
        filters: dict[str, Any] | None = None,
        limit: int = 100,
        offset: int = 0,
        facets: list[dict[str, str]] | None = None,
        level: str | None = None,
    ) -> dict[str, Any]:
        """Read-only: the tracks one Analytics bar stands for (a row's `drill.facet` and the
        `filters` including the same `year_by`), as the desktop opens them in Library.
        `facets` (several rows'
        `drill.facet`) lists the tracks of any of those bars, as a chart's multi-selection, and
        `level` (a row's `drill.level`) adds how many albums or artists the tracks are."""

        return service.invoke(
            "analytics.tracks",
            _present(
                facet=facet,
                facets=facets,
                level=level,
                filters=filters,
                limit=limit,
                offset=offset,
            ),
        )

    # Writes only the manifest file (a report outside the Library): read-only for the data.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_manifest_export(
        roots: list[str] | None = None,
        output_path: str | None = None,
        reuse_from: str | None = None,
        scope: str | None = None,
        decoded_md5: str | None = None,
    ) -> dict[str, Any]:
        """Write the Library's copy-integrity manifest (each file's size, SHA-256 and, for
        lossless files, decoded-audio MD5) as JSON Lines; only the manifest file is written."""

        return service.invoke(
            "library.manifest.export",
            _present(
                roots=roots,
                output_path=output_path,
                reuse_from=reuse_from,
                scope=scope,
                decoded_md5=decoded_md5,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_manifest_verify(
        manifest_path: str, against_root: str | None = None, depth: str = "full"
    ) -> dict[str, Any]:
        """Read-only: check every entry of a manifest against the Library or a backup copy
        (missing, zero_length, size or hash mismatches)."""

        return service.invoke(
            "library.manifest.verify",
            _present(manifest_path=manifest_path, against_root=against_root, depth=depth),
        )

    # 0.8.37 part QX: the library integrity audits. The check writes only its manifest and
    # report in the app's data folder (read-only for the Library).
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def library_manifest_check(
        trigger: str = "manual", scheduled_for: str | None = None, status_only: bool = False
    ) -> dict[str, Any]:
        """Check the Library against the previous manifest check: emptied files, audio files
        gone or changed without a recorded move, removal or write. status_only returns the
        schedule and the latest check. Long: submit as an operation run."""

        return service.invoke(
            "library.manifest.check",
            _present(trigger=trigger, scheduled_for=scheduled_for, status_only=status_only or None),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_intake_run(folder: str | None = None) -> dict[str, Any]:
        """Check the Inbox under each folder's current permission. Return the operation run."""
        return service.invoke("library.intake.run", _present(folder=folder))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_intake_list(limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List stored inbox comparison results."""
        return service.invoke("library.intake.list", _present(limit=limit, offset=offset))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_backup_compare_audit(
        paths: list[str] | None = None,
        mirror_roots: list[str] | None = None,
        report_id: str | None = None,
        classes: list[str] | None = None,
        kinds: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        fresh: bool = False,
        manifest_check: bool = False,
    ) -> dict[str, Any]:
        """Read-only: compare the Library with its backup copies; each missing, changed or
        emptied audio file is unexpected, removed by the app, a poorer duplicate or gone before
        the first scan. What could not be read is not_compared: nothing is known about it.
        Restorable findings name restore_operation_id for
        library.recovery.restore.preview. Long: submit as an operation run."""

        return service.invoke(
            "library.backup_compare.audit",
            _present(
                paths=paths,
                mirror_roots=mirror_roots,
                report_id=report_id,
                classes=classes,
                kinds=kinds,
                limit=limit,
                offset=offset,
                fresh=fresh or None,
                manifest_check=manifest_check or None,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_genres_loss_audit(
        paths: list[str] | None = None,
        kinds: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        read_backups: bool = True,
    ) -> dict[str, Any]:
        """Read-only: the files an older FLAC, Ogg, MP4, WMA or APE write took genres from, with
        the genres lost; the genre repair proposes restoring them (reason lost)."""

        return service.invoke(
            "library.genres.loss_audit",
            _present(
                paths=paths,
                kinds=kinds,
                limit=limit,
                offset=offset,
                read_backups=None if read_backups else False,
            ),
        )

    # 0.7.63: duplicate Plex artist items merged into one.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_merge_preview(rating_keys: list[str]) -> dict[str, Any]:
        """Preview merging the duplicate Plex items of 1-256 named items' artists; returns a
        confirmation ID (the primary, the duplicates, or why not). Each group reports
        canonical_source: without an artist-name spelling, the only agent-matched item's title is
        the canonical one (agent_matched_item; plex_artist_merge_agent_match_canonical). Two or more
        agent-matched spellings follow plex_artist_merge_multi_match_spelling (musicbrainz, default:
        musicbrainz_name; most_tracks; review); a group left for review reports spelling_review."""

        return service.preview_plex_artist_merge(rating_keys)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_artists_merge_execute(rating_keys: list[str], confirmation_id: str) -> dict[str, Any]:
        """Merge an unchanged preview's duplicate artist items into their primaries and verify;
        not undoable by the tool (the journal keeps the merged items)."""

        return service.execute_plex_artist_merge(rating_keys, confirmation_id=confirmation_id)

    # 0.7.85: Plex's Various Artists items merged into one.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_artists_various_consolidate_preview() -> dict[str, Any]:
        """Preview merging every Plex Various Artists item (titled Various Artists in any
        language, or matched to MusicBrainz's Various Artists) into one primary titled Various
        Artists; returns a confirmation ID, the primary, the items that merge and the refused
        ones (matched to another artist)."""

        return service.preview_plex_various_artists()

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_artists_various_consolidate_execute(confirmation_id: str) -> dict[str, Any]:
        """Merge an unchanged preview's Various Artists items into the primary, verify and set
        the title Various Artists; not undoable by the tool (the journal keeps the merged
        items)."""

        return service.execute_plex_various_artists(confirmation_id=confirmation_id)

    # 0.7.46: one exact spelling per artist identity.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_artist_names_audit(
        classes: list[Literal["auto", "featured", "review", "needs_decision", "keep_separate"]]
        | None = None,
        query: str | None = None,
        identity_ids: list[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        report: bool = False,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """List artist identities: canonical spelling and source, variants by class, Plex items.

        Read-only. Pages identities (``limit``/``offset``); ``report`` streams every identity to
        a JSON Lines file under the app's data folder. The ``sources.out_of_reach_count`` songs
        are in no other number: the last scan could not reach them.
        """

        return service.audit_artist_names(
            classes=classes,
            query=query,
            identity_ids=identity_ids,
            limit=limit,
            offset=offset,
            report=report,
            refresh=refresh,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_artist_names_overrides_list() -> dict[str, Any]:
        """List the user's canonical artist spellings (overrides)."""

        return service.artist_name_overrides()

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_artist_names_overrides_set(
        canonical: str, identity_id: str | None = None, note: str | None = None
    ) -> dict[str, Any]:
        """Choose one identity's canonical spelling (journaled; no media is written)."""

        return service.set_artist_name_override(canonical, identity_id=identity_id, note=note)

    # 0.7.47: library_play, library_play_{stop,pause,resume,status} and plex_track_links (the
    # same tools as the playback-only server, automation/playback_server.py).
    # 0.7.54: credits earlier writes dropped or collapsed.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_credits_audit(
        paths: list[str] | None = None,
        statuses: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
    ) -> dict[str, Any]:
        """Read-only: written files whose credits evidence proves changed (dropped roles,
        collapsed producers, composer/label values, '/'-joined text frames)."""

        return service.audit_credits(
            paths=None if paths is None else [Path(path) for path in paths],
            statuses=statuses,
            limit=limit,
            offset=offset,
            report=report,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_credits_repair_preview(paths: list[str]) -> dict[str, Any]:
        """Plan 1-256 files' lost credits; returns the confirmation_id execute needs."""

        return service.preview_credits_repair(paths=[Path(path) for path in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_credits_repair_execute(paths: list[str], confirmation_id: str) -> dict[str, Any]:
        """Write an unchanged preview's credits back (verified, journaled, Undo)."""

        return service.execute_credits_repair(
            confirmation_id=confirmation_id, paths=[Path(path) for path in paths]
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_credits_repair_undo(operation_id: str) -> dict[str, Any]:
        """Restore one credits repair's files from their verified backups."""

        return service.undo_credits_repair(operation_id)

    # 0.7.95 (ruling cl): written albums' stale compilation frames.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_stale_frames_audit(
        paths: list[str] | None = None,
        statuses: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: files whose album the tool wrote that still carry an original date,
        compilation flag or Various Artists album-artist sort disagreeing with the album."""

        return service.audit_stale_frames(
            paths=None if paths is None else [Path(path) for path in paths],
            statuses=statuses,
            limit=limit,
            offset=offset,
        )

    # 0.7.96: track totals larger than the album.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_track_totals_audit(
        paths: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: files whose track total or number exceeds their album's track count, the
        numbers to write and the tranche decisions that write them."""

        return service.audit_track_totals(
            paths=None if paths is None else [Path(path) for path in paths],
            limit=limit,
            offset=offset,
        )

    # 0.7.97 part A: ruling (dh), repeated titles inside one album or show.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_title_repeats_audit(
        paths: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: albums and shows whose song titles repeat (title_repeat_suffix), the
        numbered titles of their later copies and the tranche rows that write them."""

        return service.audit_title_repeats(
            paths=None if paths is None else [Path(path) for path in paths],
            limit=limit,
            offset=offset,
        )

    # 0.7.96 part B: the batch rewrite of stale (cl) frames.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_stale_frames_rewrite_preview(
        paths: list[str] | None = None, limit: int = 200, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: bind written albums' stale files (paths or the audit's page) and their
        current values for the album-frames rewrite; tranche_rows for a large run."""

        arguments: dict[str, Any] = {"limit": limit, "offset": offset}
        if paths is not None:
            arguments["paths"] = paths
        return service.invoke("library.stale_frames.rewrite.preview", arguments)

    @server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
    def library_stale_frames_rewrite_execute(
        confirmation_id: str,
        paths: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        synchronize_plex: bool = True,
    ) -> dict[str, Any]:
        """Rewrite the previewed files so only their stale album frames change (each through
        review.apply with its backup kept for Undo), then refresh Plex and list the splits
        that remain."""

        arguments: dict[str, Any] = {
            "confirmation_id": confirmation_id,
            "limit": limit,
            "offset": offset,
            "synchronize_plex": synchronize_plex,
        }
        if paths is not None:
            arguments["paths"] = paths
        return service.invoke("library.stale_frames.rewrite.execute", arguments)

    @server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
    def library_stale_frames_rewrite_undo(operation_ids: list[str]) -> dict[str, Any]:
        """Undo stale-frames rewrites in bulk (review.undo of each operation)."""

        return service.invoke("library.stale_frames.rewrite.undo", {"operation_ids": operation_ids})

    # 0.7.96 part B: non-music content (rulings cn-cu).
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_content_classes_audit(
        paths: list[str] | None = None,
        folders: list[str] | None = None,
        classes: list[str] | None = None,
        include_music: bool = False,
        limit: int = 200,
        offset: int = 0,
        signal_limit: int = 50,
        transcribe: bool = False,
    ) -> dict[str, Any]:
        """Read-only: classify files as music or non-music content (clips, sound bites, radio
        bits, commercials, promos, TV themes, test signals, sound effects, personal recordings,
        spoken word) with reasons, source and title; personal recordings without names."""

        return service.audit_content_classes(
            paths=None if paths is None else [Path(path) for path in paths],
            folders=None if folders is None else [Path(path) for path in folders],
            classes=classes,
            include_music=include_music,
            limit=limit,
            offset=offset,
            signal_limit=signal_limit,
            transcribe=transcribe,
        )

    # 0.7.97 part B: the optional speech add-on on this computer.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_content_speech_status() -> dict[str, Any]:
        """Read-only: whether the optional speech add-on (faster-whisper, the pyproject extra
        speech: `uv sync --frozen --extra speech`) is installed on this computer, whether its
        model is cached, the machine-local speech settings, and the next step."""

        return service.content_speech_status()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_content_classes_groupings(
        paths: list[str] | None = None,
        rows: list[dict[str, Any]] | None = None,
        source_years: dict[str, int] | None = None,
        lookup_source_years: bool = False,
        signal_limit: int = 50,
    ) -> dict[str, Any]:
        """Read-only: the values rows (values, clear, hold_reason) the content rules give non-music
        content, for review or a tranche."""

        return service.content_class_groupings(
            paths=None if paths is None else [Path(path) for path in paths],
            rows=rows,
            source_years=source_years,
            lookup_source_years=lookup_source_years,
            signal_limit=signal_limit,
        )

    # 0.7.57: comment frames earlier writes copied from the ID3v1 trailer.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_comment_frames_audit(
        paths: list[str] | None = None,
        statuses: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
    ) -> dict[str, Any]:
        """Read-only: written files holding a 'COMM:ID3v1 Comment:eng' frame, and whether a
        tool write copied it from the ID3v1 trailer (copied, already_present, unproven)."""

        return service.audit_comment_frames(
            paths=None if paths is None else [Path(path) for path in paths],
            statuses=statuses,
            limit=limit,
            offset=offset,
            report=report,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_comment_frames_repair_preview(paths: list[str]) -> dict[str, Any]:
        """Plan removing 1-256 files' copied comment frames; returns the confirmation_id."""

        return service.preview_comment_frames_repair(paths=[Path(path) for path in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_comment_frames_repair_execute(
        paths: list[str], confirmation_id: str
    ) -> dict[str, Any]:
        """Remove an unchanged preview's copied frames (verified, journaled, Undo)."""

        return service.execute_comment_frames_repair(
            confirmation_id=confirmation_id, paths=[Path(path) for path in paths]
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_comment_frames_repair_undo(operation_id: str) -> dict[str, Any]:
        """Restore one comment-frame repair's files from their verified backups."""

        return service.undo_comment_frames_repair(operation_id)

    # 0.7.61: duplicate copies of one recording.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_audit(
        paths: list[str] | None = None,
        statuses: list[Literal["copies", "kept_by_album_scope", "keep_separate", "unproven"]]
        | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
        patterns: Literal["compare", "saved", "checkpoint"] | None = None,
        pattern: str | None = None,
        search: str = "",
        subsets: list[Literal["lossless", "many_copies", "skipped", "plex", "removable", "kept"]]
        | None = None,
        skipped_groups: list[str] | None = None,
        from_checkpoint: Literal["auto", "continue", "start_over"] = "auto",
        max_groups: int | None = None,
        control: Literal["pause", "stop", "cancel"] | None = None,
    ) -> dict[str, Any]:
        """Read-only: groups of files proven copies of one recording (identical audio, the same
        stored fingerprint or the same reviewed MusicBrainz recording), the copy the rule keeps and
        why, other versions kept separate, look-alikes without proof. Whole albums are kept together
        (setting Retain full albums: duplicate_copies_keep_whole_albums): each copy's album_unit,
        the group's album_units and kept_paths, and kept_because / removed_because in words.
        In saved comparisons, search title and artist words or apply the requested subsets.
        For the skipped subset, pass the group IDs skipped in the current review session.
        Filtered saved results add matching_groups to each summary.patterns entry alongside
        whole groups and removable_groups. matching_skipped counts skipped groups within
        the selected pattern and filters before paging.
        A compare pauses at a group boundary after max_groups more groups or when asked, and
        continues later (from_checkpoint: auto, continue or start_over); patterns checkpoint
        reads the paused comparison, and control pause (stop is a deprecated alias) or cancel
        pauses the running one or discards the paused one's progress; the answer's outcome says
        what it did (requested, cancelled, already_cancelling, already_completed or
        already_finished) and message says it in words."""

        return service.audit_duplicate_copies(
            paths=None if paths is None else [Path(path) for path in paths],
            statuses=statuses,
            limit=limit,
            offset=offset,
            report=report,
            patterns=patterns,
            pattern=pattern,
            search=search,
            subsets=subsets or (),
            skipped_groups=skipped_groups or (),
            from_checkpoint=from_checkpoint,
            max_groups=max_groups,
            control=control,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_duplicates_plex_facts_refresh(comparison_id: str) -> dict[str, Any]:
        """Queue a Plex read for the saved comparison and publish the completed local facts."""
        return service.invoke(
            "library.duplicates.plex_facts.refresh", {"comparison_id": comparison_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_waveforms(paths: list[str]) -> dict[str, Any]:
        """Read the peak levels of the first 30 seconds of each named Library copy."""

        return service.duplicate_waveforms(paths=[Path(path) for path in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_exclusions_list(limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """List saved Not duplicates pairs with their paths and matching basis."""

        return service.duplicate_exclusions(limit=limit, offset=offset)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_duplicates_exclusions_remember(
        paths: list[str], kept_paths: list[str] | None = None
    ) -> dict[str, Any]:
        """Keep selected copies (default all) apart in one group of 2 to 30 Library files."""

        return service.remember_duplicate_exclusion(
            paths=[Path(path) for path in paths],
            kept_paths=None if kept_paths is None else [Path(path) for path in kept_paths],
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_duplicates_exclusions_forget(exclusion_id: str) -> dict[str, Any]:
        """Forget a saved Not duplicates decision. Changes no files."""

        return service.forget_duplicate_exclusion(exclusion_id=exclusion_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_remove_preview(
        paths: list[str],
        group_ids: list[str] | None = None,
        synchronize_plex: bool = True,
        keep: dict[str, str] | None = None,
        allow_other_albums: bool = False,
        remove_own_copies: list[str] | None = None,
        kept_paths: list[str] | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
    ) -> dict[str, Any]:
        """Plan removing the other copies of 1-256 groups of the named files; returns the
        confirmation_id. A losing whole album is removed all-or-nothing (its other groups are taken
        in, or the album is refused album_split_selection). A compilation album is not carried
        (carry_held_compilation; carries_held_compilation_count). keep maps a group_id the preview
        lists to the copy kept instead of a ranked one: it replaces the kept copy of its own
        format class only, so the other class's kept copy stays kept (kept_by "you"; a
        whole-album group is refused keep_choice_whole_album). remove_own_copies names the copies
        made in the Sound workshop (own_copy_of) that go too; the others stay. Confirmed scope
        includes exact companion lyrics and images for recovery, and local playlist edits. If the
        preview requires a playlist choice, repeat it with use_recovery or leave_playlists."""

        return service.preview_duplicate_copies_removal(
            paths=[Path(path) for path in paths],
            group_ids=group_ids,
            synchronize_plex=synchronize_plex,
            keep=None if not keep else {key: Path(value) for key, value in keep.items()},
            allow_other_albums=allow_other_albums,
            remove_own_copies=[Path(path) for path in remove_own_copies or ()],
            kept_paths=[Path(path) for path in kept_paths or ()],
            playlist_removal_choice=playlist_removal_choice,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_duplicates_remove_execute(
        paths: list[str],
        confirmation_id: str,
        group_ids: list[str] | None = None,
        synchronize_plex: bool = True,
        keep: dict[str, str] | None = None,
        allow_other_albums: bool = False,
        remove_own_copies: list[str] | None = None,
        kept_paths: list[str] | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Carry reviewed metadata to the kept copies, then move the other copies to the Recycle Bin
        or verified managed recovery (never deleted) and synchronize Plex. A compilation album's
        carry is held back (carries_held_compilation_count). Returns companion_completed and
        companion_failed by exact path. Repeat the preview's playlist_removal_choice if used."""

        return service.execute_duplicate_copies_removal(
            paths=[Path(path) for path in paths],
            confirmation_id=confirmation_id,
            playlist_exception_confirmation_id=playlist_exception_confirmation_id,
            group_ids=group_ids,
            synchronize_plex=synchronize_plex,
            keep=None if not keep else {key: Path(value) for key, value in keep.items()},
            allow_other_albums=allow_other_albums,
            remove_own_copies=[Path(path) for path in remove_own_copies or ()],
            kept_paths=[Path(path) for path in kept_paths or ()],
            playlist_removal_choice=playlist_removal_choice,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_duplicates_restore(run_id: str, undo_metadata_carry: bool = True) -> dict[str, Any]:
        """Restore one duplicates removal run's managed-recovery copies; undo its carries. For a
        re-audit run, the copies it copied from backup copies go to the recovery folder
        (backup_restores_undone)."""

        return service.restore_duplicate_copies(run_id, undo_metadata_carry=undo_metadata_carry)

    # 0.7.98 part A: removed copies' user data restored from a Plex database backup.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_user_data_audit(
        backup_path: str,
        fallback_backup_paths: list[str] | None = None,
        account_id: int = 1,
        run_ids: list[str] | None = None,
        statuses: list[
            Literal[
                "restorable",
                "nothing_lost",
                "shared_identity",
                "already_restored",
                "not_in_backup",
                "no_retained_copy",
                "target_not_in_plex",
            ]
        ]
        | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: the ratings, plays, tags and rating frames past duplicate removals lost,
        from a Plex database backup (a copy of com.plexapp.plugins.library.db-YYYY-MM-DD, read
        immutable; a bare file name is a backup in plex_database_folder), per removed copy with
        the retained copy and what it would receive."""

        return service.invoke(
            "library.duplicates.user_data.audit",
            _present(
                backup_path=backup_path,
                fallback_backup_paths=fallback_backup_paths,
                account_id=account_id,
                run_ids=run_ids,
                statuses=statuses,
                limit=limit,
                offset=offset,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_user_data_restore_preview(
        backup_path: str,
        fallback_backup_paths: list[str] | None = None,
        account_id: int = 1,
        run_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Bind every retained copy's restore of lost user data into a confirmation_id; each
        retained copy is listed (read-only)."""

        return service.invoke(
            "library.duplicates.user_data.restore.preview",
            _present(
                backup_path=backup_path,
                fallback_backup_paths=fallback_backup_paths,
                account_id=account_id,
                run_ids=run_ids,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_duplicates_user_data_restore_execute(
        backup_path: str,
        confirmation_id: str,
        fallback_backup_paths: list[str] | None = None,
        account_id: int = 1,
        run_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Restore the lost ratings, plays, collections, labels and rating frames to the retained
        copies (journaled); the result's operation_id undoes the run."""

        return service.invoke(
            "library.duplicates.user_data.restore.execute",
            _present(
                backup_path=backup_path,
                confirmation_id=confirmation_id,
                fallback_backup_paths=fallback_backup_paths,
                account_id=account_id,
                run_ids=run_ids,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_duplicates_user_data_restore_undo(operation_id: str) -> dict[str, Any]:
        """Undo one user-data restore run (its operation_id)."""

        return service.invoke(
            "library.duplicates.user_data.restore.undo", {"operation_id": operation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_user_data_journal(
        run_id: str | None = None,
        states: list[Literal["STARTED", "CARRIED", "PARTIAL", "FAILED", "UNDONE", "UNDO_FAILED"]]
        | None = None,
        limit: int = 200,
        duplicates_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Read-only: the user-data carries of duplicate removals and restores (duplicates_run_id, a
        removal's run_id or a planned run's batch_run_id, lists the carries of every removal run it
        names)."""

        return service.invoke(
            "library.duplicates.user_data.journal",
            _present(
                run_id=run_id, states=states, limit=limit, duplicates_run_id=duplicates_run_id
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_reaudit_preview(
        run_ids: list[str] | None = None,
        group_keys: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        require_analysis: bool = True,
        approved: bool = False,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
    ) -> dict[str, Any]:
        """Read-only: rank each past duplicate-removal group again with today's quality model and
        proof (the copy kept then against the copies removed for it, which wait in managed
        recovery). Follow kept tracks through later renames and removals with matching identities.
        Historical whole albums that reach one current album are judged together.
        Lists swap, restore_keep_both, album_swap and
        different_recording groups with the copies kept and recycled and their quality.
        The result includes verdict counts and a confirmation_id. With approved true, preview the
        approved swap proposals, restricted to group_keys when supplied. A removed copy gone from
        managed recovery is read from its proven backup copy in the mirror folders (restore
        source backup_copy, restore_notes "Restores from the backup copy in <mirror folder>.").
        One there but not proven is a backup original judged in its stead (proof original,
        restore_notes "From your backup in <mirror folder>, with its older tags; tags researched
        after restore."), or backup_original_mismatch when it doesn't look like the removed
        file; under exact_only it is backup_copy_unproven. Includes exact local
        playlist edits. If a playlist choice is required, preview again with that choice."""

        return service.invoke(
            "library.duplicates.reaudit.preview",
            _present(
                run_ids=run_ids,
                group_keys=group_keys,
                limit=limit,
                offset=offset,
                require_analysis=require_analysis,
                approved=approved,
                playlist_removal_choice=playlist_removal_choice,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_duplicates_reaudit_execute(
        confirmation_id: str,
        run_ids: list[str] | None = None,
        group_keys: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        require_analysis: bool = True,
        synchronize_plex: bool = True,
        approved: bool = False,
        confirm_review: bool = False,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Restore the removed copies that now win (verified, never overwriting a file) and remove
        the copies kept then in their favour through the duplicates removal (proofs, Retain full
        albums, carries, managed recovery, Plex) under one run id; repair a restored copy's
        repairable finding. With approved true or in the default approval mode, it carries out
        only unchanged approved swaps. Use the same arguments as the preview.
        Repeat the same playlist_removal_choice if used. library.duplicates.restore with the
        run_id undoes the removals and restores the playlist bytes."""

        return service.invoke(
            "library.duplicates.reaudit.execute",
            _present(
                confirmation_id=confirmation_id,
                confirm_review=confirm_review,
                run_ids=run_ids,
                group_keys=group_keys,
                limit=limit,
                offset=offset,
                require_analysis=require_analysis,
                synchronize_plex=synchronize_plex,
                approved=approved,
                playlist_removal_choice=playlist_removal_choice,
                playlist_exception_confirmation_id=playlist_exception_confirmation_id,
            ),
        )

    # 0.8.36 part DQ: the reviewed list of the re-audit's swap proposals.
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_duplicates_reaudit_propose(
        run_ids: list[str] | None = None,
        require_analysis: bool = True,
        measure_prints: bool = True,
    ) -> dict[str, Any]:
        """Re-audit every past duplicate removal (or those of run_ids) and record each actionable
        swap as a proposal for review in the database. Follow kept tracks through later renames
        and removals with matching identities. Historical whole albums that reach one current
        album are judged together. Unchanged proposals keep their decision. Proposals that no
        longer qualify become stale during a full re-audit."""

        return service.invoke(
            "library.duplicates.reaudit.propose",
            _present(
                run_ids=run_ids,
                require_analysis=require_analysis,
                measure_prints=measure_prints,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_reaudit_proposals(
        states: list[str] | None = None,
        verdicts: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        pattern: str | None = None,
    ) -> dict[str, Any]:
        """Read-only: the duplicate swap proposals (states proposed, approved, rejected, applied,
        failed, stale) with the copies kept and recycled, their quality, the planned repairs, the
        reason and the decision. Pass a pattern to filter by the deciding ranking reason."""

        return service.invoke(
            "library.duplicates.reaudit.proposals",
            _present(states=states, verdicts=verdicts, limit=limit, offset=offset, pattern=pattern),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_duplicates_reaudit_decide(
        keys: list[str], decision: str, note: str | None = None
    ) -> dict[str, Any]:
        """Approve, reject or reopen duplicate swap proposals (decision approve, reject or
        reopen; database only, no file changes)."""

        return service.invoke(
            "library.duplicates.reaudit.decide",
            _present(keys=keys, decision=decision, note=note),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_albums_audit(
        run_ids: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
    ) -> dict[str, Any]:
        """Read-only: the whole albums past duplicates removals broke, with each removed copy's
        operation_id (duplicates.restore) and the copy it was removed for (loose or in a whole
        album). status: broken (a real break), whole_again, or removed_whole (removed whole for a
        kept whole album, intended, not counted as broken). Each position is judged by its latest
        removal; superseded earlier removals are flagged, not counted."""

        return service.audit_duplicate_album_breaks(
            run_ids=run_ids, limit=limit, offset=offset, report=report
        )

    # 0.7.82 part B: the built-in Plex check.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_check(
        paths: list[str],
        rating_keys: dict[str, str] | None = None,
        verify_artwork: bool | None = None,
    ) -> dict[str, Any]:
        """Read-only: find 1-100,000 written files in Plex by exact path (current or former
        paths; the new rating key a rename gave, rekeyed against rating_keys; multi-part items
        part by part), compare tags, album container and poster: synchronized, different
        (different_fields), not_in_plex, misfiled (a Various Artists original by decision is
        correct under Various Artists) or album_split. resync_paths feed plex_check_resync_preview,
        not_in_plex_folders plex_check_folder."""

        return service.invoke(
            "plex.check",
            _present(paths=paths, rating_keys=rating_keys, verify_artwork=verify_artwork),
        )

    # 0.7.96 part B: Plex regrouping after tag writes.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_regroup_preview(paths: list[str]) -> dict[str, Any]:
        """Read-only: plan the regroup of written tracks Plex keeps in album containers that
        disagree with their tags (an album without a container is bound for a targeted scan)."""

        return service.invoke("plex.regroup.preview", {"paths": paths})

    @server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
    def plex_regroup_execute(paths: list[str], confirmation_id: str) -> dict[str, Any]:
        """Merge each ready album's containers into its target container; journaled and
        verified by plex.check (media files are never written)."""

        return service.invoke(
            "plex.regroup.execute", {"paths": paths, "confirmation_id": confirmation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_post_scan_sweep_preview(
        after_rating_key: str | None = None, limit: int = 20_000
    ) -> dict[str, Any]:
        """Read-only: the tracks Plex created since the last sweep (a new or re-added track gets a
        new rating key), their plex.check, and the misfiled / va_split / album_split ones the sweep
        repairs."""

        arguments: dict[str, Any] = {"limit": limit}
        if after_rating_key is not None:
            arguments["after_rating_key"] = after_rating_key
        return service.invoke("plex.post_scan_sweep.preview", arguments)

    @server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
    def plex_post_scan_sweep_execute(
        confirmation_id: str, after_rating_key: str | None = None, limit: int = 20_000
    ) -> dict[str, Any]:
        """Run the post-scan sweep: under plex_post_scan_sweep = automatic (and plex_sync_mode
        automatic) re-sync and regroup what the preview named, else report; the watermark moves to
        the newest track checked."""

        arguments: dict[str, Any] = {"confirmation_id": confirmation_id, "limit": limit}
        if after_rating_key is not None:
            arguments["after_rating_key"] = after_rating_key
        return service.invoke("plex.post_scan_sweep.execute", arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_regroup_journal(run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        """Read-only: the Plex regroup journal (containers before each merge, state)."""

        arguments: dict[str, Any] = {"limit": limit}
        if run_id is not None:
            arguments["run_id"] = run_id
        return service.invoke("plex.regroup.journal", arguments)

    @server.tool(annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False))
    def plex_regroup_undo(
        regroup_id: str | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Undo a regroup or a run of them: the merged containers' tracks go back to containers
        named as before (new rating keys)."""

        arguments: dict[str, Any] = {}
        if regroup_id is not None:
            arguments["regroup_id"] = regroup_id
        if run_id is not None:
            arguments["run_id"] = run_id
        return service.invoke("plex.regroup.undo", arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_check_resync_preview(
        paths: list[str],
        statuses: list[Literal["different", "misfiled", "va_split", "album_split", "not_in_plex"]]
        | None = None,
        fields: list[Literal["title", "artist", "album_artist", "album", "date", "artwork"]]
        | None = None,
        rating_keys: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Check the files and bind the paced re-sync (plex.sync in batches of whole folders,
        plex_check_resync_batch_size, pause plex_check_resync_pause_seconds) of the chosen
        statuses; returns resync_paths and the confirmation_id (read-only)."""

        return service.invoke(
            "plex.check.resync.preview",
            _present(paths=paths, statuses=statuses, fields=fields, rating_keys=rating_keys),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_check_resync_execute(
        paths: list[str],
        confirmation_id: str,
        fields: list[Literal["title", "artist", "album_artist", "album", "date", "artwork"]]
        | None = None,
    ) -> dict[str, Any]:
        """Re-synchronize the confirmed resync_paths through plex.sync in paced batches, then
        check them again (plex_check_resync_verify). Media files are never written."""

        return service.invoke(
            "plex.check.resync.execute",
            _present(paths=paths, confirmation_id=confirmation_id, fields=fields),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_check_folder(folders: list[str]) -> dict[str, Any]:
        """Read-only diagnosis of 1-16 folders whose tracks Plex does not list: local files,
        names, attributes, .plexignore, library folders, Plex's items in and around the folder,
        items holding its files as parts or under old names; then suggestions (a targeted scan
        of the exact folder, a forced refresh, the scanner log, a rename round trip)."""

        return service.invoke("plex.check.folder", {"folders": folders})

    # 0.7.89: Various Artists albums Plex split under their track artists.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_various_artists_splits_audit(
        limit: int = 200,
        offset: int = 0,
        album_limit: int = 200,
        folders: list[str] | None = None,
        refresh: bool = True,
        compilation_reads: int = 5_000,
        report: bool = False,
    ) -> dict[str, Any]:
        """Read-only: every Plex track once against the Library's tags. A file tagged as a
        Various Artists album's track (album artist Various Artists in any language, or empty
        with the compilation flag set) that Plex files under another artist is a split; listed
        by folder album and album title with counts."""

        return service.invoke(
            "plex.various_artists_splits.audit",
            _present(
                limit=limit,
                offset=offset,
                album_limit=album_limit,
                folders=folders,
                refresh=refresh,
                compilation_reads=compilation_reads,
                report=report,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_various_artists_splits_repair_preview(
        folders: list[str] | None = None,
        limit: int | None = None,
        refresh: bool = False,
        compilation_reads: int = 5_000,
    ) -> dict[str, Any]:
        """Select the Various Artists splits to repair (all, folders, or a pilot of whole
        folder albums up to limit tracks) and bind their paths into a confirmation_id."""

        return service.invoke(
            "plex.various_artists_splits.repair.preview",
            _present(
                folders=folders, limit=limit, refresh=refresh, compilation_reads=compilation_reads
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=True
        )
    )
    def plex_various_artists_splits_repair_execute(
        paths: list[str], confirmation_id: str
    ) -> dict[str, Any]:
        """Re-synchronize the confirmed splits through plex.sync batch by batch of whole
        folders (album artist Various Artists, the folder's containers merged), journaled per
        track and checked again. Media files are never written; Plex merges are not undone."""

        return service.invoke(
            "plex.various_artists_splits.repair.execute",
            {"paths": paths, "confirmation_id": confirmation_id},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_various_artists_splits_journal(
        run_id: str | None = None,
        states: list[Literal["STARTED", "REPAIRED", "UNVERIFIED", "FAILED"]] | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Read-only: the Various Artists split repair runs and their tracks."""

        return service.invoke(
            "plex.various_artists_splits.journal",
            _present(run_id=run_id, states=states, limit=limit),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_repeats_audit(playlist_key: str | None = None) -> dict[str, Any]:
        """List static music playlists or audit one for repeated track occurrences."""
        return service.invoke("plex.playlists.repeats.audit", _present(playlist_key=playlist_key))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_repeats_preview(playlist_key: str) -> dict[str, Any]:
        """Preview exact kept and proposed removed entries and their original positions."""
        return service.invoke("plex.playlists.repeats.preview", _present(playlist_key=playlist_key))

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_repeats_prepare(playlist_key: str, plan_id: str) -> dict[str, Any]:
        """Issue a short-lived confirmation for an exact, verified repeat removal preview."""
        return service.invoke(
            "plex.playlists.repeats.prepare", _present(playlist_key=playlist_key, plan_id=plan_id)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_repeats_execute(playlist_key: str, confirmation_id: str) -> dict[str, Any]:
        """Remove the confirmed repeated Plex entries by their exact playlist item IDs."""
        return service.invoke(
            "plex.playlists.repeats.execute",
            _present(playlist_key=playlist_key, confirmation_id=confirmation_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_repeats_undo(change_id: str) -> dict[str, Any]:
        """Re-add the removed Plex repeats at their original positions from a receipt."""
        return service.invoke("plex.playlists.repeats.undo", _present(change_id=change_id))

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_repeats_verify_preview(playlist_key: str) -> dict[str, Any]:
        """Preview the scratch playlist creation, exact re-add test and scratch deletion."""
        return service.invoke(
            "plex.playlists.repeats.verify.preview", _present(playlist_key=playlist_key)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_repeats_verify_execute(
        playlist_key: str, confirmation_id: str
    ) -> dict[str, Any]:
        """Test exact repeat restoration on a confirmed scratch playlist and delete it."""
        return service.invoke(
            "plex.playlists.repeats.verify.execute",
            _present(playlist_key=playlist_key, confirmation_id=confirmation_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def plex_playlists_repeats_history() -> dict[str, Any]:
        """Read recent repeat verification and restoration receipts for this Plex server."""
        return service.invoke("plex.playlists.repeats.history", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_recipes_list(
        limit: int = 100, include_targets: bool = False, recipe_id: str | None = None
    ) -> dict[str, Any]:
        """List saved playlist recipes and recent change receipts, or one recipe's receipts."""
        return service.invoke(
            "plex.playlists.recipes.list",
            _present(limit=limit, include_targets=include_targets, recipe_id=recipe_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_recipes_save(
        recipe: PlaylistRecipeInput, recipe_id: str | None = None
    ) -> dict[str, Any]:
        """Save a playlist recipe for Plex or a mapped Navidrome M3U file."""
        return service.invoke(
            "plex.playlists.recipes.save",
            _present(recipe=recipe.model_dump(mode="json"), recipe_id=recipe_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_recipes_delete_preview(recipe_id: str) -> dict[str, Any]:
        """Preview removing a saved recipe from this app."""
        return service.invoke(
            "plex.playlists.recipes.delete.preview", _present(recipe_id=recipe_id)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_recipes_delete(recipe_id: str, confirmation_id: str) -> dict[str, Any]:
        """Remove the confirmed saved recipe and keep the playlist and change receipts."""
        return service.invoke(
            "plex.playlists.recipes.delete",
            _present(recipe_id=recipe_id, confirmation_id=confirmation_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_m3u_preview(
        path: str | None = None,
        name: str | None = None,
        allow_missing: bool = False,
        preview_id: str | None = None,
        skipped_only: bool = False,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Preview a new Plex playlist from an M3U file, or read another page by preview ID."""
        return service.invoke(
            "plex.playlists.m3u.preview",
            _present(
                path=path,
                name=name,
                allow_missing=allow_missing,
                preview_id=preview_id,
                skipped_only=skipped_only,
                offset=offset,
                limit=limit,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_m3u_execute(confirmation_id: str) -> dict[str, Any]:
        """Create the confirmed new Plex playlist from an M3U file."""
        return service.invoke(
            "plex.playlists.m3u.execute", _present(confirmation_id=confirmation_id)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_m3u_undo(
        change_id: str,
        mode: Literal["undo", "preview_keep", "keep"] = "undo",
        confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Undo an M3U import. For unfinished lists, preview_keep then keep with confirmation_id."""
        return service.invoke(
            "plex.playlists.m3u.undo",
            _present(change_id=change_id, mode=mode, confirmation_id=confirmation_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_recipes_preview(
        recipe_id: str | None = None, recipe: PlaylistRecipeInput | None = None
    ) -> dict[str, Any]:
        """Preview a saved recipe, or unsaved rules or edits (no confirmation; nothing saved)."""
        return service.invoke(
            "plex.playlists.recipes.preview",
            _present(
                recipe_id=recipe_id,
                recipe=None if recipe is None else recipe.model_dump(mode="json"),
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_recipes_execute(recipe_id: str, confirmation_id: str) -> dict[str, Any]:
        """Create or refresh a playlist after confirmation of its current preview."""
        return service.invoke(
            "plex.playlists.recipes.execute",
            _present(recipe_id=recipe_id, confirmation_id=confirmation_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_recipes_undo(
        change_id: str,
        mode: Literal["undo", "preview_keep", "keep"] = "undo",
        confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Undo a recipe. For unfinished Plex lists, preview_keep then keep with confirmation_id."""
        return service.invoke(
            "plex.playlists.recipes.undo",
            _present(change_id=change_id, mode=mode, confirmation_id=confirmation_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_tags_read() -> dict[str, Any]:
        """Read current BPM, key and mood tags into the inventory."""
        return service.invoke("plex.playlists.tags.read", _present())

    # 0.7.89: playlist entries that still point to removed duplicate copies.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_duplicate_removals_audit(
        playlist_keys: list[str] | None = None, limit: int = 500, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: static Plex playlist entries that still point to removed duplicate
        copies, each with the retained copy duplicate_copies_playlist_target chooses and the
        action (replace, remove_stale, target_not_in_plex, no_retained_copy)."""

        return service.invoke(
            "plex.playlists.duplicate_removals.audit",
            _present(playlist_keys=playlist_keys, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_duplicate_removals_repair_preview(
        playlist_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        """Bind every planned playlist change into a confirmation_id; each change is listed
        (read-only)."""

        return service.invoke(
            "plex.playlists.duplicate_removals.repair.preview",
            _present(playlist_keys=playlist_keys),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_duplicate_removals_repair_execute(
        confirmation_id: str, playlist_keys: list[str] | None = None
    ) -> dict[str, Any]:
        """Point each stale playlist entry at its retained copy (the position kept, never a
        second copy), journaled; the result's operation_id undoes the run."""

        return service.invoke(
            "plex.playlists.duplicate_removals.repair.execute",
            _present(confirmation_id=confirmation_id, playlist_keys=playlist_keys),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_playlists_duplicate_removals_repair_undo(operation_id: str) -> dict[str, Any]:
        """Undo one playlist repair run (its operation_id): remove the added entries and put
        the stale items back at their places when Plex still has them."""

        return service.invoke(
            "plex.playlists.duplicate_removals.repair.undo", {"operation_id": operation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_duplicate_removals_journal(
        run_id: str | None = None,
        states: list[Literal["STARTED", "EDITED", "FAILED", "UNDONE", "UNDO_FAILED"]] | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Read-only: the playlist repair runs and their edits."""

        return service.invoke(
            "plex.playlists.duplicate_removals.journal",
            _present(run_id=run_id, states=states, limit=limit),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_misfiled_audit(
        artists: list[str] | None = None,
        added_since: str | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
    ) -> dict[str, Any]:
        """Read-only: files Plex lists under an artist their tags do not name, for named
        artists, the artists Plex added since a time (unrelated agent matches listed) or the
        whole library; paths feed plex_check_resync_preview."""

        return service.invoke(
            "plex.misfiled.audit",
            _present(
                artists=artists,
                added_since=added_since,
                limit=limit,
                offset=offset,
                report=report,
            ),
        )

    # 0.7.82 part B: tool-planned batches.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_duplicates_remove_batches_preview(
        paths: list[str] | None = None,
        synchronize_plex: bool = True,
        kept_paths: list[str] | None = None,
        retry_refused: bool = False,
        oversized_components: Literal["split_by_album", "refuse"] | None = None,
        split_groups: Literal["refuse", "plan_parts"] | None = None,
        pattern: str | None = None,
        pilot: bool = True,
        comparison_id: str | None = None,
    ) -> dict[str, Any]:
        """Plan the album-aware removal of selected files in batches that never split an
        album (the albums' other tracks are taken in); each batch previewed; standing refusals
        skipped. A component larger than one batch is split along its whole albums
        (oversized_components; a group spanning batches is refused and held, or planned in parts:
        split_groups); oversized_summary and attention report it with counts. Returns batches and
        the plan's confirmation_id (read-only)."""

        return service.invoke(
            "library.duplicates.remove.batches.preview",
            _present(
                kept_paths=kept_paths,
                paths=paths,
                pattern=pattern,
                pilot=pilot,
                comparison_id=comparison_id,
                synchronize_plex=synchronize_plex,
                retry_refused=retry_refused,
                oversized_components=oversized_components,
                split_groups=split_groups,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_duplicates_remove_batches_execute(
        batches: list[dict[str, Any]],
        confirmation_id: str,
        synchronize_plex: bool = True,
        kept_paths: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run a confirmed duplicates plan (its batches as returned) batch by batch; a batch
        that changed since the preview is skipped; batch_run_id restores the whole run."""

        return service.invoke(
            "library.duplicates.remove.batches.execute",
            _present(
                kept_paths=kept_paths,
                batches=batches,
                confirmation_id=confirmation_id,
                synchronize_plex=synchronize_plex,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_full_auto_batches_preview(
        paths: list[str],
        naming_template: str | None = None,
        path_update_mode: Literal["standardized", "keep_current"] | None = None,
        artwork_choices: dict[str, dict[str, Any]] | None = None,
        retry_refused: bool = False,
    ) -> dict[str, Any]:
        """Plan Full Auto for selected files in batches of full_auto_batch_size that never
        split an album or one recording's copies. Review companion_moves and cue_sheet_holds."""

        return service.invoke(
            "library.full_auto.batches.preview",
            _present(
                paths=paths,
                naming_template=naming_template,
                path_update_mode=path_update_mode,
                artwork_choices=artwork_choices,
                retry_refused=retry_refused,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_full_auto_batches_execute(
        batches: list[dict[str, Any]],
        confirmation_id: str,
        naming_template: str | None = None,
        path_update_mode: Literal["standardized", "keep_current"] | None = None,
        artwork_choices: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run a confirmed Full Auto plan batch by batch (the same naming override and
        artwork_choices). Changed batches are skipped. Use written_paths for plex_check.
        Get a new preview for songs with companion_review."""

        return service.invoke(
            "library.full_auto.batches.execute",
            _present(
                batches=batches,
                confirmation_id=confirmation_id,
                naming_template=naming_template,
                path_update_mode=path_update_mode,
                artwork_choices=artwork_choices,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_recovery_restore_preview(
        run_ids: list[str] | None = None,
        operation_ids: list[str] | None = None,
        undo_metadata_carry: bool = True,
        synchronize_plex: bool | None = None,
        retry_refused: bool = False,
    ) -> dict[str, Any]:
        """Plan the bulk restore of managed-recovery removals by run (duplicates runs, planned
        batch_run_ids, Library Delete runs) or by operation id (whole albums with
        recovery_restore_whole_albums); read-only."""

        return service.invoke(
            "library.recovery.restore.preview",
            _present(
                run_ids=run_ids,
                operation_ids=operation_ids,
                undo_metadata_carry=undo_metadata_carry,
                synchronize_plex=synchronize_plex,
                retry_refused=retry_refused,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_recovery_restore_execute(
        confirmation_id: str,
        run_ids: list[str] | None = None,
        operation_ids: list[str] | None = None,
        undo_metadata_carry: bool = True,
        synchronize_plex: bool | None = None,
        retry_refused: bool = False,
    ) -> dict[str, Any]:
        """Restore a confirmed plan's removals in batches (verified, never overwriting), undo
        their carries when all their copies are back, then re-synchronize Plex in paced
        batches."""

        return service.invoke(
            "library.recovery.restore.execute",
            _present(
                confirmation_id=confirmation_id,
                run_ids=run_ids,
                operation_ids=operation_ids,
                undo_metadata_carry=undo_metadata_carry,
                synchronize_plex=synchronize_plex,
                retry_refused=retry_refused,
            ),
        )

    # 0.9.10: the Undo of a restore.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_recovery_restore_undo_preview(
        restore_run_id: str | None = None, synchronize_plex: bool | None = None
    ) -> dict[str, Any]:
        """Plan the Undo of one restore (restore_run_id from its result; the newest without it):
        the songs that go back to the recovery folder, the ones that stay and why, the playlist
        changes and what the kept copies get back; read-only."""

        return service.invoke(
            "library.recovery.restore.undo.preview",
            _present(restore_run_id=restore_run_id, synchronize_plex=synchronize_plex),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_recovery_restore_undo_execute(
        restore_run_id: str,
        confirmation_id: str,
        playlist_exception_confirmation_id: str | None = None,
        synchronize_plex: bool | None = None,
    ) -> dict[str, Any]:
        """Undo a confirmed restore: the restored songs go back to the recovery folder, and
        playlists, ratings and Plex return to what they were before it."""

        return service.invoke(
            "library.recovery.restore.undo.execute",
            _present(
                restore_run_id=restore_run_id,
                confirmation_id=confirmation_id,
                playlist_exception_confirmation_id=playlist_exception_confirmation_id,
                synchronize_plex=synchronize_plex,
            ),
        )

    add_playback_tools(server, service, controls=True)

    # 0.7.45: Plex playlist entries follow a moved file to its successor.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_undo(
        operation_id: str, with_repairs: bool = False, navidrome_write_now: StrictBool = False
    ) -> dict[str, Any]:
        """Undo one committed change. Set ``with_repairs`` to undo preceding repairs too.
        Only set ``navidrome_write_now`` if the user accepts losing plays for this Undo."""
        return service.undo_review_apply(
            operation_id, with_repairs=with_repairs, navidrome_write_now=navidrome_write_now
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def review_apply_bulk_preview(
        selections: list[dict[str, str]],
        navidrome_write_now: StrictBool = False,
        use_history: StrictBool = False,
    ) -> dict[str, Any]:
        """Plan a Bulk Apply of two or more approved selections (``path`` and
        ``candidate_id`` each), with the confirmation id, exact companion moves and path holds.
        A changed file must match its approved recording. Preview needs no writing role.
        BeatNeat may keep a matching measurement when it holds the writing role.

        To leave out navidrome_unread_moves, preview the smaller selection again.
        Only preview navidrome_write_now if the person accepts losing those songs' plays."""
        arguments: dict[str, Any] = {"selections": selections}
        if navidrome_write_now:
            arguments["navidrome_write_now"] = True
        if use_history:
            arguments["use_history"] = True
        return service.invoke("review.apply.bulk_preview", arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_album_inspect(path: str) -> dict[str, Any]:
        """Show the folder's album proposals and reasons to review tracks individually.

        If a proposal has recording_check_pending set, a person must listen before
        individual approval.
        """
        return service.invoke("review.album.inspect", {"path": path})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_album_approve(path: str, review_id: str) -> dict[str, Any]:
        """Record the agreeing decisions in one database transaction."""
        return service.invoke("review.album.approve", {"path": path, "review_id": review_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def review_album_apply_preview(
        path: str, review_id: str, navidrome_write_now: StrictBool = False
    ) -> dict[str, Any]:
        """Preview exact approved album changes and backup space.
        A changed file must match its approved recording. Preview needs no writing role.
        BeatNeat may keep a matching measurement when it holds the writing role.

        navidrome_write_now risks losing the plays of songs whose moves are still unread."""
        return service.invoke(
            "review.album.apply.preview",
            {"path": path, "review_id": review_id, "navidrome_write_now": navidrome_write_now},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_album_apply_execute(
        path: str,
        review_id: str,
        confirmation_id: str,
        source_removal_confirmation_id: str | None = None,
        playlist_exception_confirmation_id: str | None = None,
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Apply the exact album plan and keep the backups for one Undo.

        navidrome_write_now requires a fresh preview confirming the loss of plays."""
        return service.invoke(
            "review.album.apply.execute",
            {
                "path": path,
                "review_id": review_id,
                "confirmation_id": confirmation_id,
                "source_removal_confirmation_id": source_removal_confirmation_id,
                "playlist_exception_confirmation_id": playlist_exception_confirmation_id,
                "navidrome_write_now": navidrome_write_now,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_apply_bulk_execute(
        selections: list[dict[str, str]],
        confirmation_id: str,
        source_removal_confirmation_id: str | None = None,
        playlist_exception_confirmation_id: str | None = None,
        saved_cover_decisions: list[str] | None = None,
        withdraw_saved_cover_decisions: list[str] | None = None,
        navidrome_unread: Literal["leave", "move"] = "leave",
        navidrome_write_now: StrictBool = False,
        use_history: StrictBool = False,
    ) -> dict[str, Any]:
        """Execute the previewed plan and preserve completed writes when safe.

        saved_cover_decisions: the preview's saved_covers decision_id values; only those covers
        are written after the tags. withdraw_saved_cover_decisions: the preview's saved covers
        Keep this cover withdrew; they are never written. navidrome_unread: move also moves the
        files when Navidrome hasn't read their new tags, and their plays can be lost.
        navidrome_write_now separately accepts losing plays on earlier unread moves and
        requires a fresh preview with that choice."""
        arguments: dict[str, Any] = {"selections": selections, "confirmation_id": confirmation_id}
        if source_removal_confirmation_id is not None:
            arguments["source_removal_confirmation_id"] = source_removal_confirmation_id
        if playlist_exception_confirmation_id is not None:
            arguments["playlist_exception_confirmation_id"] = playlist_exception_confirmation_id
        if saved_cover_decisions is not None:
            arguments["saved_cover_decisions"] = saved_cover_decisions
        if withdraw_saved_cover_decisions is not None:
            arguments["withdraw_saved_cover_decisions"] = withdraw_saved_cover_decisions
        if navidrome_unread != "leave":
            arguments["navidrome_unread"] = navidrome_unread
        if navidrome_write_now:
            arguments["navidrome_write_now"] = True
        if use_history:
            arguments["use_history"] = True
        return service.invoke("review.apply.bulk_execute", arguments)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_bulk_undo(
        operation_id: str, with_repairs: bool = False, navidrome_write_now: StrictBool = False
    ) -> dict[str, Any]:
        """Undo a committed batch. Set ``with_repairs`` to undo preceding repairs too.
        Only set ``navidrome_write_now`` if the user accepts losing plays for this Undo."""
        return service.undo_bulk_review_apply(
            operation_id, with_repairs=with_repairs, navidrome_write_now=navidrome_write_now
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def plex_playlists_snapshot() -> dict[str, Any]:
        """Save every Plex audio playlist to a JSON report (Plex is only read)."""

        return service.snapshot_plex_playlists()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_carry_list(
        states: list[Literal["CAPTURED", "RETARGETED", "CARRIED", "FAILED", "ABANDONED"]]
        | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """List open playlist carries (waiting, failed, needing a successor) and recent ones."""

        return service.plex_playlist_carries(states=states, limit=limit)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_playlists_carry_preview(
        carry_ids: list[str] | None = None,
        successors: dict[str, str] | None = None,
        dismiss: list[str] | None = None,
        settle: Literal["restore", "leave", "undo"] | None = None,
    ) -> dict[str, Any]:
        """Preview carrying open playlist entries; returns a confirmation ID.

        ``successors`` names, per removed source path, the existing file that takes its place;
        ``dismiss`` lists carries to close without carrying. For a recovery use just one
        carry ID and the selected settle action.
        """

        return service.preview_plex_playlist_carry(
            carry_ids=carry_ids, successors=successors, dismiss=dismiss, settle=settle
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_artist_names_overrides_remove(identity_id: str) -> dict[str, Any]:
        """Remove one override (journaled)."""

        return service.remove_artist_name_override(identity_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_artist_names_authority_list(limit: int = 1_000, offset: int = 0) -> dict[str, Any]:
        """List every recorded canonical spelling that normal writes converge to."""

        return service.artist_name_authority(limit=limit, offset=offset)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_artist_names_unify_preview(
        paths: list[str] | None = None,
        identity_ids: list[str] | None = None,
        classes: list[Literal["auto", "featured", "review"]] | None = None,
        synchronize_plex: bool = True,
        merge_plex_artists: bool = True,
        merge_album_splits: bool = True,
    ) -> dict[str, Any]:
        """Preview unifying 1-256 files (paths or identities); returns a confirmation ID."""

        return service.preview_artist_name_unify(
            paths=None if paths is None else [Path(item) for item in paths],
            identity_ids=identity_ids,
            classes=classes,
            synchronize_plex=synchronize_plex,
            merge_plex_artists=merge_plex_artists,
            merge_album_splits=merge_album_splits,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_artist_names_unify_execute(
        confirmation_id: str,
        paths: list[str] | None = None,
        identity_ids: list[str] | None = None,
        classes: list[Literal["auto", "featured", "review"]] | None = None,
        synchronize_plex: bool = True,
        merge_plex_artists: bool = True,
        merge_album_splits: bool = True,
    ) -> dict[str, Any]:
        """Write an unchanged preview's artist tags; sync Plex, merge duplicate artists and
        check (and merge its own) album splits."""

        return service.execute_artist_name_unify(
            confirmation_id=confirmation_id,
            paths=None if paths is None else [Path(item) for item in paths],
            identity_ids=identity_ids,
            classes=classes,
            synchronize_plex=synchronize_plex,
            merge_plex_artists=merge_plex_artists,
            merge_album_splits=merge_album_splits,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_artist_names_unify_undo(
        operation_id: str, synchronize_plex: bool = True
    ) -> dict[str, Any]:
        """Restore one unification's files from their verified backups."""

        return service.undo_artist_name_unify(operation_id, synchronize_plex=synchronize_plex)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_artist_names_journal(
        limit: int = 100,
        kinds: list[Literal["unify", "unify_undo", "plex_artist_merge", "override"]] | None = None,
    ) -> dict[str, Any]:
        """List unifications, their Undo, Plex artist merges and override changes."""

        return service.artist_name_journal(limit=limit, kinds=kinds)

    # 0.7.50: the MusicBrainz release identity of written files.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_release_ids_audit(
        paths: list[str] | None = None,
        folder: str | None = None,
        statuses: list[
            Literal[
                "ok",
                "set_release",
                "remove_stale",
                "unverified",
                "changed_since_scan",
                "changed_since_write",
                "unreadable",
                "not_album_write",
            ]
        ]
        | None = None,
        limit: int = 200,
        offset: int = 0,
        report: bool = False,
    ) -> dict[str, Any]:
        """List written files whose MusicBrainz identifiers disagree with the written album.

        Read-only. Pages written files (``limit``/``offset``); ``report`` audits every written
        file and streams it to a JSON Lines file under the app's data folder.
        """

        return service.audit_release_ids(
            paths=None if paths is None else [Path(item) for item in paths],
            folder=None if folder is None else Path(folder),
            statuses=statuses,
            limit=limit,
            offset=offset,
            report=report,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_release_ids_repair_preview(
        paths: list[str], include_unverified: bool = False, check_plex_albums: bool = True
    ) -> dict[str, Any]:
        """Preview repairing 1-256 written files' MusicBrainz identifiers (confirmation ID)."""

        return service.preview_release_id_repair(
            paths=[Path(item) for item in paths],
            include_unverified=include_unverified,
            check_plex_albums=check_plex_albums,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_release_ids_repair_execute(
        confirmation_id: str,
        paths: list[str],
        include_unverified: bool = False,
        check_plex_albums: bool = True,
    ) -> dict[str, Any]:
        """Write an unchanged preview's MusicBrainz identifiers (journaled, verified, Undo)."""

        return service.execute_release_id_repair(
            confirmation_id=confirmation_id,
            paths=[Path(item) for item in paths],
            include_unverified=include_unverified,
            check_plex_albums=check_plex_albums,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_release_ids_repair_undo(operation_id: str) -> dict[str, Any]:
        """Restore one repair's files from their verified backups."""

        return service.undo_release_id_repair(operation_id)

    # 0.8.13 (part X): the identification state of records a write reset.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_identification_repair_preview(
        paths: list[str] | None = None,
        reasons: list[str] | None = None,
        item_limit: int = 50,
    ) -> dict[str, Any]:
        """Preview deriving reset identification states from durable evidence (read-only)."""

        return service.preview_identification_repair(
            paths=None if paths is None else [Path(item) for item in paths],
            reasons=reasons,
            item_limit=item_limit,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_identification_repair_execute(
        confirmation_id: str,
        paths: list[str] | None = None,
        reasons: list[str] | None = None,
    ) -> dict[str, Any]:
        """Set an unchanged preview's identification states (database only, journaled)."""

        return service.execute_identification_repair(
            confirmation_id=confirmation_id,
            paths=None if paths is None else [Path(item) for item in paths],
            reasons=reasons,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_playlists_carry_execute(
        confirmation_id: str,
        carry_ids: list[str] | None = None,
        successors: dict[str, str] | None = None,
        dismiss: list[str] | None = None,
        settle: Literal["restore", "leave", "undo"] | None = None,
    ) -> dict[str, Any]:
        """Run the confirmed playlist changes or settle one interrupted change."""

        return service.execute_plex_playlist_carry(
            confirmation_id=confirmation_id,
            carry_ids=carry_ids,
            successors=successors,
            dismiss=dismiss,
            settle=settle,
        )

    # 0.8.x (unreleased): Plex ratings and plays follow renamed files.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_renames_user_data_list(
        states: list[
            Literal[
                "STARTED",
                "MOVED",
                "ABANDONED",
                "CARRIED",
                "PARTIAL",
                "FAILED",
                "NOT_NEEDED",
                "UNDONE",
                "UNDO_FAILED",
            ]
        ]
        | None = None,
        run_id: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """List renamed files' recorded Plex ratings, plays and tags (open and recent)."""

        arguments: dict[str, Any] = {"limit": limit}
        if states:
            arguments["states"] = states
        if run_id:
            arguments["run_id"] = run_id
        return service.invoke("plex.renames.user_data.list", arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_renames_user_data_carry_preview(
        carry_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Preview carrying open rename user-data entries; returns a confirmation ID."""

        return service.invoke(
            "plex.renames.user_data.carry.preview",
            {} if not carry_ids else {"carry_ids": carry_ids},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def plex_renames_user_data_carry_execute(
        confirmation_id: str, carry_ids: list[str] | None = None
    ) -> dict[str, Any]:
        """Give renamed files' new Plex items their recorded rating, plays and tags."""

        arguments: dict[str, Any] = {"confirmation_id": confirmation_id}
        if carry_ids:
            arguments["carry_ids"] = carry_ids
        return service.invoke("plex.renames.user_data.carry.execute", arguments)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_renames_user_data_undo(operation_id: str) -> dict[str, Any]:
        """Undo one rename user-data carry, or every carry of one run (its id)."""

        return service.invoke("plex.renames.user_data.undo", {"operation_id": operation_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def maintenance_backups_status() -> dict[str, Any]:
        """Report total backup files/bytes, configured limits, and disk free space."""
        return service.backup_status()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def maintenance_backups_preview_clear(
        destination: Literal["recycle_bin", "permanent"] = "recycle_bin",
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Preview clearing safe terminal backups, oldest first (``limit`` transactions, at
        most 10,000; ``remaining`` counts the rest), and return an exact confirmation ID."""
        if destination not in {"recycle_bin", "permanent"}:
            raise ValueError("destination must be recycle_bin or permanent")
        return service.invoke(
            "maintenance.backups.preview_clear", _present(destination=destination, limit=limit)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def maintenance_backups_clear(
        destination: Literal["recycle_bin", "permanent"],
        confirmation_id: str,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Clear the unchanged preview (the same ``limit``) and return its immutable History
        operation ID."""
        if destination not in {"recycle_bin", "permanent"}:
            raise ValueError("destination must be recycle_bin or permanent")
        return service.invoke(
            "maintenance.backups.clear",
            _present(destination=destination, confirmation_id=confirmation_id, limit=limit),
        )

    # 0.8.37 (part LA): the interrupted-stage copies, previewed then confirmed.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def maintenance_interrupted_stage_preview(
        destination: Literal["recycle_bin", "automatic"] = "recycle_bin",
        operation_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Preview clearing the incomplete copies startup recovery set aside in the backup
        folder's interrupted-stage folder (protected ones are kept) and return the exact
        confirmation ID."""
        return service.invoke(
            "maintenance.interrupted_stage.preview",
            _present(destination=destination, operation_ids=operation_ids),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def maintenance_interrupted_stage_clear(
        confirmation_id: str,
        destination: Literal["recycle_bin", "automatic"] = "recycle_bin",
        operation_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Clear the unchanged preview's interrupted-stage copies (to the Recycle Bin by
        default) and return the Activity operation ID."""
        return service.invoke(
            "maintenance.interrupted_stage.clear",
            _present(
                destination=destination,
                confirmation_id=confirmation_id,
                operation_ids=operation_ids,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_scan(
        roots: list[str], selected_files: list[str], recursive: bool = True
    ) -> dict[str, Any]:
        """Scan or rescan roots/files, detecting new, changed, and missing inventory entries."""
        return service.scan(
            roots=[Path(item) for item in roots],
            selected_files=[Path(item) for item in selected_files],
            recursive=recursive,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_fingerprint(paths: list[str]) -> dict[str, Any]:
        """Generate local Chromaprint fingerprints for exact inventory paths."""
        return service.fingerprint([Path(item) for item in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_checkup_summary() -> dict[str, Any]:
        """Read the saved Library check-up counts and when they were checked."""
        return service.library_checkup_summary()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_checkup_run(checks: list[str] | None = None, deep: bool = False) -> dict[str, Any]:
        """Check saved library findings or opt in to the deeper read-only audits."""
        return service.run_library_checkup(checks=checks, deep=deep)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_coverage_audit(
        roots: list[str] | None = None,
        recursive: bool = True,
        sample_limit: int = 50,
        folder_limit: int = 200,
    ) -> dict[str, Any]:
        """Walk the library roots (or the named roots) once, read-only, and report the supported
        files missing from the Library by folder and extension with samples, the Library rows whose
        files are gone although still marked available, and the library.scan of exactly the folders
        to scan; rescan says whether the roots need a rescan after a scan-rule change. Best as a run
        (operations_runs_submit), which pauses between folders and keeps its place: Continue lists
        only the folders left and gives the result an uninterrupted walk gives."""

        return service.invoke(
            "library.coverage.audit",
            _present(
                roots=roots,
                recursive=recursive,
                sample_limit=sample_limit,
                folder_limit=folder_limit,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_fingerprint_missing(
        paths: list[str] | None = None,
        roots: list[str] | None = None,
        skip_folders: list[str] | None = None,
        include_failed: bool = False,
        limit: int | None = None,
        count_only: bool = False,
        deferred_stale: bool = False,
        va_first: bool = False,
        retry_outdated: bool | None = None,
    ) -> dict[str, Any]:
        """Fingerprint every Library file never fingerprinted, or the named paths or the files below
        roots, leaving out fingerprint_skip_folders (skip_folders overrides), in chunks admitted to
        the research lane; count_only only counts. Best as a run (operations_runs_submit), which
        stops between files and resumes. deferred_stale refreshes the rows
        library.deep_research.deferred lists for a stale or missing fingerprint, va_first takes the
        Various Artists rows first. retry_outdated retries once the files an older fingerprint
        engine failed (default: fingerprint_retry_outdated_failures decides); each failure names
        its failure_kind."""

        return service.invoke(
            "library.fingerprint.missing",
            _present(
                paths=paths,
                roots=roots,
                skip_folders=skip_folders,
                include_failed=include_failed,
                limit=limit,
                count_only=count_only,
                deferred_stale=deferred_stale or None,
                va_first=va_first or None,
                retry_outdated=retry_outdated,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_tempo_key_measure(path: str, compare_tags: bool = False) -> dict[str, Any]:
        """Estimate BPM and opening musical key for one exact Library path."""
        return service.invoke(
            "library.tempo_key.measure", {"path": path, "compare_tags": compare_tags}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_tempo_key_batch_plan(scope: TempoKeyScope) -> dict[str, Any]:
        """Count tracks and candidate formats in a tempo and key measurement scope.

        ``out_of_reach_count`` songs are in no other number: the last scan could not reach them."""
        return service.invoke(
            "library.tempo_key.batch.plan", {"scope": scope.model_dump(mode="json")}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tempo_key_preview(path: str, expected_sha256: str | None = None) -> dict[str, Any]:
        """Preview the exact policy-allowed BPM and key tag changes without writing media."""
        return service.invoke(
            "library.tempo_key.preview", {"path": path, "expected_sha256": expected_sha256}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_tempo_key_execute(path: str, confirmation_id: str) -> dict[str, Any]:
        """Write BPM and key from the exact confirmed preview."""
        return service.invoke(
            "library.tempo_key.execute", {"path": path, "confirmation_id": confirmation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tempo_key_batch_measure(scope: TempoKeyScope) -> dict[str, Any]:
        """Start a resumable, local tempo and opening-key measurement run."""
        return service.invoke(
            "library.tempo_key.batch.measure", {"scope": scope.model_dump(mode="json")}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_tempo_key_batch_results(
        run_id: str, offset: int = 0, limit: int = 100, suggestions_only: bool = False
    ) -> dict[str, Any]:
        """Read one page of measured tempo and opening-key estimates from a run."""
        return service.invoke(
            "library.tempo_key.batch.results",
            {
                "run_id": run_id,
                "offset": offset,
                "limit": limit,
                "suggestions_only": suggestions_only,
            },
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_mood_help() -> dict[str, Any]:
        """Read the held-out accuracy, coverage and local mood labels."""
        return service.invoke("library.mood.help")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_mood_batch_plan(scope: TempoKeyScope) -> dict[str, Any]:
        """Count tracks and candidate formats in a local mood measurement scope.

        ``out_of_reach_count`` songs are in no other number: the last scan could not reach them."""
        return service.invoke("library.mood.batch.plan", {"scope": scope.model_dump(mode="json")})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_mood_preview(path: str, expected_sha256: str | None = None) -> dict[str, Any]:
        """Preview an eligible empty mood and show held-out accuracy without writing media."""
        return service.invoke(
            "library.mood.preview", {"path": path, "expected_sha256": expected_sha256}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_mood_execute(path: str, confirmation_id: str) -> dict[str, Any]:
        """Fill one empty mood tag from the exact confirmed preview."""
        return service.invoke(
            "library.mood.execute", {"path": path, "confirmation_id": confirmation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_mood_batch_measure(scope: TempoKeyScope) -> dict[str, Any]:
        """Start a resumable, local mood measurement run."""
        return service.invoke(
            "library.mood.batch.measure", {"scope": scope.model_dump(mode="json")}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_mood_batch_results(
        run_id: str, offset: int = 0, limit: int = 100, suggestions_only: bool = False
    ) -> dict[str, Any]:
        """Read one page of local mood estimates from a run."""
        return service.invoke(
            "library.mood.batch.results",
            {
                "run_id": run_id,
                "offset": offset,
                "limit": limit,
                "suggestions_only": suggestions_only,
            },
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_mood_readings(
        run_id: str | None = None,
        group: MoodGroup | None = None,
        after: int = 0,
        limit: int = 500,
        include_counts: bool = True,
    ) -> dict[str, Any]:
        """Read the saved mood readings with their songs, grouped by what is left to do: for the
        whole Library or one mood measurement (run_id), up to 5,000 for each page."""
        return service.invoke(
            "library.mood.readings",
            _present(
                run_id=run_id,
                group=group,
                after=after,
                limit=limit,
                include_counts=include_counts,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_mood_batch_writes(
        run_id: str | None = None, limit: int = 10, standing: bool = False
    ) -> dict[str, Any]:
        """List the last batches of mood tags with what can still be undone, newest first. With a
        run_id: that batch and its files. standing: only batches with something left to undo."""
        return service.invoke(
            "library.mood.batch.writes", _present(run_id=run_id, limit=limit, standing=standing)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_tempo_key_batch_writes(
        run_id: str | None = None, limit: int = 10, standing: bool = False
    ) -> dict[str, Any]:
        """List the last batches of BPM and key tags with what can still be undone, newest first.
        With a run_id: that batch and its files. standing: only those with something to undo."""
        return service.invoke(
            "library.tempo_key.batch.writes",
            _present(run_id=run_id, limit=limit, standing=standing),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_mood_list(
        after: int = 0, limit: int = 50, low_confidence: bool = False
    ) -> dict[str, Any]:
        """Read local mood observations and reviewer confirmations for a page."""
        return service.invoke(
            "review.mood.list",
            {"after": after, "limit": limit, "low_confidence": low_confidence},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def review_mood_get(track_id: int) -> dict[str, Any]:
        """Read one track's independent axis measurements and confirmations."""
        return service.invoke("review.mood.get", {"track_id": track_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def review_mood_confirm(
        track_id: int,
        review_id: str,
        energy: EnergyChoice | None = None,
        valence: ValenceChoice | None = None,
    ) -> dict[str, Any]:
        """Store the user's choice of bands for the current Review observation."""
        return service.invoke(
            "review.mood.confirm",
            {"track_id": track_id, "review_id": review_id, "energy": energy, "valence": valence},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        )
    )
    def library_lyrics_batch_lookup(scope: LyricsBatchScope) -> dict[str, Any]:
        """Start a resumable LRCLIB lookup for missing lyrics in an album or the Library."""
        return service.invoke(LYRICS_LOOKUP, {"scope": scope.model_dump(mode="json")})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        )
    )
    def library_musicbrainz_recheck_start(scope: RecheckScope) -> dict[str, Any]:
        """Start Check matched tracks against MusicBrainz: differences become Review proposals.

        Pause, Continue and Cancel the returned run with operations_runs_pause,
        operations_runs_resume and operations_runs_cancel; no file is changed."""
        return service.invoke(RECHECK_START, {"scope": scope.model_dump(mode="json")})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        )
    )
    def library_plugins_run(
        plugin_id: str,
        contribution: str,
        scope: PluginRunScope,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run an enabled plugin's check, source or report over tracks as a resumable run.

        Pause, Continue and Cancel the returned run with operations_runs_pause,
        operations_runs_resume and operations_runs_cancel. Its proposals wait in Review and
        are never approved automatically; no file is changed."""
        return service.invoke(
            PLUGIN_RUN,
            _present(
                plugin_id=plugin_id,
                contribution=contribution,
                scope=scope.model_dump(mode="json", exclude_defaults=True),
                options=options,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_plugins_results(
        run_id: str,
        kind: Literal["finding", "evidence"] | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Read a plugin run and a page of what it found (findings and evidence)."""
        return service.invoke(
            PLUGIN_RESULTS, _present(run_id=run_id, kind=kind, offset=offset, limit=limit)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_musicbrainz_recheck_status(
        run_id: str | None = None,
        offset: int = 0,
        limit: int = 50,
        proposed_only: bool = False,
        include_library: bool = True,
    ) -> dict[str, Any]:
        """Read the latest check of matched tracks against MusicBrainz and a page of its tracks."""
        return service.invoke(
            RECHECK_STATUS,
            _present(
                run_id=run_id,
                offset=offset,
                limit=limit,
                proposed_only=proposed_only,
                include_library=include_library,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_tags_inspect(tracks: list[TagTrackReference]) -> dict[str, Any]:
        """Read existing custom text tags and dedicated workflow fields for selected tracks."""
        return service.invoke(
            TAG_INSPECT, {"tracks": [track.model_dump(mode="json") for track in tracks]}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_custom_index() -> dict[str, Any]:
        """Start an operation run to index missing custom text tags for the Library."""
        return service.invoke("library.tags.custom.index", _present())

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_import_preview(
        csv_base64: str,
        encoding: TagImportEncoding,
        identity_column: str,
        identity_kind: TagImportIdentity,
        field_columns: dict[str, str],
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Preview exact tag changes from the CSV bytes and column mapping you supply.

        navidrome_write_now risks losing the plays of songs whose moves are still unread."""
        return service.invoke(
            TAG_IMPORT_PREVIEW,
            {
                "csv_base64": csv_base64,
                "encoding": encoding,
                "identity_column": identity_column,
                "identity_kind": identity_kind,
                "field_columns": field_columns,
                "navidrome_write_now": navidrome_write_now,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_preview(
        tracks: list[TagEditTrack], navidrome_write_now: StrictBool = False
    ) -> dict[str, Any]:
        """Preview each track's exact declarative tag edits.

        To leave out navidrome_unread_moves, preview the smaller selection again.
        Only preview navidrome_write_now if the person accepts losing those songs' plays."""
        return service.invoke(
            TAG_PREVIEW,
            {
                "tracks": [track.model_dump(mode="json") for track in tracks],
                "navidrome_write_now": navidrome_write_now,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_names_preview(
        tracks: list[TagTrackReference],
        file_pattern: str = DEFAULT_FILE_PATTERN,
        folder_pattern: str | None = None,
        match_only: bool = False,
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Match a name pattern without reading audio, or preview exact changes before Apply.

        navidrome_write_now risks losing the plays of songs whose moves are still unread."""
        return service.invoke(
            TAG_NAMES_PREVIEW,
            {
                "tracks": [track.model_dump(mode="json") for track in tracks],
                "file_pattern": file_pattern,
                "folder_pattern": folder_pattern,
                "match_only": match_only,
                "navidrome_write_now": navidrome_write_now,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_tags_apply(
        confirmation_id: str, navidrome_write_now: StrictBool = False
    ) -> dict[str, Any]:
        """Apply one explicitly confirmed tag batch and return its Undo operation.

        navidrome_write_now requires a fresh preview confirming the loss of plays."""
        return service.invoke(
            TAG_APPLY,
            {"confirmation_id": confirmation_id, "navidrome_write_now": navidrome_write_now},
        )

    # 0.9.8: albums that no database knows.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_track_list_preview(
        tracks: list[TrackReference],
        text: str | None = None,
        entries: list[TrackListEntry] | None = None,
        artist_first: StrictBool | None = None,
        matches: list[TrackListChoice] | None = None,
        fields: list[TrackListField] | None = None,
        album_fields: AlbumFieldValues | None = None,
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Pair a track list with the selected songs of one album and preview its tags.

        Send the pasted `text`, or the parsed `entries`. Apply with library_tags_apply."""
        return service.invoke(
            "library.tags.track_list.preview",
            _present(
                tracks=[track.model_dump(mode="json") for track in tracks],
                text=text,
                entries=None
                if entries is None
                else [entry.model_dump(mode="json", exclude_none=True) for entry in entries],
                artist_first=artist_first,
                matches=None
                if matches is None
                else [choice.model_dump(mode="json") for choice in matches],
                fields=fields,
                album_fields=None
                if album_fields is None
                else album_fields.model_dump(mode="json", exclude_none=True),
                navidrome_write_now=navidrome_write_now,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_album_details_preview(
        source: TrackReference,
        tracks: list[TrackReference],
        fields: list[AlbumDetailField] | None = None,
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Preview copying album details and the cover from one song to other songs."""
        return service.invoke(
            "library.tags.album_details.preview",
            _present(
                source=source.model_dump(mode="json"),
                tracks=[track.model_dump(mode="json") for track in tracks],
                fields=fields,
                navidrome_write_now=navidrome_write_now,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_tags_album_details_execute(
        confirmation_id: str, navidrome_write_now: StrictBool = False
    ) -> dict[str, Any]:
        """Write one confirmed Copy album details preview; returns the tag and cover Undo."""
        return service.invoke(
            "library.tags.album_details.execute",
            {"confirmation_id": confirmation_id, "navidrome_write_now": navidrome_write_now},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_release_preview(
        tracks: list[TagTrackReference] | None = None,
        whole_library: StrictBool = False,
        navidrome_write_now: StrictBool = False,
        conductor_only_manual: StrictBool = False,
    ) -> dict[str, Any]:
        """Preview missing disc titles, sort names, artist lists and recording credits.

        Separate artists need the matching IDs already on the song. No new research runs.
        MP3 and MP2 lists use TXXX:ARTISTS in ID3v2.4. In ID3v2.3 Fill skips collaborations.
        Solo credits need no list and count as unchanged.
        Set conductor_only_manual to limit conductor, orchestra and soloist additions to
        personal approvals. Check conductor_counts, orchestra_counts, soloist_counts and each
        recording credit before confirming.
        Choose exact tracks or set whole_library. Review the result and its backup note, then
        use library_tags_batch_items and library_tags_batch_apply for the same confirmation.
        """
        return service.invoke(
            RELEASE_FILL_PREVIEW,
            {
                "tracks": [track.model_dump(mode="json") for track in tracks]
                if tracks is not None
                else None,
                "whole_library": whole_library,
                "navidrome_write_now": navidrome_write_now,
                "conductor_only_manual": conductor_only_manual,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tags_batch_preview(
        tracks: list[TagTrackReference],
        actions: list[TagAction] | None = None,
        file_pattern: str | None = None,
        folder_pattern: str | None = None,
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Start a resumable preview of one tag edit on any number of tracks (an operation run;
        its result has one confirmation ID for the whole edit). Supply either actions or a file
        name pattern with optional folders. To leave out navidrome_unread_moves, preview the
        smaller selection again. navidrome_write_now risks losing those songs' plays."""
        return service.invoke(
            TAG_BATCH_PREVIEW,
            {
                "tracks": [track.model_dump(mode="json") for track in tracks],
                "actions": [action.model_dump(mode="json") for action in actions]
                if actions is not None
                else None,
                "file_pattern": file_pattern,
                "folder_pattern": folder_pattern,
                "navidrome_write_now": navidrome_write_now,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_tags_batch_items(
        confirmation_id: str, kind: ItemKind = "changes", offset: int = 0, limit: int = 100
    ) -> dict[str, Any]:
        """Read one page of a large tag edit preview: changes, tracks left out or unchanged."""
        return service.invoke(
            TAG_BATCH_ITEMS,
            {"confirmation_id": confirmation_id, "kind": kind, "offset": offset, "limit": limit},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_tags_batch_apply(
        confirmation_id: str, navidrome_write_now: StrictBool = False
    ) -> dict[str, Any]:
        """Write one confirmed large tag edit as a resumable run with one Undo.

        navidrome_write_now requires a fresh preview confirming the loss of plays."""
        return service.invoke(
            TAG_BATCH_APPLY,
            {"confirmation_id": confirmation_id, "navidrome_write_now": navidrome_write_now},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_tags_undo(operation_id: str) -> dict[str, Any]:
        """Undo one tag edit; a large edit's chunks are all restored, newest first."""
        return service.invoke(TAG_UNDO, {"operation_id": operation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_lyrics_local_interrupted() -> dict[str, Any]:
        """List interrupted exports that need a decision."""
        return service.invoke("library.lyrics.local.interrupted", {})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_lyrics_local_keep(
        operation_id: str, event_index: int, confirm: bool
    ) -> dict[str, Any]:
        """Close the named entry without changing the file. This cannot be undone."""
        return service.invoke(
            "library.lyrics.local.keep",
            {"operation_id": operation_id, "event_index": event_index, "confirm": confirm},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_lyrics_local_exports(inventory_id: int, path: str) -> dict[str, Any]:
        """Find the operation IDs for Undo of this song's exported lyrics."""
        return service.invoke(
            "library.lyrics.local.exports", {"inventory_id": inventory_id, "path": path}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_lyrics_local_preview(
        inventory_id: int,
        path: str,
        direction: Literal["import", "export"],
        number: int | None = None,
        lyric_file: str | None = None,
    ) -> dict[str, Any]:
        """Compare one song and its local lyrics file without a lookup.

        Select lyric_file for import or a numbered version for export.
        """
        return service.invoke(
            "library.lyrics.local.preview",
            {
                "inventory_id": inventory_id,
                "path": path,
                "direction": direction,
                "number": number,
                "lyric_file": lyric_file,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_lyrics_local_execute(
        direction: Literal["import", "export"], confirmation_id: str
    ) -> dict[str, Any]:
        """Copy the reviewed lyrics with the exact confirmation from the preview."""
        return service.invoke(
            "library.lyrics.local.execute",
            {"direction": direction, "confirmation_id": confirmation_id},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_lyrics_local_undo(operation_id: str) -> dict[str, Any]:
        """Undo an unchanged lyrics export at its last confirmed location."""
        return service.invoke("library.lyrics.local.undo", {"operation_id": operation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_lyrics_batch_preview(run_id: str, batch: int) -> dict[str, Any]:
        """Preview one batch's exact lyrics and synced files for explicit confirmation."""
        return service.invoke("library.lyrics.batch.preview", {"run_id": run_id, "batch": batch})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_lyrics_batch_execute(
        run_id: str, batch: int, confirmation_id: str
    ) -> dict[str, Any]:
        """Write one explicitly confirmed lyrics batch and return its Undo operation."""
        return service.invoke(
            "library.lyrics.batch.execute",
            {"run_id": run_id, "batch": batch, "confirmation_id": confirmation_id},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_tempo_key_batch_preview(
        run_id: str,
        paths: list[str],
        tags: list[MeasuredTag] | None = None,
        existing: ExistingValue | None = None,
    ) -> dict[str, Any]:
        """Preview BPM and key changes for the selected exact paths in a measurement run.
        ``tags`` chooses the tags to write. ``existing`` says what happens to a tag that has a
        value: as Settings says, keep it, or replace it."""
        return service.invoke(
            "library.tempo_key.batch.preview",
            _present(run_id=run_id, paths=paths, tags=tags, existing=existing),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_tempo_key_batch_execute(confirmation_id: str) -> dict[str, Any]:
        """Write exactly the BPM and key changes bound by one batch confirmation."""
        return service.invoke(
            "library.tempo_key.batch.execute", {"confirmation_id": confirmation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_mood_batch_preview(paths: list[str], run_id: str | None = None) -> dict[str, Any]:
        """Preview the suggested mood tags for the selected exact paths, from their saved readings
        or from the mood measurement ``run_id``."""
        return service.invoke("library.mood.batch.preview", _present(run_id=run_id, paths=paths))

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_mood_batch_execute(confirmation_id: str) -> dict[str, Any]:
        """Write exactly the mood tags bound by one batch confirmation."""
        return service.invoke("library.mood.batch.execute", {"confirmation_id": confirmation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=True
        )
    )
    def library_tempo_key_batch_undo(
        run_id: str | None = None, operation_ids: list[str] | None = None
    ) -> dict[str, Any]:
        """Undo the BPM and key tags one write run made (run_id), or some of its songs
        (operation_ids), newest first, as a run. A song that changed since is left out with its
        reason."""
        return service.invoke(
            "library.tempo_key.batch.undo", _present(run_id=run_id, operation_ids=operation_ids)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=True
        )
    )
    def library_mood_batch_undo(
        run_id: str | None = None, operation_ids: list[str] | None = None
    ) -> dict[str, Any]:
        """Undo the mood tags one write run made (run_id), or some of its songs (operation_ids),
        newest first, as a run. A song that changed since is left out with its reason."""
        return service.invoke(
            "library.mood.batch.undo", _present(run_id=run_id, operation_ids=operation_ids)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_audio_quality_analyze(
        paths: list[str], reanalyze: bool = False, decode: bool | None = None
    ) -> dict[str, Any]:
        """Analyse selected audio files (Library files or removed copies in managed recovery) and
        store their audio-quality profiles: header facts and, with ffmpeg, the decoded measurements
        (cutoff and transcode signs, loudness, dynamic range, clipping, dropouts, decoder errors,
        the FLAC MD5). Files are only read."""

        return service.invoke(
            "library.audio_quality.analyze",
            _present(paths=paths, reanalyze=reanalyze, decode=decode),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_audio_quality_missing(
        scope: Literal["duplicate_candidates", "library", "past_removals"] = (
            "duplicate_candidates"
        ),
        paths: list[str] | None = None,
        roots: list[str] | None = None,
        skip_folders: list[str] | None = None,
        include_failed: bool = False,
        reanalyze: bool = False,
        limit: int | None = None,
        count_only: bool = False,
    ) -> dict[str, Any]:
        """Analyse every file of a scope without a current audio-quality profile:
        duplicate_candidates (the duplicates audit's look-alikes), library, or past_removals
        (removed copies in managed recovery and their kept copies); chunks admitted to the research
        lane; count_only only counts. Best as a run (operations_runs_submit)."""

        return service.invoke(
            "library.audio_quality.missing",
            _present(
                scope=scope,
                paths=paths,
                roots=roots,
                skip_folders=skip_folders,
                include_failed=include_failed,
                reanalyze=reanalyze,
                limit=limit,
                count_only=count_only,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_loudness_tags_audit(
        paths: list[str] | None = None, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """List missing, inconsistent and stale ReplayGain tags. Read-only."""
        return service.invoke(
            "library.loudness_tags.audit", _present(paths=paths, limit=limit, offset=offset)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_loudness_tags_preview(paths: list[str]) -> dict[str, Any]:
        """Measure the chosen Library files and preview the exact ReplayGain tag changes."""
        return service.invoke("library.loudness_tags.preview", {"paths": paths})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_loudness_tags_execute(paths: list[str], confirmation_id: str) -> dict[str, Any]:
        """Apply the exact loudness preview after user confirmation. Each write can be undone."""
        return service.invoke(
            "library.loudness_tags.execute", {"paths": paths, "confirmation_id": confirmation_id}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_lossy_origin_audit(paths: list[str] | None = None) -> dict[str, Any]:
        """Measure audio origin. Submit it as an operation run for progress and Continue."""
        return service.invoke("library.lossy_origin.audit", _present(paths=paths))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_lossy_origin_list(
        limit: int = 100, offset: int = 0, flagged_only: bool = False, csv_output: bool = False
    ) -> dict[str, Any]:
        """List the stored verdicts for current file snapshots or return the page as CSV."""
        return service.invoke(
            "library.lossy_origin.list",
            _present(limit=limit, offset=offset, flagged_only=flagged_only, csv_output=csv_output),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_lossy_origin_spectrogram(path: str) -> dict[str, Any]:
        """Render a local audio spectrogram to a bounded in-memory PNG."""
        return service.invoke("library.lossy_origin.spectrogram", {"path": path})

    # 0.9.1: Trim song starts and ends; the cut itself is audio_trim_preview and _execute.
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def audio_trim_find(
        paths: list[str] | None = None, again: bool = False, only_unreadable: bool = False
    ) -> dict[str, Any]:
        """Look for long silence, and the end or start of another song on radio recordings, at
        the start and end of songs. Files are only read. Submit it as an operation run for
        progress and Continue; without paths it covers the whole Library. again reads files that
        were read before; only_unreadable takes the files the last look could not read. The
        out_of_reach_count files are in no other number: the last scan could not reach them."""
        return service.invoke(
            "audio.trim.find",
            _present(paths=paths, again=again or None, only_unreadable=only_unreadable or None),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_trim_findings(
        limit: int = 100,
        offset: int = 0,
        state: Literal["new", "dismissed", "trimmed"] = "new",
        reasons: list[str] | None = None,
        confidences: list[str] | None = None,
        ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """List the songs to trim with the reasons in plain words, how certain each is (sure,
        likely, check it yourself; another song is always the last), the other copy to compare
        with, and the request that audio_trim_preview takes. out_of_reach_count says how many
        songs of the Library no look can open: the last scan could not reach them."""
        return service.invoke(
            "audio.trim.findings",
            _present(
                limit=limit,
                offset=offset,
                state=state,
                reasons=reasons,
                confidences=confidences,
                ids=ids,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def audio_trim_dismiss(ids: list[int], restore: bool = False) -> dict[str, Any]:
        """Put findings aside so they are not listed again, or bring them back (restore)."""
        return service.invoke("audio.trim.dismiss", {"ids": ids, "restore": restore})

    # 0.8.37 (part RP): the full-decode verification audit.
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_decode_verify_check(paths: list[str], reverify: bool = False) -> dict[str, Any]:
        """Verify selected Library files now by decoding each from its first frame to its last
        (decoder errors, a FLAC MD5 mismatch, dropouts, digital-silence runs, a decode shorter
        than the header) and store the results. Files are only read."""

        return service.invoke(
            "library.decode_verify.check", _present(paths=paths, reverify=reverify)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_decode_verify_audit(
        mode: Literal["missing", "not_verified_since", "all", "stream_only"] = "missing",
        since: str | None = None,
        paths: list[str] | None = None,
        roots: list[str] | None = None,
        include_failed: bool = False,
        limit: int | None = None,
        count_only: bool = False,
        workers: int | None = None,
    ) -> dict[str, Any]:
        """Verify the Library by a full decode: missing (files without a current result: a re-run
        decodes only new and changed files), not_verified_since (and those last verified before
        since, an ISO date) or all; stream_only checks the MP3 results without a stream check for
        glitches without decoding (workers: files read at once, 1-8, 2 by default); chunks
        admitted to the research lane; count_only only counts. Best as a run
        (operations_runs_submit): Pause, Continue and Cancel."""

        return service.invoke(
            "library.decode_verify.audit",
            _present(
                mode=mode,
                since=since,
                paths=paths,
                roots=roots,
                include_failed=include_failed,
                limit=limit,
                count_only=count_only,
                workers=workers,
            ),
        )

    # 0.8.64 (review T1008f): it writes nothing.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_decode_verify_findings(
        statuses: list[
            Literal["verified", "attention", "damaged", "undecodable", "decoder_missing"]
        ]
        | None = None,
        limit: int = 100,
        offset: int = 0,
        paths: list[str] | None = None,
        include_summary: bool = True,
    ) -> dict[str, Any]:
        """List what the full-decode verification found (damaged and undecodable files by
        default), each with its findings in plain words and, for a damaged MP3 or FLAC, the
        replace-from-backup preview. Limit results to paths and omit the Library summary on
        subsequent pages with include_summary=False."""

        return service.invoke(
            "library.decode_verify.findings",
            _present(
                statuses=statuses,
                limit=limit,
                offset=offset,
                paths=paths,
                include_summary=include_summary,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_changed_files_preview(
        paths: list[str] | None = None,
        folder: str | None = None,
        speed: Literal["gentle", "normal", "fast"] = "gentle",
        hours: float | None = None,
        use_filter: Literal["everything", "saved_since", "saved", "tags"] | None = None,
    ) -> dict[str, Any]:
        """Files that changed by themselves. Count and estimate. Set use_filter to saved_since
        or everything for use_count and use_present. Only ordinary saves are eligible."""
        return service.invoke(
            "library.changed_files.preview",
            _present(paths=paths, folder=folder, speed=speed, hours=hours, use_filter=use_filter),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_changed_files_run(
        paths: list[str] | None = None,
        folder: str | None = None,
        speed: Literal["gentle", "normal", "fast"] = "gentle",
        hours: float | None = None,
        remember: StrictBool = False,
        accept: str | None = None,
        selected: list[str] | None = None,
        give_up: StrictBool = False,
    ) -> dict[str, Any]:
        """Files that changed by themselves. Remember or compare. After confirming the count,
        pass use_present as accept for the filter, or accept from one save. For findings,
        pass selected individual accept values and give_up=true only after explicit agreement.
        The earlier record is given up. BeatNeat can't tell any more whether this file was
        damaged before. Only local records change. Use operation runs to pause and continue."""
        return service.invoke(
            "library.changed_files.run",
            _present(
                paths=paths,
                folder=folder,
                speed=speed,
                hours=hours,
                remember=remember,
                accept=accept,
                selected=selected,
                give_up=give_up,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_changed_files_results(
        paths: list[str] | None = None,
        folder: str | None = None,
        limit: int = 100,
        after: str | None = None,
        outcome: str | None = None,
    ) -> dict[str, Any]:
        """Files that changed by themselves. Pass next as after. Set outcome to needs_look,
        saved_since, unchanged, could_not_read, everything or one result code."""
        return service.invoke(
            "library.changed_files.results",
            _present(paths=paths, folder=folder, limit=limit, after=after, outcome=outcome),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_changed_files_undo_preview(
        run_id: str | None = None, decisions: list[StrictInt] | None = None
    ) -> dict[str, Any]:
        """Files that changed by themselves. Plan the Undo of a decision to use present files:
        run_id for all of its files, or the decision numbers from the results. Without either,
        the newest decision. Reads the database only."""
        return service.invoke(
            "library.changed_files.undo.preview", _present(run_id=run_id, decisions=decisions)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_changed_files_undo_execute(
        confirmation_id: str,
        run_id: str | None = None,
        decisions: list[StrictInt] | None = None,
    ) -> dict[str, Any]:
        """Files that changed by themselves. Bring back the earlier records of a previewed
        decision after explicit agreement. A file saved again or a newer result stays.
        Only local records change."""
        return service.invoke(
            "library.changed_files.undo.execute",
            _present(confirmation_id=confirmation_id, run_id=run_id, decisions=decisions),
        )

    # 0.8.63: the files an older version of the integrity audit checked.
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_integrity_recheck_run(
        paths: list[str] | None = None,
        limit: int | None = None,
        count_only: bool = False,
        which: Literal["outdated", "never_checked", "all"] = "outdated",
        folder: str | None = None,
        checked_before: str | None = None,
    ) -> dict[str, Any]:
        """Audit again the Library files whose saved integrity verdict comes from an older audit
        version (integrity_class outdated), or with which those never checked or all of them, of
        one folder if given; today's verdict is saved, no file changes; count_only only counts.
        With all, give checked_before (now, with a time zone), so Continue reads no file twice.
        Best as a run (operations_runs_submit)."""

        return service.invoke(
            "library.integrity_recheck.run",
            _present(
                paths=paths,
                limit=limit,
                count_only=count_only or None,
                which=None if which == "outdated" else which,
                folder=folder,
                checked_before=checked_before,
            ),
        )

    # 0.8.14: the cover facts.
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_cover_facts_read(
        paths: list[str] | None = None,
        reread: bool = False,
        include_unreadable: bool = False,
        limit: int | None = None,
        workers: int | None = None,
        count_only: bool = False,
    ) -> dict[str, Any]:
        """Read the cover facts (the tag picture's size, bytes, type, SHA-256 and difference
        hash; never the audio) of the Library files without current ones and store them;
        count_only only counts. Best as a run: library_cover_facts_start."""

        return service.invoke(
            "library.cover_facts.read",
            _present(
                paths=paths,
                reread=reread or None,
                include_unreadable=include_unreadable or None,
                limit=limit,
                workers=workers,
                count_only=count_only or None,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_cover_facts_start(
        paths: list[str] | None = None,
        reread: bool = False,
        include_unreadable: bool = False,
        limit: int | None = None,
        workers: int | None = None,
    ) -> dict[str, Any]:
        """Start the cover facts read as an operation run and answer at once (a paused read is
        resumed; while one runs, that one is returned)."""

        return service.invoke(
            "library.cover_facts.start",
            _present(
                paths=paths,
                reread=reread or None,
                include_unreadable=include_unreadable or None,
                limit=limit,
                workers=workers,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_cover_facts_status() -> dict[str, Any]:
        """Read-only: how many Library tracks have cover facts for their current file, the stored
        rows, and whether a read runs or is paused, with its progress."""

        return service.invoke("library.cover_facts.status", {})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_cover_facts_cancel() -> dict[str, Any]:
        """Cancel every active cover facts read; the facts already stored stay."""

        return service.invoke("library.cover_facts.cancel", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_cover_facts_summary(
        filter: Literal["all", "attention", "mixed", "small"] = "attention",
        min_pixels: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: each Library album's embedded pictures compared from the cover facts:
        mixed (more than one picture; re-encodes count as one) and small (the majority picture's
        shorter side under min_pixels, default the Albums view's threshold)."""

        return service.invoke(
            "library.cover_facts.summary",
            _present(filter=filter, min_pixels=min_pixels, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_identify(paths: list[str]) -> dict[str, Any]:
        """Identify exact fingerprinted paths with configured bounded providers."""
        return service.identify([Path(item) for item in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_provider_retries_status(limit: int = 1000) -> dict[str, Any]:
        """List durable provider retries and their exponential next-attempt times."""

        return service.provider_retry_status(limit=limit)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_provider_retries_run_due(
        limit: int = 256, paths: list[str] | None = None
    ) -> dict[str, Any]:
        """Priority-drain due retries only after each shared provider circuit recovers.

        Optional ``paths`` drain only those files' due retries.
        """

        return service.run_due_provider_retries(
            limit=limit, paths=[Path(path) for path in paths] if paths else None
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_provider_retries_preview_prune() -> dict[str, Any]:
        """Preview retiring queued provider retries that no current source still needs.

        A retry is superseded when its fingerprint is no longer current or a newer completed
        research run of the exact current file did not need it. Returns counts and a preview_id.
        """

        return service.preview_provider_retry_prune()

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_provider_retries_prune(confirmation_id: str) -> dict[str, Any]:
        """Mark the exact previewed superseded retries superseded; nothing is deleted."""

        return service.prune_provider_retries(confirmation_id=confirmation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_deep_research(
        paths: list[str], complete_deferred: bool | None = None
    ) -> dict[str, Any]:
        """Cross-check catalogs for the original album release date and credits.

        MusicBrainz, Wikidata, and Apple are bounded; compilation-only results remain unresolved;
        incomplete Various Artists release groups are compilation results too. Each track has
        bounded elapsed and no-progress watchdogs. The rows left deferred (provider unavailable,
        safety budget, network failure, stale fingerprint) are researched once more before the call
        returns (completion); complete_deferred overrides the setting
        deep_research_complete_deferred.
        """
        return service.identify(
            [Path(item) for item in paths], deep=True, complete_deferred=complete_deferred
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_deep_research_deferred(
        paths: list[str] | None = None, limit: int = 500, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: the rows whose saved Deep Research run is incomplete for a transient reason
        (provider_unavailable, budget_timeout, network_failure, fingerprint_refresh) and the rows
        whose fingerprint went stale after research (stale_fingerprint; named paths also
        missing_fingerprint), each with its reason, run_id and finished_at; next_step names
        library.deep_research with the page's paths."""

        return service.invoke(
            "library.deep_research.deferred",
            _present(paths=paths, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_artist_names_alphabet_lookup_run(
        confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Count the artists whose name in your alphabet is not saved yet; nothing is sent.

        Show the message. With consent, confirm the latest count once within an hour using
        confirmation_id: one MusicBrainz request per artist (its ID only). No file changes;
        Library > Artist names previews and writes the names.
        """
        return service.invoke(
            "library.artist_names.alphabet_lookup.run",
            {"confirmation_id": confirmation_id},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_conductor_research_run(
        tracks: list[TagTrackReference] | None = None,
        whole_library: StrictBool = False,
        conductor_only_manual: StrictBool = False,
        confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Count missing credits without a request. Show the message before confirming.

        With consent, confirm the latest count for this scope once within an hour using
        confirmation_id. Retired recordings are counted separately and skipped while cached.
        Count again to resume. Preview Fill separately. No audio is sent or edited.
        """
        return service.invoke(
            "library.conductor_research.run",
            {
                "tracks": [row.model_dump() for row in tracks] if tracks is not None else None,
                "whole_library": whole_library,
                "conductor_only_manual": conductor_only_manual,
                "confirmation_id": confirmation_id,
            },
        )

    # 0.8.37 part AI: the AI research report and cover image reading (evidence only).
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_ai_research_report_run(
        paths: list[str] | None = None,
        limit: int | None = None,
        refresh: bool = False,
        count_only: bool = False,
    ) -> dict[str, Any]:
        """Ask the configured provider for a research report on each hard track still unresolved
        after research, or on the named paths: candidate recordings and releases with verified
        sources. Sends the tag values, the length, research's proposals and evidence summaries
        (and with ai_research_report_sends = tags_and_names the file and folder names), never a
        path or audio. Answers are stored by track identity (refresh asks again); budgets per
        track, run and month apply to paid providers. count_only counts and gives the cost ceiling.
        Evidence only: never writes a file, a tag or a decision. Best as a run
        (operations_runs_submit), which stops between tracks."""

        return service.invoke(
            "library.ai_research_report.run",
            _present(
                paths=paths,
                limit=limit,
                refresh=refresh or None,
                count_only=count_only or None,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_ai_research_report_list(paths: list[str]) -> dict[str, Any]:
        """Read-only: the named tracks' (1-256) stored AI research reports, newest first, with
        the exact text that was sent, the report's candidates and sources, status and cost."""

        return service.invoke("library.ai_research_report.list", {"paths": paths})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_cover_reading_run(
        paths: list[str] | None = None,
        limit: int | None = None,
        refresh: bool = False,
        count_only: bool = False,
    ) -> dict[str, Any]:
        """Ask the vision model in ai_cover_reading_provider what each hard
        track's (or named track's) embedded front cover says: album title, artist, other text,
        catalogue marks, disc labels, generic sleeve. Only the picture is sent (scaled to 1,024
        pixels). Readings are stored by the picture's SHA-256 (refresh asks again); budgets per
        picture, run and month apply to paid providers. Evidence only. Best as a run
        (operations_runs_submit), which stops between tracks."""

        return service.invoke(
            "library.cover_reading.run",
            _present(
                paths=paths,
                limit=limit,
                refresh=refresh or None,
                count_only=count_only or None,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_cover_reading_list(paths: list[str]) -> dict[str, Any]:
        """Read-only: the stored readings of the named tracks' (1-256) embedded covers."""

        return service.invoke("library.cover_reading.list", {"paths": paths})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_ai_evidence_spend() -> dict[str, Any]:
        """Read-only: this month's AI evidence requests, tokens, web searches and cost per
        feature, against the caps and what is left."""

        return service.invoke("library.ai_evidence.spend", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def library_integrity_audit(paths: list[str]) -> dict[str, Any]:
        """Run separate bounded integrity audits; scanning alone does not prove file integrity."""
        return service.integrity_audit([Path(item) for item in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_content_mismatch_audit(
        paths: list[str] | None = None,
        roots: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        workers: int = 8,
    ) -> dict[str, Any]:
        """List the Library files whose bytes are another format than their extension names
        (read-only): MP4/AAC, FLAC, Ogg, WMA or APE under an .mp3 name and the like, each with the
        container its content is and the extension it needs (suggested_path, .m4a for MP4). Such a
        file is read by its real container when scanned and refused by every writer until renamed.
        While matroska_rename_to_mka is on, audio-only .webm and .mkv files are listed too (kind
        mka_name) with the .mka name media servers add. Best as a run (operations_runs_submit)."""

        return service.invoke(
            "library.content_mismatch.audit",
            _present(paths=paths, roots=roots, limit=limit, offset=offset, workers=workers),
        )

    # 0.8.x (unreleased; part C): rename another format under a file's name.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_content_mismatch_rename_preview(paths: list[str]) -> dict[str, Any]:
        """Read-only: for 1-256 files, each one's content, its new name in the same folder
        (.m4a for MP4/AAC under .mp3; .mka for an audio-only .webm or .mkv while
        matroska_rename_to_mka is on) and whether it can be renamed now (never over an existing
        file; MPEG Layer II goes to library_mp2_in_mp3_preview); a confirmation_id."""

        return service.invoke("library.content_mismatch.rename.preview", {"paths": paths})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_content_mismatch_rename_execute(
        paths: list[str], confirmation_id: str
    ) -> dict[str, Any]:
        """Rename each ready file of an unchanged preview to its content's extension in one
        filename-only transaction (verified backup, journal, Undo); Plex playlist entries and
        user data follow; the files are scanned again as their real container."""

        return service.invoke(
            "library.content_mismatch.rename.execute",
            {"paths": paths, "confirmation_id": confirmation_id},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_content_mismatch_rename_undo(operation_id: str) -> dict[str, Any]:
        """Put the files of one content-mismatch rename back to their former names."""

        return service.invoke(
            "library.content_mismatch.rename.undo", {"operation_id": operation_id}
        )

    # 0.7.97 part B (ruling dj): MPEG Layer II audio under an .mp3 name.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_mp2_in_mp3_preview(paths: list[str]) -> dict[str, Any]:
        """Read-only: for 1-256 files, whether each is MPEG Layer II audio under an .mp3 name
        and what mp2_in_mp3_container does with it (convert to a real MP3 with libmp3lame, tags
        and cover kept; rename to .mp2; or report); a confirmation_id."""

        return service.invoke("library.mp2_in_mp3.preview", {"paths": paths})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_mp2_in_mp3_execute(paths: list[str], confirmation_id: str) -> dict[str, Any]:
        """Convert each ready file of an unchanged preview to a verified MPEG Layer III MP3 (the
        original kept in managed recovery), or rename it to .mp2 when it cannot be converted;
        journaled and undoable (library_mp2_in_mp3_undo). Best as a run."""

        return service.invoke(
            "library.mp2_in_mp3.execute", {"paths": paths, "confirmation_id": confirmation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_mp2_in_mp3_undo(
        conversion_ids: list[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Undo MP2 conversions: the original MPEG Layer II bytes come back from recovery (the
        MP3 goes there); a renamed file gets its .mp3 name back."""

        return service.invoke(
            "library.mp2_in_mp3.undo", _present(conversion_ids=conversion_ids, run_id=run_id)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_mp2_in_mp3_journal(run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        """Read-only: the MP2 conversion journal (entries, runs, interrupted entries)."""

        return service.invoke("library.mp2_in_mp3.journal", _present(run_id=run_id, limit=limit))

    # 0.8.1: MPEG audio in a RIFF/WAVE container under an .mp3 name.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_riff_wrapped_mp3_candidates(limit: int = 200, offset: int = 0) -> dict[str, Any]:
        """Read-only: the damaged-source files that are MPEG audio wrapped in RIFF/WAVE under an
        .mp3 name (ffmpeg refuses them), their layout and, under riff_wrapped_mp3_repair =
        offer, the library_riff_wrapped_mp3_preview offer."""

        return service.invoke(
            "library.riff_wrapped_mp3.candidates", _present(limit=limit, offset=offset)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_riff_wrapped_mp3_preview(paths: list[str]) -> dict[str, Any]:
        """Read-only: for 1-256 files, the lossless remux of a RIFF-wrapped MP3 into a plain MP3
        (frames copied byte for byte, tags carried, the original to managed recovery); a
        confirmation_id."""

        return service.invoke("library.riff_wrapped_mp3.preview", {"paths": paths})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_riff_wrapped_mp3_execute(paths: list[str], confirmation_id: str) -> dict[str, Any]:
        """Remux each ready file of an unchanged preview into a verified plain MP3 (same frames,
        duration and tags, a clean decode), the original kept in managed recovery; journaled and
        undoable (library_riff_wrapped_mp3_undo). Best as a run."""

        return service.invoke(
            "library.riff_wrapped_mp3.execute",
            {"paths": paths, "confirmation_id": confirmation_id},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_riff_wrapped_mp3_undo(
        repair_ids: list[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Undo RIFF-wrapped MP3 repairs: the original bytes come back from recovery (the
        remuxed MP3 goes there)."""

        return service.invoke(
            "library.riff_wrapped_mp3.undo", _present(repair_ids=repair_ids, run_id=run_id)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_riff_wrapped_mp3_journal(
        run_id: str | None = None, limit: int = 200
    ) -> dict[str, Any]:
        """Read-only: the RIFF-wrapped MP3 repair journal (entries, runs, interrupted)."""

        return service.invoke(
            "library.riff_wrapped_mp3.journal", _present(run_id=run_id, limit=limit)
        )

    # 0.8.1: album posters Plex no longer has.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_posters_audit(
        rating_keys: list[str] | None = None,
        statuses: list[str] | None = None,
        offset: int = 0,
        limit: int = 500,
        report: bool = False,
        classify: bool = True,
    ) -> dict[str, Any]:
        """Read-only: the library's album posters fetched (ok, missing: HTTP 404, none,
        unreadable) and the broken ones classified (repairable, covers_disagree,
        no_embedded_cover, misidentified, not_local) with their next steps; a page or a
        report."""

        return service.invoke(
            "plex.posters.audit",
            _present(
                rating_keys=rating_keys,
                statuses=statuses,
                offset=offset,
                limit=limit,
                report=report,
                classify=classify,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_posters_misidentified_audit(
        rating_keys: list[str] | None = None,
        offset: int = 0,
        limit: int = 500,
        report: bool = False,
    ) -> dict[str, Any]:
        """Read-only: albums whose Plex poster is missing and whose files embed no cover that
        look misidentified (placeholder tags, a folder artist the tags do not name; a folder in
        library_container_folders is never one), with library.deep_research on their paths."""

        return service.invoke(
            "plex.posters.misidentified.audit",
            _present(rating_keys=rating_keys, offset=offset, limit=limit, report=report),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_posters_repair_preview(rating_keys: list[str]) -> dict[str, Any]:
        """Read-only: for 1-500 albums whose poster is missing, the cover most of their tracks
        embed (for a reviewer) and the upload copy plan; a confirmation_id."""

        return service.invoke("plex.posters.repair.preview", {"rating_keys": rating_keys})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_posters_repair_execute(rating_keys: list[str], confirmation_id: str) -> dict[str, Any]:
        """Upload each album's cover of an unchanged preview to its current Plex item, fetch it
        back, retry once; journaled (REPAIRED, UNVERIFIED poster_not_applied, FAILED). Media
        files are never written."""

        return service.invoke(
            "plex.posters.repair.execute",
            {"rating_keys": rating_keys, "confirmation_id": confirmation_id},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def plex_posters_repair_undo(
        repair_ids: list[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Select the poster Plex had before a repair again where Plex still lists it."""

        return service.invoke(
            "plex.posters.repair.undo", _present(repair_ids=repair_ids, run_id=run_id)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def plex_posters_repair_journal(run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        """Read-only: the poster repair journal (entries, runs)."""

        return service.invoke("plex.posters.repair.journal", _present(run_id=run_id, limit=limit))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_approved_contradictions_audit(
        paths: list[str] | None = None, limit: int = 500, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: approved library copies (written by BeatNeat or Verified correct as is)
        whose album, edition or album-artist spelling contradicts the copy of the same recording
        (recording id or matching fingerprint) the album-choice rules choose, each with its reasons,
        current and proposed values and the deciding copy; copies research flagged for reopening
        too."""

        return service.invoke(
            "library.approved_contradictions.audit",
            _present(paths=paths, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_approved_placeholders_audit(
        paths: list[str] | None = None, limit: int = 500, offset: int = 0
    ) -> dict[str, Any]:
        """Read-only: approved library copies carrying a placeholder value (an empty or "[Standalone
        Recordings]" album, no album artist beside it, the date 1970-01-01), each with its reasons
        and current values; matching treats them as missing, never agreement."""

        return service.invoke(
            "library.approved_placeholders.audit",
            _present(paths=paths, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_spelling_splits_audit(
        paths: list[str] | None = None,
        source: str = "auto",
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only: written files whose album, album artist or artist differs from Plex's only by
        spelling (case, punctuation, quote/ellipsis/colon styles, diacritics, a leading "The",
        "&"/"and", numerals), by name form ("Nilsson" / "Harry Nilsson") or by credit
        (credit_differs: reported, never rewritten); source live (a plex.check of the paths), stored
        (the tranche jobs' Plex checks) or auto. Each item proposes the authoritative spelling."""

        return service.invoke(
            "library.spelling_splits.audit",
            _present(paths=paths, source=source, limit=limit, offset=offset),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_spelling_splits_rewrite_preview(
        paths: list[str] | None = None, source: str = "auto", limit: int = 500
    ) -> dict[str, Any]:
        """Read-only: bind the authoritative spellings of the named files (or every rewritable one
        up to limit) to their current files; returns a confirmation_id."""

        return service.invoke(
            "library.spelling_splits.rewrite.preview",
            _present(paths=paths, source=source, limit=limit),
        )

    @server.tool(annotations=ToolAnnotations(destructive_hint=True))
    def library_spelling_splits_rewrite_execute(
        confirmation_id: str,
        paths: list[str] | None = None,
        source: str = "auto",
        limit: int = 500,
        synchronize_plex: bool = True,
    ) -> dict[str, Any]:
        """Write the confirmed spellings: each file through review.approve_values and review.apply
        (backup, verification, journal; file name and folder kept). Credits are never rewritten; a
        file whose write would converge to another spelling is skipped."""

        return service.invoke(
            "library.spelling_splits.rewrite.execute",
            _present(
                confirmation_id=confirmation_id,
                paths=paths,
                source=source,
                limit=limit,
                synchronize_plex=synchronize_plex,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_approved_contradictions_rewrite_preview(
        paths: list[str] | None = None, limit: int = 500
    ) -> dict[str, Any]:
        """Read-only: the rewrites of the named contradicting approved copies (album, album artist
        and date of the deciding copy), bound to their files; returns a confirmation_id."""

        return service.invoke(
            "library.approved_contradictions.rewrite.preview",
            _present(paths=paths, limit=limit),
        )

    @server.tool(annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False))
    def library_approved_contradictions_rewrite_execute(
        confirmation_id: str,
        paths: list[str] | None = None,
        limit: int = 500,
        synchronize_plex: bool = True,
    ) -> dict[str, Any]:
        """Rewrite the confirmed contradicting approved copies: each as a reviewer approval of
        values written through review.apply, the file name and folder kept. Refused under
        approved_copy_contradictions = report_only."""

        return service.invoke(
            "library.approved_contradictions.rewrite.execute",
            _present(
                confirmation_id=confirmation_id,
                paths=paths,
                limit=limit,
                synchronize_plex=synchronize_plex,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_repair_truncated_frames_preview(paths: list[str]) -> dict[str, Any]:
        """List sources ending in a truncated final MPEG frame; returns a preview_id."""
        return service.preview_truncated_frame_repair([Path(item) for item in paths])

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, idempotent_hint=False, destructive_hint=True
        )
    )
    def audio_repair_truncated_frames_execute(paths: list[str], preview_id: str) -> dict[str, Any]:
        """Trim the previewed truncated final frames (verified; always undoable)."""
        return service.execute_truncated_frame_repair([Path(item) for item in paths], preview_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, idempotent_hint=False, destructive_hint=True
        )
    )
    def audio_repair_undo(operation_id: str) -> dict[str, Any]:
        """Restore one repaired file from its receipt's trimmed bytes (or its kept backup)."""
        return service.undo_truncated_frame_repair(operation_id)

    # 0.8.x (part D): lossless audio repairs.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_repair_duration_header_preview(
        paths: list[str], accept_uncertain_gaps: list[str] | None = None
    ) -> dict[str, Any]:
        """Preview repairs to 1-256 MP3s including headers, checksums, unplayed first frames
        and zero bytes between frames. Review the locations of damage. If audio may be missing,
        preview again with only the individually approved paths in accept_uncertain_gaps.
        Returns the planned repair and confirmation_id."""

        return service.invoke(
            "audio.repair_duration_header.preview",
            {"paths": paths, "accept_uncertain_gaps": accept_uncertain_gaps or []},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_repair_duration_header_execute(
        paths: list[str], confirmation_id: str, accept_uncertain_gaps: list[str] | None = None
    ) -> dict[str, Any]:
        """Apply the previewed MP3 repairs with the same accept_uncertain_gaps list.
        Both files must decode to identical PCM. The original goes to managed recovery
        for audio_lossless_repairs_undo. Best as a run."""

        return service.invoke(
            "audio.repair_duration_header.execute",
            {
                "paths": paths,
                "confirmation_id": confirmation_id,
                "accept_uncertain_gaps": accept_uncertain_gaps or [],
            },
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_rebuild_flac_preview(
        paths: list[str], accept_possible_loss: list[str] | None = None
    ) -> dict[str, Any]:
        """Read-only: for 1-256 FLACs, the structure findings, decode errors and samples the
        decoder already drops; the rebuild planned; a confirmation_id. A FLAC whose audio does not
        match its own checksum, or that has none, says needs_choice. Tell the person how many
        seconds are lost (plan.dropped_seconds) and ask about each such song, then preview again
        with only the accepted paths in accept_possible_loss. Never automatic."""

        return service.invoke(
            "audio.rebuild_flac.preview",
            _present(paths=paths, accept_possible_loss=accept_possible_loss),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_rebuild_flac_execute(
        paths: list[str], confirmation_id: str, accept_possible_loss: list[str] | None = None
    ) -> dict[str, Any]:
        """Rebuild the previewed FLACs (same rate, depth, channels and decoded audio; comments and
        pictures kept) with the same accept_possible_loss list, the original in managed recovery;
        undoable. Best as a run."""

        return service.invoke(
            "audio.rebuild_flac.execute",
            _present(
                paths=paths,
                confirmation_id=confirmation_id,
                accept_possible_loss=accept_possible_loss,
            ),
        )

    # 0.8.63: an MP4 whose media-data size counts more than the file holds.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_repair_mp4_container_preview(paths: list[str]) -> dict[str, Any]:
        """Read-only: for 1-256 MP4/M4A files, whether the media-data size counts more than the
        file holds while every audio sample is inside it (a truncated copy is refused); the
        declared and corrected sizes; a confirmation_id."""

        return service.invoke("audio.repair_mp4_container.preview", {"paths": paths})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_repair_mp4_container_execute(
        paths: list[str], confirmation_id: str
    ) -> dict[str, Any]:
        """Correct the previewed files' media-data size (only that field changes; every sample,
        tag and cover kept, the decoded audio verified identical), the original in managed
        recovery; undoable. Best as a run."""

        return service.invoke(
            "audio.repair_mp4_container.execute",
            {"paths": paths, "confirmation_id": confirmation_id},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_repair_files_preview(
        paths: list[str],
        repairs: list[str] | None = None,
        accept_possible_loss: list[str] | None = None,
    ) -> dict[str, Any]:
        """Read-only: the repairs selected songs need, in the order they would run: a cut-short
        last MP3 frame, a wrong MP3 playing-time header, a damaged FLAC, a wrong MP4 size field.
        Explicitly include hidden_songs in repairs to check the Windows Hidden mark. Ask which
        songs to make visible. Preview just those paths again before executing.
        A song that may lose audio, or a FLAC whose audio does not match its own checksum, says
        needs_choice. Ask the person about each such song, then preview again with only the accepted
        paths in accept_possible_loss. Returns a confirmation_id."""

        return service.invoke(
            "audio.repair_files.preview",
            _present(paths=paths, repairs=repairs, accept_possible_loss=accept_possible_loss),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_repair_files_execute(
        paths: list[str],
        confirmation_id: str,
        repairs: list[str] | None = None,
        accept_possible_loss: list[str] | None = None,
    ) -> dict[str, Any]:
        """Repair the previewed songs with the same repairs and accept_possible_loss as the
        preview. Each repair keeps its own backup. Pass the result's undo arguments to
        audio_repair_files_undo to go back. Best as a run."""

        return service.invoke(
            "audio.repair_files.execute",
            _present(
                paths=paths,
                confirmation_id=confirmation_id,
                repairs=repairs,
                accept_possible_loss=accept_possible_loss,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=True
        )
    )
    def audio_repair_files_undo(operation_ids: list[str]) -> dict[str, Any]:
        """Undo the named audio repairs by receipt, newest first. A repair already undone is
        skipped; a song that changed since stays as it is, with the reason."""

        return service.invoke("audio.repair_files.undo", {"operation_ids": operation_ids})

    # 0.8.x (unreleased; part Y): files BeatNeat cannot read.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_unreadable_list(
        paths: list[str] | None = None,
        kinds: list[
            Literal[
                "drm_protected",
                "audio_all_zero",
                "not_audio",
                "mostly_undecodable",
                "damaged_frames",
            ]
        ]
        | None = None,
        limit: int = 100,
        offset: int = 0,
        check_backups: bool = False,
    ) -> dict[str, Any]:
        """Read-only: the Library files whose audio BeatNeat cannot read, each with its kind
        (drm_protected, audio_all_zero, not_audio, mostly_undecodable, damaged_frames), its
        readable copies (same artist and title, a ready fingerprint), whether its name agrees with
        its tags, and with check_backups whether a backup copy decodes better (replace, not
        remove); outdated_failures counts the failures an older fingerprint engine made."""

        return service.invoke(
            "library.unreadable.list",
            _present(
                paths=paths,
                kinds=kinds,
                limit=limit,
                offset=offset,
                check_backups=check_backups or None,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_unreadable_recycle_preview(
        paths: list[str],
        copies: dict[str, str] | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
    ) -> dict[str, Any]:
        """Read-only: which of 1-256 unreadable files can be removed recoverably (a confirmed
        readable copy, the name agreeing with the tags, no backup that decodes better), each
        refusal with its reason, the planned Plex user-data carry and a confirmation_id. copies
        maps a file to one of its listed readable copies. The confirmation binds each companion
        included for recovery and each affected playlist. When playlist_choice_required is true,
        choose use_recovery or leave_playlists and request a fresh preview."""

        return service.invoke(
            "library.unreadable.recycle.preview",
            _present(paths=paths, copies=copies, playlist_removal_choice=playlist_removal_choice),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_unreadable_recycle_execute(
        paths: list[str],
        confirmation_id: str,
        copies: dict[str, str] | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Remove the previewed unreadable files recoverably (Recycle Bin, or managed recovery
        for network files; never permanent) after carrying their Plex ratings, plays,
        collections, labels and playlist entries to their readable copies. Restorable with
        library.recovery.restore (run_ids [run_id]), which also restores their verified
        companion backups and local playlists from managed recovery. Supply the same
        playlist_removal_choice as in preview. Best as a run."""

        return service.invoke(
            "library.unreadable.recycle.execute",
            _present(
                paths=paths,
                confirmation_id=confirmation_id,
                copies=copies,
                playlist_exception_confirmation_id=playlist_exception_confirmation_id,
                playlist_removal_choice=playlist_removal_choice,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_replace_from_backup_preview(paths: list[str]) -> dict[str, Any]:
        """Read-only: for 1-256 MP3/FLAC files, their copies in the mirror folders
        (genre_restore_mirror_roots), decoded and compared (same recording, fewer errors); the
        copy chosen; a confirmation_id. Never automatic."""

        return service.invoke("audio.replace_from_backup.preview", {"paths": paths})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_replace_from_backup_execute(paths: list[str], confirmation_id: str) -> dict[str, Any]:
        """Give the previewed files their chosen copy's audio under their own tags, verified by
        decoding; the original in managed recovery; undoable. Best as a run."""

        return service.invoke(
            "audio.replace_from_backup.execute",
            {"paths": paths, "confirmation_id": confirmation_id},
        )

    # 0.9.1: silence or another song's audio cut off a song's start or end.
    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_trim_preview(requests: list[dict[str, Any]]) -> dict[str, Any]:
        """Read-only: what trimming the start and end of songs removes (silence, or another
        song on a radio recording), the new length, the tags dropped because they measured the
        whole old audio, or the plain reason a file is refused; a confirmation_id. Each request:
        path, size_bytes, modified_time_ns, sample_rate, total_samples, keep_from, keep_to
        (samples), start_reason and end_reason (silence, previous_song, next_song). MP3, FLAC,
        WAV and AIFF. Never automatic."""

        return service.invoke("audio.trim.preview", {"requests": requests})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_trim_execute(requests: list[dict[str, Any]], confirmation_id: str) -> dict[str, Any]:
        """Trim the previewed songs: an MP3's kept frames stay byte for byte, lossless files are
        cut to the sample, both files are decoded and compared, tags and pictures stay. The
        original goes to managed recovery for audio_trim_undo; the path stays the same. Best as a
        run."""

        return service.invoke(
            "audio.trim.execute", {"requests": requests, "confirmation_id": confirmation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_trim_undo(
        repair_ids: list[str] | None = None,
        run_id: str | None = None,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        """Undo trims (by their ids, a run, or one operation_id): the originals come back from
        recovery and the trimmed songs go there."""

        return service.invoke(
            "audio.trim.undo",
            _present(repair_ids=repair_ids, run_id=run_id, operation_id=operation_id),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def audio_lossless_repairs_undo(
        repair_ids: list[str] | None = None,
        run_id: str | None = None,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        """Undo duration-header repairs, FLAC rebuilds and backup replacements (by repair ids, a
        run, or one repair's operation_id): the originals come back from recovery (the repaired
        files go there)."""

        return service.invoke(
            "audio.lossless_repairs.undo",
            _present(repair_ids=repair_ids, run_id=run_id, operation_id=operation_id),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def audio_lossless_repairs_journal(
        run_id: str | None = None, limit: int = 200, before: int | None = None
    ) -> dict[str, Any]:
        """Read-only: the lossless audio repair journal (entries with their kind, runs,
        interrupted entries). Pass next_before as before for the next page."""

        return service.invoke(
            "audio.lossless_repairs.journal", _present(run_id=run_id, limit=limit, before=before)
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_source_recovery_review(paths: list[str]) -> dict[str, Any]:
        """Classify exact source health and verified-backup evidence without restoring bytes."""

        return service.source_recovery_review([Path(item) for item in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_written_twins_lookup(paths: list[str]) -> dict[str, Any]:
        """Name each file's byte-identical written twin and the values written to it."""

        return service.lookup_written_twins([Path(item) for item in paths])

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
    def library_process(
        paths: list[str],
        wait_for_provider_recovery: bool = True,
        provider_recovery_seconds: float = 300.0,
    ) -> dict[str, Any]:
        """Process exact paths through three bounded rolling read/research lanes.

        A queued path starts as soon as one lane frees; shared quotas and restart checkpoints
        preserve safe concurrency.
        """
        return service.process_library(
            [Path(item) for item in paths],
            **_provider_recovery_arguments(
                {
                    "wait_for_provider_recovery": wait_for_provider_recovery,
                    "provider_recovery_seconds": provider_recovery_seconds,
                }
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_full_auto_plan(
        paths: list[str],
        naming_template: str | None = None,
        path_update_mode: Literal["standardized", "keep_current"] | None = None,
        artwork_choices: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Dry-run plan of Full Auto for selected tracks, with no write.

        For each track: tier (strong, moderate, hidden, none), route (full, album, catalog,
        identity, replay, refresh, manual, reviewer, written_twin, discogs_proof, credit_model,
        hold, settle, source_health, write_refused), expected_outcome, hold (reason, message),
        fields (write: current and planned values; lock), candidate and release, album_artist,
        filename, cover (embed, discover, keep, none) and hold_cover. Decided by Full Auto's own
        code in a database rehearsal that is rolled back; provisional when research is due first,
        the file changed since inventory or a Plex fast path applies.
        ``album_years`` can explain a shared folder or an omitted release label.
        """
        options: dict[str, Any] = (
            {} if artwork_choices is None else {"artwork_choices": artwork_choices}
        )
        return service.plan_full_auto(
            [Path(item) for item in paths],
            naming_template=naming_template,
            path_update_mode=path_update_mode,
            **options,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_tranche_preview(
        items: list[dict[str, Any]], name: str | None = None, retry_refused: bool = False
    ) -> dict[str, Any]:
        """Validate a reviewed tranche's decisions document; no write.

        ``items``: [{path, decision (automatic, candidate, values, frames_only, keep, hold),
        release_id or candidate_id, recording_id, values, locks, note, cover, sha256, pilot,
        label}]. Returns the resolved tracks, problems, the pilot, the internal batches, the bound
        settings and the confirmation_id library_tranche_execute needs. ``retry_refused`` plans the
        writes with the standing refusals taken in again (listed as standing_refusals).
        """
        return service.preview_tranche(items, name=name, retry_refused=retry_refused)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_tranche_execute(
        items: list[dict[str, Any]] | None = None,
        confirmation_id: str | None = None,
        tranche_id: str | None = None,
        name: str | None = None,
        continue_after_gate: bool = False,
        stop_after_pilot: bool = False,
        retry_refused: bool = False,
    ) -> dict[str, Any]:
        """Run (or resume, by tranche_id) a tranche job end to end: freeze, pilot decisions and
        write, verification and gate, the rest in internal Full Auto batches, Plex, finish,
        unwritten check, one receipt. Long: prefer operations_runs_submit. retry_refused takes the
        standing refusals in again (the preview binds it)."""
        return service.execute_tranche(
            items,
            confirmation_id=confirmation_id,
            tranche_id=tranche_id,
            name=name,
            continue_after_gate=continue_after_gate,
            stop_after_pilot=stop_after_pilot,
            retry_refused=retry_refused,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_tranche_get(
        tranche_id: str,
        items_offset: int = 0,
        items_limit: int = 100,
        state: str | None = None,
    ) -> dict[str, Any]:
        """One tranche job: status, steps, a page of items with their results, and the receipt once
        completed."""
        return service.get_tranche(
            tranche_id, items_offset=items_offset, items_limit=items_limit, state=state
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_tranche_list(
        status: str | None = None, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """Tranche jobs newest first."""
        return service.list_tranches(status=status, limit=limit, offset=offset)

    # 0.7.96 part C (A4): the tool alone against a tranche's review.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_tranche_accuracy(
        tranche_id: str,
        plan: dict[str, Any] | None = None,
        plan_run_id: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """A tranche job's reviewed decisions against a library.full_auto.plan made before the
        review (plan, or plan_run_id): the tool-alone share and the disagreements by category."""
        return service.tranche_accuracy(tranche_id, plan=plan, plan_run_id=plan_run_id, limit=limit)

    # 0.7.96 part C (A5): the decided rows a changed ruling affects.
    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_ruling_impact_preview(
        setting: str | None = None,
        value: Any = None,
        question: str | None = None,
        decided_by: str | None = None,
        limit: int = 500,
    ) -> dict[str, Any]:
        """The decided rows of every tranche job that depend on a setting (a curation rule's
        setting key, with the value about to be chosen), an open question or a deciding copy, and
        a follow-up tranche document of them."""
        return service.preview_ruling_impact(
            setting=setting,
            value=value,
            value_given=value is not None,
            question=question,
            decided_by=None if decided_by is None else Path(decided_by),
            limit=limit,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_full_auto_preview(
        paths: list[str],
        naming_template: str | None = None,
        path_update_mode: Literal["standardized", "keep_current"] | None = None,
        artwork_choices: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Preview Full Auto using saved naming settings unless explicitly overridden.

        preview.companion_moves binds exact source and destination paths for companion files.
        preview.cue_sheet_holds lists paths kept under full_auto_cue_sheets (default review).
        ``album_years`` can explain a shared folder or an omitted release label.
        ``artwork_choices`` optionally maps a path to a reviewed cover ``{"provider_key",
        "image_id"}`` or ``{"keep_current": true}``. A reviewed cover may also carry its reviewed
        ``image_url`` (allowed artwork host) and ``sha256``: Full Auto fetches and verifies it when
        no discovery offers the image any more. A path may map to a reviewer-chosen image:
        ``{"image_path": ...}`` (a local or UNC JPEG/PNG file; the preview binds its SHA-256) or
        ``{"image_url": ...}`` (a trusted provider's HTTPS image, optionally with ``provider_key``),
        each with an optional ``sha256``. A reviewed cover is embedded on a kept album that already
        has a cover too; ``{"keep_current": true}`` keeps the file's cover. A reviewed cover with
        ``image_url`` and ``sha256`` may carry the viewed image's ``perceptual_hash``; with
        full_auto_reviewed_cover_store the preview fetches and checks those covers now and keeps the
        accepted bytes (``reviewed_cover_store``).
        """
        options: dict[str, Any] = (
            {} if artwork_choices is None else {"artwork_choices": artwork_choices}
        )
        return service.preview_full_auto(
            [Path(item) for item in paths],
            naming_template=naming_template,
            path_update_mode=path_update_mode,
            **options,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_full_auto_execute(
        paths: list[str],
        confirmation_id: str,
        naming_template: str | None = None,
        path_update_mode: Literal["standardized", "keep_current"] | None = None,
        artwork_choices: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Process exactly the previewed batch, filename policy and reviewed artwork choices.

        Review any companion_review paths and confirm a fresh preview for those songs.
        A cue_sheet_hold keeps the current path while allowing in-place tags.
        ``album_years`` can explain a shared folder or an omitted release label.

        A reviewed cover offered to this track's or a same-album batch track's pre-review is
        embedded; items report artwork_choice_checks when none offers it, and filename_collision
        when another file holds the standardized name. A reviewer-chosen image_path or image_url is
        embedded as named (artwork_choice_source image_path or image_url); an image file changed
        since the preview is refused. A reviewed cover also replaces the cover of a kept album
        (artwork_choice_replaced_current), and a reviewed cover that is not embedded is reported per
        item (artwork_choice_not_applied, artwork_choice_not_applied_reason and _message; it
        requires attention) and counted (artwork_choice_not_applied_count and _paths). A reviewed
        cover that is already the embedded front cover byte for byte is not written again
        (artwork_choice_already_embedded); an approved album change whose cover could not be fetched
        reports album_deferred, album_deferred_fields and proposed.not_written, requires attention
        and is counted (album_change_deferred_count and _paths); a reviewed cover wins over a
        verified Apple collection's own cover. A held track's reviewed cover is embedded as a
        cover-only write (artwork_embedded_on_hold, artwork_embedded_on_hold_count; setting
        full_auto_reviewed_cover_on_held_tracks), its tags and hold unchanged; exclusions report
        artwork_choice_not_applied_reason track_held_excluded. A reviewed cover that cannot be
        obtained leaves the album and tags written and a cover-only retry pending
        (cover_retry_pending; artwork_cover_retries_*); a Various Artists original whose tags equal
        its candidate's release is verified_as_is; a chart/promo compilation album, its generic
        sleeve or an unproven single-as-album is held (compilation_album_automatic,
        compilation_sleeve_kept, single_as_album_unproven). With full_auto_store_graphic_cover hold,
        a track whose best cover is a store graphic is held whole before Full Auto's own approval,
        nothing written (outcome store_graphic_cover_held, proposed.not_written,
        store_graphic_cover_held_count); hold_cover writes the tags and holds the cover; an album
        change that keeps the previous album's cover because of the setting is flagged artwork_stale
        (full_auto_store_graphic_album_change).
        """
        options: dict[str, Any] = (
            {} if artwork_choices is None else {"artwork_choices": artwork_choices}
        )
        return service.execute_full_auto(
            [Path(item) for item in paths],
            confirmation_id=confirmation_id,
            naming_template=naming_template,
            path_update_mode=path_update_mode,
            **options,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_full_auto_item_undo_preview(
        metadata_operation_id: str | None = None,
        filename_operation_id: str | None = None,
        artwork_operation_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Preview verified restoration of one completed Full Auto queue item."""
        return service.preview_full_auto_item_undo(
            metadata_operation_id=metadata_operation_id,
            filename_operation_id=filename_operation_id,
            artwork_operation_ids=artwork_operation_ids or [],
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_full_auto_item_undo_execute(
        confirmation_id: str,
        metadata_operation_id: str | None = None,
        filename_operation_id: str | None = None,
        artwork_operation_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Restore one exact Full Auto item without cancelling the surrounding client queue."""
        return service.execute_full_auto_item_undo(
            metadata_operation_id=metadata_operation_id,
            filename_operation_id=filename_operation_id,
            artwork_operation_ids=artwork_operation_ids or [],
            confirmation_id=confirmation_id,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_full_auto_album_undo_preview(group_id: str) -> dict[str, Any]:
        """Preview Undo for one exact completed Full Auto album move."""
        return service.preview_full_auto_album_undo(group_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_full_auto_album_undo_execute(group_id: str, confirmation_id: str) -> dict[str, Any]:
        """Restore the confirmed tracks and companions in reverse move order."""
        return service.execute_full_auto_album_undo(group_id, confirmation_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_rename_batch_preview(selected_paths: list[str] | None = None) -> dict[str, Any]:
        """Preview the saved naming pattern across every Library folder as a run.

        Read its result and page through library_rename_batch_items before confirming.
        This changes no songs. Use selected_paths to preview complete selected albums.
        """
        return service.invoke(
            "library.rename.batch.preview",
            {} if selected_paths is None else {"selected_paths": selected_paths},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def library_rename_batch_items(
        preview_id: RenameBatchID,
        kind: RenameBatchKind = "all",
        offset: RenameBatchOffset = 0,
        limit: RenameBatchLimit = 100,
    ) -> dict[str, Any]:
        """Read one page of songs, playlists or warnings from the whole-library preview."""
        return service.invoke(
            "library.rename.batch.items",
            {"preview_id": preview_id, "kind": kind, "offset": offset, "limit": limit},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_rename_batch_execute(
        confirmation_id: RenameBatchID, keep_copies: StrictBool = False
    ) -> dict[str, Any]:
        """Rename the confirmed library one album at a time. Confirm the copy choice first.

        Use confirmation_id for the previewed mix of moves and required copies.
        To copy every moving song, pass copy_confirmation_id as confirmation_id with
        keep_copies true. Either choice consumes the whole preview. Undo works by album.
        """
        return service.invoke(
            "library.rename.batch.execute",
            {"confirmation_id": confirmation_id, "keep_copies": keep_copies},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_rename_preview(
        paths: list[str],
        over_long_only: bool = False,
        move_folder_rest: bool | Literal["own"] | None = None,
    ) -> dict[str, Any]:
        """Preview renames and exact companion moves, skipping conflicting destinations.

        The preview normalizes legacy track positions. An album gets a new folder, such as one
        with its year, only when all its songs are in ``paths``; ``kept_album_folders`` names
        the albums that keep theirs and why, ``album_years`` those that get the year most of
        their songs carry, or none, and why. For edition and release type, ``album_years``
        may also include a ``release_note`` and a ``message`` about a shared folder or
        an omitted label. ``moving_along`` names the other files, such as
        scans and logs, that go along with a whole album, and ``staying_files`` those that stay
        and why.

        ``over_long_only``: rename only the files whose current path is too long to write.
        ``move_folder_rest``: whether these other files go along; omit it to follow the setting,
        and give execute the same value. True also takes them from a folder that doesn't look like
        one album's own. Show the person that folder and its list first. "own": only from clear
        ones, whatever the setting says.
        """
        return service.preview_filename_rename(
            [Path(item) for item in paths],
            over_long_only=over_long_only,
            move_folder_rest=move_folder_rest,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_rename_execute(
        paths: list[str],
        confirmation_id: str,
        over_long_only: bool = False,
        playlist_exception_confirmation_id: str | None = None,
        navidrome_unread: Literal["leave", "move"] = "leave",
        move_folder_rest: bool | Literal["own"] | None = None,
    ) -> dict[str, Any]:
        """Execute a confirmed rename and its listed companion moves or image copies.

        move_folder_rest: as previewed. moved_along says what became of an album's other files.
        navidrome_unread: move also moves songs whose new tags Navidrome hasn't read yet."""
        return service.execute_filename_rename(
            [Path(item) for item in paths],
            confirmation_id=confirmation_id,
            over_long_only=over_long_only,
            playlist_exception_confirmation_id=playlist_exception_confirmation_id,
            navidrome_unread=navidrome_unread,
            move_folder_rest=move_folder_rest,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_rename_undo(operation_id: str) -> dict[str, Any]:
        """Restore original audio and companion paths from a committed rename."""
        return service.undo_filename_rename(operation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_rename_undo_preview(operation_id: str) -> dict[str, Any]:
        """Show the earlier names and lyrics that cannot follow."""
        return service.invoke("library.rename.undo.preview", {"operation_id": operation_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_delete_preview(
        paths: list[str], playlist_removal_choice: PlaylistRemovalChoice | None = None
    ) -> dict[str, Any]:
        """Preview exact inventory paths and orphaned companions for recoverable removal."""

        return service.preview_library_delete(
            [Path(item) for item in paths], playlist_removal_choice=playlist_removal_choice
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_delete_execute(
        paths: list[str],
        confirmation_id: str,
        successor_paths: dict[str, str] | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Move an unchanged preview and its verified companions to recoverable storage.

        ``successor_paths`` (removed file -> the file that keeps its place, such as the kept
        duplicate) carries the removed files' Plex playlist entries to that file.
        """

        return service.execute_library_delete(
            [Path(item) for item in paths],
            confirmation_id=confirmation_id,
            playlist_removal_choice=playlist_removal_choice,
            playlist_exception_confirmation_id=playlist_exception_confirmation_id,
            successor_paths={
                Path(source): Path(target) for source, target in (successor_paths or {}).items()
            },
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_sound_plan(request: SoundRequest) -> dict[str, Any]:
        """Count the songs for a chain of sound steps and estimate its time and room.

        ``out_of_reach_count`` songs are in no other number: the last scan could not reach them."""
        return service.invoke("library.sound.plan", {"request": request.document()})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_sound_check(
        request: SoundRequest, readings_from: str | None = None
    ) -> dict[str, Any]:
        """Start a run that reads the songs and plans the steps for each one. Nothing is written.

        ``readings_from`` names an earlier check whose readings are used again."""
        return service.invoke(
            "library.sound.check",
            {"request": request.document(), "readings_from": readings_from},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_sound_rows(
        check_run_id: str,
        offset: int = 0,
        limit: int = 100,
        status: Literal["ready", "copy", "unneeded", "held", "refused"] | None = None,
        after: int = 0,
    ) -> dict[str, Any]:
        """List the songs of a sound check, also while it runs. Pass ``next_after`` of one page
        as ``after`` for the next: that skips no song when some were written in between."""
        return service.invoke(
            "library.sound.rows",
            {
                "check_run_id": check_run_id,
                "offset": offset,
                "after": after,
                "limit": limit,
                "status": status,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_sound_preview(
        check_run_id: str, chosen: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Keep the chosen songs of a sound check for one confirmed write.

        ``chosen`` maps the wanted paths to the ``change`` listed for each; without it every song
        that is ready or copied is taken."""
        return service.invoke(
            "library.sound.preview", {"check_run_id": check_run_id, "chosen": chosen}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_sound_execute(
        confirmation_id: str, playlist_exception_confirmation_id: str | None = None
    ) -> dict[str, Any]:
        """Start an operation run that writes the confirmed songs."""
        return service.invoke(
            "library.sound.execute",
            {
                "confirmation_id": confirmation_id,
                "playlist_exception_confirmation_id": playlist_exception_confirmation_id,
            },
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_sound_undo(
        run_id: str | None = None, operation_ids: list[str] | None = None
    ) -> dict[str, Any]:
        """Put a whole sound write back by its ``run_id``, or single songs of its result."""
        return service.invoke(
            "library.sound.undo", {"run_id": run_id, "operation_ids": operation_ids or []}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_sound_copies_update(originals: list[str] | None = None) -> dict[str, Any]:
        """Start an operation run that gives copies the tags their originals have now."""
        return service.invoke("library.sound.copies.update", {"originals": originals})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_sound_recipes() -> dict[str, Any]:
        """List the saved recipes of the Sound workshop."""
        return service.invoke("library.sound.recipes", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_sound_recipes_save(recipe: SoundRecipeInput) -> dict[str, Any]:
        """Save a recipe, or change the one with its ``id``."""
        return service.invoke(
            "library.sound.recipes.save", {"recipe": recipe.model_dump(mode="json")}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_sound_recipes_delete(recipe_id: str) -> dict[str, Any]:
        """Delete a saved recipe. Files that were made with it stay as they are."""
        return service.invoke("library.sound.recipes.delete", {"recipe_id": recipe_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_split_album_find(folder: str | None = None) -> dict[str, Any]:
        """Start a run that looks for albums in one long FLAC or WAV with a cue sheet."""
        return service.invoke("library.split_album.find", {"folder": folder})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_split_album_preview(
        path: str,
        sheet: str | None = None,
        encoding: str | None = None,
        folder: str | None = None,
        album: SplitAlbumValues | None = None,
        songs: list[SplitAlbumSong] | None = None,
        move_original: bool = False,
        separate_intro: bool = False,
    ) -> dict[str, Any]:
        """Show the songs of an album in one file, and keep exactly them for one confirmed write.

        Set separate_intro to make sound before the first song a separate song numbered 0.
        Show the last song's ``note`` if present. It does not block the split.
        When ``encoding`` says ``sure`` false, show the person the titles before going on.
        ``move_original`` moves the big file to recovery afterwards: only when the person asks."""
        request = SplitAlbumPreviewRequest(
            path=Path(path),
            sheet=sheet,
            encoding=encoding,
            folder=None if folder is None else Path(folder),
            album=album or SplitAlbumValues(),
            songs=tuple(songs or ()),
            move_original=move_original,
            separate_intro=separate_intro,
        )
        return service.invoke(
            "library.split_album.preview", request.model_dump(mode="json", exclude_defaults=True)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_split_album_execute(confirmation_id: str) -> dict[str, Any]:
        """Start an operation run that writes the confirmed songs, all or none."""
        return service.invoke("library.split_album.execute", {"confirmation_id": confirmation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_split_album_undo(run_id: str) -> dict[str, Any]:
        """Start an operation run that undoes the split of an album by its ``split_run_id``."""
        return service.invoke("library.split_album.undo", {"run_id": run_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_convert_formats_plan(request: FormatConversionRequest) -> dict[str, Any]:
        """Count the selected scope before previewing a conversion."""
        return service.invoke(
            "library.convert_formats.plan", {"request": request.model_dump(mode="json")}
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_convert_formats_preview(request: FormatConversionRequest) -> dict[str, Any]:
        """Bind the conversion, including copied tags, front cover and omitted fields."""
        return service.invoke(
            "library.convert_formats.preview", {"request": request.model_dump(mode="json")}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_convert_formats_execute(
        confirmation_id: str, playlist_exception_confirmation_id: str | None = None
    ) -> dict[str, Any]:
        """Start an operation run for the confirmed conversion."""
        return service.invoke(
            "library.convert_formats.execute",
            {
                "confirmation_id": confirmation_id,
                "playlist_exception_confirmation_id": playlist_exception_confirmation_id,
            },
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_convert_formats_runs(limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """List conversion operation runs."""
        return service.invoke("library.convert_formats.runs", {"limit": limit, "offset": offset})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_convert_formats_undo(operation_id: str) -> dict[str, Any]:
        """Move the verified output to recovery and restore the original if replaced."""
        return service.invoke("library.convert_formats.undo", {"operation_id": operation_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def library_leveling_plan(request: LevelingRequest) -> dict[str, Any]:
        """Count the selected leveling scope.

        ``out_of_reach_count`` songs are in no other number: the last scan could not reach them."""
        return service.invoke(
            "library.leveling.plan", {"request": request.model_dump(mode="json", exclude_none=True)}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_leveling_measure(request: LevelingRequest) -> dict[str, Any]:
        """Start a resumable full-track loudness measurement."""
        return service.invoke(
            "library.leveling.measure",
            {"request": request.model_dump(mode="json", exclude_none=True)},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def library_leveling_preview(
        measurement_run_id: Annotated[str, Field(min_length=32, max_length=32)],
        method: LevelingMethod | None = None,
        mode: LevelingMode | None = None,
        target_lufs: LevelingTarget | None = None,
        missing_only: bool | None = None,
        chosen: Annotated[dict[str, str], Field(min_length=1)] | None = None,
    ) -> dict[str, Any]:
        """Return the exact changes and one-use confirmation for a completed measurement.

        ``method``, ``mode`` and ``target_lufs`` use the same measurement for another choice.
        ``missing_only`` leaves out tracks that have loudness tags.
        ``chosen`` maps the wanted paths to the ``change`` that this tool listed for each."""
        request = LevelingPreview(
            measurement_run_id=measurement_run_id,
            method=method,
            mode=mode,
            target_lufs=target_lufs,
            missing_only=missing_only,
            chosen=chosen,
        )
        return service.invoke(
            "library.leveling.preview", request.model_dump(mode="json", exclude_none=True)
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_leveling_execute(
        confirmation_id: Annotated[str, Field(min_length=64, max_length=64)],
    ) -> dict[str, Any]:
        """Start an operation run for the confirmed leveling plan."""
        return service.invoke("library.leveling.execute", {"confirmation_id": confirmation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_leveling_undo(
        operation_id: Annotated[str, Field(min_length=32, max_length=32)],
    ) -> dict[str, Any]:
        """Restore the verified original for a completed leveling write."""
        return service.invoke("library.leveling.undo", {"operation_id": operation_id})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_convert_lossless_candidates(
        roots: list[str] | None = None, limit: int = 1_000, recursive: bool = True
    ) -> dict[str, Any]:
        """List WAV/SHN files under folders (default: the saved scan roots); read-only."""
        return service.lossless_conversion_candidates(
            None if not roots else [Path(item) for item in roots],
            limit=limit,
            recursive=recursive,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_convert_lossless_preview(paths: list[str]) -> dict[str, Any]:
        """Preview WAV/SHN to FLAC for 1-256 files with copied tags, cover and omissions."""
        return service.preview_lossless_conversion([Path(item) for item in paths])

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_convert_lossless_execute(
        paths: list[str],
        confirmation_id: str,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Convert the unchanged preview; with replace on, originals move to managed recovery."""
        return service.execute_lossless_conversion(
            [Path(item) for item in paths],
            confirmation_id=confirmation_id,
            playlist_exception_confirmation_id=playlist_exception_confirmation_id,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_convert_lossless_undo(operation_id: str) -> dict[str, Any]:
        """Restore one conversion's original from recovery and move its FLAC to recovery."""
        return service.undo_lossless_conversion(operation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_convert_lossless_history(limit: int = 100) -> dict[str, Any]:
        """Recent conversions with their journaled state and Undo availability."""
        return service.lossless_conversion_history(limit=limit)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def duplicates_list(
        limit: int = 100,
        offset: int = 0,
        member_limit: int = 256,
        sort_column: int = 0,
        descending: bool = True,
    ) -> dict[str, Any]:
        """List fingerprint duplicate groups with explainable keep scores.

        ``member_limit`` bounds each group's members; ``sort_column`` (0-4) and ``descending`` order
        the groups as on GET /v1/duplicates.
        """
        return service.list_duplicates(
            limit=limit,
            offset=offset,
            member_limit=member_limit,
            sort_column=sort_column,
            descending=descending,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def duplicates_verify(
        fingerprint_digest: str = "", paths: list[str] | None = None
    ) -> dict[str, Any]:
        """Verify one duplicate candidate group with exact SHA-256 evidence, or two or more
        named Library files (paths, e.g. the copies of one library.duplicates.audit group)."""
        return service.verify_duplicates(
            fingerprint_digest or None,
            paths=None if not paths else [Path(path) for path in paths],
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def duplicates_recycle_preview(
        fingerprint_digest: str,
        path: str,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
    ) -> dict[str, Any]:
        """Preview a duplicate removal and its local playlist edits before confirming."""
        return service.preview_duplicate_recycle(
            fingerprint_digest, Path(path), playlist_removal_choice=playlist_removal_choice
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def duplicates_recycle_execute(
        fingerprint_digest: str,
        path: str,
        confirmation_id: str,
        playlist_successor: str | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
    ) -> dict[str, Any]:
        """Move one duplicate only when its current preview ID is confirmed.

        Its Plex playlist entries go to ``playlist_successor``, by default the group's best
        remaining copy.
        """
        return service.execute_duplicate_recycle(
            fingerprint_digest,
            Path(path),
            confirmation_id=confirmation_id,
            playlist_successor=None if playlist_successor is None else Path(playlist_successor),
            playlist_removal_choice=playlist_removal_choice,
            playlist_exception_confirmation_id=playlist_exception_confirmation_id,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def duplicates_auto_deduplicate_preview(limit: int = 100) -> dict[str, Any]:
        """Preview recoverable score-based removal across current duplicate groups."""
        return service.preview_auto_deduplicate(limit=limit)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def duplicates_auto_deduplicate_execute(
        confirmation_id: str, limit: int = 100
    ) -> dict[str, Any]:
        """Execute the unchanged all-groups plan only with its exact confirmation ID."""
        return service.execute_auto_deduplicate(
            confirmation_id=confirmation_id,
            limit=limit,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def duplicates_restore(operation_id: str) -> dict[str, Any]:
        """Restore a durable managed-recovery operation by exact operation ID."""
        return service.restore_duplicate(operation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def history_list(limit: int = 100) -> dict[str, Any]:
        """List decisions and every persisted transaction/activity stream."""
        return service.history(limit=limit)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def history_activity(
        limit: int = 200, filter: str = "everything", query: str | None = None
    ) -> dict[str, Any]:
        """Read-only: what the desktop's Activity shows, newest first, one row per thing done
        (a transaction, a batch, a run of writes, a group of decisions, a scan), with the Undo
        operation of a row that one reverses and the approvals Revoke can withdraw."""
        arguments: dict[str, Any] = {"limit": limit, "filter": filter}
        if query is not None:
            arguments["query"] = query
        return service.invoke("history.activity", arguments)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def history_activity_detail(key: str) -> dict[str, Any]:
        """Read-only: one Activity row's tracks and the verified steps of its journal."""
        return service.invoke("history.activity.detail", {"key": key})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def history_recent_changes(limit: int = 6) -> dict[str, Any]:
        """Read-only: the recent changes the desktop's Home shows, newest first (one row per
        applied batch, Undos as rows that mark what they reversed), with the row each
        journal's latest Undo would reverse and the Undo operation that does it."""
        return service.invoke("history.recent_changes", {"limit": limit})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def history_recovery_attention(
        limit: int = 1000, earlier_failures: bool = False, offset: int = 0
    ) -> dict[str, Any]:
        """Set earlier_failures to check up to limit older failures starting at offset.
        Submit history.recovery_attention as a run for progress, cancellation and counts only.
        Neither check retries an operation or changes files."""
        return service.recovery_attention(
            limit=limit, earlier_failures=earlier_failures, offset=offset
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def history_recovery_attention_reconcile(operation_ids: list[str]) -> dict[str, Any]:
        """Finish eligible inventory projections and close provable recovery states.

        Records provably committed writes, interrupted Applies that never wrote the file (as not
        promoted, or superseded by a later committed write) and settled batches, without writing
        media bytes. Each item names its ``resolution``.
        """
        return service.reconcile_recovery_attention(operation_ids)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def history_file_recovery_retry(operation_id: str) -> dict[str, Any]:
        """Retry one waiting change after reconnecting its drive. May put files back."""
        return service.retry_file_recovery(operation_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def history_sidecar_settlement_preview(operation_id: str) -> dict[str, Any]:
        """Compare the current and earlier local sidecar without changing files."""
        return service.invoke("history.sidecar_settlement.preview", {"operation_id": operation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def history_sidecar_settlement_execute(
        confirmation_id: str, choice: Literal["keep", "restore"]
    ) -> dict[str, Any]:
        """Keep the folder as shown or restore its earlier state after confirmation."""
        return service.invoke(
            "history.sidecar_settlement.execute",
            {"confirmation_id": confirmation_id, "choice": choice},
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def history_sidecar_settlement_undo(operation_id: str) -> dict[str, Any]:
        """Undo one verified sidecar restoration."""
        return service.invoke("history.sidecar_settlement.undo", {"operation_id": operation_id})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def history_recovery_attention_keep_album_move_preview(
        operation_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
    ) -> dict[str, Any]:
        """Check each file in an interrupted album move or Undo without moving any files.

        Show the person all locations and ask whether to leave the files where they are.
        This check replaces the previous confirmation_id for the same operation.
        """
        return service.invoke(
            "history.recovery_attention.keep_album_move.preview", {"operation_id": operation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def history_recovery_attention_keep_album_move(
        operation_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
        confirmation_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
        note: Annotated[str, Field(max_length=500)] = "",
    ) -> dict[str, Any]:
        """Close this recovery entry permanently only after the person checks the preview
        and agrees to leave the files where they are. Use the preview's confirmation_id once.
        The optional note accompanies that decision. No files change.
        """
        return service.invoke(
            "history.recovery_attention.keep_album_move",
            {"operation_id": operation_id, "confirmation_id": confirmation_id, "note": note},
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def history_recovery_attention_check(operation_id: str) -> dict[str, Any]:
        """Read-only (0.8.61): one recovery entry's files as they are now (exists, size, the
        integrity check, the library's record, later writes) and the facts_token that
        history_recovery_attention_resolve needs."""
        return service.check_recovery_attention(operation_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def history_recovery_attention_resolve(operation_id: str, facts_token: str) -> dict[str, Any]:
        """Mark a checked recovery entry as resolved (0.8.61): recorded in its journal only, no
        file changes; refused when its facts changed since history_recovery_attention_check."""
        return service.resolve_recovery_attention(operation_id, facts_token)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        )
    )
    def history_recovery_attention_resolve_undo(operation_id: str) -> dict[str, Any]:
        """Undo a Mark as resolved (0.8.61): the entry needs attention again; no file changes."""
        return service.undo_recovery_attention_resolution(operation_id)

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        )
    )
    def review_lyrics_preview(path: str) -> dict[str, Any]:
        """Preview reviewed lyrics tags and an optional synced lyrics file."""
        return service.invoke("review.lyrics.preview", {"path": path})

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_lyrics_execute(path: str, confirmation_id: str) -> dict[str, Any]:
        """Write the exact reviewed lyrics and any confirmed synced lyrics file."""
        return service.invoke(
            "review.lyrics.execute", {"path": path, "confirmation_id": confirmation_id}
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        )
    )
    def review_apply_preview(
        path: str,
        candidate_id: str,
        lock_filename: bool = False,
        lock_title: bool = False,
        lock_artist: bool = False,
        lock_album: bool = False,
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Preview album date; flat naming keeps the current folder; track zero is unknown.
        A changed file must match its approved recording. Preview needs no writing role.
        BeatNeat may keep a matching measurement when it holds the writing role.

        A standardized name another file holds is skipped and named in filename_collision.
        companions lists exact moves and album image copies. path_change_hold explains a refusal.
        navidrome_write_now risks losing the song's plays if its move is still unread.
        """
        return service.preview_review_apply(
            Path(path),
            candidate_id,
            lock_filename=lock_filename,
            lock_title=lock_title,
            lock_artist=lock_artist,
            lock_album=lock_album,
            navidrome_write_now=navidrome_write_now,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def review_apply_execute(
        path: str,
        candidate_id: str,
        confirmation_id: str,
        source_removal_confirmation_id: str | None = None,
        lock_filename: bool = False,
        lock_title: bool = False,
        lock_artist: bool = False,
        lock_album: bool = False,
        playlist_exception_confirmation_id: str | None = None,
        saved_cover_decisions: list[str] | None = None,
        withdraw_saved_cover_decisions: list[str] | None = None,
        navidrome_unread: Literal["leave", "move"] = "leave",
        navidrome_write_now: StrictBool = False,
    ) -> dict[str, Any]:
        """Apply only a freshly rebuilt manifest matching explicit confirmation IDs.

        saved_cover_decisions: the preview's saved_covers decision_id values; only those covers
        are written after the tags. withdraw_saved_cover_decisions: the preview's saved covers
        Keep this cover withdrew; they are never written. navidrome_unread: move also moves the
        files when Navidrome hasn't read their new tags, and their plays can be lost.
        navidrome_write_now separately accepts losing plays on an earlier unread move and
        requires a fresh preview with that choice."""
        return service.execute_review_apply(
            Path(path),
            candidate_id,
            confirmation_id=confirmation_id,
            source_removal_confirmation_id=source_removal_confirmation_id,
            playlist_exception_confirmation_id=playlist_exception_confirmation_id,
            lock_filename=lock_filename,
            lock_title=lock_title,
            lock_artist=lock_artist,
            lock_album=lock_album,
            saved_cover_decisions=saved_cover_decisions,
            withdraw_saved_cover_decisions=withdraw_saved_cover_decisions,
            navidrome_unread=navidrome_unread,
            navidrome_write_now=navidrome_write_now,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def artwork_album_covers(key: str) -> dict[str, Any]:
        """Read pictures, songs and kept covers by Library album key."""
        return service.invoke("artwork.album_covers", {"key": key})

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def artwork_discover(
        path: str,
        candidate_id: str | None = None,
        include_linked_discogs: bool | None = None,
        reviewer_values: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Search all exact editions bound to one immutable Review candidate.

        include_linked_discogs (omitted: the setting artwork_include_linked_discogs) always asks the
        Discogs releases the exact MusicBrainz releases link for their images (a pre-LP single's
        label scan), not only when fewer than three covers were found. reviewer_values ({"album",
        "album_artist"?, "artist"?, "title"?, "date"?}, a values row's album) instead of
        candidate_id searches the reviewer's album and remembers its covers for the file
        (context_id) for artwork_choices and artwork_cover_only_preview.
        """
        return service.discover_artwork(
            Path(path),
            candidate_id,
            include_linked_discogs=include_linked_discogs,
            reviewer_values=reviewer_values,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def artwork_embed_preview(
        path: str,
        candidate_id: str,
        image_id: int | None = None,
        provider_key: str | None = None,
        scope: Literal["cohort", "exact"] = "cohort",
        image_path: str | None = None,
        image_url: str | None = None,
        sha256: str | None = None,
        perceptual_hash: str | None = None,
    ) -> dict[str, Any]:
        """Prepare safe artwork and bind only candidate-verified same-album tracks.

        scope "exact" binds only the given path; the confirmation is bound to the scope. The cover
        is a discovered image (provider_key and image_id) or a reviewer-chosen one: image_path, a
        local or UNC JPEG/PNG file whose path and SHA-256 the preview binds (execute refuses when
        the file changed), or image_url, an HTTPS image on the Cover Art Archive, Apple, Deezer or
        Discogs image hosts (provider_key optional). sha256 optionally pins the file's or the
        download's content. A reviewer image wins over a verified Apple collection's own cover; a
        download that does not match sha256 is fetched once more past the image cache
        (reviewed_image_refetched); a failed Cover Art Archive original tries its thumbnails, the
        pinned one first. perceptual_hash (16 hex digits, with image_url and sha256) is the viewed
        image's hash; a download within the pixel-equivalence tolerance of it matches
        (reviewed_cover_match); a pin the reviewed-cover store keeps is answered from it
        (reviewed_cover_from_store). companion_images lists the exact optional folder images
        and SHA-256 values included in this confirmation.
        """
        return service.preview_artwork_embed(
            Path(path),
            candidate_id,
            image_id=image_id,
            provider_key=provider_key,
            scope=scope,
            image_path=image_path,
            image_url=image_url,
            sha256=sha256,
            perceptual_hash=perceptual_hash,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def artwork_embed_execute(
        path: str,
        candidate_id: str,
        confirmation_id: str,
        image_id: int | None = None,
        provider_key: str | None = None,
        scope: Literal["cohort", "exact"] = "cohort",
        image_path: str | None = None,
        image_url: str | None = None,
        sha256: str | None = None,
    ) -> dict[str, Any]:
        """Embed confirmed bytes in the selected track and candidate-bound album siblings.

        Pass the scope and the cover the preview used ("exact": only the given path; image_path or
        image_url for a reviewer-chosen image).
        """
        return service.execute_artwork_embed(
            Path(path),
            candidate_id,
            image_id=image_id,
            provider_key=provider_key,
            confirmation_id=confirmation_id,
            scope=scope,
            image_path=image_path,
            image_url=image_url,
            sha256=sha256,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def artwork_cover_only_preview(
        path: str,
        image_id: int | None = None,
        provider_key: str | None = None,
        image_path: str | None = None,
        image_url: str | None = None,
        sha256: str | None = None,
        perceptual_hash: str | None = None,
        reviewer_values: dict[str, str] | None = None,
        scope: Literal["exact", "cohort"] = "exact",
        representative_kind: Literal[
            "artist_album", "artist_photo", "keyword_image", "generated_text_cover"
        ]
        | None = None,
        allow_small: bool | None = None,
        replace_larger_existing: bool = False,
        paths: list[str] | None = None,
        preserve_capped_original: bool | None = None,
        companion_copy_paths: list[str] | None = None,
    ) -> dict[str, Any]:
        """Prepare a cover-only write of a reviewed cover without a Review candidate.

        representative_kind names a representative cover's kind (its journal marks it); allow_small
        true accepts a cover under the preferred minimum the reviewer checked.

        The cover: a reviewer image_path or image_url (sha256, perceptual_hash), the sha256 of a
        cover the reviewed-cover store keeps, or a discovered provider_key and image_id (from
        artwork_discover with reviewer_values; with its reviewed image_url and sha256). scope
        "exact" (default) binds only the file, "cohort" the files whose tags name its album and
        album artist. Tags and names stay unchanged. companion_images lists the exact optional
        folder images included in the confirmation_id. paths narrows the scope to checked
        tracks. preserve_capped_original overrides the Folder image setting.
        companion_copy_paths lists one verified same-album track in each extra folder to copy
        the planned album image files into. Those tracks' embedded covers stay as they are.
        An untagged MP3 can receive its first cover. Check skipped_covers for unreadable
        tracks and their reasons. The anchor file must still be verifiable.
        """
        return service.preview_cover_only(
            Path(path),
            image_id=image_id,
            provider_key=provider_key,
            image_path=image_path,
            image_url=image_url,
            sha256=sha256,
            perceptual_hash=perceptual_hash,
            reviewer_values=reviewer_values,
            scope=scope,
            representative_kind=representative_kind,
            allow_small=allow_small,
            replace_larger_existing=replace_larger_existing,
            paths=None if paths is None else [Path(item) for item in paths],
            preserve_capped_original=preserve_capped_original,
            companion_copy_paths=[Path(item) for item in companion_copy_paths or ()],
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def artwork_discover_representative(
        path: str | None = None,
        reviewer_values: dict[str, str] | None = None,
        kinds: list[RepresentativeKind] | None = None,
        generated_text: Literal["album_and_artist", "artist_only", "album_only"] | None = None,
        keywords: list[str] | None = None,
        content_class: str | None = None,
    ) -> dict[str, Any]:
        """Representative cover images for a track whose release has no original cover.

        path and/or reviewer_values ({"title"?, "artist"?, "album"?, "album_artist"?, "date"?}; the
        file's tags fill the rest). Ranked nearest first: the act's own album closest in time, a
        picture of the act, free-licensed Wikimedia Commons images of what the words name, a
        generated text cover. With show posters enabled, a licensed exact-show poster comes
        first and the act's nearest album cover follows. Each is representative with its kind,
        source, licence, pin_target, perceptual_hash and size. Nothing is written. generated_text
        (album_and_artist, artist_only: the act alone, a cover an act's tracks share; album_only) is
        what the generated text cover shows (default: the setting
        representative_generated_cover_text); the reviewer's texts win on it. keywords (1-4 texts)
        replace the keyword-image search's words (else representative_cover_keyword_overrides);
        content_class (music, clip, sound_bite, radio_bit, commercial, radio_promo, tv_theme, ...;
        else the file's class by its names) weighs same-name acts under
        representative_cover_same_name_acts.
        """
        return service.discover_representative_artwork(
            None if path is None else Path(path),
            reviewer_values=reviewer_values,
            kinds=kinds,
            generated_text=generated_text,
            keywords=keywords,
            content_class=content_class,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def artwork_generated_render(
        url: str | None = None,
        spec: dict[str, Any] | None = None,
        output_path: str | None = None,
        replace_existing: bool = False,
        include_data: bool = True,
    ) -> dict[str, Any]:
        """Read-only: draw a generated text cover, named by its url (mp3gen:text-cover/v1/..., as
        artwork_discover_representative's generated_text_cover candidates name it) or its spec
        ({album, artist, year}), with the writer's own renderer (the 1000 x 1000 PNG a pin's sha256
        names). Returns png_base64 (include_data), width, height, sha256, perceptual_hash, embedded
        (what an MP3 carries) and pin_target; output_path (an absolute .png path; replace_existing
        to replace a file) also saves it."""

        return service.invoke(
            "artwork.generated.render",
            _present(
                url=url,
                spec=spec,
                output_path=output_path,
                replace_existing=replace_existing,
                include_data=include_data,
            ),
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def artwork_cover_upgrades_list(
        paths: list[str] | None = None, limit: int = 500
    ) -> dict[str, Any]:
        """Files whose current cover the artwork journal marks representative or under the preferred
        minimum size, newest first (read-only)."""
        return service.list_cover_upgrades(
            None if paths is None else [Path(p) for p in paths], limit=limit
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False))
    def artwork_cover_upgrades_check(
        paths: list[str] | None = None, limit: int = 32
    ) -> dict[str, Any]:
        """Search the marked covers' albums again and report original covers found; nothing is
        written (a reviewer writes one with artwork_cover_only_preview)."""
        return service.check_cover_upgrades(
            None if paths is None else [Path(p) for p in paths], limit=limit
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def artwork_cover_only_execute(
        path: str, confirmation_id: str, synchronize_plex: bool = True
    ) -> dict[str, Any]:
        """Write the confirmed cover-only plan: backup, verification, journal; undo with
        artwork_undo. Tags and names stay unchanged. companion_images reports folder image
        writes.
        """
        return service.execute_cover_only(
            Path(path), confirmation_id=confirmation_id, synchronize_plex=synchronize_plex
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def artwork_cover_only_batch_execute(
        albums: list[dict[str, str]],
        synchronize_plex: bool | None = None,
        raise_limits: StrictBool = False,
        selection_id: str | None = None,
    ) -> dict[str, Any]:
        """Start a run of separately reviewed album covers from path and confirmation_id pairs.
        synchronize_plex: omitted, Settings decide; true also updates Plex when Settings leave it
        alone."""

        return service.execute_cover_only_batch(
            albums,
            selection_id=selection_id,
            synchronize_plex=synchronize_plex,
            transport="mcp",
            raise_limits=raise_limits,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def artwork_cover_retries_list() -> dict[str, Any]:
        """List the pending cover-only retries: reviewed covers Full Auto could not fetch or match;
        their album and tags were written (cover_retry_pending)."""
        return service.list_cover_retries()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def artwork_cover_retries_preview(paths: list[str] | None = None) -> dict[str, Any]:
        """Check the pending cover-only retries (all, or the given paths) and bind the ready ones;
        each is ready, source_unavailable or source_changed."""
        return service.preview_cover_retries(None if paths is None else [Path(p) for p in paths])

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def artwork_cover_retries_execute(
        confirmation_id: str,
        paths: list[str] | None = None,
        synchronize_plex: bool = True,
    ) -> dict[str, Any]:
        """Embed the confirmed retries' reviewed covers as cover-only writes (artwork.embed, scope
        exact; tags and names unchanged). Embedded covers leave the list."""
        return service.execute_cover_retries(
            None if paths is None else [Path(p) for p in paths],
            confirmation_id=confirmation_id,
            synchronize_plex=synchronize_plex,
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        )
    )
    def artwork_cover_retries_dismiss(paths: list[str]) -> dict[str, Any]:
        """Remove pending cover-only retries by path without writing anything."""
        return service.dismiss_cover_retries([Path(p) for p in paths])

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def artwork_undo(operation_id: str) -> dict[str, Any]:
        """Restore committed artwork and reverse its confirmed companion image creations."""
        return service.undo_artwork(operation_id)

    @server.resource("beatneat://status", mime_type="application/json")
    def status_resource() -> dict[str, Any]:
        """Current sanitized BeatNeat status."""
        return service.system_status()

    @server.resource("beatneat://capabilities", mime_type="application/json")
    def capabilities_resource() -> dict[str, Any]:
        """Automation capability catalog with platform support and safety classifications."""
        return service.capabilities()

    @server.prompt()
    def safe_cleanup_workflow(paths: list[str]) -> str:
        """Guide an AI through read-only evidence before confirmed changes."""
        joined = "\n".join(f"- {path}" for path in paths)
        return (
            "Inspect these paths, fingerprint and identify as needed, explain every proposal, "
            "and stop after producing write previews. Do not execute any media mutation until "
            f"the user repeats the exact confirmation identifier.\n{joined}"
        )

    say_what_tools_know(server)
    return server
