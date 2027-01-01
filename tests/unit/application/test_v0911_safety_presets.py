"""Write safety previews are narrow, permission-preserving settings deltas."""

import pytest

from beatneat.application.settings_presets import presets_report
from beatneat.config import UserSettings


def test_safety_changes_are_read_only_and_leave_unrelated_choices_alone() -> None:
    settings = UserSettings(
        settings_starting_profile="tags_only",
        backup_strategy="database_history",
        backup_retention_days=14,
        apply_changes_immediately=True,
        confirm_full_auto_processing=False,
        batch_failure_policy="continue",
        rehearse_tag_writes=False,
        path_update_mode="keep_current",
        recovery_max_file_count=25,
    )
    saved = settings.model_copy(deep=True)
    changes = {item["key"]: item["write_safety"] for item in presets_report(settings)["presets"]}
    assert settings == saved
    expected = {
        "backup_strategy": ("database_history", "full_file"),
        "backup_retention_days": (14, 30),
        "apply_changes_immediately": (True, False),
        "confirm_full_auto_processing": (False, True),
        "batch_failure_policy": ("continue", "stop"),
        "rehearse_tag_writes": (False, True),
    }
    for key in ("careful", "recommended", "hands_off", "tags_only"):
        delta = expected.copy()
        if key == "careful":
            delta.update(backup_retention_days=(14, 90), confirm_artwork_replacement=(False, True))
        assert {
            row["setting"]: (row["value"], row["profile_value"]) for row in changes[key]
        } == delta


@pytest.mark.parametrize("key", ["careful", "recommended", "hands_off", "tags_only"])
def test_no_permission_to_loosen_a_prompt_or_reduce_retention(key: str) -> None:
    settings = UserSettings(
        confirm_artwork_replacement=True,
        backup_retention_days=180,
        path_update_mode="keep_current",
        full_auto_processing_enabled=False,
        online_lookup_enabled=False,
        embed_artwork=False,
    )
    profiles = {item["key"]: item for item in presets_report(settings)["presets"]}
    assert profiles[key]["write_safety"] == []


def test_only_tags_only_changes_the_path_policy() -> None:
    profiles = presets_report(UserSettings())["presets"]
    for item in profiles:
        paths = [r for r in item["write_safety"] if r["setting"] == "path_update_mode"]
        assert paths == (
            [
                {
                    "setting": "path_update_mode",
                    "value": "standardized",
                    "profile_value": "keep_current",
                }
            ]
            if item["key"] == "tags_only"
            else []
        )
