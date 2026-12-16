"""0.8.11: starting profiles are presets plus overrides.

Recommended is exactly today's defaults; every profile's values are valid settings of the
settings a profile may hold (never machine paths, credentials, the network consent or the
window's personal preferences); a setting differs from the profile when its value differs from
the profile's value, and resetting it puts that value back.
"""

from __future__ import annotations

import json
from typing import get_args

from beatneat.application.settings_presets import (
    ASSISTANT_FIELDS,
    DEFAULT_PRESET,
    PERSONAL_FIELDS,
    PRESETS_BY_KEY,
    PROFILE_FIELDS,
    SETTINGS_PRESETS,
    apply_preset,
    changed_from_profile,
    preset,
    preset_value,
    presets_report,
)
from beatneat.application.settings_profile import _MACHINE_LOCAL_FIELDS
from beatneat.config import UserSettings


def test_recommended_is_todays_defaults() -> None:
    defaults = UserSettings()
    assert DEFAULT_PRESET == "recommended"
    assert defaults.settings_starting_profile == "recommended"
    assert dict(PRESETS_BY_KEY["recommended"].values) == {}
    assert apply_preset(defaults, "recommended") == defaults
    assert changed_from_profile(defaults) == ()


def test_the_profiles_match_the_setting_and_hold_valid_values() -> None:
    choices = get_args(UserSettings.model_fields["settings_starting_profile"].annotation)
    assert tuple(preset.key for preset in SETTINGS_PRESETS) == choices
    defaults = UserSettings()
    for item in SETTINGS_PRESETS:
        assert item.label and item.summary
        for field, value in item.values.items():
            assert field in PROFILE_FIELDS, field
            assert getattr(defaults, field) != value, (item.key, field)
        chosen = apply_preset(defaults, item.key)
        assert chosen.settings_starting_profile == item.key
        assert changed_from_profile(chosen) == ()
        assert set(changed_from_profile(chosen, "recommended")) == set(item.values)


def test_a_profile_never_holds_paths_credentials_consent_or_personal_preferences() -> None:
    assert not set(PROFILE_FIELDS) & _MACHINE_LOCAL_FIELDS
    assert not set(PROFILE_FIELDS) & PERSONAL_FIELDS
    assert "online_lookup_enabled" not in PROFILE_FIELDS
    assert not [field for field in PROFILE_FIELDS if field.endswith("_credential_ref")]
    assert "settings_show_advanced" not in PROFILE_FIELDS
    # The Assistant's choices are consent too: no profile sets them.
    assistant = {
        "assistant_enabled",
        "assistant_provider",
        "assistant_claude_model",
        "assistant_privacy",
    }
    assert set(ASSISTANT_FIELDS) == assistant
    assert not set(PROFILE_FIELDS) & ASSISTANT_FIELDS
    personal = UserSettings(
        theme="light",
        online_lookup_enabled=True,
        assistant_provider="claude",
        assistant_privacy="tags_and_paths",
        acoustid_credential_ref="keyring:mp3-cleaner/acoustid",
        default_library_location="D:\\Music",
    )
    chosen = apply_preset(personal, "hands_off")
    assert chosen.theme == "light"
    assert chosen.online_lookup_enabled is True
    assert chosen.assistant_provider == "claude"
    assert chosen.assistant_privacy == "tags_and_paths"
    assert chosen.acoustid_credential_ref == "keyring:mp3-cleaner/acoustid"
    assert chosen.default_library_location == "D:\\Music"
    assert changed_from_profile(personal) == ()


def test_overrides_are_changes_from_the_profile_and_reset_puts_the_value_back() -> None:
    careful = apply_preset(UserSettings(), "careful")
    edited = careful.model_copy(update={"backup_retention_days": 45, "flac_compression_level": 5})
    assert set(changed_from_profile(edited)) == {"backup_retention_days", "flac_compression_level"}
    assert preset_value("careful", "backup_retention_days") == 90
    assert preset_value("careful", "flac_compression_level") == 8
    reset = apply_preset(edited, "careful", ("backup_retention_days",))
    assert reset.backup_retention_days == 90
    assert reset.flac_compression_level == 5
    # A reset of some settings keeps the chosen profile.
    assert reset.settings_starting_profile == "careful"
    assert changed_from_profile(reset) == ("flac_compression_level",)


def test_switching_profile_sets_every_profile_setting() -> None:
    hands_off = apply_preset(UserSettings(), "hands_off")
    tags_only = apply_preset(hands_off, "tags_only")
    assert tags_only.full_auto_processing_enabled is False
    assert tags_only.path_update_mode == "keep_current"
    assert changed_from_profile(tags_only) == ()
    assert preset("unknown").key == "recommended"


def test_the_report_is_plain_json() -> None:
    edited = apply_preset(UserSettings(), "careful").model_copy(
        update={"backup_retention_days": 45}
    )
    report = presets_report(edited)
    assert report["chosen"] == "careful"
    assert report["changed_from_profile"] == [
        {"setting": "backup_retention_days", "value": 45, "profile_value": 90}
    ]
    assert [item["key"] for item in report["presets"]] == list(PRESETS_BY_KEY)
    assert report["profile_fields"] == len(PROFILE_FIELDS)
    json.dumps(report)
