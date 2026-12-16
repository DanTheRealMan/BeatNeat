"""Desktop for 0.7.77: the release rules in Settings > Naming, below the album-choice rows, saved,
reloaded, in the settings reference with their informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed

from beatneat.application.settings_profile import V0777_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.album_choice_settings import ROWS as ALBUM_CHOICE_ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.release_rule_settings import ROWS
from beatneat.ui.setting_details import SETTING_DETAILS

# A non-default value of every setting.
_CHANGED: dict[str, str] = {
    "album_choice_single_before_hits_collection": "hits_collection",
    "album_choice_collection_new_recording": "next_album",
    "album_choice_film_composer_soundtrack_artist": "various_artists",
    "album_choice_artist_credited_compilation": "various_artists",
    "album_choice_single_title_clash": "exact_title",
    "album_choice_ep_later_album": "full_albums_only",
    "album_choice_flagged_release_rank": "research_order",
    "album_choice_other_act_recording": "as_ranked",
    "full_auto_proposal_without_release": "identity_fields",
    "written_twin_checks": "as_written",
    "album_artist_featured_credit": "as_credited",
    "full_auto_album_artist_variant": "write",
    "full_auto_identity_mismatch": "write_confident_fields",
}


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _form_row(widget: Any) -> tuple[QFormLayout, str | None, int] | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            row, _role = layout.getWidgetPosition(widget)
            return layout, label.text() if isinstance(label, QLabel) else None, row
        parent = parent.parentWidget()
    return None


def test_every_release_rule_setting_has_a_row_a_reference_and_details() -> None:
    assert {row.field for row in ROWS} == set(_CHANGED) == set(V0777_PROFILE_FIELDS)
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert (reference.tab, reference.control, reference.label) == (
            "naming",
            row.object_name,
            row.label,
        )
        assert reference.governs.strip()
        assert row.field in SETTING_DETAILS
        # Every stored value has its entry, and the recommended one is the default.
        assert {value for _label, value in row.choices} == SETTING_DETAILS[
            row.field
        ].option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_follow_the_album_choice_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    last_album_choice = _form_row(
        window.settings_controls.album_choice_settings.controls[ALBUM_CHOICE_ROWS[-1].field]
    )
    assert last_album_choice is not None
    for row in ROWS:
        control = window.settings_controls.release_rule_settings.controls[row.field]
        assert isinstance(control, QComboBox)
        assert control.objectName() == row.object_name
        assert control.currentData() == getattr(defaults, row.field), row.field
        placed = _form_row(control)
        assert placed is not None
        _layout, label, _position = placed
        assert label == row.label
        # The Settings refresh: where the layout table places it.
        assert_placed(window, ALBUM_CHOICE_ROWS[-1].field, row.field)
        assert control.accessibleName()
        control.setCurrentIndex(control.findData(_CHANGED[row.field]))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    for field, value in _CHANGED.items():
        assert (
            reloaded.settings_controls.release_rule_settings.controls[field].currentData() == value
        ), field  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "greatest hits",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Single before a hits collection",
        ),
        (
            "box set",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  New recording on a collection",
        ),
        (
            "music director",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Film soundtrack by one composer",
        ),
        (
            "release rules",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Flagged releases",
        ),
        (
            "instrumental",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  Another act or version",
        ),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None

    search.setText(query)

    assert entry in [results.item(index).text() for index in range(results.count())]
