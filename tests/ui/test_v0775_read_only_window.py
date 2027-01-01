"""0.7.80: a desktop window that does not hold the database writer lease is read-only.

Another live process (an automation server, another desktop) holds the lease: the window opens,
browses and reads as usual, says "Read-only" (title and a top-bar chip), and every change is
refused before it writes anything; a change made after the holder stops takes the lease, and the
window recovers before it accepts changes. Everything here is synthetic: temporary databases, a
second engine standing in for the server's process, and a fake lease where transitions are driven
by the test.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
)
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from beatneat import APP_NAME
from beatneat.application.backup_retention import (
    BackupRetentionService,
    BackupTransactionState,
)
from beatneat.application.recovery_capacity import clear_recovery_usage_cache
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_dialog import WriteConfirmationDialog

SERVER = "background server (process 4242, another-computer:4242:remote00)"
_WAIT_MS = 10_000


@pytest.fixture(autouse=True)
def _fresh_recovery_cache() -> Iterator[None]:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


class _FakeLease:
    """A writer lease the test moves between held and not held."""

    def __init__(self, *, held: bool = False, other_holder: str | None = SERVER) -> None:
        self.held = held
        self.other_holder = None if held else other_holder
        self.on_acquired: Callable[[bool], None] | None = None
        self.admit: Callable[[], None] | None = None
        self.free = False
        self.acquire_calls = 0

    def start(self) -> bool:
        if self.held and self.on_acquired is not None:
            self.on_acquired(True)
        return self.held

    def acquire(self) -> bool:
        self.acquire_calls += 1
        if self.held or not self.free:
            return self.held
        self.held = True
        self.other_holder = None
        if self.on_acquired is not None:
            self.on_acquired(False)
        return True

    def stop(self) -> None:
        self.held = False

    @contextmanager
    def exempt(self) -> Iterator[None]:
        yield


class _Recovery:
    def __init__(self, *, released: int = 0, error: Exception | None = None) -> None:
        self.calls = 0
        self.released = released
        self.error = error

    def __call__(self) -> int:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.released


class _Threads:
    """``start_thread`` that keeps the target, so the test runs the "thread" when it wants."""

    def __init__(self) -> None:
        self.targets: list[Callable[[], None]] = []

    def __call__(self, target: Callable[[], None]) -> None:
        self.targets.append(target)


def _flush(qtbot: Any) -> None:
    QCoreApplication.processEvents()
    qtbot.wait(20)


def _window(
    qtbot: Any, tmp_path: Path, *, defer_startup_work: bool = False, **settings: Any
) -> tuple[MainWindow, Any]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(
        factory, user_settings=UserSettings(**settings), defer_startup_work=defer_startup_work
    )
    qtbot.addWidget(window)
    return window, factory


def _read_only(
    window: MainWindow, *, recovery: _Recovery | None = None
) -> tuple[DesktopWriter, _FakeLease, _Threads]:
    lease = _FakeLease()
    threads = _Threads()
    writer = DesktopWriter(lease, recover=recovery or _Recovery(), start_thread=threads)
    assert writer.start() is False
    window.attach_database_writer(writer)
    return writer, lease, threads


# --- a real lease held by another process ------------------------------------------------------


def test_a_read_only_window_opens_and_browses_without_attempting_a_write(
    qtbot: Any, tmp_path: Path
) -> None:
    database = tmp_path / "inventory.sqlite3"
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server = WriterLease(server_engine, kind="automation API server", heartbeat_seconds=3600)
    lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )
    attempted: list[str] = []

    def record(
        _connection: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        verb = statement.lstrip()[:8].upper()
        if verb.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE")) and (
            "writer_leases" not in statement
        ):
            attempted.append(statement.split("\n", 1)[0][:120])

    def no_recovery() -> int:
        raise AssertionError("a read-only desktop must not recover")

    try:
        assert server.start()
        writer = DesktopWriter(lease, recover=no_recovery)
        assert writer.start() is False
        event.listen(desktop_engine, "before_cursor_execute", record, insert=True)
        window = MainWindow(
            create_session_factory(desktop_engine),
            user_settings=UserSettings(),
            defer_startup_work=True,
        )
        qtbot.addWidget(window)
        window.attach_database_writer(writer)
        window.show()
        qtbot.waitUntil(
            lambda: (
                not window.review_queue_controller._review_queue_runner.busy
                and not window._undo_restore_runner.busy
            ),
            timeout=_WAIT_MS,
        )
        for row in range(window.navigation.count()):
            window.navigation.setCurrentRow(row)
            _flush(qtbot)
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        _flush(qtbot)

        assert attempted == []
        assert window.windowTitle() == f"{APP_NAME} — Read-only"
        chip = window.top_bar.writer_chip
        assert chip.isVisible() and chip.text() == "Read-only"
        # Read-only is a fact, not a warning: neutral, with a padlock (amber marks writes).
        assert chip.property("tone") == "neutral"
        assert chip.has_lock() and not chip.icon().isNull()
        # The lease identifies a local server, but it has not answered a status check.
        assert chip.toolTip() == (
            "This window is read-only while the background server writes. "
            "Check the server or keep reading here."
        )
        assert window.top_bar.check_server_action.isVisible()
        assert not window.top_bar.take_over_writing_action.isVisible()
        # The window's own engine refuses a write before it runs.
        with pytest.raises(WriterLeaseUnavailableError), window._session_factory() as session:
            UserSettingsRepository(session).save(UserSettings(scan_batch_size=111))
            session.commit()
    finally:
        event.remove(desktop_engine, "before_cursor_execute", record)
        lease.stop()
        server.stop()
        server_engine.dispose()
        desktop_engine.dispose()


# --- refused changes ----------------------------------------------------------------------------


def test_a_refused_settings_save_changes_nothing_and_says_why(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, factory = _window(qtbot, tmp_path)
    _read_only(window)

    # The fake lease leaves the engine unguarded; this is the refusal the guard raises.
    def refused_save(*_arguments: object, **_options: object) -> None:
        raise WriterLeaseUnavailableError("Another BeatNeat process holds the lease: " + SERVER)

    monkeypatch.setattr(UserSettingsRepository, "save", refused_save)
    window.findChild(QLineEdit, "githubCredentialRefEdit").setText("keyring:github/mp3-cleaner")
    window.save_settings()
    monkeypatch.undo()

    status = window.settings_save_status
    assert status.text().startswith("Not saved · read-only")
    assert SERVER in status.toolTip()
    assert window._user_settings.github_credential_ref is None  # nothing was applied
    with factory() as session:
        assert UserSettingsRepository(session).load().github_credential_ref is None


def _set_check(window: MainWindow, name: str, value: object) -> None:
    control = window.findChild(QCheckBox, name)
    control.setChecked(bool(value))
    assert control.isChecked() is value


def _set_spin(window: MainWindow, name: str, value: object) -> None:
    control = window.findChild(QSpinBox, name) or window.findChild(QDoubleSpinBox, name)
    control.setValue(value)
    assert control.value() == value


def _set_text(window: MainWindow, name: str, value: object) -> None:
    control = window.findChild(QLineEdit, name)
    control.setText(str(value))
    assert control.text() == value


def _set_choice(window: MainWindow, name: str, value: object) -> None:
    combo = window.findChild(QComboBox, name)
    index = combo.findData(value)
    assert index >= 0, (name, value)
    combo.setCurrentIndex(index)
    assert combo.currentData() == value


@pytest.mark.parametrize(
    ("setter", "object_name", "field", "value"),
    [
        # 0.7.78 part A: Settings > Integrations, the research lane and the runs' retention.
        (_set_check, "researchLaneConcurrentCheckBox", "research_lane_concurrent", False),
        (_set_spin, "operationRunRetentionDaysSpinBox", "operation_run_retention_days", 90),
        # 0.7.78 part B: Settings > Providers, the MusicBrainz mirror (machine-local).
        (_set_text, "musicbrainzMirrorUrlEdit", "musicbrainz_mirror_url", "http://localhost:5000"),
        # 0.7.79: Settings > Naming, the accuracy engine (part A) and its evidence (part B).
        (
            _set_choice,
            "albumChoiceEarliestReleaseComboBox",
            "album_choice_earliest_release",
            "research_order",
        ),
        (_set_choice, "discogsReleaseProofComboBox", "discogs_release_proof", "off"),
    ],
    ids=["research-lane", "run-retention", "mirror", "accuracy-engine", "discogs-proof"],
)
def test_the_settings_rows_of_0778_and_0779_are_refused_by_the_lease(
    qtbot: Any,
    tmp_path: Path,
    setter: Callable[[MainWindow, str, object], None],
    object_name: str,
    field: str,
    value: object,
) -> None:
    """0.7.80 on 0.7.79: the settings rows 0.7.78 and 0.7.79 added are saved by the one settings
    save, whose database write the real lease's guard refuses while a server holds the lease:
    nothing is saved or applied, and the status says why."""

    database = tmp_path / "inventory.sqlite3"
    server_engine = create_database(database)
    desktop_engine = create_database(database)
    server = WriterLease(server_engine, kind="automation API server", heartbeat_seconds=3600)
    lease = WriterLease(
        desktop_engine,
        kind=DESKTOP_WRITER_KIND,
        acquire_in_background=False,
        heartbeat_seconds=3600,
    )
    try:
        assert server.start()
        writer = DesktopWriter(lease, recover=_Recovery())
        assert writer.start() is False
        factory = create_session_factory(desktop_engine)
        window = MainWindow(factory, user_settings=UserSettings())
        qtbot.addWidget(window)
        window.attach_database_writer(writer)
        default = getattr(UserSettings(), field)
        assert default != value

        setter(window, object_name, value)
        window.save_settings()

        status = window.settings_save_status
        assert status.text().startswith("Not saved · read-only"), status.text()
        assert "background server" in status.toolTip()
        assert getattr(window._user_settings, field) == default  # nothing was applied
        with factory() as session:
            assert getattr(UserSettingsRepository(session).load(), field) == default
    finally:
        lease.stop()
        server.stop()
        server_engine.dispose()
        desktop_engine.dispose()


def test_a_refused_theme_switch_shows_the_saved_theme_again(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _factory = _window(qtbot, tmp_path, theme="midnight")
    _read_only(window)

    def refused_save(*_arguments: object, **_options: object) -> None:
        raise WriterLeaseUnavailableError("Another BeatNeat process holds the lease: " + SERVER)

    monkeypatch.setattr(UserSettingsRepository, "save", refused_save)
    switch = window.top_bar.theme_switch
    switch.setCurrentIndex(switch.findData("light"))

    assert switch.currentData() == "midnight"
    assert window._user_settings.theme == "midnight"
    # 0.8.15: the refusal is a banner, not a box; 0.8.x (unreleased; part Y): folded into
    # the read-only banner (one banner, not two).
    assert window.banners.banner("write-refused") is None
    banner = window.banners.banner("writer")
    assert banner is not None and banner.objectName() == "readOnlyStartupNotice"
    assert SERVER in banner.text()


def test_a_theme_that_could_not_be_saved_is_not_shown(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.12: also when another program keeps the library locked, not only without the lease."""
    window, _factory = _window(qtbot, tmp_path, theme="midnight")

    def busy(*_arguments: object, **_options: object) -> None:
        raise OperationalError("UPDATE", {}, Exception("database is locked"))

    monkeypatch.setattr(UserSettingsRepository, "save", busy)
    switch = window.top_bar.theme_switch
    with qtbot.captureExceptions() as raised:
        switch.setCurrentIndex(switch.findData("light"))

    assert [kind for kind, _error, _trace in raised] == [OperationalError]  # reported as before
    assert switch.currentData() == window._user_settings.theme == "midnight"


