"""Desktop for 0.7.94 part B: rules (bz)-(cf), approved
twins' decisions, the release's album credit and the contradictions audit's authority in Settings >
Naming below the rulings of 0.7.92; the fingerprint identity and alignment rows in Settings >
Library; the research completion and provider outage rows in Settings > Providers. Saved,
reloaded, in the settings reference with their informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QSpinBox
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0793_PROFILE_FIELDS, V0794B_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.curation_rule_0791_settings import ROWS as RULING_1031_ROWS
from beatneat.ui.curation_rule_0794_settings import ROWS as RULING_ROWS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

# The Naming rows (combo boxes of the 1101 group): the changed value of each.
_NAMING: dict[str, str] = {
    "album_choice_demo_album": "not_album",
    "album_choice_score_cue_soundtrack": "score_album",
    "album_choice_bbc_session_soundtrack": "bbc_album",
    "album_choice_remix_album": "single",
    "album_choice_radio_edit_collection": "single",
    "album_choice_foreign_edition_album": "keep_va_original",
    "album_choice_bonus_disc_b_side": "b_sides_collection",
    "album_choice_twin_decision_lead": "offer_only",
    "album_choice_twin_precise_date": "off",
    "album_artist_joint_track_credit": "track_credit",
    "album_choice_track_position_ambiguous": "first_edition",
    "approved_contradictions_spelling": "library_majority",
    "approved_contradictions_va_authority": "dated_original",
    "spelling_splits_authority": "plex_spelling",
}
# The album-choice rules among them (each with a real example).
_RULINGS = (
    "album_choice_demo_album",
    "album_choice_score_cue_soundtrack",
    "album_choice_bbc_session_soundtrack",
    "album_choice_remix_album",
    "album_choice_radio_edit_collection",
    "album_choice_foreign_edition_album",
    "album_choice_bonus_disc_b_side",
)
# The other rows: field -> (window attribute, object name, changed value).
_OTHERS: dict[str, tuple[str, str, object]] = {
    "identity_fingerprint_conflict": (
        "fingerprint_identity_settings",
        "identityFingerprintConflictComboBox",
        "fingerprint_identity",
    ),
    "fingerprint_alignment_max_seconds": (
        "fingerprint_identity_settings",
        "fingerprintAlignmentMaxSecondsSpinBox",
        30,
    ),
    "deep_research_complete_deferred": (
        "research_completion_settings",
        "deepResearchCompleteDeferredComboBox",
        "off",
    ),
    "deep_research_completion_wait_seconds": (
        "research_completion_settings",
        "deepResearchCompletionWaitSecondsSpinBox",
        120,
    ),
    "deep_research_outage_wait_seconds": (
        "research_completion_settings",
        "deepResearchOutageWaitSecondsSpinBox",
        300,
    ),
    "musicbrainz_503_backoff": (
        "research_completion_settings",
        "musicbrainz503BackoffComboBox",
        "breaker",
    ),
    "breaker_failure_threshold": (
        "research_completion_settings",
        "breakerFailureThresholdSpinBox",
        4,
    ),
    "breaker_max_cooldown_seconds": (
        "research_completion_settings",
        "breakerMaxCooldownSecondsSpinBox",
        900,
    ),
    # Artwork discovery (Settings > Artwork, Discogs rows).
    "artwork_discogs_various_artists_master": (
        "candidate_artwork_settings",
        "artworkDiscogsVariousArtistsMasterComboBox",
        "another_act",
    ),
}


def test_every_setting_has_a_reference_and_details() -> None:
    assert set(_NAMING) | set(_OTHERS) == set(V0794B_PROFILE_FIELDS)
    assert not V0794B_PROFILE_FIELDS & V0793_PROFILE_FIELDS
    assert [row.field for row in RULING_ROWS] == list(_NAMING)
    for field in V0794B_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        details = SETTING_DETAILS[field]
        if details.option_values():
            assert getattr(UserSettings(), field) in details.option_values(), field
    for field in _RULINGS:
        details = SETTING_DETAILS[field]
        assert len(details.example) >= 120, field
        assert "owner" not in (details.decides + details.default).lower(), field
        assert EXAMPLE_HEADING in details_html(SETTINGS_BY_FIELD[field], details)
    for row in RULING_ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        details = SETTING_DETAILS[row.field]
        assert (reference.tab, reference.control, reference.label) == (
            "naming",
            row.object_name,
            row.label,
        )
        assert {value for _label, value in row.choices} == details.option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.curation_rule_0794_settings
    previous = _form_row(
        window.settings_controls.curation_rule_0791_settings.controls[RULING_1031_ROWS[-1].field]
    )
    assert previous is not None
    for row in RULING_ROWS:
        control = group.controls[row.field]
        assert isinstance(control, QComboBox)
        assert control.currentData() == getattr(UserSettings(), row.field), row.field
        placed = _form_row(control)
        assert placed is not None and placed[1] == row.label
        assert_placed(window, row.field)
        control.setCurrentIndex(control.findData(_NAMING[row.field]))
    for field, (attribute, object_name, value) in _OTHERS.items():
        assert getattr(window.settings_controls, attribute) is not None
        if isinstance(value, int):
            spin = window.findChild(QSpinBox, object_name)
            assert spin is not None, field
            assert spin.value() == getattr(UserSettings(), field)
            placed = _form_row(spin)
            assert placed is not None and placed[1] == SETTINGS_BY_FIELD[field].label
            spin.setValue(value)
        else:
            combo = window.findChild(QComboBox, object_name)
            assert combo is not None, field
            assert combo.currentData() == getattr(UserSettings(), field)
            placed = _form_row(combo)
            assert placed is not None and placed[1] == SETTINGS_BY_FIELD[field].label
            combo.setCurrentIndex(combo.findData(value))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _NAMING.items():
        assert getattr(saved, field) == value, field
    for field, (_attribute, _object_name, value) in _OTHERS.items():
        assert getattr(saved, field) == value, field
    reloaded, _factory = _window(qtbot, tmp_path)
    values = reloaded.settings_controls.curation_rule_0794_settings.values()
    assert {field: values[field] for field in _NAMING} == _NAMING
    for field, (attribute, _object_name, value) in _OTHERS.items():
        assert getattr(reloaded.settings_controls, attribute).values()[field] == value


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "Demos 2004",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Act's own demo album",
        ),
        (
            "Sunscreen",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Radio edit of a collection's later track",
        ),
        (
            "Hey Kids",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Song only on a foreign edition",
        ),
        (
            "Whispering Wind",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  B-side first on a bonus disc",
        ),
        (
            "Hot Space",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Album artist of a joint track credit",
        ),
        (
            "Schism",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  "
            "Fingerprint names another act",
        ),
        (
            "AIMD",
            "Identification and research · Advanced  \N{RIGHTWARDS ARROW}  MusicBrainz HTTP 503",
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
