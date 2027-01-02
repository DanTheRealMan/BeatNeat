"""Tempo and initial key preferences travel without overwriting older profile omissions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V0852_HOME_PROFILE_FIELDS,
    V0852_TOOLS_PROFILE_FIELDS,
    V0853_PROFILE_FIELDS,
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

_FIELDS = ("field_policy_bpm", "field_policy_initial_key")


def test_current_profile_carries_analyzed_field_policies(tmp_path: Path) -> None:
    target = tmp_path / "portable.json"
    profiles = SettingsProfileService()
    source = UserSettings(
        field_policy_bpm="strong_evidence_only",
        field_policy_initial_key="never_change",
    )

    profiles.export(source, target)

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert [document["settings"][field] for field in _FIELDS] == [
        "strong_evidence_only",
        "never_change",
    ]
    assert profiles.preview_import(target, UserSettings()).settings == source


def test_v93_import_preserves_current_analyzed_field_policies(tmp_path: Path) -> None:
    target = tmp_path / "earlier.json"
    profiles = SettingsProfileService()
    profiles.export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    document["schema"] = "mp3-cleaner-settings-profile-v93"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in {
        *_FIELDS,
        "plex_music_nfo_enabled",
        "startup_screen",
        *V0852_HOME_PROFILE_FIELDS,
        *V0852_TOOLS_PROFILE_FIELDS,
        *V0853_PROFILE_FIELDS,
        *V0854_PROFILE_FIELDS,
        *V0856_PROFILE_FIELDS,
        *V0858_PROFILE_FIELDS,
        *V0859_PROFILE_FIELDS,
        *V0860_PROFILE_FIELDS,
        *V0861_PROFILE_FIELDS,
        *V0862_PROFILE_FIELDS,
        *V0863_PROFILE_FIELDS,
        *V0864_PROFILE_FIELDS,
        *V0865_PLEX_FOLLOWUP_PROFILE_FIELDS,
        *V0910_PROFILE_FIELDS,
        *V0920_PROFILE_FIELDS,
        *V0940_PROFILE_FIELDS,
        *V0950_PROFILE_FIELDS,
        *V0960_PROFILE_FIELDS,
        *V0980_PROFILE_FIELDS,
        *V0990_PROFILE_FIELDS,
        *V09100_PROFILE_FIELDS,
        *V0911_PROFILE_FIELDS,
        *V0913_PROFILE_FIELDS,
    }:  # a setting can stand in the lists of two versions
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(field_policy_bpm="never_change", field_policy_initial_key="propose")

    imported = profiles.preview_import(target, current).settings

    assert imported.theme == "light"
    assert imported.field_policy_bpm == "never_change"
    assert imported.field_policy_initial_key == "propose"

    document["settings"]["field_policy_bpm"] = "propose"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        profiles.preview_import(target, current)
