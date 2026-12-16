"""Desktop for 0.7.95: rules (ch), (cg), (cm), (cj) and (cl) in
Settings > Naming below the rulings of 0.7.94, the rule-conflict rows and status below them, (ck)
with the representative covers in Settings > Artwork, the SQLite rows in Settings > Appearance &
diagnostics and the SQLite line in Maintenance. Saved, reloaded, in the settings reference with
their informationals, found by the Settings search; Save refuses rules without a winner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QListWidget, QPushButton
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import (
    V0794B_PROFILE_FIELDS,
    V0795_MACHINE_LOCAL_FIELDS,
    V0795_PROFILE_FIELDS,
)
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.curation_rule_0794_settings import ROWS as RULING_0794_ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0795_settings import NAMING_ROWS, RULE_CONFLICT_ROWS, SQLITE_ROWS

_CHANGED: dict[str, str] = {
    "album_choice_edition_recording": "ruled_edition",
    "artist_name_release_billing": "plex_name",
    "album_choice_radio_edit_recording": "collection_any_take",
    "album_artist_joint_album": "track_act",
    "album_write_original_frames": "preserve",
    "rule_conflict_updates": "warn_only",
    "rule_conflict_evidence": "off",
    "sqlite_library": "python",
    "sqlite_auto_update": "notify",
    "representative_cover_tie_in": "nearest_first",
}
_RULINGS = (
    "album_choice_edition_recording",
    "artist_name_release_billing",
    "album_choice_radio_edit_recording",
    "album_artist_joint_album",
    "album_write_original_frames",
    "representative_cover_tie_in",
)


def test_every_setting_has_a_row_a_reference_and_details() -> None:
    rows = (*NAMING_ROWS, *RULE_CONFLICT_ROWS, *SQLITE_ROWS)
    assert {row.field for row in rows} | {"representative_cover_tie_in"} == set(_CHANGED)
    assert set(_CHANGED) == set(V0795_PROFILE_FIELDS) | set(V0795_MACHINE_LOCAL_FIELDS)
    assert not V0795_PROFILE_FIELDS & V0794B_PROFILE_FIELDS
    for field in _CHANGED:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        details = SETTING_DETAILS[field]
        assert getattr(UserSettings(), field) in details.option_values(), field
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
    for field in _RULINGS:
        details = SETTING_DETAILS[field]
        assert "owner" not in (details.decides + details.default).lower(), field
    for row in rows:
        reference = SETTINGS_BY_FIELD[row.field]
        details = SETTING_DETAILS[row.field]
        assert (reference.control, reference.label) == (row.object_name, row.label)
        assert {value for _label, value in row.choices} == details.option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.curation_rule_0795_settings
    previous = _form_row(
        window.settings_controls.curation_rule_0794_settings.controls[RULING_0794_ROWS[-1].field]
    )
    assert previous is not None
    controls = {
        **group.controls,
        **window.settings_controls.rule_conflict_settings.controls,
        **window.settings_controls.sqlite_settings.controls,
    }
    for row in NAMING_ROWS:
        placed = _form_row(group.controls[row.field])
        assert placed is not None and placed[1] == row.label
        assert_placed(window, row.field)
    for field, control in controls.items():
        assert isinstance(control, QComboBox)
        assert control.currentData() == getattr(UserSettings(), field), field
        control.setCurrentIndex(control.findData(_CHANGED[field]))
    tie_in = window.findChild(QComboBox, "representativeCoverTieInComboBox")
    assert tie_in is not None and tie_in.currentData() == "avoid_tie_in"
    placed = _form_row(tie_in)
    assert placed is not None and placed[1] == "Representative covers: film or TV tie-ins"
    tie_in.setCurrentIndex(tie_in.findData("nearest_first"))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    reloaded, _factory = _window(qtbot, tmp_path)
    values = {
        **reloaded.settings_controls.curation_rule_0795_settings.values(),
        **reloaded.settings_controls.rule_conflict_settings.values(),
        **reloaded.settings_controls.sqlite_settings.values(),
        **reloaded.settings_controls.representative_cover_settings.values(),
    }
    assert {field: values[field] for field in _CHANGED} == _CHANGED


def test_save_refuses_rules_without_a_winner_and_the_status_shows_them(
    qtbot: Any, tmp_path: Path
) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    status = window.findChild(QLabel, "ruleConflictStatusLabel")
    assert status is not None and "rule pair" in status.text()
    assert status.property("tone") == "neutral"
    # Rules are named by their Settings labels, never their internal codes.
    assert "(ce)" not in status.toolTip() and "“Longer take”" in status.toolTip()
    window.settings_controls.curation_rule_0790_settings.preferred.setPlainText(
        "98 Degrees = 98°\n98° = 98 Degrees"
    )

    window.save_settings()

    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    assert saved.artist_name_preferred_spellings == UserSettings().artist_name_preferred_spellings
    assert status.property("tone") == "danger"
    assert "without a winner" in status.text()


def test_the_sqlite_line_and_the_check_button(qtbot: Any, tmp_path: Path) -> None:
    window, _factory = _window(qtbot, tmp_path)
    button = window.findChild(QPushButton, "checkSqliteButton")
    label = window.findChild(QLabel, "sqliteStatusLabel")
    assert button is not None and label is not None
    qtbot.waitUntil(lambda: "SQLite" in label.text(), timeout=30_000)
    assert window.findChild(QPushButton, "sqliteNoticeButton") is not None


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "Hey Kids",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Ruled edition with another recording",
        ),
        (
            "Nilsson",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Act billed shorter than Plex",
        ),
        (
            "radio edit",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Radio edit on a collection",
        ),
        (
            "joint album",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Joint album's album artist",
        ),
        (
            "TDOR",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Compilation frames on an album write",
        ),
        (
            "conflicting rules",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Rules without a winner",
        ),
        (
            "tie-in",
            "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Representative covers: film "
            "or TV tie-ins",
        ),
        # The tab title's "&" is a mnemonic marker the search list drops.
        ("pysqlite3", "Updates and diagnostics · Advanced  \N{RIGHTWARDS ARROW}  SQLite library"),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    search.setText(query)
    texts = [results.item(index).text() for index in range(results.count())]
    assert entry in texts, texts
