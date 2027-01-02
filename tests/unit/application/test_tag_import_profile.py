"""The CSV preference is portable while older profiles preserve the current choice."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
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


def test_blank_cell_preference_defaults_to_keep_and_round_trips(tmp_path: Path) -> None:
    assert UserSettings().tag_import_blank_cells == "keep"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"tag_import_blank_cells": "delete"})
    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    service.export(UserSettings(tag_import_blank_cells="clear"), path)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["tag_import_blank_cells"] == "clear"
    assert service.preview_import(path, UserSettings()).settings.tag_import_blank_cells == "clear"


def test_v97_keeps_existing_csv_preference_and_refuses_a_v98_value(tmp_path: Path) -> None:
    path = tmp_path / "profile.json"
    service = SettingsProfileService()
    service.export(UserSettings(theme="light"), path)
    legacy = json.loads(path.read_text(encoding="utf-8"))
    legacy["schema"] = "mp3-cleaner-settings-profile-v97"
    legacy["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in legacy["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0853_PROFILE_FIELDS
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
        legacy["settings"].pop(field)
    path.write_text(json.dumps(legacy), encoding="utf-8")
    current = UserSettings(tag_import_blank_cells="clear")

    preview = service.preview_import(path, current)

    assert preview.settings.theme == "light"
    assert preview.settings.tag_import_blank_cells == "clear"
    assert "tag_import_blank_cells" not in {change.field for change in preview.changes}
    legacy["settings"]["tag_import_blank_cells"] = "keep"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_import(path, current)
