"""The detailed explanation of one setting.

``SettingReference.governs`` (``ui/documentation_business_logic.py``) is the one-line summary of
a setting. ``SettingDetails`` is the long form a user reads to understand the logic: what the
setting decides and which operations read it, every value and its concrete effect, the default
and why, an example, the settings it works with, when to change it, and what never changes
whatever the value. The desktop shows it behind the info button of each Settings row
(``ui/setting_info.py``; a ``row_only`` row has no button, F1 opens it), the Settings search
matches it, the in-app Documentation lists it under
*Settings in detail*, and the settings pages of ``docs/business-logic/settings/`` (one per
Settings group) carry the same text (``scripts/settings_details.py``).

Texts are plain sentences. A word between backticks (a setting key, an operation, an outcome
code) is rendered as code; nothing else is markup.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SettingOption:
    """One value of a setting and what BeatNeat then does or does not do."""

    # The choice as Settings shows it: "On", "Off", a combo box entry, or a range of a number.
    name: str
    # What BeatNeat then does, on which operations.
    effect: str
    # The stored value of an enumerated choice, as settings profiles, ``settings.get`` and
    # ``settings.update`` name it ("hold_track"); empty for switches, numbers and text.
    value: str = ""


@dataclass(frozen=True, slots=True)
class SettingDetails:
    """What a setting decides, each value's effect, its default, interactions and limits."""

    # What the setting decides and which operations read it (Full Auto, Review, Apply, Plex
    # sync, research, artwork, duplicates, ...).
    decides: str
    # Every value (both states of a switch, every choice of a list, the ends of a range).
    options: tuple[SettingOption, ...]
    # The default and why it is the default.
    default: str
    # The settings it depends on or affects; empty when it stands alone.
    interactions: str
    # When to change it.
    when_to_change: str
    # What never changes whatever the value (the safety rules it cannot weaken).
    safety: str
    # The topic when two settings share one Settings row ("Fanart.tv credential reference");
    # empty: the row's label.
    title: str = ""
    # One concrete example of the setting at work (for a curation rule: a song, its releases and
    # what each choice gives it); may be empty for other settings. Every curation rule's setting
    # has one (docs/album-choice-rules.md, "Every rule and its setting").
    example: str = ""
    # True when the informational adds nothing the row cannot show beyond the default and the
    # scope ("This computer only"): the row shows its default as a chip and has no info button;
    # F1, Shift+F1, the Settings search and Documentation > Settings in detail still open the
    # text. tests/unit/test_v0861_info_button_rule.py fails when an informational that only repeats
    # its row keeps its button, and when a row without one cannot reach its details.
    row_only: bool = False

    def option_values(self) -> frozenset[str]:
        """The stored values the options name (enumerated choices only)."""

        return frozenset(option.value for option in self.options if option.value)

    def texts(self) -> tuple[str, ...]:
        """Every sentence of the informational, in reading order."""

        return (
            self.decides,
            *(f"{option.name}: {option.effect}" for option in self.options),
            self.default,
            *((self.example,) if self.example else ()),
            self.interactions,
            self.when_to_change,
            self.safety,
        )


def on(effect: str) -> SettingOption:
    """The checked state of a switch."""

    return SettingOption("On", effect)


def off(effect: str) -> SettingOption:
    """The cleared state of a switch."""

    return SettingOption("Off", effect)


def choice(value: str, name: str, effect: str) -> SettingOption:
    """One entry of a list: its stored ``value``, the ``name`` Settings shows, its effect."""

    return SettingOption(name, effect, value)


def level(name: str, effect: str) -> SettingOption:
    """A value or range of a number or a text setting ("1-99", "Empty", "A folder path")."""

    return SettingOption(name, effect)


__all__ = ["SettingDetails", "SettingOption", "choice", "level", "off", "on"]
