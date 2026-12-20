"""Labels of the first start's guide (ui/first_run.py and its Assistant step)."""

from __future__ import annotations

from typing import Final, Literal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from beatneat.messages import Message, viewing_draft

# 0.8.36 (part RD, V-12): running text in the setup guide near 65 characters wide.
BODY_MAXIMUM_WIDTH: Final = 640


def callback_text(source: str, *messages: Message) -> str:
    """Localize known callback diagnostics for display only. Preserve unknown details."""

    return next((message() for message in messages if message.text == source), source)


def setup_count(message: Message, count: int, **values: str) -> str:
    """Keep the original ungrouped counts in English, including above 999."""

    if not viewing_draft():
        form = message.plural if message.plural and count != 1 else message.text
        return form.format(count=count, **values)
    if message.plural:
        return message(n=count, count=count, **values)
    return message(count=count, **values)


def guide_label(text: str, object_name: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    if viewing_draft():
        label.setTextFormat(Qt.TextFormat.PlainText)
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
