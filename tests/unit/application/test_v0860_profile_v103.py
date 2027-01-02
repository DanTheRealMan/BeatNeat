"""0.8.60: settings profile v103, the release's one profile version.

v103 exports every portable field 0.8.60 adds (``V0860_PROFILE_FIELDS``, one set per topic). A
v102 profile (0.8.59) names none of them: it still imports, and the receiving computer keeps its
own values for them. Display preferences and machine-local settings never travel. 0.8.61 raised
the export to v104 (``test_v0861_profile_v104``); the current export still carries every 0.8.60
field.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0860_LOCAL_DISPLAY_FIELDS,
    V0860_MACHINE_LOCAL_FIELDS,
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

_CHANGED = {
    "library_recent_changes_days": 14,
    "library_recent_changes_include_outside": True,
    "playlist_files_follow_changes": False,
    "plex_playlist_repeat_write_enabled": True,
    "wikidata_release_corroboration_enabled": False,
    "artwork_show_posters_enabled": True,
}


def test_v103_joins_every_topic_and_exports_them() -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {
        "library_recent_changes_days",
        "library_recent_changes_include_outside",
        "playlist_files_follow_changes",
        "plex_playlist_repeat_keep",
        "plex_playlist_repeat_write_enabled",
        "wikidata_release_corroboration_enabled",
        "artwork_show_posters_enabled",
    } == V0860_PROFILE_FIELDS
    document = SettingsProfileService.portable_document(UserSettings(**_CHANGED))  # type: ignore[arg-type]
    assert document["schema"] == PROFILE_SCHEMA
    values = document["settings"]
    assert isinstance(values, dict)
    assert set(values) >= V0860_PROFILE_FIELDS
    assert {field: values[field] for field in _CHANGED} == _CHANGED
    # None of 0.8.60's portable fields is machine-local or a display preference.
    assert not V0860_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS


def test_v103_keeps_its_display_and_machine_local_settings_on_this_computer() -> None:
    assert {
        "library_track_details_open",
        "library_track_cover_thumbnails",
    } == V0860_LOCAL_DISPLAY_FIELDS
    assert {
        "installer_download_retention_days",
        "commercial_recognition",
        "commercial_recognition_invoice_microunits",
        "commercial_recognition_spending_limit_microunits",
        "genre_lastfm_tags",
    } == V0860_MACHINE_LOCAL_FIELDS
    local = V0860_LOCAL_DISPLAY_FIELDS | V0860_MACHINE_LOCAL_FIELDS
    assert local <= settings_profile._MACHINE_LOCAL_FIELDS
    document = SettingsProfileService.portable_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    assert not local & set(values)
    # The published preserved_on_import list stays v101's and v102's.
    assert not local & set(document["preserved_on_import"])  # type: ignore[arg-type]
    current = UserSettings(
        library_track_details_open=False,
        installer_download_retention_days=7,
        genre_lastfm_tags=True,
    )
    preview = SettingsProfileService().preview_document(document, current)
    assert preview.settings.library_track_details_open is False
    assert preview.settings.installer_download_retention_days == 7
    assert preview.settings.genre_lastfm_tags is True
    assert local <= set(preview.preserved_local_fields)


def test_a_v103_profile_round_trips_its_new_fields(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(UserSettings(**_CHANGED), path)  # type: ignore[arg-type]
    imported = service.preview_import(path, UserSettings()).settings
    assert {field: getattr(imported, field) for field in _CHANGED} == _CHANGED


def _v102_document(settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.59 exported it: v102, without any field 0.8.60 or later adds."""

    document = SettingsProfileService.portable_document(settings)
    document["schema"] = "mp3-cleaner-settings-profile-v102"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in (
        V0860_PROFILE_FIELDS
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
        values.pop(field)
    return document


def test_a_v102_profile_imports_and_keeps_this_computers_new_values() -> None:
    service = SettingsProfileService()
    current = UserSettings(**_CHANGED, lyrics_write_lrc=False)  # type: ignore[arg-type]
    profile = UserSettings(lyrics_write_lrc=True)
    preview = service.preview_document(_v102_document(profile), current)
    # The fields v102 holds come from the profile...
    assert preview.settings.lyrics_write_lrc is True
    # ...and every field 0.8.60 adds keeps this computer's value (never the default).
    for field in V0860_PROFILE_FIELDS:
        assert getattr(preview.settings, field) == getattr(current, field), field
    assert not any(change.field in V0860_PROFILE_FIELDS for change in preview.changes)


def test_a_v102_profile_cannot_name_a_v103_field() -> None:
    document = _v102_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values["playlist_files_follow_changes"] = False
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(document, UserSettings())


def test_a_v103_profile_must_name_every_v103_field() -> None:
    document = SettingsProfileService.portable_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values.pop("artwork_show_posters_enabled")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(document, UserSettings())


def test_a_v102_profile_written_by_0859_reads_from_a_file(tmp_path: Path) -> None:
    path = tmp_path / "v102.json"
    path.write_text(json.dumps(_v102_document(UserSettings())), encoding="utf-8")
    current = UserSettings(library_recent_changes_days=21)
    imported = SettingsProfileService().preview_import(path, current).settings
    assert imported.library_recent_changes_days == 21
