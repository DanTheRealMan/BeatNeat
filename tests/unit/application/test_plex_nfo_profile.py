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


def test_current_profile_carries_the_explicit_plex_music_sidecar_choice(tmp_path: Path) -> None:
    profiles = SettingsProfileService()
    target = tmp_path / "profile.json"
    settings = UserSettings(plex_music_nfo_enabled=True)
    profiles.export(settings, target)

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["plex_music_nfo_enabled"] is True
    assert profiles.preview_import(target, UserSettings()).settings.plex_music_nfo_enabled


def test_v94_does_not_change_the_current_nfo_setting(tmp_path: Path) -> None:
    profiles = SettingsProfileService()
    target = tmp_path / "older.json"
    profiles.export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    document["schema"] = "mp3-cleaner-settings-profile-v94"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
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
        document["settings"].pop(field)
    document["settings"].pop("plex_music_nfo_enabled")
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(plex_music_nfo_enabled=True)

    result = profiles.preview_import(target, current).settings

    assert result.theme == "light"
    assert result.plex_music_nfo_enabled
    document["settings"]["plex_music_nfo_enabled"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        profiles.preview_import(target, current)
