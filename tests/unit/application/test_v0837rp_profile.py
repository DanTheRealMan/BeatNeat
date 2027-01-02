"""0.8.37 part RP: the settings profile v82 carries the field write policies and the Full decode
check's verdict settings; its parallel decodes and share pause are this computer's."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings


def test_the_v82_fields_and_the_machine_local_ones() -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V81_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v81"
    fields = settings_profile.V0837RP_PROFILE_FIELDS
    assert {name for name in fields if name.startswith("field_policy_")} == {
        f"field_policy_{name}"
        for name in (
            "title",
            "artist",
            "album",
            "date",
            "genre",
            "composer",
            "producer",
            "publisher",
            "reviewer_values",
        )
    }
    assert {"decode_verify_sensitivity", "decode_verify_damaged_files"} <= fields
    assert not fields & settings_profile._MACHINE_LOCAL_FIELDS
    local = settings_profile.V0837RP_MACHINE_LOCAL_FIELDS
    assert local == {"decode_verify_workers", "decode_verify_share_pause_ms"}
    assert local <= settings_profile._MACHINE_LOCAL_FIELDS
    # One v82 for the 0.8.37 parts: a v81 profile names none of their settings.
    assert fields <= settings_profile.V0837_PROFILE_FIELDS
    assert local <= settings_profile.V0837_MACHINE_LOCAL_FIELDS
    assert (
        set(settings_profile._V81_PORTABLE_FIELDS)
        == set(settings_profile._V82_PORTABLE_FIELDS) - settings_profile.V0837_PROFILE_FIELDS
    )


def test_a_profile_carries_the_policies_and_keeps_the_local_rows(tmp_path: Path) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(
        UserSettings(
            field_policy_genre="never_change",
            decode_verify_sensitivity="strict",
            decode_verify_workers=9,
            decode_verify_share_pause_ms=250,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["field_policy_genre"] == "never_change"
    assert document["settings"]["decode_verify_sensitivity"] == "strict"
    assert "decode_verify_workers" not in document["settings"]
    assert "decode_verify_workers" in document["preserved_on_import"]
    imported = SettingsProfileService().preview_import(
        target, UserSettings(decode_verify_workers=2)
    )
    assert imported.settings.field_policy_genre == "never_change"
    assert imported.settings.decode_verify_workers == 2  # this computer's value stays


def test_a_v81_profile_predates_them_and_keeps_the_current_values(tmp_path: Path) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    # As 0.8.36 wrote it: v81, without the 0.8.37 settings (RP's among them), its machine-local
    # list without 0.8.37's.
    document["schema"] = "mp3-cleaner-settings-profile-v81"
    for field in (
        settings_profile.V0838_PROFILE_FIELDS
        | settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    for field in settings_profile.V0837_PROFILE_FIELDS:
        document["settings"].pop(field)
    document["preserved_on_import"] = [
        field
        for field in document["preserved_on_import"]
        if field
        not in (
            settings_profile.V0837_MACHINE_LOCAL_FIELDS
            | settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS
            | settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
            | settings_profile.V0839_MACHINE_LOCAL_FIELDS
            | settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
            | settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
            | settings_profile.MOOD_MACHINE_LOCAL_FIELDS
            | settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
            | settings_profile.V0854_MACHINE_LOCAL_FIELDS
        )
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(field_policy_date="never_change")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.field_policy_date == "never_change"
    assert not any(change.field.startswith("field_policy_") for change in kept.changes)
    document["settings"]["field_policy_date"] = "propose"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)
