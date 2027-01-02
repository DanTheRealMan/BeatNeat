"""0.8.62: "When you close the window during a server job" travels in settings profiles.

The field is portable (``V0862_JOB_CONTROLS_PROFILE_FIELDS``, joined in ``V0862_PROFILE_FIELDS``)
and v105 (0.8.62's one profile version) and later export it. A v104 profile 0.8.61 wrote
(without it) still imports: the receiving computer keeps its own value. An older profile can't
name it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0862_JOB_CONTROLS_PROFILE_FIELDS,
    V0862_PROFILE_FIELDS,
    V0863_PROFILE_FIELDS,
    V0864_PROFILE_FIELDS,
    V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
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
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

_CHOSEN = UserSettings(server_job_on_window_close="pause")


def test_the_field_is_portable_and_exported() -> None:
    assert frozenset({"server_job_on_window_close"}) == V0862_JOB_CONTROLS_PROFILE_FIELDS
    assert V0862_JOB_CONTROLS_PROFILE_FIELDS <= V0862_PROFILE_FIELDS
    assert not V0862_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS
    assert not V0862_PROFILE_FIELDS & settings_profile.V0861_PROFILE_FIELDS
    document = SettingsProfileService.portable_document(_CHOSEN)
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["server_job_on_window_close"] == "pause"


def test_it_round_trips(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(_CHOSEN, path)
    imported = service.preview_import(path, UserSettings()).settings
    assert imported.server_job_on_window_close == "pause"


def _v104_document(settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.61 exported them: v104, without 0.8.62's fields."""

    document = SettingsProfileService.portable_document(settings)
    document["schema"] = "mp3-cleaner-settings-profile-v104"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in (
        V0862_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0910_PROFILE_FIELDS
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
        values.pop(field)
    return document


def test_a_v104_profile_from_0861_imports_and_keeps_this_computers_choice() -> None:
    profile = UserSettings(lyrics_write_lrc=False)
    preview = SettingsProfileService().preview_document(_v104_document(profile), _CHOSEN)
    assert preview.settings.lyrics_write_lrc is False
    assert preview.settings.server_job_on_window_close == "pause"
    assert not any(change.field in V0862_PROFILE_FIELDS for change in preview.changes)


def test_a_v103_profile_cannot_name_it() -> None:
    document = SettingsProfileService.portable_document(UserSettings())
    document["schema"] = "mp3-cleaner-settings-profile-v103"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in settings_profile.V0861_PROFILE_FIELDS:
        values.pop(field)
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(document, UserSettings())
