"""Starting profiles: named sets of setting values that settings start from.

A starting profile (a preset) gives a value to every portable setting: its own values below, and
today's default for every setting it does not name, so **Recommended**, which names none, is
exactly today's defaults. The chosen profile is a setting of its own,
``settings_starting_profile``; a setting whose value differs from the chosen profile's is
"changed from profile" (the desktop marks it and can reset it, ``changed_from_profile``).

Profiles never hold machine-local settings (paths of this computer, keyring references, the
speech add-on's machine settings: ``settings_profile._MACHINE_LOCAL_FIELDS``), never the network
consent (``online_lookup_enabled``) or a credential, never the Assistant's own choices (whether
it is offered, its provider, its Claude model and what it may send: ``ASSISTANT_FIELDS``, your
consent like Network privacy), never a personal preference of the window and its updates
(``PERSONAL_FIELDS``: theme, text size, notifications, update checks...), and never the two
settings of the Settings workspace itself. Choosing a profile in the desktop
sets its values as unsaved changes, which the save bar lists before the validated save;
``settings.presets`` lists the profiles and what differs from the chosen one on every
interface.

Change a profile by editing its ``values``. ``tests/unit/application/test_settings_presets.py``
checks that every value is valid and that Recommended equals the defaults.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final

from beatneat.application.settings_profile import (
    _MACHINE_LOCAL_FIELDS,
    V08XI_PROFILE_FIELDS,
    V0852_HOME_PROFILE_FIELDS,
)
from beatneat.config import UserSettings


@dataclass(frozen=True, slots=True)
class SettingsPreset:
    """One starting profile: its stored key, its name, what it is for and its values."""

    key: str
    label: str
    summary: str
    # The values that differ from today's defaults; every other setting takes its default.
    values: Mapping[str, Any]


SETTINGS_PRESETS: Final[tuple[SettingsPreset, ...]] = (
    SettingsPreset(
        "recommended",
        "Recommended",
        "Today's defaults. BeatNeat proposes, you review, and every write asks first.",
        MappingProxyType({}),
    ),
    SettingsPreset(
        "careful",
        "Careful",
        "Stricter proof and more questions: duplicates need identical audio, moderately sure "
        "matches wait for you, Plex repairs are reported instead of made, and backups are "
        "offered for cleanup later.",
        MappingProxyType(
            {
                "full_auto_moderate_evidence": "hold_track",
                "confirm_artwork_replacement": True,
                "duplicate_copies_required_proof": "identical_audio",
                "mp2_in_mp3_container": "report",
                "plex_empty_field_policy": "review_plex",
                "plex_regroup_after_write": "report",
                "plex_post_scan_sweep": "report",
                "stale_frames_rewrite_consolidate": "confirm",
                "backup_retention_days": 90,
            }
        ),
    ),
    SettingsPreset(
        "hands_off",
        "Hands-off",
        "Full Auto does the routine work: new files are fingerprinted, sure matches are "
        "approved and written with their covers, and Plex follows each write. Each Full Auto "
        "batch still asks first, and online lookups still need your consent.",
        MappingProxyType(
            {
                "full_auto_processing_enabled": True,
                "automatic_fingerprinting": True,
                "embed_artwork": True,
                "plex_sync_mode": "automatic",
                "tranche_pilot_auto_continue": "when_clean",
            }
        ),
    ),
    SettingsPreset(
        "tags_only",
        "Tags only",
        "Keeps your folders, file names and file formats: approved changes write tags (and "
        "covers, when you allow them) and nothing is renamed, moved or converted.",
        MappingProxyType(
            {
                "path_update_mode": "keep_current",
                "lossless_conversion_enabled": False,
                "mp2_in_mp3_container": "report",
            }
        ),
    ),
)
DEFAULT_PRESET: Final = "recommended"
PRESETS_BY_KEY: Final[Mapping[str, SettingsPreset]] = MappingProxyType(
    {preset.key: preset for preset in SETTINGS_PRESETS}
)

# How this person likes the window and its updates, not how BeatNeat treats the library:
# Settings > Appearance & updates. A profile neither sets them nor counts them as changed.
PERSONAL_FIELDS: Final[frozenset[str]] = (
    frozenset(
        {
            "theme",
            "font_size",
            "table_row_height_mode",
            "main_menu_form",
            "reduced_motion",
            "duration_display",
            "review_evidence_drawer",
            "review_row_hover",
            "review_why_pane_start",
            "review_k_key",
            "review_start_state",
            "windows_notifications",
            "notification_sounds",
            "diagnostics_enabled",
            "diagnostics_file_kib",
            "update_check_schedule",
            "update_check_releases",
            "sqlite_auto_update",
        }
    )
    | V0852_HOME_PROFILE_FIELDS
)
# The Assistant's portable choices: whether it is offered, who answers, its Claude model and what
# it may send. Like Network privacy they are the user's consent, so no profile sets them and
# they never count as changed from one.
ASSISTANT_FIELDS: Final[frozenset[str]] = V08XI_PROFILE_FIELDS
# What a profile never holds (see the module docstring).
_NEVER_IN_A_PROFILE: Final[frozenset[str]] = frozenset(
    {
        *_MACHINE_LOCAL_FIELDS,
        *PERSONAL_FIELDS,
        *ASSISTANT_FIELDS,
        "online_lookup_enabled",
        "settings_starting_profile",
        "settings_show_advanced",
    }
)
# The settings a profile gives a value to, in UserSettings order.
PROFILE_FIELDS: Final[tuple[str, ...]] = tuple(
    field
    for field in UserSettings.model_fields
    if field not in _NEVER_IN_A_PROFILE and not field.endswith("_credential_ref")
)
_DEFAULTS: Final = UserSettings()


def preset(key: str) -> SettingsPreset:
    """The profile stored as ``key``; Recommended for an unknown key."""

    return PRESETS_BY_KEY.get(key, PRESETS_BY_KEY[DEFAULT_PRESET])


def preset_value(key: str, field: str) -> Any:
    """The value profile ``key`` gives ``field``: its own, else today's default."""

    values = preset(key).values
    return values[field] if field in values else getattr(_DEFAULTS, field)


