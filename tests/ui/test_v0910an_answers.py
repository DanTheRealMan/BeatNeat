"""0.9.10: the answer to a start, a Continue, a Pause or a Cancel gets lost, or it is refused
because the run has ended elsewhere. Every page then follows the run that is really there, with its
Undo, and says that there was no answer only when there is none. ``start_run``, ``continue_run`` and
``stop_run`` in ``ui/tool_server_service.py`` are the one place for it."""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget
from sqlalchemy.exc import OperationalError
from tests.ui import test_audio_trim_page as trim
from tests.ui import test_format_conversion_page as conversion
from tests.ui import test_v0910r_measuring_honest as measuring
from tests.ui.test_audio_trim_page import open_page
from tests.ui.test_v0910r_measuring_honest import _quick, opened
from tests.ui.test_v0910v_conversion_ends import _converting, _known, _said, _songs
from tests.ui.test_v0910v_trim_goes_on import _paused

import beatneat.ui
from beatneat.automation.desktop_server import (
    DesktopRunUnconfirmed,
    DesktopServerDisconnected,
    DesktopServerRefused,
    DesktopServerUnavailable,
)
from beatneat.ui import tool_server_service
from beatneat.ui.checkup_job import CheckupJob
from beatneat.ui.duplicate_removal_job import DuplicateRemovalJob
from beatneat.ui.operation_run_job import OperationCall, OperationRunJob
from beatneat.ui.tool_server_service import (
    ServerRuns,
    ToolServerService,
    continue_run,
    start_run,
    stop_run,
)

__all__ = ["_quick", "open_page", "opened"]

FIRST, SECOND = "1" * 32, "2" * 32
CONFIRMATION = "c" * 64
NO_ANSWER = (
    "The background server did not return a usable response. Check Activity before trying again."
)
LATER = "9999-01-01T00:00:00+00:00"
BEFORE = "2026-12-01T00:00:00+00:00"


def _doc(run_id: str, status: str, **values: Any) -> dict[str, Any]:
    controls = {"resume": status in {"paused", "interrupted"}, "cancel": True, "pause": True}
    return {
        "run_id": run_id,
        "operation": "library.sound",
        "status": status,
        "control": None,
        "submitted_at": LATER,
        "arguments": {},
        "progress": {"done": 1, "total": 2, "percent": 50},
        "controls": controls,
        **values,
    }


class _Database:
    """The runs that this window reads from its own database. It may not write."""

    def __init__(self, *runs: dict[str, Any]) -> None:
        self.runs = list(runs)

    def derived_writes_allowed(self) -> bool:
        return False

    def list_operation_runs(self, *, operation: str, limit: int, **_named: Any) -> dict[str, Any]:
        found = [run for run in self.runs if run["operation"] == operation]
        return {"runs": found[:limit]}

    def get_operation_run(self, run_id: str, **_named: Any) -> dict[str, Any]:
        for run in self.runs:
            if run["run_id"] == run_id:
                return run
        raise LookupError(f"Unknown operation run: {run_id}")


class _Cut:
    """A server whose connection breaks with each request that changes something. ``arrives`` does
    what the request asked for before that; without it nothing arrived."""

    def __init__(self, arrives: Callable[..., Any] | None = None, error: Any = None) -> None:
        self.arrives, self.error = arrives, error or DesktopServerDisconnected(NO_ANSWER)
        self.asked: list[tuple[Any, ...]] = []
        self.followed = SimpleNamespace(
            follow=lambda _server, run: self.asked.append(("follow", run["run_id"]))
        )
        self.away = False

    def _lost(self, *request: Any) -> dict[str, Any]:
        self.asked.append(request)
        if self.arrives is not None:
            self.arrives(*request)
        raise self.error

    def submit(self, operation: str, arguments: Any) -> dict[str, Any]:
        return self._lost("submit", operation, dict(arguments))

    def resume(self, run_id: str, arguments: Any = None) -> dict[str, Any]:
        return self._lost("resume", run_id, arguments)

    def control(self, run_id: str, how: str) -> dict[str, Any]:
        return self._lost(how, run_id)

    def call(self, operation: str, arguments: Any, **_named: Any) -> dict[str, Any]:
        return self._lost(operation.rpartition(".")[2], arguments["run_id"])

    def get(self, run_id: str, **_named: Any) -> dict[str, Any]:
        raise DesktopServerUnavailable("The background server is not running.")


