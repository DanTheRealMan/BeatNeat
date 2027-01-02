"""A separate opt-in, preserved when importing earlier profiles."""

import json
from pathlib import Path

from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings


def test_review_letters_profile_and_older_settings(tmp_path: Path) -> None:
    assert not UserSettings(tag_editor_enabled=True).review_garbled_letters
    enabled = UserSettings(review_garbled_letters=True)
    profiles = SettingsProfileService()
    path = tmp_path / "letters.json"
    profiles.export(enabled, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema"] == "mp3-cleaner-settings-profile-v119"
    assert saved["settings"]["review_garbled_letters"] is True
    assert profiles.preview_import(path, UserSettings()).settings.review_garbled_letters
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

    saved["schema"] = "mp3-cleaner-settings-profile-v110"
    for field in (
        V0940_PROFILE_FIELDS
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
    assert profiles.preview_import(path, enabled).settings.review_garbled_letters
    assert not profiles.preview_import(path, UserSettings()).settings.review_garbled_letters
