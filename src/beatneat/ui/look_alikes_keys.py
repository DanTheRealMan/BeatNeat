"""The keys of a Fingerprint look-alikes group (0.9.10): the same letter as in Review and
Duplicates wherever they have the same action.

``GroupView`` reads them while one of its copies or buttons has the focus. A button keeps Space
and Enter for itself. Help lists them under Duplicates (``help_topics.TOPIC_KEYS``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent

from beatneat.messages import Message
from beatneat.ui import review_messages as msg


@dataclass(frozen=True, slots=True)
class LookAlikeKey:
    """One key: as Help shows it, the action it stands for and what that does."""

    keys: tuple[str, ...]
    action: str
    words: Message
    codes: tuple[Qt.Key, ...] = ()


LOOK_ALIKE_KEYS: Final = (
    LookAlikeKey(("J",), "next", msg.LOOK_ALIKES_KEY_NEXT, (Qt.Key.Key_J,)),
    LookAlikeKey(("P",), "previous", msg.LOOK_ALIKES_KEY_PREVIOUS, (Qt.Key.Key_P,)),
    LookAlikeKey(("S",), "undecided", msg.LOOK_ALIKES_KEY_UNDECIDED, (Qt.Key.Key_S,)),
    LookAlikeKey(("Left",), "left", msg.LOOK_ALIKES_KEY_LEFT, (Qt.Key.Key_Left,)),
    LookAlikeKey(("Right",), "right", msg.LOOK_ALIKES_KEY_RIGHT, (Qt.Key.Key_Right,)),
    LookAlikeKey(("Space",), "play", msg.LOOK_ALIKES_KEY_PLAY, (Qt.Key.Key_Space,)),
    LookAlikeKey(("X",), "switch", msg.LOOK_ALIKES_KEY_SWITCH, (Qt.Key.Key_X,)),
    # Review's K key setting can make K the previous group, as it does there.
    LookAlikeKey(("K",), "keep", msg.LOOK_ALIKES_KEY_KEEP, (Qt.Key.Key_K,)),
    LookAlikeKey(("R",), "remove", msg.LOOK_ALIKES_KEY_REMOVE, (Qt.Key.Key_R,)),
    LookAlikeKey(("A",), "suggested", msg.LOOK_ALIKES_KEY_SUGGESTED, (Qt.Key.Key_A,)),
    LookAlikeKey(("1-9",), "copy", msg.LOOK_ALIKES_KEY_COPY),
    LookAlikeKey(("U",), "undo", msg.LOOK_ALIKES_KEY_UNDO, (Qt.Key.Key_U,)),
)
_ACTIONS: Final = {code: key.action for key in LOOK_ALIKE_KEYS for code in key.codes}


def action_of(event: QKeyEvent) -> str:
    """The action of a key press: one of ``LOOK_ALIKE_KEYS``, a digit, or "" for any other."""

    pressed = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
    if pressed == Qt.KeyboardModifier.ControlModifier:
        return "undo" if event.key() == Qt.Key.Key_Z else ""
    if pressed not in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
        return ""
    if Qt.Key.Key_1 <= event.key() <= Qt.Key.Key_9:
        return str(event.key() - Qt.Key.Key_0)
    return _ACTIONS.get(Qt.Key(event.key()), "")


__all__ = ["LOOK_ALIKE_KEYS", "LookAlikeKey", "action_of"]
