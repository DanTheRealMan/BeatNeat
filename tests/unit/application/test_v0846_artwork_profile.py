"""Artwork write settings travel through portable profiles."""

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


def test_artwork_write_settings_round_trip_and_older_profiles_preserve_them(
    tmp_path: Path,
) -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    profiles = SettingsProfileService()
    defaults = UserSettings()
    assert defaults.field_policy_cover == "propose"
    assert defaults.artwork_folder_image_format == "original"
    assert defaults.folder_art_find_album_folders_outside_audit is False
    configured = defaults.model_copy(
        update={
            "field_policy_cover": "never_change",
            "artwork_folder_image_format": "jpeg",
            "folder_art_find_album_folders_outside_audit": True,
            "documentation_width": "wide",
        }
    )
    path = tmp_path / "artwork.json"
    profiles.export(configured, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema"] == PROFILE_SCHEMA
    assert saved["settings"]["field_policy_cover"] == "never_change"
    assert saved["settings"]["artwork_folder_image_format"] == "jpeg"
    assert saved["settings"]["folder_art_find_album_folders_outside_audit"] is True
    assert saved["settings"]["documentation_width"] == "wide"
    restored = profiles.preview_import(path, defaults).settings
    assert restored.field_policy_cover == "never_change"
    assert restored.artwork_folder_image_format == "jpeg"
    assert restored.folder_art_find_album_folders_outside_audit is True
    assert restored.documentation_width == "wide"

    saved["schema"] = "mp3-cleaner-settings-profile-v90"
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
    del saved["settings"]["field_policy_cover"]
    del saved["settings"]["artwork_folder_image_format"]
    del saved["settings"]["folder_art_find_album_folders_outside_audit"]
    del saved["settings"]["documentation_width"]
    path.write_text(json.dumps(saved), encoding="utf-8")
    restored = profiles.preview_import(path, configured).settings
    assert restored.field_policy_cover == "never_change"
    assert restored.artwork_folder_image_format == "jpeg"
    assert restored.folder_art_find_album_folders_outside_audit is True
    assert restored.documentation_width == "wide"