def _here(error: Exception, *runs: dict[str, Any]) -> Any:
    """This window's own service. It writes, and refuses what it is asked for."""

    def refuse(*_named: Any, **_values: Any) -> dict[str, Any]:
        raise error

    database = _Database(*runs)
    return SimpleNamespace(
        operation_runs=SimpleNamespace(background=False, stop=lambda: None),
        derived_writes_allowed=lambda: True,
        list_operation_runs=database.list_operation_runs,
        get_operation_run=database.get_operation_run,
        submit_operation_run=refuse,
        resume_operation_run=refuse,
        pause_operation_run=refuse,
        cancel_operation_run=refuse,
    )


def _place(where: str, error: Exception, *runs: dict[str, Any]) -> Any:
    database: Any = _Database(*runs)
    server: Any = _Cut(error=error)
    if where == "here":
        return _here(error, *runs)
    return (ServerRuns if where == "a run job" else ToolServerService)(database, server)


PLACES = ["here", "a run job", "a page"]

# The three shared calls ---------------------------------------------------------------------------


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize("error", [DesktopServerDisconnected(NO_ANSWER), DesktopRunUnconfirmed()])
def test_a_start_is_found_by_its_confirmation(where: str, error: Exception) -> None:
    operation, asked = "library.leveling.execute", {"confirmation_id": CONFIRMATION}
    stored = {**asked, "added": "by the server"}
    begun = _doc(SECOND, "running", operation=operation, arguments=stored)
    older = _doc(FIRST, "completed", operation=operation, arguments=stored, submitted_at=BEFORE)
    service = _place(where, error, begun, older)
    assert start_run(service, operation, asked)["run_id"] == SECOND
    if where != "here":
        assert service._server.asked == [("submit", operation, asked), ("follow", SECOND)]

    # An older one and another one don't count, and nothing is started again.
    other = {**begun, "arguments": {"confirmation_id": "d" * 64}}
    service = _place(where, error, other, older)
    with pytest.raises(type(error)):
        start_run(service, operation, asked)
    if where != "here":
        assert service._server.asked == [("submit", operation, asked)]


@pytest.mark.parametrize("where", PLACES)
def test_a_start_without_a_confirmation_is_found_only_by_the_same_choices(where: str) -> None:
    operation = "library.leveling.measure"
    begun = _doc(FIRST, "running", operation=operation, arguments={"paths": ["M:/One.flac"]})
    error = DesktopServerDisconnected(NO_ANSWER)
    service = _place(where, error, begun)
    assert start_run(service, operation, {"paths": ("M:/One.flac",)})["run_id"] == FIRST
    for others in ({}, {"paths": ["M:/Two.flac"]}):
        with pytest.raises(DesktopServerDisconnected, match="Check Activity before trying again"):
            start_run(service, operation, others)


@pytest.mark.parametrize("where", PLACES)
def test_a_server_that_was_asked_nothing_starts_nothing(where: str) -> None:
    """Its answer was never waited for: a run with this confirmation is another one."""

    begun = _doc(FIRST, "running", arguments={"confirmation_id": CONFIRMATION})
    service = _place(where, DesktopServerUnavailable("The database writer changed."), begun)
    operation = "library.leveling.execute"
    with pytest.raises(DesktopServerUnavailable, match="The database writer changed"):
        start_run(service, operation, {"confirmation_id": CONFIRMATION})


