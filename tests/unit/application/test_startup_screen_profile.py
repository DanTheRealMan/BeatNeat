import json
from pathlib import Path

import pytest

from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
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
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings


@pytest.mark.parametrize("mode", ["always", "slow", "never"])
def test_startup_screen_choice_survives_a_settings_profile(tmp_path: Path, mode: str) -> None:
    service = SettingsProfileService()
    profile = tmp_path / "settings.json"
    service.export(UserSettings.model_validate({"startup_screen": mode}), profile)
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert service.preview_import(profile, UserSettings()).settings.startup_screen == mode


def test_v95_can_load_without_changing_the_current_startup_screen_mode(tmp_path: Path) -> None:
    service = SettingsProfileService()
    profile = tmp_path / "settings.json"
    service.export(UserSettings(theme="light"), profile)
    legacy = json.loads(profile.read_text(encoding="utf-8"))
    legacy["schema"] = "mp3-cleaner-settings-profile-v95"
    legacy["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in legacy["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0852_HOME_PROFILE_FIELDS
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
        | {"startup_screen"}
    ):
        legacy["settings"].pop(field)
    profile.write_text(json.dumps(legacy), encoding="utf-8")

    current = UserSettings.model_validate({"startup_screen": "never"})
    restored = service.preview_import(profile, current).settings
    assert restored.theme == "light"
    assert restored.startup_screen == "never"


def test_v96_keeps_home_tools_and_machine_local_choices(tmp_path: Path) -> None:
    service = SettingsProfileService()
    profile = tmp_path / "settings.json"
    service.export(
        UserSettings(theme="light", home_system_refresh_seconds=60, library_checkup="never"),
        profile,
    )
    current = UserSettings(
        home_system_refresh_seconds=45,
        library_checkup="idle_changes",
        tools_write_pilot_first=False,
        mood_model_directory="synthetic-model",
        mood_review_low_confidence=True,
    )
    restored = service.preview_import(profile, current).settings
    assert restored.home_system_refresh_seconds == 60
    assert restored.library_checkup == "never"
    assert restored.mood_model_directory == "synthetic-model"
    assert restored.mood_review_low_confidence is True

    legacy = json.loads(profile.read_text(encoding="utf-8"))
    legacy["schema"] = "mp3-cleaner-settings-profile-v96"
    legacy["preserved_on_import"] = [
        field
        for field in legacy["preserved_on_import"]
        if field
        not in {
            "mood_analysis_enabled",
            "mood_model_directory",
            "mood_review_low_confidence",
            "local_removal_destination",
            "artwork_allow_artist_images_without_licence",
            "plex_playlist_refresh_existing",
        }
    ]
    for field in (
        V0852_HOME_PROFILE_FIELDS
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
        del legacy["settings"][field]
    profile.write_text(json.dumps(legacy), encoding="utf-8")
    restored = service.preview_import(profile, current).settings
    assert restored.theme == "light"
    assert restored.home_system_refresh_seconds == 45
    assert restored.library_checkup == "idle_changes"
    assert restored.tools_write_pilot_first is False
    assert restored.mood_model_directory == "synthetic-model"
    assert restored.mood_review_low_confidence is True

    legacy["settings"]["library_checkup"] = "never"
    profile.write_text(json.dumps(legacy), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_import(profile, current)
