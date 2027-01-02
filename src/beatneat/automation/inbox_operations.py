"""The choices and the permission of each Inbox folder, for the server and connected programs.

No call here gives a permission or passes ``in_window`` on: only a click in the window allows a
folder to work by itself (tests/unit/automation/test_v0913_inbox_operations.py). So a change that
allows more than the person allowed makes the folder prepare only until the person answers.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, Self

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, model_validator

from beatneat.application.inbox_rules import InboxRules
from beatneat.application.standing_permission import PermissionLine
from beatneat.db.inbox_repository import InboxRepository
from beatneat.domain.inbox import FOLDER_CHOICES, InboxFolder, Wider, choices_document

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from beatneat.automation.service import AutomationService

LIST: Final = "library.intake.folders.list"
UPDATE: Final = "library.intake.folders.update"
PREVIEW: Final = "library.intake.permission.preview"
WITHDRAW: Final = "library.intake.permission.withdraw"
_ITEM: Final = (
    "`folder`, `choices`, `own` (the choices it has for itself), `permission` (`none`, `given`, "
    "`asks`, `withdrawn` or `ended`), `works_by_itself`, `given_at`, `new` (what allows more "
    "than the person allowed, each with `name`, `allowed` and `now`) and `problem` (why it "
    "prepares only although its choices say more, or null)"
)

# Name, summary and flags of each operation, for the service's catalog.
INBOX_CATALOG: Final[tuple[tuple[str, str, dict[str, Any]], ...]] = (
    (
        LIST,
        "List the Inbox folders with the choices that count for each one, its permission and its "
        f"songs. Result: `items`, each with {_ITEM}, `songs` (how many in each state) and "
        "`arrived_today`, and `count`. Safety: read-only.",
        {},
    ),
    (
        UPDATE,
        "Change choices of one Inbox folder. Supply `folder` and at least one setting in "
        "`choices`. Only named settings change. Use null to return to the shared setting. "
        f"Unknown names or wrong types stop the change. Result: {_ITEM}, and `saved`. "
        "Check `problem` for a missing destination, playlist program or playlist folder. "
        "Safety: saves "
        "the choices and changes no file. It never gives a permission: when a choice allows more "
        "than the person allowed, the folder prepares only until they answer in the window.",
        {"mutates_database": True},
    ),
    (
        PREVIEW,
        "Show what an Inbox folder would be allowed to do by itself, as the window asks it. "
        "Arguments: `folder`. Result: `folder`, `may`, `asks` and `never` (lines with `key` and "
        "`text`), `new`, `problem` (why it can't be allowed now, or null) and `given_in`. Safety: "
        "read-only. Only a click in the window gives the permission; no operation can.",
        {},
    ),
    (
        WITHDRAW,
        "Take the permission of an Inbox folder back. It counts from the next write; the folder "
        f"then prepares only. Arguments: `folder`. Result: {_ITEM}. Safety: saves the answer and "
        "changes no file. What was filed can still be undone.",
        {"mutates_database": True},
    ),
)


INBOX_RUN_CATALOG: Final[tuple[tuple[str, str, dict[str, Any]], ...]] = (
    (
        "library.intake.status",
        "Show the last check, next check and waiting songs for each Inbox folder. Result: "
        "`folders`. While checking, `progress` includes `total`, `filed`, `waits` and "
        "`removed` for this check. Safety: no media changes.",
        {},
    ),
    (
        "library.intake.arrivals.list",
        "List up to 100 arrivals with the step and reason for each song. Arguments: "
        "`folder`, `state`, `limit`, `offset`. Use `by_run` without "
        "`state` for up to 12 runs. Result: `total`, `items`. Songs include file tags, "
        "`question`, `answer` and `compare_path` when saved. Optional `album_limits` gives "
        "the reasons for unavailable choices at the last check. Use the original `path` for "
        "Undo, not `library_path`. Safety: no media "
        "changes.",
        {},
    ),
    (
        "library.intake.pause",
        "Pause an Inbox folder after the current song. Arguments: `folder`. Result: "
        "`folder`, `paused`. Safety: no media changes.",
        {"mutates_database": True},
    ),
    (
        "library.intake.resume",
        "Continue checking an Inbox folder under its current permission. Arguments: "
        "`folder`. Result: `folder`, `paused`. Safety: no media changes.",
        {"mutates_database": True},
    ),
    (
        "library.intake.answer.preview",
        "Compare one waiting Inbox song with its library copy. Arguments: `song` (original "
        "path), `keep` (new, old or both), `tags` (old, new or new_fill_gaps for a "
        "replacement). Result: `status`, `effects`, file identities and a single-use "
        "`confirmation_id` when ready. An album refusal names the `blocked_choice` and "
        "explains why in `effects`. A stopped folder returns `resume: true`. "
        "The ready `comparison` gives `incoming` and `library` "
        "with `format`, `lossless`, `bitrate_kbps`, `size_bytes` and `duration_seconds`. "
        "`better` is incoming, library or null if there is no clear winner. Safety: reads only.",
        {},
    ),
    (
        "library.intake.answer.execute",
        "Confirm one Inbox comparison and continue this song. Arguments: `confirmation_id`. "
        "Result: `status`, `message` if waiting. Safety: checks both files again and uses "
        "the run's backups and Undo. No change to folder permissions.",
        {
            "mutates_database": True,
            "mutates_media": True,
            "uses_network": True,
            "confirmation": "confirmation_id",
        },
    ),
    (
        "library.intake.undo.preview",
        "Show which songs can go back to the Inbox and which must stay. Arguments: "
        "`run_id`, `song`. Result: `status`, `items`, `left`, `confirmation_id` when ready. "
        "`playlist_entries` lists other places at risk when a song leaves the library "
        "(`program`, `playlist_id`, `playlist`, `path`, `title`, `count`). "
        "`playlists_unchecked` names programs BeatNeat could not fully check. "
        "Safety: show both lists before confirming. No media changes.",
        {"mutates_database": True, "uses_network": True},
    ),
    (
        "library.intake.undo.execute",
        "Return the reviewed songs to the Inbox and undo their changes. Arguments: "
        "`confirmation_id`. Result: `status`, `count`, `left`. Safety: requires the single- "
        "use preview.",
        {
            "mutates_media": True,
            "mutates_database": True,
            "uses_network": True,
            "confirmation": "confirmation_id",
        },
    ),
)


class InboxArrivalsListRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder: str | None = None
    state: str | None = None
    limit: int = 100
    offset: int = 0
    by_run: bool = False


class InboxAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    song: str = Field(min_length=1, max_length=32767)
    keep: Literal["new", "old", "both"]
    tags: Literal["old", "new", "new_fill_gaps"]


class InboxUndoPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    song: str | None = None


class InboxUndoExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str


def run_check(service: AutomationService, values: dict[str, Any], controls: Any) -> dict[str, Any]:
    from beatneat.automation import inbox_run
    from beatneat.automation.intake_operations import RUN

    if values.get("folder") is not None:
        _path(values.get("folder"))
    if controls is None:
        # The foreground CLI also records a run. Keep the caller's authority in the worker.
        return _worker(lambda: service.submit_operation_run(RUN, values))
    hooks = controls.hooks("items")

    def report(done: int, total: int, step: str) -> None:
        if hooks["is_cancelled"]():
            raise InterruptedError
        hooks["progress"](done, total, step)

    try:
        result = inbox_run.tick(
            service,
            transport="schedule" if controls.transport == "schedule" else "manual",
            folder=_path(values.get("folder")) if values.get("folder") else None,
            checkpoint=report,
        )
    except InterruptedError:
        return {"status": "cancelled", "cancelled": True}
    return {
        **result,
        "count": sum(item.get("count", 0) for item in result.get("folders", [])),
        "cancelled": hooks["is_cancelled"](),
    }


def _worker(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="inbox") as worker:
        return worker.submit(copy_context().run, call).result()


_desktop: ContextVar[bool] = ContextVar("inbox_window_answer", default=False)


def desktop_answer(service: AutomationService, confirmation_id: str) -> dict[str, Any]:
    """Record the origin separately from caller-supplied arguments."""
    token = _desktop.set(True)
    try:
        return service.invoke("library.intake.answer.execute", {"confirmation_id": confirmation_id})
    finally:
        _desktop.reset(token)


def inbox_action(
    service: AutomationService, operation: str, body: dict[str, Any], *, actor: str = "automation"
) -> dict[str, Any]:
    from beatneat.automation import inbox_run

    def perform() -> dict[str, Any]:
        if operation == "library.intake.status":
            return inbox_run.status(service)
        if operation == "library.intake.arrivals.list":
            args = InboxArrivalsListRequest.model_validate(body)
            return inbox_run.arrivals_list(
                service,
                _path(args.folder) if args.folder else None,
                state=body.get("state"),
                limit=args.limit,
                offset=args.offset,
                by_run=args.by_run,
            )
        if operation == "library.intake.answer.preview":
            from beatneat.automation.inbox_answer import preview as compare

            args_copy = InboxAnswerRequest.model_validate(body)
            return compare(service, Path(args_copy.song), args_copy.keep, args_copy.tags)
        if operation == "library.intake.answer.execute":
            from beatneat.automation.inbox_answer import execute as confirm

            return confirm(
                service,
                InboxUndoExecuteRequest.model_validate(body).confirmation_id,
                "desktop" if _desktop.get() and actor == "automation" else actor,
            )
        if operation == "library.intake.undo.preview":
            preview = InboxUndoPreviewRequest.model_validate(body)
            return inbox_run.undo_preview(
                service, run_id=preview.run_id, song=Path(preview.song) if preview.song else None
            )
        if operation == "library.intake.undo.execute":
            execute = InboxUndoExecuteRequest.model_validate(body)
            return inbox_run.undo_execute(service, confirmation_id=execute.confirmation_id)
        folder = _path(body.get("folder"))
        if folder not in {row.path for row in InboxRules(service.session_factory).folders()}:
            from beatneat.application.inbox_rules import NOT_A_FOLDER

            raise ValueError(NOT_A_FOLDER)
        paused = operation == "library.intake.pause"
        (inbox_run.pause if paused else inbox_run.resume)(service, folder)
        return {"folder": str(folder), "paused": paused}

    return _worker(perform)


def start_monitor(
    service: Callable[[], AutomationService],
    *,
    transport: str,
    paused: Callable[[], bool],
    report: Callable[[str], None] | None,
    first_delay_seconds: float = 60.0,
) -> Any:
    from datetime import UTC, datetime

    from beatneat.automation import inbox_run
    from beatneat.automation.intake_operations import submit_scheduled_intake
    from beatneat.automation.overnight_measure_operations import OvernightMeasureMonitor

    def look() -> dict[str, Any]:
        writer = service()
        now = datetime.now(UTC)
        if not inbox_run.due(writer, now):
            return {"status": "early"}
        identifier = submit_scheduled_intake(writer, now)
        return {"status": "started" if identifier else "busy", "run_id": identifier}

    monitor = OvernightMeasureMonitor(
        tick=look,
        paused=paused,
        poll_seconds=60,
        first_delay_seconds=first_delay_seconds,
        report=report,
        thread_name="beatneat-inbox",
        label="Inbox folders",
    )
    monitor.start()
    return monitor


def list_folders(service: AutomationService) -> dict[str, Any]:
    """Every Inbox folder with its choices, its permission and how many songs are where."""

    folders = InboxRules(service.session_factory).folders()
    with service.session_factory() as session:
        songs = InboxRepository(session)
        items = [
            {
                **_folder(folder),
                "songs": _states(songs, folder.path),
                "arrived_today": songs.today(folder.path),
            }
            for folder in folders
        ]
    return {"items": items, "count": len(items)}


def update_folder(
    service: AutomationService, folder: str, choices: Mapping[str, Any]
) -> dict[str, Any]:
    """Save choices of one folder. None as a value goes back to the choice for all folders."""

    if not isinstance(choices, Mapping) or not choices:
        raise ValueError("Name at least one choice to change.")
    unknown = sorted(str(name) for name in choices if name not in FOLDER_CHOICES)
    if unknown:
        raise ValueError(f"An Inbox folder has no choice of its own for: {', '.join(unknown)}.")
    change = InboxRules(service.session_factory).change(_path(folder), choices)
    from beatneat.application.inbox_rules import choice_problem

    return {
        **_folder(change.folder),
        "problem": change.folder.problem or choice_problem(change.folder.choices),
        "saved": sorted(change.saved),
    }


def preview_permission(service: AutomationService, folder: str) -> dict[str, Any]:
    """What the window would ask the person. The answer can only be given there."""

    shown = InboxRules(service.session_factory).preview_permission(_path(folder))
    return {
        "folder": folder,
        "may": _lines(shown.may),
        "asks": _lines(shown.asks),
        "never": _lines(shown.never),
        "new": _wider(shown.new),
        "problem": shown.problem,
        "given_in": "window",
    }


def withdraw_permission(service: AutomationService, folder: str) -> dict[str, Any]:
    """Take the permission back. The folder prepares only from the next write on."""

    return _folder(InboxRules(service.session_factory).withdraw_permission(_path(folder)))


class InboxFolderChoices(BaseModel):
    """Only the names supplied change. An explicit null resets that choice."""

    model_config = ConfigDict(extra="forbid", strict=True)

    destination: str | None = None
    check_schedule: str | None = None
    check_time: str | None = None
    album_wait_minutes: int | None = None
    mode: str | None = None
    repair: bool | None = None
    tempo_key: bool | None = None
    mood: bool | None = None
    loudness: str | None = None
    tags: bool | None = None
    move: bool | None = None
    unsure_album: str | None = None
    copies: str | None = None
    copy_tags: str | None = None
    playlist: str | None = None
    playlist_programs: list[str] | None = None
    playlist_folder: str | None = None
    playlist_ids: list[list[str]] | None = None
    daily_limit: int | None = None

    @model_validator(mode="after")
    def require_choice(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("Name at least one choice to change.")
        return self


class InboxFolderUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder: str = Field(min_length=1, max_length=32_767)
    choices: InboxFolderChoices


class InboxFolderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder: str = Field(min_length=1, max_length=32_767)


def add_inbox_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    """The HTTP routes of these operations."""

    def run(operation: str, request: BaseModel | None = None) -> dict[str, Any]:
        values = (
            {}
            if request is None
            else request.model_dump(mode="json", exclude_unset=operation == UPDATE)
        )
        result: dict[str, Any] = refusals_as_400(lambda: service.invoke(operation, values))
        return result

    @app.get("/v1/library/intake/folders/list", tags=["library"], dependencies=dependencies)
    def library_intake_folders_list() -> dict[str, Any]:
        """The Inbox folders with their choices, permission and songs."""
        return run(LIST)

    @app.post("/v1/library/intake/folders/update", tags=["library"], dependencies=dependencies)
    def library_intake_folders_update(request: InboxFolderUpdateRequest) -> dict[str, Any]:
        """Change choices of one Inbox folder. This never gives a permission."""
        return run(UPDATE, request)

    @app.post("/v1/library/intake/permission/preview", tags=["library"], dependencies=dependencies)
    def library_intake_permission_preview(request: InboxFolderRequest) -> dict[str, Any]:
        """What the folder would be allowed to do. The person answers in the window."""
        return run(PREVIEW, request)

    @app.post("/v1/library/intake/permission/withdraw", tags=["library"], dependencies=dependencies)
    def library_intake_permission_withdraw(request: InboxFolderRequest) -> dict[str, Any]:
        """Take the permission of an Inbox folder back."""
        return run(WITHDRAW, request)

    @app.get("/v1/library/intake/status", tags=["library"], dependencies=dependencies)
    def library_intake_status() -> dict[str, Any]:
        """Show the last check, next check and waiting songs for each Inbox folder."""
        return run("library.intake.status")

    @app.post("/v1/library/intake/arrivals/list", tags=["library"], dependencies=dependencies)
    def library_intake_arrivals_list(request: InboxArrivalsListRequest) -> dict[str, Any]:
        """List up to 100 arrivals with the step and reason for each song."""
        return run("library.intake.arrivals.list", request)

    @app.post("/v1/library/intake/pause", tags=["library"], dependencies=dependencies)
    def library_intake_pause(request: InboxFolderRequest) -> dict[str, Any]:
        """Pause an Inbox folder after the current song."""
        return run("library.intake.pause", request)

    @app.post("/v1/library/intake/resume", tags=["library"], dependencies=dependencies)
    def library_intake_resume(request: InboxFolderRequest) -> dict[str, Any]:
        """Continue checking an Inbox folder under its current permission."""
        return run("library.intake.resume", request)

    @app.post("/v1/library/intake/answer/preview", tags=["library"], dependencies=dependencies)
    def library_intake_answer_preview(request: InboxAnswerRequest) -> dict[str, Any]:
        """Show what keeping one copy or both will do."""
        return run("library.intake.answer.preview", request)

    @app.post("/v1/library/intake/answer/execute", tags=["library"], dependencies=dependencies)
    def library_intake_answer_execute(request: InboxUndoExecuteRequest) -> dict[str, Any]:
        """Confirm this comparison once."""
        return run("library.intake.answer.execute", request)

    @app.post("/v1/library/intake/undo/preview", tags=["library"], dependencies=dependencies)
    def library_intake_undo_preview(request: InboxUndoPreviewRequest) -> dict[str, Any]:
        """Show songs going back or staying, playlist_entries at risk and playlists_unchecked."""
        return run("library.intake.undo.preview", request)

    @app.post("/v1/library/intake/undo/execute", tags=["library"], dependencies=dependencies)
    def library_intake_undo_execute(request: InboxUndoExecuteRequest) -> dict[str, Any]:
        """Return the reviewed songs to the Inbox and undo their changes."""
        return run("library.intake.undo.execute", request)


def add_inbox_tools(server: MCPServer, service: Any) -> None:
    """The MCP tools of the same operations."""

    from mcp.types import ToolAnnotations

    looks = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
    saves = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)

    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = service.invoke(operation, arguments)
        return result

    @server.tool(annotations=looks)
    def library_intake_folders_list() -> dict[str, Any]:
        """The Inbox folders with the choices that count, the permission and the songs of each."""
        return invoke(LIST, {})

    @server.tool(annotations=saves)
    def library_intake_folders_update(folder: str, choices: InboxFolderChoices) -> dict[str, Any]:
        """Change choices of one Inbox folder by name; null goes back to the choice for all
        folders. A choice that allows more makes the folder prepare only until the person answers
        in BeatNeat's window."""
        return invoke(UPDATE, {"folder": folder, "choices": choices.model_dump(exclude_unset=True)})

    @server.tool(annotations=looks)
    def library_intake_permission_preview(folder: str) -> dict[str, Any]:
        """What an Inbox folder would be allowed to do by itself. Only the person can allow it, in
        BeatNeat's window."""
        return invoke(PREVIEW, {"folder": folder})

    @server.tool(annotations=saves)
    def library_intake_permission_withdraw(folder: str) -> dict[str, Any]:
        """Take the permission of an Inbox folder back, so that it prepares only. Only the person
        can give it again."""
        return invoke(WITHDRAW, {"folder": folder})

    @server.tool(annotations=looks)
    def library_intake_status() -> dict[str, Any]:
        """Show the last check, next check and waiting songs for each Inbox folder."""
        return invoke("library.intake.status", {})

    @server.tool(annotations=looks)
    def library_intake_arrivals_list(
        folder: str | None = None,
        state: str | None = None,
        limit: int = 100,
        offset: int = 0,
        by_run: bool = False,
    ) -> dict[str, Any]:
        """List up to 100 arrivals with the step and reason for each song."""
        return invoke(
            "library.intake.arrivals.list",
            {"folder": folder, "state": state, "limit": limit, "offset": offset, "by_run": by_run},
        )

    @server.tool(annotations=saves)
    def library_intake_pause(folder: str) -> dict[str, Any]:
        """Pause an Inbox folder after the current song."""
        return invoke("library.intake.pause", {"folder": folder})

    @server.tool(annotations=saves)
    def library_intake_resume(folder: str) -> dict[str, Any]:
        """Continue checking an Inbox folder under its current permission."""
        return invoke("library.intake.resume", {"folder": folder})

    @server.tool(annotations=looks)
    def library_intake_answer_preview(
        song: str, keep: Literal["new", "old", "both"], tags: Literal["old", "new", "new_fill_gaps"]
    ) -> dict[str, Any]:
        """Show what keeping one copy or both will do."""
        return invoke("library.intake.answer.preview", {"song": song, "keep": keep, "tags": tags})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_intake_answer_execute(confirmation_id: str) -> dict[str, Any]:
        """Confirm this comparison once."""
        return invoke("library.intake.answer.execute", {"confirmation_id": confirmation_id})

    @server.tool(annotations=saves)
    def library_intake_undo_preview(run_id: str, song: str | None = None) -> dict[str, Any]:
        """Show songs going back or staying, playlist_entries at risk and playlists_unchecked."""
        return invoke("library.intake.undo.preview", {"run_id": run_id, "song": song})

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True))
    def library_intake_undo_execute(confirmation_id: str) -> dict[str, Any]:
        """Return the reviewed songs to the Inbox and undo their changes."""
        return invoke("library.intake.undo.execute", {"confirmation_id": confirmation_id})


