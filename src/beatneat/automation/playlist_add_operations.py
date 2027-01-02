"""Add songs to a playlist from the desktop, terminal, HTTP or MCP."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI
from pydantic import Field

from beatneat.application.media_server_settings import absolute_media_server_path
from beatneat.application.playlist_additions import Blocked, PlaylistAdditions
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.automation.playlist_add_programs import program
from beatneat.automation.playlist_arrange_http import _Body
from beatneat.automation.plex_playlist_operations import playlist_writer
from beatneat.db.playlist_additions import Document
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.installation_guard import InstallationChangedError
from beatneat.ui import messages_playlist_additions as words

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from beatneat.automation.service import AutomationService

type _Program = Literal["plex", "jellyfin", "emby", "kodi", "navidrome", "file", "jriver"]
_ADD = "playlists.songs.add."
_WRITE = dict(
    mutates_media=True, mutates_database=True, uses_network=True, confirmation="preview_id"
)
CATALOG: tuple[tuple[str, str, Document], ...] = (
    (
        _ADD + "preview",
        "List playlists for a program or preview up to 10,000 song paths in order. "
        "Arguments: `program`, optional `device` or `folder`, and for an addition `paths` and "
        "`playlist_id` or a new `name`. The same `run_id` on several additions makes them one row "
        "in Activity. Result: `playlists`, or `new`, `already`, `unknown`, "
        "`unknown_paths` and a one-use `confirmation_id` when there are songs to add. "
        "Safety: reads the playlist without asking for the writing role.",
        dict(uses_network=True),
    ),
    (
        _ADD + "execute",
        "Append the songs from the confirmed preview and check the saved order. "
        "Arguments: `confirmation_id`. Result: `status`, `playlist_id`, `added` and "
        "`addition_id` for Undo. Safety: saves the old list and checks the destination again.",
        _WRITE,
    ),
    (
        _ADD + "undo.preview",
        "Check which added entries can be removed. Arguments: `addition_id`. "
        "Result: `remove`, `moved_paths` and `gone_paths` for songs that somebody moved or took "
        "out since, and a one-use `confirmation_id`. Safety: checks entry identities "
        "without changing the playlist.",
        dict(uses_network=True),
    ),
    (
        _ADD + "undo.execute",
        "Remove only the confirmed playlist entries and check the result. "
        "Arguments: `confirmation_id`. Result: `status`, `taken_back`, `moved_paths`, "
        "`gone_paths` and `addition_id`. Safety: "
        "refuses if the playlist has changed since the Undo preview.",
        _WRITE,
    ),
)


def additions(service: AutomationService, hooks: Document) -> PlaylistAdditions:
    controls = PlaylistControls(**hooks)
    return PlaylistAdditions(
        service.session_factory,
        lambda request: program(service, request, controls),
        controls,
    )


def recover_additions(service: AutomationService) -> int:
    """Called by the startup writer after the file transactions have settled."""
    return additions(service, {}).recover()


def _full_path(path: str) -> bool:
    return absolute_media_server_path(path) is not None or Path(path).is_absolute()


def call(service: AutomationService, action: str, body: _Body, hooks: Document) -> Document:
    request = body.model_dump(exclude_none=True)
    engine = additions(service, hooks)
    if action == "preview":
        paths = request.get("paths", [])
        if (
            any(not _full_path(p) for p in paths)
            or any(
                not value.strip() or not value.isprintable()
                for value in request.values()
                if isinstance(value, str)
            )
            or bool(paths) != bool(request.get("playlist_id") or request.get("name"))
            or ("playlist_id" in request and "name" in request)
            or (request["program"] == "file" and "folder" not in request)
        ):
            raise ValueError(words.ADD_CHOOSE())
    try:
        if action.endswith("preview"):
            return engine.preview(request)
        with playlist_writer(service, _ADD + action, "Playlists") as lease:

            def check() -> None:
                from beatneat.application.inbox_rules import check_running_permission

                with service.session_factory.begin() as session:
                    check_running_permission(session)
                if not lease.renew():
                    raise Blocked("pending", words.ADD_WAIT())

            try:
                return engine.execute(request["confirmation_id"], action.startswith("undo"), check)
            except ValueError:
                raise ValueError(words.ADD_STALE()) from None
    except Blocked as error:
        return error.answer
    except ValueError:
        if action.endswith("execute"):
            raise ValueError(words.ADD_STALE()) from None
    except (WriterLeaseUnavailableError, InstallationChangedError):
        # Another program writes now. The window asks whether to take over.
        raise
    except Exception:
        # Transport exceptions can contain an address or response body.
        return dict(status="unavailable", message=words.ADD_AWAY())
    return dict(status="unavailable", message=words.ADD_AWAY())


class AddPreview(_Body):
    program: _Program
    paths: list[str] | None = Field(None, max_length=10000)
    playlist_id: str | None = None
    name: str | None = Field(None, max_length=120)
    folder: str | None = None
    device: str | None = None
    # One click for several playlists, or a run that adds songs: 32 characters from 0-9 and a-f.
    run_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")


class AddExecute(_Body):
    confirmation_id: str


class UndoPreview(_Body):
    addition_id: str


def add_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    def run(action: str, body: _Body) -> Document:
        result: Document = refusals_as_400(
            lambda: service.invoke(_ADD + action, body.model_dump(exclude_none=True))
        )
        return result

    @app.post("/v1/playlists/songs/add/preview", dependencies=dependencies, tags=["library"])
    def playlists_songs_add_preview(request: AddPreview) -> Document:
        return run("preview", request)

    @app.post("/v1/playlists/songs/add/execute", dependencies=dependencies, tags=["library"])
    def playlists_songs_add_execute(request: AddExecute) -> Document:
        return run("execute", request)

    @app.post("/v1/playlists/songs/add/undo/preview", dependencies=dependencies, tags=["library"])
    def playlists_songs_add_undo_preview(request: UndoPreview) -> Document:
        return run("undo.preview", request)

    @app.post("/v1/playlists/songs/add/undo/execute", dependencies=dependencies, tags=["library"])
    def playlists_songs_add_undo_execute(request: AddExecute) -> Document:
        return run("undo.execute", request)


def add_tools(server: MCPServer, service: Any, present: Callable[..., Any]) -> None:
    from mcp.types import ToolAnnotations

    def run(action: str, **args: Any) -> Document:
        result: Document = service.invoke(_ADD + action, present(**args))
        return result

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def playlists_songs_add_preview(
        program: _Program,
        paths: list[str] | None = None,
        playlist_id: str | None = None,
        name: str | None = None,
        folder: str | None = None,
        device: str | None = None,
        run_id: str | None = None,
    ) -> Document:
        """List playlists or check which songs would be added to one playlist."""
        return run(
            "preview",
            program=program,
            paths=paths,
            playlist_id=playlist_id,
            name=name,
            folder=folder,
            device=device,
            run_id=run_id,
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def playlists_songs_add_execute(confirmation_id: str) -> Document:
        """Confirm the previewed addition and check the playlist."""
        return run("execute", confirmation_id=confirmation_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def playlists_songs_add_undo_preview(addition_id: str) -> Document:
        """Check the playlist entries that Undo can take out."""
        return run("undo.preview", addition_id=addition_id)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def playlists_songs_add_undo_execute(confirmation_id: str) -> Document:
        """Confirm removal of the previewed playlist entries."""
        return run("undo.execute", confirmation_id=confirmation_id)
