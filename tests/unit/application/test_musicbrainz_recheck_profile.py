"""Check matched tracks against MusicBrainz's match age is a portable setting (0.8.61)."""

import json
from pathlib import Path

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    _MACHINE_LOCAL_FIELDS,
    V0858_PROFILE_FIELDS,
    V0859_PROFILE_FIELDS,
    V0860_PROFILE_FIELDS,
    V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS,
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


def test_the_match_age_is_portable_and_round_trips(tmp_path: Path) -> None:
    assert UserSettings().musicbrainz_recheck_age == "90_days"
    assert {"musicbrainz_recheck_age"} == V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS
    assert not V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS & _MACHINE_LOCAL_FIELDS
    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    service.export(UserSettings(musicbrainz_recheck_age="365_days"), path)
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["settings"]["musicbrainz_recheck_age"] == "365_days"
    imported = service.preview_import(path, UserSettings()).settings
    assert imported.musicbrainz_recheck_age == "365_days"


def test_an_older_profile_without_the_match_age_keeps_the_current_value(tmp_path: Path) -> None:
    exported = UserSettings(musicbrainz_recheck_age="30_days")
    current = UserSettings(musicbrainz_recheck_age="every_match")
    assert not V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS & set(
        settings_profile._V100_PORTABLE_FIELDS
    )
    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    service.export(exported, path)
    content = json.loads(path.read_text(encoding="utf-8"))
    # A v100 profile (0.8.57) names neither the 0.8.58 nor the 0.8.61 settings.
    content["schema"] = "mp3-cleaner-settings-profile-v100"
    content["preserved_on_import"] = [
        field for field in content["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0858_PROFILE_FIELDS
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
        del content["settings"][field]
    path.write_text(json.dumps(content), encoding="utf-8")
    # The receiving computer keeps its own match age.
    assert service.preview_import(path, current).settings.musicbrainz_recheck_age == "every_match"
