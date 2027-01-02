from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from beatneat.application.settings_profile import (
    V0840_PROFILE_FIELDS,
    V0841CXQ_PROFILE_FIELDS,
    V0842CXY_PROFILE_FIELDS,
    V0843_PROFILE_FIELDS,
    V0844_PROFILE_FIELDS,
    V0845LV_PROFILE_FIELDS,
    V0846DW_PROFILE_FIELDS,
    V0846TP_PROFILE_FIELDS,
    V0847GT_PROFILE_FIELDS,
    V0849TK_PROFILE_FIELDS,
    V0850PN_PROFILE_FIELDS,
    V0851SS_PROFILE_FIELDS,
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
    SettingsProfileService,
)
from beatneat.config import UserSettings


def test_cover_write_protection_round_trips_and_v88_preserves_local_choices(
    tmp_path: Path,
) -> None:
    profile = SettingsProfileService()
    target = tmp_path / "cover-settings.json"
    settings = UserSettings(
        cover_write_skip_identical=False, cover_write_keep_larger_existing=False
    )
    profile.export(settings, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    for field in ("cover_write_skip_identical", "cover_write_keep_larger_existing"):
        assert document["settings"][field] is False
        assert getattr(profile.preview_import(target, UserSettings()).settings, field) is False
    for field in (
        V0844_PROFILE_FIELDS
        | V0845LV_PROFILE_FIELDS
        | V0846TP_PROFILE_FIELDS
        | V0846DW_PROFILE_FIELDS
        | V0847GT_PROFILE_FIELDS
        | V0849TK_PROFILE_FIELDS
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
        document["settings"].pop(field)
    document["schema"] = "mp3-cleaner-settings-profile-v88"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    restored = profile.preview_import(target, settings).settings
    assert not restored.cover_write_skip_identical
    assert not restored.cover_write_keep_larger_existing


def test_the_cover_storefront_transfers_and_older_profiles_preserve_it(tmp_path: Path) -> None:
    service = SettingsProfileService()
    path = tmp_path / "settings.json"
    service.export(UserSettings(artwork_storefront_country="JP"), path)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["artwork_storefront_country"] == "JP"
    assert service.preview_import(path, UserSettings()).settings.artwork_storefront_country == "JP"

    document["schema"] = "mp3-cleaner-settings-profile-v84"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        V0840_PROFILE_FIELDS
        | V0841CXQ_PROFILE_FIELDS
        | V0842CXY_PROFILE_FIELDS
        | V0843_PROFILE_FIELDS
        | V0844_PROFILE_FIELDS
        | V0845LV_PROFILE_FIELDS
        | V0846TP_PROFILE_FIELDS
        | V0846DW_PROFILE_FIELDS
        | V0847GT_PROFILE_FIELDS
        | V0849TK_PROFILE_FIELDS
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
        document["settings"].pop(field)
    path.write_text(json.dumps(document), encoding="utf-8")
    local = UserSettings(artwork_storefront_country="GB")
    assert service.preview_import(path, local).settings.artwork_storefront_country == "GB"

    with pytest.raises(ValidationError, match="artwork_storefront_country"):
        UserSettings(artwork_storefront_country="JP&country=US")
