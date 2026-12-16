"""Stylesheet rules of Home's Your decisions and Recent activity cards (0.8.59).

``theme.stylesheet_for_theme`` appends these rules after the shell's (``shell_styles``) with the
same token dictionary, so nothing here names a colour or a face. The colours keep their design
roles: indigo (``accent``) for what waits for review, amber (``write_*``) only for the one stage
that writes and for Undo, green (``ok``) for what was written and verified, red (``danger``)
only for damaged files and for what failed; everything else is neutral.

The shell's ``QFrame#homeDecisions QLabel`` and ``QFrame#homeRecentChanges QLabel`` make every
label in the cards transparent, so a label with a background here names its card too. No rule
names a card's widgets in general (``QFrame#… QWidget``): that would also take the buttons'
colours (an object name outweighs a button's ``kind``).
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_HOME_CARDS: Final = Template(
    """
    QWidget#homeDecisionsHeader, QWidget#homeDecisionsFlow, QWidget#homeDecisionsQueues,
    QWidget#homeDecisionsEmpty, QWidget#homeDecisionsEstimateRow, QWidget#homeDecisionsPace,
    QWidget#homeDecisionsWeeksGroup, QWidget#homeDecisionStageHead, QWidget#homeDecisionQueueSpacer,
    QFrame#homeDecisionQueue {
        background: transparent;
        border: 0;
    }
    QFrame#homeDecisions QLabel#homeDecisionsTagline,
    QFrame#homeDecisions QLabel#homeDecisionsEstimate,
    QFrame#homeDecisions QLabel#homeDecisionsWeeks,
    QFrame#homeDecisions QLabel#homeAccuracyRefit,
    QFrame#homeDecisions QLabel#homeDecisionsFooterDot,
    QFrame#homeDecisions QLabel#homeDecisionLinkNote {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#homeDecisions QLabel#homeDecisionsQueuesLabel,
    QFrame#homeDecisions QLabel#homeDecisionsFooterLabel,
    QFrame#homeDecisions QLabel#homeDecisionLinkWord,
    QFrame#homeDecisions QLabel#homeDecisionStageName {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QFrame#homeDecisions QLabel#homeDecisionsMark,
    QFrame#homeDecisions QLabel#homeDecisionsFooterMark {
        color: $muted;
    }
    QFrame#homeDecisions QLabel#homeDecisionsAccuracyMark {
        color: $ok;
    }
    /* The path: To review (indigo), Approved (amber: the one stage waiting to write), Written. */
    QFrame#homeDecisionStage {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#homeDecisionStage[tone="accent"] {
        background: $accent_bg;
        border-color: $accent;
    }
    QFrame#homeDecisionStage[tone="write"] {
        background: $write_soft;
        border-color: $write_danger;
    }
    QFrame#homeDecisionStage[tone="ok"] {
        background: $ok_bg;
        border-color: $line;
    }
    QFrame#homeDecisionStage[idle="true"] {
        background: $surface;
        border: 1px dashed $line_strong;
    }
    QFrame#homeDecisions QLabel#homeDecisionStageNumber {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QFrame#homeDecisionStage[tone="accent"] QLabel#homeDecisionStageName,
    QFrame#homeDecisionStage[tone="accent"] QLabel#homeDecisionStageNumber {
        color: $accent;
    }
    QFrame#homeDecisionStage[tone="write"] QLabel#homeDecisionStageName,
    QFrame#homeDecisionStage[tone="write"] QLabel#homeDecisionStageNumber {
        color: $write_text;
    }
    QFrame#homeDecisionStage[tone="ok"] QLabel#homeDecisionStageName,
    QFrame#homeDecisionStage[tone="ok"] QLabel#homeDecisionStageNumber {
        color: $ok;
    }
    QFrame#homeDecisionStage[idle="true"] QLabel#homeDecisionStageName,
    QFrame#homeDecisionStage[idle="true"] QLabel#homeDecisionStageNumber {
        color: $muted;
    }
    QFrame#homeDecisions QLabel#homeDecisionStageCaption {
        color: $text2;
        font-size: $font_caption;
    }
    /* Each icon in its tinted circle; the stage icons sit on the surface. */
    QFrame#homeDecisions QLabel#homeDecisionStageDot {
        border-radius: 14px;
        background: $surface;
        color: $text2;
    }
    QFrame#homeDecisions QLabel#homeDecisionStageDot[tone="accent"] {
        color: $accent;
    }
    QFrame#homeDecisions QLabel#homeDecisionStageDot[tone="write"] {
        color: $write_text;
    }
    QFrame#homeDecisions QLabel#homeDecisionStageDot[tone="ok"] {
        color: $ok;
    }
    QFrame#homeDecisions QLabel#homeDecisionStageDot[tone="idle"] {
        color: $muted;
    }
    QFrame#homeDecisions QLabel#homeDecisionQueueDot {
        border-radius: 14px;
        background: $raised2;
        color: $text2;
    }
    QFrame#homeDecisions QLabel#homeDecisionQueueDot[tone="danger"] {
        background: $danger_bg;
        color: $danger;
    }
    QFrame#homeDecisions QLabel#homeDecisionQueueDot[tone="ok"] {
        border-radius: 18px;
        background: $ok_bg;
        color: $ok;
    }
    QFrame#homeDecisionQueue {
        border-top: 1px solid $line;
    }
    QFrame#homeDecisionQueue[sub="true"] {
        border-top: 0;
    }
    /* A count's tone (the damaged files' red) also matches the chips' QLabel[tone=...] rule:
       a count is no chip, so none of the chip's padding (a frame that narrows its text). */
    QFrame#homeDecisions QLabel#homeDecisionQueueNumber {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
        padding: 0;
    }
    QFrame#homeDecisions QLabel#homeDecisionQueueNumber[sub="true"] {
        font-size: $font_body;
    }
    QFrame#homeDecisions QLabel#homeDecisionQueueNumber[tone="danger"] {
        color: $danger;
    }
    QFrame#homeDecisions QLabel#homeDecisionQueueWords,
    QFrame#homeDecisions QLabel#homeDecisionsEmptyTitle {
        color: $text;
    }
    QFrame#homeDecisions QLabel#homeDecisionsEmptyTitle {
        font-weight: 600;
    }
    QFrame#homeDecisions QLabel#homeDecisionsEmptyDetail {
        color: $text2;
        font-size: $font_caption;
    }
    /* The quiet footer: your pace, the eight weeks, the model's accuracy. */
    QFrame#homeDecisionsFooter {
        background: $raised;
        border: 0;
        border-top: 1px solid $line;
        border-bottom-left-radius: 9px;
        border-bottom-right-radius: 9px;
    }
    QFrame#homeDecisions QLabel#homeApprovalPace, QFrame#homeDecisions QLabel#homeBulkApprovalPace {
        color: $text2;
    }
    /* Recent activity: the chips, the day labels, a run's row and its stripe. */
    QWidget#homeActivityChips, QWidget#homeChangesEmptyBox, QWidget#homeActivityKid,
    QWidget#homeActivityWords, QWidget#homeActivityActions, QWidget#homeActivitySpacer {
        background: transparent;
        border: 0;
    }
    QPushButton[homeChip="true"] {
        color: $text2;
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: 12px;
        padding: 3px 10px;
        min-height: 18px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QPushButton[homeChip="true"]:hover {
        background: $raised2;
    }
    QPushButton[homeChip="true"]:checked {
        color: $accent;
        background: $accent_bg;
        border-color: $accent;
    }
    QPushButton[homeChip="true"][empty="true"] {
        color: $muted;
        border-color: $line;
    }
    QPushButton[homeChip="true"]:focus {
        border: 2px solid $focus;
        padding: 2px 9px;
    }
    QFrame#homeRecentChanges QLabel#homeActivityDay {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
        padding: 6px 0 2px 18px;
    }
    QFrame#homeChangeRow[open="true"] {
        background: $raised;
        border-radius: 8px;
    }
    QFrame#homeRecentChanges QLabel#homeActivityKind {
        color: $text2;
    }
    QFrame#homeRecentChanges QLabel#homeActivityKind[tone="write"] {
        color: $write_text;
    }
    QFrame#homeRecentChanges QLabel#homeActivityKind[tone="plex"] {
        color: $accent;
    }
    QFrame#homeRecentChanges QLabel#homeActivityKind[tone="fail"] {
        color: $danger;
    }
    QFrame#homeChangeRow[tone="undo"] QLabel#homeChangeTitle {
        color: $text2;
    }
    QFrame#homeChangeRow[tone="fail"] QLabel#homeChangeDetail {
        color: $danger;
    }
    QFrame#homeRecentChanges QLabel#homeActivityCount {
        color: $text2;
        background: $raised2;
        border-radius: 8px;
        padding: 0 7px;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeChangeStateBadge {
        background: $raised2;
        border: 0;
        border-radius: 8px;
    }
    QFrame#homeChangeStateBadge[tone="fail"] {
        background: $danger_bg;
    }
    QFrame#homeRecentChanges QLabel#homeChangeState,
    QFrame#homeRecentChanges QLabel#homeChangeStateMark {
        color: $text2;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeRecentChanges QLabel#homeChangeState[tone="fail"],
    QFrame#homeRecentChanges QLabel#homeChangeStateMark[tone="fail"] {
        color: $danger;
    }
    QFrame#homeRecentChanges QLabel#homeActivityVerified {
        color: $ok;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeActivityKids {
        background: transparent;
        border: 0;
        border-left: 2px solid $line;
    }
    QFrame#homeRecentChanges QLabel#homeActivityKidTitle {
        color: $text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeRecentChanges QLabel#homeActivityKidDetail {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#homeActivityInterrupted {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: 8px;
    }
    QFrame#homeRecentChanges QLabel#homeActivityInterruptedMark {
        background: $surface;
        border-radius: 14px;
        color: $danger;
    }
    QFrame#homeRecentChanges QLabel#homeActivityInterruptedDetail {
        color: $text2;
        font-size: $font_caption;
    }
    QFrame#homeRecentChanges QLabel#homeChangesEmptyMark {
        background: $raised2;
        border-radius: 18px;
        color: $text2;
    }
    QFrame#homeRecentChanges QLabel#homeChangesEmpty[reading="false"] {
        color: $text;
        font-weight: 600;
    }
    QFrame#homeRecentChanges QLabel#homeChangesEmptyDetail {
        color: $muted;
        font-size: $font_caption;
    }
    """
)


def home_cards_stylesheet(tokens: Mapping[str, str]) -> str:
    """The two cards' rules for one theme's token dictionary (``theme.stylesheet_for_theme``)."""

    return _HOME_CARDS.substitute(tokens).strip() + "\n"


__all__ = ["home_cards_stylesheet"]
