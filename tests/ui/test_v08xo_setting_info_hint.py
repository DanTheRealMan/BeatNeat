"""0.8.20: how to open a setting's informational is said once, in the header.

Every informational pop-up said "Press for every choice, its effect, the default and what
never changes...", which should not be repeated everywhere. The sentence (which had also
lost the name of what to press) was appended to every info button's tooltip; the controls'
tooltips repeated "The round i button beside the setting's name explains it." Both are gone, and
one line under the Settings title says it (``SETTINGS_INFO_HINT``).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_info import SETTINGS_INFO_HINT


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    yield window
    window.close()


def test_the_settings_header_says_once_how_to_open_a_settings_details(
    window: MainWindow,
) -> None:
    hints = [
        label for label in window.settings_workspace.findChildren(QLabel) if "F1" in label.text()
    ]

    assert [label.objectName() for label in hints] == ["settingsInfoHint"]
    assert hints[0].text() == SETTINGS_INFO_HINT
    # 0.8.61: F1 first, as it works on every setting (some rows have no info button).
    assert hints[0].text().startswith("Press F1 on a setting, or select the i beside its name,")
    assert hints[0].wordWrap()


def test_no_info_button_or_control_repeats_boilerplate(window: MainWindow) -> None:
    # 0.8.x: a group's buttons are added when it is first shown; install every one.
    buttons = window.settings_workspace.install_info_buttons()
    assert len(buttons) > 100

    for button in buttons:
        tooltip = button.toolTip()
        assert "Press for" not in tooltip
        assert "what never changes" not in tooltip
        assert "Shift+F1" not in tooltip
        for reference in button.references:
            control = window.settings_workspace.find_control(reference.control)
            assert control is not None
            assert "round i button" not in control.toolTip()
    # 0.8.61: the tooltip says "More about <setting>" and never repeats the summary, which the
    # row shows under the name.
    for button in buttons:
        assert button.toolTip() == f"More about {button.topic}"
        for reference in button.references:
            assert " ".join(reference.governs.split()) not in button.toolTip()


def test_a_control_without_its_own_tooltip_shows_its_summary(window: MainWindow) -> None:
    reference = SETTINGS_BY_FIELD["plex_sync_mode"]
    control = window.settings_workspace.find_control(reference.control)
    assert control is not None
    assert control.toolTip().strip()
    assert "round i button" not in control.toolTip()


def test_the_hint_sits_under_the_title_before_the_groups(window: MainWindow) -> None:
    layout = window.settings_workspace.layout()
    assert layout is not None
    positions = [layout.itemAt(index).widget() for index in range(layout.count())]
    assert window.settings_workspace.info_hint in positions
    assert positions.index(window.settings_workspace.info_hint) == 1
