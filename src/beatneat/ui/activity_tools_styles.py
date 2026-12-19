"""Styles of the Activity and Tools workspaces (0.8.9, Activity and Tools).

``theme.stylesheet_for_theme`` appends this block and passes the same token dictionary, so every
colour is a theme token and every size comes from the type scale. Amber (``write_*``) marks only
what changes files: a write row's glyph in Activity (with its Undo button, styled by the shared
``kind="write"`` rule) and a tool's Apply and Undo. Problems are red (``danger``): the
interrupted-changes banner and a tool's failure message. The current step is indigo.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QWidget#activityPage, QWidget#toolsPage, QWidget#activityFeedPage,
    QWidget#activityJournalPage, QWidget#toolsListPage, QWidget#toolRunPage,
    QScrollArea#activityScroll, QScrollArea#toolsScroll, QWidget#toolsList,
    QWidget#toolsHubContent, QWidget#toolsCheckup, QWidget#toolsCheckupMeasuring,
    QWidget#activityFilters, QWidget#toolRunProgressBox {
        background: transparent;
    }
    QFrame#audioTrimCopyOffer {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $panel_radius;
    }
    QFrame#audioTrimCopyOffer QLabel, QFrame#audioTrimCopyOffer QCheckBox {
        background: transparent;
    }
    QLabel#activityTitle, QLabel#toolsTitle, QLabel#toolRunTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#toolsIntro, QLabel#toolRunDescription, QLabel#toolsGroupNote, QLabel#activityStatus,
    QLabel#toolRunNote, QLabel#toolRunSelection, QLabel#toolRunFootnote,
    QLabel#toolRunProgressText, QLabel#activityEmpty {
        color: $muted;
        background: transparent;
    }
    QFrame#activityList {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#activityDayHeading {
        color: $muted;
        background: $raised;
        border-bottom: 1px solid $line;
        padding: 8px 16px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QFrame#activityRow, QFrame#activityRowSample {
        background: transparent;
        border: 0;
        border-bottom: 1px solid $line;
    }
    QFrame#activityRow:focus, QFrame#activityRowSample:focus {
        border: 2px solid $focus;
    }
    QFrame#activityRow QLabel, QFrame#activityRowSample QLabel {
        background: transparent;
    }
    QLabel#activityRowTitle {
        color: $text;
    }
    QLabel#activityTime, QLabel#activityRowDetail, QLabel#activityTrack,
    QLabel#activityJournalStep {
        color: $muted;
    }
    QFrame#activityRow[outcome="undone"] QLabel#activityRowTitle {
        color: $text2;
    }
    QFrame#activityRow QLabel#activityGlyph, QFrame#activityRowSample QLabel#activityGlyph {
        color: $text2;
        background: $raised2;
        border-radius: 8px;
    }
    QFrame#activityRow QLabel#activityGlyph[writes="true"],
    QFrame#activityRowSample QLabel#activityGlyph[writes="true"] {
        color: $write_text;
        background: $write_soft;
    }
    QFrame#activityRow QLabel#activityGlyph[kind="stopped"] {
        color: $danger;
        background: $danger_bg;
    }
    QFrame#activityRowDetails {
        background: $raised;
        border: 0;
        border-radius: 8px;
    }
    QFrame#activityRowDetails QLabel, QFrame#activityJournalSteps {
        background: transparent;
    }
    QToolButton#activityExpandButton {
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
    }
    QToolButton#activityExpandButton:hover {
        background: $raised2;
    }
    QToolButton#activityExpandButton:focus {
        border: 2px solid $focus;
    }
    QFrame#activityInterruptedBanner {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $panel_radius;
    }
    QFrame#activityInterruptedBanner QLabel {
        background: transparent;
    }
    QLabel#activityInterruptedTitle {
        color: $text;
    }
    QLabel#activityInterruptedText {
        color: $text2;
    }
    QFrame[toolsGroup="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame[toolsGroup="true"] QLabel {
        background: transparent;
    }
    QLabel#toolsGroupHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame[toolRow="true"] {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
    }
    QLabel#toolRowName {
        color: $text;
    }
    QLabel#toolRowWhat {
        color: $muted;
    }
    QFrame#toolsCheckupHeader, QFrame[toolsFinding="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#toolsCheckupHeader QLabel, QFrame[toolsFinding="true"] QLabel {
        background: transparent;
    }
    QLabel#toolsFindingCount {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#toolsCheckupHeading, QLabel#toolsCheckupRowHeading, QLabel#toolsFindingName {
        color: $text2;
        font-weight: 600;
    }
    QLabel#toolsCheckupStatus, QLabel#toolsCheckupChanged, QLabel#toolsFindingChecked,
    QLabel#toolsFindingDetail, QLabel#toolsCheckupDetail {
        color: $text2;
        font-size: $font_caption;
    }
    QToolButton#toolsCatalogToggle {
        background: $surface;
        color: $text2;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 3px 8px;
    }
    QToolButton#toolsCatalogToggle:hover {
        background: $raised;
    }
    QToolButton#toolsCatalogToggle:focus {
        border: 2px solid $focus;
    }
    QFrame#toolsPlexSetupNote {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#toolsPlexSetupNote QLabel {
        background: transparent;
        color: $text2;
    }
    QFrame#toolRunStepCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#toolRunStepCard[step="now"] {
        background: $accent_bg;
        border-color: $accent;
    }
    QFrame#toolRunStepCard[writes="true"] {
        border: 1px dashed $write_text;
    }
    QFrame#toolRunStepCard[step="now"][writes="true"] {
        background: $write_soft;
        border-color: $write_text;
    }
    QFrame#toolRunStepCard QLabel {
        background: transparent;
    }
    QLabel#toolRunStep[step="todo"], QLabel#toolRunStepMark[step="todo"] {
        color: $muted;
    }
    QLabel#toolRunStep[step="done"] {
        color: $ok;
    }
    QLabel#toolRunStep[step="now"], QLabel#toolRunStepMark[step="now"] {
        color: $accent;
        font-weight: 700;
    }
    QFrame#toolRunStepCard[writes="true"] QLabel[step="now"] {
        color: $write_text;
    }
    QLabel#toolRunHeadline {
        color: $text;
        background: transparent;
    }
    QLabel#toolRunMessage {
        color: $text;
        background: $raised;
        border: 1px solid $line;
        border-radius: 8px;
        padding: 8px 12px;
    }
    QLabel#toolRunMessage[tone="danger"] {
        background: $danger_bg;
        border-color: $danger;
    }
    QFrame#toolRunFooter {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
    }
    QFrame#toolRunFooter QLabel {
        background: transparent;
    }
    """
)


def activity_tools_stylesheet(tokens: Mapping[str, str]) -> str:
    """The Activity and Tools rules for one theme's tokens."""

    return _RULES.substitute(tokens)


__all__ = ["activity_tools_stylesheet"]
