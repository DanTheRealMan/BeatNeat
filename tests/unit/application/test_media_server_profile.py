"""Media server connections stay on the machine when settings profiles travel."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application.settings_profile import (
    LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS,
    MOOD_MACHINE_LOCAL_FIELDS,
    PROFILE_SCHEMA,
    V0848MS_MACHINE_LOCAL_FIELDS,
    V0849TK_PROFILE_FIELDS,
    V0850PN_PROFILE_FIELDS,
    V0851SS_PROFILE_FIELDS,
    V0852_HOME_PROFILE_FIELDS,
    V0852_TOOLS_PROFILE_FIELDS,
    V0853_PROFILE_FIELDS,
    V0854_MACHINE_LOCAL_FIELDS,
    V0854_PROFILE_FIELDS,
    V0856_PROFILE_FIELDS,
    V0858_PROFILE_FIELDS,
    V0859_PROFILE_FIELDS,
    V0860_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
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

_LOCAL_FIELDS = {
    "media_server_jellyfin",
    "media_server_emby",
    "media_server_navidrome",
    "media_server_lidarr",
}


def _configured() -> UserSettings:
    return UserSettings.model_validate(
        {
            "media_server_jellyfin": {
                "enabled": True,
                "url": "https://jellyfin.example.invalid",
                "mappings": [{"local_root": "/fixture/music", "server_root": "/audio/music"}],
            },
            "media_server_emby": {"enabled": True, "url": "https://emby.example.invalid"},
            "media_server_navidrome": {
                "enabled": True,
                "url": "https://navidrome.example.invalid",
                "username": "scan account",
                "mappings": [
                    {"local_root": "/fixture/music", "library_id": 37, "server_folder": "Jazz"}
                ],
            },
            "media_server_lidarr": {"enabled": True, "url": "https://lidarr.example.invalid"},
        }
    )


def test_v94_records_only_names_of_machine_local_server_settings(tmp_path: Path) -> None:
    current = _configured()
    path = tmp_path / "portable.json"
    profiles = SettingsProfileService()

    profiles.export(current, path)

    raw = path.read_text(encoding="utf-8")
    saved = json.loads(raw)
    assert PROFILE_SCHEMA == saved["schema"] == "mp3-cleaner-settings-profile-v119"
    assert V0848MS_MACHINE_LOCAL_FIELDS == _LOCAL_FIELDS
    assert not _LOCAL_FIELDS.intersection(saved["settings"])
    assert set(saved["preserved_on_import"]) >= _LOCAL_FIELDS
    assert ".example.invalid" not in raw
    assert "/fixture/music" not in raw
    assert "scan account" not in raw

    preview = profiles.preview_import(path, UserSettings())
    assert preview.settings == UserSettings()
    assert set(preview.preserved_local_fields) >= _LOCAL_FIELDS


def test_saved_v92_fields_remain_compatible_without_changing_server_settings(
    tmp_path: Path,
) -> None:
    profiles = SettingsProfileService()
    path = tmp_path / "earlier.json"
    profiles.export(UserSettings(theme="light"), path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["schema"] = "mp3-cleaner-settings-profile-v92"
    for field in (
        V0849TK_PROFILE_FIELDS
        | V0850PN_PROFILE_FIELDS
        | V0851SS_PROFILE_FIELDS
        | V0852_HOME_PROFILE_FIELDS
        | V0852_TOOLS_PROFILE_FIELDS
        | V0853_PROFILE_FIELDS
        | V0854_PROFILE_FIELDS
        | V0856_PROFILE_FIELDS
        | V0858_PROFILE_FIELDS
        | V0859_PROFILE_FIELDS
        | V0860_PROFILE_FIELDS
        | V0861_PROFILE_FIELDS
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
        saved["settings"].pop(field)
    saved["preserved_on_import"] = sorted(
        set(saved["preserved_on_import"])
        - _LOCAL_FIELDS
        - MOOD_MACHINE_LOCAL_FIELDS
        - LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        - V0854_MACHINE_LOCAL_FIELDS
    )
    path.write_text(json.dumps(saved), encoding="utf-8")

    current = _configured()
    preview = profiles.preview_import(path, current)

    assert preview.settings.theme == "light"
    for field in _LOCAL_FIELDS:
        assert getattr(preview.settings, field) == getattr(current, field)


@pytest.mark.parametrize("schema", ("mp3-cleaner-settings-profile-v92", PROFILE_SCHEMA))
def test_profile_rejects_connection_values_even_if_every_portable_field_is_present(
    tmp_path: Path, schema: str
) -> None:
    profiles = SettingsProfileService()
    path = tmp_path / "spoofed.json"
    profiles.export(UserSettings(), path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["schema"] = schema
    if schema != PROFILE_SCHEMA:
        for field in (
            V0849TK_PROFILE_FIELDS
            | V0850PN_PROFILE_FIELDS
            | V0851SS_PROFILE_FIELDS
            | V0852_HOME_PROFILE_FIELDS
            | V0852_TOOLS_PROFILE_FIELDS
            | V0853_PROFILE_FIELDS
            | V0854_PROFILE_FIELDS
            | V0856_PROFILE_FIELDS
            | V0858_PROFILE_FIELDS
            | V0859_PROFILE_FIELDS
            | V0860_PROFILE_FIELDS
            | V0861_PROFILE_FIELDS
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
            saved["settings"].pop(field)
    saved["settings"]["media_server_lidarr"] = {
        "enabled": True,
        "url": "https://other.example.invalid",
    }
    path.write_text(json.dumps(saved), encoding="utf-8")

    with pytest.raises(SettingsProfileError, match="field set"):
        profiles.preview_import(path, _configured())
