"""0.9.11 proof: one program writes at a time, shown with real processes on a made-up library.

Several programs want to write at once, the one that writes dies or hangs in the middle of a song,
and one closes while another waits. There are never two writers, and no write goes on after its
program gave writing back."""

from __future__ import annotations

import ctypes
import multiprocessing
import os
import signal
import threading
import time
from collections.abc import Iterator
from contextlib import closing, suppress
from datetime import UTC, datetime, timedelta
from multiprocessing.connection import Connection
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from sqlalchemy import text

from beatneat import cli
from beatneat.application import metadata_mutation
from beatneat.application.parallel_work import shutdown_worker_pool
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.upgrade_reservation import API_SERVER_KIND
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import mcp_server
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_PREVIEW, TAG_UNDO
from beatneat.config import AppPaths
from beatneat.db import file_transaction_repository
from beatneat.db.engine import create_database
from beatneat.db.writer_lease import (
    WriterLease,
    WriterLeaseUnavailableError,
    WriterRecoveringError,
    live_holder,
)

SPAWN = multiprocessing.get_context("spawn")
SONGS = 12
LONG = 120
GROUP_UNDO = "review.stopped_batch_undo"


# ---- the programs ------------------------------------------------------------------------------


def _takes_turns(database: str, sign: str, turns: int, ready: Any, start: Any, pipe: Any) -> None:
    """Take writing, change something, give it back; again and again, as fast as possible."""

    engine = create_database(Path(database))
    lease = WriterLease(engine, kind="automation call", heartbeat_seconds=3600)
    lease.start()
    lease.release()
    ready.release()
    start.wait(LONG)
    met = taken = 0
    end = time.monotonic() + LONG
    while taken < turns and time.monotonic() < end:
        if not lease.acquire():
            continue
        taken += 1
        try:
            os.close(os.open(sign, os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            met += 1
        else:
            with engine.begin() as connection:
                connection.execute(
                    text("INSERT INTO app_settings (key, value, updated_at) VALUES (:k, '1', :n)"),
                    {"k": f"proof.{os.getpid()}.{taken}", "n": datetime.now(UTC)},
                )
            os.unlink(sign)
        lease.release()
    lease.stop()
    engine.dispose()
    pipe.send((taken, met))


def _edits(base: str, confirmation: str, step: str, nth: int, pipe: Connection) -> None:
    """Write new titles as the only writer. At the ``nth`` ``step`` tell it, and wait."""

    append = file_transaction_repository.FileTransactionEventStore.append_in_session
    seen: list[str] = []

    def watched(self: Any, session: Any, **values: Any) -> Any:
        if values["event_type"] == step:
            seen.append(step)
            if len(seen) == nth:
                pipe.send(step)
                pipe.recv()
        return append(self, session, **values)

    file_transaction_repository.FileTransactionEventStore.append_in_session = watched  # type: ignore[method-assign]
    with closing(AutomationService.open(AppPaths.from_base(Path(base)))) as service:
        lease = WriterLease(service.engine, kind="automation API server", heartbeat_seconds=3600)
        service.writer_lease = lease
        assert lease.start()
        done = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": confirmation})
        lease.stop()
    pipe.send((done["status"], done["result"].get("written")))
    shutdown_worker_pool()


def _closes_on_a_slow_drive(base: str, confirmation: str, moment: str, pipe: Connection) -> None:
    """A server that ends while its run is at the third song, or between that and the fourth. As
    ``cli.main`` does, it gives writing back and then ends its service; the drive is slow, so the
    run is still on its way."""

    replace = metadata_mutation._replace_current_path_with_retry
    apply = metadata_mutation.MetadataMutationExecutor.apply
    songs: list[Any] = []

    def closes(now: str) -> None:
        if now == moment and len(songs) == 3:
            lease.stop()
            pipe.send("gave back")
            pipe.recv()

    def slow(**how: Any) -> None:
        songs.append(how["target"])
        closes("before")
        replace(**how)
        closes("after")

    def next_song(self: Any, **how: Any) -> Any:
        closes("between")
        return apply(self, **how)

    metadata_mutation._replace_current_path_with_retry = slow
    metadata_mutation.MetadataMutationExecutor.apply = next_song  # type: ignore[method-assign]
    with closing(AutomationService.open(AppPaths.from_base(Path(base)))) as service:
        lease = WriterLease(service.engine, kind="automation mcp", heartbeat_seconds=3600)
        service.writer_lease = lease
        assert lease.start()
        try:
            done = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": confirmation})
        except ValueError as exc:
            pipe.send(str(exc))
        else:
            pipe.send((done["status"], (done.get("result") or {}).get("written")))
    shutdown_worker_pool()


def _serves_an_assistant(base: str, confirmation: str, after: int, pipe: Connection) -> None:
    """The real ``automation mcp``: an assistant starts a tag edit and goes away in the middle."""

    paths = AppPaths.from_base(Path(base))
    written = threading.Event()
    append = file_transaction_repository.FileTransactionEventStore.append_in_session
    seen: list[str] = []

    def counted(self: Any, session: Any, **values: Any) -> Any:
        event = append(self, session, **values)
        if values["event_type"] == "COMMITTED":
            seen.append(values["event_type"])
            if len(seen) == after:
                written.set()
        return event

    def server(service: AutomationService, on_ready: Any) -> Any:
        def run(**_how: Any) -> None:
            on_ready()
            service.invoke(TAG_BATCH_APPLY, {"confirmation_id": confirmation})
            assert written.wait(LONG)

        return SimpleNamespace(run=run)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
        patch.setattr(mcp_server, "create_mcp_server", server)
        patch.setattr(
            file_transaction_repository.FileTransactionEventStore, "append_in_session", counted
        )
        assert cli.main(["automation", "mcp"]) == 0


# ---- the library -------------------------------------------------------------------------------


class Library:
    """Songs with old titles, and a confirmed preview that writes them in capitals."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.paths = AppPaths.from_base(base)
        music = base / "music"
        music.mkdir(parents=True)
        self.songs = [music / f"clip{index:02}.mp3" for index in range(SONGS)]
        for index, song in enumerate(self.songs):
            song.write_bytes(mpeg_frames(layer=3))
            tag = ID3()
            tag.add(TIT2(encoding=3, text=[f"Title {index}"]))
            tag.add(TPE1(encoding=3, text=["Artist"]))
            tag.save(song)
        self.old = [song.read_bytes() for song in self.songs]
        with closing(AutomationService.open(self.paths)) as service:
            service.add_root(music)
            service.scan(roots=[music])
            service.update_settings(
                {"backup_directory": str(base / "recovery"), "tag_editor_enabled": True}
            )
            tracks = [
                {"inventory_id": service.get_inventory(song)["id"], "path": str(song)}
                for song in self.songs
            ]
            shown = service.invoke(
                TAG_BATCH_PREVIEW,
                {
                    "tracks": tracks,
                    "actions": [{"action": "case", "field": "title", "mode": "upper"}],
                },
            )["result"]
            assert shown["status"] == "ready", shown
        self.confirmation = str(shown["confirmation_id"])

    def titles(self) -> list[str]:
        return [str(ID3(song)["TIT2"].text[0]) for song in self.songs]

    def written(self) -> int:
        """How many songs have the new title. Each has the old one or the new one, never else."""

        titles = self.titles()
        assert all(
            title in {f"Title {index}", f"TITLE {index}"} for index, title in enumerate(titles)
        ), titles
        return sum(title.startswith("TITLE") for title in titles)

    def is_undone_from_history(self) -> None:
        """What is written stands in the history, and Undo there brings the old songs back."""

        with closing(AutomationService.open(self.paths)) as service:
            recover_media_transactions(service.session_factory)
            written = self.written()
            answers: list[Any] = [written]
            for row in service.invoke("history.activity", {"filter": "tools"})["entries"]:
                answers.append([row["title"], row["detail"], row["outcome"], row["undo_count"]])
                if written:
                    answers.extend(_undone(service, row))
        assert self.written() == 0, answers
        assert [song.read_bytes() for song in self.songs] == self.old


def _undone(service: AutomationService, row: dict[str, Any]) -> Iterator[Any]:
    """Press Undo of this row, as the History page does; what BeatNeat answers."""

    if row.get("undo_operation") == TAG_UNDO:
        done = service.invoke(TAG_UNDO, {"operation_id": row["undo_operation_id"]})
        yield done["status"], done.get("restored_count")
        yield from (one.get("reason") for one in done.get("left_out", ()))
    elif group := row.get("batch_undo_operation_id"):
        shown = service.invoke(f"{GROUP_UNDO}.preview", {"operation_id": group})
        yield shown["ready_count"], shown.get("reason")
        asked = {"operation_id": group, "confirmation_id": shown["confirmation_id"]}
        yield service.invoke(f"{GROUP_UNDO}.execute", asked)["message"]


@pytest.fixture
def library(tmp_path: Path) -> Library:
    return Library(tmp_path)


@pytest.fixture
def waiting(library: Library) -> Iterator[WriterLease]:
    """The other program. It wants to write, and its clock can run ahead."""

    engine = create_database(library.paths.database_path)
    lease = WriterLease(engine, kind="desktop", heartbeat_seconds=3600)
    yield lease
    lease.stop()
    engine.dispose()


def _started(target: Any, *args: Any) -> tuple[Any, Any]:
    here, there = SPAWN.Pipe()
    program = SPAWN.Process(target=target, args=(*args, there))
    program.start()
    there.close()
    return program, here


def _ended(program: Any) -> None:
    if program.is_alive():
        program.kill()
    program.join(30)


def _refused(lease: WriterLease) -> None:
    with (
        pytest.raises((WriterLeaseUnavailableError, WriterRecoveringError)),
        lease._engine.begin() as connection,
    ):
        connection.execute(text("DELETE FROM app_settings WHERE key = 'proof'"))


# Tag writes that were completed and not taken back since.
STANDS = """
SELECT count(*) FROM file_transaction_events AS made WHERE made.event_type = 'COMMITTED'
AND made.parent_operation_id IS NULL AND NOT EXISTS (
    SELECT 1 FROM file_transaction_events AS back
    WHERE back.parent_operation_id = made.operation_id AND back.event_type = 'COMMITTED')
"""
WRITES = "SELECT count(*) FROM file_transaction_events"


# ---- the cases ---------------------------------------------------------------------------------


def test_programs_that_want_to_write_at_once_take_turns(tmp_path: Path) -> None:
    database, sign, turns = tmp_path / "test.sqlite", tmp_path / "writing", 40
    create_database(database).dispose()
    ready, start = SPAWN.Semaphore(0), SPAWN.Event()
    programs = [
        _started(_takes_turns, str(database), str(sign), turns, ready, start) for _ in range(3)
    ]
    try:
        for _ in programs:
            assert ready.acquire(timeout=LONG)
        start.set()
        for _program, pipe in programs:
            assert pipe.poll(LONG)
            assert pipe.recv() == (turns, 0)
    finally:
        for program, pipe in programs:
            pipe.close()
            _ended(program)
    engine = create_database(database)
    with engine.connect() as connection:
        count = connection.execute(
            text("SELECT count(*) FROM app_settings WHERE key LIKE 'proof.%'")
        )
        assert count.scalar_one() == 3 * turns
    engine.dispose()
    assert live_holder(database) is None


@pytest.mark.parametrize("step", ("PREPARED", "PROMOTION_INTENT", "COMMITTED"))
def test_the_next_program_repairs_what_a_dead_one_left(
    library: Library, waiting: WriterLease, step: str
) -> None:
    program, pipe = _started(_edits, str(library.base), library.confirmation, step, 3)
    try:
        assert pipe.poll(LONG) and pipe.recv() == step
        assert not waiting.start()
        _refused(waiting)
        program.kill()
        program.join(30)
        assert waiting.acquire()
    finally:
        pipe.close()
        _ended(program)
    waiting.stop()
    library.is_undone_from_history()


def test_a_program_that_hangs_in_a_write_stays_the_only_writer(
    library: Library, waiting: WriterLease
) -> None:
    program, pipe = _started(_edits, str(library.base), library.confirmation, "COMMITTED", 3)
    try:
        assert pipe.poll(LONG)
        _hold(program.pid)
        try:
            waiting._now = lambda: datetime.now(UTC) + timedelta(hours=2)
            assert not waiting.start()
            assert str(program.pid) in (waiting.waiting_for_owner or "")
            _refused(waiting)
            assert live_holder(
                library.paths.database_path, now=datetime.now(UTC) + timedelta(hours=2)
            )
        finally:
            _hold(program.pid, go_on=True)
        pipe.recv()
        pipe.send("go on")
        assert pipe.poll(LONG)
        assert pipe.recv() == ("completed", SONGS)
        program.join(LONG)
        assert waiting.acquire()
        assert library.written() == SONGS
    finally:
        pipe.close()
        _ended(program)
    waiting.stop()
    library.is_undone_from_history()


@pytest.mark.parametrize("after", (1, 4))
def test_nothing_is_written_after_a_closing_program_gave_writing_back(
    library: Library, waiting: WriterLease, after: int
) -> None:
    program, pipe = _started(_serves_an_assistant, str(library.base), library.confirmation, after)
    try:
        end = time.monotonic() + LONG
        while program.is_alive() and live_holder(library.paths.database_path) is None:
            assert time.monotonic() < end
        waiting.start()
        while not waiting.acquire():
            assert time.monotonic() < end
        with waiting._engine.connect() as connection:
            seen = connection.exec_driver_sql("PRAGMA data_version").scalar_one()
            titles = library.titles()
            program.join(LONG)
            assert program.exitcode == 0
            later = connection.exec_driver_sql("PRAGMA data_version").scalar_one()
        assert (later, library.titles()) == (seen, titles), "another program was the writer"
    finally:
        pipe.close()
        _ended(program)
    waiting.stop()
    library.is_undone_from_history()


@pytest.mark.parametrize("after", (1, 4))
def test_the_next_server_and_a_closing_one_leave_every_song_whole(
    library: Library, after: int
) -> None:
    """The next program is the real background server. It repairs what it finds as soon as it may
    write, perhaps while the closing program still holds a song."""

    with closing(AutomationService.open(library.paths)) as service:
        program, pipe = _started(
            _serves_an_assistant, str(library.base), library.confirmation, after
        )
        lease: Any = None
        try:
            end = time.monotonic() + LONG
            while program.is_alive() and live_holder(library.paths.database_path) is None:
                assert time.monotonic() < end
            lease = cli._start_writer_lease(service, API_SERVER_KIND, "automation api")
            while not (lease.held or lease.acquire()):
                assert time.monotonic() < end
            assert service.writer_readiness is not None
            assert service.writer_readiness.wait_for_recovery(timeout=60)
            program.join(LONG)
            assert program.exitcode == 0
            # What the history says is what the songs are, without another start.
            with service.session_factory() as session:
                stands = session.execute(text(STANDS)).scalar_one()
            assert library.written() == stands, library.titles()
        finally:
            pipe.close()
            _ended(program)
            if lease is not None:
                lease.stop()
    library.is_undone_from_history()


def _hands_over(library: Library, moment: str) -> dict[str, Any]:
    """A server gives writing back just before or just after the third song takes its place, or
    between two songs, and the next one repairs what it finds before the first goes on. What came
    of it."""

    program, pipe = _started(
        _closes_on_a_slow_drive, str(library.base), library.confirmation, moment
    )
    with closing(AutomationService.open(library.paths)) as service:

        def count(what: str) -> int:
            with service.session_factory() as session:
                return int(session.execute(text(what)).scalar_one())

        lease: Any = None
        try:
            assert pipe.poll(LONG) and pipe.recv() == "gave back"
            lease = cli._start_writer_lease(service, API_SERVER_KIND, "automation api")
            assert lease.held or lease.acquire()
            assert service.writer_readiness is not None
            assert service.writer_readiness.wait_for_recovery(timeout=60)
            writes = count(WRITES)
            pipe.send("go on")
            assert pipe.poll(LONG)
            return {
                "answer": pipe.recv(),
                "written later": count(WRITES) - writes,
                "in the history": count(STANDS),
                "in the files": library.written(),
            }
        finally:
            pipe.close()
            _ended(program)
            if lease is not None:
                lease.stop()


@pytest.mark.parametrize("moment", ("before", "after", "between"))
def test_a_closing_server_writes_nothing_once_the_next_one_may_write(
    library: Library, moment: str
) -> None:
    came = _hands_over(library, moment)
    assert came["written later"] == 0, came


@pytest.mark.parametrize("moment", ("before", "after", "between"))
def test_every_song_of_a_closing_server_can_be_undone(library: Library, moment: str) -> None:
    came = _hands_over(library, moment)
    assert came["in the files"] == came["in the history"], came
    library.is_undone_from_history()


def test_a_write_that_is_still_running_is_refused_once_writing_is_given_back(
    library: Library,
) -> None:
    """The same in one program: whoever still writes through this library after ``stop``."""

    engine = create_database(library.paths.database_path)
    lease = WriterLease(engine, kind="automation mcp", heartbeat_seconds=3600)
    assert lease.start()
    lease.stop()
    try:
        _refused(lease)
    finally:
        engine.dispose()


def _hold(pid: int, *, go_on: bool = False) -> None:
    """Freeze every thread of a program, as a debugger or a hanging driver does."""

    if os.name != "nt":
        os.kill(pid, getattr(signal, "SIGCONT" if go_on else "SIGSTOP"))
        return
    kernel, ntdll = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x0800, False, pid))
    assert handle.value
    try:
        assert (ntdll.NtResumeProcess if go_on else ntdll.NtSuspendProcess)(handle) == 0
    finally:
        with suppress(OSError):
            kernel.CloseHandle(handle)
