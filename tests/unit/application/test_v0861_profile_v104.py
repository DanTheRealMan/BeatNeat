"""0.8.61: settings profile v104, the release's one profile version.

v104 exports every portable field 0.8.61 adds (``V0861_PROFILE_FIELDS``, one set per topic). A
v103 profile (0.8.60) or a v102 one (0.8.59) names none of them: it still imports, and the
receiving computer keeps its own values for them. None of them is machine-local or a display
preference.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0861_AAC_GAIN_PROFILE_FIELDS,
    V0861_ANALYTICS_FILTERS_PROFILE_FIELDS,
    V0861_BACK_FORWARD_PROFILE_FIELDS,
    V0861_FORMAT_TAGS_PROFILE_FIELDS,
    V0861_MISSING_ALBUMS_PROFILE_FIELDS,
    V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS,
    V0861_PLAYLIST_INDEX_PROFILE_FIELDS,
    V0861_PROFILE_FIELDS,
    V0861_REPAIR_ON_APPLY_PROFILE_FIELDS,
    V0861_STUCK_APPLY_PROFILE_FIELDS,
    V0861_VIDEO_DUPLICATES_PROFILE_FIELDS,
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

# Every 0.8.61 field away from its default, so an import that kept or lost a value shows.
_CHOSEN = UserSettings(
    missing_albums_types="all",
    missing_albums_official_only=False,
    missing_albums_title_match=False,
    audio_leveling_aac_gain="tags_only",
    wav_riff_info_tags=False,
    wav_riff_info_text="utf8",
    wav_processing="tag_in_place",
    musicbrainz_recheck_age="30_days",
    navigation_history_scope="workspaces",
    analytics_chart_click="select",
    duplicate_copies_video_tracks="include",
    approved_damage_handling="skip",
    apply_checks_stall_minutes=12,
    playlist_index_enabled=False,
    playlist_index_full_listing_days=30,
)


def test_v104_joins_every_topic_and_exports_them() -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert V0861_PROFILE_FIELDS == (
        V0861_MISSING_ALBUMS_PROFILE_FIELDS
        | V0861_AAC_GAIN_PROFILE_FIELDS
        | V0861_FORMAT_TAGS_PROFILE_FIELDS
        | V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS
        | V0861_BACK_FORWARD_PROFILE_FIELDS
        | V0861_ANALYTICS_FILTERS_PROFILE_FIELDS
        | V0861_VIDEO_DUPLICATES_PROFILE_FIELDS
        | V0861_REPAIR_ON_APPLY_PROFILE_FIELDS
        | V0861_STUCK_APPLY_PROFILE_FIELDS
        | V0861_PLAYLIST_INDEX_PROFILE_FIELDS
    )
    assert {
        "missing_albums_types",
        "missing_albums_official_only",
        "missing_albums_title_match",
        "audio_leveling_aac_gain",
        "wav_riff_info_tags",
        "wav_riff_info_text",
        "wav_processing",
        "musicbrainz_recheck_age",
        "navigation_history_scope",
        "analytics_chart_click",
        "duplicate_copies_video_tracks",
        "approved_damage_handling",
        "apply_checks_stall_minutes",
        "playlist_index_enabled",
        "playlist_index_full_listing_days",
    } == V0861_PROFILE_FIELDS
    document = SettingsProfileService.portable_document(_CHOSEN)
    assert document["schema"] == PROFILE_SCHEMA
    assert set(document["settings"]) >= V0861_PROFILE_FIELDS
    assert document["settings"]["musicbrainz_recheck_age"] == "30_days"
    assert document["settings"]["navigation_history_scope"] == "workspaces"
    assert document["settings"]["analytics_chart_click"] == "select"
    # None of 0.8.61's fields is machine-local or a display preference, and none is 0.8.59's or
    # 0.8.60's.
    assert not V0861_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS
    assert not V0861_PROFILE_FIELDS & settings_profile.V0859_PROFILE_FIELDS
    assert not V0861_PROFILE_FIELDS & settings_profile.V0860_PROFILE_FIELDS


def test_a_v104_profile_round_trips_its_new_fields(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(_CHOSEN, path)
    imported = service.preview_import(path, UserSettings()).settings
    for field in V0861_PROFILE_FIELDS:
        assert getattr(imported, field) == getattr(_CHOSEN, field), field


def _v103_document(settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.60 exported it: v103, without any field 0.8.61 adds (nor the
    plugin settings 0.8.62 builds beside v104)."""

    document = SettingsProfileService.portable_document(settings)
    document["schema"] = "mp3-cleaner-settings-profile-v103"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in (
        V0861_PROFILE_FIELDS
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


def _v102_document(settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.59 exported it: v102, without any field 0.8.60 or 0.8.61 adds."""

    document = _v103_document(settings)
    document["schema"] = "mp3-cleaner-settings-profile-v102"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in settings_profile.V0860_PROFILE_FIELDS:
        values.pop(field)
    return document


def test_a_v103_profile_imports_and_keeps_this_computers_new_values() -> None:
    service = SettingsProfileService()
    profile = UserSettings(
        lyrics_write_lrc=False,
        library_container_folders="Bucket",
        playlist_files_follow_changes=False,
    )
    preview = service.preview_document(_v103_document(profile), _CHOSEN)
    # The fields v103 holds come from the profile, 0.8.59's and 0.8.60's included...
    assert preview.settings.lyrics_write_lrc is False
    assert preview.settings.library_container_folders == "Bucket"
    assert preview.settings.playlist_files_follow_changes is False
    # ...and every field 0.8.61 adds keeps this computer's value (never the default).
    for field in V0861_PROFILE_FIELDS:
        assert getattr(preview.settings, field) == getattr(_CHOSEN, field), field
    assert not any(change.field in V0861_PROFILE_FIELDS for change in preview.changes)


def test_a_v103_profile_cannot_name_a_v104_field() -> None:
    document = _v103_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values["musicbrainz_recheck_age"] = "30_days"
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(document, UserSettings())


def test_a_v102_profile_imports_and_keeps_this_computers_new_values() -> None:
    service = SettingsProfileService()
    profile = UserSettings(lyrics_write_lrc=False, library_container_folders="Bucket")
    preview = service.preview_document(_v102_document(profile), _CHOSEN)
    # The fields v102 holds come from the profile, 0.8.59's included...
    assert preview.settings.lyrics_write_lrc is False
    assert preview.settings.library_container_folders == "Bucket"
    # ...and every field 0.8.61 adds keeps this computer's value (never the default).
    for field in V0861_PROFILE_FIELDS:
        assert getattr(preview.settings, field) == getattr(_CHOSEN, field), field
    assert not any(change.field in V0861_PROFILE_FIELDS for change in preview.changes)


def test_a_v102_profile_cannot_name_a_v104_field() -> None:
    service = SettingsProfileService()
    document = _v102_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values["musicbrainz_recheck_age"] = "30_days"
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_document(document, UserSettings())


def test_a_v104_profile_must_name_every_v104_field() -> None:
    service = SettingsProfileService()
    document = SettingsProfileService.portable_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values.pop("wav_processing")
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_document(document, UserSettings())


def test_a_v103_profile_written_by_0860_reads_from_a_file(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "v103.json"
    path.write_text(json.dumps(_v103_document(UserSettings())), encoding="utf-8")
    kept = service.preview_import(path, _CHOSEN).settings
    assert kept.audio_leveling_aac_gain == "tags_only"
    assert kept.wav_processing == "tag_in_place"
