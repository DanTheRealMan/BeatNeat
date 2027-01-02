"""Settings profile v110: a path template may hold parts that 0.9.1 does not know (0.9.2)."""

from __future__ import annotations

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V09100_PROFILE_FIELDS,
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    V0920_PROFILE_FIELDS,
    V0940_PROFILE_FIELDS,
    V0950_PROFILE_FIELDS,
    V0960_PROFILE_FIELDS,
    V0980_PROFILE_FIELDS,
    V0990_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

YEAR_PATTERN = "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3"


def test_a_pattern_with_the_year_travels_with_a_profile_0_9_1_refuses() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings(naming_template=YEAR_PATTERN))
    # 0.9.1 takes a profile up to v109 and refuses this one as a whole.
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    imported = service.preview_document(document, UserSettings())
    assert imported.settings.naming_template == YEAR_PATTERN
    assert [change.field for change in imported.changes] == ["naming_template"]


def test_a_profile_from_0_9_1_still_imports() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings(naming_template="{artist} - {title}.mp3"))
    document["schema"] = "mp3-cleaner-settings-profile-v109"
    for field in (
        V0920_PROFILE_FIELDS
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
    assert set(document["settings"]) == set(settings_profile._V109_PORTABLE_FIELDS)
    imported = service.preview_document(document, UserSettings()).settings
    assert imported.naming_template == "{artist} - {title}.mp3"


@pytest.mark.parametrize(
    ("pattern", "words"),
    [
        ("{album}/{mood} - {title}.mp3", "no part named {mood}"),
        ("{album}/{year}/{title}.mp3", "can be missing"),
        ("{album/{title}.mp3", "missing its other half"),
    ],
)
def test_a_profile_with_a_pattern_that_does_not_work_is_refused(pattern: str, words: str) -> None:
    """Such as one a later BeatNeat wrote with a part this one does not know."""

    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["settings"]["naming_template"] = pattern
    with pytest.raises(SettingsProfileError, match="does not work in this BeatNeat") as refused:
        service.preview_document(document, UserSettings())
    assert words in str(refused.value)
    # The same pattern saved here before: the profile changes nothing about it.
    service.preview_document(document, UserSettings(naming_template=pattern))
