"""Convert a saved choice a release retired, once, and say so in Activity (0.8.59).

A release can stop offering a choice: 0.8.59 retired ``apple_deezer`` of Store songs as evidence
(``research_catalog_identity_evidence``), because Deezer is not used to
identify songs. ``config.RETIRED_SETTING_VALUES`` names each retired choice and
the nearest choice it becomes. Every reader already sees the replacement
(``UserSettings._retired_settings``), so nothing breaks before this runs.

:func:`convert_retired_settings` runs in the writer's startup recovery (the desktop's and the
automation server's, only while it holds the writer lease): it saves the converted settings
document once and adds one Activity row under Tools, "Settings converted for this version", with
one line per converted setting (its Settings label, the old and new choice, and why). A document
with no retired choice is not written. A settings profile that holds one is converted on import
(``application/settings_profile``), and its preview lists the conversion.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from sqlalchemy.orm import Session, sessionmaker

from beatneat.config import RetiredSettingValue
from beatneat.db.settings_repository import UserSettingsRepository

TOOL: Final = "Settings"
TITLE: Final = "Settings converted for this version"

# The Settings label and the choice labels of each retired choice's setting, as Activity and the
# profile preview name them (the setting keys and choice values stay in the details).
_LABELS: Final[dict[str, str]] = {
    "research_catalog_identity_evidence": "Store songs as evidence",
}
_CHOICE_LABELS: Final[dict[tuple[str, str], str]] = {
    ("research_catalog_identity_evidence", "apple_deezer"): "Apple and Deezer",
    ("research_catalog_identity_evidence", "apple"): "Apple",
}


def setting_label(field: str) -> str:
    """The Settings label of a setting a retired choice belongs to (its key otherwise)."""

    return _LABELS.get(field, field)


def conversion_line(value: RetiredSettingValue) -> str:
    """'Apple and Deezer is now Apple. Deezer is not used to identify songs, ...'."""

    retired = _CHOICE_LABELS.get((value.field, value.retired), value.retired)
    replacement = _CHOICE_LABELS.get((value.field, value.replacement), value.replacement)
    return f"{retired} is now {replacement}. {value.reason}"


def record_conversions(
    session_factory: sessionmaker[Session], converted: Sequence[RetiredSettingValue]
) -> str | None:
    """Activity's row for the converted settings; its operation id, else ``None`` (best effort:
    a conversion that was saved is never undone by a refused note)."""

    from beatneat.application.tool_run_activity import record_summary

    if not converted:
        return None
    count = len(converted)
    noun = "setting" if count == 1 else "settings"
    return record_summary(
        session_factory,
        tool=TOOL,
        title=TITLE,
        summary=f"{count} saved {noun} no longer offered, changed to the nearest choice",
        entries=[(setting_label(value.field), conversion_line(value)) for value in converted],
    )


def convert_retired_settings(
    session_factory: sessionmaker[Session],
) -> tuple[RetiredSettingValue, ...]:
    """Save the settings document once with its retired choices converted, and note them in
    Activity; what was converted (nothing for a document without one)."""

    with session_factory.begin() as session:
        converted = UserSettingsRepository(session).convert_retired_values()
    if converted:
        record_conversions(session_factory, converted)
    return converted


__all__ = [
    "TITLE",
    "TOOL",
    "conversion_line",
    "convert_retired_settings",
    "record_conversions",
    "setting_label",
]
