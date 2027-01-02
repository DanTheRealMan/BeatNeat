"""Portable opt-in ReplayGain settings and compatibility with v84 profiles."""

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


def test_loudness_choices_round_trip_and_v84_preserves_current_choices(tmp_path: Path) -> None:
    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    chosen = {
        "loudness_tags_enabled": True,
        "loudness_tags_reference_lufs": -20,
        "loudness_tags_album": False,
        "loudness_tags_true_peak": False,
        "loudness_tags_write_mode": "recompute",
    }
    enabled = UserSettings.model_validate(chosen)
    assert not UserSettings().loudness_tags_enabled
    service.export(enabled, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert {key: document["settings"][key] for key in chosen} == chosen
    imported = service.preview_import(target, UserSettings()).settings
    assert imported.model_dump(include=set(chosen)) == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v84"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for key in (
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
        del document["settings"][key]
    target.write_text(json.dumps(document), encoding="utf-8")
    imported = service.preview_import(target, enabled).settings
    assert imported.model_dump(include=set(chosen)) == chosen
