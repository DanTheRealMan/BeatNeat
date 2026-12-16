"""0.7.67: the name of duplicate_copies_keep_whole_albums is "Retain full albums".

The requirement: an option "Retain full albums" to enable or disable keeping full albums
together. 0.7.66 already had it as "Keep whole albums together" (Settings > Library >
Duplicate copies: whole albums). The control now carries that name in its label, row,
accessible name and tooltip, the Settings search finds it by "retain full albums", "full albums",
"whole albums" and its former label, and the setting key is unchanged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.automation.service import _CAPABILITIES
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_info import SettingScriptNameButton

LABEL = "Retain full albums"
ACCESSIBLE = "Retain full albums (keep whole albums together when removing duplicate copies)"
ROW = "Duplicate copies: retain full albums"


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    return window


def test_the_control_carries_the_requested_name_and_the_key_is_unchanged(
    window: MainWindow,
) -> None:
    box = window.settings_controls.duplicate_copies_settings.keep_whole_albums

    assert box.text() == LABEL
    assert box.accessibleName() == ACCESSIBLE
    assert box.toolTip().startswith(ACCESSIBLE + ". On by default.")
    assert box.objectName() == "duplicateCopiesKeepWholeAlbumsCheckBox"
    form = box.parentWidget().layout()
    assert isinstance(form, QFormLayout)
    assert form.parentWidget().objectName() == "duplicatesDuplicatesSettings"
    label = form.labelForField(box)
    assert isinstance(label, QLabel) and label.text() == ROW
    # The key stays duplicate_copies_keep_whole_albums (profiles, API, MCP and CLI).
    assert (
        window.settings_controls.duplicate_copies_settings.values()[
            "duplicate_copies_keep_whole_albums"
        ]
        is True
    )
    assert UserSettings().duplicate_copies_keep_whole_albums is True


@pytest.mark.parametrize(
    "query",
    [
        "retain full albums",
        "Retain Full Albums",
        "full albums",
        "whole albums",
        "keep whole albums together",
    ],
)
def test_the_settings_search_finds_it_first_by_the_requested_words(
    window: MainWindow, query: str
) -> None:
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    status = window.findChild(QLabel, "settingsSearchStatus")
    assert search is not None and results is not None and status is not None

    search.setText(query)

    assert results.count() >= 1 and not results.isHidden()
    assert results.item(0).text() == f"Duplicates  →  {ROW}"
    results.itemActivated.emit(results.item(0))
    assert window.settings_workspace.current_group() == "duplicates"
    assert status.text() == f"Opened Duplicates → {ROW}"


def test_the_in_app_reference_and_the_catalog_name_it_with_its_key(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "duplicate_copies_keep_whole_albums"
    reference = SETTINGS_BY_FIELD[key]
    assert reference.label == ROW
    assert reference.control == "duplicateCopiesKeepWholeAlbumsCheckBox"
    assert reference.governs == "Keep complete albums together when removing duplicate tracks."
    copied: list[str] = []
    monkeypatch.setattr(SettingScriptNameButton, "_copy_name", staticmethod(copied.append))
    copy_name = SettingScriptNameButton()
    qtbot.addWidget(copy_name)
    copy_name.set_references((reference,))
    assert copy_name.text() == "Copy name for scripts"
    copy_name.click()
    assert copied == [key]
    audit = next(item for item in _CAPABILITIES if item.name == "library.duplicates.audit")
    assert f"Retain full albums (`{key}`)" in audit.summary
