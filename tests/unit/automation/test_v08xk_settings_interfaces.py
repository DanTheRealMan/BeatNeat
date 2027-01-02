"""0.8.17: the settings of Use the album's main cover and of the cache-space banner.

``mixed_covers_main_cover`` and ``mixed_covers_compilations`` (Covers > Albums view, advanced;
profiles v72) and the machine-local ``cache_space_warning_percent`` and
``cache_space_danger_percent`` (Identification & sources > Research and cache): each has its
informational, its settings-reference row, its place in Settings, its ``settings.get`` text, and
reads and saves through every interface; profiles carry the first two and never the others.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V08XAC_PROFILE_FIELDS,
    V08XC_PROFILE_FIELDS,
    V08XD_PROFILE_FIELDS,
    V08XF_PROFILE_FIELDS,
    V08XH_PROFILE_FIELDS,
    V08XK_MACHINE_LOCAL_FIELDS,
    V08XK_PROFILE_FIELDS,
    V08XL_PROFILE_FIELDS,
    V08XP2_PROFILE_FIELDS,
    V08XRC_PROFILE_FIELDS,
    V08XT_PROFILE_FIELDS,
    V08XY_PROFILE_FIELDS,
    V08XZ_PROFILE_FIELDS,
    V0836DQ_PROFILE_FIELDS,
    V0836LM_PROFILE_FIELDS,
    V0837_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings

PORTABLE = {"mixed_covers_main_cover": "album_folder", "mixed_covers_compilations": "include"}
LOCAL = {"cache_space_warning_percent": 20, "cache_space_danger_percent": 8}


def test_the_fields_and_their_defaults() -> None:
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(V08XK_PROFILE_FIELDS) == set(PORTABLE)
    assert set(V08XK_MACHINE_LOCAL_FIELDS) == set(LOCAL)
    assert set(LOCAL) <= settings_profile._MACHINE_LOCAL_FIELDS
    assert not set(PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    defaults = UserSettings()
    assert defaults.mixed_covers_main_cover == "most_tracks"
    assert defaults.mixed_covers_compilations == "leave"
    assert defaults.cache_space_warning_percent == 15
    assert defaults.cache_space_danger_percent == 5
    for field, value in (
        ("mixed_covers_main_cover", "majority"),
        ("mixed_covers_compilations", "skip"),
        ("cache_space_warning_percent", 0),
        ("cache_space_danger_percent", 51),
    ):
        with pytest.raises(ValueError):
            UserSettings.model_validate({field: value})


def test_every_interface_reads_and_saves_them(tmp_path: Path) -> None:
    from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
    from beatneat.ui.setting_details import SETTING_DETAILS
    from beatneat.ui.settings_layout import placement

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        updated = service.update_settings({**PORTABLE, **LOCAL})
        read: dict[str, Any] = service.invoke("settings.get")
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    finally:
        service.close()
    for field, value in {**PORTABLE, **LOCAL}.items():
        assert updated[field] == value
        assert field in json.dumps(read)
        assert f"`{field}`" in catalog["settings.get"]["summary"]
        assert field in SETTING_DETAILS
        assert any(row.field == field for row in SETTINGS_REFERENCE)
    assert placement("mixed_covers_main_cover").group == "covers"
    assert placement("mixed_covers_compilations").section == "albums_view"
    for field in LOCAL:
        cache_placement = placement(field)
        assert (cache_placement.group, cache_placement.section) == ("library", "space")
        assert cache_placement.tier == "advanced"


def test_profiles_carry_the_rules_and_keep_the_thresholds(tmp_path: Path) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**PORTABLE, **LOCAL), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert {field: document["settings"][field] for field in PORTABLE} == PORTABLE
    assert not set(LOCAL) & set(document["settings"])
    assert set(LOCAL) <= set(document["preserved_on_import"])
    here = UserSettings(cache_space_warning_percent=30, cache_space_danger_percent=10)
    imported = SettingsProfileService().preview_import(target, here)
    assert imported.settings.mixed_covers_main_cover == "album_folder"
    assert imported.settings.cache_space_warning_percent == 30
    # A v71 profile (0.8.15, 0.8.16) predates the rules and never names the thresholds.
    document["schema"] = "mp3-cleaner-settings-profile-v71"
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
        *V08XL_PROFILE_FIELDS,
        *V08XP2_PROFILE_FIELDS,
        *V08XT_PROFILE_FIELDS,
        *V08XF_PROFILE_FIELDS,
        *V08XRC_PROFILE_FIELDS,
        *V08XC_PROFILE_FIELDS,
        *V08XD_PROFILE_FIELDS,
        *V08XY_PROFILE_FIELDS,
        *V08XH_PROFILE_FIELDS,
        *V08XZ_PROFILE_FIELDS,
        *V08XAC_PROFILE_FIELDS,
        *V0836LM_PROFILE_FIELDS,
        *V0836DQ_PROFILE_FIELDS,
        *V0837_PROFILE_FIELDS,
    ):  # v73 (0.8.19) is newer still
        document["settings"].pop(field)
    # (and the drained server's restart at close, 0.8.20, newer still)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - set(LOCAL)
        - {"restart_drained_server_on_close", "genre_restore_mirror_roots"}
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
    current = UserSettings(mixed_covers_compilations="include")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.mixed_covers_compilations == "include"
    assert not any(change.field in PORTABLE for change in kept.changes)
