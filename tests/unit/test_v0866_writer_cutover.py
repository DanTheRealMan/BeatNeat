"""Exercise the pre-rename desktop's reservation protocol against a BeatNeat API writer.

Use separate engines even on the same file. There is no HTTP server or desktop window here.
The old desktop knows only its own data folder, the writer lease and an API restart marker.
"""

from contextlib import ExitStack
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from tests.migration_head import HEAD_REVISION

from beatneat import platform_paths
from beatneat.application import data_cutover_launch, update_bootstrap
from beatneat.application.data_cutover_state import CutoverLayout, CutoverPhase, CutoverStore
from beatneat.application.upgrade_reservation import (
    API_SERVER_KIND,
    UPDATE_PENDING_MESSAGE,
    UpdatePendingError,
    UpgradeReservation,
    UpgradeReservationStore,
)
from beatneat.automation.upgrade_handoff import ServerUpgradeHandoff
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository, utc_now
from beatneat.db.writer_lease import (
    WriterDrainingError,
    WriterLease,
    WriterLeaseUnavailableError,
    live_holder_record,
)
from beatneat.platform_paths import AppPaths
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter


def _folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CutoverStore:
    base = tmp_path.resolve()

    def directories(name: str, author: str, *, version: str) -> SimpleNamespace:
        root = base / author / name / version
        return SimpleNamespace(
            user_data_dir=str(root / "data"),
            user_cache_dir=str(root / "cache"),
            user_log_dir=str(root / "logs"),
        )

    monkeypatch.chdir(base)
    monkeypatch.setattr(platform_paths, "PlatformDirs", directories)
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    monkeypatch.setattr(platform_paths, "_HAS_RETAINED_ROOT", False)
    monkeypatch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", False)
    old, new = platform_paths.platform_data_families()
    store = CutoverStore(CutoverLayout(old, new))
    monkeypatch.setattr(data_cutover_launch, "_store", lambda: store)
    old.data_dir.mkdir(parents=True)
    return store


def _record(engine: Engine, transport: str) -> str:
    run_id = uuid4().hex
    with engine.begin() as connection:
        runs = OperationRunRepository(connection)
        assert runs.insert(
            run_id=run_id,
            operation="library.scan",
            lane="write",
            status="running",
            transport=transport,
            arguments={},
            items=(),
            owner=None,
            owner_process_id=None,
        )
        runs.update(run_id, status="completed", result={}, finished_at=utc_now())
    return run_id


def _history(engine: Engine) -> dict[str, str]:
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD_REVISION
        rows = connection.execute(text("SELECT run_id, status FROM operation_runs"))
        return {row.run_id: row.status for row in rows}


def _server(stack: ExitStack, paths: AppPaths) -> tuple[Engine, WriterLease, WriterReadiness]:
    engine = create_database(paths.database_path)
    stack.callback(engine.dispose)
    lease = WriterLease(engine, kind=API_SERVER_KIND)
    readiness = WriterReadiness(
        recover=lambda: {},
        writes_in_flight=lambda: 0,
        report=lambda _message: None,
        exit_delay_seconds=0,
        upgrade_handoff=ServerUpgradeHandoff(paths.data_dir, paths.database_path, lease),
    )
    readiness.attach(lease)
    stack.callback(lease.stop)
    assert lease.start() and readiness.writes_accepted
    return engine, lease, readiness


def _desktop(stack: ExitStack, engine: Engine) -> DesktopWriter:
    lease = WriterLease(engine, kind=DESKTOP_WRITER_KIND, acquire_in_background=False)
    desktop = DesktopWriter(lease, recover=lambda: 0, start_thread=lambda work: work())
    stack.callback(desktop.stop)
    assert not desktop.start()
    assert desktop.state == "read_only"
    return desktop


def _drain(readiness: WriterReadiness) -> str:
    exiting = Event()
    readiness.exit_hook = exiting.set
    result = readiness.request_drain(exit_when_drained=True, wait_seconds=5)
    assert result["drain"]["drained"] and exiting.wait(5)
    with pytest.raises(WriterDrainingError):
        readiness.admit_operation("library.scan")
    with pytest.raises(ValueError, match="draining"):
        readiness.take_lease()
    return result["restart_reservation"]


