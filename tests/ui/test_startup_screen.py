"""A desktop startup screen rendered by offscreen Qt on synthetic progress."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from beatneat.application.startup_progress import StartupEvent, StartupStep, startup_step
from beatneat.application.startup_timings import StartupTimings
from beatneat.ui import startup_screen
from beatneat.ui.app import load_application_icon
from beatneat.ui.startup_screen import StartupDialog, StartupPresenter, StartupView


def test_startup_names_a_quiet_recovery_without_guessing_time_left(qtbot, monkeypatch):
    now = 0.0
    monkeypatch.setattr(startup_screen, "time", SimpleNamespace(monotonic=lambda: now))
    screen = StartupDialog(load_application_icon(), StartupView("always", "light", "medium", None))
    qtbot.addWidget(screen)
    step = StartupStep.RECOVERY
    screen.update_progress(StartupEvent(step, "working", 4, 1, 5))
    now = 20.0
    screen.update_progress(StartupEvent(StartupStep.LEASE, "done", 0.1))
    status = screen.rows[step].status.text()
    assert "No news for 20 seconds" in status and "left" not in status
    screen.update_progress(StartupEvent(step, "done", 25))
    assert screen.rows[step].status.text() == "Done"


@pytest.mark.parametrize(("mode", "shows"), [("always", True), ("slow", False), ("never", False)])
def test_fast_start_shows_only_when_requested(
    qapp: QApplication, mode: str, shows: bool, tmp_path: Path
) -> None:
    presenter = StartupPresenter(load_application_icon(), delay_ms=60_000)
    gui_thread = threading.get_ident()

    def work(_check_update: Callable[[], None]) -> int:
        assert threading.get_ident() != gui_thread
        with startup_step(StartupStep.SETTINGS):
            return 13

    assert (
        presenter.run(
            work,
            lambda: StartupView(
                mode,
                "light",
                "medium",
                StartupTimings.load(tmp_path / "database.sqlite3", tmp_path),
            ),
        )
        == 13
    )
    assert (presenter.dialog is not None and presenter.dialog.isVisible()) is shows
    presenter.handoff()
    assert presenter.dialog is None or not presenter.dialog.isVisible()


@pytest.mark.parametrize(
    ("previous_window_time", "shows"), [(None, True), (0.1, False), (1.0, True)]
)
def test_slow_start_accounts_for_window_build_after_fast_preparation(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    previous_window_time: float | None,
    shows: bool,
) -> None:
    monkeypatch.setattr(startup_screen, "time", SimpleNamespace(monotonic=lambda: 0.2))
    prior = {"WINDOW": (100, previous_window_time)} if previous_window_time is not None else {}
    timings = StartupTimings(tmp_path / "startup-timings.json", 100, prior)
    presenter = StartupPresenter(load_application_icon())
    presenter.preferences_ready(StartupView("slow", "light", "medium", timings))
    assert presenter.dialog is None

    presenter.show_main_window_step()

    assert (presenter.dialog is not None and presenter.dialog.isVisible()) is shows
    presenter.handoff()


def test_slow_start_paints_while_the_worker_is_still_busy(
    qapp: QApplication, tmp_path: Path
) -> None:
    presenter = StartupPresenter(load_application_icon(), delay_ms=0)
    ready = threading.Event()

    def check_visible() -> None:
        if presenter.dialog is not None and presenter.dialog.isVisible():
            ready.set()
        else:
            QTimer.singleShot(5, check_visible)

    def work(_check_update: Callable[[], None]) -> None:
        with startup_step(StartupStep.DATABASE):
            assert ready.wait(5)

    QTimer.singleShot(0, check_visible)
    presenter.run(
        work,
        lambda: StartupView(
            "slow", "midnight", "medium", StartupTimings.load(tmp_path / "db.sqlite3", tmp_path)
        ),
    )
    assert presenter.dialog is not None
    presenter.report(StartupEvent(StartupStep.LEASE, "done", 0.1, detail="Opening read-only."))
    presenter.report(StartupEvent(StartupStep.WINDOW, "working", 0.0))
    assert presenter.dialog.access_mode.isVisible()
    assert presenter.dialog.access_mode.text() == "Opening read-only."
    presenter.handoff()


@pytest.mark.parametrize("step", list(StartupStep))
def test_a_fatal_step_is_named_without_raw_error_text(
    qtbot: Any, step: StartupStep, tmp_path: Path
) -> None:
    presenter = StartupPresenter(load_application_icon())
    presenter.preferences_ready(
        StartupView(
            "always",
            "midnight",
            "medium",
            StartupTimings.load(tmp_path / "database.sqlite3", tmp_path),
        )
    )
    dialog = presenter.dialog
    assert dialog is not None
    qtbot.addWidget(dialog)
    presenter.report(StartupEvent(step, "failed", 2.1, fatal=True))
    dialog.show_failure(step, "", can_retry=True, log_path=None)
    assert step.value in dialog.message.text()
    assert "2.1 s" in dialog.rows[step].elapsed.text()
    assert dialog.retry.isVisible()
    assert not dialog.view_log.isVisible()
    presenter.handoff()


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize("resolution", [(1366, 768), (1920, 1080)])
def test_both_themes_show_states_without_clipping(
    qtbot: Any,
    theme: str,
    resolution: tuple[int, int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 0.8.64: the window fits the screen it opens on (here, one of this resolution).
    monkeypatch.setattr(StartupDialog, "_available_width", lambda _self: resolution[0])
    monkeypatch.setattr(StartupDialog, "_available_height", lambda _self: resolution[1] - 40)
    presenter = StartupPresenter(load_application_icon())
    presenter.preferences_ready(
        StartupView(
            "always", theme, "large", StartupTimings.load(tmp_path / "database.sqlite3", tmp_path)
        )
    )
    screen = presenter.dialog
    assert screen is not None
    qtbot.addWidget(screen)
    presenter.report(StartupEvent(StartupStep.FOLDERS, "done", 0.3))
    presenter.report(StartupEvent(StartupStep.RESTORE, "skipped", 0.0))
    presenter.report(StartupEvent(StartupStep.MIGRATIONS, "working", 2.0, 1, 4))
    assert screen.rows[StartupStep.FOLDERS].status.text() == "Done"
    # 0.8.64: a step this start skips is "Not needed" and counts out of the steps.
    assert screen.rows[StartupStep.RESTORE].status.text() == "Not needed"
    assert "25%" in screen.rows[StartupStep.MIGRATIONS].status.text()
    assert screen.rows[StartupStep.WINDOW].status.text() == "Waiting"
    assert screen.overall.value() == 1
    assert not screen.overall.isTextVisible()
    assert screen.count_label.text() == f"1 of {len(StartupStep) - 1} steps"
    assert screen.count_label.font().pointSizeF() == 12.0
    assert screen.width() < resolution[0] and screen.height() < resolution[1]
    assert not screen.grab().isNull()
    presenter.handoff()
