"""0.9.9: Settings builds most editors when their category opens for the first time.

Until then a group gives the saved values of the settings it names. Three settings were missing in
these names: Settings showed their defaults as unsaved changes, and Save wrote them."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.settings_deferred import DeferredSettingsGroup

_FORGOTTEN = {
    "local_lyrics_enabled": True,
    "tag_import_blank_cells": "clear",
    "tag_names_allow_overwrite": True,
}


@pytest.fixture
def opened(tmp_path: Path, qtbot) -> Callable[[UserSettings], MainWindow]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    def make(settings: UserSettings) -> MainWindow:
        window = MainWindow(factory, user_settings=settings, defer_startup_work=True)
        qtbot.addWidget(window)
        return window

    return make


def _groups(window: MainWindow) -> dict[str, DeferredSettingsGroup]:
    return {
        name: group
        for name, group in vars(window.settings_controls).items()
        if isinstance(group, DeferredSettingsGroup)
    }


def test_a_look_at_settings_changes_no_setting(opened):
    saved = UserSettings(**_FORGOTTEN)
    window = opened(saved)
    window.settings_workspace.open_field("cache_ttl_days")
    assert window.settings_form.settings_from_controls() == saved


@pytest.mark.parametrize("field", _FORGOTTEN)
def test_a_setting_that_was_forgotten_is_found_and_edited(opened, field):
    saved = UserSettings(**_FORGOTTEN)
    window = opened(saved)
    assert window.settings_workspace.open_field(field) is not None
    assert window.settings_form.settings_from_controls() == saved


def test_every_group_names_every_setting_its_editors_report(opened):
    """The standing check: a new control needs its setting's name in its group."""

    window = opened(UserSettings())
    groups = _groups(window)
    assert len(groups) > 90
    unnamed = set()
    for name, group in groups.items():
        for form in group._forms:
            if form.editors is None:
                window.settings_workspace.open_field(form.fields[0])
            assert form.editors is not None, name
            reported = set(form.editors.values())
            unnamed |= {f"{name}: {field}" for field in reported.difference(form.fields)}
    assert not unnamed, "Name these settings where the group is added (settings_controls.py)"


def test_a_setting_no_control_reports_keeps_its_saved_value(opened):
    """The safety net below the standing check."""

    saved = UserSettings(**_FORGOTTEN)
    window = opened(saved)
    group = window.settings_controls.hard_track_settings
    assert isinstance(group, DeferredSettingsGroup)
    (form,) = group._forms
    form.fields = tuple(field for field in form.fields if field != "local_lyrics_enabled")
    assert "local_lyrics_enabled" not in group.values()
    assert window.settings_form.settings_from_controls() == saved
