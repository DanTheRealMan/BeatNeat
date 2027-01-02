"""Settings profile v109: what Trim song starts and ends looks for (0.9.1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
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

_CHOSEN = {
    "audio_trim_silence_seconds": 5.0,
    "audio_trim_keep_seconds": 1.0,
    "audio_trim_silence_level_db": -55,
}


def test_the_trim_settings_travel_with_a_profile() -> None:
    service = SettingsProfileService()
    assert set(_CHOSEN) <= V0910_PROFILE_FIELDS
    document = service.portable_document(UserSettings(**_CHOSEN))  # type: ignore[arg-type]
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    imported = service.preview_document(document, UserSettings()).settings
    assert {field: getattr(imported, field) for field in _CHOSEN} == _CHOSEN


def test_an_older_profile_keeps_this_computers_values() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["schema"] = "mp3-cleaner-settings-profile-v108"
    for field in (
        V0910_PROFILE_FIELDS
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
    assert set(document["settings"]) == set(settings_profile._V108_PORTABLE_FIELDS)
    current = UserSettings(**_CHOSEN)  # type: ignore[arg-type]
    kept = service.preview_document(document, current).settings
    assert {field: getattr(kept, field) for field in _CHOSEN} == _CHOSEN


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("audio_trim_silence_seconds", 0.5),
        ("audio_trim_keep_seconds", -1),
        ("audio_trim_silence_level_db", -20),
    ],
)
def test_values_that_would_cut_music_are_refused(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        UserSettings(**{field: value})  # type: ignore[arg-type]
