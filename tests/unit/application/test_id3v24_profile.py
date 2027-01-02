"""Changing a file to ID3v2.4 for its artist list is a separate, portable opt-in."""

import pytest
from pydantic import ValidationError

from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0990_ID3V24_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings


def test_the_choice_is_off_until_it_is_made_and_travels_with_a_profile() -> None:
    settings = UserSettings(fill_missing_song_artists=True)
    assert settings.song_artists_id3v24 is False
    assert V0990_ID3V24_PROFILE_FIELDS <= V0990_PROFILE_FIELDS
    profiles = SettingsProfileService()
    enabled = settings.model_copy(update={"song_artists_id3v24": True})
    document = profiles.portable_document(enabled)
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    preview = profiles.preview_document(document, settings)
    assert preview.settings == enabled
    assert [change.field for change in preview.changes] == ["song_artists_id3v24"]


@pytest.mark.parametrize("selected", [False, True])
def test_a_profile_from_098_keeps_the_local_choice(selected: bool) -> None:
    profiles = SettingsProfileService()
    document = profiles.portable_document(UserSettings(fill_missing_song_artists=True))
    document["schema"] = "mp3-cleaner-settings-profile-v115"
    for field in (
        V0990_PROFILE_FIELDS | V09100_PROFILE_FIELDS | V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS
    ):
        del document["settings"][field]
    current = UserSettings(song_artists_id3v24=selected)
    imported = profiles.preview_document(document, current).settings
    assert imported.song_artists_id3v24 is selected
    assert imported.fill_missing_song_artists is True
    document["settings"]["song_artists_id3v24"] = True
    with pytest.raises(SettingsProfileError):
        profiles.preview_document(document, current)


@pytest.mark.parametrize("invalid", [0, 1, "yes", None])
def test_the_choice_requires_a_boolean(invalid: object) -> None:
    with pytest.raises(ValidationError):
        UserSettings.model_validate({"song_artists_id3v24": invalid})
