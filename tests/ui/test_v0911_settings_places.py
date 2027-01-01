"""Moving a setting must also move its deferred editor and preserve its old links."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_layout import placement, subgroup_of

MOVED = (
    (
        "safety",
        "names",
        "tag_editor",
        "tag_editor_enabled tag_editor_batch_size tag_editor_custom_fields",
    ),
    ("appearance", "automation", "batches", "tools_write_pilot_first"),
    ("plex", "library", "scanning", "library_container_folders"),
    ("identification", "identification", "sources", "deezer_enabled"),
    ("library", "covers", "cover_checks", "cover_facts_at_scan cover_facts_read_workers"),
    ("covers", "covers", "cover_checks", "cover_facts_at_write"),
    (
        "library",
        "library",
        "analytics",
        "analytics_chart_click genres_over_time_year genres_over_time_counting "
        "genres_over_time_other genres_over_time_artist_names genres_over_time_plays"
        " genres_over_time_plays_account plex_plays_read_all_again",
    ),
    (
        "audio",
        "audio",
        "analysis",
        "mood_review_low_confidence mood_playlist_include_low_confidence "
        "mood_model_directory overnight_measure overnight_measure_start "
        "overnight_measure_end overnight_measure_tempo_key overnight_measure_mood",
    ),
)


@pytest.mark.parametrize(("old", "group", "section", "fields"), MOVED)
def test_places(old: str, group: str, section: str, fields: str) -> None:
    for field in fields.split():
        item = placement(field)
        assert (item.group, item.section) == (group, section), field
        assert subgroup_of(field).section == section
    assert placement("deezer_requests_per_second").section == "rates"
    assert placement("tranche_pilot_size").section == "batches"


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    settings = UserSettings(
        tag_editor_enabled=True,
        tag_editor_batch_size=37,
        tools_write_pilot_first=False,
        cover_facts_at_scan="off",
        cover_facts_at_write="skip",
        library_container_folders="Inbox",
    )
    result = MainWindow(
        create_session_factory(create_database(tmp_path / "places.sqlite3")),
        user_settings=settings,
        defer_startup_work=True,
    )
    qtbot.addWidget(result)
    return result


def test_old_links_open_one_editor_and_keep_values(window: MainWindow) -> None:
    workspace = window.settings_workspace
    for old, group, _, fields in MOVED:
        for field in fields.split():
            control = SETTINGS_BY_FIELD[field].control
            workspace.open_setting(old, control)
            assert workspace.current_group() == group, field
            editors = workspace.findChildren(QWidget, control)
            assert len(editors) == 1, field
            assert workspace.group_page(group).isAncestorOf(editors[0]), field
    assert window.settings_form.settings_from_controls() == window._user_settings


def test_old_search_terms_and_shortcuts(window: MainWindow) -> None:
    workspace = window.settings_workspace
    for field, phrase in (
        ("tag_editor_enabled", "backups writes tag editor"),
        ("tools_write_pilot_first", "appearance write a pilot first"),
        ("library_container_folders", "posters bucket"),
        ("deezer_enabled", "requests per second deezer"),
        ("cover_facts_at_scan", "scans and checks cover"),
        ("analytics_chart_click", "folders and scanning chart"),
        ("overnight_measure", "formats and conversion overnight"),
    ):
        workspace.search_box.setText(phrase)
        assert any(
            SETTINGS_BY_FIELD[field].topic in workspace.search_results.item(i).text()
            for i in range(workspace.search_results.count())
        ), field
    for source, target in (
        ("safety", "tag_editor_enabled"),
        ("plex", "library_container_folders"),
        ("identification", "library_container_folders"),
        ("library", "genres_over_time_plays_account"),
        ("automation", "overnight_measure"),
    ):
        page = workspace.open_group(source)
        link = page.findChild(QPushButton, f"settingsLink_{target}")
        assert link is not None and link.accessibleName()
        link.click()
        assert workspace.current_group() == placement(target).group
        assert workspace.find_control(SETTINGS_BY_FIELD[target].control, build=False) is not None
    workspace.open_group("covers")
    assert "unread" in workspace.findChild(QLabel, "coverChecksNote").text().lower()
    window.lazy_pages.ensure(Workspace.ANALYTICS)
    window.analytics_workspace.settings_button.click()
    assert window.navigation.currentRow() == Workspace.SETTINGS
    assert workspace.current_group() == "library"