@pytest.mark.parametrize("where", PLACES)
def test_the_first_reason_stands_when_the_database_cannot_be_read(where: str) -> None:
    def locked(*_named: Any, **_values: Any) -> dict[str, Any]:
        raise OperationalError("select", {}, Exception("database is locked"))

    error = DesktopServerDisconnected(NO_ANSWER)
    service = _place(where, error)
    local = service if where == "here" else service._local
    local.get_operation_run = local.list_operation_runs = locked
    asked = {"confirmation_id": CONFIRMATION}
    calls: list[Callable[[], Any]] = [
        lambda: start_run(service, "library.leveling.execute", asked),
        lambda: continue_run(service, FIRST),
        lambda: stop_run(service, FIRST, "pause"),
    ]
    for call in calls:
        with pytest.raises(DesktopServerDisconnected, match="Check Activity"):
            call()


REFUSED = {
    "no answer": DesktopServerDisconnected(NO_ANSWER),
    "refused": DesktopServerRefused(f"Operation run {FIRST} has already finished.", status=400),
}


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize("why", REFUSED)
def test_continue_gives_the_run_that_went_on(where: str, why: str) -> None:
    for status in ("queued", "running", "completed", "failed", "cancelled"):
        service = _place(where, REFUSED[why], _doc(FIRST, status))
        assert continue_run(service, FIRST)["status"] == status
    # An interrupted run stays one, and another run continues it.
    for status in ("running", "paused", "completed"):
        successor = _doc(SECOND, status, progress={"resumed_from": FIRST})
        service = _place(where, REFUSED[why], successor, _doc(FIRST, "interrupted"))
        assert continue_run(service, FIRST)["run_id"] == SECOND


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize("how", ["pause", "cancel"])
@pytest.mark.parametrize("why", REFUSED)
def test_pause_and_cancel_give_a_run_that_has_ended(where: str, how: Any, why: str) -> None:
    for status in ("completed", "failed", "refused", "cancelled"):
        service = _place(where, REFUSED[why], _doc(FIRST, status, result={"items": [1]}))
        assert stop_run(service, FIRST, how)["result"] == {"items": [1]}
        successor = _doc(SECOND, status, progress={"resumed_from": FIRST})
        service = _place(where, REFUSED[why], successor, _doc(FIRST, "interrupted"))
        assert stop_run(service, FIRST, how)["run_id"] == SECOND
    # The request arrived: the run is on its way there.
    service = _place(where, REFUSED[why], _doc(FIRST, "running", control=how))
    assert stop_run(service, FIRST, how)["control"] == how
    service = _place(where, REFUSED[why], _doc(FIRST, "paused"))
    if how == "pause":
        assert stop_run(service, FIRST, how)["status"] == "paused"
    else:
        with pytest.raises((ValueError, DesktopServerUnavailable)):
            stop_run(service, FIRST, how)


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize(
    ("said", "shown"),
    [
        (
            f"Operation run {FIRST} changed while it was being cancelled. Try again.",
            "This run changed while it was being cancelled. Try again.",
        ),
        (
            f"The end of run {FIRST} is still being saved. Try Continue again in a moment.",
            "The end of this run is still being saved. Try Continue again in a moment.",
        ),
        (f"Unknown operation run: {FIRST}", "Unknown operation run"),
    ],
)
def test_a_reason_never_shows_the_number_of_a_run(where: str, said: str, shown: str) -> None:
    calls: list[Callable[[Any], Any]] = [
        lambda service: continue_run(service, FIRST),
        lambda service: stop_run(service, FIRST, "cancel"),
    ]
    for call in calls:
        error = ValueError(said) if where == "here" else DesktopServerRefused(said, status=400)
        runs = [] if said.startswith("Unknown") else [_doc(FIRST, "paused")]
        with pytest.raises(type(error)) as refused:
            call(_place(where, error, *runs))
        assert str(refused.value) == shown


def test_a_run_is_followed_from_the_database_while_its_server_is_away() -> None:
    server: Any = _Cut()
    database: Any = _Database(_doc(FIRST, "running"))
    for kind in (ServerRuns, ToolServerService):
        assert kind(database, server).get_operation_run(FIRST, items_limit=1)["from_database"]
        with pytest.raises(DesktopServerUnavailable):
            kind(database, server).get_operation_run(SECOND)
    # A server that answers and refuses is believed.
    server.get = lambda *_a, **_n: (_ for _ in ()).throw(DesktopServerRefused("No.", status=404))
    with pytest.raises(DesktopServerRefused):
        ServerRuns(database, server).get_operation_run(FIRST)


