"""Home and the overnight measurement of mood, tempo and key (0.8.64): the Later row with the
progress, and Your decisions' BPM and key suggestions to review. Synthetic data only."""

from __future__ import annotations

from datetime import UTC
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton, QWidget
from tests.ui.home_clock import freeze_home_clock, local_moment

from beatneat.application.home_status import ScheduledCheck
from beatneat.ui.home_workspace import HomeWorkspace, PipelineCounts

NOW = local_moment(2026, 12, 3).astimezone(UTC)


@pytest.fixture(autouse=True)
def _home_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    freeze_home_clock(monkeypatch, NOW)


def _home(qtbot: Any) -> HomeWorkspace:
    home = HomeWorkspace()
    qtbot.addWidget(home)
    home.resize(1366, 900)
    home.show()
    qtbot.waitUntil(lambda: home.decisions_panel is not None and home.decisions_panel.isVisible())
    return home


def test_the_later_row_names_the_window_and_the_progress(qtbot: Any) -> None:
    from tests.ui.test_v0859_home_running import _runtime

    home = _home(qtbot)
    night = local_moment(2026, 12, 4, 2)
    check = ScheduledCheck(
        "Mood, tempo and key",
        night,
        "overnight_measure",
        "Nightly",
        "12,400 of 150,274 measured",
        "writer",
    )
    opened: list[str] = []
    home.destination_requested.connect(opened.append)
    home.set_runtime(_runtime(scheduled=(check,)))
    lane = home.running_panel.later_lane
    row = next(
        row
        for row in lane.findChildren(QWidget, "homeScheduleRow")
        if row.check.label == "Mood, tempo and key"
    )
    assert "Nightly · 12,400 of 150,274 measured" in row.accessibleName()
    row.findChild(QPushButton, "homeScheduleSettingsButton").click()
    assert opened == ["overnight_measure"]


def test_the_suggestions_to_review_open_their_results(qtbot: Any) -> None:
    home = _home(qtbot)
    panel = home.decisions_panel
    assert panel is not None
    home.set_pipeline_counts(PipelineCounts(500, 0, 0, 10, 0, 500))
    rows = panel.queue_rows()
    assert rows["measured_suggestions"].isHidden()
    home.set_measured_suggestions(37)
    row = rows["measured_suggestions"]
    assert row.isVisibleTo(panel)
    assert row.accessibleName() == (
        "37 BPM and key suggestions ready to review · measured overnight; nothing is written "
        "until you preview and confirm"
    )
    opened: list[str] = []
    home.destination_requested.connect(opened.append)
    button = panel.findChild(QPushButton, "homeDecisionsMeasuredSuggestionsButton")
    assert button is not None and button.property("kind") != "write"
    button.click()
    assert opened == ["overnight_suggestions"]
    home.set_measured_suggestions(1)
    assert row.accessibleName().startswith("1 BPM and key suggestion ready to review")
    home.set_measured_suggestions(0)
    assert row.isHidden()
