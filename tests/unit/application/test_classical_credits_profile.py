"""Orchestra and soloist credits are optional, independent and portable since v114."""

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

_FIELDS = ("fill_missing_orchestra", "fill_missing_soloists")


@pytest.mark.parametrize("field", _FIELDS)
def test_each_credit_is_off_at_first_and_separate_from_the_conductor(field: str) -> None:
    profiles = SettingsProfileService()
    assert getattr(UserSettings(fill_missing_conductor=True), field) is False
    enabled = UserSettings(**{field: True})
    assert enabled.fill_missing_conductor is False
    assert all(getattr(enabled, other) is False for other in _FIELDS if other != field)
    document = profiles.portable_document(enabled)
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert document["settings"][field] is True
    preview = profiles.preview_document(document, UserSettings())
    assert preview.settings == enabled
    assert [change.field for change in preview.changes] == [field]


def test_profile_from_097_preserves_the_local_choices() -> None:
    profiles = SettingsProfileService()
    document = profiles.portable_document(UserSettings(fill_missing_conductor=True))
    document["schema"] = "mp3-cleaner-settings-profile-v113"
    # A v113 profile names neither these credits nor v115's alphabet settings.
    for field in (
        V0980_PROFILE_FIELDS
        | V0990_PROFILE_FIELDS
        | V09100_PROFILE_FIELDS
        | V0911_PROFILE_FIELDS
        | V0913_PROFILE_FIELDS
    ):
        del document["settings"][field]
    for selected in (False, True):
        current = UserSettings(fill_missing_orchestra=selected, fill_missing_soloists=selected)
        imported = profiles.preview_document(document, current).settings
        assert imported.fill_missing_orchestra is imported.fill_missing_soloists is selected
        assert imported.fill_missing_conductor is True
    document["settings"]["fill_missing_orchestra"] = True
    with pytest.raises(SettingsProfileError):
        profiles.preview_document(document, UserSettings())


@pytest.mark.parametrize("field", _FIELDS)
@pytest.mark.parametrize("invalid", [0, 1, "yes", None])
def test_each_credit_requires_a_boolean(field: str, invalid: object) -> None:
    settings = UserSettings()
    profiles = SettingsProfileService()
    document = profiles.portable_document(settings)
    document["settings"][field] = invalid
    with pytest.raises(ValidationError):
        UserSettings.model_validate({field: invalid})
    with pytest.raises(SettingsProfileError, match="invalid values"):
        profiles.preview_document(document, settings)
