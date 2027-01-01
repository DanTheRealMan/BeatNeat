"""Stylesheet of the Sound workshop's head (0.9.11): goals, the sentence, the steps and marks."""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QWidget#soundHead, QWidget#soundGoals, QWidget#soundGoalGrid, QWidget#soundSteps,
    QWidget#soundPane, QWidget#soundPicture, QWidget#soundPlace, QWidget#soundStepSettings {
        background: transparent;
        border: 0;
    }
    QLabel#soundGoalsTitle, QLabel#soundSentence {
        color: $text;
        background: transparent;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#soundSentence {
        font-weight: 400;
    }
    QFrame#soundWork, QFrame#soundPictureCard {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QPushButton#soundGoal, QPushButton#soundStep {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
        padding: 0;
    }
    QPushButton#soundStep {
        background: $raised;
    }
    QPushButton#soundGoal:hover, QPushButton#soundStep:hover {
        background: $raised2;
        border-color: $line_strong;
    }
    QPushButton#soundStep:checked {
        background: $accent_bg;
        border: 2px solid $accent;
    }
    QPushButton#soundGoal:focus, QPushButton#soundStep:focus {
        border: 2px solid $focus;
    }
    QPushButton#soundAdd {
        color: $text2;
        background: transparent;
        border: 1px dashed $line_strong;
        border-radius: $panel_radius;
        padding: 8px 12px;
        font-weight: 600;
    }
    QPushButton#soundAdd:hover {
        color: $text;
        background: $raised;
    }
    QPushButton#soundAdd:focus {
        border: 2px solid $focus;
        padding: 7px 11px;
    }
    QLabel#soundCardName {
        color: $text;
        background: transparent;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel#soundCardNote, QLabel#soundSettingName {
        color: $text2;
        background: transparent;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#soundMark {
        color: $text2;
        background: transparent;
        border: 1px solid $line_strong;
        border-radius: 9px;
        padding: 2px 9px 2px 24px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#soundMark[mark="keeps"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok;
    }
    QLabel#soundMark[mark="changes"] {
        color: $accent;
        background: $accent_bg;
        border-color: $accent;
    }
    QLabel#soundMark[mark="adds"] {
        color: $text;
        background: $surface;
        border: 1px dashed $text2;
    }
    """
)


def sound_stylesheet(tokens: Mapping[str, str]) -> str:
    """The rules of the workshop's head for one theme's tokens."""

    return _RULES.substitute(tokens)


__all__ = ["sound_stylesheet"]
