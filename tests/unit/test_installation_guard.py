from __future__ import annotations

import base64
import hashlib
import importlib.util
import os
import py_compile
import sys
from importlib.metadata import Distribution, PackageNotFoundError
from pathlib import Path
from threading import Event
from types import ModuleType, SimpleNamespace

import pytest

from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.automation.activity import ActivityRegistry
from beatneat.installation_guard import (
    InstallationChangedError,
    InstallationGuard,
    installed_code_protected,
    monitor_installation,
    write_installation_stamp,
)


def _module_from_file(path: Path, name: str = "synthetic_revision") -> ModuleType:
    # Alembic loads revisions this way, outside the regular package-name finder.
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _source(tmp_path: Path) -> Path:
    root = tmp_path / "synthetic_package"
    root.mkdir()
    (root / "__init__.py").write_text('__version__ = "1.0"\n', encoding="utf-8")
    (root / "task.py").write_text("VALUE = 'old'\n", encoding="utf-8")
    return root


def test_lazy_python_metadata_change_refuses_new_imports_but_loaded_code_survives(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    source = root / "task.py"
    original_get_code = importlib.machinery.SourceFileLoader.get_code
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    with installed_code_protected(guard):
        already_loaded = _module_from_file(source)
        source.write_text("VALUE = 'new bytes'\n", encoding="utf-8")
        with pytest.raises(InstallationChangedError, match="Restart BeatNeat"):
            _module_from_file(source)
        source.write_text("VALUE = 'old'\n", encoding="utf-8")
        with pytest.raises(InstallationChangedError):
            _module_from_file(source)
        assert already_loaded.VALUE == "old"
    assert importlib.machinery.SourceFileLoader.get_code is original_get_code


def test_warm_import_keeps_standard_python_bytecode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _source(tmp_path)
    source = root / "task.py"
    py_compile.compile(str(source), doraise=True)
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    monkeypatch.setattr(
        importlib.machinery.SourceFileLoader,
        "source_to_code",
        lambda *_args: pytest.fail("the warm import recompiled source"),
    )
    with installed_code_protected(guard):
        assert _module_from_file(source).VALUE == "old"


def test_same_version_stamp_replacement_trips_lazy_import_with_throttled_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat import installation_guard

    root = _source(tmp_path)
    write_installation_stamp(root, version="1.0", commit="e" * 40)
    now = [100.0]
    monkeypatch.setattr(installation_guard, "time", SimpleNamespace(monotonic=lambda: now[0]))
    guard = InstallationGuard.capture(root, version="1.0")
    path = root / "task.py"
    with installed_code_protected(guard):
        assert _module_from_file(path).VALUE == "old"
        write_installation_stamp(root, version="1.0", commit="e" * 40)
        now[0] += 0.5
        assert _module_from_file(path).VALUE == "old"
        assert not guard.changed
        now[0] += 0.5
        with pytest.raises(InstallationChangedError, match="Restart BeatNeat"):
            _module_from_file(path)
        assert guard.changed


def test_a_source_change_during_the_stock_loader_cannot_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _source(tmp_path)
    path = root / "task.py"
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    prior_loader = importlib.machinery.SourceFileLoader.get_code

    def race(loader: importlib.machinery.SourceFileLoader, name: str) -> object:
        code = prior_loader(loader, name)
        if Path(loader.path) == path:
            path.write_text("VALUE = 'new source'\n", encoding="utf-8")
        return code

    monkeypatch.setattr(importlib.machinery.SourceFileLoader, "get_code", race)
    with installed_code_protected(guard), pytest.raises(InstallationChangedError):
        _module_from_file(path)


def test_check_stops_new_work_when_a_lazy_module_is_added(tmp_path: Path) -> None:
    root = _source(tmp_path)
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    (root / "new.py").write_text("VALUE = 'new'\n", encoding="utf-8")
    with pytest.raises(InstallationChangedError):
        guard.check()


def test_bootstrap_rejects_a_tree_from_a_different_version(tmp_path: Path) -> None:
    with pytest.raises(InstallationChangedError):
        InstallationGuard.capture(_source(tmp_path), version="2.0")


def test_launch_snapshot_reads_the_stamp_without_walking_the_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat import installation_guard

    root = _source(tmp_path)
    write_installation_stamp(root, version="1.0")
    monkeypatch.setattr(
        installation_guard, "_source_stamps", lambda _: pytest.fail("startup walked the source")
    )
    InstallationGuard.capture(root, version="1.0")


def test_guided_install_uses_its_exact_stamped_version_without_distribution_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat import installation_guard

    root = _source(tmp_path)
    write_installation_stamp(root, version="1.0")

    def missing_dist(_name: str) -> None:
        raise PackageNotFoundError

    monkeypatch.setattr(installation_guard, "distribution", missing_dist)
    InstallationGuard.capture(root, version="1.0").check_published(version="1.0")

    # A coherent metadata stamp alone is not enough to clear a reservation.
    path = root / "task.py"
    original = path.stat()
    path.write_text("VALUE = 'new'\n", encoding="utf-8")
    os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    with pytest.raises(InstallationChangedError):
        guard.check_published(version="1.0")


def test_frozen_process_detects_executable_replacement(tmp_path: Path) -> None:
    executable = tmp_path / "synthetic-app.exe"
    executable.write_bytes(b"original")
    guard = InstallationGuard.capture(None, version="1.0", executable=executable)
    replacement = executable.with_suffix(".new")
    replacement.write_bytes(b"replacement")
    replacement.replace(executable)
    with pytest.raises(InstallationChangedError):
        guard.check()


def test_unrelated_python_uses_the_ordinary_loader(tmp_path: Path) -> None:
    root = _source(tmp_path)
    neighboring = tmp_path / "independent_tool.py"
    neighboring.write_text("VALUE = 'external'\n", encoding="utf-8")
    with installed_code_protected(InstallationGuard.capture(root, version="1.0")):
        assert _module_from_file(neighboring).VALUE == "external"
    assert "synthetic_revision" not in sys.modules


def test_removed_source_cannot_fall_back_to_sourceless_bytecode(tmp_path: Path) -> None:
    root = _source(tmp_path)
    source = root / "task.py"
    bytecode = source.with_suffix(".pyc")
    guard = InstallationGuard.capture(root, version="1.0")
    py_compile.compile(str(source), cfile=str(bytecode), doraise=True)
    source.unlink()
    with installed_code_protected(guard), pytest.raises(InstallationChangedError):
        _module_from_file(bytecode)


def test_protected_name_cannot_be_loaded_from_a_different_tree(tmp_path: Path) -> None:
    root = _source(tmp_path)
    another = tmp_path / "task.py"
    another.write_text("VALUE = 'external'\n", encoding="utf-8")
    guard = InstallationGuard.capture(root, version="1.0")
    with installed_code_protected(guard), pytest.raises(InstallationChangedError):
        _module_from_file(another, f"{root.name}.task")


def test_parent_path_segments_do_not_allow_package_source_outside_its_root(tmp_path: Path) -> None:
    root = _source(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("VALUE = 'external'\n", encoding="utf-8")
    guard = InstallationGuard.capture(root, version="1.0")
    with installed_code_protected(guard), pytest.raises(InstallationChangedError):
        _module_from_file(root / ".." / outside.name, f"{root.name}.task")


def test_protected_namespace_cannot_extend_outside_the_captured_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _source(tmp_path)
    other_root = tmp_path / "other"
    (other_root / "features").mkdir(parents=True)
    package = ModuleType(root.name)
    package.__path__ = [str(root), str(other_root)]
    monkeypatch.setitem(sys.modules, root.name, package)
    guard = InstallationGuard.capture(root, version="1.0")
    name = f"{root.name}.features"
    try:
        with installed_code_protected(guard), pytest.raises(InstallationChangedError):
            importlib.import_module(name)
    finally:
        sys.modules.pop(name, None)


def test_new_activity_is_refused_after_detection_and_existing_work_can_finish(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    activity = ActivityRegistry()
    with installed_code_protected(guard):
        existing = activity.begin("library.scan", transport="http")
        (root / "task.py").write_text("VALUE = 'changed'\n", encoding="utf-8")
        with pytest.raises(InstallationChangedError):
            guard.check()
        with pytest.raises(InstallationChangedError):
            activity.begin("library.status", transport="mcp")
        activity.end(existing)


def test_periodic_monitor_detects_a_new_installation_without_an_import(tmp_path: Path) -> None:
    root = _source(tmp_path)
    write_installation_stamp(root, version="1.0")
    guard = InstallationGuard.capture(root, version="1.0")
    detected = Event()
    with installed_code_protected(guard), monitor_installation(scan=True, on_change=detected.set):
        (root / "task.py").write_text("VALUE = 'different source'\n", encoding="utf-8")
        write_installation_stamp(root, version="1.0")
        assert detected.wait(5)
    assert guard.changed


def test_stamped_watcher_detects_loaded_source_changes_without_a_republication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat import installation_guard

    root = _source(tmp_path)
    write_installation_stamp(root, version="1.0")
    guard = InstallationGuard.capture(root, version="1.0")
    cached = Event()
    detected = Event()
    original_check = guard.check

    def observe(**options: bool) -> None:
        original_check(**options)
        cached.set()

    monkeypatch.setattr(guard, "check", observe)
    monkeypatch.setattr(installation_guard, "_SOURCE_CHECK_SECONDS", 0.01, raising=False)
    path = root / "task.py"
    activity = ActivityRegistry()
    with installed_code_protected(guard), monitor_installation(scan=True, on_change=detected.set):
        assert cached.wait(3)
        old = _module_from_file(path)
        admitted = activity.begin("library.scan", transport="http")
        path.write_text("VALUE = 'edited source'\n", encoding="utf-8")
        assert detected.wait(3)
        with pytest.raises(InstallationChangedError):
            activity.begin("library.status", transport="mcp")
        assert old.VALUE == "old"
        activity.end(admitted)
    assert guard.changed


@pytest.mark.allow_loopback
def test_changed_installation_refusal_agrees_on_http_mcp_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat import __main__ as launcher
    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server
    from beatneat.automation.service import AutomationService
    from beatneat.config import AppPaths

    root = _source(tmp_path)
    write_installation_stamp(root, version="1.0")
    guard = InstallationGuard.capture(root, version="1.0")
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    token = "synthetic-installation-guard"
    http = create_api_app(service, api_token=token)
    mcp = create_mcp_server(service)

    async def check_tool() -> None:
        async with Client(mcp) as client:
            result = await client.call_tool("system_status", {})
            assert result.is_error
            assert any(
                "installation_changed" in getattr(item, "text", "") for item in result.content
            )

    try:
        write_installation_stamp(root, version="1.0")
        with pytest.raises(InstallationChangedError):
            guard.check_entrypoint(force=True)
        with installed_code_protected(guard), TestClient(http) as client:
            response = client.get("/v1/status/busy", headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == 503
            assert response.json()["detail"]["error"] == "installation_changed"
        with installed_code_protected(guard):
            asyncio.run(check_tool())
        monkeypatch.setattr(InstallationGuard, "capture", classmethod(lambda *_a, **_k: guard))
        assert launcher.main(["--version"]) == 1
        assert "Restart BeatNeat" in capsys.readouterr().err
    finally:
        service.close()


def test_published_wheel_rejects_a_stable_partial_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _source(tmp_path)
    info = tmp_path / "beatneat-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: mp3-cleaner\nVersion: 1.0\n", encoding="utf-8")
    records = []
    for path in sorted(root.glob("*.py")):
        data = path.read_bytes()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        records.append(f"{root.name}/{path.name},sha256={digest},{len(data)}")
    (info / "RECORD").write_text("\n".join(records), encoding="utf-8")
    monkeypatch.setattr("beatneat.installation_guard.distribution", lambda _: Distribution.at(info))
    InstallationGuard.capture(root, version="1.0").check_published(version="1.0")

    # The updater can pause with both the files and the version stable but
    # some files already from the next generation.
    (root / "task.py").write_text("VALUE = 'new'\n", encoding="utf-8")
    partial = InstallationGuard.capture(root, version="1.0")
    partial.check()
    with pytest.raises(InstallationChangedError):
        partial.check_published(version="1.0")


def test_paused_update_keeps_the_bootstrap_out_of_application_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import update_bootstrap

    marker = UpgradeReservationStore(tmp_path)
    marker.publish("old-server", kind="automation API server")
    root = _source(tmp_path)
    guard = InstallationGuard.capture(root, version="1.0")
    waiting: list[Path] = []
    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)

    def wait(data_dir: Path) -> None:
        waiting.append(data_dir)
        assert marker.pending()
        return None

    monkeypatch.setattr(update_bootstrap, "wait_for_update", wait)
    with installed_code_protected(guard):
        proceed, application = update_bootstrap.prepare_launch([])
    assert waiting == [tmp_path]
    assert proceed is False and application is None


def test_actual_early_desktop_wait_displays_elapsed_time_and_can_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: object
) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog

    from beatneat.application import update_bootstrap

    marker = UpgradeReservationStore(tmp_path)
    marker.publish("old-server", kind="automation API server")
    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)
    seen: list[str] = []
    now = [100.0]
    monkeypatch.setattr(
        update_bootstrap, "time", SimpleNamespace(monotonic=lambda: now[0]), raising=False
    )

    def advance() -> None:
        # The elapsed-time clock starts when the dialog opens. An already queued Qt
        # callback can run earlier while the widget is being created.
        active = QApplication.activeModalWidget()
        if not isinstance(active, QProgressDialog):
            QTimer.singleShot(10, advance)
            return
        now[0] = 107.0
        QTimer.singleShot(300, read_and_close)

    def read_and_close() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QProgressDialog):
            seen.append(dialog.labelText())
        if dialog is not None:
            dialog.close()

    QTimer.singleShot(0, advance)
    assert update_bootstrap.prepare_launch([]) == (False, None)
    assert len(seen) == 1
    assert "Waiting for the update to finish" in seen[0]
    assert "7 s elapsed" in seen[0]
    assert marker.pending()


