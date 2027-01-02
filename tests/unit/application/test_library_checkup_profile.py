"""Scheduled deep check-up settings are portable and default to off."""

import json
from pathlib import Path

from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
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
from beatneat.automation.checkup_operations import deep_schedule
from beatneat.config import UserSettings


def test_checkup_schedule_round_trips_and_v99_preserves_the_current_value(tmp_path: Path) -> None:
    assert deep_schedule(UserSettings()).schedule == "off"
    settings = UserSettings(library_checkup_deep_schedule="07:00")
    schedule = deep_schedule(settings)
    assert (schedule.schedule, schedule.day, schedule.time) == ("weekly", "sunday", "07:00")
    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    service.export(settings, path)
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert (
        service.preview_import(path, UserSettings()).settings.library_checkup_deep_schedule
        == "07:00"
    )
    content["schema"] = "mp3-cleaner-settings-profile-v99"
    content["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in content["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    del content["settings"]["library_checkup_deep_schedule"]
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
    assert service.preview_import(path, settings).settings.library_checkup_deep_schedule == "07:00"
