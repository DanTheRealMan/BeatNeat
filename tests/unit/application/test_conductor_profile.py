"""Conductor credits are optional, independent of movement tags and portable since v113."""

import pytest
from pydantic import ValidationError

from beatneat.application.settings_profile import (
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings


def test_conductor_is_separate_from_classical_work_tags() -> None:
    profiles = SettingsProfileService()
    assert UserSettings(classical_work_tags=True).fill_missing_conductor is False
    enabled = UserSettings(fill_missing_conductor=True)
    assert enabled.classical_work_tags is False
    document = profiles.portable_document(enabled)
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["fill_missing_conductor"] is True
    preview = profiles.preview_document(document, UserSettings())
    assert preview.settings == enabled
    assert [change.field for change in preview.changes] == ["fill_missing_conductor"]


def test_profile_from_095_preserves_the_local_conductor_choice() -> None:
    profiles = SettingsProfileService()
    document = profiles.portable_document(UserSettings(fill_missing_song_artists=True))
    document["schema"] = "mp3-cleaner-settings-profile-v112"
    del document["settings"]["fill_missing_conductor"]
    for newer in (
        V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del document["settings"][newer]
    for selected in (False, True):
        current = UserSettings(fill_missing_conductor=selected)
        imported = profiles.preview_document(document, current).settings
        assert imported.fill_missing_conductor is selected
        assert imported.fill_missing_song_artists is True
    document["settings"]["fill_missing_conductor"] = True
    with pytest.raises(SettingsProfileError):
        profiles.preview_document(document, UserSettings())


@pytest.mark.parametrize("invalid", [0, 1, "yes", "false", None])
def test_conductor_requires_a_boolean(invalid: object) -> None:
    settings = UserSettings()
    profiles = SettingsProfileService()
    document = profiles.portable_document(settings)
    assert document["settings"]["fill_missing_conductor"] is False
    document["settings"]["fill_missing_conductor"] = invalid
    with pytest.raises(ValidationError):
        UserSettings.model_validate({"fill_missing_conductor": invalid})
    with pytest.raises(SettingsProfileError, match="invalid values"):
        profiles.preview_document(document, settings)
