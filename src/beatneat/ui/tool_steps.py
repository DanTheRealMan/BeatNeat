"""The steps of a tool page: their names and the row that shows where the user is.

0.9.9: moved out of ``tool_run.py`` (which still offers every name). ``StepRail`` is the row of
the redesigned pages: Scope, Check, Review, Apply, Done, each with a short fact under it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPaintEvent, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from beatneat.ui import review_messages as labels
from beatneat.ui import tool_run_labels as display
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.wrapping_row import EqualColumnsLayout

STEP_NAMES: Final = ("Audit", "Review results", "Preview", "Apply", "Undo if needed")
STEP_AUDIT, STEP_REVIEW, STEP_PREVIEW, STEP_APPLY, STEP_UNDO = range(5)
# 0.8.58: a tool that writes nothing has no Preview, Apply or Undo to show, so it
# uses three steps on the same rail. A tool declares it with ``writes = False``.
READ_ONLY_STEP_NAMES: Final = ("Choose what to check", "Run", "Results")
STEP_CHOOSE, STEP_RUN, STEP_RESULTS = range(3)

# 0.9.9: the redesigned pages. A tool that only reads ends at Review.
PAGE_STEP_NAMES: Final = ("Scope", "Check", "Review", "Apply", "Done")
PAGE_SCOPE, PAGE_CHECK, PAGE_REVIEW, PAGE_APPLY, PAGE_DONE = range(5)
_PAGE_STEPS: Final = dict(
    zip(
        PAGE_STEP_NAMES,
        (
            labels.TOOL_PAGE_SCOPE,
            labels.TOOL_PAGE_CHECK,
            labels.TOOL_PAGE_REVIEW,
            labels.TOOL_PAGE_APPLY,
            labels.TOOL_PAGE_DONE,
        ),
        strict=True,
    )
)
_MARK_TIPS: Final = {
    "partial": labels.TOOL_PAGE_STEP_PARTIAL_TIP,
    "stopped": labels.TOOL_PAGE_STEP_STOPPED_TIP,
}


def page_step_names(*, writes: bool) -> tuple[str, ...]:
    """The steps of a redesigned page (Done says whether there is an Undo)."""

    return PAGE_STEP_NAMES if writes else PAGE_STEP_NAMES[:PAGE_APPLY]


def step_names(*, writes: bool, undo: bool = True) -> tuple[str, ...]:
    """The steps a tool shows: the five of a tool that writes, else the three read-only ones.
    0.9.8: a tool whose change has no Undo of its own (``has_undo`` False: a restore from backup
    copies, a Plex merge, a server refresh) shows no Undo step."""

    if not writes:
        return READ_ONLY_STEP_NAMES
    return STEP_NAMES if undo else STEP_NAMES[:STEP_UNDO]


class _StepCard(QFrame):
    @property
    def pending_write(self) -> bool:
        return self.property("step") == "todo" and bool(self.property("writes"))

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self.pending_write:
            return
        painter = QPainter(self)
        try:
            # Snap in physical coordinates, including fractional widget origins. Map
            # back before drawing so Qt keeps its clip and backing-store transform.
            transform = painter.deviceTransform()
            inverse, ok = transform.inverted()
            if not ok:
                return
            box = transform.mapRect(QRectF(self.rect()))
            scale = transform.m11()
            width = max(1, round(scale))
            inset = width / 2 + 1
            bounds = QRectF(
                round(box.left()) + inset,
                round(box.top()) + inset,
                round(box.right()) - round(box.left()) - 2 * inset,
                round(box.bottom()) - round(box.top()) - 2 * inset,
            )
            pen = QPen(self.palette().color(QPalette.ColorRole.WindowText))
            pen.setCosmetic(True)
            pen.setWidth(width)
            pen.setDashPattern([4.0, 3.0])
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(pen)
            radius = max(1.0, 10 - inset / scale)
            painter.drawRoundedRect(inverse.mapRect(bounds), radius, radius)
        finally:
            painter.end()


class StepIndicator(QFrame):
    """Show the steps of a workflow with the current step marked."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        names: tuple[str, ...] = STEP_NAMES,
        write_step: str | None = None,
        write_description: str = "Changes files.",
    ) -> None:
        super().__init__(parent)
        self._write_description = write_description
        self.names: tuple[str, ...] = ()
        self.setAccessibleName(labels.TOOL_RUN_STEPS())
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self._cards: list[QFrame] = []
        self.labels: list[QLabel] = []
        self.marks: list[QLabel] = []
        self.current = STEP_AUDIT
        self.set_names(names, write_step=write_step)

    def set_names(self, names: tuple[str, ...], *, write_step: str | None = None) -> None:
        """0.8.58: show another set of steps (a read-only tool's three), at its first step."""

        if names == self.names:
            self.set_write_step(write_step)
            self.set_current(STEP_AUDIT)
            return
        for card in self._cards:
            self._layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.names = names
        self._cards, self.labels, self.marks = [], [], []
        for name in self.names:
            card = _StepCard()
            card.setObjectName("toolRunStepCard")
            card.setProperty("writes", name == write_step)
            self._cards.append(card)
            row = QHBoxLayout(card)
            row.setContentsMargins(8, 6, 8, 6)
            row.setSpacing(6)
            mark = QLabel()
            mark.setObjectName("toolRunStepMark")
            mark.setProperty("typeStyle", "label")
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setMinimumWidth(16)
            self.marks.append(mark)
            row.addWidget(mark)
            label = QLabel()
            label.setObjectName("toolRunStep")
            label.setProperty("typeStyle", "label")
            self.labels.append(label)
            row.addWidget(label, 1)
            self._layout.addWidget(card, 1)
        self.set_current(STEP_AUDIT)

    def set_write_step(self, name: str | None) -> None:
        for card, step in zip(self._cards, self.names, strict=True):
            card.setProperty("writes", step == name)
        self.set_current(self.current)

    def set_current(self, step: int) -> None:
        self.current = step
        for index, (label, name) in enumerate(zip(self.labels, self.names, strict=True)):
            state = "done" if index < step else "now" if index == step else "todo"
            mark = self.marks[index]
            if state == "done":
                # A painted check: every font and platform draws it the same.
                mark.setText("")
                set_action_icon(mark, "check", size=16)
            else:
                mark.setPixmap(QPixmap())
                mark.setText(str(index + 1))
            card = self._cards[index]
            card.setProperty("step", state)
            mark.setProperty("step", state)
            title = display.step_name(name)
            label.setText(title)
            label.setProperty("step", state)
            spoken = {
                "done": labels.TOOL_RUN_STEP_DONE,
                "now": labels.TOOL_RUN_STEP_NOW,
                "todo": labels.TOOL_RUN_STEP_TODO,
            }[state](stage=index + 1, name=title)
            if card.property("writes"):
                spoken += f". {display.step_name(self._write_description)}"
            label.setAccessibleName(spoken)
            for widget in (card, label, mark):
                style = widget.style()
                if style is not None:
                    style.unpolish(widget)
                    style.polish(widget)
        self.setAccessibleDescription(
            labels.TOOL_RUN_STEP_POSITION(
                stage=step + 1, total=len(self.names), name=display.step_name(self.names[step])
            )
        )