@pytest.mark.parametrize("action", ["resume", "pause", "cancel"])
def test_the_dialogs_that_name_the_operation_get_the_same_look(action: str) -> None:
    """The tag editor, the playlists and the lyrics ask for ``operations.runs.…``."""

    server: Any = _Cut()
    service = ToolServerService(_Database(_doc(FIRST, "completed")), server)  # type: ignore[arg-type]
    found = service.invoke(f"operations.runs.{action}", {"run_id": FIRST})
    assert found["status"] == "completed" and server.asked[0] == (action, FIRST)
    waiting = ToolServerService(_Database(_doc(FIRST, "running")), server)  # type: ignore[arg-type]
    if action != "resume":
        with pytest.raises(DesktopServerDisconnected):
            waiting.invoke(f"operations.runs.{action}", {"run_id": FIRST})


# Nothing goes around them -------------------------------------------------------------------------

UI = Path(beatneat.ui.__file__).parent
_RUN_CALLS = {
    "submit_operation_run",
    "resume_operation_run",
    "pause_operation_run",
    "stop_operation_run",
    "cancel_operation_run",
}
# The pages that ask their service themselves. On the server they get the same look from
# ToolServerService. A new page is never added here: it uses the three shared calls.
_OLDER_PAGES = {
    "cover_only_run.py",
    "interrupted_stage_dialog.py",
    "jriver_playlists_tool.py",
    "jriver_settings.py",
    "kodi_album_cover_tool.py",
    "kodi_library_tool.py",
    "kodi_settings.py",
    "lossy_origin_dialog.py",
    "loudness_dialog.py",
    "media_server_settings.py",
    "release_fill_dialog.py",
    "saved_view_export_job.py",
    "tool_adapters_folder_art.py",
    "write_cover_page.py",
}
# These speak to the server's connection, each with a look of its own: a removal that says when its
# Cancel had no answer, a Pause as the window closes, and the track jobs, which cancel one part.
_OWN_LOOK = {"library_delete_controller.py", "plugin_run_dialog.py", "track_server_runs.py"}


def _names_a_run(argument: ast.expr | None) -> bool:
    return isinstance(argument, ast.Name) and argument.id in {"run_id", "operation"}


def _asks(tree: ast.AST) -> set[str]:
    """The run calls that a module names, and the ones on a server's own connection."""

    found = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in _RUN_CALLS
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            by_name = {arg.value for arg in node.args[1:2] if isinstance(arg, ast.Constant)}
            if node.func.id == "getattr":
                found |= by_name & _RUN_CALLS
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        first = node.args[0] if node.args else None
        if node.func.attr in {"submit", "resume", "control"} and _names_a_run(first):
            found.add(f"server.{node.func.attr}")
    return found


def test_no_page_starts_continues_or_stops_a_run_around_the_shared_calls() -> None:
    around = {}
    for path in sorted(UI.rglob("*.py")):
        if path.name == "tool_server_service.py":
            continue
        if asked := _asks(ast.parse(path.read_text(encoding="utf-8"))):
            around[path.name] = asked
    connected = {
        name for name, asked in around.items() if any(call.startswith("server.") for call in asked)
    }
    assert connected == _OWN_LOOK
    assert set(around) - connected == _OLDER_PAGES, {
        name: asked for name, asked in around.items() if name not in _OLDER_PAGES
    }


def test_the_source_test_sees_a_call_around_the_shared_ones() -> None:
    for source in (
        "service.resume_operation_run(run_id)",
        "getattr(service, 'submit_operation_run')(operation)",
        "self._change(service.cancel_operation_run)",
        "server.control(run_id, 'pause')",
        "server.submit(operation, values)",
    ):
        assert _asks(ast.parse(source)), source
    assert not _asks(ast.parse("pool.submit(work); stop_run(service, run_id, 'pause')"))