def changed_from_profile(settings: UserSettings, key: str | None = None) -> tuple[str, ...]:
    """The settings whose value differs from the profile's (``key``, else the chosen one)."""

    chosen = settings.settings_starting_profile if key is None else key
    return tuple(
        field for field in PROFILE_FIELDS if getattr(settings, field) != preset_value(chosen, field)
    )


def apply_preset(
    settings: UserSettings, key: str, fields: Iterable[str] | None = None
) -> UserSettings:
    """``settings`` with profile ``key`` chosen and its values set: every profile setting, or
    only ``fields`` (resetting those to the profile). Validated like any other change."""

    chosen = preset(key).key
    names = PROFILE_FIELDS if fields is None else tuple(f for f in fields if f in PROFILE_FIELDS)
    update: dict[str, Any] = {field: preset_value(chosen, field) for field in names}
    if fields is None:
        update["settings_starting_profile"] = chosen
    return UserSettings.model_validate({**settings.model_dump(), **update})


WORKLOAD_FIELDS: Final = (
    "worker_processes",
    "nas_read_lanes",
    "duplicate_copies_analysis_workers",
    "conversion_workers",
    "decode_verify_workers",
)


def workload_choices(settings: UserSettings) -> dict[str, dict[str, int]]:
    """Preview the existing five settings. A preset is never a second stored limit."""
    return {
        "own": {key: getattr(settings, key) for key in WORKLOAD_FIELDS},
        "quiet": dict.fromkeys(WORKLOAD_FIELDS, 1),
        "balanced": {key: getattr(_DEFAULTS, key) for key in WORKLOAD_FIELDS},
        "fast": dict(zip(WORKLOAD_FIELDS, (0, 16, 6, 12, 12), strict=True)),
    }


def write_safety_changes(settings: UserSettings, key: str) -> dict[str, Any]:
    """Only the protective parts of this starting profile that would change.

    A full profile may grant automation, move files or remove a question. Never
    inherit such a change here, even if a profile gains new overrides later.
    """

    protective = {
        "backup_strategy": "full_file",
        "apply_changes_immediately": False,
        "confirm_full_auto_processing": True,
        "confirm_artwork_replacement": True,
        "batch_failure_policy": "stop",
        "rehearse_tag_writes": True,
        "path_update_mode": "keep_current",
    }
    changes = {
        field: value
        for field, value in protective.items()
        if preset_value(key, field) == value and getattr(settings, field) != value
    }
    days = preset_value(key, "backup_retention_days")
    if days > settings.backup_retention_days:
        changes["backup_retention_days"] = days
    return changes


def presets_report(settings: UserSettings) -> dict[str, Any]:
    """Every profile with its values, the chosen one and what differs from it (read-only)."""

    chosen = preset(settings.settings_starting_profile).key
    current = settings.model_dump(mode="json")
    profile = apply_preset(settings, chosen).model_dump(mode="json")
    return {
        "chosen": chosen,
        "changed_from_profile": [
            {"setting": field, "value": current[field], "profile_value": profile[field]}
            for field in changed_from_profile(settings, chosen)
        ],
        "presets": [
            {
                "key": item.key,
                "label": item.label,
                "summary": item.summary,
                "values": dict(item.values),
                "write_safety": [
                    {"setting": field, "value": current[field], "profile_value": value}
                    for field, value in write_safety_changes(settings, item.key).items()
                ],
            }
            for item in SETTINGS_PRESETS
        ],
        "profile_fields": len(PROFILE_FIELDS),
        "workload": workload_choices(settings),
    }


__all__ = [
    "ASSISTANT_FIELDS",
    "DEFAULT_PRESET",
    "PERSONAL_FIELDS",
    "PRESETS_BY_KEY",
    "PROFILE_FIELDS",
    "SETTINGS_PRESETS",
    "WORKLOAD_FIELDS",
    "SettingsPreset",
    "apply_preset",
    "changed_from_profile",
    "preset",
    "preset_value",
    "presets_report",
    "workload_choices",
    "write_safety_changes",
]
