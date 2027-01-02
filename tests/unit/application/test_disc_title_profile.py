"""An opt-in disc title preference in portable profiles."""

from beatneat.application import settings_profile
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings


def test_disc_title_is_opt_in_and_older_profiles_keep_the_local_choice() -> None:
    service = SettingsProfileService()
    assert UserSettings().fill_missing_disc_titles is False
    enabled = UserSettings(fill_missing_disc_titles=True)
    saved = service.portable_document(enabled)
    assert saved["settings"]["fill_missing_disc_titles"] is True
    assert service.preview_document(saved, UserSettings()).settings.fill_missing_disc_titles
    saved["schema"] = "mp3-cleaner-settings-profile-v110"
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
        del saved["settings"][field]
    assert service.preview_document(saved, enabled).settings.fill_missing_disc_titles
    assert not service.preview_document(saved, UserSettings()).settings.fill_missing_disc_titles
