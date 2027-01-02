"""The genre order choice travels in portable settings profiles."""

from __future__ import annotations

import json
from pathlib import Path

from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0847GT_PROFILE_FIELDS,
    V0849TK_PROFILE_FIELDS,
    V0850PN_PROFILE_FIELDS,
    V0851SS_PROFILE_FIELDS,
    V0852_HOME_PROFILE_FIELDS,
    V0852_TOOLS_PROFILE_FIELDS,
    V0853_PROFILE_FIELDS,
    V0854_PROFILE_FIELDS,
    V0856_PROFILE_FIELDS,
    V0858_PROFILE_FIELDS,
    V0859_PROFILE_FIELDS,
    V0860_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
    V0862_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
    V0910_PROFILE_FIELDS,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.config import UserSettings


def test_genre_hierarchy_profile_round_trip_and_earlier_profile_preservation(
    tmp_path: Path,
) -> None:
    defaults = UserSettings()
    assert defaults.genre_hierarchy == "off"
    assert set(V0847GT_PROFILE_FIELDS) == {"genre_hierarchy", "genre_discogs_styles"}
    configured = UserSettings(genre_hierarchy="prefer_specific")
    profiles = SettingsProfileService()
    path = tmp_path / "genres.json"

    profiles.export(configured, path)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert saved["settings"]["genre_hierarchy"] == "prefer_specific"
    assert profiles.preview_import(path, defaults).settings.genre_hierarchy == "prefer_specific"

    saved["schema"] = "mp3-cleaner-settings-profile-v91"
    saved["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in saved["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0847GT_PROFILE_FIELDS
        | V0849TK_PROFILE_FIELDS
        | V0850PN_PROFILE_FIELDS
        | V0851SS_PROFILE_FIELDS
        | V0852_HOME_PROFILE_FIELDS
        | V0852_TOOLS_PROFILE_FIELDS
        | V0853_PROFILE_FIELDS
        | V0854_PROFILE_FIELDS
        | V0856_PROFILE_FIELDS
        | V0858_PROFILE_FIELDS
        | V0859_PROFILE_FIELDS
        | V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del saved["settings"][field]
    path.write_text(json.dumps(saved), encoding="utf-8")

    assert profiles.preview_import(path, configured).settings.genre_hierarchy == "prefer_specific"


def test_discogs_style_offer_is_portable_and_preserved_by_older_profiles(tmp_path: Path) -> None:
    defaults = UserSettings()
    assert defaults.genre_discogs_styles is True
    assert "genre_discogs_styles" in V0847GT_PROFILE_FIELDS
    configured = UserSettings(genre_discogs_styles=False)
    profiles = SettingsProfileService()
    path = tmp_path / "style-offer.json"

    profiles.export(configured, path)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema"] == PROFILE_SCHEMA
    assert saved["settings"]["genre_discogs_styles"] is False
    assert profiles.preview_import(path, defaults).settings.genre_discogs_styles is False

    saved["schema"] = "mp3-cleaner-settings-profile-v91"
    saved["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in saved["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0847GT_PROFILE_FIELDS
        | V0849TK_PROFILE_FIELDS
        | V0850PN_PROFILE_FIELDS
        | V0851SS_PROFILE_FIELDS
        | V0852_HOME_PROFILE_FIELDS
        | V0852_TOOLS_PROFILE_FIELDS
        | V0853_PROFILE_FIELDS
        | V0854_PROFILE_FIELDS
        | V0856_PROFILE_FIELDS
        | V0858_PROFILE_FIELDS
        | V0859_PROFILE_FIELDS
        | V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
        | V0920_PROFILE_FIELDS
        | V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del saved["settings"][field]
    path.write_text(json.dumps(saved), encoding="utf-8")

    assert profiles.preview_import(path, configured).settings.genre_discogs_styles is False
