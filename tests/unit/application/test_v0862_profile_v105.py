"""0.8.62: settings profile v105, that release's one profile version.

Review in a browser and Apply from browser Review add twelve settings, every one of them this
computer's (``V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS``): a profile never carries them, so it
can neither turn the browser on nor grant it decisions, job controls or Apply, and importing one
keeps this computer's values. v105's one portable field is what closing the window does to a
server job (``V0862_JOB_CONTROLS_PROFILE_FIELDS``; browser Review's portable set is empty). A v104
profile (0.8.61) holds every other portable field and still imports. 0.8.63 exports v106; a v105
profile is every v106 field but 0.8.63's (``V0863_PROFILE_FIELDS``) and still imports; v106
is every v107 field but 0.8.64's (``V0864_PROFILE_FIELDS``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS,
    V0862_BROWSER_REVIEW_PROFILE_FIELDS,
    V0862_JOB_CONTROLS_PROFILE_FIELDS,
    V0862_MACHINE_LOCAL_FIELDS,
    V0862_MATROSKA_TAGS_PROFILE_FIELDS,
    V0862_MKA_RENAME_PROFILE_FIELDS,
    V0862_PLUGINS_MACHINE_LOCAL_FIELDS,
    V0862_PLUGINS_PROFILE_FIELDS,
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

# Every browser Review setting away from its default, as this computer has them.
_HERE = UserSettings(
    browser_review_mode="decisions",
    browser_review_port=8770,
    browser_review_session_hours=6,
    browser_review_idle_minutes=30,
    browser_review_job_controls=True,
    browser_review_single_key_shortcuts=False,
    browser_review_cover_thumbnails=False,
    browser_review_full_paths=True,
    browser_review_apply_enabled=True,
    browser_review_apply_verification="desktop",
    browser_review_apply_preview_minutes=20,
    browser_review_apply_verified_minutes=10,
)


def test_v105_joins_every_topic_of_0862() -> None:
    assert settings_profile._V105_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v105"
    assert PROFILE_SCHEMA != settings_profile._V105_PROFILE_SCHEMA
    assert frozenset() == V0862_BROWSER_REVIEW_PROFILE_FIELDS
    assert V0862_PROFILE_FIELDS == (
        V0862_BROWSER_REVIEW_PROFILE_FIELDS
        | V0862_JOB_CONTROLS_PROFILE_FIELDS
        | V0862_PLUGINS_PROFILE_FIELDS
        | V0862_MATROSKA_TAGS_PROFILE_FIELDS
        | V0862_MKA_RENAME_PROFILE_FIELDS
    )
    assert frozenset({"server_job_on_window_close"}) == V0862_JOB_CONTROLS_PROFILE_FIELDS
    # The plugins' proposal limits, removal choice and Deep Research choice travel; whether
    # plugins may run, their folder and their resources stay on this computer.
    assert {
        "plugin_proposals_per_run",
        "plugin_proposals_per_day",
        "plugin_removal_proposals",
        "plugin_evidence_in_deep_research",
    } == V0862_PLUGINS_PROFILE_FIELDS
    assert "plugins_allowed" in V0862_PLUGINS_MACHINE_LOCAL_FIELDS
    assert V0862_MACHINE_LOCAL_FIELDS == (
        V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS | V0862_PLUGINS_MACHINE_LOCAL_FIELDS
    )
    assert not V0862_PROFILE_FIELDS & V0862_MACHINE_LOCAL_FIELDS
    assert {
        "browser_review_mode",
        "browser_review_port",
        "browser_review_session_hours",
        "browser_review_idle_minutes",
        "browser_review_job_controls",
        "browser_review_single_key_shortcuts",
        "browser_review_cover_thumbnails",
        "browser_review_full_paths",
        "browser_review_apply_enabled",
        "browser_review_apply_verification",
        "browser_review_apply_preview_minutes",
        "browser_review_apply_verified_minutes",
    } == V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS
    assert V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS <= settings_profile._MACHINE_LOCAL_FIELDS
    document = SettingsProfileService.portable_document(_HERE)
    assert document["schema"] == PROFILE_SCHEMA
    values = document["settings"]
    assert isinstance(values, dict)
    assert not V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS & set(values)
    assert set(values) >= V0862_PROFILE_FIELDS
    # v105's portable fields are v106's but 0.8.63's, and v104's are v105's but 0.8.62's.
    v105 = set(settings_profile._V105_PORTABLE_FIELDS)
    assert (
        v105
        == set(values)
        - V0863_PROFILE_FIELDS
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
    assert set(settings_profile._V104_PORTABLE_FIELDS) == v105 - V0862_PROFILE_FIELDS


def test_a_profile_keeps_this_computers_browser_settings(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "profile.json"
    service.export(UserSettings(lyrics_write_lrc=False), path)
    imported = service.preview_import(path, _HERE).settings
    assert imported.lyrics_write_lrc is False
    for field in V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS:
        assert getattr(imported, field) == getattr(_HERE, field), field


def _v105_document(settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.62 exported it: v105, without 0.8.63's portable fields."""

    document = SettingsProfileService.portable_document(settings)
    document["schema"] = "mp3-cleaner-settings-profile-v105"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in (
        V0863_PROFILE_FIELDS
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


def _v104_document(settings: UserSettings) -> dict[str, object]:
    """``settings`` as 0.8.61 exported it: v104, without 0.8.62's or 0.8.63's portable fields."""

    document = _v105_document(settings)
    document["schema"] = "mp3-cleaner-settings-profile-v104"
    values = document["settings"]
    assert isinstance(values, dict)
    for field in V0862_PROFILE_FIELDS:
        values.pop(field)
    return document


def test_a_v105_profile_imports_with_its_closing_setting(tmp_path: Path) -> None:
    service = SettingsProfileService()
    profile = UserSettings(lyrics_write_lrc=False, server_job_on_window_close="pause")
    path = tmp_path / "v105.json"
    path.write_text(json.dumps(_v105_document(profile)), encoding="utf-8")
    preview = service.preview_import(path, _HERE)
    assert preview.settings.lyrics_write_lrc is False
    assert preview.settings.server_job_on_window_close == "pause"
    for field in V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS:
        assert getattr(preview.settings, field) == getattr(_HERE, field), field


def test_a_v104_profile_imports_and_keeps_this_computers_browser_settings(
    tmp_path: Path,
) -> None:
    service = SettingsProfileService()
    profile = UserSettings(lyrics_write_lrc=False, musicbrainz_recheck_age="30_days")
    path = tmp_path / "v104.json"
    path.write_text(json.dumps(_v104_document(profile)), encoding="utf-8")
    preview = service.preview_import(path, _HERE)
    assert preview.settings.lyrics_write_lrc is False
    assert preview.settings.musicbrainz_recheck_age == "30_days"
    for field in V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS:
        assert getattr(preview.settings, field) == getattr(_HERE, field), field
    assert not any(
        change.field in V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS for change in preview.changes
    )


@pytest.mark.parametrize("schema", ["current", "v105", "v104"])
def test_no_profile_can_carry_a_browser_review_setting(schema: str) -> None:
    document = (
        _v104_document(UserSettings())
        if schema == "v104"
        else _v105_document(UserSettings())
        if schema == "v105"
        else SettingsProfileService.portable_document(UserSettings())
    )
    values = document["settings"]
    assert isinstance(values, dict)
    values["browser_review_apply_enabled"] = True
    with pytest.raises(SettingsProfileError):
        SettingsProfileService().preview_document(document, UserSettings())


def test_a_v104_profile_cannot_name_the_closing_setting_and_v105_must() -> None:
    document = _v104_document(UserSettings())
    values = document["settings"]
    assert isinstance(values, dict)
    values["server_job_on_window_close"] = "pause"
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(document, UserSettings())
    v105 = _v105_document(UserSettings())
    v105_values = v105["settings"]
    assert isinstance(v105_values, dict)
    v105_values.pop("server_job_on_window_close")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_document(v105, UserSettings())
