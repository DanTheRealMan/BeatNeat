"""0.9.11: a background server that closes in the middle of a change ends it at a safe point, and
only then gives writing back. Real programs on a made-up library."""

from __future__ import annotations

import http.client
import json
import multiprocessing
import os
import signal
import socket
import threading
import time
import urllib.request
from contextlib import closing
from multiprocessing.connection import Connection
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from tests.closing_changes import (
    AT_STEP,
    KINDS,
    WAIT,
    ClosingLibrary,
    journal_rows,
    slow_steps,
    small_groups,
)

from beatneat import cli
from beatneat.application import exact_files
from beatneat.automation import end_writing, mcp_server, stop_signal
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import live_holder

SPAWN = multiprocessing.get_context("spawn")


# ---- the programs ------------------------------------------------------------------------------


def _changes(
    service: AutomationService, library: ClosingLibrary, kind: str, pipe: Connection
) -> None:
    """The change as its transport makes it: a run in the background, or the app's own request."""

    assert service.writer_readiness is not None
    assert service.writer_readiness.wait_for_recovery(timeout=WAIT)
    operation, arguments = library.planned(kind, service)
    pipe.send("planned")
    pipe.recv()
    try:
        with service.activity.track(operation, transport="mcp", arguments=arguments):
            answer = service.invoke(operation, arguments)
        pipe.send(answer.get("run_id"))
    except Exception as error:
        pipe.send(repr(error))


def _library(base: str) -> ClosingLibrary:
    library = object.__new__(ClosingLibrary)
    library.__dict__.update(_places(Path(base)))
    return library


def _places(base: Path) -> dict[str, Any]:
    music = base / "Music"
    return {
        "base": base,
        "paths": AppPaths.from_base(base / "app"),
        "music": music,
        "out": base / "Out",
        "songs": sorted((music / "Intake").rglob("*.mp3")),
        "raw": sorted((music / "Raw").glob("*.wav")),
        "list": music / "Drive.m3u8",
        "picture": base / "front.png",
    }


def _assistant(base: str, kind: str, pipe: Connection, nth: int | None = None) -> None:
    """The real ``automation mcp``. Its app starts a change and goes away in the middle of it."""

    library = _library(base)
    reached = threading.Event()

    def server(service: AutomationService, on_ready: Any) -> Any:
        def run(**_how: Any) -> None:
            on_ready()
            threading.Thread(target=_changes, args=(service, library, kind, pipe)).start()
            assert reached.wait(WAIT)

        return SimpleNamespace(run=run)

    with pytest.MonkeyPatch.context() as patch:
        small_groups(patch)
        slow_steps(patch, reached.set, nth=nth or AT_STEP.get(kind, 4))
        patch.setattr(AppPaths, "from_platform", classmethod(lambda cls: library.paths))
        patch.setattr(mcp_server, "create_mcp_server", server)
        assert cli.main(["automation", "mcp"]) == 0


def _web_server(base: str, kind: str, port: int, review_port: int | None, pipe: Connection) -> None:
    """The real ``automation api`` gets the stop signal of ``docker stop`` during a change."""

    library = _library(base)
    reached = threading.Event()
    with_review = cli._start_browser_review

    def review(service: AutomationService, settings: Any, tokens: Any) -> Any:
        on = {"browser_review_mode": "view_only", "browser_review_port": review_port}
        found = with_review(service, settings.model_copy(update=on), tokens)
        assert found[2] is not None
        begins(service)
        return found

    def stop() -> None:
        assert reached.wait(WAIT)
        signal.raise_signal(signal.SIGTERM)

    started = AutomationService.start_warming_review

    def begins(service: AutomationService) -> None:
        threading.Thread(target=_changes, args=(service, library, kind, pipe)).start()
        threading.Thread(target=stop).start()

    def ready(service: AutomationService, **how: Any) -> Any:
        begins(service)
        return started(service, **how)

    with pytest.MonkeyPatch.context() as patch:
        small_groups(patch)
        slow_steps(patch, reached.set, nth=AT_STEP.get(kind, 4))
        patch.setattr(stop_signal, "_SENT_HERE", True)
        if review_port is not None:
            patch.setattr(cli, "_start_browser_review", review)
        patch.setattr(AutomationService, "start_warming_review", ready)
        patch.setattr(AppPaths, "from_platform", classmethod(lambda cls: library.paths))
        patch.setenv("BEATNEAT_API_TOKEN", TOKEN)
        assert cli.main(["automation", "api", "--port", str(port)]) == 0


TOKEN = "closing-servers-token-0123456789"


