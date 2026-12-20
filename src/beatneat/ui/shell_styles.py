"""Stylesheet rules of the 0.8.4 shell: Home, completion messages and the rail's count chips.

0.8.61: the top bar's Back and Forward buttons (``historyButton``): flat, ``raised`` on hover,
the ``focus`` ring, and ``muted`` while disabled (their arrows follow, ``ui/history_buttons.py``).

``theme.stylesheet_for_theme`` appends these rules to the theme it generates and passes the same
token dictionary, so nothing here names a colour or a face: every colour is a theme token
(``toast``, ``on_toast``, ``toast_muted`` and ``toast_write`` for the completion messages,
``line_strong`` for control boundaries, ``accent_bg`` for the next-step card, ``write_danger`` and
its pair for Undo, ``focus`` for the ring) and every type style comes from the type scale
(``family_display`` and ``font_title`` / ``font_heading``, ``family_text`` and ``font_label`` /
``font_caption``), so Home and the messages follow the bundled fonts and the Text size.

The banner area (``ui/shell_banners.py``) takes its four tones from the same tokens and never
from amber: neutral (``surface``, ``line_strong``), info (``accent_bg``, ``accent``), warning
(``surface`` with a ``danger`` edge) and danger (``danger_bg``, ``danger``).

0.8.62: the Needs you button in each workspace's title row and its list (``ui/needs_you.py``):
a need is the ``danger`` outline on ``danger_bg``, a failure solid ``danger`` with ``surface``
words, notices only the ``accent`` outline on ``accent_bg``; the list is a ``surface`` panel with
a ``line_strong`` edge (``danger`` while something needs you). Home's header note
(``homeUpdatedNote``) is a caption in ``text2``. A new failure's message (``tone="danger"``,
``ui/needs_you_messages.py``) is the danger banner's pair, ``danger_bg`` with a ``danger`` edge,
its words in ``text`` and ``text2``, its icon a cross in ``surface`` on solid ``danger``, and
its Open a quiet button with a ``line_strong`` edge: never amber, and never the toast tokens,
whose dark fill says a job finished.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

from beatneat.ui.home_configuration_styles import (
    configuration_stylesheet,
    need_rows_stylesheet,
)

_SHELL: Final = Template(
    """
    QWidget#homeWorkspace, QScrollArea#homeScrollArea, QWidget#homeContent {
        background: transparent;
    }
    QLabel#homeTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#homeStatusLine, QLabel#homeChangeDetail, QLabel#homeJobDetail,
    QLabel#homeHealthNote, QLabel#homeChangesEmpty, QLabel#homeJobsEmpty {
        color: $muted;
    }
    QFrame#homeNextStepCard {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $panel_radius;
    }
    QFrame#homeNextStepCard QLabel {
        background: transparent;
    }
    QLabel#homeNextStepCaption {
        color: $accent;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QLabel#homeNextStepTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#homeNextStepDetail {
        color: $text2;
    }
    QPushButton[homeFigure="true"], QFrame#homeQueues, QFrame#homeConfiguration,
    QFrame#homeRecentChanges, QFrame#homeDecisions, QFrame#homeRunningJobs {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QPushButton[homeFigure="true"]:hover {
        border: 1px solid $accent;
    }
    QPushButton[homeFigure="true"]:focus {
        border: 2px solid $focus;
    }
    QPushButton[homeFigure="true"] QLabel, QFrame#homeConfiguration QLabel,
    QFrame#homeQueues QLabel, QFrame#homeDecisions QLabel, QFrame#homeConfigurationRow,
    QFrame#homeRecentChanges QLabel, QFrame#homeRunningJobs QLabel,
    QFrame#homeRunningJobs QWidget#homeJobRow,
    QFrame#homeChangeRow {
        background: transparent;
        border: 0;
    }
    QFrame#homeChangeRow {
        border-top: 1px solid $line;
    }
    QFrame#homeChangeRow[first="true"] {
        border-top: 0;
    }
    QLabel#homePanelHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#homeChangeTitle, QLabel#homeJobTitle {
        color: $text;
        font-weight: 600;
    }
    QLabel#homeFigureNumber {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#homeFigureDetail, QLabel#homeUpdatedNote {
        color: $text2;
        font-size: $font_caption;
    }
    QPushButton#needsYouButton {
        color: $text2;
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 4px 10px;
        font-weight: 600;
    }
    QPushButton#needsYouButton[needsLevel="attention"] {
        color: $danger;
        background: $danger_bg;
        border: 1px solid $danger;
    }
    QPushButton#needsYouButton[needsLevel="failed"] {
        color: $surface;
        background: $danger;
        border: 1px solid $danger;
    }
    QPushButton#needsYouButton[needsLevel="notice"] {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent;
    }
    QPushButton#needsYouButton:hover, QPushButton#needsYouButton:checked {
        border-width: 2px;
        padding: 3px 9px;
    }
    QPushButton#needsYouButton:focus {
        border: 2px solid $focus;
        padding: 3px 9px;
    }
    QFrame#needsYouPanel {
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
    }
    QFrame#needsYouPanel[needsLevel="attention"], QFrame#needsYouPanel[needsLevel="failed"] {
        border: 1px solid $danger;
    }
    QFrame#needsYouPanel QLabel, QScrollArea#needsYouScroll, QWidget#needsYouContent {
        background: transparent;
        border: 0;
    }
    QLabel#needsYouPanelTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#needsYouPanel[needsLevel="attention"] QLabel#needsYouPanelTitle,
    QFrame#needsYouPanel[needsLevel="failed"] QLabel#needsYouPanelTitle,
    QLabel#needsYouPanelIcon {
        color: $danger;
    }
    QFrame#needsYouPanel[needsLevel="notice"] QLabel#needsYouPanelIcon {
        color: $accent;
    }
    QLabel#needsYouSectionHeading {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QLabel#homeChangeState {
        color: $muted;
    }
    QProgressBar#homeJobProgress, QProgressBar#homeFigureProgress {
        background: $sunk;
        border: 0;
        border-radius: 4px;
        max-height: 8px;
        min-height: 8px;
    }
    QProgressBar#homeJobProgress::chunk, QProgressBar#homeFigureProgress::chunk {
        background: $accent;
        border-radius: 4px;
    }
    QWidget#toastHost {
        background: transparent;
    }
    QFrame#toast {
        background: $toast;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#toast:focus {
        border: 2px solid $focus;
    }
    QFrame#toast QLabel {
        background: transparent;
    }
    QLabel#toastTitle {
        color: $on_toast;
        font-weight: 600;
    }
    QLabel#toastDetail {
        color: $toast_muted;
    }
    QFrame#toast QPushButton[kind="quiet"] {
        color: $on_toast;
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 4px 8px;
        font-weight: 600;
    }
    QFrame#toast QPushButton[kind="quiet"]:hover,
    QFrame#toast QPushButton[kind="quiet"]:pressed {
        color: $on_toast;
        background: transparent;
        border-color: $toast_muted;
    }
    QFrame#toast QPushButton[kind="quiet"]:focus {
        border: 2px solid $focus;
        padding: 3px 7px;
    }
    QFrame#toast QPushButton[kind="write"] {
        color: $toast_write;
        background: transparent;
        border: 1px solid $toast_write;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 4px 10px;
        font-weight: 600;
    }
    QFrame#toast QPushButton[kind="write"]:hover,
    QFrame#toast QPushButton[kind="write"]:pressed {
        color: $toast_write;
        background: transparent;
        border: 2px solid $toast_write;
        padding: 3px 9px;
    }
    QFrame#toast QPushButton[kind="write"]:focus {
        border: 2px solid $focus;
        padding: 3px 9px;
    }
    QFrame#toast QPushButton[kind="quiet"]:disabled,
    QFrame#toast QPushButton[kind="write"]:disabled {
        color: $toast_muted;
        background: transparent;
        border: 1px dashed $toast_muted;
    }
    QPushButton#toastDismissButton {
        color: $toast_muted;
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
        min-width: $pointer_min;
        max-width: $pointer_min;
        min-height: $pointer_min;
        max-height: $pointer_min;
        padding: 0;
    }
    QPushButton#toastDismissButton:hover {
        color: $on_toast;
        border-color: $toast_muted;
    }
    QPushButton#toastDismissButton:focus {
        border: 2px solid $focus;
    }
    QFrame#toast[tone="danger"] {
        background: $danger_bg;
        border: 1px solid $danger;
    }
    QFrame#toast[tone="danger"]:focus {
        border: 2px solid $focus;
    }
    QFrame#toast[tone="danger"] QLabel#toastTitle {
        color: $text;
    }
    QFrame#toast[tone="danger"] QLabel#toastDetail {
        color: $text2;
    }
    QFrame#toast[tone="danger"] QLabel#toastIcon {
        background: $danger;
        border: 2px solid $danger;
        border-radius: 7px;
        color: $surface;
    }
    QFrame#toast[tone="danger"] QPushButton[kind="quiet"] {
        color: $text;
        border: 1px solid $line_strong;
    }
    QFrame#toast[tone="danger"] QPushButton[kind="quiet"]:hover,
    QFrame#toast[tone="danger"] QPushButton[kind="quiet"]:pressed {
        color: $text;
        border: 2px solid $danger;
        padding: 3px 7px;
    }
    QFrame#toast[tone="danger"] QPushButton[kind="quiet"]:focus {
        border: 2px solid $focus;
        padding: 3px 7px;
    }
    QFrame#toast[tone="danger"] QPushButton#toastDismissButton {
        color: $text2;
    }
    QFrame#toast[tone="danger"] QPushButton#toastDismissButton:hover {
        color: $text;
        border-color: $line_strong;
    }
    QFrame#toast[tone="danger"] QPushButton#toastDismissButton:focus {
        border: 2px solid $focus;
    }
    QWidget#shellBannerArea {
        background: transparent;
    }
    QFrame[shellBanner="true"] {
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
    }
    QFrame[shellBanner="true"][tone="info"] {
        background: $accent_bg;
        border: 1px solid $accent;
    }
    QFrame[shellBanner="true"][tone="warning"] {
        background: $surface;
        border: 1px solid $danger;
    }
    QFrame[shellBanner="true"][tone="danger"] {
        background: $danger_bg;
        border: 1px solid $danger;
    }
    QFrame[shellBanner="true"]:focus {
        border: 2px solid $focus;
    }
    QScrollArea#shellBannerScroll, QWidget#shellBannerStack {
        background: transparent;
        border: 0;
    }
    QFrame[shellBanner="true"] QLabel, QWidget#shellBannerButtons {
        background: transparent;
        border: 0;
    }
    QLabel#shellBannerTitle {
        color: $text;
        font-weight: 600;
    }
    QLabel#shellBannerText, QLabel#shellBannerMoreText {
        color: $text2;
    }
    QLabel#shellBannerIcon {
        color: $text2;
    }
    QFrame[shellBanner="true"][tone="info"] QLabel#shellBannerIcon {
        color: $accent;
    }
    QFrame[shellBanner="true"][tone="warning"] QLabel#shellBannerIcon,
    QFrame[shellBanner="true"][tone="danger"] QLabel#shellBannerIcon {
        color: $danger;
    }
    QWidget[navItemOverlay="true"], QLabel#topBarWordmark {
        background: transparent;
    }
    QToolButton[historyButton="true"] {
        color: $text;
        background: transparent;
        border: 0;
        border-radius: $control_radius;
        padding: 0;
    }
    QToolButton[historyButton="true"]:hover {
        background: $raised;
    }
    QToolButton[historyButton="true"]:pressed {
        background: $raised2;
    }
    QToolButton[historyButton="true"]:focus {
        border: 2px solid $focus;
    }
    QToolButton[historyButton="true"]:disabled {
        color: $muted;
        background: transparent;
    }
    QLabel#navCountChip {
        color: $text2;
        background: $raised2;
        border: 1px solid $line;
        border-radius: 9px;
        padding: 1px 7px;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    """
)


def shell_stylesheet(tokens: Mapping[str, str]) -> str:
    """The shell's rules for one theme's token dictionary (``theme.stylesheet_for_theme``)."""

    from beatneat.ui.home_running_styles import home_running_stylesheet

    # 0.8.59: Home's Configuration and health card (ui/home_configuration_styles.py) and its
    # Running and next card (ui/home_running_styles.py). 0.8.62: the needs' rows in the Needs
    # you list (ui/needs_you.py).
    return "\n".join(
        (
            _SHELL.substitute(tokens).strip(),
            configuration_stylesheet(tokens),
            need_rows_stylesheet(tokens, "QFrame#needsYouPanel"),
            home_running_stylesheet(tokens),
        )
    )


__all__ = ["shell_stylesheet"]
