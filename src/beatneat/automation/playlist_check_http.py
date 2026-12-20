"""The HTTP routes and MCP tools of Check for new playlists and Playlists to catch up (0.8.64).

Each route checks its body with a strict model (unknown fields refused) and runs the same
operation as the generic call (``library.playlists.check.*``, ``library.playlists.catch_up.*``;
``automation/playlist_check_operations.py``); a refusal is a 400.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from mcp.server import MCPServer


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlaylistCatchUpPreviewRequest(_Body):
    paths: list[str] | None = Field(default=None, max_length=10_000)


class PlaylistCatchUpApplyRequest(_Body):
    confirmation_id: str = Field(min_length=1, max_length=200)
    paths: list[str] | None = Field(default=None, max_length=10_000)


class PlaylistCatchUpLeaveRequest(_Body):
    paths: list[str] = Field(min_length=1, max_length=10_000)


class PlaylistCatchUpUndoRequest(_Body):
    operation_id: str = Field(min_length=32, max_length=32)


def add_playlist_check_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    """The routes of ``library.playlists.check.*`` and ``library.playlists.catch_up.*``."""

    def run(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = refusals_as_400(lambda: service.invoke(operation, arguments))
        return result

    @app.get("/v1/library/playlists/check/status", tags=["library"], dependencies=dependencies)
    def library_playlists_check_status() -> dict[str, Any]:
        """When every library folder was last checked for new playlists, and the check now."""
        return run("library.playlists.check.status", {})

    @app.post("/v1/library/playlists/check/start", tags=["library"], dependencies=dependencies)
    def library_playlists_check_start() -> dict[str, Any]:
        """Check every library folder for new playlists now (once the server is quiet)."""
        return run("library.playlists.check.start", {})

    @app.post("/v1/library/playlists/check/pause", tags=["library"], dependencies=dependencies)
    def library_playlists_check_pause() -> dict[str, Any]:
        """Pause the check for new playlists; what it checked is kept."""
        return run("library.playlists.check.pause", {})

    @app.post("/v1/library/playlists/check/continue", tags=["library"], dependencies=dependencies)
    def library_playlists_check_continue() -> dict[str, Any]:
        """Go on with the check for new playlists after a pause."""
        return run("library.playlists.check.continue", {})

    @app.post("/v1/library/playlists/check/cancel", tags=["library"], dependencies=dependencies)
    def library_playlists_check_cancel() -> dict[str, Any]:
        """End the check for new playlists and keep nothing it found this time."""
        return run("library.playlists.check.cancel", {})

    @app.get("/v1/library/playlists/catch-up/list", tags=["library"], dependencies=dependencies)
    def library_playlists_catch_up_list() -> dict[str, Any]:
        """The playlists that still name a moved song's old place."""
        return run("library.playlists.catch_up.list", {})

    @app.post("/v1/library/playlists/catch-up/preview", tags=["library"], dependencies=dependencies)
    def library_playlists_catch_up_preview(
        request: PlaylistCatchUpPreviewRequest,
    ) -> dict[str, Any]:
        """Preview catching up the listed playlists with the moved songs' current places."""
        return run(
            "library.playlists.catch_up.preview", request.model_dump(mode="json", exclude_none=True)
        )

    @app.post("/v1/library/playlists/catch-up/apply", tags=["library"], dependencies=dependencies)
    def library_playlists_catch_up_apply(request: PlaylistCatchUpApplyRequest) -> dict[str, Any]:
        """Catch up the previewed playlists (a verified copy of each is kept first)."""
        return run(
            "library.playlists.catch_up.apply", request.model_dump(mode="json", exclude_none=True)
        )

    @app.post("/v1/library/playlists/catch-up/leave", tags=["library"], dependencies=dependencies)
    def library_playlists_catch_up_leave(request: PlaylistCatchUpLeaveRequest) -> dict[str, Any]:
        """Take playlists off the list without changing them."""
        return run("library.playlists.catch_up.leave", request.model_dump(mode="json"))

    @app.post("/v1/library/playlists/catch-up/undo", tags=["library"], dependencies=dependencies)
    def library_playlists_catch_up_undo(request: PlaylistCatchUpUndoRequest) -> dict[str, Any]:
        """Undo a catch-up: put back each playlist from its verified copy."""
        return run("library.playlists.catch_up.undo", request.model_dump(mode="json"))


def add_playlist_check_tools(server: MCPServer, service: Any, present: Callable[..., Any]) -> None:
    """The MCP tools of ``library.playlists.check.*`` and ``library.playlists.catch_up.*``."""

    from mcp.types import ToolAnnotations

    reading = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
    controlling = ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=False
    )

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = service.invoke(operation, arguments)
        return result

    @server.tool(annotations=reading)
    def library_playlists_check_status() -> dict[str, Any]:
        """When every library folder was last checked for new playlists, and the check now."""
        return invoke("library.playlists.check.status", {})

    @server.tool(annotations=controlling)
    def library_playlists_check_start() -> dict[str, Any]:
        """Check every library folder for new playlists now (once the server is quiet)."""
        return invoke("library.playlists.check.start", {})

    @server.tool(annotations=controlling)
    def library_playlists_check_pause() -> dict[str, Any]:
        """Pause the check for new playlists; what it checked is kept."""
        return invoke("library.playlists.check.pause", {})

    @server.tool(annotations=controlling)
    def library_playlists_check_continue() -> dict[str, Any]:
        """Go on with the check for new playlists after a pause."""
        return invoke("library.playlists.check.continue", {})

    @server.tool(annotations=controlling)
    def library_playlists_check_cancel() -> dict[str, Any]:
        """End the check for new playlists and keep nothing it found this time."""
        return invoke("library.playlists.check.cancel", {})

    @server.tool(annotations=reading)
    def library_playlists_catch_up_list() -> dict[str, Any]:
        """The playlists that still name a moved song's old place."""
        return invoke("library.playlists.catch_up.list", {})

    @server.tool(annotations=reading)
    def library_playlists_catch_up_preview(paths: list[str] | None = None) -> dict[str, Any]:
        """Preview catching up the listed playlists with the moved songs' current places."""
        return invoke("library.playlists.catch_up.preview", present(paths=paths))

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_playlists_catch_up_apply(
        confirmation_id: str, paths: list[str] | None = None
    ) -> dict[str, Any]:
        """Catch up the previewed playlists (a verified copy of each is kept first)."""
        return invoke(
            "library.playlists.catch_up.apply",
            present(confirmation_id=confirmation_id, paths=paths),
        )

    @server.tool(annotations=controlling)
    def library_playlists_catch_up_leave(paths: list[str]) -> dict[str, Any]:
        """Take playlists off the list without changing them."""
        return invoke("library.playlists.catch_up.leave", present(paths=paths))

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_playlists_catch_up_undo(operation_id: str) -> dict[str, Any]:
        """Undo a catch-up: put back each playlist from its verified copy."""
        return invoke("library.playlists.catch_up.undo", present(operation_id=operation_id))


__all__ = ["add_playlist_check_routes", "add_playlist_check_tools"]
