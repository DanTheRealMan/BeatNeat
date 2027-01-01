"""``library.playlists.export.*``: a playlist as a file for another program (0.9.11).

They check the arguments of the generic call and hand over to
``application/playlist_copies.PlaylistCopies``. The routes and tools are here too. A copy for Kodi
or Navidrome is a change with an Undo: ``library.playlists.arrange.undo`` and ``.changes``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from fastapi import FastAPI
from pydantic import Field

from beatneat.application.playlist_contract import (
    Document,
    PlaylistControls,
    PlaylistRef,
)
from beatneat.application.playlist_copies import CopyProgram, CopyTarget, PlaylistCopies
from beatneat.application.playlist_export import PlaylistFormat
from beatneat.automation.playlist_arrange_http import _Body
from beatneat.automation.playlist_arrange_operations import (
    _flag,
    _required_string,
    _texts,
    playlist_arranger,
    playlist_file_settings,
)

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from beatneat.automation.service import AutomationService

type _Program = Literal["file", "kodi", "navidrome"]
type _Format = Literal["m3u8", "m3u", "pls", "xspf", "csv"]

_LEFT_OUT: Final = (
    "`left_out` (each song the file can't name: `place`, `entry`, `title`, `artist`, `reason` "
    "and `message`), `warnings` (the same fields for included songs that lose their times, "
    "playback options or title letters)"
)

# (name, description, flags of the catalog row)
PLAYLIST_EXPORT_CATALOG: Final[tuple[tuple[str, str, dict[str, Any]], ...]] = (
    (
        "library.playlists.export.targets",
        "List where a playlist can go: `formats` of a file, and `targets` from Settings "
        "(`program`: `kodi` or `navidrome`, `device`, `folder`, and `blocked`: null, or what is "
        "missing). Safety: read-only.",
        {},
    ),
    (
        "library.playlists.export.preview",
        "Preview a playlist as a file for another program. Arguments: `playlist` from "
        "`library.playlists.list` and `program`. `file` (default) needs `path`, a full file name "
        "that ends in the `format`: `m3u8` (default), `m3u`, `pls`, `xspf` or `csv`. `kodi` "
        "writes an M3U8 file to the playlist folder of `device`, with the paths Kodi uses. "
        "`navidrome` writes one to the music `folder` from Settings (default: the one with most "
        "of the songs). Both take an optional `name`. "
        "`missing` lists unavailable mapped files. "
        "Leave them out by default or use `keep_missing` to retain their paths. "
        "Optional: `digest` of a reading, and "
        "`order`: its entry IDs in the order to write. Result: `status` (`ready`, `unchanged` or "
        f"`blocked`), `path`, `written`, {_LEFT_OUT}, `titles_changed` (how many titles have a "
        "letter that Windows-1252 `m3u` can't write), `replaces` (the file there now, or null), "
        "`message`, `blocked` and a one-hour `confirmation_id` when ready. Safety: stores a "
        "preview without writing a file.",
        {"mutates_database": True, "uses_network": True},
    ),
    (
        "library.playlists.export.execute",
        "Write the previewed file, read it back and compare every song. Arguments: "
        "`confirmation_id` from `library.playlists.export.preview`, and `replace` as true when "
        "the preview says that a file is replaced. Result: `status` (`applied`, `refused`, "
        f"`stopped` or `interrupted`), `path`, `written`, {_LEFT_OUT}, `message`, `help`, and "
        "for replacements and copies to Kodi or Navidrome the `change_id` for "
        "`library.playlists.arrange.undo`. Safety: "
        "refuses when the playlist or the file changed since the preview, and never writes half "
        "a file. A replaced file is kept in the recovery folder. For Kodi and Navidrome it "
        "replaces only a copy of the same playlist. The file does not follow later changes.",
        {
            "mutates_media": True,
            "mutates_database": True,
            "uses_network": True,
            "confirmation": "preview_id",
        },
    ),
)


def playlist_copies(service: AutomationService, operation: str) -> PlaylistCopies:
    from beatneat.application.playlist_file_writer import PlaylistFiles
    from beatneat.db.m3u_previews import SavedArrangements

    arranger, factory = playlist_arranger(service, operation), service.session_factory
    files = PlaylistFiles(factory, playlist_file_settings(service))
    previews = SavedArrangements(factory, "export")
    return PlaylistCopies(arranger.reading, files, previews, arranger.writing)


# ---- the calls ----------------------------------------------------------------------------------
def export_targets(
    copies: PlaylistCopies, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    return copies.targets()


def export_preview(
    copies: PlaylistCopies, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    target = CopyTarget(
        cast("CopyProgram", _optional(values, "program") or "file"),
        cast("PlaylistFormat", _optional(values, "format") or "m3u8"),
        _optional(values, "path"),
        _optional(values, "name"),
        _optional(values, "device"),
        _optional(values, "folder"),
        _flag(values, "keep_missing"),
    )
    return copies.preview(
        PlaylistRef.parse(_required_string(values, "playlist")),
        target,
        digest=_optional(values, "digest"),
        order=None if values.get("order") is None else _texts(values["order"], "order"),
        controls=PlaylistControls(**hooks),
    )


def export_execute(
    copies: PlaylistCopies, values: Mapping[str, Any], hooks: Mapping[str, Any]
) -> Document:
    return copies.execute(
        _required_string(values, "confirmation_id"),
        replace_file=_flag(values, "replace"),
        controls=PlaylistControls(**hooks),
    )


def _optional(values: Mapping[str, Any], name: str) -> str | None:
    return None if values.get(name) is None else _required_string(values, name)


PLAYLIST_EXPORT_CALLS: Final = {
    "library.playlists.export.targets": export_targets,
    "library.playlists.export.preview": export_preview,
    "library.playlists.export.execute": export_execute,
}


# ---- HTTP and MCP -------------------------------------------------------------------------------
class PlaylistExportPreviewRequest(_Body):
    playlist: str = Field(min_length=1, max_length=4200)
    program: _Program = "file"
    format: _Format = "m3u8"
    path: str | None = Field(default=None, min_length=1, max_length=4096)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    device: str | None = Field(default=None, min_length=1, max_length=120)
    folder: str | None = Field(default=None, min_length=1, max_length=4096)
    digest: str | None = Field(default=None, min_length=1, max_length=64)
    order: list[str] | None = None
    keep_missing: bool = Field(default=False, strict=True)


class PlaylistExportExecuteRequest(_Body):
    confirmation_id: str = Field(min_length=1, max_length=128)
    replace: bool = Field(default=False, strict=True)


def add_playlist_export_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    """The routes of ``library.playlists.export.*``."""

    def run(operation: str, request: _Body | None = None) -> dict[str, Any]:
        values = {} if request is None else request.model_dump(mode="json", exclude_none=True)
        result: dict[str, Any] = refusals_as_400(lambda: service.invoke(operation, values))
        return result

    @app.get("/v1/library/playlists/export/targets", tags=["library"], dependencies=dependencies)
    def library_playlists_export_targets() -> dict[str, Any]:
        """The kinds of file, the Kodi devices and Navidrome's folders."""
        return run("library.playlists.export.targets")

    @app.post("/v1/library/playlists/export/preview", tags=["library"], dependencies=dependencies)
    def library_playlists_export_preview(request: PlaylistExportPreviewRequest) -> dict[str, Any]:
        """Preview a playlist as a file for another program."""
        return run("library.playlists.export.preview", request)

    @app.post("/v1/library/playlists/export/execute", tags=["library"], dependencies=dependencies)
    def library_playlists_export_execute(request: PlaylistExportExecuteRequest) -> dict[str, Any]:
        """Write the previewed file, read it back and compare every song."""
        return run("library.playlists.export.execute", request)


