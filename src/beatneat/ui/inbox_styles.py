"""The style rules of the Inbox pages (added to the theme by ``ui/theme.py``).

Every colour, size and radius is a token of the theme. A plain container carries
``inboxPlain="true"``: without it the window's own colour shows as a bar on a card.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_RULES: Final = Template(
    """
    QWidget[inboxPlain="true"], QScrollArea[inboxPlain="true"], QLabel[inboxText],
    QWidget[inboxPlain="true"] QCheckBox, QFrame[inboxCard] QCheckBox,
    QFrame[inboxCard] QRadioButton {
        background: transparent;
        border: 0;
    }
    QLabel[inboxText] {
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
    }
    QLabel[inboxText="title"] {
        font-family: $family_display;
        font-size: $font_group_title;
        font-weight: 600;
    }
    QLabel[inboxText="dialog"] {
        font-family: $family_display;
        font-size: $font_group_title;
        font-weight: 600;
    }
    QLabel[inboxText="section"] {
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel[inboxText="strong"] {
        font-weight: 600;
    }
    QLabel[inboxText="soft"] {
        color: $text2;
    }
    QLabel[inboxText="hint"] {
        color: $text2;
        font-size: $font_label;
    }
    QLabel[inboxText="label"] {
        color: $text2;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel[inboxText="mono"] {
        font-family: $family_mono;
        font-size: $font_label;
    }
    QLabel[inboxText="monoStrong"] {
        font-family: $family_mono;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel[inboxText="dim"] {
        color: $muted;
        font-weight: 600;
    }
    QLabel[inboxText="quiet"] {
        color: $text2;
        font-weight: 600;
    }
    QLabel[inboxText="large"] {
        font-size: $font_body;
    }
    QLabel[inboxText="group"] {
        font-weight: 600;
    }
    QLabel[inboxText="ok"] {
        color: $ok;
        font-weight: 600;
    }
    QLabel[inboxText="okHint"] {
        color: $ok;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel[inboxText="danger"] {
        color: $danger;
    }
    QLabel[inboxText="accent"] {
        color: $accent;
        font-size: $font_label;
        font-weight: 600;
    }
    QFrame[inboxCard] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame[inboxCard="strong"] {
        border: 1px solid $line_strong;
    }
    QFrame[inboxCard="accent"] {
        border: 1px solid $accent;
    }
    QFrame[inboxCard="chosen"] {
        border: 2px solid $accent;
    }
    QFrame[inboxCard="plain"] {
        background: transparent;
        border: 0;
        border-radius: 0;
    }
    QFrame[inboxCard="answer"] {
        border: 1px solid $line_strong;
    }
    QFrame[inboxCard="picked"] {
        background: $accent_bg;
        border: 2px solid $accent;
    }
    QFrame[inboxCard="tab"] {
        border: 1px solid $accent;
        border-bottom: 0;
        border-bottom-left-radius: 0;
        border-bottom-right-radius: 0;
    }
    QFrame[inboxCard="panel"] {
        border: 1px solid $accent;
        border-top: 0;
        border-top-left-radius: 0;
        border-top-right-radius: 0;
    }
    QFrame[inboxCard="soft"] {
        background: $accent_bg;
        border: 1px solid $accent;
    }
    QFrame[inboxCard="box"] {
        background: $raised;
        border: 1px solid $line;
    }
    QFrame[inboxCard="write"] {
        background: $write_soft;
        border: 1px solid $write_danger;
    }
    QFrame#reviewQueuePanel[whole="true"] {
        background: $bg;
        border: 0;
        border-radius: 0;
    }
    QFrame[inboxCard="amber"] {
        background: $write_soft;
        border: 0;
        border-radius: $control_radius;
    }
    QFrame[inboxCard="listed"], QFrame[inboxCard="listedPicked"] {
        background: transparent;
        border: 0;
        border-bottom: 1px solid $line;
        border-radius: 0;
    }
    QFrame[inboxCard="listedPicked"] {
        background: $accent_bg;
    }
    QFrame[inboxCard="listed"][last="true"], QFrame[inboxCard="listedPicked"][last="true"] {
        border-bottom: 0;
    }
    QFrame[inboxCard="danger"] {
        background: $danger_bg;
        border: 1px solid $danger;
    }
    QFrame[inboxCard="dashed"] {
        background: $raised;
        border: 1px dashed $line_strong;
    }
    QFrame[inboxCard="row"] {
        background: transparent;
        border: 0;
        border-top: 1px solid $line;
        border-radius: 0;
    }
    QFrame[inboxCard="ownRow"] {
        background: $accent_bg;
        border: 0;
        border-top: 1px solid $line;
        border-radius: 0;
    }
    QFrame[inboxCard="ownRow"][again="true"] {
        border-top: 1px solid $line_strong;
    }
    QFrame[inboxCard="ownRow"][last="true"] {
        border-bottom-left-radius: $panel_radius;
        border-bottom-right-radius: $panel_radius;
    }
    QFrame[inboxCard="head"] {
        background: $raised;
        border: 0;
        border-radius: 0;
    }
    QFrame[inboxBar="write"] {
        background: $write_soft;
        border: 0;
        border-top: 1px solid $write_danger;
    }
    QFrame[inboxBar="foot"] {
        background: $surface;
        border: 0;
        border-top: 1px solid $line;
    }
    QFrame[inboxLine="true"] {
        background: $line;
        border: 0;
    }
    QLabel[inboxText="badge"][inboxBadge] {
        color: $text2;
        background: transparent;
        border: 1px solid $line_strong;
        border-radius: $badge_radius;
        padding: 2px 8px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel[inboxText="badge"][inboxBadge="ok"] {
        color: $ok;
        background: $ok_bg;
        border-color: $ok_bg;
    }
    QLabel[inboxText="badge"][inboxBadge="danger"] {
        color: $danger;
        background: $danger_bg;
        border-color: $danger_bg;
    }
    QLabel[inboxText="badge"][inboxBadge="accent"] {
        color: $accent;
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QLabel[inboxText="badge"][inboxBadge="count"] {
        color: $text2;
        background: $accent_bg;
        border-color: $accent_bg;
    }
    QPushButton[inboxButton] {
        color: $text;
        min-height: 20px;
        padding: 5px 12px;
        font-family: $family_text;
        font-weight: 600;
    }
    QPushButton[inboxButton="small"] {
        padding: 3px 10px;
        font-size: $font_label;
    }
    QPushButton[inboxButton]:focus {
        border: 2px solid $focus;
        padding: 4px 11px;
    }
    QPushButton[inboxButton="small"]:focus {
        border: 2px solid $focus;
        padding: 2px 9px;
    }
    QPushButton[inboxButton][kind="primary"] {
        color: $accent_ink;
    }
    QPushButton[inboxButton][kind="write"] {
        color: $write_danger_text;
    }
    QPushButton[inboxButton][kind="quiet"] {
        color: $accent;
    }
    QPushButton[inboxButton]:disabled, QPushButton[inboxButton][kind="primary"]:disabled,
    QPushButton[inboxButton][kind="write"]:disabled,
    QPushButton[inboxButton][kind="quiet"]:disabled {
        color: $muted;
    }
    QPushButton[inboxButton="tab"], QPushButton[inboxButton="chosenTab"],
    QPushButton[inboxButton="addTab"] {
        background: $surface;
        padding: 6px 13px;
    }
    QPushButton[inboxButton="chosenTab"] {
        color: $accent;
        background: $accent_bg;
        border: 2px solid $accent;
        padding: 5px 12px;
    }
    QPushButton[inboxButton="addTab"] {
        background: transparent;
        border-style: dashed;
    }
    QPushButton[inboxField] {
        color: $text;
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $control_radius;
        min-height: 0;
        padding: 0;
        font-family: $family_text;
        font-size: $font_label;
        text-align: left;
    }
    QPushButton[inboxField="body"] {
        font-size: $font_body;
    }
    QPushButton[inboxField]:hover {
        background: $raised;
    }
    QPushButton[inboxField]:focus {
        border: 2px solid $focus;
        padding: 0;
    }
    QPushButton[inboxField]:disabled {
        color: $muted;
        border: 1px dashed $line_strong;
    }
    QComboBox[inboxField] {
        color: $text;
        background: $surface;
        min-height: 20px;
        padding: 5px 10px;
    }
    QComboBox[inboxField="find"] {
        background: $sunk;
    }
    QComboBox[inboxField="find"]::drop-down {
        width: 0;
        border: 0;
    }
    QComboBox[inboxField="find"]::down-arrow {
        image: none;
        width: 0;
        height: 0;
    }
    QComboBox[inboxField]:disabled {
        color: $muted;
    }
    QLineEdit[inboxField] {
        min-height: 20px;
        padding: 5px 10px;
        font-family: $family_mono;
        font-size: $font_label;
    }
    QLineEdit[inboxField="plain"] {
        font-family: $family_text;
        font-size: $font_body;
    }
    QPushButton[inboxLink] {
        color: $accent;
        background: transparent;
        border: 1px solid transparent;
        border-radius: 4px;
        min-height: 0;
        padding: 0 1px;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QPushButton[inboxLink="soft"] {
        font-weight: 400;
    }
    QPushButton[inboxLink="body"] {
        font-size: $font_body;
    }
    QPushButton[inboxLink]:hover {
        background: $accent_bg;
    }
    QPushButton[inboxLink]:focus {
        border: 2px solid $focus;
        padding: 0;
    }
    QPushButton[inboxLink]:disabled {
        color: $muted;
        background: transparent;
        border-color: transparent;
    }
    QFrame[inboxCard] QRadioButton::indicator {
        width: 14px;
        height: 14px;
        border-radius: 8px;
        background: $surface;
    }
    QFrame[inboxCard] QRadioButton::indicator:checked {
        background: $accent;
        border-color: $accent;
    }
    QTableWidget[inboxList="true"] QHeaderView::section {
        color: $text2;
        border: 0;
        padding: 6px 10px;
    }
    QTableWidget[inboxList="true"] {
        color: $text;
        background: transparent;
        border: 0;
        border-radius: 0;
        gridline-color: transparent;
        selection-background-color: $accent_bg;
        selection-color: $text;
    }
    QListView[inboxList="true"] {
        color: $text;
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
        selection-background-color: $accent_bg;
        selection-color: $text;
    }
    """
)


def inbox_stylesheet(tokens: Mapping[str, str]) -> str:
    # Half a badge's height: Qt draws square corners for a larger radius.
    badge = int((float(tokens["font_label"].removesuffix("pt")) * 4 / 3 * 1.3 + 5) / 2)
    return _RULES.substitute(tokens, badge_radius=f"{badge}px")


__all__ = ["inbox_stylesheet"]
