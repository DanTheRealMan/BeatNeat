"""0.8.64: the start-up window shows before the program loads, shows each step and stops on Cancel.

Offscreen Qt. The program's load is replaced by a small package whose modules each take a
moment to import (a fake slow import); the window's build is the real main window's.
"""

from __future__ import annotations

import importlib
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractSlider, QApplication, QWidget

from beatneat.application.startup_progress import (
    CANCELLED_DETAIL,
    COMPACTION_POSTPONED_DETAIL,
    StartupCancelled,
    StartupEvent,
    StartupStep,
    observe_startup,
    startup_step,
)
from beatneat.application.startup_timings import StartupTimings, save_screen_hint
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui import app as app_module
from beatneat.ui import startup_launch
from beatneat.ui.main_window import MainWindow
from beatneat.ui.startup_launch import EarlyStart, load_application_icon
from beatneat.ui.startup_screen import StartupDialog, StartupPresenter, StartupView
from beatneat.ui.window_banners import WindowBanners
from beatneat.ui.window_build import WINDOW_PARTS, observe_window_build

_PACKAGE = "fake_program_0864"
_PART_SECONDS = 0.06


class _Paints(QObject):
    """When each paint of a widget (or of anything inside it) happened."""

    def __init__(self, application: QApplication, widget: QWidget) -> None:
        super().__init__()
        self._widget = widget
        self.times: list[float] = []
        application.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint and (
            watched is self._widget
            or (isinstance(watched, QWidget) and self._widget.isAncestorOf(watched))
        ):
            self.times.append(time.monotonic())
        return False

    def between(self, start: float, end: float) -> int:
        return sum(1 for moment in self.times if start <= moment <= end)


def _run_events_for(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _view(mode: str, timings: StartupTimings | None = None) -> StartupView:
    return StartupView(mode, "light", "medium", timings)


def _visible(presenter: StartupPresenter) -> bool:
    return presenter.dialog is not None and presenter.dialog.isVisible()


def _shown(presenter: StartupPresenter) -> StartupDialog:
    dialog = presenter.dialog
    assert dialog is not None and dialog.isVisible()
    return dialog


@pytest.fixture
def fake_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The program's load as two groups of three modules, each taking a moment to import."""

    root = tmp_path / "program"
    package = root / _PACKAGE
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("started = []\n", encoding="utf-8")
    groups: list[str] = []
    for group in ("first", "second"):
        parts = [f"{group}_{index}" for index in range(3)]
        for part in parts:
            (package / f"{part}.py").write_text(
                "import time\n"
                f"from {_PACKAGE} import started\n"
                "started.append((__name__, time.monotonic()))\n"
                f"time.sleep({_PART_SECONDS})\n",
                encoding="utf-8",
            )
        (package / f"{group}.py").write_text(
            "".join(f"import {_PACKAGE}.{part}\n" for part in parts), encoding="utf-8"
        )
        groups.append(f"{_PACKAGE}.{group}")
    importlib.invalidate_caches()
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.setattr(
        startup_launch,
        "PROGRAM_GROUPS",
        (("the first part", (groups[0],)), ("the second part", (groups[1],))),
    )
    try:
        yield groups
    finally:
        for name in [name for name in sys.modules if name.split(".")[0] == _PACKAGE]:
            del sys.modules[name]


@pytest.fixture
def start_early(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[str], EarlyStart]]:
    """``begin_desktop_start`` in a sandbox: the copy of the choices says ``mode``."""

    data_dir = tmp_path / "data"
    cache_dir = tmp_path / "cache"
    data_dir.mkdir()
    cache_dir.mkdir()
    monkeypatch.setattr(startup_launch, "platform_data_dir", lambda: data_dir)
    monkeypatch.setattr(startup_launch, "platform_cache_dir", lambda: cache_dir)
    monkeypatch.setattr(
        startup_launch, "platform_database_path", lambda: data_dir / "inventory.sqlite3"
    )
    monkeypatch.setattr(startup_launch, "configure_windows_app_identity", lambda: None)
    started: list[EarlyStart] = []

    def start(mode: str) -> EarlyStart:
        # 0.8.64 (T1015c): the copy of the choices beside the database decides at once.
        save_screen_hint(data_dir, mode, "light", "medium")
        early = startup_launch.begin_desktop_start([], installation_seconds=0.01)
        assert early is not None
        started.append(early)
        # The timings follow from a thread.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (
            early.presenter.view is not None and early.presenter.view.timings is not None
        ):
            _run_events_for(10)
        return early

    yield start
    for early in started:
        early.close()
        if early.presenter.dialog is not None:
            early.presenter.dialog.deleteLater()
    startup_launch.take_early_start()
    qapp.processEvents()