@pytest.mark.parametrize("in_background", [False, True], ids=["synchronous", "application"])
def test_changes_that_write_files_first_are_refused_before_they_start(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_background: bool
) -> None:
    """Truncated-frame repair, backup pruning and Clear All change files before any record.

    0.7.80: in the application (``defer_startup_work``) Safety's dry runs are read on a
    background task and a confirmed prune runs there too; the refusal still comes after the
    confirmation, on the GUI thread, before that task could start.
    """

    # One old aborted Apply (pruning removes it) and one old committed Apply (Clear All does).
    aborted, committed = "9" * 32, "8" * 32
    backups = tmp_path / "backups"
    for operation_id in (aborted, committed):
        (backups / operation_id).mkdir(parents=True)
        (backups / operation_id / "song.mp3").write_bytes(b"before")
    old = datetime.now(UTC) - timedelta(days=90)
    monkeypatch.setattr(
        BackupRetentionService,
        "_load_states",
        lambda _self: (
            BackupTransactionState(
                operation_id=aborted,
                parent_operation_id=None,
                transaction_kind="file_apply",
                event_type="ABORTED",
                occurred_at=old,
            ),
            BackupTransactionState(
                operation_id=committed,
                parent_operation_id=None,
                transaction_kind="file_apply",
                event_type="COMMITTED",
                occurred_at=old,
                backup_operation_directory=backups / committed,
            ),
        ),
    )
    confirmations: list[object] = []
    monkeypatch.setattr(
        WriteConfirmationDialog,
        "confirm",
        staticmethod(lambda _parent, spec: confirmations.append(spec) or True),
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        BackupRetentionService,
        "execute",
        lambda *_args, **_kwargs: pytest.fail("pruning ran while read-only"),
    )
    monkeypatch.setattr(
        BackupRetentionService,
        "execute_clear",
        lambda *_args, **_kwargs: pytest.fail("Clear All ran while read-only"),
    )
    window, _factory = _window(
        qtbot,
        tmp_path,
        defer_startup_work=in_background,
        backup_directory=str(backups),
        backup_retention_days=30,
    )
    monkeypatch.setattr(
        window,
        "_create_ui_automation_service",
        lambda: pytest.fail("the repair was previewed while read-only"),
    )
    _writer, lease, _threads = _read_only(window)

    window.audio_tools_controller.repair_selected_truncated_frames()
    assert (
        window.library_page.audio_integrity_status.text().count(
            "This window is read-only while another BeatNeat process writes."
        )
        == 1
    )
    status = window.findChild(QLabel, "backupRetentionStatus")
    plans = window.backup_controls._backup_plan_runner
    window.findChild(QPushButton, "reviewBackupRetentionButton").click()
    qtbot.waitUntil(lambda: len(confirmations) == 1 and not plans.busy, timeout=_WAIT_MS)
    assert (
        status.text().count("This window is read-only while another BeatNeat process writes.") == 1
    )
    destination = window.findChild(QComboBox, "backupClearDestinationComboBox")
    destination.setCurrentIndex(destination.findData("permanent"))
    window.findChild(QPushButton, "clearAllBackupsButton").click()
    qtbot.waitUntil(lambda: len(confirmations) == 2 and not plans.busy, timeout=_WAIT_MS)
    assert (
        status.text().count("This window is read-only while another BeatNeat process writes.") == 1
    )
    _flush(qtbot)

    assert len(confirmations) == 2  # both were confirmed, and refused after the confirmation
    for operation_id in (aborted, committed):
        assert (backups / operation_id / "song.mp3").read_bytes() == b"before"
    assert window._maintenance_thread is None
    assert lease.acquire_calls == 3  # each check tried to take the lease, as a write does


