"""Desktop for 0.7.70 (part A): Settings > Library's reviewer decision rules (Full Auto follows
reviewer decisions; stale decisions; cover decisions; research after a decision), saved,
reloaded, in the settings reference and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow

# (field, attribute on the group, object name, form row). 0.7.71 replaced the Stale decisions
# check box (reviewer_decision_stale_holds) by a choice (tests/ui/test_v0771a_settings.py).
CONTROLS = [
    (
        "reviewer_decisions_in_full_auto",
        "in_full_auto",
        "reviewerDecisionsInFullAutoCheckBox",
        "Reviewer decisions",
    ),
    (
        "reviewer_decision_covers_in_full_auto",
        "covers",
        "reviewerDecisionCoversInFullAutoCheckBox",
        "Cover decisions",
    ),
    (
        "reviewer_decisions_close_research",
        "close_research",
        "reviewerDecisionsCloseResearchCheckBox",
        "Research after a decision",
    ),
]


def test_the_settings_are_on_by_default_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    defaults = UserSettings()
    for field, attribute, object_name, row in CONTROLS:
        control = getattr(window.settings_controls.reviewer_decision_settings, attribute)
        assert control.objectName() == object_name
        assert control.isChecked() and getattr(defaults, field) is True
        assert control.accessibleName() and control.toolTip().startswith("On by default.")
        assert _form_label(window, control) == row
        control.setChecked(False)
    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert [getattr(saved, field) for field, *_rest in CONTROLS] == [False] * len(CONTROLS)

    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not any(
        getattr(reloaded.settings_controls.reviewer_decision_settings, attribute).isChecked()
        for _f, attribute, *_ in CONTROLS
    )


@pytest.mark.parametrize(("field", "attribute", "object_name", "row"), CONTROLS)
def test_the_settings_reference_names_each_control(
    field: str, attribute: str, object_name: str, row: str
) -> None:
    reference = SETTINGS_BY_FIELD[field]
    assert (reference.tab, reference.control, reference.default) == ("library", object_name, "On")
    assert reference.label == row
    assert reference.governs.strip()


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "reviewer decision",
            "Automation · Advanced  \N{RIGHTWARDS ARROW}  Reviewer decisions",
        ),
        ("stale decision", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Stale decisions"),
        ("cover decision", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Cover decisions"),
        ("rereview", "Automation · Advanced  \N{RIGHTWARDS ARROW}  Research after a decision"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert results.count() >= 1
    assert results.item(0).text() == entry


def _form_label(window: MainWindow, widget: Any) -> str:
    for form in window.settings_workspace.forms():
        layout = form.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            if isinstance(label, QLabel):
                return label.text()
    raise AssertionError("no form row for the control")
