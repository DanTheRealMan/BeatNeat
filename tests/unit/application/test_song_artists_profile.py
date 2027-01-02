"""Separate song artist names require an independent, portable opt-in."""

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


def test_song_artists_are_independent_of_other_release_fields() -> None:
    settings = UserSettings(fill_missing_sort_names=True, fill_missing_disc_titles=True)
    assert settings.fill_missing_song_artists is False
    profiles = SettingsProfileService()
    enabled = UserSettings(fill_missing_song_artists=True)
    document = profiles.portable_document(enabled)
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["fill_missing_song_artists"] is True
    preview = profiles.preview_document(document, UserSettings())
    assert preview.settings == enabled
    assert [change.field for change in preview.changes] == ["fill_missing_song_artists"]


def test_profile_from_094_preserves_the_local_song_artists_choice() -> None:
    profiles = SettingsProfileService()
    document = profiles.portable_document(UserSettings(fill_missing_sort_names=True))
    document["schema"] = "mp3-cleaner-settings-profile-v111"
    del document["settings"]["fill_missing_conductor"]
    for newer in (
        V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del document["settings"][newer]
    del document["settings"]["fill_missing_song_artists"]
    for selected in (False, True):
        current = UserSettings(fill_missing_song_artists=selected)
        imported = profiles.preview_document(document, current).settings
        assert imported.fill_missing_song_artists is selected
        assert imported.fill_missing_sort_names is True
    document["settings"]["fill_missing_song_artists"] = True
    with pytest.raises(SettingsProfileError):
        profiles.preview_document(document, UserSettings())


@pytest.mark.parametrize("invalid", [0, 1, "yes", "false", None])
def test_song_artist_preference_requires_a_boolean(invalid: object) -> None:
    settings = UserSettings()
    profiles = SettingsProfileService()
    document = profiles.portable_document(settings)
    assert document["settings"]["fill_missing_song_artists"] is False
    document["settings"]["fill_missing_song_artists"] = invalid
    with pytest.raises(ValidationError):
        UserSettings.model_validate({"fill_missing_song_artists": invalid})
    with pytest.raises(SettingsProfileError, match="invalid values"):
        profiles.preview_document(document, settings)
