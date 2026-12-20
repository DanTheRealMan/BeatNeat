"""Home's desktop publishes facts and builds cold rows across event-loop turns."""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtWidgets import QTableWidget, QWidget

from beatneat.application.activity_feed import ActivityEntry
from beatneat.application.home_overview import RecentChange
from beatneat.application.home_status import HomeRuntime, ScheduledCheck
from beatneat.application.library_analytics import HomeHealth
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.home_activity import HomeActivityRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.shell_wiring import ShellWiring, _StatusRead

_WAIT_MS = 60_000


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    # Feed each card deliberately so a startup read cannot race the controlled publication.
    monkeypatch.setattr(ShellWiring, "refresh_home", lambda _shell: None)
    monkeypatch.setattr(ShellWiring, "_request_status", lambda _shell, **_options: None)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.resize(1600, 900)
    window.show()
    return window


def test_first_width_pass_waits_for_the_startup_cards(window: MainWindow, qtbot: Any) -> None:
    home = window.home_workspace
    assert home.decisions_panel is None
    home._follow_width()
    assert home.decisions_panel is None
    qtbot.waitUntil(lambda: home.decisions_panel is not None, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: home._layout_ready, timeout=_WAIT_MS)


def test_runtime_delivery_leaves_a_turn_for_other_home_cards(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = window.home_workspace
    runtime = HomeRuntime(datetime.now(UTC), None, None, None, None, (), ())
    deliveries: list[HomeRuntime] = []
    monkeypatch.setattr(home, "set_runtime", lambda facts, _items: deliveries.append(facts))
    window.shell._render_status_read(_StatusRead(runtime, None, None))

    assert deliveries == []
    qtbot.waitUntil(lambda: deliveries == [runtime], timeout=_WAIT_MS)


def test_recent_activity_builds_visible_rows_after_the_read_returns(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = window.home_workspace
    moments = datetime.now(UTC)
    changes = tuple(
        RecentChange(
            category="tags",
            is_undo=False,
            journal="file",
            operation_ids=(f"{index:032x}",),
            count=1,
            moved=0,
            last_at=moments - timedelta(minutes=index),
            first_at=moments - timedelta(minutes=index),
            name=f"Track {index}",
        )
        for index in range(14)
    )
    made: list[str] = []
    make = home._activity_row

    def make_row(entry: Any, *, first: bool) -> Any:
        made.append(entry.key)
        return make(entry, first=first)

    monkeypatch.setattr(home, "_activity_row", make_row)
    home.set_recent_activity(changes, None)

    assert made == []
    qtbot.waitUntil(lambda: len(home.change_rows()) >= 6, timeout=_WAIT_MS)
    rows = home.change_rows()
    assert tuple(row.entry.key for row in rows) == tuple(
        entry.key for entry in home.activity_entries()[: len(rows)]
    )
    assert len(set(made)) == len(made)


def test_cold_library_health_build_can_follow_its_publication(
    window: MainWindow, qtbot: Any
) -> None:
    home = window.home_workspace
    facts = HomeHealth(None, 0, (), (), ())
    home.set_health(facts)

    assert home._health_panel is None
    qtbot.waitUntil(
        lambda: home._health_panel is not None and home._health_panel.health == facts,
        timeout=_WAIT_MS,
    )


def test_activity_fit_reuses_a_prepared_replacement_when_the_layout_changes(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = window.home_workspace
    now = datetime.now(UTC)
    home.set_recent_activity(
        (RecentChange("tags", False, "file", ("0" * 32,), 1, 0, now, now, name="Original"),),
        None,
    )
    qtbot.waitUntil(lambda: bool(home.change_rows()), timeout=_WAIT_MS)
    original = home.change_rows()[0]
    changed = replace(original.entry, title="Updated")
    made: list[HomeActivityRow] = []
    build = home._activity_row

    def build_row(entry: ActivityEntry, *, first: bool) -> HomeActivityRow:
        row = build(entry, first=first)
        made.append(row)
        return row

    monkeypatch.setattr(home, "_activity_row", build_row)
    first_fit = home._activity_row_steps((changed,), [changed], 400, 500)
    next(first_fit)
    first_fit.close()
    list(home._activity_row_steps((changed,), [changed], 450, 500))

    assert len(made) == 1
    assert home.change_rows() == tuple(made)
    assert original.isHidden()


def test_quality_checks_leave_an_event_loop_turn_between_row_builds(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.home_health import HomeHealthPanel
    from beatneat.ui.home_quality import SPECS, QualityRow, QualitySpec

    rows: list[str] = []
    rows_per_step: list[int] = []
    original_row = QualityRow.__init__
    original_card = HomeHealthPanel.build_widgets

    def build(self: QualityRow, spec: QualitySpec, parent: Any = None) -> None:
        original_row(self, spec, parent)
        rows.append(spec.row_name)

    def measure_steps(self: HomeHealthPanel) -> Generator[None, None, None]:
        previous = len(rows)
        for _ in original_card(self):
            rows_per_step.append(len(rows) - previous)
            previous = len(rows)
            yield
        rows_per_step.append(len(rows) - previous)

    monkeypatch.setattr(QualityRow, "__init__", build)
    monkeypatch.setattr(HomeHealthPanel, "build_widgets", measure_steps)
    qtbot.waitUntil(lambda: window.home_workspace._layout_ready, timeout=_WAIT_MS)

    assert max(rows_per_step) == 1
    assert rows == [spec.row_name for spec in SPECS.values()]


def test_quality_table_initialization_precedes_its_configuration(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import home_health

    made = False
    configured = False
    table_type = home_health.QTableWidget
    prepare_table = home_health.prepare_table
    build_widgets = home_health.HomeHealthPanel.build_widgets
    stages: list[tuple[bool, bool]] = []

    def make_table(parent: QWidget) -> QTableWidget:
        nonlocal made
        made = True
        return table_type(parent)

    def configure_table(table: QTableWidget) -> None:
        nonlocal configured
        configured = True
        prepare_table(table)

    def measure_steps(self: home_health.HomeHealthPanel) -> Generator[None, None, None]:
        for _ in build_widgets(self):
            stages.append((made, configured))
            yield

    monkeypatch.setattr(home_health, "QTableWidget", make_table)
    monkeypatch.setattr(home_health, "prepare_table", configure_table)
    monkeypatch.setattr(home_health.HomeHealthPanel, "build_widgets", measure_steps)
    qtbot.waitUntil(lambda: window.home_workspace._layout_ready, timeout=_WAIT_MS)

    assert (True, False) in stages
    assert (True, True) in stages


def test_running_status_arrives_while_decision_history_is_still_reading(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import shell_wiring

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    started = Event()
    release = Event()
    runtime = HomeRuntime(datetime.now(UTC), None, None, None, None, (), ())

    def decision_age(_session: object) -> None:
        started.set()
        if not release.wait(60):
            raise TimeoutError("The test did not release the decision history read")

    monkeypatch.setattr(shell_wiring, "oldest_proposal", decision_age)
    monkeypatch.setattr(shell_wiring, "read_home_runtime", lambda *_inputs: runtime)
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    try:
        qtbot.waitUntil(started.is_set, timeout=_WAIT_MS)
        qtbot.waitUntil(lambda: window.home_workspace._home_runtime is runtime, timeout=1_000)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not window.shell._status_runner.busy, timeout=_WAIT_MS)


def test_library_trend_figures_publish_on_their_own_turn(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = window.home_workspace
    qtbot.waitUntil(lambda: home._layout_ready, timeout=_WAIT_MS)
    facts = HomeHealth(None, 0, (), (), ())
    figures: list[HomeHealth | None] = []
    monkeypatch.setattr(home._figures, "set_health", figures.append)
    home.set_health(facts)

    assert figures == []
    qtbot.waitUntil(lambda: figures == [facts], timeout=_WAIT_MS)
    assert home.health_panel.health == facts


def test_schedule_rows_are_prepared_outside_the_runtime_publication(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.home_running import ScheduleRow

    now = datetime.now(UTC)
    checks = (
        ScheduledCheck("Intake check", now + timedelta(hours=1), "intake_settings", "Daily"),
        ScheduledCheck("Library check", now + timedelta(hours=2), "deep_checkup", "Weekly"),
    )
    created: list[str] = []
    original = ScheduleRow.__init__

    def row(self: ScheduleRow, check: ScheduledCheck, **options: Any) -> None:
        created.append(check.label)
        original(self, check, **options)

    monkeypatch.setattr(ScheduleRow, "__init__", row)
    window.home_workspace.set_runtime(HomeRuntime(now, None, None, None, None, (), checks))

    assert created == []
    qtbot.waitUntil(lambda: created == [check.label for check in checks], timeout=_WAIT_MS)
