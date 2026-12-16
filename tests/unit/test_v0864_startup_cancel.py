"""0.8.64: every start-up task is a step, Cancel stops the start at a safe point, and nothing the
start opened (the writer lease, the database) stays behind."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import sessionmaker

from beatneat.application import transaction_recovery
from beatneat.application.startup_progress import (
    CANCELLED_DETAIL,
    UNINTERRUPTIBLE_STEPS,
    StartupCancelled,
    StartupEvent,
    StartupStep,
    observe_startup,
    startup_checkpoint,
    startup_step,
)
from beatneat.application.startup_timings import (
    StartupTimings,
    load_screen_hint,
    save_screen_hint,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.ui import app as app_module
from beatneat.ui.startup_screen import startup_view_from


def test_the_checklist_lists_every_start_up_task_in_the_order_they_run() -> None:
    assert [step.name for step in StartupStep] == [
        "INSTALLATION",
        "PROGRAM",
        "UPDATE",
        "FOLDERS",
        "RESTORE",
        "COMPACTION",
        "DATABASE",
        "MIGRATIONS",
        "INTEGRITY",
        "SETTINGS",
        "LEASE",
        "RECOVERY",
        "WINDOW",
        "FIRST_DATA",
    ]
    assert {
        StartupStep.RESTORE,
        StartupStep.COMPACTION,
        StartupStep.MIGRATIONS,
    } == UNINTERRUPTIBLE_STEPS


def test_a_step_does_not_begin_once_cancel_was_chosen() -> None:
    events: list[StartupEvent] = []
    cancel = threading.Event()
    with observe_startup(events.append, cancel=cancel):
        with startup_step(StartupStep.FOLDERS):
            pass
        cancel.set()
        with pytest.raises(StartupCancelled), startup_step(StartupStep.SETTINGS):
            pytest.fail("a step began after Cancel")
        with pytest.raises(StartupCancelled):
            startup_checkpoint()
    assert [(event.step, event.state) for event in events] == [
        (StartupStep.FOLDERS, "working"),
        (StartupStep.FOLDERS, "done"),
    ]


def test_an_uninterruptible_step_and_the_steps_inside_it_run_to_their_end() -> None:
    events: list[StartupEvent] = []
    cancel = threading.Event()
    finished: list[str] = []
    with observe_startup(events.append, cancel=cancel):
        with startup_step(StartupStep.MIGRATIONS):
            cancel.set()
            startup_checkpoint()  # never stops an upgrade part-way
            with startup_step(StartupStep.INTEGRITY):
                finished.append("integrity")
            finished.append("migrations")
        with pytest.raises(StartupCancelled), startup_step(StartupStep.SETTINGS):
            pass
    assert finished == ["integrity", "migrations"]
    assert (events[-1].step, events[-1].state) == (StartupStep.MIGRATIONS, "done")


def test_a_step_cancel_stops_reads_stopped_not_failed() -> None:
    events: list[StartupEvent] = []
    with (
        observe_startup(events.append),
        pytest.raises(StartupCancelled),
        startup_step(StartupStep.RECOVERY),
    ):
        raise StartupCancelled
    last = events[-1]
    assert (last.state, last.detail, last.fatal) == ("skipped", CANCELLED_DETAIL, False)


def test_a_step_ended_early_is_reported_once() -> None:
    events: list[StartupEvent] = []
    with observe_startup(events.append), startup_step(StartupStep.LEASE) as access:
        access.end("Opening with write access.")
        access.end("ignored")
    assert [(event.state, event.detail) for event in events] == [
        ("working", ""),
        ("done", "Opening with write access."),
    ]


def test_program_and_installation_times_apply_whatever_the_database_size(
    tmp_path: Path,
) -> None:
    database = tmp_path / "library.sqlite3"
    database.write_bytes(b" " * 100)
    timings = StartupTimings.load(database, tmp_path)
    timings.save(
        [
            StartupEvent(StartupStep.PROGRAM, "done", 4.5),
            StartupEvent(StartupStep.RECOVERY, "done", 2.0),
            StartupEvent(StartupStep.UPDATE, "done", 300.0),
        ]
    )
    database.write_bytes(b" " * 400)
    timings = StartupTimings.load(database, tmp_path)
    assert timings.usual_seconds(StartupStep.PROGRAM) == 4.5
    assert timings.usual_seconds(StartupStep.RECOVERY) is None  # another database size
    assert timings.usual_seconds(StartupStep.UPDATE) is None  # a wait is never an estimate


def test_the_start_up_window_remembers_its_last_choices(tmp_path: Path) -> None:
    assert load_screen_hint(tmp_path) is None
    save_screen_hint(tmp_path, "never", "light", "large")
    assert load_screen_hint(tmp_path) == {
        "startup_screen": "never",
        "theme": "light",
        "font_size": "large",
    }
    (tmp_path / "startup-screen.json").write_text('{"startup_screen": 3}', encoding="utf-8")
    assert load_screen_hint(tmp_path) is None
    (tmp_path / "startup-screen.json").write_text("[" * 5000, encoding="utf-8")
    assert load_screen_hint(tmp_path) is None


def test_invalid_saved_choices_fall_back_to_the_defaults() -> None:
    view = startup_view_from({"startup_screen": "sometimes", "theme": 7, "font_size": "huge"}, None)
    assert (view.mode, view.theme, view.font_size) == ("slow", "system", "medium")
    view = startup_view_from({"startup_screen": "never", "theme": "light"}, None)
    assert (view.mode, view.theme, view.font_size) == ("never", "light", "medium")


# ---- _prepare_desktop: Cancel at each step, and what it releases ---------------------------


class _Engine:
    def __init__(self, record: list[str]) -> None:
        self._record = record

    def dispose(self) -> None:
        self._record.append("database closed")


class _Writer:
    """The desktop's writer lease, free at start: start() takes it and recovers at once."""

    def __init__(self, record: list[str], recover: Callable[[], int]) -> None:
        self._record = record
        self._recover = recover
        self.recovered_jobs = 0
        self.holder = None

    def start(self) -> bool:
        self._record.append("lease taken")
        try:
            self.recovered_jobs = self._recover()
        except BaseException:
            self._record.append("lease released")
            raise
        return True

    def stop(self) -> None:
        self._record.append("lease released")


