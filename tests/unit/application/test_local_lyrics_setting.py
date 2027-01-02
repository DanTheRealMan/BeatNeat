"""Local lyrics have their own choice in Settings and portable profiles."""

from beatneat.application import settings_profile
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings


def test_local_lyrics_are_off_and_existing_profiles_keep_the_local_choice():
    service = SettingsProfileService()
    assert UserSettings().local_lyrics_enabled is False
    enabled = UserSettings(local_lyrics_enabled=True)
    plan = service.portable_document(enabled)
    assert plan["settings"]["local_lyrics_enabled"] is True
    assert service.preview_document(plan, UserSettings()).settings.local_lyrics_enabled
    plan["schema"] = "mp3-cleaner-settings-profile-v110"
    for field in (
        settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        del plan["settings"][field]
    assert service.preview_document(plan, enabled).settings.local_lyrics_enabled
    assert not service.preview_document(plan, UserSettings()).settings.local_lyrics_enabled