# The pages ----------------------------------------------------------------------------------------


class _Behind(ToolServerService):
    """The songs of a measuring page behind a server. This window reads the same songs and runs
    itself."""

    session_factory = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._local, name)

    def invoke(self, operation: str, arguments: Any, *, controls: Any = None) -> dict[str, Any]:
        del controls
        return self._local.invoke(operation, arguments)


@pytest.fixture
def _songs_on_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool_server_service, "_SUBMIT_RUNS", frozenset({measuring._WRITE}))


@pytest.mark.usefixtures("_songs_on_the_server")
def test_a_measuring_page_follows_a_start_without_an_answer(
    qtbot: Any,
    opened: Any,
) -> None:
    """Audio leveling, BPM and key, and Mood write on this page."""

    page, service = opened()

    def begins(_what: str, operation: str, asked: dict[str, Any]) -> None:
        service.operation_runs.background = True
        service.submit_operation_run(operation, asked, transport="desktop")
        service.runs[service.last]["submitted_at"] = LATER
        service.finish()

    server: Any = _Cut(begins)
    page._service = _Behind(service, server)
    page.bar.all_button.click()
    page.bar.apply_button.click()
    measuring.settle(qtbot, page, lambda: bool(page.changes))
    assert len(page.changes) == 3 and page.stage == "review"
    assert page.bar.undo_button.isVisible() and page.bar.undo_button.isEnabled()
    assert [what for what, *_rest in server.asked] == ["submit", "follow"]


@pytest.mark.usefixtures("_songs_on_the_server")
def test_a_measuring_page_keeps_the_ticks_when_nothing_was_started(
    qtbot: Any,
    opened: Any,
) -> None:
    page, service = opened()
    server: Any = _Cut(error=DesktopServerRefused("The database writer changed.", status=409))
    page._service = _Behind(service, server)
    page.bar.all_button.click()
    ticked = set(page.model.ticked)
    page.bar.apply_button.click()
    measuring.settle(qtbot, page, lambda: "writer changed" in page.outcome.message_label.text())
    assert page.model.ticked == ticked and page.bar.apply_button.isEnabled()
    assert len(server.asked) == 1 and not page.changes


@pytest.mark.parametrize("press", ["pause", "_send_cancel", "continue_run"])
def test_a_measuring_page_shows_the_end_of_a_run_that_ended_elsewhere(
    qtbot: Any,
    opened: Any,
    press: str,
) -> None:
    page, service = opened()
    measuring._apply(qtbot, page, service)
    qtbot.waitUntil(lambda: page.stage == "writing" and bool(page.write_run), timeout=5_000)
    if press != "pause":
        page.pause()
        measuring.settle(qtbot, page, lambda: page.stage == "write_paused")
    run = service.last
    page._timer.stop()
    service.write(0)
    measuring._end(service, "cancelled")
    refused = DesktopServerRefused(f"Operation run {run} has already finished.", status=400)
    page._service = _Behind(service, _Cut(error=refused))  # type: ignore[arg-type]
    getattr(page, press)()
    measuring.settle(qtbot, page, lambda: page.stage == "review")
    assert list(page.changes) == [measuring._name(0)]
    assert page.bar.undo_button.isVisible() and run not in page.outcome.message_label.text()


def _ended_elsewhere(run_id: str) -> Callable[[str], dict[str, Any]]:
    def refuse(_run_id: str) -> dict[str, Any]:
        raise ValueError(f"Operation run {run_id} has already finished.")

    return refuse


