"""The guide's setting destinations, independent of live values or widgets."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE, SettingReference
from beatneat.ui.documentation_model import SettingsLink
from beatneat.ui.settings_layout import GROUP_KEYS, GROUPS_BY_KEY, SettingPlacement, placement

# For topics spanning multiple categories whose guide ID differs from the category key.
_MAIN_GROUP = {
    "audio-integrity": "safety",
    "lossless-conversion": "audio",
    "providers": "identification",
    "deep-research": "identification",
    "apply": "safety",
    "cover-only": "covers",
    "cover-facts": "covers",
    "trim-songs": "audio",
    "split-albums": "audio",
    "tool-backup-compare": "audio",
    "settings": "appearance",
    "maintenance": "updates",
    "your-data": "safety",
}


@cache
def setting_references_by_control() -> dict[str, tuple[SettingReference, ...]]:
    """The settings each Settings control edits (two settings can share one control's row)."""

    by_control: dict[str, list[SettingReference]] = {}
    for reference in SETTINGS_REFERENCE:
        by_control.setdefault(reference.control, []).append(reference)
    return {control: tuple(references) for control, references in by_control.items()}


def setting_for_link(link: SettingsLink) -> SettingReference | None:
    """The setting a guide's settings link opens, when it opens a setting (not a button)."""

    for reference in setting_references_by_control().get(link.control, ()):
        if reference.tab == link.tab:
            return reference
    return None


@dataclass(frozen=True, slots=True)
class RelatedSetting:
    link: SettingsLink
    reference: SettingReference | None
    place: SettingPlacement

    @property
    def name(self) -> str:
        return self.reference.topic if self.reference else self.link.label


@dataclass(frozen=True, slots=True)
class RelatedGroup:
    key: str
    rows: tuple[RelatedSetting, ...]

    @property
    def label(self) -> str:
        return GROUPS_BY_KEY[self.key].label


def _destination(link: SettingsLink) -> RelatedSetting:
    reference = setting_for_link(link)
    if reference is not None:
        return RelatedSetting(link, reference, reference.placement)
    # Buttons share a row with a setting or sit inside the maintenance group.
    if link.control in {"clearAllBackupsButton", "reviewBackupRetentionButton"}:
        key = "backup_retention_days"
    elif link.tab == "appearance_diagnostics":
        key = "@recoveryMaintenanceGroup"
    else:
        key = f"@{link.control}"
    return RelatedSetting(link, None, placement(key, link.tab))


def _order(row: RelatedSetting) -> tuple[bool, int, int]:
    place = row.place
    sections = GROUPS_BY_KEY[place.group].sections
    section = next(i for i, item in enumerate(sections) if item.key == place.section)
    return not place.essential, section, place.position


@cache
def grouped_settings(topic: str, links: tuple[SettingsLink, ...]) -> tuple[RelatedGroup, ...]:
    """The page's group first, then Settings rail order. Keep action ties in guide order."""
    groups: dict[str, list[RelatedSetting]] = {}
    for link in links:
        row = _destination(link)
        groups.setdefault(row.place.group, []).append(row)
    main = _MAIN_GROUP.get(topic, topic)
    return tuple(
        RelatedGroup(key, tuple(sorted(groups[key], key=_order)))
        for key in sorted(GROUP_KEYS, key=lambda key: key != main)
        if key in groups
    )


def settings_names(
    topic: str, links: tuple[SettingsLink, ...]
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Names only for static guides. Never ask for the reader's settings."""
    return tuple(
        (group.label, tuple(row.name for row in group.rows))
        for group in grouped_settings(topic, links)
    )


def preview_groups(groups: tuple[RelatedGroup, ...]) -> tuple[RelatedGroup, ...]:
    """Choose four essentials across groups before filling spare places with advanced rows."""
    rows = [row for group in groups for row in group.rows]
    if len(rows) <= 5:
        return groups
    preview = sorted(rows, key=lambda row: not row.place.essential)[:4]
    return tuple(
        RelatedGroup(group.key, shown)
        for group in groups
        if (shown := tuple(row for row in group.rows if row in preview))
    )
