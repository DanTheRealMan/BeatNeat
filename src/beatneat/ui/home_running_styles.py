"""Stylesheet rules of Home's Running and next card (0.8.59, ``ui/home_running.py``).

Every colour is a theme token, so Daylight and Midnight style the same selectors. Amber
(``write_text`` on ``write_soft``) marks only a job that changes files: its left edge, its tile
and its "Changes files" chip. Progress is indigo (``accent``); a paused job's badge is a dashed
outline and its bar is hatched grey (painted by ``RunBar``). The card's parts are transparent on
the panel's surface: the grey band behind the server and schedule rows is gone.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RUNNING: Final = Template(
    """
    QFrame#homeRunningJobs QWidget[homeRun="true"] {
        background: transparent;
        border: 0;
    }
    QFrame#homeRunningJobs QWidget#homeRunningHeader {
        border-bottom: 1px solid $line;
    }
    QFrame#homeRunningJobs QFrame#homeRunningLane[divider="left"] {
        border-left: 1px solid $line;
    }
    QFrame#homeRunningJobs QFrame#homeRunningLane[divider="top"] {
        border-top: 1px solid $line;
    }
    QFrame#homeRunningJobs QLabel#homeRunLaneTitle {
        color: $muted;
        letter-spacing: 1px;
    }
    QFrame#homeRunningJobs QLabel#homeRunLaneIcon, QFrame#homeRunningJobs QLabel#homeRunSoonIcon,
    QFrame#homeRunningJobs QLabel#homeRunEmptyIcon {
        color: $muted;
    }
    QFrame#homeRunningJobs QLabel#homeRunLaneCount {
        color: $text2;
        background: $raised2;
        border-radius: 9px;
        padding: 0 7px;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeRunningJobs QLabel#homeRunBadge, QFrame#homeRunningJobs QLabel#homeRunChip {
        color: $text2;
        background: $raised2;
        border: 1px solid $raised2;
        border-radius: 9px;
        padding: 1px 7px;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeRunningJobs QLabel#homeRunBadge[tone="accent"] {
        color: $accent;
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QFrame#homeRunningJobs QLabel#homeRunBadge[tone="hold"] {
        color: $text2;
        background: transparent;
        border: 1px dashed $line_strong;
    }
    QFrame#homeRunningJobs QLabel#homeRunBadge[tone="ok"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok_bg;
    }
    QFrame#homeRunningJobs QLabel#homeRunChip[tone="where"] {
        color: $accent;
        background: transparent;
        border: 1px solid $accent;
    }
    QFrame#homeRunningJobs QLabel#homeRunChip[tone="write"] {
        color: $write_text;
        background: $write_soft;
        border-color: $write_soft;
    }
    QFrame#homeRunningJobs QLabel#homeRunTile {
        color: $text2;
        background: $raised2;
        border-radius: 8px;
    }
    QFrame#homeRunningJobs QLabel#homeRunTile[tone="accent"] {
        color: $accent;
        background: $accent_bg;
    }
    QFrame#homeRunningJobs QLabel#homeRunTile[tone="write"] {
        color: $write_text;
        background: $write_soft;
    }
    QFrame#homeRunningJobs QLabel#homeRunTile[tone="ok"] {
        color: $ok;
        background: $ok_bg;
    }
    QFrame#homeRunningJobs QFrame#homeRunningJob[lane="now"] {
        background: $surface;
        border: 1px solid $line;
        border-left: 3px solid $line_strong;
        border-radius: $panel_radius;
    }
    QFrame#homeRunningJobs QFrame#homeRunningJob[lane="now"][writes="true"] {
        border-left: 3px solid $write_text;
    }
    QFrame#homeRunningJobs QFrame#homeRunningJob[lane="now"][state="running"][writes="false"] {
        border-left: 3px solid $accent;
    }
    QFrame#homeRunningJobs QFrame#homeRunningJob[lane="now"][dense="true"],
    QFrame#homeRunningJobs QFrame#homeRunningJob[lane="next"] {
        background: transparent;
        border: 0;
        border-bottom: 1px solid $line;
        border-radius: 0;
    }
    QFrame#homeRunningJobs QLabel#homeRunName, QFrame#homeRunningJobs QLabel#homeRunCalmTitle,
    QFrame#homeRunningJobs QLabel#homeRunStepTitle {
        color: $text;
        font-weight: 600;
    }
    QFrame#homeRunningJobs QLabel#homeRunCalmTitle {
        font-family: $family_display;
        font-size: $font_heading;
    }
    QFrame#homeRunningJobs QLabel#homeRunPercent {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QFrame#homeRunningJobs QLabel#homeRunStep, QFrame#homeRunningJobs QLabel#homeRunCurrent,
    QFrame#homeRunningJobs QLabel#homeRunDoneName, QFrame#homeRunningJobs QLabel#homeRunEmptyTitle {
        color: $text2;
    }
    QFrame#homeRunningJobs QLabel#homeRunCurrent {
        font-family: $family_mono;
        font-size: $font_mono;
    }
    QFrame#homeRunningJobs QLabel#homeRunError {
        color: $danger;
    }
    QFrame#homeRunningJobs QLabel#homeRunDoneIcon {
        color: $ok;
    }
    QFrame#homeRunningJobs QLabel#homeScheduleTime {
        color: $text;
        font-weight: 600;
    }
    QFrame#homeRunningJobs QFrame#homeRunCalm {
        background: $raised;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#homeRunningJobs QFrame#homeRunStepCard[highlighted="true"] {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $panel_radius;
    }
    QFrame#homeRunningJobs QLabel#homeRunStepCaption {
        color: $accent;
        letter-spacing: 1px;
    }
    QFrame#homeRunningJobs QFrame#homeScheduleRow {
        border-bottom: 1px solid $line;
    }
    QFrame#homeRunningJobs QFrame#homeScheduleRow[last="true"] {
        border-bottom: 0;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"] {
        color: $text;
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: 0;
        min-height: $pointer_min;
        padding: 3px 12px;
        font-weight: 600;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"][small="true"] {
        padding: 2px 8px;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"][segmentPosition="first"] {
        border-top-left-radius: $control_radius;
        border-bottom-left-radius: $control_radius;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"][segmentPosition="middle"],
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"][segmentPosition="last"] {
        border-left: 0;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"][segmentPosition="last"] {
        border-top-right-radius: $control_radius;
        border-bottom-right-radius: $control_radius;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"]:hover {
        background: $raised;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"]:disabled {
        color: $line_strong;
        background: transparent;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"][primary="true"] {
        color: $accent_ink;
        background: $accent;
        border-color: $accent;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"][primary="true"]:hover {
        background: $accent2;
    }
    QFrame#homeRunningJobs QPushButton[homeRunControl="true"]:focus {
        border: 2px solid $focus;
    }
    QFrame#homeRunningJobs QPushButton[homeRunLink="true"] {
        padding: 2px 6px;
        font-size: $font_caption;
        font-weight: 600;
    }
    QFrame#homeRunningJobs QPushButton[homeRunLink="true"][homeRunIcon="text"] {
        padding-left: 24px;
    }
    """
)


def home_running_stylesheet(tokens: Mapping[str, str]) -> str:
    """The card's rules for one theme's token dictionary (appended by ``shell_stylesheet``)."""

    return _RUNNING.substitute(tokens).strip() + "\n"


__all__ = ["home_running_stylesheet"]
