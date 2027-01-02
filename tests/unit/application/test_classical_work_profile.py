"""Classical work tags travel through portable profiles with an opt-in default."""

import json
from pathlib import Path

from beatneat.application.settings_profile import (
    V0840_PROFILE_FIELDS,
    V0841CXQ_PROFILE_FIELDS,
    V0842CXY_PROFILE_FIELDS,
    V0843_PROFILE_FIELDS,
    V0844_PROFILE_FIELDS,
    V0845LV_PROFILE_FIELDS,
    V0846DW_PROFILE_FIELDS,
    V0846TP_PROFILE_FIELDS,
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


def test_classical_work_preference_round_trips_and_an_older_profile_preserves_it(tmp_path: Path):
    profiles = SettingsProfileService()
    assert UserSettings().classical_work_tags is False
    enabled = UserSettings(classical_work_tags=True)
    path = tmp_path / "classical.json"
    profiles.export(enabled, path)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema"] == "mp3-cleaner-settings-profile-v119"
    assert saved["settings"]["classical_work_tags"] is True
    assert profiles.preview_import(path, UserSettings()).settings.classical_work_tags is True

    saved["schema"] = "mp3-cleaner-settings-profile-v84"
    saved["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in saved["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0840_PROFILE_FIELDS
        | V0841CXQ_PROFILE_FIELDS
        | V0842CXY_PROFILE_FIELDS
        | V0843_PROFILE_FIELDS
        | V0844_PROFILE_FIELDS
        | V0845LV_PROFILE_FIELDS
        | V0846TP_PROFILE_FIELDS
        | V0846DW_PROFILE_FIELDS
        | V0847GT_PROFILE_FIELDS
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
    assert profiles.preview_import(path, enabled).settings.classical_work_tags is True
    assert profiles.preview_import(path, UserSettings()).settings.classical_work_tags is False