def _one_request(base: str, port: int, pipe: Connection) -> None:
    """A tag edit in one long request. The stop signal comes in its fourth step, and uvicorn gives
    the request up after a second, long before that step has ended."""

    library = _library(base)

    def asks(route: str, body: dict[str, Any] | None = None) -> Any:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{route}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=WAIT) as answer:
            return json.load(answer)

    def reached() -> None:
        signal.raise_signal(signal.SIGTERM)
        time.sleep(4)

    def edits(service: AutomationService) -> None:
        while True:
            try:
                asks("/health")
                break
            except OSError:
                time.sleep(0.1)
        actions = [{"action": "case", "field": "title", "mode": "upper"}]
        tracks = [
            {
                "inventory_id": service.get_inventory(song)["id"],
                "path": str(song),
                "actions": actions,
            }
            for song in library.songs
        ]
        plan = asks("/v1/library/tags/preview", {"tracks": tracks})
        pipe.send("planned")
        pipe.recv()
        try:
            pipe.send(asks("/v1/library/tags/apply", {"confirmation_id": plan["confirmation_id"]}))
        except (OSError, http.client.HTTPException):
            pipe.send("no answer")

    started = AutomationService.start_warming_review

    def ready(service: AutomationService, **how: Any) -> Any:
        threading.Thread(target=edits, args=(service,), daemon=True).start()
        return started(service, **how)

    with pytest.MonkeyPatch.context() as patch:
        slow_steps(patch, reached, nth=4, seconds=0)
        patch.setattr(AutomationService, "start_warming_review", ready)
        patch.setattr(stop_signal, "_SENT_HERE", True)
        patch.setattr(cli, "API_SHUTDOWN_GRACE_SECONDS", 1)
        patch.setattr(AppPaths, "from_platform", classmethod(lambda cls: library.paths))
        patch.setenv("BEATNEAT_API_TOKEN", TOKEN)
        assert cli.main(["automation", "api", "--port", str(port)]) == 0


def _stopped_in_its_start(base: str, server: str, step: str, port: int, pipe: Connection) -> None:
    """The stop signal comes while the server starts: ``step`` is called after it took the role."""

    library = _library(base)
    real = getattr(cli, step)

    def signalled(*how: Any) -> Any:
        engine = create_database(library.paths.database_path)
        pipe.send(_writer(engine) == os.getpid())
        engine.dispose()
        signal.raise_signal(signal.SIGTERM)
        return real(*how)

    def assistant(_service: AutomationService, on_ready: Any) -> Any:
        return SimpleNamespace(run=lambda **_how: threading.Event().wait(WAIT))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(stop_signal, "_SENT_HERE", True)
        patch.setattr(cli, step, signalled)
        patch.setattr(mcp_server, "create_mcp_server", assistant)
        patch.setattr(AppPaths, "from_platform", classmethod(lambda cls: library.paths))
        patch.setenv("BEATNEAT_API_TOKEN", TOKEN)
        how = ["--port", str(port)] if server == "api" else []
        assert cli.main(["automation", server, *how]) == 0


def _writer(engine: Any) -> int | None:
    """The process that has the role in its name, also when it is gone."""

    with engine.connect() as connection:
        row = connection.execute(text("SELECT holder FROM writer_leases")).scalar_one_or_none()
    return None if row is None else int(str(row).split(":")[1])


STUCK_AT = 3


def _stuck_assistant(base: str, wait: float, pipe: Connection) -> None:
    """A server whose song does not end: its drive answers only after minutes."""

    replace = exact_files._replace_checked
    songs: list[int] = []

    def slow(*how: Any) -> None:
        songs.append(1)
        if len(songs) == STUCK_AT:
            pipe.send("stuck")
            threading.Event().wait(WAIT)
        replace(*how)

    exact_files._replace_checked = slow
    end_writing.finish_writes.__kwdefaults__["wait_seconds"] = wait
    _assistant(base, "tags", pipe, nth=STUCK_AT)


# ---- the cases ---------------------------------------------------------------------------------


@pytest.fixture
def library(tmp_path: Path) -> ClosingLibrary:
    return ClosingLibrary(tmp_path)


def _free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return int(server.getsockname()[1])


def _started(target: Any, *args: Any) -> tuple[Any, Any]:
    here, there = SPAWN.Pipe()
    program = SPAWN.Process(target=target, args=(*args, there))
    program.start()
    there.close()
    assert here.poll(WAIT) and here.recv() == "planned"
    here.send("go on")
    return program, here


def _ended(program: Any, pipe: Any) -> None:
    pipe.close()
    if program.is_alive():
        program.kill()
    program.join(30)


