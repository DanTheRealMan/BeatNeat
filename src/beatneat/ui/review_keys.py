"""Review's keys (0.8.5): keyboard-first deciding.

``J``/``P`` move to the next or previous proposal, ``A`` approves, ``K`` keeps the file as it is
(0.8.58, Review option D: Approve, Keep as is and Skip are A, K and S; the setting
``review_k_key`` can keep K on the previous proposal instead, as before), ``U`` undoes the
decision (an approval not written yet goes back to waiting), ``S`` skips to the next proposal
that still needs a decision (the skipped one waits under Skipped), ``E`` opens or closes the
evidence, ``C`` corrects the values (Approve with my values…), ``/`` searches the list and
``Ctrl+Enter`` applies the approved batch (the apply bar, through the one write confirmation).
``?`` is Help everywhere (0.8.4), whose Review topic lists exactly these keys
(``help_topics.TOPIC_KEYS``, built from ``REVIEW_KEYS``), grouped by task (0.8.65: ``group``).

0.8.65: the activity strip's line of keys is gone. Each control's tooltip names
its key ("Approve (A): …", :func:`with_key`), Help lists them all, and the first time Review opens
after the update a one-time hint says "Press ? for keyboard shortcuts" (:data:`KEYS_HINT`).

The keys work only while Review is the current workspace (they are enabled with it, so a letter
typed in Library's table still searches it) and never inside a text field: a line edit takes the
letter itself, and every key is ignored while a text field, a spin box or an editable combo box
has the focus. A key never writes by itself: ``Ctrl+Enter`` opens the confirmation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QKeySequenceEdit,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)


@dataclass(frozen=True, slots=True)
class ReviewKey:
    """One Review key: the keys pressed together, its action id, and what it does."""

    keys: tuple[str, ...]
    action_id: str
    # Help's line, and the queue hint's short word.
    action: str
    short: str
    # 0.8.65: the task Help lists it under.
    group: str = ""

    @property
    def sequences(self) -> tuple[str, ...]:
        """The Qt key sequences that trigger it (Ctrl+Enter: the main and the keypad Enter)."""

        if self.keys == ("Ctrl", "Enter"):
            return ("Ctrl+Return", "Ctrl+Enter")
        return ("+".join(self.keys),)


# 0.8.65: the tasks Help groups Review's keys by, in Help's order.
GROUP_MOVE: Final = "Move through the proposals"
GROUP_DECIDE: Final = "Decide"
GROUP_LOOK: Final = "Look closer"
GROUP_WRITE: Final = "Write the approved changes"
KEY_GROUPS: Final = (GROUP_MOVE, GROUP_DECIDE, GROUP_LOOK, GROUP_WRITE)

REVIEW_KEYS: Final[tuple[ReviewKey, ...]] = (
    ReviewKey(("J",), "next", "Next proposal", "next", GROUP_MOVE),
    ReviewKey(("P",), "previous", "Previous proposal", "previous", GROUP_MOVE),
    ReviewKey(("/",), "search", "Search the proposal list", "search", GROUP_MOVE),
    ReviewKey(("A",), "approve", "Approve the proposal (writes nothing)", "approve", GROUP_DECIDE),
    ReviewKey(
        ("K",),
        "keep",
        "Keep as is: the tags stay and the proposal is set aside (writes nothing). The K key "
        "setting can make K the previous proposal instead",
        "keep",
        GROUP_DECIDE,
    ),
    ReviewKey(
        ("S",),
        "skip",
        "Skip: the proposal waits under Skipped; the next one that needs a decision is selected",
        "skip",
        GROUP_DECIDE,
    ),
    ReviewKey(
        ("U",),
        "undo_decision",
        "Undo the decision: an approval not written yet waits again",
        "undo decision",
        GROUP_DECIDE,
    ),
    ReviewKey(
        ("C",),
        "correct",
        "Correct the values: approve with your own values",
        "correct",
        GROUP_DECIDE,
    ),
    ReviewKey(("E",), "evidence", "Open or close the evidence", "evidence", GROUP_LOOK),
    ReviewKey(
        ("Ctrl", "Enter"),
        "apply",
        "Apply the approved changes (opens the confirmation)",
        "apply",
        GROUP_WRITE,
    ),
)
REVIEW_ACTION_IDS: Final = frozenset(key.action_id for key in REVIEW_KEYS)
# 0.8.65: shown once, the first time Review opens after the update (``ui-review-keys-hint-v1``).
KEYS_HINT: Final = "Press ? for keyboard shortcuts"


def key_text(action_id: str, k_key: str = "keep") -> str:
    """The key of one Review action as people read it ("A", "Ctrl+Enter"); "" when it has
    none. ``k_key``: the ``review_k_key`` setting (K moves to the previous proposal when it is
    "previous", and Keep as is has no key then)."""

    if k_key != "keep" and action_id == "keep":
        return ""
    if k_key != "keep" and action_id == "previous":
        return "K"
    for key in REVIEW_KEYS:
        if key.action_id == action_id:
            return "+".join(key.keys)
    return ""


def with_key(action_id: str, label: str, detail: str = "", *, k_key: str = "keep") -> str:
    """A control's tooltip that names its key (0.8.65): "Approve (A): records your decision;
    nothing is written until you apply." (``label`` alone, with its key, without ``detail``)."""

    key = key_text(action_id, k_key)
    head = f"{label} ({key})" if key else label
    return f"{head}: {detail}" if detail else head