# ---- the window appears before the program loads -------------------------------------------


def test_the_window_paints_before_the_program_loads_and_keeps_painting(
    qapp: QApplication, fake_program: list[str], start_early: Callable[[str], EarlyStart]
) -> None:
    early = start_early("always")
    dialog = _shown(early.presenter)
    paints = _Paints(qapp, dialog)
    try:
        dialog.update()  # shown while the saved settings were read; it paints again now
        qapp.processEvents()
        assert paints.times, "the start-up window did not paint"
        first_paint = paints.times[0]
        assert not any(name in sys.modules for name in fake_program)
        early.load_program()
    finally:
        qapp.removeEventFilter(paints)
    started = sys.modules[_PACKAGE].started
    assert first_paint <= started[0][1]  # time.monotonic ticks in about 16 ms on Windows
    # It painted while the modules loaded, not only once they had.
    assert paints.between(started[0][1], started[-1][1] + _PART_SECONDS) >= 3
    events = {event.step: event for event in early.presenter.events}
    assert events[StartupStep.INSTALLATION].state == "done"
    assert events[StartupStep.PROGRAM].state == "done"
    assert early.loaded_modules >= len(started)
    assert dialog.rows[StartupStep.PROGRAM].status.text() == "Done"


def test_loading_the_program_counts_its_groups(
    qapp: QApplication, fake_program: list[str], start_early: Callable[[str], EarlyStart]
) -> None:
    early = start_early("always")
    events: list[StartupEvent] = []
    original = early.presenter.report

    def report(event: StartupEvent) -> None:
        events.append(event)
        original(event)

    early.presenter.report = report  # type: ignore[method-assign]
    early.load_program()
    counted = [
        (event.completed, event.total, event.detail)
        for event in events
        if event.step == StartupStep.PROGRAM and event.state == "working" and event.total
    ]
    assert counted == [
        (0, 2, "Loading the first part."),
        (1, 2, "Loading the second part."),
        (2, 2, ""),
    ]


def test_cancel_while_the_program_loads_stops_before_the_rest_loads(
    qapp: QApplication, fake_program: list[str], start_early: Callable[[str], EarlyStart]
) -> None:
    early = start_early("always")
    dialog = _shown(early.presenter)
    QTimer.singleShot(0, dialog.cancel_button.click)
    with pytest.raises(StartupCancelled):
        early.load_program()
    assert fake_program[1] not in sys.modules
    assert not any(isinstance(finder, startup_launch._ImportPump) for finder in sys.meta_path)
    program = {event.step: event for event in early.presenter.events}[StartupStep.PROGRAM]
    assert (program.state, program.detail) == ("skipped", CANCELLED_DETAIL)
    assert dialog.stopping
    assert dialog.rows[StartupStep.PROGRAM].status.text() == "Stopped"
    early.close()
    assert not dialog.isVisible()


def test_with_never_the_program_loads_without_a_window(
    qapp: QApplication, fake_program: list[str], start_early: Callable[[str], EarlyStart]
) -> None:
    early = start_early("never")
    assert early.presenter.dialog is None
    assert not early.presenter.answering
    early.load_program()
    assert all(name in sys.modules for name in fake_program)
    assert early.loaded_modules == 0  # nothing to paint, so nothing listens between modules


def test_the_import_pump_answers_on_its_own_thread_and_never_inside_itself() -> None:
    calls: list[int] = []
    pump = startup_launch._ImportPump(lambda: calls.append(threading.get_ident()), interval=0.0)
    assert pump.find_spec("anything") is None
    assert calls == [threading.get_ident()]
    other = threading.Thread(target=pump.find_spec, args=("elsewhere",))
    other.start()
    other.join()
    assert len(calls) == 1

    def nested() -> None:
        calls.append(0)
        pump.find_spec("inside the pump")

    pump._pump = nested
    pump.find_spec("again")
    assert calls[1:] == [0]


