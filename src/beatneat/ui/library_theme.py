"""Styles of the Library and Duplicates workspaces (0.8.10).

``theme.stylesheet_for_theme`` appends this block and passes the same token dictionary, so every
colour is a theme token and every size comes from the type scale. Rows stay neutral: the State
column paints its badge (``design_system.StateBadgeDelegate``). The selection bar takes the
accent's soft fill while tracks are selected; the kept copy's card the accent's outline. Amber
stays for the controls that write; the Recycle Bin buttons are the red ``remove`` kind.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QWidget#libraryPage QLabel#librarySelectionCount,
    QFrame#librarySelectionBar QLabel, QFrame#libraryPipelineCounts QLabel {
        background: transparent;
        border: 0;
    }
    QFrame#libraryPipelineCounts, QSplitter#libraryTableSplitter {
        background: transparent;
        border: 0;
    }
    QScrollArea#tagEditorScroll, QScrollArea#tagEditorScroll > QWidget,
    QScrollArea#tagEditorScroll > QWidget > QWidget {
        background: $surface;
        border: 0;
    }
    QLabel#tagEditorHeading {
        color: $text2;
        border-bottom: 1px solid $line;
        padding-bottom: 8px;
    }
    QTableView#inventoryTable {
        background: $surface;
        alternate-background-color: $raised;
        gridline-color: $line;
    }
    QComboBox[libraryFacet="true"], QLineEdit[libraryFacet="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: 12px;
        min-height: $pointer_min;
    }
    QComboBox[libraryFacet="true"] {
        padding-left: 5px;
        padding-right: 0;
    }
    QComboBox[libraryFacet="true"]::drop-down {
        width: 20px;
    }
    QLineEdit[libraryFacet="true"] {
        padding-left: 4px;
        padding-right: 4px;
    }
    QPushButton#clearInventoryFiltersButton, QPushButton#libraryDetailsToggle,
    QPushButton#libraryColumnsButton {
        padding-left: 6px;
        padding-right: 6px;
    }
    QComboBox[libraryFacet="true"]:focus, QLineEdit[libraryFacet="true"]:focus {
        border: 2px solid $focus;
    }
    QLabel#libraryTrackDetailsCover {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#libraryTrackDetailsSubtitle {
        color: $text2;
    }
    QLabel#libraryTrackDetailsState {
        color: $accent;
        font-weight: 600;
    }

    QLabel#libraryTrackShortcuts, QLabel#inventoryPagingHint {
        background: transparent;
        color: $muted;
        font-size: $font_caption;
    }
    QPushButton[libraryCount="true"] {
        color: $text2;
        background: $surface;
        border: 1px solid $line;
        border-radius: 12px;
        padding: 3px 10px;
        min-height: 20px;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QPushButton[libraryCount="true"]:hover {
        background: $raised2;
        color: $text;
    }
    QPushButton[libraryCount="true"]:focus {
        border: 2px solid $focus;
    }
    QLabel#libraryCountSeparator {
        color: $muted;
        background: transparent;
    }
    QFrame#libraryViewsRail {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QScrollArea#libraryRailScroll, QWidget#libraryRailContent,
    QFrame#libraryScopePanel, QPushButton[libraryTrackView="true"] QLabel {
        background: transparent;
        border: 0;
    }
    QPushButton[libraryTrackView="true"] {
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
        padding: 0;
    }
    QPushButton[libraryTrackView="true"]:hover {
        background: $raised;
    }
    QPushButton[libraryTrackView="true"]:checked {
        background: $accent_bg;
        border-color: $accent;
        font-weight: 600;
    }
    QPushButton[libraryTrackView="true"]:focus {
        border: 2px solid $focus;
    }
    QLabel#libraryTrackViewCount {
        color: $muted;
        font-family: $family_mono;
        font-size: $font_caption;
    }
    QToolButton#libraryFolderButton {
        color: $text2;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        padding: 5px 12px;
        min-height: $pointer_min;
        font-family: $family_text;
        font-size: $font_body;
    }
    QToolButton#libraryFolderButton:hover {
        background: $raised2;
    }
    QToolButton#libraryFolderButton:focus {
        border: 2px solid $focus;
    }
    QFrame#librarySelectionBar {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#librarySelectionBar[hasSelection="true"] {
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QFrame#librarySelectionBar QPushButton {
        padding-left: 8px;
        padding-right: 8px;
    }
    QFrame#librarySelectionBar[hasSelection="true"] QPushButton#identifySelectedButton:disabled {
        color: $text;
        background: $accent_bg;
        border-color: $accent;
    }
    QLabel#librarySelectionCount {
        color: $text;
        font-weight: 600;
        padding-right: 6px;
    }
    QFrame#libraryTrackDetails {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#libraryTrackDetails QWidget[detailSection="true"],
    QFrame#libraryTrackDetails QWidget#libraryTrackDetailsGrid {
        background: transparent;
        border: 0;
    }
    QFrame#libraryTrackDetails QFrame#libraryDetailDivider {
        border: 0;
        background: $line;
    }
    QFrame#libraryTrackDetails QPushButton[detailLink="true"] {
        background: transparent;
        color: $accent;
        font-weight: 600;
        padding: 1px 2px;
        border: 1px solid transparent;
    }
    QFrame#libraryTrackDetails QPushButton[detailLink="true"]:hover {
        background: $accent_bg;
    }
    QFrame#libraryTrackDetails QPushButton[detailLink="true"]:focus {
        border: 2px solid $focus;
    }
    QToolButton#libraryFolderOptions {
        color: $accent;
        background: transparent;
        border: 0;
        padding: 0;
    }
    QToolButton#libraryFolderOptions:focus {
        border: 2px solid $focus;
    }
    QToolButton#libraryFolderOptions::menu-indicator {
        width: 0;
    }
    QFrame#libraryTrackDetails:focus {
        border: 2px solid $focus;
    }
    QFrame#libraryTrackDetails QLabel, QScrollArea#libraryTrackDetailsScroll,
    QScrollArea#libraryTrackDetailsScroll > QWidget > QWidget {
        background: transparent;
        border: 0;
    }
    QFrame#libraryTrackDetails QLabel#libraryTrackDetailsState {
        background: $accent_bg;
        border-radius: 9px;
        padding: 2px 7px;
    }
    QScrollArea#selectionMiddle {
        border: 0;
        border-top: 1px solid $line;
        border-bottom: 1px solid $line;
        background: transparent;
    }
    QScrollArea#selectionMiddle > QWidget > QWidget {
        background: $surface;
    }
    QLabel#selectionTotals, QLabel#selectionDifferent {
        color: $text2;
    }
    QToolButton#selectionFold, QPushButton#selectionChangeLimit {
        padding: 0;
        background: transparent;
        text-align: left;
        border: 0;
        color: $accent;
        font-weight: 600;
    }
    QToolButton#selectionFold {
        color: $text;
        border-radius: 0;
        border-top: 1px solid $line;
        border-bottom: 1px solid $line;
    }
    QToolButton#selectionFold:focus, QPushButton#selectionChangeLimit:focus {
        border: 2px solid $focus;
    }
    QTableView#selectionSongs {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QLabel#libraryTrackDetailsTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#libraryTrackDetailsLabel, QLabel#libraryScopeSummary {
        color: $muted;
        background: transparent;
    }
    QLabel#duplicatesSummary, QLabel#duplicatesStatus, QLabel#duplicateComparisonProof,
    QLabel#duplicatesByteCheckResult, QLabel#duplicatesEmpty {
        color: $text2;
        background: transparent;
    }
    QLabel#duplicatesErrorBanner {
        color: $danger;
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $control_radius;
        padding: 8px 12px;
    }
    QTableView#duplicateGroupsList, QTableWidget#duplicateCompactCopyTable {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
        outline: 0;
    }
    QTableView#duplicateGroupsList::item:selected,
    QTableWidget#duplicateCompactCopyTable::item:selected {
        background: $accent_bg;
        color: $text;
    }
    QTableView#duplicateGroupsList:focus, QTableWidget#duplicateCompactCopyTable:focus {
        border: 2px solid $focus;
    }
    QWidget#lookAlikesGroup, QWidget#lookAlikesGroup QLabel[typeStyle],
    QFrame#duplicatesComparison, QScrollArea#duplicateCopiesScroll,
    QWidget#duplicateCopiesHost, QWidget#duplicateCopiesBody,
    QScrollArea#duplicateCopyCardBody, QWidget#duplicateCopyCardContent,
    QScrollArea#duplicatesReasonsScroll, QWidget#duplicatesReasons {
        background: transparent;
        border: 0;
    }
    QWidget#duplicateSavedRow, QWidget#duplicateSavedRow QLabel {
        background: transparent;
    }
    QFrame#copyComparisonGrid, QFrame#duplicateApprovalCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#copyComparisonGrid[single="true"] {
        border: 2px solid $accent;
    }
    QLabel#duplicatesGroupNote[changed="true"] {
        border: 1px solid $accent;
        background: $accent_bg;
        border-radius: $control_radius;
        padding: 3px 8px;
    }
    QFrame#copyComparisonGrid QLabel, QFrame#duplicateGridHeader,
    QFrame#duplicateGridHeader QCheckBox, QFrame#duplicateApprovalCard QLabel {
        background: transparent;
        border: 0;
    }
    QFrame#copyComparisonGrid QLabel#duplicateComparisonValue[better="true"] {
        font-weight: 600;
    }
    QFrame#duplicateGridHeader QLabel#duplicateCopyTag {
        background: $accent_bg;
        color: $accent;
        font-weight: 600;
        border-radius: 9px;
        padding: 3px 7px;
    }
    QFrame#duplicateGridHeader QPushButton#duplicateCopyPlayButton {
        min-height: 26px;
        padding: 1px 8px;
    }
    QFrame#duplicateGridHeader QComboBox {
        min-height: 24px;
        padding: 1px 4px;
    }
    QLabel#duplicatePlanKeep {
        background: transparent;
        border: 0;
    }
    QPushButton#duplicateCopyArrow {
        min-height: 24px;
        min-width: 24px;
        padding: 0;
    }
    QLabel#duplicateComparisonTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
        background: transparent;
    }
    QFrame#duplicateCopyCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#duplicateCopyCard[keep="true"] {
        border: 2px solid $accent;
    }
    QFrame#duplicateCopyCard QLabel[copyCardDetail="true"], QFrame#duplicateCopyCard QCheckBox {
        background: transparent;
    }
    QLabel#duplicateCopyArtwork {
        background: $raised;
        color: $text2;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#duplicateCopyFieldLabel {
        color: $muted;
        border: 0;
    }
    QLabel#duplicateCopyHeading {
        color: $text;
        font-weight: 600;
        border: 0;
    }
    QFrame#duplicatesWhyKept {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#duplicatesWhyKept QLabel, QWidget#duplicatesWhyStepsBox {
        color: $text;
        background: transparent;
        border: 0;
        font-size: $font_label;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyKeptTitle {
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyLead {
        color: $text2;
        font-size: $font_body;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyHeading {
        color: $muted;
        font-weight: 600;
    }
    QFrame#duplicatesWhyCopy {
        background: transparent;
        border: 2px solid transparent;
        border-radius: $control_radius;
    }
    QFrame#duplicatesWhyCopy:focus {
        border: 2px solid $focus;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyCopyTitle {
        font-size: $font_body;
        font-weight: 600;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyBadge {
        color: $accent2;
        background: $accent_bg;
        border-radius: $badge_radius;
        padding: 1px 9px;
        font-weight: 600;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyPlace {
        color: $muted;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyReason {
        font-size: $font_body;
        padding-top: 2px;
    }
    QFrame#duplicatesWhyPicture {
        background: $raised;
        border: 0;
        border-radius: $control_radius;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhySide {
        color: $text2;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyAmount {
        font-weight: 600;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyName {
        font-family: $family_mono;
    }
    QFrame#duplicatesWhyKept QLabel#duplicatesWhyNote {
        color: $accent2;
        font-weight: 600;
    }
    QFrame#duplicatesWhyLine {
        background: $line;
        border: 0;
    }
    QTextEdit#duplicatesWhyTable {
        color: $text;
        background: $raised;
        border: 2px solid $raised;
        border-radius: $control_radius;
        padding: 0;
        font-size: $font_label;
    }
    QTextEdit#duplicatesWhyTable:focus {
        border: 2px solid $focus;
    }
    QPushButton[whyLink="true"] {
        background: transparent;
        border: 2px solid transparent;
        border-radius: $control_radius;
        padding: 0;
        font-size: $font_body;
        font-weight: 600;
    }
    QPushButton[whyLink="true"]:focus {
        border: 2px solid $focus;
    }
    """
)


def library_stylesheet(tokens: Mapping[str, str]) -> str:
    """The Library and Duplicates rules for one theme's tokens."""

    return _RULES.substitute(tokens)


__all__ = ["library_stylesheet"]