def test_a_refusal_reported_from_other_threads_shows_one_banner(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    _read_only(window)

    for text in ("first refusal", "second refusal"):
        thread = threading.Thread(target=window.report_database_write_refused, args=(text,))
        thread.start()
        thread.join()
    qtbot.waitUntil(
        lambda: "second refusal" in (getattr(window.banners.banner("writer"), "text", str)()),
        timeout=_WAIT_MS,
    )
    _flush(qtbot)

    # 0.8.15: one banner, updated by each refusal; no box opens. 0.8.x (unreleased; part Y):
    # the refusal is the read-only banner's first paragraph, not a second banner.
    banners = [
        banner
        for banner in window.banners.area.banners()
        if banner.objectName() in {"databaseWriteRefusedBanner", "readOnlyStartupNotice"}
    ]
    assert [banner.objectName() for banner in banners] == ["readOnlyStartupNotice"]
    assert banners[0].text().startswith("second refusal")
    assert "first refusal" not in banners[0].text()
    assert window.findChildren(QMessageBox) == []
    assert window.status_label.text().startswith("Change refused · read-only")


# --- taking the lease later ---------------------------------------------------------------------


@pytest.mark.parametrize("released", [0, 2], ids=["nothing-released", "work-released"])
def test_a_change_that_takes_the_lease_later_recovers_before_writes_are_accepted(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, released: int
) -> None:
    window, _factory = _window(qtbot, tmp_path)
    inspected: list[bool] = []
    resumed: list[int] = []
    monkeypatch.setattr(
        window, "inspect_transaction_recovery_in_background", lambda: inspected.append(True)
    )
    monkeypatch.setattr(window, "resume_recovered_jobs", resumed.append)
    recovery = _Recovery(released=released)
    writer, lease, threads = _read_only(window, recovery=recovery)
    assert window.windowTitle() == f"{APP_NAME} — Read-only"

    # Activity's rows as they are drawn: what the Undo of a tool's write says at that moment.
    row = SimpleNamespace(
        source="artist_names",
        undo_operation="library.artist_names.unify.undo",
        batch_undo_operation_id=None,
    )
    drawn: list[str | None] = []
    monkeypatch.setattr(
        window.activity_controller.workspace,
        "set_undo_state",
        lambda state: drawn.append(state.entry_blocker(row)),
    )

    # The holder stopped; a change's write retries the lease (the guard) and takes it.
    lease.free = True
    assert lease.acquire()
    assert lease.admit is not None
    with pytest.raises(WriterLeaseUnavailableError, match="startup recovery"):
        lease.admit()  # that change is refused: recovery runs first
    _flush(qtbot)
    window.activity_controller.update_undo_state()
    assert drawn[-1] is not None and "startup recovery is running" in drawn[-1]
    assert window.top_bar.writer_chip.text() == "Recovering"
    assert "Checking interrupted work" in window.status_label.text()
    assert recovery.calls == 0 and len(threads.targets) == 1

    threads.targets[0]()  # the recovery thread runs and ends
    _flush(qtbot)

    assert recovery.calls == 1 and writer.state == "ready"
    assert drawn[-1] is None, "the rows' Undo works again by itself"
    lease.admit()  # accepted now
    assert not window.top_bar.writer_chip.isVisible()
    assert window.windowTitle() == APP_NAME
    assert window.status_label.text() == "This window can make changes."
    assert inspected == ([] if released else [True])
    assert resumed == ([released] if released else [])


def test_a_later_recovery_that_fails_says_so_and_stays_read_only(
    qtbot: Any, tmp_path: Path
) -> None:
    window, _factory = _window(qtbot, tmp_path)
    window.set_safe_mode(True)
    writer, lease, threads = _read_only(window, recovery=_Recovery(error=OSError("synthetic")))
    assert window.windowTitle() == f"{APP_NAME} — Safe Mode — Read-only"
    lease.free = True
    lease.acquire()
    threads.targets[0]()
    _flush(qtbot)

    assert writer.state == "recovery_failed"
    chip = window.top_bar.writer_chip
    assert chip.text() == "Read-only · recovery failed" and chip.property("tone") == "danger"
    assert window.windowTitle() == f"{APP_NAME} — Safe Mode — Read-only"
    # 0.8.15: the read-only banner says so, as a danger banner (no box).
    banner = window.banners.banner("writer")
    assert banner is not None and banner.tone == "danger"
    assert banner.title() == "Read-only: startup recovery failed"
    assert "(OSError)" in banner.text()
    assert lease.admit is not None
    with pytest.raises(WriterLeaseUnavailableError, match="Close BeatNeat"):
        lease.admit()


@pytest.mark.parametrize("jobs", [0, 3])
def test_home_follows_delayed_start_and_delivers_warning_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, jobs: int
) -> None:
    window, _factory = _window(qtbot, tmp_path)
    threads = _Threads()
    notices: list[str] = []
    resumed: list[int] = []
    inspected: list[bool] = []
    monkeypatch.setattr(
        window, "inspect_transaction_recovery_in_background", lambda: inspected.append(True)
    )
    monkeypatch.setattr(window, "resume_recovered_jobs", resumed.append)
    monkeypatch.setattr(
        window, "show_startup_health_notice", lambda _title, text: notices.append(text)
    )

    def recover() -> int:
        writer.warn_unclosed(("First.mp3",))
        writer.warn_folders(("Album/.convert-1",))
        return jobs

    writer = DesktopWriter(
        _FakeLease(held=True), recover=recover, start_thread=threads, defer_start=True
    )
    assert writer.start()
    window.attach_database_writer(writer)
    writer.start_pending_recovery()
    writer.report_recovery("Checking interrupted cover writes.")
    _flush(qtbot)
    line = window.home_workspace.recovery_line
    assert not line.isHidden() and "cover writes" in line.text()
    assert not resumed and not notices
    threads.targets[0]()
    _flush(qtbot)
    assert line.isHidden() and resumed == ([jobs] if jobs else [])
    assert len(notices) == 1 and "First.mp3" in notices[0]
    folders = window.banners.banner("hiddenFolders")  # it has a button, the way to Activity
    assert folders is not None and ".convert-1" in folders.text()
    folders.dismiss()
    window._database_writer_changed.emit()
    _flush(qtbot)
    assert line.isHidden() and len(notices) == 1
    assert window.banners.banner("hiddenFolders") is None
    assert resumed == ([jobs] if jobs else [])
    assert inspected == ([] if jobs else [True])