def test_early_desktop_wait_does_not_accept_a_new_reservation_during_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: object
) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QProgressDialog

    from beatneat.application import update_bootstrap

    marker = UpgradeReservationStore(tmp_path)
    first = marker.publish("first-server", kind="automation API server")
    assert marker.clear(first)

    def rotate() -> None:
        marker.publish("next-server", kind="automation API server")

    def close() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QProgressDialog):
            dialog.close()

    monkeypatch.setattr(update_bootstrap, "check_published_installation", rotate)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(close)
    timer.start(350)
    try:
        assert update_bootstrap.wait_for_update(tmp_path) is None
    finally:
        timer.stop()
    reservation = marker.current()
    assert reservation is not None and reservation.holder == "next-server"


def test_replacement_verifies_code_and_exact_reservation_before_opening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import update_bootstrap
    from beatneat.application.upgrade_reservation import UpdatePendingError

    store = UpgradeReservationStore(tmp_path)
    original = store.publish("old-server", kind="automation API server")
    checked = []
    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        update_bootstrap, "check_published_installation", lambda: checked.append(True)
    )
    with pytest.raises(UpdatePendingError):
        update_bootstrap.prepare_launch(["automation", "mcp"])
    assert checked == []
    assert update_bootstrap.prepare_launch(["automation", "api"]) == (True, None)
    assert checked == [True]

    def changed_during_check() -> None:
        assert store.clear(original)
        store.publish("a-later-server", kind="automation API server")

    monkeypatch.setattr(update_bootstrap, "check_published_installation", changed_during_check)
    with pytest.raises(UpdatePendingError):
        update_bootstrap.prepare_launch(["automation", "api"])