def text_input_has_focus(widget: QWidget | None = None) -> bool:
    """Whether the focus is in a place that takes typed text (a key must not act there)."""

    focus = widget if widget is not None else QApplication.focusWidget()
    if focus is None:
        return False
    if isinstance(focus, (QLineEdit, QAbstractSpinBox, QKeySequenceEdit)):
        return True
    if isinstance(focus, (QTextEdit, QPlainTextEdit)):
        return not focus.isReadOnly()
    if isinstance(focus, QComboBox):
        return focus.isEditable()
    return False


class ReviewKeyboard(QObject):
    """The Review keys of one window: shortcuts enabled only while Review is shown."""

    def __init__(
        self,
        window: QWidget,
        handlers: Mapping[str, Callable[[], None]],
        *,
        is_available: Callable[[], bool] = lambda: True,
    ) -> None:
        super().__init__(window)
        missing = REVIEW_ACTION_IDS - set(handlers)
        if missing:
            raise ValueError(f"Review keys without a handler: {sorted(missing)}")
        self._handlers = dict(handlers)
        self._is_available = is_available
        self.shortcuts: list[QShortcut] = []
        for key in REVIEW_KEYS:
            for sequence in key.sequences:
                shortcut = QShortcut(QKeySequence(sequence), window)
                shortcut.setObjectName(f"reviewKey_{key.action_id}")
                shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
                shortcut.setAutoRepeat(key.action_id in {"next", "previous"})
                shortcut.activated.connect(lambda action_id=key.action_id: self.trigger(action_id))
                shortcut.setEnabled(False)
                self.shortcuts.append(shortcut)
        self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """On while Review is the current workspace, off elsewhere."""

        self._enabled = enabled
        for shortcut in self.shortcuts:
            shortcut.setEnabled(enabled)

    def trigger(self, action_id: str) -> bool:
        """Run one key's action; False (nothing done) inside a text field or while busy."""

        if not self._enabled or text_input_has_focus() or not self._is_available():
            return False
        handler = self._handlers.get(action_id)
        if handler is None:
            return False
        handler()
        return True

    def shutdown(self) -> None:
        """The window closes: no key acts any more."""

        self.set_enabled(False)


__all__ = [
    "GROUP_DECIDE",
    "GROUP_LOOK",
    "GROUP_MOVE",
    "GROUP_WRITE",
    "KEYS_HINT",
    "KEY_GROUPS",
    "REVIEW_ACTION_IDS",
    "REVIEW_KEYS",
    "ReviewKey",
    "ReviewKeyboard",
    "key_text",
    "text_input_has_focus",
    "with_key",
]