def add_playlist_export_tools(server: MCPServer, service: Any, present: Callable[..., Any]) -> None:
    """The MCP tools of the same operations."""

    from mcp.types import ToolAnnotations

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = service.invoke(operation, arguments)
        return result

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
    def library_playlists_export_targets() -> dict[str, Any]:
        """The kinds of file a playlist can become, the Kodi devices and Navidrome's folders."""
        return invoke("library.playlists.export.targets", {})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def library_playlists_export_preview(
        playlist: str,
        program: _Program = "file",
        format: _Format = "m3u8",
        path: str | None = None,
        name: str | None = None,
        device: str | None = None,
        folder: str | None = None,
        digest: str | None = None,
        order: list[str] | None = None,
        keep_missing: bool = False,
    ) -> dict[str, Any]:
        """Preview a playlist as a file for another program: an M3U8, M3U, PLS, XSPF or CSV file
        at `path`, or a copy for Kodi or Navidrome. Names every song that is left out."""
        return invoke(
            "library.playlists.export.preview",
            present(
                playlist=playlist,
                program=program,
                format=format,
                path=path,
                name=name,
                device=device,
                folder=folder,
                digest=digest,
                order=order,
                keep_missing=keep_missing,
            ),
        )

    @server.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False
        )
    )
    def library_playlists_export_execute(
        confirmation_id: str, replace: bool = False
    ) -> dict[str, Any]:
        """Write the previewed file, read it back and compare every song. `replace`: the person
        agreed that the file the preview names is replaced."""
        return invoke(
            "library.playlists.export.execute",
            present(confirmation_id=confirmation_id, replace=replace),
        )


__all__ = [
    "PLAYLIST_EXPORT_CALLS",
    "PLAYLIST_EXPORT_CATALOG",
    "add_playlist_export_routes",
    "add_playlist_export_tools",
    "playlist_copies",
]