def test_published_editable_uses_the_entire_git_package_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = tmp_path / "beatneat-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: mp3-cleaner\nVersion: 1.0\n", encoding="utf-8")
    monkeypatch.setattr("beatneat.installation_guard.distribution", lambda _: Distribution.at(info))
    root = _source(tmp_path)
    blobs = {}
    for path in root.glob("*.py"):
        data = path.read_bytes().replace(b"\r\n", b"\n")
        blobs[path] = (
            hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False)
            .hexdigest()
            .encode()
        )
    monkeypatch.setattr("beatneat.installation_guard._git_blobs", lambda _: blobs)
    InstallationGuard.capture(root, version="1.0").check_published(version="1.0")
    (root / "unexpected.py").write_text("VALUE = 'new'\n", encoding="utf-8")
    with pytest.raises(InstallationChangedError):
        InstallationGuard.capture(root, version="1.0").check_published(version="1.0")


def test_invalidated_desktop_refuses_a_new_change_but_retains_its_in_flight_lease(
    tmp_path: Path,
) -> None:
    from beatneat.db.engine import create_database
    from beatneat.db.writer_lease import WriterLease
    from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter

    root = _source(tmp_path)
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    engine = create_database(tmp_path / "inventory.sqlite3")
    lease = WriterLease(engine, kind=DESKTOP_WRITER_KIND)
    recovered = []
    writer = DesktopWriter(lease, recover=lambda: recovered.append(True) or 0)
    try:
        with installed_code_protected(guard):
            assert writer.start()
            assert recovered == [True]
            (root / "task.py").write_text("VALUE = 'updated'\n", encoding="utf-8")
            with pytest.raises(InstallationChangedError):
                guard.check()
            assert writer.state == "read_only"
            assert "Restart BeatNeat" in (writer.check_change() or "")
            assert lease.held
            # Already-admitted work can still finish its existing journal phases.
            writer.admit()
    finally:
        writer.stop()
        engine.dispose()


