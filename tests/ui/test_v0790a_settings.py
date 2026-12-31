"""Desktop for 0.7.90 (part A): rules (aa)-(an) in Settings > Naming below the rulings
of 0.7.84 (ruling af beside Artist name spelling, ruling an in Settings > Artwork), the
Various Artists split-repair scope and its convention albums in Settings > Integrations, and the
duplicate re-audit's churn skips in Settings > Library: saved, reloaded, in the settings reference
with their informationals and found by the Settings search."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QPlainTextEdit
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row, _window

from beatneat.application.settings_profile import V0790A_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.curation_rule_0790_settings import ROWS
from beatneat.ui.curation_rule_settings import ROWS as RULINGS_0784
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import EXAMPLE_HEADING, details_html

_COMBOS: dict[str, str] = {
    "album_choice_debut_best_of_album": "compilation",
    "album_choice_name_tag_artist_conflict": "tags",
    "album_choice_duet_credit_order": "tag_order",
    "album_choice_regional_title": "rewrite_original",
    "album_choice_retitled_reissue": "original_title",
    "album_choice_charity_ensemble": "ensemble",
    "album_choice_va_soundtrack_lead_act": "various_artists",
    "album_choice_duet_credited_artist_album": "second_artist_only",
    "album_choice_va_original_album_edition": "original_editions_only",
    "album_choice_unordered_single_soundtrack": "review",
    "album_choice_concept_album": "not_counted",
    # Rules (ao)-(aw).
    "album_choice_same_day_duet_albums": "review",
    "album_choice_solo_single_band_tag": "band_tag",
    "album_choice_uncontradicted_precise_date": "first_source_precision",
    "album_choice_library_fingerprint_identity": "ignore",
    "album_choice_regional_twin_title": "twin_title",
}


def test_every_setting_has_a_reference_and_details_with_an_example() -> None:
    assert {row.field for row in ROWS} == set(_COMBOS)
    for field in V0790A_PROFILE_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        assert reference.governs.strip(), field
        details = SETTING_DETAILS[field]
        assert "owner" not in (details.decides + details.default).lower(), field
        assert len(details.example) >= 120, field
        assert EXAMPLE_HEADING in details_html(reference, details)
    for row in ROWS:
        reference = SETTINGS_BY_FIELD[row.field]
        assert (reference.tab, reference.control, reference.label) == (
            "naming",
            row.object_name,
            row.label,
        )
        assert {value for _label, value in row.choices} == SETTING_DETAILS[
            row.field
        ].option_values()
        recommended = [value for label, value in row.choices if "Recommended" in label]
        assert recommended == [getattr(UserSettings(), row.field)]


def test_the_rows_follow_the_0784_rulings_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    group = window.settings_controls.curation_rule_0790_settings
    last_0784 = _form_row(
        window.settings_controls.curation_rule_settings.controls[RULINGS_0784[-1].field]
    )
    assert last_0784 is not None
    first = _form_row(group.controls[ROWS[0].field])
    assert first is not None
    # The Settings refresh: each row sits where the layout table places it.
    assert_placed(window, RULINGS_0784[-1].field, *(row.field for row in ROWS))
    for row in ROWS:
        control = group.controls[row.field]
        assert isinstance(control, QComboBox)
        assert control.currentData() == getattr(UserSettings(), row.field), row.field
        placed = _form_row(control)
        assert placed is not None and placed[1] == row.label
        control.setCurrentIndex(control.findData(_COMBOS[row.field]))
    assert isinstance(group.charity_names, QPlainTextEdit)
    group.charity_names.setPlainText("Northern Lights")
    group.date_order.setText("wikidata, musicbrainz")
    assert isinstance(group.preferred, QPlainTextEdit)
    assert group.preferred.toPlainText() == "98 Degrees = 98°"
    group.preferred.setPlainText("98 Degrees = 98°\nThree Dog Nite = Three Dog Night")
    spelling = _form_row(group.preferred)
    source = _form_row(window.settings_controls.artist_name_source_setting)
    assert spelling is not None and source is not None
    assert_placed(window, "artist_name_canonical_source", "artist_name_preferred_spellings")
    # Ruling an, the split-repair scope and the re-audit's skips.
    window.settings_controls.artwork_edition_settings.country.setCurrentIndex(
        window.settings_controls.artwork_edition_settings.country.findData("any_country")
    )
    window.settings_controls.artwork_edition_settings.replace_on.setCurrentIndex(
        window.settings_controls.artwork_edition_settings.replace_on.findData(
            "also_small_or_foreign"
        )
    )
    window.settings_controls.plex_check_settings.va_scope.setCurrentIndex(
        window.settings_controls.plex_check_settings.va_scope.findData("all")
    )
    window.settings_controls.plex_check_settings.va_convention.setPlainText("Comedy")
    window.settings_controls.duplicate_copies_settings.reaudit_skip_tie_break.setChecked(False)
    window.settings_controls.duplicate_copies_settings.reaudit_skip_truncated.setChecked(False)

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, value in _COMBOS.items():
        assert getattr(saved, field) == value, field
    assert saved.album_choice_charity_ensemble_names == "Northern Lights"
    assert saved.album_choice_date_source_order == "wikidata, musicbrainz"
    assert saved.artist_name_preferred_spellings == (
        "98 Degrees = 98°; Three Dog Nite = Three Dog Night"
    )
    assert saved.artwork_original_country_front == "any_country"
    assert saved.reviewed_cover_replace_on == "also_small_or_foreign"
    assert saved.plex_various_artists_split_repair_scope == "all"
    assert saved.plex_various_artists_convention_albums == "Comedy"
    assert saved.duplicate_reaudit_skip_tie_break_swaps is False
    assert saved.duplicate_reaudit_skip_truncated_frame_only is False
    reloaded, _factory = _window(qtbot, tmp_path)
    assert reloaded.settings_controls.curation_rule_0790_settings.values()[
        "album_choice_concept_album"
    ] == ("not_counted")
    assert (
        reloaded.settings_controls.plex_check_settings.values()[
            "plex_various_artists_split_repair_scope"
        ]
        == "all"
    )


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "best of",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Debut LP titled as a best-of",
        ),
        (
            "USA for Africa",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Charity ensembles",
        ),
        ("rock opera", "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Concept albums"),
        (
            "98 degrees",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Band's preferred spellings",
        ),
        ("Wikipedia", "Albums and releases  \N{RIGHTWARDS ARROW}  Release date sources"),
        ("cover country", "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Cover country"),
        (
            "Mariah Carey",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  "
            "Duet on both albums the same day",
        ),
        (
            "Greg Lake",
            "Tags and names · Advanced  \N{RIGHTWARDS ARROW}  Solo single tagged as the band",
        ),
        (
            "Breakdance",
            "Albums and releases · Advanced  \N{RIGHTWARDS ARROW}  Library twin's album title",
        ),
        ("kept row", "Covers and art · Advanced  \N{RIGHTWARDS ARROW}  Replace a kept row's cover"),
        (
            "needs research",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex check: Various "
            "Artists tags filed",
        ),
        (
            "tie-break",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate re-audit: tie-break swaps",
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
