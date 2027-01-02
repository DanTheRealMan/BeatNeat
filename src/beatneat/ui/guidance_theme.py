"""Styles of the Help panel, the guided tour, the first-run setup and the Assistant panel.

``theme.stylesheet_for_theme`` appends this block to the token-generated stylesheet and passes
it the same token dictionary, so every colour is a theme token and every type style comes from
the type scale: the bundled families with their Windows fallbacks (``family_display``,
``family_text``, ``family_mono``) at the sizes the Text size sets (``font_title``,
``font_heading``, ``font_label``, ``font_caption``, ``font_key``). The generic button kinds
(``primary``, ``quiet``) and the focus ring come from the theme's own rules; this block only adds
what these surfaces need beyond them.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QFrame#helpPanel {
        background: $surface;
        border: 0;
        border-left: 1px solid $line;
    }
    QFrame#helpPanel QWidget#helpContent, QFrame#helpPanel QScrollArea#helpScroll {
        background: $surface;
        border: 0;
    }
    QFrame#helpPanel QFrame#helpFooter {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
    }
    QWidget#helpKeyHints, QWidget#keyHint, QWidget#legendView,
    QLabel#helpPanelLabel, QLabel#helpTopicTitle, QLabel#helpTopicIntro,
    QLabel#helpSectionLabel, QLabel#keyHintAction, QLabel#keyHintJoin, QLabel#helpKeyGroup,
    QLabel#helpSettingLocation, QLabel#helpSearchStatus,
    QWidget#legendView QLabel#legendIntro, QWidget#legendView QLabel#legendMeaning,
    QWidget#legendView QLabel#legendStateMeaning,
    QWidget#legendView QLabel#legendColorMeanings, QWidget#legendView QLabel#legendSectionTitle,
    QFrame#firstRunSteps QLabel, QFrame#firstRunSummary QLabel,
    QStackedWidget#firstRunPages, QWidget#firstRunWelcomePage, QWidget#firstRunFoldersPage,
    QWidget#firstRunIdentificationPage, QWidget#firstRunPlexPage, QWidget#firstRunSummaryPage,
    QWidget#firstRunAssistantPage, QScrollArea#firstRunAssistantScroll,
    QWidget#firstRunAssistantStep, QWidget#firstRunAssistantPart, QLabel#firstRunOptionNote,
    QLabel#firstRunStrong, QLabel#firstRunFieldLabel, QLabel#firstRunSentName,
    QDialog#firstRunDialog QRadioButton,
    QLabel#firstRunStepCount, QLabel#firstRunPageTitle, QLabel#firstRunWelcomeTitle,
    QLabel#firstRunBody, QLabel#firstRunNamesNote, QLabel#firstRunCaption, QLabel#firstRunStatus,
    QDialog#firstRunDialog QCheckBox {
        background: transparent;
    }
    QLabel#firstRunStrong, QFrame#firstRunOption QRadioButton {
        color: $text;
        font-weight: 600;
    }
    QLabel#firstRunOptionNote {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#firstRunFieldLabel, QLabel#firstRunSentName {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QLabel#helpPanelLabel, QLabel#helpSectionLabel, QLabel#firstRunStepsLabel {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QLabel#helpTopicTitle, QLabel#tourStepTitle, QLabel#firstRunPageTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#firstRunWelcomeTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#helpTopicIntro, QLabel#firstRunBody, QLabel#firstRunNamesNote {
        color: $text;
    }
    QLabel#tourStepBody {
        color: $text2;
    }
    QLabel#helpCaption, QLabel#tourStepCount, QLabel#firstRunCaption,
    QLabel#helpSearchStatus, QLabel#firstRunStepCount {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#helpSettingLocation {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#keyCap {
        color: $text;
        background: $raised;
        border: 1px solid $line_strong;
        border-bottom-width: 2px;
        border-radius: $key_radius;
        padding: 1px 6px;
        font-family: $family_mono;
        font-size: $font_key;
        font-weight: 600;
    }
    QLabel#keyHintJoin, QLabel#keyHintAction {
        color: $text2;
    }
    /* 0.8.65: the task a group of keys does (Review's keys in Help). */
    QLabel#helpKeyGroup {
        color: $text;
        font-family: $family_text;
        font-weight: 600;
        padding-top: 4px;
    }
    QFrame#helpPanel QPushButton[kind="quiet"] {
        text-align: left;
        padding: 4px 6px;
    }
    QFrame#helpPanel QPushButton[kind="quiet"]:focus {
        border: 2px solid $focus;
        padding: 3px 5px;
    }
    QFrame#helpPanel QWidget#helpHeader, QFrame#helpPanel QWidget#helpTitleBlock,
    QFrame#helpPanel QWidget#helpPoints, QFrame#helpPanel QWidget#helpSection,
    QFrame#helpPanel QWidget#helpWrapRow, QFrame#helpPanel QWidget#helpFolds,
    QFrame#helpPanel QWidget#helpScriptsBody, QFrame#helpPanel QWidget#helpSearchView,
    QFrame#helpPanel QWidget#helpSearchFilters, QFrame#helpPanel QWidget#helpValueGrid,
    QFrame#helpPanel QWidget[helpFold="true"], QFrame#helpPanel QWidget#helpSearchKeys,
    QLabel#helpCrumbPlace, QLabel#helpCrumbRest, QLabel#helpFullGuidePlace, QLabel#helpCaption,
    QLabel#helpDirection,
    QLabel#helpTopicAnswer, QLabel#helpTopicPoint, QLabel#helpPointGlyph, QLabel#helpBody,
    QLabel#helpTile, QLabel#helpCardTitle, QLabel#helpCardText, QLabel#helpRowName,
    QLabel#helpRowValue, QLabel#helpChoiceName, QLabel#helpChoiceTag, QLabel#helpChoiceEffect,
    QLabel#helpValueCaption, QLabel#helpDefaultValue, QLabel#helpProfileValue,
    QLabel#helpSettingSubtitle, QLabel#helpCalloutGlyph, QLabel#helpCalloutText,
    QLabel#helpFoldTitle, QLabel#helpFoldSummary, QLabel#helpResultTitle,
    QLabel#helpResultText, QLabel#helpResultKind, QWidget#helpChevron {
        background: transparent;
    }
    QFrame#helpPanel QScrollArea#helpSearchScroll, QFrame#helpPanel QWidget#helpSearchResults {
        background: $surface;
        border: 0;
    }
    QLabel#helpCrumbPlace {
        color: $text;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QLabel#helpCrumbRest, QLabel#helpFullGuidePlace, QLabel#helpValueCaption,
    QLabel#helpResultKind, QLabel#helpFoldSummary {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#helpPanel QPushButton[helpIconButton="true"] {
        background: transparent;
        border: 0;
        border-radius: $control_radius;
        padding: 0;
        min-height: 0;
    }
    QFrame#helpPanel QPushButton[helpIconButton="true"]:hover {
        background: $raised;
    }
    QFrame#helpPanel QPushButton[helpIconButton="true"]:focus {
        border: 2px solid $focus;
    }
    QFrame#helpPanel QToolButton#helpMoreButton {
        color: $text2;
        background: transparent;
        border: 0;
        border-radius: $control_radius;
        padding: 4px 8px;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#helpPanel QToolButton#helpMoreButton:hover {
        background: $raised;
    }
    QFrame#helpPanel QToolButton#helpMoreButton:focus {
        border: 2px solid $focus;
        padding: 2px 6px;
    }
    QFrame#helpPanel QToolButton#helpMoreButton::menu-indicator {
        image: none;
        width: 0;
    }
    QLabel#helpTopicAnswer {
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel#helpTopicPoint, QLabel#helpBody, QLabel#helpProfileValue {
        color: $text2;
    }
    QLabel#helpPointGlyph, QLabel#helpCalloutGlyph {
        color: $ok;
    }
    QFrame#helpSettingValues {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#helpNowValue {
        color: $accent2;
        background: $accent_bg;
        border-radius: $badge_radius;
        padding: 1px 8px;
        font-weight: 600;
    }
    QLabel#helpDefaultValue, QLabel#helpRowValue, QLabel#helpCardTitle, QLabel#helpFoldTitle,
    QLabel#helpResultTitle {
        color: $text;
        font-weight: 600;
    }
    QLabel#helpSettingSubtitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_body;
        font-weight: 600;
    }
    QFrame#helpChoice {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#helpChoice[current="true"] {
        background: $accent_bg;
        border: 1px solid $accent;
    }
    QLabel#helpChoiceDot {
        background: $surface;
        border: 2px solid $line_strong;
        border-radius: 7px;
    }
    QLabel#helpChoiceDot[current="true"] {
        border: 4px solid $accent;
    }
    QLabel#helpChoiceName, QLabel#helpRowName, QLabel#helpCalloutText {
        color: $text;
    }
    QLabel#helpChoiceTag {
        color: $accent2;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QLabel#helpChoiceEffect, QLabel#helpCardText, QLabel#helpResultText {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#helpNeverChanges {
        background: $ok_bg;
        border: 0;
        border-radius: $panel_radius;
    }
    QFrame#helpStillUnsure {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
    }
    QFrame#helpPanel QPushButton[helpCard="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
        padding: 0;
        min-height: 0;
        text-align: left;
    }
    QFrame#helpPanel QPushButton[helpCard="true"]:hover {
        background: $raised;
        border-color: $line_strong;
    }
    QFrame#helpPanel QPushButton[helpCard="true"]:focus {
        border: 2px solid $focus;
    }
    QWidget#helpChevron {
        color: $muted;
    }
    QFrame#helpPanel QPushButton[helpRow="true"] {
        background: transparent;
        border: 0;
        border-bottom: 1px solid $line;
        border-radius: 0;
        padding: 0;
        min-height: 0;
        text-align: left;
    }
    QFrame#helpPanel QPushButton[helpRow="true"]:hover {
        background: $raised;
    }
    QFrame#helpPanel QPushButton[helpRow="true"]:focus {
        border: 2px solid $focus;
        border-radius: $control_radius;
    }
    QFrame#relatedSettingsList {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#relatedSettingsList QFrame#relatedSettingsHeading,
    QFrame#relatedSettingsList QPushButton#relatedSettingsFold {
        background: $raised;
        border: 0;
        border-bottom: 1px solid $line;
        border-radius: 0;
        padding: 0;
    }
    QLabel#relatedSettingsGroupName, QLabel#relatedSettingsCount,
    QLabel#relatedSettingsAdvanced {
        background: transparent;
        color: $text2;
        font-size: $font_caption;
        font-weight: 600;
    }
    QLabel#relatedSettingsAdvanced {
        padding: 7px 12px 4px;
        border-bottom: 1px solid $line;
    }
    QFrame#relatedSettingsList QPushButton#helpSettingRow {
        background: transparent;
        padding: 0;
        border: 0;
        border-bottom: 1px solid $line;
        border-right: 1px solid $line;
        border-radius: 0;
    }
    QFrame#relatedSettingsList QLabel#helpRowName, QLabel#relatedSettingsValue,
    QWidget#relatedSettingsArrow {
        background: transparent;
        color: $text;
        font-weight: 400;
    }
    QFrame#relatedSettingsList QLabel#relatedSettingsValue, QWidget#relatedSettingsArrow {
        color: $text2;
    }
    QPushButton#relatedSettingsMore {
        background: transparent;
        border: 1px solid transparent;
        color: $accent;
        font-weight: 600;
        padding: 3px 8px;
    }
    QFrame#relatedSettingsList QPushButton#helpSettingRow:hover,
    QPushButton#relatedSettingsMore:hover,
    QFrame#relatedSettingsList QPushButton#relatedSettingsFold:hover {
        background: $raised2;
    }
    QFrame#relatedSettingsList QPushButton#helpSettingRow:focus,
    QPushButton#relatedSettingsMore:focus,
    QFrame#relatedSettingsList QPushButton#relatedSettingsFold:focus {
        border: 2px solid $focus;
        border-radius: $control_radius;
    }
    QFrame#helpPanel QPushButton#helpFoldHeader {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
        border-radius: 0;
        padding: 0;
        min-height: 0;
        text-align: left;
    }
    QFrame#helpPanel QPushButton#helpFoldHeader:hover {
        background: $raised;
    }
    QFrame#helpPanel QPushButton#helpFoldHeader:focus {
        border: 2px solid $focus;
        border-radius: $control_radius;
    }
    QFrame#helpPanel QPushButton[helpChip="true"] {
        color: $text2;
        background: $raised;
        border: 1px solid $line;
        border-radius: 12px;
        padding: 2px 10px;
        min-height: 0;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#helpPanel QPushButton[helpChip="true"]:checked {
        color: $accent2;
        background: $accent_bg;
        border-color: $accent;
        font-weight: 600;
    }
    QFrame#helpPanel QPushButton[helpChip="true"]:focus {
        border: 2px solid $focus;
        padding: 1px 9px;
    }
    QFrame#helpPanel QPushButton#helpSearchFilter {
        color: $text2;
        background: $surface;
        border: 1px solid $line;
        border-radius: 0;
        padding: 3px 10px;
        min-height: 0;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#helpPanel QPushButton#helpSearchFilter[filter="all"] {
        border-top-left-radius: $control_radius;
        border-bottom-left-radius: $control_radius;
    }
    QFrame#helpPanel QPushButton#helpSearchFilter[filter="keys"] {
        border-top-right-radius: $control_radius;
        border-bottom-right-radius: $control_radius;
    }
    QFrame#helpPanel QPushButton#helpSearchFilter:checked {
        color: $accent2;
        background: $accent_bg;
        border-color: $accent;
        font-weight: 600;
    }
    QFrame#helpPanel QPushButton#helpSearchFilter:focus {
        border: 2px solid $focus;
    }
    QFrame#helpPanel QPushButton#helpSearchResult {
        background: transparent;
        border: 0;
        border-radius: $control_radius;
        padding: 0;
        min-height: 0;
        text-align: left;
    }
    QFrame#helpPanel QPushButton#helpSearchResult[current="true"] {
        background: $accent_bg;
    }
    QFrame#helpPanel QPushButton#helpSearchResult:hover {
        background: $raised;
    }
    QFrame#helpPanel QPushButton#helpSearchResult:focus {
        border: 2px solid $focus;
    }
    QWidget#helpEdge {
        background: transparent;
        color: $line_strong;
    }
    QWidget#helpEdge:hover {
        background: $raised2;
    }
    QWidget#helpEdge:focus {
        background: $raised2;
        border: 2px solid $focus;
    }
    QFrame#helpPanel QPushButton[kind="quiet"][small="true"] {
        font-size: $font_caption;
        padding: 2px 4px;
    }
    QFrame#tourStep, QFrame#tourResumeOffer {
        background: $surface;
        border: 1px solid $accent;
        border-radius: $panel_radius;
    }
    QFrame#tourStep QLabel, QFrame#tourResumeOffer QLabel,
    QFrame#tourResumeOffer QCheckBox {
        background: transparent;
    }
    QFrame#tourTargetRing {
        background: transparent;
        border: 2px solid $accent;
        border-radius: $control_radius;
    }
    QFrame#firstRunSteps {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#firstRunStepItem {
        color: $text2;
        padding: 6px 8px;
        border-radius: $control_radius;
    }
    QLabel#firstRunStepItem[stepState="current"] {
        color: $text;
        background: $accent_bg;
        font-weight: 600;
    }
    QLabel#firstRunStepItem[stepState="done"] {
        color: $text;
    }
    QLabel#firstRunStatus[statusTone="ok"] {
        color: $ok;
    }
    QLabel#firstRunStatus[statusTone="danger"] {
        color: $danger;
    }
    QLabel#firstRunStatus[statusTone="neutral"] {
        color: $text2;
    }
    QFrame#firstRunOption {
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
    }
    QFrame#firstRunOption[chosen="true"] {
        background: $accent_bg;
        border-color: $accent;
    }
    QFrame#firstRunSummary, QFrame#firstRunSent {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#assistantPanel {
        background: $surface;
        border: 0;
        border-left: 1px solid $line;
    }
    QFrame#assistantPanel QScrollArea#assistantConversation,
    QFrame#assistantPanel QWidget#assistantMessages,
    QFrame#assistantPanel QStackedWidget#assistantPages,
    QFrame#assistantPanel QWidget#assistantSetupPage {
        background: $surface;
        border: 0;
    }
    QFrame#assistantPanel QLabel, QWidget#assistantLinks, QWidget#assistantQuestionRow,
    QWidget#assistantAnswerRow, QWidget#assistantProposalActions {
        background: transparent;
    }
    QLabel#assistantPanelLabel, QLabel#assistantSettingsHeading {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QLabel#assistantSeesLabel, QLabel#assistantPrivacyLine, QLabel#assistantActivity,
    QLabel#assistantAnswerNote, QLabel#assistantEmptyHint, QLabel#assistantStoppedNote,
    QLabel#assistantProposalStatus, QLabel#assistantPendingText {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QToolButton#assistantIdentityButton {
        color: $text;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        padding: 3px 8px;
    }
    QToolButton#assistantIdentityButton::menu-indicator {
        image: none;
        width: 0;
    }
    QFrame#assistantQuestion {
        background: $accent_bg;
        border: 0;
        border-radius: $panel_radius;
    }
    QFrame#assistantAnswer, QFrame#assistantPending, QFrame#assistantSetupCard {
        background: $raised;
        border: 0;
        border-radius: $panel_radius;
    }
    QLabel#assistantQuestionText, QLabel#assistantAnswerText, QLabel#assistantSetupBody,
    QLabel#assistantProposalReason, QLabel#assistantBannerText {
        color: $text;
    }
    QLabel#assistantSetupTitle, QLabel#assistantProposalTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#assistantProposalCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#assistantBanner {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $control_radius;
    }
    QFrame#assistantPanel QPushButton[kind="quiet"] {
        padding: 4px 6px;
    }
    QFrame#assistantPanel QPushButton[kind="quiet"]:focus {
        border: 2px solid $focus;
        padding: 3px 5px;
    }
    QPlainTextEdit#assistantInput {
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        padding: 4px 6px;
    }
    """
)


def guidance_stylesheet(tokens: Mapping[str, str]) -> str:
    """The rules for one theme: its colour tokens, geometry and type scale."""

    return _RULES.substitute(tokens).strip() + "\n"


__all__ = ["guidance_stylesheet"]
