"""Styles of the Library's Albums view and Home's Library quality lines.

``theme.stylesheet_for_theme`` appends this block and passes the same token dictionary, so every
colour is a theme token and every size comes from the type scale. The tiles are painted by
``albums_view.AlbumTileDelegate`` from the same tokens; they stay neutral, the selection takes the
accent's soft fill and border, and a badge carries the cover state. The view writes nothing (the
Recycle Bin button is the red ``remove`` kind of the shared theme).

0.8.59: Home's Library quality lines (``ui/home_quality.py``) under the charts: Needs you rows
(a red icon and a solid red count for damaged files, a red-outline count for the rest), then All
good chips in ``ok`` (``raised-2`` before a check has a result). The one amber rule is the quiet
button that previews a change to files (``writes``: Shorten names).
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QWidget#libraryAlbumsView, QWidget#albumsFilterRow, QWidget#albumsOptionsRow,
    QWidget#albumsCoverFilter, QWidget#libraryViewSwitch {
        background: transparent;
    }
    QWidget#libraryAlbumsView QLabel {
        background: transparent;
    }
    QPushButton[segment="true"] {
        color: $text2;
        background: $raised;
        border: 1px solid $line_strong;
        border-radius: 0;
        padding: 4px 14px;
        min-height: 22px;
        font-family: $family_text;
        font-size: $font_body;
    }
    QPushButton[segment="true"][large="true"] {
        min-height: 34px;
    }
    QPushButton[segment="true"][segmentPosition="first"] {
        border-top-left-radius: $control_radius;
        border-bottom-left-radius: $control_radius;
    }
    QPushButton[segment="true"][segmentPosition="last"] {
        border-top-right-radius: $control_radius;
        border-bottom-right-radius: $control_radius;
        border-left: 0;
    }
    QPushButton[segment="true"]:hover {
        background: $raised2;
    }
    QPushButton[segment="true"]:checked {
        color: $accent;
        background: $accent_bg;
        font-weight: 600;
    }
    QPushButton[segment="true"]:focus {
        border: 2px solid $focus;
    }
    QLabel#albumsCountLine {
        color: $text2;
    }
    QLabel#albumsReadingLabel {
        color: $muted;
    }
    QFrame#albumsFactsBanner, QFrame#albumsSinglesChip {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#albumsFactsBanner QLabel, QFrame#albumsSinglesChip QLabel {
        background: transparent;
        border: 0;
    }
    QLabel#albumsFactsBannerTitle {
        color: $text;
        font-weight: 600;
    }
    QFrame#albumsSelectionBar {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#albumsSelectionBar[hasSelection="true"] {
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QFrame#albumsSelectionBar QLabel {
        background: transparent;
        border: 0;
    }
    QLabel#albumsSelectionCount {
        color: $text;
        font-weight: 600;
        padding-right: 6px;
    }
    QListView#albumsGrid, QTableView#albumsList {
        background: $bg;
        border: 0;
        outline: 0;
    }
    QFrame#albumTracksBelowCards, QListWidget#albumTrackList {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#albumTracksBelowCardsTitle {
        color: $text;
        font-weight: 600;
    }
    QListView#albumsGrid:focus, QTableView#albumsList:focus {
        border: 2px solid $focus;
    }
    QFrame#albumsEmptyState {
        background: transparent;
        border: 0;
    }
    QLabel#albumsEmptyTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#albumsEmptyBody {
        color: $text2;
    }
    QFrame#albumDetailsPanel {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
        padding: $panel_radius 0;
    }
    QFrame#albumDetailsPanel QLabel, QScrollArea#albumDetailsScroll,
    QScrollArea#albumDetailsScroll > QWidget, QWidget#albumDetailsBody,
    QWidget#albumDetailsFacts, QWidget#albumDetailsTracks {
        background: transparent;
        border: 0;
    }
    QLabel#albumDetailsCover {
        background: $sunk;
        border: 1px solid $line;
        border-radius: $control_radius;
        color: $muted;
    }
    QLabel#albumDetailsTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#albumDetailsSubtitle, QLabel#albumDetailsValue, QLabel#albumDetailsTrack {
        color: $text2;
    }
    QLabel#albumDetailsLabel, QLabel#albumDetailsCaption {
        color: $muted;
    }
    QLabel#albumDetailsCaption {
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QLabel#albumDetailsWhy {
        color: $text;
    }
    QFrame#homeHealthPanel QWidget#homeQualityLines,
    QFrame#homeHealthPanel QWidget#homeAllGoodChips,
    QFrame#homeHealthPanel QFrame#homeNeedsYouEmpty,
    QFrame#homeHealthPanel QFrame[qualityRow="true"] {
        background: transparent;
        border: 0;
    }
    QFrame#homeHealthPanel QFrame[qualityHeading="true"] {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
    }
    QFrame#homeHealthPanel QFrame[qualityRow="true"][first="false"] {
        border-top: 1px solid $line;
    }
    QFrame#homeHealthPanel QLabel#homeQualityGroupLabel {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QFrame#homeHealthPanel QLabel#homeQualityGroupCount,
    QFrame#homeHealthPanel QLabel#homeQualityCount {
        border: 1px solid transparent;
        border-radius: $badge_radius;
        padding: 0px 7px;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeHealthPanel QLabel#homeQualityGroupCount[tone="needs"],
    QFrame#homeHealthPanel QLabel#homeQualityCount[tone="needs"] {
        color: $danger;
        background: transparent;
        border-color: $danger;
    }
    QFrame#homeHealthPanel QLabel#homeQualityCount[tone="damaged"] {
        color: $danger;
        background: $danger_bg;
        border-color: $danger_bg;
    }
    QFrame#homeHealthPanel QLabel#homeQualityGroupCount[tone="none"] {
        color: $text2;
        background: $raised2;
        border-color: $raised2;
    }
    QFrame#homeHealthPanel QLabel#homeQualityGroupCount[tone="ok"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok_bg;
    }
    QFrame#homeHealthPanel QLabel#homeQualitySnapshot {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#homeHealthPanel QLabel#homeQualityTitle {
        color: $text;
    }
    QFrame#homeHealthPanel QLabel#homeQualityDetail {
        color: $muted;
        font-size: $font_label;
    }
    QFrame#homeHealthPanel QLabel#homeQualityIcon {
        color: $text2;
    }
    QFrame#homeHealthPanel QLabel#homeQualityIcon[tone="damaged"] {
        color: $danger;
    }
    QFrame#homeHealthPanel QLabel#homeQualityIcon[tone="ok"] {
        color: $ok;
    }
    QFrame#homeHealthPanel QLabel#homeQualityIcon[tone="unknown"] {
        color: $muted;
    }
    QFrame#homeHealthPanel QPushButton[kind="quiet"]:focus {
        border: 2px solid $focus;
    }
    QFrame#homeHealthPanel QPushButton[kind="quiet"][writes="true"] {
        color: $write_text;
    }
    QFrame#homeHealthPanel QPushButton[kind="quiet"][writes="true"]:hover {
        color: $write_text;
        background: $write_soft;
        border-color: $write_soft;
    }
    QFrame#homeHealthPanel QLabel[qualityChip="true"] {
        color: $ok;
        background: $ok_bg;
        border: 1px solid $ok_bg;
        border-radius: $badge_radius;
        padding: 2px 8px 2px 6px;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame#homeHealthPanel QLabel[qualityChip="true"]:hover {
        border-color: $ok;
    }
    QFrame#homeHealthPanel QLabel[qualityChip="true"][state="unknown"] {
        color: $text2;
        background: $raised2;
        border-color: $raised2;
    }
    QFrame#homeHealthPanel QLabel[qualityChip="true"][state="unknown"]:hover {
        border-color: $line_strong;
    }
    QFrame#homeHealthPanel QLabel[qualityChip="true"]:focus {
        border: 2px solid $focus;
        padding: 1px 7px 1px 5px;
    }
    QFrame#homeHealthPanel QLabel#homeNeedsYouEmptyIcon {
        color: $ok;
        background: $ok_bg;
        border-radius: 14px;
    }
    QFrame#homeHealthPanel QLabel#homeNeedsYouEmptyTitle {
        color: $text;
        font-weight: 600;
    }
    """
)


def albums_stylesheet(tokens: Mapping[str, str]) -> str:
    """The Albums view's rules for one theme's tokens."""

    return _RULES.substitute(tokens)


__all__ = ["albums_stylesheet"]