@pytest.mark.parametrize("press", ["Pause", "Cancel", "none of the songs is left to trim"])
def test_a_trim_that_ended_elsewhere_shows_its_songs_and_undo(
    open_page: Callable[..., trim._Desk],
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    press: str,
) -> None:
    """Another window finished it. This one said that the run has finished, and stayed paused."""

    songs = [trim._finding(number, tmp_path) for number in (1, 2, 3)]
    desk = _paused(open_page, qtbot, songs)
    page, service = desk.page, desk.service
    monkeypatch.setattr(service, "pause_operation_run", _ended_elsewhere(trim.TRIM_RUN))
    monkeypatch.setattr(service, "cancel_operation_run", _ended_elsewhere(trim.TRIM_RUN))
    if press == "Pause":
        page._pause()
    elif press == "Cancel":
        page._send_cancel()
    else:
        real = desk.trimmer.preview
        changed = {"status": "refused", "reason": "changed_since_plan", "error": "It changed."}

        def refused(requests: Any, controls: Any = None) -> dict[str, Any]:
            items = [
                {"path": item["path"], **changed} for item in real(requests, controls)["items"]
            ]
            return {"items": items, "confirmation_id": None}

        monkeypatch.setattr(desk.trimmer, "preview", refused)
        page.continue_button.click()
    qtbot.waitUntil(lambda: page.undo_button.isVisible() and trim._idle(page))
    assert trim._said(page).startswith("3 songs trimmed.")
    assert trim._results(page) == ["Trimmed"] * 3
    assert not page.continue_button.isVisible()


@pytest.mark.parametrize("press", ["_pause", "_send_cancel"])
def test_a_conversion_that_ended_elsewhere_shows_its_files_and_undo(
    qtbot: Any, tmp_path: Path, press: str
) -> None:
    songs = _songs(tmp_path, 2)
    service: Any = conversion._Service([conversion._item(song) for song in songs])
    service.runs = [conversion._run("paused")]
    service.known = _known((songs[0], "COMMITTED"))
    page, _wrote = _converting(qtbot, service, songs)
    assert conversion._cells(page, 3) == ["Converted", "Waits for its turn"]
    service.runs = [conversion._run("completed", result=conversion._converted(*songs))]
    service.known = _known((songs[0], "COMMITTED"), (songs[1], "COMMITTED"))
    service.pause_operation_run = _ended_elsewhere(conversion.RUN)
    service.cancel_operation_run = _ended_elsewhere(conversion.RUN)
    getattr(page, press)()
    conversion._idle(qtbot, page)
    assert conversion._cells(page, 3) == ["Converted", "Converted"]
    assert page.undo_button.isVisible() and conversion.RUN not in _said(page)
    assert not page.continue_button.isVisible()
    page.shutdown()


# The run jobs -------------------------------------------------------------------------------------


def _job(qtbot: Any, database: _Database, server: _Cut) -> OperationRunJob:
    owner = QObject()
    qtbot._owner = owner
    return OperationRunJob(
        owner,
        lambda: database,  # type: ignore[arg-type,return-value]
        "library.rename.batch.execute",
        key="sound",
        label="Rename",
        server_factory=lambda: server,  # type: ignore[arg-type,return-value]
        poll_milliseconds=20,
    )


def test_a_run_job_follows_a_start_without_an_answer_to_its_end(qtbot: Any) -> None:
    database = _Database()

    def begins(_what: str, operation: str, asked: dict[str, Any]) -> None:
        values = {"operation": operation, "arguments": {**asked, "keep_copies": False}}
        database.runs.insert(0, _doc(FIRST, "running", **values))

    server = _Cut(begins)
    job = _job(qtbot, database, server)
    ended: list[Any] = []
    job.finished.connect(ended.append)
    job.start({"confirmation_id": CONFIRMATION})
    # The server stays away: the database says how far the run is, and when it has ended.
    qtbot.waitUntil(lambda: job.run.get("status") == "running" and not job.command_pending)
    assert job.on_server and not job.error
    database.runs[0] = {**database.runs[0], "status": "completed", "result": {"undo": "there"}}
    qtbot.waitUntil(lambda: bool(ended))
    assert ended[0]["result"] == {"undo": "there"} and not job.error
    assert server.asked[1:] == [("follow", FIRST)]
    job.shutdown()


