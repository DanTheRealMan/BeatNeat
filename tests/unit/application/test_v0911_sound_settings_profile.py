"""The settings of the Sound workshop: what travels with a profile and what never does (0.9.11)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0911_PROFILE_FIELDS,
    V0911_SOUND_MACHINE_LOCAL_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

_CHOSEN = {"duplicate_copies_sound_workshop": "like_any_other", "sound_lossy_source_bits": 24}
_HERE = {
    "sound_enhanced_may_replace": True,
    "sound_new_songs": "copies",
    "sound_new_songs_folder": "D:\\Phone",
    "sound_new_songs_recipe": "a1",
}


def test_nothing_happens_by_itself_until_it_is_chosen() -> None:
    settings = UserSettings()
    assert settings.duplicate_copies_sound_workshop == "leave_alone"
    assert settings.sound_lossy_source_bits == 16
    assert settings.sound_new_songs == "no"
    assert (settings.sound_new_songs_recipe, settings.sound_new_songs_folder) == ("", "")
    assert settings.sound_enhanced_may_replace is False


def test_the_choices_about_files_travel_with_a_profile() -> None:
    service = SettingsProfileService()
    assert set(_CHOSEN) <= V0911_PROFILE_FIELDS
    chosen = UserSettings.model_validate(_CHOSEN)
    document = service.portable_document(chosen)
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v118"
    preview = service.preview_document(document, UserSettings())
    assert preview.settings == chosen
    assert {change.field for change in preview.changes} == set(_CHOSEN)


def test_what_writes_by_itself_stays_on_its_computer() -> None:
    service = SettingsProfileService()
    here = UserSettings.model_validate(_HERE)
    assert set(_HERE) == V0911_SOUND_MACHINE_LOCAL_FIELDS
    document = service.portable_document(here)
    assert not set(_HERE) & set(document["settings"])
    # Another computer's profile neither switches it on nor off.
    assert service.preview_document(document, UserSettings()).settings == UserSettings()
    plain = service.portable_document(UserSettings())
    assert service.preview_document(plain, here).settings == here
    plain["settings"]["sound_enhanced_may_replace"] = True
    with pytest.raises(SettingsProfileError):
        service.preview_document(plain, UserSettings())


def test_an_older_profile_keeps_this_computers_values() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["schema"] = "mp3-cleaner-settings-profile-v117"
    for field in V0911_PROFILE_FIELDS:
        del document["settings"][field]
    assert set(document["settings"]) == set(settings_profile._V117_PORTABLE_FIELDS)
    current = UserSettings.model_validate(_CHOSEN)
    assert service.preview_document(document, current).settings == current


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sound_lossy_source_bits", 20),
        ("sound_new_songs", "everywhere"),
        ("duplicate_copies_sound_workshop", "remove"),
    ],
)
def test_other_values_are_refused(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        UserSettings.model_validate({field: value})