def test_queued_desktop_write_and_next_batch_unit_are_refused_after_invalidation(
    tmp_path: Path,
) -> None:
    from beatneat.ui.background_workers import FileMutationWorker, ScanCancellationToken

    root = _source(tmp_path)
    guard = InstallationGuard.capture(root, version="1.0")
    guard.check()
    performed = []
    errors = []
    worker = FileMutationWorker(lambda: performed.append(True))
    worker.failed.connect(errors.append)
    cancellation = ScanCancellationToken()
    with installed_code_protected(guard):
        assert not cancellation.is_cancelled()
        (root / "task.py").write_text("VALUE = 'updated'\n", encoding="utf-8")
        with pytest.raises(InstallationChangedError):
            guard.check()
        worker.run()
        assert cancellation.is_cancelled()
    assert performed == []
    assert len(errors) == 1 and "Restart BeatNeat" in errors[0]


def test_worker_uses_its_parents_source_identity_before_lazy_work(tmp_path: Path) -> None:
    from beatneat.installation_guard import worker_installation

    root = _source(tmp_path)
    parent = InstallationGuard.capture(root, version="1.0")
    parent.check()
    with installed_code_protected(parent):
        snapshot = worker_installation()
    assert snapshot is not None

    # A new child can see a stable but different lazy module than its parent.
    path = root / "task.py"
    path.write_text("VALUE = 'next version'\n", encoding="utf-8")
    child = InstallationGuard.from_parent(snapshot)
    with installed_code_protected(child), pytest.raises(InstallationChangedError):
        _module_from_file(path)


