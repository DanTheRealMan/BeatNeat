"""Portable audio leveling defaults and compatibility with 0.8.44 profiles."""

import json

from beatneat.application.settings_profile import (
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


def test_current_profile_lists_leveling_options_and_preserves_them_from_v89(tmp_path):
    service = SettingsProfileService()
    default = UserSettings()
    target = tmp_path / "profile.json"
    service.export(default, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    expected = {
        "audio_leveling_method": "tags",
        "audio_leveling_mode": "track",
        "audio_leveling_target_lufs": -18,
        "audio_leveling_missing_only": True,
        "audio_leveling_allow_lossy_reencode": False,
        "audio_leveling_physical_both": "album_and_tags",
    }
    assert {field: document["settings"][field] for field in expected} == expected
    for field in (
        set(expected)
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
        del document["settings"][field]
    document["schema"] = "mp3-cleaner-settings-profile-v89"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    before = UserSettings(audio_leveling_target_lufs=-16, audio_leveling_physical_both="tags_only")
    after = service.preview_import(target, before).settings
    assert after.audio_leveling_target_lufs == -16
    assert after.audio_leveling_physical_both == "tags_only"


def test_the_aac_gain_choice_is_portable_and_an_older_profile_keeps_the_current_one():
    service = SettingsProfileService()
    tags_only = UserSettings(audio_leveling_aac_gain="tags_only")
    document = service.portable_document(tags_only)
    assert document["settings"]["audio_leveling_aac_gain"] == "tags_only"
    assert "audio_leveling_aac_gain" in V0861_PROFILE_FIELDS
    imported = service.preview_document(document, UserSettings()).settings
    assert imported.audio_leveling_aac_gain == "tags_only"

    document["schema"] = "mp3-cleaner-settings-profile-v100"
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
        document["settings"].pop(field)
    document["preserved_on_import"].remove("mood_review_low_confidence")
    kept = service.preview_document(document, tags_only).settings
    assert kept.audio_leveling_aac_gain == "tags_only"
    default = service.preview_document(document, UserSettings()).settings
    assert default.audio_leveling_aac_gain == "lossless_gain"