def test_other_commands_show_no_window() -> None:
    assert startup_launch.begin_desktop_start(["doctor"]) is None
    assert startup_launch.begin_desktop_start(["--version"]) is None


def test_the_launch_moment_is_when_the_process_started() -> None:
    before = time.monotonic()
    launched = startup_launch.launch_moment()
    # A process older than an hour counts from now (a long test lane on Linux CI, 0.8.65).
    assert launched <= time.monotonic()
    assert startup_launch.launch_moment(platform="an unknown system") >= before


@pytest.mark.parametrize(("age", "expected"), [(3599.0, 1401.0), (3600.0, 5000.0)])
def test_launch_moment_uses_the_current_clock_after_one_hour(
    monkeypatch: pytest.MonkeyPatch, age: float, expected: float
) -> None:
    monkeypatch.setattr(
        startup_launch, "time", SimpleNamespace(monotonic=lambda: 5000.0, time=lambda: 10000.0)
    )
    monkeypatch.setattr(startup_launch, "_process_created", lambda _platform: 10000.0 - age)

    assert startup_launch.launch_moment() == expected


# ---- never / slow / always, counted from the launch ----------------------------------------


def test_always_shows_at_once() -> None:
    presenter = StartupPresenter(load_application_icon(), launched_at=time.monotonic())
    presenter.preferences_ready(_view("always"))
    _shown(presenter)
    presenter.handoff()


@pytest.mark.parametrize(("launched_ago", "shows"), [(0.0, False), (0.45, True), (2.0, True)])
def test_slow_counts_its_half_second_from_the_launch(
    qapp: QApplication, launched_ago: float, shows: bool
) -> None:
    presenter = StartupPresenter(
        load_application_icon(), launched_at=time.monotonic() - launched_ago
    )
    presenter.preferences_ready(_view("slow"))
    assert presenter.dialog is None
    _run_events_for(200)
    assert _visible(presenter) is shows
    presenter.handoff()


def test_never_shows_nothing_however_slow(qapp: QApplication) -> None:
    presenter = StartupPresenter(load_application_icon(), launched_at=time.monotonic() - 5)
    presenter.preferences_ready(_view("never"))
    _run_events_for(100)
    assert presenter.dialog is None
    assert not presenter.answering
    presenter.handoff()


def test_the_saved_settings_decide_over_the_last_starts_choice(qapp: QApplication) -> None:
    hidden = StartupPresenter(load_application_icon(), launched_at=time.monotonic())
    hidden.preferences_ready(_view("never"))
    assert hidden.dialog is None
    hidden.preferences_ready(_view("always"))
    _shown(hidden)
    hidden.handoff()

    shown = StartupPresenter(load_application_icon(), launched_at=time.monotonic())
    shown.preferences_ready(_view("always"))
    dialog = _shown(shown)
    shown.preferences_ready(_view("never"))
    assert shown.dialog is None
    assert not dialog.isVisible()


def test_the_choices_read_in_the_background_reach_the_window(qapp: QApplication) -> None:
    presenter = StartupPresenter(load_application_icon(), launched_at=time.monotonic())

    def slow_read() -> StartupView:
        time.sleep(0.1)
        return _view("always")

    presenter.read_view_in_background(slow_read)
    assert presenter.dialog is None  # the program goes on loading meanwhile
    deadline = time.monotonic() + 5
    while presenter.dialog is None and time.monotonic() < deadline:
        _run_events_for(20)
    _shown(presenter)
    presenter.handoff()


# ---- Cancel, Esc and closing the window ----------------------------------------------------


@pytest.fixture
def running(qapp: QApplication) -> Iterator[StartupPresenter]:
    presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
    presenter.preferences_ready(_view("always"))
    presenter.report(StartupEvent(StartupStep.SETTINGS, "working", 0.0))
    yield presenter
    presenter.handoff()


