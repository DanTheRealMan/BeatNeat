"""Portable opt-in for adding only approved artist sort names."""

import json

from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings


def test_sort_name_preference_is_off_and_older_profiles_preserve_it(tmp_path):
    from beatneat.application.settings_profile import (
        V09100_PROFILE_FIELDS,
        V0911_PROFILE_FIELDS,
        V0913_PROFILE_FIELDS,
        V0940_PROFILE_FIELDS,
        V0950_PROFILE_FIELDS,
        V0960_PROFILE_FIELDS,
        V0980_PROFILE_FIELDS,
        V0990_PROFILE_FIELDS,
    )

    profiles = SettingsProfileService()
    assert UserSettings().fill_missing_sort_names is False
    enabled = UserSettings(fill_missing_sort_names=True)
    path = tmp_path / "settings.json"
    profiles.export(enabled, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["settings"]["fill_missing_sort_names"] is True
    assert profiles.preview_import(path, UserSettings()).settings.fill_missing_sort_names
    saved["schema"] = "mp3-cleaner-settings-profile-v110"
    for name in (
        V0940_PROFILE_FIELDS
        | V0950_PROFILE_FIELDS
        | V0960_PROFILE_FIELDS
        | V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del saved["settings"][name]
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert profiles.preview_import(path, enabled).settings.fill_missing_sort_names
    assert not profiles.preview_import(path, UserSettings()).settings.fill_missing_sort_names