def test_spawned_worker_inherits_the_same_package_snapshot() -> None:
    from beatneat import __version__, installation_guard
    from beatneat.application.parallel_work import WorkerPool

    root = Path(installation_guard.__file__).parent
    guard = InstallationGuard.capture(root, version=__version__)
    pool = WorkerPool()
    try:
        with installed_code_protected(guard):
            snapshot = installation_guard.worker_installation()
            worker = pool.acquire(1)
            assert worker is not None
            inherited = worker.submit(installation_guard.worker_installation).result(timeout=12)
            assert snapshot is not None and inherited == snapshot
    finally:
        pool.shutdown()


@pytest.mark.parametrize("arguments", [[], ["--safe-mode"], ["doctor"], ["launch-uat"], ["--help"]])
def test_only_an_ordinary_desktop_launch_prewarm_uses_the_platform_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, arguments: list[str]
) -> None:
    from beatneat.application import update_bootstrap

    started: list[tuple[object, ...]] = []

    def capture_thread(*, target: object, args: tuple[object, ...], **_options: object) -> object:
        return SimpleNamespace(start=lambda: started.append(args))

    monkeypatch.setattr(update_bootstrap, "platform_data_dir", lambda: tmp_path)
    monkeypatch.setattr(update_bootstrap, "Thread", capture_thread)

    update_bootstrap.start_desktop_sqlite_prewarm(arguments)
    assert started == ([(tmp_path,)] if arguments in ([], ["--safe-mode"]) else [])


def test_prewarm_rechecks_a_reservation_that_appeared_after_admission(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.application import update_bootstrap
    from beatneat.db import sqlite_library

    UpgradeReservationStore(tmp_path).publish("synthetic holder", kind="api")
    monkeypatch.setattr(
        sqlite_library,
        "prewarm_unstaged",
        lambda _folder: pytest.fail("started while reserved"),
        raising=False,
    )

    update_bootstrap._prewarm_desktop_sqlite(tmp_path)


def test_sqlite_prewarm_joins_before_leaving_installation_protection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat import __main__ as launcher
    from beatneat import cli
    from beatneat.application import update_bootstrap
    from beatneat.installation_guard import current_installation

    guard = InstallationGuard.capture(None, version="1.0")
    monkeypatch.setattr(InstallationGuard, "capture", lambda *_args, **_kwargs: guard)
    monkeypatch.setattr(update_bootstrap, "prepare_launch", lambda _args: (True, None))
    joined: list[InstallationGuard | None] = []
    monkeypatch.setattr(
        update_bootstrap,
        "start_desktop_sqlite_prewarm",
        lambda _args: SimpleNamespace(join=lambda: joined.append(current_installation())),
    )

    def failed_cli(_arguments: object) -> int:
        raise RuntimeError("synthetic early exit")

    monkeypatch.setattr(cli, "main", failed_cli)
    with pytest.raises(RuntimeError, match="synthetic early exit"):
        launcher.main([])

    assert joined == [guard]
    assert current_installation() is None