@pytest.mark.parametrize("how", ["cancel", "escape", "close"])
def test_cancel_escape_and_closing_the_window_stop_the_start(
    running: StartupPresenter, how: str
) -> None:
    dialog = _shown(running)
    if how == "cancel":
        dialog.cancel_button.click()
    elif how == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        dialog.close()
    assert running.cancelled
    assert dialog.isVisible()  # it stays until the start has stopped
    assert dialog.stopping
    assert not dialog.cancel_button.isEnabled()
    assert dialog.message.text() == "Stopping… nothing has been changed."
    with pytest.raises(StartupCancelled):
        running.pump()


@pytest.mark.parametrize(
    "step", [StartupStep.RESTORE, StartupStep.COMPACTION, StartupStep.MIGRATIONS]
)
def test_a_step_that_cannot_stop_part_way_offers_stop_after_this_step(
    running: StartupPresenter, step: StartupStep
) -> None:
    dialog = _shown(running)
    running.report(StartupEvent(step, "working", 0.5, 1, 4))
    dialog.cancel_button.click()
    assert not running.cancel_event.is_set()
    assert dialog.stop_after_step.isVisible() and dialog.keep_starting.isVisible()
    assert not dialog.cancel_button.isVisible()
    assert "can't stop safely part-way" in dialog.message.text()
    # Esc answers "Keep starting".
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not running.cancel_event.is_set()
    assert dialog.cancel_button.isVisible() and not dialog.stop_after_step.isVisible()
    dialog.close()
    dialog.stop_after_step.click()
    assert running.cancel_event.is_set()
    assert dialog.message.text() == "Stopping after this step…"


# ---- progress and the time left ------------------------------------------------------------


def _timings(tmp_path: Path, seconds: float) -> StartupTimings:
    database = tmp_path / "inventory.sqlite3"
    database.write_bytes(b"x" * 4096)
    StartupTimings.load(database, tmp_path).save(
        StartupEvent(step, "done", seconds) for step in StartupStep
    )
    return StartupTimings.load(database, tmp_path)


def test_the_overall_bar_shows_the_time_left_from_the_last_start(
    qapp: QApplication, tmp_path: Path
) -> None:
    running = len(StartupStep) - 1  # a wait for an update is never timed: here, not needed
    dialog = StartupDialog(
        load_application_icon(), _view("always", _timings(tmp_path, 2.0)), started_at=None
    )
    dialog.update_progress(StartupEvent(StartupStep.UPDATE, "skipped", 0.0, detail="Not needed."))
    dialog.update_progress(StartupEvent(StartupStep.INSTALLATION, "done", 0.01))
    assert dialog.overall.maximum() == 1000
    assert dialog.count_label.text() == f"1 of {running} steps · about 24 s left"
    finished = (StartupStep.UPDATE, StartupStep.WINDOW, StartupStep.FIRST_DATA)
    for step in StartupStep:
        if step not in finished:
            dialog.update_progress(StartupEvent(step, "done", 2.0))
    dialog.update_progress(StartupEvent(StartupStep.WINDOW, "working", 1.0, 1, 2))
    remaining = dialog._remaining_seconds(time.monotonic())
    assert remaining is not None and 2.9 <= remaining <= 3.0
    assert dialog.count_label.text().startswith(f"{running - 2} of {running} steps")
    assert "about 3.0 s left" in dialog.count_label.text() or "about 2.9 s left" in (
        dialog.count_label.text()
    )
    assert "1 of 2" in dialog.rows[StartupStep.WINDOW].status.text()
    dialog.handoff()
    dialog.deleteLater()


def _row_in_view(dialog: StartupDialog, step: StartupStep) -> bool:
    viewport = dialog.checklist.viewport()
    status = dialog.rows[step].status
    top = status.mapTo(viewport, status.rect().topLeft()).y()
    return top >= 0 and top + status.height() <= viewport.height()


def _dialog_on_screen(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, height: int, size: str
) -> StartupDialog:
    monkeypatch.setattr(StartupDialog, "_available_height", lambda _self: height)
    dialog = StartupDialog(load_application_icon(), StartupView("always", "midnight", size, None))
    dialog.show()
    qapp.processEvents()
    return dialog