def _path(folder: object) -> Path:
    if not isinstance(folder, str) or not folder.strip():
        raise ValueError("Name the Inbox folder.")
    return Path(folder)


def _states(songs: InboxRepository, folder: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for (_step, state), number in songs.counts(folder).items():
        counts[state] = counts.get(state, 0) + number
    return counts


def _folder(folder: InboxFolder) -> dict[str, Any]:
    return {
        "folder": str(folder.path),
        "choices": choices_document(folder.choices),
        "own": sorted(folder.own),
        "permission": folder.permission,
        "works_by_itself": folder.permission == "given" and folder.choices.mode != "prepare_only",
        "given_at": None if folder.given_at is None else folder.given_at.isoformat(),
        "new": _wider(folder.asks),
        "problem": folder.problem,
    }


def _wider(rows: Sequence[Wider]) -> list[dict[str, str]]:
    return [{"name": row.name, "allowed": row.allowed, "now": row.now} for row in rows]


def _lines(lines: Sequence[PermissionLine]) -> list[dict[str, str]]:
    return [{"key": line.key, "text": line.text} for line in lines]


__all__ = [
    "INBOX_CATALOG",
    "LIST",
    "PREVIEW",
    "UPDATE",
    "WITHDRAW",
    "add_inbox_routes",
    "add_inbox_tools",
    "list_folders",
    "preview_permission",
    "update_folder",
    "withdraw_permission",
]
