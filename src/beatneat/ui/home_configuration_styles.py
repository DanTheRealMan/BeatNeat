"""Stylesheet rules of Home's Configuration and health card (0.8.59, ``home_configuration_panel``).

``shell_styles.shell_stylesheet`` appends these rules with the same token dictionary, so every
colour is a theme token and every type style comes from the type scale; Daylight and Midnight
style the same selectors. Nothing here is amber (amber marks only controls that change files):
"needs you" is the ``danger`` outline on ``danger_bg``, a failing check a solid ``danger`` tile,
a working check ``ok``, a check shown for information ``accent`` and one that is off ``muted``.

Every selector starts at the card (``QFrame#homeConfiguration``), so the card's rules win over
the panel-wide "labels are transparent" rule in ``shell_styles``.

0.8.62: the needs' rows (``home_configuration_panel.NeedRow``) are also listed in the Needs you
list (``ui/needs_you.py``): their rules (``_NEED_ROWS``) are written once for each place
(``need_rows_stylesheet``).
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_CARD: Final = Template(
    """
    QFrame#homeConfiguration QWidget#homeConfigurationGroup,
    QFrame#homeConfiguration QWidget#homeConfigurationDetails {
        background: transparent;
        border: 0;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationReady {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationReadyTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationReady QFrame#homeConfigurationNeed:hover {
        border-color: $accent;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationNeeds {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $panel_radius;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationNeedsTitle {
        color: $danger;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationNeedsCaption,
    QFrame#homeConfiguration QLabel#homeConfigurationAge {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationDetail {
        color: $text2;
        font-size: $font_label;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationIcon {
        color: $muted;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationIcon[iconTone="ok"] {
        color: $ok;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationIcon[iconTone="info"],
    QFrame#homeConfiguration QLabel#homeConfigurationIcon[iconTone="accent"] {
        color: $accent;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationAllWorking {
        background: $ok_bg;
        border: 0;
        border-radius: $panel_radius;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationAllWorkingTitle {
        color: $ok;
        font-weight: 600;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationAllWorkingCaption {
        color: $text2;
        font-size: $font_caption;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationGroupHeader {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationGroupHeader[first="true"] {
        border-top: 0;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationGroupHeader[foldable="true"]:hover {
        background: $raised;
    }
    QFrame#homeConfiguration QFrame#homeConfigurationGroupHeader[foldable="true"]:focus {
        border: 2px solid $focus;
        border-radius: 6px;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationGroupChevron {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationGroupTitle {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationGroupWorking {
        color: $ok;
        font-size: $font_caption;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationGroupQuiet {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationGroupNeeds {
        color: $danger;
        font-size: $font_caption;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationGroupDot {
        color: $line_strong;
        font-size: $font_caption;
    }
    QFrame#homeConfiguration QPushButton#homeConfigurationRow {
        background: transparent;
        border: 2px solid transparent;
        border-radius: 6px;
        padding: 0;
        text-align: left;
        qproperty-guideColor: $line;
    }
    QFrame#homeConfiguration QPushButton#homeConfigurationRow[clickable="true"]:hover {
        background: $raised;
    }
    QFrame#homeConfiguration QPushButton#homeConfigurationRow:focus {
        border: 2px solid $focus;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationLabel {
        color: $text;
        font-weight: 600;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationLabel[hot="true"] {
        color: $accent;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationState {
        color: $text2;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationState[tone="info"] {
        color: $accent;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationState[tone="off"] {
        color: $muted;
    }
    QFrame#homeConfiguration QLabel#homeConfigurationTag {
        background: $accent_bg;
        color: $accent;
        border: 0;
        border-radius: $badge_radius;
        padding: 1px 7px;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeConfiguration QProgressBar#homeConfigurationMeter {
        background: $sunk;
        border: 0;
        border-radius: 3px;
        min-height: 6px;
        max-height: 6px;
    }
    QFrame#homeConfiguration QProgressBar#homeConfigurationMeter::chunk {
        background: $ok;
        border-radius: 3px;
    }
    """
)


# A need's row: in the card, and in the Needs you list (0.8.62). ``$scope`` is the place.
_NEED_ROWS: Final = Template(
    """
    $scope QWidget#homeConfigurationNeedWords,
    $scope QWidget#homeConfigurationWhen {
        background: transparent;
        border: 0;
    }
    $scope QLabel#homeConfigurationDueNote {
        color: $muted;
        font-size: $font_caption;
    }
    $scope QFrame#homeConfigurationNeed {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    $scope QFrame#homeConfigurationNeed:hover {
        border-color: $danger;
    }
    $scope QFrame#homeConfigurationNeed:focus {
        border: 2px solid $focus;
    }
    $scope QLabel#homeConfigurationNeedTitle {
        color: $text;
        font-weight: 600;
    }
    $scope QLabel#homeConfigurationNeedWhy {
        color: $text2;
        font-size: $font_label;
    }
    $scope QLabel#homeConfigurationDue {
        color: $danger;
        font-size: $font_label;
        font-weight: 600;
    }
    $scope QLabel#homeConfigurationNeedTile[tone="ready"] {
        background: $raised;
        color: $muted;
        border: 0;
        border-radius: $control_radius;
    }
    $scope QLabel#homeConfigurationNeedTile[tone="need"] {
        background: $surface;
        border: 2px solid $danger;
        border-radius: 9px;
        color: $danger;
    }
    $scope QLabel#homeConfigurationNeedTile[tone="failing"] {
        background: $danger;
        border: 2px solid $danger;
        border-radius: 9px;
        color: $surface;
    }
    $scope QLabel#homeConfigurationIcon[iconTone="need"] {
        color: $danger;
    }
    $scope QPushButton#homeConfigurationFixButton {
        color: $text;
        font-weight: 600;
        min-height: 0;
        padding: 4px 10px;
    }
    """
)


def need_rows_stylesheet(tokens: Mapping[str, str], scope: str) -> str:
    """The rules of a need's row inside ``scope`` (a selector: the card, the Needs you list)."""

    return _NEED_ROWS.substitute(tokens, scope=scope).strip() + "\n"


def configuration_stylesheet(tokens: Mapping[str, str]) -> str:
    """The card's rules for one theme's token dictionary."""

    return (
        _CARD.substitute(tokens).strip()
        + "\n"
        + need_rows_stylesheet(tokens, "QFrame#homeConfiguration")
    )


__all__ = ["configuration_stylesheet", "need_rows_stylesheet"]