def test_a_window_holding_the_lease_shows_no_chip(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    lease = _FakeLease(held=True)
    recovery = _Recovery()
    writer = DesktopWriter(lease, recover=recovery)
    assert writer.start() is True and recovery.calls == 1

    window.attach_database_writer(writer)

    assert not window.top_bar.writer_chip.isVisible()
    assert window.windowTitle() == APP_NAME
    assert window.database_writer_state == "ready"


@pytest.mark.parametrize("result", ["ready", "failed", "closed"])
def test_first_run_guide_waits_for_the_initial_writer_once(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    window, _factory = _window(qtbot, tmp_path)
    threads = _Threads()
    error = RuntimeError("recovery failed") if result == "failed" else None
    writer = DesktopWriter(
        _FakeLease(held=True),
        recover=_Recovery(error=error),
        start_thread=threads,
        defer_start=True,
    )
    assert writer.start()
    window.attach_database_writer(writer)
    opened: list[str] = []
    monkeypatch.setattr(window, "inspect_transaction_recovery_in_background", lambda: None)
    monkeypatch.setattr(
        window.guidance, "show_first_run", lambda: opened.append(window.database_writer_state)
    )
    window.start_guidance(first_install=True)
    writer.start_pending_recovery()
    _flush(qtbot)
    assert not opened
    if result == "closed":
        monkeypatch.setattr(window, "_components_shut_down", True, raising=False)
    threads.targets[0]()
    _flush(qtbot)
    window._database_writer_changed.emit()
    _flush(qtbot)
    assert opened == (["ready"] if result == "ready" else [])
