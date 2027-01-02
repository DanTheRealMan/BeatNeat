"""Styles of the charts, Home's library health and the Analytics workspace (0.8.6).

``theme.stylesheet_for_theme`` appends this block and passes the same token dictionary, so every
colour is a theme token and every type style comes from the type scale (the bundled families at
the sizes the Text size sets). The charts paint their marks themselves from the ``chart_*``
tokens (``ui/charts.py``); this block styles their frames and words. Nothing here is amber:
amber means a control that changes files, and a chart cannot.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QFrame#chartCard, QFrame#homeHealthPanel {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#chartCard QLabel, QFrame#chartCard QWidget#chartCardBody,
    QFrame#chartCard QWidget#chartView, QFrame#chartCard QWidget#chartLegend,
    QFrame#homeHealthPanel QLabel, QFrame#homeHealthPanel QWidget#chartView,
    QFrame#homeHealthPanel QWidget#chartLegend, QFrame#homeHealthPanel QWidget#meterList,
    QFrame#homeHealthPanel QWidget#homeHealthBody, QWidget#homeHealthCharts,
    QWidget#statRow {
        background: transparent;
        border: 0;
    }
    QLabel#chartCardTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#chartCardSubtitle, QLabel#chartCardNote, QLabel#homeHealthNote,
    QLabel#analyticsCaption, QLabel#analyticsScopeNote, QLabel#analyticsStatus {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#chartCard QLabel#chartScope, QFrame#statTile QLabel#chartScope {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
        border: 1px solid $line_strong;
        border-radius: 10px;
        padding: 2px 9px;
        background: transparent;
    }
    QLabel#analyticsTrackCount {
        color: $text;
        font-weight: 600;
    }
    QLabel#homeHealthCaption {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QTableWidget#chartTable {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#statTile {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#statTile[clickable="true"]:hover {
        background: $raised;
        border-color: $line_strong;
    }
    QFrame#chartCard QFrame#statTile:!focus:!hover {
        border: 1px solid transparent;
    }
    QFrame#statTile:focus {
        border: 2px solid $focus;
    }
    QFrame#statTile QLabel {
        background: transparent;
        border: 0;
    }
    QLabel#statTileLabel {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#statTileValue {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#statTileDetail {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QWidget#analyticsWorkspace, QScrollArea#analyticsScroll, QWidget#analyticsTabContent {
        background: transparent;
    }
    QLabel#analyticsTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QFrame#analyticsErrorBanner {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $panel_radius;
    }
    QFrame#analyticsErrorBanner QLabel {
        background: transparent;
        color: $text;
    }
    QTabBar#analyticsTabBar::tab {
        color: $text2;
        background: transparent;
        border: 0;
        border-bottom: 2px solid transparent;
        padding: 5px 12px;
        min-height: $pointer_min;
    }
    QTabBar#analyticsTabBar::tab:hover {
        color: $text;
    }
    QTabBar#analyticsTabBar::tab:selected {
        color: $text;
        border-bottom: 2px solid $accent;
        font-weight: 600;
    }
    QTabBar#analyticsTabBar::tab:focus {
        border: 2px solid $focus;
    }
    QTabBar#analyticsPageBar::tab, QTabBar#genresTimeViewBar::tab {
        color: $text2;
        background: $raised;
        font-size: $font_label;
        font-weight: 600;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        padding: 2px 12px;
        margin-right: 6px;
        min-height: $pointer_min;
    }
    QTabBar#genresTimeViewBar::tab {
        padding: 2px 9px;
        margin-right: 5px;
    }
    QTabBar#analyticsPageBar::tab:hover, QTabBar#genresTimeViewBar::tab:hover {
        color: $text;
        border-color: $accent;
    }
    QTabBar#analyticsPageBar::tab:selected, QTabBar#genresTimeViewBar::tab:selected {
        color: $accent;
        background: $accent_bg;
        border-color: $accent;
    }
    QTabBar#analyticsPageBar::tab:focus, QTabBar#genresTimeViewBar::tab:focus {
        border: 2px solid $focus;
    }
    QFrame#libraryAnalyticsFilter {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $control_radius;
    }
    QFrame#libraryAnalyticsFilter QLabel {
        background: transparent;
        color: $text;
    }
    QListWidget#analyticsFilterList {
        background: $surface;
        border: 1px solid $line;
    }
    """
)


def analytics_stylesheet(tokens: Mapping[str, str]) -> str:
    """The charts' and Analytics' rules for one theme's token dictionary."""

    return _RULES.substitute(tokens).strip() + "\n"


__all__ = ["analytics_stylesheet"]
