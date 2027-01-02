"""``library.moved_folder.*``: a music folder that moved keeps what BeatNeat knows (0.9.13).

``find`` names saved folders without their songs and where the songs may be. ``compare`` shows
which songs are the same. ``takeover`` and ``undo`` change only the library database, each after a
preview. The work is in ``application/moved_folder_*``; the routes and tools are here too.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from fastapi import FastAPI, Query
from pydantic import Field

from beatneat.application.check_steps import CheckStopped
from beatneat.application.moved_folder_compare import DEPTHS, Depth, FolderComparer
from beatneat.application.moved_folder_finder import missing_folders
from beatneat.application.moved_folder_takeover import FolderTakeover
from beatneat.automation.playlist_arrange_http import _Body
from beatneat.automation.playlist_arrange_operations import _flag, _required_string, _texts
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.moved_folders import (
    OUTCOMES,
    FolderMove,
    NotTheWriter,
    find_move,
    forget_comparison,
    moves,
    song_page,
    writing,
)

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from beatneat.automation.service import AutomationService

type Document = dict[str, Any]
type _Depth = Literal["names", "sample", "full"]
type _Outcome = Literal["waiting", "same", "unproven", "changed", "missing", "claimed", "record"]

MOVED: Final = "library.moved_folder."
_MAX_PAGE: Final = 500
_MOVE_ID: Final = "`move_id` from `library.moved_folder.compare`"

# (name, description, flags of the catalog row)
MOVED_FOLDER_CATALOG: Final[tuple[tuple[str, str, dict[str, Any]], ...]] = (
    (
        "library.moved_folder.find",
        "Name the library folders whose songs are not there, and where the songs may be now. "
        "Result: `folders`, each with `folder`, `state` (`gone`, `empty`, `unsure` or "
        "`out_of_reach`), `may_be_disconnected` (true: the drive may only be disconnected, so "
        "ask the person) and `places` (`folder`, `found` of `looked_for` songs). Safety: "
        "read-only; looks for a few songs by name and size on the connected drives.",
        {},
    ),
    (
        "library.moved_folder.compare",
        "Compare a library folder that moved with its new place, song by song. Arguments: "
        "`old_folder` and `new_folder` (full paths), and `depth`: `full` (default) compares the "
        "contents of every song, `sample` up to 300 of them, `names` only names and sizes. A "
        "deeper or stopped comparison continues the earlier one. Result: `move_id`, `state` "
        "(`comparing` or `compared`), `old_place` (`gone`, `empty`, `same_folder`, "
        "`still_there`, `unsure` or `out_of_reach`), `counts` (`same`, `changed`, `missing`, "
        "`unproven`, `claimed`, `waiting`, `record`), `sample`, `extra` (files BeatNeat doesn't "
        "know), `unreadable` and `links`. Safety: only reads music files; saves the result in "
        "the library database.",
        {"mutates_database": True},
    ),
    (
        "library.moved_folder.status",
        "The comparisons and takeovers of moved folders, newest first, or the one with "
        "`move_id`. Result: `moves` with the fields of `library.moved_folder.compare`, and "
        "`taken_at` and `undone_at`. Safety: read-only.",
        {},
    ),
    (
        "library.moved_folder.songs",
        f"List the songs of a comparison. Arguments: {_MOVE_ID}; optional `outcomes` (default: "
        "every song that is not the same), `after` (the last `record_id` you have) and `limit` "
        "(1-500, default 100). Result: `songs` (`record_id`, `old_path`, `new_path`, `outcome`, "
        "`proof`, `reason`, `taken`), and `next_after`, null at the end. Safety: read-only.",
        {},
    ),
    (
        "library.moved_folder.forget",
        f"Drop a comparison that nothing was taken over from. Arguments: {_MOVE_ID}. Result: "
        "`forgotten`. Safety: removes only the saved comparison.",
        {"mutates_database": True},
    ),
    (
        "library.moved_folder.takeover.preview",
        f"Preview what a takeover changes. Arguments: {_MOVE_ID}, and `old_folder_is_gone`: true "
        "only when the person says that the old folder is gone for good and not only "
        "disconnected. Connected AI apps must leave it false. Songs still at the old place "
        "stop the takeover. Result: `songs`, `left_out` (counts), `saved_folders` and `settings` "
        "(before and after), `elsewhere` (programs where the person changes the folder: `program`, "
        "`folder`, `text`), `notes` (what doesn't follow), `undos_lost` (earlier changes to these "
        "songs that can't be undone any more afterwards), `backup` (the copy of the library "
        "database: `path`, `size_bytes`, `free_bytes`, `made_already`), `seconds` (about how long "
        "it takes: `all`, and `alone` for the part in which nothing else can change the library), "
        "`blockers`, `can_take_over` and `confirmation_id`. Safety: read-only.",
        {},
    ),
    (
        "library.moved_folder.takeover.execute",
        "Give the songs of a moved folder their new place in BeatNeat, with their reviews, "
        "choices, measurements and history. Arguments: the `move_id`, `confirmation_id` and "
        "`old_folder_is_gone` of `library.moved_folder.takeover.preview`. Connected AI apps must "
        "leave it false. Result: `state`, "
        "`taken`, `left_out`, `left_out_songs` (`path`, `reason`), `settings`, `elsewhere`, "
        "`notes` and `backup`. Safety: never writes a music file. Makes and verifies a copy of "
        "the library database first, then changes everything in one step. Every other write "
        "answers `writer_busy` during that step, with the seconds to wait. The copy stays until "
        "the person removes it in the settings. `library.moved_folder.undo.execute` puts it back.",
        {"mutates_database": True, "confirmation": "preview_id"},
    ),
    (
        "library.moved_folder.undo.preview",
        "Preview the Undo of a takeover. Arguments: `move_id`. Result: `songs`, "
        "`saved_folders`, `settings`, `changed_songs` (they stop the Undo), `backup` "
        "(`made_already` when the copy from the takeover is still there), `seconds`, `blockers`, "
        "`can_undo` and `confirmation_id`. Safety: read-only.",
        {},
    ),
    (
        "library.moved_folder.undo.execute",
        "Undo a takeover while BeatNeat changed none of its songs at the new place. Arguments: "
        "`move_id` and the `confirmation_id` of `library.moved_folder.undo.preview`. Result: "
        "`state` and `backup`. Safety: never writes a music file. Changes everything in one step, "
        "so that a stop leaves the library as it was. Makes and verifies a copy of the library "
        "database first only when the copy from the takeover is gone. Every other write answers "
        "`writer_busy` during that step.",
        {"mutates_database": True, "confirmation": "preview_id"},
    ),
)


# ---- the calls ----------------------------------------------------------------------------------
def _permit(service: AutomationService) -> Callable[[Any], bool]:
    permit = WriterPermit.admit(service)
    if permit is None:
        raise NotTheWriter(
            "Another BeatNeat program has write access. Close it there and try again."
        )
    return permit.holds_in


def _takeover(
    service: AutomationService,
    may_write: Callable[[Any], bool] | None = None,
    controls: Any | None = None,
) -> FolderTakeover:
    run = getattr(controls, "run_id", None)
    return FolderTakeover(
        service.session_factory,
        service._settings(),
        database_path=service.paths.database_path,
        data_dir=service.paths.data_dir,
        may_write=may_write or (lambda _session: False),
        own_run=None if run is None else str(run),
    )


def _unless_stopped(
    controls: Any | None, work: Callable[[Mapping[str, Any]], Document]
) -> Document:
    """With the progress and Cancel of the run. Without a run, a stop is an error."""

    if controls is None:
        return work({})
    try:
        return work(controls.hooks("items"))
    except CheckStopped as stopped:
        return {"cancelled": True, "message": str(stopped)}


def comparison(move: FolderMove) -> Document:
    """One comparison or takeover as every interface shows it."""

    found = move.document
    return {
        "move_id": move.move_id,
        "state": move.state,
        "old_folder": move.old_root,
        "new_folder": move.new_root,
        "created_at": move.created_at,
        "compared_at": move.compared_at,
        "taken_at": move.taken_at,
        "undone_at": move.undone_at,
        **{
            name: found.get(name)
            for name in (
                "depth",
                "old_place",
                "still_there",
                "songs",
                "counts",
                "sample",
                "extra",
                "extra_files",
                "unreadable",
                "unreadable_places",
                "links",
                "link_places",
                "taken",
                "left_out",
            )
        },
    }


def moved_find(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    found = missing_folders(service.session_factory, service._settings())
    return {"folders": [folder.document() for folder in found]}


def moved_compare(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    depth = values.get("depth", "full")
    if depth not in DEPTHS:
        raise ValueError("`depth` must be `names`, `sample` or `full`.")
    old, new = _required_string(values, "old_folder"), _required_string(values, "new_folder")
    comparer = FolderComparer(
        service.session_factory, service._settings(), may_write=_permit(service)
    )
    return _unless_stopped(
        controls,
        lambda hooks: comparison(comparer.run(old, new, depth=cast("Depth", depth), **hooks)),
    )


def moved_status(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    wanted = values.get("move_id")
    with service.session_factory() as session:
        one = None if wanted is None else find_move(session, str(wanted))
        found = moves(session) if wanted is None else [one] if one is not None else []
    return {"moves": [comparison(move) for move in found]}


def moved_songs(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    move_id, limit = _required_string(values, "move_id"), _number(values, "limit", 100, _MAX_PAGE)
    after = _number(values, "after", 0, None)
    outcomes = (
        [name for name in OUTCOMES if name not in ("same", "record")]
        if values.get("outcomes") is None
        else list(_texts(values["outcomes"], "outcomes"))
    )
    if unknown := [name for name in outcomes if name not in OUTCOMES]:
        raise ValueError(f"`outcomes` can't be {unknown[0]!r}. Use {', '.join(OUTCOMES)}.")
    with service.session_factory() as session:
        move = find_move(session, move_id)
        if move is None:
            raise ValueError("There is no comparison with this ID.")
        songs = song_page(session, move.id, outcomes=outcomes, after=after, limit=limit)
    return {
        "songs": [{**song, "taken": bool(song["taken"])} for song in songs],
        "next_after": songs[-1]["record_id"] if len(songs) == limit else None,
    }


def moved_forget(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    move_id = _required_string(values, "move_id")
    with writing(service.session_factory, _permit(service)) as session:
        return {"forgotten": forget_comparison(session, move_id)}


def moved_takeover_preview(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    return _takeover(service).preview(
        _required_string(values, "move_id"), old_folder_is_gone=_flag(values, "old_folder_is_gone")
    )


def moved_takeover_execute(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    move, confirmed = (
        _required_string(values, "move_id"),
        _required_string(values, "confirmation_id"),
    )
    gone = _flag(values, "old_folder_is_gone")
    takeover = _takeover(service, _permit(service), controls)
    return _unless_stopped(
        controls,
        lambda hooks: takeover.take_over(move, confirmed, old_folder_is_gone=gone, **hooks),
    )


def moved_undo_preview(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    return _takeover(service).preview_undo(_required_string(values, "move_id"))


def moved_undo_execute(
    service: AutomationService, values: Mapping[str, Any], controls: Any | None
) -> Document:
    move, confirmed = (
        _required_string(values, "move_id"),
        _required_string(values, "confirmation_id"),
    )
    takeover = _takeover(service, _permit(service), controls)
    return _unless_stopped(controls, lambda hooks: takeover.undo(move, confirmed, **hooks))


def _number(values: Mapping[str, Any], name: str, default: int, most: int | None) -> int:
    value = values.get(name, default)
    least = 0 if most is None else 1
    if type(value) is not int or value < least or (most is not None and value > most):
        raise ValueError(
            f"`{name}` must be a whole number" + (f" from 1 to {most}." if most else ".")
        )
    return int(value)


# ---- HTTP and MCP -------------------------------------------------------------------------------
class MovedFolderCompareRequest(_Body):
    old_folder: str = Field(min_length=1, max_length=4096)
    new_folder: str = Field(min_length=1, max_length=4096)
    depth: _Depth = "full"


class MovedFolderRequest(_Body):
    move_id: str = Field(min_length=32, max_length=32)


class MovedFolderSongsRequest(MovedFolderRequest):
    outcomes: list[_Outcome] | None = None
    after: int = Field(default=0, ge=0, strict=True)
    limit: int = Field(default=100, ge=1, le=_MAX_PAGE, strict=True)


class MovedFolderTakeoverPreviewRequest(MovedFolderRequest):
    old_folder_is_gone: bool = Field(default=False, strict=True)


class MovedFolderTakeoverRequest(MovedFolderTakeoverPreviewRequest):
    confirmation_id: str = Field(min_length=64, max_length=64)


class MovedFolderUndoRequest(MovedFolderRequest):
    confirmation_id: str = Field(min_length=64, max_length=64)


def add_moved_folder_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    """The routes of ``library.moved_folder.*``."""

    def run(operation: str, request: _Body | None = None) -> dict[str, Any]:
        arguments = {} if request is None else request.model_dump(mode="json", exclude_none=True)
        result: dict[str, Any] = refusals_as_400(lambda: service.invoke(operation, arguments))
        return result

    @app.get("/v1/library/moved-folder/find", tags=["library"], dependencies=dependencies)
    def library_moved_folder_find() -> dict[str, Any]:
        """The library folders without their songs, and where the songs may be now."""
        return run("library.moved_folder.find")

    @app.post("/v1/library/moved-folder/compare", tags=["library"], dependencies=dependencies)
    def library_moved_folder_compare(request: MovedFolderCompareRequest) -> dict[str, Any]:
        """Compare a folder that moved with its new place, song by song."""
        return run("library.moved_folder.compare", request)

    @app.get("/v1/library/moved-folder/status", tags=["library"], dependencies=dependencies)
    def library_moved_folder_status(
        move_id: str | None = Query(default=None, min_length=32, max_length=32),
    ) -> dict[str, Any]:
        """The comparisons and takeovers, newest first."""
        request = None if move_id is None else MovedFolderRequest(move_id=move_id)
        return run("library.moved_folder.status", request)

    @app.post("/v1/library/moved-folder/songs", tags=["library"], dependencies=dependencies)
    def library_moved_folder_songs(request: MovedFolderSongsRequest) -> dict[str, Any]:
        """The songs of a comparison, first those that are not the same."""
        return run("library.moved_folder.songs", request)

    @app.post("/v1/library/moved-folder/forget", tags=["library"], dependencies=dependencies)
    def library_moved_folder_forget(request: MovedFolderRequest) -> dict[str, Any]:
        """Drop a comparison that nothing was taken over from."""
        return run("library.moved_folder.forget", request)

    @app.post(
        "/v1/library/moved-folder/takeover/preview", tags=["library"], dependencies=dependencies
    )
    def library_moved_folder_takeover_preview(
        request: MovedFolderTakeoverPreviewRequest,
    ) -> dict[str, Any]:
        """Preview what a takeover changes."""
        return run("library.moved_folder.takeover.preview", request)

    @app.post(
        "/v1/library/moved-folder/takeover/execute", tags=["library"], dependencies=dependencies
    )
    def library_moved_folder_takeover_execute(
        request: MovedFolderTakeoverRequest,
    ) -> dict[str, Any]:
        """Give the songs their new place in BeatNeat. No music file changes."""
        return run("library.moved_folder.takeover.execute", request)

    @app.post("/v1/library/moved-folder/undo/preview", tags=["library"], dependencies=dependencies)
    def library_moved_folder_undo_preview(request: MovedFolderRequest) -> dict[str, Any]:
        """Preview the Undo of a takeover."""
        return run("library.moved_folder.undo.preview", request)

    @app.post("/v1/library/moved-folder/undo/execute", tags=["library"], dependencies=dependencies)
    def library_moved_folder_undo_execute(request: MovedFolderUndoRequest) -> dict[str, Any]:
        """Undo a takeover. No music file changes."""
        return run("library.moved_folder.undo.execute", request)


def add_moved_folder_tools(server: MCPServer, service: Any, present: Callable[..., Any]) -> None:
    """The MCP tools of the same operations."""

    from mcp.types import ToolAnnotations

    reads = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
    prepares = ToolAnnotations(read_only_hint=False, destructive_hint=False)
    changes = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)

    def invoke(operation: str, **arguments: Any) -> dict[str, Any]:
        result: dict[str, Any] = service.invoke(operation, present(**arguments))
        return result

    @server.tool(annotations=reads)
    def library_moved_folder_find() -> dict[str, Any]:
        """The library folders without their songs, and where the songs may be now."""
        return invoke("library.moved_folder.find")

    @server.tool(annotations=prepares)
    def library_moved_folder_compare(
        old_folder: str, new_folder: str, depth: _Depth = "full"
    ) -> dict[str, Any]:
        """Compare a library folder that moved with its new place, song by song. `sample` and
        `names` are quick first looks. A takeover needs `full`, which can take long: submit it as
        a run."""
        return invoke(
            "library.moved_folder.compare",
            old_folder=old_folder,
            new_folder=new_folder,
            depth=depth,
        )

    @server.tool(annotations=reads)
    def library_moved_folder_status(move_id: str | None = None) -> dict[str, Any]:
        """The comparisons and takeovers of moved folders, newest first."""
        return invoke("library.moved_folder.status", move_id=move_id)

    @server.tool(annotations=reads)
    def library_moved_folder_songs(
        move_id: str,
        outcomes: list[_Outcome] | None = None,
        after: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        """The songs of a comparison: without `outcomes`, those that are not the same."""
        return invoke(
            "library.moved_folder.songs",
            move_id=move_id,
            outcomes=outcomes,
            after=after,
            limit=limit,
        )

    @server.tool(annotations=prepares)
    def library_moved_folder_forget(move_id: str) -> dict[str, Any]:
        """Drop a comparison that nothing was taken over from."""
        return invoke("library.moved_folder.forget", move_id=move_id)

    @server.tool(annotations=reads)
    def library_moved_folder_takeover_preview(
        move_id: str, old_folder_is_gone: bool = False
    ) -> dict[str, Any]:
        """Preview what a takeover changes. Leave old_folder_is_gone false. Only the person
        can confirm in BeatNeat that the old folder is gone for good."""
        return invoke(
            "library.moved_folder.takeover.preview",
            move_id=move_id,
            old_folder_is_gone=old_folder_is_gone,
        )

    @server.tool(annotations=changes)
    def library_moved_folder_takeover_execute(
        move_id: str, confirmation_id: str, old_folder_is_gone: bool = False
    ) -> dict[str, Any]:
        """Give the songs of a moved folder their new place in BeatNeat, with everything it knows
        of them. Leave old_folder_is_gone false. No music file changes."""
        return invoke(
            "library.moved_folder.takeover.execute",
            move_id=move_id,
            confirmation_id=confirmation_id,
            old_folder_is_gone=old_folder_is_gone,
        )

    @server.tool(annotations=reads)
    def library_moved_folder_undo_preview(move_id: str) -> dict[str, Any]:
        """Preview the Undo of a takeover."""
        return invoke("library.moved_folder.undo.preview", move_id=move_id)

    @server.tool(annotations=changes)
    def library_moved_folder_undo_execute(move_id: str, confirmation_id: str) -> dict[str, Any]:
        """Undo a takeover while BeatNeat changed none of its songs at the new place."""
        return invoke(
            "library.moved_folder.undo.execute", move_id=move_id, confirmation_id=confirmation_id
        )


__all__ = [
    "MOVED",
    "MOVED_FOLDER_CATALOG",
    "add_moved_folder_routes",
    "add_moved_folder_tools",
    "comparison",
    "moved_compare",
    "moved_find",
    "moved_forget",
    "moved_songs",
    "moved_status",
    "moved_takeover_execute",
    "moved_takeover_preview",
    "moved_undo_execute",
    "moved_undo_preview",
]
