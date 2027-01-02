"""Home presents the same library and actions in each draft language."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea
from tests.ui.test_v0859_home_configuration_card import _configuration, _rows

from beatneat.application.home_overview import HomeOverview, RecentChange
from beatneat.application.library_analytics import HealthShare, HomeHealth
from beatneat.application.review_pace import BulkReviewPace, ReviewPace
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as msg
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.home_workspace import HomeWorkspace, PipelineCounts, first_step_for, status_line
from beatneat.ui.pipeline_ribbon import next_pipeline_action


def test_waiting_songs_use_the_same_name_as_the_review_list() -> None:
    assert msg.HOME_INBOX(count=5) == msg.HOME_INTAKE(count=5) == "5 in Inbox"
    assert msg.HOME_IN_INTAKE() == "in Inbox"
    assert msg.HOME_INTAKE_DETAIL() == "new files in Review's Inbox"
    assert msg.HOME_OPEN_INTAKE() == "Open Inbox"


@pytest.mark.parametrize(
    "language,one,many",
    [
        ("de", "1 aus", "2 aus"),
        ("fr", "1 inactif", "2 inactifs"),
        ("es", "1 inactivo", "2 inactivos"),
    ],
)
def test_home_off_counts_and_space_warning(language: str, one: str, many: str) -> None:
    with using_catalog(load_catalog(language)):
        low = _configuration(data_free_percent=1.5, library_free_percent=3, space_warning_percent=5)
        disk = next(row for row in _rows(low) if row.destination == "disk_space")
        assert "Home asks" not in disk.why
        assert "1,5" in disk.why and "3" in disk.why and "5" in disk.why
        assert msg.HOME_OFF_COUNT(n=1) == one
        assert msg.HOME_OFF_COUNT(n=2) == many


@pytest.mark.parametrize(
    ("language", "title", "one", "many", "apply"),
    [
        ("de", "Start", "1 Titel", "12.345 Titel", "Anwenden"),
        ("fr", "Accueil", "1 morceau", "12\u202f345 morceaux", "Appliquer"),
        ("es", "Inicio", "1 canción", "12.345 canciones", "Aplicar"),
    ],
)
@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_home_tracks_approvals_and_empty_states(
    qtbot: Any, language: str, title: str, one: str, many: str, apply: str, theme: str
) -> None:
    now = datetime.now(UTC)
    register_bundled_fonts()
    with using_catalog(load_catalog(language)):
        home = HomeWorkspace()
        qtbot.addWidget(home)
        home.setStyleSheet(appearance_stylesheet(theme, "medium"))
        home.resize(1500, 900)
        home.show()
        qtbot.waitUntil(lambda: home.decisions_panel is not None)
        assert home.findChild(QLabel, "homeTitle").text() == title
        assert home.status_label.text() != "Reading your library…"
        home.set_overview(HomeOverview(LibraryStatusCounts(0, 0, 0, None), (), now))
        home.set_pipeline_counts(PipelineCounts(0, 0, 0, 0, 0, 0))
        assert "No tracks" not in home.status_label.text()
        assert home.changes_empty.text() != "Nothing changed yet."
        step = home.running_panel
        assert step.step_detail.text() not in {"", "Choose a read-only scan scope."}
        with qtbot.waitSignal(home.next_step_requested) as signal:
            step.step_button.click()
        assert signal.args == ["add_folder"]
        assert status_line(LibraryStatusCounts(1, 1, 1, None)).startswith(one)
        home.set_overview(HomeOverview(LibraryStatusCounts(12345, 4, 2, now), (), now, 3))
        home.set_pipeline_counts(PipelineCounts(12345, 0, 0, 2, 1, 1))
        home.set_health(
            HomeHealth(
                now,
                12345,
                (HealthShare("identified", "Identified", 7200, 12345),),
                (("mp3", 12345),),
                ((now.date(), 3),),
            )
        )
        assert home.status_label.text().startswith(many)
        assert "last scan" not in home.status_label.text()
        assert "in intake" not in home.status_label.text()
        assert home.findChild(QLabel, "homeFigureNameIdentified").text() != "Identified"
        headings = {label.text() for label in home.findChildren(QLabel, "homePanelHeading")}
        assert len(headings) >= 5
        assert headings.isdisjoint(
            {
                "Library quality",
                "Configuration and health",
                "Your decisions",
                "Recent activity",
                "Running and next",
            }
        )
        button = home.findChild(QPushButton, "homeDecisionsApplyButton")
        assert apply in button.text()
        with qtbot.waitSignal(home.destination_requested) as signal:
            home.findChild(QPushButton, "homeDecisionsReviewButton").click()
        assert signal.args == ["review"]
        with qtbot.waitSignal(home.trend_period_changed) as signal:
            home.findChild(QPushButton, "homeTrend30Button").click()
        assert signal.args == [30]
        scroll = home.findChild(QScrollArea, "homeScrollArea")
        for width in (1500, 1080, 810):
            home.resize(width, 800)
            qtbot.waitUntil(lambda: scroll.horizontalScrollBar().maximum() == 0)
            assert home.tour_button.width() >= home.tour_button.sizeHint().width()
        home.close()


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_decision_connectors_and_review_pace_fit_the_draft(qtbot: Any, language: str) -> None:
    register_bundled_fonts()
    with using_catalog(load_catalog(language)):
        home = HomeWorkspace()
        qtbot.addWidget(home)
        home.setStyleSheet(appearance_stylesheet("light", "medium"))
        home.resize(1500, 920)
        home.show()
        qtbot.waitUntil(lambda: home.decisions_panel is not None)
        home.set_pipeline_counts(PipelineCounts(12000, 0, 0, 21, 4, 1))
        home.set_decisions((), ReviewPace(5, 180), BulkReviewPace(24, 48, 25))
        home.set_status_rows(_rows())
        qtbot.waitUntil(lambda: home.findChild(QLabel, "homeApprovalPace").isVisible())
        for name in ("homeDecisionLinkWord", "homeDecisionLinkNote"):
            for label in home.findChildren(QLabel, name):
                if label.isVisibleTo(home):
                    assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
        for name in ("homeApprovalPace", "homeBulkApprovalPace"):
            pace = home.findChild(QLabel, name)
            assert "the median time" not in pace.toolTip()
            assert "30" in pace.toolTip()
        home.resize(880, 720)
        qtbot.waitUntil(lambda: home.configuration_panel.width() < 500)
        buttons = home.findChildren(QPushButton, "homeConfigurationFixButton")
        assert any(button.isVisibleTo(home) for button in buttons)
        qtbot.waitUntil(
            lambda: all(
                button.width() >= button.sizeHint().width()
                for button in buttons
                if button.isVisibleTo(home)
            )
        )
        chevrons = home.findChildren(QLabel, "homeConfigurationGroupChevron")
        qtbot.waitUntil(lambda: any(icon.isVisibleTo(home) for icon in chevrons))
        for icon in chevrons:
            if icon.isVisibleTo(home):
                assert icon.property("glyphShape") in {"chevron_right", "chevron_down"}
        home.close()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_first_step_keeps_the_pipeline_action_and_translates_its_reason(language: str) -> None:
    for counts, ready in (
        (PipelineCounts(0, 0, 0, 0, 0, 0), True),
        (PipelineCounts(0, 0, 0, 0, 0, 1), True),
        (PipelineCounts(1, 1, 0, 0, 0, 1), True),
        (PipelineCounts(2, 0, 2, 0, 0, 1), True),
        (PipelineCounts(2, 0, 2, 0, 0, 1), False),
    ):
        english = first_step_for(counts, lookup_ready=ready)
        assert english is not None
        with using_catalog(load_catalog(language)):
            draft = first_step_for(counts, lookup_ready=ready)
            assert draft is not None and draft.action == english.action
            assert draft.title != english.title
            assert draft.detail != english.detail
        assert first_step_for(counts, lookup_ready=ready) == english


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_home_configuration_activity_and_quality_use_stable_destinations(
    qtbot: Any, language: str
) -> None:
    now = datetime.now(UTC)
    original = _rows()
    change = RecentChange("tags", False, "file", ("example",), 1, 0, now, now, name="Today {count}")
    with using_catalog(load_catalog(language)):
        home = HomeWorkspace()
        qtbot.addWidget(home)
        home.resize(880, 720)
        home.show()
        home.set_overview(HomeOverview(LibraryStatusCounts(1, 1, 1, now), (change,), now))
        rows = _rows()
        home.set_status_rows(rows)
        assert [(r.label, r.destination, r.tone) for r in rows] == [
            (r.label, r.destination, r.tone) for r in original
        ]
        assert all(r.need != "Database backup is overdue" for r in rows)
        with qtbot.waitSignal(home.destination_requested) as signal:
            home.findChild(QPushButton, "homeConfigurationSettingsButton").click()
        assert signal.args == ["profile"]
        home.set_paths_line("2 files have paths too long to write")
        shorten = home.findChild(QPushButton, "homeShortenNamesButton")
        assert shorten.text() != "Shorten names"
        with qtbot.waitSignal(home.shorten_requested):
            shorten.click()
        qtbot.waitUntil(lambda: bool(home.change_rows()))
        row = home.change_rows()[0]
        assert "Today {count}" in row.detail.text()
        assert row.title.text() != "Wrote 1 track"
        with qtbot.waitSignal(home.change_requested) as signal:
            row.findChild(QPushButton, "homeChangeViewButton").click()
        assert signal.args == ["file", "example"]
        writes = home.findChild(QPushButton, "homeActivityChip_writes")
        assert "Writes" not in writes.text()
        writes.click()
        assert home.activity_chip == "writes"
        home.close()


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_translated_run_keeps_its_lane_and_pause_signal(qtbot: Any, language: str) -> None:
    from beatneat.ui.home_running import JobView, RunningPanel, count_line

    with using_catalog(load_catalog(language)):
        panel = RunningPanel()
        qtbot.addWidget(panel)
        panel.resize(1250, 450)
        panel.show()
        job = JobView("run:one", "Synthetic", "running", done=10, total=80, can_pause=True)
        assert job.lane == "now"
        assert "10 of 80 files" not in count_line(job)
        if language == "de":
            assert "Dateien" in count_line(job)
        panel.set_jobs((job,))
        card = panel.card(job.key)
        assert "Pause:" not in card.pause_button.accessibleName()
        with qtbot.waitSignal(panel.control_requested) as signal:
            card.pause_button.click()
        assert signal.args == [job.key, "pause"]
        panel.close()


def test_home_english_age_keeps_ungrouped_days() -> None:
    from beatneat.ui.home_dashboard import freshness
    from beatneat.ui.home_running import ago

    now = datetime.now(UTC)
    checked = now - timedelta(days=1000)
    assert freshness(checked, now=now) == ago(checked, now) == "1000 days ago"


def test_home_read_progress_is_translated_only_at_display(qtbot: Any) -> None:
    from types import SimpleNamespace

    from beatneat.ui.shell_wiring import ShellWiring

    with using_catalog(load_catalog("de")):
        home = HomeWorkspace()
        qtbot.addWidget(home)
        shell = SimpleNamespace(home=home, _home_visible=lambda: True, _home_wanted=False)
        ShellWiring._on_home_read_progress(shell, "quality", 1, 5, "Reading fingerprint results…")
        progress = home.findChild(QLabel, "homeQualityReading").text()
        assert "Reading" not in progress and "1 von 5" in progress
        shell._home_wanted = True
        ShellWiring._on_home_read_progress(shell, "quality", 2, 5, "Reading Plex album checks…")
        assert home.findChild(QLabel, "homeQualityReading").text() == progress


def test_home_apply_warns_that_routine_changes_can_skip_the_question() -> None:
    from beatneat.ui.write_safety_settings import FileWritePolicySettingsGroup

    opt = next(
        r for r in FileWritePolicySettingsGroup.rows if r.field == "apply_changes_immediately"
    )
    assert opt.text in msg.HOME_APPLY_TIP.text
    assert "routine" in msg.HOME_APPLY_TIP.text and "without asking" in msg.HOME_APPLY_TIP.text
    assert "Undo" in msg.HOME_APPLY_TIP.text and "backups" in msg.HOME_APPLY_TIP.text
    for lang in ("de", "es", "fr"):
        with using_catalog(load_catalog(lang)):
            assert msg.SETTINGS_SWITCH_APPLY_AT_ONCE() in msg.HOME_APPLY_TIP()


def test_approved_counts_do_not_promise_a_second_confirmation(qtbot: Any) -> None:
    for n in (1, 37):
        counts = PipelineCounts(n, 0, 0, 0, n, n)
        action, _button, reason = next_pipeline_action(counts)
        assert action == "open_review"
        assert "confirmation setting" in reason
        home = HomeWorkspace()
        qtbot.addWidget(home)
        home.show()
        qtbot.waitUntil(lambda home=home: home.decisions_panel is not None)
        home.set_pipeline_counts(counts)
        apply = home.findChild(QPushButton, "homeDecisionsApplyButton")
        assert apply.isVisibleTo(home) and apply.toolTip() == msg.HOME_APPLY_TIP()
