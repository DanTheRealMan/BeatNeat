"""The Wrong duration header setting (0.8.x, part D4): its choices, informational, Settings row
and reference, and profiles v77 (a v76 profile predates it and keeps the current value)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import settings_profile as _settings_profile
from beatneat.application.settings_profile import (
    PROFILE_SCHEMA,
    V08XAC_PROFILE_FIELDS,
    V08XC_PROFILE_FIELDS,
    V08XD_PROFILE_FIELDS,
    V08XH_PROFILE_FIELDS,
    V08XY_PROFILE_FIELDS,
    V08XZ_PROFILE_FIELDS,
    V0836DQ_PROFILE_FIELDS,
    V0836LM_PROFILE_FIELDS,
    V0837_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings
from beatneat.domain.source_damage import (
    REPAIRABLE_FINDING_CODES,
    classify_source_integrity,
    plain_finding_text,
)
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.settings_layout import placement


def test_the_setting_lives_everywhere() -> None:
    assert UserSettings().duration_header_handling == "repair"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"duration_header_handling": "trim"})
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(V08XD_PROFILE_FIELDS) == {"duration_header_handling"}
    details = SETTING_DETAILS["duration_header_handling"]
    assert details.option_values() == {"repair", "write_as_is", "skip"}
    text = " ".join(details.texts())
    assert "truncated final frame" in text and "identical" in text and "recovery folder" in text
    assert not re.search(r"\([a-z]{1,2}\)", text)  # no rule codes
    assert "duration_header_wrong" in text
    (reference,) = [row for row in SETTINGS_REFERENCE if row.field == "duration_header_handling"]
    assert reference.control == "durationHeaderHandlingComboBox"
    assert reference.label == "Wrong duration header"
    where = placement("duration_header_handling")
    assert (where.group, where.section) == ("safety", "writes")


def test_v76_profiles_predate_it(tmp_path: Path) -> None:
    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    service.export(UserSettings(duration_header_handling="skip"), target)
    document: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["duration_header_handling"] == "skip"
    assert service.preview_import(target, UserSettings()).settings.duration_header_handling == (
        "skip"
    )
    # A v76 profile names neither this setting nor the other v77 settings (one v77 for both).
    document["schema"] = "mp3-cleaner-settings-profile-v76"
    document["preserved_on_import"] = [  # before v101: no Mood review switch
        field for field in document["preserved_on_import"] if field != "mood_review_low_confidence"
    ]
    for field in (
        _settings_profile.V0838_PROFILE_FIELDS
        | _settings_profile.V0839_PROFILE_FIELDS
        | _settings_profile.V0840_PROFILE_FIELDS
        | _settings_profile.V0841CXQ_PROFILE_FIELDS
        | _settings_profile.V0842CXY_PROFILE_FIELDS
        | _settings_profile.V0843_PROFILE_FIELDS
        | _settings_profile.V0844_PROFILE_FIELDS
        | _settings_profile.V0845LV_PROFILE_FIELDS
        | _settings_profile.V0846TP_PROFILE_FIELDS
        | _settings_profile.V0846DW_PROFILE_FIELDS
        | _settings_profile.V0847GT_PROFILE_FIELDS
        | _settings_profile.V0849TK_PROFILE_FIELDS
        | _settings_profile.V0850PN_PROFILE_FIELDS
        | _settings_profile.V0851SS_PROFILE_FIELDS
        | _settings_profile.V0852_HOME_PROFILE_FIELDS
        | _settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | _settings_profile.V0853_PROFILE_FIELDS
        | _settings_profile.V0854_PROFILE_FIELDS
        | _settings_profile.V0856_PROFILE_FIELDS
        | _settings_profile.V0858_PROFILE_FIELDS
        | _settings_profile.V0859_PROFILE_FIELDS
        | _settings_profile.V0860_PROFILE_FIELDS
        | _settings_profile.V0861_PROFILE_FIELDS
        | _settings_profile.V0862_PROFILE_FIELDS
        | _settings_profile.V0863_PROFILE_FIELDS
        | _settings_profile.V0864_PROFILE_FIELDS
        | _settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | _settings_profile.V0910_PROFILE_FIELDS
        | _settings_profile.V0920_PROFILE_FIELDS
        | _settings_profile.V0940_PROFILE_FIELDS
        | _settings_profile.V0950_PROFILE_FIELDS
        | _settings_profile.V0960_PROFILE_FIELDS
        | _settings_profile.V0980_PROFILE_FIELDS
        | _settings_profile.V0990_PROFILE_FIELDS
        | _settings_profile.V09100_PROFILE_FIELDS
        | _settings_profile.V0911_PROFILE_FIELDS
        | _settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["settings"]["duplicate_copies_analysis_workers"] = 3
    del document["settings"]["duration_header_handling"]
    # v78 and v79 are newer still
    for field in (
        V08XC_PROFILE_FIELDS
        | V08XY_PROFILE_FIELDS
        | V08XH_PROFILE_FIELDS
        | V08XZ_PROFILE_FIELDS
        | V08XAC_PROFILE_FIELDS
        | V0836LM_PROFILE_FIELDS
        | V0836DQ_PROFILE_FIELDS
        | V0837_PROFILE_FIELDS
    ):
        del document["settings"][field]
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = service.preview_import(target, UserSettings(duration_header_handling="write_as_is"))
    assert kept.settings.duration_header_handling == "write_as_is"
    assert not any(change.field == "duration_header_handling" for change in kept.changes)
    document["settings"]["duration_header_handling"] = "repair"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        service.preview_import(target, UserSettings())


def test_a_wrong_header_alone_is_repairable_and_says_so() -> None:
    findings = [
        {
            "code": "duration_header_wrong",
            "severity": "fail",
            "summary": "The file's header gives a playing time of 1355.7 s; its frames play "
            "339.1 s. The audio itself is complete: Repair duration header rewrites the header "
            "without changing it.",
        },
        {"code": "low_bitrate", "severity": "attention", "summary": "Bitrate is 73 kbps."},
    ]
    damage = classify_source_integrity("fail", findings)
    assert "duration_header_wrong" in REPAIRABLE_FINDING_CODES
    assert damage.classification == "repairable" and not damage.damaged
    assert damage.label == "Repairable (lossless repair)"
    assert "1355.7 s" in damage.findings[0] and "Repair duration header" in damage.findings[0]
    assert "Repair duration header" in plain_finding_text("duration_header_wrong")
    with_damage = classify_source_integrity(
        "fail", [*findings, {"code": "mpeg_header_missing", "severity": "fail", "summary": ""}]
    )
    assert with_damage.damaged
