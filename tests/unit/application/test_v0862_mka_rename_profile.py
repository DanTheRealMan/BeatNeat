"""0.8.62: ``matroska_rename_to_mka`` travels with settings profiles; an older profile keeps the
receiving value.

The setting is in ``V0862_MKA_RENAME_PROFILE_FIELDS``, joined into ``V0862_PROFILE_FIELDS``
beside the Matroska tag setting and exported by v105 (0.8.62's one profile version) and later.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0862_MATROSKA_TAGS_PROFILE_FIELDS,
    V0862_MKA_RENAME_PROFILE_FIELDS,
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

_CHOSEN = UserSettings(matroska_rename_to_mka=True)


def test_the_setting_defaults_off_and_is_staged_for_the_release() -> None:
    assert UserSettings().matroska_rename_to_mka is False
    with pytest.raises(ValueError):
        UserSettings(matroska_rename_to_mka="sometimes")  # type: ignore[arg-type]
    assert {"matroska_rename_to_mka"} == V0862_MKA_RENAME_PROFILE_FIELDS
    assert (V0862_MATROSKA_TAGS_PROFILE_FIELDS | V0862_MKA_RENAME_PROFILE_FIELDS) <= (
        V0862_PROFILE_FIELDS
    )
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert not V0862_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS
    assert not V0862_PROFILE_FIELDS & settings_profile.V0861_PROFILE_FIELDS


def test_the_setting_exports_and_imports(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(_CHOSEN, path)
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["schema"] == PROFILE_SCHEMA
    assert content["settings"]["matroska_rename_to_mka"] is True
    assert service.preview_import(path, UserSettings()).settings.matroska_rename_to_mka is True


def test_an_older_profile_keeps_the_receiving_value() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    document["schema"] = "mp3-cleaner-settings-profile-v103"
    for field in (
        settings_profile.V0861_PROFILE_FIELDS
        | V0862_PROFILE_FIELDS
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
        document["settings"].pop(field)
    kept = service.preview_document(document, _CHOSEN).settings
    assert kept.matroska_rename_to_mka is True
    # A v103 profile that names the new setting is refused.
    document["settings"]["matroska_rename_to_mka"] = False
    with pytest.raises(SettingsProfileError):
        service.preview_document(document, UserSettings())
