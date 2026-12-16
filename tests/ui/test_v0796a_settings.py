"""Desktop for 0.7.96 part A: rules (cv)-(dg) and follow-up f's
finding 4 in Settings > Naming below the rule-conflict rows, the approved-contradictions audit's
rows below them, and ruling dc's remaster row in the duplicate quality. Saved, reloaded, in the
settings reference with their informationals, found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import (
    V0795_PROFILE_FIELDS,
    V0796A_PROFILE_FIELDS,
)
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html
from beatneat.ui.v0795_settings import RULE_CONFLICT_ROWS
from beatneat.ui.v0796a_settings import AUDIT_ROWS, NAMING_ROWS

_CHANGED: dict[str, str] = {
    "album_choice_length_fingerprint_identity": "tags_and_folder",
    "album_choice_long_version_lp": "twelve_inch",
    "album_choice_near_match_remix_title": "not_remix",
    "album_choice_independent_debut": "major_label_album",
    "album_choice_reissue_soundtrack_song": "reissue_album",
    "album_choice_remaster_outtake_date": "edition_date",
    "album_title_original_edition": "chosen_release",
    "album_choice_implausible_musicbrainz_date": "musicbrainz",
    "album_choice_same_month_composer_soundtrack": "review",
    "album_artist_various_on_artist_album": "keep_current",
    "approved_contradictions_evidence": "tags",
    "approved_contradictions_identity": "linked",
    "approved_copy_album_rips": "rewrite",
    "approved_longer_copy_no_fingerprint": "hold",
    "approved_regional_twins": "keep_written",
    "duplicate_copies_quality_remaster": "off",
}
# The rules (the audit's evidence and identity and finding 4 are fixes).
_RULINGS = (
    "album_choice_length_fingerprint_identity",
    "album_choice_long_version_lp",
    "album_choice_near_match_remix_title",
    "album_choice_independent_debut",
    "album_choice_reissue_soundtrack_song",
    "album_choice_remaster_outtake_date",
    "album_title_original_edition",
    "album_choice_implausible_musicbrainz_date",
    "album_choice_same_month_composer_soundtrack",
    "approved_copy_album_rips",
    "approved_longer_copy_no_fingerprint",
    "approved_regional_twins",
    "duplicate_copies_quality_remaster",
)


def test_every_setting_has_a_row_a_reference_and_details() -> None:
    rows = (*NAMING_ROWS, *AUDIT_ROWS)
    assert {row.field for row in rows} | {"duplicate_copies_quality_remaster"} == set(_CHANGED)
    assert set(_CHANGED) == set(V0796A_PROFILE_FIELDS)
    assert not V0796A_PROFILE_FIELDS & V0795_PROFILE_FIELDS
    for field in _CHANGED:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        details = SETTING_DETAILS[field]
        assert getattr(UserSettings(), field) in details.option_values(), field
        assert _CHANGED[field] in details.option_values(), field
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
    rulings = window.settings_controls.curation_rule_0796a_settings
    audit = window.settings_controls.contradiction_audit_0796a_settings
    previous = _form_row(
        window.settings_controls.rule_conflict_settings.controls[RULE_CONFLICT_ROWS[-1].field]
    )
    assert previous is not None
    for group, rows in ((rulings, NAMING_ROWS), (audit, AUDIT_ROWS)):
        for row in rows:
            placed = _form_row(group.controls[row.field])
            assert placed is not None and placed[1] == row.label
            assert_placed(window, row.field)
    controls = {**rulings.controls, **audit.controls}
    for field, control in controls.items():
        assert isinstance(control, QComboBox)
        assert control.currentData() == getattr(UserSettings(), field), field
        control.setCurrentIndex(control.findData(_CHANGED[field]))
    remaster = window.findChild(QComboBox, "duplicateQualityRemasterComboBox")
    assert remaster is not None and remaster.currentData() == "after_measured"
    placed = _form_row(remaster)
    assert placed is not None and placed[1] == "Duplicate quality: remasters"
    remaster.setCurrentIndex(remaster.findData("off"))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _CHANGED.items():
        assert getattr(saved, field) == value, field
    reloaded, _factory = _window(qtbot, tmp_path)
    values = {
        **reloaded.settings_controls.curation_rule_0796a_settings.values(),
        **reloaded.settings_controls.contradiction_audit_0796a_settings.values(),
        **reloaded.settings_controls.duplicate_quality_settings.values(),
    }
    assert {field: values[field] for field in _CHANGED} == _CHANGED


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "machine renamed",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Length and fingerprint over tags",
        ),
        (
            "12-inch",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Long version on an LP and a 12-inch",
        ),
        (
            "independent debut",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Independent debut replaced later",
        ),
        (
            "placeholder date",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "MusicBrainz date that looks wrong",
        ),
        (
            "composer",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Single in a composer soundtrack's month",
        ),
        ("tape rip", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Longer tape rips"),
        (
            "album rip",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Approved copies in album rips",
        ),
        (
            "regional title",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Approved regional twins",
        ),
        (
            "remastered",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate quality: remasters",
        ),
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
