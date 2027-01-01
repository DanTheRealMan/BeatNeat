"""0.7.80: the desktop app takes the database writer lease before its startup recovery.

Until 0.7.80 ``launch_app`` ran its startup recovery (interrupted scan jobs and research runs
released with ``stale_before`` = now; ``RECOVERY_INTENT`` and a classification appended to every
open cover, file and bulk transaction; projections finished; lossless conversions closed) before
the window without the writer lease the automation servers hold, so a desktop started beside a
writing API server released the server's live work. Everything here is synthetic: temporary
databases, two engines standing in for two processes, fake windows and applications, and fake
transaction recovery that records its calls.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from sqlalchemy import Engine, text

from beatneat.application import startup_restore as startup_restore_module
from beatneat.application import transaction_recovery
from beatneat.application.artwork_projection import ArtworkProjectionRecoverySummary
from beatneat.application.artwork_recovery import ArtworkRecoverySummary
from beatneat.application.bulk_file_recovery import BulkFileRecoverySummary
from beatneat.application.file_projection import FileProjectionRecoverySummary
from beatneat.application.file_recovery import FileRecoveryFailure, FileRecoverySummary
from beatneat.application.lossless_conversion import LosslessRecoverySummary
from beatneat.application.recovery_memo import RECOVERY_MEMO_FILE_NAME
from beatneat.application.startup_progress import StartupCancelled, observe_startup
from beatneat.config import AppPaths
from beatneat.db import writer_lease as writer_lease_module
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository, ScanJobRepository
from beatneat.db.writer_lease import (
    WriterLease,
    WriterLeaseUnavailableError,
    WriterRecoveringError,
)
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem import work_folder_notes
from beatneat.ui import app as app_module
from beatneat.ui.desktop_writer import (
    DESKTOP_WRITER_KIND,
    DesktopRecoveryFailedError,
    DesktopWriter,
)

SERVER_KIND = "automation API server"
SERVER_NAME = "background server"  # as a person reads the kind (0.9.9)


# --- helpers ---------------------------------------------------------------------------------


def _paths(tmp_path: Path) -> AppPaths:
    paths = AppPaths.from_base(tmp_path)
    for directory in (paths.data_dir, paths.cache_dir, paths.log_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return paths


def _seed_live_work(session_factory: SessionFactory, tmp_path: Path) -> tuple[str, int]:
    """A running scan job and a queued research run, as a writing server has them in flight.

    Both are stamped a few seconds back: a recovery releases a running job updated strictly
    before its own "now", and on a coarse clock tick the two stamps were sometimes equal.
    """

    with session_factory() as session:
        jobs = ScanJobRepository(session)
        job = jobs.create_queued(
            OperationScope(roots=(ScanRoot(tmp_path / "Music", recursive=False),))
        )
        now = datetime.now(UTC) - timedelta(seconds=5)
        jobs.mark_running(job.id, now=now)
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "Music" / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        session.commit()
    return job.id, run.id


def _work_states(session_factory: SessionFactory, job_id: str, run_id: int) -> tuple[str, str]:
    with session_factory() as session:
        job = ScanJobRepository(session).get(job_id)
        run_status = session.execute(
            text("SELECT status FROM identification_runs WHERE id = :id"), {"id": run_id}
        ).scalar_one()
    assert job is not None
    return job.status, str(run_status)


def _lease_row(engine: Engine) -> tuple[str, str] | None:
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT holder, kind FROM writer_leases WHERE id = 1")
        ).first()
    return None if row is None else (str(row.holder), str(row.kind))


def _insert_lease(engine: Engine, *, holder: str, process_id: int, heartbeat: datetime) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO writer_leases (id, holder, kind, process_id, acquired_at, "
                "heartbeat_at) VALUES (1, :holder, :kind, :pid, :now, :now)"
            ),
            {
                "holder": holder,
                "kind": SERVER_KIND,
                "pid": process_id,
                "now": heartbeat.isoformat(),
            },
        )


def _write_scratch(session_factory: SessionFactory, value: int) -> None:
    with session_factory() as session:
        session.execute(text("CREATE TABLE IF NOT EXISTS scratch_v0775 (id INTEGER)"))
        session.execute(text("INSERT INTO scratch_v0775 (id) VALUES (:id)"), {"id": value})
        session.commit()


@dataclass
class _Harness:
    """``launch_app`` with fakes for the Qt application, the window and transaction recovery."""

    tmp_path: Path
    monkeypatch: pytest.MonkeyPatch
    calls: list[str] = field(default_factory=list)
    windows: list[_Window] = field(default_factory=list)
    during_exec: Callable[[_Window], None] | None = None
    fail_artwork_recovery: bool = False
    observe_in_flight: bool = False

    def __post_init__(self) -> None:
        self.paths = _paths(self.tmp_path)
        harness = self
        monkeypatch = self.monkeypatch
        # launch_app installs the crash report store's hooks; a start that raises leaves them.
        monkeypatch.setattr(sys, "excepthook", sys.excepthook)
        monkeypatch.setattr(threading, "excepthook", threading.excepthook)
        monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: harness.paths))
        monkeypatch.setattr(app_module, "configure_logging", lambda *, log_path: None)
        monkeypatch.setattr(app_module, "configure_windows_app_identity", lambda: None)
        monkeypatch.setattr(app_module, "load_application_icon", lambda: object())

        class FakeApplication:
            @staticmethod
            def instance() -> None:
                return None

            def __init__(self, _argv: list[str]) -> None:
                pass

            def setApplicationName(self, _name: str) -> None:
                pass

            def setApplicationVersion(self, _version: str) -> None:
                pass

            def setWindowIcon(self, _icon: object) -> None:
                pass

            def setStyleSheet(self, _sheet: str) -> None:
                pass

            def exec(self) -> int:
                # This fake loop has no Qt controller. Keep it alive for the worker unless
                # the test itself needs to interact with a still-unavailable folder.
                writer = harness.windows[-1].writer if harness.windows else None
                if writer is not None and not harness.observe_in_flight:
                    _wait_for(lambda: writer.state != "recovering")
                if harness.during_exec is not None:
                    harness.during_exec(harness.windows[-1])
                return 0

        def window_factory(session_factory: SessionFactory, **_options: object) -> _Window:
            window = _Window(session_factory)
            harness.windows.append(window)
            harness.calls.append("window")
            return window

        monkeypatch.setattr(app_module, "QApplication", FakeApplication)
        monkeypatch.setattr(
            app_module.StartupPresenter,
            "run",
            lambda _self, work, _read_view, **_options: work(lambda: None),
        )
        monkeypatch.setattr(app_module, "MainWindow", window_factory)

        # Transaction recovery: fakes that record their calls (scan jobs and research runs are
        # recovered for real, so their rows show what recovery did).
        def recover_artwork(_store: object, **_options: object) -> ArtworkRecoverySummary:
            harness.calls.append("artwork-recovery")
            if harness.fail_artwork_recovery:
                raise RuntimeError("synthetic recovery failure")
            return ArtworkRecoverySummary()

        def recover_files(_store: object, **_options: object) -> FileRecoverySummary:
            harness.calls.append("file-recovery")
            return FileRecoverySummary()

        def recover_bulk(**_options: object) -> BulkFileRecoverySummary:
            harness.calls.append("bulk-recovery")
            return BulkFileRecoverySummary()

        def recover_conversions(_store: object) -> LosslessRecoverySummary:
            harness.calls.append("conversion-recovery")
            return LosslessRecoverySummary()

        shared = transaction_recovery.recover_media_transactions
        rename = transaction_recovery.recover_interrupted_filename_playlists

        def recover_media(factory: SessionFactory, **options: Any) -> object:
            harness.calls.append("shared-media-recovery")
            assert options["memo_path"] == harness.paths.cache_dir / RECOVERY_MEMO_FILE_NAME
            return shared(factory, **options)

        def recover_rename(factory: SessionFactory) -> object:
            harness.calls.append("rename-playlist-recovery")
            return rename(factory)

        class ArtworkProjection:
            def __init__(self, *, session_factory: object) -> None:
                pass

            def recover_pending(self) -> ArtworkProjectionRecoverySummary:
                harness.calls.append("artwork-projection-recovery")
                return ArtworkProjectionRecoverySummary()

        class FileProjection:
            def __init__(self, *, session_factory: object) -> None:
                pass

            def recover_pending(self) -> FileProjectionRecoverySummary:
                harness.calls.append("file-projection-recovery")
                return FileProjectionRecoverySummary()

            def project(self, _operation_id: str) -> None:
                pass

        real_recover_jobs = app_module.recover_interrupted_jobs

        def recover_jobs(session_factory: SessionFactory) -> int:
            harness.calls.append("job-recovery")
            return real_recover_jobs(session_factory)

        monkeypatch.setattr(app_module, "recover_interrupted_jobs", recover_jobs)
        monkeypatch.setattr(transaction_recovery, "recover_media_transactions", recover_media)
        monkeypatch.setattr(
            transaction_recovery, "recover_interrupted_filename_playlists", recover_rename
        )
        monkeypatch.setattr(transaction_recovery, "recover_artwork_transactions", recover_artwork)
        monkeypatch.setattr(transaction_recovery, "recover_file_transactions", recover_files)
        monkeypatch.setattr(transaction_recovery, "recover_bulk_file_transactions", recover_bulk)
        monkeypatch.setattr(
            transaction_recovery, "recover_interrupted_conversions", recover_conversions
        )
        monkeypatch.setattr(transaction_recovery, "ArtworkProjectionService", ArtworkProjection)
        monkeypatch.setattr(transaction_recovery, "FileProjectionService", FileProjection)

    @property
    def database(self) -> Path:
        return self.paths.database_path

    def recovery_calls(self) -> list[str]:
        return [call for call in self.calls if call.endswith("recovery")]


class _Window:
    def __init__(self, session_factory: SessionFactory) -> None:
        self.session_factory = session_factory
        self.writer: DesktopWriter | None = None
        self.notices: list[tuple[str, str, bool]] = []
        self.inspected = False
        self.resumed: int | None = None
        self.refusals: list[str] = []

    def setWindowIcon(self, _icon: object) -> None:
        pass

    def show(self) -> None:
        pass

    def attach_database_writer(self, writer: DesktopWriter) -> None:
        self.writer = writer

    def show_startup_notice(self, title: str, message: str, *, warning: bool) -> None:
        self.notices.append((title, message, warning))

    def inspect_transaction_recovery_in_background(self) -> None:
        self.inspected = True

    def resume_recovered_jobs(self, count: int) -> None:
        self.resumed = count

    def report_database_write_refused(self, message: str) -> None:
        self.refusals.append(message)


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Harness]:
    yield _Harness(tmp_path, monkeypatch)


ALL_RECOVERY = [
    "job-recovery",
    "shared-media-recovery",
    "artwork-recovery",
    "artwork-projection-recovery",
    "file-recovery",
    "file-projection-recovery",
    "bulk-recovery",
    "rename-playlist-recovery",
    "conversion-recovery",
]


# --- the race ----------------------------------------------------------------------------------


def test_startup_recovery_itself_releases_a_live_servers_work(tmp_path: Path) -> None:
    """The race: the recovery the desktop ran before its window checks no lease.

    A server holds the lease and has a scan job running and a research run queued; the
    recovery ``launch_app`` ran unconditionally until 0.7.80 marks both interrupted from a second
    engine (the desktop's process), while the server's guard protects only its own engine.
    """

    database = tmp_path / "inventory.sqlite3"
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server = WriterLease(server_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
    try:
        assert server.start()
        job_id, run_id = _seed_live_work(create_session_factory(server_engine), tmp_path)

        released = app_module.run_startup_recovery(
            create_session_factory(desktop_engine), _paths(tmp_path)
        )

        assert released == 2
        assert _work_states(create_session_factory(server_engine), job_id, run_id) == (
            "interrupted",
            "failed",
        )
        assert server.held  # nothing told the server
    finally:
        server.stop()
        server_engine.dispose()
        desktop_engine.dispose()


# --- startup -----------------------------------------------------------------------------------


def test_a_desktop_started_beside_a_live_server_leaves_its_work_alone(harness: _Harness) -> None:
    server_engine = create_database(harness.database)
    server = WriterLease(server_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
    observed: dict[str, Any] = {}
    try:
        assert server.start()
        server_factory = create_session_factory(server_engine)
        job_id, run_id = _seed_live_work(server_factory, harness.tmp_path)

        def during_exec(window: _Window) -> None:
            assert window.writer is not None
            observed["state"] = window.writer.state
            observed["refusal"] = window.writer.refusal()
            with pytest.raises(WriterLeaseUnavailableError, match=SERVER_NAME) as refused:
                _write_scratch(window.session_factory, 1)
            observed["message"] = str(refused.value)

        harness.during_exec = during_exec
        assert app_module.launch_app() == 0

        # No recovery of any kind ran; the server's work is as it was.
        assert harness.recovery_calls() == []
        assert _work_states(server_factory, job_id, run_id) == ("running", "queued")
        window = harness.windows[-1]
        assert observed["state"] == "read_only"
        assert SERVER_NAME in observed["refusal"]
        assert "read-only" in observed["message"]
        assert not window.inspected  # the server's open transactions would be listed
        assert window.resumed is None
        [(title, message, warning)] = window.notices
        assert warning
        # 0.8.x (unreleased; part Y): the title says plainly who is writing; the holder's
        # process and id are in the details.
        assert title == "Read-only: the background server on this computer is writing"
        assert SERVER_NAME in message and "checks for interrupted work" in message
        assert "writer lease" not in message
        # The server still holds the lease; the desktop never took it.
        assert _lease_row(server_engine) == (server.holder, SERVER_KIND)
        assert server.renew()
    finally:
        server.stop()
        server_engine.dispose()


def test_late_writer_repeats_the_shared_media_sequence_off_the_window_thread(
    harness: _Harness,
) -> None:
    engine = create_database(harness.database)
    server = WriterLease(engine, kind=SERVER_KIND, heartbeat_seconds=3600)
    settled = threading.Event()
    workers: list[int] = []
    real_rename = transaction_recovery.recover_interrupted_filename_playlists

    def recover_rename(factory: SessionFactory) -> object:
        workers.append(threading.get_ident())
        return real_rename(factory)

    def during_exec(window: _Window) -> None:
        writer = window.writer
        assert writer is not None and writer.state == "read_only"
        assert harness.recovery_calls() == []
        writer.add_listener(
            lambda: settled.set() if writer.state in {"ready", "recovery_failed"} else None
        )
        server.stop()
        assert writer.take_back()
        assert settled.wait(10)
        assert writer.state == "ready"
        assert harness.recovery_calls() == ALL_RECOVERY
        assert len(workers) == 1 and workers[0] != threading.get_ident()

    harness.monkeypatch.setattr(
        transaction_recovery, "recover_interrupted_filename_playlists", recover_rename
    )
    harness.during_exec = during_exec
    try:
        assert server.start()
        assert app_module.launch_app() == 0
    finally:
        server.stop()
        engine.dispose()


def test_cancel_after_rename_does_not_start_the_next_media_family(harness: _Harness) -> None:
    cancel = threading.Event()

    def cancel_during_rename(_factory: SessionFactory) -> int:
        cancel.set()
        return 0

    harness.monkeypatch.setattr(
        transaction_recovery, "recover_interrupted_filename_playlists", cancel_during_rename
    )
    engine = create_database(harness.database)
    try:
        with observe_startup(None, cancel=cancel), pytest.raises(StartupCancelled):
            app_module.run_startup_recovery(create_session_factory(engine), harness.paths)
        assert harness.recovery_calls()[-1] == "bulk-recovery"
    finally:
        engine.dispose()


def test_shared_recovery_keeps_the_desktop_warning_for_each_unclosed_name_once(
    harness: _Harness,
) -> None:
    failed = tuple(
        FileRecoveryFailure(str(index), name, "synthetic")
        for index, name in enumerate(("song.mp3", "song.mp3", "next.mp3"))
    )
    harness.monkeypatch.setattr(
        transaction_recovery,
        "recover_file_transactions",
        lambda *_args, **_kwargs: FileRecoverySummary(failed=failed),
    )
    received: list[tuple[str, ...]] = []
    engine = create_database(harness.database)
    try:
        app_module.run_startup_recovery(
            create_session_factory(engine), harness.paths, warn_unclosed=received.append
        )
        assert received == [("song.mp3", "next.mp3")]
    finally:
        engine.dispose()


def test_the_start_names_a_hidden_folder_that_it_cannot_settle(harness: _Harness) -> None:
    """0.9.12: once. The next start keeps still about it."""

    folder = harness.paths.data_dir / "Music" / f".beatneat-recovery-{'a' * 32}"
    folder.mkdir(parents=True)
    (folder / "Song.mp3").write_bytes(b"a song")
    received: list[tuple[str, ...]] = []
    engine = create_database(harness.database)
    try:
        for _start in range(2):
            app_module.run_startup_recovery(
                create_session_factory(engine), harness.paths, warn_folders=received.append
            )
            work_folder_notes.found(folder)  # by a scan
        app_module.run_startup_recovery(
            create_session_factory(engine), harness.paths, warn_folders=received.append
        )
        assert received == [(str(folder),)]
        assert (folder / "Song.mp3").read_bytes() == b"a song"
    finally:
        engine.dispose()


def test_a_read_only_start_opens_the_windows_own_notice_with_its_take_over(
    harness: _Harness,
) -> None:
    """The window's ``show_read_only_notice`` (it offers "Take over writing…") replaces it."""

    class NoticeWindow(_Window):
        def __init__(self, session_factory: SessionFactory) -> None:
            super().__init__(session_factory)
            self.read_only_notices: list[str | None] = []

        def show_read_only_notice(self) -> None:
            assert self.writer is not None
            record = self.writer.holder_record
            self.read_only_notices.append(None if record is None else record.describe())

    windows: list[NoticeWindow] = []

    def window_factory(session_factory: SessionFactory, **_options: object) -> NoticeWindow:
        window = NoticeWindow(session_factory)
        windows.append(window)
        return window

    harness.monkeypatch.setattr(app_module, "MainWindow", window_factory)
    server_engine = create_database(harness.database)
    server = WriterLease(server_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
    try:
        assert server.start()
        assert app_module.launch_app() == 0

        [window] = windows
        assert window.read_only_notices == [server_holder_text(server)]
        assert window.notices == []  # not the plain notice as well
        assert harness.recovery_calls() == []
    finally:
        server.stop()
        server_engine.dispose()


def server_holder_text(lease: WriterLease) -> str:
    return f"{SERVER_NAME} (process {os.getpid()}, {lease.holder})"


def test_unreachable_drive_does_not_delay_window_or_admit_writes(harness: _Harness) -> None:
    """The share answers only once the event loop has proved the desktop is usable."""
    entered = threading.Event()
    answer = threading.Event()
    settled = threading.Event()
    caller = threading.current_thread()
    threads: list[threading.Thread] = []
    rename = transaction_recovery.recover_interrupted_filename_playlists

    def stalled(factory: SessionFactory) -> object:
        threads.append(threading.current_thread())
        entered.set()
        answer.wait(5)  # A synchronous regression must fail without hanging the test process.
        return rename(factory)

    def during_exec(window: _Window) -> None:
        writer = window.writer
        assert writer is not None
        try:
            assert entered.wait(10)
            assert threads and threads[0] is not caller
            assert writer.state == "recovering"
            assert "playlists affected by renaming" in writer.recovery_progress
            assert writer.check_change() and writer.begin_handover()
            with window.session_factory() as session:
                assert session.scalar(text("SELECT 1")) == 1
            with pytest.raises(WriterRecoveringError):
                _write_scratch(window.session_factory, 1)
            writer.add_listener(lambda: settled.set() if writer.state == "ready" else None)
        finally:
            answer.set()
        assert settled.wait(10)
        assert writer.recovery_progress == ""
        _write_scratch(window.session_factory, 2)

    harness.monkeypatch.setattr(
        transaction_recovery, "recover_interrupted_filename_playlists", stalled
    )
    harness.observe_in_flight = True
    harness.during_exec = during_exec
    assert app_module.launch_app() == 0
    assert harness.recovery_calls() == ALL_RECOVERY


def test_a_desktop_started_with_the_lease_free_recovers_first_and_holds_it(
    harness: _Harness,
) -> None:
    # Work a previous process abandoned (nobody holds the lease).
    seed_engine = create_database(harness.database)
    seed_factory = create_session_factory(seed_engine)
    job_id, run_id = _seed_live_work(seed_factory, harness.tmp_path)
    observed: dict[str, Any] = {}

    def during_exec(window: _Window) -> None:
        assert window.writer is not None
        observed["state"] = window.writer.state
        observed["row"] = _lease_row(seed_engine)
        # A server started now runs read-only, naming the desktop.
        server = WriterLease(seed_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
        try:
            observed["server_started"] = server.start()
            observed["server_saw"] = server.other_holder
            with pytest.raises(WriterLeaseUnavailableError, match="desktop app"):
                _write_scratch(seed_factory, 1)
        finally:
            server.stop()
        _write_scratch(window.session_factory, 2)  # the desktop writes

    harness.during_exec = during_exec
    try:
        assert app_module.launch_app() == 0

        assert harness.recovery_calls() == ALL_RECOVERY
        assert harness.calls.index("window") < harness.calls.index("job-recovery")
        assert _work_states(seed_factory, job_id, run_id) == ("interrupted", "failed")
        window = harness.windows[-1]
        assert window.writer is not None and window.writer.recovered_jobs == 2
        assert window.notices == []
        assert observed["state"] == "ready"
        assert observed["row"] is not None and observed["row"][1] == DESKTOP_WRITER_KIND
        assert observed["server_started"] is False
        assert "desktop app" in observed["server_saw"]
        # Released when the window closed: a server takes the lease at once.
        assert _lease_row(seed_engine) is None
        server = WriterLease(seed_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
        assert server.acquire()
        server.release()
    finally:
        seed_engine.dispose()


def test_without_released_work_a_start_leaves_inspection_to_the_window_controller(
    harness: _Harness,
) -> None:
    assert app_module.launch_app() == 0
    window = harness.windows[-1]
    assert harness.recovery_calls() == ALL_RECOVERY
    assert window.writer is not None and window.writer.recovered_jobs == 0
    assert not window.inspected and window.resumed is None and window.notices == []


def test_a_dead_holder_on_this_computer_is_taken_over_and_its_work_recovered(
    harness: _Harness,
) -> None:
    engine = create_database(harness.database)
    try:
        job_id, run_id = _seed_live_work(create_session_factory(engine), harness.tmp_path)
        dead_pid = 2_000_000_001
        _insert_lease(
            engine,
            holder=f"{socket.gethostname()}:{dead_pid}:dead0000",
            process_id=dead_pid,
            heartbeat=datetime.now(UTC),  # fresh: only the process check frees it
        )
        real_exists = writer_lease_module._process_exists
        harness.monkeypatch.setattr(
            writer_lease_module,
            "_process_exists",
            lambda pid: False if pid == dead_pid else real_exists(pid),
        )

        assert app_module.launch_app() == 0

        assert harness.recovery_calls() == ALL_RECOVERY
        assert _work_states(create_session_factory(engine), job_id, run_id) == (
            "interrupted",
            "failed",
        )
        assert harness.windows[-1].notices == []
    finally:
        engine.dispose()


def test_a_live_holder_process_on_this_computer_keeps_the_desktop_read_only(
    harness: _Harness,
) -> None:
    import os

    engine = create_database(harness.database)
    try:
        job_id, run_id = _seed_live_work(create_session_factory(engine), harness.tmp_path)
        # This test's own process stands in for a live server process on this computer.
        _insert_lease(
            engine,
            holder=f"{socket.gethostname()}:{os.getpid()}:live0000",
            process_id=os.getpid(),
            heartbeat=datetime.now(UTC),
        )

        assert app_module.launch_app() == 0

        assert harness.recovery_calls() == []
        assert _work_states(create_session_factory(engine), job_id, run_id) == (
            "running",
            "queued",
        )
        assert harness.windows[-1].notices[0][0].startswith("Read-only")
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("age", "read_only"),
    [(timedelta(seconds=30), True), (timedelta(minutes=5), False)],
    ids=["fresh-elsewhere", "stale-elsewhere"],
)
def test_a_holder_on_another_computer_counts_until_its_lease_goes_stale(
    harness: _Harness, age: timedelta, read_only: bool
) -> None:
    engine = create_database(harness.database)
    try:
        _insert_lease(
            engine,
            holder="another-computer:4242:remote00",
            process_id=4242,
            heartbeat=datetime.now(UTC) - age,
        )

        assert app_module.launch_app() == 0

        assert (harness.recovery_calls() == []) is read_only
        assert bool(harness.windows[-1].notices) is read_only
        if read_only:
            assert _lease_row(engine) == ("another-computer:4242:remote00", SERVER_KIND)
        else:
            assert _lease_row(engine) is None  # taken over, then released at exit
    finally:
        engine.dispose()


def test_a_recovery_that_raises_at_start_keeps_the_window_read_only_until_close(
    harness: _Harness,
) -> None:
    harness.fail_artwork_recovery = True
    failures = []
    harness.monkeypatch.setattr(
        app_module,
        "_show_startup_error",
        lambda step, explanation: failures.append((step, explanation)),
    )

    def check_failure(window: _Window) -> None:
        assert window.writer is not None and window.writer.state == "recovery_failed"
        with pytest.raises(DesktopRecoveryFailedError) as failed:
            _write_scratch(window.session_factory, 7)
        assert "synthetic recovery failure" not in str(failed.value)

    harness.during_exec = check_failure
    assert app_module.launch_app() == 0
    assert failures == []

    assert "window" in harness.calls
    engine = create_database(harness.database)
    try:
        assert _lease_row(engine) is None  # a server can take it over at once
    finally:
        engine.dispose()


# --- later -------------------------------------------------------------------------------------


@dataclass
class _Pair:
    """A server and a desktop on two engines of one database."""

    server_engine: Engine
    desktop_engine: Engine
    server: WriterLease
    desktop_lease: WriterLease

    @property
    def desktop_factory(self) -> SessionFactory:
        return create_session_factory(self.desktop_engine)

    def close(self) -> None:
        self.desktop_lease.stop()
        self.server.stop()
        self.server_engine.dispose()
        self.desktop_engine.dispose()


def _pair(tmp_path: Path, **desktop_options: Any) -> _Pair:
    database = tmp_path / "inventory.sqlite3"
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    return _Pair(
        server_engine=server_engine,
        desktop_engine=desktop_engine,
        server=WriterLease(server_engine, kind=SERVER_KIND, heartbeat_seconds=3600),
        desktop_lease=WriterLease(
            desktop_engine,
            kind=DESKTOP_WRITER_KIND,
            acquire_in_background=False,
            heartbeat_seconds=desktop_options.pop("heartbeat_seconds", 3600),
            **desktop_options,
        ),
    )


class _BlockingRecovery:
    """A recovery that waits until released and records the thread it ran on."""

    def __init__(self, *, released: int = 0, error: Exception | None = None) -> None:
        self.release = threading.Event()
        self.started = threading.Event()
        self.finished = threading.Event()
        self.threads: list[threading.Thread] = []
        self.released = released
        self.error = error

    def __call__(self) -> int:
        self.threads.append(threading.current_thread())
        self.started.set()
        try:
            assert self.release.wait(10)
            if self.error is not None:
                raise self.error
            return self.released
        finally:
            self.finished.set()


def _wait_for(predicate: Callable[[], bool]) -> None:
    deadline = datetime.now(UTC) + timedelta(seconds=10)
    while not predicate():
        assert datetime.now(UTC) < deadline, "timed out"
        threading.Event().wait(0.01)


def test_close_while_drive_is_away_keeps_lease_until_recovery_stops(tmp_path: Path) -> None:
    pair = _pair(tmp_path)
    recovery = _BlockingRecovery()
    disposed = threading.Event()
    notifications: list[str] = []
    try:
        writer = DesktopWriter(pair.desktop_lease, recover=recovery, defer_start=True)
        assert writer.start()
        assert writer.state == "recovering" and not recovery.started.is_set()
        writer.start_pending_recovery()
        writer.start_pending_recovery()
        assert recovery.started.wait(10)
        writer.add_listener(lambda: notifications.append(writer.state))
        writer.stop(after_release=disposed.set)
        assert not disposed.is_set() and not pair.server.acquire()
        with pytest.raises(WriterLeaseUnavailableError):
            _write_scratch(pair.desktop_factory, 7)
        recovery.release.set()
        assert disposed.wait(10)
        assert pair.server.acquire()
        assert writer.recovery_runs == 1
        assert not notifications
    finally:
        recovery.release.set()
        pair.close()


def test_start_cancelled_before_show_never_dispatches_recovery(tmp_path: Path) -> None:
    pair = _pair(tmp_path)
    try:
        writer = DesktopWriter(
            pair.desktop_lease, recover=lambda: pytest.fail("cancelled"), defer_start=True
        )
        assert writer.start()
        writer.stop()
        writer.start_pending_recovery()
        assert writer.recovery_runs == 0 and pair.server.acquire()
    finally:
        pair.close()


def test_a_later_change_takes_the_lease_and_recovery_runs_before_any_write(
    tmp_path: Path,
) -> None:
    pair = _pair(tmp_path)
    recovery = _BlockingRecovery(released=3)
    changes: list[str] = []
    try:
        assert pair.server.start()
        writer = DesktopWriter(pair.desktop_lease, recover=recovery)
        writer.add_listener(lambda: changes.append(writer.state))
        assert writer.start() is False
        assert writer.state == "read_only" and writer.recovery_runs == 0
        with pytest.raises(WriterLeaseUnavailableError, match=SERVER_NAME):
            _write_scratch(pair.desktop_factory, 1)

        pair.server.stop()  # the server exits (a deploy, or the user stopped it)
        pair.desktop_lease._last_attempt = 0.0  # the next write retries the lease at once

        # The change that takes the lease is refused too: recovery runs first, in its own thread.
        with pytest.raises(WriterRecoveringError, match="startup recovery"):
            _write_scratch(pair.desktop_factory, 2)
        assert recovery.started.wait(10)
        assert writer.state == "recovering"
        assert recovery.threads[0] is not threading.current_thread()
        with pytest.raises(WriterRecoveringError):
            _write_scratch(pair.desktop_factory, 3)
        # A server started meanwhile is read-only: the desktop holds the lease.
        late_server = WriterLease(pair.server_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
        assert late_server.start() is False
        late_server.stop()

        recovery.release.set()
        _wait_for(lambda: writer.state == "ready")
        _wait_for(lambda: changes[-1:] == ["ready"])
        assert writer.recovered_jobs == 3 and writer.recovery_runs == 1
        assert changes[0] == "recovering"
        _write_scratch(pair.desktop_factory, 4)  # accepted now
        with pair.desktop_engine.connect() as connection:
            assert connection.execute(text("SELECT id FROM scratch_v0775")).scalars().all() == [4]
    finally:
        recovery.release.set()
        pair.close()


def test_a_later_recovery_that_fails_keeps_every_write_refused(tmp_path: Path) -> None:
    pair = _pair(tmp_path)
    recovery = _BlockingRecovery(error=OSError("synthetic"))
    try:
        assert pair.server.start()
        writer = DesktopWriter(pair.desktop_lease, recover=recovery)
        assert writer.start() is False
        pair.server.stop()
        pair.desktop_lease._last_attempt = 0.0
        with pytest.raises(WriterRecoveringError):
            _write_scratch(pair.desktop_factory, 1)
        recovery.release.set()
        _wait_for(lambda: writer.state == "recovery_failed")

        assert writer.recovery_error == "OSError"
        for value in (2, 3):
            with pytest.raises(DesktopRecoveryFailedError, match="Close BeatNeat"):
                _write_scratch(pair.desktop_factory, value)
        assert "recovery failed" in (writer.refusal() or "")
        assert pair.desktop_lease.held  # held, so no server writes either until it closes
    finally:
        recovery.release.set()
        pair.close()


def test_a_failed_recovery_names_its_step_and_logs_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.67: the window names the step without a path. Only the log has the reason."""

    from beatneat.ui import desktop_writer

    logged: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        desktop_writer, "diagnostic_event", lambda event, **fields: logged.append((event, fields))
    )
    pair = _pair(tmp_path)

    def recover() -> int:
        writer.report_recovery("Checking interrupted cover writes.")
        raise OSError("cannot read D:/Music/Song.mp3")

    writer = DesktopWriter(pair.desktop_lease, recover=recover)
    try:
        with pytest.raises(OSError, match="cannot read"):
            writer.start()
        assert writer.recovery_error == "OSError while checking interrupted cover writes"
        ((event, fields),) = logged
        assert event == "startup_recovery_failed"
        assert fields["step"] == "interrupted cover writes" and "Song.mp3" in str(fields["reason"])
    finally:
        pair.close()


def test_the_desktop_heartbeat_never_takes_the_lease_in_the_background(tmp_path: Path) -> None:
    """An idle read-only window leaves a free lease to the server that restarts next."""

    pair = _pair(tmp_path, heartbeat_seconds=0.02)
    recovery = _BlockingRecovery()
    recovery.release.set()
    try:
        assert pair.server.start()
        writer = DesktopWriter(pair.desktop_lease, recover=recovery)
        assert writer.start() is False
        pair.server.stop()
        threading.Event().wait(0.3)  # about 15 heartbeats

        assert not pair.desktop_lease.held and writer.state == "read_only"
        assert recovery.threads == []
        restarted = WriterLease(pair.server_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
        assert restarted.start()  # the restarted server takes it
        restarted.stop()
    finally:
        pair.close()


def test_a_servers_heartbeat_still_takes_a_freed_lease(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    first_engine = create_database(database)
    second_engine = create_database(database)
    first = WriterLease(first_engine, kind="first", heartbeat_seconds=3600)
    second = WriterLease(second_engine, kind="second", heartbeat_seconds=0.02)
    try:
        assert first.start()
        assert not second.start()
        first.stop()
        _wait_for(lambda: second.held)
    finally:
        second.stop()
        first.stop()
        first_engine.dispose()
        second_engine.dispose()


def test_a_desktop_that_loses_its_lease_turns_read_only_and_recovers_when_it_retakes_it(
    tmp_path: Path,
) -> None:
    """An older desktop's lease expired while it slept. It must detect the takeover."""

    clock = {"now": datetime(2026, 10, 18, 12, tzinfo=UTC)}
    pair = _pair(tmp_path, now=lambda: clock["now"])
    pair.desktop_lease.holder = pair.desktop_lease.holder.rsplit(".p", 1)[0]
    pair.server = WriterLease(
        pair.server_engine, kind=SERVER_KIND, now=lambda: clock["now"], heartbeat_seconds=3600
    )
    recoveries: list[str] = []
    later = threading.Event()

    def recover() -> int:
        recoveries.append(threading.current_thread().name)
        if len(recoveries) > 1:  # the recovery when the lease is taken again waits
            assert later.wait(10)
        return 0

    try:
        writer = DesktopWriter(pair.desktop_lease, recover=recover)
        assert writer.start() is True and writer.state == "ready"
        assert recoveries == [threading.current_thread().name]  # at start, before the window

        clock["now"] += timedelta(seconds=91)
        assert pair.server.start()  # stale: taken over
        assert not pair.desktop_lease.renew()
        assert writer.state == "read_only"
        with pytest.raises(WriterLeaseUnavailableError, match="read-only"):
            _write_scratch(pair.desktop_factory, 1)

        pair.server.stop()
        pair.desktop_lease._last_attempt = 0.0
        with pytest.raises(WriterRecoveringError):
            _write_scratch(pair.desktop_factory, 2)
        assert writer.state == "recovering"
        later.set()
        _wait_for(lambda: writer.state == "ready")
        assert len(recoveries) == 2 and writer.recovery_runs == 2
        _write_scratch(pair.desktop_factory, 3)
    finally:
        later.set()
        pair.close()


# --- refusals that reach an exception hook -------------------------------------------------------


def test_refused_writes_reach_the_window_and_other_errors_the_crash_hooks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    system_seen: list[type[BaseException]] = []
    thread_seen: list[type[BaseException]] = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, _error, _trace: system_seen.append(kind))
    monkeypatch.setattr(
        threading, "excepthook", lambda arguments: thread_seen.append(arguments.exc_type)
    )
    crash_hook, crash_thread_hook = sys.excepthook, threading.excepthook
    reported: list[str] = []

    with app_module.refused_writes_reported(reported.append):
        refused = WriterLeaseUnavailableError("Another BeatNeat process holds it")
        sys.excepthook(type(refused), refused, None)
        sys.excepthook(ValueError, ValueError("boom"), None)

        def refuse_in_thread() -> None:
            raise WriterRecoveringError("writer_recovering: synthetic")

        def fail_in_thread() -> None:
            raise KeyError("boom")

        for target in (refuse_in_thread, fail_in_thread):
            thread = threading.Thread(target=target)
            thread.start()
            thread.join()

    assert reported == [
        "Another BeatNeat process holds it",
        "writer_recovering: synthetic",
    ]
    assert system_seen == [ValueError]
    assert thread_seen == [KeyError]
    # The hooks installed before (the crash report store's) are back.
    assert sys.excepthook is crash_hook
    assert threading.excepthook is crash_thread_hook


# --- a scheduled database restore ----------------------------------------------------------------


class _PendingRestore:
    """``DatabaseMaintenanceService`` with a restore scheduled; records whether it was applied."""

    applied: ClassVar[list[Path]] = []

    def __init__(self, database_path: Path, _data_dir: Path) -> None:
        self.database_path = database_path

    def pending_restore(self) -> object:
        return object()

    def apply_pending_restore(self) -> None:
        _PendingRestore.applied.append(self.database_path)


def test_a_scheduled_restore_is_postponed_while_a_live_server_holds_the_lease(
    harness: _Harness,
) -> None:
    _PendingRestore.applied = []
    harness.monkeypatch.setattr(
        startup_restore_module, "DatabaseMaintenanceService", _PendingRestore
    )
    server_engine = create_database(harness.database)
    server = WriterLease(server_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
    try:
        assert server.start()

        assert app_module.launch_app() == 0

        assert _PendingRestore.applied == []  # the file the server writes was not replaced
        titles = [title for title, _message, _warning in harness.windows[-1].notices]
        assert titles == [
            "Database restore postponed",
            "Read-only: the background server on this computer is writing",
        ]
        assert SERVER_NAME in harness.windows[-1].notices[0][1]
    finally:
        server.stop()
        server_engine.dispose()


def test_a_postponed_restore_is_a_need_home_lists(harness: _Harness) -> None:
    """0.8.61: the database's own state at startup goes to Home's Configuration and health."""

    _PendingRestore.applied = []
    harness.monkeypatch.setattr(
        startup_restore_module, "DatabaseMaintenanceService", _PendingRestore
    )

    class HealthWindow(_Window):
        def __init__(self, session_factory: SessionFactory) -> None:
            super().__init__(session_factory)
            self.health_notices: list[str] = []

        def show_startup_health_notice(self, title: str, _message: str) -> None:
            self.health_notices.append(title)

    windows: list[HealthWindow] = []

    def window_factory(session_factory: SessionFactory, **_options: object) -> HealthWindow:
        window = HealthWindow(session_factory)
        windows.append(window)
        return window

    harness.monkeypatch.setattr(app_module, "MainWindow", window_factory)
    server_engine = create_database(harness.database)
    server = WriterLease(server_engine, kind=SERVER_KIND, heartbeat_seconds=3600)
    try:
        assert server.start()
        assert app_module.launch_app() == 0
        [window] = windows
        assert window.health_notices == ["Database restore postponed"]
        # The read-only notice is the window's own state, not a Home-only need.
        assert [title for title, _message, _warning in window.notices] == [
            "Read-only: the background server on this computer is writing"
        ]
    finally:
        server.stop()
        server_engine.dispose()


def test_a_scheduled_restore_is_applied_when_nobody_holds_the_lease(harness: _Harness) -> None:
    _PendingRestore.applied = []
    harness.monkeypatch.setattr(
        startup_restore_module, "DatabaseMaintenanceService", _PendingRestore
    )

    assert app_module.launch_app() == 0

    assert _PendingRestore.applied == [harness.database]


def test_the_lease_probe_reads_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "inventory.sqlite3"
    assert writer_lease_module.live_holder(database) is None  # no database file: no holder
    engine = create_database(database)
    try:
        assert writer_lease_module.live_holder(database) is None  # no row
        now = datetime.now(UTC)
        _insert_lease(engine, holder="another-computer:7:remote00", process_id=7, heartbeat=now)
        before = database.stat().st_mtime_ns
        holder = writer_lease_module.live_holder(database)
        assert holder == f"{SERVER_NAME} (process 7, another-computer:7:remote00)"
        assert database.stat().st_mtime_ns == before
        assert writer_lease_module.live_holder(database, now=now + timedelta(seconds=91)) is None
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE writer_leases SET holder = :holder"),
                {"holder": f"{socket.gethostname()}:7:local000"},
            )
        monkeypatch.setattr(writer_lease_module, "_process_exists", lambda _pid: False)
        assert writer_lease_module.live_holder(database) is None  # its process is gone
        monkeypatch.setattr(writer_lease_module, "_process_exists", lambda _pid: True)
        assert writer_lease_module.live_holder(database) is not None
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE writer_leases"))
        assert writer_lease_module.live_holder(database) is None  # no lease table at all
    finally:
        engine.dispose()


# --- changes that do not start with a database write ---------------------------------------------


def test_a_change_that_writes_files_first_is_refused_while_read_only(tmp_path: Path) -> None:
    pair = _pair(tmp_path)
    recovery = _BlockingRecovery()
    try:
        assert pair.server.start()
        writer = DesktopWriter(pair.desktop_lease, recover=recovery)
        assert writer.start() is False

        refusal = writer.check_change()
        assert refusal is not None and SERVER_NAME in refusal
        assert recovery.threads == []

        # The server stops: the check takes the lease at once and recovery runs before the change.
        pair.server.stop()
        refusal = writer.check_change()
        assert refusal is not None and refusal.startswith("writer_recovering")
        assert pair.desktop_lease.held
        assert recovery.started.wait(10)
        recovery.release.set()
        _wait_for(lambda: writer.state == "ready")
        assert writer.check_change() is None
    finally:
        recovery.release.set()
        pair.close()