def test_a_run_job_says_that_there_was_no_answer(qtbot: Any) -> None:
    server = _Cut()
    job = _job(qtbot, _Database(), server)
    ended: list[Any] = []
    job.finished.connect(ended.append)
    job.start({"confirmation_id": CONFIRMATION})
    qtbot.waitUntil(lambda: bool(job.error))
    assert job.error == NO_ANSWER and not ended and not job.active
    assert len(server.asked) == 1
    job.shutdown()


@pytest.mark.parametrize("press", ["pause", "cancel", "resume"])
def test_a_run_job_shows_the_end_of_a_run_that_ended_elsewhere(qtbot: Any, press: str) -> None:
    operation = "library.rename.batch.execute"
    ended = _doc(FIRST, "completed", operation=operation, result={"undo": "there"})
    refused = DesktopServerRefused(f"Operation run {FIRST} has already finished.", status=400)
    server, database = _Cut(error=refused), _Database(ended)
    job = _job(qtbot, database, server)
    job._service, job.run = ServerRuns(database, server), _doc(FIRST, "paused")  # type: ignore[arg-type]
    finished: list[Any] = []
    job.finished.connect(finished.append)
    getattr(job, press)()
    qtbot.waitUntil(lambda: bool(finished))
    assert finished[0]["result"] == {"undo": "there"} and not job.error
    job.shutdown()


def test_home_asks_through_the_same_calls(qtbot: Any) -> None:
    owner = QObject()
    server = _Cut()
    call = OperationCall(
        owner,
        lambda: _Database(_doc(FIRST, "completed")),  # type: ignore[arg-type,return-value]
        server_factory=lambda: server,  # type: ignore[arg-type,return-value]
    )
    with qtbot.waitSignal(call.succeeded, timeout=8000) as sent:
        call.call("operations.runs.cancel", {"run_id": FIRST})
    assert sent.args[1]["status"] == "completed"


def _checkup(database: _Database, server: _Cut) -> tuple[QObject, CheckupJob]:
    owner = QObject()
    job = CheckupJob(owner, lambda: database, server_factory=lambda: server)  # type: ignore[arg-type,return-value]
    return owner, job


def test_the_checkup_follows_a_start_without_an_answer(qtbot: Any) -> None:
    database = _Database()

    def begins(_what: str, operation: str, asked: dict[str, Any]) -> None:
        values = {"operation": operation, "arguments": asked, "result": {"checks": []}}
        database.runs.insert(0, _doc(FIRST, "completed", **values))

    server = _Cut(begins)
    _owner, job = _checkup(database, server)
    with qtbot.waitSignal(job.results_changed, timeout=8000):
        job.start(["genres"])
    assert job.run["run_id"] == FIRST and not job.error
    assert [what for what, *_rest in server.asked] == ["submit", "follow"]
    job.shutdown()


def test_the_checkup_says_so_when_nothing_was_started(qtbot: Any) -> None:
    server = _Cut()
    _owner, job = _checkup(_Database(), server)
    job.start(["genres"])
    qtbot.waitUntil(lambda: bool(job.error))
    assert "Check again" in job.error and len(server.asked) == 1
    job.shutdown()


@pytest.mark.parametrize("press", ["pause", "resume", "cancel"])
def test_a_removal_that_ended_elsewhere_shows_its_result(qtbot: Any, press: str) -> None:
    """It runs in this window only, so no answer gets lost; another window can go on with it."""

    ended = _doc(FIRST, "completed", result={"files_removed": 2})
    service = _here(ValueError(f"Operation run {FIRST} has already finished."), ended)
    widget = QWidget()
    qtbot.addWidget(widget)
    job = DuplicateRemovalJob(widget, lambda: service, anchor=widget, window=None)  # type: ignore[arg-type]
    job.run = _doc(FIRST, "paused")
    failed: list[str] = []
    job.failed.connect(failed.append)
    with qtbot.waitSignal(job.finished, timeout=8000) as done:
        getattr(job, press)()
    assert done.args == [{"files_removed": 2}] and failed == []
    job.shutdown()