class _CrashStore:
    def __init__(self, record: list[str]) -> None:
        self._record = record

    def begin_session(self, *, safe_mode: bool) -> object:
        self._record.append("session begun")
        return SimpleNamespace(recovery_recommended=False)

    def install_exception_hooks(self, *, safe_mode: bool) -> None:
        pass


def _fake_desktop(
    monkeypatch: pytest.MonkeyPatch, record: list[str], *, during: dict[str, Callable[[], None]]
) -> None:
    def jobs(_factory: object) -> int:
        record.append("jobs")
        during.get("jobs", lambda: None)()
        return 0

    def recover_media(
        _factory: object, *, before_part: Callable[[str], None], **_options: object
    ) -> transaction_recovery.TransactionRecoverySummary:
        before_part("covers")
        record.append("covers")
        during.get("covers", lambda: None)()
        for _ in range(transaction_recovery.MEDIA_RECOVERY_PARTS - 1):
            before_part("next part")
        return transaction_recovery.TransactionRecoverySummary(0, 0, 0, 0)

    def restore(_database: Path, _data_dir: Path) -> object:
        record.append("restore")
        with startup_step(StartupStep.RESTORE):
            during.get("restore", lambda: None)()
            record.append("restore finished")
        from beatneat.application.startup_restore import StartupRestoreOutcome

        return StartupRestoreOutcome(status="none", checked_at="2026-12-13T00:00:00Z")

    def create_database(_path: Path) -> _Engine:
        record.append("database opened")
        with startup_step(StartupStep.MIGRATIONS):
            during.get("migrations", lambda: None)()
            with startup_step(StartupStep.INTEGRITY):
                record.append("integrity checked")
            record.append("migrations finished")
        return _Engine(record)

    monkeypatch.setattr(app_module, "apply_pending_restore_at_startup", restore)
    monkeypatch.setattr(app_module, "create_database", create_database)
    monkeypatch.setattr(app_module, "create_session_factory", lambda _engine: sessionmaker())
    monkeypatch.setattr(app_module, "load_user_settings", lambda _factory: UserSettings())
    monkeypatch.setattr(app_module, "configure_logging", lambda *, log_path: None)
    monkeypatch.setattr(
        app_module,
        "create_desktop_writer",
        lambda _engine, *, recover: _Writer(record, recover),
    )
    monkeypatch.setattr(app_module, "recover_interrupted_jobs", jobs)
    monkeypatch.setattr(transaction_recovery, "recover_media_transactions", recover_media)


