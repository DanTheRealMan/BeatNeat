"""Room for a segmented control's checked words (0.8.64).

The app's segmented controls (the Genre explorer's choices, Library's Tracks | Albums, Home's
trend period, the Albums view's switches, the genre views' own switches) draw the checked
segment's words in a heavier weight. A button's size hint is worked out in the regular weight,
so the checked words were a few pixels wider than the button and lost their first and last
letters. :func:`keep_room_for_checked_words` gives a segment the width of its words in bold (and
again whenever its font or style changes, as with the Text size setting).
"""

from __future__ import annotations

import math
from typing import Final

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import QAbstractButton

# The property holding a segment's room beside its words: its padding and a focus border, both
# sides, and a pixel to spare.
ROOM_PROPERTY: Final = "segmentWordsRoom"
_WATCHED: Final = frozenset({QEvent.Type.Polish, QEvent.Type.FontChange, QEvent.Type.StyleChange})


def checked_words_width(button: QAbstractButton) -> int:
    """The width ``button`` needs for its words in bold, with its room beside them."""

    font = QFont(button.font())
    font.setWeight(QFont.Weight.Bold)
    words = QFontMetricsF(font).horizontalAdvance(button.text())
    room = button.property(ROOM_PROPERTY)
    return math.ceil(words + (float(room) if room is not None else 0.0))


class _CheckedWords(QObject):
    """Sets a watched segment's least width again when its font or style changes."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in _WATCHED and isinstance(watched, QAbstractButton):
            wanted = checked_words_width(watched)
            if watched.minimumWidth() != wanted:
                watched.setMinimumWidth(wanted)
        return False


_FILTER: _CheckedWords | None = None


def keep_room_for_checked_words(button: QAbstractButton, padding: float) -> None:
    """Keep ``button`` (a segment) wide enough for its words in bold: ``padding`` is its style's
    left and right padding together; a 2 px focus border each side and a spare pixel are added."""

    global _FILTER
    if _FILTER is None:
        _FILTER = _CheckedWords()
    button.setProperty(ROOM_PROPERTY, float(padding) + 5.0)
    button.installEventFilter(_FILTER)
    button.setMinimumWidth(checked_words_width(button))


__all__ = ["ROOM_PROPERTY", "checked_words_width", "keep_room_for_checked_words"]