class StepRail(QFrame):
    """The steps of a redesigned tool page, each with a fact: what was read, found or done.

    ``set_names`` (with the step that changes something, drawn in amber), ``set_current`` (with
    ``stopped`` when the step ended early, and ``partial`` steps that left something
    open: they never show the green check) and ``set_facts`` are all a page needs. The cards
    share the width and move to a second line when a long word needs the room."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        names: tuple[str, ...] = PAGE_STEP_NAMES,
        write_step: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("toolPageSteps")
        self.setAccessibleName(labels.TOOL_RUN_STEPS())
        self._layout = EqualColumnsLayout(self, minimum=120)
        self.names: tuple[str, ...] = ()
        self.current = PAGE_SCOPE
        self.stopped = False
        self.partial: frozenset[int] = frozenset()
        self._write_step: str | None = None
        self._write_words = ""
        self._cards: list[QFrame] = []
        self.marks: list[QLabel] = []
        self.labels: list[QLabel] = []
        self.facts: list[QLabel] = []
        self._fact_words: dict[int, str] = {}
        self.set_names(names, write_step=write_step)

    def set_names(self, names: tuple[str, ...], *, write_step: str | None = None) -> None:
        """Show these steps, at the first one."""

        self._write_step = write_step
        if names != self.names:
            self.names = names
            self._build()
        self.set_facts({})
        self.set_current(PAGE_SCOPE)

    def _build(self) -> None:
        for card in self._cards:
            self._layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self._cards, self.marks, self.labels, self.facts = [], [], [], []
        self._fact_words = {}
        for index in range(len(self.names)):
            card = _StepCard()
            card.setObjectName("toolPageStep")
            row = QHBoxLayout(card)
            row.setContentsMargins(8, 5, 8, 5)
            row.setSpacing(8)
            mark = QLabel(str(index + 1))
            mark.setObjectName("toolPageStepMark")
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setFixedSize(22, 22)
            row.addWidget(mark)
            column = QVBoxLayout()
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            column.addStretch(1)
            label = QLabel()
            label.setObjectName("toolPageStepName")
            column.addWidget(label)
            fact = QLabel()
            fact.setObjectName("toolPageStepFact")
            fact.setTextFormat(Qt.TextFormat.PlainText)
            fact.setWordWrap(True)
            fact.hide()
            column.addWidget(fact)
            column.addStretch(1)
            row.addLayout(column, 1)
            self._layout.addWidget(card)
            self._cards.append(card)
            self.marks.append(mark)
            self.labels.append(label)
            self.facts.append(fact)

    def set_write_step(self, name: str | None, words: str = "") -> None:
        """Which step changes something outside BeatNeat, and what it says for a screen
        reader ("Changes files")."""

        self._write_step, self._write_words = name, words
        self.set_current(self.current, stopped=self.stopped, partial=self.partial)

    def set_facts(self, facts: Mapping[int, str]) -> None:
        """The small line under each step (none: the step's name alone)."""

        words = {step: text for step, text in facts.items() if text}
        if words == self._fact_words:
            return
        self._fact_words = words
        for index, label in enumerate(self.facts):
            label.setText(self.fact(index))
            label.setVisible(index in words)
        self._speak()

    def fact(self, step: int) -> str:
        return self._fact_words.get(step, "")

    def _state(self, index: int) -> str:
        if index < self.current:
            return "partial" if index in self.partial else "done"
        if index > self.current:
            return "todo"
        return "stopped" if self.stopped else "now"

    def set_current(
        self, step: int, *, stopped: bool = False, partial: Collection[int] = ()
    ) -> None:
        """Where the page is. ``partial``: the steps behind it that may not be called done."""

        self.current = max(0, min(step, len(self.names) - 1))
        self.stopped = stopped
        self.partial = frozenset(partial)
        for index, name in enumerate(self.names):
            state = self._state(index)
            look = (state, name == self._write_step)
            card, mark, label = self._cards[index], self.marks[index], self.labels[index]
            if card.property("step") == state and card.property("writes") == look[1]:
                continue
            if state == "done":
                # A painted check: every font and platform draws it the same.
                mark.setText("")
                set_action_icon(mark, "check", size=14)
            else:
                set_action_icon(mark, "")  # forget the check, or a new theme draws it again
                mark.setText("!" if state in {"stopped", "partial"} else str(index + 1))
            label.setText(_PAGE_STEPS[name]())
            # 0.9.10: what the "!" means.
            card.setToolTip(tip() if (tip := _MARK_TIPS.get(state)) is not None else "")
            for widget in (card, mark, label, self.facts[index]):
                widget.setProperty("step", state)
                widget.setProperty("writes", look[1])
                restyle(widget)
        self._speak()

    def _speak(self) -> None:
        """What a screen reader says of each step: its number, name, state and fact."""

        words = {
            "done": labels.TOOL_RUN_STEP_DONE,
            "now": labels.TOOL_RUN_STEP_NOW,
            "todo": labels.TOOL_RUN_STEP_TODO,
            "stopped": labels.TOOL_PAGE_STEP_STOPPED,
            "partial": labels.TOOL_PAGE_STEP_PARTIAL,
        }
        for index, name in enumerate(self.names):
            title = _PAGE_STEPS[name]()
            spoken = words[self._state(index)](stage=index + 1, name=title)
            facts = [self.fact(index)]
            if name == self._write_step:
                facts.append(self._write_words)
            for fact in dict.fromkeys(fact for fact in facts if fact):
                spoken = labels.TOOL_PAGE_STEP_FACT(step=spoken, fact=fact)
            self.labels[index].setAccessibleName(spoken)
        self.setAccessibleDescription(
            labels.TOOL_RUN_STEP_POSITION(
                stage=self.current + 1,
                total=len(self.names),
                name=_PAGE_STEPS[self.names[self.current]](),
            )
        )


__all__ = [
    "PAGE_APPLY",
    "PAGE_CHECK",
    "PAGE_DONE",
    "PAGE_REVIEW",
    "PAGE_SCOPE",
    "PAGE_STEP_NAMES",
    "READ_ONLY_STEP_NAMES",
    "STEP_APPLY",
    "STEP_AUDIT",
    "STEP_CHOOSE",
    "STEP_NAMES",
    "STEP_PREVIEW",
    "STEP_RESULTS",
    "STEP_REVIEW",
    "STEP_RUN",
    "STEP_UNDO",
    "StepIndicator",
    "StepRail",
    "page_step_names",
    "step_names",
]