def _prepare(
    tmp_path: Path, record: list[str], cancel: threading.Event, events: list[StartupEvent]
) -> app_module._PreparedDesktop:
    paths = AppPaths.from_base(tmp_path)
    with observe_startup(events.append, cancel=cancel):
        return app_module._prepare_desktop(
            paths, _CrashStore(record), lambda: None, safe_mode=False
        )  # type: ignore[arg-type]


def test_a_start_reports_write_access_and_the_recovery_as_two_steps(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record: list[str] = []
    events: list[StartupEvent] = []
    _fake_desktop(monkeypatch, record, during={})
    _prepare(tmp_path, record, threading.Event(), events)
    order = [(event.step, event.state) for event in events if event.state != "working"]
    lease_done = order.index((StartupStep.LEASE, "done"))
    recovery_done = order.index((StartupStep.RECOVERY, "done"))
    assert lease_done < recovery_done
    counted = [
        event.completed
        for event in events
        if event.step == StartupStep.RECOVERY and event.completed is not None
    ]
    # The separate Review check starts after the window can answer.
    parts = app_module._RECOVERY_PARTS
    # Interrupted jobs, the server's complete media sequence, then retired settings.
    assert parts == transaction_recovery.MEDIA_RECOVERY_PARTS + 2
    assert list(dict.fromkeys(counted)) == list(range(parts + 1))


def test_the_review_index_check_does_not_wait_in_desktop_writer_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record: list[str] = []
    events: list[StartupEvent] = []

    def fail() -> None:
        raise RuntimeError("synthetic Review index failure")

    _fake_desktop(monkeypatch, record, during={})
    monkeypatch.setattr(
        "beatneat.application.review_index_maintenance.verify_review_spelling_indexes", fail
    )
    prepared = _prepare(tmp_path, record, threading.Event(), events)
    assert prepared.writer_held
    assert "lease released" not in record
    assert any(event.step == StartupStep.RECOVERY and event.state == "done" for event in events)


def test_cancel_before_the_database_opens_quits_at_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record: list[str] = []
    cancel = threading.Event()
    cancel.set()
    _fake_desktop(monkeypatch, record, during={})
    with pytest.raises(StartupCancelled):
        _prepare(tmp_path, record, cancel, [])
    assert record == []


def test_cancel_during_a_restore_stops_right_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record: list[str] = []
    cancel = threading.Event()
    _fake_desktop(monkeypatch, record, during={"restore": cancel.set})
    with pytest.raises(StartupCancelled):
        _prepare(tmp_path, record, cancel, [])
    assert record == ["session begun", "restore", "restore finished"]


def test_cancel_during_a_database_upgrade_stops_right_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record: list[str] = []
    cancel = threading.Event()
    _fake_desktop(monkeypatch, record, during={"migrations": cancel.set})
    with pytest.raises(StartupCancelled):
        _prepare(tmp_path, record, cancel, [])
    assert record == [
        "session begun",
        "restore",
        "restore finished",
        "database opened",
        "integrity checked",
        "migrations finished",
        "database closed",
    ]


def test_cancel_during_the_recovery_stops_between_parts_and_releases_everything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record: list[str] = []
    cancel = threading.Event()
    events: list[StartupEvent] = []
    _fake_desktop(monkeypatch, record, during={"covers": cancel.set})
    with pytest.raises(StartupCancelled):
        _prepare(tmp_path, record, cancel, events)
    assert record[record.index("lease taken") :] == [
        "lease taken",
        "jobs",
        "covers",  # the part under way finishes; the next never starts
        "lease released",
        "lease released",
        "database closed",
    ]
    recovery = [event for event in events if event.step == StartupStep.RECOVERY]
    assert (recovery[-1].state, recovery[-1].detail) == ("skipped", CANCELLED_DETAIL)


def test_cancel_while_waiting_for_write_access_releases_the_lease_and_the_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    record: list[str] = []
    cancel = threading.Event()

    class _HeldElsewhere(_Writer):
        def start(self) -> bool:
            record.append("lease asked")
            cancel.set()
            return False

    _fake_desktop(monkeypatch, record, during={})
    monkeypatch.setattr(
        app_module,
        "create_desktop_writer",
        lambda _engine, *, recover: _HeldElsewhere(record, recover),
    )
    with pytest.raises(StartupCancelled):
        _prepare(tmp_path, record, cancel, [])
    assert record[-3:] == ["lease asked", "lease released", "database closed"]


# ---- the program's entry: the start-up window before the program loads -----------------------


def _launcher(monkeypatch: pytest.MonkeyPatch, calls: list[object]) -> Any:
    from beatneat import __main__ as launcher
    from beatneat.application import update_bootstrap
    from beatneat.installation_guard import InstallationGuard
    from beatneat.ui import startup_launch

    guard = InstallationGuard.capture(None, version="1.0")
    monkeypatch.setattr(InstallationGuard, "capture", lambda *_args, **_kwargs: guard)
    monkeypatch.setattr(update_bootstrap, "prepare_launch", lambda _args: (True, None))
    monkeypatch.setattr(
        update_bootstrap,
        "start_desktop_sqlite_prewarm",
        lambda _args: SimpleNamespace(join=lambda: calls.append("prewarm joined")),
    )

    class _Early:
        def load_program(self) -> None:
            calls.append("load the program")
            raise StartupCancelled

        def close(self) -> None:
            calls.append("window closed")

    def begin(
        arguments: list[str], *, installation_seconds: float, update_wait_seconds: float | None
    ) -> _Early:
        assert installation_seconds >= 0
        assert update_wait_seconds is None  # no update was waited for before this launch
        calls.append(("window shown", list(arguments)))
        return _Early()

    monkeypatch.setattr(startup_launch, "begin_desktop_start", begin)
    return launcher


def test_a_program_launch_shows_the_window_first_and_cancel_quits_before_the_desktop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from beatneat import cli

    calls: list[object] = []
    launcher = _launcher(monkeypatch, calls)
    monkeypatch.setattr(cli, "main", lambda _argv: pytest.fail("the desktop started after Cancel"))
    monkeypatch.setattr(sys, "argv", ["mp3-cleaner", "--safe-mode"])
    assert launcher.main() == 0
    assert calls == [
        ("window shown", ["--safe-mode"]),
        "load the program",
        "window closed",
        # 0.8.64 (T1015c): Cancel does not wait for the optional SQLite self-test (a daemon).
    ]


@pytest.mark.parametrize(
    ("argv", "early_window"), [([], None), (["doctor"], True), (["--version"], None)]
)
def test_other_commands_and_in_process_calls_keep_the_command_line(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], early_window: bool | None
) -> None:
    from beatneat import cli

    calls: list[object] = []
    launcher = _launcher(monkeypatch, calls)
    monkeypatch.setattr(cli, "main", lambda _argv: 7)
    assert launcher.main(argv, early_window=early_window) == 7
    assert calls == ["prewarm joined"]
