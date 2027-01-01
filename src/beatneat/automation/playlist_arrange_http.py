"""The HTTP routes and MCP tools of the Playlists page (0.9.11).

Each route checks its body with a strict model (unknown fields refused) and runs the same
operation as the generic call (``automation/playlist_arrange_operations.py``); a refusal is a
400.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, Query
from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from mcp.server import MCPServer

type _SpreadBy = Literal["artist", "album", "genre", "decade", "mood"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlaylistReadRequest(_Body):
    playlist: str = Field(min_length=1, max_length=4200)
    spread_by: _SpreadBy | None = None
    offset: int = Field(default=0, ge=0, strict=True)
    limit: int = Field(default=100, ge=1, le=10_000, strict=True)


class PlaylistToArrange(_Body):
    playlist: str = Field(min_length=1, max_length=4200)
    digest: str | None = Field(default=None, max_length=64)
    pinned: list[str] | None = None
    copy_name: str | None = Field(default=None, max_length=120)


class PlaylistArrangePreviewRequest(_Body):
    playlists: list[str | PlaylistToArrange] = Field(min_length=1, max_length=100)
    remove_repeats: bool = Field(default=False, strict=True)
    keep: Literal["first", "last"] = "first"
    shuffle: bool = Field(default=False, strict=True)
    spread: bool = Field(default=False, strict=True)
    spread_by: _SpreadBy | None = None
    strength: int | None = Field(default=None, ge=0, le=100, strict=True)
    seed: int | None = Field(default=None, strict=True)
    include_order: bool = Field(default=False, strict=True)


class PlaylistArrangeExecuteRequest(_Body):
    confirmation_ids: list[str] = Field(min_length=1, max_length=100)


class PlaylistArrangeUndoRequest(_Body):
    change_id: str = Field(min_length=32, max_length=32)


class PlaylistArrangeResolveRequest(PlaylistArrangeUndoRequest):
    choice: Literal["continue", "put_back", "keep"]


def add_playlist_arrange_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    """The routes of ``library.playlists.list``, ``.read`` and ``library.playlists.arrange.*``."""

    def run(operation: str, request: _Body | None = None, **arguments: Any) -> dict[str, Any]:
        if request is not None:
            arguments = request.model_dump(mode="json", exclude_none=True)
        result: dict[str, Any] = refusals_as_400(lambda: service.invoke(operation, arguments))
        return result

    @app.get("/v1/library/playlists/list", tags=["library"], dependencies=dependencies)
    def library_playlists_list() -> dict[str, Any]:
        """The music playlists in Plex and the playlist files of the Library's folders."""
        return run("library.playlists.list")

    @app.post("/v1/library/playlists/read", tags=["library"], dependencies=dependencies)
    def library_playlists_read(request: PlaylistReadRequest) -> dict[str, Any]:
        """One playlist as it is now, entry by entry."""
        return run("library.playlists.read", request)

    @app.post("/v1/library/playlists/arrange/preview", tags=["library"], dependencies=dependencies)
    def library_playlists_arrange_preview(
        request: PlaylistArrangePreviewRequest,
    ) -> dict[str, Any]:
        """Preview a new order, with one confirmation for each playlist."""
        return run("library.playlists.arrange.preview", request)

    @app.post("/v1/library/playlists/arrange/execute", tags=["library"], dependencies=dependencies)
    def library_playlists_arrange_execute(
        request: PlaylistArrangeExecuteRequest,
    ) -> dict[str, Any]:
        """Make the previewed changes, with one result for each playlist."""
        return run("library.playlists.arrange.execute", request)

    @app.post("/v1/library/playlists/arrange/undo", tags=["library"], dependencies=dependencies)
    def library_playlists_arrange_undo(request: PlaylistArrangeUndoRequest) -> dict[str, Any]:
        """Put the old order of an arranged playlist back."""
        return run("library.playlists.arrange.undo", request)

    @app.post("/v1/library/playlists/arrange/resolve", tags=["library"], dependencies=dependencies)
    def library_playlists_arrange_resolve(
        request: PlaylistArrangeResolveRequest,
    ) -> dict[str, Any]:
        """Continue, put back or keep a change that stopped before it was finished."""
        return run("library.playlists.arrange.resolve", request)

    @app.get("/v1/library/playlists/arrange/changes", tags=["library"], dependencies=dependencies)
    def library_playlists_arrange_changes(
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        """The arranged playlists' changes: every unfinished one first, then the newest."""
        return run("library.playlists.arrange.changes", limit=limit)


def add_playlist_arrange_tools(
    server: MCPServer, service: Any, present: Callable[..., Any]
) -> None:
    """The MCP tools of the same operations."""

    from mcp.types import ToolAnnotations

    reading = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
    previewing = ToolAnnotations(read_only_hint=False, destructive_hint=False)
    changing = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = service.invoke(operation, arguments)
        return result

    @server.tool(annotations=reading)
    def library_playlists_list() -> dict[str, Any]:
        """The music playlists in Plex and the playlist files of the Library's folders."""
        return invoke("library.playlists.list", {})

    @server.tool(annotations=reading)
    def library_playlists_read(
        playlist: str, spread_by: _SpreadBy | None = None, offset: int = 0, limit: int = 100
    ) -> dict[str, Any]:
        """One playlist as it is now. A song that stands in it twice has two entries."""
        return invoke(
            "library.playlists.read",
            present(playlist=playlist, spread_by=spread_by, offset=offset, limit=limit),
        )

    @server.tool(annotations=previewing)
    def library_playlists_arrange_preview(
        playlists: list[str | dict[str, Any]],
        remove_repeats: bool = False,
        keep: Literal["first", "last"] = "first",
        shuffle: bool = False,
        spread: bool = False,
        spread_by: _SpreadBy | None = None,
        strength: int | None = None,
        seed: int | None = None,
        include_order: bool = False,
    ) -> dict[str, Any]:
        """Preview a new order for 1 to 100 playlists: without repeats, shuffled, or with each
        artist's songs spread evenly. Each playlist gets its own confirmation."""
        return invoke(
            "library.playlists.arrange.preview",
            present(
                playlists=playlists,
                remove_repeats=remove_repeats,
                keep=keep,
                shuffle=shuffle,
                spread=spread,
                spread_by=spread_by,
                strength=strength,
                seed=seed,
                include_order=include_order,
            ),
        )

    @server.tool(annotations=changing)
    def library_playlists_arrange_execute(confirmation_ids: list[str]) -> dict[str, Any]:
        """Make the previewed changes, with one result for each playlist."""
        return invoke(
            "library.playlists.arrange.execute", present(confirmation_ids=confirmation_ids)
        )

    @server.tool(annotations=changing)
    def library_playlists_arrange_undo(change_id: str) -> dict[str, Any]:
        """Put the old order of an arranged playlist back."""
        return invoke("library.playlists.arrange.undo", present(change_id=change_id))

    @server.tool(annotations=changing)
    def library_playlists_arrange_resolve(
        change_id: str, choice: Literal["continue", "put_back", "keep"]
    ) -> dict[str, Any]:
        """Continue, put back or keep a change that stopped before it was finished."""
        return invoke(
            "library.playlists.arrange.resolve", present(change_id=change_id, choice=choice)
        )

    @server.tool(annotations=reading)
    def library_playlists_arrange_changes(limit: int = 50) -> dict[str, Any]:
        """The arranged playlists' changes: every unfinished one first, then the newest."""
        return invoke("library.playlists.arrange.changes", present(limit=limit))


__all__ = ["add_playlist_arrange_routes", "add_playlist_arrange_tools"]
