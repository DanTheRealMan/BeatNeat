"""Styles of the redesigned tool pages (0.9.9).

``theme.stylesheet_for_theme`` appends this block with the tokens of its theme, so every color is
a theme token and every size comes from the type scale.

Amber (``write_*``) marks a change outside BeatNeat's own records: music files, Plex, another
media server. Indigo marks reading and changes to BeatNeat's own records. Red marks what cannot
be undone, removes something or went wrong. Every state also has words or a mark.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QWidget#toolPage, QWidget#toolPageContent, QScrollArea#toolPageScroll,
    QWidget#toolPageHeader, QWidget#toolPageTouches, QFrame#toolPageSteps,
    QFrame#toolRunPageSteps,
    QWidget#toolPageScope, QWidget#toolPageScopeCards, QWidget#toolPageFilters,
    QWidget#toolPageChips, QWidget#toolPageBelow, QWidget#toolPageBarButtons,
    QFrame#toolPageDone, QScrollArea#toolPageWhyScroll, QWidget#toolPageWhyBody,
    QWidget#toolPageWhyActions, QWidget#toolPageOutcomeActions {
        background: transparent;
        border: 0;
    }
    QLabel#toolPageTitle {
        color: $text;
        background: transparent;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#toolPageDescription, QLabel#toolPageCoverage, QLabel#toolPageNote,
    QLabel#toolPageStale,
    QLabel#toolPageRunNote, QLabel#toolPageProgressText, QLabel#toolPageApplyWhy,
    QLabel#toolPageDoneHint, QLabel#toolPageReadOnlyNote {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#toolPageTouch {
        color: $text2;
        background: $raised2;
        border: 1px solid $line;
        border-radius: 9px;
        padding: 2px 9px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#toolPageTouch[touch="reads"], QLabel#toolPageTouch[touch="records"] {
        background: transparent;
        border-color: $line_strong;
    }
    QLabel#toolPageTouch[touch="files"], QLabel#toolPageTouch[touch="plex"],
    QLabel#toolPageTouch[touch="server"] {
        color: $write_text;
        background: $write_soft;
        border-color: $write_text;
    }
    QLabel#toolPageTouch[touch="no_undo"] {
        color: $danger;
        background: transparent;
        border-color: $danger;
    }
    QFrame#toolPageStep {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#toolPageStep[writes="true"][step="todo"] {
        border: 1px solid transparent;
        color: $write_text;
    }
    QFrame#toolPageStep[step="now"] {
        background: $accent_bg;
        border: 1px solid $accent;
    }
    QFrame#toolPageStep[step="now"][writes="true"] {
        background: $write_soft;
        border: 1px solid $write_text;
    }
    QFrame#toolPageStep[step="stopped"] {
        background: $surface;
        border: 1px solid $danger;
    }
    QLabel#toolPageStepMark {
        color: $text2;
        background: $raised2;
        border-radius: 11px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#toolPageStepMark[step="done"] {
        color: $ok;
        background: $ok_bg;
    }
    QLabel#toolPageStepMark[step="now"] {
        color: $accent_ink;
        background: $accent;
    }
    QLabel#toolPageStepMark[step="now"][writes="true"] {
        color: $write_danger_text;
        background: $write_danger;
    }
    QLabel#toolPageStepMark[step="stopped"] {
        color: $danger;
        background: $danger_bg;
    }
    QLabel#toolPageStepName {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel#toolPageStepName[step="now"], QLabel#toolPageStepName[step="stopped"] {
        color: $text;
    }
    QLabel#toolPageStepFact {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#toolPageReadOnly {
        background: $raised;
        border: 1px dashed $line_strong;
        border-radius: $panel_radius;
    }
    QFrame#toolPageReadOnly QLabel {
        background: transparent;
    }
    QLabel#toolPageReadOnlyTitle, QLabel#toolPageHeadline, QLabel#toolPageRunTitle,
    QLabel#toolPageSelection, QLabel#toolPageWhyTitle {
        color: $text;
        background: transparent;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QFrame#toolPageScopeCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#toolPageScopeCard:hover {
        border-color: $line_strong;
    }
    QFrame#toolPageScopeCard[chosen="true"] {
        background: $accent_bg;
        border: 2px solid $accent;
    }
    QFrame#toolPageScopeCard QRadioButton {
        background: transparent;
        font-weight: 600;
    }
    QLabel#toolPageScopeNote {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QPushButton#toolPageChip {
        color: $text2;
        background: $surface;
        border: 1px solid $line;
        border-radius: 13px;
        padding: 3px 12px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QPushButton#toolPageChip:hover {
        background: $raised;
        border-color: $line_strong;
    }
    QPushButton#toolPageChip:checked {
        color: $accent;
        background: $accent_bg;
        border-color: $accent;
    }
    QPushButton#toolPageChip:focus {
        border: 2px solid $focus;
        padding: 2px 11px;
    }
    QFrame#toolPageSummary {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#toolPageSummary QLabel, QFrame#toolPageSummary QCheckBox,
    QFrame#toolPageSummary QRadioButton, QFrame#toolPageScopeCard QLabel,
    QFrame#toolPageScopeCard QCheckBox, QFrame#toolPageBar QCheckBox {
        background: transparent;
    }
    QFrame#toolPageRunLine {
        background: $surface;
        border: 1px solid $accent;
        border-radius: $panel_radius;
    }
    QFrame#toolPageRunLine[writes="true"] {
        background: $write_soft;
        border-color: $write_text;
    }
    QProgressBar#toolPageProgress[writes="true"]::chunk {
        background: $write_text;
    }
    QFrame#toolPageOutcome {
        background: $raised;
        border: 1px solid $line;
        padding: 1px;
        border-radius: $panel_radius;
    }
    QFrame#toolPageOutcome[outcome="ok"] {
        background: $ok_bg;
        border-color: $ok;
    }
    QFrame#toolPageOutcome[outcome="danger"] {
        background: $danger_bg;
        border-color: $danger;
    }
    QFrame#toolPageOutcome:focus {
        border: 2px solid $focus;
        padding: 0px;
    }
    QLabel#toolPageFileNames, QLabel#toolPageMessage {
        color: $text;
        background: transparent;
        font-family: $family_text;
        font-size: $font_body;
    }
    QLabel#toolPageOutcomeMark {
        color: $text2;
        background: $raised2;
        border-radius: 10px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#toolPageOutcomeMark[outcome="ok"] {
        color: $ok;
        background: transparent;
    }
    QLabel#toolPageOutcomeMark[outcome="danger"] {
        color: $danger;
        background: transparent;
    }
    QFrame#toolPageWhy {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QScrollArea#toolPageWhyScroll {
        border: 2px solid transparent;
        border-radius: $panel_radius;
    }
    QScrollArea#toolPageWhyScroll:focus {
        border: 2px solid $focus;
    }
    QFrame#toolPageWhy QLabel, QFrame#toolPageWhy QCheckBox, QFrame#toolPageWhy QRadioButton {
        background: transparent;
    }
    QLabel#toolPageWhyHeading {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#toolPageWhyTitle[empty="true"] {
        color: $text2;
        font-weight: 400;
    }
    QLabel#toolPageWhyPath, QLabel#toolPageWhyKey {
        color: $text2;
        font-size: $font_caption;
    }
    QLabel#toolPageWhyText, QLabel#toolPageWhyValue {
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
    }
    QFrame#toolPageWhy QLabel#toolPageWhyNote {
        color: $text2;
        background: $accent_bg;
        border-radius: 8px;
        padding: 8px 10px;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QWidget#toolPageWhyTechnical QLabel#toolPageWhyValue {
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QFrame#toolPageBar {
        background: $surface;
        border: 0;
        border-top: 1px solid $line;
    }
    QFrame#toolPageBar QLabel {
        background: transparent;
    }
    """
)


def tool_page_stylesheet(tokens: Mapping[str, str]) -> str:
    """The rules of the redesigned tool pages for one theme's tokens."""

    return _RULES.substitute(tokens)


__all__ = ["tool_page_stylesheet"]
