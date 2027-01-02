"""0.8.63: settings profile v106, that release's one profile version.

JRiver Media Center's and Kodi's behaviour choices (``V0863_MEDIA_SERVERS_PROFILE_FIELDS``) and
how the Genre explorer counts (``V0863_GENRES_PROFILE_FIELDS``) and whether Apply converts an
approved MPEG Layer II file under .mp3 first (``V0863_LAYER_II_APPLY_PROFILE_FIELDS``) travel in
profiles, joined in
``V0863_PROFILE_FIELDS``. The JRiver
connection, the Kodi devices and the trusted certificates are this computer's
(``V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS``): a profile never carries them and importing one keeps
this computer's. A v105 profile (0.8.62) and a v104 profile (0.8.61) still import, and the
receiving computer keeps its own values for 0.8.63's fields. 0.8.64 exports v107; a v106
profile is every v107 field but 0.8.64's (``V0864_PROFILE_FIELDS``) and still imports.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.media_server_settings import JRiverConnection, KodiConnection
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0862_PROFILE_FIELDS,
    V0863_GENRES_PROFILE_FIELDS,
    V0863_LAYER_II_APPLY_PROFILE_FIELDS,
    V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS,
    V0863_MEDIA_SERVERS_PROFILE_FIELDS,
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

# Every 0.8.63 portable choice away from its default.
_CHOSEN = {
    "jriver_update_mode": "with_apply",
    "jriver_moved_files": "report",
    "media_server_history_copy": "weekly",
    "media_server_request_pace": 7,
    "kodi_update_mode": "with_apply",
    "kodi_scan_old_folders": False,
    "kodi_carry_history": "off",
    "kodi_rating_field": "rating",
    "kodi_clean": "never",
    "kodi_refresh_covers": False,
}
# Every Genre explorer setting away from its default.
_GENRES = {
    "genres_over_time_year": "added",
    "genres_over_time_counting": "full",
    "genres_over_time_other": "always",
    "genres_over_time_artist_names": "exact",
    "genres_over_time_plays": "highest",
}
# Apply's Layer II choice away from its default.
_LAYER_II = {"approved_layer_ii_handling": "convert_first"}
_CHOSEN = {**_CHOSEN, **_GENRES, **_LAYER_II}
# This computer's connections.
_HERE = UserSettings(
    media_server_jriver=JRiverConnection(enabled=True, url="http://127.0.0.1:52199"),
    media_server_kodi=[KodiConnection(enabled=True, url="http://127.0.0.1:8080", name="Den")],
)


def test_v106_joins_every_topic_of_0863() -> None:
    assert settings_profile._V106_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v106"
    assert PROFILE_SCHEMA != settings_profile._V106_PROFILE_SCHEMA
    assert V0863_PROFILE_FIELDS == (
        V0863_MEDIA_SERVERS_PROFILE_FIELDS
        | V0863_GENRES_PROFILE_FIELDS
        | V0863_LAYER_II_APPLY_PROFILE_FIELDS
    )
    assert set(_LAYER_II) == V0863_LAYER_II_APPLY_PROFILE_FIELDS
    assert set(_GENRES) == V0863_GENRES_PROFILE_FIELDS
    assert set(_CHOSEN) == V0863_PROFILE_FIELDS
    assert {
        "media_server_jriver",
        "media_server_kodi",
        "media_server_trusted_certificates",
    } == V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS
    assert V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS <= settings_profile._MACHINE_LOCAL_FIELDS
    assert not V0863_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS
    assert not V0863_PROFILE_FIELDS & V0862_PROFILE_FIELDS
    document = SettingsProfileService.portable_document(UserSettings(**_CHOSEN))
    assert document["schema"] == PROFILE_SCHEMA
    values = document["settings"]
    assert isinstance(values, dict)
    assert not V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS & set(values)
    for field, value in _CHOSEN.items():
        assert values[field] == value, field
    # v106's portable fields are v107's but 0.8.64's, and v105's are v106's but 0.8.63's.
    v106 = set(settings_profile._V106_PORTABLE_FIELDS)
    assert (
        v106
        == set(values)
        - V0864_PROFILE_FIELDS
        - V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        - V0910_PROFILE_FIELDS
        - V0920_PROFILE_FIELDS
        - V0940_PROFILE_FIELDS
        - V0950_PROFILE_FIELDS
        - V0960_PROFILE_FIELDS
        - V0980_PROFILE_FIELDS
        - V0990_PROFILE_FIELDS
        - V09100_PROFILE_FIELDS
        - V0911_PROFILE_FIELDS
        - V0913_PROFILE_FIELDS
    )
    assert set(settings_profile._V105_PORTABLE_FIELDS) == v106 - V0863_PROFILE_FIELDS


def test_the_choices_round_trip_and_the_connections_stay(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(UserSettings(**_CHOSEN), path)
    imported = service.preview_import(path, _HERE).settings
    for field, value in _CHOSEN.items():
        assert getattr(imported, field) == value, field
    for field in V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS:
        assert getattr(imported, field) == getattr(_HERE, field), field


def _older_document(schema: str, settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.62 (v105) or 0.8.61 (v104) exported them."""

    document = SettingsProfileService.portable_document(settings)
    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    values = document["settings"]
    assert isinstance(values, dict)
    stripped = (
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
        | V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | V0864_PROFILE_FIELDS
        | V0863_PROFILE_FIELDS
        | (V0862_PROFILE_FIELDS if schema == "v104" else frozenset())
    )
    for field in stripped:
        values.pop(field)
    return document


@pytest.mark.parametrize("schema", ["v105", "v104"])
def test_an_older_profile_imports_and_keeps_this_computers_choices(
    schema: str, tmp_path: Path
) -> None:
    here = _HERE.model_copy(update=_CHOSEN)
    path = tmp_path / f"{schema}.json"
    path.write_text(
        json.dumps(_older_document(schema, UserSettings(lyrics_write_lrc=False))), encoding="utf-8"
    )
    preview = SettingsProfileService().preview_import(path, here)
    assert preview.settings.lyrics_write_lrc is False
    for field, value in _CHOSEN.items():
        assert getattr(preview.settings, field) == value, field
    assert not any(change.field in V0863_PROFILE_FIELDS for change in preview.changes)


def test_a_v105_profile_cannot_name_a_0863_choice_and_the_current_must() -> None:
    older = _older_document("v105", UserSettings())
    values = older["settings"]
    assert isinstance(values, dict)
    values["kodi_clean"] = "never"
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(older, UserSettings())
    current = SettingsProfileService.portable_document(UserSettings())
    current_values = current["settings"]
    assert isinstance(current_values, dict)
    current_values.pop("jriver_update_mode")
    current["schema"] = "mp3-cleaner-settings-profile-v106"
    for field in (
        V0864_PROFILE_FIELDS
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
        current_values.pop(field)
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(current, UserSettings())


@pytest.mark.parametrize("field", sorted(V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS))
def test_no_profile_can_carry_a_connection(field: str) -> None:
    document = SettingsProfileService.portable_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values[field] = [] if field != "media_server_jriver" else {"enabled": False, "url": ""}
    with pytest.raises(SettingsProfileError):
        SettingsProfileService().preview_document(document, UserSettings())