# A 1080p screen at 100 % and at 150 % (720 points less the taskbar), Medium and Large text.
@pytest.mark.parametrize("height", [1040, 690])
@pytest.mark.parametrize("size", ["medium", "large"])
def test_every_step_shows_without_scrolling(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, height: int, size: str
) -> None:
    dialog = _dialog_on_screen(qapp, monkeypatch, height, size)
    try:
        assert dialog._row_pitch == 0
        assert dialog.checklist.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert all(_row_in_view(dialog, step) for step in StartupStep)
        assert dialog.height() + StartupDialog._FRAME_RESERVE <= height
        # The widest status a row shows is not cut off.
        status = dialog.rows[StartupStep.WINDOW].status
        status.setText("Working · 12 of 13 · about 10 s left")
        qapp.processEvents()
        elapsed = dialog.rows[StartupStep.WINDOW].elapsed
        assert status.geometry().right() < elapsed.geometry().left()
        assert elapsed.geometry().right() <= dialog.checklist.viewport().width()
    finally:
        dialog.handoff()
        dialog.deleteLater()


def test_a_short_screen_scrolls_whole_rows_and_keeps_the_step_in_view(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = _dialog_on_screen(qapp, monkeypatch, 420, "medium")
    try:
        pitch = dialog._row_pitch
        assert pitch > 0
        spacing = dialog._checklist_grid.verticalSpacing()
        visible = dialog._visible_rows()
        assert 3 <= visible < len(StartupStep)
        assert dialog.checklist.height() == visible * pitch - spacing  # whole rows only
        bar = dialog.checklist.verticalScrollBar()
        for step in StartupStep:
            dialog.update_progress(StartupEvent(step, "working", 0.0))
            qapp.processEvents()
            assert _row_in_view(dialog, step), step
            assert bar.value() % pitch == 0
            dialog.update_progress(StartupEvent(step, "done", 0.1))
        assert bar.value() > 0
        # A drag between two rows, and a page step, land on a whole row.
        bar.setSliderDown(True)
        bar.setSliderPosition(pitch + 3)
        bar.setSliderDown(False)
        assert bar.value() % pitch == 0
        bar.setValue(0)
        bar.triggerAction(QAbstractSlider.SliderAction.SliderPageStepAdd)
        assert bar.value() > 0 and bar.value() % pitch == 0
    finally:
        dialog.handoff()
        dialog.deleteLater()


def test_steps_not_needed_show_at_once_and_count_out(qapp: QApplication, tmp_path: Path) -> None:
    timings = _timings(tmp_path, 2.0)
    skipped = frozenset(
        {StartupStep.UPDATE, StartupStep.RESTORE, StartupStep.COMPACTION, StartupStep.MIGRATIONS}
    )
    presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
    presenter.preferences_ready(
        StartupView("always", "light", "medium", timings, not_needed=skipped)
    )
    dialog = _shown(presenter)
    try:
        for step in skipped:
            assert dialog.rows[step].status.text() == "Not needed"
        running = len(StartupStep) - len(skipped)
        # The time left counts only the steps that will run (2 s each in the last start).
        assert dialog.count_label.text() == f"0 of {running} steps · about {2 * running} s left"
        # The step itself still runs and skips: the row stays "Not needed".
        presenter.report(StartupEvent(StartupStep.RESTORE, "working", 0.0))
        presenter.report(StartupEvent(StartupStep.RESTORE, "skipped", 0.0, detail="No restore."))
        assert dialog.rows[StartupStep.RESTORE].status.text() == "Not needed"
        # One that runs after all shows as running and counts again.
        presenter.report(StartupEvent(StartupStep.MIGRATIONS, "working", 0.5, 1, 4))
        assert dialog.rows[StartupStep.MIGRATIONS].status.text().startswith("Working")
        assert dialog.count_label.text().startswith(f"0 of {running + 1} steps")
        presenter.report(
            StartupEvent(StartupStep.COMPACTION, "skipped", 0.0, detail=COMPACTION_POSTPONED_DETAIL)
        )
        assert dialog.rows[StartupStep.COMPACTION].status.text() == "Postponed"
        assert dialog.count_label.text().startswith(f"1 of {running + 2} steps")
    finally:
        presenter.handoff()


def test_the_status_line_describes_the_running_row_with_its_count(
    qapp: QApplication, fake_program: list[str], start_early: Callable[[str], EarlyStart]
) -> None:
    early = start_early("always")
    dialog = _shown(early.presenter)
    seen: list[tuple[str, str]] = []
    original = early.presenter.report

    def report(event: StartupEvent) -> None:
        original(event)
        if event.step == StartupStep.PROGRAM and event.state == "working" and event.detail:
            seen.append((dialog.rows[StartupStep.PROGRAM].status.text(), dialog.message.text()))

    early.presenter.report = report  # type: ignore[method-assign]
    early.load_program()
    # The row and the line below the list say the same count, from the same event.
    assert [(row.split(" · ")[1], message) for row, message in seen] == [
        ("0 of 2", "Loading the first part · 0 of 2"),
        ("1 of 2", "Loading the second part · 1 of 2"),
    ]


def test_a_first_start_counts_steps_without_a_time(qapp: QApplication) -> None:
    dialog = StartupDialog(load_application_icon(), _view("always"))
    dialog.update_progress(StartupEvent(StartupStep.INSTALLATION, "done", 0.01))
    dialog.update_progress(StartupEvent(StartupStep.PROGRAM, "working", 0.2, 3, 6))
    assert (dialog.overall.maximum(), dialog.overall.value()) == (len(StartupStep), 1)
    assert dialog.count_label.text() == f"1 of {len(StartupStep)} steps"
    assert dialog.rows[StartupStep.PROGRAM].status.text().startswith("Working · 3 of 6")
    dialog.handoff()
    dialog.deleteLater()


# ---- the first data the window needs -------------------------------------------------------


def _reading(
    presenter: StartupPresenter, reads: Callable[[], tuple[tuple[str, bool], ...]], limit: float
) -> tuple[bool, list[StartupEvent]]:
    events: list[StartupEvent] = []
    with (
        observe_startup(events.append, cancel=presenter.cancel_event),
        startup_step(StartupStep.FIRST_DATA) as span,
    ):
        arrived = presenter.wait_for_first_reads(reads, span, limit_seconds=limit)
    return arrived, events


def test_the_window_waits_for_its_first_reads_and_names_them(running: StartupPresenter) -> None:
    started = time.monotonic()

    def reads() -> tuple[tuple[str, bool], ...]:
        late = time.monotonic() - started > 0.15
        return (("Home's library summary", True), ("the Library's first page of tracks", late))

    arrived, events = _reading(running, reads, limit=10)
    assert arrived
    details = [event.detail for event in events if event.state == "working" and event.total]
    assert details[0] == "Reading the Library's first page of tracks."
    assert details[-1] == "Read."


def test_the_window_opens_anyway_after_the_limit(running: StartupPresenter) -> None:
    arrived, _events = _reading(running, lambda: (("the Library's first page", False),), 0.2)
    assert not arrived


def test_cancel_while_the_first_data_is_read_stops(running: StartupPresenter) -> None:
    dialog = _shown(running)
    QTimer.singleShot(100, dialog.cancel_button.click)
    with pytest.raises(StartupCancelled):
        _reading(running, lambda: (("the Library's first page", False),), 10)


# ---- the window's build: its parts, painting between them, and Cancel ----------------------


@pytest.fixture
def session_factory(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    yield create_session_factory(engine)
    engine.dispose()


def test_the_window_build_reports_each_part_and_paints_between_them(
    qapp: QApplication,
    qtbot: Any,
    running: StartupPresenter,
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(WindowBanners, "_read_provider_credentials", lambda _banners: {})
    dialog = _shown(running)
    paints = _Paints(qapp, dialog)
    events: list[StartupEvent] = []
    settings = UserSettings()
    try:
        with (
            observe_startup(events.append, cancel=running.cancel_event),
            startup_step(StartupStep.WINDOW) as building,
            observe_window_build(app_module._WindowBuild(running, building)),
        ):
            window = app_module.build_main_window(
                qapp,
                settings,
                lambda: MainWindow(
                    session_factory, user_settings=settings, defer_startup_work=True
                ),
            )
    finally:
        qapp.removeEventFilter(paints)
    qtbot.addWidget(window)
    details = [
        event.detail
        for event in events
        if event.step == StartupStep.WINDOW and event.state == "working" and event.total
    ]
    assert details == [f"Building {part}." for part in WINDOW_PARTS]
    assert len(paints.times) >= len(WINDOW_PARTS) // 2
    assert not running.cancelled
    window.close()


def test_cancel_while_the_window_builds_releases_the_part_built(
    qapp: QApplication,
    tmp_path: Path,
    running: StartupPresenter,
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(WindowBanners, "_read_provider_credentials", lambda _banners: {})
    released: list[int] = []
    release = MainWindow.release_after_stopped_build

    def recorded(window: MainWindow) -> int:
        released.append(release(window))
        return released[-1]

    monkeypatch.setattr(MainWindow, "release_after_stopped_build", recorded)

    class _CancelAtReview(app_module._WindowBuild):
        def __call__(self, window: object, part: str) -> None:
            if part == "the Review page":
                running.request_cancel()
            super().__call__(window, part)

    paths = AppPaths.from_base(tmp_path / "app")
    prepared = SimpleNamespace(
        session_factory=session_factory, settings=UserSettings(), writer=object()
    )
    sheet = qapp.styleSheet()
    builds: list[app_module._WindowBuild] = []
    with (
        pytest.raises(StartupCancelled),
        observe_startup(running.report, cancel=running.cancel_event),
        startup_step(StartupStep.WINDOW) as building,
    ):
        builds.append(_CancelAtReview(running, building))
        app_module._build_desktop_window(
            qapp,
            load_application_icon(),
            paths,
            prepared,  # type: ignore[arg-type]
            safe_mode=False,
            build=builds[0],
        )
    window = builds[0].window
    assert isinstance(window, MainWindow)
    assert released == [0]  # no thread of the part built still runs
    assert not shiboken6.isValid(window)  # deleted at once, with all it holds
    assert qapp.styleSheet() == sheet  # the theme was never applied
    stopped = {event.step: event for event in running.events}[StartupStep.WINDOW]
    assert (stopped.state, stopped.detail) == ("skipped", CANCELLED_DETAIL)
    _run_events_for(300)  # nothing the part built queued runs on it


# ---- the desktop's start: Cancel after the database opened releases everything -------------


class _FakeWindow:
    def __init__(self, record: list[str], reads: Callable[[], tuple[tuple[str, bool], ...]]):
        self._record = record
        self.first_data_reads = reads

    def show(self) -> None:
        self._record.append("window shown")


def _prepared(record: list[str]) -> Any:
    return app_module._PreparedDesktop(
        engine=SimpleNamespace(dispose=lambda: record.append("database closed")),  # type: ignore[arg-type]
        session_factory=object(),  # type: ignore[arg-type]
        settings=UserSettings(),
        writer=SimpleNamespace(stop=lambda: record.append("lease released")),  # type: ignore[arg-type]
        writer_held=True,
        first_install=False,
        restore=SimpleNamespace(status="none"),  # type: ignore[arg-type]
        recovery_notice=SimpleNamespace(),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("when", ["window", "first data"])
def test_cancel_after_the_database_opened_releases_the_window_lease_and_database(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    record: list[str] = []
    presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
    presenter.preferences_ready(_view("always"))
    calls: list[int] = []

    def reads() -> tuple[tuple[str, bool], ...]:
        calls.append(1)
        if len(calls) == 2:
            _shown(presenter).cancel_button.click()
        return (("the Library's first page of tracks", False),)

    window = _FakeWindow(record, reads)

    def build(*_args: object, **_options: object) -> _FakeWindow:
        if when == "window":
            presenter.request_cancel()
            presenter.pump()
        return window

    monkeypatch.setattr(
        app_module, "_prepare_desktop", lambda *_args, **_options: _prepared(record)
    )
    monkeypatch.setattr(app_module, "_build_desktop_window", build)

    def finish_threads(_window: object) -> int:
        record.append("window threads ended")
        return 0

    monkeypatch.setattr(app_module, "finish_background_threads", finish_threads)
    monkeypatch.setattr(
        app_module, "_run_desktop", lambda *_args, **_options: pytest.fail("the desktop ran")
    )
    paths = AppPaths.from_base(tmp_path / "app")
    exit_code = app_module._start_desktop(
        qapp, load_application_icon(), paths, safe_mode=False, presenter=presenter
    )
    assert exit_code == 0
    released = ["lease released", "database closed"]
    assert record == (released if when == "window" else ["window threads ended", *released])
    assert presenter.dialog is None or not presenter.dialog.isVisible()
