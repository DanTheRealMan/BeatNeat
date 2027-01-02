"""Reviewed lyrics and companion choices travel in v86 profiles."""

import json
from pathlib import Path

import pytest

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


def test_v84_profile_keeps_current_lyrics_setting_and_current_can_change_it(tmp_path: Path) -> None:
    path = tmp_path / "profile.json"
    profiles = SettingsProfileService()
    profiles.export(UserSettings(lyrics_lookup="fill_empty"), path)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert profiles.preview_import(path, UserSettings()).settings.lyrics_lookup == "fill_empty"

    document["schema"] = "mp3-cleaner-settings-profile-v84"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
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
        document["settings"].pop(field)
    path.write_text(json.dumps(document), encoding="utf-8")
    assert profiles.preview_import(path, UserSettings()).settings.lyrics_lookup == "off"
    assert (
        profiles.preview_import(
            path, UserSettings(lyrics_lookup="fill_empty")
        ).settings.lyrics_lookup
        == "fill_empty"
    )


@pytest.mark.parametrize("field", sorted(V0841CXQ_PROFILE_FIELDS))
def test_companion_settings_default_off_and_round_trip(tmp_path: Path, field: str) -> None:
    target = tmp_path / "profile.json"
    profiles = SettingsProfileService()
    defaults = UserSettings()
    enabled = UserSettings.model_validate({field: True})
    assert getattr(defaults, field) is False
    profiles.export(enabled, target)
    assert getattr(profiles.preview_import(target, defaults).settings, field) is True

    document = json.loads(target.read_text(encoding="utf-8"))
    document["schema"] = "mp3-cleaner-settings-profile-v85"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for added in (
        V0841CXQ_PROFILE_FIELDS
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
        document["settings"].pop(added)
    target.write_text(json.dumps(document), encoding="utf-8")
    assert getattr(profiles.preview_import(target, enabled).settings, field) is True
    assert getattr(profiles.preview_import(target, defaults).settings, field) is False


def test_group_undo_is_portable_and_v86_profiles_keep_the_current_choice(tmp_path: Path) -> None:
    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    default = UserSettings()
    assert not default.full_auto_album_move_undo
    enabled = UserSettings(full_auto_album_move_undo=True)
    service.export(enabled, path)
    assert service.preview_import(path, default).settings.full_auto_album_move_undo
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema"] = "mp3-cleaner-settings-profile-v86"
    data["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in data["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0842CXY_PROFILE_FIELDS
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
        data["settings"].pop(field)
    path.write_text(json.dumps(data), encoding="utf-8")
    assert service.preview_import(path, enabled).settings.full_auto_album_move_undo
    assert not service.preview_import(path, default).settings.full_auto_album_move_undo


def test_shared_image_copy_setting_round_trips_and_v87_preserves_current_choice(
    tmp_path: Path,
) -> None:
    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    disabled = UserSettings(copy_shared_album_images=False)
    assert UserSettings().copy_shared_album_images
    service.export(disabled, path)
    assert not service.preview_import(path, UserSettings()).settings.copy_shared_album_images
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema"] = "mp3-cleaner-settings-profile-v87"
    data["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in data["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0843_PROFILE_FIELDS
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
        data["settings"].pop(field)
    path.write_text(json.dumps(data), encoding="utf-8")
    assert service.preview_import(path, UserSettings()).settings.copy_shared_album_images
    assert not service.preview_import(path, disabled).settings.copy_shared_album_images
