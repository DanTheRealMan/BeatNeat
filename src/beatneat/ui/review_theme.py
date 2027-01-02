"""Styles of the Review workspace and the one write confirmation (0.8.5).

``theme.stylesheet_for_theme`` appends this block to the token-generated stylesheet and passes it
the same token dictionary, so every colour is a theme token and every size comes from the type
scale. Amber (``write_*``) marks only what changes files: the apply bar, the confirmation's write
summary and its write button. Problems are red (``danger``), the current choice and the next
action indigo (``accent``); everything else is neutral.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QComboBox[moodBand="known"] {
        background: $accent_bg;
        color: $text;
        border: 1px solid $line;
        border-radius: 6px;
        padding: 2px 6px;
    }
    QComboBox[moodBand="unknown"] {
        background: $raised;
        color: $text;
        border: 1px solid $line;
        border-radius: 6px;
        padding: 2px 6px;
    }
    QComboBox[moodBand]:focus {
        border: 2px solid $focus;
    }
    QFrame#reviewEvidenceDrawer {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    /* 0.8.58 (option D): the right column is two cards. 0.8.65: the Proposal card (with Why
       this proposal folded under its header) above the decisions card. */
    QFrame#reviewProposalPanel {
        background: transparent;
        border: 0;
    }
    QFrame#reviewProposalPanel QLabel, QFrame#reviewEvidenceDrawer QLabel,
    QFrame#reviewApplyBar QLabel, QWidget#reviewKeyHints, QWidget#reviewKeyHints QLabel,
    QWidget#reviewFilterChips, QWidget#reviewDecisionRow,
    QWidget#reviewProposalHeader, QWidget#reviewEvidenceHeader,
    QWidget#reviewProposalsTab, QLabel#reviewFilterCount,
    QWidget#candidatePickerRow, QLabel#candidatePickerLabel, QWidget#reviewMetadataProposal,
    QTabWidget#reviewQueueTabs, QTabWidget#reviewQueueTabs > QStackedWidget {
        background: transparent;
    }
    QScrollArea#reviewProposalScroll, QScrollArea#reviewEvidenceScroll,
    QWidget#reviewProposalContent, QWidget#reviewEvidenceContent {
        background: $surface;
        border: 0;
    }
    QScrollArea#reviewProposalScroll {
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#reviewChooseSong {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#reviewThisTrack { color: $text; font-weight: 600; }
    QLabel#reviewPromptTitle, QLabel#reviewProposalTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#reviewProposalArtist {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#reviewProposalPosition {
        color: $text2;
    }
    QLabel#reviewProposalSummary {
        color: $text2;
    }
    QLabel#reviewBecomes { color: $accent; font-weight: 600; }
    QWidget#reviewCoverPair { background: transparent; }
    QLabel#reviewCoverScope { color: $text2; }
    QFrame#reviewProposalPanel QWidget#currentCoverArtPanel { background: transparent; border: 0; }
    QFrame#reviewProposalPanel QLabel#proposedCoverArtTitle { margin-top: 0; }
    QFrame#reviewTagFold { border-top: 1px solid $line; background: transparent; }
    QLabel#reviewUnchanged { color: $muted; }
    QFrame#reviewProposalPanel QLabel#reviewWarningHeading { font-weight: 600; }
    QFrame#reviewProposalPanel QFrame#reviewChangeWarning {
        color: $text;
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $panel_radius;
        margin: 4px 0;
    }
    QComboBox#reviewCandidateComboBox {
        padding: 3px 8px;
    }
    QComboBox#reviewCandidateComboBox:focus {
        border: 2px solid $focus;
        padding: 2px 7px;
    }
    QFrame#reviewProposalPanel QWidget[proposalComparison="true"] {
        background: transparent;
    }
    /* 0.8.60: a check box on the Proposal card draws only its indicator. The
       window's background showed as a dark square behind each Keep box; its 24 x 24 px target
       is unchanged. */
    QFrame#reviewProposalPanel QCheckBox {
        background: transparent;
    }
    QLabel[proposalPolicyReason="true"] {
        color: $text2;
        font-size: $font_caption;
    }
    QFrame#reviewProposalPanel QLabel[proposalColumnHeading="true"] {
        color: $muted;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#reviewProposalPanel QLabel#proposalChangeMarker {
        color: $accent;
    }
    QFrame#reviewProposalPanel QLabel[proposalNow="true"] {
        color: $text2;
    }
    QFrame#reviewProposalPanel QLabel[proposalNow="true"][proposalDiff="true"] {
        color: $muted;
        text-decoration: line-through;
    }
    QFrame#reviewProposalPanel QLabel[proposalNew="true"][changed="true"] {
        color: $text;
        background: $accent_bg;
    }
    QFrame#reviewProposalPanel QLabel[proposalNew="true"][proposalKept="true"] {
        color: $muted;
        background: transparent;
        border-color: transparent;
        font-weight: 400;
    }
    QWidget#reviewDecisionRow QPushButton {
        padding: 4px 8px;
    }

    QFrame#reviewProposalPanel QLabel[proposalGenre="true"], QPushButton[proposalGenre="true"] {
        color: $text2;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $badge_radius;
        padding: 1px 5px;
        font-size: $font_label;
    }
    QPushButton[proposalGenre="true"]:checked {
        color: $text;
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QWidget#reviewProposedGenreChips[approved="true"] QPushButton:checked:!focus {
        border-color: $accent;
    }
    QPushButton[proposalGenreRemoved="true"] {
        color: $muted;
        text-decoration: line-through;
    }
    QPushButton[proposalGenre="true"]:focus {
        border: 2px solid $focus;
        padding: 0px 4px;
    }
    QLabel#reviewEvidenceTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#reviewEvidenceSubject {
        color: $text2;
    }
    QLabel[reviewSectionLabel="true"] {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    /* 0.8.58 (Review option D): the state segment, one outlined control; the chosen state in
       indigo-soft. */
    QWidget#reviewStateSegment {
        background: transparent;
    }
    QPushButton[reviewSegment="true"] {
        color: $text2;
        background: transparent;
        border: 1px solid $line_strong;
        border-left: 0;
        border-radius: 0;
        padding: 5px 14px;
        min-height: 20px;
        font-family: $family_text;
        font-weight: 600;
    }
    QPushButton[reviewSegment="true"][segmentPosition="first"] {
        border-left: 1px solid $line_strong;
        border-top-left-radius: $control_radius;
        border-bottom-left-radius: $control_radius;
    }
    QPushButton[reviewSegment="true"][segmentPosition="last"] {
        border-top-right-radius: $control_radius;
        border-bottom-right-radius: $control_radius;
    }
    QPushButton[reviewSegment="true"]:hover {
        background: $raised2;
    }
    QPushButton[reviewSegment="true"]:checked {
        color: $accent;
        background: $accent_bg;
    }
    QPushButton[reviewSegment="true"]:focus {
        color: $text;
        background: $raised2;
        border: 2px solid $focus;
    }
    QPushButton[reviewSegment="true"]:checked:focus {
        color: $accent;
        background: $accent_bg;
        border: 2px solid $focus;
    }
    QWidget#reviewDecidedProgress, QWidget#reviewDecidedProgress QLabel {
        background: transparent;
        color: $muted;
    }
    QProgressBar#reviewDecidedBar {
        background: $sunk;
        border: 0;
        border-radius: 3px;
    }
    QProgressBar#reviewDecidedBar::chunk {
        background: $accent;
        border-radius: 3px;
    }
    /* The filters rail: a quiet heading and one box for each group. The chosen entries have an
       indigo outline and a check mark; an entry with nothing to show steps back. */
    QScrollArea#reviewFiltersRail, QWidget#reviewFiltersRailContent {
        background: transparent;
        border: 0;
    }
    QPushButton[reviewRailHeading="true"] {
        background: transparent;
        border: 0;
        border-radius: 6px;
        padding: 0;
        min-height: 24px;
        text-align: left;
    }
    QPushButton[reviewRailHeading="true"]:hover {
        background: $raised2;
    }
    QPushButton[reviewRailHeading="true"]:focus {
        border: 2px solid $focus;
    }
    QLabel#reviewRailTitle {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 0.5px;
        text-transform: uppercase;
    }
    QLabel#reviewRailArrow {
        color: $muted;
        background: transparent;
    }
    QLabel#reviewRailMark {
        color: $accent;
        background: transparent;
    }
    /* Its text colour is the colour of the hairlines it draws. */
    QFrame#reviewRailMembers {
        color: $line;
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QPushButton[reviewRailEntry="true"] {
        background: transparent;
        border: 0;
        border-radius: 6px;
        padding: 0;
        min-height: 26px;
        text-align: left;
    }
    QPushButton[reviewRailEntry="true"]:hover {
        background: $raised2;
    }
    QPushButton[reviewRailEntry="true"]:checked {
        background: $accent_bg;
        border: 1px solid $accent;
    }
    QPushButton[reviewRailEntry="true"]:focus {
        border: 2px solid $focus;
    }
    QLabel#reviewRailEntryName, QLabel#reviewRailEntryCount {
        font-family: $family_text;
        font-size: $font_body;
        color: $text;
        background: transparent;
    }
    QLabel#reviewRailEntryName[railQuiet="true"], QLabel#reviewRailEntryCount[railQuiet="true"],
    QLabel#reviewRailEntryName:disabled, QLabel#reviewRailEntryCount:disabled {
        color: $muted;
    }
    /* Under the groups, for them all: quiet as a heading, in line with the entries' marks. */
    QCheckBox#reviewAllFiltersCheckBox, QLabel#reviewRailNothing {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_body;
    }
    QCheckBox#reviewAllFiltersCheckBox {
        spacing: 4px;
        padding-left: 1px;
    }
    QCheckBox#reviewAllFiltersCheckBox::indicator {
        width: 13px;
        height: 13px;
        border-radius: 3px;
    }
    QLabel#reviewRailNothing {
        padding: 4px 5px;
    }
    /* The chips of the chosen filters above the list. */
    QWidget#reviewFilterChipRow, QWidget#reviewListHeader, QLabel#reviewListTitle {
        background: transparent;
    }
    QPushButton[reviewFilterChip="true"] {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $badge_radius;
        padding: 3px 10px;
        min-height: 18px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QPushButton[reviewFilterChip="true"]:hover {
        background: $raised2;
    }
    QLabel#reviewListTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QPushButton#clearReviewFilterButton, QPushButton#reviewColumnsButton {
        padding: 6px 2px;
    }
    QPushButton#reviewMoodMeasurements { padding: 6px 4px; }
    /* The list: neutral rows on the surface, a line between them; the selection indigo-soft. */
    QFrame#reviewAlbumCoverStrip {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: 9px;
    }
    QFrame#reviewAlbumCoverStrip QLabel { font-size: $font_label; font-weight: 600; }
    QFrame#reviewAlbumCoverStrip QLabel#reviewCoverSongCount { font-weight: 400; }
    QTableView#reviewQueueTable {
        background: $surface;
        alternate-background-color: $surface;
        border: 1px solid $line;
    }
    /* The floating bar of a multi-row selection. */
    QFrame#reviewBulkBar {
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
    }
    QLabel#reviewBulkCount {
        color: $text;
        background: transparent;
        padding: 0 8px;
        font-weight: 600;
    }
    /* Several selected rows: the summary's two cards. */
    QFrame#reviewSelectionSummary {
        background: transparent;
        border: 0;
    }
    QFrame[reviewCard="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame[reviewCard="true"] QLabel {
        background: transparent;
    }
    QLabel#reviewSummaryHeading, QLabel#reviewSummaryWhyHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#reviewSummarySharedCaption, QLabel#reviewSummaryDiffers, QLabel#reviewSummaryField {
        color: $muted;
    }
    QLabel#reviewSummaryValue {
        color: $accent;
        font-weight: 600;
    }
    QLabel#reviewSummaryConfidence, QLabel#reviewSummaryLookText, QLabel#reviewSummaryAgree {
        color: $text2;
    }
    QFrame#reviewSummaryLookBox {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $panel_radius;
    }
    QFrame#reviewSummaryLookBox QLabel {
        background: transparent;
    }
    QLabel#reviewSummaryLookTitle {
        color: $text;
        font-weight: 600;
    }
    /* The kept tracks. */
    QWidget#reviewKeptView, QWidget#reviewKeptView QLabel {
        background: transparent;
    }
    QPushButton#approveProposalButton[splitFace="true"] {
        border-top-right-radius: 0;
        border-bottom-right-radius: 0;
    }
    QToolButton#approveMenuButton {
        color: $accent_ink;
        background: $accent;
        border: 1px solid $accent;
        border-left: 1px solid $accent2;
        border-top-right-radius: $control_radius;
        border-bottom-right-radius: $control_radius;
        /* Match the compact decision-row push buttons. */
        padding: 4px 8px;
        min-height: $pointer_min;
        max-height: $pointer_min;
    }
    QToolButton#approveMenuButton:hover {
        background: $accent2;
    }
    QToolButton#approveMenuButton[faceEnabled="false"] {
        color: $text2;
        background: $raised;
        border: 1px solid $line_strong;
    }
    QToolButton#approveMenuButton[faceEnabled="false"]:hover {
        color: $text;
        background: $raised2;
    }
    QToolButton#approveMenuButton:disabled {
        color: $muted;
        background: $surface;
        border-color: $line_strong;
    }
    QToolButton#approveMenuButton:focus {
        border: 2px solid $focus;
        padding: 3px 7px;
    }
    QToolButton#approveMenuButton::menu-indicator, QToolButton#reviewMoreButton::menu-indicator {
        image: none;
        width: 0;
    }
    QFrame#reviewApplyBar {
        background: $write_soft;
        border: 1px solid $write_danger;
        border-radius: $panel_radius;
    }
    QLabel#reviewApplyBarSummary {
        color: $write_text;
        font-weight: 600;
    }
    QLabel#reviewApplyBarDetail {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#writeConfirmationPanel {
        background: $surface;
        border: 0;
    }
    QFrame#writeConfirmationPanel QLabel, QFrame#writeConfirmationPanel QWidget#keyHint {
        background: transparent;
    }
    QLabel#writeConfirmationTitle {
        color: $text;
    }
    QLabel#writeConfirmationScope {
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QFrame#writeConfirmationPanel QLabel#writeConfirmationProblems,
    QLabel#releaseFillWarning {
        color: $text;
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $control_radius;
        padding: 8px 10px;
    }
    QFrame#writeConfirmationPanel QLabel#writeConfirmationSummary {
        color: $text;
        background: $write_soft;
        border: 1px solid $write_soft;
        border-radius: $control_radius;
        padding: 8px 10px;
    }
    QFrame#writeConfirmationPanel QLabel#writeConfirmationSummary[confirmKind="remove"] {
        background: $danger_bg;
        border-color: $danger_bg;
    }
    QFrame#writeConfirmationPanel QLabel#writeConfirmationSummary[confirmKind="change"] {
        background: $accent_bg;
        border-color: $accent_bg;
    }
    /* 0.8.65 (the Apply Changes window, design A "Summary first"): the title and its chip on one
       line, the writing time on the right, the write band with its figures, the summary's cards
       (charts in indigo, pink and lime: never amber), the list's filters. */
    QLabel#writeConfirmationChip, QLabel#writeConfirmationUndo {
        color: $write_text;
        background: $write_soft;
        border-radius: 10px;
        padding: 0 8px;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
        min-height: 20px;
        max-height: 20px;
    }
    QLabel#writeConfirmationUndo {
        color: $text2;
        background: transparent;
        border: 1px solid $line_strong;
    }
    QLabel#writeConfirmationChip[confirmKind="remove"] {
        color: $danger;
        background: $danger_bg;
    }
    QLabel#writeConfirmationChip[confirmKind="change"] {
        color: $accent;
        background: $accent_bg;
    }
    QLabel#writeConfirmationEstimateCaption {
        color: $text2;
        font-size: $font_caption;
    }
    QLabel#writeConfirmationEstimateValue {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#writeConfirmationPanel QPushButton#confirmWriteButton[writeAction="true"]:enabled {
        color: $write_danger_text;
        background: $write_danger;
        border-color: $write_danger;
        font-weight: 600;
    }
    QFrame#writeConfirmationPanel QLabel#duplicateGoing {
        color: $danger;
        font-weight: 600;
    }
    QFrame#writeConfirmationBand {
        background: $write_soft;
        border: 0;
        border-radius: $panel_radius;
    }
    QFrame#writeConfirmationBand[confirmKind="remove"] {
        background: $danger_bg;
    }
    QFrame#writeConfirmationBand[confirmKind="change"] {
        background: $accent_bg;
    }
    QFrame#writeConfirmationBand QWidget#writeConfirmationFigure {
        background: transparent;
    }
    QFrame#writeConfirmationPanel QFrame#writeConfirmationBand QLabel#writeConfirmationSummary {
        background: transparent;
        border: 0;
        padding: 0;
    }
    QLabel#writeConfirmationFigureValue {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#writeConfirmationFigureCaption {
        color: $text2;
    }
    QWidget#applySummaryView, QWidget#applySummaryCharts, QWidget#applySummaryGroups,
    QWidget#applyChangeList, QWidget#applyKindFilters, QWidget#applyCareList {
        background: transparent;
    }
    QFrame#applySummaryCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#applySummaryCardTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#applySummaryCardNote, QLabel#applySummaryRest, QLabel#applyCareDetail,
    QLabel#applySummaryCounting, QLabel#applyChangeListEmpty {
        color: $text2;
        font-size: $font_caption;
    }
    QLabel#applyCareTitle {
        color: $text;
        font-weight: 600;
    }
    QWidget#applyGroupToggle {
        background: $raised;
        border-radius: $control_radius;
    }
    QPushButton#applyGroupButton {
        background: transparent;
        color: $text2;
        border: 0;
        border-radius: $control_radius;
        padding: 2px 10px;
        min-height: 24px;
        font-weight: 600;
    }
    QPushButton#applyGroupButton:checked {
        background: $surface;
        color: $text;
        border: 1px solid $line_strong;
    }
    QPushButton#applyKindFilter {
        background: $surface;
        color: $text2;
        border: 1px solid $line;
        border-radius: 12px;
        padding: 2px 10px;
        min-height: 24px;
    }
    QPushButton#applyKindFilter:checked {
        background: $accent_bg;
        color: $text;
        border: 1px solid $accent;
        font-weight: 600;
    }
    QToolButton#writeConfirmationShowAll {
        color: $text;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        padding: 4px 12px;
        font-weight: 600;
    }
    QToolButton#writeConfirmationShowAll:focus, QPushButton#applyKindFilter:focus,
    QPushButton#applyGroupButton:focus {
        border: 2px solid $focus;
    }
    QTableWidget#writeConfirmationTable {
        background: $surface;
        alternate-background-color: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QTableWidget#writeConfirmationTable::item {
        border-bottom: 1px solid $line;
        padding: 4px 6px;
    }
    QToolButton#writeConfirmationStepsToggle, QToolButton#writeConfirmationMoreToggle {
        color: $accent;
        background: transparent;
        border: 0;
        padding: 2px 0;
    }
    QToolButton#writeConfirmationStepsToggle:focus, QToolButton#writeConfirmationMoreToggle:focus {
        border: 2px solid $focus;
        padding: 0 0;
    }
    QWidget#reviewKeyHintCell {
        background: transparent;
    }
    QFrame#reviewApplyPanel, QFrame#reviewProgressLine, QFrame#reviewProgressLine QLabel {
        background: transparent;
        border: 0;
    }
    QLabel#reviewKeyHintsTitle {
        color: $muted;
        font-weight: 600;
    }
    QLabel#reviewProgressStep {
        color: $text;
        font-size: $font_caption;
    }
    QProgressBar#reviewProgressBar {
        background: $raised;
        border: 0;
        border-radius: 3px;
    }
    QProgressBar#reviewProgressBar::chunk {
        background: $accent;
        border-radius: 3px;
    }
    QWidget#reviewKeyHints QLabel#keyCap, QFrame#reviewApplyBar QLabel#keyCap,
    QFrame#writeConfirmationPanel QLabel#keyCap {
        background: $raised;
    }
    QScrollArea#coverReviewScroll, QWidget#coverReviewBody {
        background: $surface;
        border: 0;
    }
    QFrame#coverReviewSection {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#coverReviewPicture, QLabel#coverChoiceThumbnail {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
        color: $muted;
    }
    QLabel#coverReviewCaption, QLabel#coverChoiceDetail {
        color: $muted;
    }
    QLabel#coverChoiceDetail[flagged="true"] {
        color: $text;
        background: $danger_bg;
        border-radius: $control_radius;
        padding: 2px 6px;
    }
    QFrame#coverTieSection {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#coverCandidateCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#coverCandidateCard[picked="true"] {
        border: 2px solid $accent;
    }
    QLabel#coverCandidatePicture {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
        color: $muted;
    }
    QLabel#coverCandidateCaption, QLabel#coverTieTracksHint {
        color: $muted;
    }
    QLabel#coverTieNote {
        color: $text;
    }
    QRadioButton#coverCandidateRadio {
        color: $text;
        background: transparent;
        spacing: 8px;
    }
    QRadioButton#coverCandidateRadio::indicator {
        width: 18px;
        height: 18px;
        border: 1px solid $line_strong;
        border-radius: 9px;
        background: $raised;
    }
    QRadioButton#coverCandidateRadio::indicator:checked {
        background: $accent;
        border: 1px solid $accent2;
    }
    QRadioButton#coverCandidateRadio::indicator:disabled {
        background: $surface;
        border-color: $line;
    }
    QLabel#coverCandidateNote[flagged="true"] {
        color: $text;
        background: $danger_bg;
        border-radius: $control_radius;
        padding: 2px 6px;
    }
    QFrame#writeConfirmationPanel QLabel#coverTiePending {
        color: $text;
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $control_radius;
        padding: 6px 10px;
    }
    QFrame#reviewConfirmationSample {
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
    }
    /* 0.8.25 (part W): the Why area. Indigo marks what waits for a decision; nothing here is
       amber (nothing in it writes a file). 0.8.65: a section of the top Proposal card, under its
       header, set off by its own raised surface. */
    QFrame#reviewWhyPanel {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#reviewWhyPanel QLabel, QFrame#reviewWhyPanel QWidget#reviewWhyContent,
    QWidget#reviewWhyHeadingRow, QWidget#reviewWhySteps, QWidget#reviewWhyStep,
    QWidget#reviewWhyChips,
    QWidget#reviewWhyRuleChips, QWidget#reviewWhyRuleGroup, QWidget#reviewWhyNotes,
    QFrame#reviewWhyFooter, QFrame#reviewWhyPanel QWidget#keyHint {
        background: transparent;
    }
    QWidget[objectName^="reviewWhySection"] {
        background: transparent;
    }
    QSplitter#reviewWorkspaceSplitter::handle {
        background: transparent;
    }
    QSplitter#reviewWorkspaceSplitter::handle:hover,
    QSplitter#reviewWorkspaceSplitter::handle:pressed {
        background: $line;
    }
    QPushButton#reviewWhyHeadingRow {
        background: transparent;
        border: 2px solid transparent;
        padding: 0;
        margin: 0;
    }
    QPushButton#reviewWhyHeadingRow:hover {
        background: $raised2;
    }
    QPushButton#reviewWhyHeadingRow:focus {
        border: 2px solid $focus;
    }
    QLabel#reviewWhyHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel[whyCompactFigure="true"] {
        color: $text;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyState {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $badge_radius;
        padding: 2px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyState[whyState="approved"] {
        background: transparent;
        border-color: $accent;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyState[whyState="applied"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok_bg;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyState[whyState="kept"] {
        color: $text2;
        background: $raised2;
        border-color: $raised2;
    }
    QLabel#reviewWhyEmpty {
        color: $text2;
        padding-bottom: 14px;
    }
    QFrame[whyMeter="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#reviewWhyMeterLabel, QLabel#reviewWhyMeterWord {
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#reviewWhyMeterLabel {
        color: $muted;
    }
    QLabel#reviewWhyMeterWord {
        color: $text2;
    }
    QLabel#reviewWhyMeterValue {
        color: $text;
        font-weight: 600;
    }
    QWidget#reviewWhyMeterBar {
        background: $sunk;
        border-radius: 3px;
    }
    QWidget#reviewWhyMeterFill {
        background: $accent;
        border-radius: 3px;
    }
    QLabel#reviewWhyVerdict {
        color: $text;
    }
    QFrame#reviewWhyCheck {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $control_radius;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyCheckMark {
        color: $accent_ink;
        background: $accent;
        border-radius: 11px;
        font-weight: 600;
    }
    QLabel#reviewWhyCheckTitle {
        color: $text;
        font-weight: 600;
    }
    QLabel#reviewWhyCheckText {
        color: $text2;
    }
    QFrame#reviewWhySettled {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhySettledMark {
        color: $accent;
        background: transparent;
        border: 2px solid $accent;
        border-radius: 11px;
        font-weight: 600;
    }
    QLabel#reviewWhySettledText {
        color: $text2;
    }
    QWidget[whyDivider="true"] {
        border-top: 1px solid $line;
    }
    QToolButton[whyToggle="true"] {
        color: $text2;
        background: transparent;
        border: 0;
        padding: 10px 0 6px 0;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
        min-height: $pointer_min;
    }
    QToolButton[whyToggle="true"]:hover {
        color: $text;
    }
    QToolButton[whyToggle="true"]:focus {
        color: $text;
        border: 2px solid $focus;
        border-radius: 4px;
        padding: 8px 2px 4px 2px;
    }
    QLabel#reviewWhySectionSummary {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
        padding-top: 4px;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyStepNumber {
        color: $accent;
        background: $raised;
        border: 2px solid $accent;
        border-radius: 12px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#reviewWhyStepLine {
        background: $line;
        border: 0;
    }
    QLabel#reviewWhyStepField {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyStepChanges {
        color: $accent;
        background: transparent;
        border: 1px solid $accent;
        border-radius: $badge_radius;
        padding: 0 7px;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QLabel#reviewWhyStepValue {
        color: $text;
        font-weight: 600;
    }
    QLabel#reviewWhyStepDetail {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#reviewWhyStepDetail[pathDetail="true"] {
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QLabel#reviewWhyStepCaption {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
        padding-top: 2px;
    }
    QLabel#reviewWhyStepRule {
        color: $text;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyChip {
        color: $accent;
        background: $accent_bg;
        border-radius: $badge_radius;
        padding: 2px 9px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyChip[kept="false"] {
        color: $muted;
        background: $raised2;
    }
    QLabel#reviewWhyChipSeparator {
        color: $muted;
    }
    QLabel#reviewWhyStepCheck {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#reviewWhyEvidenceList {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QWidget#reviewWhyEvidenceRow {
        background: transparent;
        border-top: 1px solid $line;
    }
    QWidget#reviewWhyEvidenceRow[firstRow="true"] {
        border-top: 0;
    }
    QLabel#reviewWhyEvidenceName {
        color: $text;
    }
    QLabel#reviewWhyConfidenceText {
        color: $text;
        padding: 6px 10px;
    }
    QLabel#reviewWhyEvidenceDetail {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#reviewWhyEvidenceGlyph, QLabel#reviewWhyEvidenceVerdict {
        color: $text2;
        font-weight: 600;
    }
    QLabel#reviewWhyEvidenceGlyph[verdict="disagrees"],
    QLabel#reviewWhyEvidenceVerdict[verdict="disagrees"] {
        color: $accent;
    }
    QLabel#reviewWhyEvidenceGlyph[verdict="none"],
    QLabel#reviewWhyEvidenceGlyph[verdict="compared"] {
        color: $muted;
    }
    QLabel#reviewWhyRulesIntro, QLabel#reviewWhyNote {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#reviewWhyRuleGroupLabel {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#reviewWhyPanel QLabel#reviewWhyRuleChip {
        color: $text2;
        background: $raised2;
        border-radius: $badge_radius;
        padding: 2px 10px;
        font-family: $family_text;
        font-size: $font_label;
    }
    QLabel#reviewWhyNotesTitle {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QFrame#reviewWhyFooter {
        border-top: 1px solid $line;
    }
    QFrame#reviewWhyPanel QLabel#keyCap {
        background: $raised2;
    }
    /* 0.8.x (unreleased; part H): the hover card of a Review row. Indigo marks what waits for a
       decision; nothing is amber (the card never writes); red only for a damaged file. */
    QFrame#reviewHoverCard {
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
    }
    QFrame#reviewHoverCard QLabel, QWidget#reviewHoverBody, QWidget#reviewHoverHeader,
    QWidget#reviewHoverMeters, QWidget#reviewHoverSongMeter, QWidget#reviewHoverAlbumMeter,
    QFrame#reviewHoverChanges, QWidget#reviewHoverChangeValues, QWidget#reviewHoverSource,
    QWidget#reviewHoverDetails, QFrame#reviewHoverCard QWidget#keyHint {
        background: transparent;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverPill {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $badge_radius;
        padding: 2px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverPill[pillState="approved"] {
        background: transparent;
        border-color: $accent;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverPill[pillState="applied"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok_bg;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverPill[pillState="kept"],
    QFrame#reviewHoverCard QLabel#reviewHoverPill[pillState="selection"] {
        color: $text2;
        background: $raised2;
        border-color: $raised2;
    }
    QLabel#reviewHoverFile {
        color: $muted;
        font-family: $family_mono;
        font-size: $font_caption;
    }
    QLabel#reviewHoverVerdict, QLabel#reviewHoverSummary {
        color: $text;
    }
    QLabel#reviewHoverMeterLabel, QLabel#reviewHoverMeterWord {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#reviewHoverMeterValue {
        color: $text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#reviewHoverChanges {
        border: 0;
        border-top: 1px solid $line;
    }
    QLabel#reviewHoverChangeLabel {
        color: $muted;
        font-size: $font_caption;
    }
    QLabel#reviewHoverOld {
        color: $muted;
        text-decoration: line-through;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverArrow {
        color: $muted;
    }
    QLabel#reviewHoverNew {
        color: $text;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverKept {
        color: $ok;
        font-size: $font_caption;
    }
    QFrame#reviewHoverCheck {
        background: $accent_bg;
        border: 0;
        border-radius: $control_radius;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverCheckMark {
        color: $accent_ink;
        background: $accent;
        border-radius: 8px;
    }
    QLabel#reviewHoverCheckTitle {
        color: $accent;
        font-size: $font_caption;
        font-weight: 600;
    }
    QLabel#reviewHoverCheckText {
        color: $text;
    }
    QLabel#reviewHoverMore {
        color: $text2;
        font-size: $font_caption;
    }
    QFrame#reviewHoverDamage {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $control_radius;
    }
    QFrame#reviewHoverCard QLabel#reviewHoverDamageTitle {
        color: $danger;
        font-weight: 600;
    }
    QLabel#reviewHoverDamageText {
        color: $text;
    }
    QFrame#reviewHoverFooter {
        background: $raised;
        border: 0;
        border-top: 1px solid $line;
        border-bottom-left-radius: $panel_radius;
        border-bottom-right-radius: $panel_radius;
    }
    QLabel#reviewHoverSourceText, QLabel#reviewHoverRules, QLabel#reviewHoverDetailsText {
        color: $text2;
        font-size: $font_caption;
    }
    QWidget#reviewHoverDot {
        background: $line_strong;
        border-radius: 3px;
    }
    QWidget#reviewHoverDot[verdict="agree"] {
        background: $ok;
    }
    QWidget#reviewHoverDot[verdict="disagree"] {
        background: $danger;
    }
    QFrame#reviewHoverCard QLabel#keyCap {
        background: $raised2;
    }
    """
)


def review_stylesheet(tokens: Mapping[str, str]) -> str:
    """The Review workspace's and the confirmation's rules for one theme's tokens."""

    return _RULES.substitute(tokens)


__all__ = ["review_stylesheet"]