def test_legacy_desktop_takes_writing_only_after_api_exit_on_the_shared_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _folders(tmp_path, monkeypatch)
    old = store.layout.legacy
    markers = UpgradeReservationStore(old.data_dir)
    assert update_bootstrap.prepare_launch(["automation", "api"]) == (True, None)
    assert AppPaths.from_platform() == old

    with ExitStack() as stack:
        server, lease, readiness = _server(stack, old)
        before = _record(server, "api")
        assert update_bootstrap.prepare_launch([]) == (True, None)
        window = create_database(old.database_path)
        stack.callback(window.dispose)
        desktop = _desktop(stack, window)
        assert desktop.holder_record is not None and desktop.holder_record.holder == lease.holder
        with pytest.raises(WriterLeaseUnavailableError):
            _record(window, "desktop")

        identifier = _drain(readiness)
        marker = UpgradeReservation(identifier, lease.holder, API_SERVER_KIND)
        assert markers.current() == marker
        # An exact drain response cannot displace the still-live writer.
        assert desktop.check_takeover(lease.holder, identifier) is not None
        assert lease.held and desktop.recovery_runs == 0
        lease.release()  # The server exits. Keep its SQL guard to challenge a stale write.
        assert desktop.check_change() == UPDATE_PENDING_MESSAGE
        assert desktop.check_takeover("another-server", identifier) == UPDATE_PENDING_MESSAGE
        assert desktop.check_takeover(lease.holder, uuid4().hex) == UPDATE_PENDING_MESSAGE
        assert markers.current() == marker
        assert desktop.check_takeover(lease.holder, identifier) is None
        assert desktop.state == "ready" and desktop.recovery_runs == 1
        assert not markers.pending()
        holder = live_holder_record(old.database_path)
        assert holder is not None and holder.holder == desktop.lease_holder_id
        assert not lease.acquire()
        with pytest.raises(WriterLeaseUnavailableError):
            _record(server, "api")
        # A fresh server has no drain state. The desktop's lease alone keeps it out.
        replacement = create_database(old.database_path)
        stack.callback(replacement.dispose)
        contender = WriterLease(replacement, kind=API_SERVER_KIND, acquire_in_background=False)
        stack.callback(contender.stop)
        assert not contender.start()
        with pytest.raises(WriterLeaseUnavailableError):
            _record(replacement, "api")
        after = _record(window, "desktop")
        expected = {before: "completed", after: "completed"}
        assert _history(window) == _history(server) == _history(replacement) == expected
    assert store.read() is None and not store.layout.beatneat.data_dir.exists()


def test_after_move_and_api_drain_no_takeover_can_reopen_the_old_database_for_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _folders(tmp_path, monkeypatch)
    old, new = store.layout.legacy, store.layout.beatneat
    old_markers = UpgradeReservationStore(old.data_dir)
    new_markers = UpgradeReservationStore(new.data_dir)
    window = create_database(old.database_path)
    try:
        seed = _record(window, "desktop")
    finally:
        window.dispose()
    original = old.database_path.read_bytes()

    # Exercise the proposed fence explicitly. Starting a server must never start a move.
    with monkeypatch.context() as server_launch:
        server_launch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", True)
        server_launch.setattr(platform_paths, "_ADMITTED_PATHS", None)
        assert data_cutover_launch.prepare_data_folder(desktop=False, admit_writes=True) == (
            True,
            None,
        )
        assert AppPaths.from_platform() == new
    receipt = store.read()
    assert receipt is not None and receipt.phase == CutoverPhase.WRITING
    fence = old_markers.current()
    assert fence is not None and fence == receipt.expected_reservation()
    assert fence.kind != API_SERVER_KIND
    assert not new_markers.pending()

    with ExitStack() as stack:
        server, lease, readiness = _server(stack, new)
        moved = _record(server, "api")
        identifier = _drain(readiness)
        lease.release()
        restart = UpgradeReservation(identifier, lease.holder, API_SERVER_KIND)
        assert new_markers.current() == restart
        assert old_markers.current() == fence

        # 0.8.65 has only the old path and does not run the new folder selector.
        from beatneat.application import folder_startup

        monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", old)
        monkeypatch.setattr(folder_startup, "prepare_folder", lambda options: (True, None))
        # A fresh old launch reaches its closable wait before any database work.
        waits: list[Path] = []
        monkeypatch.setattr(update_bootstrap, "wait_for_update", waits.append)
        assert AppPaths.from_platform() == old
        assert update_bootstrap.prepare_launch([]) == (False, None)
        assert waits == [old.data_dir]
        with pytest.raises(UpdatePendingError):
            update_bootstrap.prepare_launch(["automation", "api"])

        # Challenge the lease guard independently, even if an old window got past bootstrap.
        # Reconnect its original engine, without running migrations on the retained copy.
        stack.callback(window.dispose)
        desktop = _desktop(stack, window)
        assert desktop.check_change() == UPDATE_PENDING_MESSAGE
        assert desktop.check_takeover(lease.holder, identifier) == UPDATE_PENDING_MESSAGE
        # Even the exact old holder and id cannot turn a move marker into an API restart.
        assert desktop.check_takeover(fence.holder, fence.identifier) == UPDATE_PENDING_MESSAGE
        with pytest.raises(WriterLeaseUnavailableError):
            _record(window, "desktop")
        assert desktop.recovery_runs == 0 and desktop.state == "read_only"
        assert live_holder_record(old.database_path) is None
        assert _history(window) == {seed: "completed"}
        assert _history(server) == {seed: "completed", moved: "completed"}
        # An actual replacement consumes only the new folder's restart reservation.
        assert new_markers.current() == restart
        replacement, _, _ = _server(stack, new)
        assert not new_markers.pending() and old_markers.current() == fence
        assert desktop.check_takeover(lease.holder, identifier) == UPDATE_PENDING_MESSAGE
        assert _history(replacement) == _history(server)
    assert old.database_path.read_bytes() == original
    assert old_markers.current() == fence
    assert store.select() == new
