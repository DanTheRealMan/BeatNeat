"""The Assistant's settings in settings profiles (since v68): four portable settings, two
machine-local ones, keys never; v67 and v66 profiles still import."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

PORTABLE = {
    "assistant_enabled",
    "assistant_provider",
    "assistant_claude_model",
    "assistant_privacy",
}
MACHINE_LOCAL = {"assistant_endpoint_url", "assistant_model"}


def test_the_fields_their_defaults_and_where_they_live() -> None:
    # v68 brought them; the Settings refresh's v69 adds its own two on top, and v70 the
    # Albums view's two and the cover facts' two, and v71 cover_facts_at_write.
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(settings_profile.V08XI_PROFILE_FIELDS) == PORTABLE
    assert set(settings_profile.V08XI_MACHINE_LOCAL_FIELDS) == MACHINE_LOCAL
    assert MACHINE_LOCAL <= settings_profile._MACHINE_LOCAL_FIELDS
    assert not PORTABLE & settings_profile._MACHINE_LOCAL_FIELDS
    assert set(settings_profile._V68_PORTABLE_FIELDS) == (
        set(settings_profile._V82_PORTABLE_FIELDS)
        - set(settings_profile.V08XS_PROFILE_FIELDS)
        - set(settings_profile.V08XAV_PROFILE_FIELDS)
        - set(settings_profile.V08XAF_PROFILE_FIELDS)
        - set(settings_profile.V08XP_PROFILE_FIELDS)
        - set(settings_profile.V08XK_PROFILE_FIELDS)
        - set(settings_profile.V08XL_PROFILE_FIELDS)
        - set(settings_profile.V08XP2_PROFILE_FIELDS)
        - set(settings_profile.V08XT_PROFILE_FIELDS)
        - set(settings_profile.V08XF_PROFILE_FIELDS)
        - set(settings_profile.V08XRC_PROFILE_FIELDS)
        - set(settings_profile.V08XC_PROFILE_FIELDS)
        - set(settings_profile.V08XD_PROFILE_FIELDS)
        - set(settings_profile.V08XY_PROFILE_FIELDS)
        - set(settings_profile.V08XH_PROFILE_FIELDS)
        - set(settings_profile.V08XZ_PROFILE_FIELDS)
        - set(settings_profile.V08XAC_PROFILE_FIELDS)
        - set(settings_profile.V0836LM_PROFILE_FIELDS)
        - set(settings_profile.V0836DQ_PROFILE_FIELDS)
        - set(settings_profile.V0837_PROFILE_FIELDS)
    )
    assert set(settings_profile._V67_PORTABLE_FIELDS) == (
        set(settings_profile._V68_PORTABLE_FIELDS) - PORTABLE
    )
    assert set(settings_profile._V66_PORTABLE_FIELDS) == (
        set(settings_profile._V67_PORTABLE_FIELDS) - set(settings_profile.V08XR_PROFILE_FIELDS)
    )
    defaults = UserSettings()
    assert defaults.assistant_enabled is True
    assert defaults.assistant_provider == "none"
    assert defaults.assistant_claude_model == "claude-sonnet-5-5"
    assert defaults.assistant_privacy == "tags"
    assert defaults.assistant_model == ""
    assert defaults.assistant_endpoint_url == ""
    # No setting holds a key.
    assert not any("key" in field for field in (*PORTABLE, *MACHINE_LOCAL))


def test_a_profile_carries_the_portable_settings_and_keeps_the_local_ones(tmp_path: Path) -> None:
    chosen: dict[str, Any] = {
        "assistant_enabled": False,
        "assistant_provider": "claude",
        "assistant_claude_model": "claude-opus-5-5",
        "assistant_privacy": "tags_and_paths",
    }
    local = {"assistant_endpoint_url": "http://localhost:1234/v1", "assistant_model": "local-a"}
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen, **local), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert {field: document["settings"][field] for field in PORTABLE} == chosen
    assert not MACHINE_LOCAL & set(document["settings"])
    assert set(document["preserved_on_import"]) >= MACHINE_LOCAL

    here = {"assistant_endpoint_url": "https://ai.example.test/v1", "assistant_model": "here-b"}
    imported = SettingsProfileService().preview_import(target, UserSettings(**here))
    assert {field: getattr(imported.settings, field) for field in PORTABLE} == chosen
    assert imported.settings.assistant_endpoint_url == here["assistant_endpoint_url"]
    assert imported.settings.assistant_model == here["assistant_model"]


@pytest.mark.parametrize("schema", ["v67", "v66"])
def test_older_profiles_import_without_them_and_may_not_name_them(
    tmp_path: Path, schema: str
) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    # As 0.8.5 (v67) or 0.8.4 (v66) wrote it: without the Assistant's settings or its
    # machine-local names, nor the Settings refresh's two settings (and v66 without Review's
    # evidence drawer).
    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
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
    for field in (
        *PORTABLE,
        *settings_profile.V08XS_PROFILE_FIELDS,
        *settings_profile.V08XAV_PROFILE_FIELDS,
        *settings_profile.V08XAF_PROFILE_FIELDS,
        *settings_profile.V08XP_PROFILE_FIELDS,
        *settings_profile.V08XK_PROFILE_FIELDS,
        *settings_profile.V08XL_PROFILE_FIELDS,
        *settings_profile.V08XP2_PROFILE_FIELDS,
        *settings_profile.V08XT_PROFILE_FIELDS,
        *settings_profile.V08XF_PROFILE_FIELDS,
        *settings_profile.V08XRC_PROFILE_FIELDS,
        *settings_profile.V08XC_PROFILE_FIELDS,
        *settings_profile.V08XD_PROFILE_FIELDS,
        *settings_profile.V08XY_PROFILE_FIELDS,
        *settings_profile.V08XH_PROFILE_FIELDS,
        *settings_profile.V08XZ_PROFILE_FIELDS,
        *settings_profile.V08XAC_PROFILE_FIELDS,
        *settings_profile.V0836LM_PROFILE_FIELDS,
        *settings_profile.V0836DQ_PROFILE_FIELDS,
        *settings_profile.V0837_PROFILE_FIELDS,
    ):
        document["settings"].pop(field)
    if schema == "v66":
        for field in settings_profile.V08XR_PROFILE_FIELDS:
            document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - MACHINE_LOCAL
        - settings_profile.V08XK_MACHINE_LOCAL_FIELDS
        - settings_profile.V08XO_MACHINE_LOCAL_FIELDS
        - settings_profile.V08XP2_MACHINE_LOCAL_FIELDS
        - settings_profile.V0833B_MACHINE_LOCAL_FIELDS
        - settings_profile.V0835D_MACHINE_LOCAL_FIELDS
        - settings_profile.V0837_MACHINE_LOCAL_FIELDS
        - settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS
        - settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
        - settings_profile.V0839_MACHINE_LOCAL_FIELDS
        - settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
        - settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
        - settings_profile.MOOD_MACHINE_LOCAL_FIELDS
        - settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        - settings_profile.V0854_MACHINE_LOCAL_FIELDS
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(assistant_provider="ollama", assistant_privacy="tags_and_paths")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.assistant_provider == "ollama"
    assert kept.settings.assistant_privacy == "tags_and_paths"
    assert not any(change.field in PORTABLE for change in kept.changes)

    document["settings"]["assistant_provider"] = "claude"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("assistant_provider", "unknown-provider"),
        ("assistant_claude_model", "claude-opus-4-8"),
        ("assistant_privacy", "everything"),
        ("assistant_endpoint_url", "http://192.0.2.10:11434"),
        ("assistant_endpoint_url", "https://user:secret@example.test/v1"),
        ("assistant_model", "two words"),
    ],
)
def test_invalid_values_are_refused(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})