def _is_whole_afterwards(library: ClosingLibrary, kind: str, run_id: str | None) -> None:
    """The change ended between two songs, or with its only file, and says so."""

    changed = library.files() != library.old
    assert changed
    with closing(library.the_next_program_finds_nothing_to_repair()) as service:
        try:
            if run_id is not None:
                run = service.get_operation_run(run_id)
                assert (run["status"], run["result"] is not None) == ("paused", True), run
                assert run["stop_reason"] == "closing", run
        finally:
            assert service.writer_lease is not None
            service.writer_lease.stop()


@pytest.mark.parametrize("kind", KINDS)
def test_a_server_whose_app_goes_away_ends_its_change_first(
    library: ClosingLibrary, kind: str
) -> None:
    program, pipe = _started(_assistant, str(library.base), kind)
    try:
        assert pipe.poll(WAIT)
        run_id = pipe.recv()
        program.join(WAIT)
        assert program.exitcode == 0
    finally:
        _ended(program, pipe)
    _is_whole_afterwards(library, kind, run_id)


@pytest.mark.allow_loopback  # The server listens for its app here.
@pytest.mark.parametrize(("kind", "review"), (("tags", False), ("playlist", False), ("tags", True)))
def test_a_stop_signal_ends_the_change_first_and_gives_writing_back(
    library: ClosingLibrary, kind: str, review: bool
) -> None:
    """``review``: Review in a browser has a server of its own, which hears the signal first."""

    review_port = _free_port() if review else None
    program, pipe = _started(_web_server, str(library.base), kind, _free_port(), review_port)
    try:
        assert pipe.poll(WAIT)
        run_id = pipe.recv()
        began = time.monotonic()
        program.join(WAIT)
        assert program.exitcode == 0
        assert time.monotonic() - began < 10  # then Docker ends it
    finally:
        _ended(program, pipe)
    _is_whole_afterwards(library, kind, run_id)


@pytest.mark.allow_loopback  # The server listens for its app here.
def test_a_long_request_is_finished_although_the_web_server_gave_it_up(
    library: ClosingLibrary,
) -> None:
    program, pipe = _started(_one_request, str(library.base), _free_port())
    try:
        assert pipe.poll(WAIT) and pipe.recv() == "no answer"
        program.join(WAIT)
        assert program.exitcode == 0
    finally:
        _ended(program, pipe)
    library.the_next_program_finds_nothing_to_repair().close()
    now = library.files()
    songs = [song.relative_to(library.base).as_posix() for song in library.songs]
    assert all(now[song] != library.old[song] for song in songs)


@pytest.mark.allow_loopback
@pytest.mark.parametrize("server", ("api", "mcp"))
@pytest.mark.parametrize("step", ("_keep_recovery_figures", "freeze_start_up_objects"))
def test_a_stop_signal_during_the_start_gives_writing_back(
    library: ClosingLibrary, server: str, step: str
) -> None:
    here, there = SPAWN.Pipe()
    program = SPAWN.Process(
        target=_stopped_in_its_start, args=(str(library.base), server, step, _free_port(), there)
    )
    program.start()
    there.close()
    engine = create_database(library.paths.database_path)
    try:
        assert here.poll(WAIT) and here.recv() is True
        began = time.monotonic()
        program.join(WAIT)
        assert (program.exitcode, _writer(engine)) == (0, None)
        assert time.monotonic() - began < 10
    finally:
        engine.dispose()
        _ended(program, here)


def test_a_change_that_does_not_end_keeps_the_role_and_the_next_server_repairs_it(
    library: ClosingLibrary,
) -> None:
    program, pipe = _started(_stuck_assistant, str(library.base), 1.0)
    engine = create_database(library.paths.database_path)
    try:
        said = [pipe.recv() for _ in range(2) if pipe.poll(WAIT)]
        assert "stuck" in said
        while program.is_alive():
            assert _writer(engine) == program.pid, "it gave writing back in a song"
            time.sleep(0.05)
        assert (program.exitcode, _writer(engine)) == (0, program.pid)
        assert live_holder(library.paths.database_path) is None  # its program is gone
    finally:
        engine.dispose()
        _ended(program, pipe)
    with closing(AutomationService.open(library.paths)) as service:
        before = journal_rows(service)
        lease = cli._start_writer_lease(service, "automation API server", "automation api")
        try:
            assert lease.held
            assert service.writer_readiness is not None
            assert service.writer_readiness.wait_for_recovery(timeout=WAIT)
            assert journal_rows(service) != before
        finally:
            lease.stop()
    # The third song has its old bytes again, or its new ones with their record: nothing between.
    new = [name for name, one in library.files().items() if one != library.old.get(name)]
    assert len(new) in {2, 3} and library.files().keys() == library.old.keys()
