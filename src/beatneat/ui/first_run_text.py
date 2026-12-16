"""Labels of the first start's guide (ui/first_run.py and its Assistant step)."""

from __future__ import annotations

from typing import Final, Literal

from PySide6.QtWidgets import QLabel

# 0.8.36 (part RD, V-12): running text in the setup guide near 65 characters wide.
BODY_MAXIMUM_WIDTH: Final = 640


def guide_label(text: str, object_name: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setObjectName(object_name)
    label.setWordWrap(wrap)
    if wrap and object_name in {"firstRunBody", "firstRunCaption"}:
        label.setMaximumWidth(BODY_MAXIMUM_WIDTH)
    return label


def set_tone(label: QLabel, tone: Literal["ok", "danger", "neutral"]) -> None:
    # Coloured words, not a badge (the theme draws QLabel[tone] as a badge).
    label.setProperty("statusTone", tone)
    style = label.style()
    if style is not None:
        style.unpolish(label)
        style.polish(label)
