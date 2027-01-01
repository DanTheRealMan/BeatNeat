"""Styles of the Activity and Tools workspaces (0.8.9, Activity and Tools).

``theme.stylesheet_for_theme`` appends this block and passes the same token dictionary, so every
colour is a theme token and every size comes from the type scale. Amber (``write_*``) marks only
what changes files: a write row's glyph in Activity (with its Undo button, styled by the shared
``kind="write"`` rule) and a tool's Apply and Undo. Problems are red (``danger``): the
interrupted-changes banner and a tool's failure message. The current step is indigo.

0.9.9: the redesigned tool pages have their own rules (``tool_page_styles.py``).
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
    QWidget#toolsHubContent, QWidget#toolsCheckup, QWidget#toolsCheckupHead,
    QWidget#toolsCheckupHeadWords, QWidget#toolsCheckupContent, QScrollArea#toolsCheckupScroll,
    QWidget#toolsCheckupWords, QWidget#toolsDeepCheckWords, QWidget#toolsButtons,
    QWidget#toolsFilters, QWidget#toolsResults, QWidget#toolsClosest, QWidget#toolsGroupRows,
    QWidget#toolsGroupTitle, QWidget#toolRowWords, QWidget#toolRowFacts,
    QWidget#toolsResultWords, QWidget#toolsClear, QWidget#toolsOldClear, QWidget#toolsOutside,
    QWidget#toolsFindingWhen, QWidget#toolsFindingAction, QWidget#toolsFindingActionColumn,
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
    QLabel#activityTitle, QLabel#toolsTitle, QLabel#toolRunTitle, QLabel#toolsCheckupPageTitle {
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
    QLabel#toolsFinderKeys {
        color: $text2;
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: 4px;
        padding: 1px 6px;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame[toolsGroup="true"], QFrame#toolsResultList, QFrame#toolsCheckupHeader,
    QFrame#toolsFindingList, QFrame#toolsCheckupFirst, QFrame#toolsDeepCheckPanel,
    QFrame[toolsBanner="plain"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame[toolsBanner="accent"] {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $panel_radius;
    }
    QFrame[toolsBanner="danger"] {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $panel_radius;
    }
    QFrame[toolsBanner="ok"] {
        background: $ok_bg;
        border: 1px solid $ok;
        border-radius: $panel_radius;
    }
    QLabel#toolsBannerWords, QLabel#toolsCheckupProgressTitle, QLabel#toolsDialogText {
        color: $text;
        background: transparent;
    }
    QLabel#toolsCheckupProgressTitle, QLabel#toolsCheckupTitle, QLabel#toolsFindingWhat {
        color: $text;
        background: transparent;
        font-weight: 600;
    }
    QLabel#toolsCheckupLine, QLabel#toolsFindingName, QLabel#toolsFindingChecked,
    QLabel#toolsCheckupStatus, QLabel#toolsFactWords, QLabel#toolsPlexSetupText,
    QLabel#toolsNoneHere, QLabel#toolsClosestLabel {
        color: $text2;
        background: transparent;
    }
    QLabel#toolsCheckupLine, QLabel#toolsFindingName, QLabel#toolsPlexSetupText {
        font-size: $font_caption;
    }
    QPushButton#toolsGroupHeader, QPushButton[toolRow="true"], QPushButton[toolsResult="true"] {
        background: transparent;
        border: 0;
        border-radius: 0;
        min-height: 0;
        padding: 0;
        text-align: left;
    }
    QPushButton#toolsGroupHeader {
        border-radius: $panel_radius;
    }
    QPushButton[toolRow="true"] {
        border-top: 1px solid $line;
    }
    QPushButton#toolsGroupHeader:hover, QPushButton[toolRow="true"]:hover,
    QPushButton[toolsResult="true"]:hover {
        background: $raised;
    }
    QPushButton#toolsGroupHeader:focus, QPushButton[toolRow="true"]:focus,
    QPushButton[toolsResult="true"]:focus {
        border: 2px solid $focus;
    }
    QPushButton[toolsResult="true"][chosen="true"] {
        background: $accent_bg;
        border-radius: 8px;
    }
    QLabel#toolsGroupHeading {
        color: $text;
        background: transparent;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#toolRowImpact, QLabel#toolRowStatus,
    QLabel#toolRowName, QLabel#toolsResultName, QLabel#toolsDialogTitle, QLabel#toolsNoMatch {
        color: $text;
        background: transparent;
    }
    QLabel#toolsDialogTitle, QLabel#toolsNoMatch {
        font-weight: 600;
    }
    QLabel#toolRowCaption, QLabel#toolRowWhat, QLabel#toolsResultWhat,
    QLabel#toolRowArrow, QLabel#toolsGroupArrow {
        color: $muted;
        background: transparent;
    }
    QLabel#toolsSearchKeys {
        color: $muted;
        background: transparent;
        font-size: $font_caption;
    }
    QLabel#toolFactBadge {
        color: $text2;
        background: $raised2;
        border: 1px solid $raised2;
        border-radius: 9px;
        padding: 2px 9px;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#toolFactBadge[hint="true"] {
        background: transparent;
        border-color: $line_strong;
    }
    QFrame#toolsPlexSetupNote {
        background: $raised;
        border: 0;
        border-top: 1px solid $line;
        border-radius: 0;
    }
    QFrame#toolsCheckupHeader QLabel, QFrame[toolsFinding="true"] QLabel {
        background: transparent;
    }
    QLabel#toolsCheckupHeading {
        color: $muted;
        background: transparent;
        font-size: $font_label;
        font-weight: 700;
        letter-spacing: 1px;
    }
    QFrame#toolsFindingColumns {
        background: $raised;
        border: 0;
        border-bottom: 1px solid $line;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
    }
    QLabel#toolsFindingColumn {
        color: $text2;
        background: transparent;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame[toolsFinding="true"] {
        background: transparent;
        border: 0;
        border-bottom: 1px solid $line;
    }
    QFrame[toolsFinding="true"][last="true"] {
        border-bottom: 0;
    }
    QLabel#toolsFindingCount {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame[toolsFinding="true"] QLabel#toolsSuggestionBadge {
        color: $accent;
        background: $accent_bg;
        border-radius: 9px;
        padding: 2px 9px;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame[toolsFinding="true"] QLabel#toolFactBadge {
        background: transparent;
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
    QFrame#toolRunStepCard[writes="true"][step="todo"] {
        border: 1px solid transparent;
        color: $write_text;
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
