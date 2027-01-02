"""Settings profile v115 (0.9.8): artist names in your own alphabet on top of v114's credits.

A v114 profile names the orchestra and soloist choices but not the alphabet ones: importing it
keeps the receiving computer's alphabet choices. A v113 profile names neither.
"""

import pytest

from beatneat.application.settings_profile import (
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0980_ALPHABET_PROFILE_FIELDS,
    V0980_CLASSICAL_CREDITS_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

_V115 = "mp3-cleaner-settings-profile-v115"
_V114 = "mp3-cleaner-settings-profile-v114"
_V113 = "mp3-cleaner-settings-profile-v113"
_ALPHABET = UserSettings(
    artist_names_alphabet=True,
    artist_names_alphabet_languages="de, en",
    artist_names_alphabet_scripts="Latin, Cyrillic",
)
_CREDITS = {"fill_missing_orchestra": True, "fill_missing_soloists": True}


def _alphabet(settings: UserSettings) -> dict[str, object]:
    return {field: getattr(settings, field) for field in V0980_ALPHABET_PROFILE_FIELDS}


def _document(settings: UserSettings, schema: str) -> dict:
    """A profile as an older version wrote it, before 0.9.9 and 0.9.10 added their fields."""
    document = SettingsProfileService().portable_document(settings)
    document["schema"] = schema
    for field in (
        V0990_PROFILE_FIELDS | V09100_PROFILE_FIELDS | V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS
    ):
        del document["settings"][field]
    return document


def test_v115_holds_both_parts_of_098() -> None:
    assert V0980_PROFILE_FIELDS == (
        V0980_CLASSICAL_CREDITS_PROFILE_FIELDS | V0980_ALPHABET_PROFILE_FIELDS
    )
    assert not V0980_CLASSICAL_CREDITS_PROFILE_FIELDS & V0980_ALPHABET_PROFILE_FIELDS
    profiles = SettingsProfileService()
    enabled = _ALPHABET.model_copy(update=_CREDITS)
    document = _document(enabled, _V115)
    assert set(V0980_PROFILE_FIELDS) <= set(document["settings"])
    preview = profiles.preview_document(document, UserSettings())
    assert preview.settings == enabled
    assert {change.field for change in preview.changes} == V0980_PROFILE_FIELDS


@pytest.mark.parametrize("current", [UserSettings(), _ALPHABET])
def test_profile_from_v114_keeps_the_local_alphabet_and_brings_the_credits(
    current: UserSettings,
) -> None:
    profiles = SettingsProfileService()
    document = _document(UserSettings(**_CREDITS), _V114)
    for field in V0980_ALPHABET_PROFILE_FIELDS:
        del document["settings"][field]
    imported = profiles.preview_document(document, current).settings
    assert _alphabet(imported) == _alphabet(current)
    assert imported.fill_missing_orchestra is imported.fill_missing_soloists is True


def test_v114_profile_must_name_the_credits_and_not_the_alphabet() -> None:
    profiles = SettingsProfileService()
    with_alphabet = _document(_ALPHABET, _V114)
    with pytest.raises(SettingsProfileError):
        profiles.preview_document(with_alphabet, UserSettings())
    without_credits = _document(UserSettings(), _V114)
    for field in V0980_PROFILE_FIELDS:
        del without_credits["settings"][field]
    with pytest.raises(SettingsProfileError):
        profiles.preview_document(without_credits, UserSettings())


def test_profile_from_v113_keeps_every_local_098_choice() -> None:
    profiles = SettingsProfileService()
    document = _document(UserSettings(fill_missing_conductor=True), _V113)
    for field in V0980_PROFILE_FIELDS:
        del document["settings"][field]
    current = _ALPHABET.model_copy(update=_CREDITS)
    imported = profiles.preview_document(document, current).settings
    assert _alphabet(imported) == _alphabet(current)
    assert imported.fill_missing_orchestra is imported.fill_missing_soloists is True
    assert imported.fill_missing_conductor is True
