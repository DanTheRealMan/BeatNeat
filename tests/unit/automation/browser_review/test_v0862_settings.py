"""Review in a browser's settings (0.8.62, T0913): defaults, bounds and machine-local."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from beatneat.application.settings_profile import (
    _MACHINE_LOCAL_FIELDS,
    V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS,
    V0862_BROWSER_REVIEW_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.config import UserSettings

ARMED = {
    "browser_review_mode": "decisions",
    "browser_review_port": 9001,
    "browser_review_session_hours": 3,
    "browser_review_idle_minutes": 10,
    "browser_review_job_controls": True,
    "browser_review_single_key_shortcuts": False,
    "browser_review_cover_thumbnails": False,
    "browser_review_full_paths": True,
    "browser_review_apply_enabled": True,
    "browser_review_apply_verification": "desktop",
    "browser_review_apply_preview_minutes": 20,
    "browser_review_apply_verified_minutes": 5,
}


def test_the_defaults_are_the_owner_decisions() -> None:
    settings = UserSettings()
    assert settings.browser_review_mode == "off"
    assert settings.browser_review_port == 8767
    assert settings.browser_review_session_hours == 12
    assert settings.browser_review_idle_minutes == 120
    assert settings.browser_review_job_controls is False
    assert settings.browser_review_single_key_shortcuts is True
    assert settings.browser_review_cover_thumbnails is True
    assert settings.browser_review_full_paths is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("browser_review_mode", "apply"),
        ("browser_review_port", 80),
        ("browser_review_port", 70_000),
        ("browser_review_session_hours", 13),
        ("browser_review_session_hours", 0),
        ("browser_review_idle_minutes", 4),
    ],
)
def test_out_of_range_values_are_refused(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        UserSettings(**{field: value})


def test_every_setting_is_machine_local_and_none_portable() -> None:
    assert set(ARMED) == V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS
    assert V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS <= _MACHINE_LOCAL_FIELDS
    assert frozenset() == V0862_BROWSER_REVIEW_PROFILE_FIELDS


def test_a_profile_can_neither_carry_nor_arm_review_in_a_browser() -> None:
    service = SettingsProfileService()
    exported = service.portable_document(UserSettings(**ARMED))
    for field in ARMED:
        assert field not in exported["settings"]
    # A crafted profile that names them is refused, and a clean one keeps this computer's values.
    crafted = {**exported, "settings": {**exported["settings"], "browser_review_mode": "decisions"}}
    with pytest.raises(Exception):  # noqa: B017 - any refusal: the field is not portable
        service.preview_document(crafted, UserSettings())
    result = service.preview_document(exported, UserSettings())
    assert result.settings.browser_review_mode == "off"
    assert result.settings.browser_review_job_controls is False
    local = service.preview_document(
        service.portable_document(UserSettings()), UserSettings(**ARMED)
    )
    for field, value in ARMED.items():
        assert getattr(local.settings, field) == value
